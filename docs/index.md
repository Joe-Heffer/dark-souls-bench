---
title: Dark Souls Bench
hide:
  - navigation
  - toc
---

# Dark Souls Bench

**An AI evaluation harness: can a model beat the bosses of *Dark Souls Remastered*?**

Agents see the game screen (plus optional HUD numbers) and act through a virtual gamepad in real time—the game does not pause while the model thinks.

---

## Headline benchmark results

!!! info "Placeholder results"
    Official real-game runs are still being collected. The figures below are **placeholders** showing the planned homepage layout—replace them as published runs arrive.

<div class="grid cards headline-stats" markdown>

-   **Leading model**

    <span class="headline-value">TBD</span>

    <span class="headline-sub">Gauntlet (10 bosses)</span>

-   **Best pass@1**

    <span class="headline-value">&mdash;%</span>

    <span class="headline-sub">95% CI: &mdash;</span>

-   **Mean HP removed**

    <span class="headline-value">&mdash;%</span>

    <span class="headline-sub">Across all attempts</span>

-   **Bosses beaten (pass@k)**

    <span class="headline-value">&mdash; / 10</span>

    <span class="headline-sub">At least one win</span>

</div>

| Rank | Model | pass@1 | Mean HP removed | Bosses beaten | Score (0–100) |
| :--- | :--- | :---: | :---: | :---: | :---: |
| 1 | *Model A (placeholder)* | &mdash;% | &mdash;% | &mdash; / 10 | &mdash; |
| 2 | *Model B (placeholder)* | &mdash;% | &mdash;% | &mdash; / 10 | &mdash; |
| 3 | *Model C (placeholder)* | &mdash;% | &mdash;% | &mdash; / 10 | &mdash; |

[:octicons-arrow-right-24: Full results & leaderboard](results.md){ .md-button .md-button--primary }
[:octicons-graph-24: Open the dashboard](results/dashboard/){ .md-button }

---

## Two evaluation tracks

<div class="grid cards" markdown>

-   :material-sword-cross:{ .lg .middle } **Gauntlet**

    ---

    Ten bosses defined in `scenarios/gauntlet.yaml`, each launched from a checkpoint save at the fog gate.

    Headline metric: **pass@1** (the share of attempts won, with a 95% confidence interval). Mean HP removed, bosses beaten (**pass@k**) and a 0–100 score are also reported.

    [:octicons-arrow-right-24: Methodology & scoring](methodology.md)

-   :material-map-marker-path:{ .lg .middle } **Campaign**

    ---

    A separate New Game track played for a fixed time budget (default 2 hours), counting bosses defeated from scratch without checkpoint resets.

    [:octicons-arrow-right-24: CLI reference](cli.md)

</div>

## Quick start (simulator)

!!! note "Simulator results are not benchmark results"
    The built-in simulator is for development and testing only; simulator scores are never benchmark results.

```bash
uv sync --extra claude
uv run dsbench run --agent scripted
uv run dsbench run --agent claude --only asylum_demon --attempts 1
uv run dsbench report results -o results/REPORT.md
```

## Explore the documentation

<div class="grid cards" markdown>

-   :material-rocket-launch:{ .lg .middle } **Getting started**

    ---

    Install `dsbench`, run the simulator on any OS and configure API credentials.

    [:octicons-arrow-right-24: Installation & simulator](getting-started.md)

-   :material-robot:{ .lg .middle } **Agents**

    ---

    Built-in agents (Claude, OpenAI, Gemini, OpenRouter and baselines) and how to write custom agents.

    [:octicons-arrow-right-24: Agents guide](agents.md)

-   :material-console:{ .lg .middle } **CLI & Dashboard**

    ---

    Command reference for `run`, `campaign`, `report`, `dashboard` and `calibrate`, plus the live Streamlit dashboard.

    [:octicons-arrow-right-24: CLI reference](cli.md) &middot; [:octicons-arrow-right-24: Dashboard](dashboard.md)

-   :material-desktop-classic:{ .lg .middle } **Real-game setup**

    ---

    Run the harness against *Dark Souls Remastered* on Windows or Linux (Proton and Hyprland).

    [:octicons-arrow-right-24: Windows](setup-windows.md) &middot; [:octicons-arrow-right-24: Linux](setup-linux.md)

-   :material-database-search:{ .lg .middle } **Data & X-ray**

    ---

    JSON Lines schema for recorded runs, and `dsbench xray` for reading engine state over local HTTP.

    [:octicons-arrow-right-24: Recorded data](data.md) &middot; [:octicons-arrow-right-24: X-ray](xray.md)

-   :material-code-braces:{ .lg .middle } **Architecture & related work**

    ---

    Repository layout, development commands, project status and how this benchmark compares to DSLE and VideoGameBench.

    [:octicons-arrow-right-24: Architecture](architecture.md) &middot; [:octicons-arrow-right-24: Related work](related-work.md)

</div>
