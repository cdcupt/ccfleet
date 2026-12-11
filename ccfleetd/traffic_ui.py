"""Private, bilingual rendering of bounded traffic DTOs; no sampling or I/O."""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from html import escape

from ccfleet_agent import network_traffic as network

from .bilingual import label


def _unknown():
    return label("Unknown", "未知", inline=True)


def _number(value):
    return f"{value:,}" if network.counter(value) else _unknown()


def _bytes(value, *, rate=False):
    valid = network.number(value, network.MAX_COUNTER) if rate else network.counter(value)
    if not valid:
        return _unknown()
    unit = "B"
    amount = value
    for suffix in ("KB", "MB", "GB", "TB", "PB"):
        if amount < 1000:
            break
        amount /= 1000
        unit = suffix
    shown = f"{amount:,.2f}".rstrip("0").rstrip(".") if amount else "0"
    return shown + " " + unit + ("/s" if rate else "")


def _date(value):
    if not network.number(value):
        return _unknown()
    return datetime.fromtimestamp(value, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _seconds(value):
    return f"{value:,.2f}".rstrip("0").rstrip(".") if network.number(value) else _unknown()


def _metric(en, zh, value):
    return ('<div class="traffic-metric"><dt>' + label(en, zh, inline=True)
            + '</dt><dd>' + value + '</dd></div>')


def _region(identifier):
    return (' id="' + escape(identifier, quote=True) + '" data-fleet-readonly'
            if isinstance(identifier, str) and identifier else '')


def _compact_count(value):
    if not network.counter(value):
        return ""
    amount = float(value)
    for suffix, divisor in (("B", 1e9), ("M", 1e6), ("K", 1e3)):
        if amount >= divisor:
            shown = f"{amount / divisor:.2f}".rstrip("0").rstrip(".")
            return shown + suffix
    return f"{value:,}"


def _footnote(summary_en, summary_zh, body_html):
    return ('<details class="traffic-footnote"><summary>'
            + label(summary_en, summary_zh, inline=True)
            + '</summary><div class="traffic-footnote-body">'
            + body_html + '</div></details>')


def network_panel(reading, *, title, attribution="machine", region_id=None):
    reading = reading if isinstance(reading, Mapping) else {}
    state = reading.get("state")
    state = state if isinstance(state, str) else "unavailable"
    valid = (state == "ready" and all(network.counter(reading.get(key)) for key in
             ("received_bytes", "sent_bytes")) and network.number(reading.get("coverage_s"))
             and reading["coverage_s"] > 0)
    source = '<section class="traffic-panel"' + _region(region_id) + '><div class="traffic-head">'
    source += '<h3>' + title + '</h3>'
    if attribution == "shared_machine":
        badge = label("Shared NIC", "共享网卡", inline=True)
        scope = label("Shared machine NIC traffic · includes other slots and system activity; "
                      "not traffic attributable to your slot.",
                      "共享机器网卡流量 · 包含其他槽位与系统活动，不能归属于你的槽位。",
                      inline=True)
    elif attribution == "service":
        badge = label("Service namespace", "服务命名空间", inline=True)
        scope = label("Service network namespace · includes gateway, control "
                      "and other service traffic.",
                      "服务网络命名空间 · 包含网关、控制与其他服务流量。", inline=True)
    elif attribution == "private_owner":
        badge = label("Private Mac", "私有 Mac", inline=True)
        scope = label("Private owner Mac · Linux NIC byte counters are not collected on macOS.",
                      "私有 Mac 节点 · macOS 节点不采集 Linux 网卡字节计数。", inline=True)
    else:
        badge = label("Machine NIC", "机器网卡", inline=True)
        scope = label("Machine NIC traffic · includes all applications and system activity, "
                      "not only model API requests.",
                      "机器网卡流量 · 包含所有应用与系统活动，并非仅模型 API 请求。", inline=True)
    source += '<span class="traffic-tag">' + badge + '</span></div>'
    details = '<p class="traffic-meta">' + scope + '</p>'
    if valid:
        source += '<dl class="traffic-grid traffic-grid-4">' + ''.join((
            _metric("Received", "接收", _bytes(reading["received_bytes"])),
            _metric("Sent", "发送", _bytes(reading["sent_bytes"])),
            _metric("Latest receive rate", "最近接收速率",
                    _bytes(reading.get("receive_bytes_per_s"), rate=True)),
            _metric("Latest send rate", "最近发送速率",
                    _bytes(reading.get("send_bytes_per_s"), rate=True)))) + '</dl>'
        details += ('<p class="traffic-meta">'
                    + label("Measured period: ", "观测时段：", inline=True))
        details += _date(reading.get("measurement_started_at")) + ' – '
        details += _date(reading.get("measurement_through_at")) + '<br>'
        details += label("Valid interval coverage: ", "有效区间覆盖：", inline=True)
        details += _seconds(reading["coverage_s"]) + label(" seconds", " 秒", inline=True)
        details += ' · ' + label("Gaps: ", "缺口：", inline=True) + _number(reading.get("gaps"))
        details += ' · ' + label("Counter resets: ", "计数重置：", inline=True)
        details += _number(reading.get("resets")) + '</p>'
    else:
        words = {"warming": ("Collecting a baseline. Transfer totals need two valid observations.",
                              "正在建立基线，需要两次有效观测才能统计传输总量。"),
                 "stale": ("Network reading is stale. Current transfer and rates are unknown.",
                           "网络观测已过期，当前传输量与速率未知。")}
        fallback = (
            ("Not collected on private Mac nodes. Network transfer is not measured here "
             "(unknown is not zero).",
             "私有 Mac 节点未采集网卡流量，此处不统计网络传输量（未知不代表零）。")
            if attribution == "private_owner"
            else ("Network measurement unavailable. Unknown is not zero.",
                  "暂无网络观测；未知不是零。")
        )
        source += '<p class="traffic-status">' + label(*words.get(state, fallback),
                                                      inline=True) + '</p>'
        if network.number(reading.get("observed_at")):
            details += '<p class="traffic-meta">' + label("Last observation: ", "最近观测：",
                                                          inline=True)
            details += _date(reading["observed_at"]) + '</p>'
    details += '<p class="traffic-meta">' + label(
        "Measured intervals only. Gaps and resets are excluded. No historical or monthly "
        "traffic is inferred. Decimal units: 1 KB = 1,000 bytes.",
        "仅统计已观测区间，排除缺口与重置区间，不推算历史或月流量。十进制单位：1 KB = 1,000 字节。",
        inline=True) + '</p>'
    return source + _footnote("Details & notes", "明细与说明", details) + '</section>'


def api_panel(reading, *, fleet=False, reporting=None, eligible=None, region_id=None,
              scope="bound_slot_relay"):
    reading = reading if isinstance(reading, Mapping) else {}
    private_ledger = scope == "private_owner_ledger"
    source = '<section class="traffic-panel"' + _region(region_id) + '><div class="traffic-head">'
    source += '<h3>' + label("Model API usage", "模型 API 用量", inline=True) + '</h3>'
    if fleet:
        tag = (label("7d · Reporting slots: ", "近 7 天 · 报告槽位：", inline=True)
               + _number(reporting) + ' / ' + _number(eligible))
    elif private_ledger:
        tag = label("7d · Private Mac ledger", "近 7 天 · 私有 Mac 账本", inline=True)
    else:
        tag = label("7d · Bound slot relay", "近 7 天 · 绑定槽位中继", inline=True)
    source += '<span class="traffic-tag">' + tag + '</span></div>'
    if private_ledger:
        note = label(
            "Last 7 UTC dates · private Mac usage ledger. Includes completed responses and "
            "recorded tokens; failed requests are not tracked here.",
            "最近 7 个 UTC 日期 · 私有 Mac 用量账本，统计已完成响应与已记录 Token；"
            "不统计失败请求。",
            inline=True,
        )
    else:
        note = label("Last 7 UTC dates · current bound slot relay observations. "
                     "Includes direct local and gateway API use; not account-wide quota.",
                     "最近 7 个 UTC 日期 · 当前绑定槽位的中继观测，包含本地直连与网关 API 用量，"
                     "并非账号全局额度。", inline=True)
    if fleet:
        note += ' ' + label("Across bound slots; these are not DMIT-only API totals.",
                            "汇总当前绑定槽位，不是仅经 DMIT 的 API 总量。", inline=True)
    details = '<p class="traffic-meta">' + note + '</p>'
    if private_ledger:
        ready = (reading.get("state") == "ready" and reading.get("window_days") == 7
                 and network.counter(reading.get("success")))
    else:
        ready = (reading.get("state") == "ready" and reading.get("window_days") == 7
                 and all(network.counter(reading.get(key)) for key in
                         ("requests", "success", "errors"))
                 and reading["success"] + reading["errors"] == reading["requests"])
    if not ready:
        return (source + '<p class="traffic-status">' + label(
            "No fresh API observation. Current usage is unknown.",
            "暂无新鲜 API 观测，当前用量未知。", inline=True) + '</p>'
            + _footnote("Scope & notes", "范围与说明", details) + '</section>')
    tokens = reading.get("tokens")
    tokens = tokens if isinstance(tokens, Mapping) else {}
    if private_ledger:
        source += '<dl class="traffic-grid traffic-grid-3">' + ''.join((
            _metric("Completed", "已完成", _number(reading.get("success"))),
            _metric("Total tokens", "总 Token", _number(tokens.get("total_tokens"))),
            _metric("Other outcomes", "其他结果", label("Not tracked", "未统计", inline=True)),
        )) + '</dl>'
    else:
        source += '<dl class="traffic-grid traffic-grid-3">' + ''.join(
            _metric(en, zh, _number(reading.get(key))) for key, en, zh in (
                ("requests", "Requests", "请求"), ("success", "Completed", "已完成"),
                ("errors", "Other outcomes", "其他结果"))) + '</dl>'
    source += '<dl class="traffic-grid traffic-grid-4">' + ''.join(
        _metric(en, zh, _number(tokens.get(key))) for key, en, zh in (
            ("input_tokens", "Input tokens", "输入 Token"),
            ("output_tokens", "Output tokens", "输出 Token"),
            ("cache_read_input_tokens", "Cache read tokens", "缓存读取 Token"),
            ("cache_creation_input_tokens", "Cache write tokens", "缓存写入 Token"))) + '</dl>'
    details += '<p class="traffic-meta">' + label("Token response coverage: ", "Token 响应覆盖：",
                                                  inline=True)
    details += _number(reading.get("usage_samples")) + ' / '
    details += _number(reading.get("usage_eligible_messages")) + ' · '
    state = reading.get("token_state")
    state = state if isinstance(state, str) else "unknown"
    details += label(*{"complete": ("Complete recorded fields", "已记录字段完整"),
                       "partial": ("Partial recorded fields", "已记录字段不完整")}.get(state, (
                           "Token measurement unavailable", "暂无 Token 观测")), inline=True)
    details += '<br>' + label("Cache field coverage: read ", "缓存字段覆盖：读取 ", inline=True)
    details += _number(reading.get("cache_read_samples")) + ' / '
    details += _number(reading.get("usage_samples")) + ' · '
    details += label("write ", "写入 ", inline=True)
    details += _number(reading.get("cache_creation_samples")) + ' / '
    details += _number(reading.get("usage_samples")) + '</p>'
    details += '<p class="traffic-meta">' + label(
        "Missing replies or cache fields remain unknown. Cached context may be counted "
        "again on each request. Requests include failures and cancellations.",
        "缺失回复或缓存字段保持未知。缓存上下文可能在每次请求中重复计数。请求数包含失败与取消。",
        inline=True) + '</p>'
    return source + _footnote("Coverage & notes", "覆盖与说明", details) + '</section>'


def _slot_summary_chips(reading):
    reading = reading if isinstance(reading, Mapping) else {}
    chips = []
    net = reading.get("network")
    if (isinstance(net, Mapping) and net.get("state") == "ready"
            and network.counter(net.get("received_bytes"))
            and network.counter(net.get("sent_bytes"))):
        chips.append(
            f'<span class="traffic-chip">↓ {_bytes(net["received_bytes"])}'
            f' · ↑ {_bytes(net["sent_bytes"])}</span>'
        )
    elif reading.get("network_attribution") == "private_owner":
        chips.append('<span class="traffic-chip">'
                     + label("Private Mac", "私有 Mac", inline=True) + '</span>')
    api = reading.get("api")
    if isinstance(api, Mapping) and api.get("state") == "ready":
        if reading.get("api_scope") == "private_owner_ledger":
            if network.counter(api.get("success")):
                chips.append(
                    f'<span class="traffic-chip acc">{_number(api["success"])} '
                    + label("completed", "已完成", inline=True) + '</span>'
                )
        elif network.counter(api.get("requests")) and network.counter(api.get("success")):
            chips.append(
                f'<span class="traffic-chip acc">{_number(api["success"])} / '
                f'{_number(api["requests"])} ' + label("req", "请求", inline=True) + '</span>'
            )
        tokens = api.get("tokens")
        if isinstance(tokens, Mapping) and network.counter(tokens.get("total_tokens")):
            compact = _compact_count(tokens["total_tokens"])
            if compact:
                chips.append(
                    f'<span class="traffic-chip">{compact} '
                    + label("tokens", "Token", inline=True) + '</span>'
                )
    return '<span class="traffic-slot-chips">' + ''.join(chips) + '</span>' if chips else ''


def slot_panel(summary, *, slot_id=None):
    summary = summary if isinstance(summary, Mapping) else {}
    region_id = "slot-traffic-" + slot_id if isinstance(slot_id, str) and slot_id else None
    return ('<div class="traffic-grid traffic-pair"' + _region(region_id) + '>'
            + network_panel(summary.get("network"),
            title=label("Slot machine network", "槽位机器网络", inline=True),
            attribution=summary.get("network_attribution"))
            + api_panel(summary.get("api"), scope=summary.get("api_scope") or "bound_slot_relay")
            + '</div>')


def _controller_summary_chips(summary, slot_readings):
    chips = []
    host = summary.get("host")
    if (isinstance(host, Mapping) and host.get("state") == "ready"
            and network.counter(host.get("received_bytes"))
            and network.counter(host.get("sent_bytes"))):
        chips.append(
            '<span class="traffic-chip">'
            + label("Host ", "宿主机 ", inline=True)
            + f'↓ {_bytes(host["received_bytes"])} · ↑ {_bytes(host["sent_bytes"])}</span>'
        )
    api = summary.get("api")
    if (isinstance(api, Mapping) and api.get("state") == "ready"
            and network.counter(api.get("requests"))
            and network.counter(api.get("success"))):
        chips.append(
            f'<span class="traffic-chip acc">7d API {_number(api["success"])} / '
            f'{_number(api["requests"])}</span>'
        )
    if slot_readings:
        n = len(slot_readings)
        chips.append(
            '<span class="traffic-chip">'
            + label(f"{n} slot" if n == 1 else f"{n} slots", f"{n} 个槽位", inline=True)
            + '</span>'
        )
    return '<span class="traffic-slot-chips">' + ''.join(chips) + '</span>' if chips else ''


def controller_panel(summary, slot_readings=()):
    summary = summary if isinstance(summary, Mapping) else {}
    source = (
        '<section class="admin-block" id="private-traffic"><h2>'
        + label("Network & API traffic", "网络与 API 流量", inline=True)
        + '</h2><details class="card traffic-drawer"><summary>'
        + '<span class="traffic-drawer-title">'
        + label("View controller network & 7-day API traffic", "查看控制器网络与近 7 天 API 流量",
                inline=True)
        + '</span>' + _controller_summary_chips(summary, slot_readings)
        + '</summary><div class="traffic-shell"><div class="traffic-grid traffic-pair">'
    )
    source += network_panel(summary.get("host"), title=label(
        "Controller host (DMIT)", "控制器宿主机（DMIT）", inline=True),
        region_id="traffic-controller-host")
    source += network_panel(summary.get("service"), title=label(
        "CC Fleet service container", "CC Fleet 服务容器", inline=True), attribution="service",
        region_id="traffic-controller-service")
    source += '</div><p class="traffic-note">' + label(
        "Host and container show different network views; do not add them together.",
        "宿主机与容器是不同网络视角，请勿相加。", inline=True) + '</p>'
    source += api_panel(summary.get("api"), fleet=True, reporting=summary.get("reporting_slots"),
                        eligible=summary.get("eligible_slots"), region_id="traffic-fleet-api")
    if slot_readings:
        source += '<div class="traffic-slots"><div class="traffic-slots-head">' + label(
            "Per-slot traffic", "按槽位明细", inline=True) + '</div>'
        for slot_id, name, reading in slot_readings:
            source += ('<details class="traffic-slot"><summary><span class="traffic-slot-name">'
                       + escape(str(name)) + '</span>' + _slot_summary_chips(reading)
                       + '</summary><div class="traffic-slot-body">'
                       + slot_panel(reading, slot_id=slot_id) + '</div></details>')
        source += '</div>'
    return source + '</div></details></section>'
