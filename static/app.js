// SeatScout front end. Every number shown comes from the API response or from
// price snapshots SeatScout recorded; nothing is generated in the browser.
const apiBase = (document.body.dataset.apiBase || "").replace(/\/$/, "");
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const STUBS = 5, ROWS = 8, MORE = 20;
const state = { city: "Toronto", category: "All", query: "", when: "all", events: [], active: null, fetchedAt: null, mode: null, rows: ROWS, wait: 60 };
const saved = readSaved();
let loadId = 0;

function readSaved() {
  try { return new Map(JSON.parse(localStorage.getItem("seatscout-saved-v2") || "[]").map((e) => [e.key, e])); }
  catch { return new Map(); }
}
function esc(v) { return String(v ?? "").replace(/[&<>'"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;" })[c]); }
function toast(msg) { const t = $("#toast"); t.textContent = msg; t.classList.add("show"); clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove("show"), 2400); }
const say = (name, detail) => document.dispatchEvent(new CustomEvent("seatscout:" + name, { detail }));
const safeUrl = (u) => /^https?:\/\//i.test(u || "") ? u : "";
const heart = '<svg class="heart" aria-hidden="true"><use href="#heart"/></svg>';

function money(amount, currency) {
  if (amount == null) return null;
  if (currency) {
    try { return new Intl.NumberFormat("en-CA", { style: "currency", currency, minimumFractionDigits: amount % 1 ? 2 : 0, maximumFractionDigits: amount % 1 ? 2 : 0 }).format(amount); } catch {}
  }
  return "$" + amount.toLocaleString("en-CA", { minimumFractionDigits: amount % 1 ? 2 : 0, maximumFractionDigits: 2 });
}
function niceTime(time) { return time ? new Date("2000-01-01T" + time + ":00").toLocaleTimeString("en-CA", { hour: "numeric", minute: "2-digit" }).replace(/\s/g, "\u00a0") : ""; }
// The year is only useful when the month alone would be ambiguous.
function niceDate(iso, time) {
  if (!iso) return "Date to be announced";
  const d = new Date(iso + "T12:00:00"), days = (d - Date.now()) / 864e5;
  const date = d.toLocaleDateString("en-CA", { weekday: "short", month: "short", day: "numeric", year: days < -1 || days > 300 ? "numeric" : undefined });
  return time ? `${date}, ${niceTime(time)}` : date;
}
function ago(iso) { if (!iso) return ""; const s = Math.max(0, (Date.now() - new Date(iso)) / 1000); return s < 60 ? "just now" : s < 3600 ? Math.round(s / 60) + " min ago" : Math.round(s / 3600) + " h ago"; }
const STATUS = { onsale: "On sale", offsale: "Off sale", cancelled: "Cancelled", postponed: "Postponed", rescheduled: "Rescheduled", soldout: "Sold out" };
const CLOSED = new Set(["cancelled", "postponed", "offsale", "soldout"]);
const SOURCE_TYPE = { live_official: "Official", live_resale: "Resale", listed: "Venue listed" };

// Cheapest real price for an event. Prefers a same-currency comparison from the API.
function headline(ev) {
  if (ev.market && ev.market.lowest_published != null) {
    const src = ev.sources.find((s) => s.published_minimum === ev.market.lowest_published);
    return { amount: ev.market.lowest_published, currency: ev.market.currency, provider: src ? src.provider : null };
  }
  const priced = ev.sources.filter((s) => s.published_minimum != null);
  if (priced.length === 1) return { amount: priced[0].published_minimum, currency: priced[0].currency, provider: priced[0].provider };
  return null; // none, or prices in different/unknown currencies that can't be ranked
}
const hasPrice = (ev) => ev.sources.some((s) => s.published_minimum != null);

async function api(path) {
  // Long enough for the free server to wake up, short enough that nobody waits forever.
  const r = await fetch(apiBase + path, { signal: AbortSignal.timeout(75000) });
  if (!r.ok) throw Object.assign(new Error("HTTP " + r.status), { status: r.status, wait: Number(r.headers.get("Retry-After")) || 60 });
  return r.json();
}

function skeleton() {
  $("#eventRail").innerHTML = `<div class="rail waiting" aria-hidden="true">${'<div class="stub"><div class="ticket-face"></div></div>'.repeat(STUBS)}</div>${'<div class="waiting-row" aria-hidden="true"></div>'.repeat(3)}`;
  $("#eventRail").setAttribute("aria-busy", "true");
}

function statusLine(data) {
  const sources = data.sources || [], n = state.events.length, priced = state.events.filter(hasPrice).length, out = [];
  if (n) {
    const from = sources.filter((s) => s.status === "live").map((s) => s.name).join(", ").replace(/, ([^,]*)$/, " and $1");
    out.push(`${n} event${n === 1 ? "" : "s"}${from ? " from " + from : ""}, checked ${ago(data.fetched_at)}.`);
    out.push(priced ? `${priced} ${priced === 1 ? "has" : "have"} a published price.` : "No seller has published a price for these yet.");
  }
  sources.forEach((s) => {
    if (s.status === "not_configured") out.push(`${s.name} isn’t connected yet.`);
    if (s.status === "error") out.push(s.reason === "daily_limit" ? `SeatScout has used today’s ${s.name} searches.` : `${s.name} is unavailable right now.`);
    if (s.status === "no_match") out.push(`${s.name} has no matches.`);
  });
  return out.join(" ");
}

function emptyMessage(mode) {
  if (mode === "rate_limited") return ["That’s a lot of searches.", `SeatScout limits how fast one visitor can search so there is enough for everyone. Try again in about ${state.wait} second${state.wait === 1 ? "" : "s"}.`, "retry", "Try again"];
  if (mode === "unreachable") return ["SeatScout couldn’t load events.", "The connection to the server failed. Check your internet connection, then try again.", "retry", "Try again"];
  if (mode === "provider_error") return ["The ticket sellers didn’t answer.", "They may be having trouble right now. Try again in a minute; SeatScout won’t show placeholder results instead.", "retry", "Try again"];
  if (mode === "providers_not_configured") return ["No live data source is connected.", "This deployment has no ticket-seller API keys, so there is nothing real to show."];
  if (mode === "filtered") return ["Nothing matches these filters.", "Other events loaded, but none fit the category and dates you picked.", "reset", "Show all of them"];
  return ["No upcoming events found.", "Try another spelling, a nearby city, or a broader search like a venue name."];
}

function withinWhen(ev) {
  if (state.when === "all" || !ev.date) return true;
  const days = Math.round((new Date(ev.date + "T00:00:00") - new Date(new Date().toDateString())) / 864e5);
  return days >= 0 && days <= Number(state.when);
}
// Browsing is filtered by the API. Search isn't, and sellers name their categories differently.
function inCategory(ev) {
  if (state.category === "All" || !state.query) return true;
  const c = (ev.category || "").toLowerCase();
  if (state.category === "Music") return /music|concert/.test(c);
  if (state.category === "Sports") return /sport|nba|nhl|mlb|nfl|mls|wnba|ncaa|hockey|basketball|baseball|football|soccer|tennis|golf|racing|wrestling|boxing|mma/.test(c);
  return /art|theat|comedy|broadway|dance|opera|classical/.test(c);
}

function priceCell(ev) {
  const h = headline(ev);
  if (h) return `<strong>${ev.sources.some((s) => s.provider === h.provider && s.price_type === "listed") ? "listed " : ""}from ${esc(money(h.amount, h.currency))}</strong>`;
  return hasPrice(ev) ? "Prices at two sellers" : "No price published";
}
// "On sale" is the normal case, so only the exceptions are flagged.
const stateTag = (ev) => ev.status && ev.status !== "onsale" && STATUS[ev.status] ? `<span class="state">${STATUS[ev.status]}</span>` : "";
const saveButton = (ev, i) => `<button type="button" class="save-event" data-save="${i}" aria-pressed="${saved.has(ev.event_key)}" aria-label="Save ${esc(ev.title)}, ${esc(niceDate(ev.date))}">${heart}</button>`;

function stubHTML(ev) {
  const i = state.events.indexOf(ev), src = esc(safeUrl(ev.image));
  const art = src
    ? `<div class="stub-art"><div class="halftone"><img src="${src}" alt=""></div><img class="stub-photo" src="${src}" alt=""></div>`
    : `<div class="stub-art type" aria-hidden="true">${esc(ev.genre || ev.category || "Live")}</div>`;
  return `<li class="stub${ev === state.active ? " open" : ""}"><div class="ticket-face">${art}
    <div class="stub-body"><time datetime="${esc(ev.date)}">${esc(niceDate(ev.date, ev.local_time))}</time>
    <h3><button type="button" data-open="${i}" title="${esc(ev.title)}">${esc(ev.title)}</button></h3><p>${esc(ev.venue)}</p>${stateTag(ev)}
    <div class="stub-foot"><span>${priceCell(ev)}</span>${saveButton(ev, i)}</div></div></div></li>`;
}
function rowHTML(ev) {
  const i = state.events.indexOf(ev);
  return `<tr class="${ev === state.active ? "open" : ""}"><td class="c-when"><time datetime="${esc(ev.date)}">${esc(niceDate(ev.date, ev.local_time))}</time></td>
    <td class="c-title"><button type="button" data-open="${i}">${esc(ev.title)}</button>${stateTag(ev)}</td><td class="c-venue">${esc(ev.venue)}</td>
    <td class="c-price${hasPrice(ev) ? "" : " none"}">${priceCell(ev)}</td><td class="c-save">${saveButton(ev, i)}</td></tr>`;
}

function renderRail(deal = true) {
  const rail = $("#eventRail");
  rail.setAttribute("aria-busy", "false");
  const list = state.events.filter(withinWhen).filter(inCategory);
  if (!list.length) {
    const [title, body, action, label] = emptyMessage(state.events.length ? "filtered" : state.mode);
    rail.innerHTML = `<div class="empty-state"><strong>${esc(title)}</strong><p>${esc(body)}</p>${action ? `<button type="button" class="text-button" data-action="${action}">${esc(label)}</button>` : ""}</div>`;
    return;
  }
  // Shows you can still get into come first. Closed ones stay at the end of the list, tagged.
  const open = list.filter((ev) => !CLOSED.has(ev.status));
  // The big tickets are built around a photo, so the soonest shows that have one get them.
  const soon = open.slice(0, 20), pick = new Set([...soon.filter((ev) => safeUrl(ev.image)), ...soon.filter((ev) => !safeUrl(ev.image))].slice(0, STUBS));
  const top = open.filter((ev) => pick.has(ev));
  const later = [...open.filter((ev) => !pick.has(ev)), ...list.filter((ev) => CLOSED.has(ev.status))], rows = later.slice(0, state.rows), hidden = later.length - rows.length;
  rail.innerHTML = `<ul class="rail${deal ? " deal" : ""}">${top.map(stubHTML).join("")}</ul>` + (later.length
    ? `<table class="programme${later.some(hasPrice) ? "" : " unpriced"}"><thead><tr><th class="c-when" scope="col">When</th><th scope="col">More events</th><th class="c-venue" scope="col">Venue</th><th class="c-price" scope="col">Lowest price</th><th scope="col"><span class="sr">Save</span></th></tr></thead><tbody>${rows.map(rowHTML).join("")}</tbody></table>${hidden ? `<button type="button" class="text-button more" data-action="more">Show ${Math.min(MORE, hidden)} more of ${hidden}</button>` : ""}` : "");
}

function renderSign() {
  $("#signCity").textContent = state.city;
  const next = state.query ? null : state.events.find((ev) => ev.date && !CLOSED.has(ev.status));
  $("#signNext").hidden = !next;
  if (!next) return;
  $("#signTitle").textContent = next.title;
  $("#signWhen").textContent = niceDate(next.date, next.local_time);
  $("#signNext").dataset.open = state.events.indexOf(next);
}

async function load() {
  const id = ++loadId, city = encodeURIComponent(state.city);
  state.events = []; state.active = null; state.rows = ROWS;
  $("#market").hidden = true; $("#signNext").hidden = true;
  skeleton();
  $("#dataStatus").textContent = "Fetching live events…";
  const slow = setTimeout(() => { $("#dataStatus").textContent = "Still fetching. The free server can take about 30 seconds to wake up."; }, 5000);
  try {
    const data = await api(state.query
      ? `/api/search?q=${encodeURIComponent(state.query)}&city=${city}`
      : `/api/discover?city=${city}&category=${encodeURIComponent(state.category)}`);
    if (id !== loadId) return; // a newer search or tab has replaced this one
    state.events = data.events || []; state.mode = data.mode; state.fetchedAt = data.fetched_at;
    $("#dataStatus").textContent = statusLine(data);
  } catch (err) {
    if (id !== loadId) return;
    state.mode = err.status === 429 ? "rate_limited" : "unreachable"; state.wait = err.wait;
    $("#dataStatus").textContent = "";
  } finally { clearTimeout(slow); }
  renderSign();
  const shown = state.events.filter(withinWhen).filter(inCategory);
  renderRail();
  if (shown.length) openEvent(shown.find((e) => headline(e) && !CLOSED.has(e.status)) || shown.find((e) => !CLOSED.has(e.status)) || shown[0], false);
}

function ticketHTML(ev, s, h) {
  const priced = s.published_minimum != null, listed = s.price_type === "listed", best = priced && !listed && h && s.provider === h.provider && ev.sources.filter((x) => x.published_minimum != null && x.price_type !== "listed").length > 1;
  const facts = [];
  if (priced) {
    if (s.published_maximum != null && s.published_maximum !== s.published_minimum) facts.push(["Highest", money(s.published_maximum, s.currency)]);
    if (s.average != null) facts.push(["Average", money(s.average, s.currency)]);
  }
  if (s.listing_count != null) facts.push(["Listings", s.listing_count.toLocaleString("en-CA")]);
  if (!facts.length) facts.push(["Date", niceDate(ev.date)], ["Starts", niceTime(ev.local_time) || "To be announced"]);
  const allIn = priced && s.fees_included === "included";
  facts.push(["Fees and tax", allIn ? "Included" : "Not stated"]);
  if (priced && !s.currency) facts.push(["Currency", "Not stated"]);
  return `<article class="ticket"><div class="ticket-serial" aria-hidden="true">${esc(ev.date ? new Date(ev.date + "T12:00:00").toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric" }) : "Date TBA")}</div>
    <div class="ticket-main"><div class="ticket-seller"><h4>${listed ? "Venue box office" : esc(s.provider)}</h4>${SOURCE_TYPE[s.price_type] ? `<span class="stamp">${SOURCE_TYPE[s.price_type]}</span>` : ""}${best ? '<span class="stamp lowest">Lowest</span>' : ""}</div>
    <dl class="ticket-facts">${facts.map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join("")}</dl></div>
    <div class="ticket-stub">${priced ? `<span>${allIn ? "Lowest total" : listed ? "Listed from" : "Lowest published"}</span><strong>${esc(money(s.published_minimum, s.currency))}</strong>` : "<span>This seller hasn’t published a price</span>"}
    ${safeUrl(s.url) ? `<a class="tix solid" href="${esc(s.url)}" target="_blank" rel="noopener" aria-label="See tickets ${listed ? "from the venue" : `on ${esc(s.provider)}`}, opens in a new tab">See tickets</a>` : ""}</div></article>`;
}

// Resale sites that don't share prices with SeatScout. Plain links to their own search pages.
const RESALE = [["StubHub", "https://www.stubhub.ca/search?q="], ["Vivid Seats", "https://www.vividseats.com/search?searchTerm="], ["TickPick", "https://www.tickpick.com/search?q="]];
function renderResale(ev) {
  // Local shows sold only on Showpass rarely reach the big resale sites.
  const show = !CLOSED.has(ev.status) && ev.sources.some((s) => s.provider === "Ticketmaster");
  $("#resale").hidden = !show;
  if (!show) return;
  // Titles can start with a promotion, as in "SUNDAY FUNDAY | Raptors v Celtics". The longest part names the event.
  const name = ev.title.split("|").map((part) => part.trim()).sort((a, b) => b.length - a.length)[0];
  $("#resaleLinks").innerHTML = RESALE.map(([site, url]) => `<a class="tix" href="${esc(url + encodeURIComponent(name))}" target="_blank" rel="noopener" aria-label="Search ${esc(site)} for ${esc(name)}, opens in a new tab">${esc(site)}</a>`).join("");
}

function syncSaveMain() {
  const on = !!state.active && saved.has(state.active.event_key);
  $("#saveMarket").setAttribute("aria-pressed", on);
  $("#saveMarket span").textContent = on ? "Saved" : "Save event";
}

function openEvent(ev, scroll = true) {
  state.active = ev;
  $("#market").hidden = false;
  $("#marketTitle").textContent = ev.title;
  $("#marketWhen").textContent = niceDate(ev.date, ev.local_time);
  $("#marketWhere").textContent = [ev.venue, ev.city].filter(Boolean).join(", ");
  $("#marketStatus").textContent = STATUS[ev.status] || "";
  syncSaveMain();
  const img = $("#marketImage"); img.hidden = !ev.image; if (ev.image) img.src = ev.image;
  $("#seatmapFigure").hidden = !ev.seatmap; if (ev.seatmap) $("#seatmapImage").src = ev.seatmap;
  $("#marketMedia").hidden = !ev.image && !ev.seatmap;
  $(".detail-layout").classList.toggle("plain", !ev.image && !ev.seatmap);

  $("#pricesFetched").textContent = state.fetchedAt && ev.sources.some((s) => s.price_type !== "listed") ? `Checked ${ago(state.fetchedAt)}` : "";
  const h = headline(ev);
  $("#marketSources").innerHTML = ev.sources.map((s) => ticketHTML(ev, s, h)).join("");
  const only = ev.sources.length === 1 ? ev.sources[0].provider : null;
  $("#pricesNote").textContent = hasPrice(ev)
    ? ev.sources.every((s) => s.published_minimum == null || s.fees_included === "included")
      ? `${only || "The seller"} says this total includes fees and tax. It was the lowest when SeatScout checked and can change at checkout.`
      : `Prices are the lowest published by each seller when SeatScout checked. ${ev.sources.some((s) => s.fees_included === "included") ? "Some include fees and tax and some don’t say, so compare the final totals at checkout." : "The seller doesn’t say whether fees and taxes are included, so the total can change at checkout."}`
    : only && only !== "Ticketmaster" ? "SeatScout won’t guess a price; follow the link to see current prices on the seller’s site."
    : "Ticketmaster often doesn’t share prices through its public API. SeatScout won’t guess; follow the link to see current prices on the seller’s site.";
  if (ev.sources.some((s) => s.price_type === "listed")) {
    const note = "The venue gave this price to the City of Toronto’s event calendar. It isn’t live, so check the current price before you buy.";
    $("#pricesNote").textContent = only ? note : `${$("#pricesNote").textContent} ${note.replace("this price", "the “Venue listed” price")}`;
  }
  renderResale(ev);
  loadHistory(ev);
  // Mark the open event in place, so the list keeps its scroll position and keyboard focus.
  $$("#eventRail [data-open]").forEach((b) => b.closest("li, tr").classList.toggle("open", state.events[+b.dataset.open] === ev));
  say("open", { first: !scroll });
  if (scroll) { $("#market").scrollIntoView({ block: "start" }); $("#marketTitle").focus({ preventScroll: true }); }
}

/* Price history */
let chartData = null;
function historyNote(title, body = "") { chartData = null; $("#historyChart").hidden = true; $("#historyState").hidden = false; $("#historyState").innerHTML = `<strong>${esc(title)}</strong><span>${esc(body)}</span>`; }

async function loadHistory(ev) {
  if (ev.sources.every((s) => s.price_type === "listed")) return historyNote("No live price to track.", "SeatScout only charts live prices from sellers, and this one was listed by the venue.");
  historyNote("Checking recorded prices…");
  let snaps = [];
  try {
    const results = await Promise.all((ev.history_keys || []).map((k) => api(`/api/history/${encodeURIComponent(k)}`)));
    snaps = results.flatMap((r) => r.snapshots || []);
  } catch { if (ev === state.active) historyNote("Price history couldn’t be loaded.", "The event details above are still current. Open the event again to retry."); return; }
  if (ev !== state.active) return;
  snaps.sort((a, b) => new Date(a.recorded_at) - new Date(b.recorded_at));
  const hours = new Set(snaps.map((s) => s.recorded_at.slice(0, 13)));
  if (hours.size < 2) {
    if (!hasPrice(ev) && !snaps.length) historyNote("No seller has published a price yet.", "A history chart appears once a seller publishes prices for this event.");
    else historyNote(snaps.length ? "First price recorded " + new Date(snaps[0].recorded_at).toLocaleDateString("en-CA", { month: "short", day: "numeric" }) + "." : "Tracking starts now.", "SeatScout records published prices several times a day. The chart fills in as real observations come in; nothing is back-filled or estimated.");
    return;
  }
  chartData = snaps;
  $("#historyState").hidden = true; $("#historyChart").hidden = false;
  const prices = snaps.map((s) => s.price), sellers = new Set(snaps.map((s) => s.provider));
  $("#histLow").textContent = money(Math.min(...prices)); $("#histHigh").textContent = money(Math.max(...prices));
  // A change is only meaningful within one seller's own prices.
  $("#histChangeCell").hidden = sellers.size > 1 || !prices[0];
  const ch = ((prices[prices.length - 1] - prices[0]) / prices[0]) * 100;
  $("#histChange").textContent = Math.abs(ch) < 0.05 ? "No change" : `${ch > 0 ? "Up" : "Down"} ${Math.abs(ch).toFixed(1)}%`;
  drawChart();
}

let points = [], pointAt = -1;
function drawChart() {
  if (!chartData) return;
  const svg = $("#priceChart"), W = Math.max(260, svg.clientWidth), H = 250, L = 52, R = 14, T = 30, B = 30, snaps = chartData;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  const byProv = {};
  snaps.forEach((s) => (byProv[s.provider] ||= []).push(s));
  const at = (s) => +new Date(s.recorded_at), xs = snaps.map(at), ys = snaps.map((s) => s.price);
  const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys) * 0.95, y1 = Math.max(...ys) * 1.05 || 1;
  const X = (t) => L + ((t - x0) / (x1 - x0 || 1)) * (W - L - R), Y = (v) => T + (1 - (v - y0) / (y1 - y0 || 1)) * (H - T - B);
  const colors = ["var(--wine)", "var(--olive)", "#477c76"];
  const day = (t) => new Date(t).toLocaleDateString("en-CA", { month: "short", day: "numeric" });
  let out = "", nameX = L;
  for (let i = 0; i <= 4; i++) { const v = y0 + ((y1 - y0) * i) / 4, y = Y(v); out += `<line x1="${L}" x2="${W - R}" y1="${y}" y2="${y}" stroke="rgba(28,33,27,.16)"/><text x="${L - 8}" y="${y + 4}" text-anchor="end">${esc(money(Math.round(v)))}</text>`; }
  [[x0, "start"], [(x0 + x1) / 2, "middle"], [x1, "end"]].forEach(([t, a]) => { out += `<text x="${X(t)}" y="${H - 8}" text-anchor="${a}">${day(t)}</text>`; });
  points = [];
  Object.entries(byProv).forEach(([prov, pts], i) => {
    const c = colors[i % colors.length], xy = pts.map((p) => [X(at(p)), Y(p.price)]);
    out += `<polyline fill="none" stroke="${c}" stroke-width="2.5" stroke-linejoin="round" points="${xy.map((p) => p.join()).join(" ")}"/>`;
    if (pts.length <= 40) out += xy.map(([x, y]) => `<circle r="3.5" fill="${c}" cx="${x}" cy="${y}"/>`).join("");
    out += `<rect x="${nameX}" y="5" width="16" height="4" fill="${c}"/><text class="name" x="${nameX + 22}" y="12">${esc(prov)}</text>`;
    nameX += 40 + prov.length * 7.5;
    pts.forEach((p, k) => points.push({ x: xy[k][0], y: xy[k][1], c, prov, price: p.price, t: at(p) }));
  });
  points.sort((a, b) => a.t - b.t); pointAt = -1;
  svg.innerHTML = out + '<circle id="chartMark" r="6" stroke="var(--paper2)" stroke-width="2" visibility="hidden"/>';
  svg.setAttribute("aria-label", `Recorded prices from ${day(x0)} to ${day(x1)}, between ${money(Math.min(...ys))} and ${money(Math.max(...ys))}. Use the left and right arrow keys to read each one.`);
  hidePoint();
}
function showPoint(p) {
  const mark = $("#chartMark"), tip = $("#chartTooltip"), svg = $("#priceChart");
  if (!p || !mark) return;
  mark.setAttribute("cx", p.x); mark.setAttribute("cy", p.y); mark.setAttribute("fill", p.c); mark.setAttribute("visibility", "visible");
  tip.innerHTML = `<b>${esc(money(p.price))} at ${esc(p.prov)}</b>${new Date(p.t).toLocaleString("en-CA", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}`;
  tip.classList.add("visible");
  const left = Math.min(Math.max(p.x - tip.offsetWidth / 2, 0), svg.clientWidth - tip.offsetWidth), above = p.y - tip.offsetHeight - 12;
  tip.style.transform = `translate(${left}px, ${above < 0 ? p.y + 14 : above}px)`;
}
function hidePoint() { $("#chartTooltip").classList.remove("visible"); $("#chartMark")?.setAttribute("visibility", "hidden"); }
$("#priceChart").addEventListener("pointermove", (e) => {
  const box = e.currentTarget.getBoundingClientRect(), x = e.clientX - box.left, y = e.clientY - box.top;
  let best = -1, gap = Infinity;
  points.forEach((p, i) => { const d = (p.x - x) ** 2 * 4 + (p.y - y) ** 2; if (d < gap) { gap = d; best = i; } });
  pointAt = best; showPoint(points[best]);
});
$("#priceChart").addEventListener("pointerleave", hidePoint);
$("#priceChart").addEventListener("blur", hidePoint);
$("#priceChart").addEventListener("keydown", (e) => {
  if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
  e.preventDefault();
  pointAt = pointAt < 0 ? points.length - 1 : Math.min(points.length - 1, Math.max(0, pointAt + (e.key === "ArrowRight" ? 1 : -1)));
  showPoint(points[pointAt]);
});
new ResizeObserver(() => { if (chartData && $("#priceChart").clientWidth !== drawChart.w) { drawChart.w = $("#priceChart").clientWidth; drawChart(); } }).observe($("#priceChart"));

/* Saved events */
function persist() {
  let kept = true;
  try { localStorage.setItem("seatscout-saved-v2", JSON.stringify([...saved.values()])); } catch { kept = false; }
  renderSaved();
  return kept;
}
function renderSaved() {
  $("#savedCount").textContent = saved.size;
  const today = new Date().toLocaleDateString("en-CA");
  $("#savedItems").innerHTML = saved.size ? [...saved.values()].map((e) => `<li><strong>${esc(e.title)}</strong><time datetime="${esc(e.date)}">${esc(niceDate(e.date, e.local_time))}</time><br>${esc(e.venue)}${e.date && e.date < today ? "<br>This date has passed." : ""}
    <div>${safeUrl(e.url) ? `<a href="${esc(e.url)}" target="_blank" rel="noopener">See tickets</a>` : ""}<button type="button" data-remove="${esc(e.key)}" aria-label="Remove ${esc(e.title)}">Remove</button></div></li>`).join("")
    : '<li class="empty">Tap the heart on an event to save it here.</li>';
}
function setSaved(ev, on, from) {
  if (on) saved.set(ev.event_key, { key: ev.event_key, title: ev.title, date: ev.date, local_time: ev.local_time, venue: ev.venue, url: (ev.sources[0] || {}).url });
  else saved.delete(ev.event_key);
  toast(persist() ? (on ? "Saved on this device" : "Removed from saved") : "Saved for now, but this browser is blocking storage");
  syncHearts();
  if (on && from) say("saved", { from });
}
// Update hearts in place so keyboard focus stays on the button that was pressed.
function syncHearts() {
  $$("[data-save]").forEach((b) => b.setAttribute("aria-pressed", saved.has(state.events[+b.dataset.save].event_key)));
  syncSaveMain();
}

function setRailHeading() {
  $("#railTitle").textContent = state.query ? `“${state.query}” in ${state.city}` : `Coming up in ${state.city}`;
  $("#clearSearch").hidden = !state.query;
  $("#signCity").textContent = state.city;
}
function setCategory(c) { state.category = c; $$(".tabs button").forEach((x) => { const on = x.dataset.category === c; x.classList.toggle("active", on); x.setAttribute("aria-pressed", on); }); }
function setWhen(w) { state.when = w; $("#whenSelect").value = w; }
function syncUrl() { const p = new URLSearchParams(); if (state.query) p.set("q", state.query); if (state.city !== "Toronto") p.set("city", state.city); if (state.category !== "All") p.set("category", state.category); if (state.when !== "all") p.set("when", state.when); history.replaceState(null, "", p.toString() ? "?" + p : location.pathname); }

$("#searchForm").addEventListener("submit", (e) => {
  e.preventDefault();
  state.query = $("#searchInput").value.trim(); state.city = $("#citySelect").value; state.when = $("#whenSelect").value;
  setCategory("All"); syncUrl(); setRailHeading(); load();
  $("#discover").scrollIntoView();
});
$("#clearSearch").addEventListener("click", () => { state.query = ""; $("#searchInput").value = ""; syncUrl(); setRailHeading(); load(); });
$("#whenSelect").addEventListener("change", (e) => { state.when = e.target.value; syncUrl(); if (state.events.length) renderRail(); });
$$(".tabs button").forEach((b) => b.addEventListener("click", () => { setCategory(b.dataset.category); syncUrl(); if (state.query) { if (state.events.length) renderRail(); } else load(); }));
$("#eventRail").addEventListener("click", (e) => {
  const b = e.target.closest("button") || e.target.closest(".programme tbody tr")?.querySelector("[data-open]"); if (!b) return;
  if (b.dataset.save) { const ev = state.events[+b.dataset.save]; setSaved(ev, !saved.has(ev.event_key), b); }
  else if (b.dataset.open) openEvent(state.events[+b.dataset.open]);
  else if (b.dataset.action === "retry") load();
  else if (b.dataset.action === "reset") { setWhen("all"); if (state.query) setCategory("All"); syncUrl(); renderRail(); }
  else if (b.dataset.action === "more") { const first = state.rows; state.rows += MORE; renderRail(false); $$(".programme [data-open]")[first]?.focus(); }
});
$("#signNext").addEventListener("click", (e) => openEvent(state.events[+e.currentTarget.dataset.open]));
$("#saveMarket").addEventListener("click", (e) => state.active && setSaved(state.active, !saved.has(state.active.event_key), e.currentTarget));
$("#savedItems").addEventListener("click", (e) => {
  const b = e.target.closest("[data-remove]"); if (!b) return;
  saved.delete(b.dataset.remove); persist(); syncHearts(); toast("Removed from saved"); $("#saved").focus({ preventScroll: true });
});
// Compare and Price history point at the open event; with none open, go to the list.
$$('.masthead nav a[href="#market"], .masthead nav a[href="#history"]').forEach((a) => a.addEventListener("click", (e) => { if ($("#market").hidden) { e.preventDefault(); $("#discover").scrollIntoView(); } }));

// A photo that fails to load falls back to plain ticket stock.
document.addEventListener("error", (e) => {
  const img = e.target;
  if (!(img instanceof HTMLImageElement)) return;
  if (img.id === "marketImage") img.hidden = true;
  else if (img.id === "seatmapImage") $("#seatmapFigure").hidden = true;
  else { const art = img.closest(".stub-art"); if (art) { art.className = "stub-art type"; art.textContent = "SeatScout"; } }
}, true);

(function init() {
  const p = new URLSearchParams(location.search);
  state.query = (p.get("q") || "").trim(); state.city = (p.get("city") || "Toronto").slice(0, 80);
  if ($$(".tabs button").some((b) => b.dataset.category === p.get("category"))) setCategory(p.get("category"));
  if (["7", "30"].includes(p.get("when"))) setWhen(p.get("when"));
  $("#searchInput").value = state.query;
  if (![...$("#citySelect").options].some((o) => o.value === state.city)) $("#citySelect").add(new Option(state.city));
  $("#citySelect").value = state.city;
  renderSaved(); setRailHeading(); load();
})();
