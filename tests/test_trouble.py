# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Trouble that is not LOQsmith's fault: a power cut damaged its files, a program keeps them
locked, the disk is full, Windows restarted its WMI service, or a program on the PATH only has
the name of NVIDIA's tool.

The service must go on, never start the wrong program, and say what was lost. Above all, only
the firmware itself may stop the watchdog from ending Custom mode when the laptop is too hot.
"""
import contextlib
import ctypes
import os
import subprocess
import sys
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import test_devices as td  # noqa: E402  (stubs Windows modules, simulated firmware and driver)
import test_vantage as tv  # noqa: E402
from loqsmith import (energy, fans, integrity, journal, power, safety, sensors,  # noqa: E402
                      vantage, wmi_client)
from loqsmith.ops import Hardware  # noqa: E402
from loqsmith.service import protocol  # noqa: E402
from loqsmith.service.client import ServiceHardware  # noqa: E402
from loqsmith.wmi_client import WmiClient, WmiError  # noqa: E402

BALANCED, QUIET = power.MODES["balanced"], power.MODES["quiet"]
search = safety.running_conflicts        # the real one: the shared test base replaces it
DAMAGE = {"nothing": b"", "zeros": b"\0" * 300, "half of it": b'{"taken": "2026-12-21T10:00:00", "val',
          "other text": b"\xff\xfe\x80 not ours", "a list": b"[1, 2]", "no values": b'{"taken": "x"}',
          "wrong values": b'{"values": [1]}'}


class TroubleBase(td.HardwareBase):
    def setUp(self):
        super().setUp()
        self.hw._services = self.ctl = tv.FakeServices()     # never this PC's own services
        self.svc = ServiceHardware(td.Loopback(protocol.Dispatcher(self.hw, "test")))
        self.addCleanup(journal._waiting.clear)

    def requested(self, n=50):
        """What the journal says was asked for."""
        return [e["requested"] for e in journal.tail(n)]

    def rounds(self, n: int) -> list[str]:
        """The service's loop: what goes wrong is logged, and the next round follows."""
        errors = []
        for _ in range(n):
            try:
                self.hw.watchdog_tick()
            except Exception as e:  # noqa: BLE001 - as service/__main__.py does
                errors.append(str(e))
        return errors

    def hot_in_custom_mode(self):
        """Someone pressed Fn+Q, and now it is too hot."""
        self.wmi.mode, self.wmi.cpu_temp = BALANCED, 50
        self.rounds(1)
        self.wmi.mode, self.wmi.cpu_temp = power.CUSTOM, 98


@contextlib.contextmanager
def locked(*paths):
    """A program keeps these files open and lets nobody else near them. Reading is enough for
    that, so any program may do it."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                                ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    k32.CreateFileW.restype = ctypes.c_void_p
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    handles = []
    try:
        for path in paths:
            h = k32.CreateFileW(str(path), 0x80000000, 0, None, 3, 0, None)     # GENERIC_READ, alone
            if h == ctypes.c_void_p(-1).value:
                raise ctypes.WinError(ctypes.get_last_error())
            handles.append(h)
        yield
    finally:
        for h in handles:
            k32.CloseHandle(h)


# ---- the wrong program ------------------------------------------------------------------------

@unittest.skipUnless(sys.platform == "win32", "Windows only")
class TestNvidiaTool(TroubleBase):
    """Any program can ask the service for GPU details, and then the service runs nvidia-smi as
    SYSTEM. So it must never look for it: a folder on the PATH may be open to any program."""

    def setUp(self):
        super().setUp()
        here = Path(self.tmp.name)
        self.system32, self.open_folder = here / "System32", here / "open to anyone"
        for folder in (self.system32, self.open_folder):
            folder.mkdir()
        self.planted = self.open_folder / "nvidia-smi.exe"
        self.planted.write_bytes(b"MZ")                      # never run: see `started`
        self.started = []

        def run(command, **_options):
            self.started.append(Path(command[0]))
            report = "Current Power Limit : 50.00 W" if "-q" in command else "45, 12.5, [N/A], 210, 405, 3"
            return subprocess.CompletedProcess(command, 0, stdout=report + "\n", stderr="")
        for patch in (mock.patch.dict(os.environ, PATH=str(self.open_folder)),
                      mock.patch.object(integrity, "system32", lambda: self.system32, create=True),
                      mock.patch.object(sensors.subprocess, "run", run)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_only_nvidias_own_tool_is_started(self):
        real = self.system32 / "nvidia-smi.exe"
        real.write_bytes(b"MZ")
        gpu = self.svc.state(gpu_details=True)["sensors"]["nvidia"]
        self.assertEqual(self.started, [real, real])         # the second one asks for the limit
        self.assertEqual((gpu["power.draw"], gpu["power.limit"]), ("12.5", "50.00"))

    def test_without_it_nothing_is_started(self):
        st = self.svc.state(gpu_details=True)
        self.assertEqual(self.started, [])
        self.assertIsNone(st["sensors"]["nvidia"])
        self.assertEqual(st["sensors"]["cpu_temp_c"], 50)    # the rest is there


class TestNvidiaToolIsSlow(TroubleBase):
    """It normally answers in 0.1 s, but while a game loads it can need seconds, and with the
    graphics driver in trouble it may hang for good. Up to 0.13.1 everything waited for it: the
    watchdog, every change and the frame rate."""

    def setUp(self):
        super().setUp()
        self.answers, self.runs = threading.Event(), []
        self.addCleanup(self.answers.set)                    # so that its thread can end

        def nvidia():
            self.runs.append(len(self.runs) + 1)
            number = self.runs[-1]
            self.answers.wait(5)
            return {"power.draw": f"{number}.0"}
        patch = mock.patch.object(sensors, "nvidia", nvidia)
        patch.start()
        self.addCleanup(patch.stop)

    def watts(self):
        gpu = self.svc.state(gpu_details=True)["sensors"]["nvidia"]
        return gpu and gpu["power.draw"]

    def test_nobody_waits_for_it_and_least_of_all_the_watchdog(self):
        self.hot_in_custom_mode()
        start = time.monotonic()
        for _ in range(3):                                   # the app asks all the time
            self.assertIsNone(self.watts())
            self.rounds(1)
        self.assertEqual(self.wmi.mode, BALANCED)
        self.assertLess(time.monotonic() - start, 2)
        self.assertEqual(self.runs, [1])                     # and never two at the same time

    def test_the_newest_answer_is_shown_but_no_old_one(self):
        self.answers.set()
        self.assertEqual([self.watts(), self.watts()], ["1.0", "2.0"])
        self.answers.clear()
        self.assertEqual([self.watts(), self.watts()], ["2.0", "2.0"])
        with mock.patch.object(sensors.GpuDetails, "KEEP_S", 0):         # some time later
            self.assertIsNone(self.watts())
        self.answers.set()
        deadline = time.monotonic() + 5
        while self.watts() in (None, "2.0"):                 # it answers again
            self.assertLess(time.monotonic(), deadline)
        self.assertEqual(self.svc.state()["sensors"].get("nvidia", "not asked"), "not asked")

    def test_odd_answers_take_nothing_else_with_them(self):
        """An empty one used to be an error for the whole reading, temperatures included."""
        with mock.patch.object(sensors, "nvidia", side_effect=[IndexError("empty"), None,
                                                               {"power.draw": "3.0"}]):
            self.assertEqual([self.watts() for _ in range(3)], [None, None, "3.0"])


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class TestSystemFolder(unittest.TestCase):
    def test_windows_says_where_it_is(self):
        """Not an environment variable: those can be set by others."""
        with mock.patch.dict(os.environ, SystemRoot=r"C:\elsewhere", windir=r"C:\elsewhere"):
            folder = integrity.system32()
        self.assertTrue((folder / "kernel32.dll").is_file(), folder)
        self.assertEqual(folder.name.lower(), "system32")


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class TestSearchForLenovosSoftware(unittest.TestCase):
    """Before every change, and every 10 s for the app. Up to 0.13.1 it went through Windows' WMI,
    which took 1 to 2 s while a game was running (25 Dec 2026), and the watchdog waited too."""

    def test_works_without_wmi(self):
        with mock.patch.object(safety, "CONFLICT_PATTERNS", ("rpcss",)), \
                mock.patch("win32com.client.Dispatch", side_effect=OSError("WMI does not answer")):
            found = search()                                 # that one runs on every Windows
        self.assertEqual([entry[-8:] for entry in found], [" (RpcSs)"])

    def test_only_what_is_running_counts(self):
        rows = [("LenovoVantageService", "Critical Service", 4), ("Spooler", "Print Spooler", 4),
                ("ImControllerService", "System Interface Foundation Service", 3),       # stopping
                ("SomeService", "Legion Space Helper", 4)]
        services = [dict(zip(("ServiceName", "DisplayName", "CurrentState"), row)) for row in rows]
        with mock.patch("win32service.EnumServicesStatusEx", return_value=services):
            self.assertEqual(search(), ["Critical Service (LenovoVantageService)",
                                        "Legion Space Helper (SomeService)"])


# ---- damaged, locked and unsaved files --------------------------------------------------------

class TestDamagedJournal(TroubleBase):
    LINES = {"zeros": b"\0" * 300, "half a line": b'{"time": "2026-12-24T13:2', "nonsense": b"\xff\xfe\x80",
             "not an entry": b"[1, 2]", "a number": b"42", "endless brackets": b"[" * 100_000}

    def setUp(self):
        super().setUp()
        self.hw.set_mode("quiet")
        self.hw.set_mode("performance")

    def test_the_other_entries_are_still_shown(self):
        good = journal.JOURNAL.read_bytes()
        for name, line in self.LINES.items():
            with self.subTest(name):
                journal.JOURNAL.write_bytes(good + line)                 # the power cut came last
                self.assertEqual(self.requested(), [1, 3])
                self.assertEqual([e["requested"] for e in self.svc.journal(50)], [1, 3])
                journal.JOURNAL.write_bytes(line + b"\r\n" + good)       # or some time ago
                self.assertEqual(self.requested(), [1, 3])

    def test_the_next_entry_is_not_lost_with_it(self):
        good = journal.JOURNAL.read_bytes()
        for name, line in self.LINES.items():
            with self.subTest(name):
                journal.JOURNAL.write_bytes(good + line)
                journal.record("set_power_mode", "power_mode", 3, 2, 2)
                self.assertEqual(self.requested(), [1, 3, 2])

    def test_damaged_lines_do_not_count(self):
        with journal.JOURNAL.open("ab") as f:
            f.write(b"\0\r\n" * 40)
        self.assertEqual(self.requested(2), [1, 3])

    def test_a_whole_journal_gets_no_empty_lines(self):
        lines = journal.JOURNAL.read_bytes().split(b"\n")
        self.assertEqual([bool(line.strip()) for line in lines], [True, True, False])


class TestHeatComesFirst(TroubleBase):
    """At 98 C in Custom mode, the watchdog goes back to Balanced after three readings."""

    def setUp(self):
        super().setUp()
        self.hot_in_custom_mode()

    def assert_cooled_down(self, errors=()):
        self.assertEqual(self.rounds(3), list(errors))
        self.assertEqual(self.wmi.mode, BALANCED)
        self.assertIn("98 C", self.hw.last_alert[1])         # the app shows it

    def test_with_a_damaged_journal(self):
        for name, line in TestDamagedJournal.LINES.items():
            with self.subTest(name):
                self.hot_in_custom_mode()
                journal.JOURNAL.write_bytes(line)
                self.assert_cooled_down()
                self.assertEqual([e["action"] for e in journal.tail(9)],
                                 ["external_mode_change", "watchdog_revert"])

    def test_with_damaged_originals(self):
        for name, content in DAMAGE.items():
            with self.subTest(name):
                self.hot_in_custom_mode()
                safety.SNAPSHOT.write_bytes(content)
                self.assert_cooled_down()

    def test_if_the_notes_for_history_fail(self):
        with mock.patch.object(self.hw, "_note_mode", side_effect=ValueError("no idea")):
            self.assertEqual(self.rounds(2), ["no idea"] * 2)        # for the service's log
            self.assertIsNotNone(self.hw.watchdog_tick())
        self.assertEqual(self.wmi.mode, BALANCED)

    def test_on_a_full_disk(self):
        full = OSError(28, "No space left on device")
        with mock.patch.object(safety, "remember_original", side_effect=full):
            self.assert_cooled_down()

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_with_locked_files(self):
        self.hw.set_mode("balanced")                                 # both files exist now
        self.hot_in_custom_mode()
        with locked(journal.JOURNAL, safety.SNAPSHOT):
            self.rounds(3)
            self.assertEqual(self.wmi.mode, BALANCED)
            self.assertIn("98 C", self.hw.last_alert[1])
        self.rounds(1)
        self.assertEqual(journal.tail(1)[0]["action"], "watchdog_revert")

    def test_if_the_search_for_lenovo_software_fails(self):
        safety.running_conflicts = mock.Mock(side_effect=OSError("Windows does not answer"))
        self.assert_cooled_down()
        self.assertIn("Windows does not answer", str(journal.tail(1)[0]["conflicts"]))

    def test_everyone_else_still_needs_both_checks(self):
        """What the watchdog may leave out, the buttons may not."""
        with mock.patch.object(safety, "remember_original", side_effect=OSError(28, "disk full")), \
                self.assertRaises(OSError):
            self.hw.set_mode("quiet")
        safety.running_conflicts = mock.Mock(side_effect=OSError("Windows does not answer"))
        with self.assertRaises(OSError):
            self.hw.set_mode("quiet")
        self.assertEqual(self.wmi.writes, [])


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class TestLockedJournal(TroubleBase):
    """Any program may read the journal, and that is enough to keep it locked. It must not hide a
    change like that. A full disk is the same trouble without bad intent."""

    def setUp(self):
        super().setUp()
        self.svc.set_mode("quiet")

    def lock_during(self, method):
        """The program waits until the firmware carries out the change. Returns the lock."""
        lock, call = locked(journal.JOURNAL), self.wmi.call

        def and_lock(cls, name, **kw):
            if name == method:
                self.wmi.call = call
                lock.__enter__()
            return call(cls, name, **kw)
        self.wmi.call = and_lock
        return lock

    def test_no_change_while_it_is_locked(self):
        with locked(journal.JOURNAL):
            for change in (lambda: self.svc.set_mode("performance"), lambda: self.svc.set_fn_lock(True),
                           self.svc.vantage_pause):
                with self.assertRaises(RuntimeError) as cm:
                    change()
                self.assertRegex(str(cm.exception), "^Nothing was changed.*journal")
        self.assertEqual((self.wmi.mode, self.fw.fn, self.ctl.calls), (QUIET, False, []))
        self.assertEqual(self.svc.set_mode("performance")["status"], "applied")

    def test_locked_in_the_middle_of_a_change(self):
        lock = self.lock_during("SetSmartFanMode")
        try:
            self.assertEqual(self.svc.set_mode("performance")["status"], "applied")   # as it is
            self.assertIn("journal.jsonl", self.rounds(1)[0])                         # for the log
            with self.assertRaises(RuntimeError):
                self.svc.set_mode("balanced")
            self.assertEqual(self.wmi.mode, 3)
        finally:
            lock.__exit__(None, None, None)
        self.assertEqual(self.requested(), [1])
        self.assertEqual(self.rounds(1), [])                 # nobody has to change anything for it
        self.assertEqual(self.requested(), [1, 3])
        self.assertEqual(self.svc.set_mode("balanced")["status"], "applied")
        self.assertEqual(self.requested(), [1, 3, 2])

    def test_locked_only_behind_its_end(self):
        """Then it can still be opened. That it cannot be written shows only after the change."""
        import msvcrt
        with journal.JOURNAL.open("rb") as other:
            other.seek(0, os.SEEK_END)
            msvcrt.locking(other.fileno(), msvcrt.LK_NBLCK, 1 << 20)
            self.assertEqual(self.svc.set_mode("performance")["status"], "applied")
            with self.assertRaises(RuntimeError):
                self.svc.set_mode("balanced")
            self.assertEqual(self.wmi.mode, 3)
        self.assertEqual(self.requested(), [1])
        self.assertEqual(self.svc.set_mode("balanced")["status"], "applied")
        self.assertEqual(self.requested(), [1, 3, 2])

    def test_entries_do_not_pile_up_meanwhile(self):
        with locked(journal.JOURNAL), mock.patch.object(journal, "MAX_WAITING", 5):
            for n in range(20):
                journal.record("set_feature", "gpu_tgp", None, n, None, status="blocked")
        self.assertEqual(self.rounds(1), [])
        self.assertEqual(self.requested(), [1, 0, 1, 2, 3, 4])

    def test_vantage_can_always_be_resumed(self):
        self.svc.vantage_pause()
        with locked(journal.JOURNAL):
            self.assertEqual([e["status"] for e in self.svc.vantage_resume()], ["applied"] * 2)
        self.assertEqual(self.ctl.svc[tv.VANTAGE]["state"], "running")


class TestDamagedOriginals(TroubleBase):
    """snapshot.json: how the laptop was set before LOQsmith's first change, for Restore."""

    def setUp(self):
        super().setUp()
        self.wmi.table = {key: [2, 3, 4, 5, 6, 7, 8, 8, 8, 8] for key in self.wmi.table}
        safety.SNAPSHOT.write_bytes(DAMAGE["half of it"])
        self.aside = safety.SNAPSHOT.with_name("snapshot.json.damaged")

    def test_everything_is_still_shown(self):
        for name, content in DAMAGE.items():
            with self.subTest(name):
                safety.SNAPSHOT.write_bytes(content)
                self.assertEqual(self.svc.state()["mode"], BALANCED)
                # the only floor for curves that is left; it is never below Lenovo's own
                self.assertEqual(self.svc.details()["fan"]["baseline"], self.wmi.table[(1, 1)])

    def test_a_change_works_and_history_says_what_was_lost(self):
        for name, content in DAMAGE.items():
            with self.subTest(name):
                safety.SNAPSHOT.write_bytes(content)
                journal.JOURNAL.unlink(missing_ok=True)
                self.wmi.mode = BALANCED
                self.assertEqual(self.svc.set_mode("quiet")["status"], "applied")
                self.assertEqual(self.aside.read_bytes(), content)       # someone may read it
                self.assertEqual(safety.load_snapshot()["values"], {"power_mode": BALANCED})
                lost, change = journal.tail(9)
                self.assertEqual((lost["action"], lost["status"]), ("originals_lost", "failed"))
                self.assertIn(self.aside.name, lost["error"])
                self.assertEqual(change["requested"], QUIET)

    def test_restore_says_why_it_cannot(self):
        before = safety.SNAPSHOT.read_bytes()
        with self.assertRaises(RuntimeError) as cm:
            self.svc.restore()
        self.assertNotIsInstance(cm.exception, WmiError)
        self.assertIn("damaged", str(cm.exception))
        self.assertIn("restore --factory", str(cm.exception))
        self.assertEqual((self.wmi.writes, self.fw.battery_writes()), ([], []))
        self.assertEqual(safety.SNAPSHOT.read_bytes(), before)

    def test_restoring_the_firmwares_own_values_needs_no_originals(self):
        self.wmi.mode, self.wmi.custom[(2, 1)] = power.CUSTOM, 15
        results = self.svc.restore(factory=True)
        self.assertEqual(self.wmi.custom[(2, 1)], self.wmi.defaults[(2, 1, 0xFF)])
        self.assertEqual(self.wmi.mode, BALANCED)
        self.assertTrue(all(journal.status_of(e) in ("applied", "noop") for e in results))

    def test_a_locked_file_is_not_taken_for_a_damaged_one(self):
        with mock.patch.object(Path, "read_text", side_effect=PermissionError(13, "in use")), \
                self.assertRaises(OSError):
            self.hw.set_mode("quiet")
        self.assertFalse(self.aside.exists())
        self.assertEqual(self.wmi.writes, [])


class TestFilesAreReplaced(TroubleBase):
    """Saved in one step: after a power cut there is the old file or the new one, never half."""

    def cut_short(self, save):
        """The power goes out right before the last step."""
        with mock.patch("os.replace", side_effect=OSError("the power went out")), \
                contextlib.suppress(OSError):
            save()

    def test_the_originals(self):
        self.hw.set_mode("quiet")
        before = safety.SNAPSHOT.read_bytes()
        self.cut_short(lambda: self.hw.set_fn_lock(True))
        self.assertEqual(safety.SNAPSHOT.read_bytes(), before)
        self.assertFalse(self.fw.fn)                         # not saved, so not changed
        self.hw.set_fn_lock(True)                            # what was left behind is no trouble
        self.assertEqual(safety.load_snapshot()["values"], {"power_mode": 2, "fn_lock": False})

    def test_the_fan_format(self):
        self.hw.fan_verify()
        fans.VERIFIED.write_bytes(b'{"bios": "an older one"}')
        self.cut_short(self.hw.fan_verify)
        self.assertEqual(fans.VERIFIED.read_bytes(), b'{"bios": "an older one"}')

    def test_how_vantage_was_set(self):
        self.cut_short(self.hw.vantage_pause)
        self.assertFalse((journal.STATE_DIR / vantage.RECORD).exists())
        self.assertEqual(self.ctl.calls, [])                 # not saved, so not changed

    def test_the_content_is_on_the_disk_before_the_name(self):
        """Without the first step, Windows may save the new name first, and it leads to zeros."""
        steps = []
        with mock.patch("os.fsync", lambda _fd: steps.append("content")), \
                mock.patch("os.replace", lambda *_: steps.append("name")):
            self.hw.set_mode("quiet")
        self.assertEqual(steps, ["content", "name"])


# ---- a lost connection ------------------------------------------------------------------------

class Properties(list):
    def __call__(self, name):
        found = next((p for p in self if p.Name == name), None)
        if found is None:
            found = types.SimpleNamespace(Name=name, Value=None)
            self.append(found)
        return found


class Row:
    """An object from WMI, as pywin32 shows it."""

    def __init__(self, link, cls, values):
        self.link, self.cls = link, cls
        self.Properties_ = Properties(types.SimpleNamespace(Name=k, Value=v)
                                      for k, v in values.items())

    def SpawnInstance_(self):
        return self

    def ExecMethod_(self, method, given=None):
        self.link.check()
        out = self.link.wmi.call(self.cls, method,
                                 **{p.Name: p.Value for p in (given.Properties_ if given else ())})
        if method == self.link.windows.lose_the_answer_to:
            self.link.windows.restart()
            self.link.check()
        return Row(self.link, self.cls, out) if out else None


class Connection:
    def __init__(self, windows):
        self.windows, self.wmi, self.dead = windows, windows.wmi, False

    def check(self):
        if self.dead:
            raise OSError("The RPC server is unavailable.")

    def InstancesOf(self, cls):
        self.check()
        try:
            rows = self.wmi.instances(cls)
        except KeyError:
            rows = [{}]                                      # a class that only has methods
        return [Row(self, cls, row) for row in rows]

    def Get(self, cls):
        self.check()

        def method(name):
            names = self.wmi.in_params(cls, name)
            return types.SimpleNamespace(InParameters=Row(self, cls, dict.fromkeys(names)))
        return types.SimpleNamespace(Methods_=method)

    def ExecNotificationQuery(self, _query):
        self.check()
        return self

    def NextEvent(self, _timeout_ms):
        self.check()
        if not self.windows.events:
            raise OSError("0x80043001 Timed out")
        return Row(self, "event", self.windows.events.pop())


class WindowsManagement:
    """Windows' WMI service in front of the simulated firmware. A connection made before a
    restart is dead for good."""

    def __init__(self, wmi):
        self.wmi, self.running, self.connections, self.events = wmi, True, [], []
        self.lose_the_answer_to = None

    def ConnectServer(self, _computer, _namespace):
        if not self.running:
            raise OSError("The service has not been started.")
        self.connections.append(Connection(self))
        return self.connections[-1]

    def restart(self):
        for connection in self.connections:
            connection.dead = True


class TestLostConnection(TroubleBase):
    def setUp(self):
        super().setUp()
        self.windows = WindowsManagement(self.wmi)
        patch = mock.patch.object(wmi_client.win32com.client, "Dispatch", lambda *_: self.windows)
        patch.start()
        self.addCleanup(patch.stop)
        self.hw = Hardware(wmi_factory=WmiClient, bios_factory=lambda: "PQCN31WW",
                           energy_factory=lambda: self.drv, services_factory=lambda: self.ctl)

    def test_the_watchdog_goes_on(self):
        self.assertEqual(self.rounds(2), [])
        self.hot_in_custom_mode()
        self.windows.restart()
        self.assertEqual(len(self.rounds(4)), 1)             # one lost round, then three readings
        self.assertEqual(self.wmi.mode, BALANCED)
        self.assertEqual(len(self.windows.connections), 2)

    def test_while_it_is_down_and_afterwards(self):
        self.hw.state()
        self.windows.running = False
        self.windows.restart()
        for _ in range(3):
            with self.assertRaises(WmiError):
                self.hw.state()
        # not even Windows' own helper for WMI starts: still an error everyone here expects
        with mock.patch.object(wmi_client.win32com.client, "Dispatch", side_effect=OSError("no")), \
                self.assertRaises(WmiError):
            self.hw.state()
        self.windows.running = True
        self.assertEqual(self.hw.state()["mode"], BALANCED)

    def test_a_change_is_never_sent_twice(self):
        self.hw.state()
        self.windows.lose_the_answer_to = "SetSmartFanMode"  # the firmware did it all the same
        with self.assertRaises(WmiError):
            self.hw.set_mode("quiet")
        self.assertEqual(self.wmi.writes, [("mode", QUIET)])
        self.assertEqual(self.hw.state()["mode"], QUIET)

    def test_every_kind_of_question_gets_a_new_connection(self):
        w = WmiClient()
        self.windows.events = [{"mode": 1}, {"mode": 2}]
        questions = {
            "call": lambda: w.call(power.GZ, "GetCPUTemp"),
            "instances": lambda: w.instances("BatteryCycleCount"),
            "in_params": lambda: w.in_params(power.GZ, "SetSmartFanMode"),
            "next_event": lambda: w.next_event("LENOVO_GAMEZONE_THERMAL_MODE_EVENT", 10)}
        for name, ask in questions.items():
            with self.subTest(name):
                self.assertTrue(ask())
                self.windows.restart()
                with self.assertRaises(WmiError):
                    ask()
                self.assertTrue(ask())
        self.assertFalse(self.windows.events)

    def test_waiting_in_vain_for_an_event_is_no_failure(self):
        w = WmiClient()
        for _ in range(3):
            self.assertIsNone(w.next_event("LENOVO_GAMEZONE_THERMAL_MODE_EVENT", 10))
        self.assertEqual(len(self.windows.connections), 1)

    def test_no_new_connection_from_another_thread(self):
        w = WmiClient()
        self.windows.restart()
        with self.assertRaises(WmiError):
            w.call(power.GZ, "GetCPUTemp")
        errors = []

        def other():
            try:
                w.call(power.GZ, "GetCPUTemp")
            except WmiError as e:
                errors.append(str(e))
        t = threading.Thread(target=other)
        t.start()
        t.join()
        self.assertIn("different thread", errors[0])
        self.assertEqual(len(self.windows.connections), 1)


class TestNotRememberedForGood(TroubleBase):
    def test_which_screen_is_built_in(self):
        """A failure meant the main screen for good, and that can be an external one."""
        with mock.patch.object(self.wmi, "instances", side_effect=WmiError("not ready yet")):
            self.assertEqual(self.hw.panel_ids(), [])
        self.assertEqual(self.hw.panel_ids(), ["BOE0C29"])

    def test_the_energy_driver_is_opened_again(self):
        """Windows can replace a driver while LOQsmith runs; the old handle is dead then."""
        opened = []

        def open_driver(*_):
            handle = types.SimpleNamespace(dead=False, closed=False)
            handle.Close = lambda: setattr(handle, "closed", True)
            opened.append(handle)
            return handle

        def ask(handle, code, value):
            if handle.dead:
                raise OSError("The handle is invalid.")
            return self.fw(code, value)
        win32file = types.SimpleNamespace(
            CreateFile=open_driver, FILE_SHARE_READ=1, FILE_SHARE_WRITE=2, OPEN_EXISTING=3,
            FILE_ATTRIBUTE_NORMAL=128)
        driver = energy.EnergyDriver()
        with mock.patch.dict(sys.modules, win32file=win32file), mock.patch.object(energy, "_ioctl", ask):
            self.assertEqual(driver.battery_mode(), "conservation")
            opened[0].dead = True
            with self.assertRaises(OSError):
                driver.battery_mode()
            self.assertEqual(driver.battery_mode(), "conservation")
        self.assertEqual([h.closed for h in opened], [True, False])


if __name__ == "__main__":
    unittest.main()
