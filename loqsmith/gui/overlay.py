# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Performance overlay: a small box in a corner of the screen with temperatures, clocks,
GPU power and load, and the power mode, refreshed every second while it shows.

Like the change popup it never takes focus and lets every click through, so it can stay
on top of a game. It shows over games in borderless or windowed mode (most games on
Windows 11); no overlay without hooking into the game can draw over exclusive fullscreen.
"""
from PySide6.QtCore import QRectF, Qt, Slot
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPainterPath
from PySide6.QtWidgets import QWidget

from .icons import color_of

LABEL_W, ROW_H, PAD, WIDTH = 46, 22, 10, 236
NEUTRAL = "#f9fafb"
CORNERS = ("top-left", "top-right", "bottom-left", "bottom-right")


def temp_color(celsius) -> str:
    if not isinstance(celsius, (int, float)):
        return NEUTRAL
    return "#34d399" if celsius < 75 else "#fbbf24" if celsius < 88 else "#f87171"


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
    if isinstance(fps, dict) and fps.get("fps") is not None:
        rows.append(("FPS", f"{fps['fps']:.0f}" + (f"   1% low {fps['low1']:.0f}"
                                                   if fps.get("low1") else ""), NEUTRAL))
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
        self.corner = "top-left"
        self.auto = False            # shown because a game started; hidden when it stops
        self._font = QFont("Segoe UI", 10)
        self._bold = QFont("Segoe UI", 10)
        self._bold.setWeight(QFont.DemiBold)
        self.update_state({})

    @Slot(dict)
    def update_state(self, st: dict) -> None:
        self.rows = rows_for(st)
        height = PAD * 2 + ROW_H * len(self.rows)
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
            p.setPen(QColor("#9ca3af"))
            p.drawText(QRectF(PAD + 2, top, LABEL_W, ROW_H), Qt.AlignLeft | Qt.AlignVCenter, label)
            p.setFont(self._bold)
            p.setPen(QColor(color))
            text = metrics.elidedText(value, Qt.ElideRight, WIDTH - LABEL_W - PAD * 2 - 4)
            p.drawText(QRectF(PAD + LABEL_W, top, WIDTH - LABEL_W - PAD * 2, ROW_H),
                       Qt.AlignLeft | Qt.AlignVCenter, text)
        p.end()
