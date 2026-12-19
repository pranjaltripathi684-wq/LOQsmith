# LOQsmith security design

LOQsmith changes firmware settings (power limits, fan curves) that Windows only lets
administrators touch. That makes it a privilege boundary: if it is careless, any
program on the laptop can use it to do things it otherwise couldn't. Lenovo's own
Vantage had four such holes in 2025-26 (CVE-2025-6230, -6231, -6232, -13154): a
privileged service that accepted generic SQL, file paths and registry keys from
unprivileged callers. This document describes how LOQsmith avoids that class of bug,
and what is not covered yet.

## Architecture

```
 normal user                                   SYSTEM
┌──────────────────────┐   named pipe    ┌────────────────────────────────┐
│ tray app / window     │ ─────────────▶ │ LOQsmith service               │
│ (no admin rights)     │  typed JSON     │  allowlist + type checks       │
│                       │ ◀───────────── │  firmware limits (ops, tuning) │
└──────────────────────┘                 │  journal (ProgramData)         │
                                          │  thermal watchdog thread       │
                                          └──────────────┬─────────────────┘
                                                         ▼
                                              Lenovo ACPI-WMI firmware
```

- The **app runs as a normal user**. It cannot touch the firmware; Windows denies
  even reads of Lenovo's WMI classes without admin.
- The **service** is the only privileged part. It runs as SYSTEM, started at boot by
  a scheduled task, from `C:\Program Files\LOQsmith`, with **its own copy of Python**
  in `C:\Program Files\LOQsmith\runtime`. The app keeps using your normal Python; that
  is fine because the app never has more rights than you.

## Defences

| Threat | Defence | Where |
|---|---|---|
| Caller sends an arbitrary command (the Vantage CVE pattern) | Fixed allowlist of 12 operations; unknown operations are refused | `service/protocol.py` `OPS` |
| Caller smuggles data in arguments | Every argument typed and range-checked before any firmware code runs; unknown or missing arguments refused; no paths, class or method names ever come from the client | `service/protocol.py` `validate` |
| Valid-looking value that is unsafe for this laptop | Values checked against the firmware's own min/max, allowed-value lists and steps; fan curves never below Lenovo's curve; multi-value changes all-or-nothing | `tuning.py`, `fans.py`, `ops.py` |
| Malformed or huge messages | 64 KiB request limit; malformed JSON refused; protocol version checked | `service/protocol.py` |
| Remote access | Pipe created with `PIPE_REJECT_REMOTE_CLIENTS`; DACL grants nothing to network logons | `service/pipe.py` |
| Another program squats the pipe name and impersonates the service | Pipe created with `FILE_FLAG_FIRST_PIPE_INSTANCE` and never closed between clients; the service refuses to start if the name is taken; the client refuses any pipe not owned by SYSTEM or Administrators | `service/pipe.py` |
| Service impersonates the client | Client connects with `SECURITY_IDENTIFICATION` | `service/pipe.py` |
| Code the service runs is modified by a normal program | Service code **and its own copy of Python** (interpreter, standard library, pywin32 only) built directly inside `Program Files`, so no normal program can touch the files even during the install; every file reset to inherit admin-only write and **owned by Administrators** (an owner can always rewrite permissions); run with `python -I` (no PYTHON* variables, no user site-packages, no current-directory imports) | `scripts/build_runtime.py`, `scripts/install_service.ps1`, `service_bin/run_service.py` |
| A broken copy replaces a working service | The new install is built in `Program Files\LOQsmith.new` and must import everything the service needs, using only its own Python, before the old service is stopped; on any failure nothing changes | `scripts/install_service.ps1` |
| The protection silently stops holding (manual start from a per-user Python, changed permissions, a folder on the import path that users can write) | At every start the service checks the owner and ACL of its code folder, interpreter, Python DLL, pywin32's DLL folder, **every folder on its import path** and its state folder; anything a non-admin could change is named in `service.log` and in `ping`, and the installer prints it in colour | `loqsmith/integrity.py`, `service/check.py` |
| Journal or saved originals tampered with (e.g. a planted "fan format verified" file, or fake originals for restore to write back) | State in `C:\ProgramData\LOQsmith` with inheritance removed: SYSTEM/Administrators full control, Users read-only, owned by Administrators. Restore also re-validates saved fan tables | `scripts/install_service.ps1`, `fans.restore_table` |
| Pausing Lenovo Vantage is abused to stop other services | The pause and resume operations take no arguments: they act only on the two service names fixed in `vantage.py`, and resume ignores any other name in the saved record. Resume only sets automatic, manual or disabled start types. The original settings are saved (admin-only folder) before anything changes; the uninstaller puts them back | `vantage.py`, `service/protocol.py`, `scripts/uninstall_service.ps1` |
| "Who changed my mode?" | Mode changes LOQsmith did not make (Fn+Q, Vantage) are journalled as `observed` by the always-on watchdog | `ops.Hardware._note_mode` |
| "Who changed my fans?" | Every write attempt (applied, refused or failed) journalled with the calling program's path, PID and user | `journal.attributed`, `service/pipe.describe_client` |
| Custom mode overheats with no app open | Thermal watchdog runs inside the service, always | `service/__main__.py` |
| One bad request crashes the service | All exceptions caught per request and returned as errors; the task restarts the service if it exits | `service/protocol.Dispatcher`, install script |

## Known limitations (honest list)

1. **The service's Python is copied from yours at install time.** If something had
   already tampered with your Python *before* you ran the installer, the copy carries
   that over (trust on first install). Afterwards, security updates to Python or
   pywin32 reach the service only when you run the installer again. Fixed in v0.5: the
   service no longer runs your per-user Python from `%LOCALAPPDATA%`, which any program
   running as you could modify to get code run as SYSTEM. A self-contained, signed
   executable (Phase 5) would remove the copy step.
2. **Any interactive user can request changes**, including pausing Lenovo Vantage's two
   services. The pipe allows all interactive users, as Vantage does. Changes stay within firmware limits and are journalled with the
   caller, but they are not blocked. A possible extension is an allowlist of client
   executables by path and hash.
3. **A local program can tie up the service** by connecting and never sending (one pipe
   instance, blocking reads). This is denial of service, not privilege gain. Fix:
   overlapped I/O with timeouts.
4. **`force` bypasses the conflict check** (Lenovo Vantage running). It never bypasses
   firmware limits, and is journalled.
5. **No code signing yet**, so Windows SmartScreen and Defender treat the scripts as
   unknown.
6. **A failed permission check is a warning, not a stop.** If the service finds files a
   normal user could change, it logs and reports it but keeps running, because stopping
   would also stop the thermal watchdog. The installer shows the warning in yellow.
7. **The command-line tool still writes the shared state directly** (from an admin
   terminal) instead of asking the service. Depending on Windows' default-owner policy,
   files it creates there can end up owned by your account, which could then unlock
   them. The service flags such files at startup, and running the installer again gives
   them back to Administrators. Routing the CLI through the service removes this.

## Testing

`tests/test_vantage.py` checks pausing and resuming Vantage against a simulated service
manager (disable before stop, originals saved first, exact restore, a tampered record
cannot reach other services, requests cannot name a service) and the journalling of
outside mode changes. `tests/test_runtime.py` checks the runtime copier (what is copied and what is left
out, refusing to overwrite or to copy something that is not Python), the permission
check against realistic ACLs (Program Files defaults pass; a per-user Python folder,
user write access, inherit-only write, an untrusted owner and a NULL DACL fail), and the
post-install check's verdicts. `tests/test_service.py` checks the protocol (unknown operations, bad types, unknown or
missing arguments, oversized and malformed messages), full request flows through the
dispatcher, caller attribution in the journal, error mapping, and the service
watchdog. `tests/test_gui.py` runs every tray-app test a second time through the
service protocol. The Windows pipe layer itself (`service/pipe.py`) is exercised on
real hardware by `scripts/install_service.ps1`, which runs `service/check.py` with the
service's own Python after installing: ping, a firmware read, and the permission verdict.
