# Checkpoint saves

Each scenario loads a save file named in `scenarios/gauntlet.yaml` (for example `asylum_demon.sl2`) from this folder. Save files are not committed (`*.sl2` is in `.gitignore`); make them once on your own copy of the game, or use a set shared by whoever maintains the leaderboard so results stay comparable.

## Standard character

All checkpoints use the same character so that bosses differ, not builds:

* Class: Knight, gift: none, default appearance.
* Equipment: Knight's starting gear (Longsword, Tower Kite Shield, Knight set). Upgrade the Longsword to the level noted below.
* Levels: as noted below, spent on Vitality and Endurance only.
* Quick item slot: Estus Flask only. No spells, no rings, no consumables.
* Humanity: hollow (no summons).

| Scenario | Soul level | Weapon | Estus |
|---|---:|---|---:|
| asylum_demon | 9 | Longsword +0 | 5 |
| taurus_demon | 12 | Longsword +0 | 5 |
| bell_gargoyles | 15 | Longsword +3 | 5 |
| capra_demon | 18 | Longsword +4 | 5 |
| gaping_dragon | 22 | Longsword +5 | 5 |
| moonlight_butterfly | 22 | Longsword +5 | 5 |
| iron_golem | 30 | Longsword +8 | 5 |
| ornstein_and_smough | 35 | Longsword +10 | 5 |
| four_kings | 40 | Longsword +12 | 5 |
| gwyn | 45 | Longsword +15 | 5 |

The table is a starting proposal; change it if needed, but record the version used with any published results.

## Making the campaign save

`dsbench campaign` starts from `new_game.sl2` if it is here. Make it once:

1. Without the file here, run `uv run dsbench campaign --backend dsr --launch --agent scripted --budget 1m`. This moves your own save aside.
2. When it asks for the character, set *System → Network settings → Launch setting* to offline, then create the standard character and skip the cutscenes.
3. Without moving, quit to the title screen (this saves the game) and run `uv run dsbench game keep-save new_game` in another terminal.
4. Press Ctrl+C in the first terminal. The game closes and your own save is restored.

The save also holds the game's options, so leave the HUD on.

## Making a checkpoint

1. Play to the boss with the standard character and rest at the nearest bonfire.
2. Walk to the fog gate and stand directly in front of it, facing it.
3. Quit to the title screen (this saves the game).
4. Copy `Documents\NBGI\DARK SOULS REMASTERED\<id>\DRAKS0005.sl2` here as `<scenario_id>.sl2`. On Linux the folder is inside the Proton prefix: `<Steam library>/steamapps/compatdata/570940/pfx/drive_c/users/steamuser/Documents/NBGI/DARK SOULS REMASTERED/<id>/`.
5. The character must be in save slot 1.

For the Asylum Demon, make the save at the upper fog gate used to return after the first escape; the boss is below the ledge beyond it. For the Four Kings, stand at the edge of the drop into the Abyss with the Covenant of Artorias equipped (the one permitted ring).
