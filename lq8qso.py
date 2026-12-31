"""LQ8 contacts: what ft8qso.Ft8Station and ft8tx.Sender need in place of ft8tx's own when DECODERS › FT8 is switched to
LQ8 – `check_message`, `pack77`, `symbols` and the QSO sequencer `Qso` (the messages: lq8.py).

    we call CQ:   CQ OM0ABC JN88  <- OM0ABC OK1ABC JN79 -05   -> OK1ABC OM0ABC R+02   <- OM0ABC OK1ABC 73
    we answer:    -> OK1ABC OM0ABC JN88 -05   <- OM0ABC OK1ABC R+02   -> OK1ABC OM0ABC 73

The states are those of ft8tx.Qso: "cq", "call" (our grid + report), "rr73" (our R+report: both reports are known then,
the QSO is logged when it goes out, as lq_lib does and as FT8 does with RR73), "73", "done", "idle"."""
import ft8tx
import lq8
from ft8tx import MessageError


def pack77(text):
    try:
        return lq8.pack(text)
    except ValueError as e:
        raise MessageError(str(e)) from None


def check_message(text):
    """Normalized message, or MessageError saying why it cannot be sent."""
    msg = ft8tx.normalize(text)
    pack77(msg)
    return msg


def symbols(text):
    """79 channel symbols: FT8's, with LQ8's Costas arrays."""
    if ft8tx.IMPORT_ERROR:
        raise MessageError(ft8tx.IMPORT_ERROR)
    s = list(ft8tx._pft8.encode_bits77(pack77(text)))
    for i in (0, 36, 72):
        s[i:i + 7] = lq8.COSTAS
    return s


class Qso(ft8tx.Qso):
    MODE = {"mode": "MFSK", "submode": "LQ8"}      # lq8.org: as FT4 / JS8 / Q65 (not in the official ADIF list yet)
    check = staticmethod(check_message)

    def __init__(self, my_call, my_grid, retries=3):
        super().__init__(my_call, my_grid, retries)
        self.check(f"K1ABC {self.my} {self.grid} -10")   # a call that fits a CQ may be too long to answer with
        lq8.learn(self.my)

    @staticmethod
    def report(db):
        return ft8tx.report_text(max(lq8.RST_MIN, min(lq8.RST_MAX, db)))

    def answer(self, decode_text, snr_db, decode_parity, skip_grid=False, prev=None):
        """As FT8's; the grid and the report always go together, so there is no Tx1 to skip."""
        super().answer(decode_text, snr_db, decode_parity, skip_grid=False, prev=prev)
        lq8.learn(self.dx, partner=True)

    def _advance(self, m, snr_db):
        x = m["x"]
        if ft8tx.REPORT_RE.match(x) and self.state in ("cq", "call", "rr73", "73", "idle"):
            r = x.startswith("R")
            if self.state == "73" and not r:
                return False
            self.dx_grid = m.get("grid") or self.dx_grid
            self.rst_rcvd = x.lstrip("R")
            if self.rst_sent is None:
                self.rst_sent = self.report(snr_db)
            if r:                                  # its R+report: complete, our 73 (again, when it did not get it)
                self._finish()
                self._go("73")
            else:                                  # it calls us with grid + report (again): our R+report
                lq8.learn(m["from"], partner=True)
                self._go("rr73")
        elif x in ft8tx.ENDINGS and self.state in ("rr73", "73"):
            self._finish()
            self._go("done")
        else:
            return False
        return True

    def late_end(self, text):
        return False                               # its R+report after we gave up is answered with 73 (AUTO ANSWER)

    def message(self):
        dx, my = self.dx, self.my
        cq = f"CQ {self.cq_mod} " if self.cq_mod else "CQ "
        return {"cq": f"{cq}{my} {self.grid}", "call": f"{dx} {my} {self.grid} {self.rst_sent}",
                "rr73": f"{dx} {my} R{self.rst_sent}", "73": f"{dx} {my} 73"}.get(self.state)
