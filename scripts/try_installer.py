# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Is LOQsmith installed completely? And does its setup program work for real?

    python scripts\\try_installer.py            look at the LOQsmith installed on this PC
    python scripts\\try_installer.py --trial    install, update and remove it (GitHub only)

Without --trial it changes nothing and needs no administrator rights: it compares every file
with the version's list, and looks at the service, the shortcuts and the entry in Windows' list
of installed apps.

--trial does with the finished setup program what people will do with it: a first install,
removing it, updating an earlier version, and an update whose service does not start, after
which the version from before must run again. After each step it looks as above. That replaces
and deletes whatever LOQsmith is on the PC, so it refuses to run anywhere but on the machines
that GitHub lends for a single run (.github/workflows/build.yml). They have no Lenovo firmware:
changing settings can only be tested on a real laptop. scripts/rehearse_installer.py goes
through more ways to fail, but in a temporary folder and with a stand-in for installer.py.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import build_installer  # noqa: E402
import build_package  # noqa: E402
from loqsmith import __version__, installer, package, sysinfo  # noqa: E402

ENTRY = "{5E8D8912-C4EE-4955-817E-0786C93F9CA2}_is1"       # AppId in installer/loqsmith.iss
ENTRIES = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
EARLIER, BROKEN = "0.0.1", "99.0.0"             # versions that only exist for the trial
MAIN_FOLDER = [installer.COMMAND, "unins000.dat", "unins000.exe", installer.VERSIONS]
HISTORY = ("journal.jsonl", "service.log")      # LOQsmith only ever adds to these
RUN_S, APP_S = 400, 60
NORMAL = 8                  # priority of ordinary programs; a scheduled task gets 6 unless it asks
TASK_NS = "{http://schemas.microsoft.com/windows/2004/02/mit/task}"

NOTHING = {"versions": [], "files": [], "main folder": [], "command": None, "service": None,
           "task": None, "Start menu": None, "at sign-in": None, "list of apps": None}


class Wrong(Exception):
    """Something is not as it should be. The text says what."""


class Setup(NamedTuple):
    version: str
    program: Path


# ---- looking -------------------------------------------------------------------------------

def look(pc) -> dict:
    """What is installed, piece by piece."""
    versions = pc.app / installer.VERSIONS
    folders = sorted(versions.iterdir()) if versions.is_dir() else []
    beside = sorted(pc.app.iterdir()) if pc.app.is_dir() else []
    command = pc.app / installer.COMMAND
    return {
        "versions": [f.name for f in folders],
        "files": [d for f in folders for d in _damage(f)],
        "main folder": [p.name for p in beside],
        "uninstaller": {p.name: package.sha256_of(p) for p in beside if p.name.startswith("unins")},
        "command": command.read_bytes() if command.is_file() else None,
        "service": pc.service(),
        "task": _task(pc),
        "Start menu": pc.shortcut_target(pc.start_menu) if pc.start_menu.exists() else None,
        "at sign-in": pc.shortcut_target(pc.login) if pc.login.exists() else None,
        "list of apps": pc.entry(),
    }


def _damage(folder: Path) -> list[str]:
    try:
        return package.differences(folder)
    except ValueError as e:                     # no list of files
        return [str(e)]


def _task(pc) -> dict | str | None:
    try:
        xml = pc.task()
    except Exception as e:  # noqa: BLE001 - shown as it is, instead of what the task does
        return installer.explain(e)
    if xml is None:
        return None
    root = ET.fromstring(xml.split("?>", 1)[-1])
    return {"runs": root.findtext(f".//{TASK_NS}Command"),
            "as": root.findtext(f".//{TASK_NS}UserId")}


def complete(pc, folder: Path) -> dict:
    """What look() finds if the version in this folder is installed, whole and running."""
    version, python = folder.name.split("-")[0], folder / "runtime" / "pythonw.exe"
    return {
        "versions": [folder.name], "files": [], "main folder": MAIN_FOLDER,
        "command": installer.command_file(folder),
        "service": {"version": version, "runs from": folder / "runtime", "protected": True,
                    "FPS counter": True, "priority": NORMAL},
        "task": {"runs": str(python), "as": "S-1-5-18"},
        "Start menu": python, "at sign-in": python,
        "list of apps": {"DisplayName": "LOQsmith", "DisplayVersion": version,
                         "UninstallString": f'"{pc.app / "unins000.exe"}"'},
    }


def compare(got: dict, want: dict) -> None:
    wrong = [f"{what}: {got[what]}\n  should be: {right}" for what, right in want.items()
             if got[what] != right]
    if wrong:
        raise Wrong("\n".join(wrong))


def look_here(pc) -> int:
    seen = look(pc)
    if not seen["versions"]:
        print("LOQsmith is not installed here (or not with its setup program).")
        return 1
    folders = [pc.app / installer.VERSIONS / name for name in seen["versions"]]
    used = [f for f in folders if seen["Start menu"] and f in seen["Start menu"].parents]
    folder = (used or folders)[-1]
    want = complete(pc, folder)
    if not pc.is_admin():
        del want["task"]                        # Windows shows it to administrators only
    try:
        compare(seen, want)
    except Wrong as e:
        print(f"LOQsmith in {folder} is not complete:\n{e}")
        return 1
    print(f"LOQsmith {seen['service']['version']} is complete and its service runs, from {folder}")
    return 0


# ---- the trial -----------------------------------------------------------------------------

def why_not_here(pc, env) -> str | None:
    """Why the trial must not run on this PC; None if it may."""
    if env.get("GITHUB_ACTIONS") != "true" or env.get("RUNNER_ENVIRONMENT") != "github-hosted":
        return "it installs and removes LOQsmith for real, so it only runs on GitHub's own machines"
    if pc.app.exists() or pc.state.exists() or pc.entry() or pc.task() or pc.service():
        return "LOQsmith is already on this PC, and the trial would delete it"
    return None


def trial(pc, this: Setup, earlier: Setup, broken: Setup, say=print) -> None:
    """Raises Wrong at the first step after which something is not as it should be."""
    say(f"== A first install: {this.version}")
    install(pc, this)
    say("== Removing it while the app is open")
    with_the_app_open(pc, lambda: remove(pc))
    say(f"== An update from {earlier.version} to {this.version} while the app is open")
    install(pc, earlier)
    with_the_app_open(pc, lambda: install(pc, this))
    say("== An update whose service does not start: back to the version from before")
    with_the_app_open(pc, lambda: fail_to_update(pc, broken))
    say("== Removing it again")
    with_the_app_open(pc, lambda: remove(pc))       # the app also works after going back


def install(pc, setup: Setup) -> None:
    before = history(pc)
    run(pc, setup.program)
    compare(look(pc), complete(pc, pc.app / installer.VERSIONS / setup.version))
    still_there(pc, before)


def remove(pc) -> None:
    before = history(pc)
    run(pc, pc.app / "unins000.exe")
    end = pc.clock() + 15                       # it deletes itself a moment after it has ended
    while pc.app.exists() and pc.clock() < end:
        pc.sleep(0.5)
    compare(look(pc), NOTHING)
    still_there(pc, before)


def fail_to_update(pc, broken: Setup) -> None:
    before, noted = look(pc), history(pc)
    code, log = pc.run(broken.program)
    if code == 0:
        raise Wrong("the update should have failed, but the setup program says that it worked")
    if "The version you had is running again." not in log:
        raise Wrong(f"it did not go back as planned (code {code}):\n{useful(log)}")
    compare(look(pc), before)
    still_there(pc, noted)


def run(pc, program: Path) -> None:
    code, log = pc.run(program)
    if code:
        raise Wrong(f"{program.name} ended with code {code}:\n{useful(log)}")


def with_the_app_open(pc, action) -> None:
    """The installer has to close the app, politely: it may be saving something."""
    app = pc.start_app()
    action()
    code = app.exit_code()
    if code is None:
        raise Wrong("the app is still running")
    if code:
        raise Wrong(f"the app did not close when it was asked to, and was ended (code {code})")


def history(pc) -> dict[str, bytes]:
    return {name: (pc.state / name).read_bytes() for name in HISTORY
            if (pc.state / name).is_file()}


def still_there(pc, before: dict[str, bytes]) -> None:
    now = history(pc)
    if not now:
        raise Wrong(f"no history in {pc.state}: the service has not written its service.log")
    for name, data in before.items():
        if not now.get(name, b"").startswith(data):
            raise Wrong(f"{name} was deleted or started afresh: LOQsmith's data must stay")


# ---- the setup programs it needs --------------------------------------------------------------

def variant(real: Path, folder: Path, version: str, broken: bool = False,
            run=build_package.run_packaged) -> Path:
    """A copy of the finished package that calls itself another version. The broken one passes
    every check that the installer makes before the switch, but its service ends at once."""
    shutil.copytree(real, folder)
    start = folder / "loqsmith" / "__init__.py"
    text = start.read_text(encoding="utf-8")
    start.write_text(text.replace(f'"{__version__}"', f'"{version}"'), encoding="utf-8", newline="\n")
    # or Python would replace the old compiled copy at the first start: a changed file
    build_package.compile_all(folder, run, ["loqsmith/__init__.py"])
    if broken:
        (folder / "run_service.py").write_text('raise SystemExit("broken on purpose")\n')
    info = {**package.read_manifest(folder), "version": version, "files": package.file_list(folder)}
    (folder / package.MANIFEST).write_text(json.dumps(info, indent=1), encoding="utf-8", newline="\n")
    return folder


def make_setups(work: Path) -> list[Setup]:
    """This version's setup program, as build_installer.py left it, an earlier version and a
    broken one."""
    setups = [Setup(__version__, work / f"LOQsmith-Setup-{__version__}.exe")]
    if not setups[0].program.is_file():
        raise SystemExit(f"{setups[0].program} is missing: run scripts\\build_installer.py first")
    iscc = build_installer.compiler(work)
    folder = Path(tempfile.mkdtemp(prefix="trial-", dir=work))
    for version in (EARLIER, BROKEN):
        copy = variant(work / f"LOQsmith-{__version__}", folder / version, version,
                       broken=version == BROKEN)
        out = folder / f"LOQsmith-Setup-{version}.exe"
        setups.append(Setup(version, build_installer.compile_setup(iscc, copy, version, out,
                                                                   compress=False)))
    return setups


# ---- Windows -----------------------------------------------------------------------------------

class RealPC(installer.Windows):  # pragma: no cover - needs Windows, the trial also GitHub
    """What the installer itself uses, plus the setup program, the app and the list of apps."""

    def __init__(self):
        super().__init__()
        self.logs: list[Path] = []

    def run(self, program: Path) -> tuple[int, str]:
        """Run a setup program or the uninstaller without questions. (exit code, its log)"""
        handle, name = tempfile.mkstemp(prefix=f"{program.stem}-", suffix=".txt")
        os.close(handle)
        self.logs.append(Path(name))
        started = time.monotonic()
        done = subprocess.run([str(program), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                               f"/LOG={name}"], timeout=RUN_S)
        print(f"   {program.name}: code {done.returncode}, {time.monotonic() - started:.0f} s")
        return done.returncode, _read(self.logs[-1])

    def service(self) -> dict | None:
        import win32com.client
        import win32pipe
        from loqsmith.service import pipe

        class Client(pipe.PipeClient):
            def _check_owner(self, handle):
                super()._check_owner(handle)
                self.pid = win32pipe.GetNamedPipeServerProcessId(handle)
        client = Client()
        try:
            info = client.call("ping")
        except Exception:  # noqa: BLE001 - whatever the reason, it does not answer
            return None
        process = win32com.client.GetObject(f"winmgmts:Win32_Process.Handle='{client.pid}'")
        runtime, fps = info.get("runtime") or {}, info.get("fps") or {}
        return {"version": info.get("version"), "runs from": Path(str(runtime.get("path"))),
                "protected": runtime.get("protected") or runtime.get("weak") or runtime.get("error"),
                "FPS counter": fps.get("ready") or fps.get("detail"),
                "priority": process.Priority}

    def entry(self) -> dict | None:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"{ENTRIES}\{ENTRY}", 0,
                                winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                return {name: winreg.QueryValueEx(key, name)[0]
                        for name in ("DisplayName", "DisplayVersion", "UninstallString")}
        except FileNotFoundError:
            return None

    def start_app(self) -> "App":
        """Start it the way Windows does at sign-in, and wait until it can be reached."""
        os.startfile(self.login)
        end = self.clock() + APP_S
        while (pid := self._app()) is None:
            if self.clock() > end:
                raise Wrong(f"the app did not start within {APP_S} seconds")
            self.sleep(0.5)
        path, right = sysinfo.program_path(pid), self.shortcut_target(self.login)
        if path is None or Path(path) != right:
            raise Wrong(f"the app runs with {path}\n  should be: {right}")
        return App(pid)

    @staticmethod
    def _app() -> int | None:
        """The process that answers under the app's name."""
        import pywintypes
        import win32file
        import win32pipe
        try:
            pipe = win32file.CreateFile(
                installer.APP_PIPE, win32file.GENERIC_READ | win32file.GENERIC_WRITE, 0, None,
                win32file.OPEN_EXISTING, 0x00100000 | 0x00010000, None)      # identify only
        except pywintypes.error:
            return None
        try:
            return win32pipe.GetNamedPipeServerProcessId(pipe)
        finally:
            pipe.Close()


class App:  # pragma: no cover - needs Windows
    def __init__(self, pid: int):
        import win32api
        self._process = win32api.OpenProcess(0x00100000 | 0x1000, False, pid)    # wait, query

    def exit_code(self) -> int | None:
        """None if it still runs after a few seconds."""
        import win32event
        import win32process
        if win32event.WaitForSingleObject(self._process, 10_000) != win32event.WAIT_OBJECT_0:
            return None
        return win32process.GetExitCodeProcess(self._process)


# ---- command line ------------------------------------------------------------------------------

# Setup writes these for every single file
PER_FILE = ("-- File entry --", "Dest filename:", "Time stamp of our file:", "Installing the file.",
            "Successfully installed the file.", "Creating directory:")


def useful(log: str, lines: int = 150) -> str:
    """The end of a log, without the lines about single files."""
    return "\n".join([line for line in log.splitlines()
                      if not any(p in line for p in PER_FILE)][-lines:])


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig", errors="replace") if path.is_file() else ""


def show_logs(pc) -> None:
    app_log = pc.user_folders[1] / "tray.log"
    for path in (*getattr(pc, "logs", [])[-1:], pc.state / "service.log", app_log):
        text = useful(_read(path))
        if text:
            print(f"\n---- {path}\n{text}")


def main(argv=None, pc=None, env=os.environ) -> int:
    ap = argparse.ArgumentParser(description="Check an installed LOQsmith.")
    ap.add_argument("--trial", action="store_true",
                    help="install, update and remove it for real; only on GitHub's machines")
    ap.add_argument("--work", type=build_package.work_folder, default=build_package.WORK,
                    help=f"where build_installer.py worked (default: {build_package.WORK})")
    args = ap.parse_args(argv)
    pc = pc or RealPC()
    if not args.trial:
        return look_here(pc)
    why = why_not_here(pc, env)
    if why:
        print(f"Not here: {why}. Nothing was changed.")
        return 2
    setups = make_setups(args.work)
    try:
        trial(pc, *setups)
    except Exception as e:  # noqa: BLE001 - whatever it was, the logs help to understand it
        print(f"FAILED: {e}" if isinstance(e, Wrong) else traceback.format_exc())
        show_logs(pc)
        return 1
    print("Everything went as it should.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
