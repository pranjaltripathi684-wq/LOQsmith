# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Buttons, switches, lists and sliders in the app's look (see theme.py).

They are Qt's own controls with their own drawing, so clicks, keyboard use, screen readers
and focus order work as everywhere in Windows. Each takes its accent from the window it is
in (dress). Who moves through the app with the Tab key sees a white ring around the control
that has the focus.
"""
import contextlib
import html
import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath
from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QButtonGroup, QCheckBox,
                               QComboBox, QFrame, QHBoxLayout, QHeaderView, QLabel, QPushButton,
                               QSizePolicy, QSlider, QSpinBox, QStyle, QStyleOptionSlider,
                               QTableWidget, QWidget)

from . import icons, theme
from .theme import col, mix, pen

GLOW = 6           # room around a button for its light


def accent(widget: QWidget) -> QColor:
    """The colour of the active power mode, as set for the widget's window."""
    return QColor(theme.accent_of(widget.window().property("mode")))


def dress(window: QWidget, mode_name: str | None) -> bool:
    """Give a window the look with a mode's accent. False if it already has it."""
    if window.styleSheet() and window.property("mode") == mode_name:
        return False
    window.setProperty("mode", mode_name)
    window.setFont(theme.body(13))
    window.setStyleSheet(theme.style(mode_name))
    return True


def tip(words: str) -> str:
    """For a tooltip with words that are not ours, such as the name of a game. Qt would take some
    for HTML and load the pictures they name, even from another computer."""
    return f"<qt>{html.escape(words)}</qt>" if "<" in words else words


def label(words: str = "", kind: str = "", wrap: bool = False) -> QLabel:
    """kind: h2 (heading of a group), name (of a setting), dim (small print), warn, or text."""
    w = QLabel(words, objectName=kind)
    w.setTextFormat(Qt.PlainText)            # never HTML: see tip
    w.setWordWrap(wrap)
    w.setFont({"h2": theme.font(16, 600), "name": theme.font(14, 500),
               "dim": theme.body(12)}.get(kind) or theme.body(13))
    return w


def card() -> QFrame:
    return QFrame(objectName="card")


def choose(group: QButtonGroup, buttons: dict, key) -> None:
    """Show which one is active; for None or an unknown key: none of them."""
    group.setExclusive(False)                  # else Qt keeps one of them lit
    for k, b in buttons.items():
        b.setChecked(k == key)
    group.setExclusive(True)


class Short(QLabel):
    """One line that shows "…" where the room ends; the tip then shows all of it."""

    def __init__(self, words: str = "", font: QFont | None = None, color: str = theme.TEXT,
                 icon: str = "", cut=Qt.ElideRight):
        super().__init__(words)
        self.icon_name, self.color, self.cut = icon, QColor(color), cut
        self.setTextFormat(Qt.PlainText)
        self.setFont(font or theme.body(13))
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

    def _icon_room(self) -> int:
        return self.fontMetrics().height() + 5 if self.icon_name else 0

    def sizeHint(self) -> QSize:  # noqa: N802
        words = math.ceil(QFontMetricsF(self.font()).horizontalAdvance(self.text())) + 2
        return QSize(words + self._icon_room(),
                     self.fontMetrics().height() + 4).grownBy(self.contentsMargins())

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(self._icon_room() + 30, self.sizeHint().height())

    def paintEvent(self, _e):  # noqa: N802
        room, box = self._icon_room(), QRectF(self.contentsRect())
        words = QFontMetricsF(self.font()).elidedText(self.text(), self.cut,
                                                      box.width() - room)
        self.setToolTip(tip(self.text()) if words != self.text() else "")
        p = _painter(self)
        p.setFont(self.font())
        p.setPen(self.color)
        p.drawText(box.adjusted(0, 0, -room, 0), self.alignment() | Qt.TextSingleLine, words)
        if room:
            size = room - 5
            icons.draw(p, self.icon_name, QRectF(box.right() - size, box.center().y() - size / 2,
                                                 size, size), self.color)
        p.end()


class Nothing(QLabel):
    """Stands in the place of an empty list: a large sign, and what to do."""

    def __init__(self, icon: str):
        super().__init__()
        self.icon_name = icon
        self.setTextFormat(Qt.PlainText)
        self.setFont(theme.body(13))

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(260, 150)                         # its words wrap

    sizeHint = minimumSizeHint  # noqa: N815

    def paintEvent(self, _e):  # noqa: N802
        p, middle = _painter(self), QRectF(self.rect()).center()
        icons.draw(p, self.icon_name, QRectF(middle.x() - 32, middle.y() - 72, 64, 64),
                   mix(theme.CARD, theme.STEEL, 0.75), 2.4)
        room = min(self.width() - 32, 440)
        p.setFont(self.font())
        p.setPen(QColor(theme.SOFT))
        p.drawText(QRectF(middle.x() - room / 2, middle.y() + 12, room, 80),
                   Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap, self.text())
        p.end()


class Logo(QWidget):
    """The app's name with its ring, in the colours of the four modes."""

    def __init__(self, px: int = 22):
        super().__init__()
        self.px, self.ring = px, round(px * 1.5)
        self.setAccessibleName("LOQsmith")
        self._font = theme.font(px, 650)
        words = QFontMetricsF(self._font).horizontalAdvance("LOQsmith")
        self.setFixedSize(math.ceil(words) + px // 2 + self.ring + 6, self.ring + 6)

    def paintEvent(self, _e):  # noqa: N802
        p = _painter(self)
        p.setFont(self._font)
        p.setPen(QColor(theme.TEXT))
        p.drawText(self.rect(), Qt.AlignLeft | Qt.AlignVCenter, "LOQsmith")
        ring = QRectF(self.width() - self.ring - 3, 3, self.ring, self.ring)
        icons.ring_logo(p, ring, [mix(c, theme.BG_BOTTOM, 0.12) for c in theme.ACCENTS.values()])
        p.end()


class _Look:
    """Shared by all controls: a ring while they have the focus from the keyboard."""

    keyboard = False

    def focusInEvent(self, e):  # noqa: N802
        self.keyboard = e.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason,
                                       Qt.ShortcutFocusReason)
        super().focusInEvent(e)
        self.update()

    def focusOutEvent(self, e):  # noqa: N802
        self.keyboard = False
        super().focusOutEvent(e)
        self.update()

    def focusNextPrevChild(self, forward: bool) -> bool:  # noqa: N802
        """Qt also calls this when a control that has the focus is switched off, and the next
        one gets it as if Tab had been pressed. After a click, nobody asked for that."""
        if not self.isEnabled() and not self.keyboard:
            return False
        return super().focusNextPrevChild(forward)

    def draw_focus(self, p: QPainter, rect: QRectF, radius: float) -> None:
        if self.keyboard:
            p.setBrush(Qt.NoBrush)
            p.setPen(pen(theme.TEXT, 0.95, 1.5))
            p.drawRoundedRect(rect, radius, radius)


def _painter(widget: QWidget) -> QPainter:
    p = QPainter(widget)
    p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
    return p


class KeptFocus:
    """While a change runs, a window switches its controls off, and the focus moves on: Space
    would then press something else. This leaves the focus nowhere for that time and gives it
    back afterwards, unless the user has chosen another place."""

    def __init__(self, window: QWidget):
        self._window, self._taken = window, None

    def switch(self, busy: bool, controls) -> None:
        """`controls` is called to switch them off (busy) or on again."""
        had = self._window.focusWidget()
        framed = getattr(had, "keyboard", False)
        controls()
        now = self._window.focusWidget()
        if busy and had is not None and now is not had:
            self._taken = had, framed
            if now is not None:
                now.clearFocus()
        elif not busy and self._taken:
            (owner, framed), self._taken = self._taken, None
            with contextlib.suppress(RuntimeError):              # rebuilt meanwhile: it is gone
                if now is None and owner.isEnabled() and owner.isVisibleTo(self._window):
                    owner.setFocus(Qt.TabFocusReason if framed else Qt.OtherFocusReason)


# ---- buttons -------------------------------------------------------------------------------

class Button(_Look, QPushButton):
    """main: the one most important action of a page or panel. own: a colour of its own in
    place of the active mode's."""

    tall, pad, radius = 32, 14, 7        # the visible box; its light needs GLOW more

    def __init__(self, words: str = "", main: bool = False, checkable: bool = False,
                 icon: str = "", tip: str = "", own: str = ""):
        super().__init__(words)
        self.main, self.icon_name, self.own = main, icon, own
        self.setCheckable(checkable)
        self.setToolTip(tip)
        self.setFont(theme.font(14, 500))
        self.setAttribute(Qt.WA_Hover)
        self.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)

    def tint(self) -> QColor:
        return QColor(self.own) if self.own else accent(self)

    def rest_colors(self, tint: QColor) -> tuple:
        """Fill, border and text while the button is neither chosen nor the main one."""
        if self.own:
            return theme.rest_fill(tint), mix(theme.CARD, tint, 0.38), theme.rest_text(tint)
        return mix(theme.CARD, theme.SOFT, 0.07), QColor(theme.LINE), QColor(theme.TEXT)

    def sizeHint(self) -> QSize:  # noqa: N802
        words = QFontMetricsF(self.font()).horizontalAdvance(self.text())
        icon = 25 if self.icon_name else 0
        return QSize(math.ceil(words) + icon + 2 * (self.pad + GLOW), self.tall + 2 * GLOW)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def paintEvent(self, _e):  # noqa: N802
        p = _painter(self)
        box = QRectF(self.rect()).adjusted(GLOW, GLOW, -GLOW, -GLOW)
        shape, tint, on = theme.rounded(box, self.radius), self.tint(), self.isChecked()
        lit = on or self.main
        fill, edge, ink = ((theme.active_fill(tint), tint, theme.active_text(tint)) if lit
                           else self.rest_colors(tint))
        if not self.isEnabled():
            fill, edge, ink = (mix(theme.CARD, c, k) for c, k in ((fill, 0.45), (edge, 0.40),
                                                                  (ink, 0.45)))
        elif self.isDown():
            fill = mix(fill, theme.WELL, 0.45)
        elif self.underMouse():
            fill, edge = mix(fill, tint, 0.08), mix(edge, tint if lit else theme.GLASS, 0.45)
        if lit and self.isEnabled():
            theme.glow(p, shape, tint, GLOW, 0.8)
        shade = QLinearGradient(box.topLeft(), box.bottomLeft())
        shade.setColorAt(0, mix(fill, theme.WELL, 0.30 if lit else 0.0))
        shade.setColorAt(1, fill)
        p.setBrush(shade)
        p.setPen(pen(edge, 1, 1.4 if lit else 1))
        p.drawPath(shape)
        if on and self.isEnabled():                     # a small lamp in the lower edge
            lamp = QPainterPath(QPointF(box.center().x() - box.width() * 0.2, box.bottom()))
            lamp.lineTo(box.center().x() + box.width() * 0.2, box.bottom())
            theme.glow(p, lamp, tint, 5, 1)
            p.setPen(pen(tint.lighter(120), 1, 2.6))
            p.drawPath(lamp)
        self.draw_content(p, box, ink)
        self.draw_focus(p, QRectF(self.rect()).adjusted(2, 2, -2, -2), self.radius + 3)
        p.end()

    def draw_content(self, p: QPainter, box: QRectF, ink: QColor) -> None:
        room = box.width() - 12
        icon = 25 if self.icon_name else 0
        font = theme.fitted(self.text(), self.font().pixelSize(), 500, room - icon)
        words = QFontMetricsF(font).horizontalAdvance(self.text())
        x = box.center().x() - (words + icon) / 2
        if icon:
            icons.draw(p, self.icon_name, QRectF(x, box.center().y() - 9, 18, 18), ink)
        p.setFont(font)
        p.setPen(ink)
        p.drawText(QRectF(x + icon, box.top(), words + 2, box.height()),
                   Qt.AlignLeft | Qt.AlignVCenter | Qt.TextSingleLine, self.text())


class ModeButton(Button):
    """A power mode, always in its own colour. tile: the icon above the word."""

    def __init__(self, mode: str, words: str, tile: bool = False):
        super().__init__(words, checkable=True, icon=mode, own=theme.accent_of(mode))
        self.tile = tile
        if tile:
            self.tall, self.pad = 58, 4
            self.setFont(theme.font(13, 500, 92))
            self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def sizeHint(self) -> QSize:  # noqa: N802
        size = super().sizeHint()
        return QSize(size.width() - 25, size.height()) if self.tile else size

    def draw_content(self, p: QPainter, box: QRectF, ink: QColor) -> None:
        if not self.tile:
            super().draw_content(p, box, ink)
            return
        icons.draw(p, self.icon_name, QRectF(box.center().x() - 11, box.top() + 8, 22, 22),
                   ink, 1.7)
        font = theme.fitted(self.text(), 13, 500, box.width() - 6, 92)
        p.setFont(font)
        p.setPen(ink)
        p.drawText(box.adjusted(0, 34, 0, -5), Qt.AlignCenter | Qt.TextSingleLine, self.text())


class SegmentButton(Button):
    """One choice in a row of Segments."""

    tall, pad, radius = 26, 10, 6

    def __init__(self, words: str):
        super().__init__(words, checkable=True)
        self.setFont(theme.font(13, 500))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def rest_colors(self, tint: QColor) -> tuple:
        clear = QColor(theme.WELL)
        return clear, clear, QColor(theme.SOFT)


class Link(_Look, QPushButton):
    """A small action inside a line of text."""

    ROOM = 6           # on both sides, for the ring that shows the focus

    def __init__(self, words: str, tip: str = ""):
        super().__init__(words)
        self.setToolTip(tip)
        self.setFont(theme.body(12))
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(math.ceil(QFontMetricsF(self.font()).horizontalAdvance(self.text()))
                     + 2 * self.ROOM, 22)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def paintEvent(self, _e):  # noqa: N802
        p = _painter(self)
        font = theme.body(12)
        font.setUnderline(True)
        p.setFont(font)
        p.setPen(QColor(theme.DIM if not self.isEnabled() else theme.TEXT if self.underMouse()
                        else theme.INFO))
        p.drawText(self.rect(), Qt.AlignCenter | Qt.TextSingleLine, self.text())
        self.draw_focus(p, QRectF(self.rect()).adjusted(1, 1, -1, -1), 4)
        p.end()


class MenuButton(_Look, QAbstractButton):
    """A page in the side menu; the open page glows at both edges."""

    def __init__(self, icon: str, words: str):
        super().__init__()
        self.icon_name = icon
        self.setText(words)
        self.setCheckable(True)
        self.setAutoExclusive(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFont(theme.font(15, 450))
        self.setAttribute(Qt.WA_Hover)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(math.ceil(QFontMetricsF(self.font()).horizontalAdvance(self.text())) + 72, 42)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def paintEvent(self, _e):  # noqa: N802
        p = _painter(self)
        box, tint = QRectF(self.rect()).adjusted(0, 3, 0, -3), accent(self)
        ink = QColor(theme.TEXT if self.underMouse() else theme.SOFT)
        if self.isChecked():
            ink = mix(tint, "#ffffff", 0.12)
            shade = QLinearGradient(box.topLeft(), box.topRight())
            for at, alpha in ((0, 0.34), (0.5, 0.13), (1, 0.30)):
                shade.setColorAt(at, col(tint, alpha))
            p.fillRect(box, shade)
            for x in (box.left() + 1.5, box.right() - 1.5):
                edge = QPainterPath(QPointF(x, box.top()))
                edge.lineTo(x, box.bottom())
                theme.glow(p, edge, tint, 9, 1)
                p.setPen(pen(tint, 1, 3, Qt.FlatCap))
                p.drawPath(edge)
        elif self.underMouse():
            p.fillRect(box, col(theme.LINE, 0.35))
        if not self.isEnabled():
            ink = QColor(theme.DIM)
        icons.draw(p, self.icon_name, QRectF(20, box.center().y() - 9.5, 19, 19), ink)
        p.setFont(self.font())
        p.setPen(ink)
        p.drawText(box.adjusted(52, 0, -8, 0), Qt.AlignLeft | Qt.AlignVCenter | Qt.TextSingleLine,
                   self.text())
        self.draw_focus(p, box.adjusted(6, 2, -6, -2), 5)
        p.end()


class Segments(QWidget):
    """A few choices in one track, of which one is active."""

    chosen = Signal(object)            # by a click only, never by choose()

    def __init__(self, options=(), stretch: bool = True):
        super().__init__()
        self.buttons: dict = {}
        self.group = QButtonGroup(self)
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(0)
        self.setSizePolicy(QSizePolicy.Expanding if stretch else QSizePolicy.Maximum,
                           QSizePolicy.Fixed)
        self.setFixedHeight(SegmentButton.tall + 2 * GLOW)     # also while it has no choices
        self.set_options(options)

    def set_options(self, options) -> None:
        options = list(options)
        if [(k, b.text()) for k, b in self.buttons.items()] == options:
            return
        for b in self.buttons.values():
            self.group.removeButton(b)
            self._row.removeWidget(b)
            b.hide()
            b.deleteLater()
        self.buttons = {}
        for key, words in options:
            b = SegmentButton(words)
            b.clicked.connect(lambda _=False, k=key: self.chosen.emit(k))
            self.group.addButton(b)
            self._row.addWidget(b)
            self.buttons[key] = b

    def choose(self, key) -> None:
        choose(self.group, self.buttons, key)

    def paintEvent(self, _e):  # noqa: N802
        p = _painter(self)
        p.setBrush(QColor(theme.WELL))
        p.setPen(pen(theme.LINE))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(2.5, 2.5, -2.5, -2.5), 9, 9)
        p.end()


# ---- on and off ----------------------------------------------------------------------------

class Switch(_Look, QCheckBox):
    """For a setting that changes at once. note: what it does, in small print below."""

    PILL = QSize(40, 22)

    def __init__(self, words: str, note: str = "", tip: str = ""):
        super().__init__(words)
        self.note = note
        self.setToolTip(tip)
        self.setAccessibleDescription(note)
        self.setFont(theme.font(14, 500))
        self.setAttribute(Qt.WA_Hover)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

    def sizeHint(self) -> QSize:  # noqa: N802
        words = QFontMetricsF(self.font()).horizontalAdvance(self.text())
        note = QFontMetricsF(theme.body(12)).horizontalAdvance(self.note) if self.note else 0
        return QSize(self.PILL.width() + 18 + math.ceil(max(words, note)), 44 if self.note else 30)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def hitButton(self, pos) -> bool:  # noqa: N802
        return self.rect().contains(pos)

    def paintEvent(self, _e):  # noqa: N802
        p, on, live = _painter(self), self.isChecked(), self.isEnabled()
        w, h = self.PILL.width(), self.PILL.height()
        pill = QRectF(3, (self.rect().height() - h) / 2, w, h)
        shape, tint = theme.rounded(pill, h / 2), accent(self)
        fill, edge, knob = ((theme.active_fill(tint), tint, theme.active_text(tint)) if on else
                            (QColor(theme.WELL), QColor(theme.LINE), QColor(theme.DIM)))
        if not live:
            fill, edge, knob = (mix(theme.CARD, c, 0.4) for c in (fill, edge, knob))
        elif self.underMouse():
            edge = mix(edge, theme.GLASS, 0.45)
        if on and live:
            theme.glow(p, shape, tint, 3, 0.8)
        p.setBrush(fill)
        p.setPen(pen(edge, 1, 1.3))
        p.drawPath(shape)
        p.setPen(Qt.NoPen)
        p.setBrush(knob)
        p.drawEllipse(QPointF(pill.right() - h / 2 if on else pill.left() + h / 2,
                              pill.center().y()), h / 2 - 4.5, h / 2 - 4.5)
        area = QRectF(self.rect()).adjusted(pill.right() + 12, 0, 0, 0)
        p.setFont(self.font())
        p.setPen(QColor(theme.TEXT if live else theme.DIM))
        if self.note:
            p.drawText(area.adjusted(0, 3, 0, 0), Qt.AlignLeft | Qt.AlignTop, self.text())
            p.setFont(theme.body(12))
            p.setPen(QColor(theme.DIM))
            p.drawText(area.adjusted(0, 0, 0, -4), Qt.AlignLeft | Qt.AlignBottom, self.note)
        else:
            p.drawText(area, Qt.AlignLeft | Qt.AlignVCenter, self.text())
        self.draw_focus(p, pill.adjusted(-2.2, -2.2, 2.2, 2.2), h / 2 + 2)
        p.end()


class Check(_Look, QCheckBox):
    """For something that is one part of a larger choice."""

    def __init__(self, words: str, tip: str = ""):
        super().__init__(words)
        self.setToolTip(tip)
        self.setFont(theme.body(13))
        self.setAttribute(Qt.WA_Hover)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(math.ceil(QFontMetricsF(self.font()).horizontalAdvance(self.text())) + 34, 26)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def hitButton(self, pos) -> bool:  # noqa: N802
        return self.rect().contains(pos)

    def paintEvent(self, _e):  # noqa: N802
        p, live = _painter(self), self.isEnabled()
        box = QRectF(3, (self.rect().height() - 17) / 2, 17, 17)
        paint_check(p, box, self.isChecked(), accent(self), live, self.underMouse())
        p.setFont(self.font())
        p.setPen(QColor(theme.TEXT if live else theme.DIM))
        p.drawText(QRectF(self.rect()).adjusted(28, 0, 0, 0), Qt.AlignLeft | Qt.AlignVCenter,
                   self.text())
        self.draw_focus(p, box.adjusted(-2.5, -2.5, 2.5, 2.5), 6)
        p.end()


def paint_check(p: QPainter, box: QRectF, on: bool, tint: QColor, live: bool = True,
                hover: bool = False) -> None:
    fill, edge = ((theme.active_fill(tint), tint) if on else
                  (QColor(theme.WELL), QColor(theme.STEEL if hover else theme.LINE)))
    if not live:
        fill, edge = mix(theme.CARD, fill, 0.4), mix(theme.CARD, edge, 0.4)
    p.setBrush(fill)
    p.setPen(pen(edge, 1, 1.3))
    p.drawRoundedRect(box, 4, 4)
    if on:
        icons.draw(p, "check", box.adjusted(2.5, 2.5, -2.5, -2.5),
                   theme.active_text(tint) if live else edge, 1.9)


# ---- lists, numbers, sliders ---------------------------------------------------------------

def _chevron(p: QPainter, x: float, y: float, size: float, color, up: bool = False) -> None:
    d = -size / 2 if up else size / 2
    path = QPainterPath(QPointF(x - size, y - d))
    path.lineTo(x, y + d)
    path.lineTo(x + size, y - d)
    p.setBrush(Qt.NoBrush)
    p.setPen(pen(color, 1, 1.6))
    p.drawPath(path)


class Combo(QComboBox):
    """The style sheet leaves out Qt's arrow, which showed as a broken box; this draws one."""

    def __init__(self):
        super().__init__()
        self.setFont(theme.font(14, 450))
        self.setMinimumHeight(32)

    def paintEvent(self, e):  # noqa: N802
        super().paintEvent(e)
        p = _painter(self)
        _chevron(p, self.width() - 15, self.height() / 2, 4,
                 theme.SOFT if self.isEnabled() else theme.DIM)
        p.end()

    def wheelEvent(self, e):  # noqa: N802
        """Scrolling the page must not change a setting that happens to be under the mouse."""
        if self.hasFocus():
            super().wheelEvent(e)
        else:
            e.ignore()


class Table(QTableWidget):
    """Rows to read and to pick, without grid lines. The last column takes the free room."""

    def __init__(self, columns, row: int = 32):
        super().__init__(0, len(columns))
        self.wants: list[int] = []
        self.long: tuple[int, ...] = ()
        self.setHorizontalHeaderLabels(columns)
        self.setShowGrid(False)
        self.setIconSize(QSize(16, 16))
        self.setFont(theme.body(13))
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setTabKeyNavigation(False)                # Tab leaves the table
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(row)
        header = self.horizontalHeader()
        header.setFont(theme.body(12))
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setHighlightSections(False)
        header.setSectionsClickable(False)
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setStretchLastSection(True)

    def fit(self, *long: int) -> None:
        """Columns with long texts share the room that the others leave, so that none of them
        pushes the next one out of sight. Call it after every change of the rows."""
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Fixed)
        self.wants = [max(self.sizeHintForColumn(c), header.sectionSizeHint(c))
                      for c in range(self.columnCount())]
        self.long = long
        self._share()

    def _share(self) -> None:
        room, left = self.viewport().width(), len(self.wants)
        for c in sorted(range(left), key=lambda c: (c in self.long, self.wants[c])):
            width = self.wants[c]
            if c in self.long:
                width = min(width, max(0, room) // left)
            self.setColumnWidth(c, width)
            room, left = room - width, left - 1

    def resizeEvent(self, e):  # noqa: N802
        super().resizeEvent(e)
        self._share()


class Spin(QSpinBox):
    def __init__(self):
        super().__init__()
        self.setFont(theme.font(14, 500))
        self.setMinimumHeight(32)
        self.setMinimumWidth(88)
        self.setFocusPolicy(Qt.StrongFocus)

    def paintEvent(self, e):  # noqa: N802
        super().paintEvent(e)
        p = _painter(self)
        for up, limit in ((True, self.maximum()), (False, self.minimum())):
            free = self.isEnabled() and self.value() != limit
            _chevron(p, self.width() - 13, self.height() / 2 + (-5.5 if up else 5.5), 3.4,
                     theme.SOFT if free else theme.STEEL, up)
        p.end()

    wheelEvent = Combo.wheelEvent


class LimitSlider(_Look, QSlider):
    """A slider that also shows Lenovo's own value and the value that is active now."""

    def __init__(self):
        super().__init__(Qt.Horizontal)
        self.default: int | None = None
        self.now: int | None = None
        self.setMinimumHeight(30)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_Hover)

    def set_marks(self, default: int | None, now: int | None) -> None:
        self.default, self.now = default, now
        self.update()

    def _handle(self) -> QRectF:
        """Where Qt expects the handle to be grabbed."""
        o = QStyleOptionSlider()
        self.initStyleOption(o)
        return QRectF(self.style().subControlRect(QStyle.CC_Slider, o, QStyle.SC_SliderHandle,
                                                  self))

    def x_of(self, value: int) -> float:
        width = self._handle().width()
        span = self.width() - width
        return width / 2 + QStyle.sliderPositionFromValue(self.minimum(), self.maximum(), value,
                                                          round(span))

    def paintEvent(self, _e):  # noqa: N802
        p, tint, live = _painter(self), accent(self), self.isEnabled()
        y, x = self.height() / 2, self.x_of(self.sliderPosition())
        left, right = self.x_of(self.minimum()), self.x_of(self.maximum())
        if not live:
            tint = mix(theme.CARD, tint, 0.45)
        p.setPen(pen(theme.LINE, 1, 4))
        p.drawLine(QPointF(left, y), QPointF(right, y))
        track = QPainterPath(QPointF(left, y))
        track.lineTo(x, y)
        if live and x > left:
            theme.glow(p, track, tint, 5, 0.6)
        p.setPen(pen(tint, 1, 4))
        p.drawPath(track)
        if self.default is not None:                    # Lenovo's value: a mark below the track
            at = self.x_of(self.default)
            mark = QPainterPath(QPointF(at, y + 6))
            mark.lineTo(at + 4, y + 12)
            mark.lineTo(at - 4, y + 12)
            mark.closeSubpath()
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.DIM))
            p.drawPath(mark)
        if self.now is not None and self.now != self.sliderPosition():
            at = self.x_of(self.now)                    # still active until "Apply"
            p.setPen(pen(theme.TEXT, 0.9, 2, Qt.FlatCap))
            p.drawLine(QPointF(at, y - 7), QPointF(at, y + 5))
        big = 8.5 if live and (self.isSliderDown() or self.underMouse() or self.keyboard) else 7
        p.setBrush(QColor(theme.WELL))
        p.setPen(pen(tint, 1, 3))
        p.drawEllipse(QPointF(x, y), big, big)
        if self.keyboard:
            p.setBrush(Qt.NoBrush)
            p.setPen(pen(theme.TEXT, 0.95, 1.5))
            p.drawEllipse(QPointF(x, y), 12, 12)
        p.end()

    wheelEvent = Combo.wheelEvent


# ---- the title -----------------------------------------------------------------------------

class TitlePlate(QWidget):
    """The page's title in large glowing letters, framed like a head-up display, with a line
    that leads to whatever stands to the right of it."""

    SIZE, SIDE_ROOM = 31, 22

    def __init__(self):
        super().__init__()
        self._title = ""
        self.setFixedHeight(66)
        self.setMinimumWidth(150)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_title(self, title: str) -> None:
        if title != self._title:
            self._title = title
            self.setAccessibleName(title)
            self.update()

    def _words(self) -> tuple[str, float]:
        """The title, cut if there is no room for it, and its width."""
        m = QFontMetricsF(theme.font(self.SIZE, 650))
        words = m.elidedText(self._title, Qt.ElideRight, self.width() - 2 * self.SIDE_ROOM - 24)
        return words, m.horizontalAdvance(words)

    def plate_width(self) -> float:
        return self._words()[1] + 2 * self.SIDE_ROOM

    def paintEvent(self, _e):  # noqa: N802
        p, tint = _painter(self), accent(self)
        words, _width = self._words()
        w, top, low = self.plate_width(), 4.0, self.height() - 5.0
        middle = (top + low) / 2
        frame = QPainterPath(QPointF(24, top))
        for x, y in ((w - 6, top), (w + 4, top + 10), (w + 4, low - 10), (w - 4, low - 2),
                     (w - 34, low - 2), (w - 42, low - 8), (w * 0.52, low - 8),
                     (w * 0.52 - 8, low), (24, low)):
            frame.lineTo(x, y)
        inside = QPainterPath(frame)
        inside.lineTo(3, low)
        inside.lineTo(3, top)
        inside.closeSubpath()
        p.fillPath(inside, col(theme.WELL, 0.75))
        p.setPen(pen(theme.STEEL, 0.60, 1))
        p.drawPath(frame)
        p.setPen(pen(theme.STEEL, 0.75, 3, Qt.FlatCap))
        for a, b, y in ((w * 0.52 + 6, w * 0.52 + 22, low - 8), (w - 30, w - 8, low - 2)):
            p.drawLine(QPointF(a, y), QPointF(b, y))
        lead = QPainterPath(QPointF(w + 4, middle))
        lead.lineTo(self.width() - 7, middle)
        p.setPen(pen(theme.STEEL, 0.65, 1))
        p.drawPath(lead)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(theme.STEEL))
        p.drawEllipse(QPointF(self.width() - 6, middle), 2.8, 2.8)
        corners = QPainterPath()
        for y, inwards in ((top, 1), (low, -1)):
            corners.moveTo(18, y)
            corners.lineTo(3, y)
            corners.lineTo(3, y + 14 * inwards)
        corners.moveTo(3, middle - 5)
        corners.lineTo(3, middle + 5)
        theme.glow(p, corners, tint, 6, 0.9)
        p.setPen(pen(tint, 1, 2.2, Qt.SquareCap))
        p.setBrush(Qt.NoBrush)
        p.drawPath(corners)
        letters = QPainterPath()
        font = theme.font(self.SIZE, 650)
        letters.addText(QPointF(self.SIDE_ROOM, middle + QFontMetricsF(font).capHeight() / 2 - 1),
                        font, words)
        theme.glow(p, letters, tint, 9, 0.42)
        p.fillPath(letters, mix(tint, "#ffffff", 0.10))
        p.end()
