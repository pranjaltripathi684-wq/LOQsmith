# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Offscreen smoke tests for the tray app against the simulated firmware.

Skipped when PySide6 is not installed.
"""
import os
import subprocess
import sys
import threading
import time
import types
import unittest
import uuid
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import test_fans as tf  # noqa: E402  (stubs Windows modules, provides FanWmi/FanBase)

try:
    from PySide6.QtCore import QMetaObject, Qt, QTimer
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from PySide6.QtWidgets import QApplication
    from loqsmith.gui import app as app_module
    from loqsmith.gui.app import TrayApp
    from loqsmith.gui.backend import Backend
    from loqsmith import fans, journal, machine, tuning
except ImportError:  # pragma: no cover
    QApplication = None


def wait_for(app, cond, timeout=30.0):      # only a hanging test needs that long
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
        self.tray.rules_timer.stop()
        self.tray.thread.quit()
        self.tray.thread.wait(30000)
        self.panel.close()
        super().tearDown()

    def test_first_refresh_fills_the_panel(self):
        self.assertTrue(wait_for(self.app, lambda: self.tray.state.get("mode_name")))
        self.assertTrue(self.panel.mode_buttons["balanced"].isChecked())
        self.assertEqual(self.panel.hologram.texts["cpu"], "50°")

    def test_mode_button_switches_mode_and_logs(self):
        wait_for(self.app, lambda: self.tray.state)
        self.panel.mode_buttons["performance"].click()
        self.assertTrue(wait_for(self.app, lambda: self.tray.state.get("mode_name") == "performance"))
        self.assertEqual(self.wmi.mode, 3)
        self.assertEqual(journal.tail(1)[0]["action"], "set_power_mode")

    def test_conflict_banner_and_blocked_write(self):
        self.conflicts = ["Critical Service for Lenovo Vantage (LenovoVantageService)"]
        # ask the worker itself (queued), never poke its state from this thread
        QMetaObject.invokeMethod(self.backend, "recheck_conflicts", Qt.QueuedConnection)
        self.assertTrue(wait_for(self.app, lambda: self.tray.state.get("conflicts")))
        self.assertTrue(self.panel.banner.isVisibleTo(self.panel))
        self.panel.mode_buttons["quiet"].click()
        self.assertTrue(wait_for(self.app, lambda: "running" in self.panel.status.text()))
        self.assertEqual(self.wmi.mode, 2)                       # refused
        self.panel.banner.override.setChecked(True)                     # user allows it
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



@unittest.skipIf(QApplication is None, "PySide6 not installed")
class TestTrayAppViaService(TestTrayApp):
    """Every tray-app test again, but the app talks to the service protocol, as it
    does when running as a normal user."""

    def setUp(self):
        tf.FanBase.setUp(self)
        from loqsmith.ops import Hardware
        from loqsmith.service import protocol
        from loqsmith.service.client import ServiceHardware
        from test_service import Loopback
        from loqsmith.comthread import ThreadConfined
        self.hw = ThreadConfined(
            Hardware(wmi_factory=lambda: self.wmi, bios_factory=lambda: "PQCN31WW"),
            initializer=None)
        self.addCleanup(self.hw.close)
        svc = ServiceHardware(Loopback(protocol.Dispatcher(self.hw, "test")))
        self.backend = Backend(svc)
        self.assertTrue(self.backend.via_service)
        self.tray = TrayApp(self.app, self.backend, use_tray=False)
        self.panel = self.tray.panel

    def test_watchdog_reverts_hot_custom_mode(self):
        # In service mode the service's own thread runs the watchdog; the app only
        # shows the alert it reports.
        alerts = []
        self.backend.alert.connect(lambda t, m: alerts.append(t))
        wait_for(self.app, lambda: self.tray.state)
        self.wmi.mode = 0xFF
        self.wmi.cpu_temp = 98
        for _ in range(3):
            self.hw.watchdog_tick()
        self.assertEqual(self.wmi.mode, 2)
        self.tray._refresh.emit()
        self.assertTrue(wait_for(self.app, lambda: alerts))


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class TestMainWindow(TestTrayApp):
    def setUp(self):
        super().setUp()
        self.tray.open_full_window()
        self.win = self.tray.window
        self.assertTrue(wait_for(self.app, lambda: self.win.details.get("tuning")))

    def tearDown(self):
        self.win.hide()
        super().tearDown()

    def test_tuning_rows_follow_firmware_limits(self):
        page = self.win.tuning_page
        self.assertEqual(set(page.rows), set(tuning.KEYS))
        boost = page.rows["gpu_boost"]
        self.assertIsNone(boost.slider)    # discrete values -> a button for each, not a slider
        self.assertEqual(list(boost.choices.buttons), [10, 15])
        spl = page.rows["cpu_spl"]
        self.assertEqual((spl.slider.minimum(), spl.slider.maximum()), (40, 70))
        self.assertFalse(page.apply_btn.isEnabled())

    def test_apply_tuning_changes(self):
        page = self.win.tuning_page
        page.rows["gpu_boost"].choices.buttons[15].click()
        page.rows["cpu_spl"].spin.setValue(45)
        self.assertTrue(page.apply_btn.isEnabled())
        page.apply_btn.click()
        self.assertTrue(wait_for(self.app, lambda: self.wmi.custom[(2, 1)] == 15
                                 and self.wmi.custom[(1, 2)] == 45))
        self.assertEqual(self.wmi.mode, 0xFF)
        self.assertTrue(wait_for(self.app, lambda: not page.apply_btn.isEnabled()))

    def test_multi_change_is_all_or_nothing(self):
        self.tray._set_features.emit({"cpu_spl": 45, "gpu_tgp": 62})  # 62 not allowed
        self.assertTrue(wait_for(self.app, lambda: "62" in self.win.status.text()))
        self.assertEqual(self.wmi.writes, [])

    def test_fan_editor_locked_until_verified_then_applies(self):
        page = self.win.fans_page
        self.assertFalse(page.editor.isEnabled())
        self.assertFalse(page.lock.isHidden())
        page.verify_btn.click()
        self.assertTrue(wait_for(self.app, lambda: page.editor.isEnabled()))
        page.presets.buttons["cool"].click()
        self.assertTrue(page.apply_btn.isEnabled())
        page.apply_btn.click()
        self.assertTrue(wait_for(self.app, lambda: self.wmi.table[(2, 5)] == fans.PRESETS["cool"]))

    def test_fan_editor_never_below_lenovo_and_monotonic(self):
        ed = self.win.fans_page.editor
        ed.set_levels([1] * 10)                       # below Lenovo's curve -> clamped
        self.assertEqual(ed.levels, [1, 2, 3, 4, 5, 6, 7, 8, 8, 8])
        ed.resize(800, 300)
        ed._drag = 1
        ed._move(ed._pt(1, 6).y())                    # raise step 2 to level 6
        self.assertEqual(ed.levels[:4], [1, 6, 6, 6])  # later points follow
        ed._move(ed._pt(1, 1).y())                    # try to drag below Lenovo
        self.assertEqual(ed.levels[1], 2)

    def test_history_tab_lists_attempts_including_refused(self):
        self.tray._set_features.emit({"gpu_tgp": 62})
        wait_for(self.app, lambda: "62" in self.win.status.text())
        page = self.win.history_page
        self.win.tabs.setCurrentWidget(page)
        page.filter.setCurrentText("Refused")
        self.assertGreaterEqual(page.table.rowCount(), 1)
        self.assertEqual(page.table.item(0, 3).text(), "Refused")

    def test_untested_laptop_shows_why_and_switches_the_controls_off(self):
        win, panel = self.win, self.panel
        machine._known = machine.Machine("LENOVO", "83DV", "NMCN30WW", "LOQ 15IRX9")
        self.tray._refresh.emit()
        self.assertTrue(wait_for(self.app, lambda: panel.read_only and win.tuning_page.rows))
        self.tray._details_wanted.emit(True)
        for busy in (True, False):
            win.set_busy(busy)
            panel.set_busy(busy)
        self.app.processEvents()
        for w in [*panel.mode_buttons.values(), *panel.fan_buttons.values(), panel.restore_btn,
                  *win.mode_buttons.values(), *win.tuning_page.rows.values(),
                  *win.tuning_page.preset_buttons.values(), win.tuning_page.apply_btn,
                  win.fans_page.editor, win.fans_page.apply_btn,
                  *win.fans_page.presets.buttons.values(),
                  *win.device_page.battery.buttons.values(),
                  *win.device_page.backlight.buttons.values(),
                  *win.device_page.locks.values(), win.history_page.restore_btn]:
            self.assertFalse(w.isEnabled(), w)
        for w in (panel, win):
            self.assertIn("not been tested on this laptop", w.banner.words.text())
            self.assertFalse(w.banner.isHidden())
            self.assertTrue(w.banner.pause_btn.isHidden())
        self.assertTrue(win.fans_page.lock.isHidden())
        self.assertIn("only reads", win.status.text())
        # back to normal if the laptop turns out to be a tested one after all
        machine._known = tf.base.TESTED_LAPTOP
        self.tray._refresh.emit()
        self.assertTrue(wait_for(self.app, lambda: win.read_only is None))
        self.assertTrue(win.mode_buttons["quiet"].isEnabled())
        self.assertTrue(panel.mode_buttons["quiet"].isEnabled())
        self.assertTrue(win.history_page.restore_btn.isEnabled())
        self.assertTrue(win.banner.isHidden())

    def test_close_hides_but_app_keeps_running(self):
        self.win.close()
        self.assertFalse(self.win.isVisible())
        self.assertTrue(self.tray.thread.isRunning())


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class TestMessagesToTheApp(unittest.TestCase):
    """What a second start and the installer say to the running app, over a real pipe."""

    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.name = f"LOQsmith-test-{uuid.uuid4().hex}"        # never the real app's
        self.server = QLocalServer()
        self.assertTrue(self.server.listen(self.name))
        self.addCleanup(self.server.close)
        self.done = []
        tray = types.SimpleNamespace(quit=lambda: self.done.append("quit"),
                                     open_panel=lambda: self.done.append("panel"))
        self.server.newConnection.connect(lambda: app_module._answer(self.server, tray))
        self.socks = []                                        # closing one takes its word back

    def say(self, word: bytes) -> None:
        sock = QLocalSocket()
        self.socks.append(sock)
        self.addCleanup(sock.abort)
        sock.connectToServer(self.name)
        self.assertTrue(sock.waitForConnected(1000))
        sock.write(word)

    def test_quit_and_show(self):
        for word, action in ((b"quit", "quit"), (b"show", "panel")):
            self.say(word)
            self.assertTrue(wait_for(self.app, lambda: self.done), word)
            self.assertEqual(self.done, [action])
            self.done.clear()

    def test_anything_else_is_ignored(self):
        for word in (b"", b"quitnow", b"QUIT", b"\0" * 5000):
            self.say(word)
        wait_for(self.app, lambda: self.done, timeout=0.3)
        self.assertEqual(self.done, [])
        self.say(b"show")                                      # and it still listens
        self.assertTrue(wait_for(self.app, lambda: self.done))
        self.assertEqual(self.done, ["panel"])

    def test_the_installer_knows_the_apps_pipe(self):
        from loqsmith import installer
        self.assertEqual(installer.APP_PIPE, "\\\\.\\pipe\\" + app_module.APP_ID)

    def test_a_second_start_opens_the_panel_even_if_the_app_is_busy(self):
        code = ("import sys; sys.path[:0] = sys.argv[2:]; import test_fans\n"
                "from loqsmith.gui import app; app.APP_ID = sys.argv[1]\n"
                "print('starting', flush=True); print(app._single_instance(None))")
        tests = Path(__file__).resolve().parent
        with subprocess.Popen([sys.executable, "-c", code, self.name, str(tests), str(tests.parent)],
                              stdout=subprocess.PIPE, text=True) as second:
            self.assertEqual(second.stdout.readline().strip(), "starting")
            time.sleep(1)                                      # the running app is busy
            self.assertTrue(wait_for(self.app, lambda: self.done))
            self.assertEqual(self.done, ["panel"])
            self.assertEqual(second.communicate(timeout=10)[0].strip(), "None")


class SlowService:
    """Stands in for a service whose answers take long, as when every processor is busy."""

    def __init__(self):
        self.asked, self.answer = [], threading.Event()

    def state(self, gpu_details=False) -> dict:
        self.asked.append("state")
        self.answer.wait(30)
        return {"mode_name": "quiet"}

    uses_service = True


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class TestSlowService(tf.FanBase):
    def test_questions_do_not_pile_up(self):
        app = QApplication.instance() or QApplication([])
        slow, ticks, states = SlowService(), [], []
        backend = Backend(hardware=slow, facts=lambda: ticks.append(1) or {})
        tray = TrayApp(app, backend, use_tray=False)
        backend.state.connect(states.append)
        tray.timer.stop()
        tray.rules_timer.stop()
        self.assertTrue(wait_for(app, lambda: slow.asked))          # it waits for this one
        for _ in range(20):
            tray.timer.timeout.emit()
            tray.rules_timer.timeout.emit()
        slow.answer.set()
        self.assertTrue(wait_for(app, lambda: tray.state and ticks))
        QMetaObject.invokeMethod(backend, "send_automation", Qt.BlockingQueuedConnection)
        app.processEvents()
        self.assertEqual((len(states), len(ticks)), (2, 1))         # the first and one more
        for asked in (states, ticks):                               # and it goes on asking
            before = len(asked)
            tray.timer.timeout.emit()
            tray.rules_timer.timeout.emit()
            self.assertTrue(wait_for(app, lambda: len(asked) > before))
        self.assertTrue(tray.stop())

    def test_quitting_while_the_service_is_slow_is_not_a_crash(self):
        """Up to 0.12.0 Windows logged a crash (0xC0000409): Qt gives up if a thread that
        still runs is destroyed."""
        code = ("import sys; sys.path[:0] = sys.argv[1:]; import test_gui as t\n"
                "app = t.QApplication([]); t.app_module.QUIT_WAIT_MS = 200\n"
                "slow = t.SlowService(); tray = t.TrayApp(app, t.Backend(hardware=slow),"
                " use_tray=False)\n"
                "assert t.wait_for(app, lambda: slow.asked)\n"
                "t.QTimer.singleShot(0, tray.quit if sys.platform == sys.argv[2] else app.quit)\n"
                "sys.exit(t.app_module.run(app, tray))")
        tests = Path(__file__).resolve().parent
        for how in (sys.platform, "Windows ends the session"):
            out = subprocess.run([sys.executable, "-c", code, str(tests.parent), how, str(tests)],
                                 cwd=tests, timeout=60, capture_output=True, text=True)
            self.assertEqual((out.returncode, out.stderr), (0, ""), how)


if __name__ == "__main__":
    unittest.main()
