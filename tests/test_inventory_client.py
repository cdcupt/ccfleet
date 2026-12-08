"""A paired search is read-only, scoped on the server, and safe for terminals."""
import json

import pytest

from . import test_gateway_client as gateway

client = gateway.client


def record(client, **changes):
    return {**dict.fromkeys(client.loaded["INVENTORY_FIELDS"], ""), "machine": "Lab Mac",
            "slot_id": "one", "node_id": "node-one", "name": "Editor",
            "egress_ip": "192.0.2.4", "model_provider": "Claude", **changes}


def test_search_groups_and_filters_locally(client, monkeypatch, capsys):
    calls = []
    rows = [record(client), record(client, slot_id="two", name="Worker", model_provider="Devin")]

    def api(url, token, method):
        calls.append((url, token, method))
        return {"scope": "mine", "slots": rows, "more": False}

    monkeypatch.setitem(client.scope, "api_json", api)
    assert client.loaded["main"](["search"]) == 0
    out = capsys.readouterr().out
    assert out.count("Lab Mac") == 1 and "Worker" in out and "Editor" in out
    assert client.loaded["main"](["search", "dEVin", "192.0.2", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"scope": "mine", "slots": rows[1:]}
    assert client.loaded["main"](["search", "unknown"]) == 0
    assert "No matching slots" in capsys.readouterr().out
    assert calls == [("https://fleet.invalid/api/cli/inventory", client.device["device_token"], "GET")] * 3


@pytest.mark.parametrize("changes", [{"name": "x\033[2J"}, {"role": "admin"}, {"machine": 12}])
def test_reject_unexpected_inventory(client, monkeypatch, capsys, changes):
    monkeypatch.setitem(client.scope, "api_json", lambda *a, **kw: {
        "scope": "all", "slots": [record(client, **changes)], "more": False})
    assert client.loaded["main"](["search", "--json"]) == 2
    assert not capsys.readouterr().out


def test_pagination_and_role_change(client, monkeypatch, capsys):
    def api(url, *args, **kw):
        more = url.endswith("inventory")
        return {"scope": "all" if more else scope, "slots": [record(client)] * (32 if more else 1), "more": more}

    monkeypatch.setitem(client.scope, "api_json", api)
    scope = "all"
    assert client.loaded["main"](["search", "--json"]) == 0
    assert len(json.loads(capsys.readouterr().out)["slots"]) == 33
    scope = "mine"
    assert client.loaded["main"](["search"]) == 2
    assert not capsys.readouterr().out
