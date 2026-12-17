# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Offline tests for fan-table encoding, verify and restore."""
import unittest

import test_tuning as base  # stubs Windows modules and provides FakeWmi/Base
from loqsmith import fans, journal, safety


class FanWmi(base.FakeWmi):
    """Adds LENOVO_FAN_METHOD. `quirk` simulates firmware that stores values differently."""

    def __init__(self, quirk=False):
        super().__init__()
        self.quirk = quirk
        # Levels, as read from a real LOQ 15ARP9 (Custom table).
        self.table = {(f, s): [1, 2, 3, 4, 5, 6, 7, 8, 8, 8]
                      for f in (1, 2) for s in (1, 4, 5)}
        self.frames = []

    def instances(self, cls):
        if cls == fans.FAN_DATA:
            return [{"Mode": 255, "Fan_Id": 1, "Sensor_ID": 1,
                     "FanTable_Data": (1400, 1700, 1900, 2200, 2500, 3100, 3500, 4800, 4800, 4800),
                     "SensorTable_Data": (42, 63, 74, 76, 78, 80, 90, 95, 105, 120),
                     "CurrentFanMaxSpeed": 4800}]
        return super().instances(cls)

    def call(self, cls, method, **kw):
        if method == "Fan_Get_Table":
            key = (kw["FanID"], kw["SensorID"])
            return {"FanTable": tuple(self.table[key]), "FanTableSize": 10,
                    "SensorTable": tuple(range(10, 110, 10)), "SensorTableSize": 10}
        if method == "Fan_Set_Table":
            frame = list(kw["FanTable"])
            self.frames.append(frame)
            values = fans.decode(frame)
            if self.quirk:
                values = [v * 100 for v in values]  # firmware expects another unit
            for key in self.table:
                self.table[key] = values
            return {}
        return super().call(cls, method, **kw)


class FanBase(base.Base):
    def setUp(self):
        super().setUp()
        fans.VERIFIED = journal.STATE_DIR / "fan_format.json"
        self.wmi = FanWmi()


class TestFrame(unittest.TestCase):
    def test_layout(self):
        f = fans.encode(list(range(1, 11)))
        self.assertEqual(len(f), 64)
        self.assertEqual(f[:6], [1, 0, 10, 0, 0, 0])
        self.assertEqual(f[6:8], [1, 0])
        self.assertEqual(f[24:26], [10, 0])
        self.assertEqual(set(f[26:]), {0})
        self.assertEqual(fans.decode(f), list(range(1, 11)))

    def test_rejects_bad_tables(self):
        for bad in ([1] * 9, [1] * 11, [70000] + [1] * 9, [-1] + [1] * 9):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                fans.encode(bad)


class TestVerify(FanBase):
    def test_verify_round_trips_and_unlocks(self):
        e = fans.verify(self.wmi, "PQCN31WW")
        self.assertEqual(e["status"], "noop")
        self.assertEqual(e["changed"], [])
        self.assertEqual(self.wmi.mode, 0xFF)
        self.assertTrue(fans.is_verified("PQCN31WW"))
        self.assertFalse(fans.is_verified("OTHERBIOS"))
        self.assertEqual(safety.load_snapshot()["values"]["fan_table:1/1"],
                         [1, 2, 3, 4, 5, 6, 7, 8, 8, 8])

    def test_verify_detects_unit_mismatch(self):
        self.wmi = FanWmi(quirk=True)
        e = fans.verify(self.wmi, "PQCN31WW")
        self.assertEqual(e["status"], "mismatch")
        self.assertTrue(e["changed"])
        self.assertFalse(fans.is_verified("PQCN31WW"))
        self.assertEqual(self.wmi.mode, 2)  # left Custom mode for Lenovo's own curve
        self.assertEqual(journal.tail(1)[0]["action"], "fan_verify_revert")

    def test_verify_blocked_by_conflicts_writes_nothing(self):
        self.wmi.mode = 0xFF
        self.conflicts = ["Lenovo Vantage (LenovoVantageService)"]
        with self.assertRaises(RuntimeError):
            fans.verify(self.wmi, "PQCN31WW")
        self.assertEqual(self.wmi.frames, [])

    def test_restore_table(self):
        original = list(self.wmi.table[(1, 1)])
        self.wmi.table = {k: [8] * 10 for k in self.wmi.table}
        e = fans.restore_table(self.wmi, original)
        self.assertEqual(e["status"], "applied")
        self.assertEqual(self.wmi.table[(2, 5)], original)


class TestCurves(FanBase):
    def verified(self):
        fans.verify(self.wmi, "PQCN31WW")

    def test_locked_until_verified(self):
        with self.assertRaises(RuntimeError):
            fans.set_curve(self.wmi, fans.PRESETS["cool"], "PQCN31WW")
        self.assertEqual(self.wmi.frames, [])
        self.assertEqual(journal.tail(1)[0]["status"], "blocked")

    def test_presets_apply_to_all_tables(self):
        self.verified()
        for name, levels in fans.PRESETS.items():
            with self.subTest(preset=name):
                e = fans.set_curve(self.wmi, levels, "PQCN31WW")
                self.assertEqual(e["status"], "applied")
                self.assertTrue(all(t == levels for t in self.wmi.table.values()))

    def test_never_slower_than_lenovo(self):
        self.verified()
        bad = {"below Lenovo": [1, 1, 3, 4, 5, 6, 7, 8, 8, 8],
               "decreasing": [3, 4, 5, 6, 7, 8, 8, 8, 8, 7],
               "too high": [3, 4, 5, 6, 7, 8, 8, 8, 8, 11],
               "too short": [8] * 9}
        frames = len(self.wmi.frames)
        for why, levels in bad.items():
            with self.subTest(why=why), self.assertRaises(ValueError):
                fans.set_curve(self.wmi, levels, "PQCN31WW")
        self.assertEqual(len(self.wmi.frames), frames)  # nothing written

    def test_restore_brings_back_lenovo_curve(self):
        self.verified()
        fans.set_curve(self.wmi, fans.PRESETS["max"], "PQCN31WW")
        fans.restore_table(self.wmi, fans.baseline(self.wmi))
        self.assertEqual(self.wmi.table[(2, 5)], [1, 2, 3, 4, 5, 6, 7, 8, 8, 8])

    def test_rpm_description(self):
        self.assertEqual(fans.describe([1, 8], fans.custom_rpm(self.wmi)), "1400 4800")


if __name__ == "__main__":
    unittest.main()
