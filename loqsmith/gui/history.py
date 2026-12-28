# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""The History page: every change LOQsmith tried, in words instead of the log's raw values.

It only reads the journal (see journal.py). The file keeps the exact values.
"""
from datetime import datetime

from PySide6.QtCore import QRectF, Qt, Signal, Slot
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QTableWidgetItem

from .. import journal, power
from . import controls, icons, theme
from .pages import FAN_PRESETS, LABELS, PRESETS, Page, column, limit_name, with_unit
from .panel import friendly_conflicts

RESULTS = {"applied": ("Applied", "check", theme.OK),
           "blocked": ("Refused", "warning", theme.WARN),
           "mismatch": ("Not accepted", "error", theme.BAD),
           "failed": ("Failed", "error", theme.BAD),
           "noop": ("Already set", "check", theme.DIM),
           "observed": ("Changed elsewhere", "rule", theme.INFO)}
NAMES = {"power_mode": "Power mode", "battery charge mode": "Battery charging",
         "keyboard backlight": "Keyboard light"}
# what the entry's action adds to "this setting was changed"
WHY = {"restore": "Restore all", "apply_preset": "Preset",
       "enter_custom": "Limits and fan curves need Custom mode",
       "fan_verify": "Check of the fan curve's format",
       "fan_verify_revert": "Back to the mode before the check",
       "watchdog_revert": "Too hot, so LOQsmith went back to Balanced"}
VIA = {"lighting": "set through Lenovo's lighting interface",
       "lighting+driver": "set through Lenovo's lighting interface, then the Energy driver",
       "driver": "set through the Energy driver"}


def setting_of(entry: dict) -> str:
    """"gpu_boost (02.01)" -> "GPU Dynamic Boost"."""
    target = str(entry.get("target") or "")
    if str(entry.get("action", "")).startswith("vantage_"):
        return friendly_conflicts([target])
    key = target.split(": ")[-1].split(" (")[0]        # a refused preset puts its name first
    if key in LABELS:
        return limit_name(key)
    if key.startswith("fan "):                         # the same curve goes to every table
        return "Fan curve"
    return NAMES.get(key) or target[:1].upper() + target[1:]


def value_of(entry: dict, value, curves: dict) -> str:
    """curves: the fan curves that have a name, see FansPage."""
    target = str(entry.get("target") or "")
    key = target.split(": ")[-1].split(" (")[0]
    if target == "power_mode":
        return power.name_of(value).capitalize()
    if key in LABELS:
        return with_unit(key, value)
    if target == "keyboard backlight":
        return {0: "Off", 1: "Low", 2: "High"}.get(value, str(value))
    if isinstance(value, bool):
        return "On" if value else "Off"
    if isinstance(value, list):
        names = [name for key, name in FAN_PRESETS if curves.get(key) == value]
        return names[0] if names else " ".join(map(str, value))
    words = str(value)
    return words[:1].upper() + words[1:]


def change_of(entry: dict, curves: dict) -> str:
    """"Balanced → Quiet", or only the new value if there is nothing to compare it with."""
    old, new, back = (entry.get(k) for k in ("old", "requested", "readback"))
    if new is None and back is not None:               # changed outside LOQsmith
        new = back
    words = value_of(entry, new, curves)
    if old is not None and old != new:
        words = f"{value_of(entry, old, curves)} → {words}"
    if back is not None and back != new:
        words += f", but it is still {value_of(entry, back, curves)}"
    return words


def note_of(entry: dict) -> str:
    """Why it was changed, what went wrong, and through which of Lenovo's interfaces."""
    bits = [WHY.get(entry.get("action"))]
    if entry.get("action") == "apply_preset" and ": " in str(entry.get("target")):
        name = str(entry["target"]).split(": ")[0]
        bits = [f"Preset {PRESETS.get(name, name)}"]
    if str(entry.get("action", "")).startswith("vantage_"):
        bits.append(entry.get("target"))
    bits += [entry.get(k) for k in ("reason", "error", "note")]
    bits.append(VIA.get(entry.get("via"), entry.get("via")))
    if "lighting_level" in entry:
        bits.append(f"lighting interface reports {entry['lighting_level']}")
    if journal.status_of(entry) == "observed":
        bits.append(entry.get("source"))
    words = "; ".join(str(b) for b in bits if b)
    return words[:1].upper() + words[1:]


def time_of(entry: dict) -> str:
    raw = str(entry.get("time") or "")
    try:
        t = datetime.fromisoformat(raw)
    except ValueError:
        return raw[:19].replace("T", " ")
    year = "" if t.year == datetime.now().year else f" {t.year}"
    return f"{t.day} {t:%b}{year}, {t:%H:%M:%S}"


class HistoryPage(Page):
    request_restore = Signal()
    COLUMNS = ("Time", "Setting", "Change", "Result", "Note")

    def __init__(self):
        super().__init__()
        self.curves: dict[str, list] = {}
        lay = column(self)
        head = QHBoxLayout()
        head.setSpacing(0)
        self.about = controls.label("", wrap=True)
        head.addWidget(self.about, 1)
        head.addSpacing(12)
        self.filter = controls.Combo()
        self.filter.setAccessibleName("Which entries are shown")
        self.filter.addItem("All entries", None)
        for key, (name, _icon, _color) in RESULTS.items():
            self.filter.addItem(name, key)
        self.filter.currentIndexChanged.connect(self.reload)
        head.addWidget(self.filter)
        head.addSpacing(6)
        self.restore_btn = controls.Button(
            "Restore all",
            tip="Puts back the mode, limits, fan curve, battery and keyboard settings from "
                "before LOQsmith's first change")
        self.restore_btn.clicked.connect(self.request_restore)
        head.addWidget(self.restore_btn)
        lay.addLayout(head)
        box = controls.card()
        inside = column(box, 0, (6, 6, 6, 6))
        self.table = controls.Table(self.COLUMNS)
        inside.addWidget(self.table)
        lay.addWidget(box, 1)
        self._icons: dict[str, QIcon] = {}

    def refresh(self) -> None:
        self.restore_btn.setEnabled(self.free)

    def set_curves(self, curves: dict) -> None:
        if curves != self.curves:
            self.curves = curves
            if self.isVisible():
                self.reload()

    def _icon(self, result: str) -> QIcon:
        if result not in self._icons:
            _name, icon, color = RESULTS[result]
            pixmap = QPixmap(32, 32)
            pixmap.setDevicePixelRatio(2)
            pixmap.fill(Qt.transparent)
            p = QPainter(pixmap)
            p.setRenderHint(QPainter.Antialiasing)
            icons.draw(p, icon, QRectF(1, 1, 14, 14), QColor(color), 1.7)
            p.end()
            self._icons[result] = QIcon(pixmap)
        return self._icons[result]

    @Slot()
    def reload(self) -> None:
        want = self.filter.currentData()
        try:
            entries = [e for e in reversed(journal.tail(300))
                       if want is None or journal.status_of(e) == want]
        except (OSError, ValueError) as e:             # what is shown stays
            self.about.setText(f"The log could not be read: {e}")
            return
        self.about.setText("Every change LOQsmith tried, refused ones too. The exact values:\n"
                           f"{journal.JOURNAL}")
        self.table.setRowCount(len(entries))
        for i, entry in enumerate(entries):
            result = journal.status_of(entry)
            cells = (time_of(entry), setting_of(entry), change_of(entry, self.curves),
                     RESULTS.get(result, (result,))[0], note_of(entry))
            for c, words in enumerate(cells):
                item = QTableWidgetItem(words)
                item.setToolTip(controls.tip(words))
                item.setForeground(QColor(theme.TEXT if c in (1, 2) else theme.SOFT))
                if c == 3 and result in RESULTS:
                    item.setIcon(self._icon(result))
                self.table.setItem(i, c, item)
        self.table.fit(2, 4)
