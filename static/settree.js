// SETTINGS as a tree (left column): category › page › sub-page › card, branches opened step by step, in the STATION
// look (small uppercase titles, the colour of the category, a lit LED where a function is on, the chosen node lit).
// A page or sub-page opens whole on the right; a card opens alone (the others of its page hidden until the next click
// in the tree). The VFO page has a row of A–H keys in its node. Navigation clicks the original keys of setcat.js /
// app.js (hidden in the tree look, settree.css), so every listener of them runs as before. The open branches and the
// chosen node are remembered in this browser. Costs nothing while SETTINGS is closed; open, the LEDs are read once a
// second. Loaded after setcat.js (uses SET_CATS, SET_CAT_ICO, setKeyOf, renderSetCats, store, recall, $).
"use strict";

const stTree = document.createElement("nav");
stTree.id = "setTree";
stTree.className = "st-tree";
stTree.setAttribute("aria-label", "Settings");
$("settingsCard").prepend(stTree);
$("settingsCard").classList.add("st-on");

const stOpen = new Set((recall("setTreeOpen") || "").split(",").filter(Boolean));
let stSel = recall("setTreeSel") || "";
const stSave = () => { store("setTreeOpen", [...stOpen].join(",")); store("setTreeSel", stSel); };
const stEsc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

/** The cards of a page or sub-page (top level only). */
const stCards = (box) => [...box.querySelectorAll(".setting")].filter((c) => !c.parentElement.closest(".setting"));
/** A short name of a card: its heading without the value, the "(… key)" and a trailing ":" or "=". */
function stCardName(c) {
  // its heading (a row title or its switch); a card without one (HPF / LPF, tone squelch) is named by its keys
  const h = c.querySelector(":scope > .row > span, :scope > label.switch, :scope > .row > label");
  let t = h ? [...h.childNodes].filter((n) => n.nodeType === 3 || (n.nodeType === 1 && !n.matches(".value, .info, .i, b, small, input, svg, button")))
    .map((n) => n.textContent).join(" ") : "";
  t = t.replace(/\s+/g, " ").replace(/\s*\([^)]*\bkeys?\b[^)]*\)/gi, "").replace(/\s*\((Hz|dB|ms|s)\)\s*$/, "")
    .replace(/[\s:=]+$/, "").replace(/^[⟳\s]+/, "").trim();
  if (!t && c.dataset.keys) t = c.dataset.keys.split(" ").map((k) => ($(k)?.getAttribute("aria-label") || $(k)?.textContent || "").trim()).filter(Boolean).join(" / ");
  if (!t) { const b = c.querySelector(":scope > button, :scope > .row > button"); if (b && b.textContent.trim().length > 2) t = b.textContent.replace(/^[⟳\s]+/, "").trim(); }
  if (!t && c.id) t = c.id.replace(/Setting$/, "").replace(/([a-z])([A-Z])/g, "$1 $2").toUpperCase();
  return t || "…";
}
/** A card is "on": one of its keys lit (AUDIO), or its first switch ticked. */
function stCardOn(c) {
  if (c.dataset.keys) return c.dataset.keys.split(" ").some((k) => $(k)?.classList.contains("on"));
  const s = c.querySelector(":scope > label.switch > input[type=checkbox]");
  return s ? s.checked : null;
}

/** Views of a page that are not sub-pages (a part shown in place of the rest): a node under the page, the page itself
 *  shows the main view. SPYSERVER › NETWORKING SETUP (spyshare.js; its key in the card is hidden in the tree look). */
const ST_VIEWS = {
  spy: [{ id: "rt", title: "NETWORKING SETUP", tip: "The commands for the router (port forwarding) and for this PC (Windows firewall)",
    on: () => !$("spyRt").hidden, show: (on) => { if (typeof spyRtShow === "function") spyRtShow(on); else { $("spyRt").hidden = !on; $("spyMain").hidden = on; } } }],   // spyshare.js loads later
};

// ---------- the model: categories › pages › sub-pages › cards ----------
const stNodes = new Map();   // id -> { id, kind, cat, page, sub, card, view, el }
function stBuild() {
  let html = "";
  for (const cat of SET_CATS) {
    const cid = "c:" + cat.id;
    stNodes.set(cid, { id: cid, kind: "cat", cat });
    let pages = "";
    for (const k of cat.keys) {
      const key = setKeyOf(k);
      if (!key) continue;
      const pid = "p:" + k, panel = document.querySelector(`#settingsCard [data-set-panel="${k}"]`);
      stNodes.set(pid, { id: pid, kind: "page", cat, page: k });
      const subKeys = [...document.querySelectorAll(`#settingsCard [data-set-sub^="${k}:"]`)];
      let kids = "";
      if (k === "vfo") kids += `<div class="st-vfos" id="stVfos"></div>`;
      if (subKeys.length) {
        for (const sk of subKeys) {
          const sid = "s:" + sk.dataset.setSub, box = document.querySelector(`#settingsCard [data-set-subpanel="${sk.dataset.setSub}"]`);
          stNodes.set(sid, { id: sid, kind: "sub", cat, page: k, sub: sk.dataset.setSub, key: sk });
          // VFO sub-pages (RX CHAIN, AUDIO, TX) are leaves: their cards are not listed
        kids += stBranch(sid, sk.textContent.trim(), sk.title, k === "vfo" ? "" : stLeaves(box, cat, k, sk.dataset.setSub), 2);
        }
      } else if (ST_VIEWS[k]) {
        for (const view of ST_VIEWS[k]) {
          const vid = `v:${k}:${view.id}`;
          stNodes.set(vid, { id: vid, kind: "view", cat, page: k, view });
          kids += stBranch(vid, view.title, view.tip, "", 2);
        }
      } else if (panel) {
        kids += stLeaves(panel, cat, k, null);
      }
      pages += stBranch(pid, key.textContent.trim(), key.title, kids, 1);
    }
    html += `<div class="st-cat" style="--bc:${cat.color}">` + stBranch(cid, cat.title, cat.note, pages, 0,
      `<i class="st-ico"><svg viewBox="0 0 16 16">${SET_CAT_ICO[cat.ico]}</svg></i>`) + `</div>`;
  }
  stTree.innerHTML = html;
  for (const n of stNodes.values()) n.el = stTree.querySelector(`[data-st="${CSS.escape(n.id)}"]`);
}
function stLeaves(box, cat, page, sub) {
  const cards = box ? stCards(box) : [];
  if (cards.length < 2) return "";   // a page of one card: the page is the leaf
  return cards.map((c, i) => {
    const id = `k:${sub || page}:${i}`, name = stCardName(c);
    stNodes.set(id, { id, kind: "card", cat, page, sub, card: c });
    return `<div class="st-row st-l3" data-st="${stEsc(id)}" role="treeitem" tabindex="-1" title="${stEsc(name)}">` +
      `<i class="st-led"></i><span>${stEsc(name)}</span></div>`;
  }).join("");
}
function stBranch(id, name, tip, kids, level, ico = "") {
  const has = !!kids;
  return `<div class="st-node${stOpen.has(id) ? " open" : ""}">` +
    `<div class="st-row st-l${level}${has ? " st-has" : ""}" data-st="${stEsc(id)}" role="treeitem" tabindex="-1"${has ? ` aria-expanded="${stOpen.has(id)}"` : ""}` +
    ` title="${stEsc(tip || name)}">${has ? `<i class="st-chev" aria-hidden="true"></i>` : `<i class="st-sp"></i>`}${ico}<span>${stEsc(name)}</span></div>` +
    (has ? `<div class="st-kids" role="group">${kids}</div>` : "") + `</div>`;
}

// ---------- navigation (clicks the original keys) ----------
const stPageNow = () => document.querySelector("#settingsCard [data-set-panel]:not([hidden])")?.dataset.setPanel || "";
const stSubNow = (page) => document.querySelector(`#settingsCard [data-set-subpanel^="${page}:"]:not([hidden])`)?.dataset.setSubpanel || "";
function stGoPage(page) {
  if (stPageNow() !== page) setKeyOf(page)?.click();
  const first = document.querySelector(`#settingsCard [data-set-sub^="${page}:"]:not([hidden])`);
  if (first && !stSubNow(page)) first.click();   // a page with sub-pages, left on its tiles: the first one
}
function stGoSub(sub) {
  const page = sub.split(":")[0];
  if (stPageNow() !== page) setKeyOf(page)?.click();
  if (stSubNow(page) !== sub) document.querySelector(`#settingsCard [data-set-sub="${sub}"]`)?.click();
}
let stSolo = null;
function stSoloSet(card) {
  if (stSolo) { stSolo.classList.remove("st-pick"); stSolo.closest(".set-subpanel, .set-panel")?.classList.remove("st-solo"); }
  stSolo = card || null;
  if (stSolo) { stSolo.classList.add("st-pick"); stSolo.closest(".set-subpanel, .set-panel")?.classList.add("st-solo"); }
}
function stToggle(id, open) {
  const n = stNodes.get(id);
  if (!n || !n.el || !n.el.classList.contains("st-has")) return;
  const node = n.el.parentElement;
  open = open ?? !node.classList.contains("open");
  node.classList.toggle("open", open);
  n.el.setAttribute("aria-expanded", open);
  if (open) stOpen.add(id); else stOpen.delete(id);
  if (!open) return;
  // one branch open on each level: its neighbours (and everything under them) close
  const sibs = node.parentElement.classList.contains("st-cat") ? [...stTree.querySelectorAll(":scope > .st-cat > .st-node")]
    : [...node.parentElement.children].filter((x) => x.classList.contains("st-node"));
  for (const s of sibs) {
    if (s === node || !s.classList.contains("open")) continue;
    for (const o of [s, ...s.querySelectorAll(".st-node.open")]) {
      o.classList.remove("open");
      const r = o.querySelector(":scope > .st-row");
      r?.setAttribute("aria-expanded", "false");
      if (r) stOpen.delete(r.dataset.st);
    }
  }
}
function stChoose(id, fromUser) {
  const n = stNodes.get(id);
  if (!n) return;
  if (n.kind === "cat") { stToggle(id); stSave(); return; }
  stSoloSet(null);
  if (n.kind === "page") { stGoPage(n.page); for (const v of ST_VIEWS[n.page] || []) v.show(false); }   // the main view
  else if (n.kind === "view") { stGoPage(n.page); n.view.show(true); }
  else if (n.kind === "sub") stGoSub(n.sub);
  else { if (n.sub) stGoSub(n.sub); else stGoPage(n.page); stSoloSet(n.card); }
  stSel = id;
  // the branch down to it open, the node itself opened too (its children shown)
  stToggle("c:" + n.cat.id, true);
  if (n.kind !== "page") stToggle("p:" + n.page, true);
  if (n.kind === "card" && n.sub) stToggle("s:" + n.sub, true);
  if (fromUser && n.kind !== "card") stToggle(id, true);
  stSave();
  stMark();
  if (n.kind === "card") document.querySelector("#settingsCard .set-body").scrollTop = 0;
}
stTree.addEventListener("click", (e) => {
  const v = e.target.closest("[data-st-vfo]");
  if (v) { document.querySelector(`#setVfoKeys [data-vfo="${v.dataset.stVfo}"]`)?.click(); stLights(); return; }
  const row = e.target.closest("[data-st]");
  if (!row) return;
  const id = row.dataset.st;
  if (e.target.closest(".st-chev")) { stToggle(id); stSave(); return; }   // the arrow only folds / unfolds
  // a click on the chosen page / sub-page folds it again
  if (id === stSel && stNodes.get(id)?.kind !== "card" && row.classList.contains("st-has")) {
    const open = row.parentElement.classList.contains("open");
    if (open && !stSolo) { stToggle(id, false); stSave(); return; }
  }
  stChoose(id, true);
});
stTree.addEventListener("keydown", (e) => {
  const row = e.target.closest("[data-st]");
  if (!row) return;
  if (e.key === "Enter" || e.key === " ") { e.preventDefault(); row.click(); }
  else if (e.key === "ArrowRight") stToggle(row.dataset.st, true);
  else if (e.key === "ArrowLeft") stToggle(row.dataset.st, false);
  else return;
  stSave();
});
// a click on a block of a diagram (it finds a card) or on a page link inside the content: show the whole page again
$("settingsCard").addEventListener("click", (e) => {
  if (stSolo && e.target.closest(".set-body .blk, .set-body [data-set-open], .set-body [data-sub-open]")) stSoloSet(null);
}, true);

/** The chosen node lit; when the page was changed elsewhere (a key, a link), the node of that page. */
function stMark() {
  const page = stPageNow(), sub = page && stSubNow(page);
  const sel = stNodes.get(stSel);
  const view = (ST_VIEWS[page] || []).find((v) => v.on());   // a view of the page shown (also opened by its own key)
  const fits = sel && (sel.kind === "card" ? sel.page === page && (!sel.sub || sel.sub === sub) && stSolo === sel.card
    : sel.kind === "view" ? sel.page === page && sel.view === view
    : sel.kind === "sub" ? sel.sub === sub : sel.kind === "page" ? sel.page === page && !sub && !view : false);
  if (!fits && page) { stSel = view ? `v:${page}:${view.id}` : sub ? "s:" + sub : "p:" + page; if (stSolo) stSoloSet(null); }
  for (const n of stNodes.values()) n.el?.classList.toggle("sel", n.id === stSel);
  for (const n of stNodes.values()) if (n.kind === "page") n.el?.classList.toggle("here", n.page === page);
  // the frame of the page in the colour of its category, its path as the title on the frame
  const n = stNodes.get(stSel), card = $("settingsCard");
  if (!n || !card) return;
  const name = (id) => stNodes.get(id)?.el?.querySelector("span")?.textContent || "";
  card.style.setProperty("--tc", n.cat.color);
  // the cards in the colour of the category too; STATION and the VFO chains (RX CHAIN, AUDIO) keep the colours of the
  // functions, as the blocks of the STATION scheme
  card.classList.toggle("st-cc", !(page === "sta" || sub === "vfo:dongle" || sub === "vfo:audio"));
  card.dataset.stTitle = [n.cat.title, n.page && name("p:" + n.page), n.sub && name("s:" + n.sub), (n.kind === "card" || n.kind === "view") && name(n.id)].filter(Boolean).join(" › ");
}
/** LEDs of the cards, hidden cards / sub-pages, the A–H keys of VFO. Once a second while SETTINGS is open. */
function stLights() {
  for (const n of stNodes.values()) {
    if (!n.el) continue;
    if (n.kind === "card") {
      const on = stCardOn(n.card);
      n.el.classList.toggle("on", on === true);
      n.el.classList.toggle("nostate", on === null);
      n.el.hidden = n.card.hidden;
    } else if (n.kind === "sub") {
      n.el.parentElement.hidden = n.key.hidden;
    }
  }
  const box = $("stVfos"), keys = [...document.querySelectorAll("#setVfoKeys [data-vfo]")];
  if (box) {
    const html = keys.map((k) => `<button type="button" class="st-vfo${k.classList.contains("on") ? " on" : ""}" data-st-vfo="${k.dataset.vfo}"` +
      `${k.hidden || k.disabled ? " hidden" : ""} title="${stEsc(k.title)}">${k.dataset.vfo}</button>`).join("");
    if (box._html !== html) { box._html = html; box.innerHTML = html; }
  }
}
setInterval(() => { if (!$("settingsCard").hidden && !document.hidden) { stLights(); stMark(); } }, 1000);

// every page change (showSetTab / showSetSub call renderSetCats): the tree follows; never left on the home tiles
const stRenderSetCats = renderSetCats;
renderSetCats = function () {   // eslint-disable-line no-global-assign
  stRenderSetCats();
  if (!stNodes.size) return;
  if (!stPageNow()) { const n = stNodes.get(stSel); stGoPage(n ? n.page : "gen"); return; }
  stMark();
};

stBuild();
stLights();
{
  const n = stNodes.get(stSel);
  if (n) stChoose(stSel, false); else if (!stPageNow()) stGoPage("gen");
  stMark();
}
