"""KORRIDOR gobrr: speed control + gate gem multipliers. Writes game memory. Dev/fun tool.

Usage:
    python gobrr.py          # default speed
    python gobrr.py 2        # explicit speed

+ / =  (also Shift+= and numpad +)  increase speed
-      (and numpad -)              decrease speed
Ctrl+C restores normal speed and the stock gem values.

Speed changes are printed and appended to logs/gobrr.txt.

Derived from linygany1/korridor-helper (see README.md and NOTICE).
"""
import ctypes
import math
import os
import sys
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
POLL = 0.1
GATE_POLL = 1.0
FIND_RETRY = 1.0
VK_PLUS = (0xBB, 0x6B)     # OEM = (also Shift+= for +) and numpad +
VK_MINUS = (0xBD, 0x6D)    # OEM - and numpad -
ACTIVE_STATES = ('play', 'boss')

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
    return any(ctypes.windll.user32.GetAsyncKeyState(k) & 0x8000 for k in keys)


def log(text):
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, 'a', encoding='utf-8') as f:
            f.write(time.strftime('%Y-%m-%d %H:%M:%S ') + text + '\n')
    except OSError:
        pass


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


def configs(g):
    """{gem_id: ItemConfig ptr} from R.itemConfigByID (Dictionary<string, ItemConfig>)."""
    d = g.q(g.static('R', 'itemConfigByID')) if g.klass('R') else 0
    if not d:
        return {}
    count = g.i32(d + 0x20)
    entries = g.q(d + 0x18)
    data, n = g.array(entries)
    out = {}
    for i in range(min(count, n)):
        e = data + i * 0x18
        k = g.q(e + 0x08)
        v = g.q(e + 0x10)
        if not k or not v:
            continue
        iid = g.mstr(k)
        if iid in STOCK:
            out[iid] = v
    return out


def bonuses(g, cfg):
    """[(bonus_ptr, type_name, amount_float, amount_offset)] for an ItemConfig's bonus list."""
    g.learn(cfg)
    arr = g.ptr(cfg, 'ItemConfig', 'bonuses')
    data, n = g.array(arr)
    out = []
    for i in range(n):
        b = g.q(data + 8 * i)
        if not b:
            continue
        bc = g.learn(b)
        out.append((b, g.num(b, bc, 'type'), g.num(b, bc, 'amount', 'f'), g.off(bc, 'amount')))
    return out


def apply_gems(g, shown):
    """Write mult x stock into each gem's bonus amount when it differs. Idempotent."""
    for iid, cfg in configs(g).items():
        _, stock = STOCK[iid]
        target = GEM_MULT[iid] * stock
        for b, btype, amount, off in bonuses(g, cfg):
            if amount is None or off is None:
                continue
            if abs(amount - target) > TOLERANCE:
                if abs(amount - stock) > TOLERANCE and abs(amount - target) > TOLERANCE:
                    # neither stock nor target: a game update changed it; do not guess
                    key = ('odd', iid)
                    if key not in shown:
                        print('%s bonus is %.3g (neither stock %g nor target %g): skipped'
                              % (iid, amount, stock, target))
                        shown[key] = True
                    continue
                g.pm.write_float(b + off, target)
                key = (iid, btype)
                if shown.get(key) != target:
                    print('%s: %.3g -> %.3g' % (iid, amount, target))
                    shown[key] = target


def restore_gems(g):
    for iid, cfg in configs(g).items():
        _, stock = STOCK[iid]
        for b, btype, amount, off in bonuses(g, cfg):
            if off is not None:
                g.pm.write_float(b + off, stock)


def main(argv):
    _safe_console()
    try:
        speed = parse_speed(argv)
    except ValueError as ex:
        print('error: %s' % ex, file=sys.stderr)
        print('usage: python gobrr.py [speed]  (default %g)' % DEFAULT_SPEED, file=sys.stderr)
        return 2

    print('KORRIDOR gobrr: speed x%g (+/- to adjust, Ctrl+C quits)' % speed)
    print('gems: ' + ', '.join('%s x%g' % (GEM_LABEL[i], GEM_MULT[i]) for i in GEM_MULT))
    print('waiting for KORRIDOR...')
    log('start speed x%g' % speed)

    slots = None
    lv = None
    ts = None
    connected = False
    plus_down = minus_down = False
    err_shown = None
    next_find = 0.0
    next_gates = 0.0
    shown = {}
    try:
        while True:
            plus = _any_down(VK_PLUS)
            minus = _any_down(VK_MINUS)
            if plus and not plus_down:
                speed = min(MAX_SPEED, speed + STEP)
                print('speed x%g' % speed)
                log('speed x%g' % speed)
            if minus and not minus_down:
                speed = max(MIN_SPEED, speed - STEP)
                print('speed x%g' % speed)
                log('speed x%g' % speed)
            plus_down, minus_down = plus, minus
            try:
                if slots is None:
                    slots = C.ensure()
                if lv is None:
                    lv = Live(slots)
                st = lv.read()
                if not connected:
                    print('connected to KORRIDOR')
                    connected = True
                if ts is None:
                    ts = TimeScale(lv.g)
                active = bool(st.get('in_level') and st.get('started') and st.get('state') in ACTIVE_STATES)
                if active:
                    if ts.addr is None and time.time() >= next_find:
                        ts.find()
                        next_find = time.time() + FIND_RETRY
                    if ts.addr is None:
                        if ts.err and ts.err != err_shown:
                            print('timeScale unavailable: %s' % ts.err)
                            err_shown = ts.err
                    else:
                        err_shown = None
                        cur = ts.get()
                        if cur is not None and abs(cur - speed) > TOLERANCE:
                            ts.set(speed)
                if time.time() >= next_gates:
                    apply_gems(lv.g, shown)
                    next_gates = time.time() + GATE_POLL
            except Exception as ex:          # game closed / not started yet
                if connected:
                    print('lost connection: %s' % ex)
                    connected = False
                lv = None
                ts = None
                err_shown = None
                next_find = 0.0
                next_gates = 0.0
            time.sleep(POLL)
    except KeyboardInterrupt:
        print('stopping...')
        log('stop')
        try:
            if lv is None:
                lv = Live(C.ensure())
            lv.read()
            restore_gems(lv.g)
            if ts is None:
                ts = TimeScale(lv.g)
            if ts.addr is None:
                ts.find()
            if ts.addr:
                ts.set(1.0)
            print('restored 1x and stock gem values')
        except Exception:
            print('game not reachable, nothing to restore')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
