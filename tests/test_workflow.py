# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""The safety rules of the automatic builds (.github/workflows), and what they share with the
scripts. People will install what GitHub builds here, and its service runs as SYSTEM. So nobody
but us may decide what goes into it.

The files are read as text: no YAML library is needed for these tests.
"""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import build_package  # noqa: E402

WORKFLOWS = ROOT / ".github" / "workflows"


class TestWorkflow(unittest.TestCase):
    def setUp(self):
        self.text = (WORKFLOWS / "build.yml").read_text(encoding="utf-8")
        head, _, jobs = self.text.partition("\njobs:\n")
        self.head = head
        parts = re.split(r"^  (\w+):\n", jobs, flags=re.M)[1:]
        self.jobs = dict(zip(parts[::2], parts[1::2]))
        self.commands = re.findall(r"^ +(?:- )?run: (.*)$", self.text, re.M)

    def test_it_is_the_only_one(self):
        # these rules are only checked for this one
        self.assertEqual([p.name for p in WORKFLOWS.iterdir()], ["build.yml"])
        self.assertEqual(list(self.jobs), ["tests", "setup", "draft"])

    def test_only_githubs_own_actions_each_pinned_to_one_commit(self):
        uses = re.findall(r"uses: *(.*)", self.text)
        self.assertGreaterEqual(len(uses), 6)
        pins = {}
        for action in uses:
            self.assertRegex(action, r"^actions/[a-z-]+(/[a-z]+)?@[0-9a-f]{40} +# v\d+\.\d+\.\d+$")
            path, pin = action.split("@")
            pins.setdefault(path.split("/")[1], set()).add(pin)
        self.assertEqual([name for name, found in pins.items() if len(found) > 1], [],
                         "two versions of one")

    def test_only_the_last_job_may_change_anything_on_github(self):
        self.assertIn("\npermissions:\n  contents: read\n", self.head)
        self.assertEqual(self.text.count("permissions:"), 2)
        self.assertEqual(len(re.findall(r": write(?!-only)", self.text)), 1)
        draft = self.jobs["draft"]
        self.assertIn("    permissions:\n      contents: write\n", draft)
        self.assertIn("needs: [tests, setup]", draft)
        self.assertIn("if: github.ref == 'refs/heads/main' && github.event_name != 'pull_request'",
                      draft)
        # and it runs nothing but our own script, with nothing installed
        self.assertEqual(re.findall(r"run: (.*)", draft),
                         ['python3 scripts/draft_release.py out --commit "$GITHUB_SHA"'])
        self.assertEqual(self.text.count("github.token"), 1)
        self.assertIn("github.token", draft)
        self.assertNotIn("secrets.", self.text)

    def test_strangers_cannot_start_it_with_our_rights(self):
        events = re.search(r"^on:\n((?:  .*\n)+)", self.head, re.M)[1]
        self.assertEqual(re.findall(r"^  (\w+):", events, re.M),
                         ["push", "pull_request", "workflow_dispatch"])
        self.assertIn("    branches: [main]\n", events)

    def test_no_text_from_outside_in_commands(self):
        # a branch or commit message could contain commands of its own
        for command in self.commands:
            self.assertNotIn("${{", command)
        self.assertEqual(sorted(set(re.findall(r"\$\{\{ *(.*?) *\}\}", self.text))),
                         ["github.ref", "github.repository", "github.run_id", "github.token"])

    def test_the_token_is_not_left_on_the_disk(self):
        self.assertEqual(self.text.count("actions/checkout@"),
                         self.text.count("persist-credentials: false"))

    def test_nothing_runs_for_hours_or_hides_a_failure(self):
        for name, job in self.jobs.items():
            self.assertLessEqual(int(re.search(r"timeout-minutes: (\d+)", job)[1]), 45, name)
        self.assertNotIn("continue-on-error", self.text)
        # PowerShell only reports how the last command of a step ended: so one for each step
        self.assertEqual(self.text.count("run:"), len(self.commands))
        for command in self.commands:
            self.assertNotRegex(command, r"^[|>]|&&|\|\||;")

    def test_a_log_with_strange_characters_does_not_hide_the_failure(self):
        # Python cannot print every character into GitHub's log on Windows unless told so
        self.assertIn("    env:\n      PYTHONIOENCODING: utf-8\n", self.jobs["setup"])

    def test_the_draft_gets_the_files_of_its_own_run_or_stops(self):
        # They wait in this repository's own cache. Room for artifacts is shared by all private
        # repositories of the account, and others had filled it at the first run (23 Dec 2026).
        self.assertNotIn("-artifact@", self.text)
        options = r"uses: actions/cache/%s@.*\n {8}with:\n((?: {10}.*\n)+)"
        saved = re.search(options % "save", self.jobs["setup"])[1]
        restored = re.search(options % "restore", self.jobs["draft"])[1]
        # GitHub only warns when it cannot save them, so the draft has to notice
        stop = "          fail-on-cache-miss: true\n"
        self.assertIn(stop, restored)
        # it finds them only if everything else is the same in both places
        self.assertEqual(restored.replace(stop, ""), saved)
        self.assertIn("          key: setup-${{ github.run_id }}\n", saved)
        self.assertIn("          enableCrossOsArchive: true\n", saved)      # Windows to Linux
        for file in ("LOQsmith-Setup-*.exe", "LOQsmith-Setup-*.exe.sha256"):
            self.assertIn(f"            out/{file}\n", saved)

    def test_no_other_job_can_put_a_file_there_first(self):
        # what is saved first under a name stays
        self.assertIn("\ncache-mode: none\n", self.head)
        self.assertEqual(self.text.count("cache-mode:"), 3)
        self.assertIn("    cache-mode: write-only\n", self.jobs["setup"])
        self.assertIn("    cache-mode: read\n", self.jobs["draft"])

    def test_every_script_and_option_exists(self):
        scripts = [c for c in self.commands if "scripts/" in c]
        self.assertEqual([re.search(r"scripts/(\w+)\.py", c)[1] for c in scripts],
                         ["build_installer", "rehearse_installer", "try_installer", "draft_release"])
        for command in scripts:
            source = (ROOT / re.search(r"scripts/\w+\.py", command)[0]).read_text(encoding="utf-8")
            for option in re.findall(r"--[\w-]+", command):
                self.assertIn(f'"{option}"', source, command)
        self.assertIn("--trial", scripts[2])

    def test_the_setup_program_is_tried_before_it_is_kept(self):
        job = self.jobs["setup"]
        order = [job.index(x) for x in ("build_installer.py", "rehearse_installer.py",
                                        "try_installer.py", "actions/cache/save@")]
        self.assertEqual(order, sorted(order))


class TestLibraries(unittest.TestCase):
    def test_the_tests_use_the_libraries_that_are_shipped(self):
        text = (ROOT / "tests" / "requirements.txt").read_text(encoding="utf-8")
        lines = [line for line in text.splitlines() if line and not line.startswith("#")]
        self.assertEqual(lines, [f"{p.name}=={p.version} --hash=sha256:{p.sha256}"
                                 for p in build_package.PINS if p.file.endswith(".whl")])
        self.assertEqual(len(lines), 3)

    def test_nothing_is_installed_without_a_check(self):
        text = (WORKFLOWS / "build.yml").read_text(encoding="utf-8")
        installs = re.findall(r"pip install (.*)", text)
        self.assertEqual(len(installs), 2)
        for options in installs:
            # either compared with its hash, or one of the files that build_installer.py checked
            self.assertTrue(options.startswith(("--require-hashes ", "--no-index --find-links out")),
                            options)


if __name__ == "__main__":
    unittest.main()
