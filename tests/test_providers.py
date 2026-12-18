"""Provider adapter tests using httpx.MockTransport: no network, no real API keys."""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", f"sqlite:///{Path(tempfile.mkdtemp(prefix='seatscout-test-')) / 'test.db'}")

import httpx

from app import http as provider_http
from app.http import ProviderError, TTLCache, get_json
from app.providers import SeatGeekProvider, TicketmasterProvider, search_cache

TM_EVENT = {
    "id": "TM1",
    "name": "Toronto Raptors vs. Boston Celtics",
    "url": "https://www.ticketmaster.ca/event/TM1",
    "dates": {"start": {"localDate": "2027-01-31", "localTime": "15:30:00"}},
    "priceRanges": [{"min": 74.5, "max": 900, "currency": "CAD"}],
    "_embedded": {"venues": [{"name": "Scotiabank Arena", "city": {"name": "Toronto"}}]},
}


def run(coro):
    return asyncio.run(coro)


class Recorder:
    """A MockTransport handler that replays a list of responses and records requests."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class ProviderTests(unittest.TestCase):
    def setUp(self):
        search_cache.clear()
        # Make retries instant so tests stay fast.
        patcher = patch.object(provider_http, "BASE_DELAY", 0)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.sleep = patch("app.http.asyncio.sleep", new=self._no_sleep)
        self.sleep.start()
        self.addCleanup(self.sleep.stop)

    @staticmethod
    async def _no_sleep(_seconds):
        return None

    def ticketmaster(self, handler):
        with patch.dict(os.environ, {"TICKETMASTER_API_KEY": "test-key"}):
            return TicketmasterProvider(transport=httpx.MockTransport(handler))

    def test_ticketmaster_parses_event_and_price(self):
        handler = Recorder(httpx.Response(200, json={"_embedded": {"events": [TM_EVENT]}}))
        results = run(self.ticketmaster(handler).search("Raptors", "Toronto"))
        self.assertEqual(len(results), 1)
        event = results[0]
        self.assertEqual(event["venue"], "Scotiabank Arena")
        self.assertEqual(event["local_time"], "15:30")
        self.assertEqual((event["low"], event["currency"]), (74.5, "CAD"))
        self.assertEqual(event["price_type"], "live_official")
        self.assertEqual(handler.requests[0].url.params["city"], "Toronto")

    def test_ticketmaster_empty_result(self):
        handler = Recorder(httpx.Response(200, json={"page": {"totalElements": 0}}))
        self.assertEqual(run(self.ticketmaster(handler).search("nothing here")), [])

    def test_rate_limit_is_retried_then_succeeds(self):
        handler = Recorder(
            httpx.Response(429, headers={"Retry-After": "1"}),
            httpx.Response(200, json={"_embedded": {"events": [TM_EVENT]}}),
        )
        results = run(self.ticketmaster(handler).search("Raptors"))
        self.assertEqual(len(results), 1)
        self.assertEqual(len(handler.requests), 2)

    def test_timeouts_exhaust_retries_with_a_clean_error(self):
        handler = Recorder(*[httpx.ReadTimeout("slow")] * 3)
        with self.assertRaises(ProviderError) as caught:
            run(self.ticketmaster(handler).search("Raptors"))
        self.assertEqual(caught.exception.reason, "timeout")
        self.assertEqual(len(handler.requests), 3)
        self.assertNotIn("test-key", str(caught.exception))

    def test_invalid_key_is_not_retried(self):
        handler = Recorder(httpx.Response(401, json={"fault": "Invalid ApiKey"}))
        with self.assertRaises(ProviderError) as caught:
            run(self.ticketmaster(handler).search("Raptors"))
        self.assertEqual((caught.exception.reason, caught.exception.status), ("auth_failed", 401))
        self.assertEqual(len(handler.requests), 1)

    def test_malformed_json_is_reported(self):
        handler = Recorder(httpx.Response(200, text="<html>not json</html>"))
        with self.assertRaises(ProviderError) as caught:
            run(self.ticketmaster(handler).search("Raptors"))
        self.assertEqual(caught.exception.reason, "malformed_response")

    def test_repeated_search_is_served_from_cache(self):
        handler = Recorder(httpx.Response(200, json={"_embedded": {"events": [TM_EVENT]}}))
        provider = self.ticketmaster(handler)
        first = run(provider.search("Raptors", "Toronto"))
        second = run(provider.search("  raptors ", "toronto"))
        self.assertEqual(first, second)
        self.assertEqual(len(handler.requests), 1)

    def test_seatgeek_filters_by_city(self):
        payload = {"events": [{
            "id": 9, "title": "Raptors vs Celtics", "datetime_local": "2027-01-31T15:30:00",
            "venue": {"name": "Scotiabank Arena", "city": "Toronto"}, "type": "nba",
            "stats": {"lowest_price": 61}, "url": "https://seatgeek.com/e/9",
        }]}
        handler = Recorder(httpx.Response(200, json=payload))
        with patch.dict(os.environ, {"SEATGEEK_CLIENT_ID": "sg-test"}):
            provider = SeatGeekProvider(transport=httpx.MockTransport(handler))
        results = run(provider.search("Raptors", "Toronto"))
        self.assertEqual(handler.requests[0].url.params["venue.city"], "Toronto")
        self.assertEqual((results[0]["low"], results[0]["price_type"]), (61, "live_resale"))


class CacheTests(unittest.TestCase):
    def test_entries_expire(self):
        cache = TTLCache(ttl_seconds=10)
        with patch("app.http.time.monotonic", return_value=100.0):
            cache.set("k", "v")
        with patch("app.http.time.monotonic", return_value=105.0):
            self.assertEqual(cache.get("k"), "v")
        with patch("app.http.time.monotonic", return_value=111.0):
            self.assertIsNone(cache.get("k"))

    def test_oldest_entry_is_evicted_when_full(self):
        cache = TTLCache(ttl_seconds=60, max_entries=2)
        with patch("app.http.time.monotonic", side_effect=[1.0, 2.0, 3.0, 4.0, 4.0, 4.0]):
            cache.set("a", 1)
            cache.set("b", 2)
            cache.set("c", 3)
            self.assertIsNone(cache.get("a"))
            self.assertEqual(cache.get("c"), 3)


if __name__ == "__main__":
    unittest.main()
