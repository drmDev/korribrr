"""Unit tests for the overlay's pure helpers and state contract (no Tk, no game)."""
import os
import unittest

from korribrr import overlay


class FormatTests(unittest.TestCase):
    def test_format_multiplier(self):
        self.assertEqual(overlay.format_multiplier(1.25), '1.25x')
        self.assertEqual(overlay.format_multiplier(2.0), '2.00x')
        self.assertEqual(overlay.format_multiplier(10.0), '10.00x')


class ScaleTests(unittest.TestCase):
    def test_reference_height(self):
        self.assertAlmostEqual(overlay._scale_for(1017), 1.0)

    def test_clamped(self):
        self.assertEqual(overlay._scale_for(100), overlay.MIN_SCALE)
        self.assertEqual(overlay._scale_for(5000), overlay.MAX_SCALE)


class FontTests(unittest.TestCase):
    def test_bundled_font_exists(self):
        self.assertTrue(os.path.isfile(overlay.FONT_PATH))

    def test_font_family(self):
        self.assertEqual(overlay.FONT, 'Metal Mania')

    def test_size_tables_match(self):
        self.assertEqual(set(overlay.FONT_SIZES), set(overlay.FONT_MIN))


class FrameTests(unittest.TestCase):
    def test_frame_exists(self):
        self.assertTrue(os.path.isfile(overlay.FRAME_PATH))

    def test_frame_size(self):
        try:
            from PIL import Image  # noqa: F401
        except ImportError:
            self.skipTest('Pillow not installed')
        self.assertEqual(overlay._frame_size(), (1086, 1448))


class PaletteTests(unittest.TestCase):
    def test_every_gem_has_a_color(self):
        self.assertEqual(set(overlay.GEM_COLORS), set(overlay.GEM_ORDER))

    def test_width_capped(self):
        self.assertEqual(overlay._panel_width(1000, 20, 1920), 480)
        self.assertEqual(overlay._panel_width(100, 20, 1920), 140)


class GeometryTests(unittest.TestCase):
    def test_default_position(self):
        x, y = overlay._panel_geometry(1920, 1080, 300, 200)
        self.assertEqual(x, 288)
        self.assertEqual(y, 432)

    def test_narrow_window(self):
        x, y = overlay._panel_geometry(800, 600, 300, 200)
        self.assertEqual(x, 120)
        self.assertEqual(y, 240)

    def test_custom_position(self):
        x, y = overlay._panel_geometry(1000, 1000, 100, 100, 0.1, 0.2)
        self.assertEqual(x, 100)
        self.assertEqual(y, 200)


class StateTests(unittest.TestCase):
    def test_equality(self):
        a = overlay.OverlayState(active=True, speed=1.25, stage=3, gems=(('gem_damage', 1.5),))
        b = overlay.OverlayState(active=True, speed=1.25, stage=3, gems=(('gem_damage', 1.5),))
        self.assertEqual(a, b)

    def test_change_detected(self):
        a = overlay.OverlayState(active=True, speed=1.25)
        b = overlay.OverlayState(active=True, speed=1.5)
        self.assertNotEqual(a, b)

    def test_frozen(self):
        state = overlay.OverlayState()
        with self.assertRaises(Exception):
            state.speed = 2.0


class NullOverlayTests(unittest.TestCase):
    def test_noop(self):
        null = overlay.NullOverlay()
        null.start()
        null.publish(overlay.OverlayState(active=True))
        null.stop()


if __name__ == '__main__':
    unittest.main()
