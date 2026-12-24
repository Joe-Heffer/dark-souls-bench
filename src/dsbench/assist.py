"""Help that every agent gets in the same form: general tips and "you seem stuck" notes.

The help never says where to go or how to beat a particular boss, and it uses only
what the agent can already see: the screenshots, its own actions and the health bars.
Raise ASSISTANCE_VERSION when anything here changes what agents are told, because
results are only comparable between runs with the same version.
"""

from __future__ import annotations

import io
from collections import deque
from collections.abc import Sequence

from .types import Action, ActionType, GameState

ASSISTANCE_VERSION = 1  # recorded in run.json; 0 means the run had no assistance

HISTORY_LEN = 20
UNASSISTED_HISTORY_LEN = 8

BOSS_TIPS = """
Tips:
* If your attacks do not lower the boss's health, you are out of reach or facing
  the wrong way. Lock on and move closer before attacking again.
* Keep some stamina back for a roll or a block.
* Heal when the boss is far away or has just finished an attack.
* If something has failed several times, do something different.
"""

CAMPAIGN_TIPS = """
More tips:
* Glowing orange or red writing on the ground is a message, not an item. It cannot
  be picked up, and you never need to read it. Items to pick up are a small white
  or blue-white glow, often on a body.
* When interact would do something, a prompt appears near the bottom of the screen.
  With no prompt, pressing it again will not help.
* If you do not know where to go, turn the camera until you have seen all around
  you, then walk towards a door, opening, ladder or stairs.
* If a wall fills the view, turn the camera before you move again.
* Cross open ground with moves of 1000 ms or more. Use short moves only to line up
  with something close.
* A locked door needs a key or another way round.
* If a menu or message box covers the screen, close it with menu_back.
* If something has failed two or three times, do something different, and write in
  your notes what did not work.
"""

# The view is compared as a tiny greyscale picture, without the middle, where the
# player's character is animated even when it walks into a wall.
_GRID = (32, 18)
_CELLS = [y * 32 + x for y in range(18) for x in range(32) if not (11 <= x < 21 and y >= 5)]
# Measured on a screenshot of the real game: flicker and a different pose give up to
# about 0.02, a 3% zoom 0.2, and turning the camera noticeably over 0.6.
SAME_VIEW = 0.1

_TRAVEL = {ActionType.MOVE, ActionType.SPRINT, ActionType.ROLL, ActionType.CAMERA}
_ATTACKS = {ActionType.LIGHT_ATTACK, ActionType.HEAVY_ATTACK}
BLOCKED_STEPS = 2
INTERACT_WINDOW = 8
INTERACT_LIMIT = 5
MISSED_STEPS = 4


def view_signature(jpeg: bytes) -> list[int] | None:
    """A tiny version of the screen for comparing views, or None if it is not an image."""
    from PIL import Image

    try:
        img = Image.open(io.BytesIO(jpeg))
        img.draft("L", (_GRID[0] * 4, _GRID[1] * 4))  # decodes at a fraction of the size
        small = img.convert("L").resize(_GRID, Image.Resampling.BOX).tobytes()
    except OSError:
        return None
    return [small[i] for i in _CELLS]


def view_difference(before: Sequence[int], after: Sequence[int]) -> float:
    """How far the view changed: 0 for not at all, about 1 for a different view.

    It is relative to the contrast of the scene, as much of the game is very dark.
    """
    n = len(before)
    mean = sum(before) / n
    contrast = (sum((v - mean) ** 2 for v in before) / n) ** 0.5
    return sum(abs(a - b) for a, b in zip(before, after, strict=True)) / n / max(contrast, 1.0)


class Coach:
    """Notices when an agent is getting nowhere.

    Call `look` with each new screenshot, then `hints`, then `acted` once the
    agent's actions have run.
    """

    def __init__(self, campaign: bool) -> None:
        self.campaign = campaign
        self._view: list[int] | None = None
        self._travelled = False
        self._blocked = 0
        self._interacts: deque[bool] = deque(maxlen=INTERACT_WINDOW)
        self._missed = 0
        self._boss_hp: float | None = None

    def look(self, jpeg: bytes | None) -> float | None:
        """How much the view has changed since the last screenshot, if that is known."""
        view = view_signature(jpeg) if jpeg else None
        change = None
        if view is not None and self._view is not None:
            change = view_difference(self._view, view)
        self._view = view
        if self._travelled:
            blocked = change is not None and change < SAME_VIEW
            self._blocked = self._blocked + 1 if blocked else 0
        return change

    @property
    def travelled(self) -> bool:
        """The last step tried to move or turn."""
        return self._travelled

    @property
    def blocked(self) -> bool:
        """The last step tried to move or turn while exploring, and the view stayed the same."""
        return self.campaign and self._travelled and self._blocked > 0

    def acted(self, performed: list[Action], after: GameState, interrupted: str | None) -> None:
        kinds = {a.type for a in performed}
        self._travelled = bool(kinds & _TRAVEL)
        self._interacts.append(ActionType.INTERACT in kinds)
        boss_hp = after.boss_hp_fraction if after.boss_visible else None
        if boss_hp is None or self._boss_hp is None or boss_hp < self._boss_hp - 0.005:
            self._missed = 0
        elif kinds & _ATTACKS:
            self._missed += 1
        self._boss_hp = boss_hp
        if interrupted in ("died", "boss_defeated"):  # a new place, or a new fight
            self._travelled = False
            self._blocked = self._missed = 0
            self._interacts.clear()

    def hints(self) -> list[str]:
        out = []
        # In a boss fight a still view is normal: the camera follows the boss.
        if self.campaign and self._blocked >= BLOCKED_STEPS:
            out.append(
                f"The view has barely changed over your last {self._blocked} attempts to move "
                "or turn. Something is probably in your way, or a menu or message is open. "
                "Try something different, such as turning the camera a long way and walking "
                "in a new direction."
            )
        presses = sum(self._interacts)
        if self.campaign and presses >= INTERACT_LIMIT:
            out.append(
                f"You used interact in {presses} of your last {len(self._interacts)} steps. "
                "If nothing came of it, there is probably nothing to use here. Leave it, look "
                "around and go somewhere else."
            )
        if self._missed >= MISSED_STEPS:
            out.append(
                f"Your attacks in the last {self._missed} attacking steps did not lower the "
                "boss's health. You are probably out of reach or not facing it."
            )
        return out
