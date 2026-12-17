# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Append-only log of every hardware write attempt (JSON Lines).

Every attempt is recorded, including ones that were refused before writing.

status values:
  applied   written and read back as requested
  mismatch  written, but the read-back value differs
  failed    the firmware call raised an error
  blocked   refused before writing (conflicting software, invalid value, ...)
  noop      already at the requested value; nothing written
  observed  a change made by something else (Fn+Q, Vantage), seen by watch/guard

action values: set_power_mode, enter_custom, set_feature, apply_preset,
  restore, watchdog_revert, external_mode_change
"""
import datetime
import getpass
import json
import os
from pathlib import Path

_BASE = Path(os.environ.get("LOCALAPPDATA", Path.home()))
STATE_DIR = _BASE / "LOQsmith"
JOURNAL = STATE_DIR / "journal.jsonl"

# Carry over the journal and snapshot from before the project was renamed.
_LEGACY = _BASE / "loqhub"
if _LEGACY.is_dir() and not STATE_DIR.exists():
    try:
        _LEGACY.rename(STATE_DIR)
    except OSError:
        pass
OK_STATUSES = {"applied", "noop", "observed"}


def record(action: str, target: str, old=None, requested=None, readback=None,
           status: str = "applied", conflicts=None, error: str | None = None,
           source: str = "loqsmith") -> dict:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    entry = {
        "time": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "user": getpass.getuser(),
        "source": source,
        "action": action,
        "target": target,
        "old": old,
        "requested": requested,
        "readback": readback,
        "status": status,
        "ok": status in OK_STATUSES,
        "conflicts": conflicts or [],
        "error": error,
    }
    with JOURNAL.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, default=str) + "\n")
    return entry


def status_of(entry: dict) -> str:
    """Entries written before statuses existed only have `ok`."""
    return entry.get("status") or ("applied" if entry.get("ok") else "failed")


def tail(n: int = 20) -> list[dict]:
    if not JOURNAL.exists():
        return []
    lines = JOURNAL.read_text(encoding="utf-8").splitlines()[-n:]
    return [json.loads(line) for line in lines if line.strip()]
