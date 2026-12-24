"""The X-ray session over HTTP, for programs on this computer.

GET  /            what this is, and whether the game is connected
GET  /state       the latest engine snapshot
GET  /events      ?since=SEQ&wait=SECONDS: what changed, waiting for news
GET  /screen      the game window as a JPEG
POST /act         {"actions": [{"type": "roll", "direction": "back"}]}
POST /approach    {"target": "nearest", "distance": 2.0, "timeout_s": 10}
POST /stop        cut short the request that is using the pad
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Callable
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

from ..types import Action, ActionError
from .session import Busy, NotReady, Outcome, Session, event_dicts

log = logging.getLogger(__name__)

DEFAULT_PORT = 8765
MAX_BODY = 64 * 1024
MAX_WAIT_S = 60.0
LOCAL_NAMES = {"127.0.0.1", "localhost"}


def _number(data: dict[str, Any], name: str, default: float, low: float, high: float) -> float:
    try:
        value = float(data.get(name, default))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a number") from exc
    if not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"{name} must be from {low:g} to {high:g}")
    return value


def _flag(data: dict[str, Any], name: str, default: bool) -> bool:
    value = data.get(name, default)
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be true or false")
    return value


class XrayServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        session: Session,
        port: int = DEFAULT_PORT,
        screen: Callable[[], bytes] | None = None,
    ):
        self.session = session
        self.screen = screen
        super().__init__(("127.0.0.1", port), _Handler)


class _Handler(BaseHTTPRequestHandler):
    server: XrayServer

    def log_message(self, format: str, *args: Any) -> None:
        log.debug(format, *args)

    # -- replies -----------------------------------------------------------------------

    def _send(self, status: int, body: bytes, kind: str = "application/json") -> None:
        try:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except ConnectionError:  # the caller left; error replies come through here too
            self.close_connection = True

    def _json(self, data: Any, status: int = 200) -> None:
        self._send(status, json.dumps(data).encode())

    def _handle(self, routes: dict[str, Callable[[], None]]) -> None:
        # Web pages open in a browser can send requests here too. Checking the
        # host stops ones that point their own name at this address, and the
        # JSON type (in _body) stops the rest, as browsers ask first for that.
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        route = routes.get(urlsplit(self.path).path)
        try:
            if host not in LOCAL_NAMES:
                self._json({"error": "only requests to localhost are accepted"}, 403)
            elif route is None:
                self._json({"error": f"no such page; try {', '.join(sorted(routes))}"}, 404)
            else:
                route()
        except Busy as exc:
            self._json({"error": str(exc)}, 409)
        except NotReady as exc:
            self._json({"error": str(exc)}, 503)
        except (ActionError, ValueError) as exc:
            self._json({"error": str(exc)}, 400)
        except ConnectionError:
            pass  # the caller left
        except Exception as exc:
            log.exception("request failed")
            self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)

    # -- GET ---------------------------------------------------------------------------

    def do_GET(self) -> None:
        self._handle(
            {"/": self._index, "/state": self._state, "/events": self._events, "/screen": self._img}
        )

    def _index(self) -> None:
        self._json({**self.server.session.describe(), "help": (__doc__ or "").splitlines()[2:]})

    def _state(self) -> None:
        self._json(self.server.session.state().to_dict())

    def _events(self) -> None:
        query = {k: v[-1] for k, v in parse_qs(urlsplit(self.path).query).items()}
        since = int(_number(query, "since", 0, 0, 1e15))
        wait = _number(query, "wait", 0, 0, MAX_WAIT_S)
        self._json({"events": event_dicts(self.server.session.events(since, wait))})

    def _img(self) -> None:
        if self.server.screen is None:
            raise NotReady("screenshots are not available in a read-only session")
        self._send(200, self.server.screen(), "image/jpeg")

    # -- POST --------------------------------------------------------------------------

    def do_POST(self) -> None:
        self._handle({"/act": self._act, "/approach": self._approach, "/stop": self._stop})

    def _body(self) -> dict[str, Any]:
        if self.headers.get_content_type() != "application/json":
            raise ValueError("send JSON with Content-Type: application/json")
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 <= length <= MAX_BODY:
            raise ValueError("the request is too long")
        data = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(data, dict):
            raise ValueError("send a JSON object")
        return data

    def _outcome(self, outcome: Outcome) -> None:
        try:
            state = self.server.session.state().to_dict()
        except NotReady:
            state = None
        self._json({**asdict(outcome), "state": state})

    def _act(self) -> None:
        body = self._body()
        items = body.get("actions")
        if not isinstance(items, list):
            raise ValueError("actions must be a list")
        actions = [Action.from_dict(item) for item in items]
        self._outcome(self.server.session.perform(actions, _flag(body, "stop_on_hit", True)))

    def _approach(self) -> None:
        body = self._body()
        self._outcome(
            self.server.session.approach(
                str(body.get("target", "nearest")),
                _number(body, "distance", 2.0, 0.5, 100),
                _number(body, "timeout_s", 10.0, 0.1, 60),
                _flag(body, "stop_on_hit", True),
            )
        )

    def _stop(self) -> None:
        self._body()
        self.server.session.stop()
        self._json({"result": "stopping"})
