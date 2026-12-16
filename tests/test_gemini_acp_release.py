"""Release boundary tests. Use the real embedded adapter with local fixture transports."""
import base64
import hashlib
import runpy
from pathlib import Path

import pytest

from tests.test_gemini_acp_client import Harness

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def launcher(monkeypatch):
    scope = runpy.run_path(str(ROOT / "laptop/ccfleet"))["slot_component"].__globals__

    def missing(*_):
        raise scope["CliError"]("no adjacent adapter")

    monkeypatch.setitem(scope, "packaged_helper", missing)
    monkeypatch.setitem(scope, "client_release", lambda: pytest.fail("cache access"))
    monkeypatch.setitem(scope, "client_experience", lambda: pytest.fail("unexpected slot fetch"))
    return scope


def test_signed_layout_starts_two_threads_without_downloading_acp(launcher, tmp_path):
    adapter = launcher["slot_component"](
        "gemini_acp_client", launcher["ACP_CLIENT_HASH"], "acp-client", [])
    assert adapter.VERSION == launcher["CLIENT_VERSION"]
    host = Harness(tmp_path)
    host.bridge = adapter.Bridge(
        host.bridge.command, host.bridge.environment, host.bridge.editor, host.bridge.tools,
        host.bridge.files, host.bridge.fleet_home, None, None, host.bridge.stdin, host.output)
    try:
        first = host.open()
        second = host.recv(host.send("session/new", {"cwd": str(host.project)}))["result"]
        assert first != second["sessionId"]
        for sid in (first, second["sessionId"]):
            assert host.recv(host.prompt(sid, "/access"))["result"]["stopReason"] == "end_turn"
        assert len(host.log.read_text().splitlines()) == 2
    finally:
        host.close()


def test_bad_embedded_adapter_cannot_fall_back_to_network(launcher, monkeypatch):
    monkeypatch.setitem(launcher, "ACP_CLIENT_RESOURCE", base64.b64encode(b"invalid"))
    with pytest.raises(launcher["CliError"], match="checksum mismatch"):
        launcher["slot_component"]("gemini_acp_client", launcher["ACP_CLIENT_HASH"],
                                   "acp-client", [])


@pytest.mark.parametrize("name", ["acp_client", "native_terminal"])
def test_embedded_helper_matches_source(launcher, name):
    raw = (ROOT / f"ccfleet_agent/gemini_{name}.py").read_bytes()
    assert base64.b64decode(launcher[name.upper() + "_RESOURCE"], validate=True) == raw
    assert launcher[name.upper() + "_HASH"] == hashlib.sha256(raw).hexdigest()


def test_previous_clients_keep_their_exact_acp_snapshot():
    from ccfleet_agent import gemini_distribution as dist

    snapshots = {v: pins["acp-client"] for v, _, pins in dist.EDITOR_HISTORY
                 if "acp-client" in pins}
    predecessor = runpy.run_path(str(ROOT / "tools/install_workspace_slot.py"))["PREDECESSORS"]
    assert snapshots["0.2.28"] in predecessor[dist.editor_snapshot("gemini_acp_client.py")]
    assert dist.editor_snapshot("gemini_acp_client.py", "0.2.28") != dist.editor_snapshot(
        "gemini_acp_client.py")
