"""Simple in-memory rate limiting for the AI endpoints.

Protects the AI provider quota from abuse:
  * per visitor (IP address): a few requests per minute and per hour
  * whole app: a daily cap on AI requests (a spend safeguard)

Limits live in memory, so they reset when the server restarts and are per server instance.
That is enough for a hackathon demo on one Render instance. Tune with environment variables.
"""
from __future__ import annotations

import os
import threading
import time
from collections import defaultdict, deque


def _int_env(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name, default)))
    except ValueError:
        return default


class RateLimiter:
    def __init__(self, per_minute: int | None = None, per_hour: int | None = None, per_day_total: int | None = None):
        self.per_minute = per_minute or _int_env("RATE_LIMIT_PER_MINUTE", 6)
        self.per_hour = per_hour or _int_env("RATE_LIMIT_PER_HOUR", 40)
        self.per_day_total = per_day_total or _int_env("MAX_AI_REQUESTS_PER_DAY", 500)
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._day = time.strftime("%Y-%m-%d")
        self._day_count = 0
        self._lock = threading.Lock()

    def check(self, client_id: str, now: float | None = None) -> tuple[bool, int, str]:
        """Record one request. Returns (allowed, retry_after_seconds, reason)."""
        now = now if now is not None else time.time()
        with self._lock:
            today = time.strftime("%Y-%m-%d", time.gmtime(now))
            if today != self._day:
                self._day, self._day_count = today, 0
            if self._day_count >= self.per_day_total:
                return False, 3600, "The app has reached today's AI usage limit. Please try again tomorrow."
            hits = self._hits[client_id]
            while hits and now - hits[0] > 3600:
                hits.popleft()
            last_minute = sum(1 for t in hits if now - t < 60)
            if last_minute >= self.per_minute:
                oldest = next(t for t in hits if now - t < 60)
                return False, int(60 - (now - oldest)) + 1, "Too many requests. Please wait a moment and try again."
            if len(hits) >= self.per_hour:
                return False, int(3600 - (now - hits[0])) + 1, "Hourly request limit reached. Please try again later."
            hits.append(now)
            self._day_count += 1
            if len(self._hits) > 10000:  # drop idle visitors so memory stays small
                for key in [k for k, v in self._hits.items() if not v or now - v[-1] > 3600]:
                    del self._hits[key]
            return True, 0, ""


def client_ip(headers, fallback: str | None) -> str:
    """Render (and most hosts) put the real visitor IP first in X-Forwarded-For."""
    forwarded = headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return fallback or "unknown"
