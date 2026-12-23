// Runs before first paint. Shows the ticket-tear opening once per browser session, and only on a plain visit.
(function () {
  const root = document.documentElement;
  if (matchMedia("(prefers-reduced-motion: reduce)").matches || location.search || location.hash) return;
  try {
    if (sessionStorage.getItem("seatscout-intro")) return;
    sessionStorage.setItem("seatscout-intro", "1");
  } catch { return; }
  root.classList.add("intro-on");
  const gestures = ["pointerdown", "keydown", "wheel", "touchmove"];
  const done = () => { root.classList.remove("intro-on", "intro-skip"); gestures.forEach((g) => removeEventListener(g, skip)); };
  const skip = () => { root.classList.add("intro-skip"); setTimeout(done, 420); };
  gestures.forEach((g) => addEventListener(g, skip, { passive: true }));
  setTimeout(done, 2500); // a timer, not animationend, so the page can never stay covered
})();
