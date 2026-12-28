# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Automatic profiles: the rules engine, rule checks, files and the system facts."""
import contextlib
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from loqsmith import automation as au
from loqsmith import sysinfo


def rule(name, when, do, apps=None, enabled=True):
    return au.validate_rule({"name": name, "when": when, "apps": apps or [], "do": do,
                             "enabled": enabled})


class World:
    """Fake laptop: settings change when the engine asks, facts change when we say."""

    def __init__(self):
        self.current = {"power_mode": "balanced", "fans": "lenovo",
                        "battery_mode": "conservation", "keyboard_light": 2,
                        "refresh_rate": 144}
        self.rates = [60, 75, 100, 120, 144]
        self.facts = {"on_ac": True, "running": set()}
        self.done = []

    def tick(self, engine, n=1):
        for _ in range(n):
            if engine.observe(self.facts):
                for ch in engine.plan(dict(self.current), self.rates):
                    self.current[ch.setting] = ch.value
                    self.done.append((ch.setting, ch.value, ch.why))


BATTERY = dict(name="On battery", when="battery",
               do={"power_mode": "quiet", "refresh_rate": "lowest", "keyboard_light": 0})
GAME = dict(name="Elden Ring", when="app", apps=["eldenring.exe"],
            do={"power_mode": "performance", "refresh_rate": "highest"})


class TestEngine(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.battery, self.game = rule(**BATTERY), rule(**GAME)
        self.e = au.Engine([self.battery, self.game])
        self.w.tick(self.e)                      # first check: nothing holds

    def test_battery_rule_after_two_checks_and_back_on_ac(self):
        self.w.facts["on_ac"] = False
        self.w.tick(self.e)
        self.assertEqual(self.w.current["refresh_rate"], 144)      # one check: wait
        self.w.tick(self.e)
        self.assertEqual((self.w.current["power_mode"], self.w.current["refresh_rate"],
                          self.w.current["keyboard_light"]), ("quiet", 60, 0))
        self.assertIn(("refresh_rate", 60, "Rule: On battery"), self.w.done)
        self.w.facts["on_ac"] = True
        self.w.tick(self.e, 2)
        self.assertEqual((self.w.current["power_mode"], self.w.current["refresh_rate"],
                          self.w.current["keyboard_light"]), ("balanced", 144, 2))
        self.assertIn(("refresh_rate", 144, "Rule ended: On battery"), self.w.done)

    def test_a_one_check_blip_changes_nothing(self):
        for on_ac in (False, True, False, True):
            self.w.facts["on_ac"] = on_ac
            self.w.tick(self.e)
        self.assertEqual(self.w.done, [])

    def test_game_wins_per_setting_and_battery_rule_keeps_the_rest(self):
        self.w.facts["on_ac"] = False
        self.w.tick(self.e, 2)
        self.w.facts["running"] = {"eldenring.exe", "explorer.exe"}
        self.w.tick(self.e, 2)
        # the game decides mode and refresh rate; the light stays as the battery rule set it
        self.assertEqual((self.w.current["power_mode"], self.w.current["refresh_rate"],
                          self.w.current["keyboard_light"]), ("performance", 144, 0))
        self.w.facts["running"] = set()
        self.w.tick(self.e, 2)
        # game over, still on battery: back to the battery rule's values, not the originals
        self.assertEqual((self.w.current["power_mode"], self.w.current["refresh_rate"]),
                         ("quiet", 60))
        self.w.facts["on_ac"] = True
        self.w.tick(self.e, 2)
        self.assertEqual((self.w.current["power_mode"], self.w.current["refresh_rate"],
                          self.w.current["keyboard_light"]), ("balanced", 144, 2))

    def test_what_you_change_yourself_is_never_undone(self):
        self.w.facts["running"] = {"eldenring.exe"}
        self.w.tick(self.e, 2)
        self.w.current["power_mode"] = "quiet"              # Fn+Q during the game
        self.w.tick(self.e, 3)
        self.assertEqual(self.w.current["power_mode"], "quiet")  # not re-applied
        self.w.facts["running"] = set()
        self.w.tick(self.e, 2)
        self.assertEqual(self.w.current["power_mode"], "quiet")  # not reverted either
        self.assertEqual(self.w.current["refresh_rate"], 144)    # untouched one reverted
        self.assertTrue(any("stays as you set it" in line for line in self.e.log))

    def test_editing_an_active_rule_applies_the_new_value(self):
        self.w.facts["on_ac"] = False
        self.w.tick(self.e, 2)
        changed = dict(BATTERY, do={"power_mode": "quiet", "refresh_rate": 100,
                                    "keyboard_light": 0})
        self.e.set_rules([dict(rule(**changed), id=self.battery["id"]), self.game])
        self.w.tick(self.e)
        self.assertEqual(self.w.current["refresh_rate"], 100)

    def test_switching_a_rule_off_reverts_at_once(self):
        self.w.facts["on_ac"] = False
        self.w.tick(self.e, 2)
        self.e.set_rules([dict(self.battery, enabled=False), self.game])
        self.w.tick(self.e)
        self.assertEqual((self.w.current["power_mode"], self.w.current["refresh_rate"]),
                         ("balanced", 144))

    def test_deleting_an_active_rule_reverts(self):
        self.w.facts["on_ac"] = False
        self.w.tick(self.e, 2)
        self.e.set_rules([self.game])
        self.w.tick(self.e)
        self.assertEqual(self.w.current["keyboard_light"], 2)
        self.assertIn(("keyboard_light", 2, "Rule ended: On battery"), self.w.done)

    def test_refresh_rates(self):
        res = au.Engine._resolve
        self.assertEqual(res("refresh_rate", "lowest", [144, 60, 120]), 60)
        self.assertEqual(res("refresh_rate", "highest", [144, 60, 120]), 144)
        self.assertEqual(res("refresh_rate", 90, [60, 100, 144]), 100)   # nearest offered
        self.assertIsNone(res("refresh_rate", "lowest", []))             # screen off
        self.w.rates = []
        self.w.facts["on_ac"] = False
        self.w.tick(self.e, 2)
        self.assertEqual(self.w.current["refresh_rate"], 144)
        self.assertTrue(any("skipped" in line for line in self.e.log))

    def test_refused_change_waits_for_retry(self):
        self.w.facts["on_ac"] = False
        self.e.observe(self.w.facts)
        self.e.observe(self.w.facts)
        changes = self.e.plan(dict(self.w.current), self.w.rates)
        mode = next(c for c in changes if c.setting == "power_mode")
        self.e.failed_change(mode, "Lenovo Vantage is running")
        self.assertFalse(self.e.observe(self.w.facts))       # no retry on every check
        self.assertTrue(self.e.retry_failed())               # e.g. Vantage was paused
        self.assertTrue(self.e.observe(self.w.facts))
        again = self.e.plan(dict(self.w.current), self.w.rates)
        self.assertEqual([(c.setting, c.value) for c in again], [("power_mode", "quiet")])
        self.assertEqual(self.e.baseline["power_mode"], "balanced")   # original kept

    def test_restart_mid_game_still_reverts_when_it_ends(self):
        self.w.facts["running"] = {"eldenring.exe"}
        self.w.tick(self.e, 2)
        saved = json.loads(json.dumps(self.e.state()))       # through the file format
        e2 = au.Engine([self.battery, self.game], saved)
        self.w.tick(e2, 2)                                    # game still running: no change
        self.assertEqual(self.w.current["power_mode"], "performance")
        self.w.facts["running"] = set()
        self.w.tick(e2, 2)
        self.assertEqual((self.w.current["power_mode"], self.w.current["refresh_rate"]),
                         ("balanced", 144))

    def test_tampered_state_is_dropped(self):
        e = au.Engine([self.battery], {"active": ["nothere1"],
                                       "owner": {"power_mode": "../../x", "fans": "1234abcd",
                                                 "refresh_rate": "1234abcd"},
                                       "applied": {"fans": "turbo", "refresh_rate": 60},
                                       "baseline": {"refresh_rate": "rm -rf"}})
        self.assertEqual(e.owner, {"refresh_rate": "1234abcd"})
        self.assertEqual(e.baseline, {})
        self.assertEqual(e.active, {})

    def test_forget_after_restore_all(self):
        self.w.facts["on_ac"] = False
        self.w.tick(self.e, 2)
        self.e.forget()
        self.w.facts["on_ac"] = True
        self.w.tick(self.e, 2)
        self.assertEqual(self.w.current["power_mode"], "quiet")   # nothing left to undo


class TestRules(unittest.TestCase):
    def test_bad_rules_say_what_is_wrong(self):
        cases = [
            ({"name": "", "when": "ac", "do": {"power_mode": "quiet"}}, "Name"),
            ({"name": "x", "when": "sometimes", "do": {"power_mode": "quiet"}}, "When"),
            ({"name": "x", "when": "app", "apps": [], "do": {"power_mode": "quiet"}}, "Apps"),
            ({"name": "x", "when": "app", "apps": ["C:\\games\\x.exe"],
              "do": {"power_mode": "quiet"}}, "not a program name"),
            ({"name": "x", "when": "app", "apps": ["x.bat"], "do": {"power_mode": "quiet"}},
             "not a program name"),
            ({"name": "x", "when": "ac", "do": {}}, "at least one"),
            ({"name": "x", "when": "ac", "do": {"power_mode": "turbo"}}, "Power mode"),
            ({"name": "x", "when": "ac", "do": {"refresh_rate": 9000}}, "Refresh rate"),
            ({"name": "x", "when": "ac", "do": {"keyboard_light": True}}, "Keyboard light"),
            ({"name": "x", "when": "ac", "do": {"shell": "calc.exe"}}, "unknown setting"),
            ({"name": "x", "when": "ac", "do": {"power_mode": "quiet"}, "run": "x"},
             "unknown field"),
            ({"name": "x", "when": "ac", "apps": ["a.exe"], "do": {"power_mode": "quiet"}},
             "Apps only"),
            ({"name": "x", "when": "ac", "do": {"fans": "max", "power_mode": "performance"}},
             "Custom mode"),
        ]
        for raw, words in cases:
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError) as cm:
                    au.validate_rule(raw)
                self.assertIn(words, str(cm.exception))

    def test_clean_rule(self):
        r = au.validate_rule({"name": " Game ", "when": "app",
                              "apps": ["EldenRing.exe", "eldenring.exe"],
                              "do": {"fans": "max"}})
        self.assertEqual((r["name"], r["apps"], r["do"]),
                         ("Game", ["eldenring.exe"], {"power_mode": "custom", "fans": "max"}))
        self.assertRegex(r["id"], r"^[0-9a-f]{8}$")
        self.assertEqual(au.describe_when(r), "When eldenring.exe runs")
        self.assertEqual(au.describe_do(r), "custom mode, max fans")
        self.assertEqual(au.describe_do(au.validate_rule(dict(BATTERY))),
                         "quiet mode, light off, lowest refresh")


class TestStore(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.store = au.Store(self.dir)

    def test_first_start_adds_a_switched_off_example(self):
        engine, problems = self.store.load()
        self.assertEqual(problems, [])
        self.assertEqual(len(engine.rules), 1)
        self.assertFalse(engine.rules[0]["enabled"])
        self.assertTrue(self.store.rules_path.exists())

    def test_bad_rules_are_left_out_and_reported(self):
        good = au.validate_rule(dict(BATTERY))
        self.store.rules_path.write_text(json.dumps({"rules": [good, {"name": "bad"}]}))
        engine, problems = self.store.load()
        self.assertEqual([r["id"] for r in engine.rules], [good["id"]])
        self.assertIn("rule 2 left out", problems[0])

    def test_unreadable_file_is_reported_and_kept(self):
        self.store.rules_path.write_text("{not json")
        engine, problems = self.store.load()
        self.assertEqual(engine.rules, [])
        self.assertIn("could not be read", problems[0])
        self.assertEqual(self.store.rules_path.read_text(), "{not json")   # not overwritten

    def test_rules_are_on_the_disk_before_they_replace_the_old_ones(self):
        steps = []
        with mock.patch("os.fsync", lambda _fd: steps.append("content")), \
                mock.patch("os.replace", lambda *_: steps.append("name")):
            au.save_rules(self.store.rules_path, [])
        self.assertEqual(steps, ["content", "name"])

    def test_state_round_trip(self):
        engine, _ = self.store.load()
        engine.set_rules([au.validate_rule(dict(BATTERY, enabled=True))])
        w = World()
        w.facts["on_ac"] = False
        w.tick(engine, 2)
        self.store.save_rules(engine.rules)
        self.store.save_state(engine)
        again, _ = self.store.load()
        self.assertEqual(again.owner, engine.owner)
        self.assertEqual(again.baseline["refresh_rate"], 144)


class TestSysinfo(unittest.TestCase):
    def test_unknown_off_windows(self):
        if sysinfo.sys.platform == "win32":
            self.skipTest("Windows: real values")
        self.assertIsNone(sysinfo.on_ac())
        self.assertEqual(sysinfo.running_exes(), set())

    def test_apps_to_pick_hides_windows_itself(self):
        self.assertEqual(sysinfo.apps_to_pick({"svchost.exe", "eldenring.exe", "system",
                                               "steam.exe", "dwm.exe"}),
                         ["eldenring.exe", "steam.exe"])


if __name__ == "__main__":
    unittest.main()


# ---- reasons in History (service and direct) --------------------------------------------

import test_devices as td  # noqa: E402  (Windows stubs, fake firmware, Loopback)
from loqsmith import journal  # noqa: E402
from loqsmith.service import protocol  # noqa: E402
from loqsmith.service.client import ServiceHardware  # noqa: E402


class TestReasons(td.HardwareBase):
    def setUp(self):
        super().setUp()
        self.svc = ServiceHardware(td.Loopback(protocol.Dispatcher(self.hw, "test")))

    def test_service_records_why_next_to_the_caller(self):
        with self.svc.because("Rule: On battery"):
            self.svc.set_keyboard_backlight(0)
        self.svc.set_keyboard_backlight(1)                 # outside: no reason
        a, b = journal.tail(2)
        self.assertEqual(a["reason"], "Rule: On battery")
        self.assertIn("pid 4242", a["source"])             # caller still set by the service
        self.assertNotIn("reason", b)

    def test_direct_mode_records_why_too(self):
        with self.hw.because("Rule: Gaming"):
            self.hw.set_mode("performance")
        self.assertEqual(journal.tail(1)[0]["reason"], "Rule: Gaming")

    def test_bad_why_is_refused(self):
        d = protocol.Dispatcher(self.hw, "test")
        for why in ("x" * 121, "two\nlines", 42, "   "):
            req = json.dumps({"v": 1, "op": "set_mode", "args": {"name": "quiet"},
                              "why": why}).encode()
            out = json.loads(d.handle(req, "caller"))
            self.assertEqual(out["error"]["kind"], "invalid", why)
        self.assertEqual(self.wmi.mode, 2)                  # nothing changed


# ---- the tray app running the rules --------------------------------------------------

from loqsmith import display  # noqa: E402

try:
    from PySide6.QtCore import QMetaObject, Qt
    from PySide6.QtWidgets import QApplication
    from loqsmith.gui.backend import Backend
    from loqsmith.gui.app import TrayApp
    from loqsmith.gui.rules import RuleDialog
except ImportError:  # pragma: no cover - PySide6 not installed
    QApplication = None

SCREEN = "\\\\.\\DISPLAY1"


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class TestBackendRules(td.HardwareBase):
    def setUp(self):
        super().setUp()
        self.app = QApplication.instance() or QApplication([])
        self.api = td.FakeDisplayApi()
        self.facts = {"on_ac": True, "running": set()}
        self.store = au.Store(Path(self.tmp.name) / "rules")
        self.backend = Backend(hardware=self.hw, display=display.Display(self.api),
                               store=self.store, facts=lambda: dict(self.facts))
        self.popups = []
        self.backend.osd.connect(lambda *a: self.popups.append(a))
        self.backend.set_rules([dict(BATTERY, enabled=True), dict(GAME, enabled=True)])

    def tick(self, n=2):
        for _ in range(n):
            self.backend.automation_tick()

    def reasons(self):
        return [e.get("reason") for e in journal.tail(30)]

    def test_unplugging_applies_the_rule_and_plugging_in_puts_things_back(self):
        self.facts["on_ac"] = False
        self.tick()
        self.assertEqual((self.wmi.mode, self.fw.kb, self.api.hz[SCREEN]), (1, 0, 60))
        self.assertIn("Rule: On battery", self.reasons())
        self.assertEqual(self.popups[-1], ("rule", "On battery", "Quiet · Light off · 60 Hz"))
        self.facts["on_ac"] = True
        self.tick()
        self.assertEqual((self.wmi.mode, self.fw.kb, self.api.hz[SCREEN]), (2, 2, 144))
        self.assertIn("Rule ended: On battery", self.reasons())
        # the rules engine's state is saved for the next start
        self.assertTrue(self.store.state_path.exists())

    def test_game_rule_through_the_service(self):
        svc = ServiceHardware(td.Loopback(protocol.Dispatcher(self.hw, "test")))
        backend = Backend(hardware=svc, display=display.Display(self.api), store=self.store,
                          facts=lambda: dict(self.facts))
        backend.set_rules([dict(GAME, enabled=True)])
        self.facts["running"] = {"eldenring.exe"}
        for _ in range(2):
            backend.automation_tick()
        self.assertEqual(self.wmi.mode, 3)
        e = [x for x in journal.tail(10) if x["action"] == "set_power_mode"][-1]
        self.assertEqual(e["reason"], "Rule: Elden Ring")
        self.assertIn("pid 4242", e["source"])

    def test_refused_while_vantage_runs_then_done_once_it_is_paused(self):
        self.conflicts = ["Critical Service for Lenovo Vantage (LenovoVantageService)"]
        self.hw.recheck_conflicts()
        self.backend.refresh()
        self.facts["on_ac"] = False
        self.tick()
        self.assertEqual((self.wmi.mode, self.api.hz[SCREEN]), (2, 60))  # screen is not gated
        self.assertTrue(any("not changed - Lenovo Vantage is running" in line
                            for line in self.backend.engine.log))
        self.tick(3)
        self.assertEqual(self.wmi.mode, 2)                   # no retry on every check
        self.conflicts = []
        self.hw.recheck_conflicts()
        self.backend.refresh()                               # Vantage paused
        self.tick(1)
        self.assertEqual((self.wmi.mode, self.fw.kb), (1, 0))

    def test_restore_all_leaves_nothing_for_rules_to_undo(self):
        self.facts["on_ac"] = False
        self.tick()
        self.backend.restore_all()
        self.assertEqual(self.backend.engine.owner, {})

    def test_invalid_rules_are_not_saved(self):
        results = []
        self.backend.result.connect(lambda level, msg: results.append(msg))
        self.backend.set_rules([{"name": "x", "when": "app", "apps": [], "do": {}}])
        self.assertIn("Rules not saved", results[-1])
        self.assertEqual(len(au.load_rules(self.store.rules_path)[0]), 2)


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class TestAutomationTab(td.HardwareBase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        self.api = td.FakeDisplayApi()
        self.facts = {"on_ac": True, "running": set()}
        self.backend = Backend(hardware=self.hw, display=display.Display(self.api),
                               facts=lambda: dict(self.facts))
        self.tray = TrayApp(self.app, self.backend, use_tray=False)
        self.tray.rules_timer.stop()                 # the test drives the checks itself
        self.panel = self.tray.panel
        self.assertTrue(td.wait_for(self.app, lambda: self.tray.state.get("devices")))

    def tearDown(self):
        self.tray.timer.stop()
        self.tray.thread.quit()
        self.tray.thread.wait(30000)
        self.panel.close()
        if self.tray.window is not None:
            self.tray.window.close()
        super().tearDown()

    def check_now(self):
        QMetaObject.invokeMethod(self.backend, "automation_tick", Qt.QueuedConnection)

    def until_idle(self):
        """Until the worker thread has done everything it was asked to."""
        self.app.processEvents()
        QMetaObject.invokeMethod(self.backend, "send_automation", Qt.BlockingQueuedConnection)
        self.app.processEvents()

    def page_with(self, *names):
        """The page with one rule for each name, as if they had been saved long ago."""
        self.until_idle()
        self.backend.engine.set_rules([rule(n, "battery", {"power_mode": "quiet"}) for n in names])
        self.check_now()
        self.tray.open_full_window()
        self.until_idle()
        page = self.tray.window.automation_page
        self.assertEqual(self.on_page(page), list(names))
        return page

    @contextlib.contextmanager
    def busy_worker(self):
        """It has read the first change, but its answer has to wait for the end of the block."""
        go_on, facts = threading.Event(), self.backend.facts
        with mock.patch.object(self.backend, "facts",
                               side_effect=lambda: (go_on.wait(20), facts())[1]):
            yield go_on
            go_on.set()
            self.until_idle()

    @staticmethod
    def names(rules):
        return [r["name"] + ("" if r["enabled"] else " off") for r in rules]

    @staticmethod
    def on_page(page):
        rows = [[page.table.item(i, c) for c in (0, 1)] for i in range(page.table.rowCount())]
        return [name.text().removeprefix("● ") + ("" if on.checkState() == Qt.Checked else " off")
                for on, name in rows]

    def test_a_second_change_builds_on_the_first(self):
        """The worker needs a second or so for its answer, and longer when it is busy. Up to
        0.13.2 every change began with the rules of its last answer, so the second one undid
        the first: a deleted rule came back, a new one was gone."""
        def picked(row, key):
            return lambda: (page.table.selectRow(row), page.buttons[key].click())

        def pressed(key):
            return lambda: page.buttons[key].click()

        def off(row):
            return lambda: page.table.item(row, 0).setCheckState(Qt.Unchecked)
        for what, first, second, wanted in (
                ("delete two", picked(0, "delete"), picked(1, "delete"), ["C"]),
                ("move one twice", picked(0, "down"), pressed("down"), ["B", "C", "A"]),
                ("move one and switch it off", picked(0, "down"), off(0), ["B", "A off", "C"]),
                ("move one and edit it", picked(0, "down"), pressed("edit"), ["B", "A2", "C"]),
                ("add one, switch another off", pressed("add"), off(1), ["A", "B off", "C", "New"]),
                ("edit one and switch it off", picked(0, "edit"), off(0), ["A2 off", "B", "C"]),
                ("switch one off and edit it", off(0), picked(0, "edit"), ["A2 off", "B", "C"]),
                ("switch two off", off(0), off(1), ["A off", "B off", "C"]),
                ("double-click on Delete", picked(0, "delete"), pressed("delete"), ["B", "C"])):
            with self.subTest(what):
                page = self.page_with("A", "B", "C")
                page._open = lambda old: ({**old, "name": old["name"] + "2"} if old else
                                          rule("New", "battery", {"power_mode": "quiet"}))
                with self.busy_worker():
                    first()
                    second()
                saved, _ = au.load_rules(self.backend.store.rules_path)
                self.assertEqual((self.names(self.backend.engine.rules), self.names(saved),
                                  self.on_page(page)), (wanted, wanted, wanted))

    def test_the_editor_changes_the_rule_it_was_opened_for(self):
        """The answer to the change before can arrive while it is open."""
        page = self.page_with("A", "B", "C")
        with self.busy_worker() as go_on:
            def edited(old):
                go_on.set()
                self.until_idle()
                self.assertEqual(self.on_page(page), ["B", "A", "C"])
                return {**old, "name": "A2"}
            page._open = edited
            page.table.selectRow(0)
            page.buttons["down"].click()
            page.buttons["edit"].click()
        self.assertEqual(self.names(self.backend.engine.rules), ["B", "A2", "C"])

    def test_a_late_answer_leaves_the_selection_alone(self):
        page = self.page_with("A", "B", "C")

        def selected():
            return page.table.item(page.selected_row(), 1).text()
        with self.busy_worker():
            page.table.selectRow(0)
            page.buttons["down"].click()
        self.assertEqual((self.on_page(page), selected()), (["B", "A", "C"], "A"))
        with self.busy_worker():
            page.buttons["up"].click()
            page.table.selectRow(2)                        # picked while A still moves
        self.assertEqual((self.on_page(page), selected()), (["A", "B", "C"], "C"))

    def test_news_from_before_a_click_does_not_undo_it(self):
        """Unplugged, and a click on the page in the same moment: the worker is starting a
        profile, and what it reports then still has the rules from before the click."""
        page = self.page_with("A", "B", "C")
        asked, turns, reports = threading.Semaphore(0), threading.Semaphore(0), []

        def facts():
            asked.release()
            turns.acquire(timeout=20)
            return dict(self.facts)
        self.backend.automation_state.connect(lambda d: reports.append(self.names(d["rules"])))
        with mock.patch.object(self.backend, "facts", side_effect=facts):
            try:
                self.facts["on_ac"] = False
                self.check_now()
                self.check_now()
                turns.release()                            # the first check only takes note
                self.assertTrue(asked.acquire(timeout=20) and asked.acquire(timeout=20))
                page.table.item(1, 0).setCheckState(Qt.Unchecked)
                turns.release()                            # the second one starts the profiles
                self.assertTrue(asked.acquire(timeout=20))     # and now it has read the click
                self.app.processEvents()
                self.assertEqual(reports, [["A", "B", "C"]])
                with self.subTest("the switch does not jump back"):
                    self.assertEqual(self.on_page(page), ["A", "B off", "C"])
                page.table.selectRow(2)
                page.buttons["delete"].click()
            finally:
                turns.release(10)
            self.until_idle()
        with self.subTest("the next change keeps the click"):
            self.assertEqual(self.names(self.backend.engine.rules), ["A", "B off"])
        self.assertEqual(self.on_page(page), self.names(self.backend.engine.rules))

    def test_a_refused_change_is_taken_back(self):
        page = self.page_with("A", "B")
        page._open = lambda old: {**rule("New", "battery", {"power_mode": "quiet"}), "do": {}}
        page.buttons["add"].click()
        self.until_idle()
        page.table.selectRow(0)
        page.buttons["down"].click()
        self.until_idle()
        self.assertEqual(self.names(self.backend.engine.rules), ["B", "A"])
        self.assertEqual(self.on_page(page), ["B", "A"])

    def test_example_rule_switched_on_from_the_tab_runs_on_battery(self):
        self.tray.open_full_window()
        page = self.tray.window.automation_page
        self.assertTrue(td.wait_for(self.app, lambda: page.table.rowCount() == 1))
        on = page.table.item(0, 0)
        self.assertEqual(on.checkState(), Qt.Unchecked)       # the example starts off
        on.setCheckState(Qt.Checked)                           # user switches it on
        self.assertTrue(td.wait_for(self.app, lambda: self.backend.engine.rules[0]["enabled"]))
        self.facts["on_ac"] = False
        self.check_now()
        self.check_now()
        self.assertTrue(td.wait_for(self.app, lambda: self.api.hz[SCREEN] == 60))
        self.assertTrue(td.wait_for(self.app, lambda: self.panel.rules_line.isVisibleTo(self.panel)))
        self.assertIn("On battery: save power", self.panel.rules_line.text())
        self.assertTrue(td.wait_for(self.app, lambda: page.table.item(0, 1).text().startswith("●")))
        self.assertTrue(td.wait_for(self.app, lambda: self.tray.osd.isVisible()))
        self.assertEqual(self.tray.osd.title, "On battery: save power")

    def test_rule_dialog_checks_before_closing(self):
        d = RuleDialog(None, None, ["eldenring.exe", "steam.exe"], [60, 144])
        d.name.setText("Gaming")
        d.when_buttons["app"].setChecked(True)
        d._accept()                                            # no app, no setting
        self.assertTrue(d.error.isVisibleTo(d))
        d._add_app(1)
        self.assertEqual(d.apps.text(), "eldenring.exe")
        d.checks["power_mode"].setChecked(True)
        d.values["power_mode"].setCurrentIndex(d.values["power_mode"].findData("performance"))
        d.checks["refresh_rate"].setChecked(True)
        d.values["refresh_rate"].setCurrentIndex(d.values["refresh_rate"].findData(144))
        d._accept()
        self.assertEqual(d.result_rule["apps"], ["eldenring.exe"])
        self.assertEqual(d.result_rule["do"], {"power_mode": "performance", "refresh_rate": 144})
