# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""The service's protected Python: the copier (scripts/build_runtime.py), the startup
permission check (loqsmith/integrity.py) and the post-install check (service/check.py)."""
import importlib.util
import json
import os
import pickle
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path, PurePosixPath
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import test_fans  # noqa: E402,F401 - stubs the Windows-only modules
from loqsmith import integrity  # noqa: E402
from loqsmith.service import check, protocol  # noqa: E402

_spec = importlib.util.spec_from_file_location("build_runtime", ROOT / "scripts" / "build_runtime.py")
build_runtime = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build_runtime)

SYSTEM, ADMINS, USERS = "S-1-5-18", "S-1-5-32-544", "S-1-5-32-545"
TRUSTED_INSTALLER = "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"
APP_PACKAGES, CREATOR_OWNER, EVERYONE = "S-1-15-2-1", "S-1-3-0", "S-1-1-0"
ME = "S-1-5-21-1111111111-2222222222-3333333333-1001"
INHERIT_ONLY = 0x08 | 0x01 | 0x02          # (OI)(CI)(IO)
RX, FULL, MODIFY = 0x1200A9, 0x1F01FF, 0x1301BF
GENERIC_READ_EXECUTE = 0x80000000 | 0x20000000

# What a folder created under C:\Program Files by an administrator inherits
PROGRAM_FILES_CHILD = [
    (0, 0x10, FULL, TRUSTED_INSTALLER),
    (0, 0x10, MODIFY, SYSTEM), (0, 0x10 | INHERIT_ONLY, 0x10000000, SYSTEM),
    (0, 0x10, MODIFY, ADMINS), (0, 0x10 | INHERIT_ONLY, 0x10000000, ADMINS),
    (0, 0x10, RX, USERS), (0, 0x10 | INHERIT_ONLY, GENERIC_READ_EXECUTE, USERS),
    (0, 0x10 | INHERIT_ONLY, 0x10000000, CREATOR_OWNER),
    (0, 0x10, RX, APP_PACKAGES), (0, 0x10 | INHERIT_ONLY, GENERIC_READ_EXECUTE, APP_PACKAGES),
]


class TestWeakPrincipals(unittest.TestCase):
    def test_program_files_defaults_are_protected(self):
        self.assertEqual(integrity.weak_principals(PROGRAM_FILES_CHILD, ADMINS), [])

    def test_per_user_python_folder_is_weak(self):
        # %LOCALAPPDATA%\Python\...: you own it and have full control
        aces = [(0, 0x10, FULL, SYSTEM), (0, 0x10, FULL, ADMINS), (0, 0x10, FULL, ME)]
        self.assertEqual(integrity.weak_principals(aces, ME), [ME])

    def test_users_with_write_is_weak(self):
        aces = PROGRAM_FILES_CHILD + [(0, 0x10, 0x2, USERS)]     # "add file"
        self.assertEqual(integrity.weak_principals(aces, ADMINS), [USERS])

    def test_inherit_only_write_counts(self):
        # cannot change the folder itself, but would control every file created in it
        aces = PROGRAM_FILES_CHILD + [(0, INHERIT_ONLY, 0x40000000, EVERYONE)]
        self.assertEqual(integrity.weak_principals(aces, ADMINS), [EVERYONE])

    def test_untrusted_owner_is_weak(self):
        # an owner can always rewrite the permissions
        self.assertEqual(integrity.weak_principals(PROGRAM_FILES_CHILD, ME), [ME])

    def test_deny_entries_do_not_count_as_access(self):
        aces = PROGRAM_FILES_CHILD + [(1, 0, FULL, USERS)]
        self.assertEqual(integrity.weak_principals(aces, ADMINS), [])

    def test_read_execute_only_is_fine(self):
        aces = [(0, 0, RX, EVERYONE), (0, INHERIT_ONLY, GENERIC_READ_EXECUTE, EVERYONE)]
        self.assertEqual(integrity.weak_principals(aces, SYSTEM), [])

    def test_each_principal_listed_once(self):
        aces = [(0, 0, 0x2, USERS), (0, INHERIT_ONLY, 0x40000000, USERS)]
        self.assertEqual(integrity.weak_principals(aces, ADMINS), [USERS])


class TestAudit(unittest.TestCase):
    def reader(self, table):
        def read(path):
            value = table[str(path)]
            if isinstance(value, Exception):
                raise value
            return value
        return read

    def test_all_protected(self):
        r = integrity.audit(["a", "b"], self.reader({"a": (ADMINS, PROGRAM_FILES_CHILD),
                                                     "b": (SYSTEM, PROGRAM_FILES_CHILD)}))
        self.assertEqual(r, {"protected": True, "weak": {}, "error": None})

    def test_one_weak_folder(self):
        r = integrity.audit(["a", "b"], self.reader({"a": (ADMINS, PROGRAM_FILES_CHILD),
                                                     "b": (ME, [(0, 0, FULL, ME)])}))
        self.assertFalse(r["protected"])
        self.assertEqual(r["weak"], {"b": [ME]})

    def test_null_dacl_means_everyone(self):
        r = integrity.audit(["a"], self.reader({"a": (ADMINS, None)}))
        self.assertEqual(r["weak"], {"a": [EVERYONE]})

    def test_unreadable_is_unknown_not_crash(self):
        r = integrity.audit(["a"], self.reader({"a": OSError("access denied")}))
        self.assertIsNone(r["protected"])
        self.assertIn("access denied", r["error"])

    def test_check_runtime_reports_names(self):
        rt = integrity.check_runtime(["x"], self.reader({"x": (ADMINS, [(0, 0, 0x2, USERS)])}))
        self.assertEqual(rt["weak"], {"x": ["Users"]})
        self.assertIs(rt["protected"], False)
        self.assertEqual(rt["path"], sys.prefix)
        self.assertTrue(rt["python"])

    def test_check_runtime_includes_extra_folders(self):
        rt = integrity.check_runtime(["code"], self.reader({
            "code": (ADMINS, PROGRAM_FILES_CHILD), "state": (ME, PROGRAM_FILES_CHILD)}),
            extra=["state"])
        self.assertEqual(list(rt["weak"]), ["state"])

    def test_check_runtime_never_raises(self):
        def broken(_path):
            raise RuntimeError("boom")
        rt = integrity.check_runtime(["x"], broken)
        self.assertIsNone(rt["protected"])

    def test_runtime_paths_cover_code_and_interpreter(self):
        paths = integrity.runtime_paths()
        self.assertIn(ROOT.resolve(), paths)
        self.assertIn(Path(sys.executable).resolve(), paths)
        self.assertEqual(len(paths), len(set(paths)))
        self.assertTrue(all(p.exists() for p in paths))


    def test_runtime_paths_include_pywin32s_cache(self):
        # it runs code when it is read, so a cache in the temp folder must show up
        with tempfile.TemporaryDirectory() as tmp:
            pywin32 = types.ModuleType("win32com")
            pywin32.__gen_path__ = tmp
            with mock.patch.dict(sys.modules, {"win32com": pywin32}):
                self.assertIn(Path(tmp).resolve(), integrity.runtime_paths())


class FakeDist:
    def __init__(self, base: Path, files, version="312"):
        self._base, self.files, self.version = base, [PurePosixPath(f) for f in files], version
        self.metadata = {"Name": "pywin32"}

    def locate_file(self, path):
        return self._base / str(path)


class TestBuildRuntime(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        src = self.src = self.tmp / "pythoncore-3.14-64"
        for rel in ["python.exe", "pythonw.exe", "python314.dll", "LICENSE.txt",
                    "DLLs/_ctypes.pyd", "DLLs/__pycache__/junk.pyc",
                    "Lib/os.py", "Lib/json/__init__.py", "Lib/json/__pycache__/x.pyc",
                    "Lib/test/test_os.py", "Lib/idlelib/idle.py", "Lib/tkinter/__init__.py",
                    "Lib/site-packages/PySide6/QtCore.pyd",
                    "Lib/site-packages/pywin32.pth",
                    "Lib/site-packages/win32/win32pipe.pyd",
                    "Lib/site-packages/win32/lib/pywin32_bootstrap.py",
                    "Lib/site-packages/pywin32_system32/pythoncom314.dll",
                    "Lib/site-packages/pythonwin/win32ui.pyd",
                    "Lib/site-packages/PyWin32.chm",
                    "Lib/site-packages/pywin32-312.dist-info/RECORD",
                    "Scripts/pywin32_postinstall.exe",
                    "tcl/tcl8.6/init.tcl", "include/Python.h"]:
            f = src / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(rel)
        self.dist = FakeDist(src / "Lib" / "site-packages", [
            "pywin32.pth", "win32/win32pipe.pyd", "win32/lib/pywin32_bootstrap.py",
            "pywin32_system32/pythoncom314.dll", "pythonwin/win32ui.pyd", "PyWin32.chm",
            "pywin32-312.dist-info/RECORD", "win32/__pycache__/x.pyc",
            "../../Scripts/pywin32_postinstall.exe", "win32/missing.pyd"])

    def build(self, out=None):
        out = out or self.tmp / "Program Files" / "LOQsmith.new" / "runtime"
        info = build_runtime.build(self.src, out, find=lambda name: self.dist)
        return out, info

    def names(self, out):
        return {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}

    def test_copies_interpreter_stdlib_and_pywin32_only(self):
        out, info = self.build()
        self.assertEqual(self.names(out), {
            "python.exe", "pythonw.exe", "python314.dll", "LICENSE.txt", "DLLs/_ctypes.pyd",
            "Lib/os.py", "Lib/json/__init__.py",
            "Lib/site-packages/pywin32.pth", "Lib/site-packages/win32/win32pipe.pyd",
            "Lib/site-packages/win32/lib/pywin32_bootstrap.py",
            "Lib/site-packages/pywin32_system32/pythoncom314.dll",
            "Lib/site-packages/pywin32-312.dist-info/RECORD",
            "Lib/site-packages/win32com/gen_py/__init__.py",
            "Lib/site-packages/win32com/gen_py/dicts.dat",
            "loqsmith-runtime.json"})
        self.assertEqual(info["packages"], {"pywin32": "312"})
        self.assertEqual(info["files"], 15)

    def test_the_com_cache_is_there_and_empty(self):
        # exactly what pywin32's gencache reads: a version number, then the known classes
        out, _ = self.build()
        cache = out / "Lib" / "site-packages" / "win32com" / "gen_py" / "dicts.dat"
        with cache.open("rb") as f:
            self.assertEqual([pickle.load(f), pickle.load(f), f.read()], [1, {}, b""])

    def test_records_where_it_came_from(self):
        out, _ = self.build()
        meta = json.loads((out / "loqsmith-runtime.json").read_text())
        self.assertEqual(meta["copied_from"], str(self.src))
        self.assertEqual(meta["packages"], {"pywin32": "312"})

    def test_refuses_to_overwrite(self):
        out, _ = self.build()
        with self.assertRaises(SystemExit):
            self.build(out)

    def test_refuses_something_that_is_not_python(self):
        (self.src / "Lib" / "os.py").unlink()
        with self.assertRaises(SystemExit):
            self.build()

    def test_missing_package_fails_before_copying(self):
        out = self.tmp / "out"

        def find(name):
            raise build_runtime.importlib.metadata.PackageNotFoundError(name)
        with self.assertRaises(build_runtime.importlib.metadata.PackageNotFoundError):
            build_runtime.build(self.src, out, find=find)
        self.assertFalse(out.exists())

    def test_package_without_install_record(self):
        self.dist.files = None
        with self.assertRaises(SystemExit):
            self.build()


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class TestTempFolderCache(unittest.TestCase):
    """With the real pywin32, in a process of its own: a file any program could put into the
    temp folder must not run code in ours."""

    PLANT = """
import os, pickle, sys
class Planted:
    def __reduce__(self):
        return os.mkdir, (sys.argv[2],)        # stands in for any code
cache = os.path.join(sys.argv[1], "gen_py", "%d.%d" % sys.version_info[:2])
os.makedirs(cache)
with open(os.path.join(cache, "dicts.dat"), "wb") as f:
    pickle.dump(1, f)
    pickle.dump(Planted(), f)
"""
    # win32com as the builders leave it: __path__[0] is a copy with our cache inside
    LOAD = """
import sys, pywintypes, win32api, importlib.util, os
folder = sys.argv[1] or os.path.dirname(importlib.util.find_spec("win32com").origin)
spec = importlib.util.spec_from_file_location("win32com", os.path.join(
    os.path.dirname(importlib.util.find_spec("win32com").origin), "__init__.py"),
    submodule_search_locations=[folder, os.path.dirname(importlib.util.find_spec("win32com").origin)])
sys.modules["win32com"] = module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
import win32com.client
print(module.__gen_path__)
"""

    def run_python(self, code, *args, temp):
        env = {**os.environ, "TEMP": str(temp), "TMP": str(temp)}
        done = subprocess.run([sys.executable, "-B", "-c", code, *map(str, args)], env=env,
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def load(self, folder):
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "code ran"
            self.run_python(self.PLANT, tmp, marker, temp=tmp)
            where = self.run_python(self.LOAD, folder, temp=tmp)
            return marker.exists(), where

    def test_our_cache_wins_over_a_planted_one(self):
        if subprocess.run([sys.executable, "-c", "import win32com"],
                          capture_output=True).returncode:
            self.skipTest("pywin32 is not installed")
        self.assertTrue(self.load("")[0], "pywin32 no longer reads the temp folder: good, but "
                        "then this test proves nothing")
        with tempfile.TemporaryDirectory() as site:
            build_runtime.empty_com_cache(Path(site))
            ran, where = self.load(Path(site) / "win32com")
        self.assertFalse(ran)
        self.assertEqual(Path(where), Path(site) / "win32com" / "gen_py")


class FakeClient:
    def __init__(self, ping=None, state=None, fail=()):
        self.answers = {"ping": ping, "state": state}
        self.fail = fail

    def call(self, op, **_):
        if op in self.fail:
            raise RuntimeError(f"{op} failed")
        return self.answers[op]


STATE = {"mode_name": "balanced", "sensors": {"cpu_temp_c": 48}}


def ping(runtime):
    return {"service": "LOQsmith", "version": "0.5.0", "protocol": 1, "runtime": runtime}


class TestPostInstallCheck(unittest.TestCase):
    def run_check(self, client):
        lines = []
        return check.run_check(client, out=lines.append), "\n".join(lines)

    def test_all_good(self):
        rt = {"python": "3.14.0", "path": r"C:\Program Files\LOQsmith\runtime", "protected": True}
        code, text = self.run_check(FakeClient(ping(rt), STATE))
        self.assertEqual(code, 0)
        self.assertIn("Firmware OK: mode balanced, CPU 48 C", text)
        self.assertIn(r"C:\Program Files\LOQsmith\runtime", text)

    def test_not_protected_names_who(self):
        rt = {"python": "3.14.0", "path": "x", "protected": False,
              "weak": {r"C:\Users\me\AppData\Local\Python": ["PC\\me"]}}
        code, text = self.run_check(FakeClient(ping(rt), STATE))
        self.assertEqual(code, check.NOT_PROTECTED)
        self.assertIn("PC\\me", text)

    def test_old_service_without_runtime_report(self):
        code, text = self.run_check(FakeClient({"service": "LOQsmith", "version": "0.4.0"}, STATE))
        self.assertEqual(code, check.NOT_PROTECTED)
        self.assertIn("does not report it", text)

    def test_firmware_failure(self):
        code, text = self.run_check(FakeClient(ping({"protected": True}), fail=("state",)))
        self.assertEqual(code, check.FIRMWARE_FAILED)
        self.assertIn("state failed", text)

    def test_no_answer(self):
        code, _ = self.run_check(FakeClient(fail=("ping",)))
        self.assertEqual(code, check.NO_ANSWER)


class TestPingReportsRuntime(unittest.TestCase):
    def ping(self, dispatcher):
        raw = json.dumps({"v": protocol.VERSION, "op": "ping"}).encode()
        return json.loads(dispatcher.handle(raw, "test"))["result"]

    def test_runtime_in_ping(self):
        rt = {"python": "3.14.0", "path": "p", "protected": True, "weak": {}, "error": None}
        self.assertEqual(self.ping(protocol.Dispatcher(None, "t", runtime=rt))["runtime"], rt)

    def test_no_runtime_key_when_unknown(self):
        self.assertNotIn("runtime", self.ping(protocol.Dispatcher(None, "t")))

    def test_service_build_passes_it_on(self):
        import logging
        from loqsmith.service.__main__ import build
        hw, dispatcher = build(logging.getLogger("t"), lambda: object(), runtime={"protected": True})
        self.addCleanup(hw.close)
        self.assertEqual(dispatcher.runtime, {"protected": True})


if __name__ == "__main__":
    unittest.main()
