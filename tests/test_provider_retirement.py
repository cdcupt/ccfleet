"""Current public surfaces have no retired provider entry points."""
from pathlib import Path

import pytest

from ccfleetd import bilingual, customer_docs, reference_docs, usersite
from ccfleetd.config import Config
from tests.test_console_slots import console as console

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("language", ["en", "zh"])
def test_published_surfaces_offer_no_retired_provider(language):
    cfg = Config(google_client_id="fixture", google_client_secret="fixture",
                 cookie_secret="fixture", public_url="https://fleet.invalid")
    for page in (customer_docs.overview, customer_docs.guide, customer_docs.how_it_works,
                 customer_docs.terms, usersite.privacy_page):
        html = bilingual.project_html(page(cfg), language)
        for needle in ("devin", "cognition", "/trial/v1", "trial-key", "data-trial-copy"):
            assert needle not in html.lower(), (page.__name__, needle)
    for name in reference_docs.PUBLIC_FILES:
        text = (ROOT / name).read_text().lower()
        assert "devin" not in name and "devin" not in text and "cognition" not in text, name


@pytest.mark.parametrize("path", [
    "/account/devin-trial", "/zh/account/devin-trial", "/en/docs/library/docs/devin.html",
    "/docs/library/docs/devin-trial-foundation.html", "/trial/v1/status",
    "/trial/v1/messages", "/trial/v1/messages/count_tokens",
    "/account/devin-trial/create", "/account/devin-trial/revoke",
])
def test_inactive_routes_are_unavailable_without_advertising_the_service(console, path):
    _, call = console
    method = "POST" if path.endswith(("/messages", "/count_tokens", "/create", "/revoke")) else "GET"
    reply = call(method, path, who=None)
    assert reply.status == 404 and "devin" not in reply.body.lower()
