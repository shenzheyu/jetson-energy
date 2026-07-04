"""Tests for jetson_energy.writers: CSV/JSON output, stdlib round-trips only."""

from __future__ import annotations

import csv
import json
from datetime import datetime, timezone

import pytest

from jetson_energy.integrate import RunningEnergyAccumulator
from jetson_energy.models import RailSample, Sample
from jetson_energy.writers import CsvSampleWriter, write_json_summary

_T0_WALL = datetime(2026, 1, 1, tzinfo=timezone.utc)


def test_csv_writer_round_trip(tmp_path):
    path = tmp_path / "out.csv"
    writer = CsvSampleWriter(str(path), t0_monotonic=100.0, t0_wall=_T0_WALL, rail_names=("RAIL_A", "RAIL_B"))
    writer.write_row(
        Sample(
            t_monotonic=100.0,
            rails=(RailSample("RAIL_A", 1000.0, voltage_mv=5000, current_ma=200),),
            total_power_mw=1000.0,
            warnings=("RAIL_B: read failed, skipped this sample",),
        )
    )
    writer.write_row(
        Sample(
            t_monotonic=101.0,
            rails=(
                RailSample("RAIL_A", 1000.0, voltage_mv=5000, current_ma=200),
                RailSample("RAIL_B", 500.0, voltage_mv=5000, current_ma=100),
            ),
            total_power_mw=1500.0,
        )
    )
    writer.close()

    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))

    assert len(rows) == 2
    assert rows[0]["t_rel_s"] == "0.0"
    assert rows[0]["total_power_mw"] == "1000.0"
    assert rows[0]["RAIL_A_power_mw"] == "1000.0"
    assert rows[0]["RAIL_A_voltage_mv"] == "5000"
    assert rows[0]["RAIL_A_current_ma"] == "200"
    assert rows[0]["RAIL_B_power_mw"] == ""  # missing rail -> empty cell, not a missing column
    assert rows[0]["warnings"] == "RAIL_B: read failed, skipped this sample"
    assert rows[1]["t_rel_s"] == "1.0"
    assert rows[1]["RAIL_B_power_mw"] == "500.0"
    assert rows[1]["warnings"] == ""


def test_write_json_summary_to_path(tmp_path):
    acc = RunningEnergyAccumulator("test-source", 0.0, _T0_WALL)
    acc.add_sample(Sample(t_monotonic=0.0, rails=(RailSample("RAIL_A", 1000.0),), total_power_mw=1000.0))
    acc.add_sample(Sample(t_monotonic=1.0, rails=(RailSample("RAIL_A", 1000.0),), total_power_mw=1000.0))
    result = acc.finalize(label="test-label")

    path = tmp_path / "summary.json"
    write_json_summary(result, str(path))

    with open(path) as f:
        data = json.load(f)
    assert data["label"] == "test-label"
    assert data["rails"]["RAIL_A"]["joules"] == pytest.approx(1.0)


def test_write_json_summary_to_open_file(tmp_path):
    acc = RunningEnergyAccumulator("test-source", 0.0, _T0_WALL)
    acc.add_sample(Sample(t_monotonic=0.0, rails=(), total_power_mw=0.0))
    result = acc.finalize()

    path = tmp_path / "summary.json"
    with open(path, "w") as f:
        write_json_summary(result, f)

    with open(path) as f:
        data = json.load(f)
    assert data["schema_version"] == 1
