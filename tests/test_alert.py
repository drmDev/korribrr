"""Unit tests for the low health alert: detector, settings validation, fade envelope and sound."""
import os
import tempfile
import unittest
from unittest import mock

from korribrr import alert


def reading(hp, started=True, stage=0, in_level=True, state='play'):
    return dict(hp=hp, started=started, stage=stage, in_level=in_level, state=state)


def run(detector, hps, active=True):
    """Feed a series of HP readings; return the list of fire flags."""
    return [detector.update(reading(hp), active) for hp in hps]


class DetectorTests(unittest.TestCase):
    def setUp(self):
        self.detector = alert.LowHealthAlert(0.5, 0.6)

    def test_starts_armed_and_does_not_fire_at_full_health(self):
        self.assertTrue(self.detector.armed)
        self.assertEqual(run(self.detector, [100, 100, 90, 70]), [False] * 4)

    def test_fires_when_dropping_below_threshold(self):
        self.assertEqual(run(self.detector, [100, 60, 49]), [False, False, True])

    def test_exactly_at_threshold_does_not_fire(self):
        self.assertEqual(run(self.detector, [100, 50]), [False, False])

    def test_does_not_repeat_while_staying_low(self):
        self.assertEqual(run(self.detector, [100, 49, 40, 30, 10]), [False, True, False, False, False])

    def test_fluctuating_around_threshold_fires_once(self):
        flags = run(self.detector, [100, 49, 51, 49, 55, 48, 58, 47])
        self.assertEqual(flags.count(True), 1)

    def test_rearms_only_at_the_recovery_threshold(self):
        self.assertEqual(run(self.detector, [100, 49, 59, 49]), [False, True, False, False])
        self.assertFalse(self.detector.armed)
        self.assertEqual(run(self.detector, [60, 49]), [False, True])

    def test_rearm_at_exactly_recovery_threshold(self):
        run(self.detector, [100, 49])
        self.detector.update(reading(60), True)
        self.assertTrue(self.detector.armed)

    def test_new_run_resets_state(self):
        run(self.detector, [100, 49])
        self.assertFalse(self.detector.armed)
        self.detector.update(reading(0, started=False), False)
        self.assertTrue(self.detector.armed)
        self.assertEqual(self.detector.peak, 0.0)
        self.assertEqual(run(self.detector, [200, 99]), [False, True])

    def test_stage_going_back_resets_state(self):
        self.detector.update(reading(100, stage=3), True)
        self.detector.update(reading(49, stage=3), True)
        self.assertFalse(self.detector.armed)
        self.detector.update(reading(100, stage=0), True)
        self.assertTrue(self.detector.armed)
        self.assertEqual(self.detector.peak, 100)

    def test_invalid_health_never_fires(self):
        self.detector.update(reading(100), True)
        for bad in (None, float('nan'), float('inf'), 0, -5, 'low'):
            self.assertFalse(self.detector.update(reading(bad), True), bad)
        self.assertTrue(self.detector.armed)

    def test_inactive_gameplay_never_fires_and_keeps_state(self):
        self.detector.update(reading(100), True)
        self.assertFalse(self.detector.update(reading(10, state='pause'), False))
        self.assertTrue(self.detector.armed)
        self.assertEqual(self.detector.peak, 100)

    def test_pause_preserves_disarmed_state(self):
        run(self.detector, [100, 49])
        self.detector.update(reading(49, state='pause'), False)
        self.assertFalse(self.detector.update(reading(49), True))
        self.assertFalse(self.detector.armed)

    def test_peak_only_follows_active_readings(self):
        self.detector.update(reading(100), True)
        self.detector.update(reading(500, state='pause'), False)
        self.assertEqual(self.detector.peak, 100)

    def test_peak_grows_with_higher_health(self):
        self.assertEqual(run(self.detector, [100, 150, 80, 74]), [False, False, False, True])

    def test_works_during_boss_fights(self):
        self.detector.update(reading(100, state='boss'), True)
        self.assertTrue(self.detector.update(reading(40, state='boss'), True))

    def test_custom_thresholds(self):
        detector = alert.LowHealthAlert(0.3, 0.8)
        self.assertEqual(run(detector, [100, 40, 29, 79, 28, 80, 29]),
                         [False, False, True, False, False, False, True])


class ShouldClearTests(unittest.TestCase):
    def test_run_ended(self):
        self.assertTrue(alert.LowHealthAlert.should_clear(reading(50, started=False)))

    def test_defeat(self):
        self.assertTrue(alert.LowHealthAlert.should_clear(reading(0, state='defeat')))

    def test_dead_in_level(self):
        self.assertTrue(alert.LowHealthAlert.should_clear(reading(0)))

    def test_normal_play_pause_and_boss_keep_the_warning(self):
        for state in ('play', 'boss', 'pause'):
            self.assertFalse(alert.LowHealthAlert.should_clear(reading(40, state=state)), state)


class ValidateSettingsTests(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(alert.validate_settings(0.5, 0.6, 2.0), (0.5, 0.6, 2.0, None))

    def test_recovery_must_exceed_threshold(self):
        for threshold, recovery in ((0.5, 0.5), (0.6, 0.5)):
            result = alert.validate_settings(threshold, recovery, 2.0)
            self.assertEqual(result[:3], (0.5, 0.6, 2.0))
            self.assertIn('using defaults', result[3])

    def test_fractions_must_be_valid(self):
        for threshold, recovery in ((0, 0.6), (-0.1, 0.6), (0.5, 1.5), (float('nan'), 0.6), (0.5, float('inf'))):
            self.assertIsNotNone(alert.validate_settings(threshold, recovery, 2.0)[3], (threshold, recovery))

    def test_recovery_of_one_is_allowed(self):
        self.assertEqual(alert.validate_settings(0.5, 1.0, 2.0), (0.5, 1.0, 2.0, None))

    def test_duration_must_be_positive(self):
        for duration in (0, -1, float('nan')):
            result = alert.validate_settings(0.4, 0.7, duration)
            self.assertEqual(result[:3], (0.4, 0.7, 2.0))
            self.assertIn('duration', result[3])

    def test_both_problems_give_one_warning(self):
        result = alert.validate_settings(0.9, 0.2, -1)
        self.assertEqual(result[:3], (0.5, 0.6, 2.0))
        self.assertEqual(result[3].count('low_health_alert'), 1)


class AlphaTests(unittest.TestCase):
    def test_starts_fully_visible(self):
        self.assertEqual(alert.alert_alpha(0.0, 2.0), 1.0)

    def test_pulses_twice_then_holds(self):
        self.assertAlmostEqual(alert.alert_alpha(0.15, 2.0), 1.0 - alert.PULSE_DEPTH, places=6)
        self.assertAlmostEqual(alert.alert_alpha(0.30, 2.0), 1.0, places=6)
        self.assertAlmostEqual(alert.alert_alpha(0.45, 2.0), 1.0 - alert.PULSE_DEPTH, places=6)
        self.assertEqual(alert.alert_alpha(0.9, 2.0), 1.0)
        self.assertEqual(alert.alert_alpha(1.0, 2.0), 1.0)

    def test_fades_out_smoothly_to_zero(self):
        start = 2.0 - alert.FADE_SECONDS
        values = [alert.alert_alpha(start + alert.FADE_SECONDS * i / 10, 2.0) for i in range(11)]
        self.assertEqual(values[0], 1.0)
        self.assertEqual(values[-1], 0.0)
        self.assertEqual(values, sorted(values, reverse=True))
        self.assertTrue(all(0.0 <= v <= 1.0 for v in values))

    def test_outside_the_duration_is_invisible(self):
        self.assertEqual(alert.alert_alpha(-0.1, 2.0), 0.0)
        self.assertEqual(alert.alert_alpha(2.0, 2.0), 0.0)
        self.assertEqual(alert.alert_alpha(5.0, 2.0), 0.0)

    def test_short_duration_still_ends_at_zero(self):
        self.assertEqual(alert.alert_alpha(0.5, 0.5), 0.0)
        self.assertGreater(alert.alert_alpha(0.1, 0.5), 0.0)

    def test_depends_only_on_real_elapsed_seconds(self):
        self.assertEqual(alert.alert_alpha(1.5, 2.0), alert.alert_alpha(1.5, 2.0))


class SoundTests(unittest.TestCase):
    def setUp(self):
        alert._playback = None

    def tearDown(self):
        alert._playback = None

    def test_sound_file_exists(self):
        self.assertTrue(os.path.isfile(alert.SOUND_PATH))
        self.assertTrue(alert.SOUND_PATH.lower().endswith('.ogg'))

    def test_ogg_plays_through_miniaudio(self):
        device = mock.Mock()
        with mock.patch('miniaudio.PlaybackDevice', return_value=device) as device_cls, \
                mock.patch('miniaudio.stream_file', return_value=iter([b'pcm'])) as stream:
            self.assertTrue(alert.play_sound())
        device_cls.assert_called_once_with()
        stream.assert_called_once_with(alert.SOUND_PATH)
        device.start.assert_called_once()
        self.assertIs(alert._playback, device)

    def test_wav_plays_through_winsound(self):
        import winsound
        with tempfile.NamedTemporaryFile(suffix='.wav') as file, \
                mock.patch('winsound.PlaySound') as play:
            self.assertTrue(alert.play_sound(file.name))
        play.assert_called_once()
        path, flags = play.call_args[0]
        self.assertEqual(path, file.name)
        self.assertTrue(flags & winsound.SND_ASYNC)
        self.assertTrue(flags & winsound.SND_FILENAME)
        self.assertFalse(flags & winsound.SND_LOOP)

    def test_new_sound_stops_the_previous_playback(self):
        first, second = mock.Mock(), mock.Mock()
        with mock.patch('miniaudio.PlaybackDevice', side_effect=[first, second]), \
                mock.patch('miniaudio.stream_file', return_value=iter([b'pcm'])):
            alert.play_sound()
            alert.play_sound()
        first.close.assert_called_once()
        self.assertIs(alert._playback, second)

    def test_missing_file_is_skipped_quietly(self):
        with mock.patch('miniaudio.PlaybackDevice') as device_cls, \
                mock.patch('winsound.PlaySound') as play:
            self.assertFalse(alert.play_sound(os.path.join(os.path.dirname(__file__), 'no-such.ogg')))
        device_cls.assert_not_called()
        play.assert_not_called()

    def test_playback_errors_do_not_propagate(self):
        with mock.patch('miniaudio.PlaybackDevice', side_effect=RuntimeError('no audio device')):
            self.assertFalse(alert.play_sound())

    def test_failed_start_closes_the_device(self):
        device = mock.Mock()
        device.start.side_effect = RuntimeError('bad stream')
        with mock.patch('miniaudio.PlaybackDevice', return_value=device), \
                mock.patch('miniaudio.stream_file', return_value=iter([b'pcm'])):
            self.assertFalse(alert.play_sound())
        device.close.assert_called_once()
        self.assertIsNone(alert._playback)


if __name__ == '__main__':
    unittest.main()
