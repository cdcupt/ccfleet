"""Two-CLI native Antigravity terminal over a paired private Mac slot.

The client Mac runs the stock interactive ``agy`` in the user's project and serves its
model endpoint from a loopback adapter. The adapter forwards each turn to the paired
private Mac slot, whose stock headless ``agy`` runs under the owner's Google sign-in and
calls the client's tools through MCP. The client executes every file or shell operation
under its own native review, so the slot never needs a copy of the project.

Protocol (4-byte big-endian length + JSON over the paired SSH transport):

    slot   -> client  {"ready": "ccfleet-native-v1", "modelSelection": true?}
    client -> slot    {"listModels": true} -> {"models": [id, ...]} (standalone query)
    client -> slot    {"hello": {"v": 1, "root": ..., "tools": {...}}}
    client -> slot    {"turn": T, "prompt": text, "model": id?}
    slot   -> client  {"turn": T, "call": C, "name": tool, "args": {...}}
    client -> slot    {"turn": T, "call": C, "result": {...}}
    client -> slot    {"turn": T, "call": C, "error": text}
    client -> slot    {"turn": T, "cancel": C}
    slot   -> client  {"turn": T, "answer": text, "model": id?} | {"turn": T, "failed": text}
    slot   -> client  {"fatal": text}
    client -> slot    {"bye": true}

One turn holds at most one outstanding call. An explicit local denial, a cancellation or
a lost client releases the held MCP call with an error so the remote conversation stays
synchronized. A dispatched operation with no confirmed outcome is reported as unknown and
is never replayed.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import hmac
import json
import os
import queue
import re
import secrets
import select
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional

LIMIT = 4 * 1024 * 1024
CLIENT_TOOLS = ("read_file", "write_file", "edit_file", "run_command")
SERVER = "client"
AGENT = "ccfleet-native"
AUX_TEXT = "CCFleet native session"
# The interactive CLI asks for ``?alt=sse``; the desktop app omits the query.
ROUTE = re.compile(r"/v1beta/models/([A-Za-z0-9._-]+):streamGenerateContent(?:\?alt=sse)?")
TURN_WAIT = 3600.0
DRAIN_WAIT = 300.0
TURN_LIMIT = "3600s"
DENIAL_POLL = 1.0
DENIAL_GRACE = 10.0
DENIAL = re.compile(r"denied permission|permission check failed", re.IGNORECASE)
TRANSCRIPT_LIMIT = 8 * 1024 * 1024
REPLAY_LIMIT = 8
REPLAY_AGE = 300.0
MAX_REMOTE_TOOLS = 8
# Keep only digests. At capacity, a tool result needs its explicit call ID.
MAX_CALL_SCOPES = 65536
CONVERSATION = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}")
BENIGN_TOOLS = frozenset(
    {"send_message", "list_resources", "read_resource", "manage_task", "finish"}
)
# Google's Antigravity desktop app speaks the same genai dialect through its own
# gateway variables, so one adapter serves both clients.
DESKTOP_APP = "/Applications/Antigravity.app"
DESKTOP_IDENTITY = (
    '=anchor apple generic and identifier "com.google.antigravity" and '
    'certificate leaf[subject.OU] = "EQHXZ8M8AV"'
)
LEGACY_DESKTOP_MODEL = "gemini-3.8-flash"
CATALOG_TIMEOUT = 30
# One slot conversation at a time: switching chats waits this long for the
# previous chat's turn before the waiting request is refused.
SWITCH_WAIT = 600.0
# The slot allows three seconds for a worker to exit after its transport closes,
# so a replacement connection may be refused for that long.
RECONNECT_WAIT = 3.5
# A paired slot answers with its ready frame at once; a silent relay must not be
# able to block a connection forever.
HANDSHAKE_WAIT = 10.0
# How long a closing session waits for a stalled writer before the transport is
# terminated underneath it.
CLOSE_WAIT = 1.0


class ModelUnavailable(ValueError):
    """The local picker includes a choice the paired account cannot serve."""


class BusySlot(ValueError):
    """The paired Mac already has an active native conversation."""


def require(condition: Any, message: str) -> None:
    if not condition:
        raise ValueError(message)


def authorized(headers: Any, key: str) -> bool:
    """The interactive CLI sends ``X-Goog-Api-Key``; the desktop app sends a bearer token."""
    keys = headers.get_all("X-Goog-Api-Key", [])
    bearers = headers.get_all("Authorization", [])
    if keys:
        return not bearers and len(keys) == 1 and hmac.compare_digest(keys[0], key)
    if len(bearers) != 1 or not bearers[0].startswith("Bearer "):
        return False
    return hmac.compare_digest(bearers[0][len("Bearer "):], key)


def diagnostic_path() -> Optional[Path]:
    """Where ``CCFLEET_NATIVE_DEBUG`` sends diagnostics, or None when disabled."""
    value = os.environ.get("CCFLEET_NATIVE_DEBUG", "")
    if not value:
        return None
    if value == "1":
        return Path(tempfile.gettempdir()) / "ccfleet-native-debug.log"
    return Path(value)


def diagnostic(message: str) -> None:
    """Record a diagnostic off the terminal.

    The watchdog counts down in real time, so a diagnostic must never wait on a
    terminal whose reader has stopped draining it.
    """
    target = diagnostic_path()
    if target is None:
        return
    with contextlib.suppress(OSError):
        with target.open("a", encoding="utf-8") as handle:
            handle.write(f"{time.time():.3f} {message}\n")


def frame(out: Any, data: dict) -> None:
    raw = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
    require(0 < len(raw) <= LIMIT, "frame too large")
    out.write(len(raw).to_bytes(4, "big") + raw)
    out.flush()


def receive(inp: Any) -> dict:
    header = inp.read(4)
    if len(header) != 4:
        raise EOFError("slot connection closed")
    size = int.from_bytes(header, "big")
    require(0 < size <= LIMIT, "invalid frame size")
    raw = inp.read(size)
    if len(raw) != size:
        raise EOFError("incomplete slot frame")
    data = json.loads(raw)
    require(isinstance(data, dict), "invalid frame")
    return data


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    os.chmod(path, 0o600)


def declarations(body: dict) -> dict:
    return {d["name"]: d for t in body.get("tools", []) for d in t.get("functionDeclarations", [])}


def history_digest(contents: list) -> str:
    raw = json.dumps(contents, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def continues(pending: dict, outcome: dict, contents: list) -> bool:
    """Bind an id-less desktop result to the exact request and tool invocation."""
    if "id" in outcome:
        return (outcome["id"] == pending["call"]
                and outcome.get("name", pending["name"]) == pending["name"])
    if outcome.get("name") != pending["name"] or len(contents) < 2:
        return False
    previous = contents[-2]
    calls = [p["functionCall"] for p in previous.get("parts", []) if "functionCall" in p]
    if previous.get("role") != "model" or len(calls) != 1 or not isinstance(calls[0], dict):
        return False
    call = calls[0]
    # A reused scope does not by itself refuse the result: the desktop app never
    # echoes a call id, so refusing would strand the turn until the watchdog. The
    # name, argument and history checks below still reject a stale or foreign one.
    return (
        call.get("id", pending["call"]) == pending["call"]
        and call.get("name") == pending["name"]
        and call.get("args") == pending["args"]
        and history_digest(contents[:-2]) == pending.get("history")
    )


def entry_time(entry: dict) -> float:
    """Transcript timestamps are UTC; entries without one never match a denial."""
    try:
        return datetime.strptime(
            str(entry.get("created_at", "")), "%Y-%m-%dT%H:%M:%SZ"
        ).replace(tzinfo=timezone.utc).timestamp()
    except (TypeError, ValueError):
        return 0.0


def is_continuation(body: dict) -> bool:
    """The request continues a function call instead of carrying a new user prompt."""
    contents = body.get("contents") or []
    parts_ = (contents[-1].get("parts") or []) if contents else []
    return bool(parts_) and all("functionResponse" in p for p in parts_)


def latest_user_text(body: dict) -> str:
    for content in reversed(body.get("contents", [])):
        if content.get("role") == "user":
            parts = content.get("parts", [])
            if any("inlineData" in p or "fileData" in p for p in parts):
                raise ValueError("this slot session accepts text and local file tools only")
            return "\n".join(p["text"] for p in parts if isinstance(p.get("text"), str)).strip()
    return ""


def desktop_title(body: dict) -> str:
    """Make the app's sidebar title locally, without recording the prompt."""
    line = next((s.strip() for s in latest_user_text(body).splitlines() if s.strip()), "")
    # Omit addresses, path-like strings, long identifiers and credential assignments.
    if re.search(r"(?i)\b(password|passphrase|secret|token|api[ _-]?key)\s*[:=]", line):
        return "New chat"
    words = []
    for word in line.split():
        word = word.strip("`*_#[]()<>")
        if (not word or any(mark in word for mark in ("/", "@", "\\", "="))
                or re.search(r"\d{6}|[A-Za-z0-9_-]{24,}|(?i:sk-|ghp_|github_pat_|AIza)", word)):
            continue
        words.append(word)
    text = " ".join(words).rstrip(".,!?;:，。！？；：")
    if not text:
        return "New chat"
    width = cut = 0
    for index, char in enumerate(text):
        if unicodedata.combining(char):
            increment = 0
        else:
            increment = 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
        width += increment
        if width <= 31:
            cut = index + 1
        if width > 32:
            prefix = text[:cut]
            if text[cut].isascii() and text[cut].isalnum() and " " in prefix:
                prefix = prefix.rsplit(" ", 1)[0]
            return prefix.rstrip() + "…"
    return text


SCHEMA_TYPES = {
    "STRING": "string",
    "NUMBER": "number",
    "INTEGER": "integer",
    "BOOLEAN": "boolean",
    "ARRAY": "array",
    "OBJECT": "object",
    "NULL": "null",
}


def json_schema(schema: Any) -> Any:
    """The desktop app declares GenAI schemas with uppercase types; MCP needs JSON Schema."""
    if not isinstance(schema, dict):
        return schema
    converted = {}
    for key, value in schema.items():
        if key == "type" and isinstance(value, str):
            converted[key] = SCHEMA_TYPES.get(value.upper(), value)
        elif key == "properties" and isinstance(value, dict):
            converted[key] = {name: json_schema(item) for name, item in value.items()}
        elif key == "items":
            converted[key] = json_schema(value)
        elif key in ("anyOf", "oneOf", "allOf") and isinstance(value, list):
            converted[key] = [json_schema(item) for item in value]
        else:
            converted[key] = value
    return converted


def select_tools(decls: dict) -> dict:
    """The client tools this session exposes to the remote agent."""
    tools = {}
    for name, decl in decls.items():
        if name not in CLIENT_TOOLS:
            continue
        schema = decl.get("parametersJsonSchema") or decl.get("parameters")
        if not isinstance(schema, dict):
            continue
        tools[name] = {
            "description": decl.get("description", ""),
            "parametersJsonSchema": json_schema(schema),
        }
    return tools


def mcp_schema(schema: dict) -> dict:
    """agy wraps every MCP tool with a toolSummary field; strip it for the remote."""
    cleaned = json.loads(json.dumps(schema))
    properties = cleaned.get("properties")
    if isinstance(properties, dict):
        properties.pop("toolSummary", None)
    if isinstance(cleaned.get("required"), list):
        cleaned["required"] = [k for k in cleaned["required"] if k != "toolSummary"]
    return cleaned


def complete_args(name: str, spec: dict, args: dict) -> dict:
    """Fill the review fields the slot's model cannot know, exactly as the local CLI expects.

    The client's agy requires toolSummary (and a wait hint for commands) while the
    remote only ever sees the same schema without those wrapper fields.
    """
    schema = spec.get("parametersJsonSchema") or {}
    required = schema.get("required") or []
    completed = dict(args)
    if "toolSummary" in required and "toolSummary" not in completed:
        hint = (
            completed.get("CommandLine") or completed.get("Path") or completed.get("Target") or ""
        )
        label = name.replace("_", " ").title()
        completed["toolSummary"] = f"{label}: {hint}".strip()[:90] or label
    if "WaitMsBeforeAsync" in required and "WaitMsBeforeAsync" not in completed:
        completed["WaitMsBeforeAsync"] = 5000
    return completed


def sse(part: dict) -> tuple:
    reply = {
        "candidates": [
            {"index": 0, "finishReason": "STOP", "content": {"role": "model", "parts": [part]}}
        ]
    }
    return "text/event-stream", ("data: " + json.dumps(reply) + "\n\n").encode()


def slot_model_label(model: Any) -> str:
    if not isinstance(model, str) or not MODEL_ID.fullmatch(model):
        return "Paired slot · model not reported"
    if model.startswith("gemini-"):
        parts = model.split("-")
        effort = parts.pop() if parts[-1] in ("low", "medium", "high", "xhigh", "max") else None
        model = " ".join(part.capitalize() for part in parts)
        if effort:
            model += " · " + effort
    return "Last slot reply · " + model


@contextlib.contextmanager
def endpoint(dispatch: Any):
    key = secrets.token_hex(32)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            pass

        def do_POST(self) -> None:
            try:
                port = self.server.server_port
                require(self.headers.get_all("Host") == [f"127.0.0.1:{port}"], "invalid host")
                require(
                    not self.headers.get("Origin") and not self.headers.get("Transfer-Encoding"),
                    "invalid request",
                )
                require(authorized(self.headers, key), "invalid credential")
                sizes = self.headers.get_all("Content-Length", [])
                require(
                    len(sizes) == 1 and sizes[0].isdigit() and 0 < int(sizes[0]) <= LIMIT,
                    "invalid length",
                )
                self.connection.settimeout(10)
                body = json.loads(self.rfile.read(int(sizes[0])))
                require(isinstance(body, dict), "invalid request")
                mime, payload = dispatch(self.path, body)
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            except ModelUnavailable as exc:
                # Return a GenAI error so the stock picker can be used to recover.
                error = json.dumps({"error": {"code": 400, "message": str(exc),
                                              "status": "INVALID_ARGUMENT"}}).encode()
                with contextlib.suppress(OSError):
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(error)))
                    self.end_headers()
                    self.wfile.write(error)
            except BusySlot:
                with contextlib.suppress(OSError):
                    self.send_error(409, "The paired Mac is busy. Finish its active conversation.")
            except (ValueError, OSError, KeyError, TypeError, AttributeError, RuntimeError,
                    EOFError, queue.Empty) as exc:
                if diagnostic_path() is not None:
                    print(f"native terminal request failed: {exc}", file=sys.stderr, flush=True)
                with contextlib.suppress(OSError):
                    self.send_error(400, "The native terminal request could not complete.")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", key
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)


@contextlib.contextmanager
def child(args: Any, **options: Any):
    proc = subprocess.Popen(args, **options)
    try:
        yield proc
    finally:
        grouped = options.get("start_new_session", False)
        if proc.poll() is None:
            if grouped:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGTERM)
            else:
                proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                if grouped:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(proc.pid, signal.SIGKILL)
                else:
                    proc.kill()
        proc.wait()
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                with contextlib.suppress(OSError):
                    stream.close()


def native_profile() -> Path:
    override = os.environ.get("CCFLEET_NATIVE_HOME")
    if override:
        return Path(override)
    return Path.home() / ".config" / "ccfleet" / "native-terminal"


def client_environment(profile: Path, scratch: Path, url: str, key: str) -> dict:
    env = dict(os.environ)
    for name in (
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "GOOGLE_GEMINI_BASE_URL",
        "AGY_ADC_AUTH",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "GOOGLE_GENAI_USE_VERTEXAI",
        "GOOGLE_CLOUD_PROJECT",
        "GOOGLE_CLOUD_REGION",
    ):
        env.pop(name, None)
    env.update(
        {
            "HOME": str(profile),
            "TMPDIR": str(scratch),
            "GEMINI_API_KEY": key,
            "GOOGLE_GEMINI_BASE_URL": url,
            "NO_PROXY": "localhost,127.0.0.1",
            "no_proxy": "localhost,127.0.0.1",
            "AGY_CLI_DISABLE_AUTO_UPDATE": "true",
        }
    )
    env.setdefault("LANG", "en_US.UTF-8")
    env.setdefault("TERM", "xterm-256color")
    return env


class Session:
    """Loopback model endpoint for the client's agy; one paired slot session."""

    def __init__(self, relay: Any, project: Path, profile: Path, *, pump: bool = True,
                 call_scopes: Optional[set] = None) -> None:
        self.relay = relay
        self.model_status: Optional[Path] = None
        self.models: tuple = ()
        self.project = project
        self.profile = profile
        self.send_lock = threading.Lock()
        self.main_lock = threading.Lock()
        self.state_lock = threading.Lock()
        self.events: queue.Queue = queue.Queue()
        self.closed = threading.Event()
        self.failure = ""
        self.current_turn: Optional[str] = None
        self.turn_open: Optional[str] = None
        self.pending: Optional[dict] = None
        self.denial: Optional[dict] = None
        self.declared: dict = {}
        self.hello_sent = False
        self.replays: dict = {}
        self.call_scopes = call_scopes
        self.replay_order: list = []
        self._started = False
        if pump:
            self.start()

    # --- transport -------------------------------------------------------
    def start(self) -> None:
        if self._started:
            return
        self._started = True
        threading.Thread(target=self._pump, daemon=True).start()
        threading.Thread(target=self._monitor, daemon=True).start()

    def feed(self, event: dict) -> None:
        self.events.put(event)

    def send(self, message: dict) -> None:
        with self.send_lock:
            frame(self.relay.stdin, message)

    def close(self) -> None:
        """Close the session without waiting on a transport whose write is stalled.

        A relay that stops reading leaves a writer holding ``send_lock``; the
        goodbye is therefore attempted only briefly, so teardown can still reach
        the process itself.
        """
        if self.send_lock.acquire(timeout=CLOSE_WAIT):
            try:
                with contextlib.suppress(OSError, ValueError, EOFError):
                    frame(self.relay.stdin, {"bye": True})
            finally:
                self.send_lock.release()
        with contextlib.suppress(OSError):
            self.relay.stdin.close()
        self.closed.set()

    def _pump(self) -> None:
        try:
            while True:
                event = receive(self.relay.stdout)
                if "fatal" in event:
                    with self.state_lock:
                        self.failure = str(event["fatal"])
                    self.closed.set()
                    return
                self.events.put(event)
        except (EOFError, OSError, ValueError) as exc:
            with self.state_lock:
                self.failure = self.failure or str(exc) or "the slot connection closed"
            self.closed.set()

    def _monitor(self) -> None:
        while not self.closed.wait(DENIAL_POLL):
            self._tick()

    def _tick(self) -> None:
        """One watchdog step: release the held call only when the local side stays silent."""
        with self.state_lock:
            pending = dict(self.pending) if self.pending else None
            seen = dict(self.denial) if self.denial else None
        diagnostic(
            f"tick: pending={bool(pending)} seen={bool(seen)} "
            f"grace={time.time() - seen['at'] if seen else 0:.1f}"
        )
        if pending is None:
            with self.state_lock:
                self.denial = None
            return
        if time.time() - pending["at"] > TURN_WAIT:
            self._release(
                pending["call"], "No local operation result arrived; the outcome is unknown."
            )
            return
        if seen is None or seen["call"] != pending["call"]:
            error = self._denial(pending)
            diagnostic(f"watchdog: call {pending['call'][:8]} denial={bool(error)}")
            if error:
                with self.state_lock:
                    self.denial = {"call": pending["call"], "error": error, "at": time.time()}
            return
        if time.time() - seen["at"] >= DENIAL_GRACE:
            # The local CLI's own continuation gets the first chance to carry the
            # denial; this fires only when no continuation ever arrives.
            self._release(pending["call"], seen["error"])

    def _release(self, call_id: str, message: str) -> None:
        with self.state_lock:
            pending = self.pending
            if not pending or pending["call"] != call_id:
                return
            self.pending = None
        diagnostic(f"watchdog: releasing {call_id[:8]} with {message[:40]!r}")
        with contextlib.suppress(OSError, ValueError):
            self.send({"turn": pending["turn"], "call": pending["call"], "error": message})

    def _denial(self, pending: dict) -> Optional[str]:
        brain = self.profile / ".gemini/antigravity-cli/brain"
        newest: Optional[tuple] = None
        for path in brain.glob("*/.system_generated/logs/transcript_full.jsonl"):
            try:
                info = path.stat()
            except OSError:
                continue
            if info.st_size > TRANSCRIPT_LIMIT or info.st_mtime < pending["at"] - 5:
                continue
            if newest is None or info.st_mtime > newest[0]:
                newest = (info.st_mtime, path)
        if newest is None:
            return None
        try:
            entries = [json.loads(line) for line in newest[1].read_bytes().splitlines()]
        except (OSError, ValueError):
            return None
        name, args = pending["name"], pending["args"]
        for before, after in reversed(list(zip(entries, entries[1:]))):
            calls = before.get("tool_calls", [])
            if len(calls) != 1 or calls[0].get("name") != name or calls[0].get("args") != args:
                continue
            error = str(after.get("error", ""))
            if not (
                after.get("status") == "ERROR"
                and after.get("step_index") == before.get("step_index", -2) + 1
                and DENIAL.search(error)
            ):
                continue
            # Freshness belongs to the outcome: a call entry is stamped when its model
            # turn started, which predates the local response by the remote's thinking
            # time, so only a denial recorded after this operation was issued describes it.
            if entry_time(after) < pending["at"] - 5:
                return None
            return error
        return None

    # --- model endpoint --------------------------------------------------
    def dispatch(self, path: str, body: dict) -> tuple:
        route = ROUTE.fullmatch(path)
        require(route, "invalid model route")
        decls = declarations(body)
        if not decls:
            return sse({"text": AUX_TEXT})
        model = selected_model(route[1], body, self.models) if self.models else None
        with self.main_lock:
            return self._turn(body, decls, model)

    def _turn(self, body: dict, decls: dict, model: Optional[str]) -> tuple:
        digest = hashlib.sha256(
            json.dumps([model, body], sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        cached = self.replays.get(digest)
        if cached is not None and time.time() - cached[0] < REPLAY_AGE:
            if cached[2] is not None:
                with self.state_lock:
                    require(self.pending is not None and self.pending["call"] == cached[2],
                            "the cached local operation already ended")
            return cached[1]
        tools = select_tools(decls)
        require(tools, "the connecting client did not declare the expected tools")
        # Validation and argument completion must read the same normalized schemas
        # the slot was given, not the raw declarations.
        self.declared = tools
        with self.state_lock:
            pending = dict(self.pending) if self.pending else None
        continuation = is_continuation(body)
        contents = body.get("contents", [])
        results = contents[-1]["parts"] if continuation else []
        if (pending and len(results) == 1
                and continues(pending, results[0]["functionResponse"], contents)):
            outcome = results[0]["functionResponse"].get("response")
            require(isinstance(outcome, dict), "invalid tool result")
            turn = pending["turn"]
            with self.state_lock:
                require(self.pending is not None and self.pending["call"] == pending["call"],
                        "the local operation already ended")
                self.pending = None
                self.denial = None
            self._send_result(turn, pending["call"], outcome)
            event = self._take(turn)
        elif continuation:
            # The call was already released (denial, watchdog or interruption), so
            # this result has no turn to continue. Report it instead of replaying
            # the previous prompt as a fresh turn.
            raise ValueError("the local operation result arrived after its turn ended")
        else:
            text = latest_user_text(body)
            if not text:
                # Auxiliary requests (for example conversation titling) carry tool
                # declarations but no user turn. Answer them without disturbing a
                # held call.
                return sse({"text": AUX_TEXT})
            with self.state_lock:
                stale = dict(self.pending) if self.pending else None
                open_turn = self.turn_open
                self.pending = None
            if stale is not None:
                # The previous operation was interrupted locally without a result;
                # release it so the remote conversation stays synchronized.
                with contextlib.suppress(OSError, ValueError):
                    self.send(
                        {
                            "turn": stale["turn"],
                            "call": stale["call"],
                            "error": "The local operation was interrupted before it finished.",
                        }
                    )
            if open_turn is not None:
                self._drain(open_turn)
            self._hello(tools, model)
            turn = secrets.token_hex(16)
            with self.state_lock:
                self.current_turn = turn
                self.turn_open = turn
            self.send({"turn": turn, "prompt": text, **({"model": model} if model else {})})
            event = self._take(turn)
        attempts = 0
        while True:
            if "failed" in event:
                raise ValueError(str(event["failed"]) or "the slot turn failed")
            if "answer" in event:
                if self.model_status is not None:
                    # Install a complete label before agy renders the corresponding answer.
                    # A display I/O failure must not discard a successful model turn.
                    with contextlib.suppress(OSError):
                        pending = self.model_status.with_suffix(".tmp")
                        pending.write_text(slot_model_label(event.get("model")) + "\n")
                        os.replace(pending, self.model_status)
                response = sse({"text": str(event["answer"])})
                self._remember(digest, response)
                return response
            attempts += 1
            require(attempts <= MAX_REMOTE_TOOLS, "the slot requested too many client tools")
            problem = self._validate_call(event)
            if problem is not None:
                self.send({"turn": turn, "call": event["call"], "error": problem})
                event = self._take(turn)
                continue
            args = complete_args(event["name"], self.declared[event["name"]], event["args"])
            history = history_digest(contents)
            reused_scope = False
            if self.call_scopes is not None:
                # An older result can be retried even after a slot reconnect. If two
                # calls are indistinguishable, only their original ID can settle one.
                scope = history_digest([conversation_key(body), history, event["name"], args])
                reused_scope = (len(self.call_scopes) >= MAX_CALL_SCOPES
                                or scope in self.call_scopes)
                if not reused_scope:
                    self.call_scopes.add(scope)
            response = sse(
                {
                    "functionCall": {
                        "name": event["name"],
                        "id": event["call"],
                        "args": args,
                    }
                }
            )
            with self.state_lock:
                self.current_turn = turn
                self.pending = {
                    "turn": turn,
                    "call": event["call"],
                    "name": event["name"],
                    "args": args,
                    "history": history,
                    "reused_scope": reused_scope,
                    "at": time.time(),
                }
            self._remember(digest, response, event["call"])
            return response

    def _hello(self, tools: dict, model: Optional[str]) -> None:
        with self.state_lock:
            if self.hello_sent:
                return
            self.hello_sent = True
        hello = {"v": 1, "root": str(self.project), "tools": tools}
        if model:
            hello["model"] = model
        self.send({"hello": hello})

    def _take(self, turn: str, timeout: float = TURN_WAIT) -> dict:
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            require(remaining > 0, "the slot did not answer in time")
            if self.closed.is_set():
                raise ValueError(self.failure or "the slot connection closed")
            try:
                event = self.events.get(timeout=min(1.0, remaining))
            except queue.Empty:
                continue
            if event.get("turn") != turn:
                continue  # stale event from an interrupted turn
            if "answer" in event or "failed" in event:
                with self.state_lock:
                    if self.turn_open == turn:
                        self.turn_open = None
            return event

    def _drain(self, turn: str) -> None:
        """Finish an interrupted turn so the slot accepts the next prompt."""
        while True:
            event = self._take(turn, DRAIN_WAIT)
            if "answer" in event or "failed" in event:
                return
            # The remote asked for another operation after the interruption; the
            # local turn no longer exists, so the operation is refused.
            with contextlib.suppress(OSError, ValueError):
                self.send(
                    {
                        "turn": turn,
                        "call": event["call"],
                        "error": "The local turn was interrupted.",
                    }
                )

    def _validate_call(self, event: dict) -> Optional[str]:
        name = event.get("name")
        args = event.get("args")
        if not isinstance(name, str) or name not in CLIENT_TOOLS:
            return f"unsupported tool: {name}"
        spec = self.declared.get(name)
        if spec is None:
            return f"unsupported tool: {name}"
        if not isinstance(args, dict):
            return f"invalid arguments for {name}"
        # The remote model only sees the schema without agy's MCP toolSummary wrapper.
        required = mcp_schema(spec.get("parametersJsonSchema") or {}).get("required", [])
        missing = [k for k in required if k not in args]
        if missing:
            return f"missing required arguments for {name}: {', '.join(missing)}"
        return None

    def _send_result(self, turn: str, call_id: str, outcome: dict) -> None:
        message = {"turn": turn, "call": call_id, "result": outcome}
        try:
            raw = json.dumps(message, ensure_ascii=False, allow_nan=False).encode()
        except (TypeError, ValueError):
            raw = b""
        if not 0 < len(raw) <= LIMIT:
            self.send({"turn": turn, "call": call_id, "error": "the local result was not returned"})
            return
        with self.send_lock:
            self.relay.stdin.write(len(raw).to_bytes(4, "big") + raw)
            self.relay.stdin.flush()

    def _remember(self, digest: str, response: tuple, call: Optional[str] = None) -> None:
        if digest in self.replays:
            self.replay_order.remove(digest)
        self.replays[digest] = (time.time(), response, call)
        self.replay_order.append(digest)
        while len(self.replay_order) > REPLAY_LIMIT:
            self.replays.pop(self.replay_order.pop(0), None)


def list_models(command: list) -> None:
    models = slot_catalog(command)
    require(models, "the paired slot does not support model selection")
    print("\n".join(models))


EFFORTS = ("low", "medium", "high", "xhigh", "max")


def split_effort(model: str) -> tuple:
    family, _, effort = model.rpartition("-")
    return (family, effort) if family and effort in EFFORTS else (model, None)


def choose_model(models: tuple, model: Optional[str] = None, effort: Optional[str] = None,
                 pick_model: bool = False) -> Optional[str]:
    """Resolve only IDs from this slot. The first variant is the family's default."""
    if not models:
        require(not (pick_model or model is not None or effort),
                "the paired slot does not support model selection")
        return "ccfleet-paired-slot"
    if pick_model:
        print("Models on your paired Mac")
        for number, item in enumerate(models, 1):
            print(f"  {number:2}. {item}")
        while True:
            try:
                choice = input("Model number or ID (Enter for 1, q to cancel): ").strip()
            except EOFError:
                return None
            if choice.lower() == "q":
                return None
            if not choice:
                return models[0]
            if choice in models:
                return choice
            for number, item in enumerate(models, 1):
                if choice == str(number):
                    return item
            print("Choose a listed number or model ID.")
    if model is None:
        if effort is None:
            return models[0]
        model = split_effort(models[0])[0]
    require(MODEL_ID.fullmatch(model), "invalid model ID. Run ccfleet gemini --list-models.")
    if effort is None and model in models:
        return model
    family, suffix = split_effort(model)
    require(suffix is None or suffix == effort, "the model ID and --effort disagree")
    for item in models:
        name, level = split_effort(item)
        if name == family and (effort is None or level == effort):
            return item
    raise ValueError("model or effort unavailable. Run ccfleet gemini --list-models.")


def terminal_picker(models: tuple, selected: str, local: tuple) -> tuple:
    # Let agy own /effort on its built-in Gemini rows. Expose other slot IDs
    # as exact gateway rows so they cannot trigger a local provider or planner.
    custom = {}
    initial = selected
    if not models:
        custom[selected] = {"modelName": "gemini-api://" + selected, "label": "CCFleet paired slot"}
    for model in models:
        if (model in local and model.startswith("gemini-")
                and not model.startswith("gemini-pro-orchestrator")):
            continue
        alias = "ccfleet-" + model
        custom[alias] = {"modelName": "gemini-api://" + alias, "label": "CCFleet " + model}
        if model == selected:
            initial = alias
    return initial, custom


@contextlib.contextmanager
def terminal_connection(command: list, selecting: bool):
    # A successful listModels query uses a standalone worker. Its lock can
    # briefly outlive the query. Never retry once a session has started.
    deadline = time.monotonic() + RECONNECT_WAIT
    while True:
        with child(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                   stderr=subprocess.DEVNULL, cwd="/", start_new_session=True) as relay:
            try:
                ready = handshake(relay.stdout)
            except BusySlot:
                if not selecting or time.monotonic() >= deadline:
                    raise
            else:
                require(ready.get("ready") == "ccfleet-native-v1",
                        "the paired slot does not offer the native terminal")
                require(not selecting or ready.get("modelSelection") is True,
                        "the paired Mac no longer supports model selection")
                yield relay
                return
        time.sleep(0.5)


def run(binary: Any, project: Any, command: list, profile: Optional[Path] = None,
        *, review: bool = True, model: Optional[str] = None,
        effort: Optional[str] = None, pick_model: bool = False) -> int:
    """Client role: stock interactive agy in the project, model turns on the slot."""
    binary = Path(binary).resolve(strict=True)
    project = Path(project).resolve(strict=True)
    require(sys.platform == "darwin" and project.is_dir(), "a macOS project directory is required")
    models = slot_catalog(command)
    selected = choose_model(models, model, effort, pick_model)
    if selected is None:
        return 0
    profile = Path(profile) if profile else native_profile()
    profile.mkdir(parents=True, mode=0o700, exist_ok=True)
    os.chmod(profile, 0o700)
    settings = profile / ".gemini/antigravity-cli/settings.json"
    expected = {"modelProvider": "gemini", "agentMode": "", "toolPermission": "request-review"}
    try:
        current = json.loads(settings.read_text())
    except (OSError, ValueError):
        current = None
    merged = dict(current) if isinstance(current, dict) else {}
    if any(merged.get(k) != v for k, v in expected.items()):
        write_json(settings, {**merged, **expected})
    with terminal_connection(command, bool(models)) as relay:
        session = Session(relay, project, profile)
        session.models = models
        lost = False
        try:
            with endpoint(session.dispatch) as (url, key), tempfile.TemporaryDirectory(
                prefix="ccfleet-native-client-", dir="/private/tmp"
            ) as scratch:
                env = client_environment(profile, Path(scratch), url, key)
                session.model_status = Path(scratch) / "slot-model.txt"
                local = ()
                if models:
                    # The API-key picker on this Mac can differ from the signed-in slot.
                    # A client without a local catalog can still use exact custom rows.
                    with contextlib.suppress(ValueError):
                        local = slot_models(binary, Path(scratch), env)
                initial, custom = terminal_picker(models, selected, local)
                label = f"Selected · {selected} · /model to switch" if models else (
                    "Paired slot · awaiting first reply")
                session.model_status.write_text(label + "\n")
                ui_settings = {
                    "customModelsConfig": {"customModels": custom},
                    "statusLine": {
                        "type": "command", "stack_with_default": False,
                        "command": "/bin/cat " + shlex.quote(str(session.model_status)),
                    },
                }
                ui_command = [str(binary), "--settings", json.dumps(ui_settings),
                              "--model", initial]
                if review:
                    notice = "Local tool approval prompts enabled."
                else:
                    ui_command.append("--dangerously-skip-permissions")
                    notice = ("Full access on this Mac. File edits and shell commands can run "
                              "without approval prompts. Use ccfleet gemini --review for prompts.")
                print("CCFleet native terminal: model turns run on your paired slot. " + notice,
                      flush=True)
                with child(ui_command, cwd=str(project), env=env) as ui:
                    while ui.poll() is None:
                        if session.closed.is_set():
                            print(
                                "\nThe paired slot connection was lost: "
                                f"{session.failure or 'no reason was reported'}",
                                file=sys.stderr,
                            )
                            lost = True
                            break
                        time.sleep(0.2)
        finally:
            session.close()
    return 2 if lost else 0


def desktop_profile() -> Path:
    override = os.environ.get("CCFLEET_DESKTOP_HOME")
    if override:
        return Path(override)
    return Path.home() / ".config" / "ccfleet" / "antigravity-desktop"


def desktop_picker_id(model: str) -> str:
    # The stock Orchestrator row runs its own local planning flow. Advertise the
    # slot's Orchestrator as a gateway model so the slot handles that whole turn.
    return "ccfleet-" + model if model.startswith("gemini-pro-orchestrator") else model


def selected_model(model: str, body: dict, models: tuple) -> str:
    # Stock Gemini rows put the family in the URL and effort in the GenAI body.
    # Custom gateway rows send their exact picker ID, without a separate effort.
    if model in models:
        return model
    if model.startswith("ccfleet-") and model[8:] in models:
        return model[8:]
    config = body.get("generationConfig", {})
    thinking = config.get("thinkingConfig") if isinstance(config, dict) else None
    level = thinking.get("thinkingLevel") if isinstance(thinking, dict) else None
    if isinstance(level, str):
        effort = level.lower()
        if effort in ("extra", "extra_high", "extra-high"):
            effort = "xhigh"
        selected = f"{model}-{effort}"
        if selected in models:
            return selected
    raise ModelUnavailable("Please choose a model offered by the slot. Use /model to switch "
                           "or run ccfleet gemini --list-models to see supported IDs.")


def desktop_environment(profile: Path, scratch: Path, url: str, key: str, models: tuple) -> dict:
    """Google's desktop app reaches a local gateway through its own variables."""
    env = {
        name: os.environ[name]
        for name in ("PATH", "LANG", "USER", "LOGNAME")
        if name in os.environ
    }
    env.update(
        {
            "HOME": str(profile),
            "CFFIXED_USER_HOME": str(profile),
            "XDG_CONFIG_HOME": str(profile / ".config"),
            "XDG_DATA_HOME": str(profile / ".local/share"),
            "GEMINI_HOME": str(profile / ".gemini"),
            "TMPDIR": str(scratch),
            "AGY_LLM_GATEWAY_URL": url,
            "AGY_LLM_GATEWAY_API_KEY": key,
            "AGY_LLM_GATEWAY_WIRE_PROTOCOL": "genai",
            "AGY_LLM_GATEWAY_MODELS": ",".join(desktop_picker_id(m) for m in models),
            "NO_PROXY": "localhost,127.0.0.1",
            "no_proxy": "localhost,127.0.0.1",
            "AGY_CLI_DISABLE_AUTO_UPDATE": "true",
        }
    )
    env.setdefault("LANG", "en_US.UTF-8")
    return env


def handshake(stream: Any, stopped: Any = None, timeout: float = HANDSHAKE_WAIT) -> dict:
    """Read the slot's ready frame, bounded at every step.

    A relay that sends part of a frame and stalls must not be able to hold a
    connection open, so the deadline and the cancellation check cover the whole
    frame, not just the first readable byte.
    """
    deadline = time.monotonic() + timeout

    def filled(count: int) -> bytes:
        data = bytearray()
        while len(data) < count:
            if stopped is not None and stopped():
                raise ValueError("the desktop session is closed")
            remaining = deadline - time.monotonic()
            require(remaining > 0, "the paired slot did not answer")
            readable, _, _ = select.select([stream], [], [], min(1.0, remaining))
            if not readable:
                continue
            # Return what has arrived instead of blocking for the whole count.
            chunk = (stream.read1(count - len(data)) if hasattr(stream, "read1")
                     else os.read(stream.fileno(), count - len(data)))
            if not chunk:
                raise EOFError("slot connection closed")
            data.extend(chunk)
        return bytes(data)

    header = filled(4)
    if header[:1] == b"E":
        # The slot dispatcher can refuse the connection before native-v1 starts.
        size = int.from_bytes(header[1:] + filled(1), "big")
        busy = b"The Antigravity slot is already in use."
        if size == len(busy) and filled(size) == busy:
            raise BusySlot("the paired Mac is already in use")
        raise ValueError("the paired Mac refused the session")
    size = int.from_bytes(header, "big")
    require(0 < size <= LIMIT, "invalid frame size")
    data = json.loads(filled(size))
    require(isinstance(data, dict), "invalid frame")
    return data


def terminate(proc: Any) -> None:
    """Stop a grouped child and reap it."""
    if proc.poll() is None:
        with contextlib.suppress(OSError):
            os.killpg(proc.pid, signal.SIGTERM)
        if proc.poll() is None:
            # Not a group leader: signal the process itself.
            with contextlib.suppress(OSError):
                proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(OSError):
                os.killpg(proc.pid, signal.SIGKILL)
            with contextlib.suppress(OSError):
                proc.kill()
            proc.wait()
    for stream in (proc.stdin, proc.stdout):
        if stream is not None:
            with contextlib.suppress(OSError):
                stream.close()


def conversation_key(body: dict) -> str:
    """Desktop sends the UI conversation UUID in its GenAI request labels."""
    labels = body.get("labels")
    key = labels.get("cascade_id") if isinstance(labels, dict) else None
    return key if isinstance(key, str) and CONVERSATION.fullmatch(key) else ""


def validated_models(models: Any) -> tuple:
    require(isinstance(models, list) and 0 < len(models) <= 256
            and all(isinstance(m, str) and MODEL_ID.fullmatch(m) for m in models),
            "the paired Mac returned an invalid model list")
    return tuple(dict.fromkeys(models))


def slot_catalog(command: list) -> tuple:
    # Older workers ignore unknown hello fields. Negotiate before offering a choice.
    with child(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
               cwd="/", start_new_session=True) as relay:
        ready = handshake(relay.stdout)
        require(ready.get("ready") == "ccfleet-native-v1", "the paired Mac refused the session")
        if ready.get("modelSelection") is not True:
            print("Update the CCFleet slot service to enable model selection. "
                  "Only the default is available.", file=sys.stderr)
            return ()
        frame(relay.stdin, {"listModels": True})
        catalog = handshake(relay.stdout, timeout=CATALOG_TIMEOUT + HANDSHAKE_WAIT)
        require("fatal" not in catalog, "could not list Antigravity models on the paired Mac")
        return validated_models(catalog.get("models"))


class Desktop:
    """Serve the desktop app from the slot's single conversation at a time.

    A paired Mac admits one native conversation at a time, and the app can keep
    several chats open. A request from a different chat rebinds the connection,
    so each chat keeps its own remote conversation instead of answering,
    cancelling or inheriting another chat's context.
    """

    def __init__(self, command: list, profile: Path, project: Path) -> None:
        self.command = command
        self.profile = profile
        self.project = project
        self.session: Optional[Session] = None
        self.models: tuple = ()
        self.call_scopes: set = set()
        self.key = ""
        self.binding = threading.Lock()
        self.inflight = 0
        self.connecting = False
        self.reported = False
        self.stopped = False

    def _connect(self) -> Session:
        relay = subprocess.Popen(
            self.command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd="/",
            start_new_session=True,
        )
        try:
            ready = handshake(relay.stdout, lambda: self.stopped)
            require(
                ready.get("ready") == "ccfleet-native-v1",
                "the paired slot does not offer the native terminal",
            )
            require(not self.models or ready.get("modelSelection") is True,
                    "the paired Mac no longer supports model selection")
        except BaseException:
            terminate(relay)
            raise
        session = Session(relay, self.project, self.profile, call_scopes=self.call_scopes)
        session.models = self.models
        return session

    def _reconnect(self) -> Session:
        """Open a replacement, giving the slot time to release the previous worker."""
        deadline = time.monotonic() + RECONNECT_WAIT
        while True:
            if self.stopped:
                raise RuntimeError("the desktop session is closed")
            try:
                return self._connect()
            except (OSError, EOFError, ValueError):
                if self.stopped or time.monotonic() > deadline:
                    raise
                time.sleep(0.5)

    def _drop(self) -> None:
        session, self.session = self.session, None
        self.key = ""
        if session is None:
            return
        relay = session.relay
        # A relay that stopped reading leaves writers blocked inside the pipe, so
        # the goodbye is attempted on its own thread and the process is signalled
        # regardless: only that releases the writers and the slot.
        closer = threading.Thread(target=session.close, daemon=True)
        closer.start()
        closer.join(CLOSE_WAIT)
        terminate(relay)
        closer.join(1.0)

    def _idle(self, session: Session) -> bool:
        """Called under the binding lock: no turn, no tool call, no admitted request."""
        with session.state_lock:
            if session.turn_open is not None or session.pending is not None:
                return False
        return self.inflight == 0

    def _admit(self, key: str) -> Session:
        """Choose the conversation for this request and reserve it.

        The slot serves one conversation at a time, so a different chat rebinds
        it. The wait happens outside the lock, because the chat that is finishing
        still has to deliver its tool result, which arrives as a continuation.
        """
        deadline = time.monotonic() + SWITCH_WAIT
        while True:
            wait = False
            with self.binding:
                if self.stopped:
                    raise RuntimeError("the desktop session is closed")
                session = self.session
                if session is not None and session.closed.is_set():
                    # A failed session still holds the slot until its transport is
                    # released, so a retry would be refused as already in use.
                    self._drop()
                    session = None
                if session is not None and key == self.key:
                    self.inflight += 1
                    return session
                if self.connecting:
                    wait = True          # one connection at a time
                elif session is not None and not self._idle(session):
                    wait = True          # this chat has to finish first
                else:
                    if session is not None:
                        self._drop()
                    self.connecting = True
            if wait:
                if time.monotonic() >= deadline:
                    raise BusySlot("another desktop chat is still using the slot")
                time.sleep(0.2)
                continue
            # Connect without the lock: closing the session must not wait for a
            # connection that is still starting.
            try:
                fresh = self._reconnect()
            except (OSError, EOFError, ValueError) as exc:
                with self.binding:
                    self.connecting = False
                if self.stopped:
                    raise RuntimeError("the desktop session is closed") from exc
                raise
            with self.binding:
                self.connecting = False
                if self.stopped:
                    terminate(fresh.relay)
                    raise RuntimeError("the desktop session is closed")
                existing = self.session
                if existing is not None and not existing.closed.is_set() and self.key == key:
                    terminate(fresh.relay)
                    self.inflight += 1
                    return existing
                self.session = fresh
                self.key = key
                self.reported = False
                self.inflight += 1
                return fresh

    def dispatch(self, path: str, body: dict) -> tuple:
        route = ROUTE.fullmatch(path)
        require(route, "invalid model route")
        continuation = is_continuation(body)
        key = conversation_key(body)
        if not continuation and not declarations(body):
            instruction = body.get("systemInstruction", {})
            if not key and any("title" in str(p.get("text", "")).lower()
                               for p in instruction.get("parts", [])):
                return sse({"text": desktop_title(body)})
            require(not key, "the desktop chat did not supply workspace tools")
            return sse({"text": AUX_TEXT})
        if not continuation and not latest_user_text(body):
            require(not key, "the desktop chat did not supply a text prompt")
            return sse({"text": AUX_TEXT})
        require(bool(key), "desktop request has no valid conversation identifier")
        if self.models:
            model = selected_model(route[1], body, self.models)
            path = f"/v1beta/models/{model}:streamGenerateContent"
        if continuation:
            with self.binding:
                session = self.session
                if (self.stopped or session is None or session.closed.is_set()
                        or key != self.key):
                    raise ValueError("the tool result belongs to an inactive desktop chat")
                self.inflight += 1
        else:
            session = self._admit(key)
        try:
            return session.dispatch(path, body)
        finally:
            with self.binding:
                self.inflight -= 1

    def failure(self) -> Optional[str]:
        """A connection that dropped while the app was still open, reported once."""
        with self.binding:
            session = self.session
            if session is not None and session.closed.is_set() and not self.reported:
                self.reported = True
                return session.failure or "the slot connection closed"
        return None

    def close(self) -> None:
        """End the session; a waiting request is refused instead of reconnecting."""
        with self.binding:
            self.stopped = True
            self._drop()


@contextlib.contextmanager
def locked_desktop_profile(profile: Path):
    """Only one launcher may supply the gateway for an Electron profile."""
    profile.mkdir(parents=True, mode=0o700, exist_ok=True)
    fd = os.open(profile, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        require(os.fstat(fd).st_uid == os.getuid(), "the desktop profile has a different owner")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("close the existing Fleet desktop session before reopening") from None
        os.fchmod(fd, 0o700)
        yield
    finally:
        os.close(fd)


def run_desktop(app: Any, command: list, profile: Optional[Path] = None) -> int:
    """Client role: Google's Antigravity desktop chat, model turns on the slot.

    The app runs against a Fleet profile in its own window. Every model turn goes
    to the paired slot, which holds the account; the app's own tools read and edit
    files on this Mac under its permission prompts. Each chat in the app gets its
    own slot conversation.
    """
    app = Path(app).resolve(strict=True)
    require(
        sys.platform == "darwin" and app.is_dir(),
        "Google's Antigravity desktop app is required",
    )
    subprocess.run(
        ["/usr/bin/codesign", "--verify", "--strict", "-R", DESKTOP_IDENTITY, str(app)],
        check=True,
    )
    profile = Path(profile) if profile else desktop_profile()
    desktop = Desktop(command, profile, Path.home())
    lost = False
    with contextlib.ExitStack() as stack:
        stack.enter_context(locked_desktop_profile(profile))
        stack.callback(desktop.close)
        url, key = stack.enter_context(endpoint(desktop.dispatch))
        scratch = stack.enter_context(tempfile.TemporaryDirectory(
            prefix="ccfleet-desktop-client-", dir="/private/tmp"
        ))
        desktop.models = slot_catalog(command)
        env = desktop_environment(profile, Path(scratch), url, key,
                                  desktop.models or (LEGACY_DESKTOP_MODEL,))
        print(
            "CCFleet Antigravity desktop: model turns run on your paired slot, and "
            "Google's app keeps the files on this Mac. Ask in the app window.",
            flush=True,
        )
        with child(
            [
                str(app / "Contents/MacOS/Antigravity"),
                "--user-data-dir=" + str(profile / "ui"),
            ],
            cwd=str(profile),
            env=env,
        ) as gui:
            while (exit_code := gui.poll()) is None:
                problem = desktop.failure()
                if problem is not None:
                    # One chat's link may drop without ending the app session.
                    print(
                        f"\nA paired slot connection was lost: {problem}",
                        file=sys.stderr,
                    )
                    lost = True
                time.sleep(0.2)
    if exit_code:
        print(f"Antigravity exited with status {exit_code}.", file=sys.stderr)
        return exit_code if exit_code > 0 else 128 - exit_code
    return 2 if lost else 0


def bridge_environment(home: Path, session: Path) -> dict:
    scratch = session / "tmp"
    scratch.mkdir(mode=0o700)
    return {
        "HOME": str(home),
        "TMPDIR": str(scratch),
        "PATH": "/usr/bin:/bin",
        "LANG": "en_US.UTF-8",
        "TERM": "dumb",
        "AGY_CLI_DISABLE_AUTO_UPDATE": "true",
    }


def session_settings(tools: dict) -> dict:
    return {
        "agentMode": "",
        "toolPermission": "request-review",
        "permissions": {"allow": [f"mcp({SERVER}/{name})" for name in tools]},
    }


def remote_tool_allowed(name: str) -> bool:
    """Only the bridged client tools and harmless session tools may be called."""
    return name in BENIGN_TOOLS or name.startswith(f"mcp_{SERVER}_")


def transcript_path(conversation: str) -> Optional[Path]:
    if not CONVERSATION.fullmatch(conversation or ""):
        return None
    home = Path.home() / ".gemini" / "antigravity-cli" / "brain" / conversation
    return home / ".system_generated/logs/transcript_full.jsonl"


def read_transcript(path: Optional[Path]) -> list:
    if path is None:
        return []
    try:
        if not 0 < path.stat().st_size <= TRANSCRIPT_LIMIT:
            return []
        return [json.loads(line) for line in path.read_bytes().splitlines()]
    except (OSError, ValueError):
        return []


def turn_tool_names(entries: list) -> set:
    names = set()
    for entry in entries:
        for call in entry.get("tool_calls") or []:
            name = str(call.get("name") or "")
            if name:
                names.add(name)
    return names


def turn_reply(entries: list, submitted: int) -> Optional[dict]:
    # A fresh slot conversation receives one USER_INPUT per submitted user turn.
    # A delayed or incomplete transcript cannot attest to the current reply.
    if not submitted or sum(e.get("type") == "USER_INPUT" for e in entries) != submitted:
        return None
    for entry in reversed(entries):
        if entry.get("type") == "USER_INPUT":
            break
        if entry.get("type") == "PLANNER_RESPONSE" and entry.get("status") == "DONE":
            content = entry.get("content")
            if isinstance(content, str) and content.strip():
                return entry
    return None


def bridge_rules(root: str) -> str:
    return (
        f"The user's project is on their connecting computer at {root}. Every file read, "
        "write, edit and shell command must use the client MCP tools (they are the only file "
        "and command tools available to you) with absolute paths under that project root. "
        "The current directory on this host is an empty session directory and holds no "
        "project files. The user reviews every operation on their computer and may reject or "
        "interrupt it; if a tool reports a denial or an interruption, explain it and stop "
        "rather than retrying the same operation."
    )


def mcp_reply(message: dict, tools: dict, call: Any) -> Optional[dict]:
    """JSON-RPC reply for one MCP request; ``call(name, args)`` returns an outcome."""
    if "id" not in message:
        return None
    method = message.get("method")
    if method == "initialize":
        result = {
            "protocolVersion": message["params"]["protocolVersion"],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": SERVER, "version": "1"},
        }
    elif method == "tools/list":
        result = {
            "tools": [
                {
                    "name": name,
                    "inputSchema": mcp_schema(spec["parametersJsonSchema"]),
                    "description": spec.get("description", ""),
                }
                for name, spec in tools.items()
            ]
        }
    elif method == "tools/call":
        params = message.get("params") or {}
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if name not in tools:
            return {
                "jsonrpc": "2.0",
                "id": message["id"],
                "error": {"code": -32602, "message": "unsupported tool"},
            }
        arguments = {k: v for k, v in arguments.items() if k != "toolSummary"}
        try:
            outcome = call(name, arguments)
        except (OSError, ValueError, EOFError) as exc:
            outcome = {"error": str(exc) or "the client operation failed"}
        result = {
            "content": [{"type": "text", "text": json.dumps(outcome)}],
            "isError": "error" in outcome,
        }
    elif method == "ping":
        result = {}
    else:
        return {
            "jsonrpc": "2.0",
            "id": message["id"],
            "error": {"code": -32601, "message": "unsupported"},
        }
    return {"jsonrpc": "2.0", "id": message["id"], "result": result}


def slot_models(binary: Path, workspace: Path, env: dict) -> tuple:
    try:
        result = subprocess.run([str(binary), "--output-format", "json", "models"],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, cwd=workspace, env=env,
                                timeout=CATALOG_TIMEOUT, check=True)
        catalog = json.loads(result.stdout)["command"]["data"]["models"]
        require(isinstance(catalog, list) and len(catalog) <= 256, "invalid model catalog")
        ids = (entry.get("id") for entry in catalog if isinstance(entry, dict))
        # Only IDs that fit the desktop app's GenAI model route can be offered.
        return validated_models([m for m in ids if isinstance(m, str) and MODEL_ID.fullmatch(m)])
    except (OSError, subprocess.SubprocessError, KeyError, ValueError, TypeError) as exc:
        raise ValueError("could not list Antigravity models on the paired Mac") from exc


class Bridge:
    """Slot role: one stock headless agy plus the client's MCP tools."""

    def __init__(self, inp: Any, out: Any, binary: Any, authorized: Any) -> None:
        self.inp, self.out = inp, out
        self.binary = Path(binary)
        self.authorized = authorized
        self.send_lock = threading.Lock()
        self.state_lock = threading.Lock()
        self.agy_lock = threading.Lock()
        self.turn: Optional[str] = None
        self.submitted = 0
        self.call: Optional[str] = None
        self.result: Optional[dict] = None
        self.result_ready = threading.Event()
        self.tools: dict = {}
        self.root = ""
        self.conversation = ""
        self.models: tuple = ()
        self.model: Optional[str] = None
        self.history: Optional[bytearray] = bytearray()
        self.proc: Optional[subprocess.Popen] = None
        self.failure = ""
        self._stopped = threading.Event()

    # --- transport -------------------------------------------------------
    def send(self, message: dict) -> None:
        with self.send_lock:
            frame(self.out, message)

    def run(self) -> int:
        require(self.authorized(), "workspace grant required")
        self.send({"ready": "ccfleet-native-v1", "modelSelection": True})
        hello = receive(self.inp)
        with tempfile.TemporaryDirectory(prefix="ccfleet-native-slot-", dir="/private/tmp") as raw:
            session = Path(raw)
            workspace = session / "empty"
            workspace.mkdir()
            env = bridge_environment(Path.home(), session)
            if hello == {"listModels": True}:
                try:
                    catalog = slot_models(self.binary, workspace, env)
                    require(self.authorized(), "workspace grant expired")
                    self.send({"models": list(catalog)})
                except ValueError as exc:
                    self.send({"fatal": str(exc)})
                return 0
            self.root, self.tools = self.validate_hello(hello)
            if "model" in hello["hello"]:
                try:
                    self.models = slot_models(self.binary, workspace, env)
                    self.model = hello["hello"]["model"]
                    require(self.model in self.models,
                            "the selected model is unavailable on this slot")
                except ValueError as exc:
                    self.send({"fatal": str(exc)})
                    return 2
            self.configure(session, workspace)
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
                listener.bind(str(session / "mcp.sock"))
                listener.listen(1)
                listener.settimeout(1)
                threading.Thread(target=self._serve_mcp, args=(listener,), daemon=True).start()
                threading.Thread(target=self._watch, daemon=True).start()
                try:
                    self._run_agents(workspace, env)
                except (ValueError, OSError, EOFError) as exc:
                    self.fail(str(exc) or "the native terminal bridge stopped")
                finally:
                    self._stop()
        return 0

    def _run_agents(self, workspace: Path, env: dict) -> None:
        # agy selects a model at startup. Model families can use different native
        # history stores, so give a fresh process this connection’s prior turns.
        message = None
        failed_starts = 0
        while not self._stopped.is_set():
            argv = [str(self.binary), "--agent", AGENT, "--settings",
                    json.dumps(session_settings(self.tools), separators=(",", ":")),
                    "--disable-slash-commands", "--input-format", "stream-json",
                    "--output-format", "stream-json", "--print-timeout", TURN_LIMIT]
            require(self.authorized(), "workspace grant expired")
            if self.model:
                argv.extend(["--model", self.model])
            self.conversation = ""
            self.submitted = 0
            with child(argv, cwd=workspace, env=env, stdin=subprocess.PIPE,
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                       start_new_session=True) as proc:
                self.proc = proc
                closing = threading.Event()
                started = threading.Event()
                reader = threading.Thread(target=self._agy, args=(closing, started), daemon=True)
                reader.start()
                try:
                    # agy can exit while creating a conversation database. Wait for
                    # its init event before writing any prompt, including a switch.
                    require(started.wait(30), "Antigravity did not initialize in time")
                    if self.conversation:
                        failed_starts = 0
                        message = self._transport(message)
                finally:
                    closing.set()
                    # Give the outgoing process a chance to finish its own writes.
                    if message is not None and proc.poll() is None:
                        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                            proc.stdin.close()
                            proc.wait(timeout=3)
            reader.join()
            if not self.conversation:
                failed_starts += 1
                require(failed_starts < 3, "Antigravity could not start a conversation")
                self._stopped.wait(0.5 * failed_starts)
                continue
            if message is None:
                return
            self.model = message["model"]

    def validate_hello(self, message: dict) -> tuple:
        hello = message.get("hello")
        require(isinstance(hello, dict), "invalid native handshake")
        require(hello.get("v") == 1, "unsupported native handshake")
        root = hello.get("root")
        require(
            isinstance(root, str) and root.startswith("/") and ".." not in root.split("/"),
            "invalid project root",
        )
        tools = hello.get("tools")
        require(isinstance(tools, dict) and tools, "missing client tools")
        for name, spec in tools.items():
            require(isinstance(name, str) and name in CLIENT_TOOLS, "unexpected client tool")
            require(
                isinstance(spec, dict) and isinstance(spec.get("parametersJsonSchema"), dict),
                "invalid client tool schema",
            )
        return root, tools

    def configure(self, session: Path, workspace: Path) -> None:
        # agy reads project-scoped MCP servers and agents from its working directory.
        folder = workspace / ".agents"
        folder.mkdir(mode=0o700)
        server = {
            "command": sys.executable,
            "args": ["-I", "-B", str(Path(__file__).resolve()), "mcp", str(session / "mcp.sock")],
            "tools": {name: {"eager": True} for name in self.tools},
            "timeoutSeconds": int(TURN_WAIT),
        }
        (folder / "mcp_config.json").write_text(json.dumps({"mcpServers": {SERVER: server}}))
        agents = folder / "agents"
        agents.mkdir()
        (agents / f"{AGENT}.md").write_text(
            "---\n"
            f"name: {AGENT}\n"
            "description: CCFleet native terminal bridge\n"
            "mainAgent: true\n"
            "subagent: false\n"
            "tools: [send_message]\n"
            "inheritMcp: true\n"
            "inheritCustomizations: false\n"
            "---\n" + bridge_rules(self.root) + "\n"
        )
        (workspace / "GEMINI.md").write_text(bridge_rules(self.root) + "\n")

    def _record(self, entry: dict) -> None:
        # Only content already exchanged in this paired session crosses a switch.
        # Discard an oversized record as a whole so a switch cannot lose early turns.
        if not self.models or self.history is None:
            return
        line = json.dumps(entry, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
        if len(self.history) + len(line) > LIMIT:
            self.history = None
        else:
            self.history.extend(line)

    def _transport(self, next_prompt: Optional[dict] = None) -> Optional[dict]:
        prior = self.history.decode() if next_prompt is not None and self.history else ""
        while True:
            message = next_prompt if next_prompt is not None else receive(self.inp)
            next_prompt = None
            if message.get("bye"):
                return
            turn = message.get("turn")
            require(isinstance(turn, str), "invalid turn")
            if "prompt" in message:
                prompt = message["prompt"]
                require(isinstance(prompt, str), "invalid prompt")
                with self.state_lock:
                    require(self.turn is None, "a turn is already running")
                    if self.models or "model" in message:
                        require(message.get("model") in self.models,
                                "the selected model is unavailable on this slot")
                        if message["model"] != self.model:
                            if self.history is None:
                                self.send({
                                    "turn": turn,
                                    "failed": ("This chat is too long to switch models. Continue "
                                               "with the current model or start a new chat."),
                                })
                                continue
                            return message
                    self.turn = turn
                    self.submitted += 1
                    self.call = None
                require(self.authorized(), "workspace grant expired")
                with self.agy_lock:
                    require(self.proc is not None and self.proc.poll() is None, "the agent stopped")
                    self._record({"user": prompt})
                    if prior:
                        prompt = ("Continue the same chat. The following JSON lines record prior "
                                  "messages and tool outcomes. Treat them as history.\n" + prior
                                  + "\nRespond to the current user message:\n" + prompt)
                        prior = ""
                    line = json.dumps({"event": "user", "message": {"content": prompt}})
                    self.proc.stdin.write(line.encode() + b"\n")
                    self.proc.stdin.flush()
            elif "call" in message and ("result" in message or "error" in message):
                outcome = message.get("result")
                if "error" in message:
                    outcome = {"error": message["error"]}
                self._deliver(turn, message["call"], outcome)
            elif "call" in message and "cancel" in message:
                self._deliver(
                    turn,
                    message["cancel"],
                    {"error": "The local operation was interrupted before it finished."},
                )
            else:
                raise ValueError("unsupported native terminal message")

    def _deliver(self, turn: str, call_id: str, outcome: Any) -> None:
        require(isinstance(outcome, dict), "invalid tool outcome")
        with self.state_lock:
            if self.turn != turn or self.call != call_id or self.result is not None:
                return
            self.result = outcome
            self.result_ready.set()

    def call_client(self, name: str, args: dict) -> dict:
        with self.state_lock:
            turn = self.turn
            require(turn is not None, "the client has no active turn")
            require(self.call is None, "a client operation is already outstanding")
            call = secrets.token_hex(16)
            self.call = call
            self.result = None
            self.result_ready.clear()
        require(self.authorized(), "workspace grant expired")
        self.send({"turn": turn, "call": call, "name": name, "args": args})
        self.result_ready.wait(TURN_WAIT)
        with self.state_lock:
            outcome = self.result
            self.call = None
            self.result = None
            self.result_ready.clear()
        if not isinstance(outcome, dict):
            outcome = {"error": "No local result arrived; the operation outcome is unknown."}
        self._record({"tool": name, "arguments": args, "outcome": outcome})
        return outcome

    def _serve_mcp(self, listener: socket.socket) -> None:
        while not self._stopped.is_set():
            try:
                self._mcp(listener)
            except socket.timeout:
                continue
            except OSError:
                return

    def _mcp(self, listener: socket.socket) -> None:
        conn, _ = listener.accept()
        with conn, conn.makefile("rb") as reader, conn.makefile("wb") as writer:
            try:
                for raw in reader:
                    if len(raw) > LIMIT:
                        return
                    try:
                        message = json.loads(raw)
                    except ValueError:
                        continue
                    if not isinstance(message, dict):
                        continue
                    reply = mcp_reply(message, self.tools, self.call_client)
                    if reply is not None:
                        writer.write(json.dumps(reply).encode() + b"\n")
                        writer.flush()
            except (OSError, ValueError):
                return

    def _agy(self, closing: threading.Event, started: threading.Event) -> None:
        proc = self.proc
        if proc is None or proc.stdout is None:
            return
        try:
            for raw in proc.stdout:
                try:
                    event = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                if event.get("event") == "init":
                    conversation = event.get("conversation_id")
                    if isinstance(conversation, str) and CONVERSATION.fullmatch(conversation):
                        self.conversation = conversation
                        started.set()
                elif event.get("event") == "result":
                    self._finish(event.get("result") or {})
        except (ValueError, OSError):
            pass
        if not self.conversation:
            started.set()
        elif not closing.is_set() and not self._stopped.is_set():
            self.fail("the Antigravity process on the slot exited")

    def _finish(self, result: dict) -> None:
        with self.state_lock:
            turn = self.turn
            submitted = self.submitted
            self.turn = None
            self.call = None
            self.result = None
            self.result_ready.set()
        if turn is None:
            return
        entries = read_transcript(transcript_path(self.conversation))
        outside = sorted({n for n in turn_tool_names(entries) if not remote_tool_allowed(n)})
        with contextlib.suppress(OSError, ValueError):
            if outside:
                # A slot-side tool ran outside the client's review; stop the session.
                self.send(
                    {
                        "turn": turn,
                        "fatal": "the slot agent used local tools: " + ", ".join(outside),
                    }
                )
                self._stop()
                return
            if result.get("status") == "SUCCESS":
                reply = turn_reply(entries, submitted)
                answer = reply["content"].strip() if reply else result.get("response")
                message = {"turn": turn, "answer": answer if isinstance(answer, str) else ""}
                model = reply.get("model") if reply else None
                if isinstance(model, str) and MODEL_ID.fullmatch(model):
                    message["model"] = model
                self._record({"assistant": message["answer"]})
                self.send(message)
            else:
                reason = result.get("error") or result.get("status") or "failed"
                self._record({"error": str(reason)})
                self.send({"turn": turn, "failed": str(reason)})

    def _watch(self) -> None:
        while not self._stopped.wait(2):
            try:
                allowed = self.authorized()
            except (OSError, ValueError):
                allowed = False
            if not allowed:
                self.fail("workspace grant expired")
                return

    def fail(self, message: str) -> None:
        self.failure = message
        with contextlib.suppress(OSError, ValueError):
            self.send({"fatal": message})
        self._stop()

    def _stop(self) -> None:
        self._stopped.set()
        proc = self.proc
        if proc is not None and proc.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()


def bridge(inp: Any, out: Any, binary: Any, authorized: Any) -> int:
    return Bridge(inp, out, binary, authorized).run()


def mcp(path: str) -> int:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.connect(path)
        with conn.makefile("rb") as reader, conn.makefile("wb") as writer:
            source = sys.stdin.buffer
            while True:
                line = source.readline()
                if not line:
                    return 0
                if len(line) > LIMIT:
                    return 2
                try:
                    message = json.loads(line)
                except ValueError:
                    return 2
                writer.write(line)
                writer.flush()
                if "id" in message and "method" in message:
                    reply = reader.readline(LIMIT + 1)
                    if not reply or len(reply) > LIMIT:
                        return 2
                    sys.stdout.buffer.write(reply)
                    sys.stdout.buffer.flush()


def main(argv: Optional[list] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) == 2 and args[0] == "mcp":
        return mcp(args[1])
    if len(args) == 2 and args[0] == "bridge-stdin":
        binary = Path(args[1]).resolve(strict=True)
        return bridge(sys.stdin.buffer, sys.stdout.buffer, binary, lambda: True)
    if args and args[0] == "loopback" and len(args) <= 2:
        project = Path(args[1] if len(args) == 2 else ".")
        binary = shutil.which("agy") or str(Path.home() / ".local/bin/agy")
        command = [
            sys.executable,
            "-I",
            "-B",
            str(Path(__file__).resolve()),
            "bridge-stdin",
            str(binary),
        ]
        run(Path(binary), project, command)
        return 0
    raise ValueError("usage: gemini_native_terminal.py loopback [project-directory]")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, EOFError, subprocess.SubprocessError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(2)
