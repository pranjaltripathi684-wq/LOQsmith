# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""On-screen popup near the bottom centre of the screen, like Lenovo's: an icon, what
changed and its new value on a plate of dark glass, which fades out by itself.

It never takes focus and lets clicks through, so it cannot interrupt a game. Shown
after a change made through LOQsmith has been applied and read back.
"""
import math

from PySide6.QtCore import QPointF, QPropertyAnimation, QRectF, Qt, QTimer, Slot
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QPainter
from PySide6.QtWidgets import QWidget

from . import controls, icons, theme
from .theme import col, pen

SHOW_MS = 1800
FADE_MS = 350
HEIGHT, NARROWEST, WIDEST = 96, 320, 470
EDGE = 7                            # around the plate, for its light
TEXT_LEFT, TEXT_RIGHT = EDGE + 84, EDGE + 24
ICONS = {"display", "keyboard", "lock", "battery", "game", "rule"}      # else: a tick


class Osd(QWidget):
    def __init__(self):
        super().__init__(None, Qt.ToolTip | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedSize(NARROWEST, HEIGHT)
        self.kind = self.title = self.value = ""
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._fade)
        self._anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._anim.setDuration(FADE_MS)
        self._anim.finished.connect(self._faded)

    @Slot(dict)
    def update_state(self, st: dict) -> None:
        """The popup has the colour of the active power mode."""
        if st.get("mode_name") != self.property("mode"):
            self.setProperty("mode", st.get("mode_name"))
            self.update()

    @Slot(str, str, str)
    def show_message(self, kind: str, title: str, value: str) -> None:
        self.kind, self.title, self.value = kind, title, value
        self.setAccessibleName(f"{title}: {value}")
        words = max(QFontMetricsF(font).horizontalAdvance(text)
                    for text, font in ((title, self._title()), (value, self._value())))
        self.setFixedWidth(max(NARROWEST, min(WIDEST, math.ceil(words) + 2 + TEXT_LEFT
                                              + TEXT_RIGHT)))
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
        if not theme.animations_on():
            self.hide()
            return
        self._anim.setStartValue(1.0)
        self._anim.setEndValue(0.0)
        self._anim.start()

    def _faded(self) -> None:
        if self.windowOpacity() < 0.05:
            self.hide()

    # ---- drawing -------------------------------------------------------------------

    @staticmethod
    def _title() -> QFont:
        return theme.font(14, 450)

    @staticmethod
    def _value() -> QFont:
        return theme.font(24, 600)

    def text_room(self) -> float:
        return self.width() - TEXT_LEFT - TEXT_RIGHT

    def lines(self) -> list[tuple[str, QFont]]:
        """What is written, and how: in narrower and smaller letters if it is long."""
        out, room = [], self.text_room()
        for words, px, weight in ((self.title, 14, 450), (self.value, 24, 600)):
            font = theme.fitted(words, px, weight, room)
            out.append((QFontMetricsF(font).elidedText(words, Qt.ElideRight, room + 1), font))
        return out

    def paintEvent(self, _event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        tint = controls.accent(self)
        plate = QRectF(self.rect()).adjusted(EDGE, EDGE, -EDGE, -EDGE)
        theme.plate(p, plate, tint, 0.94)
        name = self.kind if self.kind in ICONS else "check"
        middle = plate.center().y()
        icon = QRectF(plate.left() + 17, middle - 18, 36, 36)
        for alpha, width in ((0.10, 9), (0.16, 5.5), (1, 2.2)):         # its light, then it
            icons.draw(p, name, icon, col(tint, alpha), width)
        p.setPen(pen(theme.STEEL, 0.55, 1))
        p.drawLine(QPointF(plate.left() + 68, middle - 22), QPointF(plate.left() + 68, middle + 22))
        for (words, font), y, height, color in zip(self.lines(), (middle - 29, middle - 7),
                                                   (22, 34), (theme.SOFT, theme.TEXT)):
            p.setFont(font)
            p.setPen(QColor(color))
            p.drawText(QRectF(TEXT_LEFT, y, self.text_room() + 4, height),
                       Qt.AlignLeft | Qt.AlignVCenter | Qt.TextSingleLine, words)
        p.end()
