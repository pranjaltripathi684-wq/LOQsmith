# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Thin wrapper over Lenovo's ACPI-WMI classes (root\\WMI).

Only typed, named calls go through here: callers pass a class name, a method
name and named inputs. There is no generic "run anything" entry point.
"""
import threading

import pythoncom
import win32com.client


class WmiError(RuntimeError):
    pass


def com_init() -> None:
    """Initialise COM for this thread. The service already initialises its threads as
    multi-threaded (so one WMI connection can be shared under a lock); a second
    initialisation in another mode is harmless and ignored."""
    try:
        pythoncom.CoInitialize()
    except pythoncom.com_error:
        pass


class WmiClient:
    """One connection to Windows' WMI service. If that service restarts, the connection is dead
    for good, so after a failure the next call makes a new one (about 5 ms). The call that failed
    is never repeated here: the firmware may have carried it out."""

    def __init__(self, namespace: str = "root\\WMI"):
        self._owner = threading.get_ident()
        self._namespace = namespace
        com_init()
        self._connect()

    def _connect(self) -> None:
        try:
            loc = win32com.client.Dispatch("WbemScripting.SWbemLocator")
            self.svc = loc.ConnectServer(".", self._namespace)
        except Exception as e:  # noqa: BLE001
            raise WmiError(f"cannot open {self._namespace}: {e}") from e
        self._watchers = {}

    def _connection(self):
        self._check_thread()
        if self.svc is None:
            self._connect()
        return self.svc

    def _failed(self, message: str) -> WmiError:
        self.svc = None                 # the next call makes a new connection
        return WmiError(message)

    def _check_thread(self) -> None:
        # COM objects belong to the thread that created them; using them elsewhere
        # fails with a cryptic RPC_E_WRONG_THREAD. Say what actually went wrong.
        if threading.get_ident() != getattr(self, "_owner", threading.get_ident()):
            raise WmiError("internal error: a WMI connection was used from a different "
                           "thread than the one that created it")

    def has_class(self, cls: str) -> bool:
        svc = self._connection()
        try:
            svc.Get(cls)
            return True
        except Exception:  # noqa: BLE001
            self.svc = None
            return False

    def _instance(self, cls: str):
        svc = self._connection()
        try:
            insts = list(svc.InstancesOf(cls))
        except Exception as e:  # noqa: BLE001
            raise self._failed(f"{cls}: cannot list instances ({e}). Is the Lenovo "
                               "Gaming Feature / Energy Management driver installed?") from e
        if not insts:
            raise WmiError(f"{cls}: no instance found")
        return insts[0]

    def in_params(self, cls: str, method: str) -> list[str]:
        svc = self._connection()
        try:
            ip = svc.Get(cls).Methods_(method).InParameters
            return [p.Name for p in ip.Properties_] if ip is not None else []
        except Exception as e:  # noqa: BLE001
            raise self._failed(f"{cls}.{method}: cannot read its inputs ({e})") from e

    def call(self, cls: str, method: str, **inputs) -> dict:
        inst = self._instance(cls)
        try:
            if inputs:
                ip = self.svc.Get(cls).Methods_(method).InParameters.SpawnInstance_()
                for k, v in inputs.items():
                    ip.Properties_(k).Value = v
                out = inst.ExecMethod_(method, ip)
            else:
                out = inst.ExecMethod_(method)
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            if "denied" in msg.lower() or "0x80041003" in msg:
                msg += "  (try an admin terminal)"
            raise self._failed(f"{cls}.{method} failed: {msg}") from e
        if out is None:
            return {}
        return {p.Name: p.Value for p in out.Properties_}

    def instances(self, cls: str) -> list[dict]:
        svc = self._connection()
        rows = []
        try:
            for o in svc.InstancesOf(cls):
                rows.append({p.Name: p.Value for p in o.Properties_})
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            if "denied" in msg.lower() or "0x80041003" in msg or "-2147217405" in msg:
                raise self._failed(f"{cls}: access denied. Run this from an admin terminal.") from e
            raise self._failed(f"{cls}: cannot read instances ({msg})") from e
        return rows

    def next_event(self, cls: str, timeout_ms: int):
        """Block until one event of `cls` arrives; returns its properties or None."""
        svc = self._connection()
        try:
            if cls not in self._watchers:
                self._watchers[cls] = svc.ExecNotificationQuery(f"SELECT * FROM {cls}")
            ev = self._watchers[cls].NextEvent(timeout_ms)
        except Exception as e:  # noqa: BLE001
            if "0x80043001" in str(e) or "timed out" in str(e).lower():
                return None
            raise self._failed(f"event wait on {cls} failed: {e}") from e
        return {p.Name: p.Value for p in ev.Properties_}
