from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from difflib import SequenceMatcher
from functools import lru_cache


@lru_cache(maxsize=8192)
def normalized_text(value: str | None) -> str:
    text = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()


def canonical_event_key(event: dict) -> str:
    fields = [normalized_text(event.get(field)) for field in ("artist", "city", "venue", "date", "local_time")]
    if not all(fields):
        fields.extend([event.get("source"), event.get("slug")])
    return "event-" + hashlib.sha256(json.dumps(fields).encode()).hexdigest()[:32]


def _same_performance(left: dict, right: dict) -> bool:
    if left.get("source") == right.get("source"):
        return False
    for field in ("city", "date", "local_time"):
        if not normalized_text(left.get(field)) or normalized_text(left.get(field)) != normalized_text(right.get(field)):
            return False
    left_venue, right_venue = normalized_text(left.get("venue")), normalized_text(right.get("venue"))
    if not left_venue or not right_venue:
        return False
    # Venue-listed shows are typed by hand, so "Hugh's Room Live" may stand for "Hugh's Room".
    by_hand = "listed" in (left.get("price_type"), right.get("price_type"))
    if left_venue != right_venue and not (by_hand and (left_venue.startswith(right_venue + " ") or right_venue.startswith(left_venue + " "))):
        return False
    left_title = normalized_text(left.get("artist"))
    right_title = normalized_text(right.get("artist"))
    return bool(left_title and right_title and SequenceMatcher(None, left_title, right_title).ratio() >= 0.82)


def group_comparisons(events: list[dict]) -> list[dict]:
    # An event joins a group only when it matches everyone in it, and each seller appears once.
    matches = [[other for other in events if _same_performance(event, other)] for event in events]
    groups: list[list[dict]] = []
    grouped: set[int] = set()
    for event, others in zip(events, matches):
        if id(event) in grouped:
            continue
        group = [event, *others]
        sellers = {item.get("source") for item in group}
        mutual = all(_same_performance(left, right) for index, left in enumerate(group) for right in group[index + 1:])
        exclusive = all(sum(_same_performance(item, other) for other in events) == len(group) - 1 for item in group)
        if len(sellers) != len(group) or not mutual or not exclusive:
            group = [event]
        grouped.update(id(item) for item in group)
        groups.append(group)

    comparisons = []
    for group in groups:
        first = min(group, key=lambda event: (event.get("price_type") == "listed", event.get("source") != "Ticketmaster", event.get("slug", "")))
        currencies = {event.get("currency") for event in group if event.get("currency")}
        priced = [event for event in group if event.get("low") is not None]
        # A price the venue typed in earlier must not beat a live one.
        priced = [event for event in priced if event.get("price_type") != "listed"] or priced
        same_currency = len(currencies) == 1 and all(event.get("currency") in currencies for event in priced)
        sources = [{
            "provider": event.get("source"),
            "provider_event_id": event.get("provider_event_id") or event.get("slug"),
            "url": event.get("url"),
            "price_type": event.get("price_type"),
            "published_minimum": event.get("low"),
            "published_maximum": event.get("high"),
            "average": event.get("average"),
            "listing_count": event.get("listing_count"),
            "currency": event.get("currency"),
            "fees_included": event.get("fees_included", "unknown"),
        } for event in sorted(group, key=lambda item: (item.get("low") is None, item.get("price_type") == "listed", item.get("low") or 0))]
        comparisons.append({
            "event_key": canonical_event_key(first) if len(group) > 1 else first.get("slug"),
            "title": first.get("artist"),
            "city": first.get("city"),
            "venue": first.get("venue"),
            "date": first.get("date"),
            "local_time": first.get("local_time"),
            "category": first.get("category"),
            "genre": first.get("genre"),
            "status": first.get("status"),
            "image": next((event.get("image") for event in group if event.get("image")), None),
            "seatmap": next((event.get("seatmap") for event in group if event.get("seatmap")), None),
            "history_keys": [str(event.get("slug")).lower() for event in group if event.get("slug")],
            "sources": sources,
            "market": {
                "lowest_published": min((event["low"] for event in priced), default=None) if same_currency else None,
                "currency": next(iter(currencies), None) if same_currency else None,
                "comparison_basis": "published_minimum_fees_unknown" if priced and same_currency else "not_comparable",
                "fees_included": "unknown",
            },
        })
    return sorted(comparisons, key=lambda item: (item["date"] or "9999", item["local_time"] or "99"))
