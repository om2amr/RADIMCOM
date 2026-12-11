// ---------- SETTINGS › STATION-WIDE › WEATHER (wxsource.py): which weather the AD shows, MQTT or Open-Meteo ----------
// Loaded after mqttwx.js and uses its helpers (WX_Q, wxCompass, wxTrend, wxAge, wxFresh, mqttApi, wxRefresh). app.js calls
// wxSetStart when the page opens; it asks the launcher every 5 s while the page is open (Open-Meteo itself is asked by
// the server at most every 15 min).

let wxSetTimer = null;
let wxSetFilled = false;

function wxSetOpen() {
  const p = document.querySelector('[data-set-panel="wx"]');
  return bodyTab === "set" && p && !p.hidden && !document.hidden;
}

function wxSetStart() {
  wxSetFilled = false;
  wxSetLoad();
  if (!wxSetTimer) wxSetTimer = setInterval(() => { if (wxSetOpen()) wxSetLoad(); else { clearInterval(wxSetTimer); wxSetTimer = null; } }, 5000);
}

async function wxSetLoad() {
  try { wxSetRender(await mqttApi("/api/weather?full=1&online=1")); } catch (e) { $("wxSrcSt").textContent = e.message; }
}

/** Rows of a value table: name, value + unit (+ trend), age. */
function wxSetRows(w, unit) {
  const v = (w && w.values) || {};
  const rows = WX_Q.filter(([q]) => v[q]).map(([q, n, un, d]) => {
    const x = v[q], u = q === "wind" ? unit : un;
    const val = x.v == null ? '<span class="muted">—</span>'
      : `<b>${x.v.toFixed(d)}</b>${q === "wdir" ? "" : " "}${u}${q === "wdir" ? ` ${wxCompass(x.v)}` : ""}${wxTrend(x.trend)}`;
    return `<tr><th>${n}</th><td>${val}</td><td class="muted"${wxFresh(x) ? "" : ' style="color: var(--amber)"'}>${wxAge(x.age)}</td></tr>`;
  });
  return rows.join("");
}

function wxSetRender(d) {
  const c = d.cfg || {}, ad = d.ad || {};
  if (!wxSetFilled) {
    wxSetFilled = true;
    for (const r of document.querySelectorAll('input[name="wxSrc"]')) r.checked = r.value === c.ad;
    $("wxWindUnit").value = c.wind_unit || "m/s";
  }
  const shown = ad.source === "off" ? "nothing shown" : !ad.configured ? "not set up" : !ad.fresh ? "no fresh values"
    : ad.source === "online" ? "AD shows Open-Meteo" : "AD shows MQTT";
  $("wxSrcSt").textContent = shown;
  $("wxSrcB").classList.toggle("lit", ad.source !== "off" && ad.configured && ad.fresh);
  $("wxSrcB").classList.toggle("warn", ad.source !== "off" && !(ad.configured && ad.fresh));
  const use = c.ad === "auto" ? ad.source : c.ad;

  const m = d.mqtt || {};
  $("wxMqttSt").textContent = !m.configured ? "not set up" : m.mqtt !== "connected" ? m.mqtt : m.fresh ? "fresh" : "nothing fresh";
  $("wxMqttB").classList.toggle("lit", use === "mqtt" && m.configured && m.fresh);
  $("wxMqttB").classList.toggle("off", use !== "mqtt");
  $("wxMqttVal").innerHTML = wxSetRows(m, m.wind_unit || "m/s") || `<tr><td class="muted">Set the server and the topics in SETTINGS › NETWORK › MQTT.</td></tr>`;

  const o = d.online || {};
  $("wxNetSt").textContent = o.error ? o.error : o.fresh ? (o.sky || "fresh") : "…";
  $("wxNetSt").classList.toggle("err", !!o.error);
  $("wxNetSt").title = o.error || o.sky || "";
  $("wxNetB").classList.toggle("lit", use === "online" && !!o.fresh);
  $("wxNetB").classList.toggle("off", use !== "online");
  $("wxNetVal").innerHTML = wxSetRows(o, o.wind_unit || "m/s");
  const kv = [
    ["QTH", o.pos ? `${o.pos[0].toFixed(2)}, ${o.pos[1].toFixed(2)}${o.elevation != null ? ` · ${Math.round(o.elevation)} m` : ""}` : ""],
    ["Gusts", o.gust != null ? `${o.gust.toFixed(1)} ${o.wind_unit}` : ""],
    ["Model", o.model || ""],
    ["Downloaded", o.fetched ? `${wxAge(Math.round(Date.now() / 1000 - o.fetched))} ago` : ""],
  ].filter((r) => r[1]);
  $("wxNetKv").innerHTML = kv.map(([k, v]) => `<span>${k}</span><span title="${escHtml(v)}">${escHtml(v)}</span>`).join("");
}

$("wxSave").addEventListener("click", async () => {
  const r = document.querySelector('input[name="wxSrc"]:checked');
  try {
    await mqttApi("/api/weather", { ad: r ? r.value : "mqtt", wind_unit: $("wxWindUnit").value });
    $("wxMsg").textContent = "Saved";
    wxSetFilled = false;
    await wxSetLoad();
    wxRefresh();                     // the AD at once
  } catch (e) { $("wxMsg").textContent = `Not saved: ${e.message}`; }
  setTimeout(() => { $("wxMsg").textContent = ""; }, 3000);
});

$("wxMqttGo").addEventListener("click", () => { const k = document.querySelector('#setTabs [data-set-tab="mqtt"]'); if (k) k.click(); });
