# korribrr

Speed control and gate gem multipliers for KORRIDOR (Unity, IL2CPP), in one script: `gobrr.py`.

> **Fork notice.** This project is a fork of
> [linygany1/korridor-helper](https://github.com/linygany1/korridor-helper) by **linygany1**
> (KORRIDOR Helper). The memory reader, IL2CPP method lookup, game-path detection, the
> Unity time-scale finder and the class-slot cache are derived from that project and trimmed
> to what `gobrr.py` needs. Huge thanks to linygany1 for the groundwork.
> The upstream repository has no license file; permission is being sought. See [NOTICE](NOTICE).

**Unlike the upstream helper, which only reads game memory, `gobrr.py` writes to it.**
Use it for your own single-player fun and testing. It is not affiliated with the game's developers
or with the upstream author.

## Requirements

* Windows 10 or 11 (64-bit)
* Python 3.11+
* KORRIDOR on Steam, running (windowed or borderless)

## Install

On Windows, double-click `gobrr.bat`. It finds Python 3, installs the requirements if
needed, and starts with the default speed. If Python 3 is not installed it says so and
stops.

To run it yourself:

```
pip install -r requirements.txt
```

## Run

```
gobrr.bat              # double-click, or run for the default speed
python gobrr.py        # 1.25x speed (default)
python gobrr.py 2      # start at 2x
```

Keep the window open. Start the game first or after; the script waits for it. No manual
data extraction is needed: on the first run it builds `cache\klass_slots.json` from the game
files (a few seconds) and rebuilds it when `GameAssembly.dll` changes size (game update).

## Settings

`gobrr.ini` holds the twiddled values: game speed (`[speed]`), player movement speed
(`[movement]`) and gem multipliers (`[gems]`). Edit it and restart the script.

## Keys

| Key | Action |
|---|---|
| `+` / `=` (also Shift+`=`) | speed up by 0.25x |
| `-` | speed down by 0.25x |
| Ctrl+C | quit; restores 1x speed and the stock gem values |

Speed changes are printed and appended to `logs\gobrr.txt`. Keys are polled on a fast
background thread, so `+`/`-` respond immediately even while the script is reading memory.

Speed is applied during normal play and boss fights; pause and selection screens are left to the game.

## Auto-slow

When a boss appears or your HP falls below 40% of the highest HP seen this level, the speed
is reset to 1.25x. From there `+`/`-` adjust normally, and the speed stays where you leave it
when the danger passes.

## Movement speed

The player's base side-to-side speed (`PlayerSettings.baseSpeed`) is raised to 1.5x while
the script runs and restored on Ctrl+C.

## Overlay

With `[overlay] enabled = true` in `gobrr.ini`, a small click-through panel shows over the
game during a run: the current speed (with a `+ / -` hint and an `auto-slow` indicator), the
movement multiplier, and the stage's gem multipliers. It is styled as a blackened-stone
dungeon plaque with iron framing, an ember glow and bone/gold text, using the bundled Metal
Mania font (loaded privately at startup, so no install is needed). Press `v` to toggle it.
`left` and `top` set its position as a fraction of the game window. It hides on pause, when
the game is minimized or unfocused, and closes with the script. It needs tkinter (included
with the standard Python installer) and works in windowed or borderless mode, not exclusive
fullscreen.

## Gem multipliers

Gem rewards scale with the stage. Each gem has a starting multiplier (stage 1) and a
per-stage increment, both in `gobrr.ini`:

    effective = start + (stage - 1) * increment

For example, `damage = 1.0` with `damage_increment = 0.25` gives 1.00x, 1.25x, 1.50x,
1.75x, 2.00x on stages 1-5. A zero increment keeps the starting multiplier. The target is
always multiplier x stock, so values never compound, and a new run starts again at stage 1.

| Gem | Stock |
|---|---|
| damage (`gem_damage`) | 1 |
| rate of fire (`gem_reload`) | 5% |
| armor (`gem_armor`) | 10 |
| regen (`gem_regen`) | 6 |
| holy cooldown (`gem_holy`) | 3 |

Run it before starting a run. Gems you already hold update on your next pickup.

## Troubleshooting

* **"game data not ready: KORRIDOR folder not found"**: install KORRIDOR via Steam or start it once; the cache is built automatically.
* **"timeScale unavailable: icall not resolved"**: pause and unpause the game once.
* **Antivirus flags the script**: it reads and writes another program's memory. Use it only if you accept that.

## Tests

The pure logic and the mockable memory paths are covered by `unittest` tests (no game
process needed). Double-click `tests\run_tests.bat`, or run:

```
python -m unittest discover -s tests -v
```

## Files

* `gobrr.bat`: double-click launcher (finds Python 3, installs requirements, runs the script).
* `gobrr.ini`: editable settings (speed, movement, gem multipliers).
* `gobrr.py`: the script.
* `korribrr/`: support package (`gamepath`, `il2cpp`, `timescale`, `memory`, `live`, `player`, `cache`, `overlay`).
* `tests/`: `unittest` suite and `run_tests.bat`.
* `cache/`: generated, ignored by git.
* `logs/`: generated, ignored by git.
* `NOTICE`: upstream license status and attribution.
