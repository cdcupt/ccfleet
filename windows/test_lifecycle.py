"""Exercise the packaged ACP server against real child processes with synthetic input."""

from __future__ import annotations

import contextlib
import json
import os
import runpy
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve()
ROUNDS = 5
CANARY = "synthetic-upstream-detail"


def upstream(mode):
    import gemini_link as link

    assert link.receive(sys.stdin.buffer) == {"type": "open", "version": 1}
    if mode == "silent":
        Path("opened").touch()
    else:
        # A malformed ready frame on a pipe that stays open until the client closes it.
        sys.stdout.buffer.write(link.packet({"type": "ready", "model": CANARY, "models": []}))
        sys.stdout.buffer.flush()
    assert link.receive(sys.stdin.buffer) == {"type": "close"}


def provider(app, mode):
    import gemini_link as link

    children = []
    modes = iter(["ok", mode, "ok"] * (1 if mode == "silent" else ROUNDS))

    def start(cli):
        kind = next(modes)
        cmd = [HERE.with_name("test_gemini.py"), "server"] if kind == "ok" else [HERE, kind]
        child = subprocess.Popen(
            [sys.executable, "-IB", *cmd, app],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        children.append(child)
        return child

    link.start = start
    sys.argv = [str(app), "gemini", "--acp"]
    try:
        runpy.run_path(str(app), run_name="__main__")
    finally:
        # No fixture may survive a close, a failed handshake or the provider.
        try:
            assert all(c.wait(timeout=5) == 0 for c in children)
            assert next(modes, None) is None
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=5)


class Driver:
    def __init__(self, proc):
        self.proc = proc
        self.seq = 0
        assert self.call("initialize", protocolVersion=1)["result"]["protocolVersion"] == 1

    def send(self, method, **params):
        self.seq += 1
        msg = {"jsonrpc": "2.0", "id": self.seq, "method": method, "params": params}
        self.proc.stdin.write(json.dumps(msg).encode() + b"\n")
        self.proc.stdin.flush()
        return self.seq

    def result(self, ident, sid=None):
        body = ""
        while True:
            line = self.proc.stdout.readline()
            assert line and CANARY.encode() not in line, "provider stopped or disclosed test data"
            msg = json.loads(line)
            if msg.get("id") == ident:
                return msg, body
            assert msg["method"] == "session/update"
            event = msg["params"]["update"]
            if event["sessionUpdate"] == "agent_message_chunk":
                assert msg["params"]["sessionId"] == sid
                body += event["content"]["text"]

    def call(self, method, **params):
        return self.result(self.send(method, **params))[0]

    def open(self, root):
        return self.call("session/new", cwd=str(root))["result"]["sessionId"]

    def prompt(self, sid, text):
        ident = self.send("session/prompt", sessionId=sid, prompt=[{"type": "text", "text": text}])
        msg, body = self.result(ident, sid)
        assert msg["result"]["stopReason"] == "end_turn"
        return body

    def close(self, *sessions):
        for sid in sessions:
            assert self.call("session/close", sessionId=sid)["result"] == {}


@contextlib.contextmanager
def client(app, root, mode):
    profile = root / "profile"
    profile.mkdir()
    with subprocess.Popen(
        [sys.executable, "-IB", HERE, "provider", mode, app],
        cwd=root, env={**os.environ, "LOCALAPPDATA": str(profile)},
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    ) as proc:
        guard = threading.Timer(115, proc.kill)
        guard.start()
        try:
            yield Driver(proc)
            proc.stdin.close()
            assert proc.wait(timeout=10) == 0 and not proc.stderr.read(), "provider cleanup failed"
        finally:
            guard.cancel()
            guard.join()
            if proc.poll() is None:
                proc.kill()


def deadline(app, root):
    project = root / "project"
    project.mkdir()
    with client(app, root, "silent") as driver:
        a = driver.open(project)
        start = time.monotonic()
        stalled = driver.send("session/new", cwd=str(project))
        for i in range(1, 8):
            time.sleep(max(0, start + 9 * i - time.monotonic()))
            assert (root / "opened").exists(), "silent upstream did not receive open"
            assert driver.prompt(a, "check") == "fixture reply"
        msg, _ = driver.result(stalled)
        elapsed = time.monotonic() - start
        assert 74.5 <= elapsed < 90, "unexpected startup deadline"
        assert msg["error"]["code"] == -32603
        assert "startup timed out" in msg["error"]["message"]
        assert "retry" in msg["error"]["message"]
        b = driver.open(project)
        assert b != a
        for sid in (a, b):
            assert driver.prompt(sid, "check") == "fixture reply"
        driver.close(a, b)
    print(f"PASS real ACP timeout {elapsed:.2f}s, 7 live requests, retry and cleanup")


def worker_failure(app, root):
    import gemini

    cli = type(sys)("fixture")
    cli.__dict__.update(runpy.run_path(str(app), run_name="fixture"))
    bridge = gemini.Bridge(cli)
    bridge.initialized = True
    session = gemini.Session(cli, str(root), bridge.update, bridge.confirm)
    bridge.sessions[session.id] = session
    for method in ("session/new", "session/prompt"):
        params = {"cwd": str(root), "sessionId": session.id}
        with patch.object(threading.Thread, "start", side_effect=RuntimeError(CANARY)):
            try:
                bridge.handle(dict(jsonrpc="2.0", method=method, id=1, params=params))
            except gemini.Problem as exc:
                assert "start a local worker" in str(exc) and CANARY not in str(exc)
            else:
                raise AssertionError("worker failure ignored")
        assert bridge.sessions == {session.id: session} and not session.busy
    print("PASS worker startup failure releases slot and resets busy state")


def rounds(app, root, sync, switch):
    overlap = runpy.run_path(str(HERE.with_name("test_sessions.py")))["overlap"]
    root.mkdir()
    with client(app, root, "invalid") as driver:
        for i in range(ROUNDS):
            left, right = (root / f"{side} {i} 测试" for side in ("left", "right"))
            left.mkdir()
            right.mkdir()
            a = driver.open(left)
            err = driver.call("session/new", cwd=str(right))["error"]
            assert err["code"] == -32603 and "Invalid Fleet" in err["message"]
            assert driver.prompt(a, "check") == "fixture reply"
            b = driver.open(right)
            assert a != b
            selected, other = (b, a) if switch else (a, b)
            assert "gemini-two" in driver.prompt(selected, "/model gemini-two")
            sync.wait(timeout=15)
            overlap(driver.proc, a, b)
            assert not (left / "choice.txt").exists()
            assert (right / "choice.txt").read_text() == "allowed"
            assert "Current: gemini-two" in driver.prompt(selected, "/model")
            assert "Current: gemini-one" in driver.prompt(other, "/model")
            for sid, folder in ((a, left), (b, right)):
                assert str(folder) in driver.prompt(sid, "/workspace")
                assert driver.prompt(sid, "check") == "fixture reply"
            driver.close(a, b)


if __name__ == "__main__":
    path = Path(sys.argv[-1]).resolve()
    sys.path.insert(0, str(path))
    mode = sys.argv[1]
    if mode == "provider":
        provider(path, sys.argv[2])
    elif mode in ("invalid", "silent"):
        upstream(mode)
    else:
        with tempfile.TemporaryDirectory(dir=Path.home(), prefix="Fleet lifecycle ") as work:
            folder = Path(work)
            if mode == "--deadline":
                deadline(path, folder)
            else:
                assert len(sys.argv) == 2
                worker_failure(path, folder)
                barrier = threading.Barrier(2)
                with ThreadPoolExecutor(max_workers=2) as pool:
                    jobs = [pool.submit(rounds, path, folder / str(k), barrier, k) for k in (0, 1)]
                    for job in jobs:
                        job.result()
                print(f"PASS 2 ACP processes x {ROUNDS} rounds, half-open retry and approvals")
