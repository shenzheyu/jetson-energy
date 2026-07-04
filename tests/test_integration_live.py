"""Hardware-gated smoke tests: only meaningful on a real Jetson with an ina3221 chip.

Excluded from the default test run (see pyproject.toml's addopts); conftest.py
also auto-skips these when no real ina3221 hwmon chip is present, so
`pytest -m hardware` is safe to run unconditionally.
"""

from __future__ import annotations

import time

import pytest

from jetson_energy.api import measure
from jetson_energy.sources import HwmonIna3221Source, TegrastatsSource, get_source

pytestmark = pytest.mark.hardware


def test_auto_discovers_real_hwmon_rails():
    source = get_source("auto")
    try:
        assert "VDD_GPU_SOC" in source.rail_names()
    finally:
        source.close()


def test_measure_a_short_busy_loop_gives_plausible_energy():
    with measure(interval_s=0.05) as m:
        end = time.monotonic() + 2.0
        while time.monotonic() < end:
            pass  # busy-loop: guarantees non-trivial, non-idle CPU power draw

    # A tight pure-Python busy-loop holds the GIL far more aggressively than a
    # real workload would (real ML inference releases it in C/C++ extensions),
    # so it starves the sampler thread and cadence is much coarser than
    # `interval_s` here -- this just checks "some samples were taken," not
    # exact cadence (that's covered by test_sampler.py's fake-source tests).
    assert m.result.sample_count >= 5
    assert m.total_joules > 0
    # Loose sanity band, not a flaky exact-value assertion -- just enough to
    # catch a gross unit/mW-vs-W bug.
    assert 1.0 <= m.average_power_w <= 100.0


def test_hwmon_and_tegrastats_roughly_agree():
    hwmon = HwmonIna3221Source()
    tegra = TegrastatsSource()
    hwmon.open()
    tegra.open()
    try:
        time.sleep(0.2)  # let tegrastats produce at least one real reading
        hwmon_sample = hwmon.sample()
        tegra_sample = tegra.sample()
    finally:
        hwmon.close()
        tegra.close()

    hwmon_by_name = {r.name: r.power_mw for r in hwmon_sample.rails}
    tegra_by_name = {r.name: r.power_mw for r in tegra_sample.rails}

    # tegrastats only surfaces a subset of hwmon's rails; compare only the
    # overlap, with a generous tolerance since the two readings come from
    # independent samples, a little apart in time, on a live changing system.
    common = set(hwmon_by_name) & set(tegra_by_name)
    assert common, "expected at least one rail name in common between backends"
    for name in common:
        assert hwmon_by_name[name] == pytest.approx(tegra_by_name[name], rel=0.5, abs=200)
