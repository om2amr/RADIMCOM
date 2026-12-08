// SETTINGS › FT-897 › HUNT (ft8hunt.py hunt_prefs): what HUNT calls and in which order. The kinds NEW DXCC / BAND /
// GRID / CALL: ticked = called, the top one first, moved with ▲ ▼; and which station of one kind comes first (RARER /
// STRONGER / FARTHER). Kept in data\ft8tx.json for the whole station (/api/ft8tx/settings). rig.js calls huntSetLoad()
// when the tab opens; nothing runs otherwise.
const HUNT_KINDS = {
  dxcc: ["NEW DXCC", "A country (DXCC entity) never worked"],
  band: ["NEW BAND", "A country worked, but not on this band"],
  grid: ["NEW GRID", "A grid square (4 characters) not worked on this band"],
  call: ["NEW CALL", "A station never worked (on any band)"],
};
let huntOrd = [];            // [[kind, on]], the priority from the top

function huntDraw() {
  $("huntOrd").innerHTML = huntOrd.map(([k, on], i) => {
    const [name, tip] = HUNT_KINDS[k];
    return `<label class="${on ? "" : "off"}" title="${tip}${on ? "" : " (not called)"}"><input type="checkbox" data-i="${i}"${on ? " checked" : ""}><span>${i + 1}. ${name}</span></label>`
      + `<button class="key small" data-mv="${i},-1" title="Higher priority"${i ? "" : " disabled"}>▲</button>`
      + `<button class="key small" data-mv="${i},1" title="Lower priority"${i < huntOrd.length - 1 ? "" : " disabled"}>▼</button>`;
  }).join("");
  const on = huntOrd.filter((x) => x[1]).map((x) => HUNT_KINDS[x[0]][0].slice(4));
  const st = $("huntSetSt");
  st.textContent = on.length ? on.join(" › ") : "nothing ticked";
  st.title = st.textContent;
  st.classList.toggle("err", !on.length);
  $("huntSetB").classList.toggle("lit", on.length > 0);
}

async function huntSetLoad() {
  try {
    const d = await ft8TxApi(null, "/api/ft8tx/settings"), c = d.cfg || {};
    const set = String(c.hunt_order || "dxcc,band,grid,call").split(",").filter((k) => HUNT_KINDS[k]);
    huntOrd = [...set.map((k) => [k, true]), ...Object.keys(HUNT_KINDS).filter((k) => !set.includes(k)).map((k) => [k, false])];
    $("huntBy").value = c.hunt_by || "rare";
    $("huntH").value = String(c.hunt_h || 2);
    huntSkipShow(d.hunt_skip);
    huntDraw();
  } catch (e) { $("huntSetSt").textContent = e.message; }
}

function huntSkipShow(list) {
  const el = $("huntSkipN"), n = (list || []).length;
  el.textContent = `Not called: ${n ? `${n} · ${list.join(" ")}` : "none"}`;
  el.dataset.tip = el.dataset.tip || el.title;
  el.title = n ? `${list.join(", ")}\n\n${el.dataset.tip}` : el.dataset.tip;
  $("huntSkipClr").disabled = !n;
}
$("huntSkipClr").addEventListener("click", async () => {
  try {
    await ft8TxApi({ cmd: "hunt_skip", call: "*", on: false });
    huntSetLoad();
  } catch (e) { $("huntSetMsg").textContent = e.message; }
});

// ---------- right click on a station (FT8 decode table, QSO window): STOP CALLING IN HUNT / CALL IN HUNT AGAIN ----------
let huntPop = null;
function huntPopClose() { if (huntPop) { huntPop.remove(); huntPop = null; } }
/** The station under the mouse: the call clicked, else the sender of the row (a CQ: its call before the grid). */
function huntCallAt(e) {
  const sp = e.target.closest(".t-call, .q-call");
  if (sp) return sp.textContent.replace(/[<>]/g, "");
  const tr = e.target.closest("tr[data-msg]");
  if (!tr) return "";
  const w = tr.dataset.msg.replace(/[<>]/g, "").split(/\s+/);
  if (w[0] !== "CQ") return w[1] || "";
  return w[w.length - (/^[A-R]{2}\d{2}$/.test(w[w.length - 1]) ? 2 : 1)] || "";
}
function huntPopOpen(e, call) {
  huntPopClose();
  const off = !!(ft8tx.hunt && (ft8tx.hunt.skip || []).includes(call));
  const d = document.createElement("div");
  d.className = "hunt-pop";
  d.innerHTML = `<button class="key small" title="${off ? "HUNT may call this station again" : "HUNT never calls this station (the whole station, kept until you allow it again; a double click still calls it)"}">`
    + `${off ? "CALL" : "STOP CALLING"} <b>${escHtml(call)}</b> ${off ? "IN HUNT AGAIN" : "IN HUNT"}</button>`;
  d.querySelector("button").addEventListener("click", () => { huntPopClose(); ft8TxCmd({ cmd: "hunt_skip", call, on: !off }); });
  document.body.append(d);
  const r = d.getBoundingClientRect();
  d.style.left = `${Math.max(4, Math.min(e.clientX, innerWidth - r.width - 4))}px`;
  d.style.top = `${Math.max(4, Math.min(e.clientY, innerHeight - r.height - 4))}px`;
  huntPop = d;
}
for (const id of ["ft8Rows", "ft8QsoHist"]) {
  $(id).addEventListener("contextmenu", (e) => {
    const call = huntCallAt(e);
    if (!ft8tx || !call || call === ft8tx.my_call || !/\d/.test(call)) return;   // not the radio's VFO: the usual menu
    e.preventDefault();
    huntPopOpen(e, call);
  });
}
document.addEventListener("pointerdown", (e) => { if (huntPop && !huntPop.contains(e.target)) huntPopClose(); }, true);
document.addEventListener("keydown", (e) => { if (e.key === "Escape") huntPopClose(); });
addEventListener("scroll", huntPopClose, true);

$("huntOrd").addEventListener("change", (e) => {
  const i = e.target.dataset.i;
  if (i !== undefined) { huntOrd[+i][1] = e.target.checked; huntDraw(); }
});
$("huntOrd").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-mv]");
  if (!b) return;
  const [i, d] = b.dataset.mv.split(",").map(Number);
  [huntOrd[i], huntOrd[i + d]] = [huntOrd[i + d], huntOrd[i]];
  huntDraw();
});
$("huntSave").addEventListener("click", async () => {
  const msg = $("huntSetMsg");
  try {
    await ft8TxApi({ hunt_order: huntOrd.filter((x) => x[1]).map((x) => x[0]).join(","), hunt_by: $("huntBy").value,
      hunt_h: Number($("huntH").value) },
      "/api/ft8tx/settings");
    msg.textContent = "Saved";
    huntSetLoad();
  } catch (e) { msg.textContent = `Not saved: ${e.message}`; }
  msg.title = msg.textContent;
  setTimeout(() => { msg.textContent = ""; }, 3000);
});
