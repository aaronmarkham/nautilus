import pytest
from hypothesis import given, settings, strategies as st

from nautilus_memory import Attribute, Claim, Kind, Nautilus, Schema, reconcile


def schema(**kw):
    return Schema({"has": Attribute("many", **kw), "people": Attribute("one", **kw)})


def c(value, at, who, key="has", seen=None, **kw):
    if kw.get("ended") or kw.get("never"):
        kw.setdefault("source", f"{who}'s notes")  # each denial brings its own evidence
    return Claim("Harrow", key, value, at, who, observed_at=seen or at, **kw)


def river(n, at="2026-01-01"):
    return [c("river", at, f"local {i}") for i in range(n)]


def gone(k, at="2026-01-10", **kw):
    return [c("river", at, f"visitor {i}", ended=True, **kw) for i in range(k)]


@pytest.mark.parametrize("backers, needed", [(1, 2), (2, 2), (3, 2), (4, 3), (10, 6), (50, 26)])
def test_the_more_who_vouch_for_it_the_more_it_takes(backers, needed):
    rules = schema()
    assert Attribute().needed(backers) == needed
    held = reconcile(river(backers) + gone(needed - 1), rules).facts[0]
    assert held.end is None and held.contested
    assert reconcile(river(backers) + gone(needed), rules).facts[0].closed_by == "ended"


def test_replacing_and_striking_resist_the_same_way():
    rules = schema()
    old = [c("200", "2026-01-01", f"local {i}", key="people") for i in range(10)]
    new = [c("900", "2026-01-10", f"visitor {i}", key="people") for i in range(6)]
    assert len([f for f in reconcile(old + new[:5], rules).facts if f.end is None]) == 2
    assert [f.value for f in reconcile(old + new, rules).facts if f.end is None] == ["900"]
    no = [c("river", "2026-01-01", f"visitor {i}", seen="2026-01-10", never=True) for i in range(6)]
    assert not reconcile(river(10) + no[:5], rules).struck
    assert reconcile(river(10) + no, rules).struck


def test_a_change_can_always_win_once_nobody_has_seen_the_old_fact_lately():
    rules = schema()
    assert reconcile(river(50) + gone(2), rules).facts[0].end is None
    assert reconcile(river(50) + gone(2, "2026-06-01"), rules).facts[0].end == "2026-06-01"
    evergreen = schema(fresh_for="evergreen")
    assert reconcile(river(50) + gone(2, "2090-01-01"), evergreen).facts[0].end is None


def test_a_local_who_changes_their_mind_counts_on_the_other_side():
    switched = [c("river", "2026-01-10", f"local {i}", ended=True) for i in range(4)]
    assert reconcile(river(10) + switched[:3], schema()).facts[0].end is None  # 3 against 7
    assert reconcile(river(10) + switched, schema()).facts[0].end              # 4 against 6


def test_saying_it_again_does_not_make_one_backer_two():
    chatty = [c("river", f"2026-01-0{d}", "local") for d in range(1, 9)]
    assert reconcile(chatty + gone(2), schema()).facts[0].end


def test_resistance_can_be_turned_off_or_up():
    assert reconcile(river(50) + gone(2), schema(resistance=0)).facts[0].end
    assert Attribute(resistance=2).needed(10) == 21
    assert Attribute(resistance=0.29).needed(100) == 30


@pytest.mark.parametrize("bad", [-1, 101, "half", True, None, float("nan")])
def test_bad_resistance_is_refused(bad):
    with pytest.raises(ValueError):
        Attribute(resistance=bad)


def test_a_pending_challenge_is_reported(tmp_path):
    shell = Nautilus(tmp_path, schema())
    shell.observe(river(10))
    assert {v.kind for v in shell.observe(gone(5)).verdicts} == {Kind.PENDING}
    sixth = c("river", "2026-01-11", "visitor 5", ended=True)
    assert shell.observe(sixth).verdicts[0].kind is Kind.EVENT


claims = st.lists(st.builds(
    lambda v, at, who, key, ended: c(v, at, who, key, ended=ended),
    st.sampled_from("12"), st.sampled_from(["2026-01-01", "2026-01-02", "2026-02-01", "2026-09-01"]),
    st.sampled_from("abcdef"), st.sampled_from(["has", "people"]), st.booleans()), max_size=16)


@settings(max_examples=300, deadline=None)
@given(claims, st.randoms())
def test_order_never_matters(batch, rng):
    shuffled = batch + batch[:2]
    rng.shuffle(shuffled)
    assert reconcile(batch, schema()) == reconcile(shuffled, schema())


@settings(max_examples=300, deadline=None)
@given(claims)
def test_every_ending_outweighs_half_the_fresh_backers(batch):
    """Counted from the claims alone, without trusting the fold."""
    from nautilus_memory import instant
    for f in reconcile(batch, schema()).facts:
        if f.closed_by != "ended":
            continue
        end, latest = instant(f.end), {}
        for x in sorted(batch, key=lambda x: (instant(x.at), not x.ended)):
            if x.key == f.key and instant(f.start) <= instant(x.at) <= end:
                if x.value == f.canonical:
                    latest[x.observer] = (x.ended, instant(x.at))
                elif f.key == "people" and not x.ended:
                    latest.pop(x.observer, None)
        backers = sum(not gone and (end - at).days <= 90 for gone, at in latest.values())
        assert len(f.closed_by_whom) > backers / 2 and len(f.closed_by_whom) >= 2
