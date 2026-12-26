"""What the review of pull requests 15 to 18 found, kept from coming back."""

import json
import os
import subprocess
import sys
import time
from dataclasses import replace

import pytest
from click.testing import CliRunner
from spiritwriter.fabric import emitter
from spiritwriter.fabric.shard import generate_signing_keypair

from nautilus_memory import Attribute, Claim, Fact, Nautilus, Schema, Signer, credibility, reconcile, trust
from nautilus_memory.cli import main
from nautilus_memory.schema import wording

D, L = "2026-01-01", "2026-01-02"
COLOR = Schema({"color": Attribute("one")})
PEOPLE = Schema({"people": Attribute("one", "number")})
LEARN = Schema({"learning": Attribute("many", "wording", kind="convention")})


def c(entity, key, value, who, at=D, **kw):
    return Claim(entity, key, value, at, who, **{"observed_at": at, **kw})


def now(*claims, rules=None):
    return [(f.value, f.agreement) for f in reconcile(claims, rules or Schema()).facts if f.end is None]


# ── scores ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("rivals", [2, 6, 10])
def test_denying_a_value_never_makes_it_likelier(rivals):
    base = [c("h", "color", f"v{i}", f"a{i}") for i in range(rivals)]
    deny = [c("h", "color", "v0", f"d{i}", ended=True, source=f"photo {i}") for i in range(5)]
    odds = lambda said: credibility(said, COLOR).belief("h", "color", "v0")
    assert odds(base + deny) < odds(base)


def test_nobody_earns_a_record_by_agreeing_with_themselves():
    base = [c(f"h{n}", "color", v, w) for n in range(12)
            for w, v in (("ann", "red"), ("bob", "red"), ("cat", "red"), ("solo", "blue"))]
    own = [c(f"own{n}", "color", "red", "solo", session=f"s{k}") for n in range(20) for k in range(3)]
    before, after = (credibility(x, COLOR).of("solo").right for x in (base, base + own))
    assert abs(before - after) < 0.05


def test_ones_own_sessions_share_the_credit():
    def weights(sessions):
        said = [c("h", "color", "red", "ann"), *(c("h", "color", "red", "solo", session=f"s{k}") for k in range(sessions))]
        _, slots = trust._records(said, COLOR, 730)
        chain, = trust._chains(said, {"h": COLOR}, slots)
        solo = slots["solo", trust.instant(D)]
        return [sum(getattr(s, what) for s in chain.said[0] if s.slot == solo) for what in ("weight", "credit")]
    assert weights(1) == [1, 1] and weights(4) == [4, 1]


@pytest.mark.parametrize("values", [["red"], ["red", "blue"]])
def test_repeats_are_discounted_however_they_are_mixed(values):
    said = [c("h", "color", v, "rep", f"2026-01-01T{n // 60:02d}:{n % 60:02d}", ended=True) for n in range(200) for v in values]
    _, slots = trust._records(said, COLOR, 730)
    chain, = trust._chains(said, {"h": COLOR}, slots)
    assert sum(s.weight for moment in chain.said for s in moment) == pytest.approx(len(values))


def test_a_change_of_mind_is_not_a_repeat():
    said = [c("h", "color", v, "rep", f"2026-01-0{n + 1}") for n, v in enumerate(["red", "blue", "red"])]
    _, slots = trust._records(said, COLOR, 730)
    chain, = trust._chains(said, {"h": COLOR}, slots)
    assert [s.weight for moment in chain.said for s in moment] == [1, 1, 1]


# ── old stores ───────────────────────────────────────────────────────


def test_a_run_id_that_spiritwriter_now_refuses_still_opens(tmp_path):
    odd = "chain:run\t7#" + "a" * 64
    shell = Nautilus(tmp_path)
    shell.observe(c("api", "limit", "3", "ann", session=odd))
    raw = json.loads((tmp_path / "nautilus-schema.json").read_text())
    (tmp_path / "nautilus-schema.json").write_text(json.dumps({**raw, "rules": 1}))
    claim, = Nautilus(tmp_path).claims("api")
    assert claim.voice == "session run\t7"
    for bad in ("chain:run#abc", "chain:#" + "a" * 64, "chain:a\nb#" + "a" * 64):
        with pytest.raises(ValueError):
            c("api", "limit", "3", "ann", session=bad)


# ── the log ──────────────────────────────────────────────────────────


def test_a_new_schema_is_logged_for_each_place_it_changes(tmp_path):
    shell = Nautilus(tmp_path, PEOPLE)
    shell.observe([c("Harrow", "people", v, w, at) for v, at, w in
                   (("200", "1720", "ann"), ("900", "1890", "ann"), ("900", "1890", "bob"))] + [c("Else", "has", "x", "ann")])
    shell.migrate(replace(shell.schema, signers={}))
    said = [e for e in shell.log.events() if e.get("because")]
    assert [(e["entity"], [(x["what"], x["value"]) for x in e["changes"]]) for e in said] == [
        ("Harrow", [("reopened", "200"), ("disputed", "200"), ("disputed", "900")])]
    n = len(shell.log.events())
    shell.migrate(shell.schema)   # nothing new, so only the note that it ran
    assert len(shell.log.events()) == n + 1
    out = CliRunner().invoke(main, ["--store", str(tmp_path), "log", "Harrow"]).output
    assert "reopened  Harrow / people: 200" in out


def test_each_change_is_logged_once_by_whoever_made_it(tmp_path):
    Nautilus(tmp_path)
    code = ("import sys;from nautilus_memory import *;n=Nautilus(sys.argv[1])\n"
            "for i in range(6): n.observe(Claim('Harrow','has',f'{sys.argv[2]}-{i}','1800',sys.argv[2],observed_at='1800'))")
    runs = [subprocess.Popen([sys.executable, "-c", code, str(tmp_path), f"p{k}"]) for k in range(4)]
    assert [r.wait() for r in runs] == [0] * 4
    shell = Nautilus(tmp_path)
    who = {x.id: x.observer for x in shell.claims("Harrow")}
    told = [(x["value"], {who[i] for i in e["claims"]}) for e in shell.log.events() for x in e.get("changes", ())]
    assert len(told) == 24 and all(by == {value.split("-")[0]} for value, by in told)


def test_a_recall_logs_exactly_what_it_showed(tmp_path):
    shell = Nautilus(tmp_path, PEOPLE)
    shell.observe(c("Harrow", "people", "200", "ann", "1720"))
    add = shell.log.add

    def late(kind, *a, **kw):
        ref = add(kind, *a, **kw)
        if kind == "shard_resolved":
            Nautilus(tmp_path).observe([c("Harrow", "people", "900", w, "1890") for w in ("ann", "bob")])
        return ref
    shell.log.add = late
    got = shell.recall("Harrow", by="builder")
    assert [f.value for f in got.facts] == ["200"] and "200" in got.text and "900" not in got.text


def test_nobody_is_their_own_witness(tmp_path):
    shell = Nautilus(tmp_path)
    for n in range(4):
        shell.observe(c(f"h{n}", "has", "x", "builder"))
        shell.outcome(shell.recall(f"h{n}", by="Builder"), helped=True, by="Builder")
    assert list(shell._outcomes()) == []
    shell.outcome(shell.recall("h0", by="ann"), helped=True, by="ann")
    assert [x.observer for x in shell._outcomes()] == ["ann, from use"]


def test_scores_do_without_a_log_that_cannot_be_read(tmp_path):
    shell = Nautilus(tmp_path)
    shell.observe(c("a", "has", "x", "ann"))
    shell.log.path.write_text("{broken\n")
    assert shell.credibility().of("ann")


def test_a_kept_ref_shows_that_a_log_was_rewritten(tmp_path):
    shell = Nautilus(tmp_path)
    for v in ("200", "300"):
        shell.observe(c("a", "has", v, "ann"))
    events, last = shell.log.events(), None
    kept = f"chain:{events[-1]['run_id']}#{events[-1]['hash']}"
    run = lambda *x: CliRunner().invoke(main, ["--store", str(tmp_path), "log", "--check", *x])
    assert kept in run().output and shell.log.intact(kept) and run("--since", kept).exit_code == 0
    events[0]["changes"][0]["value"] = "666"
    for e in events:
        e["prev_event_hash"] = last
        last = e["hash"] = emitter._sha256(emitter._canonical_json({k: v for k, v in e.items() if k != "hash"}))
    shell.log.path.write_text("".join(json.dumps(e) + "\n" for e in events))
    assert shell.log.intact() and not shell.log.intact(kept) and run("--since", kept).exit_code == 1
    shell.log.path.unlink()
    assert not shell.log.intact(kept)


# ── learnings ────────────────────────────────────────────────────────


def test_two_people_cannot_hide_what_fifty_back():
    river = [c("h", "has", "a river", f"p{i}") for i in range(50)]
    link = lambda *who: [c("h", "has", "a river", w, L, same_as="a car park") for w in who]
    # The odd one out is what goes, never what everybody says.
    assert now(*river, c("h", "has", "a car park", "x", L), *link("x", "y")) == [("a river", 51)]
    # With backers of its own, it takes as many as sinking it would.
    parks = [c("h", "has", "a car park", f"q{i}", L) for i in range(10)]
    assert len(now(*river, *parks, *link("x", "y"))) == 2
    assert now(*river, *parks, *link(*"uvwxyz")) == [("a river", 60)]


def test_what_people_call_it_does_not_depend_on_who_spoke_last():
    said = [c("h", "has", "zinc roof", w) for w in ("ann", "bob", "cat")]
    said += [c("h", "has", "a metal roof", "dan", L), *(c("h", "has", "zinc roof", w, same_as="a metal roof") for w in ("ann", "bob"))]
    assert now(*said) == [("zinc roof", 4)]


@pytest.mark.parametrize("a, b", [
    ("Retry if status != 200", "Retry if status = 200"), ("ignore !dist", "ignore dist"), ("use 5' cable", 'use 5" cable'),
    ("scale 1:2", "scale 1 2"), ("use a::b", "use a b"), ("f(a,b)", "f(a b)"), ("5' by 6' board", "5 by 6 board"),
    ("set x='' first", "set x= first"), ("5!", "5"), ("don't", "do"), ("a;b", "a b"), ("say `!x`", "say x"),
    ("use :q! to leave vim", "use :q to leave vim"), ("leave with :q!", "leave with :q"), ("git add .", "git add"),
    ('version: "3.10"', "version: 3.10"), ("== '200'", "== 200"), ("run cd build; make", "run cd build make"),
    ("cd ..", "cd"), ("a.b, c", "a.b c")])
def test_punctuation_that_means_something_is_kept(a, b):
    assert wording(a) != wording(b)


@pytest.mark.parametrize("a, b", [
    ("Always run make first!", "always run make first"), ("Say \u201chi\u201d.", 'say "hi"'),
    ("Pin numpy, always", "pin numpy always"), ("Pin the numpy version.", "pin numpy version")])
def test_punctuation_that_does_not_is_dropped(a, b):
    assert wording(a) == wording(b)


def test_one_blog_post_read_by_three_is_one_voice(tmp_path):
    shell = Nautilus(tmp_path, LEARN)
    shell.observe([c("build", "learning", "Pin numpy", w, source="blog post 7") for w in ("ann", "bob", "cat")])
    fact, = shell.surface("build").facts
    assert (fact.agreement, fact.voices) == (3, 1) and Fact.from_dict(fact.to_dict()) == fact
    assert shell.parked("build") == (fact,) and "one voice so far" in shell.context("build")
    assert "numpy" not in shell.context("build", settled=True)
    shell.observe(c("build", "learning", "Pin numpy", "dan", source="their own test"))
    assert shell.parked("build") == () and shell.surface("build").facts[0].voices == 2


def test_a_new_sighting_of_a_struck_joined_value_counts(tmp_path):
    shell = Nautilus(tmp_path)
    shell.observe([c("b", "has", "A", w) for w in ("ann", "bob")] + [c("b", "has", "A", w, same_as="B") for w in ("ann", "bob")])
    shell.observe([Claim("b", "has", "B", D, w, never=True, source=w, observed_at="2026-01-05") for w in ("cat", "dan")])
    assert shell.surface("b").facts == ()
    shell.observe(Claim("b", "has", "A", D, "ann"))
    assert [f.value for f in shell.surface("b").facts] == ["A"]


def test_patterns_see_joined_values_as_one(tmp_path):
    shell = Nautilus(tmp_path, Schema({"open": Attribute("one")}))
    look = lambda v, hour, season, **kw: c("door", "open", v, "ann", given={"hour": hour, "season": season}, **kw)
    shell.observe([look("yes", "noon", "summer"), look("unlocked", "noon", "winter"), look("unlocked", "night", "winter", ended=True),
                   *(c("door", "open", "yes", w, same_as="unlocked") for w in ("ann", "bob"))])
    assert len(shell.pattern("door").findings) == 1


def test_a_stranger_cannot_hide_a_suggestion(tmp_path):
    seed, public = generate_signing_keypair()
    shell = Nautilus(tmp_path, replace(LEARN, signers={"ann": Signer(public.hex())}))
    a, b = "Always run the tests before pushing", "run tests before you push"
    shell.observe([c("build", "learning", v, "x") for v in (a, b)])
    shell.observe(c("build", "learning", a, "stranger", same_as=b, never=True))
    assert len(shell.similar("build")) == 1
    shell.observe(c("build", "learning", a, "ann", same_as=b, never=True), key=seed)
    assert shell.similar("build") == ()


def test_early_backers_who_share_a_source_are_still_one_voice():
    say = lambda v, who, day, **kw: c("h", "color", v, who, f"2026-01-{day:02}", **kw)
    said = [say("red", "a", 1), say("red", "b", 1),
            say("blue", "x", 3, source="post"), say("blue", "y", 4, source="post"),
            say("red", "a", 5), say("red", "b", 5), say("red", "d", 5), say("red", "e", 5),
            say("blue", "z", 7, source="post")]
    fact = next(f for f in reconcile(said, COLOR).facts if f.canonical == "blue" and f.start == "2026-01-07")
    assert (fact.agreement, fact.voices) == (3, 1)


# ── what the review of those fixes found ─────────────────────────────

RIVER = [c("h", "has", "a river", f"p{i}") for i in range(50)]
links = lambda a, b, who="xy", **kw: [c("h", "has", a, w, L, same_as=b, **kw) for w in who]


def test_there_is_no_way_round_a_join_through_a_third_value():
    parks = [c("h", "has", "a car park", f"q{i}") for i in range(49)]
    round_about = [x for v in ("a river", "a car park") for x in links(v, "zzz")]
    assert len(now(*RIVER, *parks, *round_about)) == 2
    chain = [*links("a river", "z1"), *links("z1", "z2"), *links("z2", "z3"), *links("z3", "a car park")]
    assert len(now(*RIVER, *parks, *chain)) == 2


@pytest.mark.parametrize("how", ["ended", "never"])
def test_a_join_cannot_bring_denials_along(how):
    gone = [c("h", "has", "a castle", f"d{i}", L, source=f"photo {i}", **{how: True}) for i in range(26)]
    assert now(*RIVER, *gone, *links("a castle", "a river")) == [("a river", 50)]


def test_backing_it_in_one_state_is_still_backing():
    wet = [c("h", "has", "a river", f"p{i}", given={"season": "wet"}) for i in range(50)]
    dry = [c("h", "has", "a river", f"p{i}", given={"season": "dry"}, ended=True) for i in range(50)]
    for some in (1, 10):
        parks = [c("h", "has", "a car park", f"q{i}", given={"season": "wet"}) for i in range(some)]
        assert len(now(*wet, *dry, *parks, *links("a river", "a car park"))) == 2


def test_hostile_wording_takes_no_time():
    began = time.perf_counter()
    for v in ("x", "the ", "n't", "a, ", "x!. ", "' "):
        nested = v
        while len(nested) < 40000:
            nested = f"'({nested})'" if v == "x" else nested * 2
        assert wording(wording(nested)) == wording(nested)
    assert time.perf_counter() - began < 3


def test_a_write_during_a_migration_is_not_left_under_the_old_schema(tmp_path):
    shell = Nautilus(tmp_path, PEOPLE)
    shell.observe([c("Harrow", "people", v, "ann", at) for v, at in (("200", "1720"), ("900", "1890"))])
    code = ("import sys;from nautilus_memory import *;n=Nautilus(sys.argv[1]);print('up',flush=True)\n"
            "n.observe(Claim('Harrow','people','900','1890','bob',observed_at='1890'))")
    move, runs = shell._move, []

    def then_write(*a):
        move(*a)
        runs.append(subprocess.Popen([sys.executable, "-c", code, str(tmp_path)], stdout=subprocess.PIPE))
        runs[0].stdout.readline()
        time.sleep(0.3)
    shell._move = then_write
    shell.migrate(replace(PEOPLE, signers={}))
    assert runs[0].wait() == 0
    again = Nautilus(tmp_path)
    assert again.surface("Harrow").facts == reconcile(again.claims("Harrow"), again.schema).facts
    assert all(f.agreement == 0 for f in again.surface("Harrow").facts)


@pytest.mark.parametrize("how", ["ended", "never"])
def test_a_join_that_was_taken_back_can_be_made_again(tmp_path, how):
    shell = Nautilus(tmp_path)
    say = lambda v, who, **kw: Claim("b", "has", v, D, who, **kw)
    shell.observe([say("A", "ann"), say("B", "bob")])
    seen = []
    for more in ({}, {how: True}, {}):
        shell.observe([say("A", w, same_as="B", **more) for w in ("ann", "bob")])
        seen.append(len(shell.surface("b").facts))
    assert seen == [1, 2, 1]


def test_ones_own_sessions_do_not_decide_what_was_true():
    base = [c(f"h{n}", "color", v, w) for n in range(12)
            for w, v in (("ann", "red"), ("bob", "red"), ("cat", "red"), ("solo", "blue"))]
    def solo(k):
        own = [c(f"own{n}", "color", "red", "solo", session=f"s{i}") for n in range(20) for i in range(k)]
        return credibility(base + own + [c(f"own{n}", "color", "green", "eve") for n in range(20)], COLOR).of("solo").right
    assert abs(solo(1) - solo(10)) < 0.05


def test_naming_ones_sessions_costs_nothing_over_the_years():
    def credit(named):
        said = [c("h", "color", "red", "ann", f"{2010 + y}-01-01", session=f"s{y}" if named else None) for y in range(10)]
        _, slots = trust._records(said, COLOR, 730)
        chain, = trust._chains(said, {"h": COLOR}, slots)
        return sum(s.credit for moment in chain.said for s in moment)
    assert credit(True) == credit(False) == 10


def test_nobody_is_their_own_witness_under_another_name_for_it(tmp_path):
    shell = Nautilus(tmp_path)
    shell.observe([c("h", "has", "roof of metal", "builder"), c("h", "has", "a metal roof", "dan"), c("h", "has", "a metal roof", "eve"),
                   *(c("h", "has", "a metal roof", w, same_as="roof of metal") for w in ("ann", "bob"))])
    shell.outcome(shell.recall("h", by="builder"), helped=True, by="builder")
    assert list(shell._outcomes()) == []


def test_nobody_is_their_own_witness_once_it_goes_by_another_name(tmp_path):
    shell = Nautilus(tmp_path)
    shell.observe(c("h", "has", "roof of metal", "builder"))
    shell.outcome(shell.recall("h", by="builder"), helped=True, by="builder")
    shell.observe([*(c("h", "has", "a metal roof", w) for w in ("dan", "eve")),
                   *(c("h", "has", "a metal roof", w, same_as="roof of metal") for w in ("ann", "bob"))])
    assert list(shell._outcomes()) == []


def test_sessions_still_speak_for_a_fact_one_by_one():
    said = lambda k: [c("h", "color", "red", "solo", session=f"s{i}") for i in range(k)] + [c("h", "color", "blue", "eve")]
    odds = [credibility(said(k), COLOR).belief("h", "color", "red") for k in (1, 6)]
    assert odds[1] > odds[0] + 0.2


def test_since_says_what_it_cannot_vouch_for(tmp_path):
    shell = Nautilus(tmp_path)
    for v in ("1", "2", "3"):
        shell.observe(c("a", "has", v, "ann"))
    e = shell.log.events()[0]
    out = CliRunner().invoke(main, ["--store", str(tmp_path), "log", "--check", "--since", f"chain:{e['run_id']}#{e['hash']}"]).output
    assert "2 came after it" in out


@pytest.mark.skipif(os.name == "nt", reason="unix permissions")
def test_the_broken_line_stays_as_private_as_the_log(tmp_path):
    shell = Nautilus(tmp_path)
    shell.observe(c("a", "has", "x", "ann"))
    shell.log.path.chmod(0o600)
    with open(shell.log.path, "ab") as f:
        f.write(b'{"half": ')
    shell.observe(c("a", "has", "y", "ann"))
    assert shell.log.path.with_suffix(".torn").stat().st_mode & 0o777 == 0o600
