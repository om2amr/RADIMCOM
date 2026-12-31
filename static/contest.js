// ---------- HAMLOG › CONTEST (contest.py): a contest log in the HAMLOG tab ----------
// Loaded after app.js, hamlog.js, mictx.js, dvk.js and cwtx.js; uses their globals ($, escHtml, store, recall, st, vbase,
// bodyTab, hlApi, hlBandOf, callCtyHtml, ptt, pttUp, micApi, dvkSet, dvkStart, cwTx, cwTxCmd).
// The CONTEST key of the LIST / MAP / STATS row swaps the HAMLOG blocks for the contest's: the contest (run) and its
// export, the QSO line (serial number given by the server: one counter or one per band, as the template says), the
// score, the rate, the F-keys (CW: CW TX, SSB / FM: a DVK message) and the QSO list, where × marks an X-QSO (not
// scored, kept with its number; × again brings it back).
// Nothing runs while the view is closed: the frequency follows the VFO every second and the score is asked every
// CT_POLL_MS only while the HAMLOG tab shows the contest.

var ctInfo = null, ctLog = null, ctChk = null, ctEdit = null, ctTick = null, ctPoll = null, ctChkT = null;
var ctFreqTyped = false, ctModeTyped = false, ctSetup = false;
const CT_POLL_MS = 15000;
const CT_MODES = ["SSB", "CW", "FM", "RTTY", "AM"];
const CT_RST = { SSB: "59", FM: "59", AM: "59", CW: "599", RTTY: "599" };

// ---------- the blocks (built here: the shared index.html only loads this file) ----------
(function ctBuild() {
  const box = document.createElement("div");
  box.className = "ct-box";
  box.id = "ctBox";
  box.hidden = true;
  box.innerHTML = `
  <div class="ct-top">
    <div class="sdg-b lit ct-b-run"><b>CONTEST</b>
      <div class="ct-row"><select id="ctRun" title="The contest: its QSOs, serial numbers and score (NEW… starts another)"></select>
        <button id="ctSetupKey" class="key small" title="SETUP: the new contest, this contest's details for the Cabrillo / EDI header, the F-keys">SETUP</button></div>
      <span id="ctTpl" class="ct-line"></span>
      <span id="ctMe" class="ct-line"></span>
      <div class="ct-row ct-exp" id="ctExp"></div>
      <span class="ct-line ct-cty"><span id="ctCty"></span><button id="ctCtyGet" class="key small" title="Download the newest cty.dat (AD1C, country-files.com) into data\\cty.dat: countries, continents and zones of the callsigns">CTY ⟳</button></span>
    </div>
    <div class="sdg-b lit ct-b-entry"><b>QSO <span id="ctEditTag" class="ct-edit"></span></b>
      <div class="ct-form">
        <label class="hl-f ct-freq">FREQ kHz<input id="ctFreq" inputmode="decimal" autocomplete="off" title="Frequency in kHz: follows the VFO until you type it (then the band comes from it)"></label>
        <label class="hl-f ct-band">BAND<input id="ctBand" autocomplete="off" title="The band (from the frequency)"></label>
        <label class="hl-f ct-mode">MODE<select id="ctMode" title="Mode: follows the VFO until you choose it"></select></label>
        <label class="hl-f ct-call">CALL<input id="ctCall" autocomplete="off" spellcheck="false" maxlength="15" placeholder="OM0ABC" title="The callsign. SPACE: to the exchange, Enter: LOG (or to the empty exchange), Esc: clear and stop TX, F1–F8: the F-keys"></label>
        <label class="hl-f ct-rst">RST S<input id="ctRstS" autocomplete="off" maxlength="3" title="Report sent"></label>
        <label class="hl-f ct-nrs">SENT<input id="ctNrS" autocomplete="off" readonly tabindex="-1" title="What we send after the report: the serial number (given when the QSO is logged) or the fixed exchange"></label>
        <label class="hl-f ct-rst">RST R<input id="ctRstR" autocomplete="off" maxlength="3" title="Report received"></label>
        <label class="hl-f ct-nrr">NR R<input id="ctNrR" autocomplete="off" inputmode="numeric" maxlength="5" title="Serial number received"></label>
        <label class="hl-f ct-exr"><span id="ctExLab">EXCH R</span><input id="ctExR" autocomplete="off" spellcheck="false" maxlength="8" title="Exchange received (zone, district, HQ): filled from the country or the station's earlier QSO in this contest"></label>
        <label class="hl-f ct-loc">LOC<input id="ctLoc" autocomplete="off" spellcheck="false" maxlength="6" title="Locator received (6 characters): the distance = the points"></label>
      </div>
      <div class="ct-st" id="ctSt"></div>
      <div class="chips ct-acts">
        <button id="ctLogKey" class="key accent" title="Log the QSO (Enter)">LOG</button>
        <button id="ctClear" class="key small" title="Empty the line (Esc); while editing: leave the QSO as it was">CLEAR</button>
        <button id="ctFollow" class="key small on" title="FOLLOW: frequency and mode from the VFO every second, until you type them (then they stay; FOLLOW again)">FOLLOW</button>
        <span id="ctMsg" class="hl-msg"></span>
      </div>
    </div>
    <div class="sdg-b lit ct-b-score"><b>SCORE</b>
      <div class="ct-big"><span><i id="ctQ">0</i>QSO</span><span><i id="ctP">0</i>POINTS</span><span><i id="ctM">0</i>MULT</span><span class="sc"><i id="ctS">0</i>SCORE</span></div>
      <div class="ct-bands" id="ctBands"></div>
    </div>
    <div class="sdg-b lit ct-b-rate"><b>RATE</b>
      <div class="ct-kv"><span>LAST 10 MIN</span><i id="ctR10">0</i><span>LAST HOUR</span><i id="ctR60">0</i><span>LAST QSO</span><i id="ctLast">–</i><span id="ctXLab">X / DUPES</span><i id="ctXD">0 / 0</i><span id="ctOdxLab">ODX</span><i id="ctOdx">–</i></div>
    </div>
  </div>
  <div class="sdg-b lit ct-b-fk"><b>F-KEYS <span class="ct-fkhint" id="ctFkHint"></span></b>
    <div class="ct-fks" id="ctFks"></div>
  </div>
  <div class="sdg-b lit ct-b-setup" id="ctSetupB" hidden><b>SETUP</b>
    <div class="ct-setup">
      <div class="ct-sbox"><span class="sdg-sec">NEW CONTEST</span>
        <label class="hl-f">TEMPLATE<select id="ctNewTpl" title="Exchange, serial numbers, dupes and scoring of the contest (more templates in data\\contests.json)"></select></label>
        <label class="hl-f">NAME<input id="ctNewName" autocomplete="off" maxlength="60" placeholder="(template and year)" title="Name of the contest (the export file names, EDI TName)"></label>
        <div class="chips"><button id="ctNewGo" class="key small accent" title="Start the new contest (the serial numbers from 001)">CREATE</button></div>
        <small class="ct-note" id="ctTplNote"></small>
      </div>
      <div class="ct-sbox ct-sthis"><span class="sdg-sec">THIS CONTEST · CABRILLO / EDI HEADER</span>
        <div class="ct-sgrid" id="ctRunF"></div>
        <div class="chips"><button id="ctRunSave" class="key small accent" title="Save the details of this contest">SAVE</button>
          <button id="ctRunDel" class="key small ct-red" title="Delete this contest and its list (its QSOs stay in HAMLOG)">DELETE CONTEST</button></div>
      </div>
      <div class="ct-sbox ct-sfk"><span class="sdg-sec">F-KEYS · CW TEXT ({MYCALL} {CALL} {EXCH} {NR} {RST} {LOC}) · DVK MESSAGE (SSB / FM)</span>
        <div class="ct-fkedit" id="ctFkEdit"></div>
        <div class="chips"><button id="ctFkSave" class="key small accent" title="Save the F-keys (for every contest)">SAVE F-KEYS</button></div>
      </div>
    </div>
  </div>
  <div class="sdg-b lit ct-b-list" id="ctListB"><b>QSOs <span id="ctFound" class="hl-found"></span></b>
    <div class="ct-body"><table class="ct-table"><thead><tr><th class="r">NR</th><th>UTC</th><th>BAND</th><th>MODE</th><th>CALL</th>
      <th>S</th><th>SENT</th><th>R</th><th>RCVD</th><th>LOC</th><th class="r">km</th><th class="r">PTS</th><th>COUNTRY</th><th>NEW MULT</th><th></th></tr></thead>
      <tbody id="ctRows"></tbody></table><p class="note" id="ctEmpty" hidden></p></div>
  </div>`;
  $("hlPane").append(box);
  const k = document.createElement("button");
  k.className = "key small";
  k.id = "ctKey";
  k.textContent = "CONTEST";
  k.title = "CONTEST: the contest log (serial numbers, dupes, multipliers, score, F-keys, Cabrillo / EDI export)";
  document.querySelector(".hl-views").append(k);
  const back = document.createElement("button");
  back.className = "key small";
  back.textContent = "◂ LOG";
  back.title = "Back to the HAMLOG blocks (the contest stays as it is)";
  back.addEventListener("click", () => ctSetOn(false));
  box.querySelector(".ct-b-run > b").append(back);
  for (const m of CT_MODES) $("ctMode").add(new Option(m, m));
  // SPEC + WF: the spectrum and the waterfall over the tab (one key for the HAMLOG blocks, one for the contest)
  const split = (where) => {
    const k2 = document.createElement("button");
    k2.className = "key small hl-split-key";
    k2.dataset.hlsplit = "1";
    k2.textContent = "SPEC + WF";
    k2.title = "SPECTRUM + WATERFALL in the top third of the tab (heights 2 : 3, without the memory tags and their settings); the log gets the rest";
    where.append(k2);
  };
  split(document.querySelector(".hl-views"));
  split(box.querySelector(".ct-b-list > b"));
})();

// ---------- the spectrum and the waterfall over HAMLOG (SPEC + WF key) ----------
// The tab then covers only the lower two thirds of the scope; in the top third the frequency scale, the spectrum and
// the waterfall (heights 2 : 3), without the memory tags (app.js drawMemTags asks hlScopeSplit) and without the
// settings of the spectrum and waterfall (CSS). Stored separately for the HAMLOG blocks and the contest. The spectrum
// and the waterfall are drawn the same as without it (no extra CPU).
var hlScopeSplit = false;          // shown now: read by app.js drawMemTags
const hlSplitKey = () => ($("hlPane").classList.contains("ct-on") ? "hlSplitCt" : "hlSplitLog");
function hlSplitApply() {
  const on = !!recall(hlSplitKey());
  const scope = $("hlPane").parentElement;
  const was = scope.className;
  scope.classList.toggle("hl-split", on);
  for (const b of document.querySelectorAll("[data-hlsplit]")) b.classList.toggle("on", on);
  hlScopeSplit = on && !$("hlPane").hidden;
  if (scope.className !== was) window.dispatchEvent(new Event("resize"));     // the waterfall gets its new number of rows
}
document.addEventListener("click", (e) => {
  if (!e.target.closest("[data-hlsplit]")) return;
  store(hlSplitKey(), recall(hlSplitKey()) ? "" : "1");
  hlSplitApply();
});
// the HAMLOG tab shown / hidden: the scope as it was (the CSS applies only while the tab is shown)
new MutationObserver(() => {
  hlScopeSplit = !!recall(hlSplitKey()) && !$("hlPane").hidden;
  window.dispatchEvent(new Event("resize"));
}).observe($("hlPane"), { attributes: true, attributeFilter: ["hidden"] });

const ctShown = () => !$("ctBox").hidden && !$("hlPane").hidden;
const ctRunId = () => +$("ctRun").value || 0;
const ctPad = (n) => (n == null || n === "" ? "" : String(n).padStart(3, "0"));
const ctUtc = (ts) => new Date(ts * 1000).toISOString().slice(11, 16);

function ctMsg(text, bad = false) {
  const el = $("ctMsg");
  el.textContent = text;
  el.title = text;
  el.classList.toggle("bad", bad);
}

// ---------- on / off ----------
function ctSetOn(on) {
  store("ctOn", on ? "1" : "0");
  $("hlPane").classList.toggle("ct-on", on);
  $("ctBox").hidden = !on;
  $("ctKey").classList.toggle("on", on);
  hlSplitApply();
  ctWake();
}
$("ctKey").addEventListener("click", () => ctSetOn($("ctBox").hidden));

/** The view shown or hidden (the key, the HAMLOG tab): the timers run only while it is shown. */
function ctWake() {
  if (ctShown()) {
    if (!ctTick) ctTick = setInterval(ctFollowTick, 1000);
    if (!ctPoll) ctPoll = setInterval(() => ctLoadLog(), CT_POLL_MS);
    ctLoad();
  } else {
    clearInterval(ctTick); clearInterval(ctPoll);
    ctTick = ctPoll = null;
  }
}
new MutationObserver(ctWake).observe($("hlPane"), { attributes: true, attributeFilter: ["hidden"] });

// ---------- data ----------
async function ctLoad() {
  try { ctInfo = await hlApi("/api/contest"); } catch (e) { ctMsg(e.message, true); return; }
  const sel = $("ctRun");
  sel.innerHTML = ctInfo.runs.map((r) => `<option value="${r.id}">${escHtml(r.name || r.tpl_name)} · ${r.n} QSO</option>`).join("") +
    `<option value="0">NEW CONTEST…</option>`;
  sel.value = String(ctInfo.runs.some((r) => r.id === ctInfo.active) ? ctInfo.active : ctInfo.runs.length ? ctInfo.runs[0].id : 0);
  $("ctNewTpl").innerHTML = ctInfo.templates.map((t) => `<option value="${escHtml(t.id)}">${escHtml(t.name)}</option>`).join("");
  ctTplNote();
  const c = ctInfo.cty;
  $("ctCty").textContent = c.ok ? `cty.dat ${c.date}${c.own ? "" : " (from " + c.src.split("\\").slice(-2, -1)[0] + ")"}` : "no cty.dat: CTY ⟳";
  $("ctCty").title = c.ok ? `Countries, continents, zones: ${c.src} (AD1C, country-files.com)` : "Without cty.dat the countries, continents and zones are unknown";
  $("ctCty").classList.toggle("err", !c.ok);
  ctFkRender();
  if (!ctRunId()) { ctLog = null; ctRender(); ctShowSetup(true); return; }
  await ctLoadLog();
  if (!ctSetup) setTimeout(() => $("ctCall").focus());
}

async function ctLoadLog() {
  if (!ctRunId()) return;
  try { ctLog = await hlApi(`/api/contest/log?run=${ctRunId()}`); } catch (e) { ctMsg(e.message, true); return; }
  const o = $("ctRun").selectedOptions[0];
  if (o && +o.value === ctLog.run.id) o.textContent = `${ctLog.run.name || ctLog.tpl.name} · ${ctLog.total.qsos} QSO`;
  ctRender();
  ctCheck();
}

function ctTpl() { return ctLog ? ctLog.tpl : null; }

// ---------- rendering ----------
function ctRender() {
  const L = ctLog, t = ctTpl();
  $("ctTpl").textContent = t ? ctRules(t) : "no contest yet: SETUP › NEW CONTEST";
  $("ctTpl").title = t ? `${t.name}: ${ctRules(t)}` : "";
  const r = L ? L.run : null;
  const me = r ? `${r.mycall || "?"} · ${r.myloc || "no locator"} · sends ${ctSentTxt("001")}` : "";
  $("ctMe").textContent = me;
  $("ctMe").title = me;
  // the exchange fields of the template
  const rc = t ? t.rcvd : "nr";
  $("ctBox").dataset.rcvd = rc;
  $("ctExLab").textContent = t && t.exch_label ? t.exch_label.split(" / ")[0] === "DISTRICT" ? "DISTRICT" : t.exch_label : "EXCH R";
  // modes of the template first
  const modes = t ? [...t.modes, ...CT_MODES.filter((m) => !t.modes.includes(m))] : CT_MODES;
  const cur = $("ctMode").value;
  $("ctMode").innerHTML = modes.map((m) => `<option>${m}</option>`).join("");
  $("ctMode").value = modes.includes(cur) && (!t || t.modes.includes(cur) || ctModeTyped) ? cur : modes[0];
  if (!$("ctRstS").value) ctRst();
  // export: Cabrillo, or EDI per band
  const bands = L ? Object.keys(L.bands) : [];
  $("ctExp").innerHTML = !L ? "" : t.fmt === "edi"
    ? (bands.length ? bands.map((b) => `<a class="key small" href="/api/contest/export?run=${r.id}&band=${encodeURIComponent(b)}" title="EDI (REG1TEST) of ${b} for the contest manager">EDI ${escHtml(b)}</a>`).join("") : `<span class="muted">EDI export after the first QSO</span>`) +
      `<a class="key small" href="/api/contest/export?run=${r.id}" title="The whole contest as Cabrillo 3.0">CBR</a>`
    : `<a class="key small" href="/api/contest/export?run=${r.id}" title="Cabrillo 3.0 log for the contest manager (X-QSOs as X-QSO, not scored)">EXPORT CABRILLO</a>`;
  // score
  const T = L ? L.total : { qsos: 0, points: 0, mults: 0, score: 0, rate10: 0, rate60: 0, x: 0, dupes: 0 };
  $("ctQ").textContent = T.qsos;
  $("ctP").textContent = T.points;
  $("ctM").textContent = t && t.score === "km" ? "–" : T.mults;
  $("ctS").textContent = T.score;
  const kinds = T.mult_kinds ? Object.entries(T.mult_kinds).map(([k, n]) => `${k === "CTY" ? "countries" : k.toLowerCase()} ${n}`).join(", ") : "";
  $("ctM").parentElement.title = kinds ? `Multipliers: ${kinds}` : "Multipliers";
  const bl = L ? Object.entries(L.bands) : [];
  $("ctBands").innerHTML = bl.length ? `<table><tr><th>BAND</th><th>QSO</th><th>PTS</th><th>MULT</th></tr>` +
    bl.map(([b, v]) => `<tr><td>${escHtml(b)}</td><td>${v.qsos}</td><td>${v.points}</td><td>${t.score === "km" ? "–" : v.mults}</td></tr>`).join("") + `</table>`
    : `<span class="muted">no QSOs yet</span>`;
  $("ctR10").textContent = `${T.rate10}/h`;
  $("ctR60").textContent = `${T.rate60}/h`;
  $("ctLast").textContent = T.last ? `${Math.round((Date.now() / 1000 - T.last) / 60)} min ago` : "–";
  $("ctXD").textContent = `${T.x} / ${T.dupes}`;
  const vhf = t && t.score === "km";
  $("ctOdxLab").textContent = vhf ? "ODX" : "NO COUNTRY";
  $("ctOdx").textContent = vhf ? (T.odx ? `${T.odx.call} ${Math.ceil(T.odx.km)} km` : "–") : String(T.nocty || 0);
  $("ctOdx").title = vhf ? (T.odx ? `${T.odx.call} ${T.odx.loc}` : "") : "QSOs whose country is not known (cty.dat): scored 0";
  // the list, newest first
  const rows = L ? L.rows.slice().reverse() : [];
  $("ctFound").textContent = L ? `${rows.length}` : "";
  $("ctRows").innerHTML = rows.map((q) => {
    const cls = [q.x ? "x" : "", q.dupe ? "dupe" : "", ctEdit && ctEdit.id === q.id ? "sel" : ""].join(" ");
    const rcvd = [q.nr_r, q.exch_r].filter(Boolean).join(" ");
    return `<tr class="${cls}" data-id="${q.id}"><td class="r nr">${ctPad(q.nr_s)}</td><td class="tm">${ctUtc(q.ts)}</td>` +
      `<td class="bd">${escHtml(q.band)}</td><td class="md">${escHtml(q.mode)}</td><td class="cl">${escHtml(q.call)}</td>` +
      `<td>${escHtml(q.rst_s || "")}</td><td>${escHtml(q.exch_s || "")}</td><td>${escHtml(q.rst_r || "")}</td>` +
      `<td title="${escHtml(rcvd)}">${escHtml(rcvd)}</td><td>${escHtml(q.loc || "")}</td><td class="r">${q.km != null ? Math.ceil(q.km) : ""}</td>` +
      `<td class="r pt">${q.x ? "X" : q.dupe ? "DUPE" : q.pts}</td><td class="cty" title="${escHtml(q.cty || "")}">${escHtml(q.cty || "")}</td>` +
      `<td class="mu" title="${escHtml(q.mult.join(", "))}">${escHtml(q.mult.join(", "))}</td>` +
      `<td class="del"><button class="hl-x" data-x="${q.x ? 0 : 1}" title="${q.x ? "Valid again (back into the score and HAMLOG)" : "X-QSO: not scored, kept with its number (Cabrillo X-QSO), out of HAMLOG; × again brings it back"}">${q.x ? "↺" : "×"}</button></td></tr>`;
  }).join("");
  $("ctEmpty").hidden = rows.length > 0;
  $("ctEmpty").textContent = L ? "No QSOs in this contest yet." : "Start a contest: SETUP › NEW CONTEST.";
  ctRunFields();
}

function ctSentTxt(nr) {
  const r = ctLog && ctLog.run;
  if (!r) return "";
  return r.sent_kind === "exch" ? r.exch_s || "?" : r.sent_kind === "nr_loc" ? `${nr} ${r.myloc || ""}` : nr;
}

function ctRst() {
  const m = $("ctMode").value;
  $("ctRstS").value = CT_RST[m] || "59";
  $("ctRstR").value = CT_RST[m] || "59";
}

// ---------- the QSO line ----------
function ctSetFreq(khz) {
  $("ctFreq").value = khz ? (+khz).toFixed(khz >= 1e6 ? 0 : 1).replace(/\.0$/, "") : "";
  $("ctBand").value = khz ? hlBandOf(khz / 1000) : "";
}

/** FOLLOW: the frequency and mode of the VFO (what its display shows), until typed. */
function ctFollowTick() {
  if (!ctShown() || document.hidden) return;
  if (!$("ctFollow").classList.contains("on") || ctEdit || !st || !st.tune_hz) return;
  const khz = st.tune_hz / 1000;
  const band0 = $("ctBand").value;
  if (!ctFreqTyped && document.activeElement !== $("ctFreq") && Math.abs(+$("ctFreq").value - khz) >= 0.05) ctSetFreq(khz);
  const map = { USB: "SSB", LSB: "SSB", CW: "CW", CWR: "CW", FM: "FM", NFM: "FM", AM: "AM" };
  const m = map[String(st.mode || "").toUpperCase()];
  if (m && !ctModeTyped && $("ctMode").value !== m && document.activeElement !== $("ctMode")) { $("ctMode").value = m; ctRst(); ctCheck(); }
  if ($("ctBand").value !== band0) ctCheck();
}

function ctFields() {
  return { call: $("ctCall").value.trim().toUpperCase(), freq: $("ctFreq").value.trim(), band: $("ctBand").value.trim(),
    mode: $("ctMode").value, rst_s: $("ctRstS").value.trim(), rst_r: $("ctRstR").value.trim(), nr_r: $("ctNrR").value.trim(),
    exch_r: $("ctExR").value.trim().toUpperCase(), loc: $("ctLoc").value.trim().toUpperCase() };
}

/** The empty received field the template needs (Enter goes there before logging), or null. */
function ctMissing() {
  const rc = ctChk && ctChk.rcvd ? ctChk.rcvd : ctTpl() ? ctTpl().rcvd : "nr";
  if ((rc === "nr" || rc === "nr_loc") && !$("ctNrR").value.trim()) return $("ctNrR");
  if (rc === "exch" && !$("ctExR").value.trim()) return $("ctExR");
  if (rc === "nr_loc" && !$("ctLoc").value.trim()) return $("ctLoc");
  return null;
}

function ctCheckSoon() { clearTimeout(ctChkT); ctChkT = setTimeout(ctCheck, 150); }
async function ctCheck() {
  if (!ctRunId()) return;
  const f = ctFields();
  let d;
  try { d = await hlApi(`/api/contest/check?run=${ctRunId()}&call=${encodeURIComponent(f.call)}&band=${encodeURIComponent(f.band)}&mode=${f.mode}`); }
  catch (e) { return; }
  if (d.call !== $("ctCall").value.trim().toUpperCase()) return;       // typed on meanwhile
  ctChk = d;
  if (!ctEdit) $("ctNrS").value = ctSentTxt(ctPad(d.next_nr) || "");
  const rc = d.rcvd || "nr";
  $("ctBox").dataset.rcvdNow = rc;
  if (!ctEdit && d.exch && !$("ctExR").value && (rc === "exch")) { $("ctExR").value = d.exch; $("ctExR").classList.add("auto"); }
  if (!ctEdit && d.loc && !$("ctLoc").value) { $("ctLoc").value = d.loc; $("ctLoc").classList.add("auto"); }
  ctStRender();
}

function ctStRender() {
  ctFkRender();                     // the F-key tooltips show the texts with this call
  const d = ctChk, box = $("ctSt");
  if (!d || !d.call) { box.innerHTML = `<span class="muted">${ctEdit ? "editing a logged QSO" : "type a callsign"}</span>`; box.className = "ct-st"; return; }
  const parts = [];
  if (d.dupe && !ctEdit) parts.push(`<b class="ct-dupe">DUPE</b>`);
  for (const n of d.new || []) parts.push(`<b class="ct-new">${escHtml(n)}</b>`);
  if (d.cty) parts.push(`<span title="cty.dat">${escHtml(d.cty.name)} · ${d.cty.cont} · CQ ${d.cty.cqz} · ITU ${d.cty.ituz}</span>`);
  else parts.push(`<span class="muted">country unknown</span>`);
  if (ctTpl() && ctTpl().score === "wpx" && d.wpx) parts.push(`<span>WPX ${escHtml(d.wpx)}</span>`);
  if (d.prev.length) parts.push(`<span class="muted" title="${escHtml(d.prev.map((p) => `${p.band} ${p.mode} ${ctUtc(p.ts)} ${[p.nr, p.exch].filter(Boolean).join(" ")}`).join("\n"))}">before: ${d.prev.map((p) => p.band).join(", ")}</span>`);
  box.innerHTML = parts.join("");
  box.className = "ct-st" + (d.dupe && !ctEdit ? " dupe" : "");
}

function ctClear() {
  ctEdit = null;
  ctChk = null;
  for (const id of ["ctCall", "ctNrR", "ctExR", "ctLoc"]) { $(id).value = ""; $(id).classList.remove("auto"); }
  ctRst();
  $("ctEditTag").textContent = "";
  $("ctLogKey").textContent = "LOG";
  for (const tr of $("ctRows").querySelectorAll("tr.sel")) tr.classList.remove("sel");
  ctCheck();
  ctStRender();
}

async function ctSave() {
  const f = ctFields();
  if (!ctRunId()) { ctMsg("start a contest first (SETUP)", true); return; }
  if (!f.call) { $("ctCall").focus(); return; }
  const miss = ctMissing();
  if (miss && document.activeElement !== miss) { miss.focus(); return; }
  if (!ctEdit && ctChk && ctChk.call === f.call && ctChk.dupe && !$("ctLogKey").classList.contains("confirm")) {
    $("ctLogKey").classList.add("confirm");
    ctMsg(`${f.call} is a DUPE: Enter / LOG again logs it anyway (0 points)`, true);
    setTimeout(() => $("ctLogKey").classList.remove("confirm"), 4000);
    return;
  }
  $("ctLogKey").classList.remove("confirm");
  const body = { run: ctRunId(), qso: f };
  if (ctEdit) { body.id = ctEdit.id; body.qso.ts = ctEdit.ts; body.qso.nr_s = $("ctNrS").dataset.nr || ""; }
  try {
    const d = await hlApi("/api/contest/qso", body);
    ctMsg(`${d.qso.call} ${ctEdit ? "changed" : "logged"} · NR ${ctPad(d.qso.nr_s) || "–"}`);
  } catch (e) { ctMsg(e.message, true); return; }
  ctClear();
  await ctLoadLog();
  $("ctCall").focus();
}

function ctOpenEdit(q) {
  ctEdit = q;
  $("ctCall").value = q.call;
  ctSetFreq(+q.freq || 0);
  if (!q.freq) $("ctBand").value = q.band;
  $("ctMode").value = q.mode;
  $("ctRstS").value = q.rst_s || "";
  $("ctRstR").value = q.rst_r || "";
  $("ctNrR").value = q.nr_r || "";
  $("ctExR").value = q.exch_r || "";
  $("ctLoc").value = q.loc || "";
  $("ctNrS").value = q.exch_s || "";
  $("ctNrS").dataset.nr = q.nr_s || "";
  $("ctEditTag").textContent = `· EDIT NR ${ctPad(q.nr_s) || "–"} ${ctUtc(q.ts)}`;
  $("ctLogKey").textContent = "SAVE";
  ctRender();
  ctCheck();
  $("ctCall").focus();
}

$("ctRows").addEventListener("click", async (e) => {
  const tr = e.target.closest("tr[data-id]");
  if (!tr || !ctLog) return;
  const q = ctLog.rows.find((r) => r.id === +tr.dataset.id);
  const xb = e.target.closest("[data-x]");
  if (xb) {
    try { await hlApi("/api/contest/qso", { run: ctRunId(), id: q.id, x: xb.dataset.x === "1" }); }
    catch (err) { ctMsg(err.message, true); return; }
    ctMsg(`${q.call} NR ${ctPad(q.nr_s) || "–"}: ${xb.dataset.x === "1" ? "X-QSO" : "valid again"}`);
    if (ctEdit && ctEdit.id === q.id) ctClear();
    ctLoadLog();
    return;
  }
  ctOpenEdit(q);
});

$("ctCall").addEventListener("input", () => {
  for (const id of ["ctExR", "ctLoc"]) if ($(id).classList.contains("auto")) { $(id).value = ""; $(id).classList.remove("auto"); }
  ctCheckSoon();
});
for (const id of ["ctExR", "ctLoc"]) $(id).addEventListener("input", () => $(id).classList.remove("auto"));
$("ctFreq").addEventListener("input", () => {
  ctFreqTyped = true;
  $("ctFollow").classList.remove("on");
  const k = parseFloat($("ctFreq").value.replace(",", "."));
  $("ctBand").value = k ? hlBandOf(k / 1000) : "";
  ctCheckSoon();
});
$("ctBand").addEventListener("input", ctCheckSoon);
$("ctMode").addEventListener("change", () => { ctModeTyped = true; $("ctFollow").classList.remove("on"); ctRst(); ctCheck(); });
$("ctFollow").addEventListener("click", () => {
  const on = !$("ctFollow").classList.contains("on");
  $("ctFollow").classList.toggle("on", on);
  if (on) { ctFreqTyped = false; ctModeTyped = false; ctFollowTick(); }
});
$("ctLogKey").addEventListener("click", ctSave);
$("ctClear").addEventListener("click", () => { ctClear(); $("ctCall").focus(); });
$("ctRun").addEventListener("change", async () => {
  if (!ctRunId()) { ctShowSetup(true); $("ctNewTpl").focus(); return; }
  await hlApi("/api/contest", { cmd: "active", id: ctRunId() }).catch(() => {});
  ctClear();
  ctLoadLog();
});
$("ctCtyGet").addEventListener("click", async () => {
  $("ctCty").textContent = "downloading cty.dat…";
  try { await hlApi("/api/contest", { cmd: "cty" }); ctMsg("cty.dat downloaded"); }
  catch (e) { ctMsg(`cty.dat: ${e.message}`, true); }
  ctLoad();
});

// the keys of the QSO line: Enter, Esc, SPACE in CALL, F1–F8
$("ctBox").addEventListener("keydown", (e) => {
  if (!e.target.matches(".ct-b-entry input, .ct-b-entry select")) return;
  e.stopPropagation();
  if (e.key === "Enter") { e.preventDefault(); ctSave(); }
  else if (e.key === "Escape") { e.preventDefault(); ctStopTx(); if (!ctEdit && !$("ctCall").value) return; ctClear(); $("ctCall").focus(); }
  else if (e.key === " " && e.target.id === "ctCall") {
    e.preventDefault();
    const rc = $("ctBox").dataset.rcvdNow || $("ctBox").dataset.rcvd;
    (rc === "exch" ? $("ctExR") : $("ctNrR")).focus();
  }
});
document.addEventListener("keydown", (e) => {
  const m = /^F([1-8])$/.exec(e.key);
  if (!m || !ctShown() || ctSetup || e.altKey || e.ctrlKey) return;
  e.preventDefault();
  ctFkey(+m[1] - 1);
}, true);

// ---------- F-keys ----------
function ctMacro(s) {
  const r = (ctLog && ctLog.run) || {};
  const nr = $("ctNrS").value.split(" ")[0] || "";
  const exch = (ctEdit ? ctEdit.exch_s : $("ctNrS").value) || "";
  return String(s || "").replace(/\{MYCALL\}/g, r.mycall || "").replace(/\{CALL\}/g, $("ctCall").value.trim().toUpperCase())
    .replace(/\{EXCH\}/g, exch).replace(/\{NR\}/g, nr).replace(/\{RST\}/g, $("ctRstS").value.trim()).replace(/\{LOC\}/g, r.myloc || "")
    .replace(/\s+/g, " ").trim();
}

function ctFkRender() {
  const fk = (ctInfo && ctInfo.fkeys) || [];
  const cw = $("ctMode").value === "CW";
  $("ctFkHint").textContent = cw ? "· CW: CW TX (DECODERS › CW › CW TX, ARM)" : "· SSB / FM: DVK messages (SETTINGS › TRANSCEIVER › DVK)";
  $("ctFks").innerHTML = fk.map((f, i) => {
    const what = cw ? ctMacro(f.cw) || "(no text)" : f.dvk ? `DVK message ${f.dvk}` : "(no DVK message: SETUP)";
    return `<button class="key small ct-fk" data-fk="${i}" title="F${i + 1}: ${escHtml(what)}"><i>F${i + 1}</i>${escHtml(f.label || "")}</button>`;
  }).join("") + `<button class="key small ct-red" id="ctStop" title="Stop the transmission (Esc)">STOP TX</button>`;
}
$("ctFks").addEventListener("click", (e) => {
  const b = e.target.closest("[data-fk]");
  if (b) ctFkey(+b.dataset.fk);
  else if (e.target.closest("#ctStop")) ctStopTx();
});
$("ctMode").addEventListener("change", ctFkRender);

async function ctFkey(i) {
  const f = ctInfo && ctInfo.fkeys[i];
  if (!f) return;
  if ($("ctMode").value === "CW") {
    const text = ctMacro(f.cw);
    if (!text) { ctMsg(`F${i + 1}: no CW text (SETUP › F-KEYS)`, true); return; }
    if (typeof cwTx === "undefined" || !cwTx) { ctMsg("CW TX: the FT-897 does not follow this VFO", true); return; }
    if (!cwTx.armed) { ctMsg("CW TX is not armed: DECODERS › CW › CW TX › ARM", true); return; }
    await cwTxCmd({ cmd: "send", text });
    ctMsg(`F${i + 1} CW: ${text}`);
    return;
  }
  if (!f.dvk) { ctMsg(`F${i + 1}: no DVK message chosen (SETUP › F-KEYS)`, true); return; }
  if (typeof dvkStart !== "function") return;
  if (ptt) { ctMsg("PTT is keyed: STOP TX first", true); return; }
  await dvkSet({ cmd: "set", sel: f.dvk });
  if (!dvk || dvk.sel !== f.dvk) { ctMsg(`F${i + 1}: the DVK message is gone (SETUP › F-KEYS)`, true); return; }
  dvkStart();
  ctMsg(`F${i + 1} DVK: ${f.label}`);
}

function ctStopTx() {
  if (typeof ptt !== "undefined" && ptt && ptt.dvk) pttUp();
  if (typeof cwTx !== "undefined" && cwTx && cwTx.busy) cwTxCmd({ cmd: "stop" });
}

// ---------- SETUP ----------
function ctShowSetup(on) {
  ctSetup = on;
  $("ctSetupB").hidden = !on;
  $("ctListB").hidden = on;
  $("ctSetupKey").classList.toggle("on", on);
  if (on) { ctRunFields(); ctFkEdit(); }
}
$("ctSetupKey").addEventListener("click", () => ctShowSetup(!ctSetup));

/** The rules of a template in one line (exchange, serial numbers, dupes, export). */
function ctRules(t) {
  const ex = { nr: "RST + NR", exch: `RST + ${t.exch_label || "exchange"}`, nr_loc: "RST + NR + locator",
    okom: "OK / OM: RST + district, others: RST + NR" };
  return `${ex[t.sent] || t.sent} · NR ${t.serial === "band" ? "per band" : t.serial ? "one counter" : "none"} · ` +
    `dupe: ${t.dupe === "band_mode" ? "band + mode" : "band"} · ${t.fmt === "edi" ? "EDI per band" : "Cabrillo " + (t.cabrillo || "")}`;
}
function ctTplNote() {
  const t = ctInfo && ctInfo.templates.find((x) => x.id === $("ctNewTpl").value);
  if (!t) return;
  const n = ctRules(t);
  $("ctTplNote").textContent = n;
  $("ctTplNote").title = n;
}
$("ctNewTpl").addEventListener("change", ctTplNote);
$("ctNewGo").addEventListener("click", async () => {
  const body = { cmd: "run", tpl: $("ctNewTpl").value };
  if ($("ctNewName").value.trim()) body.name = $("ctNewName").value.trim();
  try { await hlApi("/api/contest", body); } catch (e) { ctMsg(e.message, true); return; }
  $("ctNewName").value = "";
  ctShowSetup(false);
  ctClear();
  await ctLoad();
  ctMsg("new contest: the serial numbers start at 001");
});

const CT_RUN_F = [["name", "NAME", "Name of the contest (export files, EDI TName)"], ["mycall", "MY CALL", "Callsign used in the contest"],
  ["myloc", "MY LOCATOR", "6-character locator (VHF distances, Cabrillo GRID-LOCATOR, EDI PWWLo)"],
  ["exch_s", "SENT EXCH", "The fixed exchange we send: CQ / ITU zone, district (OK-OM DX)"],
  ["cat_operator", "OPERATOR", "SINGLE-OP, MULTI-OP, CHECKLOG"], ["cat_band", "BAND", "ALL, 160M … 10M, 2M …"],
  ["cat_mode", "MODE", "SSB, CW, MIXED"], ["cat_power", "POWER", "HIGH, LOW, QRP"], ["cat_assisted", "ASSISTED", "ASSISTED, NON-ASSISTED"],
  ["cat_station", "STATION", "FIXED, MOBILE, PORTABLE …"], ["cat_transmitter", "TRANSMITTER", "ONE, TWO, UNLIMITED"],
  ["power_w", "POWER W", "Transmitter power in watts (EDI SPowe)"], ["operators", "OPERATORS", "Callsigns of the operators"],
  ["name_op", "OP NAME", "Your name (Cabrillo NAME, EDI RName)"], ["email", "E-MAIL", "E-mail for the contest manager"], ["club", "CLUB", "Club"],
  ["address", "ADDRESS", "Postal address (commas = lines)"], ["edi_sect", "EDI SECTION", "SINGLE, MULTI (EDI PSect)"],
  ["edi_band", "EDI BANDS", "Band names in the EDI file (PBand): 144 or empty = 144 MHz / 432 MHz; 145 = 145 MHz / 435 MHz (OK / OM contest robots)"],
  ["edi_tx", "EDI TX", "Transmitter (STXEq)"], ["edi_rx", "EDI RX", "Receiver (SRXEq)"], ["edi_ant", "EDI ANTENNA", "Antenna (SAnte)"],
  ["edi_anth", "EDI ANT H", "Antenna height (SAntH, e.g. 10;450 = above ground;above sea)"], ["soapbox", "SOAPBOX", "Remarks"]];
function ctRunFields() {
  if (!ctSetup) return;
  const r = ctLog ? ctLog.run : null;
  const box = $("ctRunF");
  if (!r) { box.innerHTML = `<span class="muted">no contest yet</span>`; return; }
  if (box.dataset.run === String(r.id) && box.contains(document.activeElement)) return;
  box.dataset.run = r.id;
  box.innerHTML = CT_RUN_F.map(([k, lab, tip]) => `<label class="hl-f ct-f-${k}">${lab}<input data-k="${k}" value="${escHtml(r[k] || "")}" autocomplete="off" spellcheck="false" title="${escHtml(tip)}"></label>`).join("");
}
$("ctRunSave").addEventListener("click", async () => {
  const body = { cmd: "run", id: ctRunId() };
  for (const i of $("ctRunF").querySelectorAll("input[data-k]")) body[i.dataset.k] = i.value;
  try { await hlApi("/api/contest", body); ctMsg("contest saved"); } catch (e) { ctMsg(e.message, true); return; }
  delete $("ctRunF").dataset.run;
  ctLoad();
});
$("ctRunDel").addEventListener("click", async () => {
  const r = ctLog && ctLog.run;
  if (!r || !confirm(`Delete the contest "${r.name}" and its list of ${ctLog.rows.length} QSOs?\nThe QSOs stay in HAMLOG.`)) return;
  try { await hlApi("/api/contest", { cmd: "delete_run", id: r.id }); } catch (e) { ctMsg(e.message, true); return; }
  ctLog = null;
  ctLoad();
});

async function ctFkEdit() {
  let msgs = [];
  try { const d = await micApi(vbase, "/api/dvk"); msgs = d.items || []; } catch (e) { /* no DVK on this VFO */ }
  const fk = (ctInfo && ctInfo.fkeys) || [];
  $("ctFkEdit").innerHTML = fk.map((f, i) => `<div class="ct-fkrow" data-i="${i}"><b>F${i + 1}</b>` +
    `<input data-f="label" value="${escHtml(f.label)}" maxlength="12" title="The key's label">` +
    `<input data-f="cw" value="${escHtml(f.cw)}" maxlength="120" spellcheck="false" title="CW text; {MYCALL} {CALL} {EXCH} {NR} {RST} {LOC} are filled in">` +
    `<select data-f="dvk" title="DVK message sent in SSB / FM (recorded in SETTINGS › TRANSCEIVER › DVK)"><option value="">— no DVK —</option>` +
    msgs.map((m) => `<option value="${escHtml(m.id)}"${m.id === f.dvk ? " selected" : ""}>${escHtml(m.name)} (${m.seconds} s)</option>`).join("") +
    (f.dvk && !msgs.some((m) => m.id === f.dvk) ? `<option value="${escHtml(f.dvk)}" selected>${escHtml(f.dvk)} (not on this VFO)</option>` : "") +
    `</select></div>`).join("");
}
$("ctFkSave").addEventListener("click", async () => {
  const fkeys = [...$("ctFkEdit").querySelectorAll(".ct-fkrow")].map((r) =>
    Object.fromEntries([...r.querySelectorAll("[data-f]")].map((i) => [i.dataset.f, i.value])));
  try { await hlApi("/api/contest", { cmd: "fkeys", fkeys }); ctMsg("F-keys saved"); } catch (e) { ctMsg(e.message, true); return; }
  ctInfo.fkeys = fkeys;
  ctFkRender();
});

// the view left open last time
if (recall("ctOn") === "1" && !MAP_ONLY) ctSetOn(true);
else hlSplitApply();
