# Contribute a run

You can add to the benchmark without giving money. Run it on your own copy of *Dark Souls Remastered* with your own API key, then send in the result. Contributed runs appear in a separate **community** table.

## What you need

* *Dark Souls Remastered* on Steam, on [Windows](setup-windows.md) or [Linux](setup-linux.md). The simulator is for development only and its results are not accepted.
* An API key for a model with vision. See [Agents](agents.md).
* Screen recording software, such as [OBS Studio](https://obsproject.com/).

## Ask your coding agent

Paste this into Claude Code, or another agent that can run commands on the gaming PC:

```text
Clone https://github.com/Joe-Heffer/dark-souls-bench and follow
.claude/skills/contribute-run/SKILL.md to help me contribute a benchmark run.
```

Agents can also start from [`llms.txt`](llms.txt), or from [`AGENTS.md`](https://github.com/Joe-Heffer/dark-souls-bench/blob/main/AGENTS.md) once they have cloned the repository.

## Or do it yourself

Start with a **campaign** run. It begins at New Game, so you need no checkpoint saves.

1. Install [uv](https://docs.astral.sh/uv/), then the harness:

    ```bash
    git clone https://github.com/Joe-Heffer/dark-souls-bench
    cd dark-souls-bench
    uv sync --extra claude     # on Linux, add: --extra linux
    ```

2. Follow the setup guide for your system, and set your API key.
3. Start recording the screen.
4. Run the campaign. `--max-cost` caps what you spend, in US dollars:

    ```bash
    uv run dsbench campaign --backend dsr --launch --agent claude \
      --model claude-haiku-5-5 --budget 2h --max-cost 5
    ```

    The first time, the harness may ask you to create the character. See [Making the campaign save](https://github.com/Joe-Heffer/dark-souls-bench/blob/main/saves/README.md#making-the-campaign-save).

5. Check and zip the run:

    ```bash
    uv run dsbench pack results/<run id>
    ```

6. [Open a submission](https://github.com/Joe-Heffer/dark-souls-bench/issues/new?template=submit_run.yml) with the zip and a link to the video.

A **gauntlet** run is also welcome. It needs all ten bosses, at least three attempts each, and the [checkpoint saves](https://github.com/Joe-Heffer/dark-souls-bench/blob/main/saves/README.md), which you have to make yourself because save files are not distributed.

## How runs are checked

`dsbench verify` rejects a run if:

* it was not on the real game, or did not finish;
* the harness was not an unmodified git checkout;
* a gauntlet does not use the committed scenarios, or lacks attempts;
* the totals disagree with the step records, events or screenshots;
* model replies are missing, or the timings are impossible.

A maintainer also watches the video and compares it with the records.

These checks catch mistakes and careless fakes. Someone who controls the computer can defeat them, which is why community results are listed apart and labelled **not verified**.

## For maintainers

Treat a submitted zip as untrusted. `verify` unpacks only the file types that `pack` writes.

```bash
uv run dsbench verify <downloaded>.zip          # unpacks into submissions/
uv run dsbench publish submissions/<run id> --submitted-by <GitHub user>
```

Before publishing, watch the video and read some of the traces.
