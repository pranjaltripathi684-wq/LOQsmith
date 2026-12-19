# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Pause and resume Lenovo Vantage's background services, reversibly.

Lenovo Vantage keeps two Windows services running all the time, even with its window
closed: "Critical Service for Lenovo Vantage" (LenovoVantageService) and "System
Interface Foundation Service" (ImControllerService), which runs Vantage's plugins.
They can switch the power mode and other firmware settings behind LOQsmith's back,
so LOQsmith refuses changes while they run (see safety.gate).

Pausing sets both to Disabled, so Vantage cannot restart them, then stops them.
Before anything changes, each service's original start type (including delayed
start) and whether it was running are saved in the admin-only state folder; resume
puts back exactly that and deletes the record. Every step is journalled.

Rules that keep this safe inside a SYSTEM service:
  * only the services named in SERVICES are ever touched; names never come from a
    request, and resume ignores any other name found in the saved record
  * resume only ever sets automatic, manual or disabled start types
  * nothing is uninstalled; Vantage's files and settings stay as they are
"""
import datetime
import json

from . import journal

SERVICES = {
    "LenovoVantageService": "Critical Service for Lenovo Vantage",
    "ImControllerService": "System Interface Foundation Service",
}

AUTO, MANUAL, DISABLED = 2, 3, 4
START_NAMES = {0: "boot", 1: "system", AUTO: "automatic", MANUAL: "manual", DISABLED: "disabled"}
RECORD = "vantage_paused.json"


def _record_path():
    return journal.STATE_DIR / RECORD


def _load() -> dict | None:
    path = _record_path()
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("services"), dict) else None


def _save(data: dict) -> None:
    journal.STATE_DIR.mkdir(parents=True, exist_ok=True)
    _record_path().write_text(json.dumps(data, indent=2), encoding="utf-8")


def is_paused() -> bool:
    return _load() is not None


def describe(info: dict | None) -> str:
    if info is None:
        return "not installed"
    start = START_NAMES.get(info["start"], str(info["start"]))
    if info["start"] == AUTO and info.get("delayed"):
        start += " (delayed)"
    return f"{start}, {info['state']}"


def _label(name: str, info: dict | None = None) -> str:
    return f"{(info or {}).get('display') or SERVICES[name]} ({name})"


def status(ctl) -> dict:
    rec = _load()
    services = []
    for name in SERVICES:
        info = ctl.query(name)
        services.append({"name": name, "display": (info or {}).get("display") or SERVICES[name],
                         "installed": info is not None,
                         "running": bool(info and info["running"]),
                         "now": describe(info)})
    return {"paused": rec is not None, "paused_at": (rec or {}).get("paused_at"),
            "services": services}


def pause(ctl) -> list[dict]:
    """Disable and stop Vantage's services. Returns one journal entry per service."""
    present = {name: info for name in SERVICES if (info := ctl.query(name)) is not None}
    if not present:
        return []
    rec = _load() or {"paused_at": datetime.datetime.now().astimezone()
                      .isoformat(timespec="seconds"), "services": {}}
    for name, info in present.items():
        # pausing twice must not overwrite the original with "disabled"
        rec["services"].setdefault(name, {"start": info["start"],
                                          "delayed": bool(info.get("delayed")),
                                          "running": bool(info["running"])})
    _save(rec)  # before changing anything, so whatever happens next can be undone
    entries = []
    for name, info in present.items():
        if info["start"] == DISABLED and not info["running"]:
            entries.append(journal.record("vantage_pause", _label(name, info), describe(info),
                                          "disabled, stopped", describe(info), status="noop"))
            continue
        try:
            if info["start"] != DISABLED:
                ctl.set_start(name, DISABLED, False)
            if info["running"]:
                ctl.stop(name)
            after = ctl.query(name)
            ok = after is not None and after["start"] == DISABLED and not after["running"]
            entries.append(journal.record("vantage_pause", _label(name, info), describe(info),
                                          "disabled, stopped", describe(after),
                                          status="applied" if ok else "mismatch"))
        except Exception as e:  # noqa: BLE001 - record it and carry on with the next one
            entries.append(journal.record("vantage_pause", _label(name, info), describe(info),
                                          "disabled, stopped", None, status="failed",
                                          error=str(e)))
    return entries


def resume(ctl) -> list[dict]:
    """Put back each service's original start type and state; forget the record."""
    rec = _load()
    if rec is None:
        return []
    entries, done = [], True
    for name, orig in rec["services"].items():
        if name not in SERVICES or not isinstance(orig, dict):
            continue  # never touch anything else, whatever the file says
        start = orig.get("start")
        delayed = bool(orig.get("delayed")) and start == AUTO
        wanted = describe({"start": start, "delayed": delayed,
                           "state": "running" if orig.get("running") else "stopped"})
        if type(start) is not int or start not in (AUTO, MANUAL, DISABLED):
            done = False
            entries.append(journal.record("vantage_resume", _label(name), None, wanted, None,
                                          status="failed", error="saved start type is invalid"))
            continue
        info = ctl.query(name)
        if info is None:   # uninstalled since: nothing left to restore
            entries.append(journal.record("vantage_resume", _label(name), None, wanted,
                                          "not installed", status="noop"))
            continue
        try:
            ctl.set_start(name, start, delayed)
            if orig.get("running") and not info["running"]:
                ctl.start(name)
            after = ctl.query(name)
            ok = (after is not None and after["start"] == start
                  and (after["running"] or not orig.get("running")))
            done = done and ok
            entries.append(journal.record("vantage_resume", _label(name, info), describe(info),
                                          wanted, describe(after),
                                          status="applied" if ok else "mismatch"))
        except Exception as e:  # noqa: BLE001
            done = False
            entries.append(journal.record("vantage_resume", _label(name, info), describe(info),
                                          wanted, None, status="failed", error=str(e)))
    if done:
        _record_path().unlink(missing_ok=True)
    return entries


class WindowsServices:  # pragma: no cover - Windows only
    """The few Service Control Manager calls pause/resume need (pywin32)."""

    STATES = {1: "stopped", 2: "starting", 3: "stopping", 4: "running",
              5: "resuming", 6: "pausing", 7: "paused"}
    WAIT_S = 20

    def _open(self, name: str, access: int):
        import win32service
        scm = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT)
        try:
            return scm, win32service.OpenService(scm, name, access)
        except Exception:
            win32service.CloseServiceHandle(scm)
            raise

    def _close(self, scm, handle) -> None:
        import win32service
        win32service.CloseServiceHandle(handle)
        win32service.CloseServiceHandle(scm)

    def query(self, name: str) -> dict | None:
        import pywintypes
        import win32service
        try:
            scm, h = self._open(name, win32service.SERVICE_QUERY_CONFIG
                                | win32service.SERVICE_QUERY_STATUS)
        except pywintypes.error as e:
            if e.winerror == 1060:          # ERROR_SERVICE_DOES_NOT_EXIST
                return None
            raise
        try:
            cfg = win32service.QueryServiceConfig(h)
            code = win32service.QueryServiceStatus(h)[1]
            try:
                delayed = bool(win32service.QueryServiceConfig2(
                    h, win32service.SERVICE_CONFIG_DELAYED_AUTO_START_INFO))
            except pywintypes.error:
                delayed = False
            return {"display": cfg[8], "start": cfg[1], "delayed": delayed,
                    "state": self.STATES.get(code, str(code)), "running": code != 1}
        finally:
            self._close(scm, h)

    def set_start(self, name: str, start: int, delayed: bool) -> None:
        import win32service
        scm, h = self._open(name, win32service.SERVICE_CHANGE_CONFIG)
        try:
            no = win32service.SERVICE_NO_CHANGE
            win32service.ChangeServiceConfig(h, no, start, no, None, None, 0, None, None,
                                             None, None)
            if start == AUTO:
                win32service.ChangeServiceConfig2(
                    h, win32service.SERVICE_CONFIG_DELAYED_AUTO_START_INFO, bool(delayed))
        finally:
            self._close(scm, h)

    def _wait(self, h, target: int) -> None:
        import time
        import win32service
        end = time.monotonic() + self.WAIT_S
        while win32service.QueryServiceStatus(h)[1] != target and time.monotonic() < end:
            time.sleep(0.25)

    def stop(self, name: str) -> None:
        import pywintypes
        import win32service
        scm, h = self._open(name, win32service.SERVICE_STOP | win32service.SERVICE_QUERY_STATUS)
        try:
            try:
                win32service.ControlService(h, win32service.SERVICE_CONTROL_STOP)
            except pywintypes.error as e:
                if e.winerror != 1062:      # ERROR_SERVICE_NOT_ACTIVE: already stopped
                    raise
            self._wait(h, 1)
        finally:
            self._close(scm, h)

    def start(self, name: str) -> None:
        import pywintypes
        import win32service
        scm, h = self._open(name, win32service.SERVICE_START | win32service.SERVICE_QUERY_STATUS)
        try:
            try:
                win32service.StartService(h, None)
            except pywintypes.error as e:
                if e.winerror != 1056:      # ERROR_SERVICE_ALREADY_RUNNING
                    raise
            self._wait(h, 4)
        finally:
            self._close(scm, h)
