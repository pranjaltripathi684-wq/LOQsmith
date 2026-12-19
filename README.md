# LOQsmith

Open-source, auditable hardware control for Lenovo LOQ laptops: a lightweight,
transparent alternative to Lenovo Vantage and Legion Space, which Lenovo does not
offer for LOQ Gen 9.

**Status:** Windows prototype (v0.6). Developed and tested on a LOQ 15ARP9
(83JC, BIOS PQCN31WW, Ryzen 5 7235HS, RTX 3050 A Laptop GPU).

## Why another tool?

Every existing option either runs entirely with full privileges or hides what it
writes to the firmware. LOQsmith is built around three ideas:

- **Talk to the firmware directly, through Lenovo's own ACPI-WMI interface.**
  No direct embedded-controller writes, no Lenovo background services required.
- **Every write is checked, verified and recorded.** Values are validated against the
  firmware's own limits before writing, read back afterwards, and logged with the
  outcome. Refused attempts are logged too.
- **Everything is reversible.** Original values are saved before the first change;
  `loqsmith restore` puts them back.

No ads, no account, no telemetry.

## What it can do (LOQ 15ARP9)

| Feature | Status |
|---|---|
| Power modes (Quiet / Balanced / Performance / Custom) with Fn+Q sync | Working, verified on hardware |
| CPU power and temperature limits (Custom mode) | Working, validated against firmware limits |
| GPU power (Custom mode) | Dynamic Boost works: driver limit 60 -> 65 W verified. TGP is stored but ignored by the driver on RTX 3050 A (see [docs](docs/LOQ-15ARP9-83JC-PQCN31WW.md)) |
| Presets (`cool`, `max-gpu`) | Working |
| Thermal watchdog for Custom mode | Working (simulated tests) |
| Live sensors (CPU/GPU temperature, GPU power and clocks) | Working |
| Change journal + restore | Working, verified on hardware |
| Fan curves (firmware `Fan_Set_Table`) | Working, verified on hardware (both fans): presets `cool`, `max` and custom 10-point curves, never slower than Lenovo's own curve |
| Battery conservation / rapid charge | Planned |
| Keyboard backlight, Win key / touchpad lock | Planned |
| Tray app (tray icon + quick panel) | Working on hardware: mode switching, fan presets, live sensors, restore. Full window next |
| Full window (Dashboard, Tuning, Fans, History) | Built and tested offscreen; first run on hardware pending |
| Privileged service: app runs without admin, writes attributed to the calling program | Working on hardware: runs as SYSTEM, reads the firmware, the app connects without admin, and History names the program behind each change |
| Lenovo Vantage: one-click pause and exact resume of its background services; power-mode changes made outside LOQsmith are logged | Working on hardware: both services paused (disabled and stopped, read back), after which mode and fan changes go through |
| Service runs its own protected copy of Python and checks its own folder permissions at startup | Working on hardware: runs from `C:\Program Files\LOQsmith\runtime`, and its own check reports only administrators can change it |

The full firmware capability map for this model is in [docs/](docs/LOQ-15ARP9-83JC-PQCN31WW.md).

## Requirements

- Windows 10/11 on a Lenovo LOQ. Windows blocks Lenovo's WMI classes, even reads, for
  normal users, so you need an **admin terminal** once to install the service (or every
  time, if you run LOQsmith without the service)
- Lenovo Energy Management and Gaming Feature drivers
- Python 3.10+ and `pip install -r requirements.txt`

## Security model

LOQsmith is split in two: a small **service** that runs as SYSTEM and is the only part
allowed to touch the firmware, and the **app**, which runs as a normal user. The service
accepts only a fixed list of typed operations, checks every value against the firmware's
own limits, and logs every attempt with the program that asked for it.

The service never runs code that a normal program could change: the installer gives it
its **own copy of Python** (with pywin32 only) in `C:\Program Files\LOQsmith`, owned by
Administrators. At every start the service checks the owner and permissions of its code,
its Python and its data folder, and reports any weakness in its log; the installer shows
the result. Details, and the known limitations, are in [docs/SECURITY.md](docs/SECURITY.md).

```powershell
# one-time, from an ADMIN PowerShell in the LOQsmith folder
# (re-run after changing the code, or after updating Python or pywin32)
powershell -ExecutionPolicy Bypass -File .\scripts\install_service.ps1
# then, as your normal user (also starts at login):
.\loqsmith-tray
```

Without the service, the tray app still works if started as administrator.

## Tray app

```powershell
pip install -r requirements.txt     # adds PySide6
.\loqsmith-tray                     # starts in the system tray, no console window
```

- The tray icon shows the current mode in Lenovo's colours: **Q** blue, **B** white,
  **P** red, **C** purple. It follows Fn+Q.
- **Left-click** opens the quick panel: power modes, fan curves (Lenovo / Cool / Max),
  live CPU/GPU temperature and GPU power, and **Restore all**.
- **Right-click** for a menu: switch mode, restore, quit.
- Lenovo Vantage keeps two background services running even with its window closed,
  and they can switch your settings back. While they run, changes are refused and the
  panel offers **Pause Vantage**: it stops those two services until you click **Resume**
  (also in the right-click menu). Nothing is uninstalled; each service gets back exactly
  the start type it had, and every step is in History. "Allow changes anyway" is still
  there if you prefer to keep Vantage running.
- Mode changes made outside LOQsmith (Fn+Q, Vantage) show up in History as "observed".
- The Custom-mode thermal watchdog runs inside the service, so it keeps working with
  the app closed. Without the service, it runs inside the app.
- **Open LOQsmith** (panel button or right-click menu) opens the full window:
  - **Dashboard**: live charts of CPU/GPU temperature and GPU power over the last 5 minutes.
  - **Tuning**: sliders and dropdowns for CPU/GPU power and temperature limits. Each control
    only offers values your firmware allows, and several changes are applied all-or-nothing.
  - **Fans**: drag the 10 points of the fan curve. Lenovo's own curve is drawn as the minimum
    and a point cannot go below it.
  - **History**: every write attempt (applied, blocked, mismatch...) with a filter, and
    **Restore all**.
  - Closing the window keeps LOQsmith running in the tray.
- With the service installed, the app runs without admin rights. Without it, the app
  offers to install the service or to restart itself as administrator (one UAC prompt).

## Usage

From the LOQsmith folder in an admin PowerShell (`.\loqsmith` runs `loqsmith.cmd`;
`python -m loqsmith` works too):

```powershell
# Read-only
python probe.py --getters          # full firmware capability dump to JSON
.\loqsmith status
.\loqsmith features                # firmware tunables per mode
.\loqsmith sensors --watch 1       # live temps, clocks, GPU power
.\loqsmith watch                   # shows each mode change as you press Fn+Q
.\loqsmith tune list               # tunable settings and allowed values
.\loqsmith journal                 # every write attempt, including refused ones
.\loqsmith fan show                # Lenovo's stored fan curves + the live table

# Changes settings
.\loqsmith mode set performance    # quiet | balanced | performance | custom
.\loqsmith tune set cpu_spl 45     # switches to Custom mode first
.\loqsmith tune preset cool        # cool | max-gpu
.\loqsmith fan verify              # writes the current fan table back unchanged to prove the format
.\loqsmith fan preset cool         # cool | max  (or: fan set 3 4 5 6 7 8 8 8 8 8)
.\loqsmith guard                   # thermal watchdog while in Custom mode
.\loqsmith restore                 # original values and mode
.\loqsmith restore --factory       # firmware defaults for Custom mode
.\loqsmith vantage pause           # stop Lenovo Vantage's background services (reversible)
.\loqsmith vantage resume          # give them back exactly the settings they had
.\loqsmith vantage status
```

If Vantage or Legion services are running, writes are refused (and logged as
`blocked`) because they control the same settings. Pause Vantage, or pass `--force`.
Uninstalling the service also resumes Vantage if LOQsmith paused it.

### How a write is protected

1. The value is checked against the firmware's own min/max, allowed-value list or
   step. Invalid values are refused before anything is written.
2. Conflicting Lenovo software is detected.
3. The value before LOQsmith's first change is saved for `restore`.
4. The value is written, read back and logged as `applied`, `mismatch`, `failed`,
   `blocked` or `noop`.
5. `guard` switches Custom mode back to Balanced if the CPU (95 C) or GPU (85 C)
   stays hot for 3 readings.

The journal and snapshot live in `%LOCALAPPDATA%\LOQsmith\`.

## Project layout

```
loqsmith/        the package: firmware access, tuning, safety, journal, CLI
probe.py         standalone read-only capability probe
tests/           offline tests against a simulated firmware (real capability tables)
scripts/         PowerShell hardware test scripts (logs go to logs/)
tools/           gpu_stress.html - offline WebGL GPU load for power tests
docs/            per-model firmware capability maps
```

## Tests

```
python -m unittest discover -s tests -v
```

The tests run on any OS. They simulate the firmware using the capability tables read
from a real LOQ 15ARP9 (`tests/fixtures`).

## Safety

LOQsmith changes firmware settings. It only writes values the firmware itself reports
as allowed, but use it at your own risk. GPU overclocking and Extreme mode are not
exposed. Fan curves can only be made more aggressive than Lenovo's own Custom curve. If anything misbehaves, run `.\loqsmith restore`, or pick a mode
with Fn+Q.

## License

Copyright (C) 2026 Pranjal Tripathi

LOQsmith is free software: you can redistribute it and/or modify it under the terms of
the GNU General Public License as published by the Free Software Foundation, either
version 3 of the License, or (at your option) any later version. See [LICENSE](LICENSE).

LOQsmith is not affiliated with or endorsed by Lenovo. LOQ, Legion and Vantage are
trademarks of Lenovo.
