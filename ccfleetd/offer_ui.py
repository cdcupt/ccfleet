"""Public slot offers: explicit labels and prices, never machine access details."""
from __future__ import annotations

import re
from collections.abc import Mapping
from decimal import Decimal
from html import escape
from typing import Any, Optional
from urllib.parse import urlencode

from . import offers, pricing, slots, status
from .bilingual import label

PAGE_SIZE = 20

CSS = """
.slot-offer{display:flex;flex-wrap:wrap;gap:10px 20px;margin:12px 0 16px;
padding:14px 16px;border:1px solid var(--rule-soft);border-radius:var(--radius-md);
background:var(--surface-subtle)}
.slot-offer>div{min-width:0;overflow-wrap:anywhere;font-size:13.5px}
.slot-offer b{display:block;font-size:12px;color:var(--muted);font-weight:580;margin-bottom:4px}
.offer-sheet{overflow:auto;border:1px solid var(--rule);border-radius:14px;
background:
linear-gradient(90deg,var(--panel) 30%,transparent),
linear-gradient(90deg,transparent,var(--panel) 70%) 100% 0,
radial-gradient(farthest-side at 0 50%,rgba(20,20,19,.11),transparent),
radial-gradient(farthest-side at 100% 50%,rgba(20,20,19,.11),transparent) 100% 0;
background-repeat:no-repeat;background-color:var(--panel);
background-size:36px 100%,36px 100%,12px 100%,12px 100%;
background-attachment:local,local,scroll,scroll;
box-shadow:var(--shadow)}
.offer-table{width:100%;min-width:660px;border-collapse:collapse;font-size:13.5px}
.offer-table th,.offer-table td{text-align:left;padding:15px 16px;
border-bottom:1px solid var(--rule-soft);
vertical-align:middle;overflow-wrap:anywhere}
.offer-table thead th{font-size:12px;color:var(--muted);font-weight:640;letter-spacing:0;
background:var(--surface-subtle);border-bottom:1px solid var(--rule);white-space:nowrap}
.offer-table tbody th{text-transform:none;letter-spacing:normal;font-weight:650;
background:none;color:var(--ink);white-space:nowrap}
.offer-table tbody tr{transition:background-color .14s var(--ease)}
.offer-table tbody tr:hover{background:var(--surface-subtle)}
.offer-tag{display:inline-flex;align-items:center;max-width:100%;padding:3px 10px;
border:1px solid var(--rule);border-radius:var(--radius-pill);font-size:12px;font-weight:620;
line-height:1.45;color:var(--muted);background:var(--inset);overflow-wrap:anywhere}
.offer-tag.offer-host{color:#1e4b91;background:#edf5ff;border-color:#bad4f4}
.offer-tag.offer-ip{color:#6933a7;background:#f4edff;border-color:#d8c4ef}
.offer-tag.offer-available{color:var(--ok);background:var(--ok-bg);border-color:var(--ok-line)}
.offer-tag.offer-busy{color:var(--warn);background:var(--warn-bg);border-color:var(--warn-line)}
.offer-tag.offer-unavailable{color:var(--bad);background:var(--bad-bg);border-color:var(--bad-line)}
.ip-category{display:inline-block;padding:3px 9px;border-radius:var(--radius-pill);font-size:12px;
font-weight:620;white-space:nowrap;background:var(--inset);border:1px solid var(--rule-soft)}
.ip-category.residential{color:#60269c;background:#f4edff;border-color:#cdb5e8}
.ip-category.isp{color:#1253a0;background:#edf5ff;border-color:#a9c9ec}
.ip-category.datacenter{color:#374151;background:#f3f4f6;border-color:#cbd5e1}
@media(prefers-color-scheme:dark){
:root:not([data-theme="light"]) .offer-tag.offer-host{
color:#a5ccff;background:#132943;border-color:#355d8a}
:root:not([data-theme="light"]) .offer-tag.offer-ip{
color:#d9b8ff;background:#2c1b43;border-color:#60417e}
:root:not([data-theme="light"]) .ip-category.residential{
color:#e9d5ff;background:#2e1065;border-color:#6b21a8}
:root:not([data-theme="light"]) .ip-category.isp{
color:#bfdbfe;background:#172554;border-color:#1e40af}
:root:not([data-theme="light"]) .ip-category.datacenter{
color:#e2e8f0;background:#1e293b;border-color:#475569}}
.offer-table tbody tr:last-child>*{border-bottom:0}.offer-table td:last-child{white-space:nowrap}
.offer-note{font-size:13.5px;color:var(--muted);margin:12px 0}
.alpha-badge{display:inline-flex;align-items:center;border:1px solid var(--acc-line);
border-radius:var(--radius-pill);padding:3px 9px;background:var(--acc-soft);color:var(--acc);
font-size:11.5px;font-weight:680;line-height:1.35;white-space:nowrap}
.offer-rate{font-size:16.5px;font-weight:700;color:var(--ink);font-variant-numeric:tabular-nums}
.offer-breakdown{font-size:12.5px;min-width:180px;margin-top:6px;white-space:normal;line-height:1.7}
.offer-breakdown summary{cursor:pointer;color:var(--acc);font-weight:580;padding-block:3px}
.offer-breakdown dl{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:7px 0;
margin:10px 0 4px;min-width:210px;max-width:360px;line-height:1.5;font-variant-numeric:tabular-nums}
.offer-breakdown dt,.offer-breakdown dd{margin:0}
.offer-breakdown dt{padding-right:14px}
.offer-breakdown dd{text-align:right;white-space:nowrap}
.offer-breakdown .offer-total{border-top:1px solid var(--rule-soft);padding-top:8px;
margin-top:2px;font-weight:680}
.offer-choice .offer-breakdown{margin-top:8px}
.offer-compact{display:flex;flex-wrap:wrap;align-items:center;gap:5px 8px;
font-size:12px;font-weight:450;color:var(--muted);margin-top:6px;
line-height:1.5;overflow-wrap:anywhere}
.offer-compact-quote{white-space:nowrap;font-variant-numeric:tabular-nums;color:var(--ink);
font-weight:550}
.offer-choices{margin:14px 0;display:grid;gap:10px}
.offer-choice{display:flex;flex-wrap:wrap;gap:10px 18px;align-items:center;
justify-content:space-between;
padding:14px 16px;background:var(--surface-subtle);border:1px solid var(--rule-soft);
border-radius:var(--radius-md)}
.offer-choice p{margin:0;font-size:13.5px}.offer-choice .offer-compact{margin-top:2px}
.slot-filters{display:flex;align-items:flex-end;flex-wrap:wrap;gap:14px;margin:16px 0;
padding:18px 20px;background:var(--inset);border:1px solid var(--rule);
border-radius:14px}
.slot-filters>label{display:grid;gap:6px;flex:1 1 150px;min-width:0;margin:0}
.slot-filters input,.slot-filters select{width:100%;min-width:0;min-height:42px;
padding:9px 12px;border:1px solid var(--rule);border-radius:10px;
background:var(--panel);color:var(--ink);font:inherit;
transition:border-color .14s var(--ease),background-color .14s var(--ease)}
.slot-filters input:focus,.slot-filters select:focus{background:var(--panel);
border-color:var(--acc);outline:none;box-shadow:0 0 0 3px var(--acc-soft)}
.slot-filters input:focus-visible,.slot-filters select:focus-visible{
outline:2px solid var(--acc);outline-offset:2px}
.slot-filters .filter-search{flex:2 1 240px}.slot-filter-actions{display:flex;gap:12px;
align-items:center;padding-bottom:1px}.slot-browser-pages{display:flex;flex-wrap:wrap;
align-items:center;justify-content:space-between;gap:12px;margin-top:18px}
.slot-browser-pages p{margin:0}.slot-browser-pages nav{display:flex;gap:10px}
.offer-examples{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,240px),1fr));
align-items:start;gap:18px;margin:20px 0}
.offer-example{display:flex;flex-direction:column;padding:24px 26px;
border:1px solid var(--rule);border-radius:var(--radius);background:var(--panel);box-shadow:none;
min-width:0;animation:cf-rise .46s var(--ease) both;
transition:transform .24s var(--ease),border-color .2s var(--ease),
box-shadow .24s var(--ease)}
.offer-example:nth-child(2){animation-delay:.06s}.offer-example:nth-child(3){animation-delay:.12s}
.offer-example:hover{border-color:var(--ink);transform:translateY(-2px);box-shadow:var(--shadow)}
.offer-example>.ip-category{align-self:flex-start}
.offer-example h3{font-family:var(--serif);font-size:21px;font-weight:500;
letter-spacing:-.015em;margin:14px 0 4px}
.offer-example p{margin:4px 0 8px}
.offer-example .offer-rate{margin-top:auto;padding-top:16px;border-top:1px solid var(--rule-soft);
font-family:var(--serif);font-size:28px;font-weight:500;letter-spacing:-.02em}
.offer-example-brands{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:4px 12px;
margin:12px 0 18px;font-size:12px;line-height:1.5}
.offer-example-brands dt{color:var(--muted);margin:0}
.offer-example-brands dd{margin:2px 0 0;overflow-wrap:anywhere}
.offer-example-brands dt:nth-of-type(1){grid-row:1;grid-column:1}
.offer-example-brands dd:nth-of-type(1){grid-row:2;grid-column:1}
.offer-example-brands dt:nth-of-type(2){grid-row:1;grid-column:2}
.offer-example-brands dd:nth-of-type(2){grid-row:2;grid-column:2}
.offer-policy{margin:18px 0 0;border:1px solid var(--rule);border-radius:14px;
background:var(--panel);font-size:13.5px;overflow:hidden}
.offer-policy>summary{cursor:pointer;list-style:none;display:flex;align-items:center;
justify-content:space-between;gap:14px;padding:16px 20px;color:var(--ink);font-size:14.5px;
line-height:1.45;font-weight:620;transition:background-color .14s var(--ease)}
.offer-policy>summary::-webkit-details-marker{display:none}
.offer-policy>summary::marker{content:''}
.offer-policy>summary::after{content:'+';margin-left:auto;flex:none;color:var(--acc);
font:400 20px/1 var(--mono)}
.offer-policy[open]>summary::after{content:'−'}
.offer-policy>summary:hover,.offer-policy[open]>summary{background:var(--surface-subtle)}
.offer-policy[open]>summary{border-bottom:1px solid var(--rule-soft)}
.offer-policy .offer-note{margin:12px 20px;max-width:72ch;line-height:1.68}
.offer-policy .offer-note:last-child{margin-bottom:18px}
.slot-browser .offer-table form{margin:0}.slot-browser .offer-table td{padding-block:12px}
.offer-purchase-actions{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
.offer-purchase-actions .btn{min-height:42px;white-space:normal}
@media(max-width:760px){.slot-filters{padding:14px}
.offer-policy>summary{padding:14px 16px}.offer-policy .offer-note{margin:12px 16px}}
@media(max-width:560px){.slot-filters>label,.slot-filters .filter-search{flex-basis:100%}
.slot-offer{gap:10px 16px}.slot-offer>div{flex:1 1 40%}}
"""


def ip_label(kind: str) -> str:
    en, zh = {"residential": ("Residential", "住宅 IP"),
              "isp": ("ISP", "ISP IP"),
              "datacenter": ("Datacenter", "机房 IP")}.get(kind, ("Not verified", "尚未核实"))
    style = kind if kind in ("residential", "isp", "datacenter") else "unknown"
    return f'<span class="ip-category {style}">' + label(en, zh, inline=True) + '</span>'


def alpha_label() -> str:
    return '<span class="alpha-badge">' + label("Alpha", "Alpha 内测", inline=True) + '</span>'


def rate(node: Mapping[str, Any], fallback: Optional[pricing.Price] = None) -> str:
    # A legacy selling price is never evidence of a machine's resource costs.
    price = offers.public(node.get("offer"))["price"]
    if price is None:
        return label("Pricing unavailable", "价格暂不可用", inline=True)
    shown = escape(pricing.display(price))
    return label(shown + " / month", shown + "／月", inline=True)


def breakdown(node: Mapping[str, Any]) -> str:
    """Publish only validated monthly USD quote items, never supplier/access records."""
    offer = node.get("offer")
    quote = offers.quote(offer) if isinstance(offer, offers.Offer) else None
    if quote is None:
        return ""
    rows = []

    def item(en: str, zh: str, value: pricing.Price, *, total: bool = False) -> None:
        style = ' class="offer-total"' if total else ''
        rows.append('<dt' + style + '>' + label(en, zh, inline=True) + '</dt><dd'
                    + style + '>' + escape(pricing.display(value)) + '</dd>')

    if quote.bundled:
        item("VPS + exit IP (bundled)", "VPS 与出口 IP（打包）", quote.hosting)
    else:
        item("VPS cost", "VPS 成本", quote.hosting)
        item("Exit-IP cost", "出口 IP 成本", quote.ip)
    if quote.rounding_adjustment:
        adjustment = quote.rounding_adjustment
        shown = pricing.Price(format(abs(adjustment), ".2f"), "USD")
        rows.append('<dt>' + label("Monthly rounding adjustment", "月成本舍入调整", inline=True)
                    + '</dt><dd>' + ('−' if adjustment < 0 else '+')
                    + escape(pricing.display(shown)) + '</dd>')
    item("Monthly resource cost", "每月资源成本", quote.resource)
    item("Service fee", "服务费", quote.service_fee)
    item("Total monthly price", "每月总价", quote.total, total=True)
    return ('<details class="offer-breakdown"><summary>'
            + label("Monthly price breakdown", "月费明细", inline=True)
            + '</summary><dl>' + ''.join(rows) + '</dl></details>')


def quoted_rate(node: Mapping[str, Any]) -> str:
    return '<strong class="offer-rate">' + rate(node) + '</strong>' + breakdown(node)


def _brand(value: str, kind: str) -> str:
    style = kind if value and kind in {"host", "ip"} else "unknown"
    text = escape(value) if value else label("Not provided", "尚未提供", inline=True)
    return '<span class="offer-tag offer-' + style + '">' + text + '</span>'


def _availability(value: tuple[str, str]) -> str:
    en, zh = value
    style = {"Available": "available", "In use": "busy", "Preparing": "busy",
             "Unavailable": "unavailable"}.get(en, "unknown")
    return ('<span class="offer-tag offer-' + style + '">'
            + label(en, zh, inline=True) + '</span>')


def details(node: Mapping[str, Any]) -> str:
    """A holder's own card, including honest unknowns for older unconfigured nodes."""
    offer = offers.public(node.get("offer"))
    cells = ((label("Host provider", "主机服务商", inline=True),
              _brand(offer["host_brand"], "host")),
             (label("IP provider", "IP 服务商", inline=True), _brand(offer["ip_brand"], "ip")),
             (label("IP type", "IP 类型", inline=True), ip_label(offer["ip_type"])),
             (label("Current Alpha quote", "当前 Alpha 报价", inline=True), quoted_rate(node)))
    return '<div class="slot-offer">' + ''.join(
        '<div><b>' + title + '</b>' + value + '</div>' for title, value in cells) + '</div>' \
        + '<p class="offer-note">' + label(
            "An already agreed billing period keeps its agreed price. For a Fleet-credit "
            "renewal, you will receive an updated quote before renewal. An existing monthly "
            "card plan keeps its confirmed rate when the machine's offer changes.",
            "已经约定的账期继续按原价执行。余额续费前会提供新报价；已有银行卡月付计划保持确认的价格，"
            "主机报价变化不会给已有计划改价。", inline=True) + '</p>'


def compact(node: Mapping[str, Any]) -> str:
    if node.get("offer") is None:
        return ""
    offer = offers.public(node.get("offer"))
    return ('<small class="offer-compact"><span>' + _brand(offer["host_brand"], "host") + ' / '
            + _brand(offer["ip_brand"], "ip") + '</span>'
            + ip_label(offer["ip_type"]) + '<span class="offer-compact-quote">'
            + label('Current Alpha quote: ', '当前 Alpha 报价：', inline=True)
            + rate(node) + '</span></small>')


def available(store: Any, account: Mapping[str, Any], now: float,
              max_age: float) -> list[Mapping[str, Any]]:
    """Only likely eligible choices; the store rechecks claim eligibility atomically."""
    free = {s["node_id"] for s in store.list_slots(kind=slots.MACHINE_SLOT)
            if s["state"] == slots.FREE and s.get("present") == 0}
    latest = store.latest_heartbeats()
    result = []
    for node in store.list_nodes():
        heartbeat = latest.get(node["id"])
        if (node["id"] in free and node.get("enabled") is not False
                and node.get("capacity", 0) > 0
                and node.get("reserved_for") in (None, account["id"])
                and status.public_machine_number(node) is not None
                and heartbeat is not None and heartbeat["ts"] >= now - max_age
                and offers.public(node.get("offer"))["price"] is not None):
            result.append(node)
    return result


def choices(store: Any, account: Mapping[str, Any], csrf: str, now: float,
            max_age: float) -> str:
    rows = []
    for node in available(store, account, now, max_age):
        number = status.public_machine_number(node)
        rows.append('<div class="offer-choice"><div><p><strong>'
                    + label(f"Machine {number}", f"主机 {number}", inline=True)
                    + '</strong></p>' + compact(node) + breakdown(node) + '</div>'
                    '<form method="post" action="/account/claim">'
                    f'<input type="hidden" name="csrf" value="{escape(csrf)}">'
                    f'<input type="hidden" name="machine_number" value="{number}">'
                    '<button class="primary" type="submit">'
                    + label("Claim this slot", "领取此槽位", inline=True)
                    + '</button></form></div>')
    if not rows:
        return '<p class="offer-note">' + label(
            "No priced slot is ready for your account yet. Check back or contact the operator.",
            "暂时没有已定价且可供你领取的槽位，请稍后查看或联系运营者。", inline=True) + '</p>'
    return '<div class="offer-choices">' + ''.join(rows) + '</div>'


def _browse_option(value: str, en: str, zh: str, selected: bool) -> str:
    # Options need native text, not the bilingual spans used in ordinary labels.
    return ('<option value="' + escape(value) + '" data-copy-en="' + escape(en)
            + '" data-copy-zh="' + escape(zh) + '"' + (' selected' if selected else '')
            + '>' + escape(en) + '</option>')


def _browse_params(query: Mapping[str, str], brands: set[str]) -> dict[str, str]:
    def text(key: str, limit: int) -> str:
        value = query.get(key, "")
        if not isinstance(value, str) or any(ord(char) < 32 for char in value):
            return ""
        value = value.strip()
        return value[:limit] if key == "q" else value if len(value) <= limit else ""

    search, brand, kind, page = text("q", 80), text("brand", 48), text("type", 16), text("page", 7)
    return {"q": search, "brand": brand if brand in brands else "",
            "type": kind if kind in ("residential", "isp", "datacenter") else "",
            "page": page if re.fullmatch(r"[0-9]{1,6}", page) else "1"}


def browse(store: Any, account: Mapping[str, Any], csrf: str, now: float,
           max_age: float, query: Mapping[str, str], can_claim: bool = True,
           *, purchase: bool = False, monthly: bool = False) -> str:
    """An eligible inventory page, separate from the holder's own slot controls.

    Search and pagination use approved public metadata only. These are choices,
    not reservations: the existing claim action rechecks eligibility atomically.
    """
    return _browser(available(store, account, now, max_age), query,
                    path="/account/available", csrf=csrf, can_claim=can_claim,
                    purchase=purchase, monthly=monthly)


def _browser(nodes: list[Mapping[str, Any]], query: Mapping[str, str], *, path: str,
             csrf: str = "", can_claim: bool = False,
             availability: Optional[Mapping[str, tuple[str, str]]] = None,
             reported: Optional[set[str]] = None, purchase: bool = False,
             monthly: bool = False) -> str:
    """Shared bounded filters and rows; only the authenticated wrapper can claim."""
    public_inventory = availability is not None
    nodes = sorted(nodes, key=lambda node: status.public_machine_number(node) or 0)
    brands = {value for node in nodes for key, value in offers.public(node.get("offer")).items()
              if key in ("host_brand", "ip_brand") and value}
    selected = _browse_params(query, brands)
    search = selected["q"].casefold()
    matching = []
    for node in nodes:
        public = offers.public(node.get("offer"))
        number = status.public_machine_number(node)
        searchable = " ".join((public["host_brand"], public["ip_brand"], public["ip_type"],
                               f"Machine {number}", f"主机 {number}",
                               {"residential": "住宅", "datacenter": "机房"}
                               .get(public["ip_type"], ""))).casefold()
        if (search and search not in searchable
                or selected["brand"] and selected["brand"] not in (
                    public["host_brand"], public["ip_brand"])
                or selected["type"] and selected["type"] != public["ip_type"]):
            continue
        matching.append(node)
    total = len(matching)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(1, min(int(selected["page"]), pages))
    first = (page - 1) * PAGE_SIZE
    shown = matching[first:first + PAGE_SIZE]
    filters = ('<form class="slot-filters" method="get" action="' + path + '">'
               '<label class="filter-search">' + label("Search", "搜索", inline=True)
               + '<input type="search" name="q" maxlength="80" value="'
               + escape(selected["q"]) + '" placeholder="Provider or Machine number" '
               'data-placeholder-en="Provider or Machine number" '
               'data-placeholder-zh="服务商或主机编号"></label><label>'
               + label("Provider", "服务商", inline=True) + '<select name="brand">'
               + _browse_option("", "All providers", "全部服务商", not selected["brand"])
               + ''.join(_browse_option(brand, brand, brand, selected["brand"] == brand)
                         for brand in sorted(brands, key=lambda brand: (brand.casefold(), brand)))
               + '</select></label><label>' + label("IP type", "IP 类型", inline=True)
               + '<select name="type">'
               + ''.join(_browse_option(value, en, zh, selected["type"] == value)
                         for value, en, zh in (("", "All network types", "全部网络类型"),
                                               ("residential", "Residential", "住宅 IP"),
                                               ("isp", "ISP", "ISP IP"),
                                               ("datacenter", "Datacenter", "机房 IP")))
               + '</select></label><div class="slot-filter-actions"><button type="submit">'
               + label("Search", "搜索", inline=True) + '</button>'
               '<a href="' + path + '">' + label("Reset", "重置", inline=True)
               + '</a></div></form>')
    rows = []
    for node in shown:
        public = offers.public(node.get("offer"))
        number = status.public_machine_number(node)
        machine = label(f"Machine {number}", f"主机 {number}", inline=True)
        action = ('<form method="post" action="/account/claim">'
                  '<input type="hidden" name="csrf" value="' + escape(csrf) + '">'
                  f'<input type="hidden" name="machine_number" value="{number}">'
                  '<button class="primary" type="submit">'
                  + label("Claim this slot", "领取此槽位", inline=True)
                  + '</button></form>') if can_claim else ''
        if can_claim and purchase:
            action = ('<a class="btn primary" href="/account/purchase?machine_number='
                      + str(number) + '">'
                      + label("Review price", "确认价格", inline=True) + '</a>')
        if monthly:
            action = ('<div class="offer-purchase-actions">' + action
                      + '<a class="btn" href="/account/subscribe?machine_number='
                      + str(number) + '">'
                      + label("Pay monthly", "按月付款", inline=True) + '</a></div>')
        action = '<td>' + action + '</td>' if action else ''
        if reported is None or node["id"] in reported:
            machine = '<a href="/status#machine-' + str(number) + '">' + machine + '</a>'
        state = ('<td>' + _availability(availability[node["id"]]) + '</td>'
                 if public_inventory else '')
        rows.append('<tr><th scope="row">' + machine + '</th><td>'
                    + _brand(public["host_brand"], "host") + '</td><td>'
                    + _brand(public["ip_brand"], "ip") + '</td><td>' + ip_label(public["ip_type"])
                    + '</td>' + state + '<td>' + quoted_rate(node) + '</td>' + action + '</tr>')
    heads = [("Slot machine", "槽位主机"), ("Host provider", "主机服务商"),
             ("IP provider", "IP 服务商"), ("IP type", "IP 类型"),
             ("Current Alpha quote", "当前 Alpha 报价")]
    if public_inventory:
        heads.insert(4, ("Availability", "可用情况"))
    if can_claim or monthly:
        heads.append(("Action", "操作"))
    region_en, region_zh = (("Slot catalogue", "槽位目录") if public_inventory else
                            ("Available slot machines", "可领取槽位主机"))
    table = ('<div class="offer-sheet" role="region" aria-label="' + region_en + '" '
             'data-aria-label-en="' + region_en + '" data-aria-label-zh="' + region_zh
             + '" tabindex="0"><table class="offer-table">'
             '<thead><tr>' + ''.join('<th scope="col">' + label(en, zh, inline=True)
                                     + '</th>' for en, zh in heads)
             + '</tr></thead><tbody>' + ''.join(rows) + '</tbody></table></div>') if rows else (
                 '<p class="offer-note">' + label(
                     "No machines match these filters." if public_inventory else
                     "No available machines match these filters.",
                     "没有符合筛选条件的主机。" if public_inventory else
                     "没有符合筛选条件的可领取主机。", inline=True) + '</p>')

    def page_link(target: int, en: str, zh: str) -> str:
        parameters = {key: value for key, value in selected.items() if key != "page" and value}
        parameters["page"] = str(target)
        return '<a class="btn" href="' + escape(path + '?' + urlencode(parameters)) \
            + '">' + label(en, zh, inline=True) + '</a>'

    navigation = (page_link(page - 1, "Previous", "上一页") if page > 1 else '')
    navigation += (page_link(page + 1, "Next", "下一页") if page < pages else '')
    count = label(f"Showing {first + 1 if total else 0}–{first + len(shown)} of {total} "
                  + ("matching machines." if public_inventory else "matching available machines."),
                  f"共 {total} 台" + ("主机" if public_inventory else "可领取主机")
                  + "符合条件，当前显示第 "
                  f"{first + 1 if total else 0}–{first + len(shown)} 台。", inline=True)
    pagination = ('<div class="slot-browser-pages"><p class="offer-note">'
                  + label(f"Page {page} of {pages}", f"第 {page}／{pages} 页", inline=True)
                  + '</p><nav aria-label="Inventory pages" '
                  'data-aria-label-en="Inventory pages" data-aria-label-zh="主机列表分页">'
                  + navigation + '</nav></div>')
    return ('<section class="slot-browser">' + filters + '<p class="offer-note">'
            + count + '</p>' + table + pagination + '</section>')


def _public_nodes(store: Any) -> list[Mapping[str, Any]]:
    declared = {slot["node_id"] for slot in store.list_slots()}
    return [node for node in store.list_nodes()
            if node.get("enabled") and node["id"] in declared
            and status.public_machine_number(node) is not None]


def _pricing_policy() -> str:
    """The same complete pricing and Alpha disclosures on examples and inventory."""
    paragraphs = (
        ("Alpha pricing passes through recorded VPS and exit-IP costs, plus a monthly "
         "service fee of 10% of resource cost, with a $2 minimum per slot. "
         "Costs are normalized to an average calendar month and converted to USD "
         "by the operator. Resource cost and service fee are each rounded to cents, "
         "then added. Your Claude subscription and extra usage are billed separately.",
         "Alpha 定价按已记录的 VPS 与出口 IP 成本，加收资源成本 10% 的月服务费，"
         "每个槽位的服务费最低为 2 美元。成本折算为平均自然月并由运营者换算为美元；"
         "资源成本和服务费分别舍入到美分后相加。Claude 订阅及额外用量另行计费。"),
        ("Annual costs divide by 12; 30-day costs multiply by 365/360. Missing or "
         "unconverted costs leave pricing unavailable. A normalization rounding line "
         "reconciles any difference between rounded components and resource cost.",
         "年付成本除以 12，30 天成本乘以 365/360。成本缺失或尚未换算时，价格暂不可用。"
         "如单项舍入与资源成本合计存在差异，折算舍入行会说明差额。"),
        ("ISP, residential and datacenter describe network types, not a quality ranking or a "
         "guarantee of Claude compatibility. Each customer receives a dedicated VPS "
         "and dedicated exit IP. All types use the same pricing formula. "
         "Bundled supplier costs are shown without an invented split.",
         "ISP、住宅与机房表示网络类型，并非质量排名，也不保证 Claude 兼容性。每位客户使用独立 "
         "VPS 和独立出口 IP。所有类型采用同一定价公式。供应商打包成本按记录展示，不虚构拆分。"),
        ("Available means unallocated, not a promise of eligibility. Sign in, choose a priced "
         "slot and review the payment choices shown for your account. Card top-ups add Fleet "
         "credit. A credit purchase buys one calendar UTC month. It does not charge or renew "
         "automatically; you confirm each purchase and renewal. Optional Pay monthly card "
         "plans start only after explicit agreement and the first Stripe payment, then renew "
         "independently until canceled. Existing slots, balances and prepaid time are not "
         "enrolled or converted automatically.",
         "可领取表示槽位尚未分配，不保证账号符合领取条件。请先登录选择有报价的槽位，"
         "核对显示给你的付款方式。银行卡充值用于增加 Fleet 余额；余额购买一次只支付按 UTC "
         "计算的一个日历月，购买与续费都需另外确认，不会自动扣款或续费。可选的按月付款"
         "银行卡计划，只有你明确同意并在 Stripe 完成首笔付款后才会开通，各槽位独立续费，"
         "直到取消。已有槽位、余额和预付费时间不会自动加入或转换。"),
        ("Alpha is still being tested. The operator has had encouraging results with one "
         "residential slot; reliability across providers, configurations and multiple users "
         "is still being evaluated. Alpha pricing is introductory and may change for new "
         "purchases or Fleet-credit renewals. For a credit renewal, you will receive an "
         "updated quote before renewal; an already agreed billing period retains its agreed "
         "price. Existing monthly card plans keep their confirmed rate when a machine's "
         "offer changes.",
         "Alpha 仍在测试中。运营者自用一个住宅槽位的结果令人鼓舞，但不同服务商、配置及多用户"
         "情况下的可靠性仍在评估。Alpha 价格为初期定价，新购买或余额续费的报价以后可能调整；"
         "余额续费前会提供新报价，已经约定的账期继续按原价执行。已有银行卡月付计划保持确认"
         "的价格，主机报价变化不会给已有计划改价。"),
    )
    return ('<details class="offer-policy"><summary>'
            + label("Alpha pricing & service limits", "Alpha 定价与服务说明", inline=True)
            + '</summary>' + ''.join('<p class="offer-note">' + label(en, zh, inline=True)
                                    + '</p>' for en, zh in paragraphs) + '</details>')


def public_browse(store: Any, now: float, max_age: float, query: Mapping[str, str]) -> str:
    """Public inventory is metadata only; it never reads holders or accepts claims."""
    nodes = _public_nodes(store)
    latest = store.latest_heartbeats()
    declared = {slot["node_id"]: slot for slot in store.list_slots()}
    states = {}
    for node in nodes:
        slot, beat = declared[node["id"]], latest.get(node["id"])
        if not beat or beat["ts"] < now - max_age:
            state = ("Unavailable", "暂不可用")
        elif slot["state"] == slots.FREE and slot.get("present") == 0:
            state = ("Available", "可领取")
        elif slot["state"] in slots.HELD:
            state = ("In use", "已领取")
        else:
            state = ("Preparing", "准备中")
        states[node["id"]] = state
    return (_browser(nodes, query, path="/slots", availability=states, reported=set(latest))
            + '<p class="offer-note"><a class="btn primary" href="/account/available">'
            + label("Sign in to choose a slot", "登录并选择槽位", inline=True) + '</a></p>'
            + _pricing_policy())


def catalogue(store: Any, now: float, max_age: float) -> str:
    """At most three recorded example configurations; never a homepage inventory."""
    nodes = sorted(_public_nodes(store), key=lambda node: status.public_machine_number(node) or 0)
    if not nodes:
        return ""
    distinct = []
    seen = set()
    for node in nodes:
        offer = node.get("offer")
        value = offers.quote(offer)
        if value is None:
            continue
        key = (offer.host_brand, offer.ip_brand, offer.ip_type, value.hosting.amount,
               value.ip.amount, value.resource.amount, value.total.amount, value.bundled)
        if key not in seen:
            seen.add(key)
            distinct.append(node)
    def by_price(node):
        return Decimal(offers.quote(node["offer"]).total.amount), status.public_machine_number(node)

    distinct.sort(key=by_price)
    selected = []
    for kind in ("residential", "isp", "datacenter"):
        representative = next((node for node in distinct if node["offer"].ip_type == kind), None)
        if representative is not None:
            selected.append(representative)
    selected.extend(node for node in distinct if node not in selected)
    cards = []
    for node in sorted(selected[:3], key=by_price):
        offer = offers.public(node.get("offer"))
        number = status.public_machine_number(node)
        cards.append('<article class="offer-example">' + ip_label(offer["ip_type"])
                     + '<h3>' + label("Example configuration", "配置示例", inline=True) + '</h3>'
                     '<p class="offer-note">'
                     + label(f"Recorded on Machine {number}", f"记录来自主机 {number}", inline=True)
                     + '</p><dl class="offer-example-brands"><dt>'
                     + label("Host provider", "主机服务商", inline=True) + '</dt><dd>'
                     + _brand(offer["host_brand"], "host") + '</dd><dt>'
                     + label("IP provider", "IP 服务商", inline=True) + '</dt><dd>'
                     + _brand(offer["ip_brand"], "ip") + '</dd></dl>'
                     + quoted_rate(node) + '</article>')
    examples = ('<div class="offer-examples">' + ''.join(cards) + '</div>') if cards else (
        '<p class="offer-note">' + label(
            "Pricing unavailable until recorded costs support example quotes.",
            "已记录成本支持示例报价前，价格暂不可用。", inline=True) + '</p>')
    return ('<section class="band" id="slot-pricing"><h2>'
            + label("Slots & pricing", "槽位与价格", inline=True) + ' ' + alpha_label() + '</h2>'
            '<p class="offer-note">' + label(
                "A few examples from recorded configurations. These are current Alpha quotes, "
                "not a promise that a matching slot is available. Browse the catalogue for "
                "all providers, prices and availability.",
                "以下为已记录配置的部分示例，展示当前 Alpha 报价，不保证同类槽位可领取。"
                "完整服务商、价格与可用情况请查看槽位目录。", inline=True) + '</p>'
            + examples + '<p><a class="btn primary" href="/slots">'
            + label("View all slots", "查看全部槽位", inline=True) + '</a></p>'
            + _pricing_policy() + '</section>')
