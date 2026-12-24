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

While the actions run, the harness watches the screen about five times a second. It drops the actions that are left if the player loses 15% or more of full health since they began, dies, or defeats the boss. The agent then decides again straight away, and its history says what was dropped.

A model that has not replied within `--decision-timeout` (default 10 s) loses the step: it becomes a `wait` and is counted as a timeout.

The game keeps running while the agent decides. Slow agents get hit. The simulator mimics this by advancing its clock by the agent's measured decision time (`--no-simulated-latency` turns this off for debugging).

## Observation

* The current screenshot, plus earlier ones up to `--frames` in total. The earlier ones were taken while the last actions ran, about 0.2 s apart, so that movement can be seen. There are none at the start of a fight, and may be fewer after very short actions.
* The scenario name and a one-paragraph brief.
* HUD text: player HP %, stamina %, Estus flasks left (counted by the harness), boss HP %. Omitted with `--no-hud`.
* The last 8 steps' actions and their HP outcomes.

## Actions

| Action | Controller | Notes |
|---|---|---|
| `move(dir, ms)` | left stick | |
| `roll(dir)` | left stick + B | |
| `light_attack` | RB | |
| `heavy_attack` | RT | |
| `block(ms)` | LB held | |
| `parry` | LT | |
| `use_item` | X | Estus is the only item in the standard build's quick slot. |
| `toggle_lock_on` | R3 | |
| `camera(dir, ms)` | right stick | |
| `wait(ms)` | nothing | |

Campaign mode (below) adds `interact` (A: doors, items, bonfires, fog gates, menu confirm), `sprint(dir, ms)` (left stick with B held), `dpad(dir)` (forward = up, back = down), `open_menu` (Start) and `menu_back` (B). They are not offered in boss fights, so gauntlet results stay comparable. Scenario entry actions use `interact` to walk through the fog gate.

Durations are clamped to 100–1500 ms. Fixed-animation actions block for roughly their animation length so that queued actions do not get dropped by the game's input buffer.

## Scoring

Per attempt: outcome, fraction of boss HP removed (lowest boss HP seen), duration, steps, decision latency p50/p95, tokens, estimated cost, invalid steps (refusals, API errors, missing or malformed tool calls; each becomes a `wait`), timeouts and interrupted steps.

Attempts that end in a harness error (a lost window or gamepad, for example) are reported but left out of every rate. Errors in the agent do not count as harness errors: they cost it a step.

Per boss, over k attempts: pass@1 with a 95% Wilson interval, beaten (any win), best and mean damage, fastest win, deaths.

Gauntlet:

* **pass@1** (primary): the mean over bosses of the share of attempts won.
* **Mean damage**: the mean over bosses of the average share of boss HP removed (1 for a win). It breaks ties, and separates agents that win nothing.
* Bosses beaten (pass@k), and **score** = 100 × mean over bosses of (1 if beaten else best damage fraction).
* Total deaths, cost, median latency, timeouts and invalid steps.

Bosses beaten and the score take the best of k attempts, so they rise with k even if the agent plays no better. An agent that wins 20% of its fights has a 49% chance of beating a boss at k = 3. Compare them only between runs with the same k.

### Intervals

* pass@1 for the gauntlet has a 95% Wilson interval over all attempts. This errs on the wide side when some bosses are harder than others. It is left out if any boss has no scored attempt.
* Mean damage has a 95% bootstrap interval, resampling attempts within each boss. It is too narrow with few attempts, and has no width at all if every attempt on a boss went the same way. Treat it as a guide below about 10 attempts per boss.
* There is no interval for the score, because resampling cannot go above the best attempt seen.
* The intervals cover the luck of repeated attempts at these ten bosses. They say nothing about other bosses.

Bosses are scored independently from their own checkpoints, so one hard boss does not block later ones.

## Rules for comparable results

* Use the committed `scenarios/gauntlet.yaml` and the standard checkpoint saves (see `saves/README.md`).
* At least 10 attempts per boss where the budget allows, and never fewer than 3. State k. With 3 attempts, one win gives an interval of 6% to 79% for that boss.
* Report the model, effort level, `--frames`, `--decision-timeout`, and whether `--no-hud` or `--thinking-summaries` was used. HUD and no-HUD runs are separate tracks.
* The real-time track does not slow or pause the game. Any run that does must be reported separately.
* Game offline, default controls, default HUD, 16:9 resolution, the brightness setting used in calibration.
* Simulator (`--backend mock`) scores are for development only and are not benchmark results.

* Do not compare runs from before and after the changes to motion frames, dropped actions and decision timeouts. Runs with these have `decision_timeout_s` under `agent` in `run.json` for model agents, and `performed` in each step record.

## Campaign (New Game)

A second, separate track: the agent plays from a brand-new character instead of from boss checkpoints.

1. The harness moves the player's save aside (it is backed up and restored at the end), so New Game uses an empty slot.
2. The run starts from the standard character (Knight, no gift, default appearance) in the first cell. This is loaded from `campaign_save` (`saves/new_game.sl2`) if that file exists. Otherwise the character is created by the `menus.new_game` sequence in the backend config, or by a person who then presses Enter to hand over. The clock starts at handover.
3. The agent plays in real time. Dying returns the character to the last bonfire and does not end the run.
4. The run ends at the time budget (`--budget`, default 2 hours), the step limit or the cost cap (`--max-cost`).

The agent's observation is the same as in the gauntlet. It also sees running totals of bosses defeated and deaths, and model agents keep a short notes scratchpad between steps.

**Scoring.** Bosses defeated within the budget is the headline number; ties are broken by the sum of the times of the kills (sooner is better). Deaths, cost, latency and invalid steps are diagnostics. Each kill and death is logged in `events.jsonl` with the frame on screen when it was detected, so kills can be checked by eye.

**Detection.** From pixels only. A kill counts when the gold victory banner appears shortly after a nearly empty boss bar, or when a nearly empty boss bar disappears while the player is alive. The boss-bar condition stops banners such as "BONFIRE LIT" counting as kills. A death counts when the "YOU DIED" banner appears. Each kind of event has a cooldown (`campaign_event_cooldown_s`, default 15 s) so one banner counts once. Boss names are not read.

Campaign results are reported in their own table and never combined with gauntlet scores. Report the budget along with the settings listed below.

## Known limitations

* Hits are spotted from two low readings of the health bar in a row, so the actions stop up to about half a second after the blow, and a hit during a very short action may be missed. A hit that lands before the first reading is not noticed.
* Pixel reading of bars depends on calibration; boss HP for multi-boss fights (Ornstein and Smough, Bell Gargoyles) follows whichever bar sits in the configured region.
* Estus count is tracked from button presses, so a heal interrupted by a hit still counts as used.
* Lock-on is a toggle; agents have to infer from the screen whether they are locked on.
* Campaign kill detection needs a boss health bar; a boss killed without one (or whose bar sits outside the calibrated region) is not counted. Check `events/` frames against the recording when it matters.
