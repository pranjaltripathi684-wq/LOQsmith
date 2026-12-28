# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""The look of the app: readable colours, icons, the see-through laptop and the controls.

Qt only prints an exception that is raised while a widget draws itself; LookBase makes such
a test fail. Skipped when PySide6 is not installed.
"""
import math
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime
from itertools import combinations, product
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import test_devices as td  # noqa: E402  (finds the package, stubs Windows, fake firmware)

try:
    import shiboken6
    from PySide6.QtCore import QEvent, QLineF, QPointF, QRect, QRectF, Qt, Signal
    from PySide6.QtGui import (QColor, QFocusEvent, QFont, QFontMetricsF, QIcon, QImage,
                               QPainter, QTextDocument)
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import (QApplication, QLabel, QLineEdit, QTableWidgetItem, QVBoxLayout,
                                   QWidget)
except ImportError:  # pragma: no cover
    QApplication = None
else:
    from loqsmith import journal, library
    from loqsmith.gui import (controls, device_view, games, history, hologram, icons, logos,
                              osd, overlay, panel, rules, theme, widgets, window)

MODES = ("quiet", "balanced", "performance", "custom", None)


def contrast(a, b) -> float:
    """WCAG 2 contrast ratio of two colours."""
    def light(color):
        parts = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
                 for c in QColor(color).getRgbF()[:3]]
        return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]
    hi, lo = sorted((light(a), light(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def canvas(width=64, height=64, fill=0):
    image = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
    image.fill(fill)
    return image


def wait_until(done, seconds=5) -> bool:
    end = time.monotonic() + seconds
    while not done() and time.monotonic() < end:
        QTest.qWait(10)
    return done()


def inked(image, area=None) -> int:
    """How many pixels something was drawn on."""
    area = area or image.rect()
    return sum(image.pixelColor(x, y).alpha() > 0
               for x in range(area.left(), area.right() + 1)
               for y in range(area.top(), area.bottom() + 1))


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class LookBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.errors = []
        hook, sys.excepthook = sys.excepthook, lambda *e: self.errors.append(e[1])
        self.addCleanup(lambda: self.assertEqual(self.errors, []))
        self.addCleanup(setattr, sys, "excepthook", hook)

    def window_with(self, *widgets, mode="performance", width=420):
        w = QWidget()
        self.addCleanup(w.deleteLater)
        box = QVBoxLayout(w)
        for x in widgets:
            box.addWidget(x)
        controls.dress(w, mode)
        w.resize(width, w.sizeHint().height())
        w.grab()                                 # everything is in its place from here on
        return w

    @staticmethod
    def look(widget) -> bytes:
        image = widget.grab().toImage()          # keeps the memory that constBits points to
        return bytes(image.constBits())


class TestTheme(LookBase):
    def test_every_text_is_readable_in_every_mode(self):
        grounds = (theme.BG_TOP, theme.BG_BOTTOM, theme.SIDE, theme.CARD, theme.WELL)
        for text, ground in product((theme.TEXT, theme.SOFT, theme.DIM, theme.OK, theme.WARN,
                                     theme.BAD, theme.INFO), grounds):
            self.assertGreaterEqual(contrast(text, ground), 4.5, (text, ground))
        for mode in MODES:
            accent = theme.accent_of(mode)
            for ground in grounds:                          # the title, the readings
                self.assertGreaterEqual(contrast(accent, ground), 4.5, (mode, ground))
            on = theme.active_fill(accent)                  # the chosen button
            self.assertGreaterEqual(contrast(theme.active_text(accent), on), 4.5, mode)
            rest = theme.rest_fill(accent)                  # a mode button that is not active
            self.assertGreaterEqual(contrast(theme.rest_text(accent), rest), 4.5, mode)

    def test_modes_have_different_colours_and_unknown_is_neutral(self):
        self.assertEqual(len({theme.accent_of(m) for m in MODES}), 5)
        self.assertEqual(theme.accent_of("extreme"), theme.accent_of(None))
        # the icon and the setup program's pictures are made from these: not part of the look
        self.assertEqual(list(icons.MODE_COLORS.values()),
                         ["#3b82f6", "#e5e7eb", "#ef4444", "#a855f7"])

    def test_the_style_sheet_takes_the_accent(self):
        for mode in MODES:
            sheet = theme.style(mode)
            self.assertNotIn("@", sheet)                    # every placeholder was replaced
            self.assertIn(theme.accent_of(mode), sheet)

    def test_helpers(self):
        self.assertEqual(theme.mix("#000000", "#ffffff", 0.5).name(), "#808080")
        self.assertEqual(theme.mix("#112233", "#ffffff", -3).name(), "#112233")
        self.assertAlmostEqual(theme.col("#ff0000", 0.25).alphaF(), 0.25, places=2)
        self.assertEqual(theme.font(20, 600).pixelSize(), 20)
        self.assertEqual(theme.body(13).pixelSize(), 13)
        self.assertIsInstance(theme.animations_on(), bool)

    def test_words_are_made_to_fit(self):
        def wide(font, words):
            return QFontMetricsF(font).horizontalAdvance(words)
        roomy = theme.fitted("Performance", 14, 500, 300)
        self.assertEqual(roomy.pixelSize(), 14)
        for room in (120, 74, 60, 40, 1):       # Qt's test mode draws every letter as a wide box
            font = theme.fitted("Performance", 14, 500, room)
            self.assertTrue(wide(font, "Performance") <= room or font.pixelSize() == 8, room)


class TestIcons(LookBase):
    NAMES = ("quiet", "balanced", "performance", "custom", "dashboard", "games", "tuning",
             "fans", "device", "automation", "history", "rule", "game", "display", "keyboard",
             "lock", "battery", "check", "warning", "error", "something else")

    def test_every_icon_draws_inside_its_box(self):
        for name in self.NAMES:
            image = canvas()
            p = QPainter(image)
            icons.draw(p, name, QRectF(12, 12, 40, 40), "#ffffff")
            p.end()
            self.assertGreater(inked(image), 40, name)
            for x, y in product(range(64), range(64)):
                if not (9 <= x <= 54 and 9 <= y <= 54):     # the pen may stick out a little
                    self.assertEqual(image.pixelColor(x, y).alpha(), 0, (name, x, y))

    def test_the_four_modes_do_not_look_alike(self):
        pictures = []
        for name in self.NAMES[:4]:
            image = canvas()
            p = QPainter(image)
            icons.draw(p, name, QRectF(12, 12, 40, 40), "#ffffff")
            p.end()
            pictures.append(bytes(image.constBits()))
        self.assertEqual(len(set(pictures)), 4)


STATE = {"mode_name": "performance",
         "sensors": {"cpu_temp_c": 78, "gpu_temp_c": 66,
                     "nvidia": {"power.draw": "51.80", "power.limit": "60.00"}},
         "battery": {"percent": 79, "on_ac": True},
         "devices": {"keyboard_backlight": {"level": 1, "max": 2}},
         "display": {"hz": 144, "rates": [60, 144]}}


class TestHologram(LookBase):
    SIZES = ((900, 420), (396, 262), (640, 300), (1400, 560), (1000, 330), (360, 240))

    def make(self, width=900, height=420, **changes):
        h = hologram.Hologram()
        self.addCleanup(h.deleteLater)
        h.resize(width, height)
        h.update_state({**STATE, **changes})
        return h

    def picture(self, h):
        image = canvas(h.width(), h.height(), QColor(theme.BG_BOTTOM))
        p = QPainter(image)
        h.draw(p)
        p.end()
        return image

    def test_readings_are_shown_as_they_are(self):
        r = hologram.readings(STATE)
        self.assertEqual({k: v.text for k, v in r.items()},
                         {"cpu": "78°", "gpu": "66°", "gpu_w": "52 W", "battery": "79%"})
        for key, part in (("cpu", 0.78), ("gpu", 0.66), ("gpu_w", 51.8 / 60), ("battery", 0.79)):
            self.assertAlmostEqual(r[key].part, part)
        self.assertEqual(self.make().accessibleName(),
                         "CPU 78°, GPU 66°, GPU power 52 W, Battery 79%")

    def test_missing_and_silly_readings(self):
        r = hologram.readings({})
        self.assertEqual({k: v.text for k, v in r.items()},
                         {"cpu": "–", "gpu": "–", "gpu_w": "idle"})     # and no battery ring
        self.assertEqual({v.part for v in r.values()}, {None})
        for bad in (None, "N/A", "[N/A]", "", float("nan"), float("inf"), True, -4, 0, [3], {}):
            r = hologram.readings({"sensors": {"cpu_temp_c": bad, "gpu_temp_c": bad, "nvidia":
                                               {"power.draw": bad, "power.limit": bad}},
                                   "battery": {"percent": bad}})
            self.assertEqual((r["cpu"].text, r["gpu"].text), ("–", "–"), bad)
            self.assertEqual(r["gpu_w"].text, "0 W" if bad == 0 and bad is not False else "idle")
        self.assertEqual(hologram.readings({"battery": {"percent": 0}})["battery"].text, "0%")
        # without a limit there is nothing to measure the power against: no made-up ring
        r = hologram.readings({"sensors": {"nvidia": {"power.draw": "31.2",
                                                      "power.limit": "[N/A]"}}})
        self.assertEqual(r["gpu_w"], ("31 W", None))
        r = hologram.readings({"sensors": {"cpu_temp_c": 140, "nvidia": {
            "power.draw": "70", "power.limit": "60"}}})
        self.assertEqual((r["cpu"].part, r["gpu_w"].part), (1.0, 1.0))

    def test_it_draws_in_every_mode_and_with_nothing_known(self):
        for st in (*({"mode_name": m} for m in MODES), {"sensors": None}, {"battery": None},
                   {"devices": None, "display": None}, {"display": {"hz": None, "rates": []}},
                   {"devices": {"keyboard_backlight": {"level": None, "max": 0}}}):
            for size in self.SIZES[:2]:
                self.assertGreater(len(self.picture(self.make(*size, **st)).constBits()), 0)
        blank = hologram.Hologram()                     # before the first reading
        blank.resize(600, 300)
        self.picture(blank)

    def test_everything_stays_inside_the_picture(self):
        for w, h in self.SIZES:
            cam, rings = hologram.place(w, h)
            for x, y, z in hologram.OUTLINE:
                q = cam(x, y, z)
                self.assertTrue(0 <= q.x() <= w and 0 <= q.y() <= h, ("laptop", w, h, q))
            for key, r in rings.items():
                reach_x, reach_y = r.radius * 1.13, r.radius * r.flat * 1.13
                self.assertTrue(reach_x <= r.x <= w - reach_x, (key, w, h))
                self.assertTrue(reach_y <= r.y <= h - reach_y, (key, w, h))

    def test_rings_never_cover_a_chip_or_each_other(self):
        for w, h in self.SIZES:
            cam, rings = hologram.place(w, h)
            for r in rings.values():
                for x, y in hologram.CHIPS.values():
                    q = cam(x, y, hologram.THICK)
                    self.assertGreater(math.hypot(q.x() - r.x, q.y() - r.y), r.radius * 1.3)
            for a, b in combinations(rings.values(), 2):
                self.assertTrue(abs(a.x - b.x) > 1.13 * (a.radius + b.radius)
                                or abs(a.y - b.y) > 1.13 * (a.radius * a.flat + b.radius * b.flat),
                                (w, h, a, b))

    def test_heat_is_only_drawn_when_it_is_hot(self):
        self.assertEqual([hologram.heat(t) for t in (None, 20, 45)], [0, 0, 0])
        self.assertLess(hologram.heat(50), hologram.heat(80))
        self.assertEqual(hologram.heat(90), hologram.heat(200))
        accent = theme.accent_of("quiet")
        self.assertEqual(hologram.chip_color(accent, None).name(), accent)
        self.assertEqual(hologram.chip_color(accent, 55).name(), accent)
        hot = hologram.chip_color(accent, 95)
        self.assertGreater(hot.red(), hot.blue() + 80)       # hot looks hot in every mode

    def test_the_chips_light_up(self):
        for mode, temp, warm in (("performance", 78, True), ("quiet", 44, False)):
            h = self.make(mode_name=mode, sensors={"cpu_temp_c": temp, "gpu_temp_c": temp})
            cam, _rings = hologram.place(900, 420)
            image = self.picture(h)
            for x, y in hologram.CHIPS.values():
                q = cam(x, y, hologram.THICK + 0.5)
                c = image.pixelColor(round(q.x()), round(q.y()))
                self.assertGreater(max(c.red(), c.blue()), 150)
                self.assertEqual(c.red() > c.blue(), warm, (mode, c.name()))

    def test_it_only_repaints_for_something_new(self):
        h = self.make()
        h.update = Mock()
        h.update_state(dict(STATE))
        h.update.assert_not_called()
        h.update_state({**STATE, "sensors": {**STATE["sensors"], "cpu_temp_c": 79}})
        h.update.assert_called_once()
        self.assertEqual(h.texts["cpu"], "79°")

    def test_a_new_mode_sends_one_wave_and_it_ends_by_itself(self):
        with patch.object(theme, "animations_on", return_value=True):
            h = self.make()
            h.show()
            self.assertFalse(h.moving())                      # the first state is no change
            h.update_state({**STATE, "sensors": {}})
            self.assertFalse(h.moving())                      # neither is a new reading
            h.update_state({**STATE, "mode_name": "quiet"})
            self.assertTrue(h.moving())
            self.picture(h)                                   # also draws half-way
            self.assertTrue(wait_until(lambda: not h.moving()))
            h.update_state({**STATE, "mode_name": "custom"})
            h.hide()                                          # nothing runs in a hidden window
            self.assertFalse(h.moving())
            h.update_state({**STATE, "mode_name": "quiet"})
            self.assertFalse(h.moving())
        with patch.object(theme, "animations_on", return_value=False):
            h.show()
            h.update_state({**STATE, "mode_name": "balanced"})
            self.assertFalse(h.moving())                      # Windows' setting is respected
            h.hide()

    def test_tips_explain_the_readings(self):
        h = self.make()
        _cam, rings = hologram.place(900, 420)
        def tip(key):
            return h.tip_at(QPointF(rings[key].x, rings[key].y))
        self.assertIn("78 °C", tip("cpu"))
        self.assertIn("52 W", tip("gpu_w"))
        self.assertIn("60 W", tip("gpu_w"))
        self.assertIn("79%", tip("battery"))
        self.assertIn("sketch", h.tip_at(QPointF(450, 210)))  # the chips' places are not measured
        bare = self.make(sensors={}, battery=None)
        self.assertIn("no reading", bare.tip_at(QPointF(rings["cpu"].x, rings["cpu"].y)))
        self.assertIn("sketch", bare.tip_at(QPointF(rings["battery"].x, rings["battery"].y)))


class TestDeviceView(LookBase):
    ALL_OFF = {"battery_mode": "normal", "fn_lock": False, "win_key_lock": False,
               "touchpad_lock": False, "keyboard_backlight": {"level": 0, "max": 2}}

    def make(self, width=520, height=560, display={"hz": 60}, percent=50, **devices):
        view = device_view.DeviceView()
        self.addCleanup(view.deleteLater)
        view.resize(width, height)
        view.update_state({**STATE, "battery": {"percent": percent, "on_ac": True},
                           "display": display, "devices": {**self.ALL_OFF, **devices}})
        return view

    def test_everything_that_is_on_can_be_seen(self):
        looks = [self.look(self.make(**change)) for change in (
            {}, {"fn_lock": True}, {"win_key_lock": True}, {"touchpad_lock": True},
            {"keyboard_backlight": {"level": 1, "max": 2}},
            {"keyboard_backlight": {"level": 2, "max": 2}}, {"display": {"hz": 144}},
            {"percent": 80}, {"battery_mode": "conservation"})]
        self.assertEqual(len(set(looks)), len(looks))

    def test_it_says_what_is_on(self):
        self.assertEqual(self.make().words, {"battery": "Battery 50%"})
        view = self.make(fn_lock=True, win_key_lock=True, touchpad_lock=True, percent=79,
                         battery_mode="conservation")
        self.assertEqual(view.words, {"fn_lock": "Fn lock is on", "win_key_lock": "Windows key locked",
                                      "touchpad_lock": "Touchpad locked",
                                      "battery": "Battery 79%, stops at about 80%"})
        self.assertIn("Touchpad locked", view.accessibleName())
        self.assertIn("60 Hz", view.accessibleName())

    def test_nothing_known(self):
        view = self.make()
        for st in ({}, {"devices": None, "display": None, "battery": None},
                   {"devices": {"fn_lock": None, "keyboard_backlight": None}, "battery": {}}):
            view.update_state(st)
            self.assertEqual(view.words, {})
            self.look(view)

    def test_words_never_touch_each_other_or_the_edge(self):
        for width, height in ((520, 560), (380, 300), (760, 420), (420, 640), (300, 240)):
            view = self.make(width, height, fn_lock=True, win_key_lock=True, touchpad_lock=True,
                             battery_mode="conservation")
            boxes = view.boxes()
            self.assertEqual(set(boxes), set(view.words))
            for box in boxes.values():
                self.assertTrue(QRectF(view.rect()).contains(box), (width, height, box))
            for a, b in combinations(boxes.values(), 2):
                self.assertFalse(a.intersects(b), (width, height))
            self.look(view)

    def test_its_lines_never_cross_words_or_each_other(self):
        for size in ((520, 560), (380, 300), (760, 420), (420, 640), (338, 335)):
            for mode, percent in product(("conservation", "normal"), (5, 100)):
                view = self.make(*size, fn_lock=True, win_key_lock=True, touchpad_lock=True,
                                 battery_mode=mode, percent=percent)
                boxes = view.boxes()
                lines = {key: [QLineF(a, b) for a, b in zip(points, points[1:])]
                         for key, points in view.leaders().items()}
                self.assertEqual(set(lines), set(boxes))
                for key, parts in lines.items():
                    for part, i in product(parts, range(41)):
                        hit = [k for k, box in boxes.items() if box.contains(part.pointAt(i / 40))]
                        self.assertEqual(hit, [], (size, key))
                for one, two in combinations(lines, 2):
                    for a, b in product(lines[one], lines[two]):
                        self.assertNotEqual(a.intersects(b)[0], QLineF.BoundedIntersection,
                                            (size, one, two))


class TestControls(LookBase):
    def test_an_error_while_drawing_is_noticed(self):
        class Broken(QWidget):
            def paintEvent(self, _e):  # noqa: N802
                raise ZeroDivisionError("on purpose")
        broken = Broken()
        broken.setMinimumSize(20, 20)                    # without a size there is nothing to draw
        with self.assertRaises(ZeroDivisionError):
            self.window_with(broken)                     # takes a picture
        w = Broken()
        try:
            w.show()
            self.app.processEvents()
        except ZeroDivisionError as e:
            self.errors.append(e)
        w.hide()
        self.assertIsInstance(self.errors[0], ZeroDivisionError)
        self.errors.clear()

    def test_the_window_gives_its_colour_to_what_is_in_it(self):
        b = controls.Button("Open", main=True)
        w = self.window_with(b, mode="quiet")
        self.assertEqual(controls.accent(b).name(), theme.accent_of("quiet"))
        self.assertFalse(controls.dress(w, "quiet"))             # nothing to do
        before = self.look(b)
        self.assertTrue(controls.dress(w, "custom"))
        self.assertNotEqual(self.look(b), before)

    def kinds(self):
        return {"plain": controls.Button("Restore all", checkable=True),
                "main": controls.Button("Open LOQsmith", main=True),
                "mode": controls.ModeButton("custom", "Custom"),
                "tile": controls.ModeButton("performance", "Performance", tile=True),
                "menu": controls.MenuButton("tuning", "Tuning"),
                "link": controls.Link("Resume it"),
                "segment": controls.Segments([("a", "Cool"), ("b", "Max")]).buttons["a"],
                "switch": controls.Switch("Fn lock", "F1 to F12 work without Fn."),
                "check": controls.Check("Power mode")}

    def test_every_state_can_be_seen(self):
        for name, b in self.kinds().items():
            self.window_with(b.parentWidget() or b)
            if name == "segment":
                b.group().setExclusive(False)            # one of a group cannot be switched off
            looks = [self.look(b)]
            if b.isCheckable():
                b.setChecked(True)
                looks.append(self.look(b))
                b.setChecked(False)
            b.setEnabled(False)
            looks.append(self.look(b))
            b.setEnabled(True)
            self.app.sendEvent(b, QFocusEvent(QEvent.FocusIn, Qt.TabFocusReason))
            looks.append(self.look(b))                           # who uses Tab sees where they are
            self.app.sendEvent(b, QFocusEvent(QEvent.FocusOut, Qt.TabFocusReason))
            self.assertEqual(self.look(b), looks[0], name)
            self.assertEqual(len(set(looks)), len(looks), name)

    def test_no_control_hides_a_function_of_qt(self):
        for name, w in {**self.kinds(), "short": controls.Short("x"), "logo": controls.Logo(),
                        "plate": controls.TitlePlate(), "slider": controls.LimitSlider(),
                        "picture": hologram.Hologram()}.items():
            own = {*vars(w), *(k for c in type(w).__mro__ if c.__module__.startswith("loqsmith")
                               for k in vars(c))}
            hidden = [k for k in own if not k.startswith("_") and callable(getattr(QWidget, k, None))
                      and not callable(getattr(w, k))]
            self.assertEqual(hidden, [], name)

    def test_buttons_are_large_enough_for_their_words(self):
        for name, b in self.kinds().items():
            self.window_with(b.parentWidget() or b)
            words = QFontMetricsF(b.font()).horizontalAdvance(b.text())
            self.assertGreater(b.sizeHint().width(), words + 8, name)
            self.assertGreaterEqual(b.minimumSizeHint().height(), 20, name)

    def test_one_of_a_row_is_chosen(self):
        row = controls.Segments([("lenovo", "Lenovo"), ("cool", "Cool"), ("max", "Max")])
        chosen = []
        row.chosen.connect(chosen.append)
        row.choose("cool")
        self.assertEqual([k for k, b in row.buttons.items() if b.isChecked()], ["cool"])
        self.assertEqual(chosen, [])                             # only a click asks for a change
        row.buttons["max"].click()
        self.assertEqual(chosen, ["max"])
        row.choose(None)
        self.assertFalse(any(b.isChecked() for b in row.buttons.values()))
        row.choose("lenovo")
        self.assertTrue(row.buttons["lenovo"].isChecked())
        row.set_options([(60, "60 Hz"), (144, "144 Hz")])        # rates come from the screen
        self.assertEqual(list(row.buttons), [60, 144])
        row.buttons[144].click()
        self.assertEqual(chosen, ["max", 144])
        self.look(self.window_with(row))

    def test_a_switch_works_with_mouse_and_keyboard(self):
        s = controls.Switch("Touchpad lock", "The touchpad stops responding.")
        w = self.window_with(s)
        w.show()
        for where in (s.rect().center(), QRect(2, 2, 1, 1).center()):
            before = s.isChecked()
            QTest.mouseClick(s, Qt.LeftButton, pos=where)
            self.assertNotEqual(s.isChecked(), before)
        QTest.keyClick(s, Qt.Key_Space)
        self.assertTrue(s.isChecked())
        w.hide()

    def test_lists_and_number_boxes_have_arrows(self):
        combo, spin = controls.Combo(), controls.Spin()
        combo.addItems(["All", "applied"])
        spin.setRange(40, 70)
        self.window_with(combo, spin)
        for w in (combo, spin):
            image = w.grab().toImage()
            k = image.devicePixelRatio()
            ground = image.pixelColor(round((w.width() - 6) * k), round(w.height() / 2 * k))
            bright = sum(contrast(image.pixelColor(x, y), ground) > 3
                         for x in range(round((w.width() - 24) * k), round((w.width() - 6) * k))
                         for y in range(round(6 * k), round((w.height() - 6) * k)))
            self.assertGreater(bright, 6, type(w).__name__)

    def test_the_columns_of_a_table_share_the_width(self):
        """One long text must not push the column after it out of sight."""
        def whole(c):
            return max(table.sizeHintForColumn(c), table.horizontalHeader().sectionSizeHint(c))
        table = controls.Table(("Time", "Change", "Note"))
        w = self.window_with(table, width=600)
        table.setRowCount(2)
        for row, change in enumerate(("1 2 3 4 5 6 7 8 " * 12, "Quiet")):
            for c, words in enumerate(("23 December, 9:05", change, "Rule ended: battery " * 5)):
                table.setItem(row, c, QTableWidgetItem(words))
        table.fit(1, 2)
        for wide in (600, 330, 5000):
            w.resize(wide, w.height())
            w.grab()
            width = [table.columnWidth(c) for c in range(3)]
            self.assertEqual(sum(width), table.viewport().width(), wide)
            self.assertEqual(width[0], whole(0), wide)                 # never cut
            if wide < 5000:
                self.assertAlmostEqual(width[1], width[2], delta=1)    # the long ones share
        self.assertEqual(width[1], whole(1))                           # room for everything
        self.assertGreater(width[2], whole(2))                         # the last one has the rest

    def test_the_slider_marks_lenovos_value_and_the_active_one(self):
        s = controls.LimitSlider()
        s.setRange(40, 70)
        w = self.window_with(s)
        s.setValue(55)
        plain = self.look(s)
        s.set_marks(default=54, now=55)
        self.assertNotEqual(self.look(s), plain)
        self.assertLess(s.x_of(40), s.x_of(54))
        self.assertLess(s.x_of(54), s.x_of(70))
        self.assertLess(s.x_of(70), s.width())
        w.show()
        s.setFocus()
        QTest.keyClick(s, Qt.Key_Right)
        self.assertEqual(s.value(), 56)
        w.hide()

    def test_a_long_title_is_cut_and_never_drawn_over_the_buttons(self):
        t = controls.TitlePlate()
        w = self.window_with(t, width=260)
        t.set_title("Performance")
        self.assertEqual(t.accessibleName(), "Performance")
        self.look(t)
        t.set_title("A title that is much too long for this place")
        image = t.grab().toImage()
        self.assertLessEqual(t.plate_width(), t.width())
        self.assertGreater(image.width(), 0)
        t.set_title("Performance")
        w.resize(1000, w.height())
        self.look(t)
        self.assertLess(t.plate_width(), 500)             # as wide as its words, not as the page

    def test_a_long_name_is_cut_and_the_tip_shows_all_of_it(self):
        name = "On battery and away from the desk: save as much power as possible"
        s = controls.Short(name, icon="rule")
        w = self.window_with(s, width=200)
        self.look(w)
        self.assertLessEqual(s.width(), 200)
        self.assertEqual((s.text(), s.toolTip()), (name, name))
        s.setText("Gaming")
        self.look(w)
        self.assertEqual((s.text(), s.toolTip()), ("Gaming", ""))


class TestCharts(LookBase):
    def chart(self, values, every=2, limit=None, width=300, unit="°"):
        """A chart whose newest value came in at second 1000."""
        c = widgets.LineChart("CPU", unit, 30, 100, (40, 70, 100))
        self.window_with(c, width=width)
        n = len(values)
        c.set_points([(1000 - every * (n - 1 - i), v) for i, v in enumerate(values)], 1000, limit)
        return c

    def test_time_runs_from_left_to_right_whatever_the_refresh_speed(self):
        for every in (1, 2, 5):
            c = self.chart([50] * 200, every)
            area = c.plot()
            self.assertAlmostEqual(c.place(1000, 50).x(), area.right())
            self.assertAlmostEqual(c.place(700, 50).x(), area.left())       # five minutes ago
            self.assertGreaterEqual(min(t for t, _v in c.points), 700)       # nothing older
            self.assertEqual(len(c.lines()), 1)
            self.look(c)

    def test_a_gap_breaks_the_line(self):
        self.assertEqual([len(x) for x in self.chart([50, 51, None, None, 52, 53, 54]).lines()],
                         [2, 3])                                            # the GPU slept
        c = self.chart([50, 51])
        c.set_points([(900, 50), (905, 51), (960, 52), (965, 53)], 1000)     # the laptop slept
        self.assertEqual([len(x) for x in c.lines()], [2, 2])

    def test_every_value_is_inside_the_chart(self):
        c = self.chart([12, 60, 104], limit=130)
        for t, v in c.points:
            self.assertTrue(c.plot().adjusted(-1, -1, 1, 1).contains(c.place(t, v)), v)
        self.assertLess(c.place(1000, 104).y(), c.place(1000, 12).y())
        self.look(c)

    def test_nothing_yet_and_silly_values(self):
        for values in ([], [None], [50], [None] * 9, ["N/A", True, float("nan"), 61]):
            c = self.chart(values)
            self.look(c)
            self.assertTrue(all(v is None or 0 < v < 100 for _t, v in c.points))
        self.assertEqual(self.chart([]).summary(), "")
        self.assertEqual(self.chart([48, 82, 61]).summary(), "peak 82°")
        self.assertEqual(self.chart([48, 52.4], unit=" W").summary(), "peak 52 W")

    def test_the_mouse_reads_a_value(self):
        c = self.chart([60, 78, 61, 62], every=80)
        at = c.place(1000 - 160, 78)
        before = self.look(c)
        QTest.mouseMove(c, at.toPoint())
        c.point_at(at.x() + 3)
        self.assertEqual(c.summary(), "78°, 2 min 40 s ago")
        self.assertNotEqual(self.look(c), before)
        c.point_at(c.plot().right())
        self.assertEqual(c.summary(), "62°, now")
        c.point_at(None)
        self.assertEqual(c.summary(), "peak 78°")

    TEMPS = {"Fan 1, sensor 1": [42, 63, 74, 76, 78, 80, 90, 95, 105, 120],
             "Fan 1, sensor 4": [50, 55, 60, 65, 70, 75, 80, 85, 90, 120],
             "Fan 2, sensor 1": [42, 63, 74, 76, 78, 80, 90, 95, 105, 120],
             "Fan 2, sensor 4": [51, 55, 60, 65, 70, 75, 80, 85, 90, 120]}

    def test_sensors_with_the_same_temperatures_share_a_row(self):
        self.assertEqual([name for name, _t in widgets.sensor_rows(self.TEMPS)],
                         ["Sensor 1", "Fan 1, sensor 4", "Fan 2, sensor 4"])
        both = {k: self.TEMPS["Fan 1, sensor 1"] for k in self.TEMPS}
        self.assertEqual(widgets.sensor_rows(both), [("Sensors 1, 4", both["Fan 1, sensor 1"])])
        self.assertEqual(widgets.sensor_rows({"left": [1], "right": [2]}),
                         [("left", [1]), ("right", [2])])                    # other names stay
        self.assertEqual(widgets.sensor_rows({}), [])

    def editor(self, width=860, height=420):
        ed = widgets.FanCurveEditor()
        ed.set_data([1, 2, 3, 4, 5, 6, 7, 8, 8, 8], [1, 2, 3, 4, 5, 6, 7, 8, 8, 8],
                    [1400, 1700, 1900, 2200, 2500, 3100, 3500, 4800, 4800, 4800], self.TEMPS)
        w = self.window_with(ed, width=width)
        w.resize(width, height)
        self.look(ed)
        return ed

    def test_the_fan_curve_works_with_the_keyboard(self):
        ed = self.editor()
        seen = []
        ed.changed.connect(seen.append)
        QTest.keyClick(ed, Qt.Key_Right)                                    # to the second point
        QTest.keyClick(ed, Qt.Key_Up)
        self.assertEqual(ed.levels, [1, 3, 3, 4, 5, 6, 7, 8, 8, 8])
        QTest.keyClick(ed, Qt.Key_Down)
        QTest.keyClick(ed, Qt.Key_Down)                                     # never below Lenovo's
        self.assertEqual(ed.levels[1], 2)
        self.assertEqual(len(seen), 2)
        for _ in range(20):
            QTest.keyClick(ed, Qt.Key_Right)
            QTest.keyClick(ed, Qt.Key_Up)                                   # and never above the top
        self.assertEqual(ed.levels[-1], 8)

    def test_the_fan_curve_draws_in_every_state(self):
        ed = self.editor()
        plain = self.look(ed)
        ed.setEnabled(False)
        self.assertNotEqual(self.look(ed), plain)                           # locked looks locked
        ed.setEnabled(True)
        ed.set_data([3] * 10, None, None, None)                             # levels only
        self.look(ed)
        ed.set_data(None, None, None, None)
        self.look(ed)
        small = self.editor(width=640, height=300)
        self.assertGreater(small._pt(0, 1).y() - small._pt(0, 8).y(), 60)    # room to drag


NOW = {**STATE, "fan_choice": "lenovo",
       "battery": {"percent": 79, "on_ac": True, "health_percent": 97.1, "cycles": 124},
       "devices": {"battery_mode": "conservation", "keyboard_backlight": {"level": 1, "max": 2}}}
VANTAGE = ["Critical Service for Lenovo Vantage (LenovoVantageService)",
           "System Interface Foundation Service (ImControllerService)"]


class TestPanel(LookBase):
    def panel(self, screen=(1536, 816), **changes):
        p = panel.QuickPanel()
        self.addCleanup(p.deleteLater)
        p.available_area = lambda: QRect(0, 0, *screen)
        p.update_state({**NOW, **changes})
        return p

    @staticmethod
    def lit(buttons):
        return [k for k, b in buttons.items() if b.isChecked()]

    def test_only_what_is_active_is_lit(self):
        p = self.panel()
        self.assertEqual(self.lit(p.mode_buttons), ["performance"])
        self.assertEqual(self.lit(p.fan_buttons), ["lenovo"])
        self.assertEqual(self.lit(p.battery_buttons), ["conservation"])
        self.assertEqual([b.isChecked() for b in p.screen_buttons], [False, True])
        self.assertEqual(p.hologram.texts["cpu"], "78°")
        p.update_state({**NOW, "mode_name": "custom", "fan_choice": "cool"})
        self.assertEqual((self.lit(p.mode_buttons), self.lit(p.fan_buttons)),
                         (["custom"], ["cool"]))
        # a mode this app does not know, a fan curve drawn by hand, a rate in between
        p.update_state({**NOW, "mode_name": "extreme"})
        self.assertEqual(self.lit(p.mode_buttons), [])
        for own in ("custom", None):
            p.update_state({**NOW, "mode_name": "custom", "fan_choice": own})
            self.assertEqual(self.lit(p.fan_buttons), [])
        p.update_state({**NOW, "display": {"hz": 120, "rates": [60, 120, 144]}})
        self.assertEqual([b.text() for b in p.screen_buttons], ["60 Hz", "144 Hz"])
        self.assertEqual([b.isChecked() for b in p.screen_buttons], [False, False])

    def test_rows_without_data_are_left_out(self):
        p = self.panel(devices=None, battery=None, display=None)
        for row in (p.battery_box, p.screen_box, p.banner, p.paused_row, p.rules_line, p.status):
            self.assertFalse(row.isVisibleTo(p))
        self.look(p)

    def test_the_panel_has_the_colour_of_the_mode(self):
        p = self.panel()
        pictures = []
        for mode in MODES:
            p.update_state({**NOW, "mode_name": mode})
            self.assertEqual(controls.accent(p.full_btn).name(), theme.accent_of(mode))
            pictures.append(self.look(p))
        self.assertEqual(len(set(pictures)), len(MODES))

    def test_the_picture_shrinks_before_anything_scrolls(self):
        def scrolls(p):
            return p.scroll.verticalScrollBarPolicy() != Qt.ScrollBarAlwaysOff
        p = self.panel()
        full = p.hologram.height()
        p.update_automation({"active": ["a"], "rules": [{"id": "a", "name": "Gaming"}]})
        p.update_state({**NOW, "conflicts": VANTAGE})
        p.show_result("warn", "Quiet was not changed while Lenovo Vantage is running. " * 2)
        self.assertEqual((p.hologram.height(), scrolls(p)), (full, False))   # all of it fits
        small = self.panel(screen=(1280, 560))
        self.assertLess(small.hologram.height(), full)
        self.assertFalse(scrolls(small))
        self.assertLessEqual(small.height(), 544)
        tiny = self.panel(screen=(1280, 420))
        self.assertGreaterEqual(tiny.hologram.height(), tiny.hologram.minimumHeight())
        self.assertTrue(scrolls(tiny))
        self.assertLessEqual(tiny.height(), 404)

    def test_its_height_is_right_before_it_is_shown(self):
        p = self.panel()
        first = p.height()
        p.show()
        self.app.processEvents()
        p.fit()
        self.assertEqual(p.height(), first)
        p.battery_hint.setText("Stops at about 80%, health 97%, 124 cycles. " * 3)
        p.fit()                                          # without waiting for Qt's next round
        now = p.height()
        self.app.processEvents()
        p.fit()
        self.assertEqual(p.height(), now)
        self.assertGreater(now, first)
        p.hide()

    def test_long_names_never_widen_it(self):
        p = self.panel()
        name = "On battery and away from the desk: save as much power as possible"
        p.update_automation({"active": ["a", "b"], "rules": [
            {"id": "a", "name": name}, {"id": "b", "name": "Gaming"}, {"id": "c", "name": "Off"}]})
        self.look(p)
        self.assertEqual(p.rules_line.text(), f"{name}, Gaming")
        self.assertEqual(p.width(), panel.PANEL_WIDTH)
        self.assertLessEqual(p.rules_line.geometry().right(), p.content.width())
        p.show_result("error", "x" * 300)
        self.assertEqual(p.width(), panel.PANEL_WIDTH)

    def test_a_message_is_text_and_never_markup(self):
        p = self.panel()
        p.show_result("ok", "Rule <b>&amp; co</b>")
        self.assertEqual(p.status.textFormat(), Qt.PlainText)
        self.assertEqual(p.status.text(), "Rule <b>&amp; co</b>")


DETAILS = {
    "tuning": [{"key": key, "id": "", "current": now, "default": own, "min": lo, "max": hi,
                "step": 1, "allowed": allowed, "writable": True, "note": note}
               for key, now, own, lo, hi, allowed, note in (
                   ("cpu_sppt", 54, 54, 45, 100, None, None),
                   ("cpu_spl", 45, 54, 40, 70, None, None),
                   ("cpu_fppt", 65, 65, 55, 125, None, None),
                   ("cpu_temp", 95, 95, 85, 100, None, None),
                   ("gpu_boost", 10, 10, 0, 15, [10, 15], "changes the limit at once"),
                   ("gpu_tgp", 50, 50, 50, 65, [50, 55, 60, 65], "the driver ignores it"),
                   ("gpu_temp", 87, 87, 75, 87, None, None),
                   ("gpu_aux", 15, 15, 0, 25, None, None))],
    "fan": {"levels": [1, 2, 3, 4, 5, 6, 7, 8, 8, 8], "baseline": [1, 2, 3, 4, 5, 6, 7, 8, 8, 8],
            "rpm": [1400, 1700, 1900, 2200, 2500, 3100, 3500, 4800, 4800, 4800],
            "temps": TestCharts.TEMPS, "verified": True},
    "presets": {"cool": {"cpu_spl": 40, "gpu_boost": 10}, "max-gpu": {"gpu_boost": 15}},
    "fan_presets": {"cool": [3, 4, 5, 6, 7, 8, 8, 8, 8, 8], "max": [8] * 10},
    "mode_name": "custom"}


class WindowBase(LookBase):
    def window(self, details=DETAILS, **changes):
        win = window.MainWindow()
        self.addCleanup(win.deleteLater)
        self.addCleanup(win.hide)
        win.resize(1120, 740)
        win.show()
        win.update_state({**NOW, **changes})
        if details is not None:
            win.update_details(details)
        self.app.processEvents()
        return win

    def pages(self, win):
        return {name: win.tabs.widget(i) for i, (_icon, name) in enumerate(window.PAGES)}


class TestWindow(WindowBase):
    def test_the_menu_and_the_page_stay_in_step(self):
        win = self.window()
        names = ["Dashboard", "Games", "Tuning", "Fans", "Device", "Automation", "History"]
        self.assertEqual(list(self.pages(win)), names)
        for name, page in self.pages(win).items():
            title = "Performance" if name == "Dashboard" else name
            win.menu[name].click()
            self.assertIs(win.tabs.currentWidget(), page)
            self.assertEqual(win.plate.accessibleName(), title)
        for name, page in self.pages(win).items():                  # and the other way round
            win.tabs.setCurrentWidget(page)
            self.assertEqual([n for n, b in win.menu.items() if b.isChecked()], [name])

    def test_the_title_is_the_active_mode(self):
        win = window.MainWindow()
        self.addCleanup(win.deleteLater)
        self.assertEqual(win.plate.accessibleName(), "Connecting")   # nothing read yet
        for mode, title in (("quiet", "Quiet"), ("custom", "Custom"), ("unknown(9)", "Unknown(9)")):
            win.update_state({**NOW, "mode_name": mode})
            self.assertEqual(win.plate.accessibleName(), title)
            self.assertEqual([k for k, b in win.mode_buttons.items() if b.isChecked()],
                             [mode] if mode in win.mode_buttons else [])

    def test_a_warning_is_on_every_page(self):
        win = self.window(conflicts=VANTAGE)
        for page in self.pages(win).values():
            win.tabs.setCurrentWidget(page)
            self.assertTrue(win.banner.isVisible())
            self.assertTrue(win.banner.pause_btn.isVisible())
        win.update_state({**NOW, "vantage_paused": True})
        self.assertFalse(win.banner.isVisible())
        self.assertTrue(win.paused.isVisible())                      # with the way back
        seen = []
        win.request_resume_vantage.connect(lambda: seen.append("resume"))
        win.resume_btn.click()
        self.assertEqual(seen, ["resume"])

    def test_the_charts_remember_five_minutes(self):
        win, now = self.window(details=None), [1000.0]
        win.clock = lambda: now[0]
        win.history = {k: [] for k in win.history}
        for i in range(200):                                         # polled every 2 s, then 5
            sensors = {"cpu_temp_c": 50 + i % 9, "gpu_temp_c": 45,
                       "nvidia": {"power.draw": "[N/A]" if i % 2 else "31.20",
                                  "power.limit": "60.00"}}
            win.update_state({**NOW, "sensors": sensors})
            now[0] += 2 if i < 100 else 5
        cpu, power = win.charts["cpu"], win.charts["gpu_w"]
        self.assertGreater(len(cpu.points), 50)
        self.assertGreaterEqual(cpu.points[0][0], cpu.now - 300)
        self.assertLessEqual(len(win.history["cpu"]), 400)           # and nothing more is kept
        self.assertEqual({v for _t, v in power.points}, {None, 31.2})
        self.assertEqual(power.limit, 60)
        win.update_state({**NOW, "sensors": {}})
        self.assertIsNone(power.points[-1][1])
        self.look(win)

    def test_what_the_fans_follow(self):
        win = self.window()
        for mode, choice, words in (("quiet", "cool", "Lenovo's curve for this mode"),
                                    ("custom", "lenovo", "Lenovo's curve"),
                                    ("custom", "cool", "Cool"), ("custom", "max", "full speed"),
                                    ("custom", "custom", "your own curve"), ("custom", None, "")):
            win.update_state({**NOW, "mode_name": mode, "fan_choice": choice})
            self.assertIn(words, win.fan_line.text())
        self.assertEqual(win.fan_line.text(), "")

    def test_a_result_is_shown_for_a_while(self):
        win = self.window()
        standing = win.status.text()
        self.assertIn("logged", standing)
        win.show_result("warn", "Quiet mode: <b>refused</b>")
        self.assertEqual(win.status.text(), "Quiet mode: <b>refused</b>")
        self.assertEqual(win.status.color.name(), theme.WARN)
        win.status.tell("Quiet mode ✓", "ok", 1)
        self.assertTrue(wait_until(lambda: win.status.text() == standing))
        win.update_state({**NOW, "read_only": "This laptop has not been tested."})
        self.assertIn("only reads", win.status.text())

    @unittest.skipUnless(sys.platform == "win32", "needs Windows' fonts")
    def test_it_fits_a_small_screen(self):
        """1280 x 640 is what a 1920 x 1080 screen at 150 % leaves beside the taskbar. The
        test platform has no real fonts, so another process measures with Windows' own."""
        code = ("import sys; sys.path[:0] = sys.argv[1:]; import test_look as t\n"
                "app = t.QApplication([]); win = t.window.MainWindow()\n"
                "win.setAttribute(t.Qt.WA_DontShowOnScreen); win.show()\n"
                "win.update_details(t.DETAILS)\n"
                "win.update_state({**t.NOW, 'conflicts': t.VANTAGE}); app.processEvents()\n"
                "size = win.minimumSizeHint(); print(size.width(), size.height())")
        tests = Path(__file__).resolve().parent
        out = subprocess.run([sys.executable, "-c", code, str(tests), str(tests.parent)],
                             env={**os.environ, "QT_QPA_PLATFORM": "windows"}, timeout=60,
                             capture_output=True, text=True)
        width, height = map(int, out.stdout.split())
        self.assertLessEqual(width, window.SMALLEST.width(), out.stderr)
        self.assertLessEqual(height, window.SMALLEST.height(), out.stderr)

    def test_its_first_size_follows_the_screen(self):
        self.assertEqual(window.first_size(QRect(0, 0, 2560, 1400)), window.SIZE)
        size = window.first_size(QRect(0, 0, 1280, 640))
        self.assertEqual((size.width(), size.height()), (1120, 592))

    def test_every_page_draws_in_every_mode_and_without_data(self):
        for details, mode in [(None, None), *product((DETAILS,), MODES)]:
            win = self.window(details, mode_name=mode)
            seen = []
            for name, page in self.pages(win).items():
                win.tabs.setCurrentWidget(page)
                self.app.processEvents()
                seen.append(self.look(win))
            self.assertEqual(len(set(seen)), len(seen), mode)

    def test_closing_only_hides_it(self):
        win, seen = self.window(), []
        win.visibility_changed.connect(seen.append)
        win.close()
        self.assertFalse(win.isVisible())
        win.show()
        self.assertEqual(seen, [False, True])


class TestPages(WindowBase):
    def rows(self, **now):
        """The details, with other values active."""
        return {**DETAILS, "tuning": [{**r, "current": now.get(r["key"], r["current"])}
                                      for r in DETAILS["tuning"]]}

    def test_a_choice_stays_until_it_is_applied_or_discarded(self):
        page = self.window().tuning_page
        page.rows["cpu_spl"].spin.setValue(50)
        page.rows["gpu_boost"].choices.buttons[15].click()
        self.assertEqual(page.changes(), {"cpu_spl": 50, "gpu_boost": 15})
        self.assertIn("2 changes", page.pending.text())
        page.update_details(DETAILS)                             # refused: nothing was changed
        self.assertEqual(page.changes(), {"cpu_spl": 50, "gpu_boost": 15})
        page.update_details(self.rows(cpu_spl=50))               # one of them is active now
        self.assertEqual(page.changes(), {"gpu_boost": 15})
        page.update_details(self.rows(cpu_spl=48, gpu_boost=15))  # and changed by a preset
        self.assertEqual((page.changes(), page.rows["cpu_spl"].spin.value()), ({}, 48))
        self.assertFalse(page.apply_btn.isEnabled())
        page.rows["cpu_temp"].slider.setValue(90)
        page.revert_btn.click()
        self.assertEqual((page.changes(), page.rows["cpu_temp"].spin.value()), ({}, 95))

    def test_limits_the_app_cannot_read_or_change(self):
        win = self.window({**DETAILS, "tuning": [
            {**DETAILS["tuning"][1], "current": None},
            {**DETAILS["tuning"][2], "writable": False},
            {**DETAILS["tuning"][3], "key": "new_thing", "note": "a -> b"}]})
        page = win.tuning_page
        self.assertEqual(page.changes(), {})                     # unknown is not a change
        self.assertEqual(page.rows["cpu_spl"].spin.value(), 54)  # Lenovo's value
        self.assertFalse(page.rows["cpu_fppt"].isEnabled())
        self.assertIn("A → b.", [w.text() for w in page.rows["new_thing"].findChildren(QLabel)])
        page.update_details({"tuning": []})
        self.assertEqual(page.rows, {})
        self.look(win)

    def test_presets_have_names_and_say_what_they_do(self):
        page = self.window().tuning_page
        self.assertEqual({k: b.text() for k, b in page.preset_buttons.items()},
                         {"cool": "Cooler", "max-gpu": "More GPU power"})
        self.assertIn("CPU sustained power limit 40 W", page.preset_buttons["cool"].toolTip())
        seen = []
        page.request_preset.connect(seen.append)
        page.preset_buttons["max-gpu"].click()
        self.assertEqual(seen, ["max-gpu"])

    def test_the_fan_page_says_which_curve_is_used(self):
        win = self.window(mode_name="custom")
        page, lit = win.fans_page, TestPanel.lit
        self.assertEqual(lit(page.presets.buttons), ["lenovo"])
        self.assertIn("now", page.state.text())
        win.update_state({**NOW, "mode_name": "quiet"})          # the curve is Custom mode's
        self.assertNotIn("now", page.state.text())
        page.presets.buttons["cool"].click()
        self.assertEqual((lit(page.presets.buttons), page.state.text()),
                         (["cool"], "Not applied yet"))
        page.update_details(DETAILS)                             # refused: the drawing stays
        self.assertEqual(page.editor.levels, DETAILS["fan_presets"]["cool"])
        page.editor.set_levels([3, 4, 5, 6, 7, 7, 7, 8, 8, 8])
        self.assertEqual(lit(page.presets.buttons), [])          # a curve of your own
        page.revert_btn.click()
        self.assertEqual(page.editor.levels, DETAILS["fan"]["levels"])
        self.assertFalse(page.apply_btn.isEnabled() or page.revert_btn.isEnabled())

    def test_fan_data_that_could_not_be_read(self):
        page = self.window({**DETAILS, "fan": {"error": "no such class"}}).fans_page
        self.assertIn("no such class", page.state.text())
        self.assertFalse(page.apply_btn.isEnabled() or page.lock.isVisible())

    def test_the_device_page_shows_and_changes_what_there_is(self):
        win = self.window(devices={"battery_mode": "conservation", "fn_lock": True,
                                   "win_key_lock": False, "touchpad_lock": None,
                                   "keyboard_backlight": {"level": 1, "max": 1}})
        page, seen = win.device_page, []
        win.tabs.setCurrentWidget(page)
        self.assertEqual([k for k, s in page.locks.items() if s.isChecked()], ["fn_lock"])
        self.assertFalse(page.locks["touchpad_lock"].isEnabled())
        self.assertFalse(page.backlight.buttons[2].isVisible())  # this keyboard has one level
        self.assertIn("Health 97%", page.battery_info.text())
        win.request_lock.connect(lambda k, on: seen.append((k, on)))
        win.request_refresh.connect(seen.append)
        page.locks["win_key_lock"].click()
        page.screen.buttons[60].click()
        self.assertEqual(seen, [("win_key_lock", True), 60])
        win.update_state({**NOW, "read_only": "not tested"})
        self.assertFalse(page.battery.buttons["normal"].isEnabled())
        self.assertTrue(page.screen.buttons[60].isEnabled())     # a Windows setting
        win.update_state({"mode_name": "quiet"})
        self.assertIn("can't be changed", page.battery_info.text())

    ENTRIES = [
        ({"action": "set_power_mode", "target": "power_mode", "old": 2, "requested": 1,
          "readback": 1, "status": "applied", "reason": "Rule: On battery"},
         ("Power mode", "Balanced → Quiet", "Applied", "Rule: On battery")),
        ({"action": "external_mode_change", "target": "power_mode", "old": 1, "requested": None,
          "readback": 3, "status": "observed", "source": "outside LOQsmith: Fn+Q"},
         ("Power mode", "Quiet → Performance", "Changed elsewhere", "Outside LOQsmith: Fn+Q")),
        ({"action": "set_feature", "target": "gpu_tgp (02.02)", "old": 50, "requested": 65,
          "readback": 50, "status": "mismatch"},
         ("GPU TGP", "50 W → 65 W, but it is still 50 W", "Not accepted", "")),
        ({"action": "apply_preset", "target": "cool: cpu_spl (01.02)", "requested": 40,
          "status": "blocked", "error": "not present on this firmware"},
         ("CPU sustained power limit", "40 W", "Refused",
          "Preset Cooler; not present on this firmware")),
        ({"action": "fan_set", "target": "fan curve (fan 1 / sensor 1)",
          "old": [1, 2, 3, 4, 5, 6, 7, 8, 8, 8], "requested": [3, 4, 5, 6, 7, 8, 8, 8, 8, 8],
          "readback": [3, 4, 5, 6, 7, 8, 8, 8, 8, 8], "ok": True},
         ("Fan curve", "Lenovo → Cool", "Applied", "")),
        ({"action": "fan_set", "target": "fan curve (fan 1 / sensor 1)",
          "old": [8] * 10, "requested": [3, 4, 5, 6, 7, 8, 8, 8, 8, 9], "ok": False},
         ("Fan curve", "Max → 3 4 5 6 7 8 8 8 8 9", "Failed", "")),
        ({"action": "restore", "target": "keyboard backlight", "old": 2, "requested": 2,
          "readback": 2, "status": "noop"},
         ("Keyboard light", "High", "Already set", "Restore all")),
        ({"action": "set_fn_lock", "target": "Fn lock", "old": False, "requested": True,
          "readback": True, "status": "applied"}, ("Fn lock", "Off → On", "Applied", "")),
        ({"action": "vantage_pause", "target": "System Interface Foundation Service (ImControllerService)",
          "old": "automatic, running", "requested": "disabled, stopped",
          "readback": "disabled, stopped", "status": "applied"},
         ("Lenovo Vantage", "Automatic, running → Disabled, stopped", "Applied",
          "System Interface Foundation Service (ImControllerService)")),
        ({"action": "originals_lost", "target": "original settings", "old": "saved",
          "requested": "damaged", "status": "failed", "error": "The file is kept as x"},
         ("Original settings", "Saved → Damaged", "Failed", "The file is kept as x")),
        ({"action": "something_new", "target": "thing", "requested": 7, "status": "strange"},
         ("Thing", "7", "strange", "")),
        ({}, ("", "None", "Failed", ""))]

    def test_history_speaks_plain_words(self):
        win = self.window()
        page = win.history_page
        entries = [{"time": "2026-12-03T09:05:01+05:30", **e} for e, _words in self.ENTRIES]
        with patch.object(journal, "tail", return_value=entries):
            win.tabs.setCurrentWidget(page)
            shown = [tuple(page.table.item(i, c).text() for c in range(5))
                     for i in range(page.table.rowCount())]
        self.assertEqual([row[1:] for row in reversed(shown)], [words for _e, words in self.ENTRIES])
        self.assertTrue(all("3 Dec" in row[0] and "09:05:01" in row[0] for row in shown), shown)

    def test_the_year_is_only_named_when_it_is_another_one(self):
        now = datetime.now().replace(day=3, hour=9, minute=5, second=1, microsecond=0)
        then = now.replace(year=now.year - 1)
        self.assertEqual(history.time_of({"time": now.astimezone().isoformat()}),
                         f"3 {now:%b}, 09:05:01")
        self.assertEqual(history.time_of({"time": then.astimezone().isoformat()}),
                         f"3 {then:%b %Y}, 09:05:01")
        self.assertEqual([history.time_of({"time": t}) for t in (None, "yesterday")],
                         ["", "yesterday"])

    def test_a_long_change_leaves_room_for_the_note(self):
        """As in the owner's log of December 2026: whole fan curves among short changes."""
        note = "Rule ended: On battery: save power"
        rows = [{"action": "set_power_mode", "target": "power_mode", "old": 1, "requested": 2,
                 "status": "applied", "reason": note}, self.ENTRIES[4][0], self.ENTRIES[5][0]]
        win = self.window({})
        table = win.history_page.table
        with patch.object(journal, "tail", return_value=rows):
            win.tabs.setCurrentWidget(win.history_page)
            self.app.processEvents()
        self.assertEqual(table.item(2, 4).text(), note)
        width = [table.columnWidth(c) for c in range(5)]
        whole = [table.sizeHintForColumn(c) for c in range(5)]
        self.assertEqual(sum(width), table.viewport().width())
        self.assertEqual([width[c] >= whole[c] for c in (0, 1, 3)], [True] * 3, (width, whole))
        self.assertGreaterEqual(width[4], min(whole[4], width[2] - 1), (width, whole))

    def test_history_names_the_fan_curves_as_soon_as_it_knows_them(self):
        win = self.window({})
        page = win.history_page
        with patch.object(journal, "tail", return_value=[self.ENTRIES[4][0]]):
            win.tabs.setCurrentWidget(page)
            self.assertIn("1 2 3 4 5 6 7 8 8 8", page.table.item(0, 2).text())
            win.update_details(DETAILS)
            self.assertEqual(page.table.item(0, 2).text(), "Lenovo → Cool")

    def test_history_is_up_to_date_and_survives_a_broken_log(self):
        win = self.window()
        page, entry = win.history_page, {"time": "nonsense", **self.ENTRIES[0][0]}
        with patch.object(journal, "tail", return_value=[entry]) as tail:
            win.show_result("ok", "Quiet mode ✓")                # not open: nothing is read
            tail.assert_not_called()
            win.tabs.setCurrentWidget(page)
            self.assertEqual(page.table.rowCount(), 1)
            tail.return_value = [entry, entry]
            win.show_result("ok", "Balanced mode ✓")
            self.assertEqual(page.table.rowCount(), 2)
            page.filter.setCurrentText("Refused")
            self.assertEqual(page.table.rowCount(), 0)
            page.filter.setCurrentIndex(0)
            tail.side_effect = ValueError("half a line")
            page.reload()
            self.assertEqual(page.table.rowCount(), 2)
            self.assertIn("half a line", page.about.text())


GAMES = [{"key": f"g{i}", "name": name, "source": source, "exes": [f"g{i}.exe"], "logo": None,
          "folder": folder, "launch": ""}
         for i, (name, source, folder) in enumerate([
             ("ELDEN RING", "steam", r"D:\Games\ELDEN RING"), ("Alan Wake 2", "epic", ""),
             ("Assassin's Creed Mirage", "ubisoft", r"D:\AC")])]
LAUNCHERS = [{"key": "riot", "name": "Riot Client", "logo": None},
             {"key": "xbox", "name": "Xbox", "logo": None}]
RULES = [{"id": "aaaaaaaa", "name": "Gaming", "enabled": True, "when": "app", "apps": ["g0.exe"],
          "do": {"power_mode": "performance"}},
         {"id": "bbbbbbbb", "name": "On battery", "enabled": False, "when": "battery", "apps": [],
          "do": {"power_mode": "quiet", "refresh_rate": "lowest"}}]


class TestFocus(WindowBase):
    """While a change runs, the controls are switched off. Qt then passes the focus on as if Tab
    had been pressed: Space would press some other control, and a frame appears around it."""

    DEVICES = {"battery_mode": "conservation", "fn_lock": False, "win_key_lock": False,
               "touchpad_lock": False, "keyboard_backlight": {"level": 0, "max": 2}}

    def active(self, w):
        w.show()
        w.activateWindow()
        self.app.processEvents()
        return w

    def both(self):
        """The window and the tray panel, each while it is the active one."""
        yield self.active(self.window())
        yield self.active(TestPanel.panel(self))

    def test_a_locked_touchpad_is_unlocked_with_the_space_bar(self):
        win, seen = self.active(self.window(devices=self.DEVICES)), []
        win.tabs.setCurrentWidget(win.device_page)
        win.request_lock.connect(lambda k, on: seen.append((k, on)))
        switch = win.device_page.locks["touchpad_lock"]
        QTest.mouseClick(switch, Qt.LeftButton)
        win.set_busy(True)
        self.assertIsNone(win.focusWidget())                     # nothing to press by mistake
        win.update_state({**NOW, "devices": {**self.DEVICES, "touchpad_lock": True}})
        win.set_busy(False)
        self.assertIs(win.focusWidget(), switch)
        QTest.keyClick(switch, Qt.Key_Space)
        self.assertEqual(seen, [("touchpad_lock", True), ("touchpad_lock", False)])

    def test_the_frame_comes_back_only_for_those_who_use_the_keyboard(self):
        for w in self.both():
            for reason, framed in ((Qt.TabFocusReason, True), (Qt.MouseFocusReason, False)):
                with self.subTest(type(w).__name__, framed=framed):
                    button = w.mode_buttons["quiet"]
                    button.setFocus(reason)
                    w.set_busy(True)
                    self.assertFalse([c for c in w.findChildren(QWidget)
                                      if getattr(c, "keyboard", False)])
                    w.set_busy(False)
                    self.assertIs(w.focusWidget(), button)
                    self.assertIs(button.keyboard, framed)
                    button.clearFocus()

    def test_a_place_chosen_meanwhile_is_kept(self):
        for w in self.both():
            with self.subTest(type(w).__name__):
                first, other = w.mode_buttons["quiet"], QLineEdit(w)
                other.show()
                first.setFocus(Qt.TabFocusReason)
                w.set_busy(True)
                other.setFocus(Qt.MouseFocusReason)
                w.set_busy(False)
                self.assertIs(w.focusWidget(), other)

    def test_what_is_hidden_or_gone_by_then_does_not_get_it(self):
        win = self.active(self.window(devices=self.DEVICES))
        win.tabs.setCurrentWidget(win.device_page)
        for leave in (lambda b: win.tabs.setCurrentIndex(0), lambda b: shiboken6.delete(b)):
            switch = win.device_page.locks["fn_lock"]
            switch.setFocus(Qt.TabFocusReason)
            win.set_busy(True)
            leave(switch)
            with patch.object(win.device_page, "allow"):         # it would look for the switch
                win.set_busy(False)
            self.assertIsNot(win.focusWidget(), switch)
            win.tabs.setCurrentWidget(win.device_page)

    def test_a_button_whose_work_is_done(self):
        """After a click nothing else lights up. Those who use the keyboard go on from there."""
        win = self.active(self.window())
        page, discard = win.tuning_page, win.tuning_page.revert_btn
        win.tabs.setCurrentWidget(page)
        page.rows["cpu_spl"].spin.setValue(50)
        QTest.mouseClick(discard, Qt.LeftButton)
        self.assertFalse(discard.isEnabled())                    # nothing left to discard
        self.assertIsNone(win.focusWidget())
        page.rows["cpu_spl"].spin.setValue(50)
        discard.setFocus(Qt.TabFocusReason)
        QTest.keyClick(discard, Qt.Key_Space)
        self.assertFalse(discard.isEnabled())
        self.assertTrue(win.focusWidget().isEnabled())


class TestGamesPage(WindowBase):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def show_games(self, page, found, **data):
        page.update_library({"games": found, "hidden": 1, "launchers": LAUNCHERS, "problems": [],
                             "overlay_auto": True, "overlay_size": "line",
                             "overlay_corner": "top-right", **data})

    def page(self, found=GAMES, **data):
        win = self.window()
        win.update_automation({"rules": RULES, "active": [], "log": []})
        self.show_games(win.games_page, found, **data)
        win.tabs.setCurrentWidget(win.games_page)
        self.app.processEvents()
        return win.games_page

    def logo(self, name="logo.png", color="#12ab34") -> str:
        """A square of this colour on a see-through picture."""
        picture = canvas(100, 100)
        p = QPainter(picture)
        p.fillRect(20, 20, 60, 60, QColor(color))
        p.end()
        self.assertTrue(picture.save(str(self.folder / name)))
        return str(self.folder / name)

    def test_a_game_is_shown_as_its_logo_and_nothing_else(self):
        game = {**GAMES[0], "logo": self.logo()}
        page = self.page([game])
        before = self.look(page.grid)
        for change in ({"name": "Hades"}, {"source": "gog"}, {"exes": []}):    # the last: no profile
            self.show_games(page, [{**game, **change}])
            self.assertEqual(self.look(page.grid), before, change)
        self.show_games(page, [{**game, "logo": self.logo("other.png", "#ab1234")}])
        self.assertNotEqual(self.look(page.grid), before)
        item = page.grid.item(0)                                    # its name is not lost
        self.assertEqual((item.text(), item.toolTip()), ("ELDEN RING", "ELDEN RING (Steam)"))

    def test_only_a_game_without_any_picture_shows_its_initials(self):
        looks = []
        page = self.page([GAMES[0]])
        for name in ("ELDEN RING", "Hades"):
            self.show_games(page, [{**GAMES[0], "name": name}])
            looks.append(self.look(page.grid))
        self.assertNotEqual(*looks)
        for name, letters in (("ELDEN RING", "ER"), ("Hades", "H"), ("7 Days to Die", "7D"),
                              ("Half-Life: Alyx", "HA"), ("!? #", "?"), ("", "?")):
            self.assertEqual(games.initials(name), letters)

    def test_a_logo_that_takes_a_moment(self):
        """Until the icon of a program is there its tile stays empty: no initials flash up."""
        program = self.folder / "game.exe"
        program.write_bytes(b"MZ")
        with patch.object(logos, "QFileIconProvider") as windows:
            page = self.page([])
        windows().icon.return_value = QIcon(self.logo())
        looks = []
        for name in ("ELDEN RING", "Hades"):
            page.logos.forget()
            self.show_games(page, [{**GAMES[0], "name": name, "logo": str(program)}])
            looks.append(self.look(page.grid))
        self.assertEqual(*looks)
        self.assertTrue(wait_until(lambda: self.look(page.grid) != looks[0]))
        drawn = []
        with patch.object(games, "draw_logo", side_effect=lambda *a: drawn.append(a[3])):
            self.app.processEvents()
            drawn.clear()
            page.logos.arrived.emit()                    # what can use it is drawn again
            self.app.processEvents()
        self.assertEqual(sorted(drawn), ["Hades", "Riot Client", "Xbox"])

    def test_the_chosen_game_can_be_seen(self):
        page = self.page()
        looks = [self.look(page.grid)]
        for i in range(2):
            page.grid.setCurrentRow(i)
            looks.append(self.look(page.grid))
        self.assertEqual(len(set(looks)), 3)

    def test_the_details_follow_the_chosen_game(self):
        page = self.page()
        self.assertEqual(page.title.text(), "Pick a game")
        self.assertFalse(any(b.isEnabled() for b in page.buttons.values()))
        page.grid.setCurrentRow(0)
        self.assertEqual((page.title.text(), page.where.text(), page.folder.text()),
                         ("ELDEN RING", "Steam", r"D:\Games\ELDEN RING"))
        self.assertIn("Profile: Gaming (on)", page.profile.text())
        page.set_rules([])
        self.assertIn("Profile: none", page.profile.text())
        page.grid.setCurrentRow(1)
        self.assertFalse(page.buttons["folder"].isEnabled())
        self.assertEqual(page.folder.text(), "")
        self.assertEqual(page.buttons["profile"].text(), "Make a profile")

    def test_a_game_added_by_hand_is_removed_not_hidden(self):
        """“Show hidden” would not bring it back."""
        page = self.page([GAMES[0], {**GAMES[1], "source": "manual"}])
        for row, words, tip in ((0, "Hide", "Show hidden"), (1, "Remove", "Add game")):
            page.grid.setCurrentRow(row)
            self.app.processEvents()
            button = page.buttons["hide"]
            self.assertEqual(button.text(), words)
            self.assertIn(tip, button.toolTip())
            self.assertGreaterEqual(button.width(), button.sizeHint().width())

    def test_the_tiles_share_the_width(self):
        page = self.page([{**GAMES[0], "key": f"k{i}"} for i in range(30)])
        for size, columns in ((window.SIZE, 4), (window.SMALLEST, 3)):
            page.window().resize(size)
            self.app.processEvents()
            places = [page.grid.visualItemRect(page.grid.item(i)) for i in range(30)]
            row = [r for r in places if r.top() == places[0].top()]
            self.assertEqual(len(row), columns, size)
            self.assertFalse(page.grid.horizontalScrollBar().isVisible())
            left, right = row[0].left(), page.grid.viewport().width() - row[-1].right()
            self.assertAlmostEqual(left, right, delta=12, msg=size)
            for place in row:                                  # its light has room
                self.assertGreaterEqual(place.width(), games.FACE + 2 * games.LIGHT)

    def test_nothing_moves_while_nothing_is_new(self):
        """LOQsmith looks for games every five minutes. Whoever reads the list must not notice."""
        found = [{**GAMES[0], "key": f"k{i}"} for i in range(30)]
        page = self.page(found)
        page.grid.setCurrentRow(3)
        page.grid.verticalScrollBar().setValue(300)
        item, button = page.grid.item(3), page.launchers["riot"]
        self.show_games(page, [dict(g) for g in found], launchers=[dict(x) for x in LAUNCHERS])
        self.app.processEvents()
        self.assertEqual(page.grid.verticalScrollBar().value(), 300)
        self.assertIs(page.grid.item(3), item)
        self.assertIs(page.launchers["riot"], button)
        self.show_games(page, found[1:])                             # one game is gone
        self.assertEqual((page.grid.count(), page.selected()["key"]), (29, "k3"))

    def test_the_launchers(self):
        page, asked = self.page(), []
        self.assertEqual([b.accessibleName() for b in page.launchers.values()],
                         ["Open Riot Client", "Open Xbox"])
        with patch.object(library, "open_launcher", side_effect=lambda key, _: asked.append(key)):
            for key, name in (("riot", "Riot Client"), ("xbox", "Xbox")):
                QTest.mouseClick(page.launchers[key], Qt.LeftButton)
                self.assertEqual((asked.pop(), page.message.text()), (key, f"Opening {name}…"))
        self.assertEqual(asked, [])
        with patch.object(library, "open_launcher", side_effect=ValueError("Xbox is gone")):
            page.launchers["xbox"].click()
        self.assertIn("Xbox is gone", page.message.text())
        self.assertTrue(page.message.isVisible())
        self.show_games(page, GAMES, launchers=[LAUNCHERS[0]])
        self.app.processEvents()
        self.assertEqual(list(page.launchers), ["riot"])
        self.assertTrue(page.launchers["riot"].isVisible())
        self.show_games(page, GAMES, launchers=[])
        self.assertFalse(page.launchers_title.isVisible())

    def test_every_launcher_has_room(self):
        """All six, also in the smallest window."""
        six = [{"key": key, "name": name, "logo": None} for key, (name, _) in
               library.LAUNCHERS.items()]
        page = self.page(launchers=six, hidden=2)
        page.window().resize(window.SMALLEST)
        self.app.processEvents()
        self.assertEqual(page.window().size(), window.SMALLEST)
        self.assertEqual(page.width(), page.window().tabs.width())
        shelf = page.grid.parentWidget()
        for button in page.launchers.values():
            self.assertEqual(button.size(), button.sizeHint(), button.accessibleName())
        row = [page.launchers_title, *page.launchers.values(), page.count]
        for one, after in zip(row, row[1:]):
            self.assertLessEqual(one.geometry().right(), after.geometry().left())
        self.assertLess(page.count.geometry().right(), shelf.width())

    def test_a_launcher_is_its_logo(self):
        looks = [self.look(self.page(launchers=[{**LAUNCHERS[0], "logo": logo}]).launchers["riot"])
                 for logo in (None, self.logo(), self.logo("other.png", "#ab1234"))]
        self.assertEqual(len(set(looks)), 3)

    def test_the_overlay_s_size_and_corner(self):
        page, asked = self.page(), []
        page.request_overlay_look.connect(lambda *a: asked.append(a))

        def shown():
            return ([k for k, b in page.overlay_size.buttons.items() if b.isChecked()],
                    page.overlay_corner.currentData())
        self.assertEqual(shown(), (["line"], "top-right"))
        self.assertEqual(list(page.overlay_size.buttons), ["fps", "line", "full"])
        self.show_games(page, GAMES, overlay_size="full", overlay_corner="bottom-left")
        self.assertEqual((shown(), asked), ((["full"], "bottom-left"), []))
        page.overlay_size.buttons["fps"].click()
        page.overlay_corner.setFocus()
        QTest.keyClick(page.overlay_corner, Qt.Key_Up)
        self.assertEqual(asked, [("fps", "bottom-left"), ("fps", "bottom-right")])

    def test_rescan_says_when_it_is_done(self):
        page = self.page([{**GAMES[0], "logo": self.logo()}])
        before = self.look(page.grid)
        page.rescan_btn.click()
        self.assertEqual((page.rescan_btn.isEnabled(), page.message.text()),
                         (False, "Looking for games…"))
        self.logo(color="#ab1234")                              # the launcher has a new picture
        self.show_games(page, page.games)
        self.assertEqual((page.rescan_btn.isEnabled(), page.message.text()),
                         (True, "1 game found."))
        self.assertNotEqual(self.look(page.grid), before)
        page.rescan_btn.click()
        self.show_games(page, page.games, problems=["Steam: no right to read it"])
        self.assertEqual(page.message.text(), "Not read: Steam: no right to read it")

    def test_its_buttons_keep_their_size_in_a_small_window(self):
        page = self.page()
        page.grid.setCurrentRow(0)
        page.window().update_state({**NOW, "conflicts": VANTAGE})
        page.window().resize(window.SMALLEST)
        self.app.processEvents()
        for key, button in {**page.buttons, **page.launchers}.items():
            self.assertEqual(button.height(), button.sizeHint().height(), key)
        self.assertFalse(page.message.isVisible())
        page.buttons["play"].click()                 # no way to start it: the reason is seen
        self.assertTrue(page.message.isVisible() and page.message.text())

    def test_an_empty_list_says_why(self):
        page = self.page()
        self.assertTrue(page.grid.isVisible() and not page.empty.isVisible())
        self.assertEqual((page.count.text(), page.unhide_btn.text()),
                         ("3 games", "Show hidden (1)"))
        self.assertTrue(page.unhide_btn.isVisible())
        page.search.setText("zelda")
        self.assertIn("zelda", page.empty.text())
        self.assertTrue(page.empty.isVisible() and not page.grid.isVisible())
        page.search.setText("")
        page.source.setCurrentIndex(page.source.findData("gog"))
        self.assertIn("GOG", page.empty.text())
        page.source.setCurrentIndex(0)
        self.assertTrue(page.grid.isVisible())
        self.assertLess(page.empty.minimumSizeHint().width(), 320)
        page.update_library({"games": [], "hidden": 0})
        for key, name in library.SOURCES.items():
            self.assertEqual(name in page.empty.text(), key != "manual", name)
        self.assertIn("Add game", page.empty.text())
        self.assertEqual((page.count.text(), page.unhide_btn.isVisible()), ("", False))
        page.update_library({"games": GAMES[:1]})
        page.search.setText("")
        self.assertEqual((page.count.text(), page.grid.count()), ("1 game", 1))


class TestAutomationPage(WindowBase):
    def page(self, found=RULES, mode="performance", **data):
        win = self.window(mode_name=mode)
        win.update_automation({"rules": found, "active": ["aaaaaaaa"],
                               "log": ["22:14  Gaming: Performance"], **data})
        win.tabs.setCurrentWidget(win.automation_page)
        self.app.processEvents()
        return win.automation_page

    def test_a_click_or_the_space_bar_switches_a_rule(self):
        page, seen = self.page(), []
        page.rules_changed.connect(lambda new: seen.append([r["enabled"] for r in new]))
        view = page.table.viewport()
        box = page.table.visualItemRect(page.table.item(1, 0))
        QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, box.center())
        self.assertEqual(seen, [[True, True]])
        page.table.setCurrentCell(0, 0)
        QTest.keyClick(page.table, Qt.Key_Space)
        self.assertEqual(seen[1:], [[False, True]])
        QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier,       # its name only selects it
                         page.table.visualItemRect(page.table.item(1, 1)).center())
        self.assertEqual((len(seen), page.selected_row()), (2, 1))

    def test_whether_a_rule_is_on_can_be_seen(self):
        page = self.page()
        looks = [self.look(page.table)]
        page.update_automation({"rules": [{**r, "enabled": True} for r in RULES],
                                "active": ["aaaaaaaa"]})
        looks.append(self.look(page.table))
        page.update_automation({"rules": RULES, "active": []})
        looks.append(self.look(page.table))
        self.assertEqual(len(set(looks)), 3)

    def test_it_says_what_there_is_to_do(self):
        new = self.window().automation_page                 # before the rules are here
        self.assertTrue(new.empty.isVisibleTo(new) and not new.table.isVisibleTo(new))
        page = self.page([], active=[], log=[])
        self.assertTrue(page.empty.isVisible() and not page.table.isVisible())
        self.assertEqual([k for k, b in page.buttons.items() if b.isEnabled()], ["add"])
        page.update_automation({"rules": RULES, "active": [], "problems": ["Rule 3: no name"]})
        self.assertFalse(page.empty.isVisible())
        self.assertIn("Rule 3: no name", page.problems.text())
        self.assertEqual(page.table.item(1, 3).text(), "Quiet mode, lowest refresh")

    def test_the_editor_has_the_accent_of_its_window(self):
        page = self.page(mode="custom")
        editor = rules.RuleDialog(page, RULES[0], ["g1.exe"], [60, 144])
        self.addCleanup(editor.deleteLater)
        self.assertEqual(controls.accent(editor.name).name(), theme.ACCENTS["custom"])
        self.assertTrue(editor.apps.isEnabled())
        editor.when_buttons["battery"].click()
        self.assertFalse(editor.apps.isEnabled() or editor.pick.isEnabled())
        self.assertFalse(editor.values["fans"].isEnabled())
        editor.checks["fans"].click()
        self.assertTrue(editor.values["fans"].isEnabled())
        self.look(editor)


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class TestWordsFromOutside(WindowBase):
    """The names of games come from the launchers' files, and the reason for a change from any
    program that talks to the service. Qt takes words like these for HTML and loads the picture,
    from another computer if they say so, and Windows would sign in there."""

    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        file = Path(folder.name) / "red.png"
        red = canvas(40, 40)
        red.fill(QColor("#ff0000"))
        self.assertTrue(red.save(str(file)))
        self.words = f'<b>x</b> <img src="{file.as_posix()}" width=40 height=40>'

    def loads_it(self, words) -> bool:
        """What a tip makes of these words: it is a label that has not been told what they are."""
        label = QLabel(words)
        self.addCleanup(label.deleteLater)
        label.resize(label.sizeHint())
        picture = label.grab().toImage()
        return any(picture.pixelColor(x, y).name() == "#ff0000"
                   for x in range(picture.width()) for y in range(picture.height()))

    def filled(self):
        """The window with such words in every place that takes some."""
        win, words = self.window(), self.words
        win.games_page.update_library({
            "games": [{**GAMES[0], "name": words, "folder": words, "exes": [words]}], "hidden": 0,
            "launchers": [], "problems": [words], "overlay_auto": False, "overlay_size": "line",
            "overlay_corner": "top-right"})
        win.games_page.grid.setCurrentRow(0)
        win.update_automation({"rules": [{**RULES[0], "name": words, "apps": [words]}],
                               "active": [], "log": [words]})
        win.show_result("warn", words)
        changes = [{"time": "nonsense", "action": "set_power_mode", "target": words, "old": words,
                    "requested": words, "status": "applied", "reason": words}]
        with patch.object(journal, "tail", return_value=changes):
            for page in self.pages(win).values():
                win.tabs.setCurrentWidget(page)
                self.app.processEvents()
                page.grab()                            # a cut text gets its tip while it is drawn
        return win

    def test_labels_show_them_as_they_are(self):
        self.assertTrue(self.loads_it(self.words))     # or this would prove nothing
        dialog = rules.RuleDialog(rule={**RULES[0], "name": self.words}, apps=[self.words])
        self.addCleanup(dialog.deleteLater)
        for widget in (self.filled(), panel.QuickPanel(), dialog):
            labels = widget.findChildren(QLabel)
            self.assertTrue(labels)
            for label in labels:
                self.assertEqual(label.textFormat(), Qt.PlainText, label.text())

    def test_tips_show_them_as_they_are(self):
        win = self.filled()
        history_, automation = win.history_page.table, win.automation_page.table
        tips = {"game": win.games_page.grid.item(0).toolTip(),
                "folder": win.games_page.folder.toolTip(),
                "rule": automation.item(0, 2).toolTip(),
                **{f"history {c}": history_.item(0, c).toolTip() for c in (1, 2, 4)}}
        for place, tip in tips.items():
            with self.subTest(place=place):
                self.assertFalse(self.loads_it(tip), tip)
                shown = QTextDocument()
                shown.setHtml(tip)
                self.assertIn(self.words, shown.toPlainText())
        for widget in win.findChildren(QWidget):
            self.assertFalse(self.loads_it(widget.toolTip()), widget.toolTip())


class TestNothingHappensByItself(WindowBase):
    """Whatever the app learns, it only shows it. To change something it needs a click or a key."""

    # these change nothing
    LOOKING = {"visibility_changed", "request_scan_games", "request_look_for_games"}

    def states(self):
        """One after the other, so that everything shown changes several times."""
        def turn(*values):
            return lambda i: values[i % len(values)]
        mode, fans = turn(*MODES), turn("lenovo", "cool", None, "max", "custom", "lenovo", "cool")
        battery, rate = turn("normal", "conservation", "rapid", None), turn(144, 60, 120)
        light, yes = turn(0, 2, 1), turn(True, False, None, False, True)
        for i in range(24):
            yield {**NOW, "mode_name": mode(i), "fan_choice": fans(i), "allow_override": yes(i + 1),
                   "conflicts": VANTAGE if i % 5 == 2 else [], "vantage_paused": yes(i),
                   "display": {"hz": rate(i), "rates": [60, 75, 100, 120, 144]} if i % 7 else None,
                   "devices": {"battery_mode": battery(i), "fn_lock": yes(i), "win_key_lock":
                               yes(i + 2), "touchpad_lock": yes(i + 3), "keyboard_backlight":
                               {"level": light(i), "max": 2}},
                   "read_only": "not tested" if i % 11 == 9 else None}

    def test_showing_something_never_asks_for_a_change(self):
        p, win, seen = TestPanel.panel(self), self.window(), []
        for w in (p, win):
            for name, kind in vars(type(w)).items():
                if isinstance(kind, Signal) and name not in self.LOOKING:
                    getattr(w, name).connect(lambda *a, n=name: seen.append((n, *a)))
        for i, state in enumerate(self.states()):
            p.update_state(state)
            win.update_state(state)
            tuning = [{**row, "current": row["allowed"][i % len(row["allowed"])] if row["allowed"]
                       else row["min"] + i % 3} for row in DETAILS["tuning"]]
            levels = [min(8, n + i % 4) for n in DETAILS["fan"]["levels"]]
            win.update_details({**DETAILS, "tuning": tuning,
                                "fan": {**DETAILS["fan"], "levels": levels}})
            data = {"rules": [{**r, "enabled": bool(i % 2)} for r in RULES],
                    "active": ["aaaaaaaa"] if i % 3 else [], "log": [f"{i}"]}
            p.update_automation(data)
            win.update_automation(data)
            win.games_page.update_library({
                "games": GAMES[:i % 4], "launchers": LAUNCHERS[:i % 3], "hidden": i % 2,
                "overlay_auto": bool(i % 2), "overlay_size": [*library.OVERLAY_SIZES][i % 3],
                "overlay_corner": [*library.OVERLAY_CORNERS][i % 4]})
            for busy in (True, False):
                p.set_busy(busy)
                win.set_busy(busy)
            win.tabs.setCurrentIndex(i % win.tabs.count())
            p.setVisible(bool(i % 4))
            self.app.processEvents()
            self.assertEqual(seen, [], state)
        p.update_state(NOW)
        win.update_state(NOW)
        p.mode_buttons["quiet"].click()                             # so this test does listen
        win.mode_buttons["custom"].click()
        self.assertEqual(seen, [("request_mode", "quiet"), ("request_mode", "custom")])


class TestAboveOtherPrograms(unittest.TestCase):
    """The popup and the overlay."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def look(self, widget) -> bytes:
        self.addCleanup(widget.hide)
        return bytes(widget.grab().toImage().constBits())

    def test_they_never_take_a_click_or_the_focus(self):
        for w in (osd.Osd(), overlay.Overlay()):
            for flag in (Qt.WindowTransparentForInput, Qt.WindowDoesNotAcceptFocus,
                         Qt.WindowStaysOnTopHint, Qt.FramelessWindowHint):
                self.assertTrue(w.windowFlags() & flag, (type(w), flag))
            self.assertTrue(w.testAttribute(Qt.WA_ShowWithoutActivating))

    def test_the_popup_shows_the_kind_and_the_mode(self):
        popup, looks = osd.Osd(), []
        for mode in MODES:
            popup.update_state({"mode_name": mode})
            for kind in ("display", "keyboard", "lock", "battery", "game", "rule", "other"):
                popup.show_message(kind, "Refresh rate", "144 Hz")
                looks.append(self.look(popup))
        self.assertEqual(len(set(looks)), len(looks))

    def test_the_popup_has_room_for_long_words(self):
        popup = osd.Osd()
        popup.show_message("display", "Refresh rate", "60 Hz")
        short = popup.width()
        for title, value in (("On battery: save power", "Performance · Light high · 144 Hz +2"),
                             ("A rule with a name of sixty characters, the most that are all.",
                              "Conservation mode"),
                             ("Starting", "Assassin's Creed Valhalla Complete Edition")):
            popup.show_message("rule", title, value)
            self.assertTrue(short < popup.width() <= osd.WIDEST, value)
            for (words, font), whole in zip(popup.lines(), (title, value)):
                self.assertLessEqual(QFontMetricsF(font).horizontalAdvance(words),
                                     popup.text_room() + 1, words)
                self.assertTrue(words == whole or words.endswith("…"))
            self.look(popup)
        popup.show_message("display", "Refresh rate", "60 Hz")
        self.assertEqual(popup.width(), short)

    def test_the_popup_leaves_at_once_without_windows_animations(self):
        popup = osd.Osd()
        for on in (True, False):
            with patch.object(theme, "animations_on", return_value=on):
                popup.show_message("lock", "Windows key", "Locked")
                popup._fade()
                self.assertEqual(popup.isVisible(), on)
        popup.show_message("lock", "Windows key", "Free")      # and comes back fully visible
        self.assertTrue(popup.isVisible() and popup.windowOpacity() == 1)
        popup.hide()

    def test_the_overlay_shows_no_number_that_is_not_measured(self):
        """The firmware's CPU frequency is 4250 MHz at any load, so it is no live clock."""
        for freq in ([4250, 4250], 4250, None):
            rows = overlay.rows_for({"sensors": {"cpu_temp_c": 81, "cpu_freq_mhz": freq}})
            self.assertEqual(rows[0][:2], ("CPU", "81°C"))
        empty = {"power.draw": "[N/A]", "clocks.gr": "[N/A]", "utilization.gpu": "[N/A]"}
        rows = overlay.rows_for({"sensors": {"gpu_temp_c": 50, "nvidia": empty}})
        self.assertEqual([r[:2] for r in rows], [("CPU", "—"), ("GPU", "50°C")])

    def test_the_overlay_can_be_read_above_a_white_page(self):
        below = theme.mix("#ffffff", theme.BG_BOTTOM, overlay.GLASS)
        colors = {theme.TEXT, theme.SOFT} | {overlay.temp_color(t) for t in (50, 80, 95)}
        for mode in MODES:
            colors |= {row[2] for row in overlay.rows_for({
                "mode_name": mode, "fps": {"status": "off", "reason": "not installed"}})}
        for color in colors:
            self.assertGreaterEqual(contrast(color, below), 4.5, color)
        below = theme.mix("#ffffff", overlay.LINE_COLOR, overlay.LINE_GLASS)
        for t in (None, 50, 80, 95):
            for color in {c for _, _, c, _ in self.line(cpu=t, gpu=t, watts=t).pieces()[0]}:
                self.assertGreaterEqual(contrast(color, below), 4.5, (t, color))

    @staticmethod
    def line(fps=144.0, low=98.0, cpu=78, gpu=66, watts=51.8, size="line"):
        box = overlay.Overlay()
        box.set_look(size, "top-right")
        box.update_state({**NOW, "sensors": {"cpu_temp_c": cpu, "gpu_temp_c": gpu,
                                             "nvidia": {"power.draw": watts}},
                          "fps": {"status": "ok", "fps": fps, "low1": low, "frames": []}})
        return box

    def test_the_small_overlay_says(self):
        def said(box):
            return " ".join(words for words, *_ in box.pieces()[0])
        self.assertEqual(said(self.line()), "144 FPS 1% 98 CPU 78° GPU 66° 52 W")
        self.assertEqual(said(self.line(size="fps")), "144 FPS")
        self.assertEqual(said(self.line(None, None, None, None, "[N/A]")),
                         "— FPS 1% — CPU — GPU — — W")
        for nothing in ({}, {"fps": {"status": "off", "reason": "not installed"}}):
            box = self.line()
            box.update_state(nothing)
            self.assertEqual(said(box), "— FPS 1% — CPU — GPU — — W")

    def test_the_small_overlay_is_dark_glass_with_words(self):
        looks = [self.look(self.line(*values)) for values in (
            (), (None,), (144, None), (144, 98, 50), (144, 98, 78, 95))]
        self.assertEqual(len(set(looks)), len(looks))
        seen = self.line().grab().toImage()
        glass = seen.pixelColor(3, seen.height() // 2)
        self.assertEqual((glass.name(), round(glass.alphaF(), 2)),
                         (overlay.LINE_COLOR, overlay.LINE_GLASS))

    def test_the_small_overlay_stands_still(self):
        """It would catch the eye if a word moved whenever a number gets longer or shorter."""
        def words(box):
            pieces, width = box.pieces()
            self.assertEqual(box.width(), width)
            ends = [x + QFontMetricsF(font).horizontalAdvance(w)         # of what is in front of
                    for w, font, _, x in (pieces[0], pieces[-1])]        # “FPS” and “W”
            return width, [round(x, 3) for x in ends] + [
                (w, x) for w, _, _, x in pieces if w in ("FPS", "1%", "CPU", "GPU")]
        for size in ("line", "fps"):
            still = words(self.line(size=size))
            for values in ((9.0, 7.0, 41, 38, 3.2), (238.0, 151.0, 95, 87, 64.9),
                           (None, None, None, None, None)):
                self.assertEqual(words(self.line(*values, size=size)), still, values)
            for _, font, _, _ in self.line(size=size).pieces()[0]:     # a 1 is as wide as an 8
                self.assertEqual(font.featureValue(QFont.Tag("tnum")), 1)
        at, last = 0, None                      # and even an unlikely number has its room
        for w, font, _, x in self.line(1250.0, 1010.0, 101, 100, 120.0).pieces()[0]:
            self.assertGreater(x, at, (last, w))
            at, last = x + QFontMetricsF(font).horizontalAdvance(w), w

    def test_the_overlay_draws_every_state(self):
        box, looks = overlay.Overlay(), []
        box.set_look("full", "top-left")
        frames = [7.0 + (i % 9) for i in range(120)]
        for st in ({}, NOW, {**NOW, "mode_name": "quiet"},
                   {**NOW, "fps": {"status": "waiting"}},
                   {**NOW, "fps": {"status": "off", "reason": "PresentMon is not installed, "
                                                              "run the setup program again"}},
                   {**NOW, "fps": {"status": "ok", "fps": 143.6, "low1": 98.2, "frames": frames}},
                   {**NOW, "fps": {"status": "ok", "fps": 143.6, "low1": 98.2,
                                   "frames": frames[:-1] + [90.0]}}):
            box.update_state(st)
            looks.append(self.look(box))
        self.assertEqual(len(set(looks)), len(looks))
        self.assertEqual(box.width(), overlay.WIDTH)
        for size in ("line", "fps"):
            box.set_look(size, "top-left")
            self.assertNotIn(self.look(box), looks)
            looks.append(self.look(box))

    def test_the_overlay_stays_out_of_the_way(self):
        box, sizes = overlay.Overlay(), {}
        self.assertEqual((box.shape, box.corner), ("line", "top-right"))
        box.update_state({**NOW, "fps": {"status": "ok", "fps": 60, "low1": 50,
                                         "frames": [16.7] * 50}})
        area = self.app.primaryScreen().availableGeometry()
        box.show_overlay()
        self.addCleanup(box.hide)
        for size in library.OVERLAY_SIZES:
            for corner in library.OVERLAY_CORNERS:
                box.set_look(size, corner)                        # moves at once, while it shows
                self.assertTrue(area.contains(box.geometry()), corner)
                for near, far, gap in ((corner.endswith("left"), corner.endswith("right"),
                                        (box.x() - area.x(), area.right() - box.geometry().right())),
                                       (corner.startswith("top"), corner.startswith("bottom"),
                                        (box.y() - area.y(),
                                         area.bottom() - box.geometry().bottom()))):
                    self.assertEqual((gap[0] <= 7, gap[1] <= 7), (near, far), (size, corner))
            sizes[size] = box.width(), box.height()
        self.assertLessEqual(sizes["full"][0], 260)
        self.assertLessEqual(sizes["full"][1], 220)
        self.assertLessEqual(max(sizes["line"][1], sizes["fps"][1]), 24)
        self.assertLess(sizes["fps"][0], sizes["line"][0] / 3)


if __name__ == "__main__":
    unittest.main()
