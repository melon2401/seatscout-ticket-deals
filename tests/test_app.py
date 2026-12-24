import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

# Isolate tests before the app is imported: use a throwaway SQLite file and
# blank provider keys so tests never write to a real database or call live APIs.
# load_dotenv() does not override variables that are already set.
_TEST_DB = Path(tempfile.mkdtemp(prefix="seatscout-test-")) / "test.db"
os.environ["DATABASE_URL"] = f"sqlite:///{_TEST_DB}"
os.environ["TICKETMASTER_API_KEY"] = ""
os.environ["SEATGEEK_CLIENT_ID"] = ""
os.environ["SHOWPASS_ENABLED"] = "0"
os.environ["CITY_LISTINGS_ENABLED"] = "0"

from fastapi.testclient import TestClient

from app.main import app
from app.normalization import canonical_event_key, group_comparisons
from app.storage import get_price_history, save_event_snapshots


class SeatScoutTests(unittest.TestCase):
    client = TestClient(app)

    def test_home_renders_without_demo_data(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Nothing made up", response.text)
        for fake in ("StubHub", "Vivid Seats", "Good time to buy", "estimated from"):
            self.assertNotIn(fake, response.text)

    def test_provider_status_is_transparent(self):
        payload = self.client.get("/api/providers").json()
        names = {provider["name"] for provider in payload["providers"]}
        self.assertEqual(names, {"Ticketmaster", "SeatGeek", "Showpass"})

    def test_search_never_falls_back_to_invented_events(self):
        payload = self.client.get("/api/search", params={"q": "The Weeknd", "city": "Toronto"}).json()
        self.assertEqual(payload["mode"], "providers_not_configured")
        self.assertEqual(payload["events"], [])
        discover = self.client.get("/api/discover", params={"city": "Toronto"}).json()
        self.assertEqual(discover["events"], [])

    def test_search_reports_provider_failure_without_exposing_details(self):
        with patch.dict(os.environ, {"TICKETMASTER_API_KEY": "test-key"}), patch(
            "app.main.TicketmasterProvider.search", new=AsyncMock(side_effect=RuntimeError("secret upstream detail"))
        ):
            payload = self.client.get("/api/search", params={"q": "Concert", "city": "Toronto"}).json()
        self.assertEqual(payload["mode"], "provider_error")
        self.assertEqual(payload["events"], [])
        ticketmaster = next(source for source in payload["sources"] if source["name"] == "Ticketmaster")
        self.assertEqual(ticketmaster, {"name": "Ticketmaster", "status": "error", "reason": "unexpected", "count": 0})
        self.assertNotIn("secret upstream detail", str(payload))

    def test_live_results_are_grouped_and_priced_only_from_providers(self):
        event = {"slug": "TM9", "provider_event_id": "TM9", "artist": "Raptors vs. Heat", "city": "Toronto", "date": "2027-01-15",
                 "local_time": "19:30", "venue": "Scotiabank Arena", "category": "Sports", "low": None, "high": None, "currency": None,
                 "source": "Ticketmaster", "price_type": "live_official", "url": "https://example.com", "image": "https://img", "status": "onsale"}
        with patch.dict(os.environ, {"TICKETMASTER_API_KEY": "k"}), patch("app.main.TicketmasterProvider.discover", new=AsyncMock(return_value=[event])):
            payload = self.client.get("/api/discover", params={"city": "Toronto", "category": "Sports"}).json()
        self.assertEqual(payload["mode"], "live")
        item = payload["events"][0]
        self.assertIsNone(item["market"]["lowest_published"])
        self.assertEqual(item["image"], "https://img")
        self.assertEqual(item["history_keys"], ["tm9"])

    def test_live_price_snapshots_are_stored(self):
        key = "test-live-event"
        save_event_snapshots([{
            "slug": key,
            "artist": "Test Live Event",
            "source": "Test Provider",
            "price_type": "live_resale",
            "low": 123,
        }])
        history = get_price_history(key)
        self.assertEqual(history[-1]["price"], 123)
        self.assertEqual(history[-1]["price_type"], "live_resale")

    def test_same_performance_is_grouped_across_providers(self):
        records = [
            {"slug": "tm-1", "provider_event_id": "1", "artist": "Phoebe Bridgers", "city": "Toronto", "date": "2027-04-10", "venue": "Massey Hall", "category": "Concerts", "low": 120, "currency": "CAD", "source": "Ticketmaster", "price_type": "live_official", "url": "https://example.com/tm"},
            {"slug": "sg-2", "provider_event_id": "2", "artist": "Phoebe Bridgers Live", "city": "Toronto", "date": "2027-04-10", "venue": "Massey Hall", "category": "Concert", "low": 105, "currency": "CAD", "source": "SeatGeek", "price_type": "live_resale", "url": "https://example.com/sg"},
        ]
        for record in records:
            record["local_time"] = "20:00"
        comparisons = group_comparisons(records)
        self.assertEqual(len(comparisons), 1)
        self.assertEqual(len(comparisons[0]["sources"]), 2)
        self.assertEqual(comparisons[0]["market"]["lowest_published"], 105)
        self.assertEqual(comparisons[0]["market"]["comparison_basis"], "published_minimum_fees_unknown")
        records[1]["currency"] = None
        self.assertIsNone(group_comparisons(records)[0]["market"]["lowest_published"])
        records[1]["local_time"] = "17:00"
        self.assertEqual(len(group_comparisons(records)), 2)

    def test_canonical_key_separates_dates(self):
        first = canonical_event_key({"artist": "Oasis", "city": "Toronto", "date": "2027-08-24"})
        second = canonical_event_key({"artist": "Oasis", "city": "Toronto", "date": "2027-08-25"})
        self.assertNotEqual(first, second)


if __name__ == "__main__":
    unittest.main()

