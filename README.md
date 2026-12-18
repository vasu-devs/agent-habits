# agent-habits

You finish a task with a coding agent, and then you type the same follow-up you typed yesterday:
"did you actually run it?", "show me a screenshot", "commit it", "keep going". agent-habits reads your
past Claude Code sessions, finds the follow-ups you keep repeating, and turns each one into a line every
new session starts with. After that, the agent does it without being asked.

It also adds a finish check. When an agent that changed files tries to end its turn, the check sends it
back once with your finish steps in order (test, show, commit and so on).

## How it works

1. **Pairs.** For every message you typed, it records what the agent did since your previous message:
   files edited, commands run, the end of its reply. This uses your local transcripts in
   `~/.claude/projects`. Your first message in a session is a new task, so it never counts as a
   follow-up.
2. **Labels.** `claude -p` reads the pairs in batches of 25. For each message it decides whether you
   asked for something the agent could have done unasked, and which kind (`verify_live`,
   `visual_proof`, `commit`, `keep_going`, `draft_reply` and about a dozen more). You can add your own
   kinds in `config.json`.
3. **Habits.** A kind of ask becomes a habit when you asked for it in at least 3 threads over at least 2
   days in the last 30. Two threads are enough if you had to correct the agent ("again", "I told you").
   A habit stays local to one project unless it shows up across projects. At most 2 new habits are added
   a day. A habit stays until you drop it: if agents do it and you stop asking, that silence means it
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
   - Codex can get the same lines in a marked block of `~/.codex/AGENTS.md`. This is opt-in.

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

You need Python 3.10+, git, and the `claude` CLI, logged in. It is used for labelling.

```sh
pipx install git+https://github.com/vasu-devs/agent-habits   # or, from a clone: pip install .
agent-habits install            # adds the two hooks; backs up ~/.claude/settings.json first
agent-habits nightly --days 30  # reads your last month of sessions, labels them, promotes habits
agent-habits list
```

Then set your name in `~/.claude/agent-habits/config.json` (`"name": "Sam"`). Habit lines and hook text
use it; until then they say "the developer".

To keep learning, run `agent-habits nightly` on a schedule. It only reads what is new since the last run.
`agent-habits install --timer` writes an hourly systemd user timer (Linux). On macOS, use cron or
launchd.

Options:
- `agent-habits install --codex` also writes the habits into `~/.codex/AGENTS.md`.
- `agent-habits uninstall` removes the hooks, the Codex block and the timer files. Your data stays in
  `~/.claude/agent-habits` until you delete it.

## Commands

| command | what it does |
|---|---|
| `list` | every habit and its status |
| `why <id>` | the evidence: how many threads, and quotes |
| `drop <id>` | remove a habit for good (it never comes back) |
| `report` | repeat asks per 100 messages, by week, in `report.md` |
| `replay [--days 30]` | rerun the promotion rules day by day on your history, with no model calls; use it to check a rule change |
| `inject`, `stop` | the hooks themselves (Claude Code calls these) |

To reword a habit, change its `line` in `state.json`.

To switch habits off in one folder or on one branch (for a before/after comparison), add the folder,
or `branch:<name>`, as a line in `~/.claude/agent-habits/off-paths.txt`.

## Privacy

- **Chat excerpts go to Claude.** Labelling sends short excerpts to Anthropic through your own `claude`
  CLI and account. Each excerpt is your message (up to 700 characters) and the end of the agent's reply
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
| `source` | `"claude-code"` | `"t3"` reads a [T3 Code](https://github.com/pingdotgg/t3code) database instead |
| `model` | `"sonnet"` | model alias for `claude -p` |
| `categories` | `{}` | your own kinds of ask: `{"name": "one-line definition"}` |
| `drop_categories` | `[]` | built-in kinds to switch off |
| `codex` | `false` | keep the `~/.codex/AGENTS.md` block in sync |

## What it does not claim

- **The ask counts don't prove it works.** The weekly count of repeat asks (`report`) is how you can tell
  if it helps, but your work changes week to week. A falling count is a hint, not proof.
- **Agents can ignore the finish check.** When it sends one back, the agent sometimes only lists what it
  did instead of doing the missing step. Each time the check fires, a row goes into `data/stops.jsonl`,
  so you can see how often it helped.
- **Codex has no finish check yet.** Codex only gets the `AGENTS.md` block.

## Tests

```sh
python -m unittest discover -s tests
```

The tests use synthetic data and scratch folders. They never touch `~/.claude` or make model calls.

## License

Apache-2.0
