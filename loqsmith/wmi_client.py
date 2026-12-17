# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Thin wrapper over Lenovo's ACPI-WMI classes (root\\WMI).

Only typed, named calls go through here: callers pass a class name, a method
name and named inputs. There is no generic "run anything" entry point.
"""
import pythoncom
import win32com.client


class WmiError(RuntimeError):
    pass


class WmiClient:
    def __init__(self, namespace: str = "root\\WMI"):
        pythoncom.CoInitialize()
        loc = win32com.client.Dispatch("WbemScripting.SWbemLocator")
        try:
            self.svc = loc.ConnectServer(".", namespace)
        except Exception as e:  # noqa: BLE001
            raise WmiError(f"cannot open {namespace}: {e}") from e

    def has_class(self, cls: str) -> bool:
        try:
            self.svc.Get(cls)
            return True
        except Exception:  # noqa: BLE001
            return False

    def _instance(self, cls: str):
        try:
            insts = list(self.svc.InstancesOf(cls))
        except Exception as e:  # noqa: BLE001
            raise WmiError(f"{cls}: cannot list instances ({e}). Is the Lenovo "
                           "Gaming Feature / Energy Management driver installed?") from e
        if not insts:
            raise WmiError(f"{cls}: no instance found")
        return insts[0]

    def in_params(self, cls: str, method: str) -> list[str]:
        ip = self.svc.Get(cls).Methods_(method).InParameters
        return [p.Name for p in ip.Properties_] if ip is not None else []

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
            raise WmiError(f"{cls}.{method} failed: {msg}") from e
        if out is None:
            return {}
        return {p.Name: p.Value for p in out.Properties_}

    def instances(self, cls: str) -> list[dict]:
        rows = []
        try:
            for o in self.svc.InstancesOf(cls):
                rows.append({p.Name: p.Value for p in o.Properties_})
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            if "denied" in msg.lower() or "0x80041003" in msg or "-2147217405" in msg:
                raise WmiError(f"{cls}: access denied. Run this from an admin terminal.") from e
            raise WmiError(f"{cls}: cannot read instances ({msg})") from e
        return rows

    def next_event(self, cls: str, timeout_ms: int):
        """Block until one event of `cls` arrives; returns its properties or None."""
        if not hasattr(self, "_watchers"):
            self._watchers = {}
        if cls not in self._watchers:
            self._watchers[cls] = self.svc.ExecNotificationQuery(f"SELECT * FROM {cls}")
        try:
            ev = self._watchers[cls].NextEvent(timeout_ms)
        except Exception as e:  # noqa: BLE001
            if "0x80043001" in str(e) or "timed out" in str(e).lower():
                return None
            raise WmiError(f"event wait on {cls} failed: {e}") from e
        return {p.Name: p.Value for p in ev.Properties_}
