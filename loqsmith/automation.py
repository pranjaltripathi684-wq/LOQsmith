# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Automatic profiles: rules that change settings when something happens.

A rule has a trigger and the settings it wants:

  when   "battery"   running on battery
         "ac"        plugged in
         "app"       one of its programs is running ("apps": ["eldenring.exe", ...])
  do     power_mode      quiet | balanced | performance | custom
         fans            lenovo | cool | max        (cool and max imply Custom mode)
         battery_mode    normal | conservation | rapid
         keyboard_light  0 (off), 1, 2 ...
         refresh_rate    lowest | highest | a rate in Hz

How rules combine
  * App rules win over power rules; among rules of the same kind the one higher in the
    list wins. The winner is picked per setting, so "on battery: 60 Hz" still sets the
    refresh rate while a game rule that only sets the power mode is running.
  * A setting is only changed when the rule deciding it changes. Checks in between never
    touch it, so if you change something yourself, rules leave it alone.
  * When no rule decides a setting any more, it goes back to what it was before the first
    rule changed it, unless you changed it yourself in the meantime.
  * A trigger has to hold for two checks in a row (about 4 seconds), so a game launcher
    that restarts its .exe or a loose charger plug does not flip settings back and forth.

Rules live in %APPDATA%\\LOQsmith\\rules.json and what the engine changed in
automation_state.json next to it, so a game still running after the tray app restarts is
handled correctly. Both are user files and are checked like any other input: a rule can
only ask for the same changes the app's own buttons make.
"""
import datetime
import json
import os
import re
import secrets
from collections import deque
from dataclasses import dataclass
from pathlib import Path

SETTINGS = ("power_mode", "fans", "battery_mode", "keyboard_light", "refresh_rate")
LABELS = {"power_mode": "Power mode", "fans": "Fans", "battery_mode": "Battery",
          "keyboard_light": "Keyboard light", "refresh_rate": "Refresh rate"}
CHOICES = {"power_mode": ("quiet", "balanced", "performance", "custom"),
           "fans": ("lenovo", "cool", "max"),
           "battery_mode": ("normal", "conservation", "rapid")}
RATE_WORDS = ("lowest", "highest")
TRIGGERS = ("battery", "ac", "app")
TRIGGER_TEXT = {"battery": "On battery", "ac": "Plugged in"}
LIGHT_NAMES = {0: "off", 1: "low", 2: "high"}
MAX_RULES, MAX_APPS, MAX_NAME = 50, 20, 60
TICKS_TO_SWITCH = 2
RULES_FILE, STATE_FILE = "rules.json", "automation_state.json"
_APP = re.compile(r"^[A-Za-z0-9 _.()+\-]{1,96}\.exe$", re.IGNORECASE)
_ID = re.compile(r"^[0-9a-f]{8}$")


def new_id() -> str:
    return secrets.token_hex(4)


def user_dir() -> Path:
    """Per-user settings folder (rules are preferences, not system state)."""
    base = os.environ.get("LOQSMITH_USER_DIR")
    if base:
        return Path(base)
    return Path(os.environ.get("APPDATA") or Path.home()) / "LOQsmith"


# ---- checking rules --------------------------------------------------------------------

def check_value(key: str, value):
    if key in CHOICES:
        if value not in CHOICES[key]:
            raise ValueError(f"{LABELS[key]}: one of {', '.join(CHOICES[key])}")
        return value
    if key == "keyboard_light":
        if type(value) is not int or not 0 <= value <= 15:
            raise ValueError("Keyboard light: a level, 0 = off")
        return value
    if key == "refresh_rate":
        if value in RATE_WORDS:
            return value
        if type(value) is not int or not 30 <= value <= 500:
            raise ValueError("Refresh rate: lowest, highest or a rate in Hz")
        return value
    raise ValueError(f"unknown setting {key!r}")


def validate_rule(raw) -> dict:
    """A clean copy of one rule, or ValueError saying what is wrong with it."""
    if not isinstance(raw, dict):
        raise ValueError("a rule must be an object")
    unknown = set(raw) - {"id", "name", "enabled", "when", "apps", "do"}
    if unknown:
        raise ValueError(f"unknown field(s): {', '.join(sorted(unknown))}")
    name = raw.get("name")
    if (not isinstance(name, str) or not name.strip() or len(name) > MAX_NAME
            or not name.isprintable()):
        raise ValueError(f"Name: 1 to {MAX_NAME} characters")
    rid = raw.get("id") or new_id()
    if not isinstance(rid, str) or not _ID.match(rid):
        raise ValueError("id: 8 hex digits")
    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ValueError("enabled: true or false")
    when = raw.get("when")
    if when not in TRIGGERS:
        raise ValueError("When: on battery, plugged in, or when an app runs")
    apps: list[str] = []
    if when == "app":
        given = raw.get("apps")
        if not isinstance(given, list) or not 1 <= len(given) <= MAX_APPS:
            raise ValueError(f"Apps: 1 to {MAX_APPS} program names, like game.exe")
        for app in given:
            if not isinstance(app, str) or not _APP.match(app.strip()):
                raise ValueError(f"Apps: {app!r} is not a program name like game.exe")
            app = app.strip().lower()
            if app not in apps:
                apps.append(app)
    elif raw.get("apps"):
        raise ValueError("Apps only go with 'when an app runs'")
    do = raw.get("do")
    if not isinstance(do, dict) or not do:
        raise ValueError("Pick at least one setting to change")
    clean = {key: check_value(key, do[key]) for key in SETTINGS if key in do}
    extra = set(do) - set(SETTINGS)
    if extra:
        raise ValueError(f"unknown setting(s): {', '.join(sorted(extra))}")
    if clean.get("fans") in ("cool", "max"):
        # LOQsmith's fan curves only run in Custom mode, and setting one switches to it
        if clean.setdefault("power_mode", "custom") != "custom":
            raise ValueError("Fans: the Cool and Max curves only run in Custom mode, so the "
                             "power mode must be Custom (or left out)")
        clean = {key: clean[key] for key in SETTINGS if key in clean}
    return {"id": rid, "name": name.strip(), "enabled": enabled, "when": when,
            "apps": apps, "do": clean}


def describe_when(rule: dict) -> str:
    if rule["when"] == "app":
        return "When " + ", ".join(rule["apps"]) + " runs"
    return TRIGGER_TEXT[rule["when"]]


def describe_value(key: str, value) -> str:
    if key == "keyboard_light":
        return f"light {LIGHT_NAMES.get(value, value)}"
    if key == "refresh_rate":
        return f"{value} refresh" if value in RATE_WORDS else f"{value} Hz"
    if key == "fans":
        return f"{value} fans"
    if key == "battery_mode":
        return {"conservation": "conserve battery", "rapid": "rapid charge"}.get(value,
                                                                                 "normal charging")
    return f"{value} mode"


def short(key: str, value) -> str:
    """One setting and value as a person would say it, for the activity log."""
    if key == "power_mode":
        return f"{str(value).title()} mode"
    if key == "fans":
        return "Lenovo's fan curve" if value == "lenovo" else f"{str(value).title()} fans"
    if key == "battery_mode":
        return {"conservation": "Conserve battery", "rapid": "Rapid charge"}.get(
            value, "Normal charging")
    if key == "keyboard_light":
        return f"Keyboard light {LIGHT_NAMES.get(value, value)}"
    return f"{str(value).title()} refresh rate" if value in RATE_WORDS else f"{value} Hz"


def describe_do(rule: dict) -> str:
    return ", ".join(describe_value(k, v) for k, v in rule["do"].items())


def example_rules() -> list[dict]:
    """Shown on first start, switched off: the user decides."""
    return [{"id": new_id(), "name": "On battery: save power", "enabled": False,
             "when": "battery", "apps": [],
             "do": {"power_mode": "quiet", "keyboard_light": 0, "refresh_rate": "lowest"}}]


# ---- files ----------------------------------------------------------------------------

def load_rules(path: Path) -> tuple[list[dict], list[str]]:
    """Rules from the file. A rule that fails its check is left out and reported, never
    half used."""
    if not path.exists():
        return [], []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [], [f"{path.name} could not be read: {e}"]
    raws = data.get("rules") if isinstance(data, dict) else None
    if not isinstance(raws, list):
        return [], [f"{path.name} has no list of rules"]
    rules, problems, seen = [], [], set()
    for i, raw in enumerate(raws):
        if len(rules) >= MAX_RULES:
            problems.append(f"only the first {MAX_RULES} rules are used")
            break
        try:
            rule = validate_rule(raw)
        except ValueError as e:
            problems.append(f"rule {i + 1} left out: {e}")
            continue
        if rule["id"] in seen:
            rule["id"] = new_id()
        seen.add(rule["id"])
        rules.append(rule)
    return rules, problems


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def save_rules(path: Path, rules: list[dict]) -> None:
    _write_json(path, {"version": 1, "rules": rules})


# ---- the engine -----------------------------------------------------------------------

@dataclass
class Change:
    """One setting to change now. `rule` is the rule asking for it, or None when the
    setting goes back to what it was before (`ended` names the rule that ended)."""
    setting: str
    value: object
    rule: dict | None
    ended: str | None = None

    @property
    def why(self) -> str:
        if self.rule is not None:
            return f"Rule: {self.rule['name']}"
        return f"Rule ended: {self.ended}"

    def text(self) -> str:
        what = short(self.setting, self.value)
        if self.rule is not None:
            return f"{self.rule['name']}: {what}"
        return f"{self.ended} ended: {what} (back to before)"


def matches(rule: dict, facts: dict) -> bool:
    if rule["when"] == "battery":
        return facts.get("on_ac") is False
    if rule["when"] == "ac":
        return facts.get("on_ac") is True
    running = facts.get("running") or ()
    return any(app in running for app in rule["apps"])


class Engine:
    """Decides which settings to change; the caller makes the changes (service, screen)."""

    def __init__(self, rules: list[dict] | None = None, state: dict | None = None):
        self.rules: list[dict] = list(rules or [])
        self.active: dict[str, bool] = {}      # rule id -> trigger holds (after debounce)
        self._streak: dict[str, int] = {}      # rule id -> checks the trigger disagreed
        self.owner: dict[str, str] = {}        # setting -> id of the rule that set it
        self.applied: dict[str, object] = {}   # setting -> the value that rule set
        self.baseline: dict[str, object] = {}  # setting -> value before any rule changed it
        self.failed: set[str] = set()          # settings whose last change was refused
        self.log: deque = deque(maxlen=40)
        self._names = {r["id"]: r["name"] for r in self.rules}   # also of deleted rules
        self._dirty = True
        if state:
            self.load_state(state)

    # -- rules and triggers --

    def set_rules(self, rules: list[dict]) -> None:
        self.rules = list(rules)
        self._names.update({r["id"]: r["name"] for r in self.rules})
        ids = {r["id"] for r in self.rules}
        for rid in list(self.active):
            if rid not in ids:
                del self.active[rid]
                self._streak.pop(rid, None)
        for r in self.rules:
            if not r["enabled"]:               # switching a rule off acts at once
                self.active.pop(r["id"], None)
                self._streak.pop(r["id"], None)
        self._dirty = True

    def observe(self, facts: dict) -> bool:
        """Update which triggers hold. True when something started or stopped (or the
        rules changed), i.e. when plan() has work to do."""
        changed = self._dirty
        for r in self.rules:
            rid = r["id"]
            now = r["enabled"] and matches(r, facts)
            if now == self.active.get(rid, False):
                self._streak[rid] = 0
                continue
            self._streak[rid] = self._streak.get(rid, 0) + 1
            if self._streak[rid] >= TICKS_TO_SWITCH:
                self.active[rid] = now
                self._streak[rid] = 0
                changed = True
                self.note(f"{r['name']}: {'started' if now else 'stopped'}")
        return changed

    def active_rules(self) -> list[dict]:
        return [r for r in self.rules if r["enabled"] and self.active.get(r["id"])]

    def priority(self) -> list[dict]:
        """Rules in the order they win: app rules, then power rules, list order inside."""
        return ([r for r in self.rules if r["when"] == "app"]
                + [r for r in self.rules if r["when"] != "app"])

    def desired(self) -> dict:
        want: dict = {}
        for r in self.priority():
            if r["enabled"] and self.active.get(r["id"]):
                for key, value in r["do"].items():
                    want.setdefault(key, (r, value))
        return want

    # -- deciding changes --

    @staticmethod
    def _resolve(key: str, value, rates):
        if key != "refresh_rate":
            return value
        rates = sorted(set(rates or []))
        if not rates:
            return None                         # screen not available right now
        if value == "lowest":
            return rates[0]
        if value == "highest":
            return rates[-1]
        return min(rates, key=lambda r: (abs(r - value), r))

    @staticmethod
    def _revertible(key: str, value) -> bool:
        try:
            check_value(key, value)
        except ValueError:
            return False
        return value not in RATE_WORDS

    def plan(self, current: dict, rates=None) -> list[Change]:
        """Settings to change now, in a safe order (power mode before fans).
        `current`: each setting's present value (None if unknown); `rates`: the refresh
        rates the built-in screen offers."""
        self._dirty = False
        want = self.desired()
        names = self._names
        changes: list[Change] = []
        for key in SETTINGS:
            owner = self.owner.get(key)
            if key in want:
                rule, asked = want[key]
                value = self._resolve(key, asked, rates)
                if value is None:
                    self.note(f"{rule['name']}: {LABELS[key].lower()} skipped "
                              "(the built-in screen is not active)")
                    continue
                if owner == rule["id"] and self.applied.get(key) == value:
                    continue                    # same rule, same value: leave it alone
                if key not in self.baseline:
                    self.baseline[key] = current.get(key)
                self.owner[key], self.applied[key] = rule["id"], value
                self.failed.discard(key)
                changes.append(Change(key, value, rule))
            elif owner is not None:
                ended = names.get(owner, "a deleted rule")
                back, now = self.baseline.get(key), current.get(key)
                if now != self.applied.get(key):
                    self.note(f"{LABELS[key]} stays as you set it ({ended} ended)")
                elif back is None or not self._revertible(key, back):
                    self.note(f"{LABELS[key]} stays: no earlier value to go back to "
                              f"({ended} ended)")
                elif back != now:
                    changes.append(Change(key, back, None, ended))
                for d in (self.owner, self.applied, self.baseline):
                    d.pop(key, None)
                self.failed.discard(key)
        return changes

    def failed_change(self, change: Change, reason: str) -> None:
        """The change was refused (e.g. Lenovo Vantage running). Not retried on every
        check; retry_failed() tries again, e.g. once Vantage has been paused."""
        if change.rule is not None:
            self.failed.add(change.setting)
        self.note(f"{change.text()}: not changed - {reason}")

    def retry_failed(self) -> bool:
        if not self.failed:
            return False
        for key in self.failed:
            self.owner.pop(key, None)
            self.applied.pop(key, None)        # the baseline stays: it is still the original
        self.failed.clear()
        self._dirty = True
        return True

    def forget(self) -> None:
        """After Restore all: the user took the settings back; nothing to revert."""
        self.owner.clear()
        self.applied.clear()
        self.baseline.clear()
        self.failed.clear()

    def recheck(self) -> None:
        """Plan again on the next check (e.g. the hardware could not be read this time)."""
        self._dirty = True

    def note(self, text: str) -> None:
        self.log.append(f"{datetime.datetime.now():%H:%M:%S}  {text}")

    # -- keeping state across restarts --

    def state(self) -> dict:
        return {"version": 1,
                "active": sorted(rid for rid, on in self.active.items() if on),
                "owner": dict(self.owner), "applied": dict(self.applied),
                "baseline": dict(self.baseline), "failed": sorted(self.failed)}

    def load_state(self, data) -> None:
        """Restore what the engine had changed. The file is the user's, so every entry is
        checked; anything odd is dropped rather than acted on."""
        if not isinstance(data, dict):
            return
        ids = {r["id"] for r in self.rules}
        for rid in data.get("active") or []:
            if rid in ids:
                self.active[rid] = True
        for key in SETTINGS:
            owner = (data.get("owner") or {}).get(key)
            if not isinstance(owner, str) or not _ID.match(owner):
                continue
            applied = (data.get("applied") or {}).get(key)
            base = (data.get("baseline") or {}).get(key)
            if not self._revertible(key, applied):
                continue
            self.owner[key], self.applied[key] = owner, applied
            if base is None or self._revertible(key, base):
                self.baseline[key] = base
        self.failed = {k for k in data.get("failed") or [] if k in self.owner}

    def summary(self) -> dict:
        return {"rules": [dict(r) for r in self.rules],
                "active": [r["id"] for r in self.active_rules()],
                "failed": sorted(self.failed), "log": list(self.log)}


# ---- tying it to files ------------------------------------------------------------------

class Store:
    """Rules and engine state in the user's folder."""

    def __init__(self, folder: Path | None = None):
        self.folder = folder or user_dir()
        self.rules_path = self.folder / RULES_FILE
        self.state_path = self.folder / STATE_FILE

    def load(self) -> tuple[Engine, list[str]]:
        first_start = not self.rules_path.exists()
        rules, problems = load_rules(self.rules_path)
        if first_start:
            rules = example_rules()
            try:
                save_rules(self.rules_path, rules)
            except OSError as e:
                problems.append(f"could not save the example rule: {e}")
        state = None
        try:
            if self.state_path.exists():
                state = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            problems.append(f"{STATE_FILE} could not be read, starting fresh: {e}")
        engine = Engine(rules, state)
        for p in problems:
            engine.note(p)
        return engine, problems

    def save_rules(self, rules: list[dict]) -> None:
        save_rules(self.rules_path, rules)

    def save_state(self, engine: Engine) -> None:
        _write_json(self.state_path, engine.state())
