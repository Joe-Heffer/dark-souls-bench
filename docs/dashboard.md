# Dashboard

A local web page for watching runs and comparing results. It only reads the results folder, so it can be started before, during or after a run.

```bash
uv sync --extra claude --extra dashboard
uv run dsbench dashboard results
```

Then open <http://127.0.0.1:8501>. It does not open a browser itself, because that would take focus from the game.

## Watching the real game from another device

The game has to keep focus, so use a phone or second computer:

```bash
uv run dsbench dashboard results --host 0.0.0.0
```

Open `http://<this computer's address>:8501` on the other device. There is no password: anyone on the network can see the results, screenshots and model replies, so only do this on a network you trust.

## Pages

* **Monitor** follows the latest run, or one you pick, and refreshes every 3 seconds. It shows progress, HP over the fight, decision latency, invalid steps, cost and the latest steps, plus the screen if the run uses `--save-frames`. It warns when a run marked as running has recorded nothing for 3 minutes, which usually means that it was killed.
* **Compare** has the leaderboard (ranked by pass@1, then mean damage, as in `dsbench report`), a grid of runs and bosses, latency against damage, damage taken while thinking or acting (simulator only) and cost against score. Campaigns have their own table.
* **Inspect** steps through one attempt: HP, actions, the model's reply and prompt, and screenshots.

## What is compared

Only finished runs are compared. Real-game and simulator runs, HUD and no-HUD runs, and runs with different [assistance](methodology.md#assistance), are never shown together, and gauntlet runs are only compared when they attempted the same bosses the same number of times. Simulator results are never benchmark results.

Repeat runs of one agent stay separate. Pooling them would give it more attempts at each boss, and so a better chance of beating it, than an agent with one run.

Other settings that affect results, such as `--thinking-summaries` or the time limits, are in `run.json` and are not checked. See [the rules for comparable results](methodology.md#rules-for-comparable-results).
