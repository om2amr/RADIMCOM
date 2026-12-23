"use strict";
// SATELLITES: the AMSAT status of the satellites (amsatstatus.py, https://status.amsat.org): a dot in PASSES and SETUP,
// the reports and the HEARD / NOT HEARD keys (our own report) in the PASS block of PASSES and in a block of its own in TRACK, the HEARD filter of SETUP.
// Uses the globals of app.js; app.js calls amstBox(), amstApply(), amstHeard().

let amstData = null;         // /api/sat/amsat
let amstAt = 0;              // when it was asked for (ms)
let amstBusy = false;
let amstError = "";
let amstArm = null;          // HEARD / NOT HEARD pressed once: {name, heard, t, until}; the second press sends
let amstSending = false;
let amstSent = null;         // the last report sent {name, t, report, call}
const AMST_POLL_MS = 5 * 60000;
const AMST_AFTER_LOS_S = 30 * 60;      // how long after the pass it can still be reported (time = LOS)
const AMST_TEXT = { heard: "heard", tlm: "telemetry only", not: "not heard", mixed: "conflicting reports", "": "no report" };

const amstUtc = (t) => new Date(t * 1000).toISOString().slice(11, 16);
const amstOf = (norad) => (amstData && amstData.sats[norad]) || null;
/** Heard by somebody in the last 72 hours (the HEARD filter of SETUP). */
const amstHeard = (norad) => { const s = amstOf(norad); return !!(s && s.h); };

function amstAge(t) {
  const m = Math.max(0, Math.round((Date.now() / 1000 - t) / 60));
  return m < 60 ? `${m} min` : `${Math.round(m / 60)} h`;
}

function amstTip(s) {
  if (!amstData) return amstError ? `AMSAT status not available: ${amstError}` : "AMSAT status: loading";
  if (!s) return "Not in the AMSAT status list";
  return `AMSAT, last ${amstData.hours} h: ${AMST_TEXT[s.st]} · heard ${s.h}× · telemetry only ${s.t}× · not heard ${s.n}×`
    + (s.last ? ` · last heard ${amstAge(s.last)} ago` : "");
}

async function amstLoad(force = false) {
  if (amstBusy || (!force && Date.now() - amstAt < AMST_POLL_MS)) return;
  amstBusy = true;
  amstAt = Date.now();
  try {
    const d = await satFetch("/api/sat/amsat");
    amstError = d.error || "";
    if (d.fetched) amstData = d;
  } catch (e) {
    amstError = e.message;
  }
  amstBusy = false;
  amstApply();
  if ($("satChoice") && satBandSel.has("heard")) satChoiceFilter();
  if ($("amstBox")) amstBox();
}

/** Fills the dots: every element with data-amst = NORAD number; with data-amst-age also how long ago it was heard. */
function amstApply() {
  for (const el of document.querySelectorAll("#amsatBody [data-amst]")) {
    const s = amstOf(el.dataset.amst);
    const age = "amstAge" in el.dataset ? (s && s.last ? amstAge(s.last) : "–") : "";
    el.innerHTML = `<i class="amst-dot ${s ? s.st : ""}"></i>${age}`;
    el.title = amstTip(s);
  }
}

/** The satellite of the box: the chosen one in TRACK (also without a pass), the one of the pass in PASSES. */
const amstNorad = () => (amsatPage === "track" ? satTrackNorad : satDetail && satDetail.norad);

/** The AMSAT part of PASSES › PASS and the AMSAT STATUS block of TRACK: the counts, our report, the last reports. */
async function amstBox() {
  const box = $("amstBox"), norad = amstNorad();
  if (!box || !norad) return;
  const blk = $("sattAmstB"), s = amstOf(norad);      // TRACK: the block has the title, lit while the satellite is heard
  if (blk) blk.classList.toggle("lit", !!s && s.st === "heard");
  if (norad === SAT_MOON) { box.innerHTML = blk ? '<span class="muted">The Moon is not in the AMSAT status list.</span>' : ""; return; }
  const old = $("amstMode") && box.dataset.norad === String(norad) ? $("amstMode").value : recall(`amstMode${norad}`);
  box.dataset.norad = norad;
  box.innerHTML = `${blk ? "" : '<h4 class="satp-h">AMSAT status</h4>'}
    <div class="amst-sum">${s ? `<i class="amst-dot ${s.st}"></i><b>${AMST_TEXT[s.st]}</b>
      <span class="muted">${amstData.hours} h: heard ${s.h}× · telemetry ${s.t}× · not heard ${s.n}×</span>` : `<span class="muted">${escHtml(amstTip(s))}</span>`}</div>
    ${s ? `<div class="amst-send">${s.names.length > 1 ? `<select id="amstMode" title="The mode you report">${s.names.map(([n, d]) => `<option value="${escHtml(n)}"${n === old ? " selected" : ""}>${escHtml(d)}</option>`).join("")}</select>`
      : `<span id="amstMode" data-name="${escHtml(s.names[0][0])}">${escHtml(s.names[0][1])}</span>`}
      <button class="key small" data-heard="1">HEARD</button><button class="key small" data-heard="0">NOT HEARD</button><span class="muted small" id="amstNote"></span></div>
    <div class="amst-list" id="amstList"></div>
    <small class="amst-src">Reports: <a href="https://status.amsat.org/" target="_blank" rel="noopener noreferrer">AMSAT</a>, CC BY 4.0, times in UTC</small>` : ""}`;
  amstKey();
  if (!s || !(s.h + s.t + s.n)) { if ($("amstList")) $("amstList").innerHTML = '<p class="muted small">No report in this time.</p>'; return; }
  let rows;
  try { rows = (await satFetch(`/api/sat/amsat/reports?norad=${norad}`)).reports; } catch (e) { rows = e; }
  const list = $("amstList");
  if (!list || box !== $("amstBox") || box.dataset.norad !== String(norad)) return;
  if (!Array.isArray(rows)) { list.innerHTML = `<p class="error small">${escHtml(rows.message)}</p>`; return; }
  const day = new Date().getUTCDate();
  const cls = { Heard: "heard", "Crew Active": "heard", "Telemetry Only": "tlm", "Not Heard": "not" };
  list.innerHTML = `<table><tbody>${rows.map((r) => { const d = new Date(r.t * 1000); return `<tr><td>${d.getUTCDate() === day ? "" : `${d.getUTCDate()}.${d.getUTCMonth() + 1}. `}${amstUtc(r.t)}</td>
    <td title="${escHtml(r.report)}"><i class="amst-dot ${cls[r.report] || ""}"></i>${escHtml(r.report)}</td><td>${escHtml(r.call)}</td><td>${escHtml(r.grid)}</td><td title="${escHtml(r.name)}">${escHtml(r.name)}</td></tr>`; }).join("")}</tbody></table>`;
}

const amstName = () => { const m = $("amstMode"); return m ? m.value || m.dataset.name : ""; };

/** The time our report would have now: now during the pass, LOS up to 30 minutes after it, null otherwise. */
function amstWhen() {
  const p = satDetail && satDetail.norad === amstNorad() && satDetail.samples;
  if (!p) return null;
  const now = Date.now() / 1000, los = p[p.length - 1].t;
  return now < p[0].t || now > los + AMST_AFTER_LOS_S ? null : Math.min(now, los);
}

/** The state of the HEARD and NOT HEARD keys, each second. */
function amstKey() {
  const keys = document.querySelectorAll(".amst-send button[data-heard]");
  if (!keys.length) return;
  const name = amstName(), when = amstWhen(), call = amstData && amstData.callsign;
  if (amstArm && (Date.now() > amstArm.until || amstArm.name !== name)) amstArm = null;
  for (const b of keys) {
    const heard = b.dataset.heard === "1", armed = !!amstArm && amstArm.heard === heard;
    const text = armed ? `SEND ${amstUtc(amstArm.t)} UTC?` : heard ? "HEARD" : "NOT HEARD";
    if (b.textContent !== text) b.textContent = text;
    b.classList.toggle("accent", armed);
    const old = !heard && !!amstData && !amstData.not_heard;      // a server from before NOT HEARD would send Heard
    b.disabled = amstSending || when == null || !call || old;
    b.title = old ? "Restart the RADIMCOM server first: the running one cannot send NOT HEARD" : !call ? "Set your callsign in SETTINGS › STATION first"
      : when == null ? "You can report this satellite during its pass and 30 minutes after it"
      : `You ${heard ? "heard this satellite" : "listened and did not hear this satellite"}: send a public report to AMSAT as ${call}. Press twice; a report cannot be deleted`;
  }
  const note = $("amstNote");
  if (amstSent && amstSent.name === name && Date.now() / 1000 - amstSent.t < 3600) {
    const t = `Sent: ${amstSent.report}, ${amstUtc(amstSent.t)} UTC, ${amstSent.call}`;
    if (!note.textContent) note.textContent = t;
  }
}

$("amsatBody").addEventListener("click", async (e) => {
  const b = e.target.closest(".amst-send button[data-heard]");
  if (!b || b.disabled) return;
  const name = amstName(), when = amstWhen(), heard = b.dataset.heard === "1";
  if (!amstArm || amstArm.name !== name || amstArm.heard !== heard || Date.now() > amstArm.until) {
    amstArm = { name, heard, t: when, until: Date.now() + 5000 };       // the time of the first press: the observation
    amstKey();
    return;
  }
  const t = amstArm.t;
  amstArm = null;
  amstSending = true;
  $("amstNote").className = "muted small";
  $("amstNote").textContent = "Sending…";
  amstKey();
  let error = "";
  try {
    amstSent = await satFetch("/api/sat/amsat/reports", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name, t, heard }) });
  } catch (err) { error = err.message; }
  amstSending = false;
  if ($("amstNote")) $("amstNote").textContent = "";
  if (error) {
    if ($("amstNote")) { $("amstNote").className = "error small"; $("amstNote").textContent = `Not sent: ${error}`; }
    amstKey();
  } else amstLoad(true);         // the counts and the list with our report
});

$("amsatBody").addEventListener("change", (e) => {
  if (e.target.id !== "amstMode") return;
  store(`amstMode${amstNorad()}`, e.target.value);
  $("amstNote").textContent = "";
  amstKey();
});

setInterval(() => {
  if (bodyTab !== "sat" || document.hidden || !["passes", "track", "setup"].includes(amsatPage)) return;
  amstLoad();
  amstKey();
}, 1000);
