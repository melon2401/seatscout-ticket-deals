from __future__ import annotations

import os
from dataclasses import dataclass

import httpx

from .http import TTLCache, get_json

search_cache = TTLCache(ttl_seconds=float(os.getenv("SEARCH_CACHE_SECONDS", "300")))


@dataclass
class ProviderStatus:
    name: str
    mode: str
    ready: bool
    detail: str


class TicketmasterProvider:
    name = "Ticketmaster"
    base_url = "https://app.ticketmaster.com/discovery/v2"

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.api_key = os.getenv("TICKETMASTER_API_KEY")
        self.transport = transport

    async def _fetch(self, cache_key: tuple, params: dict) -> list[dict]:
        if not self.api_key:
            return []
        cached = search_cache.get(cache_key)
        if cached is not None:
            return cached
        payload = await get_json(self.name, f"{self.base_url}/events.json", {"apikey": self.api_key, **params}, transport=self.transport)
        results = self._parse(payload)
        search_cache.set(cache_key, results)
        return results

    async def search(self, query: str, city: str | None = None) -> list[dict]:
        params = {"keyword": query, "size": 20, "sort": "date,asc"}
        if city:
            params["city"] = city
        return await self._fetch((self.name, "search", query.casefold().strip(), (city or "").casefold().strip()), params)

    async def discover(self, city: str, segment: str | None = None) -> list[dict]:
        """Upcoming events in a city, soonest first. segment is a Ticketmaster segment name
        (Music, Sports, Arts & Theatre)."""
        params = {"city": city, "size": 24, "sort": "date,asc"}
        if segment:
            params["classificationName"] = segment
        return await self._fetch((self.name, "discover", city.casefold(), (segment or "").casefold()), params)

    @staticmethod
    def _image(images: list[dict]) -> str | None:
        wide = [img for img in images if img.get("ratio") == "16_9" and img.get("url")]
        pool = wide or [img for img in images if img.get("url")]
        if not pool:
            return None
        return min(pool, key=lambda img: abs((img.get("width") or 0) - 640))["url"]

    @classmethod
    def _parse(cls, payload: dict) -> list[dict]:
        out = []
        for event in payload.get("_embedded", {}).get("events", []):
            start = event.get("dates", {}).get("start", {})
            venue = event.get("_embedded", {}).get("venues", [{}])[0]
            ranges = [price for price in event.get("priceRanges", []) if price.get("min") is not None]
            classification = (event.get("classifications") or [{}])[0]
            out.append({
                "slug": event["id"],
                "provider_event_id": event["id"],
                "artist": event["name"],
                "city": venue.get("city", {}).get("name", ""),
                "date": start.get("localDate", ""),
                "local_time": (start.get("localTime") or "")[:5] if not start.get("timeTBA") else "",
                "venue": venue.get("name", ""),
                "category": classification.get("segment", {}).get("name") or "Live event",
                "genre": classification.get("genre", {}).get("name"),
                "status": event.get("dates", {}).get("status", {}).get("code"),
                "image": cls._image(event.get("images", [])),
                "seatmap": event.get("seatmap", {}).get("staticUrl"),
                "low": min((price["min"] for price in ranges), default=None),
                "high": max((price.get("max") for price in ranges if price.get("max") is not None), default=None),
                "currency": next((price.get("currency") for price in ranges if price.get("currency")), None),
                "listing_count": None,
                "fees_included": "unknown",
                "url": event.get("url"),
                "source": "Ticketmaster",
                "price_type": "live_official",
            })
        return out


class SeatGeekProvider:
    name = "SeatGeek"

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.client_id = os.getenv("SEATGEEK_CLIENT_ID")
        self.transport = transport

    async def _fetch(self, cache_key: tuple, params: dict) -> list[dict]:
        if not self.client_id:
            return []
        cached = search_cache.get(cache_key)
        if cached is not None:
            return cached
        payload = await get_json(self.name, "https://api.seatgeek.com/2/events", {"client_id": self.client_id, **params}, transport=self.transport)
        results = self._parse(payload)
        search_cache.set(cache_key, results)
        return results

    async def search(self, query: str, city: str | None = None) -> list[dict]:
        params = {"q": query, "per_page": 20, "sort": "datetime_local.asc"}
        if city:
            params["venue.city"] = city
        return await self._fetch((self.name, "search", query.casefold().strip(), (city or "").casefold().strip()), params)

    async def discover(self, city: str, segment: str | None = None) -> list[dict]:
        taxonomy = {"Music": "concert", "Sports": "sports", "Arts & Theatre": "theater"}.get(segment or "")
        params = {"venue.city": city, "per_page": 24, "sort": "datetime_local.asc"}
        if taxonomy:
            params["taxonomies.name"] = taxonomy
        return await self._fetch((self.name, "discover", city.casefold(), (segment or "").casefold()), params)

    @staticmethod
    def _parse(payload: dict) -> list[dict]:
        out = []
        for event in payload.get("events", []):
            stats = event.get("stats") or {}
            performers = event.get("performers") or [{}]
            out.append({
                "slug": f"sg-{event['id']}",
                "provider_event_id": str(event["id"]),
                "artist": event["title"],
                "city": event.get("venue", {}).get("city", ""),
                "date": event.get("datetime_local", "")[:10],
                "local_time": event.get("datetime_local", "")[11:16] if not event.get("time_tbd") else "",
                "venue": event.get("venue", {}).get("name", ""),
                "category": (event.get("type") or "Live event").replace("_", " ").title(),
                "genre": None,
                "status": None,
                "image": performers[0].get("image"),
                "seatmap": None,
                "low": stats.get("lowest_price"),
                "high": stats.get("highest_price"),
                "average": stats.get("average_price"),
                "currency": None,
                "listing_count": stats.get("listing_count"),
                "fees_included": "unknown",
                "url": event.get("url"),
                "source": "SeatGeek",
                "price_type": "live_resale",
            })
        return out


def provider_statuses() -> list[ProviderStatus]:
    return [
        ProviderStatus("Ticketmaster", "live" if os.getenv("TICKETMASTER_API_KEY") else "not_configured", bool(os.getenv("TICKETMASTER_API_KEY")), "Official events, links and published price ranges"),
        ProviderStatus("SeatGeek", "live" if os.getenv("SEATGEEK_CLIENT_ID") else "not_configured", bool(os.getenv("SEATGEEK_CLIENT_ID")), "Resale lowest, average and highest listed prices"),
    ]

