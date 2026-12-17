import pytest

from dsbench.types import Action, ActionError, ActionType, Direction, GameState, parse_actions


def test_action_clamps_duration_and_drops_irrelevant_direction():
    a = Action.make("light_attack", "left", 99999)
    assert a.type is ActionType.LIGHT_ATTACK
    assert a.direction is Direction.NONE
    assert a.duration_ms == 1500
    assert Action.make("wait", "none", 1).duration_ms == 100


def test_move_needs_direction_but_roll_does_not():
    with pytest.raises(ActionError):
        Action.make("move", "none")
    assert Action.make("roll", "none").direction is Direction.NONE


@pytest.mark.parametrize("bad", [{"type": "jump"}, {"type": "move", "direction": "up"}, "roll", {}])
def test_bad_actions_raise(bad):
    with pytest.raises(ActionError):
        Action.from_dict(bad)


def test_parse_actions_truncates_to_limit():
    acts = parse_actions([{"type": "wait", "direction": "none", "duration_ms": 200}] * 9)
    assert len(acts) == 4
    with pytest.raises(ActionError):
        parse_actions([])


def test_round_trip():
    a = Action.make("move", "back_left", 750)
    assert Action.from_dict(a.to_dict()) == a


def test_hud_text():
    s = GameState(player_hp=50, player_hp_max=100, boss_hp=1, boss_hp_max=4, estus=3)
    text = s.hud_text()
    assert "Player HP: 50%" in text
    assert "Boss HP: 25%" in text
    assert "Estus flasks left: 3" in text
