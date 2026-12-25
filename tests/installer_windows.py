# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Try the Windows side of loqsmith/installer.py on the real Windows. Run by
tests/test_installer.py, each check in a process of its own:

    python tests\\installer_windows.py folders|missing_folders|shortcuts|task|close_app|programs|state

Only temp folders and throwaway names are used: the real LOQsmith, its scheduled task, its
app and its data are never touched. Needs no administrator rights. Exit code 77: this PC
cannot run the check.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    import pythoncom
    import win32com.client  # noqa: F401
except ImportError:
    print("pywin32 is not installed")
    sys.exit(77)

from loqsmith import framerate, installer, integrity, package  # noqa: E402

NEW = Path(r"C:\Program Files\LOQsmith & friends\versions\0.11.0")


def refused(words: str, action, *args) -> None:
    try:
        action(*args)
    except installer.Failed as e:
        assert words in str(e), str(e)
    else:
        raise AssertionError(f"should have been refused: {words}")


def folders(pc, tmp) -> None:
    assert pc.app == Path(os.environ["ProgramW6432"]) / "LOQsmith", pc.app
    assert pc.state == Path(os.environ["ProgramData"]) / "LOQsmith", pc.state
    assert pc.user_folders == (Path(os.environ["APPDATA"]) / "LOQsmith",
                               Path(os.environ["LOCALAPPDATA"]) / "LOQsmith"), pc.user_folders
    links = (pc.start_menu, pc.login, pc.old_login)
    assert len({p.parent for p in links}) == 3, links
    assert pc.start_menu.parent.is_dir() and pc.login.parent.is_dir(), links
    assert (pc.system32 / "icacls.exe").is_file()


def missing_folders(pc, tmp) -> None:
    """Whoever allows the installation may be an administrator who never signs in, and has no
    Startup folder. A folder that is missing on this PC takes its place."""
    from win32com.shell import shell

    def path(name, flags):
        try:
            return shell.SHGetKnownFolderPath(getattr(shell, name), flags, 0)
        except pythoncom.com_error:
            return None
    dont_verify = 0x4000
    missing = [n for n in dir(shell) if n.startswith("FOLDERID_")
               and path(n, dont_verify) and not path(n, 0)]
    if not missing:
        print("every folder Windows knows is there")
        sys.exit(77)
    shell.FOLDERID_Startup = getattr(shell, missing[0])
    pc = installer.Windows()
    assert pc.old_login.parent == Path(path(missing[0], dont_verify)), pc.old_login
    installer._put_file(pc.old_login, None)                      # going back deletes it


def shortcuts(pc, tmp) -> None:
    from win32com.propsys import propsys, pscon
    path, what = tmp / "LOQsmith.lnk", installer.app_shortcut(NEW)
    pc.write_shortcut(path, what)
    pc.write_shortcut(path, what)                                # an update writes it again
    assert pc.shortcut_target(path) == what.target
    link = pc._link()
    link.QueryInterface(pythoncom.IID_IPersistFile).Load(str(path), 0)
    assert link.GetArguments() == what.arguments, link.GetArguments()
    assert link.GetWorkingDirectory() == str(what.start_in)
    assert link.GetIconLocation() == (str(what.icon), 0), link.GetIconLocation()
    name = link.QueryInterface(propsys.IID_IPropertyStore).GetValue(pscon.PKEY_AppUserModel_ID)
    assert name.GetValue() == package.APP_ID
    (tmp / "broken.lnk").write_text("not a shortcut")
    assert pc.shortcut_target(tmp / "broken.lnk") is None


def task(pc, tmp) -> None:
    installer.TASK = f"LOQsmith test {uuid.uuid4().hex}"
    validate_only, xml = 1, installer.task_xml(NEW)              # registers nothing
    pc._tasks().RegisterTask(installer.TASK, xml, validate_only, None, None, 5)
    try:
        pc._tasks().RegisterTask(installer.TASK, xml.replace(">999<", ">lots<"), validate_only,
                                 None, None, 5)
    except pythoncom.com_error as e:
        assert "Count" in installer.explain(e), installer.explain(e)
    else:
        raise AssertionError("Windows did not look at the definition")
    assert pc.task() is None
    pc.delete_task()                                             # nothing there: no error
    scheduler = win32com.client.Dispatch("Schedule.Service")
    scheduler.Connect()
    definition = scheduler.NewTask(0)
    assert definition.Settings.Priority == 7                     # below normal
    definition.XmlText = xml
    assert definition.Settings.Priority == 4, definition.Settings.Priority


APP = """
import sys, time, win32file, win32pipe
pipe = win32pipe.CreateNamedPipe(sys.argv[1], win32pipe.PIPE_ACCESS_DUPLEX, 0, 1, 512, 512, 0, None)
print("ready", flush=True)
win32pipe.ConnectNamedPipe(pipe, None)
if sys.argv[2] == "frozen":
    time.sleep(60)
sys.exit(7 if win32file.ReadFile(pipe, 64)[1] == b"quit" else 9)
"""


def close_app(pc, tmp) -> None:
    name = rf"\\.\pipe\LOQsmith-test-{uuid.uuid4().hex}"
    assert pc.close_app(name) is False                           # not running
    pc.APP_QUIT_S = 2
    # 7: it quit when asked. 1: it did not react and was ended.
    for mood, code in (("polite", 7), ("frozen", 1)):
        app = subprocess.Popen([sys.executable, "-c", APP, name, mood], stdout=subprocess.PIPE)
        app.stdout.readline()
        assert pc.close_app(name) is True
        assert app.wait(5) == code, (mood, app.returncode)
        app.stdout.close()
    # something else answers under the app's name: leave it alone
    app = subprocess.Popen([sys.executable, "-c", APP, name, "frozen"], stdout=subprocess.PIPE)
    app.stdout.readline()
    real, installer.sysinfo.program_path = installer.sysinfo.program_path, lambda pid: r"C:\x\other.exe"
    try:
        assert pc.close_app(name) is False
        assert app.poll() is None
    finally:
        installer.sysinfo.program_path = real
        app.kill()
        app.wait(5)
        app.stdout.close()


def programs(pc, tmp) -> None:
    """End programs that run from a version's folder; not the uninstaller, not the new version."""
    base = Path(sys.base_prefix)
    parts = [base / "python.exe", *base.glob("python*.dll"), *base.glob("vcruntime*.dll")]
    if not parts[0].is_file() or len(parts) < 3:
        print("this Python cannot be copied")
        sys.exit(77)
    pc.app = tmp / "LOQsmith"
    old, new = pc.app / "versions" / "1", pc.app / "versions" / "2"
    running = {}
    for name, folder in (("uninstaller", pc.app), ("old", old / "runtime"), ("new", new / "runtime")):
        folder.mkdir(parents=True, exist_ok=True)
        for part in parts:
            shutil.copy(part, folder)
        running[name] = subprocess.Popen(
            [str(folder / "python.exe"), "-c", "import time; print('up', flush=True); time.sleep(60)"],
            env={**os.environ, "PYTHONHOME": str(base)}, stdout=subprocess.PIPE)
    try:
        for p in running.values():
            assert p.stdout.readline().strip() == b"up"
        assert {p for p, _ in pc._programs(pc.app, None)} == {running["old"].pid, running["new"].pid}
        sessions = []

        def stop_session():                                      # not the real one either
            sessions.append([n for n, p in running.items() if p.poll() is None])
            raise PermissionError("no reason to go back to the old version")
        framerate.stop_session = stop_session
        pc._task = lambda: None                                  # not the real scheduled task
        pc._wait_until_gone, wait = lambda *a: wait(*a[:2], 1), pc._wait_until_gone
        order = []
        for step in ("_may_end_services", "_programs"):
            def noted(*a, step=step, real=getattr(pc, step)):
                order.append(step)
                return real(*a)
            setattr(pc, step, noted)
        ended = []

        def end(pid, path, real=pc._end):
            real(pid, path)
            ended.extend(p.poll() is not None for p in running.values() if p.pid == pid)
        pc._end = end
        pc.stop_service(pc.app, but=new)
        # without that right, Windows may not even tell where the service's program is
        assert order[:2] == ["_may_end_services", "_programs"], order
        # Windows forgets a program's path a moment before it has ended and let go of its files
        assert ended == [True], "still there"
        assert [n for n, p in running.items() if p.poll() is None] == ["uninstaller", "new"]
        # an ended PresentMon leaves its session running, so that comes last
        assert sessions == [["uninstaller", "new"]], sessions
        pc.stop_service(new)
        assert ended == [True, True], "still there"
        assert [n for n, p in running.items() if p.poll() is None] == ["uninstaller"]
    finally:
        for p in running.values():
            p.kill()
            p.wait(5)
            p.stdout.close()


def state(pc, tmp) -> None:
    import _winapi
    admin = pc.is_admin()
    if not admin:                                                # only they can give it away
        installer.STATE_SDDL = installer.STATE_SDDL.removeprefix("O:BAG:BA")
    pc.state = tmp / "LOQsmith"
    assert pc.prepare_state() is True
    owner, aces = integrity.read_acl(pc.state)
    assert {a[-1] for a in aces} == {"S-1-5-18", "S-1-5-32-544", "S-1-5-32-545"}, aces
    assert integrity.weak_principals(aces, owner if admin else None) == []
    if admin:
        (pc.state / "journal.jsonl").write_text("history")
        assert pc.prepare_state() is False
        assert integrity.audit([pc.state, pc.state / "journal.jsonl"])["protected"]
    else:
        refused("it can be changed by", pc.prepare_state)        # it belongs to this user
    (tmp / "elsewhere").mkdir()
    pc.state = tmp / "link"
    _winapi.CreateJunction(str(tmp / "elsewhere"), str(pc.state))
    refused("it is a link to another folder", pc.prepare_state)


if __name__ == "__main__":
    check = {f.__name__: f for f in (folders, missing_folders, shortcuts, task, close_app,
                                   programs, state)}[sys.argv[1]]
    with tempfile.TemporaryDirectory(prefix="loqsmith-test-") as folder:
        check(installer.Windows(), Path(folder))
    print("OK")
