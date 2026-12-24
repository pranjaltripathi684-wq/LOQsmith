# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Everyday controls: battery charge mode, Fn lock, Win-key lock, touchpad lock and the
keyboard backlight, plus battery health.

Same rules as every other write in LOQsmith:
  * refused while conflicting Lenovo software runs, unless forced (safety.gate)
  * the value before LOQsmith's first change is saved, so Restore all can put it back
  * every write is read back, and every attempt is journalled

Where each one lives on a LOQ 15ARP9 (found with probe_daily.py):
  battery mode, Fn lock, backlight   Energy Management driver (energy.py)
  Win-key lock, touchpad lock        LENOVO_GAMEZONE_DATA WMI methods
  backlight, second interface        LENOVO_LIGHTING_METHOD, lighting ID 0, levels 1-3

The keyboard light is reported by both the driver and Lenovo's lighting interface (the
one Lenovo's own software uses). Setting it through the driver alone left Fn+Space
cycling on from the old level, so LOQsmith sets it through the lighting interface and
checks the result through the driver, falling back to the driver alone if needed.
"""
import time

from . import energy, journal, safety
from .wmi_client import WmiError

GZ = "LENOVO_GAMEZONE_DATA"
LIGHTING_DATA, LIGHTING = "LENOVO_LIGHTING_DATA", "LENOVO_LIGHTING_METHOD"
KEYBOARD_LIGHT = 0   # lighting ID of the keyboard backlight
TARGETS = {
    "battery_mode": "battery charge mode",
    "fn_lock": "Fn lock",
    "win_key_lock": "Win-key lock",
    "touchpad_lock": "touchpad lock",
    "keyboard_backlight": "keyboard backlight",
}
READBACK_TRIES, READBACK_DELAY_S = 10, 0.05


def _gz(wmi, method: str) -> int:
    out = wmi.call(GZ, method)
    if "Data" not in out:
        raise WmiError(f"unexpected {method} output: {out}")
    return int(out["Data"])


def _works(fn) -> bool:
    try:
        fn()
        return True
    except Exception:  # noqa: BLE001 - anything that cannot be read is "not supported"
        return False


def detect(wmi, drv) -> dict:
    """Which controls this laptop answers on. keyboard_backlight is the top level."""
    def flag(method):
        try:
            return _gz(wmi, method) > 0
        except Exception:  # noqa: BLE001
            return False
    try:
        top = drv.kb_max()
    except Exception:  # noqa: BLE001
        top = None
    return {"battery_mode": _works(drv.battery_mode),
            "fn_lock": _works(drv.fn_lock),
            "win_key_lock": flag("IsSupportDisableWinKey"),
            "touchpad_lock": flag("IsSupportDisableTP"),
            "keyboard_backlight": top,
            "keyboard_lighting": lighting_ok(wmi, top)}


# ---- Lenovo's lighting interface for the keyboard light ----------------------------------

def _int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def lighting_level(wmi) -> int:
    """Keyboard light level as the lighting interface reports it, on the driver's 0-based
    scale (the interface counts from 1: 1 = off)."""
    out = wmi.call(LIGHTING, "Get_Lighting_Current_Status", Lighting_ID=KEYBOARD_LIGHT)
    level = out.get("Current_Brightness_Level")
    if not _int(level):
        raise WmiError(f"unexpected lighting status: {out}")
    return level - 1


def lighting_ok(wmi, top) -> bool:
    """Use the lighting interface only where it describes the same light as the driver:
    lighting ID 0 with exactly one more level than the driver's top level (1-based), and
    a current level that can be read."""
    if not _int(top) or top < 1:
        return False
    try:
        row = next((r for r in wmi.instances(LIGHTING_DATA)
                    if r.get("Lighting_Id") == KEYBOARD_LIGHT), None)
        if row is None or row.get("Brightness_Level") != top + 1:
            return False
        return 0 <= lighting_level(wmi) <= top
    except Exception:  # noqa: BLE001 - no lighting interface: the driver alone is used
        return False


def _lighting_out_of_step(wmi, sup: dict, level: int) -> bool:
    if not sup.get("keyboard_lighting"):
        return False
    try:
        return lighting_level(wmi) != level
    except Exception:  # noqa: BLE001
        return False


def _put_keyboard(level: int, wmi, drv, sup: dict) -> dict:
    """Set the light the way Lenovo's own software does, so Fn+Space carries on from the
    new level; then make sure the driver reports it as well. Returns journal details."""
    info = {"via": "driver"}
    if sup.get("keyboard_lighting"):
        try:
            wmi.call(LIGHTING, "Set_Lighting_Current_Status", Lighting_ID=KEYBOARD_LIGHT,
                     Current_State_Type=0, Current_Brightness_Level=level + 1)
            info["via"] = "lighting"
        except Exception as e:  # noqa: BLE001 - the driver below still sets the light
            info["lighting_error"] = str(e)
    if info["via"] == "lighting":
        if _readback("keyboard_backlight", level, wmi, drv) != level:
            drv.set_kb_level(level)          # the interface took it, the light did not
            info["via"] = "lighting+driver"
    else:
        drv.set_kb_level(level)
    if sup.get("keyboard_lighting"):
        try:
            info["lighting_level"] = lighting_level(wmi)
        except Exception:  # noqa: BLE001
            info["lighting_level"] = None
    return info


def supported(sup: dict, key: str) -> bool:
    value = sup.get(key)
    return value is not None and value is not False


def get(key: str, wmi, drv):
    if key == "battery_mode":
        return drv.battery_mode()
    if key == "fn_lock":
        return drv.fn_lock()
    if key == "win_key_lock":
        return _gz(wmi, "GetWinKeyStatus") == 1
    if key == "touchpad_lock":
        return _gz(wmi, "GetTPStatus") == 1
    if key == "keyboard_backlight":
        return drv.kb_level()
    raise KeyError(key)


def _put(key: str, value, wmi, drv) -> None:
    if key == "battery_mode":
        drv.set_battery_mode(value)
    elif key == "fn_lock":
        drv.set_fn_lock(value)
    elif key == "win_key_lock":
        wmi.call(GZ, "SetWinKeyStatus", Data=1 if value else 0)
    elif key == "touchpad_lock":
        wmi.call(GZ, "SetTPStatus", Data=1 if value else 0)
    else:                    # the keyboard light has its own path: _put_keyboard
        raise KeyError(key)


def read(wmi, drv, sup: dict) -> dict:
    """Current value of each supported control; None where unsupported or unreadable."""
    out = {}
    for key in TARGETS:
        if not supported(sup, key):
            out[key] = None
            continue
        try:
            value = get(key, wmi, drv)
        except Exception:  # noqa: BLE001 - a polling read must never break the state
            value = None
        out[key] = {"level": value, "max": sup[key]} if key == "keyboard_backlight" else value
    return out


def check(key: str, value, sup: dict) -> None:
    """ValueError unless `value` is a valid setting for `key` on this laptop."""
    if key not in TARGETS:
        raise ValueError(f"unknown control {key}")
    if not supported(sup, key):
        raise ValueError(f"{TARGETS[key]} is not supported on this laptop")
    if key == "battery_mode":
        if value not in energy.BATTERY_MODES:
            raise ValueError(f"battery mode must be one of {', '.join(energy.BATTERY_MODES)}")
    elif key == "keyboard_backlight":
        top = sup[key]
        if type(value) is not int or not 0 <= value <= top:
            raise ValueError(f"keyboard backlight level must be 0-{top}")
    elif type(value) is not bool:
        raise ValueError(f"{TARGETS[key]} must be on or off")


def _readback(key: str, value, wmi, drv):
    readback = None
    for i in range(READBACK_TRIES):
        readback = get(key, wmi, drv)
        if readback == value:
            break
        if i + 1 < READBACK_TRIES:
            time.sleep(READBACK_DELAY_S)
    return readback


def set_value(key: str, value, wmi, drv, sup: dict, force: bool = False,
              action: str | None = None, raise_on_failure: bool = True) -> dict:
    action = action or f"set_{key}"
    target = TARGETS.get(key, key)
    try:
        check(key, value, sup)
    except ValueError as e:
        journal.record(action, target, None, value, None, status="blocked", error=str(e))
        raise
    old = get(key, wmi, drv)
    conflicts = safety.gate(action, target, old, value, force)
    safety.remember_original(key, old)
    details: dict = {}
    if old == value:
        if not (key == "keyboard_backlight" and _lighting_out_of_step(wmi, sup, value)):
            return journal.record(action, target, old, value, old, status="noop",
                                  conflicts=conflicts)
        # same light, but the lighting interface (and so Fn+Space) is on another level
        details["note"] = "Lenovo's lighting interface was on another level; set it again"
    try:
        if key == "keyboard_backlight":
            details.update(_put_keyboard(value, wmi, drv, sup))
        else:
            _put(key, value, wmi, drv)
        readback = _readback(key, value, wmi, drv)
    except Exception as e:  # noqa: BLE001 - driver errors are not WmiError subclasses
        entry = journal.record(action, target, old, value, None, status="failed",
                               conflicts=conflicts, error=str(e), **details)
        if not raise_on_failure:
            return entry
        raise WmiError(f"{target}: {e}") from e
    return journal.record(action, target, old, value, readback,
                          status="applied" if readback == value else "mismatch",
                          conflicts=conflicts, **details)


def restore(wmi, drv, sup: dict, force: bool = False, factory: bool = False) -> list[dict]:
    """Put back each control's value from before LOQsmith first changed it."""
    snap = safety.originals(needed=not factory)
    results = []
    for key in TARGETS:
        if key not in snap or not supported(sup, key):
            continue
        value = snap[key]
        try:
            check(key, value, sup)
        except ValueError as e:
            results.append(journal.record("restore", TARGETS[key], None, value, None,
                                          status="blocked", error=f"saved value: {e}"))
            continue
        results.append(set_value(key, value, wmi, drv, sup, force, action="restore",
                                 raise_on_failure=False))
    return results


def battery_info(wmi) -> dict | None:
    """Health, cycles and charge from Windows' battery classes (root\\WMI)."""
    def first(cls):
        rows = wmi.instances(cls)
        return rows[0] if rows else {}
    try:
        static, full = first("BatteryStaticData"), first("BatteryFullChargedCapacity")
        cycles, status = first("BatteryCycleCount"), first("BatteryStatus")
    except Exception:  # noqa: BLE001 - no battery, or the classes are not readable
        return None
    design, capacity = static.get("DesignedCapacity"), full.get("FullChargedCapacity")
    remaining = status.get("RemainingCapacity")
    info = {"design_mwh": design, "full_mwh": capacity, "cycles": cycles.get("CycleCount"),
            "on_ac": status.get("PowerOnline"), "charging": status.get("Charging")}
    if design and capacity:
        info["health_percent"] = round(100 * capacity / design, 1)
    if capacity and remaining is not None:
        info["percent"] = round(100 * remaining / capacity)
    return info
