// ---------- RADIMCOM community (community.py): SETTINGS › NETWORK › COMMUNITY ----------
// Loaded after mqttwx.js and uses its globals ($, bodyTab, mqttApi, wxAge). app.js calls cmtySetStart when the page opens.
// Texts of other people never get in here; the own ones go in by textContent.
// Cost: one small request every 2 s while the page is open, none otherwise.

let cmtyTimer = null;
let cmtyFilled = "";          // the inputs were filled for this state of the account (not again while the user types)
let cmtyTerms = false;        // the terms were asked for
let cmtyLast = null;

const cmtyPanel = () => document.querySelector('[data-set-panel="cmty"]');
const cmtyOpen = () => bodyTab === "set" && !cmtyPanel().hidden && !document.hidden;

function cmtySetStart() {
  cmtyFilled = "";
  cmtyLoad();
  if (!cmtyTimer) cmtyTimer = setInterval(() => { if (cmtyOpen()) cmtyLoad(); else { clearInterval(cmtyTimer); cmtyTimer = null; } }, 2000);
}

async function cmtyLoad() {
  try { cmtyRender(await mqttApi("/api/community")); } catch (e) { $("cmtySt").textContent = e.message; }
}

async function cmtyLoadTerms() {
  cmtyTerms = true;
  const box = $("cmtyTermsText");
  box.textContent = "Loading…";
  try { box.textContent = (await mqttApi("/api/community/info")).terms; } catch (e) { box.textContent = e.message; cmtyTerms = false; }
}

const CMTY_STATE = { "": "not registered", PENDING: "waiting for the admin", APPROVED: "approved: enter the key", REJECTED: "not accepted", ACTIVE: "active" };

function cmtyKv(box, rows) {
  box.replaceChildren(...rows.filter((r) => r[1]).flatMap(([k, v, cls]) => {
    const a = document.createElement("span"), b = document.createElement("span");
    a.textContent = k;
    b.textContent = b.title = v;
    if (cls) b.className = cls;
    return [a, b];
  }));
}

function cmtyRender(d) {
  cmtyLast = d;
  if (typeof cmtyKeyState === "function") cmtyKeyState({ active: d.status === "ACTIVE", status: d.conn.status, error: d.conn.error, connect: d.connect, ...(d.conn.status === "off" ? { ann: null } : {}) });   // the COMMUNITY key (cmtytab.js)
  const reg = d.status === "" || d.status === "REJECTED";           // the form of the registration
  const active = d.status === "ACTIVE", key = d.status === "PENDING" || d.status === "APPROVED" || !!d.reset;
  if (cmtyFilled !== `x${d.status}`) {
    cmtyFilled = `x${d.status}`;
    $("cmtyNick").value = d.nick || d.station.nick || "";
    $("cmtyEmail").value = d.email || "";
    $("cmtyNote").value = d.note || "";
    $("cmtyKey").value = "";
    $("cmtyShare").checked = d.share;
    $("cmtyReceive").checked = d.receive;
    for (const k of CMTY_RECV) { $(`cmtyRecv_${k}`).checked = d.recv.includes(k); }
    for (const k of CMTY_SEND) $(`cmtySend_${k}`).checked = d.send.includes(k);
    for (const k of CMTY_CATS) $(`cmtyCat_${k}`).checked = d.ism_cats.includes(k);
    $("cmtyListed").checked = d.listed;
    $("cmtyVfo").checked = d.share_vfo;
    $("cmtyPrec").value = d.prec;
    $("cmtyDev").value = d.device;
    $("cmtyQth").value = d.qth;
    $("cmtyText").value = d.msg;
  }
  $("cmtyRegF").hidden = $("cmtyRegC").hidden = !reg;
  $("cmtyKeyF").hidden = !key;
  $("cmtyAccC").hidden = reg;
  $("cmtyPw").hidden = $("cmtyAsk").hidden = $("cmtyDel").hidden = !active;
  $("cmtyForget").hidden = active;
  if (reg && !cmtyTerms) cmtyLoadTerms();
  $("cmtySt").textContent = d.reset ? (d.key_issued ? "new key issued: enter it" : "asked for a new key") : CMTY_STATE[d.status] || d.status;
  $("cmtySt").classList.toggle("err", d.status === "REJECTED");
  $("cmtyAccB").classList.toggle("lit", active);
  $("cmtyAccB").classList.toggle("warn", key);
  $("cmtyAccB").classList.toggle("bad", d.status === "REJECTED");
  cmtyKv($("cmtyAccKv"), [["Userid", d.userid], ["Reason", d.reason, "err"], ["Locator", reg ? (d.station.set ? d.station.locator : "set it in SETTINGS › STATION") : "", d.station.set ? "" : "err"],
    ["E-mail", reg ? "" : d.email], ["Server", d.server.replace(/^https:\/\//, "")]]);

  const c = d.conn, bad = c.status === "error" || (c.status === "connecting" && !!c.error);
  $("cmtyShareB").classList.toggle("off", !active);
  for (const x of $("cmtyShareB").querySelectorAll("input, select, button")) x.disabled = !active;
  $("cmtyShareSt").textContent = !active ? "after the activation" : d.share ? "" : "off: nothing is sent";
  $("cmtyConnB").classList.toggle("lit", c.status === "connected");
  $("cmtyConnB").classList.toggle("bad", bad);
  $("cmtyConnSt").textContent = c.status === "connected" ? "online" : active && !d.connect ? "disconnected" : c.status;
  $("cmtyConnSt").classList.toggle("err", bad);
  const now = Date.now() / 1000;
  cmtyKv($("cmtyConnKv"), [["Broker", d.broker || "—"], ["Online", c.since ? wxAge(Math.round(now - c.since)) : ""], ["Error", c.error, "err"],
    ["Sent", c.tx ? `${c.tx} × · last ${wxAge(Math.round(now - c.last))} ago` : ""],
    ["Decoded", d.dec_out && d.dec_out[0] ? `${d.dec_out[0]} msg · ${d.dec_out[1]} kB / h` : ""]]);
  if (typeof cmtyBlockedRender === "function") cmtyBlockedRender(d);          // cmtyvfo.js
  $("cmtyLinkC").hidden = !active;
  $("cmtyLink").textContent = d.connect ? "DISCONNECT" : "CONNECT";
  $("cmtyLink").title = d.connect ? "Ends the connection to the server, also after a restart: you are offline for the others and you do not see them. Your account and choices stay" : "Connects to the server again, with the choices as they were";
  const text = d.sent && d.share ? JSON.stringify(d.sent, null, 1) : "Nothing was sent.";
  if ($("cmtySent").textContent !== text) $("cmtySent").textContent = text;
}

function cmtyNote(id, text, bad) {
  const n = $(id);
  n.textContent = n.title = text;
  n.classList.toggle("err", !!bad);
  clearTimeout(n._t);
  n._t = setTimeout(() => { n.textContent = n.title = ""; }, bad ? 15000 : 5000);
}

/** A key of the page: the request, its result beside the key, the page from the answer. */
async function cmtyDo(btn, note, path, body, done) {
  btn.disabled = true;
  cmtyNote(note, "…");
  try {
    const d = await mqttApi(path, body);
    cmtyFilled = "";
    cmtyRender(d);
    cmtyNote(note, done);
  } catch (e) { cmtyNote(note, e.message, true); }
  btn.disabled = false;
}

const CMTY_SEND = ["adsb", "fr24", "sonde", "ism"];
const CMTY_CATS = ["weather", "tpms", "remote", "security", "alarm", "meter", "other"];
const CMTY_RECV = ["adsb", "sonde", "ism"];      // the decoded data sent and received
$("cmtyReg").addEventListener("click", () => cmtyDo($("cmtyReg"), "cmtyMsg", "/api/community/register",
  { nick: $("cmtyNick").value.trim(), email: $("cmtyEmail").value.trim(), note: $("cmtyNote").value.trim(), terms: $("cmtyTerms").checked }, "Sent to the admin"));
$("cmtyAct").addEventListener("click", () => cmtyDo($("cmtyAct"), "cmtyAccMsg", "/api/community/activate", { key: $("cmtyKey").value }, "Activated: tick Share and SAVE, the others see you then"));
$("cmtySave").addEventListener("click", () => cmtyDo($("cmtySave"), "cmtySaveMsg", "/api/community",
  { share: $("cmtyShare").checked, receive: $("cmtyReceive").checked, recv: CMTY_RECV.filter((k) => $(`cmtyRecv_${k}`).checked), send: CMTY_SEND.filter((k) => $(`cmtySend_${k}`).checked), ism_cats: CMTY_CATS.filter((k) => $(`cmtyCat_${k}`).checked), listed: $("cmtyListed").checked, share_vfo: $("cmtyVfo").checked, prec: $("cmtyPrec").value, device: $("cmtyDev").value, qth: $("cmtyQth").value, msg: $("cmtyText").value }, "Saved"));
$("cmtyLink").addEventListener("click", () => cmtyDo($("cmtyLink"), "cmtyLinkMsg", "/api/community", { connect: !cmtyLast.connect }, cmtyLast.connect ? "Disconnected" : "Connecting"));
$("cmtyPw").addEventListener("click", () => cmtyDo($("cmtyPw"), "cmtyAccMsg", "/api/community/password", {}, "New password in use"));
$("cmtyAsk").addEventListener("click", () => cmtyDo($("cmtyAsk"), "cmtyAccMsg", "/api/community/ask_key", {}, "The admin was asked"));
$("cmtyDel").addEventListener("click", () => {
  if (confirm(`Delete the account ${cmtyLast.userid} on the server? Your data there is removed. It cannot be taken back.`)) cmtyDo($("cmtyDel"), "cmtyMsg", "/api/community/delete", {}, "Deleted");
});
$("cmtyForget").addEventListener("click", () => {
  if (confirm("Forget this application in RADIMCOM? The server keeps it until the admin decides.")) cmtyDo($("cmtyForget"), "cmtyMsg", "/api/community/forget", {}, "Forgotten");
});
