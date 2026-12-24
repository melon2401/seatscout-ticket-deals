"""Shows from the City of Toronto's Festivals & Events open data.

Organizers type these prices in when they submit an event, so they are published but not live.
They carry price_type "listed", are never ranked against live prices and never enter price history.
Dataset: https://open.toronto.ca/dataset/festivals-events/ (Open Government Licence - Toronto)
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
from fastapi.concurrency import run_in_threadpool

from .http import ProviderError
from .normalization import normalized_text
from .providers import parse_each, published, search_cache
from .storage import get_listings, save_listings

NAME = "City of Toronto"
FEED = ("https://ckan0.cf.opendata.inter.prod-toronto.ca/dataset/9201059e-43ed-4369-885e-0b867652feac"
        "/resource/8900fdb2-7f6c-4f50-8581-b463311ff05d/download/file.json")
ZONE = ZoneInfo("America/Toronto")
STAGE = {"Theatre", "Comedy", "Dance", "Live Performances"}
REFRESH_AFTER = timedelta(hours=20)
TOO_OLD = timedelta(days=7)
NEXT_SHOWS = 4  # A long run would otherwise fill the whole list.


def _category(tags: list[str]) -> str | None:
    if "Theatre" in tags or "Comedy" in tags or "Dance" in tags:
        return "Arts & Theatre"
    if "Music" in tags:
        return "Music"
    if "Sports" in tags:
        return "Sports"
    return "Arts & Theatre" if STAGE & set(tags) else None


def _amount(value) -> float | None:
    try:
        return published(float(value))
    except (TypeError, ValueError):
        return None


def _parse_show(record: dict) -> dict | None:
    category = _category(record.get("event_category") or [])
    low = next((price for price in (_amount(record.get(field)) for field in ("event_price_low", "event_price", "event_price_adult")) if price), None)
    link = next((url for url in (record.get("ticket_website"), record.get("event_website")) if (url or "").startswith(("https://", "http://"))), None)
    if record.get("event_status") != "Approved" or not category or not low or not link:
        return None
    starts = sorted({show["date"] for show in record.get("event_dates") or []})
    high = _amount(record.get("event_price_high"))
    return {
        "id": record["submission_id"], "title": record["event_name"].strip(), "category": category,
        "venue": ((record.get("event_locations") or [{}])[0].get("location_name") or "").strip(),
        "starts": [datetime.fromtimestamp(start / 1000, ZONE).strftime("%Y-%m-%dT%H:%M") for start in starts],
        "low": low, "high": high if high and high >= low else None, "url": link,
    }


def parse_feed(records: list[dict]) -> list[dict]:
    """The feed repeats an event for every day it runs. Keep each upcoming, priced show once."""
    today = datetime.now(ZONE).strftime("%Y-%m-%d")
    unique = {record.get("submission_id"): record for record in records if (record.get("calendar_date") or "") >= today}
    return [show for show in parse_each(NAME, list(unique.values()), _parse_show) if show and show["starts"]]


def refresh_listings() -> int | None:
    """Run by the price collector. The file is over 250 MB, too much for the web server."""
    saved_at, shows = get_listings(NAME)
    if saved_at and shows and datetime.now(timezone.utc) - saved_at < REFRESH_AFTER:
        return None
    with tempfile.TemporaryFile() as file:
        with httpx.stream("GET", FEED, timeout=60, follow_redirects=True) as response:
            response.raise_for_status()
            for chunk in response.iter_bytes():
                file.write(chunk)
        file.seek(0)
        shows = parse_feed(json.load(file)["value"])
    if shows:  # An empty or changed feed must not wipe good listings.
        save_listings(NAME, shows)
    return len(shows)


class CityOfTorontoProvider:
    name = NAME

    def __init__(self) -> None:
        self.configured = os.getenv("CITY_LISTINGS_ENABLED", "1") != "0"

    @staticmethod
    def covers(city: str | None) -> bool:
        return (city or "toronto").casefold().strip() == "toronto"

    async def _shows(self) -> list[dict]:
        key = (self.name, "listings")
        events = search_cache.get(key)
        if events is None:
            try:
                saved_at, shows = await run_in_threadpool(get_listings, self.name)
            except Exception as exc:
                raise ProviderError(self.name, "database") from exc
            fresh = saved_at and datetime.now(timezone.utc) - saved_at < TOO_OLD
            events = [event for show in shows for event in self._events(show)] if fresh else []
            search_cache.set(key, events)
        return events

    def _events(self, show: dict) -> list[dict]:
        since = (datetime.now(ZONE) - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M")
        starts = [start for start in show["starts"] if start >= since][:NEXT_SHOWS]
        return [{
            "slug": f"to-{show['id']}-{start}", "provider_event_id": show["id"], "artist": show["title"],
            "city": "Toronto", "venue": show["venue"], "date": start[:10],
            "local_time": "" if start.endswith("T00:00") else start[11:],
            "category": show["category"], "genre": None, "status": None, "image": None, "seatmap": None,
            "low": show["low"], "high": show["high"], "currency": "CAD", "listing_count": None,
            "fees_included": "unknown", "url": show["url"], "source": self.name, "price_type": "listed",
        } for start in starts]

    async def discover(self, city: str, segment: str | None = None) -> list[dict]:
        if not self.covers(city):
            return []
        return [event for event in await self._shows() if not segment or event["category"] == segment]

    async def search(self, query: str, city: str | None = None) -> list[dict]:
        words = normalized_text(query).split()
        if not self.covers(city) or not words:
            return []
        return [event for event in await self._shows() if all(word in normalized_text(f"{event['artist']} {event['venue']}") for word in words)]
