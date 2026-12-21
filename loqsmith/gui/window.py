# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""The full LOQsmith window: Dashboard, Tuning, Fans, History."""
from collections import deque

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QComboBox, QFrame, QGridLayout,
                               QHBoxLayout,
                               QHeaderView, QLabel, QMainWindow, QPushButton, QSlider,
                               QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget,
                               QVBoxLayout, QWidget)

from .. import __version__, journal
from .icons import color_of, mode_icon
from .panel import MODES, friendly_conflicts
from .games import GamesPage
from .rules import AutomationPage
from .widgets import FanCurveEditor, LineChart

LABELS = {
    "cpu_sppt": ("CPU boost limit (slow PPT)", "W"),
    "cpu_spl": ("CPU sustained power limit", "W"),
    "cpu_fppt": ("CPU fast boost limit", "W"),
    "cpu_temp": ("CPU temperature limit", "°C"),
    "gpu_boost": ("GPU Dynamic Boost", "W"),
    "gpu_tgp": ("GPU TGP", "W"),
    "gpu_temp": ("GPU temperature limit", "°C"),
    "gpu_aux": ("GPU-related limit (meaning unconfirmed)", "W"),
}
VIA_TEXT = {"lighting": "set through Lenovo's lighting interface",
            "lighting+driver": "set through Lenovo's lighting interface, then the Energy driver",
            "driver": "set through the Energy driver"}


def note_of(r: dict) -> str:
    """Note column: errors, plus how a change was made and what the lighting interface
    reported, so a keyboard-light entry shows whether both stayed in step."""
    bits = [r[k] for k in ("reason", "error", "note") if r.get(k)]
    if r.get("via"):
        bits.append(VIA_TEXT.get(r["via"], r["via"]))
    if "lighting_level" in r:
        bits.append(f"lighting interface reports {r['lighting_level']}")
    if journal.status_of(r) == "observed" and r.get("source"):
        bits.append(str(r["source"]))
    return "; ".join(str(b) for b in bits)


STATUS_COLORS = {"applied": "#34d399", "noop": "#9ca3af", "observed": "#60a5fa",
                 "blocked": "#fbbf24", "mismatch": "#f87171", "failed": "#f87171"}

STYLE = """
QMainWindow, QWidget#page { background: #0f1115; }
QWidget { color: #d1d5db; font-size: 13px; }
QTabWidget::pane { border: none; }
QTabBar::tab { background: transparent; color: #9ca3af; padding: 10px 18px;
               border-bottom: 2px solid transparent; font-size: 13px; }
QTabBar::tab:selected { color: #f9fafb; border-bottom: 2px solid ACCENT; }
QLabel#h1 { color: #f9fafb; font-size: 20px; font-weight: 600; }
QLabel#h2 { color: #f9fafb; font-size: 14px; font-weight: 600; }
QLabel#muted { color: #6b7280; font-size: 12px; }
QLabel#note { color: #a78bfa; font-size: 11px; }
QFrame#card { background: #151820; border: 1px solid #222631; border-radius: 10px; }
QFrame#banner { background: #2a2111; border: 1px solid #6b4f12; border-radius: 8px; }
QFrame#banner QLabel { color: #fbbf24; }
QFrame#banner QPushButton { background: #3a2d10; border-color: #8a6516; color: #fde68a; }
QFrame#quiet { background: #151820; border: 1px solid #222631; border-radius: 8px; }
QPushButton { background: #1a1d24; color: #e5e7eb; border: 1px solid #2b303b;
              border-radius: 8px; padding: 7px 14px; }
QPushButton:hover { border-color: #4b5563; }
QPushButton:checked { background: #1f2937; border: 1px solid ACCENT; color: #ffffff; }
QPushButton#primary { background: #4c1d95; border-color: #7c3aed; color: #ffffff; }
QPushButton:disabled { color: #4b5563; background: #14161b; }
QPushButton#primary:disabled { color: #4b5563; background: #14161b; border-color: #2b303b; }
QComboBox, QSpinBox { background: #1a1d24; border: 1px solid #2b303b; border-radius: 6px;
                      padding: 4px 8px; min-width: 70px; }
QSlider::groove:horizontal { height: 4px; background: #2b303b; border-radius: 2px; }
QSlider::handle:horizontal { background: ACCENT; width: 14px; margin: -6px 0; border-radius: 7px; }
QTableWidget { background: #151820; border: 1px solid #222631; border-radius: 8px;
               gridline-color: #222631; }
QHeaderView::section { background: #1a1d24; color: #9ca3af; border: none; padding: 6px; }
QListWidget { background: #151820; border: 1px solid #222631; border-radius: 8px;
              color: #d1d5db; padding: 4px; }
QLineEdit { background: #151820; border: 1px solid #2b303b; border-radius: 6px;
            padding: 5px 8px; color: #f9fafb; }
QCheckBox { color: #d1d5db; }
QStatusBar { color: #9ca3af; }
"""


CHECKED = "Every change is checked against the firmware's limits, read back, and logged."


def card() -> QFrame:
    f = QFrame(objectName="card")
    return f


class TuningRow(QWidget):
    """One tunable: label, control limited to the firmware's allowed values, current value."""

    edited = Signal()

    def __init__(self, row: dict):
        super().__init__()
        self.row = row
        self.key = row["key"]
        label, self.unit = LABELS.get(self.key, (self.key, ""))
        lay = QGridLayout(self)
        lay.setContentsMargins(0, 6, 0, 6)
        title = QLabel(f"<b>{label}</b>")
        lay.addWidget(title, 0, 0)
        self.info = QLabel(objectName="muted")
        lay.addWidget(self.info, 1, 0)
        if row.get("note"):
            lay.addWidget(QLabel(row["note"], objectName="note", wordWrap=True), 2, 0, 1, 3)

        self.combo = self.slider = self.spin = None
        if row.get("allowed") is not None:
            self.combo = QComboBox()
            for v in row["allowed"]:
                self.combo.addItem(f"{v} {self.unit}", v)
            self.combo.currentIndexChanged.connect(self.edited)
            lay.addWidget(self.combo, 0, 2, 2, 1)
        else:
            step = row.get("step") or 1
            self.slider = QSlider(Qt.Horizontal)
            self.slider.setRange(row["min"], row["max"])
            self.slider.setSingleStep(step)
            self.slider.setPageStep(step * 5)
            self.slider.setMinimumWidth(220)
            self.spin = QSpinBox()
            self.spin.setRange(row["min"], row["max"])
            self.spin.setSingleStep(step)
            self.spin.setSuffix(f" {self.unit}")
            self.slider.valueChanged.connect(self.spin.setValue)
            self.spin.valueChanged.connect(self.slider.setValue)
            self.spin.valueChanged.connect(self.edited)
            lay.addWidget(self.slider, 0, 1, 2, 1)
            lay.addWidget(self.spin, 0, 2, 2, 1)
        lay.setColumnStretch(0, 1)
        self.setEnabled(bool(row.get("writable")))
        self.load(row)

    def load(self, row: dict) -> None:
        self.row = row
        cur = row.get("current")
        rng = (", ".join(map(str, row["allowed"])) if row.get("allowed") is not None
               else f"{row['min']}–{row['max']}")
        self.info.setText(f"active now: {cur} {self.unit}  ·  Lenovo default (Custom): "
                          f"{row['default']} {self.unit}  ·  allowed: {rng} {self.unit}")
        self.set_value(cur if cur is not None else row["default"])

    def set_value(self, v) -> None:
        for w in (self.combo, self.slider, self.spin):
            if w:
                w.blockSignals(True)
        if self.combo:
            i = self.combo.findData(v)
            self.combo.setCurrentIndex(i if i >= 0 else 0)
        else:
            self.slider.setValue(int(v))
            self.spin.setValue(int(v))
        for w in (self.combo, self.slider, self.spin):
            if w:
                w.blockSignals(False)

    def value(self) -> int:
        return int(self.combo.currentData()) if self.combo else int(self.spin.value())

    def is_changed(self) -> bool:
        return self.value() != self.row.get("current")


class MainWindow(QMainWindow):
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
    request_add_game = Signal(str, str)
    request_hide_game = Signal(str)
    request_unhide_games = Signal()
    request_overlay_auto = Signal(bool)
    game_launched = Signal(str)
    visibility_changed = Signal(bool)

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"LOQsmith {__version__}")
        self.setWindowIcon(mode_icon("balanced"))
        self.resize(980, 720)
        self.history = {k: deque(maxlen=150) for k in ("cpu", "gpu", "gpu_w")}
        self.details: dict = {}
        self.read_only: str | None = None      # why changes are off (laptop not tested)
        self.rows: dict[str, TuningRow] = {}

        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        self.tabs.addTab(self._dashboard(), "Dashboard")
        self.games_page = GamesPage()
        for signal, target in ((self.games_page.request_scan, self.request_scan_games),
                               (self.games_page.request_add, self.request_add_game),
                               (self.games_page.request_hide, self.request_hide_game),
                               (self.games_page.request_unhide, self.request_unhide_games),
                               (self.games_page.request_overlay_auto, self.request_overlay_auto),
                               (self.games_page.launched, self.game_launched)):
            signal.connect(target)
        self.tabs.addTab(self.games_page, "Games")
        self.tabs.addTab(self._tuning(), "Tuning")
        self.tabs.addTab(self._fans(), "Fans")
        self.tabs.addTab(self._device(), "Device")
        self.automation_page = AutomationPage()
        self.automation_page.rules_changed.connect(self.request_rules)
        self.automation_page.rules_updated.connect(self.games_page.set_rules)
        self.games_page.profiles = self.automation_page
        self.tabs.addTab(self.automation_page, "Automation")
        self.history_page = self._history()
        self.tabs.addTab(self.history_page, "History")
        self.tabs.currentChanged.connect(
            lambda i: self.tabs.widget(i) is self.history_page and self.reload_history())
        self.statusBar().showMessage(CHECKED)
        self._accent("balanced")

    def _accent(self, mode_name) -> None:
        self.setStyleSheet(STYLE.replace("ACCENT", color_of(mode_name)))

    # ---- Dashboard ---------------------------------------------------------------------

    def _dashboard(self) -> QWidget:
        page = QWidget(objectName="page")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 16, 20, 16)
        head = QHBoxLayout()
        self.mode_title = QLabel("…", objectName="h1")
        head.addWidget(self.mode_title)
        head.addStretch()
        self.mode_buttons = {}
        for key, text in MODES:
            b = QPushButton(text, checkable=True)
            b.clicked.connect(lambda _=False, k=key: self.request_mode.emit(k))
            self.mode_buttons[key] = b
            head.addWidget(b)
        lay.addLayout(head)
        self.fan_summary = QLabel("", objectName="muted")
        lay.addWidget(self.fan_summary)

        self.banner = QFrame(objectName="banner")
        bl = QHBoxLayout(self.banner)
        self.banner_text = QLabel(wordWrap=True)
        bl.addWidget(self.banner_text, 1)
        self.pause_btn = QPushButton("Pause Vantage")
        self.pause_btn.setToolTip("Stops Lenovo Vantage's background services until you resume "
                                  "them. Nothing is uninstalled, and every step is logged.")
        self.pause_btn.clicked.connect(self.request_pause_vantage)
        bl.addWidget(self.pause_btn)
        self.override_btn = QPushButton("Allow changes anyway", checkable=True)
        self.override_btn.toggled.connect(self.override_changed)
        bl.addWidget(self.override_btn)
        self.banner.hide()
        lay.addWidget(self.banner)

        self.paused_bar = QFrame(objectName="quiet")
        pl = QHBoxLayout(self.paused_bar)
        pl.addWidget(QLabel("Lenovo Vantage is paused by LOQsmith, so it cannot change your "
                            "settings. Its updates and warranty pages stay unavailable until "
                            "you resume it.", objectName="muted", wordWrap=True), 1)
        self.resume_btn = QPushButton("Resume Vantage")
        self.resume_btn.clicked.connect(self.request_resume_vantage)
        pl.addWidget(self.resume_btn)
        self.paused_bar.hide()
        lay.addWidget(self.paused_bar)

        grid = QGridLayout()
        self.chart_cpu = LineChart("CPU temperature", "°C", "#f97316", 30, 100)
        self.chart_gpu = LineChart("GPU temperature", "°C", "#22d3ee", 30, 90)
        self.chart_gpu_w = LineChart("GPU power (when the GPU is awake)", "W", "#a855f7", 0, 65)
        grid.addWidget(self.chart_cpu, 0, 0)
        grid.addWidget(self.chart_gpu, 0, 1)
        grid.addWidget(self.chart_gpu_w, 1, 0, 1, 2)
        lay.addLayout(grid, 1)
        return page

    # ---- Tuning ------------------------------------------------------------------------

    def _tuning(self) -> QWidget:
        page = QWidget(objectName="page")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.addWidget(QLabel("Power & temperature limits", objectName="h1"))
        lay.addWidget(QLabel("These apply in Custom mode; applying switches to Custom. Values "
                             "outside your firmware's allowed range cannot be chosen.",
                             objectName="muted", wordWrap=True))
        presets = QHBoxLayout()
        presets.addWidget(QLabel("Presets:"))
        self.preset_box = QHBoxLayout()
        presets.addLayout(self.preset_box)
        presets.addStretch()
        lay.addLayout(presets)
        self.tuning_card = card()
        self.tuning_layout = QVBoxLayout(self.tuning_card)
        self.tuning_layout.setContentsMargins(16, 10, 16, 10)
        self.tuning_layout.addWidget(QLabel("Loading…", objectName="muted"))
        lay.addWidget(self.tuning_card)
        lay.addStretch()
        foot = QHBoxLayout()
        self.pending = QLabel("", objectName="muted")
        foot.addWidget(self.pending)
        foot.addStretch()
        self.revert_btn = QPushButton("Discard edits")
        self.revert_btn.clicked.connect(self._discard_tuning)
        foot.addWidget(self.revert_btn)
        self.apply_btn = QPushButton("Apply changes", objectName="primary")
        self.apply_btn.clicked.connect(self._apply_tuning)
        foot.addWidget(self.apply_btn)
        lay.addLayout(foot)
        self._update_pending()
        return page

    def _build_tuning_rows(self, rows: list[dict]) -> None:
        if [r["key"] for r in rows] == list(self.rows):
            for r in rows:
                self.rows[r["key"]].load(r)
            self._update_pending()
            return
        while self.tuning_layout.count():
            w = self.tuning_layout.takeAt(0).widget()
            if w:
                w.deleteLater()
        self.rows = {}
        for r in rows:
            row = TuningRow(r)
            row.edited.connect(self._update_pending)
            self.rows[r["key"]] = row
            self.tuning_layout.addWidget(row)
        self._update_pending()

    def _build_presets(self, presets: dict) -> None:
        while self.preset_box.count():
            w = self.preset_box.takeAt(0).widget()
            if w:
                w.deleteLater()
        for name, values in presets.items():
            b = QPushButton(name)
            b.setToolTip(", ".join(f"{k} {v}" for k, v in values.items()))
            b.clicked.connect(lambda _=False, n=name: self.request_tuning_preset.emit(n))
            self.preset_box.addWidget(b)

    def _changes(self) -> dict:
        return {k: r.value() for k, r in self.rows.items() if r.isEnabled() and r.is_changed()}

    def _update_pending(self) -> None:
        n = len(self._changes())
        self.pending.setText(f"{n} unsaved change(s)" if n else "No unsaved changes")
        self.apply_btn.setEnabled(n > 0)
        self.revert_btn.setEnabled(n > 0)

    def _apply_tuning(self) -> None:
        changes = self._changes()
        if changes:
            self.request_features.emit(changes)

    def _discard_tuning(self) -> None:
        for r in self.rows.values():
            r.load(r.row)
        self._update_pending()

    # ---- Fans --------------------------------------------------------------------------

    def _fans(self) -> QWidget:
        page = QWidget(objectName="page")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.addWidget(QLabel("Fan curve", objectName="h1"))
        lay.addWidget(QLabel("Applies to both fans in Custom mode. LOQsmith never lets a point "
                             "go below Lenovo's own curve. For quieter fans use Quiet mode.",
                             objectName="muted", wordWrap=True))
        self.fan_lock = QFrame(objectName="banner")
        fl = QHBoxLayout(self.fan_lock)
        fl.addWidget(QLabel("Curve editing is locked until the fan frame format is verified on "
                            "this BIOS (writes the current table back unchanged).",
                            wordWrap=True), 1)
        verify = QPushButton("Verify format")
        verify.clicked.connect(self.request_verify_fans)
        fl.addWidget(verify)
        self.fan_lock.hide()
        lay.addWidget(self.fan_lock)
        self.fan_editor = FanCurveEditor()
        self.fan_editor.changed.connect(self._fan_edited)
        lay.addWidget(self.fan_editor, 1)
        self.fan_temps = QLabel("", objectName="muted", wordWrap=True)
        lay.addWidget(self.fan_temps)
        row = QHBoxLayout()
        self.fan_preset_buttons = {}
        for name in ("lenovo", "cool", "max"):
            b = QPushButton(name.title())
            b.clicked.connect(lambda _=False, n=name: self._fan_preset(n))
            self.fan_preset_buttons[name] = b
            row.addWidget(b)
        row.addStretch()
        self.fan_state = QLabel("", objectName="muted")
        row.addWidget(self.fan_state)
        self.fan_apply = QPushButton("Apply curve", objectName="primary")
        self.fan_apply.clicked.connect(
            lambda: self.request_fan_curve.emit(list(self.fan_editor.levels)))
        row.addWidget(self.fan_apply)
        lay.addLayout(row)
        return page

    def _fan_preset(self, name: str) -> None:
        fan = self.details.get("fan", {})
        if name == "lenovo":
            self.fan_editor.set_levels(fan.get("baseline") or self.fan_editor.floor)
        else:
            self.fan_editor.set_levels(self.details.get("fan_presets", {}).get(name, []))

    def _fan_edited(self, levels: list) -> None:
        live = self.details.get("fan", {}).get("levels")
        unsaved = live is not None and levels != live
        rpm = " ".join(str(self.fan_editor.rpm_of(v) or "?") for v in levels)
        self.fan_state.setText(("Unsaved: " if unsaved else "Active: ") + f"{rpm} RPM")
        self.fan_apply.setEnabled(unsaved and bool(self.details.get("fan", {}).get("verified")))

    # ---- History -----------------------------------------------------------------------

    # ---- Device: battery, keyboard, touchpad, screen ----------------------------------

    def _exclusive_row(self, items, signal, tips=None) -> tuple[QHBoxLayout, dict]:
        row, group, buttons = QHBoxLayout(), QButtonGroup(self), {}
        group.setExclusive(True)
        for key, text in items:
            b = QPushButton(text, checkable=True)
            if tips and key in tips:
                b.setToolTip(tips[key])
            b.clicked.connect(lambda _=False, k=key: signal.emit(k))
            group.addButton(b)
            buttons[key] = b
            row.addWidget(b)
        row.addStretch()
        return row, buttons

    def _device(self) -> QWidget:
        page = QWidget(objectName="page")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)

        lay.addWidget(QLabel("Battery", objectName="h1"))
        row, self.dev_battery = self._exclusive_row(
            [("normal", "Normal"), ("conservation", "Conservation"), ("rapid", "Rapid charge")],
            self.request_battery_mode,
            {"normal": "Charges to 100%.",
             "conservation": "Stops at about 80% while plugged in, so the battery ages more "
                             "slowly. Best if the laptop is mostly on its charger.",
             "rapid": "Charges faster, with more heat. Turns conservation off."})
        lay.addLayout(row)
        self.battery_info = QLabel("", objectName="muted", wordWrap=True)
        lay.addWidget(self.battery_info)

        lay.addWidget(QLabel("Keyboard and touchpad", objectName="h2"))
        row, self.dev_backlight = self._exclusive_row(
            [(0, "Light off"), (1, "Low"), (2, "High")], self.request_backlight)
        lay.addLayout(row)
        row = QHBoxLayout()
        self.dev_locks = {}
        for key, text, tip in [
                ("fn_lock", "Fn lock", "F1-F12 act as function keys without holding Fn."),
                ("win_key_lock", "Win-key lock", "The Windows key on the built-in keyboard "
                                                 "does nothing, so it cannot interrupt a game."),
                ("touchpad_lock", "Touchpad lock", "The touchpad stops responding. Keep a "
                                                   "mouse handy, or unlock it with the keyboard "
                                                   "(Tab to this button, then Space).")]:
            b = QPushButton(text, checkable=True)
            b.setToolTip(tip)
            b.clicked.connect(lambda checked, k=key: self.request_lock.emit(k, checked))
            self.dev_locks[key] = b
            row.addWidget(b)
        row.addStretch()
        lay.addLayout(row)

        lay.addWidget(QLabel("Built-in screen", objectName="h2"))
        self.screen_row = QHBoxLayout()
        self.screen_group = QButtonGroup(self)
        self.screen_group.setExclusive(True)
        self.screen_buttons: dict = {}
        holder = QWidget()
        holder.setLayout(self.screen_row)
        lay.addWidget(holder)
        self.screen_info = QLabel("", objectName="muted", wordWrap=True)
        lay.addWidget(self.screen_info)
        lay.addStretch()
        lay.addWidget(QLabel("Battery, keyboard and touchpad changes are read back and logged, "
                             "and Restore all puts them back. The refresh rate is a normal "
                             "Windows setting, changed by the app as you.",
                             objectName="muted", wordWrap=True))
        return page

    def _update_device(self, st: dict) -> None:
        dev = st.get("devices") or {}
        mode = dev.get("battery_mode")
        for key, b in self.dev_battery.items():
            b.setEnabled(mode is not None)
            b.setChecked(key == mode)
        bat = st.get("battery") or {}
        bits = []
        if bat.get("percent") is not None:
            bits.append(f"Charge {bat['percent']}%, " + ("on AC" if bat.get("on_ac") else "on battery"))
        if bat.get("health_percent") is not None:
            bits.append(f"health {bat['health_percent']}% ({bat.get('full_mwh', 0) / 1000:.1f} of "
                        f"{bat.get('design_mwh', 0) / 1000:.1f} Wh)")
        if bat.get("cycles") is not None:
            bits.append(f"{bat['cycles']} charge cycles")
        self.battery_info.setText(" · ".join(bits) if bits else
                                  ("Battery mode is not available on this laptop."
                                   if mode is None else ""))
        light = dev.get("keyboard_backlight")
        for level, b in self.dev_backlight.items():
            b.setVisible(light is None or level <= light.get("max", 2))
            b.setEnabled(light is not None)
            b.setChecked(light is not None and light.get("level") == level)
        for key, b in self.dev_locks.items():
            value = dev.get(key)
            b.setEnabled(value is not None)
            b.setChecked(bool(value))
        self._update_screen(st.get("display"))

    def _update_screen(self, d: dict | None) -> None:
        rates = (d or {}).get("rates") or []
        if rates != list(self.screen_buttons):
            for b in self.screen_buttons.values():
                self.screen_group.removeButton(b)
                b.deleteLater()
            self.screen_buttons = {}
            for hz in rates:
                b = QPushButton(f"{hz} Hz", checkable=True)
                b.clicked.connect(lambda _=False, v=hz: self.request_refresh.emit(v))
                self.screen_group.addButton(b)
                self.screen_row.addWidget(b)
                self.screen_buttons[hz] = b
        for hz, b in self.screen_buttons.items():
            b.setChecked(hz == (d or {}).get("hz"))
        self.screen_info.setText(
            "The built-in screen is not active." if d is None else
            "Lower rates save battery; 144 Hz makes games and scrolling smoother.")

    def _history(self) -> QWidget:
        page = QWidget(objectName="page")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 16, 20, 16)
        head = QHBoxLayout()
        head.addWidget(QLabel("Change history", objectName="h1"))
        head.addStretch()
        self.filter = QComboBox()
        self.filter.addItems(["All", "applied", "blocked", "mismatch", "failed", "noop",
                              "observed"])
        self.filter.currentIndexChanged.connect(self.reload_history)
        head.addWidget(self.filter)
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(self.reload_history)
        head.addWidget(refresh)
        self.restore_btn = QPushButton("Restore all", objectName="primary")
        self.restore_btn.clicked.connect(self.request_restore)
        head.addWidget(self.restore_btn)
        lay.addLayout(head)
        lay.addWidget(QLabel(f"Every write attempt, including refused ones. File: "
                             f"{journal.JOURNAL}", objectName="muted", wordWrap=True))
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Time", "Status", "Action", "Setting",
                                              "Change", "Note"])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(5, QHeaderView.Stretch)
        lay.addWidget(self.table, 1)
        return page

    @Slot()
    def reload_history(self) -> None:
        want = self.filter.currentText()
        rows = [r for r in reversed(journal.tail(300))
                if want == "All" or journal.status_of(r) == want]
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            st = journal.status_of(r)
            if r.get("requested") is None and r.get("readback") is not None:
                change = f"{r.get('old')} → {r.get('readback')}"   # observed change
            else:
                change = f"{r.get('old')} → {r.get('requested')}"
                if r.get("readback") is not None and r.get("readback") != r.get("requested"):
                    change += f"  (read back {r.get('readback')})"
            cells = [str(r.get("time", ""))[:19].replace("T", " "), st, r.get("action", ""),
                     r.get("target", ""), change, note_of(r)]
            for c, text in enumerate(cells):
                item = QTableWidgetItem(str(text))
                if c == 1:
                    item.setForeground(QColor(STATUS_COLORS.get(st, "#d1d5db")))
                self.table.setItem(i, c, item)

    # ---- updates from the backend -------------------------------------------------------

    @Slot(dict)
    def update_state(self, st: dict) -> None:
        self.automation_page.set_rates((st.get("display") or {}).get("rates"))
        name = st.get("mode_name")
        self._accent(name)
        self.setWindowIcon(mode_icon(name))
        self.mode_title.setText(f"<span style='color:{color_of(name)}'>●</span> "
                                f"{str(name).title()} mode")
        for k, b in self.mode_buttons.items():
            b.setChecked(k == name)
        fc = st.get("fan_choice")
        fan_text = {"lenovo": "Lenovo's Custom curve", "cool": "Cool preset", "max": "Max preset",
                    "custom": "your own curve"}
        self.fan_summary.setText(
            "Fans: Lenovo's curve for this mode" if name != "custom"
            else f"Fans: {fan_text.get(fc, fc)}" if fc else "")
        s = st.get("sensors") or {}
        nv = s.get("nvidia") or {}
        self.history["cpu"].append(s.get("cpu_temp_c"))
        self.history["gpu"].append(s.get("gpu_temp_c"))
        try:
            self.history["gpu_w"].append(float(nv["power.draw"]) if nv.get("power.draw")
                                         else None)
        except (TypeError, ValueError):
            self.history["gpu_w"].append(None)
        self.chart_cpu.set_values(self.history["cpu"])
        self.chart_gpu.set_values(self.history["gpu"])
        self.chart_gpu_w.set_values(self.history["gpu_w"])
        conflicts = st.get("conflicts") or []
        was, self.read_only = self.read_only, st.get("read_only")
        self.banner.setVisible(bool(conflicts or self.read_only))
        self.pause_btn.setVisible(not self.read_only)      # neither would help
        self.override_btn.setVisible(not self.read_only)
        self.paused_bar.setVisible(bool(st.get("vantage_paused")) and not conflicts)
        self._update_device(st)
        if was and not self.read_only:
            self.set_busy(False)
            self.update_details(self.details)
        self._lock_if_read_only()
        if self.read_only != was:               # the status bar shows on every tab
            self.statusBar().showMessage(self.read_only or CHECKED)
        if self.read_only:
            self.banner_text.setText(self.read_only)
        elif conflicts:
            self.banner_text.setText(f"⚠ {friendly_conflicts(conflicts)} is running and "
                                     "controls the same settings, so changes are refused. "
                                     "Pause it (you can resume it any time), or allow "
                                     "changes anyway and it may undo them.")
            self.override_btn.blockSignals(True)
            self.override_btn.setChecked(bool(st.get("allow_override")))
            self.override_btn.blockSignals(False)

    def _lock_if_read_only(self) -> None:
        """On a laptop LOQsmith was not tested on, everything that writes a Lenovo setting
        is off (the service would refuse it anyway). The refresh rate stays: it is a
        Windows setting. Called after anything that switches these controls on."""
        if not self.read_only:
            return
        presets = [self.preset_box.itemAt(i).widget() for i in range(self.preset_box.count())]
        for w in [*self.mode_buttons.values(), *presets, *self.rows.values(), self.apply_btn,
                  self.revert_btn, self.fan_editor, *self.fan_preset_buttons.values(),
                  self.fan_apply, *self.dev_battery.values(), *self.dev_backlight.values(),
                  *self.dev_locks.values(), self.restore_btn]:
            w.setEnabled(False)
        self.fan_lock.hide()                    # "Verify format" writes too

    @Slot(dict)
    def update_details(self, d: dict) -> None:
        self._show_details(d)
        self._lock_if_read_only()

    def _show_details(self, d: dict) -> None:
        self.details = d
        self._build_tuning_rows(d.get("tuning", []))
        self._build_presets(d.get("presets", {}))
        fan = d.get("fan", {})
        if "error" in fan:
            self.fan_state.setText(f"Fan data unavailable: {fan['error']}")
            return
        verified = bool(fan.get("verified"))
        self.fan_lock.setVisible(not verified)
        self.fan_editor.setEnabled(verified)
        for b in self.fan_preset_buttons.values():
            b.setEnabled(verified)
        self.fan_editor.set_data(fan.get("levels"), fan.get("baseline"), fan.get("rpm"))
        temps = fan.get("temps") or {}
        self.fan_temps.setText("Step temperatures (°C), Custom mode — " + "  ·  ".join(
            f"{k}: {', '.join(map(str, v))}" for k, v in temps.items()))
        self._fan_edited(list(fan.get("levels") or []))

    @Slot(str, str)
    def show_result(self, level: str, message: str) -> None:
        color = {"ok": "#34d399", "warn": "#fbbf24", "error": "#f87171"}.get(level, "#9ca3af")
        self.statusBar().setStyleSheet(f"color: {color}")
        self.statusBar().showMessage(message, 15000)
        if self.tabs.currentIndex() == 3:
            self.reload_history()

    @Slot(bool)
    def set_busy(self, busy: bool) -> None:
        for b in [*self.mode_buttons.values(), self.pause_btn, self.resume_btn,
                  *self.dev_battery.values(), *self.dev_backlight.values(),
                  *self.dev_locks.values(), *self.screen_buttons.values()]:
            b.setEnabled(not busy)
        if busy:
            self.apply_btn.setEnabled(False)
            self.fan_apply.setEnabled(False)
        else:
            self._update_pending()
            self._fan_edited(list(self.fan_editor.levels))
            self.restore_btn.setEnabled(True)
            self._lock_if_read_only()

    # ---- window behaviour -------------------------------------------------------------

    def showEvent(self, e):  # noqa: N802
        self.visibility_changed.emit(True)
        super().showEvent(e)

    def closeEvent(self, e):  # noqa: N802
        # closing the window keeps LOQsmith running in the tray
        e.ignore()
        self.hide()
        self.visibility_changed.emit(False)
