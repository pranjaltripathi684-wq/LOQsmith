# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Live sensor readings (read-only).

Firmware: CPU/GPU temperature and reported CPU frequency from
LENOVO_GAMEZONE_DATA. NVIDIA: power, clocks and load from nvidia-smi.
Note: on this BIOS the GameZone fan-speed getters return 0, so fan RPM
needs another source (to do).
Polling nvidia-smi can keep the dGPU awake, which costs battery.
"""
import subprocess
import sys
import threading
import time

# Without this, every nvidia-smi run from the tray app (no console of its own)
# pops up a console window for a moment.
_NO_WINDOW = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}

from . import integrity
from .wmi_client import WmiClient, WmiError

GZ = "LENOVO_GAMEZONE_DATA"
NV_FIELDS = ["temperature.gpu", "power.draw", "power.limit", "clocks.gr",
             "clocks.mem", "utilization.gpu"]


def _get(wmi: WmiClient, method: str):
    try:
        return wmi.call(GZ, method).get("Data")
    except WmiError:
        return None


def _nvidia_smi() -> str | None:
    """NVIDIA's own tool, where its driver puts it. Never searched for: the service runs it as
    SYSTEM, and any program that can write to a folder on the PATH could put its own there."""
    if sys.platform != "win32":
        return None
    exe = integrity.system32() / "nvidia-smi.exe"
    return str(exe) if exe.is_file() else None


def nvidia() -> dict | None:
    exe = _nvidia_smi()
    if not exe:
        return None
    try:
        out = subprocess.run([exe, f"--query-gpu={','.join(NV_FIELDS)}",
                              "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=5, check=True,
                             **_NO_WINDOW)
    except (subprocess.SubprocessError, OSError):
        return None
    vals = [v.strip() for v in out.stdout.strip().splitlines()[0].split(",")]
    data = dict(zip(NV_FIELDS, vals))
    if data.get("power.limit") in (None, "", "[N/A]", "N/A"):
        data["power.limit"] = _driver_power_limit(exe) or data.get("power.limit")
    return data


def _driver_power_limit(exe: str) -> str | None:
    """Some laptop GPUs report power.limit as N/A in the CSV query; the -q report
    still shows the enforced 'Current Power Limit'."""
    try:
        out = subprocess.run([exe, "-q", "-d", "POWER"], capture_output=True, text=True,
                             timeout=5, check=True, **_NO_WINDOW).stdout
    except (subprocess.SubprocessError, OSError):
        return None
    for line in out.splitlines():
        if line.strip().startswith("Current Power Limit"):
            value = line.split(":", 1)[1].strip()
            if value[:1].isdigit():
                return value.split()[0]
    return None


class GpuDetails:
    """The answers of NVIDIA's tool, which runs beside everything else.

    It normally needs 0.1 s, but seconds while a game loads, and with the graphics driver in
    trouble it may hang for good. Nobody may wait for that, least of all the watchdog. So ask()
    only starts it, and answer() gives the newest answer there is."""

    WAIT_S = 0.5         # answer() waits until this long after ask(), not longer
    KEEP_S = 10.0        # an older answer says nothing about now

    def __init__(self):
        self._lock = threading.Lock()
        self._done = threading.Event()
        self._running = False
        self._asked = self._answered = 0.0
        self._answer: dict | None = None

    def ask(self) -> None:
        with self._lock:
            if self._running:
                return                   # never two at the same time
            self._running, self._asked = True, time.monotonic()
            self._done.clear()
        threading.Thread(target=self._run, name="nvidia-smi", daemon=True).start()

    def _run(self) -> None:
        try:
            answer = nvidia()
        except Exception:  # noqa: BLE001 - e.g. an empty answer
            answer = None
        with self._lock:
            if answer:
                self._answer, self._answered = answer, time.monotonic()
            self._running = False
            self._done.set()

    def answer(self) -> dict | None:
        self._done.wait(max(0.0, self._asked + self.WAIT_S - time.monotonic()))
        with self._lock:
            old = time.monotonic() - self._answered > self.KEEP_S
            return None if old else self._answer


def read(wmi: WmiClient) -> dict:
    """What the firmware says; the GPU's details come from GpuDetails."""
    freq = _get(wmi, "GetCpuFrequency")
    return {
        "cpu_temp_c": _get(wmi, "GetCPUTemp"),
        "gpu_temp_c": _get(wmi, "GetGPUTemp"),
        # firmware packs two 16-bit MHz values; meaning of each half unconfirmed
        "cpu_freq_mhz": [freq >> 16, freq & 0xFFFF] if isinstance(freq, int) else None,
    }
