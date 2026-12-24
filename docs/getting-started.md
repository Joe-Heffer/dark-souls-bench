# Getting started

This guide covers installing Dark Souls Bench, running the simulator on any OS, and configuring API credentials. For the real game, follow [`setup-windows.md`](setup-windows.md) or [`setup-linux.md`](setup-linux.md).

## Requirements

* Python 3.11 or later.
* [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/Joe-Heffer/dark-souls-bench
cd dark-souls-bench
uv sync --extra claude
```

## Quick start (simulator)

The simulator (`--backend mock`) is a small Souls-like fight model used for tests and for trying an agent cheaply. **It is not Dark Souls, and simulator scores are never benchmark results.**

```bash
uv run dsbench run --agent scripted                                # baseline on the simulator
uv run dsbench run --agent claude --only asylum_demon --attempts 1 # needs Anthropic credentials
uv run dsbench campaign --agent scripted --budget 30m              # New Game track on the simulator
uv run dsbench report results -o results/REPORT.md
```

## API credentials

* **Anthropic (`--agent claude`):** run `ant auth login` or set `ANTHROPIC_API_KEY`.
* **OpenRouter (`--agent openrouter`):** set `OPENROUTER_API_KEY` (no extra install required) and pass a model id with `--model`:

```bash
export OPENROUTER_API_KEY=...
uv run dsbench run --agent openrouter --model anthropic/claude-sonnet-5.6 --only asylum_demon --attempts 1
```

* **Decision models on OpenRouter (`--agent openrouter-decision`):** uses the same key, with a decision model's id. See [`agents.md`](agents.md#decision-models).

```bash
uv run dsbench run --agent openrouter-decision --model typesafe/jev-1.14 --only asylum_demon --attempts 1
```

* **Other providers:** OpenAI, Gemini, xAI, Mistral, Groq, Together, Fireworks, DeepSeek and OpenAI-compatible servers are listed in [`agents.md`](agents.md#other-providers).

## Running on the real game

* **Windows:** needs *Dark Souls Remastered*, the ViGEmBus driver and checkpoint saves. See [`setup-windows.md`](setup-windows.md).
* **Linux (Proton and Hyprland):** uses `hyprctl`, `grim` and a uinput virtual Xbox 360 pad. See [`setup-linux.md`](setup-linux.md).

For both platforms, run `uv run dsbench calibrate` first to check that the screen regions line up with the HUD, and play offline. The harness backs up your save and restores it when it finishes.

See [`cli.md`](cli.md) for all commands and options, and [`agents.md`](agents.md) for details on each agent.
