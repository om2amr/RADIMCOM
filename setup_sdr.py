"""Initial dongle setup: finds the connected RTL-SDRs, LimeSDRs and Airspys, assigns them to VFO A, B, C…
and writes vfos.json. Dongles are then opened by serial number, so the USB order does not matter.

VFO chaining: one dongle can serve several VFOs (e.g. one dongle for VFO A–D, or two dongles with two VFOs
each). A chained VFO gets "chain": "A" instead of a serial and tunes inside the band VFO A's dongle receives.

RTL-SDR dongles often have the same serial number (e.g. 00000001); then they cannot be told apart and the wizard
offers to write a unique number into the EEPROM (the EEPROM backup goes to eeprom_backup/).

  python setup_sdr.py          wizard
  python setup_sdr.py --list   only lists the connected devices

The receiver (start.bat) must be stopped during setup, otherwise the dongles are busy.
"""
import json
import os
import re
import shutil
import string
import sys
import time

import sdr

from paths import BASE, DATA, data

VFOS_PATH = data("vfos.json")
FIRST_PORT = 8441
NAMES = string.ascii_uppercase
MAX_VFOS = 8          # VFOs: two banks of 4 windows on the page (A–D, E–H)


def ask(prompt, default=""):
    txt = input(f"{prompt} [{default}]: " if default != "" else f"{prompt}: ").strip().lstrip("﻿")
    return txt or str(default)


def ask_num(prompt, default, kind=float):
    while True:
        try:
            return kind(ask(prompt, default).replace(",", "."))
        except ValueError:
            print("  please enter a number")


def yes(prompt, default=True):
    return ask(prompt + " (y/n)", "y" if default else "n").lower().startswith("y")


def rtl_devices():
    try:
        return sdr.list_devices()
    except OSError as e:
        print(f"  RTL-SDR library could not be loaded: {e}")
        return []


def lime_devices():
    """[{serial, name}] of connected LimeSDRs; empty if LimeSuite.dll is missing."""
    try:
        import lime
        out = []
        for d in lime.list_devices():
            serial = next((p.split("=", 1)[1] for p in d["name"].split(",") if p.strip().startswith("serial=")), "")
            out.append({"serial": serial.strip(), "name": d["name"].split(",")[0]})
        return out
    except Exception as e:  # DLL or D3XX driver missing
        print(f"  (LimeSDR not checked: {e})")
        return []


def airspy_devices():
    """[{serial, name}] of connected Airspys; empty if airspy.dll is missing."""
    try:
        import airspy
        return airspy.list_devices()
    except Exception as e:  # DLL missing
        print(f"  (Airspy not checked: {e})")
        return []


def show(rtl, limes, airspys):
    print()
    if not rtl and not limes and not airspys:
        print("  No SDR found. Check the USB connection and the driver (see DRIVERS.txt).")
    for d in rtl:
        print(f"  RTL-SDR #{d['index']}: {d.get('vendor', '')} {d.get('product', '')}  serial '{d['serial']}'")
    for d in limes:
        print(f"  LimeSDR: {d['name']}  serial '{d['serial']}'")
    for d in airspys:
        print(f"  Airspy: serial '{d['serial']}'")
    if (rtl or limes or airspys) and not any(d["serial"] for d in rtl + limes + airspys):
        print("\n  No serial numbers could be read: the receiver is probably still running. Close it and try again.")
    print()


def unique_serial(old, taken):
    """New serial number of the same length as the original (the EEPROM has a fixed place for the string)."""
    n = len(old)
    prefix = "SDR"[:max(n - 2, 0)]
    for i in range(1, 10 ** max(n - len(prefix), 1)):
        s = f"{prefix}{i:0{n - len(prefix)}d}"
        if len(s) == n and s not in taken:
            return s
    return None


def to_rewrite(rtl):
    """RTL-SDR dongles whose serial number has to change: empty ones, and of the same number all but the first."""
    serials = [d["serial"] for d in rtl]
    seen, out = set(), []
    for d in rtl:
        if d["serial"] and serials.count(d["serial"]) == 1:
            continue
        if d["serial"] and d["serial"] not in seen:
            seen.add(d["serial"])          # keep the first dongle with a given (non-empty) number
            continue
        out.append(d)
    return out


def eeprom_serial(index):
    """(serial number in the EEPROM, backup file) of RTL-SDR #index; the EEPROM is backed up first."""
    import eeprom_tool
    os.makedirs(eeprom_tool.BACKUP_DIR, exist_ok=True)
    data_ = eeprom_tool.read(index)
    backup = os.path.join(eeprom_tool.BACKUP_DIR, f"dongle{index}_{time.strftime('%Y%m%d_%H%M%S')}.bin")
    with open(backup, "wb") as f:
        f.write(data_)
    _, strs = eeprom_tool.describe(data_)
    if not strs:
        raise RuntimeError("the EEPROM has no valid string table")
    return strs[2][2], backup


def write_serial(index, new):
    """Writes a new serial number (up to the length of the old one) into RTL-SDR #index; the EEPROM is backed up first."""
    import eeprom_tool
    old, backup = eeprom_serial(index)
    if not 1 <= len(new) <= len(old):
        raise ValueError(f"the serial may have 1 to {len(old)} characters")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", new):
        raise ValueError("the serial may have letters, digits and - _ . only")
    eeprom_tool.write(index, new)
    return backup


def fix_serials(rtl):
    """Offers to write unique serial numbers into the EEPROM when numbers are duplicate or empty."""
    bad = to_rewrite(rtl)
    if not bad:
        return False
    print("Some RTL-SDR dongles share the same serial number, so they cannot be told apart.")
    print("A unique serial can be written into the dongle EEPROM (a backup is saved to eeprom_backup/).")
    if not yes("Write unique serial numbers now?"):
        print("Skipped: dongles with the same serial will be opened by USB order (may swap after replugging).")
        return False
    taken = {d["serial"] for d in rtl}
    for d in bad:
        try:
            old, _ = eeprom_serial(d["index"])
        except RuntimeError as e:
            print(f"  #{d['index']}: cannot read the EEPROM ({e}), skipped")
            continue
        new = ask(f"  #{d['index']}: new serial (up to {len(old)} characters)", unique_serial(old, taken) or "")
        try:
            write_serial(d["index"], new)
        except (ValueError, RuntimeError) as e:
            print(f"  {e}, skipped")
            continue
        taken.add(new)
    print("\nUnplug all dongles, plug them back in and press Enter to continue.")
    input()
    return True


DEVICE_NAMES = {"rtl": "RTL-SDR", "rtltcp": "rtl_tcp", "lime": "LimeSDR", "airspy": "Airspy", "spyserver": "SpyServer"}


def rtltcp_servers():
    """rtl_tcp servers saved in vfos.json ("rtltcp_servers": ["192.168.1.50", "10.0.0.7:1234"])."""
    try:
        with open(VFOS_PATH, encoding="utf-8") as f:
            return [s for s in json.load(f).get("rtltcp_servers", []) if str(s).strip()]
    except (OSError, ValueError):
        return []


def normalize_servers(servers):
    """The network servers with sdr:// added to the SpyServers typed as host:port (told by the protocol, rtltcp.server_kind)."""
    import rtltcp
    from concurrent.futures import ThreadPoolExecutor
    servers = [str(s).strip() for s in servers or [] if str(s).strip()]
    if not servers:
        return []
    with ThreadPoolExecutor(len(servers)) as ex:
        kinds = list(ex.map(rtltcp.server_kind, servers))
    return [("sdr://" + s if k == "spyserver" and not s.lower().startswith(rtltcp.SPYSERVER) else s)
            for s, k in zip(servers, kinds)]


def net_devices(servers, manager_only=False):
    """Dongles on rtl_tcp servers and SpyServers (sdr://host:port): ([{driver, serial (= network address), name}], [errors])."""
    import rtltcp
    import spyserver
    devs, errors = [], []
    servers = normalize_servers(servers)
    spy = [s for s in servers if str(s).strip().lower().startswith(rtltcp.SPYSERVER)]
    rtl = [s for s in servers if s not in spy]
    for driver, found in (("rtltcp", rtltcp.list_devices(rtl, manager_only=manager_only)), ("spyserver", spyserver.list_devices(spy))):
        for d in found:
            if d.get("error"):
                errors.append(f"{d['server']}: {d['error']}")
            else:
                devs.append({"driver": d.get("driver", driver), "serial": d["serial"], "name": d["name"],
                             **{k: d[k] for k in ("manager", "stopped", "profile", "spy_ok") if k in d}})
    return devs, errors


def label(d):
    return f"{DEVICE_NAMES[d['driver']]} '{d['serial']}'"


def devices(servers=None, lime=True):
    """All connected SDRs: [{driver, serial, name, index (RTL-SDR)}], with the dongles of the rtl_tcp servers
    (servers None = the saved ones). lime=False skips the LimeSDR search: while a VFO has a LimeSDR open, the
    search from another process leaves its FT601 driver "busy" and the VFO cannot open it again."""
    devs = [dict(d, driver="rtl", name=f"{d.get('vendor', '')} {d.get('product', '')}".strip()) for d in rtl_devices()]
    devs += [dict(d, driver="lime") for d in lime_devices()] if lime else []
    devs += [dict(d, driver="airspy", name=d.get("name", "Airspy")) for d in airspy_devices()]
    servers = rtltcp_servers() if servers is None else servers
    if servers:
        devs += net_devices(servers)[0]
    return devs


def present():
    """Keys (driver, serial) of the devices connected right now, with a count for duplicate numbers."""
    keys = [("rtl", d["serial"]) for d in rtl_devices()] + [("lime", d["serial"]) for d in lime_devices()]
    keys += [("airspy", d["serial"]) for d in airspy_devices()]
    return {k: keys.count(k) for k in keys}


def find_unplugged(free, devs):
    """Which of the free devices is missing compared to the original list devs; None if none is missing."""
    keys = [(d["driver"], d["serial"]) for d in devs]
    before = {k: keys.count(k) for k in keys}
    for _ in range(3):
        now = present()
        gone = [d for d in free if now.get((d["driver"], d["serial"]), 0) < before.get((d["driver"], d["serial"]), 0)
                or (d["driver"], d["serial"]) not in now]
        # the same device can be in the list twice (duplicate number): the first one is enough
        gone = list({(d["driver"], d["serial"]): d for d in gone}.values())
        if len(gone) == 1:
            return gone[0]
        if len(gone) > 1:
            print("  more than one device is missing - unplug only one")
            return None
        time.sleep(1)
    return None


def assign(devs):
    """Assigning devices to VFO A, B, C… A device is chosen by its number in the list or by the
    user unplugging it for a moment (the serial number is not visible on the dongle, the connection is).
    Instead of a device, the letter of an earlier VFO chains this VFO to that VFO's dongle."""
    free = list(devs)
    out = []
    print("Assign the devices to VFOs. For each VFO either type the device number,")
    print("or UNPLUG the device you want for that VFO and press Enter (it is detected automatically).")
    print("To let one dongle serve several VFOs, type the letter of the VFO that already has it (e.g. A).")
    while len(out) < MAX_VFOS:
        name = NAMES[len(out)]
        owners = [n for d, n in out if "chain" not in d]
        if not free and not owners:
            break
        print()
        for i, d in enumerate(free, 1):
            print(f"  {i}: {label(d)}")
        for n in owners:
            d = next(d for d, x in out if x == n)
            print(f"  {n}: share the dongle of VFO {n} ({label(d)})")
        share = f"letter {'/'.join(owners)} to share a dongle, " if owners else ""
        if free:
            txt = ask(f"VFO {name}: device number, Enter after unplugging, {share}or 0 to finish", "")
        else:
            txt = ask(f"VFO {name}: {share}or 0 to finish", "0")
        if txt == "0":
            if not free or yes(f"  {len(free)} device(s) will not be used. Finish the assignment?", False):
                break
            continue
        if txt.upper() in owners:
            out.append(({"chain": txt.upper()}, name))
            print(f"  VFO {name} -> chained to the dongle of VFO {txt.upper()}")
            continue
        if not free:
            print("  invalid choice")
            continue
        if txt.isdigit() and 1 <= int(txt) <= len(free):
            d = free[int(txt) - 1]
        elif txt == "":
            print("  looking for the unplugged device...")
            d = find_unplugged(free, devs)
            if d is None:
                print("  nothing was unplugged")
                continue
            print(f"  found: {label(d)} -> VFO {name}. Plug it back in and press Enter.")
            input()
            for _ in range(10):  # wait until Windows reports it again
                if (d["driver"], d["serial"]) in present():
                    break
                time.sleep(1)
            else:
                print("  warning: the device did not come back yet; check it before starting the receiver")
        else:
            print("  invalid choice")
            continue
        free.remove(d)
        out.append((d, name))
    return out


def lo_mhz(lo):
    """Upconverter LO in MHz from what was typed (a value of 30–1000 MHz entered in Hz is taken as Hz);
    ValueError outside 30–1000 MHz: an LO below 30 MHz would shift HF where the tuner cannot receive (below 24 MHz)."""
    lo = float(str(lo).replace(",", "."))
    if 30 <= lo / 1e6 <= 1000:
        lo /= 1e6
    if not 30 <= lo <= 1000:
        raise ValueError("the LO must be between 30 and 1000 MHz (use a decimal point, e.g. 100.00215)")
    return lo


def default_note(driver, upconverter):
    if upconverter:
        return "HF via upconverter"
    if driver == "spyserver":
        return "SpyServer"
    return ("" if driver == "rtl" else f"{DEVICE_NAMES[driver]}, ") + "VHF/UHF direct"


def make_entry(dev, name, port, ppm=0, lo=None, note=None):
    """vfos.json entry of a VFO with its own device; lo = upconverter LO in MHz or None (direct)."""
    driver = dev["driver"]
    entry = {"name": name, "serial": dev["serial"], "port": port, "config": f"config_{name}.json"}
    if driver != "rtl":
        entry["driver"] = driver
    init = {"ppm": int(ppm)}
    if lo:
        init.update(upconv="auto", lo_offset_hz=lo * 1e6, tune_hz=7074000, mode="USB")
    else:
        init.update(upconv="off", lo_offset_hz=0, tune_hz=145500000, mode="FM")
    init["center_hz"] = init["tune_hz"] + 409600   # tuned frequency off-centre (the centre has a DC spike)
    if driver == "lime":
        init.update(gain=35, bias_tee=False, rtl_agc=False)
    elif driver == "airspy":
        init.update(gain=12, bias_tee=False, rtl_agc=False)
    elif driver == "spyserver":
        # the band of a shared SpyServer can be narrow (228 kHz): the centre close to the tuned frequency; its gain stays
        init.update(gain="auto", bias_tee=False, rtl_agc=False, tune_hz=7074000, mode="USB", upconv="off")
        init["center_hz"] = init["tune_hz"] + 40000
    entry["note"] = default_note(driver, bool(lo)) if note is None else note
    entry["init"] = init
    return entry


def make_chained(owner, name, port, note=None):
    """vfos.json entry of a VFO without its own dongle: it uses the dongle of VFO owner (its entry)."""
    o = owner["init"]
    init = {k: o[k] for k in ("tune_hz", "mode", "center_hz") if k in o}
    entry = {"name": name, "chain": owner["name"], "port": port, "config": f"config_{name}.json"}
    entry["note"] = f"chained to VFO {owner['name']}" if note is None else note
    entry["init"] = init
    return entry


def save(vfos, servers=None):
    """Writes vfos.json; old VFO settings belong to other dongles: they are moved to data/config_backup/<time>/
    (new ones are created from "init" at the next start). -> the backup folder or None."""
    if servers is None:
        servers = rtltcp_servers()
    stamp = time.strftime("%Y%m%d_%H%M%S")
    old = [f for f in os.listdir(DATA) if f == "vfos.json" or (f.startswith("config_") and f.endswith(".json"))]
    bdir = None
    if old:
        bdir = data("config_backup", stamp)
        os.makedirs(bdir, exist_ok=True)
        for f in old:
            shutil.move(data(f), os.path.join(bdir, f))
    with open(VFOS_PATH, "w", encoding="utf-8") as f:
        out = {"port": 8434, "vfos": vfos}
        if servers:
            out["rtltcp_servers"] = list(servers)
        json.dump(out, f, indent=2, ensure_ascii=False)
    return bdir


def configure_chained(owner, name, port):
    """VFO without its own dongle: it uses the dongle of VFO owner (entry already made by configure)."""
    print(f"\nVFO {name}: chained to the dongle of VFO {owner['name']} ('{owner['serial']}')")
    print(f"  It tunes inside the band VFO {owner['name']} receives (± half the sample rate around its centre);")
    print(f"  gain, ppm and sample rate are shared with VFO {owner['name']}.")
    return make_chained(owner, name, port, ask("  Description shown on the VFO button", f"chained to VFO {owner['name']}"))


def configure(dev, name, port):
    """Questions about one device -> vfos.json entry."""
    driver = dev["driver"]
    print(f"\nVFO {name}: {DEVICE_NAMES[driver]} serial '{dev['serial']}'")
    ppm = ask_num("  Frequency correction ppm (0 if unknown)", 0, int)
    lo = None
    if yes("  Is it connected through an HF upconverter (e.g. Ham It Up)?", False):
        while True:
            typed = ask("  Upconverter LO in MHz (e.g. 100 or 100.0021)", 100)
            try:
                lo = lo_mhz(typed)
            except ValueError as e:
                print(f"  {e}")
                continue
            if lo != float(typed.replace(",", ".")):
                print(f"  taken as Hz: {f'{lo:.6f}'.rstrip('0').rstrip('.')} MHz")
            break
    note = ask("  Description shown on the VFO button", default_note(driver, bool(lo)))
    return make_entry(dev, name, port, ppm, lo, note)


def main():
    print("=== RADIMCOM - SDR setup ===")
    print("The receiver must not be running now (close start.bat).")
    rtl, limes, airspys = rtl_devices(), lime_devices(), airspy_devices()
    show(rtl, limes, airspys)
    if "--list" in sys.argv:
        return
    if rtl and fix_serials(rtl):
        rtl, limes, airspys = rtl_devices(), lime_devices(), airspy_devices()
        show(rtl, limes, airspys)
    devs = [dict(d, driver="rtl") for d in rtl] + [dict(d, driver="lime") for d in limes]
    devs += [dict(d, driver="airspy") for d in airspys]
    if not devs:
        input("Nothing to configure. Press Enter to exit.")
        return
    while True:
        vfos = []
        for d, name in assign(devs):
            if "chain" in d:
                owner = next(v for v in vfos if v["name"] == d["chain"])
                vfos.append(configure_chained(owner, name, FIRST_PORT + len(vfos)))
                continue
            if d["driver"] == "rtl" and [x["serial"] for x in rtl].count(d["serial"]) > 1:
                print("  warning: duplicate serial, this VFO may get the other dongle")
            vfos.append(configure(d, name, FIRST_PORT + len(vfos)))
        if not vfos:
            input("No VFO selected. Press Enter to exit.")
            return
        print("\nSummary:")
        for v in vfos:
            if v.get("chain"):
                print(f"  VFO {v['name']}: chained to VFO {v['chain']} (same dongle)")
                continue
            i = v["init"]
            mhz = f"{i['lo_offset_hz'] / 1e6:.6f}".rstrip("0").rstrip(".")
            lo = f"upconverter LO {mhz} MHz" if i["upconv"] != "off" else "direct"
            print(f"  VFO {v['name']}: {v.get('driver', 'rtl').upper()} '{v['serial']}', ppm {i['ppm']}, {lo}")
        if len(vfos) < MAX_VFOS:
            print(f"  (VFO {', '.join(NAMES[len(vfos):MAX_VFOS])}: no SDR - shown greyed out)")
        if yes("Save this configuration?"):
            break
        print("\nStarting the assignment again.")
    bdir = save(vfos)
    if bdir:
        print(f"\nPrevious settings moved to {bdir}")
    print(f"\nSaved {VFOS_PATH}: " + ", ".join(
        f"VFO {v['name']} = " + (f"chained to VFO {v['chain']}" if v.get("chain") else v["serial"]) for v in vfos))
    # install.bat asks about starting by itself at the end (--no-start)
    if "--no-start" in sys.argv:
        return
    shell = os.path.join(BASE, "RADIMCOM.exe")          # the app window (installed with the setup)
    if yes("Start the receiver now?"):
        os.startfile(shell if os.path.exists(shell) else os.path.join(BASE, "start.bat"))   # the page opens by itself
    else:
        print("Start it later with the RADIMCOM shortcut.")
        input("Press Enter to exit.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\ncancelled")
