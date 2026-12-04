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

```
pip install -r requirements.txt
```

## Run

```
python gobrr.py        # 1.25x speed (default)
python gobrr.py 2      # start at 2x
```

Keep the window open. Start the game first or after; the script waits for it. On the first
run it builds `cache\klass_slots.json` from the game files (a few seconds). It rebuilds when
`GameAssembly.dll` changes size (game update).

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

The chosen speed is dropped to 1x (never below your chosen speed) when a boss appears or
your HP falls below 40% of the highest HP seen this level, then restored when it is safe
again. Pressing `+`/`-` at any time cancels the auto-slow and applies your new speed, so you
are always in control.

## Gem multipliers

Applied to the gems the gates hand out, in memory, for every future pickup:

| Gem | Stock | Multiplier | Result |
|---|---|---|---|
| damage (`gem_damage`) | 1 | 1.5x | 1.5 |
| rate of fire (`gem_reload`) | 5% | 1.5x | 7.5% |
| armor (`gem_armor`) | 10 | 3x | 30 |
| regen (`gem_regen`) | 6 | 4x | 24 |
| holy cooldown (`gem_holy`) | 3 | 2x | 6 |

Run it before starting a run. Gems you already hold update on your next pickup.

The target is always multiplier x stock, so restarting the script never compounds the values.

## Troubleshooting

* **"KORRIDOR folder not found"**: start the game, or make sure it is installed in a Steam library.
* **"timeScale unavailable: icall not resolved"**: pause and unpause the game once.
* **Antivirus flags the script**: it reads and writes another program's memory. Use it only if you accept that.

## Tests

The pure logic and the mockable memory paths are covered by `unittest` tests (no game
process needed):

```
python -m unittest discover -s tests -v
```

## Files

* `gobrr.py`: the script.
* `korribrr/`: support package (`gamepath`, `il2cpp`, `timescale`, `memory`, `live`, `cache`).
* `cache/`: generated, ignored by git.
* `logs/`: generated, ignored by git.
* `NOTICE`: upstream license status and attribution.
