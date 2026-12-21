# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""On a laptop or BIOS LOQsmith was not tested on, it reads and never writes."""
import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import test_cli as tc  # noqa: E402  (Windows stubs, simulated firmware, CLI runner)
from loqsmith import fans, journal, machine, power, tuning, watchdog  # noqa: E402
from loqsmith.service import protocol  # noqa: E402

OTHER_LAPTOP = machine.Machine("LENOVO", "83DV", "NMCN30WW", "LOQ 15IRX9")
NEW_BIOS = machine.Machine("LENOVO", "83JC", "PQCN32WW", "LOQ 15ARP9")

# a valid request for every operation that writes
WRITES = {
    "set_mode": {"name": "quiet"}, "set_features": {"changes": {"gpu_boost": 15}},
    "tuning_preset": {"name": "cool"}, "fan_preset": {"choice": "max"},
    "fan_curve": {"levels": [8] * 10}, "fan_verify": {}, "restore": {},
    "set_battery_mode": {"mode": "conservation"}, "set_fn_lock": {"on": True},
    "set_win_key_lock": {"on": True}, "set_touchpad_lock": {"on": True},
    "set_keyboard_backlight": {"level": 1}, "vantage_pause": {},
}


class TestMachine(unittest.TestCase):
    def test_only_the_tested_model_and_bios_may_be_changed(self):
        ok = machine.Machine("LENOVO", "83JC", "PQCN31WW")
        self.assertIsNone(machine.problem(ok))
        self.assertIn("LOQ 15IRX9, type 83DV", machine.problem(OTHER_LAPTOP))
        self.assertIn("PQCN32WW; tested: PQCN31WW", machine.problem(NEW_BIOS))
        for m in (machine.Machine("", "", ""), machine.Machine("ACME", "83JC", "PQCN31WW"),
                  machine.Machine("LENOVO", "83JC", "")):
            self.assertTrue(machine.problem(m), m)

    def test_an_unknown_laptop_is_read_only_and_asked_again_later(self):
        with mock.patch.object(machine, "_known", None):
            with mock.patch.object(machine, "read", side_effect=OSError("no key")):
                self.assertIn("no key", machine.read_only_reason())
            good = machine.Machine("LENOVO", "83JC", "PQCN31WW")
            with mock.patch.object(machine, "read", return_value=good):
                self.assertIsNone(machine.read_only_reason())


class ReadOnlyBase(tc.CliBase):
    machine_now = OTHER_LAPTOP

    def setUp(self):
        super().setUp()
        machine._known = self.machine_now
        self.before = self.settings()

    def settings(self):
        return (self.wmi.mode, dict(self.wmi.custom), {k: list(v) for k, v in
                self.wmi.table.items()}, vars(self.fw).copy(), list(self.wmi.writes))


class TestNothingIsWritten(ReadOnlyBase):
    def test_the_list_above_covers_every_write(self):
        writes = {op for op, (_m, _a, is_write) in protocol.OPS.items() if is_write}
        self.assertEqual(set(WRITES), writes - {"vantage_resume"})

    def test_every_write_is_refused_and_logged_even_when_forced(self):
        for op, args in WRITES.items():
            for force in ((False, True) if "force" in protocol.OPS[op][1] else (None,)):
                with self.subTest(op=op, force=force):
                    n = len(journal.tail(500))
                    extra = {} if force is None else {"force": force}
                    with self.assertRaisesRegex(RuntimeError, "not been tested on this laptop"):
                        self.svc.client.call(op, **args, **extra)
                    new = journal.tail(500)[n:]
                    self.assertEqual([e["status"] for e in new], ["blocked"])
                    self.assertIn("not been tested", new[0]["error"])
        self.assertEqual(self.settings(), self.before)

    def test_the_lower_layers_refuse_too(self):
        # what the CLI's direct mode and the hardware test scripts call
        for write in (lambda: power.set_mode(self.wmi, "quiet", force=True),
                      lambda: tuning.set_feature(self.wmi, "gpu_boost", 15, force=True),
                      lambda: fans.verify(self.wmi, "PQCN31WW", force=True),
                      lambda: fans.restore_table(self.wmi, [8] * 10, force=True),
                      lambda: self.set("fn_lock", True, force=True),
                      lambda: watchdog.run(self.wmi, interval=0, max_ticks=1)):
            with self.assertRaisesRegex(RuntimeError, "not been tested"):
                write()
        self.assertEqual(self.settings(), self.before)

    def test_watchdog_only_watches(self):
        self.wmi.mode, self.wmi.cpu_temp = power.CUSTOM, 99
        for _ in range(6):
            self.assertIsNone(self.hw.watchdog_tick())
        self.assertEqual(self.wmi.mode, power.CUSTOM)
        self.assertEqual(journal.tail(10), [])         # and does not fill the journal

    def test_reading_still_works_and_says_why(self):
        st = self.svc.state()
        self.assertEqual(st["mode_name"], "balanced")
        self.assertIn("not been tested", st["read_only"])
        self.assertTrue(self.svc.details()["tuning"])
        self.assertIn("Read-only  : LOQsmith has not been tested", self.run_cli("status"))
        self.assertIn("not been tested", self.exit_message("mode", "set", "quiet", "--force"))

    def test_vantage_can_still_be_resumed(self):
        # paused before a BIOS update made this laptop an untested one
        with mock.patch("loqsmith.vantage.resume", return_value=[]) as resume, \
                mock.patch.object(self.hw, "_svc"):
            self.svc.vantage_resume()
        resume.assert_called_once()


class TestNewBios(TestNothingIsWritten):
    """The same laptop after a BIOS update nobody has tested yet."""
    machine_now = NEW_BIOS

    def test_every_write_is_refused_and_logged_even_when_forced(self):
        with self.assertRaisesRegex(RuntimeError, "PQCN32WW; tested: PQCN31WW"):
            self.svc.set_mode("quiet", force=True)
        self.assertEqual(self.settings(), self.before)


class TestTestedLaptop(ReadOnlyBase):
    machine_now = machine.Machine("LENOVO", "83JC", "PQCN31WW", "LOQ 15ARP9")

    def test_changes_work_as_before(self):
        self.assertIsNone(self.svc.state()["read_only"])
        self.assertEqual(self.svc.set_mode("quiet")["status"], "applied")
        self.assertNotIn("Read-only", self.run_cli("status"))


if __name__ == "__main__":
    unittest.main()
