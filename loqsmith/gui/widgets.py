# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Custom-drawn widgets: a live line chart and the fan-curve editor."""
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

BG = QColor("#151820")
BORDER = QColor("#222631")
GRID = QColor("#232733")
TEXT = QColor("#9ca3af")
BRIGHT = QColor("#f9fafb")


class LineChart(QWidget):
    """Rolling time series, newest point on the right."""

    def __init__(self, title: str, unit: str, color: str, lo: float = 0, hi: float = 100,
                 parent=None):
        super().__init__(parent)
        self.title, self.unit, self.color = title, unit, QColor(color)
        self.lo, self.hi = lo, hi
        self.values: list[float | None] = []
        self.capacity = 150
        self.setMinimumHeight(150)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_values(self, values) -> None:
        self.values = list(values)[-self.capacity:]
        self.update()

    def paintEvent(self, _):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(BORDER, 1))
        p.setBrush(BG)
        p.drawRoundedRect(r, 10, 10)

        # header: title + latest value
        font = QFont()
        font.setPixelSize(12)
        p.setFont(font)
        p.setPen(TEXT)
        p.drawText(r.adjusted(14, 10, -14, 0), Qt.AlignLeft | Qt.AlignTop, self.title)
        latest = next((v for v in reversed(self.values) if v is not None), None)
        big = QFont()
        big.setPixelSize(20)
        big.setBold(True)
        p.setFont(big)
        p.setPen(BRIGHT)
        p.drawText(r.adjusted(14, 6, -14, 0), Qt.AlignRight | Qt.AlignTop,
                   "–" if latest is None else f"{latest:.0f} {self.unit}")

        plot = r.adjusted(14, 40, -14, -22)
        vals = [v for v in self.values if v is not None]
        lo = min([self.lo, *vals]) if vals else self.lo
        hi = max([self.hi, *vals]) if vals else self.hi
        span = (hi - lo) or 1

        # grid + axis labels
        p.setFont(font)
        for i in range(5):
            y = plot.bottom() - plot.height() * i / 4
            p.setPen(QPen(GRID, 1))
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
        p.setPen(TEXT)
        p.drawText(QRectF(plot.left(), plot.bottom() + 4, plot.width(), 16), Qt.AlignLeft,
                   f"{lo:.0f}–{hi:.0f} {self.unit}  ·  last {len(self.values) * 2 // 60} min")

        if len(self.values) < 2:
            return
        step = plot.width() / (self.capacity - 1)
        x0 = plot.right() - step * (len(self.values) - 1)
        path = QPainterPath()
        started = False
        for i, v in enumerate(self.values):
            if v is None:
                started = False
                continue
            pt = QPointF(x0 + step * i, plot.bottom() - (v - lo) / span * plot.height())
            if started:
                path.lineTo(pt)
            else:
                path.moveTo(pt)
                started = True
        p.setPen(QPen(self.color, 2))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)


class FanCurveEditor(QWidget):
    """Ten draggable points. Each point is a fan level; it can never go below Lenovo's
    curve (the dashed line) and levels never decrease as temperature rises."""

    changed = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.levels: list[int] = []
        self.floor: list[int] = []
        self.rpm: list[int] = []
        self.max_level = 10
        self._drag = None
        self.setMinimumHeight(280)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)

    def set_data(self, levels, floor, rpm) -> None:
        self.levels = list(levels or [])
        self.floor = list(floor or [1] * len(self.levels))
        self.rpm = list(rpm or [])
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

    # geometry ----------------------------------------------------------------------

    def _plot(self) -> QRectF:
        return QRectF(self.rect()).adjusted(76, 28, -24, -36)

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

    # painting ------------------------------------------------------------------------

    def paintEvent(self, _):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(BORDER, 1))
        p.setBrush(BG)
        p.drawRoundedRect(r, 10, 10)
        if not self.levels:
            p.setPen(TEXT)
            p.drawText(r, Qt.AlignCenter, "Fan data not loaded")
            return
        pl = self._plot()
        font = QFont()
        font.setPixelSize(11)
        p.setFont(font)
        # horizontal grid with RPM labels
        for lvl in range(1, self.max_level + 1):
            y = self._pt(0, lvl).y()
            p.setPen(QPen(GRID, 1))
            p.drawLine(QPointF(pl.left(), y), QPointF(pl.right(), y))
            rpm = self.rpm_of(lvl)
            p.setPen(TEXT)
            p.drawText(QRectF(4, y - 8, 58, 16), Qt.AlignRight | Qt.AlignVCenter,
                       f"{rpm}" if rpm is not None else str(lvl))
        # x labels
        for i in range(len(self.levels)):
            x = self._pt(i, 1).x()
            p.drawText(QRectF(x - 20, pl.bottom() + 8, 40, 16), Qt.AlignCenter, f"step {i + 1}")
        p.drawText(QRectF(12, pl.top() - 24, 80, 16), Qt.AlignLeft, "RPM")
        # Lenovo floor (dashed)
        if self.floor:
            pen = QPen(QColor("#6b7280"), 1.5, Qt.DashLine)
            p.setPen(pen)
            p.drawPolyline(QPolygonF([self._pt(i, v) for i, v in enumerate(self.floor)]))
        # curve
        purple = QColor("#a855f7")
        p.setPen(QPen(purple, 2.5))
        p.drawPolyline(QPolygonF([self._pt(i, v) for i, v in enumerate(self.levels)]))
        for i, v in enumerate(self.levels):
            pt = self._pt(i, v)
            p.setBrush(purple if i != self._drag else BRIGHT)
            p.setPen(QPen(BG, 2))
            p.drawEllipse(pt, 7, 7)
        # legend
        p.setPen(TEXT)
        p.drawText(QRectF(pl.left(), pl.top() - 24, pl.width(), 16), Qt.AlignRight,
                   "dashed line = Lenovo's curve (the minimum)   ·   drag points up or down")

    # interaction --------------------------------------------------------------------

    def mousePressEvent(self, e):  # noqa: N802
        if not self.levels:
            return
        pos = e.position()
        best = min(range(len(self.levels)),
                   key=lambda i: (self._pt(i, self.levels[i]) - pos).manhattanLength())
        if (self._pt(best, self.levels[best]) - pos).manhattanLength() < 30:
            self._drag = best
            self._move(pos.y())

    def mouseMoveEvent(self, e):  # noqa: N802
        if self._drag is not None:
            self._move(e.position().y())

    def mouseReleaseEvent(self, _):  # noqa: N802
        if self._drag is not None:
            self._drag = None
            self.update()

    def _move(self, y: float) -> None:
        i = self._drag
        lo = max(self.floor[i] if i < len(self.floor) else 1,
                 self.levels[i - 1] if i > 0 else 1)
        self.levels[i] = max(lo, min(self.max_level, self._level_at(y)))
        self._make_monotonic(i + 1)
        self.update()
        self.changed.emit(list(self.levels))
