from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import JSON, DateTime, Float, Integer, MetaData, String, Table, Column, create_engine, delete, select


# Load .env before reading DATABASE_URL. Real environment variables still take precedence.
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./seatscout.db")
if DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg://", 1)
engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,
    connect_args={"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {},
)
metadata = MetaData()
price_snapshots = Table(
    "price_snapshots",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("event_key", String(180), nullable=False, index=True),
    Column("event_name", String(240), nullable=False),
    Column("provider", String(80), nullable=False),
    Column("price_type", String(40), nullable=False),
    Column("price", Float, nullable=False),
    Column("recorded_at", DateTime(timezone=True), nullable=False, index=True),
)

# Listings the collector prepares from files too large for the web server. One row per source.
source_listings = Table(
    "source_listings",
    metadata,
    Column("source", String(80), primary_key=True),
    Column("saved_at", DateTime(timezone=True), nullable=False),
    Column("listings", JSON, nullable=False),
)


def init_db() -> None:
    metadata.create_all(engine)


# Page views reuse cached results, so an unchanged price is stored at most once in this window.
REPEAT_WINDOW = timedelta(minutes=45)


def save_event_snapshots(events: list[dict]) -> int:
    now = datetime.now(timezone.utc)
    rows = []
    for event in events:
        price = event.get("low")
        if price is None or event.get("price_type") == "listed":
            continue
        rows.append({
            "event_key": str(event.get("slug") or event.get("artist", "unknown")).lower(),
            "event_name": event.get("artist", "Unknown event"),
            "provider": event.get("source", "SeatScout"),
            "price_type": event.get("price_type", "unknown"),
            "price": float(price),
            "recorded_at": now,
        })
    if not rows:
        return 0
    with engine.begin() as connection:
        recent = connection.execute(
            select(price_snapshots.c.event_key, price_snapshots.c.provider, price_snapshots.c.price)
            .where(price_snapshots.c.event_key.in_({row["event_key"] for row in rows}))
            .where(price_snapshots.c.recorded_at > now - REPEAT_WINDOW)
            .order_by(price_snapshots.c.recorded_at)
        ).all()
        latest = {(key, provider): price for key, provider, price in recent}
        rows = [row for row in rows if latest.get((row["event_key"], row["provider"])) != row["price"]]
        if rows:
            connection.execute(price_snapshots.insert(), rows)
    return len(rows)


def save_listings(source: str, listings: list[dict]) -> None:
    with engine.begin() as connection:
        connection.execute(delete(source_listings).where(source_listings.c.source == source))
        connection.execute(source_listings.insert(), {"source": source, "saved_at": datetime.now(timezone.utc), "listings": listings})


def get_listings(source: str) -> tuple[datetime | None, list[dict]]:
    with engine.connect() as connection:
        row = connection.execute(select(source_listings).where(source_listings.c.source == source)).mappings().first()
    if row is None:
        return None, []
    saved_at = row["saved_at"]
    return saved_at if saved_at.tzinfo else saved_at.replace(tzinfo=timezone.utc), row["listings"]


def get_price_history(event_key: str, limit: int = 5000) -> list[dict]:
    query = (
        select(price_snapshots)
        .where(price_snapshots.c.event_key == event_key.lower())
        .order_by(price_snapshots.c.recorded_at.desc())
        .limit(limit)
    )
    with engine.connect() as connection:
        rows = connection.execute(query).mappings().all()
    return [
        {
            "provider": row["provider"],
            "price_type": row["price_type"],
            "price": row["price"],
            "recorded_at": row["recorded_at"].isoformat(),
        }
        for row in reversed(rows)
    ]
