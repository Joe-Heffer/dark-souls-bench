from __future__ import annotations

from pathlib import Path

import pytest

from dsbench.cli import build_parser, main


def test_run_then_report(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "results"
    code = main(
        [
            "run",
            "--agent",
            "scripted",
            "--only",
            "asylum_demon",
            "--attempts",
            "1",
            "--out",
            str(out),
        ]
    )
    assert code == 0
    report = tmp_path / "REPORT.md"
    assert main(["report", str(out), "-o", str(report)]) == 0
    assert report.read_text(encoding="utf-8").strip()


def test_report_with_no_runs(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["report", str(tmp_path)]) == 0
    assert "No runs found" in capsys.readouterr().out


def test_decision_timeout_must_be_positive(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["run", "--agent", "scripted", "--decision-timeout", "0"])
    assert "more than zero" in capsys.readouterr().err


def test_parser_requires_a_command() -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args([])


def test_launch_is_only_for_the_real_game(capsys):
    with pytest.raises(SystemExit):
        main(["run", "--agent", "scripted", "--launch"])
    assert "--launch needs --backend dsr" in capsys.readouterr().err
