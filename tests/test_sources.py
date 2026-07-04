"""Tests for jetson_energy.sources: hwmon discovery, tegrastats parsing, resolution."""

from __future__ import annotations

import pytest

from conftest import write_hwmon_chip
from jetson_energy import sources
from jetson_energy.sources import (
    HwmonIna3221Source,
    PowerSourceError,
    TegrastatsSource,
    discover_all,
    get_source,
)

# ---- HwmonIna3221Source against the static fixture -------------------------


def test_discovers_expected_rails(orin_fixture_root):
    src = HwmonIna3221Source(hwmon_root=orin_fixture_root)
    src.open()
    assert sorted(src.rail_names()) == sorted(["VDD_GPU_SOC", "VDD_CPU_CV", "VIN_SYS_5V0", "VDDQ_VDD2_1V8AO"])


def test_in7_trap_is_skipped(orin_fixture_root):
    src = HwmonIna3221Source(hwmon_root=orin_fixture_root)
    src.open()
    assert "sum of shunt voltages" not in src.rail_names()
    assert len(src.rail_names()) == 4


def test_sample_power_matches_verified_formula(orin_fixture_root):
    src = HwmonIna3221Source(hwmon_root=orin_fixture_root)
    src.open()
    sample = src.sample()
    by_name = {r.name: r for r in sample.rails}
    # 19920mV * 160mA / 1000 = 3187.2mW -- verified exactly against tegrastats
    # during the hardware investigation this fixture mirrors.
    assert by_name["VDD_GPU_SOC"].power_mw == pytest.approx(3187.2)
    assert by_name["VDD_CPU_CV"].power_mw == pytest.approx(398.4)
    assert not sample.warnings


def test_min_interval_reflects_chip_update_interval(orin_fixture_root):
    src = HwmonIna3221Source(hwmon_root=orin_fixture_root)
    src.open()
    assert src.min_interval_s() == pytest.approx(0.001)


# ---- Fail-loud requirement: these are the single highest-priority tests ---


def test_zero_chips_raises_power_source_error(tmp_path):
    src = HwmonIna3221Source(hwmon_root=str(tmp_path))
    with pytest.raises(PowerSourceError, match="no ina3221"):
        src.open()


def test_chips_present_but_no_usable_rails_raises(tmp_path):
    write_hwmon_chip(str(tmp_path), "hwmon0", channels={})
    src = HwmonIna3221Source(hwmon_root=str(tmp_path))
    with pytest.raises(PowerSourceError, match="no usable rail channels"):
        src.open()


def test_non_ina3221_chip_is_ignored(tmp_path):
    write_hwmon_chip(
        str(tmp_path), "hwmon0", chip_name="pwmfan", channels={1: {"label": "fan", "in_value": 1, "curr_value": 1}}
    )
    src = HwmonIna3221Source(hwmon_root=str(tmp_path))
    with pytest.raises(PowerSourceError, match="no ina3221"):
        src.open()


def test_duplicate_rail_name_across_chips_raises(tmp_path):
    write_hwmon_chip(str(tmp_path), "hwmon0", channels={1: {"label": "VDD_GPU_SOC", "in_value": 1000, "curr_value": 100}})
    write_hwmon_chip(str(tmp_path), "hwmon1", channels={1: {"label": "VDD_GPU_SOC", "in_value": 2000, "curr_value": 200}})
    src = HwmonIna3221Source(hwmon_root=str(tmp_path))
    with pytest.raises(PowerSourceError, match="duplicate rail"):
        src.open()


def test_broken_channel_is_skipped_with_warning_not_aborted(tmp_path):
    write_hwmon_chip(
        str(tmp_path),
        "hwmon0",
        channels={
            1: {"label": "GOOD_RAIL", "in_value": 1000, "curr_value": 100},
            2: {"label": "BAD_RAIL", "in_value": "BROKEN", "curr_value": "BROKEN"},
        },
    )
    src = HwmonIna3221Source(hwmon_root=str(tmp_path))
    src.open()
    assert set(src.rail_names()) == {"GOOD_RAIL", "BAD_RAIL"}  # discovery includes both

    sample = src.sample()
    names = [r.name for r in sample.rails]
    assert "GOOD_RAIL" in names
    assert "BAD_RAIL" not in names  # ...but a per-sample read failure drops it, not the whole sample
    assert any("BAD_RAIL" in w for w in sample.warnings)


# ---- TegrastatsSource line parsing ------------------------------------------

_SAMPLE_LINE = (
    "07-23-2026 03:49:11 RAM 1708/62841MB CPU [0%@729,0%@729] GR3D_FREQ 0% cpu@47.218C "
    "VDD_GPU_SOC 3187mW/2988mW VDD_CPU_CV 398mW/398mW VIN_SYS_5V0 4044mW/4044mW\n"
)


class _FakePopen:
    def __init__(self, lines):
        self._lines = iter(lines)
        self.stdout = self
        self.returncode = None

    def readline(self):
        return next(self._lines, "")

    def terminate(self):
        self.returncode = -15

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.returncode = -9


def test_tegrastats_parses_rails_from_real_captured_line(monkeypatch):
    monkeypatch.setattr(sources.subprocess, "Popen", lambda *a, **k: _FakePopen([_SAMPLE_LINE, _SAMPLE_LINE]))
    src = TegrastatsSource()
    src.open()
    assert src.rail_names() == ("VDD_GPU_SOC", "VDD_CPU_CV", "VIN_SYS_5V0")

    sample = src.sample()
    by_name = {r.name: r for r in sample.rails}
    assert by_name["VDD_GPU_SOC"].power_mw == 3187.0
    assert sample.total_power_mw == pytest.approx(3187.0 + 398.0 + 4044.0)


def test_tegrastats_raises_if_binary_missing(monkeypatch):
    def _raise(*a, **k):
        raise OSError("not found")

    monkeypatch.setattr(sources.subprocess, "Popen", _raise)
    src = TegrastatsSource()
    with pytest.raises(PowerSourceError):
        src.open()


# ---- get_source() / discover_all() resolution logic ------------------------


class _AlwaysFailsSource:
    name = "always-fails"

    def open(self):
        raise PowerSourceError("simulated failure")

    def sample(self):
        raise NotImplementedError

    def close(self):
        pass

    def rail_names(self):
        return ()

    def min_interval_s(self):
        return 0.01


class _AlwaysSucceedsSource:
    name = "always-succeeds"

    def __init__(self):
        self.opened = False

    def open(self):
        self.opened = True

    def sample(self):
        raise NotImplementedError

    def close(self):
        pass

    def rail_names(self):
        return ("FAKE_RAIL",)

    def min_interval_s(self):
        return 0.01


def test_get_source_auto_falls_back_to_second_candidate(monkeypatch):
    monkeypatch.setitem(sources._BACKENDS, "hwmon-ina3221", _AlwaysFailsSource)
    monkeypatch.setitem(sources._BACKENDS, "tegrastats", _AlwaysSucceedsSource)
    src = get_source("auto")
    assert src.name == "always-succeeds"


def test_get_source_auto_raises_when_all_backends_fail(monkeypatch):
    monkeypatch.setitem(sources._BACKENDS, "hwmon-ina3221", _AlwaysFailsSource)
    monkeypatch.setitem(sources._BACKENDS, "tegrastats", _AlwaysFailsSource)
    with pytest.raises(PowerSourceError, match="auto-detection failed"):
        get_source("auto")


def test_get_source_passthrough_opens_and_returns_instance():
    fake = _AlwaysSucceedsSource()
    result = get_source(fake)
    assert result is fake
    assert fake.opened is True


def test_get_source_unknown_name_raises():
    with pytest.raises(PowerSourceError, match="unknown power source"):
        get_source("not-a-real-backend")


def test_discover_all_reports_every_backend(monkeypatch):
    monkeypatch.setitem(sources._BACKENDS, "hwmon-ina3221", _AlwaysFailsSource)
    monkeypatch.setitem(sources._BACKENDS, "tegrastats", _AlwaysSucceedsSource)
    reports = discover_all()
    by_name = {r.source_name: r for r in reports}
    assert by_name["hwmon-ina3221"].ok is False
    assert by_name["tegrastats"].ok is True
    assert by_name["tegrastats"].rails == ("FAKE_RAIL",)
