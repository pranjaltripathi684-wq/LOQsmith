# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Games tab: the game library with cover art, Play, and one-click game profiles."""
from pathlib import Path

from PySide6.QtCore import QFileInfo, QRect, QSize, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog,
                               QFileIconProvider, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QPushButton, QVBoxLayout, QWidget)

from .. import library

COVER = QSize(120, 180)
SOURCE_COLORS = {"steam": "#1b2838", "epic": "#2a2a2a", "gog": "#5c2d91",
                 "ubisoft": "#0070ff", "manual": "#374151"}


def _initials(name: str) -> str:
    words = [w for w in name.replace(":", " ").split() if w[:1].isalnum()]
    return "".join(w[0] for w in words[:2]).upper() or "?"


def cover_pixmap(game: dict, icons: QFileIconProvider | None = None) -> QPixmap:
    """The game's cover from the launcher's own cache, or a drawn tile with its initials
    (and the program's icon when there is one)."""
    path = game.get("cover")
    if path and Path(path).is_file():
        pix = QPixmap(path)
        if not pix.isNull():
            pix = pix.scaled(COVER, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            x, y = (pix.width() - COVER.width()) // 2, (pix.height() - COVER.height()) // 2
            return pix.copy(x, y, COVER.width(), COVER.height())
    pix = QPixmap(COVER)
    pix.fill(QColor(SOURCE_COLORS.get(game.get("source"), "#374151")))
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    launch = game.get("launch") or ""
    if icons is not None and launch.lower().endswith(".exe") and Path(launch).is_file():
        icon = icons.icon(QFileInfo(launch))
        icon.paint(p, QRect((COVER.width() - 48) // 2, 36, 48, 48))
    p.setPen(QColor("#f9fafb"))
    f = QFont()
    f.setPointSize(22)
    f.setWeight(QFont.DemiBold)
    p.setFont(f)
    p.drawText(QRect(0, 96, COVER.width(), 50), Qt.AlignCenter, _initials(game["name"]))
    f.setPointSize(8)
    f.setWeight(QFont.Normal)
    p.setFont(f)
    p.setPen(QColor("#d1d5db"))
    p.drawText(QRect(0, COVER.height() - 26, COVER.width(), 20), Qt.AlignCenter,
               library.SOURCES.get(game.get("source"), ""))
    p.end()
    return pix


class GamesPage(QWidget):
    request_scan = Signal()
    request_add = Signal(str, str)          # program path, name
    request_hide = Signal(str)              # game key
    request_unhide = Signal()
    request_overlay_auto = Signal(bool)
    launched = Signal(str)                  # game name (for the popup)

    def __init__(self, parent=None, starter=None):
        super().__init__(parent)
        self.games: list[dict] = []
        self.rules: list[dict] = []
        self.profiles = None                # AutomationPage, for one-click profiles
        self._starter = starter             # tests replace how games are started
        self._pixmaps: dict[str, QPixmap] = {}
        self._icons = QFileIconProvider()
        self._scanned_once = False
        outer = QVBoxLayout(self)

        bar = QHBoxLayout()
        self.search = QLineEdit(placeholderText="Search games")
        self.search.textChanged.connect(self._fill)
        self.source = QComboBox()
        self.source.addItem("All launchers", "")
        for key, label in library.SOURCES.items():
            self.source.addItem(label, key)
        self.source.currentIndexChanged.connect(self._fill)
        self.rescan_btn = QPushButton("Rescan")
        self.rescan_btn.clicked.connect(self._rescan)
        add = QPushButton("Add game…")
        add.clicked.connect(self._pick_program)
        bar.addWidget(self.search, 1)
        bar.addWidget(self.source)
        bar.addWidget(self.rescan_btn)
        bar.addWidget(add)
        outer.addLayout(bar)

        body = QHBoxLayout()
        self.grid = QListWidget()
        self.grid.setViewMode(QListWidget.IconMode)
        self.grid.setIconSize(COVER)
        self.grid.setGridSize(QSize(COVER.width() + 22, COVER.height() + 52))
        self.grid.setResizeMode(QListWidget.Adjust)
        self.grid.setMovement(QListWidget.Static)
        self.grid.setWordWrap(True)
        self.grid.setUniformItemSizes(True)
        self.grid.setSelectionMode(QAbstractItemView.SingleSelection)
        self.grid.currentItemChanged.connect(lambda *_: self._show_selected())
        self.grid.itemDoubleClicked.connect(lambda *_: self.play())
        body.addWidget(self.grid, 1)

        side = QFrame(objectName="card")
        side.setFixedWidth(270)
        sl = QVBoxLayout(side)
        self.title = QLabel("", objectName="h2", wordWrap=True)
        self.where = QLabel("", objectName="muted", wordWrap=True)
        self.runs_as = QLabel("", wordWrap=True)
        self.profile = QLabel("", wordWrap=True)
        for w in (self.title, self.where, self.runs_as, self.profile):
            sl.addWidget(w)
        self.buttons = {}
        for key, text, slot in (("play", "Play", self.play),
                                ("profile", "Make a profile", self.make_profile),
                                ("folder", "Open folder", self.open_folder),
                                ("hide", "Hide from library", self.hide)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            sl.addWidget(b)
            self.buttons[key] = b
        self.buttons["play"].setObjectName("primary")
        sl.addStretch(1)
        self.message = QLabel("", objectName="muted", wordWrap=True)
        sl.addWidget(self.message)
        body.addWidget(side)
        outer.addLayout(body, 1)

        foot = QHBoxLayout()
        self.overlay_auto = QCheckBox("Show the performance overlay while a game from this "
                                      "library runs")
        self.overlay_auto.toggled.connect(self.request_overlay_auto)
        self.count = QLabel("", objectName="muted")
        self.unhide_btn = QPushButton("Show hidden")
        self.unhide_btn.clicked.connect(self.request_unhide)
        foot.addWidget(self.overlay_auto, 1)
        foot.addWidget(self.count)
        foot.addWidget(self.unhide_btn)
        outer.addLayout(foot)
        self.empty = QLabel("No games found yet. LOQsmith looks in Steam, Epic Games, GOG and "
                            "Ubisoft Connect; add any other game with Add game….",
                            objectName="muted", wordWrap=True, alignment=Qt.AlignCenter)
        outer.addWidget(self.empty)
        self._show_selected()

    # ---- from the backend / window ---------------------------------------------------

    @Slot(dict)
    def update_library(self, data: dict) -> None:
        self.games = list(data.get("games") or [])
        self.overlay_auto.blockSignals(True)
        self.overlay_auto.setChecked(bool(data.get("overlay_auto")))
        self.overlay_auto.blockSignals(False)
        hidden = data.get("hidden") or 0
        when = (data.get("scanned") or "")[11:16]
        self.count.setText(f"{len(self.games)} games" + (f" · {hidden} hidden" if hidden else "")
                           + (f" · scanned {when}" if when else ""))
        self.unhide_btn.setVisible(bool(hidden))
        if data.get("problems"):
            self.message.setText("Not read: " + "; ".join(data["problems"]))
        self.rescan_btn.setEnabled(True)
        self._fill()

    @Slot(list)
    def set_rules(self, rules: list) -> None:
        self.rules = list(rules)
        self._show_selected()

    def showEvent(self, event):  # noqa: N802 - Qt name
        super().showEvent(event)
        if not self._scanned_once:          # look for games the first time the tab opens
            self._scanned_once = True
            self.request_scan.emit()

    # ---- list ------------------------------------------------------------------------

    def _fill(self) -> None:
        keep = self.selected()
        text = self.search.text().strip().casefold()
        source = self.source.currentData()
        self.grid.clear()
        shown = 0
        for game in self.games:
            if (text and text not in game["name"].casefold()) or (source and
                                                                    game["source"] != source):
                continue
            if game["key"] not in self._pixmaps:
                self._pixmaps[game["key"]] = cover_pixmap(game, self._icons)
            item = QListWidgetItem(QIcon(self._pixmaps[game["key"]]), game["name"])
            item.setData(Qt.UserRole, game["key"])
            item.setToolTip(f"{game['name']} ({library.SOURCES.get(game['source'], '')})")
            self.grid.addItem(item)
            shown += 1
            if keep and game["key"] == keep["key"]:
                self.grid.setCurrentItem(item)
        self.empty.setVisible(not self.games)
        self._show_selected()

    def selected(self) -> dict | None:
        item = self.grid.currentItem()
        key = item.data(Qt.UserRole) if item else None
        return next((g for g in self.games if g["key"] == key), None)

    def profile_rule(self, game: dict) -> dict | None:
        exes = set(game.get("exes") or [])
        return next((r for r in self.rules if r.get("when") == "app"
                     and exes & set(r.get("apps") or [])), None)

    def _show_selected(self) -> None:
        game = self.selected()
        for b in self.buttons.values():
            b.setEnabled(game is not None)
        if game is None:
            self.title.setText("Pick a game")
            for w in (self.where, self.runs_as, self.profile):
                w.setText("")
            return
        self.title.setText(game["name"])
        self.where.setText(library.SOURCES.get(game["source"], "") +
                           (f" · {game['folder']}" if game.get("folder") else ""))
        exes = game.get("exes") or []
        self.runs_as.setText("Runs as: " + (", ".join(exes) if exes else "not known yet "
                                            "(start it once, then pick it in a profile)"))
        rule = self.profile_rule(game)
        if rule:
            state = "on" if rule.get("enabled") else "switched off"
            self.profile.setText(f"Profile: {rule['name']} ({state})")
            self.buttons["profile"].setText("Edit profile")
        else:
            self.profile.setText("Profile: none. A profile switches settings while this "
                                 "game runs and puts them back afterwards.")
            self.buttons["profile"].setText("Make a profile")
        self.buttons["folder"].setEnabled(bool(game.get("folder")))

    # ---- actions ---------------------------------------------------------------------

    def play(self) -> None:
        game = self.selected()
        if game is None:
            return
        try:
            library.launch(game, self._starter)
        except (ValueError, OSError) as e:
            self.message.setText(f"Could not start it: {e}")
            return
        self.message.setText(f"Starting {game['name']}…")
        self.launched.emit(game["name"])

    def make_profile(self) -> None:
        game = self.selected()
        if game is not None and self.profiles is not None:
            self.profiles.profile_for(game, self.profile_rule(game))

    def open_folder(self) -> None:
        game = self.selected()
        if game and game.get("folder") and Path(game["folder"]).is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(game["folder"]))

    def hide(self) -> None:
        game = self.selected()
        if game is not None:
            self.request_hide.emit(game["key"])

    def _rescan(self) -> None:
        self.rescan_btn.setEnabled(False)
        self.message.setText("Looking for games…")
        self.request_scan.emit()

    def _pick_program(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Add a game", "", "Programs (*.exe)")
        if path:
            self.request_add.emit(path, Path(path).stem)
