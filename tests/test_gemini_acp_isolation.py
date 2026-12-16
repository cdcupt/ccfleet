"""Two editor sessions with local fixtures, no paired Mac or model required."""

import fcntl
import json
import signal
import subprocess
import threading
from unittest.mock import MagicMock, Mock

import pytest

from ccfleet_agent import gemini_acp_client as acp
from ccfleet_agent import gemini_editor_slot as slot
from tests.test_gemini_acp_client import SLOT, Harness
from tests.test_gemini_editor_slot import steering_peers as steering_peers


@pytest.fixture
def client(tmp_path):
    host = Harness(tmp_path)
    try:
        yield host
    finally:
        host.close()


def new_thread(client, folder):
    return client.recv(client.send("session/new", {"cwd": str(folder), "mcpServers": []}))


def run_text(client, sid, text):
    start = len(client.history)
    result = client.recv(client.prompt(sid, text))
    assert result["result"]["stopReason"] == "end_turn"
    return "".join(
        msg["params"]["update"]["content"]["text"] for msg in client.history[start:]
        if msg.get("method") == "session/update" and msg["params"]["sessionId"] == sid
        and msg["params"]["update"]["sessionUpdate"] == "agent_message_chunk"
    )


def test_two_threads_reuse_capacity_without_losing_the_first(client):
    first = client.open()
    other = new_thread(client, client.project)
    assert "result" in other, other.get("error")
    second = other["result"]["sessionId"]
    assert first != second
    assert "error" in new_thread(client, client.project)
    assert run_text(client, second, "hello") == "echo: hello"
    assert "result" in client.recv(client.send("session/close", {"sessionId": second}))
    assert "error" in client.recv(client.prompt(second, "stale"))
    assert "result" in new_thread(client, client.project)
    assert run_text(client, first, "still here") == "echo: still here"


def test_cancel_does_not_consume_a_different_threads_approval(client):
    first = client.open()
    folder = client.root / "second"
    folder.mkdir()
    (folder / "note.txt").write_text("pending in second")
    second = new_thread(client, folder)["result"]["sessionId"]
    requests = {}
    turns = {}
    for sid in (first, second):
        turns[sid] = client.prompt(sid, "edit")
        while True:
            msg = client.get()
            if msg.get("method") == "session/request_permission":
                assert msg["params"]["sessionId"] == sid
                requests[sid] = msg["id"]
                break
    client.send("session/cancel", {"sessionId": first}, notify=True)
    assert client.recv(turns[first])["result"]["stopReason"] == "cancelled"
    assert requests[second] in client.bridge.pending
    for sid, decision in ((first, "allow"), (second, "decline")):
        client.bridge.handle({"jsonrpc": "2.0", "id": requests[sid], "result": {
            "outcome": {"outcome": "selected", "optionId": decision}}})
    assert client.recv(turns[second])["result"]["stopReason"] == "end_turn"
    assert "pending" in client.note.read_text()
    assert (folder / "note.txt").read_text() == "pending in second"
    assert run_text(client, second, "next") == "echo: next"


def test_unsuccessful_open_keeps_first_connection_and_can_retry(client):
    first = client.open()
    assert new_thread(client, client.root / "missing")["error"]["code"] == -32602
    assert run_text(client, first, "unchanged") == "echo: unchanged"
    assert "result" in new_thread(client, client.project)
    assert client.recv(client.send("session/close", {"sessionId": []}))["error"]["code"] == -32602


def test_slot_reaps_only_finished_workers_and_preserves_probe(monkeypatch):
    # Exercise the actual accept loop. No service, peer, file lock or process is started.
    listener = MagicMock()
    factory = MagicMock()
    factory.return_value.__enter__.return_value = listener
    monkeypatch.setattr(slot.socket, "socket", factory)
    monkeypatch.setattr(slot, "os", MagicMock())
    monkeypatch.setattr(slot, "fcntl", MagicMock())
    monkeypatch.setattr(slot, "mac_policy", MagicMock())
    monkeypatch.setattr(slot.gemini_recovery, "restart_reapers", Mock())
    monkeypatch.setattr(slot.mac_relay_client, "require_peer", Mock())
    replies = []
    monkeypatch.setattr(slot.gemini_preview, "send", lambda _, msg: replies.append(msg))
    children = []

    def spawn(argv, *, pass_fds):
        assert argv[-2:] == ["worker", str(pass_fds[0])]
        child = Mock()
        child.poll.return_value = None
        children.append((pass_fds, child))
        return child

    monkeypatch.setattr(slot.subprocess, "Popen", spawn)
    peers = []
    for n, role in enumerate([b"S", b"S", b"P", b"S", b"S"]):
        conn = MagicMock()
        conn.recv.return_value = role
        conn.fileno.return_value = 20 + n
        peers.append(conn)

    def incoming():
        for n, conn in enumerate(peers):
            if n == 4:
                children[0][1].poll.return_value = 0
            yield conn, None

    listener.accept.side_effect = incoming()
    with pytest.raises(StopIteration):
        slot.serve()
    assert [fds for fds, _ in children] == [(20,), (21,), (24,)]
    peers[2].sendall.assert_called_once_with(b"Y")
    assert replies == [{"type": "error", "message": slot.BUSY}]
    for _, child in children:
        child.terminate.assert_not_called()
        child.kill.assert_not_called()


def test_project_menu_and_explicit_skill_use_do_not_copy_user_skills(client):
    folder = client.project / "skills" / "review-change"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("fixture body")
    hidden = client.project / ".agents" / "skills" / "hidden"
    hidden.mkdir(parents=True)
    (hidden / "SKILL.md").write_text("private fixture")
    (folder.parent / "linked").symlink_to(hidden, target_is_directory=True)
    (folder.parent / "empty").mkdir()
    (folder.parent / "empty" / "SKILL.md").symlink_to(hidden / "SKILL.md")
    sid = client.open()
    menu = run_text(client, sid, "/skills")
    assert "$review-change" in menu
    assert all(word not in menu for word in ("hidden", "linked", "empty", "fixture body"))
    menus = [m["params"]["update"]["availableCommands"] for m in client.history
             if m.get("method") == "session/update"
             and m["params"]["update"]["sessionUpdate"] == "available_commands_update"]
    assert {item["name"] for item in menus[0]} >= {"$review-change", "skills", "access"}
    assert len(client.log.read_text().splitlines()) == 1
    for prefix in ("$", "/$"):
        answer = run_text(client, sid, prefix + "review-change summarize")
        assert "skills/review-change/SKILL.md" in answer and "summarize" in answer
    wire = client.log.read_text()
    assert "fixture" not in wire and str(client.project) not in wire
    assert "projectShell" not in wire
    folder.rename(folder.parent / "retired")
    assert "unavailable" in run_text(client, sid, "$review-change summarize")
    assert "unavailable" in run_text(client, sid, "$hidden")
    assert client.log.read_text() == wire


def test_no_project_skill_or_grant_never_sends_a_management_prompt(client):
    sid = client.open()
    assert "No project skills" in run_text(client, sid, "/skills")
    info = run_text(client, sid, "/access")
    assert "No valid project grant" in info
    assert "not advertised" in info
    assert str(client.project) not in info
    assert client.recv(client.prompt(sid, "/access more"))["error"]["code"] == -32602
    assert [json.loads(s)["type"] for s in client.log.read_text().splitlines()] == ["open"]


def test_access_status_distinguishes_advertised_from_enabled(client, monkeypatch):
    sid = client.open()
    session = client.bridge.sessions[sid]
    session.commands.connected({"capabilities": {"projectShell": True}})
    assert "No valid project grant" in run_text(client, sid, "/access")
    monkeypatch.setattr(session.commands.access, "snapshot", lambda: ("fixture", None, (1, 2)))
    assert "eligible" in run_text(client, sid, "/access")
    monkeypatch.setattr(session.commands, "bound", lambda: False)
    assert "changed" in run_text(client, sid, "/access")
    assert len(client.log.read_text().splitlines()) == 1


def test_unauthorized_turn_gives_explicit_guidance_and_no_callback(steering_peers):
    h = steering_peers
    h.send({"type": "prompt", "text": "git status", "turn": 1})
    prompt = h.read()
    text = prompt["params"]["prompt"][0]["text"]
    assert "Do not call run_local_command" in text
    assert "skills/<name>/SKILL.md" in text
    assert slot.PROJECT_SHELL_GUIDE not in text
    with pytest.raises(ValueError, match="not enabled"):
        h.device.request("shell", command="git status")
    h.emit({"id": prompt["id"], "result": {"stopReason": "end_turn"}})
    assert h.recv()["reason"] == "end_turn"


def test_transport_group_permission_error_requires_confirmed_exit(monkeypatch):
    proc = Mock(pid=123)
    send = Mock(side_effect=PermissionError)
    monkeypatch.setattr(acp.os, "killpg", send)
    proc.wait.return_value = 0
    acp.signal_transport(proc, signal.SIGTERM)
    send.assert_called_once_with(proc.pid, signal.SIGTERM)
    proc.wait.side_effect = subprocess.TimeoutExpired("fixture", 0.1)
    with pytest.raises(PermissionError):
        acp.signal_transport(proc, signal.SIGTERM)
    assert send.call_count == 2


def test_only_explicit_skill_read_uses_the_existing_project_boundary(client):
    folder = client.project / "skills" / "summarize"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("fixture: summarize the visible files")
    client.bridge.command[4] = SLOT.replace('if command=="idle":time.sleep(30)', '''
    if "skills/summarize/SKILL.md" in command:
        assert "projectShell" not in req
        assert not tool(1, "read", path=".agents/skills/summarize/SKILL.md")
        assert not tool(2, "read", path=".gemini/skills/summarize/SKILL.md")
        body = tool(3, "read", path="skills/summarize/SKILL.md")
        put({"type":"text", "text":body})
        put({"type":"end", "reason":"end_turn"})
        continue
''')
    sid = client.open()
    assert "fixture" not in client.log.read_text()
    assert run_text(client, sid, "$summarize project") == "fixture: summarize the visible files"
    assert [json.loads(row)["type"] for row in client.log.read_text().splitlines()] == [
        "open", "prompt", "response", "response", "response"]


def test_distinct_models_and_eof_cleanup_for_both_sessions(client):
    first = client.open()
    second = new_thread(client, client.project)["result"]["sessionId"]
    assert "result" in client.recv(client.send("session/set_model", {
        "sessionId": second, "modelId": "gemini-test-high"}))
    sessions = client.bridge.sessions
    assert sessions[first].current == "gemini-test-low"
    assert sessions[second].current == "gemini-test-high"
    workers = [session.process for session in sessions.values()]
    assert len({proc.pid for proc in workers}) == 2
    client.close()
    assert not sessions and not client.bridge.pending
    assert all(proc.poll() is not None for proc in workers)


def test_second_session_can_finish_opening_before_first(client, monkeypatch):
    first_waiting = threading.Event()
    release = threading.Event()
    original = acp.Session._open_channel
    other = client.root / "other"
    other.mkdir()

    def open_channel(session, token):
        if session.workspace.path == client.project:
            first_waiting.set()
            assert release.wait(10)
        return original(session, token)

    monkeypatch.setattr(acp.Session, "_open_channel", open_channel)
    client.recv(client.send("initialize", {"protocolVersion": 1}))
    request = client.send("session/new", {"cwd": str(client.project)})
    try:
        assert first_waiting.wait(3)
        second = new_thread(client, other)["result"]["sessionId"]
        assert run_text(client, second, "independent") == "echo: independent"
    finally:
        release.set()
    first = client.recv(request)["result"]["sessionId"]
    assert client.bridge.sessions[first].workspace.path == client.project
    assert client.bridge.sessions[second].workspace.path == other


def test_overlapping_save_fails_closed_without_waiting_or_overwriting(client):
    first = client.open()
    second = new_thread(client, client.project)["result"]["sessionId"]
    original = client.note.read_text()
    fd = client.bridge.sessions[first].workspace.root_fd
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        result = client.recv(client.prompt(second, "edit"), lambda _: "allow")
        assert result["result"]["stopReason"] == "end_turn"
        assert client.note.read_text() == original
        assert not client.bridge.sessions[second].approved
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
    assert run_text(client, first, "still active") == "echo: still active"
