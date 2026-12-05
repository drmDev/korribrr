"""Unit tests for gobrr's pure logic (no game process needed)."""
import os
import tempfile
import unittest
from unittest import mock

import gobrr


class ParseSpeedTests(unittest.TestCase):
    def test_default(self):
        self.assertEqual(gobrr.parse_speed(['gobrr.py']), gobrr.DEFAULT_SPEED)

    def test_explicit(self):
        self.assertEqual(gobrr.parse_speed(['gobrr.py', '2']), 2.0)

    def test_too_many_arguments(self):
        with self.assertRaises(ValueError):
            gobrr.parse_speed(['gobrr.py', '2', '3'])

    def test_not_a_number(self):
        with self.assertRaises(ValueError):
            gobrr.parse_speed(['gobrr.py', 'fast'])

    def test_non_positive(self):
        for raw in ('0', '-1'):
            with self.assertRaises(ValueError):
                gobrr.parse_speed(['gobrr.py', raw])

    def test_non_finite(self):
        for raw in ('inf', 'nan'):
            with self.assertRaises(ValueError):
                gobrr.parse_speed(['gobrr.py', raw])


class ConfigTests(unittest.TestCase):
    def _load_text(self, text):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'gobrr.ini')
            with open(path, 'w', encoding='utf-8') as file:
                file.write(text)
            return gobrr.load_config(path)

    def test_missing_file_uses_defaults(self):
        config = gobrr.load_config(os.path.join(tempfile.gettempdir(), 'no-such-gobrr.ini'))
        self.assertEqual(config['default_speed'], gobrr.DEFAULT_SPEED)
        self.assertEqual(config['step'], gobrr.STEP)
        self.assertEqual(config['min_speed'], gobrr.MIN_SPEED)
        self.assertEqual(config['max_speed'], gobrr.MAX_SPEED)
        self.assertEqual(config['slow_speed'], gobrr.SLOW_SPEED)
        self.assertTrue(config['auto_slow'])
        self.assertEqual(config['player_speed_mult'], gobrr.PLAYER_SPEED_MULT)
        self.assertEqual(config['base_speed_stock'], gobrr.BASE_SPEED_STOCK)

    def test_overrides(self):
        config = self._load_text('[speed]\ndefault = 2\nstep = 0.5\n\n[movement]\nmultiplier = 2\n')
        self.assertEqual(config['default_speed'], 2.0)
        self.assertEqual(config['step'], 0.5)
        self.assertEqual(config['player_speed_mult'], 2.0)

    def test_invalid_value_uses_default(self):
        config = self._load_text('[speed]\ndefault = fast\n')
        self.assertEqual(config['default_speed'], gobrr.DEFAULT_SPEED)

    def test_low_health_alert_defaults(self):
        config = gobrr.load_config(os.path.join(tempfile.gettempdir(), 'no-such-gobrr.ini'))
        self.assertTrue(config['alert_enabled'])
        self.assertEqual(config['alert_threshold'], 0.5)
        self.assertEqual(config['alert_recovery'], 0.6)
        self.assertEqual(config['alert_duration'], 2.0)
        self.assertTrue(config['alert_sound'])
        self.assertIsNone(config['alert_warning'])

    def test_low_health_alert_overrides(self):
        config = self._load_text('[low_health_alert]\nenabled = false\nthreshold = 0.3\n'
                                 'recovery_threshold = 0.8\nduration = 3.5\nsound = false\n')
        self.assertFalse(config['alert_enabled'])
        self.assertEqual(config['alert_threshold'], 0.3)
        self.assertEqual(config['alert_recovery'], 0.8)
        self.assertEqual(config['alert_duration'], 3.5)
        self.assertFalse(config['alert_sound'])
        self.assertIsNone(config['alert_warning'])

    def test_low_health_alert_recovery_must_exceed_threshold(self):
        config = self._load_text('[low_health_alert]\nthreshold = 0.6\nrecovery_threshold = 0.5\n')
        self.assertEqual((config['alert_threshold'], config['alert_recovery']), (0.5, 0.6))
        self.assertIn('using defaults', config['alert_warning'])

    def test_low_health_alert_invalid_values_fall_back(self):
        config = self._load_text('[low_health_alert]\nthreshold = high\nduration = 0\n')
        self.assertEqual(config['alert_threshold'], 0.5)
        self.assertEqual(config['alert_duration'], 2.0)
        self.assertIsNotNone(config['alert_warning'])

    def test_overlay_defaults_off(self):
        config = gobrr.load_config(os.path.join(tempfile.gettempdir(), 'no-such-gobrr.ini'))
        self.assertFalse(config['overlay_enabled'])
        self.assertEqual(config['overlay_left'], 0.15)
        self.assertEqual(config['overlay_top'], 0.40)

    def test_overlay_enabled(self):
        config = self._load_text('[overlay]\nenabled = true\n')
        self.assertTrue(config['overlay_enabled'])


class SlowConditionTests(unittest.TestCase):
    def test_boss_flag(self):
        self.assertEqual(gobrr._slow_condition({'boss': True}), (True, 'boss'))

    def test_boss_state(self):
        self.assertEqual(gobrr._slow_condition({'state': 'boss'}), (True, 'boss'))

    def test_safe(self):
        self.assertEqual(gobrr._slow_condition({'hp': 50}), (False, 'safe'))

    def test_near_boss_segment_is_ignored(self):
        self.assertEqual(gobrr._slow_condition({'segment': 29}), (False, 'safe'))

    def test_disabled(self):
        with mock.patch.object(gobrr, 'AUTO_SLOW', False):
            self.assertEqual(gobrr._slow_condition({'boss': True}), (False, 'safe'))


class AutoSlowStepTests(unittest.TestCase):
    def test_on_saves_previous(self):
        self.assertEqual(gobrr._auto_slow_step(2.0, True, False, 2.0), (1.25, 2.0, True, 'on'))

    def test_off_restores_previous(self):
        self.assertEqual(gobrr._auto_slow_step(1.25, False, True, 2.0), (2.0, 2.0, False, 'off'))

    def test_adjust_updates_saved(self):
        self.assertEqual(gobrr._auto_slow_step(1.5, True, True, 2.0), (1.5, 1.5, True, 'adjust'))

    def test_no_change_while_slowed(self):
        self.assertEqual(gobrr._auto_slow_step(1.25, True, True, 2.0), (1.25, 2.0, True, None))

    def test_no_change_when_safe(self):
        self.assertEqual(gobrr._auto_slow_step(2.0, False, False, 2.0), (2.0, 2.0, False, None))


class SpeedControlTests(unittest.TestCase):
    def test_adjust_and_clamp(self):
        control = gobrr.SpeedControl(1.25)
        self.assertEqual(control.get(), 1.25)
        self.assertEqual(control.adjust(gobrr.STEP), 1.5)
        self.assertEqual(control.adjust(-100), gobrr.MIN_SPEED)
        self.assertEqual(control.adjust(100), gobrr.MAX_SPEED)

    def test_set(self):
        control = gobrr.SpeedControl(1.0)
        self.assertEqual(control.set(2.5), 2.5)
        self.assertEqual(control.get(), 2.5)
        self.assertEqual(control.set(100), gobrr.MAX_SPEED)
        self.assertEqual(control.set(0), gobrr.MIN_SPEED)

    def test_thread_starts_and_stops(self):
        control = gobrr.SpeedControl(1.0)
        with mock.patch('gobrr._any_down', return_value=False):
            control.start()
            self.assertTrue(control._thread.is_alive())
            control.stop()
        self.assertFalse(control._thread.is_alive())


class ExitKeyTests(unittest.TestCase):
    def test_exit_key_is_x(self):
        self.assertEqual(gobrr.VK_EXIT, (0x58,))

    def test_exit_key_is_iterable_for_the_poller(self):
        self.assertIsInstance(gobrr.VK_EXIT, tuple)

    def test_exit_requested_reads_the_exit_key(self):
        with mock.patch('gobrr._any_down', return_value=True) as down:
            self.assertTrue(gobrr._exit_requested())
        down.assert_called_once_with(gobrr.VK_EXIT)

    def test_exit_not_requested_when_key_is_up(self):
        with mock.patch('gobrr._any_down', return_value=False):
            self.assertFalse(gobrr._exit_requested())


if __name__ == '__main__':
    unittest.main()
