"""Low health danger alert: detection, settings validation, warning sound and fade timing.

Detection is pure and separate from rendering: LowHealthAlert looks at the same state dict the
rest of gobrr uses and says when to fire. It is independent of auto-slow. Max health is not
available from the save, so health is measured against the highest HP observed this run.

Rendering lives in alert_window.py. The sound plays asynchronously: WAV through the stdlib,
OGG/MP3/FLAC through miniaudio (winsound cannot decode them).
"""
import math
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOUND_PATH = os.path.join(ROOT, 'assets', 'wavs', 'run_away_little_girl.ogg')

DEFAULTS = dict(enabled=True, threshold=0.5, recovery_threshold=0.6, duration=2.0, sound=True)

# Alpha envelope (real-world seconds): a two-beat pulse at the start, then a smooth fade-out.
PULSE_PERIOD = 0.3
PULSE_BEATS = 2
PULSE_DEPTH = 0.35
FADE_SECONDS = 0.8


def _is_number(value):
    return isinstance(value, (int, float)) and math.isfinite(value)


def validate_settings(threshold, recovery, duration):
    """Return (threshold, recovery, duration, warning); invalid parts fall back to the defaults."""
    problems = []
    if not (_is_number(threshold) and _is_number(recovery) and 0 < threshold < recovery <= 1):
        problems.append('need 0 < threshold < recovery_threshold <= 1 (got %r, %r)' % (threshold, recovery))
        threshold, recovery = DEFAULTS['threshold'], DEFAULTS['recovery_threshold']
    if not (_is_number(duration) and duration > 0):
        problems.append('duration must be a positive number (got %r)' % (duration,))
        duration = DEFAULTS['duration']
    warning = None
    if problems:
        warning = 'low_health_alert: %s; using defaults' % '; '.join(problems)
    return threshold, recovery, duration, warning


class LowHealthAlert:
    """Armed/disarmed trigger with separate trigger and recovery thresholds."""

    def __init__(self, threshold=0.5, recovery=0.6):
        self.threshold = threshold
        self.recovery = recovery
        self.armed = True
        self.peak = 0.0
        self._stage = None

    def reset(self):
        """Start of a new run: armed again, peak forgotten."""
        self.armed = True
        self.peak = 0.0
        self._stage = None

    def update(self, state, active):
        """Return True exactly when the alert should fire for this reading."""
        if not state.get('started'):
            self.reset()
            return False
        stage = state.get('stage')
        if stage is not None and self._stage is not None and stage < self._stage:
            self.reset()
        if stage is not None:
            self._stage = stage
        if not active:
            return False
        hp = state.get('hp')
        if not _is_number(hp) or hp <= 0:
            return False
        self.peak = max(self.peak, hp)
        fraction = hp / self.peak
        if fraction >= self.recovery:
            self.armed = True
        if self.armed and fraction < self.threshold:
            self.armed = False
            return True
        return False

    @staticmethod
    def should_clear(state):
        """True when any visible warning should be removed: the run ended or the player died."""
        if not state.get('started') or state.get('state') == 'defeat':
            return True
        hp = state.get('hp')
        return bool(state.get('in_level')) and (not _is_number(hp) or hp <= 0)


def alert_alpha(elapsed, duration):
    """Warning opacity (0..1) at `elapsed` real seconds into an alert of `duration` seconds."""
    if elapsed < 0 or elapsed >= duration:
        return 0.0
    alpha = 1.0
    if elapsed < PULSE_PERIOD * PULSE_BEATS:
        alpha = 1.0 - PULSE_DEPTH * (1.0 - abs(math.cos(math.pi * elapsed / PULSE_PERIOD)))
    fade = min(FADE_SECONDS, duration / 2.0)
    if elapsed > duration - fade:
        x = (duration - elapsed) / fade
        alpha *= x * x * (3.0 - 2.0 * x)
    return max(0.0, min(1.0, alpha))


# winsound only understands WAV; everything else is decoded by miniaudio.
_COMPRESSED = ('.ogg', '.mp3', '.flac')

# miniaudio stops as soon as its device is collected, so the active one is kept alive here.
_playback = None


def _stop_playback():
    global _playback
    device, _playback = _playback, None
    if device is not None:
        try:
            device.close()
        except Exception:
            pass


def _play_wav(path):
    import winsound
    winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)


def _play_compressed(path):
    global _playback
    import miniaudio
    _stop_playback()
    device = miniaudio.PlaybackDevice()
    try:
        device.start(miniaudio.stream_file(path))
    except Exception:
        try:
            device.close()
        except Exception:
            pass
        raise
    _playback = device


def play_sound(path=SOUND_PATH):
    """Play the warning sound once without blocking. Returns False if it could not start."""
    if not os.path.isfile(path):
        return False
    try:
        if path.lower().endswith(_COMPRESSED):
            _play_compressed(path)
        else:
            _play_wav(path)
        return True
    except Exception:
        return False
