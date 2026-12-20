"""The one place a model is called: labelling and wording go through `ask`, on whichever coding-agent CLI the
developer already has and is logged in to. Config "model_cli": "claude", "codex", or "auto" (claude first).

Each call runs with no user settings, hooks, tools or saved session, so it never touches their projects and
never shows up later as a chat to learn from.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import config
from .store import HOME

WORKDIR = HOME / "run"  # an empty folder, so no project instructions are picked up
QUIET_ENV = {"AGENT_HABITS_LABELLING": "1"}  # our hooks stay silent inside these runs (plugin hooks load under -p)
CLIS = ("claude", "codex")


def cli() -> str | None:
    """The model CLI to use, or None if none is installed."""
    want = config.load().get("model_cli", "auto")
    if want in CLIS:
        return want if shutil.which(want) else None
    return next((c for c in CLIS if shutil.which(c)), None)


def _strict(schema: dict) -> dict:
    """OpenAI strict structured output: every object closed and fully required, no numeric bounds."""
    s = copy.deepcopy(schema)

    def walk(node):
        if isinstance(node, dict):
            if node.get("type") == "object":
                node["additionalProperties"] = False
                node["required"] = list(node.get("properties", {}))
            node.pop("minimum", None)
            node.pop("maximum", None)
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    walk(s)
    return s


def ask(prompt: str, system: str, schema: dict, timeout: int = 600) -> dict | None:
    """One structured call. Returns the parsed object, or None if the call failed."""
    WORKDIR.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, **QUIET_ENV}
    which = cli()
    if which == "claude":
        r = subprocess.run(
            ["claude", "-p", prompt, "--model", config.load()["model"], "--output-format", "json",
             "--json-schema", json.dumps(schema), "--system-prompt", system, "--setting-sources", "",
             "--strict-mcp-config", "--tools", "", "--no-session-persistence"],
            cwd=WORKDIR, capture_output=True, text=True, timeout=timeout, env=env)
        try:
            return json.loads(r.stdout)["structured_output"]
        except (ValueError, KeyError, TypeError):
            return None
    if which == "codex":
        with tempfile.TemporaryDirectory(dir=WORKDIR) as tmp:
            schema_file, out_file = Path(tmp) / "schema.json", Path(tmp) / "out.json"
            schema_file.write_text(json.dumps(_strict(schema)))
            cmd = ["codex", "exec", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config",
                   "--sandbox", "read-only", "--output-schema", str(schema_file), "-o", str(out_file)]
            if config.load().get("codex_model"):
                cmd += ["-m", config.load()["codex_model"]]
            subprocess.run(cmd + ["-"], input=f"{system}\n\n---\n\n{prompt}", cwd=WORKDIR, capture_output=True,
                           text=True, timeout=timeout, env=env)
            try:
                return json.loads(out_file.read_text())
            except (OSError, ValueError):
                return None
    return None
