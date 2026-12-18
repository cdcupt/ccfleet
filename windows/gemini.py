"""Interactive Windows terminal and ACP v1 over the Fleet editor protocol."""

from __future__ import annotations

import contextlib
import difflib
import http.client
import json
import os
import queue
import re
import secrets
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

from gemini_link import Link, Problem, decode, pair, proxy, require, start
from gemini_project import SKILL, Project, display

FAILURES = (
    OSError,
    EOFError,
    ValueError,
    RecursionError,
    subprocess.SubprocessError,
    http.client.HTTPException,
)
DECLINED = "Local action unavailable, changed or declined."
LIMIT = 1024 * 1024


class InputProblem(Problem):
    """A local input error that leaves the connection usable."""


class Session:
    def __init__(self, cli, cwd, output, confirm, progress=None):
        self.cli = cli
        self.id = secrets.token_hex(16)
        self.project = None if cwd == str(Path.home()) else Project(cwd)
        self.output, self.confirm = output, confirm
        self.progress = progress
        self.active_tools = {}
        self.activity = deque(maxlen=32)
        self.link = None
        self.busy = False
        self.closed = threading.Event()
        self.cancel = threading.Event()
        self.model = None
        self.models = []
        self.number = 0
        self.shell = self.tagged = False
        self.turn = None
        self.lock = threading.Lock()
        self.edits = {}
        self.current_tool = None

    def stopped(self):
        return self.closed.is_set() or self.cancel.is_set()

    def connect(self, timeout=420):
        self.link = Link(start(self.cli))
        require(not self.closed.is_set())
        self.link.send({"type": "open", "version": 1})
        ready = self.link.get(timeout, opening=True)
        model = ready.get("model")
        options = ready.get("models") or [model]
        require(
            ready.get("type") == "ready"
            and isinstance(options, list)
            and 1 <= len(options) <= 256
            and model in options
            and all(
                isinstance(m, str) and re.fullmatch(r"gemini-[a-z0-9.-]{1,80}", m) for m in options
            )
            and len(set(options)) == len(options)
        )
        self.models, self.model = options, model
        caps = ready.get("capabilities", {})
        require(isinstance(caps, dict))
        self.shell = caps.get("projectShell") is True
        self.tagged = caps.get("cancelTurn") is True
        return {
            "sessionId": self.id,
            "configOptions": self.config(),
            "models": {
                "currentModelId": model,
                "availableModels": [{"modelId": m, "name": m} for m in options],
            },
        }

    def config(self):
        return [
            {
                "id": "model",
                "name": "Model",
                "category": "model",
                "type": "select",
                "currentValue": self.model,
                "options": [{"name": m, "value": m} for m in self.models],
            }
        ]

    def select(self, model):
        if model == "default" or model == self.model:
            return
        if model not in self.models:
            raise InputProblem("Choose an offered Gemini model. Use /model to list them.")
        self.link.send({"type": "set_model", "model": model})
        reply = self.link.get(90)
        require(
            reply.get("type") == "model" and reply.get("model") == model and "error" not in reply,
            "Model change declined.",
        )
        self.model = model
        self.output(self, "config_option_update", configOptions=self.config())

    def say(self, text):
        for i in range(0, len(text), 16384):
            if not self.stopped():
                self.output(
                    self,
                    "agent_message_chunk",
                    content={"type": "text", "text": text[i : i + 16384]},
                )

    def announce(self):
        items = [
            {"name": name, "description": desc}
            for name, desc in (
                ("workspace", "Show the local Windows folder"),
                ("skills", "List project skills"),
                ("access", "Check Windows project capabilities"),
                ("model", "List or change model"),
                ("activity", "Show recent local operations from the last model turn"),
                ("files", "Count visible files and folders locally, without a model request"),
            )
        ]
        if self.project:
            items.extend(
                {"name": "$" + name, "description": "Use a local project skill"}
                for name in self.project.skills()
            )
        self.output(self, "available_commands_update", availableCommands=items)

    def prepare(self, text):
        require(
            isinstance(text, str) and text.strip() and len(text.encode()) <= 65536,
            "Enter a text prompt up to 64 KiB.",
        )
        parts = text.split(maxsplit=1)
        first = parts[0]
        project = self.project
        if first == "/model":
            if len(parts) == 2:
                self.select(parts[1].strip())
            self.say("Current: " + self.model + "\nAvailable: " + ", ".join(self.models))
        elif project is None:
            self.say(
                "No project is open. In T3, start a thread in a specific Windows folder. "
                "In PowerShell, use /exit, change to the project and run ccfleet gemini."
            )
        elif first == "/activity":
            self.say(
                "Last model turn · up to 32 local operations\n\n"
                + ("\n".join("    " + row for row in self.activity) or "No local operations.")
            )
        elif first == "/files":
            path = parts[1].strip() if len(parts) > 1 else "."
            try:
                entries, limited = project.scan(path)
            except (Problem, OSError):
                self.say("Choose a readable project-relative folder, for example /files src.")
                return None
            folders = sum(item.endswith("/") for item in entries)
            self.say(
                f"Visible project entries (non-recursive) · Files {len(entries) - folders} · "
                f"Folders {folders}."
                + (" Partial count. Scan limit reached." if limited else "")
            )
        elif first == "/workspace":
            self.say(f"Windows project: {project.root}\nOpen a new thread to change folders.")
        elif first == "/access":
            self.say(
                f"Windows project: {project.root}\nProject reads enabled. "
                "Edits and test runs require approval. PowerShell: "
                + (
                    "ask every time (not sandboxed)."
                    if self.shell
                    else "not advertised by the paired service."
                )
            )
        elif first == "/skills":
            self.announce()
            self.say(
                "Windows project skills: "
                + (
                    ", ".join("$" + n for n in project.skills())
                    or "none. Use skills/<name>/SKILL.md in this project."
                )
            )
        else:
            name = first.removeprefix("/")
            if name.startswith("$") and SKILL.fullmatch(name[1:]):
                if name[1:] not in project.skills():
                    raise InputProblem("Unknown project skill. Try /skills.")
                text = (
                    f"Read skills/{name[1:]}/SKILL.md with client_view_file. Apply it within "
                    "the existing approvals. Stop if unavailable.\n"
                    + (parts[1] if len(parts) == 2 else "Describe this skill.")
                )
            text = (
                "Connected project tools run locally on Windows. Use relative paths with / "
                "and Windows PowerShell commands. Ask before making changes.\n" + text
            )
            require(len(text.encode()) <= 65536, "Shorten the prompt.")
            return text
        return None

    def prompt(self, text):
        text = self.prepare(text)
        if text is None:
            return "end_turn"
        self.activity.clear()
        msg = {"type": "prompt", "text": text}
        if self.shell:
            msg["projectShell"] = True
        with self.lock:
            if self.stopped():
                return "cancelled"
            if self.tagged:
                self.number += 1
                self.turn = msg["turn"] = self.number
            self.link.send(msg)
        # ACP has its own turn lifecycle. Only actual operations are tool calls.
        try:
            if self.progress:
                self.progress(f"Waiting for {self.model}")
            return self.receive()
        finally:
            for pending in self.edits.values():
                self.finish(pending, False, "Edit was not written.")
            self.edits.clear()
            self.active_tools.clear()
            self.project.pending.clear()
            with self.lock:
                self.turn = None

    def receive(self):
        seen = set()
        started = last = time.monotonic()
        while not self.closed.is_set():
            msg = self.link.get()
            event = msg.get("type")
            if event in ("end", "progress"):
                if self.tagged:
                    require(type(msg.get("turn")) is int and msg["turn"] == self.turn)
                if event == "progress":
                    now = time.monotonic()
                    if self.progress and now - last >= 3:
                        self.progress(f"Gemini active · {int(now - started)}s elapsed")
                        last = now
                    continue
                if self.stopped():
                    return "cancelled"
                reason = msg.get("reason")
                return (
                    reason
                    if reason in ("end_turn", "cancelled", "max_tokens", "max_turn_requests")
                    else "refusal"
                )
            if event == "text":
                require(isinstance(msg.get("text"), str))
                self.say(msg["text"])
                continue
            ident = msg.get("id")
            require(
                event == "request"
                and type(ident) is int
                and ident > 0
                and ident not in seen
                and len(seen) < 4096
            )
            seen.add(ident)
            response = {"type": "response", "id": ident}
            try:
                response["result"] = self.action(msg)
            except (Problem, *FAILURES):
                response["error"] = DECLINED
            if self.stopped():
                response = {"type": "response", "id": ident, "error": "Cancelled."}
            self.link.send(response)
        return "cancelled"

    def start_tool(self, **tool):
        self.current_tool = secrets.token_hex(16)
        tool["toolCallId"] = self.current_tool
        # Keep the operation identity, never the edit diff or file contents.
        self.active_tools[self.current_tool] = {
            k: tool[k] for k in ("kind", "title", "rawInput") if k in tool
        }
        self.output(self, "tool_call", **tool)
        return tool

    def finish(self, ident, ok, text="", **extra):
        operation = self.active_tools.pop(ident)
        command = operation.get("rawInput", {}).get("command")
        label = "PowerShell: " + command if command else operation["title"]
        detail = text.partition("\n")[0] or ("Completed" if ok else "Failed")
        self.activity.append(label + " · " + detail)
        if command:
            operation["title"] = label
        if text:
            extra["content"] = [{"type": "content", "content": {"type": "text", "text": text}}]
        self.output(
            self,
            "tool_call_update",
            toolCallId=ident,
            status="completed" if ok else "failed",
            **operation,
            **extra,
        )

    def action(self, msg):
        op = msg.get("op")
        path = msg.get("path")
        self.current_tool = None
        self.declined = False
        if op in ("list", "read") and isinstance(path, str) and len(path) < 1024:
            title = ("List " if op == "list" else "Read ") + display(path)
            self.start_tool(
                title=title,
                status="in_progress",
                kind="search" if op == "list" else "read",
                rawInput={"path": display(path)},
            )
        elif op in ("write", "approve") and isinstance(path, str):
            prev = self.edits.pop(path, None)
            if op == "write":
                self.current_tool = prev
            elif prev:
                self.finish(prev, False, "Superseded before writing.")
        try:
            result = self.project.action(msg, self.ask, self.cli, self.stopped, self.shell)
        except (Problem, *FAILURES):
            if self.current_tool:
                reason = (
                    "Declined."
                    if self.declined
                    else "File changed or became unavailable."
                    if op == "write"
                    else "Protected, invalid or unavailable local operation."
                )
                self.finish(self.current_tool, False, "Cancelled." if self.stopped() else reason)
            raise
        if self.current_tool:
            if op == "approve" and result:
                self.edits[path] = self.current_tool
            elif op in ("shell", "test"):
                self.finish(
                    self.current_tool,
                    result["exit"] == 0,
                    f"Exit {result['exit']}\n{result['output']}",
                    # Keep the Fleet wire unchanged. T3 reads exitCode from ACP rawOutput.
                    rawOutput={**result, "exitCode": result["exit"]},
                )
            else:
                summary = (
                    f"{len(result)} entries"
                    if op == "list"
                    else f"{len(result.encode())} bytes"
                    if op == "read"
                    else "Declined."
                    if not result
                    else "Saved locally."
                )
                self.finish(self.current_tool, result is not False, summary)
        return result

    def ask(self, title, kind, path, diff):
        if self.stopped():
            return False
        tool = {
            "title": title,
            "kind": kind,
            "status": "pending",
            "locations": [{"path": str(path)}],
        }
        if diff is not None:
            tool["content"] = [diff]
        elif kind == "execute":
            tool["rawInput"] = {"command": title.split(": ", 1)[1], "cwd": str(path)}
            tool["content"] = [{"type": "content", "content": {"type": "text", "text": title}}]
        tool = self.start_tool(**tool)
        if not self.confirm(self, tool) or self.stopped():
            self.declined = True
            return False
        self.output(self, "tool_call_update", toolCallId=self.current_tool, status="in_progress")
        return True

    def interrupt(self):
        self.cancel.set()
        with self.lock:
            if self.turn is not None:
                with contextlib.suppress(OSError, EOFError):
                    self.link.send({"type": "cancel", "turn": self.turn})
            elif not self.tagged:
                self.close()

    def close(self):
        self.closed.set()
        if self.link:
            with contextlib.suppress(OSError, EOFError, ValueError):
                self.link.send({"type": "close"})
            self.link.close()


class Bridge:
    def __init__(self, cli):
        self.cli = cli
        self.lock = threading.RLock()
        self.pending = {}
        self.sessions = {}
        self.initialized = False

    def send(self, **fields):
        with self.lock:
            data = json.dumps({"jsonrpc": "2.0", **fields}, allow_nan=False).encode()
            sys.stdout.buffer.write(data + b"\n")
            sys.stdout.buffer.flush()

    def error(self, ident, message):
        self.send(id=ident, error={"code": -32603, "message": message})

    def update(self, session, event, **fields):
        if (
            not session.stopped()
            or event == "tool_call_update"
            and fields.get("status") == "failed"
        ):
            self.send(
                method="session/update",
                params={"sessionId": session.id, "update": {"sessionUpdate": event, **fields}},
            )

    def confirm(self, session, tool):
        ident = "permission-" + secrets.token_hex(16)
        reply = queue.Queue(1)
        with self.lock:
            self.pending[ident] = reply
            self.send(
                method="session/request_permission",
                id=ident,
                params={
                    "sessionId": session.id,
                    "toolCall": tool,
                    "options": [
                        {"optionId": "allow", "kind": "allow_once", "name": "Allow once"},
                        {"optionId": "deny", "kind": "reject_once", "name": "Decline"},
                    ],
                },
            )
        try:
            for _ in range(2360):
                if session.stopped() or session.link.process.poll() is not None:
                    break
                try:
                    return reply.get(timeout=0.25)
                except queue.Empty:
                    continue
            return False
        finally:
            with self.lock:
                self.pending.pop(ident, None)

    def work(self, session, ident, method, params):
        error = result = None
        # New sessions reserve capacity before the worker starts. Only a completed
        # handshake can keep that reservation, including on local Windows errors.
        discard = method == "session/new"
        try:
            if method == "session/new":
                # Return a useful ACP error before T3's 90-second startup deadline.
                result = session.connect(timeout=75)
                discard = False
            elif method == "session/prompt":
                blocks = params.get("prompt")
                require(
                    isinstance(blocks, list)
                    and blocks
                    and all(
                        isinstance(b, dict)
                        and b.get("type") == "text"
                        and isinstance(b.get("text"), str)
                        for b in blocks
                    ),
                    "Send a text prompt for this project.",
                )
                result = {"stopReason": session.prompt("\n".join(b["text"] for b in blocks))}
            elif method == "session/set_model":
                session.select(params.get("modelId"))
                result = {}
            else:
                require(params.get("configId") == "model", "Only the model can be changed.")
                session.select(params.get("value"))
                result = {"configOptions": session.config()}
        except self.cli.Error as exc:
            # The CLI exposes only fixed, display-safe errors, never subprocess data.
            error = str(exc)
        except Problem as exc:
            error = str(exc)
            discard = discard or error.startswith(
                ("Fleet ", "Invalid Fleet", "The Gemini service")
            )
        except FAILURES:
            discard = True
            error = "Gemini connection interrupted. Check local changes. No prompt was replayed."
        finally:
            with self.lock:
                session.busy = False
                if discard or session.closed.is_set():
                    self.sessions.pop(session.id, None)
                if session.stopped() and method == "session/prompt":
                    self.send(id=ident, result={"stopReason": "cancelled"})
                elif error or session.closed.is_set() or result is None:
                    self.error(ident, error or "Session closed.")
                else:
                    self.send(id=ident, result=result)
                    if method == "session/new":
                        session.announce()
            if discard or session.closed.is_set():
                session.close()

    def handle(self, msg):
        method, ident, params = msg.get("method"), msg.get("id"), msg.get("params", {})
        require(
            msg.get("jsonrpc") == "2.0"
            and isinstance(params, dict)
            and (ident is None or type(ident) in (int, str))
        )
        if method is None:
            reply = self.pending.pop(ident, None)
            if reply is not None:
                reply.put_nowait(
                    "error" not in msg
                    and msg.get("result")
                    == {"outcome": {"outcome": "selected", "optionId": "allow"}}
                )
            return
        require(isinstance(method, str))
        sid = params.get("sessionId")
        s = self.sessions.get(sid) if isinstance(sid, str) else None
        if method == "session/cancel" and s and s.busy == "session/prompt":
            s.interrupt()
        if ident is None:
            return
        if method == "initialize":
            version = params.get("protocolVersion")
            require(type(version) is int and version >= 1 and not self.initialized)
            self.initialized = True
            self.send(
                id=ident,
                result={
                    "protocolVersion": 1,
                    "agentInfo": {"name": "ccfleet-windows", "version": self.cli.VERSION},
                    "agentCapabilities": {"sessionCapabilities": {"close": {}}},
                    "authMethods": [],
                },
            )
            return
        require(self.initialized, "Initialize ACP first.")
        if method == "session/new":
            require(len(self.sessions) < 2, "Two sessions are already open.")
            s = Session(self.cli, params.get("cwd"), self.update, self.confirm)
            self.sessions[s.id] = s
        elif method == "session/close" and s:
            self.sessions.pop(sid)
            s.close()
            self.send(id=ident, result={})
            return
        else:
            require(
                s
                and method in ("session/prompt", "session/set_model", "session/set_config_option"),
                "Unknown session or method.",
            )
        require(not s.busy, "Session is busy.")
        s.cancel.clear()
        s.busy = method
        try:
            threading.Thread(target=self.work, args=(s, ident, method, params), daemon=True).start()
        except RuntimeError:
            s.busy = False
            if method == "session/new":
                self.sessions.pop(s.id, None)
            raise Problem("Windows could not start a local worker. Retry later.") from None

    def serve(self):
        try:
            while line := sys.stdin.buffer.readline(LIMIT + 1):
                require(len(line) <= LIMIT and line.endswith(b"\n"))
                msg = decode(line)
                with self.lock:
                    try:
                        self.handle(msg)
                    except Problem as exc:
                        self.error(msg.get("id"), str(exc))
                    except FAILURES:
                        self.error(msg.get("id"), "Choose an accessible local project.")
        finally:
            for session in list(self.sessions.values()):
                session.close()
        return 0


def terminal(cli):
    require(sys.stdin.isatty() and sys.stdout.isatty(), "Use --acp for editor connections.")

    def confirm(session, tool):
        for diff in tool.get("content", []):
            if diff["type"] != "diff":
                continue
            print(
                display(
                    "".join(
                        difflib.unified_diff(
                            (diff["oldText"] or "").splitlines(True),
                            diff["newText"].splitlines(True),
                            fromfile="before",
                            tofile="after",
                        )
                    )
                )
            )
        return input(display(tool["title"]) + "\nAllow once? [y/N] ").lower() == "y"

    def show(session, event, **fields):
        if event == "agent_message_chunk":
            print(display(fields["content"]["text"]), end="", flush=True)
        elif event == "tool_call" and fields["status"] == "in_progress":
            print(display(fields["title"]), flush=True)
        elif event == "tool_call_update" and fields.get("content"):
            print(display(fields["content"][0]["content"]["text"]), flush=True)

    s = Session(cli, os.getcwd(), show, confirm, progress=lambda msg: print(msg, flush=True))
    try:
        s.connect()
        print(
            f"Gemini on Windows · {s.model} · "
            "/workspace /skills /access /model /activity /files /exit"
        )
        print("Use trusted projects. Approved commands run as you. Tool results reach Gemini.")
        while True:
            line = input("> ")
            if line.strip() in ("/quit", "/exit"):
                return 0
            if line.strip():
                try:
                    s.prompt(line)
                except InputProblem as exc:
                    print(str(exc))
                    continue
                print()
    finally:
        s.close()


def run(cli, args):
    try:
        if args.command == "pair":
            pair(cli, args.replace)
            return 0
        if args.command == "_gemini_proxy":
            proxy(cli, args.device)
            return 0
        if args.acp:
            return Bridge(cli).serve()
        return terminal(cli)
    except Problem as exc:
        raise cli.Error(str(exc)) from None
