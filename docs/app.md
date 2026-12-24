# The app, the terminal setup and the settings

You don't need any of this to use Agent Habits: `/habits` does the whole job in chat. This page is for people who
want a window or a terminal instead, and for changing settings. `agent-habits` below is the installed package
(`uv tool install agent-habits`); from the skill, run `python3 <skill folder>/scripts/habits.py` instead.

Both of these label chats with `claude -p` or `codex exec`, in batches of 25 messages, through your own login.
A month of 2,000 messages takes about 15 minutes with `claude`. The skill avoids that, because the agent you're
already talking to does the reading.

## The app

The same package includes the terminal and browser interfaces. Run `agent-habits` or
`agent-habits setup` in a terminal. 

```text
Open the graphical interface (GUI) in your browser? [y/N]
```

Type **yes** to open the local app. Type **no** or press **Enter** to continue in the terminal.
Use `agent-habits gui` to go straight to the app. Explicit setup options and piped setup
answers skip the interface question, including `setup --yes` and `setup --json`.

### Where to find your habits

Open **My habits** at the top of the app, even while the chat history loads. It shows the
instructions you saved, their project scope and the evidence behind each one. A new suggestion
stays in **Review** until you select **Save to My habits**. The app then opens the saved list.
Use **Edit habits** to change instructions or destinations. Changes take effect on save.

**Storage and agents** shows the local file (`~/.claude/agent-habits/state.json` by default,
or `$HABITS_HOME/state.json`) and checks the generated block in each selected agent file.
The count reflects matching instructions on disk. Claude Code uses a session hook instead.
In the terminal, `agent-habits list` shows IDs and status, including inactive entries.
Run `agent-habits why <id>` for the evidence.

### Running a scan

The app listens on a random loopback port. Keep its private URL to yourself. Use `--no-open` to
print the URL without opening the browser. Ctrl+C stops the app after current work finishes.

1. The app reads supported local history into a private cache. Pick a window of 7, 30, 90 or 365 days.
   Each chat source has its own timeline. Taller marks mean more messages in that interval.
   Select a row to include or exclude it. The message and chat totals update with your selection.
   **Quick scan** filters for common English phrases locally. It can miss unexpected habits.
2. Pick Codex or Claude independently of those sources. Check the pending count and estimated
   time before starting. Labels from completed batches are reused. You can pause after active
   batches, change logins and resume. The app never switches automatically on failure.
3. Review the instructions and their evidence. Edit or dismiss any line. Select the destinations,
   then save. Deselecting a previously enabled file removes the generated block on save.
   Filtering the list keeps edits to hidden habits. On phones, **Save options** jumps to the
   destination controls. Automatic catch-up is opt-in in the GUI.
4. The theme follows your system initially. Use the sun or moon to change it.

## Terminal setup

1. Asks what agents should call you (it suggests your git name).
2. Reads your last 30 days of chats, from every agent it supports that you use. It tells you how many
   messages it found, what goes to the model and roughly how long that takes, then asks before sending
   anything. A month of about 2,000 messages took 15 minutes with `claude`; `codex` is about 2.5 times slower.
3. Shows every habit it found, each with your own words as evidence. You keep it, dump it (it never comes
   back), or reword it. The 2-a-day limit doesn't apply here, because you review everything at once.
   ```
   3/9  [g.verify_live] Run it end to end with real data before calling it done.
      asked in 9 threads: "did you actually run it?" · "test it for real"
      keep / dump / edit / all [k]
   ```
4. Offers to write the habits into the instruction files of the other agents it finds (Codex, Gemini CLI,
   OpenCode and OpenClaw), and switches the Claude Code hooks on if you use Claude Code. From the next session, agents
   start with your habits.

After that there is nothing to schedule if you use Claude Code. When you open a session and the last run is more than a day old,
the session hook starts a catch-up run in the background, which reads only the chats that are new. A habit
learned this way is mentioned once, in the next session, and `agent-habits drop <id>` undoes it. To change
the interval, set `auto_learn_hours` in `config.json`; 0 turns it off. Without Claude Code, run
`agent-habits nightly` now and then (from cron, say); it reads only what is new.

### If it stops

The first batch runs alone. A failed model call or an incomplete response stops the run with an
error before setup installs hooks or updates agent instructions. Check the selected CLI's login
and usage allowance, then run `agent-habits setup` again. Completed batches stay on disk.
Only messages without labels need labelling. Setup never switches providers in response to an error.

Version 0.3.0 could report success after every batch failed. If the log showed only
`0 labels`, the scan didn't establish whether you have habits. The count in that version's
`state.json` could include failed messages. If you need to pause background retries before
running setup again, set `auto_learn_hours` to `0` in the existing config file.

## Local history formats

- Gemini CLI uses `~/.gemini/tmp/*/chats/session-*.json` or `.jsonl`. The reader handles
  [Gemini conversation records](https://github.com/google-gemini/gemini-cli/blob/main/packages/core/src/services/chatRecordingTypes.ts)
  and skips marked subagents. Set `gemini_tmp` to override the root.
- OpenCode uses `$XDG_DATA_HOME/opencode/opencode.db`, normally `~/.local/share/opencode/opencode.db`.
  Set `opencode_db` to override it. The reader skips child sessions and synthetic text.
- OpenClaw uses [per-agent storage](https://docs.openclaw.ai/reference/session-management-compaction/store)
  under `~/.openclaw/agents` or `$OPENCLAW_STATE_DIR/agents`. Set `openclaw_agents` to override it.
  The reader uses transcript events in `agent/openclaw-agent.sqlite` and falls back to
  `sessions/*.jsonl` when that database is absent. Compressed events need Python 3.14+
  with zstd support or the system `zstd` command. Cold archives are excluded.
  Check whose messages an account contains before selecting shared histories.

## Settings

All settings live in `~/.claude/agent-habits/config.json` (or `$HABITS_HOME/config.json`):

| key | default | |
|---|---|---|
| `name` | `"the developer"` | how habit lines and hooks refer to you |
| `sources` | `[]` | agents whose chats are read, `["claude-code", "codex"]`; empty means every one installed |
| `write_to` | `[]` | agents whose instruction file gets your habits: `"codex"`, `"gemini"`, `"opencode"` (setup fills this) |
| `model_cli` | `"auto"` | `"claude"` or `"codex"` for labelling; auto asks when both are installed |
| `codex_model` | `""` | model for `codex exec` (empty: Codex's default) |
| `source` | `"claude-code"` | `"t3"` reads a [T3 Code](https://github.com/pingdotgg/t3code) database instead |
| `learn_since` | `""` | the daily run labels nothing older than this; set when an agent reads your backlog |
| `auto_learn_hours` | `24` | start a background catch-up run at session start when the last run is older; `0` is off |
| `model` | `"sonnet"` | model alias for `claude -p` |
| `categories` | `{}` | your own kinds of ask: `{"name": "one-line definition"}` |
| `drop_categories` | `[]` | built-in kinds to switch off |

