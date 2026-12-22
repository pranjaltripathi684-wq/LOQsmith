# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Copy the Python runtime the LOQsmith service needs into a protected folder.

Run by scripts/install_service.ps1 (as administrator) with your normal Python:

    python -I scripts\\build_runtime.py "C:\\Program Files\\LOQsmith.new\\runtime"

Why: the service runs as SYSTEM, so it must never load code from a folder that a normal
program can change. Your own Python lives in %LOCALAPPDATA%, which any program running
as you can write to; whoever modifies it there would get their code run as SYSTEM at
the next boot. So the service gets its own copy inside Program Files, which only
administrators can change.

What is copied:
  * the interpreter: python.exe, pythonw.exe and the DLLs next to them
  * DLLs\\ (the standard library's compiled modules)
  * the standard library, minus parts the service never uses (tests, IDLE, tkinter,
    turtle demos, ensurepip) and minus site-packages
  * pywin32, the one third-party package the service needs (from its install record), with
    an empty cache of its own (see empty_com_cache)

PySide6 and every other package stay out. The tray app keeps using your own Python,
which is fine: it only ever runs with your own rights.

The copy is a snapshot. After updating Python or pywin32, run the installer again so
the service gets the update too.
"""
import importlib.metadata
import json
import pickle
import platform
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path, PurePath

# Top-level entries of Lib\ the service never needs. site-packages is rebuilt with
# only the packages below.
SKIP_LIB = {"site-packages", "test", "idlelib", "tkinter", "turtledemo", "ensurepip",
            "__pycache__"}
PACKAGES = ("pywin32",)
# Parts of pywin32 the service never uses: the Pythonwin IDE (MFC) and the help file.
SKIP_PACKAGE_TOP = {"pythonwin"}
SKIP_SUFFIXES = {".chm"}


def _no_pycache(_dir, names):
    return {n for n in names if n == "__pycache__"}


def copy_interpreter(src: Path, out: Path) -> None:
    for f in src.iterdir():                       # python.exe, pythonw.exe, DLLs, licence
        if f.is_file():
            shutil.copy2(f, out / f.name)
    if (src / "DLLs").is_dir():
        shutil.copytree(src / "DLLs", out / "DLLs", ignore=_no_pycache)
    (out / "Lib").mkdir()
    for item in (src / "Lib").iterdir():
        if item.name in SKIP_LIB:
            continue
        if item.is_dir():
            shutil.copytree(item, out / "Lib" / item.name, ignore=_no_pycache)
        else:
            shutil.copy2(item, out / "Lib" / item.name)


def copy_package(dist, out: Path) -> int:
    """Copy one installed distribution's files (as listed in its RECORD) into the new
    site-packages. Entries outside site-packages (..\\..\\Scripts) are skipped."""
    files = dist.files
    if not files:
        raise SystemExit(f"{dist.metadata['Name']}: install record missing; "
                         "run  pip install --force-reinstall pywin32  and try again")
    base = Path(dist.locate_file(""))
    site = out / "Lib" / "site-packages"
    count = 0
    for rel in files:
        parts = PurePath(str(rel)).parts
        if (not parts or parts[0] == ".." or parts[0].lower() in SKIP_PACKAGE_TOP
                or "__pycache__" in parts or PurePath(str(rel)).suffix.lower() in SKIP_SUFFIXES):
            continue
        source = base / str(rel)
        if not source.is_file():
            continue
        target = site.joinpath(*parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        count += 1
    if not count:
        raise SystemExit(f"{dist.metadata['Name']}: no files found to copy")
    return count


def empty_com_cache(site: Path) -> None:
    """Give pywin32 its cache of generated COM classes, empty, inside this protected folder.

    pywin32 reads that cache whenever win32com.client is imported, and it is a pickle:
    reading one can run any code. Without a gen_py folder next to its own files, pywin32
    looks in the temp folder instead. For the service that is C:\\Windows\\Temp, where every
    program may create files, so any of them could have got its code run as SYSTEM."""
    cache = site / "win32com" / "gen_py"
    cache.mkdir(parents=True)
    (cache / "__init__.py").write_bytes(
        b"# Empty on purpose: keeps pywin32's cache out of the temp folder, where any program\n"
        b"# could change it (see empty_com_cache in LOQsmith's scripts/build_runtime.py).\n")
    # what pywin32 writes itself when it knows no classes: its version number, then no entries
    (cache / "dicts.dat").write_bytes(pickle.dumps(1, 4) + pickle.dumps({}, 4))


def build(src: Path, out: Path, packages=PACKAGES,
          find=importlib.metadata.distribution) -> dict:
    if out.exists():
        raise SystemExit(f"{out} already exists; the installer always builds a fresh copy")
    if not (src / "Lib" / "os.py").is_file():
        raise SystemExit(f"{src} does not look like a Python installation (no Lib\\os.py)")
    dists = {name: find(name) for name in packages}   # fail before copying anything
    out.mkdir(parents=True)
    copy_interpreter(src, out)
    (out / "Lib" / "site-packages").mkdir(exist_ok=True)
    for dist in dists.values():
        copy_package(dist, out)
    empty_com_cache(out / "Lib" / "site-packages")
    info = {
        "python": platform.python_version(),
        "packages": {name: d.version for name, d in dists.items()},
        "copied_from": str(src),
        "built": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    (out / "loqsmith-runtime.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    files = [f for f in out.rglob("*") if f.is_file()]
    info["files"] = len(files)
    info["bytes"] = sum(f.stat().st_size for f in files)
    return info


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print(__doc__)
        return 2
    try:
        info = build(Path(sys.base_prefix), Path(argv[0]))
    except importlib.metadata.PackageNotFoundError as e:
        print(f"Missing package {e}: run  pip install -r requirements.txt  first.")
        return 1
    except SystemExit as e:
        print(e)
        return 1
    pkgs = ", ".join(f"{k} {v}" for k, v in info["packages"].items())
    print(f"Service Python: {info['python']} + {pkgs}, {info['files']} files, "
          f"{info['bytes'] / 1e6:.0f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
