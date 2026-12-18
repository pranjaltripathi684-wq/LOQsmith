# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Offscreen smoke tests for the tray app against the simulated firmware.

Skipped when PySide6 is not installed.
"""
import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import test_fans as tf  # noqa: E402  (stubs Windows modules, provides FanWmi/FanBase)

try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from loqsmith.gui.app import TrayApp
    from loqsmith.gui.backend import Backend
    from loqsmith import fans, journal
except ImportError:  # pragma: no cover
    QApplication = None


def wait_for(app, cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class TestTrayApp(tf.FanBase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        self.backend = Backend(wmi_factory=lambda: self.wmi, bios_factory=lambda: "PQCN31WW")
        self.tray = TrayApp(self.app, self.backend, use_tray=False)
        self.panel = self.tray.panel

    def tearDown(self):
        self.tray.timer.stop()
        self.tray.thread.quit()
        self.tray.thread.wait(2000)
        self.panel.close()
        super().tearDown()

    def test_first_refresh_fills_the_panel(self):
        self.assertTrue(wait_for(self.app, lambda: self.tray.state.get("mode_name")))
        self.assertTrue(self.panel.mode_buttons["balanced"].isChecked())
        self.assertEqual(self.panel.values["cpu"].text(), "50°C")

    def test_mode_button_switches_mode_and_logs(self):
        wait_for(self.app, lambda: self.tray.state)
        self.panel.mode_buttons["performance"].click()
        self.assertTrue(wait_for(self.app, lambda: self.tray.state.get("mode_name") == "performance"))
        self.assertEqual(self.wmi.mode, 3)
        self.assertEqual(journal.tail(1)[0]["action"], "set_power_mode")

    def test_conflict_banner_and_blocked_write(self):
        self.conflicts = ["Critical Service for Lenovo Vantage (LenovoVantageService)"]
        self.backend._conflicts_at = 0
        self.assertTrue(wait_for(self.app, lambda: self.tray.state.get("conflicts")))
        self.assertTrue(self.panel.banner.isVisibleTo(self.panel))
        self.panel.mode_buttons["quiet"].click()
        self.assertTrue(wait_for(self.app, lambda: "running" in self.panel.status.text()))
        self.assertEqual(self.wmi.mode, 2)                       # refused
        self.panel.override.setChecked(True)                     # user allows it
        wait_for(self.app, lambda: self.backend.allow_override)
        self.panel.mode_buttons["quiet"].click()
        self.assertTrue(wait_for(self.app, lambda: self.wmi.mode == 1))

    def test_fan_preset_needs_verify_then_works(self):
        wait_for(self.app, lambda: self.tray.state)
        self.panel.fan_buttons["max"].click()
        self.assertTrue(wait_for(self.app, lambda: "verify" in self.panel.status.text()))
        fans.verify(self.wmi, "PQCN31WW")
        self.panel.fan_buttons["max"].click()
        self.assertTrue(wait_for(self.app, lambda: self.tray.state.get("fan_choice") == "max"))
        self.assertTrue(self.panel.fan_buttons["max"].isChecked())

    def test_restore_all_button(self):
        fans.verify(self.wmi, "PQCN31WW")
        fans.set_curve(self.wmi, fans.PRESETS["max"], "PQCN31WW")
        self.panel.restore_btn.click()
        self.assertTrue(wait_for(self.app, lambda: self.wmi.mode == 2
                                 and self.wmi.table[(1, 1)] == [1, 2, 3, 4, 5, 6, 7, 8, 8, 8]))

    def test_panel_opens_and_closes(self):
        self.tray.toggle_panel()
        self.assertTrue(wait_for(self.app, self.panel.isVisible))
        self.assertEqual(self.panel.windowType(), Qt.Tool)
        self.assertNotEqual(self.panel.windowType(), Qt.Popup)
        self.tray.toggle_panel()
        self.assertTrue(wait_for(self.app, lambda: not self.panel.isVisible()))
        self.tray.open_panel()
        self.assertTrue(wait_for(self.app, self.panel.isVisible))

    def test_watchdog_reverts_hot_custom_mode(self):
        self.wmi.mode = 0xFF
        self.wmi.cpu_temp = 98
        alerts = []
        self.backend.alert.connect(lambda t, m: alerts.append(t))
        for _ in range(3):
            self.tray._refresh.emit()
        self.assertTrue(wait_for(self.app, lambda: self.wmi.mode == 2))
        self.assertTrue(wait_for(self.app, lambda: alerts))


if __name__ == "__main__":
    unittest.main()
