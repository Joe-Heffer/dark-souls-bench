# Agents

Dark Souls Bench evaluates any system that implements the `Agent` protocol. All agents receive the same observations, use the same action space and are scored identically.

## Built-in agents

| Name | Description | Requirements |
|---|---|---|
| `claude` | Claude via the Anthropic API. Defaults to `claude-opus-5-5`; configurable with `--model` and `--effort`. | `uv sync --extra claude`; `ant auth login` or `ANTHROPIC_API_KEY`. |
| `openrouter` | Any vision-capable, tool-calling model on [OpenRouter](https://openrouter.ai). Pass its id with `--model` (required, e.g. `anthropic/claude-sonnet-5.6`; ids are listed at <https://openrouter.ai/models>). The key and model are checked before the run starts. Cost comes from OpenRouter's usage report. | No extra install; `OPENROUTER_API_KEY`. |
| `scripted` | Hand-written baseline (lock on, close in, attack twice, roll away, heal when low). | None. |
| `random` | Uniformly random actions. | None. |

## Effort and latency

* The game runs in real time and does not pause while the model thinks. Higher effort levels think longer, which costs reaction time in a fight.
* Pass `--effort low|medium|high|xhigh|max` to control reasoning effort. On OpenRouter, `--effort` is sent as `reasoning.effort` (`xhigh` and `max` map to `high`).
* Pass `--frames N` to set how many screenshots are sent per request (default `2`): the current one, and others about 0.2 s apart just before it, to show motion.
* Pass `--decision-timeout` to set how long to wait for a reply (default `10s`). After that the step becomes a `wait` and is counted under timeouts, not invalid steps. Requests are not retried. Raise it for high effort levels or slow models.
* On Claude, server-side refusal fallbacks are enabled unless `--no-fallbacks` is passed. Models without server-side fallback support (such as `claude-haiku-5-5`) skip that parameter automatically.
* The OpenRouter agent sends `tool_choice: "required"`. Some models have no provider that supports it and return HTTP 404; pick a model whose providers support required tool calls.

## Writing a custom agent

1. Implement the `Agent` protocol in [`src/dsbench/agents/base.py`](../src/dsbench/agents/base.py).
2. Register the agent in `make_agent` in [`src/dsbench/agents/__init__.py`](../src/dsbench/agents/__init__.py).
3. Add its name to `AGENTS` in [`src/dsbench/cli.py`](../src/dsbench/cli.py).

Two optional attributes: `frames_in_context` (default 1) is how many screenshots per step the agent wants, passed in `Observation.motion_frames` and `frame_jpeg`; `tracks_cost = False` tells the harness that the agent cannot report its spending, so `--max-cost` is refused. Raise `TimeoutError` from `act` to record a timeout.
`Observation.feedback` holds notes for an agent that seems stuck, and `Observation.assist` says whether to include the general tips. The built-in model agents use `user_text` and `read_act_call` (`agents/base.py`) and `system_prompt` (`agents/claude.py`), so that every model gets the same words; new model agents should too.
An agent can set `trace` on its `AgentDecision` to record what it was asked and answered; see [`data.md`](data.md).

For the observation format and available actions, see [`methodology.md`](methodology.md).
