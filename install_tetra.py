"""Makes the voice decoder of the TETRA page (lib\\tetra\\tetra_voice.exe) on this PC: downloads the C code of the TETRA
speech codec from ETSI and the small compiler TinyCC (both checked by SHA-256) and compiles them (under a second).

It is a separate step on purpose: the codec is ETSI's and may be covered by patents, so RADIMCOM does not contain it.
--yes: the notice was accepted in the setup; nothing is done when the decoder is already there.
"""
import hashlib
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

BASE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(BASE, "lib", "tetra")
EXE = os.path.join(TARGET, "tetra_voice.exe")
MAIN = os.path.join(BASE, "installer", "tetra_voice.c")
CODEC = ("https://www.etsi.org/deliver/etsi_en/300300_300399/30039502/01.03.01_60/en_30039502v010301p0.zip",
         "1fe18c4773c8ccb52ef23ca5b4a0b0841b38d54ddd5d9c7d86eb8b060f132f39")
COMPILER = ("https://download.savannah.gnu.org/releases/tinycc/tcc-0.9.27-win64-bin.zip",
            "34a721949a2583fdff725312da092fa0f5f1f284b702e6f811c6954714faabb2")
SOURCES = ("sdec_tet.c", "sub_sc_d.c", "sub_dsp.c", "fbas_tet.c", "fexp_tet.c", "fmat_tet.c", "tetra_op.c", "cdec_tet.c", "sub_cd.c")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
NOTICE = f"""
TETRA decoder of RADIMCOM (EXPERIMENTAL): the voice part
Speech codec: ETSI EN 300 395-2, C code from www.etsi.org; compiler: TinyCC (LGPL) from savannah.gnu.org
Download: about 0.9 MB; the result goes into {TARGET}

PLEASE READ
- Receiving: TETRA networks are private radio networks. "Not encrypted" does not mean "public": in many countries it is
  forbidden to listen to transmissions that are not meant for you, or to record, use or pass on what was heard. Find out
  what the law of your country allows and receive only what you are allowed to. The decision and the responsibility are
  yours.
- No decryption: RADIMCOM does not decrypt anything. Encrypted calls stay muted.
- The codec: it is the property of ETSI and may be covered by patents; compiling or using it may require a licence in
  your country. RADIMCOM does not contain or distribute it.
- Experimental: it comes without any warranty and must not be relied on.
"""


def fetch(url, sha256, path):
    print(f"Downloading {url}")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "RADIMCOM"}), timeout=60) as r, open(path, "wb") as f:
            shutil.copyfileobj(r, f)
    except OSError as e:
        if not isinstance(getattr(e, "reason", e), ssl.SSLCertVerificationError):
            sys.exit(f"The download failed: {getattr(e, 'reason', e)}\nCheck the internet connection and run install_tetra.bat again.")
        # Python reads only the certificates already in the Windows store; curl.exe of Windows gets a missing root itself
        curl = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "curl.exe")
        if subprocess.run([curl, "-fL", "-o", path, url], check=False).returncode:
            sys.exit("The download failed: the server could not be verified. Nothing was installed.")
    with open(path, "rb") as f:
        if hashlib.sha256(f.read()).hexdigest() != sha256:
            sys.exit("The downloaded file does not match the expected checksum; nothing was installed.")


def unpack(path, folder, prefix, lower=False):
    """The files under prefix of a zip into folder."""
    root = os.path.realpath(folder)
    with zipfile.ZipFile(path) as z:
        for info in z.infolist():
            name = info.filename.lower() if lower else info.filename
            if info.is_dir() or not name.startswith(prefix):
                continue
            dst = os.path.realpath(os.path.join(root, name[len(prefix):]))
            if not dst.startswith(root + os.sep):
                sys.exit(f"Unexpected path in the archive: {info.filename}")
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with z.open(info) as s, open(dst, "wb") as d:
                shutil.copyfileobj(s, d)


def build(tmp):
    src, tcc = os.path.join(tmp, "codec"), os.path.join(tmp, "tcc")
    os.makedirs(src)
    os.makedirs(tcc)
    fetch(*CODEC, os.path.join(tmp, "codec.zip"))
    fetch(*COMPILER, os.path.join(tmp, "tcc.zip"))
    unpack(os.path.join(tmp, "codec.zip"), src, "c-code/", lower=True)
    unpack(os.path.join(tmp, "tcc.zip"), tcc, "tcc/")
    shutil.copy(MAIN, src)
    with open(os.path.join(src, "quiet.h"), "w") as f:       # its messages would go into the voice
        f.write("#include <stdio.h>\n#define printf(...) ((void)0)\n")
    out = os.path.join(tmp, "tetra_voice.exe")
    print("Compiling...")
    r = subprocess.run([os.path.join(tcc, "tcc.exe"), "-w", "-include", "quiet.h", "-I.", "-o", out, *SOURCES, "tetra_voice.c"],
                       cwd=src, capture_output=True, text=True, errors="replace", creationflags=NO_WINDOW)
    if r.returncode or not os.path.isfile(out):
        sys.exit(f"The compiler failed; nothing was installed.\n{r.stderr[-1500:]}")
    r = subprocess.run([out], input=bytes(433), capture_output=True, timeout=20, creationflags=NO_WINDOW)
    if len(r.stdout) != 960:                                 # one slot of silence -> 60 ms of voice
        sys.exit("The compiled decoder does not work; nothing was installed.")
    return out


def main():
    if "--yes" in sys.argv[1:]:
        if os.path.isfile(EXE):
            return
    else:
        print(NOTICE)
        if input("Type YES to accept this, download and install it: ").strip() != "YES":
            print("Nothing was installed.")
            return
    with tempfile.TemporaryDirectory() as tmp:
        out = build(tmp)
        os.makedirs(TARGET, exist_ok=True)
        try:
            shutil.copy(out, EXE)
        except OSError:
            sys.exit("The decoder is in use: switch TETRA off on every VFO and run this again.")
    print(f"\nDone: {EXE}\nThe voice works after TETRA is switched on again (DECODERS > UTILITY > TETRA).")


if __name__ == "__main__":
    main()
