"""Read-only machine metadata, shared by the admin console and paired CLI."""
from __future__ import annotations

import ipaddress
import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

from . import api_model_routes, devin_ui, names, slots, status, wallet_access

GROUPS_KEY = "inventory_host_groups"
PAGE_SIZE = 32
ASSIGNED = (slots.CLAIMING, slots.CLAIMED, slots.ACTIVE)


@dataclass(frozen=True)
class Info:
    machine: str
    name: str
    slot_id: str
    node_id: str
    state: str
    region: str
    model_provider: str
    host_provider: str
    ip_provider: str
    ip_type: str
    egress_ip: str
    last_report: str
    freshness: str


def _text(value):
    return value[:256] if isinstance(value, str) and value.isprintable() else ""


def _ip(value):
    if not isinstance(value, str) or "%" in value:
        return ""
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return ""
    return str(address) if address.is_global and not address.is_multicast else ""


def _groups(store, visible):
    """Never infer shared hardware from an IP, account, or user-editable nickname."""
    with store._lock:
        row = store._conn.execute(
            "SELECT value FROM settings WHERE key=?", (GROUPS_KEY,)).fetchone()
    if not row or not isinstance(row[0], str) or len(row[0]) > 65536:
        return {}
    try:
        groups = json.loads(row[0])
    except (ValueError, RecursionError):
        return {}
    if not isinstance(groups, dict):
        return {}
    result = {}
    for title, members in groups.items():
        if (not _text(title) or len(title) > 64 or not isinstance(members, list)
                or not all(isinstance(s, str) for s in members)
                or len(set(members)) != len(members) or len(members) < 2
                or any(s in result for s in members)):
            return {}
        if not all(s in visible and visible[s]["state"] in ASSIGNED for s in members):
            continue
        holders = {visible[s]["held_by"] for s in members}
        if len(holders) == 1 and None not in holders:
            result.update(dict.fromkeys(members, title))
    return result


def _providers(store, slot, payload, devin):
    if slot["state"] not in ASSIGNED or not slot.get("held_by"):
        return ""
    report = payload
    if slot["kind"] == slots.MACHINE_SLOT:
        reports = payload.get("slots")
        report = next((r for r in (reports if isinstance(reports, list) else [])
                       if isinstance(r, Mapping)
                       and r.get("unix_user") == slot["unix_user"]), {})
    result = []
    creds = report.get("credentials")
    if isinstance(creds, Mapping) and creds.get("logged_in") is True:
        result.append("Claude")
    if devin in ("ready", "verification_required"):
        result.append("Devin")
    with store._lock:
        rows = store._conn.execute(
            "SELECT provider FROM api_model_bindings WHERE owner_account_id=? AND claim_id=? "
            "AND credential_fp IS NOT NULL ORDER BY provider",
            (slot["held_by"], slot.get("gateway_claim_id"))).fetchall()
    result.extend(api_model_routes.LABELS[r[0]] for r in rows if r[0] in api_model_routes.LABELS)
    return ", ".join(result)


def describe(store, nodes, selected, latest, now, devin_states):
    """Project fixed fields only. A report from an earlier claim is never inherited."""
    indexed = {n["id"]: n for n in nodes}
    titles = _groups(store, {s["id"]: s for s in selected})
    result = {}
    for slot in selected:
        node = indexed[slot["node_id"]]
        sid, nid = slot["id"], node["id"]
        heartbeat = latest.get(nid) or {}
        ts = heartbeat.get("ts")
        if (type(ts) not in (int, float)
                or not (slot.get("claimed_at") or 0) <= ts <= now):
            ts = None
        payload = heartbeat.get("payload") if ts is not None else None
        payload = payload if isinstance(payload, Mapping) else {}
        egress = payload.get("egress")
        address = _ip(egress.get("ip")) if isinstance(egress, Mapping) else ""
        if node.get("retired_at") is not None:
            freshness = "retired"
        elif not node.get("enabled"):
            freshness = "disabled"
        elif ts is None:
            freshness = "missing"
        elif now - ts >= status.thresholds(slot["kind"] == slots.MACHINE_SLOT)[0]:
            freshness = "stale"
        else:
            freshness = "current"
        stamp = (datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
                 if ts is not None else "")
        offer = node.get("offer")
        key = (sid, slot.get("held_by"), slot.get("gateway_claim_id"))
        result[sid] = Info(
            machine=titles.get(sid, nid), name=_text(slot.get("home_name") or names.display(slot)),
            slot_id=sid, node_id=nid, state=slot["state"], region=_text(node.get("region")),
            model_provider=_providers(store, slot, payload, devin_states.get(key)),
            host_provider=_text(offer.host_brand) if offer else "",
            ip_provider=_text(offer.ip_brand) if offer else "",
            ip_type=offer.ip_type if offer else "unknown", egress_ip=address,
            last_report=stamp, freshness=freshness)
    return result


def page(store, cfg, token, now, number):
    """Authorize before grouping or pagination. Re-evaluate device and role on each page."""
    with store._lock:
        device = store.resolve_cli_device(token, now=now, touch=False)
        if not device or device.get("workspace_only"):
            return None
        owner = device["account_id"]
        account = store.get_account(owner)
        if not account:
            return None
        admin = account.get("role") == "admin"
        selected = store.list_slots(held_by=None if admin else owner)
        if not admin:
            selected = [s for s in selected if s["held_by"] == owner and s["state"] in ASSIGNED
                        and wallet_access.allowed(store, s, now=now)]
        selected.sort(key=lambda s: s["id"])
        start = number * PAGE_SIZE
        end = start + PAGE_SIZE
        states = {}
        for s in selected[start:end]:
            if cfg.gateway_devin_enabled and s.get("held_by") and s["kind"] == slots.MACHINE_SLOT:
                key = (s["id"], s["held_by"], s.get("gateway_claim_id"))
                states[key] = devin_ui.native_state(store, cfg, {"id": s["held_by"]}, s, now=now)
        entries = describe(store, store.list_nodes(), selected, store.latest_heartbeats(),
                           now, states)
        return {"scope": "all" if admin else "mine", "more": len(selected) > end,
                "slots": [asdict(entries[s["id"]]) for s in selected[start:end]]}
