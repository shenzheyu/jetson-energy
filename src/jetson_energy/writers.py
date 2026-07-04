"""CSV/JSON output -- stdlib csv/json only, no third-party dependencies."""

from __future__ import annotations

import csv
import json
from datetime import datetime, timedelta
from typing import TextIO

from .models import MeasurementResult, Sample


class CsvSampleWriter:
    """Streams Sample rows to a CSV file as they arrive.

    The column set is fixed at construction time from the source's rail
    names, so every row has the same shape even when a rail's reading is
    briefly missing (empty cells, not a missing column).
    """

    def __init__(self, path: str, t0_monotonic: float, t0_wall: datetime, rail_names: tuple[str, ...]) -> None:
        self._t0_monotonic = t0_monotonic
        self._t0_wall = t0_wall
        self._rail_names = rail_names
        self._file = open(path, "w", newline="")
        fieldnames = ["t_wall_iso", "t_rel_s", "total_power_mw"]
        for name in rail_names:
            fieldnames += [f"{name}_power_mw", f"{name}_voltage_mv", f"{name}_current_ma"]
        fieldnames.append("warnings")
        self._writer = csv.DictWriter(self._file, fieldnames=fieldnames)
        self._writer.writeheader()

    def write_row(self, sample: Sample) -> None:
        t_rel_s = sample.t_monotonic - self._t0_monotonic
        t_wall_iso = (self._t0_wall + timedelta(seconds=t_rel_s)).isoformat()
        row = {"t_wall_iso": t_wall_iso, "t_rel_s": t_rel_s, "total_power_mw": sample.total_power_mw}
        rails_by_name = {r.name: r for r in sample.rails}
        for name in self._rail_names:
            rail = rails_by_name.get(name)
            row[f"{name}_power_mw"] = rail.power_mw if rail else ""
            row[f"{name}_voltage_mv"] = rail.voltage_mv if rail else ""
            row[f"{name}_current_ma"] = rail.current_ma if rail else ""
        row["warnings"] = "; ".join(sample.warnings)
        self._writer.writerow(row)

    def close(self) -> None:
        self._file.close()


def write_json_summary(result: MeasurementResult, path_or_fp: str | TextIO) -> None:
    data = result.to_json_dict()
    if hasattr(path_or_fp, "write"):
        json.dump(data, path_or_fp, indent=2)
    else:
        with open(path_or_fp, "w") as f:
            json.dump(data, f, indent=2)
