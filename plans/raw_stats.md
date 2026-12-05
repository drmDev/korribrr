# Raw stat rows (base vs modded) - plan

Status: IMPLEMENTED. korribrr/stats.py, korribrr/playerstats.py, the gobrr.py wiring and the
overlay rows are in; 221 tests pass. Verified against a paused game (6 / 5 / 12 / 15 / 14 / 900).
A value can lag one stage until the next pickup because the game caches its totals list.

## Goal

Replace the multiplier-only gem rows with the player's actual stats, base game value vs the value
with the mod applied: Damage, Fire rate, Armor, Regen, Holy cooldown, Max HP. No multiplier text.

## How the game and the upstream helper get these values

- The game does not store computed stats. `Player` has static methods `Damage()`, `Armor()`,
  `Regen()`, `ReloadSpeed()`, `ReloadTime()`, `HolyCooldown()`, `MaxHP()` that recompute on demand.
  Each one sums bonuses with `T(x) = Player.TotalAmountFromBonusType(x)` and adds `PlayerSettings` bases.
- The upstream helper never reads live stats either. `tools/builder.py stats()` re-implements those
  formulas (read from the disassembly, written up in `FORMULAS.md`) over the player's item list and
  `PlayerSettings`.
- `TotalAmountFromBonusType` (disassembled): loads `Player` statics `+0x48` (`bonusTypeAmounts`) and
  tail-calls a generic with `(list, int index)`. So `bonusTypeAmounts` is a `List<float>` indexed by
  the `BonusType` enum value. Our earlier probe only identified the class; it never read the elements.
  The live totals are `_items` (+0x10) -> float array (data +0x20) -> `[BonusType]`.

## Your numbers reconcile with the formulas (no missing term)

Computed on the MODDED amounts (gem stock x configured multiplier), not the catalog stock amounts.
My earlier "missing regen term" was me summing stock amounts.

| Stat | Formula input | Result |
|---|---|---|
| Damage 7 | 6 base + 1 damage gem 1 x 1.05 = 7.05, rounded | 7 |
| Fire rate 5.5/s | baseReloadSpeed 1 / baseReloadTime 0.2 = 5; 2 reload gems 5 x 1.0 -> x1.10 | 5.5 |
| Regen 39 | 12 base + 3 regen gems 6 x 1.5 = 27 | 39 |
| Armor 15 | 1 armor gem 10 x 1.5 | 15 |
| Holy cooldown 14 | baseHolyCooldown 14, no holy gem yet | 14 |
| Current paused state | no gems except 1 armor | 6 / 5 / 12 / 15 / weight 0 / 14 |

Open: `Player.HolyCooldown()` is not in FORMULAS.md. Disassemble it before computing the holy row.

## Design

- Pure module `korribrr/stats.py` (no memory access): `compute_stats(totals, settings, ctx)` returns
  Damage, fire rate, Armor, Regen, Holy cooldown, Max HP. Ported from `builder.stats()` (keep its
  rounding). Temporary effects (boss x3.5 fire rate, x3 regen, epiphany, holy active, bloodlust stacks)
  are excluded and the panel shows the build stat.
- Modded value = formulas over the LIVE totals list (what the game applies).
- Base value = formulas over vanilla totals = live totals with each owned gem's contribution replaced
  by its stock amount: `vanilla[t] = live[t] - sum(count_g * (current_g - stock_g))`. Gem counts come from
  `GameSave.itemIDs` (suffix-normalised, e.g. `gem_armor`, `rune_burst-permanent`).
- Staleness check (probe): the game caches totals. Compare the live list with the sum of current
  `ItemConfig` bonus amounts over the owned items. If equal, the subtraction above is exact. If not,
  compute both sides from the item list instead.
- Inputs: `PlayerSettings` floats via `player.settings_pointer` + `Game.off(...)`
  (baseDamage, baseReloadTime, baseReloadSpeed, baseRegen, baseHP, baseHolyCooldown); `GameSave`
  gold/marks/currentStage/hp; `SaveFile.teeth`.
- BonusType indexes: embed the few needed name -> int values (from upstream `catalog.json` enums),
  and assert at runtime against the gem `ItemConfig` bonus type ints already read by `gobrr.bonuses()`.
  On mismatch hide the stat rows (no fabricated values).
- Refresh when item count, gold, marks, stage or the totals list change (also while paused); not every frame.
- OverlayState carries `stat_rows = ((label, base, modded, unit), ...)`; overlay stays render-only.
- Rendering: `base -> modded`; equal values show once. Colors as before: base muted, higher gold, lower blue.
  No `(1.50x)` text. Heading becomes STATS (these are totals, not gem rewards). Mark HP row stays as a
  raw `base -> modded` line.
- Fallback when anything is unavailable: hide the stat rows, never show a guess.

## Steps

1. Probe A (read-only, game paused): dump `Player` statics `+0x48` as `List<float>`; print non-zero
   entries by index; compare against owned-item sums (current and stock); confirm indexes via gem types.
2. Probe B: run upstream `tools/il2cpp_code.py Player HolyCooldown ReloadSpeed ReloadTime Regen Armor Damage MaxHP`
   (it labels `TotalAmountFromBonusType(<name>)` using upstream `catalog.json`); record the holy formula.
3. Write `korribrr/stats.py` + `tests/test_stats.py` using the numbers above as fixtures.
4. Live reader for totals, owned items, settings, game save fields; wire into the `gobrr.py` loop.
5. Extend `OverlayState` + `overlay.py` rendering; update tests and README.
6. Verify against the game: paused state first (6 / 5 / 12 / 15 / 14), then the 7 / 5.5 / 39 state.
7. Delete `tools/_probe_*.py`.

## Still open from earlier (needs the user)

- Ctrl+C shutdown: `Tcl_AsyncDelete` message still appears, shorter hang. Needs another look after the stat work.
- Enemy HP test with `mark_multiplier = 1.0`: user is still testing.
