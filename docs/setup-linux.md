# Running on Linux (Proton and Hyprland)

These are notes from running the real-game backend on an Arch-based desktop (Omarchy) with Hyprland 0.57 and Proton Experimental. The harness finds the window with `hyprctl`, captures it with `grim`, and plays through a virtual Xbox 360 pad made with uinput.

## Quick start

Install `grim`, make sure your user can write to `/dev/uinput`, then:

```bash
uv sync --extra claude --extra linux
uv run dsbench calibrate
uv run dsbench campaign --backend dsr --agent claude --model claude-haiku-5-5 --budget 2h --max-cost 20
```

With an empty `menus.new_game` (the default), the harness asks you to create the standard character and press Enter when you are in control.

## Order of start-up matters: harness first, then the game

**Dark Souls Remastered under Proton exits when a controller is plugged in while it is running.** Making the virtual uinput pad counts as plugging one in: the kernel logs `input: Microsoft X-Box 360 pad`, Steam Input picks it up as "Controller 0", and Steam removes the game's processes about two seconds later with no crash dialog or core dump.

So the harness makes its virtual pad first and then waits for the game window (`window_wait_s`, 300 s by default; Linux only):

1. Close the game if it is running.
2. Start the harness (`dsbench campaign ...` or `dsbench run ...`). It logs `virtual pad ready; launch the game now`.
3. Launch the game from Steam. The harness finds the window as soon as Hyprland maps it.

Also:

* Unplug physical controllers, so the game's player 1 is the virtual pad.
* We recommend turning Steam Input off for the game (*Properties → Controller → Disable Steam Input*). Steam otherwise wraps the pad in its own virtual controller, and the game may see two devices.
* `/dev/uinput` must be writable by your user. On Omarchy it already has a `uaccess` ACL (`getfacl /dev/uinput` shows `user:<you>:rw-`).

## Game settings

* **Turn the HUD on.** HP, stamina and boss HP are read from the HUD bars. With the HUD off, every reading is 0: the agent is told it has no health, and in the gauntlet two frames at 0 HP count as a death. `dsbench calibrate` shows `HP 0.0%` with the character in control if the HUD is off.
* Play fullscreen or borderless at 16:9. Fullscreen 1920×1080 works.

## Hyprland

* **Lua dispatchers.** Hyprland 0.55+ with the Lua config no longer accepts `hyprctl dispatch focuswindow address:0x...` (it exits with status 7: `')' expected near 'address'`). The harness first tries `hyprctl dispatch 'hl.dsp.focus({ window = "address:0x..." })'`, then falls back to the old form for older Hyprland versions.
* **Window lookup.** The window is matched by its title (`DARK SOULS™: REMASTERED`), then by its class `steam_app_570940`. Its position is read again before every capture, so it can be on any monitor; on a multi-monitor setup `at` is in the global layout (for example `[2560, 0]` for a second screen).
* **Bar overlay.** `grim` captures what is composited on screen. If the game is not focused, the desktop bar (26 px on Omarchy) is drawn over the top of the capture. The HUD sits below the bar, so readings are unaffected, but screenshots sent to the agent show it until the game is focused. The harness focuses the game before handing over.
* Focusing the game takes keyboard focus away from your terminal. Use another monitor for the terminal if you can.

## Steam paths

The save folder is found from Steam's `libraryfolders.vdf`, so games in a second library (for example `/mnt/data/SteamLibrary`) work. The Proton prefix and its `compatdata/570940` folder are inside that library, not under `~/.local/share/Steam`.

## Models on OpenRouter

* The OpenRouter agent sends `tool_choice: "required"`. Some models have no provider that supports it, and every request fails with `HTTP 404: No endpoints found that support the provided 'tool_choice' value` (seen with `qwen/qwen3.7-flash`). Pick a model whose providers support required tool calls.
* The game does not pause while the model thinks. `z-ai/glm-5.3-flash` took a median of about 16 s per step with its default reasoning, far too slow to react in a fight. Request latency is the main limit on real-game play; use low effort or fast models for anything that needs reactions.

## Run log

Real-game runs on this setup are shakedown runs, not comparable benchmark results, until the checkpoint saves and screen regions are confirmed (see the checklist in `setup-windows.md`).
