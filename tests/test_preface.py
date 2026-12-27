"""Every example page explains the shell before it uses it."""

from pathlib import Path

import pytest

DOCS = Path(__file__).parents[1] / "docs"


@pytest.mark.parametrize("name", ["index", "everest", "journeys"])
def test_each_page_opens_with_the_preface(name):
    page = (DOCS / f"{name}.html").read_text("utf-8")
    assert page.count('<section class="pre"') == 1
    assert "PREFACE" not in page
    assert page.index('<section class="pre"') < page.index("<h1")
