# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""The look of the app in one place: colours, fonts, the style sheet, small drawing helpers.

Dark blue glass with one accent, the colour of the active power mode. Only fonts that come
with Windows are used, and everything is drawn by Qt's painter, so the look needs no files.
tests/test_look.py checks that every text stays readable (contrast 4.5:1) in every mode.
"""
import sys

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QGuiApplication, QLinearGradient,
                           QPainter, QPainterPath, QPen)

BG_TOP, BG_BOTTOM = "#070b11", "#0f1a24"      # window and panel, from top to bottom
SIDE, CARD, WELL = "#12171c", "#141d26", "#0c131a"
LINE, LINE_SOFT = "#2f404d", "#22303b"
GLASS, STEEL = "#9fdcf0", "#5b97af"           # the see-through laptop
TEXT, SOFT, DIM = "#eef4f8", "#b3c0ca", "#8797a4"
OK, WARN, BAD, INFO = "#4fe0a2", "#ffc24d", "#ff8a92", "#7dbdff"
ACCENTS = {"quiet": "#4aa3ff", "balanced": "#dbe7f0", "performance": "#ff4d5d",
           "custom": "#a978ff"}
UNKNOWN = "#9aabb8"
LEVELS = {"ok": OK, "warn": WARN, "error": BAD}       # of a result shown to the user

HEAD_FONT, BODY_FONT = "Bahnschrift", "Segoe UI Variable Text"


def accent_of(mode_name: str | None) -> str:
    return ACCENTS.get(mode_name or "", UNKNOWN)


# ---- fonts ---------------------------------------------------------------------------------

def font(px: float, weight: int = 400, width: int = 100) -> QFont:
    """For names, numbers and buttons. Bahnschrift: weight 300-700, width 75-100."""
    f = QFont([HEAD_FONT, "Segoe UI"])
    f.setPixelSize(max(1, round(px)))
    f.setWeight(QFont.Weight(weight))         # for a PC without Bahnschrift
    f.setVariableAxis(QFont.Tag("wght"), weight)
    f.setVariableAxis(QFont.Tag("wdth"), width)
    f.setHintingPreference(QFont.PreferNoHinting)
    return f


def fitted(words: str, px: float, weight: int, room: float, width: int = 100) -> QFont:
    """The font in which words fit into room: narrower letters first, then smaller ones."""
    f = font(px, weight, width)
    while QFontMetricsF(f).horizontalAdvance(words) > room and (width > 75 or px > 8):
        width, px = (width - 5, px) if width > 75 else (width, px - 1)
        f = font(px, weight, width)
    return f


def body(px: float, weight: int = 400) -> QFont:
    """For sentences."""
    f = QFont([BODY_FONT, "Segoe UI"])
    f.setPixelSize(max(1, round(px)))
    f.setWeight(QFont.Weight(weight))
    return f


# ---- colours -------------------------------------------------------------------------------

def col(color, alpha: float | None = None) -> QColor:
    c = QColor(color)
    if alpha is not None:
        c.setAlphaF(max(0.0, min(1.0, alpha)))
    return c


def mix(a, b, t: float) -> QColor:
    """Between colour a (t = 0) and colour b (t = 1)."""
    t = max(0.0, min(1.0, t))
    pairs = zip(QColor(a).getRgbF(), QColor(b).getRgbF())
    return QColor.fromRgbF(*(max(0.0, min(1.0, x + (y - x) * t)) for x, y in pairs))


def active_fill(accent) -> QColor:
    """Behind the text of a chosen button."""
    return mix(CARD, accent, 0.24)


def active_text(accent) -> QColor:
    return mix(accent, "#ffffff", 0.45)


def rest_fill(accent) -> QColor:
    """A mode button that is not active shows a hint of its own colour."""
    return mix(CARD, accent, 0.08)


def rest_text(accent) -> QColor:
    return mix(accent, SOFT, 0.25)


# ---- drawing helpers -----------------------------------------------------------------------

def rounded(rect: QRectF, radius: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path


def pen(color, alpha: float = 1.0, width: float = 1.0, cap=Qt.RoundCap) -> QPen:
    p = QPen(col(color, alpha), width)
    p.setCapStyle(cap)
    p.setJoinStyle(Qt.RoundJoin)
    return p


def glow(p: QPainter, path: QPainterPath, color, reach: float = 8, strength: float = 0.5) -> None:
    """Soft light around a shape: wide, faint strokes on top of each other, one for each 1.3
    units it reaches, so that no steps can be seen."""
    p.setBrush(Qt.NoBrush)
    n, seen = max(4, min(10, round(reach / 1.3))), 0.0
    for i in range(n):
        part = (i + 1) / n                                # 1 is the stroke next to the shape
        want = 0.67 * part ** 1.8
        p.setPen(pen(color, (want - seen) / (1 - seen) * strength, 2 * reach * (1 - i / n)))
        p.drawPath(path)
        seen = want


def plate(p: QPainter, box: QRectF, color, alpha: float = 0.9) -> None:
    """Dark glass with two cut corners, and light at the other two: what the popup and the
    overlay are drawn on. alpha: how little of the program below shines through."""
    left, top, right, low, cut = *box.getCoords(), 11
    frame = QPainterPath(QPointF(left, top))
    for x, y in ((right - cut, top), (right, top + cut), (right, low), (left + cut, low),
                 (left, low - cut)):
        frame.lineTo(x, y)
    frame.closeSubpath()
    shade = QLinearGradient(box.topLeft(), box.bottomLeft())
    shade.setColorAt(0, col(BG_TOP, alpha))
    shade.setColorAt(1, col(BG_BOTTOM, alpha))
    p.fillPath(frame, shade)
    p.setBrush(Qt.NoBrush)
    p.setPen(pen(STEEL, 0.6, 1))
    p.drawPath(frame)
    corners = QPainterPath()
    for x, y, inwards in ((left, top, 1), (right, low, -1)):
        corners.moveTo(x, y + 16 * inwards)
        corners.lineTo(x, y)
        corners.lineTo(x + 22 * inwards, y)
    glow(p, corners, color, 6, 0.9)
    p.setPen(pen(color, 1, 2, Qt.SquareCap))
    p.drawPath(corners)


# ---- Windows -------------------------------------------------------------------------------

def dress_title_bar(window) -> None:
    """Colour Windows' own title bar like the app and leave out its text (the taskbar still
    shows it). Moving, snapping and the three buttons stay Windows' own. Windows 11 only;
    elsewhere nothing changes."""
    if sys.platform != "win32" or QGuiApplication.platformName() != "windows":
        return
    import ctypes
    from ctypes import wintypes

    def colorref(color) -> int:
        c = QColor(color)
        return c.red() | c.green() << 8 | c.blue() << 16
    hwnd = wintypes.HWND(int(window.winId()))
    try:
        dwm = ctypes.WinDLL("dwmapi")
        set_attribute = dwm.DwmSetWindowAttribute
        set_attribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        set_attribute.restype = ctypes.c_long
        for attribute, value in ((20, 1), (35, colorref(BG_TOP)), (34, colorref(LINE)),
                                 (36, colorref(SOFT))):     # dark, title bar, border, text
            v = wintypes.DWORD(value)
            set_attribute(hwnd, attribute, ctypes.byref(v), ctypes.sizeof(v))
        options = (wintypes.DWORD * 2)(3, 3)                # no title text, no icon
        theme_attribute = ctypes.WinDLL("uxtheme").SetWindowThemeAttribute
        theme_attribute.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        theme_attribute.restype = ctypes.c_long
        theme_attribute(hwnd, 1, options, ctypes.sizeof(options))
    except (OSError, AttributeError):
        pass


def animations_on() -> bool:
    """False if the user switched off Windows' animation effects."""
    if sys.platform != "win32":
        return True
    import ctypes
    from ctypes import wintypes
    on = wintypes.BOOL(True)
    ctypes.WinDLL("user32").SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0)
    return bool(on.value)


# ---- style sheet ---------------------------------------------------------------------------

_STYLE = """
QMainWindow, QDialog { background: @bottom; }
QWidget#page, QWidget#content, QWidget#clear, QScrollArea, QScrollArea > QWidget > QWidget,
QStackedWidget { background: transparent; border: none; }
QLabel { color: @soft; background: transparent; }
QLabel#h1, QLabel#h2, QLabel#name { color: @text; }
QLabel#dim { color: @dim; }
QLabel#warn { color: @warn; }
QFrame#card { background: @card; border: 1px solid @line; border-radius: 8px; }
QFrame#banner { background: #2a2110; border: 1px solid #7a5a17; border-radius: 8px; }
QFrame#banner QLabel { color: @warn; }
QFrame#line { background: @line; border: none; }
QLineEdit, QComboBox, QSpinBox { background: @well; color: @text; border: 1px solid @line;
    border-radius: 6px; padding: 5px 10px; selection-background-color: @accent;
    selection-color: @well; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus { border: 1px solid @accent; }
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled { color: @dim; }
QComboBox { padding-right: 26px; }
QSpinBox { padding-right: 20px; }
QComboBox::drop-down, QSpinBox::up-button, QSpinBox::down-button { background: transparent;
    border: none; width: 22px; }
QComboBox::down-arrow, QSpinBox::up-arrow, QSpinBox::down-arrow { image: none; }
QComboBox QAbstractItemView { background: @card; color: @text; border: 1px solid @line;
    outline: none; selection-background-color: @chosen; selection-color: @text; }
QAbstractItemView { background: transparent; color: @soft; border: none; outline: none; }
QTableWidget::item, QListWidget::item { border: none; padding: 0 8px; }
QTableWidget::item:selected { background: @chosen; color: @text; }
QHeaderView { background: transparent; border: none; }
QHeaderView::section { background: transparent; color: @dim; border: none; padding: 6px 11px;
    border-bottom: 1px solid @line; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle { background: @line; border-radius: 3px; min-height: 32px; min-width: 32px; }
QScrollBar::handle:hover { background: @steel; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QStatusBar { background: transparent; color: @soft; }
QStatusBar::item { border: none; }
QSizeGrip { background: transparent; }
QToolTip { background: @card; color: @text; border: 1px solid @line; padding: 5px 8px; }
QMenu { background: @card; color: @text; border: 1px solid @line; padding: 6px; }
QMenu::item { padding: 6px 26px 6px 8px; border-radius: 5px; }
QMenu::icon { margin-left: 8px; }
QMenu::item:selected { background: @chosen; }
QMenu::item:disabled { color: @dim; }
QMenu::separator { height: 1px; background: @line; margin: 6px 8px; }
QMessageBox QLabel#qt_msgbox_label { color: @text; font-size: 17px; font-weight: 600; }
QMessageBox QPushButton { background: @card; color: @text; border: 1px solid @line;
    border-radius: 6px; padding: 7px 18px; }
QMessageBox QPushButton:hover, QMessageBox QPushButton:focus { border: 1px solid @accent; }
"""


def style(mode_name: str | None) -> str:
    """The style sheet for Qt's standard controls, with the mode's accent."""
    accent = accent_of(mode_name)
    values = {"bottom": BG_BOTTOM, "text": TEXT, "soft": SOFT, "dim": DIM, "warn": WARN,
              "card": CARD, "line": LINE, "well": WELL, "accent": accent, "steel": STEEL,
              "chosen": active_fill(accent).name()}
    sheet = _STYLE
    for name in sorted(values, key=len, reverse=True):
        sheet = sheet.replace("@" + name, values[name])
    return sheet
