# Instructions for coding agents

Read [`CLAUDE.md`](CLAUDE.md) for the commands, layout and conventions. It applies to every agent, not only Claude.

## Pick your task

The skills are plain Markdown. Read the one that matches, even if your tool does not load skills.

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
* Simulator results are never benchmark results.
