# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""On-screen popup in the style of Lenovo's: a dark rounded box near the bottom centre
of the screen with an icon, what changed and its new value, which fades out by itself.

It never takes focus and lets clicks through, so it cannot interrupt a game. Shown
after a change made through LOQsmith has been applied and read back.
"""
from PySide6.QtCore import QPointF, QPropertyAnimation, QRectF, Qt, QTimer, Slot
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

SHOW_MS = 1800
FADE_MS = 350
WIDTH, HEIGHT = 320, 88


class Osd(QWidget):
    def __init__(self):
        super().__init__(None, Qt.ToolTip | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedSize(WIDTH, HEIGHT)
        self.kind = self.title = self.value = ""
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._fade)
        self._anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._anim.setDuration(FADE_MS)
        self._anim.finished.connect(self._faded)

    @Slot(str, str, str)
    def show_message(self, kind: str, title: str, value: str) -> None:
        self.kind, self.title, self.value = kind, title, value
        self._anim.stop()
        self.setWindowOpacity(1.0)
        self._place()
        self.show()
        self.raise_()
        self.update()
        self._timer.start(SHOW_MS)          # a new message restarts the clock

    def _place(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        x = area.x() + (area.width() - self.width()) // 2
        y = area.y() + area.height() - self.height() - max(48, area.height() // 10)
        self.move(x, y)

    def _fade(self) -> None:
        self._anim.setStartValue(1.0)
        self._anim.setEndValue(0.0)
        self._anim.start()

    def _faded(self) -> None:
        if self.windowOpacity() < 0.05:
            self.hide()

    # ---- drawing -------------------------------------------------------------------

    def paintEvent(self, _event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        box = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(box, 14, 14)
        p.fillPath(path, QColor(16, 18, 24, 236))
        p.setPen(QPen(QColor(255, 255, 255, 34), 1))
        p.drawPath(path)
        draw_icon(p, self.kind, QRectF(22, (HEIGHT - 44) / 2, 44, 44))
        p.setPen(QColor("#9ca3af"))
        p.setFont(QFont("Segoe UI", 10))
        p.drawText(QRectF(84, 16, WIDTH - 100, 22), Qt.AlignLeft | Qt.AlignVCenter, self.title)
        p.setPen(QColor("#f9fafb"))
        f = QFont("Segoe UI", 16)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        p.drawText(QRectF(84, 38, WIDTH - 100, 34), Qt.AlignLeft | Qt.AlignVCenter, self.value)
        p.end()


def draw_icon(p: QPainter, kind: str, r: QRectF) -> None:
    """Simple line icons: display, keyboard, lock, battery."""
    pen = QPen(QColor("#f9fafb"), 2.2)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    x, y, w, h = r.x(), r.y(), r.width(), r.height()
    if kind == "display":
        p.drawRoundedRect(QRectF(x + 2, y + 6, w - 4, h * 0.58), 3, 3)
        p.drawLine(QPointF(x + w / 2, y + 6 + h * 0.58), QPointF(x + w / 2, y + h - 8))
        p.drawLine(QPointF(x + w * 0.3, y + h - 7), QPointF(x + w * 0.7, y + h - 7))
    elif kind == "keyboard":
        p.drawRoundedRect(QRectF(x + 1, y + h * 0.42, w - 2, h * 0.46), 4, 4)
        for row in range(2):
            for col in range(5):
                p.drawPoint(QPointF(x + 7 + col * (w - 14) / 4, y + h * 0.55 + row * h * 0.14))
        for dx in (-0.28, 0, 0.28):                     # light rays above the keys
            p.drawLine(QPointF(x + w / 2 + dx * w, y + h * 0.30),
                       QPointF(x + w / 2 + dx * w * 1.4, y + h * 0.12))
    elif kind == "lock":
        p.drawRoundedRect(QRectF(x + w * 0.2, y + h * 0.45, w * 0.6, h * 0.45), 4, 4)
        shackle = QPainterPath()
        shackle.moveTo(x + w * 0.32, y + h * 0.45)
        shackle.lineTo(x + w * 0.32, y + h * 0.3)
        shackle.arcTo(QRectF(x + w * 0.32, y + h * 0.08, w * 0.36, h * 0.44), 180, -180)
        shackle.lineTo(x + w * 0.68, y + h * 0.45)
        p.drawPath(shackle)
    elif kind == "battery":
        p.drawRoundedRect(QRectF(x + 2, y + h * 0.28, w - 10, h * 0.44), 4, 4)
        p.drawLine(QPointF(x + w - 5, y + h * 0.42), QPointF(x + w - 5, y + h * 0.58))
        bolt = QPainterPath()
        bolt.moveTo(x + w * 0.50, y + h * 0.33)
        bolt.lineTo(x + w * 0.38, y + h * 0.52)
        bolt.lineTo(x + w * 0.50, y + h * 0.52)
        bolt.lineTo(x + w * 0.42, y + h * 0.68)
        p.drawPath(bolt)
    elif kind == "game":                                 # gamepad
        pad = QPainterPath()
        pad.addRoundedRect(QRectF(x + 2, y + h * 0.28, w - 4, h * 0.46), h * 0.2, h * 0.2)
        p.drawPath(pad)
        cx, cy = x + w * 0.3, y + h * 0.51
        p.drawLine(QPointF(cx - 5, cy), QPointF(cx + 5, cy))
        p.drawLine(QPointF(cx, cy - 5), QPointF(cx, cy + 5))
        for dx, dy in ((0.66, -0.06), (0.76, 0.06)):
            p.drawEllipse(QPointF(x + w * dx, cy + h * dy), 1.6, 1.6)
    elif kind == "rule":                                 # lightning bolt: automatic
        bolt = QPainterPath()
        bolt.moveTo(x + w * 0.58, y + h * 0.08)
        bolt.lineTo(x + w * 0.26, y + h * 0.56)
        bolt.lineTo(x + w * 0.50, y + h * 0.56)
        bolt.lineTo(x + w * 0.40, y + h * 0.92)
        bolt.lineTo(x + w * 0.74, y + h * 0.42)
        bolt.lineTo(x + w * 0.50, y + h * 0.42)
        bolt.closeSubpath()
        p.drawPath(bolt)
    else:
        p.drawEllipse(r.adjusted(8, 8, -8, -8))
