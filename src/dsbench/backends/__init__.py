"""Game backends: the real game (Windows, or Linux under Proton) and simulators for tests."""

from __future__ import annotations

from typing import Any

from .base import CampaignBackend, GameBackend


def make_backend(name: str, **kwargs: Any) -> GameBackend:
    if name == "mock":
        from .mock import MockBackend

        return MockBackend(**kwargs)
    if name == "dsr":
        from .dsr.backend import DSRBackend

        return DSRBackend(**kwargs)
    raise ValueError(f"unknown backend {name!r}")


def make_campaign_backend(name: str, **kwargs: Any) -> CampaignBackend:
    if name == "mock":
        from .mock_campaign import MockCampaignBackend

        return MockCampaignBackend(seed=kwargs.get("seed", 0))
    if name == "dsr":
        from .dsr.backend import DSRBackend

        return DSRBackend(**kwargs)
    raise ValueError(f"unknown backend {name!r}")


__all__ = ["CampaignBackend", "GameBackend", "make_backend", "make_campaign_backend"]
