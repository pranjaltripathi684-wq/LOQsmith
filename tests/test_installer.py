# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Installing, updating and removing a packaged LOQsmith (loqsmith/installer.py).

A simulated PC stands in for Windows: its files are real ones in a temp folder, its scheduled
task, programs and permissions are not. Every call the installer makes can be told to fail, or
to cut the power. At the end, the Windows side itself is tried where that needs no admin
rights and touches nothing of the real LOQsmith (tests/installer_windows.py).
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import test_fans  # noqa: E402,F401 - stubs the Windows-only modules
from loqsmith import installer, package  # noqa: E402
from loqsmith.service import check  # noqa: E402

# few, because the tests create thousands of them
FILES = ("run_service.py", "run_setup.py", "runtime/pythonw.exe", "loqsmith/ops.py",
         "tools/PresentMon.exe")
NS = "{http://schemas.microsoft.com/windows/2004/02/mit/task}"


class PowerCut(BaseException):
    """Nothing after this runs: no clean-up, no going back."""


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def make_version(folder: Path) -> Path:
    for name in FILES:
        write(folder / name, f"{folder.name}: {name}")
    write(folder / package.MANIFEST, json.dumps({"what": package.MARK,
                                                 "files": package.file_list(folder)}))
    return folder


def files_in(folder: Path) -> dict:
    return {f.relative_to(folder).as_posix(): f.read_bytes()
            for f in folder.rglob("*") if f.is_file()}


class PC:
    """What installer.Windows does, simulated."""

    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.app, self.state = tmp / "Program Files" / "LOQsmith", tmp / "ProgramData" / "LOQsmith"
        self.start_menu = tmp / "Start menu" / "LOQsmith.lnk"
        self.login = tmp / "Startup for all" / "LOQsmith.lnk"
        self.old_login = tmp / "Startup for me" / "LOQsmith.lnk"
        self.user_folders = (tmp / "Roaming" / "LOQsmith", tmp / "Local" / "LOQsmith")
        for folder in (self.app, self.state.parent, *self.user_folders,
                       *(p.parent for p in (self.start_menu, self.login, self.old_login))):
            folder.mkdir(parents=True)
        self.now = 0.0
        self.registered = None              # the scheduled task's definition
        self.runs = None                    # the folder the running service was started from
        self.answers_at = 0.0
        self.needs_s = 2                    # from starting a service to its first answer
        self.app_open = False
        self.silent, self.blind = set(), set()   # services that do not answer / read no firmware
        self.fps_ready = True
        self.vantage: list[str] = []        # what cannot be resumed
        self.calls: list[str] = []
        self.trouble = None                 # called before each call; may raise
        self.watched = []                   # (who saw it, was the old service still running?)

    # what the PC looks like before an install
    def with_script_install(self):
        for name in ("loqsmith/ops.py", "runtime/pythonw.exe", "tools/PresentMon.exe",
                     "run_service.py"):
            write(self.app / name, f"script: {name}")
        self.old_login.write_text(r"C:\Users\me\LOQsmith\loqsmith-tray.cmd|||")
        return self._running(self.app)

    def with_version(self, name="0.10.9"):
        folder = make_version(self.app / "versions" / name)
        write(self.app / "unins000.exe", "uninstaller")
        installer.point_to(folder, True, self)
        self.calls.clear()
        return self._running(folder)

    def _running(self, folder: Path):
        self.registered, self.runs, self.app_open = installer.task_xml(folder), folder, True
        self.state.mkdir(exist_ok=True)
        write(self.state / "journal.jsonl", "history\n")
        return self

    @property
    def task_folder(self) -> Path | None:
        """The folder the scheduled task names: what runs after the next start of Windows."""
        if self.registered is None:
            return None
        root = ET.fromstring(self.registered.split("?>", 1)[1])
        return Path(root.find(f".//{NS}WorkingDirectory").text)

    # the service's side of the pipe, for the real post-install check
    def call(self, op):
        if self.runs is None or self.runs in self.silent or self.now < self.answers_at:
            raise RuntimeError("the LOQsmith service is not running")
        if op == "ping":
            return {"version": self.runs.name, "fps": {"ready": self.fps_ready, "detail": "PresentMon"},
                    "runtime": {"python": "3.14", "path": str(self.runs / "runtime"),
                                "protected": True}}
        if self.runs in self.blind:
            raise RuntimeError("Lenovo's interface is missing")
        return {"mode_name": "balanced", "sensors": {"cpu_temp_c": 45}}

    # ---- the calls installer.py makes
    def _called(self, name):
        self.calls.append(name)
        if self.trouble:
            self.trouble(name)

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def lock_down(self, folder):
        self._called("lock_down")

    def give_to_administrators(self, paths):
        self._called("give_to_administrators")
        for path in paths:
            assert path.exists(), path

    def prepare_state(self):
        self._called("prepare_state")
        new = not self.state.exists()
        self.state.mkdir(exist_ok=True)
        return new

    def self_test(self, new):
        self._called("self_test")

    def task(self):
        self._called("task")
        return self.registered

    def register_task(self, xml):
        self._called("register_task")
        self.registered = xml

    def start_task(self):
        self._called("start_task")
        if self.runs is None:               # Windows ignores a second start
            self.runs, self.answers_at = self.task_folder, self.now + self.needs_s

    def delete_task(self):
        self._called("delete_task")
        self.registered = None

    def close_app(self):
        self._called("close_app")
        was, self.app_open = self.app_open, False
        return was

    def stop_service(self, inside, but=None):
        self._called("stop_service")
        self.runs = None

    def check_service(self, folder, out):
        self._called("check_service")
        return check.run_check(self, out, folder and folder / "runtime")

    def write_shortcut(self, path, what):
        self._called("write_shortcut")
        path.write_text(f"{what.target}|{what.arguments}|{what.start_in}|{what.icon}")

    def shortcut_target(self, path):
        self._called("shortcut_target")
        return Path(path.read_text().split("|")[0])

    def resume_vantage(self):
        self._called("resume_vantage")
        return self.vantage


class Base(unittest.TestCase):
    def pc(self, kind="nothing") -> PC:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        pc = PC(Path(tmp.name))
        self.said = []
        return {"nothing": lambda: pc, "script": pc.with_script_install,
                "package": pc.with_version}[kind]()

    def install(self, pc, name="0.11.0", autostart=True):
        """What the setup program does: unpack into a new folder, then run the installer."""
        self.new = make_version(pc.app / "versions" / name)
        return installer.install(self.new, autostart, pc, self.said.append)

    @property
    def told(self) -> str:
        return "\n".join(s[2:] for s in self.said if s.startswith("! "))

    @property
    def steps(self) -> list[str]:
        return [s[2:] for s in self.said if s.startswith("* ")]


class TestInstall(Base):
    def test_first_install(self):
        pc = self.pc()
        self.assertEqual(self.install(pc), installer.OK)
        self.assertEqual((pc.task_folder, pc.runs), (self.new, self.new))
        self.assertEqual(pc.shortcut_target(pc.start_menu), self.new / "runtime" / "pythonw.exe")
        self.assertEqual(pc.start_menu.read_bytes(), pc.login.read_bytes())
        self.assertTrue(pc.state.is_dir())
        self.assertEqual(self.told, "")
        self.assertEqual(self.steps[0], "Checking the new files")

    def test_the_command_runs_the_version_in_use(self):
        pc = self.pc()
        self.install(pc)
        text = (pc.app / "loqsmith.cmd").read_text(encoding="ascii")
        self.assertIn('"%~dp0versions\\0.11.0\\loqsmith.cmd" %*', text)

    def test_the_new_version_is_checked_before_the_old_one_is_touched(self):
        pc = self.pc("package")
        self.install(pc)
        # permissions first: a file that passed the check can then no longer be changed
        self.assertEqual(pc.calls[:5], ["lock_down", "prepare_state", "self_test", "task",
                                        "check_service"])
        self.assertLess(pc.calls.index("self_test"), pc.calls.index("close_app"))
        self.assertLess(pc.calls.index("close_app"), pc.calls.index("stop_service"))
        self.assertLess(pc.calls.index("stop_service"), pc.calls.index("register_task"))

    def test_says_when_the_first_change_comes(self):
        # the setup program relies on it if this program is cut short
        pc = self.pc("package")
        heard = []
        pc.trouble = lambda name: heard.append((name, any(s.startswith("= ") for s in self.said)))
        self.install(pc)
        first = [name for name, _ in heard].index("close_app")
        self.assertFalse(any(marked for _, marked in heard[:first]))
        self.assertTrue(all(marked for _, marked in heard[first:]))

    def test_takes_over_from_the_script_installer(self):
        pc = self.pc("script")
        write(pc.app.with_name("LOQsmith.new") / "loqsmith" / "ops.py", "left over")
        write(pc.app / "unins000.exe", "uninstaller")
        self.assertEqual(self.install(pc), installer.OK)
        self.assertEqual((pc.task_folder, pc.runs, pc.app_open), (self.new, self.new, False))
        self.assertFalse(pc.old_login.exists())            # it started the source folder's copy
        self.assertEqual(sorted(p.name for p in pc.app.iterdir()),
                         ["loqsmith.cmd", "unins000.exe", "versions"])
        self.assertFalse(pc.app.with_name("LOQsmith.new").exists())
        self.assertEqual(files_in(pc.state), {"journal.jsonl": b"history\r\n" if os.linesep
                                              == "\r\n" else b"history\n"})

    def test_somebody_elses_startup_entry_is_left_alone(self):
        pc = self.pc()
        pc.old_login.write_text(r"C:\Tools\other.exe|||")
        self.assertEqual(self.install(pc), installer.OK)
        self.assertTrue(pc.old_login.exists())

    def test_update_deletes_the_old_version(self):
        pc = self.pc("package")
        self.assertEqual(self.install(pc), installer.OK)
        self.assertEqual([p.name for p in (pc.app / "versions").iterdir()], ["0.11.0"])
        self.assertTrue((pc.app / "unins000.exe").exists())
        self.assertIn("Deleting the old version", self.steps)

    def test_the_same_version_again(self):
        pc = self.pc("package")
        self.assertEqual(self.install(pc, "0.10.9-2"), installer.OK)
        self.assertEqual([p.name for p in (pc.app / "versions").iterdir()], ["0.10.9-2"])

    def test_no_start_at_login_if_not_wanted(self):
        pc = self.pc("package")
        self.assertTrue(pc.login.exists())
        self.install(pc, autostart=False)
        self.assertFalse(pc.login.exists())
        self.assertTrue(pc.start_menu.exists())

    def test_a_slow_start_is_waited_for(self):
        pc = self.pc("package")
        pc.needs_s = installer.ANSWER_S - 5
        self.assertEqual(self.install(pc), installer.OK)

    def test_a_warning_of_the_check_is_passed_on(self):
        pc = self.pc("package")
        pc.fps_ready = False
        self.assertEqual(self.install(pc), installer.WARNING)
        self.assertTrue(self.told.startswith("WARNING: no FPS counter"), self.told)
        self.assertNotIn("Firmware OK", self.told)
        self.assertEqual(pc.runs, self.new)

    def test_laptop_whose_firmware_nobody_can_read(self):
        for before in ("nothing", "package"):
            with self.subTest(before):
                pc = self.pc(before)
                pc.blind = {pc.app / "versions" / "0.10.9", pc.app / "versions" / "0.11.0"}
                self.assertEqual(self.install(pc), installer.WARNING)
                self.assertEqual(pc.runs, self.new)
                self.assertIn("cannot read this laptop's firmware", self.told)
                self.assertLess(pc.now, installer.ANSWER_S)      # it answered: no long wait

    @unittest.skipUnless(sys.platform == "win32", "open files can be deleted elsewhere")
    def test_an_old_file_in_use_does_not_matter(self):
        pc = self.pc("package")
        old = pc.app / "versions" / "0.10.9"
        with (old / "loqsmith" / "ops.py").open("rb"):
            self.assertEqual(self.install(pc), installer.OK)
        self.assertEqual(list(files_in(old)), ["loqsmith/ops.py"])   # the uninstaller's file is gone
        self.assertTrue(any("left for the next update" in s for s in self.said))
        self.assertEqual(self.install(pc, "0.11.1"), installer.OK)
        self.assertFalse(old.exists())

    def test_nothing_after_the_switch_can_make_it_a_failure(self):
        pc = self.pc("package")
        with mock.patch.object(installer, "delete_old", side_effect=ValueError("odd")):
            self.assertEqual(self.install(pc), installer.OK)
        self.assertEqual(pc.runs, self.new)

    def test_goes_on_without_the_setup_program(self):
        pc = self.pc("package")
        new = make_version(pc.app / "versions" / "0.11.0")
        self.assertEqual(installer.install(new, True, pc, mock.Mock(side_effect=OSError)),
                         installer.OK)
        self.assertEqual(pc.runs, new)


class TestRefusedBeforeAnythingChanges(Base):
    def refused(self, pc, before, *words):
        self.assertEqual({k: v for k, v in files_in(pc.tmp).items() if "/0.11.0/" not in k}, before)
        self.assertEqual((pc.runs, pc.app_open), (pc.task_folder, pc.runs is not None))
        self.assertTrue(self.told.endswith("Nothing was changed."), self.told)
        for word in words:
            self.assertIn(word, self.told)

    def test_damaged_missing_or_extra_file(self):
        def missing(new):
            (new / "tools" / "PresentMon.exe").unlink()
        for name, damage in (("changed: loqsmith/ops.py", lambda f: write(f / "loqsmith/ops.py", "x")),
                             ("extra: evil.py", lambda f: write(f / "evil.py", "x")),
                             ("missing: tools/PresentMon.exe", missing),
                             ("is not a LOQsmith package", lambda f: (f / "package.json").unlink())):
            with self.subTest(name):
                pc = self.pc("package")
                before = files_in(pc.tmp)
                new = make_version(pc.app / "versions" / "0.11.0")
                damage(new)
                self.assertEqual(installer.install(new, True, pc, self.said.append),
                                 installer.FAILED)
                self.refused(pc, before, name)

    def test_another_folder(self):
        pc = self.pc("package")
        before = files_in(pc.tmp)
        new = make_version(pc.tmp / "Downloads" / "0.11.0")
        self.assertEqual(installer.install(new, True, pc, self.said.append), installer.FAILED)
        self.refused(pc, before, "can only be installed in", str(pc.app))
        self.assertEqual(pc.calls, [])


class Failures(Base):
    @staticmethod
    def steps_of(pc, new_name="0.11.0"):
        """The calls of an install in which nothing goes wrong."""
        installer.install(make_version(pc.app / "versions" / new_name), True, pc, lambda _: None)
        return list(pc.calls)

    def state_of(self, pc):
        return {k: v for k, v in files_in(pc.tmp).items() if "/0.11.0/" not in k}

    def usable(self, folder: Path):
        """Can the service start from here?"""
        if (folder / package.MANIFEST).exists():
            self.assertEqual(package.differences(folder), [])
        else:
            self.assertTrue((folder / "run_service.py").is_file(), folder)


class TestFailures(Failures):
    """Let every call fail once, then every call always, then cut the power at every call."""

    def test_any_step_fails_and_everything_is_as_before(self):
        for kind in ("nothing", "script", "package"):
            calls = self.steps_of(self.pc(kind))
            self.assertGreater(len(calls), 8)
            for n, name in enumerate(calls, 1):
                with self.subTest(before=kind, call=n, name=name):
                    pc = self.pc(kind)
                    before, folder = self.state_of(pc), pc.task_folder

                    def trouble(_name, pc=pc, n=n):
                        if len(pc.calls) == n:
                            raise OSError("the disk said no")
                    pc.trouble = trouble
                    self.assertEqual(self.install(pc), installer.FAILED)
                    self.assertEqual(self.state_of(pc), before)
                    self.assertEqual((pc.task_folder, pc.runs), (folder, folder))
                    self.assertIn("the disk said no", self.told)
                    self.assertNotIn("Unexpected", self.told)
                    self.assertRegex(self.told, r"(Nothing was changed|LOQsmith was not installed|"
                                     r"is running again)\.|start it again\.$")
                    self.assertEqual(pc.state.exists(), kind != "nothing")

    def test_a_step_that_never_works(self):
        for kind in ("nothing", "script", "package"):
            for name in sorted(set(self.steps_of(self.pc(kind)))):
                with self.subTest(before=kind, name=name):
                    pc = self.pc(kind)
                    folder = pc.task_folder

                    def trouble(called, name=name):
                        if called == name:
                            raise OSError("never")
                    pc.trouble = trouble
                    self.assertEqual(self.install(pc), installer.FAILED)
                    self.assertIn("never", self.told)
                    if folder:
                        self.assertEqual(pc.task_folder, folder)     # back after a restart
                        self.usable(folder)
                    self.assertNotEqual(self.told.splitlines()[-1], "")

    def test_power_cut_at_any_moment(self):
        for kind in ("script", "package"):
            for n, name in enumerate(self.steps_of(self.pc(kind)), 1):
                with self.subTest(before=kind, call=n, name=name):
                    pc = self.pc(kind)

                    def trouble(_name, pc=pc, n=n):
                        if len(pc.calls) == n:
                            raise PowerCut
                    pc.trouble = trouble
                    with self.assertRaises(PowerCut):
                        self.install(pc)
                    self.usable(pc.task_folder)          # Windows starts this one next time

    def test_power_cut_while_deleting_the_old_version(self):
        pc = self.pc("package")
        with mock.patch("shutil.rmtree", side_effect=PowerCut), self.assertRaises(PowerCut):
            self.install(pc)
        self.assertEqual(pc.task_folder, self.new)
        self.usable(self.new)
        # half deleted: the uninstaller must not take it for a version that works
        self.assertFalse((pc.app / "versions" / "0.10.9" / "run_setup.py").exists())

    def test_new_version_never_answers(self):
        pc = self.pc("package")
        old = pc.runs
        pc.silent = {pc.app / "versions" / "0.11.0"}
        self.assertEqual(self.install(pc), installer.FAILED)
        self.assertEqual((pc.runs, pc.task_folder), (old, old))
        self.assertIn("did not answer within", self.told)
        self.assertIn("service.log", self.told)
        self.assertIn("The version you had is running again.", self.told)
        self.assertIn("The LOQsmith app was closed; start it again.", self.told)

    def test_the_old_version_answering_is_not_enough(self):
        pc = self.pc("package")
        old = pc.runs

        def trouble(name):
            if name == "start_task" and pc.calls.count("start_task") == 1:
                pc.runs = old                    # Windows had started it again meanwhile
        pc.trouble = trouble
        self.assertEqual(self.install(pc), installer.FAILED)
        self.assertIn("another version", self.told)
        self.assertEqual(pc.task_folder, old)

    def test_new_version_cannot_read_the_firmware_but_the_old_one_could(self):
        pc = self.pc("script")
        pc.blind = {pc.app / "versions" / "0.11.0"}
        self.assertEqual(self.install(pc), installer.FAILED)
        self.assertEqual(pc.runs, pc.app)
        self.assertIn("could not read this laptop's firmware, but the old one could", self.told)

    def test_the_old_service_did_not_work_before_either(self):
        pc = self.pc("package")
        pc.silent = {pc.app / "versions" / v for v in ("0.10.9", "0.11.0")}
        self.assertEqual(self.install(pc), installer.FAILED)
        self.assertIn("was not answering before either", self.told)
        pc = self.pc("package")
        pc.silent = {pc.app / "versions" / "0.10.9"}     # an update may repair it
        self.assertEqual(self.install(pc), installer.OK)

    def test_an_unexpected_error_is_undone_too(self):
        pc = self.pc("package")
        old = pc.runs
        with mock.patch.object(installer, "wait_for_service", side_effect=KeyError("odd")):
            self.assertEqual(self.install(pc), installer.FAILED)
        self.assertEqual((pc.runs, pc.task_folder), (old, old))
        self.assertIn("Could not check the new version: 'odd'", self.told)


class TestSecondFailure(Failures):
    def test_two_things_go_wrong(self):
        total = len(self.steps_of(self.pc("package"))) + 12
        runs = 0
        for first in range(1, total):
            for second in range(first + 1, total):
                pc = self.pc("package")

                def trouble(_name, pc=pc, bad=(first, second)):
                    if len(pc.calls) in bad:
                        raise OSError("no")
                pc.trouble = trouble
                result = self.install(pc)
                if len(pc.calls) < second:
                    break                        # the second one never came up
                runs += 1
                with self.subTest(first=first, second=second, calls=pc.calls):
                    self.assertEqual(result, installer.FAILED)
                    self.usable(pc.task_folder)
        self.assertGreater(runs, 30)


class TestUninstall(Base):
    def uninstall(self, pc, delete_data=False):
        return installer.uninstall(delete_data, pc, self.said.append)

    def with_data(self):
        pc = self.pc("package")
        for name in (*installer.STATE_FILES, installer.VANTAGE_RECORD):
            write(pc.state / name, "x")
        for folder in pc.user_folders:
            for name in installer.USER_FILES:
                write(folder / name, "x")
        return pc

    def test_removes_the_service_and_keeps_the_data(self):
        pc = self.with_data()
        before = files_in(pc.tmp)
        self.assertEqual(self.uninstall(pc), installer.OK)
        self.assertEqual(pc.calls, ["close_app", "stop_service", "delete_task", "resume_vantage"])
        self.assertEqual((pc.registered, pc.runs, pc.app_open), (None, None, False))
        self.assertEqual(files_in(pc.tmp), before)         # files are the setup program's job

    def test_deletes_the_data_if_asked(self):
        pc = self.with_data()
        self.assertEqual(self.uninstall(pc, delete_data=True), installer.OK)
        for folder in (pc.state, *pc.user_folders):
            self.assertFalse(folder.exists(), folder)

    def test_deletes_only_loqsmiths_own_files(self):
        pc = self.with_data()
        mine = write(pc.user_folders[0] / "notes.txt", "mine")
        self.assertEqual(self.uninstall(pc, delete_data=True), installer.OK)
        self.assertEqual(list(mine.parent.iterdir()), [mine])

    def test_deletes_what_a_power_cut_left_behind(self):
        pc = self.with_data()
        for folder in (pc.state, *pc.user_folders):
            for name in ("snapshot.json.tmp", "vantage_paused.json.tmp", "rules.json.tmp",
                         "snapshot.json.damaged"):
                if name != "rules.json.tmp" or folder != pc.state:
                    write(folder / name, "x")
        self.assertEqual(self.uninstall(pc, delete_data=True), installer.OK)
        for folder in (pc.state, *pc.user_folders):
            self.assertFalse(folder.exists(), folder)

    def test_every_file_loqsmith_writes_is_known(self):
        from loqsmith import automation, fans, journal, library, safety, vantage
        names = {journal.JOURNAL.name, safety.SNAPSHOT.name, fans.VERIFIED.name, vantage.RECORD,
                 safety.SNAPSHOT.name + safety.DAMAGED}
        self.assertLessEqual(names, {*installer.STATE_FILES, installer.VANTAGE_RECORD})
        self.assertLessEqual({*names, automation.RULES_FILE, automation.STATE_FILE,
                              library.LIBRARY_FILE, "tray.log"}, set(installer.USER_FILES))
        source = (ROOT / "loqsmith" / "service" / "__main__.py").read_text(encoding="utf-8")
        self.assertIn('STATE_DIR / "service.log"', source)

    @unittest.skipUnless(sys.platform == "win32", "junctions")
    def test_never_follows_a_link(self):
        import _winapi
        pc = self.with_data()
        elsewhere = pc.tmp / "elsewhere"
        victim = write(elsewhere / "journal.jsonl", "not LOQsmith's")
        installer.delete_files(pc.user_folders[0], installer.USER_FILES)
        _winapi.CreateJunction(str(elsewhere), str(pc.user_folders[0]))
        self.assertTrue(installer.is_link(pc.user_folders[0]))
        self.uninstall(pc, delete_data=True)
        self.assertTrue(victim.exists())

    def test_vantage_that_cannot_be_resumed_keeps_its_record(self):
        for problem in ("list", "error"):
            with self.subTest(problem):
                pc = self.with_data()
                if problem == "list":
                    pc.vantage = ["ImControllerService: should be automatic"]
                else:
                    def trouble(name):
                        if name == "resume_vantage":
                            raise OSError("access denied")
                    pc.trouble = trouble
                self.assertEqual(self.uninstall(pc, delete_data=True), installer.WARNING)
                self.assertEqual(list(files_in(pc.state)), [installer.VANTAGE_RECORD])
                self.assertIn("Vantage", self.told)

    def test_a_service_that_cannot_be_removed_goes_on_running(self):
        for step in ("close_app", "stop_service", "delete_task"):
            with self.subTest(step):
                pc = self.with_data()
                old = pc.runs

                def trouble(name, step=step):
                    if name == step:
                        raise OSError("no")
                pc.trouble = trouble
                self.assertEqual(self.uninstall(pc, delete_data=True), installer.FAILED)
                self.assertEqual((pc.runs, pc.task_folder), (old, old))
                self.assertTrue((pc.state / "journal.jsonl").exists())
                self.assertIn("still installed", self.told)


class TestTexts(unittest.TestCase):
    def test_the_task(self):
        folder = Path(r"C:\Program Files\R&D <1>\versions\0.11.0")
        root = ET.fromstring(installer.task_xml(folder).split("?>", 1)[1])

        def value(name):
            return root.find(f".//{NS}{name}").text
        self.assertEqual(value("Command"), str(folder / "runtime" / "pythonw.exe"))
        self.assertEqual(value("Arguments"), f'-I "{folder / "run_service.py"}"')
        self.assertEqual(value("WorkingDirectory"), str(folder))
        self.assertEqual((value("UserId"), value("RunLevel")), ("S-1-5-18", "HighestAvailable"))
        self.assertEqual((value("DisallowStartIfOnBatteries"), value("StopIfGoingOnBatteries"),
                          value("ExecutionTimeLimit"), value("MultipleInstancesPolicy")),
                         ("false", "false", "PT0S", "IgnoreNew"))
        self.assertEqual((value("Interval"), value("Count")), ("PT1M", "999"))
        self.assertIsNotNone(root.find(f".//{NS}BootTrigger"))

    def test_the_service_gets_as_much_processor_time_as_other_programs(self):
        """Windows gives a scheduled task less unless it asks. While other programs kept every
        processor busy, the service then hardly ran: no answers for minutes, a late watchdog."""
        root = ET.fromstring(installer.task_xml(Path("x")).split("?>", 1)[1])
        self.assertEqual(root.findtext(f".//{NS}Priority"), "4")

    def test_same_task_as_the_script_installer(self):
        script = (ROOT / "scripts" / "install_service.ps1").read_text(encoding="utf-8")
        for text in (f'-Description "{installer.DESCRIPTION}"', f'$task  = "{installer.TASK}"',
                     "-AtStartup", '-UserId "SYSTEM"', "-RunLevel Highest",
                     "-AllowStartIfOnBatteries", "-DontStopIfGoingOnBatteries",
                     "([TimeSpan]::Zero)", "-RestartCount 999", "-MultipleInstances IgnoreNew",
                     "-Priority 4"):
            self.assertIn(text, script)
        for name in installer.SCRIPT_LAYOUT[:3]:
            self.assertIn(name, script)
        self.assertIn(installer.SCRIPT_APP, script)

    def test_app_is_not_started_in_the_version_folder(self):
        # a game started from the app inherits it, and would keep the old version from going
        app = Path(r"C:\Program Files\LOQsmith")
        what = installer.app_shortcut(app / "versions" / "0.11.0")
        self.assertEqual(what.start_in, app)
        self.assertEqual(what.arguments, f'-I "{app / "versions" / "0.11.0" / "run_app.py"}"')

    @unittest.skipUnless(sys.platform == "win32", "Windows paths")
    def test_within(self):
        app = Path(r"C:\Program Files\LOQsmith")
        self.assertTrue(installer.within(r"c:\program files\LOQSMITH\runtime\python.exe", app))
        self.assertFalse(installer.within(r"C:\Program Files\LOQsmith2\python.exe", app))
        self.assertFalse(installer.within(r"C:\Program Files\LOQsmith", app))

    def test_errors_in_words(self):
        class ComError(Exception):
            hresult, excepinfo = -2147352567, (0, "x", "The task is broken.\r\n", None, 0, -2147216618)

        class WinError(Exception):
            funcname, winerror, strerror = "CreateFile", 5, "Access is denied."
        self.assertEqual(installer.explain(ComError()), "The task is broken. (0x80041316)")
        self.assertEqual(installer.explain(WinError()), "Access is denied. (CreateFile, error 5)")
        self.assertEqual(installer.explain(OSError("no space")), "no space")
        self.assertEqual(installer.explain(KeyError()), "KeyError")

    def test_programs_to_end(self):
        app = Path(os.path.abspath(os.sep)) / "Program Files" / "LOQsmith"
        new, old = app / "versions" / "0.11.0", app / "versions" / "0.10.9"
        running = {1: old / "runtime" / "pythonw.exe", 2: new / "runtime" / "python.exe",
                   3: app / "unins000.exe", 4: app / "tools" / "PresentMon.exe",
                   5: app.with_name("LOQsmith2") / "runtime" / "pythonw.exe", 6: None,
                   os.getpid(): old / "runtime" / "python.exe"}
        pc = installer.Windows.__new__(installer.Windows)
        pc.app = app
        with mock.patch.multiple(installer.sysinfo,
                                 processes=lambda: [(pid, "x.exe") for pid in running],
                                 program_path=lambda pid: running[pid] and str(running[pid])):
            self.assertEqual([p for p, _ in pc._programs(app, new)], [1, 4])
            self.assertEqual([p for p, _ in pc._programs(new, None)], [2])
            self.assertEqual([p for p, _ in pc._programs(app, None)], [1, 2, 4])


class TestCommandLine(Base):
    def run_main(self, *argv, system=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.dict(os.environ):
            code = installer.main(list(argv), system)
            self.state_dir = os.environ.get("LOQSMITH_STATE_DIR")
        return code, out.getvalue()

    def test_needs_admin(self):
        pc = self.pc()
        pc.is_admin = lambda: False
        code, out = self.run_main("install", system=pc)
        self.assertEqual(code, installer.FAILED)
        self.assertIn("! This needs administrator rights.", out)
        self.assertEqual(pc.calls, [])

    def test_passes_the_choices_on(self):
        pc = self.pc()
        pc.is_admin = lambda: True
        with mock.patch.object(installer, "install", return_value=0) as install, \
                mock.patch.object(installer, "uninstall", return_value=20) as uninstall:
            self.assertEqual(self.run_main("install", "--autostart", system=pc)[0], 0)
            install.assert_called_once_with(package.ROOT, True, pc)
            self.assertEqual(self.state_dir, str(pc.state))    # history goes to ProgramData
            self.run_main("install", system=pc)
            self.assertEqual(install.call_args.args[1], False)
            self.assertEqual(self.run_main("uninstall", system=pc)[0], 20)
            uninstall.assert_called_with(False, pc)
            self.run_main("uninstall", "--delete-data", system=pc)
            uninstall.assert_called_with(True, pc)

    def test_always_gives_an_answer(self):
        pc = self.pc()
        pc.is_admin = lambda: True
        with mock.patch.object(installer, "install", side_effect=KeyError("odd")):
            code, out = self.run_main("install", system=pc)
        self.assertEqual(code, installer.FAILED)
        self.assertIn("Traceback", out)
        self.assertIn("! Unexpected problem: 'odd'", out)

    def test_exit_codes_cannot_be_mistaken_for_a_crash(self):
        self.assertFalse({installer.WARNING, installer.FAILED} & {0, 1, 2, 3})


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class TestWindows(unittest.TestCase):
    """The real Windows calls, in a process of their own (this one has stand-ins for pywin32)."""

    def check_real(self, name):
        done = subprocess.run([sys.executable, "-B", str(ROOT / "tests" / "installer_windows.py"),
                               name], capture_output=True, text=True, timeout=60)
        if done.returncode == 77:
            self.skipTest(done.stdout.strip())
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_folders(self):
        self.check_real("folders")

    def test_a_folder_that_does_not_exist(self):
        self.check_real("missing_folders")

    def test_shortcuts(self):
        self.check_real("shortcuts")

    def test_windows_accepts_the_task(self):
        self.check_real("task")

    def test_closing_the_app(self):
        self.check_real("close_app")

    def test_ending_programs(self):
        self.check_real("programs")

    def test_state_folder(self):
        self.check_real("state")


if __name__ == "__main__":
    unittest.main()
