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
4. The attempt ends on a win (victory banner, or boss bar emptied then gone), a death (death banner with an empty health bar, or player HP at zero), the scenario time limit, or the step limit.

While the actions run, the harness watches the screen about five times a second. It drops the actions that are left if the player loses 15% or more of full health since they began, dies, or defeats the boss. The agent then decides again straight away, and its history says what was dropped.

A model that has not replied within `--decision-timeout` (default 10 s) loses the step: it becomes a `wait` and is counted as a timeout.

The game keeps running while the agent decides. Slow agents get hit. The simulator mimics this by advancing its clock by the agent's measured decision time (`--no-simulated-latency` turns this off for debugging).

## Observation

* The current screenshot, plus earlier ones up to `--frames` in total. The earlier ones were taken while the last actions ran, about 0.2 s apart, so that movement can be seen. There are none at the start of a fight, and may be fewer after very short actions.
* The scenario name and a one-paragraph brief.
* HUD text: player HP %, stamina %, Estus flasks left (counted by the harness), boss HP %. Omitted with `--no-hud`.
* The last 20 steps' actions and their HP outcomes (8 with `--no-assistance`), including why any action could not be used.
* The general help described under [Assistance](#assistance).

## Assistance

Every model gets the same help, in the same words. It is meant to stop a run being decided by a misread prompt or a repeated mistake, not to play the game for the model. The text is in [`assist.py`](https://github.com/Joe-Heffer/dark-souls-bench/blob/main/src/dsbench/assist.py).

* **General tips** in the system prompt, such as that glowing orange writing on the ground is a message and not an item, and to look around when lost. There are no directions, walkthroughs or boss strategies.
* **Stuck notes**, sent only when they apply:
  * campaign: the view has barely changed over 2 or more attempts in a row to move or turn;
  * campaign: `interact` was used in 5 or more of the last 8 steps;
  * any fight: 4 or more attacking steps in a row did not lower the boss's health.
* **Longer history**: 20 steps instead of 8. In a campaign, it also marks steps where the view barely changed.

Stuck notes use only the screenshots, the agent's own actions and the health bars. They never use the game's memory. "Barely changed" compares two tiny greyscale copies of the screenshots, leaving out the middle, where the character is. The limit was set from one screenshot of the real game and errs towards saying nothing. Each step records the measured change (`view_change`) so that it can be checked.

`run.json` records the help as `assistance`: a version number, or 0 for `--no-assistance`. **Runs with different values are separate tracks**, and reports rank them in separate tables. The version goes up whenever the wording or the rules change. Tune the help on one boss or area, then leave it alone before testing the others.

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

`move` and `sprint` with direction `none` go forward; `camera` and `dpad` need a direction. If one action in a reply is not valid, the ones before it are performed, and it and the ones after it are dropped. The agent's history says why. If there is no valid action to start with, the step becomes a `wait` and counts as invalid. These rules apply with and without assistance.

Durations are clamped to 100–1500 ms. Fixed-animation actions block for roughly their animation length so that queued actions do not get dropped by the game's input buffer.

## Scoring

Per attempt: outcome, fraction of boss HP removed (lowest boss HP seen), duration, steps, decision latency p50/p95, tokens, estimated cost, invalid steps (refusals, API errors, missing or malformed tool calls; each becomes a `wait`), timeouts and interrupted steps.

Attempts that end in a harness error (a lost window or gamepad, for example) are reported but left out of every rate. Errors in the agent do not count as harness errors: they cost it a step.

A failed API call (no credit, a rejected key, a rate limit, a server or network error) also costs a step, but the harness stops the run after 20 of them with no reply from the model in between, counted across attempts. Refusals, unusable replies and timeouts are not failed calls. A reply resets the count and a timeout leaves it as it is. An attempt in which calls failed and the model never replied is a harness error. A run stopped this way has the status `failed` and is not ranked. Attempts that had some replies keep their outcome, so check `invalid_steps` for those just before a stop.

Per boss, over k attempts: pass@1 with a 95% Wilson interval, beaten (any win), best and mean damage, fastest win, deaths.

Gauntlet:

* **Score (0–100%, headline)**: 100 × mean over bosses of the average attempt score, where a win scores `1` and any other attempt scores half the boss HP removed (`0.5 × damage`). Equivalently, `100 × (pass@1 + mean_damage) / 2`. It is *k*-invariant: `0%` means no damage and no wins, `0%–50%` separates partial progress without kills, `50%–100%` reflects consistent wins, and `100%` means beating every boss on every attempt.
* **pass@1**: the mean over bosses of the share of attempts won.
* **Mean damage**: the mean over bosses of the average share of boss HP removed (1 for a win).
* **Bosses beaten (pass@k)**: bosses beaten in any attempt.
* Total deaths, cost, median latency, timeouts and invalid steps.

Bosses beaten takes the best of k attempts, so it rises with k even if the agent plays no better. An agent that wins 20% of its fights has a 49% chance of beating a boss at k = 3. Compare it only between runs with the same k.

### Intervals

* **Score** and **Mean damage** have 95% bootstrap intervals, resampling attempts within each boss. They are too narrow with few attempts, and have no width at all if every attempt on a boss went the same way. Treat them as a guide below about 10 attempts per boss.
* **pass@1** for the gauntlet has a 95% Wilson interval over all attempts. This errs on the wide side when some bosses are harder than others. It is left out if any boss has no scored attempt.
* The intervals cover the luck of repeated attempts at these ten bosses. They say nothing about other bosses.

Bosses are scored independently from their own checkpoints, so one hard boss does not block later ones.

## Rules for comparable results

* Use the committed `scenarios/gauntlet.yaml` and the standard checkpoint saves (see `saves/README.md`).
* At least 10 attempts per boss where the budget allows, and never fewer than 3. State k. With 3 attempts, one win gives an interval of 6% to 79% for that boss.
* Report the model, effort level, `--frames`, `--decision-timeout`, the assistance version, and whether `--no-hud` or `--thinking-summaries` was used. HUD and no-HUD runs are separate tracks.
* The real-time track does not slow or pause the game. Any run that does must be reported separately.
* Game offline, default controls, default HUD, 16:9 resolution, the brightness setting used in calibration.
* Simulator (`--backend mock`) scores are for development only and are not benchmark results.

* Do not compare runs from before and after the changes to motion frames, dropped actions and decision timeouts. Runs with these have `decision_timeout_s` under `agent` in `run.json` for model agents, and `performed` in each step record.
* Do not compare runs from before assistance was added, which have no `assistance` in `run.json`, with later ones. The action format and notes have changed even with `--no-assistance`.

## Campaign (New Game)

A second, separate track: the agent plays from a brand-new character instead of from boss checkpoints.

1. The harness moves the player's save aside (it is backed up and restored at the end), so New Game uses an empty slot.
2. The run starts from the standard character (Knight, no gift, default appearance) in the first cell. This is loaded from `campaign_save` (`saves/new_game.sl2`) if that file exists. Otherwise the character is created by the `menus.new_game` sequence in the backend config, or by a person who then presses Enter to hand over. The clock starts at handover.
3. The agent plays in real time. Dying returns the character to the last bonfire and does not end the run.
4. The run ends at the time budget (`--budget`, default 2 hours), the step limit or the cost cap (`--max-cost`).

The agent's observation is the same as in the gauntlet. It also sees running totals of bosses defeated and deaths, and model agents keep a notes scratchpad (up to 1500 characters) between steps. Empty notes in a reply keep the old ones, so a model need not spend time rewriting them. Decision models cannot write, so their notes stay empty.

**Scoring.** Bosses defeated within the budget is the headline number; ties are broken by the sum of the times of the kills (sooner is better). Runs that defeat no boss are ranked by how many milestones they reached (**bonfire lit**, **boss reached**), then by how soon. Milestones make no difference to runs with a kill. Deaths, cost, latency and invalid steps are diagnostics. Each kill, death and first milestone is logged in `events.jsonl` with the frame on screen when it was detected, so kills can be checked by eye.

**Progress diagnostics.** Reported beside the ranking to describe runs it treats alike, such as two with no kill. They take no part in it.

* **Best boss damage**: the largest share of a boss’s health removed, from 0% to 100% (a kill).
* **Boss encounters**: times a boss bar came up. A bar that returns within 30 s with no death or kill between is the same encounter.
* **Longest life**: the longest stretch without dying.
* **Deaths per hour**.
* **Blocked moves**: the share of attempts to move or turn, outside boss fights, after which the view had barely changed (see [Assistance](#assistance)).

A boss bar must be read on two steps in a row to count, and damage is the smaller of the two readings.

**Detection.** From pixels only. A kill counts when the gold victory banner appears shortly after a nearly empty boss bar, or when a nearly empty boss bar disappears while the player is alive. The boss-bar condition stops banners such as "BONFIRE LIT" counting as kills. A death counts when the "YOU DIED" banner appears and the player's health bar is empty, because red scenery can look like the banner. A boss bar must be one unbroken, thin run of red, and must have read at least half full before it counts towards a kill or towards reaching a boss. Each kind of event has a cooldown (`campaign_event_cooldown_s`, default 15 s) so one banner counts once. Boss names are not read.

A boss counts as reached once its health bar has stayed up for 2 seconds, or it has been defeated. A bonfire counts as lit when gold banner text appears with no boss fight or kill in the last 30 seconds. The gold has to be spread across the banner area, so that a flame does not count.

Campaign results are reported in their own table and never combined with gauntlet scores. Report the budget along with the settings listed under [Rules for comparable results](#rules-for-comparable-results).

## Known limitations

* Hits are spotted from two low readings of the health bar in a row, so the actions stop up to about half a second after the blow, and a hit during a very short action may be missed. A hit that lands before the first reading is not noticed.
* Pixel reading of bars depends on calibration; boss HP for multi-boss fights (Ornstein and Smough, Bell Gargoyles) follows whichever bar sits in the configured region.
* The milestones have not been checked against the real game. The screen is not watched while a model thinks, so a slow model's "BONFIRE LIT" banner can be missed, and another gold banner such as "HUMANITY RESTORED" could count as a bonfire. Check the frames in `events/`.
* There is no milestone for leaving the first cell. Nothing on the screen marks it reliably, and the benchmark must not use `xray`. A model that never leaves the cell and one that gets lost soon after score the same.
* Campaign progress diagnostics have not been checked against the real game. They are read once per step, so a slow agent gets fewer readings and a boss fight shorter than two steps is missed unless it ends in a kill. A still view can count as a blocked move when nothing is in the way.
* Estus count is tracked from button presses, so a heal interrupted by a hit still counts as used.
* Lock-on is a toggle; agents have to infer from the screen whether they are locked on.
* Campaign kill detection needs a boss health bar; a boss killed without one (or whose bar sits outside the calibrated region) is not counted. Check `events/` frames against the recording when it matters.
