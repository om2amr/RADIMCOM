"""ATC speech to text: the voice of the airband (AM, 118–137 MHz) as text, with the callsigns of the aircraft in it.

Each transmission (audio between the squelch opening and closing) is transcribed by a local Whisper model fine-tuned on
ATC speech (faster-whisper, on the CPU, no cloud); the text goes to the page (the AD window shows it as a subtitle with
the callsigns coloured). Test 2026-11-26 on BRATISLAVA RADAR 134.475 MHz: a callsign said was matched to an aircraft
seen by ADS-B / FR24 in about 6 of 10 transmissions (data\\poznamky.md).

    on_audio (pcm, squelch) --> segments by the squelch --> queue --> worker: Whisper --> text --> callsigns --> event "atc"

Callsigns: the radio telephony of the airline ("Ryanair", "Speedbird", "German Cargo") + the flight number spelled
("two one zero five", "six whiskey alfa") -> the ICAO callsign as ADS-B sends it (RYR2105, BEL6WA). The telephony of
the airlines comes from OpenFlights (openflights_airlines.dat, https://openflights.org/data, Open Database License),
plus ALIAS for what controllers really say.

The Python packages (faster-whisper, in lib\\whisper by install_atc.py / the setup) and the model (~1.5 GB, downloaded
once into the Hugging Face cache) are optional: without them the ATC key reports what is missing.
"""
import collections
import csv
import json
import os
import queue
import re
import sys
import threading
import time

import numpy as np
from flask import jsonify, request

from paths import data

MODEL = "jacktol/whisper-medium.en-fine-tuned-for-ATC-faster-whisper"
AIR_LO, AIR_HI = 117_975_000, 137_000_000      # the airband voice channels
GAP_S = 0.1               # squelch closed this long: the transmission is over (shorter = the text sooner); DEBUG › ATC-AI › GAP
MIN_S = 1.5               # shorter ones are not transcribed: test 2026-12-01 (150 airband transmissions): those under
                          # 1.5 s were noise / a click of the squelch, no callsign lost, ~8 % less CPU
MAX_S = 30.0              # a longer one is cut (an open squelch would never end)
RATE = 16000              # Whisper wants 16 kHz mono
TARGET_DBFS = -20.0     # the voice for Whisper at this RMS, whatever the volume / AGC of the VFO
SILENCE_PEAK = 1         # as recorder.has_audio: a closed squelch gives exactly 0
HISTORY = 100
THREADS = 8               # CPU threads of the model (of 16; the receivers keep the rest); 8 vs 4: ~20 % faster
AIRLINES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "openflights_airlines.dat")
SETTINGS_FILE = data("atc.json")   # the Whisper settings of SETTINGS › DEBUG › ATC-AI, one for the whole station
PROMPT_MAX = 600                   # characters of the initial prompt / hotwords (Whisper takes ~220 tokens of prompt)
# the text Whisper takes as "heard before": the names and phrases of the area spelled as we want them
# (no airlines since 1.2rc1: the ADS-B prompt gives the ones around, and the prompt is kept short so it stays whole)
DEFAULT_PROMPT = ("Bratislava Radar, Bratislava Tower, Wien Radar, Praha Radar, Budapest Control. Climb flight level three "
                  "four zero, descend, maintain, squawk, contact, direct, good day.")
DEFAULTS = {"beam": 5, "prompt_on": False, "prompt": DEFAULT_PROMPT, "hotwords_on": False, "hotwords": "",
            "fallback": True, "no_ts": False, "gap": GAP_S, "adsb_prompt": True, "threads": THREADS}
CPUS = os.cpu_count() or 4         # THREADS of DEBUG › ATC-AI: 1 … this
# ADS-B prompt (on by default since 1.2rc1: clearly more callsigns found, A/B test of 2026-12-01): the callsigns of the
# aircraft our own ADS-B / ADS-B RECEIVER sees now (adsb.fi when no VFO has any), spoken ("Ryanair four kilo papa"), at
# the end of the initial prompt of each transmission
ADSB_EVERY_S = 15                  # the aircraft are gathered this often (only while ATC and the switch are on)
ADSB_MAX_KM = 300                  # farther ones are not in the prompt
ADSB_MAX_AGE_S = 120               # an aircraft not heard for this long is not either
ADSB_MAX_N = 40                    # at most this many callsigns (the nearest), the prompt is cut at PROMPT_MAX anyway
ADSB_ECHO_N = 3                    # a text with this many callsigns of the prompt in it is Whisper reading the prompt
# Whisper keeps only the last PROMPT_TOK tokens of the initial prompt (faster-whisper: max_length // 2 - 1), so a
# longer one loses its start; the callsigns (nearest first) are put only while the static prompt + they fit, counted in
# tokens of the model (without the model loaded: estimated from the characters)
PROMPT_TOK = 223
ADSB_PROMPT_MAX = 450              # and at most this many characters of callsigns
_ntok = None                       # the token counter of the loaded model (set_tokenizer)


def set_tokenizer(hf_tokenizer):
    """The tokenizer of the loaded model: the prompt is counted as faster-whisper encodes it (" " + text)."""
    global _ntok
    _ntok = (lambda s: len(hf_tokenizer.encode(" " + s.strip()).ids)) if hf_tokenizer is not None else None


def prompt_tokens(s):
    if _ntok is not None:
        try:
            return _ntok(s)
        except Exception:  # noqa: BLE001 - the estimate then
            pass
    return -(-len(s) * 10 // 27)    # ~2.7 characters per token (the spoken callsigns: 2.8, the static prompt: 3.3)
ADSB_KEEP_S = 60                   # an empty gathering keeps the last list this long (then: really nobody around)
GAP_MIN, GAP_MAX = 0.1, 2.0        # the range of GAP in DEBUG › ATC-AI (s)


def _words(s):
    return " ".join(re.findall(r"[a-z0-9]+", s.lower()))


def echo_of_prompt(text, kw, adsb_calls=()):
    """Whisper wrote a piece of the prompt / hotwords on noise (test 27.11.: "climb flight level three four zero" out of
    2 s of noise): the text is dropped. The callsigns of the ADS-B prompt are left out of that test (a pilot saying just
    "Ryanair four kilo papa" is real); a text with ADSB_ECHO_N of them is the prompt read out."""
    w = _words(text)
    src = _words(" ".join(kw.get(k) or "" for k in ("initial_prompt", "hotwords")))
    for c in adsb_calls:
        src = src.replace(_words(c), " ")
    if bool(w) and bool(src.strip()) and w in src:
        return True
    return sum(1 for c in adsb_calls if f" {_words(c)} " in f" {w} ") >= ADSB_ECHO_N


def load_settings():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    return clean_settings(d if isinstance(d, dict) else {})


def clean_settings(d):
    """Only known keys, in their range; the rest from DEFAULTS."""
    s = dict(DEFAULTS)
    try:
        s["beam"] = max(1, min(5, int(d.get("beam", s["beam"]))))
    except (TypeError, ValueError):
        pass
    try:
        s["gap"] = round(max(GAP_MIN, min(GAP_MAX, float(d.get("gap", s["gap"])))), 1)
    except (TypeError, ValueError):
        pass
    try:
        s["threads"] = max(1, min(CPUS, int(d.get("threads", s["threads"]))))
    except (TypeError, ValueError):
        pass
    for k in ("prompt_on", "hotwords_on", "fallback", "no_ts", "adsb_prompt"):
        if k in d:
            s[k] = bool(d[k])
    for k in ("prompt", "hotwords"):
        if isinstance(d.get(k), str):
            s[k] = d[k].strip()[:PROMPT_MAX]
    return s


def save_settings(s):
    tmp = SETTINGS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, indent=2, ensure_ascii=False)
    os.replace(tmp, SETTINGS_FILE)


def adsb_prompt_text(calls, room, static=""):
    """The spoken callsigns as one sentence of at most room characters (the nearest first), only as many as fit after
    the static prompt into PROMPT_TOK tokens (so Whisper keeps the static prompt whole): ("…", [callsigns in it])."""
    out, n = [], 0
    for c in calls:
        if n + len(c) + 2 > room or prompt_tokens(f"{static} {', '.join(out + [c])}.".strip()) > PROMPT_TOK:
            break
        out.append(c)
        n += len(c) + 2
    return (", ".join(out) + "." if out else ""), out


def transcribe_args(s, adsb_calls=()):
    """The keyword arguments of model.transcribe for the settings s, and a short tag of them for the transcript;
    adsb_calls = the spoken callsigns of the aircraft around (ADS-B prompt), nearest first. Returns (kw, tag, the
    callsigns put into the prompt)."""
    kw = {"language": "en", "beam_size": s["beam"], "vad_filter": False, "condition_on_previous_text": False}
    tag = [f"beam {s['beam']}", f"{s['threads']} threads"]
    static = s["prompt"] if s["prompt_on"] and s["prompt"] else ""
    used = []
    if s.get("adsb_prompt") and adsb_calls:
        text, used = adsb_prompt_text(adsb_calls, ADSB_PROMPT_MAX, static)
        if text:
            static = f"{static} {text}".strip()
    if static:
        kw["initial_prompt"] = static
        if s["prompt_on"] and s["prompt"]:
            tag.append("prompt")
    if used:
        tag.append(f"ADS-B prompt {len(used)}")
    if s["hotwords_on"] and s["hotwords"]:
        kw["hotwords"] = s["hotwords"]
        tag.append("hotwords")
    # FALLBACK: one more try at 0.4, not 0.2 … 1.0 (test 2026-12-01, 100 transmissions ≥ 1.5 s: the same callsigns,
    # the worst transmission 232 instead of 435 core·s, ~3 % less CPU on average)
    kw["temperature"] = (0.0, 0.4) if s["fallback"] else 0.0
    if not s["fallback"]:
        tag.append("no fallback")
    if s["no_ts"]:
        kw["without_timestamps"] = True
        tag.append("no timestamps")
    tag.append(f"gap {s['gap']:.1f} s")
    return kw, ", ".join(tag), used

# what controllers and pilots say besides (or instead of) the official telephony
ALIAS = {"BOX": ["german cargo"], "LOT": ["lot"], "CIM": ["cimber"], "RYR": ["ryanair", "ryan air"], "BEL": ["beeline"],
         "WZZ": ["wizz air", "wizzair", "wizz"], "SWR": ["swiss"], "TVS": ["smartwings", "skytravel"], "EZY": ["easy"],
         "GEC": ["lufthansa cargo"], "CSA": ["csa", "czech airlines"], "QTR": ["qatari"], "UAE": ["emirates"],
         "THY": ["turkish"], "AUA": ["austrian"], "DLH": ["lufthansa"], "BAW": ["speedbird"], "EIN": ["shamrock"],
         "KLM": ["klm"], "AFR": ["air france", "airfrans"], "EJU": ["alpine"], "EZS": ["topswiss"], "PGT": ["sunturk"],
         "AEE": ["aegean"], "ROT": ["tarom"], "SXS": ["sunexpress"], "WMT": ["wizz air malta", "wizz go"],
         "WUK": ["wizz go"], "RUK": ["bluejet"], "RYS": ["bluemax"], "LDM": ["lauda europe", "lauda"], "MAY": ["malta air"]}
# words of the phraseology: never taken for the telephony of an airline (some are, nearly: CONTRACT ~ contact)
ATC_WORDS = set("""climb climbing descend descending maintain maintaining flight level contact radar bratislava wien vienna
budapest praha prague heading turn left right direct proceed squawk speed knots runway cleared report roger wilco affirm
negative traffic information and to for the on at is it with via until approach tower ground center centre control
frequency decimal point thousand hundred feet miles nautical good morning day evening bye hello thank thanks you ready
request requesting expect after passing reaching vacating identified standby say again confirm correction cancel resume own
navigation inbound outbound hold holding final ils visual qnh transition altitude above below behind opposite same direction
separation rate minimum maximum or greater less number reduce increase mach due low high when we are on your copy that
this my your of in out off not no yes level flight distance from via route present position time over station
""".split())
WORDS = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "tree": "3", "four": "4", "fower": "4", "five": "5", "fife": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9", "niner": "9",
    "alpha": "A", "alfa": "A", "bravo": "B", "charlie": "C", "delta": "D", "echo": "E", "foxtrot": "F", "golf": "G",
    "hotel": "H", "india": "I", "juliet": "J", "juliett": "J", "kilo": "K", "lima": "L", "mike": "M", "november": "N",
    "oscar": "O", "papa": "P", "quebec": "Q", "romeo": "R", "sierra": "S", "tango": "T", "uniform": "U", "victor": "V",
    "whiskey": "W", "whisky": "W", "x-ray": "X", "xray": "X", "yankee": "Y", "zulu": "Z",
}


def lev(a, b):
    p = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        c = [i]
        for j, y in enumerate(b, 1):
            c.append(min(p[j] + 1, c[j - 1] + 1, p[j - 1] + (x != y)))
        p = c
    return p[-1]


def load_telephony():
    """{telephony (lower case): ICAO designator} from OpenFlights (active airlines win) + ALIAS (wins over both)."""
    tel = {}
    try:
        with open(AIRLINES, encoding="utf-8", newline="") as f:
            rows = list(csv.reader(f))
    except OSError:
        rows = []
    for active in ("N", "Y"):           # the active ones last: they overwrite a dead airline of the same telephony
        for r in rows:
            if len(r) < 8 or r[7] != active:
                continue
            icao, call = r[4].strip().upper(), r[5].strip().lower()
            if re.fullmatch(r"[A-Z]{3}", icao):
                ICAOS.add(icao)
            if re.fullmatch(r"[A-Z]{3}", icao) and call and call != "\\n" and len(call) >= 3 and call not in ATC_WORDS:
                tel[re.sub(r"\s+", " ", call)] = icao
    for icao, names in ALIAS.items():
        for n in names:
            tel[n] = icao
    return tel


ICAOS = set()                      # all ICAO airline designators (a callsign spelled: "foxtrot tango lima five four one")
TEL = load_telephony()
_BY_FIRST = collections.defaultdict(list)          # first letter -> telephonies (for the approximate match)
for _t in TEL:
    _BY_FIRST[_t[0]].append(_t)

# ---------- the ADS-B prompt: callsigns spoken as controllers say them ----------
SAY_TEL = {icao: t for t, icao in TEL.items()}      # ICAO designator -> its telephony (OpenFlights)
SAY_TEL.update({icao: names[0] for icao, names in ALIAS.items()})   # what controllers really say wins
SAY_CHAR = {"0": "zero", "1": "one", "2": "two", "3": "three", "4": "four", "5": "five", "6": "six", "7": "seven",
            "8": "eight", "9": "nine", "A": "alfa", "B": "bravo", "C": "charlie", "D": "delta", "E": "echo",
            "F": "foxtrot", "G": "golf", "H": "hotel", "I": "india", "J": "juliett", "K": "kilo", "L": "lima", "M": "mike",
            "N": "november", "O": "oscar", "P": "papa", "Q": "quebec", "R": "romeo", "S": "sierra", "T": "tango",
            "U": "uniform", "V": "victor", "W": "whiskey", "X": "x-ray", "Y": "yankee", "Z": "zulu"}


def spoken(cs):
    """An ICAO callsign as it is said: RYR4KP -> "Ryanair four kilo papa", OMABC -> "oscar mike alfa bravo charlie";
    "" for what is not a callsign."""
    cs = re.sub(r"[^A-Z0-9]", "", (cs or "").upper())
    if not 2 <= len(cs) <= 8:
        return ""
    m = re.fullmatch(r"([A-Z]{3})(\d[0-9A-Z]{0,4})", cs)
    if m and m.group(1) in SAY_TEL:
        return " ".join([SAY_TEL[m.group(1)].title()] + [SAY_CHAR[c] for c in m.group(2)])
    return " ".join(SAY_CHAR[c] for c in cs)


def near_calls(aircraft, now=None):
    """The spoken callsigns of the aircraft around, nearest first (airborne before those on the ground), each once:
    aircraft = dicts with "flight", "dist_km", "ground", "last" (adsb.py / fr24.py)."""
    now = now or time.time()
    best = {}
    for a in aircraft:
        cs = re.sub(r"[^A-Z0-9]", "", str(a.get("flight") or "").upper())
        d = a.get("dist_km")
        last = a.get("last") or now
        if not cs or (d is not None and d > ADSB_MAX_KM) or now - last > ADSB_MAX_AGE_S:
            continue
        key = (bool(a.get("ground")), d if d is not None else ADSB_MAX_KM)
        if cs not in best or key < best[cs]:
            best[cs] = key
    out = []
    for cs in sorted(best, key=best.get):
        s = spoken(cs)
        if s and s not in out:
            out.append(s)
        if len(out) >= ADSB_MAX_N:
            break
    return out


def tokens(text):
    """[(norm, start, end, is_char)]: digits and the spelling alphabet -> characters (is_char), other words lower case."""
    out = []
    for m in re.finditer(r"[A-Za-z]+(?:-[A-Za-z]+)?|\d+", text):
        w = m.group(0)
        lw = w.lower()
        if w.isdigit():
            out.append((w, m.start(), m.end(), True))
        elif lw in WORDS:
            out.append((WORDS[lw], m.start(), m.end(), True))
        elif len(w) == 1:
            out.append((w.upper(), m.start(), m.end(), True))
        else:
            out.append((lw, m.start(), m.end(), False))
    return out


def _telephony(words):
    """The telephony these words are (exact, or one / two letters off), or None."""
    for cand in (" ".join(words), "".join(words)):
        if cand in TEL:
            return cand, True
    if any(w in ATC_WORDS for w in words):
        return None, False
    s = " ".join(words)
    lim = 1 if len(s) <= 6 else 2
    best = None
    for t in _BY_FIRST.get(s[0], ()):
        if abs(len(t) - len(s)) > lim:
            continue
        d = min(lev(s, t), lev(s.replace(" ", ""), t.replace(" ", "")))
        if d <= lim and (best is None or d < best[1]):
            best = (t, d)
    return (best[0], False) if best else (None, False)


def find_calls(text):
    """The callsigns in a transcript: [{"cs": "RYR2105", "tel": "ryanair", "start", "end" (in text), "exact"}]."""
    tk = tokens(text)
    calls, i = [], 0
    while i < len(tk):
        if tk[i][3]:
            i += 1
            continue
        hit = None
        for k in (3, 2, 1):
            w = tk[i:i + k]
            if len(w) < k or any(t[3] for t in w):
                continue
            j = i + k
            suf, end = "", None
            while j < len(tk) and tk[j][3] and len(suf) < 7:
                suf += tk[j][0]
                end = tk[j][2]
                j += 1
            if not suf or not suf[0].isdigit() or len(suf) > 6:
                continue
            tel, exact = _telephony([t[0] for t in w])
            if tel and (len(suf) >= 2 or exact):
                hit = ({"cs": TEL[tel] + suf, "suf": suf, "tel": tel, "start": tk[i][1], "end": end, "exact": exact}, j)
                if len(suf) < 2:        # "ups three": UPS3 is real, but a lone digit is often not a flight number
                    hit[0]["short"] = True
                break
        if hit:
            calls.append(hit[0])
            i = hit[1]
        else:
            i += 1
    return calls + _numbers(tk, calls)


# a number after these words is a level, heading, frequency…, not a flight number
NUM_BEFORE = set("level heading squawk runway decimal point speed knots qnh contact frequency mach altitude feet miles "
                 "flight wind degrees radial track minutes seconds".split())
NUM_AFTER = set("decimal point feet knots miles degrees thousand hundred nautical minutes".split())


def _numbers(tk, calls):
    """Flight numbers said without a telephony recognised ("four one seven eight"): {"cs": "", "suf", "num": True}.
    Only a page that knows the aircraft around can tell whose they are (atc.js); alone they are not callsigns.
    A designator spelled before the number ("foxtrot tango lima five four one") is the callsign FTL541 (exact when FTL
    is a known airline); two letters only ("foxtrot lima five four one", a letter swallowed) go as "pre" with the
    number, and the page looks for an aircraft with that number whose designator has those letters."""
    taken = [(c["start"], c["end"]) for c in calls]
    out, i = [], 0
    while i < len(tk):
        if not tk[i][3] or (i and tk[i - 1][3]):
            i += 1
            continue
        j, suf = i, ""
        while j < len(tk) and tk[j][3]:
            suf += tk[j][0]
            j += 1
        start, end = tk[i][1], tk[j - 1][2]
        before = tk[i - 1][0] if i else ""
        after = tk[j][0] if j < len(tk) else ""
        sp = re.fullmatch(r"([A-Z]{2,3})(\d[0-9A-Z]{0,4})", suf)
        if sp and before not in NUM_BEFORE and not any(s <= start < e for s, e in taken):
            pre, num = sp.groups()
            if len(pre) == 3:
                out.append({"cs": suf, "suf": num, "tel": "", "start": start, "end": end, "exact": pre in ICAOS,
                            "spelled": True})
            elif len(num) >= 2:
                out.append({"cs": "", "suf": num, "pre": pre, "tel": "", "start": start, "end": end, "exact": False,
                            "num": True})
            i = j
            continue
        if (3 <= len(suf) <= 6 and suf[0].isdigit() and before not in NUM_BEFORE and after not in NUM_AFTER
                and not any(s <= start < e for s, e in taken)):
            out.append({"cs": "", "suf": suf, "tel": "", "start": start, "end": end, "exact": False, "num": True})
        i = j
    return out


def airband(hz):
    return AIR_LO <= (hz or 0) <= AIR_HI


class AtcStt:
    def __init__(self, on_event, on_state):
        self.on_event = on_event          # on_event("atc", {transmission})
        self.on_state = on_state          # on_state() after a change of the state (the status of the VFO)
        self.enabled = False
        self.state = "off"                # off / loading / ready / busy / error
        self.error = ""
        self.model = None
        self.model_threads = THREADS
        self.history = collections.deque(maxlen=HISTORY)
        self.q = queue.Queue(maxsize=8)
        self._buf, self._rate, self._hz, self._t0, self._quiet = [], 0, 0, 0.0, 0.0
        self.next_id = 1
        self.settings = load_settings()
        self._smtime = self._mtime()
        self.local_aircraft = lambda: []   # set_sources: the aircraft of this VFO (its ADS-B, the ADS-B RECEIVER)
        self.peers = []                    # the ports of the other VFOs (their /api/atc/aircraft)
        self.near = []                     # ADS-B prompt: the spoken callsigns around, nearest first
        self._wake = threading.Event()     # gather the aircraft at once (ATC or the switch just turned on)
        self._near_t = 0.0                 # when the last non-empty list came
        self.near_src = ""                 # where self.near came from: "own" (ADS-B / FR24 of a VFO), "adsb.fi" or ""
        self.fallback_aircraft = None
        threading.Thread(target=self._worker, name="atc-stt", daemon=True).start()
        threading.Thread(target=self._near_loop, name="atc-adsb", daemon=True).start()

    def set_sources(self, local_aircraft, peers, fallback=None):
        """app.py: where the aircraft for the ADS-B prompt come from (this VFO, and the other VFOs by their ports);
        fallback (adsb.fi) only when none of them has an aircraft with a callsign."""
        self.local_aircraft, self.peers, self.fallback_aircraft = local_aircraft, list(peers), fallback

    def _near_loop(self):
        """Every ADSB_EVERY_S, only while ATC and the ADS-B prompt are on: the aircraft of all VFOs -> self.near."""
        import urllib.request
        while True:
            self._wake.wait(ADSB_EVERY_S)
            self._wake.clear()
            if not (self.enabled and self._fresh_settings().get("adsb_prompt")):
                self.near, self.near_src = [], ""
                continue
            acs = []
            try:
                acs += self.local_aircraft(own=True)
            except TypeError:
                acs += self.local_aircraft()
            except Exception:
                pass
            for port in self.peers:
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/atc/aircraft", timeout=1.5) as r:
                        acs += json.loads(r.read().decode("utf-8")).get("aircraft") or []
                except Exception:
                    pass                    # that VFO does not run (or has no ADS-B)
            old, old_src = len(self.near), self.near_src
            new = near_calls(acs)
            src = "own" if new else ""
            if new:
                self._own_t = time.time()
            # no ADS-B / FR24 of our own for a while (not only a VFO busy / FR24 reconnecting): adsb.fi
            if not new and self.fallback_aircraft and time.time() - getattr(self, "_own_t", 0) > ADSB_KEEP_S:
                try:
                    new = near_calls(self.fallback_aircraft())
                    src = "adsb.fi" if new else ""
                except Exception:
                    pass                    # no internet / no station location: no prompt of aircraft
            if new or time.time() - self._near_t > ADSB_KEEP_S:
                self.near, self.near_src = new, src   # one empty gathering (a VFO busy, FR24 reconnecting) keeps the last list
            if new:
                self._near_t = time.time()
            elif time.time() - self._near_t < ADSB_KEEP_S:
                threading.Timer(3, self._wake.set).start()    # lost just now: try again soon, not after 15 s
            if len(self.near) != old or self.near_src != old_src:
                self._notify()

    @staticmethod
    def _mtime():
        try:
            return os.path.getmtime(SETTINGS_FILE)
        except OSError:
            return 0.0

    def set_settings(self, d):
        """New Whisper settings from the page: kept in data\\atc.json (the other VFOs read it at their next transcript)."""
        self.settings = clean_settings({**self.settings, **d})
        try:
            save_settings(self.settings)
        except OSError:
            pass
        self._smtime = self._mtime()
        self._wake.set()
        self._notify()                     # the ADS-B prompt switch of the page
        return self.settings

    def _fresh_settings(self):
        """Another VFO may have changed the file: read it again when its time changed (one stat per transcript)."""
        m = self._mtime()
        if m != self._smtime:
            self._smtime, self.settings = m, load_settings()
        return self.settings

    def status(self):
        return {"atc": self.enabled, "atc_state": self.state, "atc_error": self.error,
                "atc_adsb": bool(self.settings.get("adsb_prompt")), "atc_adsb_n": len(self.near),
                "atc_adsb_src": self.near_src}

    def _notify(self):
        """The new state to the browsers; at the start of app.py (enable from the config) state() may not work yet."""
        try:
            self.on_state()
        except Exception:
            pass

    def set_enabled(self, on):
        self.enabled = bool(on)
        self._buf = []
        self._wake.set()
        if on and self.model is None and self.state != "loading":
            self.state, self.error = "loading", ""
            threading.Thread(target=self._load, name="atc-model", daemon=True).start()
        elif not on:
            self.state = "off" if self.model is None else "ready"
        self._notify()

    def _load(self):
        # install_atc.py (the setup's optional task) puts faster-whisper into lib\whisper; appended, so that numpy & co.
        # of RADIMCOM's own Python stay first. A development copy may have it in its .venv instead.
        lib = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib", "whisper")
        if os.path.isdir(lib) and lib not in sys.path:
            sys.path.append(lib)
        try:
            from faster_whisper import WhisperModel
        except ImportError:
            self.state, self.error = "error", "faster-whisper is not installed: run install_atc.bat in the RADIMCOM folder"
            self._notify()
            return
        n = self._fresh_settings()["threads"]   # THREADS of DEBUG › ATC-AI (CTranslate2 takes it only at the start)
        try:
            try:      # from the cache, without asking the internet
                m = WhisperModel(MODEL, device="cpu", compute_type="int8", cpu_threads=n, local_files_only=True)
            except Exception:
                m = WhisperModel(MODEL, device="cpu", compute_type="int8", cpu_threads=n)   # first time: ~1.5 GB
            self.model, self.model_threads = m, n
            set_tokenizer(getattr(m, "hf_tokenizer", None))    # the ADS-B prompt counted in its tokens
            self.state, self.error = "ready", ""
        except Exception as e:
            self.state, self.error = "error", f"model: {e}"
        self._notify()

    # ---------- audio of the VFO ----------

    def feed(self, audio, env, rate, hz, mode):
        """Every block of the demodulated voice of the VFO (sdr.Receiver.on_voice: float, before LPF / HPF and the
        volume), env = the squelch gain over the block (None = open): collected while the squelch is open."""
        if not self.enabled:
            return
        if mode != "AM" or not airband(hz):
            self._buf = []
            return
        x = audio.mean(axis=1) if audio.ndim == 2 else audio
        if env is not None:
            x = x * env[:len(x)] if len(env) >= len(x) else x * np.pad(env, (0, len(x) - len(env)), mode="edge")
        x = x.astype(np.float32)
        loud = x.size > 0 and float(np.abs(x).max()) > SILENCE_PEAK / 32768.0
        now = time.time()
        if loud:
            if not self._buf:
                self._t0, self._rate, self._hz = now, rate, hz
            self._buf.append(x)
            self._quiet = 0.0
            if sum(len(b) for b in self._buf) / rate >= MAX_S:
                self._flush()
        elif self._buf:
            self._quiet += x.size / rate
            self._buf.append(x)            # the short pauses inside stay
            if self._quiet >= self.settings["gap"]:     # GAP of DEBUG › ATC-AI (GAP_S by default)
                self._flush()

    def _flush(self):
        buf, self._buf = self._buf, []
        secs = sum(len(b) for b in buf) / self._rate - self._quiet
        if secs < MIN_S:
            return
        seg = (np.concatenate(buf), self._rate, self._hz, self._t0, secs)
        try:
            self.q.put_nowait(seg)
        except queue.Full:                 # the CPU does not keep up: the oldest one goes
            try:
                self.q.get_nowait()
                self.q.put_nowait(seg)
            except queue.Empty:
                pass

    @staticmethod
    def _level(x):
        """(peak, rms) dBFS of the voice (the open squelch only)."""
        v = x[x != 0]
        if not v.size:
            return -120.0, -120.0
        return (round(20 * float(np.log10(max(float(np.abs(v).max()), 1e-6))), 1),
                round(10 * float(np.log10(max(float(np.mean(v * v)), 1e-12))), 1))

    @staticmethod
    def _to16k(x, rate):
        """16 kHz mono, its RMS at TARGET_DBFS (the level of the VFO does not matter; peaks limited)."""
        x = np.asarray(x, np.float32)
        n = max(1, int(round(rate / RATE)))
        if n > 1:                          # a short average against aliasing (the AM audio is only a few kHz wide)
            x = np.convolve(x, np.ones(n, np.float32) / n, mode="same")
        t_out = np.arange(int(len(x) * RATE / rate)) * (rate / RATE)
        y = np.interp(t_out, np.arange(len(x)), x).astype(np.float32)
        on = y != 0
        if on.any():
            y[on] -= float(np.mean(y[on]))           # DC of the AM demodulator
            rms = float(np.sqrt(np.mean(y[on] ** 2)))
            if rms > 1e-6:
                y *= 10 ** (TARGET_DBFS / 20) / rms
            y = np.tanh(y * 1.2) / np.tanh(1.2)       # soft limit of the peaks, no hard clipping
        return y.astype(np.float32)

    def _worker(self):
        while True:
            pcm, rate, hz, t0, secs = self.q.get()
            lvl = self._level(pcm)             # the level from the VFO (before the normalisation), in the history
            if self.model is None or not self.enabled:
                continue
            if self._fresh_settings()["threads"] != self.model_threads:   # THREADS changed: the model again (a few s)
                self.state = "loading"
                self.model = None                  # the old one freed first (not two in the memory)
                self._notify()
                self._load()
                if self.model is None:
                    continue
            self.state = "busy"
            self._notify()                     # the ATC key blinks while transcribing
            t1 = time.time()
            kw, opt, used = transcribe_args(self._fresh_settings(), self.near)
            try:
                segs, _ = self.model.transcribe(self._to16k(pcm, rate), **kw)
                text = " ".join(s.text.strip() for s in segs).strip()
            except Exception as e:
                self.state, self.error = "error", f"transcription: {e}"
                self._notify()
                continue
            self.state = "ready"
            self._notify()
            if not text or echo_of_prompt(text, kw, used):
                continue
            d = {"id": self.next_id, "t": round(t0, 1), "hz": hz, "dur": round(secs, 1), "cpu": round(time.time() - t1, 1),
                 "peak": lvl[0], "rms": lvl[1], "text": text, "calls": find_calls(text), "opt": opt,
                 "prompt": kw.get("initial_prompt", ""), "hotwords": kw.get("hotwords", "")}   # exactly what Whisper got
            self.next_id += 1
            self.history.append(d)
            self.on_event("atc", d)


def log_line(d):
    """One transmission for the daily log (data\\logs\\atc): frequency, length, level | the text -> the callsigns."""
    calls = ", ".join(c["cs"] for c in d.get("calls") or [] if c.get("cs")) or "-"
    return f"{d['hz'] / 1e6:.3f} MHz {d['dur']:.1f} s {d['rms']:.0f} dBFS | {d['text']} -> {calls}"


def register(app, stt, on_change):
    @app.route("/api/atc", methods=["GET"])
    def api_atc():
        s = stt._fresh_settings()
        kw, opt, used = transcribe_args(s, list(stt.near))     # what the next transmission would get now
        return jsonify(dict(stt.status(), history=list(stt.history), settings=s, defaults=DEFAULTS, cpus=CPUS,
                            adsb_calls=list(stt.near), next={"prompt": kw.get("initial_prompt", ""),
                                                             "hotwords": kw.get("hotwords", ""), "opt": opt,
                                                             "adsb_n": len(used), "t": round(time.time(), 1)}))

    @app.route("/api/atc/aircraft", methods=["GET"])
    def api_atc_aircraft():
        """The aircraft of this VFO (its ADS-B, the ADS-B RECEIVER) for the ADS-B prompt of the VFO running ATC."""
        try:
            acs = stt.local_aircraft()
        except Exception:
            acs = []
        keep = ("flight", "dist_km", "ground", "last")
        return jsonify({"aircraft": [{k: a.get(k) for k in keep} for a in acs if a.get("flight")]})

    @app.route("/api/atc", methods=["POST"])
    def api_atc_set():
        """{"on": bool}: ATC speech to text of this VFO on / off (kept in its config);
        {"settings": {...}}: the Whisper settings (DEBUG › ATC-AI, data\\atc.json)."""
        body = request.get_json(force=True) or {}
        if isinstance(body.get("settings"), dict):
            return jsonify(dict(stt.status(), settings=stt.set_settings(body["settings"])))
        on = bool(body.get("on"))
        stt.set_enabled(on)
        on_change(on)
        return jsonify(stt.status())
