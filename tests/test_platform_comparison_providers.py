"""Current provider guidance preserves dated proof and anonymous comparison limits."""
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

from ccfleetd import bilingual
from tests.test_html_document_preservation import VOID, Document

ROOT = Path(__file__).resolve().parents[1]
PAGE = '/docs/library/docs/platform-comparison.html'


class Balanced(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []

    def handle_starttag(self, tag, attrs):
        if tag not in VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        assert self.stack and self.stack.pop() == tag, tag

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)


@pytest.mark.parametrize('language', ['en', 'zh'])
def test_current_comparison_is_balanced_without_the_retired_provider(language):
    source = (ROOT / 'docs/platform-comparison.html').read_text()
    rendered = bilingual.project_html(source, language, PAGE)
    page = Document(rendered)
    assert "devin" not in rendered.lower()
    assert 'Claude Code' in page.text and 'Anthropic' in page.text
    assert {'architecture', 'routing', 'verification', 'sources'} <= page.ids
    parser = Balanced()
    parser.feed(rendered)
    parser.close()
    assert not parser.stack and not page.duplicate_ids


def test_anthropic_proof_and_reference_platform_unknowns_keep_their_original_date_and_scope():
    source = (ROOT / 'docs/platform-comparison.html').read_text()
    text = Document(bilingual.project_html(source, 'en', PAGE)).text
    assert 'October 11, 2026' in text
    assert 'Anthropic · one live slot' in text
    assert 'Native Read/Write, streamed replies and token counting passed on one live account' in text
    assert 'Multi-slot behavior used controlled tests' in text
    assert 'no live second-account switch was exercised' in text
    assert 'vendor documentation checked October 11, 2026; internals were not audited' in text
    assert 'No live routing, isolation, performance or provider-acceptance test was performed' in text
    assert 'reference platform’s exact fingerprint/TLS stack and renewal algorithm remain unverified' in text
    assert 'Reference platform' in text
    assert not re.search(r'CC\s*Host|cchost[.]ai', source, re.I)
    assert '1494f6b0646188bbdab622ddd4321627df328c7c' in source
    assert 'ccfleet.io' in source and 'ccfleet.daichenlab.com' not in source
    assert 'Fleet’s outgoing Python TLS connection has not been proven equivalent' in text
    assert 'native Claude Code’s JA3 fingerprint' in text
    assert 'Devin' not in text


def test_comparison_retains_mobile_stacking_table_overflow_and_balanced_authored_html():
    source = (ROOT / 'docs/platform-comparison.html').read_text()
    parser = Balanced()
    parser.feed(source)
    parser.close()
    assert not parser.stack
    assert '@media(max-width:960px){.route{grid-template-columns:1fr}' in source
    assert '.evidence-grid{grid-template-columns:1fr}' in source
    assert '@media(max-width:640px)' in source
    assert '.two-up,.references{grid-template-columns:1fr}' in source
    assert '.table-scroll{overflow-x:auto' in source
    page = Document(source)
    assert page.tables and all(any('table-scroll' in attrs.get('class', '').split()
                                  for _, attrs in parents) for parents in page.tables)
