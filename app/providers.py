from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx

from .http import ProviderError, TTLCache, get_json
from .limits import DailyBudget

logger = logging.getLogger("seatscout.providers")

search_cache = TTLCache(ttl_seconds=float(os.getenv("SEARCH_CACHE_SECONDS", "300")))
# Ticketmaster allows 5,000 requests a day. The price collector needs a few hundred of them.
daily_budgets = {
    "Ticketmaster": DailyBudget(int(os.getenv("TICKETMASTER_DAILY_BUDGET", "4000"))),
    "SeatGeek": DailyBudget(int(os.getenv("SEATGEEK_DAILY_BUDGET", "4000"))),
    "Showpass": DailyBudget(int(os.getenv("SHOWPASS_DAILY_BUDGET", "2000"))),
}
_in_flight: dict[tuple, asyncio.Task] = {}
PAGE_SIZE = 100


async def cached_fetch(provider: str, cache_key: tuple, load) -> list[dict]:
    """Serve from cache, and let simultaneous identical searches share one upstream request."""
    cached = search_cache.get(cache_key)
    if cached is not None:
        return cached
    loop_key = (id(asyncio.get_running_loop()), *cache_key)
    task = _in_flight.get(loop_key)
    if task is None:
        async def run() -> list[dict]:
            if not daily_budgets[provider].spend():
                raise ProviderError(provider, "daily_limit")
            results = await load()
            search_cache.set(cache_key, results)
            return results

        task = asyncio.create_task(run())
        _in_flight[loop_key] = task
        task.add_done_callback(lambda _: _in_flight.pop(loop_key, None))
    # One visitor closing the tab must not cancel the request for the others.
    return await asyncio.shield(task)


def published(amount) -> float | None:
    """Sellers send 0 as a placeholder. Only a positive number is a published price."""
    return amount if isinstance(amount, (int, float)) and amount > 0 else None


def upcoming(events: list[dict]) -> list[dict]:
    """Drop season passes and runs dated in the past. Twelve hours of slack covers every time zone."""
    today = (datetime.now(timezone.utc) - timedelta(hours=12)).date().isoformat()
    return [event for event in events if not event["date"] or event["date"] >= today]


def parse_each(provider: str, records: list, parse_one) -> list[dict]:
    """One malformed record is skipped instead of losing the whole response."""
    out = []
    for record in records or []:
        try:
            out.append(parse_one(record))
        except (KeyError, TypeError, AttributeError, IndexError, ValueError) as exc:
            logger.warning("%s record skipped (%s)", provider, type(exc).__name__)
    return out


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
        self.configured = bool(self.api_key)
        self.transport = transport

    async def _fetch(self, cache_key: tuple, params: dict) -> list[dict]:
        if not self.api_key:
            return []

        async def load() -> list[dict]:
            # Shows that began over three hours ago are no longer useful.
            since = (datetime.now(timezone.utc) - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
            query = {"apikey": self.api_key, "startDateTime": since, **params}
            return upcoming(self._parse(await get_json(self.name, f"{self.base_url}/events.json", query, transport=self.transport)))

        return await cached_fetch(self.name, cache_key, load)

    async def search(self, query: str, city: str | None = None) -> list[dict]:
        params = {"keyword": query, "size": PAGE_SIZE, "sort": "date,asc"}
        if city:
            params["city"] = city
        return await self._fetch((self.name, "search", query.casefold().strip(), (city or "").casefold().strip()), params)

    async def discover(self, city: str, segment: str | None = None) -> list[dict]:
        """Upcoming events in a city, soonest first. segment is a Ticketmaster segment name
        (Music, Sports, Arts & Theatre)."""
        params = {"city": city, "size": PAGE_SIZE, "sort": "date,asc"}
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
        return parse_each(cls.name, (payload.get("_embedded") or {}).get("events"), cls._parse_event)

    @classmethod
    def _parse_event(cls, event: dict) -> dict:
        dates = event.get("dates") or {}
        start = dates.get("start") or {}
        venue = ((event.get("_embedded") or {}).get("venues") or [{}])[0]
        ranges = [price for price in event.get("priceRanges") or [] if published(price.get("min"))]
        classification = (event.get("classifications") or [{}])[0]
        return {
            "slug": event["id"],
            "provider_event_id": event["id"],
            "artist": event["name"],
            "city": (venue.get("city") or {}).get("name", ""),
            "date": start.get("localDate") or "",
            "local_time": (start.get("localTime") or "")[:5] if not start.get("timeTBA") else "",
            "venue": venue.get("name") or "",
            "category": (classification.get("segment") or {}).get("name") or "Live event",
            "genre": (classification.get("genre") or {}).get("name"),
            "status": (dates.get("status") or {}).get("code"),
            "image": cls._image(event.get("images") or []),
            "seatmap": (event.get("seatmap") or {}).get("staticUrl"),
            "low": min((price["min"] for price in ranges), default=None),
            "high": max((price["max"] for price in ranges if published(price.get("max"))), default=None),
            "currency": next((price.get("currency") for price in ranges if price.get("currency")), None),
            "listing_count": None,
            "fees_included": "unknown",
            "url": event.get("url"),
            "source": "Ticketmaster",
            "price_type": "live_official",
        }


class SeatGeekProvider:
    name = "SeatGeek"

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.client_id = os.getenv("SEATGEEK_CLIENT_ID")
        self.configured = bool(self.client_id)
        self.transport = transport

    async def _fetch(self, cache_key: tuple, params: dict) -> list[dict]:
        if not self.client_id:
            return []

        async def load() -> list[dict]:
            query = {"client_id": self.client_id, **params}
            return upcoming(self._parse(await get_json(self.name, "https://api.seatgeek.com/2/events", query, transport=self.transport)))

        return await cached_fetch(self.name, cache_key, load)

    async def search(self, query: str, city: str | None = None) -> list[dict]:
        params = {"q": query, "per_page": PAGE_SIZE, "sort": "datetime_local.asc"}
        if city:
            params["venue.city"] = city
        return await self._fetch((self.name, "search", query.casefold().strip(), (city or "").casefold().strip()), params)

    async def discover(self, city: str, segment: str | None = None) -> list[dict]:
        taxonomy = {"Music": "concert", "Sports": "sports", "Arts & Theatre": "theater"}.get(segment or "")
        params = {"venue.city": city, "per_page": PAGE_SIZE, "sort": "datetime_local.asc"}
        if taxonomy:
            params["taxonomies.name"] = taxonomy
        return await self._fetch((self.name, "discover", city.casefold(), (segment or "").casefold()), params)

    @classmethod
    def _parse(cls, payload: dict) -> list[dict]:
        return parse_each(cls.name, payload.get("events"), cls._parse_event)

    @staticmethod
    def _parse_event(event: dict) -> dict:
        stats = event.get("stats") or {}
        performers = event.get("performers") or [{}]
        venue = event.get("venue") or {}
        starts = event.get("datetime_local") or ""
        return {
            "slug": f"sg-{event['id']}",
            "provider_event_id": str(event["id"]),
            "artist": event["title"],
            "city": venue.get("city") or "",
            "date": starts[:10],
            "local_time": starts[11:16] if not event.get("time_tbd") else "",
            "venue": venue.get("name") or "",
            "category": (event.get("type") or "Live event").replace("_", " ").title(),
            "genre": None,
            "status": None,
            "image": performers[0].get("image"),
            "seatmap": None,
            "low": published(stats.get("lowest_price")),
            "high": published(stats.get("highest_price")),
            "average": published(stats.get("average_price")),
            "currency": None,
            "listing_count": stats.get("listing_count"),
            "fees_included": "unknown",
            "url": event.get("url"),
            "source": "SeatGeek",
            "price_type": "live_resale",
        }


class ShowpassProvider:
    """Showpass's documented public discovery API. It needs no key and publishes totals with fees and tax.
    Docs: https://dev.showpass.com/api/public-api-introduction"""

    name = "Showpass"
    base_url = "https://www.showpass.com/api/public/discovery/"
    # The API filters by distance, not by city name: latitude, longitude, radius in km.
    places = {
        "toronto": "43.6532,-79.3832,30", "montreal": "45.5019,-73.5674,30", "vancouver": "49.2827,-123.1207,30",
        "calgary": "51.0447,-114.0719,30", "ottawa": "45.4215,-75.6972,30", "new york": "40.7128,-74.0060,30",
        "los angeles": "34.0522,-118.2437,40", "chicago": "41.8781,-87.6298,30",
    }
    segments = {"Music": "music", "Sports": "sports", "Arts & Theatre": "arts_and_theatres,comedy"}
    # Showpass also sells memberships, courses and school events. Browsing sticks to things people go out to see.
    going_out = "music,sports,arts_and_theatres,comedy,film_media_and_entertainment,seasonal_and_holiday,food_and_beverage,family_friendly,community_and_culture"
    pages = 2  # 50 events each, the most Showpass returns at once

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.configured = os.getenv("SHOWPASS_ENABLED", "1") != "0"
        self.transport = transport

    async def _fetch(self, cache_key: tuple, city: str | None, params: dict) -> list[dict]:
        place = self.places.get((city or "").casefold().strip())
        if not self.configured or not place:
            return []

        async def load() -> list[dict]:
            since = (datetime.now(timezone.utc) - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%S")
            query = {"point_location": place, "starts_on__gte": since, "ordering": "starts_on", "page_size": 50, **params}
            found: list[dict] = []
            for page in range(1, self.pages + 1):
                payload = await get_json(self.name, self.base_url, {**query, "page": page}, transport=self.transport)
                found += self._parse(payload)
                if not payload.get("next"):
                    break
            return upcoming(found)

        return await cached_fetch(self.name, cache_key, load)

    async def search(self, query: str, city: str | None = None) -> list[dict]:
        return await self._fetch((self.name, "search", query.casefold().strip(), (city or "").casefold().strip()), city, {"search_string": query})

    async def discover(self, city: str, segment: str | None = None) -> list[dict]:
        return await self._fetch((self.name, "discover", city.casefold(), (segment or "").casefold()), city, {"categories": self.segments.get(segment or "", self.going_out)})

    @classmethod
    def _parse(cls, payload: dict) -> list[dict]:
        events = [record for record in payload.get("results") or [] if isinstance(record, dict) and record.get("type") == "event"]
        return parse_each(cls.name, events, cls._parse_event)

    @staticmethod
    def _totals(event: dict) -> tuple[list[float], bool]:
        """Every ticket type's price, and whether all of them are totals with fees and tax."""
        prices, complete = [], True
        for item in event.get("sub_items") or []:
            totals = [published(float(quote["total_price"])) for quotes in (item.get("fees_pricing_info") or {}).values()
                      for quote in quotes.values() if quote.get("total_price")]
            totals = [total for total in totals if total]
            base = published(float(item["price"])) if item.get("price") else None
            if totals:
                prices.append(min(totals))
            elif base:
                prices.append(base)
                complete = False
        return prices, bool(prices) and complete

    @classmethod
    def _parse_event(cls, event: dict) -> dict:
        location, seller = event.get("location") or {}, event.get("venue") or {}
        starts = datetime.fromisoformat(event["starts_on"].replace("Z", "+00:00")).astimezone(ZoneInfo(event.get("timezone") or "America/Toronto"))
        tags = event.get("categories") or []
        category = next((name for tag, name in (("music", "Music"), ("sports", "Sports"), ("arts_and_theatres", "Arts & Theatre"), ("comedy", "Arts & Theatre")) if tag in tags), None)
        prices, complete = cls._totals(event)
        unsure = event.get("date_time_to_be_determined")
        return {
            "slug": f"sp-{event['item_id']}",
            "provider_event_id": str(event["item_id"]),
            "artist": event["name"].strip(),
            "city": location.get("city") or "",
            "date": "" if unsure else starts.date().isoformat(),
            "local_time": "" if unsure else starts.strftime("%H:%M"),
            "venue": location.get("name") or seller.get("name") or "",
            "category": category or (tags[0].replace("_", " ").capitalize() if tags else "Live event"),
            "genre": None,
            "status": "postponed" if "postponed" in (event.get("status") or "") else "soldout" if event.get("sold_out") or event.get("inventory_sold_out") else "onsale",
            "image": event.get("image_banner") or event.get("image"),
            "seatmap": None,
            "low": min(prices, default=None),
            "high": max(prices, default=None),
            "currency": seller.get("currency") if prices else None,
            "listing_count": None,
            "fees_included": "included" if complete else "unknown",
            "url": event.get("frontend_details_url"),
            "source": "Showpass",
            "price_type": "live_official",
        }


def provider_statuses() -> list[ProviderStatus]:
    return [
        ProviderStatus("Ticketmaster", "live" if os.getenv("TICKETMASTER_API_KEY") else "not_configured", bool(os.getenv("TICKETMASTER_API_KEY")), "Official events, links and published price ranges"),
        ProviderStatus("SeatGeek", "live" if os.getenv("SEATGEEK_CLIENT_ID") else "not_configured", bool(os.getenv("SEATGEEK_CLIENT_ID")), "Resale lowest, average and highest listed prices"),
        ProviderStatus("Showpass", "live" if ShowpassProvider().configured else "not_configured", ShowpassProvider().configured, "Official local events with totals that include fees and tax"),
    ]

