"""Game backends: the real game (Windows only) and a simulator for tests."""

from __future__ import annotations

from typing import Any

from .base import GameBackend


def make_backend(name: str, **kwargs: Any) -> GameBackend:
    if name == "mock":
        from .mock import MockBackend

        return MockBackend(**kwargs)
    if name == "dsr":
        from .dsr.backend import DSRBackend

        return DSRBackend(**kwargs)
    raise ValueError(f"unknown backend {name!r}")


__all__ = ["GameBackend", "make_backend"]
