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

## Publishing results

The [results page](https://joe-heffer.github.io/dark-souls-bench/results/) of the website has the leaderboard and this dashboard, without the Monitor page. To add finished runs to it:

```bash
uv run dsbench publish results/<run id>
```

**Look through the run first.** Everything uploaded is public, including model prompts and replies, and screenshots of the end of each attempt and of campaign events. Screenshots of every step (`--save-frames`) are left out. Simulator and unfinished runs are refused.

The command needs the [GitHub CLI](https://cli.github.com), signed in with write access to the repository. It attaches one zip per run to the GitHub release named `results`, then starts the Docs workflow, which rebuilds the website from those files. No results are committed to the repository.

To withdraw a run, delete its zip from the release and run the Docs workflow again.

To preview the website with the runs in your own results folder, simulator runs included, use `make docs-preview` and open <http://127.0.0.1:8000>.

The published dashboard is the same code, run in the visitor's browser by [stlite](https://github.com/whitphx/stlite). The visitor's browser downloads stlite and Python packages from public CDNs. When Streamlit is upgraded in `uv.lock`, move the stlite version in `src/dsbench/dashboard/site.html` to one with the same Streamlit release.

## What is compared

Only finished runs are compared. Real-game and simulator runs, HUD and no-HUD runs, and runs with different [assistance](methodology.md#assistance), are never shown together, and gauntlet runs are only compared when they attempted the same bosses the same number of times. Simulator results are never benchmark results.

Repeat runs of one agent stay separate. Pooling them would give it more attempts at each boss, and so a better chance of beating it, than an agent with one run.

Other settings that affect results, such as `--thinking-summaries` or the time limits, are in `run.json` and are not checked. See [the rules for comparable results](methodology.md#rules-for-comparable-results).
