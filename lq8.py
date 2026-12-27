"""LQ8 messages: text <-> the 77 bits of a transmission. LQ8 (Luis Quesada HB9IPH, https://lq8.org) is FT8's signal (79
symbols, 8-GFSK, LDPC(174,91), CRC-14, 15 s slots) with another Costas array and other message types, so ft8.py receives
it and ft8tx.py sends it; only the packing here and the QSO sequence (lq8qso.py) differ. A contact takes 4 transmissions:

    CQ OM0ABC JN88 / OM0ABC OK1ABC JN79 -05 / OK1ABC OM0ABC R+02 / OM0ABC OK1ABC 73

A port of lq_lib (https://github.com/lquesada/lq_lib, MIT License, Copyright (c) 2026 Luis Quesada): huffman.cpp,
callsign*.cpp, hash.cpp, locator.cpp, modifier.cpp, rst.cpp, varicode.cpp, message.cpp, easy.cpp. Checked against its
golden vectors in tests/test_lq8.py. This module imports nothing of RADIMCOM.

Hashed calls: a nonstandard (or /P) partner goes as a hash; `learn` keeps the calls heard so that they are shown in
full, one not known is shown as <...>. MULTI-REPORT+73 (one transmission confirming two stations) is received
(`directed` picks out our part), not sent.

Cost: a few µs per message, up to KNOWN_MAX calls in memory (~1 MB)."""
# lq_lib's licence, for the parts ported from it:
#
# MIT License
#
# Copyright (c) 2026 Luis Quesada (HB9IPH)
#
# Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
# documentation files (the "Software"), to deal in the Software without restriction, including without limitation the
# rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit
# persons to whom the Software is furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all copies or substantial portions of the
# Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE
# WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
# COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
# OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
import re
import threading

COSTAS = (2, 5, 6, 1, 3, 0, 4)       # FT8: 3 1 4 0 6 5 2
FREQS = (7084000, 10146000, 14084000, 18106000, 21084000, 24925000, 28084000)   # lq8.org, "experimental" (2026-12)
RST_MIN, RST_MAX = -26, 5            # 5-bit report
KNOWN_MAX = 5000

# message types -> prefix code
CQ_STD, CQ_GRID, CQ_MOD, CQ_LONG = "0000000000", "0000000001", "00000001", "0000001"
CALL_STD, CALL_SUF, CALL_NONSTD = "1", "0100", "001"
REP_STD, M73_STD, M73_NONSTD = "0000000010", "0000000011", "0001"
MULTI_REP, MULTI_73, FREE = "011", "00000111", "0101"
_TYPES = (CQ_STD, CQ_GRID, CQ_MOD, CQ_LONG, CALL_STD, CALL_SUF, CALL_NONSTD, REP_STD, M73_STD, M73_NONSTD, MULTI_REP,
          MULTI_73, FREE)            # prefix-free; the reserved 00001, 0000010, 00000110 are not decoded

_B38 = " ABCDEFGHIJKLMNOPQRSTUVWXYZ/0123456789"
_B32 = " ABCDEFGHIJKLMNOPQRSTUVWXYZ01234"
_A37 = " 0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_A27 = " ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_WSJT = " 0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ/"
_TOKENS = {"DE": 262177560, "QRZ": 262177561, "CQ": 262177562}
_NO_GRID = 32400

STD_RE = re.compile(r"^[A-Z0-9]{1,2}[0-9][A-Z]{1,3}$")
# prefixes that exist: a letter (not Q), letter + letter / digit, digit 2-9 + letter
_PLAUSIBLE_RE = re.compile(r"^(?:[A-PR-Z][A-Z0-9]?|[2-9][A-Z])[0-9][A-Z]{1,3}$")
NONSTD_RE = re.compile(r"^(?=.*\d)(?=.*[A-Z])[A-Z0-9][A-Z0-9/]{1,11}[A-Z0-9]$")
GRID_RE = re.compile(r"^[A-R]{2}[0-9]{2}$")
REP_RE = re.compile(r"^(R?)([+-][0-9]{2})$")
MOD_RE = re.compile(r"^(?:[0-9]{3}|[A-Z0-4]{1,4})$")

# free text: (character, code, bits)
_VARICODE = (
    "  1 3|E 2 3|T 6 4|A 7 4|O 8 4|N 9 4|I 10 4|S 11 4|R 12 4|H 13 4|D 28 5|L 29 5|C 30 5|U 62 6|M 63 6|F 4 6|W 5 6|P 6 6|"
    "G 7 6|Y 2 6|B 3 6|V 2 7|K 6 8|\x01 7 8|X 4 9|J 10 10|1 11 10|Q 12 10|! 13 10|? 14 10|Z 15 10|, 8 11|. 9 11|0 10 11|"
    "2 11 11|8 12 11|3 13 11|4 14 11|5 15 11|9 4 11|6 5 11|7 12 12|\" 13 12|- 14 12|' 15 12|_ 4 12|; 5 12|: 6 12|= 14 13|"
    "( 15 13|) 4 13|# 5 13|* 6 13|[ 14 14|] 15 14|/ 10 15|$ 22 16|+ 23 16|\n 24 16|% 25 16|& 26 16|< 27 16|> 56 17|"
    "@ 57 17|\\ 58 17|^ 59 17|` 60 17|{ 61 17|} 62 17|~ 63 17|\xa1 16 17|\xbf 17 17|\xc0 18 17|\xc1 19 17|\xc2 20 17|"
    "\xc3 21 17|\xc4 22 17|\xc5 23 17|\xc6 24 17|\xc7 25 17|\xc8 26 17|\xc9 27 17|\xca 28 17|\xcb 29 17|\xcc 30 17|"
    "\xcd 31 17|\xce 8 17|\xcf 9 17|\xd0 10 17|\xd1 11 17|\xd2 12 17|\xd3 13 17|\xd4 14 17|\xd5 15 17|\xd6 4 17|"
    "\xd8 5 17|\xd9 6 17|\xda 7 17|\xdb 2 17|\xdc 3 17|\xdd 1 17|\xde 1 18|\x04 0 18")
_ENC = {e[0]: format(int(e[2:].split()[0]), f"0{e[2:].split()[1]}b") for e in _VARICODE.split("|")}
_ENC["|"] = format(4, "014b")        # the separator above
_DEC = {code: ch for ch, code in _ENC.items()}
_EOM, _FILL = "\x01", "\x04"


# ---------- hashes ----------

def hash24(call):
    """CRC-24/Q of the callsign (the 20-bit hash is hash24 >> 4)."""
    crc = 0
    for ch in call:
        crc ^= ord(ch) << 16
        for _ in range(8):
            crc = ((crc << 1) ^ (0x864CFB if crc & 0x800000 else 0)) & 0xFFFFFF
    return crc


def hash16(call):
    """WSJT-X's callsign hash with 16 bits (the sender of a MULTI message)."""
    n = 0
    for ch in (call + " " * 11)[:11]:
        n = 38 * n + _WSJT.index(ch)
    return ((47055833459 * n) & ((1 << 64) - 1)) >> 48


_lock = threading.Lock()
_known = {}                          # call -> None, the oldest first
_h24, _h20, _h16 = {}, {}, {}        # hash -> call (the newest one heard with it)
_partner = [""]


def learn(call, partner=False):
    """A call heard (or ours): a message with its hash is shown with it. partner: the station of our QSO, it wins over
    another call with the same 16-bit hash."""
    if not NONSTD_RE.match(call):
        return
    with _lock:
        if partner:
            _partner[0] = call
        _known.pop(call, None)
        _known[call] = None
        h = hash24(call)
        _h24[h] = _h20[h >> 4] = _h16[hash16(call)] = call
        if len(_known) > KNOWN_MAX:
            for old in list(_known)[:KNOWN_MAX // 5]:
                del _known[old]
                h = hash24(old)
                for d, k in ((_h24, h), (_h20, h >> 4), (_h16, hash16(old))):
                    if d.get(k) == old:
                        del d[k]


def _call16(h):
    p = _partner[0]
    return p if p and hash16(p) == h else _h16.get(h)


# ---------- fields ----------

def bare(call):
    return call[1:-1] if call.startswith("<") and call.endswith(">") else call


def _split(call):
    """(call without /P, 1 when it had /P)."""
    return (call[:-2], 1) if call.endswith("/P") else (call, 0)


def is_std(call):
    """A standard callsign, also with /P: sent in 28 (+1) bits."""
    return STD_RE.match(_split(call)[0]) is not None


def _bits(v, n):
    return format(v, f"0{n}b")


def _pack28(call):
    if call in _TOKENS:
        return _bits(_TOKENS[call], 28)
    c = call if call[-1].isalpha() and len(call) > 2 and call[2].isdigit() else " " + call
    c = c.ljust(6)
    n = _A37.index(c[0]) * 36 + _A37.index(c[1]) - 1
    n = n * 10 + int(c[2])
    for ch in c[3:6]:
        n = n * 27 + _A27.index(ch)
    return _bits(n, 28)


def _unpack28(n):
    for k, v in _TOKENS.items():
        if n == v:
            return k
    if n > 262177559:
        return None
    s = ""
    for _ in range(3):
        n, r = divmod(n, 27)
        s = _A27[r] + s
    n, d = divmod(n, 10)
    c1, c2 = divmod(n, 36)
    if s[0] == " " or c1 > 36:
        return None
    return f"{_A37[c1]}{_A37[c2 + 1]}{d}{s}".replace(" ", "")


def _pack38(call, chars):
    n = 0
    for ch in call.ljust(chars):
        n = n * 38 + _B38.index(ch)
    return _bits(n, 48 if chars == 9 else 69)


def _unpack38(n, chars):
    s = ""
    for _ in range(chars):
        n, r = divmod(n, 38)
        s = _B38[r] + s
    s = s.rstrip()
    return None if n or not NONSTD_RE.match(s) else s


def _pack_grid(g):
    if not g:
        return _bits(_NO_GRID, 15)
    return _bits((ord(g[0]) - 65) * 1800 + (ord(g[1]) - 65) * 100 + int(g[2:]), 15)


def _unpack_grid(n):
    if n == _NO_GRID:
        return ""
    if n > _NO_GRID:
        return None
    lon, r = divmod(n, 1800)
    return f"{chr(65 + lon)}{chr(65 + r // 100)}{r % 100:02d}"


def _pack_mod(m):
    if not m:
        return _bits(0, 20)
    if m.isdigit() and len(m) == 3:
        return _bits(int(m) + 1, 20)
    n = 0
    for ch in m.ljust(4):
        n = n * 32 + _B32.index(ch)
    return _bits(1000 + n, 20)


def _unpack_mod(n):
    if n == 0:
        return ""
    if n <= 1000:
        return f"{n - 1:03d}"
    n -= 1000
    if n >= 1 << 20:
        return None
    m = "".join(_B32[(n >> s) & 31] for s in (15, 10, 5, 0)).rstrip()
    return m if m and " " not in m else None


def _pack_rst(rep):
    return _bits(max(RST_MIN, min(RST_MAX, int(rep))) - RST_MIN, 5)


def _rst(n):
    return f"{n + RST_MIN:+03d}"


# ---------- text -> bits ----------

def pack(text):
    """A message -> its 77-bit integer. ValueError says why it cannot be sent. Structured messages: "CQ [MOD] CALL
    [GRID]", "TO FROM [GRID] -05", "TO FROM R-05", "TO FROM 73"; the type is chosen as lq_lib's make_* do. A text that
    starts neither with CQ nor with two callsigns goes as free text (about 17 characters)."""
    t = [bare(w) for w in text.upper().split()]
    if not t:
        raise ValueError("empty message")
    is_call = lambda c: is_std(c) or bool(NONSTD_RE.match(c))  # noqa: E731
    if t[0] == "CQ":
        b = _pack_cq(t[1:], is_call)
    elif len(t) >= 2 and is_call(t[0]) and is_call(t[1]):
        b = _pack_directed(t[0], t[1], t[2:])
    else:
        b = _pack_free(" ".join(t))
    return int(b.ljust(77, "0"), 2)


def _pack_cq(w, is_call):
    grid = w.pop() if len(w) >= 2 and GRID_RE.match(w[-1]) else ""
    mod = w.pop(0) if len(w) == 2 else ""
    if len(w) != 1 or not is_call(w[0]):
        raise ValueError("CQ goes with a callsign and a grid: CQ OM0ABC JN88, CQ DX OM0ABC JN88")
    if mod and not MOD_RE.match(mod):
        raise ValueError(f"CQ {mod}: 1-4 letters (or digits 0-4), or 3 digits")
    base, p = _split(w[0])
    if is_std(base):
        return CQ_STD + _pack28(base) + str(p) + _pack_mod(mod) + _pack_grid(grid)
    if grid and len(base) <= 9:
        return CQ_GRID + _pack38(base, 9) + str(p) + _pack_grid(grid)
    if mod and len(base) <= 9:
        return CQ_MOD + _pack38(base, 9) + str(p) + _pack_mod(mod)
    if len(base) > 13:
        raise ValueError(f"{base} is too long (13 characters)")
    return CQ_LONG + _pack38(base, 13) + str(p)


def _pack_directed(to, me, rest):
    grid = rest.pop(0) if len(rest) == 2 and GRID_RE.match(rest[0]) else ""
    m = REP_RE.match(rest[0]) if len(rest) == 1 else None
    if not (m or rest == ["73"]) or (grid and (m is None or m[1])):
        raise ValueError("two callsigns and: GRID -05 (the call), R-05 (the answer) or 73")
    (to_b, to_p), (me_b, me_p) = _split(to), _split(me)
    std_to, std_me = is_std(to), is_std(me)
    if m and not m[1]:                                         # the call: grid + report
        if std_me and std_to and not to_p and not me_p:
            return CALL_STD + _pack28(to_b) + _pack28(me_b) + _pack_grid(grid) + _pack_rst(m[2])
        if std_me:
            return CALL_SUF + _bits(hash24(to), 24) + _pack28(me_b) + str(me_p) + _pack_grid(grid) + _pack_rst(m[2])
        if len(me_b) > 9:
            raise ValueError(f"{me_b} is too long to call a station (9 characters)")
        return CALL_NONSTD + _bits(hash24(to) >> 4, 20) + _pack38(me_b, 9) + str(me_p) + _pack_rst(m[2])
    if std_to and std_me:
        calls = _pack28(to_b) + str(to_p) + _pack28(me_b) + str(me_p)
        return REP_STD + calls + _pack_rst(m[2]) if m else M73_STD + calls
    if m:
        one = _bits(hash24(to), 24) + _pack_rst(m[2])
        return MULTI_REP + _bits(hash16(me), 16) + one + one
    if len(me_b) <= 9:
        return M73_NONSTD + _bits(hash24(to), 24) + _pack38(me_b, 9) + str(me_p)
    return MULTI_73 + _bits(hash16(me), 16) + 2 * _bits(hash24(to), 24)


def _pack_free(text):
    bad = [ch for ch in text if ch not in _ENC or ch in (_EOM, _FILL)]
    if bad:
        raise ValueError(f"'{bad[0]}' cannot be sent")
    b = "".join(_ENC[ch] for ch in text)
    if len(b) > 73:
        raise ValueError("the text is too long (about 17 characters)")
    return FREE + b + (_ENC[_EOM] if len(b) <= 65 else "")


# ---------- bits -> text ----------

def unpack(n, weak=False, keep=None):
    """The 77-bit integer -> the message as a tuple of words, a free text as a tuple of one string; None when it is no
    valid message. weak: from a decoder step that finds false messages in noise (OSD, GOOD91): no free text, and a message of
    the types with a short prefix only when a station in it is known (heard before, or ours). keep: its calls are
    remembered as known (by default when not weak)."""
    b = _bits(n, 77)
    typ = next((t for t in _TYPES if b.startswith(t)), None)
    if typ is None:
        return None
    pos = [len(typ)]

    def take(k):
        v = int(b[pos[0]:pos[0] + k], 2)
        pos[0] += k
        return v

    def std():
        c = _unpack28(take(28))
        return c if c and (c in _TOKENS or _PLAUSIBLE_RE.match(c)) else None

    def with_p(c):
        p = take(1)
        return c and c + "/P" * p

    def hashed(c):
        return f"<{c}>" if c else "<...>"

    if typ == FREE:
        text = _unpack_free(b[4:])
        return (text,) if text.strip() and not weak else None
    if typ in (CQ_STD, CQ_GRID, CQ_MOD, CQ_LONG):
        call = with_p(std() if typ == CQ_STD else _unpack38(take(48), 9) if typ != CQ_LONG else _unpack38(take(69), 13))
        mod = _unpack_mod(take(20)) if typ in (CQ_STD, CQ_MOD) else ""
        grid = _unpack_grid(take(15)) if typ in (CQ_STD, CQ_GRID) else ""
        out = None if None in (call, mod, grid) or call in _TOKENS else ("CQ", mod, call, grid)
        names = [call]
    elif typ == CALL_STD:
        to, me, grid, rep = std(), std(), _unpack_grid(take(15)), _rst(take(5))
        out, names = (None if None in (to, me, grid) or me in _TOKENS else (to, me, grid, rep)), [to, me]
        if weak and to not in _known and me not in _known:      # 1 bit of type: nearly any 77 bits look like a call
            return None
    elif typ in (CALL_SUF, CALL_NONSTD, M73_NONSTD):
        to = _h20.get(take(20)) if typ == CALL_NONSTD else _h24.get(take(24))
        me = with_p(std() if typ == CALL_SUF else _unpack38(take(48), 9))
        if to and me and is_std(me) and is_std(to):
            # two standard calls would have gone in the type without a hash: the hash is another station's
            if (typ == CALL_SUF and not to.endswith("/P") and not me.endswith("/P")) or typ == M73_NONSTD:
                to = None
        grid = _unpack_grid(take(15)) if typ == CALL_SUF else ""
        end = "73" if typ == M73_NONSTD else _rst(take(5))
        out, names = (None if None in (me, grid) or me in _TOKENS else (hashed(to), me, grid, end)), [me]
        if weak and not to:
            return None
    elif typ in (REP_STD, M73_STD):
        to = with_p(std())
        me = with_p(std())
        end = "73" if typ == M73_STD else "R" + _rst(take(5))
        out, names = (None if None in (to, me) or me in _TOKENS else (to, me, end)), [to, me]
    else:                                                      # MULTI: up to two stations, then the sender
        me, seen, words = _call16(take(16)), [], []
        for _ in range(2):
            h = take(24)
            rep = "R" + _rst(take(5)) if typ == MULTI_REP else ""
            if h and (h, rep) not in seen:
                seen.append((h, rep))
                words += [hashed(_h24.get(h)), rep]
        if weak and (not me or "<...>" in words):
            return None
        out, names = (*words, hashed(me), "73" if typ == MULTI_73 else ""), []
    if out is None or (typ in (CQ_STD, CQ_GRID, REP_STD, M73_STD, MULTI_73) and int(b[pos[0]:] or "0", 2)):
        return None                                            # the unused bits are zero
    if not weak if keep is None else keep:
        for c in names:
            if c not in _TOKENS:
                learn(c)
    return tuple(w for w in out if w)


def _unpack_free(b):
    out, code = "", ""
    for bit in b:
        code += bit
        ch = _DEC.get(code)
        if ch is not None:
            if ch in (_EOM, _FILL):
                break
            out += " " if ch == "\n" else ch
            code = ""
    return out


# ---------- reading a message ----------

def sender_of(words):
    """(callsign of the transmitting station, its grid or None) of the words of `unpack`, or (None, None)."""
    if len(words) < 2:
        return None, None
    grid = None
    if words[0] == "CQ":
        w = list(words[1:])
        if len(w) >= 2 and GRID_RE.match(w[-1]):
            grid = w.pop()
        call = w[-1]
    elif REP_RE.match(words[1]) or len(words) >= 3 and words[0][0] == words[1][0] == "<":     # MULTI
        call = words[-2] if words[-1] == "73" else words[-1]
    else:
        call = words[1]
        grid = words[2] if len(words) == 4 else None
    call = bare(call)
    return (call, grid) if NONSTD_RE.match(call) else (None, None)


def directed(msg, my_call):
    """A MULTI message with our call in it -> what it says to us ("OM0ABC K1DX R+05", "OM0ABC K1DX 73"); any other
    message as it is."""
    w = msg.split()
    if len(w) < 3 or not w[0].startswith("<") or not (REP_RE.match(w[1]) or w[1].startswith("<")):
        return msg
    end73 = w[-1] == "73"
    dx = bare(w[-2] if end73 else w[-1])
    for i, c in enumerate(w[:-2 if end73 else -1]):
        if bare(c) == my_call:
            return f"{my_call} {dx} {'73' if end73 else w[i + 1]}"
    return msg
