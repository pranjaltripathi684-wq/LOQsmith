# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Thermal watchdog for Custom mode.

While Custom mode is active, if the CPU or GPU stays at or above its
threshold for `strikes` readings in a row, switch to `fallback` mode and log
it as `watchdog_revert`. Mode changes made by anything else (Fn+Q, Vantage)
are logged as `external_mode_change` / `observed`.

Thresholds sit below the firmware limits seen on LOQ 15ARP9 (CPU 100 C,
GPU 87 C). They are LOQsmith design defaults, not Lenovo values.
"""
import time

from . import journal, machine, power, sensors
from .wmi_client import WmiClient

DEFAULT_CPU_MAX = 95
DEFAULT_GPU_MAX = 85


def run(wmi: WmiClient, interval: float = 2.0, cpu_max: int = DEFAULT_CPU_MAX,
        gpu_max: int = DEFAULT_GPU_MAX, strikes: int = 3, fallback: str = "balanced",
        on_tick=None, max_ticks: int | None = None) -> None:
    reason = machine.read_only_reason()
    if reason:                                  # it could watch, but never step in
        raise RuntimeError(reason)
    hot = 0
    last_mode = power.get_mode(wmi)
    ticks = 0
    while max_ticks is None or ticks < max_ticks:
        ticks += 1
        s = sensors.read(wmi, include_nvidia=False)
        mode = power.get_mode(wmi)
        if mode != last_mode:
            journal.record("external_mode_change", "power_mode", last_mode, None, mode,
                           status="observed", source="watchdog")
            last_mode = mode
        cpu, gpu = s.get("cpu_temp_c") or 0, s.get("gpu_temp_c") or 0
        hot = hot + 1 if (cpu >= cpu_max or gpu >= gpu_max) else 0
        event = None
        if hot >= strikes and mode == power.CUSTOM:
            # A safety revert must not be blocked by conflicting software.
            entry = power.set_mode_value(wmi, power.MODES[fallback], force=True,
                                         action="watchdog_revert")
            event = (f"REVERTED to {fallback}: CPU {cpu}C / GPU {gpu}C for {hot} readings "
                     f"({entry['status']})")
            hot = 0
            last_mode = power.get_mode(wmi)
        if on_tick:
            on_tick(s, mode, hot, event)
        time.sleep(interval)
