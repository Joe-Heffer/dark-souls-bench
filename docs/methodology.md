# Methodology

## What is measured

Whether an agent can defeat Dark Souls Remastered bosses using only what a human player sees, through a standard controller, in real time.

## Episode

1. The harness quits to the title screen, copies the scenario's checkpoint save into the save folder and loads it.
2. It runs the scenario's `entry_actions` (walking through the fog gate) and waits for the boss health bar. The clock starts here.
3. Each step:
   * the harness reads the fight state and captures the screen (1024×576 JPEG);
   * the agent returns 1 to 4 actions;
   * the harness performs them on the virtual gamepad.
4. The attempt ends on a win (victory banner, or boss bar emptied then gone), a death (death banner, or player HP at zero), the scenario time limit, or the step limit.

The game keeps running while the agent decides. Slow agents get hit. The simulator mimics this by advancing its clock by the agent's measured decision time (`--no-simulated-latency` turns this off for debugging).

## Observation

* The latest screenshot, plus earlier ones up to `--frames`.
* The scenario name and a one-paragraph brief.
* HUD text: player HP %, stamina %, Estus flasks left (counted by the harness), boss HP %. Omitted with `--no-hud`.
* The last 8 steps' actions and their HP outcomes.

## Actions

| Action | Controller | Notes |
|---|---|---|
| `move(dir, ms)` | left stick | |
| `roll(dir)` | left stick + A | Also interacts at fog gates. |
| `light_attack` | RB | |
| `heavy_attack` | RT | |
| `block(ms)` | LB held | |
| `parry` | LT | |
| `use_item` | X | Estus is the only item in the standard build's quick slot. |
| `toggle_lock_on` | R3 | |
| `camera(dir, ms)` | right stick | |
| `wait(ms)` | nothing | |

Durations are clamped to 100–1500 ms. Fixed-animation actions block for roughly their animation length so that queued actions do not get dropped by the game's input buffer.

## Scoring

Per attempt: outcome, fraction of boss HP removed (lowest boss HP seen), duration, steps, decision latency p50/p95, tokens, estimated cost, invalid steps (refusals, missing or malformed tool calls; each becomes a `wait`).

Per boss, over k attempts: beaten (any win), pass@1, best and mean damage, fastest win, deaths.

Gauntlet:

* **Bosses beaten** (primary).
* **Score** = 100 × mean over bosses of (1 if beaten else best damage fraction).
* pass@1, mean damage, total deaths, cost, median latency.

Bosses are scored independently from their own checkpoints, so one hard boss does not block later ones.

## Rules for comparable results

* Use the committed `scenarios/gauntlet.yaml` and the standard checkpoint saves (see `saves/README.md`).
* k = 3 attempts per boss.
* Report the model, effort level, `--frames`, and whether `--no-hud` was used. HUD and no-HUD runs are separate tracks.
* The real-time track does not slow or pause the game. Any run that does must be reported separately.
* Game offline, default controls, default HUD, 16:9 resolution, the brightness setting used in calibration.
* Simulator (`--backend mock`) scores are for development only and are not benchmark results.

## Known limitations

* Pixel reading of bars depends on calibration; boss HP for multi-boss fights (Ornstein and Smough, Bell Gargoyles) follows whichever bar sits in the configured region.
* Estus count is tracked from button presses, so a heal interrupted by a hit still counts as used.
* Lock-on is a toggle; agents have to infer from the screen whether they are locked on.
