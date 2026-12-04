"""Tests for the low health warning window rendering and the overlay's real-time alert timing."""
import unittest
from unittest import mock

from korribrr import overlay
from korribrr.alert_window import AlertWindow, alert_position


class FakeWindow:
    def __init__(self):
        self.failed = False
        self.shown = []
        self.hidden = 0

    def show(self, client, alpha):
        self.shown.append(alpha)
        return True

    def hide(self):
        self.hidden += 1


def make_overlay():
    instance = overlay.Overlay()
    instance._alert_window = FakeWindow()
    return instance


ACTIVE = overlay.OverlayState(active=True)
RECT = (0, 0, 1920, 1080)


class OverlayAlertTimingTests(unittest.TestCase):
    def step(self, instance, now, state=ACTIVE, commands=(), foreground=True):
        with mock.patch('korribrr.overlay.time.monotonic', return_value=now), \
                mock.patch('korribrr.overlay.game_is_foreground', return_value=foreground):
            instance._step_alert(RECT, state, list(commands))

    def test_shows_and_fades_with_real_time(self):
        instance = make_overlay()
        self.step(instance, 100.0, commands=[('start', 2.0)])
        self.step(instance, 101.0)
        self.step(instance, 101.9)
        shown = instance._alert_window.shown
        self.assertEqual(len(shown), 3)
        self.assertEqual(shown[0], 1.0)
        self.assertEqual(shown[1], 1.0)
        self.assertLess(shown[2], 0.2)

    def test_expires_after_the_configured_duration(self):
        instance = make_overlay()
        self.step(instance, 100.0, commands=[('start', 2.0)])
        self.step(instance, 102.0)
        self.assertIsNone(instance._alert_started)
        self.assertEqual(len(instance._alert_window.shown), 1)
        self.assertGreaterEqual(instance._alert_window.hidden, 1)
        self.step(instance, 103.0)
        self.assertEqual(len(instance._alert_window.shown), 1)

    def test_duration_is_taken_from_the_request(self):
        instance = make_overlay()
        self.step(instance, 50.0, commands=[('start', 0.5)])
        self.step(instance, 50.6)
        self.assertEqual(len(instance._alert_window.shown), 1)

    def test_hidden_while_inactive_but_the_clock_keeps_running(self):
        instance = make_overlay()
        self.step(instance, 100.0, commands=[('start', 2.0)])
        self.step(instance, 100.5, state=overlay.OverlayState(active=False))
        self.assertEqual(len(instance._alert_window.shown), 1)
        self.assertIsNotNone(instance._alert_started)
        self.step(instance, 101.0)
        self.assertEqual(len(instance._alert_window.shown), 2)
        self.step(instance, 102.5, state=overlay.OverlayState(active=False))
        self.step(instance, 102.6)
        self.assertEqual(len(instance._alert_window.shown), 2)

    def test_hidden_when_the_game_is_not_focused(self):
        instance = make_overlay()
        self.step(instance, 100.0, commands=[('start', 2.0)], foreground=False)
        self.assertEqual(instance._alert_window.shown, [])

    def test_clear_removes_the_warning_immediately(self):
        instance = make_overlay()
        self.step(instance, 100.0, commands=[('start', 2.0)])
        self.step(instance, 100.2, commands=[('clear',)])
        self.assertIsNone(instance._alert_started)
        self.assertEqual(len(instance._alert_window.shown), 1)

    def test_a_new_alert_restarts_the_timer(self):
        instance = make_overlay()
        self.step(instance, 100.0, commands=[('start', 2.0)])
        self.step(instance, 101.5, commands=[('start', 2.0)])
        self.step(instance, 103.0)
        self.assertEqual(len(instance._alert_window.shown), 3)

    def test_independent_of_the_panel_toggle(self):
        instance = make_overlay()
        instance._enabled = False
        self.step(instance, 100.0, commands=[('start', 2.0)])
        self.assertEqual(len(instance._alert_window.shown), 1)

    def test_failed_window_is_ignored(self):
        instance = make_overlay()
        instance._alert_window.failed = True
        self.step(instance, 100.0, commands=[('start', 2.0)])
        self.assertEqual(instance._alert_window.shown, [])

    def test_no_window_is_ignored(self):
        instance = overlay.Overlay()
        self.step(instance, 100.0, commands=[('start', 2.0)])


class OverlayAlertApiTests(unittest.TestCase):
    def test_alert_and_clear_queue_in_order(self):
        instance = overlay.Overlay()
        instance.alert(2.0)
        instance.clear_alert()
        instance.alert(1.0)
        self.assertEqual(instance._alert_cmds, [('start', 2.0), ('clear',), ('start', 1.0)])

    def test_null_overlay_ignores_alerts(self):
        null = overlay.NullOverlay()
        null.alert(2.0)
        null.clear_alert()


class AlertPositionTests(unittest.TestCase):
    def test_horizontally_centered_near_the_top(self):
        left, top = alert_position((0, 0, 1920, 1080), 400, 200, 100)
        self.assertEqual(left, 760)
        self.assertEqual(top, 0)

    def test_follows_the_game_window(self):
        left, top = alert_position((300, 200, 1000, 800), 400, 200, 20)
        self.assertEqual(left, 600)
        self.assertEqual(top, 200 + int(800 * 0.07) - 20)


class RenderTests(unittest.TestCase):
    def setUp(self):
        try:
            import PIL  # noqa: F401
        except ImportError:
            self.skipTest('Pillow not installed')
        self.window = AlertWindow(overlay.FONT_PATH, overlay.GLOW_PATH)

    def test_bitmap_matches_its_size(self):
        width, height, margin_y, data = self.window._render(1080)
        self.assertEqual(len(data), width * height * 4)
        self.assertGreater(margin_y, 0)

    def test_it_has_visible_pixels_and_effectively_transparent_corners(self):
        width, height, _, data = self.window._render(1080)
        alpha = data[3::4]
        self.assertGreater(max(alpha), 200)
        for corner in (alpha[0], alpha[width - 1], alpha[-width], alpha[-1]):
            self.assertLessEqual(corner, 8)

    def test_stays_well_inside_the_game_window(self):
        width, height, _, _ = self.window._render(1080)
        self.assertLess(width, 1920 * 0.5)
        self.assertLess(height, 1080 * 0.4)

    def test_scales_with_the_game_window_height(self):
        small = self.window._render(540)
        large = self.window._render(1080)
        self.assertLess(small[0], large[0])
        self.assertLess(small[1], large[1])

    def test_works_without_the_glow_image(self):
        window = AlertWindow(overlay.FONT_PATH, 'missing-glow.png')
        width, height, _, data = window._render(720)
        self.assertEqual(len(data), width * height * 4)


if __name__ == '__main__':
    unittest.main()
