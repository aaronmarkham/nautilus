"""Scoring observers. The model is checked where the right answer is known."""

import os
import random
import runpy
import subprocess
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner
from spiritwriter.fabric.shard import generate_signing_keypair

from nautilus_memory import Attribute, Claim, Nautilus, Schema, Signer, credibility, trust
from nautilus_memory.cli import main

ROOT = Path(__file__).parents[1]
WORLD = runpy.run_path(str(ROOT / "examples/credibility/run.py"))
S = Schema({"color": Attribute("one"), "founded": Attribute("one", fresh_for="evergreen"), "has": Attribute("many")})


def c(house, value, who, at="2026-01-01", key="color", **kw):
    return Claim(f"house {house}", key, value, at, who, **{"observed_at": at, **kw})


def crowd(n=12):
    """Ann and Bea always agree. Dan is the odd one out, with a new mistake each time."""
    return [c(i, "red", who) for i in range(n) for who in ("ann", "bea")] + [c(i, f"wrong {i}", "dan") for i in range(n)]


def test_whoever_agrees_with_the_likely_truth_scores_higher():
    scored = credibility(crowd(), S)
    assert scored.agreed and [s.observer for s in scored.scores][-1] == "dan"
    assert scored.of("ANN").right > 0.8 > 0.3 > scored.of("dan").right
    assert scored.belief("House 3", "color", "red") > 0.9 > 0.1 > scored.belief("house 3", "color", "wrong 3")


def test_a_good_record_elsewhere_decides_a_one_on_one_dispute():
    scored = credibility([*crowd(), c("x", "blue", "ann"), c("x", "gold", "dan")], S)
    assert scored.belief("house x", "color", "blue") > 0.8
    even = credibility([c("x", "blue", "ann"), c("x", "gold", "dan")], S)
    assert abs(even.belief("house x", "color", "blue") - even.belief("house x", "color", "gold")) < 0.05


def test_being_unopposed_earns_nothing():
    alone = credibility([c(i, "red", "zed") for i in range(50)], S).of("zed")
    assert abs(alone.right - 0.79) < 0.02 and not alone.informed


def test_silence_is_not_held_against_anyone():
    """From behind the hill you can't see the river, so you say nothing."""
    seen = [c(i, "river", who, key="has") for i in range(10) for who in ("ann", "bea")]
    some = [c(0, "river", "hal", key="has")]
    assert credibility(seen + some, S).of("hal").right >= 0.79


def test_seeing_different_things_years_apart_is_change_not_error():
    then = [c(i, "red", "ann", "1900") for i in range(12)]
    now = [c(i, f"new {i}", "bob", "2000") for i in range(12)]
    scored = credibility(then + now, S)
    assert min(s.right for s in scored.scores) > 0.7
    # The same words about something that can't change are a contradiction.
    fixed = [Claim(x.entity, "founded", x.value, x.at, x.observer, observed_at=x.at) for x in then + now]
    assert min(s.right for s in credibility(fixed, S).scores) < min(s.right for s in scored.scores)


def test_a_denial_says_less_than_an_alternative():
    odds = lambda second: credibility([c("x", "red", "ann"), second], S).belief("house x", "color", "red")
    assert odds(c("x", "red", "bob", ended=True)) > odds(c("x", "blue", "bob"))


def test_people_can_change():
    good_then_bad = [c(i, "red" if year < 2024 else f"wrong {i}", "dan", f"{year}-06-01") for i, year in enumerate(range(2016, 2028))]
    others = [c(i, "red", who, x.at) for i, x in enumerate(good_then_bad) for who in ("ann", "bea", "cal")]
    dan = credibility(good_then_bad + others, S).of("dan")
    assert dan.right < 0.6 < 0.7 < dan.history[0][1]
    assert credibility(good_then_bad + others, S, remembers="evergreen").of("dan").right > dan.right


def test_echoes_of_one_source_share_a_vote():
    old = [c("x", "blue", "ann"), c("x", "blue", "bea")]
    crowd_ = lambda source: [c("x", "gold", f"echo {i}", source=source) for i in range(6)]
    assert credibility(old + crowd_("the rumour"), S).belief("house x", "color", "blue") > 0.6
    assert credibility(old + crowd_(None), S).belief("house x", "color", "blue") < 0.1


def test_repeating_yourself_is_one_vote_until_it_goes_stale():
    day = "2026-01-{:02d}".format
    chatter = [c("x", "gold", "dan", day(d)) for d in range(1, 29)]
    said = [c("x", "blue", w, day(28)) for w in ("ann", "bea")]
    assert credibility(chatter + said, S).belief("house x", "color", "blue") > 0.5


def test_an_agent_keeps_its_record_across_sessions():
    said = [Claim(x.entity, x.key, x.value, x.at, x.observer, observed_at=x.at, session=f"s{i}")
            for i, x in enumerate(crowd())]
    assert {s.observer for s in credibility(said, S).scores} == {"ann", "bea", "dan"}


def test_only_trusted_claims_are_read_once_there_are_signers():
    seed, public = generate_signing_keypair()
    rules = Schema(S.attributes, signers={"ann": Signer(public.hex())})
    said = [x.signed(seed) if x.observer == "ann" else x for x in crowd(3)]
    assert [s.observer for s in credibility(said, rules).scores] == ["ann"]


def test_nothing_to_go_on():
    assert credibility([], S).scores == ()
    assert credibility([c("x", "red", "ann"), c("x", "blue", "ann")], S).beliefs == ()  # two answers at once


@pytest.mark.parametrize("bad", [0, -1, 1.5, "ever", True])
def test_a_bad_memory_is_refused(bad):
    with pytest.raises(ValueError):
        credibility([], S, remembers=bad)


def test_the_same_claims_give_the_same_scores_in_any_order_and_process():
    said = WORLD["world"](1, changes=0.08)[0][:120]
    first = credibility(said, WORLD["SCHEMA"])
    random.Random(0).shuffle(said)
    assert credibility(said + said[:9], WORLD["SCHEMA"]) == first
    code = ("import runpy;from nautilus_memory import credibility;"
            f"W=runpy.run_path({str(ROOT / 'examples/credibility/run.py')!r});"
            "print(credibility(W['world'](1,changes=0.08)[0][:120],W['SCHEMA']))")
    out = {subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                          env={**os.environ, "PYTHONHASHSEED": str(n)}).stdout for n in (1, 2)}
    assert out == {f"{first}\n"}


def test_the_sampler_matches_an_exact_answer(monkeypatch):
    """Small enough to add up every possibility by hand."""
    from itertools import product
    said = [c("x", "red", "ann"), c("x", "blue", "bob"), c("y", "red", "ann"), c("y", "red", "bob"),
            c("z", "red", "ann"), c("z", "blue", "bob"), c("z", "blue", "cal"), c("y", "red", "cal")]
    houses = {}
    for x in said:
        houses.setdefault(x.entity, {})[x.observer] = x.value
    people = ("ann", "bob", "cal")
    red_x = total = 0.0
    options = {h: [*sorted(set(v.values())), None] for h, v in houses.items()}
    for truth in product(*options.values()):
        world, p = dict(zip(options, truth)), 1.0
        for h in options:
            p /= len(options[h])
        for who in people:
            term = 0.0
            for a, prior in zip(trust.LEVELS, trust._STRANGER):
                like = prior
                for h, votes in houses.items():
                    if who in votes:
                        like *= a if votes[who] == world[h] else (1 - a) / (len(options[h]) - 1)
                term += like
            p *= term
        total += p
        red_x += p * (world["house x"] == "red")
    monkeypatch.setattr(trust, "KEEP", 3000)
    assert abs(credibility(said, S).belief("house x", "color", "red") - red_x / total) < 0.02


def test_it_beats_counting_voices_and_admits_what_it_cannot_see():
    """The claims made in the docs, on fewer worlds."""
    def average(name, n=3):
        runs = [WORLD["grade"](*WORLD["world"](50 + i, **WORLD["WORLDS"][name])) for i in range(n)]
        return {k: sum(r[k] for r in runs) / n for k in runs[0]}
    changing = average("and the observers change")
    assert changing["scores"] > changing["most voices"] and changing["scores"] > changing["scores, never forgetting"]
    assert average("five copy, and say so")["scores"] > 0.75
    assert average("five copy, and don't say")["scores"] < 0.6


def test_the_command_points_out_a_settled_fact_that_looks_wrong(tmp_path):
    shell = Nautilus(tmp_path, S)
    shell.observe([*crowd(), *(c("x", "red", w, "2026-01-01") for w in ("ann", "bea")),
                   *(c("x", "gold", w, "2026-01-02", source=None) for w in ("dan", "dud")),
                   *(c(i, f"nonsense {i}", "dud") for i in range(12))])
    assert [f.value for f in shell.surface("house x").facts] == ["gold"]  # two votes are two votes
    out = CliRunner().invoke(main, ["--store", str(tmp_path), "credibility"]).output
    assert "Settled, but looks unlikely\n  house x / color: gold (0." in out


def test_it_only_gives_advice(tmp_path):
    shell = Nautilus(tmp_path, S)
    shell.observe([*crowd(), c("x", "blue", "ann"), c("x", "gold", "dan")])
    tops = [shell.surface(e).shard_id for e in shell.entities()]
    count = shell.store.count()
    assert shell.credibility().of("dan").right < 0.5
    out = CliRunner().invoke(main, ["--store", str(tmp_path), "credibility"]).output
    assert "Disputed" in out and "house x / color: blue (0." in out
    assert [shell.surface(e).shard_id for e in shell.entities()] == tops and shell.store.count() == count
