# Reading the player's stats from game memory

This document describes how KORRIDOR's live player stats are read from the running game, as
implemented in `korribrr/playerstats.py` (reader), `korribrr/stats.py` (formulas), and the
supporting `korribrr/memory.py`, `korribrr/il2cpp.py`, `korribrr/player.py`. Everything is
read-only. Nothing in the game is hardcoded by address: every location is resolved by name at
runtime from the game's own metadata.

## 1. Why stats are computed, not read

KORRIDOR does not store the computed player stats (damage, armor, regen, cooldowns) as fields.
The `Player` class recomputes them on demand with static methods such as `Damage()`, `Armor()`,
`Regen()`, `ReloadTime()`, `HolyCooldown()` and `MaxHP()`. Each one reads:

- its base numbers from the `PlayerSettings` ScriptableObject, and
- bonus totals from `Player.TotalAmountFromBonusType(bonusType)`.

So the reader collects the inputs and reruns the same formulas.

## 2. Resolving objects and fields by name

Memory access is through `korribrr/memory.py` (`Game`):

1. `Game(cache)` attaches to `KORRIDOR.exe`, finds `GameAssembly.dll`, and rebases the cached
   class-slot addresses (`cache/klass_slots.json`, rebuilt when the DLL size changes).
2. `game.klass(name)` returns the IL2CPP `Il2CppClass*` for a managed class, found through the
   class slots. `game.static(cls, field)` returns the address of a static field.
3. `game.off(cls, field)` returns a field's offset, read from the metadata field table
   (`FieldInfo.offset`), walking parent classes.
4. `game.learn(obj)` registers the class of a live object from its header. Call it before reading
   fields of an object. Skipping it returned garbage in an earlier probe.
5. `game.ptr`, `game.num`, `game.read_string`, `game.read_list_ptrs`, and `game.read_array` read
   the typed values, using the managed layouts noted below.

## 3. The inputs and where they live

| Input | Location | How it is read |
|---|---|---|
| Owned items | `Data.saveFile` (static) -> `SaveFile.currentGameSave` -> `GameSave.itemIDs` | `game.static('Data','saveFile')`, `game.ptr(..., 'SaveFile', 'currentGameSave')`, `game.ptr(..., 'GameSave', 'itemIDs')`; `List<string>` read by `read_list_ptrs` then `read_string` |
| Run state | `GameSave.gold`, `GameSave.marks`, `GameSave.currentStage`, `SaveFile.teeth` | `game.num(obj, cls, field, kind)` |
| Live bonus totals | `Player` static `bonusTypeAmounts` | `game.read_u64(game.static('Player','bonusTypeAmounts'))` gives a `List<float>` |
| Base numbers | `PlayerSettings` instance | Found through `player.settings_pointer()` (the static path `Player.Speed` uses); offsets from `game.off('PlayerSettings', name)` |

The bonus totals list is a managed `List<float>`:

- `_items` at `+0x10` points to the backing array,
- `_size` at `+0x18` is the count,
- the float array's data starts at `+0x20`.

Each index is a `BonusType` enum value (the upstream `catalog.json` maps names to numbers; there are
135 named types and the live array is 256 floats long). Verified on a live run: the armor total at
index 14 read the modded value 15 while one armor gem was owned.

## 4. The `PlayerSettings` values used

Offsets are resolved by name; these are the stock values in the upstream `player_settings.json`:

| Field | Stock |
|---|---|
| `baseDamage` | 6.0 |
| `baseReloadTime` | 0.2 |
| `baseReloadSpeed` | 1.0 |
| `baseRegen` | 12.0 |
| `baseHP` | 600.0 |
| `baseHolyCooldown` | 14.0 |
| `baseHPPerMark` | 10.0 |

## 5. The formulas

These follow `Player.Damage`, `Player.ReloadSpeed`/`ReloadTime`, `Player.Armor`, `Player.Regen`,
`Player.HolyCooldown` and `Player.MaxHP` as disassembled from `GameAssembly.dll`. `T(x)` is the
total for bonus type `x` from the list above.

- Armor = round((T(armor) + gold/1000 * T(goldToArmor)) * (1 + T(armorMultiplier)/100))
- Damage = max(1, round((baseDamage + T(baseDamage) + round(weight/10 * T(weightDamage))
  + round(armor / T(baseDamagePerArmor))) * (1 + T(damageMultiplier)/100) + gold/1000 * T(goldToDamage)))
- Shots per second = 1 / ReloadTime, where ReloadTime = baseReloadTime / (baseReloadSpeed *
  ReloadSpeedMultiplier * (1 + T(fireRateMultiplier)/100) / (1 + weight/100))
  and ReloadSpeedMultiplier = 1 + (T(fireRate) + gold/1000 * T(goldToFireRate)) / 100
- Regen = max(0, baseRegen + T(regen) + gold/1000 * T(goldToRegen)) * (1 + T(regenMultiplier)/100)
  / (1 + T(regenSlow)/100)
- HolyCooldown = max(0.5, baseHolyCooldown / (1 + T(holyCooldown)/100))
- MaxHP = (baseHP + T(maxHPPerLevel) * (stage + 1) + max(1, baseHPPerMark + T(hpPerMark)) * marks
  + 10 * teeth) * max(1e-5, 1 + T(healthMultiplier)/100)

Temporary effects are excluded on purpose: boss-fight multipliers (fire rate x3.5, regen x3), the
epiphany altar multipliers, active holy and bloodlust stacks, and the full/low HP bonuses. The
values are the steady-state build figure.

## 6. Base versus modded

- **Modded** uses the totals the game holds now.
- **Base** removes gobrr's change: for each owned gem, its current bonus amount is replaced with its
  stock amount in the totals. The gem amounts are read from each gem's `ItemConfig` bonuses
  (`R.itemConfigByID`, `ItemConfig.bonuses[]`, `Bonus.amount`).

The game rebuilds `bonusTypeAmounts` only when the owned items change. `AppliedTracker` therefore
remembers the gem amounts that were in effect at the last rebuild (keyed on the totals and owned
gems) and subtracts those, so a stage change that rewrites the gem amount does not misstate the base
until the next pickup.

## 7. Gem item IDs

The game names the fire-rate gem `gem_reload` in items and `ItemConfigByID`. Code that keys on
`gem_rate_of_fire` must map `gem_reload` to it (see `GAME_GEM_ALIAS` in `gobrr.py`).

## 8. Failure behaviour

Any missing piece (save not loaded, `PlayerSettings` not found, field offset missing, totals list
empty, odd gem amounts) makes the reader return nothing, and the overlay hides the stat rows. Values
are never guessed.

## 9. Writing (not implemented)

Nothing here writes the stats. The only writes gobrr makes are the gem `ItemConfig` bonus amounts
and `PlayerSettings` floats (speed and HP per mark), through `pymem` at addresses resolved as above.
Stats themselves are recomputed by the game, so a stat cannot be set directly; changing its inputs
(gem amounts, `PlayerSettings`) is the only way to change it.
