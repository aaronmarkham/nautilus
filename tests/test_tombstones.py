import pytest
from hypothesis import given, settings, strategies as st

from nautilus_memory import Attribute, Claim, Kind, Nautilus, Schema, reconcile

S = Schema({"has": Attribute("many"), "people": Attribute("one", "number")})


def c(value, at, who, seen="2020-01-01", key="people", **kw):
    if kw.get("ended") or kw.get("never"):
        kw.setdefault("source", f"{who}'s notes")  # each denial brings its own evidence
    return Claim("Harrow", key, value, at, who, observed_at=seen, **kw)


def facts(*claims):
    return {f.value: f for f in reconcile(claims, S).facts}


def test_a_replaced_fact_says_what_took_its_place_and_who_agreed():
    old = facts(c("200", "1720", "ann"), c("5000", "1890", "bo"), c("5000", "1895", "cy"))["200"]
    assert (old.closed_by, old.replaced_by, old.closed_by_whom) == ("replaced", "5000", ("bo", "cy"))


def test_an_ended_fact_names_who_saw_it_go():
    fort = facts(c("a fort", "1720", "ann", key="has"), c("a fort", "1810", "bo", key="has", ended=True),
                 c("a fort", "1811", "cy", key="has", ended=True))["a fort"]
    assert (fort.closed_by, fort.replaced_by, fort.closed_by_whom) == ("ended", None, ("bo", "cy"))


def test_a_withdrawn_fact_names_who_took_it_back():
    gone = facts(c("200", "1720", "ann"), c("5000", "1890", "bo"), c("200", "1891", "bo"))["5000"]
    assert (gone.closed_by, gone.closed_by_whom) == ("withdrawn", ("bo",))


MISREAD = [c("200", "1720", "ann"), c("9000", "1800", "bo"), c("9000", "1801", "cy")]


def test_what_was_never_true_leaves_the_layers_and_what_it_buried_comes_back(tmp_path):
    shell = Nautilus(tmp_path, S)
    shell.observe(MISREAD)
    assert len(list(shell.dig("Harrow"))) == 2
    report = shell.observe([c("9000", "1800", w, "2021-01-01", never=True) for w in ("dee", "eve")])
    assert [v.kind for v in report.verdicts] == [Kind.CORRECTION] * 2
    (only,) = shell.dig("Harrow")
    assert [(f.value, f.contested) for f in only.facts] == [("200", False)]

    (gone,) = shell.struck("Harrow")
    assert (gone.value, gone.claimed_by, gone.struck_by) == ("9000", ("bo", "cy"), ("dee", "eve"))
    # We did believe it once, and can still say so.
    assert [f.value for f in shell.as_of("Harrow", "1850", known_at="2020-06").facts] == ["9000"]
    assert [f.value for f in shell.as_of("Harrow", "1850").facts] == ["200"]


def test_one_doubter_flags_it_but_cannot_strike_it():
    timeline = reconcile([*MISREAD, c("9000", "1800", "dee", "2021", never=True)], S)
    now = next(f for f in timeline.facts if f.end is None)
    assert now.value == "9000" and now.doubted_by == ("dee",) and not timeline.struck


def test_anyone_can_take_back_their_own_word():
    alone = reconcile([c("200", "1720", "ann"), c("9000", "1800", "bo"),
                       c("9000", "1800", "bo", "2021", never=True)], S)
    assert [f.value for f in alone.facts] == ["200"] and alone.struck[0].struck_by == ("bo",)
    backed = reconcile([c("a mill", "1700", "ann", key="has"), c("a mill", "1750", "bo", key="has"),
                        c("a mill", "1700", "ann", "2021", key="has", never=True)], S)
    assert [(f.start, f.observers, f.doubted_by) for f in backed.facts] == [("1750", ("bo",), ())]


def test_only_the_episode_named_is_struck():
    fort = dict(key="has")
    real = [c("a fort", "1720", "ann", **fort), c("a fort", "1810", "ann", ended=True, **fort),
            c("a fort", "1810", "bo", ended=True, **fort)]
    wrong = [c("a fort", "1900", "cy", **fort), c("a fort", "1900", "cy", "2021", never=True, **fort)]
    timeline = reconcile(real + wrong, S)
    assert [(f.start, f.end) for f in timeline.facts] == [("1720", "1810")]


def test_new_evidence_can_bring_a_struck_fact_back():
    struck = [*MISREAD, *(c("9000", "1800", w, "2021", never=True) for w in ("dee", "eve"))]
    again = reconcile([*struck, c("9000", "1800", "fay", "2022"), c("9000", "1802", "gus", "2022")], S)
    assert next(f for f in again.facts if f.end is None).value == "9000"


def test_correcting_something_never_claimed_is_unmatched():
    odd = c("7", "1800", "ann", never=True)
    assert reconcile([odd], S).verdicts[odd.id] is Kind.UNMATCHED


@pytest.mark.parametrize("bad", [dict(never="yes"), dict(never=True, ended=True)])
def test_bad_corrections_are_refused(bad):
    with pytest.raises(ValueError):
        c("1", "1800", "ann", **bad)


mixed = st.lists(st.builds(
    lambda v, at, who, seen, key, kind: c(v, at, who, seen, key, ended=kind == "ended", never=kind == "never"),
    st.sampled_from("12"), st.sampled_from(["1700", "1750", "1800"]), st.sampled_from("abc"),
    st.sampled_from(["2020", "2021", "2022"]), st.sampled_from(["people", "has"]),
    st.sampled_from(["said", "said", "ended", "never"])), max_size=12)


@settings(max_examples=400, deadline=None)
@given(mixed, st.randoms())
def test_order_never_matters(claims, rng):
    shuffled = claims + claims[:2]
    rng.shuffle(shuffled)
    assert reconcile(claims, S) == reconcile(shuffled, S)


@settings(max_examples=400, deadline=None)
@given(mixed)
def test_struck_claims_leave_no_trace_in_the_layers(claims):
    timeline = reconcile(claims, S)
    kept = [x for x in claims if not x.never and timeline.verdicts[x.id] is not Kind.STRUCK]
    plain = lambda fs: [(f.key, f.canonical, f.start, f.end, f.closed_by, f.observers) for f in fs]
    assert plain(timeline.facts) == plain(reconcile(kept, S).facts)


@settings(max_examples=400, deadline=None)
@given(mixed)
def test_nobody_strikes_another_persons_claim_alone(claims):
    timeline = reconcile(claims, S)
    doubters = lambda x: {y.observer for y in claims if y.never and y.key == x.key and y.value == x.value}
    for x in claims:
        if timeline.verdicts[x.id] is Kind.STRUCK:
            assert x.observer in doubters(x) or len(doubters(x)) >= 2
