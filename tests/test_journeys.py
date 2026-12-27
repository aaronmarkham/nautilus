"""The committed page must match what the library says today."""

import json
import runpy
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
BUILD = runpy.run_path(str(ROOT / "examples/journeys/build.py"))
DATA = json.loads((ROOT / "docs/journeys.json").read_text("utf-8"))


def test_the_published_page_matches_its_source():
    assert (ROOT / "docs/journeys.html").read_text("utf-8") == BUILD["site"]()


def test_the_published_outcomes_match_the_library(tmp_path):
    disputed = [{k: r[k] for k in ("service", "url", "what", "said")} for r in DATA["readings"]["disputed"]]
    fresh = BUILD["decide"](disputed, tmp_path)["disputed"]
    assert json.loads(json.dumps(fresh)) == DATA["readings"]["disputed"]


def test_the_everest_story_matches_the_library(tmp_path):
    assert json.loads(json.dumps(BUILD["everest"](tmp_path))) == DATA["everest"]


def test_the_s3_story_matches_the_library(tmp_path):
    assert json.loads(json.dumps(BUILD["link"](tmp_path))) == DATA["link"]


def test_every_s3_answer_is_kept_with_its_condition():
    held = DATA["link"]["held"]
    assert [len(h["open"]) for h in held] == [1, 2, 3, 3, 3]
    assert all(f["flagged"] for f in held[2]["open"])
    assert {(f["value"], bool(f["to"]), f["flagged"]) for f in held[3]["open"]} == {
        ("7 days", True, False), ("12 hours", True, False), ("1 hour", True, False)}


def test_only_https_links_are_published():
    BUILD["check_links"](DATA)
    with pytest.raises(ValueError):
        BUILD["check_links"]({"journeys": [], "readings": {"disputed": [{"url": "javascript:alert(1)"}]}})
