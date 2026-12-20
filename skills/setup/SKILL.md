---
name: setup
description: First run of agent-habits. Reads the user's last month of supported local chats, finds the follow-ups they keep repeating, and lets them keep or dump each habit found. Use when the user runs /agent-habits:setup or asks to set up agent-habits.
---

# agent-habits setup

1. Tell the user in one or two lines what happens next: it reads their last 30 days of supported chats (Claude Code, Codex, Gemini CLI, OpenCode and OpenClaw) on
   this machine, sends short excerpts (their message and the end of the agent's reply before it) to the model
   through their own login, and takes a few minutes. Anything that looks like a key or password is left out first.

2. Ask which installed CLI to use for analysis and future learning (Codex or Claude). Wait for
   the choice before sending any excerpts. Set MODEL to the chosen lowercase executable name,
   either codex or claude, directly in the command below. Run this with the Bash tool, in the background, and wait for it to finish (it can take longer than ten minutes
   for a busy month). Progress comes first; the result is the last line of the output, one JSON object:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/bin/agent-habits" setup --model-cli MODEL --json --no-hooks
   ```

   The result looks like `{"habits": [{"id": "g.verify_live", "line": "...", "evidence": "asked in 9 threads: ..."}]}`.
   If it exits with an error, show the user the error line and stop.

3. If `habits` is empty, say that no follow-up came up often enough yet and it keeps watching. Skip to step 6.

4. Ask the user about every habit with AskUserQuestion, up to four questions per call, one question per habit:
   - header: the part of the id after the dot, cut to 12 characters
   - question: the habit's line, then its evidence on a new line
   - options: "Keep" (agents do this unasked from the next session) and "Dump" (never suggested again)
   Show the habit text exactly as given; don't reword it.

5. For each habit the user dumps, run `python3 "${CLAUDE_PLUGIN_ROOT}/bin/agent-habits" drop <id>`. If they type
   a rewording in "Other", run `python3 "${CLAUDE_PLUGIN_ROOT}/bin/agent-habits" reword <id> "<their line>"`.

6. Finish with three short lines: how many habits are live and that they start with the next session; that
   learning carries on in the background as they keep working, and a new habit is mentioned once when it is
   learned; and that `agent-habits list`, `why <id>` and `drop <id>` (run through the same python3 path) show,
   explain and remove habits.
