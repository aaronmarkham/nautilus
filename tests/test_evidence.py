"""Saying no is cheap. What a denial is worth, and who counts as a separate voice."""

import pytest
from hypothesis import given, settings, strategies as st

from nautilus_memory import Attribute, Claim, Kind, Nautilus, Schema, instant, reconcile


def schema(**kw):
    return Schema({"has": Attribute("many", **kw), "people": Attribute("one", **kw)})


S = schema()


def crowd(n, who, value, day, key="people", source=None, **kw):
    """``source`` may use {i} to give each person their own."""
    return [Claim("Harrow", key, value, f"2026-01-{day:02d}", f"{who} {i}", observed_at=f"2026-01-{day:02d}",
                  source=source and source.format(i=i), **kw) for i in range(n)]


def on_top(*groups, rules=S):
    return sorted(f.value for f in reconcile(sum(groups, []), rules).facts if f.end is None)


TEN = crowd(10, "local", "200", 1)


def test_the_example_we_agreed_on():
    """Ten back 200, so it takes six. Five say 900, and five only say no."""
    nine, no = crowd(5, "counter", "900", 5), crowd(5, "doubter", "200", 6, ended=True)
    assert on_top(TEN, nine) == ["200", "900"]
    timeline = reconcile(TEN + nine + no, S)
    old = next(f for f in timeline.facts if f.value == "200")
    assert (old.closed_by, old.replaced_by, len(old.closed_by_whom)) == ("replaced", "900", 10)
    assert {timeline.verdicts[c.id] for c in no} == {Kind.EVENT, Kind.RESTATEMENT}
    assert on_top(TEN, crowd(5, "doubter", "200", 4, ended=True), nine) == ["900"]  # either way round


def test_a_crowd_that_only_says_no_cannot_bury_a_fact():
    no = crowd(50, "doubter", "200", 5, ended=True)
    fact, = reconcile(TEN + no, S).facts
    assert fact.end is None and fact.contested
    never = crowd(50, "doubter", "200", 1, never=True)
    never = [Claim(**{**vars(c), "observed_at": "2026-01-05"}) for c in never]
    assert not reconcile(TEN + never, S).struck


def test_a_denial_with_evidence_counts_in_full():
    assert on_top(TEN, crowd(5, "visitor", "200", 5, ended=True, source="photo {i}")) == ["200"]
    assert on_top(TEN, crowd(6, "visitor", "200", 5, ended=True, source="photo {i}")) == []


def test_bare_denials_only_top_up_real_evidence():
    shown = lambda n: crowd(n, "visitor", "200", 5, ended=True, source="photo {i}")
    no = lambda n: crowd(n, "doubter", "200", 5, ended=True)
    assert on_top(TEN, shown(2), no(7)) == ["200"]   # 5.5
    assert on_top(TEN, shown(2), no(8)) == []        # 6
    assert on_top(TEN, shown(1), no(40)) == ["200"]  # one piece of evidence is not a quorum


def test_everyone_citing_one_source_is_one_voice():
    story = "the Gazette, 4 January"
    assert on_top(TEN, crowd(50, "reader", "200", 5, ended=True, source=story)) == ["200"]
    assert on_top(TEN, crowd(50, "reader", "900", 5, source=story)) == ["200", "900"]
    # It works the same for the defence: ten readers of one paper are one backer.
    echo = crowd(10, "local", "200", 1, source=story)
    assert on_top(echo, crowd(2, "counter", "900", 5)) == ["900"]
    # Saying it again without the source doesn't turn an echo into a witness.
    assert on_top(echo, crowd(10, "local", "200", 2), crowd(2, "counter", "900", 5)) == ["900"]


def test_nobody_votes_twice():
    """Saying "not 200" and "900" is one person's one vote."""
    both = crowd(4, "counter", "200", 4, ended=True) + crowd(4, "counter", "900", 5)
    assert on_top(TEN, both, crowd(3, "doubter", "200", 6, ended=True)) == ["200", "900"]  # 5.5
    assert on_top(TEN, both, crowd(4, "doubter", "200", 6, ended=True)) == ["900"]         # 6


def test_a_denial_never_dismisses_a_new_report():
    assert on_top(TEN, crowd(1, "counter", "900", 5), crowd(3, "doubter", "900", 6, ended=True)) == ["200", "900"]


def test_a_denial_does_not_choose_between_two_newcomers():
    old = crowd(6, "local", "200", 1)
    a, b = crowd(3, "ann", "900", 5), crowd(3, "bo", "800", 5)
    assert on_top(old, a, b, crowd(9, "doubter", "200", 6, ended=True)) == ["200", "800", "900"]


def test_the_discount_can_be_changed():
    no = crowd(6, "doubter", "200", 5, ended=True)
    assert on_top(TEN, no, rules=schema(bare_denial=1)) == []
    help_ = crowd(5, "counter", "900", 4), crowd(5, "doubter", "200", 5, ended=True)
    assert on_top(TEN, *help_, rules=schema(bare_denial=0)) == ["200", "900"]
    # With one trusted source there is nobody to gang up, so its word is enough.
    assert on_top(TEN[:1], no[:1], rules=schema(quorum=1)) == []
    assert on_top(TEN[:1], no[:1], rules=schema(quorum=1, bare_denial=0.5)) == ["200"]
    assert Attribute(bare_denial=0.1).denial_weight * 10 == 1


@pytest.mark.parametrize("bad", [-0.1, 1.5, "half", True, float("nan")])
def test_a_bad_discount_is_refused(bad):
    with pytest.raises(ValueError):
        Attribute(bare_denial=bad)


def test_the_setting_is_stored(tmp_path):
    Nautilus(tmp_path, schema(bare_denial=0.25))
    assert Nautilus(tmp_path).schema.attribute("has").bare_denial == 0.25


claims = st.lists(st.builds(
    lambda v, day, who, key, kind, source: Claim(
        "Harrow", key, v, f"2026-01-{day:02d}", who, observed_at=f"2026-01-{day + (kind == 'never'):02d}",
        ended=kind == "ended", never=kind == "never", source=source),
    st.sampled_from("12"), st.integers(1, 5), st.sampled_from("abcdef"), st.sampled_from(["has", "people"]),
    st.sampled_from(["is", "is", "ended", "never"]), st.sampled_from([None, None, "x", "y", "z"])), max_size=18)


@settings(max_examples=500, deadline=None)
@given(claims, st.randoms())
def test_order_never_matters(batch, rng):
    shuffled = batch + batch[:2]
    rng.shuffle(shuffled)
    assert reconcile(batch, S) == reconcile(shuffled, S)


@settings(max_examples=500, deadline=None)
@given(claims)
def test_nothing_sinks_without_two_sources_or_two_who_agree(batch):
    """Counted from the claims alone, without trusting the fold."""
    timeline = reconcile(batch, S)
    for f in timeline.facts:
        upto = [x for x in batch if x.key == f.key and f.end and instant(x.at) <= instant(f.end)]
        if f.closed_by == "ended":
            assert len({x.source for x in upto if x.ended and x.value == f.value and x.source}) >= 2
        if f.closed_by == "replaced":
            behind = [x for x in upto if x.value == f.replaced_by and not x.ended and not x.never]
            assert len({x.source or ("who", x.observer) for x in behind}) >= 2
    for s in timeline.struck:
        no = {x.source for x in batch if x.never and x.key == s.key and x.value == s.value and x.source}
        backed = {x.observer for x in batch if not x.never and not x.ended and x.key == s.key and x.value == s.value}
        took_back = {x.observer for x in batch if x.never and x.key == s.key and x.value == s.value}
        assert len(no) >= 2 or backed & took_back  # or people taking back their own word
