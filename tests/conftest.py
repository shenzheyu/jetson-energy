"""Shared pytest fixtures: programmatic hwmon-chip builder, hardware-marker skip."""

from __future__ import annotations

import glob
import os

import pytest

FIXTURES_DIR = os.path.join(os.path.dirname(__file__), "fixtures", "sysfs")


def write_hwmon_chip(
    root: str,
    hwmon_name: str,
    *,
    channels: dict[int, dict],
    chip_name: str = "ina3221",
    update_interval_ms: int | None = 1,
) -> str:
    """Build a fake hwmon chip directory under `root`.

    `channels` maps channel index -> {"label": str | None, "in_value": int,
    "curr_value": int | None | "BROKEN"}. Omitting "curr_value" (or setting it
    to None) creates a label with no matching curr*_input file (the real
    "in7 / sum of shunt voltages" trap case). "BROKEN" creates a dangling
    symlink, so reading it raises OSError the same way whether the test runs
    as root or not (unlike chmod 000, which root bypasses).
    """
    chip_dir = os.path.join(root, hwmon_name)
    os.makedirs(chip_dir, exist_ok=True)

    def _write(path: str, value: object) -> None:
        if value == "BROKEN":
            os.symlink("/nonexistent", path)
        else:
            with open(path, "w") as f:
                f.write(str(value))

    _write(os.path.join(chip_dir, "name"), chip_name)
    if update_interval_ms is not None:
        _write(os.path.join(chip_dir, "update_interval"), update_interval_ms)

    for idx, spec in channels.items():
        if spec.get("label") is not None:
            _write(os.path.join(chip_dir, f"in{idx}_label"), spec["label"])
        if "in_value" in spec:
            _write(os.path.join(chip_dir, f"in{idx}_input"), spec["in_value"])
        if spec.get("curr_value") is not None:
            _write(os.path.join(chip_dir, f"curr{idx}_input"), spec["curr_value"])

    return chip_dir


@pytest.fixture
def orin_fixture_root() -> str:
    """Path to the static fixture tree mirroring the real dev-kit's two ina3221 chips."""
    return os.path.join(FIXTURES_DIR, "orin_2chip")


def _has_real_ina3221() -> bool:
    for name_path in glob.glob("/sys/class/hwmon/hwmon*/name"):
        try:
            with open(name_path) as f:
                if f.read().strip() == "ina3221":
                    return True
        except OSError:
            continue
    return False


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if _has_real_ina3221():
        return
    skip_hw = pytest.mark.skip(reason="no real ina3221 hwmon chip found on this machine")
    for item in items:
        if "hardware" in item.keywords:
            item.add_marker(skip_hw)
