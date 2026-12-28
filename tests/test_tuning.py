# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Offline tests for power modes, tuning, restore and the watchdog.

Runs on any OS: Windows-only modules are replaced by stubs, and the firmware
is simulated by FakeWmi, built from the capability and discrete-value tables
read from a real LOQ 15ARP9 (tests/fixtures/loq15arp9_pqcn31ww.json).

    python -m unittest discover -s tests -v
"""
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

# ---- stub Windows-only modules before importing loqsmith ----
sys.modules.setdefault("pythoncom", types.SimpleNamespace(CoInitialize=lambda: None,
                                                            com_error=OSError))
_win32com = types.ModuleType("win32com")
_win32com.client = types.SimpleNamespace(Dispatch=lambda *_a, **_k: None)
sys.modules.setdefault("win32com", _win32com)
sys.modules.setdefault("win32com.client", _win32com.client)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from loqsmith import journal, library, machine, power, safety, tuning, watchdog  # noqa: E402
from loqsmith.features import decode  # noqa: E402
from loqsmith.wmi_client import WmiError  # noqa: E402

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "loq15arp9_pqcn31ww.json")
                     .read_text(encoding="utf-8"))


TESTED_LAPTOP = machine.Machine("LENOVO", "83JC", "PQCN31WW", "LOQ 15ARP9")


class FakeWmi:
    """Simulates the LOQ 15ARP9 firmware as far as LOQsmith uses it."""

    def __init__(self):
        self.mode = 2
        self.cpu_temp, self.gpu_temp = 50, 45
        self.caps = FIXTURE["capability_data_01"]
        self.discrete = FIXTURE["discrete_data"]
        self.defaults = {}
        for c in self.caps:
            dev, feat, mode, _ = decode(c["IDs"])
            self.defaults.setdefault((dev, feat, mode), c["DefaultValue"])
        self.custom = {(d, f): v for (d, f, m), v in self.defaults.items() if m == 0xFF}
        self.writes = []

    def instances(self, cls):
        return {"LENOVO_CAPABILITY_DATA_01": self.caps,
                "LENOVO_DISCRETE_DATA": self.discrete}[cls]

    def in_params(self, cls, method):
        return ["Data"] if method == "SetSmartFanMode" else []

    def call(self, cls, method, **kw):
        if method == "GetSmartFanMode":
            return {"Data": self.mode}
        if method == "SetSmartFanMode":
            self.writes.append(("mode", kw["Data"]))
            self.mode = kw["Data"]
            return {}
        if method == "GetCPUTemp":
            return {"Data": self.cpu_temp}
        if method == "GetGPUTemp":
            return {"Data": self.gpu_temp}
        if method == "GetCpuFrequency":
            return {"Data": 0x109A109A}
        dev, feat, _, _ = decode(kw["IDs"])
        if method == "GetFeatureValue":
            if self.mode == 0xFF:
                return {"value": self.custom[(dev, feat)]}
            return {"value": self.defaults[(dev, feat, self.mode)]}
        if method == "SetFeatureValue":
            if self.mode != 0xFF:
                raise WmiError("not in custom mode")
            self.writes.append(((dev, feat), kw["value"]))
            self.custom[(dev, feat)] = kw["value"]
            return {}
        raise WmiError(f"unexpected call {cls}.{method}")


class NothingInstalled:
    """The registry of a PC without launchers and games."""

    def value(self, _hive, _path, _name):
        return None

    def subkeys(self, _hive, _path):
        return []


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        state = Path(self.tmp.name)
        journal.STATE_DIR = safety.STATE_DIR = state
        journal.JOURNAL = state / "journal.jsonl"
        safety.SNAPSHOT = state / "snapshot.json"
        # automatic-profile rules and state go to this test's folder, never the real one
        os.environ["LOQSMITH_USER_DIR"] = str(state / "user")
        # the app looks for games by itself: not on the PC that the tests run on
        for away in (patch.object(library, "WinRegistry", NothingInstalled),
                     patch.dict(os.environ, {"ProgramData": str(state / "ProgramData")})):
            away.start()
            self.addCleanup(away.stop)
        self.conflicts = []
        safety.running_conflicts = lambda: list(self.conflicts)
        # the laptop the simulated firmware comes from, whatever these tests run on
        machine._known = TESTED_LAPTOP
        self.wmi = FakeWmi()

    def tearDown(self):
        self.tmp.cleanup()

    def log(self):
        return journal.tail(100)


class TestPowerModes(Base):
    def test_set_mode_applied_and_logged(self):
        e = power.set_mode(self.wmi, "performance")
        self.assertEqual(e["status"], "applied")
        self.assertEqual(self.wmi.mode, 3)
        self.assertEqual(safety.load_snapshot()["values"]["power_mode"], 2)

    def test_blocked_attempt_is_logged_and_nothing_written(self):
        self.conflicts = ["Lenovo Vantage (LenovoVantageService)"]
        with self.assertRaises(RuntimeError):
            power.set_mode(self.wmi, "performance")
        self.assertEqual(self.wmi.mode, 2)
        self.assertEqual(self.wmi.writes, [])
        last = self.log()[-1]
        self.assertEqual(last["status"], "blocked")
        self.assertEqual(last["conflicts"], self.conflicts)

    def test_force_overrides_conflict_but_records_it(self):
        self.conflicts = ["Lenovo Vantage (LenovoVantageService)"]
        e = power.set_mode(self.wmi, "quiet", force=True)
        self.assertEqual(e["status"], "applied")
        self.assertEqual(e["conflicts"], self.conflicts)

    def test_extreme_is_never_set(self):
        with self.assertRaises(ValueError):
            power.set_mode_value(self.wmi, 224)


class TestTuning(Base):
    def test_set_feature_enters_custom_and_reads_back(self):
        e = tuning.set_feature(self.wmi, "gpu_tgp", 60)
        self.assertEqual(self.wmi.mode, 0xFF)
        self.assertEqual(e["status"], "applied")
        self.assertEqual(e["readback"], 60)
        actions = [r["action"] for r in self.log()]
        self.assertEqual(actions, ["enter_custom", "set_feature"])
        snap = safety.load_snapshot()["values"]
        self.assertEqual(snap["power_mode"], 2)
        self.assertEqual(snap["feature:02.02"], 50)

    def test_values_outside_firmware_limits_are_blocked(self):
        cases = [("gpu_tgp", 62),     # not in the firmware's discrete list (50/55/60/65)
                 ("gpu_tgp", 70),     # above max
                 ("cpu_spl", 200),    # above max
                 ("gpu_boost", 5)]    # in discrete list but below min (10)
        for key, value in cases:
            with self.subTest(key=key, value=value):
                with self.assertRaises(ValueError):
                    tuning.set_feature(self.wmi, key, value)
        self.assertEqual(self.wmi.writes, [])
        self.assertEqual(self.wmi.mode, 2)  # never even entered Custom
        self.assertTrue(all(r["status"] == "blocked" for r in self.log()))

    def test_unknown_setting_rejected(self):
        with self.assertRaises(ValueError):
            tuning.set_feature(self.wmi, "cpu_magic", 1)

    def test_preset_applies_all_values(self):
        tuning.apply_preset(self.wmi, "cool")
        for key, value in tuning.PRESETS["cool"].items():
            self.assertEqual(self.wmi.custom[tuning.KEYS[key]], value)

    def test_invalid_preset_changes_nothing(self):
        tuning.PRESETS["broken"] = {"cpu_spl": 45, "gpu_tgp": 62}
        try:
            with self.assertRaises(ValueError):
                tuning.apply_preset(self.wmi, "broken")
        finally:
            del tuning.PRESETS["broken"]
        self.assertEqual(self.wmi.writes, [])

    def test_all_presets_fit_firmware_limits(self):
        lims = tuning.limits(self.wmi)
        for name, values in tuning.PRESETS.items():
            for key, value in values.items():
                with self.subTest(preset=name, key=key):
                    tuning.check_value(lims[tuning.KEYS[key]], value)


class TestRestore(Base):
    def test_restore_puts_back_originals_and_mode(self):
        tuning.set_feature(self.wmi, "gpu_tgp", 65)
        tuning.set_feature(self.wmi, "cpu_spl", 40)
        results = tuning.restore(self.wmi)
        self.assertEqual(self.wmi.custom[(2, 2)], 50)
        self.assertEqual(self.wmi.custom[(1, 2)], 54)
        self.assertEqual(self.wmi.mode, 2)
        self.assertTrue(all(r["action"] == "restore" for r in results))
        self.assertTrue(all(r["ok"] for r in results))

    def test_factory_restore_uses_firmware_defaults(self):
        tuning.set_feature(self.wmi, "gpu_tgp", 65)
        tuning.restore(self.wmi, factory=True)
        self.assertEqual(self.wmi.custom[(2, 2)], self.wmi.defaults[(2, 2, 0xFF)])


class TestWatchdog(Base):
    def test_reverts_custom_mode_when_hot(self):
        self.wmi.mode = 0xFF
        self.wmi.cpu_temp = 97
        watchdog.run(self.wmi, interval=0, strikes=3, max_ticks=3)
        self.assertEqual(self.wmi.mode, 2)
        self.assertEqual(self.log()[-1]["action"], "watchdog_revert")

    def test_does_not_touch_other_modes(self):
        self.wmi.mode = 3
        self.wmi.cpu_temp = 99
        watchdog.run(self.wmi, interval=0, strikes=3, max_ticks=5)
        self.assertEqual(self.wmi.mode, 3)
        self.assertEqual(self.wmi.writes, [])

    def test_external_change_is_observed(self):
        ticks = iter(range(10))

        def flip(*_):
            if next(ticks) == 0:
                self.wmi.mode = 1  # simulate Fn+Q between readings
        watchdog.run(self.wmi, interval=0, max_ticks=2, on_tick=flip)
        last = self.log()[-1]
        self.assertEqual((last["action"], last["status"], last["readback"]),
                         ("external_mode_change", "observed", 1))


if __name__ == "__main__":
    unittest.main()
