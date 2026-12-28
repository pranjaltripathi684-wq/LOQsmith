# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""The logos of games and launchers, from files that are already on this PC: a picture that the
launcher keeps, or the icon of a program. Nothing is downloaded."""
import os

from PySide6.QtCore import QFileInfo, QObject, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QBitmap, QBrush, QImage, QImageReader, QLinearGradient, QPainter,
                           QPixmap, QRegion, qAlpha, qGray)
from PySide6.QtWidgets import QFileIconProvider

from . import theme

ICON = QSize(256, 256)          # the largest size in which Windows has a program's icon
MAX_SIZES = 32                  # that are looked at in one .ico
MAX_SIDE = 4096                 # in pixels: a larger picture is no logo, and slow to read
ENLARGED = 1.5                  # at most, or a small icon looks blurred
ROUND = 0.1                     # of the side: the corners of a picture that fills its tile
DARK = 80                       # greys up to here can hardly be seen on the app's dark glass


def _largest(path: str) -> QImage:
    """An .ico holds the same picture in several sizes."""
    reader, best = QImageReader(path), QImage()
    for i in range(max(1, min(reader.imageCount(), MAX_SIZES))):
        if i and not reader.jumpToImage(i):
            break
        size = reader.size()
        if max(size.width(), size.height()) > MAX_SIDE:
            continue
        picture = reader.read()
        if picture.width() > best.width():
            best = picture
    return best


def _visible(picture: QImage) -> tuple[QImage, bool]:
    """The picture without its empty edge, and whether it has none."""
    if not picture.hasAlphaChannel():
        return picture, True
    region = QRegion(QBitmap.fromImage(picture.createAlphaMask()))
    box = region.boundingRect()
    if box.isEmpty():
        return QImage(), False
    return picture.copy(box), region.rectCount() == 1 and box == picture.rect()


def _lost_on_glass(picture: QImage) -> bool:
    """Whether the parts of a logo that are bright enough for the app's dark glass span less than
    half of it. Black letters next to a white one would be lost, a white sign on a dark disc is
    not. A small copy is enough to tell."""
    small = picture.scaled(32, 32, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    small = small.convertToFormat(QImage.Format_ARGB32)
    bright = [(x, y) for x in range(32) for y in range(32)
              if qAlpha(small.pixel(x, y)) > 60 and qGray(small.pixel(x, y)) > DARK]
    if not bright:
        return True
    across, down = (max(at) - min(at) + 1 for at in zip(*bright))
    return across * down < 32 * 32 / 2


def on_tile(picture: QImage, side: int, room: int, ratio: float) -> QPixmap:
    """The logo in the middle of a see-through square. One without an empty edge, like the cover
    of a game, fills the square. Any other gets `room` of it, a wide one a little more. Behind a
    dark logo the glass is lit: many are made to be read above a bright picture."""
    picture, solid = _visible(picture)
    px, w, h = round(side * ratio), picture.width(), picture.height()
    if not w or not h:
        return QPixmap()
    tile = QPixmap(px, px)
    tile.fill(Qt.transparent)
    p = QPainter(tile)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    whole, corner = QRectF(0, 0, px, px), px * ROUND
    if solid and h >= w and w * ENLARGED >= px:
        picture = picture.scaled(px, px, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        p.setBrush(QBrush(picture.copy(0, (picture.height() - px) // 2, px, px)))
        p.drawRoundedRect(whole, corner, corner)
    else:
        if not solid and _lost_on_glass(picture):
            glass = QLinearGradient(0, 0, 0, px)
            glass.setColorAt(0, theme.STEEL)
            glass.setColorAt(1, theme.mix(theme.STEEL, theme.CARD, 0.3))
            p.setBrush(glass)
            p.drawRoundedRect(whole, corner, corner)
        scale = min((side + room) / 2 * ratio / w, room * ratio / h, ENLARGED)
        picture = picture.scaled(max(1, round(w * scale)), max(1, round(h * scale)),
                                 Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        p.drawImage((px - picture.width()) // 2, (px - picture.height()) // 2, picture)
    p.end()
    tile.setDevicePixelRatio(ratio)
    return tile


class Logos(QObject):
    """Loads each logo once, in the size it is shown in, and keeps it."""

    arrived = Signal()                 # one more can be drawn now

    def __init__(self, parent=None):
        super().__init__(parent)
        self._icons = QFileIconProvider()
        self._kept: dict[tuple, QPixmap] = {}
        self._wanted: list[tuple] = []
        self._next = QTimer(self)
        self._next.setSingleShot(True)
        self._next.timeout.connect(self._load_one)

    def get(self, path: str | None, side: int, room: int, ratio: float) -> QPixmap | None:
        """The logo on its tile; an empty picture if there is none. None: it is a program's
        icon and still to come. Windows can take half a second for one, so they are loaded one
        after the other, and the window can be used meanwhile."""
        what = (path, side, room, ratio)
        if what in self._kept:
            return self._kept[what]
        if not path or not os.path.isfile(path):
            return QPixmap()
        if path.lower().endswith(".exe"):
            if what not in self._wanted:
                self._wanted.append(what)
                self._next.start(0)
            return None
        self._kept[what] = on_tile(_largest(path), side, room, ratio)
        return self._kept[what]

    def forget(self) -> None:
        """Read every file again when its logo is needed next."""
        self._kept.clear()

    def _load_one(self) -> None:
        what = self._wanted.pop(0)
        picture = self._icons.icon(QFileInfo(what[0])).pixmap(ICON, 1.0).toImage()
        self._kept[what] = on_tile(picture, *what[1:])
        if self._wanted:
            self._next.start(0)
        self.arrived.emit()
