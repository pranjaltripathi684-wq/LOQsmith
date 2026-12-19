# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Worker for the tray app.

Lives in its own QThread so the UI never blocks. It drives one "hardware" object:
  * service.client.ServiceHardware - the normal case: the app runs as a normal user
    and every request goes to the LOQsmith service (which journals the caller);
  * ops.Hardware - fallback when no service is installed and the app runs as admin.
Both expose the same methods and raise the same exceptions, so this code doesn't care.
"""
from PySide6.QtCore import QObject, Signal, Slot

from .. import journal
from ..ops import Hardware
from ..wmi_client import WmiError

_UNSET = object()


class Backend(QObject):
    state = Signal(dict)          # periodic snapshot for the UI
    result = Signal(str, str)     # level ("ok" | "warn" | "error"), message
    busy = Signal(bool)
    alert = Signal(str, str)      # title, message (tray notification)
    details = Signal(dict)        # tunables + fan data for the full window

    def __init__(self, hardware=None, wmi_factory=None, bios_factory=None):
        super().__init__()
        if hardware is None:
            kw = {}
            if wmi_factory is not None:
                kw["wmi_factory"] = wmi_factory
            if bios_factory is not None:
                kw["bios_factory"] = bios_factory
            hardware = Hardware(**kw)
        self.hw = hardware
        self.via_service = bool(getattr(hardware, "uses_service", False))
        self.allow_override = False   # write even while Vantage/Legion services run
        self.gpu_details = False      # poll nvidia-smi (keeps the dGPU awake)
        self.details_wanted = False   # full window open: reload details after writes
        self._seen_alert = _UNSET

    # ---- helpers -------------------------------------------------------------

    def _report(self, label: str, entries) -> None:
        if isinstance(entries, dict):
            entries = [entries]
        if not entries:
            self.result.emit("ok", f"{label}: nothing to do")
            return
        statuses = [journal.status_of(e) for e in entries]
        if any(s in ("failed", "mismatch") for s in statuses):
            bad = next(e for e in entries if journal.status_of(e) in ("failed", "mismatch"))
            if str(bad.get("action", "")).startswith("vantage_"):
                self.result.emit("error", f"{label}: {bad.get('target')} did not change "
                                          f"({bad.get('error') or bad.get('readback')}).")
                return
            self.result.emit("error", f"{label}: the firmware did not accept "
                                      f"{bad.get('target', 'the change')}. Nothing else changed.")
        elif any(s == "blocked" for s in statuses):
            bad = next(e for e in entries if journal.status_of(e) == "blocked")
            self.result.emit("warn", f"{label}: refused. {bad.get('error') or ''}".strip())
        elif "applied" in statuses:
            self.result.emit("ok", f"{label} ✓")
        else:
            self.result.emit("ok", f"{label}: already set")

    def _run(self, label: str, fn, after=None) -> None:
        self.busy.emit(True)
        try:
            out = fn()
            self._report(label, out)
            if after:
                after(out)
        except WmiError as e:          # before RuntimeError: WmiError subclasses it
            self.result.emit("error", f"{label}: {e}")
        except RuntimeError as e:      # blocked by a safety gate (conflicts, not verified)
            self.result.emit("warn", f"{label}: {str(e).splitlines()[0]}")
        except ValueError as e:        # refused: outside firmware limits
            self.result.emit("warn", f"{label}: {e}")
        except Exception as e:  # noqa: BLE001 - e.g. the service stopped responding
            self.result.emit("error", f"{label}: {e}")
        finally:
            self.busy.emit(False)
            self.refresh()
            if self.details_wanted:
                self.load_details()

    # ---- slots (called from the UI thread via queued signals) ---------------

    @Slot()
    def refresh(self) -> None:
        try:
            st = self.hw.state(gpu_details=self.gpu_details)
            if not self.via_service:
                self.hw.watchdog_tick(st)            # the service runs its own
                st["last_alert"] = self.hw.last_alert
            alert = st.get("last_alert")
            if self._seen_alert is _UNSET:
                self._seen_alert = alert             # don't replay alerts from before launch
            elif alert and alert != self._seen_alert:
                self._seen_alert = alert
                self.alert.emit("LOQsmith switched to Balanced", alert[1])
            st["allow_override"] = self.allow_override
            st["via_service"] = self.via_service
            self.state.emit(st)
        except Exception as e:  # noqa: BLE001 - never let polling kill the worker
            self.result.emit("error", f"Could not read the hardware: {e}")

    @Slot()
    def recheck_conflicts(self) -> None:
        """Re-scan for Vantage/Legion services now instead of waiting up to 10 s."""
        try:
            self.hw.recheck_conflicts()
        finally:
            self.refresh()

    @Slot(str)
    def set_mode(self, name: str) -> None:
        self._run(f"{name.title()} mode",
                  lambda: self.hw.set_mode(name, force=self.allow_override))

    @Slot(str)
    def set_fans(self, choice: str) -> None:
        self._run("Lenovo fan curve" if choice == "lenovo" else f"{choice.title()} fan curve",
                  lambda: self.hw.fan_preset(choice, force=self.allow_override))

    @Slot()
    def restore_all(self) -> None:
        self._run("Restored original settings",
                  lambda: self.hw.restore(force=self.allow_override))

    @Slot(bool)
    def set_allow_override(self, allow: bool) -> None:
        self.allow_override = allow

    @Slot()
    def pause_vantage(self) -> None:
        self._run("Pause Lenovo Vantage", self.hw.vantage_pause)

    @Slot()
    def resume_vantage(self) -> None:
        self._run("Resume Lenovo Vantage", self.hw.vantage_resume)

    @Slot(bool)
    def set_gpu_details(self, on: bool) -> None:
        self.gpu_details = on

    # ---- full window -----------------------------------------------------------------

    @Slot(bool)
    def set_details_wanted(self, on: bool) -> None:
        self.details_wanted = on
        if on:
            self.load_details()

    @Slot()
    def load_details(self) -> None:
        try:
            self.details.emit(self.hw.details())
        except Exception as e:  # noqa: BLE001
            self.result.emit("error", f"Could not read settings: {e}")

    @Slot(dict)
    def set_features(self, changes: dict) -> None:
        self._run(f"{len(changes)} setting(s)",
                  lambda: self.hw.set_features(changes, force=self.allow_override))

    @Slot(str)
    def apply_tuning_preset(self, name: str) -> None:
        self._run(f"{name} preset", lambda: self.hw.tuning_preset(name, force=self.allow_override))

    @Slot(list)
    def set_fan_curve(self, levels: list) -> None:
        self._run("Fan curve", lambda: self.hw.fan_curve(levels, force=self.allow_override))

    @Slot()
    def verify_fans(self) -> None:
        def after(e):
            if e.get("changed"):
                self.alert.emit("Fan format NOT confirmed",
                                "LOQsmith switched to Balanced. Avoid Custom mode for now.")
        self._run("Fan format check", lambda: self.hw.fan_verify(force=self.allow_override),
                  after=after)
