# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Firmware tunables from LENOVO_CAPABILITY_DATA_01 (read-only in this module).

Feature IDs are 32-bit: device(8) | feature(8) | mode(8) | type(8).
Example: 0x0102FF00 = device 1 (CPU), feature 2, mode 0xFF (custom).

Names below are best guesses from the value ranges seen on a LOQ 15ARP9 and
from the Linux kernel lenovo-wmi-other driver naming. Verify before trusting.
"""
from .wmi_client import WmiClient, WmiError

CAPS = "LENOVO_CAPABILITY_DATA_01"
OTHER = "LENOVO_OTHER_METHOD"

MODE_IDS = {0x01: "quiet", 0x02: "balanced", 0x03: "performance",
            0xE0: "extreme", 0xFF: "custom"}
DEVICES = {0x01: "CPU", 0x02: "GPU"}
GUESSED_NAMES = {
    (1, 1): "CPU sPPT, slow boost limit (W)?",
    (1, 2): "CPU SPL, sustained limit (W)?",
    (1, 3): "CPU fPPT, fast boost limit (W)?",
    (1, 4): "CPU temperature limit (C)?",
    (1, 6): "CPU/APU limit (W)?",
    (1, 8): "CPU flag?",
    (2, 1): "GPU Dynamic Boost (W)?",
    (2, 2): "GPU configurable TGP (W)?",
    (2, 3): "GPU temperature limit (C)?",
    (2, 4): "GPU-related limit (W)?",
    (2, 5): "GPU state flag?",
    (2, 11): "GPU setting (0-15)?",
}
WRITABLE_BIT = 0x04  # set only on custom-mode entries on this BIOS (hypothesis)


def decode(fid: int):
    return (fid >> 24) & 0xFF, (fid >> 16) & 0xFF, (fid >> 8) & 0xFF, fid & 0xFF


def encode(dev: int, feat: int, mode: int, typ: int = 0) -> int:
    return (dev << 24) | (feat << 16) | (mode << 8) | typ


def read_all(wmi: WmiClient) -> dict:
    groups: dict = {}
    for c in wmi.instances(CAPS):
        fid = c.get("IDs")
        if not isinstance(fid, int):
            continue
        dev, feat, mode, _typ = decode(fid)
        g = groups.setdefault((dev, feat), {
            "name": GUESSED_NAMES.get((dev, feat), f"{DEVICES.get(dev, dev)} feature {feat}"),
            "min": c.get("MinValue"), "max": c.get("MaxValue"), "step": c.get("Step"),
            "modes": {},
        })
        mname = MODE_IDS.get(mode, hex(mode))
        if mname not in g["modes"]:  # firmware lists some IDs twice; keep the first
            g["modes"][mname] = {"default": c.get("DefaultValue"),
                                 "capability": c.get("Capability"),
                                 "writable": bool((c.get("Capability") or 0) & WRITABLE_BIT)}
    for (dev, feat), g in groups.items():
        try:
            out = wmi.call(OTHER, "GetFeatureValue", IDs=encode(dev, feat, 0xFF))
            g["current"] = out.get("value")
        except WmiError:
            g["current"] = None
    return groups
