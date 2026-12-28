# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""The Games page: every game on this PC as its logo, the launchers, Play, one-click game
profiles, and how the performance overlay looks."""
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QDesktopServices, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QFrame, QHBoxLayout, QLineEdit,
                               QListWidget, QListWidgetItem, QSizePolicy, QStyle,
                               QStyledItemDelegate, QVBoxLayout, QWidget)

from .. import library
from . import controls, theme
from .logos import ROUND, Logos
from .pages import Scroll, column
from .theme import mix, pen

FACE, LIGHT = 120, 10                        # a game's tile, and how far its light reaches
TILE = QSize(FACE + 2 * LIGHT, FACE + 2 * LIGHT)
LOGO = 88                                    # what a logo gets of the tile
KEY, PICTURE = Qt.UserRole, Qt.UserRole + 1
HIDE = {False: ("Hide", "Leave this game out of the list. “Show hidden” above brings it back."),
        True: ("Remove", "Take this game out of the library. “Add game…” brings it back.")}


def initials(name: str) -> str:
    words = [w for w in name.replace(":", " ").split() if w[:1].isalnum()]
    return "".join(w[0] for w in words[:2]).upper() or "?"


def draw_logo(p: QPainter, box: QRectF, logo: QPixmap | None, name: str) -> None:
    """Fill the box with the logo as soon as it is there. A game or launcher without any
    picture shows its initials: an empty tile would say nothing."""
    if logo is None:
        return
    if not logo.isNull():
        p.drawPixmap(box.topLeft(), logo)
        return
    p.setFont(theme.font(box.height() / 3, 650))
    p.setPen(QColor(theme.SOFT))
    p.drawText(box, Qt.AlignCenter | Qt.TextSingleLine, initials(name))


class Shelf(QListWidget):
    """The games, in as many columns as fit. They share the whole width."""

    def __init__(self):
        super().__init__()
        self.setViewMode(QListWidget.IconMode)
        self.setResizeMode(QListWidget.Adjust)
        self.setMovement(QListWidget.Static)
        self.setUniformItemSizes(True)
        self.setMouseTracking(True)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setAccessibleName("Games")

    def resizeEvent(self, e):  # noqa: N802
        # Qt always leaves the scroll bar's room free, whether there is a bar or not
        bar = self.style().pixelMetric(QStyle.PM_ScrollBarExtent, None, self.verticalScrollBar())
        room = self.width() - bar - 2
        columns = max(1, room // TILE.width())
        self.setGridSize(QSize(max(TILE.width(), room // columns), TILE.height()))
        super().resizeEvent(e)


class LogoDelegate(QStyledItemDelegate):
    """Draws one game: a plate with its logo, and light around the chosen one. The name is
    read out by a screen reader and shown under the mouse."""

    def __init__(self, page: "GamesPage"):
        super().__init__(page)
        self.page = page

    def sizeHint(self, _option, _index) -> QSize:  # noqa: N802
        return TILE

    def paint(self, p: QPainter, option, index) -> None:
        p.save()
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing
                         | QPainter.SmoothPixmapTransform)
        chosen = bool(option.state & QStyle.State_Selected)
        hover = bool(option.state & QStyle.State_MouseOver)
        tint, box = controls.accent(self.page), QRectF(0, 0, FACE, FACE)
        box.moveCenter(QRectF(option.rect).center())
        edge = theme.rounded(box, FACE * ROUND)
        if chosen:
            theme.glow(p, edge, tint, LIGHT, 1)
        shade = QLinearGradient(box.topLeft(), box.bottomLeft())
        shade.setColorAt(0, mix(theme.CARD, theme.STEEL, 0.1))
        shade.setColorAt(1, theme.CARD)
        p.fillPath(edge, shade)
        draw_logo(p, box, self.page.logos.get(index.data(PICTURE), FACE, LOGO,
                                              self.page.devicePixelRatioF()),
                  index.data(Qt.DisplayRole))
        p.setBrush(Qt.NoBrush)
        p.setPen(pen(tint, 1, 2.2) if chosen else pen(theme.GLASS, 0.75 if hover else 0.25, 1))
        p.drawPath(edge)
        p.restore()


class LauncherButton(controls.Button):
    """A launcher as its logo. A click opens it."""

    tall, radius, LOGO = 40, 10, 30

    def __init__(self, launcher: dict, logos: Logos):
        super().__init__(tip=f"Open {launcher['name']}")
        self.setAccessibleName(self.toolTip())
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.launcher, self.logos = launcher, logos

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self.tall, self.tall) + 2 * QSize(controls.GLOW, controls.GLOW)

    def draw_content(self, p: QPainter, box: QRectF, _ink: QColor) -> None:
        place = QRectF(0, 0, self.LOGO, self.LOGO)
        place.moveCenter(box.center())
        draw_logo(p, place, self.logos.get(self.launcher["logo"], self.LOGO, self.LOGO,
                                           self.devicePixelRatioF()), self.launcher["name"])


class GamesPage(QWidget):
    request_scan = Signal()
    request_look = Signal()                 # for new games only
    request_add = Signal(str, str)          # program path, name
    request_hide = Signal(str)              # game key
    request_unhide = Signal()
    request_overlay_auto = Signal(bool)
    request_overlay_look = Signal(str, str)  # size, corner
    launched = Signal(str)                  # game name (for the popup)

    def __init__(self, parent=None, starter=None):
        super().__init__(parent, objectName="page")
        self.games: list[dict] = []
        self.rules: list[dict] = []
        self.profiles = None                # AutomationPage, for one-click profiles
        self._starter = starter             # tests replace how games are started
        self.logos = Logos(self)
        self.logos.arrived.connect(self._draw_logos)
        self._scanned_once = False
        lay = column(self)

        bar = QHBoxLayout()
        bar.setSpacing(4)
        self.search = QLineEdit(placeholderText="Search games")
        self.search.setFont(theme.body(13))
        self.search.setMinimumHeight(32)
        self.search.textChanged.connect(self._fill)
        self.unhide_btn = controls.Button("Show hidden")
        self.unhide_btn.clicked.connect(self.request_unhide)
        self.unhide_btn.hide()
        self.source = controls.Combo()
        self.source.setAccessibleName("Which launcher's games are shown")
        self.source.addItem("All launchers", "")
        for key, words in library.SOURCES.items():
            self.source.addItem(words, key)
        self.source.currentIndexChanged.connect(self._fill)
        self.rescan_btn = controls.Button("Rescan")
        self.rescan_btn.clicked.connect(self._rescan)
        add = controls.Button("Add game…", tip="For a game that no launcher knows")
        add.clicked.connect(self._pick_program)
        bar.addWidget(self.search, 1)
        bar.addWidget(self.unhide_btn)
        bar.addWidget(self.source)
        bar.addWidget(self.rescan_btn)
        bar.addWidget(add)
        lay.addLayout(bar)

        body = QHBoxLayout()
        body.setSpacing(12)
        shelf = controls.card()
        inside = column(shelf, 0, (8, 2, 4, 8))
        inside.addLayout(self._make_launchers())
        line = QFrame(objectName="line")
        line.setFixedHeight(1)
        inside.addWidget(line)
        inside.addSpacing(6)
        self.grid = Shelf()
        self.grid.setItemDelegate(LogoDelegate(self))
        self.grid.currentItemChanged.connect(lambda *_: self._show_selected())
        self.grid.itemDoubleClicked.connect(lambda *_: self.play())
        self.empty = controls.Nothing("games")
        inside.addWidget(self.grid)
        inside.addWidget(self.empty)
        body.addWidget(shelf, 1)
        body.addWidget(self._make_details())
        lay.addLayout(body, 1)

        lay.addLayout(self._make_overlay_choices())
        self._fill()

    def _make_launchers(self) -> QHBoxLayout:
        """Above the games: the launchers, and how many games there are."""
        row = QHBoxLayout()
        row.setContentsMargins(10, 0, 8, 0)
        row.setSpacing(0)
        self.launchers: dict[str, LauncherButton] = {}
        self.launchers_title = controls.Short("Launchers", theme.body(12), theme.DIM)
        self.launchers_title.hide()
        self.launcher_row = QHBoxLayout()
        self.launcher_row.setContentsMargins(2, 0, 0, 0)
        self.count = controls.Short(font=theme.body(12), color=theme.DIM)
        self.count.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.count.setMinimumHeight(LauncherButton.tall + 2 * controls.GLOW)
        row.addWidget(self.launchers_title)
        row.addLayout(self.launcher_row)
        row.addWidget(self.count, 1)
        return row

    def _make_overlay_choices(self) -> QHBoxLayout:
        tip = ("To see the overlay now, right-click the LOQsmith icon next to the clock and pick "
               "“Performance overlay”.")
        row = QHBoxLayout()
        row.setSpacing(8)
        self.overlay_auto = controls.Check(
            "Show the performance overlay while I play",
            "It comes up when a game from this library starts and goes when the game ends")
        self.overlay_auto.toggled.connect(self.request_overlay_auto)
        self.overlay_size = controls.Segments(
            [(key, library.OVERLAY_SIZES[key]) for key in ("fps", "line", "full")], stretch=False)
        self.overlay_size.setToolTip(tip)
        self.overlay_corner = controls.Combo()
        self.overlay_corner.setAccessibleName("Corner of the screen for the overlay")
        self.overlay_corner.setToolTip(tip)
        for key, words in library.OVERLAY_CORNERS.items():
            self.overlay_corner.addItem(words, key)
        self._show_overlay_look(next(iter(library.OVERLAY_SIZES)),
                                next(iter(library.OVERLAY_CORNERS)))
        self.overlay_size.chosen.connect(self._overlay_look_chosen)
        self.overlay_corner.activated.connect(self._overlay_look_chosen)
        row.addWidget(self.overlay_auto)
        row.addSpacing(6)
        row.addWidget(self.overlay_size)
        row.addWidget(self.overlay_corner)
        row.addStretch()
        return row

    def _make_details(self) -> QWidget:
        card = controls.card()
        card.setFixedWidth(258)
        outer = column(card, 6, (16 - controls.GLOW, 14, 6, 12))
        inside = QWidget(objectName="clear")
        lay = column(inside, 4, (0, 0, 4, 0))
        self.title = controls.label("", "h2", wrap=True)
        self.title.setFont(theme.font(20, 600))
        self.where = controls.label("", "dim")
        self.folder = controls.Short(font=theme.body(12), color=theme.DIM, cut=Qt.ElideMiddle)
        self.runs_as = controls.label("", wrap=True)
        self.profile = controls.label("", wrap=True)
        self.message = controls.label("", "dim", wrap=True)
        self.message.hide()
        for w in (self.title, self.where, self.folder, self.runs_as, self.profile, self.message):
            w.setContentsMargins(controls.GLOW, 0, controls.GLOW, 0)    # in line with the buttons
        for w in (self.title, self.where, self.folder):
            lay.addWidget(w)
        for w in (self.runs_as, self.profile):
            lay.addSpacing(6)
            lay.addWidget(w)
        lay.addSpacing(8)
        keys, small = QVBoxLayout(), QHBoxLayout()
        keys.setSpacing(0)
        small.setSpacing(8)
        self.buttons = {}
        for key, slot, b, place in (
                ("play", self.play, controls.Button("Play", main=True), keys),
                ("profile", self.make_profile, controls.Button("Make a profile"), keys),
                ("folder", self.open_folder, controls.Link("Open folder"), small),
                ("hide", self.hide_game, controls.Link(*HIDE[False]), small)):
            b.clicked.connect(slot)
            place.addWidget(b)
            self.buttons[key] = b
        small.addStretch()
        lay.addLayout(keys)
        lay.addLayout(small)
        lay.addStretch()
        outer.addWidget(Scroll(inside), 1)
        outer.addWidget(self.message)                # below, where it is always seen
        return card

    def _tell(self, words: str) -> None:
        self.message.setText(words)
        self.message.setVisible(bool(words))

    def _draw_logos(self) -> None:
        self.grid.viewport().update()
        for button in self.launchers.values():
            button.update()

    # ---- from the backend / window ---------------------------------------------------

    @Slot(dict)
    def update_library(self, data: dict) -> None:
        """Comes every few minutes. What has not changed is left alone, so that the list does
        not move while somebody reads it."""
        self.overlay_auto.blockSignals(True)
        self.overlay_auto.setChecked(bool(data.get("overlay_auto")))
        self.overlay_auto.blockSignals(False)
        self._show_overlay_look(data.get("overlay_size"), data.get("overlay_corner"))
        self._show_launchers(data.get("launchers") or [])
        games, hidden = list(data.get("games") or []), data.get("hidden") or 0
        count = f"{len(games) or 'No'} game{'s' * (len(games) != 1)}"
        self.count.setText(count if games else "")
        self.unhide_btn.setText(f"Show hidden ({hidden})")
        self.unhide_btn.setVisible(bool(hidden))
        if games != self.games:
            self.games = games
            self._fill()
        rescanned = not self.rescan_btn.isEnabled()
        if rescanned:
            self.rescan_btn.setEnabled(True)
            self.logos.forget()
            self._draw_logos()
            self._tell(f"{count} found.")
        if data.get("problems"):
            self._tell("Not read: " + "; ".join(data["problems"]))

    def _overlay_look_chosen(self, _which) -> None:
        size = next(key for key, b in self.overlay_size.buttons.items() if b.isChecked())
        self.request_overlay_look.emit(size, self.overlay_corner.currentData())

    def _show_overlay_look(self, size: str, corner: str) -> None:
        self.overlay_size.choose(size)
        self.overlay_corner.setCurrentIndex(self.overlay_corner.findData(corner))

    def _show_launchers(self, launchers: list[dict]) -> None:
        if launchers == [b.launcher for b in self.launchers.values()]:
            return
        for button in self.launchers.values():
            self.launcher_row.removeWidget(button)
            button.hide()
            button.deleteLater()
        self.launchers = {}
        for launcher in launchers:
            button = LauncherButton(launcher, self.logos)
            button.clicked.connect(lambda _=False, b=button: self.open_launcher(b.launcher))
            self.launcher_row.addWidget(button)
            self.launchers[launcher["key"]] = button
        self.launchers_title.setVisible(bool(launchers))

    @Slot(list)
    def set_rules(self, rules: list) -> None:
        self.rules = list(rules)
        self._show_selected()

    def showEvent(self, event):  # noqa: N802 - Qt name
        super().showEvent(event)
        (self.request_look if self._scanned_once else self.request_scan).emit()
        self._scanned_once = True

    # ---- list ------------------------------------------------------------------------

    def _fill(self) -> None:
        keep = self.selected()
        text = self.search.text().strip().casefold()
        source = self.source.currentData()
        self.grid.clear()
        for game in self.games:
            if (text and text not in game["name"].casefold()) or (source and
                                                                    game["source"] != source):
                continue
            item = QListWidgetItem(game["name"])
            item.setData(KEY, game["key"])
            item.setData(PICTURE, game.get("logo"))
            item.setToolTip(controls.tip(
                f"{game['name']} ({library.SOURCES.get(game['source'], '')})"))
            self.grid.addItem(item)
            if keep and game["key"] == keep["key"]:
                self.grid.setCurrentItem(item)
        found = self.grid.count() > 0
        self.grid.setVisible(found)
        self.empty.setVisible(not found)
        *names, last = (name for key, name in library.SOURCES.items() if key != "manual")
        self.empty.setText(
            f"No games found yet. LOQsmith finds games from {', '.join(names)} and {last} by "
            "itself. Add any other game with “Add game…”." if not self.games else
            f"No game matches “{self.search.text().strip()}”." if text else
            f"No games found from {self.source.currentText()}.")
        self._show_selected()

    def selected(self) -> dict | None:
        item = self.grid.currentItem()
        key = item.data(KEY) if item else None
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
            for w in (self.where, self.folder, self.runs_as, self.profile):
                w.setText("")
            self.buttons["profile"].setText("Make a profile")
            return
        self.title.setText(game["name"])
        self.where.setText(library.SOURCES.get(game["source"], ""))
        self.folder.setText(game.get("folder") or "")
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
        words, tip = HIDE[game["source"] == "manual"]
        self.buttons["hide"].setText(words)
        self.buttons["hide"].setToolTip(tip)

    # ---- actions ---------------------------------------------------------------------

    def play(self) -> None:
        game = self.selected()
        if game is not None and self._start(library.launch, game, f"Starting {game['name']}…"):
            self.launched.emit(game["name"])

    def open_launcher(self, launcher: dict) -> None:
        self._start(library.open_launcher, launcher["key"], f"Opening {launcher['name']}…")

    def _start(self, start, what, words: str) -> bool:
        try:
            start(what, self._starter)
        except (ValueError, OSError) as e:
            self._tell(f"Could not start it: {e}")
            return False
        self._tell(words)
        return True

    def make_profile(self) -> None:
        game = self.selected()
        if game is not None and self.profiles is not None:
            self.profiles.profile_for(game, self.profile_rule(game))

    def open_folder(self) -> None:
        game = self.selected()
        if game and game.get("folder") and Path(game["folder"]).is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(game["folder"]))

    def hide_game(self) -> None:
        game = self.selected()
        if game is not None:
            self.request_hide.emit(game["key"])

    def _rescan(self) -> None:
        self.rescan_btn.setEnabled(False)
        self._tell("Looking for games…")
        self.request_scan.emit()

    def _pick_program(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Add a game", "", "Programs (*.exe)")
        if path:
            self.request_add.emit(path, Path(path).stem)
