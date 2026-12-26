import runpy
from itertools import combinations
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from nautilus_memory import Attribute, Claim, Look, Nautilus, Schema, reconcile, survey

SCHEMA = Schema({"has": Attribute("many"), "door": Attribute("one"), "alone": Attribute("one", quorum=1)})
RIVER = ("has", "a river")


def only(looks, value=None):
    found = [f for f in survey(looks, SCHEMA).findings if value in (None, f.value)]
    assert len(found) == 1
    return found[0]


def test_someone_behind_a_hill_is_not_evidence_against_the_river():
    river = only([Look({"from": "bridge"}, [RIVER]), Look({"from": "mill"}, [RIVER]),
                  Look({"from": "behind the hill"})])
    assert river.standing == "core"
    assert river.blind == ((("from", "behind the hill"),),) and not river.denied


def test_looking_right_at_it_and_seeing_nothing_is():
    river = only([Look({"from": "bridge"}, [RIVER]), Look({"from": "mill"}, [RIVER]),
                  Look({"from": "bank"}, in_view=[RIVER])])
    assert river.standing == "conditional"
    assert river.denied == ((("from", "bank"),),)


def test_a_key_in_view_means_everything_about_it():
    looks = [Look({"season": "wet"}, [RIVER]), Look({"season": "dry"}, [("has", "a mill")], ["has"])]
    assert only(looks, "a river").label == ((("season", "wet"),),)


def test_another_value_of_a_single_valued_key_is_a_denial():
    looks = [Look({"hour": "noon"}, [("door", "open")]), Look({"hour": "night"}, [("door", "shut")])]
    assert only(looks, "open").standing == "conditional"


def test_label_finds_the_pair_that_matters_and_drops_what_does_not():
    looks = [Look({"a": a, "b": b, "c": c}, [RIVER] if a == b == "1" else [], [RIVER])
             for a in "01" for b in "01" for c in "01"]
    assert only(looks).label == ((("a", "1"), ("b", "1")),)


def test_either_of_two_conditions():
    looks = [Look({"a": a, "b": b}, [RIVER] if "1" in a + b else [], [RIVER]) for a in "01" for b in "01"]
    assert only(looks).label == ((("a", "1"),), (("b", "1"),))


def test_seen_from_one_place_is_only_a_glimpse():
    glimpse = only([Look({"a": "1"}, [RIVER]), Look({"a": "2"})])
    assert glimpse.standing == "glimpsed"
    (claim,) = survey([Look({"a": "1"}, [RIVER]), Look({"a": "2"})], SCHEMA).claims("x", "2026", "o")
    assert claim.given == (("a", "1"),)  # the state it was seen in, not a rule


def test_same_supposition_different_answer_is_disputed():
    looks = [Look({"a": "1"}, [RIVER]), Look({"a": "1"}, in_view=[RIVER]), Look({"a": "2"}, [RIVER])]
    assert only(looks).standing == "disputed"
    assert not survey(looks, SCHEMA).claims("x", "2026", "o")


def test_what_every_look_supposed_stays_in_the_label():
    looks = [Look({"model": "m", "a": a}, [RIVER]) for a in "12"]
    river = only(looks)
    assert river.standing == "conditional" and river.label == ((("model", "m"),),)


def test_impossible_framings_are_set_aside_with_everything_that_includes_them():
    looks = [Look({"a": "1"}, [RIVER]), Look({"a": "2"}, [RIVER]),
             Look({"a": "3"}, impossible=True), Look({"a": "3", "b": "1"}, in_view=[RIVER])]
    result = survey(looks, SCHEMA)
    assert result.findings[0].standing == "core" and result.nogoods == ((("a", "3"),),)
    assert all(("a", "3") not in g for g in result.untried())


def test_undeclared_keys_with_several_values_are_flagged():
    looks = [Look({"a": "1"}, [("open", "yes"), RIVER]), Look({"a": "2"}, [("open", "no"), RIVER])]
    result = survey(looks, SCHEMA)
    assert result.undeclared == ("open",) and "not in the schema" in result.text()
    assert not survey(looks, Schema({"open": Attribute("one")})).undeclared


def test_untried_lists_the_gaps():
    result = survey([Look({"a": "1", "b": "1"}, [RIVER]), Look({"a": "2", "b": "2"}, in_view=[RIVER])], SCHEMA)
    assert result.untried() == [(("a", "1"), ("b", "2")), (("a", "2"), ("b", "1"))]
    assert len(result.findings[0].label) == 2  # either could explain it until those are tried


looks_strategy = st.lists(st.builds(
    lambda a, b, c, saw, view: Look({k: v for k, v in zip("abc", (a, b, c)) if v},
                                    [RIVER] if saw else [], [RIVER] if view else []),
    *[st.sampled_from(["", "0", "1"])] * 3, st.booleans(), st.booleans()), max_size=9)


@settings(max_examples=400, deadline=None)
@given(looks_strategy, st.randoms())
def test_labels_are_sound_minimal_and_ignore_order(looks, rng):
    shuffled = looks + looks[:2]
    rng.shuffle(shuffled)
    result = survey(looks, SCHEMA)
    assert result == survey(shuffled, SCHEMA)
    for f in result.findings:
        for env in f.label:
            assert not any(set(env) <= set(d) for d in f.denied)
            assert any(set(env) <= set(s) for s in f.seen)
        for one, two in combinations(f.label, 2):
            assert not set(one) <= set(two) and not set(two) <= set(one)
        if f.standing != "disputed":
            assert all(any(set(env) <= set(s) for env in f.label) for s in f.seen)
        if f.standing == "core":
            assert not f.denied and len(f.seen) >= 2


# ── on the record ────────────────────────────────────────────────────


def test_conditional_facts_are_stored_and_asked_for(tmp_path):
    shell = Nautilus(tmp_path, SCHEMA)
    result = survey([Look({"hour": "noon"}, [("door", "open"), RIVER]),
                     Look({"hour": "night"}, [("door", "shut"), RIVER])], SCHEMA)
    shell.observe(result.claims("town", "2026-01-01", "walk"))
    ask = lambda **g: sorted(f.value for f in shell.as_of("town", "2026-02", given=g).facts)
    assert ask(hour="noon") == ["a river", "open"]
    assert ask(hour="Night", weather="rain") == ["a river", "shut"]
    assert ask() == ["a river"]
    assert len(shell.as_of("town", "2026-02").facts) == 3
    assert ask(hour="noon") == sorted(f.value for f in shell.as_of(
        "town", "2026-02", known_at="2100", given={"hour": "noon"}).facts)


DOOR = [Look({"hour": "noon", "season": "summer"}, [("door", "open")]),
        Look({"hour": "night", "season": "winter"}, [("door", "shut")])]


def test_states_are_recorded_and_causes_are_not(tmp_path):
    shell = Nautilus(tmp_path, SCHEMA)
    result = survey(DOOR, SCHEMA)
    assert len(result.findings[0].label) == 2  # hour or season: nobody can tell yet
    shell.observe(result.claims("t", "2026-01-01", "walk"))
    assert {f.given for f in shell.surface("t").facts} == {look.given for look in DOOR}

    unseen = shell.as_of("t", "2026-02", given={"hour": "noon", "season": "winter"})
    assert unseen.facts == () and unseen.elsewhere == ("door",)
    assert "nobody has seen it in this state" in unseen.text()


def test_another_look_sharpens_the_reading_and_undoes_nothing(tmp_path):
    shell = Nautilus(tmp_path, SCHEMA)
    shell.observe(survey(DOOR, SCHEMA).claims("t", "2026-01-01", "walk"))
    assert "not looked at" in shell.pattern("t").text()
    before = set(shell.surface("t").facts)
    later = [Look({"hour": "noon", "season": "winter"}, [("door", "open")]),
             Look({"hour": "night", "season": "summer"}, [("door", "shut")])]
    shell.observe(survey(later, SCHEMA).claims("t", "2026-01-02", "walk"))
    assert before <= set(shell.surface("t").facts) and not list(shell.dig("t"))[1:]
    opened = next(f for f in shell.pattern("t").findings if f.value == "open")
    assert opened.label == ((("hour", "noon"),),)
    assert len(shell.pattern("t", at="2026-01-01").findings[0].label) == 2


def test_core_needs_its_own_number_of_framings_whatever_the_quorum():
    once = [Look({"a": "1"}, [("alone", "yes")])]
    assert survey(once, SCHEMA).findings[0].standing == "glimpsed"  # quorum is 1 here
    three = Schema({"alone": Attribute("one", framings=3)})
    looks = [Look({"a": a}, [("alone", "yes")]) for a in "123"]
    assert survey(looks[:2], three).findings[0].standing == "glimpsed"
    assert survey(looks, three).findings[0].standing == "core"


@settings(max_examples=150, deadline=None)
@given(looks_strategy)
def test_the_reading_from_the_record_matches_the_survey(tmp_path_factory, looks):
    looks = [x for x in looks if x.given]
    result = survey(looks, SCHEMA)
    shell = Nautilus(tmp_path_factory.mktemp("s"), SCHEMA)
    claims = result.claims("t", "2026-01-01", "walk")
    if not claims:
        return
    shell.observe(claims)
    stored = [f for f in result.findings if f.standing in ("glimpsed", "conditional")]
    assert [(f.canonical, f.standing, f.label) for f in shell.pattern("t").findings] == [
        (f.canonical, f.standing, f.label) for f in stored]


def test_different_assumptions_never_compete():
    claims = [Claim("t", "alone", "open", "2026-01-01", "o", given={"hour": "noon"}, observed_at="2026"),
              Claim("t", "alone", "shut", "2026-01-02", "o", given={"hour": "night"}, observed_at="2026")]
    timeline = reconcile(claims, SCHEMA)
    assert all(f.end is None and not f.contested for f in timeline.facts)
    assert len({f.fact_id for f in timeline.facts}) == 2


def test_a_survey_is_one_vote_however_many_looks_it_has(tmp_path):
    shell = Nautilus(tmp_path, SCHEMA)
    shell.observe([Claim("t", "door", "open", "2026-01-01", "a")])
    result = survey([Look({"a": str(i)}, [("door", "shut")]) for i in range(9)], SCHEMA)
    shell.observe(result.claims("t", "2026-01-02", "walk"))
    assert {f.value for f in shell.surface("t").facts} == {"open", "shut"}


def test_missing_things_are_reported_only_if_they_were_in_view(tmp_path):
    shell = Nautilus(tmp_path, SCHEMA)
    shell.observe([Claim("t", "has", v, "2025", o) for v in ("a river", "a mill") for o in "ab"])
    known = shell.surface("t").facts
    result = survey([Look({"a": a}, [("has", "a fort")], [("has", "a mill")]) for a in "12"], SCHEMA)
    ended = [c.value for c in result.claims("t", "2026", "walk", known) if c.ended]
    assert ended == ["a mill"]


def test_a_core_fact_that_turns_out_conditional_is_reworded(tmp_path):
    shell = Nautilus(tmp_path, SCHEMA)
    shell.observe([Claim("t", "alone", "open", "2025", "walk")])
    result = survey([Look({"h": "1"}, [("alone", "open")]), Look({"h": "2"}, [("alone", "shut")])], SCHEMA)
    shell.observe(result.claims("t", "2026", "walk", shell.surface("t").facts))
    assert all(f.given for f in shell.surface("t").facts)


def test_addresses_from_before_assumptions_existed_are_unchanged():
    old = Claim("Harrow", "population", "200", "1720", "a", observed_at="2020")
    assert old.id == "e4f08592a408a37d3f16ff8abc3995e23948126584090e85d7f384be33e2e895"
    assert reconcile([old], Schema()).facts[0].fact_id == (
        "b2d9d590feb65211cd83263a5f56ec4030e00c57ace3238979782e5319c8bfdc")


@pytest.mark.parametrize("bad", [{"": "x"}, {"a": ""}, (("a", "1"), ("A", "2"))])
def test_bad_assumptions_are_refused(bad):
    with pytest.raises(ValueError):
        Look(bad)


def test_security_example_finds_the_combination(capsys):
    example = runpy.run_path(str(Path(__file__).parents[1] / "examples/security/run.py"))
    finding = next(f for f in example["examine"](example["policy"]("*")).findings
                   if f.key.startswith("stranger") and f.value == "yes")
    assert finding.label == ((("caller holds", "upload key"), ("public access block", "off")),)
    example["main"]()
    assert "stranger can change the public site: no\n" in capsys.readouterr().out
