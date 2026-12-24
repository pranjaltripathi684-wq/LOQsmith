# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Snapshot of original values, tested-laptop check, conflict detection, and the pre-write
gate."""
import ctypes
import datetime
import json
import os

import pythoncom
import win32com.client

from . import journal, machine
from .wmi_client import com_init
from .journal import STATE_DIR

SNAPSHOT = STATE_DIR / "snapshot.json"
DAMAGED = ".damaged"            # added to its name when it cannot be read any more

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


def require_journal() -> None:
    """Refuse a change that could not be written down, or while an earlier one is still waiting
    for that. So by locking the journal, a program can hide one change and no more, and that one
    only until the lock is gone or the service ends."""
    try:
        journal.flush()
        if journal.JOURNAL.exists():
            with journal.JOURNAL.open("ab"):
                pass
    except OSError as e:
        raise RuntimeError(f"Nothing was changed, because the journal cannot be written ({e}). "
                           "Is the disk full, or does a program keep that file locked?") from e


def gate(action: str, target: str, old, requested, force: bool) -> list[str]:
    """Call right before a write. Logs and raises if the write must not happen."""
    require_tested(action, target, old, requested)
    try:
        conflicts = running_conflicts()
    except Exception as e:  # noqa: BLE001
        if not force:
            raise
        conflicts = [f"not checked: {e}"]       # no answer would stop this write
    if conflicts and not force:
        journal.record(action, target, old, requested, None, status="blocked",
                       conflicts=conflicts, error="conflicting Lenovo software running")
        raise RuntimeError("Lenovo software that also controls these settings is running:\n  "
                           + "\n  ".join(conflicts)
                           + "\nStop it first, or pass --force to write anyway.")
    return conflicts


class OriginalsDamaged(RuntimeError):
    """snapshot.json is there, but its content is not."""


def load_snapshot() -> dict | None:
    """The settings from before LOQsmith's first change; None if it has not changed any."""
    if not SNAPSHOT.exists():
        return None
    try:
        snap = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
        if isinstance(snap["values"], dict):
            return snap
    except (ValueError, KeyError, TypeError):
        pass
    raise OriginalsDamaged(
        "The file with your original settings is damaged, so they cannot be put back. "
        "Nothing was changed. The firmware's own values for Custom mode: loqsmith restore --factory")


def originals(needed: bool = True) -> dict:
    """The saved values by key. A damaged file is an error only for those who need them."""
    try:
        return (load_snapshot() or {}).get("values", {})
    except OriginalsDamaged:
        if needed:
            raise
        return {}


def remember_original(key: str, value) -> None:
    """Record the value seen before LOQsmith first changed `key`. Never overwritten. A damaged
    file is set aside and a new one started; else it would stop every change, for good."""
    try:
        snap = load_snapshot()
    except OriginalsDamaged:
        aside = SNAPSHOT.with_name(SNAPSHOT.name + DAMAGED)
        os.replace(SNAPSHOT, aside)
        journal.record("originals_lost", "original settings", "saved", "damaged", status="failed",
                       error=f"The file is kept as {aside.name}. Restore can only go back to "
                             "how the laptop is set now")
        snap = None
    snap = snap or {
        "taken": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "values": {},
    }
    if key in snap["values"]:
        return
    snap["values"][key] = value
    journal.write_json(SNAPSHOT, snap)
