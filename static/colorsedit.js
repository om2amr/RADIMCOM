// Colour editor of the spectrum and waterfall schemes: a double click (or right click) on a scheme in SPECTRUM SETTINGS /
// WATERFALL SETTINGS (or the GRAVES waterfall) opens a bubble beside it to change its colours. Waterfall: the colour
// stops (position + colour, + adds one, ✕ removes one) and the background; spectrum: the background gradient (top,
// middle, bottom) and the curve. Changes show at once (the waterfall in its new rows) and are kept in the browser per
// scheme; RESET brings back the built-in colours. Uses WF_SCHEMES / SPEC_SCHEMES, buildLut, LUT, drawSpectrum … of
// app.js. Cost: nothing while the bubble is closed.
(() => {
  const WF_KEY = "wfSchemeEdits", SPEC_KEY = "specSchemeEdits";
  const clone = (o) => JSON.parse(JSON.stringify(o));
  const WF_DEF = clone(WF_SCHEMES), SPEC_DEF = clone(SPEC_SCHEMES);
  const load = (k) => { try { return JSON.parse(recall(k) || "{}") || {}; } catch { return {}; } };
  const toHex = (r, g, b) => "#" + [r, g, b].map((v) => Math.round(v).toString(16).padStart(2, "0")).join("");
  const fromHex = (h) => h.slice(1).match(/../g).map((x) => parseInt(x, 16));
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

  // the saved edits over the built-in schemes (unknown schemes and broken entries are skipped)
  const wfEdits = load(WF_KEY), specEdits = load(SPEC_KEY);
  for (const [k, v] of Object.entries(wfEdits)) {
    if (WF_SCHEMES[k] && Array.isArray(v.stops) && v.stops.length >= 2) Object.assign(WF_SCHEMES[k], { bg: v.bg, stops: v.stops });
    else delete wfEdits[k];
  }
  for (const [k, v] of Object.entries(specEdits)) {
    if (SPEC_SCHEMES[k] && SPEC_SCHEMES[k].bg && Array.isArray(v.bg) && v.bg.length === 3) Object.assign(SPEC_SCHEMES[k], { bg: v.bg, line: v.line });
    else delete specEdits[k];
  }

  /** Everything that draws with a waterfall scheme takes its new colours (main waterfall, spectrum "Waterfall", GRAVES). */
  function wfApplied(k) {
    if (k === wfScheme) LUT = buildLut(WF_SCHEMES[k].stops);
    if (typeof mtScheme !== "undefined" && k === mtScheme) {
      mtLut = buildLut(WF_SCHEMES[k].stops);
      if (typeof mtWfRecolour === "function") mtWfRecolour();
      if (typeof mtWfCfgShow === "function") mtWfCfgShow();
    }
    renderWfSchemes();
    renderSpecSchemes();
    drawSpectrum();
  }
  if (Object.keys(wfEdits).length) {
    LUT = buildLut(WF_SCHEMES[wfScheme].stops);
    if (typeof mtScheme !== "undefined") mtLut = buildLut(WF_SCHEMES[mtScheme].stops);
    renderWfSchemes();
    renderSpecSchemes();
  }

  // ---------- the bubble ----------
  const box = document.createElement("div");
  box.className = "ce-pop";
  box.hidden = true;
  document.body.appendChild(box);
  for (const ev of ["click", "pointerdown", "wheel", "dblclick", "contextmenu", "keydown"]) box.addEventListener(ev, (e) => e.stopPropagation());
  box.addEventListener("keydown", (e) => { if (e.key === "Escape") close(); });
  let cur = null;   // { kind: "wf" | "spec", key }

  function place(anchor) {
    const r = anchor.getBoundingClientRect(), w = box.offsetWidth, h = box.offsetHeight;
    let x = r.left - w - 8;                                   // left of the settings panel, as the panel is left of its gear
    if (x < 6) x = Math.min(window.innerWidth - w - 6, r.right + 8);
    const y = Math.max(6, Math.min(window.innerHeight - h - 6, r.top));
    box.style.left = `${Math.max(6, x)}px`;
    box.style.top = `${y}px`;
  }

  function gradient(stops) {
    return `linear-gradient(90deg,${stops.map(([t, r, g, b]) => `rgb(${r},${g},${b}) ${t * 100}%`).join(",")})`;
  }

  function render() {
    const { kind, key } = cur;
    const edited = kind === "wf" ? key in wfEdits : key in specEdits;
    let body;
    if (kind === "wf") {
      const s = WF_SCHEMES[key], n = s.stops.length;
      body = `<div class="ce-grad" style="background:${gradient(s.stops)}"></div>` +
        `<div class="ce-lbl">Colour stops (weak → strong signal)</div><div class="ce-stops">` +
        s.stops.map(([t, r, g, b], i) => {
          const end = i === 0 || i === n - 1;
          return `<div class="ce-row"><input type="color" data-i="${i}" value="${toHex(r, g, b)}">` +
            `<input type="number" class="ce-pos" data-i="${i}" min="0" max="100" step="1" value="${Math.round(t * 100)}"${end ? " disabled" : ""}` +
            ` title="${end ? "The ends stay at 0 % and 100 %" : "Position of this colour on the scale, %"}"><span class="ce-u">%</span>` +
            `<button type="button" class="ce-x" data-del="${i}"${end || n <= 2 ? " disabled" : ""} title="Remove this stop">✕</button>` +
            `<button type="button" class="ce-add" data-add="${i}"${i === n - 1 ? " disabled" : ""} title="Add a stop between this one and the next">+</button></div>`;
        }).join("") + `</div>` +
        `<div class="ce-row ce-bgrow"><span class="ce-name">Background</span><input type="color" data-bg="0" value="${s.bg}"></div>`;
    } else if (SPEC_SCHEMES[key].img) {
      // Photo (specphoto.js): the photo instead of the background colours, the curve as in the others
      const s = SPEC_SCHEMES[key];
      body = `<div class="ce-grad ce-spec" style="background:url(${s.thumb}) center 30%/cover">` +
        `<svg viewBox="0 0 90 28" preserveAspectRatio="none"><path d="M0 26 L18 26 L24 22 L27 8 L30 21 L50 24 L56 18 L60 23 L80 14 L83 24 L90 26" fill="none" stroke="${s.line}" stroke-width="1.3"/></svg></div>` +
        `<div class="ce-row"><span class="ce-name">Curve</span><input type="color" data-line="1" value="${s.line}"></div>` +
        `<div class="ce-row ce-photo"><button type="button" class="key" data-photo="pick" title="Choose a picture from the disk (kept in this browser)">CHOOSE PHOTO</button>` +
        `<button type="button" class="key" data-photo="def"${s.custom ? "" : " disabled"} title="Back to the built-in photo (the Earth from the ISS)">DEFAULT PHOTO</button></div>`;
    } else {
      const s = SPEC_SCHEMES[key];
      body = `<div class="ce-grad ce-spec" style="background:linear-gradient(180deg,${s.bg[0]},${s.bg[1]} 60%,${s.bg[2]})">` +
        `<svg viewBox="0 0 90 28" preserveAspectRatio="none"><path d="M0 26 L18 26 L24 22 L27 8 L30 21 L50 24 L56 18 L60 23 L80 14 L83 24 L90 26" fill="none" stroke="${s.line}" stroke-width="1.3"/></svg></div>` +
        ["Background top", "Background middle", "Background bottom"].map((name, i) =>
          `<div class="ce-row"><span class="ce-name">${name}</span><input type="color" data-bg="${i}" value="${s.bg[i]}"></div>`).join("") +
        `<div class="ce-row"><span class="ce-name">Curve</span><input type="color" data-line="1" value="${s.line}"></div>`;
    }
    const name = (kind === "wf" ? WF_SCHEMES : SPEC_SCHEMES)[key].name;
    box.innerHTML = `<div class="ce-head"><span class="ce-title" title="${esc(name)}">${kind === "wf" ? "WATERFALL" : "SPECTRUM"} COLOURS · ${esc(name)}</span>` +
      `<button type="button" class="ce-close" title="Close (Esc)">✕</button></div>${body}` +
      `<div class="ce-foot"><button type="button" class="key ce-reset"${edited ? "" : " disabled"} title="Back to the built-in colours of ${esc(name)}">RESET</button></div>`;
  }

  function save() {
    const { kind, key } = cur;
    if (kind === "wf") {
      wfEdits[key] = { bg: WF_SCHEMES[key].bg, stops: WF_SCHEMES[key].stops };
      store(WF_KEY, JSON.stringify(wfEdits));
      wfApplied(key);
    } else {
      specEdits[key] = { bg: SPEC_SCHEMES[key].bg, line: SPEC_SCHEMES[key].line };
      store(SPEC_KEY, JSON.stringify(specEdits));
      renderSpecSchemes();
      drawSpectrum();
    }
    const reset = box.querySelector(".ce-reset");
    if (reset) reset.disabled = false;
    const g = box.querySelector(".ce-grad");
    if (g && kind === "wf") g.style.background = gradient(WF_SCHEMES[key].stops);
    if (g && kind === "spec") {
      const s = SPEC_SCHEMES[key];
      if (!s.img) g.style.background = `linear-gradient(180deg,${s.bg[0]},${s.bg[1]} 60%,${s.bg[2]})`;
      g.querySelector("path").setAttribute("stroke", s.line);
    }
  }

  box.addEventListener("input", (e) => {
    const el = e.target;
    if (!cur) return;
    if (cur.kind === "wf") {
      const s = WF_SCHEMES[cur.key];
      if (el.dataset.bg != null) s.bg = el.value;
      else if (el.type === "color") s.stops[+el.dataset.i].splice(1, 3, ...fromHex(el.value));
      else return;                       // positions: on change (typing "5" before "50" must not re-sort)
    } else {
      const s = SPEC_SCHEMES[cur.key];
      if (el.dataset.bg != null) s.bg[+el.dataset.bg] = el.value;
      else if (el.dataset.line) s.line = el.value;
    }
    save();
  });
  box.addEventListener("change", (e) => {
    const el = e.target;
    if (!cur || cur.kind !== "wf" || !el.classList.contains("ce-pos")) return;
    const stops = WF_SCHEMES[cur.key].stops, i = +el.dataset.i;
    const v = Math.max(1, Math.min(99, Math.round(Number(el.value) || 0))) / 100;
    stops[i][0] = v;
    stops.sort((a, b) => a[0] - b[0]);
    stops[0][0] = 0;                    // the ends stay 0 and 1 (buildLut covers 0–1 with them)
    stops[stops.length - 1][0] = 1;
    save();
    render();
  });
  box.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b || !cur) return;
    if (b.classList.contains("ce-close")) { close(); return; }
    if (b.dataset.photo === "pick") { specPhotoPick(); return; }
    if (b.dataset.photo === "def") { specPhotoDefault().then(() => { if (cur) render(); }); return; }
    if (b.classList.contains("ce-reset")) {
      if (cur.kind === "wf") {
        Object.assign(WF_SCHEMES[cur.key], clone(WF_DEF[cur.key]));
        delete wfEdits[cur.key];
        store(WF_KEY, JSON.stringify(wfEdits));
        wfApplied(cur.key);
      } else {
        const d = clone(SPEC_DEF[cur.key]);
        Object.assign(SPEC_SCHEMES[cur.key], { bg: d.bg, line: d.line });   // the colours only (Photo keeps its photo)
        delete specEdits[cur.key];
        store(SPEC_KEY, JSON.stringify(specEdits));
        renderSpecSchemes();
        drawSpectrum();
      }
      render();
      return;
    }
    const stops = cur.kind === "wf" ? WF_SCHEMES[cur.key].stops : null;
    if (stops && b.dataset.del != null && stops.length > 2) {
      stops.splice(+b.dataset.del, 1);
      save();
      render();
    } else if (stops && b.dataset.add != null) {
      const i = +b.dataset.add, a = stops[i], c = stops[i + 1];
      if (!c) return;
      stops.splice(i + 1, 0, a.map((v, k) => (k === 0 ? Math.round((v + c[0]) * 50) / 100 : Math.round((v + c[k]) / 2))));
      save();
      render();
    }
  });

  function open(kind, key, anchor) {
    if (kind === "spec" && !SPEC_SCHEMES[key].bg) return;   // "Waterfall" takes the colours of the waterfall scheme
    cur = { kind, key };
    render();
    box.hidden = false;
    place(anchor);
  }
  function close() {
    box.hidden = true;
    cur = null;
  }
  document.addEventListener("pointerdown", (e) => { if (cur && !box.contains(e.target) && !e.target.closest(".wf-schemes")) close(); });
  document.addEventListener("keydown", (e) => { if (cur && e.key === "Escape") close(); });

  // double click or right click on a scheme opens its editor (the first click has already picked it)
  for (const [id, kind] of [["wfSchemes", "wf"], ["specSchemes", "spec"], ["mtSchemes", "wf"]]) {
    const el = document.getElementById(id);
    if (!el) continue;
    const go = (e) => {
      const b = e.target.closest("[data-scheme]");
      if (!b) return;
      e.preventDefault();
      // a double click on Photo chooses the picture (specphoto.js); its right click opens the editor as the others
      if (kind === "spec" && e.type === "dblclick" && SPEC_SCHEMES[b.dataset.scheme].img && typeof specPhotoPick === "function") {
        specPhotoPick();
        return;
      }
      open(kind, b.dataset.scheme, el.closest(".wf-cfg-panel") || el);
    };
    el.addEventListener("dblclick", go);
    el.addEventListener("contextmenu", go);
    el.title = kind === "spec" ? "Click: use · double click / right click: edit its colours (not Waterfall) · Photo: double click chooses the picture"
      : "Click: use · double click / right click: edit its colours";
  }
})();
