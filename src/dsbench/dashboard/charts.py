"""Altair charts for the dashboard."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import altair as alt

# Streamlit and Altair load pandas and numpy on first use, which fails if two browsers
# connect at once and one finds the other's import half done. Load them up front.
import pandas as pd

from .data import Row


@dataclass(frozen=True)
class Theme:
    surface: str
    ink: str
    muted: str
    first: str  # the two series colours, distinguishable with colour blindness
    second: str
    ramp: tuple[str, str, str]  # zero to full
    text_on_full: str


LIGHT = Theme(
    "#ffffff", "#191919", "#666666", "#257de0", "#f47230", ("#cce3fd", "#519ced", "#0e3d7e"), "#fff"
)
DARK = Theme(
    "#191919", "#efefef", "#9c9c9c", "#338ced", "#e76624", ("#0e3d7e", "#338ced", "#cce3fd"), "#000"
)

_PERCENT = alt.Axis(format="%", tickCount=5)
_UNIT = alt.Scale(domain=[0, 1])
# Run names are "agent · time": put the two parts on separate lines.
_RUN_AXIS = alt.Axis(
    labelExpr="split(datum.label, ' · ')", labelLimit=260, labelOverlap=False, title=None
)

_BOSS_AXIS = alt.Axis(title=None, labelAngle=-40, labelLimit=200, labelOverlap=False)


def _chart(rows: list[Row]) -> alt.Chart:
    # Altair checks inline rows one by one, which takes seconds for a long attempt.
    # Streamlit sends a data frame separately, as Arrow.
    return alt.Chart(pd.DataFrame(rows))


def hp_chart(rows: list[Row], theme: Theme, *, mark_step: int | None = None) -> Any:
    lines = (
        _chart(rows)
        .mark_line(strokeWidth=2, point=alt.OverlayMarkDef(size=30))
        .encode(
            x=alt.X("t:Q", title="Game time (s)"),
            y=alt.Y("hp:Q", title="HP", axis=_PERCENT, scale=_UNIT),
            color=alt.Color(
                "who:N",
                title=None,
                scale=alt.Scale(domain=["Player", "Boss"], range=[theme.first, theme.second]),
                legend=alt.Legend(orient="top"),
            ),
            detail="segment:N",
            tooltip=[
                alt.Tooltip("who:N", title="Bar"),
                alt.Tooltip("hp:Q", title="HP", format=".0%"),
                alt.Tooltip("t:Q", title="Game time (s)", format=".1f"),
                alt.Tooltip("step:Q", title="Step"),
            ],
        )
    )
    marked = [r for r in rows if r["step"] == mark_step][-1:]
    if not marked:
        return lines.properties(height=280)
    rule = _chart(marked).mark_rule(color=theme.muted).encode(x="t:Q")
    return (rule + lines).properties(height=280)


def latency_chart(steps: list[Row], theme: Theme) -> Any:
    rows = [{k: s.get(k) for k in ("step", "elapsed_s", "latency_s")} for s in steps]
    return (
        _chart(rows)
        .mark_line(strokeWidth=2, color=theme.first, point=alt.OverlayMarkDef(size=30))
        .encode(
            x=alt.X("elapsed_s:Q", title="Game time (s)"),
            y=alt.Y("latency_s:Q", title="Decision latency (s)"),
            tooltip=[
                alt.Tooltip("step:Q", title="Step"),
                alt.Tooltip("latency_s:Q", title="Latency (s)", format=".2f"),
            ],
        )
        .properties(height=180)
    )


def boss_heatmap(rows: list[Row], runs: list[str], bosses: list[str], theme: Theme) -> Any:
    base = _chart(rows).encode(
        x=alt.X(
            "boss:N",
            sort=bosses,
            axis=_BOSS_AXIS,
        ),
        y=alt.Y("run:N", sort=runs, axis=_RUN_AXIS),
        tooltip=[
            alt.Tooltip("run:N", title="Run"),
            alt.Tooltip("boss:N", title="Boss"),
            alt.Tooltip("wins:N", title="Attempts won"),
            alt.Tooltip("best:Q", title="Best damage", format=".0%"),
            alt.Tooltip("mean:Q", title="Mean damage", format=".0%"),
            alt.Tooltip("each:N", title="Each attempt"),
        ],
    )
    cells = base.mark_rect(stroke=theme.surface, strokeWidth=2).encode(
        color=alt.Color(
            "best:Q",
            title="Best damage",
            scale=alt.Scale(domain=[0, 0.5, 1], range=list(theme.ramp)),
            legend=alt.Legend(format="%", orient="top"),
        )
    )
    dark_half = "datum.best > 0.6" if theme is LIGHT else "datum.best > 0.4"
    text = base.mark_text().encode(
        text="wins:N",
        color=alt.condition(dark_half, alt.value(theme.text_on_full), alt.value(theme.ink)),
    )
    return (cells + text).properties(height=alt.Step(34))


def latency_damage_chart(rows: list[Row], theme: Theme) -> Any:
    return (
        _chart(rows)
        .mark_circle(size=90, opacity=0.8, stroke=theme.surface, strokeWidth=1)
        .encode(
            x=alt.X("latency:Q", title="Median decision latency (s)"),
            y=alt.Y("damage:Q", title="Boss HP removed", axis=_PERCENT, scale=_UNIT),
            color=alt.Color(
                "result:N",
                title=None,
                scale=alt.Scale(domain=["Won", "Not won"], range=[theme.first, theme.second]),
                legend=alt.Legend(orient="top"),
            ),
            tooltip=[
                alt.Tooltip("run:N", title="Run"),
                alt.Tooltip("boss:N", title="Boss"),
                alt.Tooltip("attempt:Q", title="Attempt"),
                alt.Tooltip("outcome:N", title="Outcome"),
                alt.Tooltip("damage:Q", title="Boss HP removed", format=".0%"),
                alt.Tooltip("latency:Q", title="Latency (s)", format=".2f"),
            ],
        )
        .properties(height=320)
    )


def phase_chart(rows: list[Row], runs: list[str], theme: Theme) -> Any:
    return (
        _chart(rows)
        .mark_bar(size=14, cornerRadiusEnd=4)
        .encode(
            x=alt.X("damage:Q", title="Damage taken per attempt (HP points)"),
            y=alt.Y("run:N", sort=runs, axis=_RUN_AXIS),
            yOffset=alt.YOffset("phase:N", sort=["Thinking", "Acting"]),
            color=alt.Color(
                "phase:N",
                title=None,
                sort=["Thinking", "Acting"],
                scale=alt.Scale(domain=["Thinking", "Acting"], range=[theme.first, theme.second]),
                legend=alt.Legend(orient="top"),
            ),
            tooltip=[
                alt.Tooltip("run:N", title="Run"),
                alt.Tooltip("phase:N", title="While"),
                alt.Tooltip("damage:Q", title="Damage per attempt", format=".0f"),
                alt.Tooltip("hits:Q", title="Hits per attempt", format=".1f"),
            ],
        )
        .properties(height=alt.Step(18))
    )


def cost_chart(rows: list[Row], theme: Theme) -> Any:
    points = _chart(rows).encode(
        x=alt.X("Cost ($):Q", title="Cost of the run ($)", scale=alt.Scale(zero=True)),
        y=alt.Y("Score:Q", title="Score", scale=alt.Scale(domain=[0, 100])),
        tooltip=["Run:N", "Bosses beaten:N", "Score:Q", alt.Tooltip("Cost ($):Q", format=".2f")],
    )
    dots = points.mark_circle(size=110, color=theme.first)
    if len(rows) > 6:  # names would collide; the tooltip and leaderboard have them
        return dots.properties(height=320)
    names = (
        points.transform_calculate(label="split(datum.Run, ' · ')")
        .mark_text(align="center", dy=-26, color=theme.muted, limit=260)
        .encode(text="label:N")
    )
    return (dots + names).properties(height=320)
