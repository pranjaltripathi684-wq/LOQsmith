# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Build LOQsmith's setup program, a single .exe for people without Python.

    python scripts\\build_installer.py --list        what would be downloaded, and from where
    python scripts\\build_installer.py --download    fetch what is missing, then build
    python scripts\\build_installer.py               build from files already downloaded

The result, in the work folder (LOQsmith-build in your user folder by default):

    LOQsmith-Setup-<version>.exe
    LOQsmith-Setup-<version>.exe.sha256    its SHA-256, for whoever downloads it

It always builds the package first (scripts/build_package.py), so the setup program cannot
contain an older one by mistake. The compiler, Inno Setup, is pinned by size and SHA-256 like
everything else, and unpacked into the work folder in its portable form. Needs no administrator
rights and installs nothing. To try the result without installing it, see
scripts/rehearse_installer.py.
"""
import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import build_package  # noqa: E402
from loqsmith import __version__, machine  # noqa: E402
from loqsmith.package import file_list, sha256_of  # noqa: E402

INNO = build_package.Pin(
    "Inno Setup", "7.1.1",
    "https://github.com/jrsoftware/issrc/releases/download/is-7_1_1/innosetup-7.1.1-x64.exe",
    14_336_568, "8a5a6711c3766a6e5fb74f280ba0e3551e719ce94538d901fdbd1f8f9920b3f0",
    "Inno Setup License (free for any use)", "https://github.com/jrsoftware/issrc")
SCRIPT = ROOT / "installer" / "loqsmith.iss"

# Windows programs may fail on longer paths. "-99": the same version installed again and again.
LONGEST_PATH = 259
HOME = r"C:\Program Files\LOQsmith\versions\{version}-99"


def compiler(work: Path, download: bool = False, run=subprocess.run) -> Path:
    """Inno Setup's command-line compiler. Its own setup is only run after the hash check, as
    a normal user, and in its portable mode: it unpacks, and registers nothing."""
    folder = work / f"inno-setup-{INNO.version}"
    program = folder / "ISCC.exe"
    if not program.is_file():
        setup = build_package.collect([INNO], work / "downloads", download)[INNO.name]
        run([str(setup), "/PORTABLE=1", "/CURRENTUSER", "/VERYSILENT", "/SUPPRESSMSGBOXES",
             "/NORESTART", f"/DIR={folder}"], check=True, timeout=300)
        if not program.is_file():
            raise SystemExit(f"Inno Setup did not unpack into {folder}")
    return program


def tested() -> str:
    return "|" + "".join(f"{kind}/{bios}|" for kind, versions in sorted(machine.TESTED.items())
                         for bios in sorted(versions))


def too_long(names, version: str) -> list[str]:
    home = HOME.format(version=version)
    return [n for n in names if len(home) + 1 + len(n) > LONGEST_PATH]


def compile_setup(iscc: Path, package: Path, version: str, out: Path,
                  rehearsal: Path | None = None, compress: bool = True,
                  run=subprocess.run) -> Path:
    """Turn a package into a setup program. Without compression: quicker, four times as large."""
    long = too_long(file_list(package), version)
    if long:
        raise SystemExit("These paths would be too long once installed:\n  " + "\n  ".join(long))
    command = [str(iscc), f"--define=Version={version}", f"--define=Package={package}",
               f"--define=Tested={tested()}"]
    if rehearsal:
        command.append(f"--define=Rehearsal={rehearsal}")
    if not compress:
        command.append("--no-compression")
    command += [f"--output-dir={out.parent}", f"--output-filename={out.stem}", str(SCRIPT)]
    done = run(command, capture_output=True, text=True, errors="replace", timeout=900)
    if done.returncode or not out.is_file():
        raise SystemExit(f"Inno Setup could not build it (code {done.returncode}):\n"
                         + (done.stdout + done.stderr)[-3000:])
    return out


def write_checksum(setup: Path) -> Path:
    out = setup.with_name(setup.name + ".sha256")
    out.write_text(f"{sha256_of(setup)} *{setup.name}\n", encoding="ascii", newline="\n")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Build LOQsmith's setup program.")
    ap.add_argument("--list", action="store_true", help="show the downloads and stop")
    ap.add_argument("--download", action="store_true", help="fetch missing files, then build")
    ap.add_argument("--work", type=build_package.work_folder, default=build_package.WORK,
                    help=f"work folder (default: {build_package.WORK})")
    args = ap.parse_args(argv)
    downloads = args.work / "downloads"
    if args.list:
        build_package.show((*build_package.PINS, INNO), downloads)
        return 0
    iscc = compiler(args.work, args.download)
    files = build_package.collect(build_package.PINS, downloads, args.download)
    package = args.work / f"LOQsmith-{__version__}"
    print("Building the package")
    build_package.build(files, package, replace=True)
    print("Compressing it into a setup program")
    out = compile_setup(iscc, package, __version__, args.work / f"LOQsmith-Setup-{__version__}.exe")
    write_checksum(out)
    print(f"Built: {out}\n{out.stat().st_size / 1e6:.1f} MB, SHA-256 {sha256_of(out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
