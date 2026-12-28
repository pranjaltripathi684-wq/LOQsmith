# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Logos of games and launchers: which picture is taken, and how it stands on its tile."""
import os
import struct
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import test_devices as td  # noqa: E402  (finds the package)
from test_look import contrast  # noqa: E402

try:
    from PySide6.QtCore import QBuffer, QIODevice, Qt
    from PySide6.QtGui import QBitmap, QColor, QIcon, QImage, QPainter, QPen, QPixmap, QRegion
    from PySide6.QtWidgets import QApplication
    from loqsmith.gui import logos
except ImportError:  # pragma: no cover
    QApplication = None

RED, GREEN = "#d03040", "#20a060"
SIDE, ROOM = 136, 100


def picture(width, height, box=None, color=RED):
    """See-through, but for this box."""
    image = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    p = QPainter(image)
    p.fillRect(*(box or (0, 0, width, height)), QColor(color))
    p.end()
    return image


def ico(*pictures) -> bytes:
    """A Windows icon file with several sizes in it."""
    parts = []
    for image in pictures:
        buffer = QBuffer()
        buffer.open(QIODevice.WriteOnly)
        image.save(buffer, "PNG")
        parts.append(bytes(buffer.data().data()))
    head, at = struct.pack("<HHH", 0, 1, len(parts)), 6 + 16 * len(parts)
    for image, part in zip(pictures, parts):
        head += struct.pack("<BBBBHHII", image.width() % 256, image.height() % 256, 0, 0, 1, 32,
                            len(part), at)
        at += len(part)
    return head + b"".join(parts)


class FakeIcons:
    """Windows, when it is asked for the icon of a program."""

    def __init__(self, image):
        self.image, self.asked = image, []

    def icon(self, info):
        self.asked.append(info.fileName())
        return QIcon(QPixmap.fromImage(self.image))


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class TestLogos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.logos = logos.Logos()

    def put(self, name, image) -> str:
        path = self.folder / name
        if isinstance(image, bytes):
            path.write_bytes(image)
        else:
            self.assertTrue(image.save(str(path)))
        return str(path)

    def tile(self, image, ratio=1.0, kind="png"):
        name = f"{len(os.listdir(self.folder))}.{kind}"            # each logo is read only once
        return self.logos.get(self.put(name, image), SIDE, ROOM, ratio)

    @staticmethod
    def seen(tile) -> tuple:
        """Where something can be seen on the tile: x, y, width, height."""
        mask = tile.toImage().createAlphaMask()
        return QRegion(QBitmap.fromImage(mask)).boundingRect().getRect()

    def test_a_small_icon_in_the_corner_of_a_large_picture(self):
        """VALORANT.exe has 56 x 56 pixels in the corner of 256 x 256. They are moved to the
        middle and made a little larger, but not so large that they look blurred."""
        icon = picture(256, 256, (0, 0, 56, 56))
        for ratio, box in ((1.0, (26, 26, 84, 84)), (1.25, (43, 43, 84, 84))):
            tile = self.tile(icon, ratio)
            self.assertEqual((tile.width(), tile.devicePixelRatio()), (round(SIDE * ratio), ratio))
            self.assertEqual(self.seen(tile), box)

    def test_logos_take_the_room_there_is(self):
        self.assertEqual(self.seen(self.tile(picture(900, 900, (100, 200, 700, 700)))),
                         (18, 18, 100, 100))
        x, y, width, height = self.seen(self.tile(picture(800, 300, (10, 50, 780, 195))))
        self.assertEqual((x, width), (9, 118))                         # a wide one gets more
        self.assertAlmostEqual(height, 118 * 195 / 780, delta=1)
        self.assertAlmostEqual(y + height / 2, SIDE / 2, delta=1)

    def test_a_picture_without_an_empty_edge_fills_the_tile(self):
        cover = picture(400, 600)
        p = QPainter(cover)
        p.fillRect(0, 0, 400, 95, QColor(GREEN))                       # more than the square
        p.end()
        for ratio in (1.0, 1.25):
            tile = self.tile(cover, ratio).toImage()
            last = tile.width() - 1
            for x, y in ((last // 2, 1), (last // 2, last - 1), (1, last // 2),
                         (last - 1, last // 2), (last // 2, last // 2)):
                self.assertEqual(tile.pixelColor(x, y).name(), RED, (ratio, x, y))
            for x, y in ((0, 0), (last, 0), (0, last), (last, last)):
                self.assertEqual(tile.pixelColor(x, y).alpha(), 0)     # round corners

    def test_a_wide_picture_is_not_cut(self):
        header = picture(460, 215)
        p = QPainter(header)
        p.fillRect(0, 0, 30, 215, QColor(GREEN))
        p.fillRect(430, 0, 30, 215, QColor(GREEN))
        p.end()
        tile = self.tile(header)
        x, y, width, height = self.seen(tile)
        middle = tile.toImage().pixelColor
        self.assertEqual([middle(at, SIDE // 2).name() for at in (x + 2, SIDE // 2, x + width - 3)],
                         [GREEN, RED, GREEN])

    def test_dark_letters_can_be_read(self):
        """Steam draws a logo above the game's own picture, so its letters can be nearly black,
        like those of Counter-Strike 2. Such a logo gets a plate on which both dark and white
        letters can be seen; every other one stays on the glass of its tile."""
        dark, white = "#1c1c2c", "#ffffff"
        logo = picture(640, 160, (0, 0, 460, 160), dark)
        p = QPainter(logo)
        p.fillRect(480, 0, 160, 160, QColor(white))
        p.end()
        for ratio in (1.0, 1.25):
            tile = self.tile(logo, ratio).toImage()
            self.assertEqual(tile.pixelColor(0, 0).alpha(), 0)              # round corners
            for y in (0.1, 0.9):                                           # above and below it
                plate = tile.pixelColor(tile.width() // 2, round(tile.height() * y))
                self.assertEqual(plate.alpha(), 255)
                for letters in (dark, white):
                    self.assertGreater(contrast(plate, letters), 3, (y, letters))
        for color, lit in (("#101010", 255), ("#ffffff", 0), ("#ff4655", 0), ("#3a7bd5", 0)):
            tile = self.tile(picture(640, 160, (0, 0, 600, 160), color)).toImage()
            self.assertEqual(tile.pixelColor(SIDE // 2, 10).alpha(), lit, color)

    def test_a_logo_with_a_dark_ground_of_its_own(self):
        """VALORANT's is a dark square in a red frame, Steam's a white sign on a dark disc. Nothing
        of them is lost on the glass, so they need no plate, though most of them is dark."""
        framed = picture(256, 256, (30, 30, 196, 196), "#0f1923")
        p = QPainter(framed)
        p.setPen(QPen(QColor("#ff4655"), 16))
        p.drawRect(30, 30, 196, 196)
        p.end()
        disc = picture(256, 256, (0, 0, 1, 1), "#00000000")
        p = QPainter(disc)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#0b1a33"))
        p.drawEllipse(8, 8, 240, 240)
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(130, 40, 90, 90)
        p.drawEllipse(40, 150, 60, 60)
        p.end()
        for name, logo in (("framed", framed), ("disc", disc)):
            tile = self.tile(logo).toImage()
            self.assertEqual(tile.pixelColor(SIDE // 2, 5).alpha(), 0, name)
            self.assertGreater(tile.pixelColor(SIDE // 2, SIDE // 2).alpha(), 0, name)

    def test_the_largest_size_in_an_icon_file(self):
        file = ico(picture(16, 16), picture(256, 256, color=GREEN), picture(48, 48))
        tile = self.tile(file, kind="ico").toImage()
        self.assertEqual(tile.pixelColor(SIDE // 2, SIDE // 2).name(), GREEN)
        self.assertEqual(tile.pixelColor(2, SIDE // 2).name(), GREEN)       # it fills the tile

    def test_an_icon_file_with_endless_sizes(self):
        """A real one has about ten. Reading thousands would hold up the window."""
        for small, seen in ((logos.MAX_SIZES - 1, True), (logos.MAX_SIZES, False)):
            file = ico(*[picture(16, 16)] * small, picture(256, 256, color=GREEN))
            tile = self.tile(file, kind="ico").toImage()
            self.assertEqual(tile.pixelColor(2, SIDE // 2).name() == GREEN, seen, small)

    def test_when_there_is_none(self):
        for path in (None, "", str(self.folder / "gone.png"), str(self.folder / "gone.exe"),
                     self.put("broken.png", b"not a picture"), self.put("broken.ico", b"\0\0\1\0"),
                     self.put("huge.png", picture(logos.MAX_SIDE + 1, 8)),
                     self.put("empty.png", picture(64, 64, (0, 0, 0, 0)))):
            with self.subTest(path=path):
                self.assertTrue(self.logos.get(path, SIDE, ROOM, 1.0).isNull())

    def test_a_picture_that_the_launcher_replaced(self):
        """Read again only when somebody asks for it (“Rescan”)."""
        path = self.put("logo.png", b"half a pict")                 # read while it was written
        self.assertTrue(self.logos.get(path, SIDE, ROOM, 1.0).isNull())
        self.put("logo.png", picture(64, 64))
        self.assertTrue(self.logos.get(path, SIDE, ROOM, 1.0).isNull())
        self.logos.forget()
        self.assertFalse(self.logos.get(path, SIDE, ROOM, 1.0).isNull())

    def test_a_program_s_icon_comes_a_moment_later(self):
        """Windows takes up to half a second for one. The window must not wait for them all."""
        windows = self.logos._icons = FakeIcons(picture(64, 64, (0, 0, 60, 60)))
        paths = [self.put(name, b"MZ") for name in ("a.exe", "b.EXE")]
        arrived = []
        self.logos.arrived.connect(lambda: arrived.append(len(windows.asked)))
        for _ in range(2):                                         # asked for at every drawing
            self.assertEqual([self.logos.get(p, SIDE, ROOM, 1.0) for p in paths], [None, None])
        self.assertEqual(windows.asked, [])
        self.assertTrue(td.wait_for(self.app, lambda: len(arrived) == 2))
        self.assertEqual((windows.asked, arrived), (["a.exe", "b.EXE"], [1, 2]))
        for path in paths:
            self.assertEqual(self.seen(self.logos.get(path, SIDE, ROOM, 1.0)), (23, 23, 90, 90))
        self.logos.get(paths[0], 30, 30, 1.0)                      # the same one in another size
        self.assertTrue(td.wait_for(self.app, lambda: len(arrived) == 3))
        self.assertFalse(self.logos.get(paths[0], 30, 30, 1.0).isNull())


if __name__ == "__main__":
    unittest.main()
