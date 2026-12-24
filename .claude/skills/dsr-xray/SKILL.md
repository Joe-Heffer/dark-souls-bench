---
name: dsr-xray
description: Control a running Dark Souls Remastered game with `dsbench xray`, reading engine state (health, positions, animations, camera) and sending pad actions over local HTTP. Use when asked to play, drive, explore, fight or inspect the real game outside a benchmark run.
---

# Controlling the game with `dsbench xray`

`dsbench xray` reads the game's memory (it never writes) and drives a virtual pad. Full reference: `docs/xray.md`.

## Ground rules

* Nothing done with the X-ray is a benchmark result. Do not use it in benchmark runs or backends, or report it as one.
* Play **offline**.
* This is the user's real game and save, and nothing here backs the save up. Ask before doing anything hard to undo: starting a new game, attacking an NPC, spending souls or items, or confirming a menu choice you cannot see.
* The game does not pause while you think. Before thinking for long, get to safety.

## Start

First check for a server that is already running: `curl -s localhost:8765/`. If it answers with `"can_control": true`, use it.

* **Only reading:** `uv run dsbench xray state` prints one snapshot. `uv run dsbench xray serve --read-only` serves them, and can join a running game.
* **Controlling, on Linux:** the game **must be closed** before the server starts, because it exits if a controller is plugged in while it runs. If it is running, ask the user to close it.
  1. `uv sync --extra linux`
  2. Run `uv run dsbench xray serve` as a background task.
  3. When it prints `Virtual pad ready`, ask the user to launch the game and load a character. It waits 300 s for the window.
  4. Wait for the `X-ray (reading and control) on ...` line before sending requests.
* **Controlling, on Windows** (untested): `uv sync --extra windows`, then `serve`.

Leave the server running between tasks: stopping it unplugs the pad. Stop only a server you started.

## Loop

Look, do a short burst, look again.

```bash
curl -s localhost:8765/state
curl -s localhost:8765/screen -o "$SCRATCH/screen.jpg"   # then view the image
curl -s localhost:8765/act --json '{"actions": [{"type": "move", "direction": "forward", "duration_ms": 800}]}'
curl -s localhost:8765/approach --json '{"target": "1810200", "distance": 2}'
curl -s "localhost:8765/events?since=0&wait=10"
curl -s localhost:8765/stop --json '{}'
```

`$SCRATCH` stands for any temporary directory. Screenshots show the user's game window, so do not commit them.

The state has no walls, ledges, doors, items or menu text. Look at `/screen` when exploring, in menus, and when the numbers do not explain what happened.

## Actions

`POST /act` takes 1 to 20 actions. Keep bursts to a few, so you can react.

| `type` | Needs | Does |
|---|---|---|
| `move` | `direction`, `duration_ms` | Walk |
| `sprint` | `direction`, `duration_ms` | Run |
| `roll` | `direction` (optional) | Dodge |
| `light_attack`, `heavy_attack`, `parry` | | |
| `block`, `wait` | `duration_ms` | |
| `use_item` | | Use the quick slot item (Estus) |
| `toggle_lock_on` | | |
| `camera` | `direction`, `duration_ms` | Turn the view |
| `interact` | | Doors, items, bonfires, fog gates, menu confirm |
| `dpad` | `direction` (`forward` up, `back` down, `left`, `right`) | Menus and quick slots |
| `open_menu`, `menu_back` | | |

Directions are `forward`, `back`, `left`, `right` and the diagonals (`forward_left` and so on), relative to the camera. `duration_ms` is clamped to 100 to 1500 (default 200); walk further by repeating the action.

## Reading replies

`/act` and `/approach` return `result`, `performed` and the new `state`.

| `result` | What to do |
|---|---|
| `done`, `arrived` | Carry on. |
| `hit` | 15% of full health was lost and the rest was dropped. Look, then roll away, block or heal. |
| `died` | Wait for the respawn; poll `/state` until `loaded` and `player.hp` is above 0. |
| `stuck` | Something is in the way. Check `/screen` and walk round it. |
| `target_lost` | Read `/state` again and pick another target. |
| `not_loaded` | Loading or title screen. Poll `/state`. |
| `timeout`, `stopped` | Look before retrying. |

Errors: 409 means another request is using the pad (wait, or `/stop`); 503 means the game is not ready or the server is read-only; 400 explains what was wrong with the request.

`"stop_on_hit": false` in the body carries on through hits.

## Reading the state

* `characters` is nearest first and includes NPCs, the dead (`hp` 0) and ones not yet visible or active. Choose by `entity_id`, not `"nearest"`, and confirm on `/screen` before attacking.
* `bearing` is degrees clockwise from the camera: 0 is ahead, 90 right, -90 left.
* A change of an enemy's `animation` usually comes before its attack lands. `-1` means no action, walking included.
* `menu_open` true: use `dpad`, `interact` and `menu_back`, and check `/screen`.
* `/approach` walks in a straight line and cannot see ledges. Use it only over ground you have seen on `/screen`.

## Fighting

1. Close in, then `toggle_lock_on` and confirm `locked_on`.
2. Watch `/events` or `/state` for the enemy's `animation` changing, and `roll` or `block`.
3. Attack once or twice after its attack ends, keeping stamina to dodge.

Each request and your own thinking take time, so prefer spacing and safe openings to frame-perfect parries.

## If something fails

* `this version of the game is not supported`: offsets are for version 1.03.1. Report it.
* Memory read refused on Linux: the error names the system setting. Ask the user to change it.
* Window, pad or focus problems: see `docs/setup-linux.md`.
