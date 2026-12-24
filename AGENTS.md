# Instructions for coding agents

Dark Souls Bench (`dsbench`) is a Python 3.11+ evaluation harness managed with `uv` that has agents fight Dark Souls Remastered bosses (gauntlet and campaign modes), with simulator backends for development.

## Pick your task

The skills are plain Markdown. Read the one that matches your task, even if your tool does not load skills automatically.

| Task | Read |
|---|---|
| Run the benchmark for someone and send in the result | [`.claude/skills/contribute-run/SKILL.md`](.claude/skills/contribute-run/SKILL.md) |
| Start, check or stop a run on the real game | [`.claude/skills/run-benchmark/SKILL.md`](.claude/skills/run-benchmark/SKILL.md) |
| Control the game outside a benchmark run | [`.claude/skills/dsr-xray/SKILL.md`](.claude/skills/dsr-xray/SKILL.md) |
| Change the code or docs | [`CONTRIBUTING.md`](CONTRIBUTING.md) |

## Rules

* Never edit results, the harness or the scenarios to make `dsbench verify` pass.
* Agree the model and a spending limit with the person before making paid API calls.
* Never ask for an API key in chat.
* Ask before publishing or posting anything on someone's behalf.
* Simulator results are never benchmark results; keep that wording in docs and reports.

## Commands

* `make check`: lint, strict mypy and tests with coverage (the same as CI; fails under 88% branch coverage).
* `make format`: apply ruff fixes and formatting.
* `make smoke`: run the scripted agent on the simulator and generate a report.
* `make docs`: build the results site and MkDocs documentation (`make docs-preview` to serve locally).
* `uv run pytest tests/test_x.py::test_name`: run a single test.

## Layout

* `src/dsbench/`: core harness (`runner.py`, `assist.py`, `scenarios.py`, `scoring.py`, `progress.py`, `results.py`, `telemetry.py`, `report.py`, `publish.py`, `verify.py`, `types.py`, `cli.py`).
* `src/dsbench/agents/`: `base.py`, `claude.py`, `openai.py`, `openai_compat.py`, `openrouter.py`, `openrouter_decision.py`, `scripted.py`, `random_agent.py`.
* `src/dsbench/backends/`: `mock.py` and `mock_campaign.py` (simulators) and `dsr/` (real game: Windows, and Linux under Proton on Hyprland).
* `src/dsbench/dashboard/`: Streamlit dashboard (`dashboard` extra) and static site assets. Only `data.py` reads files, and it must never block the harness from writing.
* `src/dsbench/xray/`: reads the game's memory (never writes) and serves state and control over local HTTP. Benchmark runs must not use it.
* `scenarios/gauntlet.yaml`: the ten bosses. [`docs/methodology.md`](docs/methodology.md) defines the scoring rules and [`docs/data.md`](docs/data.md) documents the recorded fields.

## Conventions

* `mypy` runs in strict mode over `src/`. Platform-specific and optional imports (`mss`, `vgamepad`, `pymem`, `win32*`, `evdev`, `pandas`, `js`) are imported inside functions and ignored in `pyproject.toml` mypy overrides.
* `src/dsbench/backends/dsr/` is excluded from coverage because it requires the real game.
* Help for agents lives in `assist.py` and is identical for every model. Bump `ASSISTANCE_VERSION` whenever it changes.
* Docs and comments use British English.
* Do not commit save files, results folders or game assets (CI refuses files over 1 MB). Published results are assets of the `results` GitHub release (`dsbench publish`).
