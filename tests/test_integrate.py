"""Tests for jetson_energy.integrate: pure integration math, no threading, no hardware."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from jetson_energy.integrate import RunningEnergyAccumulator, trapezoidal_energy_mj
from jetson_energy.models import RailSample, Sample

_T0_WALL = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _sample(t: float, rails_power: dict[str, float], warnings: tuple[str, ...] = ()) -> Sample:
    rails = tuple(RailSample(name=name, power_mw=p) for name, p in rails_power.items())
    return Sample(t_monotonic=t, rails=rails, total_power_mw=sum(rails_power.values()), warnings=warnings)


def test_trapezoidal_energy_mj_constant_power():
    assert trapezoidal_energy_mj(2.0, 1000.0, 1000.0) == pytest.approx(2000.0)


def test_trapezoidal_energy_mj_ramp_uses_average():
    assert trapezoidal_energy_mj(2.0, 0.0, 1000.0) == pytest.approx(1000.0)


def test_constant_power_gives_exact_energy():
    acc = RunningEnergyAccumulator("test-source", 1000.0, _T0_WALL)
    for i in range(4):
        acc.add_sample(_sample(1000.0 + i, {"RAIL_A": 2000.0}))
    result = acc.finalize()

    assert result.duration_s == pytest.approx(3.0)
    assert result.sample_count == 4
    assert result.total_joules == pytest.approx(6.0)  # 2000mW * 3s = 6000mJ
    assert result.avg_power_mw == pytest.approx(2000.0)
    assert result.rails["RAIL_A"].joules == pytest.approx(6.0)


def test_total_peak_is_not_sum_of_rail_peaks():
    acc = RunningEnergyAccumulator("test-source", 0.0, _T0_WALL)
    # Rail A peaks at t=0, rail B peaks at t=1 -- never simultaneously, so the
    # true total peak (110) must be less than summing each rail's own peak
    # (100 + 100 = 200).
    acc.add_sample(_sample(0.0, {"A": 100.0, "B": 10.0}))
    acc.add_sample(_sample(1.0, {"A": 10.0, "B": 100.0}))
    result = acc.finalize()

    assert result.rails["A"].peak_power_mw == pytest.approx(100.0)
    assert result.rails["B"].peak_power_mw == pytest.approx(100.0)
    assert result.peak_power_mw == pytest.approx(110.0)


def test_rail_dropout_is_integrated_over_its_own_available_samples():
    acc = RunningEnergyAccumulator("test-source", 0.0, _T0_WALL)
    # RAIL_B is missing from the t=1 sample (simulating a transient per-channel
    # read failure) -- its energy must integrate across the t=0..t=2 gap using
    # its own last-seen timestamp, not silently use the full sample cadence.
    acc.add_sample(_sample(0.0, {"RAIL_A": 1000.0, "RAIL_B": 500.0}))
    acc.add_sample(_sample(1.0, {"RAIL_A": 1000.0}, warnings=("RAIL_B: read failed, skipped this sample",)))
    acc.add_sample(_sample(2.0, {"RAIL_A": 1000.0, "RAIL_B": 500.0}))
    result = acc.finalize()

    assert result.rails["RAIL_A"].joules == pytest.approx(2.0)  # 1000mW constant over 2s
    assert result.rails["RAIL_B"].joules == pytest.approx(1.0)  # 500mW constant over the 2s gap
    assert any("RAIL_B" in w for w in result.warnings)


def test_finalize_with_zero_samples_does_not_crash():
    acc = RunningEnergyAccumulator("test-source", 0.0, _T0_WALL)
    result = acc.finalize()

    assert result.sample_count == 0
    assert result.total_joules == 0.0
    assert result.duration_s == 0.0
    assert result.rails == {}
    assert "no samples collected" in result.warnings[0]


def test_to_json_dict_round_trips_through_json():
    acc = RunningEnergyAccumulator("test-source", 0.0, _T0_WALL)
    acc.add_sample(_sample(0.0, {"RAIL_A": 1000.0}))
    acc.add_sample(_sample(1.0, {"RAIL_A": 1000.0}))
    result = acc.finalize(label="my-label")

    data = json.loads(json.dumps(result.to_json_dict()))
    assert data["schema_version"] == 1
    assert data["source"] == "test-source"
    assert data["label"] == "my-label"
    assert data["rails"]["RAIL_A"]["joules"] == pytest.approx(1.0)
