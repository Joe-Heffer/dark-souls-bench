"""Markdown leaderboard from one or more run directories."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from .results import find_runs, is_campaign, load_campaign, load_events, load_run, run_status
from .scoring import Interval, score_gauntlet
from .types import AttemptResult

Run = tuple[dict[str, Any], list[AttemptResult], Path]


def agent_label(meta: dict[str, Any]) -> str:
    agent = meta.get("agent", {})
    label = agent.get("agent", "?")
    if agent.get("model"):
        label = f"{agent['model']} ({agent.get('effort') or 'default'} effort)"
    if not meta.get("show_hud", True):
        label += ", no HUD"
    if meta.get("submitted_by"):
        label += f", submitted by {meta['submitted_by']}"
    return str(label)


def assistance_label(meta: dict[str, Any]) -> str:
    """The help the agents had. Runs with different help are never ranked together."""
    version = meta.get("assistance")
    if version is None:
        return "assistance not recorded"  # from before there was any
    return f"assistance v{version}" if version else "no assistance"


def fmt_milestone(kind: str) -> str:
    return kind.replace("_", " ")


def fmt_milestones(milestones: dict[str, float]) -> str:
    return ", ".join(f"{fmt_milestone(k)} {fmt_time(t)}" for k, t in milestones.items()) or "–"


def fmt_progress(progress: dict[str, Any]) -> dict[str, str]:
    """A campaign's diagnostics as table cells, with a dash where not recorded."""

    def cell(key: str, fmt: Callable[[Any], str]) -> str:
        value = progress.get(key)
        return "–" if value is None else fmt(value)

    return {
        "Best boss damage": cell("best_boss_damage", "{:.0%}".format),
        "Boss encounters": cell("boss_encounters", str),
        "Longest life": cell("longest_life_s", fmt_time),
        "Deaths per hour": cell("deaths_per_hour", "{:.1f}".format),
        "Blocked moves": cell("blocked_move_share", "{:.0%}".format),
    }


def fmt_cost(v: float | None) -> str:
    return "–" if v is None else f"${v:,.2f}"


def _fmt_rate(v: float, ci: Interval | None) -> str:
    return f"{v:.0%}" + (f" ({ci[0]:.0%}–{ci[1]:.0%})" if ci else "")


def fmt_time(seconds: float) -> str:
    m, s = divmod(round(seconds), 60)
    h, m = divmod(m, 60)
    return f"{h}h{m:02d}m" if h else f"{m}m{s:02d}s"


def _campaign_section(runs: list[Run], suffix: str) -> list[str]:
    rows = []
    for meta, _, path in runs:
        if not is_campaign(meta):
            continue
        result = load_campaign(path)
        if result is not None:
            rows.append((meta, result, path))
    if not rows:
        return []
    rows.sort(key=lambda r: r[1].rank_key)
    out = [
        f"## Campaign (New Game){suffix}",
        "",
        "Scored separately from the gauntlet: bosses defeated from a new character "
        "within the time budget. Milestones only separate runs that defeated none.",
        "",
        "| Rank | Agent | Backend | Bosses defeated | Milestones | Deaths | Played | Budget "
        "| Ended by | p50 latency | Timeouts | Invalid steps | Cost | Run |",
        "|---:|---|---|---:|---|---:|---:|---:|---|---:|---:|---:|---:|---|",
    ]
    for i, (meta, r, path) in enumerate(rows, 1):
        out.append(
            f"| {i} | {agent_label(meta)} | {meta.get('backend', '?')} | {r.bosses_defeated} "
            f"| {fmt_milestones(r.milestones)} | {r.deaths} | {fmt_time(r.duration_s)} "
            f"| {fmt_time(float(meta.get('budget_s', 0)))} | {r.outcome} "
            f"| {r.latency_p50_s:.2f}s | {r.timeout_steps} | {r.invalid_steps} "
            f"| {fmt_cost(r.cost_usd)} | `{path.name}` |"
        )
    columns = list(fmt_progress({}))
    out += ["", f"### Campaign progress{suffix}", ""]
    out += ["Diagnostics only: they take no part in the ranking.", ""]
    out += [f"| Rank | Agent | {' | '.join(columns)} | Run |"]
    out += [f"|---:|---|{'---:|' * len(columns)}---|"]
    for i, (meta, r, path) in enumerate(rows, 1):
        cells = " | ".join(fmt_progress(r.progress).values())
        out.append(f"| {i} | {agent_label(meta)} | {cells} | `{path.name}` |")
    for meta, _, path in rows:
        kills = [e for e in load_events(path) if e.kind == "boss_defeated"]
        if not kills:
            continue
        out += ["", f"### Boss kills · {agent_label(meta)} · `{path.name}`", ""]
        out += ["| # | Time | Step | Frame |", "|---:|---:|---:|---|"]
        for e in kills:
            frame = f"`{e.frame}`" if e.frame else "–"
            out.append(f"| {e.count} | {fmt_time(e.elapsed_s)} | {e.step} | {frame} |")
    out.append("")
    return out


def _fmt_score(v: float, ci: Interval | None) -> str:
    return f"{v:.1f}%" + (f" ({ci[0]:.1f}%–{ci[1]:.1f}%)" if ci else "")


def _gauntlet_section(runs: list[Run], suffix: str) -> list[str]:
    rows = []
    for meta, attempts, path in runs:
        if not attempts or is_campaign(meta):
            continue
        score = score_gauntlet(attempts, order=meta.get("scenarios"))
        rows.append((meta, score, path))
    if not rows:
        return []
    rows.sort(key=lambda r: (-r[1].score, -r[1].pass_at_1, -r[1].mean_damage))

    out = [f"## Boss gauntlet{suffix}", ""]
    out += [
        "Ranked by Score (0–100%: 100% for a win, half the boss HP removed otherwise, averaged "
        "over attempts and bosses), with 95% intervals in brackets. Bosses beaten takes the best "
        "of k attempts, so compare it only between runs with the same k. Attempts that ended in "
        "a harness error are left out of every rate.",
        "",
        "| Rank | Agent | Backend | Score | pass@1 | Mean damage | Bosses beaten | k | Errors "
        "| Deaths | p50 latency | Timeouts | Invalid steps | Cost | Run |",
        "|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for i, (meta, s, path) in enumerate(rows, 1):
        out.append(
            f"| {i} | {agent_label(meta)} | {meta.get('backend', '?')} "
            f"| {_fmt_score(s.score, s.score_ci)} "
            f"| {_fmt_rate(s.pass_at_1, s.pass_at_1_ci)} "
            f"| {_fmt_rate(s.mean_damage, s.mean_damage_ci)} "
            f"| {s.bosses_beaten}/{s.bosses_total} "
            f"| {meta.get('attempts_per_boss', '?')} | {s.errors} | {s.deaths} "
            f"| {s.latency_p50_s:.2f}s | {s.timeout_steps} | {s.invalid_steps} "
            f"| {fmt_cost(s.total_cost_usd)} | `{path.name}` |"
        )

    out += ["", f"## Per boss{suffix}", ""]
    for meta, s, path in rows:
        out += [f"### {agent_label(meta)} · `{path.name}`", ""]
        out.append(
            "| Boss | Beaten | Score | Wins | pass@1 | Best damage | Mean damage "
            "| Fastest win | Errors |"
        )
        out.append("|---|:---:|---:|---:|---:|---:|---:|---:|---:|")
        for b in s.bosses:
            fastest = f"{b.best_win_time_s:.0f}s" if b.best_win_time_s is not None else "–"
            out.append(
                f"| {b.scenario_id} | {'✓' if b.beaten else '✗'} | {b.score:.1f}% "
                f"| {b.wins}/{b.attempts} "
                f"| {_fmt_rate(b.pass_at_1, b.pass_at_1_ci)} "
                f"| {b.best_damage:.0%} | {b.mean_damage:.0%} | {fastest} | {b.errors} |"
            )
        out.append("")
    return out


def _unfinished_section(runs: list[Run]) -> list[str]:
    if not runs:
        return []
    out = [
        "## Unfinished runs",
        "",
        "Still running, or stopped early. They are not scored or ranked, because bosses "
        "they did not reach would count as zero.",
        "",
        "| Agent | Backend | Track | Status | Attempts recorded | Wins | Run |",
        "|---|---|---|---|---:|---:|---|",
    ]
    for meta, attempts, path in runs:
        track, done, wins = "campaign", "–", "–"
        if not is_campaign(meta):
            planned = len(meta.get("scenarios", [])) * int(meta.get("attempts_per_boss", 0))
            track = "gauntlet"
            done = f"{len(attempts)}/{planned}" if planned else str(len(attempts))
            wins = str(sum(a.won for a in attempts))
        out.append(
            f"| {agent_label(meta)} | {meta.get('backend', '?')} | {track} "
            f"| {run_status(meta, path)} | {done} | {wins} | `{path.name}` |"
        )
    out.append("")
    return out


def build_report(root: str | Path) -> str:
    runs: list[Run] = [(*load_run(p), p) for p in find_runs(root)]
    if not runs:
        return "No runs found.\n"
    finished = [r for r in runs if run_status(r[0], r[2]) == "finished"]
    # The simulator and the real game are never ranked against each other.
    real = [r for r in finished if r[0].get("backend") != "mock"]
    simulated = [r for r in finished if r[0].get("backend") == "mock"]

    out = ["# Dark Souls Bench results", ""]
    if any(m.get("backend") == "mock" for m, _, _ in runs):
        out += [
            "Runs on the `mock` backend are simulator results, not benchmark results.",
            "",
        ]
    ours = [r for r in real if not r[0].get("submitted_by")]
    community = [r for r in real if r[0].get("submitted_by")]
    groups = ((ours, ""), (community, " · community, not verified"), (simulated, " · simulator"))
    for group, suffix in groups:
        # Nor are runs whose agents had different help.
        for label in sorted({assistance_label(m) for m, _, _ in group}):
            same = [r for r in group if assistance_label(r[0]) == label]
            title = f"{suffix} · {label}"
            out += _gauntlet_section(same, title) + _campaign_section(same, title)
    out += _unfinished_section([r for r in runs if run_status(r[0], r[2]) != "finished"])
    return "\n".join(out)


def build_headline(root: str | Path, *, limit: int = 5) -> str:
    """Markdown headline cards and top-models table for the docsite homepage.

    Uses finished real-game gauntlet runs only (simulator runs are never benchmark results).
    Falls back to placeholders when no finished real-game gauntlet runs exist yet.
    """
    rows = []
    for path in find_runs(root):
        meta, attempts = load_run(path)
        if (
            run_status(meta, path) != "finished"
            or meta.get("backend") == "mock"
            or is_campaign(meta)
            or not attempts
        ):
            continue
        rows.append((meta, score_gauntlet(attempts, order=meta.get("scenarios"))))
    rows.sort(key=lambda r: (-r[1].score, -r[1].pass_at_1, -r[1].mean_damage))

    if not rows:
        return (
            '!!! info "Placeholder results"\n'
            "    Official real-game runs are still being collected. The figures below are "
            "**placeholders** showing the planned homepage layout—they will be replaced "
            "automatically as published runs arrive.\n\n"
            '<div class="grid cards headline-stats" markdown>\n\n'
            "-   **Leading model**\n\n"
            '    <span class="headline-value">TBD</span>\n\n'
            '    <span class="headline-sub">Gauntlet (10 bosses)</span>\n\n'
            "-   **Best score**\n\n"
            '    <span class="headline-value">&mdash;%</span>\n\n'
            '    <span class="headline-sub">95% CI: &mdash;</span>\n\n'
            "-   **pass@1**\n\n"
            '    <span class="headline-value">&mdash;%</span>\n\n'
            '    <span class="headline-sub">Share of attempts won</span>\n\n'
            "-   **Bosses beaten (pass@k)**\n\n"
            '    <span class="headline-value">&mdash; / 10</span>\n\n'
            '    <span class="headline-sub">At least one win</span>\n\n'
            "</div>\n\n"
            "| Rank | Model | Score (0–100%) | pass@1 | Mean damage | Bosses beaten |\n"
            "| :--- | :--- | :---: | :---: | :---: | :---: |\n"
            "| 1 | *Model A (placeholder)* | &mdash;% | &mdash;% | &mdash;% | &mdash; / 10 |\n"
            "| 2 | *Model B (placeholder)* | &mdash;% | &mdash;% | &mdash;% | &mdash; / 10 |\n"
            "| 3 | *Model C (placeholder)* | &mdash;% | &mdash;% | &mdash;% | &mdash; / 10 |\n"
        )

    top_meta, top = rows[0]
    score_sub = (
        f"95% CI: {top.score_ci[0]:.1f}%–{top.score_ci[1]:.1f}%"
        if top.score_ci
        else "0–100% headline score"
    )
    pass_sub = (
        f"95% CI: {top.pass_at_1_ci[0]:.0%}–{top.pass_at_1_ci[1]:.0%}"
        if top.pass_at_1_ci
        else "Share of attempts won"
    )
    boss_noun = "boss" if top.bosses_total == 1 else "bosses"
    lines = [
        '<div class="grid cards headline-stats" markdown>',
        "",
        "-   **Leading model**",
        "",
        f'    <span class="headline-value">{agent_label(top_meta)}</span>',
        "",
        f'    <span class="headline-sub">Gauntlet ({top.bosses_total} {boss_noun})</span>',
        "",
        "-   **Best score**",
        "",
        f'    <span class="headline-value">{top.score:.1f}%</span>',
        "",
        f'    <span class="headline-sub">{score_sub}</span>',
        "",
        "-   **pass@1**",
        "",
        f'    <span class="headline-value">{top.pass_at_1:.0%}</span>',
        "",
        f'    <span class="headline-sub">{pass_sub}</span>',
        "",
        "-   **Bosses beaten (pass@k)**",
        "",
        f'    <span class="headline-value">{top.bosses_beaten} / {top.bosses_total}</span>',
        "",
        '    <span class="headline-sub">At least one win</span>',
        "",
        "</div>",
        "",
        "| Rank | Model | Score (0–100%) | pass@1 | Mean damage | Bosses beaten |",
        "| :--- | :--- | :---: | :---: | :---: | :---: |",
    ]
    for i, (meta, s) in enumerate(rows[:limit], 1):
        lines.append(
            f"| {i} | {agent_label(meta)} | {_fmt_score(s.score, s.score_ci)} "
            f"| {_fmt_rate(s.pass_at_1, s.pass_at_1_ci)} "
            f"| {_fmt_rate(s.mean_damage, s.mean_damage_ci)} "
            f"| {s.bosses_beaten} / {s.bosses_total} |"
        )
    return "\n".join(lines) + "\n"
