# Architecture and development

## Repository layout

```text
src/dsbench/
  runner.py          gauntlet and campaign execution loops
  scoring.py         per-attempt, per-boss and gauntlet metrics
  progress.py        campaign progress diagnostics
  results.py         run recording (JSONL, metadata, optional frames)
  assist.py          general tips and stuck notes given to every agent
  telemetry.py       per-attempt metrics, environment details, trace helpers
  report.py          Markdown leaderboard and headline summary generation
  publish.py         uploading runs and building the website's results pages
  verify.py          sanity checks and zip unpacking for submitted runs
  dashboard/         local web dashboard (Streamlit, optional extra)
  xray/              engine state and outside control (not used by the benchmark)
  scenarios.py       YAML scenario loader
  types.py           observations, actions and parsing
  cli.py             command-line entry point (`dsbench`)
  agents/
    base.py          Agent protocol
    claude.py        Anthropic Messages API agent
    openai.py        OpenAI Responses API agent
    openai_compat.py Chat Completions agent and provider table
    openrouter.py    OpenRouter agent
    openrouter_decision.py  OpenRouter agent for decision models
    scripted.py      hand-written baseline agent
    random_agent.py  uniformly random agent
  backends/
    base.py          GameBackend protocol
    mock.py          gauntlet simulator
    mock_campaign.py campaign simulator
    dsr/             real-game backend (capture, gamepad, pixels, saves, memory, linux, game, control)
scenarios/
  gauntlet.yaml      the ten boss scenarios
saves/               checkpoint saves (not committed; see saves/README.md)
docs/                documentation
tests/               pytest test suite
```

## How it works

1. The CLI (`cli.py`) loads scenarios (for gauntlet mode), constructs an `Agent` and a backend (`mock` or `dsr`), and creates a `RunRecorder`.
2. The runner (`runner.py`) steps through observations and actions in real time:
   * On each step, the backend returns an observation (screenshot, optional HUD numbers and recent history).
   * The agent returns 1 to 4 high-level actions.
   * The backend executes those actions on the simulator or virtual gamepad. It keeps recent frames to show motion, and drops the remaining actions after a big hit, a death or a win. On the real game this happens inside the gamepad's own pauses, on one thread.
3. `scoring.py` aggregates attempt outcomes into the 0–100% headline score, pass@1 and mean damage with 95% intervals, and bosses beaten. `report.py` turns saved runs into a Markdown report and homepage headline summary.

See [`data.md`](data.md) for everything a run records and how to load it, and [`methodology.md`](methodology.md) for the exact episode flow, action set, scoring rules and campaign mode rules.

## Development

```bash
make install   # install dependencies (uv sync --extra claude --extra dashboard) and pre-commit hooks
make check     # ruff lint/format check, strict mypy, pytest with coverage
```

See [`CONTRIBUTING.md`](https://github.com/Joe-Heffer/dark-souls-bench/blob/main/CONTRIBUTING.md) for the full list of `make` targets, conventions and release steps, and [`CHANGELOG.md`](https://github.com/Joe-Heffer/dark-souls-bench/blob/main/CHANGELOG.md) for release history.

## Status

The harness, scoring, agents and simulator are tested. The real-game backend is written against the game's default controls and HUD layout, and Linux (Proton/Hyprland) has had initial shakedown runs, but the Windows install checklist, screen regions, menu timings and checkpoint saves still need confirming before publishing comparable benchmark results. See the checklist in [`setup-windows.md`](setup-windows.md) and the notes in [`setup-linux.md`](setup-linux.md).

Dark Souls is a trademark of Bandai Namco Entertainment. This project is unaffiliated and ships no game files.
