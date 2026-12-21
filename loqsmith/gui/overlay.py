# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Performance overlay: a small box in a corner of the screen with the frame rate of the
program in front and its frame-time graph, temperatures, clocks, GPU power and load, and
the power mode, refreshed every second while it shows.

Like the change popup it never takes focus and lets every click through, so it can stay
on top of a game. It shows over games in borderless or windowed mode (most games on
Windows 11); no overlay without hooking into the game can draw over exclusive fullscreen.
"""
from PySide6.QtCore import QPointF, QRectF, Qt, Slot
from PySide6.QtGui import (QColor, QFont, QFontMetrics, QGuiApplication, QPainter,
                           QPainterPath, QPen, QPolygonF)
from PySide6.QtWidgets import QWidget

from .icons import color_of

LABEL_W, ROW_H, PAD, WIDTH = 46, 22, 10, 236
NEUTRAL, MUTED = "#f9fafb", "#9ca3af"
GRAPH_H = 34
MS_60FPS = 1000 / 60
CORNERS = ("top-left", "top-right", "bottom-left", "bottom-right")


def temp_color(celsius) -> str:
    if not isinstance(celsius, (int, float)):
        return NEUTRAL
    return "#34d399" if celsius < 75 else "#fbbf24" if celsius < 88 else "#f87171"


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
                                                       if fps.get("low1") else ""), NEUTRAL))
        elif fps.get("status") == "off":
            rows.append(("FPS", f"off: {fps.get('reason')}", MUTED))
        else:
            rows.append(("FPS", "—", MUTED))
    cpu_t, gpu_t = s.get("cpu_temp_c"), s.get("gpu_temp_c")
    freq = _number(s.get("cpu_freq_mhz"))
    cpu = [f"{cpu_t}°C" if cpu_t is not None else "—"]
    if freq:
        cpu.append(f"{freq / 1000:.1f} GHz")
    rows.append(("CPU", "   ".join(cpu), temp_color(cpu_t)))
    gpu = [f"{gpu_t}°C" if gpu_t is not None else "—"]
    watts, clock = _number(nv.get("power.draw")), _number(nv.get("clocks.gr"))
    if watts is not None:
        gpu.append(f"{watts:.0f} W")
    if clock:
        gpu.append(f"{clock:.0f} MHz")
    rows.append(("GPU", "   ".join(gpu), temp_color(gpu_t)))
    load = _number(nv.get("utilization.gpu"))
    if load is not None:
        rows.append(("Load", f"GPU {load:.0f}%", NEUTRAL))
    name = st.get("mode_name")
    if name:
        rows.append(("Mode", str(name).title(), color_of(name)))
    return rows


class Overlay(QWidget):
    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.rows: list[tuple[str, str, str]] = []
        self.frames: list[float] = []           # frame-time graph under the rows
        self.corner = "top-left"
        self.auto = False            # shown because a game started; hidden when it stops
        self._font = QFont("Segoe UI", 10)
        self._bold = QFont("Segoe UI", 10)
        self._bold.setWeight(QFont.DemiBold)
        self.update_state({})

    @Slot(dict)
    def update_state(self, st: dict) -> None:
        self.rows = rows_for(st)
        fps = st.get("fps")
        frames = (fps.get("frames") or []) if isinstance(fps, dict) else []
        self.frames = frames if len(frames) >= 2 else []
        height = PAD * 2 + ROW_H * len(self.rows) + (GRAPH_H + 4 if self.frames else 0)
        if self.height() != height or self.width() != WIDTH:
            self.setFixedSize(WIDTH, height)
            if self.isVisible():
                self.place()
        self.update()

    def place(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        area, m = screen.availableGeometry(), 12
        x = area.left() + m if "left" in self.corner else area.right() - self.width() - m
        y = area.top() + m if "top" in self.corner else area.bottom() - self.height() - m
        self.move(x, y)

    def show_overlay(self, auto: bool = False) -> None:
        self.auto = auto
        self.place()
        self.show()
        self.raise_()

    def paintEvent(self, _event):  # noqa: N802 - Qt name
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)
        p.fillPath(path, QColor(12, 14, 18, 200))
        metrics = QFontMetrics(self._bold)
        for i, (label, value, color) in enumerate(self.rows):
            top = PAD + i * ROW_H
            p.setFont(self._font)
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(PAD + 2, top, LABEL_W, ROW_H), Qt.AlignLeft | Qt.AlignVCenter, label)
            p.setFont(self._bold)
            p.setPen(QColor(color))
            text = metrics.elidedText(value, Qt.ElideRight, WIDTH - LABEL_W - PAD * 2 - 4)
            p.drawText(QRectF(PAD + LABEL_W, top, WIDTH - LABEL_W - PAD * 2, ROW_H),
                       Qt.AlignLeft | Qt.AlignVCenter, text)
        if self.frames:
            self._draw_graph(p, PAD + 2, PAD + ROW_H * len(self.rows) + 4, WIDTH - PAD * 2 - 4)
        p.end()

    def _draw_graph(self, p: QPainter, x: float, y: float, width: float) -> None:
        line = y + GRAPH_H * (1 - MS_60FPS / graph_top(self.frames))
        p.setPen(QPen(QColor(255, 255, 255, 45), 1, Qt.DashLine))       # 60 FPS
        p.drawLine(QPointF(x, line), QPointF(x + width, line))
        p.setPen(QPen(QColor("#34d399"), 1.5))
        p.drawPolyline(QPolygonF([QPointF(x + dx, y + dy) for dx, dy
                                  in graph_points(self.frames, width, GRAPH_H)]))
