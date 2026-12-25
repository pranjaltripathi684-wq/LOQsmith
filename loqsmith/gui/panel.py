# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Quick panel shown when the tray icon is clicked."""
import sys
import time

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QGuiApplication, QLinearGradient, QPainter
from PySide6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QScrollArea, QVBoxLayout,
                               QWidget)

from . import controls, theme
from .hologram import Hologram, number

MODES = [("quiet", "Quiet"), ("balanced", "Balanced"), ("performance", "Performance"),
         ("custom", "Custom")]
FANS = [("lenovo", "Lenovo"), ("cool", "Cool"), ("max", "Max")]
BATTERY = [("normal", "Normal"), ("conservation", "Conserve"), ("rapid", "Rapid")]
TIPS = {"lenovo": "Lenovo's own fan curve",
        "cool": "Faster fans than Lenovo's. This switches to Custom, the only mode with a fan "
                "curve of its own.",
        "max": "All fans at full speed. This switches to Custom, the only mode with a fan curve "
               "of its own.",
        "normal": "Charges to 100%",
        "conservation": "Stops charging at about 80%, which makes the battery last more years",
        "rapid": "Charges as fast as possible, which wears the battery more"}
PANEL_WIDTH = 400
FRAME = 1                  # the panel's 1 px border, kept outside the scrolling area
SIDE = 12                  # empty space left and right; buttons keep 6 px more for their light
PICTURE, SMALLEST_PICTURE = 252, 176       # height of the see-through laptop


def friendly_conflicts(conflicts: list[str]) -> str:
    """Turn Windows service names into the product names people recognise."""
    names = []
    for c in conflicts:
        low = c.lower()
        name = ("Lenovo Vantage" if "vantage" in low or "imcontroller" in low
                or "system interface foundation" in low
                else "Legion Space" if "legion" in low else c.split(" (")[0])
        if name not in names:
            names.append(name)
    return " and ".join(names)


def battery_words(battery: dict | None, mode: str | None) -> str:
    """What the battery's ring does not say, e.g. "Stops at about 80%, health 97%"."""
    b, words = battery or {}, []
    if mode == "conservation":
        words.append("stops at about 80%")
    health, cycles = number(b.get("health_percent")), number(b.get("cycles"))
    if health:
        words.append(f"health {health:.0f}%")
    if cycles:
        words.append(f"{cycles:.0f} cycles")
    line = ", ".join(words)
    return line[:1].upper() + line[1:]


class Banner(QFrame):
    """Shown while changes are refused: Lenovo's own app is in the way, or LOQsmith was
    never tested on this laptop. wide: the buttons stand beside the text, not below it."""

    def __init__(self, wide: bool = False):
        super().__init__(objectName="banner")
        lay = QHBoxLayout(self) if wide else QVBoxLayout(self)
        lay.setContentsMargins(12, 4 if wide else 9, 8, 4)
        lay.setSpacing(2)
        self.words = controls.label("", wrap=True)
        lay.addWidget(self.words, 1)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        self.pause_btn = controls.Button(
            "Pause Vantage", own=theme.WARN,
            tip="Stops Lenovo Vantage's background services until you resume them. Nothing is "
                "uninstalled, and every step is logged.")
        self.override = controls.Check(
            "Allow changes anyway", tip="Write even while Vantage runs. It may undo your changes.")
        row.addWidget(self.pause_btn)
        row.addWidget(self.override)
        row.addStretch()
        lay.addLayout(row)
        self.hide()

    def update_state(self, st: dict) -> None:
        read_only, conflicts = st.get("read_only"), st.get("conflicts") or []
        for w in (self.pause_btn, self.override):          # neither would help there
            w.setVisible(not read_only)
        if read_only:
            self.words.setText(read_only)
        elif conflicts:
            self.words.setText(f"{friendly_conflicts(conflicts)} is running and controls the "
                               "same settings, so changes are refused.")
            self.override.blockSignals(True)
            self.override.setChecked(bool(st.get("allow_override")))
            self.override.blockSignals(False)
        self.setVisible(bool(read_only or conflicts))


class _Glass(QWidget):
    """The panel's rounded body."""

    def paintEvent(self, _e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        shade = QLinearGradient(0, 0, 0, self.height())
        shade.setColorAt(0, theme.col(theme.BG_BOTTOM))
        shade.setColorAt(0.45, theme.col(theme.BG_TOP))
        shade.setColorAt(1, theme.col(theme.BG_BOTTOM))
        p.setBrush(shade)
        p.setPen(theme.pen(theme.LINE))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 14, 14)
        p.end()


class QuickPanel(QWidget):
    request_mode = Signal(str)
    request_fans = Signal(str)
    request_restore = Signal()
    override_changed = Signal(bool)
    request_pause_vantage = Signal()
    request_resume_vantage = Signal()
    request_battery_mode = Signal(str)
    request_refresh = Signal(int)
    open_full = Signal()
    visibility_changed = Signal(bool)

    def __init__(self):
        # A Tool window, not Qt.Popup: on Windows a popup opened from a tray click is
        # closed straight away by that same click. We hide on deactivation instead.
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self._shown_at = 0.0
        self.read_only: str | None = None      # why changes are off (laptop not tested)
        self._focus = controls.KeptFocus(self)
        self.last_auto_hide = 0.0
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedWidth(PANEL_WIDTH)
        self._anchor: QRect | None = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        # rounded frame > scroll area > content. The panel is sized to its content (see
        # fit); the scroll area only comes into play on a screen too short to show it all.
        self.body = _Glass()
        outer.addWidget(self.body)
        frame = QVBoxLayout(self.body)
        frame.setContentsMargins(FRAME, FRAME, FRAME, FRAME)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        frame.addWidget(self.scroll)
        self.content = QWidget(objectName="content")
        self.scroll.setWidget(self.content)
        lay = QVBoxLayout(self.content)
        lay.setContentsMargins(SIDE - FRAME, 12 - FRAME, SIDE - FRAME, 12 - FRAME)
        lay.setSpacing(4)

        head = QHBoxLayout()
        head.setContentsMargins(6, 0, 6, 0)
        head.addWidget(controls.Logo(22))
        head.addSpacing(20)
        # the automatic rules that are active now
        self.rules_line = controls.Short(font=theme.font(15, 400), color=theme.SOFT, icon="rule")
        self.rules_line.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.rules_line.hide()
        head.addWidget(self.rules_line, 1)
        head.addStretch()
        lay.addLayout(head)
        line = QFrame(objectName="line")
        line.setFixedHeight(1)
        ruler = QHBoxLayout()
        ruler.setContentsMargins(6, 4, 6, 0)
        ruler.addWidget(line)
        lay.addLayout(ruler)

        self.banner = Banner()     # Lenovo's own app in the way, or an untested laptop
        self.banner.pause_btn.clicked.connect(self.request_pause_vantage)
        self.banner.override.toggled.connect(self.override_changed)
        lay.addWidget(self.banner)
        self.hologram = Hologram()
        self.hologram.setFixedHeight(PICTURE)
        lay.addWidget(self.hologram)

        self.mode_group = QButtonGroup(self)
        self.mode_buttons = {}
        row = QHBoxLayout()
        row.setSpacing(0)
        for key, text in MODES:
            b = controls.ModeButton(key, text, tile=True)
            b.clicked.connect(lambda _=False, k=key: self.request_mode.emit(k))
            self.mode_group.addButton(b)
            self.mode_buttons[key] = b
            row.addWidget(b)
        lay.addLayout(row)

        self.fans = controls.Segments(FANS)
        self.fans.chosen.connect(lambda key: self.request_fans.emit(key))
        self.fan_buttons = self.fans.buttons
        lay.addWidget(self._make_row("Fans", self.fans))
        self.battery = controls.Segments(BATTERY)
        self.battery.chosen.connect(lambda key: self.request_battery_mode.emit(key))
        self.battery_buttons = self.battery.buttons
        self.battery_hint = controls.label("", "dim", wrap=True)
        self.battery_box = self._make_row("Battery", self.battery, self.battery_hint)
        self.battery_box.hide()
        lay.addWidget(self.battery_box)
        for key, b in [*self.fan_buttons.items(), *self.battery_buttons.items()]:
            b.setToolTip(TIPS[key])
        self.screen_rates = controls.Segments()        # lowest and highest, set in update
        self.screen_rates.chosen.connect(lambda hz: self.request_refresh.emit(hz))
        self.screen_box = self._make_row("Screen", self.screen_rates)
        self.screen_box.hide()
        lay.addWidget(self.screen_box)

        self.paused_row = QWidget(objectName="clear")  # Vantage paused by LOQsmith
        row = QHBoxLayout(self.paused_row)
        row.setContentsMargins(6, 0, 6, 0)
        row.setSpacing(0)
        row.addWidget(controls.label("Lenovo Vantage is paused by LOQsmith.", "dim"))
        self.resume_btn = controls.Link("Resume it")
        self.resume_btn.clicked.connect(self.request_resume_vantage)
        row.addWidget(self.resume_btn)
        row.addStretch()
        self.paused_row.hide()
        lay.addWidget(self.paused_row)

        self.status = controls.label("", wrap=True)
        self.status.setTextFormat(Qt.PlainText)
        self.status.setContentsMargins(6, 2, 6, 2)
        self.status.hide()
        lay.addWidget(self.status)
        foot = QHBoxLayout()
        foot.setSpacing(0)
        self.restore_btn = controls.Button(
            "Restore all", tip="Put back your original mode, limits and Lenovo's fan curve")
        self.restore_btn.clicked.connect(self.request_restore)
        self.full_btn = controls.Button("Open LOQsmith", main=True)
        self.full_btn.clicked.connect(self.open_full)
        foot.addWidget(self.restore_btn, 1)
        foot.addWidget(self.full_btn, 1)
        lay.addLayout(foot)
        controls.dress(self, None)

    @staticmethod
    def _make_row(name: str, choices: QWidget, hint: QWidget | None = None) -> QWidget:
        box = QWidget(objectName="clear")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(6, 0, 3, 0)
        lay.setSpacing(2)
        row = QHBoxLayout()
        row.setSpacing(0)
        words = controls.label(name, "name")
        words.setFixedWidth(78)
        row.addWidget(words)
        row.addWidget(choices, 1)
        lay.addLayout(row)
        if hint:
            hint.setContentsMargins(82, 0, 0, 2)
            lay.addWidget(hint)
        return box

    @property
    def screen_buttons(self) -> list:
        return list(self.screen_rates.buttons.values())

    # ---- state -----------------------------------------------------------------

    @Slot(dict)
    def update_state(self, st: dict) -> None:
        name = st.get("mode_name")
        controls.dress(self, name)
        self.hologram.update_state(st)
        controls.choose(self.mode_group, self.mode_buttons, name)
        # outside Custom mode Lenovo's mode curve is active, whatever the table says
        self.fans.choose(st.get("fan_choice") if name == "custom" else "lenovo")
        was, self.read_only = self.read_only, st.get("read_only")
        self.banner.update_state(st)
        self.paused_row.setVisible(bool(st.get("vantage_paused")) and not st.get("conflicts"))
        self._update_battery(st)
        self._update_screen(st.get("display"))
        if self.read_only or was:
            self.set_busy(False)
        self.fit()

    def _update_battery(self, st: dict) -> None:
        mode = (st.get("devices") or {}).get("battery_mode")
        self.battery_box.setVisible(mode is not None)
        self.battery.choose(mode)
        self.battery_hint.setText(battery_words(st.get("battery"), mode))
        self.battery_hint.setVisible(bool(self.battery_hint.text()))

    def _update_screen(self, d: dict | None) -> None:
        rates = (d or {}).get("rates") or []
        self.screen_box.setVisible(len(rates) >= 2)
        if len(rates) >= 2:
            self.screen_rates.set_options((hz, f"{hz} Hz") for hz in (rates[0], rates[-1]))
            self.screen_rates.choose(d.get("hz"))      # a rate in between: neither button

    @Slot(str, str)
    def show_result(self, level: str, message: str) -> None:
        self.status.setText(message)
        self.status.setStyleSheet(f"color: {theme.LEVELS.get(level, theme.SOFT)}")
        self.status.setVisible(bool(message))
        self.fit()

    @Slot(bool)
    def set_busy(self, busy: bool) -> None:
        self._focus.switch(busy, lambda: self._allow(busy))

    def _allow(self, busy: bool) -> None:
        for b in [*self.mode_buttons.values(), *self.fan_buttons.values(), self.restore_btn,
                  self.banner.pause_btn, *self.battery_buttons.values()]:
            b.setEnabled(not busy and not self.read_only)
        # the refresh rate is a Windows setting, and Vantage can always be resumed
        for b in [self.resume_btn, *self.screen_buttons]:
            b.setEnabled(not busy)

    @Slot(dict)
    def update_automation(self, data: dict) -> None:
        active = set(data.get("active") or [])
        names = [r["name"] for r in data.get("rules") or [] if r["id"] in active]
        self.rules_line.setText(", ".join(names))
        self.rules_line.setVisible(bool(names))
        self.fit()

    # ---- placement ---------------------------------------------------------------

    def available_area(self) -> QRect:
        """Free desktop space (without the taskbar) on the screen the panel opens on."""
        anchor = self._anchor
        screen = QGuiApplication.screenAt(anchor.center()) if anchor and anchor.isValid() else None
        screen = screen or QGuiApplication.primaryScreen()
        return screen.availableGeometry()

    def content_height(self) -> int:
        """Height the content needs at the panel's width, wrapped text included."""
        lay = self.content.layout()
        for row in (self.banner, self.battery_box, self.screen_box, self.paused_row):
            row.updateGeometry()       # else Qt answers with their old height until its next round
        lay.activate()
        width = PANEL_WIDTH - 2 * FRAME
        need = (lay.totalHeightForWidth(width) if lay.hasHeightForWidth()
                else lay.totalSizeHint().height())
        return max(need, lay.totalMinimumSize().height())

    def fit(self) -> None:
        """Size the panel to its content.

        Never adjustSize(): for a window Qt caps that at 2/3 of the screen height and the
        layout then squeezes rows into each other. If the screen really is too short for
        everything, the laptop's picture gets smaller first; then the panel scrolls.
        """
        room = self.available_area().height() - 16
        self.hologram.setFixedHeight(PICTURE)
        need = self.content_height() + 2 * FRAME
        if need > room:
            self.hologram.setFixedHeight(max(SMALLEST_PICTURE, PICTURE - (need - room)))
            need = self.content_height() + 2 * FRAME
        fits = need <= room
        # No scroll bar at all when everything fits: with one showing, the text is a little
        # narrower, wraps taller and would keep the scroll bar from ever going away.
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff if fits
                                               else Qt.ScrollBarAsNeeded)
        h = need if fits else room
        if self.minimumHeight() != h or self.maximumHeight() != h:
            self.setFixedHeight(h)
        if self.isVisible():
            self._place()

    def _place(self) -> None:
        anchor, area = self._anchor, self.available_area()
        w, h = self.width(), self.height()
        if anchor and anchor.isValid():
            x = anchor.center().x() - w // 2
            y = anchor.top() - h - 8 if anchor.top() - h - 8 > area.top() else anchor.bottom() + 8
        else:
            x, y = area.right() - w - 12, area.bottom() - h - 12
        x = max(area.left() + 8, min(x, area.right() - w - 8))
        y = max(area.top() + 8, min(y, area.bottom() - h - 8))
        if self.pos() != QPoint(x, y):
            self.move(QPoint(x, y))

    def show_near(self, anchor: QRect | None) -> None:
        self._anchor = anchor
        self.fit()
        self._place()
        self._shown_at = time.monotonic()
        self.show()
        self.raise_()
        self.activateWindow()
        if sys.platform == "win32":
            try:  # tray apps are not allowed to take focus without this
                import ctypes
                ctypes.windll.user32.SetForegroundWindow(int(self.winId()))
            except Exception:  # noqa: BLE001
                pass

    # ---- auto-hide when the user clicks elsewhere -----------------------------------

    def changeEvent(self, e):  # noqa: N802
        if (e.type() == QEvent.ActivationChange and self.isVisible()
                and not self.isActiveWindow()
                and self.windowType() == Qt.Tool):
            QTimer.singleShot(120, self._hide_if_inactive)
        super().changeEvent(e)

    def _hide_if_inactive(self) -> None:
        # ignore the focus shuffle right after opening from the tray
        if time.monotonic() - self._shown_at < 0.4:
            return
        if self.isVisible() and not self.isActiveWindow():
            self.last_auto_hide = time.monotonic()
            self.hide()

    def keyPressEvent(self, e):  # noqa: N802
        if e.key() == Qt.Key_Escape:
            self.hide()
        else:
            super().keyPressEvent(e)

    def showEvent(self, e):  # noqa: N802
        self.visibility_changed.emit(True)
        super().showEvent(e)

    def hideEvent(self, e):  # noqa: N802
        self.visibility_changed.emit(False)
        super().hideEvent(e)
