"""Markdown leaderboard from one or more run directories."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .results import find_runs, is_campaign, load_campaign, load_events, load_run
from .scoring import Interval, score_gauntlet


def _label(meta: dict[str, Any]) -> str:
    agent = meta.get("agent", {})
    label = agent.get("agent", "?")
    if agent.get("model"):
        label = f"{agent['model']} ({agent.get('effort', '?')} effort)"
    if not meta.get("show_hud", True):
        label += ", no HUD"
    return str(label)


def _fmt_cost(v: float | None) -> str:
    return "–" if v is None else f"${v:,.2f}"


def _fmt_rate(v: float, ci: Interval | None) -> str:
    return f"{v:.0%}" + (f" ({ci[0]:.0%}–{ci[1]:.0%})" if ci else "")


def _fmt_time(seconds: float) -> str:
    m, s = divmod(round(seconds), 60)
    h, m = divmod(m, 60)
    return f"{h}h{m:02d}m" if h else f"{m}m{s:02d}s"


def _campaign_section(runs: list[tuple[dict[str, Any], Path]]) -> list[str]:
    rows = []
    for meta, path in runs:
        result = load_campaign(path)
        if result is not None:
            rows.append((meta, result, path))
    if not rows:
        return []
    # More bosses first; among equals, whoever got there sooner.
    rows.sort(key=lambda r: (-r[1].bosses_defeated, sum(r[1].boss_times_s)))
    out = [
        "## Campaign (New Game)",
        "",
        "Scored separately from the gauntlet: bosses defeated from a new character "
        "within the time budget.",
        "",
        "| Rank | Agent | Backend | Bosses defeated | Deaths | Played | Budget | Ended by "
        "| p50 latency | Timeouts | Invalid steps | Cost | Run |",
        "|---:|---|---|---:|---:|---:|---:|---|---:|---:|---:|---:|---|",
    ]
    for i, (meta, r, path) in enumerate(rows, 1):
        out.append(
            f"| {i} | {_label(meta)} | {meta.get('backend', '?')} | {r.bosses_defeated} "
            f"| {r.deaths} | {_fmt_time(r.duration_s)} "
            f"| {_fmt_time(float(meta.get('budget_s', 0)))} | {r.outcome} "
            f"| {r.latency_p50_s:.2f}s | {r.timeout_steps} | {r.invalid_steps} "
            f"| {_fmt_cost(r.cost_usd)} | `{path.name}` |"
        )
    for meta, _, path in rows:
        kills = [e for e in load_events(path) if e.kind == "boss_defeated"]
        if not kills:
            continue
        out += ["", f"### Boss kills · {_label(meta)} · `{path.name}`", ""]
        out += ["| # | Time | Step | Frame |", "|---:|---:|---:|---|"]
        for e in kills:
            frame = f"`{e.frame}`" if e.frame else "–"
            out.append(f"| {e.count} | {_fmt_time(e.elapsed_s)} | {e.step} | {frame} |")
    out.append("")
    return out


def build_report(root: str | Path) -> str:
    runs = [(*load_run(p), p) for p in find_runs(root)]
    if not runs:
        return "No runs found.\n"
    campaign = _campaign_section([(m, p) for m, _, p in runs if is_campaign(m)])
    rows = []
    for meta, attempts, path in runs:
        if not attempts or is_campaign(meta):
            continue
        score = score_gauntlet(attempts, order=meta.get("scenarios"))
        rows.append((meta, score, path))
    rows.sort(key=lambda r: (-r[1].pass_at_1, -r[1].mean_damage))

    out = ["# Dark Souls Bench results", ""]
    if any(m.get("backend") == "mock" for m, _, _ in runs):
        out += [
            "Runs on the `mock` backend are simulator results, not benchmark results.",
            "",
        ]
    if not rows:
        return "\n".join(out + campaign)
    out += [
        "## Boss gauntlet",
        "",
        "Ranked by pass@1, then mean damage, with 95% intervals in brackets. Bosses beaten and "
        "score take the best of k attempts, so compare them only between runs with the same k. "
        "Attempts that ended in a harness error are left out of every rate.",
        "",
        "| Rank | Agent | Backend | pass@1 | Mean damage | Bosses beaten | Score | k | Errors "
        "| Deaths | p50 latency | Timeouts | Invalid steps | Cost | Run |",
        "|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for i, (meta, s, path) in enumerate(rows, 1):
        out.append(
            f"| {i} | {_label(meta)} | {meta.get('backend', '?')} "
            f"| {_fmt_rate(s.pass_at_1, s.pass_at_1_ci)} "
            f"| {_fmt_rate(s.mean_damage, s.mean_damage_ci)} "
            f"| {s.bosses_beaten}/{s.bosses_total} | {s.score:.1f} "
            f"| {meta.get('attempts_per_boss', '?')} | {s.errors} | {s.deaths} "
            f"| {s.latency_p50_s:.2f}s | {s.timeout_steps} | {s.invalid_steps} "
            f"| {_fmt_cost(s.total_cost_usd)} | `{path.name}` |"
        )

    out += ["", "## Per boss", ""]
    for meta, s, path in rows:
        out += [f"### {_label(meta)} · `{path.name}`", ""]
        out.append(
            "| Boss | Beaten | Wins | pass@1 | Best damage | Mean damage | Fastest win | Errors |"
        )
        out.append("|---|:---:|---:|---:|---:|---:|---:|---:|")
        for b in s.bosses:
            fastest = f"{b.best_win_time_s:.0f}s" if b.best_win_time_s is not None else "–"
            out.append(
                f"| {b.scenario_id} | {'✓' if b.beaten else '✗'} | {b.wins}/{b.attempts} "
                f"| {_fmt_rate(b.pass_at_1, b.pass_at_1_ci)} "
                f"| {b.best_damage:.0%} | {b.mean_damage:.0%} | {fastest} | {b.errors} |"
            )
        out.append("")
    return "\n".join(out + campaign)
