# Related work and positioning

## Purpose of this benchmark

Dark Souls Bench gives any AI system a single, simple overview score for how well it plays a hard real-time action game. The system can be a language model, a vision-language model, a reinforcement learning policy, an evolutionary agent, a scripted bot, or a harness that combines several of these. The unit under test is the whole agent (model plus the code around it), because that is what plays the game.

The headline numbers are deliberately few:

* **Score (0–100%)**: `100 × (pass@1 + mean damage) / 2`, *k*-invariant, with a 95% bootstrap interval. A win scores `100%` and any other attempt scores half the boss HP removed.
* **pass@1**: the share of attempts won, averaged over the ten bosses, with a 95% interval.
* **Mean damage**: the average fraction of boss health removed.

Everything else (bosses beaten, deaths, latency, invalid steps, cost) is a diagnostic. See [`methodology.md`](methodology.md) for the rules.

Two design choices follow from this purpose:

* **One interface for every agent type.** An agent implements the `Agent` protocol in `src/dsbench/agents/base.py`: it receives a screenshot, optional HUD numbers and recent history, and returns one to four high-level actions. A trained policy and a language model are scored on the same footing.
* **A score that still separates weak agents.** If most agents win nothing, a win count shows only zeros. Mean damage keeps a ranking when win rates are near zero.

## Related benchmarks

The details below come from the projects' own descriptions as summarised when this page was written. Check them against the papers before citing figures.

### DSLE (Dark Souls Learning Environment)

* From the Autonomous Agent Learning Lab at Connecticut College (Gezgin, O'Connor, Goodwin and Parker). arXiv:2608.09902, submitted 10 August 2026 and accepted at AIIDE 2026. Code: `github.com/ConnAALL/dsle`.
* A containerised platform with a Gymnasium-style interface covering all 22 boss encounters in Dark Souls: Remastered.
* Defines DSLE-5, a five-boss subset, as the recommended starting suite.
* Reported results are poor. An expert system and an evolutionary baseline (SCOPE) each beat the Asylum Demon, with win rates of 63% and 43% at its best generation (21% pooled over all episodes). None of the five methods beat the other four DSLE-5 bosses, and PPO and DQN showed no measurable learning (at most 0.33% on the Asylum Demon, 0% elsewhere).
* Observation: one greyscale 600 by 800 frame. Action: one of 14 discrete actions, each held for 250 ms by default. Episodes end on a win, a death or a step limit.
* Aimed at classic RL and evolutionary agents rather than LLMs or VLMs.
* Earlier work from the same group evolved NEAT agents to beat the Asylum Demon, with success rates up to 35%.

### VideoGameBench (Princeton)

* Asks vision-language models to complete whole games in real time, using 1990s titles.
* The best reported model, Gemini 2.5 Pro, completed 0.48% of the full benchmark and 1.6% of the Lite version, where the game pauses during inference.
* No Dark Souls content.

### AutoPILOT and JoyTwin

* Agent harnesses for real-time games (arXiv:2611.28202 and arXiv:2612.07498), not Dark Souls benchmarks. Both let play continue while a slow model thinks.
* Two ideas here come from them: screenshots a fraction of a second apart to show motion (JoyTwin), and returning control to the model when something important happens (AutoPILOT).
* Agents here still stop acting while they think. An agent that acts and thinks at once would be a separate track.

### Orak and BALROG

* Broader game suites for LLM agents. Neither includes Dark Souls.

### End-to-end completion

No benchmark found at the time of writing scores an agent on finishing Dark Souls from start to end. DSLE covers boss fights only; this project's main gauntlet also covers ten bosses, alongside a separate New Game campaign track played for a time budget.

## Comparison

| | Dark Souls Bench | DSLE | VideoGameBench | Orak, BALROG |
|---|---|---|---|---|
| Game | Dark Souls Remastered | Dark Souls Remastered | 1990s titles | Various |
| Scope | 10-boss gauntlet; separate New Game campaign track | 22 bosses; DSLE-5 subset | Whole games | Many games |
| Intended agents | Any, through one protocol | RL and evolutionary | VLM | LLM |
| Interface | Screenshot to high-level actions on a virtual gamepad | Gymnasium-style | Screen and controls | Mostly text or structured state |
| Timing | Real time; pausing is a separate track | Gymnasium step loop | Real time; paused Lite track | Mostly turn-based |
| Headline | Score (0–100%), pass@1 and mean damage | Win rate per boss | Share of game completed | Task progress |
| Delivery | Python package, simulator, Windows and Linux (Proton/Hyprland) backends | Containers | Not covered here | Not covered here |

## Design differences

* **Scope of agents.** DSLE is built for training loops over many episodes. This project is built for cheap-to-run, comparable evaluation of a finished agent. A trained policy can be scored here by wrapping it in the `Agent` protocol, though high-level actions and one-to-four-action steps may limit what a fine-grained RL policy can express. No such adapter exists yet.
* **Latency counts.** The game does not pause while the agent decides, so slow inference costs health. This matches VideoGameBench's main track. Runs that slow or pause the game are reported as a separate track.
* **Vision-only track.** `--no-hud` removes the HUD numbers the harness reads from pixels, so agents that need them and agents that do not can be compared fairly.
* **Independent bosses.** Each boss starts from its own checkpoint, so one hard boss does not block the others.
* **Harness is part of the result.** The same model can score differently under different prompting, frame counts or retry logic. Results report the model, effort level, `--frames` and HUD setting, so the harness is visible in the comparison.

## Mapping to DSLE-5

DSLE-5 is the Asylum Demon, Capra Demon, Chaos Witch Quelaag, Ornstein and Smough, and Gwyn. The DSLE paper chose them to cover a melee tutorial, a cramped arena, an environmental hazard, a multi-target fight and a fast final boss.

All ten bosses in this gauntlet appear among DSLE's 22. Only two of the first five scenarios are in DSLE-5.

| DSLE-5 boss | DSLE pressure | This gauntlet | Order |
|---|---|---|---|
| Asylum Demon | Tutorial melee | `asylum_demon` | 1 |
| Capra Demon | Spatially constrained arena | `capra_demon` | 4 |
| Chaos Witch Quelaag | Environmental hazard | None | |
| Ornstein and Smough | Multi-target | `ornstein_and_smough` | 8 |
| Gwyn | Fast final boss | `gwyn` | 10 |

Three of the first five scenarios have no DSLE-5 counterpart: `taurus_demon` (2), `bell_gargoyles` (3) and `gaping_dragon` (5). DSLE includes all three among its 22 encounters. Its broader SCOPE study under all-level-50 stats won 88% of Taurus Demon episodes and 8% of Bell Gargoyles episodes, but that is a different condition from DSLE-5 and should not be mixed with it.

### Reporting side by side

* Report this project's pass@1 as the counterpart of DSLE's per-episode win rate. Do not compare pass@3 with DSLE win rates.
* DSLE's reference values on the four shared bosses, under its standard save states, are: Asylum Demon 63% (expert system), 21% pooled and 43% at its best generation (SCOPE), and 0% for every method on Capra Demon, Ornstein and Smough, and Gwyn.
* Label the comparison as indicative. The set-ups differ in the ways below.

### Differences that limit comparability

* **Character.** This gauntlet uses a Knight levelled from soul level 9 (Asylum Demon) to 45 (Gwyn), with a weapon upgraded per boss (`saves/README.md`). I have not found DSLE's standard build in the paper's text. Its separate all-level-50 variant is a different condition.
* **Actions.** DSLE agents choose one of 14 discrete actions, each held for 250 ms. Agents here send one to four high-level actions per step, with durations of 100 to 1500 ms.
* **Observation.** DSLE gives a single greyscale 600 by 800 frame. Here the agent gets 1024 by 576 JPEG screenshots, optionally with HUD numbers. The `--no-hud` track is the closer match.
* **Termination.** DSLE ends an episode on a win, a death or a step limit. Here an attempt also ends on a per-boss time limit in seconds.
* **Pace.** Here the game runs while the model thinks, so slow decisions cost health. DSLE executes each step as a real action against the running game, but I have not checked how it handles the time an agent spends deciding.
* **Quelaag.** With no scenario for it, a full DSLE-5 run is not possible. Adding it would need a new checkpoint save, a scenario entry and a tuned screen region for the hazard fight.

DSLE also reports survival time and damage dealt because win rate alone hides the failure cases. This project's mean damage serves the same purpose.

## Limitations of this comparison

* The Linux (Proton/Hyprland) backend has had initial shakedown runs, but the Windows backend and full gauntlet checkpoints still need confirming, and no benchmark results have been published yet. Simulator scores are never benchmark results.
* Ten bosses is a narrower suite than DSLE's 22. Four of the five DSLE-5 bosses are in this gauntlet, so a partial side-by-side is possible. See [Mapping to DSLE-5](#mapping-to-dsle-5) above.
* Pixel-read state has known gaps (two-boss fights, Estus counting). See the limitations in [`methodology.md`](methodology.md).
* A single overview score hides differences in how an agent wins. Use the diagnostic columns when two agents have similar scores.
