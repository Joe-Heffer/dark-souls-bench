"""Writing and reading run directories.

results/<run_id>/
  run.json              agent, backend, settings, scenario order
  attempts.jsonl        one AttemptResult per line
  steps/<scenario>_<n>.jsonl   per-step trajectory
  frames/<scenario>_<n>/<step>.jpg   (only with --save-frames)
  summary.json          GauntletScore, written at the end

A campaign run (run.json has "mode": "campaign") instead has:
  steps/campaign_1.jsonl        per-step trajectory
  events.jsonl                  boss kills and deaths (CampaignEvent per line)
  events/<kind>_<n>.jpg         the frame on screen at each event
  summary.json                  CampaignResult, written at the end
"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from .scoring import GauntletScore, score_gauntlet
from .types import AttemptResult, CampaignEvent, CampaignResult, StepRecord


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
        (self.dir / "steps").mkdir()
        self.save_frames = save_frames
        self.meta = meta | {"run_id": run_id, "started_at": datetime.now(UTC).isoformat()}
        self._write_json("run.json", self.meta)

    def _write_json(self, name: str, data: Any) -> None:
        (self.dir / name).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def save_frame(self, scenario_id: str, attempt: int, step: int, jpeg: bytes | None) -> None:
        if not (self.save_frames and jpeg):
            return
        d = self.dir / "frames" / f"{scenario_id}_{attempt}"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{step:05d}.jpg").write_bytes(jpeg)

    def record_step(self, scenario_id: str, attempt: int, rec: StepRecord) -> None:
        with (self.dir / "steps" / f"{scenario_id}_{attempt}.jsonl").open(
            "a", encoding="utf-8"
        ) as f:
            f.write(json.dumps(asdict(rec)) + "\n")

    def record_attempt(self, result: AttemptResult) -> None:
        with (self.dir / "attempts.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(result.to_dict()) + "\n")

    def record_event(self, event: CampaignEvent, frame: bytes | None = None) -> None:
        """Log a campaign event, always keeping its frame (even without --save-frames)."""
        if frame:
            d = self.dir / "events"
            d.mkdir(exist_ok=True)
            name = f"{event.kind}_{event.count:03d}.jpg"
            (d / name).write_bytes(frame)
            event.frame = f"events/{name}"
        with (self.dir / "events.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(asdict(event)) + "\n")

    def finish_campaign(self, result: CampaignResult) -> CampaignResult:
        self._write_json("summary.json", result.to_dict())
        return result

    def finish(self, results: list[AttemptResult]) -> GauntletScore:
        score = score_gauntlet(results, order=cast("list[str] | None", self.meta.get("scenarios")))
        self._write_json("summary.json", score.to_dict())
        return score


def is_campaign(meta: dict[str, Any]) -> bool:
    return meta.get("mode") == "campaign"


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
        CampaignEvent(**json.loads(line))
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
