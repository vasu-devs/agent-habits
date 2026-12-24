"""Deterministic features of what an agent did in one run (no model): files it changed, commands it ran,
tools it used, and whether its last reply claimed the work was done. Shared by every source."""
from __future__ import annotations

import re

UI_EXT = re.compile(r"\.(tsx|jsx|css|scss|html|qml|svelte|vue)$", re.I)
CODE_EXT = re.compile(r"\.(py|ts|js|mjs|cjs|rs|go|java|kt|swift|lua|sh|sql|c|cpp|h|rb|php|dart)$", re.I)
DOC_EXT = re.compile(r"\.(md|mdx|txt)$", re.I)
TEST_CMD = re.compile(r"\b(vitest|pytest|jest|playwright test|cargo test|go test|npm (run )?test|pnpm (run )?test|bun test)\b")
VISUAL_TOOLS = re.compile(r"html_render|html_preview|preview_snapshot|take_screenshot|device_screenshot|view_image|screenshot", re.I)
SCREENSHOT_CMD = re.compile(r"\b(grim|scrot|screenshot|import -window|playwright.*screenshot)\b", re.I)
DONE_WORDS = re.compile(r"\b(done|finished|fixed|ready|shipped|deployed|merged|complete[d]?|works now|all set)\b", re.I)
PASTE_BLOCK = re.compile(r"<pasted_content[^>]*>.*?</pasted_content[^>]*>"
                         r"|(?:\[Terminal:[^\]\n]*\]\s*)?<t3_context[^>]*>.*?</t3_context>", re.S)


def own_words(text: str) -> str:
    """The developer's own words: pasted blocks and attached terminal context are replaced by a marker."""
    return PASTE_BLOCK.sub("[pasted text]", text).strip()


def empty() -> dict:
    return {"changed_ui": False, "changed_code": False, "wrote_docs": False, "ran_tests": False,
            "showed_visual": False, "committed": False, "pushed": False, "opened_pr": False,
            "deployed": False, "files_changed": 0, "commands": 0, "tools": []}


def changed(f: dict, path: str) -> None:
    f["files_changed"] += 1
    f["changed_ui"] |= bool(UI_EXT.search(path))
    f["changed_code"] |= bool(CODE_EXT.search(path))
    f["wrote_docs"] |= bool(DOC_EXT.search(path))


def command(f: dict, cmd: str) -> None:
    f["commands"] += 1
    f["ran_tests"] |= bool(TEST_CMD.search(cmd))
    f["committed"] |= "git commit" in cmd
    f["pushed"] |= "git push" in cmd
    f["opened_pr"] |= "gh pr create" in cmd
    f["deployed"] |= bool(re.search(r"\b(vercel|netlify|fly|wrangler)\b.*\bdeploy\b|vercel\b.*--prod", cmd))
    f["showed_visual"] |= bool(SCREENSHOT_CMD.search(cmd))


def finish(f: dict, tools: set, last_text: str) -> dict:
    f["tools"] = sorted(t for t in tools if t)[:15]
    f["claimed_done"] = bool(DONE_WORDS.search(last_text[-600:]))
    f["reply_chars"] = len(last_text)
    return f
