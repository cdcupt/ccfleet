#!/usr/bin/env python3
"""Test Antigravity Desktop over Fleet's paired, synthetic Gemini preview route on macOS."""

from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import runpy
import secrets
import subprocess
import sys
import tempfile
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ccfleet_agent import gemini_preview as preview  # noqa: E402

PROMPT = "Run the CC Fleet preview with its disposable test file."


class DesktopPreview:
    def __init__(self, project, nonce, command):
        self.project = project
        self.nonce = nonce
        self.file = project / preview.PROOF
        self.marker = "ccfleet-input-" + secrets.token_hex(20)
        self.file.write_text(self.marker)
        self.command = command
        self.transport = None
        self.turn = 0
        self.failed = False

    def close(self):
        if self.transport is not None:
            preview._terminate(self.transport)
            self.transport.stdin.close()
            self.transport.stdout.close()

    def reply(self, path, body):
        contents = body.get("contents", [])
        tools = {decl.get("name") for tool in body.get("tools", [])
                 for decl in tool.get("functionDeclarations", [])}
        if not {"read_file", "edit_file"} <= tools or not any(
            PROMPT in text for text in preview.strings(contents)
        ):
            # Desktop also sends title-generation requests to the gateway.
            return {"text": "Fleet desktop preview"}
        if self.failed or self.turn >= 3:
            raise ValueError("start a fresh preview to run another test")
        if self.transport is None:
            self.transport = preview._connect(self.command, {
                "version": 1, "nonce": self.nonce, "file": str(self.file),
            })
        # Send only the proof of the previous step to the fixed slot fixture.
        parts = []
        if self.turn == 1:
            outcomes = [part.get("functionResponse", {}) for content in contents
                        for part in content.get("parts", [])]
            if not any(self.marker in value for value in preview.strings(outcomes)):
                raise ValueError("desktop did not return the expected file contents")
            parts.append({"functionResponse": {"response": {"proof": self.marker}}})
        if self.turn == 2 and self.file.read_text().strip() != "ccfleet-edited-" + self.nonce:
            raise ValueError("desktop did not apply the expected edit")
        preview.send(self.transport.stdin, {"path": path, "body": {"contents": [{"parts": parts}]}})
        reply = preview.receive(self.transport.stdout)
        if not preview._allowed_reply(reply, self.turn, self.file, self.marker, self.nonce):
            raise ValueError("unexpected slot fixture reply")
        self.turn += 1
        return reply["candidates"][0]["content"]["parts"][0]


def handler(session, key):
    class Handler(BaseHTTPRequestHandler):
        timeout = 10

        def log_message(self, *_):
            pass

        def do_POST(self):
            self.connection.settimeout(10)
            path = urlsplit(self.path)
            credentials = self.headers.get_all("Authorization", [])
            lengths = self.headers.get_all("Content-Length", [])
            if (self.headers.get_all("Host", []) != [f"127.0.0.1:{self.server.server_port}"]
                    or self.headers.get("Origin") or self.headers.get("Transfer-Encoding")
                    or len(credentials) != 1
                    or not hmac.compare_digest(credentials[0], "Bearer " + key)
                    or len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,7}", lengths[0])
                    or not 0 < int(lengths[0]) <= preview.LIMIT):
                self.send_error(403)
                return
            if not preview.ROUTE.fullmatch(path.path) or path.query not in ("", "alt=sse"):
                self.send_error(404)
                return
            try:
                body = json.loads(preview._read(self.rfile, int(lengths[0])))
                part = session.reply(path.path, body)
            except (AttributeError, TypeError, OSError, EOFError, ValueError, RecursionError):
                session.failed = True
                self.send_error(502)
                return
            data = {"candidates": [{"index": 0, "finishReason": "STOP",
                                    "content": {"role": "model", "parts": [part]}}]}
            payload = b"data: " + json.dumps(data).encode() + b"\n\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
    return Handler


def run(app, slot):
    # The signed vendor application gets an isolated profile and an ephemeral local fixture key.
    app = app.resolve(strict=True)
    subprocess.run(["/usr/bin/codesign", "--verify", "--strict", "-R",
                    '=anchor apple generic and identifier "com.google.antigravity" and '
                    'certificate leaf[subject.OU] = "EQHXZ8M8AV"', str(app)], check=True)
    cli = runpy.run_path(str(ROOT / "laptop/ccfleet"))
    with cli["gemini_profile"]():
        device = cli["choose_device"](cli["load_config"](), slot)
        command = cli["ssh_transport_command"](device, tty=False, fleet_only=True)
        run_fixture(app, command)


def run_fixture(app, command):
    with tempfile.TemporaryDirectory(prefix="ccfleet-desktop-preview-") as temp:
        root = Path(temp).resolve()
        nonce, key = secrets.token_hex(16), secrets.token_urlsafe(32)
        project = root / (".ccfleet-preview-" + nonce)
        home, scratch = root / "home", root / "tmp"
        for folder in (project, home, scratch):
            folder.mkdir(mode=0o700)
        session = DesktopPreview(project, nonce, [*command, "ccfleet-gemini-preview-v1"])
        try:
            with HTTPServer(("127.0.0.1", 0), handler(session, key)) as server:
                server.timeout = 0.5
                env = {k: os.environ[k] for k in ("PATH", "LANG", "USER", "LOGNAME")
                       if k in os.environ}
                env.update(HOME=str(home), CFFIXED_USER_HOME=str(home),
                           XDG_CONFIG_HOME=str(home / ".config"),
                           XDG_DATA_HOME=str(home / ".local/share"),
                           GEMINI_HOME=str(home / ".gemini"), TMPDIR=str(scratch),
                           AGY_LLM_GATEWAY_URL=f"http://127.0.0.1:{server.server_port}",
                           AGY_LLM_GATEWAY_API_KEY=key, AGY_LLM_GATEWAY_WIRE_PROTOCOL="genai",
                           AGY_LLM_GATEWAY_MODELS="gemini-3.8-flash",
                           NO_PROXY="127.0.0.1,localhost")
                with subprocess.Popen([str(app / "Contents/MacOS/Antigravity"),
                                       "--user-data-dir=" + str(root / "ui")], env=env, cwd=root,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as gui:
                    try:
                        print("In the new Antigravity chat, enter:", PROMPT, flush=True)
                        print("Allow the read and edit of this disposable file once:", session.file,
                              flush=True)
                        deadline = time.monotonic() + 240
                        while gui.poll() is None and session.turn < 3 and not session.failed:
                            if time.monotonic() > deadline:
                                raise TimeoutError("desktop preview timed out")
                            server.handle_request()
                        if session.turn != 3:
                            raise ValueError("desktop preview did not finish the three slot steps")
                        print("Verified the paired slot response and the edit on this Mac. "
                              "The preview made zero Google model calls.", flush=True)
                        print("Close this test window to finish.", flush=True)
                        try:
                            gui.wait(timeout=300)
                        except subprocess.TimeoutExpired:
                            pass
                    finally:
                        if gui.poll() is None:
                            gui.terminate()
                            try:
                                gui.wait(timeout=8)
                            except subprocess.TimeoutExpired:
                                gui.kill()
        finally:
            session.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path, default=Path("/Applications/Antigravity.app"))
    parser.add_argument("--slot", default="")
    args = parser.parse_args()
    try:
        run(args.app, args.slot)
    except (OSError, ValueError, subprocess.SubprocessError, RuntimeError) as exc:
        sys.exit(f"Desktop preview stopped: {exc}")
