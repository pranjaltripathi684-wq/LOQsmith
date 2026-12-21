# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Snapshot of original values, tested-laptop check, conflict detection, and the pre-write
gate."""
import ctypes
import datetime
import json

import pythoncom
import win32com.client

from . import journal, machine
from .wmi_client import com_init
from .journal import STATE_DIR

SNAPSHOT = STATE_DIR / "snapshot.json"

# Services known to write the same firmware settings. Matched as substrings of
# the service name or display name (case-insensitive).
CONFLICT_PATTERNS = ("vantage", "legion", "imcontroller", "system interface foundation")


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def running_conflicts() -> list[str]:
    com_init()
    loc = win32com.client.Dispatch("WbemScripting.SWbemLocator")
    cim = loc.ConnectServer(".", "root\\cimv2")
    found = []
    for s in cim.ExecQuery("SELECT Name, DisplayName, State FROM Win32_Service "
                           "WHERE State = 'Running'"):
        name, disp = (s.Name or ""), (s.DisplayName or "")
        if any(p in f"{name} {disp}".lower() for p in CONFLICT_PATTERNS):
            found.append(f"{disp} ({name})")
    return found


def require_tested(action: str, target: str, old=None, requested=None) -> None:
    """Refuse (and log) a change on a laptop or BIOS LOQsmith was not tested on. There is
    deliberately no way to force it (see machine.py)."""
    reason = machine.read_only_reason()
    if reason:
        journal.record(action, target, old, requested, None, status="blocked", error=reason)
        raise RuntimeError(reason)


def gate(action: str, target: str, old, requested, force: bool) -> list[str]:
    """Call right before a write. Logs and raises if the write must not happen."""
    require_tested(action, target, old, requested)
    conflicts = running_conflicts()
    if conflicts and not force:
        journal.record(action, target, old, requested, None, status="blocked",
                       conflicts=conflicts, error="conflicting Lenovo software running")
        raise RuntimeError("Lenovo software that also controls these settings is running:\n  "
                           + "\n  ".join(conflicts)
                           + "\nStop it first, or pass --force to write anyway.")
    return conflicts


def load_snapshot() -> dict | None:
    if SNAPSHOT.exists():
        return json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    return None


def remember_original(key: str, value) -> None:
    """Record the value seen before LOQsmith first changed `key`. Never overwritten."""
    snap = load_snapshot() or {
        "taken": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "values": {},
    }
    if key in snap["values"]:
        return
    snap["values"][key] = value
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    SNAPSHOT.write_text(json.dumps(snap, indent=2), encoding="utf-8")
