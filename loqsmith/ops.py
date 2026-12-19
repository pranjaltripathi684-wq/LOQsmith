# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Every operation the apps can ask for, in one place.

`Hardware` talks to the firmware directly (needs admin). The service wraps one
Hardware instance and exposes these same methods over a pipe; the tray app uses
either Hardware (admin, no service) or the service client (normal user). Both
paths therefore run identical validation, journalling and restore code.

All firmware access goes through one lock, so the watchdog thread and requests
can never interleave writes.

It also pauses and resumes Lenovo Vantage's background services (vantage.py), and
the watchdog journals power-mode changes made outside LOQsmith (status "observed").

Errors follow one convention, which the service protocol preserves:
  RuntimeError  refused by a safety gate (conflicting software, format not verified)
  ValueError    refused because a value is outside the firmware's limits
  WmiError      the firmware call itself failed
"""
import contextlib
import datetime
import threading
import time

from . import actions, fans, journal, power, safety, sensors, tuning, vantage, watchdog
from .wmi_client import WmiClient, WmiError

FAN_CHOICES = ("lenovo", *fans.PRESETS)
CONFLICT_RECHECK_S = 10
# Source written on mode changes LOQsmith did not make
EXTERNAL = "outside LOQsmith: Fn+Q, Lenovo Vantage or the firmware"


class Hardware:
    def __init__(self, wmi_factory=WmiClient, bios_factory=actions.bios_version,
                 conflicts_fn=None, services_factory=None):
        self._wmi_factory = wmi_factory
        self._bios_factory = bios_factory
        self._conflicts_fn = conflicts_fn or (lambda: safety.running_conflicts())
        self._services_factory = services_factory or vantage.WindowsServices
        self._services = None
        self._known_mode: int | None = None   # last mode LOQsmith set or saw
        self._wmi = None
        self._bios = None
        self._conflicts: list[str] = []
        self._conflicts_at = 0.0
        self._hot = 0
        self.last_alert: list | None = None   # [unix time, message] of the last revert
        self.lock = threading.RLock()

    # ---- helpers -------------------------------------------------------------------

    def _w(self) -> WmiClient:
        if self._wmi is None:
            self._wmi = self._wmi_factory()
        return self._wmi

    def bios(self) -> str:
        if self._bios is None:
            self._bios = self._bios_factory()
        return self._bios

    def _svc(self):
        if self._services is None:
            self._services = self._services_factory()
        return self._services

    @contextlib.contextmanager
    def _writing(self):
        """Every write: under the lock, then re-read the mode so the watchdog can tell
        LOQsmith's own changes from everyone else's."""
        with self.lock:
            try:
                yield
            finally:
                self._rebaseline()

    def _rebaseline(self) -> None:
        try:
            self._known_mode = power.get_mode(self._w())
        except Exception:  # noqa: BLE001 - next watchdog tick starts a fresh baseline
            self._known_mode = None

    @staticmethod
    def _recently_written_by_loqsmith(mode: int) -> bool:
        """The CLI writes from its own process; its journal entry says it was us."""
        now = datetime.datetime.now().astimezone()
        for e in reversed(journal.tail(10)):
            if (e.get("target") == "power_mode" and e.get("readback") == mode
                    and e.get("status") in ("applied", "mismatch")):
                try:
                    age = (now - datetime.datetime.fromisoformat(e["time"])).total_seconds()
                except (KeyError, TypeError, ValueError):
                    continue
                if 0 <= age <= 15:
                    return True
        return False

    def _note_mode(self, mode) -> None:
        """Journal power-mode changes made outside LOQsmith (status "observed")."""
        if mode is None:
            return
        if (self._known_mode is not None and mode != self._known_mode
                and not self._recently_written_by_loqsmith(mode)):
            journal.record("external_mode_change", "power_mode", self._known_mode, None, mode,
                           status="observed", source=EXTERNAL)
        self._known_mode = mode

    def conflicts(self) -> list[str]:
        now = time.monotonic()
        if now - self._conflicts_at > CONFLICT_RECHECK_S:
            self._conflicts = self._conflicts_fn()
            self._conflicts_at = now
        return list(self._conflicts)

    def recheck_conflicts(self) -> list[str]:
        self._conflicts_at = 0.0
        return self.conflicts()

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

    # ---- reads ---------------------------------------------------------------------

    def state(self, gpu_details: bool = False) -> dict:
        with self.lock:
            w = self._w()
            mode = power.get_mode(w)
            s = sensors.read(w, include_nvidia=gpu_details)
            try:
                levels = fans.get_table(w, 1, 1)["fan"]
            except (WmiError, KeyError):
                levels = None
            return {
                "mode": mode,
                "mode_name": power.name_of(mode),
                "sensors": s,
                "fan_levels": levels,
                "fan_choice": self._fan_choice(w, levels),
                "conflicts": self.conflicts(),
                "vantage_paused": vantage.is_paused(),
                "last_alert": self.last_alert,
            }

    def details(self) -> dict:
        with self.lock:
            w = self._w()
            lims = tuning.limits(w)
            rows = []
            for key, (dev, feat) in tuning.KEYS.items():
                lim = lims.get((dev, feat))
                if not lim:
                    continue
                try:
                    current = tuning.get_value(w, lim["id"])
                except (WmiError, KeyError):
                    current = None
                allowed = None
                if lim["allowed"] is not None:
                    allowed = [v for v in lim["allowed"] if lim["min"] <= v <= lim["max"]]
                rows.append({"key": key, "current": current, "default": lim["default"],
                             "min": lim["min"], "max": lim["max"], "step": lim["step"],
                             "allowed": allowed, "writable": lim["writable"],
                             "note": tuning.NOTES.get(key)})
            fan: dict = {}
            try:
                fan["rpm"] = fans.custom_rpm(w)
                fan["levels"] = fans.get_table(w, 1, 1)["fan"]
                fan["baseline"] = fans.baseline(w)
                fan["temps"] = {f"Fan {r['fan']}, sensor {r['sensor']}": r["temps"]
                                for r in fans.firmware_tables(w) if r["mode"] == "custom"}
                fan["verified"] = fans.is_verified(self.bios())
            except (WmiError, KeyError, IndexError) as e:
                fan["error"] = str(e)
            return {"tuning": rows, "fan": fan,
                    "presets": {k: dict(v) for k, v in tuning.PRESETS.items()},
                    "fan_presets": {k: list(v) for k, v in fans.PRESETS.items()},
                    "mode_name": power.name_of(power.get_mode(w))}

    def journal(self, n: int = 200) -> list[dict]:
        return journal.tail(n)

    def vantage_status(self) -> dict:
        with self.lock:
            return vantage.status(self._svc())

    # ---- writes --------------------------------------------------------------------

    def set_mode(self, name: str, force: bool = False):
        with self._writing():
            return power.set_mode(self._w(), name, force=force)

    def set_features(self, changes: dict, force: bool = False):
        with self._writing():
            w = self._w()
            lims = tuning.limits(w)
            # validate everything first: either all changes are written or none
            for key, value in changes.items():
                lim = lims.get(tuning.KEYS[key])
                try:
                    if lim is None:
                        raise ValueError("not present on this firmware")
                    tuning.check_value(lim, int(value))
                except ValueError as e:
                    journal.record("set_feature", tuning.label(*tuning.KEYS[key]), None, value,
                                   None, status="blocked",
                                   error=f"batch of {len(changes)} refused: {e}")
                    raise ValueError(f"{key} = {value}: {e}. Nothing was changed.") from e
            return [tuning.set_feature(w, k, int(v), force=force, lims=lims)
                    for k, v in changes.items()]

    def tuning_preset(self, name: str, force: bool = False):
        with self._writing():
            return tuning.apply_preset(self._w(), name, force=force)

    def fan_preset(self, choice: str, force: bool = False):
        with self._writing():
            w = self._w()
            if choice == "lenovo":
                return fans.restore_table(w, fans.baseline(w), force=force)
            return fans.set_curve(w, fans.PRESETS[choice], self.bios(), force=force)

    def fan_curve(self, levels: list, force: bool = False):
        with self._writing():
            return fans.set_curve(self._w(), [int(v) for v in levels], self.bios(), force=force)

    def fan_verify(self, force: bool = False):
        with self._writing():
            e = fans.verify(self._w(), self.bios(), force=force)
            # before/after snapshots are large and only useful to the CLI
            return {k: v for k, v in e.items() if k not in ("before", "after")}

    def restore(self, force: bool = False, factory: bool = False):
        with self._writing():
            return actions.restore_all(self._w(), self.bios(), force=force, factory=factory)

    def vantage_pause(self) -> list[dict]:
        """Stop and disable Lenovo Vantage's background services (undo: vantage_resume)."""
        with self.lock:
            try:
                return vantage.pause(self._svc())
            finally:
                self.recheck_conflicts()

    def vantage_resume(self) -> list[dict]:
        with self.lock:
            try:
                return vantage.resume(self._svc())
            finally:
                self.recheck_conflicts()

    # ---- watchdog ------------------------------------------------------------------

    def watchdog_tick(self, st: dict | None = None) -> str | None:
        """Same rule as `loqsmith guard`. Returns a message when it reverted Custom mode."""
        with self.lock:
            st = st or self.state()
            self._note_mode(st.get("mode"))
            s = st.get("sensors") or {}
            cpu, gpu = s.get("cpu_temp_c") or 0, s.get("gpu_temp_c") or 0
            hot = cpu >= watchdog.DEFAULT_CPU_MAX or gpu >= watchdog.DEFAULT_GPU_MAX
            self._hot = self._hot + 1 if hot else 0
            if self._hot >= 3 and st.get("mode") == power.CUSTOM:
                power.set_mode_value(self._w(), power.MODES["balanced"], force=True,
                                     action="watchdog_revert")
                self._rebaseline()
                self._hot = 0
                msg = f"CPU {cpu} C / GPU {gpu} C stayed too hot in Custom mode."
                self.last_alert = [time.time(), msg]
                return msg
            return None
