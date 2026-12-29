# Agents

Dark Souls Bench evaluates any system that implements the `Agent` protocol. All agents receive the same observations, use the same action space and are scored identically.

## Built-in agents

| Name | Description | Requirements |
|---|---|---|
| `claude` | Claude via the Anthropic API. Defaults to `claude-opus-5-5` at `low` effort; configurable with `--model` and `--effort`. | `uv sync --extra claude`; `ant auth login` or `ANTHROPIC_API_KEY`. |
| `openrouter` | Any vision-capable, tool-calling model on [OpenRouter](https://openrouter.ai). Pass its id with `--model` (required, e.g. `anthropic/claude-sonnet-5.6`; ids are listed at <https://openrouter.ai/models>). The key and model are checked before the run starts. Cost comes from OpenRouter's usage report. | No extra install; `OPENROUTER_API_KEY`. |
| `openrouter-decision` | A decision model on OpenRouter that takes images, such as `typesafe/jev-1.14`. See [Decision models](#decision-models). | No extra install; `OPENROUTER_API_KEY`. |
| `openai` | OpenAI, through the Responses API. Cost is estimated for the models priced in [`openai.py`](https://github.com/Joe-Heffer/dark-souls-bench/blob/main/src/dsbench/agents/openai.py). | No extra install; `OPENAI_API_KEY`. |
| `gemini`, `xai`, `mistral`, `groq`, `together`, `fireworks`, `deepseek` | That provider's OpenAI-compatible Chat Completions API. | No extra install; see [Other providers](#other-providers). |
| `openai-compatible` | Any other server with a Chat Completions API, at `--base-url`. | No extra install; `OPENAI_COMPATIBLE_API_KEY` if the server needs a key. |
| `scripted` | Hand-written baseline (lock on, close in, attack twice, roll away, heal when low). | None. |
| `random` | Uniformly random actions. | None. |

## Other providers

Pass the model id with `--model`, as the provider names it. The model must take images and call tools.

| Agent | API key variable | Default API root |
|---|---|---|
| `openai` | `OPENAI_API_KEY` | `https://api.openai.com/v1` |
| `gemini` | `GEMINI_API_KEY` | `https://generativelanguage.googleapis.com/v1beta/openai` |
| `xai` | `XAI_API_KEY` | `https://api.x.ai/v1` |
| `mistral` | `MISTRAL_API_KEY` | `https://api.mistral.ai/v1` |
| `groq` | `GROQ_API_KEY` | `https://api.groq.com/openai/v1` |
| `together` | `TOGETHER_API_KEY` | `https://api.together.ai/v1` |
| `fireworks` | `FIREWORKS_API_KEY` | `https://api.fireworks.ai/inference/v1` |
| `deepseek` | `DEEPSEEK_API_KEY` | `https://api.deepseek.com` |

* Before a run, these agents send one request with a blank screenshot and the `act` tool, so that a wrong key, model id or parameter stops the run at once. Its cost is small and is not recorded in the results.
* `--base-url` replaces the default root. The provider's key is sent to whatever address you give.
* These agents (other than `openai` with a priced model) record token counts but no cost, so `--max-cost` is refused.
* Local servers such as Ollama, vLLM and LM Studio work through `openai-compatible`:

```bash
uv run dsbench run --agent openai-compatible --base-url http://localhost:11434/v1 --model <id> --only asylum_demon --attempts 1
```

* Azure OpenAI's `/openai/v1` endpoint can be used with `openai` and `--base-url`, with the Azure key in `OPENAI_API_KEY`. Amazon Bedrock and Google Vertex AI have no dedicated agent.
* The adapters are tested against stand-in replies, not against the live services.

## Decision models

Decision models answer typed questions about what they are shown, and do not write text or call tools. The `openrouter-decision` agent plays with them through OpenRouter's [Decisions API](https://openrouter.ai/docs/guides/features/decisions). Models are listed at <https://openrouter.ai/api/v1/models?output_modalities=decisions>, and the model must take images.

```bash
uv run dsbench run --agent openrouter-decision --model typesafe/jev-1.14 --only asylum_demon --attempts 1
```

* The model gets the same prompt, screenshots and HUD text as every other model. In place of the `act` tool it answers multiple-choice questions: which action to perform, and which direction and duration each kind of action should have.
* All the questions go in one request and are answered independently. Only the direction and duration that belong to the chosen action are used.
* Each step has one action, where other models may send up to four. Durations are 200, 500, 1000 or 1500 ms.
* The model cannot write notes, so in campaigns it has only the recent history as memory.
* A refused, missing or unknown answer makes the step a `wait` and counts as invalid.
* The probability of each chosen option is recorded in the step's `note`, and all the answers in `traces/`.
* `--effort` is refused, as the API has no such setting. Cost comes from OpenRouter's usage report.
* Before a run, the agent checks the key and model id, and sends one request with a blank screenshot. Its cost is small and is not recorded in the results.
* Jev takes images of 256 to 1568 pixels a side. The default capture size (1024×576) and the simulator's screen fit.
* The adapter is tested against stand-in replies, not against the live service.

## Effort and latency

* The game runs in real time and does not pause while the model thinks. Higher effort levels think longer, which costs reaction time in a fight.
* Pass `--effort low|medium|high|xhigh|max` to control reasoning effort. On OpenRouter, `--effort` is sent as `reasoning.effort` (`xhigh` and `max` map to `high`). The `openai` agent sends it as `reasoning.effort`, and the other providers as `reasoning_effort`, lowered to the highest level the provider takes. Models differ in the levels they accept.
* Pass `--frames N` to set how many screenshots are sent per request (default `2`): the current one, and others about 0.2 s apart just before it, to show motion.
* Pass `--decision-timeout` to set how long to wait for a reply (default `10s`). After that the step becomes a `wait` and is counted under timeouts, not invalid steps. Requests are not retried. Raise it for high effort levels or slow models.
* On Claude, server-side refusal fallbacks are enabled unless `--no-fallbacks` is passed. Models without server-side fallback support (such as `claude-haiku-5-5`) skip that parameter automatically.
* The OpenRouter agent sends `tool_choice: "required"`. Some models have no provider that supports it and return HTTP 404; pick a model whose providers support required tool calls.

## Writing a custom agent

1. Implement the `Agent` protocol in [`src/dsbench/agents/base.py`](https://github.com/Joe-Heffer/dark-souls-bench/blob/main/src/dsbench/agents/base.py).
2. Register the agent in `make_agent` in [`src/dsbench/agents/__init__.py`](https://github.com/Joe-Heffer/dark-souls-bench/blob/main/src/dsbench/agents/__init__.py).
3. Add its name to `AGENTS` in [`src/dsbench/cli.py`](https://github.com/Joe-Heffer/dark-souls-bench/blob/main/src/dsbench/cli.py).

Optional attributes: `frames_in_context` (default 1) is how many screenshots per step the agent wants, passed in `Observation.motion_frames` and `frame_jpeg`; `tracks_cost = False` tells the harness that the agent cannot report its spending, so `--max-cost` is refused. Raise `TimeoutError` from `act` to record a timeout. Set `request_errors` to the exception types that mean an API call failed, so that a run stops when the API stays down (see [Scoring](methodology.md#scoring)).
`Observation.feedback` holds notes for an agent that seems stuck, and `Observation.assist` says whether to include the general tips. The built-in model agents use `user_text` and `read_act_call` (`agents/base.py`) and `system_prompt` (`agents/claude.py`), so that every model gets the same words; new model agents should too.
An agent can set `trace` on its `AgentDecision` to record what it was asked and answered; see [`data.md`](data.md).

For the observation format and available actions, see [`methodology.md`](methodology.md).
