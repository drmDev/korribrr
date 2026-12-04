"""Live game state for gobrr: is a level running, and in which game state.

Derived from linygany1/korridor-helper, tools/live.py (trimmed to the fields gobrr uses:
in_level, started, state). Read-only.
"""
import time

from .memory import Game

GAME_STATES = {0: 'play', 1: 'boss', 2: 'pause', 3: 'defeat', 4: 'cinematic', 5: 'choosePermanentRune',
               6: 'win', 7: 'forgive'}


class Live:
    def __init__(self, slots_cache):
        self.slots_cache = slots_cache
        self.g = None
        self.last_scan = 0

    def attach(self):
        if self.g is None:
            self.g = Game(self.slots_cache)
        return self.g

    def singleton(self, cls):
        g = self.g
        if time.time() - self.last_scan > 3 and cls not in g.klasses:
            g.find_klasses()
            self.last_scan = time.time()
        obj = g.q(g.static(cls, 'I')) if g.klass(cls) else 0
        if obj and not g.q(obj + 0x10):
            return 0                     # static points to an unloaded scene (no native object)
        if obj:
            g.learn(obj)
        return obj

    def read(self):
        """Return a dict with in_level, started and state (state is a name or None)."""
        self.attach()
        st = dict(in_level=False, started=False, state=None)
        sf = self.g.q(self.g.static('Data', 'saveFile'))
        if sf:
            self.g.learn(sf)
            gs = self.g.ptr(sf, 'SaveFile', 'currentGameSave')
            if gs:
                self.g.learn(gs)
                st['started'] = bool(self.g.num(gs, 'GameSave', 'started', 'b'))
        mm = self.singleton('MainManager')
        st['in_level'] = bool(mm)
        if mm:
            gsv = self.g.num(mm, 'MainManager', 'gameState')
            st['state'] = GAME_STATES.get(gsv, gsv)
        return st
