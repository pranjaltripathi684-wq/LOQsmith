# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Request protocol between the LOQsmith app (normal user) and the service (SYSTEM).

One JSON object per message:
  request   {"v": 1, "op": "<name>", "args": {...}, "why": "<optional label>"}
  response  {"ok": true, "result": ...}
            {"ok": false, "error": {"kind": "<kind>", "message": "..."}}

Design rules, chosen against the failures seen in Lenovo Vantage's 2025 CVEs
(a privileged service accepting generic SQL, file paths and registry keys):
  * a fixed allowlist of operations; anything else is refused
  * every argument is typed and range-checked here, before any firmware code runs;
    unknown or missing arguments are refused
  * no paths, commands, class names or method names ever come from the client
  * the service decides what is safe; the client is never trusted
  * every write is journalled with the calling program as its source
"""
import json
import re

from .. import energy, fans, power, tuning
from ..wmi_client import WmiError

VERSION = 1
MAX_MESSAGE = 64 * 1024

ERROR_KINDS = ("denied", "invalid", "blocked", "firmware", "internal")


class ProtocolError(Exception):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


# ---- argument types -------------------------------------------------------------------

def _bool(v, name):
    if not isinstance(v, bool):
        raise ProtocolError("invalid", f"{name} must be true or false")
    return v


def _choice(options):
    def check(v, name):
        if not isinstance(v, str) or v not in options:
            raise ProtocolError("invalid", f"{name} must be one of {sorted(options)}")
        return v
    return check


def _int_range(lo, hi):
    def check(v, name):
        if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
            raise ProtocolError("invalid", f"{name} must be an integer {lo}-{hi}")
        return v
    return check


def _levels(v, name):
    if not isinstance(v, list) or len(v) != fans.POINTS:
        raise ProtocolError("invalid", f"{name} must be a list of {fans.POINTS} integers")
    return [_int_range(1, 16)(x, f"{name}[{i}]") for i, x in enumerate(v)]


def _changes(v, name):
    if not isinstance(v, dict) or not 1 <= len(v) <= len(tuning.KEYS):
        raise ProtocolError("invalid", f"{name} must map 1-{len(tuning.KEYS)} settings to values")
    out = {}
    for k, val in v.items():
        _choice(set(tuning.KEYS))(k, f"{name} key")
        out[k] = _int_range(0, 1000)(val, f"{name}[{k}]")
    return out


# A program's file name as Windows allows it: no folders, drives, wildcards or quotes
_EXE_NAME = re.compile(r'[^\\/:*?"<>|]{1,255}')


def _exe_name(v, name):
    if not isinstance(v, str) or not v.isprintable() or not _EXE_NAME.fullmatch(v):
        raise ProtocolError("invalid", f"{name} must be a program's file name, "
                                       "such as game.exe")
    return v


# op -> (method on ops.Hardware, {arg: (checker, default or REQUIRED)}, writes?)
REQUIRED = object()
OPS = {
    "ping":          (None, {}, False),
    "state":         ("state", {"gpu_details": (_bool, False)}, False),
    "details":       ("details", {}, False),
    "journal":       ("journal", {"n": (_int_range(1, 500), 200)}, False),
    "recheck":       ("recheck_conflicts", {}, False),
    # Frame rate of one running program, from framerate.FpsMonitor instead of Hardware.
    # The arguments only choose which measured result comes back (pid 0: by name only).
    "fps":           (None, {"pid": (_int_range(0, 2**32 - 1), REQUIRED),
                             "exe": (_exe_name, REQUIRED)}, False),
    "set_mode":      ("set_mode", {"name": (_choice(set(power.MODES)), REQUIRED),
                                   "force": (_bool, False)}, True),
    "set_features":  ("set_features", {"changes": (_changes, REQUIRED),
                                       "force": (_bool, False)}, True),
    "tuning_preset": ("tuning_preset", {"name": (_choice(set(tuning.PRESETS)), REQUIRED),
                                        "force": (_bool, False)}, True),
    "fan_preset":    ("fan_preset", {"choice": (_choice({"lenovo", *fans.PRESETS}), REQUIRED),
                                     "force": (_bool, False)}, True),
    "fan_curve":     ("fan_curve", {"levels": (_levels, REQUIRED),
                                    "force": (_bool, False)}, True),
    "fan_verify":    ("fan_verify", {"force": (_bool, False)}, True),
    "restore":       ("restore", {"force": (_bool, False), "factory": (_bool, False)}, True),
    # everyday controls (devices.py); values are checked again against what this
    # laptop supports before anything is written
    "set_battery_mode": ("set_battery_mode", {"mode": (_choice(set(energy.BATTERY_MODES)), REQUIRED),
                                              "force": (_bool, False)}, True),
    "set_fn_lock":      ("set_fn_lock", {"on": (_bool, REQUIRED), "force": (_bool, False)}, True),
    "set_win_key_lock": ("set_win_key_lock", {"on": (_bool, REQUIRED), "force": (_bool, False)}, True),
    "set_touchpad_lock": ("set_touchpad_lock", {"on": (_bool, REQUIRED),
                                                "force": (_bool, False)}, True),
    "set_keyboard_backlight": ("set_keyboard_backlight", {"level": (_int_range(0, 15), REQUIRED),
                                                          "force": (_bool, False)}, True),
    # Lenovo Vantage's two background services, by fixed name (see vantage.py); no
    # arguments, so a caller can never name any other service
    "vantage_status": ("vantage_status", {}, False),
    "vantage_pause":  ("vantage_pause", {}, True),
    "vantage_resume": ("vantage_resume", {}, True),
}


def validate(request) -> tuple[str, dict]:
    if not isinstance(request, dict):
        raise ProtocolError("invalid", "request must be a JSON object")
    if request.get("v") != VERSION:
        raise ProtocolError("invalid", f"unsupported protocol version {request.get('v')!r}")
    op = request.get("op")
    if op not in OPS:
        raise ProtocolError("denied", f"unknown operation {op!r}")
    args = request.get("args", {})
    if not isinstance(args, dict):
        raise ProtocolError("invalid", "args must be a JSON object")
    _, spec, _ = OPS[op]
    unknown = set(args) - set(spec)
    if unknown:
        raise ProtocolError("invalid", f"unknown argument(s) for {op}: {sorted(unknown)}")
    clean = {}
    for name, (check, default) in spec.items():
        if name in args:
            clean[name] = check(args[name], name)
        elif default is REQUIRED:
            raise ProtocolError("invalid", f"{op} needs argument {name!r}")
        else:
            clean[name] = default
    return op, clean


MAX_WHY = 120


def why_of(request) -> str | None:
    """Optional label for History (e.g. "Rule: On battery"). Only ever stored and shown
    as text next to the caller the service identified itself; never interpreted."""
    why = request.get("why")
    if why is None:
        return None
    if (not isinstance(why, str) or not why.strip() or len(why) > MAX_WHY
            or not why.isprintable()):
        raise ProtocolError("invalid", f"why must be 1-{MAX_WHY} printable characters")
    return why.strip()


def encode(obj) -> bytes:
    data = json.dumps(obj, default=str, separators=(",", ":")).encode("utf-8")
    if len(data) > MAX_MESSAGE * 16:
        raise ProtocolError("internal", "response too large")
    return data


def decode(data: bytes):
    if len(data) > MAX_MESSAGE:
        raise ProtocolError("invalid", "request too large")
    try:
        return json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ProtocolError("invalid", f"malformed request: {e}") from e


def error_response(kind: str, message: str) -> dict:
    return {"ok": False, "error": {"kind": kind, "message": message}}


def to_exception(error: dict) -> Exception:
    """Client side: turn a service error back into the exception the app expects."""
    kind, msg = error.get("kind"), error.get("message", "")
    if kind == "invalid":
        return ValueError(msg)
    if kind == "firmware":
        return WmiError(msg)
    return RuntimeError(msg)  # blocked, denied, internal


class Dispatcher:
    """Turns validated requests into calls on one ops.Hardware, attributed to the caller."""

    def __init__(self, hardware, version: str, log=None, runtime: dict | None = None,
                 frames=None):
        self.hw = hardware
        self.version = version
        self.log = log or (lambda msg: None)
        # What the service found about its own Python at startup (integrity.check_runtime)
        self.runtime = runtime
        self.frames = frames         # framerate.FpsMonitor; never on the firmware thread

    def handle(self, raw: bytes, caller: str) -> bytes:
        from .. import journal
        op = None
        try:
            request = decode(raw)
            op, args = validate(request)
            why = why_of(request)
            method, _, writes = OPS[op]
            if op == "ping":
                result = {"service": "LOQsmith", "version": self.version, "protocol": VERSION}
                if self.runtime is not None:
                    result["runtime"] = self.runtime
                if self.frames is not None:
                    result["fps"] = self.frames.ready()
            elif op == "fps":
                result = (self.frames.query(**args) if self.frames is not None else
                          {"status": "off", "reason": "not available",
                           "detail": "this service cannot measure frame rates"})
            else:
                with journal.attributed(caller), journal.because(why):
                    result = getattr(self.hw, method)(**args)
            return encode({"ok": True, "result": result})
        except ProtocolError as e:
            return encode(error_response(e.kind, str(e)))
        except WmiError as e:          # before RuntimeError: WmiError subclasses it
            self.log(f"{op} from {caller}: firmware error: {e}")
            return encode(error_response("firmware", str(e)))
        except ValueError as e:
            return encode(error_response("invalid", str(e)))
        except RuntimeError as e:
            return encode(error_response("blocked", str(e)))
        except Exception as e:  # noqa: BLE001 - never let a request kill the service
            self.log(f"{op} from {caller}: internal error: {type(e).__name__}: {e}")
            return encode(error_response("internal", f"{type(e).__name__}: {e}"))
