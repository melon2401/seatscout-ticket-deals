# SeatScout: project brief

Read this before working on SeatScout. Keep it short and current. Full history lives in git and in the archived Codex chats, not here.

## What it is

A ticket price comparison site (Toronto edition) with a vintage box-office design. FastAPI serves one Jinja template plus plain JS and CSS. SQLAlchemy stores price snapshots. There are no accounts: saved deals live in the browser's localStorage under `seatscout-saved`.

## Where things run

- API: Render free web service, defined in `render.yaml`. Health check is `/api/health`. The API keys are set in Render.
- Database: Neon Postgres in production, chosen because Render's free Postgres expires after 30 days. Locally it is SQLite (`seatscout.db`).
- Price collector: GitHub Actions, `.github/workflows/refresh-prices.yml`, scheduled hourly but GitHub runs it every 3 to 10 hours, so never write "every hour" on the site. It needs the repo secrets `DATABASE_URL`, `TICKETMASTER_API_KEY` and `SEATGEEK_CLIENT_ID`.
- Repo: github.com/melon2401/seatscout-ticket-deals, branch `main`.

## Commands

```bash
.venv/bin/uvicorn app.main:app --reload          # run at http://127.0.0.1:8000
.venv/bin/python -m unittest -v tests.test_app tests.test_providers tests.test_hardening   # name the modules
.venv/bin/python scripts/refresh_prices.py       # one snapshot run; needs TRACKED_SEARCHES
```

## Decisions and constraints

- Never commit secrets. `.env` is gitignored. Production values live in Render and GitHub secrets.
- Never show estimated, demo or placeholder prices. `price_type` is `live_official` (Ticketmaster, Showpass) or `live_resale` (SeatGeek). `listed` is a price a venue gave the City of Toronto calendar: real but not live, so it is labelled, never ranked as lowest over a live price and never saved to history. Ticketmaster sends 0 as a placeholder; it is not a price.
- Design: wine, cream and gold only, ticket-shaped buttons, Antonio/Bevan/Share Tech Mono. The owner rejected pill buttons, Fraunces, extra colours and anything that hangs from or follows the cursor.
- `static/motion.js` is decoration only. The site must work without it, with reduced motion and on touch screens.
- The Content Security Policy in `app/main.py` blocks inline scripts. Pass data through `data-` attributes.
- Only use official or documented public APIs. No scraping. District by Zomato (India) bans copying and displaying its listings in its terms, checked 2026-12-24.
- StubHub, Vivid Seats and TickPick are links to their own search only (`RESALE` in `static/app.js`). Never show their prices without a partner feed.
- Showpass needs no key. Its prices are totals with fees and tax; it filters by coordinates, so a new city needs an entry in `ShowpassProvider.places`. `SHOWPASS_ENABLED=0` turns it off.
- `app/city.py` reads the City of Toronto feed (Open Government Licence, keep the footer credit). The file is over 250 MB, so only the price collector downloads it, at most every 20 hours, and saves the shows in `source_listings`. It has no licence for organizers' photos, so none are shown.
- Checked 2026-12-25 and not added: Ticket Fairy (one Toronto event), Montreal and Calgary open data (no prices), Bandsintown (artists only).
- Safari ignores `position` on table rows. Check pointer changes in Safari as well as Chrome.
- Stay on free tiers. Ticketmaster's free quota is 5,000 requests a day.
- `app/storage.py` loads `.env` itself, and real environment variables take precedence. `postgresql://` URLs are rewritten to the psycopg driver.
- Tests use a throwaway SQLite file and blank API keys, set at the top of `tests/test_app.py`.
- Python is 3.14 locally (`.venv`) and 3.13 on Render and in Actions.
- Keep commits small, in conventional style (`feat:`, `fix:`, `test:`, `ci:`).
- Ask the owner before deleting files or making large changes.

## Open work (as of 2026-12-24)

1. SeatGeek approval: add `SEATGEEK_CLIENT_ID` in Render and GitHub secrets. It would add resale prices next to Ticketmaster and Showpass.
2. Render's free plan sleeps after 15 quiet minutes, so the first load can take up to a minute.
3. No custom domain yet. Set `SITE_URL` in Render when there is one.

## Not known yet

Anything decided only in the Codex chats. Add it here once the archive has been reviewed.
