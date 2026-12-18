"""Exercise the packaged Gemini client. All connections and profiles here are synthetic."""

from __future__ import annotations

import contextlib
import io
import json
import os
import queue
import runpy
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock


def pairing_preflight(link, app):
    cli = type(sys)("fixture")
    cli.__dict__.update(runpy.run_path(str(app), run_name="fixture"))
    with contextlib.ExitStack() as stack:
        def patch(obj, attr, **kw):
            return stack.enter_context(mock.patch.object(obj, attr, **kw))

        saved = patch(cli, "saved", return_value=None)
        protect = patch(cli, "protected")
        ask = patch(link.getpass, "getpass")
        register = patch(link, "register")
        save = patch(cli, "save")
        output = io.StringIO()
        stack.enter_context(contextlib.redirect_stdout(output))
        stack.enter_context(contextlib.redirect_stderr(output))
        patch(sys.stdin, "isatty", return_value=True)
        patch(sys.stderr, "isatty", return_value=True)
        patch(link.os, "name", new="nt")
        for replace in (False, True):
            saved.return_value = b"previous" if replace else None
            for replies in ([cli.Error("private-probe")], [b"wrapped", cli.Error("private-probe")],
                            [b"wrapped", b"different"]):
                protect.side_effect = replies
                try:
                    link.pair(cli, replace)
                except link.Problem as exc:
                    assert "No setup code was requested" in str(exc)
                    assert "private-probe" not in str(exc)
                else:
                    raise AssertionError("failed local protection must stop pairing")
        assert not output.getvalue()
        ask.assert_not_called()
        register.assert_not_called()
        save.assert_not_called()
        protect.side_effect = lambda data, **kw: data[::-1]
        link.check_protection(cli)
    print("PASS pairing preflight, local protection failure before prompt or registration")


class FakeProcess:
    def __init__(self, packet):
        self.stdin = io.BytesIO()
        self.stdout = io.BytesIO(packet)

    def wait(self, timeout):
        return 0


def shell_boundary(link):
    import gemini_project as project

    cli = mock.Mock()
    cli.Error = RuntimeError
    cli.system_binary.side_effect = cli.Error("PowerShell unavailable")
    with mock.patch.object(project.subprocess, "Popen") as popen:
        try:
            project.run_command(cli, Path.cwd(), "fixture", lambda: False)
        except link.Problem as exc:
            assert "unavailable" in str(exc)
        else:
            raise AssertionError("missing PowerShell was ignored")
        popen.assert_not_called()
        cli.system_binary.side_effect = None
        cli.system_binary.return_value = "fixture"
        proc = popen.return_value.__enter__.return_value
        proc.poll.return_value = proc.returncode = 0
        for raw, partial in [
            (b"word\r\nnext\r\n", False),
            (b"a" * 32000, False),
            (b"a" * 32001, True),
            (b"\x1b" * 6000, True),
            (("测试" * 7000).encode(), True),
        ]:
            proc.stdout = io.BytesIO(raw)
            data = project.run_command(cli, Path.cwd(), "fixture", lambda: False)
            assert set(data) == {"exit", "output"} and data["exit"] == 0
            value = data["output"]
            assert len(value.encode()) <= 32000 and "\r" not in value and "\x1b" not in value
            assert value.endswith("[Output truncated]") == partial
            if not partial:
                assert value == raw.decode().replace("\r\n", "\n")
    print("PASS shell unavailable, line endings and bounded UTF-8 output")


def client(link, app):
    """Replace only the upstream process. Exercise the real stdio server and framing."""
    cases = iter(["ok", "profile", "locked", "ssh", "busy", "denied", "eof",
                  "malformed", "timeout", "ok", "ok"])
    original_get = link.Link.get

    def get(self, timeout=920, **kwargs):
        if getattr(self.process, "timeout_case", False):
            assert 0 < timeout < 90
            with mock.patch.object(self.events, "get", side_effect=queue.Empty):
                return original_get(self, timeout, **kwargs)
        return original_get(self, timeout, **kwargs)

    def start(cli):
        case = next(cases)
        if case == "profile":
            raise cli.Error("Windows LocalAppData is unavailable.")
        if case == "locked":
            with mock.patch.object(cli, "saved", return_value=b"fixture"), mock.patch.object(
                cli, "protected", side_effect=cli.Error("fixture error")
            ):
                link.profile(cli)
            raise AssertionError("unreadable pairing accepted")
        if case == "ssh":
            raise cli.Error("Check the OpenSSH client in System32 or Program Files.")
        if case in ("busy", "denied"):
            return FakeProcess(link.packet({"type": "error", "message": case + " PRIVATE"}))
        if case == "malformed":
            return FakeProcess(link.packet({"type": "ready", "model": "PRIVATE"}))
        if case in ("timeout", "eof"):
            proc = FakeProcess(b"")
            proc.timeout_case = case == "timeout"
            return proc
        return subprocess.Popen(
            [sys.executable, "-IB", str(Path(__file__).with_name("test_gemini.py")),
             "server", str(app)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )

    link.Link.get = get
    link.start = start
    sys.argv = [str(app), "gemini", "--acp"]
    runpy.run_path(str(app), run_name="__main__")


def overlap(proc, first, second):
    """Cancel one pending edit, approve the other and deliver the stale approval last."""
    def send(**message):
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")
        proc.stdin.flush()

    def read():
        while True:
            message = json.loads(proc.stdout.readline())
            if message.get("method") != "session/update":
                return message

    def allow(ident):
        send(id=ident, result={"outcome": {"outcome": "selected", "optionId": "allow"}})

    for sid, word in [(first, "cancel-approval"), (second, "accept-approval")]:
        send(
            id=word,
            method="session/prompt",
            params={"sessionId": sid, "prompt": [{"type": "text", "text": word}]},
        )
    permissions = {}
    for _ in range(2):
        msg = read()
        assert msg["method"] == "session/request_permission"
        permissions[msg["params"]["sessionId"]] = msg["id"]
    assert permissions[first] != permissions[second]
    send(method="session/cancel", params={"sessionId": first})
    allow(permissions[second])
    replies = [read(), read()]
    assert {r["id"]: r["result"]["stopReason"] for r in replies} == {
        "cancel-approval": "cancelled",
        "accept-approval": "end_turn",
    }
    allow(permissions[first])


def exercise(app, root, scripted):
    project = root / "sample project 测试"
    project.mkdir(exist_ok=True)
    profile = root / "empty-profile"
    profile.mkdir(exist_ok=True)
    args = [__file__, "child", str(app)] if scripted else [str(app), "gemini", "--acp"]
    with subprocess.Popen(
        [sys.executable, "-IB", *args],
        env={**os.environ, "LOCALAPPDATA": str(profile)},
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    ) as proc:
        seq = 0

        def request(method, **params):
            nonlocal seq
            seq += 1
            req = {"jsonrpc": "2.0", "id": str(seq), "method": method, "params": params}
            proc.stdin.write(json.dumps(req).encode() + b"\n")
            proc.stdin.flush()
            body = ""
            while True:
                line = proc.stdout.readline()
                assert line, "unexpected shutdown"
                msg = json.loads(line)
                if msg.get("id") == str(seq):
                    return msg, body
                assert msg["method"] == "session/update"
                event = msg["params"]["update"]
                if event["sessionUpdate"] == "agent_message_chunk":
                    body += event["content"]["text"]

        def open_session(cwd=str(project)):
            return request("session/new", cwd=cwd, mcpServers=[], _meta={"fixture": True})[0]

        def prompt(sid, text):
            return request("session/prompt", sessionId=sid, prompt=[{"type": "text", "text": text}])

        try:
            assert "error" in open_session()
            assert request("initialize", protocolVersion=1)[0]["result"]["protocolVersion"] == 1
            for bad in ("", "../outside", None, str(project / "absent")):
                assert "error" in open_session(bad)
            if not scripted:
                for _ in range(5):
                    assert "pair gemini" in open_session()["error"]["message"]
                print("PASS empty profile, invalid project and repeated unpaired attempts")
            else:
                a = open_session()["result"]["sessionId"]
                for expected in ("LocalAppData", "unlock the pairing", "OpenSSH", "busy",
                                 "declined", "connection closed", "Invalid Fleet", "timed out"):
                    error = open_session()["error"]
                    assert error["code"] == -32603 and expected in error["message"], expected
                    assert "PRIVATE" not in error["message"]
                    assert prompt(a, "check")[1] == "fixture reply"
                b = open_session()["result"]["sessionId"]
                assert a != b and "Two sessions" in open_session()["error"]["message"]
                for text in ("/model unknown", "$missing", " ", "x" * 65537):
                    assert "error" in prompt(b, text)[0]
                assert "gemini-two" in prompt(b, "/model gemini-two")[1]
                assert "Current: gemini-one" in prompt(a, "/model")[1]
                assert request("session/close", sessionId=b)[0]["result"] == {}
                assert "error" in prompt(b, "stale")[0]
                other = root / "second"
                other.mkdir()
                c = open_session(str(other))["result"]["sessionId"]
                assert c not in (a, b)
                overlap(proc, a, c)
                assert not (project / "choice.txt").exists()
                assert (other / "choice.txt").read_text() == "allowed"
                print("PASS two projects, overlapping edits, cancellation, stale approval")
                for sid in (a, c):
                    assert prompt(sid, "check")[1] == "fixture reply"
                    assert request("session/close", sessionId=sid)[0]["result"] == {}
                print("PASS eight failed opens, original thread, capacity, model, close, reuse")
            proc.stdin.close()
            assert proc.wait(timeout=10) == 0 and not proc.stderr.read()
        finally:
            if proc.poll() is None:
                proc.kill()


if __name__ == "__main__":
    path = Path(sys.argv[-1]).resolve()
    sys.path.insert(0, str(path))
    import gemini_link

    if sys.argv[1] == "child":
        client(gemini_link, path)
    else:
        pairing_preflight(gemini_link, path)
        shell_boundary(gemini_link)
        with tempfile.TemporaryDirectory(dir=Path.home(), prefix="Fleet test ") as work:
            exercise(path, Path(work), False)
            exercise(path, Path(work), True)
