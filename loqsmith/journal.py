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
  restore, watchdog_revert, external_mode_change, originals_lost
"""
import contextlib
import contextvars
import datetime
import getpass
import json
import os
from pathlib import Path

_BASE = Path(os.environ.get("LOCALAPPDATA", Path.home()))
# The service sets LOQSMITH_STATE_DIR to %ProgramData%\LOQsmith (writable only by
# SYSTEM/Administrators, readable by users), so the journal cannot be edited by the
# programs whose changes it records.
STATE_DIR = Path(os.environ["LOQSMITH_STATE_DIR"]) if os.environ.get("LOQSMITH_STATE_DIR") \
    else _BASE / "LOQsmith"
JOURNAL = STATE_DIR / "journal.jsonl"

# Who asked for the change. The service sets this per request to the calling
# program (exe, pid, user), so every entry says which app changed the hardware.
_SOURCE: contextvars.ContextVar[str] = contextvars.ContextVar("source", default="loqsmith")


@contextlib.contextmanager
def attributed(source: str):
    token = _SOURCE.set(source)
    try:
        yield
    finally:
        _SOURCE.reset(token)


# Why a change was asked for (e.g. "Rule: On battery"), added to every entry made meanwhile
_REASON: contextvars.ContextVar[str | None] = contextvars.ContextVar("reason", default=None)


@contextlib.contextmanager
def because(reason: str | None):
    token = _REASON.set(reason)
    try:
        yield
    finally:
        _REASON.reset(token)


SHARED_STATE_DIR = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "LOQsmith"


def use_shared_state_if_installed() -> bool:
    """Once the service is installed, every LOQsmith process uses its journal and saved
    originals in ProgramData, so there is one history and one restore point."""
    try:
        installed = SHARED_STATE_DIR.is_dir()
    except OSError:          # unreadable: behave as if not installed
        installed = False
    if os.environ.get("LOQSMITH_STATE_DIR") or not installed:
        return False
    set_state_dir(SHARED_STATE_DIR)
    return True


def set_state_dir(path) -> None:
    """Point the journal (and snapshot / fan-format files) at another directory."""
    global STATE_DIR, JOURNAL
    STATE_DIR = Path(path)
    JOURNAL = STATE_DIR / "journal.jsonl"
    from . import fans, safety  # late import: both depend on this module
    safety.STATE_DIR = STATE_DIR
    safety.SNAPSHOT = STATE_DIR / "snapshot.json"
    fans.VERIFIED = STATE_DIR / "fan_format.json"

# Carry over the journal and snapshot from before the project was renamed.
_LEGACY = _BASE / "loqhub"
if _LEGACY.is_dir() and not STATE_DIR.exists() and not os.environ.get("LOQSMITH_STATE_DIR"):
    try:
        _LEGACY.rename(STATE_DIR)
    except OSError:
        pass
OK_STATUSES = {"applied", "noop", "observed"}


def write_json(path: Path, data) -> None:
    """Save a file in one step: whatever happens, there is the old one or the new one. Written in
    place, a power cut halfway would leave half a file."""
    text = json.dumps(data, indent=2)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())            # else the new name can reach the disk before the content
    os.replace(tmp, path)


# Entries that could not be written yet, because the disk is full or a program keeps the file
# locked (being allowed to read it is enough for that). Requests are refused meanwhile, see
# safety.require_journal, so there are few. The limit is for a laptop LOQsmith was not tested on:
# there, every refusal is an entry too.
_waiting: list[bytes] = []
MAX_WAITING = 1000


def record(action: str, target: str, old=None, requested=None, readback=None,
           status: str = "applied", conflicts=None, error: str | None = None,
           source: str | None = None, **details) -> dict:
    """Append one entry. `details` adds extra facts (e.g. which interface was used);
    they never replace the standard fields. If it cannot be written now, `flush` does it later:
    the change it is about has been made, so this is no reason to report a failure."""
    entry = {
        "time": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "user": getpass.getuser(),
        "source": source or _SOURCE.get(),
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
    for key, value in details.items():
        entry.setdefault(key, value)
    if _REASON.get():
        entry.setdefault("reason", _REASON.get())
    if len(_waiting) < MAX_WAITING:
        _waiting.append((json.dumps(entry, default=str) + os.linesep).encode())
    with contextlib.suppress(OSError):
        flush()
    return entry


def flush() -> None:
    """Write the entries that are still waiting. Raises OSError while that is impossible."""
    if not _waiting:
        return
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with JOURNAL.open("a+b") as f:
        if f.tell():                        # A power cut can leave half a line or zeros at the
            f.seek(-1, os.SEEK_END)         # end. The next entry must not become a part of that.
            if f.read(1) != b"\n":
                f.write(b"\n")
        f.write(b"".join(_waiting))
    _waiting.clear()


def status_of(entry: dict) -> str:
    """Entries written before statuses existed only have `ok`."""
    return entry.get("status") or ("applied" if entry.get("ok") else "failed")


def tail(n: int = 20) -> list[dict]:
    """The last n entries, oldest first. A damaged line (see `flush`) is left out: it must not
    hide the others, or stop the watchdog, which reads them too."""
    if not JOURNAL.exists():
        return []
    entries: list[dict] = []
    for line in reversed(JOURNAL.read_text(encoding="utf-8", errors="replace").splitlines()):
        if len(entries) == n:
            break
        try:
            entry = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(entry, dict):
            entries.append(entry)
    return entries[::-1]
