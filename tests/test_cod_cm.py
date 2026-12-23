"""static/cod_cm.js: partial community messages are merged into whole objects (run by node)."""
import os
import shutil
import subprocess
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JS = os.path.join(ROOT, "static", "cod_cm.js").replace("\\", "/")

CODE = """
require(%r);
const assert = require("assert");
const t = (s) => new Date(1000000000000 + s * 1000).toISOString();
const msg = (dec, data, s, uid = "A-1") => ({ uid, vfo: "h.d", ts: t(s), dec, data });

const a = codCm.store("adsb");
a.add([msg("adsb", { ac: [{ icao: "AA", call: "RYR1", alt_ft: 1000, lat: 48, lon: 17, seen_pos: 2 }] }, 0)]);
a.add([msg("adsb", { ac: [{ icao: "AA", alt_ft: 1100 }] }, 10)]);
let [o] = a.list(1000000000 + 20);
assert.deepStrictEqual([o.data.call, o.data.alt_ft, o.data.lat, o.posT, o.t], ["RYR1", 1100, 48, 999999998, 1000000010]);
assert.strictEqual(a.list(1000000000 + 100).length, 0);                       // silent for over a minute

const s = codCm.store("sonde");
s.add([msg("sonde", { serial: "W1", type: "RS41", lat: 48, lon: 17, alt: 100 }, 0),
       msg("sonde", { serial: "W1", lat: 48.1, lon: 17.1, alt: 200 }, 5),
       msg("sonde", { serial: "W1", temp: -5 }, 10),
       msg("ism", { serial: "W1" }, 10), { uid: "x", ts: "bad", dec: "sonde", data: { serial: "Z" } }, null]);
const [w] = s.list(1000000000 + 20);
assert.deepStrictEqual([s.list(1000000020).length, w.data.type, w.data.temp, w.pts.length], [1, "RS41", -5, 2]);

const u = codCm.store("adsb");
u.add([{ ...msg("adsb", { ac: [{ icao: "BB" }] }, 0), anon: true }]);
const who = codCm.member(codCm.chip(), u.list(1000000000)[0]);
assert.deepStrictEqual([who.short, who.label], ["anonym", "COMMUNITY · anonym"]);

(async () => {
  let reply = { on: true, n: 5, msgs: [msg("ism", { model: "M", id: 1, temperature_C: 3 }, Date.now() / 1000 - 1000000000)] };
  const urls = [], get = async (u) => { urls.push(u); return reply; };
  assert.strictEqual((await codCm.read("ism", get)).items.length, 1);
  reply = { on: true, n: 5, msgs: [] };
  assert.strictEqual((await codCm.read("ism", get)).items.length, 1);
  assert.ok(urls[1].endsWith("since=5"));
  // heard here too: the same packet is taken out, a later one stays
  const part = codCm.ismPart({ last: 102, times: [102], series: [[102, 1]], n: 1, act: [[1, 1]] }, [{ last: 100, times: [100] }]);
  assert.deepStrictEqual([part.n, part.series.length, part.older], [0, 0, true]);
  assert.strictEqual(codCm.ismPart({ last: 160, times: [160] }, [{ last: 100, times: [100] }]).n, 1);
  // the map: an aircraft of the own receivers keeps its position and time, the community only joins it
  const own = new Map([["vfo", { items: [{ src: "adsb", id: "abc", t: Date.now() / 1000, air: {} }] }]]);
  globalThis.fetch = async (u) => ({ ok: true, json: async () => ({ on: true, n: 1, msgs: u.includes("kind=adsb") ? [{ uid: "M", vfo: "v", dec: "adsb",
    ts: new Date().toISOString(), data: { ac: [{ icao: "ABC", lat: 1, lon: 2, seen_pos: 0 }] } }] : [] }) });
  const [cm] = [...(await globalThis.codCmComFeeds("air", own)).values()];
  assert.ok(cm.items[0].t < own.get("vfo").items[0].t);
  assert.strictEqual(cm.items[0].air.n, 0);
  const p = codCm.aircraft({ posT: 100, t: 130, data: { icao: "AA", call: "X", alt_ft: 5, lat: 1, lon: 2 } }, 150);
  assert.deepStrictEqual([p.flight, p.alt, p.lat, codCm.aircraft({ posT: 100, t: 200, data: { icao: "AA", lat: 1, lon: 2 } }, 200).lat], ["X", 5, 1, null]);
  reply = { on: false, n: 5, msgs: [] };
  assert.deepStrictEqual(await codCm.read("ism", get), { on: false, items: [], log: [] });
  console.log("ok");
})();
"""


class CodCmTest(unittest.TestCase):
    def test_merge(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        r = subprocess.run([node, "-e", CODE % JS], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.stdout.strip(), "ok", r.stderr)


if __name__ == "__main__":
    unittest.main()
