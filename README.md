# SeatScout

![Tests](https://github.com/melon2401/seatscout-ticket-deals/actions/workflows/tests.yml/badge.svg)

**Live demo:** https://seatscout-ticket-deals.onrender.com (free tier, so the first load can take ~30 s while it wakes up)

Search any artist, team, show or venue and SeatScout pulls live events from Ticketmaster (and SeatGeek when configured), groups the same performance across sellers, labels every price as **live official**, **live resale** or **estimated**, and records prices over time for history charts. No account needed: saved deals live in the browser.

## Architecture

```text
Browser (Jinja + vanilla JS)
   │  /api/search, /api/history/{event}
   ▼
FastAPI ──► provider adapters ──► Ticketmaster Discovery · SeatGeek
   │          retries + backoff, 5-min TTL cache, credential-safe errors
   │          cross-provider matching (venue + date + time + fuzzy title)
   ▼
SQLAlchemy ──► PostgreSQL (Neon) / SQLite locally
   ▲
GitHub Actions, hourly ──► scripts/refresh_prices.py (price snapshots)
```

## Engineering notes

- **Honest data.** Every price carries a `price_type`. When providers return nothing, the demo feed is labelled `estimated` and the API says why (`providers_not_configured`, `no_live_match`, `provider_error`).
- **Resilient providers.** Timeouts, connection errors, HTTP 429 and 5xx are retried with exponential backoff (honouring `Retry-After`); auth failures fail fast. Errors never include the request URL, because API keys travel in the query string.
- **Quota-aware.** Repeated searches are served from a TTL cache, keeping well inside Ticketmaster's free 5,000 requests/day.
- **Tested without the network.** 20 unit tests use `httpx.MockTransport` and a throwaway SQLite database; CI runs them on every push.

## Run locally

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000`.

## Data providers

Copy `.env.example` to `.env` and add supported keys. Without keys, the app transparently uses the built-in demonstration feed. Ticketmaster and SeatGeek adapters are implemented; StubHub and Ticket Evolution are represented as planned partner feeds.

```bash
.venv/bin/python -m unittest -v tests.test_app tests.test_providers
```

Live results are normalized as `live_official` (Ticketmaster), `live_resale` (SeatGeek), or `estimated`. Searches with live prices are saved to the configured database. `GET /api/history/{event_key}` returns stored observations for price-history charts.

## Hourly price snapshots

Set `TRACKED_SEARCHES` to a comma-separated list, then run:

```bash
.venv/bin/python scripts/refresh_prices.py
```

The included `render.yaml` defines a free Python API service. Use a free Neon PostgreSQL database for durable history; unlike Render's free database, Neon does not expire after 30 days. The GitHub Actions workflow in `.github/workflows/refresh-prices.yml` runs the collector hourly at no cost for this public repository.

Add these encrypted secrets in **GitHub → Repository settings → Secrets and variables → Actions**:

- `DATABASE_URL`
- `TICKETMASTER_API_KEY`
- `SEATGEEK_CLIENT_ID`

Add the same three values in Render's Blueprint setup. Never put their values in source files or commits.

After the API is deployed, build the static frontend with its public URL:

```bash
PUBLIC_API_BASE_URL=https://your-api.example.com .venv/bin/python scripts/build_static.py
```

## Static hosted build

```bash
.venv/bin/python scripts/build_static.py
```

This writes the same interface to `dist/` for Sites hosting. Live Python API endpoints require a Python-capable host.
