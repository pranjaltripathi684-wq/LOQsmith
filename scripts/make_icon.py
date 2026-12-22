# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Draw LOQsmith's icon, a ring in the colours of the four power modes, and the two pictures
in its setup program.

    python scripts\\make_icon.py        writes package_bin\\loqsmith.ico, installer\\*.png

Only needed after changing the drawing. The results are kept in the repository, so that a
package does not depend on how this PC's Qt draws. Needs PySide6 (requirements.txt).
"""
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter, QPen  # noqa: E402

from loqsmith.gui.icons import MODE_COLORS  # noqa: E402

SIZES = (16, 20, 24, 32, 40, 48, 64, 256)
OUT = ROOT / "package_bin" / "loqsmith.ico"
CORNER = ROOT / "installer" / "wizard-corner.png"
SIDE = ROOT / "installer" / "wizard-side.png"
TILE = QColor("#111827")                             # same as behind the tray icon's letters


def ring(p: QPainter, area: QRectF) -> None:
    gap = 7                                          # degrees, on both sides of each arc
    for i, color in enumerate(MODE_COLORS.values()):
        p.setPen(QPen(QColor(color), area.width() * 0.29, Qt.SolidLine, Qt.FlatCap))
        p.drawArc(area, (90 * i + gap) * 16, (90 - 2 * gap) * 16)     # in 1/16 degree


def draw(size: int) -> QImage:
    image = QImage(size, size, QImage.Format_ARGB32)
    image.fill(0)
    p = QPainter(image)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(TILE)
    p.drawRoundedRect(QRectF(0, 0, size, size), size * 0.22, size * 0.22)
    inset = size * 0.24
    ring(p, QRectF(inset, inset, size - 2 * inset, size - 2 * inset))
    p.end()
    return image


def corner() -> QImage:
    """The small picture at the top right of the setup program: the icon, with some space."""
    image = QImage(256, 256, QImage.Format_ARGB32)
    image.fill(0)
    p = QPainter(image)
    p.drawImage(24, 24, draw(208))
    p.end()
    return image


def side() -> QImage:
    """The tall picture on the setup program's last page (Inno Setup wants 164 to 314)."""
    image = QImage(410, 785, QImage.Format_RGB32)
    image.fill(TILE)
    p = QPainter(image)
    p.setRenderHint(QPainter.Antialiasing)
    ring(p, QRectF(125, 312, 160, 160))
    p.end()
    return image


def entry(image: QImage) -> bytes:
    """One picture as Windows wants it in an .ico: a plain bitmap, or a PNG for 256 pixels."""
    size = image.width()
    if size >= 256:
        data = QByteArray()
        out = QBuffer(data)
        out.open(QIODevice.WriteOnly)
        image.save(out, "PNG")
        return bytes(data.data())
    pixels = bytes(image.constBits())                # blue, green, red, alpha; top row first
    rows = [pixels[y * size * 4:(y + 1) * size * 4] for y in reversed(range(size))]
    # the height counts the see-through mask too; alpha does its work, so it stays empty
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    return header + b"".join(rows) + bytes((size + 31) // 32 * 4 * size)


def icon() -> bytes:
    entries = [entry(draw(s)) for s in SIZES]
    out, at = struct.pack("<HHH", 0, 1, len(SIZES)), 6 + 16 * len(SIZES)
    for size, data in zip(SIZES, entries):
        out += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), at)
        at += len(data)
    return out + b"".join(entries)


if __name__ == "__main__":
    OUT.write_bytes(icon())
    corner().save(str(CORNER))
    side().save(str(SIDE))
    for f in (OUT, CORNER, SIDE):
        print(f"{f}: {f.stat().st_size:,} bytes")
