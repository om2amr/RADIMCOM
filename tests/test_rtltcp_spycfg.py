"""SPY Server settings of a dongle profile (rtltcp-manager 1.4.4): what clean_profile keeps, what goes into the
spyserver config and which port it gets."""
import importlib.util
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("rtltcp_manager", os.path.join(ROOT, "rpi", "rtltcp_manager.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def _manager(tmp, profiles):
    m.SPY_DIR = tmp
    m.SPY_TEMPLATE = os.path.join(tmp, "template")
    with open(m.SPY_TEMPLATE, "w") as f:
        f.write("list_in_directory = 1\nmaximum_clients = 1\nallow_control = 1\nantenna_type =\nfft_fps = 15\n")
    m.rtl_index = lambda serial, lib: 0
    mgr = m.Manager.__new__(m.Manager)
    mgr.cfg = dict(m.DEFAULTS) if hasattr(m, "DEFAULTS") else {}
    mgr.cfg.update({"BIND": "0.0.0.0", "SPY_RATE": "2048000", "SPY_CLIENTS": "4", "SPY_PORT_OFFSET": "4321",
                    "HTTP_PORT": "1233", "RTL_TCP": "/opt/rtlsdr-blog/bin/rtl_tcp"})
    mgr.profiles, mgr.procs, mgr.spy_ports, mgr.ports = profiles, {}, {}, {"A": 1234, "B": 1235}
    return mgr


def _config(mgr, serial, port):
    with open(mgr.spy_config(serial, port)) as f:
        return dict(tuple(x.strip() for x in line.split("=", 1)) for line in f if "=" in line and line[0] != "#")


class SpyServerConfigTest(unittest.TestCase):
    def test_no_spy_section_as_before(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = _config(_manager(tmp, {"A": m.clean_profile({})}), "A", 5555)
            assert (c["maximum_clients"], c["allow_control"], c["list_in_directory"], c["bind_port"]) == ("4", "1", "0", "5555")
            assert "maximum_bandwidth" not in c and "minimum_frequency" not in c

    def test_settings_in_config(self):
        p = m.clean_profile({"antenna": {"name": "Discone"}, "spy": {
            "port": 6000, "max_clients": 2, "max_bw": 200000, "control": False, "list": True,
            "fmin_hz": 0, "fmax_hz": 30e6, "description": "x\nbind_port = 1", "antenna": ""}})
        with tempfile.TemporaryDirectory() as tmp:
            mgr = _manager(tmp, {"A": p})
            assert mgr.spy_port("A", 1234) == 6000 and mgr.spy_port("B", 1235) == 5556
            c = _config(mgr, "A", 6000)
        assert (c["maximum_clients"], c["maximum_bandwidth"], c["allow_control"], c["list_in_directory"]) == ("2", "200000", "0", "1")
        assert (c["minimum_frequency"], c["maximum_frequency"], c["antenna_type"], c["bind_port"]) == ("0", "30000000", "Discone", "6000")
        assert "\n" not in c["general_description"]

    def test_kept_for_an_older_radimcom_and_ports_checked(self):
        p = m.clean_profile({"spy": {"port": 6000}})
        assert m.clean_profile({"note": "n"}, p)["spy"]["port"] == 6000
        for bad in ({"port": 80}, {"port": "x"}, {"control": "yes"}):
            with self.assertRaises(ValueError, msg=bad):
                m.clean_profile({"spy": bad})
        with tempfile.TemporaryDirectory() as tmp:
            mgr = _manager(tmp, {})
            for port in (1233, 1235, 5556, 30003):
                with self.assertRaises(ValueError, msg=port):
                    mgr.check_spy_port("A", {"A": {"spy": {"port": port}}})
            mgr.check_spy_port("A", {"A": {"spy": {"port": 5555}}})

    def test_own_spyserver_config_and_files(self):
        p = m.clean_profile({"ppm": -83, "bandwidth_hz": 1536000, "antenna": {"name": "Discone"},
                             "spy": {"engine": "radimcom", "gain": True, "center_hz": 145e6, "max_clients": 2, "fmax_hz": 30e6}})
        assert m.clean_profile({"spy": {}})["spy"]["engine"] == "airspy"
        with tempfile.TemporaryDirectory() as tmp:
            mgr = _manager(tmp, {"A": p})
            m.OWN_RUN, m.OWN_DIR = tmp, tmp
            with open(mgr.own_config("A", 5555)) as f:
                c = json.load(f)
            assert (c["sample_rate"], c["ppm"], c["center_hz"], c["port"]) == (1536000, -83, 30e6, 5555)   # centre kept in range
            s = c["spyshare"]
            assert (s["gain"], s["control"], s["max_clients"], s["fmax_mhz"], s["antenna"]) == (True, True, 2, 30.0, "Discone")
            mgr.cfg["UPDATE"] = "1"
            assert mgr.spy_files({"evil.py": ""})[0] == 400
            assert mgr.spy_files({n: "def (" for n in m.OWN_FILES})[0] == 400
            files = {n: open(os.path.join(ROOT, "rpi" if n == "spyshare_pi.py" else "", n), encoding="utf-8").read()
                     for n in m.OWN_FILES}
            assert mgr.spy_files(files)[1]["changed"] == list(m.OWN_FILES)
            assert mgr.spy_files(files)[1]["changed"] == []
            mgr.cfg["UPDATE"] = "0"
            assert mgr.spy_files(files)[0] == 403
        assert "spy" not in m.clean_profile({})


    def test_spy_files_extras_first_then_reload(self):
        """compact.py / community_tunnel.py are stored first; the running own SpyServers restart only after ALL files are stored."""
        with tempfile.TemporaryDirectory() as tmp:
            mgr = _manager(tmp, {"A": m.clean_profile({"spy": {"engine": "radimcom"}})})
            m.OWN_RUN, m.OWN_DIR = tmp, tmp
            mgr.cfg["UPDATE"] = "1"
            order, seen = [], []
            real = os.replace
            m.os.replace = lambda a, b: (order.append(os.path.basename(b)), real(a, b))[1]
            mgr.server_of = lambda s: "spyserver"
            mgr.spy_engine = lambda s: "radimcom"
            mgr.procs, mgr.started = {"A": object()}, {"A": 1.0}
            mgr.stop = lambda s, why: (seen.append((s, sorted(os.listdir(tmp)))), mgr.procs.pop(s))
            files = {n: "x = 1\n" for n in m.OWN_FILES + m.OWN_EXTRA}
            try:
                res = mgr.spy_files(files)
                self.assertEqual(order[:2], list(m.OWN_EXTRA))
                self.assertEqual(len(order), 5)
                self.assertEqual(len(seen), 1)                  # one restart, after the last file was stored
                for n in m.OWN_FILES + m.OWN_EXTRA:
                    self.assertIn(n, seen[0][1])
                self.assertNotIn("A", mgr.started)              # tick() starts it again at once
                self.assertEqual(res[1]["changed"][:2], list(m.OWN_EXTRA))
                seen.clear()
                mgr.procs = {"A": object()}
                mgr.spy_files(files)                            # nothing changed: no restart
                self.assertEqual(seen, [])
            finally:
                m.os.replace = real


if __name__ == "__main__":
    unittest.main()
