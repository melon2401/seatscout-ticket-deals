from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.city import refresh_listings
from app.providers import SeatGeekProvider, ShowpassProvider, TicketmasterProvider
from app.storage import init_db, save_event_snapshots


async def refresh() -> int:
    """Store a price snapshot for every priced upcoming event in the tracked city,
    plus any extra tracked searches. Only real, published prices are stored."""
    load_dotenv()
    city = os.getenv("TRACKED_CITY", "Toronto")
    searches = [item.strip() for item in os.getenv("TRACKED_SEARCHES", "").split(",") if item.strip()]
    captured = 0
    for provider in (TicketmasterProvider(), ShowpassProvider(), SeatGeekProvider()):
        calls = [provider.discover(city, segment) for segment in (None, "Music", "Sports", "Arts & Theatre")]
        calls += [provider.search(query, city) for query in searches]
        for call in calls:
            try:
                captured += save_event_snapshots(await call)
            except Exception as error:
                print(f"{provider.name}: {type(error).__name__}")
    return captured


if __name__ == "__main__":
    init_db()
    count = asyncio.run(refresh())
    print(f"Stored {count} live price snapshots")
    try:
        shows = refresh_listings()
        print("City of Toronto: already fresh" if shows is None else f"City of Toronto: {shows} venue-listed shows")
    except Exception as error:
        print(f"City of Toronto: {type(error).__name__}")
