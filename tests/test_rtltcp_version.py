"""rtltcp-manager version numbers: the old scheme (1.9, 2.5) and the new one (branch + counter: 1.4.1, 1.4.2 ...) must order
as 1.7 < 2.5 < 1.4.1 < 1.4.2 < 1.4.10 < 1.5.1 < 1.5.2, in Python (rtltcp.version_tuple) and in the page (rtlVer in static/app.js, run by node)."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import rtltcp  # noqa: E402

ORDER = ["1.6", "1.7", "1.9", "2.0", "2.5", "2.6", "1.4.1", "1.4.2", "1.4.9", "1.4.10", "1.5.1", "1.5.2", "1.10.1"]


class VersionTest(unittest.TestCase):
    def test_python_order(self):
        keys = [rtltcp.version_tuple(v) for v in ORDER]
        assert keys == sorted(keys) and len(set(keys)) == len(keys)
        assert rtltcp.version_tuple("2.5") < rtltcp.version_tuple("1.4.1")
        assert rtltcp.version_tuple(None) == (0, 0, 0) and rtltcp.version_tuple("x.y") == (0, 0, 0)


    def test_manager_constant_matches_scheme(self):
        version, _ = rtltcp.latest_manager()
        assert re.fullmatch(r"1\.[45]\.\d+", version or ""), version


    def test_js_order_and_features(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        js = open(os.path.join(ROOT, "static", "app.js"), encoding="utf-8").read()
        m = re.search(r"const rtlVer = .*?\n};\nconst RTL_CAPS = .*?\nconst rtlHas = .*?\n", js, re.S)
        assert m, "rtlVer / RTL_CAPS / rtlHas not found in static/app.js"
        code = m.group(0) + """
    const order = %s, k = order.map(rtlVer);
    for (let i = 1; i < k.length; i++) if (!(k[i - 1] < k[i])) throw new Error("order " + order[i - 1] + " " + order[i]);
    const upd = (cur, latest) => rtlVer(latest) > rtlVer(cur);        // the UPDATE offer of the page
    for (const [c, l, e] of [["2.5", "1.4.1", true], ["2.6", "1.4.1", true], ["1.4.1", "1.4.1", false], ["1.4.1", "1.4.2", true],
      ["1.4.10", "1.4.9", false], ["1.4.2", "2.5", false]]) if (upd(c, l) !== e) throw new Error("update " + c + " -> " + l);
    const has = (v, c) => rtlHas({ version: v }, c);
    if (has("1.9", "sys") || !has("2.0", "sys") || has("2.5", "ism") || !has("1.4.1", "ism") || !has("1.4.2", "decoders")) throw new Error("caps");
    """ % json.dumps(ORDER)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.js")
            open(p, "w").write(code)
            r = subprocess.run([node, p], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr


if __name__ == "__main__":
    unittest.main()
