# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Build a self-contained LOQsmith folder that runs on a PC without Python.

    python scripts\\build_package.py --list        what would be downloaded, and from where
    python scripts\\build_package.py --download    fetch what is missing, then build
    python scripts\\build_package.py               build from files already downloaded
    python scripts\\build_package.py --verify DIR  compare a package with its file list

The result, <work folder>\\LOQsmith-<version>:

    runtime\\         Python with pywin32: used by the service and the app
    qt\\              PySide6, only what the app uses. run_app.py adds it to the import path,
                     so the service (SYSTEM) never sees it
    loqsmith\\        LOQsmith itself, as readable .py files
    tools\\           PresentMon, for the FPS counter
    licenses\\        licences and notices of everything above
    run_service.py, run_app.py, run_cli.py, run_setup.py, loqsmith.cmd, loqsmith.ico
    package.json     what went in, and the SHA-256 of every file

Why it can be trusted: each download is one exact release, pinned below by size and SHA-256
and refused if either differs, whether it was just downloaded or was already there. Nothing
from a download is run before that check. Needs no administrator rights, installs nothing
and touches no hardware.

To update a component, change its pin: take the hash from the publisher's own listing
(python.org's index-windows.json, pypi.org), never from the file you just downloaded.

The work folder is LOQsmith-build in your user folder by default, not in the repository,
which may be synced to a cloud drive.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import build_runtime  # noqa: E402
from loqsmith import __version__, framerate, package  # noqa: E402
from loqsmith.package import MANIFEST, differences, file_list, sha256_of  # noqa: E402

WORK = Path.home() / "LOQsmith-build"


@dataclass(frozen=True)
class Pin:
    name: str
    version: str
    url: str
    size: int
    sha256: str
    license: str
    sources: tuple[str, ...]        # where the source code is

    @property
    def file(self) -> str:
        return self.url.rsplit("/", 1)[1]


_PYPI = "https://files.pythonhosted.org/packages/"
# Qt and PySide6 are under the GPL, which asks for the source code of exactly these versions.
# With a new version, change these too and look whether they are really there.
_QT = "https://download.qt.io/official_releases/"
_PYSIDE_SOURCE = (_QT + "QtForPython/pyside6/PySide6-6.12.1-src/"
                  "pyside-setup-everywhere-src-6.12.1.tar.xz")
_QT_SOURCE = _QT + "qt/6.12/6.12.1/single/qt-everywhere-src-6.12.1.tar.xz"
PINS = (
    Pin("Python", "3.14.11",
        "https://www.python.org/ftp/python/3.14.11/python-3.14.11-amd64.zip",
        33_331_552, "3cc72b5a42e613a1927f9fcf8c595760164fb488ec86db37bda4d6c6f0e75d6e",
        "PSF-2.0", ("https://www.python.org/downloads/source/",)),
    Pin("pywin32", "312",
        _PYPI + "21/82/3bf86d2e2808902013132e1ce905a7da0da53790f3836c64bf44d55e24f3/"
        "pywin32-312-cp314-cp314-win_amd64.whl",
        7_024_157, "a4dd3a848290ef724347b19f301045831d8e802fa4464f491b98b1e0a081432e",
        "PSF", ("https://github.com/mhammond/pywin32",)),
    Pin("PySide6-Essentials", "6.12.1",
        _PYPI + "6f/f0/8db372b4730d9a847edd7c1007f23a468e5ee529a322a2e7d26fc788186f/"
        "pyside6_essentials-6.12.1-cp310-abi3-win_amd64.whl",
        81_906_382, "b5b31abbf2d5c64e8b756d81b198744ef62b0a3c47f0e33ca87523fdd369a9ea",
        "GPL-3.0-only (also offered under LGPL-3.0-only)", (_PYSIDE_SOURCE, _QT_SOURCE)),
    Pin("shiboken6", "6.12.1",
        _PYPI + "d7/6e/afda9ab9c5a148af65ac154815b1a857407e35c3b9a629bf08bceb308ff2/"
        "shiboken6-6.12.1-cp310-abi3-win_amd64.whl",
        1_284_082, "2f1946526681a6b18c5cb9bc3dd40c30d1eb1e074d5ae092ab05ecdd9b50b8ff",
        "GPL-3.0-only (also offered under LGPL-3.0-only)", (_PYSIDE_SOURCE,)),
    # version, address and hash stay in one place: the module that checks and runs it
    Pin("PresentMon", framerate.VERSION, framerate.URL, framerate.SIZE, framerate.SHA256,
        "MIT", ("https://github.com/GameTechDev/PresentMon",)),
)

# The Qt parts the app loads (measured; package_check.py fails if one is missing).
QT_FILES = frozenset("PySide6/" + f for f in (
    "__init__.py", "_config.py", "_git_pyside_version.py",
    "QtCore.pyd", "QtGui.pyd", "QtNetwork.pyd", "QtWidgets.pyd", "pyside6.abi3.dll",
    "Qt6Core.dll", "Qt6Gui.dll", "Qt6Network.dll", "Qt6Widgets.dll",
    "msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "vcruntime140.dll",
    "vcruntime140_1.dll",
    "plugins/platforms/qwindows.dll",            # drawing on Windows
    "plugins/styles/qmodernwindowsstyle.dll",    # Windows 11 look
    "plugins/imageformats/qico.dll",             # logos that Riot and GOG keep
    "plugins/imageformats/qjpeg.dll",            # pictures of Steam's games without a logo
))
SHIBOKEN_FILES = frozenset("shiboken6/" + f for f in (
    "__init__.py", "_config.py", "_git_shiboken_module_version.py", "Shiboken.pyd",
    "shiboken6.abi3.dll", "msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll"))
PYWIN32_SKIP = build_runtime.SKIP_PACKAGE_TOP | {"adodbapi", "isapi"}

PRESENTMON_LICENSE = """Copyright (C) 2017-2024 Intel Corporation

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"),
to deal in the Software without restriction, including without limitation
the rights to use, copy, modify, merge, publish, distribute, sublicense,
and/or sell copies of the Software, and to permit persons to whom
the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included
in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS
OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.  IN NO EVENT SHALL
THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES
OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE,
ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE
OR OTHER DEALINGS IN THE SOFTWARE.
"""


# ---- downloads ---------------------------------------------------------------------------

def problem(pin: Pin, path: Path) -> str | None:
    """Why this file cannot be used as the pinned release; None if it can."""
    if not path.is_file():
        return "not downloaded yet"
    size = path.stat().st_size
    if size != pin.size:
        return f"wrong size ({size:,} bytes, expected {pin.size:,})"
    got = sha256_of(path)
    return None if got == pin.sha256 else f"wrong SHA-256 ({got})"


def fetch(pin: Pin, folder: Path, opener=urllib.request.urlopen) -> Path:
    """Download one pinned release. It gets its real name only after it passed the check."""
    folder.mkdir(parents=True, exist_ok=True)
    target, part = folder / pin.file, folder / (pin.file + ".part")
    request = urllib.request.Request(pin.url, headers={"User-Agent": "python-urllib"})
    try:
        with opener(request, timeout=60) as answer, part.open("wb") as out:
            if urllib.parse.urlsplit(answer.geturl()).scheme != "https":
                raise SystemExit(f"{pin.name}: redirected to an address without https")
            left = pin.size + 1                      # one byte more shows it is too long
            while left and (block := answer.read(min(1 << 20, left))):
                out.write(block)
                left -= len(block)
        why = problem(pin, part)
        if why:
            raise SystemExit(f"{pin.name}: the download is not the pinned release: {why}")
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)
    return target


def collect(pins, folder: Path, download: bool, say=print) -> dict[str, Path]:
    """Every pinned file, checked. Without `download`, missing files are an error."""
    missing = [(p, why) for p in pins if (why := problem(p, folder / p.file))]
    if missing and not download:
        raise SystemExit("Missing in " + str(folder) + ":\n" + "\n".join(
            f"  {p.file}: {why}" for p, why in missing) + "\nAdd --download to fetch them.")
    for p, _ in missing:
        say(f"Downloading {p.name} {p.version} ({p.size / 1e6:.1f} MB)")
        fetch(p, folder)
    return {p.name: folder / p.file for p in pins}


def show(pins, folder: Path) -> None:
    for p in pins:
        why = problem(p, folder / p.file)
        print(f"{p.name} {p.version}, {p.size / 1e6:.1f} MB, {why or 'downloaded, verified'}\n"
              f"  {p.url}\n  SHA-256 {p.sha256}")


# ---- what goes where ---------------------------------------------------------------------

def place_python(name: str) -> str | None:
    """Same selection as the service's Python today (scripts/build_runtime.py), without the
    test helpers and tkinter's libraries."""
    parts = name.split("/")
    if len(parts) == 1:
        return None if name.startswith("__") else f"runtime/{name}"
    if parts[0] == "DLLs":
        skip = parts[1].lower().startswith(("_test", "_ctypes_test", "_tkinter", "tcl", "tk",
                                            "xxlimited", "py.ico", "pyc.ico", "pyd.ico"))
        return None if skip or len(parts) != 2 else f"runtime/{name}"
    if parts[0] == "Lib" and parts[1] not in build_runtime.SKIP_LIB:
        return f"runtime/{name}"
    return None


def _wheel_notice(name: str, package: str) -> str | None:
    """Licences and bills of materials (they name the third-party code inside Qt)."""
    parts = name.split("/")
    if parts[0].endswith(".dist-info") and len(parts) > 2 and (
            parts[1] == "licenses" or (parts[1] == "sboms" and name.endswith(".spdx"))):
        return f"licenses/{package}/" + "/".join(parts[2:])
    return None


def place_pywin32(name: str) -> str | None:
    parts = name.split("/")
    if parts[0].endswith(".dist-info"):
        return _wheel_notice(name, "pywin32")
    if (parts[0].endswith(".data") or parts[0].lower() in PYWIN32_SKIP
            or PurePosixPath(name).suffix.lower() in build_runtime.SKIP_SUFFIXES
            or {"test", "tests", "demos", "Demos"} & set(parts[:-1])):
        return None
    return f"runtime/Lib/site-packages/{name}"


def place_pyside(name: str) -> str | None:
    return f"qt/{name}" if name in QT_FILES else _wheel_notice(name, "PySide6")


def place_shiboken(name: str) -> str | None:
    return f"qt/{name}" if name in SHIBOKEN_FILES else _wheel_notice(name, "shiboken6")


def unpack(archive: Path, out: Path, place) -> int:
    """Copy the files `place` picks (it returns the new path, or None to leave one out)."""
    count = 0
    with zipfile.ZipFile(archive) as z:
        for item in z.infolist():
            name = item.filename
            if item.is_dir() or "__pycache__" in name.split("/"):
                continue
            if "\\" in name or ":" in name or name.startswith("/") or ".." in name.split("/"):
                raise SystemExit(f"{archive.name}: unexpected file name {name!r}")
            to = place(name)
            if to is None:
                continue
            target = out / to
            if target.exists():
                raise SystemExit(f"{archive.name}: {to} would be written twice")
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(item) as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            count += 1
    if not count:
        raise SystemExit(f"{archive.name}: nothing usable inside")
    return count


def copy_text(src: Path, dst: Path, newline: bytes = b"\n") -> None:
    """Copy one of our files with fixed line endings, so Git's settings change nothing."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(src.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", newline))


def copy_own_files(repo: Path, out: Path) -> None:
    for f in sorted((repo / "loqsmith").rglob("*.py")):
        copy_text(f, out / f.relative_to(repo))
    copy_text(repo / "service_bin" / "run_service.py", out / "run_service.py")
    for name in ("run_app.py", "run_cli.py", "run_setup.py"):
        copy_text(repo / "package_bin" / name, out / name)
    copy_text(repo / "package_bin" / "loqsmith.cmd", out / "loqsmith.cmd", b"\r\n")
    shutil.copyfile(repo / "package_bin" / "loqsmith.ico", out / "loqsmith.ico")
    copy_text(repo / "LICENSE", out / "LICENSE.txt", b"\r\n")


def notices(pins, version: str) -> str:
    lines = [f"LOQsmith {version} is free software under the GNU GPL, version 3 or later",
             "(LICENSE.txt). Source: https://github.com/pranjaltripathi684-wq/LOQsmith", "",
             "This package also contains these programs, unchanged but without the parts",
             "LOQsmith does not use:", ""]
    for p in pins:
        lines += [f"{p.name} {p.version}", f"  Licence: {p.license}",
                  *(f"  Source:  {address}" for address in p.sources), f"  From:    {p.url}", ""]
    lines += ["Python's licence is runtime\\LICENSE.txt. PySide6, shiboken6 and Qt are used under",
              "the GPL, version 3 (LICENSE.txt). The .spdx files in this folder list the parts",
              "they are made of. The other licences are in the folders here.", ""]
    return "\r\n".join(lines)


# ---- the package -------------------------------------------------------------------------

def work_folder(text: str) -> Path:
    """For --work. Never relative: the programs that get this path run in other folders."""
    return Path(text).absolute()


def read_manifest(folder: Path) -> dict:
    try:
        return package.read_manifest(folder)
    except ValueError as e:
        raise SystemExit(str(e)) from e


def run_packaged(folder: Path, *args: str) -> None:
    """Run the package's own Python; stop with its output if it reports a failure."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "QT_"))}
    done = subprocess.run([str(folder / "runtime" / "python.exe"), "-I", "-B", *args],
                          cwd=folder, env=env, capture_output=True, text=True, timeout=300,
                          errors="replace")
    if done.returncode:
        raise SystemExit(f"The package failed: {' '.join(args)}\n{done.stdout}{done.stderr}")


def compile_all(folder: Path, run=run_packaged,
                parts=("runtime/Lib", "qt", "loqsmith")) -> None:
    """Prepare the .pyc files now: Program Files is read-only for the app, which would
    otherwise compile everything at every start. "checked-hash" makes Python compare each one
    with its .py file, so an edited .py is never ignored."""
    run(folder, "-m", "compileall", "-q", "-j", "0", "--invalidation-mode", "checked-hash",
        "-s", str(folder), "-p", "LOQsmith", *[str(folder / part) for part in parts])


def check(folder: Path, run=run_packaged) -> None:
    script = str(ROOT / "scripts" / "package_check.py")
    run(folder, script, str(folder), "service")
    run(folder, script, str(folder), "app")
    run(folder, str(folder / "run_cli.py"), "--help")


def build(files: dict[str, Path], out: Path, repo: Path = ROOT, pins=PINS,
          version: str = __version__, run=run_packaged, replace: bool = False) -> dict:
    if out.exists():
        if not replace:
            raise SystemExit(f"{out} already exists. Add --replace to build it again.")
        read_manifest(out)                       # only ever replace a package of ours
    stage = out.with_name(out.name + ".building")
    if stage.exists():
        raise SystemExit(f"{stage} is left over from a build that was stopped. "
                         "Delete that folder and try again.")
    stage.mkdir(parents=True)
    try:
        unpack(files["Python"], stage, place_python)
        unpack(files["pywin32"], stage, place_pywin32)
        build_runtime.empty_com_cache(stage / "runtime" / "Lib" / "site-packages")
        unpack(files["PySide6-Essentials"], stage, place_pyside)
        unpack(files["shiboken6"], stage, place_shiboken)
        absent = [n for n in sorted(QT_FILES | SHIBOKEN_FILES) if not (stage / "qt" / n).is_file()]
        if absent:
            raise SystemExit("not in the PySide6 packages any more: " + ", ".join(absent))
        (stage / "tools").mkdir()
        shutil.copyfile(files["PresentMon"], stage / "tools" / "PresentMon.exe")
        copy_own_files(repo, stage)
        copy_licenses = stage / "licenses"
        (copy_licenses / "PresentMon").mkdir(parents=True)
        (copy_licenses / "PresentMon" / "LICENSE.txt").write_bytes(
            PRESENTMON_LICENSE.replace("\n", "\r\n").encode())
        (copy_licenses / "THIRD-PARTY.txt").write_bytes(notices(pins, version).encode())
        compile_all(stage, run)
        info = {"what": package.MARK, "version": version,
                "components": [{"name": p.name, "version": p.version, "url": p.url,
                                "sha256": p.sha256, "license": p.license} for p in pins],
                "files": file_list(stage)}
        (stage / MANIFEST).write_text(json.dumps(info, indent=1), encoding="utf-8", newline="\n")
        check(stage, run)
        left = differences(stage)
        if left:
            raise SystemExit("the check changed the package: " + ", ".join(left[:5]))
        if out.exists():
            shutil.rmtree(out)
        stage.rename(out)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    return info


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Build a self-contained LOQsmith folder.")
    ap.add_argument("--list", action="store_true", help="show the downloads and stop")
    ap.add_argument("--download", action="store_true", help="fetch missing files, then build")
    ap.add_argument("--replace", action="store_true", help="replace an earlier build")
    ap.add_argument("--verify", type=Path, metavar="DIR", help="check a finished package")
    ap.add_argument("--work", type=work_folder, default=WORK,
                    help=f"work folder (default: {WORK})")
    args = ap.parse_args(argv)
    downloads = args.work / "downloads"
    if args.verify:
        read_manifest(args.verify)
        wrong = differences(args.verify)
        print("\n".join(wrong) or f"{args.verify}: every file matches {MANIFEST}")
        return 1 if wrong else 0
    if args.list:
        show(PINS, downloads)
        return 0
    files = collect(PINS, downloads, args.download)
    out = args.work / f"LOQsmith-{__version__}"
    info = build(files, out, replace=args.replace)
    size = sum((out / n).stat().st_size for n in info["files"])
    print(f"Built and checked: {out}\n{len(info['files'])} files, {size / 1e6:.0f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
