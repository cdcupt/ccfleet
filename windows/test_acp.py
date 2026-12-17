"""Drive the exact zipapp over ACP stdio using a loopback Messages fixture."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

FIXTURE = "ccf_api_" + "X" * 43
# Only the test loader can substitute the upstream. No such switch ships in the client.
CHILD = """
import http.client,sys,zipimport
path, port = sys.argv[1:]
sys.path.insert(0, path)
app = {"__name__": "fixture"}
exec(zipimport.zipimporter(path).get_code("__main__"), app)
app["ORIGIN"] = "http://127.0.0.1:" + port
app["connection"] = lambda: http.client.HTTPConnection("127.0.0.1", int(port), timeout=10)
sys.argv = [path, "acp", "--model", "fleet-gemini", "--slot", "slot-demo"]
sys.exit(app["main"]())
"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, value):
        data = json.dumps(value).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        assert self.path == "/api/gateway/status?slot=slot-demo"
        assert self.headers.get("Authorization") == "Bearer " + FIXTURE
        self.reply({"base_url": f"http://127.0.0.1:{self.server.server_port}", "ready": True,
                    "mode": "priority", "key": {"slot_ids": ["slot-demo"]},
                    "slots": [{"id": "slot-demo", "ready": True}],
                    "api_models": [{"id": "fleet-gemini"}]})

    def do_POST(self):
        assert self.path == "/v1/messages"
        assert self.headers.get("Authorization") == "Bearer " + FIXTURE
        assert self.headers.get("X-CCFleet-Slot") == "slot-demo"
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert data["model"] == "fleet-gemini"
        messages = data["messages"]
        self.server.history.append([m["content"] for m in messages])
        self.reply({"type": "message", "role": "assistant", "stop_reason": "end_turn",
                    "content": [{"type": "text", "text": "echo " + messages[-1]["content"]}]})


def check_zip(path):
    env = {n: os.environ[n] for n in ("WINDIR", "SYSTEMROOT", "TEMP", "TMP", "LOCALAPPDATA")
           if n in os.environ}
    env["CCFLEET_GATEWAY_TOKEN"] = FIXTURE
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.history = []
        threading.Thread(target=server.serve_forever, daemon=True).start()
        args = [sys.executable, "-I", "-B", "-c", CHILD, str(path), str(server.server_port)]
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env) as p:
            timer = threading.Timer(25, p.kill)
            timer.start()
            ident = 0

            def call(method, **params):
                nonlocal ident
                ident += 1
                request = {"jsonrpc": "2.0", "id": ident, "method": method, "params": params}
                p.stdin.write(json.dumps(request).encode() + b"\n")
                p.stdin.flush()
                updates = []
                while True:
                    line = p.stdout.readline()
                    assert line and FIXTURE.encode() not in line
                    msg = json.loads(line)
                    if msg.get("id") == ident:
                        return msg, "".join(updates)
                    assert msg["params"]["sessionId"] == params["sessionId"]
                    updates.append(msg["params"]["update"]["content"]["text"])

            def prompt(sid, text):
                msg, result = call("session/prompt", sessionId=sid,
                                   prompt=[{"type": "text", "text": text}])
                assert msg["result"]["stopReason"] == "end_turn"
                return result

            try:
                assert call("initialize", protocolVersion=1)[0]["result"]["protocolVersion"] == 1
                a, b = [call("session/new", cwd=str(Path.cwd()))[0]["result"]["sessionId"]
                        for _ in range(2)]
                assert a != b and "error" in call("session/new", cwd=str(Path.cwd()))[0]
                assert "No file access" in prompt(a, "/access")
                assert prompt(a, "first") == "echo first"
                assert prompt(b, "second") == "echo second"
                call("session/close", sessionId=b)
                assert prompt(a, "third") == "echo third"
                assert server.history == [["first"], ["second"], ["first", "echo first", "third"]]
                p.stdin.close()
                assert p.wait(timeout=5) == 0
            finally:
                timer.cancel()
                server.shutdown()
    print("PASS: zipapp stdio ACP, two sessions, capacity, local access status and history")


if __name__ == "__main__":
    check_zip(Path(sys.argv[1]).resolve(strict=True))
