# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Automation tab: rules that change settings by themselves, and the editor for one rule."""
from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox, QFormLayout, QGridLayout, QGroupBox,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
                               QPushButton, QRadioButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from .. import automation as au
from .. import sysinfo

ACTIVE_COLOR = "#34d399"
# The editor is its own window, so it gets the main window's dark look explicitly
DIALOG_STYLE = """
QDialog { background: #0f1115; }
QDialog QWidget { color: #d1d5db; font-size: 13px; }
QGroupBox { border: 1px solid #222631; border-radius: 8px; margin-top: 16px;
            padding: 10px 8px 8px 8px; color: #9ca3af; font-weight: 600; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }
QLineEdit { background: #151820; border: 1px solid #2b303b; border-radius: 6px;
            padding: 5px 8px; color: #f9fafb; }
QLineEdit:disabled, QComboBox:disabled { color: #6b7280; }
QComboBox { background: #1a1d24; border: 1px solid #2b303b; border-radius: 6px;
            padding: 4px 8px; color: #f9fafb; }
QComboBox QAbstractItemView { background: #1a1d24; color: #f9fafb;
                              selection-background-color: #2b303b; }
QPushButton { background: #1a1d24; border: 1px solid #2b303b; border-radius: 6px;
              padding: 6px 16px; color: #f9fafb; }
QPushButton:hover { border-color: #4b5563; }
QRadioButton, QCheckBox { spacing: 8px; }
"""
OPTIONS = {
    "power_mode": [("Quiet", "quiet"), ("Balanced", "balanced"),
                   ("Performance", "performance"), ("Custom", "custom")],
    "fans": [("Lenovo's curve", "lenovo"), ("Cool", "cool"), ("Max", "max")],
    "battery_mode": [("Normal", "normal"), ("Conserve (stops at about 80%)", "conservation"),
                     ("Rapid charge", "rapid")],
    "keyboard_light": [("Off", 0), ("Low", 1), ("High", 2)],
    "refresh_rate": [("Lowest", "lowest"), ("Highest", "highest")],
}


class RuleDialog(QDialog):
    """Edit one rule. Checked with the same rules as the saved file before it closes."""

    def __init__(self, parent=None, rule: dict | None = None, apps: list[str] | None = None,
                 rates: list[int] | None = None):
        super().__init__(parent)
        rule = rule or {}
        self.setWindowTitle("Edit rule" if rule.get("id") else "New rule")
        self.setMinimumWidth(460)
        self.setStyleSheet(DIALOG_STYLE)
        self.rule_id, self.enabled = rule.get("id"), rule.get("enabled", True)
        self.result_rule: dict | None = None
        lay = QVBoxLayout(self)

        form = QFormLayout()
        self.name = QLineEdit(rule.get("name", ""))
        self.name.setMaxLength(au.MAX_NAME)
        self.name.setPlaceholderText("e.g. Gaming, On battery")
        form.addRow("Name", self.name)
        lay.addLayout(form)

        when_box = QGroupBox("When")
        wl = QVBoxLayout(when_box)
        self.when_group = QButtonGroup(self)
        self.when_buttons: dict[str, QRadioButton] = {}
        for key, text in (("battery", "On battery"), ("ac", "Plugged in"),
                          ("app", "While one of these apps runs")):
            b = QRadioButton(text)
            self.when_group.addButton(b)
            self.when_buttons[key] = b
            wl.addWidget(b)
        row = QHBoxLayout()
        self.apps = QLineEdit(", ".join(rule.get("apps", [])))
        self.apps.setPlaceholderText("game.exe, launcher.exe")
        self.pick = QComboBox()
        self.pick.addItem("Add a running app…")
        self.pick.addItems(apps or [])
        self.pick.activated.connect(self._add_app)
        row.addWidget(self.apps, 1)
        row.addWidget(self.pick)
        wl.addLayout(row)
        self.when_buttons[rule.get("when", "battery")].setChecked(True)
        self.when_group.buttonToggled.connect(lambda *_: self._sync())
        lay.addWidget(when_box)

        do_box = QGroupBox("Change")
        grid = QGridLayout(do_box)
        self.checks: dict[str, QCheckBox] = {}
        self.values: dict[str, QComboBox] = {}
        do = rule.get("do", {})
        for i, key in enumerate(au.SETTINGS):
            cb, combo = QCheckBox(au.LABELS[key]), QComboBox()
            choices = OPTIONS[key] + ([(f"{hz} Hz", hz) for hz in sorted(set(rates or []))]
                                      if key == "refresh_rate" else [])
            for text, value in choices:
                combo.addItem(text, value)
            if key in do:
                cb.setChecked(True)
                idx = combo.findData(do[key])
                if idx < 0:                       # e.g. a rate this screen does not offer
                    combo.addItem(str(do[key]), do[key])
                    idx = combo.count() - 1
                combo.setCurrentIndex(idx)
            combo.setEnabled(cb.isChecked())
            cb.toggled.connect(combo.setEnabled)
            grid.addWidget(cb, i, 0)
            grid.addWidget(combo, i, 1)
            self.checks[key], self.values[key] = cb, combo
        grid.setColumnStretch(1, 1)
        lay.addWidget(do_box)

        hint = QLabel("App rules win over power rules. When a rule ends, each setting goes "
                      "back to what it was before, unless you changed it yourself. The Cool "
                      "and Max fan curves run in Custom mode.", wordWrap=True)
        hint.setStyleSheet("color: #9ca3af;")
        lay.addWidget(hint)
        self.error = QLabel(wordWrap=True)
        self.error.setStyleSheet("color: #fbbf24;")
        self.error.hide()
        lay.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self._sync()

    def _when(self) -> str:
        return next(k for k, b in self.when_buttons.items() if b.isChecked())

    def _sync(self) -> None:
        on = self._when() == "app"
        self.apps.setEnabled(on)
        self.pick.setEnabled(on)

    def _add_app(self, index: int) -> None:
        if index <= 0:
            return
        name = self.pick.itemText(index)
        have = [a.strip() for a in self.apps.text().split(",") if a.strip()]
        if name not in have:
            have.append(name)
        self.apps.setText(", ".join(have))
        self.pick.setCurrentIndex(0)

    def raw(self) -> dict:
        when = self._when()
        raw = {"name": self.name.text(), "enabled": self.enabled, "when": when,
               "apps": ([a.strip() for a in self.apps.text().split(",") if a.strip()]
                        if when == "app" else []),
               "do": {k: self.values[k].currentData() for k, cb in self.checks.items()
                      if cb.isChecked()}}
        if self.rule_id:
            raw["id"] = self.rule_id
        return raw

    def _accept(self) -> None:
        try:
            self.result_rule = au.validate_rule(self.raw())
        except ValueError as e:
            self.error.setText(str(e))
            self.error.show()
            return
        self.accept()


class AutomationPage(QWidget):
    """The rule list. Changes go to the backend as a whole new list (rules_changed)."""

    rules_changed = Signal(list)
    rules_updated = Signal(list)        # the current rules, e.g. for the Games tab

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rules: list[dict] = []
        self.active: set[str] = set()
        self.rates: list[int] = []
        self._select_after: str | None = None     # rule to select once the list comes back
        lay = QVBoxLayout(self)
        intro = QLabel("Rules change settings by themselves: when you unplug, or while a game "
                       "runs. App rules win over power rules, and a rule higher in the list "
                       "wins. When a rule ends, each setting goes back to what it was, unless "
                       "you changed it yourself. History shows every change with the rule's "
                       "name.", objectName="muted", wordWrap=True)
        lay.addWidget(intro)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["On", "Rule", "When", "Changes"])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.itemChanged.connect(self._toggled)
        self.table.itemDoubleClicked.connect(lambda *_: self.edit_rule())
        self.table.itemSelectionChanged.connect(self._sync_buttons)
        lay.addWidget(self.table, 2)

        row = QHBoxLayout()
        self.buttons = {}
        for key, text, slot in (("add", "Add rule…", self.add_rule),
                                ("edit", "Edit…", self.edit_rule),
                                ("delete", "Delete", self.delete_rule),
                                ("up", "Move up", lambda: self.move(-1)),
                                ("down", "Move down", lambda: self.move(1))):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
            self.buttons[key] = b
        row.addStretch(1)
        lay.addLayout(row)

        self.problems = QLabel(wordWrap=True)
        self.problems.setStyleSheet("color: #fbbf24;")
        self.problems.hide()
        lay.addWidget(self.problems)
        lay.addWidget(QLabel("Recent activity", objectName="h2"))
        self.activity = QListWidget()
        lay.addWidget(self.activity, 1)
        self.dialog: RuleDialog | None = None    # open editor (tests drive it directly)

    # ---- from the backend ----------------------------------------------------------

    @Slot(dict)
    def update_automation(self, data: dict) -> None:
        selected = self._select_after or self.selected_id()
        self._select_after = None
        self.rules = [dict(r) for r in data.get("rules", [])]
        self.active = set(data.get("active", []))
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.rules))
        for i, r in enumerate(self.rules):
            on = QTableWidgetItem()
            on.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            on.setCheckState(Qt.Checked if r["enabled"] else Qt.Unchecked)
            name = QTableWidgetItem(("● " if r["id"] in self.active else "") + r["name"])
            if r["id"] in self.active:
                name.setForeground(QColor(ACTIVE_COLOR))
                name.setToolTip("Active now")
            for c, item in enumerate((on, name, QTableWidgetItem(au.describe_when(r)),
                                      QTableWidgetItem(au.describe_do(r)))):
                self.table.setItem(i, c, item)
            if r["id"] == selected:
                self.table.selectRow(i)
        self.table.blockSignals(False)
        problems = data.get("problems") or []
        self.problems.setText("Some saved rules were left out: " + "; ".join(problems))
        self.problems.setVisible(bool(problems))
        self.activity.clear()
        self.activity.addItems(list(reversed(data.get("log") or [])) or ["Nothing yet."])
        self._sync_buttons()
        self.rules_updated.emit([dict(r) for r in self.rules])

    def set_rates(self, rates) -> None:
        self.rates = list(rates or [])

    # ---- editing -------------------------------------------------------------------

    def selected_row(self) -> int:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        return rows[0].row() if rows else -1

    def selected_id(self) -> str | None:
        i = self.selected_row()
        return self.rules[i]["id"] if 0 <= i < len(self.rules) else None

    def _sync_buttons(self) -> None:
        i = self.selected_row()
        for key in ("edit", "delete", "up", "down"):
            self.buttons[key].setEnabled(i >= 0)
        self.buttons["add"].setEnabled(len(self.rules) < au.MAX_RULES)

    def _send(self, rules: list[dict]) -> None:
        self.rules_changed.emit([dict(r) for r in rules])

    def _toggled(self, item: QTableWidgetItem) -> None:
        if item.column() != 0 or not 0 <= item.row() < len(self.rules):
            return
        rules = [dict(r) for r in self.rules]
        rules[item.row()]["enabled"] = item.checkState() == Qt.Checked
        self._send(rules)

    def _open(self, rule: dict | None) -> dict | None:
        self.dialog = RuleDialog(self, rule, sysinfo.apps_to_pick(), self.rates)
        try:
            return self.dialog.result_rule if self.dialog.exec() == QDialog.Accepted else None
        finally:
            self.dialog = None

    def profile_for(self, game: dict, rule: dict | None = None) -> None:
        """A game's profile: edit its rule, or start a new one with the game's programs
        and sensible gaming settings filled in."""
        if rule is not None:
            i = next((i for i, r in enumerate(self.rules) if r["id"] == rule["id"]), -1)
            if i >= 0:
                changed = self._open(self.rules[i])
                if changed:
                    rules = list(self.rules)
                    rules[i] = changed
                    self._send(rules)
                return
        draft = {"name": game["name"][:au.MAX_NAME], "enabled": True, "when": "app",
                 "apps": list(game.get("exes") or [])[:au.MAX_APPS],
                 "do": {"power_mode": "performance", "refresh_rate": "highest"}}
        new = self._open(draft)
        if new:
            self._send(self.rules + [new])

    def add_rule(self) -> None:
        new = self._open(None)
        if new:
            self._send(self.rules + [new])

    def edit_rule(self) -> None:
        i = self.selected_row()
        if i < 0:
            return
        changed = self._open(self.rules[i])
        if changed:
            rules = list(self.rules)
            rules[i] = changed
            self._send(rules)

    def delete_rule(self) -> None:
        i = self.selected_row()
        if i >= 0:
            self._send(self.rules[:i] + self.rules[i + 1:])

    def move(self, step: int) -> None:
        i = self.selected_row()
        j = i + step
        if i < 0 or not 0 <= j < len(self.rules):
            return
        rules = list(self.rules)
        rules[i], rules[j] = rules[j], rules[i]
        self._select_after = rules[j]["id"]
        self._send(rules)
