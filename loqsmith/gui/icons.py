# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Icons drawn at runtime: the tray icon, one colour per power mode (Lenovo's LED colours),
and the line icons of the menu, the mode buttons and the popups."""
import math
from itertools import product

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap,
                           QTransform)

MODE_COLORS = {
    "quiet": "#3b82f6",        # blue
    "balanced": "#e5e7eb",     # white
    "performance": "#ef4444",  # red
    "custom": "#a855f7",       # purple
}
UNKNOWN = "#6b7280"


def color_of(mode_name: str | None) -> str:
    return MODE_COLORS.get(mode_name or "", UNKNOWN)


def mode_icon(mode_name: str | None, size: int = 64) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    color = QColor(color_of(mode_name))
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#111827"))
    p.drawRoundedRect(QRectF(2, 2, size - 4, size - 4), size * 0.22, size * 0.22)
    p.setPen(QPen(color, size * 0.09))
    p.setBrush(Qt.NoBrush)
    inset = size * 0.2
    p.drawEllipse(QRectF(inset, inset, size - 2 * inset, size - 2 * inset))
    p.setPen(color)
    font = QFont()
    font.setBold(True)
    font.setPixelSize(int(size * 0.36))
    p.setFont(font)
    letter = (mode_name or "?")[0].upper()
    p.drawText(QRectF(0, 0, size, size), Qt.AlignCenter, letter)
    p.end()
    return QIcon(pm)


# ---- line icons: outlines on a 24 x 24 grid ------------------------------------------------

def _lines(*lines) -> QPainterPath:
    """Each line is a list of points."""
    q = QPainterPath()
    for (x, y), *rest in lines:
        q.moveTo(x, y)
        for point in rest:
            q.lineTo(*point)
    return q


def _box(q: QPainterPath, x, y, w, h, r) -> None:
    q.addRoundedRect(QRectF(x, y, w, h), r, r)


def _dot(q: QPainterPath, x, y, r) -> None:
    q.addEllipse(QPointF(x, y), r, r)


def _quiet() -> QPainterPath:                       # compass
    q = QPainterPath()
    _dot(q, 12, 12, 9)
    q.moveTo(17.2, 6.8)
    q.quadTo(14.8, 12.6, 6.8, 17.2)
    q.quadTo(9.2, 11.4, 17.2, 6.8)
    return q


def _balanced() -> QPainterPath:                    # scales
    q = _lines([(12, 3), (12, 20.5)], [(8, 20.5), (16, 20.5)], [(4.5, 6.5), (19.5, 6.5)],
               [(5.5, 6.5), (2.6, 13.4)], [(5.5, 6.5), (8.4, 13.4)],
               [(18.5, 6.5), (15.6, 13.4)], [(18.5, 6.5), (21.4, 13.4)])
    for x in (2.6, 15.6):
        q.moveTo(x, 13.4)
        q.cubicTo(x + 0.4, 17.4, x + 5.4, 17.4, x + 5.8, 13.4)
        q.closeSubpath()
    return q


def _performance() -> QPainterPath:                 # speedometer
    q = QPainterPath()
    q.arcMoveTo(QRectF(2.6, 5, 18.8, 18.8), 205)
    q.arcTo(QRectF(2.6, 5, 18.8, 18.8), 205, -230)
    for a in (180, 135, 90, 45):
        c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
        q.moveTo(12 + 6.9 * c, 14.4 - 6.9 * s)
        q.lineTo(12 + 7.5 * c, 14.4 - 7.5 * s)
    q.moveTo(12, 14.4)
    q.lineTo(16.6, 9.4)
    _dot(q, 12, 14.4, 1.5)
    return q


def _sliders(upright: bool) -> QPainterPath:
    q = QPainterPath()
    for along, knob in ((5.4, 15.4), (12, 8.2), (18.6, 13.4)):
        for a, b in ((3, knob - 2.2), (knob + 2.2, 21)):
            q.moveTo(*((along, a) if upright else (a, along)))
            q.lineTo(*((along, b) if upright else (b, along)))
        _dot(q, *((along, knob) if upright else (knob, along)), 2.2)
    return q


def _dashboard() -> QPainterPath:
    q = QPainterPath()
    for x, y, h in ((3, 3, 9.6), (13.2, 3, 6), (3, 15, 6), (13.2, 11.4, 9.6)):
        _box(q, x, y, 7.8, h, 1.2)
    return q


def _gamepad() -> QPainterPath:
    q = QPainterPath()
    q.moveTo(7.6, 6.4)
    q.lineTo(16.4, 6.4)
    q.cubicTo(20.4, 6.4, 21.6, 11, 21.8, 15.4)
    q.cubicTo(21.9, 18.6, 18.8, 19.2, 17.2, 16.8)
    q.quadTo(16.2, 15.2, 14.6, 15.2)
    q.lineTo(9.4, 15.2)
    q.quadTo(7.8, 15.2, 6.8, 16.8)
    q.cubicTo(5.2, 19.2, 2.1, 18.6, 2.2, 15.4)
    q.cubicTo(2.4, 11, 3.6, 6.4, 7.6, 6.4)
    q.addPath(_lines([(6.6, 10.6), (10.2, 10.6)], [(8.4, 8.8), (8.4, 12.4)]))
    _dot(q, 14.6, 11.6, 0.5)
    _dot(q, 17, 9.6, 0.5)
    return q


def _fan() -> QPainterPath:
    blade = QPainterPath(QPointF(12, 10.2))
    blade.cubicTo(8.4, 8.6, 8.6, 3, 12.6, 2.8)
    blade.cubicTo(16.4, 2.7, 16.4, 7.2, 13.4, 10.8)
    q = QPainterPath()
    _dot(q, 12, 12, 1.8)
    for i in range(4):
        turn = QTransform().translate(12, 12).rotate(90 * i).translate(-12, -12)
        q.addPath(turn.map(blade))
    return q


def _laptop() -> QPainterPath:
    q = QPainterPath()
    _box(q, 4.2, 4.4, 15.6, 11, 1.6)
    q.addPath(_lines([(2.2, 19), (21.8, 19)]))
    return q


def _bolt(x=0.0, y=0.0, k=1.0) -> QPainterPath:
    q = _lines([(13.4, 2.8), (5.4, 13.4), (11.3, 13.4), (10.2, 21.2), (18.6, 10.4),
                (12.4, 10.4), (13.4, 2.8)])
    q.closeSubpath()
    return QTransform().translate(x, y).scale(k, k).map(q)


def _automation() -> QPainterPath:                  # a bolt inside two turning arrows
    q = _bolt(6, 6, 0.5)
    ring = QRectF(3, 3, 18, 18)
    for start in (35, 215):
        q.arcMoveTo(ring, start)
        q.arcTo(ring, start, 120)
        a = math.radians(start + 120)
        x, y = 12 + 9 * math.cos(a), 12 - 9 * math.sin(a)
        for turn in (0.55, 1.95):                   # the arrow's two short lines
            b = a - math.pi / 2 + turn - 1.25
            q.moveTo(x, y)
            q.lineTo(x + 3 * math.cos(b), y - 3 * math.sin(b))
    return q


def _history() -> QPainterPath:
    ring = QRectF(3.6, 3.4, 17.2, 17.2)
    q = QPainterPath()
    q.arcMoveTo(ring, 160)
    q.arcTo(ring, 160, -315)
    q.addPath(_lines([(12.2, 7.4), (12.2, 12.3), (15.6, 14.2)],
                     [(2.7, 5.2), (4.1, 9.1), (8, 8.1)]))
    return q


def _display() -> QPainterPath:
    q = QPainterPath()
    _box(q, 2.8, 4.2, 18.4, 12, 1.6)
    q.addPath(_lines([(12, 16.4), (12, 20)], [(8, 20), (16, 20)]))
    return q


def _keyboard() -> QPainterPath:                    # with light rays above it
    q = QPainterPath()
    _box(q, 2.6, 10.6, 18.8, 9.8, 1.8)
    q.addPath(_lines([(12, 7.4), (12, 3.6)], [(7.4, 7.4), (5.8, 4.4)], [(16.6, 7.4), (18.2, 4.4)],
                     [(8, 17.2), (16, 17.2)]))
    for x in (6.2, 9.1, 12, 14.9, 17.8):
        _dot(q, x, 13.8, 0.3)
    return q


def _lock() -> QPainterPath:
    q = QPainterPath()
    _box(q, 4.8, 10.8, 14.4, 10, 1.8)
    q.moveTo(7.8, 10.6)
    q.lineTo(7.8, 7.4)
    q.arcTo(QRectF(7.8, 3.2, 8.4, 8.4), 180, -180)
    q.lineTo(16.2, 10.6)
    _dot(q, 12, 15.6, 0.9)
    return q


def _battery() -> QPainterPath:
    q = QPainterPath()
    _box(q, 2.6, 7, 16.6, 10, 2)
    q.addPath(_lines([(21.6, 10.4), (21.6, 13.6)]))
    q.addPath(_bolt(6.2, 7.4, 0.38))
    return q


def _warning(sign: bool) -> QPainterPath:           # a triangle, or a circle with a cross
    if sign:
        q = _lines([(12, 3.4), (21.4, 20), (2.6, 20), (12, 3.4)], [(12, 9.6), (12, 14)])
        _dot(q, 12, 16.9, 0.4)
        return q
    q = _lines([(9, 9), (15, 15)], [(15, 9), (9, 15)])
    _dot(q, 12, 12, 8.8)
    return q


_OUTLINES = {
    "quiet": _quiet, "balanced": _balanced, "performance": _performance,
    "custom": lambda: _sliders(False), "tuning": lambda: _sliders(True),
    "dashboard": _dashboard, "games": _gamepad, "game": _gamepad, "fans": _fan,
    "device": _laptop, "automation": _automation, "history": _history, "rule": _bolt,
    "display": _display, "keyboard": _keyboard, "lock": _lock, "battery": _battery,
    "check": lambda: _lines([(4.4, 12.8), (9.7, 18), (19.8, 6.6)]),
    "warning": lambda: _warning(True), "error": lambda: _warning(False),
}
_paths: dict[str, QPainterPath] = {}


def draw(p: QPainter, name: str, rect: QRectF, color, width: float = 1.6) -> None:
    """Draw a line icon into rect; an unknown name gives a plain ring."""
    if name not in _paths:
        path = _OUTLINES[name]() if name in _OUTLINES else QPainterPath()
        if path.isEmpty():
            _dot(path, 12, 12, 7)
        _paths[name] = path
    size = min(rect.width(), rect.height())
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.translate(rect.center().x() - size / 2, rect.center().y() - size / 2)
    p.scale(size / 24, size / 24)
    pen = QPen(QColor(color), width * 24 / size)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawPath(_paths[name])
    p.restore()


def menu_icon(name: str, color, only_when_on: bool = False) -> QIcon:
    """The icon of an entry in a menu, in the sizes that Windows' screen scales need. The
    chosen entry's icon stands on a lit tile. only_when_on: nothing, or else a plain icon."""
    out = QIcon()
    for size, state in product((16, 20, 24, 32), (QIcon.Off, QIcon.On)):
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        box, lit = QRectF(0, 0, size, size), state == QIcon.On and not only_when_on
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        if lit:
            fill = QColor(color)
            fill.setAlphaF(0.28)
            p.setPen(QPen(QColor(color), size / 16))
            p.setBrush(fill)
            p.drawRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), size * 0.24, size * 0.24)
        if state == QIcon.On or not only_when_on:
            inset = size * 0.17 if lit else 0
            draw(p, name, box.adjusted(inset, inset, -inset, -inset), color, size / 12)
        p.end()
        out.addPixmap(pm, QIcon.Normal, state)
    return out


def ring_logo(p: QPainter, rect: QRectF, colors=None) -> None:
    """LOQsmith's sign: a ring in the colours of the four power modes."""
    gap = 7                                          # degrees, on both sides of each arc
    width = rect.width() * 0.22
    area = rect.adjusted(width / 2, width / 2, -width / 2, -width / 2)
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(Qt.NoBrush)
    for i, color in enumerate(colors or MODE_COLORS.values()):
        p.setPen(QPen(QColor(color), width, Qt.SolidLine, Qt.FlatCap))
        p.drawArc(area, (90 * i + gap) * 16, (90 - 2 * gap) * 16)
    p.restore()
