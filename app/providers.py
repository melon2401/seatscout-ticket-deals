from __future__ import annotations

import os
from dataclasses import dataclass
from difflib import SequenceMatcher

import httpx

from .data import EVENTS, OFFERS
from .http import TTLCache, get_json

search_cache = TTLCache(ttl_seconds=float(os.getenv("SEARCH_CACHE_SECONDS", "300")))


@dataclass
class ProviderStatus:
    name: str
    mode: str
    ready: bool
    detail: str


class DemoProvider:
    name = "SeatScout demo feed"

    async def search(self, query: str) -> list[dict]:
        needle = query.casefold().strip()
        if not needle:
            return EVENTS
        indexed = [
            (event, " ".join([event["artist"], event["city"], event["venue"], event["category"]]).casefold())
            for event in EVENTS
        ]
        direct = [event for event, haystack in indexed if needle in haystack]
        if direct:
            return direct
        scored = [
            (max(SequenceMatcher(None, needle, term.casefold()).ratio() for term in [event["artist"], event["venue"], event["city"]]), event)
            for event, _ in indexed
        ]
        return [event for score, event in sorted(scored, key=lambda item: item[0], reverse=True) if score >= 0.62]

    async def offers(self, _event_slug: str) -> list[dict]:
        return OFFERS


class TicketmasterProvider:
    name = "Ticketmaster"
    base_url = "https://app.ticketmaster.com/discovery/v2"

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.api_key = os.getenv("TICKETMASTER_API_KEY")
        self.transport = transport

    async def search(self, query: str, city: str | None = None) -> list[dict]:
        if not self.api_key:
            return []
        key = (self.name, query.casefold().strip(), (city or "").casefold().strip())
        cached = search_cache.get(key)
        if cached is not None:
            return cached
        params = {"apikey": self.api_key, "keyword": query, "size": 20}
        if city:
            params["city"] = city
        payload = await get_json(self.name, f"{self.base_url}/events.json", params, transport=self.transport)
        results = self._parse(payload)
        search_cache.set(key, results)
        return results

    @staticmethod
    def _parse(payload: dict) -> list[dict]:
        events = payload.get("_embedded", {}).get("events", [])
        return [{
            "slug": event["id"],
            "provider_event_id": event["id"],
            "artist": event["name"],
            "city": event.get("_embedded", {}).get("venues", [{}])[0].get("city", {}).get("name", ""),
            "date": event.get("dates", {}).get("start", {}).get("localDate", ""),
            "local_time": (event.get("dates", {}).get("start", {}).get("localTime") or "")[:5] if not event.get("dates", {}).get("start", {}).get("timeTBA") else "",
            "venue": event.get("_embedded", {}).get("venues", [{}])[0].get("name", ""),
            "category": "Live event",
            "low": min((price.get("min") for price in event.get("priceRanges", []) if price.get("min") is not None), default=None),
            "currency": next((price.get("currency") for price in event.get("priceRanges", []) if price.get("currency")), None),
            "fees_included": "unknown",
            "change": None,
            "url": event.get("url"),
            "source": "Ticketmaster",
            "price_type": "live_official",
        } for event in events]


class SeatGeekProvider:
    name = "SeatGeek"

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.client_id = os.getenv("SEATGEEK_CLIENT_ID")
        self.transport = transport

    async def search(self, query: str, city: str | None = None) -> list[dict]:
        if not self.client_id:
            return []
        key = (self.name, query.casefold().strip(), (city or "").casefold().strip())
        cached = search_cache.get(key)
        if cached is not None:
            return cached
        params = {"client_id": self.client_id, "q": query, "per_page": 20}
        if city:
            params["venue.city"] = city
        payload = await get_json(self.name, "https://api.seatgeek.com/2/events", params, transport=self.transport)
        results = self._parse(payload)
        search_cache.set(key, results)
        return results

    @staticmethod
    def _parse(payload: dict) -> list[dict]:
        return [{
            "slug": f"sg-{event['id']}",
            "provider_event_id": str(event["id"]),
            "artist": event["title"],
            "city": event.get("venue", {}).get("city", ""),
            "date": event.get("datetime_local", "")[:10],
            "local_time": event.get("datetime_local", "")[11:16] if not event.get("time_tbd") else "",
            "venue": event.get("venue", {}).get("name", ""),
            "category": event.get("type", "Live event").replace("_", " ").title(),
            "low": event.get("stats", {}).get("lowest_price"),
            "currency": None,
            "fees_included": "unknown",
            "change": None,
            "url": event.get("url"),
            "source": "SeatGeek",
            "price_type": "live_resale",
        } for event in payload.get("events", [])]


def provider_statuses() -> list[ProviderStatus]:
    return [
        ProviderStatus("Ticketmaster", "live" if os.getenv("TICKETMASTER_API_KEY") else "demo", bool(os.getenv("TICKETMASTER_API_KEY")), "Event discovery and official links"),
        ProviderStatus("SeatGeek", "live" if os.getenv("SEATGEEK_CLIENT_ID") else "demo", bool(os.getenv("SEATGEEK_CLIENT_ID")), "Event data and market statistics"),
        ProviderStatus("StubHub", "planned", False, "Partner approval required"),
        ProviderStatus("Ticket Evolution", "planned", False, "Commercial inventory feed"),
    ]

