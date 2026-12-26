"""The short page must match its source and what the library says."""

import runpy
from pathlib import Path

ROOT = Path(__file__).parents[1]
BUILD = runpy.run_path(str(ROOT / "examples/town/build.py"))


def test_the_page_matches_its_source():
    assert (ROOT / "docs/index.html").read_text("utf-8") == BUILD["site"]()


def test_the_story(tmp_path):
    steps = BUILD["story"](tmp_path)
    assert all(s["open"][0]["name"] == "river" for s in steps)
    assert [[f["name"] for f in s["sealed"]] for s in steps[:3]] == [[], ["field"], ["village", "field"]]
    assert steps[3]["reads"] == 3
