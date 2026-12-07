"""Public ranking is a masked numeric DTO, never a private account page."""
import re
from copy import deepcopy

import pytest

from ccfleet_agent.model_usage import LABELS, MODEL_KEYS, MODELS_URL, PRICING_URL
from ccfleetd import bilingual, customer_docs, usage, usersite
from ccfleetd.config import Config
from tests.test_customer_docs import ADMIN, _serve
from tests.test_html_document_preservation import Document


def reference(entry):
    tokens = entry["tokens"]
    entry.update(reference_tokens=deepcopy(tokens), reference_model="claude-opus-5-5",
                 reference_cost_state=entry["token_state"],
                 reference_estimated_usd=(tokens["input_tokens"] * 4
                     + tokens["output_tokens"] * 20 + tokens["cache_read_input_tokens"] * .2
                     + tokens["cache_creation_input_tokens"] * 5) / 1_000_000)
    return entry


def ranking():
    tokens = {"input_tokens": 1000, "output_tokens": 200,
              "cache_read_input_tokens": 30, "cache_creation_input_tokens": 4,
              "total_tokens": 1234}
    models = [{"model": key, "label": LABELS[key], "samples": 2,
               "cache_read_samples": 1, "cache_creation_samples": 2,
               "tokens": tokens, "token_state": "partial",
               "estimated_usd": 0.5, "cost_state": "partial"}
              for key in ("claude-fable-5-1", "claude-mythos-5-1")]
    entry = {"rank": 1, "masked_handle": "a***e", "tokens": tokens,
             "priced_tokens": tokens, "priced_token_state": "partial",
             "unpriced_tokens": dict.fromkeys(tokens, 0), "unpriced_token_state": "partial",
             "token_state": "partial", "estimated_usd": 1.0, "cost_state": "partial",
             "usage_samples": 4, "usage_eligible_messages": 5, "priced_samples": 4,
             "models": models}
    unknown = {**entry, "rank": None, "masked_handle": None, "estimated_usd": None,
               "cost_state": "unknown", "priced_samples": 0, "models": [],
               "priced_tokens": None, "priced_token_state": "unknown",
               "unpriced_tokens": tokens, "unpriced_token_state": "partial"}
    unknown["rank"] = 1
    return {"state": "partial", "entries": [reference(entry), reference(unknown)], "usage_samples": 8,
            "usage_eligible_messages": 10, "priced_samples": 4, "omitted_entries": 0,
            "pricing": {"date": "2026-10-14", "url": PRICING_URL,
                        "models_url": MODELS_URL},
            "reference_pricing": {"date": "2026-10-20", "url": PRICING_URL,
                                  "models_url": MODELS_URL}}


def shown(report, language="en"):
    if isinstance(report, dict) and report.get("state") in ("ready", "partial"):
        report = usage.ranking_projection(report)
    source = customer_docs.overview(Config(), ranking=report)
    return bilingual.project_html(source, language, "/")


def owner_view(report, language="en"):
    private = {"entry": report["entries"][0], "window_start_day": report.get("window_start_day"),
               "reference_pricing": report.get("reference_pricing")}
    return bilingual.project_html(usersite._owner_usage_panel(private), language, "/account/usage")


def test_public_ranking_is_compact_and_only_the_private_view_shows_details():
    page = shown(ranking())
    text = Document(page).text
    assert "Measured usage ranking" in text
    assert "a***e" in text and "User" in text
    assert "1.23K" in text and "$1.00" not in text and "Partial" in text
    assert "Claude Fable 5.1" not in text and "Method, coverage" not in text
    assert 'href="/account/usage#measured-usage"' in page
    assert page.index('id="usage-ranking"') < page.index("Read next")
    assert page.count('<script') == 2 and '<script src=' not in page
    page = owner_view(ranking())
    text = Document(page).text
    assert "$1.00" in text
    assert 'title="1,234 tokens"' in page
    assert "for 1.23K priced tokens" in text
    assert "Claude Fable 5.1" in text and "Claude Mythos 5.1" in text
    assert "Input 1K" in text and "Output 200" in text
    assert "Cache read 30" in text and "Cache write 4" in text
    assert "Reported-model price matched: 4 of 4" in text
    assert "Cache field coverage: read 1/2 · write 2/2" in text
    assert "No measurement means no numeric rank" in text
    assert "not a Claude subscription bill" in text
    assert "Haiku 5.5 has no reported-model estimate" in text
    assert "cache write $5 (5 minutes)" in text
    assert "not anonymity" in text
    assert f'href="{PRICING_URL}"' in page and f'href="{MODELS_URL}"' in page
    assert '<details class="usage-method">' in page
    assert "a***e" not in text


def test_unknown_api_value_is_not_zero_but_measured_zero_is_a_number():
    report = ranking()
    report["entries"] = [report["entries"][1]]
    assert "$0.00" not in owner_view(report)
    assert "1.23K" in Document(owner_view(report)).text
    report["entries"][0].update(cost_state="partial", estimated_usd=0,
                                priced_tokens=dict.fromkeys(report["entries"][0]["tokens"], 0))
    assert "$0.00" in owner_view(report)
    report["entries"][0].update(estimated_usd=0.0001)
    assert "&lt;$0.01" in owner_view(report)


def test_renderer_has_no_identity_or_raw_report_fallback_and_only_exact_pricing_links():
    report = ranking()
    entry = report["entries"][0]
    entry.update(masked_handle='<script>PRIVATE_HANDLE</script>', handle='PRIVATE_HANDLE',
                 email='PRIVATE_EMAIL@example.com', id='PRIVATE_ACCOUNT',
                 hostname='PRIVATE_HOST', prompt='PRIVATE_PROMPT', last_request_at=1792000123)
    entry["models"][0].update(label='PRIVATE_MODEL_LABEL', raw_model='PRIVATE_MODEL')
    report["pricing"].update(url=PRICING_URL + '?email=PRIVATE_EMAIL',
                             models_url='https://platform.claude.com/PRIVATE_ACCOUNT')
    report["reference_pricing"] = report["pricing"]
    before = deepcopy(report)
    page = owner_view(report)
    assert 'PRIVATE_' not in page and '1792000123' not in page
    assert 'Claude Fable 5.1' in page and 'PRIVATE_' not in shown(report)
    assert '?email=' not in page and f'href="{PRICING_URL}"' not in page
    assert report == before


@pytest.mark.parametrize("value", [None, float("nan"), float("inf"), -1, True, "1.0"])
def test_bad_estimates_stay_unknown_without_hiding_known_tokens(value):
    report = ranking()
    report["entries"] = [report["entries"][1]]
    report["entries"][0].update(cost_state="complete", estimated_usd=value)
    page = owner_view(report)
    assert "$0.00" not in page and "$1.00" not in page
    assert "1.23K" in Document(page).text


@pytest.mark.parametrize("report", [None, {}, {"state": "no_data"},
                                    {"state": [], "entries": [{"masked_handle": "PRIVATE"}]}])
def test_no_data_or_bad_dto_is_nonfatal_and_does_not_invent_zero_usage(report):
    text = Document(shown(report)).text
    assert "No measured usage recorded" in text
    assert "PRIVATE" not in text
    assert "$0.00" not in text


def test_renderer_bounds_rows_and_expanded_model_rows():
    report = ranking()
    report["entries"][0]["models"] *= 20
    report["entries"] = [report["entries"][0]] * 100
    report["omitted_entries"] = 50
    page = shown(report)
    assert page.count('scope="row"') == 50
    assert 'class="usage-model-name"' not in page
    assert owner_view(report).count('<span class="usage-model-name">Claude ') == len(MODEL_KEYS)
    assert "+50 more accounts omitted" in Document(page).text


def test_chinese_is_complete_and_the_homepage_has_separate_language_views():
    english, chinese = shown(ranking()), shown(ranking(), "zh")
    assert 'class="copy-zh"' not in english and "观测用量排行" not in english
    assert 'class="copy-en"' not in chinese and "Measured usage ranking" not in chinese
    assert "观测用量排行" in chinese and "上报模型计价已匹配" not in chinese
    text = Document(owner_view(ranking(), "zh")).text
    for phrase in ("模型明细", "已计价 Token", "API 估值", "部分覆盖",
                   "上报模型计价已匹配", "缓存字段覆盖：读取 1／2 · 写入 2／2", "这不等于匿名",
                   "不是 Claude 订阅账单", "提示长度计价档位"):
        assert phrase in text
    assert 'data-language-link="both"' not in english + chinese


@pytest.mark.parametrize("value,expected", [
    (0, "0"), (999, "999"), (1000, "1K"), (1005, "1.01K"),
    (999994, "999.99K"), (999995, "1M"), (1_200_803, "1.2M"),
    (999_994_999, "999.99M"), (999_995_000, "1B"), (2_147_054_518, "2.15B"),
])
def test_compact_token_units_round_up_at_boundaries_and_keep_exact_accessible_counts(value, expected):
    source = usersite._public_usage_token(value)
    assert Document(source).text == expected
    assert f'title="{value:,} tokens"' in source
    assert f'aria-label="{value:,} tokens"' in source
    chinese = bilingual.project_html(source, "zh", "/")
    assert f'title="{value:,} Token"' in chinese
    assert f'aria-label="{value:,} Token"' in chinese


@pytest.mark.parametrize("value", [None, True, "1000", -1, float("nan"), float("inf")])
def test_invalid_token_counts_stay_unknown_and_never_enter_tooltips(value):
    source = usersite._public_usage_token(value)
    assert Document(bilingual.project_html(source, "en", "/")).text == "—"
    assert 'title=' not in source and 'aria-label=' not in source


def test_common_reference_and_actual_model_estimate_keep_distinct_matching_scopes():
    observed = {"input_tokens": 3_912_469, "output_tokens": 8_721_456,
                "cache_read_input_tokens": 2_062_021_318,
                "cache_creation_input_tokens": 72_399_275, "total_tokens": 2_147_054_518}
    priced = {"input_tokens": 1207, "output_tokens": 5025,
              "cache_read_input_tokens": 1_054_178, "cache_creation_input_tokens": 140_393,
              "total_tokens": 1_200_803}
    entry = {"rank": 1, "masked_handle": "e***k", "tokens": observed,
             "token_state": "complete", "priced_tokens": priced, "priced_token_state": "complete",
             "unpriced_tokens": {key: observed[key] - priced[key] for key in observed},
             "unpriced_token_state": "complete", "estimated_usd": 1.0181286,
             "cost_state": "partial", "usage_samples": 6118, "usage_eligible_messages": 6118,
             "priced_samples": 11, "models": []}
    reference(entry)
    source = shown({**ranking(), "entries": [entry]})
    cell = re.search(r'<td class="num usage-estimate">(.*?)</td>', source, flags=re.S)[1]
    assert "$1.02" not in cell and "Opus 5.5 reference" in Document(source).text
    assert "8.72M" not in source and "priced tokens" not in source
    private = owner_view({**ranking(), "entries": [entry]})
    visible = Document(private).text
    assert "2.15B" in visible and "Without matched model price 2.15B" in visible and "Output 8.72M" in visible
    assert "$1.02" in visible and "for 1.2M priced tokens" in visible
    main = re.search(r'<tr class="usage-ranking-row">(.*?)</tr>', source, flags=re.S)[1]
    assert "2.15B" in main and "Output" not in Document(main).text
    assert "replies in priced scope" not in Document(main).text
    assert "1.2M" not in main and "8.72M" not in main and "Unpriced" not in main
    assert "Reported-model price matched: 11 of 6,118" in visible
    assert 'title="2,145,853,715 tokens"' in private
    assert "Reported-model API estimate" in visible


def test_exact_user_model_counters_and_cost_share_the_primary_29_reply_cohort():
    priced = {"input_tokens": 1243, "output_tokens": 24874,
              "cache_read_input_tokens": 4341125, "cache_creation_input_tokens": 225684}
    priced["total_tokens"] = sum(priced.values())
    assert priced["total_tokens"] == 4_592_926
    unpriced = {"input_tokens": 3_911_262, "output_tokens": 8_716_431,
                "cache_read_input_tokens": 2_060_967_140,
                "cache_creation_input_tokens": 72_258_882, "total_tokens": 2_145_853_715}
    observed = {key: priced[key] + unpriced[key] for key in priced}
    assert observed["total_tokens"] == 2_150_446_641
    model = {"model": "claude-opus-5-5", "tokens": priced, "samples": 29,
             "cache_read_samples": 29, "cache_creation_samples": 29,
             "estimated_usd": 2.499097, "cost_state": "complete"}
    entry = {"rank": 1, "masked_handle": "e***k", "tokens": observed,
             "token_state": "complete", "priced_tokens": priced, "priced_token_state": "complete",
             "unpriced_tokens": unpriced, "unpriced_token_state": "complete",
             "estimated_usd": 2.499097, "cost_state": "partial", "models": [model],
             "priced_samples": 29, "usage_samples": 6136, "usage_eligible_messages": 6136}
    reference(entry)
    for language in ("en", "zh"):
        source = shown({**ranking(), "entries": [entry]}, language)
        main = re.search(r'<tr class="usage-ranking-row">(.*?)</tr>', source, flags=re.S)[1]
        assert 'class="usage-ranking-detail"' not in source
        details = owner_view({**ranking(), "entries": [entry]}, language)
        text = Document(main).text
        assert "2.15B" in text and "$2.50" not in text
        assert "4.59M" in Document(details).text and "$2.50" in Document(details).text
        assert "24.87K" not in text
        assert "Output" not in text and "replies in priced scope" not in text
        assert "输出" not in text and "个回复" not in text
        assert "24.87K" in Document(details).text
        replies = "29 replies" if language == "en" else "29 个回复"
        assert replies in Document(details).text
        assert "2.15B" in main and "2,150,446,641" in main and "2,145,853,715" not in main
        assert "2.15B" in Document(details).text
        for field in ("input_tokens", "output_tokens", "cache_read_input_tokens",
                      "cache_creation_input_tokens"):
            assert f'title="{priced[field]:,}' in details
        assert 'title="2,150,446,641' in main
        assert 'title="2,150,446,641' in details and 'title="2,145,853,715' in details


def test_unpriced_user_shows_recorded_usage_and_status_instead_of_an_empty_row():
    report = ranking()
    report["entries"] = [report["entries"][1]]
    main = re.search(r'<tr class="usage-ranking-row">(.*?)</tr>', shown(report), flags=re.S)[1]
    assert "1.23K" in main and "$0.00" not in main
    assert "Output" not in Document(main).text
    assert "Not ranked yet" not in Document(main).text
    assert "Recorded tokens" not in Document(main).text
    assert "Opus 5.5 reference" in Document(shown(report)).text
    assert "Member ••01" in Document(main).text
    assert "—" not in Document(main).text


def test_matching_reference_scope_is_required_to_publish_any_main_estimate():
    report = ranking()
    report["entries"] = [report["entries"][0]]
    for scope in (None, {}, {"total_tokens": True}, {"total_tokens": -1}, {"total_tokens": "1234"}):
        report["entries"][0]["reference_tokens"] = scope
        cell = re.search(r'<td class="num usage-estimate">(.*?)</td>', shown(report), flags=re.S)[1]
        assert "$1.00" not in cell and "Reference unavailable" in Document(cell).text
        assert "priced tokens" not in Document(cell).text


def test_live_shaped_legacy_user_is_visible_with_masked_member_code_in_both_languages():
    report = ranking()
    entry = report["entries"][1]
    entry.update(member_code="28456317", usage_samples=27, usage_eligible_messages=27)
    entry["tokens"] = {"input_tokens": 1000, "output_tokens": 200,
                       "cache_creation_input_tokens": 4,
                       "cache_read_input_tokens": 10_947_596, "total_tokens": 10_948_800}
    entry["unpriced_tokens"] = entry["tokens"]
    reference(entry)
    for language in ("en", "zh"):
        main = re.findall(r'<tr class="usage-ranking-row">(.*?)</tr>',
                          shown(report, language), flags=re.S)[1]
        text = Document(main).text
        assert "••28456317" in text and "10.95M" in text and "$2.20" in text
        suffix = "tokens" if language == "en" else "Token"
        assert f'title="10,948,800 {suffix}"' in main
        assert "—" not in text and "$0.00" not in text


@pytest.mark.parametrize("code", [None, True, 12345678, "<script>PRIVATE</script>",
                                "PRIVATE@example.com", "12345678\n", "１２３４５６７８"])
def test_untrusted_member_codes_never_become_public_identity(code):
    report = ranking()
    report["entries"][1].update(member_code=code)
    main = re.findall(r'<tr class="usage-ranking-row">(.*?)</tr>', shown(report), flags=re.S)[1]
    assert "Member ••02" in Document(main).text and "PRIVATE" not in main


def test_missing_token_measurement_stays_unavailable_and_does_not_invent_zero():
    report = ranking()
    entry = report["entries"][1]
    entry["tokens"] = None
    main = re.findall(r'<tr class="usage-ranking-row">(.*?)</tr>', shown(report), flags=re.S)[1]
    assert "Usage unavailable" in Document(main).text and "—" not in Document(main).text
    assert "No measurement yet" in Document(main).text and "Recorded · unpriced" not in main
    assert "Recorded usage is shown" not in main
    assert 'title="0 tokens"' not in main and "$0.00" not in main


def test_http_home_aliases_alone_receive_ranking_and_non_home_pages_do_not(monkeypatch):
    calls = []
    monkeypatch.setattr(usage, 'public_summary', lambda *args: calls.append(args) or ranking())
    get, stop = _serve(admin_host=ADMIN)
    try:
        for path in ('/', '/en/', '/zh/', '/docs'):
            status, page = get(path)
            assert status == 200 and 'id="usage-ranking"' in page
            assert ('观测用量排行' if path == '/zh/' else 'Measured usage ranking') in page
        assert len(calls) == 4
        for path in ('/docs/guide', '/docs/how-it-works', '/docs/terms', '/privacy', '/account', '/status'):
            status, page = get(path)
            assert status == 200 and 'id="usage-ranking"' not in page
        assert len(calls) == 4
        status, page = get('/', host=ADMIN)
        assert status == 303 and 'id="usage-ranking"' not in page
        assert len(calls) == 4
    finally:
        stop()


def test_http_no_data_homepage_is_public_and_nonfatal(monkeypatch):
    monkeypatch.setattr(usage, 'public_summary', lambda *_: {'state': 'no_data'})
    get, stop = _serve()
    try:
        for path in ('/', '/en/', '/zh/', '/docs'):
            status, page = get(path)
            assert status == 200 and 'id="usage-ranking"' in page
            assert '$0.00' not in page
    finally:
        stop()


@pytest.mark.parametrize("language,rate_heading,breakdown_heading", [
    ("en", "How the Opus 5.5 reference charges", "Opus 5.5 reference breakdown (tokens × rate)"),
    ("zh", "Opus 5.5 参考计价方式", "Opus 5.5 参考计费明细（Token × 单价）"),
])
def test_usage_ranking_shows_charging_rates_per_category_usd_and_model_schedule(
        language, rate_heading, breakdown_heading):
    tokens = {"input_tokens": 11_670_860, "output_tokens": 21_973_611,
              "cache_read_input_tokens": 11_873_732_088,
              "cache_creation_input_tokens": 477_990_877, "total_tokens": 12_385_367_436}
    model = {"model": "claude-opus-5-5", "label": LABELS["claude-opus-5-5"], "samples": 36_192,
             "cache_read_samples": 36_192, "cache_creation_samples": 36_192,
             "tokens": tokens, "token_state": "complete",
             "estimated_usd": 5250.86, "cost_state": "complete"}
    entry = {"rank": 1, "masked_email": "wa•••36", "masked_handle": None, "tokens": tokens,
             "priced_tokens": tokens, "priced_token_state": "complete",
             "unpriced_tokens": dict.fromkeys(tokens, 0), "unpriced_token_state": "complete",
             "token_state": "complete", "estimated_usd": 5250.86, "cost_state": "complete",
             "usage_samples": 36_192, "usage_eligible_messages": 36_192,
             "priced_samples": 36_192, "models": [model]}
    reference(entry)
    report = {**ranking(), "entries": [entry]}
    page = owner_view(report, language)
    text = Document(page).text
    assert rate_heading in text
    assert breakdown_heading in text
    assert "$46.68" in text and "$439.47" in text
    assert "$2,389.95" in text and "$2,374.75" in text
    assert "95.9%" in text and "$0.42" in text
    assert 'class="usage-rate-table"' in page
    assert "&amp;amp;" not in page and "&amp;times;" not in page
    assert page.count('scope="row"') == 0


def test_daily_trends_are_localized_bounded_and_break_at_missing_days():
    report = ranking()
    report["window_start_day"] = "2026-12-29"
    row = report["entries"][0]
    zero = {"total_tokens": 0, "reference_estimated_usd": 0}
    last = {"total_tokens": 1234, "reference_estimated_usd": row["reference_estimated_usd"]}
    row["daily"] = [None, zero, zero, None, None, None, last]
    before = deepcopy(report)
    en, zh = owner_view(report), owner_view(report, "zh")
    assert report == before
    assert "Daily usage · UTC" in en and "每日用量 · UTC" not in en
    assert "每日用量 · UTC" in zh and "Daily usage · UTC" not in zh
    assert en.count('class="usage-trend"') == 1 and 'class="usage-trend"' in zh
    chart = en.split('class="usage-trend"', 1)[1].split('class="usage-trend-note"', 1)[0]
    assert chart.count('<time datetime=') == 7
    assert 'datetime="2026-12-29"' in chart and 'datetime="2027-01-04"' in chart
    assert chart.count('<line x1=') == 2  # One adjacent pair per series, no inferred segments.
    assert chart.count('<circle ') == 3 and "Gaps mean no reading" in en
    assert '$0.00' in chart and '&lt;$0.01' in chart and 'title="1,234 tokens"' in chart
    assert "Weekly totals include usage" not in en
    row["daily"][-1] = None
    assert "Weekly totals include usage" in owner_view(report)
    assert "周总量包含缺少每日明细的用量" in owner_view(report, "zh")


@pytest.mark.parametrize("sample", [None, "PRIVATE", {}, {"total_tokens": True, "reference_estimated_usd": 0},
    {"total_tokens": 1234, "reference_estimated_usd": float("nan")},
    {"total_tokens": 1234, "reference_estimated_usd": 0},
    {"total_tokens": 1235, "reference_estimated_usd": 0},
    {"total_tokens": 1, "reference_estimated_usd": 100}])
def test_invalid_daily_data_never_breaks_or_leaks_into_the_ranking(sample):
    report = ranking()
    report["window_start_day"] = "2026-12-01"
    report["entries"][0]["daily"] = [None] * 6 + [sample]
    en = owner_view(report)
    assert 'class="usage-trend"' not in en and "PRIVATE" not in en
    assert "1.23K" in en and "a***e" not in en


@pytest.mark.parametrize("start", ["<PRIVATE/>", "2026-02-29", "9999-12-31", None])
def test_invalid_daily_window_stays_hidden(start):
    report = ranking()
    report["window_start_day"] = start
    report["entries"][0]["daily"] = [{"total_tokens": 0, "reference_estimated_usd": 0}] * 7
    assert 'class="usage-trend"' not in owner_view(report)
