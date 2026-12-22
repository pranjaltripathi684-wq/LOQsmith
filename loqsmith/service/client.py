# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Same interface as ops.Hardware, but every call goes to the LOQsmith service.

Lets the tray app run as a normal user: it never touches the firmware itself.
"""
import contextlib

from .. import package
from .pipe import ClientBase, PipeClient


def read_fps(hw, foreground) -> dict:
    """Frame rate of the program in front, or why there is none. Never raises, so the
    overlay and the command line can always show something. `foreground` returns
    (process ID, program name) or None."""
    def off(reason, detail):
        return {"status": "off", "reason": reason, "detail": detail}

    if not hasattr(hw, "fps"):
        return off("needs the service", "The FPS counter needs the LOQsmith service.")
    try:
        front = foreground()
        if front is None:
            return {"status": "waiting", "detail": "no program is in front"}
        return hw.fps(*front)
    except Exception as e:  # noqa: BLE001 - e.g. the service is restarting
        if "unknown operation" in str(e):        # a service from before the FPS counter
            return off("update the service", "The installed LOQsmith service is too old for "
                       f"the FPS counter. {package.install_steps()}")
        return off("no answer", f"No frame rate: {e}")


class ServiceHardware:
    uses_service = True

    def __init__(self, client: ClientBase | None = None):
        self.client = client or PipeClient()

    def ping(self) -> dict:
        return self.client.call("ping")

    @contextlib.contextmanager
    def because(self, why: str | None):
        """Requests sent meanwhile carry `why`; History shows it next to the change."""
        old, self.client.why = self.client.why, why
        try:
            yield
        finally:
            self.client.why = old

    # reads
    def state(self, gpu_details: bool = False) -> dict:
        return self.client.call("state", gpu_details=bool(gpu_details))

    def details(self) -> dict:
        return self.client.call("details")

    def journal(self, n: int = 200) -> list[dict]:
        return self.client.call("journal", n=int(n))

    def recheck_conflicts(self) -> list[str]:
        return self.client.call("recheck")

    def vantage_status(self) -> dict:
        return self.client.call("vantage_status")

    def fps(self, pid: int, exe: str) -> dict:
        return self.client.call("fps", pid=int(pid), exe=str(exe))

    # writes
    def set_mode(self, name: str, force: bool = False):
        return self.client.call("set_mode", name=name, force=bool(force))

    def set_features(self, changes: dict, force: bool = False):
        return self.client.call("set_features", changes={k: int(v) for k, v in changes.items()},
                                force=bool(force))

    def tuning_preset(self, name: str, force: bool = False):
        return self.client.call("tuning_preset", name=name, force=bool(force))

    def fan_preset(self, choice: str, force: bool = False):
        return self.client.call("fan_preset", choice=choice, force=bool(force))

    def fan_curve(self, levels: list, force: bool = False):
        return self.client.call("fan_curve", levels=[int(v) for v in levels], force=bool(force))

    def fan_verify(self, force: bool = False):
        return self.client.call("fan_verify", force=bool(force))

    def restore(self, force: bool = False, factory: bool = False):
        return self.client.call("restore", force=bool(force), factory=bool(factory))

    def set_battery_mode(self, mode: str, force: bool = False):
        return self.client.call("set_battery_mode", mode=mode, force=bool(force))

    def set_fn_lock(self, on: bool, force: bool = False):
        return self.client.call("set_fn_lock", on=bool(on), force=bool(force))

    def set_win_key_lock(self, on: bool, force: bool = False):
        return self.client.call("set_win_key_lock", on=bool(on), force=bool(force))

    def set_touchpad_lock(self, on: bool, force: bool = False):
        return self.client.call("set_touchpad_lock", on=bool(on), force=bool(force))

    def set_keyboard_backlight(self, level: int, force: bool = False):
        return self.client.call("set_keyboard_backlight", level=int(level), force=bool(force))

    def vantage_pause(self):
        return self.client.call("vantage_pause")

    def vantage_resume(self):
        return self.client.call("vantage_resume")

    def watchdog_tick(self, st=None):
        return None  # the service runs the watchdog itself, all the time
