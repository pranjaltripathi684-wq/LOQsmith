"""Live sensor readings (read-only).

Firmware: CPU/GPU temperature and reported CPU frequency from
LENOVO_GAMEZONE_DATA. NVIDIA: power, clocks and load from nvidia-smi.
Note: on this BIOS the GameZone fan-speed getters return 0, so fan RPM
needs another source (to do).
Polling nvidia-smi can keep the dGPU awake, which costs battery.
"""
import shutil
import subprocess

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
                             capture_output=True, text=True, timeout=5, check=True)
    except (subprocess.SubprocessError, OSError):
        return None
    vals = [v.strip() for v in out.stdout.strip().splitlines()[0].split(",")]
    return dict(zip(NV_FIELDS, vals))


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
