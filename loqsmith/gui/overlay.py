# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Performance overlay: a small plate of dark glass in a corner of the screen with the frame
rate of the program in front and its frame-time graph, the temperatures, the GPU's power,
clock and load, and the power mode, refreshed every second while it shows.

Like the change popup it never takes focus and lets every click through, so it can stay
on top of a game. It shows over games in borderless or windowed mode (most games on
Windows 11); no overlay without hooking into the game can draw over exclusive fullscreen.
"""
from PySide6.QtCore import QPointF, QRectF, Qt, Slot
from PySide6.QtGui import (QColor, QFontMetricsF, QGuiApplication, QLinearGradient, QPainter,
                           QPainterPath, QPolygonF)
from PySide6.QtWidgets import QWidget

from . import controls, icons, theme
from .theme import col, pen

EDGE, PAD, WIDTH = 6, 12, 252       # EDGE: around the plate, for its light
ROW_H, FPS_H, GRAPH_H = 21, 34, 36
GLASS = 0.86                        # how little of the game shines through
LABEL_W = 44
COLUMNS = (90, 138, 214)            # where the numbers of a row end, so that they stand still
MS_60FPS = 1000 / 60
CORNERS = ("top-left", "top-right", "bottom-left", "bottom-right")


def temp_color(celsius) -> str:
    if not isinstance(celsius, (int, float)):
        return theme.TEXT
    return theme.OK if celsius < 75 else theme.WARN if celsius < 88 else theme.BAD


def graph_points(frames: list, width: float, height: float) -> list[tuple[float, float]]:
    """Frame times (ms, oldest first) as x, y inside a width x height box; slower is
    higher. The scale always reaches 33 ms (30 FPS), so a steady 144 FPS looks flat, and
    stops at 100 ms, so one long hitch does not flatten the rest."""
    if len(frames) < 2:
        return []
    top = graph_top(frames)
    step = width / (len(frames) - 1)
    return [(i * step, height * (1 - min(max(ms, 0), top) / top)) for i, ms in enumerate(frames)]


def graph_top(frames: list) -> float:
    return min(max(2 * MS_60FPS, *frames), 100.0)


def _number(value):
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def rows_for(st: dict) -> list[tuple[str, str, str]]:
    """(label, value, colour) for each line the overlay shows."""
    s = st.get("sensors") or {}
    nv = s.get("nvidia") or {}
    rows = []
    fps = st.get("fps")
    if isinstance(fps, dict):
        if fps.get("fps") is not None:
            rows.append(("FPS", f"{fps['fps']:.0f}" + (f"   1% low {fps['low1']:.0f}"
                                                       if fps.get("low1") else ""), theme.TEXT))
        elif fps.get("status") == "off":
            rows.append(("FPS", f"off: {fps.get('reason')}", theme.SOFT))
        else:
            rows.append(("FPS", "—", theme.SOFT))
    cpu_t, gpu_t = s.get("cpu_temp_c"), s.get("gpu_temp_c")
    # no CPU clock: the firmware's cpu_freq_mhz is the same number at any load
    rows.append(("CPU", f"{cpu_t}°C" if cpu_t is not None else "—", temp_color(cpu_t)))
    gpu = [f"{gpu_t}°C" if gpu_t is not None else "—"]
    watts, clock = _number(nv.get("power.draw")), _number(nv.get("clocks.gr"))
    if watts is not None:
        gpu.append(f"{watts:.0f} W")
    if clock:
        gpu.append(f"{clock:.0f} MHz")
    rows.append(("GPU", "   ".join(gpu), temp_color(gpu_t)))
    load = _number(nv.get("utilization.gpu"))
    if load is not None:
        rows.append(("Load", f"GPU {load:.0f}%", theme.TEXT))
    name = st.get("mode_name")
    if name:
        rows.append(("Mode", str(name).title(),
                     theme.active_text(theme.accent_of(name)).name()))
    return rows


class Overlay(QWidget):
    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.rows: list[tuple[str, str, str]] = []
        self.frames: list[float] = []           # frame-time graph under the frame rate
        self.load: float | None = None          # of the GPU, in percent
        self.corner = "top-left"
        self.auto = False            # shown because a game started; hidden when it stops
        self.update_state({})

    @Slot(dict)
    def update_state(self, st: dict) -> None:
        self.setProperty("mode", st.get("mode_name"))
        self.rows = rows_for(st)
        self.load = _number(((st.get("sensors") or {}).get("nvidia") or {}).get("utilization.gpu"))
        fps = st.get("fps")
        frames = (fps.get("frames") or []) if isinstance(fps, dict) else []
        self.frames = frames if len(frames) >= 2 else []
        height = 2 * (EDGE + PAD) + sum(map(self._row_height, self.rows))
        height += GRAPH_H + 8 if self.frames else 0
        if self.height() != height or self.width() != WIDTH:
            self.setFixedSize(WIDTH, height)
            if self.isVisible():
                self.place()
        self.update()

    def place(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        area, m = screen.availableGeometry(), 12 - EDGE
        x = area.left() + m if "left" in self.corner else area.right() - self.width() - m
        y = area.top() + m if "top" in self.corner else area.bottom() - self.height() - m
        self.move(x, y)

    def show_overlay(self, auto: bool = False) -> None:
        self.auto = auto
        self.place()
        self.show()
        self.raise_()

    # ---- drawing -------------------------------------------------------------------

    @staticmethod
    def _has_fps(row: tuple) -> bool:
        return row[0] == "FPS" and row[1][:1].isdigit()

    def _row_height(self, row: tuple) -> int:
        return FPS_H if self._has_fps(row) else ROW_H

    def paintEvent(self, _event):  # noqa: N802 - Qt name
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        tint = controls.accent(self)
        plate = QRectF(self.rect()).adjusted(EDGE, EDGE, -EDGE, -EDGE)
        theme.plate(p, plate, tint, GLASS)
        inside = plate.adjusted(PAD, PAD, -PAD, -PAD)
        y = inside.top()
        for row in self.rows:
            box = QRectF(inside.left(), y, inside.width(), self._row_height(row))
            y = box.bottom()
            if self._has_fps(row):
                self._draw_fps(p, box, row[1], tint)
                if self.frames:
                    self._draw_graph(p, QRectF(box.left(), y, box.width(), GRAPH_H), tint)
                    y += GRAPH_H + 8
            else:
                self._draw_row(p, box, row, tint)
        p.end()

    @staticmethod
    def _write(p: QPainter, box: QRectF, words: str, font, color, right: bool = False) -> None:
        p.setFont(font)
        p.setPen(QColor(color))
        words = QFontMetricsF(font).elidedText(words, Qt.ElideRight, box.width() + 1)
        p.drawText(box, (Qt.AlignRight if right else Qt.AlignLeft) | Qt.AlignVCenter
                   | Qt.TextSingleLine, words)

    def _draw_fps(self, p: QPainter, box: QRectF, value: str, tint: QColor) -> None:
        now, _gap, low = value.partition("   ")
        font = theme.font(38, 650)
        m, letters = QFontMetricsF(font), QPainterPath()
        base = box.top() + m.capHeight() + 1
        letters.addText(QPointF(box.left() - 1, base), font, now)
        theme.glow(p, letters, tint, 7, 0.35)
        p.fillPath(letters, QColor(theme.TEXT))
        small = QRectF(box.left(), base - 16, box.width(), 20)
        self._write(p, small.adjusted(m.horizontalAdvance(now) + 5, 0, 0, 0), "FPS",
                    theme.font(14, 500), theme.SOFT)
        self._write(p, small, low, theme.font(14, 450), theme.SOFT, right=True)

    def _draw_row(self, p: QPainter, box: QRectF, row: tuple, tint: QColor) -> None:
        label, value, color = row
        self._write(p, box, label, theme.font(13, 400), theme.SOFT)
        rest = box.adjusted(LABEL_W, 0, 0, 0)
        if label == "Mode":
            icons.draw(p, value.lower(), QRectF(rest.left(), box.center().y() - 7, 14, 14),
                       tint, 1.5)
            self._write(p, rest.adjusted(20, 0, 0, 0), value, theme.font(15, 600), color)
        elif label == "Load" and self.load is not None:
            self._write(p, QRectF(box.left(), box.top(), COLUMNS[0], box.height()),
                        f"{self.load:.0f}%", theme.font(15, 550), color, right=True)
            bar = QRectF(box.left() + COLUMNS[0] + 14, box.center().y() - 2.5,
                         box.width() - COLUMNS[0] - 14, 5)
            p.fillPath(theme.rounded(bar, 2.5), QColor(theme.LINE))
            part = max(0.0, min(1.0, self.load / 100))
            if part:
                full = bar.adjusted(0, 0, -bar.width() * (1 - part), 0)
                p.fillPath(theme.rounded(full, min(2.5, full.width() / 2)), tint)
        elif value[:1].isdigit():
            start = box.left() + LABEL_W - 12
            for i, (part, end) in enumerate(zip(value.split("   "), COLUMNS)):
                cell = QRectF(start, box.top(), box.left() + end - start, box.height())
                self._write(p, cell, part, theme.font(15, 600 if i == 0 else 450),
                            color if i == 0 else theme.SOFT, right=True)
                start = box.left() + end
        else:                                      # not known, or why there is none
            self._write(p, rest, value, theme.font(13, 450, 90), color)

    def _draw_graph(self, p: QPainter, box: QRectF, tint: QColor) -> None:
        """Frame times: a flat line is smooth, a peak is a stutter."""
        y60 = box.top() + box.height() * (1 - MS_60FPS / graph_top(self.frames))
        line = pen(theme.SOFT, 0.45, 1)
        line.setDashPattern([3, 4])
        p.setPen(line)
        p.drawLine(QPointF(box.left(), y60), QPointF(box.right() - 34, y60))
        self._write(p, QRectF(box.right() - 32, y60 - 7, 32, 14), "60 FPS", theme.font(10, 400),
                    theme.SOFT, right=True)
        points = [QPointF(box.left() + x, box.top() + y)
                  for x, y in graph_points(self.frames, box.width(), box.height())]
        wash = QPainterPath(QPointF(box.left(), box.bottom()))
        for point in points:
            wash.lineTo(point)
        wash.lineTo(box.bottomRight())
        shade = QLinearGradient(box.topLeft(), box.bottomLeft())
        shade.setColorAt(0, col(tint, 0.30))
        shade.setColorAt(1, col(tint, 0.02))
        p.fillPath(wash, shade)
        p.setPen(pen(tint, 1, 1.6))
        p.setBrush(Qt.NoBrush)
        p.drawPolyline(QPolygonF(points))
