# SeatScout

**Project timeline.** Development ran from April through July 2026, picked up in September and October, and wrapped up in November. Testing ran alongside development.

![Tests](https://github.com/melon2401/seatscout-ticket-deals/actions/workflows/tests.yml/badge.svg)

**Live demo:** https://seatscout-ticket-deals.onrender.com (free tier, so the first load can take ~30 s while it wakes up)

Browse upcoming events in a city or search any artist, team, show or venue. SeatScout pulls live events from Ticketmaster and Showpass (and SeatGeek when configured), groups the same performance across sellers, shows only prices the sellers actually publish, and charts price history from snapshots it records itself. No account needed: saved events live in the browser.

## Architecture

```text
Browser (Jinja + vanilla JS)
   │  /api/search, /api/history/{event}
   ▼
FastAPI ──► provider adapters ──► Ticketmaster Discovery · Showpass · SeatGeek
   │          retries + backoff, 5-min TTL cache, credential-safe errors
   │          cross-provider matching (venue + date + time + fuzzy title)
   ▼
SQLAlchemy ──► PostgreSQL (Neon) / SQLite locally
   ▲
GitHub Actions, scheduled ──► scripts/refresh_prices.py (price snapshots)
```

## Engineering notes

- **No invented data.** There is no demo feed or estimated price anywhere. Every price carries a `price_type` (`live_official` or `live_resale`); when a seller publishes no price the UI says so and links to the seller. Empty results explain why (`no_results`, `provider_error`, `providers_not_configured`). Price history charts only recorded observations.
- **Resilient providers.** Timeouts, connection errors, HTTP 429 and 5xx are retried with exponential backoff (honouring `Retry-After`); auth failures fail fast. Errors never include the request URL, because API keys travel in the query string.
- **Quota-aware.** Repeated searches are served from a TTL cache, keeping well inside Ticketmaster's free 5,000 requests/day.
- **Limits per visitor.** 40 searches a minute each, one shared upstream request for identical searches, and a daily cap below the provider's own.
- **Fails softly.** A database outage hides price history but not live events. Malformed provider records are skipped.
- **Motion is optional.** `static/motion.js` is decoration only, off for reduced motion, and pointer effects are off on touch screens.
- **Tested without the network.** The unit tests use `httpx.MockTransport` and a throwaway SQLite database; CI runs them on every push.

## Run locally

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000`.

## Data providers

Copy `.env.example` to `.env` and add `TICKETMASTER_API_KEY` and, optionally, `SEATGEEK_CLIENT_ID`. Without keys the app shows no events rather than placeholder data.

```bash
.venv/bin/python -m unittest -v tests.test_app tests.test_providers tests.test_hardening
```

Live results are normalized as `live_official` (Ticketmaster and Showpass) or `live_resale` (SeatGeek). Shows from the City of Toronto’s open event calendar are `listed`: the price came from the venue, not a live feed. `GET /api/discover?city=Toronto&category=Music` lists upcoming events. Searches with live prices are saved to the configured database. `GET /api/history/{event_key}` returns stored observations for price-history charts.

## Price snapshots

Set `TRACKED_SEARCHES` to a comma-separated list, then run:

```bash
.venv/bin/python scripts/refresh_prices.py
```

The included `render.yaml` defines a free Python API service. Use a free Neon PostgreSQL database for durable history; unlike Render's free database, Neon does not expire after 30 days. The GitHub Actions workflow in `.github/workflows/refresh-prices.yml` is scheduled hourly at no cost for this public repository. GitHub delays scheduled jobs, so in practice it runs every 3 to 10 hours.

Add these encrypted secrets in **GitHub → Repository settings → Secrets and variables → Actions**:

- `DATABASE_URL`
- `TICKETMASTER_API_KEY`
- `SEATGEEK_CLIENT_ID`

Add the same three values in Render's Blueprint setup. Never put their values in source files or commits.
