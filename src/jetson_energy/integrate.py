"""Energy integration: turn a stream of power samples into totals.

One accumulator design serves both a few-second `measure()` block and an
hour-long `log` run -- every sample is folded in via add_sample() as it
arrives, so memory use is O(rails), not O(samples), regardless of run length.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from .models import MeasurementResult, RailSummary, Sample


def trapezoidal_energy_mj(dt_s: float, p0_mw: float, p1_mw: float) -> float:
    """Energy in millijoules delivered between two samples, via the trapezoid rule."""
    return 0.5 * (p0_mw + p1_mw) * dt_s


class _RailAccumulator:
    def __init__(self, name: str) -> None:
        self.name = name
        self.joules = 0.0
        self.peak_mw = float("-inf")
        self.peak_at_s = 0.0
        self.min_mw = float("inf")
        self._last_t_rel_s: float | None = None
        self._last_power_mw: float | None = None

    def add(self, t_rel_s: float, power_mw: float) -> None:
        if power_mw > self.peak_mw:
            self.peak_mw = power_mw
            self.peak_at_s = t_rel_s
        if power_mw < self.min_mw:
            self.min_mw = power_mw
        if self._last_t_rel_s is not None:
            dt = t_rel_s - self._last_t_rel_s
            self.joules += trapezoidal_energy_mj(dt, self._last_power_mw, power_mw) / 1000.0
        self._last_t_rel_s = t_rel_s
        self._last_power_mw = power_mw

    def finalize(self, duration_s: float) -> RailSummary:
        avg_mw = (self.joules * 1000.0 / duration_s) if duration_s > 0 else 0.0
        return RailSummary(
            name=self.name,
            joules=self.joules,
            avg_power_mw=avg_mw,
            peak_power_mw=self.peak_mw if self.peak_mw != float("-inf") else 0.0,
            peak_at_s=self.peak_at_s,
            min_power_mw=self.min_mw if self.min_mw != float("inf") else 0.0,
        )


class RunningEnergyAccumulator:
    """Incrementally integrates a stream of Samples into a MeasurementResult."""

    def __init__(self, source_name: str, t0_monotonic: float, t0_wall: datetime) -> None:
        self._source_name = source_name
        self._t0_monotonic = t0_monotonic
        self._t0_wall = t0_wall
        self._rails: dict[str, _RailAccumulator] = {}
        self._total_joules = 0.0
        # Total peak is tracked from each sample's own precomputed total, never
        # derived from the rails' individual peaks -- different rails can peak
        # at different instants, so summing rail peaks would overstate the true
        # simultaneous peak.
        self._total_peak_mw = float("-inf")
        self._total_peak_at_s = 0.0
        self._last_t_rel_s = 0.0
        self._last_total_power_mw: float | None = None
        self._sample_count = 0
        self._warnings: list[str] = []

    def add_sample(self, sample: Sample) -> None:
        t_rel_s = sample.t_monotonic - self._t0_monotonic
        self._sample_count += 1
        self._warnings.extend(sample.warnings)

        if sample.total_power_mw > self._total_peak_mw:
            self._total_peak_mw = sample.total_power_mw
            self._total_peak_at_s = t_rel_s
        if self._last_total_power_mw is not None:
            dt = t_rel_s - self._last_t_rel_s
            self._total_joules += (
                trapezoidal_energy_mj(dt, self._last_total_power_mw, sample.total_power_mw) / 1000.0
            )
        self._last_t_rel_s = t_rel_s
        self._last_total_power_mw = sample.total_power_mw

        for rail in sample.rails:
            acc = self._rails.setdefault(rail.name, _RailAccumulator(rail.name))
            acc.add(t_rel_s, rail.power_mw)

    def finalize(self, label: str | None = None) -> MeasurementResult:
        duration_s = self._last_t_rel_s
        end_wall = self._t0_wall + timedelta(seconds=duration_s)
        avg_mw = (self._total_joules * 1000.0 / duration_s) if duration_s > 0 else 0.0
        warnings = list(self._warnings)
        if self._sample_count == 0:
            warnings.append("no samples collected during measurement window")

        return MeasurementResult(
            schema_version=1,
            source=self._source_name,
            duration_s=duration_s,
            sample_count=self._sample_count,
            total_joules=self._total_joules,
            avg_power_mw=avg_mw,
            peak_power_mw=self._total_peak_mw if self._total_peak_mw != float("-inf") else 0.0,
            peak_at_s=self._total_peak_at_s,
            start_wall_time_iso=self._t0_wall.isoformat(),
            end_wall_time_iso=end_wall.isoformat(),
            rails={name: acc.finalize(duration_s) for name, acc in self._rails.items()},
            warnings=warnings,
            label=label,
        )
