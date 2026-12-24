"""Writing and reading run directories.

results/<run_id>/
  run.json              agent, backend, settings, scenarios, versions, status
  attempts.jsonl        one AttemptResult per line
  steps/<scenario>_<n>.jsonl    per-step trajectory: actions, state, timing, usage
  traces/<scenario>_<n>.jsonl   what the agent was asked and answered at each step
  game_events/<scenario>_<n>.jsonl   actions performed and what happened in the game
  prompts/<id>.json     system prompt and tools, stored once and named by traces
  frames/<scenario>_<n>/<step>.jpg   (only with --save-frames)
  final_frames/<scenario>_<n>.jpg    the screen when the attempt ended
  summary.json          GauntletScore, written at the end

A campaign run (run.json has "mode": "campaign") instead has:
  steps/, traces/, game_events/, prompts/ and final_frames/ as above, for "campaign_1"
  events.jsonl                  boss kills, deaths, milestones (CampaignEvent per line)
  events/<kind>_<n>.jpg         the frame on screen at each event
  summary.json                  CampaignResult, written at the end

Every JSONL row carries run_id, and scenario_id and attempt where they apply, so
the files of many runs can be loaded together. docs/data.md describes the fields.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from .scoring import GauntletScore, score_gauntlet
from .telemetry import SCHEMA_VERSION, environment_info, utc_now
from .types import AttemptResult, CampaignEvent, CampaignResult, GameEvent, StepRecord


def new_run_id(agent_label: str) -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    safe = "".join(c if c.isalnum() or c in "-_." else "-" for c in agent_label)
    return f"{stamp}_{safe}"


class RunRecorder:
    def __init__(
        self, root: str | Path, run_id: str, meta: dict[str, Any], save_frames: bool = False
    ):
        self.dir = Path(root) / run_id
        self.dir.mkdir(parents=True, exist_ok=False)
        self.run_id = run_id
        self.save_frames = save_frames
        self.meta = meta | {
            "run_id": run_id,
            "schema_version": SCHEMA_VERSION,
            "started_at": utc_now(),
            "status": "running",
            "environment": environment_info(),
        }
        self._write_json("run.json", self.meta)

    def _write_json(self, name: str, data: Any) -> None:
        (self.dir / name).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def _append(self, name: str, rows: list[dict[str, Any]]) -> None:
        path = self.dir / name
        path.parent.mkdir(exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.writelines(
                json.dumps({"run_id": self.run_id} | row, default=str) + "\n" for row in rows
            )

    def _write_bytes(self, name: str, data: bytes) -> str:
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return name

    def save_frame(
        self, scenario_id: str, attempt: int, step: int, jpeg: bytes | None
    ) -> str | None:
        """Save a step's screenshot if frames are wanted; returns its path in the run."""
        if not (self.save_frames and jpeg):
            return None
        return self._write_bytes(f"frames/{scenario_id}_{attempt}/{step:05d}.jpg", jpeg)

    def save_final_frame(self, scenario_id: str, attempt: int, jpeg: bytes | None) -> None:
        """Keep the screen at the end of an attempt (even without --save-frames)."""
        if jpeg:
            self._write_bytes(f"final_frames/{scenario_id}_{attempt}.jpg", jpeg)

    def record_step(self, scenario_id: str, attempt: int, rec: StepRecord) -> None:
        row = {"scenario_id": scenario_id, "attempt": attempt} | asdict(rec)
        self._append(f"steps/{scenario_id}_{attempt}.jsonl", [row])

    def record_trace(
        self, scenario_id: str, attempt: int, step: int, trace: dict[str, Any]
    ) -> None:
        """Log what an agent was asked and answered, with the fixed prompt kept separately."""
        if not trace:
            return
        prompt = {k: trace[k] for k in ("system", "tools") if k in trace}
        row = {"scenario_id": scenario_id, "attempt": attempt, "step": step}
        row |= {k: v for k, v in trace.items() if k not in prompt}
        if prompt:
            text = json.dumps(prompt, indent=2, default=str) + "\n"
            row["prompt_id"] = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
            name = f"prompts/{row['prompt_id']}.json"
            if not (self.dir / name).exists():
                self._write_bytes(name, text.encode("utf-8"))
        self._append(f"traces/{scenario_id}_{attempt}.jsonl", [row])

    def record_game_events(
        self,
        scenario_id: str,
        attempt: int,
        step: int,
        phase: str,
        events: list[GameEvent],
        start: float,
    ) -> None:
        """Log backend events, timed from `start` on the backend's clock."""
        if not events:
            return
        rows = [
            e.data
            | {
                "scenario_id": scenario_id,
                "attempt": attempt,
                "step": step,
                "phase": phase,
                "kind": e.kind,
                "elapsed_s": round(e.t - start, 3),
            }
            for e in events
        ]
        self._append(f"game_events/{scenario_id}_{attempt}.jsonl", rows)

    def record_attempt(self, result: AttemptResult) -> None:
        self._append("attempts.jsonl", [result.to_dict()])

    def record_event(self, event: CampaignEvent, frame: bytes | None = None) -> None:
        """Log a campaign event, always keeping its frame (even without --save-frames)."""
        if frame:
            event.frame = self._write_bytes(f"events/{event.kind}_{event.count:03d}.jpg", frame)
        self._append("events.jsonl", [asdict(event)])

    def close(self, status: str) -> None:
        """Note in run.json how the run ended: "finished", "interrupted" or "failed"."""
        self.meta |= {"status": status, "finished_at": utc_now()}
        self._write_json("run.json", self.meta)

    def finish_campaign(self, result: CampaignResult, status: str = "finished") -> CampaignResult:
        self._write_json("summary.json", result.to_dict())
        self.close(status)
        return result

    def finish(self, results: list[AttemptResult]) -> GauntletScore:
        score = score_gauntlet(results, order=cast("list[str] | None", self.meta.get("scenarios")))
        self._write_json("summary.json", score.to_dict())
        self.close("finished")
        return score


def is_campaign(meta: dict[str, Any]) -> bool:
    return meta.get("mode") == "campaign"


def run_status(meta: dict[str, Any], run_dir: str | Path) -> str:
    """How a run ended, or "running". Older runs did not record a status: they
    count as finished if they got as far as writing a summary."""
    status = meta.get("status")
    if status:
        return str(status)
    return "finished" if (Path(run_dir) / "summary.json").exists() else "unfinished"


def load_campaign(run_dir: str | Path) -> CampaignResult | None:
    """The result of a finished campaign run, or None if it did not finish."""
    summary = Path(run_dir) / "summary.json"
    if not summary.exists():
        return None
    return CampaignResult.from_dict(json.loads(summary.read_text(encoding="utf-8")))


def load_events(run_dir: str | Path) -> list[CampaignEvent]:
    path = Path(run_dir) / "events.jsonl"
    if not path.exists():
        return []
    return [
        CampaignEvent.from_dict(json.loads(line))
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def load_run(run_dir: str | Path) -> tuple[dict[str, Any], list[AttemptResult]]:
    run_dir = Path(run_dir)
    meta = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    attempts_file = run_dir / "attempts.jsonl"
    attempts = []
    if attempts_file.exists():
        for line in attempts_file.read_text(encoding="utf-8").splitlines():
            if line.strip():
                attempts.append(AttemptResult.from_dict(json.loads(line)))
    return meta, attempts


def find_runs(root: str | Path) -> list[Path]:
    root = Path(root)
    if (root / "run.json").exists():
        return [root]
    return sorted(p.parent for p in root.glob("*/run.json"))
