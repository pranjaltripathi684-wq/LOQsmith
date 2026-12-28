# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""The full LOQsmith window: the side menu, the header with the power modes, and the Dashboard.

The other pages have files of their own: pages.py (Tuning, Fans, Device), games.py, rules.py
(Automation) and history.py. The window hands them the state and passes their requests on.
"""
import time

from PySide6.QtCore import QRect, QSize, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QGuiApplication, QLinearGradient, QPainter
from PySide6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QStackedWidget, QVBoxLayout,
                               QWidget)

from .. import __version__
from . import controls, theme
from .games import GamesPage
from .history import HistoryPage
from .hologram import Hologram, number
from .icons import mode_icon
from .pages import DevicePage, FansPage, TuningPage
from .panel import MODES, Banner
from .rules import AutomationPage
from .widgets import LineChart

PAGES = [("dashboard", "Dashboard"), ("games", "Games"), ("tuning", "Tuning"), ("fans", "Fans"),
         ("device", "Device"), ("automation", "Automation"), ("history", "History")]
SIZE, SMALLEST, SIDE = QSize(1120, 740), QSize(960, 560), 188
CHECKED = "Every change is checked against the firmware's limits, read back and logged."
FANS_FOLLOW = {"lenovo": "Fans follow Lenovo's curve for Custom mode",
               "cool": "Fans follow the Cool curve", "max": "Fans run at full speed",
               "custom": "Fans follow your own curve"}


def first_size(area: QRect) -> QSize:
    """As planned if the screen has room for it and for Windows' own frame around it."""
    return SIZE.boundedTo(QSize(area.width() - 40, area.height() - 48))


def fans_follow(st: dict) -> str:
    if st.get("mode_name") == "custom":
        return FANS_FOLLOW.get(st.get("fan_choice"), "")
    return "Fans follow Lenovo's curve for this mode" if st.get("mode_name") else ""


class StatusLine(controls.Short):
    """What the last change did, for 15 seconds; after that the standing note again."""

    def __init__(self, note: str):
        super().__init__(font=theme.body(12))
        self._timer = QTimer(self, singleShot=True)
        self._timer.timeout.connect(self._rest)
        self.set_note(note)

    def set_note(self, note: str) -> None:
        self.note = note
        if not self._timer.isActive():
            self._rest()

    def tell(self, words: str, level: str, ms: int = 15000) -> None:
        self._show(words, theme.LEVELS.get(level, theme.SOFT))
        self._timer.start(ms)

    def _rest(self) -> None:
        self._show(self.note, theme.DIM)

    def _show(self, words: str, color: str) -> None:
        self.color = QColor(color)
        self.setText(words)
        self.update()


class MainWindow(QWidget):
    request_mode = Signal(str)
    request_features = Signal(dict)
    request_tuning_preset = Signal(str)
    request_fan_curve = Signal(list)
    request_verify_fans = Signal()
    request_restore = Signal()
    override_changed = Signal(bool)
    request_pause_vantage = Signal()
    request_resume_vantage = Signal()
    request_battery_mode = Signal(str)
    request_lock = Signal(str, bool)
    request_backlight = Signal(int)
    request_refresh = Signal(int)
    request_rules = Signal(list)
    request_scan_games = Signal()
    request_look_for_games = Signal()
    request_add_game = Signal(str, str)
    request_hide_game = Signal(str)
    request_unhide_games = Signal()
    request_overlay_auto = Signal(bool)
    request_overlay_look = Signal(str, str)
    game_launched = Signal(str)
    visibility_changed = Signal(bool)

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"LOQsmith {__version__}")
        self.setWindowIcon(mode_icon("balanced"))
        self.clock = time.monotonic              # keeps counting while the laptop sleeps
        self.history: dict[str, list] = {"cpu": [], "gpu": [], "gpu_w": []}
        self.details: dict = {}
        self.read_only: str | None = None        # why changes are off (laptop not tested)
        self.busy = False
        self._focus = controls.KeptFocus(self)
        self._mode_title = "Connecting"          # until the first answer from the service
        size = first_size(QGuiApplication.primaryScreen().availableGeometry())
        self.setMinimumSize(SMALLEST.boundedTo(size))
        self.resize(size)

        self._make_pages()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self._make_side())
        right = QVBoxLayout()
        right.setContentsMargins(20, 10, 14, 6)
        right.setSpacing(4)
        lay.addLayout(right, 1)
        right.addLayout(self._make_header())
        self.banner = Banner(wide=True)
        self.banner.pause_btn.clicked.connect(self.request_pause_vantage)
        self.banner.override.toggled.connect(self.override_changed)
        frame = QHBoxLayout()
        frame.setContentsMargins(3, 0, 6, 0)
        frame.addWidget(self.banner)
        right.addLayout(frame)
        right.addWidget(self.tabs, 1)
        self.status = StatusLine(CHECKED)
        self.status.setContentsMargins(3, 0, 0, 0)
        right.addWidget(self.status)
        self.tabs.currentChanged.connect(self._page_changed)
        controls.dress(self, None)
        self._page_changed(0)

    # ---- parts -------------------------------------------------------------------------

    def _make_pages(self) -> None:
        self.dashboard = self._make_dashboard()
        self.games_page, self.tuning_page = GamesPage(), TuningPage()
        self.fans_page, self.device_page = FansPage(), DevicePage()
        self.automation_page, self.history_page = AutomationPage(), HistoryPage()
        for signal, target in (
                (self.games_page.request_scan, self.request_scan_games),
                (self.games_page.request_look, self.request_look_for_games),
                (self.games_page.request_add, self.request_add_game),
                (self.games_page.request_hide, self.request_hide_game),
                (self.games_page.request_unhide, self.request_unhide_games),
                (self.games_page.request_overlay_auto, self.request_overlay_auto),
                (self.games_page.request_overlay_look, self.request_overlay_look),
                (self.games_page.launched, self.game_launched),
                (self.tuning_page.request_features, self.request_features),
                (self.tuning_page.request_preset, self.request_tuning_preset),
                (self.fans_page.request_curve, self.request_fan_curve),
                (self.fans_page.request_verify, self.request_verify_fans),
                (self.device_page.request_battery_mode, self.request_battery_mode),
                (self.device_page.request_lock, self.request_lock),
                (self.device_page.request_backlight, self.request_backlight),
                (self.device_page.request_refresh, self.request_refresh),
                (self.automation_page.rules_changed, self.request_rules),
                (self.automation_page.rules_updated, self.games_page.set_rules),
                (self.history_page.request_restore, self.request_restore)):
            signal.connect(target)
        self.games_page.profiles = self.automation_page
        self.tabs = QStackedWidget()
        for page in (self.dashboard, self.games_page, self.tuning_page, self.fans_page,
                     self.device_page, self.automation_page, self.history_page):
            self.tabs.addWidget(page)

    def _make_side(self) -> QWidget:
        side = QWidget(objectName="clear")
        side.setFixedWidth(SIDE)
        lay = QVBoxLayout(side)
        lay.setContentsMargins(0, 18, 1, 12)
        lay.setSpacing(0)

        def add(widget, left=18, right=16, above=0):
            row = QHBoxLayout()
            row.setContentsMargins(left, above, right, 0)
            row.addWidget(widget)
            lay.addLayout(row)
        logo = QHBoxLayout()
        logo.setContentsMargins(18, 0, 0, 0)
        logo.addWidget(controls.Logo(21))
        logo.addStretch()
        lay.addLayout(logo)
        line = QFrame(objectName="line")
        line.setFixedHeight(1)
        add(line, above=12)
        lay.addSpacing(12)
        self.menu: dict[str, controls.MenuButton] = {}
        for i, (icon, name) in enumerate(PAGES):
            b = controls.MenuButton(icon, name)
            b.clicked.connect(lambda _=False, n=i: self.tabs.setCurrentIndex(n))
            self.menu[name] = b
            lay.addWidget(b)
        lay.addStretch()
        # the automatic rules that are active now, on every page
        self.rules_line = controls.Short(font=theme.font(13, 400), color=theme.SOFT, icon="rule")
        self.rules_line.hide()
        add(self.rules_line)
        self.paused = QWidget(objectName="clear")
        row = QVBoxLayout(self.paused)
        row.setContentsMargins(18 - controls.Link.ROOM, 6, 0, 0)
        row.setSpacing(0)
        words = controls.label("Lenovo Vantage is paused", "dim")
        words.setContentsMargins(controls.Link.ROOM, 0, 0, 0)
        row.addWidget(words)
        self.resume_btn = controls.Link(
            "Resume it", "LOQsmith paused it so that it can't change your settings. Its updates "
                         "and warranty pages work again once it is resumed.")
        self.resume_btn.clicked.connect(self.request_resume_vantage)
        link = QHBoxLayout()
        link.setContentsMargins(0, 0, 0, 0)
        link.addWidget(self.resume_btn)
        link.addStretch()
        row.addLayout(link)
        self.paused.hide()
        lay.addWidget(self.paused)
        add(controls.label(f"Version {__version__}", "dim"), above=6)
        return side

    def _make_header(self) -> QHBoxLayout:
        head = QHBoxLayout()
        head.setSpacing(0)
        self.plate = controls.TitlePlate()
        head.addWidget(self.plate, 1)
        self.mode_group = QButtonGroup(self)
        self.mode_buttons: dict[str, controls.ModeButton] = {}
        for key, name in MODES:
            b = controls.ModeButton(key, name)
            b.clicked.connect(lambda _=False, k=key: self.request_mode.emit(k))
            self.mode_group.addButton(b)
            self.mode_buttons[key] = b
            head.addWidget(b)
        return head

    def _make_dashboard(self) -> QWidget:
        page = QWidget(objectName="page")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(3, 0, 6, 0)
        lay.setSpacing(4)
        self.fan_line = controls.label("", "dim")
        self.fan_line.setContentsMargins(19, 0, 0, 0)
        lay.addWidget(self.fan_line)
        self.hologram = Hologram()
        lay.addWidget(self.hologram, 1)
        self.charts = {"cpu": LineChart("CPU", "°", 30, 100, (40, 70, 100)),
                       "gpu": LineChart("GPU", "°", 30, 100, (40, 70, 100)),
                       "gpu_w": LineChart("GPU power", " W", 0, 65, (0, 30, 60))}
        row = QHBoxLayout()
        row.setSpacing(12)
        for chart in self.charts.values():
            row.addWidget(chart, 1)
        lay.addLayout(row)
        return page

    def paintEvent(self, _e):  # noqa: N802
        p = QPainter(self)
        shade = QLinearGradient(0, 0, 0, self.height())
        shade.setColorAt(0, QColor(theme.BG_TOP))
        shade.setColorAt(1, QColor(theme.BG_BOTTOM))
        p.fillRect(self.rect(), shade)
        p.fillRect(QRect(0, 0, SIDE, self.height()), QColor(theme.SIDE))
        p.fillRect(QRect(SIDE - 1, 0, 1, self.height()), QColor(theme.LINE_SOFT))
        p.end()

    # ---- pages -------------------------------------------------------------------------

    @Slot(int)
    def _page_changed(self, index: int) -> None:
        self.menu[PAGES[index][1]].setChecked(True)
        self._show_title()
        if self.tabs.currentWidget() is self.history_page:
            self.history_page.reload()

    def _show_title(self) -> None:
        index = self.tabs.currentIndex()
        self.plate.set_title(PAGES[index][1] if index else self._mode_title)

    # ---- updates from the backend ------------------------------------------------------

    @Slot(dict)
    def update_state(self, st: dict) -> None:
        name = st.get("mode_name")
        if controls.dress(self, name):
            self.setWindowIcon(mode_icon(name))
        self._mode_title = dict(MODES).get(name) or str(name or "Connecting").capitalize()
        self._show_title()
        controls.choose(self.mode_group, self.mode_buttons, name)
        self.fan_line.setText(fans_follow(st))
        self.hologram.update_state(st)
        self._update_charts(st.get("sensors") or {})
        self.fans_page.update_state(st)
        self.device_page.update_state(st)
        self.automation_page.set_rates((st.get("display") or {}).get("rates"))
        self.banner.update_state(st)
        self.paused.setVisible(bool(st.get("vantage_paused")) and not st.get("conflicts"))
        if self.read_only != st.get("read_only"):
            self.read_only = st.get("read_only")
            self.status.set_note("On this laptop LOQsmith only reads." if self.read_only
                                 else CHECKED)
            self._allow()

    def _update_charts(self, sensors: dict) -> None:
        nvidia, now = sensors.get("nvidia") or {}, self.clock()
        for key, value in (("cpu", sensors.get("cpu_temp_c")), ("gpu", sensors.get("gpu_temp_c")),
                           ("gpu_w", nvidia.get("power.draw"))):
            self.history[key] = [(t, v) for t, v in self.history[key]
                                 if now - t <= LineChart.SPAN] + [(now, number(value))]
            self.charts[key].set_points(
                self.history[key], now, nvidia.get("power.limit") if key == "gpu_w" else None)

    @Slot(dict)
    def update_details(self, d: dict) -> None:
        self.details = d
        self.tuning_page.update_details(d)
        self.fans_page.update_details(d)
        self.history_page.set_curves(self.fans_page.curves)

    @Slot(dict)
    def update_automation(self, data: dict) -> None:
        self.automation_page.update_automation(data)
        active = set(data.get("active") or [])
        names = [r["name"] for r in data.get("rules") or [] if r["id"] in active]
        self.rules_line.setText(", ".join(names))
        self.rules_line.setVisible(bool(names))

    @Slot(str, str)
    def show_result(self, level: str, message: str) -> None:
        self.status.tell(message, level)
        if self.tabs.currentWidget() is self.history_page:
            self.history_page.reload()

    @Slot(bool)
    def set_busy(self, busy: bool) -> None:
        self.busy = busy
        self._focus.switch(busy, self._allow)

    def _allow(self) -> None:
        """Switch off what can't be used: everything that writes a Lenovo setting while a
        change is running, and always on a laptop LOQsmith was not tested on (the service
        would refuse it anyway)."""
        for b in self.mode_buttons.values():
            b.setEnabled(not self.busy and not self.read_only)
        for b in (self.banner.pause_btn, self.resume_btn):
            b.setEnabled(not self.busy)
        for page in (self.tuning_page, self.fans_page, self.device_page, self.history_page):
            page.allow(self.busy, bool(self.read_only))

    # ---- window behaviour --------------------------------------------------------------

    def showEvent(self, e):  # noqa: N802
        theme.dress_title_bar(self)
        self.visibility_changed.emit(True)
        super().showEvent(e)

    def closeEvent(self, e):  # noqa: N802
        # closing the window keeps LOQsmith running in the tray
        e.ignore()
        self.hide()
        self.visibility_changed.emit(False)
