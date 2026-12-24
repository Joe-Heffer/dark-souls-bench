# Dark Souls Bench

Python 3.11+ package (`dsbench`) managed with uv. An evaluation harness that has agents fight Dark Souls Remastered bosses, with a simulator backend for development.

## Commands

* `make check`: lint, strict mypy and tests with coverage (the same as CI).
* `make format`: ruff fix and format.
* `make smoke`: scripted agent on the simulator.
* `uv run pytest tests/test_x.py::test_name`: a single test.

## Layout

* `src/dsbench/`: `runner.py`, `assist.py`, `scoring.py`, `results.py`, `telemetry.py`, `report.py`, `publish.py`, `verify.py`, `cli.py`.
* `src/dsbench/agents/`: `claude.py`, `openai.py`, `openai_compat.py`, `openrouter.py`, `scripted.py`, `random_agent.py`.
* `src/dsbench/backends/`: `mock.py` (simulator) and `dsr/` (real game, Windows only).
* `src/dsbench/dashboard/`: Streamlit dashboard (`dashboard` extra). Only `data.py` reads files, and it must never block the harness from writing.
* `src/dsbench/xray/`: reads the game's memory (never writes) and serves state and control over local HTTP. The benchmark must not use it.
* `scenarios/gauntlet.yaml`: the ten bosses. `docs/methodology.md` has the scoring rules and `docs/data.md` the recorded fields.

## Conventions

* mypy runs in strict mode over `src/`. Windows-only imports (`mss`, `vgamepad`, `pymem`, `win32*`) are imported inside functions and ignored in mypy overrides.
* `backends/dsr/` is excluded from coverage because it needs Windows and the game.
* Help for agents goes in `assist.py` and is the same for every model. Raise `ASSISTANCE_VERSION` when it changes.
* Simulator results are never benchmark results; keep that wording in docs and reports.
* Docs and comments use British English.
* Do not commit save files, results folders or game assets. Published results are assets of the `results` GitHub release (`dsbench publish`).
