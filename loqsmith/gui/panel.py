# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Quick panel shown when the tray icon is clicked."""
import sys
import time

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QFrame, QGridLayout, QHBoxLayout,
                               QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from .icons import color_of

MODES = [("quiet", "Quiet"), ("balanced", "Balanced"), ("performance", "Performance"),
         ("custom", "Custom")]
FANS = [("lenovo", "Lenovo"), ("cool", "Cool"), ("max", "Max")]
BATTERY = [("normal", "Normal"), ("conservation", "Conserve"), ("rapid", "Rapid")]
PANEL_WIDTH = 340
FRAME = 1          # the panel's 1 px border, kept outside the scrolling area

STYLE = """
QWidget#panel { background: #0f1115; border: 1px solid #262a33; border-radius: 12px; }
QLabel { color: #d1d5db; font-size: 12px; }
QLabel#title { color: #f9fafb; font-size: 15px; font-weight: 600; }
QLabel#section { color: #9ca3af; font-size: 11px; font-weight: 600;
                 letter-spacing: 0.5px; margin-top: 6px; }
QLabel#value { color: #f9fafb; font-size: 18px; font-weight: 600; }
QLabel#hint { color: #6b7280; font-size: 11px; }
QLabel#rules { color: #34d399; font-size: 11px; }
QPushButton { background: #1a1d24; color: #e5e7eb; border: 1px solid #2b303b;
              border-radius: 8px; padding: 7px 8px; font-size: 12px; }
QPushButton:hover { border-color: #4b5563; }
QPushButton:checked { background: #1f2937; border: 1px solid ACCENT; color: #ffffff; }
QPushButton:disabled { color: #4b5563; }
QPushButton#primary { background: #1f2937; }
QFrame#banner { background: #2a2111; border: 1px solid #6b4f12; border-radius: 8px; }
QFrame#banner QLabel { color: #fbbf24; }
QFrame#banner QPushButton { background: #3a2d10; border-color: #8a6516; color: #fde68a; }
QLabel#paused { color: #9ca3af; font-size: 11px; }
QPushButton#link { background: transparent; border: none; color: #93c5fd; padding: 0 2px;
                   font-size: 11px; text-decoration: underline; }
QCheckBox { color: #fbbf24; font-size: 11px; }
QFrame#card { background: #151820; border: 1px solid #222631; border-radius: 10px; }
QScrollArea#panelScroll, QWidget#panelViewport, QWidget#content { background: transparent;
                                                                 border: none; }
QScrollBar:vertical { background: transparent; width: 8px; margin: 6px 2px 6px 0; }
QScrollBar::handle:vertical { background: #2b303b; border-radius: 3px; min-height: 32px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
"""


def _watts(value) -> str:
    """nvidia-smi reports limits like '60.00'; show '60'."""
    try:
        return f"{float(value):.0f}"
    except (TypeError, ValueError):
        return str(value)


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
        self.last_auto_hide = 0.0
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedWidth(PANEL_WIDTH)
        self._anchor: QRect | None = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        # rounded frame > scroll area > content. The panel is sized to its content (see
        # fit); the scroll area only comes into play on a screen too short to show it all.
        self.body = QWidget(objectName="panel")
        outer.addWidget(self.body)
        frame = QVBoxLayout(self.body)
        frame.setContentsMargins(FRAME, FRAME, FRAME, FRAME)
        self.scroll = QScrollArea(objectName="panelScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.viewport().setObjectName("panelViewport")
        frame.addWidget(self.scroll)
        self.content = QWidget(objectName="content")
        self.scroll.setWidget(self.content)
        lay = QVBoxLayout(self.content)
        lay.setContentsMargins(16 - FRAME, 14 - FRAME, 16 - FRAME, 14 - FRAME)
        lay.setSpacing(8)

        # header
        head = QHBoxLayout()
        head.addWidget(QLabel("LOQsmith", objectName="title"))
        head.addStretch()
        self.mode_label = QLabel("…")
        head.addWidget(self.mode_label)
        lay.addLayout(head)
        # active automatic rules, e.g. "⚡ On battery: save power"
        self.rules_line = QLabel("", objectName="rules", wordWrap=True)
        self.rules_line.hide()
        lay.addWidget(self.rules_line)

        # conflict banner
        self.banner = QFrame(objectName="banner")
        bl = QVBoxLayout(self.banner)
        bl.setContentsMargins(10, 8, 10, 8)
        self.banner_text = QLabel(wordWrap=True)
        bl.addWidget(self.banner_text)
        brow = QHBoxLayout()
        self.pause_btn = QPushButton("Pause Vantage")
        self.pause_btn.setToolTip("Stops Lenovo Vantage's background services until you resume "
                                  "them. Nothing is uninstalled, and every step is logged.")
        self.pause_btn.clicked.connect(self.request_pause_vantage)
        brow.addWidget(self.pause_btn)
        self.override = QCheckBox("Allow changes anyway")
        self.override.setToolTip("Write even while Vantage runs. It may undo your changes.")
        self.override.toggled.connect(self.override_changed)
        brow.addWidget(self.override)
        brow.addStretch()
        bl.addLayout(brow)
        self.banner.hide()
        lay.addWidget(self.banner)

        # Vantage paused by LOQsmith
        self.paused_row = QWidget()
        prow = QHBoxLayout(self.paused_row)
        prow.setContentsMargins(0, 0, 0, 0)
        prow.addWidget(QLabel("Lenovo Vantage is paused by LOQsmith.", objectName="paused"))
        self.resume_btn = QPushButton("Resume it", objectName="link")
        self.resume_btn.setCursor(Qt.PointingHandCursor)
        self.resume_btn.clicked.connect(self.request_resume_vantage)
        prow.addWidget(self.resume_btn)
        prow.addStretch()
        self.paused_row.hide()
        lay.addWidget(self.paused_row)

        # power modes
        lay.addWidget(QLabel("POWER MODE", objectName="section"))
        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        row = QHBoxLayout()
        self.mode_buttons = {}
        for key, text in MODES:
            b = QPushButton(text, checkable=True)
            b.clicked.connect(lambda _=False, k=key: self.request_mode.emit(k))
            self.mode_group.addButton(b)
            self.mode_buttons[key] = b
            row.addWidget(b)
        lay.addLayout(row)

        # fans
        lay.addWidget(QLabel("FANS", objectName="section"))
        self.fan_group = QButtonGroup(self)
        self.fan_group.setExclusive(True)
        row = QHBoxLayout()
        self.fan_buttons = {}
        for key, text in FANS:
            b = QPushButton(text, checkable=True)
            b.clicked.connect(lambda _=False, k=key: self.request_fans.emit(k))
            self.fan_group.addButton(b)
            self.fan_buttons[key] = b
            row.addWidget(b)
        lay.addLayout(row)
        lay.addWidget(QLabel("Fan curves apply in Custom mode. Never slower than Lenovo's curve.",
                             objectName="hint", wordWrap=True))

        # battery charge mode
        self.battery_box = QWidget()
        bb = QVBoxLayout(self.battery_box)
        bb.setContentsMargins(0, 0, 0, 0)
        bb.setSpacing(6)
        bb.addWidget(QLabel("BATTERY", objectName="section"))
        self.battery_group = QButtonGroup(self)
        self.battery_group.setExclusive(True)
        row = QHBoxLayout()
        self.battery_buttons = {}
        for key, text in BATTERY:
            b = QPushButton(text, checkable=True)
            b.clicked.connect(lambda _=False, k=key: self.request_battery_mode.emit(k))
            self.battery_group.addButton(b)
            self.battery_buttons[key] = b
            row.addWidget(b)
        bb.addLayout(row)
        self.battery_hint = QLabel("", objectName="hint", wordWrap=True)
        bb.addWidget(self.battery_hint)
        self.battery_box.hide()
        lay.addWidget(self.battery_box)

        # screen refresh rate
        self.screen_box = QWidget()
        sb = QVBoxLayout(self.screen_box)
        sb.setContentsMargins(0, 0, 0, 0)
        sb.setSpacing(6)
        sb.addWidget(QLabel("SCREEN", objectName="section"))
        row = QHBoxLayout()
        self.screen_group = QButtonGroup(self)
        self.screen_group.setExclusive(True)
        self.screen_buttons = []
        for _ in range(2):                       # lowest and highest rate, set in update
            b = QPushButton("", checkable=True)
            b.clicked.connect(lambda _=False, btn=b: self.request_refresh.emit(btn.property("hz")))
            self.screen_group.addButton(b)
            self.screen_buttons.append(b)
            row.addWidget(b)
        sb.addLayout(row)
        self.screen_box.hide()
        lay.addWidget(self.screen_box)

        # live sensors
        lay.addWidget(QLabel("LIVE", objectName="section"))
        card = QFrame(objectName="card")
        grid = QGridLayout(card)
        grid.setContentsMargins(12, 10, 12, 10)
        self.values = {}
        for col, (key, label) in enumerate([("cpu", "CPU"), ("gpu", "GPU"), ("gpu_w", "GPU power")]):
            grid.addWidget(QLabel(label), 0, col)
            v = QLabel("–", objectName="value")
            grid.addWidget(v, 1, col)
            self.values[key] = v
        lay.addWidget(card)

        # status + footer
        self.status = QLabel("", objectName="hint", wordWrap=True)
        lay.addWidget(self.status)
        foot = QHBoxLayout()
        self.restore_btn = QPushButton("Restore all")
        self.restore_btn.setToolTip("Put back your original mode, limits and Lenovo's fan curve")
        self.restore_btn.clicked.connect(self.request_restore)
        foot.addWidget(self.restore_btn)
        self.full_btn = QPushButton("Open LOQsmith", objectName="primary")
        self.full_btn.clicked.connect(self.open_full)
        foot.addWidget(self.full_btn)
        lay.addLayout(foot)

        self._apply_accent("balanced")

    # ---- state -----------------------------------------------------------------

    def _apply_accent(self, mode_name: str | None) -> None:
        self.setStyleSheet(STYLE.replace("ACCENT", color_of(mode_name)))

    @Slot(dict)
    def update_state(self, st: dict) -> None:
        name = st.get("mode_name")
        self._apply_accent(name)
        color = color_of(name)
        self.mode_label.setText(f"<span style='color:{color}'>●</span> {str(name).title()}")
        if name in self.mode_buttons:
            self.mode_buttons[name].setChecked(True)
        choice = st.get("fan_choice")
        if choice in self.fan_buttons and name == "custom":
            self.fan_buttons[choice].setChecked(True)
        elif name != "custom":
            # outside Custom mode Lenovo's mode curve is active, whatever the table says
            self.fan_buttons["lenovo"].setChecked(True)
        s = st.get("sensors") or {}
        self.values["cpu"].setText(f"{s.get('cpu_temp_c', '–')}°C")
        self.values["gpu"].setText(f"{s.get('gpu_temp_c', '–')}°C")
        nv = s.get("nvidia") or {}
        if nv.get("power.draw"):
            limit = nv.get("power.limit")
            self.values["gpu_w"].setText(f"{float(nv['power.draw']):.0f} W"
                                         + (f"<span style='color:#6b7280;font-size:11px'>"
                                            f" / {_watts(limit)} W</span>" if limit else ""))
        else:
            self.values["gpu_w"].setText("idle")
        conflicts = st.get("conflicts") or []
        was, self.read_only = self.read_only, st.get("read_only")
        self.pause_btn.setVisible(not self.read_only)      # neither would help
        self.override.setVisible(not self.read_only)
        if self.read_only:
            self.banner_text.setText(self.read_only)
            self.banner.show()
        elif conflicts:
            self.banner_text.setText(f"⚠ {friendly_conflicts(conflicts)} is running and "
                                     "controls the same settings, so changes are refused.")
            self.override.blockSignals(True)
            self.override.setChecked(bool(st.get("allow_override")))
            self.override.blockSignals(False)
            self.banner.show()
        else:
            self.banner.hide()
        self.paused_row.setVisible(bool(st.get("vantage_paused")) and not conflicts)
        self._update_battery(st)
        self._update_screen(st.get("display"))
        if self.read_only or was:
            self.set_busy(False)
        self.fit()

    def _update_battery(self, st: dict) -> None:
        mode = (st.get("devices") or {}).get("battery_mode")
        self.battery_box.setVisible(mode is not None)
        if mode in self.battery_buttons:
            self.battery_buttons[mode].setChecked(True)
        b = st.get("battery") or {}
        bits = []
        if b.get("percent") is not None:
            bits.append(f"{b['percent']}%" + (" on AC" if b.get("on_ac") else " on battery"))
        if mode == "conservation":
            bits.append("stops at about 80%")
        if b.get("health_percent") is not None:
            bits.append(f"health {b['health_percent']:.0f}%, {b.get('cycles')} cycles")
        self.battery_hint.setText(" · ".join(bits))

    def _update_screen(self, d: dict | None) -> None:
        rates = (d or {}).get("rates") or []
        self.screen_box.setVisible(len(rates) >= 2)
        if len(rates) < 2:
            return
        for b, hz in zip(self.screen_buttons, (rates[0], rates[-1])):
            b.setProperty("hz", hz)
            b.setText(f"{hz} Hz")
            b.setChecked(hz == d.get("hz"))
        if d.get("hz") not in (rates[0], rates[-1]):
            self.screen_group.setExclusive(False)    # a rate in between: neither button
            for b in self.screen_buttons:
                b.setChecked(False)
            self.screen_group.setExclusive(True)

    @Slot(str, str)
    def show_result(self, level: str, message: str) -> None:
        color = {"ok": "#34d399", "warn": "#fbbf24", "error": "#f87171"}.get(level, "#9ca3af")
        self.status.setText(f"<span style='color:{color}'>{message}</span>")
        self.fit()

    @Slot(bool)
    def set_busy(self, busy: bool) -> None:
        for b in [*self.mode_buttons.values(), *self.fan_buttons.values(), self.restore_btn,
                  self.pause_btn, *self.battery_buttons.values()]:
            b.setEnabled(not busy and not self.read_only)
        # the refresh rate is a Windows setting, and Vantage can always be resumed
        for b in [self.resume_btn, *self.screen_buttons]:
            b.setEnabled(not busy)

    # ---- placement ---------------------------------------------------------------

    @Slot(dict)
    def update_automation(self, data: dict) -> None:
        active = set(data.get("active") or [])
        names = [r["name"] for r in data.get("rules") or [] if r["id"] in active]
        self.rules_line.setText("⚡ " + ", ".join(names) if names else "")
        self.rules_line.setVisible(bool(names))
        self.fit()

    def available_area(self) -> QRect:
        """Free desktop space (without the taskbar) on the screen the panel opens on."""
        anchor = self._anchor
        screen = QGuiApplication.screenAt(anchor.center()) if anchor and anchor.isValid() else None
        screen = screen or QGuiApplication.primaryScreen()
        return screen.availableGeometry()

    def content_height(self) -> int:
        """Height the content needs at the panel's width, wrapped text included."""
        lay = self.content.layout()
        lay.activate()
        width = PANEL_WIDTH - 2 * FRAME
        need = (lay.totalHeightForWidth(width) if lay.hasHeightForWidth()
                else lay.totalSizeHint().height())
        return max(need, lay.totalMinimumSize().height())

    def fit(self) -> None:
        """Size the panel to its content.

        Never adjustSize(): for a window Qt caps that at 2/3 of the screen height and the
        layout then squeezes rows into each other. If the screen really is too short for
        everything, the panel scrolls instead of squeezing.
        """
        need = self.content_height() + 2 * FRAME
        room = self.available_area().height() - 16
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
