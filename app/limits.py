"""In-process limits that keep one visitor, or one bad day, from using up the provider quota."""
from __future__ import annotations

import os
import time
from collections import deque
from datetime import datetime, timezone

from starlette.requests import Request


class RateLimiter:
    """Sliding window per visitor. Render runs one process, so memory is enough."""

    def __init__(self, limit: int, window_seconds: float = 60, max_clients: int = 5000) -> None:
        self.limit = limit
        self.window = window_seconds
        self.max_clients = max_clients
        self._hits: dict[str, deque[float]] = {}

    def retry_after(self, client: str, now: float | None = None) -> int:
        """Record one request. Returns 0 when allowed, otherwise the seconds to wait."""
        now = time.monotonic() if now is None else now
        hits = self._hits.setdefault(client, deque())
        while hits and now - hits[0] >= self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            return max(1, int(self.window - (now - hits[0])) + 1)
        hits.append(now)
        if len(self._hits) > self.max_clients:
            self._forget_idle(now)
        return 0

    def _forget_idle(self, now: float) -> None:
        for client in [key for key, hits in self._hits.items() if not hits or now - hits[-1] >= self.window]:
            del self._hits[client]
        while len(self._hits) > self.max_clients:
            del self._hits[next(iter(self._hits))]

    def clear(self) -> None:
        self._hits.clear()


class DailyBudget:
    """Counts upstream requests per UTC day and stops before the provider's own limit."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self._day = None
        self._used = 0

    def spend(self) -> bool:
        today = datetime.now(timezone.utc).date()
        if today != self._day:
            self._day, self._used = today, 0
        if self._used >= self.limit:
            return False
        self._used += 1
        return True


def client_id(request: Request) -> str:
    """The visitor's address. The Cloudflare header is only trustworthy behind Render's proxy;
    anywhere else a caller could invent it."""
    if os.getenv("RENDER"):
        forwarded = request.headers.get("cf-connecting-ip")
        if forwarded:
            return forwarded
    return request.client.host if request.client else "unknown"
