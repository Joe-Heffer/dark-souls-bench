# Changelog

All notable changes are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
* Community runs: `dsbench pack` and `dsbench verify` check a run before it is sent in or published, `publish --submitted-by` lists it in a separate table, and a `contribute-run` agent skill helps contributors. A funding page and GitHub Sponsors button. `AGENTS.md` and `llms.txt` point coding agents at the right instructions.
* A run stops after 20 failed API calls in a row, and is marked `failed` so that it is not ranked.
* Results on the website: a leaderboard page and the dashboard, running in the visitor's browser. `dsbench publish` uploads finished real-game runs to a GitHub release, and `dsbench site` builds the pages. No results are stored in the repository, and CI refuses files over 1 MB.
* `openrouter-decision` agent: play with a decision model such as `typesafe/jev-1.14` through OpenRouter's Decisions API. The model answers multiple-choice questions about the screen, and the answers make one action per step.
* Campaign progress diagnostics: best boss damage, boss encounters, longest life, deaths per hour and blocked moves, in reports, the dashboard and `summary.json`. They do not change the ranking. Not yet checked against the real game.
* Assistance for every model, described in `docs/methodology.md`: general tips, notes when the agent seems stuck, and 20 steps of history instead of 8. `--no-assistance` turns it off. `run.json` records the version, and reports and the dashboard keep different versions apart.
* Campaign milestones (bonfire lit, boss reached), which separate runs that defeat no boss. Not yet checked against the real game.
* `view_change`, `feedback` and `rejected` in step records.
* Agents for OpenAI (Responses API), Gemini, xAI, Mistral, Groq, Together, Fireworks, DeepSeek and any OpenAI-compatible server (`openai-compatible` with `--base-url`).
* `--launch` for `dsbench run` and `dsbench campaign`: start the real game through Steam, and close it before the player's save is restored.
* Campaigns start from `saves/new_game.sl2` if it exists, so nobody has to create the character.
* `dsbench game status`, `close` and `keep-save`, and a `run-benchmark` agent skill, for starting and checking runs without looking at the screen.
* `dsbench xray`: read the running game's engine state (characters, positions, animations, camera) and control the game from other programs over local HTTP. Never used by benchmark runs.
* A `dsr-xray` agent skill (`.claude/skills/`) for controlling the game with `dsbench xray`.
* `dsbench dashboard` (`dashboard` extra): a local web page for watching a run as it happens, comparing finished runs and stepping through attempts.
* 95% intervals: Wilson for pass@1 (per boss and overall) and bootstrap for mean damage.
* `--decision-timeout` (default 10 s): a slow model reply becomes a `wait`, counted under timeouts. Requests are no longer retried; before, one could block a fight for up to 10 minutes.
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
* **Results from before these changes are not comparable with later ones.**
* One invalid action no longer wastes the whole step: the actions before it are performed, and the agent is told what was wrong. For agents, `move` and `sprint` with direction `none` go forward.
* Campaign notes can be up to 1500 characters (was 600), and empty notes keep the old ones.
* Extra screenshots (`--frames`) now come from about 0.2 s before the current one, to show motion, instead of from earlier steps.
* The actions left in a step are dropped after a big hit (15% of full health), a death or a win. A victory or death banner that appears during a long step is no longer missed.
* pass@1 is the headline metric and reports are ranked by it, then by mean damage. Bosses beaten and the score are still reported.
* Backends must implement `motion_frames` and return an `ActReport` from `act`.
* The `openrouter` agent checks the API key and model id before the run starts, and names close matches for a wrong id, instead of turning every step into a WAIT.
* Split the README into concise overview + focused guides in `docs/` (`getting-started.md`, `agents.md`, `cli.md`, `architecture.md`).
* Linux: the virtual pad is created before the game window is looked up, and the harness waits up to `window_wait_s` (300 s) for the game, so the game can be launched after the harness. The game exits if a controller is plugged in while it runs.
* Linux: the game window is focused with Hyprland's Lua dispatcher (0.55+), falling back to `focuswindow`.
* Roll is now on B, matching the game's default layout (A is interact); fog gates are entered with the new `interact` action.
* Wider ruff rule set (`SIM`, `RUF`, `PT`, `C4`, `PTH`).
* The dashboard is much faster, most of all with long attempts and many runs. Charts are sent as Arrow data, only new lines of growing files are parsed, runs are read again only when they change, and the bootstrap interval, which it does not show, is no longer computed.

### Fixed
* Documentation: updated stale headline-metric descriptions (`Score (0–100%)`), CLI reference tables and options (`verify`, `pack`, `publish --submitted-by`, `site`, `game --dsr-config`, `campaign --base-url`), repository layout, cross-references, raw `$k$` formatting, URL casing and British English spellings across `docs/` and `README.md`.
* `menus.quit_to_title` opened the Status page instead of quitting. The harness now also checks that it reached the title screen, and tries again if not. `menus.load_game` is gone: the harness presses A until the health bar appears.
* The player's health and stamina always read 0% on the real game: the screen regions were off the bars, and the colour thresholds too bright for the HUD.
* One failed capture while the game window was opening switched the whole run to capturing the screen area, which can include notifications.
* `dsbench report` no longer scores and ranks unfinished runs, which counted bosses they had not reached as zero. They are listed separately with their status and progress.
* `dsbench report` ranks simulator and real-game runs in separate tables.
* `campaign --max-cost` never triggered for models without a known price, including `claude-opus-5-6` and `claude-sonnet-5-6`. Those two are now priced, and a cap on an unpriced model is refused before the run starts.
* Attempts that ended in a harness error counted as losses. They are now reported separately and not scored.
* Real game: the agent no longer gets screenshots of the desktop when another window or workspace is in front. Linux captures the game window itself (`grim` 1.5+); otherwise the screen is only captured while the game has focus.
* Real game: the harness takes focus back before acting if the game has lost it (`refocus_after_s`, `focus_timeout_s`).
* Real game: the game is focused before quitting to the title at the end of a run, and restored save backups are kept, so stopping with Ctrl+C no longer risks losing the player's save.
* Glowing orange messages on the ground are no longer read as a boss health bar.
* Warnings when the HUD cannot be read at the start of a campaign, and when the game was started before the virtual pad (Linux).

## [0.1.0]

### Added
* Boss-gauntlet harness, scoring, simulator backend, Windows backend, and Claude, scripted and random agents.
