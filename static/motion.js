// Decoration only. The site works the same without this file, on touch screens and with reduced motion.
(function () {
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const mouse = matchMedia("(hover: hover) and (pointer: fine)").matches;
  const $ = (s) => document.querySelector(s);
  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));

  /* The menu follows the section being read. */
  const links = [...document.querySelectorAll('.masthead nav a[href^="#"]')];
  const spots = links.map((a) => ({ a, el: $(a.getAttribute("href")) })).filter((s) => s.el);
  let spying = false;
  function spy() {
    spying = false;
    const line = innerHeight * 0.4, visible = spots.filter((s) => s.el.getClientRects().length);
    let now = visible[0];
    visible.forEach((s) => { if (s.el.getBoundingClientRect().top <= line) now = s; });
    if (visible.length && scrollY > 0 && innerHeight + scrollY >= document.documentElement.scrollHeight - 4) now = visible[visible.length - 1];
    spots.forEach((s) => { const on = s === now; s.a.classList.toggle("active", on); on ? s.a.setAttribute("aria-current", "location") : s.a.removeAttribute("aria-current"); });
  }
  const queueSpy = () => { if (!spying) { spying = true; requestAnimationFrame(spy); } };
  addEventListener("scroll", queueSpy, { passive: true });
  addEventListener("resize", queueSpy);
  document.addEventListener("seatscout:open", queueSpy);

  const toggle = $("#charmToggle");
  if (calm) return;

  /* Sections ease in the first time they are reached. */
  const watch = new IntersectionObserver((seen) => seen.forEach((s) => { if (s.isIntersecting) { s.target.classList.add("seen"); watch.unobserve(s.target); } }), { rootMargin: "0px 0px -8% 0px" });
  document.querySelectorAll(".about, .saved, .about dl > div").forEach((el) => { if (el.getBoundingClientRect().top > innerHeight) { el.classList.add("reveal"); watch.observe(el); } });

  document.addEventListener("seatscout:open", (e) => {
    if (e.detail.first) return;
    $(".event-header").animate([{ clipPath: "inset(0 100% 0 0)" }, { clipPath: "inset(0 0 0 0)" }], { duration: 420, easing: "cubic-bezier(.2,.7,.2,1)" });
    $(".detail-layout").animate([{ opacity: 0, transform: "translateY(14px)" }, { opacity: 1, transform: "none" }], { duration: 380, easing: "ease-out" });
  });

  /* Saving sends a ticket to the counter in the menu. */
  document.addEventListener("seatscout:saved", (e) => {
    const from = e.detail.from.getBoundingClientRect(), count = $("#savedCount"), to = count.getBoundingClientRect();
    const t = document.createElement("i");
    t.className = "flying-ticket";
    document.body.append(t);
    const x0 = from.left + from.width / 2 - 17, y0 = from.top + from.height / 2 - 9, x1 = to.left + to.width / 2 - 17, y1 = Math.max(-30, to.top);
    const flight = t.animate([
      { transform: `translate(${x0}px, ${y0}px) rotate(0) scale(1.25)` },
      { transform: `translate(${(x0 + x1) / 2}px, ${Math.min(y0, y1) + Math.abs(y0 - y1) * 0.3}px) rotate(-200deg) scale(1.1)`, offset: 0.5 },
      { transform: `translate(${x1}px, ${y1}px) rotate(-360deg) scale(.6)` },
    ], { duration: 620, easing: "cubic-bezier(.45,.05,.4,1)" });
    flight.finished.catch(() => {}).then(() => { t.remove(); count.animate([{ transform: "scale(1)" }, { transform: "scale(1.45)" }, { transform: "scale(1)" }], { duration: 260 }); });
  });

  /* The hero's print dots swell under the pointer, with one sweep when the page opens. */
  const hero = $(".hero"), dots = document.createElement("canvas");
  dots.className = "hero-dots"; dots.setAttribute("aria-hidden", "true"); hero.prepend(dots);
  const ink = dots.getContext("2d"), GAP = 17, REACH = 130;
  let W = 0, H = 0, spot = { x: -999, y: 0, on: 0 }, aim = { x: -999, y: 0, on: 0 }, sweep = -REACH, painting = 0;
  function size() { const d = Math.min(2, devicePixelRatio || 1); W = hero.clientWidth; H = hero.clientHeight; dots.width = W * d; dots.height = H * d; ink.setTransform(d, 0, 0, d, 0, 0); paint(); }
  function paint() {
    ink.clearRect(0, 0, W, H);
    for (let y = GAP / 2, row = 0; y < H; y += GAP, row++) for (let x = (row % 2 ? GAP : GAP / 2); x < W; x += GAP) {
      const near = Math.max(0, 1 - Math.hypot(x - spot.x, y - spot.y) / REACH) * spot.on;
      const wave = sweep < W + REACH ? Math.max(0, 1 - Math.abs(x + y * 0.4 - sweep) / 90) * 0.7 : 0;
      const e = Math.max(near, wave);
      ink.fillStyle = e > 0.02 ? `rgba(239,199,96,${0.1 + e * 0.5})` : "rgba(255,248,233,.09)";
      ink.beginPath(); ink.arc(x, y, 0.9 + e * 3.4, 0, 7); ink.fill();
    }
  }
  function flow() {
    spot.x += (aim.x - spot.x) * 0.2; spot.y += (aim.y - spot.y) * 0.2; spot.on += (aim.on - spot.on) * 0.12;
    if (sweep < W + REACH) sweep += W / 55;
    paint();
    const moving = Math.abs(aim.x - spot.x) + Math.abs(aim.y - spot.y) > 0.4 || Math.abs(aim.on - spot.on) > 0.01 || sweep < W + REACH;
    painting = moving ? requestAnimationFrame(flow) : 0;
  }
  const wake = () => { if (!painting) painting = requestAnimationFrame(flow); };
  new ResizeObserver(size).observe(hero);
  size();
  setTimeout(wake, document.documentElement.classList.contains("intro-on") ? 1500 : 250);

  if (!mouse) return;

  hero.addEventListener("pointermove", (e) => {
    const b = hero.getBoundingClientRect(); aim = { x: e.clientX - b.left, y: e.clientY - b.top, on: 1 };
    if (spot.on < 0.02) { spot.x = aim.x; spot.y = aim.y; }
    wake();
  });
  hero.addEventListener("pointerleave", () => { aim.on = 0; wake(); });

  /* Event tickets lean toward the pointer and it uncovers the real photo. Buttons lean a little too. */
  let leaning = null, pulled = null;
  const flat = (el) => ["--rx", "--ry"].forEach((p) => el.style.removeProperty(p));
  document.addEventListener("pointermove", (e) => {
    const target = e.target instanceof Element ? e.target : null;
    const stub = target && target.closest(".rail:not(.waiting) .stub");
    if (leaning && leaning !== stub) flat(leaning);
    leaning = stub;
    if (stub) {
      const b = stub.getBoundingClientRect(), x = clamp((e.clientX - b.left) / b.width, 0, 1), y = clamp((e.clientY - b.top) / b.height, 0, 1);
      stub.style.setProperty("--ry", `${(x - 0.5) * 11}deg`); stub.style.setProperty("--rx", `${(0.5 - y) * 8}deg`);
      const art = stub.querySelector(".stub-art").getBoundingClientRect();
      stub.style.setProperty("--mx", `${e.clientX - art.left}px`); stub.style.setProperty("--my", `${e.clientY - art.top}px`);
    }
    const tix = target && target.closest(".tix");
    if (pulled && pulled !== tix) pulled.style.translate = "";
    pulled = tix;
    if (tix) { const b = tix.getBoundingClientRect(); tix.style.translate = `${clamp((e.clientX - b.left - b.width / 2) * 0.09, -5, 5)}px ${clamp((e.clientY - b.top - b.height / 2) * 0.12, -3, 3)}px`; }
  }, { passive: true });

  /* Clicking a control punches the ticket. */
  const chads = ["#8f1f25", "#e0a82e", "#fff8e9", "#5f663a"];
  document.addEventListener("click", (e) => {
    if (!e.detail || !(e.target instanceof Element) || !e.target.closest("button, a")) return; // e.detail is 0 for keyboard clicks
    for (let i = 0; i < 9; i++) {
      const c = document.createElement("i"), a = (i / 9) * 6.28 + Math.random() * 0.5, far = 22 + Math.random() * 30;
      c.className = "chad"; c.style.background = chads[i % 4]; document.body.append(c);
      const x = e.clientX - 3, y = e.clientY - 3;
      c.animate([{ transform: `translate(${x}px, ${y}px)`, opacity: 1 }, { transform: `translate(${x + Math.cos(a) * far}px, ${y + Math.sin(a) * far}px)`, opacity: 1, offset: 0.45 }, { transform: `translate(${x + Math.cos(a) * far * 1.2}px, ${y + Math.sin(a) * far + 34}px)`, opacity: 0 }], { duration: 620, easing: "cubic-bezier(.15,.7,.4,1)" }).finished.catch(() => {}).then(() => c.remove());
    }
  });

  /* A ticket hangs from the pointer on a string. The real pointer is left alone. */
  const charm = document.createElement("div");
  charm.className = "charm"; charm.setAttribute("aria-hidden", "true");
  charm.innerHTML = '<svg><path/></svg><span><b>Admit one</b></span>';
  document.body.append(charm);
  const thread = charm.querySelector("path"), tag = charm.querySelector("span"), word = charm.querySelector("b");
  const N = 6, LEN = 6, STEP = 1000 / 120;
  let rope = null, hand = { x: 0, y: 0 }, tilt = 0, last = 0, debt = 0, swinging = 0, idle = 0, enabled = true;
  try { enabled = localStorage.getItem("seatscout-charm") !== "off"; } catch {}

  function label(el) {
    if (!el || el.closest("input, select, textarea, #priceChart")) return null;
    const heart = el.closest("[data-save], #saveMarket");
    if (heart) return heart.getAttribute("aria-pressed") === "true" ? "Saved" : "Save me";
    if (el.closest("[data-remove]")) return "Remove";
    if (el.closest('[type="submit"]')) return "Search";
    if (el.closest('a[target="_blank"]')) return "To seller";
    if (el.closest("[data-open], .stub, .programme tbody tr")) return "Open";
    if (el.closest(".tabs button")) return "Pick me";
    if (el.closest("button, a")) return "Go";
    return "Admit one";
  }
  function step() {
    for (let i = 1; i < N; i++) { const p = rope[i], vx = (p.x - p.px) * 0.975, vy = (p.y - p.py) * 0.975; p.px = p.x; p.py = p.y; p.x += vx; p.y += vy + (i === N - 1 ? 0.2 : 0.12); }
    rope[0].x = hand.x; rope[0].y = hand.y;
    for (let k = 0; k < 8; k++) for (let i = 1; i < N; i++) {
      const a = rope[i - 1], b = rope[i], dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy) || 1, off = (d - LEN) / d, share = i === 1 ? 1 : 0.5;
      b.x -= dx * off * share; b.y -= dy * off * share;
      if (i > 1) { a.x += dx * off * 0.5; a.y += dy * off * 0.5; }
    }
  }
  function swing(now) {
    // The first frame always moves: its timestamp can be earlier than the pointer event that asked for it.
    debt = last ? Math.min(debt + Math.max(0, now - last), 60) : STEP; last = now;
    while (debt >= STEP) { step(); debt -= STEP; }
    const end = rope[N - 1], before = rope[N - 3], want = clamp(Math.atan2(end.x - before.x, end.y - before.y) * -57.3, -75, 75);
    tilt += (want - tilt) * 0.25;
    thread.setAttribute("d", "M" + rope.map((p) => `${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join("L"));
    tag.style.transform = `translate(${end.x}px, ${end.y}px) translateX(-50%) rotate(${tilt.toFixed(2)}deg)`;
    const speed = rope.reduce((sum, p) => sum + Math.abs(p.x - p.px) + Math.abs(p.y - p.py), 0);
    swinging = speed > 0.15 || Math.abs(want - tilt) > 0.2 || Math.hypot(hand.x - rope[0].x, hand.y - rope[0].y) > 0.5 ? requestAnimationFrame(swing) : 0;
  }
  function show(on) { charm.classList.toggle("on", on); }
  document.addEventListener("pointermove", (e) => {
    if (!enabled || e.pointerType !== "mouse") return;
    hand = { x: e.clientX + 5, y: e.clientY + 15 };
    if (!rope || !charm.classList.contains("on")) rope = Array.from({ length: N }, (_, i) => ({ x: hand.x, y: hand.y + i * LEN, px: hand.x, py: hand.y + i * LEN }));
    const text = label(e.target instanceof Element ? e.target : null);
    if (text && word.textContent !== text) word.textContent = text;
    charm.classList.toggle("small", !!text && text === "Open" && !e.target.closest(".stub"));
    show(!!text);
    clearTimeout(idle); idle = setTimeout(() => show(false), 2200); // never sits on top of what you are reading
    if (!swinging) { last = 0; debt = 0; swinging = requestAnimationFrame(swing); }
  }, { passive: true });
  document.documentElement.addEventListener("pointerleave", () => show(false));
  document.addEventListener("seatscout:saved", () => { word.textContent = "Saved"; });

  if (toggle) {
    const say = () => { toggle.textContent = enabled ? "Hide the cursor ticket" : "Show the cursor ticket"; };
    toggle.hidden = false; say();
    toggle.addEventListener("click", () => { enabled = !enabled; try { localStorage.setItem("seatscout-charm", enabled ? "on" : "off"); } catch {} if (!enabled) show(false); say(); });
  }
})();
