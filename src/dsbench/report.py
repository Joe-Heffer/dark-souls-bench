"""Markdown leaderboard from one or more run directories."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .results import find_runs, load_run
from .scoring import score_gauntlet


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


def build_report(root: str | Path) -> str:
    runs = [(*load_run(p), p) for p in find_runs(root)]
    if not runs:
        return "No runs found.\n"
    rows = []
    for meta, attempts, path in runs:
        if not attempts:
            continue
        score = score_gauntlet(attempts, order=meta.get("scenarios"))
        rows.append((meta, score, path))
    rows.sort(key=lambda r: (-r[1].bosses_beaten, -r[1].score))

    out = ["# Dark Souls Bench results", ""]
    out.append(
        "| Rank | Agent | Backend | Bosses beaten | Score | pass@1 | Mean damage | Deaths "
        "| p50 latency | Invalid steps | Cost | Run |"
    )
    out.append("|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|")
    for i, (meta, s, path) in enumerate(rows, 1):
        out.append(
            f"| {i} | {_label(meta)} | {meta.get('backend', '?')} "
            f"| {s.bosses_beaten}/{s.bosses_total} | {s.score:.1f} | {s.pass_at_1:.0%} "
            f"| {s.mean_damage:.0%} | {s.deaths} | {s.latency_p50_s:.2f}s | {s.invalid_steps} "
            f"| {_fmt_cost(s.total_cost_usd)} | `{path.name}` |"
        )

    out += ["", "## Per boss", ""]
    for meta, s, path in rows:
        out += [f"### {_label(meta)} · `{path.name}`", ""]
        out.append("| Boss | Beaten | Wins | Best damage | Mean damage | Fastest win |")
        out.append("|---|:---:|---:|---:|---:|---:|")
        for b in s.bosses:
            fastest = f"{b.best_win_time_s:.0f}s" if b.best_win_time_s is not None else "–"
            out.append(
                f"| {b.scenario_id} | {'✓' if b.beaten else '✗'} | {b.wins}/{b.attempts} "
                f"| {b.best_damage:.0%} | {b.mean_damage:.0%} | {fastest} |"
            )
        out.append("")
    return "\n".join(out)
