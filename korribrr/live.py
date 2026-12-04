"""Live game state for gobrr: is a level running, and in which game state.

Derived from linygany1/korridor-helper, tools/live.py (trimmed to the fields gobrr uses:
in_level, started, state, hp, segment, boss). Read-only.
"""
import time

from .memory import Game

GAME_STATES = {0: 'play', 1: 'boss', 2: 'pause', 3: 'defeat', 4: 'cinematic', 5: 'choosePermanentRune',
               6: 'win', 7: 'forgive'}


class Live:
    def __init__(self, slots_cache):
        self.slots_cache = slots_cache
        self.game = None
        self.last_scan = 0

    def attach(self):
        if self.game is None:
            self.game = Game(self.slots_cache)
        return self.game

    def singleton(self, class_name):
        game = self.game
        if time.time() - self.last_scan > 3 and class_name not in game.klasses:
            game.find_klasses()
            self.last_scan = time.time()
        instance = game.read_u64(game.static(class_name, 'I')) if game.klass(class_name) else 0
        if instance and not game.read_u64(instance + 0x10):
            return 0                     # static points to an unloaded scene (no native object)
        if instance:
            game.learn(instance)
        return instance

    def read(self):
        """Return a dict with in_level, started, state, hp, stage, segment and boss."""
        self.attach()
        state = dict(in_level=False, started=False, state=None, hp=0.0, stage=None, segment=None, boss=False)
        save_file = self.game.read_u64(self.game.static('Data', 'saveFile'))
        if save_file:
            self.game.learn(save_file)
            game_save = self.game.ptr(save_file, 'SaveFile', 'currentGameSave')
            if game_save:
                self.game.learn(game_save)
                state['started'] = bool(self.game.num(game_save, 'GameSave', 'started', 'b'))
                state['hp'] = self.game.num(game_save, 'GameSave', 'hp', 'f') or 0.0
                state['stage'] = self.game.num(game_save, 'GameSave', 'currentStage')
        main_manager = self.singleton('MainManager')
        state['in_level'] = bool(main_manager)
        if main_manager:
            game_state_value = self.game.num(main_manager, 'MainManager', 'gameState')
            state['state'] = GAME_STATES.get(game_state_value, game_state_value)
            state['segment'] = self.game.num(main_manager, 'MainManager', 'currentSegment')
            state['boss'] = bool(self.game.ptr(main_manager, 'MainManager', 'currentBoss'))
        return state
