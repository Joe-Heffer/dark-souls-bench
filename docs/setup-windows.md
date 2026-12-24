# Running on the real game (Windows)

## Requirements

* Windows 10 or 11, a copy of *Dark Souls Remastered* (Steam).
* [ViGEmBus](https://github.com/nefarius/ViGEmBus/releases) driver, used by `vgamepad` to create a virtual Xbox 360 controller.
* Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```powershell
git clone https://github.com/joe-heffer/dark-souls-bench
cd dark-souls-bench
uv sync --extra claude --extra windows
```

## Game settings

* Play **offline**: disconnect from the network or set *Launch Setting* to *Offline*. The harness does not write game memory, but there is no reason to be online.
* Windowed or borderless, 16:9 (e.g. 1920×1080).
* Default controller layout, default HUD (*Display: On*).
* Keep any physical controller unplugged so it does not conflict with the virtual one.

## Checkpoint saves

Put the checkpoint `.sl2` files in `saves/` (see [`saves/README.md`](https://github.com/Joe-Heffer/dark-souls-bench/blob/main/saves/README.md)). The harness copies them over `Documents\NBGI\DARK SOULS REMASTERED\<id>\DRAKS0005.sl2`, after backing up your own save as `DRAKS0005.sl2.dsbench-backup`. It restores your save when the run ends. If a run crashes, restore it by hand by renaming the backup.

## Calibrate

Start the game, load any save and stand in a boss fight (or anywhere with the boss bar visible), then:

```powershell
uv run dsbench calibrate
```

This writes `calibration/screen.png` and `calibration/regions.png` (boxes drawn over the regions read for HP, stamina, boss HP and the banners) and prints live readings for 30 seconds. Take some damage and hit the boss to check the numbers move. If a box is off, copy `src/dsbench/backends/dsr/config.yaml`, adjust `pixels.regions`, and pass it with `--dsr-config my-config.yaml`.

## First-run checklist

These parts are written against the default game layout but have not yet been confirmed on a real install:

1. `dsbench calibrate` shows HP, stamina and boss HP tracking the bars.
2. The window title in `config.yaml` matches (`DARK SOULS™: REMASTERED`).
3. `menus.quit_to_title` reaches the title screen, and pressing A from there loads slot 1. Adjust the button list and waits if not.
4. `entry_actions` for each scenario walks through the fog gate and the boss bar appears.
5. A full attempt with the scripted agent ends with the right outcome:
   ```powershell
   uv run dsbench run --backend dsr --agent scripted --only asylum_demon --attempts 1 --save-frames -v
   ```
6. Then a model run:
   ```powershell
   uv run dsbench run --backend dsr --agent claude --only asylum_demon --attempts 1
   ```

Start each run with the game at "Press any button" and its window in front, or use `--launch` (untested on Windows). Do not touch the mouse or keyboard while it runs.

## Optional: memory reading

For exact HP numbers, set `state_source: memory` and fill in the pointer chains under `memory:` in your config for your game version. They are read-only, and anything not configured falls back to pixels. `dsbench calibrate` prints the memory values next to the pixel readings so you can compare.
