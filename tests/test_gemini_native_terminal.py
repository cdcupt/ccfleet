import contextlib
import hashlib
import http.client
import io
import json
import os
import runpy
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from ccfleet_agent import gemini_native_terminal as terminal

ROOT = Path(__file__).resolve().parents[1]

SCHEMA = {
    "properties": {"Path": {"type": "string"}, "toolSummary": {"type": "string"}},
    "required": ["Path", "toolSummary"],
}
TOOLS = [{"functionDeclarations": [{"name": "read_file", "parametersJsonSchema": SCHEMA}]}]


def packet(value):
    stream = io.BytesIO()
    terminal.frame(stream, value)
    stream.seek(0)
    return stream


def relay():
    return SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO())


def frames(stream):
    raw = stream.getvalue()
    out = []
    while raw:
        size = int.from_bytes(raw[:4], "big")
        out.append(json.loads(raw[4 : 4 + size]))
        raw = raw[4 + size :]
    return out


def body(text="hello", response=None):
    contents = [{"role": "user", "parts": [{"text": text}]}]
    if response is not None:
        contents.append({"role": "model", "parts": [{"functionCall": {"name": "read_file"}}]})
        contents.append({"role": "user", "parts": [{"functionResponse": response}]})
    return {"contents": contents, "tools": TOOLS}


@pytest.mark.parametrize("options", [{}, {"model": "gemini-4-carbon", "effort": "medium"},
                                     {"pick_model": True}])
@pytest.mark.parametrize("review", [False, True])
def test_launcher_runs_the_terminal_over_the_existing_gemini_transport(
    tmp_path, monkeypatch, review, options
):
    cli = runpy.run_path(str(ROOT / "laptop/ccfleet"))
    scope = cli["cmd_gemini"].__globals__
    assert cli["NATIVE_TERMINAL_HASH"] == hashlib.sha256(
        Path(terminal.__file__).read_bytes()
    ).hexdigest()
    device = {
        "device_id": "test",
        "slot_id": "slot",
        "server": "https://ccfleet.io",
        "endpoint": "wss://ccfleet.io/api/cli/connect",
    }
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    monkeypatch.setattr("sys.platform", "darwin")
    monkeypatch.setenv("CCFLEET_HOME", str(tmp_path / "config"))

    def config():
        assert scope["home"]() == tmp_path / "config/antigravity-workspace"
        return {"devices": {"test": device}, "active": "test"}

    def transport(d, *, tty, fleet_only):
        assert d == device and not tty and fleet_only
        return ["paired-transport"]

    monkeypatch.setitem(scope, "load_config", config)
    monkeypatch.setitem(scope, "ssh_transport_command", transport)
    calls = []
    loaded = []

    def component(name, digest, operation, slot_command):
        loaded.append((name, digest, operation, slot_command))
        return SimpleNamespace(run=lambda *a, **kw: calls.append((a, kw)) or 0)

    monkeypatch.setitem(scope, "slot_component", component)
    def prepare(name, *, slot_command):
        assert name == "agy" and slot_command == ["paired-transport", "ccfleet-gemini-release-v1"]
        return "/trusted/agy"
    monkeypatch.setitem(scope, "prepare_agent", prepare)
    args = SimpleNamespace(
        project=str(tmp_path), slot="", pair=False, preview=False, native=True, review=review, **options
    )
    assert cli["cmd_gemini"](args) == 0
    assert calls == [
        (("/trusted/agy", tmp_path, ["paired-transport", "ccfleet-gemini-native-v1"]),
         {"review": review, **options})
    ]
    assert loaded == [
        (
            "gemini_native_terminal",
            cli["NATIVE_TERMINAL_HASH"],
            "native-terminal",
            ["paired-transport", "ccfleet-gemini-release-v1"],
        )
    ]


@pytest.mark.parametrize(
    "flags, expected",
    [
        ([], "ccfleet-gemini-native-v1"),
        (["--native"], "ccfleet-gemini-native-v1"),
        (["--review"], "ccfleet-gemini-native-v1"),
        (["--editor"], "ccfleet-gemini-editor-v1"),
        (["--test", "npm"], "ccfleet-gemini-editor-v1"),
    ],
)
def test_interactive_gemini_chooses_its_mode(flags, expected, tmp_path, monkeypatch):
    """A plain `ccfleet gemini` runs the native terminal; the editor needs its own flag."""
    cli = runpy.run_path(str(ROOT / "laptop/ccfleet"))
    scope = cli["cmd_gemini"].__globals__
    device = {
        "device_id": "test",
        "slot_id": "slot",
        "server": "https://ccfleet.io",
        "endpoint": "wss://ccfleet.io/api/cli/connect",
    }
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    monkeypatch.setattr("sys.platform", "darwin")
    monkeypatch.setenv("CCFLEET_HOME", str(tmp_path / "config"))
    monkeypatch.setitem(scope, "load_config",
                        lambda: {"devices": {"test": device}, "active": "test"})
    monkeypatch.setitem(scope, "ssh_transport_command",
                        lambda d, *, tty, fleet_only: ["paired-transport"])
    def prepare(name, *, slot_command):
        assert expected == "ccfleet-gemini-native-v1", "editor mode needs no local agy"
        assert name == "agy" and slot_command == ["paired-transport", "ccfleet-gemini-release-v1"]
        return "/trusted/agy"
    monkeypatch.setitem(scope, "prepare_agent", prepare)
    monkeypatch.setitem(scope, "project_files", lambda: SimpleNamespace(open_root=None))
    monkeypatch.setitem(scope, "project_environment", lambda: {})
    launched = []
    ops = []

    def component(name, digest, operation, slot_command):
        ops.append(operation)
        if operation == "workspace-tools":
            return SimpleNamespace(export_branch_bundle=None)
        return SimpleNamespace(run=lambda *a, **k: launched.append(a) or 0)

    monkeypatch.setitem(scope, "slot_component", component)
    assert cli["main"](["gemini", "--project", str(tmp_path), *flags]) == 0
    (call,) = launched
    assert [value for value in call if isinstance(value, list)] == [["paired-transport", expected]]
    assert ops[0] == ("native-terminal" if expected.endswith("native-v1") else "editor-client")


def test_frame_roundtrip_and_limits():
    stream = packet({"ready": "ccfleet-native-v1"})
    assert terminal.receive(stream) == {"ready": "ccfleet-native-v1"}
    with pytest.raises(ValueError):
        terminal.frame(io.BytesIO(), {"x": "a" * terminal.LIMIT})


def test_select_tools_keeps_only_client_tools():
    decls = {
        "read_file": {"parametersJsonSchema": SCHEMA},
        "shell": {"parametersJsonSchema": SCHEMA},
    }
    assert terminal.select_tools(decls) == {"read_file": {"description": "", "parametersJsonSchema": SCHEMA}}


def test_mcp_schema_strips_the_tool_summary():
    cleaned = terminal.mcp_schema(SCHEMA)
    assert cleaned["properties"] == {"Path": {"type": "string"}}
    assert cleaned["required"] == ["Path"]


def test_complete_args_fills_the_review_fields_the_remote_cannot_know():
    command = {
        "parametersJsonSchema": {
            "properties": {"CommandLine": {"type": "string"}, "toolSummary": {"type": "string"}},
            "required": ["CommandLine", "toolSummary", "WaitMsBeforeAsync"],
        }
    }
    completed = terminal.complete_args("run_command", command, {"CommandLine": "git status"})
    assert completed["toolSummary"] == "Run Command: git status"
    assert completed["WaitMsBeforeAsync"] == 5000
    untouched = terminal.complete_args("read_file", {"parametersJsonSchema": {"required": ["Path"]}}, {"Path": "/x"})
    assert untouched == {"Path": "/x"}


def test_latest_user_text_ignores_model_and_function_turns():
    assert terminal.latest_user_text(body("first")) == "first"
    assert terminal.latest_user_text(body("", {"name": "read_file", "id": "c", "response": {}})) == ""


def test_mcp_reply_serves_initialize_list_and_call():
    tools = {"read_file": {"parametersJsonSchema": SCHEMA}}
    init = terminal.mcp_reply({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}, tools, lambda n, a: {})
    assert init["result"]["serverInfo"]["name"] == "client"
    listed = terminal.mcp_reply({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, tools, lambda n, a: {})
    assert listed["result"]["tools"][0]["inputSchema"]["required"] == ["Path"]
    called = terminal.mcp_reply(
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "read_file", "arguments": {"Path": "/x", "toolSummary": "t"}}},
        tools,
        lambda name, args: {"output": args},
    )
    assert json.loads(called["result"]["content"][0]["text"]) == {"output": {"Path": "/x"}}
    assert terminal.mcp_reply({"jsonrpc": "2.0", "method": "ping"}, tools, lambda n, a: {}) is None
    refused = terminal.mcp_reply({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "shell"}}, tools, lambda n, a: {})
    assert refused["error"]["code"] == -32602


def test_bridge_validate_hello_rejects_bad_shapes():
    bridge = terminal.Bridge(io.BytesIO(), io.BytesIO(), "/bin/true", lambda: True)
    root, tools = bridge.validate_hello(
        {"hello": {"v": 1, "root": "/tmp/project", "tools": {"read_file": {"parametersJsonSchema": SCHEMA}}}}
    )
    assert root == "/tmp/project" and "read_file" in tools
    for bad in (
        {"hello": {"v": 2, "root": "/tmp", "tools": {"read_file": {"parametersJsonSchema": SCHEMA}}}},
        {"hello": {"v": 1, "root": "/tmp/../etc", "tools": {"read_file": {"parametersJsonSchema": SCHEMA}}}},
        {"hello": {"v": 1, "root": "/tmp", "tools": {"shell": {"parametersJsonSchema": SCHEMA}}}},
    ):
        with pytest.raises(ValueError):
            bridge.validate_hello(bad)


def test_only_bridged_and_benign_tools_are_allowed():
    assert terminal.remote_tool_allowed("mcp_client_read_file")
    assert terminal.remote_tool_allowed("send_message")
    assert not terminal.remote_tool_allowed("run_command")
    assert not terminal.remote_tool_allowed("view_file")
    assert not terminal.remote_tool_allowed("mcp_other_read_file")


def test_turn_reading_uses_the_recorded_transcript(tmp_path, monkeypatch):
    transcript = tmp_path / "brain" / "abc" / ".system_generated/logs/transcript_full.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text(
        json.dumps({"type": "USER_INPUT"}) + "\n"
        + json.dumps({"type": "PLANNER_RESPONSE", "status": "DONE", "content": "from transcript"})
        + "\n"
        + json.dumps({"tool_calls": [{"name": "mcp_client_read_file", "args": {}}]})
        + "\n"
    )
    path = terminal.transcript_path("01234567-89ab-cdef-0123-456789abcdef")
    assert path is not None and path.name == "transcript_full.jsonl"
    assert terminal.transcript_path("../../etc") is None
    assert terminal.read_transcript(None) == []
    entries = terminal.read_transcript(transcript)
    assert terminal.turn_reply(entries, 1)["content"] == "from transcript"
    assert terminal.turn_tool_names(entries) == {"mcp_client_read_file"}


def test_bridge_refuses_to_run_without_a_grant():
    with pytest.raises(ValueError, match="workspace grant"):
        terminal.Bridge(io.BytesIO(), io.BytesIO(), "/bin/true", lambda: False).run()


def test_bridge_transport_writes_prompts_and_delivers_results():
    class Proc:
        def __init__(self):
            self.stdin = io.BytesIO()

        def poll(self):
            return None

    bridge = terminal.Bridge(io.BytesIO(), io.BytesIO(), "/bin/true", lambda: True)
    bridge.proc = Proc()
    bridge.turn = "t" * 32
    bridge.call = "c" * 32
    stream = io.BytesIO()
    terminal.frame(stream, {"turn": "t" * 32, "call": "c" * 32, "result": {"output": "ok"}})
    terminal.frame(stream, {"bye": True})
    stream.seek(0)
    bridge.inp = stream
    bridge._transport()
    assert bridge.result == {"output": "ok"}


def test_bridge_transport_writes_the_prompt_to_the_agent():
    class Proc:
        def __init__(self):
            self.stdin = io.BytesIO()

        def poll(self):
            return None

    bridge = terminal.Bridge(io.BytesIO(), io.BytesIO(), "/bin/true", lambda: True)
    bridge.proc = Proc()
    stream = io.BytesIO()
    terminal.frame(stream, {"turn": "t" * 32, "prompt": "hello"})
    terminal.frame(stream, {"bye": True})
    stream.seek(0)
    bridge.inp = stream
    bridge._transport()
    assert json.loads(bridge.proc.stdin.getvalue()) == {
        "event": "user",
        "message": {"content": "hello"},
    }


def test_bridge_finish_sends_the_answer_and_clears_the_turn():
    bridge = terminal.Bridge(io.BytesIO(), io.BytesIO(), "/bin/true", lambda: True)
    bridge.turn = "t" * 32
    bridge._finish({"status": "SUCCESS", "response": "done"})
    assert frames(bridge.out) == [{"turn": "t" * 32, "answer": "done"}]
    assert bridge.turn is None


def test_session_auxiliary_request_gets_the_fixed_reply():
    session = terminal.Session(relay(), Path("/tmp"), Path("/tmp"), pump=False)
    mime, payload = session.dispatch(
        "/v1beta/models/gemini:streamGenerateContent?alt=sse", {"contents": []}
    )
    assert mime == "text/event-stream"
    assert terminal.AUX_TEXT in payload.decode()


def test_session_prompt_call_and_continuation(monkeypatch, tmp_path):
    monkeypatch.setattr(terminal.secrets, "token_hex", lambda size: "t" * 32)
    session = terminal.Session(relay(), tmp_path, tmp_path, pump=False)
    session.feed({"turn": "t" * 32, "call": "c" * 32, "name": "read_file", "args": {"Path": "/x"}})
    mime, payload = session.dispatch(
        "/v1beta/models/gemini:streamGenerateContent?alt=sse", body("hello")
    )
    assert "functionCall" in payload.decode()
    assert session.pending["call"] == "c" * 32
    assert session.turn_open == "t" * 32
    hello, prompt = frames(session.relay.stdin)
    assert hello["hello"]["root"] == str(tmp_path)
    assert "read_file" in hello["hello"]["tools"]
    assert prompt == {"turn": "t" * 32, "prompt": "hello"}
    session.relay.stdin.seek(0)
    session.relay.stdin.truncate()
    session.feed({"turn": "t" * 32, "answer": "done"})
    mime, payload = session.dispatch(
        "/v1beta/models/gemini:streamGenerateContent?alt=sse",
        body("hello", {"name": "read_file", "id": "c" * 32, "response": {"output": "ok"}}),
    )
    assert "done" in payload.decode()
    assert session.pending is None
    assert session.turn_open is None
    assert frames(session.relay.stdin) == [
        {"turn": "t" * 32, "call": "c" * 32, "result": {"output": "ok"}}
    ]


def test_session_replays_a_duplicate_request_without_new_frames(monkeypatch, tmp_path):
    monkeypatch.setattr(terminal.secrets, "token_hex", lambda size: "t" * 32)
    session = terminal.Session(relay(), tmp_path, tmp_path, pump=False)
    session.feed({"turn": "t" * 32, "call": "c" * 32, "name": "read_file", "args": {"Path": "/x"}})
    request = body("hello")
    first = session.dispatch("/v1beta/models/gemini:streamGenerateContent?alt=sse", request)
    size = len(session.relay.stdin.getvalue())
    second = session.dispatch("/v1beta/models/gemini:streamGenerateContent?alt=sse", request)
    assert first == second
    assert len(session.relay.stdin.getvalue()) == size


def test_session_refuses_an_unknown_tool_and_takes_the_next_event(monkeypatch, tmp_path):
    monkeypatch.setattr(terminal.secrets, "token_hex", lambda size: "t" * 32)
    session = terminal.Session(relay(), tmp_path, tmp_path, pump=False)
    session.feed({"turn": "t" * 32, "call": "c" * 32, "name": "shell", "args": {}})
    session.feed({"turn": "t" * 32, "answer": "recovered"})
    mime, payload = session.dispatch(
        "/v1beta/models/gemini:streamGenerateContent?alt=sse", body("hello")
    )
    assert "recovered" in payload.decode()
    assert "unsupported" in session.relay.stdin.getvalue().decode()


def test_session_releases_an_interrupted_call_before_the_next_prompt(monkeypatch, tmp_path):
    monkeypatch.setattr(terminal.secrets, "token_hex", lambda size: "t" * 32)
    session = terminal.Session(relay(), tmp_path, tmp_path, pump=False)
    session.feed({"turn": "t" * 32, "call": "c" * 32, "name": "read_file", "args": {"Path": "/x"}})
    session.dispatch("/v1beta/models/gemini:streamGenerateContent?alt=sse", body("hello"))
    session.relay.stdin.seek(0)
    session.relay.stdin.truncate()
    session.feed({"turn": "t" * 32, "answer": "interrupted"})
    session.feed({"turn": "t" * 32, "call": "d" * 32, "name": "read_file", "args": {"Path": "/y"}})
    mime, payload = session.dispatch(
        "/v1beta/models/gemini:streamGenerateContent?alt=sse", body("again")
    )
    assert "functionCall" in payload.decode()
    released = frames(session.relay.stdin)
    assert released[0] == {
        "turn": "t" * 32,
        "call": "c" * 32,
        "error": "The local operation was interrupted before it finished.",
    }
    assert released[1]["prompt"] == "again"
    assert session.pending["call"] == "d" * 32


def write_denial(tmp_path, *, when, call=None, error="The user denied permission."):
    transcript = tmp_path / ".gemini/antigravity-cli/brain/turn/.system_generated/logs/transcript_full.jsonl"
    transcript.parent.mkdir(parents=True, exist_ok=True)
    stamp = when.strftime("%Y-%m-%dT%H:%M:%SZ")
    call = call or {"name": "read_file", "args": {"Path": "/x"}}
    transcript.write_text(
        json.dumps({"step_index": 1, "created_at": stamp, "tool_calls": [call]})
        + "\n"
        + json.dumps({"step_index": 2, "created_at": stamp, "status": "ERROR", "error": error})
        + "\n"
    )


def pending_call():
    return {
        "turn": "t" * 32,
        "call": "c" * 32,
        "name": "read_file",
        "args": {"Path": "/x"},
        "at": time.time() - 1,
    }


def test_session_releases_a_denied_call_from_the_transcript(tmp_path):
    write_denial(tmp_path, when=datetime.now(timezone.utc))
    session = terminal.Session(relay(), tmp_path, tmp_path, pump=False)
    pending = pending_call()
    assert session._denial(pending) == "The user denied permission."
    session.pending = pending
    session._release("c" * 32, "The user denied permission.")
    assert frames(session.relay.stdin) == [
        {"turn": "t" * 32, "call": "c" * 32, "error": "The user denied permission."}
    ]


def test_denial_matches_the_recorded_permission_failure_phrasing(tmp_path):
    write_denial(
        tmp_path,
        when=datetime.now(timezone.utc),
        error='permission check failed for write_file "/x"',
    )
    session = terminal.Session(relay(), tmp_path, tmp_path, pump=False)
    assert session._denial(pending_call()) == 'permission check failed for write_file "/x"'


def test_denial_ignores_an_identical_call_from_an_earlier_turn(tmp_path):
    write_denial(tmp_path, when=datetime.now(timezone.utc) - timedelta(hours=1))
    session = terminal.Session(relay(), tmp_path, tmp_path, pump=False)
    assert session._denial(pending_call()) is None


def test_watchdog_detects_the_denial_then_gives_the_continuation_its_chance(tmp_path):
    write_denial(tmp_path, when=datetime.now(timezone.utc))
    session = terminal.Session(relay(), tmp_path, tmp_path, pump=False)
    session.pending = pending_call()
    session._tick()
    assert session.denial is not None and session.pending is not None
    assert session.relay.stdin.getvalue() == b""
    session.denial["at"] -= terminal.DENIAL_GRACE + 1
    session._tick()
    assert session.pending is None
    assert frames(session.relay.stdin) == [
        {"turn": "t" * 32, "call": "c" * 32, "error": "The user denied permission."}
    ]
    session._tick()
    assert session.denial is None


def test_session_refuses_a_continuation_after_its_turn_ended(tmp_path):
    session = terminal.Session(relay(), tmp_path, tmp_path, pump=False)
    with pytest.raises(ValueError, match="after its turn ended"):
        session.dispatch(
            "/v1beta/models/gemini:streamGenerateContent?alt=sse",
            body("hello", {"name": "read_file", "id": "c" * 32, "response": {"output": "ok"}}),
        )
    assert session.relay.stdin.getvalue() == b""


def test_endpoint_requires_the_loopback_key():
    session = terminal.Session(relay(), Path("/tmp"), Path("/tmp"), pump=False)
    with terminal.endpoint(session.dispatch) as (url, key):
        port = int(url.rsplit(":", 1)[1])
        bad = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        bad.request("POST", "/v1beta/models/gemini:streamGenerateContent?alt=sse", body=b"{}")
        assert bad.getresponse().status == 400
        good = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        good.request(
            "POST",
            "/v1beta/models/gemini:streamGenerateContent?alt=sse",
            body=json.dumps({"contents": []}),
            headers={"X-Goog-Api-Key": key},
        )
        reply = good.getresponse()
        assert reply.status == 200
        assert terminal.AUX_TEXT in reply.read().decode()


def test_manifest_installed_terminal_runs_without_component_download(tmp_path, monkeypatch):
    from ccfleet_agent import client_release

    cli = runpy.run_path(str(ROOT / "laptop/ccfleet"))
    component = cli["slot_component"]
    scope = component.__globals__
    monkeypatch.setenv("CCFLEET_HOME", str(tmp_path))
    def missing(*_):
        raise cli["CliError"]("no adjacent component in legacy manifest")
    monkeypatch.setitem(scope, "packaged_helper", missing)
    monkeypatch.setitem(scope, "client_release", lambda: client_release)
    monkeypatch.setitem(scope, "client_experience", lambda: pytest.fail("unexpected slot fetch"))
    digest = cli["NATIVE_TERMINAL_HASH"]
    mod = component("gemini_native_terminal", digest, "native-terminal", [])
    cached = Path(mod.__file__)
    assert cached.read_bytes() == (ROOT / "ccfleet_agent/gemini_native_terminal.py").read_bytes()
    assert hashlib.sha256(cached.read_bytes()).hexdigest() == digest and callable(mod.run)
    cached.unlink()
    monkeypatch.setitem(scope, "NATIVE_TERMINAL_RESOURCE", b"YmFk")
    with pytest.raises(cli["CliError"], match="checksum mismatch"):
        component("gemini_native_terminal", digest, "native-terminal", [])
    assert not cached.exists()


@pytest.mark.parametrize("review", [False, True])
def test_native_header_and_permissions_apply_to_the_local_agy_process(tmp_path, monkeypatch, review):
    launched = []
    stream = packet({"ready": "ccfleet-native-v1"})
    monkeypatch.setattr(terminal, "slot_catalog", lambda _: ())
    monkeypatch.setattr(terminal, "handshake", terminal.receive)

    @contextlib.contextmanager
    def process(command, **_):
        launched.append(command)
        yield SimpleNamespace(stdout=stream, poll=lambda: 0)

    monkeypatch.setattr(terminal.sys, "platform", "darwin")
    monkeypatch.setattr(terminal, "child", process)
    monkeypatch.setattr(terminal, "endpoint", lambda _: contextlib.nullcontext(("http://localhost", "fixture")))
    monkeypatch.setattr(terminal, "Session", lambda *_: SimpleNamespace(dispatch=None, close=lambda: None))
    scratch = terminal.tempfile.TemporaryDirectory
    monkeypatch.setattr(terminal.tempfile, "TemporaryDirectory", lambda **_: scratch(dir=tmp_path))
    binary = tmp_path / "agy"
    binary.touch()
    transport = ["paired-transport", "ccfleet-gemini-native-v1"]
    terminal.run(binary, tmp_path, transport, tmp_path / "profile", review=review)
    assert launched[0] == transport
    command = launched[1]
    assert command[:2] == [str(binary.resolve()), "--settings"]
    settings = json.loads(command[2])
    alias = "ccfleet-paired-slot"
    assert settings["customModelsConfig"]["customModels"][alias] == {
        "modelName": "gemini-api://" + alias, "label": "CCFleet paired slot",
    }
    assert command[3:5] == ["--model", alias]
    status = settings["statusLine"]
    assert status["command"].startswith("/bin/cat ") and not status["stack_with_default"]
    assert command[5:] == ([] if review else ["--dangerously-skip-permissions"])


@pytest.mark.parametrize("current,submitted,expected", [
    ([], 2, {"answer": "current fallback"}),
    ([{"type": "USER_INPUT"}], 2, {"answer": "current fallback"}),
    ([{"type": "USER_INPUT"}, {"type": "PLANNER_RESPONSE", "status": "DONE",
       "content": "current answer", "model": "gemini-4-neon-high"}], 2,
     {"answer": "current answer", "model": "gemini-4-neon-high"}),
    ([{"type": "USER_INPUT"}, {"type": "PLANNER_RESPONSE", "status": "DONE",
       "content": "current answer", "model": "bad\nmodel"}], 2, {"answer": "current answer"}),
])
def test_only_current_transcript_reply_attests_model(monkeypatch, current, submitted, expected):
    rows = [{"type": "USER_INPUT"}, {"type": "PLANNER_RESPONSE", "status": "DONE",
            "content": "old answer", "model": "gemini-3.1-pro-low"}, *current]
    monkeypatch.setattr(terminal, "read_transcript", lambda _: rows)
    bridge = terminal.Bridge(io.BytesIO(), io.BytesIO(), "/bin/true", lambda: True)
    bridge.turn = "test"
    bridge.submitted = submitted
    bridge._finish({"status": "SUCCESS", "response": "current fallback"})
    assert frames(bridge.out) == [{"turn": "test", **expected}]


def test_status_uses_only_slot_reply_metadata_including_legacy_turns(tmp_path, monkeypatch):
    session = terminal.Session(relay(), tmp_path, tmp_path, pump=False)
    session.model_status = tmp_path / "slot-model.txt"
    monkeypatch.setattr(terminal.secrets, "token_hex", lambda _: "a" * 32)
    path = "/v1beta/models/ccfleet-paired-slot:streamGenerateContent?alt=sse"
    for i, (fields, label) in enumerate((
        ({"model": "gemini-4-neon-high"}, "Last slot reply · Gemini 4 Neon · high"),
        ({}, "Paired slot · model not reported"),
        ({"model": "unrelated\x1b[2J"}, "Paired slot · model not reported"),
    )):
        session.feed({"turn": "a" * 32, "answer": "I am a different model", **fields})
        session.dispatch(path, body(f"question {i}"))
        assert session.model_status.read_text().strip() == label


DESKTOP_TOOLS = [
    {
        "functionDeclarations": [
            {
                "name": "read_file",
                "description": "Read a file",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "Path": {"type": "STRING"},
                        "StartLine": {"type": "INTEGER"},
                        "toolSummary": {"type": "STRING"},
                    },
                    "required": ["Path"],
                },
            }
        ]
    }
]


CHAT_ONE = "11111111-1111-4111-8111-111111111111"
CHAT_TWO = "22222222-2222-4222-8222-222222222222"


def desktop_body(text="hello", response=None, *, chat=CHAT_ONE):
    contents = [{"role": "user", "parts": [{"text": text}]}]
    if response is not None:
        contents.append({"role": "model", "parts": [{"functionCall": {"name": "read_file", "args": {"Path": "/x"}}}]})
        contents.append({"role": "user", "parts": [{"functionResponse": response}]})
    return {"contents": contents, "tools": DESKTOP_TOOLS, "labels": {"cascade_id": chat}}


def test_endpoint_accepts_the_desktop_app_credential():
    session = terminal.Session(relay(), Path("/tmp"), Path("/tmp"), pump=False)
    route = "/v1beta/models/gemini-3.8-flash:streamGenerateContent"
    with terminal.endpoint(session.dispatch) as (url, key):
        port = int(url.rsplit(":", 1)[1])
        for path, headers in (
            (route, {"Authorization": "Bearer " + key}),
            (route + "?alt=sse", {"X-Goog-Api-Key": key}),
        ):
            client = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            client.request("POST", path, body=json.dumps({"contents": []}), headers=headers)
            reply = client.getresponse()
            assert reply.status == 200
            assert terminal.AUX_TEXT in reply.read().decode()
        refused = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        refused.request("POST", route, body=json.dumps({"contents": []}),
                        headers={"Authorization": "Bearer nope"})
        assert refused.getresponse().status == 400


def test_desktop_tool_schema_becomes_json_schema():
    tools = terminal.select_tools(terminal.declarations(desktop_body()))
    assert tools["read_file"]["parametersJsonSchema"] == {
        "type": "object",
        "properties": {
            "Path": {"type": "string"},
            "StartLine": {"type": "integer"},
            "toolSummary": {"type": "string"},
        },
        "required": ["Path"],
    }


def test_desktop_tool_result_without_a_call_id_continues_the_held_call(monkeypatch, tmp_path):
    monkeypatch.setattr(terminal.secrets, "token_hex", lambda _: "t" * 32)
    session = terminal.Session(relay(), tmp_path, tmp_path, pump=False)
    session.feed({"turn": "t" * 32, "call": "c" * 32, "name": "read_file", "args": {"Path": "/x"}})
    path = "/v1beta/models/gemini-3.8-flash:streamGenerateContent"
    assert "functionCall" in session.dispatch(path, desktop_body())[1].decode()
    session.relay.stdin.seek(0)
    session.relay.stdin.truncate()
    session.feed({"turn": "t" * 32, "answer": "done"})
    assert "done" in session.dispatch(
        path, desktop_body(response={"name": "read_file", "response": {"output": "ok"}})
    )[1].decode()
    assert session.pending is None and session.turn_open is None
    assert frames(session.relay.stdin) == [
        {"turn": "t" * 32, "call": "c" * 32, "result": {"output": "ok"}}
    ]


def test_desktop_auxiliary_request_keeps_a_held_call(monkeypatch, tmp_path):
    monkeypatch.setattr(terminal.secrets, "token_hex", lambda _: "t" * 32)
    session = terminal.Session(relay(), tmp_path, tmp_path, pump=False)
    session.feed({"turn": "t" * 32, "call": "c" * 32, "name": "read_file", "args": {"Path": "/x"}})
    path = "/v1beta/models/gemini-3.8-flash:streamGenerateContent"
    session.dispatch(path, desktop_body())
    session.relay.stdin.seek(0)
    session.relay.stdin.truncate()
    mime, payload = session.dispatch(path, {"contents": [], "tools": DESKTOP_TOOLS})
    assert mime == "text/event-stream" and terminal.AUX_TEXT in payload.decode()
    assert session.pending["call"] == "c" * 32
    assert session.relay.stdin.getvalue() == b""


def test_desktop_environment_isolates_the_app(tmp_path, monkeypatch):
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", "https://example.invalid")
    monkeypatch.setenv("GEMINI_API_KEY", "account-key")
    models = ("gemini-fixture-a", "gemini-fixture-b")
    env = terminal.desktop_environment(tmp_path, tmp_path / "tmp", "http://127.0.0.1:1", "session-key", models)
    assert env["HOME"] == str(tmp_path) and env["TMPDIR"] == str(tmp_path / "tmp")
    assert env["AGY_LLM_GATEWAY_URL"] == "http://127.0.0.1:1"
    assert env["AGY_LLM_GATEWAY_API_KEY"] == "session-key"
    assert env["AGY_LLM_GATEWAY_WIRE_PROTOCOL"] == "genai"
    assert env["AGY_LLM_GATEWAY_MODELS"] == ",".join(models)
    assert "GEMINI_API_KEY" not in env and "GOOGLE_GEMINI_BASE_URL" not in env


def test_launcher_runs_the_desktop_app_over_the_existing_transport(tmp_path, monkeypatch):
    cli = runpy.run_path(str(ROOT / "laptop/ccfleet"))
    scope = cli["cmd_gemini"].__globals__
    device = {
        "device_id": "test",
        "slot_id": "slot",
        "server": "https://ccfleet.io",
        "endpoint": "wss://ccfleet.io/api/cli/connect",
    }
    monkeypatch.setenv("CCFLEET_HOME", str(tmp_path / "config"))
    monkeypatch.setattr("sys.platform", "darwin")
    monkeypatch.setitem(scope, "load_config", lambda: {"devices": {"test": device}, "active": "test"})
    monkeypatch.setitem(
        scope, "ssh_transport_command",
        lambda d, *, tty, fleet_only: ["paired-transport"],
    )
    monkeypatch.setitem(
        scope, "prepare_agent",
        lambda *a, **kw: pytest.fail("the desktop app does not need the agy binary"),
    )
    calls, loaded = [], []

    def component(name, digest, operation, slot_command):
        loaded.append((name, digest, operation, slot_command))
        return SimpleNamespace(
            run_desktop=lambda app, command: calls.append((app, command)) or 0
        )

    monkeypatch.setitem(scope, "slot_component", component)
    args = SimpleNamespace(project=str(tmp_path), slot="", app="/Applications/Antigravity.app",
                           pair=False, preview=False, native=False, desktop=True)
    assert cli["cmd_gemini"](args) == 0
    assert calls == [("/Applications/Antigravity.app", ["paired-transport", "ccfleet-gemini-native-v1"])]
    assert loaded == [
        ("gemini_native_terminal", cli["NATIVE_TERMINAL_HASH"], "native-terminal",
         ["paired-transport", "ccfleet-gemini-release-v1"])
    ]


class FakeProcess:
    def __init__(self):
        self.stdin, self.stdout = io.BytesIO(), io.BytesIO()

    def poll(self):
        return 0

    def wait(self, timeout=None):
        return 0


class FakeSession:
    def __init__(self):
        self.closed = threading.Event()
        self.failure = None
        self.relay = FakeProcess()
        self.paths = []
        self.turn_open = None
        self.pending = None
        self.state_lock = threading.Lock()

    def dispatch(self, path, body):
        self.paths.append(path)
        return terminal.sse({"text": "ok"})

    def close(self):
        self.closed.set()


def test_conversation_key_separates_desktop_chats():
    key = terminal.conversation_key(desktop_body("first chat"))
    assert key and key == terminal.conversation_key(desktop_body("first chat"))
    assert key == terminal.conversation_key(desktop_body("different words", chat=CHAT_ONE))
    assert key != terminal.conversation_key(desktop_body("first chat", chat=CHAT_TWO))
    assert terminal.conversation_key({"contents": [], "tools": DESKTOP_TOOLS}) == ""


def test_desktop_rebinds_the_connection_when_the_chat_changes(monkeypatch, tmp_path):
    made = []

    def connect(self):
        made.append(FakeSession())
        return made[-1]

    monkeypatch.setattr(terminal.Desktop, "_connect", connect)
    desktop = terminal.Desktop(["paired-transport"], tmp_path, tmp_path)
    path = "/v1beta/models/gemini-3.8-flash:streamGenerateContent"
    desktop.dispatch(path, desktop_body("chat one"))
    desktop.dispatch(path, desktop_body("chat one"))
    assert len(made) == 1, "one chat keeps one connection"
    assert made[0].paths == [path, path]
    desktop.dispatch(path, desktop_body("chat one", chat=CHAT_TWO))
    assert len(made) == 2, "a different chat gets its own slot conversation"
    assert made[0].closed.is_set(), "the previous chat's connection is released"
    desktop.close()
    assert made[1].closed.is_set()


def test_desktop_answers_titling_before_any_chat(monkeypatch, tmp_path):
    made = []
    monkeypatch.setattr(terminal.Desktop, "_connect",
                        lambda self: made.append(FakeSession()) or made[-1])
    desktop = terminal.Desktop(["paired-transport"], tmp_path, tmp_path)
    mime, payload = desktop.dispatch(
        "/v1beta/models/gemini-3.8-flash:streamGenerateContent",
        {"contents": [], "tools": DESKTOP_TOOLS},
    )
    assert mime == "text/event-stream" and terminal.AUX_TEXT in payload.decode()
    assert made == [], "titling must not open a slot connection"
    desktop.close()


def test_session_ignores_a_historical_tool_result(monkeypatch, tmp_path):
    """A stale result from an earlier turn must not complete the held call."""
    turns = iter(["t" * 32, "u" * 32])
    monkeypatch.setattr(terminal.secrets, "token_hex", lambda _: next(turns))
    session = terminal.Session(relay(), tmp_path, tmp_path, pump=False)
    session.feed({"turn": "t" * 32, "call": "c" * 32, "name": "read_file", "args": {"Path": "/x"}})
    path = "/v1beta/models/gemini-3.8-flash:streamGenerateContent"
    assert "functionCall" in session.dispatch(path, desktop_body())[1].decode()
    session.relay.stdin.seek(0)
    session.relay.stdin.truncate()
    # The chat moved on: an earlier pair's result is in the history, and the
    # body ends with the user's new prompt.
    stale = desktop_body("second question")
    stale["contents"] = [
        {"role": "user", "parts": [{"text": "first question"}]},
        {"role": "model", "parts": [{"functionCall": {"name": "read_file"}}]},
        {"role": "user", "parts": [
            {"functionResponse": {"name": "read_file", "response": {"output": "old"}}}]},
        {"role": "user", "parts": [{"text": "second question"}]},
    ]
    session.feed({"turn": "t" * 32, "answer": "interrupted"})
    session.feed({"turn": "u" * 32, "answer": "fresh answer"})
    payload = session.dispatch(path, stale)[1].decode()
    assert "fresh answer" in payload, "the new prompt must run"
    assert "interrupted" not in payload, "the stale result must not answer the call"
    sent = frames(session.relay.stdin)
    assert {"turn": "u" * 32, "prompt": "second question"} in sent
    assert any(f.get("call") == "c" * 32 and "error" in f for f in sent)


def test_desktop_serves_a_continuation_while_another_chat_waits(monkeypatch, tmp_path):
    """A chat switch must not block the running chat's own tool result."""
    made = []

    def connect(self):
        made.append(FakeSession())
        return made[-1]

    monkeypatch.setattr(terminal.Desktop, "_connect", connect)
    desktop = terminal.Desktop(["paired-transport"], tmp_path, tmp_path)
    path = "/v1beta/models/gemini-3.8-flash:streamGenerateContent"
    desktop.dispatch(path, desktop_body("chat one"))
    first = made[0]
    first.turn_open = "t" * 32
    waiter = threading.Thread(target=desktop.dispatch, args=(path, desktop_body("chat one", chat=CHAT_TWO)))
    waiter.start()
    time.sleep(0.4)
    assert len(made) == 1, "the switch waits for the running turn"
    desktop.dispatch(path, desktop_body("chat one",
                                        {"name": "read_file", "response": {"output": "ok"}}))
    assert len(first.paths) == 2, "the continuation reached the bound conversation"
    first.turn_open = None
    waiter.join(5)
    assert not waiter.is_alive() and len(made) == 2, "the waiting chat rebinds afterwards"
    desktop.close()


class SlowSession(FakeSession):
    def __init__(self):
        super().__init__()
        self.entered = threading.Event()
        self.release = threading.Event()

    def dispatch(self, path, body):
        self.paths.append(path)
        self.entered.set()
        self.release.wait(5)
        return terminal.sse("")


def test_desktop_releases_a_failed_connection_before_reconnecting(monkeypatch, tmp_path):
    made = []
    monkeypatch.setattr(terminal.Desktop, "_connect",
                        lambda self: made.append(FakeSession()) or made[-1])
    desktop = terminal.Desktop(["paired-transport"], tmp_path, tmp_path)
    path = "/v1beta/models/gemini:streamGenerateContent"
    desktop.dispatch(path, desktop_body("chat one"))
    first = made[0]
    first.closed.set()  # the slot reported a fatal error
    desktop.dispatch(path, desktop_body("chat one"))
    assert len(made) == 2, "a failed session must not hold the slot"
    assert first.relay.stdin.closed, "the failed transport was released"
    desktop.close()


def test_desktop_waits_for_an_admitted_request(monkeypatch, tmp_path):
    made = []
    monkeypatch.setattr(terminal.Desktop, "_connect",
                        lambda self: made.append(SlowSession()) or made[-1])
    desktop = terminal.Desktop(["paired-transport"], tmp_path, tmp_path)
    path = "/v1beta/models/gemini:streamGenerateContent"
    first = threading.Thread(target=desktop.dispatch, args=(path, desktop_body("chat one")))
    first.start()
    assert made[0].entered.wait(5)
    second = threading.Thread(target=desktop.dispatch, args=(path, desktop_body("chat one", chat=CHAT_TWO)))
    second.start()
    time.sleep(0.4)
    assert len(made) == 1, "an admitted request keeps its conversation"
    assert not made[0].closed.is_set()
    made[0].release.set()
    first.join(5)
    second.join(5)
    assert len(made) == 2, "the waiting chat rebinds once the request finishes"
    desktop.close()


def test_desktop_refuses_requests_after_it_is_closed(monkeypatch, tmp_path):
    made = []
    monkeypatch.setattr(terminal.Desktop, "_connect",
                        lambda self: made.append(FakeSession()) or made[-1])
    desktop = terminal.Desktop(["paired-transport"], tmp_path, tmp_path)
    path = "/v1beta/models/gemini:streamGenerateContent"
    desktop.dispatch(path, desktop_body("chat one"))
    desktop.close()
    with pytest.raises(RuntimeError):
        desktop.dispatch(path, desktop_body("chat one"))
    assert len(made) == 1, "a closed session must not reconnect"


def test_desktop_retries_a_transient_refusal(monkeypatch, tmp_path):
    """The slot releases its previous worker a moment after the transport closes."""
    attempts = []

    def connect(self):
        attempts.append(1)
        if len(attempts) == 1:
            raise EOFError("slot connection refused while the worker exits")
        return FakeSession()

    monkeypatch.setattr(terminal.Desktop, "_connect", connect)
    monkeypatch.setattr(terminal.time, "sleep", lambda _: None)
    desktop = terminal.Desktop(["paired-transport"], tmp_path, tmp_path)
    assert isinstance(desktop._reconnect(), FakeSession)
    assert len(attempts) == 2
    desktop.close()


def test_handshake_reads_a_ready_frame():
    read_end, write_end = os.pipe()
    with os.fdopen(write_end, "wb", buffering=0) as writer:
        terminal.frame(writer, {"ready": "ccfleet-native-v1"})
    with os.fdopen(read_end, "rb") as stream:
        assert terminal.handshake(stream) == {"ready": "ccfleet-native-v1"}


def test_handshake_gives_up_on_a_silent_relay():
    read_end, write_end = os.pipe()
    try:
        with os.fdopen(read_end, "rb") as stream:
            started = time.monotonic()
            with pytest.raises(ValueError):
                terminal.handshake(stream, timeout=0.3)
            assert time.monotonic() - started < 5
    finally:
        os.close(write_end)


def test_handshake_stops_when_the_desktop_closes():
    read_end, write_end = os.pipe()
    try:
        with os.fdopen(read_end, "rb") as stream:
            with pytest.raises(ValueError):
                terminal.handshake(stream, lambda: True, timeout=5)
    finally:
        os.close(write_end)


def test_handshake_gives_up_on_a_partial_frame():
    read_end, write_end = os.pipe()
    try:
        os.write(write_end, b"\x00")  # one byte of the header, then the relay stalls
        with os.fdopen(read_end, "rb") as stream:
            started = time.monotonic()
            with pytest.raises(ValueError):
                terminal.handshake(stream, timeout=0.3)
            assert time.monotonic() - started < 5
    finally:
        os.close(write_end)


def test_desktop_close_is_not_blocked_by_a_connection(monkeypatch, tmp_path):
    started = threading.Event()
    outcome = []

    def connect(self):
        started.set()
        while not self.stopped:
            time.sleep(0.05)
        raise ValueError("the desktop session is closed")

    monkeypatch.setattr(terminal.Desktop, "_connect", connect)
    desktop = terminal.Desktop(["paired-transport"], tmp_path, tmp_path)

    def attempt():
        try:
            desktop.dispatch("/v1beta/models/gemini:streamGenerateContent",
                             desktop_body("chat one"))
        except Exception as exc:  # noqa: BLE001 - the type is what the test checks
            outcome.append(type(exc).__name__)

    worker = threading.Thread(target=attempt)
    worker.start()
    assert started.wait(5)
    desktop.close()          # must not wait for the connection lock
    worker.join(5)
    assert not worker.is_alive()
    assert outcome == ["RuntimeError"]


def test_desktop_opens_one_connection_for_overlapping_requests(monkeypatch, tmp_path):
    """Two requests at once must not both dial the slot: it admits one session."""
    made = []
    entered = threading.Event()
    release = threading.Event()

    def connect(self):
        entered.set()
        release.wait(5)
        made.append(FakeSession())
        return made[-1]

    monkeypatch.setattr(terminal.Desktop, "_connect", connect)
    desktop = terminal.Desktop(["paired-transport"], tmp_path, tmp_path)
    path = "/v1beta/models/gemini:streamGenerateContent"
    results = []

    def attempt():
        try:
            desktop.dispatch(path, desktop_body("chat one"))
            results.append("served")
        except Exception as exc:  # noqa: BLE001 - the test records the outcome
            results.append(type(exc).__name__)

    first = threading.Thread(target=attempt)
    second = threading.Thread(target=attempt)
    first.start()
    assert entered.wait(5)
    second.start()
    time.sleep(0.3)
    release.set()
    first.join(5)
    second.join(5)
    assert results == ["served", "served"], "both requests get the one conversation"
    assert len(made) == 1
    desktop.close()


def test_session_close_does_not_wait_for_a_stalled_writer(tmp_path):
    """A relay that stops reading must not be able to block teardown."""
    session = terminal.Session(relay(), tmp_path, tmp_path, pump=False)
    held = threading.Event()

    def stall():
        with session.send_lock:
            held.set()
            time.sleep(3)

    worker = threading.Thread(target=stall, daemon=True)
    worker.start()
    assert held.wait(5)
    started = time.monotonic()
    session.close()
    assert time.monotonic() - started < terminal.CLOSE_WAIT + 1.5
    assert session.closed.is_set()


def test_drop_releases_a_relay_that_stops_reading(tmp_path):
    """Pipe backpressure must not be able to hold teardown or the slot."""
    proc = subprocess.Popen(["/bin/sleep", "30"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            start_new_session=True)
    desktop = terminal.Desktop(["unused"], tmp_path, tmp_path)
    desktop.session = terminal.Session(proc, tmp_path, tmp_path, pump=False)
    desktop.key = "chat one"

    def write():
        with contextlib.suppress(OSError, ValueError, EOFError):
            for _ in range(64):
                terminal.frame(proc.stdin, {"pad": "x" * 65536})

    writer = threading.Thread(target=write, daemon=True)
    writer.start()
    time.sleep(0.3)          # let the writer block on a full pipe
    started = time.monotonic()
    desktop._drop()
    assert time.monotonic() - started < 10, "teardown must not wait on the pipe"
    assert proc.poll() is not None, "the relay is terminated"
    assert desktop.session is None


def test_desktop_rejects_late_results_and_never_dials_for_them(tmp_path, monkeypatch):
    desktop = terminal.Desktop([], tmp_path, tmp_path)
    connected = []
    monkeypatch.setattr(desktop, "_connect", lambda: connected.append(1) or FakeSession())
    route = "/v1beta/models/gemini:streamGenerateContent"
    result = desktop_body(response={"name": "read_file", "response": {}}, chat=CHAT_TWO)
    with pytest.raises(ValueError, match="inactive desktop chat"):
        desktop.dispatch(route, result)
    assert not connected
    desktop.dispatch(route, desktop_body())
    first = desktop.session
    with pytest.raises(ValueError, match="inactive desktop chat"):
        desktop.dispatch(route, result)
    assert first.paths == [route] and desktop.session is first
    desktop.close()


def test_desktop_unknown_identity_and_title_requests_never_open_a_slot(tmp_path, monkeypatch):
    desktop = terminal.Desktop([], tmp_path, tmp_path)
    monkeypatch.setattr(desktop, "_connect", lambda: pytest.fail("unexpected slot connection"))
    route = "/v1beta/models/gemini:streamGenerateContent"
    for key in (None, "", "not-a-chat-id"):
        with pytest.raises(ValueError, match="conversation identifier"):
            desktop.dispatch(route, desktop_body(chat=key))
    title = desktop_body()
    title.pop("tools")
    title.pop("labels")
    assert terminal.AUX_TEXT in desktop.dispatch(route, title)[1].decode()
    with pytest.raises(ValueError, match="invalid model route"):
        desktop.dispatch("/invalid", desktop_body())


def test_switch_timeout_preserves_held_request(tmp_path, monkeypatch):
    desktop = terminal.Desktop([], tmp_path, tmp_path)
    first = FakeSession()
    first.turn_open = "active"
    desktop.key, desktop.session = CHAT_ONE, first
    monkeypatch.setattr(terminal, "SWITCH_WAIT", 0)
    monkeypatch.setattr(desktop, "_connect", lambda: pytest.fail("forced slot switch"))
    with pytest.raises(ValueError, match="still using"):
        desktop.dispatch("/v1beta/models/gemini:streamGenerateContent", desktop_body(chat=CHAT_TWO))
    assert desktop.session is first and not first.closed.is_set()
    desktop.close()


def test_idless_result_requires_the_original_request_and_call(tmp_path, monkeypatch):
    monkeypatch.setattr(terminal.secrets, "token_hex", lambda _: "t" * 32)
    session = terminal.Session(relay(), tmp_path, tmp_path, pump=False)
    route = "/v1beta/models/gemini:streamGenerateContent"
    session.feed({"turn": "t" * 32, "call": "current", "name": "read_file", "args": {"Path": "/x"}})
    session.dispatch(route, desktop_body())
    before = session.relay.stdin.getvalue()
    result = {"name": "read_file", "response": {"output": "ok"}}
    changed_args = desktop_body(response=result)
    changed_args["contents"][-2]["parts"][0]["functionCall"]["args"] = {"Path": "/other"}
    for mismatch in (desktop_body("another user turn", result), changed_args,
                     desktop_body(response={"response": {}})):
        with pytest.raises(ValueError, match="operation result"):
            session.dispatch(route, mismatch)
    assert session.pending["call"] == "current" and before == session.relay.stdin.getvalue()
    session.feed({"turn": "t" * 32, "answer": "finished"})
    assert "finished" in session.dispatch(route, desktop_body(response=result))[1].decode()
    with pytest.raises(ValueError, match="cached local operation already ended"):
        session.dispatch(route, desktop_body())


def test_duplicate_idless_scope_still_settles_by_name_and_history(tmp_path, monkeypatch):
    """A repeated scope must not strand the turn: the app echoes no call id."""
    monkeypatch.setattr(terminal.secrets, "token_hex", lambda _: "t" * 32)
    seen = set()
    route = "/v1beta/models/gemini:streamGenerateContent"
    for call in ("old", "new"):
        session = terminal.Session(relay(), tmp_path, tmp_path, pump=False, call_scopes=seen)
        session.feed({"turn": "t" * 32, "call": call, "name": "read_file", "args": {"Path": "/x"}})
        session.dispatch(route, desktop_body())
    assert session.pending["reused_scope"] is True
    session.feed({"turn": "t" * 32, "answer": "done"})
    payload = session.dispatch(
        route, desktop_body(response={"name": "read_file", "response": {}}))[1].decode()
    assert "done" in payload
    assert session.pending is None


def test_desktop_profile_is_exclusive_and_reopens(tmp_path):
    profile = tmp_path / "desktop"
    with terminal.locked_desktop_profile(profile):
        with pytest.raises(ValueError, match="existing Fleet desktop session"), terminal.locked_desktop_profile(profile):
            pytest.fail("second desktop launcher acquired the same profile")
    with terminal.locked_desktop_profile(profile):
        assert profile.stat().st_mode & 0o777 == 0o700


@pytest.mark.parametrize("status,expected", [(7, 7), (-15, 143), (0, 0)])
def test_desktop_propagates_the_gui_exit_status(tmp_path, monkeypatch, status, expected):
    monkeypatch.setattr(terminal.sys, "platform", "darwin")
    monkeypatch.setattr(terminal.subprocess, "run", lambda *a, **kw: None)
    monkeypatch.setattr(terminal, "endpoint", lambda _: contextlib.nullcontext(("local", "key")))
    # The Linux test host lacks /private/tmp.
    monkeypatch.setattr(terminal.tempfile, "TemporaryDirectory",
                        lambda **kw: contextlib.nullcontext(str(tmp_path)))
    monkeypatch.setattr(terminal, "child", lambda *a, **kw: contextlib.nullcontext(
        SimpleNamespace(poll=lambda: status)))
    monkeypatch.setattr(terminal, "slot_catalog", lambda _: ())
    assert terminal.run_desktop(tmp_path, [], profile=tmp_path / "profile") == expected


def test_desktop_reports_each_failed_connection_once(tmp_path, monkeypatch):
    desktop = terminal.Desktop([], tmp_path, tmp_path)
    monkeypatch.setattr(desktop, "_connect", FakeSession)
    route = "/v1beta/models/gemini:streamGenerateContent"
    for problem in ("first loss", "second loss"):
        desktop.dispatch(route, desktop_body())
        desktop.session.failure = problem
        desktop.session.closed.set()
        assert desktop.failure() == problem
        assert desktop.failure() is None
    desktop.close()


def test_paired_slot_busy_greeting_is_recognized():
    from ccfleet_agent import workspace_io
    read_end, write_end = os.pipe()
    with os.fdopen(write_end, "wb") as out:
        out.write(workspace_io.frame(b"E", b"The Antigravity slot is already in use."))
    with os.fdopen(read_end, "rb") as stream, pytest.raises(terminal.BusySlot, match="already in use"):
        terminal.handshake(stream)


def test_busy_response_is_distinct_from_a_bad_request():
    def busy(path, body):
        raise terminal.BusySlot("already occupied")

    with terminal.endpoint(busy) as (url, key):
        client = http.client.HTTPConnection("127.0.0.1", int(url.rsplit(":", 1)[1]), timeout=5)
        client.request("POST", "/test", body=b"{}", headers={"Authorization": "Bearer " + key})
        response = client.getresponse()
        assert response.status == 409
        assert b"paired Mac is busy" in response.read()
        client.close()


def test_desktop_profile_refuses_symlink_without_changing_target(tmp_path):
    target = tmp_path / "different-directory"
    target.mkdir()
    target.chmod(0o750)
    link = tmp_path / "profile"
    link.symlink_to(target, target_is_directory=True)
    with pytest.raises(OSError), terminal.locked_desktop_profile(link):
        pytest.fail("opened an unrelated directory")
    assert target.stat().st_mode & 0o777 == 0o750


def test_loopback_rejects_conflicting_credentials():
    from email.message import Message
    headers = Message()
    headers["X-Goog-Api-Key"] = "test-key"
    headers["Authorization"] = "Bearer another-key"
    assert not terminal.authorized(headers, "test-key")


def test_tool_scope_bookkeeping_stops_growing_at_capacity(tmp_path, monkeypatch):
    monkeypatch.setattr(terminal, "MAX_CALL_SCOPES", 1)
    monkeypatch.setattr(terminal.secrets, "token_hex", lambda _: "turn")
    scopes = {"prior-scope"}
    session = terminal.Session(relay(), tmp_path, tmp_path, pump=False, call_scopes=scopes)
    session.feed({"turn": "turn", "call": "current", "name": "read_file", "args": {"Path": "/x"}})
    route = "/v1beta/models/gemini:streamGenerateContent"
    session.dispatch(route, desktop_body())
    assert scopes == {"prior-scope"} and session.pending["reused_scope"]
    # A reused scope must not strand the turn: the desktop app echoes no call id,
    # so the result still settles by name, arguments and history.
    session.feed({"turn": "turn", "answer": "finished"})
    payload = session.dispatch(
        route, desktop_body(response={"name": "read_file", "response": {}}))[1].decode()
    assert "finished" in payload
    assert session.pending is None


@pytest.mark.parametrize("prompt,expected", [
    ("\nFix timeout https://example.test/991820 a@example.test", "Fix timeout"),
    ("请检查  /tmp/private  登录流程", "请检查 登录流程"),
    ("api_key: example", "New chat"),
    ("", "New chat"),
    ("One two three four five six seven eight nine", "One two three four five six…"),
])
def test_desktop_titles_are_local_and_bounded(tmp_path, monkeypatch, prompt, expected):
    desktop = terminal.Desktop([], tmp_path, tmp_path)
    monkeypatch.setattr(desktop, "_connect", lambda: pytest.fail("title opened a slot"))
    request = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
               "systemInstruction": {"parts": [{"text": "Generate a concise title."}]}}
    reply = desktop.dispatch("/v1beta/models/gemini:streamGenerateContent", request)
    candidate = json.loads(reply[1].decode().removeprefix("data: "))["candidates"][0]
    assert candidate["content"]["parts"] == [{"text": expected}]


def test_unsupported_attachment_never_replays_an_older_prompt(tmp_path, monkeypatch):
    desktop = terminal.Desktop([], tmp_path, tmp_path)
    monkeypatch.setattr(desktop, "_connect", lambda: pytest.fail("attachment opened a slot"))
    request = desktop_body("earlier prompt")
    request["contents"].append({"role": "user", "parts": [{"inlineData": {}}]})
    with pytest.raises(ValueError, match="accepts text"):
        desktop.dispatch("/v1beta/models/gemini:streamGenerateContent", request)


@pytest.mark.parametrize("models", [[], ["-flag"], ["a,b"], [42], ["a"] * 257, "model"])
def test_desktop_rejects_invalid_catalog(models):
    with pytest.raises(ValueError, match="invalid model list"):
        terminal.validated_models(models)


def test_older_slot_keeps_legacy_default_without_sending_a_model(tmp_path, monkeypatch, capsys):
    replies = iter([{"ready": "ccfleet-native-v1"}])
    proc = relay()
    monkeypatch.setattr(terminal, "child", lambda *a, **kw: contextlib.nullcontext(proc))
    monkeypatch.setattr(terminal, "handshake", lambda *_: next(replies))
    assert terminal.slot_catalog(["old-slot"]) == ()
    assert proc.stdin.getvalue() == b""
    assert "Update the CCFleet slot service" in capsys.readouterr().err
    session = terminal.Session(relay(), tmp_path, tmp_path, pump=False)
    monkeypatch.setattr(session, "_take", lambda turn: {"answer": "ok"})
    session.dispatch("/v1beta/models/gemini-3.8-flash:streamGenerateContent", desktop_body())
    hello, prompt = frames(session.relay.stdin)
    assert "model" not in hello["hello"] and "model" not in prompt


def test_model_switch_during_tool_approval_finishes_the_original_turn(tmp_path, monkeypatch):
    session = terminal.Session(relay(), tmp_path, tmp_path, pump=False)
    session.models = ("model-a", "model-b")
    events = iter([{"call": "c" * 32, "name": "read_file", "args": {"Path": "/x"}},
                   {"answer": "done"}])
    monkeypatch.setattr(session, "_take", lambda turn: next(events))
    session.dispatch("/v1beta/models/model-a:streamGenerateContent", desktop_body())
    outcome = desktop_body(response={"name": "read_file", "response": {"text": "fixture"}})
    session.dispatch("/v1beta/models/model-b:streamGenerateContent", outcome)
    hello, first, result = frames(session.relay.stdin)
    assert hello["hello"]["model"] == first["model"] == "model-a"
    assert result == {"turn": first["turn"], "call": "c" * 32, "result": {"text": "fixture"}}


def test_desktop_picker_carries_history_only_within_the_active_chat(tmp_path, monkeypatch):
    log = tmp_path / "started.jsonl"
    executable = tmp_path / "agy"
    executable.write_text(f"""#!{sys.executable}
import json, sys
from pathlib import Path
args = sys.argv[1:]
if args == ["--output-format", "json", "models"]:
    print(json.dumps({{"command": {{"data": {{"models": [{{"id": "model-a"}}, {{"id": "model-b"}}, {{"id": "unsupported/alias"}}]}}}}}}))
    sys.exit(0)
model = args[args.index("--model") + 1]
assert "--conversation" not in args
print(json.dumps({{"event":"init","conversation_id":{CHAT_TWO!r}}}), flush=True)
for line in sys.stdin:
    with Path({str(log)!r}).open("a") as out:
        print(json.dumps([model, json.loads(line)["message"]["content"]]), file=out)
    print(json.dumps({{"event":"result","result":{{"status":"SUCCESS","response":model}}}}), flush=True)
""")
    executable.chmod(0o700)
    # Exercise the framed protocol over pipes with a fixture in place of Google’s CLI.
    code = """
import sys, tempfile
sys.path.insert(0, sys.argv[1])
from ccfleet_agent import gemini_native_terminal as t
temporary_directory = tempfile.TemporaryDirectory
t.tempfile.TemporaryDirectory = lambda **kw: temporary_directory(prefix="cfm-", dir="/tmp")
raise SystemExit(t.bridge(sys.stdin.buffer, sys.stdout.buffer, sys.argv[2], lambda: True))
"""
    monkeypatch.setenv("HOME", str(tmp_path))
    cmd = [sys.executable, "-c", code, str(ROOT), str(executable)]
    desktop = terminal.Desktop(cmd, tmp_path, tmp_path)
    desktop.models = terminal.slot_catalog(cmd)
    assert desktop.models == ("model-a", "model-b") and not log.exists()
    original_take = terminal.Session._take
    monkeypatch.setattr(terminal.Session, "_take", lambda s, t: original_take(s, t, timeout=10))

    def ask(model, prompt="first marker", chat=CHAT_ONE):
        url = f"/v1beta/models/{model}:streamGenerateContent"
        return desktop.dispatch(url, desktop_body(prompt, chat=chat))[1]

    try:
        with pytest.raises(ValueError, match="offered by the slot"):
            ask("unavailable")
        assert not log.exists()
        assert b"model-a" in ask("model-a")
        assert b"model-b" in ask("model-b")  # Same body over a different model route.
        assert b"model-b" in ask("model-b")
        assert b"model-a" in ask("model-a", "back again")
        assert b"model-b" in ask("model-b", "separate chat", CHAT_TWO)
        first, forward, reverse, separate = map(json.loads, log.read_text().splitlines())
        assert first == ["model-a", "first marker"]
        assert forward[0] == "model-b" and '{"user":"first marker"}' in forward[1]
        assert '{"assistant":"model-a"}' in forward[1] and forward[1].endswith("first marker")
        assert reverse[0] == "model-a" and '{"assistant":"model-b"}' in reverse[1]
        assert reverse[1].count('{"user":"first marker"}') == 2
        assert reverse[1].endswith("back again")
        assert separate == ["model-b", "separate chat"]
    finally:
        desktop.close()


def test_slot_rejects_unlisted_models_even_in_a_paired_session():
    turn = {"turn": "t", "prompt": "hello", "model": "unlisted"}
    bridge = terminal.Bridge(packet(turn), io.BytesIO(), "/bin/true", lambda: True)
    bridge.models, bridge.model = ("offered",), "offered"
    with pytest.raises(ValueError, match="unavailable"):
        bridge._transport()
    assert bridge.submitted == 0 and bridge.turn is None


@pytest.mark.parametrize("family,level,expected", [
    ("gemini-4-neon", "MEDIUM", "gemini-4-neon-medium"),
    ("gemini-4-neon", "EXTRA_HIGH", "gemini-4-neon-xhigh"),
    ("gemini-4-neon-medium", None, "gemini-4-neon-medium"),
    ("ccfleet-gemini-pro-orchestrator-neon", None, "gemini-pro-orchestrator-neon"),
])
def test_stock_desktop_picker_routes_its_selected_effort(tmp_path, monkeypatch, family, level, expected):
    desktop = terminal.Desktop([], tmp_path, tmp_path)
    desktop.models = ("gemini-4-neon-medium", "gemini-4-neon-xhigh", "gemini-pro-orchestrator-neon")
    session = FakeSession()
    monkeypatch.setattr(desktop, "_connect", lambda: session)
    body = desktop_body()
    body["generationConfig"] = {"thinkingConfig": {"includeThoughts": True, "thinkingLevel": level}}
    try:
        desktop.dispatch(f"/v1beta/models/{family}:streamGenerateContent?alt=sse", body)
        assert session.paths == [f"/v1beta/models/{expected}:streamGenerateContent"]
        body["generationConfig"]["thinkingConfig"]["thinkingLevel"] = "LOW"
        with pytest.raises(ValueError, match="offered by the slot"):
            desktop.dispatch("/v1beta/models/gemini-4-neon:streamGenerateContent", body)
    finally:
        desktop.close()


def test_oversized_model_handoff_keeps_original_session(monkeypatch):
    switch = {"turn": "t", "prompt": "switch please", "model": "b"}
    incoming = io.BytesIO(packet(switch).read() + packet({"bye": True}).read())
    bridge = terminal.Bridge(incoming, io.BytesIO(), "/bin/true", lambda: True)
    bridge.models, bridge.model = ("a", "b"), "a"
    monkeypatch.setattr(terminal, "LIMIT", 512)
    bridge._record({"tool": "read_file", "outcome": {"text": "界" * 175}})
    assert bridge.history is None
    assert bridge._transport() is None
    assert bridge.model == "a" and bridge.turn is None
    assert "too long" in frames(bridge.out)[0]["failed"]


SLOT_MODELS = ("gemini-4-neon-high", "gemini-4-neon-low", "gemini-4-carbon-medium",
               "gemini-pro-orchestrator", "claude-sonnet-5-5-high")


def test_native_selection_and_picker_are_bounded_by_the_paired_account(monkeypatch):
    choose = terminal.choose_model
    assert choose(SLOT_MODELS) == SLOT_MODELS[0]
    assert choose(SLOT_MODELS, effort="low") == SLOT_MODELS[1]
    assert choose(SLOT_MODELS, "gemini-4-carbon") == SLOT_MODELS[2]
    assert choose(SLOT_MODELS, "gemini-4-carbon", "medium") == SLOT_MODELS[2]
    assert choose(SLOT_MODELS, SLOT_MODELS[3]) == SLOT_MODELS[3]
    assert choose(SLOT_MODELS, "claude-sonnet-5-5", "high") == SLOT_MODELS[4]
    for model, effort in [("", None), ("../bad", None), ("gemini-4-neon-high", "low"),
                          ("gemini-4-neon", "max"), ("missing", None)]:
        with pytest.raises(ValueError):
            choose(SLOT_MODELS, model, effort)
    inputs = iter(["99", "0", "bogus", "2", SLOT_MODELS[4], "", "q"])
    monkeypatch.setattr("builtins.input", lambda _: next(inputs))
    for expected in [SLOT_MODELS[1], SLOT_MODELS[4], SLOT_MODELS[0], None]:
        assert choose(SLOT_MODELS, pick_model=True) == expected
    for opts in [{"model": SLOT_MODELS[1]}, {"effort": "low"}, {"pick_model": True}]:
        with pytest.raises(ValueError, match="does not support"):
            choose((), **opts)


def test_native_exact_rows_use_only_the_paired_gateway():
    selected, rows = terminal.terminal_picker(SLOT_MODELS, SLOT_MODELS[-1], SLOT_MODELS)
    assert selected == "ccfleet-claude-sonnet-5-5-high"
    assert set(rows) == {selected, "ccfleet-gemini-pro-orchestrator"}
    for key, settings in rows.items():
        assert settings["modelName"] == "gemini-api://" + key
        assert terminal.selected_model(key, {}, SLOT_MODELS) == key.removeprefix("ccfleet-")
    assert terminal.terminal_picker(SLOT_MODELS, SLOT_MODELS[0], SLOT_MODELS)[0] == SLOT_MODELS[0]
    alias, rows = terminal.terminal_picker(SLOT_MODELS, SLOT_MODELS[0], ())
    assert alias in rows and len(rows) == len(SLOT_MODELS)


def test_native_picker_sends_effort_and_switch_without_replaying_a_prompt(tmp_path, monkeypatch):
    session = terminal.Session(relay(), tmp_path, tmp_path, pump=False)
    session.models = SLOT_MODELS
    session.model_status = tmp_path / "slot.txt"
    monkeypatch.setattr(terminal.secrets, "token_hex", lambda _: "a" * 32)
    for _ in range(3):
        session.feed({"turn": "a" * 32, "answer": "ok", "model": SLOT_MODELS[2]})
    route = "/v1beta/models/gemini-4-neon:streamGenerateContent?alt=sse"
    request = body("same question")
    for level in ["HIGH", "HIGH", "LOW"]:
        request["generationConfig"] = {"thinkingConfig": {"thinkingLevel": level}}
        session.dispatch(route, request)
    session.dispatch("/v1beta/models/ccfleet-claude-sonnet-5-5-high:streamGenerateContent", request)
    for invalid in ["gemini-4-argon", "ccfleet-unknown"]:
        with pytest.raises(terminal.ModelUnavailable):
            session.dispatch(route.replace("gemini-4-neon", invalid), request)
    hello, first, second, third = frames(session.relay.stdin)
    assert hello["hello"]["model"] == first["model"] == SLOT_MODELS[0]
    assert second["model"] == SLOT_MODELS[1] and third["model"] == SLOT_MODELS[4]
    assert session.model_status.read_text().strip() == "Last slot reply · Gemini 4 Carbon · medium"


def test_menu_enters_native_picker_with_review_and_no_claude_preferences(tmp_path, monkeypatch):
    from ccfleet_agent import client_experience

    cli = runpy.run_path(str(ROOT / "laptop/ccfleet"))
    monkeypatch.setattr(sys, "platform", "darwin")
    opened = []
    monkeypatch.setitem(cli["experience_callbacks"].__globals__, "cmd_gemini",
                        lambda args: opened.append(args) or 0)
    output = []
    assert client_experience.menu(cli["experience_callbacks"](), project=tmp_path, slot="personal",
                                  options={"model": "opus"}, is_tty=True, input_fn=lambda _: "8",
                                  output_fn=output.append) == 0
    assert "Gemini native terminal" in output[0]
    args, = opened
    assert args.slot == "personal" and args.project == str(tmp_path)
    assert args.review and args.pick_model and args.model is None


@pytest.mark.parametrize("flags", [
    ["--acp", "--model", "model-a"], ["--desktop", "--pick-model"],
    ["--full-access", "--effort", "high"], ["--editor", "--list-models"],
    ["--test", "go", "--model", "model-a"], ["--pick-model", "--effort", "low"],
    ["--list-models", "--pair"],
])
def test_model_flags_do_not_change_other_modes(flags, monkeypatch):
    cli = runpy.run_path(str(ROOT / "laptop/ccfleet"))
    monkeypatch.setitem(cli["cmd_gemini"].__globals__, "load_config", lambda: pytest.fail("paired"))
    assert cli["main"](["gemini", *flags]) == 2


def test_native_catalog_is_read_only_and_does_not_require_a_tty(monkeypatch, capsys):
    cli = runpy.run_path(str(ROOT / "laptop/ccfleet"))
    scope = cli["cmd_gemini"].__globals__
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    device = {"device_id": "test", "slot_id": "slot", "server": "https://ccfleet.io",
              "endpoint": "wss://ccfleet.io/api/cli/connect"}
    monkeypatch.setitem(scope, "load_config", lambda: {"devices": {"test": device}, "active": "test"})
    monkeypatch.setitem(scope, "ssh_transport_command", lambda *a, **k: ["transport"])
    monkeypatch.setitem(scope, "prepare_agent", lambda *a, **k: pytest.fail("install"))
    monkeypatch.setitem(scope, "slot_component", lambda *a: terminal)
    monkeypatch.setattr(terminal, "slot_catalog", lambda cmd: SLOT_MODELS)
    assert cli["main"](["gemini", "--list-models"]) == 0
    assert capsys.readouterr().out.splitlines() == list(SLOT_MODELS)


@pytest.mark.parametrize("failures", [1, 3])
def test_only_retry_an_agent_that_exited_before_init(tmp_path, failures):
    path = tmp_path / "attempt"
    binary = tmp_path / "agy"
    binary.write_text(f"""#!{sys.executable}
from pathlib import Path
import sys, json, select
log = Path({str(path)!r})
with log.open("a") as out:
    print("launch", file=out)
if len(log.read_text().splitlines()) <= {failures}:
    if select.select([sys.stdin], [], [], 0.1)[0]:
        with log.open("a") as out:
            print("premature input", file=out)
    sys.exit(1)
print(json.dumps({{"event": "init", "conversation_id": {CHAT_ONE!r}}}), flush=True)
for line in sys.stdin:
    with log.open("a") as out:
        print(json.loads(line)["message"]["content"], file=out)
    print(json.dumps({{"event":"result","result":{{"status":"SUCCESS","response":"ok"}}}}), flush=True)
""")
    binary.chmod(0o700)
    read_fd, write_fd = os.pipe()
    with os.fdopen(read_fd, "rb") as source, os.fdopen(write_fd, "wb") as sink:
        bridge = terminal.Bridge(source, io.BytesIO(), binary, lambda: True)
        terminal.frame(sink, {"turn": "initial", "prompt": "once"})
        if failures == 3:
            with pytest.raises(ValueError, match="could not start"):
                bridge._run_agents(tmp_path, os.environ)
            assert path.read_text().splitlines() == ["launch"] * 3
        else:
            bridge.send = lambda _: terminal.frame(sink, {"bye": True})
            timer = threading.Timer(12, lambda: terminal.frame(sink, {"bye": True}))
            timer.start()
            try:
                bridge._run_agents(tmp_path, os.environ)
            finally:
                timer.cancel()
            assert path.read_text().splitlines() == ["launch", "launch", "once"]
