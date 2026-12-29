# Running on Linux (Proton and Hyprland)

These are notes from running the real-game backend on an Arch-based desktop (Omarchy) with Hyprland 0.57 and Proton Experimental. The harness finds the window with `hyprctl`, captures it with `grim` (1.5 or later recommended), and plays through a virtual Xbox 360 pad made with uinput.

## Quick start

Install `grim`, make sure your user can write to `/dev/uinput`, then:

```bash
uv sync --extra claude --extra linux
uv run dsbench calibrate
uv run dsbench campaign --backend dsr --agent claude --model claude-haiku-5-5 --budget 2h --max-cost 20
```

Add `--launch` to have the harness start the game, and close it at the end. With a campaign save as well (see [`saves/README.md`](https://github.com/Joe-Heffer/dark-souls-bench/blob/main/saves/README.md)), the whole run needs nobody at the keyboard. Without one, the harness asks you to create the standard character and press Enter when you are in control.

## Order of start-up matters: harness first, then the game

**Dark Souls Remastered under Proton exits when a controller is plugged in while it is running.** Making the virtual uinput pad counts as plugging one in: the kernel logs `input: Microsoft X-Box 360 pad`, Steam Input picks it up as "Controller 0", and Steam removes the game's processes about two seconds later with no crash dialog or core dump.

So the harness makes its virtual pad first and then waits for the game window (`window_wait_s`, 300 s by default; Linux only):

`--launch` handles the order for you, but the game must not already be running. By hand:

1. Close the game if it is running.
2. Start the harness (`dsbench campaign ...` or `dsbench run ...`). It logs `virtual pad ready; launch the game now`.
3. Launch the game from Steam. The harness finds the window as soon as Hyprland maps it.

Also:

* Unplug physical controllers, so the game's player 1 is the virtual pad.
* We recommend turning Steam Input off for the game (*Properties → Controller → Disable Steam Input*). Steam otherwise wraps the pad in its own virtual controller, and the game may see two devices.
* `/dev/uinput` must be writable by your user. On Omarchy it already has a `uaccess` ACL (`getfacl /dev/uinput` shows `user:<you>:rw-`).

## Game settings

* **Turn the HUD on.** HP, stamina and boss HP are read from the HUD bars. With the HUD off, every reading is 0 (a campaign logs a warning at the start): the agent is told it has no health, and in the gauntlet two frames at 0 HP count as a death. `dsbench calibrate` shows `HP 0.0%` with the character in control if the HUD is off.
* Play fullscreen or borderless at 16:9. Fullscreen 1920×1080 works.

## Hyprland

* **Lua dispatchers.** Hyprland 0.55+ with the Lua config no longer accepts `hyprctl dispatch focuswindow address:0x...` (it exits with status 7: `')' expected near 'address'`). The harness first tries `hyprctl dispatch 'hl.dsp.focus({ window = "address:0x..." })'`, then falls back to the old form for older Hyprland versions.
* **Window lookup.** The window is matched by its title (`DARK SOULS™: REMASTERED`), then by its class `steam_app_570940`. Its position is read again before every capture, so it can be on any monitor; on a multi-monitor setup `at` is in the global layout (for example `[2560, 0]` for a second screen).
* **Window capture.** With `grim` 1.5+ and a Hyprland version that reports `stableId` (tested on 0.57), the harness captures the game window itself, so the desktop, bar and notifications never appear in screenshots sent to the agent. Otherwise it captures the screen area where the window is, and only while the game has focus; the bar or a notification can still be drawn over that.
* **Keep the game focused.** The harness checks focus before every set of actions. If you switch away, it waits `refocus_after_s` (5 s by default) and then takes focus back; the game does not pause meanwhile. To stop a run, switch to the terminal and press Ctrl+C within that time. If the game cannot be focused for `focus_timeout_s` (30 s), the run ends with an error.
* Use another monitor for the terminal if you can, so that you can watch the log during a run.

## Steam paths

The save folder is found from Steam's `libraryfolders.vdf`, so games in a second library (for example `/mnt/data/SteamLibrary`) work. The Proton prefix and its `compatdata/570940` folder are inside that library, not under `~/.local/share/Steam`.

## Your own save

The harness backs up your save and restores it at the end, after returning the game to the title screen. With `--launch` it closes the game first. Otherwise, a game that is still in play can save over the restored file. Restored backups are therefore kept next to the save as `DRAKS0005.sl2.dsbench-restored-<time>` (the latest 10): to recover one, close the game and copy it over `DRAKS0005.sl2`.

Steam Cloud downloads the save again if the file is missing when the game starts, so the harness swaps saves only once the game's window is open. The benchmark's save may be uploaded when the game exits, until Steam next syncs your restored one. Consider turning Steam Cloud off for the game if you play it on another computer.

## Models on OpenRouter

* The OpenRouter agent sends `tool_choice: "required"`. Some models have no provider that supports it, and every request fails with `HTTP 404: No endpoints found that support the provided 'tool_choice' value` (seen with `qwen/qwen3.7-flash`). Pick a model whose providers support required tool calls.
* The game does not pause while the model thinks. `z-ai/glm-5.3-flash` took a median of about 16 s per step with its default reasoning, far too slow to react in a fight. Request latency is the main limit on real-game play; use low effort or fast models for anything that needs reactions.

## Run log

Real-game runs on this setup are shakedown runs, not comparable benchmark results, until the checkpoint saves and screen regions are confirmed (see the checklist in [`setup-windows.md`](setup-windows.md)).
