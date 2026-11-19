from __future__ import annotations

import asyncio
import hashlib
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, Path as PathParam, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException

from .city import CityOfTorontoProvider
from .http import ProviderError
from .limits import RateLimiter, client_id
from .normalization import group_comparisons
from .providers import SeatGeekProvider, ShowpassProvider, TicketmasterProvider, provider_statuses
from .storage import get_price_history, init_db, save_event_snapshots

logger = logging.getLogger("seatscout.providers")

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

app = FastAPI(title="SeatScout", version="0.6.0")
allowed_origins = [origin.strip() for origin in os.getenv("ALLOWED_ORIGINS", "http://127.0.0.1:8000").split(",") if origin.strip()]
app.add_middleware(CORSMiddleware, allow_origins=allowed_origins, allow_methods=["GET"], allow_headers=["*"])
app.add_middleware(GZipMiddleware, minimum_size=800)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
templates = Jinja2Templates(directory=ROOT / "templates")

try:
    init_db()
except Exception as exc:  # The site still works without history while the database is unreachable.
    logger.error("Database unavailable at startup (%s)", type(exc).__name__)

SITE_URL = os.getenv("SITE_URL", "https://seatscout-ticket-deals.onrender.com").rstrip("/")
API_BASE = os.getenv("PUBLIC_API_BASE_URL", "").rstrip("/")
# Asset links carry a hash of the files, so browsers can cache them for a year and still update on deploy.
ASSET_VERSION = hashlib.sha256(b"".join(path.read_bytes() for path in sorted((ROOT / "static").iterdir()) if path.is_file())).hexdigest()[:10]
templates.env.globals.update(asset=lambda name: f"/static/{name}?v={ASSET_VERSION}", site_url=SITE_URL, api_base=API_BASE)

search_limit = RateLimiter(int(os.getenv("SEARCHES_PER_MINUTE", "40")))
history_limit = RateLimiter(int(os.getenv("HISTORY_PER_MINUTE", "120")))
LIMITED_PATHS = {"/api/search": search_limit, "/api/discover": search_limit}

SECURITY_HEADERS = {
    "Content-Security-Policy": "; ".join([
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
        "font-src https://fonts.gstatic.com",
        "img-src 'self' https: data:",
        f"connect-src 'self' {API_BASE}".strip(),
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ]),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), geolocation=(), microphone=()",
    "Strict-Transport-Security": "max-age=31536000",
}


@app.middleware("http")
async def guard(request: Request, call_next):
    path = request.url.path
    limiter = history_limit if path.startswith("/api/history/") else LIMITED_PATHS.get(path)
    wait = limiter.retry_after(client_id(request)) if limiter else 0
    if wait:
        response: Response = JSONResponse({"mode": "rate_limited", "retry_after": wait, "events": [], "sources": []}, status_code=429, headers={"Retry-After": str(wait)})
    else:
        response = await call_next(request)
    # The generated API docs load their own scripts from a CDN.
    for name, value in SECURITY_HEADERS.items():
        if name != "Content-Security-Policy" or path not in ("/docs", "/redoc"):
            response.headers.setdefault(name, value)
    if path.startswith("/static/"):
        versioned = request.query_params.get("v") == ASSET_VERSION
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable" if versioned and response.status_code == 200 else "no-cache"
    elif path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    if exc.status_code == 404 and not request.url.path.startswith(("/api/", "/static/")):
        return templates.TemplateResponse(request, "404.html", status_code=404)
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)


SEGMENTS = {"All": None, "Music": "Music", "Sports": "Sports", "Arts & Theatre": "Arts & Theatre"}


@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    return templates.TemplateResponse(request, "index.html")


@app.get("/privacy", response_class=HTMLResponse)
async def privacy(request: Request):
    return templates.TemplateResponse(request, "privacy.html")


@app.get("/robots.txt", response_class=PlainTextResponse)
async def robots():
    return f"User-agent: *\nDisallow: /api/\nSitemap: {SITE_URL}/sitemap.xml\n"


@app.get("/sitemap.xml")
async def sitemap():
    urls = "".join(f"<url><loc>{SITE_URL}{path}</loc></url>" for path in ("/", "/privacy"))
    return Response(f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>', media_type="application/xml")


@app.api_route("/api/health", methods=["GET", "HEAD"])
async def health():
    return {"status": "ok", "service": "seatscout", "version": app.version}


async def _ask(provider, call) -> tuple[list[dict], dict]:
    if not provider.configured:
        return [], {"name": provider.name, "status": "not_configured", "count": 0}
    try:
        found = await call(provider)
        return found, {"name": provider.name, "status": "live" if found else "no_match", "count": len(found)}
    except ProviderError as exc:
        # ProviderError never contains the request URL, whose query string holds credentials.
        logger.warning("%s request failed: %s (status %s)", exc.provider, exc.reason, exc.status)
        return [], {"name": provider.name, "status": "error", "reason": exc.reason, "count": 0}
    except Exception as exc:
        logger.warning("%s request failed (%s)", provider.name, type(exc).__name__)
        return [], {"name": provider.name, "status": "error", "reason": "unexpected", "count": 0}


async def _gather(call, city: str | None) -> tuple[list[dict], list[dict]]:
    """Ask every provider at the same time. Returns (events, source statuses)."""
    providers = [TicketmasterProvider(), ShowpassProvider(), SeatGeekProvider()]
    if CityOfTorontoProvider.covers(city):
        providers.insert(2, CityOfTorontoProvider())
    answers = await asyncio.gather(*(_ask(provider, call) for provider in providers))
    return [event for found, _ in answers for event in found], [status for _, status in answers]


async def _respond(events: list[dict], sources: list[dict]) -> dict:
    fetched_at = datetime.now(timezone.utc).isoformat()
    if events:
        try:
            await run_in_threadpool(save_event_snapshots, events)
        except Exception as exc:  # A database problem must not hide live events.
            logger.error("Snapshots not saved (%s)", type(exc).__name__)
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
    events, sources = await _gather(lambda provider: provider.search(query, city), city)
    return await _respond(events, sources)


@app.get("/api/discover")
async def discover(city: str = Query("Toronto", max_length=80), category: str = Query("All", max_length=40)):
    segment = SEGMENTS.get(category)
    events, sources = await _gather(lambda provider: provider.discover(city, segment), city)
    return await _respond(events, sources)


@app.get("/api/history/{event_key}")
async def price_history(event_key: str = PathParam(max_length=180)):
    try:
        snapshots = await run_in_threadpool(get_price_history, event_key)
    except Exception as exc:
        logger.error("History unavailable (%s)", type(exc).__name__)
        return JSONResponse({"detail": "history_unavailable"}, status_code=503)
    return {"event_key": event_key, "snapshots": snapshots, "count": len(snapshots)}


@app.get("/api/providers")
async def providers():
    return {"providers": [status.__dict__ for status in provider_statuses()]}
