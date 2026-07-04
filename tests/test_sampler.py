"""Tests for jetson_energy.sampler: background thread lifecycle, using a fake source."""

from __future__ import annotations

import threading
import time

import pytest

from jetson_energy.models import Sample
from jetson_energy.sampler import Sampler
from jetson_energy.sources import PowerSourceError


class _ScriptedSource:
    """A fake PowerSource that plays back a scripted sequence of sample() results."""

    name = "scripted"

    def __init__(self, script):
        self._script = list(script)
        self._index = 0
        self._lock = threading.Lock()
        self.open_count = 0
        self.close_count = 0

    def open(self):
        self.open_count += 1

    def sample(self):
        with self._lock:
            action = self._script[min(self._index, len(self._script) - 1)]
            self._index += 1
        if action == "error":
            raise PowerSourceError("simulated source failure")
        return Sample(t_monotonic=time.monotonic(), rails=(), total_power_mw=float(action), warnings=())

    def close(self):
        self.close_count += 1

    def rail_names(self):
        return ()

    def min_interval_s(self):
        return 0.001


def test_start_stop_lifecycle_calls_open_and_close_once():
    source = _ScriptedSource([0] * 50)
    sampler = Sampler(source, interval_s=0.01)
    assert not sampler.is_running

    sampler.start()
    assert sampler.is_running
    time.sleep(0.05)
    sampler.stop()

    assert not sampler.is_running
    assert source.open_count == 1
    assert source.close_count == 1


def test_on_sample_receives_roughly_the_right_number_of_ticks():
    received = []
    source = _ScriptedSource([100] * 1000)
    sampler = Sampler(source, interval_s=0.01, on_sample=received.append)

    sampler.start()
    time.sleep(0.2)
    sampler.stop()

    # ~20 ticks expected at 10ms over 200ms; generous bounds for thread
    # scheduling jitter. Exact integration math is covered by
    # test_integrate.py against synthetic timestamps, not here.
    assert 5 <= len(received) <= 60


def test_starting_twice_raises():
    source = _ScriptedSource([0] * 50)
    sampler = Sampler(source, interval_s=0.01)
    sampler.start()
    try:
        with pytest.raises(RuntimeError):
            sampler.start()
    finally:
        sampler.stop()


def test_unexpected_sample_error_surfaces_via_stop():
    # A PowerSourceError raised directly from sample() (not a per-rail
    # failure -- sources swallow those internally as Sample.warnings) is a
    # source-level failure: it should kill the background thread and
    # surface via stop(), never be silently dropped or retried forever.
    source = _ScriptedSource([0, 0, "error"])
    sampler = Sampler(source, interval_s=0.01)
    sampler.start()
    time.sleep(0.1)
    with pytest.raises(PowerSourceError):
        sampler.stop()
    # Cleanup still happened despite the fatal error.
    assert source.close_count == 1


def test_clamps_interval_to_source_minimum_and_warns():
    source = _ScriptedSource([0] * 10)
    source.min_interval_s = lambda: 5.0  # far above the requested interval
    sampler = Sampler(source, interval_s=0.01)

    with pytest.warns(RuntimeWarning, match="minimum"):
        sampler.start()
    assert sampler.interval_s == pytest.approx(5.0)
    sampler.stop()
