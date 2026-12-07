"use strict";
// KEYS HIDE (experimental, keyshide.css): folds away the row of function keys and the MONITOR / RECORD part of the
// master section, so the lower part with the tabs gets their height. In their place a thin strip: the mouse over it
// shows them over the lower part (peek, nothing in the layout moves), a click on the strip pins them back; the small
// key at the bottom left of the key row hides them again. Kept in localStorage "keysShown". No timers while idle.
(() => {
  const head = document.getElementById("radioHead");
  const keys = head && head.querySelector(".r-keys");
  const vol = head && head.querySelector(".r-master .vol");
  if (!keys || !vol) return;
  const root = document.documentElement;
  const save = (v) => { try { localStorage.setItem("keysShown", v); } catch (e) { /* no storage */ } };
  const load = () => { try { return localStorage.getItem("keysShown"); } catch (e) { return null; } };

  const hide = document.createElement("button");
  hide.type = "button";
  hide.className = "kh-hide";
  const TIP_HIDE = "Hide the function keys and MONITOR / RECORD: the tabs below get their height. A thin strip stays: the mouse over it shows them for a moment, a click on it brings them back";
  const TIP_PIN = "Bring the keys back for good";
  keys.append(hide);

  const strip = document.createElement("div");
  strip.className = "kh-strip";
  strip.setAttribute("role", "button");
  strip.tabIndex = 0;
  strip.textContent = "▾ KEYS · MONITOR · RECORD ▾";
  strip.title = "Function keys, MONITOR and RECORD are hidden: the mouse here shows them, a click brings them back for good";
  keys.after(strip);

  // hidden, the key row is positioned against the whole head (not its grid cell): it keeps the width of its column
  // (the strip's), so it wraps and is measured (fitStage) as when shown, and it opens right under the strip
  const fitWidth = () => {
    const off = root.classList.contains("keys-off");
    keys.style.width = off ? `${strip.offsetWidth}px` : "";
    keys.style.top = off ? "0px" : "";
    if (off) keys.style.top = `${strip.offsetTop + strip.offsetHeight + 4 - keys.offsetTop}px`;   // whatever box top is taken from
  };
  window.addEventListener("resize", fitWidth);
  let peekTimer = 0;
  const peek = (on, delay) => {
    clearTimeout(peekTimer);
    peekTimer = setTimeout(() => root.classList.toggle("keys-peek", on), delay);
  };
  const show = (on) => {
    clearTimeout(peekTimer);
    root.classList.remove("keys-peek");
    root.classList.toggle("keys-off", !on);
    fitWidth();
    hide.textContent = on ? "▴ KEYS" : "▾ PIN";
    hide.title = on ? TIP_HIDE : TIP_PIN;
    save(on ? "1" : "0");
  };
  show(load() !== "0");

  hide.addEventListener("click", (e) => { e.stopPropagation(); show(root.classList.contains("keys-off")); });
  strip.addEventListener("click", () => show(true));
  strip.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); show(true); } });
  // peek: in over the strip (short delay, so a mouse passing by does not flash it), out of all three parts
  for (const el of [strip, keys, vol]) {
    el.addEventListener("mouseenter", () => {
      if (!root.classList.contains("keys-off")) return;
      if (el === strip || root.classList.contains("keys-peek")) peek(true, el === strip ? 180 : 0);
    });
    el.addEventListener("mouseleave", () => { if (root.classList.contains("keys-peek")) peek(false, 350); });
  }
})();
