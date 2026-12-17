"""Command-line entry point: `dsbench run`, `dsbench report`, `dsbench calibrate`."""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

from .agents import make_agent
from .backends import make_backend
from .report import build_report
from .results import RunRecorder, new_run_id
from .runner import run_gauntlet
from .scenarios import DEFAULT_SCENARIOS, load_scenarios


def cmd_run(args: argparse.Namespace) -> int:
    scenarios = load_scenarios(args.scenarios, only=args.only)
    agent = make_agent(
        args.agent,
        seed=args.seed,
        model=args.model,
        effort=args.effort,
        frames_in_context=args.frames,
        use_fallbacks=not args.no_fallbacks,
    )
    if args.backend == "mock":
        backend = make_backend("mock", seed=args.seed)
    else:
        backend = make_backend("dsr", config=args.dsr_config)

    meta = {
        "agent": agent.describe(),
        "backend": args.backend,
        "scenarios": [s.id for s in scenarios],
        "attempts_per_boss": args.attempts,
        "show_hud": not args.no_hud,
        "max_steps": args.max_steps,
        "seed": args.seed,
    }
    label = agent.describe().get("model") or args.agent
    recorder = RunRecorder(
        args.out, new_run_id(f"{label}_{args.backend}"), meta, save_frames=args.save_frames
    )
    try:
        results = run_gauntlet(
            backend,
            agent,
            scenarios,
            args.attempts,
            recorder=recorder,
            max_steps=args.max_steps,
            show_hud=not args.no_hud,
            simulate_latency=not args.no_simulated_latency,
        )
    finally:
        backend.close()
    score = recorder.finish(results)
    print(
        f"\n{label}: beat {score.bosses_beaten}/{score.bosses_total} bosses, "
        f"score {score.score:.1f}, pass@1 {score.pass_at_1:.0%}"
    )
    print(f"Results: {recorder.dir}")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    text = build_report(args.results)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        print(f"Wrote {args.output}")
    else:
        print(text)
    return 0


def cmd_calibrate(args: argparse.Namespace) -> int:
    from .backends.dsr.backend import load_config
    from .backends.dsr.capture import WindowCapture
    from .backends.dsr.pixels import PixelConfig, draw_regions, read_pixels

    cfg = load_config(args.dsr_config)
    cap = WindowCapture(cfg["window_title"], cfg["capture"]["width"], cfg["capture"]["height"])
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


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="dsbench", description=__doc__)
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="command", required=True)

    r = sub.add_parser("run", help="run an agent through the boss gauntlet")
    r.add_argument("--agent", choices=["random", "scripted", "claude"], required=True)
    r.add_argument("--backend", choices=["mock", "dsr"], default="mock")
    r.add_argument("--scenarios", default=str(DEFAULT_SCENARIOS))
    r.add_argument("--only", nargs="+", metavar="ID", help="run only these scenario ids")
    r.add_argument("--attempts", type=int, default=3, help="attempts per boss (k in pass@k)")
    r.add_argument("--max-steps", type=int, default=2000)
    r.add_argument("--out", default="results")
    r.add_argument("--seed", type=int, default=0)
    r.add_argument("--no-hud", action="store_true", help="vision-only: hide HUD numbers")
    r.add_argument("--save-frames", action="store_true")
    r.add_argument(
        "--no-simulated-latency",
        action="store_true",
        help="mock backend only: freeze the simulation while the agent thinks",
    )
    r.add_argument("--model", help="model id for model-backed agents")
    r.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"])
    r.add_argument("--frames", type=int, default=2, help="screenshots per request")
    r.add_argument("--no-fallbacks", action="store_true", help="disable refusal fallbacks")
    r.add_argument("--dsr-config", help="YAML overriding backends/dsr/config.yaml")
    r.set_defaults(func=cmd_run)

    rep = sub.add_parser("report", help="build a Markdown leaderboard from results")
    rep.add_argument("results", nargs="?", default="results")
    rep.add_argument("-o", "--output")
    rep.set_defaults(func=cmd_report)

    c = sub.add_parser("calibrate", help="check screen regions against the running game")
    c.add_argument("--dsr-config")
    c.add_argument("--out", default="calibration")
    c.add_argument("--seconds", type=int, default=30)
    c.set_defaults(func=cmd_calibrate)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(message)s")
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
