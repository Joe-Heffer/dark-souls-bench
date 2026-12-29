# Dark Souls Bench

[![CI](https://github.com/Joe-Heffer/dark-souls-bench/actions/workflows/ci.yml/badge.svg)](https://github.com/Joe-Heffer/dark-souls-bench/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-green.svg)](LICENSE)

An AI evaluation harness: can a model beat the bosses of *Dark Souls Remastered*?

Agents see the game screen (plus optional HUD numbers) and act through a virtual gamepad in real time—the game does not pause while the model thinks.

* **Gauntlet:** ten bosses from [`scenarios/gauntlet.yaml`](scenarios/gauntlet.yaml), each from a checkpoint save at the fog gate. Headline metric: **Score (0–100%)** (`100 × (pass@1 + mean damage) / 2`, *k*-invariant, with a 95% bootstrap interval). **pass@1**, mean HP removed and bosses beaten (pass@k) are also reported.
* **Campaign:** a separate New Game track played for a time budget (default 2 hours), counting bosses defeated.

## Quick start (simulator)

The simulator is for development and testing only; simulator scores are never benchmark results.

```bash
uv sync --extra claude
uv run dsbench run --agent scripted
uv run dsbench run --agent claude --only asylum_demon --attempts 1
uv run dsbench report results -o results/REPORT.md
```

## Get involved

* [Contribute a run](docs/contribute.md) with your own copy of the game and API key.
* [Support the benchmark](docs/funding.md) to pay for API calls.
* Using a coding agent? Point it at [`AGENTS.md`](AGENTS.md), or at [`llms.txt`](https://joe-heffer.github.io/dark-souls-bench/llms.txt) if it has not cloned the repository.

## Documentation

The full documentation is published at **<https://joe-heffer.github.io/dark-souls-bench/>**, with the [results and dashboard](https://joe-heffer.github.io/dark-souls-bench/results/).

| Guide | Contents |
|---|---|
| [`docs/getting-started.md`](docs/getting-started.md) | Installation, simulator quick start and API credentials |
| [`docs/agents.md`](docs/agents.md) | Built-in agents (Claude, OpenAI, Gemini, OpenRouter and other providers, plus baselines) and custom agents |
| [`docs/cli.md`](docs/cli.md) | Commands and options for `run`, `campaign`, `report`, `dashboard`, `publish`, `verify`, `pack`, `calibrate` and more |
| [`docs/methodology.md`](docs/methodology.md) | Episode flow, observations, actions, scoring and campaign rules |
| [`docs/dashboard.md`](docs/dashboard.md) | Watching runs and comparing results in a browser |
| [`docs/xray.md`](docs/xray.md) | Reading the game engine's state and controlling the game from other programs |
| [`docs/data.md`](docs/data.md) | What each run records, field by field, and how to load it for dashboards |
| [`docs/setup-windows.md`](docs/setup-windows.md) | Running on the real game on Windows |
| [`docs/setup-linux.md`](docs/setup-linux.md) | Running on the real game on Linux (Proton and Hyprland) |
| [`docs/architecture.md`](docs/architecture.md) | Repository layout, development commands and project status |
| [`docs/related-work.md`](docs/related-work.md) | Comparison with DSLE, VideoGameBench and other benchmarks |

See also [`saves/README.md`](saves/README.md) for checkpoint saves, [`CONTRIBUTING.md`](CONTRIBUTING.md) for contributing, and [`CHANGELOG.md`](CHANGELOG.md) for releases.

Dark Souls is a trademark of Bandai Namco Entertainment. This project is unaffiliated and ships no game files.
