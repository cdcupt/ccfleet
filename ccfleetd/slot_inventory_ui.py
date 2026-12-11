from __future__ import annotations

from collections.abc import Sequence
from html import escape

from .bilingual import label
from .slot_inventory import Info

CSS = """\
.si-group{margin:0 0 12px;border-left:3px solid var(--slot-assigned);background:var(--panel);
box-sizing:border-box}
.si-head{display:flex;flex-wrap:wrap;align-items:baseline;gap:2px 10px;padding:7px 10px 7px 12px;
border-bottom:1px solid var(--rule-soft);background:var(--surface-subtle)}
.si-title{margin:0;font-size:13.5px;font-weight:600;color:var(--ink);overflow-wrap:anywhere}
.si-sub{margin:0;font-size:12px;color:var(--muted);overflow-wrap:anywhere}
.si-rows{display:contents}
.si-meta{grid-column:1/-1;min-width:0;margin:10px 0 2px;padding:11px 14px;
border:1px solid var(--rule-soft);border-radius:10px;background:var(--surface-subtle);
font-size:13px;color:var(--ink)}
.si-ids{display:flex;flex-wrap:wrap;gap:4px 14px;margin:0 0 8px;padding-bottom:6px;
border-bottom:1px solid var(--rule-soft);font-size:12px;color:var(--muted)}
.si-id-lbl{font-weight:500;color:var(--muted);margin-right:4px}
.si-dl{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px 16px;
margin:0;min-width:0}
.si-item{min-width:0}
.si-wide{grid-column:span 2}
.si-dt{font-size:11.5px;font-weight:550;line-height:1.3;color:var(--muted);overflow-wrap:anywhere}
.si-dd{margin:2px 0 0;font-size:13px;font-weight:520;line-height:1.35;color:var(--ink);
overflow-wrap:anywhere}
.si-report{display:flex;flex-wrap:wrap;align-items:center;gap:4px 8px}
.si-mono{font-family:var(--mono);font-size:12.5px}
.si-muted{color:var(--muted)}
.si-stale{display:inline-block;padding:0 5px;border:1px solid var(--warn-line);border-radius:4px;
background:var(--warn-bg);color:var(--warn);font-size:12px;font-weight:600}
@media (max-width:640px){.si-dl{grid-template-columns:repeat(2,minmax(0,1fr))}
.si-wide{grid-column:1/-1}}
@media (min-width: 961px) {
  .si-group { margin-left: -12px; padding-left: 12px; }
  .si-head { padding-left: 0; }
}
.si-ids, .si-ids span { overflow-wrap: anywhere; word-break: break-word; min-width: 0; }
.si-time { white-space: normal; overflow-wrap: break-word; min-width: 0; }
"""

_EM_DASH = "—"

_FRESHNESS = {
    "current": ("Current", "最新", ""),
    "stale": ("Stale", "已过期", "si-stale"),
    "missing": ("Missing", "缺失", "si-muted"),
    "disabled": ("Disabled", "已停用", "si-muted"),
    "retired": ("Retired", "已退役", "si-muted"),
}

_IP_TYPE = {
    "residential": ("Residential", "住宅"),
    "isp": ("ISP", "运营商"),
    "datacenter": ("Datacenter", "机房"),
    "unknown": ("Unknown", "未知"),
}


def _text(value: str) -> str:
    cleaned = value.strip()
    return escape(cleaned) if cleaned else f'<span class="si-muted">{_EM_DASH}</span>'


def _ip_type_html(raw: str) -> str:
    key = raw.strip().lower()
    if not key:
        return f'<span class="si-muted">{_EM_DASH}</span>'
    pair = _IP_TYPE.get(key)
    if not pair:
        return escape(raw.strip())
    body = label(pair[0], pair[1], inline=True)
    return f'<span class="si-muted">{body}</span>' if key == "unknown" else body


def _freshness_html(raw: str) -> str:
    key = raw.strip().lower()
    entry = _FRESHNESS.get(key)
    if not entry:
        return escape(raw.strip()) if key else _EM_DASH
    en, zh, cls = entry
    body = label(en, zh, inline=True)
    return f'<span class="{cls}">{body}</span>' if cls else body


def _item(
    dt_html: str,
    dd_html: str,
    dd_cls: str = "",
    item_cls: str = "",
) -> str:
    icls = f"si-item {item_cls}" if item_cls else "si-item"
    dcls = f"si-dd {dd_cls}" if dd_cls else "si-dd"
    return (
        f'<div class="{icls}"><dt class="si-dt">{dt_html}</dt>'
        f'<dd class="{dcls}">{dd_html}</dd></div>'
    )


def _ids_html(info: Info) -> str:
    if info.state == "free":
        # Keep neutral pool labels. Stable IDs are already in the Manage panel.
        return ""
    slot = info.slot_id.strip()
    name = info.name.strip()
    node = info.node_id.strip()
    parts: list[str] = []
    if slot and name and name != slot:
        lbl = label("Slot ID", "槽位 ID", inline=True)
        parts.append(
            f'<span><span class="si-id-lbl">{lbl}</span>'
            f'<span class="si-mono">{escape(slot)}</span></span>'
        )
    if node and node != slot:
        lbl = label("Node ID", "节点 ID", inline=True)
        parts.append(
            f'<span><span class="si-id-lbl">{lbl}</span>'
            f'<span class="si-mono">{escape(node)}</span></span>'
        )
    return f'<div class="si-ids">{"".join(parts)}</div>' if parts else ""


def metadata(info: Info) -> str:
    sid = escape(info.slot_id.strip(), quote=True)
    report_val = (
        f'<span class="si-time si-mono">{_text(info.last_report)}</span>'
        f"{_freshness_html(info.freshness)}"
    )
    items = [
        _item(
            label("Reported IP", "上报出口 IP", inline=True),
            _text(info.egress_ip),
            "si-mono",
        ),
        _item(
            label("Model provider", "模型提供方", inline=True),
            _text(info.model_provider),
        ),
        _item(label("Region", "区域", inline=True), _text(info.region)),
        _item(label("IP type", "IP 类型", inline=True), _ip_type_html(info.ip_type)),
        _item(
            label("Host provider", "主机商", inline=True),
            _text(info.host_provider),
        ),
        _item(
            label("IP provider", "IP 提供商", inline=True),
            _text(info.ip_provider),
        ),
        _item(
            label("Last report", "最近上报", inline=True),
            report_val,
            "si-report",
            "si-wide",
        ),
    ]
    return (
        f'<div class="si-meta" id="admin-meta-{sid}" data-fleet-readonly>'
        f'{_ids_html(info)}<dl class="si-dl">{"".join(items)}</dl></div>'
    )


def group(title: str, rows: Sequence[str]) -> str:
    heading = escape(title.strip()) or _EM_DASH
    sub = label(
        "Separate service connections on one host",
        "同一主机上的独立服务连接",
        inline=True,
    )
    return (
        '<section class="si-group">'
        f'<header class="si-head"><h3 class="si-title">{heading}</h3>'
        f'<p class="si-sub">{sub}</p></header>'
        f'<div class="si-rows">{"".join(rows)}</div></section>'
    )
