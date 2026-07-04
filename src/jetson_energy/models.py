"""Data model for power samples and finalized measurement results."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class RailSample:
    name: str
    power_mw: float
    voltage_mv: int | None = None
    current_ma: int | None = None


@dataclass(frozen=True)
class Sample:
    t_monotonic: float
    rails: tuple[RailSample, ...]
    total_power_mw: float
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class RailSummary:
    name: str
    joules: float
    avg_power_mw: float
    peak_power_mw: float
    peak_at_s: float
    min_power_mw: float

    def to_json_dict(self) -> dict:
        return {
            "joules": self.joules,
            "avg_power_mw": self.avg_power_mw,
            "peak_power_mw": self.peak_power_mw,
            "peak_at_s": self.peak_at_s,
            "min_power_mw": self.min_power_mw,
        }


@dataclass
class MeasurementResult:
    schema_version: int
    source: str
    duration_s: float
    sample_count: int
    total_joules: float
    avg_power_mw: float
    peak_power_mw: float
    peak_at_s: float
    start_wall_time_iso: str
    end_wall_time_iso: str
    rails: dict[str, RailSummary] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    label: str | None = None
    note: str = (
        "Whole-system power during the measurement window, not exclusive to any "
        "single process. Jetson hardware has no per-process power attribution."
    )

    @property
    def average_power_w(self) -> float:
        return self.avg_power_mw / 1000.0

    def to_json_dict(self) -> dict:
        return {
            "schema_version": self.schema_version,
            "source": self.source,
            "duration_s": self.duration_s,
            "sample_count": self.sample_count,
            "total_joules": self.total_joules,
            "avg_power_mw": self.avg_power_mw,
            "peak_power_mw": self.peak_power_mw,
            "peak_at_s": self.peak_at_s,
            "start_wall_time_iso": self.start_wall_time_iso,
            "end_wall_time_iso": self.end_wall_time_iso,
            "rails": {name: rail.to_json_dict() for name, rail in self.rails.items()},
            "warnings": list(self.warnings),
            "label": self.label,
            "note": self.note,
        }
