# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Prepare a release on GitHub as a draft: only people who may change the repository see it.

    python scripts/draft_release.py FOLDER --commit SHA           (GitHub does this)
    python scripts/draft_release.py FOLDER --commit SHA --show    print the text, ask nobody

FOLDER holds the setup program and its .sha256 file, as scripts/build_installer.py made them.
.github/workflows/build.yml runs this for the newest commit on main, once every test and the
trial of that very setup program have passed.

A version without a release gets a draft, with the text taken from its commit message. If it
has a draft, only the files are replaced: the owner may have edited the text. A version that
is published already is left alone. Publishing is the owner's decision, made by hand on
GitHub; nothing here can do it.
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import build_package  # noqa: E402
from loqsmith import __version__, machine  # noqa: E402
from loqsmith.package import sha256_of  # noqa: E402

HOME = "https://github.com/pranjaltripathi684-wq/LOQsmith"
TRAILER = re.compile(r"^(Co-Authored-By|Signed-off-by): ", re.I)


def files_of(folder: Path, version: str) -> list[str]:
    """The two files of this version, if the setup program matches its checksum."""
    setup = folder / f"LOQsmith-Setup-{version}.exe"
    checksum = folder / f"{setup.name}.sha256"
    for file in (setup, checksum):
        if not file.is_file():
            raise SystemExit(f"{file} is missing")
    if checksum.read_text(encoding="ascii").split() != [sha256_of(setup), f"*{setup.name}"]:
        raise SystemExit(f"{setup.name} does not match its checksum in {checksum.name}")
    return [str(setup), str(checksum)]


def unwrapped(text: str) -> str:
    """One line for each paragraph or list item: GitHub shows every line break in the text of a
    release, and commit messages have them in the middle of sentences."""
    lines: list[str] = []
    for line in text.splitlines():
        if line.strip() and lines and lines[-1] and not line.startswith("- "):
            lines[-1] += " " + line.strip()
        else:
            lines.append(line.strip())
    return "\n".join(lines)


def what_is_new(version: str, run) -> str:
    """From the commit "LOQsmith v<version>: <what is new>". That can say 0.12 for 0.12.0."""
    done = run(["git", "log", "--format=%B%x00"], cwd=ROOT, capture_output=True, text=True,
               encoding="utf-8", errors="replace")
    if done.returncode:
        raise SystemExit(f"git log failed: {done.stderr.strip()}")
    names = "|".join(re.escape(n) for n in {version, version.removesuffix(".0")})
    for message in done.stdout.split("\0"):
        title, _, body = message.strip().partition("\n")
        found = re.fullmatch(rf"LOQsmith v(?:{names}): (.+)", title)
        if found:
            text = "\n".join(line for line in body.splitlines() if not TRAILER.match(line))
            return (f"## New in {version}\n\n{found[1][0].upper()}{found[1][1:]}\n\n"
                    f"{unwrapped(text.strip())}\n\n")
    return ""


def source_code() -> str:
    """Where to get the source code of what is in the setup program under the GPL. That licence
    wants this next to the download."""
    addresses = dict.fromkeys(address for pin in build_package.PINS if "GPL" in pin.license
                              for address in pin.sources)
    return "\n".join(f"- [{address.rsplit('/', 1)[1]}]({address})" for address in addresses)


def notes(version: str, run) -> str:
    setup = f"LOQsmith-Setup-{version}.exe"
    laptops = "; ".join(f"type {kind} with BIOS {' or '.join(sorted(versions))}"
                        for kind, versions in sorted(machine.TESTED.items()))
    return f"""LOQsmith controls a Lenovo LOQ laptop without Lenovo Vantage: power modes, power limits, fans, battery charging, keyboard light and refresh rate. It is free and open source, needs no account, and writes down every change it makes. [See what it can do]({HOME}#readme)

{what_is_new(version, run)}## Installing

1. Download `{setup}` below and run it. It also updates an older LOQsmith.
2. It is not signed, so Windows may say that it does not know it. If you trust it, choose "More info" and "Run anyway".
3. Windows asks for administrator rights once, for LOQsmith's background service.

LOQsmith changes settings only on Lenovo laptops it was tested on: {laptops}. On any other it only shows them.

To check the download, save the `.sha256` file next to it and run this in PowerShell. It has to say `True`:

```powershell
(Get-FileHash .\\{setup}).Hash -eq (Get-Content .\\{setup}.sha256).Split()[0]
```

## Source code

LOQsmith's own is attached below. The setup program also contains parts of Qt and PySide6, which are under the GPL as well. This is their source code:

{source_code()}

The other programs in it, and all licences, are listed in the installed `licenses` folder.
"""


def gh(run, *command: str) -> str:
    done = run(["gh", "release", *command], capture_output=True, text=True, encoding="utf-8",
               errors="replace")
    if done.returncode:
        raise SystemExit(f"gh release {command[0]} failed: {done.stderr.strip()}")
    return done.stdout


def main(argv=None, version: str = __version__, run=subprocess.run) -> None:
    ap = argparse.ArgumentParser(description="Prepare a draft release on GitHub.")
    ap.add_argument("folder", type=Path, help="where the setup program and its checksum are")
    ap.add_argument("--commit", required=True, help="the commit they were built from")
    ap.add_argument("--show", action="store_true", help="only print the text of the release")
    args = ap.parse_args(argv)
    files, tag = files_of(args.folder, version), f"v{version}"
    if args.show:
        print(notes(version, run))
        return
    releases = [r for r in json.loads(gh(run, "list", "--limit", "1000", "--json",
                                         "tagName,isDraft")) if r["tagName"] == tag]
    if any(not r["isDraft"] for r in releases):
        print(f"{tag} is already published, so there is nothing to prepare. The next release "
              "needs a new version number.")
    elif releases:
        gh(run, "upload", tag, *files, "--clobber")
        print("The draft has the new files: " + gh(run, "edit", tag, "--target", args.commit))
    else:
        print("New draft: " + gh(run, "create", tag, *files, "--draft", "--target", args.commit,
                                 "--title", f"LOQsmith {version}", "--notes", notes(version, run)))


if __name__ == "__main__":
    main()
