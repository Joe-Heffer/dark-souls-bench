"""A small deterministic Souls-like fight simulator.

It is not a model of Dark Souls. It exists so the runner, scoring, agents and
reports can be tested anywhere, and so a new agent can be sanity-checked
cheaply before spending time on the real game. The mechanics follow the same
ideas (stamina, invincible rolls, telegraphed boss attacks, healing that
leaves you open) so that sensible play beats random play.
"""

from __future__ import annotations

import io
import random
from collections import deque
from dataclasses import dataclass
from typing import Any

from ..scenarios import MockParams, Scenario
from ..types import (
    CAMPAIGN_ONLY,
    HIT_INTERRUPT_FRACTION,
    Action,
    ActionType,
    ActReport,
    Direction,
    Frame,
    GameEvent,
    GameState,
)
from .base import pick_motion

TICK = 0.05

PLAYER_HP = 400.0
STAMINA = 100.0
STAMINA_REGEN = 45.0  # per second when not acting
PLAYER_REACH = 2.2
MOVE_SPEED = 3.0
BOSS_SPEED = 1.8

# (startup_s, total_s, stamina, damage)
LIGHT = (0.30, 0.70, 20.0, 22.0)
HEAVY = (0.60, 1.10, 35.0, 40.0)
ROLL_TIME = 0.60
ROLL_IFRAMES = (0.05, 0.45)
ROLL_STAMINA = 25.0
ROLL_DIST = 2.5
ESTUS_TIME = 1.5
ESTUS_HEAL_AT = 1.0
ESTUS_HEAL = 0.4
PARRY_TIME = 0.6
PARRY_WINDOW = (0.05, 0.30)
BLOCK_STAMINA_PER_HIT = 40.0
BLOCK_DAMAGE = 0.1
RIPOSTE_MULT = 3.0
STUN_S = 2.0
SNAPSHOTS = 100  # ticks of recent state kept for motion frames

_FORWARDISH = {Direction.FORWARD, Direction.FORWARD_LEFT, Direction.FORWARD_RIGHT}
_BACKISH = {Direction.BACK, Direction.BACK_LEFT, Direction.BACK_RIGHT}


@dataclass(frozen=True)
class _Snapshot:
    """What a frame shows, so that earlier frames are only rendered if asked for."""

    t: float
    hp: float
    stamina: float
    dist: float
    locked_on: bool
    boss_hp: float
    phase: str


@dataclass
class _Boss:
    hp: float
    phase: str = "idle"  # idle | windup | stunned
    timer: float = 0.0


class MockBackend:
    def __init__(self, seed: int = 0, render_frames: bool = True):
        self.seed = seed
        self.render_frames = render_frames
        self.scenario: Scenario | None = None
        self.t = 0.0
        self._events: list[GameEvent] = []

    # -- GameBackend -----------------------------------------------------------------

    def load_checkpoint(self, scenario: Scenario, attempt: int) -> None:
        self.scenario = scenario
        p = scenario.mock
        self.rng = random.Random(f"{self.seed}:{scenario.id}:{attempt}")
        self.t = 0.0
        self.hp = PLAYER_HP
        self.stamina = STAMINA
        self.estus = scenario.estus
        self.dist = 6.0
        self.locked_on = False
        self.boss = _Boss(hp=p.boss_hp)
        self.boss.timer = self.rng.uniform(*p.gap_s)
        # Player action state for the tick in progress.
        self._invulnerable = False
        self._blocking = False
        self._parrying = False
        self._parry_open = False
        self._riposte_ready = False
        self._hits_on_player = 0
        self._hp_ref: float | None = None  # highest HP since `act` began
        self._snapshots: deque[_Snapshot] = deque(maxlen=SNAPSHOTS)
        self._events = []

    def read_state(self) -> GameState:
        p = self._params
        return GameState(
            player_hp=max(self.hp, 0.0),
            player_hp_max=PLAYER_HP,
            boss_hp=max(self.boss.hp, 0.0),
            boss_hp_max=p.boss_hp,
            player_stamina=self.stamina,
            player_stamina_max=STAMINA,
            estus=self.estus,
            boss_visible=True,
            boss_defeated=self.boss.hp <= 0,
            player_dead=self.hp <= 0,
        )

    def observe(self) -> bytes | None:
        if not self.render_frames:
            return None
        return self._render(self._snapshot())

    def motion_frames(self, count: int) -> list[Frame]:
        if not self.render_frames:
            return []
        shots = list(self._snapshots)
        return [
            Frame(self._render(shots[i]), round(self.t - shots[i].t, 3))
            for i in pick_motion([s.t for s in shots], self.t, count)
        ]

    def act(self, actions: list[Action]) -> ActReport:
        self._hp_ref = self.hp
        performed = 0
        try:
            for i, action in enumerate(actions):
                if self._stopped:
                    break
                performed += 1
                started = self.t
                self._do(action)
                self._log(
                    "action",
                    started,
                    index=i,
                    **action.to_dict(),
                    took_s=round(self.t - started, 3),
                    player_hp=max(self.hp, 0.0),
                    player_stamina=round(self.stamina, 1),
                    boss_hp=max(self.boss.hp, 0.0),
                    distance=round(self.dist, 2),
                    locked_on=self.locked_on,
                    boss_phase=self.boss.phase,
                )
            return ActReport(performed, self._stopped)
        finally:
            self._hp_ref = None

    def elapse(self, seconds: float) -> None:
        self._idle(seconds)

    def now(self) -> float:
        return self.t

    def drain_events(self) -> list[GameEvent]:
        events, self._events = self._events, []
        return events

    def describe(self) -> dict[str, Any]:
        return {"seed": self.seed, "tick_s": TICK}

    def close(self) -> None:
        pass

    # -- simulation ------------------------------------------------------------------

    @property
    def _params(self) -> MockParams:
        assert self.scenario is not None, "load_checkpoint() first"
        return self.scenario.mock

    @property
    def _over(self) -> bool:
        return self.hp <= 0 or self.boss.hp <= 0

    @property
    def _stopped(self) -> str | None:
        """Why the current actions should be cut short, if they should."""
        if self.boss.hp <= 0:
            return "boss_defeated"
        if self.hp <= 0:
            return "died"
        if self._hp_ref is not None:
            self._hp_ref = max(self._hp_ref, self.hp)
            if self._hp_ref - self.hp >= HIT_INTERRUPT_FRACTION * PLAYER_HP:
                return "hit"
        return None

    def _snapshot(self) -> _Snapshot:
        return _Snapshot(
            self.t,
            self.hp,
            self.stamina,
            self.dist,
            self.locked_on,
            self.boss.hp,
            self.boss.phase,
        )

    def _log(self, kind: str, t: float, **data: Any) -> None:
        self._events.append(GameEvent(kind, t, data))

    def _log_boss_attack(self, outcome: str, damage: float = 0.0) -> None:
        self._log(
            "boss_attack", self.t, outcome=outcome, damage=damage, distance=round(self.dist, 2)
        )

    def _idle(self, seconds: float) -> None:
        for _ in range(round(seconds / TICK)):
            if self._stopped:
                return
            self._tick(regen=True)

    def _tick(self, regen: bool) -> None:
        self.t += TICK
        if regen:
            self.stamina = min(STAMINA, self.stamina + STAMINA_REGEN * TICK)
        self._boss_tick()
        self._snapshots.append(self._snapshot())

    def _boss_tick(self) -> None:
        b, p = self.boss, self._params
        b.timer -= TICK
        if b.phase == "stunned":
            if b.timer <= 0:
                b.phase, b.timer = "idle", self.rng.uniform(*p.gap_s)
                self._riposte_ready = False
            return
        if b.phase == "idle":
            # The boss closes to melee range (ranged bosses stop at the edge of theirs).
            target = min(p.boss_reach * 0.8, 1.8)
            if self.dist > target:
                self.dist = max(target, self.dist - BOSS_SPEED * TICK)
            if b.timer <= 0:
                b.phase, b.timer = "windup", p.windup_s
                self._log("boss_windup", self.t, distance=round(self.dist, 2))
            return
        # windup: the strike lands when the timer runs out
        if b.timer > 0:
            return
        if self.dist <= p.boss_reach and self._parrying and self._parry_open:
            b.phase, b.timer = "stunned", STUN_S
            self._riposte_ready = True
            self._log_boss_attack("parried")
            return
        if self.dist <= p.boss_reach and not self._invulnerable:
            if self._blocking and self.stamina >= BLOCK_STAMINA_PER_HIT:
                self.stamina -= BLOCK_STAMINA_PER_HIT
                self.hp -= p.boss_damage * BLOCK_DAMAGE
                self._log_boss_attack("blocked", p.boss_damage * BLOCK_DAMAGE)
            else:
                self.hp -= p.boss_damage
                self._hits_on_player += 1
                self._log_boss_attack("hit", p.boss_damage)
        else:
            self._log_boss_attack("dodged" if self.dist <= p.boss_reach else "out_of_range")
        b.phase, b.timer = "idle", self.rng.uniform(*p.gap_s)

    def _spend(self, cost: float) -> bool:
        if self.stamina <= 0:
            return False
        self.stamina -= cost  # Souls games let you act with partial stamina
        return True

    def _do(self, a: Action) -> None:
        dur = a.duration_ms / 1000
        if a.type is ActionType.SPRINT:
            a = Action(ActionType.MOVE, a.direction, a.duration_ms)
        if a.type in CAMPAIGN_ONLY:
            self._idle(0.3)  # menus and interaction do nothing mid-fight
        elif a.type is ActionType.WAIT or a.type is ActionType.CAMERA:
            self._idle(dur)
        elif a.type is ActionType.TOGGLE_LOCK_ON:
            self.locked_on = not self.locked_on
            self._idle(0.1)
        elif a.type is ActionType.MOVE:
            step = MOVE_SPEED * TICK
            for _ in range(round(dur / TICK)):
                if self._stopped:
                    break
                if a.direction in _FORWARDISH:
                    self.dist = max(0.8, self.dist - step)
                elif a.direction in _BACKISH:
                    self.dist = min(12.0, self.dist + step)
                self._tick(regen=True)
        elif a.type is ActionType.BLOCK:
            self._blocking = True
            for _ in range(round(dur / TICK)):
                if self._stopped:
                    break
                self._tick(regen=False)
                self.stamina = min(STAMINA, self.stamina + STAMINA_REGEN * 0.3 * TICK)
            self._blocking = False
        elif a.type is ActionType.ROLL:
            if not self._spend(ROLL_STAMINA):
                self._log("no_stamina", self.t, type=a.type.value)
                self._idle(ROLL_TIME)
                return
            d = a.direction
            elapsed = 0.0
            while elapsed < ROLL_TIME - 1e-9 and not self._over:
                self._invulnerable = ROLL_IFRAMES[0] <= elapsed <= ROLL_IFRAMES[1]
                frac = TICK / ROLL_TIME
                if d in _BACKISH:
                    self.dist = min(12.0, self.dist + ROLL_DIST * frac)
                elif d in _FORWARDISH or d is Direction.NONE:
                    self.dist = max(0.8, self.dist - ROLL_DIST * frac)
                self._tick(regen=False)
                elapsed += TICK
            self._invulnerable = False
        elif a.type in (ActionType.LIGHT_ATTACK, ActionType.HEAVY_ATTACK):
            startup, total, cost, dmg = LIGHT if a.type is ActionType.LIGHT_ATTACK else HEAVY
            if not self._spend(cost):
                self._log("no_stamina", self.t, type=a.type.value)
                self._idle(total)
                return
            elapsed, hit = 0.0, False
            while elapsed < total - 1e-9 and not self._over:
                self._tick(regen=False)
                elapsed += TICK
                if not hit and elapsed >= startup:
                    hit = True
                    mult, riposte = 0.0, False
                    if self.dist <= PLAYER_REACH:
                        mult = 1.0 if self.locked_on else 0.3
                        if self._riposte_ready and self.boss.phase == "stunned":
                            mult *= RIPOSTE_MULT
                            self._riposte_ready = False
                            riposte = True
                        self.boss.hp -= dmg * mult
                    self._log(
                        "player_attack",
                        self.t,
                        type=a.type.value,
                        outcome="hit" if mult else "out_of_range",
                        damage=dmg * mult,
                        riposte=riposte,
                        distance=round(self.dist, 2),
                    )
        elif a.type is ActionType.PARRY:
            self._parrying = True
            elapsed = 0.0
            while elapsed < PARRY_TIME - 1e-9 and not self._over:
                self._parry_open = PARRY_WINDOW[0] <= elapsed <= PARRY_WINDOW[1]
                self._tick(regen=False)
                elapsed += TICK
            self._parrying = self._parry_open = False
        elif a.type is ActionType.USE_ITEM:
            if self.estus <= 0:
                self._idle(0.5)
                return
            self.estus -= 1
            elapsed, healed = 0.0, False
            while elapsed < ESTUS_TIME - 1e-9 and not self._over:
                self._tick(regen=True)
                elapsed += TICK
                if not healed and elapsed >= ESTUS_HEAL_AT:
                    healed = True
                    before = self.hp
                    self.hp = min(PLAYER_HP, self.hp + PLAYER_HP * ESTUS_HEAL)
                    self._log("heal", self.t, amount=self.hp - before)

    # -- rendering -------------------------------------------------------------------

    def _render(self, s: _Snapshot) -> bytes:
        from PIL import Image, ImageDraw

        w, h = 480, 270
        img = Image.new("RGB", (w, h), (20, 20, 24))
        d = ImageDraw.Draw(img)
        # player HP and stamina bars (top left, as in the game)
        d.rectangle([16, 12, 16 + 180, 20], outline=(80, 80, 80))
        d.rectangle([16, 12, 16 + int(180 * max(s.hp, 0) / PLAYER_HP), 20], fill=(170, 20, 20))
        d.rectangle([16, 24, 16 + int(140 * max(s.stamina, 0) / STAMINA), 30], fill=(40, 150, 40))
        # boss HP bar (bottom centre)
        bw = 320
        x0 = (w - bw) // 2
        d.rectangle([x0, h - 28, x0 + bw, h - 20], outline=(80, 80, 80))
        frac = max(s.boss_hp, 0) / self._params.boss_hp
        d.rectangle([x0, h - 28, x0 + int(bw * frac), h - 20], fill=(150, 20, 20))
        d.text((x0, h - 42), self.scenario.name if self.scenario else "", fill=(220, 220, 220))
        # figures: player on the left, boss at a distance
        ground = h - 70
        px = 120
        bx = px + int(s.dist * 30)
        d.rectangle([px - 6, ground - 30, px + 6, ground], fill=(200, 200, 210))
        colour = {"idle": (120, 60, 60), "windup": (255, 120, 0), "stunned": (90, 90, 200)}
        d.rectangle([bx - 18, ground - 70, bx + 18, ground], fill=colour[s.phase])
        if s.phase == "windup":
            d.text((bx - 20, ground - 90), "!!", fill=(255, 200, 0))
        if s.locked_on:
            d.ellipse([bx - 4, ground - 40, bx + 4, ground - 32], fill=(255, 255, 255))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=80)
        return buf.getvalue()
