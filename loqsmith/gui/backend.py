# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Firmware worker for the tray app.

Lives in its own QThread. Every firmware call goes through this object, so calls
are serialised (never two writes at once) and the UI never blocks on WMI. All
writes go through the same loqsmith functions as the CLI: same validation,
same journal, same restore.
"""
import time

from PySide6.QtCore import QObject, Signal, Slot

from .. import actions, fans, journal, power, safety, sensors, watchdog
from ..wmi_client import WmiClient, WmiError

FAN_CHOICES = ("lenovo", *fans.PRESETS)


class Backend(QObject):
    state = Signal(dict)          # periodic snapshot for the UI
    result = Signal(str, str)     # level ("ok" | "warn" | "error"), message
    busy = Signal(bool)
    alert = Signal(str, str)      # title, message (tray notification)

    def __init__(self, wmi_factory=WmiClient, bios_factory=actions.bios_version):
        super().__init__()
        self._wmi_factory = wmi_factory
        self._bios_factory = bios_factory
        self._wmi = None
        self._bios = None
        self.allow_override = False   # write even while Vantage/Legion services run
        self.gpu_details = False      # poll nvidia-smi (keeps the dGPU awake)
        self._conflicts: list[str] = []
        self._conflicts_at = 0.0
        self._hot = 0

    # ---- helpers -------------------------------------------------------------

    def _w(self) -> WmiClient:
        if self._wmi is None:
            self._wmi = self._wmi_factory()
        return self._wmi

    def _bios_version(self) -> str:
        if self._bios is None:
            self._bios = self._bios_factory()
        return self._bios

    def _report(self, label: str, entries) -> None:
        if isinstance(entries, dict):
            entries = [entries]
        statuses = [journal.status_of(e) for e in entries]
        if any(s in ("failed", "mismatch") for s in statuses):
            bad = next(e for e in entries if journal.status_of(e) in ("failed", "mismatch"))
            self.result.emit("error", f"{label}: the firmware did not accept "
                                      f"{bad.get('target', 'the change')}. Nothing else changed.")
        elif any(s == "blocked" for s in statuses):
            bad = next(e for e in entries if journal.status_of(e) == "blocked")
            self.result.emit("warn", f"{label}: refused. {bad.get('error') or ''}".strip())
        elif "applied" in statuses:
            self.result.emit("ok", f"{label} ✓")
        else:
            self.result.emit("ok", f"{label}: already set")

    def _run(self, label: str, fn) -> None:
        self.busy.emit(True)
        try:
            self._report(label, fn())
        except RuntimeError as e:      # blocked by a safety gate (conflicts, not verified)
            self.result.emit("warn", f"{label}: {str(e).splitlines()[0]}")
        except ValueError as e:        # refused: outside firmware limits
            self.result.emit("warn", f"{label}: {e}")
        except WmiError as e:
            self.result.emit("error", f"{label}: {e}")
        finally:
            self.busy.emit(False)
            self.refresh()

    # ---- slots (called from the UI thread via queued signals) ---------------

    @Slot()
    def refresh(self) -> None:
        try:
            w = self._w()
            mode = power.get_mode(w)
            s = sensors.read(w, include_nvidia=self.gpu_details)
            now = time.monotonic()
            if now - self._conflicts_at > 10:
                self._conflicts = safety.running_conflicts()
                self._conflicts_at = now
            try:
                levels = fans.get_table(w, 1, 1)["fan"]
            except (WmiError, KeyError):
                levels = None
            self._watchdog(w, mode, s)
            self.state.emit({
                "mode": mode,
                "mode_name": power.name_of(mode),
                "sensors": s,
                "fan_levels": levels,
                "fan_choice": self._fan_choice(w, levels),
                "conflicts": list(self._conflicts),
                "allow_override": self.allow_override,
            })
        except Exception as e:  # noqa: BLE001 - never let polling kill the worker
            self.result.emit("error", f"Could not read the hardware: {e}")

    def _fan_choice(self, w, levels) -> str | None:
        if not levels:
            return None
        for name, preset in fans.PRESETS.items():
            if levels == preset:
                return name
        try:
            if levels == fans.baseline(w):
                return "lenovo"
        except (WmiError, KeyError):
            pass
        return "custom"

    def _watchdog(self, w, mode: int, s: dict) -> None:
        """Same rule as `loqsmith guard`, running whenever the tray app is open."""
        cpu, gpu = s.get("cpu_temp_c") or 0, s.get("gpu_temp_c") or 0
        hot = cpu >= watchdog.DEFAULT_CPU_MAX or gpu >= watchdog.DEFAULT_GPU_MAX
        self._hot = self._hot + 1 if hot else 0
        if self._hot >= 3 and mode == power.CUSTOM:
            power.set_mode_value(w, power.MODES["balanced"], force=True,
                                 action="watchdog_revert")
            self._hot = 0
            self.alert.emit("LOQsmith switched to Balanced",
                            f"CPU {cpu} C / GPU {gpu} C stayed too hot in Custom mode.")

    @Slot(str)
    def set_mode(self, name: str) -> None:
        self._run(f"{name.title()} mode",
                  lambda: power.set_mode(self._w(), name, force=self.allow_override))

    @Slot(str)
    def set_fans(self, choice: str) -> None:
        def do():
            w = self._w()
            if choice == "lenovo":
                return fans.restore_table(w, fans.baseline(w), force=self.allow_override)
            return fans.set_curve(w, fans.PRESETS[choice], self._bios_version(),
                                  force=self.allow_override)
        self._run("Lenovo fan curve" if choice == "lenovo" else f"{choice.title()} fan curve", do)

    @Slot()
    def restore_all(self) -> None:
        self._run("Restored original settings", lambda: actions.restore_all(
            self._w(), self._bios_version(), force=self.allow_override))

    @Slot(bool)
    def set_allow_override(self, allow: bool) -> None:
        self.allow_override = allow

    @Slot(bool)
    def set_gpu_details(self, on: bool) -> None:
        self.gpu_details = on
