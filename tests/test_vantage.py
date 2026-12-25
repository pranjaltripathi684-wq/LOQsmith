# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Pausing and resuming Lenovo Vantage's services, and journalling mode changes that
LOQsmith did not make. Windows' service manager is replaced by FakeServices."""
import datetime
import json
import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import test_fans as tf  # noqa: E402  (stubs Windows modules, provides FanWmi/FanBase)
from loqsmith import journal, power, safety, vantage  # noqa: E402
from loqsmith.comthread import ThreadConfined  # noqa: E402
from loqsmith.ops import EXTERNAL, Hardware  # noqa: E402
from loqsmith.service import protocol  # noqa: E402
from loqsmith.service.client import ServiceHardware  # noqa: E402
from test_service import Loopback  # noqa: E402

VANTAGE, IMC = "LenovoVantageService", "ImControllerService"


class FakeServices:
    """Just enough of the Service Control Manager."""

    def __init__(self, services=None):
        self.svc = services if services is not None else {
            VANTAGE: {"display": "Critical Service for Lenovo Vantage", "start": 2,
                      "delayed": True, "state": "running"},
            IMC: {"display": "System Interface Foundation Service", "start": 2,
                  "delayed": False, "state": "running"},
            "Dhcp": {"display": "DHCP Client", "start": 2, "delayed": False, "state": "running"},
        }
        self.calls = []
        self.fail_stop = set()

    def query(self, name):
        s = self.svc.get(name)
        if s is None:
            return None
        return {"display": s["display"], "start": s["start"], "delayed": s["delayed"],
                "state": s["state"], "running": s["state"] != "stopped"}

    def set_start(self, name, start, delayed):
        self.calls.append(("set_start", name, start))
        self.svc[name]["start"] = start
        if start == vantage.AUTO:
            self.svc[name]["delayed"] = delayed

    def stop(self, name):
        self.calls.append(("stop", name))
        if name in self.fail_stop:
            raise OSError("Access is denied.")
        self.svc[name]["state"] = "stopped"

    def start(self, name):
        self.calls.append(("start", name))
        if self.svc[name]["start"] == vantage.DISABLED:
            raise OSError("The service cannot be started because it is disabled.")
        self.svc[name]["state"] = "running"

    def running_conflicts(self):
        return [f"{s['display']} ({n})" for n, s in self.svc.items()
                if n in vantage.SERVICES and s["state"] != "stopped"]


class VantageBase(tf.FanBase):
    def setUp(self):
        super().setUp()
        self.ctl = FakeServices()

    def record(self):
        path = journal.STATE_DIR / vantage.RECORD
        return json.loads(path.read_text()) if path.exists() else None


class TestPause(VantageBase):
    def test_disables_then_stops_both_and_saves_originals(self):
        entries = vantage.pause(self.ctl)
        self.assertEqual([e["status"] for e in entries], ["applied", "applied"])
        self.assertEqual([e["action"] for e in entries], ["vantage_pause"] * 2)
        for name in (VANTAGE, IMC):
            self.assertEqual(self.ctl.svc[name]["start"], vantage.DISABLED)
            self.assertEqual(self.ctl.svc[name]["state"], "stopped")
            # disabled first, so Vantage cannot restart it in between
            self.assertLess(self.ctl.calls.index(("set_start", name, vantage.DISABLED)),
                            self.ctl.calls.index(("stop", name)))
        saved = self.record()["services"]
        self.assertEqual(saved[VANTAGE], {"start": 2, "delayed": True, "running": True})
        self.assertEqual(saved[IMC], {"start": 2, "delayed": False, "running": True})
        self.assertTrue(vantage.is_paused())

    def test_never_touches_other_services(self):
        vantage.pause(self.ctl)
        vantage.resume(self.ctl)
        self.assertFalse([c for c in self.ctl.calls if "Dhcp" in c])
        self.assertEqual(self.ctl.svc["Dhcp"]["state"], "running")

    def test_saves_before_changing_so_a_failure_can_be_undone(self):
        self.ctl.fail_stop = {IMC}
        entries = vantage.pause(self.ctl)
        self.assertEqual([e["status"] for e in entries], ["applied", "failed"])
        self.assertIn("Access is denied", entries[1]["error"])
        self.assertEqual(set(self.record()["services"]), {VANTAGE, IMC})
        self.ctl.fail_stop = set()
        vantage.resume(self.ctl)
        self.assertEqual(self.ctl.svc[IMC]["start"], 2)

    def test_pausing_twice_keeps_the_true_original(self):
        vantage.pause(self.ctl)
        again = vantage.pause(self.ctl)
        self.assertEqual([e["status"] for e in again], ["noop", "noop"])
        self.assertEqual(self.record()["services"][VANTAGE]["start"], 2)

    def test_not_installed_is_nothing_to_do(self):
        ctl = FakeServices({})
        self.assertEqual(vantage.pause(ctl), [])
        self.assertFalse(vantage.is_paused())
        self.assertFalse(any(s["installed"] for s in vantage.status(ctl)["services"]))


class TestResume(VantageBase):
    def test_puts_back_exact_start_types_and_running_state(self):
        self.ctl.svc[IMC].update(start=3, state="stopped")      # manual, not running
        vantage.pause(self.ctl)
        entries = vantage.resume(self.ctl)
        self.assertEqual([e["status"] for e in entries], ["applied", "applied"])
        self.assertEqual(self.ctl.svc[VANTAGE], {"display": "Critical Service for Lenovo Vantage",
                                                 "start": 2, "delayed": True, "state": "running"})
        self.assertEqual((self.ctl.svc[IMC]["start"], self.ctl.svc[IMC]["state"]), (3, "stopped"))
        self.assertNotIn(("start", IMC), self.ctl.calls)
        self.assertIsNone(self.record())
        self.assertFalse(vantage.is_paused())

    def test_a_tampered_record_cannot_reach_other_services(self):
        vantage.pause(self.ctl)
        rec = self.record()
        rec["services"]["Dhcp"] = {"start": 4, "delayed": False, "running": False}
        (journal.STATE_DIR / vantage.RECORD).write_text(json.dumps(rec))
        vantage.resume(self.ctl)
        self.assertFalse([c for c in self.ctl.calls if "Dhcp" in c])

    def test_invalid_start_type_is_refused_and_the_record_kept(self):
        vantage.pause(self.ctl)
        rec = self.record()
        rec["services"][VANTAGE]["start"] = 0                    # "boot": never allowed
        rec["services"][IMC]["start"] = "2"                      # not even a number
        (journal.STATE_DIR / vantage.RECORD).write_text(json.dumps(rec))
        entries = vantage.resume(self.ctl)
        self.assertEqual([e["status"] for e in entries], ["failed", "failed"])
        self.assertEqual(self.ctl.svc[VANTAGE]["start"], vantage.DISABLED)
        self.assertEqual(self.ctl.svc[IMC]["start"], vantage.DISABLED)
        self.assertTrue(vantage.is_paused())

    def test_service_uninstalled_since(self):
        vantage.pause(self.ctl)
        del self.ctl.svc[IMC]
        entries = vantage.resume(self.ctl)
        self.assertEqual([e["status"] for e in entries], ["applied", "noop"])
        self.assertFalse(vantage.is_paused())

    def test_nothing_paused(self):
        self.assertEqual(vantage.resume(self.ctl), [])

    def test_status_describes_each_service(self):
        st = vantage.status(self.ctl)
        self.assertFalse(st["paused"])
        self.assertEqual(st["services"][0]["now"], "automatic (delayed), running")
        vantage.pause(self.ctl)
        st = vantage.status(self.ctl)
        self.assertTrue(st["paused"])
        self.assertEqual({s["now"] for s in st["services"]}, {"disabled, stopped"})


class HardwareBase(VantageBase):
    def setUp(self):
        super().setUp()
        safety.running_conflicts = self.ctl.running_conflicts
        self.hw = Hardware(wmi_factory=lambda: self.wmi, bios_factory=lambda: "PQCN31WW",
                           services_factory=lambda: self.ctl)


class TestThroughHardware(HardwareBase):
    def test_pause_clears_the_conflict_and_unblocks_writes(self):
        st = self.hw.state()
        self.assertEqual(len(st["conflicts"]), 2)
        self.assertFalse(st["vantage_paused"])
        with self.assertRaises(RuntimeError):
            self.hw.set_mode("quiet")
        self.hw.vantage_pause()
        st = self.hw.state()
        self.assertEqual(st["conflicts"], [])                   # rechecked straight away
        self.assertTrue(st["vantage_paused"])
        self.assertEqual(self.hw.set_mode("quiet")["status"], "applied")
        self.hw.vantage_resume()
        self.assertEqual(len(self.hw.state()["conflicts"]), 2)

    def test_through_the_service_protocol(self):
        hw = ThreadConfined(self.hw, initializer=None)
        self.addCleanup(hw.close)
        svc = ServiceHardware(Loopback(protocol.Dispatcher(hw, "test")))
        entries = svc.vantage_pause()
        self.assertEqual({e["status"] for e in entries}, {"applied"})
        self.assertIn("pid 4242", entries[0]["source"])          # who paused it
        self.assertTrue(svc.vantage_status()["paused"])
        svc.vantage_resume()
        self.assertFalse(svc.state()["vantage_paused"])

    def test_requests_cannot_name_a_service(self):
        raw = json.dumps({"v": protocol.VERSION, "op": "vantage_pause",
                          "args": {"name": "Dhcp"}}).encode()
        reply = json.loads(protocol.Dispatcher(self.hw, "t").handle(raw, "test"))
        self.assertEqual(reply["error"]["kind"], "invalid")
        self.assertEqual(self.ctl.calls, [])


class TestOutsideChanges(HardwareBase):
    def setUp(self):
        super().setUp()
        self.conflicts_off()

    def conflicts_off(self):
        safety.running_conflicts = lambda: []

    def observed(self):
        return [e for e in journal.tail(50) if e["status"] == "observed"]

    def test_fn_q_or_vantage_change_is_journalled(self):
        self.hw.watchdog_tick()                 # baseline: Balanced
        self.wmi.mode = 3                       # someone else switches to Performance
        self.hw.watchdog_tick()
        [e] = self.observed()
        self.assertEqual((e["action"], e["old"], e["readback"]), ("external_mode_change", 2, 3))
        self.assertEqual(e["source"], EXTERNAL)
        self.hw.watchdog_tick()                 # no new change, no new entry
        self.assertEqual(len(self.observed()), 1)

    def test_loqsmiths_own_changes_are_not_reported(self):
        self.hw.watchdog_tick()
        self.hw.set_mode("quiet")
        self.hw.watchdog_tick()
        self.hw.restore()
        self.hw.watchdog_tick()
        self.assertEqual(self.observed(), [])

    def test_a_change_by_the_cli_process_is_not_reported(self):
        self.hw.watchdog_tick()
        power.set_mode(self.wmi, "performance")  # what the admin CLI does, in its own process
        self.hw.watchdog_tick()
        self.assertEqual(self.observed(), [])

    def test_an_old_journal_entry_does_not_hide_a_new_outside_change(self):
        self.hw.watchdog_tick()
        e = power.set_mode(self.wmi, "performance")
        old = dict(e, time=(datetime.datetime.now().astimezone()
                            - datetime.timedelta(minutes=5)).isoformat(timespec="seconds"))
        journal.JOURNAL.write_text(json.dumps(old) + "\n")
        self.hw.watchdog_tick()
        self.assertEqual(len(self.observed()), 1)


try:
    from PySide6.QtCore import QMetaObject, Qt
    from PySide6.QtWidgets import QApplication
    from loqsmith.gui.app import TrayApp
    from loqsmith.gui.backend import Backend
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
class TestPanelButtons(HardwareBase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        self.backend = Backend(hardware=self.hw)
        self.tray = TrayApp(self.app, self.backend, use_tray=False)
        self.panel = self.tray.panel

    def tearDown(self):
        self.tray.timer.stop()
        self.tray.rules_timer.stop()
        self.tray.thread.quit()
        self.tray.thread.wait(30000)
        self.panel.close()
        super().tearDown()

    def test_pause_then_resume_from_the_panel(self):
        QMetaObject.invokeMethod(self.backend, "recheck_conflicts", Qt.QueuedConnection)
        self.assertTrue(wait_for(self.app, lambda: self.tray.state.get("conflicts")))
        self.assertTrue(self.panel.banner.isVisibleTo(self.panel))
        self.assertFalse(self.panel.paused_row.isVisibleTo(self.panel))
        self.panel.banner.pause_btn.click()
        self.assertTrue(wait_for(self.app, lambda: self.tray.state.get("vantage_paused")
                                 and not self.tray.state.get("conflicts")))
        self.assertFalse(self.panel.banner.isVisibleTo(self.panel))
        self.assertTrue(self.panel.paused_row.isVisibleTo(self.panel))
        self.assertIn("Pause Lenovo Vantage ✓", self.panel.status.text())
        self.panel.mode_buttons["quiet"].click()                 # no longer refused
        # buttons are off until the change has finished, not only until the firmware has it
        self.assertTrue(wait_for(self.app, lambda: self.wmi.mode == 1
                                 and self.tray.state.get("mode_name") == "quiet"
                                 and self.panel.resume_btn.isEnabled()))
        self.panel.resume_btn.click()
        self.assertTrue(wait_for(self.app, lambda: not self.tray.state.get("vantage_paused")
                                 and self.tray.state.get("conflicts")))
        self.assertEqual(self.ctl.svc[VANTAGE]["state"], "running")


if __name__ == "__main__":
    unittest.main()
