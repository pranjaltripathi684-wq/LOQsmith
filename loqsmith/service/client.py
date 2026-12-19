# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Same interface as ops.Hardware, but every call goes to the LOQsmith service.

Lets the tray app run as a normal user: it never touches the firmware itself.
"""
from .pipe import ClientBase, PipeClient


class ServiceHardware:
    uses_service = True

    def __init__(self, client: ClientBase | None = None):
        self.client = client or PipeClient()

    def ping(self) -> dict:
        return self.client.call("ping")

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

    def vantage_pause(self):
        return self.client.call("vantage_pause")

    def vantage_resume(self):
        return self.client.call("vantage_resume")

    def watchdog_tick(self, st=None):
        return None  # the service runs the watchdog itself, all the time
