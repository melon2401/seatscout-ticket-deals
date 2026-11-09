import tests.test_app  # noqa: F401  Sets the throwaway database and blank keys before the app loads.

import asyncio
import httpx
import os
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app import main, providers
from app.http import ProviderError
from app.limits import DailyBudget, RateLimiter
from app.normalization import group_comparisons
from app.providers import SeatGeekProvider, ShowpassProvider, TicketmasterProvider
from app.storage import get_price_history, save_event_snapshots

EVENT = {"slug": "H1", "provider_event_id": "H1", "artist": "Test Show", "city": "Toronto", "date": "2027-02-01", "local_time": "20:00",
         "venue": "Massey Hall", "category": "Music", "low": 50, "high": 90, "currency": "CAD", "source": "Ticketmaster",
         "price_type": "live_official", "url": "https://example.com"}


class HardeningTests(unittest.TestCase):
    client = TestClient(main.app)

    def setUp(self):
        main.search_limit.clear()
        main.history_limit.clear()
        providers.search_cache.clear()

    def test_rate_limiter_blocks_then_recovers_per_visitor(self):
        limiter = RateLimiter(2, 60)
        self.assertEqual([limiter.retry_after("a", 0), limiter.retry_after("a", 1)], [0, 0])
        self.assertGreater(limiter.retry_after("a", 2), 0)
        self.assertEqual(limiter.retry_after("b", 2), 0)
        self.assertEqual(limiter.retry_after("a", 61.5), 0)

    def test_rate_limiter_memory_is_bounded(self):
        limiter = RateLimiter(5, 60, max_clients=10)
        for number in range(200):
            limiter.retry_after(str(number), 1)
        self.assertLessEqual(len(limiter._hits), 10)

    def test_search_returns_429_with_retry_after(self):
        with patch.object(main.search_limit, "limit", 1):
            self.assertEqual(self.client.get("/api/discover").status_code, 200)
            blocked = self.client.get("/api/search", params={"q": "x"})
        self.assertEqual(blocked.status_code, 429)
        self.assertEqual(blocked.json()["mode"], "rate_limited")
        self.assertGreater(int(blocked.headers["retry-after"]), 0)

    def test_visitor_header_is_ignored_off_render(self):
        with patch.object(main.search_limit, "limit", 1):
            self.client.get("/api/discover", headers={"cf-connecting-ip": "1.1.1.1"})
            second = self.client.get("/api/discover", headers={"cf-connecting-ip": "2.2.2.2"})
        self.assertEqual(second.status_code, 429)

    def test_events_survive_a_database_failure(self):
        with patch.dict(os.environ, {"TICKETMASTER_API_KEY": "k"}), patch(
            "app.main.TicketmasterProvider.discover", new=AsyncMock(return_value=[EVENT])
        ), patch("app.main.save_event_snapshots", side_effect=RuntimeError("db down")):
            payload = self.client.get("/api/discover").json()
        self.assertEqual(payload["mode"], "live")
        self.assertEqual(len(payload["events"]), 1)

    def test_history_failure_is_reported_not_leaked(self):
        with patch("app.main.get_price_history", side_effect=RuntimeError("secret dsn")):
            response = self.client.get("/api/history/x")
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("secret", response.text)

    def test_unchanged_price_is_not_stored_twice(self):
        event = {**EVENT, "slug": "repeat-1"}
        self.assertEqual(save_event_snapshots([event]), 1)
        self.assertEqual(save_event_snapshots([event]), 0)
        self.assertEqual(save_event_snapshots([{**event, "low": 45}]), 1)
        self.assertEqual([row["price"] for row in get_price_history("repeat-1")], [50, 45])

    def test_malformed_records_are_skipped(self):
        good = {"id": "ok", "name": "Good show"}
        found = TicketmasterProvider._parse({"_embedded": {"events": [{"id": "broken"}, good, None, {**good, "id": "ok2", "_embedded": {"venues": []}, "dates": None}]}})
        self.assertEqual([event["slug"] for event in found], ["ok", "ok2"])
        self.assertEqual(SeatGeekProvider._parse({"events": [{"id": 1}, {"id": 2, "title": "T", "venue": None}]})[0]["slug"], "sg-2")

    def test_zero_prices_and_past_dates_are_not_shown(self):
        event = {"id": "z", "name": "Free-looking", "priceRanges": [{"min": 0.0, "max": 0.0, "currency": "CAD"}]}
        self.assertIsNone(TicketmasterProvider._parse({"_embedded": {"events": [event]}})[0]["low"])
        kept = providers.upcoming([{"date": "2020-01-01"}, {"date": "2999-01-01"}, {"date": ""}])
        self.assertEqual([item["date"] for item in kept], ["2999-01-01", ""])

    def test_showpass_totals_times_and_filters(self):
        def quote(total):
            return {"psp_web": {"2": {"total_price": total}}}
        show = {"item_id": 7, "type": "event", "name": " Jazz Room ", "starts_on": "2999-02-02T01:00:00Z", "timezone": "Canada/Eastern", "status": "sp_event_active",
                "categories": ["music"], "venue": {"currency": "CAD"}, "location": {"city": "Toronto", "name": "Lula Lounge"}, "frontend_details_url": "https://www.showpass.com/jazz/",
                "sub_items": [{"price": "40.00", "fees_pricing_info": quote("47.20")}, {"price": "0.00"}, {"price": None}, {"price": "80.00", "fees_pricing_info": quote("91.00")}]}
        seen = []

        def respond(request):
            seen.append(dict(request.url.params))
            return httpx.Response(200, json={"next": None, "results": [show, {**show, "type": "membership"}, {**show, "starts_on": None}]})

        with patch.dict(os.environ, {"SHOWPASS_ENABLED": "1"}):
            provider = ShowpassProvider(httpx.MockTransport(respond))
            found = asyncio.run(provider.discover("Toronto", "Music"))
            self.assertEqual(asyncio.run(provider.discover("Atlantis")), [])
        self.assertEqual(len(found), 1)
        event = found[0]
        self.assertEqual((event["artist"], event["date"], event["local_time"]), ("Jazz Room", "2999-02-01", "20:00"))
        self.assertEqual((event["low"], event["high"], event["currency"], event["fees_included"]), (47.2, 91.0, "CAD", "included"))
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0]["categories"], "music")

    def test_three_sellers_group_and_results_are_sorted(self):
        sellers = [{**EVENT, "slug": name, "source": name, "low": low} for name, low in (("Ticketmaster", 50), ("Showpass", 45), ("SeatGeek", 70))]
        early = {**EVENT, "slug": "early", "artist": "Something else", "date": "2027-01-01"}
        result = group_comparisons([*sellers, early])
        self.assertEqual([len(item["sources"]) for item in result], [1, 3])
        self.assertEqual(result[1]["market"]["lowest_published"], 45)

    def test_simultaneous_searches_share_one_request(self):
        calls = 0

        async def load():
            nonlocal calls
            calls += 1
            await asyncio.sleep(0.01)
            return [EVENT]

        async def run():
            return await asyncio.gather(*(providers.cached_fetch("Ticketmaster", ("shared",), load) for _ in range(5)))

        self.assertEqual(len(asyncio.run(run())), 5)
        self.assertEqual(calls, 1)

    def test_daily_budget_stops_requests(self):
        with patch.dict(providers.daily_budgets, {"Ticketmaster": DailyBudget(0)}):
            with self.assertRaises(ProviderError) as caught:
                asyncio.run(providers.cached_fetch("Ticketmaster", ("over",), AsyncMock(return_value=[])))
        self.assertEqual(caught.exception.reason, "daily_limit")

    def test_pages_headers_and_assets(self):
        home = self.client.get("/")
        self.assertIn("script-src 'self'", home.headers["content-security-policy"])
        self.assertNotIn("<script>", home.text)
        self.assertNotIn("every hour", home.text)
        asset = main.templates.env.globals["asset"]("app.js")
        self.assertIn(asset, home.text)
        self.assertIn("immutable", self.client.get(asset).headers["cache-control"])
        self.assertEqual(self.client.get("/static/app.js").headers["cache-control"], "no-cache")
        self.assertEqual(self.client.get("/privacy").status_code, 200)
        self.assertEqual(self.client.head("/api/health").status_code, 200)
        self.assertIn("sitemap.xml", self.client.get("/robots.txt").text)
        self.assertIn("/privacy", self.client.get("/sitemap.xml").text)
        missing = self.client.get("/nope")
        self.assertEqual(missing.status_code, 404)
        self.assertIn("SeatScout", missing.text)
        self.assertEqual(self.client.get("/api/nope").json(), {"detail": "Not Found"})


if __name__ == "__main__":
    unittest.main()
