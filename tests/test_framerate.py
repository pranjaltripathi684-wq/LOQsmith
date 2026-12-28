# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""FPS counter: PresentMon's output, the numbers, starting and stopping it, the service
operation, the overlay and `loqsmith fps`.

PresentMon itself is simulated: it needs admin rights and a program that draws. HEADER is
what v2.6.1 prints for LOQsmith's command line (from its source, CsvOutput.cpp).
"""
import hashlib
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import test_cli as tc  # noqa: E402  (CliBase)
import test_devices as td  # noqa: E402  (Windows stubs, fake firmware, Loopback)
from loqsmith import framerate as fr  # noqa: E402
from loqsmith.service import check, protocol  # noqa: E402
from loqsmith.service.client import ServiceHardware, read_fps  # noqa: E402

try:
    from PySide6.QtWidgets import QApplication
    from loqsmith import display
    from loqsmith.gui.app import TrayApp
    from loqsmith.gui.backend import Backend
    from loqsmith.gui.overlay import GRAPH_H, Overlay, graph_points, rows_for
except ImportError:  # pragma: no cover
    QApplication = None

HEADER = (b"Application,ProcessID,SwapChainAddress,PresentRuntime,SyncInterval,PresentFlags,"
          b"AllowsTearing,PresentMode,TimeInMs,MsBetweenSimulationStart,MsBetweenPresents,"
          b"MsBetweenDisplayChange,MsInPresentAPI,MsRenderPresentLatency,MsUntilDisplayed,"
          b"CPUStartTimeInMs,MsBetweenAppStart,MsCPUBusy,MsCPUWait,MsAnimationError,"
          b"AnimationTime,MsFlipDelay\r\n")


def row(app="game.exe", pid=100, ms="10.0000", chain="0x1F", runtime="DXGI") -> bytes:
    return (f"{app},{pid},{chain},{runtime},0,512,1,Hardware: Independent Flip,1.0,NA,{ms},"
            "NA,0.1,0.2,NA,0.5,0.0000,0.0000,0.0000,NA,NA,NA\r\n").encode("latin-1")


class FakePresentMon:
    """Stands in for framerate.Running: prints what the test puts in `out`."""

    def __init__(self):
        self.out: queue.Queue = queue.Queue()
        self.ended = 0

    def lines(self):
        while (line := self.out.get(timeout=5)) is not None:
            yield line

    def exit(self):
        self.out.put(None)

    def end(self):
        self.ended += 1
        self.exit()
        return 1


class Base(unittest.TestCase):
    """An FpsMonitor with a fake clock. Its reader runs on a real thread, as in the
    service; the idle check is called by hand."""

    def setUp(self):
        self.now = 1000.0
        self.started, self.cleanups, self.logged = [], [], []
        self.problem = None
        self.launch_error = None
        self.monitor = fr.FpsMonitor(
            exe=Path("PresentMon.exe"), check=lambda: self.problem, launch=self.launch,
            cleanup=lambda: self.cleanups.append(self.now), clock=lambda: self.now,
            spawn=self.spawn, log=self.logged.append)
        self.addCleanup(self.finish)

    def launch(self, _exe):
        if self.launch_error:
            raise self.launch_error
        self.started.append(FakePresentMon())
        return self.started[-1]

    def spawn(self, target, name):
        if name != "presentmon-idle":
            threading.Thread(target=target, daemon=True).start()

    def finish(self):
        for p in self.started:
            p.exit()

    def until(self, condition):
        end = time.monotonic() + 5
        while not condition():
            self.assertLess(time.monotonic(), end, "timed out")
            time.sleep(0.005)

    def feed(self, *lines):
        out = self.started[-1].out
        for line in lines:
            out.put(line)
        self.until(out.empty)
        time.sleep(0.02)                     # the last line is out of the queue: let it land

    def ask(self, pid=100, exe="game.exe"):
        return self.monitor.query(pid, exe)


class TestCsv(unittest.TestCase):
    def read(self, *lines):
        reader = fr.CsvReader()
        return reader, [r for r in map(reader.feed, lines) if r]

    def test_rows(self):
        _, rows = self.read(HEADER, row(ms="6.9444"))
        self.assertEqual(rows, [("game.exe", 100, "0x1F", "DXGI", 6.9444)])

    def test_program_name_with_commas(self):
        _, rows = self.read(HEADER, row(app="Fast, Faster, Go.exe"))
        self.assertEqual(rows[0][:2], ("Fast, Faster, Go.exe", 100))

    def test_values_that_are_not_frames_are_skipped(self):
        _, rows = self.read(HEADER, *[row(ms=v) for v in ("NA", "0.0000", "-1", "nan", "inf", "")],
                            row(pid="x"), b"garbage\r\n", b"\r\n", b"\xff\xfe,1\r\n", row())
        self.assertEqual(len(rows), 1)

    def test_warnings_before_the_header_and_errors_win(self):
        reader, rows = self.read(
            b"warning: a trace session named \"LOQsmith_FPS\" is already running\r\n",
            b"error: failed to start trace session: access denied.\r\n",
            b"warning: something else\r\n")
        self.assertEqual(rows, [])
        self.assertIn("access denied", reader.message)
        reader, rows = self.read(b"warning: old session\r\n", HEADER, row())
        self.assertEqual(len(rows), 1)

    def test_missing_column_says_so(self):
        reader = fr.CsvReader()
        with self.assertRaisesRegex(ValueError, "MsBetweenPresents"):
            reader.feed(HEADER.replace(b"MsBetweenPresents", b"FrameTime"))


class TestNumbers(unittest.TestCase):
    def test_fps_is_the_average_over_the_last_second_of_frames(self):
        self.assertAlmostEqual(fr.fps_of([100.0] * 50 + [1000 / 144] * 144), 144, delta=0.5)
        self.assertAlmostEqual(fr.fps_of([20.0] * 5), 50)
        self.assertIsNone(fr.fps_of([]))

    def test_one_percent_low(self):
        self.assertEqual(fr.low1_of([10.0] * 990 + [50.0] * 10), 100.0)
        self.assertEqual(fr.low1_of([10.0] * 989 + [50.0] * 11), 20.0)
        self.assertIsNone(fr.low1_of([10.0] * 99))            # too few to say

    def test_graph_keeps_a_single_stutter_and_its_place(self):
        graph = fr.graph_of([10.0] * 500 + [80.0] + [10.0] * 200)
        self.assertEqual(max(graph), 80.0)
        self.assertEqual(len(graph) - 1 - max(i for i, v in enumerate(graph) if v == 80.0), 20)
        self.assertLessEqual(len(fr.graph_of([1.0] * 20_000)), fr.GRAPH_POINTS)
        self.assertEqual(set(fr.graph_of([500.0] * 40)), {500.0})      # no holes at 2 FPS
        self.assertEqual(fr.graph_of([]), [])

    def test_a_chain_keeps_20_seconds_and_a_pause_starts_over(self):
        chain = fr.Chain("game.exe", 1, "DXGI")
        for i in range(5000):
            chain.add(10.0, i)
        self.assertEqual(len(chain.frames), 2000)
        chain.add(45_000.0, 0)                                # alt-tabbed for 45 s
        self.assertEqual(list(chain.frames), [])
        for i in range(fr.MAX_FRAMES + 50):
            chain.add(0.1, i)
        self.assertLessEqual(len(chain.frames), fr.MAX_FRAMES)


class TestMonitor(Base):
    def test_first_request_starts_it_and_frames_give_a_result(self):
        r = self.ask()
        self.assertEqual((r["status"], r["detail"]), ("waiting", "PresentMon is starting"))
        self.feed(HEADER, *[row(ms="8.0")] * 200)
        r = self.ask()
        self.assertEqual((r["status"], r["fps"], r["low1"]), ("ok", 125.0, 125.0))
        self.assertEqual((r["exe"], r["pid"], r["runtime"]), ("game.exe", 100, "DXGI"))
        self.assertEqual(len(self.started), 1)               # one PresentMon for every request

    def test_picks_the_process_else_the_busiest_of_the_same_program(self):
        self.ask()
        self.feed(HEADER, *[row(pid=1, ms="20")] * 60, *[row("chrome.exe", 2, "20")] * 60,
                  *[row("chrome.exe", 3, "10")] * 60, *[row("other.exe", 4, "5")] * 60)
        self.assertEqual(self.ask(1, "game.exe")["fps"], 50.0)
        self.assertEqual(self.ask(2, "chrome.exe")["pid"], 2)
        self.assertEqual(self.ask(999, "Chrome.EXE")["pid"], 3)      # window has no frames
        self.now += 1
        self.assertEqual(self.ask(999, "notepad.exe")["status"], "waiting")

    def test_busiest_swap_chain_of_a_process(self):
        self.ask()
        self.feed(HEADER, *[row(ms="100", chain="0xA")] * 20, *[row(ms="10", chain="0xB")] * 20)
        self.assertEqual(self.ask()["fps"], 100.0)

    def test_a_program_that_stops_drawing_has_no_frame_rate(self):
        self.ask()
        self.feed(HEADER, *[row()] * 50)
        self.now += fr.STALE_S + 3
        r = self.ask()
        self.assertEqual(r["status"], "waiting")
        self.assertIn("game.exe is not drawing", r["detail"])

    def test_stops_30_seconds_after_the_last_request(self):
        """10 were too few: on 25 Dec 2026 a game kept the laptop so busy that the app asked
        only every 11 to 26 seconds, and each new start cost it more values."""
        self.ask()
        self.now += 26
        self.assertFalse(self.monitor.stop_if_idle())
        self.ask()
        self.now += 29
        self.assertFalse(self.monitor.stop_if_idle())
        self.now += 1
        self.assertTrue(self.monitor.stop_if_idle())
        self.assertEqual(self.started[0].ended, 1)
        self.assertEqual(len(self.cleanups), 1)              # its ETW session is ended too
        self.assertFalse(self.monitor.stop_if_idle())
        self.assertEqual(self.ask()["status"], "waiting")    # not a failure: starts again
        self.assertEqual(len(self.started), 2)

    def test_does_not_start_again_until_the_old_session_is_gone(self):
        self.ask()
        self.now += fr.IDLE_STOP_S
        seen = []
        self.monitor._cleanup = lambda: seen.append((self.ask()["status"], len(self.started)))
        self.monitor.stop_if_idle()
        self.assertEqual(seen, [("waiting", 1)])             # asked meanwhile: wait, no start
        self.ask()
        self.assertEqual(len(self.started), 2)

    def test_a_crash_is_reported_and_retried_after_30_seconds(self):
        self.ask()
        self.feed(b"error: failed to start trace session: access denied.\r\n")
        self.started[0].exit()
        self.until(lambda: self.monitor._state == "idle")
        r = self.ask()
        self.assertEqual((r["status"], r["reason"]), ("off", "PresentMon stopped"))
        self.assertIn("access denied", r["detail"])
        self.assertEqual(len(self.cleanups), 1)
        self.now += fr.RETRY_S - 1
        self.ask()
        self.assertEqual(len(self.started), 1)
        self.now += 1
        self.assertEqual(self.ask()["status"], "waiting")
        self.assertEqual(len(self.started), 2)

    def test_odd_output_turns_it_off_instead_of_raising(self):
        self.ask()
        self.started[0].out.put(b"Application,Nothing,Useful\r\n")
        self.until(lambda: self.monitor._state == "idle")
        self.assertIn("no ProcessID", self.ask()["detail"])

    def test_problems_are_never_started(self):
        self.problem = ("wrong file", "not the pinned release")
        self.assertEqual(self.ask(), {"status": "off", "reason": "wrong file",
                                      "detail": "not the pinned release"})
        self.assertEqual(self.started, [])
        self.assertFalse(self.monitor.ready()["ready"])
        self.problem = None
        self.now += fr.RETRY_S
        self.assertEqual(self.ask()["status"], "waiting")    # fixed: works without a restart
        self.assertTrue(self.monitor.ready()["ready"])

    def test_checked_before_every_start(self):
        self.ask()
        self.now += fr.IDLE_STOP_S
        self.monitor.stop_if_idle()
        self.problem = ("wrong file", "changed since")
        self.assertEqual(self.ask()["status"], "off")
        self.assertEqual(len(self.started), 1)

    def test_launch_failure(self):
        self.launch_error = OSError("blocked by antivirus")
        r = self.ask()
        self.assertEqual(r["reason"], "could not start")
        self.assertIn("blocked by antivirus", r["detail"])

    def test_leftover_session_is_ended_at_service_start(self):
        self.monitor.clean_leftovers()
        self.until(lambda: self.monitor._state == "idle")
        self.assertEqual(len(self.cleanups), 1)
        self.assertEqual(self.started, [])

    def test_tries_again_until_the_session_is_gone(self):
        answers = [OSError("busy"), OSError("busy"), True]

        def cleanup():
            self.cleanups.append(self.monitor._state)
            answer = answers.pop(0)
            if answer is not True:
                raise answer
        self.monitor._cleanup = cleanup
        self.ask()
        self.now += fr.IDLE_STOP_S
        with mock.patch.object(fr, "CLEANUP_PAUSES_S", (0, 0, 0)):
            self.monitor.stop_if_idle()
        self.assertEqual(self.cleanups, ["stopping"] * 3)    # nothing new may start meanwhile
        self.assertEqual(self.monitor._state, "idle")
        self.assertFalse([m for m in self.logged if "could not" in m], self.logged)

    def test_a_session_that_stays_is_logged_and_stops_nothing(self):
        self.monitor._cleanup = mock.Mock(side_effect=OSError("access denied"))
        self.ask()
        self.now += fr.IDLE_STOP_S
        with mock.patch.object(fr, "CLEANUP_PAUSES_S", (0, 0)):
            self.monitor.stop_if_idle()
        self.assertEqual(self.monitor._cleanup.call_count, 3)
        self.assertEqual(len([m for m in self.logged if "access denied" in m]), 1)
        self.assertEqual(self.ask()["status"], "waiting")    # the next one replaces it
        self.assertEqual(len(self.started), 2)

    def test_idle_stop_with_real_threads_and_time(self):
        with mock.patch.object(fr, "IDLE_STOP_S", 0.05):
            monitor = fr.FpsMonitor(exe=Path("x"), check=lambda: None, launch=self.launch,
                                    cleanup=lambda: self.cleanups.append(1))
            monitor.query(1, "a.exe")
            self.until(lambda: monitor._state == "idle")
        self.assertEqual((self.started[0].ended, self.cleanups), (1, [1]))
        self.assertIsNone(monitor._failure)

    def test_memory_is_bounded(self):
        self.ask()
        self.feed(HEADER, *[row(pid=i, chain=hex(i)) for i in range(1, fr.MAX_CHAINS + 40)])
        self.until(lambda: (fr.MAX_CHAINS + 39, hex(fr.MAX_CHAINS + 39)) in self.monitor._chains)
        self.assertEqual(len(self.monitor._chains), fr.MAX_CHAINS)


class TestPinnedFile(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.exe = Path(tmp.name) / "tools" / "PresentMon.exe"
        self.exe.parent.mkdir()
        self.exe.write_bytes(b"the real thing")
        self.sha = hashlib.sha256(b"the real thing").hexdigest()
        self.audited = []
        self.protected = True

    def audit(self, paths):
        self.audited += paths
        return {"protected": self.protected, "weak": {}, "error": None}

    def problem(self):
        found = fr.problem_with(self.exe, self.audit, self.sha)
        return found and found[0]

    def test_right_file(self):
        self.assertIsNone(self.problem())
        self.assertEqual(self.audited, [self.exe.parent, self.exe])

    def test_changed_missing_or_writable_file(self):
        for protected in (False, None):                      # None: could not be checked
            self.protected = protected
            self.assertEqual(self.problem(), "not protected")
        self.protected = True
        self.exe.write_bytes(b"the real thing!")
        self.assertEqual(self.problem(), "wrong file")
        self.exe.unlink()
        self.assertEqual(self.problem(), "not installed")

    def test_the_pin_and_the_command_line(self):
        self.assertRegex(fr.SHA256, r"^[0-9a-f]{64}$")
        self.assertTrue(fr.URL.startswith(
            "https://github.com/GameTechDev/PresentMon/releases/download/v" + fr.VERSION))
        self.assertEqual(" ".join(fr.ARGS),
                         "--output_stdout --session_name LOQsmith_FPS --stop_existing_session "
                         "--no_track_gpu --no_track_input --exclude dwm.exe")

    def test_installer_and_uninstaller_use_the_same_names(self):
        scripts = Path(__file__).resolve().parents[1] / "scripts"
        install = (scripts / "install_service.ps1").read_text(encoding="utf-8")
        for text in (install, (scripts / "uninstall_service.ps1").read_text(encoding="utf-8")):
            self.assertIn(f"stop {fr.SESSION} -ets", text)
            self.assertIn("tools\\PresentMon.exe", text)
        self.assertNotIn(fr.SHA256, install)                 # written down once, in framerate


@unittest.skipUnless(sys.platform == "win32", "Windows job objects")
class TestRealProcess(unittest.TestCase):
    def test_closing_the_job_ends_the_process(self):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        job = fr.Job()
        job.assign(int(proc._handle))
        self.assertIsNone(proc.poll())
        job.close()
        proc.wait(10)

    def test_running_passes_on_output_and_ends(self):
        # Python stands in for PresentMon: it refuses the first option and exits
        run = fr.Running(Path(sys.executable))
        text = b"".join(run.lines()).decode()
        self.assertIn("output_stdout", text)
        self.assertNotEqual(run.end(), 0)


@unittest.skipUnless(sys.platform == "win32", "Windows' event tracing")
class TestSession(unittest.TestCase):
    """Ending an event-tracing session on the real Windows, never one that is in use."""

    def setUp(self):
        self.name = f"LOQsmith_test_{os.getpid()}"
        no_program = mock.patch.object(subprocess, "Popen", side_effect=AssertionError(
            "a program needs time to start, and on a busy PC too much"))
        no_program.start()
        self.addCleanup(no_program.stop)

    def start(self) -> int:
        """Start a real one, as PresentMon does, and return Windows' error code."""
        import ctypes
        from ctypes import wintypes
        start = ctypes.WinDLL("advapi32").StartTraceW
        start.argtypes = [ctypes.POINTER(ctypes.c_uint64), wintypes.LPCWSTR, ctypes.c_void_p]
        start.restype = wintypes.ULONG
        properties = ctypes.create_string_buffer(120 + 2 * 1024)     # EVENT_TRACE_PROPERTIES, name
        numbers = ctypes.cast(properties, ctypes.POINTER(ctypes.c_uint32))
        for at, value in {0: len(properties), 10: 1, 11: 0x20000,    # clock, "has a session"
                          12: 64, 13: 2, 14: 4, 16: 0x100,           # buffers, in real time
                          29: 120}.items():
            numbers[at] = value
        return start(ctypes.byref(ctypes.c_uint64()), self.name, properties)

    def test_there_is_none(self):
        self.assertIs(fr.stop_session(self.name), False)

    def test_a_running_one_is_ended(self):
        code = self.start()
        if code == 5:
            self.skipTest("only administrators may start one")
        self.assertEqual(code, 0)
        self.assertIs(fr.stop_session(self.name), True)
        self.assertIs(fr.stop_session(self.name), False)             # it is really gone

    def test_what_windows_answers(self):
        for code, gone in ((0, True), (234, True), (4201, False)):   # 234: ended, but it had
            with mock.patch.object(fr, "_end_session", return_value=code):   # more to tell
                self.assertIs(fr.stop_session(self.name), gone)
        with mock.patch.object(fr, "_end_session", return_value=5), \
                self.assertRaises(PermissionError):
            fr.stop_session(self.name)


class TestService(Base):
    def setUp(self):
        super().setUp()
        self.dispatcher = protocol.Dispatcher(None, "test", frames=self.monitor)
        self.svc = ServiceHardware(td.Loopback(self.dispatcher))

    def test_through_the_protocol_without_touching_the_firmware(self):
        self.assertEqual(self.svc.fps(100, "game.exe")["status"], "waiting")
        self.feed(HEADER, *[row()] * 150)
        r = self.svc.fps(100, "game.exe")
        self.assertEqual((r["status"], r["fps"]), ("ok", 100.0))
        self.assertLess(len(json.dumps(r)), 2048)

    def test_bad_arguments_never_start_anything(self):
        for args in ({}, {"pid": 1}, {"exe": "a.exe"}, {"pid": -1, "exe": "a.exe"},
                     {"pid": True, "exe": "a.exe"}, {"pid": "1", "exe": "a.exe"},
                     {"pid": 2**32, "exe": "a.exe"}, {"pid": 1, "exe": ""},
                     {"pid": 1, "exe": "C:\\x\\a.exe"}, {"pid": 1, "exe": "../a.exe"},
                     {"pid": 1, "exe": "a.exe\n"}, {"pid": 1, "exe": 'a" --x'},
                     {"pid": 1, "exe": "a" * 256}, {"pid": 1, "exe": None},
                     {"pid": 1, "exe": "a.exe", "args": "--x"}):
            with self.subTest(args=args):
                raw = json.dumps({"v": 1, "op": "fps", "args": args}).encode()
                reply = json.loads(self.dispatcher.handle(raw, "test"))
                self.assertEqual(reply["error"]["kind"], "invalid")
        self.assertEqual(self.started, [])

    def test_ping_says_whether_it_is_ready(self):
        self.assertTrue(self.svc.ping()["fps"]["ready"])
        self.problem = ("not installed", "PresentMon is not installed.")
        self.assertEqual(self.svc.ping()["fps"],
                         {"ready": False, "detail": "PresentMon is not installed."})

    def test_service_without_a_monitor(self):
        svc = ServiceHardware(td.Loopback(protocol.Dispatcher(None, "test")))
        self.assertEqual(svc.fps(1, "a.exe")["status"], "off")
        self.assertNotIn("fps", svc.ping())

    def test_installer_check_warns_without_it(self):
        def run(ready):
            info = {"version": "x", "runtime": {"protected": True},
                    "fps": {"ready": ready, "detail": "PresentMon says hi."}}
            client = mock.Mock(call=lambda op: info if op == "ping" else {})
            lines = []
            return check.run_check(client, out=lines.append), "\n".join(lines)
        self.assertEqual(run(True)[0], 0)
        code, text = run(False)
        self.assertEqual(code, check.WARNING)
        self.assertIn("WARNING: no FPS counter. PresentMon says hi.", text)
        self.assertIn("Protected: only administrators", text)


class TestReadFps(unittest.TestCase):
    def test_every_way_it_can_fail_has_a_reason(self):
        front = lambda: (1, "a.exe")                         # noqa: E731
        self.assertEqual(read_fps(object(), front)["reason"], "needs the service")
        old = mock.Mock(fps=mock.Mock(side_effect=RuntimeError("unknown operation 'fps'")))
        self.assertEqual(read_fps(old, front)["reason"], "update the service")
        gone = mock.Mock(fps=mock.Mock(side_effect=RuntimeError("not running")))
        self.assertIn("not running", read_fps(gone, front)["detail"])
        self.assertEqual(read_fps(gone, lambda: None)["status"], "waiting")


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class TestOverlay(td.HardwareBase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_rows_say_why_there_is_no_frame_rate(self):
        self.assertEqual(rows_for({"fps": {"status": "off", "reason": "not installed"}})[0][:2],
                         ("FPS", "off: not installed"))
        self.assertEqual(rows_for({"fps": {"status": "waiting"}})[0][:2], ("FPS", "—"))

    def test_graph(self):
        points = graph_points([1000 / 60, 100 / 3, 0], 200, 30)
        self.assertEqual([round(x) for x, _ in points], [0, 100, 200])
        self.assertEqual([round(y) for _, y in points], [15, 0, 30])
        self.assertEqual(min(y for _, y in graph_points([5, 900, 5], 10, 30)), 0)   # clipped
        self.assertEqual(graph_points([5], 10, 30), [])
        overlay = Overlay()
        overlay.set_look("full", "top-left")
        overlay.update_state({})
        before = overlay.height()
        overlay.update_state({"fps": {"status": "ok", "fps": 60, "frames": [16.7] * 50}})
        self.assertGreater(overlay.height(), before + GRAPH_H)
        self.assertFalse(overlay.grab().isNull())
        overlay.update_state({"fps": {"status": "waiting"}})
        self.assertEqual(overlay.frames, [])

    def test_asks_only_while_the_overlay_shows(self):
        asked = []

        def fps(pid, exe):
            asked.append((pid, exe))
            return {"status": "ok", "fps": 144.0, "low1": 101.0, "frames": [7.0] * 100}
        self.hw.fps = fps
        tray = TrayApp(self.app, Backend(hardware=self.hw,
                                         display=display.Display(td.FakeDisplayApi()),
                                         foreground=lambda: (7, "game.exe")), use_tray=False)
        tray.rules_timer.stop()
        try:
            self.assertTrue(td.wait_for(self.app, lambda: tray.state.get("devices")))
            self.assertEqual(asked, [])
            tray.set_overlay(True)
            self.assertTrue(td.wait_for(self.app, lambda: tray.overlay.rows[0][:2]
                                        == ("FPS", "144   1% low 101")))
            self.assertEqual(asked[0], (7, "game.exe"))
            tray.set_overlay(False)
            self.assertTrue(td.wait_for(self.app, lambda: not tray.backend.fps_wanted))
            count = len(asked)
            tray._refresh.emit()
            self.assertTrue(td.wait_for(self.app, lambda: "fps" not in tray.state))
            self.assertEqual(len(asked), count)
        finally:
            tray.timer.stop()
            tray.overlay.hide()
            tray.thread.quit()
            tray.thread.wait(30000)


class TestCommandLine(tc.CliBase):
    OK = {"status": "ok", "fps": 143.6, "low1": 98.2, "exe": "game.exe", "runtime": "DXGI"}
    WAIT = {"status": "waiting", "detail": "PresentMon is starting"}

    def fps(self, *argv, answers=None):
        hw = mock.Mock(fps=mock.Mock(side_effect=answers or [self.OK] * 20))
        with mock.patch.object(tc.cli.time, "sleep"), \
                mock.patch.object(tc.cli.sysinfo, "foreground", return_value=(7, "game.exe")):
            return hw.fps, self.run_cli("fps", *argv, hw=hw)

    def test_waits_for_the_first_frames(self):
        asked, out = self.fps(answers=[self.WAIT, self.WAIT, self.OK])
        self.assertEqual(out.strip(), "game.exe  144 FPS   1% low 98   (DXGI)")
        asked.assert_called_with(7, "game.exe")

    def test_watch_and_app(self):
        asked, out = self.fps("--app", "other.exe", "--watch", "12", "--count", "2")
        self.assertEqual(len(out.splitlines()), 2)
        self.assertEqual(asked.call_count, 4)                # every 5 s, or it would stop
        asked.assert_called_with(0, "other.exe")

    def test_off_says_why(self):
        off = {"status": "off", "reason": "not installed", "detail": "PresentMon is not installed."}
        self.assertEqual(self.fps(answers=[off])[1].strip(),
                         "FPS off: PresentMon is not installed.")


if __name__ == "__main__":
    unittest.main()
