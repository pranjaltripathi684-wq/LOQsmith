# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Preparing a release (scripts/draft_release.py). A stand-in answers for git and for GitHub's
own command, gh, so nothing here reaches GitHub."""
import ast
import contextlib
import hashlib
import io
import json
import re
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import build_package  # noqa: E402
import draft_release  # noqa: E402
from loqsmith import machine  # noqa: E402

SHA = "0123456789abcdef0123456789abcdef01234567"
COMMITS = """fix: a typo
\0
LOQsmith v0.12.1: repairs

- Not this one.
\0
LOQsmith v0.12: builds itself

- A first thing, which is
  explained over two lines.
- A second thing.

Tried on the LOQ 15ARP9.

Co-Authored-By: Somebody <somebody@example.test>
\0
LOQsmith v0.1: the very first

- Nor this one.
\0"""


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.ran = []
        self.releases = []                      # what GitHub has: (tag, is it a draft?)
        self.fails = None                       # the gh command that does not work
        self.commits = COMMITS
        self.make_files()

    def make_files(self, version="0.12.0", content=b"the setup program", says=None):
        name = f"LOQsmith-Setup-{version}.exe"
        (self.folder / name).write_bytes(content)
        says = says or hashlib.sha256(content).hexdigest()
        (self.folder / f"{name}.sha256").write_text(f"{says} *{name}\n")

    def run_command(self, command, **_):
        self.ran.append(command)
        out, code = "", 0
        if command[0] == "git":
            out = self.commits
        elif command[2] == "list":
            out = json.dumps([{"tagName": t, "isDraft": d} for t, d in self.releases])
        if command[0] == "gh" and command[2] == self.fails:
            out, code = "", 1
        return types.SimpleNamespace(returncode=code, stdout=out, stderr="HTTP 503" if code else "")

    def draft(self, *options, version="0.12.0"):
        """Runs it; returns what it printed. SystemExit goes through."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            draft_release.main([str(self.folder), "--commit", SHA, *options], version=version,
                               run=self.run_command)
        return out.getvalue()

    @property
    def changes(self):
        """The gh commands that changed something."""
        return [c for c in self.ran if c[0] == "gh" and c[2] != "list"]


class TestDraft(Base):
    def test_a_new_version_becomes_a_draft(self):
        self.releases = [("v0.11.0", False), ("v0.12.1", True)]
        self.draft()
        self.assertEqual(len(self.changes), 1)
        command = self.changes[0]
        self.assertEqual(command[:4], ["gh", "release", "create", "v0.12.0"])
        self.assertIn("--draft", command)
        self.assertEqual(command[command.index("--target") + 1], SHA)
        self.assertEqual(command[command.index("--title") + 1], "LOQsmith 0.12.0")
        self.assertIn("A first thing", command[command.index("--notes") + 1])
        self.assertEqual({Path(c).name for c in command if c.startswith(str(self.folder))},
                         {"LOQsmith-Setup-0.12.0.exe", "LOQsmith-Setup-0.12.0.exe.sha256"})

    def test_a_draft_gets_the_new_files_and_keeps_the_owners_text(self):
        self.releases = [("v0.12.0", True)]
        self.draft()
        upload, edit = self.changes
        self.assertEqual(upload[:4], ["gh", "release", "upload", "v0.12.0"])
        self.assertIn("--clobber", upload)
        self.assertEqual(len([c for c in upload if c.startswith(str(self.folder))]), 2)
        self.assertEqual(edit, ["gh", "release", "edit", "v0.12.0", "--target", SHA])

    def test_a_published_version_is_never_touched(self):
        self.releases = [("v0.12.0", False)]
        self.assertIn("already published", self.draft())
        self.assertEqual(self.changes, [])

    def test_it_cannot_publish(self):
        for releases in ([], [("v0.12.0", True)], [("v0.12.0", False)]):
            self.ran, self.releases = [], releases
            self.draft()
            for command in self.changes:
                self.assertIn(command[2], ("create", "upload", "edit"))
                self.assertEqual(command[2] == "create", "--draft" in command)
                self.assertFalse([c for c in command if c.startswith(("--draft=", "--latest"))])
        source = Path(draft_release.__file__).read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"draft[\"']?\s*[=:]\s*(false|0)", source, re.I))

    def test_github_out_of_reach_is_not_taken_for_no_release(self):
        self.fails = "list"
        with self.assertRaisesRegex(SystemExit, "HTTP 503"):
            self.draft()
        self.assertEqual(self.changes, [])

    def test_a_failure_is_reported(self):
        self.fails = "create"
        with self.assertRaisesRegex(SystemExit, "HTTP 503"):
            self.draft()

    def test_it_runs_on_githubs_linux_machine(self):
        # which has Python 3.12, no Windows and nothing installed
        code = ("import sys; sys.path.insert(0, sys.argv[1])\n"
                "for name in ('winreg', 'pythoncom', 'pywintypes', 'win32api', 'win32com'):\n"
                "    sys.modules[name] = None\n"
                "import draft_release\n"
                "print(*[m.__file__ for m in sys.modules.values() if hasattr(m, '__file__')], sep='\\n')")
        done = subprocess.run([sys.executable, "-I", "-c", code, str(ROOT / "scripts")],
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        ours = [Path(f) for f in done.stdout.splitlines() if ROOT in Path(f).parents]
        self.assertEqual({f.name for f in ours},
                         {"draft_release.py", "__init__.py", "machine.py", "package.py",
                          # these know which versions of other people's programs are in there
                          "build_package.py", "build_runtime.py", "framerate.py", "integrity.py"})
        for file in ours:
            ast.parse(file.read_text(encoding="utf-8"), file.name, feature_version=(3, 12))

    def test_only_showing_it_asks_nobody(self):
        text = self.draft("--show")
        self.assertIn("A first thing", text)
        self.assertEqual([c[0] for c in self.ran], ["git"])


class TestFiles(Base):
    def refused(self, words):
        with self.assertRaisesRegex(SystemExit, words):
            self.draft()
        self.assertEqual(self.changes, [])

    def test_a_setup_program_that_does_not_match_its_checksum(self):
        self.make_files(says="0" * 64)
        self.refused("checksum")

    def test_the_files_of_another_version(self):
        for file in list(self.folder.iterdir()):
            file.unlink()
        self.make_files("0.11.0")
        self.refused("LOQsmith-Setup-0.12.0.exe")

    def test_no_checksum(self):
        (self.folder / "LOQsmith-Setup-0.12.0.exe.sha256").unlink()
        self.refused("sha256")


class TestNotes(Base):
    def notes(self, version="0.12.0"):
        return draft_release.notes(version, self.run_command)

    def test_come_from_the_commit_of_this_version(self):
        text = self.notes()
        # GitHub would show the line breaks of a commit message
        self.assertIn(
            "\n\n## New in 0.12.0\n\nBuilds itself\n\n"
            "- A first thing, which is explained over two lines.\n"
            "- A second thing.\n\nTried on the LOQ 15ARP9.\n\n## Installing\n", text)
        for other in ("Not this one", "Nor this one", "Co-Authored-By", "example.test", "typo"):
            self.assertNotIn(other, text)
        self.assertIn("Not this one", self.notes("0.12.1"))
        self.assertIn("Nor this one", self.notes("0.1.0"))

    def test_say_what_people_have_to_know_before_installing(self):
        text = self.notes()
        self.assertIn("LOQsmith-Setup-0.12.0.exe", text)
        self.assertIn("not signed", text)
        self.assertIn("Get-FileHash", text)
        for kind, versions in machine.TESTED.items():
            self.assertIn(kind, text)
            for bios in versions:
                self.assertIn(bios, text)

    def test_begin_by_saying_what_this_is(self):
        """The first release is the first thing that many people see of LOQsmith."""
        first, _, rest = self.notes().partition("\n\n")
        for words in ("LOQsmith", "Lenovo LOQ", "Vantage", "open source"):
            self.assertIn(words, first)
        self.assertIn("(https://github.com/pranjaltripathi684-wq/LOQsmith#readme)", first)
        self.assertTrue(rest.startswith("## "), rest[:80])

    def test_lead_to_the_source_code(self):
        """The GPL asks for it next to the download, and for exactly the versions in there."""
        text = self.notes()
        self.assertIn("## Source code", text)
        gpl = [p for p in build_package.PINS if "GPL" in p.license]
        self.assertEqual({p.name for p in gpl}, {"PySide6-Essentials", "shiboken6"})
        for pin in gpl:
            for source in pin.sources:
                self.assertIn(f"({source})", text)

    def test_a_version_without_a_commit_of_its_own(self):
        text = self.notes("0.13.0")
        self.assertNotIn("New in", text)
        self.assertNotIn("A first thing", text)
        self.assertIn("LOQsmith-Setup-0.13.0.exe", text)


if __name__ == "__main__":
    unittest.main()
