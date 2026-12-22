# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Building the setup program, and what its script shares with the Python code. Inno Setup is
not needed here: scripts/rehearse_installer.py tries the finished thing."""
import contextlib
import io
import re
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests"), str(ROOT / "scripts")]

import test_fans  # noqa: E402,F401 - stubs the Windows-only modules
import build_installer  # noqa: E402
import build_package  # noqa: E402
from loqsmith import installer, machine, package  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.ran = []


class TestScript(unittest.TestCase):
    """The setup script repeats a few names and numbers. They must stay the same."""

    def setUp(self):
        self.iss = build_installer.SCRIPT.read_text(encoding="utf-8")

    def test_names_and_codes(self):
        for text in (f'#define Task "{installer.TASK}"',
                     f"'{{app}}\\{installer.VERSIONS}\\{{#Version}}'",
                     f'"{{app}}\\{installer.VERSIONS}"', f'"{{app}}\\{installer.COMMAND}"',
                     f"DONE = {installer.OK};", f"DONE_WITH_NOTES = {installer.WARNING};",
                     f"FAILED_AND_UNDONE = {installer.FAILED};", f"'{machine.KEY}'",
                     "\\run_setup.py", "\\runtime\\python.exe", "'-I -B \"'",
                     '"{commonpf64}\\LOQsmith"', "{#StartMenu}\\LOQsmith.lnk",
                     "{#Startup}\\LOQsmith.lnk"):
            self.assertIn(text, self.iss)

    def test_understands_what_the_installer_prints(self):
        source = (ROOT / "loqsmith" / "installer.py").read_text(encoding="utf-8")
        for mark in ('careful(f"* {text}")', 'careful(f"! {line}")', 'say("= from here on'):
            self.assertIn(mark, source)
        for mark in ("'* '", "'! '", "'= '"):
            self.assertIn(f"Copy(S, 1, 2) = {mark}", self.iss)

    def test_every_option_it_passes_exists(self):
        for command, option in (("install", "--autostart"), ("uninstall", "--delete-data")):
            self.assertIn(f"'{command}'", self.iss)
            self.assertIn(f"' {option}'", self.iss)
            pc = types.SimpleNamespace(is_admin=lambda: False)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(installer.main([command, option], pc), installer.FAILED)

    def test_a_rehearsal_stays_away_from_the_real_places(self):
        rehearsal, real = re.search(r"#ifdef Rehearsal\n(.*?)#else\n(.*?)#endif", self.iss,
                                    re.S).groups()
        names = re.findall(r"#define (\w+)", real)
        self.assertEqual(re.findall(r"#define (\w+)", rehearsal), names)
        self.assertNotIn("{", rehearsal)
        self.assertNotIn(installer.TASK, rehearsal)
        # and nothing else in the script names those places directly
        rest = self.iss.replace(real, "")
        for place in ("{common", "{auto", "{user", "ProgramData", f'"{installer.TASK}"'):
            self.assertNotIn(place, rest)

    def test_only_files_loqsmith_made_are_deleted(self):
        section = self.iss.split("[UninstallDelete]")[1].split("[Code]")[0]
        names = re.findall(r'^Type: (\w+); Name: "(.*)"$', section, re.M)
        self.assertEqual(names, [("files", "{#StartMenu}\\LOQsmith.lnk"),
                                 ("files", "{#Startup}\\LOQsmith.lnk"),
                                 ("files", "{app}\\loqsmith.cmd"),
                                 ("filesandordirs", "{app}\\versions")])

    def test_no_line_the_preprocessor_would_misread(self):
        for line in self.iss.split("[Code]")[1].splitlines():
            self.assertFalse(line.lstrip().startswith("#"), line)
            self.assertFalse(line.endswith("\\"), line)


class TestWorkFolder(unittest.TestCase):
    def test_a_relative_path(self):
        # Inno Setup would look for it next to its script, and the package's Python inside it
        class Seen(Exception):
            pass

        def look(*args):
            raise Seen(args)
        out = Path.cwd() / "out"
        scripts = [build_installer, build_package]
        if sys.platform == "win32":
            import rehearse_installer
            scripts.append(rehearse_installer)
        for script in scripts:
            with self.subTest(script.__name__), \
                    mock.patch.object(build_installer, "compiler", look), \
                    mock.patch.object(build_package, "collect", look), \
                    self.assertRaises(Seen) as e:
                script.main(["--work", "out"])
            self.assertTrue({out, out / "downloads"} & set(e.exception.args[0][:2]),
                            e.exception.args)


class TestBuild(Base):
    def make_package(self) -> Path:
        folder = self.tmp / "package"
        (folder / "loqsmith").mkdir(parents=True, exist_ok=True)
        (folder / "loqsmith" / "a.py").write_text("x")
        (folder / package.MANIFEST).write_text("{}")
        return folder

    def compile(self, code=0, makes_it=True, **options):
        out = self.tmp / "LOQsmith-Setup-1.2.3.exe"

        def run(command, **_):
            self.ran.append(command)
            if makes_it:
                out.write_bytes(b"setup")
            return types.SimpleNamespace(returncode=code, stdout="line 12: ", stderr="oops")
        return build_installer.compile_setup(Path("ISCC.exe"), self.make_package(), "1.2.3", out,
                                             run=run, **options)

    def test_what_the_compiler_is_told(self):
        out = self.compile()
        command = self.ran[0]
        self.assertEqual(command[0], "ISCC.exe")
        self.assertIn("--define=Version=1.2.3", command)
        self.assertIn(f"--define=Package={self.tmp / 'package'}", command)
        self.assertIn(f"--output-dir={self.tmp}", command)
        self.assertIn("--output-filename=LOQsmith-Setup-1.2.3", command)
        self.assertEqual(command[-1], str(build_installer.SCRIPT))
        self.assertFalse(any("Rehearsal" in a for a in command))
        self.assertTrue(out.is_file())

    def test_only_throwaway_setups_are_left_uncompressed(self):
        self.compile()
        self.compile(compress=False)
        self.assertEqual(["--no-compression" in command for command in self.ran], [False, True])
        self.assertEqual(self.ran[1][-1], str(build_installer.SCRIPT))

    def test_a_failed_build_is_no_build(self):
        for code, makes_it in ((2, True), (0, False)):
            with self.subTest(code), self.assertRaises(SystemExit) as e:
                (self.tmp / "LOQsmith-Setup-1.2.3.exe").unlink(missing_ok=True)
                self.compile(code, makes_it)
            self.assertIn("line 12: oops", str(e.exception))

    def test_laptops(self):
        for kind, versions in machine.TESTED.items():
            for bios in versions:
                self.assertIn(f"|{kind}/{bios}|", build_installer.tested())
        self.assertEqual(build_installer.tested().upper(), build_installer.tested())

    def test_path_length(self):
        home = r"C:\Program Files\LOQsmith\versions\1.2.3-99" + "\\"
        fits = "a" * (259 - len(home))
        self.assertEqual(build_installer.too_long([fits, fits + "b"], "1.2.3"), [fits + "b"])

    def test_checksum_file(self):
        setup = self.tmp / "LOQsmith-Setup-1.2.3.exe"
        setup.write_bytes(b"abc")
        self.assertEqual(build_installer.write_checksum(setup).read_text(),
                         "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
                         " *LOQsmith-Setup-1.2.3.exe\n")


class TestCompiler(Base):
    def test_nothing_unchecked_is_run(self):
        run = self.ran.append
        with self.assertRaises(SystemExit) as e:
            build_installer.compiler(self.tmp, run=run)
        self.assertIn("not downloaded yet", str(e.exception))
        (self.tmp / "downloads").mkdir()
        (self.tmp / "downloads" / build_installer.INNO.file).write_bytes(
            b"x" * build_installer.INNO.size)
        with self.assertRaises(SystemExit) as e:
            build_installer.compiler(self.tmp, run=run)
        self.assertIn("wrong SHA-256", str(e.exception))
        self.assertEqual(self.ran, [])

    def test_unpacked_once_without_admin_rights(self):
        folder = self.tmp / f"inno-setup-{build_installer.INNO.version}"

        def run(command, **_):
            self.ran.append(command)
            folder.mkdir()
            (folder / "ISCC.exe").write_bytes(b"compiler")
        collect = build_installer.build_package.collect
        self.addCleanup(setattr, build_installer.build_package, "collect", collect)
        build_installer.build_package.collect = lambda pins, where, download: {
            pins[0].name: where / pins[0].file}
        for _ in range(2):
            self.assertEqual(build_installer.compiler(self.tmp, run=run), folder / "ISCC.exe")
        self.assertEqual(len(self.ran), 1)
        self.assertLessEqual({"/PORTABLE=1", "/CURRENTUSER", f"/DIR={folder}"}, set(self.ran[0]))


if __name__ == "__main__":
    unittest.main()
