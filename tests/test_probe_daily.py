# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""probe_daily.py must only ever send read requests to Lenovo's Energy Management driver."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import probe_daily as p  # noqa: E402


class TestOnlyReads(unittest.TestCase):
    def test_known_reads_allowed(self):
        self.assertTrue(p.is_read(p.IOCTL_BATTERY_CHARGE_MODE, 0xFF))
        self.assertTrue(p.is_read(p.IOCTL_SETTINGS, 0x2))
        self.assertTrue(p.is_read(p.IOCTL_KEYBOARD, p.KEYBOARD_READ_CAPABILITY))

    def test_write_codes_refused(self):
        # what LLT sends to change battery mode, Fn lock, one-level backlight
        for code, value in [(p.IOCTL_BATTERY_CHARGE_MODE, v) for v in (0x03, 0x05, 0x07, 0x08)] + \
                           [(p.IOCTL_SETTINGS, v) for v in (0x8, 0x9, 0xE, 0xF)] + \
                           [(p.IOCTL_KEYBOARD, 0x3), (p.IOCTL_KEYBOARD, 0x10003),
                            (0x83102150, 0xFF), (0x831E003C, 0)]:
            with self.subTest(code=hex(code), value=hex(value)):
                self.assertFalse(p.is_read(code, value))
                with self.assertRaises(ValueError):
                    p.energy_read(None, code, value)

    def test_keyboard_status_request_is_always_a_read(self):
        for cap in (0x1, 0x3, 0x5, 0x7, 0xFFFF, 0xABCD1, 0xFFFFFFFF):
            req = p.keyboard_status_request(cap)
            self.assertEqual(req & 0xF, p.KEYBOARD_READ_STATUS)
            self.assertTrue(p.is_read(p.IOCTL_KEYBOARD, req))

    def test_battery_mode_bits(self):
        self.assertEqual(p.battery_mode(0x20), "conservation")
        self.assertEqual(p.battery_mode(0x04), "rapid charge")
        self.assertEqual(p.battery_mode(0x00), "normal")
        self.assertEqual(p.battery_mode(0x24), "conservation")   # both bits: conservation wins


if __name__ == "__main__":
    unittest.main()
