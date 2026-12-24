"""A simulated New Game run for testing campaign mode.

It is not a model of Dark Souls. The world is a chain of areas, each ending
at a fog gate in front of a boss from the gauntlet (fought with the
`MockBackend` fight simulator). Walking through an area risks hits from
enemies; dying sends the player back to the start of the area with full HP
and Estus, as resting at a bonfire would. Sensible play (move on, heal when
low, go through the fog, fight well) gets further than random play.
"""

from __future__ import annotations

import io
import random
from collections.abc import Callable
from functools import partial
from typing import Any

from ..scenarios import DEFAULT_SCENARIOS, Scenario, load_scenarios
from ..types import (
    HIT_INTERRUPT_FRACTION,
    Action,
    ActionType,
    ActReport,
    Direction,
    Frame,
    GameEvent,
    GameState,
)
from .mock import ESTUS_HEAL, MOVE_SPEED, PLAYER_HP, STAMINA, TICK, MockBackend

AREA_LENGTH = 30.0  # metres from the bonfire to the fog gate
SPRINT_MULT = 1.6
ENEMY_HIT_RATE = 0.06  # chance per second of an enemy hit while exploring
ENEMY_DAMAGE = 70.0
ESTUS = 5

_FORWARDISH = {Direction.FORWARD, Direction.FORWARD_LEFT, Direction.FORWARD_RIGHT}
_BACKISH = {Direction.BACK, Direction.BACK_LEFT, Direction.BACK_RIGHT}


class MockCampaignBackend:
    def __init__(
        self,
        seed: int = 0,
        scenarios: list[Scenario] | None = None,
        render_frames: bool = True,
    ):
        self.seed = seed
        self.areas = scenarios or load_scenarios(DEFAULT_SCENARIOS)
        self.render_frames = render_frames
        self.fight = MockBackend(seed=seed, render_frames=render_frames)
        self.start_new_game()

    # -- CampaignBackend -------------------------------------------------------------

    def start_new_game(self) -> None:
        self.rng = random.Random(f"{self.seed}:campaign")
        self.t = 0.0
        self.area = 0
        self.kills = 0
        self.deaths = 0
        self.bonfire_lit = self.boss_reached = False
        self.in_fight = False
        self._events: list[GameEvent] = []
        self._respawn()

    def read_state(self) -> GameState:
        if self.in_fight:
            s = self.fight.read_state()
            s.boss_defeated = s.player_dead = False
            s.bosses_defeated, s.deaths = self.kills, self.deaths
            s.bonfire_lit, s.boss_reached = self.bonfire_lit, self.boss_reached
            return s
        return GameState(
            player_hp=max(self.hp, 0.0),
            player_hp_max=PLAYER_HP,
            boss_hp=0.0,
            boss_hp_max=1.0,
            player_stamina=STAMINA,
            player_stamina_max=STAMINA,
            estus=self.estus,
            boss_visible=False,
            bosses_defeated=self.kills,
            deaths=self.deaths,
            bonfire_lit=self.bonfire_lit,
            boss_reached=self.boss_reached,
        )

    def observe(self) -> bytes | None:
        if not self.render_frames:
            return None
        return self.fight.observe() if self.in_fight else self._render()

    def motion_frames(self, count: int) -> list[Frame]:
        # Exploring is drawn as a still map, so only fights have motion to show.
        return self.fight.motion_frames(count) if self.in_fight else []

    def act(self, actions: list[Action]) -> ActReport:
        kills, deaths = self.kills, self.deaths
        hp_ref = self.read_state().player_hp
        for i, a in enumerate(actions):
            if self.in_fight:
                self._in_fight(partial(self.fight.act, [a]), index=i)
            else:
                started = self.t
                if self.finished:
                    self.t += a.duration_ms / 1000
                else:
                    self._explore(a)
                self._log(
                    "action",
                    started,
                    index=i,
                    **a.to_dict(),
                    took_s=round(self.t - started, 3),
                    player_hp=max(self.hp, 0.0),
                    area=self.area + 1,
                    progress_m=round(self.progress, 1),
                )
            performed = i + 1
            if self.kills > kills:
                return ActReport(performed, "boss_defeated")
            if self.deaths > deaths:
                return ActReport(performed, "died")
            hp = self.read_state().player_hp
            hp_ref = max(hp_ref, hp)
            if hp_ref - hp >= HIT_INTERRUPT_FRACTION * PLAYER_HP:
                return ActReport(performed, "hit")
        return ActReport(len(actions))

    def elapse(self, seconds: float) -> None:
        if self.finished:
            self.t += seconds
        elif self.in_fight:
            self._in_fight(lambda: self.fight.elapse(seconds))
        else:
            self._pass(seconds, moving=False)

    def now(self) -> float:
        return self.t

    def drain_events(self) -> list[GameEvent]:
        events, self._events = self._events, []
        return events

    def describe(self) -> dict[str, Any]:
        return self.fight.describe() | {"areas": [s.id for s in self.areas]}

    def close(self) -> None:
        pass

    # -- simulation ------------------------------------------------------------------

    def _log(self, kind: str, t: float, **data: Any) -> None:
        self._events.append(GameEvent(kind, t, data))

    @property
    def finished(self) -> bool:
        """Every boss in the chain is dead."""
        return self.area >= len(self.areas)

    def _respawn(self) -> None:
        self.hp = PLAYER_HP
        self.estus = ESTUS
        self.progress = 0.0
        self.in_fight = False

    def _die(self) -> None:
        self.deaths += 1
        self._log("died", self.t, area=self.area + 1, in_fight=self.in_fight)
        self._respawn()

    def _pass(self, seconds: float, moving: bool) -> None:
        """Let time pass while exploring, with a chance of enemy hits."""
        for _ in range(max(1, round(seconds / TICK))):
            self.t += TICK
            rate = ENEMY_HIT_RATE * (1.0 if moving else 0.5)
            if self.rng.random() < rate * TICK:
                self.hp -= ENEMY_DAMAGE
                self._log("enemy_hit", self.t, damage=ENEMY_DAMAGE)
                if self.hp <= 0:
                    self._die()
                    return

    def _explore(self, a: Action) -> None:
        dur = a.duration_ms / 1000
        if a.type in (ActionType.MOVE, ActionType.SPRINT):
            speed = MOVE_SPEED * (SPRINT_MULT if a.type is ActionType.SPRINT else 1.0)
            sign = 1.0 if a.direction in _FORWARDISH else -1.0 if a.direction in _BACKISH else 0
            self.progress = max(0.0, min(AREA_LENGTH, self.progress + sign * speed * dur))
            self._pass(dur, moving=True)
        elif a.type is ActionType.USE_ITEM:
            self._pass(1.5, moving=False)
            if self.estus > 0 and not self.in_fight and self.hp > 0:
                self.estus -= 1
                before = self.hp
                self.hp = min(PLAYER_HP, self.hp + PLAYER_HP * ESTUS_HEAL)
                self._log("heal", self.t, amount=self.hp - before)
        elif a.type is ActionType.INTERACT and self.progress >= AREA_LENGTH:
            self._enter_fight()
        elif a.type is ActionType.INTERACT and self.progress == 0:
            self.bonfire_lit = True
            self._pass(0.5, moving=False)
        elif a.type in (ActionType.CAMERA, ActionType.WAIT, ActionType.BLOCK):
            self._pass(dur, moving=False)
        else:
            self._pass(0.5, moving=False)

    def _enter_fight(self) -> None:
        self.fight.load_checkpoint(self.areas[self.area], attempt=self.deaths + 1)
        self.fight.hp = self.hp
        self.fight.estus = self.estus
        self.in_fight = self.boss_reached = True
        self._log("fight_started", self.t, boss=self.areas[self.area].id, area=self.area + 1)

    def _in_fight(self, step: Callable[[], object], index: int = 0) -> None:
        before = self.fight.t
        step()
        offset = self.t - before  # the fight has its own clock
        for e in self.fight.drain_events():
            if e.kind == "action":
                e.data["index"] = index
            self._events.append(GameEvent(e.kind, e.t + offset, e.data))
        self.t += self.fight.t - before
        state = self.fight.read_state()
        if state.boss_defeated:
            self.kills += 1
            self._log("boss_defeated", self.t, boss=self.areas[self.area].id)
            self.area += 1
            self.hp, self.estus = state.player_hp, self.fight.estus
            self.progress = 0.0
            self.in_fight = False
        elif state.player_dead:
            self._die()

    def _render(self) -> bytes:
        from PIL import Image, ImageDraw

        w, h = 480, 270
        img = Image.new("RGB", (w, h), (24, 28, 22))
        d = ImageDraw.Draw(img)
        d.rectangle([16, 12, 16 + 180, 20], outline=(80, 80, 80))
        d.rectangle([16, 12, 16 + int(180 * max(self.hp, 0) / PLAYER_HP), 20], fill=(170, 20, 20))
        # the path from the bonfire (left) to the fog gate (right)
        y = h - 70
        d.line([40, y, w - 40, y], fill=(90, 90, 70), width=2)
        d.ellipse([34, y - 12, 46, y], fill=(255, 140, 0))
        d.rectangle([w - 46, y - 50, w - 34, y], fill=(220, 220, 230))
        px = 40 + int((w - 80) * self.progress / AREA_LENGTH)
        d.rectangle([px - 6, y - 30, px + 6, y], fill=(200, 200, 210))
        name = self.areas[self.area].name if not self.finished else "every boss defeated"
        d.text((16, h - 40), f"Area {self.area + 1}: {name}", fill=(220, 220, 220))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=80)
        return buf.getvalue()
