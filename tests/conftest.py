from __future__ import annotations

import pytest

from dsbench.scenarios import MockParams, Scenario, load_scenarios


@pytest.fixture
def scenarios():
    return load_scenarios()


@pytest.fixture
def easy():
    return Scenario(
        id="easy",
        name="Easy Boss",
        order=1,
        save_file="easy.sl2",
        time_limit_s=120,
        mock=MockParams(boss_hp=100, boss_damage=50),
    )
