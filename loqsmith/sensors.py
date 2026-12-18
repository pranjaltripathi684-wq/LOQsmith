# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Live sensor readings (read-only).

Firmware: CPU/GPU temperature and reported CPU frequency from
LENOVO_GAMEZONE_DATA. NVIDIA: power, clocks and load from nvidia-smi.
Note: on this BIOS the GameZone fan-speed getters return 0, so fan RPM
needs another source (to do).
Polling nvidia-smi can keep the dGPU awake, which costs battery.
"""
import shutil
import subprocess
import sys

# Without this, every nvidia-smi run from the tray app (no console of its own)
# pops up a console window for a moment.
_NO_WINDOW = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}

from .wmi_client import WmiClient, WmiError

GZ = "LENOVO_GAMEZONE_DATA"
NV_FIELDS = ["temperature.gpu", "power.draw", "power.limit", "clocks.gr",
             "clocks.mem", "utilization.gpu"]


def _get(wmi: WmiClient, method: str):
    try:
        return wmi.call(GZ, method).get("Data")
    except WmiError:
        return None


def nvidia() -> dict | None:
    exe = shutil.which("nvidia-smi")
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


def read(wmi: WmiClient, include_nvidia: bool = True) -> dict:
    freq = _get(wmi, "GetCpuFrequency")
    data = {
        "cpu_temp_c": _get(wmi, "GetCPUTemp"),
        "gpu_temp_c": _get(wmi, "GetGPUTemp"),
        # firmware packs two 16-bit MHz values; meaning of each half unconfirmed
        "cpu_freq_mhz": [freq >> 16, freq & 0xFFFF] if isinstance(freq, int) else None,
    }
    if include_nvidia:
        data["nvidia"] = nvidia()
    return data
