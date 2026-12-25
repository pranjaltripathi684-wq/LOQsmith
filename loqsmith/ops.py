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
  RuntimeError  refused by a safety gate (laptop not tested, conflicting software, format
                not verified)
  ValueError    refused because a value is outside the firmware's limits
  WmiError      the firmware call itself failed
"""
import contextlib
import datetime
import threading
import time

from . import (actions, devices, display, energy, fans, journal, machine, power, safety,
               sensors, tuning, vantage, watchdog)
from .wmi_client import WmiClient, WmiError

FAN_CHOICES = ("lenovo", *fans.PRESETS)
CONFLICT_RECHECK_S = 10
BATTERY_INFO_S = 15
# Source written on mode changes LOQsmith did not make
EXTERNAL = "outside LOQsmith: Fn+Q, Lenovo Vantage or the firmware"
EXTERNAL_KEYBOARD = "outside LOQsmith: Fn+Space, Lenovo Vantage or the firmware"


class Hardware:
    def __init__(self, wmi_factory=WmiClient, bios_factory=actions.bios_version,
                 conflicts_fn=None, services_factory=None, energy_factory=None):
        self._wmi_factory = wmi_factory
        self._bios_factory = bios_factory
        self._conflicts_fn = conflicts_fn or (lambda: safety.running_conflicts())
        self._services_factory = services_factory or vantage.WindowsServices
        self._services = None
        self._energy_factory = energy_factory or energy.EnergyDriver
        self._energy_drv = None
        self._support: dict | None = None
        self._panel_ids: list | None = None
        self._gpu = sensors.GpuDetails()
        self._battery: tuple = (0.0, None)
        self._known_mode: int | None = None   # last mode LOQsmith set or saw
        self._known_battery: str | None = None
        self._known_kb: int | None = None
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

    def _energy(self):
        if self._energy_drv is None:
            self._energy_drv = self._energy_factory()
        return self._energy_drv

    def support(self) -> dict:
        """Which everyday controls this laptop has (checked once)."""
        if self._support is None:
            self._support = devices.detect(self._w(), self._energy())
        return self._support

    def panel_ids(self) -> list:
        """Until this is known, the app takes the main screen for the built-in one."""
        if not self._panel_ids:
            try:
                self._panel_ids = display.internal_panel_ids(self._w())
            except Exception:  # noqa: BLE001 - asked again next time
                return []
        return self._panel_ids

    def battery(self) -> dict | None:
        at, info = self._battery
        if info is None or time.monotonic() - at > BATTERY_INFO_S:
            info = devices.battery_info(self._w())
            self._battery = (time.monotonic(), info)
        return info

    def _battery_mode_now(self) -> str | None:
        try:
            return self._energy().battery_mode() if self.support()["battery_mode"] else None
        except Exception:  # noqa: BLE001
            return None

    def _kb_level_now(self) -> int | None:
        try:
            if not devices.supported(self.support(), "keyboard_backlight"):
                return None
            return self._energy().kb_level()
        except Exception:  # noqa: BLE001
            return None

    def _svc(self):
        if self._services is None:
            self._services = self._services_factory()
        return self._services

    @contextlib.contextmanager
    def _writing(self, action: str, requested=None):
        """Every write: refused as a whole on a laptop LOQsmith was not tested on (before
        any firmware call) and while the journal cannot be written, then under the lock, then
        re-read the mode so the watchdog can tell LOQsmith's own changes from everyone
        else's."""
        safety.require_tested(action, "Lenovo settings", None, requested)
        with self.lock:
            safety.require_journal()
            try:
                yield
            finally:
                self._rebaseline()

    def _rebaseline(self) -> None:
        try:
            self._known_mode = power.get_mode(self._w())
        except Exception:  # noqa: BLE001 - next watchdog tick starts a fresh baseline
            self._known_mode = None
        self._known_battery = self._battery_mode_now() if self._support is not None else None
        self._known_kb = self._kb_level_now() if self._support is not None else None

    @staticmethod
    def _recently_written_by_loqsmith(value, target: str = "power_mode") -> bool:
        """Was this change LOQsmith's own, written from another process (an admin CLI
        without the service)? Only the latest entry for the setting counts: matching any
        recent entry hid Fn+Space presses that landed on a level LOQsmith had set a few
        seconds earlier (seen on the LOQ 15ARP9 with 0.7.1)."""
        latest = next((e for e in reversed(journal.tail(20)) if e.get("target") == target),
                      None)
        if (latest is None or latest.get("readback") != value
                or latest.get("status") not in ("applied", "mismatch")):
            return False
        try:
            age = (datetime.datetime.now().astimezone()
                   - datetime.datetime.fromisoformat(latest["time"])).total_seconds()
        except (KeyError, TypeError, ValueError):
            return False
        return 0 <= age <= 15

    def _note_mode(self, mode) -> None:
        """Journal power-mode changes made outside LOQsmith (status "observed")."""
        if mode is None:
            return
        if (self._known_mode is not None and mode != self._known_mode
                and not self._recently_written_by_loqsmith(mode)):
            journal.record("external_mode_change", "power_mode", self._known_mode, None, mode,
                           status="observed", source=EXTERNAL)
        self._known_mode = mode

    def _note_battery(self, mode) -> None:
        """Same for the battery charge mode (Vantage keeps its own copy of it)."""
        if mode is None:
            return
        target = devices.TARGETS["battery_mode"]
        if (self._known_battery is not None and mode != self._known_battery
                and not self._recently_written_by_loqsmith(mode, target)):
            journal.record("external_battery_mode_change", target, self._known_battery,
                           None, mode, status="observed", source=EXTERNAL)
        self._known_battery = mode

    def _note_keyboard(self, level) -> None:
        """Keyboard light changes made outside LOQsmith (Fn+Space), with what Lenovo's
        lighting interface reports at that moment, so History shows whether both stay in
        step."""
        if level is None:
            return
        target = devices.TARGETS["keyboard_backlight"]
        if (self._known_kb is not None and level != self._known_kb
                and not self._recently_written_by_loqsmith(level, target)):
            details = {}
            if self.support().get("keyboard_lighting"):
                try:
                    details["lighting_level"] = devices.lighting_level(self._w())
                except Exception:  # noqa: BLE001
                    details["lighting_level"] = None
            journal.record("external_keyboard_change", target, self._known_kb, None, level,
                           status="observed", source=EXTERNAL_KEYBOARD, **details)
        self._known_kb = level

    @staticmethod
    def because(why: str | None):
        """Changes made meanwhile record `why` in History (same as ServiceHardware)."""
        return journal.because(why)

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
        if gpu_details:
            self._gpu.ask()              # it answers while the firmware is being read
        with self.lock:
            w = self._w()
            mode = power.get_mode(w)
            s = sensors.read(w)
            try:
                levels = fans.get_table(w, 1, 1)["fan"]
            except (WmiError, KeyError):
                levels = None
            if gpu_details:
                s["nvidia"] = self._gpu.answer()
            return {
                "mode": mode,
                "mode_name": power.name_of(mode),
                "sensors": s,
                "fan_levels": levels,
                "fan_choice": self._fan_choice(w, levels),
                "read_only": machine.read_only_reason(),
                "conflicts": self.conflicts(),
                "vantage_paused": vantage.is_paused(),
                "last_alert": self.last_alert,
                **self._device_state(),
            }

    def _device_state(self) -> dict:
        try:
            current = devices.read(self._w(), self._energy(), self.support())
        except Exception:  # noqa: BLE001 - never let the everyday controls break polling
            current = None
        try:
            battery = self.battery()
        except Exception:  # noqa: BLE001
            battery = None
        return {"devices": current, "battery": battery, "panel_ids": self.panel_ids()}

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
                rows.append({"key": key, "id": f"{dev:02X}.{feat:02X}", "current": current,
                             "default": lim["default"],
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
        with self._writing("set_power_mode", name):
            return power.set_mode(self._w(), name, force=force)

    def set_features(self, changes: dict, force: bool = False):
        with self._writing("set_feature", changes):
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
        with self._writing("apply_preset", name):
            return tuning.apply_preset(self._w(), name, force=force)

    def fan_preset(self, choice: str, force: bool = False):
        with self._writing("fan_set", choice):
            w = self._w()
            if choice == "lenovo":
                return fans.restore_table(w, fans.baseline(w), force=force)
            return fans.set_curve(w, fans.PRESETS[choice], self.bios(), force=force)

    def fan_curve(self, levels: list, force: bool = False):
        with self._writing("fan_set", levels):
            return fans.set_curve(self._w(), [int(v) for v in levels], self.bios(), force=force)

    def fan_verify(self, force: bool = False):
        with self._writing("fan_verify"):
            e = fans.verify(self._w(), self.bios(), force=force)
            # before/after snapshots are large and only useful to the CLI
            return {k: v for k, v in e.items() if k not in ("before", "after")}

    def restore(self, force: bool = False, factory: bool = False):
        with self._writing("restore"):
            results = actions.restore_all(self._w(), self.bios(), force=force, factory=factory)
            return results + devices.restore(self._w(), self._energy(), self.support(), force,
                                             factory)

    def _set_device(self, key: str, value, force: bool):
        with self._writing(f"set_{key}", value):
            return devices.set_value(key, value, self._w(), self._energy(), self.support(),
                                     force=force)

    def set_battery_mode(self, mode: str, force: bool = False):
        return self._set_device("battery_mode", mode, force)

    def set_fn_lock(self, on: bool, force: bool = False):
        return self._set_device("fn_lock", on, force)

    def set_win_key_lock(self, on: bool, force: bool = False):
        return self._set_device("win_key_lock", on, force)

    def set_touchpad_lock(self, on: bool, force: bool = False):
        return self._set_device("touchpad_lock", on, force)

    def set_keyboard_backlight(self, level: int, force: bool = False):
        return self._set_device("keyboard_backlight", level, force)

    def vantage_pause(self) -> list[dict]:
        """Stop and disable Lenovo Vantage's background services (undo: vantage_resume).
        Pointless where LOQsmith cannot replace it, so refused there; resuming always works,
        for example after a BIOS update made this laptop an untested one."""
        safety.require_tested("vantage_pause", "Lenovo Vantage")
        with self.lock:
            safety.require_journal()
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

    def _note_changes(self, st: dict) -> None:
        """Journal what was changed outside LOQsmith since the last round."""
        journal.flush()                             # first, what is still waiting to be written
        self._note_mode(st.get("mode"))
        if "devices" in st:
            now = st.get("devices") or {}
            battery = now.get("battery_mode")
            kb = (now.get("keyboard_backlight") or {}).get("level")
        else:
            battery, kb = self._battery_mode_now(), self._kb_level_now()
        self._note_battery(battery)
        self._note_keyboard(kb)

    def watchdog_tick(self, st: dict | None = None) -> str | None:
        """Same rule as `loqsmith guard`. Returns a message when it reverted Custom mode.
        On a laptop LOQsmith was not tested on it only watches: a revert is a write too.

        Only the firmware itself may stop it. So it reads no more than it needs, and trouble
        with the notes for History (a damaged or locked journal) is reported after the check."""
        with self.lock:
            if st is None:
                w = self._w()
                st = {"mode": power.get_mode(w), "sensors": sensors.read(w)}
            trouble = None
            try:
                self._note_changes(st)
            except Exception as e:  # noqa: BLE001
                trouble = e
            s = st.get("sensors") or {}
            cpu, gpu = s.get("cpu_temp_c") or 0, s.get("gpu_temp_c") or 0
            hot = cpu >= watchdog.DEFAULT_CPU_MAX or gpu >= watchdog.DEFAULT_GPU_MAX
            self._hot = self._hot + 1 if hot else 0
            if (self._hot >= 3 and st.get("mode") == power.CUSTOM
                    and not machine.read_only_reason()):
                power.set_mode_value(self._w(), power.MODES["balanced"], force=True,
                                     action="watchdog_revert")
                self._rebaseline()
                self._hot = 0
                msg = f"CPU {cpu} C / GPU {gpu} C stayed too hot in Custom mode."
                self.last_alert = [time.time(), msg]
                return msg
            if trouble:
                raise trouble
            return None
