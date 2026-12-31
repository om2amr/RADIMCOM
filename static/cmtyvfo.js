// ---------- LISTEN: the VFO of another member of the community as the source of a VFO here (community_vfo.py) ----------
// Loaded after cmtytab.js and spyshare.js; uses their globals and those of app.js ($, srcs, srcsLoad, srcsDraw, srcsBox, srcsApi,
// srcsStarting, setBodyTab, showSetTab, cmtyEl, spyText). Texts of the members go into the page only by textContent / title / escHtml.
// Cost: one small request every 5 s while SETTINGS › SPYSERVER is open.

const CMTY_WARN = "Let the members of the community listen to this VFO?\n\n" +
  "· A member who listens may tune the VFO (its dongle), also while you use it. Not while the FT-897 follows it, a decoder, a satellite, SCAN or REC runs.\n" +
  "· With the port forwarded on your router (NETWORKING SETUP) the samples go directly to the member, not encrypted: up to 38 Mbit/s for the whole band, about 2 Mbit/s for a narrow one. The member sees your public IP address.\n" +
  "· Without it only VIP members (allowed by the admin of the community) can listen: over the community server, encrypted, a narrow channel (160 kHz), and nobody sees your address.\n\nYou can disconnect or block a member in the list of the clients.";

// ----- the card of a VFO in the COMMUNITY tab -----

const cmtySpyMHz = (r) => (r ? `${+(r[0] / 1e6).toFixed(3)}–${+(r[1] / 1e6).toFixed(3)} MHz` : "");
/** The line "Listen" of a shared VFO (no longer in the card). */
const cmtySpyText = (v) => [`${v.spy.n ?? 0} / ${v.spy.max ?? "?"}`, cmtySpyMHz(v.spy.range_hz), v.spy.ctl ? "" : "no tuning", v.spy.relay ? "relay" : ""].filter(Boolean).join(" · ");

const CMTY_RELAY = "It goes over the relay of the community server, only for VIP members (ask the admin of the community): a channel of at most 160 kHz, so no WFM, DAB and VDL2";

function cmtyListenKey(u, d, v) {
  const mine = u.uid === cmtyD.uid;                 // a device of mine: the relay of the server never serves its owner, only the direct way (same network, or the port open)
  const can = v.spy.open || v.spy.relay;
  const b = cmtyEl("button", "key small cmty-use", "USE AS SDR SOURCE", can
    ? `Hear this VFO as if it were yours: it becomes the source of one of your VFOs (SETTINGS › SDR SOURCES), all over your decoders and your own tuning${v.spy.ctl ? "" : " inside the band it receives now"}. RETURN gives your VFO its own source back${v.spy.open ? "" : mine ? ".\nThe port of this device is closed to the internet: it works only on the same network (the relay of the server does not serve your own devices)" : `.\n${CMTY_RELAY}`}`
    : "The internet does not reach the port of this VFO: its owner must forward it on the router");
  b.disabled = !can || !cmtyDevUp(d);
  b.addEventListener("click", async () => {
    b.disabled = true;
    b.textContent = "ASKING…";
    try {
      const x = await srcsApi("/api/community/vfo/listen", { uid: u.uid, host: d.host, vfo: v.vfo });
      setBodyTab("set");
      showSetTab("src");
      await srcsLoad(JSON.stringify(srcs.slots) !== srcs.base);       // what is being changed there stays
      srcs.picked = `${x.driver}|${x.serial}`;
      srcs.pickedFrom = "pool";
      srcsDraw();
      srcsBox("srcsSaveMsg", "info", `<b>${escHtml(x.owner)}</b>: click the VFO that shall listen to it, then APPLY. RETURN on that VFO gives its own source back.${x.relay ? " It goes over the relay of the community server: a channel of at most 160 kHz, so no WFM, DAB and VDL2." : ""}`);
    } catch (e) { cmtySay(`VFO ${v.vfo} of ${u.nick}: ${e.message}`); }
    b.textContent = "USE AS SDR SOURCE";
    b.disabled = false;
  });
  return b;
}

// ----- RETURN: the VFO back to its own source -----

async function cmtyReturn(name) {
  if (!confirm(`VFO ${name}: stop listening and go back to its own source and settings?`)) return;
  try {
    const j = await srcsApi("/api/sources/return", { vfo: name });
    await srcsStarting(j.restart);
  } catch (e) { alert(e.message); }
}
$("srcsSlots").addEventListener("click", (e) => {
  const b = e.target.closest("[data-ret]");
  if (b) cmtyReturn(b.dataset.ret);
});

/** The VFO window: whose VFO it listens to; a click = RETURN. */
function cmtyVfoTag(v, row, s) {
  const tag = row.querySelector(".src-tag");
  if (!tag) return;
  const src = (s && s.cmty_src) || "";
  tag.hidden = !src;
  if (!src || tag.dataset.src === src) return;
  tag.dataset.src = src;
  const own = !v.chain;
  tag.textContent = src + (own ? " ↩" : "");
  tag.title = `This VFO listens to ${src} of the community, not to your own receiver: nothing it hears is reported as yours` + (own ? "\nclick: RETURN to its own source" : "");
  tag.onclick = own ? (e) => { e.stopPropagation(); cmtyReturn(v.name); } : null;
}

// ----- SETTINGS › SPYSERVER: the line Community of a VFO -----

let cmtySpy = null, cmtySpyAt = 0;

const cmtySpyRow = (k) => `<div class="spy-ctl spy-cm">
        <label class="switch" title="Members of the RADIMCOM community may listen to this VFO (LISTEN… in their COMMUNITY tab) with a code they get on request. It works also with On off: then nobody else gets in, and the VFO is never announced in the Airspy directory. A member controls the dongle, whatever Control says"><input type="checkbox" id="spyCm_${k}"><span></span> Community</label>
        <label title="After so many minutes a member makes room when another one waits or you tune this VFO. 0 = no limit">Limit <input type="number" id="spyCmLim_${k}" min="0" max="1440" step="5"> min</label>
        <span class="spy-cmst" id="spyCmSt_${k}"></span>
      </div>`;

/** The switch takes effect at once, the first time after the warning. */
function cmtySpyWire(v, k) {
  $(`spyCm_${k}`).onchange = (e) => {
    const on = e.target.checked;
    if (on && recall("cmtyVfoOk") !== "1") {
      if (!confirm(CMTY_WARN)) { e.target.checked = false; return; }
      store("cmtyVfoOk", "1");
    }
    spySave(v, { community: on }).then(() => { cmtySpyAt = 0; });
  };
}

function cmtySpyTick() {
  if (Date.now() - cmtySpyAt < 5000) return;
  cmtySpyAt = Date.now();
  srcsApi("/api/community/vfo").then((d) => { cmtySpy = d; }, (e) => { cmtySpy = { why: e.message }; });
}

/** [text, class, tooltip] of the line. */
function cmtySpyState(d) {
  const c = cmtySpy;
  if (d.chained || !d.community || !c) return ["", ""];
  if (c.why) return [c.why, "warn", `The members do not see this VFO: ${c.why}`];
  const open = (c.ports || {})[d.port];
  if (open === true) return ["reachable", "ok", `The community server reached the port ${d.port} at ${c.ip}: the members can listen`];
  if (c.relay && open === false) return ["over the relay", "ok", `The internet does not reach the port ${d.port} at ${c.ip}, so only VIP members (allowed by the admin of the community) can listen, over the community server: a channel of at most 160 kHz. For all members and the whole band forward the port on the router (NETWORKING SETUP)`];
  if (open === false) return [`port ${d.port} not reachable`, "err", `The community server cannot reach the port ${d.port} at ${c.ip}: forward it on the router (NETWORKING SETUP). Checked again every 5 minutes`];
  return c.error ? [c.error, "err"] : ["checking the port…", "warn", "The community server tries the port (within a minute)"];
}

function cmtySpyRender(k, d, fill) {
  if (fill) {
    $(`spyCm_${k}`).checked = !!d.community;
    $(`spyCmLim_${k}`).value = d.cm_limit;
  }
  $(`spyCm_${k}`).disabled = $(`spyCmLim_${k}`).disabled = !!d.chained;
  const [text, cls, tip] = cmtySpyState(d);
  spyText(`spyCmSt_${k}`, text, tip);
  $(`spyCmSt_${k}`).className = `spy-cmst ${cls}`;
}

/** The keys of a client in the table: DISCONNECT, and BLOCK of a member. */
const cmtySpyKeys = (c) => `<button class="spy-x" data-kick="${escHtml(c.addr)}" title="DISCONNECT${c.member ? ": this member may ask again in 10 minutes" : ""}">✕</button>` +
  (c.member ? `<button class="spy-x" data-block="${escHtml(c.member)}" title="BLOCK ${escHtml(c.member)}: never again on any of your VFOs (undo: SETTINGS › COMMUNITY)">⊘</button>` : "");
$("spyGrid").addEventListener("click", async (e) => {
  const b = e.target.closest(".spy-x");
  if (!b) return;
  const v = spyVfos().find((x) => b.closest(".spy-b").id === `spyB_${spyId(x)}`);
  if (b.dataset.block && !confirm(`Block ${b.dataset.block}? This member will not be able to listen to any of your VFOs.`)) return;
  try {
    if (b.dataset.block) await srcsApi("/api/community/vfo/block", { uid: b.dataset.block, on: true });
    else await spyFetch(`${v.base}/api/spyshare/kick`, { addr: b.dataset.kick });
  } catch (err) { alert(err.message); }
  spyTick();
});

// ----- SETTINGS › COMMUNITY: the blocked members -----

function cmtyBlockedRender(d) {
  const box = $("cmtyBlocked"), l = d.blocked || [], key = l.join();
  box.hidden = !l.length;
  if (box.dataset.key === key) return;
  box.dataset.key = key;
  box.replaceChildren(cmtyEl("span", "", "Blocked:"), ...l.map((uid) => {
    const b = cmtyEl("button", "key small", `${uid} ✕`, `Let ${uid} listen to your shared VFOs again`);
    b.addEventListener("click", () => srcsApi("/api/community/vfo/block", { uid, on: false }).then(() => { box.dataset.key = ""; cmtyLoad(); }, (e) => cmtyNote("cmtySaveMsg", e.message, true)));
    return b;
  }));
}
if (cmtyLast) cmtyBlockedRender(cmtyLast);
