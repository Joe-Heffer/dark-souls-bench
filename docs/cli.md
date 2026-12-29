# CLI reference

The command-line tool is `dsbench`, run via `uv run dsbench <command>`. Pass `-v` / `--verbose` before the subcommand for debug logging.

## Commands

| Command | Purpose |
|---|---|
| `dsbench run` | Run an agent through the boss gauntlet. |
| `dsbench campaign` | Play from New Game for a time budget. |
| `dsbench game` | Check on or close the real game, or keep a save as a checkpoint. |
| `dsbench report` | Build a Markdown leaderboard from a results directory. |
| `dsbench dashboard` | Watch runs and compare results in a browser. |
| `dsbench publish` | Upload finished real-game runs for the website. |
| `dsbench verify` | Check a run folder or submitted zip for missing or inconsistent records. |
| `dsbench pack` | Check a run and zip it for submission. |
| `dsbench site` | Build the website's leaderboard and static dashboard. |
| `dsbench calibrate` | Check screen regions against the running game. |
| `dsbench xray` | Read the game engine's state and control the game from other programs. See [`xray.md`](xray.md). |

## `dsbench run`

Runs an agent against the boss scenarios defined in `scenarios/gauntlet.yaml`.

```bash
uv run dsbench run --agent scripted
uv run dsbench run --agent claude --only asylum_demon --attempts 1
uv run dsbench run --backend dsr --agent claude --effort low
```

| Option | Default | Effect |
|---|---|---|
| `--agent` | *(required)* | `random`, `scripted`, `claude`, `openai`, `openrouter`, `openrouter-decision`, `gemini`, `xai`, `mistral`, `groq`, `together`, `fireworks`, `deepseek` or `openai-compatible`. |
| `--backend` | `mock` | `mock` (simulator) or `dsr` (real game). |
| `--scenarios` | `scenarios/gauntlet.yaml` | Path to scenarios YAML. |
| `--only ID ...` | all | Run only the listed scenario ids. |
| `--attempts N` | `3` | Attempts per boss (`k` in pass@k). Use 10 or more for results you publish. |
| `--max-steps N` | `2000` | Maximum steps per attempt. |
| `--out DIR` | `results` | Directory for run outputs. |
| `--seed N` | `0` | Random seed (used by simulator and random agent). |
| `--no-hud` | off | Vision-only track: hide HUD numbers from the agent. |
| `--no-assistance` | off | Separate track: leave out the general tips, stuck notes and longer history. See [Assistance](methodology.md#assistance). |
| `--save-frames` | off | Save every screenshot into the results folder. |
| `--no-simulated-latency` | off | Simulator only: freeze the simulation while the agent thinks. |
| `--model ID` | agent default | Model id, as the provider names it. Required for every model-backed agent except `claude`. |
| `--effort LEVEL` | unset (`low` for `claude`) | `low`, `medium`, `high`, `xhigh` or `max`. Not taken by `openrouter-decision`. |
| `--frames N` | `2` | Screenshots sent per request for model agents: the current one, and others about 0.2 s apart before it. |
| `--decision-timeout DURATION` | `10s` | Give up on a model reply after this long and wait instead. |
| `--no-fallbacks` | off | Disable refusal fallbacks. |
| `--base-url URL` | provider default | API root for `openai-compatible` (required), or an override for `openai` and the other providers. |
| `--thinking-summaries` | off | `claude` only: record summaries of the model's thinking in `traces/`. May add latency. |
| `--dsr-config PATH` | built-in | YAML overriding `src/dsbench/backends/dsr/config.yaml`. |
| `--launch` | off | `dsr` backend: start the game through Steam, and close it at the end before your save is restored. The game must not be running already. |

See [`data.md`](data.md) for what a run records.

## `dsbench campaign`

Plays from a brand-new character for a time budget. Dying returns the character to the last bonfire and does not end the run.

```bash
uv run dsbench campaign --agent scripted --budget 30m
uv run dsbench campaign --backend dsr --agent claude --model claude-haiku-5-5 --budget 2h --max-cost 20
```

Supports the same `--agent`, `--backend`, `--max-steps` (default `100000`), `--out`, `--seed`, `--no-hud`, `--no-assistance`, `--save-frames`, `--no-simulated-latency`, `--model`, `--effort`, `--frames`, `--decision-timeout`, `--no-fallbacks`, `--base-url`, `--thinking-summaries`, `--dsr-config` and `--launch` options as `dsbench run`, plus:

| Option | Default | Effect |
|---|---|---|
| `--budget DURATION` | `2h` | Time budget (`90`, `90s`, `10m`, `2h`, `1h30m`). |
| `--max-cost USD` | unset | Stop once estimated API spend reaches this amount. Refused if the model's price is not known. Replies that time out may still be billed, but their cost is not known and not counted. |

With `saves/new_game.sl2` in place (see [`saves/README.md`](https://github.com/Joe-Heffer/dark-souls-bench/blob/main/saves/README.md)), a campaign with `--launch` needs nobody at the keyboard.

## `dsbench game`

Short commands for the real game. None of them needs a controller or reads the game's memory. All three accept `--dsr-config PATH`.

| Command | Effect |
|---|---|
| `dsbench game status` | Print one line, such as `game=in_play hp=100% stamina=92% save=benchmark campaign_save=yes`. `game` is `closed`, `starting`, `title`, `in_play` or `other` (loading, a menu, a cutscene, or the HUD is off). `save` says whose save is in the game's folder. |
| `dsbench game close` | Close the game and wait for it to exit. |
| `dsbench game keep-save NAME` | Copy the game's current save to `saves/NAME.sl2`. `--force` replaces an existing one. |

## `dsbench report`

Generates a Markdown report and leaderboard from a results folder. Real-game and simulator runs, and runs with different [assistance](methodology.md#assistance), are ranked in separate tables. Unfinished runs are listed at the end with their progress, and are not scored.

```bash
uv run dsbench report results -o results/REPORT.md
```

| Argument / option | Default | Effect |
|---|---|---|
| `results` | `results` | Results directory to summarise. |
| `-o`, `--output PATH` | stdout | Write the report to a file instead of printing it. |

## `dsbench dashboard`

Serves a local web page over a results folder until stopped with Ctrl+C. Needs the `dashboard` extra. See [`dashboard.md`](dashboard.md).

```bash
uv run dsbench dashboard results
```

| Argument / option | Default | Effect |
|---|---|---|
| `results` | `results` | Results directory to show. |
| `--host ADDRESS` | `127.0.0.1` | Address to listen on. `0.0.0.0` lets other devices connect. |
| `--port N` | `8501` | Port to listen on. |

## `dsbench publish`

Uploads finished real-game runs to the `results` release on GitHub and rebuilds the website. What it uploads is public. See [Publishing results](dashboard.md#publishing-results).

```bash
uv run dsbench publish results/<run id> results/<another run id>
```

| Argument / option | Default | Effect |
|---|---|---|
| `RUN_DIR ...` | *(required)* | One or more finished real-game run folders, e.g. `results/<run id>`. |
| `--submitted-by GITHUB_USER` | unset | Check the run(s) with `verify` and list them in the separate community table. |

## `dsbench site`

Writes `leaderboard.md`, `headline.md` and a static `dashboard/` for the finished runs in a results folder. `make docs` runs it as part of building the website.

| Argument / option | Default | Effect |
|---|---|---|
| `results` | `results` | Results directory to include. |
| `-o`, `--output DIR` | `build/results-site` | Where to write the files. |

## `dsbench calibrate`

Captures the game window, writes `screen.png` and `regions.png` (showing the configured HUD and banner boxes), and prints live pixel readings (plus memory values if `state_source: memory` is configured).

```bash
uv run dsbench calibrate --seconds 30
```

| Option | Default | Effect |
|---|---|---|
| `--dsr-config PATH` | built-in | YAML overriding `src/dsbench/backends/dsr/config.yaml`. |
| `--out DIR` | `calibration` | Output directory for `screen.png` and `regions.png`. |
| `--seconds N` | `30` | Duration to print live readings. |

## `dsbench verify` and `dsbench pack`

`dsbench verify <run folder or zip>` checks a run for missing or inconsistent records. Pass `-o` / `--out DIR` (default `submissions`) to choose where a zip is unpacked. `dsbench pack <run folder>` runs the same checks and zips the run for [submission](contribute.md).
