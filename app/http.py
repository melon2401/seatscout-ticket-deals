"""Shared HTTP helpers for provider adapters: retries with backoff and a small TTL cache."""
from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx

RETRYABLE_STATUS = {429, 500, 502, 503, 504}
DEFAULT_ATTEMPTS = 3
BASE_DELAY = 0.5


class ProviderError(Exception):
    """Raised when a provider request fails after retries. Never carries the request URL,
    because provider credentials travel in the query string."""

    def __init__(self, provider: str, reason: str, status: int | None = None) -> None:
        super().__init__(f"{provider}: {reason}")
        self.provider = provider
        self.reason = reason
        self.status = status


async def get_json(
    provider: str,
    url: str,
    params: dict[str, Any],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    attempts: int = DEFAULT_ATTEMPTS,
    base_delay: float = BASE_DELAY,
    timeout: float = 12.0,
) -> dict:
    """GET a JSON document, retrying timeouts, connection errors, 429 and 5xx with
    exponential backoff. A Retry-After header (in seconds) is honoured up to 5 s."""
    last_reason, last_status = "unknown", None
    async with httpx.AsyncClient(timeout=timeout, transport=transport, headers={"User-Agent": "SeatScout/0.5"}) as client:
        for attempt in range(attempts):
            try:
                response = await client.get(url, params=params)
            except httpx.TimeoutException:
                last_reason, last_status, delay = "timeout", None, base_delay * 2 ** attempt
            except httpx.TransportError:
                last_reason, last_status, delay = "connection_error", None, base_delay * 2 ** attempt
            else:
                if response.status_code < 400:
                    try:
                        return response.json()
                    except ValueError:
                        raise ProviderError(provider, "malformed_response", response.status_code) from None
                if response.status_code not in RETRYABLE_STATUS:
                    reason = "auth_failed" if response.status_code in (401, 403) else "http_error"
                    raise ProviderError(provider, reason, response.status_code)
                last_reason = "rate_limited" if response.status_code == 429 else "upstream_error"
                last_status = response.status_code
                delay = base_delay * 2 ** attempt
                retry_after = response.headers.get("Retry-After", "")
                if retry_after.isdigit():
                    delay = min(float(retry_after), 5.0)
            if attempt < attempts - 1:
                await asyncio.sleep(delay)
    raise ProviderError(provider, last_reason, last_status)


class TTLCache:
    """Tiny in-process cache so repeated searches don't burn the provider's daily quota."""

    def __init__(self, ttl_seconds: float = 300, max_entries: int = 256) -> None:
        self.ttl = ttl_seconds
        self.max_entries = max_entries
        self._items: dict[Any, tuple[float, Any]] = {}

    def get(self, key: Any) -> Any | None:
        item = self._items.get(key)
        if item is None:
            return None
        expires, value = item
        if time.monotonic() > expires:
            self._items.pop(key, None)
            return None
        return value

    def set(self, key: Any, value: Any) -> None:
        if len(self._items) >= self.max_entries:
            oldest = min(self._items, key=lambda k: self._items[k][0])
            self._items.pop(oldest, None)
        self._items[key] = (time.monotonic() + self.ttl, value)

    def clear(self) -> None:
        self._items.clear()
