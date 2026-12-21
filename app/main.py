from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .http import ProviderError
from .normalization import group_comparisons
from .providers import SeatGeekProvider, TicketmasterProvider, provider_statuses
from .storage import get_price_history, init_db, save_event_snapshots

logger = logging.getLogger("seatscout.providers")

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

app = FastAPI(title="SeatScout", version="0.3.0")
allowed_origins = [origin.strip() for origin in os.getenv("ALLOWED_ORIGINS", "http://127.0.0.1:8000").split(",") if origin.strip()]
app.add_middleware(CORSMiddleware, allow_origins=allowed_origins, allow_methods=["GET"], allow_headers=["*"])
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
templates = Jinja2Templates(directory=ROOT / "templates")
init_db()

SEGMENTS = {"All": None, "Music": "Music", "Sports": "Sports", "Arts & Theatre": "Arts & Theatre"}


@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    return templates.TemplateResponse(request, "index.html", {"api_base": os.getenv("PUBLIC_API_BASE_URL", "")})


@app.get("/api/health")
async def health():
    return {"status": "ok", "service": "seatscout", "version": app.version}


async def _gather(call) -> tuple[list[dict], list[dict]]:
    """Run one provider call per configured provider. Returns (events, source statuses)."""
    events: list[dict] = []
    sources: list[dict] = []
    for provider in (TicketmasterProvider(), SeatGeekProvider()):
        configured = bool(getattr(provider, "api_key", None) or getattr(provider, "client_id", None))
        if not configured:
            sources.append({"name": provider.name, "status": "not_configured", "count": 0})
            continue
        try:
            found = await call(provider)
            events.extend(found)
            sources.append({"name": provider.name, "status": "live" if found else "no_match", "count": len(found)})
        except ProviderError as exc:
            # ProviderError never contains the request URL, whose query string holds credentials.
            logger.warning("%s request failed: %s (status %s)", exc.provider, exc.reason, exc.status)
            sources.append({"name": provider.name, "status": "error", "reason": exc.reason, "count": 0})
        except Exception as exc:
            logger.warning("%s request failed (%s)", provider.name, type(exc).__name__)
            sources.append({"name": provider.name, "status": "error", "reason": "unexpected", "count": 0})
    return events, sources


def _respond(events: list[dict], sources: list[dict]) -> dict:
    fetched_at = datetime.now(timezone.utc).isoformat()
    if events:
        save_event_snapshots(events)
        return {"mode": "live", "fetched_at": fetched_at, "events": group_comparisons(events), "sources": sources}
    if any(source["status"] == "error" for source in sources):
        mode = "provider_error"
    elif all(source["status"] == "not_configured" for source in sources):
        mode = "providers_not_configured"
    else:
        mode = "no_results"
    return {"mode": mode, "fetched_at": fetched_at, "events": [], "sources": sources}


@app.get("/api/search")
async def search(q: str = Query("", max_length=120), city: str | None = Query(None, max_length=80)):
    query = q.strip()
    if not query:
        return {"mode": "no_results", "events": [], "sources": []}
    events, sources = await _gather(lambda provider: provider.search(query, city))
    return _respond(events, sources)


@app.get("/api/discover")
async def discover(city: str = Query("Toronto", max_length=80), category: str = Query("All", max_length=40)):
    segment = SEGMENTS.get(category)
    events, sources = await _gather(lambda provider: provider.discover(city, segment))
    return _respond(events, sources)


@app.get("/api/history/{event_key}")
async def price_history(event_key: str):
    snapshots = get_price_history(event_key)
    return {"event_key": event_key, "snapshots": snapshots, "count": len(snapshots)}


@app.get("/api/providers")
async def providers():
    return {"providers": [status.__dict__ for status in provider_statuses()]}
