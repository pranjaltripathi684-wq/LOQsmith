# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Tray icons drawn at runtime: one colour per power mode (Lenovo's LED colours)."""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap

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
