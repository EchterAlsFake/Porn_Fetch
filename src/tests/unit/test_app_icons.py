"""Check shipped icon artwork and native containers without platform build tools."""

import json
import math
import struct
import unittest

from PySide6.QtGui import QColor, QImage, QImageReader, QPainter, qGray

from scripts.generate_app_icons import GRAPHICS, alpha_bounds


class AppIconTests(unittest.TestCase):
    def test_mobile_and_splash_pngs_keep_their_padding(self):
        for name in ("logo.png", "logo_square.png"):
            image = QImage(str(GRAPHICS / name))
            self.assertEqual(image.width(), image.height())
            x, y, width, height = alpha_bounds(image)
            self.assertGreaterEqual(max(width, height) / image.width(), 0.9)
            self.assertLessEqual(max(width, height) / image.width(), 0.94)
            self.assertLessEqual(abs(y - (image.height() - height) / 2), 1)
            self.assertLessEqual(abs(x - (image.width() - width) / 2), 1)

    def assert_desktop_framing(self, image):
        size = image.width()
        self.assertEqual(image.height(), size)
        x, y, width, height = alpha_bounds(image)
        self.assertLessEqual(abs(x - (size - width) / 2), 1)
        self.assertLessEqual(abs(y - (size - height) / 2), 1)
        # Fractional margins leave partially transparent pixels on the edges.
        self.assertAlmostEqual(height, size * (0.98 if size <= 48 else 0.96), delta=2)
        rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
        alpha = bytes(rgba.constBits())[3::4]
        coverage = sum(alpha) / (255 * size * size)
        self.assertAlmostEqual(coverage, 0.71 if size <= 48 else 0.685, delta=0.02)

    def test_desktop_png_and_native_frames(self):
        desktop = QImage(str(GRAPHICS / "logo_transparent.png"))
        self.assertEqual(desktop.width(), 1024)
        self.assert_desktop_framing(desktop)
        for suffix, sizes in (
            ("ico", {16, 20, 24, 30, 32, 36, 40, 48, 60, 64, 72, 96, 128, 256}),
            ("icns", {16, 32, 64, 128, 256, 512, 1024}),
        ):
            reader = QImageReader(str(GRAPHICS / f"logo_transparent.{suffix}"))
            self.assertTrue(reader.canRead())
            decoded = set()
            for index in range(reader.imageCount()):
                self.assertTrue(reader.jumpToImage(index))
                image = reader.read()
                self.assertFalse(image.isNull(), reader.errorString())
                with self.subTest(format=suffix, size=image.width()):
                    self.assert_desktop_framing(image)
                decoded.add(image.width())
            self.assertEqual(decoded, sizes)

    def test_ico_directory_matches_encoded_images(self):
        # A directory claiming 256px with a 512px PNG is not a valid ICO frame.
        ico = (GRAPHICS / "logo_transparent.ico").read_bytes()
        count = struct.unpack_from("<H", ico, 4)[0]
        for index in range(count):
            width, height, _, _, _, _, length, offset = struct.unpack_from("<BBBBHHII", ico, 6 + 16 * index)
            frame = QImage.fromData(ico[offset:offset + length])
            self.assertEqual(frame.size().toTuple(), (width or 256, height or 256))

    def test_small_icons_remain_visible_on_dark_and_light_backgrounds(self):
        reader = QImageReader(str(GRAPHICS / "logo_transparent.ico"))
        self.assertTrue(reader.canRead())
        for index in range(reader.imageCount()):
            self.assertTrue(reader.jumpToImage(index))
            frame = reader.read()
            size = frame.width()
            if size > 48:
                continue
            for gray in (32, 245):
                with self.subTest(size=size, background=gray):
                    image = QImage(size, size, QImage.Format.Format_RGB32)
                    image.fill(QColor(gray, gray, gray))
                    painter = QPainter(image)
                    painter.drawImage(0, 0, frame)
                    painter.end()
                    # Ignore faint edges. The old navy outline left less than
                    # half of a dark taskbar slot visibly distinct.
                    visible = sum(abs(qGray(image.pixel(x, y)) - gray) > 32
                                  for y in range(size) for x in range(size))
                    self.assertGreater(visible, size * size * 0.55)

    def test_android_foreground_fits_launcher_safe_circle(self):
        image = QImage(str(GRAPHICS / "icon_foreground.png")).convertToFormat(QImage.Format.Format_RGBA8888)
        alpha = bytes(image.constBits())[3::4]
        radius = max(math.hypot(x + 0.5 - image.width() / 2, y + 0.5 - image.height() / 2)
                     for y in range(image.height()) for x in range(image.width()) if alpha[y * image.width() + x])
        self.assertLessEqual(radius, image.width() * 33 / 108)
        self.assertGreater(radius, image.width() * 30 / 108)

    def test_ios_catalog_references_an_opaque_high_resolution_icon(self):
        icons = GRAPHICS / "ios/Assets.xcassets/AppIcon.appiconset"
        catalog = json.loads((icons / "Contents.json").read_text())
        image = QImage(str(icons / catalog["images"][0]["filename"]))
        self.assertEqual(image.size().toTuple(), (1024, 1024))
        self.assertFalse(image.hasAlphaChannel())


if __name__ == "__main__":
    unittest.main()
