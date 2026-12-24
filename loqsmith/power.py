# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Power mode control via LENOVO_GAMEZONE_DATA (Get/SetSmartFanMode).

Confirmed on LOQ 15ARP9 (BIOS PQCN31WW) with Fn+Q events:
1 = quiet, 2 = balanced, 3 = performance, 255 = custom.
224 = extreme exists in the firmware tables but is not in the Fn+Q cycle,
so it is never set by LOQsmith.
"""
from . import journal, safety
from .wmi_client import WmiClient, WmiError

GZ = "LENOVO_GAMEZONE_DATA"
EVENT = "LENOVO_GAMEZONE_THERMAL_MODE_EVENT"

MODES = {"quiet": 1, "balanced": 2, "performance": 3, "custom": 255}
NAMES = {**{v: k for k, v in MODES.items()}, 224: "extreme"}
CUSTOM = MODES["custom"]


def name_of(value) -> str:
    return NAMES.get(value, f"unknown({value})")


def get_mode(wmi: WmiClient) -> int:
    out = wmi.call(GZ, "GetSmartFanMode")
    if "Data" not in out:
        raise WmiError(f"unexpected GetSmartFanMode output: {out}")
    return int(out["Data"])


def set_mode_value(wmi: WmiClient, target: int, force: bool = False,
                   action: str = "set_power_mode") -> dict:
    if target not in MODES.values():
        raise ValueError(f"refusing to set unsupported mode value {target}")
    old = get_mode(wmi)
    conflicts = safety.gate(action, "power_mode", old, target, force)

    params = wmi.in_params(GZ, "SetSmartFanMode")
    if len(params) != 1:
        journal.record(action, "power_mode", old, target, None, status="blocked",
                       conflicts=conflicts, error=f"unexpected SetSmartFanMode inputs {params}")
        raise WmiError(f"SetSmartFanMode expects inputs {params}; refusing to guess")

    try:
        safety.remember_original("power_mode", old)
    except OSError:                         # a full disk, or a program keeps the file locked
        if action != "watchdog_revert":     # the laptop is too hot: that cannot wait
            raise
    if old == target:
        return journal.record(action, "power_mode", old, target, old,
                              status="noop", conflicts=conflicts)
    try:
        wmi.call(GZ, "SetSmartFanMode", **{params[0]: target})
        readback = get_mode(wmi)
    except WmiError as e:
        journal.record(action, "power_mode", old, target, None, status="failed",
                       conflicts=conflicts, error=str(e))
        raise
    return journal.record(action, "power_mode", old, target, readback,
                          status="applied" if readback == target else "mismatch",
                          conflicts=conflicts)


def set_mode(wmi: WmiClient, mode: str, force: bool = False) -> dict:
    mode = mode.lower()
    if mode not in MODES:
        raise ValueError(f"mode must be one of {', '.join(MODES)}")
    return set_mode_value(wmi, MODES[mode], force)
