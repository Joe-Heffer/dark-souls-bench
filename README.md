# Dark Souls Bench

[![CI](https://github.com/Joe-Heffer/dark-souls-bench/actions/workflows/ci.yml/badge.svg)](https://github.com/Joe-Heffer/dark-souls-bench/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-green.svg)](LICENSE)

An AI evaluation: can a model beat the bosses of *Dark Souls Remastered*?

The agent sees the game screen (and optionally a few HUD numbers), and controls the character through a virtual gamepad. The game runs in real time and does not pause while the model thinks, so the benchmark tests visual understanding, timing and decision speed together.

## How it works

* **Gauntlet.** Ten bosses, from the Asylum Demon to Gwyn, listed in [`scenarios/gauntlet.yaml`](scenarios/gauntlet.yaml). Each starts from a checkpoint save in front of the boss's fog gate, with a standard character build.
* **Campaign.** A separate track: the agent starts a New Game with the standard character and plays for a time budget (default 2 hours). Dying sends it back to a bonfire; the score is how many bosses it defeats.
* **Attempts.** Each boss gets *k* attempts (default 3). An attempt ends when the boss dies, the player dies, or the time limit passes.
* **Actions.** Every step the agent sends 1 to 4 high-level actions: `move`, `roll`, `light_attack`, `heavy_attack`, `block`, `parry`, `use_item`, `toggle_lock_on`, `camera`, `wait`. The harness turns them into gamepad input.
* **State.** Player HP, stamina and boss HP are read from screen pixels (no memory access needed). Win and death are detected from the boss bar and the "VICTORY ACHIEVED" / "YOU DIED" banners.

### Scoring

| Metric | Meaning |
|---|---|
| **Bosses beaten** | Bosses won in at least one of *k* attempts (pass@k). The headline number. |
| **Score** (0–100) | Mean over bosses of 1 if beaten, else the best fraction of boss HP removed. Separates agents that beat the same number of bosses. |
| pass@1 | Mean win rate per attempt. |
| Mean damage, deaths, latency, invalid steps, cost | Diagnostics. |

See [`docs/methodology.md`](docs/methodology.md) for details and the rules for comparable results.

## Agents

* `claude`: Claude via the Anthropic API (default model `claude-opus-5-5`, configurable with `--model` and `--effort`).
* `openrouter`: any vision-capable, tool-calling model on [OpenRouter](https://openrouter.ai). Pass its id with `--model` (required, e.g. `vendor/model`). Needs `OPENROUTER_API_KEY` and no extra install. `--effort` is sent as OpenRouter's `reasoning.effort` (`xhigh` and `max` map to `high`), and cost comes from OpenRouter's own usage report.
* `scripted`: a hand-written strategy (lock on, close in, attack twice, roll away, heal when low).
* `random`: uniformly random actions.

New agents implement the small `Agent` protocol in [`src/dsbench/agents/base.py`](src/dsbench/agents/base.py) and get the same actions, observations and scoring.

## Quick start (any OS, simulator)

The simulator is a small Souls-like fight model used for tests and for trying an agent cheaply. It is not Dark Souls, and its scores are not benchmark results.

```bash
uv sync --extra claude
uv run dsbench run --agent scripted                       # baseline on the simulator
uv run dsbench run --agent claude --only asylum_demon --attempts 1   # needs Anthropic API credentials
uv run dsbench campaign --agent scripted --budget 30m     # New Game track on the simulator
uv run dsbench report results -o results/REPORT.md
```

For API credentials, run `ant auth login` or set `ANTHROPIC_API_KEY`. To use OpenRouter instead, set `OPENROUTER_API_KEY` and run, for example:

```bash
export OPENROUTER_API_KEY=...
uv run dsbench run --agent openrouter --model vendor/model --only asylum_demon --attempts 1
```

## Running on the real game (Windows)

Needs a Windows PC with *Dark Souls Remastered*, the ViGEmBus driver and the checkpoint saves. Full steps: [`docs/setup-windows.md`](docs/setup-windows.md).

```powershell
uv sync --extra claude --extra windows
uv run dsbench calibrate                 # check the screen regions line up with the HUD
uv run dsbench run --backend dsr --agent scripted --only asylum_demon --attempts 1
uv run dsbench run --backend dsr --agent claude --effort low
```

Play offline. The harness backs up your own save and restores it when it finishes.

## Running on the real game (Linux, Proton)

The game runs under Steam's Proton on a Hyprland desktop. The harness finds the window with `hyprctl`, captures it with `grim`, and plays through a virtual Xbox 360 pad made with uinput.

* Install `grim`, and make sure your user can write to `/dev/uinput` (`ls -l /dev/uinput`; a `uaccess` ACL or the `input` group is enough).
* Start the harness first and launch the game when it says so: the game exits if a controller (including the virtual pad) is plugged in while it runs. Keep physical controllers unplugged.
* Play fullscreen or borderless at 16:9 with the HUD turned on. The save folder is found inside the game's Proton prefix.

More detail and troubleshooting: [`docs/setup-linux.md`](docs/setup-linux.md).

```bash
uv sync --extra claude --extra linux
uv run dsbench calibrate
uv run dsbench campaign --backend dsr --agent claude --model claude-haiku-5-5 --budget 2h --max-cost 20
```

With an empty `menus.new_game` (the default), the harness asks you to create the standard character and press Enter when you are in control.

## Useful options

| Option | Effect |
|---|---|
| `--only ID ...` | Run only some bosses. |
| `--attempts N` | Attempts per boss (k). |
| `--no-hud` | Vision-only track: the agent gets no HUD numbers. |
| `--frames N` | Screenshots per request for model agents (default 2). |
| `--save-frames` | Keep every screenshot in the results folder. |
| `--budget 2h` | Campaign time budget (`90s`, `10m`, `1h30m`). |
| `--max-cost USD` | Campaign: stop once estimated API spend reaches this. |
| `--effort low\|medium\|high\|xhigh\|max` | Model effort level; higher thinks longer, which costs reaction time. |

## Layout

```
src/dsbench/
  runner.py, scoring.py, results.py, report.py, cli.py
  agents/        claude.py, scripted.py, random_agent.py
  backends/      mock.py, mock_campaign.py (simulators), dsr/ (real game: capture, gamepad, pixels, saves, memory, linux)
scenarios/       gauntlet.yaml
saves/           checkpoint saves (not committed; see saves/README.md)
docs/            methodology.md, related-work.md, setup-windows.md, setup-linux.md
```

## Development

```bash
make install   # dependencies and pre-commit hooks
make check     # lint, strict mypy, tests with coverage
```

See [`CONTRIBUTING.md`](CONTRIBUTING.md) for more, and [`CHANGELOG.md`](CHANGELOG.md) for releases.

## Status

The harness, scoring, agents and simulator are tested. The real-game backend is written against the game's default controls and HUD layout but has not yet been run against the game: the screen regions, menu timings and checkpoint saves need confirming on a real install (see the checklist in [`docs/setup-windows.md`](docs/setup-windows.md)).

Dark Souls is a trademark of Bandai Namco Entertainment. This project is unaffiliated and ships no game files.
