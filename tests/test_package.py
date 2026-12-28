# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""The package builder (scripts/build_package.py), its self-check and the package's start
files. Small made-up downloads stand in for the real ones; nothing uses the internet."""
import contextlib
import hashlib
import importlib.util
import io
import json
import re
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import test_fans  # noqa: E402,F401 - stubs the Windows-only modules
from loqsmith import framerate, installer, package  # noqa: E402


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module                    # dataclasses look their module up
    spec.loader.exec_module(module)
    return module


bp = load("build_package")
package_check = load("package_check")


def zipped(names) -> bytes:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        for n in names:
            z.writestr(n, n)
    return data.getvalue()


PYTHON = ["python.exe", "pythonw.exe", "python314.dll", "LICENSE.txt", "__install__.json",
          "DLLs/_ctypes.pyd", "DLLs/_tkinter.pyd", "DLLs/tcl86t.dll", "DLLs/_testcapi.pyd",
          "Lib/os.py", "Lib/json/__init__.py", "Lib/json/__pycache__/x.pyc", "Lib/test/t.py",
          "Lib/tkinter/__init__.py", "Lib/site-packages/README.txt", "tcl/init.tcl",
          "include/Python.h"]
PYWIN32 = ["pywin32.pth", "win32/win32pipe.pyd", "win32/lib/pywin32_bootstrap.py",
           "win32/test/t.py", "pywin32_system32/pythoncom314.dll", "pythonwin/win32ui.pyd",
           "PyWin32.chm", "isapi/x.py", "pywin32-312.data/scripts/pywin32_postinstall.py",
           "pywin32-312.dist-info/RECORD", "pywin32-312.dist-info/licenses/win32/License.txt"]
PYSIDE = [*bp.QT_FILES, "PySide6/Qt6WebEngineCore.dll", "PySide6/opengl32sw.dll",
          "pyside6_essentials-6.12.1.dist-info/sboms/pyside6.spdx",
          "pyside6_essentials-6.12.1.dist-info/sboms/pyside6.spdx.json"]
SHIBOKEN = [*bp.SHIBOKEN_FILES, "shiboken6/shiboken6.abi3.lib"]


class Answer(io.BytesIO):
    def __init__(self, data, url="https://example.test/file"):
        super().__init__(data)
        self.url = url

    def geturl(self):
        return self.url


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def pin(self, data=b"the real file", name="Thing", file="thing.zip"):
        return bp.Pin(name, "1.0", f"https://example.test/{file}", len(data),
                      hashlib.sha256(data).hexdigest(), "MIT",
                      ("https://example.test/source", "https://example.test/more-source"))


class TestPins(unittest.TestCase):
    def test_every_download_is_pinned_and_uses_https(self):
        self.assertEqual([p.name for p in bp.PINS], ["Python", "pywin32", "PySide6-Essentials",
                                                     "shiboken6", "PresentMon"])
        for p in bp.PINS:
            self.assertRegex(p.sha256, r"^[0-9a-f]{64}$")
            self.assertTrue(p.url.startswith("https://"))
            self.assertIn(p.version, p.url)
            self.assertGreater(p.size, 0)

    def test_presentmon_comes_from_the_module_that_runs_it(self):
        pin = bp.PINS[-1]
        self.assertEqual((pin.url, pin.size, pin.sha256),
                         (framerate.URL, framerate.SIZE, framerate.SHA256))

    def test_qt_and_shiboken_versions_match(self):
        self.assertEqual(bp.PINS[2].version, bp.PINS[3].version)

    def test_pywin32_is_built_for_this_python(self):
        major, minor, _ = bp.PINS[0].version.split(".")
        self.assertIn(f"cp{major}{minor}-win_amd64", bp.PINS[1].url)


class TestDownloads(Base):
    def fetch(self, pin, answer):
        return bp.fetch(pin, self.tmp, opener=lambda request, timeout: answer)

    def refused(self, pin, answer, text):
        with self.assertRaises(SystemExit) as cm:
            self.fetch(pin, answer)
        self.assertIn(text, str(cm.exception))
        self.assertEqual(list(self.tmp.iterdir()), [])        # nothing left behind

    def test_the_pinned_file_is_kept(self):
        path = self.fetch(self.pin(), Answer(b"the real file"))
        self.assertEqual(path, self.tmp / "thing.zip")
        self.assertEqual([f.name for f in self.tmp.iterdir()], ["thing.zip"])

    def test_same_size_but_changed_content_is_refused(self):
        self.refused(self.pin(), Answer(b"the fake file"), "wrong SHA-256")

    def test_short_and_long_files_are_refused(self):
        self.refused(self.pin(), Answer(b"the real"), "wrong size")
        self.refused(self.pin(), Answer(b"the real file and more"), "wrong size")

    def test_endless_answer_stops_at_the_pinned_size(self):
        answer = Answer(b"x" * 10_000)
        self.refused(self.pin(), answer, "wrong size")
        self.assertEqual(answer.closed, True)

    def test_redirect_away_from_https_is_refused(self):
        self.refused(self.pin(), Answer(b"the real file", "http://example.test/x"), "https")

    def test_without_download_nothing_is_fetched(self):
        with mock.patch.object(bp, "fetch") as fetch, self.assertRaises(SystemExit) as cm:
            bp.collect([self.pin()], self.tmp, download=False)
        fetch.assert_not_called()
        self.assertIn("--download", str(cm.exception))

    def test_a_file_already_there_is_checked_too(self):
        (self.tmp / "thing.zip").write_bytes(b"the fake file")
        with self.assertRaises(SystemExit) as cm:
            bp.collect([self.pin()], self.tmp, download=False)
        self.assertIn("wrong SHA-256", str(cm.exception))
        (self.tmp / "thing.zip").write_bytes(b"the real file")
        with mock.patch.object(bp, "fetch") as fetch:
            found = bp.collect([self.pin()], self.tmp, download=True, say=lambda _: None)
        fetch.assert_not_called()
        self.assertEqual(found, {"Thing": self.tmp / "thing.zip"})


class TestUnpack(Base):
    def test_names_that_leave_the_folder_are_refused(self):
        for bad in ("../evil.py", "Lib/../../evil.py", "/evil.py", "C:/evil.py", "Lib/x.py:ads"):
            archive = self.tmp / "a.zip"
            archive.write_bytes(zipped([bad]))
            with self.subTest(bad), self.assertRaises(SystemExit):
                bp.unpack(archive, self.tmp / "out", lambda n: n)
            self.assertFalse((self.tmp / "evil.py").exists())

    def test_two_files_in_one_place_are_refused(self):
        (self.tmp / "a.zip").write_bytes(zipped(["a", "b"]))
        with self.assertRaises(SystemExit):
            bp.unpack(self.tmp / "a.zip", self.tmp / "out", lambda n: "same")

    def test_nothing_usable_is_an_error(self):
        (self.tmp / "a.zip").write_bytes(zipped(["a"]))
        with self.assertRaises(SystemExit):
            bp.unpack(self.tmp / "a.zip", self.tmp / "out", lambda n: None)


class TestBuild(Base):
    def setUp(self):
        super().setUp()
        contents = {"Python": zipped(PYTHON), "pywin32": zipped(PYWIN32),
                    "PySide6-Essentials": zipped(PYSIDE), "shiboken6": zipped(SHIBOKEN),
                    "PresentMon": b"MZ presentmon"}
        self.files, self.pins = {}, []
        for name, data in contents.items():
            self.files[name] = self.tmp / name
            self.files[name].write_bytes(data)
            self.pins.append(self.pin(data, name, name))
        self.out = self.tmp / "LOQsmith-1.0"
        self.ran = []

    def build(self, run=None, **kw):
        return bp.build(self.files, self.out, pins=self.pins, version="1.0",
                        run=run or (lambda folder, *args: self.ran.append(args)), **kw)

    def test_layout(self):
        names = set(self.build()["files"])
        self.assertLessEqual({
            "runtime/python.exe", "runtime/pythonw.exe", "runtime/LICENSE.txt",
            "runtime/DLLs/_ctypes.pyd", "runtime/Lib/os.py",
            "runtime/Lib/site-packages/pywin32.pth",
            "runtime/Lib/site-packages/win32/win32pipe.pyd",
            "runtime/Lib/site-packages/win32com/gen_py/dicts.dat",   # not in the temp folder
            "qt/PySide6/QtCore.pyd", "qt/PySide6/plugins/imageformats/qjpeg.dll",
            "qt/PySide6/plugins/imageformats/qico.dll",
            "qt/shiboken6/Shiboken.pyd", "tools/PresentMon.exe",
            "loqsmith/ops.py", "loqsmith/gui/app.py", "loqsmith/service/pipe.py",
            "run_service.py", "run_app.py", "run_cli.py", "run_setup.py", "loqsmith.cmd",
            "loqsmith.ico", "LICENSE.txt",
            "licenses/THIRD-PARTY.txt", "licenses/PresentMon/LICENSE.txt",
            "licenses/pywin32/win32/License.txt", "licenses/PySide6/pyside6.spdx"}, names)
        for unwanted in ("site-packages/README", "tkinter", "tcl", "_test", "/test/", "pythonwin",
                         "isapi", "postinstall", ".chm", "WebEngine", "opengl32sw", ".lib",
                         "__install__", "include", ".spdx.json", "__pycache__", "tests/"):
            self.assertEqual([n for n in names if unwanted in n], [], unwanted)

    def test_qt_is_outside_everything_the_service_loads(self):
        names = self.build()["files"]
        self.assertFalse([n for n in names if n.startswith("runtime/")
                          and ("PySide6" in n or "shiboken6" in n)])
        self.assertNotIn("qt", (self.out / "run_service.py").read_text(encoding="utf-8").split('"'))

    def test_checked_as_service_app_and_command_before_it_gets_its_name(self):
        seen = []
        self.build(run=lambda folder, *args: seen.append((folder.name, self.out.exists(), args)))
        self.assertTrue(all(name == "LOQsmith-1.0.building" and not done for name, done, _ in seen))
        self.assertIn("compileall", seen[0][2])
        self.assertIn("checked-hash", seen[0][2])
        self.assertEqual([a[-1] for *_, a in seen[1:]], ["service", "app", "--help"])

    def test_a_failed_check_leaves_nothing(self):
        def run(_folder, *args):
            if args[-1] == "app":
                raise SystemExit("The package failed")
        with self.assertRaises(SystemExit):
            self.build(run=run)
        self.assertEqual([p.name for p in self.tmp.iterdir() if p.is_dir()], [])

    def test_a_failed_rebuild_keeps_the_old_package(self):
        self.build()
        with self.assertRaises(SystemExit):
            self.build(run=mock.Mock(side_effect=SystemExit("no")), replace=True)
        self.assertEqual(bp.differences(self.out), [])

    def test_never_replaces_without_being_asked_or_something_else(self):
        self.build()
        with self.assertRaises(SystemExit):
            self.build()
        self.build(replace=True)
        (self.out / "package.json").write_text("{}")
        (self.out / "holiday.jpg").write_text("photo")
        with self.assertRaises(SystemExit):
            self.build(replace=True)
        self.assertTrue((self.out / "holiday.jpg").exists())

    def test_missing_qt_file_is_named(self):
        self.files["PySide6-Essentials"].write_bytes(
            zipped([n for n in PYSIDE if "qjpeg" not in n]))
        with self.assertRaises(SystemExit) as cm:
            self.build()
        self.assertIn("qjpeg.dll", str(cm.exception))

    def test_same_input_gives_the_same_files(self):
        self.assertEqual(self.build()["files"], self.build(replace=True)["files"])

    def test_line_endings_do_not_depend_on_git(self):
        src = self.tmp / "x"
        for data in (b"a\nb\n", b"a\r\nb\r\n"):
            src.write_bytes(data)
            bp.copy_text(src, self.tmp / "lf")
            bp.copy_text(src, self.tmp / "crlf", b"\r\n")
            self.assertEqual((self.tmp / "lf").read_bytes(), b"a\nb\n")
            self.assertEqual((self.tmp / "crlf").read_bytes(), b"a\r\nb\r\n")

    def test_verify_finds_changed_missing_and_extra_files(self):
        self.build()
        self.assertEqual(bp.differences(self.out), [])
        (self.out / "loqsmith" / "ops.py").write_text("evil")
        (self.out / "run_cli.py").unlink()
        (self.out / "loqsmith" / "new.py").write_text("evil")
        self.assertEqual(sorted(bp.differences(self.out)), [
            "changed: loqsmith/ops.py", "extra: loqsmith/new.py", "missing: run_cli.py"])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(bp.main(["--verify", str(self.out)]), 1)

    def test_manifest_and_notices_name_every_component(self):
        self.build()
        data = json.loads((self.out / "package.json").read_text(encoding="utf-8"))
        text = (self.out / "licenses" / "THIRD-PARTY.txt").read_text(encoding="utf-8")
        for p in self.pins:
            self.assertIn({"name": p.name, "version": p.version, "url": p.url,
                           "sha256": p.sha256, "license": p.license}, data["components"])
            for address in (p.url, *p.sources):
                self.assertIn(address, text)
        self.assertNotIn(str(Path.home()), json.dumps(data))     # nothing personal

    def test_the_source_code_of_qt_is_that_of_the_version_in_the_package(self):
        """A link to a page with every version is not enough: the GPL asks for this one's."""
        gpl = [p for p in bp.PINS if "GPL" in p.license]
        self.assertEqual([p.name for p in gpl], ["PySide6-Essentials", "shiboken6"])
        for p in gpl:
            for source in p.sources:
                self.assertRegex(source, rf"^https://download\.qt\.io/.+-src-{re.escape(p.version)}"
                                         r"\.tar\.xz$")
        # Qt itself is in there as well, not only what makes it usable from Python
        self.assertTrue([s for s in gpl[0].sources if "/qt-everywhere-src-" in s])


class TestPackageCheck(unittest.TestCase):
    def test_foreign_libraries(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "LOQsmith"
            inside, windows = root / "qt" / "a.dll", Path(tmp) / "Windows" / "b.dll"
            lookalike = Path(tmp) / "LOQsmith-old" / "a.dll"
            self.assertEqual(package_check.foreign(
                [str(inside), str(windows), str(lookalike)], str(root), str(windows.parent)),
                [str(lookalike)])

    def test_cpp_libraries_must_come_from_the_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, windows = Path(tmp) / "LOQsmith", Path(tmp) / "Windows"
            theirs = str(windows / "System32" / "MSVCP140_1.dll")
            self.assertEqual(package_check.foreign(
                [theirs, str(windows / "System32" / "ucrtbase.dll"),
                 str(root / "qt" / "msvcp140_1.dll")], str(root), str(windows)), [theirs])

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_lists_this_python(self):
        names = [Path(p).name.lower() for p in package_check.loaded_libraries()]
        self.assertIn("kernel32.dll", names)

    def test_covers_everything_the_installer_checks(self):
        text = (ROOT / "scripts" / "install_service.ps1").read_text(encoding="utf-8")
        wanted = {n.strip() for line in re.findall(r'"import ([\w., ]+); ', text)
                  for n in line.split(",")} - {"os", "sys"}
        self.assertGreater(len(wanted), 15)
        self.assertEqual(wanted, set(installer.SERVICE_PARTS))


class TestStartFiles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "Program Files" / "LOQsmith"
        self.root.mkdir(parents=True)

    def test_source_folder(self):
        self.assertIsNone(package.start_file())
        self.assertEqual(package.app_arguments(), "-m loqsmith.gui")
        self.assertIn("install_service.ps1", package.install_steps())

    def test_package(self):
        (self.root / "run_app.py").write_text("")
        self.assertEqual(package.app_arguments(self.root), f'-I "{self.root / "run_app.py"}"')
        self.assertNotIn("install_service.ps1", package.install_steps(self.root))
        self.assertIn("installer", package.install_steps(self.root))

    def test_only_the_app_adds_qt(self):
        app = (ROOT / "package_bin" / "run_app.py").read_text(encoding="utf-8")
        self.assertIn('os.path.join(HERE, "qt")', app)
        for other in (ROOT / "package_bin" / "run_cli.py", ROOT / "package_bin" / "run_setup.py",
                      ROOT / "service_bin" / "run_service.py"):
            self.assertNotIn('"qt"', other.read_text(encoding="utf-8"))

    def test_command_runs_isolated(self):
        self.assertIn('runtime\\python.exe" -I ',
                      (ROOT / "package_bin" / "loqsmith.cmd").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
