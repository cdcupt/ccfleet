"""Opt-in protocol smoke with the installed Windows Claude CLI and a loopback fixture.

No model, account, pairing or provider is used. Only fixed test text is exchanged.
"""

from __future__ import annotations

import contextlib
import http.client
import importlib.util
import io
import json
import os
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch


def load():
    spec = importlib.util.spec_from_file_location("fleet", Path(__file__).with_name("ccfleet.py"))
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    return cli


FAKE = "ccf_api_" + "X" * 43
ROUTER = "ccf_or_" + "Z" * 43
PROMPT = "Return the offline Windows receipt."


class Messages(BaseHTTPRequestHandler):
    def log_message(self, *args):
        return

    def reply(self, data, code=200):
        raw = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if (self.path == "/api/gateway/status?slot=slot-test"
                and self.headers.get("Authorization") == "Bearer " + FAKE):
            self.server.events.append("status")
            self.reply({"base_url": self.server.origin, "ready": True, "mode": "sticky",
                        "slots": [{"id": "slot-test", "ready": True}],
                        "key": {"slot_ids": ["slot-test"], "provider": "anthropic"}})
        elif (self.path.startswith("/openrouter/v1/models?")
              and self.headers.get("Authorization") == "Bearer " + ROUTER):
            self.server.events.append("models")
            self.reply({"data": [{"id": "vendor/example", "input_modalities": ["image"]}]})
        else:
            self.reply({}, 404)

    def do_POST(self):
        router = self.path.startswith("/openrouter/")
        expected = ROUTER if router else FAKE
        if self.headers.get("Authorization") != "Bearer " + expected:
            self.server.events.append("wrong auth")
            self.reply({}, 401)
            return
        if router:
            assert self.headers.get("X-CCFleet-Input") == "images"
        else:
            assert self.headers.get("X-CCFleet-Slot") == "slot-test"
        if self.path.split("?")[0] not in ("/v1/messages", "/openrouter/v1/messages"):
            self.reply({}, 404)
            return
        length = int(self.headers["Content-Length"])
        assert 0 < length <= 2_000_000
        data = json.loads(self.rfile.read(length))
        assert PROMPT in json.dumps(data["messages"]) and not data.get("tools")
        if router:
            assert data["model"] == "vendor/example"
        self.server.events.append("openrouter" if router else "gateway")
        block = {"type": "text", "text": "WINDOWS_RECEIPT"}
        message = {"id": "msg_fixture", "type": "message", "role": "assistant",
                   "model": data["model"], "content": [], "stop_reason": None,
                   "stop_sequence": None, "usage": {"input_tokens": 8, "output_tokens": 0}}
        if not data.get("stream"):
            self.reply(dict(message, content=[block], stop_reason="end_turn"))
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for event in [
            {"type": "message_start", "message": message},
            {"type": "content_block_start", "index": 0, "content_block": dict(block, text="")},
            {"type": "content_block_delta", "index": 0,
             "delta": {"type": "text_delta", "text": block["text"]}},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
             "usage": {"output_tokens": 3}},
            {"type": "message_stop"},
        ]:
            self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())


def main():
    cli = load()
    binary = cli.claude_binary()
    original_run = subprocess.run
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "PROGRAMFILES", "COMSPEC",
                                     "PATH", "PATHEXT", "SYSTEMDRIVE") if k in os.environ}
    with tempfile.TemporaryDirectory() as temp, ThreadingHTTPServer(("127.0.0.1", 0),
                                                                   Messages) as server:
        server.events = []
        server.origin = "http://127.0.0.1:" + str(server.server_port)
        env.update({k: temp for k in ("HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP",
                                     "TMP", "CLAUDE_CONFIG_DIR")})
        env.update(CCFLEET_GATEWAY_TOKEN=FAKE, CCFLEET_OPENROUTER_TOKEN=ROUTER,
                   CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", DISABLE_AUTOUPDATER="1",
                   CLAUDE_CODE_MAX_RETRIES="0")
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def capture(argv, **kw):
            assert argv[:len(binary)] == binary
            assert kw["env"]["ANTHROPIC_BASE_URL"].startswith("http://127.0.0.1:")
            assert kw["env"]["ANTHROPIC_BASE_URL"] != server.origin
            assert not {FAKE, ROUTER}.intersection(kw["env"].values())
            assert FAKE not in repr(argv) and ROUTER not in repr(argv)
            assert argv.count("--settings") == 1
            contents = Path(argv[argv.index("--settings") + 1]).read_text()
            assert not any(value in contents for value in (ROUTER, FAKE))
            if "--bare" not in argv:
                argv += ["--no-session-persistence", "--tools", "", "--setting-sources", ""]
            result = original_run(argv, **kw, timeout=45, capture_output=True)
            print("Claude exit", result.returncode, "receipt", b"WINDOWS_RECEIPT" in result.stdout,
                  "events", server.events)
            assert result.returncode == 0 and b"WINDOWS_RECEIPT" in result.stdout
            return result

        def connect():
            return http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)

        try:
            with patch.object(cli, "connection", connect), \
                    patch.dict(os.environ, env, clear=True), \
                    patch.object(cli, "ORIGIN", server.origin), \
                    patch.object(cli, "claude_binary", return_value=binary), \
                    patch.object(subprocess, "run", capture), \
                    contextlib.redirect_stderr(io.StringIO()):
                for mode in (["--bare"], []):
                    for command in (["claude", "--slot", "slot-test"], ["openrouter-images"]):
                        flags = [*command, "--project", temp, *mode, "-p", PROMPT]
                        assert cli.run(flags) == 0
        finally:
            server.shutdown()
        assert server.events == ["status", "gateway", "models", "openrouter"] * 2
    print("PASS: native CLI, fixed synthetic messages, both Windows routes")


if __name__ == "__main__":
    main()
