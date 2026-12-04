"""KORRIDOR gobrr: speed control + gate gem multipliers. Writes game memory. Dev/fun tool.

Usage:
    python gobrr.py          # default speed
    python gobrr.py 2        # explicit speed

+ / =  (also Shift+= and numpad +)  increase speed
-      (and numpad -)              decrease speed
Ctrl+C restores normal speed and the stock gem values.

Keys are polled on a fast background thread, so +/- respond immediately even while the
main loop is reading game memory.

Auto-slow: the chosen speed is dropped to normal near a boss, during a boss fight and at
low HP, then restored when it is safe again (same detections as the upstream dev tools).

Speed changes are printed and appended to logs/gobrr.txt.

Derived from linygany1/korridor-helper (see README.md and NOTICE).
"""
import ctypes
import math
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from korribrr import cache as C  # noqa: E402
from korribrr.live import Live  # noqa: E402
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
VK_PLUS = (0xBB, 0x6B)     # OEM = (also Shift+= for +) and numpad +
VK_MINUS = (0xBD, 0x6D)    # OEM - and numpad -
ACTIVE_STATES = ('play', 'boss')

# Auto-slow detections, mirroring the upstream dev tools.
AUTO_SLOW = True
SLOW_SPEED = 1.0
BOSS_SEGMENT = 31
NEAR_BOSS_MARGIN = 2
LOW_HP_FRACTION = 0.4

# Stock values from KORRIDOR's own gem ItemConfigs (BonusType name -> stock amount).
# Fixed here instead of read from a catalog, so the port needs no game data extraction.
STOCK = {
    'gem_damage': ('baseDamage', 1.0),
    'gem_reload': ('fireRate', 5.0),
    'gem_armor': ('armor', 10.0),
    'gem_regen': ('regen', 6.0),
    'gem_holy': ('holyCooldown', 3.0),
}
GEM_MULT = {'gem_damage': 1.5, 'gem_reload': 1.5, 'gem_armor': 3.0, 'gem_regen': 4.0, 'gem_holy': 2.0}
GEM_LABEL = {'gem_damage': 'damage', 'gem_reload': 'fire rate', 'gem_armor': 'armor',
             'gem_regen': 'regen', 'gem_holy': 'holy cooldown'}
LOG = os.path.join(HERE, 'logs', 'gobrr.txt')


def _safe_console():
    """Keep the console from crashing on non-cp1252 text."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors='replace')
        except (AttributeError, ValueError):
            pass


def _any_down(keys):
    return any(ctypes.windll.user32.GetAsyncKeyState(key) & 0x8000 for key in keys)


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


def _update_hp_peak(hp_peak, state):
    """Track the highest HP seen while playing or paused; reset outside those states."""
    hp = state.get('hp') or 0.0
    if state.get('state') in ('play', 'pause'):
        return max(hp_peak, hp)
    return 0.0


def _target_speed(speed, state, hp_peak):
    """Return (target, slow, reason). Auto-slow drops to normal near/during bosses and at low HP."""
    if not AUTO_SLOW:
        return speed, False, 'safe'
    hp = state.get('hp') or 0.0
    segment = state.get('segment')
    near_boss = segment is not None and segment >= BOSS_SEGMENT - NEAR_BOSS_MARGIN
    low_hp = bool(hp_peak) and hp < LOW_HP_FRACTION * hp_peak
    if state.get('boss'):
        return min(speed, SLOW_SPEED), True, 'boss'
    if near_boss:
        return min(speed, SLOW_SPEED), True, 'near boss'
    if low_hp:
        return min(speed, SLOW_SPEED), True, 'low HP'
    return speed, False, 'safe'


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


def apply_gems(game, shown):
    """Write mult x stock into each gem's bonus amount when it differs. Idempotent."""
    for gem_id, stock, bonus_ptr, bonus_type, amount, amount_offset in _iter_bonuses(game):
        if amount is None or amount_offset is None:
            continue
        target = GEM_MULT[gem_id] * stock
        if abs(amount - target) <= TOLERANCE:
            continue
        if abs(amount - stock) > TOLERANCE:
            # neither stock nor target: a game update changed it; do not guess
            key = ('odd', gem_id)
            if key not in shown:
                print('%s bonus is %.3g (neither stock %g nor target %g): skipped'
                      % (gem_id, amount, stock, target))
                shown[key] = True
            continue
        game.pm.write_float(bonus_ptr + amount_offset, target)
        key = (gem_id, bonus_type)
        if shown.get(key) != target:
            print('%s: %.3g -> %.3g' % (gem_id, amount, target))
            shown[key] = target


def restore_gems(game):
    for gem_id, stock, bonus_ptr, bonus_type, amount, amount_offset in _iter_bonuses(game):
        if amount_offset is not None:
            game.pm.write_float(bonus_ptr + amount_offset, stock)


def main(argv):
    _safe_console()
    try:
        speed = parse_speed(argv)
    except ValueError as error:
        print('error: %s' % error, file=sys.stderr)
        print('usage: python gobrr.py [speed]  (default %g)' % DEFAULT_SPEED, file=sys.stderr)
        return 2

    print('KORRIDOR gobrr: speed x%g (+/- to adjust, Ctrl+C quits)' % speed)
    print('gems: ' + ', '.join('%s x%g' % (GEM_LABEL[gem_id], GEM_MULT[gem_id]) for gem_id in GEM_MULT))
    print('waiting for KORRIDOR...')
    log('start speed x%g' % speed)

    control = SpeedControl(speed)
    control.start()

    slots = None
    live = None
    time_scale = None
    connected = False
    last_error = None
    next_find_time = 0.0
    next_gems_time = 0.0
    shown = {}
    hp_peak = 0.0
    was_slow = False
    try:
        while True:
            speed = control.get()
            try:
                if slots is None:
                    slots = C.ensure()
                if live is None:
                    live = Live(slots)
                state = live.read()
                if not connected:
                    print('connected to KORRIDOR')
                    connected = True
                if time_scale is None:
                    time_scale = TimeScale(live.game)
                active = bool(state.get('in_level') and state.get('started') and state.get('state') in ACTIVE_STATES)
                if active:
                    hp_peak = _update_hp_peak(hp_peak, state)
                    target, slow, reason = _target_speed(speed, state, hp_peak)
                    if slow != was_slow:
                        print('auto-slow %s (%s)' % ('on' if slow else 'off', reason))
                        was_slow = slow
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
                        if current is not None and abs(current - target) > TOLERANCE:
                            time_scale.set(target)
                else:
                    was_slow = False
                if time.time() >= next_gems_time:
                    apply_gems(live.game, shown)
                    next_gems_time = time.time() + GATE_POLL
            except Exception as error:          # game closed / not started yet
                if connected:
                    print('lost connection: %s' % error)
                    connected = False
                live = None
                time_scale = None
                last_error = None
                next_find_time = 0.0
                next_gems_time = 0.0
                hp_peak = 0.0
                was_slow = False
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
            print('restored 1x and stock gem values')
        except Exception:
            print('game not reachable, nothing to restore')
    finally:
        control.stop()
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
