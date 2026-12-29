# Recorded data

Every run writes a folder under `results/` with everything needed for dashboards and analysis. All tables are JSON Lines, one object per line, and each row carries `run_id` (plus `scenario_id` and `attempt` where they apply), so files from many runs can be loaded together and joined.

Runs on the `mock` backend are simulator results, not benchmark results. Filter on `backend` in `run.json` before charting.

## Files

| File | One row or file per | Contents |
|---|---|---|
| `run.json` | run | Agent and backend settings, scenario definitions, package versions, git commit, start and finish times, `submitted_by` (for community runs), `status` (`running`, `finished`, `interrupted`, `failed`). |
| `summary.json` | run | Final score, or the campaign result. |
| `attempts.jsonl` | boss attempt | Outcome, damage, latency, tokens, cost and `metrics` (gauntlet only). |
| `steps/<scenario>_<n>.jsonl` | step | Actions, game state before and after, timing, tokens, cost, the agent's note, errors. |
| `game_events/<scenario>_<n>.jsonl` | game event | Each action performed and, on the simulator, each hit, dodge and heal. |
| `traces/<scenario>_<n>.jsonl` | model call | The prompt text and the full reply. Model agents only, plus any agent exception. |
| `prompts/<id>.json` | distinct prompt | System prompt and tool definitions (for decision models, the questions), named by `prompt_id` in traces. |
| `events.jsonl`, `events/` | campaign kill, death or first milestone | Time, step and screenshot (campaign only). |
| `final_frames/<scenario>_<n>.jpg` | attempt | The screen when the attempt ended. |
| `frames/<scenario>_<n>/<step>.jpg` | step | Every screenshot, only with `--save-frames`. |

Campaign files are named `campaign_1`.

## Steps

`elapsed_s`, `decided_at_s` and `acted_at_s` are on the game clock, counted from the start of the attempt: when the agent was shown the game, when it had answered, and when its actions had finished. On the simulator with `--no-simulated-latency`, thinking takes no game time.

`latency_s`, `observe_s` and `act_s` are wall-clock durations of the agent's decision, the screen capture and the actions. `recorded_at` is UTC.

`actions` is what the agent asked for. `performed` is how many of them were started and `interrupted` says why the rest were dropped (`hit`, `died` or `boss_defeated`). `timed_out` marks a step where the model did not reply within `--decision-timeout`.

`state_before` is what the agent decided from and `state_after` is the state once its actions had finished. Both hold HP, stamina, Estus, boss HP and the win, death and campaign counters. `player_hp` and `boss_hp` repeat the values after the step.

`rejected` says why some of the agent's actions could not be used. If the first one was bad, `error` is set as well and the step is a `wait`. `feedback` lists the stuck notes the agent was shown before it decided. `view_change` is how far the screenshot differs from the previous step's: 0 is the same view and about 1 a different one (see [Assistance](methodology.md#assistance)). It is null if either screenshot is missing.

## Game events

Every row has `kind`, `step`, `elapsed_s` and `phase`: `think` if it happened while the agent was deciding, `act` if it happened while its actions were running.

| `kind` | Backend | Fields |
|---|---|---|
| `action` | all | `index` in the step, `type`, `direction`, `duration_ms`, `took_s`. The simulator adds the state after the action. The real game adds HP and stamina if `state_source: memory` is set up. |
| `boss_windup` | simulator | `distance` |
| `boss_attack` | simulator | `outcome` (`hit`, `blocked`, `dodged`, `parried`, `out_of_range`), `damage`, `distance` |
| `player_attack` | simulator | `type`, `outcome` (`hit`, `out_of_range`), `damage`, `riposte`, `distance` |
| `heal`, `no_stamina` | simulator | `amount`; the `type` of action that failed |
| `enemy_hit`, `fight_started`, `boss_defeated`, `died` | campaign simulator | `damage`; `boss`, `area` |

A dropped action is in the step's `actions` but has no event.

## Traces

`prompt` is the text sent with the screenshots, `content` the reply (thinking, text and the tool call), and `notes` the agent's campaign notes after the step. `usage` is the provider's full usage report, and `response_id`, `request_id`, `model`, `provider` and `stop_reason` identify the call. Fields a provider does not supply are null or missing. Screenshots are not repeated here, only counted in `frames_sent`.

Claude returns empty thinking text by default. Pass `--thinking-summaries` to record summaries. It is off by default because it changes the request and may add latency, and latency affects results in real time. Use the same setting for runs you compare; it is recorded in `run.json` under `agent`.

If a model call raises, the row has `exception` and `message` (and `status_code` and `request_id` when known) instead.

## Metrics

`metrics` in each attempt, and in a campaign's `summary.json`, holds totals: performed `actions` by type, `tokens` by kind, `errors` by kind, `game_events` by kind, `fallback_models`, `think_s`, `act_s`, `observe_s`, `estus_used`, `lowest_player_hp` and `final_state`. A campaign's `summary.json` also has `milestones`: when each was first reached, in seconds. It has `progress` too: `boss_encounters`, `best_boss_damage` (0 to 1), `longest_life_s`, `deaths_per_hour` and `blocked_move_share` (null if the agent never tried to move). See [Campaign](methodology.md#campaign-new-game). Older runs have no `progress`.

`damage_taken`, `healing` and `damage_dealt` are in health bars (1.0 is one full bar) and `damage_taken_steps` and `damage_dealt_steps` count the readings at which HP had dropped. They are worked out from the state before and after each step, so damage healed within one step is missed, and on the real game they inherit any error in reading the bars. They are diagnostics and take no part in scoring.

## Loading the data

[`dsbench dashboard`](dashboard.md) covers the common views. For your own queries:

[DuckDB](https://duckdb.org) reads the files directly. On Windows, query finished runs only: whether it can block the harness from writing to a file it is reading has not been tested. Where damage came from while the agent was thinking or acting:

```sql
SELECT run_id, phase, outcome, count(*) AS attacks, sum(damage) AS damage
FROM read_json_auto('results/*/game_events/*.jsonl', union_by_name = true)
WHERE kind = 'boss_attack'
GROUP BY ALL
ORDER BY ALL;
```

Boss and player HP over a fight:

```sql
SELECT step, acted_at_s, state_after.player_hp / state_after.player_hp_max AS player,
       state_after.boss_hp / state_after.boss_hp_max AS boss
FROM read_json_auto('results/*/steps/asylum_demon_*.jsonl', union_by_name = true)
ORDER BY run_id, attempt, step;
```

With pandas:

```python
from pathlib import Path
import pandas as pd

steps = pd.concat(pd.read_json(p, lines=True) for p in Path("results").glob("*/steps/*.jsonl"))
actions = steps.explode("actions")["actions"].str["type"].value_counts()
```

## Size and privacy

The simulator writes roughly 1 to 2 kB per step, and model agents add their prompt and reply to that. `--save-frames` adds every screenshot, which is by far the largest part.

API keys, computer names and save-folder paths are not recorded. Screenshots and model replies are kept as they are, so look through them before [publishing a run](dashboard.md#publishing-results).

`schema_version` in `run.json` changes when a field is renamed, removed or changes meaning. Runs without it are from before this format and have fewer fields; `dsbench report` still reads them.
