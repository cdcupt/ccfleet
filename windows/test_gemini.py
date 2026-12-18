"""Run the release zipapp over stdio. Only test code provides synthetic upstreams."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from unittest import mock


def modules(path):
    sys.path.insert(0, str(path))
    import gemini_link as link
    import gemini_project as project

    return link, project


def service(path):
    link, _ = modules(path)

    def read():
        return link.receive(sys.stdin.buffer)

    def send(**kw):
        sys.stdout.buffer.write(link.packet(kw))
        sys.stdout.buffer.flush()

    def tool(op, **kw):
        nonlocal seq
        seq += 1
        send(type="request", id=seq, op=op, **kw)
        answer = read()
        assert answer.get("type") == "response" and answer["id"] == seq
        return answer.get("result", "blocked")

    assert read() == {"type": "open", "version": 1}
    send(
        type="ready",
        model="gemini-one",
        models=["gemini-one", "gemini-two"],
        capabilities={"cancelTurn": True, "projectShell": True},
    )
    seq = 0
    while True:
        msg = read()
        if msg["type"] == "close":
            return
        if msg["type"] == "set_model":
            send(type="model", model=msg["model"])
            continue
        assert msg["type"] == "prompt" and msg["projectShell"] is True
        turn = msg["turn"]
        send(type="progress", turn=turn)
        word = msg["text"].splitlines()[-1]
        result = "fixture reply"
        if word == "edit":
            assert "skills/ai-commit/SKILL.md" in msg["text"]
            assert "note.txt" in tool("list", path=".")
            assert tool("read", path="note.txt") == "original"
            assert tool("read", path="skills/ai-commit/SKILL.md") == "skill"
            assert tool("read", path="../private") == "blocked"
            assert tool("read", path=".env") == "blocked"
            assert tool("read", path="note.txt:alias") == "blocked"
            assert tool("write", path="note.txt", content="unapproved") == "blocked"
            assert tool("approve", path="note.txt", content="local change") is True
            assert tool("write", path="note.txt", content="local change") is True
            assert tool("write", path="note.txt", content="local change") == "blocked"
            assert tool("mkdir", path="created") is True
            assert tool("approve", path="untouched.txt", content="rejected") is False
            result = "editor ok"
        if word == "conflict":
            assert tool("approve", path="note.txt", content="proposed") is True
            assert tool("write", path="note.txt", content="proposed") == "blocked"
            result = "conflict ok"
        if word == "command":
            assert tool("shell", command="Write-Output denied") == "blocked"
            data = tool("shell", command="Get-Content -LiteralPath note.txt")
            assert data == {"exit": 0, "output": "changed elsewhere\n"}
            data = tool("shell", command="Write-Output first; Write-Output second")
            assert data == {"exit": 0, "output": "first\nsecond\n"}
            data = tool("shell", command="exit 7")
            assert data["exit"] == 7
            result = "command ok"
        if word == "cancel-approval":
            seq += 1
            send(type="request", id=seq, op="approve", path="choice.txt", content="cancelled")
            assert read() == {"type": "cancel", "turn": turn}
            assert read() == {"type": "response", "id": seq, "error": "Cancelled."}
            send(type="end", reason="cancelled", turn=turn)
            continue
        if word == "accept-approval":
            assert tool("approve", path="choice.txt", content="allowed") is True
            assert tool("write", path="choice.txt", content="allowed") is True
        if word == "cancel":
            send(type="text", text="started")
            assert read() == {"type": "cancel", "turn": turn}
            send(type="end", reason="cancelled", turn=turn)
            continue
        send(type="text", text=result)
        send(type="end", reason="end_turn", turn=turn)


def child(path):
    link, _ = modules(path)

    def spawn(cli):
        if os.name == "nt":
            data, _ = link.profile(cli)
            assert data["workspace_only"] is True
        return subprocess.Popen(
            [sys.executable, "-I", __file__, "server", str(path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )

    import runpy

    link.start = spawn
    sys.argv = [str(path), "gemini", "--acp"]
    runpy.run_path(str(path), run_name="__main__")


def drive(path, root):
    folder = root / "local project \u6d4b\u8bd5"
    (folder / "skills/ai-commit").mkdir(parents=True)
    (folder / "skills/ai-commit/SKILL.md").write_text("skill")
    note = folder / "note.txt"
    note.write_text("original")
    env = {**os.environ, "LOCALAPPDATA": str(root / "profile")}
    with subprocess.Popen(
        [sys.executable, "-I", __file__, "client", str(path)],
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as client:
        seq = 0
        events = []
        calls = {}
        approvals = []

        def send(**kw):
            client.stdin.write(json.dumps({"jsonrpc": "2.0", **kw}).encode() + b"\n")
            client.stdin.flush()

        def request(method, **kw):
            nonlocal seq
            seq += 1
            send(id=seq, method=method, params=kw)
            text = ""
            while True:
                data = client.stdout.readline()
                assert data, "unexpected ACP shutdown"
                m = json.loads(data)
                if m.get("id") == seq:
                    return m, text
                args = m["params"]
                if m.get("method") == "session/request_permission":
                    t = args["toolCall"]
                    assert t["toolCallId"] in calls and calls[t["toolCallId"]] == "pending"
                    approvals.append(t["title"])
                    if t["kind"] == "edit" and t["content"][0]["newText"] == "proposed":
                        note.write_text("changed elsewhere")
                    choice = (
                        "deny" if any(k in t["title"] for k in ("untouched", "denied")) else "allow"
                    )
                    send(
                        id=m["id"], result={"outcome": {"outcome": "selected", "optionId": choice}}
                    )
                    continue
                assert m["method"] == "session/update"
                u = args["update"]
                events.append(u)
                if u["sessionUpdate"] == "agent_message_chunk":
                    text += u["content"]["text"]
                    if text == "started":
                        send(method="session/cancel", params={"sessionId": args["sessionId"]})
                if "toolCallId" in u:
                    ident = u["toolCallId"]
                    assert (ident not in calls) == (u["sessionUpdate"] == "tool_call")
                    assert calls.get(ident) not in ("failed", "completed")
                    calls[ident] = u["status"]

        def prompt(sid, text):
            m, body = request(
                "session/prompt", sessionId=sid, prompt=[{"type": "text", "text": text}]
            )
            assert "result" in m, m.get("error")
            assert m["result"]["stopReason"] == ("cancelled" if text == "cancel" else "end_turn")
            return body

        try:
            assert "error" in request("initialize", protocolVersion=True)[0]
            assert request("initialize", protocolVersion=1)[0]["result"]["protocolVersion"] == 1
            a, b = [
                request("session/new", cwd=str(folder), mcpServers=[])[0]["result"]["sessionId"]
                for _ in range(2)
            ]
            assert a != b and "error" in request("session/new", cwd=str(folder))[0]
            assert "Files 1 · Folders 1" in prompt(a, "/files")
            assert "Files 1 · Folders 0" in prompt(a, "/files skills/ai-commit")
            assert "project-relative" in prompt(a, "/files ..")
            assert str(folder) in prompt(a, "/workspace")
            assert "PowerShell" in prompt(a, "/access")
            assert "$ai-commit" in prompt(a, "/skills")
            assert (
                request(
                    "session/set_config_option", sessionId=a, configId="model", value="gemini-two"
                )[0]["result"]["configOptions"][0]["currentValue"]
                == "gemini-two"
            )
            assert "Current: gemini-one" in prompt(b, "/model")
            assert "editor ok" in prompt(a, "$ai-commit edit")
            assert "Read note.txt" in prompt(a, "/activity")
            assert "No local operations" in prompt(b, "/activity")
            assert note.read_text() == "local change" and (folder / "created").is_dir()
            assert not (folder / "untouched.txt").exists()
            assert "conflict ok" in prompt(a, "conflict")
            assert note.read_text() == "changed elsewhere"
            if os.name == "nt":
                assert "command ok" in prompt(a, "command")
                finished = {
                    u["rawInput"]["command"]: u for u in events if "rawOutput" in u
                }
                failed = finished["exit 7"]
                assert failed["status"] == "failed" and failed["kind"] == "execute"
                assert failed["rawOutput"]["exit"] == failed["rawOutput"]["exitCode"] == 7
                read = finished["Get-Content -LiteralPath note.txt"]
                assert read["status"] == "completed" and read["rawOutput"]["exitCode"] == 0
                assert read["rawOutput"]["output"] == "changed elsewhere\n"
                assert "Get-Content" in read["title"]
                activity = prompt(a, "/activity")
                assert "Write-Output denied · Declined." in activity
                assert "exit 7 · Exit 7" in activity and "changed elsewhere" not in activity
                assert "Read note.txt" not in activity
            assert prompt(a, "cancel") == "started"
            before = len(calls)
            assert prompt(b, "check") == "fixture reply"
            assert len(calls) == before
            assert not any(
                u.get("title", "").startswith(("Gemini request", "Waiting for", "Receiving Gemini"))
                for u in events
            )
            assert all(status in ("completed", "failed") for status in calls.values())
            assert any(u.get("title") == "Read note.txt" for u in events)
            for sid in (a, b):
                assert request("session/close", sessionId=sid)[0]["result"] == {}
            client.stdin.close()
            assert client.wait(timeout=10) == 0
            assert not client.stderr.read()
            print(
                "PASS: ACP stdio, two threads, local edits, conflicts, command events, cancel",
                len(calls),
                "tool calls",
                len(approvals),
                "approval requests",
            )
        finally:
            if client.poll() is None:
                client.kill()


def proxy_test(cli, link, root, profile):
    data, directory = profile
    script = root / "proxy test.py"
    script.write_text("""import sys,pathlib
assert sys.argv[1]=='_gemini_proxy'
sys.stdout.buffer.write(b'SSH-2.0-TestFixture\\r\\n')
sys.stdout.buffer.flush()
assert sys.stdin.buffer.readline().startswith(b'SSH-2.0-')
pathlib.Path('banner-ok').write_text('ok')
""")
    args = link.command(cli.system_binary("OpenSSH/ssh.exe"), sys.executable, script, data)
    assert data["device_token"] not in str(args)
    result = subprocess.run(args, cwd=directory, capture_output=True, timeout=15)
    assert result.returncode != 0 and (directory / "banner-ok").read_text() == "ok"
    print("PASS: OpenSSH invoked the isolated proxy and exchanged SSH banners")


def pairing(path, root):
    import runpy

    link, _ = modules(path)
    cli = type(sys)("fixture")
    cli.__dict__.update(runpy.run_path(str(path), run_name="fixture"))
    (root / "profile").mkdir()
    os.environ["LOCALAPPDATA"] = str(root / "profile")
    fake = "agy1-ccf_pair_" + "a" * 43
    result = subprocess.run(
        [sys.executable, "-I", str(path), "pair", "gemini", fake],
        capture_output=True, timeout=10,
    )
    assert result.returncode and fake.encode() not in result.stderr + result.stdout
    assert b"Keep codes out" in result.stderr
    key = base64.b64encode(b"\x00\x00\x00\x0bssh-ed25519\0\0\0\x20" + b"x" * 32).decode()
    data = dict(
        host_key="ssh-ed25519 " + key,
        device_id="d" + "0" * 16,
        version=1,
        device_token="ccf_dev_" + "x" * 43,
        endpoint=link.ENDPOINT,
        user="tester",
        workspace_only=True,
    )
    for invalid in (
        dict(endpoint="wss://invalid.example"),
        dict(workspace_only=False),
        dict(user="-bad"),
        dict(host_key="\n" + data["host_key"]),
    ):
        try:
            link.validate({**data, **invalid})
        except link.Problem:
            continue
        raise AssertionError("untrusted registration accepted")
    if os.name != "nt":
        return
    with (
        mock.patch.object(link.http.client, "HTTPSConnection") as connect,
        mock.patch.object(link.getpass, "getpass", return_value=fake),
        mock.patch.object(sys.stdin, "isatty", return_value=True),
        mock.patch.object(sys.stderr, "isatty", return_value=True),
    ):
        response = connect.return_value.getresponse.return_value
        response.status = 201
        response.read.return_value = json.dumps(data).encode()
        with contextlib.redirect_stdout(io.StringIO()) as out:
            link.pair(cli, False)
            assert fake not in out.getvalue()
        method, url, body, headers = connect.return_value.request.call_args.args
        assert method == "POST" and url == "/api/cli/register"
        assert json.loads(body)["purpose"] == "antigravity-workspace"
        assert headers["Authorization"] == "Bearer " + fake[5:]
    assert data["device_token"].encode() not in cli.saved(link.PROFILE)
    profile = link.profile(cli)
    assert profile[0] == data
    print("PASS: synthetic pairing response, Windows key generation and DPAPI")
    proxy_test(cli, link, root, profile)


def wire(path):
    link, project = modules(path)
    assert project.display("a\r\nb\rc\t\x1b") == "a\nb\nc\t\\u001b"
    assert project.display(r"C:\project\u000d") == r"C:\project\u000d"
    for invalid in (
        "../escape",
        r"C:\other",
        "NUL",
        "a:stream",
        "dir/.env",
        "id_rsa",
        "file.",
        ".GIT/text",
        "foo/../bar",
        "parent/PROGRA~1",
        r"\\server\share",
    ):
        try:
            project.parts(invalid)
        except link.Problem:
            continue
        raise AssertionError("unsafe project path")
    client, peer = socket.socketpair()
    finished = threading.Event()

    def broker():
        raw = b""
        while b"\r\n\r\n" not in raw:
            block = peer.recv(8192)
            assert block
            raw += block
        assert b"GET /api/cli/connect HTTP/1.1" in raw
        nonce = raw.split(b"Sec-WebSocket-Key: ")[1].split(b"\r")[0]
        accept = base64.b64encode(hashlib.sha1(nonce + link.GUID).digest())
        peer.sendall(
            b"HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\n"
            b"Upgrade: websocket\r\nSec-WebSocket-Accept: "
            + accept
            + b"\r\n\r\n\x82\x04data\x89\x01p"
        )
        frames = []
        with peer.makefile("rb") as reader:
            for _ in range(2):
                head = link.read_exact(reader, 2)
                assert head[1] & 128
                buf = link.read_exact(reader, 4 + (head[1] & 127))
                frames.append((head[0], bytes(b ^ buf[i % 4] for i, b in enumerate(buf[4:]))))
        assert sorted(frames) == [(130, b"out"), (138, b"p")]
        peer.sendall(b"\x88\x00")

    class Input:
        done = False

        def read(self, n):
            if not self.done:
                self.done = True
                return b"out"
            finished.wait(10)
            return b""

    with client, peer:
        peer.settimeout(5)
        t = threading.Thread(target=broker, daemon=True)
        t.start()
        buf = link.upgrade(client, "fixture")
        client.settimeout(5)
        out = io.BytesIO()
        link.pump(client, buf, Input(), out)
        assert out.getvalue() == b"data"
        finished.set()
        t.join(2)
    print("PASS: broker upgrade, masked binary frames, ping, path guards")


if __name__ == "__main__":
    app = Path(sys.argv[-1]).resolve()
    if sys.argv[1] == "client":
        child(app)
    elif sys.argv[1] == "server":
        service(app)
    else:
        wire(app)
        with tempfile.TemporaryDirectory(dir=Path.home(), prefix="Windows Gemini test ") as work:
            pairing(app, Path(work))
            drive(app, Path(work))
