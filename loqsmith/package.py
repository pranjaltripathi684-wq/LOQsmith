# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Is this LOQsmith running from a package (made by scripts/build_package.py) or from the
source folder? Only the advice shown to the user and the way the app restarts itself depend
on it. The package has its start files next to the loqsmith folder; the source folder keeps
them in package_bin.

A package also lists the SHA-256 of each of its files in package.json. The builder and the
installer compare them with the functions below.
"""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = "package.json"
MARK = "LOQsmith package"
# Windows groups the app's windows and names its notifications by this. The Start menu
# shortcut the installer makes carries the same one.
APP_ID = "LOQsmith.App"
INSTALL_COMMAND = "powershell -ExecutionPolicy Bypass -File .\\scripts\\install_service.ps1"


def start_file(root: Path = ROOT) -> Path | None:
    """The package's own start file for the app; None in the source folder."""
    f = root / "run_app.py"
    return f if f.is_file() else None


def app_arguments(root: Path = ROOT) -> str:
    """Python arguments that start the tray app."""
    f = start_file(root)
    return f'-I "{f}"' if f else "-m loqsmith.gui"


def install_steps(root: Path = ROOT) -> str:
    """What to do when the service is missing."""
    if start_file(root):
        return "Run the LOQsmith installer again."
    return f'In PowerShell:\n  cd "{root}"\n  {INSTALL_COMMAND}'


# ---- the list of files -------------------------------------------------------------------

def sha256_of(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def file_list(folder: Path) -> dict[str, str]:
    return {f.relative_to(folder).as_posix(): sha256_of(f)
            for f in sorted(folder.rglob("*"))
            if f.is_file() and f != folder / MANIFEST}


def read_manifest(folder: Path) -> dict:
    try:
        data = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict) or data.get("what") != MARK:
        raise ValueError(f"{folder} is not a LOQsmith package")
    return data


def differences(folder: Path) -> list[str]:
    """Changed, missing and extra files compared with package.json."""
    want, have = read_manifest(folder)["files"], file_list(folder)
    return ([f"missing: {n}" for n in want if n not in have]
            + [f"extra: {n}" for n in have if n not in want]
            + [f"changed: {n}" for n in want if n in have and have[n] != want[n]])
