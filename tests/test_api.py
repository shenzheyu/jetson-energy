"""Tests for jetson_energy.api: EnergyMonitor context manager / decorator, via a fake source."""

from __future__ import annotations

import csv
import time

import pytest

from jetson_energy.api import measure
from jetson_energy.models import Sample


class _FakeSource:
    """A fake PowerSource producing one sample per sample() call from a fixed script."""

    name = "fake"

    def __init__(self, values):
        self._values = list(values)
        self._index = 0
        self.closed = False

    def open(self):
        pass

    def sample(self):
        v = self._values[min(self._index, len(self._values) - 1)]
        self._index += 1
        return Sample(t_monotonic=time.monotonic(), rails=(), total_power_mw=float(v), warnings=())

    def close(self):
        self.closed = True

    def rail_names(self):
        return ()

    def min_interval_s(self):
        return 0.001


def test_context_manager_produces_a_result():
    source = _FakeSource([1000.0] * 20)
    with measure(source=source, interval_s=0.01) as m:
        time.sleep(0.1)
    assert m.result is not None
    assert m.total_joules > 0
    assert m.average_power_w > 0
    assert source.closed is True


def test_elapsed_s_increases_mid_block():
    source = _FakeSource([1000.0] * 20)
    m = measure(source=source, interval_s=0.01)
    m.start()
    time.sleep(0.05)
    assert m.elapsed_s >= 0.04
    m.stop()


def test_decorator_attaches_last_energy_to_wrapper():
    source = _FakeSource([1000.0] * 20)

    @measure(source=source, interval_s=0.01)
    def do_work():
        time.sleep(0.05)
        return "done"

    assert do_work.last_energy is None
    result = do_work()
    assert result == "done"
    assert do_work.last_energy is not None
    assert do_work.last_energy.total_joules > 0


def test_accessing_result_before_stop_raises():
    source = _FakeSource([1000.0] * 20)
    m = measure(source=source, interval_s=0.01)
    with pytest.raises(RuntimeError):
        _ = m.total_joules


def test_csv_path_streams_rows(tmp_path):
    csv_path = tmp_path / "out.csv"
    source = _FakeSource([1000.0] * 20)
    with measure(source=source, interval_s=0.01, csv_path=str(csv_path)):
        time.sleep(0.1)

    with open(csv_path, newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) > 0
    assert "total_power_mw" in rows[0]


def test_on_sample_callback_fires():
    received = []
    source = _FakeSource([1000.0] * 20)
    with measure(source=source, interval_s=0.01, on_sample=received.append):
        time.sleep(0.1)
    assert len(received) > 0


def test_starting_twice_raises():
    source = _FakeSource([1000.0] * 20)
    m = measure(source=source, interval_s=0.01)
    m.start()
    try:
        with pytest.raises(RuntimeError):
            m.start()
    finally:
        m.stop()


def test_exception_inside_with_block_still_propagates_and_stops():
    source = _FakeSource([1000.0] * 20)
    with pytest.raises(ValueError, match="boom"):
        with measure(source=source, interval_s=0.01) as m:
            raise ValueError("boom")
    assert m.result is not None  # stop() still ran, via __exit__
    assert source.closed is True
