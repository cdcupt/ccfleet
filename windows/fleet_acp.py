"""Text-only ACP v1 adapter for an explicitly granted, API-billed Fleet model.

No desktop pairing, access to project files, command runner or auth prompts on stdio.
"""

from __future__ import annotations

import contextlib
import http.client
import json
import secrets
import socket
import threading
from pathlib import Path

MAX = 512 * 1024


class Invalid(Exception):
    pass


def require(condition):
    if not condition:
        raise Invalid


def message(channel, model, session, key, slot, history):
    headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json",
               "Anthropic-Version": "2023-06-01", "X-CCFleet-Session": session,
               "Accept": "application/json", "Accept-Encoding": "identity"}
    if slot:
        headers["X-CCFleet-Slot"] = slot
    data = json.dumps({"model": model, "max_tokens": 4096, "stream": False,
                       "messages": history}).encode()
    require(len(data) <= MAX)
    channel.request("POST", "/v1/messages", data, headers)
    response = channel.getresponse()
    require(response.status == 200)
    raw = response.read(MAX + 1)
    require(len(raw) <= MAX)
    result = json.loads(raw.decode("utf-8"))
    require(isinstance(result, dict) and result.get("type") == "message")
    blocks = result.get("content")
    require(isinstance(blocks, list) and blocks)
    for block in blocks:
        require(isinstance(block, dict) and block.get("type") == "text"
                and isinstance(block.get("text"), str))
    return "".join(block["text"] for block in blocks), result.get("stop_reason")


def cancel(session):
    channel = session.pop("channel", None)
    if channel is not None:
        with contextlib.suppress(OSError):
            if channel.sock:
                channel.sock.shutdown(socket.SHUT_RDWR)
        channel.close()


class Adapter:
    def __init__(self, model, key, slot, connection, output, version):
        self.model = model
        self.key = key
        self.slot = slot
        self.connect = connection
        self.out = output
        self.version = version
        self.sessions = {}
        self.initialized = False
        self.lock = threading.RLock()

    def send(self, **fields):
        data = json.dumps({"jsonrpc": "2.0", **fields}).encode("ascii") + b"\n"
        self.out.write(data)
        self.out.flush()

    def error(self, ident, text, code=-32602):
        self.send(id=ident, error={"code": code, "message": text})

    def answer(self, sid, ident, text, stop="end_turn"):
        self.send(method="session/update", params={"sessionId": sid, "update": {
            "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}}})
        self.send(id=ident, result={"stopReason": stop})

    def worker(self, sid, ident, history, conn):
        result = None
        try:
            result = message(conn, self.model, sid, self.key, self.slot, history)
        except (OSError, ValueError, Invalid, RecursionError, http.client.HTTPException):
            pass
        finally:
            conn.close()
        with self.lock:
            session = self.sessions.get(sid)
            if not session or session.get("channel") is not conn:
                return
            session.pop("channel")
            if not result:
                self.error(ident, "Fleet request failed. No prompt was replayed.", -32603)
                return
            text, stop = result
            history.append({"role": "assistant", "content": text})
            session["history"] = history
            self.answer(sid, ident, text, "max_tokens" if stop == "max_tokens" else "end_turn")

    def process(self, request):
        require(isinstance(request, dict) and request.get("jsonrpc") == "2.0")
        ident = request.get("id")
        method = request.get("method")
        args = request.get("params", {})
        require(isinstance(args, dict) and isinstance(method, str))
        sid = args.get("sessionId")
        session = self.sessions.get(sid) if isinstance(sid, str) else None
        if ident is None:
            if method == "session/cancel" and session and "channel" in session:
                cancel(session)
                self.send(id=session["request"], result={"stopReason": "cancelled"})
            return
        require(type(ident) in (str, int))
        if method == "initialize":
            require(not self.initialized and type(args.get("protocolVersion")) is int
                    and args["protocolVersion"] >= 1)
            self.initialized = True
            self.send(id=ident, result={"protocolVersion": 1, "authMethods": [],
                                        "agentCapabilities": {"sessionCapabilities": {"close": {}}},
                                        "agentInfo": {"name": "ccfleet-windows",
                                                      "title": f"Fleet API · {self.model}",
                                                      "version": self.version}})
            return
        require(self.initialized)
        if method == "session/new":
            if len(self.sessions) == 2:
                self.error(ident, "Two API sessions are active. Close one to continue.", -32603)
                return
            cwd = args.get("cwd")
            require(isinstance(cwd, str) and Path(cwd).is_absolute()
                    and not args.get("mcpServers"))
            sid = secrets.token_hex(16)
            self.sessions[sid] = {"cwd": cwd, "history": []}
            self.send(id=ident, result={"sessionId": sid, "models": {
                "currentModelId": self.model,
                "availableModels": [{"modelId": self.model, "name": self.model}]}})
            return
        require(session)
        if method == "session/close":
            if "channel" in session:
                cancel(session)
                self.send(id=session["request"], result={"stopReason": "cancelled"})
            del self.sessions[sid]
            self.send(id=ident, result={})
            return
        if method == "session/set_model":
            require(args.get("modelId") in (self.model, "default"))
            self.send(id=ident, result={})
            return
        if method != "session/prompt":
            self.error(ident, "Method unavailable.", -32601)
            return
        require("channel" not in session)
        blocks = args.get("prompt")
        require(isinstance(blocks, list) and blocks
                and all(isinstance(b, dict) and b.get("type") == "text"
                        and isinstance(b.get("text"), str) for b in blocks))
        text = "\n".join(b["text"] for b in blocks)
        require(text.strip())
        if text.startswith("/"):
            if text.strip() == "/workspace":
                self.answer(sid, ident, "Editor folder (text only): " + session["cwd"])
            else:
                self.answer(sid, ident, f"{self.model} uses the billed Fleet API. "
                            "No file access, local skills or shell. Send plain text.")
            return
        history = session["history"] + [{"role": "user", "content": text}]
        if len(history) > 128 or len(json.dumps(history)) > MAX - 1024:
            self.error(ident, "Session context full. Start a new thread.")
            return
        conn = self.connect()
        session.update(channel=conn, request=ident)
        threading.Thread(target=self.worker, args=(sid, ident, history, conn), daemon=True).start()

    def serve(self, stream):
        try:
            while True:
                line = stream.readline(MAX + 1)
                if not line:
                    return 0
                if len(line) > MAX:
                    return 1
                with self.lock:
                    ident = None
                    try:
                        msg = json.loads(line.decode("utf-8"))
                        if isinstance(msg, dict) and type(msg.get("id")) in (int, str):
                            ident = msg["id"]
                        self.process(msg)
                    except (ValueError, Invalid, RecursionError):
                        self.error(ident, "Invalid request. This Fleet API adapter accepts text.")
        finally:
            with self.lock:
                for session in self.sessions.values():
                    cancel(session)
                self.sessions.clear()
