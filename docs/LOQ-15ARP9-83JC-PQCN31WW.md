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
| CPU frequency | `GetCpuFrequency` = 0x109A109A (two 16-bit halves, both 4250 MHz). Same value in every read so far; may be max boost rather than live clock (unconfirmed) |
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
