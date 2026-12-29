# LOQsmith

Open-source, auditable hardware control for Lenovo LOQ laptops: a lightweight,
transparent alternative to Lenovo Vantage and Legion Space, which Lenovo does not
offer for LOQ Gen 9.

**[Try it in your browser](https://pranjaltripathi684-wq.github.io/LOQsmith/)**: a live demo with a
simulated laptop. Nothing on your device changes.

![The Dashboard: a see-through drawing of the laptop with gauges for CPU and GPU temperature, GPU power and battery, buttons for the four power modes, and charts of the last five minutes](docs/pictures/dashboard.png)

**Status:** Windows prototype (v0.14.0). Developed and tested on a LOQ 15ARP9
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

| Fan curves, never slower than Lenovo's | Tray panel, and the overlay in its three sizes |
|---|---|
| ![The Fans page: a curve with ten points above Lenovo's own, and the choices Lenovo, Cool and Max](docs/pictures/fans.png) | ![The tray panel with power modes, fans, battery and refresh rate, next to the overlay in its three sizes: the frame rate alone, one line with temperatures and GPU power, and a box with a graph of the frame times](docs/pictures/tray-panel-and-overlay.png) |

*The pictures show version 0.14.0 with example values.*

| Feature | Status |
|---|---|
| Power modes (Quiet / Balanced / Performance / Custom) with Fn+Q sync | Working, verified on hardware |
| CPU power and temperature limits (Custom mode) | Reading them works on hardware. Setting them does not yet: the one time it was tried, on battery, the firmware kept its own three power limits. LOQsmith read them back and logged each as not accepted. A try with the charger plugged in is pending |
| GPU power (Custom mode) | Dynamic Boost works: driver limit 60 -> 65 W verified. TGP is stored but ignored by the driver on RTX 3050 A (see [docs](docs/LOQ-15ARP9-83JC-PQCN31WW.md)) |
| Presets (`cool`, `max-gpu`) | `max-gpu` works on hardware. Of `cool`, the GPU part does; its CPU limits were not accepted on battery (see above) |
| Thermal watchdog for Custom mode | Working (simulated tests), also while LOQsmith's own files are damaged or locked, while NVIDIA's tool hangs, and after Windows restarted its WMI service |
| Live sensors (CPU/GPU temperature, GPU power, clock and load) | Working |
| Change journal + restore | Working, verified on hardware |
| Fan curves (firmware `Fan_Set_Table`) | Working, verified on hardware (both fans): presets `cool`, `max` and custom 10-point curves, never slower than Lenovo's own curve |
| Battery: conservation (stops at about 80%), normal, rapid charge; health and cycle count | Working on hardware: every mode change read back correctly |
| Keyboard backlight (off / low / high), Fn lock, Win-key lock, touchpad lock | Keyboard light and Fn lock working on hardware. The light is set through Lenovo's lighting interface (as Lenovo's own software does) and checked through the Energy driver, so Fn+Space continues from the new level: verified on hardware. Win-key and touchpad lock pending |
| Built-in screen refresh rate (60 / 75 / 100 / 120 / 144 Hz) | Working on hardware, with a Lenovo-style popup for each change |
| Tray app (tray icon + quick panel) | Working on hardware: mode switching, fan presets, live sensors, restore |
| Full window (Dashboard, Games, Tuning, Fans, Device, Automation, History) | Working on hardware: keyboard light and Fn lock changed from its Device tab. So were GPU Dynamic Boost from its Tuning tab and a hand-drawn fan curve from its Fans tab, each read back |
| The look since 0.13: your laptop as a see-through drawing with live gauges, and every screen in the colour of the power mode | Working on hardware: power modes and fan presets switched from it, every change read back, and the overlay on during a game. The popups in the new look: tested with made-up values, first run on hardware pending |
| Read-only on laptops and BIOS versions LOQsmith has not been tested on | Built and tested (simulated laptops); this laptop is recognised as tested |
| Privileged service: app runs without admin, writes attributed to the calling program | Working on hardware: runs as SYSTEM, reads the firmware, the app connects without admin, and History names the program behind each change |
| Lenovo Vantage: one-click pause and exact resume of its background services; power-mode changes made outside LOQsmith are logged | Working on hardware: both services paused (disabled and stopped, read back), after which mode and fan changes go through |
| Automatic profiles: rules for "on battery", "plugged in" and "while this game runs" that change power mode, fans, battery mode, keyboard light and refresh rate, and put things back afterwards | Working on hardware: unplugging applied the battery rule about 4 s later and plugging in put every setting back, each change in History with the rule's name. Game rules too: when VALORANT started, its profile switched to Performance and to normal charging, and after the game it put both back; the same with Counter-Strike 2. A setting changed by hand during a game was left as it was |
| Game library: finds the launchers on your PC (Riot Client, Steam, Epic Games, GOG Galaxy, Ubisoft Connect, Xbox) and their games by itself and shows each as its logo, with Play and one-click game profiles. You can add any other game | A game found in Steam, one added by hand and a profile for each work on hardware. New in 0.14: Riot and Xbox games, the launchers and the logos. On this laptop it found VALORANT by itself, and the game's profile switched on and off with it. Xbox games: tested with a simulated PC only. First use of Play and of the launchers' buttons pending |
| Performance overlay: one short line with frame rate, temperatures and GPU power, in the corner you choose; or only the frame rate, or a larger box with more. Click-through, optional auto-show while a game runs | The box works on hardware, auto-show too: it came when a game started and went when the game ended. The two small sizes and the choice of the corner are new in 0.14: tested with made-up values, first run in a game pending |
| FPS counter in the overlay: frame rate, 1% low and a frame-time graph, measured by Intel's PresentMon without touching the game | Working on hardware, also during a real game (VALORANT): live frame rates for an hour and a half. In 0.13.1 the measuring stopped for a few seconds now and then, when the game kept the whole processor busy; with 0.13.2 it ran through 15 minutes of Counter-Strike 2 without a break. Not checked yet: whether they match a game's own counter, and Vulkan and OpenGL games |
| Service runs its own protected copy of Python and checks its own folder permissions at startup | Working on hardware: runs from its own folder in `C:\Program Files\LOQsmith`, and its own check reports only administrators can change it |
| Setup program: installs, updates and removes LOQsmith without Python, and goes back to the old version if the new one does not start | Working on hardware: it took over from the script's installation in 37 seconds, updated 0.11.0 to 0.13.1 in 36 seconds, that to 0.13.2 in 41 and that to 0.14.0 in 41. Each time the new service passed its checks; the updates deleted the old version and left history, rules, game library and original settings exactly as they were. The app runs without admin rights, and after a restart both were running again within a minute. Going back and removing: tested on a simulated PC with every step failing once, and done for real on a Windows machine at GitHub; first time on a LOQ pending |
| Automatic builds: GitHub tests every change, builds the setup program, installs, updates and removes it on a machine used only once, and prepares a draft release | Running on GitHub since 23 Dec 2026: every test passed there, the setup program was built, installed, updated, taken back to the version before and removed, and the draft release was prepared |

The full firmware capability map for this model is in [docs/](docs/LOQ-15ARP9-83JC-PQCN31WW.md).

## Requirements

- Windows 11 on a Lenovo LOQ. The setup program also starts on Windows 10 (1809 or later), but
  nobody has tried LOQsmith there. Windows blocks Lenovo's WMI classes, even reads, for normal
  users, so installing the service needs administrator rights once
- Lenovo Energy Management and Gaming Feature drivers
- Only to run it from the source folder: Python 3.10+ and `pip install -r requirements.txt`

### Which laptops it can change

LOQsmith's setting numbers were worked out and checked on one laptop with one BIOS, and
another model or BIOS may use the same numbers for something else. So it changes Lenovo
settings only on this combination:

| Laptop | Machine type | BIOS |
|---|---|---|
| Lenovo LOQ 15ARP9 | 83JC | PQCN31WW |

Anywhere else it is **read-only**: it shows what it can read, says why, and refuses and logs
every change to a Lenovo setting. `--force` and "Allow changes anyway" do not get around
that. A BIOS update therefore makes LOQsmith read-only until the new version has been
tested. The screen's refresh rate still works, because it is an ordinary Windows setting,
and Lenovo Vantage can still be resumed if LOQsmith paused it.

## Security model

LOQsmith is split in two: a small **service** that runs as SYSTEM and is the only part
allowed to touch the firmware, and the **app**, which runs as a normal user. The service
accepts only a fixed list of typed operations, checks every value against the firmware's
own limits, and logs every attempt with the program that asked for it.

The service never runs code that a normal program could change: it has its **own copy of
Python** (with pywin32 only) in `C:\Program Files\LOQsmith`, owned by Administrators. At
every start the service checks the owner and permissions of its code, its Python and its data
folder, and reports any weakness in its log; the installer shows the result. Details, and the
known limitations, are in [docs/SECURITY.md](docs/SECURITY.md). Have you found a hole in it?
Please [report it privately](docs/SECURITY.md#reporting-a-security-problem), not in an issue.

## Installing

There are two ways. Both install the same service, and Windows asks for administrator rights
once.

### With the setup program

It brings everything it needs, so the PC needs no Python. Get it from the
[releases](https://github.com/pranjaltripathi684-wq/LOQsmith/releases) or
[build it yourself](#building-the-setup-program), then start `LOQsmith-Setup-0.14.0.exe`.
Windows warns that the publisher is unknown, because LOQsmith is not signed yet. If you did not
build the file yourself, compare its SHA-256 with the published one first:

```powershell
Get-FileHash .\LOQsmith-Setup-0.14.0.exe
```

- **Updating**: start the newer setup program. Each version gets a folder of its own, so the
  one in use is never written to. The new one is compared with its list of SHA-256 hashes and
  tried out first; only then are the app and the service switched over. If the new service
  does not answer, or cannot read the firmware although the old one could, the old version
  comes back and is started again.
- It also takes over from an installation made with the script below.
- **Removing**: Settings > Apps > Installed apps. That resumes Lenovo Vantage if LOQsmith
  paused it, and asks whether to delete your data too (history, saved original settings,
  rules, game library). Your laptop keeps the settings it has at that moment: use **Restore
  all** first if you want the original ones back.
- The command-line tool is `C:\Program Files\LOQsmith\loqsmith.cmd`.
- **Is everything as it should be?** From the source folder, `python scripts\try_installer.py`
  compares every installed file with its SHA-256 and looks at the service, the shortcuts and
  the entry in Windows' list of apps. It changes nothing and needs no administrator rights.

### From the source folder

For development, with your own Python:

```powershell
# one-time, from a normal PowerShell in the LOQsmith folder: Windows shows its admin
# prompt, the install runs in a new window and this one reports the result
# (re-run after changing the code, or after updating Python or pywin32)
powershell -ExecutionPolicy Bypass -File .\scripts\install_service.ps1
# then, as your normal user (also starts at login):
.\loqsmith-tray
```

`.\scripts\uninstall_service.ps1` removes it again. Neither script touches an installation
made with the setup program.

With the service installed, nothing in daily use needs admin: not the tray app, not the
window and not the `loqsmith` command-line tool. Admin is only asked for when you
install or remove the service, and by two firmware diagnostics (`loqsmith features`,
`loqsmith fan show --raw`) that read the firmware directly.

Without the service, the tray app still works if started as administrator.

## Tray app

```powershell
pip install -r requirements.txt     # adds PySide6
.\loqsmith-tray                     # starts in the system tray, no console window
```

- The tray icon shows the current mode in Lenovo's colours: **Q** blue, **B** white,
  **P** red, **C** purple. It follows Fn+Q.
- **Left-click** opens the quick panel: your laptop as a see-through drawing with live
  gauges (CPU and GPU temperature, GPU power, battery charge), the power modes, fan curves
  (Lenovo / Cool / Max) and **Restore all**.
- Panel, window, popups and overlay take on the colour of the power mode. LOQsmith draws all
  of it itself, without picture files or downloads; only the logos of games and launchers are
  pictures, from files on your PC. To save battery, nothing keeps moving: there is one short
  wave of light when the mode changes, and popups fade out. If Windows' animation effects are
  switched off, neither happens.
- **Right-click** for a menu: switch mode, restore, quit.
- Lenovo Vantage keeps two background services running even with its window closed,
  and they can switch your settings back. While they run, changes are refused and the
  panel offers **Pause Vantage**: it stops those two services until you click **Resume it**
  (also in the right-click menu). Nothing is uninstalled; each service gets back exactly
  the start type it had, and every step is in History. "Allow changes anyway" is still
  there if you prefer to keep Vantage running.
- Mode changes made outside LOQsmith (Fn+Q, Vantage) show up in History as "Changed elsewhere",
  and so do battery-mode and keyboard-light changes (Fn+Space). A keyboard-light entry
  also records what Lenovo's lighting interface reports, so you can see that both agree.
- The panel also switches the **battery** mode (Normal / Conserve / Rapid, with charge
  and battery health) and the **screen** between its lowest and highest refresh rate.
- The full window's **Device** tab has every everyday control: battery mode, keyboard
  light, Fn lock, Win-key lock, touchpad lock and every refresh rate the screen offers.
  Battery, keyboard and touchpad changes are read back, logged and undone by Restore
  all; the refresh rate is an ordinary Windows setting that the app changes as you.
- Each change made from the panel or window shows a Lenovo-style popup near the bottom of
  the screen (for example "Refresh rate: 60 Hz"). It fades by itself, never takes focus
  and lets clicks through, so it cannot get in the way of a game. Changes that were
  refused or already set show no popup.
- The Custom-mode thermal watchdog runs inside the service, so it keeps working with
  the app closed. Without the service, it runs inside the app.
- **Open LOQsmith** (panel button or right-click menu) opens the full window:
  - **Dashboard**: the laptop with its gauges, warmer at the processor and the graphics chip
    as they heat up, and charts of CPU/GPU temperature and GPU power over the last 5 minutes.
  - **Tuning**: a slider or a few buttons for each CPU/GPU power and temperature limit. Each
    only offers values your firmware allows, and several changes are applied all-or-nothing.
  - **Fans**: drag the 10 points of the fan curve, or move them with the arrow keys. Lenovo's
    own curve is drawn as the minimum and a point cannot go below it.
  - **History**: every write attempt in plain words: the setting, the change, whether it was
    applied, refused or failed, and why. With a filter, and **Restore all**.
  - Closing the window keeps LOQsmith running in the tray.
- With the service installed, the app runs without admin rights. Without it, the app
  offers to install the service or to restart itself as administrator (one UAC prompt).

## Games and the performance overlay

The window's **Games** tab finds your launchers and games by itself:

- **Launchers**: Riot Client, Steam, Epic Games, GOG Galaxy, Ubisoft Connect and Xbox. The ones
  on your PC stand in a row at the top, and a click opens one.
- **Games** from all six, each shown as its logo and nothing else. Click a logo, and its name
  and buttons appear next to the logos. LOQsmith looks when it starts, when you open the tab and
  every five minutes, so a game you install turns up by itself. **Rescan** searches the folder of
  every game again.
- **Add game…** is for all others, such as games from EA, Battle.net or Rockstar.
- Nothing is downloaded and no account is needed. LOQsmith only reads the launchers' own files
  and Windows' lists of installed programs, as you. The logos are on your disk too: a picture
  that the launcher keeps there, or the icon of the game's program.
- **Play** starts the game as its desktop shortcut would, through its launcher.
- **Make a profile** opens the rule editor with the game's program name and sensible
  settings filled in (Performance, highest refresh rate). The profile switches those on
  while the game runs and puts everything back when it closes (see Automatic profiles).
- **Hide** leaves a game out (**Show hidden** brings it back). A game you added yourself has
  **Remove** instead.

The **performance overlay** is one short line at the top right of the screen with the frame rate,
1% low, CPU and GPU temperature, and GPU power, updated every second. On this laptop's screen it covers
about 0.5% of the picture. It never takes focus, and every click goes through it to the game. Switch
it on from the tray menu (Performance overlay), or tick "Show the performance overlay while I play"
in the Games tab. The tick counts at once, also in the middle of a game. Next to it you choose how
the overlay looks:

- **FPS only**: just the frame rate, about 0.1% of the picture.
- **One line**: as described above.
- **Full**: a box, about 3.4% of the picture, with the frame-time graph, the GPU's clock and load, and
  the power mode as well.
- **The corner** of the screen, in case your game shows something important at the top right.

It shows over games in borderless or windowed mode, which is how most games run on Windows 11;
nothing that does not hook into a game can draw over exclusive fullscreen.

The **FPS counter** shows, for the program in front:

- **FPS**: the average over the last second of frames.
- **1% low** ("1%" in the line): the frame rate of the slowest 1% of frames over about 20
  seconds. Far below the FPS means stutter.
- **A graph of frame times** for about the last 10 seconds, in the full size. Higher is slower,
  and the dashed line is 60 FPS, so a stutter shows up as a spike.

It works by listening to Windows' own record of every frame, through Intel's
[PresentMon](https://github.com/GameTechDev/PresentMon), and never touches the game. Windows
allows that only for administrators, so the service runs PresentMon, only while the overlay
(or `loqsmith fps`) asks, and stops it 30 seconds later. The installer downloads it once;
without internet, download `PresentMon-2.6.1-x64.exe` from its release page yourself and add
`-PresentMon <path to the file>` to the install command. If the overlay says "off", run
`loqsmith fps` for the full reason. Without the service there is no FPS counter.

## Automatic profiles

The window's **Automation** tab holds rules that change settings by themselves:

- **When**: on battery, plugged in, or while one of a list of programs runs (pick a
  running game from the list, or type its `.exe` name).
- **Change**: any of power mode, fan curve, battery mode, keyboard light and refresh rate
  (a rate in Hz, or the screen's lowest or highest).

How they behave:

- App rules win over power rules, and a rule higher in the list wins. The winner is
  chosen per setting, so "on battery: 60 Hz" still holds while a game rule that only sets
  the power mode runs.
- A setting changes only when a rule starts or stops, never in between. If you change
  something yourself while a rule runs, it is left as you set it.
- When a rule ends, each of its settings goes back to what it was before the first rule
  changed it, unless you changed it yourself in the meantime. This also works across a
  restart of the tray app, because the rules' state is saved.
- A trigger has to hold for two checks in a row (about 4 seconds), so a launcher that
  restarts its game or a loose charger plug does not flip settings back and forth.
- Every change shows a popup with the rule's name, appears in the tab's recent activity,
  and is in History with the rule as its reason. A change refused because Lenovo Vantage
  is running is tried again once Vantage is paused.

Rules run in the tray app, which starts at login. They are saved in
`%APPDATA%\LOQsmith\rules.json`. A switched-off example rule, "On battery: save power",
is there on first start. `loqsmith rules` lists them and says which hold right now.

## Usage

From the LOQsmith folder (`.\loqsmith` runs `loqsmith.cmd`; `python -m loqsmith` works
too). With the service installed, a normal PowerShell is enough; without it, use an admin
PowerShell. `loqsmith status` says which one is in use:

```powershell
# Read-only
python probe.py --getters          # full firmware capability dump to JSON
.\loqsmith status
.\loqsmith features                # firmware tunables per mode
.\loqsmith sensors --watch 1       # live temperatures, GPU power and clock
.\loqsmith fps --watch 1           # frame rate of the program in front (--app game.exe)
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
.\loqsmith battery conservation    # normal | conservation | rapid (no argument: status + health)
.\loqsmith lock winkey on          # fn | winkey | touchpad, on | off (no argument: status)
.\loqsmith backlight 1             # keyboard light 0-2 (no argument: status)
.\loqsmith display 60              # built-in screen refresh rate (no argument: status)
```

If Vantage or Legion services are running, writes are refused (and logged as
`blocked`) because they control the same settings. Pause Vantage, or pass `--force`.
Uninstalling the service also resumes Vantage if LOQsmith paused it.

### How a write is protected

1. The laptop and its BIOS must be ones LOQsmith was tested on (see above).
2. The journal must be writable: LOQsmith changes nothing that it could not record.
3. The value is checked against the firmware's own min/max, allowed-value list or
   step. Invalid values are refused before anything is written.
4. Conflicting Lenovo software is detected.
5. The value before LOQsmith's first change is saved for `restore`.
6. The value is written, read back and logged as `applied`, `mismatch`, `failed`,
   `blocked` or `noop`.
7. `guard` switches Custom mode back to Balanced if the CPU (95 C) or GPU (85 C)
   stays hot for 3 readings.

The journal and snapshot live in `C:\ProgramData\LOQsmith\`, or in
`%LOCALAPPDATA%\LOQsmith\` if the service was never installed. If the snapshot is ever
damaged, LOQsmith keeps it as `snapshot.json.damaged`, says so in History and starts a new one.
`loqsmith restore --factory` still brings back the firmware's own values for Custom mode.

## Project layout

```
loqsmith/        the package: firmware access, tuning, safety, journal, rules, CLI
loqsmith/gui/    tray app, quick panel, full window, games, rule editor, overlay, popups
probe.py         standalone read-only capability probe
tests/           offline tests against a simulated firmware (real capability tables)
scripts/         script installer, builders, PowerShell hardware test scripts (logs go to logs/)
installer/       the setup program's script, for Inno Setup
package_bin/     start files and icon, used only inside a package
tools/           gpu_stress.html - offline WebGL GPU load for power tests
docs/            per-model firmware capability maps, and the live demo (index.html, demo/)
```

The [live demo](https://pranjaltripathi684-wq.github.io/LOQsmith/) is a copy of the interface for the
browser, without anything to install. Its temperatures, power, frame rates and games are made up. The
limits and fan speeds are the ones a LOQ 15ARP9 reported, and it refuses the same changes as the app.
GitHub Pages serves it from `docs/`.

## Building the setup program

```powershell
python scripts\build_installer.py --list        # the six downloads, about 140 MB in all
python scripts\build_installer.py --download    # fetch what is missing, then build
python scripts\rehearse_installer.py            # try it in a temporary folder, without admin
```

The result is `LOQsmith-build\LOQsmith-Setup-<version>.exe` in your user folder, with its
SHA-256 next to it. Building needs no administrator rights and installs nothing. Each download
is an exact release, refused unless its size and SHA-256 match the values in the scripts.

It first makes a folder with LOQsmith, its own Python, Qt and PresentMon
(`scripts\build_package.py`), lets that folder's own Python check it, and lists the SHA-256 of
every file in `package.json`. [Inno Setup](https://jrsoftware.org/isinfo.php) then turns it
into one file. The tray app has run from this folder on the LOQ 15ARP9 and changed the power
mode through the installed service.

### On GitHub

For every push to `main` and every pull request, GitHub does the same on machines it deletes
afterwards ([build.yml](.github/workflows/build.yml)): it runs every test, builds the setup program, and
then uses it for real, as administrator: a first install, removing it, an update while the app
is open, and an update whose service does not start, after which the version from before has to
run again. These machines have no Lenovo firmware, so changing settings is only ever tested on
the laptop.

If all of that worked on `main`, the setup program and its SHA-256 go into a draft release, with
the text of the version's commit message. Only the owner sees a draft, and only the owner can
publish it, by hand. A version that is published is never changed again: the next release needs a
new version number.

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

## Third-party software

The setup program is made with Inno Setup and contains Python, pywin32, PySide6 and Qt. Their
licences, and links to their source code, are in the installed `licenses` folder; those for Qt
and PySide6 are also in the text of each release. None of them is part of this repository.

The FPS counter uses [PresentMon](https://github.com/GameTechDev/PresentMon) 2.6.1,
copyright Intel Corporation, under the
[MIT licence](https://github.com/GameTechDev/PresentMon/blob/main/LICENSE.txt). It is not
part of this repository: the setup program contains the signed release from GitHub, and the
script installer downloads it. Both use it only if its SHA-256 matches the one in
`loqsmith/framerate.py`.

The live demo contains the font [DINish](https://github.com/playbeing/dinish), copyright The DINish
Project Authors, under the [SIL Open Font License](docs/demo/fonts/OFL.txt).

## License

Copyright (C) 2026 Pranjal Tripathi

LOQsmith is free software: you can redistribute it and/or modify it under the terms of
the GNU General Public License as published by the Free Software Foundation, either
version 3 of the License, or (at your option) any later version. See [LICENSE](LICENSE).

LOQsmith is not affiliated with or endorsed by Lenovo. LOQ, Legion and Vantage are
trademarks of Lenovo.
