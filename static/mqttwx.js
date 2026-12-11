// ---------- MQTT (mqtt.py) and MQTT WEATHER (mqttwx.py): SETTINGS › NETWORK › MQTT and the weather in the AD ----------
// Loaded after app.js and uses its globals ($, bodyTab, escHtml, renderAd). The launcher holds the one MQTT connection of
// the station; this page asks it (relative URLs = the launcher, like /api/sysload). app.js calls mqttSetStart when the
// SETTINGS page opens and wxAdOn / wxAdRender from renderAd (the weather goes last, only without RDS).
// Cost: one small request every WX_POLL_MS (WX_IDLE_MS while MQTT WEATHER is not set up), none while the page is hidden.

const WX_POLL_MS = 20000;
const WX_IDLE_MS = 60000;
const WX_STALE_S = 900;                 // = mqttwx.STALE_S: older values are not shown
const WX_Q = [                          // quantity, name, unit, decimals
  ["temp", "Temperature", "°C", 1], ["hum", "Humidity", "%", 0], ["press", "Pressure", "hPa", 1],
  ["wind", "Wind speed", "", 1], ["wdir", "Wind direction", "°", 0]];
const WX_COMPASS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"];
let wxInfo = null;                      // the last /api/mqtt/weather
let mqttTimer = null;                   // SETTINGS page poll
let mqttFilled = false;                 // the inputs were filled from the server (not again while the page is open)
let mqttTestRes = null;                 // the last TEST answer, shown in place of the last values until SAVE / 60 s
let mqttTestTimer = null;

async function mqttApi(path, body) {
  const r = await fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : undefined);
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.error || `HTTP ${r.status}`);
  return d;
}

const wxCompass = (deg) => WX_COMPASS[Math.round(((deg % 360) + 360) % 360 / 22.5) % 16];
const wxTrend = (t) => (t == null ? "" : `<i class="wx-tr${t > 0 ? " up" : t < 0 ? " dn" : ""}" title="Trend of the last 30 min: ${t > 0 ? "rising" : t < 0 ? "falling" : "steady"}">${t > 0 ? "↑" : t < 0 ? "↓" : "→"}</i>`);
const wxFresh = (x) => !!x && x.v != null && x.age != null && x.age < WX_STALE_S;
const wxAge = (s) => (s == null ? "—" : s < 120 ? `${s} s` : s < 7200 ? `${Math.round(s / 60)} min` : `${Math.round(s / 3600)} h`);
/** The wind arrow: where the wind blows to (from the direction + 180°). */
const wxArrow = (deg) => `<svg class="wx-arrow" viewBox="-6 -6 12 12" style="transform: rotate(${Math.round(deg + 180)}deg)" aria-hidden="true"><path d="M0 -5L3.2 4L0 2.2L-3.2 4Z"/></svg>`;

// ----- AD (renderAd in app.js) -----

function wxAdOn() { return !!wxInfo && wxInfo.configured && wxInfo.fresh; }

function wxAdRender() {
  const v = wxInfo.values || {}, u = wxInfo.wind_unit || "m/s";
  const f = (q, d) => (wxFresh(v[q]) ? v[q].v.toFixed(d) : null);
  const parts = [];
  const t = f("temp", 1);
  const tip = WX_Q.filter(([q]) => wxFresh(v[q])).map(([q, n, un, d]) => `${n} ${v[q].v.toFixed(d)} ${q === "wind" ? u : un} (${wxAge(v[q].age)} ago)`).join("\n");
  let side1 = "", side2 = "";
  if (f("hum", 0) != null) side1 += `<span class="wx-hum">${f("hum", 0)}<small>%</small>${wxTrend(v.hum.trend)}</span>`;
  if (f("press", 1) != null) side1 += `<span class="wx-press">${Math.round(v.press.v)}<small>hPa</small>${wxTrend(v.press.trend)}</span>`;
  if (f("wind", 1) != null || f("wdir", 0) != null) {
    side2 = `<span class="wx-wind">${f("wind", 1) != null ? `${f("wind", 1)}<small>${u}</small>${wxTrend(v.wind.trend)}` : ""}` +
      `${f("wdir", 0) != null ? `${wxArrow(v.wdir.v)}<b>${wxCompass(v.wdir.v)}</b>` : ""}</span>`;
  }
  if (t != null) parts.push(`<span class="wx-temp">${t}<small>°C</small>${wxTrend(v.temp.trend)}</span>`);
  parts.push(`<span class="wx-side"><span class="wx-row">${side1}</span>${side2 ? `<span class="wx-row">${side2}</span>` : ""}</span>`);
  const box = $("adWx");
  const net = wxInfo.source === "online";
  const html = `<span class="wx-tag${net ? " net" : ""}">${net ? "NET" : "WX"}</span>${parts.join("")}`;
  if (box._html !== html) { box._html = html; box.innerHTML = html; }
  const src = net ? `Open-Meteo for the QTH (model)${wxInfo.sky ? ` · ${wxInfo.sky}` : ""}${wxInfo.gust != null ? ` · gusts ${wxInfo.gust.toFixed(1)} ${u}` : ""}`
    : "Your weather station over MQTT";
  box.title = `${src} · SETTINGS › WEATHER\n${tip}`;
}

async function wxPoll() {
  let next = WX_IDLE_MS;
  if (!document.hidden) {
    try {
      const d = await mqttApi("/api/weather");
      const was = wxAdOn(), before = JSON.stringify(wxInfo);
      wxInfo = d;
      if (d.configured) next = WX_POLL_MS;
      if (was || wxAdOn() || before !== JSON.stringify(d)) renderAd();
    } catch { /* the launcher restarting: try again later */ }
  } else next = WX_POLL_MS;
  setTimeout(wxPoll, next);
}
setTimeout(wxPoll, 1500);

// ----- SETTINGS › NETWORK › MQTT -----

function mqttPanelOpen() {
  const p = document.querySelector('[data-set-panel="mqtt"]');
  return bodyTab === "set" && p && !p.hidden && !document.hidden;
}

function mqttSetStart() {
  mqttFilled = false;
  mqttSetLoad();
  if (!mqttTimer) mqttTimer = setInterval(() => { if (mqttPanelOpen()) mqttSetLoad(); else { clearInterval(mqttTimer); mqttTimer = null; } }, 2000);
}

async function mqttSetLoad() {
  try {
    const [c, w] = await Promise.all([mqttApi("/api/mqtt"), mqttApi("/api/mqtt/weather?full=1")]);
    mqttSetRender(c, w);
  } catch (e) { $("mqttSt").textContent = e.message; }
}

/** The 5 rows of topic + JSON key (made once). */
function mqttTopicRows() {
  const box = $("mqttTopics");
  if (box.childElementCount) return;
  box.innerHTML = `<span class="mqtt-h">Quantity</span><span class="mqtt-h">Topic</span><span class="mqtt-h" title="Empty = the usual names are tried">JSON key</span>` +
    WX_Q.map(([q, n]) => `<span class="mqtt-q" title="${n}">${n}</span>` +
      `<input id="mqttT_${q}" spellcheck="false" placeholder="${q === "temp" ? "home/weather/temperature" : ""}" title="MQTT topic (+ and # allowed)">` +
      `<input id="mqttK_${q}" spellcheck="false" placeholder="auto" title="The name of the value in a JSON payload (a.b for a nested one); empty = the usual names">`).join("");
}

function mqttSetRender(c, w) {
  mqttTopicRows();
  if (!mqttFilled) {
    mqttFilled = true;
    $("mqttServer").value = c.server || "";
    $("mqttPort").value = c.server ? c.port : "";
    $("mqttUser").value = c.user || "";
    $("mqttPass").value = "";
    $("mqttPass").placeholder = c.has_password ? "(stored)" : "";
    $("mqttTls").checked = !!c.tls;
    $("mqttOn").checked = c.on !== false;
    const cfg = w.cfg || { topics: {} };
    for (const [q] of WX_Q) {
      const x = cfg.topics[q] || {};
      $(`mqttT_${q}`).value = x.topic || "";
      $(`mqttK_${q}`).value = x.key || "";
    }
    $("mqttWindUnit").value = cfg.wind_unit || "m/s";
    $("mqttPressMsl").checked = cfg.press_msl !== false;
  }
  if (w.alt != null) {
    $("mqttPressMslT").textContent = `Pressure to sea level (QTH ${Math.round(w.alt)} m)`;
    $("mqttPressMslT").title = w.alt ? "" : "The altitude of the QTH is 0 m: set it in SETTINGS › STATION";
  }
  const st = !c.server ? "no server set" : !c.on ? "not used" : c.status;
  const bad = c.status === "error" || (c.server && c.on && c.status === "connecting" && c.error);
  $("mqttSt").textContent = st;
  $("mqttSt").classList.toggle("err", !!bad);
  const blk = $("mqttConnB");
  blk.classList.toggle("lit", c.status === "connected");
  blk.classList.toggle("bad", !!bad);
  const since = c.since ? Math.round(Date.now() / 1000 - c.since) : null;
  const kv = [
    ["Connection", c.server ? `${c.server}:${c.port}${c.tls ? " · TLS" : ""}${since != null ? ` · ${wxAge(since)}` : ""}` : "—"],
    ["Error", c.error || ""],
    ["Messages", c.status === "connected" || c.rx ? `${c.rx || 0} in · ${c.tx || 0} out` : ""],
  ].filter((r) => r[1]);
  $("mqttKv").innerHTML = kv.map(([k, v]) => `<span>${k}</span><span class="${k === "Error" ? "err" : ""}" title="${escHtml(v)}">${escHtml(v)}</span>`).join("");
  const nTop = WX_Q.filter(([q]) => (w.values || {})[q]).length;
  $("mqttWxSt").textContent = nTop ? `${nTop} of 5 topics` : "no topic set";
  $("mqttWxB").classList.toggle("lit", w.configured && w.fresh);
  mqttValRender(w);
}

/** LAST VALUES (or the TEST answer): value + trend, its age, the raw payload. */
function mqttValRender(w) {
  const test = mqttTestRes, u = $("mqttWindUnit").value || "m/s";
  $("mqttValTitle").textContent = test ? "TEST" : "LAST VALUES";
  $("mqttValB").classList.toggle("warn", !!test);
  $("mqttValSt").textContent = test ? (test.ok ? `connected · ${Object.keys(test.values).length} of ${test.topics} topics in ${test.waited} s` : test.error)
    : w.fresh ? "" : w.configured ? "nothing fresh" : "";
  $("mqttValSt").classList.toggle("err", !!test && !test.ok);
  const vals = test ? test.values : w.values || {};
  const rows = WX_Q.map(([q, n, un, d]) => {
    const x = vals[q];
    const unit = q === "wind" ? u : un;
    if (!x && !(test && $(`mqttT_${q}`).value.trim())) return test || !(w.values || {})[q] ? "" : `<tr><th>${n}</th><td colspan="3" class="muted">—</td></tr>`;
    if (!x) return `<tr><th>${n}</th><td colspan="3" class="muted">nothing arrived</td></tr>`;
    const val = x.v == null ? `<span class="err">${x.raw ? "not a number" : "—"}</span>`
      : `<b>${x.v.toFixed(d)}</b>${q === "wdir" ? "" : " "}${unit}${q === "wdir" ? ` ${wxCompass(x.v)}` : ""}${test ? "" : wxTrend(x.trend)}`;
    const age = test ? (x.retained ? "retained" : "live") : `${wxAge(x.age)}${x.n ? ` · ${x.n}/30` : ""}`;
    const raw = x.raw || "";
    return `<tr><th title="${escHtml(x.topic || "")}">${n}</th><td>${val}</td><td class="muted" title="${test ? "retained = the last value kept by the server" : "age · values in the trend history"}">${age}</td>` +
      `<td class="mqtt-raw" title="${escHtml(raw)}">${escHtml(raw)}</td></tr>`;
  }).join("");
  $("mqttVal").innerHTML = rows || `<tr><td class="muted">Set the server and the topics, then TEST or SAVE.</td></tr>`;
}

function mqttForm() {
  const conn = { server: $("mqttServer").value.trim(), port: Number($("mqttPort").value) || ($("mqttTls").checked ? 8883 : 1883),
    user: $("mqttUser").value.trim(), password: $("mqttPass").value, tls: $("mqttTls").checked, on: $("mqttOn").checked };
  const topics = {};
  for (const [q] of WX_Q) topics[q] = { topic: $(`mqttT_${q}`).value.trim(), key: $(`mqttK_${q}`).value.trim() };
  return { conn, weather: { topics, wind_unit: $("mqttWindUnit").value, press_msl: $("mqttPressMsl").checked } };
}

function mqttNote(text) {
  $("mqttMsg").textContent = text;
  clearTimeout(mqttNote.t);
  mqttNote.t = setTimeout(() => { $("mqttMsg").textContent = ""; }, 4000);
}

$("mqttSave").addEventListener("click", async () => {
  const f = mqttForm();
  try {
    await mqttApi("/api/mqtt", f.conn);
    await mqttApi("/api/mqtt/weather", f.weather);
    mqttTestRes = null;
    mqttFilled = false;
    mqttNote("Saved");
    await mqttSetLoad();
    setTimeout(wxRefresh, 2000);      // the AD at once, not after the next poll
  } catch (e) { mqttNote(`Not saved: ${e.message}`); }
});

$("mqttTest").addEventListener("click", async () => {
  const btn = $("mqttTest");
  btn.disabled = true;
  mqttNote("Testing… (up to 8 s)");
  try {
    mqttTestRes = await mqttApi("/api/mqtt/test", mqttForm());
    clearTimeout(mqttTestTimer);
    mqttTestTimer = setTimeout(() => { mqttTestRes = null; }, 60000);
    mqttNote(mqttTestRes.ok ? "Test done" : "Test failed");
    mqttSetLoad();
  } catch (e) { mqttNote(`Test failed: ${e.message}`); }
  btn.disabled = false;
});

async function wxRefresh() {
  try { wxInfo = await mqttApi("/api/weather"); renderAd(); } catch { /* next poll */ }
}
