# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Rules for the files in the repository that no other test looks at: every code file names its
licence, and no link in the README or in docs leads nowhere."""
import re
import unittest
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
CODE = {".py", ".ps1", ".cmd", ".html", ".iss", ".yml"}
NOT_OURS = {".git", ".venv", "venv", "__pycache__", "logs", "design"}      # none is on GitHub


def ours(*suffixes: str):
    for file in sorted(ROOT.rglob("*")):
        if file.suffix in suffixes and not NOT_OURS & set(file.relative_to(ROOT).parts):
            yield file


class TestLicence(unittest.TestCase):
    def test_every_code_file_names_its_licence_and_author(self):
        """The files are read one by one: the licence tells people to look there."""
        files = list(ours(*CODE))
        self.assertGreater(len(files), 50)
        without = []
        for file in files:
            top = "".join(file.read_text(encoding="utf-8").splitlines(True)[:4])
            if not re.search(r"SPDX-License-Identifier: GPL-3\.0-or-later\n"
                             r".{0,5}Copyright \(C\) 2026 Pranjal Tripathi", top):
                without.append(file.relative_to(ROOT).as_posix())
        self.assertEqual(without, [])


class TestLinks(unittest.TestCase):
    @staticmethod
    def headings(file: Path) -> set[str]:
        """The names that GitHub gives to the headings of a page."""
        text = re.sub(r"(?ms)^```.*?^```", "", file.read_text(encoding="utf-8"))
        return {re.sub(r"[^\w\- ]", "", h.strip().lower()).replace(" ", "-")
                for h in re.findall(r"(?m)^#+ (.+)$", text)}

    def test_links_inside_the_repository_lead_somewhere(self):
        checked = 0
        for page in (f for f in ours(".md") if f.name != "CLAUDE.md"):      # that one stays here
            text = re.sub(r"(?ms)^```.*?^```", "", page.read_text(encoding="utf-8"))
            targets = re.findall(r"\]\(([^)\s]+)\)", text) + re.findall(r'src="([^"]+)"', text)
            for target in (t for t in targets if not re.match(r"[a-z]+:", t)):
                with self.subTest(page=page.name, target=target):
                    path, _, heading = unquote(target).partition("#")
                    file = page.parent / path if path else page
                    self.assertTrue(file.exists(), "there is no such file")
                    if heading:
                        self.assertIn(heading, self.headings(file))
                    checked += 1
        self.assertGreater(checked, 5)


if __name__ == "__main__":
    unittest.main()
