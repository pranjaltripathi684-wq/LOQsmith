# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Games tab, one-click game profiles, launch popup and the performance overlay."""
import os
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import test_devices as td  # noqa: E402  (Windows stubs, fake firmware)
import test_library as tl  # noqa: E402  (fake Steam/Epic/GOG/Ubisoft PC)
from loqsmith import automation as au  # noqa: E402
from loqsmith import display, library  # noqa: E402

try:
    from PySide6.QtCore import QMetaObject, Qt
    from PySide6.QtWidgets import QApplication
    from loqsmith.gui.app import OVERLAY_MS, TrayApp
    from loqsmith.gui.backend import Backend
    from loqsmith.gui import theme
    from loqsmith.gui.overlay import rows_for, temp_color
except ImportError:  # pragma: no cover
    QApplication = None


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class TestGames(td.HardwareBase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        self.pc = tl.World()
        self.pc.setUp()
        self.facts = {"on_ac": True, "running": set()}
        self.games = library.Library(Path(self.tmp.name) / "user", self.pc.reg, self.pc.env)
        self.backend = Backend(hardware=self.hw, display=display.Display(td.FakeDisplayApi()),
                               facts=lambda: dict(self.facts), games=self.games)
        self.tray = TrayApp(self.app, self.backend, use_tray=False)
        self.tray.rules_timer.stop()
        self.assertTrue(td.wait_for(self.app, lambda: self.tray.state.get("devices")))

    def tearDown(self):
        self.tray.timer.stop()
        self.tray.thread.quit()
        self.tray.thread.wait(30000)
        self.tray.overlay.hide()
        if self.tray.window is not None:
            self.tray.window.close()
        super().tearDown()

    def open_games(self):
        self.tray.open_full_window()
        win = self.tray.window
        win.tabs.setCurrentWidget(win.games_page)      # first open scans
        page = win.games_page
        self.assertTrue(td.wait_for(self.app, lambda: page.grid.count() == 5))
        return win, page

    def select(self, page, name):
        for i in range(page.grid.count()):
            if page.grid.item(i).text() == name:
                page.grid.setCurrentRow(i)
                return
        self.fail(f"{name} not listed")

    def check_now(self):
        QMetaObject.invokeMethod(self.backend, "automation_tick", Qt.QueuedConnection)

    def test_library_search_and_details(self):
        _, page = self.open_games()
        page.search.setText("ring")
        self.assertEqual([page.grid.item(i).text() for i in range(page.grid.count())],
                         ["ELDEN RING"])
        page.search.setText("")
        page.source.setCurrentIndex(page.source.findData("epic"))
        self.assertEqual(page.grid.item(0).text(), "Alan Wake 2")
        page.source.setCurrentIndex(0)
        self.select(page, "ELDEN RING")
        self.assertIn("eldenring.exe", page.runs_as.text())
        self.assertIn("Profile: none", page.profile.text())

    def test_play_starts_through_the_launcher_and_pops_up(self):
        win, page = self.open_games()
        started = []
        page._starter = lambda target, cwd: started.append(target)
        self.select(page, "ELDEN RING")
        page.buttons["play"].click()
        self.assertEqual(started, ["steam://rungameid/1245620"])
        self.assertTrue(td.wait_for(self.app, lambda: self.tray.osd.isVisible()))
        self.assertEqual((self.tray.osd.title, self.tray.osd.value), ("Starting", "ELDEN RING"))

    def test_one_click_profile_runs_while_the_game_does(self):
        win, page = self.open_games()
        auto = win.automation_page
        auto._open = lambda rule: au.validate_rule(rule)     # user presses Save
        self.select(page, "ELDEN RING")
        page.buttons["profile"].click()
        self.assertTrue(td.wait_for(self.app, lambda: "Profile: ELDEN RING (on)"
                                    in page.profile.text()))
        self.assertEqual(page.buttons["profile"].text(), "Edit profile")
        self.facts["running"] = {"eldenring.exe"}
        self.check_now()
        self.check_now()
        self.assertTrue(td.wait_for(self.app, lambda: self.wmi.mode == 3))   # Performance
        self.facts["running"] = set()
        self.check_now()
        self.check_now()
        self.assertTrue(td.wait_for(self.app, lambda: self.wmi.mode == 2))   # back

    def test_hide_and_add(self):
        win, page = self.open_games()
        self.select(page, "Dota 2")
        page.buttons["hide"].click()
        self.assertTrue(td.wait_for(self.app, lambda: page.grid.count() == 4))
        self.assertTrue(page.unhide_btn.isVisibleTo(page))
        exe = tl.make_file(Path(self.tmp.name) / "Emu" / "Dolphin.exe")
        page.request_add.emit(str(exe), "Dolphin")
        self.assertTrue(td.wait_for(self.app, lambda: page.grid.count() == 5))

    def test_overlay_toggle_and_auto_show_while_a_game_runs(self):
        self.tray.set_overlay(True)
        self.assertTrue(self.tray.overlay.isVisible())
        self.assertEqual(self.tray.timer.interval(), OVERLAY_MS)
        self.tray.set_overlay(False)
        self.assertFalse(self.tray.overlay.isVisible())
        _, page = self.open_games()
        page.overlay_auto.setChecked(True)
        self.assertTrue(td.wait_for(self.app, lambda: self.tray.overlay_auto))
        self.facts["running"] = {"dota2.exe"}
        self.check_now()
        self.assertTrue(td.wait_for(self.app, lambda: self.tray.overlay.isVisible()))
        self.assertTrue(self.tray.overlay.auto)
        self.facts["running"] = set()
        self.check_now()
        self.assertTrue(td.wait_for(self.app, lambda: not self.tray.overlay.isVisible()))


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class TestOverlayRows(unittest.TestCase):
    def test_rows(self):
        st = {"mode_name": "performance",
              "sensors": {"cpu_temp_c": 81, "gpu_temp_c": 66, "cpu_freq_mhz": 4320,
                          "nvidia": {"power.draw": "52.31", "clocks.gr": "1650",
                                     "utilization.gpu": "97"}}}
        rows = rows_for(st)
        self.assertEqual([r[0] for r in rows], ["CPU", "GPU", "Load", "Mode"])
        self.assertEqual(rows[0][1], "81°C")
        self.assertEqual(rows[1][1], "66°C   52 W   1650 MHz")
        self.assertEqual(rows[2][1], "GPU 97%")
        self.assertEqual([temp_color(t) for t in (60, 81, 95, None)],
                         [theme.OK, theme.WARN, theme.BAD, theme.TEXT])
        self.assertEqual([r[0] for r in rows_for({})], ["CPU", "GPU"])     # nothing known yet
        fps = rows_for({"fps": {"fps": 143.6, "low1": 98.2}})
        self.assertEqual(fps[0], ("FPS", "144   1% low 98", theme.TEXT))


if __name__ == "__main__":
    unittest.main()
