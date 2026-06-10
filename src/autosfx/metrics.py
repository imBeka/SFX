"""Metrics hooks.

A tiny, backend-agnostic interface so call sites can record counters/timings from day one
without committing to StatsD/Prometheus/etc. Phase 0 ships only the no-op sink; a real
backend is wired in later by calling `set_metrics()`.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Protocol, runtime_checkable


@runtime_checkable
class MetricsSink(Protocol):
    """Minimal metrics surface: a counter and a timing gauge."""

    def incr(self, name: str, value: int = 1, **tags: str) -> None: ...

    def timing(self, name: str, millis: float, **tags: str) -> None: ...


class NoOpMetrics:
    """Default sink that discards everything. Zero dependencies, zero overhead intent."""

    def incr(self, name: str, value: int = 1, **tags: str) -> None:
        return None

    def timing(self, name: str, millis: float, **tags: str) -> None:
        return None


_metrics: MetricsSink = NoOpMetrics()


def set_metrics(sink: MetricsSink) -> None:
    """Install the process-wide metrics sink (e.g. a StatsD/Prometheus adapter)."""

    global _metrics
    _metrics = sink


def get_metrics() -> MetricsSink:
    """Return the current process-wide metrics sink."""

    return _metrics


@contextmanager
def timed(name: str, **tags: str) -> Iterator[None]:
    """Context manager that records wall-clock duration (ms) of the block as a timing."""

    start = time.perf_counter()
    try:
        yield
    finally:
        _metrics.timing(name, (time.perf_counter() - start) * 1000.0, **tags)


__all__ = ["MetricsSink", "NoOpMetrics", "get_metrics", "set_metrics", "timed"]
