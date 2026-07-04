"""Power source backends: discover and read power rails on Jetson hardware.

Ground truth on Jetson AGX Orin is the INA3221 hwmon sysfs interface;
tegrastats is kept as a secondary backend for cross-validation and as a
fallback in case a future device (e.g. Jetson Thor) doesn't expose the same
hwmon layout.
"""

from __future__ import annotations

import glob
import os
import re
import subprocess
import time
from dataclasses import dataclass
from typing import Protocol

from .models import RailSample, Sample


class PowerSourceError(Exception):
    """Raised when a power source cannot be opened or has no usable rails."""


class PowerSource(Protocol):
    """Structural shape shared by power source backends (for type hints only)."""

    name: str

    def open(self) -> None: ...
    def sample(self) -> Sample: ...
    def close(self) -> None: ...
    def rail_names(self) -> tuple[str, ...]: ...
    def min_interval_s(self) -> float: ...


def _read_str(path: str) -> str:
    with open(path) as f:
        return f.read().strip()


def _try_read_int(path: str) -> int | None:
    try:
        return int(_read_str(path))
    except OSError:
        return None


@dataclass(frozen=True)
class _RailChannel:
    label: str
    in_path: str
    curr_path: str


class HwmonIna3221Source:
    """Reads INA3221 power-monitor rails directly from hwmon sysfs.

    Rail discovery is entirely label-driven (never a hardcoded index->name
    map) since the mapping differs between the two chips on this board and
    would differ again on other Jetson models.
    """

    name = "hwmon-ina3221"

    def __init__(self, hwmon_root: str = "/sys/class/hwmon") -> None:
        self._hwmon_root = hwmon_root
        self._channels: list[_RailChannel] = []
        self._min_interval_s = 0.01

    def open(self) -> None:
        channels: list[_RailChannel] = []
        seen_labels: set[str] = set()
        chip_dirs = sorted(glob.glob(os.path.join(self._hwmon_root, "hwmon*")))
        matched_chips = 0
        update_intervals_ms: list[int] = []

        for chip_dir in chip_dirs:
            try:
                chip_name = _read_str(os.path.join(chip_dir, "name"))
            except OSError:
                continue
            if chip_name != "ina3221":
                continue
            matched_chips += 1

            interval_ms = _try_read_int(os.path.join(chip_dir, "update_interval"))
            if interval_ms is not None:
                update_intervals_ms.append(interval_ms)

            for label_path in sorted(glob.glob(os.path.join(chip_dir, "in*_label"))):
                match = re.match(r"in(\d+)_label$", os.path.basename(label_path))
                if not match:
                    continue
                idx = match.group(1)
                curr_path = os.path.join(chip_dir, f"curr{idx}_input")
                if not os.path.lexists(curr_path):
                    # e.g. in7_label = "sum of shunt voltages" has no matching
                    # curr7_input -- not a real per-rail channel, skip it.
                    # lexists (not exists) so a present-but-unreadable path
                    # still counts as "the rail exists" here; a genuinely
                    # absent file (the real in7 case) fails either check.
                    continue
                label = _read_str(label_path)
                if label in seen_labels:
                    raise PowerSourceError(
                        f"duplicate rail name '{label}' found across ina3221 "
                        f"chips under {self._hwmon_root}"
                    )
                seen_labels.add(label)
                channels.append(
                    _RailChannel(
                        label=label,
                        in_path=os.path.join(chip_dir, f"in{idx}_input"),
                        curr_path=curr_path,
                    )
                )

        if matched_chips == 0:
            raise PowerSourceError(
                f"no ina3221 hwmon chips found under {self._hwmon_root} "
                f"(scanned {len(chip_dirs)} hwmon entries)"
            )
        if not channels:
            raise PowerSourceError(
                f"found {matched_chips} ina3221 chip(s) under {self._hwmon_root} "
                "but no usable rail channels (no in*_label with a matching curr*_input)"
            )

        self._channels = channels
        if update_intervals_ms:
            self._min_interval_s = min(update_intervals_ms) / 1000.0

    def sample(self) -> Sample:
        t = time.monotonic()
        rails: list[RailSample] = []
        warnings: list[str] = []
        for chan in self._channels:
            mv = _try_read_int(chan.in_path)
            ma = _try_read_int(chan.curr_path)
            if mv is None or ma is None:
                warnings.append(f"{chan.label}: read failed, skipped this sample")
                continue
            rails.append(RailSample(name=chan.label, power_mw=mv * ma / 1000.0, voltage_mv=mv, current_ma=ma))
        total_mw = sum(r.power_mw for r in rails)
        return Sample(t_monotonic=t, rails=tuple(rails), total_power_mw=total_mw, warnings=tuple(warnings))

    def close(self) -> None:
        pass

    def rail_names(self) -> tuple[str, ...]:
        return tuple(chan.label for chan in self._channels)

    def min_interval_s(self) -> float:
        return self._min_interval_s

    def __enter__(self) -> HwmonIna3221Source:
        self.open()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


_TEGRASTATS_RAIL_RE = re.compile(r"(\w+)\s+(\d+)mW/(\d+)mW")


class TegrastatsSource:
    """Reads power rails by parsing `tegrastats` subprocess output.

    Secondary backend: only surfaces the rails tegrastats itself prints (a
    subset of what hwmon exposes), used as a cross-check and as a fallback
    if hwmon discovery fails on some future device.
    """

    name = "tegrastats"

    def __init__(self, binary: str = "tegrastats", interval_ms: int = 100) -> None:
        self._binary = binary
        self._interval_ms = interval_ms
        self._proc: subprocess.Popen | None = None
        self._rail_names: tuple[str, ...] = ()
        self._pending_line: str | None = None

    def open(self) -> None:
        if self._proc is not None:
            return
        try:
            self._proc = subprocess.Popen(
                [self._binary, "--interval", str(self._interval_ms)],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
            )
        except OSError as e:
            raise PowerSourceError(f"failed to start '{self._binary}': {e}") from e

        line = self._proc.stdout.readline()
        if not line:
            self.close()
            raise PowerSourceError(f"'{self._binary}' produced no output")
        rails = _TEGRASTATS_RAIL_RE.findall(line)
        if not rails:
            self.close()
            raise PowerSourceError(f"'{self._binary}' output had no recognizable power rails: {line!r}")
        self._rail_names = tuple(name for name, _instant, _avg in rails)
        self._pending_line = line

    def sample(self) -> Sample:
        t = time.monotonic()
        line = self._pending_line
        self._pending_line = None
        if line is None:
            line = self._proc.stdout.readline()
        if not line:
            raise PowerSourceError(f"'{self._binary}' process ended unexpectedly")
        rails = tuple(
            RailSample(name=name, power_mw=float(instant_mw))
            for name, instant_mw, _avg_mw in _TEGRASTATS_RAIL_RE.findall(line)
        )
        total_mw = sum(r.power_mw for r in rails)
        return Sample(t_monotonic=t, rails=rails, total_power_mw=total_mw)

    def close(self) -> None:
        if self._proc is not None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                self._proc.kill()
            self._proc = None

    def rail_names(self) -> tuple[str, ...]:
        return self._rail_names

    def min_interval_s(self) -> float:
        return self._interval_ms / 1000.0

    def __enter__(self) -> TegrastatsSource:
        self.open()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


_BACKENDS: dict[str, type] = {
    "hwmon-ina3221": HwmonIna3221Source,
    "tegrastats": TegrastatsSource,
}
_AUTO_ORDER = ("hwmon-ina3221", "tegrastats")


def get_source(source: str | PowerSource = "auto") -> PowerSource:
    """Resolve a power source by name, or open+return an already-built instance.

    Passing an instance directly (e.g. a test fake) skips name resolution --
    this is the seam that keeps the rest of the library testable without
    real hardware. Whatever this function returns is guaranteed already open.
    """
    if not isinstance(source, str):
        source.open()
        return source

    if source == "auto":
        errors = []
        for candidate in _AUTO_ORDER:
            src = _BACKENDS[candidate]()
            try:
                src.open()
            except PowerSourceError as e:
                errors.append(f"{candidate}: {e}")
                continue
            return src
        raise PowerSourceError("auto-detection failed: " + "; ".join(errors))

    if source not in _BACKENDS:
        available = ", ".join((*_BACKENDS, "auto"))
        raise PowerSourceError(f"unknown power source '{source}'; available: {available}")

    src = _BACKENDS[source]()
    src.open()
    return src


@dataclass(frozen=True)
class DiscoveryReport:
    source_name: str
    ok: bool
    rails: tuple[str, ...]
    error: str | None


def discover_all() -> list[DiscoveryReport]:
    """Try every registered backend and report on each, regardless of which
    one `get_source("auto")` would actually pick.

    This is the tool's answer to not being able to verify a future device
    (e.g. real Jetson Thor hardware): run this and see exactly what works.
    """
    reports = []
    for candidate in _AUTO_ORDER:
        src = _BACKENDS[candidate]()
        try:
            src.open()
        except PowerSourceError as e:
            reports.append(DiscoveryReport(candidate, False, (), str(e)))
            continue
        rails = src.rail_names()
        src.close()
        reports.append(DiscoveryReport(candidate, True, rails, None))
    return reports
