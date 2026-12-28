# LOQsmith security design

LOQsmith changes firmware settings (power limits, fan curves) that Windows only lets
administrators touch. That makes it a privilege boundary: if it is careless, any
program on the laptop can use it to do things it otherwise couldn't. Lenovo's own
Vantage had four such holes in 2025-26 (CVE-2025-6230, -6231, -6232, -13154): a
privileged service that accepted generic SQL, file paths and registry keys from
unprivileged callers. This document describes how LOQsmith avoids that class of bug,
and what is not covered yet.

## Reporting a security problem

Please don't open a public issue for it: everyone could read about the hole before there is a
fix. [Report it privately](https://github.com/pranjaltripathi684-wq/LOQsmith/security/advisories/new)
instead (on GitHub: **Security and quality**, then **Report a vulnerability**). Only the
maintainer sees that. If GitHub does not offer it, open an issue that says only that you have
found a security problem, without any details, and you will be invited to a private one.

It helps to know the version (it is in the window's title), what a program without
administrator rights can do with the problem, and how to make it happen.

Fixes go into the newest version only. One person looks after LOQsmith, so an answer can take
a few days.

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
  in the `runtime` folder there. The setup program puts each version into a folder of its
  own, `versions\<version>`, and the app runs from there too, as a normal user. With the
  script installer the app keeps using your normal Python; that is fine because the app
  never has more rights than you.

## Defences

| Threat | Defence | Where |
|---|---|---|
| Caller sends an arbitrary command (the Vantage CVE pattern) | Fixed allowlist of 21 operations; unknown operations are refused | `service/protocol.py` `OPS` |
| Caller smuggles data in arguments | Every argument typed and range-checked before any firmware code runs; unknown or missing arguments refused; no paths, class or method names ever come from the client | `service/protocol.py` `validate` |
| The firmware's setting numbers mean something else on this laptop (another model, or a BIOS update) | Every firmware write first checks the machine type and BIOS version, which Windows takes from the firmware and only administrators can change, against the combinations tested on real hardware. On any other, or if they cannot be read, the write is refused and logged, and `force` does not get around it. The watchdog then only watches | `machine.py`, `safety.gate`, `ops.Hardware._writing`, `tests/test_machine.py` |
| Valid-looking value that is unsafe for this laptop | Values checked against the firmware's own min/max, allowed-value lists and steps; fan curves never below Lenovo's curve; multi-value changes all-or-nothing | `tuning.py`, `fans.py`, `ops.py` |
| Malformed or huge messages | 64 KiB request limit; malformed JSON refused; protocol version checked | `service/protocol.py` |
| Remote access | Pipe created with `PIPE_REJECT_REMOTE_CLIENTS`; DACL grants nothing to network logons | `service/pipe.py` |
| Another program squats the pipe name and impersonates the service | Pipe created with `FILE_FLAG_FIRST_PIPE_INSTANCE` and never closed between clients; the service refuses to start if the name is taken; the client refuses any pipe not owned by SYSTEM or Administrators | `service/pipe.py` |
| Service impersonates the client | Client connects with `SECURITY_IDENTIFICATION` | `service/pipe.py` |
| Code the service runs is modified by a normal program | Service code **and its own copy of Python** (interpreter, standard library, pywin32 only) built directly inside `Program Files`, so no normal program can touch the files even during the install; every file reset to inherit admin-only write and **owned by Administrators** (an owner can always rewrite permissions); run with `python -I` (no PYTHON* variables, no user site-packages, no current-directory imports) | `installer.lock_down`, `scripts/build_runtime.py`, `scripts/install_service.ps1`, `service_bin/run_service.py` |
| A file is planted where the service loads it by itself. pywin32 keeps a cache in the temp folder, for the service `C:\Windows\Temp\gen_py`, where any program may create files, and reading a manipulated one runs code. Found and proven with a harmless file in December 2026; LOQsmith up to 0.10.1 is affected if that folder is missing when the service starts | The service's Python brings its own, empty cache inside the protected folder, and pywin32 then never looks at the temp folder. The package check and the installer's test refuse a version whose cache is anywhere else, and the check at every start includes it | `scripts/build_runtime.py` `empty_com_cache`, `installer.self_test`, `integrity.runtime_paths`, `tests/test_runtime.py` |
| A broken, changed or incomplete version replaces a working one | Setup program: the version in use is never written to. The new folder is first closed to normal users, then every file is compared with `package.json`, then its own Python loads everything the service needs. Only after that is the old service stopped. If the new one does not answer from its own folder within a minute, or cannot read the firmware although the old one could, the old task and shortcuts are put back and the old service is started again. The task always names a complete version, so a power cut does no harm. Script installer: the new copy is built in `Program Files\LOQsmith.new` and must pass the same import test before the old service is stopped | `installer.install`, `tests/test_installer.py`, `scripts/install_service.ps1` |
| `C:\ProgramData\LOQsmith` is prepared by another program before the first install, as a folder it can write to or as a link to somewhere else | The setup program creates the folder with its final permissions in one step. One that exists already is only used if it is a real folder that nobody but administrators can change; otherwise setup stops and says so | `installer.Windows.prepare_state`, `tests/installer_windows.py` |
| The uninstaller deletes something that is not LOQsmith's | Outside its own program folder it deletes a fixed list of file names, never follows a link, and deletes data only if the user says yes | `installer.delete_files`, `installer/loqsmith.iss` |
| Another program tells the app to quit (the installer does, before an update) | The app's own pipe understands two words, `show` and `quit`, and only the same user and administrators can write to it. They could end the app anyway, and the service with its watchdog goes on | `gui/app.py` `_answer`, `tests/test_gui.py` |
| The protection silently stops holding (manual start from a per-user Python, changed permissions, a folder on the import path that users can write) | At every start the service checks the owner and ACL of its code folder, interpreter, Python DLL, pywin32's DLL folder, **every folder on its import path** and its state folder; anything a non-admin could change is named in `service.log` and in `ping`, and the installer prints it in colour | `loqsmith/integrity.py`, `service/check.py` |
| Journal or saved originals tampered with (e.g. a planted "fan format verified" file, or fake originals for restore to write back) | State in `C:\ProgramData\LOQsmith` with inheritance removed: SYSTEM/Administrators full control, Users read-only, owned by Administrators. Restore also re-validates saved fan tables | `scripts/install_service.ps1`, `fans.restore_table` |
| Pausing Lenovo Vantage is abused to stop other services | The pause and resume operations take no arguments: they act only on the two service names fixed in `vantage.py`, and resume ignores any other name in the saved record. Resume only sets automatic, manual or disabled start types. The original settings are saved (admin-only folder) before anything changes; both uninstallers put them back | `vantage.py`, `service/protocol.py`, `installer.uninstall`, `scripts/uninstall_service.ps1` |
| The service runs a third-party program as SYSTEM (PresentMon, for the FPS counter), which could be swapped or steered | One pinned release: the installer keeps the download only if its SHA-256 matches, and the service checks the SHA-256 again before **every** start, together with the owner and ACL of the file and its folder; if either fails it is not started. The command line is fixed in the code. The `fps` request carries a process ID and a program name, which only choose which measured result is returned and never reach PresentMon. Its output is treated as untrusted text (bounded lines, checked numbers, bounded memory). It runs only while someone asks, in a job object that ends it with the service, and none of its options that write files is used. Its tracing session, which has a fixed name, is ended through Windows' own interface, without starting a program (up to 0.13.1 with `logman.exe`) | `framerate.py`, `service/protocol.py`, `scripts/install_service.ps1`, `tests/test_framerate.py` |
| The service starts a program that only has the right name. For the GPU's details it runs NVIDIA's `nvidia-smi` as SYSTEM, and any program may ask for them. Up to 0.13.0 it looked for that name in the folders on the PC's PATH. Where a normal program can write to one of these, and NVIDIA's own tool is missing or comes later, a planted program would have run with full rights. Found and shown with a harmless file in December 2026, fixed in 0.13.1 | Only the one in Windows' `System32` folder is started, by its full path and with fixed arguments. NVIDIA's driver puts it there, and only administrators can write there. If it is missing, the GPU's details are left out. Windows itself says where that folder is, not an environment variable. A pinned SHA-256 is not possible here, because every driver update changes the file | `sensors._nvidia_smi`, `integrity.system32`, `tests/test_trouble.py` |
| A request to Lenovo's Energy Management driver does something unintended | Only the exact requests in `energy.allowed()` are ever sent: battery reads and the four documented charge-mode commands, Fn lock read/on/off, and keyboard-light reads and level writes built from the light's own capability value. Anything else is refused before it reaches the driver, and every write is read back | `energy.py`, `tests/test_devices.py` |
| A lighting request changes something other than the keyboard light | The lighting interface is only used for lighting ID 0, only where Lenovo lists it with exactly one more level than the driver's top level (the same light), and only with state type 0 and a level already checked against the driver's range. Class, method and ID are fixed in the code; nothing about them comes from the caller. The driver reads the result back, and the driver alone is used if the interface does not change the light | `devices.lighting_ok`, `devices._put_keyboard` |
| A rule (automatic profile) is used to do something the buttons cannot | Rules live in the user's own folder and are treated as untrusted input: every field is checked against fixed choices and ranges, program names must look like `name.exe`, unknown fields are refused, and a rule that fails is left out rather than half used. A rule can only ask for the same service operations the app's buttons use, through the same checks, so editing the file gains nothing a user program could not already do | `automation.validate_rule`, `automation.load_rules` |
| The label sent with an automatic change is abused | The optional `why` text (e.g. "Rule: On battery") is at most 120 printable characters, is only stored and shown, never interpreted, and sits next to the caller identity the service determines itself | `service/protocol.why_of`, `journal.because` |
| A game entry starts something it should not | The library only reads the launchers' own files and registry entries, as the user, and never changes them. Play hands Windows only a checked target: a Steam, Ubisoft or GOG link with a numeric ID, an Epic link made of plain IDs, a Windows app link made of a package's name, or a program file that exists (from GOG's registry or picked by you). Riot's games are started like Riot's own shortcut does it: `RiotClientServices.exe`, where Riot's file says it is, with two arguments, each of which may only hold small letters, digits and `_`. Anything else, such as other arguments, other URL schemes or a missing file, is refused. The library file in the user's folder is re-checked when read. Launchers are never read from it: each is looked up again when you click it. Play is as safe as the launcher's own shortcut, not safer: Riot and Steam let every user of the PC change the files in their folders | `library.launch_target`, `library.open_launcher`, `library._clean_game` |
| A launcher's file or a logo is made to harm the program that reads it | Only the app reads them, with your rights; the service never sees a game, a launcher or a picture. An app's description is read up to 1 MB, and one that is no valid XML counts as no game. Pictures over 4096 pixels are left out, and of an `.ico` at most 32 sizes are looked at | `library._store_app`, `gui/logos.py` |
| Another user of the PC makes the app sign in at a server of theirs. Some launchers' files can be changed by every user, and any program that talks to the service may give a reason for its change | A path to another computer (`\\server\...`) in a launcher's file is not opened. Names of games and reasons in History are shown as plain text. Up to 0.13.2 Qt took some of them for HTML and would have loaded a picture they name, from another computer too | `library._on_this_pc`, `gui/controls.py` (`tip`, `label`) |
| A caller sets a value this laptop does not support | Each everyday control is checked against what the firmware reports (supported? which light levels?) before writing; the protocol also checks types and ranges | `devices.check`, `service/protocol.py` |
| "Who changed my mode?" | Mode, battery-mode and keyboard-light changes LOQsmith did not make (Fn+Q, Fn+Space, Vantage) are journalled as `observed` by the always-on watchdog | `ops.Hardware._note_mode`, `_note_battery`, `_note_keyboard` |
| "Who changed my fans?" | Every write attempt (applied, refused or failed) journalled with the calling program's path, PID and user | `journal.attributed`, `service/pipe.describe_client` |
| A program keeps the journal locked, so that a change is not recorded. Being allowed to read a file is enough for that | LOQsmith then changes nothing until the lock is gone. If the lock comes in the middle of a change, its entry is kept and written as soon as that is possible, and until then every other change is refused. Only the watchdog, and resuming Lenovo Vantage, do not wait for the journal | `safety.require_journal`, `journal.record`, `tests/test_trouble.py` |
| Custom mode overheats with no app open | Thermal watchdog runs inside the service, always. It needs nothing but the power mode and the temperatures from the firmware: damaged or locked files, a full disk or a failing search for Lenovo software do not stop it (up to 0.13.0 each of them could), and if Windows' WMI service restarts, LOQsmith connects again. NVIDIA's tool, which gives the GPU's details and may hang when the graphics driver is in trouble, runs beside it (up to 0.13.1 the watchdog waited for that tool) | `service/__main__.py`, `ops.Hardware.watchdog_tick`, `tests/test_trouble.py` |
| A power cut damages the journal or the saved originals | Saved files are replaced in one step, so there is always the old one or the new one. Damaged lines in the journal are left out. Damaged originals are set aside and reported in History, instead of being used or stopping every change | `journal.write_json`, `journal.tail`, `safety.remember_original`, `tests/test_trouble.py` |
| A download that goes into the setup program is swapped or tampered with | Each one, the compiler (Inno Setup) included, is pinned by size and SHA-256 and checked before anything in it is unpacked or run, also if it was already downloaded. `package.json` lists the SHA-256 of every packaged file | `scripts/build_package.py`, `scripts/build_installer.py`, `tests/test_package.py` |
| The published setup program contains something that is not in the source, or somebody else gets to change it | GitHub builds it from the public source, on a machine used only once. Only GitHub's own actions are used, each pinned to one commit, and every download that goes into the setup program is compared with a SHA-256 from the source. Pull requests may only read, and there are no secrets. Only the last step may write to the repository: it runs one script of ours with nothing installed, and that can only make a draft. It takes the setup program from the repository's cache, which only the job that built and tried it may fill. The owner publishes the draft by hand | `.github/workflows/build.yml`, `scripts/draft_release.py`, `tests/test_workflow.py` |
| What a program sends lands in the wrong place in the service's memory | While a read is waiting, Windows writes into its buffer by itself, so every buffer is kept until its read has really ended. One function does all the reading, and a test fails if a buffer is given back earlier. 0.10.1 and 0.11 did give it back too early, in the last read of every connection: a program could change single bytes that the service already used for something else. That can crash the service, and a skilled attacker might have gained its rights. Found and shown on a test copy in December 2026, fixed in 0.12 | `service/pipe.PipeServer._read`, `tests/test_pipe.py` |
| One program ties up the service by connecting and staying silent, or by never reading its answer | Every wait on a client ends after 2 seconds; then it is disconnected and named in `service.log`. A client that is gone before the service looks no longer blocks the pipe (until 0.10.1 that stopped the service answering anyone until it was restarted) | `service/pipe.PipeServer`, `tests/test_pipe.py` |
| One bad request crashes the service | All exceptions caught per request and returned as errors; the task restarts the service if it exits | `service/protocol.Dispatcher`, install script |

## Known limitations (honest list)

1. **Security updates to Python and pywin32 reach the service only with a new install.**
   The setup program brings the official releases, pinned by SHA-256, so an update means a
   new LOQsmith version. The script installer copies *your* Python instead: if something had
   already tampered with it before you ran the installer, the copy carries that over.
2. **Any interactive user can request changes**, including pausing Lenovo Vantage's two
   services. The pipe allows all interactive users, as Vantage does. Changes stay within firmware limits and are journalled with the
   caller, but they are not blocked. A possible extension is an allowlist of client
   executables by path and hash.
3. **A local program can still slow the service down.** One that connects again and again
   can take up to a few seconds of every turn, so the app may wait or say the service is
   busy. It cannot block it for good (fixed in 0.10.1), and it gains no rights. The
   thermal watchdog runs on its own thread and is not affected. One that keeps every
   processor busy slows the service down like any other program. Up to 0.11 it could hold up
   its answers for minutes and nearly stop the watchdog (one round in 30 seconds instead of
   12), because Windows runs scheduled tasks below normal priority unless told otherwise
   (fixed in 0.12). A program that keeps the journal locked stops every change for that
   time, except the watchdog's. If it locks the journal in the middle of a change, and the
   service or the PC is stopped before the lock is gone, the entry about that one change is
   lost.
4. **`force` bypasses the conflict check** (Lenovo Vantage running). It never bypasses
   firmware limits or the tested-laptop check, and is journalled.
5. **No code signing yet.** Windows cannot tell who made the setup program: SmartScreen warns
   about it, and Smart App Control, where it is on, blocks it. Compare its SHA-256 with the
   published one before you start it, because it gets administrator rights. Both come from the
   same release on GitHub, so this finds a damaged or swapped download, but not a release made
   by someone who got into the owner's GitHub account. GitHub and its build machines are trusted
   too: they could change what they build.
6. **A failed permission check is a warning, not a stop.** If the service finds files a
   normal user could change, it logs and reports it but keeps running, because stopping
   would also stop the thermal watchdog. The installer shows the warning in yellow.
7. **Without the service, the command-line tool writes the shared state directly.** Since
   0.7.1 the CLI goes through the service whenever it runs, like the app, so this only
   happens when someone uses it from an admin terminal with the service stopped or
   removed. Depending on Windows' default-owner policy, files it creates there can then
   end up owned by your account, which could unlock them. The service flags such files at
   startup, and running the installer again gives them back to Administrators.
8. **The script installers relaunch themselves for admin rights.** Started from a normal
   PowerShell, `install_service.ps1` and `uninstall_service.ps1` ask Windows (the usual
   UAC prompt) to run the same file again as administrator, with `-ExecutionPolicy
   Bypass` for that one process. They run whatever is in your LOQsmith folder, exactly
   as before when you opened an admin PowerShell yourself; the prompt does not make the
   folder's contents any more trusted, so keep it a folder only you write to.
9. **PresentMon is trusted at its pinned version.** The hash proves the service runs exactly
   the release Intel published, not that the release has no bugs. It parses event data that
   any program on the laptop can influence, with SYSTEM rights, while the overlay shows.
   Without the overlay or `loqsmith fps` it never runs, and leaving its file out turns off
   only the FPS counter.
10. **Any interactive user can read frame rates** of any running program by naming it. That
   says which programs draw and how fast, which Task Manager largely shows anyway.

## Testing

`tests/test_devices.py` checks the driver allowlist (write codes refused, keyboard writes
only with a valid capability), every everyday control against simulated firmware
(read-back, mismatch, noop, conflicts, restore, tampered saved values) and the refresh
rate logic. It also models the Fn+Space problem: firmware that keeps the lighting level
itself, so a driver-only write leaves Fn+Space behind, and checks that LOQsmith's writes
keep every level in step, fall back to the driver when needed, repair a level left behind
by 0.7 and log Fn+Space changes as `observed`. `tests/test_cli.py` checks that the
command-line tool goes through the service, says when it needs admin and when it does
not, and that its firmware diagnostics refuse to run without admin.
`tests/test_automation.py` checks the rules engine (two-check triggers, per-setting
priority, never undoing a change you made yourself, putting settings back when a rule
ends, state kept across restarts, retry once Vantage is paused), rule and state-file
checks, and the reason shown in History, through the service and directly.
`tests/test_library.py` checks the launcher scanners against a simulated PC (Riot, two Steam
libraries, tools and half-installed games skipped, both layouts of Steam's pictures, Epic, GOG,
Ubisoft and Xbox), program-name guesses, the launch checks (links with extra parts, other
schemes, arguments of a Riot game that are none, and missing programs refused), a tampered library
file and paths to other computers. `tests/test_logos.py` checks how logos are read: damaged, empty and
huge pictures, icons in many sizes. `tests/test_games.py` checks the Games tab, one-click profiles
that run while the game does, and the overlay. `tests/test_look.py` checks, among the look, that names
and reasons from outside are never taken for HTML.
`tests/test_framerate.py` checks the FPS counter against simulated PresentMon output: odd
and hostile lines, the FPS, 1% low and graph numbers, starting, idle stop, crash and retry,
the old session ended before a new start, a missing, changed or writable file never started,
bad arguments refused, and (on Windows) that the job object really ends a process.
`tests/test_probe_daily.py` checks that the Phase 2 probe can only read.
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
service protocol. `tests/test_machine.py` checks that on an untested laptop or
BIOS every writing operation is refused and logged, forced or not, and that nothing reaches
the simulated firmware. `tests/test_package.py` checks the package builder: changed, short, endless or
redirected downloads are refused, archives cannot write outside the package, and PySide6 stays
out of the service's Python. `tests/test_installer.py` installs, updates and removes LOQsmith on a
simulated PC while every step fails once, fails always, fails together with a second one, or is
the last before a power cut, and checks that a complete version is always left in use; the real
Windows calls are tried in temp folders under throwaway names (`tests/installer_windows.py`).
`tests/test_build_installer.py` checks the setup program's builder and what its script shares with
the code. `scripts/rehearse_installer.py` runs the finished setup program itself, with a small
stand-in for LOQsmith and without administrator rights: install, update, repair, failure, crash and
removal. `scripts/try_installer.py --trial` uses the real one as administrator, on GitHub's machines
only; `tests/test_try_installer.py` checks that it notices each thing that can go wrong, and that it
refuses to run on anybody's own PC. `tests/test_workflow.py` checks the rules of the automatic
builds, and `tests/test_draft_release.py` that they cannot publish anything or touch a published
version. `tests/test_pipe.py` runs the pipe server on real Windows pipes with
throwaway names: silent clients, clients that never read, clients that leave at once,
several at a time, large and oversized messages. `tests/test_trouble.py` checks what LOQsmith
does when something else goes wrong: a program with the name of NVIDIA's tool is never started;
the watchdog ends Custom mode at 98 C although files are damaged or locked, the disk is full,
the search for Lenovo software fails or NVIDIA's tool hangs; nothing is changed while the journal is locked; saved
files are replaced in one step; and after Windows' WMI service restarted there is a new
connection, but no change is ever sent twice. The service's own pipe is exercised on
real hardware by both installers, which run `service/check.py` with the service's own Python
after installing: ping, a firmware read, and the permission verdict.
