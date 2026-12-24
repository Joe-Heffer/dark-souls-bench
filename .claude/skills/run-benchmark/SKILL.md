---
name: run-benchmark
description: Start, check or stop a Dark Souls Bench run on the real game (`dsbench run` or `dsbench campaign` with `--backend dsr`). Use when asked to run a benchmark, get the game ready, or see how a run is going.
---

# Running a benchmark on the real game

The harness launches the game, loads the save, plays, quits, closes the game and restores the player's save. **Do not steer menus or take screenshots.**

1. `uv run dsbench game status` prints one line. `campaign_save=no`: see "Making the campaign save" in `saves/README.md`; it is needed once.
2. If the game is open, it must be closed first. It may be the user's own session, so ask, then `uv run dsbench game close`.
3. Start the run as a background task, with its output in a file and no `timeout` (killing it can leave the benchmark's save in place):

   ```bash
   uv run dsbench campaign --backend dsr --launch --agent openrouter --model <id> --effort low --budget 10m
   ```

   For boss fights use `run --only <scenario>`; each needs its checkpoint in `saves/`.
4. Wait for the task to finish; do not poll. If asked for progress, use `dsbench game status`.
5. Report the last lines of the output. Check that `status` then says `save=player`.

To stop early, send Ctrl+C (`SIGINT`) to the `dsbench` process and let it finish cleaning up.

| `game=` | Meaning |
|---|---|
| `closed`, `starting`, `title` | As named |
| `in_play` | Health bar visible; `hp`, `stamina` and any `boss` follow |
| `other` | Logos, loading, a menu or a cutscene, or the HUD is off |

Only if a run fails and the output does not explain it: `uv run dsbench calibrate --seconds 1` and look at one image. To play the game outside a benchmark, use the `dsr-xray` skill.
