// ---------- COMMUNITY switch in the ADS-B, SONDE and ISM decoders (DECODERS tab) ----------
// One toggle COMMUNITY beside ON: the same setting as SETTINGS › COMMUNITY › I send (send of this decoder).
// Greyed while the community is not available (no active account); off by default.
(function () {
  const KINDS = { adsb: "adsbCard", sonde: "sondeCard", ism: "ismCard" };
  const names = { adsb: "aircraft", sonde: "radiosondes", ism: "433 / 868 MHz devices" };
  const sw = {};
  let cfg = null, busy = false;

  for (const [k, id] of Object.entries(KINDS)) {
    const card = document.getElementById(id), on = card && card.querySelector(`[data-dec-on="${k}"]`);
    if (!on) continue;
    const lab = document.createElement("label");
    lab.className = "key small toggle";
    lab.innerHTML = '<input type="checkbox" disabled>COMMUNITY';
    lab.style.opacity = ".45";
    on.after(lab);
    sw[k] = lab;
    lab.querySelector("input").addEventListener("change", (e) => send(k, e.target.checked));
  }

  function draw() {
    const ok = !!cfg && cfg.status === "ACTIVE";
    for (const [k, lab] of Object.entries(sw)) {
      const i = lab.querySelector("input");
      i.disabled = !ok || busy;
      i.checked = ok && cfg.share && cfg.send.includes(k);
      lab.style.opacity = ok ? "" : ".45";
      lab.title = ok ? `COMMUNITY: the ${names[k]} your VFOs decode here are sent to the community (the same as SETTINGS › COMMUNITY › I send). Off by default`
        : "COMMUNITY is not available: register and activate the account in SETTINGS › COMMUNITY";
    }
  }

  async function load() {
    if (busy || document.hidden || typeof mqttApi !== "function") return;
    try { cfg = await mqttApi("/api/community"); } catch { cfg = null; }
    draw();
  }

  async function send(k, on) {
    busy = true; draw();
    const send = on ? [...new Set([...cfg.send, k])] : cfg.send.filter((x) => x !== k);
    try { cfg = await mqttApi("/api/community", { ...(on ? { share: true } : {}), send }); } catch { /* shown as it is on the server */ }
    busy = false;
    await load();
  }

  load();
  setInterval(() => { if (Object.values(sw).some((l) => l.offsetParent)) load(); }, 10000);
})();
