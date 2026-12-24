# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""The Games page: the game library with cover art, Play, and one-click game profiles."""
from pathlib import Path

from PySide6.QtCore import QFileInfo, QPointF, QRect, QRectF, QSize, Qt, QUrl, Signal, Slot
from PySide6.QtGui import (QBrush, QColor, QDesktopServices, QFontMetricsF, QImage,
                           QLinearGradient, QPainter, QPainterPath, QPixmap)
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QFileIconProvider, QHBoxLayout,
                               QLineEdit, QListWidget, QListWidgetItem, QStyle,
                               QStyledItemDelegate, QVBoxLayout, QWidget)

from .. import library
from . import controls, icons, theme
from .pages import Scroll, column
from .theme import col, mix, pen

COVER = QSize(120, 180)
TILE = QSize(COVER.width() + 20, COVER.height() + 58)      # with the room for its name
SOURCE_COLORS = {"steam": "#62b6ea", "epic": "#dfe7ee", "gog": "#b06cf2", "ubisoft": "#4c8dff",
                 "manual": "#5fc9b8"}
KEY, PROFILE = Qt.UserRole, Qt.UserRole + 1


def _initials(name: str) -> str:
    words = [w for w in name.replace(":", " ").split() if w[:1].isalnum()]
    return "".join(w[0] for w in words[:2]).upper() or "?"


def cover_pixmap(game: dict, provider: QFileIconProvider | None = None,
                 ratio: float = 1.0) -> QPixmap:
    """The game's cover from the launcher's own cache, or a drawn one. ratio: the screen's
    pixels per unit, so that it is sharp at 125 % too."""
    size = QSize(round(COVER.width() * ratio), round(COVER.height() * ratio))
    path = game.get("cover")
    picture = QImage(path) if path and Path(path).is_file() else QImage()
    if picture.isNull():
        picture = _drawn_cover(game, provider, size, ratio)
    else:
        picture = picture.scaled(size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        picture = picture.copy((picture.width() - size.width()) // 2,
                               (picture.height() - size.height()) // 2,
                               size.width(), size.height())
    picture.setDevicePixelRatio(1)
    out = QPixmap(size)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(picture))
    p.drawRoundedRect(QRectF(0, 0, size.width(), size.height()), 8 * ratio, 8 * ratio)
    p.end()
    out.setDevicePixelRatio(ratio)
    return out


def _drawn_cover(game: dict, provider: QFileIconProvider | None, size: QSize,
                 ratio: float) -> QImage:
    """For a game without a cover: its initials as light above a floor of lines, like the
    laptop on the Dashboard, and the program's own icon if there is one."""
    w, h, tint = COVER.width(), COVER.height(), QColor(
        SOURCE_COLORS.get(game.get("source"), SOURCE_COLORS["manual"]))
    picture = QImage(size, QImage.Format_ARGB32_Premultiplied)
    p = QPainter(picture)
    p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
    p.scale(size.width() / w, size.height() / h)
    shade = QLinearGradient(0, 0, 0, h)
    for at, part in ((0, 0.30), (0.62, 0.07), (1, 0.20)):
        shade.setColorAt(at, mix(theme.WELL, tint, part))
    p.fillRect(QRectF(0, 0, w, h), shade)
    floor, horizon = QPainterPath(), h * 0.66
    for i in range(-9, 10):                            # lines towards the horizon
        floor.moveTo(w / 2 + i * 7, horizon)
        floor.lineTo(w / 2 + i * 34, h)
    for i in range(6):                                 # and across, closer further away
        y = horizon + (h - horizon) * (i / 5) ** 2
        floor.moveTo(0, y)
        floor.lineTo(w, y)
    p.setPen(pen(tint, 0.30, 0.8))
    p.drawPath(floor)
    launch, middle = game.get("launch") or "", 0.42
    if provider is not None and launch.lower().endswith(".exe") and Path(launch).is_file():
        provider.icon(QFileInfo(launch)).paint(p, QRect((w - 48) // 2, 26, 48, 48))
        middle = 0.55
    font, letters = theme.font(46, 650), QPainterPath()
    m, words = QFontMetricsF(font), _initials(str(game.get("name") or ""))
    letters.addText(QPointF((w - m.horizontalAdvance(words)) / 2, h * middle + m.capHeight() / 2),
                    font, words)
    theme.glow(p, letters, tint, 9, 0.5)
    p.fillPath(letters, mix(tint, "#ffffff", 0.35))
    p.setFont(theme.font(12, 450))
    p.setPen(mix(tint, "#ffffff", 0.25))
    p.drawText(QRectF(0, h - 28, w, 20), Qt.AlignCenter,
               library.SOURCES.get(game.get("source"), ""))
    p.end()
    return picture


def name_lines(name: str, m: QFontMetricsF, room: float) -> list[str]:
    """The name in at most two lines; what does not fit ends in "…"."""
    if m.horizontalAdvance(name) <= room:
        return [name]
    words, first = name.split(), ""
    while words and m.horizontalAdvance(f"{first} {words[0]}".strip()) <= room:
        first = f"{first} {words.pop(0)}".strip()
    rest = m.elidedText(" ".join(words), Qt.ElideRight, room)
    return [first, rest] if first else [rest]


class Shelf(QListWidget):
    """The covers, in as many columns as fit. They share the whole width."""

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


class CoverDelegate(QStyledItemDelegate):
    """Draws one game: its cover, a light around the chosen one, a sign on a cover whose
    game has a profile, and the name."""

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
        tint, area = controls.accent(self.page), QRectF(option.rect)
        box = QRectF(area.center().x() - COVER.width() / 2, area.y() + 11,
                     COVER.width(), COVER.height())
        edge = theme.rounded(box, 8)
        if chosen:
            theme.glow(p, edge, tint, 10, 1)
        p.drawPixmap(box.topLeft(), self.page.cover_of(index.data(KEY)))
        p.setBrush(Qt.NoBrush)
        p.setPen(pen(tint, 1, 2.2) if chosen else pen(theme.GLASS, 0.75 if hover else 0.25, 1))
        p.drawPath(edge)
        if index.data(PROFILE):
            sign = QRectF(box.right() - 29, box.top() + 7, 22, 22)
            p.setBrush(col(theme.WELL, 0.88))
            p.setPen(pen(tint, 1, 1.2))
            p.drawEllipse(sign)
            icons.draw(p, "rule", sign.adjusted(4.5, 4.5, -4.5, -4.5), tint, 1.5)
        font = theme.body(13)
        m = QFontMetricsF(font)
        p.setFont(font)
        p.setPen(QColor(theme.TEXT if chosen or hover else theme.SOFT))
        for i, line in enumerate(name_lines(index.data(Qt.DisplayRole), m, area.width() - 8)):
            p.drawText(QRectF(area.x() + 4, box.bottom() + 7 + i * m.height(), area.width() - 8,
                              m.height()), Qt.AlignHCenter | Qt.TextSingleLine, line)
        p.restore()


class GamesPage(QWidget):
    request_scan = Signal()
    request_add = Signal(str, str)          # program path, name
    request_hide = Signal(str)              # game key
    request_unhide = Signal()
    request_overlay_auto = Signal(bool)
    launched = Signal(str)                  # game name (for the popup)

    def __init__(self, parent=None, starter=None):
        super().__init__(parent, objectName="page")
        self.games: list[dict] = []
        self.rules: list[dict] = []
        self.profiles = None                # AutomationPage, for one-click profiles
        self._starter = starter             # tests replace how games are started
        self._covers: dict[tuple, QPixmap] = {}
        self._provider = QFileIconProvider()
        self._scanned_once = False
        lay = column(self)

        bar = QHBoxLayout()
        bar.setSpacing(4)
        self.search = QLineEdit(placeholderText="Search games")
        self.search.setFont(theme.body(13))
        self.search.setMinimumHeight(32)
        self.search.textChanged.connect(self._fill)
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
        bar.addWidget(self.source)
        bar.addWidget(self.rescan_btn)
        bar.addWidget(add)
        lay.addLayout(bar)

        body = QHBoxLayout()
        body.setSpacing(12)
        shelf = controls.card()
        inside = column(shelf, 0, (8, 8, 4, 8))
        self.grid = Shelf()
        self.grid.setItemDelegate(CoverDelegate(self))
        self.grid.currentItemChanged.connect(lambda *_: self._show_selected())
        self.grid.itemDoubleClicked.connect(lambda *_: self.play())
        self.empty = controls.Nothing("games")
        inside.addWidget(self.grid)
        inside.addWidget(self.empty)
        body.addWidget(shelf, 1)
        body.addWidget(self._make_details())
        lay.addLayout(body, 1)

        foot = QHBoxLayout()
        self.overlay_auto = controls.Check(
            "Show the performance overlay while I play",
            "It comes up when a game from this library starts and goes when the game ends")
        self.overlay_auto.toggled.connect(self.request_overlay_auto)
        self.count = controls.label("", "dim")
        self.unhide_btn = controls.Button("Show hidden")
        self.unhide_btn.clicked.connect(self.request_unhide)
        self.unhide_btn.hide()
        foot.addWidget(self.overlay_auto)
        foot.addStretch()
        foot.addWidget(self.count)
        foot.addWidget(self.unhide_btn)
        lay.addLayout(foot)
        self._fill()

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
                ("hide", self.hide_game, controls.Link(
                    "Hide", "Leave this game out of the library. “Show hidden” brings it back."),
                 small)):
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

    def cover_of(self, key: str) -> QPixmap:
        """Each cover is made once, when it is first seen: again on a screen with another
        scale, and when the launcher has a (new) picture."""
        game = next(g for g in self.games if g["key"] == key)
        which = (key, game.get("cover"), self.devicePixelRatioF())
        if which not in self._covers:
            self._covers[which] = cover_pixmap(game, self._provider, which[2])
        return self._covers[which]

    # ---- from the backend / window ---------------------------------------------------

    @Slot(dict)
    def update_library(self, data: dict) -> None:
        self.games = list(data.get("games") or [])
        self.overlay_auto.blockSignals(True)
        self.overlay_auto.setChecked(bool(data.get("overlay_auto")))
        self.overlay_auto.blockSignals(False)
        n, hidden = len(self.games), data.get("hidden") or 0
        when = (data.get("scanned") or "")[11:16]
        self.count.setText(", ".join(filter(None, [
            f"{n} game{'s' * (n != 1)}" if n else "", f"{hidden} hidden" if hidden else "",
            f"scanned at {when}" if when else ""])))
        self.unhide_btn.setVisible(bool(hidden))
        if data.get("problems"):
            self._tell("Not read: " + "; ".join(data["problems"]))
        self.rescan_btn.setEnabled(True)
        self._fill()

    @Slot(list)
    def set_rules(self, rules: list) -> None:
        self.rules = list(rules)
        games = {g["key"]: g for g in self.games}
        for item in map(self.grid.item, range(self.grid.count())):
            item.setData(PROFILE, self.profile_rule(games[item.data(KEY)]) is not None)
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
        for game in self.games:
            if (text and text not in game["name"].casefold()) or (source and
                                                                    game["source"] != source):
                continue
            item = QListWidgetItem(game["name"])
            item.setData(KEY, game["key"])
            item.setData(PROFILE, self.profile_rule(game) is not None)
            item.setToolTip(f"{game['name']} ({library.SOURCES.get(game['source'], '')})")
            self.grid.addItem(item)
            if keep and game["key"] == keep["key"]:
                self.grid.setCurrentItem(item)
        found = self.grid.count() > 0
        self.grid.setVisible(found)
        self.empty.setVisible(not found)
        self.empty.setText(
            "No games found yet. LOQsmith looks in Steam, Epic Games, GOG and Ubisoft Connect. "
            "Add any other game with “Add game…”." if not self.games else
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

    # ---- actions ---------------------------------------------------------------------

    def play(self) -> None:
        game = self.selected()
        if game is None:
            return
        try:
            library.launch(game, self._starter)
        except (ValueError, OSError) as e:
            self._tell(f"Could not start it: {e}")
            return
        self._tell(f"Starting {game['name']}…")
        self.launched.emit(game["name"])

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
