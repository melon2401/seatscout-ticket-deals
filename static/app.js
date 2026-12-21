// SeatScout front end. Every number shown comes from the API response or from
// price snapshots SeatScout recorded; nothing is generated in the browser.
const apiBase = (window.SEATSCOUT_API_BASE || "").replace(/\/$/, "");
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const state = { city: "Toronto", category: "All", query: "", when: "all", events: [], active: null, fetchedAt: null };
const saved = new Map(JSON.parse(localStorage.getItem("seatscout-saved-v2") || "[]").map((e) => [e.key, e]));

function esc(v) { return String(v ?? "").replace(/[&<>'"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;" })[c]); }
function toast(msg) { const t = $("#toast"); t.textContent = msg; t.classList.add("show"); clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove("show"), 2000); }

function money(amount, currency) {
  if (amount == null) return null;
  if (currency) {
    try { return new Intl.NumberFormat("en-CA", { style: "currency", currency, maximumFractionDigits: amount % 1 ? 2 : 0 }).format(amount); } catch {}
  }
  return "$" + amount.toLocaleString("en-CA", { minimumFractionDigits: amount % 1 ? 2 : 0, maximumFractionDigits: 2 });
}
function niceDate(iso, time) {
  if (!iso) return "Date TBA";
  const d = new Date(iso + "T" + (time || "12:00") + ":00");
  const date = d.toLocaleDateString("en-CA", { weekday: "short", month: "short", day: "numeric", year: d.getFullYear() !== new Date().getFullYear() ? "numeric" : undefined });
  if (!time) return date;
  return date + " · " + d.toLocaleTimeString("en-CA", { hour: "numeric", minute: "2-digit" });
}
function ago(iso) { if (!iso) return ""; const s = Math.max(0, (Date.now() - new Date(iso)) / 1000); return s < 60 ? "just now" : s < 3600 ? Math.round(s / 60) + " min ago" : Math.round(s / 3600) + " h ago"; }
const STATUS = { onsale: "On sale", offsale: "Off sale", cancelled: "Cancelled", postponed: "Postponed", rescheduled: "Rescheduled" };
const SOURCE_TYPE = { live_official: "Official seller", live_resale: "Resale market" };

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

async function api(path) {
  const r = await fetch(apiBase + path);
  if (!r.ok) throw new Error("HTTP " + r.status);
  return r.json();
}

function skeleton() { $("#eventRail").innerHTML = Array.from({ length: 8 }, () => '<div class="skeleton"></div>').join(""); $("#eventRail").setAttribute("aria-busy", "true"); }

function describeSources(sources) {
  return (sources || []).map((s) => {
    const label = { live: `${s.count} live`, no_match: "no matches", not_configured: "not connected yet", error: "unavailable right now" }[s.status] || s.status;
    return `${s.name}: ${label}`;
  }).join(" · ");
}

function emptyMessage(mode) {
  if (mode === "provider_error") return ["The ticket sellers didn’t answer.", "Ticketmaster or SeatGeek is having trouble right now. Try again in a minute; SeatScout won’t show placeholder results instead."];
  if (mode === "providers_not_configured") return ["No live data source is connected.", "This deployment has no ticket-seller API keys, so there is nothing real to show."];
  return ["No upcoming events found.", "Try another spelling, a nearby city, or a broader search like a venue name."];
}

function withinWhen(ev) {
  if (state.when === "all" || !ev.date) return true;
  const days = (new Date(ev.date + "T00:00:00") - new Date(new Date().toDateString())) / 864e5;
  return days >= 0 && days <= Number(state.when);
}

function renderRail() {
  const rail = $("#eventRail");
  rail.setAttribute("aria-busy", "false");
  const list = state.events.filter(withinWhen).filter((ev) => state.category === "All" || state.query || ev.category === state.category);
  if (!list.length) {
    const [title, body] = emptyMessage(state.mode === "live" ? "no_results" : state.mode);
    rail.innerHTML = `<div class="empty-state"><strong>${esc(title)}</strong><p>${esc(body)}</p></div>`;
    return;
  }
  rail.innerHTML = list.map((ev, i) => {
    const h = headline(ev);
    const st = ev.status && STATUS[ev.status] ? `<span class="status ${esc(ev.status)}">${STATUS[ev.status]}</span>` : "";
    const price = h ? `<strong>from ${esc(money(h.amount, h.currency))}</strong><span class="src-chip">${esc(h.provider || "")}</span>`
                    : `<span class="na">Price not published</span><span class="src-chip">${esc(ev.sources.map((s) => s.provider).join(" + "))}</span>`;
    return `<article class="event-stub" tabindex="0" role="button" data-i="${state.events.indexOf(ev)}" aria-label="Open ${esc(ev.title)}">
      <div class="stub-img" style="${ev.image ? `background-image:url('${esc(ev.image)}')` : ""}">${st}</div>
      <div class="stub-body"><div class="event-date">${esc(niceDate(ev.date, ev.local_time))}</div><h3>${esc(ev.title)}</h3><p>${esc(ev.venue)}${ev.city ? " · " + esc(ev.city) : ""}</p>
      <div class="stub-price">${price}<button class="save-event" data-i="${state.events.indexOf(ev)}" aria-label="Save ${esc(ev.title)}">${saved.has(ev.event_key) ? "♥" : "♡"}</button></div></div></article>`;
  }).join("");
}

async function load(kind) {
  skeleton();
  $("#dataStatus").textContent = "Fetching live events…";
  const city = encodeURIComponent(state.city);
  try {
    const data = kind === "search"
      ? await api(`/api/search?q=${encodeURIComponent(state.query)}&city=${city}`)
      : await api(`/api/discover?city=${city}&category=${encodeURIComponent(state.category)}`);
    state.events = data.events || [];
    state.mode = data.mode;
    state.fetchedAt = data.fetched_at;
    const priced = state.events.filter((e) => e.sources.some((s) => s.published_minimum != null)).length;
    $("#dataStatus").textContent = state.events.length
      ? `${state.events.length} events · ${priced} with a published price · updated ${ago(data.fetched_at)} · ${describeSources(data.sources)}`
      : describeSources(data.sources);
    renderRail();
    if (state.events.length && !state.active) openEvent(state.events.find((e) => headline(e)) || state.events[0], false);
  } catch (err) {
    state.events = []; state.mode = "provider_error";
    $("#dataStatus").textContent = "Couldn’t reach the SeatScout API.";
    renderRail();
  }
}

function fact(label, value) { return value ? `<div><span>${esc(label)}</span><b>${esc(value)}</b></div>` : ""; }

function openEvent(ev, scroll = true) {
  state.active = ev;
  $("#market").hidden = false;
  $("#marketTitle").textContent = ev.title;
  $("#marketWhen").textContent = niceDate(ev.date, ev.local_time);
  $("#marketWhere").textContent = [ev.venue, ev.city].filter(Boolean).join(" · ");
  $("#marketLabel").textContent = ev.sources.length > 1 ? `LIVE · MATCHED ACROSS ${ev.sources.length} SELLERS` : `LIVE FROM ${ev.sources[0].provider.toUpperCase()}`;
  $("#saveMarket").textContent = saved.has(ev.event_key) ? "♥ Saved" : "♡ Save event";
  const img = $("#marketImage"); img.hidden = !ev.image; if (ev.image) { img.src = ev.image; img.alt = ev.title; }
  $("#seatmapFigure").hidden = !ev.seatmap; if (ev.seatmap) $("#seatmapImage").src = ev.seatmap;
  $("#marketFacts").innerHTML = fact("STATUS", STATUS[ev.status]) + fact("CATEGORY", ev.genre ? `${ev.category} · ${ev.genre}` : ev.category) + fact("SELLERS", ev.sources.map((s) => s.provider).join(", "));

  const h = headline(ev);
  $("#pricesFetched").textContent = state.fetchedAt ? `checked ${ago(state.fetchedAt)}` : "";
  $("#marketSources").innerHTML = ev.sources.map((s) => {
    const best = h && s.provider === h.provider && ev.sources.length > 1;
    let amount, meta = [];
    if (s.published_minimum != null) {
      amount = `<div class="amount">${esc(money(s.published_minimum, s.currency))}</div>`;
      if (s.published_maximum != null && s.published_maximum !== s.published_minimum) meta.push(`up to ${money(s.published_maximum, s.currency)}`);
      if (s.average != null) meta.push(`average ${money(s.average, s.currency)}`);
      if (s.listing_count != null) meta.push(`${s.listing_count} listings`);
      if (!s.currency) meta.push("currency as listed by the seller");
    } else {
      amount = `<div class="amount na">This seller hasn’t published a price</div>`;
    }
    return `<div class="source-row${best ? " best" : ""}"><div><h4>${esc(s.provider)}${best ? '<span class="best-tag">LOWEST</span>' : ""}</h4><small>${esc(SOURCE_TYPE[s.price_type] || "")}</small></div>
      <div>${amount}<div class="meta">${esc(meta.join(" · "))}</div></div>
      ${s.url ? `<a class="buy" href="${esc(s.url)}" target="_blank" rel="noopener">See tickets ↗</a>` : ""}</div>`;
  }).join("");
  const anyPrice = ev.sources.some((s) => s.published_minimum != null);
  $("#pricesNote").textContent = anyPrice
    ? "Prices are the lowest published by each seller when SeatScout checked. Fees and taxes are not included and can change at checkout."
    : "Ticketmaster often doesn’t share prices through its public API. SeatScout won’t guess; follow the link to see current prices on the seller’s site.";
  loadHistory(ev);
  renderRail();
  $$(".event-stub").forEach((el) => el.classList.toggle("active-market", state.events[+el.dataset.i] === ev));
  if (scroll) $("#market").scrollIntoView({ behavior: "smooth", block: "start" });
}

async function loadHistory(ev) {
  const stateBox = $("#historyState"), svg = $("#priceChart");
  svg.innerHTML = ""; $("#historyInsights").hidden = true;
  stateBox.hidden = false; stateBox.innerHTML = "<span>LOADING</span><strong>Checking recorded prices…</strong>";
  let snaps = [];
  try {
    const results = await Promise.all((ev.history_keys || []).map((k) => api(`/api/history/${encodeURIComponent(k)}`)));
    snaps = results.flatMap((r) => r.snapshots || []);
  } catch { stateBox.innerHTML = "<span>UNAVAILABLE</span><strong>History couldn’t be loaded.</strong>"; return; }
  if (ev !== state.active) return;
  snaps.sort((a, b) => new Date(a.recorded_at) - new Date(b.recorded_at));
  const days = new Set(snaps.map((s) => s.recorded_at.slice(0, 13)));
  if (snaps.length < 2 || days.size < 2) {
    const hasPrice = ev.sources.some((s) => s.published_minimum != null);
    stateBox.innerHTML = hasPrice
      ? `<span>JUST STARTED</span><strong>${snaps.length ? "First price recorded " + new Date(snaps[0].recorded_at).toLocaleDateString("en-CA", { month: "short", day: "numeric" }) : "Tracking starts now"}</strong><small>SeatScout records published prices every hour. The chart fills in as real observations come in; nothing is back-filled or estimated.</small>`
      : `<span>NO PRICES YET</span><strong>No seller has published a price</strong><small>A history chart appears once a seller publishes prices for this event.</small>`;
    return;
  }
  stateBox.hidden = true;
  drawChart(snaps);
}

function drawChart(snaps) {
  const svg = $("#priceChart"), W = 760, H = 260, L = 56, R = 16, T = 16, B = 34;
  const byProv = {};
  snaps.forEach((s) => (byProv[s.provider] ||= []).push(s));
  const xs = snaps.map((s) => +new Date(s.recorded_at)), ys = snaps.map((s) => s.price);
  const x0 = Math.min(...xs), x1 = Math.max(...xs) || x0 + 1, y0 = Math.min(...ys) * 0.95, y1 = Math.max(...ys) * 1.05 || 1;
  const X = (t) => L + ((t - x0) / (x1 - x0 || 1)) * (W - L - R), Y = (v) => T + (1 - (v - y0) / (y1 - y0 || 1)) * (H - T - B);
  const colors = ["var(--wine)", "var(--olive)", "var(--gold)", "var(--teal)"];
  let out = "";
  for (let i = 0; i <= 4; i++) { const v = y0 + ((y1 - y0) * i) / 4, y = Y(v); out += `<line x1="${L}" x2="${W - R}" y1="${y}" y2="${y}" stroke="rgba(28,33,27,.12)"/><text x="${L - 8}" y="${y + 4}" text-anchor="end" font-size="11" font-family="DM Mono">${esc(money(Math.round(v)))}</text>`; }
  [x0, (x0 + x1) / 2, x1].forEach((t, i) => { out += `<text x="${X(t)}" y="${H - 10}" text-anchor="${["start", "middle", "end"][i]}" font-size="11" font-family="DM Mono">${new Date(t).toLocaleDateString("en-CA", { month: "short", day: "numeric" })}</text>`; });
  Object.entries(byProv).forEach(([prov, pts], i) => {
    const c = colors[i % colors.length];
    out += `<polyline fill="none" stroke="${c}" stroke-width="3" points="${pts.map((p) => `${X(+new Date(p.recorded_at))},${Y(p.price)}`).join(" ")}"/>`;
    out += pts.map((p) => `<circle class="chart-point" tabindex="0" r="5" fill="${c}" cx="${X(+new Date(p.recorded_at))}" cy="${Y(p.price)}" data-tip="${esc(prov)} · ${esc(money(p.price))} · ${new Date(p.recorded_at).toLocaleString("en-CA", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}"/>`).join("");
    out += `<text x="${W - R}" y="${T + 14 + i * 16}" text-anchor="end" font-size="12" font-weight="700" fill="${c}">${esc(prov)}</text>`;
  });
  svg.innerHTML = out;
  const tip = $("#chartTooltip");
  svg.querySelectorAll(".chart-point").forEach((p) => {
    const show = () => { tip.innerHTML = `<small>RECORDED</small><strong>${p.dataset.tip}</strong>`; tip.classList.add("visible"); };
    p.addEventListener("mouseenter", show); p.addEventListener("focus", show);
    p.addEventListener("mouseleave", () => tip.classList.remove("visible"));
  });
  const first = snaps[0].price, last = snaps[snaps.length - 1].price;
  $("#histLow").textContent = money(Math.min(...ys)); $("#histHigh").textContent = money(Math.max(...ys));
  const ch = ((last - first) / first) * 100;
  $("#histChange").textContent = (ch > 0 ? "↑ " : ch < 0 ? "↓ " : "") + Math.abs(ch).toFixed(1) + "%";
  $("#historyInsights").hidden = false;
}

function persist() { localStorage.setItem("seatscout-saved-v2", JSON.stringify([...saved.values()])); renderSaved(); }
function renderSaved() {
  $("#savedCount").textContent = saved.size;
  $("#savedItems").innerHTML = saved.size ? [...saved.values()].map((e) => `<div class="saved-card"><strong>${esc(e.title)}</strong>${esc(niceDate(e.date, e.local_time))}<br>${esc(e.venue)}${e.url ? `<br><a href="${esc(e.url)}" target="_blank" rel="noopener">Tickets ↗</a>` : ""}</div>`).join("") : '<p class="empty">Tap ♡ on an event to save it here.</p>';
}
function toggleSave(ev) {
  if (saved.has(ev.event_key)) { saved.delete(ev.event_key); toast("Removed from saved"); }
  else { saved.set(ev.event_key, { key: ev.event_key, title: ev.title, date: ev.date, local_time: ev.local_time, venue: ev.venue, url: (ev.sources[0] || {}).url }); toast("Saved on this device"); }
  persist(); renderRail();
  if (state.active === ev) $("#saveMarket").textContent = saved.has(ev.event_key) ? "♥ Saved" : "♡ Save event";
}

function setRailHeading() {
  $("#editionCity").textContent = state.city.toUpperCase();
  if (state.query) {
    $("#railLabel").textContent = "SEARCH RESULTS"; $("#railTitle").textContent = `“${state.query}” in ${state.city}`;
    $("#searchSummary").hidden = false;
    $("#searchSummary").innerHTML = `<div><span class="label">LIVE SEARCH</span><strong>Showing real results for “${esc(state.query)}”</strong><small>Matched across every connected seller</small></div><button type="button" id="clearSearch">Clear</button>`;
    $("#clearSearch").onclick = () => { state.query = ""; $("#searchInput").value = ""; syncUrl(); setRailHeading(); load("discover"); };
  } else {
    $("#railLabel").textContent = "LIVE"; $("#railTitle").textContent = `Coming up in ${state.city}`; $("#searchSummary").hidden = true;
  }
}
function syncUrl() { const p = new URLSearchParams(); if (state.query) p.set("q", state.query); if (state.city !== "Toronto") p.set("city", state.city); history.replaceState(null, "", p.toString() ? "?" + p : location.pathname); }

$("#searchForm").addEventListener("submit", (e) => {
  e.preventDefault();
  state.query = $("#searchInput").value.trim(); state.city = $("#citySelect").value; state.when = $("#whenSelect").value; state.active = null;
  syncUrl(); setRailHeading(); load(state.query ? "search" : "discover");
  $("#discover").scrollIntoView({ behavior: "smooth" });
});
$("#whenSelect").addEventListener("change", (e) => { state.when = e.target.value; renderRail(); });
$$(".tabs button").forEach((b) => b.addEventListener("click", () => {
  $$(".tabs button").forEach((x) => x.classList.toggle("active", x === b));
  state.category = b.dataset.category;
  if (state.query) renderRail(); else { state.active = null; load("discover"); }
}));
$("#eventRail").addEventListener("click", (e) => {
  const save = e.target.closest(".save-event"); if (save) { e.stopPropagation(); toggleSave(state.events[+save.dataset.i]); return; }
  const card = e.target.closest(".event-stub"); if (card) openEvent(state.events[+card.dataset.i]);
});
$("#eventRail").addEventListener("keydown", (e) => { if (e.key === "Enter") { const card = e.target.closest(".event-stub"); if (card) openEvent(state.events[+card.dataset.i]); } });
$("#saveMarket").addEventListener("click", () => state.active && toggleSave(state.active));
$("#savedButton").addEventListener("click", () => $("#savedDrawer").classList.add("open"));
$("#closeDrawer").addEventListener("click", () => $("#savedDrawer").classList.remove("open"));

(function init() {
  const p = new URLSearchParams(location.search);
  state.query = p.get("q") || ""; state.city = p.get("city") || "Toronto";
  $("#searchInput").value = state.query;
  if (![...$("#citySelect").options].some((o) => o.value === state.city)) $("#citySelect").add(new Option(state.city));
  $("#citySelect").value = state.city;
  renderSaved(); setRailHeading(); load(state.query ? "search" : "discover");
})();
