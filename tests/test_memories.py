"""Tests of the tone (CTCSS / DCS) of the frequency memories (memories.py).

Run: python -m unittest tests.test_memories
"""
import json
import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import memories  # noqa: E402


def entry(**kw):
    return dict({"name": "OM0OVV", "groups": ["R"], "freq_hz": 145600000, "mode": "FM", "bw": 12500}, **kw)


class ToneText(unittest.TestCase):
    def test_found(self):
        for text, tone in (("145.6 MHz (in 145.0, shift -0.6) · FM · CTCSS 77.0 · 2m", "77.0 TX"), ("Kamzík (T118.8)", "118.8 TX"),
                           ("ctcss: 88,5 Hz", "88.5 TX"), ("CTCSS 100", "100.0 TX"), ("DCS 023", "023N TX"), ("dcs 754i", "754I TX")):
            self.assertEqual(memories.tone_from_text(text), tone, text)

    def test_not_a_tone(self):
        for text in ("", None, "FM; uplink 145.850 MHz with 67 Hz access tone", "DCS-1800", "DCS 999", "CTCSS 145.600",
                     "CTCSS 50.0", "(T300)", "tones at 1615 / 1785 Hz"):
            self.assertEqual(memories.tone_from_text(text), "", text)


class Decoder(unittest.TestCase):
    def test_every_decoder_of_the_page_is_accepted(self):
        with open(os.path.join(os.path.dirname(memories.__file__), "static", "app.js"), encoding="utf-8") as f:
            names = re.search(r"const DECODER_NAMES = \{(.*?)\};", f.read(), re.S).group(1)
        keys = re.findall(r"(\w+): \"", names)
        self.assertIn("tetra", keys)
        for k in keys:
            self.assertEqual(memories.make("X", "", 423350000, "FM", 32450, decoder=k)["decoder"], k)


class ToneField(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        old = memories.PATH, memories.GROUPS_PATH
        self.addCleanup(lambda: (setattr(memories, "PATH", old[0]), setattr(memories, "GROUPS_PATH", old[1])))
        memories.PATH = os.path.join(self.dir.name, "m.json")
        memories.GROUPS_PATH = os.path.join(self.dir.name, "g.json")

    def test_validation(self):
        self.assertEqual(memories.from_dict(entry(tone="88,5"), {})["tone"], "88.5")
        self.assertEqual(memories.from_dict(entry(tone="88.5tx"), {})["tone"], "88.5 TX")
        self.assertEqual(memories.from_dict(entry(tone="023i"), {})["tone"], "023I")
        self.assertEqual(memories.from_dict(entry(mode="USB", tone="88.5"), {})["tone"], "")
        for bad in ("90", "TX", "999N", "abc", "nan"):
            with self.assertRaises(ValueError):
                memories.from_dict(entry(tone=bad), {})

    def test_old_file_takes_the_tone_of_the_note(self):
        with open(memories.PATH, "w", encoding="utf-8") as f:
            json.dump([entry(id="a", note="CTCSS 77.0"), entry(id="b", note="CTCSS 77.0", mode="AM"), entry(id="c")], f)
        self.assertEqual([m["tone"] for m in memories.load()], ["77.0 TX", "", ""])
        memories.update("a", {"tone": ""})      # removed by hand: not taken from the note again
        self.assertEqual(memories.load()[0]["tone"], "")
        self.assertEqual(memories.update("a", {"tone": "88.5"})["tone"], "88.5")
        self.assertEqual(memories.update("a", {"mode": "USB"})["tone"], "")

    def test_csv(self):
        head = "name;frequency_hz;mode;note"
        row = "X;145600000;FM;CTCSS 77.0"
        tone = lambda text: memories.from_dict(memories.parse_csv(text)[0], {})["tone"]
        self.assertEqual(tone(f"{head}\n{row}\n"), "77.0 TX")
        self.assertEqual(tone(f"{head};tone\n{row};88.5\n"), "88.5")
        self.assertEqual(tone(f"{head};tone\n{row};\n"), "")


if __name__ == "__main__":
    unittest.main()
