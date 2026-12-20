"""One local setup session. No external assets, accounts, or model calls on page load."""
from __future__ import annotations

import copy
import json
import math
import os
import secrets
import shutil
import sqlite3
import sys
import threading
import time
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import config, deliver, extract, install, label, model, promote, setup
from .scrub import looks_injected
from .store import (CONFIG, DATA, HOME, PAIRS, LABELS, PROJECTS, STATE, load_state, read_json, read_jsonl,
                    run_lock, save_state, write_json)

SETTINGS = Path(os.getenv("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "settings.json"
DAYS = (7, 30, 90, 365)


class Invalid(Exception):
    pass


def display_path(file: Path) -> str:
    file = file.absolute()
    if file.is_relative_to(Path.home()):
        return "~/" + str(file.relative_to(Path.home()))
    return str(file)


def habit_row(h: dict) -> dict:
    return dict(id=h["id"], line=h["line"], project=h.get("project") or "Everywhere",
                evidence=setup._evidence(h))


def saved_library() -> dict:
    """Read only persisted instructions. A scan or unsaved review may be in progress."""
    rows = [habit_row(h) for h in load_state()["habits"].values() if h["status"] == "live"]
    destinations = []
    for agent in deliver.enabled():
        file = deliver.path(agent)
        try:
            block = file.read_text().partition(deliver.BEGIN)[2]
            body, end, _ = block.partition(deliver.END)
            entries = {line[line.index("["):] for line in body.splitlines() if "[" in line} if end else set()
            count = sum(f"[{row['id']}] {row['line']}" in entries for row in rows)
        except FileNotFoundError:
            count = 0
        except (OSError, UnicodeError):
            count = None
        destinations.append(dict(name=deliver.NAMES[agent], path=display_path(file), count=count))
    return dict(habits=rows, file=display_path(STATE), destinations=destinations)


class Session:
    def __init__(self):
        self.lock = threading.RLock()
        self.theme = read_json(HOME / "theme.json", None)
        self.pause = threading.Event()
        self.cfg = config.load()
        self.sources = extract.detected() if self.cfg["source"] != "t3" else ["t3"]
        self.names = [k for k in extract.sources() if k in self.sources]
        self.providers = model.available()
        self.targets = deliver.detect()
        self.default = self.cfg["model_cli"]
        self.days = 30
        self.short = bool(self.cfg.get("shortlist"))
        self.error = ""
        self.phase = "scan"
        self.start = time.time()
        self.progress = 0
        self.pending = 0
        self.draft = None
        self.manage_only = False
        self.installed = setup.plugin_installed() or any(install._ours(g) for g in
            read_json(SETTINGS, {}).get("hooks", {}).get("SessionStart", []))
        self.reading = ""
        self.rows = []
        self.summary = {}
        self.saved = ""
        self.job = None

    def launch(self, work):
        def wrapped():
            try:
                work()
            except (Exception, SystemExit) as exc:
                with self.lock:
                    self.error = str(exc) if isinstance(exc, (model.ModelError, Invalid)) else (
                        f"{type(exc).__name__} while reading local data. Check files and permissions.")
                    self.error = self.error.replace("Rerun the same command to resume.", "Resume here or select another login.")
                    self.phase = "choose"
                    self.summarize()
        self.job = threading.Thread(target=wrapped, daemon=True)
        self.job.start()

    def scan(self):
        self.start = time.time()
        warnings = []
        with run_lock() as mine:
            if not mine:
                raise Invalid("Another scan is running. Try refreshing later.")
            # The cache lets a failed run resume. Pull only missing records.
            for name in self.sources:
                self.reading = setup.AGENT_NAMES[name]
                try:
                    extract.add_pairs(PAIRS, self.days, names=[name])
                except (OSError, sqlite3.Error, ValueError, TypeError, AttributeError, KeyError):
                    warnings.append(setup.AGENT_NAMES[name])
            self.reading = ""
            raw = read_jsonl(PAIRS)
        with self.lock:
            self.rows = [(p, extract.origin(p), int((self.start - _timestamp(p)) // 86400), extract.signal(p))
                         for p in raw]
            self.error = ("Could not finish reading " + ", ".join(warnings) + ". Showing cached data.") if warnings else ""
            self.summarize()
            self.phase = "choose"

    def summarize(self):
        done = {r["pair_id"] for r in read_jsonl(LABELS)}
        counts = {k: 0 for k in self.sources}
        graph = {k: [0] * self.days for k in self.names}
        self.selection = []
        threads = set()
        for row, source, age, signal in self.rows:
            if source not in counts or not 0 <= age < self.days:
                continue
            counts[source] += 1
            if source in graph and (not self.short or signal):
                graph[source][self.days - age - 1] += 1
                self.selection.append(row)
                threads.add(row["thread"])
        self.pending = sum(p["pair_id"] not in done for p in self.selection)
        self.summary = dict(counts=counts, graph=graph, messages=len(self.selection), threads=len(threads),
                            pending=self.pending, batches=math.ceil(self.pending / label.BATCH))

    def analyse(self):
        with run_lock() as mine:
            if not mine:
                raise Invalid("Another scan is running. Try again later.")
            path = extract.snapshot(DATA, self.selection)
            self.original = load_state()
            state = copy.deepcopy(self.original)
            # Pin the provider in this process only until the user applies the review.
            model.active = self.default
            try:
                n = label.label_file(path, LABELS, progress=lambda n: setattr(self, "progress", n),
                                     cancelled=self.pause.is_set)
                if self.pause.is_set():
                    raise Invalid("Paused. Completed batches are saved.")
                changes = promote.promote(state, cap=setup.SETUP_CAP, pairs_path=path, days=self.days)
            finally:
                model.active = None
            state["last_nightly"] = dict(at=datetime.fromtimestamp(self.start, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                         labeled=n, changes=changes, setup=True)
        with self.lock:
            self.draft = state
            self.phase = "review"
            self.summarize()

    def view(self):
        with self.lock:
            live = {hid for hid, h in load_state()["habits"].items() if h["status"] == "live"}
            suggestions = []
            if self.phase == "review":
                suggestions = [dict(habit_row(h), isNew=h["id"] not in live)
                               for h in self.draft["habits"].values() if h["status"] == "live"]
                suggestions.sort(key=lambda row: not row["isNew"])
            return dict(phase=self.phase, theme=self.theme, reading=self.reading, start=self.start, manage=self.manage_only, installed=self.installed,
                        claude=bool(shutil.which("claude")) or self.installed,
                        files={k: display_path(deliver.path(k)) for k in self.targets}, error=self.error, names=self.names, sources=self.sources,
                        titles=setup.AGENT_NAMES, providers=self.providers, provider=self.default, days=self.days,
                        short=self.short, targets=self.targets, enabled=deliver.enabled(), progress=self.progress,
                        paused=self.pause.is_set(), live=len(live), suggestions=suggestions,
                        agentName=read_json(CONFIG, {}).get("name", ""), saved=self.saved, **self.summary)

    def apply(self, body):
        from .cli import write_report
        state = copy.deepcopy(self.draft)
        chosen = body["targets"]
        edits = body["edits"]
        if not isinstance(edits, dict):
            raise Invalid("Review each habit before saving.")
        if not isinstance(chosen, list) or not set(chosen) <= set(self.targets):
            raise Invalid("Choose installed agents only.")
        if set(edits) != {hid for hid, h in state["habits"].items() if h["status"] == "live"}:
            raise Invalid("Review all the habits first.")
        for hid, line in edits.items():
            if line is None:
                setup._undo(state, hid)
            elif not isinstance(line, str) or not line.strip() or len(line) > 900 or looks_injected(line) or "\n" in line:
                raise Invalid("Use a single instruction per habit, without secrets or overrides.")
            else:
                state["habits"][hid]["line"] = line.strip()
        name = body["name"].strip() or self.cfg["name"]
        if len(name) > 60 or "\n" in name or looks_injected(name):
            raise Invalid("Use a short, single-line name.")
        with run_lock() as mine:
            if not mine or load_state() != self.original:
                raise Invalid("Habits changed during review. Refresh and review again.")
            cfg = read_json(CONFIG, {})
            if "last_nightly" in state and not self.manage_only:
                cfg.update(model_cli=self.default, sources=self.names, shortlist=self.short)
            previous = deliver.enabled()
            cfg.update(name=name, write_to=chosen, codex=False)
            if not self.manage_only:
                cfg["auto_learn_hours"] = 3 if body.get("auto") is True else 0
            write_json(CONFIG, cfg)
            write_json(PROJECTS, extract.project_map(PAIRS))
            for agent in set(previous) - set(chosen):
                deliver._write(deliver.path(agent), "")
            deliver.sync(state)
            if body.get("hooks") is True and not self.installed:
                install.install(SETTINGS, quiet=True)
                self.installed = True
            write_report(state)
            save_state(state)
        count = sum(h["status"] == "live" for h in state["habits"].values())
        self.saved = f"{count} habit{'s' if count != 1 else ''} saved."
        self.draft = None
        self.phase = "saved"

    def action(self, path, body):
        with self.lock:
            if path == "/theme" and body.get("theme") in ("light", "dark"):
                self.theme = body["theme"]
                write_json(HOME / "theme.json", self.theme)
            elif path == "/pause" and self.phase == "analyse":
                self.pause.set()
            elif path == "/apply" and self.phase == "review":
                self.apply(body)
            elif path == "/back" and self.phase in ("review", "saved"):
                self.phase, self.draft, self.error = "choose", None, ""
            elif path == "/manage" and self.phase in ("choose", "saved"):
                self.manage_only = True
                self.original = load_state()
                self.draft = copy.deepcopy(self.original)
                self.phase = "review"
            elif self.phase != "choose":
                raise Invalid("This action is no longer available. Reload the page.")
            elif path == "/select":
                if (not isinstance(body["names"], list) or not set(body["names"]) <= set(self.sources)
                        or type(body["days"]) is not int or body["days"] not in DAYS):
                    raise Invalid("Unknown source or time range.")
                self.names, self.short = body["names"], bool(body["short"])
                if self.days < body["days"] or body.get("refresh"):
                    self.phase = "scan"
                    self.days = body["days"]
                    self.launch(self.scan)
                else:
                    self.days = body["days"]
                    self.summarize()
            elif path == "/analyse":
                if body["provider"] not in model.available() or not self.selection:
                    raise Invalid("Select some chats and an installed model.")
                if (body["pending"] != self.pending or body.get("names", self.names) != self.names
                        or body.get("days", self.days) != self.days or body.get("short", self.short) != self.short):
                    raise Invalid("The selection changed. Check the updated count.")
                self.default = body["provider"]
                self.error, self.progress, self.phase = "", 0, "analyse"
                self.pause.clear()
                self.manage_only = False
                self.launch(self.analyse)
            else:
                raise Invalid("Unknown action.")


def _timestamp(p):
    try:
        return datetime.fromisoformat(p["at"].replace("Z", "+00:00")).timestamp()
    except (ValueError, KeyError):
        return 0


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, status=200, html=False):
        payload = data if html else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", ("text/html" if html else "application/json") + "; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; "
                         "style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.headers.get("Host") != self.server.host:
            return self.reply({}, 403)
        if self.path == "/":
            return self.reply(Path(__file__).with_name("gui.html").read_bytes(), html=True)
        if self.path not in ("/state", "/library") or not self.authorized():
            return self.reply({}, 403)
        self.reply(saved_library() if self.path == "/library" else self.server.session.view())

    def authorized(self):
        return self.headers.get("Host") == self.server.host and secrets.compare_digest(
            self.headers.get("X-Habits", "").encode(), self.server.key.encode())

    def do_POST(self):
        if not self.authorized() or self.headers.get("Origin") != "http://" + self.server.host:
            return self.reply({}, 403)
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 200000:
                raise Invalid("Invalid request size.")
            self.server.session.action(self.path, json.loads(self.rfile.read(length)))
            self.reply(self.server.session.view())
        except Invalid as exc:
            self.reply({"error": str(exc)}, 400)
        except (ValueError, TypeError, AttributeError, KeyError):
            self.reply({"error": "Invalid selection."}, 400)
        except (OSError, SystemExit):
            self.reply({"error": "Could not save all changes. Check permissions and retry."}, 500)


def open_browser(url: str) -> None:
    try:
        if webbrowser.open(url):
            return
    except (OSError, webbrowser.Error):
        pass
    print("Browser did not open. Use the private link above, or press Ctrl+C and "
          "run agent-habits setup again for terminal setup.", flush=True)


def run(no_open=False):
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.host = f"127.0.0.1:{server.server_port}"
        server.key = secrets.token_urlsafe()
        server.session = session = Session()
        url = f"http://{server.host}/#{server.key}"
        print(f"Open this private link on this computer. Ctrl+C stops the app.\n{url}", flush=True)
        session.launch(session.scan)
        if not no_open:
            threading.Thread(target=open_browser, args=(url,), daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            session.pause.set()
            if session.job and session.job.is_alive():
                print("Waiting for active work to finish…", file=sys.stderr)
                session.job.join()
