# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Multi-step operations shared by the CLI and the tray app."""
from . import fans, power, safety, tuning
from .wmi_client import WmiClient


def bios_version() -> str:
    return str(WmiClient("root\\cimv2").instances("Win32_BIOS")[0].get("SMBIOSBIOSVersion"))


def restore_all(wmi: WmiClient, bios: str, force: bool = False,
                factory: bool = False) -> list[dict]:
    """Fan table (if the format is verified), tunables, then the original power mode."""
    results = []
    snap = (safety.load_snapshot() or {}).get("values", {})
    if "fan_table:1/1" in snap and not factory and fans.is_verified(bios):
        if power.get_mode(wmi) != power.CUSTOM:
            results.append(power.set_mode_value(wmi, power.CUSTOM, force, action="restore"))
        results.append(fans.restore_table(wmi, snap["fan_table:1/1"], force=force))
    results.extend(tuning.restore(wmi, force=force, factory=factory))
    return results
