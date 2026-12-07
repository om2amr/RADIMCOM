// ---------- SETTINGS › DEBUG › CAT (catlog.py, rigfollow.py): every CAT exchange with the FT-897, decoded ----------
// Loaded after app.js and uses its globals ($, vbase, bodyTab, escHtml). app.js calls catDbgOpened when the sub-page opens.
// Asks /api/rig/cat?since=N every 0.5 s while the sub-page is visible (any VFO answers, the holder of the radio has the
// list); nothing runs while it is closed. Newest line on top, at most CAT_DBG_MAX lines.

const CAT_DBG_MAX = 500;
var catDbg = { seq: 0, rows: [], timer: null, paused: false };

function catDbgVisible() {
  const p = document.querySelector('[data-set-subpanel="dbg:cat"]');
  return bodyTab === "set" && p && !p.hidden && !document.hidden;
}

function catDbgOpened() {
  catDbgLoad();
  if (!catDbg.timer) catDbg.timer = setInterval(() => {
    if (!catDbgVisible()) { clearInterval(catDbg.timer); catDbg.timer = null; return; }
    if (!catDbg.paused) catDbgLoad();
  }, 500);
}

/** 1733300000.123 -> "08:46:30.123" (local time of this computer). */
function catDbgTime(t) {
  const d = new Date(t * 1000), p = (n, w = 2) => String(n).padStart(w, "0");
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}.${p(d.getMilliseconds(), 3)}`;
}

function catDbgSt(text, err) {
  const el = $("catDbgSt");
  el.textContent = text;
  el.title = text;
  el.classList.toggle("err", !!err);
}

async function catDbgLoad() {
  try {
    const r = await fetch(`${vbase}/api/rig/cat?since=${catDbg.seq}`);
    const d = await r.json();
    if (d.seq < catDbg.seq) {                  // the server started again or the list was cleared: read it whole
      catDbg.seq = 0;
      catDbg.rows = [];
      $("catDbgList").innerHTML = "";
      return;
    }
    catDbg.seq = d.seq;
    catDbgAdd(d.entries || []);
    const polls = catDbg.rows.filter((e) => e.poll && e.ok !== false).length;
    catDbgSt(d.error ? d.error : !d.here ? "the FT-897 is OFF (SETTINGS › FT-897), the list is the last one"
      : `VFO ${d.vfo} · ${(d.status || "").toUpperCase()} · ${catDbg.rows.length} lines` +
        ($("catDbgPolls").checked ? "" : ` (${polls} polls hidden)`), !!d.error);
  } catch (e) { catDbgSt(`no answer: ${e.message}`, true); }
}

function catDbgRowHtml(e) {
  const cls = e.ok === true ? " ok" : e.ok === false ? " bad" : "";
  const t = `<span class="cat-dbg-t">${catDbgTime(e.t)}</span>`;
  if (e.kind === "note") return `<div class="cat-dbg-row note${cls}">${t}<span class="cat-dbg-note" title="${escHtml(e.text)}">${escHtml(e.text)}</span></div>`;
  const cmd = e.args ? `${e.cmd}  ${e.args}` : e.cmd;
  return `<div class="cat-dbg-row${cls}${e.poll ? " poll" : ""}">${t}` +
    `<span class="cat-dbg-hex" title="sent: 4 parameter bytes, the command last">${escHtml(e.tx)}</span>` +
    `<span class="cat-dbg-c" title="${escHtml(cmd)}"><b>${escHtml(e.cmd)}</b>${e.args ? ` <i>${escHtml(e.args)}</i>` : ""}</span>` +
    `<span class="cat-dbg-hex" title="reply of the radio">${escHtml(e.rx)}</span>` +
    `<span class="cat-dbg-m" title="${escHtml(e.reply)}">${escHtml(e.reply)}</span>` +
    `<span class="cat-dbg-ms">${e.ms.toFixed(1)}</span></div>`;
}

function catDbgAdd(entries) {
  if (!entries.length) return;
  catDbg.rows.push(...entries);
  const list = $("catDbgList");
  list.insertAdjacentHTML("afterbegin", entries.slice().reverse().map(catDbgRowHtml).join(""));
  if (catDbg.rows.length > CAT_DBG_MAX) {
    catDbg.rows.splice(0, catDbg.rows.length - CAT_DBG_MAX);
    while (list.children.length > CAT_DBG_MAX) list.lastElementChild.remove();
  }
}

$("catDbgRun").addEventListener("click", () => {
  catDbg.paused = !catDbg.paused;
  $("catDbgRun").textContent = catDbg.paused ? "GO ON" : "PAUSE";
  $("catDbgRun").classList.toggle("on", catDbg.paused);
  if (!catDbg.paused) catDbgLoad();
});

$("catDbgClr").addEventListener("click", async () => {
  try {
    await fetch(`${vbase}/api/rig/cat`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
  } catch (e) { catDbgSt(`not cleared: ${e.message}`, true); }
  catDbg.rows = [];
  $("catDbgList").innerHTML = "";
});

$("catDbgPolls").addEventListener("change", () => {
  $("catDbgList").classList.toggle("polls", $("catDbgPolls").checked);
});

$("catDbgCopy").addEventListener("click", async () => {
  const lines = catDbg.rows.filter((e) => $("catDbgPolls").checked || !e.poll || e.ok === false).map((e) =>
    e.kind === "note" ? `${catDbgTime(e.t)}\t\t${e.text}` :
      `${catDbgTime(e.t)}\t${e.tx}\t${e.cmd}${e.args ? ` ${e.args}` : ""}\t${e.rx}\t${e.reply}\t${e.ms.toFixed(1)} ms`);
  try {
    await navigator.clipboard.writeText(lines.join("\n"));
    catDbgSt(`copied ${lines.length} lines`);
  } catch (e) { catDbgSt(`not copied: ${e.message}`, true); }
});
