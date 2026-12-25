# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""The command-line tool: through the service as a normal user, or direct as admin."""
import contextlib
import importlib
import io
import os
import threading
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import test_devices as td  # noqa: E402  (Windows stubs, fake firmware, Loopback)
from loqsmith import display, journal, safety, sensors  # noqa: E402
from loqsmith.service import protocol  # noqa: E402
from loqsmith.service.client import ServiceHardware  # noqa: E402

with mock.patch("platform.system", return_value="Windows"):
    cli = importlib.import_module("loqsmith.cli")


class FakeCim:
    def __init__(self, namespace="root\\cimv2"):
        pass

    def instances(self, cls):
        return {"Win32_ComputerSystemProduct": [{"Version": "LOQ 15ARP9", "Name": "83JC"}],
                "Win32_BIOS": [{"SMBIOSBIOSVersion": "PQCN31WW"}]}[cls]


class CliBase(td.HardwareBase):
    def setUp(self):
        super().setUp()
        self.svc = ServiceHardware(td.Loopback(protocol.Dispatcher(self.hw, "test")))
        # keep the test's own journal, whatever this machine has in ProgramData
        shared = mock.patch.object(journal, "use_shared_state_if_installed", return_value=False)
        shared.start()
        self.addCleanup(shared.stop)

    def run_cli(self, *argv, hw=None):
        """Output of `loqsmith <argv>`; raises SystemExit like the real tool."""
        out = io.StringIO()
        session = cli.Session(connector=lambda: hw or self.svc)
        with contextlib.redirect_stdout(out), mock.patch.object(cli, "WmiClient", FakeCim):
            cli.main(list(argv), session=session)
        return out.getvalue()

    def exit_message(self, *argv, **kw):
        with self.assertRaises(SystemExit) as cm:
            self.run_cli(*argv, **kw)
        return str(cm.exception.code)


class TestThroughService(CliBase):
    def test_status_says_no_admin_needed(self):
        out = self.run_cli("status")
        self.assertIn("LOQ 15ARP9 (83JC)", out)
        self.assertIn("through the LOQsmith service (no admin needed)", out)
        self.assertIn("Power mode : balanced", out)

    def test_status_with_damaged_originals(self):
        safety.SNAPSHOT.write_bytes(b"\0" * 300)
        out = self.run_cli("status")
        self.assertIn("Power mode : balanced", out)
        self.assertIn("Snapshot   : damaged", out)

    def test_backlight_goes_through_the_lighting_interface(self):
        out = self.run_cli("backlight", "1")
        self.assertIn("[applied]", out)
        self.assertIn("through Lenovo's lighting interface", out)
        self.assertIn("Keyboard light: level 1 of 0-2", out)
        self.assertEqual(self.fw.kb, 1)
        # the service logs which program asked, as for the tray app
        self.assertIn("pid 4242", journal.tail(1)[0]["source"])

    def test_battery_and_locks(self):
        out = self.run_cli("battery")
        self.assertIn("Battery mode : conservation", out)
        self.assertIn("Health       : 97.0%", out)
        self.run_cli("battery", "normal")
        self.assertFalse(self.fw.conservation)
        out = self.run_cli("lock", "winkey", "on")
        self.assertIn("winkey   : on", out)
        self.assertEqual(self.wmi.winkey, 1)

    def test_mode_set_and_get(self):
        self.run_cli("mode", "set", "performance")
        self.assertEqual(self.run_cli("mode", "get").strip(), "performance (3)")

    def test_refused_while_vantage_runs(self):
        self.conflicts = ["Critical Service for Lenovo Vantage (LenovoVantageService)"]
        self.hw.recheck_conflicts()
        msg = self.exit_message("mode", "set", "performance")
        self.assertIn("error: Lenovo software that also controls these settings is running", msg)
        self.assertIn("--force", msg)

    def test_tune_and_fan_reads(self):
        out = self.run_cli("tune", "list")
        self.assertIn("Presets:", out)
        out = self.run_cli("fan", "show")
        self.assertIn("Lenovo's curve (the minimum)", out)
        self.assertIn("fan show --raw", out)

    def test_sensors_without_a_cpu_clock(self):
        """The firmware's CPU clock is the same number at any load, so it is no reading."""
        out = self.run_cli("sensors", "--no-gpu")
        self.assertRegex(out, r"CPU \d+C \| GPU \d+C")
        self.assertNotIn("MHz", out)

    def test_sensors_waits_for_a_graphics_chip_that_was_asleep(self):
        """The service itself waits for nothing, so its first answers have no GPU details."""
        awake, real_sleep = threading.Event(), time.sleep
        self.addCleanup(awake.set)

        def nvidia():
            awake.wait(5)
            return {"power.draw": "12.5", "power.limit": "50.00", "clocks.gr": "210",
                    "utilization.gpu": "3"}

        def sleep(_seconds):
            awake.set()
            real_sleep(0.01)
        with mock.patch.object(sensors, "nvidia", nvidia), \
                mock.patch.object(sensors.GpuDetails, "WAIT_S", 0), \
                mock.patch.object(cli.time, "sleep", sleep):
            self.assertIn("12.5W/50.00W 210MHz load 3%", self.run_cli("sensors"))

    def test_sensors_without_an_nvidia_chip(self):
        with mock.patch.object(sensors, "nvidia", return_value=None), \
                mock.patch.object(cli, "GPU_FIRST_WAIT_S", 0.05):
            self.assertRegex(self.run_cli("sensors"), r"GPU \d+C$")

    def test_unknown_setting_is_refused_before_asking_the_service(self):
        self.assertIn("unknown setting 'turbo'", self.exit_message("tune", "set", "turbo", "5"))

    def test_journal(self):
        self.run_cli("backlight", "0")
        self.assertIn("set_keyboard_backlight keyboard backlight: 2 -> 0", self.run_cli("journal"))

    def test_guard_only_watches_when_the_service_runs_it(self):
        with mock.patch.object(cli.time, "sleep", side_effect=KeyboardInterrupt):
            out = self.run_cli("guard")
        self.assertIn("already runs this watchdog", out)
        self.assertIn("balanced", out)


class TestDirectAndAdmin(CliBase):
    def test_direct_mode_says_so(self):
        self.assertIn("direct firmware access (admin terminal)",
                      self.run_cli("status", hw=self.hw))

    def test_direct_mode_says_when_the_journal_could_not_be_written(self):
        # there is no service that could try again later
        with mock.patch.object(journal, "flush", side_effect=OSError(28, "No space left on device")):
            message = self.exit_message("mode", "set", "quiet", hw=self.hw)
        self.assertIn("No space left on device", message)

    def test_no_service_and_no_admin_explains_the_one_time_install(self):
        with mock.patch.object(cli, "_service", return_value=None), \
                mock.patch.object(safety, "is_admin", return_value=False):
            with self.assertRaises(SystemExit) as cm:
                cli.connect()
        self.assertIn("install_service.ps1", str(cm.exception.code))

    def test_firmware_diagnostics_need_admin(self):
        with mock.patch.object(safety, "is_admin", return_value=False):
            self.assertIn("'features' reads the firmware directly",
                          self.exit_message("features"))
            self.assertIn("admin terminal", self.exit_message("fan", "show", "--raw"))

    def test_display_needs_neither_service_nor_admin(self):
        api = td.FakeDisplayApi()

        def no_firmware():
            raise AssertionError("display must not need the firmware")
        out = io.StringIO()
        with mock.patch.object(cli, "_service", return_value=None), \
                mock.patch.object(safety, "is_admin", return_value=False), \
                mock.patch.object(display, "Display", lambda: REAL_DISPLAY(api)), \
                contextlib.redirect_stdout(out):
            cli.main(["display", "60"], session=cli.Session(connector=no_firmware))
        self.assertIn("Built-in screen: 60 Hz", out.getvalue())
        self.assertEqual(api.hz["\\\\.\\DISPLAY1"], 60)


    def test_rules_lists_without_firmware(self):
        from loqsmith import automation
        automation.save_rules(automation.user_dir() / automation.RULES_FILE,
                              [automation.validate_rule({"name": "On battery", "when": "battery",
                                                         "do": {"refresh_rate": "lowest"}})])
        out = io.StringIO()

        def no_firmware():
            raise AssertionError("rules must not need the firmware")
        with mock.patch.object(cli.sysinfo, "facts",
                               return_value={"on_ac": False, "running": set()}), \
                contextlib.redirect_stdout(out):
            cli.main(["rules"], session=cli.Session(connector=no_firmware))
        self.assertIn("1. [holds now] On battery: On battery -> lowest refresh", out.getvalue())


REAL_DISPLAY = display.Display


if __name__ == "__main__":
    unittest.main()
