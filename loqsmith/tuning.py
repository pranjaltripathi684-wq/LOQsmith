# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Custom-mode tuning: CPU/GPU power and temperature limits.

Writes go through LENOVO_OTHER_METHOD.SetFeatureValue with the custom-mode
feature ID (mode byte 0xFF), because only custom-mode entries are marked
writable in LENOVO_CAPABILITY_DATA_01 on this firmware.

Every value is checked against the firmware's own limits before writing:
  * min/max from LENOVO_CAPABILITY_DATA_01
  * the allowed list from LENOVO_DISCRETE_DATA, when the firmware gives one
  * otherwise the step size (features with step 0 and no list are refused)
The value seen before LOQsmith's first change is saved for `restore`.
"""
from . import journal, power, safety
from .features import CAPS, decode, encode
from .wmi_client import WmiClient, WmiError

OTHER = "LENOVO_OTHER_METHOD"
DISCRETE = "LENOVO_DISCRETE_DATA"
CUSTOM_BYTE = 0xFF
WRITABLE_BIT = 0x04

# User-facing names -> (device, feature). Names are best guesses (see docs).
# 01.06 and 02.0B stay out until their meaning is known.
KEYS = {
    "cpu_sppt": (1, 1),   # CPU slow boost power limit (W)?
    "cpu_spl": (1, 2),    # CPU sustained power limit (W)?
    "cpu_fppt": (1, 3),   # CPU fast boost power limit (W)?
    "cpu_temp": (1, 4),   # CPU temperature limit (C)?
    "gpu_boost": (2, 1),  # GPU Dynamic Boost (W)?
    "gpu_tgp": (2, 2),    # GPU configurable TGP (W)?
    "gpu_temp": (2, 3),   # GPU temperature limit (C)?
    "gpu_aux": (2, 4),    # GPU-related limit (W)?
}
LABELS = {v: k for k, v in KEYS.items()}

# What hardware tests on LOQ 15ARP9 + RTX 3050 A showed (docs/, 2026-12-17).
NOTES = {
    "gpu_boost": "changes the NVIDIA driver's power limit immediately (60 -> 65 W tested)",
    "gpu_tgp": "stored by firmware, but the NVIDIA driver ignores it on RTX 3050 A",
}

# Presets only use values inside the firmware limits seen on LOQ 15ARP9.
# "cool" only lowers limits relative to Balanced, so a wrong guess about a
# feature's meaning can only make the laptop slower, not hotter.
PRESETS = {
    "cool": {"cpu_sppt": 45, "cpu_spl": 40, "cpu_fppt": 55, "gpu_boost": 10, "gpu_tgp": 50},
    # gpu_tgp is left out: tests showed it has no effect on the RTX 3050 A.
    "max-gpu": {"gpu_boost": 15, "gpu_temp": 87},
}


def limits(wmi: WmiClient) -> dict:
    """Custom-mode limits per (device, feature)."""
    out = {}
    for c in wmi.instances(CAPS):
        fid = c.get("IDs")
        if not isinstance(fid, int):
            continue
        dev, feat, mode, _ = decode(fid)
        if mode != CUSTOM_BYTE or (dev, feat) in out:
            continue
        out[(dev, feat)] = {
            "id": fid,
            "min": c.get("MinValue"), "max": c.get("MaxValue"), "step": c.get("Step"),
            "default": c.get("DefaultValue"),
            "writable": bool((c.get("Capability") or 0) & WRITABLE_BIT),
            "allowed": None,
        }
    try:
        discrete: dict = {}
        for d in wmi.instances(DISCRETE):
            discrete.setdefault(d.get("IDs"), []).append(d.get("Value"))
        for lim in out.values():
            if lim["id"] in discrete:
                lim["allowed"] = sorted(discrete[lim["id"]])
    except Exception:  # noqa: BLE001 - discrete list is optional
        pass
    return out


def check_value(lim: dict, value: int) -> None:
    if not lim["writable"]:
        raise ValueError("the firmware marks this setting read-only")
    if not lim["min"] <= value <= lim["max"]:
        raise ValueError(f"{value} is outside the firmware range {lim['min']}-{lim['max']}")
    if lim["allowed"] is not None:
        if value not in lim["allowed"]:
            ok = [v for v in lim["allowed"] if lim["min"] <= v <= lim["max"]]
            raise ValueError(f"{value} is not an allowed value; firmware allows {ok}")
    elif not lim["step"]:
        raise ValueError("firmware gives no step size or allowed list; refusing")
    elif (value - lim["min"]) % lim["step"]:
        raise ValueError(f"{value} is not on the firmware step of {lim['step']}")


def allowed_values(lim: dict) -> str:
    if lim["allowed"] is not None:
        vals = [v for v in lim["allowed"] if lim["min"] <= v <= lim["max"]]
        return ",".join(map(str, vals))
    if lim["step"]:
        return f"{lim['min']}-{lim['max']} step {lim['step']}"
    return "none"


def get_value(wmi: WmiClient, fid: int) -> int:
    return int(wmi.call(OTHER, "GetFeatureValue", IDs=fid)["value"])


def label(dev: int, feat: int) -> str:
    return f"{LABELS.get((dev, feat), 'feature')} ({dev:02X}.{feat:02X})"


def _ensure_custom(wmi: WmiClient, force: bool, action: str) -> None:
    if power.get_mode(wmi) != power.CUSTOM:
        power.set_mode_value(wmi, power.CUSTOM, force, action=action)
        if power.get_mode(wmi) != power.CUSTOM:
            raise RuntimeError("could not switch to Custom mode; nothing else was changed")


def _write(wmi: WmiClient, lim: dict, target: str, value: int, force: bool,
           action: str) -> dict:
    old = get_value(wmi, lim["id"])
    conflicts = safety.gate(action, target, old, value, force)
    dev, feat, _, _ = decode(lim["id"])
    safety.remember_original(f"feature:{dev:02X}.{feat:02X}", old)
    if old == value:
        return journal.record(action, target, old, value, old, status="noop",
                              conflicts=conflicts)
    try:
        wmi.call(OTHER, "SetFeatureValue", IDs=lim["id"], value=value)
        readback = get_value(wmi, lim["id"])
    except (WmiError, KeyError) as e:
        journal.record(action, target, old, value, None, status="failed",
                       conflicts=conflicts, error=str(e))
        raise WmiError(f"writing {target} failed: {e}") from e
    return journal.record(action, target, old, value, readback,
                          status="applied" if readback == value else "mismatch",
                          conflicts=conflicts)


def set_feature(wmi: WmiClient, key: str, value: int, force: bool = False,
                lims: dict | None = None, action: str = "set_feature") -> dict:
    if key not in KEYS:
        raise ValueError(f"unknown setting '{key}'; choose from {', '.join(KEYS)}")
    dev, feat = KEYS[key]
    target = label(dev, feat)
    lims = lims or limits(wmi)
    lim = lims.get((dev, feat))
    if lim is None:
        journal.record(action, target, None, value, None, status="blocked",
                       error="setting not present in firmware capability data")
        raise ValueError(f"{target} is not present on this firmware")
    try:
        check_value(lim, value)
    except ValueError as e:
        journal.record(action, target, None, value, None, status="blocked", error=str(e))
        raise ValueError(f"{target}: {e}") from e
    _ensure_custom(wmi, force, "enter_custom")
    return _write(wmi, lim, target, value, force, action)


def apply_preset(wmi: WmiClient, name: str, force: bool = False) -> list[dict]:
    if name not in PRESETS:
        raise ValueError(f"unknown preset '{name}'; choose from {', '.join(PRESETS)}")
    lims = limits(wmi)
    # Validate every value before writing any of them.
    for key, value in PRESETS[name].items():
        dev, feat = KEYS[key]
        lim = lims.get((dev, feat))
        try:
            if lim is None:
                raise ValueError("not present on this firmware")
            check_value(lim, value)
        except ValueError as e:
            journal.record("apply_preset", f"{name}: {label(dev, feat)}", None, value, None,
                           status="blocked", error=str(e))
            raise ValueError(f"preset '{name}' rejected, nothing was changed: "
                             f"{label(dev, feat)}: {e}") from e
    _ensure_custom(wmi, force, "enter_custom")
    return [_write(wmi, lims[KEYS[k]], label(*KEYS[k]), v, force, "apply_preset")
            for k, v in PRESETS[name].items()]


def restore(wmi: WmiClient, force: bool = False, factory: bool = False) -> list[dict]:
    """Put back the values seen before LOQsmith's first change (or firmware defaults)."""
    snap = (safety.load_snapshot() or {}).get("values", {})
    lims = limits(wmi)
    targets = {}
    if factory:
        for (dev, feat) in KEYS.values():
            lim = lims.get((dev, feat))
            if lim and lim["writable"]:
                targets[(dev, feat)] = lim["default"]
    else:
        for key, value in snap.items():
            if key.startswith("feature:"):
                dev, feat = (int(x, 16) for x in key.split(":")[1].split("."))
                targets[(dev, feat)] = value

    results = []
    if targets:
        _ensure_custom(wmi, force, "restore")
        for (dev, feat), value in targets.items():
            lim = lims.get((dev, feat))
            target = label(dev, feat)
            if lim is None or not lim["min"] <= value <= lim["max"]:
                results.append(journal.record("restore", target, None, value, None,
                                              status="blocked",
                                              error="value outside firmware range"))
                continue
            results.append(_write(wmi, lim, target, value, force, "restore"))

    mode = snap.get("power_mode", power.MODES["balanced"])
    if mode not in power.MODES.values():
        mode = power.MODES["balanced"]
    results.append(power.set_mode_value(wmi, mode, force, action="restore"))
    return results


def describe(wmi: WmiClient) -> list[dict]:
    lims = limits(wmi)
    rows = []
    for key, (dev, feat) in KEYS.items():
        lim = lims.get((dev, feat))
        if lim is None:
            continue
        try:
            current = get_value(wmi, lim["id"])
        except (WmiError, KeyError):
            current = None
        rows.append({"key": key, "id": f"{dev:02X}.{feat:02X}", "current": current,
                     "allowed": allowed_values(lim), "default": lim["default"],
                     "writable": lim["writable"]})
    return rows


__all__ = ["KEYS", "PRESETS", "limits", "check_value", "set_feature", "apply_preset",
           "restore", "describe", "encode"]
