from dsbench.backends.mock import MockBackend
from dsbench.types import Action


def test_deterministic(easy):
    def play(seed):
        b = MockBackend(seed=seed, render_frames=False)
        b.load_checkpoint(easy, 1)
        for _ in range(20):
            b.act([Action.make("move", "forward", 400), Action.make("light_attack")])
        s = b.read_state()
        return s.player_hp, s.boss_hp, round(b.now(), 2)

    assert play(1) == play(1)


def test_idle_player_dies_and_attacking_player_can_win(easy):
    b = MockBackend(render_frames=False)
    b.load_checkpoint(easy, 1)
    b.elapse(120)
    assert b.read_state().player_dead

    b.load_checkpoint(easy, 2)
    b.act([Action.make("toggle_lock_on")])
    for _ in range(60):
        if b.read_state().boss_defeated or b.read_state().player_dead:
            break
        b.act(
            [
                Action.make("move", "forward", 300),
                Action.make("light_attack"),
                Action.make("roll", "back"),
            ]
        )
    assert b.read_state().boss_defeated


def test_rolls_avoid_damage(easy):
    """Rolling continuously through i-frames takes less damage than standing still."""

    def damage(action):
        b = MockBackend(render_frames=False)
        b.load_checkpoint(easy, 1)
        b.elapse(2.0)
        while b.now() < 30 and not b.read_state().player_dead:
            b.act([action])
        return 400 - b.read_state().player_hp, b.now()

    still, _ = damage(Action.make("wait", "none", 500))
    rolled, _ = damage(Action.make("roll", "back"))
    assert rolled < still


def test_frame_is_jpeg(easy):
    b = MockBackend()
    b.load_checkpoint(easy, 1)
    assert b.observe()[:2] == b"\xff\xd8"


def test_big_hit_drops_the_remaining_actions(easy):
    easy.mock.boss_damage = 100
    b = MockBackend(render_frames=False)
    b.load_checkpoint(easy, 1)
    report = b.act([Action.make("wait", duration_ms=1500)] * 20)
    assert report.interrupted == "hit"
    assert report.performed < 20
    assert b.hp == 300  # stopped at the first hit


def test_small_hits_do_not_interrupt(easy):
    easy.mock.boss_damage = 1
    b = MockBackend(render_frames=False)
    b.load_checkpoint(easy, 1)
    report = b.act([Action.make("wait", duration_ms=1500)] * 4)
    assert (report.performed, report.interrupted) == (4, None)
