# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""The two charts: a reading over the last five minutes, and the fan curve you can edit.

One line per chart in the colour of the active mode; the grid stays quiet and texts keep the
text colours, so that only the data is loud.
"""
import re

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from . import theme
from .controls import accent
from .hologram import number
from .theme import col, mix, pen


def _start(widget: QWidget) -> tuple[QPainter, QRectF]:
    """A painter, and the card it has already drawn."""
    p = QPainter(widget)
    p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
    card = QRectF(widget.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
    p.setBrush(col(theme.CARD))
    p.setPen(pen(theme.LINE))
    p.drawRoundedRect(card, 8, 8)
    return p, card


def _words(p: QPainter, rect: QRectF, align, words: str, font, color) -> None:
    p.setFont(font)
    p.setPen(col(color))
    p.drawText(rect, align | Qt.TextSingleLine, words)


def _dot(p: QPainter, at: QPointF, radius: float, color) -> None:
    """With a ring in the card's colour, so that it stands out from the line it is on."""
    p.setPen(pen(theme.CARD, 1, 2))
    p.setBrush(col(color))
    p.drawEllipse(at, radius, radius)


# ---- the last five minutes -----------------------------------------------------------------

class LineChart(QWidget):
    """The newest value is on the right. Where there was no reading for a while (the GPU or
    the laptop slept), the line has a gap instead of a made-up bridge."""

    SPAN, GAP = 300, 30                     # seconds: what is shown, and what counts as a gap

    def __init__(self, title: str, unit: str, lo: float, hi: float, ticks=()):
        super().__init__()
        self.title, self.unit = title, unit
        self.lo, self.hi, self.ticks = lo, hi, ticks
        self.points: list[tuple[float, float | None]] = []
        self.now = 0.0
        self.limit: float | None = None
        self._at: tuple[float, float] | None = None          # the value under the mouse
        self.setMinimumSize(170, 112)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMouseTracking(True)

    def set_points(self, points, now: float, limit: float | None = None) -> None:
        """points: (time in seconds, value or None), oldest first."""
        self.points = [(t, number(v)) for t, v in points if 0 <= now - t <= self.SPAN]
        self.now, self.limit = now, number(limit)
        if self._at and self._at not in self.points:
            self._at = None
        self.setAccessibleName(f"{self.title}, last 5 minutes")
        self.setAccessibleDescription(self.summary())
        self.update()

    def known(self) -> list[tuple[float, float]]:
        return [(t, v) for t, v in self.points if v is not None]

    def summary(self) -> str:
        """The value under the mouse, or else the highest one."""
        if self._at:
            t, v = self._at
            ago = round(self.now - t)
            when = ("now" if ago < 1 else f"{ago} s ago" if ago < 60
                    else f"{ago // 60} min {ago % 60} s ago")
            return f"{v:.0f}{self.unit}, {when}"
        known = self.known()
        return f"peak {max(v for _t, v in known):.0f}{self.unit}" if known else ""

    # ---- geometry ----------------------------------------------------------------

    def plot(self) -> QRectF:
        return QRectF(self.rect()).adjusted(38, 34, -14, -24)

    def scale(self) -> tuple[float, float]:
        values = [v for _t, v in self.known()] + ([self.limit] if self.limit else [])
        return min([self.lo, *values]), max([self.hi, *values])

    def place(self, t: float, v: float) -> QPointF:
        area, (lo, hi) = self.plot(), self.scale()
        return QPointF(area.right() - (self.now - t) / self.SPAN * area.width(),
                       area.bottom() - (v - lo) / ((hi - lo) or 1) * area.height())

    def lines(self) -> list[list[QPointF]]:
        out, last = [], None
        for t, v in self.points:
            if v is None:
                last = None
                continue
            if last is None or t - last > self.GAP:
                out.append([])
            out[-1].append(self.place(t, v))
            last = t
        return out

    # ---- mouse -------------------------------------------------------------------

    def point_at(self, x: float | None) -> None:
        """Show the value nearest to this place; None: the mouse has left."""
        known = self.known()
        at = (min(known, key=lambda k: abs(self.place(*k).x() - x))
              if known and x is not None else None)
        if at != self._at:
            self._at = at
            self.update()

    def mouseMoveEvent(self, e):  # noqa: N802
        self.point_at(e.position().x())

    def leaveEvent(self, e):  # noqa: N802
        self.point_at(None)
        super().leaveEvent(e)

    # ---- drawing -----------------------------------------------------------------

    def paintEvent(self, _e):  # noqa: N802
        p, card = _start(self)
        tint, area, small = accent(self), self.plot(), theme.body(11)
        _words(p, card.adjusted(14, 7, -14, 0), Qt.AlignLeft | Qt.AlignTop, self.title,
               theme.font(14, 500), theme.TEXT)
        _words(p, card.adjusted(14, 7, -14, 0), Qt.AlignRight | Qt.AlignTop, self.summary(),
               theme.font(13, 450), theme.TEXT if self._at else theme.SOFT)
        for tick in self.ticks:
            y = self.place(self.now, tick).y()
            p.setPen(pen(theme.LINE_SOFT))
            p.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            _words(p, QRectF(0, y - 8, area.left() - 7, 16), Qt.AlignRight | Qt.AlignVCenter,
                   f"{tick}", small, theme.DIM)
        for minute in range(6):
            x = area.right() - minute * 60 / self.SPAN * area.width()
            p.setPen(pen(theme.LINE_SOFT))
            p.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
        below = QRectF(area.left(), area.bottom() + 3, area.width(), 16)
        _words(p, below, Qt.AlignLeft | Qt.AlignVCenter, "5 min ago", small, theme.DIM)
        _words(p, below, Qt.AlignRight | Qt.AlignVCenter, "now", small, theme.DIM)
        if self.limit:
            self._paint_limit(p, area, small)
        lines = self.lines()
        for points in lines:
            self._paint_line(p, points, area, tint)
        if self._at:
            at = self.place(*self._at)
            p.setPen(pen(theme.SOFT, 0.8))
            p.drawLine(QPointF(at.x(), area.top()), QPointF(at.x(), area.bottom()))
            _dot(p, at, 5, tint)
        elif self.points and self.points[-1][1] is not None:
            _dot(p, lines[-1][-1], 4.5, tint)
        p.end()

    def _paint_limit(self, p: QPainter, area: QRectF, small) -> None:
        y = self.place(self.now, self.limit).y()
        line = pen(theme.SOFT, 0.9, 1.5, Qt.FlatCap)
        line.setDashPattern([4, 2.6])
        p.setPen(line)
        p.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
        words = f"limit {self.limit:.0f}{self.unit}"
        wide = QFontMetricsF(small).horizontalAdvance(words) + 8
        box = QRectF(area.left() + 6, y - 8, wide, 16)
        p.fillRect(box, col(theme.CARD))
        _words(p, box, Qt.AlignCenter, words, small, theme.SOFT)

    @staticmethod
    def _paint_line(p: QPainter, points: list[QPointF], area: QRectF, tint) -> None:
        if len(points) < 2:
            return
        line = QPainterPath(points[0])
        for point in points[1:]:
            line.lineTo(point)
        below = QPainterPath(line)
        below.lineTo(points[-1].x(), area.bottom())
        below.lineTo(points[0].x(), area.bottom())
        below.closeSubpath()
        shade = QLinearGradient(area.topLeft(), area.bottomLeft())
        shade.setColorAt(0, col(tint, 0.24))
        shade.setColorAt(1, col(tint, 0.03))
        p.fillPath(below, shade)
        theme.glow(p, line, tint, 4, 0.45)
        p.setPen(pen(tint, 1, 2))
        p.drawPath(line)


# ---- the fan curve -------------------------------------------------------------------------

def sensor_rows(temps: dict[str, list]) -> list[tuple[str, list]]:
    """The firmware's step temperatures, "Fan 1, sensor 4" -> ten numbers, with equal rows
    put together: usually both fans have the same ones, and then only the sensor matters."""
    groups: dict[tuple, list[str]] = {}
    for name, row in temps.items():
        groups.setdefault(tuple(row), []).append(name)
    parts = {name: re.fullmatch(r"Fan (\d+), sensor (\d+)", name) for name in temps}
    fans_of: dict[str, set] = {}
    for m in filter(None, parts.values()):
        fans_of.setdefault(m[2], set()).add(m[1])
    out = []
    for row, names in groups.items():
        here: dict[str, set] = {}
        for m in (parts[n] for n in names if parts[n]):
            here.setdefault(m[2], set()).add(m[1])
        if len(here) and all(parts[n] for n in names) and all(
                fans == fans_of[sensor] for sensor, fans in here.items()):
            out.append((f"Sensor{'s' * (len(here) > 1)} {', '.join(sorted(here))}", list(row)))
        else:
            out.extend((n, list(row)) for n in names)
    return out


class FanCurveEditor(QWidget):
    """Ten points, each a fan step. A point can never go below Lenovo's curve (the dashed
    line), and a hotter step never runs slower than a cooler one. With the keyboard: left and
    right pick a point, up and down move it."""

    changed = Signal(list)
    ROW = 21                                 # height of one row of temperatures

    def __init__(self):
        super().__init__()
        self.levels: list[int] = []
        self.floor: list[int] = []
        self.rpm: list[int] = []
        self.rows: list[tuple[str, list]] = []
        self.max_level = 10
        self._drag: int | None = None
        self._point: int | None = None       # under the mouse, or picked with the keyboard
        self.setMinimumHeight(250)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("Fan curve")

    def set_data(self, levels, floor, rpm, temps=None) -> None:
        self.levels = list(levels or [])
        self.floor = list(floor or [1] * len(self.levels))
        self.rpm = list(rpm or [])
        self.rows = sensor_rows(temps or {})
        # levels above the first top-speed entry run at the same RPM; don't offer them
        self.max_level = (self.rpm.index(max(self.rpm)) + 1) if self.rpm else 10
        self.max_level = max(self.max_level, max(self.levels or [1]), max(self.floor or [1]))
        self.update()

    def set_levels(self, levels) -> None:
        self.levels = [max(int(v), f) for v, f in zip(levels, self.floor)]
        self._make_monotonic(0)
        self.update()
        self.changed.emit(list(self.levels))

    def rpm_of(self, level: int) -> int | None:
        return self.rpm[level - 1] if 0 < level <= len(self.rpm) else None

    # ---- geometry ----------------------------------------------------------------

    def _plot(self) -> QRectF:
        table = self.ROW * len(self.rows) + 22 if self.rows else 0
        return QRectF(self.rect()).adjusted(116 if self.rows else 66, 46, -34, -(20 + table))

    def _pt(self, i: int, level: float) -> QPointF:
        pl = self._plot()
        n = max(len(self.levels) - 1, 1)
        x = pl.left() + pl.width() * i / n
        y = pl.bottom() - pl.height() * (level - 1) / max(self.max_level - 1, 1)
        return QPointF(x, y)

    def _level_at(self, y: float) -> int:
        pl = self._plot()
        frac = (pl.bottom() - y) / pl.height()
        return int(round(1 + frac * (self.max_level - 1)))

    def _make_monotonic(self, start: int) -> None:
        for j in range(max(start, 1), len(self.levels)):
            self.levels[j] = max(self.levels[j], self.levels[j - 1])

    # ---- drawing -----------------------------------------------------------------

    def paintEvent(self, _e):  # noqa: N802
        p, card = _start(self)
        if not self.levels:
            _words(p, card, Qt.AlignCenter, "No fan data yet", theme.body(13), theme.DIM)
            p.end()
            return
        live = self.isEnabled()
        tint = accent(self) if live else mix(theme.CARD, theme.SOFT, 0.45)
        pl, small = self._plot(), theme.body(12)
        _words(p, QRectF(0, 12, pl.left() - 12, 18), Qt.AlignRight | Qt.AlignVCenter, "RPM",
               small, theme.DIM)
        for level in range(1, self.max_level + 1):
            y = self._pt(0, level).y()
            p.setPen(pen(theme.LINE_SOFT))
            p.drawLine(QPointF(pl.left() - 6, y), QPointF(pl.right() + 14, y))
            _words(p, QRectF(0, y - 9, pl.left() - 12, 18), Qt.AlignRight | Qt.AlignVCenter,
                   f"{self.rpm_of(level) or level}", small, theme.SOFT)
        self._paint_key(p, pl, small)
        self._paint_temperatures(p, pl, small)
        floor = QPolygonF([self._pt(i, v) for i, v in enumerate(self.floor)])
        line = pen(theme.SOFT, 0.9 if live else 0.5, 1.5, Qt.FlatCap)
        line.setDashPattern([4, 2.6])
        curve = QPainterPath(self._pt(0, self.levels[0]))
        for i, v in enumerate(self.levels):
            curve.lineTo(self._pt(i, v))
        below = QPainterPath(curve)
        below.lineTo(pl.bottomRight())
        below.lineTo(pl.bottomLeft())
        below.closeSubpath()
        shade = QLinearGradient(pl.topLeft(), pl.bottomLeft())
        shade.setColorAt(0, col(tint, 0.22))
        shade.setColorAt(1, col(tint, 0.03))
        p.fillPath(below, shade)
        if live:
            theme.glow(p, curve, tint, 6, 0.6)
        p.setBrush(Qt.NoBrush)
        p.setPen(pen(tint, 1, 2.4))
        p.drawPath(curve)
        p.setPen(line)
        p.drawPolyline(floor)
        for i, v in enumerate(self.levels):
            picked = live and i in (self._drag, self._point)
            _dot(p, self._pt(i, v), 9 if picked else 7, "#ffffff" if picked else tint)
        self._paint_picked(p, live)
        p.end()

    def _paint_key(self, p: QPainter, pl: QRectF, small) -> None:
        words = "Lenovo's curve, the slowest allowed"
        wide = QFontMetricsF(small).horizontalAdvance(words)
        x = pl.right() + 14 - wide
        _words(p, QRectF(x, 12, wide + 2, 18), Qt.AlignLeft | Qt.AlignVCenter, words, small,
               theme.SOFT)
        line = pen(theme.SOFT, 0.9, 1.5, Qt.FlatCap)
        line.setDashPattern([4, 2.6])
        p.setPen(line)
        p.drawLine(QPointF(x - 36, 21), QPointF(x - 8, 21))

    def _paint_temperatures(self, p: QPainter, pl: QRectF, small) -> None:
        """From which temperature on each step runs, below its point."""
        top = pl.bottom() + 22
        for n, (name, row) in enumerate(self.rows):
            y = top + n * self.ROW
            if n % 2 == 0:
                p.fillRect(QRectF(10, y, self.width() - 20, self.ROW), col(theme.WELL, 0.55))
            _words(p, QRectF(18, y, pl.left() - 24, self.ROW), Qt.AlignLeft | Qt.AlignVCenter,
                   name, theme.fitted(name, 12, 420, pl.left() - 44), theme.SOFT)
            for i, t in enumerate(row[:len(self.levels)]):
                x = self._pt(i, 1).x()
                _words(p, QRectF(x - 24, y, 48, self.ROW), Qt.AlignCenter, f"{t}°", small,
                       theme.TEXT if i == self._point else theme.SOFT)

    def _paint_picked(self, p: QPainter, live: bool) -> None:
        i = self._drag if self._drag is not None else self._point
        if i is None or not live or i >= len(self.levels):
            return
        rpm, small = self.rpm_of(self.levels[i]), theme.font(13, 550)
        words = f"{rpm} RPM" if rpm else f"step {self.levels[i]}"
        at, wide = self._pt(i, self.levels[i]), QFontMetricsF(small).horizontalAdvance(words) + 14
        y = at.y() - 36 if at.y() - 38 > 4 else at.y() + 14
        box = QRectF(min(max(at.x() - wide / 2, 6), self.width() - wide - 6), y, wide, 22)
        p.setBrush(col(theme.WELL))
        p.setPen(pen(accent(self), 0.9))
        p.drawRoundedRect(box, 5, 5)
        _words(p, box, Qt.AlignCenter, words, small, theme.TEXT)

    # ---- mouse and keyboard ------------------------------------------------------

    def _near(self, pos: QPointF) -> int | None:
        if not self.levels:
            return None
        far = [(self._pt(i, v) - pos).manhattanLength() for i, v in enumerate(self.levels)]
        return far.index(min(far)) if min(far) < 30 else None

    def mousePressEvent(self, e):  # noqa: N802
        self._drag = self._point = self._near(e.position())
        if self._drag is not None:
            self._move(e.position().y())

    def mouseMoveEvent(self, e):  # noqa: N802
        if self._drag is not None:
            self._move(e.position().y())
        elif self._near(e.position()) != self._point:
            self._point = self._near(e.position())
            self.update()

    def mouseReleaseEvent(self, _e):  # noqa: N802
        self._drag = None
        self.update()

    def leaveEvent(self, e):  # noqa: N802
        self._point = None
        self.update()
        super().leaveEvent(e)

    def focusInEvent(self, e):  # noqa: N802
        if self._point is None and e.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason):
            self._point = 0
        super().focusInEvent(e)
        self.update()

    def focusOutEvent(self, e):  # noqa: N802
        self._point = None
        super().focusOutEvent(e)
        self.update()

    def keyPressEvent(self, e):  # noqa: N802
        i, last = self._point or 0, len(self.levels) - 1
        if not self.levels or e.key() not in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down):
            super().keyPressEvent(e)
        elif e.key() in (Qt.Key_Left, Qt.Key_Right):
            self._point = max(0, min(last, i + (1 if e.key() == Qt.Key_Right else -1)))
            self.update()
        else:
            self._point = i
            self._set(i, self.levels[i] + (1 if e.key() == Qt.Key_Up else -1))

    def _move(self, y: float) -> None:
        self._set(self._drag, self._level_at(y))

    def _set(self, i: int, level: int) -> None:
        lo = max(self.floor[i] if i < len(self.floor) else 1,
                 self.levels[i - 1] if i > 0 else 1)
        level = max(lo, min(self.max_level, level))
        if level != self.levels[i]:
            self.levels[i] = level
            self._make_monotonic(i + 1)
            self.changed.emit(list(self.levels))
        self.update()
