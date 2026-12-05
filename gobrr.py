"""KORRIDOR gobrr: speed control + gate gem multipliers. Writes game memory. Dev/fun tool.

Usage:
    python gobrr.py          # default speed
    python gobrr.py 2        # explicit speed

+ / =  (also Shift+= and numpad +)  increase speed
-      (and numpad -)              decrease speed
Ctrl+C restores normal speed and the stock gem values.

Keys are polled on a fast background thread, so +/- respond immediately even while the
main loop is reading game memory.

Auto-slow: the speed is reset to 1.25x when a boss appears; +/- then adjust from there and
the previous speed is restored when the boss is gone. The overlay shows AUTO-SLOW: BOSS and
the target speed while it is active.

Low health alert: when health drops below the [low_health_alert] threshold (against the highest
HP seen this run) a MOVE! / LOW HEALTH warning shows and a warning sound plays once. It rearms
only after health recovers, independent of auto-slow.

The player's base side-to-side movement speed is raised to 1.5x while the script runs.

With [overlay] enabled in gobrr.ini, a small click-through panel shows the live values.

Gem rewards scale with the stage: start + (stage - 1) * increment, from gobrr.ini.

Speed changes are printed and appended to logs/gobrr.txt.

Derived from linygany1/korridor-helper (see README.md and NOTICE).
"""
import configparser
import ctypes
import math
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, 'gobrr.ini')
sys.path.insert(0, HERE)
from korribrr import cache as C  # noqa: E402
from korribrr.alert import DEFAULTS as ALERT_DEFAULTS  # noqa: E402
from korribrr.alert import LowHealthAlert, play_sound, validate_settings  # noqa: E402
from korribrr.live import Live  # noqa: E402
from korribrr.overlay import INACTIVE, NullOverlay, Overlay, OverlayState  # noqa: E402
from korribrr.player import PlayerSpeed  # noqa: E402
from korribrr.timescale import TimeScale  # noqa: E402

DEFAULT_SPEED = 1.25
STEP = 0.25
MIN_SPEED = 0.5
MAX_SPEED = 10.0
TOLERANCE = 0.01
POLL = 0.05
KEY_POLL = 0.01
GATE_POLL = 1.0
FIND_RETRY = 1.0
CACHE_RETRY = 5.0
VK_PLUS = (0xBB, 0x6B)     # OEM = (also Shift+= for +) and numpad +
VK_MINUS = (0xBD, 0x6D)    # OEM - and numpad -
VK_EXIT = (0x58,)          # X: quit and restore, like Ctrl+C
ACTIVE_STATES = ('play', 'boss')

# Auto-slow: reset to this speed when a boss appears, then restore the previous speed.
AUTO_SLOW = True
SLOW_SPEED = 1.25

# Stock baseSpeed from PlayerSettings; fixed here like the gem stock values so no asset extraction is needed.
BASE_SPEED_STOCK = 4.0
PLAYER_SPEED_MULT = 1.5
PLAYER_SPEED_TARGET = BASE_SPEED_STOCK * PLAYER_SPEED_MULT

# Stock values from KORRIDOR's own gem ItemConfigs (BonusType name -> stock amount).
# Fixed here instead of read from a catalog, so the port needs no game data extraction.
STOCK = {
    'gem_damage': ('baseDamage', 1.0),
    'gem_rate_of_fire': ('fireRate', 5.0),
    'gem_armor': ('armor', 10.0),
    'gem_regen': ('regen', 6.0),
    'gem_holy': ('holyCooldown', 3.0),
}
GEM_MULT = {'gem_damage': 1.5, 'gem_rate_of_fire': 1.5, 'gem_armor': 3.0, 'gem_regen': 4.0, 'gem_holy': 2.0}
GEM_LABEL = {'gem_damage': 'damage', 'gem_rate_of_fire': 'rate of fire', 'gem_armor': 'armor',
             'gem_regen': 'regen', 'gem_holy': 'holy cooldown'}
GEM_LOG_LABEL = {'gem_damage': 'Damage', 'gem_rate_of_fire': 'Rate of Fire', 'gem_armor': 'Armor',
                 'gem_regen': 'Regen', 'gem_holy': 'Holy'}
LOG = os.path.join(HERE, 'logs', 'gobrr.txt')


def load_config(path=CONFIG):
    """Read gobrr.ini; missing file or values fall back to the built-in defaults."""
    parser = configparser.ConfigParser()
    parser.read(path, encoding='utf-8')

    def number(section, key, default):
        try:
            return float(parser.get(section, key))
        except (configparser.Error, ValueError):
            return default

    def flag(section, key, default):
        try:
            return parser.getboolean(section, key)
        except (configparser.Error, ValueError):
            return default

    threshold, recovery, duration, alert_warning = validate_settings(
        number('low_health_alert', 'threshold', ALERT_DEFAULTS['threshold']),
        number('low_health_alert', 'recovery_threshold', ALERT_DEFAULTS['recovery_threshold']),
        number('low_health_alert', 'duration', ALERT_DEFAULTS['duration']))
    return dict(
        default_speed=number('speed', 'default', DEFAULT_SPEED),
        step=number('speed', 'step', STEP),
        min_speed=number('speed', 'min', MIN_SPEED),
        max_speed=number('speed', 'max', MAX_SPEED),
        slow_speed=number('speed', 'slow', SLOW_SPEED),
        auto_slow=flag('speed', 'auto_slow', AUTO_SLOW),
        player_speed_mult=number('movement', 'multiplier', PLAYER_SPEED_MULT),
        base_speed_stock=number('movement', 'base_stock', BASE_SPEED_STOCK),
        gem_mult={gem_id: number('gems', gem_id[len('gem_'):], GEM_MULT[gem_id]) for gem_id in GEM_MULT},
        gem_increment={gem_id: number('gems', gem_id[len('gem_'):] + '_increment', 0.0) for gem_id in GEM_MULT},
        overlay_enabled=flag('overlay', 'enabled', False),
        overlay_left=number('overlay', 'left', 0.15),
        overlay_top=number('overlay', 'top', 0.40),
        alert_enabled=flag('low_health_alert', 'enabled', ALERT_DEFAULTS['enabled']),
        alert_threshold=threshold,
        alert_recovery=recovery,
        alert_duration=duration,
        alert_sound=flag('low_health_alert', 'sound', ALERT_DEFAULTS['sound']),
        alert_warning=alert_warning,
    )


def _safe_console():
    """Keep the console from crashing on non-cp1252 text."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors='replace')
        except (AttributeError, ValueError):
            pass


def _any_down(keys):
    return any(ctypes.windll.user32.GetAsyncKeyState(key) & 0x8000 for key in keys)


def _exit_requested():
    return _any_down(VK_EXIT)


def log(text):
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, 'a', encoding='utf-8') as file:
            file.write(time.strftime('%Y-%m-%d %H:%M:%S ') + text + '\n')
    except OSError:
        pass


def _report_speed(speed):
    print('speed x%g' % speed)
    log('speed x%g' % speed)


class SpeedControl:
    """Polls the +/- keys on a fast thread so input latency does not depend on memory work."""

    def __init__(self, speed):
        self._lock = threading.Lock()
        self._speed = speed
        self._stop = threading.Event()
        self._thread = None

    def get(self):
        with self._lock:
            return self._speed

    def set(self, speed):
        with self._lock:
            self._speed = min(MAX_SPEED, max(MIN_SPEED, speed))
            return self._speed

    def adjust(self, delta):
        with self._lock:
            self._speed = min(MAX_SPEED, max(MIN_SPEED, self._speed + delta))
            return self._speed

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1.0)

    def _run(self):
        plus_down = minus_down = False
        while not self._stop.is_set():
            plus = _any_down(VK_PLUS)
            minus = _any_down(VK_MINUS)
            delta = 0
            if plus and not plus_down:
                delta = STEP
            elif minus and not minus_down:
                delta = -STEP
            if delta:
                _report_speed(self.adjust(delta))
            plus_down, minus_down = plus, minus
            self._stop.wait(KEY_POLL)


def parse_speed(argv):
    """Optional positional multiplier. Returns a positive finite float or raises ValueError."""
    if len(argv) > 2:
        raise ValueError('too many arguments')
    if len(argv) == 1:
        return DEFAULT_SPEED
    raw = argv[1]
    try:
        value = float(raw)
    except ValueError:
        raise ValueError('not a number: %r' % raw)
    if not math.isfinite(value) or value <= 0:
        raise ValueError('must be a positive number: %r' % raw)
    return value


def _slow_condition(state):
    """Return (condition, reason) for auto-slow: a boss is present."""
    if not AUTO_SLOW:
        return False, 'safe'
    if state.get('boss') or state.get('state') == 'boss':
        return True, 'boss'
    return False, 'safe'


def _auto_slow_step(speed, condition, prev_condition, saved_speed):
    """Return (speed, saved_speed, prev_condition, event) for one auto-slow step.

    event is 'on' when a boss appears, 'off' when it is gone, 'adjust' when the
    player changes speed during auto-slow, else None.
    """
    event = None
    if condition and not prev_condition:
        saved_speed = speed
        speed = SLOW_SPEED
        event = 'on'
    elif not condition and prev_condition:
        speed = saved_speed
        event = 'off'
    elif condition and abs(speed - SLOW_SPEED) > TOLERANCE:
        saved_speed = speed
        event = 'adjust'
    return speed, saved_speed, condition, event


def _stage_number(state):
    """1-based stage number from the game's zero-based currentStage."""
    return max(1, (state.get('stage') or 0) + 1)


def _effective_multiplier(base, increment, stage_number):
    """Linear, additive multiplier for a stage; computed from the base, never compounded."""
    return max(0.0, base + (stage_number - 1) * increment)


def _effective_multipliers(config, stage_number):
    """{gem_id: multiplier} for the given 1-based stage."""
    return {gem_id: _effective_multiplier(config['gem_mult'][gem_id], config['gem_increment'][gem_id], stage_number)
            for gem_id in config['gem_mult']}


def _format_stage_log(stage_number, multipliers):
    return 'Stage %d | %s' % (stage_number, ' | '.join(
        '%s: %.2fx' % (GEM_LOG_LABEL[gem_id], multipliers[gem_id]) for gem_id in multipliers))


def _overlay_state(active, speed, auto_slow, auto_slow_reason, auto_slow_target, stage_number, multipliers):
    """Snapshot for the overlay, built from values the loop already has."""
    return OverlayState(active=active, speed=speed, auto_slow=auto_slow,
                        auto_slow_reason=auto_slow_reason, auto_slow_target=auto_slow_target,
                        stage=stage_number,
                        gems=tuple((gem_id, multipliers[gem_id]) for gem_id in multipliers))


def configs(game):
    """{gem_id: ItemConfig ptr} from R.itemConfigByID (Dictionary<string, ItemConfig>)."""
    dictionary = game.read_u64(game.static('R', 'itemConfigByID')) if game.klass('R') else 0
    if not dictionary:
        return {}
    count = game.read_i32(dictionary + 0x20)
    entries = game.read_u64(dictionary + 0x18)
    data, length = game.read_array(entries)
    result = {}
    for index in range(min(count, length)):
        entry = data + index * 0x18
        key_ptr = game.read_u64(entry + 0x08)
        value_ptr = game.read_u64(entry + 0x10)
        if not key_ptr or not value_ptr:
            continue
        gem_id = game.read_string(key_ptr)
        if gem_id in STOCK:
            result[gem_id] = value_ptr
    return result


def bonuses(game, config_ptr):
    """[(bonus_ptr, type_name, amount_float, amount_offset)] for an ItemConfig's bonus list."""
    game.learn(config_ptr)
    bonus_array = game.ptr(config_ptr, 'ItemConfig', 'bonuses')
    data, length = game.read_array(bonus_array)
    result = []
    for index in range(length):
        bonus_ptr = game.read_u64(data + 8 * index)
        if not bonus_ptr:
            continue
        bonus_class = game.learn(bonus_ptr)
        result.append((bonus_ptr, game.num(bonus_ptr, bonus_class, 'type'),
                       game.num(bonus_ptr, bonus_class, 'amount', 'f'),
                       game.off(bonus_class, 'amount')))
    return result


def _iter_bonuses(game):
    """Yield (gem_id, stock, bonus_ptr, bonus_type, amount, amount_offset) for every gem bonus."""
    for gem_id, config_ptr in configs(game).items():
        stock = STOCK[gem_id][1]
        for bonus_ptr, bonus_type, amount, amount_offset in bonuses(game, config_ptr):
            yield gem_id, stock, bonus_ptr, bonus_type, amount, amount_offset


def apply_gems(game, multipliers, written, shown):
    """Write multiplier x stock into each gem's bonus amount when it differs. Idempotent."""
    for gem_id, stock, bonus_ptr, bonus_type, amount, amount_offset in _iter_bonuses(game):
        if amount is None or amount_offset is None:
            continue
        target = multipliers[gem_id] * stock
        if abs(amount - target) <= TOLERANCE:
            written[bonus_ptr] = target
            continue
        if abs(amount - stock) > TOLERANCE and abs(amount - written.get(bonus_ptr, stock)) > TOLERANCE:
            # neither stock nor a value we wrote: a game update changed it; do not guess
            key = ('odd', gem_id)
            if key not in shown:
                print('%s bonus is %.3g (neither stock %g nor target %g): skipped'
                      % (gem_id, amount, stock, target))
                shown[key] = True
            continue
        game.pm.write_float(bonus_ptr + amount_offset, target)
        written[bonus_ptr] = target


def restore_gems(game):
    for gem_id, stock, bonus_ptr, bonus_type, amount, amount_offset in _iter_bonuses(game):
        if amount_offset is not None:
            game.pm.write_float(bonus_ptr + amount_offset, stock)


def main(argv):
    global DEFAULT_SPEED, STEP, MIN_SPEED, MAX_SPEED, SLOW_SPEED, AUTO_SLOW
    global BASE_SPEED_STOCK, PLAYER_SPEED_MULT, PLAYER_SPEED_TARGET, GEM_MULT
    _safe_console()
    config = load_config()
    DEFAULT_SPEED = config['default_speed']
    STEP = config['step']
    MIN_SPEED = config['min_speed']
    MAX_SPEED = config['max_speed']
    SLOW_SPEED = config['slow_speed']
    AUTO_SLOW = config['auto_slow']
    BASE_SPEED_STOCK = config['base_speed_stock']
    PLAYER_SPEED_MULT = config['player_speed_mult']
    PLAYER_SPEED_TARGET = BASE_SPEED_STOCK * PLAYER_SPEED_MULT
    GEM_MULT = config['gem_mult']
    try:
        speed = parse_speed(argv)
    except ValueError as error:
        print('error: %s' % error, file=sys.stderr)
        print('usage: python gobrr.py [speed]  (default %g)' % DEFAULT_SPEED, file=sys.stderr)
        return 2

    print('KORRIDOR gobrr: speed x%g (+/- to adjust, Ctrl+C quits)' % speed)
    print('gems: ' + ', '.join('%s x%g (+%g/stage)' % (GEM_LABEL[gem_id], GEM_MULT[gem_id], config['gem_increment'][gem_id])
                               for gem_id in GEM_MULT))
    if config['alert_warning']:
        print(config['alert_warning'])
    if config['alert_enabled']:
        print('low health alert: below %g%% of peak HP (rearms at %g%%), %gs%s' % (
            config['alert_threshold'] * 100, config['alert_recovery'] * 100, config['alert_duration'],
            '' if config['alert_sound'] else ', silent'))
    print('waiting for KORRIDOR...')
    log('start speed x%g' % speed)

    overlay = (Overlay(left=config['overlay_left'], top=config['overlay_top'])
               if config['overlay_enabled'] else NullOverlay())
    low_health = LowHealthAlert(config['alert_threshold'], config['alert_recovery'])
    alert_clear_sent = True
    overlay.start()
    control = SpeedControl(speed)
    control.start()

    slots = None
    live = None
    time_scale = None
    player_speed = None
    code_index = None
    connected = False
    last_error = None
    next_find_time = 0.0
    next_gems_time = 0.0
    next_cache_time = 0.0
    cache_error = None
    shown = {}
    written = {}
    last_stage = None
    last_snapshot = None
    saved_speed = speed
    prev_condition = False
    try:
        while True:
            if _exit_requested():
                print('exit key pressed')
                raise KeyboardInterrupt
            speed = control.get()
            if slots is None:
                if time.time() >= next_cache_time:
                    try:
                        slots = C.ensure()
                        print('game data ready')
                    except Exception as error:
                        if str(error) != cache_error:
                            print('game data not ready: %s' % error)
                            cache_error = str(error)
                        next_cache_time = time.time() + CACHE_RETRY
                if slots is None:
                    time.sleep(POLL)
                    continue
            try:
                if live is None:
                    live = Live(slots)
                state = live.read()
                if not connected:
                    print('connected to KORRIDOR')
                    connected = True
                stage_number = _stage_number(state)
                multipliers = _effective_multipliers(config, stage_number)
                if state.get('started'):
                    if stage_number != last_stage:
                        line = _format_stage_log(stage_number, multipliers)
                        print(line)
                        log(line)
                        last_stage = stage_number
                else:
                    last_stage = None
                if code_index is None:
                    from korribrr import il2cpp
                    _, _, code_index = il2cpp.build_index(extra=('UnityEngine.CoreModule.dll',))
                if time_scale is None:
                    time_scale = TimeScale(live.game, code_index)
                if player_speed is None:
                    player_speed = PlayerSpeed(live.game, code_index)
                active = bool(state.get('in_level') and state.get('started') and state.get('state') in ACTIVE_STATES)
                if config['alert_enabled']:
                    if low_health.update(state, active):
                        message = 'low health alert: %.0f / %.0f HP' % (state.get('hp') or 0.0, low_health.peak)
                        print(message)
                        log(message)
                        if config['alert_sound']:
                            play_sound()
                        overlay.alert(config['alert_duration'])
                    if low_health.should_clear(state):
                        if not alert_clear_sent:
                            overlay.clear_alert()
                            alert_clear_sent = True
                    else:
                        alert_clear_sent = False
                condition = False
                reason = ''
                if active:
                    condition, reason = _slow_condition(state)
                    speed, saved_speed, prev_condition, event = _auto_slow_step(
                        speed, condition, prev_condition, saved_speed)
                    if event is not None:
                        speed = control.set(speed)
                    if event == 'on':
                        print('auto-slow: speed x%g (%s)' % (speed, reason))
                        log('auto-slow speed x%g (%s)' % (speed, reason))
                    elif event == 'off':
                        print('auto-slow off (safe)')
                auto_slow = bool(condition) and abs(speed - SLOW_SPEED) <= TOLERANCE
                snapshot = _overlay_state(active, speed, auto_slow, reason if auto_slow else '',
                                          saved_speed, stage_number, multipliers)
                if snapshot != last_snapshot:
                    overlay.publish(snapshot)
                    last_snapshot = snapshot
                if active:
                    if time_scale.address is None and time.time() >= next_find_time:
                        time_scale.find()
                        next_find_time = time.time() + FIND_RETRY
                    if time_scale.address is None:
                        if time_scale.error and time_scale.error != last_error:
                            print('timeScale unavailable: %s' % time_scale.error)
                            last_error = time_scale.error
                    else:
                        last_error = None
                        current = time_scale.get()
                        if current is not None and abs(current - speed) > TOLERANCE:
                            time_scale.set(speed)
                if player_speed.address is None:
                    player_speed.find()
                if player_speed.address is not None:
                    current = player_speed.get()
                    if current is not None and abs(current - PLAYER_SPEED_TARGET) > TOLERANCE:
                        player_speed.set(PLAYER_SPEED_TARGET)
                if time.time() >= next_gems_time:
                    apply_gems(live.game, multipliers, written, shown)
                    next_gems_time = time.time() + GATE_POLL
            except Exception as error:          # game closed / not started yet
                if connected:
                    print('lost connection: %s' % error)
                    connected = False
                live = None
                time_scale = None
                player_speed = None
                last_error = None
                next_find_time = 0.0
                next_gems_time = 0.0
                saved_speed = speed
                prev_condition = False
                written.clear()
                last_stage = None
                overlay.publish(INACTIVE)
                last_snapshot = INACTIVE
                low_health.reset()
                overlay.clear_alert()
                alert_clear_sent = True
            time.sleep(POLL)
    except KeyboardInterrupt:
        print('stopping...')
        log('stop')
        try:
            if live is None:
                live = Live(C.ensure())
            live.read()
            restore_gems(live.game)
            if time_scale is None:
                time_scale = TimeScale(live.game)
            if time_scale.address is None:
                time_scale.find()
            if time_scale.address:
                time_scale.set(1.0)
            if player_speed is None:
                player_speed = PlayerSpeed(live.game)
            if player_speed.address is None:
                player_speed.find()
            if player_speed.address:
                player_speed.set(BASE_SPEED_STOCK)
            print('restored 1x, stock gem values and base speed')
        except Exception:
            print('game not reachable, nothing to restore')
    finally:
        control.stop()
        overlay.stop()
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
