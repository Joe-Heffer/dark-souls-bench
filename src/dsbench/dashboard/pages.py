"""The dashboard's Streamlit pages."""

from __future__ import annotations

import os
from pathlib import Path

import streamlit as st

from ..report import assistance_label, fmt_cost, fmt_milestones, fmt_progress, fmt_time
from ..results import load_campaign
from . import RESULTS_ENV, charts, data, published

REFRESH_S = 3
# A model can take a while to answer and a checkpoint to load, so allow for both.
STALLED_AFTER_S = 180
LATEST = "latest"
SIMULATOR_NOTE = "Simulator results, not benchmark results."


def _theme() -> charts.Theme:
    return charts.DARK if st.context.theme.type == "dark" else charts.LIGHT


@st.cache_data(max_entries=2000, show_spinner=False)
def _read(path: str, size: int, modified_ns: int) -> list[data.Row]:
    """A file's rows, read again only when it changes."""
    return data.read_jsonl(Path(path))


def _rows(path: Path) -> list[data.Row]:
    try:
        info = path.stat()
    except OSError:
        return []
    return _read(str(path), info.st_size, info.st_mtime_ns)


@st.cache_data(max_entries=500, show_spinner=False)
def _phase_damage(folder: str, _run: data.Run) -> list[data.Row]:
    return data.damage_by_phase(_run)


def _runs(root: Path) -> list[data.Run]:
    runs, unreadable = data.load_runs(root)
    if unreadable:
        st.warning(f"Could not read: {', '.join(unreadable)}")
    return runs


def _step_table(steps: list[data.Row]) -> None:
    st.dataframe(
        data.step_table(steps),
        hide_index=True,
        width="stretch",
        column_config={
            "Player HP": st.column_config.NumberColumn(format="percent"),
            "Boss HP": st.column_config.NumberColumn(format="percent"),
        },
    )


@st.fragment(run_every=REFRESH_S)
def monitor(root: Path) -> None:
    runs = _runs(root)
    if not runs:
        st.info("No runs yet. This page will pick up the first one when it starts.")
        return
    by_id = {r.id: r for r in runs}
    choice = st.selectbox(
        "Run",
        [LATEST, *by_id],
        format_func=lambda i: (
            "Latest run" if i == LATEST else f"{by_id[i].name} ({by_id[i].status})"
        ),
        key="monitor_run",
    )
    run = runs[0] if choice == LATEST else by_id[choice]
    steps = {key: _rows(path) for key, path in data.step_files(run).items()}
    live = data.live_view(run, steps)

    st.subheader(run.name)
    if run.simulated:
        st.caption(SIMULATOR_NOTE)
    idle = live.idle_s()
    if run.status != "running":
        st.info(f"This run is not in progress. Status: {run.status}.")
    elif idle is not None and idle > STALLED_AFTER_S:
        st.warning(
            f"Nothing recorded for {fmt_time(idle)}. The run may have stopped without "
            "recording how it ended."
        )
    else:
        st.success(
            "Running. Waiting for the first step."
            if not live.steps
            else f"Running. Last step {fmt_time(idle or 0)} ago."
        )

    result = run.attempt(live.key) if live.key else None
    last = live.steps[-1] if live.steps else {}
    tiles = st.columns(4)
    if run.campaign:
        after = last.get("state_after") or {}
        budget = float(run.meta.get("budget_s", 0))
        played = float(last.get("acted_at_s") or 0)
        tiles[0].metric("Bosses defeated", after.get("bosses_defeated", 0))
        tiles[1].metric("Deaths", after.get("deaths", 0))
        tiles[2].metric("Played", f"{fmt_time(played)} of {fmt_time(budget)}")
    else:
        planned = len(run.scenarios) * run.attempts_per_boss
        tiles[0].metric("Attempts finished", f"{len(run.attempts)} of {planned}")
        tiles[1].metric("Attempts won", sum(a.won for a in run.attempts))
        beaten = {a.scenario_id for a in run.attempts if a.won}
        tiles[2].metric("Bosses beaten", f"{len(beaten)} of {len(run.scenarios)}")
    tiles[3].metric("Cost so far", fmt_cost(live.cost_usd))
    tiles = st.columns(4)
    tiles[0].metric("Step", last.get("step", "–"))
    latency = last.get("latency_s")
    tiles[1].metric("Last decision", "–" if latency is None else f"{latency:.1f}s")
    tiles[2].metric("Steps in run", live.total_steps)
    tiles[3].metric("Invalid steps", live.invalid_steps)

    if live.key:
        outcome = f" ({result.outcome})" if result else ""
        st.subheader(data.attempt_name(run, live.key) + outcome)
        hp = data.hp_timeline(live.steps)
        if hp:
            st.altair_chart(charts.hp_chart(hp, _theme()))
        st.altair_chart(charts.latency_chart(live.steps, _theme()))
        st.markdown("**Latest steps**")
        _step_table(live.steps[:-11:-1])
        frame = data.image_file(run, last.get("frame"))
        if frame:
            st.image(str(frame), caption=f"Screen at step {last['step']}")


def _boss_set_name(runs: list[data.Run], key: tuple[tuple[str, ...], int]) -> str:
    ids, k = key
    run = next(r for r in runs if r.boss_set == key)
    names = [run.boss_name(i) for i in ids]
    which = ", ".join(names) if len(names) <= 3 else f"{len(names)} bosses, {names[0]} first"
    return f"{which} × {k} attempt{'' if k == 1 else 's'}"


def compare(root: Path) -> None:
    runs = _runs(root)
    finished = [r for r in runs if r.status == "finished"]
    if len(finished) < len(runs):
        st.caption(
            f"{len(runs) - len(finished)} unfinished run(s) left out: bosses they did not "
            "reach would count as zero. See them under Monitor."
        )
    if not finished:
        st.info("No finished runs yet.")
        return

    left, middle, right, far_right = st.columns(4)
    backends = [b for b in (False, True) if any(r.simulated is b for r in finished)]
    simulated = left.selectbox(
        "Backend", backends, format_func=lambda b: "Simulator" if b else "Real game"
    )
    chosen = [r for r in finished if r.simulated is simulated]
    huds = [h for h in (True, False) if any(r.show_hud is h for r in chosen)]
    hud = middle.selectbox("Track", huds, format_func=lambda h: "HUD" if h else "No HUD")
    chosen = [r for r in chosen if r.show_hud is hud]
    helps = sorted({assistance_label(r.meta) for r in chosen})
    help_given = far_right.selectbox("Assistance", helps)
    chosen = [r for r in chosen if assistance_label(r.meta) == help_given]
    gauntlets = [r for r in chosen if not r.campaign and r.attempts]
    if gauntlets:
        sets = sorted(
            {r.boss_set for r in gauntlets}, key=lambda s: (len(s[0]), s[1]), reverse=True
        )
        boss_set = right.selectbox(
            "Bosses and attempts", sets, format_func=lambda s: _boss_set_name(gauntlets, s)
        )
        gauntlets = [r for r in gauntlets if r.boss_set == boss_set]
    if simulated:
        st.warning(SIMULATOR_NOTE)
    if gauntlets:
        _compare_gauntlets(gauntlets)
    _campaigns([r for r in chosen if r.campaign])


def _compare_gauntlets(runs: list[data.Run]) -> None:
    theme = _theme()
    board = data.leaderboard(runs)
    names = [row["Run"] for row in board]
    percent = st.column_config.NumberColumn(format="percent")

    st.subheader("Leaderboard")
    rates = {"pass@1": percent, "Mean damage": percent}
    st.dataframe(board, hide_index=True, width="stretch", column_config=rates)
    st.caption(
        "Ranked by pass@1, then mean damage. Attempts that ended in a harness error are "
        "left out of every rate. Each boss gets only a few attempts, so small differences "
        "between runs are mostly chance. Times are UTC."
    )

    st.subheader("Bosses")
    grid = data.boss_grid(runs)
    bosses = [runs[0].boss_name(s) for s in runs[0].scenarios]
    st.altair_chart(charts.boss_heatmap(grid, names, bosses, theme))
    st.caption("Colour is the best damage of any attempt. The label is attempts won.")

    st.subheader("Latency and damage")
    attempts = data.attempt_rows(runs)
    st.altair_chart(charts.latency_damage_chart(attempts, theme))
    st.caption("Each dot is one attempt. Harness errors are left out.")
    with st.expander("All attempts as a table"):
        st.dataframe(attempts, hide_index=True, width="stretch", column_config={"damage": percent})

    phases = [row for r in runs for row in _phase_damage(str(r.path), r)]
    if phases:
        st.subheader("Damage taken while thinking or acting")
        st.altair_chart(charts.phase_chart(phases, names, theme))
        with st.expander("Damage as a table"):
            st.dataframe(phases, hide_index=True, width="stretch")

    priced = [row for row in board if row["Cost ($)"] is not None]
    if priced:
        st.subheader("Cost and score")
        st.altair_chart(charts.cost_chart(priced, theme))


def _campaigns(runs: list[data.Run]) -> None:
    results = [(r, c) for r in runs if (c := load_campaign(r.path)) is not None]
    if not results:
        return
    results.sort(key=lambda x: x[1].rank_key)
    st.subheader("Campaigns (New Game)")
    st.dataframe(
        [
            {
                "Run": r.name,
                "Bosses defeated": c.bosses_defeated,
                "Milestones": fmt_milestones(c.milestones),
                **fmt_progress(c.progress),
                "Deaths": c.deaths,
                "Played": fmt_time(c.duration_s),
                "Budget": fmt_time(float(r.meta.get("budget_s", 0))),
                "Ended by": c.outcome,
                "Latency p50 (s)": c.latency_p50_s,
                "Invalid steps": c.invalid_steps,
                "Cost ($)": c.cost_usd,
                "Folder": r.id,
            }
            for r, c in results
        ],
        hide_index=True,
        width="stretch",
    )
    st.caption("Compare only campaigns with the same budget.")


def inspect(root: Path) -> None:
    runs = {r.id: r for r in _runs(root)}
    if not runs:
        st.info("No runs yet.")
        return
    left, right = st.columns(2)
    run = runs[left.selectbox("Run", list(runs), format_func=lambda i: runs[i].name)]
    try:
        published.fetch_details(run.path)
    except OSError as exc:
        st.error(f"Could not download this run: {exc}")
        return
    files = data.step_files(run)
    if run.simulated:
        st.caption(SIMULATOR_NOTE)
    if not files:
        st.info("This run has no recorded steps.")
        return

    def describe(key: str) -> str:
        result = run.attempt(key)
        ending = f": {result.outcome}, {result.boss_damage_fraction:.0%}" if result else ""
        return data.attempt_name(run, key) + ending

    key = right.selectbox("Attempt", list(files), format_func=describe)
    steps = _rows(files[key])
    if not steps:
        st.info("This attempt has no recorded steps.")
        return
    numbers = [int(s["step"]) for s in steps]
    number = (
        st.select_slider("Step", numbers, value=numbers[-1], key=f"step_{run.id}_{key}")
        if len(numbers) > 1
        else numbers[0]
    )
    step = steps[numbers.index(number)]
    hp = data.hp_timeline(steps)
    if hp:
        st.altair_chart(charts.hp_chart(hp, _theme(), mark_step=number))

    left, right = st.columns(2)
    left.markdown(f"**Step {number}**")
    # Model output is shown as plain text, never as Markdown or HTML.
    left.text(f"Actions: {data.describe_actions(step.get('actions', []))}")
    if step.get("note"):
        left.text(f"Note: {step['note']}")
    if step.get("error"):
        left.error("This step was invalid.")
        left.text(step["error"])
    traces = _rows(run.path / "traces" / f"{key}.jsonl")
    trace = next((t for t in traces if t.get("step") == number), None)
    if trace:
        left.markdown("**Reply**")
        left.code(data.reply_text(trace), language=None, wrap_lines=True)
        with left.expander("Prompt"):
            st.code(str(trace.get("prompt", "")), language=None, wrap_lines=True)
    frame = data.image_file(run, step.get("frame"))
    final = data.image_file(run, f"final_frames/{key}.jpg")
    if frame:
        right.image(str(frame), caption=f"Screen at step {number}")
    if final:
        right.image(str(final), caption="Screen when the attempt ended")
    st.markdown("**All steps**")
    _step_table(steps)


def main() -> None:
    st.set_page_config(page_title="Dark Souls Bench", layout="wide")
    st.title("Dark Souls Bench")
    root = Path(os.environ.get(RESULTS_ENV, "results"))
    pages = {"Monitor": monitor, "Compare": compare, "Inspect": inspect}
    if published.is_published():
        del pages["Monitor"]  # published runs have all finished
    page = st.radio("Page", list(pages), horizontal=True, label_visibility="collapsed")
    pages[page](root)
