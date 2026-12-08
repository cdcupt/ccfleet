"""The active provider diagram keeps accessible language-specific descriptions."""
import re
import xml.etree.ElementTree as ET

import pytest

from ccfleetd import bilingual, customer_docs
from ccfleetd.config import Config


@pytest.mark.parametrize("language", ["en", "zh"])
def test_claude_route_has_one_path_and_an_accessible_title(language):
    html = bilingual.project_html(customer_docs.how_it_works(Config()), language,
                                  "/docs/how-it-works")
    assert "devin" not in html.lower()
    svg = next(ET.fromstring(s) for s in re.findall(r"<svg\b.*?</svg>", html, re.S)
               if "provider-title" in s or "provider-zh-title" in s)
    assert svg.get("role") == "img" and (svg.get("viewBox") or svg.get("viewbox"))
    assert "Anthropic" in "".join(svg.itertext())
    assert len(svg.get("aria-labelledby").split()) == 2
    assert all(svg.find(f".//*[@id='{k}']") is not None for k in svg.get("aria-labelledby").split())
