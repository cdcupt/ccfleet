"""Only forward known plan tiers from a signed-in Mac's Claude Code status."""

import json
import subprocess
from types import SimpleNamespace

import pytest

from ccfleet_agent import agent, mac_owner_agent
from ccfleetd.consoleslots import _plan_of
from ccfleetd.heartbeat import validate_heartbeat


@pytest.mark.parametrize("logged_in, subscription, tier, expected", [
    (True, "max", "max_20x", "max_20x"),
    (True, "max", "max_5x", "max_5x"),
    (True, "max", None, None),
    (True, "max", "unexpected", None),
    (True, "max", ["max_20x"], None),
    (True, "pro", "max_20x", None),
    (True, "ultra", None, None),
    (False, "max", "max_20x", None),
])
def test_mac_owner_plan(monkeypatch, tmp_path, logged_in, subscription, tier, expected):
    status = {"loggedIn": logged_in, "subscriptionType": subscription, "email": "private"}
    if tier is not None:
        status["planTier"] = tier

    def output(argv, home, **kwargs):
        if argv[1:] == ["--version"]:
            return 0, b"2.1.346 (Claude Code)"
        assert argv[1:] == ["auth", "status"]
        return 0, json.dumps(status).encode()

    adapter = SimpleNamespace(bounded_output=output)
    modules = {"mac_credentials": adapter, "agent": agent}
    monkeypatch.setattr(mac_owner_agent, "sibling", modules.__getitem__)
    monkeypatch.setattr(mac_owner_agent, "_native_path", lambda path: path)
    facts, version = mac_owner_agent.native_status({"native_claude": "claude"}, tmp_path)
    assert version == "2.1.346"
    expected_facts = {"logged_in": logged_in, "subscription_type": subscription}
    if logged_in and subscription == "max" and tier is not None:
        expected_facts["plan"] = expected
    assert facts == expected_facts


def test_hosted_slot_rereads_plan_after_login_and_account_switch(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(agent, "find_claude", lambda: "claude")
    config = tmp_path / ".claude"
    config.mkdir()
    (config / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {}}))
    (tmp_path / ".claude.json").write_text(json.dumps({"oauthAccount": {
        "organizationUuid": "first", "organizationRateLimitTier": "default_claude_max_20x",
    }}))

    def reported_plan(status):
        def run(argv, **kwargs):
            return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(status))

        current = agent.auth_status(run)
        assert "first" not in json.dumps(current)
        credentials = agent._slot_credential_facts(config, {}, current)
        payload = {"node_id": "m", "mode": "machine",
                   "slots": [{"unix_user": "slot01", "credentials": credentials}]}
        return _plan_of(validate_heartbeat(payload, "m")["slots"][0])

    login = {"loggedIn": True, "subscriptionType": "max", "orgId": "first"}
    assert reported_plan(login) == "Ultra"
    assert reported_plan({**login, "loggedIn": False}) is None
    assert reported_plan({**login, "orgId": "second"}) == "Max"
    assert reported_plan({**login, "planTier": "max_5x"}) == "Max"
    assert reported_plan({**login, "planTier": "unexpected"}) == "Max"
    (tmp_path / ".claude.json").unlink()
    assert reported_plan({**login, "planTier": "max_20x"}) == "Ultra"
    assert reported_plan({**login, "subscriptionType": "pro"}) == "Pro"
