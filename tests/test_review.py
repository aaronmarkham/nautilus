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
from spiritwriter.fabric.store import ShardStore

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
    ("cd ..", "cd"), ("a.b, c", "a.b c"),
    ("call save!", "call save"), ("No, tests are needed", "No tests are needed"), ("ls the-dir", "ls -dir"), ("stop word 'the'", "stop word ''")])
def test_punctuation_that_means_something_is_kept(a, b):
    assert wording(a) != wording(b)


@pytest.mark.parametrize("a, b", [
    ("Always run make first;", "always run make first"), ("Say \u201chi\u201d.", 'say "hi"'),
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


@pytest.mark.parametrize("opened", ["before", "during"])
def test_a_write_during_a_migration_is_not_left_under_the_old_schema(tmp_path, opened):
    shell = Nautilus(tmp_path, PEOPLE)
    shell.observe([c("Harrow", "people", v, "ann", at) for v, at in (("200", "1720"), ("900", "1890"))])
    code = ("import sys;from nautilus_memory import *\n"
            "if sys.argv[2]=='before': n=Nautilus(sys.argv[1])\n"
            "print('up',flush=True);sys.stdin.readline()\n"
            "if sys.argv[2]=='during': n=Nautilus(sys.argv[1])\n"
            "n.observe(Claim('Harrow','people','900','1890','bob',observed_at='1890'))")
    writer = subprocess.Popen([sys.executable, "-c", code, str(tmp_path), opened], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    writer.stdout.readline()
    move = shell._move

    def then_write(*a):
        move(*a)
        writer.stdin.write(b"go\n")
        writer.stdin.flush()
        time.sleep(0.3)
    shell._move = then_write
    shell.migrate(replace(PEOPLE, signers={}))
    assert writer.wait() == 0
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


# ── what the second review of them found ─────────────────────────────


def test_citing_a_survey_elsewhere_takes_no_weight_from_what_one_saw():
    wet, dry = {"season": "wet"}, {"season": "dry"}
    river = [c("h", "has", "a river", f"p{i}", given=wet) for i in range(50)]
    again = [c("h", "has", "a river", f"p{i}", given=dry, source="the survey") for i in range(50)]
    parks = [c("h", "has", "a car park", f"q{i}", given=wet) for i in range(49)]
    assert ("a car park", 49) in now(*river, *again, *parks, *links("a river", "a car park"))
    barge = [c("h", "has", "a barge", f"p{i}", source="the survey") for i in range(50)]
    joined = now(*RIVER, *barge, *parks, *links("a river", "a barge"), *links("a river", "a car park"))
    assert ("a car park", 49) in joined


def test_scattered_rivals_cannot_be_joined_into_a_winner():
    one = Schema({"has": Attribute("one")})
    town = [c("h", "has", "5000", f"p{i}") for i in range(10)]
    odd = [c("h", "has", str(900 + i), f"q{i}", L) for i in range(6)]
    same = lambda who: [x for i in range(1, 6) for x in links(str(900 + i), "900", who)]
    assert ("5000", 10) in now(*town, *odd, *same("xy"), rules=one)
    assert now(*town, *odd, *same("uvwxyz"), rules=one) == [("900", 6)]  # as many as sinking it takes


def test_a_schema_change_is_never_lost_to_another(tmp_path):
    keys = {w: Signer(generate_signing_keypair()[1].hex()) for w in ("ann", "bob", "eve")}
    Nautilus(tmp_path, Schema(signers={w: keys[w] for w in ("ann", "eve")}))
    one, two = Nautilus(tmp_path), Nautilus(tmp_path)
    one.migrate(replace(one.schema, signers={"ann": keys["ann"]}))
    late = replace(two.schema, signers={**two.schema.signers, "bob": keys["bob"]})
    with pytest.raises(ValueError, match="somebody else changed"):
        two.migrate(late)
    assert sorted(Nautilus(tmp_path).schema.signers) == ["ann"]
    two.migrate(lambda now: replace(now, signers={**now.signers, "bob": keys["bob"]}))
    assert sorted(Nautilus(tmp_path).schema.signers) == ["ann", "bob"]


def test_a_command_works_from_the_schema_as_it_is_by_then(tmp_path, monkeypatch):
    key = lambda: generate_signing_keypair()[1].hex()
    run = lambda *x: CliRunner().invoke(main, ["--store", str(tmp_path), *x])
    assert run("trust", "ann", key()).exit_code == run("trust", "eve", key()).exit_code == 0
    real, done = Nautilus.migrate, []

    def interrupted(self, schema):
        if not done:
            done.append(1)
            assert run("distrust", "eve").exit_code == 0
        return real(self, schema)
    monkeypatch.setattr(Nautilus, "migrate", interrupted)
    assert run("trust", "bob", key()).exit_code == 0
    assert sorted(Nautilus(tmp_path).schema.signers) == ["ann", "bob"]


def test_opening_an_old_store_keeps_a_change_made_meanwhile(tmp_path):
    Nautilus(tmp_path).observe(c("a", "has", "x", "ann"))
    path = tmp_path / "nautilus-schema.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "rules": 1}))
    code = "import sys;from nautilus_memory import *;print('up',flush=True);print(Nautilus(sys.argv[1]).schema.signers)"
    store = ShardStore(tmp_path)
    with store._index_lock():
        other = subprocess.Popen([sys.executable, "-c", code, str(tmp_path)], stdout=subprocess.PIPE)
        other.stdout.readline()
        time.sleep(0.4)
        Nautilus(tmp_path).migrate(Schema(signers={}))
    assert other.stdout.read().strip() == b"{}"
    assert other.wait() == 0 and Nautilus(tmp_path).schema.signers == {}


def test_a_migration_that_failed_can_be_tried_again(tmp_path):
    shell = Nautilus(tmp_path)
    shell.observe(c("a", "has", "x", "ann"))
    move = shell._move
    shell._move = lambda *a: 1 / 0
    with pytest.raises(ZeroDivisionError):
        shell.migrate(PEOPLE)
    assert shell.schema.to_dict() == Schema().to_dict()
    shell._move = move
    shell.migrate(PEOPLE)
    assert Nautilus(tmp_path).schema.to_dict() == PEOPLE.to_dict()


def test_rebuilding_goes_by_the_schema_as_it_is_now(tmp_path):
    a = Nautilus(tmp_path)
    a.observe(c("Harrow", "has", "a river", "ann"))
    b = Nautilus(tmp_path)
    a.migrate(Schema(signers={}))
    b.rebuild("Harrow")
    assert [f.agreement for f in a.surface("Harrow").facts] == [0]


def test_a_report_has_no_say_in_what_means_the_same(tmp_path):
    shell = Nautilus(tmp_path)
    shell.observe([*(c("h", "has", "a metal roof", w) for w in ("ann", "bob", "cat", "dan")), c("h", "has", "roof of metal", "eve"),
                   *links("a metal roof", "roof of metal")])
    shell.outcome(shell.recall("h", by="zed"), helped=False, by="zed")
    assert [b.canonical for b in shell.credibility().beliefs] == ["a metal roof"]


# ── what the review of the last round found ──────────────────────────

ONE = Schema({"has": Attribute("one")})
OLD = "2025-01-01"


def rivals_joined(first, n, who="xy"):
    return [x for i in range(1, n) for x in links(str(first + i), str(first), who)]


def test_rivals_cannot_be_joined_on_the_strength_of_what_people_used_to_say():
    once = [c("h", "has", "900", f"p{i}", "1900-01-01") for i in range(10)]
    town = [c("h", "has", "5000", f"p{i}") for i in range(10)]
    odd = [c("h", "has", str(901 + i), f"q{i}", L) for i in range(6)]
    assert ("5000", 10) in now(*once, *town, *odd, *rivals_joined(900, 7), rules=ONE)


def test_rivals_cannot_be_joined_against_old_sightings():
    town = [c("h", "has", "5000", f"o{i}", OLD) for i in range(10)] + [c("h", "has", "5000", f"p{i}") for i in range(6)]
    odd = [c("h", "has", str(900 + i), f"q{i}", L) for i in range(4)]
    assert ("5000", 16) in now(*town, *odd, *rivals_joined(900, 4), rules=ONE)


def test_rivals_cannot_be_joined_in_one_state_on_the_strength_of_another():
    dry, wet = {"season": "dry"}, {"season": "wet"}
    town = [c("h", "has", "5000", f"p{i}", given=dry) for i in range(6)] + [c("h", "has", "5000", f"w{i}", given=wet) for i in range(10)]
    odd = [c("h", "has", str(900 + i), f"q{i}", L, given=dry) for i in range(4)]
    assert ("5000", 6) in now(*town, *odd, *rivals_joined(900, 4), rules=ONE)


def test_rivals_cannot_be_joined_with_the_help_of_bare_denials():
    town = [c("h", "has", "5000", f"p{i}") for i in range(10)] + [c("h", "has", "5000", f"n{i}", L, ended=True) for i in range(8)]
    odd = [c("h", "has", str(900 + i), f"q{i}", L) for i in range(2)]
    assert ("5000", 10) in now(*town, *odd, *rivals_joined(900, 2), rules=ONE)


def test_a_value_long_gone_does_not_stand_in_the_way_of_a_fair_join():
    gone = [c("h", "has", "70", f"o{i}", "2000-01-01") for i in range(20)]
    said = [c("h", "has", "600", f"p{i}", "2010-01-01") for i in range(6)] + [c("h", "has", "six hundred", f"q{i}") for i in range(5)]
    assert now(*gone, *said, *links("600", "six hundred", "xyz"), rules=ONE) == [("600", 11)]


def test_opening_a_new_store_never_wipes_out_a_trust(tmp_path, monkeypatch):
    key = generate_signing_keypair()[1].hex()
    code = ("import sys;from pathlib import Path;from nautilus_memory import *;print('up',flush=True)\n"
            "Nautilus(sys.argv[1])")
    (tmp_path / "s").mkdir()
    with ShardStore(tmp_path / "s")._index_lock():
        other = subprocess.Popen([sys.executable, "-c", code, str(tmp_path / "s")], stdout=subprocess.PIPE)
        other.stdout.readline()
        time.sleep(0.4)
        assert CliRunner().invoke(main, ["--store", str(tmp_path / "s"), "trust", "ann", key]).exit_code == 0
    assert other.wait() == 0 and list(Nautilus(tmp_path / "s").schema.signers) == ["ann"]


def test_asking_for_a_schema_that_changed_while_we_waited_is_refused(tmp_path):
    Nautilus(tmp_path).observe(c("a", "has", "x", "ann"))
    path = tmp_path / "nautilus-schema.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "rules": 1}))
    code = ("import sys;from nautilus_memory import *;print('up',flush=True)\n"
            "try: Nautilus(sys.argv[1], Schema())\nexcept SchemaMismatch: print('refused')")
    with ShardStore(tmp_path)._index_lock():
        other = subprocess.Popen([sys.executable, "-c", code, str(tmp_path)], stdout=subprocess.PIPE)
        other.stdout.readline()
        time.sleep(0.4)
        Nautilus(tmp_path).migrate(Schema(signers={}))
    assert other.stdout.read().strip() == b"refused"


def test_a_migration_that_fails_half_way_puts_back_what_it_moved(tmp_path):
    shell = Nautilus(tmp_path)
    for p in "abc":
        shell.observe(c(p, "has", "x", "ann"))
    write, wrote = shell._write_layers, []

    def full(timeline):
        wrote.append(timeline.entity)
        if len(wrote) == 2:
            raise OSError("disk full")
        return write(timeline)
    shell._write_layers = full
    with pytest.raises(OSError):
        shell.migrate(Schema(signers={}))
    again = Nautilus(tmp_path)
    assert [f.agreement for p in "abc" for f in again.surface(p).facts] == [1, 1, 1]
    assert again.log.intact()


# ── what the daily review of pull request 21 found ───────────────────


def test_a_join_cannot_sink_something_earlier_than_it_did():
    said = [c("h", "has", "5000", f"p{i}", "2000-01-01") for i in range(10)]
    said += [c("h", "has", str(901 + i), f"q{i}", "2000-02-01") for i in range(6)]
    said += [c("h", "has", "7000", f"r{i}", "2010-01-01") for i in range(12)]
    ends = lambda claims: [f.end for f in reconcile(claims, ONE).facts if f.value == "5000"]
    assert ends(said) == ends(said + rivals_joined(901, 6)) == ["2010-01-01"]
    assert ends(said + rivals_joined(901, 6, "uvwxyz")) == ["2000-02-01"]  # as many as sinking it takes


def test_a_join_cannot_take_its_own_better_side_out_of_view():
    said = [c("h", "has", "902", "q", "2025-12-01"), c("h", "has", "901", "z")]
    said += [c("h", "has", v, f"p{i}", L) for i in range(10) for v in ("5000", "902")]
    said += [c("h", "has", "903", "z", "2026-01-04")]
    link = [c("h", "has", "901", w, "2026-01-05", same_as="5000") for w in "xy"]
    assert now(*said, *link, rules=ONE) == now(*said, rules=ONE)


@pytest.mark.parametrize("voters, folds", [("xyz", 0), ("xy", 16)])
def test_a_place_is_only_folded_where_it_can_matter(monkeypatch, voters, folds):
    module, seen = sys.modules["nautilus_memory.reconcile"], []
    real = module._timeline
    monkeypatch.setattr(module, "_timeline", lambda *a: seen.append(1) or real(*a))
    said = [c("h", "has", f"v{i} {j}", f"p{i}") for i in range(15) for j in range(2)]
    said += [c("h", "has", "big", f"b{i}") for i in range(4)]    # takes 3 to sink
    said += [c("h", "has", f"v{i} 0", w, L, same_as=f"v{i} 1") for i in range(15) for w in voters]
    module.linked(said, ONE)
    assert len(seen) == folds
