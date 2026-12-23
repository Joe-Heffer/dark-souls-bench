"""A local web dashboard over a results folder (`dsbench dashboard`).

data.py reads the files, charts.py draws them and pages.py lays
out the Streamlit pages, which app.py runs.
Only this module is imported by the CLI, so Streamlit stays an optional extra.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

RESULTS_ENV = "DSBENCH_DASHBOARD_RESULTS"


def launch(results: str | Path, host: str = "127.0.0.1", port: int = 8501) -> int:
    """Serve the dashboard until interrupted."""
    if importlib.util.find_spec("streamlit") is None:
        print(
            "The dashboard needs its extra: uv sync --extra claude --extra dashboard",
            file=sys.stderr,
        )
        return 1
    command = [
        *(sys.executable, "-m", "streamlit", "run", str(Path(__file__).with_name("app.py"))),
        f"--server.address={host}",
        f"--server.port={port}",
        # Never open a browser window: it would take focus from the game.
        "--server.headless=true",
        "--server.fileWatcherType=none",
        "--client.toolbarMode=viewer",
        "--browser.gatherUsageStats=false",
    ]
    env = os.environ | {RESULTS_ENV: str(Path(results).resolve())}
    try:
        return subprocess.run(command, env=env, check=False).returncode
    except KeyboardInterrupt:
        return 0
