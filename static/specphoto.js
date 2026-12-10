"use strict";
// PHOTO background of the spectrum (SPECTRUM SETTINGS › Photo): a double click on the Photo scheme chooses a picture
// from the disk instead of the built-in one (the Earth's limb from the ISS, NASA, public domain). The picture is scaled
// down once (at most 2560 px wide) with a small sample for the button and kept in this browser (IndexedDB), like the
// colour edits; DEFAULT PHOTO in the colour editor (right click) brings back the built-in one.
// Uses app.js: SPEC_SCHEMES, renderSpecSchemes, drawSpectrum (specPhoto draws it). Cost: nothing until a photo is
// chosen, then one decode and scale; at start one read of the stored sample.
(() => {
  const S = SPEC_SCHEMES.photo, DEF = { img: S.img, thumb: S.thumb };
  const DB = "radimcomSpecPhoto", ST = "files", KEY = "photo";
  let urls = [];

  function open() {
    return new Promise((ok, no) => {
      const r = indexedDB.open(DB, 1);
      r.onupgradeneeded = () => r.result.createObjectStore(ST);
      r.onsuccess = () => ok(r.result);
      r.onerror = () => no(r.error);
    });
  }
  /** One request in a transaction of the store; resolves with its result when the transaction is done. */
  async function req(mode, fn) {
    const d = await open();
    return new Promise((ok, no) => {
      const t = d.transaction(ST, mode), q = fn(t.objectStore(ST));
      t.oncomplete = () => { d.close(); ok(q.result); };
      t.onerror = t.onabort = () => { d.close(); no(t.error); };
    });
  }

  /** The stored photo ({ img, thumb } blobs) or null = the built-in one. */
  function use(p) {
    for (const u of urls) URL.revokeObjectURL(u);
    urls = [];
    if (p) {
      S.img = URL.createObjectURL(p.img);
      S.thumb = URL.createObjectURL(p.thumb);
      urls = [S.img, S.thumb];
    } else Object.assign(S, DEF);
    S.custom = !!p;
    renderSpecSchemes();
    drawSpectrum();
  }

  function scaled(bmp, maxW, q) {
    const s = Math.min(1, maxW / bmp.width), c = document.createElement("canvas");
    c.width = Math.max(1, Math.round(bmp.width * s));
    c.height = Math.max(1, Math.round(bmp.height * s));
    const g = c.getContext("2d");
    g.imageSmoothingQuality = "high";
    g.drawImage(bmp, 0, 0, c.width, c.height);
    return new Promise((ok) => c.toBlob(ok, "image/jpeg", q));
  }

  const input = document.createElement("input");
  input.type = "file";
  input.accept = "image/*";
  input.hidden = true;
  document.body.appendChild(input);
  input.addEventListener("change", async () => {
    const f = input.files[0];
    input.value = "";
    if (!f) return;
    try {
      const bmp = await createImageBitmap(f);
      const p = { img: await scaled(bmp, 2560, 0.85), thumb: await scaled(bmp, 240, 0.8) };
      bmp.close();
      await req("readwrite", (s) => s.put(p, KEY));
      use(p);
    } catch (e) {
      console.error("Photo background:", e);
      alert("This file cannot be used as a photo (not an image the browser can read).");
    }
  });

  /** Opens the file dialog (a double click on Photo, CHOOSE PHOTO in the colour editor). */
  window.specPhotoPick = () => input.click();
  /** Back to the built-in photo. */
  window.specPhotoDefault = async () => {
    try { await req("readwrite", (s) => s.delete(KEY)); } catch (e) { console.error("Photo background:", e); }
    use(null);
  };

  req("readonly", (s) => s.get(KEY)).then((p) => { if (p && p.img && p.thumb) use(p); })
    .catch((e) => console.error("Photo background:", e));
})();
