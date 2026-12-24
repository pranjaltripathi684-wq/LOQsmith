# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""The Device page's picture: the see-through laptop with everything lit up that is on.

Its keys glow with the real keyboard light, what is locked carries a lock, the screen shows
its refresh rate, and the battery inside is filled as far as it is charged. It uses the same
drawing as the Dashboard (hologram.py) and repaints only when one of these things changes.
"""
from PySide6.QtCore import QPointF, QRectF, Qt, Slot
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPainterPath, QPolygonF, QTransform
from PySide6.QtWidgets import QWidget

from . import icons, theme
from .hologram import (KEYS, KEYS_AT, THICK, TOUCHPAD, Camera, fill, flat, glow_at, leader, line,
                       number, paint_floor, paint_laptop, shape)
from .theme import GLASS, col

BATTERY = (2.2, 0.9, 33.8, 9.3)          # below the hands' rest, seen through it
INSIDE = 1.0                             # how high it lies in the laptop
CELLS = 4
STOP = 0.8                               # where conservation mode stops charging, about
WORDS = {"fn_lock": "Fn lock is on", "win_key_lock": "Windows key locked",
         "touchpad_lock": "Touchpad locked"}
LEFT = {"fn_lock": 0.10, "win_key_lock": 0.19, "touchpad_lock": 0.86, "battery": 0.95}


class DeviceView(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumSize(320, 240)
        self.words: dict[str, str] = {}
        self._shown = None
        self._mode, self._light, self._hz = None, 0.0, ""
        self._charge: float | None = None
        self._stops = False
        self._on: set[str] = set()

    @Slot(dict)
    def update_state(self, st: dict) -> None:
        dev = st.get("devices") or {}
        backlight = dev.get("keyboard_backlight") or {}
        level, most = number(backlight.get("level")), number(backlight.get("max"))
        hz = number((st.get("display") or {}).get("hz"))
        percent = number((st.get("battery") or {}).get("percent"))
        new = (st.get("mode_name"), min(1.0, level / most) if level and most else 0.0,
               f"{hz:.0f} Hz" if hz else "", percent, dev.get("battery_mode") == "conservation",
               tuple(k for k in WORDS if dev.get(k)))
        if new == self._shown:
            return
        self._shown = new
        self._mode, self._light, self._hz, percent, self._stops, on = new
        self._on, self.words = set(on), {k: WORDS[k] for k in on}
        self._charge = None if percent is None else min(1.0, percent / 100)
        if percent is not None:
            self.words["battery"] = f"Battery {percent:.0f}%" + (", stops at about 80%"
                                                                 if self._stops else "")
        glow = "off" if not self._light else "high" if self._light == 1 else "low"
        self.setAccessibleName(", ".join(filter(None, [
            f"Screen {self._hz}" if self._hz else "", f"Keyboard light {glow}",
            *self.words.values()])))
        self.update()

    # ---- places ------------------------------------------------------------------

    def _camera(self) -> Camera:
        w, h = self.width(), self.height()
        return Camera.framing(QRectF(w * 0.05, h * 0.02, w * 0.93, h * 0.90))

    def _font(self, words: str):
        return theme.fitted(words, 14, 500, self.width() * 0.46)

    def boxes(self) -> dict[str, QRectF]:
        """Where the words go: in the two corners the laptop leaves free."""
        out = {}
        for key, words in self.words.items():
            m = QFontMetricsF(self._font(words))
            y = min(self.height() * LEFT[key], self.height() - 12.0)
            out[key] = QRectF(8, y - 9, m.horizontalAdvance(words) + 4, 18)
        if "touchpad_lock" in out and "battery" in out:
            out["touchpad_lock"].moveBottom(min(out["touchpad_lock"].bottom(),
                                                out["battery"].top() - 4))
        if "fn_lock" in out and "win_key_lock" in out:
            out["win_key_lock"].moveTop(max(out["win_key_lock"].top(), out["fn_lock"].bottom() + 4))
        return out

    def leaders(self) -> dict[str, list[QPointF]]:
        """The line from each of the words to the part it is about: first to the right, past all
        words that would be in its way, then up or down."""
        cam, out = self._camera(), {}
        ends = {"touchpad_lock": cam(TOUCHPAD[0], TOUCHPAD[1] + 1.6, THICK),
                "battery": cam(BATTERY[0] + 16, BATTERY[1], INSIDE)}
        for key, name in (("fn_lock", "F1"), ("win_key_lock", "Win")):
            x0, y0, x1, y1 = KEYS[name]
            ends[key] = cam((x0 + x1) / 2, (y0 + y1) / 2, THICK)
        boxes = self.boxes()
        for key, box in boxes.items():
            start, end, slant = QPointF(box.right() + 6, box.center().y()), ends[key], 0.6
            edge = box.bottom() if end.y() > start.y() else box.top()
            for right, y in [(box.right() + 6, edge), *(
                    (b.right() + 16, b.center().y()) for b in boxes.values() if b is not box)]:
                if min(start.y(), end.y()) < y < max(start.y(), end.y()):
                    slant = min(slant, (end.x() - right) / abs(end.y() - y))
            knee = max(start.x(), end.x() - slant * abs(end.y() - start.y()))
            out[key] = [start, QPointF(knee, start.y()), end]
        return out

    # ---- drawing -----------------------------------------------------------------

    def paintEvent(self, _e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        cam, accent = self._camera(), QColor(theme.accent_of(self._mode))
        paint_floor(p, cam, self.width())
        if self._light:                                  # the keyboard light, also around it
            x, y, wide, deep = KEYS_AT
            glow_at(p, cam(x + wide / 2, y - deep / 2, THICK), 17 * cam.scale, 9 * cam.scale,
                    "#cfeeff", 0.50 * self._light)
        paint_laptop(p, cam, self._light * 1.6, self._hz)
        if self._charge is not None:
            self._paint_battery(p, cam)
        if "fn_lock" in self._on:
            self._paint_keys(p, cam, ["Fn", *(f"F{i}" for i in range(1, 13))], accent)
        if "win_key_lock" in self._on:
            self._paint_keys(p, cam, ["Win"], accent)
        if "touchpad_lock" in self._on:
            self._paint_touchpad(p, cam, accent)
        self._paint_words(p, cam, accent)
        p.end()

    def _paint_battery(self, p: QPainter, cam: Camera) -> None:
        left, front, right, back = BATTERY
        k, wide = cam.stroke, (right - left) / CELLS
        upto = left + (right - left) * self._charge
        for i in range(CELLS):
            a, b = left + i * wide + 0.25, left + (i + 1) * wide - 0.25
            cell = flat(cam, a, front, b, back, 0.5, INSIDE)
            fill(p, cell, col(GLASS, 0.05))
            line(p, cell, GLASS, 0.55, 0.9 * k)
            if upto > a:
                full = shape(cam, [(x, y, INSIDE) for x, y in (
                    (a + 0.3, front + 0.4), (min(b - 0.3, upto), front + 0.4),
                    (min(b - 0.3, upto), back - 0.4), (a + 0.3, back - 0.4))])
                fill(p, full, col(GLASS, 0.34))
        for x, color, alpha, width in ((upto, "#e6f8ff", 0.95, 1.8),
                                       (left + (right - left) * STOP, theme.WARN, 0.95, 1.6)):
            if x is upto or self._stops:
                line(p, shape(cam, [(x, front - 0.5, INSIDE), (x, back + 0.5, INSIDE)],
                              closed=False), color, alpha, width * k, 0.18)

    @staticmethod
    def _paint_keys(p: QPainter, cam: Camera, names: list[str], accent) -> None:
        keys = QPainterPath()
        for name in names:
            x0, y0, x1, y1 = KEYS[name]
            keys.addPath(shape(cam, [(x0, y0, THICK), (x1, y0, THICK), (x1, y1, THICK),
                                     (x0, y1, THICK)]))
        theme.glow(p, keys, accent, 7 * cam.stroke, 1)
        fill(p, keys, col(accent, 0.55))
        line(p, keys, QColor(accent).lighter(130), 1, 1.1 * cam.stroke)

    @staticmethod
    def _paint_touchpad(p: QPainter, cam: Camera, accent) -> None:
        x0, y0, x1, y1 = TOUCHPAD
        k, pad = cam.stroke, flat(cam, *TOUCHPAD, 0.5, THICK)
        stripes, step = QPainterPath(), 1.1
        for i in range(round((x1 - x0 + y1 - y0) / step)):
            a, b = x0 + i * step, x0 + i * step - (y1 - y0)      # from front to back, slanted
            lo, hi = max(b, x0), min(a, x1)
            stripes.moveTo(cam(hi, y0 + (a - hi), THICK))
            stripes.lineTo(cam(lo, y0 + (a - lo), THICK))
        fill(p, pad, col(theme.WELL, 0.75))
        line(p, stripes, accent, 0.42, k)
        line(p, pad, accent, 1, 1.3 * k, 0.20)
        # a lock that lies on the touchpad
        middle, half = ((x0 + x1) / 2, (y0 + y1) / 2), 2.2
        corners = [cam(middle[0] + dx * half, middle[1] + dy * half, THICK)
                   for dx, dy in ((-1, 1), (1, 1), (1, -1), (-1, -1))]
        lying = QTransform.quadToQuad(QPolygonF([QPointF(0, 0), QPointF(24, 0), QPointF(24, 24),
                                                 QPointF(0, 24)]), QPolygonF(corners))
        if lying is not None:
            p.save()
            p.setTransform(lying, True)
            fill(p, theme.rounded(QRectF(-3, -3, 30, 30), 5), col(theme.WELL, 0.9))
            icons.draw(p, "lock", QRectF(1, 1, 22, 22), QColor(accent).lighter(125), 2)
            p.restore()

    def _paint_words(self, p: QPainter, cam: Camera, accent) -> None:
        lines = self.leaders()
        for key, box in self.boxes().items():
            leader(p, lines[key], GLASS if key == "battery" else accent, cam.stroke)
            p.setFont(self._font(self.words[key]))
            p.setPen(QColor(theme.TEXT))
            p.drawText(box, Qt.AlignLeft | Qt.AlignVCenter | Qt.TextSingleLine, self.words[key])
