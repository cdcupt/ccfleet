"""The inventory is a role-scoped projection, never a raw heartbeat."""
import http.client
import json
import time

import pytest

from ccfleetd import slot_inventory as inventory
from tests.test_console_slots import console as console
from tests.test_console_slots import holder, shared
from tests.test_gateway_end_to_end import scenario as scenario
from tests.test_gateway_security import paired_device_token


def get(s, token, suffix=""):
    conn = http.client.HTTPConnection(*s.server.server_address, timeout=5)
    conn.request("GET", "/api/cli/inventory" + suffix, headers={
        "Host": "fleet.example.com", "Authorization": "Bearer " + token})
    response = conn.getresponse()
    raw = response.read()
    conn.close()
    if response.status == 200:
        assert "no-store" in response.getheader("Cache-Control")
    return response.status, json.loads(raw)


def groups(store, value):
    with store._conn:
        store._conn.execute("INSERT OR REPLACE INTO settings VALUES (?,?,?,?)",
                            (inventory.GROUPS_KEY, json.dumps(value), 1, "test"))


def test_roles_refresh_and_cannot_be_supplied_by_caller(scenario):
    s = scenario
    token = paired_device_token(s)
    groups(s.store, {"Lab computer": s.own})
    node = s.store.get_slot(s.foreign)["node_id"]
    s.store.insert_heartbeat(node, time.time(), {
        "egress": {"ip": "8.8.8.8"}, "secret": "forbidden", "slots": []})
    code, d = get(s, token)
    assert code == 200 and d["scope"] == "mine"
    assert {r["slot_id"] for r in d["slots"]} == set(s.own)
    assert {r["machine"] for r in d["slots"]} == {"Lab computer"}
    assert "8.8.8.8" not in str(d)
    assert get(s, token, "?role=admin")[0] == 404
    assert get(s, s.key["key_token"])[0] == 401
    assert get(s, "unpaired")[0] == 401
    s.store.set_account_role("owner-a", "admin")
    code, d = get(s, token)
    assert code == 200 and d["scope"] == "all" and len(d["slots"]) == 3
    assert "8.8.8.8" in str(d)
    assert all(x not in str(d) for x in ("forbidden", "ssh_host_key", "access_host",
                                        "token_hash", "gateway_claim_id", "example.com"))
    s.store.set_account_role("owner-a", "user")
    assert "8.8.8.8" not in str(get(s, token))
    assert get(s, token, "/1")[1]["slots"] == []
    s.store.begin_release(s.own[1])
    d = get(s, token)[1]
    assert len(d["slots"]) == 1 and "Lab computer" not in str(d)
    s.store.begin_release(s.own[0])
    assert get(s, token)[0] == 401


def test_same_ip_never_links_accounts_or_inherits_an_old_report(scenario):
    s = scenario
    token = paired_device_token(s)
    groups(s.store, {"Foreign label": [s.own[0], s.foreign]})
    for sid in (*s.own, s.foreign):
        node = s.store.get_slot(sid)["node_id"]
        s.store.insert_heartbeat(node, 1 if sid == s.own[0] else time.time() - 700,
                                 {"egress": {"ip": "1.1.1.1"}})
    for role in ("user", "admin"):
        s.store.set_account_role("owner-a", role)
        rows = {r["slot_id"]: r for r in get(s, token)[1]["slots"]}
        assert "Foreign label" not in str(rows)
        assert not rows[s.own[0]]["egress_ip"]
        assert rows[s.own[0]]["freshness"] == "missing"
        assert rows[s.own[1]]["egress_ip"] == "1.1.1.1"
        assert rows[s.own[1]]["freshness"] == "stale"


@pytest.mark.parametrize("bad", ["192.168.10.2", "fe80::1%en1", "127.0.0.1", "not an IP", 42, {}])
def test_internal_or_malformed_address_never_published(bad):
    assert inventory._ip(bad) == ""


def test_workspace_only_pairing_is_not_inventory_access(scenario, monkeypatch):
    s = scenario
    monkeypatch.setattr(s.store, "resolve_cli_device", lambda *a, **kw: {
        "account_id": "owner-a", "workspace_only": True})
    assert get(s, "invalid")[0] == 401


def test_operator_only_group_keeps_separate_forms_and_locales(console):
    store, call = console
    for node in ("office", "guest"):
        shared(store, node, users=("slot01",))
    a = holder(store, quota=2)
    ids = [store.claim_slot(a["id"], now=time.time())["id"] for _ in range(2)]
    groups(store, {"Lab <host>": ids})
    store.insert_heartbeat("office", time.time(), {"egress": {"ip": "8.8.4.4"}})
    for prefix, expected in [("/en", "Reported IP"), ("/zh", "上报出口 IP")]:
        html = call("GET", prefix + "/admin").body
        assert html.count('class="si-group"') == 1
        assert "Lab &lt;host&gt;" in html and "Lab <host>" not in html
        section = html.split('class="si-group"', 1)[1].split("</section>", 1)[0]
        assert expected in section and "8.8.4.4" in section
        assert section.count('class="manage"') == 2
        for sid in ids:
            assert section.count(f'id="admin-meta-{sid}"') == 1
            assert f"/actions/slot/{sid}/reclaim" in section
        for who in ("owner", None):
            restricted = call("GET", prefix + "/admin", who=who).body
            assert "admin-meta-" not in restricted and "Lab &lt;host&gt;" not in restricted
