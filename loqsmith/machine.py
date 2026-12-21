# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Is this a laptop LOQsmith has been tested on?

The setting numbers, driver codes and fan-table layout LOQsmith writes were worked out and
checked on one laptop model with one BIOS version. Another model, or a BIOS update, may
give the same numbers a different meaning. So on anything not in TESTED, LOQsmith only
reads: safety.gate refuses every firmware write, and neither "force" nor "allow changes
anyway" gets around it. To support another combination, test it on that hardware first
(docs/ describes how it was done for this one), then add it to TESTED.

Windows fills in HKLM/HARDWARE/DESCRIPTION/System/BIOS from the firmware at every
start, and only administrators can change it. If it cannot be read, LOQsmith also only
reads: not knowing is not the same as tested.
"""
from dataclasses import dataclass

KEY = r"HARDWARE\DESCRIPTION\System\BIOS"

# Lenovo machine type -> BIOS versions tested on real hardware
TESTED = {
    "83JC": {"PQCN31WW"},           # LOQ 15ARP9
}


@dataclass(frozen=True)
class Machine:
    maker: str
    type: str                       # Lenovo's four-character machine type, e.g. 83JC
    bios: str
    family: str = ""                # the name people know, e.g. LOQ 15ARP9

    def __str__(self) -> str:
        name = " ".join(x for x in (self.maker.title(), self.family) if x) or "unknown laptop"
        return f"{name}, type {self.type or '?'}, BIOS {self.bios or '?'}"


def read() -> Machine:  # pragma: no cover - Windows only
    import winreg

    def value(key, name):
        try:
            return str(winreg.QueryValueEx(key, name)[0]).strip()
        except FileNotFoundError:
            return ""
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, KEY) as key:
        return Machine(value(key, "SystemManufacturer"), value(key, "SystemProductName"),
                       value(key, "BIOSVersion"), value(key, "SystemFamily"))


def problem(m: Machine) -> str | None:
    """Why LOQsmith must not change settings on this machine; None if it may."""
    if m.maker.upper() != "LENOVO" or m.type.upper() not in TESTED:
        return (f"LOQsmith has not been tested on this laptop ({m}), so it can show its "
                "Lenovo settings but not change them.")
    if m.bios.upper() not in TESTED[m.type.upper()]:
        tested = ", ".join(sorted(TESTED[m.type.upper()]))
        return (f"LOQsmith has not been tested with this BIOS version ({m.bios or 'unknown'}; "
                f"tested: {tested}), so it can show "
                "Lenovo settings but not change them.")
    return None


_known: Machine | None = None


def current() -> Machine:
    """This machine; it cannot change while Windows runs, so it is read once."""
    global _known
    if _known is None:
        _known = read()
    return _known


def read_only_reason() -> str | None:
    """The one question every write asks. None: tested, writes are allowed."""
    try:
        return problem(current())
    except Exception as e:  # noqa: BLE001 - unknown machine: read only
        return (f"LOQsmith could not tell which laptop this is ({e}), so it can show "
                "Lenovo settings but not change them.")
