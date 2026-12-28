# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Games tab, one-click game profiles, launch popup and the performance overlay."""
import os
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import test_devices as td  # noqa: E402  (Windows stubs, fake firmware)
import test_library as tl  # noqa: E402  (a fake PC with six launchers)
from loqsmith import automation as au  # noqa: E402
from loqsmith import display, library  # noqa: E402

try:
    from PySide6.QtCore import QMetaObject, QObject, Qt, Slot
    from PySide6.QtWidgets import QApplication
    from loqsmith.gui.app import GAMES_MS, OVERLAY_MS, TrayApp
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
        self.until_idle()
        self.assertEqual(page.grid.count(), 7)
        return win, page

    def until_idle(self):
        """Until the worker thread has done everything it was asked to."""
        self.app.processEvents()
        QMetaObject.invokeMethod(self.backend, "send_automation", Qt.BlockingQueuedConnection)
        self.app.processEvents()

    def look(self):
        """What the timer does every few minutes."""
        self.tray.games_timer.timeout.emit()
        self.until_idle()

    def steam_installs(self, name="New Game"):
        steam = self.pc.steam / "steamapps"
        tl.make_file(steam / "common" / name / "new.exe")
        (steam / "appmanifest_7.acf").write_text(tl.acf(7, name, name))

    def steam_removes(self):
        (self.pc.steam / "steamapps" / "appmanifest_7.acf").unlink()

    def select(self, page, name):
        for i in range(page.grid.count()):
            if page.grid.item(i).text() == name:
                page.grid.setCurrentRow(i)
                return
        self.fail(f"{name} not listed")

    def check_now(self):
        QMetaObject.invokeMethod(self.backend, "automation_tick", Qt.QueuedConnection)

    def test_the_app_looks_by_itself_when_it_starts(self):
        self.assertTrue(td.wait_for(
            self.app, lambda: "VALORANT" in [g["name"] for g in self.games.games]))
        self.assertIsNone(self.tray.window)
        self.assertEqual((self.tray.games_timer.isActive(), self.tray.games_timer.interval()),
                         (True, GAMES_MS))
        self.tray.stop()
        self.assertFalse(self.tray.games_timer.isActive())

    def test_a_new_game_shows_up_by_itself(self):
        win, page = self.open_games()
        self.steam_installs()
        self.look()
        self.assertEqual(page.grid.count(), 8)
        self.steam_removes()
        win.tabs.setCurrentWidget(win.dashboard)
        self.app.processEvents()
        win.tabs.setCurrentWidget(page)                # opening the page looks, too
        self.assertTrue(td.wait_for(self.app, lambda: page.grid.count() == 7))

    def test_it_does_not_look_while_a_game_runs(self):
        _, page = self.open_games()
        self.facts["running"] = {"dota2.exe"}
        self.check_now()
        self.steam_installs()
        self.look()
        self.assertEqual(page.grid.count(), 7)
        self.facts["running"] = set()
        self.check_now()
        self.look()
        self.assertEqual(page.grid.count(), 8)

    def test_only_a_look_the_user_asked_for_says_that_it_failed(self):
        _, page = self.open_games()
        said = []
        self.backend.result.connect(lambda *words: said.append(words))
        with patch.object(self.games, "scan", side_effect=OSError("disk full")):
            self.look()
            self.assertEqual(said, [])
            page.rescan_btn.click()
            self.assertTrue(td.wait_for(self.app, lambda: said))
        self.assertEqual(said, [("error", "Could not look for games: disk full")])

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
        page._starter = lambda start: started.append(start.target)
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
        opened = []
        auto._open = lambda rule: (opened.append(rule["name"]), {**rule, "name": "Souls"})[1]
        page.buttons["profile"].click()                       # the same rule, not one more
        self.until_idle()
        self.assertEqual(opened, ["ELDEN RING"])
        self.assertEqual([r["name"] for r in self.backend.engine.rules][1:], ["Souls"])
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
        self.assertTrue(td.wait_for(self.app, lambda: page.grid.count() == 6))
        self.assertTrue(page.unhide_btn.isVisibleTo(page))
        exe = tl.make_file(Path(self.tmp.name) / "Emu" / "Dolphin.exe")
        page.request_add.emit(str(exe), "Dolphin")
        self.assertTrue(td.wait_for(self.app, lambda: page.grid.count() == 7))

    def test_adding_a_game_that_was_found_by_itself(self):
        _, page = self.open_games()
        said = []
        self.backend.result.connect(lambda *words: said.append(words))
        page.request_add.emit(str(self.pc.valorant / "VALORANT.exe"), "VALORANT")
        self.assertTrue(td.wait_for(self.app, lambda: said))
        self.assertEqual(said, [("ok", "VALORANT is already in the library")])
        self.assertEqual(page.grid.count(), 7)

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

    def game_runs(self):
        self.facts["running"] = {"dota2.exe"}
        self.check_now()
        self.until_idle()

    def test_the_overlay_s_switch_counts_while_a_game_runs(self):
        """0.14.0, as first built: nothing happened before the next game."""
        _, page = self.open_games()
        box = self.tray.overlay
        self.game_runs()
        self.assertFalse(box.isVisible())
        page.overlay_auto.click()
        self.until_idle()
        self.assertTrue(box.isVisible())
        page.overlay_auto.click()
        self.until_idle()
        self.assertFalse(box.isVisible())

    def test_an_overlay_shown_or_put_away_by_hand_stays_so(self):
        _, page = self.open_games()
        box = self.tray.overlay
        page.overlay_auto.click()
        self.game_runs()
        self.assertTrue(box.isVisible())
        self.tray.set_overlay(False)                       # as the tray menu does it
        self.tray._send_library.emit()                     # as a window does that opens
        self.until_idle()
        self.assertFalse(box.isVisible())
        self.tray.set_overlay(True)
        page.overlay_auto.click()
        self.until_idle()
        self.assertTrue(box.isVisible())

    def test_the_last_click_on_the_overlay_s_settings_counts(self):
        """The worker can be busy for seconds, for example after the window has opened. What it
        sends before it has read the click still has the old setting: up to then the switch
        jumped back, and who clicked it again had switched it off."""
        _, page = self.open_games()
        box, free, shown = self.tray.overlay, threading.Event(), []

        class Witness(QObject):                            # lives in the window's thread
            @Slot(dict)
            def look(self, _data):
                size = [key for key, b in page.overlay_size.buttons.items() if b.isChecked()]
                shown.append((page.overlay_auto.isChecked(), *size,
                              page.overlay_corner.currentData()))
        witness = Witness()
        self.backend.library_state.connect(witness.look)   # after the page, which came first
        with patch.object(self.games, "scan", side_effect=lambda **_how: free.wait(20)):
            self.tray.look_for_games()                     # now the worker is busy
            page.overlay_auto.click()
            page.overlay_size.buttons["fps"].click()
            page.overlay_corner.setCurrentIndex(page.overlay_corner.findData("bottom-left"))
            page.overlay_corner.activated.emit(page.overlay_corner.currentIndex())
            at_once = (self.tray.overlay_auto, box.shape, box.corner)
            free.set()
            self.until_idle()
        chosen = (True, "fps", "bottom-left")
        with self.subTest("the overlay does not wait for the worker"):
            self.assertEqual(at_once, chosen)
        with self.subTest("the page never jumps back"):
            self.assertGreater(len(shown), 1)
            self.assertEqual(set(shown), {chosen})
        kept = library.Library(self.games.path.parent, self.pc.reg, self.pc.env)   # next start
        self.assertEqual((kept.overlay_auto, kept.overlay_size, kept.overlay_corner), chosen)

    def test_the_overlay_s_look_is_chosen_with_the_games(self):
        _, page = self.open_games()
        box = self.tray.overlay
        self.tray.set_overlay(True)
        self.assertEqual((box.shape, box.corner), ("line", "top-right"))
        page.overlay_size.buttons["fps"].click()
        self.assertEqual(box.shape, "fps")
        page.overlay_corner.setCurrentIndex(page.overlay_corner.findData("bottom-left"))
        page.overlay_corner.activated.emit(page.overlay_corner.currentIndex())
        self.assertEqual(box.corner, "bottom-left")
        self.until_idle()                                  # the worker saves it
        kept = library.Library(self.games.path.parent, self.pc.reg, self.pc.env)   # next start
        self.assertEqual((kept.overlay_size, kept.overlay_corner), ("fps", "bottom-left"))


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
