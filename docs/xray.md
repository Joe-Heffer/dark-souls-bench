# X-ray: engine state and outside control

`dsbench xray` reads the running game's own data (health, positions, animations, camera) and lets any program on this computer control the game through the virtual pad, without working from screenshots.

It only reads the game's memory and never writes to it. All control goes through the pad, so the game's normal rules apply. Play **offline**.

**Nothing done with the X-ray is a benchmark result**: it shows far more than a player can see. The benchmark backends do not use it.

## Quick start

With the game running, print what the engine knows:

```bash
uv run dsbench xray state
uv run dsbench xray state --watch 0.5   # one line of JSON every half second
```

To control the game on Linux, **close the game first**: it exits if a controller is plugged in while it runs (see [`setup-linux.md`](setup-linux.md)).

```bash
uv sync --extra linux
uv run dsbench xray serve               # makes the pad, then waits for the game
```

Launch the game when told to, load a character, then from any program:

```bash
curl localhost:8765/state
curl localhost:8765/approach --json '{"target": "nearest", "distance": 2}'
curl localhost:8765/act --json '{"actions": [{"type": "toggle_lock_on"}, {"type": "light_attack"}]}'
```

`dsbench xray serve --read-only` makes no pad and can join a game that is already running. `--port` changes the port (8765) and `--dsr-config` is as for `dsbench run`.

For coding agents, `.claude/skills/dsr-xray/SKILL.md` is a skill on how to play through these requests.

## Requests

| Request | Effect |
|---|---|
| `GET /` | Whether the game is connected, and the number of the latest event (`seq`). |
| `GET /state` | The latest snapshot, read about 30 times a second. |
| `GET /events?since=SEQ&wait=SECONDS` | What changed after event `SEQ`, waiting up to 60 s for something to happen. |
| `GET /screen` | The game window as a JPEG. |
| `POST /act` | Perform 1 to 20 `actions`, in the format in [`methodology.md`](methodology.md#actions), campaign actions included. |
| `POST /approach` | Walk at a character: `target` (`"nearest"`, an `id` or an `entity_id`), `distance` in metres (2), `timeout_s` (10). |
| `POST /stop` | Cut short the request that is using the pad. |

`/act` and `/approach` answer when they finish, with a `result` and the new `state`. The result is `done` or `arrived`, or why it ended early: `hit` (15% of full health lost), `died`, `stopped`, `stuck`, `timeout`, `target_lost` or `not_loaded`. Send `"stop_on_hit": false` to carry on after hits. Only one request can use the pad at a time; others get status 409. Each one gives the game window focus.

`/approach` walks in a straight line and does not find paths or see ledges.

The server only listens on this computer, and refuses requests from web pages.

## State

* `loaded` is false at the title screen and while loading. `menu_open` and `locked_on` are true or false.
* `player` and each of `characters` (nearest first; enemies, bosses and NPCs) have `hp`, `stamina`, `poise`, `position` (x, y up, z, in metres), `heading`, `animation` and `animation_s`, the seconds since that animation was first seen. An attack shows as a change of `animation`, usually before it lands.
* `distance` is in metres from the player. `bearing` is in degrees clockwise from where the camera points, so 90 means pushing the stick right.
* `stats` has soul level, souls and humanity. `camera` has its position and directions on the ground.

Events are `loaded`, `unloaded`, `hp`, `died` and `animation` (within 30 m).

## From Python

```python
from dsbench.xray.session import Session

session = Session().start()  # read-only; pass a pad to control the game
for event in session.events(since=0, wait_s=5):
    print(event)
print(session.state().player)
session.close()
```

## How it finds things

Global pointers are found by searching the game's code for five instruction patterns, so they do not depend on exact addresses. If one is missing the X-ray stops with "this version of the game is not supported". Offsets inside objects are for version 1.03.1.

The layouts come from [DSR-Gadget](https://github.com/JKAnderson/DSR-Gadget), [Dark Souls 1 Overhaul](https://github.com/metal-crow/Dark-Souls-1-Overhaul), [dsr-ai-player](https://github.com/Hasi1i/dsr-ai-player) and [dark-souls-remastered-mobile](https://github.com/smtmRadu/dark-souls-remastered-mobile). No code was copied from them.

What has been checked so far:

* **On the real game (Linux, Proton, version 1.03.1, offline, at the start of the Undead Asylum)**: all five patterns; reconnecting after the game restarts; `loaded` and `menu_open`; positions, distances and bearings; the camera's directions (left and right are not swapped); lock-on; souls after a kill; enemy health, attack and roll animations and the `hp`, `animation` and `died` events in a fight; `/screen`, `/act`, `/stop`, and `/approach` ending in `arrived` and `stuck`.
* **In the game's code**: the offsets of maximum health and maximum stamina.
* **Only from the sources above**: poise, humanity, and characters in other areas, bosses included.
* **Only against an imitation of the game's memory**: the player being hit or dying, and `/approach` correcting a mirrored camera.

Things to know:

* `characters` can include ones that are not visible or active yet, and `nearest` can choose them. At the start of the Undead Asylum it chooses 1810200, where nobody can be seen. Prefer an `entity_id`.
* `animation` is -1 when no action is playing, which includes walking. Picking up an item and opening a door did not produce `animation` events.
* `souls` can take a moment to change after a kill.

On Linux, reading works through `/proc/<pid>/mem`. If it is refused, the error says which system setting to change. On Windows it uses `pymem` (`windows` extra), which has not been tested.
