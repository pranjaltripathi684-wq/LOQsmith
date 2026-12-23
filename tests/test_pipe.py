# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""The named pipe itself: one badly behaved program must not block the service.

These use real Windows pipes with a throwaway name (never the service's own pipe, and no
hardware), so they are skipped where pywin32 is missing. Timeouts are shortened.
"""
import contextlib
import json
import threading
import time
import unittest
import uuid
import weakref
from unittest import mock

import test_tuning  # noqa: F401  (stubs Windows modules where they are missing)
from loqsmith.service import pipe, protocol

try:
    import pywintypes
    import win32file
    import win32pipe
except ImportError:  # pragma: no cover
    win32pipe = None

SHORT_MS = 300        # only for tests in which the service has to lose patience
LONG_MS = 10_000      # for all others: a slow computer must not fail them


class Client(pipe.PipeClient):
    """The app's real client; the test server runs as a normal user, so skip only the
    check that SYSTEM owns the pipe."""

    @staticmethod
    def _check_owner(handle):
        pass


@unittest.skipIf(win32pipe is None, "needs Windows pipes (pywin32)")
class TestPipeServer(unittest.TestCase):
    def setUp(self):
        self.name = rf"\\.\pipe\LOQsmith-test-{uuid.uuid4().hex}"
        self.logs = []
        self.reply = b'{"ok":true,"result":"fine"}'
        self.requests = []
        self.server = pipe.PipeServer(self.handle, name=self.name, log=self.logs.append)
        self.server.request_timeout_ms = self.server.reply_timeout_ms = LONG_MS
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.wait(lambda: self.logs)                      # "listening on ..."

    def handle(self, raw, caller):
        self.requests.append((raw, caller))
        return self.reply

    @staticmethod
    def wait(cond, timeout=5.0):
        end = time.monotonic() + timeout
        while not cond():
            if time.monotonic() > end:
                raise AssertionError("timed out")
            time.sleep(0.01)

    def connect(self):
        """A program that opens the pipe and then does whatever the test wants."""
        self.wait(self._free)
        return win32file.CreateFile(self.name, win32file.GENERIC_READ | win32file.GENERIC_WRITE,
                                    0, None, win32file.OPEN_EXISTING, 0, None)

    def _free(self):
        try:
            win32pipe.WaitNamedPipe(self.name, 50)
            return True
        except pywintypes.error:
            return False

    def ask(self, within=3.0):
        """A normal request on its own thread, so a blocked server fails the test instead
        of hanging it."""
        out = []
        def run():
            try:
                out.append(Client(self.name, timeout_ms=int(within * 1000)).call("ping"))
            except Exception as e:  # noqa: BLE001
                out.append(e)
        t = threading.Thread(target=run, daemon=True)
        t.start()
        t.join(within + 0.5)
        return out[0] if out else "no answer"

    def test_normal_requests_are_answered(self):
        for _ in range(20):
            self.assertEqual(self.ask(), "fine")
        self.assertEqual(json.loads(self.requests[0][0])["op"], "ping")
        self.assertIn("python", self.requests[0][1].lower())     # caller is identified
        self.assertFalse([line for line in self.logs if "failed" in line], self.logs)

    def test_a_silent_program_cannot_block_the_service(self):
        self.server.request_timeout_ms = SHORT_MS
        h = self.connect()
        self.addCleanup(win32file.CloseHandle, h)
        self.assertEqual(self.ask(), "fine")
        self.assertTrue(any("python" in line.lower() and "in time" in line
                            for line in self.logs), self.logs)

    def test_a_program_that_never_reads_its_answer_cannot_block_the_service(self):
        self.server.reply_timeout_ms = SHORT_MS
        for size in (10, 40 * pipe.BUFFER // 10):          # fits the buffer, and does not
            with self.subTest(size=size):
                self.reply = b"x" * size
                h = self.connect()
                self.addCleanup(win32file.CloseHandle, h)
                before = len(self.requests)
                win32file.WriteFile(h, b"{}")
                self.wait(lambda: len(self.requests) > before)
                self.reply = b'{"ok":true,"result":"fine"}'
                self.assertEqual(self.ask(), "fine")

    def test_a_program_that_connects_and_leaves_cannot_block_the_service(self):
        for _ in range(30):
            win32file.CloseHandle(self.connect())
        self.assertEqual(self.ask(), "fine")
        self.assertLess(len(self.logs), 100, "the log must not be flooded")

    def test_leaving_before_the_service_listens_does_not_spin(self):
        # the gap between two clients: connected and gone before ConnectNamedPipe runs
        gate = threading.Event()
        entered = threading.Event()

        def slow(raw, caller):
            entered.set()
            gate.wait(5)
            return b'{"ok":true,"result":"fine"}'
        name = self.name + "-gap"
        server = pipe.PipeServer(slow, name=name, log=self.logs.append)
        create = server._create

        def create_then_visit():
            h = create()
            win32file.CloseHandle(win32file.CreateFile(
                name, win32file.GENERIC_READ | win32file.GENERIC_WRITE, 0, None,
                win32file.OPEN_EXISTING, 0, None))
            return h
        server._create = create_then_visit
        gate.set()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        time.sleep(0.3)
        flooded = len(self.logs)
        self.name = name
        self.assertEqual(self.ask(), "fine")
        self.assertLess(flooded, 20, "the service was spinning")

    def test_many_programs_at_once_are_all_answered(self):
        answers = []

        def busy():
            for _ in range(25):
                try:
                    answers.append(Client(self.name).call("ping"))
                except Exception as e:  # noqa: BLE001
                    answers.append(e)
        threads = [threading.Thread(target=busy, daemon=True) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(20)
        self.assertEqual(answers, ["fine"] * 100)

    def test_busy_and_missing_services_are_told_apart(self):
        h = self.connect()
        with self.assertRaisesRegex(pipe.ServiceUnavailable, "busy"):
            Client(self.name, timeout_ms=100).call("ping")
        win32file.CloseHandle(h)
        with self.assertRaisesRegex(pipe.ServiceUnavailable, "not running"):
            Client(self.name + "-none").call("ping")

    def test_a_busy_service_does_run(self):
        """`loqsmith status` said it was not running, and how to install it (Dec 2026)."""
        self.assertFalse(pipe.service_available(Client(self.name + "-none", timeout_ms=100)))
        h = self.connect()                                 # only this program is served now
        self.assertTrue(pipe.service_available(Client(self.name, timeout_ms=100)))
        win32file.CloseHandle(h)

    def test_large_answers_arrive_whole(self):
        big = "y" * (5 * pipe.BUFFER)
        self.reply = json.dumps({"ok": True, "result": big}).encode()
        self.assertEqual(self.ask(), big)

    def answer_to(self, *messages):
        """What a program gets that sends all this, and does not read at once."""
        h = self.connect()
        try:
            win32pipe.SetNamedPipeHandleState(h, win32pipe.PIPE_READMODE_MESSAGE, None, None)
            for message in messages:
                win32file.WriteFile(h, message)
            time.sleep(0.1)
            return json.loads(win32file.ReadFile(h, pipe.BUFFER)[1])
        finally:
            win32file.CloseHandle(h)

    def test_oversized_request_is_refused_and_the_next_one_works(self):
        # The service took what it had not read for the end of the connection, and cut it
        # before the refusal was read: now and then, when the program was slower (Dec 2026).
        for size in (protocol.MAX_MESSAGE * 2 + 5, protocol.MAX_MESSAGE * 20):
            with self.subTest(size=size):
                answer = self.answer_to(b"x" * size)
                self.assertEqual(answer["error"]["kind"], "invalid")
        self.assertEqual(self.requests, [])
        self.assertEqual(self.ask(), "fine")

    def test_a_buffer_is_kept_as_long_as_windows_may_write_into_it(self):
        """One was given back while a read was still waiting. What a program sent next was then
        written into memory that already held something else: a hole, with a service that runs
        as SYSTEM (found Dec 2026, open since 0.10.1)."""
        buffers, allocate = [], win32file.AllocateReadBuffer

        def noted(size):
            buf = allocate(size)
            buffers.append(weakref.ref(buf))
            return buf
        with mock.patch.object(win32file, "AllocateReadBuffer", noted):
            h = self.connect()
            win32file.WriteFile(h, b"{}")
            win32file.ReadFile(h, pipe.BUFFER)
            self.wait(lambda: len(buffers) == 2)           # the request, then the wait for its end
            time.sleep(0.05)
            waiting = buffers[1]() is not None
            win32file.CloseHandle(h)
        self.assertTrue(waiting, "the buffer was given back too early")
        self.assertEqual(self.ask(), "fine")

    def test_only_the_first_of_two_messages_counts(self):
        self.assertEqual(self.answer_to(b"{}", b"{}"), json.loads(self.reply))
        self.assertEqual(self.ask(), "fine")
        self.assertEqual(len(self.requests), 2)            # one for each connection

    def test_a_program_that_never_stops_sending_cannot_block_the_service(self):
        self.server.reply_timeout_ms = SHORT_MS
        h, end = self.connect(), time.monotonic() + 6

        def send():                                        # so many that one is always waiting
            with contextlib.suppress(pywintypes.error):    # until it is disconnected
                while time.monotonic() < end:
                    win32file.WriteFile(h, b"{}")
        sender = threading.Thread(target=send, daemon=True)
        sender.start()
        self.wait(lambda: self.requests)
        self.assertEqual(self.ask(), "fine")
        self.assertTrue(any("in time" in line for line in self.logs), self.logs)
        sender.join(5)
        win32file.CloseHandle(h)

    def test_the_name_cannot_be_shared(self):
        with self.assertRaises(pywintypes.error):
            pipe.PipeServer(self.handle, name=self.name)._create()


if __name__ == "__main__":
    unittest.main()
