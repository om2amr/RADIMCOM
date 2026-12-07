"use strict";
// QSO LOGGED bubble (DECODERS › FT8, over the station map): when FT8 TX logs a QSO (ft8qso.py writes it to
// data\logs\ft8_qso.adi after RR73 goes out or RRR / RR73 comes in), a card like the HAMLOG call card shows for
// FT8LOG_SHOW_MS: "saved to the log", the call with its country, band, reports, grid and distance, QRZ.com name and
// place (only with QRZ auto lookup on in HAMLOG › QRZ.COM, from its 30-day cache), the earlier QSOs with the call and
// the bands worked, and eQSL AUTO UPLOAD when it is on. The mouse over it holds it; a click on × closes it.
// ft8tx.js calls ft8LoggedCheck(t) with every FT8 TX status: one string compare; the bubble asks the launcher
// (/api/hamlog/call, /config, /lookup) once per QSO. Uses globals of app.js / hamlog.js / callcty.js.

const FT8LOG_SHOW_MS = 10000, FT8LOG_FADE_MS = 400;
var ft8LogSeen = null, ft8LogTimer = null, ft8LogBox = null;

const ft8LogKey = (e) => (e ? `${e.call}|${e.date}|${e.time}` : "");

/** Every FT8 TX status: a new first entry of the logged list = a QSO just logged (not the ones of the page's start). */
function ft8LoggedCheck(t) {
  const e = (t.logged || [])[0], key = ft8LogKey(e);
  if (ft8LogSeen === null) { ft8LogSeen = key; return; }
  if (!key || key === ft8LogSeen) return;
  ft8LogSeen = key;
  ft8LogShow(e);
}

async function ft8LogShow(e) {
  const map = $("ft8MapBox");
  if (!map) return;
  if (!ft8LogBox) {
    ft8LogBox = document.createElement("div");
    ft8LogBox.className = "ft8log";
    ft8LogBox.addEventListener("mouseenter", () => clearTimeout(ft8LogTimer));
    ft8LogBox.addEventListener("mouseleave", () => ft8LogHideLater(1500));
    ft8LogBox.addEventListener("click", (ev) => { if (ev.target.closest(".ft8log-x")) ft8LogHide(); });
    map.append(ft8LogBox);
  }
  ft8LogBox.innerHTML = ft8LogHtml(e, null, null, null);
  ft8LogBox.classList.remove("out");
  ft8LogBox.hidden = false;
  ft8LogHideLater(FT8LOG_SHOW_MS);
  // the rest from HAMLOG (launcher): earlier QSOs, the QRZ.com card, eQSL upload; the card stays if they fail
  const get = (p) => fetch(p).then((r) => (r.ok ? r.json() : null)).catch(() => null);
  const [info, cfg] = await Promise.all([get(`/api/hamlog/call?c=${encodeURIComponent(e.call)}`), get("/api/hamlog/config")]);
  const qrz = cfg && cfg.qrz_auto && cfg.has_qrz_password ? await get(`/api/hamlog/lookup?c=${encodeURIComponent(e.call)}`) : null;
  if (ft8LogSeen === ft8LogKey(e) && !ft8LogBox.hidden) ft8LogBox.innerHTML = ft8LogHtml(e, info, cfg, qrz && qrz.data);
}

function ft8LogHideLater(ms) {
  clearTimeout(ft8LogTimer);
  ft8LogTimer = setTimeout(ft8LogHide, ms);
}
function ft8LogHide() {
  clearTimeout(ft8LogTimer);
  if (!ft8LogBox) return;
  ft8LogBox.classList.add("out");
  ft8LogTimer = setTimeout(() => { ft8LogBox.hidden = true; }, FT8LOG_FADE_MS);
}

function ft8LogHtml(e, info, cfg, q) {
  const call = e.call, band = e.freq_hz ? ft8TxBand(e.freq_hz) : "";
  const hhmm = `${(e.time || "").slice(0, 2)}:${(e.time || "").slice(2, 4)}`;
  const cty = typeof callCountry === "function" ? callCountry(call) : null;
  const head = `<div class="hl-ci-head"><span class="ft8log-ok">✓ QSO LOGGED</span><span class="ft8log-t">${escHtml(hhmm)} UTC</span>` +
    `<button class="ft8log-x" title="Close">×</button></div>` +
    `<div class="hl-ci-head"><a class="hl-ci-call" href="https://www.qrz.com/db/${encodeURIComponent(call)}" target="_blank" rel="noopener" title="${escHtml(call)} on QRZ.com">${escHtml(call)} <span>↗</span></a>` +
    `<span class="hl-ci-cty">${cty && typeof callCtyHtml === "function" ? callCtyHtml(call) : ""}</span></div>`;
  const facts = [band && `<b>${escHtml(band)}</b> FT8`, `sent <b>${escHtml(e.sent || "—")}</b> · rcvd <b>${escHtml(e.rcvd || "—")}</b>`,
    e.grid && escHtml(e.grid), e.km != null && `<b>${e.km.toLocaleString("en")} km</b>`].filter(Boolean).map((s) => `<span>${s}</span>`).join("");
  let qrz = "";
  if (q) {
    const name = hlTitle([q.fname, q.name].filter(Boolean).join(" ")), place = hlUniq([hlTitle(q.addr2), q.state, q.country]).join(", ");
    qrz = `<div class="hl-ci-qrz"><span class="hl-ci-lbl">QRZ.COM</span><b>${escHtml(name)}</b><span class="pl" title="${escHtml(place)}">${escHtml(place)}</span></div>`;
  }
  let log = `<div class="hl-ci-sum"><span>saved to the log: <b>data\\logs\\ft8_qso.adi</b> and HAMLOG</span></div>`;
  if (info && info.qsos) {
    // the QSO just made is not "earlier" (HAMLOG may already have taken it from the ADIF file)
    const earlier = info.qsos.filter((r) => !(r.qso_date === e.date && (r.time_on || "").slice(0, 4) === (e.time || "").slice(0, 4)));
    const n = info.n - (info.qsos.length - earlier.length);
    const bands = [...new Set(earlier.map((r) => r.band).filter(Boolean))];
    if (band && !bands.includes(band)) bands.push(band);
    const order = typeof HL_BAND_ORDER !== "undefined" ? HL_BAND_ORDER : [];
    bands.sort((a, b) => order.indexOf(a) - order.indexOf(b));
    log += n > 0 ? `<div class="hl-ci-sum"><span>earlier: <b>${n}</b> QSO${n > 1 ? "s" : ""}</span><span>last ${escHtml(hlTs(earlier[0] && earlier[0].ts).slice(0, 10))}</span></div>`
      : `<div class="hl-ci-sum"><span><b>first QSO</b> with ${escHtml(call)}</span></div>`;
    log += `<div class="chips hl-ci-bands"><span class="hl-ci-lbl">BANDS WORKED</span>${bands.map((b) => `<i class="sdg-c${b === band ? " on" : ""}">${escHtml(b)}</i>`).join("")}</div>`;
  }
  if (cfg && cfg.eqsl_auto) log += `<div class="hl-ci-sum"><span>eQSL: goes out with AUTO UPLOAD within a minute</span></div>`;
  return head + qrz + `<div class="hl-ci-facts">${facts}</div>` + log;
}
