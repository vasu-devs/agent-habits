"""The one place a model is called: labelling and wording go through `ask`, on whichever coding-agent CLI the
developer already has and is logged in to. Config "model_cli": "claude", "codex", or "auto" (prompt during setup).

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
CLIS = ("codex", "claude")
active = None  # GUI runs one analysis at a time, including worker threads


def available():
    return [c for c in CLIS if shutil.which(c)]


class ModelError(RuntimeError):
    """A printable diagnostic. Never include a command, prompt or raw model output."""


def _failure(which: str, r: subprocess.CompletedProcess) -> ModelError:
    text = (r.stdout + "\n" + r.stderr).lower()
    if any(s in text for s in ("weekly limit", "usage limit", "rate limit", "rate_limit", "quota",
                               "too many requests", "session limit", "out of extra usage")):
        reason = "usage or rate limit reached. Check your allowance before retrying."
    elif any(s in text for s in ("not logged in", "login required", "unauthorized", "authentication",
                                 "invalid api key", "please log in", "please run /login")):
        reason = "authentication failed. Check your login before retrying."
    elif r.returncode:
        reason = f"exited with status {r.returncode}. Check the CLI and your login."
    else:
        reason = "returned no usable structured result. Check the CLI and your login."
    return ModelError(f"{which}: {reason}")


def _run(cmd: list[str], timeout: int, **kwargs) -> subprocess.CompletedProcess:
    try:
        result = subprocess.run(cmd, cwd=WORKDIR, capture_output=True, text=True, errors="replace",
                                timeout=timeout, env={**os.environ, **QUIET_ENV}, **kwargs)
    except subprocess.TimeoutExpired:
        raise ModelError(f"{cmd[0]} timed out after {timeout}s.") from None
    except OSError as exc:
        raise ModelError(f"Could not start {cmd[0]} (OS error {exc.errno}).") from None
    if result.returncode:
        raise _failure(cmd[0], result)
    return result


def cli() -> str | None:
    """The model CLI to use, or None if none is installed."""
    want = active or config.load().get("model_cli", "auto")
    if want in CLIS:
        return want if shutil.which(want) else None
    found = available()
    return found[0] if len(found) == 1 and want == "auto" else None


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


def ask(prompt: str, system: str, schema: dict, timeout: int = 600) -> dict:
    """One structured call. Fail explicitly without echoing private records."""
    WORKDIR.mkdir(parents=True, exist_ok=True)
    which = cli()
    if which == "claude":
        r = _run(
            ["claude", "-p", prompt, "--model", config.load()["model"], "--output-format", "json",
             "--json-schema", json.dumps(schema), "--system-prompt", system, "--setting-sources", "",
             "--strict-mcp-config", "--tools", "", "--no-session-persistence"],
            timeout)
        try:
            response = json.loads(r.stdout)
            result = None if response.get("is_error") else response.get("structured_output")
        except (ValueError, AttributeError):
            result = None
    elif which == "codex":
        with tempfile.TemporaryDirectory(dir=WORKDIR) as tmp:
            schema_file, out_file = Path(tmp) / "schema.json", Path(tmp) / "out.json"
            schema_file.write_text(json.dumps(_strict(schema)))
            cmd = ["codex", "exec", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config",
                   "--sandbox", "read-only", "--output-schema", str(schema_file), "-o", str(out_file)]
            if config.load().get("codex_model"):
                cmd += ["-m", config.load()["codex_model"]]
            r = _run(cmd + ["-"], timeout, input=f"{system}\n\n---\n\n{prompt}")
            try:
                result = json.loads(out_file.read_text())
            except (OSError, ValueError):
                result = None
    else:
        raise ModelError("Choose an installed model with setup --model-cli codex or setup --model-cli claude.")
    if not isinstance(result, dict):
        raise _failure(which, r)
    return result
