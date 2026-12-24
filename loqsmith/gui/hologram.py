# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""The see-through laptop: temperatures, GPU power and battery as light on a drawing of the LOQ.

Everything is drawn from lines and gradients with Qt's painter through a small camera, so it
is sharp at any size and needs no files. Honest by design: a ring without a reading stays
empty, heat is only drawn above 45 °C, and the laptop's screen and keys show the real refresh
rate and keyboard light. Only the chips' exact places are a sketch (the tip says so), and no
fan is drawn turning, because this laptop reports no fan speed.

It repaints only for a new reading, and moves only for 450 ms after the power mode changed.
"""
import math
from typing import NamedTuple

from PySide6.QtCore import QEasingCurve, QEvent, QPointF, QRectF, Qt, QVariantAnimation, Slot
from PySide6.QtGui import (QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
                           QPolygonF, QRadialGradient, QTransform)
from PySide6.QtWidgets import QToolTip, QWidget

from . import theme
from .theme import GLASS, STEEL, col, mix, pen

# ---- the laptop in centimetres: x to the right, y to the back, z up --------------------------
WIDE, DEEP, THICK = 36.0, 26.5, 2.1
HINGE, TILT, LID = 23.4, math.radians(17), 23.6       # where the lid stands, its angle, height
FLOOR = -3.0
CHIPS = {"cpu": (10.4, 17.0), "gpu": (23.2, 14.6)}
KEYS_AT = (1.7, 21.7, 32.6, 11.6)                     # left edge, back edge, width, depth
TOUCHPAD = (9.8, 1.5, 21.6, 8.6)
LABELS = {"cpu": "CPU", "gpu": "GPU", "gpu_w": "GPU power", "battery": "Battery"}
UNKNOWN = "–"


def _on_lid(across: float, up: float, back: float = 0.0) -> tuple[float, float, float]:
    return (across, HINGE + up * math.sin(TILT) + back * math.cos(TILT),
            THICK + up * math.cos(TILT) - back * math.sin(TILT))


# what has to fit into the picture: the glass plate below the laptop and the top of the lid
OUTLINE = [(-4, -3.4, -2.6), (WIDE + 4, -3.4, -2.6), (WIDE + 4, DEEP + 3, -2.6),
           (-4, DEEP + 3, -2.6), _on_lid(0, LID + 0.65), _on_lid(WIDE, LID + 0.65)]


def _keyboard() -> dict[str, tuple[float, float, float, float]]:
    """The LOQ's own key layout: name -> left, front, right, back in cm."""
    pad = 14.6                                         # where the number block starts
    rows = [
        (0, 0, 0.72, [("Esc", 1.0), *((f"F{i}", 0.9) for i in range(1, 13)), ("Ins", 0.9),
                      ("PrtSc", 0.9), ("Del", 0.9)]),
        (0, pad, 0.72, ["Home", "End", "PgUp", "PgDn"]),
        (0.8, 0, 1, ["`", *"1234567890", "-", "=", ("Backspace", 1.5)]),
        (0.8, pad, 1, ["Num", "n/", "n*", "n-"]),
        (1.8, 0, 1, [("Tab", 1.4), *"QWERTYUIOP", "[", "]", ("\\", 1.1)]),
        (1.8, pad, 1, ["n7", "n8", "n9"]),
        (2.8, 0, 1, [("Caps", 1.65), *"ASDFGHJKL", ";", "'", ("Enter", 1.85)]),
        (2.8, pad, 1, ["n4", "n5", "n6"]),
        (3.8, 0, 1, [("Shift", 2.15), *"ZXCVBNM", ",", ".", "/", ("Shift right", 2.35)]),
        (3.8, pad, 1, ["n1", "n2", "n3"]),
        (4.8, 0, 1, [("Ctrl", 1.25), "Fn", "Win", "Alt", ("Space", 5.25), "Alt right",
                     "Ctrl right"]),
        (4.8, pad, 1, [("n0", 2), "n."]),
        (1.8, pad + 3, 2, ["n+"]), (3.8, pad + 3, 2, ["n Enter"]),
        (5.0, 12.5, 1, ["Up"]), (6.0, 11.5, 1, ["Left", "Down", "Right"]),
    ]
    left, back, width, depth = KEYS_AT
    unit_x, unit_y, gap = width / 18.6, depth / 7.0, 0.13
    keys = {}
    for y, x, height, names in rows:
        for item in names:
            name, wide = item if isinstance(item, tuple) else (item, 1.0)
            keys[name] = (left + (x + gap) * unit_x, back - (y + height - gap) * unit_y,
                          left + (x + wide - gap) * unit_x, back - (y + gap) * unit_y)
            x += wide
    return keys


KEYS = _keyboard()


class Camera:
    """Looks at the laptop from the front right, a little from above, with mild perspective."""

    def __init__(self, yaw: float = 34, pitch: float = 35, distance: float = 165):
        a, b = math.radians(yaw), math.radians(pitch)
        self._yaw, self._pitch = (math.cos(a), math.sin(a)), (math.cos(b), math.sin(b))
        self._distance = distance
        self.scale, self.x, self.y = 1.0, 0.0, 0.0

    def __call__(self, x: float, y: float, z: float = 0.0) -> QPointF:
        x, y, z = x - 18, y - 12.5, z - 5.5            # turns around the laptop's middle
        (c, s), (cp, sp) = self._yaw, self._pitch
        across, away = x * c + y * s, y * c - x * s
        up, depth = away * sp + z * cp, away * cp - z * sp
        k = self.scale * self._distance / (self._distance + depth)
        return QPointF(self.x + across * k, self.y - up * k)

    @classmethod
    def framing(cls, box: QRectF) -> "Camera":
        """The camera that shows the whole laptop as large as possible inside box."""
        cam = cls()
        points = [cam(*p) for p in OUTLINE]
        left, right = min(p.x() for p in points), max(p.x() for p in points)
        top, bottom = min(p.y() for p in points), max(p.y() for p in points)
        cam.scale = min(box.width() / (right - left), box.height() / (bottom - top))
        cam.x = box.center().x() - cam.scale * (left + right) / 2
        cam.y = box.center().y() - cam.scale * (top + bottom) / 2
        return cam

    @property
    def stroke(self) -> float:
        """Line widths follow the size of the laptop."""
        return self.scale / 13


class Ring(NamedTuple):
    x: float
    y: float
    radius: float
    flat: float = 1.0          # below 1 the ring lies on the floor


def place(width: float, height: float) -> tuple[Camera, dict[str, Ring]]:
    """Where the laptop and its rings go in a picture of this size."""
    if width / height < 1.7:                           # the tray panel
        r = min(width * 0.098, height * 0.15)
        cam = Camera.framing(QRectF(width * 0.17, height * 0.09, width * 0.66, height * 0.80))
        spots = ((0.165, 0.245), (0.845, 0.325), (0.175, 0.80), (0.840, 0.835))
    else:
        r = min(height * 0.15, width * 0.07)
        cam = Camera.framing(QRectF(width * 0.205, height * 0.035, width * 0.60, height * 0.93))
        spots = ((0.150, 0.290), (0.865, 0.375), (0.165, 0.785), (0.850, 0.825))
    sizes = ((1, 1), (1, 1), (1.10, 0.56), (1, 0.56))
    return cam, {key: Ring(width * x, height * y, r * k, flat)
                 for key, (x, y), (k, flat) in zip(LABELS, spots, sizes)}


# ---- readings ------------------------------------------------------------------------------

class Reading(NamedTuple):
    text: str
    part: float | None         # how much of the ring is lit, 0 to 1; None: nothing to show


def number(value) -> float | None:
    """nvidia-smi answers in text, and with things like '[N/A]'."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        n = float(value)
    except ValueError:
        return None
    return n if math.isfinite(n) and n >= 0 else None


def readings(st: dict) -> dict[str, Reading]:
    s = st.get("sensors") or {}
    out = {}
    for key in ("cpu", "gpu"):
        t = number(s.get(f"{key}_temp_c"))             # 0 is the firmware's "no reading"
        out[key] = Reading(f"{t:.0f}°", min(1.0, t / 100)) if t else Reading(UNKNOWN, None)
    nv = s.get("nvidia") or {}
    watts, limit = number(nv.get("power.draw")), number(nv.get("power.limit"))
    out["gpu_w"] = (Reading("idle", None) if watts is None else
                    Reading(f"{watts:.0f} W", min(1.0, watts / limit) if limit else None))
    percent = number((st.get("battery") or {}).get("percent"))
    if percent is not None:
        out["battery"] = Reading(f"{percent:.0f}%", min(1.0, percent / 100))
    return out


def heat(temp: float | None) -> float:
    """How high the hot air is drawn, in cm: nothing up to 45 °C, most from 90 °C."""
    return 0.0 if temp is None or temp <= 45 else 3 + 14 * min(1.0, (temp - 45) / 45)


def chip_color(accent, temp: float | None) -> QColor:
    """The mode's colour up to 58 °C, then more and more orange up to 90 °C."""
    x = max(0.0, min(1.0, ((temp or 0) - 58) / 32))
    return mix(accent, "#ff7a45", x * x * (3 - 2 * x))


# ---- drawing: small parts ------------------------------------------------------------------

def _corners(x0, y0, x1, y1, r, steps=5) -> list[tuple[float, float]]:
    """A rectangle with round corners, from the front right one counter-clockwise."""
    points = []
    for cx, cy, start in ((x1 - r, y0 + r, -90), (x1 - r, y1 - r, 0), (x0 + r, y1 - r, 90),
                          (x0 + r, y0 + r, 180)):
        for i in range(steps + 1):
            a = math.radians(start + 90 * i / steps)
            points.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return points


def shape(cam: Camera, points, closed=True) -> QPainterPath:
    path = QPainterPath()
    path.addPolygon(QPolygonF([cam(*p) for p in points]))
    if closed:
        path.closeSubpath()
    return path


def flat(cam: Camera, x0, y0, x1, y1, r, z) -> QPainterPath:
    return shape(cam, [(x, y, z) for x, y in _corners(x0, y0, x1, y1, r)])


def fill(p: QPainter, path: QPainterPath, brush) -> None:
    p.setPen(Qt.NoPen)
    p.setBrush(brush)
    p.drawPath(path)


def line(p: QPainter, path: QPainterPath, color, alpha, width, shine=0.0) -> None:
    p.setBrush(Qt.NoBrush)
    if shine:
        for part in (1.0, 0.55):
            p.setPen(pen(color, shine * (1.2 - part), 6 * width * part))
            p.drawPath(path)
    p.setPen(pen(color, alpha, width))
    p.drawPath(path)


def _edge(p: QPainter, path: QPainterPath, k: float) -> None:
    """A lit edge of glass: wide soft light, narrow bright light, a white core."""
    p.setBrush(Qt.NoBrush)
    for width, alpha, color in ((13, 0.05, GLASS), (7, 0.10, GLASS), (3.2, 0.30, GLASS),
                                (1.25, 0.95, "#c9f0fb")):
        p.setPen(pen(color, alpha, width * k))
        p.drawPath(path)


def glow_at(p: QPainter, at: QPointF, rx, ry, color, alpha) -> None:
    """A round pool of light that fades out softly."""
    g = QRadialGradient(0, 0, rx)
    for i in range(9):
        g.setColorAt(i / 8, col(color, alpha * (math.cos(i / 8 * math.pi) + 1) / 2))
    p.save()
    p.setCompositionMode(QPainter.CompositionMode_Plus)
    p.translate(at)
    p.scale(1, ry / rx)
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(g))
    p.drawEllipse(QPointF(0, 0), rx, rx)
    p.restore()


def write(p: QPainter, x, y, width, height, words, font, color) -> None:
    p.setFont(font)
    p.setPen(QColor(color))
    p.drawText(QRectF(x, y, width, height), Qt.AlignCenter | Qt.TextSingleLine, words)


# ---- drawing: the scene --------------------------------------------------------------------

def paint_floor(p: QPainter, cam: Camera, width: float) -> None:
    light = QRadialGradient(cam(18, 13, FLOOR), width * 0.56)
    light.setColorAt(0, col("#3e6b82", 0.60))
    light.setColorAt(0.55, col("#335a6f", 0.30))
    light.setColorAt(1, col("#2a4a5c", 0))
    grid, dots, step = QPainterPath(), QPainterPath(), 11
    for i in range(-9, 13):
        for a, b in (((i * step, -99), (i * step, 132)), ((-99, i * step), (143, i * step))):
            grid.moveTo(cam(*a, FLOOR))
            grid.lineTo(cam(*b, FLOOR))
        for j in range(-9, 13):
            if (i * 7 + j * 3) % 4 == 0:
                dots.addEllipse(cam(i * step, j * step, FLOOR), 1.7, 1.2)
    p.setPen(QPen(QBrush(light), 0.8))
    p.setBrush(Qt.NoBrush)
    p.drawPath(grid)
    fill(p, dots, QBrush(light))


def paint_laptop(p: QPainter, cam: Camera, light: float, hz: str) -> None:
    """light: keyboard light from 0 to 1; hz: what the screen shows."""
    k = cam.stroke
    for z, alpha, shine in ((-2.6, 0.45, 0.0), (-1.7, 0.85, 0.10)):    # the glass plate below
        plate = flat(cam, -4, -3.4, WIDE + 4, DEEP + 3, 1.5, z)
        fill(p, plate, col("#3b6577", 0.13))
        line(p, plate, STEEL, alpha, k, shine)
    _paint_body(p, cam, k)
    keys = QPainterPath()
    for x0, y0, x1, y1 in KEYS.values():
        keys.addPath(shape(cam, [(x0, y0, THICK), (x1, y0, THICK), (x1, y1, THICK),
                                  (x0, y1, THICK)]))
    fill(p, keys, col("#0d1a23", 0.55))
    fill(p, keys, col(GLASS, 0.05 + 0.19 * light))
    line(p, keys, GLASS, 0.42 + 0.33 * light, 0.75 * k)
    _paint_lid(p, cam, k, hz)


def _paint_body(p: QPainter, cam: Camera, k: float) -> None:
    bottom = flat(cam, 0, 0, WIDE, DEEP, 1.4, 0)
    top = flat(cam, 0, 0, WIDE, DEEP, 1.4, THICK)
    fill(p, bottom.united(top), col("#0b1a24", 0.72))
    shine = QLinearGradient(cam(0, 0, THICK), cam(WIDE, DEEP, THICK))
    for at, color, alpha in ((0, "#8fd6ee", 0.20), (0.30, "#3d6f84", 0.07),
                             (0.75, "#3d6f84", 0.06), (1, "#8fd6ee", 0.17)):
        shine.setColorAt(at, col(color, alpha))
    fill(p, top, QBrush(shine))
    line(p, bottom, STEEL, 0.65, k)
    _edge(p, top, k)
    openings = QPainterPath()                          # air vents and two ports on the side
    for i in range(11):
        y = 13.6 + i * 0.85
        openings.moveTo(cam(WIDE, y, 0.55))
        openings.lineTo(cam(WIDE, y, 1.55))
    for y in (4.6, 7.4):
        openings.addPath(shape(cam, [(WIDE, y, 0.7), (WIDE, y + 1.5, 0.7), (WIDE, y + 1.5, 1.3),
                                      (WIDE, y, 1.3)]))
    line(p, openings, GLASS, 0.5, k)
    pad = flat(cam, *TOUCHPAD, 0.5, THICK)
    fill(p, pad, col(GLASS, 0.05))
    line(p, pad, GLASS, 0.55, 0.9 * k)
    power = QPainterPath()
    power.addEllipse(cam(18.2, 22.6, THICK), 5.2 * k, 2.6 * k)
    line(p, power, GLASS, 0.8, 1.1 * k)


def _paint_lid(p: QPainter, cam: Camera, k: float, hz: str) -> None:
    def on_lid(points, back=0.0) -> QPainterPath:
        return shape(cam, [_on_lid(x, y, back) for x, y in points])
    round_ = _corners(0, 0.3, WIDE, LID, 1.2)
    rim = [(WIDE, 0.3), *round_[6:12], (24.5, LID), (23.6, LID + 0.65), (12.4, LID + 0.65),
           (11.5, LID), *round_[12:18], (0, 0.3)]      # with the bump for the camera
    behind, front = on_lid(rim, 0.55), on_lid(rim)
    fill(p, behind.united(front), col("#0b1821", 0.50))
    screen = on_lid(_corners(0.75, 1.9, WIDE - 0.75, LID - 0.75, 0.5))
    shine = QLinearGradient(cam(*_on_lid(0, LID)), cam(*_on_lid(WIDE, 0)))
    for at, color, alpha in ((0, "#8fd3ea", 0.20), (0.42, "#5a93aa", 0.11), (0.43, "#0c1a24", 0.30),
                             (1, "#6fb4cc", 0.13)):
        shine.setColorAt(at, col(color, alpha))
    fill(p, screen, QBrush(shine))
    _paint_screen(p, cam, k, hz)
    line(p, screen, GLASS, 0.55, 0.9 * k)
    line(p, behind, STEEL, 0.50, 0.9 * k)
    _edge(p, front, k)
    for x in (4.4, 28.2):                              # hinges
        hinge = shape(cam, [(x, HINGE - 0.7, THICK), (x + 3.6, HINGE - 0.7, THICK),
                             _on_lid(x + 3.6, 1.0), _on_lid(x, 1.0)])
        fill(p, hinge, col("#10222c", 0.8))
        line(p, hinge, GLASS, 0.75, k)


def _paint_screen(p: QPainter, cam: Camera, k: float, hz: str) -> None:
    """A crosshair, a wave and the refresh rate, tilted with the screen."""
    corners = [(0.75, LID - 0.75), (WIDE - 0.75, LID - 0.75), (WIDE - 0.75, 1.9), (0.75, 1.9)]
    tilt = QTransform.quadToQuad(
        QPolygonF([QPointF(0, 0), QPointF(340, 0), QPointF(340, 210), QPointF(0, 210)]),
        QPolygonF([cam(*_on_lid(x, y)) for x, y in corners]))
    if tilt is None:
        return
    cross = QPainterPath()
    for a, b in (((0, 105), (120, 105)), ((170, 0), (170, 74)), ((170, 136), (170, 210))):
        cross.moveTo(*a)
        cross.lineTo(*b)
    for r in (22, 31):
        cross.addEllipse(QPointF(170, 105), r, r)
    line(p, tilt.map(cross), GLASS, 0.26, 0.9 * k)
    wave = QPainterPath()
    for i in range(13):
        s = (i - 6) / 6
        wave.moveTo(196, 105 + s * 3)
        wave.cubicTo(236, 105 + s * 8, 250, 105 + s * 62, 340, 105 + s * 78 + 8 * math.sin(i))
    for i in range(12):
        x = 206 + i * 12
        e = 1 / (1 + math.exp(-(x - 262) / 17))
        wave.moveTo(x, 101 - 72 * e)
        wave.quadTo(x + 5, 105, x, 109 + 74 * e)
    line(p, tilt.map(wave), GLASS, 0.20, 0.7 * k)
    if hz:
        words = QPainterPath()
        words.addText(QPointF(18, 46), theme.font(34, 500), hz)
        fill(p, tilt.map(words), col(GLASS, 0.72))


def paint_traces(p: QPainter, cam: Camera, accent) -> None:
    """Thin conductor lines that leave the laptop on both sides."""
    k = cam.stroke
    for points, color, alpha in (
            ([(0, 17, 0), (-6, 17, FLOOR), (-8, 19, FLOOR), (-12, 19, FLOOR)], accent, 0.75),
            ([(0, 19, 0), (-7, 19, FLOOR), (-10, 23, FLOOR)], STEEL, 0.8),
            ([(0, 14, 0), (-8, 14, FLOOR), (-11, 11, FLOOR), (-15, 11, FLOOR)], accent, 0.55),
            ([(WIDE, 9, 0), (47, 9, FLOOR), (52, 14, FLOOR), (60, 14, FLOOR)], STEEL, 0.7),
            ([(WIDE, 7, 0), (48, 7, FLOOR), (55, 0, FLOOR), (62, 0, FLOOR)], STEEL, 0.6)):
        line(p, shape(cam, points, closed=False), color, alpha, 1.1 * k, 0.08)
        end = QPainterPath()
        end.addEllipse(cam(*points[-1]), 2.4 * k, 2.0 * k)
        fill(p, end, col(color, alpha))


def paint_wave(p: QPainter, cam: Camera, accent, t: float) -> None:
    """A ring of light that runs over the floor, t from 0 to 1."""
    r = 12 + 95 * t
    ring = shape(cam, [(18 + r * math.cos(a), 13 + r * math.sin(a), FLOOR)
                        for a in (math.tau * i / 72 for i in range(72))])
    p.setBrush(Qt.NoBrush)
    for width, alpha in ((26, 0.10), (12, 0.20), (2.4, 0.95)):
        p.setPen(pen(accent, alpha * (1 - t), width * cam.stroke))
        p.drawPath(ring)


def paint_chip(p: QPainter, cam: Camera, at, temp: float | None, accent) -> None:
    k, (x, y) = cam.stroke, at
    color = chip_color(accent, temp)
    warm = max(0.0, min(1.0, ((temp or 30) - 35) / 55))
    glow_at(p, cam(x, y, THICK + 0.3), (50 + 70 * warm) * k, (31 + 42 * warm) * k, color,
           0.30 + 0.45 * warm)
    for r, z, alpha, full in ((2.9, 0.05, 0.55, 0.10), (2.35, 0.35, 0.95, 0.24),
                              (1.45, 0.55, 1.0, 0.85)):
        layer = flat(cam, x - r, y - r, x + r, y + r, 0.45, THICK + z)
        fill(p, layer, col(color, full * (0.55 + 0.45 * warm)))
        line(p, layer, color.lighter(118), alpha, 1.2 * k, 0.16 * warm)
    core = flat(cam, x - 1, y - 1, x + 1, y + 1, 0.3, THICK + 0.55)
    fill(p, core, col(mix(color, "#ffe0b0", 0.25 + 0.45 * warm), 0.5 + 0.5 * warm))
    rise = heat(temp)
    if rise:
        _paint_heat(p, cam, x, y, rise, color)


def _paint_heat(p: QPainter, cam: Camera, x: float, y: float, rise: float, color) -> None:
    """Hot air: waves that fade on their way up."""
    waves, steps = QPainterPath(), 14
    for i in range(9):
        high = rise * (1 - 0.25 * abs(i - 4) / 4)
        for j in range(steps + 1):
            z = high * j / steps
            swing = (0.35 + 0.055 * z) * math.sin(z * 0.55 + i * 0.30)
            point = cam(x - 1.8 + i * 0.45 + swing + z * 0.16, y + 1.2, THICK + 0.8 + z)
            if j:
                waves.lineTo(point)
            else:
                waves.moveTo(point)
    low, top = cam(x, y + 1.2, THICK + 0.8), cam(x, y + 1.2, THICK + 0.8 + rise)
    fade = QLinearGradient(QPointF(low.x(), low.y()), QPointF(low.x(), top.y()))
    for at, alpha in ((0, 0.95), (0.35, 0.70), (0.75, 0.25), (1, 0)):
        fade.setColorAt(at, col(color, alpha))
    stroke = QPen(QBrush(fade), 1.5 * cam.stroke)
    stroke.setCapStyle(Qt.RoundCap)
    p.setBrush(Qt.NoBrush)
    p.setPen(stroke)
    p.drawPath(waves)


def _arc(p: QPainter, ring: Ring, k: float, start: float, span: float, pen_: QPen) -> None:
    """Part of a circle k times as large as the ring; angles in degrees, counter-clockwise."""
    rx, ry = ring.radius * k, ring.radius * ring.flat * k
    p.setBrush(Qt.NoBrush)
    p.setPen(pen_)
    p.drawArc(QRectF(ring.x - rx, ring.y - ry, 2 * rx, 2 * ry), round(start * 16),
              round(span * 16))


def _spokes(ring: Ring, angles, inner: float, outer: float) -> QPainterPath:
    path = QPainterPath()
    for a in map(math.radians, angles):
        x, y = ring.radius * math.cos(a), ring.radius * ring.flat * math.sin(a)
        path.moveTo(ring.x + x * inner, ring.y - y * inner)
        path.lineTo(ring.x + x * outer, ring.y - y * outer)
    return path


def paint_dial(p: QPainter, ring: Ring, mirrored: bool = False) -> None:
    """The part of a gauge that never changes. mirrored: its outer marks are on the right."""
    u, r, middle = ring.radius / 56, ring.radius, 0 if mirrored else 180
    p.setPen(Qt.NoPen)
    p.setBrush(col("#070c12", 0.72))
    p.drawEllipse(QPointF(ring.x, ring.y), r * 1.12, r * ring.flat * 1.12)
    _arc(p, ring, 1.13, 0, 360, pen("#6e8492", 0.55, 1.3 * u))
    _arc(p, ring, 1, 0, 360, pen("#7f93a0", 0.30, 6.4 * u))
    for start, span, k, width, alpha in ((100, 60, 1.42, 1.1, 0.55), (170, 62, 1.42, 1.1, 0.55),
                                         (112, 22, 1.34, 6, 0.32), (232, 26, 1.34, 6, 0.32),
                                         (-62, 40, 1.36, 1.0, 0.40)):
        _arc(p, ring, k, 180 - start - span if mirrored else start, span,
             pen("#8fa5b3", alpha, width * u, Qt.FlatCap))
    p.setPen(pen("#8ca0ad", 0.45, 0.9 * u))
    p.drawPath(_spokes(ring, (a for a in range(0, 360, 6) if a % 30), 0.80, 0.86))
    p.drawPath(_spokes(ring, range(0, 360, 30), 0.76, 0.86))
    p.drawPath(_spokes(ring, range(middle - 30, middle + 31, 6), 1.22, 1.29))
    p.setPen(pen("#8fa5b3", 0.60, 1.1 * u))
    p.drawPath(_spokes(ring, (45, 135, 225, 315), 1.13, 1.44))
    cross = pen("#8fa5b3", 0.55, u, Qt.FlatCap)
    cross.setStyle(Qt.DashLine)
    p.setPen(cross)
    p.drawPath(_spokes(ring, (90, 270), 1.15, 1.62))
    p.drawPath(_spokes(ring, (middle,), 1.45, 1.75))


def paint_reading(p: QPainter, ring: Ring, label: str, reading: Reading, color) -> None:
    """The part that changes: light that fills the ring clockwise from the top, and the text."""
    x, y, r = ring.x, ring.y, ring.radius
    u, lying = r / 56, ring.flat < 1
    if reading.part:
        span = -360 * reading.part
        for width, alpha in ((17, 0.07), (12, 0.12), (6.4, 1.0)):
            _arc(p, ring, 1, 90, span, pen(color, alpha, width * u, Qt.FlatCap))
        _arc(p, ring, 1, 90, span, pen(QColor(color).lighter(125), 0.55, 1.6 * u, Qt.FlatCap))
    write(p, x - r, y - r * (0.41 if lying else 0.50), 2 * r, r * 0.40, label,
          theme.fitted(label, r * 0.30, 420, r * 1.36), theme.TEXT)
    write(p, x - r, y - r * (0.09 if lying else 0.16), 2 * r, r * 0.62, reading.text,
          theme.font(r * (0.48 if lying else 0.58), 650), color)


def leader(p: QPainter, points: list[QPointF], color, k: float) -> None:
    """The line between a ring and what it measures, with a dot at both ends."""
    path = QPainterPath(points[0])
    for point in points[1:]:
        path.lineTo(point)
    line(p, path, color, 0.95, 1.5 * k, 0.16)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    p.drawEllipse(points[0], 3.4 * k, 3.4 * k)
    p.drawEllipse(points[-1], 3.0 * k, 3.0 * k)


def _rim(ring: Ring, towards: QPointF, k: float = 1.15) -> QPointF:
    """The point on a ring's edge that faces another point."""
    a = math.atan2((ring.y - towards.y()) / ring.flat, towards.x() - ring.x)
    return QPointF(ring.x + ring.radius * k * math.cos(a),
                   ring.y - ring.radius * ring.flat * k * math.sin(a))


# ---- the widget ----------------------------------------------------------------------------

class Hologram(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(300, 170)
        self.texts: dict[str, str] = {}
        self._readings = readings({})
        self._temps: dict[str, float | None] = {}
        self._power: tuple[float | None, float | None] = (None, None)     # draw and limit
        self._plugged_in: bool | None = None
        self._mode: str | None = None
        self._light, self._hz = 0.0, ""
        self._shown = None                             # what the picture shows now
        self._layers: dict[str, tuple] = {}            # floor, laptop, dials: drawn once per size
        self._accent = self._from = QColor(theme.accent_of(None))
        self._wave: float | None = None
        self._motion = QVariantAnimation(self)
        self._motion.setDuration(450)
        self._motion.setStartValue(0.0)
        self._motion.setEndValue(1.0)
        self._motion.setEasingCurve(QEasingCurve.OutCubic)
        self._motion.valueChanged.connect(self._step)
        self._motion.finished.connect(self._rest)

    # ---- state -----------------------------------------------------------------

    @Slot(dict)
    def update_state(self, st: dict) -> None:
        s = st.get("sensors") or {}
        nv = s.get("nvidia") or {}
        backlight = (st.get("devices") or {}).get("keyboard_backlight") or {}
        level, most = number(backlight.get("level")), number(backlight.get("max"))
        hz = number((st.get("display") or {}).get("hz"))
        new = (st.get("mode_name"), readings(st),
               min(1.0, level / most) if level and most else 0.0, f"{hz:.0f} Hz" if hz else "",
               number(nv.get("power.limit")), (st.get("battery") or {}).get("on_ac"))
        if new == self._shown:
            return
        first, self._shown = self._shown is None, new
        mode, self._readings, self._light, self._hz, limit, self._plugged_in = new
        self._temps = {key: number(s.get(f"{key}_temp_c")) or None for key in CHIPS}
        self._power = number(nv.get("power.draw")), limit
        self.texts = {key: r.text for key, r in self._readings.items()}
        self.setAccessibleName(", ".join(f"{LABELS[key]} {text}"
                                         for key, text in self.texts.items()))
        if mode != self._mode:
            self._mode, self._from = mode, QColor(self._accent)
            self._accent = QColor(theme.accent_of(mode))
            if not first and self.isVisible() and theme.animations_on():
                self._wave = 0.0
                self._motion.start()
        self.update()

    def moving(self) -> bool:
        return self._wave is not None

    def _step(self, t: float) -> None:
        self._wave = t
        self.update()

    def _rest(self) -> None:
        self._wave = None
        self.update()

    def hideEvent(self, e):  # noqa: N802
        self._motion.stop()
        self._wave = None
        super().hideEvent(e)

    # ---- drawing ---------------------------------------------------------------

    def paintEvent(self, _e):  # noqa: N802
        p = QPainter(self)
        self.draw(p)
        p.end()

    def _layer(self, name: str, key, paint) -> QPixmap:
        ratio = self.devicePixelRatioF()
        key = (self.size(), ratio, key)
        if name not in self._layers or self._layers[name][0] != key:
            pixmap = QPixmap(self.size() * ratio)
            pixmap.setDevicePixelRatio(ratio)
            pixmap.fill(Qt.transparent)
            p = QPainter(pixmap)
            p.setRenderHint(QPainter.Antialiasing)
            paint(p)
            p.end()
            self._layers[name] = (key, pixmap)
        return self._layers[name][1]

    def draw(self, p: QPainter) -> None:
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        w = self.width()
        cam, rings = place(w, self.height())
        moving = self._wave is not None
        accent = mix(self._from, self._accent, self._wave) if moving else self._accent
        p.drawPixmap(0, 0, self._layer("floor", None, lambda q: paint_floor(q, cam, w)))
        if moving:
            paint_wave(p, cam, accent, self._wave)
        paint_traces(p, cam, accent)
        p.drawPixmap(0, 0, self._layer("laptop", (self._light, self._hz), lambda q: paint_laptop(
            q, cam, self._light, self._hz)))
        for key, at in CHIPS.items():
            paint_chip(p, cam, at, self._temps.get(key), accent)
        self._paint_leaders(p, cam, rings, accent)
        p.drawPixmap(0, 0, self._layer("dials", tuple(self._readings), lambda q: [
            paint_dial(q, rings[key], mirrored=key in ("gpu", "battery"))
            for key in self._readings]))
        for key, reading in self._readings.items():
            paint_reading(p, rings[key], LABELS[key], reading,
                          GLASS if key == "battery" else accent)

    def _paint_leaders(self, p: QPainter, cam: Camera, rings: dict[str, Ring], accent) -> None:
        k = cam.stroke
        for key, side, bend, (dx, dy) in (("cpu", 1, 0.38, (-0.6, 2.2)),
                                          ("gpu", -1, 0.34, (1.4, 2.0))):
            ring, (x, y) = rings[key], CHIPS[key]
            start = QPointF(ring.x + side * ring.radius * 1.13, ring.y)
            end = cam(x + dx, y + dy, THICK + 0.4)
            knee = QPointF(start.x() + (end.x() - start.x()) * bend, start.y())
            leader(p, [start, knee, end], accent, k)
        end = cam(14.5, 5.2, THICK)
        leader(p, [_rim(rings["gpu_w"], end, 1.24), end], accent, k)
        if "battery" in self._readings:
            end = cam(WIDE, 3.0, 1.0)
            leader(p, [_rim(rings["battery"], end), end], STEEL, k)

    # ---- tips --------------------------------------------------------------------

    def tip_at(self, pos: QPointF) -> str:
        _cam, rings = place(self.width(), self.height())
        for key, r in rings.items():
            inside = math.hypot(pos.x() - r.x, (pos.y() - r.y) / r.flat) <= r.radius * 1.13
            if inside and key in self._readings:
                return self._tip(key)
        return ("Live picture of your laptop. The readings are real; where the two chips sit is "
                "only a sketch.")

    def _tip(self, key: str) -> str:
        if key in CHIPS:
            t = self._temps.get(key)
            return (f"{LABELS[key]} temperature: {t:.0f} °C" if t
                    else f"{LABELS[key]} temperature: no reading")
        if key == "battery":
            state = {True: ", plugged in", False: ", on battery"}.get(self._plugged_in, "")
            return f"Battery: {self.texts[key]}{state}"
        draw, limit = self._power
        if draw is None:
            return "GPU power: no reading, the graphics card is idle"
        return f"GPU power: {draw:.0f} W" + (f" of at most {limit:.0f} W" if limit else "")

    def event(self, e):
        if e.type() == QEvent.ToolTip:
            QToolTip.showText(e.globalPos(), self.tip_at(QPointF(e.pos())), self)
            return True
        return super().event(e)
