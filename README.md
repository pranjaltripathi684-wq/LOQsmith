# LOQsmith

Open-source, auditable hardware control for Lenovo LOQ laptops: a lightweight,
transparent alternative to Lenovo Vantage and Legion Space, which Lenovo does not
offer for LOQ Gen 9.

**Status:** Windows prototype (v0.4). Developed and tested on a LOQ 15ARP9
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

The full firmware capability map for this model is in [docs/](docs/LOQ-15ARP9-83JC-PQCN31WW.md).

## Requirements

- Windows 10/11 on a Lenovo LOQ, **admin terminal** (Windows blocks Lenovo's WMI
  classes, even reads, for normal users)
- Lenovo Energy Management and Gaming Feature drivers
- Python 3.10+ and `pip install -r requirements.txt`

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
- If Lenovo Vantage is running, the panel warns you, and changes are refused unless
  you tick "Allow changes anyway".
- While the app runs, the Custom-mode thermal watchdog is always on.
- The app needs administrator rights; if started without them, it offers to restart
  itself as administrator (one UAC prompt).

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
```

If Vantage or Legion services are running, writes are refused (and logged as
`blocked`) because they control the same settings. Stop them, or pass `--force`.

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
