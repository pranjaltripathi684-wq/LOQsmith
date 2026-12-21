# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""
probe_daily.py - read-only check for LOQsmith Phase 2 (battery, keyboard, display).

Finds out, without changing anything:
  * battery charge mode (normal / conservation / rapid charge) and battery health
  * Fn lock, Win-key lock and touchpad lock: supported? on or off?
  * keyboard backlight: which of Lenovo's interfaces this laptop answers on, and levels
  * the built-in screen's refresh rates

How: Lenovo's WMI methods whose names start with Get / IsSupport, the read requests of
Lenovo's Energy Management driver (the same read codes Lenovo Legion Toolkit sends on
every laptop it supports), Windows' battery classes and display settings. No Set
method is called and no driver write code is sent: every driver request goes through
energy_read(), which refuses anything that is not a known read.

Usage (admin PowerShell, in the LOQsmith folder):   python probe_daily.py
Writes logs\\probe_daily_<model>_<BIOS>.json (logs\\ is not uploaded to GitHub).
Serial numbers and unique IDs are left out.
"""
import ctypes
import datetime
import json
import platform
import re
import struct
import sys
from pathlib import Path

PROBE_VERSION = "0.2.0"

ENERGY_DEVICE = r"\\.\EnergyDrv"
IOCTL_BATTERY_CHARGE_MODE = 0x831020F8
IOCTL_SETTINGS = 0x831020E8
IOCTL_KEYBOARD = 0x83102144
KEYBOARD_READ_CAPABILITY, KEYBOARD_READ_STATUS = 0x1, 0x2

REDACT = re.compile(r"serial|uniqueid|uuid|identifyingnumber", re.I)


def short(err) -> str:
    return str(err).replace("\n", " ")[:240]


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


# ---- Energy Management driver: reads only -------------------------------------------

def is_read(code: int, value: int) -> bool:
    """The only requests this probe may send. Writes use other values (for example
    battery 0x03/0x05/0x07/0x08, settings 0x8/0x9/0xE/0xF, keyboard status 0x3)."""
    if code == IOCTL_BATTERY_CHARGE_MODE:
        return value == 0xFF
    if code == IOCTL_SETTINGS:
        return value == 0x2
    if code == IOCTL_KEYBOARD:
        # capability read, or a status read guarded by the capability (low nibble 2)
        return value == KEYBOARD_READ_CAPABILITY or (value & 0xF) == KEYBOARD_READ_STATUS
    return False


def energy_read(handle, code: int, value: int) -> int:
    if not is_read(code, value):
        raise ValueError(f"refusing to send 0x{value:X} to 0x{code:X}: not a read request")
    import win32file
    try:
        out = win32file.DeviceIoControl(handle, code, struct.pack("<I", value), 4)
    except OverflowError:  # pywin32 builds that read the code as a signed 32-bit int
        out = win32file.DeviceIoControl(handle, code - (1 << 32), struct.pack("<I", value), 4)
    return int.from_bytes(bytes(out)[:4], "little")


def keyboard_status_request(capability: int) -> int:
    return (((capability & ~1) << 3) | KEYBOARD_READ_STATUS) & 0xFFFFFFFF   # 32-bit, as the driver reads it


def battery_mode(raw: int) -> str:
    if raw & 0x20:
        return "conservation"
    if raw & 0x04:
        return "rapid charge"
    return "normal"


def probe_energy() -> dict:
    out: dict = {}
    try:
        import win32file
        h = win32file.CreateFile(ENERGY_DEVICE, 0x0001 | 0x0002,   # FILE_READ_DATA | FILE_WRITE_DATA
                                 win32file.FILE_SHARE_READ | win32file.FILE_SHARE_WRITE, None,
                                 win32file.OPEN_EXISTING, win32file.FILE_ATTRIBUTE_NORMAL, None)
    except Exception as e:  # noqa: BLE001
        return {"available": False, "error": short(e)}
    out["available"] = True
    try:
        raw = energy_read(h, IOCTL_BATTERY_CHARGE_MODE, 0xFF)
        out["battery_mode"] = {"raw": f"0x{raw:08X}", "mode": battery_mode(raw)}
    except Exception as e:  # noqa: BLE001
        out["battery_mode"] = {"error": short(e)}
    try:
        raw = energy_read(h, IOCTL_SETTINGS, 0x2)
        out["settings"] = {"raw": f"0x{raw:08X}", "fn_lock": bool(raw >> 10 & 1),
                           "one_level_backlight": bool(raw & 0x10)}
    except Exception as e:  # noqa: BLE001
        out["settings"] = {"error": short(e)}
    try:
        cap = energy_read(h, IOCTL_KEYBOARD, KEYBOARD_READ_CAPABILITY)
        kb = {"capability_raw": f"0x{cap:08X}", "valid": bool(cap & 1), "max_level": cap >> 1}
        if cap & 1:
            st = energy_read(h, IOCTL_KEYBOARD, keyboard_status_request(cap))
            kb["status_raw"] = f"0x{st:08X}"
            if st & 1:
                kb["level"] = (st & 0xF) >> 1
        out["keyboard_backlight"] = kb
    except Exception as e:  # noqa: BLE001
        out["keyboard_backlight"] = {"error": short(e)}
    try:
        h.Close()
    except Exception:  # noqa: BLE001
        pass
    return out


# ---- WMI ---------------------------------------------------------------------------

def clean(row: dict) -> dict:
    out = {}
    for k, v in row.items():
        if REDACT.search(k):
            continue
        if isinstance(v, (list, tuple)) and v and all(isinstance(x, int) for x in v) \
                and k.endswith(("Name", "ID")):
            v = "".join(chr(x) for x in v if x)          # WmiMonitorID strings
        out[k] = v
    return out


def safe(fn):
    try:
        return fn()
    except Exception as e:  # noqa: BLE001
        return {"error": short(e)}


def probe_wmi() -> dict:
    from loqsmith.wmi_client import WmiClient
    w = WmiClient()
    gz = {}
    for m in ("IsSupportDisableWinKey", "GetWinKeyStatus", "IsSupportDisableTP", "GetTPStatus",
              "IsSupportLightingFeature", "GetKeyboardLight", "GetKeyboardfeaturelist",
              "GetPowerChargeMode"):
        gz[m] = safe(lambda m=m: w.call("LENOVO_GAMEZONE_DATA", m).get("Data"))
    out = {"gamezone": gz}
    lighting = safe(lambda: [clean(r) for r in w.instances("LENOVO_LIGHTING_DATA")])
    out["lighting_data"] = lighting
    current = {}
    for row in lighting if isinstance(lighting, list) else []:
        lid = row.get("Lighting_Id", row.get("Lighting_ID"))
        if isinstance(lid, int):
            current[str(lid)] = safe(lambda lid=lid: w.call(
                "LENOVO_LIGHTING_METHOD", "Get_Lighting_Current_Status", Lighting_ID=lid))
    out["lighting_current"] = current
    out["precision_touchpad_support"] = safe(lambda: w.call(
        "LENOVO_UTILITY_DATA", "GetIfSupportOrVersion", datatype=0x12).get("Data"))
    out["panel_refresh_data"] = safe(
        lambda: [clean(r) for r in w.instances("LENOVO_INTERNAL_PANEL_REFRESH_RATE_DATA")])
    for cls in ("BatteryStaticData", "BatteryFullChargedCapacity", "BatteryCycleCount",
                "BatteryStatus", "WmiMonitorConnectionParams", "WmiMonitorID"):
        out[cls] = safe(lambda cls=cls: [clean(r) for r in w.instances(cls)])
    return out


def battery_health(wmi: dict) -> dict:
    def first(cls, key):
        rows = wmi.get(cls)
        return rows[0].get(key) if isinstance(rows, list) and rows else None
    design = first("BatteryStaticData", "DesignedCapacity")
    full = first("BatteryFullChargedCapacity", "FullChargedCapacity")
    out = {"design_mwh": design, "full_mwh": full,
           "cycles": first("BatteryCycleCount", "CycleCount"),
           "on_ac": first("BatteryStatus", "PowerOnline"),
           "remaining_mwh": first("BatteryStatus", "RemainingCapacity")}
    if design and full:
        out["health_percent"] = round(100 * full / design, 1)
    return out


# ---- displays ----------------------------------------------------------------------

def probe_displays() -> list:
    import pywintypes
    import win32api
    import win32con
    out = []
    i = 0
    while i < 16:
        try:
            dev = win32api.EnumDisplayDevices(None, i)
        except pywintypes.error:
            break
        i += 1
        if not dev.StateFlags & 0x1:            # DISPLAY_DEVICE_ATTACHED_TO_DESKTOP
            continue
        entry = {"device": dev.DeviceName, "adapter": dev.DeviceString,
                 "primary": bool(dev.StateFlags & 0x4)}
        try:
            cur = win32api.EnumDisplaySettings(dev.DeviceName, win32con.ENUM_CURRENT_SETTINGS)
            entry["current"] = {"width": cur.PelsWidth, "height": cur.PelsHeight,
                                "hz": cur.DisplayFrequency}
            rates, m = set(), 0
            while m < 5000:
                try:
                    mode = win32api.EnumDisplaySettings(dev.DeviceName, m)
                except pywintypes.error:
                    break
                if mode is None or not mode.PelsWidth:
                    break
                if (mode.PelsWidth, mode.PelsHeight) == (cur.PelsWidth, cur.PelsHeight):
                    rates.add(mode.DisplayFrequency)
                m += 1
            entry["rates_at_current_resolution"] = sorted(rates)
        except Exception as e:  # noqa: BLE001
            entry["error"] = short(e)
        monitors, j = [], 0
        while j < 8:
            try:
                mon = win32api.EnumDisplayDevices(dev.DeviceName, j, 1)  # interface name
            except pywintypes.error:
                break
            monitors.append({"name": mon.DeviceString, "id": mon.DeviceID})
            j += 1
        entry["monitors"] = monitors
        out.append(entry)
    return out


def precision_touchpad_registry():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\PrecisionTouchPad\Status") as k:
            return {"Enabled": winreg.QueryValueEx(k, "Enabled")[0]}
    except OSError as e:
        return {"error": short(e)}


# ---- main --------------------------------------------------------------------------

def system_tag() -> tuple[str, dict]:
    from loqsmith.wmi_client import WmiClient
    cim = WmiClient("root\\cimv2")
    prod = (cim.instances("Win32_ComputerSystemProduct") or [{}])[0]
    bios = (cim.instances("Win32_BIOS") or [{}])[0]
    info = {"model": prod.get("Version"), "machine_type": prod.get("Name"),
            "bios": bios.get("SMBIOSBIOSVersion")}
    return re.sub(r"[^A-Za-z0-9]+", "_", f"{info['machine_type']}_{info['bios']}"), info


def yes_no(v) -> str:
    return "?" if not isinstance(v, int) else ("yes" if v else "no")


def main() -> int:
    if platform.system() != "Windows":
        sys.exit("This probe only runs on Windows.")
    if not is_admin():
        sys.exit("Run this from an admin PowerShell: Windows blocks Lenovo's WMI classes and "
                 "the Energy Management driver for normal users.")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import pythoncom
    pythoncom.CoInitialize()

    tag, system = system_tag()
    report = {"probe_version": PROBE_VERSION,
              "time_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
              "writes_performed": False, "system": system}
    report["energy_driver"] = probe_energy()
    report["wmi"] = probe_wmi()
    report["battery_health"] = battery_health(report["wmi"])
    report["displays"] = safe(probe_displays)
    report["precision_touchpad_registry"] = precision_touchpad_registry()

    out = Path(__file__).resolve().parent / "logs" / f"probe_daily_{tag}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")

    e, gz = report["energy_driver"], report["wmi"]["gamezone"]
    print(f"Model           : {system['model']} ({system['machine_type']}), BIOS {system['bios']}")
    if not e.get("available"):
        print(f"Energy driver   : NOT AVAILABLE ({e.get('error')})")
    else:
        print(f"Battery mode    : {e['battery_mode'].get('mode', e['battery_mode'].get('error'))}")
        s = e["settings"]
        print(f"Fn lock         : {('on' if s['fn_lock'] else 'off') if 'fn_lock' in s else s.get('error')}")
        kb = e["keyboard_backlight"]
        print(f"Backlight (drv) : " + (f"levels 0-{kb['max_level']}, now {kb.get('level', '?')}"
                                       if kb.get("valid") else f"not on this interface {kb}"))
        if "one_level_backlight" in s:
            print(f"One-level light : {'yes' if s['one_level_backlight'] else 'no'}")
    print(f"Win-key lock    : supported {yes_no(gz.get('IsSupportDisableWinKey'))}, "
          f"now {'locked' if gz.get('GetWinKeyStatus') == 1 else 'unlocked'}")
    print(f"Touchpad lock   : supported {yes_no(gz.get('IsSupportDisableTP'))}, "
          f"now {'locked' if gz.get('GetTPStatus') == 1 else 'unlocked'}; "
          f"precision touchpad support value {report['wmi']['precision_touchpad_support']}")
    print(f"Lenovo lighting : {report['wmi']['lighting_current']}")
    for d in report["displays"] if isinstance(report["displays"], list) else []:
        cur = d.get("current", {})
        print(f"Display {d['device']}: {cur.get('width')}x{cur.get('height')} at {cur.get('hz')} Hz, "
              f"rates {d.get('rates_at_current_resolution')}"
              + (" (primary)" if d.get("primary") else ""))
    b = report["battery_health"]
    print(f"Battery health  : {b.get('health_percent', '?')}% "
          f"({b.get('full_mwh')} of {b.get('design_mwh')} mWh), {b.get('cycles')} cycles, "
          f"{'on AC' if b.get('on_ac') else 'on battery'}")
    print(f"\nNothing was changed. Saved: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
