"""The Everest page must match its source and what the library says."""

import runpy
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
BUILD = runpy.run_path(str(ROOT / "examples/everest/build.py"))
WHEN = [s[0] for s in BUILD["STEPS"]]


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    return BUILD["story"](tmp_path_factory.mktemp("everest"))


def held(runs, name, when):
    return {(f["value"], f["to"]): f["flagged"] for f in runs[name][WHEN.index(when)]["open"]}


def test_the_page_matches_its_source():
    assert (ROOT / "docs/everest.html").read_text("utf-8") == BUILD["site"]()


def test_one_measurement_does_not_dethrone_everest(runs):
    assert held(runs, "votes-labels", "1987-03")[("Everest", "")] is True   # kept, flagged
    assert ("Everest", "") not in held(runs, "newest-labels", "1987-03")
    assert held(runs, "votes-labels", "1987-08")[("Everest", "")] is False


def test_labels_are_what_let_both_heights_be_right(runs):
    assert held(runs, "votes-labels", "2010-04") == {
        ("Everest", ""): False, ("8848", "snow"): False, ("8844", "rock"): False}
    bare = held(runs, "votes-bare", "2010-04")
    assert {v for (v, _), flagged in bare.items() if flagged} == {"8848", "8850", "8851", "8844"}


def test_only_votes_that_count_are_shown_as_votes(runs):
    votes = lambda name, when: {f["value"]: f["votes"] for f in runs[name][WHEN.index(when)]["open"]}
    assert votes("votes-labels", "1955") == {"8840": 0, "8848": 1, "Everest": 1}  # India moved its vote
    assert votes("votes-labels", "2005")["8848"] == 1                # China's. India's is from 1955
    assert votes("votes-labels", "2010-04") == {"8848": 3, "8844": 2, "Everest": 2}  # India still agrees
    assert votes("votes-bare", "2010-04")["8848"] == 0               # two answers at once back neither
    for name in ("votes-labels", "votes-bare"):
        for step in runs[name]:
            assert all(f["votes"] < 2 for f in step["open"] if f["flagged"])


def test_kangchenjunga_was_never_the_tallest(runs):
    for steps in runs.values():
        assert [s["value"] for s in steps[-1]["struck"]] == ["Kangchenjunga"]
        assert "Kangchenjunga" not in [f["value"] for f in steps[-1]["sealed"]]


def test_all_four_histories_end_in_agreement(runs):
    for name in runs:
        now = held(runs, name, "2020-12")
        assert not any(now.values()) and {"Everest", "8849"} <= {v for v, _ in now}
