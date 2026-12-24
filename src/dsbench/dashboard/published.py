"""Support for the published dashboard, which runs in the browser on Pyodide.

`dsbench site` builds it. The page's address is in an environment variable, and the
details of a run are downloaded from there into the browser's own file system.
"""

from __future__ import annotations

import io
import os
from pathlib import Path
from urllib.parse import quote
from zipfile import ZipFile

SITE_ENV = "DSBENCH_DASHBOARD_SITE"


def is_published() -> bool:
    return bool(os.environ.get(SITE_ENV))


def _download(url: str) -> bytes:
    from js import XMLHttpRequest

    # Synchronous requests are allowed here because Pyodide runs in a web worker.
    request = XMLHttpRequest.new()
    request.open("GET", url, False)
    request.responseType = "arraybuffer"
    request.send()
    if request.status != 200:
        raise OSError(f"{url}: HTTP {request.status}")
    return bytes(request.response.to_py())


def fetch_details(run_dir: Path) -> None:
    """Download a run's steps, replies and final screens, once. Does nothing locally."""
    if not is_published() or (run_dir / "steps").exists():
        return
    url = f"{os.environ[SITE_ENV]}runs/{quote(run_dir.name)}.zip"
    with ZipFile(io.BytesIO(_download(url))) as archive:
        archive.extractall(run_dir)
