# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Installs, updates and removes a packaged LOQsmith. The setup program runs it as
administrator, with the new version's own Python:

    runtime\\python.exe -I -B run_setup.py install [--autostart]
    runtime\\python.exe -I -B run_setup.py uninstall [--delete-data]

The setup program (installer\\loqsmith.iss) unpacks and shows what happens. Every version gets
a folder of its own, C:\\Program Files\\LOQsmith\\versions\\<version>, so the one in use is
never written to.
`install` then works in three parts:

  1. Check: lock the new folder, compare every file with package.json, and see whether the
     new Python loads everything the service needs. The version in use has noticed nothing yet.
  2. Switch: close the app, stop the service, point the shortcuts and the scheduled task to
     the new folder, start the service and wait until it answers from there.
  3. Tidy up: delete the older versions.

If anything in part 2 fails, the old task and shortcuts are put back and the old service is
started again; its files were never touched. A power cut is harmless too: the task always
names a complete version, the old one or the checked new one.

Its output is for the setup program: "* " starts a step to show, "! " starts something the
user should read, "= " comes just before part 2, and the rest only goes into the log. Exit
codes: 0 done, 20 done with something to read, 21 failed and undone. Anything else means that
it was cut short (Python itself ends with 1, 2 or 3 when it cannot go on). After a "= " the
switch may then be half done.
"""
import argparse
import contextlib
import ctypes
import importlib
import os
import subprocess
import sys
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

from . import __version__, integrity, package, sysinfo

OK, WARNING, FAILED = 0, 20, 21

TASK = "LOQsmith Service"
DESCRIPTION = "LOQsmith hardware service (the only part of LOQsmith with admin rights)"
APP_PIPE = r"\\.\pipe\LOQsmith-tray"            # the running app answers here (gui/app.py)
VERSIONS = "versions"
COMMAND = "loqsmith.cmd"
# what scripts/install_service.ps1 puts straight into C:\Program Files\LOQsmith
SCRIPT_LAYOUT = ("loqsmith", "tools", "runtime", "run_service.py")
SCRIPT_APP = "loqsmith-tray.cmd"                # what its login shortcut starts

# Every file LOQsmith keeps, so that "delete my data" can delete these and nothing else
STATE_FILES = ("journal.jsonl", "snapshot.json", "snapshot.json.damaged", "fan_format.json",
               "service.log")
VANTAGE_RECORD = "vantage_paused.json"          # stays if Vantage could not be resumed
USER_FILES = ("rules.json", "automation_state.json", "library.json", "tray.log",
              "journal.jsonl", "snapshot.json", "snapshot.json.damaged", "fan_format.json",
              VANTAGE_RECORD)

ANSWER_S = 60             # the new service must answer within this time ...
FIRMWARE_S = 10           # ... and read the firmware this long after that

# Everything the service loads. The new version is used only if all of it does load.
SERVICE_PARTS = (
    "pythoncom", "pywintypes", "win32api", "win32com.client", "win32con", "win32event",
    "win32file", "win32pipe", "win32security", "win32service",
    "loqsmith.devices", "loqsmith.display", "loqsmith.energy", "loqsmith.framerate",
    "loqsmith.integrity", "loqsmith.machine", "loqsmith.ops", "loqsmith.vantage",
    "loqsmith.service.__main__", "loqsmith.service.check", "loqsmith.service.pipe",
    "loqsmith.service.protocol")


class Failed(RuntimeError):
    """A step did not work. The text is for the user."""


def explain(e: BaseException) -> str:
    """What went wrong, in words. pywin32's errors print as tuples of numbers."""
    details = getattr(e, "excepinfo", None)
    code = (details and details[5]) or getattr(e, "hresult", None)
    if code is not None:                                     # a COM error
        text = (details and details[2]) or _windows_text(code)
        return f"{text.strip()} (0x{code & 0xFFFFFFFF:08X})"
    if getattr(e, "funcname", None):                         # pywintypes.error
        return f"{e.strerror} ({e.funcname}, error {e.winerror})"
    return str(e) or type(e).__name__


def _windows_text(code: int) -> str:
    describe = getattr(ctypes, "FormatError", None)          # Windows only
    return describe(code) if describe else "error"


def reason(e: Exception) -> str:
    return str(e) if isinstance(e, Failed) else f"Unexpected problem: {explain(e)}"


@contextlib.contextmanager
def doing(what: str):
    """Name the step in the error if it fails: "Could not <what>: <why>"."""
    try:
        yield
    except Failed:
        raise
    except Exception as e:  # noqa: BLE001 - whatever it was, the user reads which step failed
        raise Failed(f"Could not {what}: {explain(e)}") from e


class Attempts:
    """Do each step whatever happened to the ones before, and keep what went wrong."""

    def __init__(self):
        self.problems: list[str] = []

    def __call__(self, what: str, action, *args):
        try:
            with doing(what):
                return action(*args)
        except Failed as e:
            self.problems.append(str(e))
            return None


def _voice(say):
    """(say, step, tell) for the three kinds of output. None of them can fail: if the setup
    program is gone, whatever was begun must still be finished or undone."""
    def careful(text: str) -> None:
        with contextlib.suppress(Exception):
            say(text)

    def step(text: str) -> None:
        careful(f"* {text}")

    def tell(text: str) -> None:
        for line in text.splitlines():
            careful(f"! {line}")
    return careful, step, tell


# ---- what is installed ---------------------------------------------------------------------

def task_xml(folder: Path) -> str:
    """The scheduled task: the service as SYSTEM, at every start of Windows, on battery too,
    without a time limit, and started again if it ends. Same as install_service.ps1's.

    Priority 4 is normal. Unless told, Windows gives a task 7, below normal: whenever other
    programs keep every processor busy, the service would hardly run, nor would its watchdog."""
    def text(value) -> str:
        return escape(str(value), {'"': "&quot;"})
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>{DESCRIPTION}</Description>
  </RegistrationInfo>
  <Triggers><BootTrigger><Enabled>true</Enabled></BootTrigger></Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>S-1-5-18</UserId>
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>4</Priority>
    <RestartOnFailure><Interval>PT1M</Interval><Count>999</Count></RestartOnFailure>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{text(folder / "runtime" / "pythonw.exe")}</Command>
      <Arguments>-I {text(f'"{folder / "run_service.py"}"')}</Arguments>
      <WorkingDirectory>{text(folder)}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


@dataclass(frozen=True)
class Shortcut:
    target: Path
    arguments: str
    start_in: Path
    icon: Path


def app_shortcut(folder: Path) -> Shortcut:
    # It starts in LOQsmith's main folder, not the version's: games started from the app
    # inherit that, and one still running would keep the version from being deleted.
    return Shortcut(folder / "runtime" / "pythonw.exe", f'-I "{folder / "run_app.py"}"',
                    folder.parent.parent, folder / "loqsmith.ico")


def command_file(folder: Path) -> bytes:
    """C:\\Program Files\\LOQsmith\\loqsmith.cmd: one address for the command, whatever the
    version in use is called."""
    return ("@echo off\r\n"
            "rem Written by the LOQsmith installer: runs the version in use.\r\n"
            f'"%~dp0{VERSIONS}\\{folder.name}\\{COMMAND}" %*\r\n').encode("ascii")


def point_to(folder: Path, autostart: bool, system) -> None:
    """Shortcuts and the command: everything that names the version, except the task."""
    system.write_shortcut(system.start_menu, app_shortcut(folder))
    if autostart:
        system.write_shortcut(system.login, app_shortcut(folder))
    else:
        system.login.unlink(missing_ok=True)
    # The script installer's login shortcut starts the copy in the source folder. Left there,
    # it would start that one instead of this version, or both.
    if system.old_login.exists():
        target = system.shortcut_target(system.old_login)
        if target is not None and target.name.lower() == SCRIPT_APP:
            system.old_login.unlink()
    (system.app / COMMAND).write_bytes(command_file(folder))
    system.give_to_administrators(
        p for p in (system.start_menu, system.login, system.app / COMMAND) if p.exists())


# ---- install or update -----------------------------------------------------------------------

@dataclass
class Before:
    """What it takes to go back."""
    task: str | None                    # the scheduled task's definition; None: no service
    verdict: int | None                 # the installer's check of that service
    files: dict[Path, bytes | None]     # shortcuts and the command; None: did not exist


def remember(system) -> Before:
    files = (system.start_menu, system.login, system.old_login, system.app / COMMAND)
    task = system.task()
    return Before(task, None if task is None else system.check_service(None, lambda _: None),
                  {f: f.read_bytes() if f.is_file() else None for f in files})


def install(new: Path, autostart: bool, system, say=print) -> int:
    say, step, tell = _voice(say)
    made_state = False
    try:
        step("Checking the new files")
        if new.parent != system.app / VERSIONS:
            raise Failed(f"LOQsmith can only be installed in {system.app}.")
        with doing("protect the new folder"):           # first, so that a checked file stays so
            system.lock_down(new)
        with doing("check the new files"):
            damaged = package.differences(new)
        if damaged:
            raise Failed("Some of the new files are damaged or missing. Security software may "
                         "have removed them:\n" + "\n".join(f"  {d}" for d in damaged[:5]))
        with doing(f"prepare {system.state}"):
            made_state = system.prepare_state()
        step("Testing the new version")
        with doing("test the new version"):
            system.self_test(new)
        with doing("look at the installed version"):
            old = remember(system)
    except Exception as e:  # noqa: BLE001 - the version in use goes on as if nothing happened
        _drop_empty(system.state, made_state)
        tell(f"{reason(e)}\nNothing was changed.")
        return FAILED

    say("= from here on, this PC is changed")
    closed = False
    try:
        step("Closing LOQsmith")
        with doing("close the LOQsmith app"):
            closed = system.close_app()
        step("Stopping the old version" if old.task else "Preparing the service")
        with doing("stop the old version"):
            system.stop_service(system.app, but=new)
        step("Starting the new version")
        with doing("set up the shortcuts"):
            point_to(new, autostart, system)
        with doing("register the service"):
            system.register_task(task_xml(new))
        with doing("start the service"):
            system.start_task()
        with doing("check the new version"):
            notes = wait_for_service(new, old.verdict, system, say)
    except Exception as e:  # noqa: BLE001 - whatever it was, the old version must run again
        step("Going back")
        ending = go_back(old, new, system, say)
        _drop_empty(system.state, made_state)
        if closed:
            ending += "\nThe LOQsmith app was closed; start it again."
        tell(f"{reason(e)}\n{ending}")
        return FAILED

    step("Deleting the old version")
    try:
        for path in delete_old(system.app, new):
            say(f"still in use, left for the next update: {path}")
    except Exception as e:  # noqa: BLE001 - the new version runs: this is no failure any more
        say(f"could not delete the old version: {explain(e)}")
    say(f"LOQsmith {__version__} runs from {new}")
    if notes:
        tell("\n".join(notes))
    return WARNING if notes else OK


def wait_for_service(new: Path, before: int | None, system, say) -> list[str]:
    """Wait until the service that answers is the new one and passes the installer's check.
    Returns what the user should know, if anything. The new version must do at least as well
    as the old one; if that could not read the firmware either, it is not the new one's fault."""
    from .service import check
    good = (0, check.WARNING)
    start, reads_nothing_since = system.clock(), None
    while True:
        lines: list[str] = []
        verdict = system.check_service(new, lines.append)
        now = system.clock()
        if verdict in good or now - start >= ANSWER_S:
            break
        if verdict == check.FIRMWARE_FAILED:
            if reads_nothing_since is None:
                reads_nothing_since = now
            if now - reads_nothing_since >= FIRMWARE_S:
                break
        system.sleep(1)
    for line in lines:
        say(line)
    last = lines[-1] if lines else ""
    if verdict == check.FIRMWARE_FAILED:
        if before in good:
            raise Failed(f"The new version could not read this laptop's firmware, but the old "
                         f"one could.\n{last}")
        return ["LOQsmith is installed, but it cannot read this laptop's firmware. It needs a "
                "Lenovo LOQ with Lenovo's Energy Management and Gaming Feature drivers.", last]
    if verdict not in good:
        raise Failed(f"The new version's service did not answer within {ANSWER_S} seconds.\n"
                     f"{last}\nIts log: {system.state / 'service.log'}")
    # the check's warnings, and the indented details below them
    return [line for line in lines if line.startswith(("WARNING", "  "))]


def go_back(old: Before, new: Path, system, say) -> str:
    """Undo the switch. Every part is tried, whatever happens to the others."""
    from .service import check
    attempt = Attempts()
    attempt("stop the new version", system.stop_service, new)
    if old.task is None:
        attempt("remove the new service", system.delete_task)
    else:
        attempt("restore the old service", system.register_task, old.task)
    for path, data in old.files.items():
        attempt(f"restore {path}", _put_file, path, data)
    if old.task is not None:
        attempt("start the old version", system.start_task)
    for problem in attempt.problems:
        say(problem)
    if old.task is None:                                         # there was no old version
        return "LOQsmith was not installed." if not attempt.problems else (
            "LOQsmith was not installed, but some of it could not be removed. Run this "
            "installer again, or restart the PC first if that fails too.")
    if old.verdict == check.NO_ANSWER:
        return "The version you had is back. Its service was not answering before either."
    end = system.clock() + ANSWER_S
    while attempt("check the old version", system.check_service, None, say) \
            in (None, check.NO_ANSWER):
        if system.clock() >= end:
            return ("The version you had is back, but its service does not answer yet. Restart "
                    "the PC. If LOQsmith still does not work then, run its installer again.")
        system.sleep(1)
    return "The version you had is running again."


def _put_file(path: Path, data: bytes | None) -> None:
    if data is None:
        path.unlink(missing_ok=True)
    elif not path.is_file() or path.read_bytes() != data:
        path.write_bytes(data)


def _drop_empty(folder: Path, made: bool) -> None:
    if made:
        with contextlib.suppress(OSError):          # not empty: the service left its log
            folder.rmdir()


def delete_old(app: Path, keep: Path) -> list[Path]:
    """Delete every version but `keep`. Returns what is still there because it is in use."""
    old = [d for d in (app / VERSIONS).iterdir() if d != keep]
    old += [app / name for name in SCRIPT_LAYOUT] + [app.with_name(app.name + ".new")]
    return [p for p in old if not _delete(p)]


def _delete(path: Path) -> bool:
    import shutil
    if path.is_dir() and not is_link(path):
        # First the file the uninstaller looks for: a folder that is only partly deleted must
        # not be taken for a version that still works.
        with contextlib.suppress(OSError):
            (path / "run_setup.py").unlink(missing_ok=True)
        shutil.rmtree(path, ignore_errors=True)
    else:
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)
    return not os.path.lexists(path)


# ---- uninstall -------------------------------------------------------------------------------

def uninstall(delete_data: bool, system, say=print) -> int:
    """Everything that is more than deleting a file. The program files, the command and the
    shortcuts are deleted by the setup program afterwards. Firmware settings stay as they are."""
    say, step, tell = _voice(say)
    try:
        step("Closing LOQsmith")
        with doing("close the LOQsmith app"):
            system.close_app()
        step("Stopping the service")
        with doing("stop the service"):
            system.stop_service(system.app)
        with doing("remove the service"):
            system.delete_task()
    except Exception as e:  # noqa: BLE001 - still installed, so the service should still run
        with contextlib.suppress(Exception):
            if system.task() is not None:
                system.start_task()
        tell(f"{reason(e)}\nLOQsmith is still installed. Restart the PC and try again.")
        return FAILED

    attempt = Attempts()
    step("Giving Lenovo Vantage its settings back")
    vantage = attempt("resume Lenovo Vantage", system.resume_vantage)
    if vantage:
        attempt.problems.append("Lenovo Vantage's services could not be set back:\n"
                                + "\n".join(f"  {v}" for v in vantage))
    if delete_data:
        step("Deleting LOQsmith's data")
        # without this record nobody would know how Vantage's services were set
        keep = () if vantage == [] else (VANTAGE_RECORD,)
        attempt("delete LOQsmith's data", delete_files, system.state,
                [f for f in (*STATE_FILES, VANTAGE_RECORD) if f not in keep])
        for folder in system.user_folders:
            attempt("delete LOQsmith's data", delete_files, folder, USER_FILES)
    if attempt.problems:
        tell("\n".join(attempt.problems))
        return WARNING
    return OK


def delete_files(folder: Path, names) -> None:
    """Delete these files, then the folder if nothing else is in it."""
    if is_link(folder) or not folder.is_dir():
        return
    for name in names:
        (folder / name).unlink(missing_ok=True)
        (folder / f"{name}.tmp").unlink(missing_ok=True)      # a save that was cut short
    with contextlib.suppress(OSError):
        folder.rmdir()


# ---- Windows ---------------------------------------------------------------------------------

def is_link(path: Path) -> bool:
    """A symbolic link or junction: something that leads to another folder."""
    return path.is_symlink() or path.is_junction()


def within(path: str, folder: Path) -> bool:
    path, top = os.path.normcase(path), os.path.normcase(str(folder))
    return path.startswith(top.rstrip("\\/") + os.sep)


ADMINISTRATORS = "*S-1-5-32-544"
# SYSTEM and administrators: everything. Users: read. Nothing inherited from ProgramData.
STATE_SDDL = "O:BAG:BAD:PAI(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1200a9;;;BU)"
NOT_FOUND = 0x80070002


class Windows:  # pragma: no cover - needs Windows, and administrator rights for most of it
    """The Windows side. The folders come from Windows itself, not from environment
    variables, which any program can change for its user."""

    APP_QUIT_S = 5
    clock = staticmethod(time.monotonic)
    sleep = staticmethod(time.sleep)

    def __init__(self):
        from win32com.shell import shell

        def known(name: str) -> Path:
            # Not every folder has to exist: an administrator who never signs in, and only
            # allows the installation, may have no Startup folder.
            dont_verify = 0x4000
            return Path(shell.SHGetKnownFolderPath(getattr(shell, f"FOLDERID_{name}"),
                                                   dont_verify, 0))
        self.system32 = known("System")
        self.app = known("ProgramFilesX64") / "LOQsmith"
        self.state = known("ProgramData") / "LOQsmith"
        self.start_menu = known("CommonPrograms") / "LOQsmith.lnk"
        self.login = known("CommonStartup") / "LOQsmith.lnk"
        self.old_login = known("Startup") / "LOQsmith.lnk"
        self.user_folders = (known("RoamingAppData") / "LOQsmith",
                             known("LocalAppData") / "LOQsmith")

    @staticmethod
    def is_admin() -> bool:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())

    def _run(self, *command, timeout: float = 120) -> subprocess.CompletedProcess:
        return subprocess.run([str(c) for c in command], capture_output=True, text=True,
                              errors="replace", timeout=timeout, cwd=self.system32,
                              creationflags=subprocess.CREATE_NO_WINDOW)

    # ---- files and permissions -------------------------------------------------------------

    def _icacls(self, *arguments) -> None:
        done = self._run(self.system32 / "icacls.exe", *arguments, "/Q")
        if done.returncode:
            raise Failed(f"Windows could not set the permissions of {arguments[0]}:\n"
                         f"{(done.stderr or done.stdout).strip()[-300:]}")

    def lock_down(self, folder: Path) -> None:
        """Only administrators may change it: Program Files' own rules for every file, and
        Administrators as owner, because an owner can always give himself more rights. The
        owner comes first, or he could do so in between."""
        for path in (self.app, self.app / VERSIONS):
            self._icacls(path, "/setowner", ADMINISTRATORS)
            self._icacls(path, "/reset")
        self._icacls(folder, "/setowner", ADMINISTRATORS, "/T")
        self._icacls(folder, "/reset", "/T")

    def give_to_administrators(self, paths) -> None:
        for path in paths:
            self._icacls(path, "/setowner", ADMINISTRATORS)

    def prepare_state(self) -> bool:
        """C:\\ProgramData\\LOQsmith: administrators write, users read. True if it is new.

        Any program may create folders in ProgramData. The service writes there as SYSTEM and
        trusts what it finds, so a folder it did not get from an administrator, or a link that
        leads somewhere else, is refused rather than repaired."""
        import pywintypes
        import win32file
        import win32security
        sa = win32security.SECURITY_ATTRIBUTES()
        sa.SECURITY_DESCRIPTOR = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
            STATE_SDDL, win32security.SDDL_REVISION_1)
        try:
            win32file.CreateDirectory(str(self.state), sa)       # protected from the first moment
            return True
        except pywintypes.error as e:
            if e.winerror != 183:                                # ERROR_ALREADY_EXISTS
                raise
        why = "it is a link to another folder" if is_link(self.state) else None
        if why is None:
            found = integrity.audit([self.state])
            if not found["protected"]:
                who = ", ".join(integrity.account_name(s) for sids in found["weak"].values()
                                for s in sids)
                why = found["error"] or f"it can be changed by {who}"
        if why:
            raise Failed(f"{self.state} cannot be trusted: {why}. LOQsmith never leaves it like "
                         "that. Rename or delete that folder, then run this installer again.")
        self._icacls(self.state, "/setowner", ADMINISTRATORS, "/T")
        if any(self.state.iterdir()):                            # files take the folder's rules
            self._icacls(self.state / "*", "/reset")
        return False

    # ---- shortcuts ---------------------------------------------------------------------------

    @staticmethod
    def _link():
        import pythoncom
        from win32com.shell import shell
        return pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None,
                                          pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)

    def write_shortcut(self, path: Path, what: Shortcut) -> None:
        import pythoncom
        from win32com.propsys import propsys, pscon
        link = self._link()
        link.SetPath(str(what.target))
        link.SetArguments(what.arguments)
        link.SetWorkingDirectory(str(what.start_in))
        link.SetIconLocation(str(what.icon), 0)
        link.SetDescription("Hardware control for Lenovo LOQ laptops")
        store = link.QueryInterface(propsys.IID_IPropertyStore)
        store.SetValue(pscon.PKEY_AppUserModel_ID, propsys.PROPVARIANTType(package.APP_ID))
        store.Commit()
        link.QueryInterface(pythoncom.IID_IPersistFile).Save(str(path), True)

    def shortcut_target(self, path: Path) -> Path | None:
        import pythoncom
        from win32com.shell import shell
        link = self._link()
        try:
            link.QueryInterface(pythoncom.IID_IPersistFile).Load(str(path), 0)
            return Path(link.GetPath(shell.SLGP_RAWPATH)[0])
        except pythoncom.com_error:
            return None                                          # not a shortcut at all

    # ---- the scheduled task --------------------------------------------------------------------

    @staticmethod
    def _tasks():
        import win32com.client
        scheduler = win32com.client.Dispatch("Schedule.Service")
        scheduler.Connect()
        return scheduler.GetFolder("\\")

    def _task(self):
        import pythoncom
        try:
            return self._tasks().GetTask(TASK)
        except pythoncom.com_error as e:
            code = (e.excepinfo and e.excepinfo[5]) or e.hresult
            if code & 0xFFFFFFFF == NOT_FOUND:
                return None
            raise

    def task(self) -> str | None:
        found = self._task()
        return None if found is None else found.Xml

    def register_task(self, xml: str) -> None:
        # 6: create or replace. 5: a service account (SYSTEM, as the definition says)
        self._tasks().RegisterTask(TASK, xml, 6, None, None, 5)

    def start_task(self) -> None:
        self._task().Run("")

    def delete_task(self) -> None:
        if self._task() is not None:
            self._tasks().DeleteTask(TASK, 0)

    # ---- running programs ------------------------------------------------------------------------

    def _programs(self, inside: Path, but: Path | None) -> list[tuple[int, str]]:
        """Programs started from a folder, except from `but`, except this one, and except the
        uninstaller, which waits in LOQsmith's main folder until everything is done."""
        found = []
        for pid, _ in sysinfo.processes():
            path = None if pid == os.getpid() else sysinfo.program_path(pid)
            if (path and within(path, inside) and Path(path).parent != self.app
                    and not (but and within(path, but))):
                found.append((pid, path))
        return found

    @staticmethod
    def _may_end_services() -> None:
        """Administrators have this right, but every program must switch it on for itself."""
        import win32api
        import win32security
        token = win32security.OpenProcessToken(
            win32api.GetCurrentProcess(),
            win32security.TOKEN_ADJUST_PRIVILEGES | win32security.TOKEN_QUERY)
        right = win32security.LookupPrivilegeValue(None, "SeDebugPrivilege")
        win32security.AdjustTokenPrivileges(
            token, False, [(right, win32security.SE_PRIVILEGE_ENABLED)])

    @staticmethod
    def _end(pid: int, path: str) -> None:
        """End one program, unless its number belongs to another program by now. Then wait for
        it: Windows forgets its path a moment before it has ended and let go of its files."""
        import pywintypes
        import win32api
        import win32event
        import win32process
        try:
            # terminate, query, wait for it
            process = win32api.OpenProcess(0x1 | 0x1000 | 0x00100000, False, pid)
            if sysinfo.program_path(pid) == path:
                win32process.TerminateProcess(process, 1)
                win32event.WaitForSingleObject(process, 5000)
        except pywintypes.error:
            pass                                                 # ended by itself, or see below

    def _wait_until_gone(self, inside: Path, but: Path | None, seconds: float) -> list:
        end = self.clock() + seconds
        while (left := self._programs(inside, but)) and self.clock() < end:
            self.sleep(0.2)
        return left

    def stop_service(self, inside: Path, but: Path | None = None) -> None:
        """Stop the service, and every LOQsmith program that runs from the folder `inside`
        (the app, the command, PresentMon), except from `but`."""
        from . import framerate
        self._may_end_services()        # first: it also lets us see where the service runs from
        task = self._task()
        if task is not None:
            task.Stop(0)
        left = self._wait_until_gone(inside, but, 5)
        if left:
            for pid, path in left:
                self._end(pid, path)
            left = self._wait_until_gone(inside, but, 5)
        if left:
            raise Failed("These programs could not be ended:\n"
                         + "\n".join(f"  {path} (process {pid})" for pid, path in left))
        # A PresentMon that was ended leaves its event-tracing session running. If Windows can't
        # end that now, it is no reason to go back: the next PresentMon replaces it.
        with contextlib.suppress(OSError):
            framerate.stop_session()

    def close_app(self, pipe: str = APP_PIPE) -> bool:
        """Ask the app to quit (0.11 and later do), and end it if it has not after a few
        seconds. It is found through the pipe it answers on, so it does not matter which
        Python or folder it runs from. True if it was running."""
        import pywintypes
        import win32api
        import win32event
        import win32file
        import win32pipe
        import win32process
        try:
            handle = win32file.CreateFile(
                pipe, win32file.GENERIC_READ | win32file.GENERIC_WRITE, 0, None,
                win32file.OPEN_EXISTING,
                # identification only: whoever answers must not act with our rights
                win32file.FILE_FLAG_OVERLAPPED | 0x00100000 | 0x00010000, None)
        except pywintypes.error as e:
            # 2, not found: it is not running. 5, access denied: another user's, which is
            # ended with this version's other programs if it is one of them.
            if e.winerror in (2, 5):
                return False
            raise
        pid = win32pipe.GetNamedPipeServerProcessId(handle)
        name = os.path.basename(sysinfo.program_path(pid) or "").lower()
        if name not in ("pythonw.exe", "python.exe"):            # not ours: leave it alone
            return False
        process = win32api.OpenProcess(0x00100000 | 0x1, False, pid)  # wait for it, terminate
        written = pywintypes.OVERLAPPED()
        written.hEvent = win32event.CreateEvent(None, True, False, None)
        with contextlib.suppress(pywintypes.error):              # it may be quitting already
            win32file.WriteFile(handle, b"quit", written)
        # waits for the app, not for the write: a frozen app never reads it
        if win32event.WaitForSingleObject(process, self.APP_QUIT_S * 1000) \
                != win32event.WAIT_OBJECT_0:
            win32process.TerminateProcess(process, 1)
            win32event.WaitForSingleObject(process, 5000)
        with contextlib.suppress(pywintypes.error):
            win32file.CancelIo(handle)
        return True

    # ---- LOQsmith itself ---------------------------------------------------------------------

    def self_test(self, new: Path) -> None:
        """Load everything the service needs, in a process of its own: a library that crashes
        must not take the installer with it."""
        done = self._run(new / "runtime" / "python.exe", "-I", "-B", new / "run_setup.py",
                         "selftest", timeout=60)
        if done.returncode:
            text = (done.stdout + done.stderr).strip()[-600:]
            raise Failed(f"The new version does not work on this PC (code {done.returncode}).\n"
                         f"{text}")

    @staticmethod
    def check_service(folder: Path | None, out) -> int:
        from .service import check, pipe
        return check.run_check(pipe.PipeClient(), out, folder and folder / "runtime")

    @staticmethod
    def resume_vantage() -> list[str]:
        """Services that did not get their settings back; empty if all did, or none had to."""
        from . import journal, vantage
        with journal.attributed("LOQsmith uninstaller"):
            entries = vantage.resume(vantage.WindowsServices())
        return [f"{e['target']}: should be {e['requested']}"
                + (f" ({e['error']})" if e["error"] else "") for e in entries if not e["ok"]]


# ---- command line ------------------------------------------------------------------------------

def self_test() -> int:
    import win32com
    # the cache it loads next can run code: see empty_com_cache in scripts/build_runtime.py
    for what, path in (("Python", sys.executable), ("cache", win32com.__gen_path__)):
        if not within(path, package.ROOT):
            raise Failed(f"The {what} in use is not part of this version: {path}")
    for name in SERVICE_PARTS:
        importlib.import_module(name)
    print(f"everything the service needs loads in {package.ROOT}")
    return OK


def main(argv=None, system=None) -> int:
    parser = argparse.ArgumentParser(description="Used by the LOQsmith installer.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("install").add_argument("--autostart", action="store_true")
    commands.add_parser("uninstall").add_argument("--delete-data", action="store_true")
    commands.add_parser("selftest")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):                 # the setup program expects UTF-8
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    try:
        if args.command == "selftest":
            # Only so that nothing imported now looks for older data in the user's folder
            os.environ.setdefault("LOQSMITH_STATE_DIR", str(package.ROOT))
            return self_test()
        system = system or Windows()
        if not system.is_admin():
            raise Failed("This needs administrator rights. Use the LOQsmith installer.")
        # before anything imports journal.py, which reads it once
        os.environ["LOQSMITH_STATE_DIR"] = str(system.state)
        if args.command == "install":
            return install(package.ROOT, args.autostart, system)
        return uninstall(args.delete_data, system)
    except Exception as e:  # noqa: BLE001 - the setup program must always get an answer
        say, _, tell = _voice(print)
        if not isinstance(e, Failed):
            say(traceback.format_exc())
        tell(reason(e))
    return FAILED


if __name__ == "__main__":
    sys.exit(main())
