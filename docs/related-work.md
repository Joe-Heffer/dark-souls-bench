# Related work and positioning

## Purpose of this benchmark

Dark Souls Bench gives any AI system a single, simple overview score for how well it plays a hard real-time action game. The system can be a language model, a vision-language model, a reinforcement learning policy, an evolutionary agent, a scripted bot, or a harness that combines several of these. The unit under test is the whole agent (model plus the code around it), because that is what plays the game.

The headline numbers are deliberately few:

* **Bosses beaten** out of ten (pass@k, k = 3).
* **Score** from 0 to 100: the mean over bosses of 1 if beaten, otherwise the best fraction of boss health removed.

Everything else (pass@1, deaths, latency, invalid steps, cost) is a diagnostic. See [`methodology.md`](methodology.md) for the rules.

Two design choices follow from this purpose:

* **One interface for every agent type.** An agent implements the `Agent` protocol in `src/dsbench/agents/base.py`: it receives a screenshot, optional HUD numbers and recent history, and returns one to four high-level actions. A trained policy and a language model are scored on the same footing.
* **A score that still separates weak agents.** If most agents win nothing, a win count shows only zeros. The damage-fraction score keeps a ranking when win rates are near zero.

## Related benchmarks

The details below come from the projects' own descriptions as summarised when this page was written. Check them against the papers before citing figures.

### DSLE (Dark Souls Learning Environment)

* From Connecticut College; the paper dates from August 2026.
* A containerised platform with a Gymnasium-style interface covering all 22 boss encounters in Dark Souls: Remastered.
* Defines DSLE-5, a five-boss subset, as the recommended starting suite.
* Reported results are poor. An expert system and an evolutionary baseline each beat the Asylum Demon, with peak win rates of 63% and 43%. None of the five methods beat the other four DSLE-5 bosses, and PPO and DQN showed no measurable learning.
* Aimed at classic RL and evolutionary agents rather than LLMs or VLMs.
* Earlier work from the same group evolved NEAT agents to beat the Asylum Demon, with success rates up to 35%.

### VideoGameBench (Princeton)

* Asks vision-language models to complete whole games in real time, using 1990s titles.
* The best reported model, Gemini 2.5 Pro, completed 0.48% of the full benchmark and 1.6% of the Lite version, where the game pauses during inference.
* No Dark Souls content.

### Orak and BALROG

* Broader game suites for LLM agents. Neither includes Dark Souls.

### End-to-end completion

No benchmark found at the time of writing scores an agent on finishing Dark Souls from start to end. DSLE covers boss fights only, as does this project.

## Comparison

| | Dark Souls Bench | DSLE | VideoGameBench | Orak, BALROG |
|---|---|---|---|---|
| Game | Dark Souls Remastered | Dark Souls Remastered | 1990s titles | Various |
| Scope | 10 bosses | 22 bosses; DSLE-5 subset | Whole games | Many games |
| Intended agents | Any, through one protocol | RL and evolutionary | VLM | LLM |
| Interface | Screenshot to high-level actions on a virtual gamepad | Gymnasium-style | Screen and controls | Mostly text or structured state |
| Timing | Real time; pausing is a separate track | Gymnasium step loop | Real time; paused Lite track | Mostly turn-based |
| Headline | Bosses beaten and a 0 to 100 score | Win rate per boss | Share of game completed | Task progress |
| Delivery | Python package, simulator, Windows backend | Containers | Not covered here | Not covered here |

## Design differences

* **Scope of agents.** DSLE is built for training loops over many episodes. This project is built for cheap-to-run, comparable evaluation of a finished agent. A trained policy can be scored here by wrapping it in the `Agent` protocol, though high-level actions and one-to-four-action steps may limit what a fine-grained RL policy can express. No such adapter exists yet.
* **Latency counts.** The game does not pause while the agent decides, so slow inference costs health. This matches VideoGameBench's main track. Runs that slow or pause the game are reported as a separate track.
* **Vision-only track.** `--no-hud` removes the HUD numbers the harness reads from pixels, so agents that need them and agents that do not can be compared fairly.
* **Independent bosses.** Each boss starts from its own checkpoint, so one hard boss does not block the others.
* **Harness is part of the result.** The same model can score differently under different prompting, frame counts or retry logic. Results report the model, effort level, `--frames` and HUD setting, so the harness is visible in the comparison.

## Limitations of this comparison

* The real-game (Windows) backend has not yet been run against the game, so there are no published results here. Simulator scores are never benchmark results.
* Ten bosses is a narrower suite than DSLE's 22, and it is not aligned with DSLE-5. A mapping between the first five scenarios and DSLE-5 would allow side-by-side reporting of boss win rates where the interfaces permit. This has not been done.
* Pixel-read state has known gaps (two-boss fights, Estus counting). See the limitations in [`methodology.md`](methodology.md).
* A single overview score hides differences in how an agent wins. Use the diagnostic columns when two agents have similar scores.
