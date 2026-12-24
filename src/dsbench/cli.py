"""Command-line entry point for `dsbench`: running, reporting, calibration and X-ray."""

from __future__ import annotations

import argparse
import json
import logging
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING

from .agents import make_agent
from .agents.base import DEFAULT_DECISION_TIMEOUT_S, require_known_cost
from .agents.openai_compat import PROVIDERS
from .assist import ASSISTANCE_VERSION
from .backends import make_backend, make_campaign_backend
from .dashboard import launch
from .publish import build_site, pack_run, publish
from .report import build_report, fmt_milestone, fmt_progress
from .results import RunRecorder, new_run_id
from .runner import RequestFailures, RequestsFailingError, run_campaign, run_gauntlet
from .scenarios import DEFAULT_SCENARIOS, load_scenarios
from .verify import unpack, verify_run

if TYPE_CHECKING:
    from .backends.dsr.capture import WindowCapture
    from .backends.dsr.gamepad import Pad

AGENTS = [
    "random",
    "scripted",
    "claude",
    "openai",
    "openrouter",
    "openrouter-decision",
    *PROVIDERS,
]
# Agents that have a default model, or none at all.
NO_MODEL_NEEDED = {"random", "scripted", "claude"}
# Agents whose endpoint --base-url can change.
TAKES_BASE_URL = {"openai", *PROVIDERS}
SUBMIT_URL = "https://github.com/Joe-Heffer/dark-souls-bench/issues/new?template=submit_run.yml"


@contextmanager
def _recorded(recorder: RunRecorder) -> Iterator[None]:
    """Note in run.json if the run stops before its results are in."""
    try:
        yield
    except BaseException as exc:
        recorder.close("interrupted" if isinstance(exc, KeyboardInterrupt) else "failed")
        raise


def cmd_run(args: argparse.Namespace) -> int:
    scenarios = load_scenarios(args.scenarios, only=args.only)
    agent = make_agent(
        args.agent,
        seed=args.seed,
        model=args.model,
        effort=args.effort,
        frames_in_context=args.frames,
        use_fallbacks=not args.no_fallbacks,
        decision_timeout_s=args.decision_timeout,
        thinking_summaries=args.thinking_summaries,
        base_url=args.base_url,
    )
    if args.backend == "mock":
        backend = make_backend("mock", seed=args.seed)
    else:
        backend = make_backend("dsr", config=args.dsr_config, launch=args.launch)

    meta = {
        "agent": agent.describe(),
        "backend": args.backend,
        "backend_settings": backend.describe(),
        "simulated_latency": not args.no_simulated_latency,
        "save_frames": args.save_frames,
        "scenarios": [s.id for s in scenarios],
        "scenario_definitions": [asdict(s) for s in scenarios],
        "attempts_per_boss": args.attempts,
        "show_hud": not args.no_hud,
        "assistance": 0 if args.no_assistance else ASSISTANCE_VERSION,
        "max_steps": args.max_steps,
        "seed": args.seed,
    }
    label = agent.describe().get("model") or args.agent
    recorder = RunRecorder(
        args.out, new_run_id(f"{label}_{args.backend}"), meta, save_frames=args.save_frames
    )
    try:
        with _recorded(recorder):
            results = run_gauntlet(
                backend,
                agent,
                scenarios,
                args.attempts,
                recorder=recorder,
                max_steps=args.max_steps,
                show_hud=not args.no_hud,
                assist=not args.no_assistance,
                simulate_latency=not args.no_simulated_latency,
            )
    except RequestsFailingError as exc:
        print(f"Run stopped: {exc}\nResults so far: {recorder.dir}")
        return 1
    finally:
        backend.close()
    score = recorder.finish(results)
    print(
        f"\n{label}: score {score.score:.1f}% "
        f"(pass@1 {score.pass_at_1:.0%}, mean damage {score.mean_damage:.0%}, "
        f"beat {score.bosses_beaten}/{score.bosses_total} bosses in best of {args.attempts})"
    )
    if score.errors:
        print(f"{score.errors} attempt(s) ended in a harness error and are not scored.")
    print(f"Results: {recorder.dir}")
    return 0


def _report_checks(run_dir: Path) -> bool:
    problems = verify_run(run_dir)
    for problem in problems:
        print(f"  {problem}")
    print(f"{run_dir.name}: {'failed' if problems else 'passed'} the checks")
    return not problems


def cmd_verify(args: argparse.Namespace) -> int:
    path = Path(args.run)
    if path.suffix == ".zip":
        try:
            Path(args.out).mkdir(parents=True, exist_ok=True)
            path = unpack(path, Path(args.out))
        except (ValueError, OSError) as exc:
            raise SystemExit(f"error: {exc}") from exc
    return 0 if _report_checks(path) else 1


def cmd_pack(args: argparse.Namespace) -> int:
    run_dir = Path(args.run).resolve()
    if not _report_checks(run_dir):
        return 1
    archive = pack_run(run_dir, run_dir.parent)
    print(f"Attach {archive} to a new issue:\n{SUBMIT_URL}")
    return 0


def parse_duration(text: str) -> float:
    """Seconds from "90", "90s", "10m", "2h" or "1h30m"."""
    t = text.strip().lower()
    if not t:
        raise argparse.ArgumentTypeError("empty duration")
    try:
        return float(t)
    except ValueError:
        pass
    total, num = 0.0, ""
    units = {"h": 3600.0, "m": 60.0, "s": 1.0}
    for ch in t:
        if ch.isdigit() or ch == ".":
            num += ch
        elif ch in units and num:
            total += float(num) * units[ch]
            num = ""
        else:
            raise argparse.ArgumentTypeError(f"bad duration {text!r}; use e.g. 90s, 10m, 2h")
    if num:
        raise argparse.ArgumentTypeError(f"bad duration {text!r}; give a unit after {num}")
    return total


def positive_seconds(text: str) -> float:
    seconds = parse_duration(text)
    if not 0 < seconds < float("inf"):
        raise argparse.ArgumentTypeError(f"bad duration {text!r}; it must be more than zero")
    return seconds


def _add_frame_and_timeout_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--frames",
        type=int,
        default=2,
        help="screenshots per request: the current one, and others about 0.2s apart before it",
    )
    parser.add_argument(
        "--decision-timeout",
        type=positive_seconds,
        default=DEFAULT_DECISION_TIMEOUT_S,
        help="give up on a model reply after this long and wait instead (default 10s)",
    )


def _add_assistance_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--no-assistance",
        action="store_true",
        help="leave out the general tips, stuck notes and longer history (a separate track)",
    )


def _wait_for_player() -> None:
    print(
        "\nCreate the standard character in the game window (Knight, no gift,\n"
        "default appearance) and get to the point where you control them.\n"
        "Then press Enter here to hand over to the agent.",
        flush=True,
    )
    input()


def cmd_campaign(args: argparse.Namespace) -> int:
    agent = make_agent(
        args.agent,
        seed=args.seed,
        model=args.model,
        effort=args.effort,
        frames_in_context=args.frames,
        use_fallbacks=not args.no_fallbacks,
        decision_timeout_s=args.decision_timeout,
        thinking_summaries=args.thinking_summaries,
        base_url=args.base_url,
    )
    try:
        require_known_cost(agent, args.max_cost)
    except ValueError as exc:
        raise SystemExit(f"error: {exc}") from exc
    if args.backend == "mock":
        backend = make_campaign_backend("mock", seed=args.seed)
    else:
        backend = make_campaign_backend(
            "dsr", config=args.dsr_config, manual_start=_wait_for_player, launch=args.launch
        )
    meta = {
        "mode": "campaign",
        "agent": agent.describe(),
        "backend": args.backend,
        "backend_settings": backend.describe(),
        "simulated_latency": not args.no_simulated_latency,
        "save_frames": args.save_frames,
        "budget_s": args.budget,
        "max_steps": args.max_steps,
        "max_cost_usd": args.max_cost,
        "show_hud": not args.no_hud,
        "assistance": 0 if args.no_assistance else ASSISTANCE_VERSION,
        "seed": args.seed,
    }
    label = agent.describe().get("model") or args.agent
    recorder = RunRecorder(
        args.out,
        new_run_id(f"{label}_{args.backend}_campaign"),
        meta,
        save_frames=args.save_frames,
    )
    failures = RequestFailures()
    try:
        with _recorded(recorder):
            result = run_campaign(
                backend,
                agent,
                budget_s=args.budget,
                recorder=recorder,
                max_steps=args.max_steps,
                max_cost_usd=args.max_cost,
                failures=failures,
                show_hud=not args.no_hud,
                assist=not args.no_assistance,
                simulate_latency=not args.no_simulated_latency,
            )
    finally:
        backend.close()
    # A run cut off by a failing API is recorded but not ranked.
    recorder.finish_campaign(result, "failed" if failures.tripped else "finished")
    kind = " (simulator, not a benchmark result)" if args.backend == "mock" else ""
    print(
        f"\n{label} campaign{kind}: {result.bosses_defeated} boss(es) defeated, "
        f"{result.deaths} death(s) in {result.duration_s:.0f}s; ended by {result.outcome}"
    )
    if result.milestones:
        reached = (f"{fmt_milestone(k)} at {t:.0f}s" for k, t in result.milestones.items())
        print(f"Milestones: {', '.join(reached)}")
    shown = fmt_progress(result.progress).items()
    print("Progress: " + ", ".join(f"{k.lower()} {v}" for k, v in shown))
    if result.error:
        print(f"Error: {result.error}")
    print(f"Results: {recorder.dir}")
    return 1 if result.outcome == "error" else 0


def cmd_report(args: argparse.Namespace) -> int:
    text = build_report(args.results)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        print(f"Wrote {args.output}")
    else:
        print(text)
    return 0


def cmd_dashboard(args: argparse.Namespace) -> int:
    return launch(args.results, host=args.host, port=args.port)


def cmd_publish(args: argparse.Namespace) -> int:
    try:
        publish([Path(run) for run in args.runs], submitted_by=args.submitted_by)
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"error: {exc}") from exc
    print("Uploaded. The website updates once the Docs workflow has finished.")
    return 0


def cmd_site(args: argparse.Namespace) -> int:
    count = build_site(Path(args.results), Path(args.output))
    print(f"Wrote {args.output} with {count} finished run(s)")
    return 0


def cmd_calibrate(args: argparse.Namespace) -> int:
    from .backends.dsr.backend import load_config
    from .backends.dsr.capture import WindowCapture
    from .backends.dsr.pixels import PixelConfig, draw_regions, read_pixels

    cfg = load_config(args.dsr_config)
    cap = WindowCapture(
        cfg["window_title"],
        cfg["capture"]["width"],
        cfg["capture"]["height"],
        window_class=cfg.get("window_class"),
    )
    pcfg = PixelConfig.from_dict(cfg["pixels"])
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    img = cap.grab()
    img.save(out / "screen.png")
    draw_regions(img, pcfg).save(out / "regions.png")
    print(f"Saved {out / 'screen.png'} and {out / 'regions.png'}; check the boxes sit on the bars.")
    memory = None
    if cfg.get("state_source") == "memory":
        from .backends.dsr.memory import MemoryReader

        memory = MemoryReader(cfg.get("memory") or {})
    print("Live readings (Ctrl+C to stop):")
    try:
        for _ in range(args.seconds * 2):
            r = read_pixels(cap.grab(), pcfg)
            line = (
                f"HP {r.player_hp:5.1%}  stamina {r.player_stamina:5.1%}  boss {r.boss_hp:5.1%}"
                f"  died={r.death_banner}  victory={r.victory_banner}"
            )
            if memory:
                line += "  mem " + " ".join(f"{k}={memory.read(k)}" for k in memory.available())
            print(line, flush=True)
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        cap.close()
    return 0


def cmd_game_status(args: argparse.Namespace) -> int:
    from .backends.dsr.control import status

    print(status(args.dsr_config))
    return 0


def cmd_game_close(args: argparse.Namespace) -> int:
    from .backends.dsr import game
    from .backends.dsr.backend import load_config

    cfg = load_config(args.dsr_config)
    closed = game.close(cfg["window_title"], cfg.get("window_class") or "")
    print("closed" if closed else "still running")
    return 0 if closed else 1


def cmd_game_keep_save(args: argparse.Namespace) -> int:
    from .backends.dsr.control import keep_save

    try:
        print(f"saved {keep_save(args.name, args.dsr_config, force=args.force)}")
    except (RuntimeError, OSError) as exc:
        raise SystemExit(f"error: {exc}") from exc
    return 0


def cmd_xray_state(args: argparse.Namespace) -> int:
    from .xray.engine import GameGone, SignatureError
    from .xray.process import GameNotFound, ReadError
    from .xray.session import open_engine

    try:
        engine = open_engine()
        try:
            while True:
                print(json.dumps(engine.snapshot().to_dict(), indent=None if args.watch else 2))
                if not args.watch:
                    return 0
                sys.stdout.flush()
                time.sleep(args.watch)
        finally:
            engine.mem.close()
    except KeyboardInterrupt:
        return 0
    except (GameNotFound, GameGone, ReadError, SignatureError) as exc:
        raise SystemExit(f"error: {exc}") from exc


def cmd_xray_serve(args: argparse.Namespace) -> int:
    from .xray.server import XrayServer
    from .xray.session import Session

    session, capture, screen = Session(), None, None
    # The port is taken first, so that a clash is found before the game is involved.
    try:
        server = XrayServer(session, args.port)
    except OSError as exc:
        raise SystemExit(f"error: cannot listen on port {args.port}: {exc}") from exc
    try:
        if not args.read_only:
            session.pad, capture = _open_controls(args.dsr_config)
            session.focus = capture.ensure_focus
            grab, to_jpeg = capture.grab, capture.to_jpeg
            screen = server.screen = lambda: to_jpeg(grab())
        session.start()
        mode = "read-only" if screen is None else "reading and control"
        print(
            f"X-ray ({mode}) on http://127.0.0.1:{server.server_port}; Ctrl+C stops it", flush=True
        )
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        session.close()
        server.server_close()
        if capture is not None:
            capture.close()
    return 0


def _open_controls(config: str | None) -> tuple[Pad, WindowCapture]:
    """The virtual pad and the game window, in the order the game needs."""
    from .backends.dsr.backend import default_pad, load_config
    from .backends.dsr.capture import WindowCapture
    from .xray.process import find_pid

    if sys.platform == "linux" and find_pid() is not None:
        raise SystemExit(
            "error: the game is already running, and exits if a controller is plugged in. "
            "Close it, run this again, then launch the game; or use --read-only"
        )
    cfg = load_config(config)
    pad = default_pad()
    wait_s = float(cfg.get("window_wait_s", 0)) if sys.platform == "linux" else 0.0
    if wait_s:
        print(f"Virtual pad ready; launch the game now (waiting up to {wait_s:.0f}s)", flush=True)
    try:
        capture = WindowCapture(
            cfg["window_title"],
            **cfg["capture"],
            window_class=cfg.get("window_class"),
            wait_s=wait_s,
            guard_focus=True,
            refocus_after_s=0,  # the caller asked for control, so do not wait
            focus_timeout_s=float(cfg.get("focus_timeout_s", 30)),
        )
    except BaseException:
        closer = getattr(pad, "close", None)
        if callable(closer):
            closer()
        raise
    return pad, capture


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="dsbench", description=__doc__)
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="command", required=True)
    launch_help = "dsr backend: start the game through Steam, and close it at the end"

    model_help = "model id, as the provider names it (required except for the claude agent)"
    base_url_help = "API root for openai-compatible, or to override a provider's default"

    r = sub.add_parser("run", help="run an agent through the boss gauntlet")
    r.add_argument("--agent", choices=AGENTS, required=True)
    r.add_argument("--backend", choices=["mock", "dsr"], default="mock")
    r.add_argument("--scenarios", default=str(DEFAULT_SCENARIOS))
    r.add_argument("--only", nargs="+", metavar="ID", help="run only these scenario ids")
    r.add_argument("--attempts", type=int, default=3, help="attempts per boss (k in pass@k)")
    r.add_argument("--max-steps", type=int, default=2000)
    r.add_argument("--out", default="results")
    r.add_argument("--seed", type=int, default=0)
    r.add_argument("--no-hud", action="store_true", help="vision-only: hide HUD numbers")
    _add_assistance_option(r)
    r.add_argument("--save-frames", action="store_true")
    r.add_argument(
        "--no-simulated-latency",
        action="store_true",
        help="mock backend only: freeze the simulation while the agent thinks",
    )
    r.add_argument("--model", help=model_help)
    r.add_argument("--base-url", help=base_url_help)
    r.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"])
    _add_frame_and_timeout_options(r)
    r.add_argument("--no-fallbacks", action="store_true", help="disable refusal fallbacks")
    r.add_argument(
        "--thinking-summaries",
        action="store_true",
        help="claude agent only: record summaries of the model's thinking (may add latency)",
    )
    r.add_argument("--dsr-config", help="YAML overriding backends/dsr/config.yaml")
    r.add_argument("--launch", action="store_true", help=launch_help)
    r.set_defaults(func=cmd_run)

    cg = sub.add_parser("campaign", help="play from New Game for a time budget")
    cg.add_argument("--agent", choices=AGENTS, required=True)
    cg.add_argument("--backend", choices=["mock", "dsr"], default="mock")
    cg.add_argument(
        "--budget", type=parse_duration, default=7200.0, help="time budget, e.g. 10m or 2h"
    )
    cg.add_argument("--max-steps", type=int, default=100_000)
    cg.add_argument("--max-cost", type=float, help="stop once API spend reaches this (USD)")
    cg.add_argument("--out", default="results")
    cg.add_argument("--seed", type=int, default=0)
    cg.add_argument("--no-hud", action="store_true", help="vision-only: hide HUD numbers")
    _add_assistance_option(cg)
    cg.add_argument("--save-frames", action="store_true")
    cg.add_argument(
        "--no-simulated-latency",
        action="store_true",
        help="mock backend only: freeze the simulation while the agent thinks",
    )
    cg.add_argument("--model", help=model_help)
    cg.add_argument("--base-url", help=base_url_help)
    cg.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"])
    _add_frame_and_timeout_options(cg)
    cg.add_argument("--no-fallbacks", action="store_true", help="disable refusal fallbacks")
    cg.add_argument(
        "--thinking-summaries",
        action="store_true",
        help="claude agent only: record summaries of the model's thinking (may add latency)",
    )
    cg.add_argument("--dsr-config", help="YAML overriding backends/dsr/config.yaml")
    cg.add_argument("--launch", action="store_true", help=launch_help)
    cg.set_defaults(func=cmd_campaign)

    rep = sub.add_parser("report", help="build a Markdown leaderboard from results")
    rep.add_argument("results", nargs="?", default="results")
    rep.add_argument("-o", "--output")
    rep.set_defaults(func=cmd_report)

    d = sub.add_parser("dashboard", help="watch runs and compare results in a browser")
    d.add_argument("results", nargs="?", default="results")
    d.add_argument(
        "--host",
        default="127.0.0.1",
        help="address to listen on; 0.0.0.0 lets other devices on the network connect",
    )
    d.add_argument("--port", type=int, default=8501)
    d.set_defaults(func=cmd_dashboard)

    pb = sub.add_parser("publish", help="upload finished real-game runs for the website")
    pb.add_argument("runs", nargs="+", metavar="RUN_DIR", help="e.g. results/<run id>")
    pb.add_argument(
        "--submitted-by",
        metavar="GITHUB_USER",
        help="someone else ran these: check them and list them as community runs",
    )
    pb.set_defaults(func=cmd_publish)

    vf = sub.add_parser("verify", help="check a run, or a zip sent in by someone else")
    vf.add_argument("run", metavar="RUN_DIR_OR_ZIP")
    vf.add_argument("-o", "--out", default="submissions", help="where to unpack a zip")
    vf.set_defaults(func=cmd_verify)

    pk = sub.add_parser("pack", help="check a run and zip it, to send it in")
    pk.add_argument("run", metavar="RUN_DIR")
    pk.set_defaults(func=cmd_pack)

    si = sub.add_parser("site", help="build the website's leaderboard and static dashboard")
    si.add_argument("results", nargs="?", default="results")
    si.add_argument("-o", "--output", default="build/results-site")
    si.set_defaults(func=cmd_site)

    c = sub.add_parser("calibrate", help="check screen regions against the running game")
    c.add_argument("--dsr-config")
    c.add_argument("--out", default="calibration")
    c.add_argument("--seconds", type=int, default=30)
    c.set_defaults(func=cmd_calibrate)

    g = sub.add_parser("game", help="check, close or keep a save from the real game")
    gsub = g.add_subparsers(dest="game_command", required=True)
    gs = gsub.add_parser("status", help="print one line on what the game is showing")
    gs.set_defaults(func=cmd_game_status)
    gc = gsub.add_parser("close", help="close the game and wait for it to exit")
    gc.set_defaults(func=cmd_game_close)
    gk = gsub.add_parser("keep-save", help="copy the game's current save to the checkpoints")
    gk.add_argument("name", help="e.g. new_game, or a scenario id")
    gk.add_argument("--force", action="store_true", help="replace an existing checkpoint")
    gk.set_defaults(func=cmd_game_keep_save)
    for command in (gs, gc, gk):
        command.add_argument("--dsr-config", help="YAML overriding backends/dsr/config.yaml")

    x = sub.add_parser("xray", help="read the game engine's state and control the game")
    xsub = x.add_subparsers(dest="xray_command", required=True)
    xs = xsub.add_parser("state", help="print the engine's state as JSON")
    xs.add_argument(
        "--watch",
        type=positive_seconds,
        metavar="INTERVAL",
        help="keep printing, one line each time, e.g. 0.5",
    )
    xs.set_defaults(func=cmd_xray_state)
    xv = xsub.add_parser("serve", help="offer state and control over HTTP on this computer")
    xv.add_argument("--port", type=int, default=8765)
    xv.add_argument(
        "--read-only", action="store_true", help="no virtual pad; can join a running game"
    )
    xv.add_argument("--dsr-config", help="YAML overriding backends/dsr/config.yaml")
    xv.set_defaults(func=cmd_xray_serve)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    agent = getattr(args, "agent", None)
    if agent is not None:
        if agent not in NO_MODEL_NEEDED and not args.model:
            parser.error(f"--agent {agent} needs --model")
        if agent == "openai-compatible" and not args.base_url:
            parser.error("--agent openai-compatible needs --base-url")
        if args.base_url and agent not in TAKES_BASE_URL:
            parser.error(f"--agent {agent} does not take --base-url")
        if args.effort and agent == "openrouter-decision":
            parser.error(f"--agent {agent} does not take --effort")
    if getattr(args, "launch", False) and args.backend != "dsr":
        parser.error("--launch needs --backend dsr")
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(message)s")
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
