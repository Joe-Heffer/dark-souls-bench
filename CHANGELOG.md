# Changelog

All notable changes are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
* `dsbench dashboard` (`dashboard` extra): a local web page for watching a run as it happens, comparing finished runs and stepping through attempts.
* Much fuller run recording for dashboards and analysis, described in `docs/data.md`: game state before and after each step, step timing, timed game events (`game_events/`), full model prompts and replies (`traces/`, `prompts/`), per-attempt `metrics`, the final screen of each attempt, and settings, versions and run status in `run.json`. Every JSONL row carries its run id.
* `--thinking-summaries`: record summaries of Claude's thinking (off by default, as it may add latency).
* `openrouter` agent: play with any vision-capable, tool-calling model on OpenRouter (`--agent openrouter --model <id>`, `OPENROUTER_API_KEY`), with cost taken from OpenRouter's usage report.
* Campaign (New Game) mode: `dsbench campaign` plays from a new character for a time budget, counting boss kills and deaths from the screen, with its own report table and a simulator for development.
* Linux support for the real-game backend under Proton on Hyprland: `hyprctl`/`grim` capture, a uinput virtual Xbox 360 pad (`linux` extra) and save-folder discovery in the Proton prefix.
* Strict mypy checking, coverage reporting, pre-commit hooks and a Makefile.
* CI on Python 3.11 to 3.13 (Linux) and 3.13 (Windows), CodeQL, Dependabot and a tag-driven release workflow.
* CLI tests.
* `py.typed` marker.
* Auto-merge of passing minor and patch Dependabot PRs, and a `pip-audit` CI job for known vulnerabilities.

### Changed
* The `openrouter` agent checks the API key and model id before the run starts, and names close matches for a wrong id, instead of turning every step into a WAIT.
* Split the README into concise overview + focused guides in `docs/` (`getting-started.md`, `agents.md`, `cli.md`, `architecture.md`).
* Linux: the virtual pad is created before the game window is looked up, and the harness waits up to `window_wait_s` (300 s) for the game, so the game can be launched after the harness. The game exits if a controller is plugged in while it runs.
* Linux: the game window is focused with Hyprland's Lua dispatcher (0.55+), falling back to `focuswindow`.
* Roll is now on B, matching the game's default layout (A is interact); fog gates are entered with the new `interact` action.
* Wider ruff rule set (`SIM`, `RUF`, `PT`, `C4`, `PTH`).

### Fixed
* `dsbench report` no longer scores and ranks unfinished runs, which counted bosses they had not reached as zero. They are listed separately with their status and progress.
* `dsbench report` ranks simulator and real-game runs in separate tables.
* Real game: the agent no longer gets screenshots of the desktop when another window or workspace is in front. Linux captures the game window itself (`grim` 1.5+); otherwise the screen is only captured while the game has focus.
* Real game: the harness takes focus back before acting if the game has lost it (`refocus_after_s`, `focus_timeout_s`).
* Real game: the game is focused before quitting to the title at the end of a run, and restored save backups are kept, so stopping with Ctrl+C no longer risks losing the player's save.
* Glowing orange messages on the ground are no longer read as a boss health bar.
* Warnings when the HUD cannot be read at the start of a campaign, and when the game was started before the virtual pad (Linux).

## [0.1.0]

### Added
* Boss-gauntlet harness, scoring, simulator backend, Windows backend, and Claude, scripted and random agents.
