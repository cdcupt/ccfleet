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
    assert html.count('class="code-box" data-code-box') == 3
    assert html.count('data-copy-code hidden>') == 3
    assert '<pre class="token"><code>ccf_pair_test_token</code></pre>' in html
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
