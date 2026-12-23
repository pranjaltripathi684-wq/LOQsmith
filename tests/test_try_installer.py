# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""The trial that installs LOQsmith for real on GitHub's machines (scripts/try_installer.py).

Here it runs on the simulated PC of test_installer.py, with the real loqsmith/installer.py. It
has to pass when everything works, to notice each thing that can go wrong, and to refuse to run
on anybody's own PC.
"""
import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests"), str(ROOT / "scripts")]

import test_installer as ti  # noqa: E402  (stubs the Windows-only modules)
import build_package  # noqa: E402
import try_installer  # noqa: E402
from loqsmith import __version__, installer, package  # noqa: E402

GITHUB = {"GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": "github-hosted"}


class PC(ti.PC):
    """The simulated PC, plus what the setup program and the app do."""

    def __init__(self, tmp):
        super().__init__(tmp)
        self.listed = None                  # the entry in Windows' list of apps
        self.ran = []
        self.app_code = 0                   # how the app ends when it is told to
        self.after = lambda name: None      # called after each setup program: where faults go in
        self.answer = {}                    # what the service says differently

    @staticmethod
    def is_admin():
        return True

    def start_task(self):
        super().start_task()
        with (self.state / "service.log").open("a") as f:
            f.write("started\n")

    def service(self):
        self.now += self.needs_s            # it has had the time to start
        try:
            info = self.call("ping")
        except RuntimeError:
            return None
        return {"version": info["version"], "runs from": Path(info["runtime"]["path"]),
                "protected": True, "FPS counter": True, "priority": 8, **self.answer}

    def entry(self):
        return self.listed

    def start_app(self):
        assert self.login.is_file() and self.service()
        self.app_open = True
        return self

    def exit_code(self):
        return None if self.app_open else self.app_code

    def run(self, program):
        self.ran.append(program.name)
        said = []
        code = (self._remove if program.name == "unins000.exe" else self._install)(program, said)
        self.after(program.name)
        return code, "\n".join(said)

    def _install(self, program, said):
        folder = ti.make_version(self.app / "versions" / program.stem)
        self.blind.add(folder)              # GitHub's machines have no Lenovo firmware
        if program.stem == "99.0.0":
            self.silent.add(folder)
        if installer.install(folder, True, self, said.append) == installer.FAILED:
            shutil.rmtree(folder)
            return 5
        for name in ("unins000.exe", "unins000.dat"):
            ti.write(self.app / name, f"removes {folder.name}")
        self.listed = {"DisplayName": "LOQsmith", "DisplayVersion": folder.name,
                       "UninstallString": f'"{self.app / "unins000.exe"}"'}
        return 0

    def _remove(self, _program, said):
        assert installer.uninstall(False, self, said.append) == installer.OK
        for path in (self.start_menu, self.login):
            path.unlink()
        shutil.rmtree(self.app)
        self.listed = None
        return 0


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.pc = PC(self.tmp)
        self.said = []

    def trial(self):
        this, earlier, broken = (try_installer.Setup(v, self.tmp / f"{v}.exe")
                                 for v in ("0.12.0", "0.0.1", "99.0.0"))
        try_installer.trial(self.pc, this, earlier, broken, self.said.append)


class TestTrial(Base):
    def test_everything_works(self):
        self.trial()
        self.assertEqual(self.pc.ran, ["0.12.0.exe", "unins000.exe", "0.0.1.exe", "0.12.0.exe",
                                       "99.0.0.exe", "unins000.exe"])
        self.assertEqual(len([s for s in self.said if s.startswith("== ")]), 5)

    def notices(self, words, after, change):
        """The trial must stop, and say these words, if this happens after that program."""
        def fault(name):
            if name == after and not self.pc.done:
                self.pc.done = True
                change()
        self.pc.done, self.pc.after = False, fault
        with self.assertRaises(try_installer.Wrong) as cm:
            self.trial()
        self.assertTrue(self.pc.done, "the fault never happened")
        self.assertIn(words, str(cm.exception))

    def test_a_service_that_does_not_run(self):
        self.notices("service", "0.12.0.exe", lambda: setattr(self.pc, "runs", None))

    def test_a_service_that_others_can_change(self):
        self.notices("protected", "0.12.0.exe", lambda: self.pc.answer.update(protected=False))

    def test_a_missing_fps_counter(self):
        self.notices("FPS counter", "0.12.0.exe",
                     lambda: self.pc.answer.update({"FPS counter": False}))

    def test_a_service_that_has_to_wait_for_other_programs(self):
        self.notices("priority", "0.12.0.exe", lambda: self.pc.answer.update(priority=6))

    def test_a_task_that_starts_something_else(self):
        def change():
            self.pc.registered = installer.task_xml(self.pc.app / "versions" / "0.0.1")
        self.notices("task", "0.12.0.exe", change)

    def test_a_task_that_does_not_run_as_system(self):
        def change():
            self.pc.registered = self.pc.registered.replace("S-1-5-18", "S-1-5-32-545")
        self.notices("task", "0.12.0.exe", change)

    def test_a_missing_shortcut(self):
        self.notices("at sign-in", "0.12.0.exe", lambda: self.pc.login.unlink())

    def test_a_changed_file(self):
        self.notices("ops.py", "0.12.0.exe", lambda: ti.write(
            self.pc.app / "versions" / "0.12.0" / "loqsmith" / "ops.py", "other"))

    def test_an_entry_with_the_wrong_version(self):
        self.notices("list of apps", "0.12.0.exe",
                     lambda: self.pc.listed.update(DisplayVersion="0.0.1"))

    def test_an_old_version_that_stays(self):
        with mock.patch.object(installer, "delete_old", lambda app, keep: []):
            with self.assertRaisesRegex(try_installer.Wrong, "0.0.1"):
                self.trial()

    def test_a_setup_program_that_reports_an_error(self):
        real = self.pc.run
        self.pc.run = lambda program: (5, real(program)[1])
        with self.assertRaisesRegex(try_installer.Wrong, "code 5"):
            self.trial()

    def test_an_app_that_had_to_be_ended(self):
        self.pc.app_code = 1
        with self.assertRaisesRegex(try_installer.Wrong, "app.*code 1"):
            self.trial()

    def test_an_app_that_is_still_open(self):
        self.notices("app is still running", "unins000.exe",
                     lambda: setattr(self.pc, "app_open", True))

    def test_things_left_after_removing(self):
        for words, change in (
                ("main folder", lambda: ti.write(self.pc.app / "loqsmith.cmd", "left")),
                ("Start menu", lambda: self.pc.start_menu.write_text("a|b|c|d")),
                ("list of apps", lambda: setattr(self.pc, "listed", {"DisplayName": "LOQsmith"})),
                ("task", lambda: setattr(self.pc, "registered", installer.task_xml(self.pc.app)))):
            with self.subTest(words):
                self.setUp()
                self.notices(words, "unins000.exe", change)

    def test_data_lost_by_removing_or_updating(self):
        for after in ("unins000.exe", "0.12.0.exe"):
            with self.subTest(after):
                self.setUp()
                left = [1 if after == "unins000.exe" else 2]        # 2: the update

                def lose(name, after=after, left=left):
                    if name == after:
                        left[0] -= 1
                        if not left[0]:
                            (self.pc.state / "service.log").write_text("new\n")
                self.pc.after = lose
                with self.assertRaisesRegex(try_installer.Wrong, "service.log"):
                    self.trial()

    def test_without_any_history_nothing_would_be_compared(self):
        self.pc.start_task = lambda: ti.PC.start_task(self.pc)       # its service writes no log
        with self.assertRaisesRegex(try_installer.Wrong, "no history"):
            self.trial()

    def test_a_failed_update_that_says_it_worked(self):
        real = self.pc.run
        self.pc.run = lambda program: (0, real(program)[1])
        with self.assertRaisesRegex(try_installer.Wrong, "should have failed"):
            self.trial()

    def test_a_failed_update_that_leaves_something(self):
        for words, change in (
                ("versions", lambda: ti.make_version(self.pc.app / "versions" / "99.0.0")),
                ("uninstaller", lambda: ti.write(self.pc.app / "unins000.exe", "removes 99.0.0")),
                ("service", lambda: setattr(self.pc, "runs", None))):
            with self.subTest(words):
                self.setUp()
                self.notices(words, "99.0.0.exe", change)

    def test_a_failed_update_for_another_reason_proves_nothing(self):
        real = self.pc.run
        self.pc.run = lambda program: ((7, "no space left on the disk")
                                       if program.name == "99.0.0.exe" else real(program))
        with self.assertRaisesRegex(try_installer.Wrong, "no space left"):
            self.trial()


class TestWhere(Base):
    """It installs and removes LOQsmith for real. That must never happen to somebody's PC."""

    def test_only_on_githubs_machines(self):
        self.assertIsNone(try_installer.why_not_here(self.pc_without_loqsmith(), GITHUB))
        for env in ({}, {**GITHUB, "GITHUB_ACTIONS": "false"}, {"GITHUB_ACTIONS": "true"},
                    {**GITHUB, "RUNNER_ENVIRONMENT": "self-hosted"}):
            self.assertIn("GitHub", try_installer.why_not_here(self.pc_without_loqsmith(), env))

    def pc_without_loqsmith(self):
        if self.pc.app.is_dir():
            self.pc.app.rmdir()
        return self.pc

    def test_never_where_loqsmith_is_installed(self):
        for make in (lambda: self.pc.app.mkdir(), lambda: self.pc.state.mkdir(),
                     lambda: setattr(self.pc, "listed", {"DisplayName": "LOQsmith"}),
                     lambda: setattr(self.pc, "registered", "<Task/>")):
            self.setUp()
            self.pc_without_loqsmith()
            make()
            self.assertIn("already", try_installer.why_not_here(self.pc, GITHUB))

    def test_a_relative_work_folder(self):
        with mock.patch.object(try_installer, "make_setups", side_effect=SystemExit) as make, \
                self.assertRaises(SystemExit):
            try_installer.main(["--trial", "--work", "out"], self.pc_without_loqsmith(), GITHUB)
        make.assert_called_once_with(Path.cwd() / "out")

    def test_a_refusal_changes_nothing(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                mock.patch.object(try_installer, "make_setups", side_effect=AssertionError):
            code = try_installer.main(["--trial"], self.pc, {})
        self.assertNotEqual(code, 0)
        self.assertEqual(self.pc.ran, [])
        self.assertIn("GitHub", out.getvalue())


class TestLook(Base):
    """Without --trial it only looks: any user can check an installation with it."""

    def look(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = try_installer.main([], self.pc, {})
        return code, out.getvalue()

    def test_a_complete_installation(self):
        self.pc.run(self.tmp / "0.12.0.exe")
        code, text = self.look()
        self.assertEqual(code, 0, text)
        self.assertIn("LOQsmith 0.12.0", text)

    def test_the_same_version_installed_again(self):
        self.pc.run(self.tmp / "0.12.0-2.exe")
        self.pc.listed["DisplayVersion"] = "0.12.0"
        self.pc.answer["version"] = "0.12.0"
        self.assertEqual(self.look()[0], 0, self.look()[1])

    def test_lists_everything_that_is_wrong(self):
        self.pc.run(self.tmp / "0.12.0.exe")
        self.pc.login.unlink()
        self.pc.runs = None
        code, text = self.look()
        self.assertEqual(code, 1)
        self.assertIn("at sign-in", text)
        self.assertIn("service", text)

    def test_nothing_installed(self):
        code, text = self.look()
        self.assertEqual(code, 1)
        self.assertIn("not installed", text)

    def test_a_normal_user_cannot_see_the_task(self):
        self.pc.run(self.tmp / "0.12.0.exe")

        def hidden():
            raise OSError("Access is denied")
        self.pc.task = hidden
        self.pc.is_admin = lambda: False
        self.assertEqual(self.look()[0], 0)
        self.pc.is_admin = lambda: True
        self.assertEqual(self.look()[0], 1)


class TestSetups(Base):
    def package(self):
        folder = self.tmp / "package"
        ti.write(folder / "loqsmith" / "__init__.py",
                 (ROOT / "loqsmith" / "__init__.py").read_text(encoding="utf-8"))
        ti.write(folder / "run_service.py", "the real one")
        build_package.compile_all(folder, self.python, ["loqsmith"])
        ti.write(folder / package.MANIFEST, json.dumps(
            {"what": package.MARK, "version": __version__, "files": package.file_list(folder)}))
        return folder

    @staticmethod
    def python(folder, *args):
        """This Python, in the place of the package's own."""
        subprocess.run([sys.executable, "-I", *args], cwd=folder, check=True, timeout=60)

    def variant(self, real, version, **options):
        return try_installer.variant(real, self.tmp / "copy", version, run=self.python, **options)

    def test_starting_it_changes_none_of_its_files(self):
        # Python replaces a compiled file that does not belong to its source. In Program Files
        # that would look like damage.
        copy = self.variant(self.package(), "0.0.1")
        self.python(copy, "-c", "import sys; sys.path.insert(0, '.'); import loqsmith")
        self.assertEqual(package.differences(copy), [])

    def test_another_version_of_the_same_package(self):
        real = self.package()
        before = ti.files_in(real)
        copy = self.variant(real, "0.0.1")
        self.assertIn('__version__ = "0.0.1"',
                      (copy / "loqsmith" / "__init__.py").read_text(encoding="utf-8"))
        self.assertEqual((copy / "run_service.py").read_text(), "the real one")
        self.assertEqual(package.differences(copy), [])      # or the installer would refuse it
        self.assertEqual(package.read_manifest(copy)["version"], "0.0.1")
        self.assertEqual(ti.files_in(real), before)

    def test_the_broken_one_passes_every_check_but_its_service_ends_at_once(self):
        copy = self.variant(self.package(), "99.0.0", broken=True)
        self.assertEqual(package.differences(copy), [])
        with self.assertRaises(SystemExit):
            exec((copy / "run_service.py").read_text(), {})
        # what the installer loads before the switch must still work, or it never gets that far
        self.assertNotIn("run_service", " ".join(installer.SERVICE_PARTS))

    def test_the_name_in_windows_list_of_apps(self):
        script = (ROOT / "installer" / "loqsmith.iss").read_text(encoding="utf-8")
        self.assertIn(f'"{{{try_installer.ENTRY.removesuffix("_is1")}"', script)


if __name__ == "__main__":
    unittest.main()
