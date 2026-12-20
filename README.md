# agent-habits

You finish a task with a coding agent, and then you type the same follow-up you typed yesterday:
"did you actually run it?", "show me a screenshot", "commit it", "keep going". agent-habits reads your
local chat histories, finds the follow-ups you keep repeating, and turns each one into a
line every new session starts with, in every agent you use. After that, the agent does it without being asked.

| agent | its chats are read | it gets your habits |
|---|---|---|
| Claude Code | yes | yes, through a session hook, plus the finish check |
| Codex | yes | yes, in `~/.codex/AGENTS.md` |
| Gemini CLI | JSON and JSONL | yes, in `~/.gemini/GEMINI.md` |
| OpenCode | SQLite | yes, in `~/.config/opencode/AGENTS.md` |
| OpenClaw | SQLite or legacy JSONL | yes, in the default `~/.openclaw/workspace/AGENTS.md` |

## Local app

The same package includes the terminal and browser interfaces. Run `agent-habits` or
`agent-habits setup` in a terminal. From a checkout, run `python3 bin/agent-habits`.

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

### Local history formats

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

## How it works

1. **Pairs.** For every message you typed, it records what the agent did since your previous message:
   files edited, commands run, the end of its reply. This uses the logs your agents already keep on your
   machine: `~/.claude/projects` (Claude Code) and `~/.codex/sessions` (Codex). Codex's headless runs and
   sub-agent sessions are skipped, since nobody typed them. Your first message in a session is a new task,
   so it never counts as a follow-up.
2. **Labels.** `claude -p` (or `codex exec`) reads the pairs in batches of 25. For each message it decides whether you
   asked for something the agent could have done unasked, and which kind (`verify_live`,
   `visual_proof`, `commit`, `keep_going`, `draft_reply` and about a dozen more). You can add your own
   kinds in `config.json`.
3. **Habits.** A kind of ask becomes a habit when you asked for it in at least 3 threads over at least 2
   days in the last 30. Two threads are enough if you had to correct the agent ("again", "I told you").
   A habit stays local to one project unless it shows up across projects. After setup, at most 2 new habits
   are added a day (setup itself shows everything it finds, for you to review). A habit stays until you drop it: if agents do it and you stop asking, that silence means it
   works.
   **Some things only need saying once.** The labeller also rates every message on its own:
   - Is it a standing rule ("always…", "never…", "from now on…", or an angry correction of something no
     careful agent should do), or just an order for this task?
   - How firmly was it said, from 0 to 3?
   - Is it sound, meaning a careful engineer would agree agents should do it by default?

   A rule said firmly (2 or more) and judged sound becomes a habit from that one message. The step that
   words the habit then checks it again: it turns down a rule the quotes show was really for one task
   ("ONE-OFF"), or one a live habit already covers ("SAME"); a rejection costs no slot. A thread's first
   message is read for rules too, never counted as a repeat ask. Rules that would let agents push, deploy,
   send, delete, skip a confirmation or open secrets are never learned. The notice tells you which habits
   came from a single message, with your words, so `drop` is an easy call.
4. **Delivery.**
   - A Claude Code `SessionStart` hook puts the live habits at the top of every session.
   - A `Stop` hook runs the finish check. It sends an agent back at most once per turn, and only when the
     turn changed files or made a commit.
   - Other agents get the same lines in a marked block of their own instructions file, which they read at
     every start. Setup offers each agent it finds; the rest of the file is left as it was.

Here is what a session starts with (example):

```
## Learned habits (from Sam's repeated asks in past threads)
Sam's current message and written rules come first.
Work this way, unasked:
- [g.keep_going] Keep going on safe, in-scope steps without stopping to ask for a go-ahead.
Before you hand finished work back, do these yourself, in this order and in the same turn:
1. [g.verify_live] Run it end to end with real data and confirm it works before calling it done.
2. [g.commit] Commit the finished work locally.
```

Outward actions (push, open a PR, deploy, send a message) are never learned. Those stay your call.

## Install

Use Python 3.10+ on a POSIX system and `claude` (Claude Code) or `codex` (Codex CLI), logged in.

```sh
agent-habits setup
# Or choose explicitly, even if both model CLIs are installed
agent-habits setup --model-cli codex --sources claude-code codex gemini opencode openclaw
```

For a local build, run `uv build` followed by
`uv tool install dist/agent_habits-0.4.0-py3-none-any.whl`. Interactive setup asks which CLI to use when
both are available. For `--yes` or `--json`, pass `--model-cli` explicitly if there is no saved choice
and both CLIs are installed. The choice also applies to subsequent background runs.

**Claude Code users can also take the plugin** (no settings file is touched):

```sh
claude plugin install agent-habits --marketplace vasu-devs/agent-habits
```

Then type `/agent-habits:setup` in a session. The plugin runs on the `python3` already on your machine.

### What terminal setup does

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

After that there is nothing to schedule if you use Claude Code. When you open a session and the last run is more than 3 hours old,
the session hook starts a catch-up run in the background, which reads only the chats that are new. A habit
learned this way is mentioned once, in the next session, and `agent-habits drop <id>` undoes it. To change
the interval, set `auto_learn_hours` in `config.json`; 0 turns it off. Without Claude Code, run
`agent-habits nightly` now and then (from cron, say); it reads only what is new.

### If setup stops

The first batch runs alone. A failed model call or an incomplete response stops the run with an
error before setup installs hooks or updates agent instructions. Check the selected CLI's login
and usage allowance, then run `agent-habits setup` again. Completed batches stay on disk.
Only messages without labels need labelling. Setup never switches providers in response to an error.

Version 0.3.0 could report success after every batch failed. If the log showed only
`0 labels`, the scan didn't establish whether you have habits. The count in that version's
`state.json` could include failed messages. If you need to pause background retries before
running setup again, set `auto_learn_hours` to `0` in the existing config file.

### Options
- `agent-habits install --timer` adds an hourly systemd user timer (Linux), if you would rather learn on a
  clock than at session start.
- `agent-habits uninstall` removes the hooks, the blocks in other agents' files and the timer files. Your data stays in
  `~/.claude/agent-habits` until you delete it. For the plugin, use `claude plugin uninstall agent-habits`.

## Commands

| command | what it does |
|---|---|
| `setup` | the first run: read the last month, review each habit, switch the hooks on |
| `list` | every habit and its status |
| `why <id>` | the evidence: how many threads, and quotes |
| `drop <id>` | remove a habit for good (it never comes back) |
| `reword <id> "<line>"` | change what agents are told for one habit |
| `report` | repeat asks per 100 messages, by week, in `report.md` |
| `replay [--days 30]` | rerun the promotion rules day by day on your history, with no model calls; use it to check a rule change |
| `inject`, `stop` | the hooks themselves (Claude Code calls these) |

To reword a habit, run `agent-habits reword <id> "<new line>"`.

To switch habits off in one folder or on one branch (for a before/after comparison), add the folder,
or `branch:<name>`, as a line in `~/.claude/agent-habits/off-paths.txt`.

## Privacy

- **Chat excerpts go to the selected provider.** Labelling uses your `claude` or `codex` login.
  The model receives activity flags. A wording call can include previously labelled quotes, rules and live instructions.
  Each excerpt includes your message (up to 700 characters) and the end of the agent's reply
  before it. Before anything is stored or sent:
  - a pair is dropped if either side looks like it holds a key, token or password;
  - emails and long hex strings are masked.
- **Everything else stays local.** The data lives in `~/.claude/agent-habits` and the files are private
  to your user.
- **Habit lines are screened.** A line is checked for prompt-injection phrases before it reaches an
  agent, since quoted text can be someone else's.
- **The hooks read very little.** The session hook reads only small state files. The finish check reads
  the current session's transcript to see what this turn did, and sends nothing anywhere.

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
| `auto_learn_hours` | `3` | start a background catch-up run at session start when the last run is older; `0` is off |
| `model` | `"sonnet"` | model alias for `claude -p` |
| `categories` | `{}` | your own kinds of ask: `{"name": "one-line definition"}` |
| `drop_categories` | `[]` | built-in kinds to switch off |

## What it does not claim

- **The ask counts don't prove it works.** The weekly count of repeat asks (`report`) is how you can tell
  if it helps, but your work changes week to week. A falling count is a hint, not proof.
- **Agents can ignore the finish check.** When it sends one back, the agent sometimes only lists what it
  did instead of doing the missing step. Each time the check fires, a row goes into `data/stops.jsonl`,
  so you can see how often it helped.
- **The finish check is Claude Code only for now.** Other agents get the habits, including the finish steps
  as a written list, but nothing sends them back at the end of a turn.
- **Saved and delivered counts may differ.** Sessions receive up to 12 global habits and 10 per project.

## Tests

```sh
python -m unittest discover -s tests
```

The tests use synthetic data and scratch folders. They never touch `~/.claude` or make model calls.

## License

Apache-2.0
