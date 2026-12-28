# LOQ 15ARP9 (83JC), BIOS PQCN31WW: firmware capability map

Collected with `probe.py --getters` on 2026-12-17. Windows 11 build 26300.
AMD Ryzen 5 7235HS, NVIDIA GeForce RTX 3050 A Laptop GPU, 144 Hz panel.
All data was read-only; no settings were changed to produce it.

## Access

- **Without admin, every `LENOVO_*` class returns "Access denied"**, reads included.
  A non-admin UI therefore needs a privileged background service. That is the
  planned architecture.
- Running Lenovo services: `LenovoVantageService`, `ImControllerService`,
  `LenovoFnAndFunctionKeys`.

## Power modes (`LENOVO_GAMEZONE_DATA`)

| Value | Mode | Evidence |
|---|---|---|
| 1 | Quiet | Fn+Q event + `GetSmartFanMode` (confirmed) |
| 2 | Balanced | Fn+Q event + `GetSmartFanMode` (confirmed) |
| 3 | Performance | Fn+Q event + `GetSmartFanMode` (confirmed); also set by LOQsmith and read back |
| 224 (0xE0) | Extreme | Firmware tables only; **not** in the Fn+Q cycle |
| 255 (0xFF) | Custom | Fn+Q event (confirmed); the only mode whose tunables are writable |

**Fn+Q cycle on this BIOS:** Balanced -> Performance -> Custom -> Quiet -> Balanced.
The event `LENOVO_GAMEZONE_THERMAL_MODE_EVENT` carries the new mode in `mode`.

**Set test (2026-12-17):** `SetSmartFanMode(Data=3)` then `Data=2`; both read back
correctly.

## What is supported

| Area | Result |
|---|---|
| Power mode get/set | `GetSmartFanMode` / `SetSmartFanMode(Data)` |
| Fn+Q events | `LENOVO_GAMEZONE_THERMAL_MODE_EVENT` (`mode`) |
| CPU / GPU temperature | `GetCPUTemp` / `GetGPUTemp` in C (live) |
| NVIDIA power limit | `nvidia-smi` reports `power.limit` as N/A on this GPU; power draw works |
| CPU frequency | `GetCpuFrequency` = 0x109A109A (two 16-bit halves, both 4250 MHz). **Not a live clock**: on 24 Dec 2026, read through the installed service, it was the same at 66 and 67 C idle and at 72 C with one core busy, as in every read before. So LOQsmith no longer shows it |
| Fan RPM | **Not via GameZone**: `GetFanCount`, `GetFan1Speed` and `GetFan2Speed` all return 0 |
| Fan curves | `LENOVO_FAN_METHOD.Fan_Get_Table(FanID, SensorID)` / `Fan_Set_Table(FanTable)`; 15 tables (2 fans x 3 sensors x 5 modes), 10 points each, max 4800 RPM (4300 in extreme) |
| Keyboard light | White backlight: `LENOVO_LIGHTING_METHOD.Get/Set_Lighting_Current_Status(Lighting_ID=0, ...)`, 3 brightness levels |
| Win key lock | Supported (`IsSupportDisableWinKey` = 1) |
| Touchpad lock | Supported (`IsSupportDisableTP` = 1) |
| Panel | 60-144 Hz; **no overdrive** (`IsSupportOD` = 0); `LENOVO_PANEL_METHOD` not supported |
| GPU mode switch (Hybrid/dGPU) | **Not supported** (`IsSupportIGPUMode` = 0) |
| G-Sync toggle | Not supported (`IsSupportGSync` = 0) |
| GPU overclock | `IsSupportGpuOC` = 5; `GPU_OC_DATA`: core +0-200 MHz (step 50), memory +0-400 MHz (step 200) |
| CPU tuning | `LENOVO_GAMEZONE_CPU_OC_DATA`: 12 entries, float-encoded (e.g. 53.0, 42.0-54.0, +/-0.16); meaning not yet decoded |
| Memory OC | Not supported |
| Battery conservation / rapid charge | **No WMI method found.** Likely handled by the Energy Management driver instead (to investigate). `GetPowerChargeMode` = 2 |
| AI engine | `LENOVO_INTELLIGENT_OP_LIST` lists `LNVMLT001-005.exe` |

## Tunables (`LENOVO_CAPABILITY_DATA_01` + `LENOVO_OTHER_METHOD.GetFeatureValue`)

ID layout: `device | feature | mode | type`, one byte each. `GetFeatureValue`
returns the **active** value whatever mode byte is passed. Names are guesses.

| ID | Guessed name | Range | Quiet | Bal | Perf | Extreme | Custom | Now |
|---|---|---|---|---|---|---|---|---|
| 01.01 | CPU sPPT (W) | 45-100 | 50 | 54 | 100 | 100 | 54 | 54 |
| 01.02 | CPU SPL (W) | 40-70 | 45 | 54 | 60 | 65 | 54 | 54 |
| 01.03 | CPU fPPT (W) | 55-125 | 60 | 65 | 125 | 125 | 65 | 65 |
| 01.04 | CPU temp limit (C) | 85-100 | 100 | 100 | 100 | 100 | 100 | 100 |
| 01.06 | CPU/APU limit (W) | 25-45 | 30 | 45 | 45 | 45 | 45 | 45 |
| 02.01 | GPU Dynamic Boost (W) | 10-25 | 5 | 10 | 15 | 15 | 10 | 10 |
| 02.02 | GPU cTGP (W) | 50-65 | 50 | 50 | 50 | 50 | 50 | 50 |
| 02.03 | GPU temp limit (C) | 75-87 | 87 | 87 | 87 | 87 | 87 | 87 |
| 02.04 | GPU-related limit (W) | 10-60 | 15 | 45 | 45 | 45 | 45 | 45 |
| 02.05 | GPU state flag | - | - | - | - | - | - | 0/16/17 |
| 02.0B | GPU setting | 0-15 | 15 | 0 | 0 | 0 | 0 | 0 |

Only the custom-mode entries have capability bit 0x04 set (7 or 1031), which
suggests tunables are writable **only in Custom mode**. This matches the Linux
kernel documentation for the same interface.

## Open questions

- A source for fan RPM.
- The Windows method for battery conservation and rapid charge.
- The exact meaning of 01.06, 02.04, 02.05, 02.0B and the CPU OC data.

## Write tests on real hardware (2026-12-17)

| Test | Result |
|---|---|
| `SetFeatureValue(IDs=0x0202FF00, value=55)` in Custom mode | Read back 55 (applied) |
| Restore to 50, then mode 255 -> 2 | Both read back correctly |
| Write while Vantage/ImController are running, without `--force` | Refused and logged as `blocked` |
| GPU TGP 62 (not in `LENOVO_DISCRETE_DATA` list 50/55/60/65) | Refused before writing |
| Vantage overriding LOQsmith's value within ~3 s | Not observed |

Open: whether the 55 W TGP takes effect under GPU load. `nvidia-smi` reports
no power limit on this GPU, so check power draw while gaming.

## CPU power limits: not taken on battery (journal, 2026-12-26, service 0.13.2)

The first try, with the preset "Cooler" from the app's Tuning tab, in Custom mode. The laptop had been
on battery for five minutes. Each value was read back at once.

| Time | Tunable | Before | Written | Read back | |
|---|---|---|---|---|---|
| 16:49:41 | 01.01 CPU sPPT | 54 | 45 | 54 | not accepted |
| 16:49:41 | 01.02 CPU SPL | 54 | 40 | 54 | not accepted |
| 16:49:42 | 01.03 CPU fPPT | 65 | 55 | 65 | not accepted |
| 16:49:42 | 02.01 GPU Dynamic Boost | 15 | 10 | 10 | applied |

- `SetFeatureValue` reported no error for the three CPU limits. All three values are inside the
  ranges that the firmware itself reports.
- Seven seconds before, 02.01 had gone from 10 to 15 ("More GPU power"), so writing tunables did work.
- Open: whether battery power is the reason, and whether the firmware takes the values later than
  they were read back. Next try: with the charger plugged in.

## GPU power under load (2026-12-17, plugged in, WebGL stress at 98-99% load)

| Run | Setting | GPU power | Clock | GPU temp |
|---|---|---|---|---|
| A | Balanced, cTGP 50 | ~59.9 W steady | ~2550 MHz | to 72 C |
| B | Custom, requested cTGP 65 | ~59.9 W (no change) | ~2500 MHz | to 78 C |

- The ~60 W ceiling equals 02.02 (50 W) + 02.01 (10 W), which supports reading
  02.02 as base cTGP and 02.01 as Dynamic Boost (inference).
- `SetFeatureValue` for cTGP 65 **under load** read back 50 (`mismatch`). The same
  write made earlier with the GPU idle held: restore found 65 and reset it. 55 at idle read back 55.
  Hypothesis: the firmware only accepts cTGP changes while the dGPU is idle. Being
  tested with `gpu_test2.ps1`.

### Result of the idle test (`gpu_test2.ps1`, 2026-12-17 21:11)

- cTGP 65 set with the GPU idle: **accepted** (read back 65) and still 65 after 40 s of load.
- GPU power under 98-99% load: **still capped at ~60 W** (max 60.00 W), identical to cTGP 50.

Conclusion: the firmware only accepts cTGP writes while the dGPU is idle, and on the
RTX 3050 A Laptop GPU raising cTGP above 50 has **no measurable effect**. The ~60 W
cap comes from below Lenovo's firmware, most likely the GPU's own maximum power limit
(check with `nvidia-smi -q -d POWER`). LOQsmith should label this setting accordingly.

### What the NVIDIA driver actually enforces (`gpu_limit_test.ps1`, 2026-12-17 21:24)

`nvidia-smi -q -d POWER` on the RTX 3050 A: Default Power Limit 50 W, Max Power Limit
65 W, Min 5 W. "Current Power Limit" after each LOQsmith change:

| State | Current Power Limit |
|---|---|
| Balanced (baseline) | 60 W |
| Custom, firmware defaults | 60 W |
| cTGP 65 / cTGP 55 | **60 W (unchanged)** |
| cTGP 50 + Dynamic Boost 15 | **65 W** |
| After restore (Balanced) | 60 W |

- **Dynamic Boost (02.01) is the effective GPU power knob**: the driver picks up the
  change within seconds. The enforced limit = 50 W base + boost, capped at 65 W.
- **cTGP (02.02) writes are stored but ignored** by the driver on this GPU (the
  driver's Default Power Limit stays 50 W). The earlier 60 W load ceiling matches this.
- **External mode changes were seen during the test**: the mode went Balanced -> Performance
  within 6 s of LOQsmith setting Balanced, and Custom -> Performance within 6 s of
  LOQsmith setting Custom. LOQsmith never selects Performance by itself, so another program
  switched it, most likely Lenovo Vantage's automatic/AI performance tuning
  (Vantage services were running). Not yet confirmed: repeat with Vantage stopped.
- The "Quiet" reading of 65 W is therefore unreliable: the mode was probably switched
  back to Performance (firmware default boost 15) before the reading.

## Fan tables (`fan_test.ps1`, 2026-12-17 21:43)

- `Fan_Get_Table(fan, sensor)` returns ten **levels**, not RPM. Live table on all six
  fan/sensor pairs, in Balanced and Custom: `[1, 2, 3, 4, 5, 6, 7, 8, 8, 8]`.
- A level selects an entry in the Custom-mode RPM list from `LENOVO_FAN_TABLE_DATA`:
  1=1400, 2=1700, 3=1900, 4=2200, 5=2500, 6=3100, 7=3500, 8+=4800 RPM.
- `SensorTable` returns the same numbers as `FanTable` (not temperatures) on this BIOS.
  The temperature thresholds come from `LENOVO_FAN_TABLE_DATA` instead.
- **Frame format verified:** writing `{1, 0, u32 10, ten u16 levels}` with the values
  just read left all six tables unchanged (`fan verify` = noop).
- Lenovo's stored curves per mode, in RPM: Quiet and Balanced start at 0 RPM (fans can
  stop); Custom and Performance start at 1400 RPM; Extreme starts at 1500 and is
  capped at 4300 RPM.

## Fan curve control confirmed (`fan_curve_test.ps1`, 2026-12-17 21:49)

| Step | Firmware read-back | Observed |
|---|---|---|
| `fan preset max` (all points level 8) | `[8 x 10]` on all six fan/sensor tables | Fans **clearly loud** (full speed); CPU 54 -> 46 C about 25 s after the write |
| `fan preset cool` `[3,4,5,6,7,8,8,8,8,8]` | matches | Quieter than max |
| `restore` (Lenovo `[1..8,8,8]`, Balanced) | matches | Quieter still |

Fan curves set through `LENOVO_FAN_METHOD.Fan_Set_Table` take effect on both fans. The
roughly 25 s lag before temperatures fell suggests the EC applies a new table on its own
schedule (or at the next temperature step); not measured precisely, since this BIOS
reports no fan RPM.

A curve drawn by hand on the app's Fans tab, `[3,4,5,6,7,7,7,8,8,8]`, was applied and read back on
2026-12-27, 14:59:50, and `cool` again five seconds later (journal, service 0.13.2).

## Everyday controls (`probe_daily.py`, read-only, 2026-12-19, plugged in)

| Control | Where | Reading | Notes |
|---|---|---|---|
| Battery charge mode | Energy Management driver, code `0x831020F8`, read request `0xFF` | `0x00820022`: conservation (bit 5); rapid charge would be bit 2 | Battery held at 79.5% on AC and not charging, which confirms the reading |
| Fn lock | driver code `0x831020E8`, read request `0x2` | `0x00000200`: bit 10 clear, off | One-level backlight bit (bit 4) clear |
| Keyboard backlight | driver code `0x83102144`, capability request `0x1` | capability `0x5`: levels 0-2; status (request `0x22`) `0x5`: level 2 (high) | `LENOVO_LIGHTING_DATA` lists only Lighting_Id 0 / Control_Interface 1 / Type 0, not the white-keyboard entry (0, 0, 1) LLT uses, so the driver path applies |
| Win-key lock | `LENOVO_GAMEZONE_DATA` `IsSupportDisableWinKey`, `GetWinKeyStatus` | supported (1), unlocked (0) | |
| Touchpad lock | `IsSupportDisableTP`, `GetTPStatus` | supported (1), unlocked (0) | `LENOVO_UTILITY_DATA.GetIfSupportOrVersion(0x12)` = 0: not the precision-touchpad path |
| Power adapter | `GetPowerChargeMode` | 1: charging normally | |
| Built-in screen | `LENOVO_INTERNAL_PANEL_REFRESH_RATE_DATA`; Windows display modes | BOE0C29 on embedded DisplayPort (`VideoOutputTechnology` 11), 60-144 Hz; Windows lists 30, 48, 60, 75, 100, 120, 144 Hz at 1920x1080 | Attached to the NVIDIA adapter; `LENOVO_PANEL_METHOD` has no instance and `IsSupportOD` = 0 (no overdrive) |
| Battery health | `BatteryStaticData`, `BatteryFullChargedCapacity`, `BatteryCycleCount` | 58,170 of 60,000 mWh (97.0%), 368 cycles | |

Writes, each read back on hardware on 2026-12-19 (journal): battery mode (normal, conservation,
rapid), Fn lock (on, off), keyboard light (levels 0 to 2). Win-key and touchpad lock: still pending.

### Keyboard light and Fn+Space (0.7.1)

- The keyboard light is also reported by Lenovo's lighting interface: `LENOVO_LIGHTING_DATA` lists lighting ID 0 (control interface 1, type 0) with 3 brightness levels, and `LENOVO_LIGHTING_METHOD.Get_Lighting_Current_Status(0)` returned level 3 while the Energy driver reported level 2 (high): the lighting interface counts from 1 (1 = off).
- With 0.7 (driver writes only), Fn+Space misbehaved after a LOQsmith change (reported 2026-12-19).
- 0.7.1 sets the light through the lighting interface (state type 0, level + 1), checks it through the driver, and falls back to the driver alone if needed. Fn+Space changes are logged as `observed` with the lighting interface's reading.
- Verified on hardware (2026-12-19, service 0.7.1): Off, Low and High each went through the lighting interface, the driver read back the same level, the interface reported it too, and Fn+Space then continued from the level LOQsmith set.
- Fn+Space presses within 15 s of a LOQsmith change to the same level were not logged as `observed` in 0.7.1; fixed afterwards (only the latest entry counts).

## Frame rate through PresentMon (0.10.0, 2026-12-21)

- PresentMon 2.6.1 runs as SYSTEM from the LOQsmith service on Windows 11 and reports frames
  with LOQsmith's fixed command line. Measured with `fps` requests to service 0.10.0: a desktop
  program (runtime DXGI) gave live values within about 6 s of the first request.
- `service.log`: started 17:20:40, stopped 17:21:01 after the overlay stopped asking.
- A program that draws only when something changes shows a low frame rate and long frame times
  (up to 737 ms here). That is how it draws, not a slow GPU.
- With a real game (2026-12-25, 03:04-04:41, service 0.13.1, VALORANT, runtime DXGI): requests to
  the service returned 109 to 144 FPS, 1% low 55 to 96. From 03:07 to 03:11 and at 03:23 the app asked
  only every 11 to 26 seconds, so the service stopped PresentMon and started it again (`service.log`).
- Why it asked so seldom, timed for a minute at 03:25 during the game: `nvidia-smi` took 0.3 to 1.1 s
  per start, with two starts for each reading. The search for Lenovo's services through WMI took 1 to
  2.1 s, every 10 s. Both ran one after the other on the thread that also reads the firmware, so a
  simple `ping` took up to 4.7 s. Windows' service manager lists the same 127 services in 3 ms. Since
  0.13.2 the search asks there, `nvidia-smi` runs beside the rest, and PresentMon runs for 30 s after
  the last request instead of 10. First run: 2026-12-26, during Counter-Strike 2 (19:07:29-19:26:14 in the
  journal), PresentMon ran from 19:08:23 to 19:23:22 without a stop (`service.log`).
- Not checked yet: agreement with a game's own FPS counter, and Vulkan and OpenGL games.
- When PresentMon is ended, its event-tracing session goes on until somebody ends that, too. On
  2026-12-24, 21:17, that failed once (service 0.11.0): Windows' `logman` had not answered after
  15 seconds, and the service gave up (`service.log`). Windows' own log
  (Kernel-EventTracing/Admin) shows the session still running at 21:20. It ended at the latest
  with the shutdown at 22:33. Since 0.13.2 the service asks Windows directly (`ControlTraceW`,
  about 0.1 ms on this laptop when there is no such session) and tries up to four times. On 2026-12-26
  PresentMon was ended twice (01:55:51 and 19:23:22), and `service.log` reports no trouble with
  its session, which it would if all four tries had failed.
