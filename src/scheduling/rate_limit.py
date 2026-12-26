"""Pluggable sliding-window rate limiter interface and bounded in-memory implementation."""

from __future__ import annotations

from collections import OrderedDict, deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
import math
import threading
from time import monotonic
from typing import Protocol


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    retry_after_seconds: int
    remaining: int


@dataclass(frozen=True)
class RateLimitRule:
    bucket: str
    key: str
    limit: int
    window_seconds: float


class RateLimiter(Protocol):
    def check(
        self,
        bucket: str,
        key: str,
        limit: int,
        window_seconds: float,
        *,
        consume: bool = True,
    ) -> RateLimitDecision: ...


class InMemorySlidingWindowRateLimiter:
    """Thread-safe sliding-window limiter recording ONLY allowed consumptions with bounded LRU key cap."""

    def __init__(
        self,
        *,
        max_keys: int = 10_000,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self.max_keys = max(1, int(max_keys))
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: OrderedDict[tuple[str, str], deque[float]] = OrderedDict()

    def _prune_window(self, timestamps: deque[float], cutoff: float) -> None:
        while timestamps and timestamps[0] <= cutoff:
            timestamps.popleft()

    def check(
        self,
        bucket: str,
        key: str,
        limit: int,
        window_seconds: float,
        *,
        consume: bool = True,
    ) -> RateLimitDecision:
        if limit <= 0 or window_seconds <= 0:
            return RateLimitDecision(allowed=False, retry_after_seconds=max(1, int(math.ceil(window_seconds))), remaining=0)
        composite = (str(bucket), str(key))
        now = self._clock()
        cutoff = now - float(window_seconds)

        with self._lock:
            timestamps = self._entries.get(composite)
            if timestamps is not None:
                self._prune_window(timestamps, cutoff)
                if not timestamps:
                    del self._entries[composite]
                    timestamps = None
                else:
                    self._entries.move_to_end(composite)

            current_count = len(timestamps) if timestamps is not None else 0
            if current_count >= limit:
                oldest = timestamps[0] if timestamps else now
                retry_after = max(1, int(math.ceil((oldest + float(window_seconds)) - now)))
                return RateLimitDecision(allowed=False, retry_after_seconds=retry_after, remaining=0)

            if consume:
                if timestamps is None:
                    while len(self._entries) >= self.max_keys:
                        self._entries.popitem(last=False)
                    timestamps = deque()
                    self._entries[composite] = timestamps
                timestamps.append(now)
                current_count += 1

            return RateLimitDecision(
                allowed=True,
                retry_after_seconds=0,
                remaining=max(0, limit - current_count),
            )

    def key_count(self) -> int:
        with self._lock:
            return len(self._entries)


def check_limits(
    limiter: RateLimiter,
    rules: Sequence[RateLimitRule],
    *,
    consume: bool = True,
) -> RateLimitDecision:
    """Evaluate multiple rate limit rules atomically so a denied later rule never consumes an earlier one."""
    if not rules:
        return RateLimitDecision(allowed=True, retry_after_seconds=0, remaining=0)

    decisions: list[RateLimitDecision] = []
    max_retry = 0
    for rule in rules:
        dec = limiter.check(rule.bucket, rule.key, rule.limit, rule.window_seconds, consume=False)
        decisions.append(dec)
        if not dec.allowed and dec.retry_after_seconds > max_retry:
            max_retry = dec.retry_after_seconds

    if max_retry > 0:
        return RateLimitDecision(allowed=False, retry_after_seconds=max_retry, remaining=0)

    if not consume:
        return RateLimitDecision(
            allowed=True,
            retry_after_seconds=0,
            remaining=min(d.remaining for d in decisions),
        )

    final_remaining = min(d.remaining for d in decisions)
    for rule in rules:
        dec = limiter.check(rule.bucket, rule.key, rule.limit, rule.window_seconds, consume=True)
        if not dec.allowed:
            return RateLimitDecision(allowed=False, retry_after_seconds=max(1, dec.retry_after_seconds), remaining=0)
        final_remaining = min(final_remaining, dec.remaining)
    return RateLimitDecision(allowed=True, retry_after_seconds=0, remaining=final_remaining)
