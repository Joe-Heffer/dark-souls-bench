# Contributing

Thanks for helping with Dark Souls Bench.

To send in a benchmark run rather than code, see [Contribute a run](docs/contribute.md). Coding agents should start at [`AGENTS.md`](AGENTS.md).

## Setup

You need Python 3.11 or later and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/Joe-Heffer/dark-souls-bench
cd dark-souls-bench
make install        # uv sync --extra claude --extra dashboard, plus pre-commit hooks
```

## Everyday commands

| Command | What it does |
|---|---|
| `make format` | Apply ruff fixes and formatting. |
| `make lint` | ruff check and format check. |
| `make typecheck` | mypy in strict mode. |
| `make cov` | pytest with coverage (fails under 88%). |
| `make smoke` | Scripted agent on the simulator, then a report. |
| `make check` | Lint, types and coverage, as CI runs them. |

CI runs the same checks on Linux (Python 3.11 to 3.13) and Windows.

## Adding things

* **Agent.** Implement the `Agent` protocol in `src/dsbench/agents/base.py`, register it in `make_agent` (`src/dsbench/agents/__init__.py`) and add the name to the `--agent` choices in `src/dsbench/cli.py`.
* **Backend.** Implement `GameBackend` from `src/dsbench/backends/base.py` and register it in `make_backend`.
* **Scenario.** Add an entry to `scenarios/gauntlet.yaml` with its `mock` parameters so the simulator can run it.

## Pull requests

* Keep changes focused and add or update tests.
* Simulator scores are not benchmark results. Do not publish them as such.
* Update `CHANGELOG.md` under "Unreleased".
* Docs are written in British English.
* Do not commit game files or save files.

## Releases

Bump `version` in `pyproject.toml`, move the changelog entries under the new version, then push a
tag such as `v0.2.0`. The release workflow checks the tag against the version and attaches the
built wheel and sdist to a GitHub Release.
