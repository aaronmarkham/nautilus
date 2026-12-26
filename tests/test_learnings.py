"""Learnings: different words for one thing, and things only one session has seen."""

import json
import random
from itertools import permutations

import pytest
from click.testing import CliRunner
from hypothesis import given, settings, strategies as st
from spiritwriter.fabric.shard import generate_signing_keypair

from nautilus_memory import Attribute, Claim, Kind, Nautilus, Schema, Signer, credibility, reconcile
from nautilus_memory.cli import main
from nautilus_memory.schema import wording
from nautilus_memory.wording import doubts, likeness

S = Schema({"learning": Attribute("many", "wording", kind="convention"),
            "how to": Attribute("many", "wording", kind="instruction"),
            "limit": Attribute("one", "number")})
PIN, PIN2, PIN3 = "Pin the numpy version", "Lock numpy to one version", "Never float numpy"


def c(value, session, key="learning", at="2026-01-01", **kw):
    return Claim("build", key, value, at, "claude", **{"observed_at": at, "session": session, **kw})


def same(a, b, session, **kw):
    return c(a, session, same_as=b, **kw)


def facts(*claims, rules=S):
    return {f.value: f for f in reconcile(claims, rules).facts if f.end is None}


@pytest.fixture
def shell(tmp_path):
    return Nautilus(tmp_path, S)


# ── the same words, give or take ─────────────────────────────────────


@pytest.mark.parametrize("a, b", [
    ("Don't push to main.", "do not push to the main"), ("Can\u2019t retry", "cannot retry!"),
    ("Run tests, then push", 'run "tests" then push'), ("The limit is 1,000", "limit is 1,000")])
def test_small_differences_are_no_difference(a, b):
    assert wording(a) == wording(b)
    assert len(facts(c(a, "s1"), c(b, "s2"))) == 1


@pytest.mark.parametrize("a, b", [
    ("retry limit is 3", "retry limit is 5"), ("enable versioning", "do not enable versioning"), ("x < 3", "x > 3"),
    ("vitamin a", "vitamin b"), ("version 1.2", "version 12"), ("limit 1,000", "limit 1 000"), ("ship it?", "ship it")])
def test_what_changes_the_meaning_is_kept(a, b):
    assert wording(a) != wording(b)


@given(st.text(max_size=30))
def test_folding_twice_changes_nothing(value):
    assert wording(wording(value)) == wording(value)


# ── saying that two mean the same ────────────────────────────────────


def test_two_sessions_must_agree_that_two_wordings_are_one():
    found = [c(PIN, "s1"), c(PIN2, "s2")]
    assert len(facts(*found)) == 2
    assert len(facts(*found, same(PIN, PIN2, "s3"))) == 2
    assert len(facts(*found, same(PIN, PIN2, "s3"), same(PIN2, PIN, "s3"))) == 2  # one voice, twice
    joined = facts(*found, same(PIN, PIN2, "s3"), same(PIN2, PIN, "s4"))
    fact, = joined.values()
    assert fact.agreement == 2 and fact.observers == ("session s1", "session s2")


@pytest.mark.parametrize("a, b, d", list(permutations((PIN, PIN2, PIN3))))
def test_it_carries_through_a_chain(a, b, d):
    links = [same(x, y, s) for x, y in ((a, b), (b, d)) for s in ("s4", "s5")]
    fact, = facts(c(PIN, "s1"), c(PIN2, "s2"), c(PIN3, "s3"), *links).values()
    assert fact.agreement == 3


def test_it_can_be_disputed_and_taken_back():
    found, yes = [c(PIN, "s1"), c(PIN2, "s2")], [same(PIN, PIN2, s) for s in ("s3", "s4")]
    no = lambda s: same(PIN, PIN2, s, never=True, at="2026-01-02")
    assert len(facts(*found, *yes, no("s5"))) == 1            # outvoted
    assert len(facts(*found, *yes, no("s5"), no("s6"))) == 2  # a tie joins nothing
    assert len(facts(*found, *yes, no("s4"))) == 2            # one of them changed their mind


def test_verdicts():
    claims = [c(PIN, "s1"), c(PIN2, "s2"), same(PIN, PIN2, "s3"), same(PIN, PIN2, "s4"),
              same(PIN, PIN2, "s5", ended=True), same(PIN, "pin THE numpy version", "s3")]
    kinds = [reconcile(claims, S).verdicts[x.id] for x in claims[2:]]
    assert kinds == [Kind.SUBSTITUTION, Kind.SUBSTITUTION, Kind.PENDING, Kind.UNMATCHED]


def test_joined_values_share_votes_against_a_rival():
    rules = Schema({"tool": Attribute("one")})
    t = lambda v, s, at="2026-01-01", **kw: c(v, s, key="tool", at=at, **kw)
    said = [t("make", "s1"), t("npm", "s2", "2026-01-05"), t("node package manager", "s3", "2026-01-06")]
    assert len(facts(*said, rules=rules)) == 3
    links = [t("npm", s, same_as="node package manager") for s in ("s4", "s5")]
    assert list(facts(*said, *links, rules=rules)) == ["node package manager"]


def test_strangers_cannot_join_two_things():
    keys = {n: generate_signing_keypair() for n in ("ann", "bob")}
    rules = Schema(S.attributes, signers={n: Signer(k[1].hex()) for n, k in keys.items()})
    mine = lambda who, value, **kw: Claim("build", "learning", value, "2026-01-01", who, observed_at="2026-01-01",
                                          **kw).signed(keys[who][0])
    found = [mine("ann", PIN), mine("bob", PIN2)]
    assert len(facts(*found, *(same(PIN, PIN2, f"s{i}") for i in range(9)), rules=rules)) == 2
    assert len(facts(*found, *(mine(w, PIN, same_as=PIN2) for w in keys), rules=rules)) == 1


def test_signing_storage_and_showing_cover_it(shell):
    link = same(PIN, PIN2, None)
    signed = link.signed(generate_signing_keypair()[0])
    shell.observe([link, signed])
    assert set(shell.claims("build")) == {link, signed}
    assert "not a claim that this holds" in link.to_shard().hydrate_compact()
    for bad in (dict(same_as=""), dict(same_as=3), dict(same_as="x", given={"a": "b"})):
        with pytest.raises(ValueError):
            c(PIN, "s1", **bad)


def test_everything_else_sees_them_as_one(shell):
    shell.observe([c(PIN, "s1"), c(PIN2, "s2", at="2026-01-05"), *(same(PIN, PIN2, s) for s in ("s3", "s4"))])
    fact, = shell.surface("build").facts
    assert shell.as_of("build", "2026-02").facts == shell.as_of("build", "2026-02", known_at="2027").facts == (fact,)
    assert shell.credibility().belief("build", "learning", fact.canonical) > 0.7
    assert shell.similar("build", least=0) == ()


words = st.sampled_from([PIN, PIN2, PIN3, "Cache the wheels"])


@settings(max_examples=250, deadline=None)
@given(st.lists(st.builds(
    lambda a, b, s, kind, day: c(a, s, at=f"2026-01-0{day}", same_as=b, ended=kind == "no" and b is None,
                                 never=kind == "no" and b is not None),
    words, st.one_of(st.none(), words), st.sampled_from(["s1", "s2", "s3", None]), st.sampled_from(["yes", "yes", "no"]),
    st.integers(1, 4)), max_size=14), st.randoms())
def test_order_never_matters(batch, rng):
    shuffled = batch + batch[:3]
    rng.shuffle(shuffled)
    assert reconcile(shuffled, S) == reconcile(batch, S)


# ── suggestions ──────────────────────────────────────────────────────


def test_what_looks_alike_can_say_the_opposite():
    assert likeness("retry limit is 3", "retry limit is 5") > 0.9
    assert doubts("retry limit is 3", "retry limit is 5") == ("the numbers differ",)
    assert doubts("enable versioning first", "don't enable versioning first") == ("one says not",)
    assert doubts("avoid floating versions", "never float versions") == ()
    assert likeness("Always run the tests before pushing", "run tests before you push") >= 0.7


def test_suggestions_join_nothing_and_remember_a_no(shell):
    a, b = "Always run the tests before pushing", "run tests before you push"
    shell.observe([c(a, "s1"), c(b, "s2"), c("Cache the wheels", "s1"), c(b, "s1", key="how to")])
    pair, = shell.similar("build")
    assert {pair.a.value, pair.b.value} == {a, b} and len(shell.surface("build").facts) == 4
    shell.observe(same(a, b, "s3", never=True))
    assert shell.similar("build") == ()


def test_bring_your_own_way_of_comparing(shell):
    shell.observe([c("retry limit is 3", "s1"), c("requests are retried three times", "s2")])
    assert shell.similar("build") == ()
    assert len(shell.similar("build", score=lambda a, b: 0.9)) == 1


# ── showing them ─────────────────────────────────────────────────────


def test_an_agent_is_told_what_sort_of_thing_it_is(shell):
    shell.observe([c(PIN, "s1"), c(PIN, "s2"), c("Run `make` first", "s1", key="how to"), c("3", "s1", key="limit")])
    lines = shell.context("build").splitlines()
    assert lines[1:-1] == ["- **how to**: Run `make` first (one voice so far)", "- [convention] build.learning = " + PIN,
                           "- [fact] build.limit = 3"]


def test_a_lone_learning_is_kept_and_marked(shell):
    shell.observe([c(PIN, "s1"), c(PIN2, "s1"), c(PIN, "s2")])
    assert [f.value for f in shell.parked("build")] == [PIN2]
    assert PIN2 + " (one voice so far)" in shell.context("build")
    assert PIN2 not in shell.context("build", settled=True) and PIN in shell.context("build", settled=True)
    shell.observe(c(PIN2, "s9", at="2026-06-01"))  # months later, someone else finds it too
    assert shell.parked("build") == () and "one voice" not in shell.context("build")


def test_nothing_settled_says_so(shell):
    shell.observe(c(PIN, "s1"))
    assert shell.context("build", settled=True) == "Nothing is settled yet."


def test_a_bad_kind_is_refused():
    with pytest.raises(ValueError, match="unknown kind"):
        Attribute(kind="epiphany")


def test_the_command_line(tmp_path):
    shell = Nautilus(tmp_path, S)
    run = lambda *a, **kw: CliRunner().invoke(main, ["--store", str(tmp_path), *a], **kw).output
    shell.observe([c("retry limit is 3", "s1"), c("retry limit is 5", "s2")])
    assert "retry limit is 3  |  retry limit is 5  (careful: the numbers differ)" in run("similar", "build")
    assert "learning: retry limit is 3 (says session s1)" in run("parked", "build")
    line = lambda s: json.dumps(dict(entity="build", key="learning", value="retry limit is 5", same_as="retry limit is 3",
                                     at="2026-01-01", observer="claude", session=s))
    run("observe", "-", input=line("s3") + "\n" + line("s4"))
    assert run("parked", "build") == "nothing is parked\n" and "nothing looks alike" in run("similar", "build")
