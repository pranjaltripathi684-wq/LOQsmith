# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Worker for the tray app.

Lives in its own QThread so the UI never blocks. It drives one "hardware" object:
  * service.client.ServiceHardware - the normal case: the app runs as a normal user
    and every request goes to the LOQsmith service (which journals the caller);
  * ops.Hardware - fallback when no service is installed and the app runs as admin.
Both expose the same methods and raise the same exceptions, so this code doesn't care.
"""
import contextlib
from PySide6.QtCore import QObject, Signal, Slot

from .. import journal
from ..display import Display
from ..ops import Hardware
from ..service.client import read_fps
from ..wmi_client import WmiError
from .. import automation, library, sysinfo
from .panel import friendly_conflicts

# first line of safety.gate's refusal; the lines after it name the running services
CONFLICT_PREFIX = "Lenovo software that also controls these settings is running"


SHORT = {"power_mode": lambda v: f"{v.title()}", "fans": lambda v: f"{v.title()} fans",
         "battery_mode": lambda v: {"conservation": "Conserve battery",
                                    "rapid": "Rapid charge"}.get(v, "Normal charging"),
         "keyboard_light": lambda v: f"Light {automation.LIGHT_NAMES.get(v, v)}",
         "refresh_rate": lambda v: f"{v} Hz"}


def automation_current(st: dict, display: dict | None) -> dict:
    """What the rules engine needs to know about the settings right now."""
    dev = st.get("devices") or {}
    return {"power_mode": st.get("mode_name"), "fans": st.get("fan_choice"),
            "battery_mode": dev.get("battery_mode"),
            "keyboard_light": (dev.get("keyboard_backlight") or {}).get("level"),
            "refresh_rate": (display or {}).get("hz")}


def popup_for(changes: list) -> tuple[str, str, str]:
    """One Lenovo-style popup for a batch of rule changes."""
    first = changes[0]
    title = first.rule["name"] if first.rule is not None else f"{first.ended} ended"
    parts = [SHORT[c.setting](c.value) for c in changes]
    text = " · ".join(parts[:3]) + (f" +{len(parts) - 3}" if len(parts) > 3 else "")
    return "rule", title, text


def refusal_text(label: str, message: str, conflicts: list[str] | None = None) -> str:
    """One readable sentence for a refused change, naming the product, not its services."""
    lines = str(message).splitlines()
    if conflicts is None and lines and lines[0].startswith(CONFLICT_PREFIX):
        conflicts = [ln.strip() for ln in lines[1:] if ln.startswith("  ")]
    if conflicts is not None:
        who = friendly_conflicts(conflicts) or "Lenovo software"
        return (f"{label}: not changed while {who} is running. "
                "Pause it, or allow changes anyway.")
    return f"{label}: {lines[0] if lines else message}"

_UNSET = object()


BACKLIGHT_NAMES = {0: "off", 1: "low", 2: "high"}


class Backend(QObject):
    state = Signal(dict)          # periodic snapshot for the UI
    result = Signal(str, str)     # level ("ok" | "warn" | "error"), message
    busy = Signal(bool)
    alert = Signal(str, str)      # title, message (tray notification)
    details = Signal(dict)        # tunables + fan data for the full window
    osd = Signal(str, str, str)   # icon kind, what changed, new value (on-screen popup)
    automation_state = Signal(dict)   # rules, which are active, recent activity
    library_state = Signal(dict)      # games found, hidden count, overlay setting
    game_running = Signal(str)        # name of the library game running now, "" when none

    def __init__(self, hardware=None, wmi_factory=None, bios_factory=None, display=None,
                 store: "automation.Store | None" = None, facts=None,
                 games: "library.Library | None" = None, foreground=None):
        super().__init__()
        if hardware is None:
            kw = {}
            if wmi_factory is not None:
                kw["wmi_factory"] = wmi_factory
            if bios_factory is not None:
                kw["bios_factory"] = bios_factory
            hardware = Hardware(**kw)
        self.hw = hardware
        self.display = display or Display()   # refresh rate: changed by the app, as the user
        self._panel_ids: list = []
        self.via_service = bool(getattr(hardware, "uses_service", False))
        self.allow_override = False   # write even while Vantage/Legion services run
        self.gpu_details = False      # poll nvidia-smi (keeps the dGPU awake)
        self.fps_wanted = False       # overlay showing: ask for the frame rate too
        self.foreground = foreground or sysinfo.foreground
        self.details_wanted = False   # full window open: reload details after writes
        self._seen_alert = _UNSET
        # automatic profiles (rules): checked every 2 s by automation_tick
        self.store = store or automation.Store()
        self.facts = facts or sysinfo.facts
        try:
            self.engine, self.rule_problems = self.store.load()
        except Exception as e:  # noqa: BLE001 - rules must never stop the app
            self.engine, self.rule_problems = automation.Engine(), [f"rules not loaded: {e}"]
        self.rules_read = 0           # how many changed lists of rules it got from the app
        self._had_conflicts = False
        # game library (read-only scan of launchers) and which of its games is running
        try:
            self.library = games or library.Library()
        except Exception as e:  # noqa: BLE001 - the library must never stop the app
            self.library = library.Library(folder=self.store.folder)
            self.library.problems = [f"library not loaded: {e}"]
        self._game_now = ""
        self.waiting: set[str] = set()  # which of the timers' questions wait for their turn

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
            if bad.get("conflicts"):
                self.result.emit("warn", refusal_text(label, "", bad["conflicts"]))
            else:
                self.result.emit("warn", f"{label}: refused. {bad.get('error') or ''}".strip())
        elif "applied" in statuses:
            self.result.emit("ok", f"{label} ✓")
        else:
            self.result.emit("ok", f"{label}: already set")

    def _run(self, label: str, fn, after=None, osd=None) -> None:
        self.busy.emit(True)
        try:
            out = fn()
            self._report(label, out)
            entries = [out] if isinstance(out, dict) else list(out or [])
            if osd and any(journal.status_of(e) == "applied" for e in entries):
                self.osd.emit(*osd)
            if after:
                after(out)
        except WmiError as e:          # before RuntimeError: WmiError subclasses it
            self.result.emit("error", f"{label}: {e}")
        except RuntimeError as e:      # blocked by a safety gate (conflicts, not verified)
            self.result.emit("warn", refusal_text(label, str(e)))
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
        self.waiting.discard("refresh")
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
            conflicts = bool(st.get("conflicts"))
            if self._had_conflicts and not conflicts:
                self.engine.retry_failed()       # e.g. Vantage was just paused
            self._had_conflicts = conflicts
            self._panel_ids = st.get("panel_ids") or []
            try:
                st["display"] = self.display.status(self._panel_ids)
            except Exception:  # noqa: BLE001 - e.g. no display API (not Windows)
                st["display"] = None
            if self.fps_wanted:
                st["fps"] = read_fps(self.hw, self.foreground)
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
        def after(_):
            self.engine.forget()                 # nothing left for rules to undo
            self._save_engine()
        self._run("Restored original settings",
                  lambda: self.hw.restore(force=self.allow_override), after=after)

    @Slot(bool)
    def set_allow_override(self, allow: bool) -> None:
        self.allow_override = allow
        if allow:
            self.engine.retry_failed()

    # ---- automatic profiles ---------------------------------------------------------

    def _emit_automation(self) -> None:
        self.automation_state.emit({**self.engine.summary(), "problems": self.rule_problems,
                                    "read": self.rules_read})

    def _save_engine(self) -> None:
        try:
            self.store.save_state(self.engine)
        except OSError as e:
            self.engine.note(f"could not save the automation state: {e}")

    @Slot()
    def send_automation(self) -> None:
        self._emit_automation()

    @Slot(list)
    def set_rules(self, raws: list) -> None:
        self.rules_read += 1
        try:
            rules = [automation.validate_rule(r) for r in raws][:automation.MAX_RULES]
        except ValueError as e:
            self.result.emit("warn", f"Rules not saved: {e}")
            self._emit_automation()
            return
        self.engine.set_rules(rules)
        try:
            self.store.save_rules(rules)
        except OSError as e:
            self.result.emit("error", f"Could not save the rules: {e}")
        self.automation_tick()                   # e.g. a rule switched off acts at once

    @Slot()
    def automation_tick(self) -> None:
        """Every 2 s: check the triggers; when one starts or stops, make the changes."""
        self.waiting.discard("rules")
        try:
            facts = self.facts()
            self._note_game(facts.get("running") or set())
            if self.engine.observe(facts):
                self._apply_rules()
            else:
                return
        except Exception as e:  # noqa: BLE001 - never let rules kill the worker
            self.engine.note(f"rules check failed, trying again: {e}")
            self.engine.recheck()
        self._emit_automation()

    def _note_game(self, running) -> None:
        """Tell the app when a game from the library starts or stops (overlay auto-show)."""
        now = ""
        for game in self.library.summary()["games"]:
            if any(exe in running for exe in game["exes"]):
                now = game["name"]
                break
        if now != self._game_now:
            self._game_now = now
            self.game_running.emit(now)

    # ---- game library ------------------------------------------------------------------

    def _emit_library(self) -> None:
        self.library_state.emit(self.library.summary())

    @Slot()
    def send_library(self) -> None:
        self._emit_library()

    @Slot()
    def look_for_games(self) -> None:
        """At the start, when Games opens and every few minutes, so that new games show up by
        themselves. Not while one of them runs: it needs the disk more."""
        self.waiting.discard("games")
        if self._game_now:
            return
        with contextlib.suppress(Exception):   # nobody asked, so nobody is told; Rescan does
            self.library.scan(afresh=False)
        self._emit_library()

    @Slot()
    def scan_library(self) -> None:
        try:
            self.library.scan()
        except Exception as e:  # noqa: BLE001
            self.result.emit("error", f"Could not look for games: {e}")
        self._emit_library()

    @Slot(str, str)
    def add_game(self, exe: str, name: str) -> None:
        try:
            game = self.library.add(exe, name or None)
            self.result.emit("ok", f"Added {game['name']}" if game["source"] == "manual" else
                             f"{game['name']} is already in the library")
        except (ValueError, OSError) as e:
            self.result.emit("warn", f"Game not added: {e}")
        self._emit_library()

    @Slot(str)
    def hide_game(self, key: str) -> None:
        try:
            self.library.hide(key)
        except OSError as e:
            self.result.emit("error", f"Could not save the library: {e}")
        self._emit_library()

    @Slot()
    def unhide_games(self) -> None:
        try:
            self.library.unhide_all()
        except OSError as e:
            self.result.emit("error", f"Could not save the library: {e}")
        self._emit_library()

    @Slot(bool)
    def set_overlay_auto(self, on: bool) -> None:
        self.library.overlay_auto = bool(on)
        self._keep_setting(self.library.save)

    @Slot(str, str)
    def set_overlay_look(self, size: str, corner: str) -> None:
        self._keep_setting(lambda: self.library.set_overlay_look(size, corner))

    def _keep_setting(self, save) -> None:
        try:
            save()
        except OSError as e:
            self.result.emit("error", f"Could not save the setting: {e}")
        self._emit_library()

    def _apply_rules(self) -> None:
        st = self.hw.state()
        panel_ids = st.get("panel_ids") or self._panel_ids
        try:
            display = self.display.status(panel_ids)
        except Exception:  # noqa: BLE001
            display = None
        changes = self.engine.plan(automation_current(st, display),
                                   (display or {}).get("rates"))
        done = []
        for change in changes:
            ok, why_not = self._apply_change(change, panel_ids)
            if ok:
                self.engine.note(change.text())
                done.append(change)
            else:
                self.engine.failed_change(change, why_not)
        self._save_engine()
        if done:
            self.osd.emit(*popup_for(done))
            self.refresh()

    def _apply_change(self, change, panel_ids) -> tuple[bool, str]:
        force, value = self.allow_override, change.value
        actions = {"power_mode": lambda: self.hw.set_mode(value, force=force),
                   "fans": lambda: self.hw.fan_preset(value, force=force),
                   "battery_mode": lambda: self.hw.set_battery_mode(value, force=force),
                   "keyboard_light": lambda: self.hw.set_keyboard_backlight(value, force=force)}
        try:
            if change.setting == "refresh_rate":
                out = self.display.set_hz(panel_ids, value)
            else:
                because = getattr(self.hw, "because", None)
                with because(change.why) if because else contextlib.nullcontext():
                    out = actions[change.setting]()
        except RuntimeError as e:                # refused by the safety gate
            first = str(e).splitlines()[0] if str(e) else "refused"
            return False, ("Lenovo Vantage is running" if first.startswith(CONFLICT_PREFIX)
                           else first)
        except Exception as e:  # noqa: BLE001 - firmware error, service gone, bad value
            return False, str(e)
        entries = [out] if isinstance(out, dict) else list(out or [])
        bad = [e for e in entries if journal.status_of(e) in ("blocked", "failed", "mismatch")]
        if bad:
            return False, str(bad[0].get("error") or journal.status_of(bad[0]))
        return True, ""

    @Slot(str)
    def set_battery_mode(self, mode: str) -> None:
        label = {"normal": "Normal charging", "conservation": "Conservation mode",
                 "rapid": "Rapid charge"}.get(mode, mode)
        self._run(label, lambda: self.hw.set_battery_mode(mode, force=self.allow_override),
                  osd=("battery", "Battery", {"normal": "Normal charging",
                                              "conservation": "Conservation mode",
                                              "rapid": "Rapid charge"}.get(mode, mode)))

    @Slot(bool)
    def set_fn_lock(self, on: bool) -> None:
        self._run(f"Fn lock {'on' if on else 'off'}",
                  lambda: self.hw.set_fn_lock(on, force=self.allow_override),
                  osd=("lock", "Fn lock", "On" if on else "Off"))

    @Slot(bool)
    def set_win_key_lock(self, on: bool) -> None:
        self._run(f"Win key {'locked' if on else 'unlocked'}",
                  lambda: self.hw.set_win_key_lock(on, force=self.allow_override),
                  osd=("lock", "Windows key", "Locked" if on else "Unlocked"))

    @Slot(bool)
    def set_touchpad_lock(self, on: bool) -> None:
        self._run(f"Touchpad {'locked' if on else 'unlocked'}",
                  lambda: self.hw.set_touchpad_lock(on, force=self.allow_override),
                  osd=("lock", "Touchpad", "Locked" if on else "Unlocked"))

    @Slot(str, bool)
    def set_lock(self, key: str, on: bool) -> None:
        {"fn_lock": self.set_fn_lock, "win_key_lock": self.set_win_key_lock,
         "touchpad_lock": self.set_touchpad_lock}[key](on)

    @Slot(int)
    def set_keyboard_backlight(self, level: int) -> None:
        name = BACKLIGHT_NAMES.get(level, str(level))
        self._run(f"Keyboard light {name}",
                  lambda: self.hw.set_keyboard_backlight(level, force=self.allow_override),
                  osd=("keyboard", "Keyboard backlight", name.title()))

    @Slot(int)
    def set_refresh_rate(self, hz: int) -> None:
        self._run(f"{hz} Hz", lambda: self.display.set_hz(self._panel_ids, hz),
                  osd=("display", "Refresh rate", f"{hz} Hz"))

    @Slot()
    def pause_vantage(self) -> None:
        self._run("Pause Lenovo Vantage", self.hw.vantage_pause)

    @Slot()
    def resume_vantage(self) -> None:
        self._run("Resume Lenovo Vantage", self.hw.vantage_resume)

    @Slot(bool)
    def set_gpu_details(self, on: bool) -> None:
        self.gpu_details = on

    @Slot(bool)
    def set_fps_wanted(self, on: bool) -> None:
        """While on, the service runs PresentMon; it stops 30 s after the last request."""
        self.fps_wanted = on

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
