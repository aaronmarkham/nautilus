"""Regressions from the review of resistance, tombstones and corrections."""

import runpy
from pathlib import Path

from hypothesis import given, settings, strategies as st

from nautilus_memory import Attribute, Claim, Kind, Nautilus, Schema, instant, reconcile

S = Schema({"has": Attribute("many"), "people": Attribute("one")})


def c(value, at, who, key="has", seen=None, **kw):
    if kw.get("ended") or kw.get("never"):
        kw.setdefault("source", f"{who}'s notes")  # each denial brings its own evidence
    return Claim("Harrow", key, value, at, who, observed_at=seen or at, **kw)


def day(n):
    return f"2026-01-{n:02d}"


def several(n, who, *args, **kw):
    return [c(args[0], args[1], f"{who} {i}", **kw) for i in range(n)]


def held(claims, schema=S):
    return sorted(f.value for f in reconcile(claims, schema).facts if f.end is None)


def test_one_restatement_does_not_wipe_the_votes_against_it():
    story = [*several(10, "local", "river", day(1)), *several(5, "early", "river", day(10), ended=True),
             c("river", day(11), "local 0"), *several(5, "late", "river", day(12), ended=True)]
    fact, = reconcile(story, S).facts
    assert fact.end == day(12) and len(fact.closed_by_whom) == 10


def test_one_restatement_does_not_wipe_a_rival_value_either():
    story = [*several(10, "local", "200", day(1), key="people"), *several(5, "early", "900", day(10), key="people"),
             c("200", day(11), "local 0", key="people"), *several(5, "late", "900", day(12), key="people")]
    assert held(story) == ["900"]


def test_votes_kept_after_a_restatement_still_go_stale():
    story = [*several(3, "local", "river", day(1)), c("river", day(10), "early", ended=True),
             c("river", day(11), "local 0"), c("river", "2026-09-01", "late", ended=True)]
    assert held(story) == ["river"]


def test_dating_a_claim_ahead_does_not_make_backers_stale():
    ahead = several(2, "schemer", "river", "2026-06-01", seen=day(2), ended=True)
    assert held(several(50, "local", "river", day(1)) + ahead) == ["river"]
    # Old news arriving late is still judged by when it happened.
    late = several(2, "archivist", "river", "2026-06-01", seen="2027-01-01", ended=True)
    assert held(several(50, "local", "river", day(1)) + late) == []


def never(n, seen, who="doubter", start=0):
    return [c("river", day(1), f"{who} {i}", seen=seen, never=True) for i in range(start, start + n)]


def test_saying_it_ended_still_vouches_that_it_was_there():
    ended = [c("river", day(5), f"local {i}", ended=True) for i in range(3)]
    story = several(8, "local", "river", day(1)) + ended
    assert not reconcile(story + never(4, day(9)), S).struck  # still 8 who say it existed
    assert reconcile(story + never(5, day(9)), S).struck


def test_people_who_recant_later_count_from_when_they_recant():
    story = [*several(10, "local", "river", day(1)), *never(3, day(10)), c("river", day(1), "fresh eyes", seen=day(20)),
             *never(5, day(28), "local")]
    gone, = reconcile(story, S).struck
    assert gone.struck_at == day(28)


def test_a_store_keeps_fresh_evidence_that_follows_a_correction(tmp_path):
    shell = Nautilus(tmp_path, S)
    first = [c("river", day(1), w) for w in ("bo", "cy")]
    again = [c("river", day(1), w, seen="2026-03-01") for w in ("bo", "cy")]
    for batch in (first, never(2, "2026-02-01"), again):
        shell.observe(batch)
    assert [f.value for f in shell.surface("Harrow").facts] == ["river"]
    other = Nautilus(tmp_path / "other", S)
    for batch in (first, again, never(2, "2026-02-01")):
        other.observe(batch)
    assert other.surface("Harrow").facts == shell.surface("Harrow").facts


def test_striking_again_needs_new_votes():
    base = [c("river", day(1), "bo"), *never(2, "2026-02-01"), *several(2, "new", "river", day(1), seen="2026-03-01")]
    assert held(base + never(1, "2026-04-01")) == ["river"]
    assert held(base + never(2, "2026-04-01")) == []


def test_a_period_restored_by_one_correction_can_be_corrected_too():
    story = [c("200", "1720", "ann", key="people", seen="2020"),
             *[c("9000", "1800", w, key="people", seen="2020") for w in ("bo", "cy")],
             *[c("9000", "1800", w, key="people", seen="2021", never=True) for w in ("dee", "eve")],
             c("200", "1850", "ann", key="people", seen="2022", never=True)]
    timeline = reconcile(story, S)
    assert not timeline.facts and [s.value for s in timeline.struck] == ["200", "9000"]


def test_a_correction_that_came_first_is_unmatched():
    early = c("river", day(5), "dee", seen=day(1), never=True)
    timeline = reconcile([early, c("river", day(5), "bo", seen=day(6))], S)
    assert timeline.verdicts[early.id] is Kind.UNMATCHED and len(timeline.facts) == 1


def test_adding_resistance_did_not_shift_the_other_settings():
    assert Attribute("one", "text", 2, 90, 3).framings == 3


def test_the_town_page_says_the_number_the_library_uses():
    build = runpy.run_path(str(Path(__file__).parents[1] / "examples/town/build.py"))
    assert "It would take ${words[m.needed]}" in (Path(build["HERE"]) / "page.html").read_text("utf-8")


@settings(max_examples=250, deadline=None)
@given(st.integers(4, 12), st.integers(0, 12), st.sampled_from(["ended", "replaced", "struck"]), st.booleans())
def test_the_threshold_is_exact_for_well_backed_facts(backers, against, how, lately):
    """Counted by hand: more than half of the backers seen in the last 90 days."""
    key = "people" if how == "replaced" else "has"
    seen, then = day(1), day(20) if lately else "2026-12-01"
    old = several(backers, "local", "x", seen, key=key)
    extra = {"ended": dict(ended=True), "struck": dict(never=True), "replaced": {}}[how]
    value, at = ("y" if how == "replaced" else "x"), (seen if how == "struck" else then)
    new = [c(value, at, f"visitor {i}", key=key, seen=then, **extra) for i in range(against)]
    sank = "x" not in held(old + new)
    needed = max(2, backers // 2 + 1) if lately else 2
    assert sank == (against >= needed)
    assert instant(then) > instant(seen)
