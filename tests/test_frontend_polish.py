"""Regression checks for platform-wide UI polish, selection contrast, and responsive CSS."""

from __future__ import annotations

import re
from pathlib import Path

from ccfleetd import offer_ui, render, slot_inventory_ui, statuspage, trial_routes, usersite

ROOT = Path(__file__).resolve().parents[1]


def test_selection_uses_high_contrast_tokens_across_app_and_docs():
    assert "--sel-bg:#b54e2c;--sel-ink:#faf9f5" in render.CSS
    assert "--sel-bg:#e38b6d;--sel-ink:#141413" in render.CSS
    assert "::selection{background:var(--sel-bg);color:var(--sel-ink)}" in render.CSS
    assert "::selection{background:var(--acc-soft)" not in render.CSS

    docs = [ROOT / "README.html", ROOT / "gateway/README.html", *sorted((ROOT / "docs").glob("*.html"))]
    assert len(docs) >= 15
    for path in docs:
        source = path.read_text(encoding="utf-8")
        assert "::selection{background:var(--sel-bg);color:var(--sel-ink)}" in source, path
        assert "--sel-bg:#b54e2c;--sel-ink:#faf9f5" in source, path
        assert "--sel-bg:#e38b6d;--sel-ink:#141413" in source, path


def test_offer_policy_summary_keeps_horizontal_padding_without_usersite_override():
    assert ".site .offer-policy>summary" not in usersite.USER_CSS
    assert re.search(r"\.offer-policy>summary\{[^}]*padding:16px 20px", offer_ui.CSS)
    assert re.search(r"\.offer-examples\{[^}]*align-items:start", offer_ui.CSS)
    assert re.search(r"\.offer-breakdown dl\{[^}]*gap:7px 0", offer_ui.CSS)


def test_cli_pairing_page_provides_copy_boxes_and_csp_script():
    html = usersite.cli_pairing_page({"id": "slot-1", "name": "mac-admin"}, "ccf_pair_test_token")
    assert html.count('class="code-box" data-code-box') == 2
    assert html.count('data-copy-code hidden>') == 2
    assert '<pre class="token">ccf_pair_test_token</pre>' in html
    assert trial_routes.GUIDE_COPY_JS in html


def test_usage_ranking_tbody_th_clears_inset_stripe_and_admin_dark_mode_uses_tokens():
    assert ".usage-ranking .usage-table tbody th {" in usersite.USAGE_CSS
    assert "background: transparent;" in usersite.USAGE_CSS
    assert "--slot-assigned: #1d4ed8;" not in usersite.ADMIN_USAGE_CSS
    for legacy_hex in ("#fff", "#f8fafc", "#0f172a", "#e5e7eb"):
        assert legacy_hex not in slot_inventory_ui.CSS


def test_details_content_open_avoids_clipping_and_status_health_cards_align():
    assert ".page details[open]::details-content{block-size:auto;opacity:1;overflow:visible}" in render.CSS
    assert ".st-health-item{min-width:0;display:flex;flex-direction:column" in statuspage.STATUS_CSS
    index_html = (ROOT / "docs/index.html").read_text(encoding="utf-8")
    assert 'class="catalog catalog-featured"' in index_html
    assert ".catalog-featured>a:first-child{grid-column:1/-1" in index_html


def test_admin_console_embeds_health_css_hides_retired_offers_and_private_legacy_cards(store, cfg):
    from ccfleetd import offers, status

    now = 1_800_000_000.0
    store.add_account("admin", "sub-admin", "admin@example.test", role="admin", now=now - 1000)
    store.register_private_owner_node(
        "mac-admin", "admin", "nativeuser", monthly_cost_usd_cents=10000, now=now - 1000
    )
    store.add_node("legacy-offer", "op", region="us-isp", now=now - 1000)
    store.set_node_offer(
        "legacy-offer",
        host_brand="LegacyHost",
        ip_brand="",
        ip_type="unknown",
        hosting=offers.Cost("5.00", "USD", "month"),
        ip=None,
    )
    store.set_enabled("legacy-offer", False)
    rows = render.build_rows(
        store.list_nodes(), store.latest_heartbeats(), [], now, slots=store.list_slots()
    )
    html = render.render_dashboard(rows, [], now, cfg, csrf="csrf-token")
    assert status.LINE_CSS in html
    assert 'class="console-nav"' in html
    assert 'href="/admin/usage"' in html
    assert "legacy-offer" not in html
    assert 'id="sign-in"' not in html and 'id="device-tokens"' not in html


def test_usage_trend_renders_smooth_curve_bars_and_preserves_gaps():
    from ccfleetd import bilingual, usage_trend

    points = [
        ("2026-12-05", None, None),
        ("2026-12-06", 100_000, 1.25),
        ("2026-12-07", 450_000, 5.50),
        ("2026-12-08", 250_000, 3.10),
        ("2026-12-09", None, None),
        ("2026-12-10", 600_000, 7.80),
        ("2026-12-11", 300_000, 4.00),
    ]
    html = usage_trend.render(points, bilingual.label, usersite._public_usage_token)
    assert 'class="usage-trend"' in html
    assert "<path d=" in html and "C" in html
    assert 'class="usage-trend-gap"' in html
    assert "Gaps mean no reading." in html
    assert "Today" in html


def test_admin_usage_panel_provides_per_account_selector_without_fleet_aggregate():
    daily = [
        None,
        None,
        {"total_tokens": 1000, "reference_estimated_usd": 0.004},
        {"total_tokens": 2000, "reference_estimated_usd": 0.008},
        {"total_tokens": 1500, "reference_estimated_usd": 0.006},
        {"total_tokens": 3000, "reference_estimated_usd": 0.012},
        {"total_tokens": 500, "reference_estimated_usd": 0.002},
    ]

    def make_entry(mult: int):
        tokens = {
            "input_tokens": 8000 * mult,
            "output_tokens": 0,
            "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0,
            "total_tokens": 8000 * mult,
        }
        scaled = [
            None
            if p is None
            else {
                "total_tokens": p["total_tokens"] * mult,
                "reference_estimated_usd": p["reference_estimated_usd"] * mult,
            }
            for p in daily
        ]
        return {
            "usage_samples": 10,
            "usage_eligible_messages": 10,
            "model_samples": 0,
            "model_eligible_messages": 10,
            "priced_samples": 0,
            "unpriced_samples": 10,
            "cache_read_samples": 10,
            "cache_creation_samples": 10,
            "identified_model_samples": 0,
            "unknown_model_samples": 0,
            "unrecorded_model_samples": 10,
            "model_state": "unknown",
            "tokens": tokens,
            "token_state": "complete",
            "priced_tokens": None,
            "priced_token_state": "unknown",
            "unpriced_tokens": tokens,
            "unpriced_token_state": "complete",
            "reference_tokens": dict(tokens),
            "reference_estimated_usd": 0.032 * mult,
            "reference_cost_state": "complete",
            "reference_model": "claude-opus-5-5",
            "estimated_usd": None,
            "cost_state": "unknown",
            "models": [],
            "daily": scaled,
        }

    report = {
        "window_start_day": "2026-12-05",
        "accounts": [
            {"name": "alice@example.test", "entry": make_entry(2)},
            {"name": "bob@example.test", "entry": make_entry(1)},
            {"name": "idle@example.test", "entry": None},
        ],
    }
    html = usersite.admin_usage_panel(report)
    assert 'class="admin-acct-tabs"' in html
    assert html.count('class="admin-acct-radio"') == 3
    assert 'id="admin-usage-acct-0" checked' in html
    assert html.count('class="admin-measured-row"') == 3
    assert html.count('class="usage-trend"') == 2
    assert "usage-trend-fleet" not in html
    assert "Fleet daily usage" not in html


def test_status_page_has_platform_wide_diagnosis_and_resource_progress_bars(store, cfg):
    now = 1_800_000_000.0
    machine_report = {
        "state": "ready",
        "observed_at": now - 10,
        "host": {
            "cpu_pct": 14.0,
            "memory_pct": 42.0,
            "memory_used_bytes": 1_700_000_000,
            "memory_total_bytes": 4_000_000_000,
            "io_wait_pct": 0.3,
            "steal_pct": 0.1,
            "logical_cpus": 2,
            "load_1m": 0.2,
        },
        "service": {
            "cpu_budget_pct": 7.5,
            "cpu_quota_cores": 2.0,
            "memory_pct": 24.0,
            "memory_used_bytes": 480_000_000,
            "memory_limit_bytes": 2_000_000_000,
        },
        "storage": {
            "used_pct": 45.0,
            "used_bytes": 18_000_000_000,
            "total_bytes": 40_000_000_000,
            "available_bytes": 22_000_000_000,
        },
    }
    html = statuspage.page(store, cfg, None, now, machine_report=machine_report)
    assert 'class="st-health-item st-health-platform"' in html
    assert html.count('class="st-res-bar"') == 5
    assert html.index('class="card st-list"') < html.index('id="health-checks"')
