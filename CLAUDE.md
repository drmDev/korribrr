# korribrr — agent quick start

This is a mod for the game Korridor. It's a fork of another repo `C:\Code\KorridorGoBrr\korridor-helper`
(upstream: linygany1/korridor-helper) which has many features not in this Korribrr mod but is a good
reference — especially its `FORMULAS.md`, `DATA_MAP.md`, `data/catalog.json` (items + enums such as
`BonusType`) and `tools/`.

## What it is

A single Windows-only Python script, `gobrr.py`, that attaches to the running KORRIDOR process
(Unity, IL2CPP) and **writes game memory** to:

- change game speed (Unity `Time.timeScale`) with `+`/`-` hotkeys, auto-slow to 1.25x on boss fights;
- raise player side-to-side movement (`PlayerSettings.baseSpeed`);
- scale gate gem rewards per stage (`effective = start + (stage-1) * increment`);
- scale HP per mark (`PlayerSettings.baseHPPerMark`);
- show a click-through tkinter overlay panel and a low-health `MOVE!` alert with sound.

On exit (`x` key or Ctrl+C) it restores 1x speed, stock gem values and stock HP per mark.
No addresses are hardcoded: everything is found from game metadata + disassembly (capstone).

## Run / test

Python 3.12 venv lives in `.venv\` (deps: `pymem`, `capstone`, `pefile`, `Pillow`, `miniaudio`; see
`requirements.txt`). Always use `.venv\Scripts\python.exe`.

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -t . -v   # full suite, ~0.2s, no game needed
.venv\Scripts\python.exe -m unittest tests.test_overlay           # one module
.venv\Scripts\python.exe gobrr.py [speed]                          # needs KORRIDOR running (or waits for it)
.venv\Scripts\python.exe -m korribrr.overlay                       # overlay self-test window (no game)
.venv\Scripts\python.exe -m korribrr.alert_window                  # low-health alert self-test (no game)
.venv\Scripts\python.exe tools\make_overlay_assets.py              # regenerate icon/glow PNGs
```

`gobrr.bat` / `tests\run_tests.bat` are the double-click equivalents (find Python, install reqs).
Anything touching live memory can only be verified by the user with the game running — say so
rather than claiming it works. Unit tests use fakes (`FakeGame`/`FakePm`), never a real process.

## Layout

| Path | Role |
|---|---|
| `gobrr.py` | Entry point. Config load (`load_config`), `SpeedControl` hotkey thread, auto-slow logic, gem apply/restore (`configs`, `bonuses`, `apply_gems`, `restore_gems`), stat rows, and the big `main()` poll loop that lazily attaches, finds addresses, writes values, feeds the overlay. Module-level constants are overwritten from `gobrr.ini` at start of `main`. |
| `gobrr.ini` | User settings: `[speed] [movement] [gems] [hp] [low_health_alert] [overlay]`. Restart to apply. |
| `korribrr/memory.py` | `Game`: ReadProcessMemory reader + IL2CPP class/field lookup (`klass`, `fields`, `static`, `off`, `ptr`, `num`, `learn`). Writes go via `game.pm` (pymem). |
| `korribrr/il2cpp.py` | Parses `global-metadata.dat` (v31) + `GameAssembly.dll`; `build_index()` maps `Class -> method -> native VA`; `Code.disasm`. |
| `korribrr/cache.py` | Builds/loads `cache/klass_slots.json` (class slot table) from game files; rebuilt when `GameAssembly.dll` size changes. `ensure()`. |
| `korribrr/gamepath.py` | Finds the KORRIDOR install (running exe → Steam libraries → default paths). |
| `korribrr/live.py` | `Live.read()`: in_level, state (`GAME_STATES`: play/boss/pause/defeat/...), hp, segment/stage, boss. |
| `korribrr/timescale.py` | Finds/writes `Time.timeScale` by disassembling `set_timeScale`. |
| `korribrr/player.py` | Finds/writes `PlayerSettings.baseSpeed` via `Player.Speed` disassembly; exposes the PlayerSettings pointer. |
| `korribrr/hp.py` | `MarkHP`: finds/writes `PlayerSettings.baseHPPerMark`. |
| `korribrr/stats.py` | Pure stat formulas (damage, fire rate, armor, regen, holy CD, max HP), `BONUS_INDEX`, base-vs-modded via `vanilla_totals`, `AppliedTracker`. |
| `korribrr/playerstats.py` | `StatReader`: reads `Player.bonusTypeAmounts`, owned item IDs, run state, PlayerSettings floats for `stats.py`. Read-only. |
| `korribrr/overlay.py` | Render-only tkinter panel on its own daemon thread; caller passes an immutable `OverlayState`. `NullOverlay` when disabled. |
| `korribrr/alert.py` / `alert_window.py` | Low-health detection (pure, `LowHealthAlert`) + sound; layered per-pixel-alpha Win32 popup (must live on the overlay thread). |
| `tests/` | `unittest` suite, one `test_<module>.py` per module, plus `test_gobrr.py`. |
| `tools/_probe_*.py`, `tools/_disasm.txt` | Throwaway read-only probes run against the live game (`python tools\_probe_x.py` from repo root); scratch, not part of the product. |
| `plans/` | Design notes (e.g. `raw_stats.md`). |
| `assets/` | Metal Mania font, `ui_frame.png`, gem icons (white, tinted at runtime), glow, warning `.ogg`. |
| `cache/`, `logs/` | Generated, git-ignored. `logs/gobrr.txt` has speed/stage changes. |

## Conventions and gotchas

- Windows only (ctypes `windll`, `winsound`, Win32 windows). Don't introduce POSIX assumptions.
- Keep game-memory discovery data-driven: offsets come from `Game.off(cls, field)` / metadata, code
  addresses from disassembly patterns. Only shared IL2CPP layout constants (e.g. `KLASS_STATICS=0xb8`,
  `List<T>` `_items +0x10`, `_size +0x18`, array data `+0x20`) are hardcoded.
- Separate pure logic from memory/UI so it stays unit-testable; the overlay must not touch game memory.
- Every value written must be restorable to stock on exit; gem targets are always `multiplier × stock`
  (never compounding).
- Hotkey VK lists must be tuples (`_any_down` iterates them).
- When behaviour or settings change, update `README.md` (user docs) and the `gobrr.py` docstring too.
- Attribution to linygany1/korridor-helper is kept in module docstrings, `README.md` and `NOTICE`.
