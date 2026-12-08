// ---------- HAMLOG › STATS: the detailed statistics of the log (the third view of the LOG block; hamlogstats.py) ----------
// Loaded after hamlog.js; uses its globals (hlApi, hlFilterArgs, hlTs, hlCtyKey, HL_BAND_ORDER, hlSetView, hlLoad) and
// callcty.js. /api/hamlog/detail is asked only while the STATS view is shown: when it opens, when the search or a
// filter changes, and when the number of QSOs changes (hamlog.js hlViewRefresh). The countries and continents are
// counted here from the "slots" (one row per call, band and mode), like the STATISTICS block of the tab.

var hlStBusy = false, hlStAgain = false;
const HLS_CONTS = ["EU", "AS", "AF", "NA", "SA", "OC", "AN"];
const HLS_CONT_NAME = { EU: "Europe", AS: "Asia", AF: "Africa", NA: "North America", SA: "South America", OC: "Oceania", AN: "Antarctica" };
// the continent of a flag code (callcty.js); the DXCC exceptions by name / call below
const HLS_CC_CONT = (() => {
  const m = new Map(), t = {
    EU: "ad al at ax ba be bg by ch cz de dk ee es fi fo fr gb gb-eng gb-nir gb-sct gb-wls gg gi gr hr hu ie im is it je li lt lu lv mc md me mk mt nl no pl pt ro rs ru se si sj sk sm ua un va xk",
    AS: "ae af am az bd bh bn bt cn cy ge hk il in iq ir jo jp kg kh kp kr kw kz la lb lk mm mn mo mv my np om pk ps qa sa sg sy th tj tm tr tw uz vn ye",
    AF: "ao bf bi bj bv bw cd cf cg ci cm cv dj dz eg er et ga gh gm gn gq gw io ke km lr ls ly ma mg ml mr mu mw mz na ne ng re rw sc sd sh sl sn so ss st sz td tg tn tz ug yt za zm zw",
    NA: "ag ai bb bl bm bs bz ca cr cu dm do gd gl gp gt hn ht jm kn ky lc mf mq ms mx ni pa pm pr sv sx tc us vc vg vi",
    SA: "ar aw bo bq br cl co cw ec fk gf gy pe py sr tt uy ve",
    OC: "as au ck fj fm gu id ki mh mp nc nr nu nz pf pg ph pn pw sb tk tl to tv vu wf ws",
  };
  for (const [k, v] of Object.entries(t)) for (const cc of v.split(" ")) m.set(cc, k);
  return m;
})();
const HLS_NAME_CONT = { Hawaii: "OC", "Canary Islands": "AF", "Ceuta and Melilla": "AF", Madeira: "AF", "Galápagos": "SA" };
function hlsContOf(call, cont) {
  if (HLS_CONT_NAME[cont]) return cont;                     // the record's own CONT (an imported log)
  const v = callCountry(call);
  if (!v) return "";
  if (HLS_NAME_CONT[v.name]) return HLS_NAME_CONT[v.name];
  const d = (String(call).match(/\d/) || [""])[0];
  if (v.cc === "ru" && /[890]/.test(d)) return "AS";        // Asiatic Russia
  if (v.cc === "tr" && d === "1") return "EU";              // TA1: European Türkiye
  if (v.cc === "my" && /[68]/.test(d)) return "OC";         // 9M6 / 9M8: East Malaysia
  return HLS_CC_CONT.get(v.cc) || "";
}
const hlsN = (n) => (n == null ? "–" : (+n).toLocaleString("en"));
const hlsDate = (d) => (d && d.length >= 8 ? `${d.slice(0, 4)}-${d.slice(4, 6)}-${d.slice(6, 8)}` : "");
const hlsBandSort = (a, b) => {
  const i = HL_BAND_ORDER.indexOf(a), j = HL_BAND_ORDER.indexOf(b);
  return (i < 0 ? 99 : i) - (j < 0 ? 99 : j) || String(a).localeCompare(String(b));
};
/** A block of the view: title, an optional note on the right, the body. */
const hlsBlock = (cls, title, body, note = "", tip = "") =>
  `<div class="sdg-b lit hls-b ${cls}"${tip ? ` title="${escHtml(tip)}"` : ""}><b><span>${title}</span>${note ? `<em>${note}</em>` : ""}</b>${body}</div>`;
/** A horizontal bar row: label, bar (0..1), value; the whole text in the tooltip. */
const hlsBar = (label, frac, val, tip, cls = "") =>
  `<div class="hls-bar${cls ? " " + cls : ""}" title="${escHtml(tip)}"><span>${label}</span><i><i style="width:${Math.max(0, Math.min(1, frac)) * 100}%"></i></i><em>${val}</em></div>`;

/** The view is shown (hamlog.js hlSetView / hlViewRefresh): ask the server and draw. */
async function hlStatsDraw() {
  if (hlStBusy) { hlStAgain = true; return; }
  hlStBusy = true;
  const box = $("hlStBox");
  if (!box.childElementCount) box.innerHTML = `<div class="hls-msg">Counting…</div>`;
  try {
    const d = await hlApi(`/api/hamlog/detail?${hlFilterArgs()}`);
    const top = box.scrollTop;
    box.innerHTML = hlsHtml(d);
    box.scrollTop = top;
  } catch (e) { box.innerHTML = `<div class="hls-msg err">Statistics: ${escHtml(e.message)}</div>`; }
  finally {
    hlStBusy = false;
    if (hlStAgain) { hlStAgain = false; hlStatsDraw(); }
  }
}

function hlsHtml(d) {
  const f = [$("hlFBand").value, $("hlFMode").value, $("hlFSrc").value && ($("hlFSrc").value === "manual" ? "typed in" : $("hlFSrc").value),
    $("hlFQsl").value && $("hlFQsl").selectedOptions[0].textContent.toLowerCase(), $("hlQ").value.trim() && `“${$("hlQ").value.trim()}”`].filter(Boolean);
  const head = `<div class="hls-head"><span>${f.length ? `Only <b>${escHtml(f.join(" · "))}</b> (the search and the filters of the list apply)` : "The whole log (the search and the filters of the list narrow it)"}</span>` +
    (d.n ? `<span>${hlTs(d.first).slice(0, 10)} … ${hlTs(d.last).slice(0, 10)}</span>` : "") + `</div>`;
  if (!d.n) return head + `<div class="hls-msg">No QSO matches the search and the filters.</div>`;

  // ---- the slots → countries, continents, zones, bands, modes ----
  const cty = new Map(), bands = new Map(), modes = new Map(), conts = new Map(), cqz = new Set();
  const bandOf = (b) => { if (!bands.has(b)) bands.set(b, { n: 0, calls: new Set(), w: new Set(), c: new Set(), modes: new Map() }); return bands.get(b); };
  for (const [call, band, mode, n, cf, t0, ct, cq] of d.slots) {
    const k = hlCtyKey(call), cont = hlsContOf(call, ct), b = bandOf(band || "?");
    b.n += n; b.calls.add(call); b.modes.set(mode || "?", (b.modes.get(mode || "?") || 0) + n);
    if (!modes.has(mode || "?")) modes.set(mode || "?", { n: 0, w: new Set(), c: new Set() });
    const m = modes.get(mode || "?");
    m.n += n;
    if (k) {
      if (!cty.has(k)) cty.set(k, { call, n: 0, conf: 0, bands: new Set(), first: t0, firstCall: call, firstBand: band, firstMode: mode });
      const e = cty.get(k);
      e.n += n; e.conf += cf ? 1 : 0; e.bands.add(band);
      if (t0 < e.first) Object.assign(e, { first: t0, firstCall: call, firstBand: band, firstMode: mode });
      b.w.add(k); m.w.add(k);
      if (cf) { b.c.add(k); m.c.add(k); }
    }
    if (cont) {
      if (!conts.has(cont)) conts.set(cont, { n: 0, cty: new Set(), conf: false });
      const c = conts.get(cont);
      c.n += n; if (k) c.cty.add(k); if (cf) c.conf = true;
    }
    const z = parseInt(cq, 10);
    if (z >= 1 && z <= 40) cqz.add(z);
  }
  const ctyConf = [...cty.values()].filter((e) => e.conf).length;
  const grids = new Map(), gridAll = new Map();        // band → {w, c}; grid → confirmed
  for (const [b, g, cf] of d.grids) {
    if (!grids.has(b)) grids.set(b, { w: 0, c: 0 });
    const e = grids.get(b);
    e.w++; if (cf) e.c++;
    gridAll.set(g, gridAll.get(g) || !!cf);
  }
  const gridConf = [...gridAll.values()].filter(Boolean).length;
  const odx = new Map(d.odx.map((r) => [r[0] || "?", r]));
  const best = d.odx.reduce((a, r) => (!a || r[2] > a[2] ? r : a), null);
  const contsW = HLS_CONTS.filter((c) => conts.has(c)), contsC = contsW.filter((c) => conts.get(c).conf);

  // ---- SUMMARY ----
  const kpi = (v, lbl, tip, cls = "", sub = "") => `<div class="${cls}" title="${escHtml(tip)}"><b>${v}</b>${sub ? `<small>${sub}</small>` : ""}<span>${lbl}</span></div>`;
  const a = d.active, bh = new Date(a.best_hour[0] * 1000).toISOString();
  const sum = `<div class="hls-kpis">` +
    kpi(hlsN(d.n), "QSOs", `${d.n} QSOs`) +
    kpi(hlsN(d.calls), "CALLS", `${d.calls} different callsigns; ${(d.n / d.calls).toFixed(2)} QSOs per call`) +
    kpi(`${cty.size}<i>/${ctyConf}</i>`, "COUNTRIES W/C", `Countries (DXCC entities by the callsign prefix): ${cty.size} worked, ${ctyConf} confirmed (DXCC award: 100 confirmed)`, ctyConf >= 100 ? "ok" : "") +
    kpi(`${contsW.length}<i>/${contsC.length}</i>`, "CONTINENTS W/C", `Continents worked: ${contsW.join(" ") || "none"}; confirmed: ${contsC.join(" ") || "none"} (WAC award: the 6 continents EU AS AF NA SA OC confirmed)`, contsC.filter((c) => c !== "AN").length >= 6 ? "ok" : "") +
    kpi(`${cqz.size}<i>/40</i>`, "CQ ZONES", `CQ zones worked: ${[...cqz].sort((x, y) => x - y).join(" ") || "none"} — only the QSOs whose record carries the zone (imported logs); WAZ award: all 40`) +
    kpi(`${gridAll.size}<i>/${gridConf}</i>`, "GRIDS W/C", `Grid squares (4 characters) worked ${gridAll.size}, confirmed ${gridConf}; on the bands together, VUCC counts them per band (BANDS below)`) +
    kpi(`${Math.round(d.confirmed / d.n * 100)}<i>%</i>`, "CONFIRMED", `${d.confirmed} of ${d.n} QSOs confirmed (LoTW, eQSL, QRZ.com logbook, paper QSL)`, "cf") +
    kpi(hlsN(a.days), "ACTIVE DAYS", `Days with at least one QSO: ${a.days}; ${(d.n / a.days).toFixed(1)} QSOs per active day`) +
    kpi(hlsN(a.best_day[1]), "BEST DAY", `The most QSOs in one day (UTC): ${a.best_day[1]} on ${hlsDate(a.best_day[0])}`, "", hlsDate(a.best_day[0])) +
    kpi(hlsN(a.best_hour[1]), "BEST HOUR", `The most QSOs in one clock hour: ${a.best_hour[1]} on ${bh.slice(0, 10)} ${bh.slice(11, 13)}–${String((+bh.slice(11, 13) + 1) % 24).padStart(2, "0")} UTC`, "", `${bh.slice(0, 10)} ${bh.slice(11, 13)}h`) +
    kpi(hlsN(a.streak), "STREAK DAYS", `The longest run of days in a row with a QSO: ${a.streak}`) +
    kpi(best ? hlsN(best[2]) : "–", "ODX km", best ? `The longest QSO: ${best[1]} ${best[3]} on ${best[0]} ${best[4]}, ${hlsDate(best[5])}` : "No QSO with a grid", "", best ? escHtml(best[1]) : "") +
    `</div>`;

  // ---- BANDS ----
  const bandKeys = [...bands.keys()].sort(hlsBandSort);
  const maxB = Math.max(1, ...[...bands.values()].map((b) => b.n));
  const rep = (b, k) => { const r = (d.reports[b] || {})[k]; return r ? `${r[0] > 0 ? "+" : ""}${r[0].toFixed(1)}` : ""; };
  const repTip = (b, k) => { const r = (d.reports[b] || {})[k]; return r ? `average of ${r[1]} reports (FT8, FT4, JT65, Q65 …)` : "no dB reports on this band"; };
  const bRows = bandKeys.map((b) => {
    const e = bands.get(b), g = grids.get(b) || { w: 0, c: 0 }, o = odx.get(b);
    const md = [...e.modes].sort((x, y) => y[1] - x[1]);
    return `<tr data-band="${escHtml(b)}" title="${escHtml(b)}: click = only this band (the filter of the list)">` +
      `<td class="bd">${escHtml(b)}</td><td class="qn"><div class="hls-ib"><i style="width:${(e.n / maxB * 100).toFixed(1)}%"></i></div><em>${hlsN(e.n)}</em></td>` +
      `<td class="r">${hlsN(e.calls.size)}</td><td class="r w">${e.w.size}</td><td class="r c">${e.c.size}</td><td class="r w">${g.w}</td><td class="r c">${g.c}</td>` +
      `<td class="r" title="${o ? escHtml(`${o[1]} ${o[3]} ${o[4]} ${hlsDate(o[5])}`) : ""}">${o ? hlsN(o[2]) : ""}</td>` +
      `<td class="odxc" title="${o ? escHtml(`${o[1]} ${o[3]}`) : ""}">${o ? escHtml(o[1]) : ""}</td>` +
      `<td class="r db" title="${escHtml(repTip(b, "r"))}">${rep(b, "r")}</td><td class="r db" title="${escHtml(repTip(b, "s"))}">${rep(b, "s")}</td>` +
      `<td class="md" title="${escHtml(md.map(([m, n]) => `${m} ${n}`).join(", "))}">${escHtml(md.map(([m]) => m).join(" · "))}</td></tr>`;
  }).join("");
  const bandTab = `<table class="hls-tab hls-bands"><thead><tr><th>BAND</th><th>QSOs</th><th class="r" title="Different callsigns">CALLS</th>` +
    `<th class="r" title="Countries worked on the band">DXCC W</th><th class="r" title="Countries confirmed on the band">DXCC C</th>` +
    `<th class="r" title="Grid squares (4 characters) worked on the band">GRID W</th><th class="r" title="Grid squares confirmed on the band (VUCC)">GRID C</th>` +
    `<th class="r" title="The longest QSO on the band">ODX km</th><th>ODX CALL</th>` +
    `<th class="r" title="RCVD: the average report the stations gave us in dB (how they heard us)">RCVD dB</th>` +
    `<th class="r" title="SENT: the average report we gave them in dB (how we heard them)">SENT dB</th><th>MODES</th></tr></thead><tbody>${bRows}</tbody></table>`;

  // ---- MODES ----
  const modeKeys = [...modes.keys()].sort((x, y) => modes.get(y).n - modes.get(x).n);
  const maxM = Math.max(1, ...[...modes.values()].map((m) => m.n));
  const modeHtml = modeKeys.slice(0, 12).map((m) => {
    const e = modes.get(m);
    return hlsBar(escHtml(m), e.n / maxM, `${hlsN(e.n)}<small>${e.w.size}/${e.c.size}</small>`, `${m}: ${e.n} QSOs, ${e.w.size} countries worked, ${e.c.size} confirmed`);
  }).join("") + (modeKeys.length > 12 ? `<div class="hls-more">+ ${modeKeys.length - 12} more</div>` : "");

  // ---- CONTINENTS ----
  const maxC = Math.max(1, ...[...conts.values()].map((c) => c.n));
  const contHtml = HLS_CONTS.map((c) => {
    const e = conts.get(c) || { n: 0, cty: new Set(), conf: false };
    return hlsBar(`<b class="${e.conf ? "c" : e.n ? "w" : ""}">${c}</b>`, e.n / maxC, `${hlsN(e.n)}<small>${e.cty.size}</small>`,
      `${HLS_CONT_NAME[c]}: ${e.n} QSOs, ${e.cty.size} countries; ${e.conf ? "confirmed" : e.n ? "worked, not confirmed" : "not worked"}`, e.n ? "" : "off");
  }).join("");

  // ---- ACTIVITY: band × hour (UTC) ----
  const hb = new Map(), hTot = new Array(24).fill(0);
  for (const [b, h, n] of d.hours) {
    const k = b || "?";
    if (!hb.has(k)) hb.set(k, new Array(24).fill(0));
    hb.get(k)[h] += n; hTot[h] += n;
  }
  const hbKeys = [...hb.keys()].sort(hlsBandSort);
  const maxH = Math.max(1, ...hbKeys.flatMap((k) => hb.get(k))), maxT = Math.max(1, ...hTot);
  const cell = (n, mx, tip) => `<td title="${escHtml(tip)}"${n ? ` style="--a:${(0.12 + 0.88 * Math.sqrt(n / mx)).toFixed(3)}"` : ""}>${n || ""}</td>`;
  const hours = [...Array(24).keys()];
  const heat = `<table class="hls-heat"><thead><tr><th></th>${hours.map((h) => `<th>${String(h).padStart(2, "0")}</th>`).join("")}</tr></thead><tbody>` +
    hbKeys.map((k) => `<tr><th>${escHtml(k)}</th>${hb.get(k).map((n, h) => cell(n, maxH, `${k} · ${String(h).padStart(2, "0")}–${String((h + 1) % 24).padStart(2, "0")} UTC: ${n} QSOs`)).join("")}</tr>`).join("") +
    `<tr class="tot"><th>ALL</th>${hTot.map((n, h) => cell(n, maxT, `All bands · ${String(h).padStart(2, "0")}–${String((h + 1) % 24).padStart(2, "0")} UTC: ${n} QSOs`)).join("")}</tr></tbody></table>`;

  // ---- WEEKDAY ----
  const wdN = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"], maxW = Math.max(1, ...d.wdays);
  const wdHtml = d.wdays.map((n, i) => hlsBar(wdN[i], n / maxW, hlsN(n), `${wdN[i]}: ${n} QSOs (${(n / d.n * 100).toFixed(1)} %)`)).join("");

  // ---- BEAM: QSOs by heading (16 sectors) ----
  const maxA = Math.max(1, ...d.az), azN = d.az.reduce((x, y) => x + y, 0);
  const R = 62, cx = 80, cy = 80, rad = (deg) => (deg - 90) * Math.PI / 180;
  const pt = (deg, r) => `${(cx + r * Math.cos(rad(deg))).toFixed(1)},${(cy + r * Math.sin(rad(deg))).toFixed(1)}`;
  const dirs = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"];
  const rose = `<svg class="hls-rose" viewBox="0 0 160 160">` +
    [1, 2 / 3, 1 / 3].map((f) => `<circle cx="${cx}" cy="${cy}" r="${(R * f).toFixed(1)}"/>`).join("") +
    `<path class="ax" d="M${cx} ${cy - R}V${cy + R}M${cx - R} ${cy}H${cx + R}"/>` +
    d.az.map((n, i) => {
      if (!n) return "";
      const r = R * Math.sqrt(n / maxA), a0 = i * 22.5 - 10.5, a1 = i * 22.5 + 10.5;
      return `<path class="w" d="M${cx},${cy}L${pt(a0, r)}A${r.toFixed(1)},${r.toFixed(1)} 0 0 1 ${pt(a1, r)}Z"><title>${dirs[i]} ${(i * 22.5).toFixed(0)}° ±11°: ${n} QSOs (${(n / azN * 100).toFixed(1)} %)</title></path>`;
    }).join("") +
    `<text x="${cx}" y="10">N</text><text x="${cx}" y="157">S</text><text x="154" y="${cy + 3}">E</text><text x="6" y="${cy + 3}">W</text></svg>`;

  // ---- PER MONTH / YEAR + countries added up ----
  const ms = d.months.filter((m) => /^\d{6}$/.test(m[0]));
  const span = ms.length ? (+ms[ms.length - 1][0].slice(0, 4) - +ms[0][0].slice(0, 4)) * 12 + (+ms[ms.length - 1][0].slice(4) - +ms[0][0].slice(4)) + 1 : 0;
  const byYear = span > 36;
  const per = new Map();
  if (byYear) { for (let y = +ms[0][0].slice(0, 4); y <= +ms[ms.length - 1][0].slice(0, 4); y++) per.set(String(y), 0); }
  else if (ms.length) {
    let y = +ms[0][0].slice(0, 4), mo = +ms[0][0].slice(4);
    for (let i = 0; i < span; i++) { per.set(`${y}${String(mo).padStart(2, "0")}`, 0); if (++mo > 12) { mo = 1; y++; } }
  }
  for (const [m, n] of ms) { const k = byYear ? m.slice(0, 4) : m; per.set(k, (per.get(k) || 0) + n); }
  const firsts = [...cty.values()].map((e) => hlTs(e.first).slice(0, byYear ? 4 : 7).replace("-", "")).sort();
  const perK = [...per.keys()], maxP = Math.max(1, ...per.values());
  let ci = 0;
  const cum = perK.map((k) => { while (ci < firsts.length && firsts[ci] <= k) ci++; return ci; });
  const maxCum = Math.max(1, cum[cum.length - 1] || 0);
  const W = 600, H = 150, bw = W / Math.max(1, perK.length);
  const lbl = (k) => (byYear ? `'${k.slice(2)}` : `${k.slice(4)}/${k.slice(2, 4)}`);
  const every = Math.max(1, Math.ceil(perK.length / 24));
  const tl = `<svg class="hls-tl" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">` +
    perK.map((k, i) => {
      const n = per.get(k), h = n / maxP * (H - 6);
      return `<rect x="${(i * bw + bw * 0.12).toFixed(1)}" y="${(H - h).toFixed(1)}" width="${(bw * 0.76).toFixed(1)}" height="${h.toFixed(1)}"><title>${byYear ? k : `${k.slice(0, 4)}-${k.slice(4)}`}: ${n} QSOs, ${cum[i]} countries in all</title></rect>`;
    }).join("") +
    `<polyline points="${cum.map((c, i) => `${(i * bw + bw / 2).toFixed(1)},${(H - c / maxCum * (H - 6)).toFixed(1)}`).join(" ")}"/>` +
    `</svg><div class="hls-tlx">` +
    perK.map((k, i) => (i % every ? "" : `<span style="left:${((i + 0.5) / perK.length * 100).toFixed(2)}%">${lbl(k)}</span>`)).join("") + `</div>`;
  const tlNote = `<span class="lg"><i class="q"></i>QSOs / ${byYear ? "year" : "month"} (max ${hlsN(maxP)})</span><span class="lg"><i class="k"></i>countries added up (${cum[cum.length - 1] || 0})</span>`;

  // ---- DISTANCE ----
  const ed = d.dist.edges, k1 = (v) => (v >= 1000 ? `${v / 1000}k` : String(v));
  const dl = ed.map((e, i) => (i ? `${k1(ed[i - 1])}–${k1(e)}` : `<${k1(e)}`)).concat(`${k1(ed[ed.length - 1])}+`);
  const maxD = Math.max(1, ...d.dist.n), nD = d.dist.n.reduce((x, y) => x + y, 0);
  const distHtml = d.dist.n.map((n, i) => hlsBar(dl[i], n / maxD, hlsN(n), `${dl[i]} km: ${n} QSOs (${nD ? (n / nD * 100).toFixed(1) : 0} %)`)).join("");

  // ---- the lists: countries, new countries, not confirmed, calls ----
  const ROWS = 12;
  const pad = (rows) => rows.concat(new Array(Math.max(0, ROWS - rows.length)).fill(`<tr class="pad"><td colspan="5">&nbsp;</td></tr>`)).join("");
  const ctyArr = [...cty.entries()];
  const topC = ctyArr.slice().sort((x, y) => y[1].n - x[1].n).slice(0, ROWS);
  const maxTC = Math.max(1, ...topC.map((x) => x[1].n));
  const topCty = `<table class="hls-tab hls-list"><tbody>${pad(topC.map(([k, e]) =>
    `<tr title="${escHtml(k)}: ${e.n} QSOs on ${[...e.bands].sort(hlsBandSort).join(" ")}${e.conf ? " · confirmed" : " · not confirmed"}"><td class="ct">${callCtyHtml(e.call)}</td>` +
    `<td class="qn"><div class="hls-ib"><i style="width:${(e.n / maxTC * 100).toFixed(1)}%"></i></div><em>${e.n}</em></td><td class="r">${e.bands.size}<small>b</small></td><td class="ok">${e.conf ? "✓" : ""}</td></tr>`))}</tbody></table>`;
  const newC = ctyArr.slice().sort((x, y) => y[1].first - x[1].first).slice(0, ROWS);
  const newCty = `<table class="hls-tab hls-list"><tbody>${pad(newC.map(([k, e]) =>
    `<tr title="${escHtml(k)}: the first QSO ${hlTs(e.first).slice(0, 10)} with ${escHtml(e.firstCall)} on ${escHtml(e.firstBand || "")} ${escHtml(e.firstMode || "")}">` +
    `<td class="dt">${hlTs(e.first).slice(0, 10)}</td><td class="ct">${callCtyHtml(e.firstCall)}</td><td class="cl">${escHtml(e.firstCall)}</td><td class="bd">${escHtml(e.firstBand || "")}</td></tr>`))}</tbody></table>`;
  const unc = ctyArr.filter(([, e]) => !e.conf).sort((x, y) => y[1].n - x[1].n);
  const uncCty = `<table class="hls-tab hls-list"><tbody>${pad(unc.slice(0, ROWS).map(([k, e]) =>
    `<tr title="${escHtml(k)}: ${e.n} QSOs, none confirmed yet (bands ${[...e.bands].sort(hlsBandSort).join(" ")})"><td class="ct">${callCtyHtml(e.call)}</td>` +
    `<td class="r">${e.n}<small>QSO</small></td><td class="r">${e.bands.size}<small>b</small></td></tr>`))}</tbody></table>` +
    (unc.length > ROWS ? `<div class="hls-more" title="${escHtml(unc.slice(ROWS).map(([k]) => k).join(", "))}">+ ${unc.length - ROWS} more</div>` : "");
  const maxTk = Math.max(1, ...d.topcalls.map((x) => x[1]));
  const topCalls = `<table class="hls-tab hls-list"><tbody>${pad(d.topcalls.map(([c, n, nb, t]) =>
    `<tr data-call="${escHtml(c)}" title="${escHtml(c)}: ${n} QSOs on ${nb} band${nb > 1 ? "s" : ""}, the last ${hlTs(t).slice(0, 10)}; click = its QSOs in the list">` +
    `<td class="cl">${escHtml(c)}</td><td class="ct fl">${callCtyHtml(c, false)}</td><td class="qn"><div class="hls-ib"><i style="width:${(n / maxTk * 100).toFixed(1)}%"></i></div><em>${n}</em></td>` +
    `<td class="r">${nb}<small>b</small></td></tr>`))}</tbody></table>`;

  // ---- QSL ----
  const qs = d.qsl, se = d.sent, maxQ = Math.max(1, d.n);
  const qslHtml = [["LoTW", qs.lotw, se.lotw], ["eQSL", qs.eqsl, se.eqsl], ["QRZ.com", qs.qrz, null], ["paper", qs.paper, se.paper]]
    .map(([nm, r, s]) => hlsBar(nm, r / maxQ, `${hlsN(r)}${s != null ? `<small>↑${hlsN(s)}</small>` : ""}`,
      `${nm}: ${r} QSOs confirmed${s != null ? `, ${s} sent / uploaded` : ""}`)).join("") +
    hlsBar("ANY", d.confirmed / maxQ, `${hlsN(d.confirmed)}`, `Confirmed by any: ${d.confirmed} of ${d.n} QSOs`, "all");
  const srcK = Object.entries(d.sources), maxS = Math.max(1, ...srcK.map((x) => x[1]));
  const srcHtml = srcK.slice(0, 6).map(([s, n]) => hlsBar(escHtml(s === "manual" ? "typed in" : s), n / maxS, hlsN(n), `${s === "manual" ? "typed in" : s}: ${n} QSOs`)).join("");

  return head + `<div class="hls-grid">` +
    hlsBlock("hls-sum", "SUMMARY", sum) +
    hlsBlock("hls-bandb", "BANDS", bandTab, "click a band = only that band") +
    hlsBlock("hls-modes", "MODES", modeHtml, "QSOs · W/C") +
    hlsBlock("hls-conts", "CONTINENTS", contHtml, `QSOs · countries`, "The continent from the record (CONT) when it has one, else from the callsign prefix; the letters: green = confirmed, amber = only worked") +
    hlsBlock("hls-qsl", "QSL", qslHtml + `<div class="hls-sub">SOURCES</div>` + srcHtml, "confirmed · ↑sent") +
    hlsBlock("hls-heatb", "ACTIVITY · BAND × HOUR UTC", heat, "QSOs") +
    hlsBlock("hls-wd", "WEEKDAY", wdHtml) +
    hlsBlock("hls-az", "BEAM HEADING", rose, `${hlsN(azN)} QSOs`, "The beam heading of the QSOs with a grid, in 16 sectors (the area grows with the QSOs)") +
    hlsBlock("hls-tlb", `QSOs PER ${byYear ? "YEAR" : "MONTH"}`, tl, tlNote) +
    hlsBlock("hls-dist", "DISTANCE km", distHtml, d.dist.avg != null ? `average ${hlsN(d.dist.avg)} km` : "") +
    hlsBlock("hls-l", "TOP COUNTRIES", topCty, "QSOs · bands") +
    hlsBlock("hls-l", "NEW COUNTRIES", newCty, "the latest first") +
    hlsBlock("hls-l", "NOT CONFIRMED", uncCty, `${unc.length} countries`, "Countries worked but not confirmed yet: the QSL to chase") +
    hlsBlock("hls-l", "TOP CALLS", topCalls, "click = in the list") +
    `</div>`;
}

$("hlStBox").addEventListener("click", (e) => {
  const b = e.target.closest("tr[data-band]");
  if (b) {
    const sel = $("hlFBand"), v = b.dataset.band;
    if ([...sel.options].some((o) => o.value === v)) { sel.value = sel.value === v ? "" : v; hlLoad(true); hlStatsDraw(); }
    return;
  }
  const c = e.target.closest("tr[data-call]");
  if (c) { $("hlQ").value = c.dataset.call; hlSetView("list"); hlLoad(true); }
});
