// SETTINGS › STATION (station.py, /api/station): the callsign, operator, QTH, location and antenna of the whole station
// in one place. The location fields (locLoc, locLat, locLon, locAlt, CHOOSE ON MAP) keep the ids and the helpers of
// app.js (locFill, locMode, locMsg, locPickOpen); SAVE sends both blocks at once. Costs nothing while the page is closed.

function stnFill(s) {
  $("stnCall").value = s.callsign;
  $("stnName").value = s.name;
  $("stnQth").value = s.qth;
  $("stnAnt").value = s.antenna;
  locFill(s);
  const st = $("stnSt");
  st.textContent = s.callsign ? [s.callsign, s.name, s.qth].filter(Boolean).join(" · ") : "no callsign";
  st.title = st.textContent;
  st.classList.toggle("err", !s.callsign);
  $("locNow").title = $("locNow").textContent;
  const lc = $("logoCall");                               // the callsign under the logo, at once
  if (lc) { logoCallDraw(lc, s.callsign); lc.title = s.callsign ? `Station ${s.callsign} (SETTINGS › STATION)` : ""; }
}

async function stnLoad(body) {
  try {
    const s = await satFetch("/api/station", body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {});
    stnFill(s);
    if (body) satData = satMapData = satSetupData = null;  // passes, map and SETUP of the satellites depend on the place
    const unset = s.lat === 0 && s.lon === 0;
    if (body || unset) locMsg(unset ? "Location not set yet: enter your locator or choose the place on the map." : "", unset);
    return true;
  } catch (e) {
    locMsg(e.message, true);
    return false;
  }
}

/** The page was opened (setSubOpened in app.js). */
function stnStart() {
  stnLoad();
}

$("locSave").addEventListener("click", async () => {
  const body = { callsign: $("stnCall").value.trim().toUpperCase(), name: $("stnName").value, qth: $("stnQth").value,
    antenna: $("stnAnt").value, alt_m: Number($("locAlt").value) };
  const loc = $("locLoc").value.trim().toUpperCase();
  if (locMode === "loc" && loc) body.locator = loc;
  else { body.lat = Number($("locLat").value); body.lon = Number($("locLon").value); }
  if (await stnLoad(body) && !$("locMsg").textContent) locMsg("Saved");
});
