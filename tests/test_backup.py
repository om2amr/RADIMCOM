"""backup.py: items (also services, own map layers, dongle_cal), the automatic backup, restore of map layers."""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flask import Flask  # noqa: E402

import backup  # noqa: E402
import paths  # noqa: E402


class _Procs:
    def stop(self, names):
        pass

    def start_all(self, vfos):
        pass


class BackupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="radimcom_bk_")
        self.data = os.path.join(self.tmp, "data")
        os.makedirs(os.path.join(self.data, "maplayers"))
        self._old = (paths.DATA, backup.BACKUP_DIR, backup.AUTO_CFG, backup.AUTO_BROWSER, backup._auto_loop)
        paths.DATA = self.data
        backup.BACKUP_DIR = os.path.join(self.tmp, "backup")
        backup.AUTO_CFG = paths.data("backup.json")
        backup.AUTO_BROWSER = paths.data("backup_browser.json")
        backup._auto_loop = lambda: None                    # no thread in the test
        for name, body in {"config_A.json": {"f": 1}, "vfos.json": {"vfos": []}, "dongle_cal.json": {"rtl|X": {"ppm": 5}},
                           "spotting.json": {"callsign": "T"}, "fr24.json": {"on": True}, "meteor_rec_A.json": {},
                           "composite_A.json": {"items": []}, "maplayers/roads_1.json": {"name": "roads"}}.items():
            with open(paths.data(name), "w", encoding="utf-8") as f:
                json.dump(body, f)
        app = Flask("t")
        self.state = {"vfos": [], "setup": {"vfos": []}, "path": paths.data("vfos.json")}
        backup.register(app, _Procs(), self.state, lambda v: None, lambda c: None)
        self.c = app.test_client()

    def tearDown(self):
        paths.DATA, backup.BACKUP_DIR, backup.AUTO_CFG, backup.AUTO_BROWSER, backup._auto_loop = self._old
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_items_hold_new_files(self):
        items = {i["key"]: i["files"] for i in self.c.get("/api/backup/info").get_json()["items"]}
        self.assertIn("dongle_cal.json", items["sources"])
        self.assertEqual(set(items["services"]), {"spotting.json", "fr24.json", "meteor_rec_A.json"})
        self.assertEqual(items["maps"], ["maplayers/roads_1.json"])
        self.assertNotIn("composite_A.json", sum(items.values(), []))   # the position history is no setting

    def test_auto_backup_and_keep(self):
        self.c.post("/api/backup/browser", json={"comOff": "A:vdl2"})
        j = self.c.post("/api/backup/auto", json={"keep": 7}).get_json()
        self.assertTrue(j["auto"])
        self.assertEqual(j["keep"], 7)
        self.assertEqual(j["next"], 0)                    # none yet: due now
        for i in range(9):
            name = backup.auto_run()
            p = os.path.join(backup.BACKUP_DIR, name)
            os.utime(p, (1000 + i, 1000 + i))              # distinct times (two in one second share a name)
            os.rename(p, os.path.join(backup.BACKUP_DIR, f"{backup.AUTO_PREFIX}_{i:02d}.zip"))
        backup.auto_run()
        self.assertEqual(len(backup.auto_stored()), 7)
        man, files, browser = backup.read_backup(os.path.join(backup.BACKUP_DIR, backup.auto_stored()[0]["name"]))
        self.assertEqual(browser, {"comOff": "A:vdl2"})
        self.assertIn("maplayers/roads_1.json", files)
        self.assertIn("mapkeys", man["items"])
        self.assertFalse(self.c.post("/api/backup/auto", json={"auto": False}).get_json()["auto"])
        self.assertIsNone(backup.auto_due())

    def test_restore_map_layers(self):
        blob = backup.build_zip(["maps", "sources"], None)
        os.remove(paths.data("maplayers/roads_1.json"))
        os.remove(paths.data("dongle_cal.json"))
        r = self.c.post("/api/backup/inspect", data={"file": (io.BytesIO(blob), "b.zip")}, content_type="multipart/form-data")
        tok = r.get_json()["token"]
        self.assertEqual(r.get_json()["items"], ["sources", "maps"])
        j = self.c.post("/api/backup/restore", json={"token": tok, "items": ["maps", "sources"]}).get_json()
        self.assertTrue(os.path.isfile(paths.data("maplayers/roads_1.json")))
        self.assertTrue(os.path.isfile(paths.data("dongle_cal.json")))
        self.assertIn("maplayers/roads_1.json", j["written"])

    def test_no_path_out_of_data(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("manifest.json", json.dumps({"app": "RADIMCOM"}))
            z.writestr("data/maplayers/../../evil.json", "{}")
            z.writestr("data/other/x.json", "{}")
        p = os.path.join(self.tmp, "evil.zip")
        with open(p, "wb") as f:
            f.write(buf.getvalue())
        self.assertEqual(backup.read_backup(p)[1], {})


if __name__ == "__main__":
    unittest.main()
