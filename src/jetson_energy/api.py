"""Public API: EnergyMonitor context manager / decorator."""

from __future__ import annotations

import functools
import time
from collections.abc import Callable
from datetime import datetime, timezone
from typing import TypeVar

from .integrate import RunningEnergyAccumulator
from .models import MeasurementResult, Sample
from .sampler import Sampler
from .sources import PowerSource, get_source
from .writers import CsvSampleWriter

F = TypeVar("F", bound=Callable)


class EnergyMonitor:
    """Measures energy/power over a block of code, or a standalone time window.

    Usable as a context manager (`with measure() as m: ...`), a decorator
    (`@measure()` on a function), or manually via start()/stop(). Passing
    `csv_path` streams every sample to disk as it's collected -- this one
    class covers both "measure this workload" and "continuously log power."
    """

    def __init__(
        self,
        source: str | PowerSource = "auto",
        *,
        interval_s: float = 0.1,
        label: str | None = None,
        csv_path: str | None = None,
        on_sample: Callable[[Sample], None] | None = None,
    ) -> None:
        self.source = source
        self.interval_s = interval_s
        self.label = label
        self.csv_path = csv_path
        self.result: MeasurementResult | None = None
        self._external_on_sample = on_sample
        self._sampler: Sampler | None = None
        self._accumulator: RunningEnergyAccumulator | None = None
        self._csv_writer: CsvSampleWriter | None = None
        self._t0_monotonic = 0.0

    def start(self) -> EnergyMonitor:
        if self._sampler is not None and self._sampler.is_running:
            raise RuntimeError("EnergyMonitor is already running")

        power_source = get_source(self.source)
        # Anchor + accumulator + csv writer are all fully constructed before
        # the sampler thread is started, so the background thread can never
        # observe them half-initialized.
        self._t0_monotonic = time.monotonic()
        t0_wall = datetime.now(timezone.utc)
        self._accumulator = RunningEnergyAccumulator(power_source.name, self._t0_monotonic, t0_wall)
        self._csv_writer = (
            CsvSampleWriter(self.csv_path, self._t0_monotonic, t0_wall, power_source.rail_names())
            if self.csv_path
            else None
        )
        self.result = None
        self._sampler = Sampler(power_source, self.interval_s, on_sample=self._on_sample)
        self._sampler.start()
        return self

    def _on_sample(self, sample: Sample) -> None:
        self._accumulator.add_sample(sample)
        if self._csv_writer is not None:
            self._csv_writer.write_row(sample)
        if self._external_on_sample is not None:
            self._external_on_sample(sample)

    def stop(self) -> MeasurementResult:
        self._sampler.stop()
        if self._csv_writer is not None:
            self._csv_writer.close()
        self.result = self._accumulator.finalize(self.label)
        return self.result

    def __enter__(self) -> EnergyMonitor:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()  # never suppresses the caller's exception (implicit None return)

    def __call__(self, func: F) -> F:
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            with self:
                out = func(*args, **kwargs)
            wrapper.last_energy = self.result
            return out

        wrapper.last_energy = None
        return wrapper  # type: ignore[return-value]

    @property
    def elapsed_s(self) -> float:
        return time.monotonic() - self._t0_monotonic

    @property
    def total_joules(self) -> float:
        if self.result is None:
            raise RuntimeError("no result yet -- call stop() (or exit the `with` block) first")
        return self.result.total_joules

    @property
    def average_power_w(self) -> float:
        if self.result is None:
            raise RuntimeError("no result yet -- call stop() (or exit the `with` block) first")
        return self.result.average_power_w


def measure(
    source: str | PowerSource = "auto",
    *,
    interval_s: float = 0.1,
    label: str | None = None,
    csv_path: str | None = None,
    on_sample: Callable[[Sample], None] | None = None,
) -> EnergyMonitor:
    return EnergyMonitor(source, interval_s=interval_s, label=label, csv_path=csv_path, on_sample=on_sample)
