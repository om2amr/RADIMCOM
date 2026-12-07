"""RADIMCOM mobile (mobile.py): the shared feed cuts the waterfall rows and makes one mono MP3 stream of the audio."""

import base64
import json
import os
import sys
import threading
import time
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import mobile  # noqa: E402


class FakeHub:
    def __init__(self):
        self.lock = threading.Lock()
        self.events, self.audio = [], []

    def put(self, lst, item):
        for q in list(lst):
            q.put_nowait(item)


def state(mode="NFM", rate=32000.0):
    return {"status": "running", "tune_hz": 145_500_000, "center_hz": 145_000_000, "mode": mode,
            "bandwidth": {mode: 12500}, "squelch": -120.0, "smeter": -90.0, "audio_rate": rate, "zoom": 2,
            "lots": list(range(100))}


def mp3_header(b):
    """(bitrate kbit/s, sample rate) of the MPEG-1 Layer III frame at the start of b."""
    assert b[:2] in (b"\xff\xfb", b"\xff\xfa"), b[:4]
    kbps = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320][b[2] >> 4]
    return kbps, [44100, 48000, 32000][(b[2] >> 2) & 3]


class MobileFeedTest(unittest.TestCase):
    def setUp(self):
        self.hub = FakeHub()
        self.st = state()
        self.feed = mobile.MobileFeed(self.hub, lambda: self.st)

    def join_audio(self):
        return self.feed._join(self.feed.mp3_clients, self.feed.au_tap, self.hub.audio, 1000)

    def test_taps_only_while_clients(self):
        q = self.feed._join(self.feed.ev_clients, self.feed.ev_tap, self.hub.events, 10)
        self.assertEqual(self.hub.events, [self.feed.ev_tap])
        self.feed._leave(self.feed.ev_clients, self.feed.ev_tap, self.hub.events, q)
        self.assertEqual(self.hub.events, [])

    def test_status_is_compact(self):
        s = self.feed.status()
        self.assertEqual(s["bandwidth"], 12500)
        self.assertNotIn("lots", s)
        self.assertNotIn("audio_rate", s)

    def test_waterfall_rows_cut(self):
        q = self.feed._join(self.feed.ev_clients, self.feed.ev_tap, self.hub.events, 10)
        rows = np.full((3, 2048), 10, np.uint8)
        rows[1, 1000] = 200                     # a narrow carrier in one row stays (max)
        d = {"c": 1e6, "span": 2e5, "n": 3, "row": base64.b64encode(rows.tobytes()).decode()}
        self.feed.row_t = 0.0
        self.hub.put(self.hub.events, ("wf", json.dumps(d)))
        kind, msg = q.get_nowait()
        self.assertEqual(kind, "wf")
        out = np.frombuffer(base64.b64decode(json.loads(msg)["row"]), np.uint8)
        self.assertEqual(out.size, mobile.BINS)
        self.assertEqual(out[1000 * mobile.BINS // 2048], 200)
        self.assertEqual(int(out.min()), 10)
        # the next row inside ROW_S is held back
        self.hub.put(self.hub.events, ("wf", json.dumps(d)))
        self.assertTrue(q.empty())

    def test_audio_mono_decimated(self):
        got = []
        self.feed.mp3.encode = lambda rate, x: got.append((rate, x.copy())) or b""
        self.join_audio()
        n = 4096
        t = np.arange(n * 4) / 32000.0
        tone = 0.5 * np.sin(2 * np.pi * 1000 * t)
        pcm = (np.repeat(tone[:, None], 2, axis=1) * 32767).astype("<i2")
        for i in range(4):
            self.hub.put(self.hub.audio, pcm[i * n:(i + 1) * n].tobytes())
        self.assertEqual({r for r, _ in got}, {16000})
        x = np.concatenate([x for _, x in got])
        self.assertEqual(x.size, 4 * n // 2)
        x = x[200:]                               # past the filter start
        self.assertAlmostEqual(float(np.max(np.abs(x))), 0.5, delta=0.02)
        spec = np.abs(np.fft.rfft(x * np.hanning(x.size)))
        self.assertAlmostEqual(np.argmax(spec) * 16000 / x.size, 1000, delta=20)

    def test_mp3_stream_backlog_and_tap(self):
        q = self.join_audio()
        self.assertEqual(self.hub.audio, [self.feed.au_tap])
        pcm = (np.random.randn(8192, 2) * 3000).astype("<i2").tobytes()   # 256 ms at 32 kHz
        t0 = time.perf_counter()
        for _ in range(40):                                       # about 10 s of audio
            self.hub.put(self.hub.audio, pcm)
        per_s = (time.perf_counter() - t0) / (40 * 0.256)
        got = b""
        while not q.empty():
            got += q.get_nowait()
        self.assertGreater(len(got), mobile.MP3_KBPS * 1000 / 8 * 9)       # ~320 kbit/s for ~10 s
        back = self.feed.mp3.backlog()
        self.assertEqual(mp3_header(back), (mobile.MP3_KBPS, mobile.MP3_RATE))   # starts on a frame
        self.assertGreater(len(back), 32768)                      # more than Chrome's first block: it starts at once
        self.assertLess(len(back), mobile.MP3_BACK_BYTES + 12000)            # + at most one block (256 ms here)
        self.assertLess(per_s, 0.03)                              # under 3 % of one core
        self.feed._leave(self.feed.mp3_clients, self.feed.au_tap, self.hub.audio, q)
        self.assertEqual(self.hub.audio, [])
        print(f"\n  mobile audio (MP3 {mobile.MP3_KBPS} kbit/s, {mobile.MP3_RATE} Hz): {per_s * 100:.2f} % of one core")

    def test_wfm_goes_on_in_the_same_stream(self):
        self.join_audio()
        pcm = (np.random.randn(8192, 2) * 3000).astype("<i2").tobytes()
        for _ in range(20):
            self.hub.put(self.hub.audio, pcm)
        self.st = state("WFM", 32000.0)                           # the audio rate of the page changes: 16 -> 32 kHz
        self.assertEqual(self.feed.out_rate(), 32000)
        for _ in range(20):
            self.hub.put(self.hub.audio, pcm)
        self.assertEqual(self.feed.mp3.rate, 32000)
        self.assertEqual(mp3_header(self.feed.mp3.backlog()), (mobile.MP3_KBPS, mobile.MP3_RATE))


if __name__ == "__main__":
    unittest.main()
