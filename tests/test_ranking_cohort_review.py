"""Independent checks of common-reference and reported-model token cohorts."""

import copy
from html.parser import HTMLParser

import pytest

from ccfleet_agent import relay_metrics
from ccfleetd import usage, usersite
from ccfleetd.bilingual import project_html
from tests.test_public_usage import fleet_of, measure, reading
from tests.test_public_usage_ranking import owner_view

MODEL = "claude-opus-5-5"
MATCHED = {"input_tokens": 1243, "output_tokens": 24874,
           "cache_read_input_tokens": 4341125, "cache_creation_input_tokens": 225684}
LEGACY = 2145853715


class Table(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.words = []
        self.main_words = []
        self.detail_words = []
        self.main_attrs = []
        self.scope = None
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "tr":
            classes = attributes.get("class", "").split()
            self.scope = ("main" if "usage-ranking-row" in classes else
                          "detail" if "usage-ranking-detail" in classes else None)
        if self.scope == "main":
            self.main_attrs.append(attributes)

    def handle_endtag(self, tag):
        if tag == "tr":
            self.scope = None

    def handle_data(self, data):
        self.words.append(data)
        if self.scope == "main":
            self.main_words.append(data)
        elif self.scope == "detail":
            self.detail_words.append(data)

    @staticmethod
    def shown(parts):
        return " ".join(" ".join(parts).split())

    def main(self):
        return self.shown(self.main_words)

    def details(self):
        return self.shown(self.detail_words)


def snapshot():
    raw = reading(samples=29, model=MODEL, native=False,
                  input_tokens=MATCHED["input_tokens"], output=MATCHED["output_tokens"],
                  read_tokens=MATCHED["cache_read_input_tokens"],
                  write_tokens=MATCHED["cache_creation_input_tokens"])
    # The broad category mix is synthetic. Only its observed total and known
    # subset are reproduced; no legacy model or historical mix is inferred.
    unknown = {"input_tokens": 1000000, "output_tokens": 8000000,
               "cache_read_input_tokens": LEGACY - 9500000,
               "cache_creation_input_tokens": 500000}
    raw.update(requests=6136, success=6136, connection_errors=0)
    raw["token_usage"].update(samples=6136, eligible=6136,
                              cache_read_samples=6136, cache_creation_samples=6136,
                              **{field: MATCHED[field] + unknown[field] for field in MATCHED})
    return measure(fleet_of([relay_metrics.validate_report(raw)]))


def show(data, language="en"):
    table = Table(project_html(usersite.public_usage_panel(usage.ranking_projection(data)), language, "/"))
    assert not table.detail_words
    table.detail_words = Table(owner_view(data, language)).words
    return table


def test_latest_matched_fields_sum_and_estimate_are_exact_without_repricing_legacy_data():
    data = snapshot()
    assert data["priced_tokens"] == {**MATCHED, "total_tokens": 4592926}
    assert data["estimated_usd"] == pytest.approx(2.499097, abs=1e-12)
    assert data["tokens"]["total_tokens"] == 2150446641
    assert data["unpriced_tokens"]["total_tokens"] == LEGACY
    assert data["priced_samples"] == 29 and data["usage_samples"] == 6136
    assert data["unpriced_samples"] == 6107


@pytest.mark.parametrize("language", ["en", "zh"])
def test_main_row_contains_full_matching_reference_scope_and_details_keep_actual_model_scope(language):
    data = snapshot()
    before = copy.deepcopy(data)
    shown = show(data, language)
    assert "2.15B" in shown.main() and "$596.27" in shown.main()
    assert "4.59M" not in shown.main() and "$2.50" not in shown.main()
    assert "24.87K" not in shown.main() and "29" not in shown.main()
    assert "Output" not in shown.main() and "输出" not in shown.main()
    assert "replies in priced scope" not in shown.main() and "个回复" not in shown.main()
    for broader in ("8.02M", "6,136", "6,107", "8,024,874"):
        assert broader not in shown.main()
    exact = "2,150,446,641"
    assert any(exact in attrs.get("aria-label", "") for attrs in shown.main_attrs)
    assert "2.15B" in shown.details() and "8.02M" in shown.details()
    assert "4.59M" in shown.details() and "$2.50" in shown.details()
    assert "24.87K" in shown.details() and "29" in shown.details()
    assert data == before


def test_headers_and_scope_copy_distinguish_the_reference_and_actual_model_details():
    english = show(snapshot())
    chinese = show(snapshot(), "zh")
    assert "Tokens" in english.shown(english.words)
    assert "已计价 Token" in chinese.details()
    assert "Tokens used to calculate this ranking" in english.details()
    assert "comparison score in dollars" in english.details()
    assert "Reported-model API estimate" in english.details()
    assert "2.15B" in english.main()


@pytest.mark.parametrize("model", [None, "other", "claude-haiku-5-5"])
def test_legacy_unknown_or_unpriced_tier_uses_reference_without_inventing_actual_model_price(model):
    data = measure(fleet_of([reading(model=model, native=False)]))
    shown = show(data)
    assert "<$0.01" in shown.main()
    assert "330" in shown.main() and "Recorded tokens" not in shown.main()
    assert "Not ranked yet" not in shown.main() and "Opus 5.5 reference" in shown.shown(shown.words)
    assert "—" not in shown.main() and "330" in shown.details()
    assert data["priced_tokens"] is None and data["estimated_usd"] is None


def test_positive_samples_with_measured_zero_keep_zero_tokens_and_zero_estimate():
    data = measure(fleet_of([reading(model=MODEL, native=False, input_tokens=0, output=0,
                                    read_tokens=0, write_tokens=0)]))
    shown = show(data)
    assert "$0.00" in shown.main() and "0" in shown.main()
    assert "20" not in shown.main() and "—" not in shown.main()
    assert "20 replies" in shown.details()


@pytest.mark.parametrize("field,value", [
    ("priced_tokens", None), ("priced_tokens", {}),
    ("priced_tokens", {"total_tokens": True, "output_tokens": 24874}),
    ("priced_tokens", {"total_tokens": "4592926", "output_tokens": 24874}),
    ("estimated_usd", None), ("estimated_usd", float("nan")), ("estimated_usd", -1),
])
def test_missing_actual_model_scope_cannot_change_common_reference_or_its_matching_tokens(field, value):
    data = snapshot()
    data["entries"][0][field] = value
    main = show(data).main()
    assert "$2.50" not in main and "4.59M" not in main and "24.87K" not in main
    assert "2.15B" in main and "Recorded tokens" not in main and "$596.27" in main
    assert "8.02M" not in main and "priced tokens" not in main
    assert "Opus 5.5 reference" not in main and "Not ranked yet" not in main and "—" not in main


def test_partial_model_cache_coverage_is_not_filled_from_broader_known_cache_totals():
    raw = reading(model=MODEL, native=False)
    raw["model_usage"]["models"][0].update(cache_read_input_tokens=0,
                                            cache_creation_input_tokens=0,
                                            cache_read_samples=0, cache_creation_samples=0)
    data = measure(fleet_of([relay_metrics.validate_report(raw)]))
    assert data["priced_tokens"]["total_tokens"] == 300
    assert data["tokens"]["total_tokens"] == 330
    assert data["priced_token_state"] == data["cost_state"] == "partial"
    main = show(data).main()
    assert "330" in main and "Partial" not in main
    assert data["reference_cost_state"] == "complete"


@pytest.mark.parametrize("value", [None, True, "24874"])
def test_priced_output_is_absent_from_main_even_when_missing_in_matching_scope(value):
    data = snapshot()
    data["entries"][0]["priced_tokens"]["output_tokens"] = value
    main = show(data).main()
    assert "Output" not in main
    assert "8.02M" not in main and "24.87K" not in main and "Output 0" not in main


@pytest.mark.parametrize("value", [None, True, "29"])
def test_priceable_reply_count_is_absent_from_main_and_kept_in_details(value):
    data = snapshot()
    data["entries"][0]["priced_samples"] = value
    shown = show(data)
    main = shown.main()
    assert "replies in priced scope" not in main
    assert "6,136" not in main and "6,107" not in main and "0 replies" not in main
    assert "6,136" in shown.details() and "Reported-model price matched: —" in shown.details()
