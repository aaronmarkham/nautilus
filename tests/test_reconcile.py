from dataclasses import replace
from itertools import permutations

import pytest
from hypothesis import given, settings, strategies as st

from nautilus_memory import (Attribute, Claim, Kind, Schema, Substitution, instant,
                             reconcile)


def schema(quorum):
    return Schema(
        attributes={"population": Attribute("one", "number", quorum),
                    "has": Attribute("many", quorum=quorum)},
        substitutions=(Substitution("Mill Lane", "Station Road"),))


SCHEMA = schema(1)
TWO = schema(2)
EVERGREEN = Schema({k: replace(a, fresh_for="evergreen") for k, a in TWO.attributes.items()},
                   TWO.substitutions)


def c(value, at, key="population", observer="a", **kw):
    if kw.get("ended") or kw.get("never"):
        kw.setdefault("source", f"{observer}'s notes")  # each denial brings its own evidence
    return Claim("Harrow", key, value, at, observer, observed_at="2030-01-01", **kw)


def run(*claims, schema=SCHEMA):
    timeline = reconcile(claims, schema)
    return timeline, [timeline.verdicts[x.id] for x in claims]


def spans(timeline):
    return [(f.value, f.start, f.end, f.closed_by) for f in timeline.facts]


def test_replacement_sinks_the_old_value():
    timeline, kinds = run(c("200", "1720"), c("5000", "1890"))
    assert spans(timeline) == [("200", "1720", "1890", "replaced"), ("5000", "1890", None, None)]
    assert kinds == [Kind.EVENT, Kind.EVENT]


def test_added_detail_sinks_nothing():
    timeline, _ = run(c("a market", "1810", "has"), c("a market on Saturdays", "1815", "has"))
    assert all(f.end is None for f in timeline.facts) and len(timeline.facts) == 2


def test_restatement_and_substitution_are_not_events():
    timeline, kinds = run(
        c("5000", "1890"), c("5,000", "1895"),
        c("market on Mill Lane", "1815", "has"), c("market on Station Road", "1901", "has"))
    assert kinds == [Kind.EVENT, Kind.RESTATEMENT, Kind.EVENT, Kind.SUBSTITUTION]
    assert len(timeline.facts) == 2
    market = next(f for f in timeline.facts if f.key == "has")
    assert market.value_at("1850") == "market on Mill Lane"
    assert market.value == "market on Station Road"


def test_restatement_does_not_reword_the_fact():
    timeline, _ = run(c("a ford", "1600", "has"), c("A Ford.", "1700", "has"))
    assert timeline.facts[0].renderings == (("1600", "a ford"),)


def test_substitution_matches_whole_tokens_only():
    versions = Schema(substitutions=(Substitution("1.2", "1.3"),))
    assert versions.canonical("sdk", "v 1.2") == "v 1.3"
    assert versions.canonical("sdk", "1.2.4 and 11.2") == "1.2.4 and 11.2"


def test_disagreement_holds_everything_on_the_surface_until_settled():
    old, x, y = c("200", "1720"), c("5000", "1890"), c("6000", "1890", observer="b")
    timeline, kinds = run(old, x, y)
    assert kinds[1:] == [Kind.CONTESTED, Kind.CONTESTED]
    assert all(f.end is None and f.contested for f in timeline.facts)

    timeline, kinds = run(old, x, y, c("6000", "1900"))
    assert kinds[-1] is Kind.EVENT
    survivor = [f for f in timeline.facts if f.end is None]
    assert [f.value for f in survivor] == ["6000"]
    assert not survivor[0].contested and survivor[0].contested_at("1895")
    assert survivor[0].agreement == 2


def test_disagreement_about_whether_it_ended():
    timeline, kinds = run(c("a fort", "1720", "has"), c("a fort", "1810", "has", ended=True),
                          c("a fort", "1810", "has", observer="b"))
    assert kinds[1:] == [Kind.CONTESTED, Kind.CONTESTED]
    assert timeline.facts[0].end is None


def test_ending_and_returning():
    timeline, _ = run(c("a fort", "1720", "has"), c("a fort", "1810", "has", ended=True),
                      c("a fort", "1900", "has"))
    assert spans(timeline) == [("a fort", "1720", "1810", "ended"), ("a fort", "1900", None, None)]


def test_ending_something_unknown_is_reported():
    timeline, kinds = run(c("a castle", "1810", "has", ended=True))
    assert kinds == [Kind.UNMATCHED] and not timeline.facts


def test_undeclared_attributes_never_sink_and_are_flagged():
    timeline, _ = run(c("Ann", "1800", "mayor"), c("Bob", "1810", "mayor"))
    assert all(f.end is None for f in timeline.facts)
    assert timeline.undeclared == ("mayor",)


def test_a_late_claim_lands_where_it_belongs():
    timeline, _ = run(c("200", "1720"), c("5000", "1890"), c("900", "1800"))
    assert [s[:3] for s in spans(timeline)] == [
        ("200", "1720", "1800"), ("900", "1800", "1890"), ("5000", "1890", None)]


def test_same_instant_written_two_ways_is_one_moment():
    _, kinds = run(c("200", "1720"), c("300", "1720-01-01", observer="b"))
    assert kinds == [Kind.CONTESTED, Kind.CONTESTED]


def test_observers_compute_the_same_fact_id():
    one, _ = run(c("5000", "1890"))
    two = reconcile([Claim("  HARROW", "Population", "5,000", "1901", "z",
                           observed_at="2020")], SCHEMA)
    assert one.facts[0].fact_id == two.facts[0].fact_id


def test_order_does_not_matter_exhaustively():
    claims = [c("200", "1720"), c("5000", "1890"), c("6000", "1890", observer="b"),
              c("6,000", "1900"), c("200", "1850", ended=True)]
    results = {repr(reconcile(p, SCHEMA).facts) for p in permutations(claims)}
    assert len(results) == 1


claim_lists = st.lists(st.builds(
    c, st.sampled_from(["1", "2", "2.0", "x Mill Lane", "x Station Road"]),
    st.sampled_from(["1700", "1700-01-01", "1750", "1800", "1850"]),
    key=st.sampled_from(["population", "has", "other"]),
    observer=st.sampled_from(["a", "b", "c"]), ended=st.booleans()), max_size=12)


@settings(max_examples=300, deadline=None)
@given(claim_lists, st.randoms(), st.sampled_from([SCHEMA, TWO, EVERGREEN]))
def test_reconcile_is_a_function_of_the_set_of_claims(claims, rng, rules):
    shuffled = claims + claims[:2]
    rng.shuffle(shuffled)
    assert reconcile(claims, rules) == reconcile(shuffled, rules)


@settings(max_examples=300, deadline=None)
@given(claim_lists, st.sampled_from([SCHEMA, TWO, EVERGREEN]))
def test_one_value_at_a_time_unless_contested(claims, rules):
    for when in ("1700", "1750", "1800", "1850"):
        held = [f for f in reconcile(claims, rules).facts
                if f.key == "population" and f.held_at(when)]
        assert len(held) <= 1 or all(f.contested_at(when) for f in held)


@pytest.mark.parametrize("bad", [dict(value=""), dict(at="soon"), dict(observer=" ")])
def test_bad_claims_are_refused(bad):
    with pytest.raises(ValueError):
        Claim(**{**dict(entity="e", key="k", value="v", at="1800", observer="o"), **bad})


# ── quorum ───────────────────────────────────────────────────────────


def test_quorum_defaults_to_two():
    assert Attribute().quorum == 2


@pytest.mark.parametrize("bad", [0, -1, 1.5, True, "2"])
def test_bad_quorum_is_refused(bad):
    with pytest.raises(ValueError):
        Attribute("one", quorum=bad)


def test_one_observer_cannot_sink_a_fact():
    timeline, kinds = run(c("200", "1720"), c("5000", "1890"), c("5000", "1891"), schema=TWO)
    assert kinds == [Kind.EVENT, Kind.PENDING, Kind.RESTATEMENT]
    assert all(f.end is None and f.contested for f in timeline.facts)
    assert not timeline.facts[0].contested_at("1800")


def test_a_second_observer_sinks_it():
    timeline, kinds = run(c("200", "1720"), c("5000", "1890"),
                          c("5,000", "1895", observer="b"), schema=TWO)
    assert kinds[-1] is Kind.EVENT
    assert spans(timeline) == [("200", "1720", "1895", "replaced"), ("5000", "1890", None, None)]
    assert not timeline.facts[1].contested and timeline.facts[1].contested_at("1892")


def test_agreeing_at_the_same_moment_needs_no_waiting():
    timeline, kinds = run(c("200", "1720"), c("5000", "1890"),
                          c("5000", "1890", observer="b"), schema=TWO)
    assert sorted(kinds) == [Kind.EVENT, Kind.EVENT, Kind.RESTATEMENT]
    assert timeline.facts[0].end == "1890"


def test_an_observer_cannot_vote_twice_by_respelling_its_name():
    timeline, _ = run(c("200", "1720"), c("5000", "1890", observer="Survey"),
                      c("5000", "1895", observer=" survey"), schema=TWO)
    assert timeline.facts[0].end is None


def test_old_sightings_do_not_vote_on_a_new_change():
    old = [c("200", "1720"), c("200", "1721", observer="b")]
    timeline, _ = run(*old, c("5000", "1890", observer="x"), c("200", "1891"), schema=TWO)
    assert all(f.end is None for f in timeline.facts)
    timeline, _ = run(*old, c("5000", "1890", observer="x"), c("200", "1891"),
                      c("200", "1892", observer="b"), schema=TWO)
    assert [f.value for f in timeline.facts if f.end is None] == ["200"]


def timed(fresh_for):
    return Schema({"population": Attribute("one", "number", fresh_for=fresh_for)})


@pytest.mark.parametrize("fresh_for, settled", [
    (0, False), (30, False), (31, True), (90, True), ("evergreen", True)])
def test_an_earlier_sighting_votes_only_while_fresh(fresh_for, settled):
    timeline, _ = run(c("200", "2026-01-01"), c("5000", "2026-01-20", observer="b"),
                      c("200", "2026-02-01", observer="x"), schema=timed(fresh_for))
    held = [f.value for f in timeline.facts if f.end is None]
    assert held == (["200"] if settled else ["200", "5000"])


def test_a_lone_report_is_flagged_even_against_a_well_supported_fact():
    timeline, kinds = run(c("200", "2026-01-01"), c("200", "2026-01-02", observer="b"),
                          c("5000", "2026-01-03", observer="x"), schema=timed("evergreen"))
    assert kinds[-1] is Kind.PENDING and all(f.end is None for f in timeline.facts)


def test_votes_for_a_sunk_value_are_spent():
    timeline, _ = run(
        c("200", "2026-01-01"), c("200", "2026-01-02", observer="b"),
        c("5000", "2026-01-03", observer="x"), c("5000", "2026-01-04", observer="y"),
        c("200", "2026-01-05", observer="z"), schema=timed("evergreen"))
    assert {f.value for f in timeline.facts if f.end is None} == {"200", "5000"}


@pytest.mark.parametrize("bad", [-1, 1.5, True, "forever", None])
def test_bad_freshness_is_refused(bad):
    with pytest.raises(ValueError):
        Attribute("one", fresh_for=bad)


def test_changing_your_mind_withdraws_your_proposal():
    timeline, _ = run(c("200", "1720"), c("5000", "1890", observer="b"),
                      c("200", "1891", observer="b"), schema=TWO)
    assert [(f.value, f.closed_by) for f in timeline.facts] == [
        ("200", None), ("5000", "withdrawn")]
    assert not timeline.facts[0].contested


def test_ending_needs_the_quorum_too():
    fort = c("a fort", "1720", "has")
    one = c("a fort", "1810", "has", ended=True)
    timeline, kinds = run(fort, one, schema=TWO)
    assert kinds[-1] is Kind.PENDING
    assert timeline.facts[0].end is None and timeline.facts[0].contested
    timeline, _ = run(fort, one, c("a fort", "1820", "has", observer="b", ended=True), schema=TWO)
    assert timeline.facts[0].end == "1820"
    timeline, _ = run(fort, one, c("a fort", "1820", "has"), schema=TWO)
    assert timeline.facts[0].end is None and not timeline.facts[0].contested


@settings(max_examples=300, deadline=None)
@given(claim_lists, st.sampled_from([TWO, EVERGREEN]))
def test_two_observers_are_behind_everything_that_sinks(claims, rules):
    """Checked from the claims alone, without trusting the fold."""
    for f in reconcile(claims, rules).facts:
        if f.end is None or f.closed_by == "withdrawn":
            continue
        said = {x.observer for x in claims if x.key == f.key and instant(x.at) <= instant(f.end)
                and (x.ended == (TWO.canonical(x.key, x.value) == f.canonical))}
        assert len(said) >= 2


@settings(max_examples=200, deadline=None)
@given(claim_lists)
def test_a_single_source_never_sinks_anything_under_the_default(claims):
    alone = [c(x.value, x.at, x.key, "solo", ended=x.ended) for x in claims]
    assert all(f.end is None or f.closed_by == "withdrawn"
               for f in reconcile(alone, TWO).facts)


@settings(max_examples=400, deadline=None)
@given(claim_lists, st.sampled_from([TWO, EVERGREEN]))
def test_endings_are_backed_by_two_observers_since_the_fact_opened(claims, rules):
    for f in reconcile(claims, rules).facts:
        if f.closed_by == "ended":
            assert len({x.observer for x in claims if x.ended and x.key == f.key
                        and rules.canonical(x.key, x.value) == f.canonical
                        and instant(f.start) <= instant(x.at) <= instant(f.end)}) >= 2
