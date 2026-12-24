---
name: contribute-run
description: Help someone run Dark Souls Bench on their own copy of the game and send the result in. Use when asked to contribute, donate or submit a benchmark run.
---

# Contributing a run

`docs/contribute.md` has the commands. This is how to help.

1. Check what is there: Windows or Linux, the game installed through Steam, `uv`, and an API key in the environment. Never ask for the key in chat; have the person set it themselves.
2. Follow `docs/setup-windows.md` or `docs/setup-linux.md`.
3. Recommend a campaign run, which needs no checkpoint saves. Agree the model, `--budget` and `--max-cost` with the person before spending their money.
4. Tell them what will be public (prompts, replies, screenshots, a video), and ask them to start recording.
5. Start the run as described in the `run-benchmark` skill.
6. `uv run dsbench pack results/<run id>`. If it fails, report why. **Never edit results, the harness or the scenarios to make a check pass.**
7. The person opens the submission issue and attaches the zip and video link. Do not post it for them.
