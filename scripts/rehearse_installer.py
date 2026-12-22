# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Try LOQsmith's setup program on this PC, without administrator rights and without touching
an installed LOQsmith:

    python scripts\\rehearse_installer.py              everything that can happen, in a minute
    python scripts\\rehearse_installer.py --package    also with the real package

It compiles installer\\loqsmith.iss in its rehearsal form: the same script, but everything goes
into a temporary folder and gets another name in Windows' list of apps. A small stand-in takes
the place of the package. Its run_setup.py does what a plan says (work, fail, crash) and notes
how it was called. What the real one does is tested in tests/test_installer.py.

With --package, the real package is unpacked too, and its own Python tests whether everything
the service needs loads from there. Its installer is never started. Needs Inno Setup in the
work folder (see build_installer.py). Everything this makes is removed again.
"""
import argparse
import contextlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import winreg
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import build_installer  # noqa: E402
import build_package  # noqa: E402
from loqsmith import __version__, package  # noqa: E402

REFUSED = "Le service ne répond pas: 日本"        # must arrive in the log as it is
ENTRIES = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
RUN_SETUP = f'''
import json, os, shutil, subprocess, sys, time
from pathlib import Path
sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
here = Path(__file__).resolve().parent
app, top = here.parents[1], here.parents[2]
plan = json.loads((top / "plan.json").read_text())
what = plan[sys.argv[1]]
with (top / "calls.txt").open("a") as f:
    print(here.name, *sys.argv[1:], file=f)
print("* Looking at the plan")
time.sleep(plan.get("seconds", 0))
if what == "crash early":
    os._exit(3)
if (here / "real_run_setup.py").exists():
    subprocess.run([sys.executable, "-I", "-B", str(here / "real_run_setup.py"), "selftest"],
                   check=True)
print("= from here on, this PC is changed")
if what == "crash late":
    os._exit(3)
if what == 21:
    print("! {REFUSED}")
elif sys.argv[1] == "install":
    for old in (app / "versions").iterdir():
        if old != here:
            shutil.rmtree(old)
    made = [top / "Start menu" / "LOQsmith.lnk", app / "loqsmith.cmd"]
    for f in made + [top / "Startup" / "LOQsmith.lnk"] * ("--autostart" in sys.argv):
        f.write_text("x")
if what == 20:
    print("! Something to read")
sys.exit(what)
'''


def make_stand_in(folder: Path) -> Path:
    """A package with a real, but borrowed, Python: its libraries stay where they are."""
    base, tag = Path(sys.base_prefix), f"python3{sys.version_info.minor}"
    runtime = folder / "runtime"
    runtime.mkdir(parents=True)
    for part in (base / "python.exe", base / f"{tag}.dll", *base.glob("vcruntime*.dll")):
        shutil.copy(part, runtime)
    (runtime / f"{tag}._pth").write_text(f"{base / 'Lib'}\n{base / 'DLLs'}\n", encoding="utf-8")
    (folder / "run_setup.py").write_text(RUN_SETUP, encoding="utf-8")
    (folder / "a folder" / "deeper").mkdir(parents=True)
    (folder / "a folder" / "deeper" / "päckage.txt").write_text("a file", encoding="utf-8")
    return list_files(folder)


def borrow_package(real: Path, folder: Path) -> Path:
    """A copy of the real package that follows the plan too."""
    wrong = package.differences(real)
    if wrong:
        raise SystemExit(f"{real} is damaged, build it again: {wrong[:3]}")
    shutil.copytree(real, folder)
    (folder / "run_setup.py").rename(folder / "real_run_setup.py")
    (folder / "run_setup.py").write_text(RUN_SETUP, encoding="utf-8")
    return list_files(folder)


def list_files(folder: Path) -> Path:
    info = {"what": package.MARK, "files": package.file_list(folder)}
    (folder / package.MANIFEST).write_text(json.dumps(info), encoding="utf-8")
    return folder


class Rehearsal:
    """One temporary folder in the place of Program Files, the Start menu and so on."""

    def __init__(self, iscc: Path, stand_in: Path, work: Path):
        self.iscc, self.stand_in = iscc, stand_in
        self.top = Path(tempfile.mkdtemp(prefix="rehearsal-", dir=work))
        self.app = self.top / "LOQsmith"
        for name in ("Start menu", "Startup", "setup", "logs"):
            (self.top / name).mkdir()
        self.plan(install=0, uninstall=0)

    def plan(self, **what) -> None:
        file = self.top / "plan.json"
        old = json.loads(file.read_text()) if file.exists() else {}
        file.write_text(json.dumps({**old, **what}))

    def run(self, program: Path, *options, window: bool = False) -> tuple[int, str]:
        log = self.top / "logs" / f"{len(list((self.top / 'logs').iterdir()))}.txt"
        done = subprocess.run([str(program), "/SILENT" if window else "/VERYSILENT",
                               "/SUPPRESSMSGBOXES", "/NORESTART", f"/LOG={log}", *options],
                              timeout=300)
        return done.returncode, log.read_text(encoding="utf-8-sig", errors="replace")

    def install(self, version="1.0.0", *options, window=False, folder=None) -> tuple[int, str]:
        setup = self.top / "setup" / f"{version}.exe"
        if not setup.exists():
            build_installer.compile_setup(self.iscc, folder or self.stand_in, version, setup,
                                          rehearsal=self.top)
        return self.run(setup, *options, window=window)

    def uninstall(self, *options) -> tuple[int, str]:
        result = self.run(self.app / "unins000.exe", *options)
        end = time.monotonic() + 10                  # it deletes itself a moment after it ended
        while result[0] == 0 and self.app.exists() and time.monotonic() < end:
            time.sleep(0.1)
        return result

    def calls(self) -> list[str]:
        """How run_setup.py was called since the last time this was asked."""
        file = self.top / "calls.txt"
        lines = file.read_text().splitlines() if file.exists() else []
        file.unlink(missing_ok=True)
        return lines

    def files(self) -> dict[str, bytes]:
        return {f.relative_to(self.top).as_posix(): f.read_bytes()
                for name in ("LOQsmith", "Start menu", "Startup")
                for f in (self.top / name).rglob("*") if f.is_file()}

    def versions(self) -> list[str]:
        """The versions that are there; every file of the last one must be right."""
        names = sorted(d.name for d in (self.app / "versions").iterdir())
        assert package.differences(self.app / "versions" / names[-1]) == []
        return names

    def entry(self) -> dict | None:
        """What Windows' list of installed apps knows."""
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                rf"{ENTRIES}\LOQsmith {self.top.name}_is1") as key:
                return {name: winreg.QueryValueEx(key, name)[0]
                        for name in ("DisplayName", "DisplayVersion", "UninstallString")}
        except FileNotFoundError:
            return None

    def state(self) -> dict:
        """Every file and Windows' entry, to compare with later."""
        return {**self.files(), "(entry)": self.entry()}

    def unchanged_since(self, before: dict) -> None:
        now = self.state()
        changed = sorted(k for k in {*now, *before} if now.get(k) != before.get(k))
        assert not changed, f"different from before: {changed}"

    def nothing_left(self) -> None:
        assert self.files() == {}, list(self.files())
        assert not self.app.exists(), list(self.app.rglob("*"))
        assert self.entry() is None

    def close(self) -> None:
        with contextlib.suppress(FileNotFoundError):     # only if a check failed half way
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, rf"{ENTRIES}\LOQsmith {self.top.name}_is1")
        shutil.rmtree(self.top, ignore_errors=True)


def equal(got, want) -> None:
    assert got == want, f"\n  got      {got}\n  expected {want}"


# ---- what can happen -----------------------------------------------------------------------

def install_and_remove(r: Rehearsal) -> None:
    equal(r.install()[0], 0)
    equal(r.calls(), ["1.0.0 install --autostart"])
    equal(r.versions(), ["1.0.0"])
    equal(r.entry(), {"DisplayName": "LOQsmith", "DisplayVersion": "1.0.0",
                      "UninstallString": f'"{r.app / "unins000.exe"}"'})
    equal(r.uninstall()[0], 0)
    equal(r.calls(), ["1.0.0 uninstall"])                # the data stays unless somebody says yes
    r.nothing_left()


def update(r: Rehearsal) -> None:
    equal(r.install("1.0.0", "/TASKS=")[0], 0)
    equal(r.calls(), ["1.0.0 install"])
    equal(r.install("1.0.1")[0], 0)
    equal(r.calls(), ["1.0.1 install"])                  # it remembers the choice
    equal((r.versions(), r.entry()["DisplayVersion"]), (["1.0.1"], "1.0.1"))
    equal(r.install("1.0.1", "/TASKS=autostart")[0], 0)
    equal(r.calls(), ["1.0.1-2 install --autostart"])
    equal(r.versions(), ["1.0.1-2"])
    equal(sorted(p.name for p in r.app.iterdir()),
          ["loqsmith.cmd", "unins000.dat", "unins000.exe", "versions"])
    equal(r.uninstall()[0], 0)
    r.nothing_left()


def failed_update(r: Rehearsal) -> None:
    r.install()
    before = r.state()
    for window in (False, True):
        for plan, words in ((21, REFUSED), ("crash early", "Nothing was changed")):
            r.plan(install=plan)
            code, log = r.install("1.0.1", window=window)
            assert code not in (0, 22), code
            assert words in log, (window, plan, log[-2500:])
            r.unchanged_since(before)
    r.plan(install=0)
    equal(r.install("1.0.1")[0], 0)
    equal(r.versions(), ["1.0.1"])
    r.uninstall()
    r.nothing_left()


def failed_first_install(r: Rehearsal) -> None:
    for plan in (21, "crash early"):
        r.plan(install=plan)
        code, _ = r.install()
        assert code not in (0, 22), code
        r.nothing_left()


def cut_short(r: Rehearsal) -> None:
    """Nobody knows which version is in use now, so none may be deleted."""
    r.install()
    r.plan(install="crash late")
    code, log = r.install("1.0.1")
    equal(code, 22)
    assert "Restart your PC" in log
    equal(r.versions(), ["1.0.0", "1.0.1"])
    r.plan(install=0)
    equal(r.install("1.0.1")[0], 0)
    equal(r.versions(), ["1.0.1-2"])
    r.uninstall()
    r.nothing_left()


def something_to_read(r: Rehearsal) -> None:
    r.plan(install=20, uninstall=20)
    code, log = r.install()
    equal(code, 0)
    assert "Something to read" in log
    equal(r.uninstall()[0], 0)
    r.nothing_left()


def refused_removal(r: Rehearsal) -> None:
    r.install()
    before = r.state()
    r.plan(uninstall=21)
    assert r.uninstall()[0] != 0
    r.unchanged_since(before)
    r.plan(uninstall=0)
    equal(r.uninstall()[0], 0)
    r.nothing_left()


def damaged_files(r: Rehearsal) -> None:
    r.install()
    r.calls()
    (r.app / "versions" / "1.0.0" / "run_setup.py").unlink()
    equal(r.uninstall()[0], 0)
    equal(r.calls(), [])
    r.nothing_left()


def another_folder(r: Rehearsal) -> None:
    elsewhere = r.top / "Elsewhere"
    code, log = r.install("1.0.0", f"/DIR={elsewhere}")
    equal(code, 7)
    assert "can only be installed in" in log, log[-1500:]
    assert not elsewhere.exists()
    r.nothing_left()


def real_package(r: Rehearsal, folder: Path) -> None:
    code, log = r.install(__version__, folder=folder)
    equal(code, 0)
    assert "everything the service needs loads in" in log, log[-2500:]
    equal(r.versions(), [__version__])
    equal(r.uninstall()[0], 0)
    r.nothing_left()


SCENES = (install_and_remove, update, failed_update, failed_first_install, cut_short,
          something_to_read, refused_removal, damaged_files, another_folder)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Try LOQsmith's setup program without installing it.")
    ap.add_argument("--package", action="store_true", help="also try it with the real package")
    ap.add_argument("--only", choices=[s.__name__ for s in (*SCENES, real_package)],
                    help="just this one")
    ap.add_argument("--work", type=build_package.work_folder, default=build_package.WORK,
                    help=f"work folder (default: {build_package.WORK})")
    args = ap.parse_args(argv)
    iscc = build_installer.compiler(args.work)
    work = Path(tempfile.mkdtemp(prefix="rehearsals-", dir=args.work))
    stand_in = make_stand_in(work / "stand-in")
    jobs = [(s.__name__, s) for s in SCENES if args.only in (None, s.__name__)]
    if args.package or args.only == real_package.__name__:
        real = borrow_package(args.work / f"LOQsmith-{__version__}", work / "real")
        jobs.insert(0, ("real_package", lambda r: real_package(r, real)))

    def play(job) -> bool:
        name, scene = job
        rehearsal, start = Rehearsal(iscc, stand_in, work), time.monotonic()
        try:
            scene(rehearsal)
            print(f"ok      {name} ({time.monotonic() - start:.0f} s)", flush=True)
            return True
        except Exception:  # noqa: BLE001 - show it, and go on with the others
            print(f"FAILED  {name}\n{traceback.format_exc()}", flush=True)
            return False
        finally:
            rehearsal.close()
    try:
        with ThreadPoolExecutor(4) as pool:
            good = list(pool.map(play, jobs))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print(f"{sum(good)} of {len(good)} went as they should")
    return 0 if all(good) else 1


if __name__ == "__main__":
    sys.exit(main())
