# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""The Automation page: rules that change settings by themselves, and the editor for one."""
from PySide6.QtCore import QEvent, QRectF, Qt, Signal, Slot
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QGridLayout, QHBoxLayout, QHeaderView,
                               QLineEdit, QListWidget, QStyle, QStyledItemDelegate,
                               QTableWidgetItem, QWidget)

from .. import automation as au
from .. import sysinfo
from . import controls, theme
from .pages import column, titled_card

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
        title = "Edit rule" if rule.get("id") else "New rule"
        self.setWindowTitle(title)
        self.setMinimumWidth(500)
        controls.dress(self, parent.window().property("mode") if parent else None)
        self.rule_id, self.enabled = rule.get("id"), rule.get("enabled", True)
        self.result_rule: dict | None = None
        lay = column(self, 10, (16, 8, 16, 10))
        head = controls.label(title, "h2")
        head.setFont(theme.font(24, 600))
        lay.addWidget(head)

        row = QHBoxLayout()
        self.name = self._line(rule.get("name", ""), "For example Gaming, or On battery")
        self.name.setMaxLength(au.MAX_NAME)
        self.name.setAccessibleName("Name of the rule")
        row.addWidget(controls.label("Name", "name"))
        row.addSpacing(8)
        row.addWidget(self.name, 1)
        lay.addLayout(row)

        box, inside = titled_card("When")
        when = controls.Segments([("battery", "On battery"), ("ac", "Plugged in"),
                                  ("app", "While an app runs")])
        self.when_buttons = when.buttons
        inside.addWidget(when)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.apps = self._line(", ".join(rule.get("apps", [])), "game.exe, launcher.exe")
        self.apps.setAccessibleName("Apps, with commas between them")
        self.pick = controls.Combo()
        self.pick.addItem("Add a running app…")
        self.pick.addItems(apps or [])
        self.pick.setFixedWidth(180)
        self.pick.activated.connect(self._add_app)
        row.addWidget(self.apps, 1)
        row.addWidget(self.pick)
        inside.addLayout(row)
        when.choose(rule.get("when", "battery"))
        when.group.buttonToggled.connect(lambda *_: self._sync())
        lay.addWidget(box)

        box, inside = titled_card("Change")
        grid = QGridLayout()
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)
        inside.addLayout(grid)
        self.checks: dict[str, controls.Check] = {}
        self.values: dict[str, controls.Combo] = {}
        do = rule.get("do", {})
        for i, key in enumerate(au.SETTINGS):
            check, combo = controls.Check(au.LABELS[key]), controls.Combo()
            check.setMinimumWidth(150)
            combo.setAccessibleName(au.LABELS[key])
            for text, value in OPTIONS[key] + ([(f"{hz} Hz", hz) for hz in sorted(set(rates or []))]
                                               if key == "refresh_rate" else []):
                combo.addItem(text, value)
            if key in do:
                check.setChecked(True)
                at = combo.findData(do[key])
                if at < 0:                        # e.g. a rate this screen does not offer
                    combo.addItem(str(do[key]), do[key])
                    at = combo.count() - 1
                combo.setCurrentIndex(at)
            combo.setEnabled(check.isChecked())
            check.toggled.connect(combo.setEnabled)
            grid.addWidget(check, i, 0)
            grid.addWidget(combo, i, 1)
            self.checks[key], self.values[key] = check, combo
        lay.addWidget(box)

        lay.addWidget(controls.label(
            "When the rule ends, each setting goes back to what it was before, unless you "
            "changed it yourself. The Cool and Max fan curves run in Custom mode.", "dim",
            wrap=True))
        self.error = controls.label("", "warn", wrap=True)
        self.error.hide()
        lay.addWidget(self.error)
        row = QHBoxLayout()
        row.setSpacing(0)
        row.addStretch()
        for words, slot in (("Cancel", self.reject), ("Save rule", self._accept)):
            b = controls.Button(words, main=slot == self._accept)
            b.setAutoDefault(False)
            b.setDefault(b.main)                  # the Enter key saves
            b.clicked.connect(slot)
            row.addWidget(b)
        lay.addLayout(row)
        self._sync()
        self.name.setFocus()

    @staticmethod
    def _line(words: str, hint: str) -> QLineEdit:
        line = QLineEdit(words)
        line.setPlaceholderText(hint)
        line.setFont(theme.body(13))
        line.setMinimumHeight(32)
        return line

    def showEvent(self, e):  # noqa: N802
        theme.dress_title_bar(self)
        super().showEvent(e)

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


class SwitchDelegate(QStyledItemDelegate):
    """A rule's check box in the app's look. A click anywhere in its cell switches the rule."""

    def paint(self, p: QPainter, option, index) -> None:
        tint = controls.accent(self.parent())
        if option.state & QStyle.State_Selected:
            p.fillRect(option.rect, theme.active_fill(tint))
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        middle = QRectF(option.rect).center()
        controls.paint_check(p, QRectF(middle.x() - 8.5, middle.y() - 8.5, 17, 17), self.on(index),
                             tint, hover=bool(option.state & QStyle.State_MouseOver))
        p.restore()

    @staticmethod
    def on(index) -> bool:
        return Qt.CheckState(index.data(Qt.CheckStateRole)) == Qt.Checked

    def editorEvent(self, event, model, _option, index) -> bool:  # noqa: N802
        if (event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton
                or event.type() == QEvent.KeyPress and event.key() == Qt.Key_Space):
            state = Qt.Unchecked if self.on(index) else Qt.Checked
            return model.setData(index, state, Qt.CheckStateRole)
        return False


class AutomationPage(QWidget):
    """The rule list. Changes go to the backend as a whole new list (rules_changed)."""

    rules_changed = Signal(list)
    rules_updated = Signal(list)        # the current rules, e.g. for the Games page

    def __init__(self, parent=None):
        super().__init__(parent, objectName="page")
        self.rules: list[dict] = []     # with every change made here, read by the backend or not
        self.shown: list[str] = []      # the id of the rule in each row of the table
        self.sent = 0                   # how many lists went to the backend
        self.active: set[str] = set()
        self.rates: list[int] = []
        lay = column(self)
        lay.addWidget(controls.label(
            "Rules change settings by themselves, when you unplug or while a game runs, and put "
            "them back afterwards. If two of them disagree, app rules win over power rules, "
            "then the one that is higher in the list.", wrap=True))

        box = controls.card()
        inside = column(box, 0, (6, 6, 6, 6))
        self.table = controls.Table(("On", "Rule", "When", "Changes"), row=40)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setItemDelegateForColumn(0, SwitchDelegate(self.table))
        self.table.setMouseTracking(True)
        self.table.hide()                         # until there are rules
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.resizeSection(0, 48)
        for c in (2, 3):
            header.setSectionResizeMode(c, QHeaderView.Stretch)
        self.table.itemChanged.connect(self._toggled)
        self.table.itemDoubleClicked.connect(lambda item: item.column() and self.edit_rule())
        self.table.itemSelectionChanged.connect(self._sync_buttons)
        self.empty = controls.Nothing("automation")
        self.empty.setText("No rules yet. Add one for the time on battery, or for a game.")
        inside.addWidget(self.table)
        inside.addWidget(self.empty)
        lay.addWidget(box, 3)

        row = QHBoxLayout()
        row.setSpacing(0)
        self.buttons = {}
        for key, text, slot in (("add", "Add rule…", self.add_rule),
                                ("edit", "Edit…", self.edit_rule),
                                ("delete", "Delete", self.delete_rule),
                                ("up", "Move up", lambda: self.move_rule(-1)),
                                ("down", "Move down", lambda: self.move_rule(1))):
            b = controls.Button(text, main=key == "add")
            b.clicked.connect(slot)
            row.addWidget(b)
            self.buttons[key] = b
        row.addStretch(1)
        lay.addLayout(row)

        self.problems = controls.label("", "warn", wrap=True)
        self.problems.hide()
        lay.addWidget(self.problems)
        box, inside = titled_card("Recent activity")
        self.activity = QListWidget()
        self.activity.setFont(theme.body(13))
        self.activity.setFocusPolicy(Qt.NoFocus)       # only to read
        self.activity.setSelectionMode(QAbstractItemView.NoSelection)
        inside.addWidget(self.activity)
        lay.addWidget(box, 2)
        self.dialog: RuleDialog | None = None    # open editor (tests drive it directly)
        self._sync_buttons()

    # ---- from the backend ----------------------------------------------------------

    @Slot(dict)
    def update_automation(self, data: dict) -> None:
        if data.get("read", self.sent) < self.sent:
            return                      # from before the last change here; its answer follows
        selected = self.selected_id()
        self.rules = [dict(r) for r in data.get("rules", [])]
        self.shown = [r["id"] for r in self.rules]
        self.active = set(data.get("active", []))
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.rules))
        for i, r in enumerate(self.rules):
            on = QTableWidgetItem()
            on.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            on.setCheckState(Qt.Checked if r["enabled"] else Qt.Unchecked)
            name = QTableWidgetItem(("● " if r["id"] in self.active else "") + r["name"])
            name.setFont(theme.font(14, 500))
            name.setForeground(QColor(theme.TEXT))
            if r["id"] in self.active:
                name.setForeground(QColor(theme.OK))
                name.setToolTip("Active now")
            does = au.describe_do(r)
            cells = [on, name]
            for words in (au.describe_when(r), does[:1].upper() + does[1:]):
                cells.append(QTableWidgetItem(words))
                cells[-1].setToolTip(controls.tip(words))
            for c, item in enumerate(cells):
                self.table.setItem(i, c, item)
            if r["id"] == selected:
                self.table.selectRow(i)
        self.table.blockSignals(False)
        self.table.setVisible(bool(self.rules))
        self.empty.setVisible(not self.rules)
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
        return self.shown[i] if 0 <= i < len(self.shown) else None

    def _sync_buttons(self) -> None:
        i = self.selected_row()
        for key in ("edit", "delete", "up", "down"):
            self.buttons[key].setEnabled(i >= 0)
        self.buttons["add"].setEnabled(len(self.rules) < au.MAX_RULES)

    def _send(self, rules: list[dict]) -> None:
        """Kept here at once, so that the next change builds on it. The backend can be busy for
        seconds, and up to its answer the table shows the rules from before: that is why every
        change goes by a rule's id and not by its row."""
        self.rules = [dict(r) for r in rules]
        self.sent += 1
        self.rules_changed.emit([dict(r) for r in rules])

    def _toggled(self, item: QTableWidgetItem) -> None:
        if item.column() != 0 or not 0 <= item.row() < len(self.shown):
            return
        rid, on = self.shown[item.row()], item.checkState() == Qt.Checked
        self._send([{**r, "enabled": on} if r["id"] == rid else r for r in self.rules])

    def _open(self, rule: dict | None) -> dict | None:
        self.dialog = RuleDialog(self, rule, sysinfo.apps_to_pick(), self.rates)
        try:
            return self.dialog.result_rule if self.dialog.exec() == QDialog.Accepted else None
        finally:
            self.dialog = None

    def profile_for(self, game: dict, rule: dict | None = None) -> None:
        """A game's profile: edit its rule, or start a new one with the game's programs
        and sensible gaming settings filled in."""
        if rule is not None and self._edit(rule["id"]):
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
        self._edit(self.selected_id())

    def _edit(self, rid: str | None) -> bool:
        """False if there is no such rule."""
        rule = next((r for r in self.rules if r["id"] == rid), None)
        changed = self._open(rule) if rule else None
        if changed:
            self._send([changed if r["id"] == rid else r for r in self.rules])
        return rule is not None

    def delete_rule(self) -> None:
        rid = self.selected_id()
        if rid:
            self._send([r for r in self.rules if r["id"] != rid])

    def move_rule(self, step: int) -> None:
        ids, rid = [r["id"] for r in self.rules], self.selected_id()
        i = ids.index(rid) if rid in ids else -1
        j = i + step
        if i < 0 or not 0 <= j < len(self.rules):
            return
        rules = list(self.rules)
        rules[i], rules[j] = rules[j], rules[i]
        self._send(rules)
