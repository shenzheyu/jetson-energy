"""Background thread that polls a PowerSource at a fixed interval."""

from __future__ import annotations

import threading
import time
import warnings
from collections.abc import Callable

from .models import Sample
from .sources import PowerSource


class Sampler:
    """Polls a PowerSource on a background thread at a fixed interval.

    Every sample is handed to `on_sample` as it's taken; there is no internal
    buffer of past samples. Energy accounting and any "latest sample" display
    both hang off this one callback.
    """

    def __init__(
        self,
        source: PowerSource,
        interval_s: float = 0.1,
        on_sample: Callable[[Sample], None] | None = None,
    ) -> None:
        self._source = source
        self._requested_interval_s = interval_s
        self._on_sample = on_sample
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._fatal_exc: Exception | None = None
        self.interval_s = interval_s

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.is_running:
            raise RuntimeError("Sampler is already running")

        # open() is idempotent on every backend, so this is safe even if
        # get_source() already opened this instance while resolving "auto".
        self._source.open()

        floor = self._source.min_interval_s()
        if self._requested_interval_s < floor:
            warnings.warn(
                f"requested interval {self._requested_interval_s}s is below this "
                f"source's minimum {floor}s; using {floor}s instead",
                RuntimeWarning,
                stacklevel=2,
            )
        self.interval_s = max(self._requested_interval_s, floor)

        self._stop_event.clear()
        self._fatal_exc = None
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout)
            if self._thread.is_alive():
                warnings.warn("sampler thread did not stop within timeout", RuntimeWarning, stacklevel=2)
        self._source.close()
        if self._fatal_exc is not None:
            exc, self._fatal_exc = self._fatal_exc, None
            raise exc

    def _run(self) -> None:
        next_deadline = time.monotonic()
        try:
            while not self._stop_event.is_set():
                sample = self._source.sample()
                if self._on_sample is not None:
                    self._on_sample(sample)

                next_deadline += self.interval_s
                remaining = next_deadline - time.monotonic()
                if remaining > 0:
                    self._stop_event.wait(remaining)
                elif -remaining > self.interval_s:
                    # Stalled for more than one full tick (e.g. a GC pause) --
                    # resync instead of bursting through a catch-up queue.
                    next_deadline = time.monotonic()
        except Exception as exc:  # noqa: BLE001 -- surfaced via stop(), never silently dropped
            self._fatal_exc = exc
