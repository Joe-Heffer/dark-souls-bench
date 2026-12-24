"""The files that point agents at the docs must not go stale."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = "https://raw.githubusercontent.com/Joe-Heffer/dark-souls-bench/main/"


def test_links_for_agents_resolve():
    llms = (ROOT / "docs" / "llms.txt").read_text("utf-8")
    agents = (ROOT / "AGENTS.md").read_text("utf-8")
    paths = [url.removeprefix(RAW) for url in re.findall(rf"\(({RAW}[^)]+)\)", llms)]
    paths += re.findall(r"\]\((?!https?:)([^)#]+)\)", agents)
    assert paths
    assert [p for p in paths if not (ROOT / p).is_file()] == []
