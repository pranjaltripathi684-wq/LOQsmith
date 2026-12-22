# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Tests for the privileged-service protocol and the client, end to end.

The Windows named pipe is replaced by a loopback that calls the dispatcher directly;
everything else (validation, dispatch, journalling, error mapping) is the real code.
"""
import json
import threading
import types
import unittest
from unittest import mock

import test_fans as tf  # stubs Windows modules, FanWmi/FanBase
from loqsmith import fans, journal, power
from loqsmith.comthread import ThreadConfined
from loqsmith.ops import Hardware
from loqsmith.service import __main__ as service_main
from loqsmith.service import protocol
from loqsmith.service.client import ServiceHardware
from loqsmith.service.pipe import ClientBase
from loqsmith.wmi_client import WmiError


class Loopback(ClientBase):
    def __init__(self, dispatcher, caller="C:\\Apps\\LOQsmith\\pythonw.exe [pid 4242, LAPTOP\\pranjal]"):
        self.dispatcher, self.caller = dispatcher, caller

    def _roundtrip(self, data: bytes) -> bytes:
        return self.dispatcher.handle(data, self.caller)


def req(op, **args):
    return json.dumps({"v": 1, "op": op, "args": args}).encode()


class ThreadRecordingWmi(tf.FanWmi):
    """FanWmi that remembers which thread made every firmware call."""

    def __init__(self):
        super().__init__()
        self.threads = set()

    def call(self, cls, method, **kw):
        self.threads.add(threading.get_ident())
        return super().call(cls, method, **kw)

    def instances(self, cls):
        self.threads.add(threading.get_ident())
        return super().instances(cls)


class ServiceBase(tf.FanBase):
    """Built like the real service: Hardware on one dedicated firmware thread."""

    def setUp(self):
        super().setUp()
        self.wmi = ThreadRecordingWmi()
        self.hw = ThreadConfined(
            Hardware(wmi_factory=lambda: self.wmi, bios_factory=lambda: "PQCN31WW"),
            initializer=None)
        self.addCleanup(self.hw.close)
        self.dispatcher = protocol.Dispatcher(self.hw, "test")
        self.svc = ServiceHardware(Loopback(self.dispatcher))

    def raw(self, data: bytes) -> dict:
        return json.loads(self.dispatcher.handle(data, "test-caller"))


class TestValidation(ServiceBase):
    def test_unknown_operation_is_denied(self):
        for op in ("exec", "write_ec", "SetFeatureValue", "../../etc", None, 5):
            with self.subTest(op=op):
                r = self.raw(json.dumps({"v": 1, "op": op, "args": {}}).encode())
                self.assertFalse(r["ok"])
                self.assertEqual(r["error"]["kind"], "denied")

    def test_bad_arguments_are_rejected_before_any_firmware_call(self):
        bad = [
            req("set_mode", name="extreme"),               # not an allowed mode
            req("set_mode", name="quiet", path="C:\\x"),   # unknown argument
            req("set_mode"),                                # missing argument
            req("set_mode", name="quiet", force="yes"),     # wrong type
            req("set_features", changes={"cpu_spl": True}),  # bool is not an int
            req("set_features", changes={"ec_register": 5}),  # unknown setting
            req("set_features", changes={}),                 # empty
            req("fan_curve", levels=[8] * 9),                # wrong length
            req("fan_curve", levels=[8] * 9 + ["8"]),        # wrong element type
            req("journal", n=10_000),                        # out of range
        ]
        for data in bad:
            with self.subTest(data=data):
                r = self.raw(data)
                self.assertFalse(r["ok"])
                self.assertEqual(r["error"]["kind"], "invalid")
        self.assertEqual(self.wmi.writes, [])
        self.assertEqual(self.wmi.mode, 2)

    def test_malformed_and_oversized_messages(self):
        self.assertEqual(self.raw(b"{not json")["error"]["kind"], "invalid")
        self.assertEqual(self.raw(b"[1,2,3]")["error"]["kind"], "invalid")
        self.assertEqual(self.raw(json.dumps({"v": 99, "op": "ping"}).encode())["error"]["kind"],
                         "invalid")
        big = b'{"v":1,"op":"ping","args":{},"pad":"' + b"x" * (protocol.MAX_MESSAGE + 1) + b'"}'
        self.assertEqual(self.raw(big)["error"]["kind"], "invalid")

    def test_ping(self):
        self.assertEqual(self.svc.ping()["service"], "LOQsmith")


class TestOperations(ServiceBase):
    def test_write_is_journalled_with_the_calling_program(self):
        e = self.svc.set_mode("performance")
        self.assertEqual(e["status"], "applied")
        self.assertEqual(self.wmi.mode, 3)
        last = journal.tail(1)[0]
        self.assertIn("pythonw.exe", last["source"])
        self.assertIn("pid 4242", last["source"])

    def test_errors_map_back_to_the_same_exceptions(self):
        self.conflicts = ["Lenovo Vantage (LenovoVantageService)"]
        self.hw.recheck_conflicts()
        with self.assertRaises(RuntimeError) as cm:          # blocked by safety gate
            self.svc.set_mode("quiet")
        self.assertNotIsInstance(cm.exception, WmiError)
        with self.assertRaises(ValueError):                  # outside firmware limits
            self.svc.set_features({"gpu_tgp": 62}, force=True)

        def broken(*_a, **_k):
            raise WmiError("access denied")
        self.wmi.call = broken
        with self.assertRaises(WmiError):                    # firmware failure
            self.svc.state()

    def test_full_flow_through_the_service(self):
        st = self.svc.state()
        self.assertEqual(st["mode_name"], "balanced")
        d = self.svc.details()
        self.assertTrue(d["tuning"])
        self.svc.fan_verify()
        self.svc.fan_preset("max")
        self.assertEqual(self.wmi.table[(2, 5)], fans.PRESETS["max"])
        self.svc.set_features({"gpu_boost": 15})
        self.assertEqual(self.wmi.custom[(2, 1)], 15)
        self.svc.restore()
        self.assertEqual(self.wmi.mode, 2)
        self.assertEqual(self.wmi.table[(1, 1)], [1, 2, 3, 4, 5, 6, 7, 8, 8, 8])
        self.assertEqual(self.wmi.custom[(2, 1)], 10)
        sources = {e["source"] for e in self.svc.journal(50)}
        self.assertTrue(all("pid 4242" in s for s in sources))

    def test_fan_verify_response_stays_small(self):
        e = self.svc.fan_verify()
        self.assertNotIn("before", e)
        self.assertNotIn("after", e)


class TestServiceWatchdog(ServiceBase):
    def test_watchdog_reverts_and_reports_through_state(self):
        self.wmi.mode = power.CUSTOM
        self.wmi.cpu_temp = 98
        with journal.attributed("LOQsmith service watchdog"):
            for _ in range(3):
                self.hw.watchdog_tick()
        self.assertEqual(self.wmi.mode, 2)
        self.assertIn("too hot", self.svc.state()["last_alert"][1])
        self.assertEqual(journal.tail(1)[0]["source"], "LOQsmith service watchdog")


class TestWatchdogLog(unittest.TestCase):
    """The loop runs every 2 seconds for as long as the PC is on: 43,200 times a day."""

    def log_of(self, *rounds):
        """What the service logs if the firmware answers like this, round after round."""
        lines, answers = [], iter(rounds)

        class Firmware:
            @staticmethod
            def watchdog_tick():
                answer = next(answers)
                if isinstance(answer, Exception):
                    raise answer
                return answer

        class EndOfTest(BaseException):
            pass

        def sleep(_seconds, left=[len(rounds)]):
            left[0] -= 1
            if not left[0]:
                raise EndOfTest
        log = types.SimpleNamespace(
            **{level: lambda text, *a: lines.append(text % a) for level in ("info", "warning", "error")})
        with mock.patch.object(service_main.time, "sleep", sleep), self.assertRaises(EndOfTest):
            service_main._watchdog_loop(Firmware, log)
        return lines

    def test_the_same_error_is_logged_once(self):
        missing = WmiError("no such class")              # a PC without Lenovo's firmware
        self.assertEqual(self.log_of(*[missing] * 50), ["watchdog error: no such class"])

    def test_another_error_and_the_end_of_it_are_logged(self):
        self.assertEqual(
            self.log_of(None, WmiError("a"), WmiError("a"), WmiError("b"), None, None, WmiError("b")),
            ["watchdog error: a", "watchdog error: b", "the watchdog works again",
             "watchdog error: b"])

    def test_every_revert_is_logged(self):
        self.assertEqual(self.log_of("too hot", None, "too hot"),
                         ["watchdog reverted Custom mode: too hot"] * 2)


class TestThreadConfinement(ServiceBase):
    """Regression test for RPC_E_WRONG_THREAD: the pipe thread and the watchdog thread
    must never touch the firmware connection themselves."""

    def test_all_firmware_calls_run_on_one_thread(self):
        self.svc.state()
        self.svc.set_mode("performance")

        def watchdog():
            with journal.attributed("LOQsmith service watchdog"):
                for _ in range(3):
                    self.hw.watchdog_tick()
        t = threading.Thread(target=watchdog)
        t.start()
        t.join()
        self.svc.details()
        self.assertEqual(len(self.wmi.threads), 1)
        self.assertNotIn(threading.get_ident(), self.wmi.threads)

    def test_attribution_survives_the_thread_hop(self):
        self.svc.set_mode("quiet")                    # pipe thread -> firmware thread
        self.assertIn("pid 4242", journal.tail(1)[0]["source"])
        self.wmi.mode, self.wmi.cpu_temp = power.CUSTOM, 99

        def watchdog():
            with journal.attributed("LOQsmith service watchdog"):
                for _ in range(3):
                    self.hw.watchdog_tick()
        t = threading.Thread(target=watchdog)
        t.start()
        t.join()
        self.assertEqual(journal.tail(1)[0]["action"], "watchdog_revert")
        self.assertEqual(journal.tail(1)[0]["source"], "LOQsmith service watchdog")

    def test_exceptions_keep_their_type_across_threads(self):
        with self.assertRaises(ValueError):
            self.hw.set_features({"gpu_tgp": 62})
        self.conflicts = ["Lenovo Vantage (LenovoVantageService)"]
        self.hw.recheck_conflicts()
        with self.assertRaises(RuntimeError):
            self.hw.set_mode("quiet")


class TestServiceWiring(tf.FanBase):
    def test_service_puts_hardware_on_a_dedicated_thread(self):
        import logging
        from loqsmith.service.__main__ import build
        wmi = ThreadRecordingWmi()
        hw, dispatcher = build(logging.getLogger("test"), lambda: Hardware(
            wmi_factory=lambda: wmi, bios_factory=lambda: "PQCN31WW"))
        self.addCleanup(hw.close)
        self.assertIsInstance(hw, ThreadConfined)
        self.assertIs(dispatcher.hw, hw)
        ServiceHardware(Loopback(dispatcher)).state()
        self.assertNotIn(threading.get_ident(), wmi.threads)


class TestWmiClientThreadGuard(unittest.TestCase):
    def test_use_from_another_thread_fails_with_a_clear_error(self):
        from loqsmith.wmi_client import WmiClient
        w = WmiClient.__new__(WmiClient)          # skip real COM set-up
        w._owner = threading.get_ident()
        w.svc = None
        w._check_thread()                         # same thread: fine
        errors = []

        def other():
            try:
                w._check_thread()
            except WmiError as e:
                errors.append(str(e))
        t = threading.Thread(target=other)
        t.start()
        t.join()
        self.assertTrue(errors and "different thread" in errors[0])


class TestStateDir(tf.FanBase):
    def test_set_state_dir_moves_every_file(self):
        from loqsmith import safety
        new = journal.STATE_DIR / "service"
        journal.set_state_dir(new)
        self.assertEqual(journal.JOURNAL.parent, new)
        self.assertEqual(safety.SNAPSHOT.parent, new)
        self.assertEqual(fans.VERIFIED.parent, new)
        journal.record("test", "x")
        self.assertTrue((new / "journal.jsonl").exists())


class TestRestoreValidation(tf.FanBase):
    def test_malformed_saved_table_is_not_written(self):
        for bad in ([0] * 10, [99] * 10, [8] * 9, ["8"] * 10):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                fans.restore_table(self.wmi, bad)
        self.assertEqual(self.wmi.frames, [])


if __name__ == "__main__":
    unittest.main()
