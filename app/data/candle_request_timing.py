"""Time spent by one scanner candle request, including its owned cache fetch."""
from __future__ import annotations

import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field


@dataclass
class CandleRequestTiming:
    phase: str = "unobserved"
    since: float = field(default_factory=time.monotonic)
    elapsed: dict[str, float] = field(default_factory=dict)
    http_attempts: int = 0

    def move(self, phase: str) -> None:
        now = time.monotonic()
        self.elapsed[self.phase] = self.elapsed.get(self.phase, 0.0) + (now - self.since)
        self.phase, self.since = phase, now
        if phase == "http_transport":
            self.http_attempts += 1

    def describe(self) -> str:
        if self.phase in {"unobserved", "shared_cache_wait"}:
            return f"phase={self.phase}"
        elapsed = self.elapsed.copy()
        elapsed[self.phase] = elapsed.get(self.phase, 0.0) + (time.monotonic() - self.since)
        slot = elapsed.get("endpoint_slot", 0.0) + elapsed.get("client_slot", 0.0)
        http = elapsed.get("http_transport", 0.0)
        return (f"phase={self.phase} slot_ms={slot * 1000:.1f} "
                f"http_ms={http * 1000:.1f} http_attempts={self.http_attempts}")


_timing: ContextVar[CandleRequestTiming | None] = ContextVar("candle_request_timing", default=None)


@contextmanager
def observe_candle_request():
    timing = CandleRequestTiming()
    token = _timing.set(timing)
    try:
        yield timing
    finally:
        _timing.reset(token)


def mark_candle_request_phase(phase: str) -> None:
    timing = _timing.get()
    if timing is not None:
        timing.move(phase)
