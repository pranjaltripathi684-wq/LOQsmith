# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Phase 2 everyday controls: battery charge mode, Fn / Win-key / touchpad lock, keyboard
backlight (Energy Management driver + GameZone WMI, both simulated) and the built-in
screen's refresh rate (Windows display API, simulated)."""
import json
import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import test_fans as tf  # noqa: E402  (stubs Windows modules, provides FanWmi/FanBase)
from loqsmith import devices, display, energy, journal, power, safety  # noqa: E402
from loqsmith.comthread import ThreadConfined  # noqa: E402
from loqsmith.ops import EXTERNAL, Hardware  # noqa: E402
from loqsmith.service import protocol  # noqa: E402
from loqsmith.service.client import ServiceHardware  # noqa: E402
from test_service import Loopback  # noqa: E402
from loqsmith.wmi_client import WmiError  # noqa: E402

devices.READBACK_DELAY_S = 0          # the fakes answer at once


class FakeEnergyFirmware:
    """The Energy Management driver as a LOQ 15ARP9 answers it (probe_daily.py)."""

    def __init__(self):
        self.conservation, self.rapid, self.fn, self.kb = True, False, False, 2
        self.kb_cap = 0x5                      # valid, levels 0-2
        self.ignore_writes = False
        self.sent = []

    def __call__(self, code, value):
        self.sent.append((code, value))
        if code == energy.BATTERY:
            if value == energy.BATTERY_READ:   # 0x00820022 with conservation on
                return 0x00820002 | (0x20 if self.conservation else 0) | (0x04 if self.rapid else 0)
            if not self.ignore_writes:
                if value in (0x03, 0x05):
                    self.conservation = value == 0x03
                if value in (0x07, 0x08):
                    self.rapid = value == 0x07
            return 0
        if code == energy.SETTINGS:
            if value == energy.SETTINGS_READ:
                return 0x200 | (0x400 if self.fn else 0)
            if not self.ignore_writes:
                self.fn = value == energy.FN_LOCK_ON
            return 0
        if code == energy.KEYBOARD:
            if value == energy.KB_READ_CAPABILITY:
                return self.kb_cap
            if value & 0xF == energy.KB_READ_STATUS:
                return self.kb << 1 | 1
            if value & 0xF == energy.KB_WRITE_STATUS and not self.ignore_writes:
                self.kb = value >> energy.KB_LEVEL_SHIFT & 0xF
            return 0
        raise AssertionError(f"unexpected driver code {code:#x}")

    def battery_writes(self):
        return [v for c, v in self.sent if c == energy.BATTERY and v != energy.BATTERY_READ]


class DeviceWmi(tf.FanWmi):
    def __init__(self):
        super().__init__()
        self.winkey = self.tp = 0
        # Lenovo's lighting interface for the keyboard light (attach_lighting)
        self.fw = None
        self.lighting = None              # its level, 1-based: 1 off, 2 low, 3 high
        self.lighting_levels = 3
        self.lighting_moves_light = True
        self.lighting_fails = False
        self.support = {"IsSupportDisableWinKey": 1, "IsSupportDisableTP": 1}
        self.extra = {
            "BatteryStaticData": [{"DesignedCapacity": 60000}],
            "BatteryFullChargedCapacity": [{"FullChargedCapacity": 58170}],
            "BatteryCycleCount": [{"CycleCount": 368}],
            "BatteryStatus": [{"PowerOnline": True, "Charging": False,
                               "RemainingCapacity": 46260}],
            "WmiMonitorConnectionParams": [
                {"InstanceName": "DISPLAY\\BOE0C29\\5&11f40157&1&UID4355_0",
                 "VideoOutputTechnology": 11}],
        }

    def attach_lighting(self, fw):
        """As on the LOQ 15ARP9: lighting ID 0, 3 levels, the same light as the driver's.
        The firmware keeps the lighting level itself: a driver write does not update it,
        and Fn+Space counts on from it (the bug LOQsmith 0.7 hit)."""
        self.fw, self.lighting = fw, fw.kb + 1

    def press_fn_space(self):
        self.lighting = self.lighting % self.lighting_levels + 1     # off -> low -> high -> off
        self.fw.kb = self.lighting - 1

    def instances(self, cls):
        if cls == devices.LIGHTING_DATA and self.lighting is not None:
            return [{"Lighting_Id": 0, "Control_Interface": 1, "Lighting_Type": 0,
                     "Brightness_Level": self.lighting_levels, "Default_Brightness_Level": 1,
                     "State_Type_Num": 0, "Active": True}]
        if cls in self.extra:
            return self.extra[cls]
        return super().instances(cls)

    def call(self, cls, method, **kw):
        if cls == devices.LIGHTING and self.lighting is not None:
            assert kw["Lighting_ID"] == 0, kw
            if method == "Get_Lighting_Current_Status":
                return {"Current_Brightness_Level": self.lighting, "Current_State_Type": 0}
            if method == "Set_Lighting_Current_Status":
                if self.lighting_fails:
                    raise WmiError("LENOVO_LIGHTING_METHOD.Set_Lighting_Current_Status failed")
                assert kw["Current_State_Type"] == 0, kw
                assert 1 <= kw["Current_Brightness_Level"] <= self.lighting_levels, kw
                self.lighting = kw["Current_Brightness_Level"]
                if self.lighting_moves_light:
                    self.fw.kb = self.lighting - 1
                return {}
        if method in self.support:
            return {"Data": self.support[method]}
        if method == "GetWinKeyStatus":
            return {"Data": self.winkey}
        if method == "SetWinKeyStatus":
            self.winkey = kw["Data"]
            return {}
        if method == "GetTPStatus":
            return {"Data": self.tp}
        if method == "SetTPStatus":
            self.tp = kw["Data"]
            return {}
        return super().call(cls, method, **kw)


class DeviceBase(tf.FanBase):
    def setUp(self):
        super().setUp()
        self.wmi = DeviceWmi()
        self.fw = FakeEnergyFirmware()
        self.wmi.attach_lighting(self.fw)
        self.drv = energy.EnergyDriver(self.fw)
        self.sup = devices.detect(self.wmi, self.drv)

    def set(self, key, value, force=False):
        return devices.set_value(key, value, self.wmi, self.drv, self.sup, force=force)


class TestDriverAllowlist(unittest.TestCase):
    def test_reads_and_known_writes_only(self):
        for v in (0xFF, 0x03, 0x05, 0x07, 0x08):
            self.assertTrue(energy.allowed(energy.BATTERY, v))
        for v in (0x00, 0x01, 0x02, 0x04, 0x06, 0x09, 0x100, 0xFFFFFFFF):
            self.assertFalse(energy.allowed(energy.BATTERY, v))
        for v in (0x2, 0xE, 0xF):
            self.assertTrue(energy.allowed(energy.SETTINGS, v))
        for v in (0x8, 0x9, 0x0, 0x3):   # other settings (one-level light, ...) not allowed
            self.assertFalse(energy.allowed(energy.SETTINGS, v))
        self.assertFalse(energy.allowed(0x83102150, 0xFF))           # night charge: never
        self.assertFalse(energy.allowed(0x831E003C, 0))              # DYTC: never

    def test_keyboard_needs_a_valid_capability(self):
        self.assertTrue(energy.allowed(energy.KEYBOARD, energy.KB_READ_CAPABILITY))
        self.assertFalse(energy.allowed(energy.KEYBOARD, 0x22))      # no capability yet
        self.assertTrue(energy.allowed(energy.KEYBOARD, 0x22, 0x5))  # status read
        for level in range(3):
            self.assertTrue(energy.allowed(energy.KEYBOARD, energy.kb_write_request(0x5, level), 0x5))
        self.assertFalse(energy.allowed(energy.KEYBOARD, energy.kb_write_request(0x5, 3), 0x5))
        self.assertFalse(energy.allowed(energy.KEYBOARD, 0x22, 0x4))  # capability not valid

    def test_refused_requests_never_reach_the_driver(self):
        fw = FakeEnergyFirmware()
        drv = energy.EnergyDriver(fw)
        with self.assertRaises(ValueError):
            drv.send(energy.BATTERY, 0x04)
        with self.assertRaises(ValueError):
            drv.set_kb_level(3)
        self.assertEqual([c for c, v in fw.sent if v == 0x04], [])
        self.assertFalse(any(v & 0xF == energy.KB_WRITE_STATUS for c, v in fw.sent
                             if c == energy.KEYBOARD))

    def test_decoding_matches_the_real_laptop(self):
        self.assertEqual(energy.battery_mode(0x00820022), "conservation")
        self.assertFalse(energy.fn_lock(0x200))
        self.assertEqual((energy.kb_max_level(0x5), energy.kb_level(0x5)), (2, 2))
        self.assertEqual(energy.kb_status_request(0x5), 0x22)


class TestBattery(DeviceBase):
    def test_detects_everything_this_laptop_has(self):
        self.assertEqual(self.sup, {"battery_mode": True, "fn_lock": True, "win_key_lock": True,
                                    "touchpad_lock": True, "keyboard_backlight": 2,
                                    "keyboard_lighting": True})

    def test_normal_turns_conservation_off(self):
        e = self.set("battery_mode", "normal")
        self.assertEqual((e["status"], e["old"], e["readback"]), ("applied", "conservation", "normal"))
        self.assertEqual(self.fw.battery_writes(), [0x05, 0x08])
        self.assertEqual(safety.load_snapshot()["values"]["battery_mode"], "conservation")

    def test_rapid_and_conservation_are_never_on_together(self):
        self.set("battery_mode", "rapid")
        self.assertEqual((self.fw.conservation, self.fw.rapid), (False, True))
        self.set("battery_mode", "conservation")
        self.assertEqual((self.fw.conservation, self.fw.rapid), (True, False))
        self.assertEqual(self.fw.battery_writes()[-2:], [0x08, 0x03])   # rapid off first

    def test_same_mode_is_a_noop(self):
        self.assertEqual(self.set("battery_mode", "conservation")["status"], "noop")
        self.assertEqual(self.fw.battery_writes(), [])

    def test_invalid_mode_refused_and_logged(self):
        with self.assertRaises(ValueError):
            self.set("battery_mode", "turbo")
        self.assertEqual(journal.tail(1)[0]["status"], "blocked")
        self.assertEqual(self.fw.battery_writes(), [])

    def test_blocked_while_vantage_runs_unless_forced(self):
        self.conflicts = ["Critical Service for Lenovo Vantage (LenovoVantageService)"]
        with self.assertRaises(RuntimeError):
            self.set("battery_mode", "normal")
        self.assertEqual(self.fw.battery_writes(), [])
        self.assertEqual(self.set("battery_mode", "normal", force=True)["status"], "applied")

    def test_firmware_that_ignores_the_write_is_a_mismatch(self):
        self.fw.ignore_writes = True
        self.assertEqual(self.set("battery_mode", "normal")["status"], "mismatch")

    def test_restore_puts_the_original_back(self):
        self.set("battery_mode", "rapid")
        self.set("keyboard_backlight", 0)
        self.set("win_key_lock", True)
        entries = devices.restore(self.wmi, self.drv, self.sup)
        self.assertEqual({e["status"] for e in entries}, {"applied"})
        self.assertEqual((self.fw.conservation, self.fw.rapid, self.fw.kb, self.wmi.winkey),
                         (True, False, 2, 0))

    def test_tampered_snapshot_value_is_refused(self):
        safety.remember_original("battery_mode", "turbo")
        [e] = devices.restore(self.wmi, self.drv, self.sup)
        self.assertEqual(e["status"], "blocked")
        self.assertEqual(self.fw.battery_writes(), [])

    def test_health(self):
        info = devices.battery_info(self.wmi)
        self.assertEqual((info["health_percent"], info["cycles"], info["percent"]), (97.0, 368, 80))


class TestLocksAndLight(DeviceBase):
    def test_win_key_and_touchpad_through_wmi(self):
        self.assertEqual(self.set("win_key_lock", True)["status"], "applied")
        self.assertEqual(self.wmi.winkey, 1)
        self.assertEqual(self.set("touchpad_lock", True)["status"], "applied")
        self.assertEqual(self.wmi.tp, 1)
        self.set("touchpad_lock", False)
        self.assertEqual(self.wmi.tp, 0)

    def test_fn_lock_through_the_driver(self):
        self.set("fn_lock", True)
        self.assertTrue(self.fw.fn)
        self.assertIn((energy.SETTINGS, energy.FN_LOCK_ON), self.fw.sent)

    def test_backlight_levels(self):
        self.set("keyboard_backlight", 1)
        self.assertEqual(self.fw.kb, 1)
        with self.assertRaises(ValueError):
            self.set("keyboard_backlight", 3)
        with self.assertRaises(ValueError):
            self.set("keyboard_backlight", True)          # bools are not levels

    def test_locks_need_booleans(self):
        with self.assertRaises(ValueError):
            self.set("win_key_lock", 1)

    def test_unsupported_control_is_refused(self):
        self.wmi.support["IsSupportDisableTP"] = 0
        sup = devices.detect(self.wmi, self.drv)
        with self.assertRaises(ValueError):
            devices.set_value("touchpad_lock", True, self.wmi, self.drv, sup)
        self.assertIsNone(devices.read(self.wmi, self.drv, sup)["touchpad_lock"])


class TestKeyboardLight(DeviceBase):
    """Fn+Space after a LOQsmith change (reported on the LOQ 15ARP9 with v0.7)."""

    def kb_driver_writes(self):
        return [v for c, v in self.fw.sent
                if c == energy.KEYBOARD and v & 0xF == energy.KB_WRITE_STATUS]

    def test_driver_alone_leaves_fn_space_behind(self):
        # what v0.7 did: driver write only. Fn+Space then counts on from the old level.
        self.drv.set_kb_level(1)                       # high -> low
        self.wmi.press_fn_space()
        self.assertEqual(self.fw.kb, 0)                # expected high (2), got off: skipped

    def test_set_through_the_lighting_interface(self):
        e = self.set("keyboard_backlight", 1)
        self.assertEqual((e["status"], e["readback"], e["via"], e["lighting_level"]),
                         ("applied", 1, "lighting", 1))
        self.assertEqual(self.kb_driver_writes(), [])  # the driver only read it back
        self.wmi.press_fn_space()
        self.assertEqual(self.fw.kb, 2)                # low -> high: in step

    def test_every_level_stays_in_step_with_fn_space(self):
        for level in (0, 2, 1, 0):
            self.set("keyboard_backlight", level)
            self.wmi.press_fn_space()
            self.assertEqual(self.fw.kb, (level + 1) % 3)

    def test_driver_finishes_when_the_light_ignores_the_interface(self):
        self.wmi.lighting_moves_light = False
        e = self.set("keyboard_backlight", 0)
        self.assertEqual((e["status"], e["via"], self.fw.kb), ("applied", "lighting+driver", 0))

    def test_driver_alone_when_the_interface_fails(self):
        self.wmi.lighting_fails = True
        e = self.set("keyboard_backlight", 0)
        self.assertEqual((e["status"], e["via"], self.fw.kb), ("applied", "driver", 0))
        self.assertIn("Set_Lighting_Current_Status", e["lighting_error"])

    def test_resyncs_a_lighting_level_left_behind_by_v07(self):
        self.drv.set_kb_level(1)                       # v0.7 left the interface on high
        e = self.set("keyboard_backlight", 1)          # same light: v0.7 called it a no-op
        self.assertEqual((e["status"], e["lighting_level"]), ("applied", 1))
        self.assertIn("another level", e["note"])
        self.assertEqual(self.set("keyboard_backlight", 1)["status"], "noop")

    def test_no_lighting_interface_uses_the_driver(self):
        self.wmi.lighting = None
        sup = devices.detect(self.wmi, self.drv)
        self.assertFalse(sup["keyboard_lighting"])
        e = devices.set_value("keyboard_backlight", 1, self.wmi, self.drv, sup)
        self.assertEqual((e["status"], e["via"], self.fw.kb), ("applied", "driver", 1))
        self.assertNotIn("lighting_level", e)

    def test_lighting_interface_with_other_levels_is_not_used(self):
        self.wmi.lighting_levels = 4                   # not the same light model
        self.assertFalse(devices.detect(self.wmi, self.drv)["keyboard_lighting"])

    def test_restore_goes_through_the_same_path(self):
        self.set("keyboard_backlight", 0)
        devices.restore(self.wmi, self.drv, self.sup)
        self.assertEqual((self.fw.kb, self.wmi.lighting), (2, 3))


class HardwareBase(DeviceBase):
    def setUp(self):
        super().setUp()
        self.hw = Hardware(wmi_factory=lambda: self.wmi, bios_factory=lambda: "PQCN31WW",
                           energy_factory=lambda: self.drv)


class TestKeyboardObserved(HardwareBase):
    def observed(self):
        return [e for e in journal.tail(50) if e["action"] == "external_keyboard_change"]

    def test_fn_space_is_logged_with_both_readings(self):
        self.hw.watchdog_tick()                        # baseline
        self.hw.set_keyboard_backlight(1)
        self.hw.watchdog_tick()
        self.assertEqual(self.observed(), [])          # LOQsmith's own change
        self.wmi.press_fn_space()
        self.hw.watchdog_tick()
        e = self.observed()[-1]
        self.assertEqual((e["status"], e["old"], e["readback"], e["lighting_level"]),
                         ("observed", 1, 2, 2))
        self.assertIn("Fn+Space", e["source"])


    def test_fn_space_right_after_loqsmith_changes_is_still_logged(self):
        # what the user did on 2026-12-19: off, low, high from LOQsmith within seconds,
        # then Fn+Space (high -> off). 0.7.1 matched the earlier "off" entry and hid it.
        self.hw.watchdog_tick()
        for level in (0, 1, 2):
            self.hw.set_keyboard_backlight(level)
        self.wmi.press_fn_space()
        self.hw.watchdog_tick()
        e = self.observed()[-1]
        self.assertEqual((e["old"], e["readback"], e["lighting_level"]), (2, 0, 0))

    def test_own_change_from_another_process_is_not_logged(self):
        # an admin CLI without the service writes directly; the service then sees the
        # new level with the CLI's entry as the latest one, and keeps quiet
        self.hw.watchdog_tick()
        devices.set_value("keyboard_backlight", 1, self.wmi, self.drv, self.sup)
        self.hw.watchdog_tick()
        self.assertEqual(self.observed(), [])


class TestThroughHardware(HardwareBase):
    def test_state_reports_controls_battery_and_panel(self):
        st = self.hw.state()
        self.assertEqual(st["devices"], {"battery_mode": "conservation", "fn_lock": False,
                                         "win_key_lock": False, "touchpad_lock": False,
                                         "keyboard_backlight": {"level": 2, "max": 2}})
        self.assertEqual(st["battery"]["health_percent"], 97.0)
        self.assertEqual(st["panel_ids"], ["BOE0C29"])

    def test_restore_all_includes_the_everyday_controls(self):
        self.hw.set_mode("performance")
        self.hw.set_battery_mode("normal")
        self.hw.set_touchpad_lock(True)
        self.hw.restore()
        self.assertEqual((self.wmi.mode, self.fw.conservation, self.wmi.tp), (2, True, 0))

    def test_outside_battery_change_is_journalled(self):
        self.hw.watchdog_tick()
        self.fw.conservation = False                # e.g. Vantage, after a resume
        self.hw.watchdog_tick()
        [e] = [x for x in journal.tail(20) if x["status"] == "observed"]
        self.assertEqual((e["action"], e["old"], e["readback"], e["source"]),
                         ("external_battery_mode_change", "conservation", "normal", EXTERNAL))

    def test_own_battery_change_is_not_reported(self):
        self.hw.watchdog_tick()
        self.hw.set_battery_mode("normal")
        self.hw.watchdog_tick()
        self.assertEqual([x for x in journal.tail(20) if x["status"] == "observed"], [])

    def test_through_the_service_protocol(self):
        hw = ThreadConfined(self.hw, initializer=None)
        self.addCleanup(hw.close)
        svc = ServiceHardware(Loopback(protocol.Dispatcher(hw, "test")))
        self.assertEqual(svc.set_battery_mode("rapid")["status"], "applied")
        self.assertEqual(svc.set_keyboard_backlight(0)["status"], "applied")
        self.assertEqual(svc.set_win_key_lock(True)["status"], "applied")
        self.assertIn("pid 4242", journal.tail(1)[0]["source"])
        self.assertEqual(svc.state()["devices"]["keyboard_backlight"]["level"], 0)
        with self.assertRaises(ValueError):
            svc.set_keyboard_backlight(5)            # in protocol range, not on this laptop

    def test_protocol_refuses_bad_arguments(self):
        d = protocol.Dispatcher(self.hw, "t")
        for op, args in [("set_battery_mode", {"mode": "turbo"}),
                         ("set_win_key_lock", {"on": 1}),
                         ("set_keyboard_backlight", {"level": 99}),
                         ("set_fn_lock", {})]:
            raw = json.dumps({"v": protocol.VERSION, "op": op, "args": args}).encode()
            with self.subTest(op=op):
                self.assertEqual(json.loads(d.handle(raw, "t"))["error"]["kind"], "invalid")
        self.assertEqual(self.fw.battery_writes(), [])


class FakeDisplayApi:
    def __init__(self):
        self.devices = [("\\\\.\\DISPLAY1", True,
                         ["\\\\?\\DISPLAY#BOE0C29#5&11f40157&1&UID4355#{e6f07b5f}"])]
        self.hz = {"\\\\.\\DISPLAY1": 144, "\\\\.\\DISPLAY2": 60}
        self.accept = True

    def attached(self):
        return self.devices

    def current(self, device):
        return 1920, 1080, self.hz[device]

    def rates(self, device, w, h):
        return {30, 48, 60, 75, 100, 120, 144}

    def apply(self, device, hz):
        if self.accept:
            self.hz[device] = hz
        return self.accept


class TestDisplay(unittest.TestCase):
    def setUp(self):
        self.api = FakeDisplayApi()
        self.d = display.Display(self.api)

    def test_finds_the_built_in_panel_by_id(self):
        self.api.devices = [("\\\\.\\DISPLAY2", True, ["\\\\?\\DISPLAY#DELA1B2#x"]),
                            *self.api.devices]
        self.assertEqual(self.d.find_internal(["BOE0C29"]), "\\\\.\\DISPLAY1")

    def test_falls_back_to_the_primary_display(self):
        self.assertEqual(self.d.find_internal([]), "\\\\.\\DISPLAY1")

    def test_known_panel_not_active(self):
        self.api.devices = [("\\\\.\\DISPLAY2", True, ["\\\\?\\DISPLAY#DELA1B2#x"])]
        self.assertIsNone(self.d.find_internal(["BOE0C29"]))
        self.assertIsNone(self.d.status(["BOE0C29"]))

    def test_rates_skip_variable_refresh_helper_modes(self):
        self.assertEqual(self.d.status(["BOE0C29"])["rates"], [60, 75, 100, 120, 144])

    def test_set_rate(self):
        r = self.d.set_hz(["BOE0C29"], 60)
        self.assertEqual((r["status"], r["old"], r["readback"]), ("applied", 144, 60))
        self.assertEqual(self.d.set_hz(["BOE0C29"], 60)["status"], "noop")
        with self.assertRaises(ValueError):
            self.d.set_hz(["BOE0C29"], 48)
        self.api.accept = False
        self.assertEqual(self.d.set_hz(["BOE0C29"], 144)["status"], "failed")

    def test_internal_ids_from_wmi(self):
        class W:
            def instances(self, _cls):
                return [{"InstanceName": "DISPLAY\\BOE0C29\\x", "VideoOutputTechnology": 11},
                        {"InstanceName": "DISPLAY\\LGD1234\\y", "VideoOutputTechnology": -2147483648},
                        {"InstanceName": "DISPLAY\\DELA1B2\\z", "VideoOutputTechnology": 10}]
        self.assertEqual(display.internal_panel_ids(W()), ["BOE0C29", "LGD1234"])


try:
    from PySide6.QtCore import QMetaObject, QRect, Qt
    from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget
    from loqsmith.gui import theme
    from loqsmith.gui.app import TrayApp, service_missing_box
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
class TestPanelAndWindow(HardwareBase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        self.api = FakeDisplayApi()
        self.backend = Backend(hardware=self.hw, display=display.Display(self.api))
        self.tray = TrayApp(self.app, self.backend, use_tray=False)
        self.panel = self.tray.panel
        self.assertTrue(wait_for(self.app, lambda: self.tray.state.get("devices")))

    def tearDown(self):
        self.tray.timer.stop()
        self.tray.rules_timer.stop()
        self.tray.thread.quit()
        self.tray.thread.wait(30000)
        self.panel.close()
        if self.tray.window is not None:
            self.tray.window.close()
        super().tearDown()

    def test_panel_battery_row(self):
        self.assertTrue(self.panel.battery_box.isVisibleTo(self.panel))
        self.assertTrue(self.panel.battery_buttons["conservation"].isChecked())
        self.assertIn("health 97%", self.panel.battery_hint.text())
        self.panel.battery_buttons["normal"].click()
        self.assertTrue(wait_for(self.app, lambda: not self.fw.conservation))
        self.assertTrue(wait_for(self.app, lambda: self.panel.battery_buttons["normal"].isChecked()))

    def test_panel_screen_row(self):
        self.assertTrue(wait_for(self.app, lambda: self.panel.screen_box.isVisibleTo(self.panel)))
        low, high = self.panel.screen_buttons
        self.assertEqual((low.text(), high.text()), ("60 Hz", "144 Hz"))
        self.assertTrue(high.isChecked())
        low.click()
        self.assertTrue(wait_for(self.app, lambda: self.api.hz["\\\\.\\DISPLAY1"] == 60))
        # the Lenovo-style popup shows the new rate
        self.assertTrue(wait_for(self.app, lambda: self.tray.osd.isVisible()))
        self.assertEqual((self.tray.osd.title, self.tray.osd.value), ("Refresh rate", "60 Hz"))

    def test_popup_only_for_applied_changes(self):
        self.panel.battery_buttons["conservation"].click()          # already on: noop
        self.assertTrue(wait_for(self.app, lambda: "already set" in self.panel.status.text()))
        self.assertFalse(self.tray.osd.isVisible())
        self.conflicts = ["Critical Service for Lenovo Vantage (LenovoVantageService)"]
        # ask the worker itself (queued), never poke its state from this thread
        QMetaObject.invokeMethod(self.backend, "recheck_conflicts", Qt.QueuedConnection)
        self.assertTrue(wait_for(self.app, lambda: self.tray.state.get("conflicts")))
        self.panel.battery_buttons["rapid"].click()                 # refused while Vantage runs
        self.assertTrue(wait_for(self.app, lambda: "running" in self.panel.status.text()))
        self.assertFalse(self.tray.osd.isVisible())
        self.assertFalse(self.fw.rapid)

    def test_the_tray_menu_shows_the_mode_and_its_colour(self):
        menu = self.tray._build_menu()
        self.addCleanup(menu.deleteLater)
        words = [a.text() for a in menu.actions() if a.text()]
        self.assertEqual(words[1:5], ["Quiet", "Balanced", "Performance", "Custom"])
        self.assertEqual(words[-1], "Quit LOQsmith")
        self.assertFalse(any(a.icon().isNull() for a in self.tray.mode_actions.values()))
        self.tray.menu = menu
        for name in ("custom", "quiet"):
            self.tray.on_state({**self.tray.state, "mode_name": name})
            self.assertEqual([k for k, a in self.tray.mode_actions.items() if a.isChecked()], [name])
            self.assertEqual(menu.property("mode"), name)
            self.assertIn(theme.ACCENTS[name], menu.styleSheet())
            self.assertTrue(self.tray.mode_actions[name].font().bold())
        self.assertFalse(self.tray.mode_actions["custom"].font().bold())
        self.assertFalse(menu.grab().isNull())
        self.tray.on_state({**self.tray.state, "read_only": "not tested"})
        self.assertFalse(any(a.isEnabled() for a in self.tray.mode_actions.values()))

    def test_the_message_without_a_service_says_what_to_do(self):
        box, restart = service_missing_box()
        self.addCleanup(box.deleteLater)
        self.assertIn("service", box.text())
        self.assertIn("install", box.informativeText())
        self.assertEqual({b.text() for b in box.buttons()}, {"Restart as administrator", "Quit"})
        self.assertEqual(restart.text(), "Restart as administrator")
        self.assertFalse(box.grab().isNull())

    # ---- panel sizing (v0.7 squeezed rows once Battery and Screen were added) --------

    def _all_sections_showing(self):
        self.conflicts = ["Critical Service for Lenovo Vantage (LenovoVantageService)",
                          "System Interface Foundation Service (ImControllerService)"]
        QMetaObject.invokeMethod(self.backend, "recheck_conflicts", Qt.QueuedConnection)
        self.assertTrue(wait_for(self.app, lambda: self.panel.banner.isVisibleTo(self.panel)))
        self.assertTrue(wait_for(self.app, lambda: self.panel.screen_box.isVisibleTo(self.panel)))
        self.panel.battery_buttons["rapid"].click()                 # refused: long status line
        self.assertTrue(wait_for(self.app, lambda: "not changed" in self.panel.status.text()))

    def _squeezed(self) -> list:
        for _ in range(3):
            self.app.processEvents()
        bad = []
        for w in self.panel.content.findChildren(QWidget):
            if not w.isVisibleTo(self.panel):
                continue
            if isinstance(w, QPushButton) and w.height() < w.sizeHint().height():
                bad.append(f"button {w.text()!r}: {w.height()} < {w.sizeHint().height()}")
            if (isinstance(w, QLabel) and w.wordWrap() and w.text()
                    and w.height() < w.heightForWidth(w.width())):
                bad.append(f"label {w.text()[:30]!r}: {w.height()} < "
                           f"{w.heightForWidth(w.width())}")
        return bad

    def test_panel_never_squeezes_rows(self):
        self._all_sections_showing()
        self.panel.available_area = lambda: QRect(0, 0, 1536, 864)   # 1080p at 125%
        self.panel.show_near(None)
        self.assertEqual(self._squeezed(), [])
        self.assertEqual(self.panel.height(), self.panel.content_height() + 2)
        self.assertFalse(self.panel.scroll.verticalScrollBar().isVisible())
        # the friendly refusal names the product, not its Windows services
        self.assertIn("not changed while Lenovo Vantage is running", self.panel.status.text())
        self.assertNotIn("ImControllerService", self.panel.status.text())

    def test_panel_scrolls_on_a_short_screen(self):
        self._all_sections_showing()
        self.panel.available_area = lambda: QRect(0, 0, 1280, 480)
        self.panel.show_near(None)
        self.assertLessEqual(self.panel.height(), 480 - 16)
        self.assertTrue(wait_for(self.app,
                                 lambda: self.panel.scroll.verticalScrollBar().isVisible()))
        self.assertEqual(self._squeezed(), [])

    def test_panel_grows_with_its_status_line(self):
        self.panel.available_area = lambda: QRect(0, 0, 1536, 864)
        # Shown first: Qt does not lay out a hidden panel again, so its rows would be
        # measured at the default 640x480 instead of the size fit() gave the panel.
        self.panel.show_near(None)
        self.panel.show_result("ok", "short")
        before = self.panel.height()
        self.panel.show_result("warn", "a much longer message " * 8)
        self.assertGreater(self.panel.height(), before)
        self.assertEqual(self._squeezed(), [])

    def test_popup_draws_every_icon(self):
        for kind, title, value in [("display", "Refresh rate", "144 Hz"),
                                   ("keyboard", "Keyboard backlight", "Low"),
                                   ("lock", "Windows key", "Locked"),
                                   ("battery", "Battery", "Conservation mode"),
                                   ("other", "x", "y")]:
            self.tray.osd.show_message(kind, title, value)
            self.assertFalse(self.tray.osd.grab().isNull())
        self.assertEqual(self.tray.osd.value, "y")

    def test_device_tab(self):
        self.tray.open_full_window()
        win = self.tray.window
        page, log = win.device_page, win.history_page
        self.assertTrue(wait_for(self.app, lambda: page.locks["win_key_lock"].isEnabled()))
        page.locks["win_key_lock"].click()
        self.assertTrue(wait_for(self.app, lambda: self.wmi.winkey == 1))
        # The buttons are off until a change is read back and journalled, and a click on a
        # disabled button is lost: wait for them before the next click and before History.
        self.assertTrue(wait_for(self.app, lambda: page.backlight.buttons[1].isEnabled()))
        page.backlight.buttons[1].click()
        self.assertTrue(wait_for(self.app, lambda: self.fw.kb == 1))
        self.assertTrue(wait_for(self.app, lambda: page.backlight.buttons[1].isEnabled()))
        # History says how the light was set and what the lighting interface reports
        win.tabs.setCurrentWidget(log)
        notes = [log.table.item(i, 4).text() for i in range(log.table.rowCount())]
        self.assertTrue(any("lighting interface reports 1" in n and "et through Lenovo's"
                            in n for n in notes), notes)
        self.assertTrue(wait_for(self.app, lambda: set(page.screen.buttons)
                                 == {60, 75, 100, 120, 144}))
        page.screen.buttons[120].click()
        self.assertTrue(wait_for(self.app, lambda: self.api.hz["\\\\.\\DISPLAY1"] == 120))


if __name__ == "__main__":
    unittest.main()
