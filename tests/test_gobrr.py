"""Unit tests for gobrr's pure logic and gem writes (no game process needed)."""
import os
import tempfile
import unittest
from unittest import mock

import gobrr


class FakePm:
    def __init__(self):
        self.writes = []

    def write_float(self, address, value):
        self.writes.append((address, value))


class FakeGame:
    def __init__(self):
        self.pm = FakePm()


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
    def test_missing_file_uses_defaults(self):
        config = gobrr.load_config(os.path.join(tempfile.gettempdir(), 'no-such-gobrr.ini'))
        self.assertEqual(config['default_speed'], gobrr.DEFAULT_SPEED)
        self.assertEqual(config['gem_mult'], gobrr.GEM_MULT)

    def test_overrides(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'gobrr.ini')
            with open(path, 'w', encoding='utf-8') as file:
                file.write('[speed]\ndefault = 2\nstep = 0.5\n\n[movement]\nmultiplier = 2\n\n[gems]\ndamage = 3\n')
            config = gobrr.load_config(path)
        self.assertEqual(config['default_speed'], 2.0)
        self.assertEqual(config['step'], 0.5)
        self.assertEqual(config['player_speed_mult'], 2.0)
        self.assertEqual(config['gem_mult']['gem_damage'], 3.0)
        self.assertEqual(config['gem_mult']['gem_armor'], gobrr.GEM_MULT['gem_armor'])

    def test_invalid_value_uses_default(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'gobrr.ini')
            with open(path, 'w', encoding='utf-8') as file:
                file.write('[speed]\ndefault = fast\n')
            config = gobrr.load_config(path)
        self.assertEqual(config['default_speed'], gobrr.DEFAULT_SPEED)

    def test_repo_ini_matches_defaults(self):
        config = gobrr.load_config(gobrr.CONFIG)
        self.assertEqual(config['default_speed'], 1.25)
        self.assertEqual(config['player_speed_mult'], 1.5)
        self.assertEqual(config['gem_mult']['gem_armor'], 3.0)


class HpPeakTests(unittest.TestCase):
    def test_tracks_max_while_playing(self):
        self.assertEqual(gobrr._update_hp_peak(0, {'state': 'play', 'hp': 50}), 50)
        self.assertEqual(gobrr._update_hp_peak(50, {'state': 'play', 'hp': 30}), 50)

    def test_tracks_while_paused(self):
        self.assertEqual(gobrr._update_hp_peak(50, {'state': 'pause', 'hp': 60}), 60)

    def test_resets_outside_play_and_pause(self):
        self.assertEqual(gobrr._update_hp_peak(50, {'state': 'boss', 'hp': 30}), 0.0)
        self.assertEqual(gobrr._update_hp_peak(50, {'state': 'win', 'hp': 30}), 0.0)


class SlowConditionTests(unittest.TestCase):
    def test_boss_flag(self):
        self.assertEqual(gobrr._slow_condition({'boss': True}, 0), (True, 'boss'))

    def test_boss_state(self):
        self.assertEqual(gobrr._slow_condition({'state': 'boss'}, 0), (True, 'boss'))

    def test_low_hp(self):
        self.assertEqual(gobrr._slow_condition({'hp': 30}, 100), (True, 'low HP'))

    def test_safe(self):
        self.assertEqual(gobrr._slow_condition({'hp': 50}, 100), (False, 'safe'))

    def test_near_boss_segment_is_ignored(self):
        self.assertEqual(gobrr._slow_condition({'segment': 29}, 0), (False, 'safe'))

    def test_disabled(self):
        with mock.patch.object(gobrr, 'AUTO_SLOW', False):
            self.assertEqual(gobrr._slow_condition({'boss': True}, 0), (False, 'safe'))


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


class GemTests(unittest.TestCase):
    def setUp(self):
        self.game = FakeGame()

    def test_apply_writes_target(self):
        with mock.patch('gobrr.configs', return_value={'gem_damage': 0x1000}), \
                mock.patch('gobrr.bonuses', return_value=[(0x2000, 0, 1.0, 0x10)]), \
                mock.patch('builtins.print'):
            gobrr.apply_gems(self.game, {})
        self.assertEqual(self.game.pm.writes, [(0x2010, 1.5)])

    def test_apply_skips_when_already_target(self):
        with mock.patch('gobrr.configs', return_value={'gem_damage': 0x1000}), \
                mock.patch('gobrr.bonuses', return_value=[(0x2000, 0, 1.5, 0x10)]):
            gobrr.apply_gems(self.game, {})
        self.assertEqual(self.game.pm.writes, [])

    def test_apply_skips_unknown_value(self):
        shown = {}
        with mock.patch('gobrr.configs', return_value={'gem_damage': 0x1000}), \
                mock.patch('gobrr.bonuses', return_value=[(0x2000, 0, 2.0, 0x10)]), \
                mock.patch('builtins.print'):
            gobrr.apply_gems(self.game, shown)
        self.assertEqual(self.game.pm.writes, [])
        self.assertIn(('odd', 'gem_damage'), shown)

    def test_restore_writes_stock(self):
        with mock.patch('gobrr.configs', return_value={'gem_damage': 0x1000}), \
                mock.patch('gobrr.bonuses', return_value=[(0x2000, 0, 1.5, 0x10)]):
            gobrr.restore_gems(self.game)
        self.assertEqual(self.game.pm.writes, [(0x2010, 1.0)])


if __name__ == '__main__':
    unittest.main()
