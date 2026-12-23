// ---------- SETTINGS › MQTT · WHOLE STATION: a remote broker or the built-in one (mqttbroker.py) ----------
// Loaded before mqttwx.js, which polls /api/mqtt/setup while the page is open and calls mqttConnFill / mqttConnRender /
// mqttConnSave; the globals of app.js and mqttwx.js (mqttApi, wxAge, escHtml, $, vbase) are used at run time only.

let mqMode = "remote";                  // the mode shown in the block (saved only by SAVE)
let mqState = null;                     // the last /api/mqtt/setup

function mqttShowMode(mode) {
  mqMode = mode;
  for (const b of $("mqttMode").children) {
    b.classList.toggle("on", b.dataset.mqmode === mode);
    b.setAttribute("aria-checked", String(b.dataset.mqmode === mode));
  }
  $("mqttRemoteForm").hidden = mode !== "remote";
  $("mqttLocalForm").hidden = mode !== "local";
  $("mqttTest").hidden = mode !== "remote";
}

function mqttConnFill(s) {
  const r = s.remote, b = s.broker;
  $("mqttServer").value = r.server || "";
  $("mqttPort").value = r.server ? r.port : "";
  $("mqttUser").value = r.user || "";
  $("mqttPass").value = "";
  $("mqttPass").placeholder = r.has_password ? "(stored)" : "";
  $("mqttTls").checked = !!r.tls;
  $("mqttOn").checked = r.on !== false;
  $("mbPort").value = b.port;
  $("mbUser").value = b.user || "";
  $("mbPass").value = "";
  $("mbPass").placeholder = b.has_password ? "(stored)" : "required";
  $("mbLan").checked = !!b.lan;
  const own = $("mqttMode").querySelector('[data-mqmode="local"]');
  own.disabled = b.installed === false;
  own.title = own.disabled ? "Not installed: run the RADIMCOM setup again and tick the MQTT broker" : "RADIMCOM runs its own MQTT broker, so no Mosquitto is needed, and the station uses it";
  mqState = s;
  mqttShowMode(s.mode);
}

/** The state line, the key/value rows and the border for the shown mode. */
function mqttConnRender(s) {
  mqState = s;
  const c = s.station, b = s.broker, local = mqMode === "local";
  let st, bad = false, lit = false, kv;
  if (mqMode !== s.mode) {
    st = "not saved";
    kv = [["Now", s.mode === "local" ? "local broker running" : c.server && c.on ? `${c.server}:${c.port}` : "not connected"],
      ["", "SAVE to switch"]];
  } else if (!local) {
    st = !c.server ? "no server set" : !c.on ? "not used" : c.status;
    bad = c.status === "error" || !!(c.server && c.on && c.status === "connecting" && c.error);
    lit = c.status === "connected";
    const since = c.since ? Math.round(Date.now() / 1000 - c.since) : null;
    kv = [["Connection", c.server ? `${c.server}:${c.port}${c.tls ? " · TLS" : ""}${since != null ? ` · ${wxAge(since)}` : ""}` : "—"],
      ["Error", c.error || ""],
      ["Messages", c.status === "connected" || c.rx ? `${c.rx || 0} in · ${c.tx || 0} out` : ""]];
  } else {
    bad = b.status === "error" || c.status === "error";
    lit = b.status === "on" && !bad;
    st = b.status === "error" ? "error" : `${b.clients.length} client${b.clients.length === 1 ? "" : "s"}`;
    const now = Date.now() / 1000;
    const cl = b.clients.slice(0, 6).map((x) => `${x.id || x.peer} · ${x.subs} sub · ${wxAge(Math.round(now - x.since))}`);
    kv = [["Listening", b.status === "on" ? `${b.lan ? "LAN" : "this PC only"} · port ${b.port}${b.user ? " · login" : ""}` : ""],
      ["Station", c.status],
      ["Error", b.error || c.error || ""],
      ["Messages", b.status === "on" ? `${b.rx} in · ${b.tx} out · ${b.retained} retained` : ""],
      ...cl.map((t, i) => [i ? "" : "Clients", t]),
      ["", b.clients.length > 6 ? `+ ${b.clients.length - 6} more` : ""]];
  }
  $("mqttSt").textContent = st;
  $("mqttSt").classList.toggle("err", bad);
  $("mqttConnB").classList.toggle("lit", lit);
  $("mqttConnB").classList.toggle("bad", bad);
  $("mqttKv").innerHTML = kv.filter((r) => r[1]).map(([k, v]) => `<span>${k}</span><span class="${k === "Error" ? "err" : ""}" title="${escHtml(v)}">${escHtml(v)}</span>`).join("");
}

/** SAVE of the block: one call switches the broker and the station client; conn = the remote form. */
function mqttConnSave(conn) {
  return mqttApi("/api/mqtt/setup", mqMode === "local"
    ? { mode: "local", port: Number($("mbPort").value) || 1883, user: $("mbUser").value.trim(), password: $("mbPass").value, lan: $("mbLan").checked }
    : { mode: "remote", ...conn });
}

$("mqttMode").addEventListener("click", (e) => {
  const b = e.target.closest("[data-mqmode]");
  if (!b) return;
  mqttShowMode(b.dataset.mqmode);
  if (mqState) mqttConnRender(mqState);
});

// ----- send the new broker to the remote dongles (rtltcp-manager 1.4.6+) -----

let mqDlgSeq = 0;

async function mqttDlgOpen(saved) {
  const c = saved.station, local = saved.mode === "local", old = saved.old;
  if (!c.server || !c.on) return;       // nothing to send
  const seq = ++mqDlgSeq;
  let servers = [];
  try {
    const r = await fetch(vbase + "/api/rtltcp/servers");
    servers = ((await r.json()).servers || []).filter((x) => x.status && x.status.mqtt);
  } catch { return; }
  if (seq !== mqDlgSeq || !servers.length) return;
  const closed = local && !saved.broker.lan;
  const what = local ? `the local broker of this PC, port ${c.port}` : `${c.server}:${c.port}${c.tls ? " · TLS" : ""}`;
  $("mqttDlgText").textContent = closed
    ? "The local broker does not allow the LAN, so the remote dongles cannot reach it. Tick “Allow the LAN” and SAVE to send it to them."
    : `The station now uses ${what}. Tick the servers which shall publish there${c.password ? " (the password goes to them unencrypted over the LAN)" : ""}:`;
  $("mqttDlgList").innerHTML = servers.map((x) => {
    const m = x.status.mqtt, on = !!(m.on && m.server);
    const tick = on && (old.local || !old.server || m.server === old.server);
    const now = on ? `now ${m.server}:${m.port}` : "MQTT off";
    const name = x.status.hostname ? `${x.status.hostname} · ${x.host}` : x.server;
    return `<label><input type="checkbox" value="${escHtml(x.server)}"${tick ? " checked" : ""}${closed ? " disabled" : ""}> ${escHtml(name)}</label>` +
      `<span title="${escHtml(now)}">${escHtml(now)}</span>`;
  }).join("");
  $("mqttDlgMsg").textContent = "";
  $("mqttDlgSend").hidden = closed;
  $("mqttDlgSend").disabled = false;
  $("mqttDlgNo").textContent = closed ? "CLOSE" : "NOT NOW";
  $("mqttDlg").hidden = false;
  $("mqttDlgNo").focus();
}

$("mqttDlgForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const rows = [...$("mqttDlgList").querySelectorAll("input:checked")];
  if (!rows.length) { $("mqttDlgMsg").textContent = "No server ticked"; return; }
  $("mqttDlgSend").disabled = true;
  $("mqttDlgMsg").textContent = "Sending…";
  const done = await Promise.all(rows.map(async (box) => {
    const out = box.closest("label").nextElementSibling;
    let res;
    try {
      res = await mqttApi(`${vbase}/api/rtltcp/mqtt`, { server: box.value, action: "station" });
    } catch (err) {
      out.textContent = out.title = `error: ${err.message}`;
      out.className = "err";
      return false;
    }
    out.textContent = out.title = `ok · ${res.broker || "sent"}`;
    out.className = "ok";
    return true;
  }));
  const n = done.filter(Boolean).length;
  $("mqttDlgMsg").textContent = `Sent to ${n} of ${done.length}`;
  $("mqttDlgSend").hidden = true;
  $("mqttDlgNo").textContent = "CLOSE";
});
$("mqttDlgNo").addEventListener("click", () => { mqDlgSeq++; $("mqttDlg").hidden = true; });
$("mqttDlg").addEventListener("keydown", (e) => { if (e.key === "Escape") $("mqttDlg").hidden = true; });
