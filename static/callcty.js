// Country of an amateur callsign from its prefix (ITU callsign series + the common DXCC entities inside them),
// for DECODERS › FT8 and WSPR. Not from the locator: OM3ABC → Slovakia wherever it is, EA8/OM3ABC → Canary Islands.
// The prefix map is built once on the first lookup (~1500 keys); the longest matching prefix (up to 4 characters) wins.

/* eslint-disable no-unused-vars */
const CALLCTY_TABLE = [
  // spec (comma separated, "AA-AL" = a range of the last character), ISO 3166 code of the flag (flagcdn), name
  "AA-AL,K,N,W us United States",
  "KH6,KH7,AH6,AH7,NH6,NH7,WH6,WH7 us Hawaii", "KL7,AL7,NL7,WL7 us Alaska", "KP3,KP4,NP3,NP4,WP3,WP4 pr Puerto Rico",
  "KP2,NP2,WP2 vi US Virgin Islands", "KH2,AH2,NH2,WH2 gu Guam", "KH0,AH0,NH0,WH0 mp Northern Mariana Islands",
  "KH8,AH8,NH8,WH8 as American Samoa",
  "A2,8O bw Botswana", "A3 to Tonga", "A4 om Oman", "A5 bt Bhutan", "A6 ae United Arab Emirates", "A7 qa Qatar",
  "A8,D5,EL,5L,5M,6Z lr Liberia", "A9 bh Bahrain", "AP-AS,6P-6S pk Pakistan", "AT-AW,VT-VW,8T-8Y in India",
  "AX,VH-VN,VZ au Australia", "AY-AZ,L2-L9,LO-LW ar Argentina",
  "B cn China", "BM-BQ,BU-BX tw Taiwan", "XS,3H-3U cn China",
  "C2 nr Nauru", "C3 ad Andorra", "C4,H2,P3,5B cy Cyprus", "C5 gm Gambia", "C6 bs Bahamas", "C8-C9 mz Mozambique",
  "CA-CE,XQ-XR,3G cl Chile", "CF-CK,CY-CZ,VA-VG,VO,VX-VY,XJ-XO ca Canada", "CL-CM,CO,T4 cu Cuba",
  "CN,5C-5G ma Morocco", "CP bo Bolivia", "CQ-CU pt Portugal", "CT3,CQ3,CR3,CQ9,CR9 pt Madeira", "CU,CQ8,CR8 pt Azores",
  "CV-CX uy Uruguay",
  "D2-D3 ao Angola", "D4 cv Cape Verde", "D6 km Comoros", "D7-D9,DS-DT,HL,6K-6N kr South Korea",
  "DA-DR,Y2-Y9 de Germany", "DU-DZ,4D-4I ph Philippines",
  "E2,HS th Thailand", "E3 er Eritrea", "E4 ps Palestine", "E5 ck Cook Islands", "E6 nu Niue", "E7 ba Bosnia and Herzegovina",
  "EA-EH es Spain", "EA6,EB6,EC6,ED6,EE6,EF6,EG6,EH6 es Balearic Islands", "EA8,EB8,EC8,ED8,EE8,EF8,EG8,EH8 es Canary Islands",
  "EA9,EB9,EC9,ED9,EE9,EF9,EG9,EH9 es Ceuta and Melilla",
  "EI-EJ ie Ireland", "EK am Armenia", "EM-EO,UR-UZ ua Ukraine", "EP-EQ,9B-9D ir Iran", "ER md Moldova", "ES ee Estonia",
  "ET,9E-9F et Ethiopia", "EU-EW by Belarus", "EX kg Kyrgyzstan", "EY tj Tajikistan", "EZ tm Turkmenistan",
  "F,HW-HY,TH,TM,TO-TQ,TV-TX fr France", "TK fr Corsica", "FG gp Guadeloupe", "FM mq Martinique", "FY gf French Guiana",
  "FR re Réunion", "FO pf French Polynesia", "FK nc New Caledonia", "FP pm Saint Pierre and Miquelon",
  "FS mf Saint Martin", "FJ bl Saint Barthélemy", "FH yt Mayotte", "FW wf Wallis and Futuna",
  "G,M,2 gb-eng England", "GB gb United Kingdom",
  "GM,GS,MM,MS,2M gb-sct Scotland", "GW,GC,MW,MC,2W gb-wls Wales", "GI,GN,MI,MN,2I gb-nir Northern Ireland",
  "GD,GT,MD,MT,2D im Isle of Man", "GJ,GH,MJ,MH,2J je Jersey", "GU,GP,MU,MP,2U gg Guernsey",
  "VP,VQ,VS,ZB-ZJ,ZN-ZO,ZQ gb United Kingdom", "VP2E ai Anguilla", "VP2M ms Montserrat", "VP2V vg British Virgin Islands",
  "VP5,VQ5 tc Turks and Caicos", "VP6 pn Pitcairn", "VP8 fk Falkland Islands", "VP9 bm Bermuda", "VQ9 io Chagos",
  "VR hk Hong Kong", "ZB2 gi Gibraltar", "ZD7,ZD8,ZD9 sh Saint Helena", "ZF ky Cayman Islands",
  "H3,H8-H9,HO-HP,3E-3F pa Panama", "H4 sb Solomon Islands", "H6-H7,HT,YN ni Nicaragua", "HA,HG hu Hungary",
  "HB,HE ch Switzerland", "HB0 li Liechtenstein", "HC-HD ec Ecuador", "HC8,HD8 ec Galápagos", "HF,SN-SR,3Z pl Poland",
  "HH,4V ht Haiti", "HI do Dominican Republic", "HJ-HK,5J-5K co Colombia", "HM,P5 kp North Korea", "HN,YI iq Iraq",
  "HQ-HR hn Honduras", "HU,YS sv El Salvador", "HV va Vatican", "HZ,7Z,8Z sa Saudi Arabia",
  "I it Italy", "IS0,IM0 it Sardinia",
  "J2 dj Djibouti", "J3 gd Grenada", "J4,SV-SZ gr Greece", "SV5,J45 gr Dodecanese", "SV9,J49 gr Crete",
  "J5 gw Guinea-Bissau", "J6 lc Saint Lucia", "J7 dm Dominica", "J8 vc Saint Vincent", "JA-JS,7J-7N,8J-8N jp Japan",
  "JT-JV mn Mongolia", "JW sj Svalbard", "JX sj Jan Mayen", "JY jo Jordan", "JZ,PK-PO,YB-YH,7A-7I,8A-8I id Indonesia",
  "LA-LN no Norway", "3Y bv Bouvet Island", "LX lu Luxembourg", "LY lt Lithuania", "LZ bg Bulgaria",
  "OA-OC,4T pe Peru", "OD lb Lebanon", "OE at Austria", "OF-OI fi Finland", "OH0 ax Åland Islands", "OJ0 ax Market Reef",
  "OK-OL cz Czechia", "OM sk Slovakia", "ON-OT be Belgium", "OU-OZ,XP,5P-5Q dk Denmark", "OX gl Greenland",
  "OY,OW fo Faroe Islands",
  "P2 pg Papua New Guinea", "P4 aw Aruba", "PA-PI nl Netherlands", "PJ,PJ2 cw Curaçao", "PJ4,PJ5,PJ6 bq Caribbean Netherlands",
  "PJ7 sx Sint Maarten", "PP-PY,ZV-ZZ br Brazil", "PZ sr Suriname",
  "R,UA-UI ru Russia", "UJ-UM uz Uzbekistan", "UN-UQ kz Kazakhstan",
  "S2-S3 bd Bangladesh", "S5 si Slovenia", "S6,9V sg Singapore", "S7 sc Seychelles", "S8,ZR-ZU za South Africa",
  "S9 st São Tomé and Príncipe", "SA-SM,7S,8S se Sweden", "SS,SU,6A-6B eg Egypt", "ST,6T-6U sd Sudan",
  "T2 tv Tuvalu", "T3 ki Kiribati", "T5,6O so Somalia", "T6,YA af Afghanistan", "T7 sm San Marino", "T8 pw Palau",
  "TA-TC,YM tr Türkiye", "TD,TG gt Guatemala", "TE,TI cr Costa Rica", "TF is Iceland", "TJ cm Cameroon",
  "TL cf Central African Republic", "TN cg Congo", "TR ga Gabon", "TS,3V tn Tunisia", "TT td Chad",
  "TU ci Côte d'Ivoire", "TY bj Benin", "TZ ml Mali",
  "V2 ag Antigua and Barbuda", "V3 bz Belize", "V4 kn Saint Kitts and Nevis", "V5 na Namibia", "V6 fm Micronesia",
  "V7 mh Marshall Islands", "V8 bn Brunei",
  "XA-XI,4A-4C,6D-6J mx Mexico", "XT bf Burkina Faso", "XU kh Cambodia", "XV,3W vn Vietnam", "XW la Laos",
  "XX mo Macao", "XY-XZ mm Myanmar",
  "YJ vu Vanuatu", "YK,6C sy Syria", "YL lv Latvia", "YO-YR ro Romania", "YT-YU,YZ,4N rs Serbia",
  "YV-YY,4M ve Venezuela",
  "Z2 zw Zimbabwe", "Z3 mk North Macedonia", "Z6 xk Kosovo", "Z8 ss South Sudan", "ZA al Albania",
  "ZK-ZM nz New Zealand", "ZK3 tk Tokelau", "ZP py Paraguay",
  "3A mc Monaco", "3B mu Mauritius", "3C gq Equatorial Guinea", "3DA sz Eswatini", "3D fj Fiji", "3X gn Guinea",
  "4J-4K az Azerbaijan", "4L ge Georgia", "4O me Montenegro", "4P-4S lk Sri Lanka", "4U un United Nations",
  "4W tl Timor-Leste", "4X,4Z il Israel", "5A ly Libya", "5H-5I tz Tanzania", "5N-5O ng Nigeria",
  "5R-5S,6X mg Madagascar", "5T mr Mauritania", "5U ne Niger", "5V tg Togo", "5W ws Samoa", "5X ug Uganda",
  "5Y-5Z ke Kenya", "6V-6W sn Senegal", "6Y jm Jamaica", "7O ye Yemen", "7P ls Lesotho", "7Q mw Malawi",
  "7R,7T-7Y dz Algeria", "8P bb Barbados", "8Q mv Maldives", "8R gy Guyana", "9A hr Croatia", "9G gh Ghana",
  "9H mt Malta", "9I-9J zm Zambia", "9K kw Kuwait", "9L sl Sierra Leone", "9M,9W my Malaysia", "9N np Nepal",
  "9O-9T cd DR Congo", "9U bi Burundi", "9X rw Rwanda", "9Y-9Z tt Trinidad and Tobago",
];

let callCtyMap = null;
function callCtyBuild() {
  callCtyMap = new Map();
  for (const row of CALLCTY_TABLE) {
    const a = row.indexOf(" "), b = row.indexOf(" ", a + 1);
    const v = { cc: row.slice(a + 1, b), name: row.slice(b + 1) };
    for (const spec of row.slice(0, a).split(",")) {
      const r = spec.split("-");
      if (r.length === 1) { callCtyMap.set(spec, v); continue; }
      const head = r[0].slice(0, -1);
      for (let c = r[0].charCodeAt(r[0].length - 1); c <= r[1].charCodeAt(r[1].length - 1); c++)
        callCtyMap.set(head + String.fromCharCode(c), v);
    }
  }
}

// suffixes that do not change the country (/P portable, /M mobile, /QRP …); /MM and /AM are at sea / in the air
const CALLCTY_SUFFIX = new Set(["P", "M", "QRP", "QRPP", "A", "B", "R", "T", "LH", "J", "X", "LGT"]);

/** {cc, name} of the country of a callsign ("OM3ABC", "EA8/OM3ABC", "<OM3ABC>", "OM3ABC/P"), or null. */
function callCountry(call) {
  if (!call) return null;
  let c = String(call).toUpperCase().replace(/[<>]/g, "");
  if (!c || c.includes("...")) return null;
  let parts = c.split("/").filter(Boolean);
  if (parts.some((p) => p === "MM" || p === "AM")) return null;
  parts = parts.filter((p) => !CALLCTY_SUFFIX.has(p) && !/^\d$/.test(p));
  if (!parts.length) return null;
  // a prefix written to the call (EA8/OM3ABC, OM3ABC/EA8) is the shorter part
  const p = parts.length > 1 ? parts.reduce((x, y) => (y.length < x.length ? y : x)) : parts[0];
  if (!/^[A-Z0-9]+$/.test(p) || (parts.length === 1 && !(/\d/.test(p) && /[A-Z]/.test(p)))) return null;
  if (!callCtyMap) callCtyBuild();
  for (let n = Math.min(4, p.length); n > 0; n--) {
    const v = callCtyMap.get(p.slice(0, n));
    if (v) return v;
  }
  return null;
}

/** The callsigns of an FT8 message by role: [to, from] ("DL1ABC OM3ABC -10" → [DL1ABC, OM3ABC], "CQ DX OM3ABC JN88" →
 *  [null, OM3ABC]). Tokens like ft8MsgHtml: not CQ / its modifier, reports, grids, 73. */
function ft8Calls(msg) {
  const w = String(msg || "").trim().split(/\s+/), calls = [];
  w.forEach((t, i) => {
    if (i === 0 && t === "CQ") return;
    if (i === 1 && w[0] === "CQ" && /^([A-Z]{2,4}|\d{3})$/.test(t) && w.length > 3) return;
    if (/^(RR73|RRR|73)$/.test(t) || /^R?[+-]\d{2}$/.test(t) || (/^[A-R]{2}\d{2}$/.test(t) && (i === w.length - 1 || i === 2))) return;   // LQ8: "TO FROM GRID -05"
    if ((/\d/.test(t) && /[A-Z]/.test(t)) || /^<.*>$/.test(t)) calls.push(t);   // <...> = a hashed call, keeps its slot
  });
  return w[0] === "CQ" ? [null, calls[0] || null] : [calls[0] || null, calls[1] || null];
}
/** The two country cells (TO, FROM: the order of the message) of an FT8 row, narrow at its right end (the table shares
 *  the width with the map): a flag + the short code (SK, DE, SCT), the whole name in the tooltip. */
function ft8CtyCells(msg) {
  return ft8Calls(msg).map((c) => {
    const v = c && callCountry(c);
    return v ? `<td class="cty" title="${escHtml(c)}: ${escHtml(v.name)}">${callCtyShort(c)}</td>` : `<td class="cty"></td>`;
  }).join("");
}

/** A flag + the short country code of a callsign (SK, DE, SCT) without its own tooltip, or "" (FT8 FROM / TO, CW CALL). */
function callCtyShort(call) {
  const v = callCountry(call);
  if (!v) return "";
  return `<span class="callcty"><img src="https://flagcdn.com/w40/${v.cc}.png" alt="" onerror="this.remove()">` +
    `<span>${v.cc.split("-").pop().toUpperCase()}</span></span>`;
}

/** A flag (name in its tooltip) + the country name of a callsign, or "" (for the FT8 / WSPR rows and map popups). */
function callCtyHtml(call, withName = true) {
  const v = callCountry(call);
  if (!v) return "";
  const name = escHtml(v.name);
  return `<span class="callcty" title="${escHtml(call)}: ${name}"><img src="https://flagcdn.com/w40/${v.cc}.png" alt=""` +
    ` onerror="this.remove()">${withName ? `<span>${name}</span>` : ""}</span>`;
}
