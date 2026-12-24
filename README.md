# Agent Habits

You finish a task with a coding agent, and then you type what you typed yesterday: "did you actually test
it?", "show me", "keep going", "commit it".

Agent Habits is a skill that reads your past chats, finds the things you keep asking for, and has every agent
do them **without being asked**.

## Start

```sh
npx skills add vasu-devs/agent-habits -g
```

Then type `/habits` in Claude Code, or `$habits` in Codex. In any other agent, say "learn my habits".

That's all of it. There's no account, no server and nothing else to install (it needs Python 3.9+, which macOS
developer tools and Linux already have). On Windows, use WSL.

<details><summary>Or as a Claude Code plugin</summary>

```sh
claude plugin marketplace add vasu-devs/agent-habits
claude plugin install agent-habits@agent-habits
```

Then type `/agent-habits:habits`.
</details>

## What happens

1. **It counts your chats** on your machine and tells you how many it would read. It asks before reading any.
2. **Your agent reads them**, a page at a time, right in the chat, and notes the follow-ups you had to ask for.
3. **A script does the counting.** An ask becomes a habit when it came up in several threads on different days,
   or when you said it once as a firm rule ("never make things up").
4. **You choose.** Each habit comes with your own words as evidence. Keep it, reword it or drop it.
5. **Every agent gets them** from its next session, and once a day it learns from your new chats.

Here is what a session starts with:

```
Work this way, unasked:
- Keep going on safe, in-scope next steps without stopping to ask, until the work is done.
- Start with the simplest solution that works, and do not over-engineer.
Before you hand finished work back, do these yourself, in this order:
1. Test the work end to end with real data before calling it done.
2. Show the real result with a screenshot or in the browser.
```

Some habits apply everywhere, and some only in the project where you kept asking.

## Afterwards, just ask

- "What have you learned about me?"
- "Why do you do that?"
- "Forget that one."
- "Only do that in this project."
- "Stop the daily run." or "Turn it all off."

## Which agents

| Agent | Its chats are read | How it gets your habits |
|---|---|---|
| Claude Code | yes | a session hook, plus a check before it hands back unfinished work |
| Codex | yes | a marked block in `~/.codex/AGENTS.md` |
| Gemini CLI | yes | a marked block in `~/.gemini/GEMINI.md` |
| OpenCode | yes | a marked block in `~/.config/opencode/AGENTS.md` |
| OpenClaw | yes | a marked block in `~/.openclaw/workspace/AGENTS.md` |

The rest of each file is left alone, and "turn it all off" takes the blocks and hooks out again.

The daily run needs the `claude` or `codex` command, logged in, because something has to do the reading while
you're away. It uses one small call for every 25 new messages, and none on a day with nothing new. It adds at most
two habits a day, and your next Claude Code session mentions them once.

## Privacy

- Everything is stored on your machine, in `~/.claude/agent-habits`, readable only by you.
- Short excerpts (your message, and the end of the reply before it) go to the model you're already using. If
  you include chats from another agent, those excerpts go to this one's provider too.
- A message that looks like it holds a key, token or password is dropped before anything reads it. Emails are
  masked.
- Pushing, opening a PR, deploying, sending and deleting are never learned as habits. Those stay your call.

## What it doesn't promise

- Agents can still ignore an instruction. On Claude Code, the check at the end of a turn catches some of that.
- Fewer repeat asks is a good sign, not proof: your work changes from week to week too.
- Gemini CLI and OpenClaw chats have been tested only on sample files, not on a real long-term history.

## More

- [The browser app, terminal setup and settings](docs/app.md)
- Tests: `tests/run.sh`. They use made-up chats in scratch folders and never call a model.

Apache-2.0
