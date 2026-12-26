"""Signed claims: names can be borrowed, keys can't."""

import json
import os
import stat
from dataclasses import replace

import pytest
from click.testing import CliRunner
from hypothesis import given, settings, strategies as st
from spiritwriter.fabric.shard import generate_signing_keypair

from nautilus_memory import Attribute, Claim, Kind, Nautilus, Schema, Signer, reconcile
from nautilus_memory.cli import main

KEYS = {name: generate_signing_keypair() for name in ("ann", "bob", "cat", "harness", "mallory")}
PUB = {name: public.hex() for name, (_, public) in KEYS.items()}
OPEN = {"people": Attribute("one", "number"), "has": Attribute("many")}
S = Schema(OPEN, signers={**{n: Signer(PUB[n]) for n in ("ann", "bob", "cat")},
                          "harness": Signer(PUB["harness"], sessions=True)})


def c(value, at, who, key="people", by=None, seen=None, **kw):
    """A claim by ``who``. ``by`` signs it, with anyone's key."""
    claim = Claim("Harrow", key, value, at, who, observed_at=seen or at, **kw)
    return claim.signed(KEYS[by][0]) if by else claim


def mine(value, at, who, **kw):
    return c(value, at, who, by=who, **kw)


def on_top(*claims, rules=S):
    return sorted(f.value for f in reconcile(claims, rules).facts if f.end is None)


@pytest.fixture
def shell(tmp_path):
    return Nautilus(tmp_path / "store", S)


# ── a signature covers everything ────────────────────────────────────


@pytest.mark.parametrize("change", [
    dict(entity="Barrow"), dict(key="has"), dict(value="7"), dict(at="1891"), dict(observer="bob"),
    dict(ended=True), dict(never=True), dict(source="photo 2"), dict(given={"hour": "noon"}),
    dict(session="s2"), dict(task="other"), dict(observed_at="1999"), dict(signed_by=PUB["bob"]),
    dict(signed_by=None), dict(signature=None), dict(signature="00" * 64), dict(signature="zz")])
def test_nothing_in_a_signed_claim_can_be_changed(change):
    signed = mine("900", "1890", "ann", source="photo 1", session="s1", task="count")
    with pytest.raises(ValueError):
        replace(signed, **change)


def test_a_signed_claim_survives_storage(shell):
    signed = Claim("Harrow", "has", "river", "1890", "ann", ended=True, given={"hour": "noon"}).signed(KEYS["ann"][0])
    shell.observe(signed)
    assert shell.claims("Harrow") == [signed]
    shard = shell.store.get(signed.id)
    assert shard.verify(KEYS["ann"][1])  # spiritwriter can check it without us
    assert Claim.from_dict(json.loads(json.dumps(vars(signed)))) == signed


@pytest.mark.parametrize("form", [0, 1])
def test_a_claim_signed_in_an_older_form_still_counts(shell, form):
    seed, public = KEYS["ann"]
    draft = c("river", "1890", "ann", key="has", ended=True, given={"hour": "noon"})
    shard = draft._shard(form, signed_by=public.hex())
    shard.sign(seed)
    shell.store.put(shard)
    old, = shell.claims("Harrow")
    assert old.signed_by == public.hex() and old.id == shard.shard_id
    assert old.to_shard().verify(public) and S.voice(old) == ("ann", True)
    assert old.signed(seed).id != old.id  # signed again, it takes the new form


def test_an_edited_file_is_caught(shell):
    signed = mine("900", "1890", "ann")
    shell.observe(signed)
    path = shell.store._shard_path(signed.id)
    path.write_text(path.read_text("utf-8").replace(signed.signature, "00" * 64), "utf-8")
    with pytest.raises(ValueError, match="signature"):
        shell.claims("Harrow")


def test_signing_something_already_on_record_is_not_dropped(shell):
    """The store ignores a shard it already has, so a signed one needs its own address."""
    shell.observe(c("900", "1890", "ann"))
    assert shell.surface("Harrow").facts[0].agreement == 0
    shell.observe(mine("900", "1890", "ann"))
    assert shell.surface("Harrow").facts[0].agreement == 1


# ── who gets a vote ──────────────────────────────────────────────────


def test_without_signers_everyone_is_taken_at_their_word():
    assert on_top(c("200", "1720", "x"), c("900", "1890", "ann"), c("900", "1890", "bob"),
                  rules=Schema(OPEN)) == ["900"]


def test_the_attack_that_started_this():
    """One script calling itself Ann and Bob."""
    old = mine("200", "1720", "cat")
    fake = [c("900", "1890", who) for who in ("ann", "bob")]
    assert on_top(old, *fake) == ["200", "900"]
    forged = [c("900", "1890", who, by="mallory") for who in ("ann", "bob")]
    assert on_top(old, *forged) == ["200", "900"]
    assert on_top(old, mine("900", "1890", "ann"), mine("900", "1890", "bob")) == ["900"]


def test_one_key_is_one_voice_under_any_name_or_session():
    many = [c("900", "1890", f"agent {i}", by="ann", session=f"s{i}") for i in range(9)]
    timeline = reconcile([mine("200", "1720", "cat"), *many], S)
    new = next(f for f in timeline.facts if f.value == "900")
    assert new.end is None and new.contested and new.observers == ("ann",)


def test_a_key_that_runs_sessions_can_vouch_for_several():
    said = [c("900", "1890", "claude", by="harness", session=f"s{i}") for i in (1, 2)]
    assert on_top(mine("200", "1720", "cat"), *said) == ["900"]
    assert on_top(mine("200", "1720", "cat"), said[0], c("900", "1890", "x", by="harness", session="s1")) == ["200", "900"]


def test_an_unverified_claim_can_only_raise_a_question(shell):
    report = shell.observe([mine("river", "1890", "ann", key="has"), c("river", "1891", "x", key="has", ended=True),
                            c("mill", "1891", "x", key="has")])
    assert [x.observer for x in report.unverified] == ["x", "x"]
    assert shell.context("Harrow", compact=True).splitlines() == [
        "Harrow.has=river (disputed)", "Harrow.has=mill (unverified)"]


def test_unverified_crowds_cannot_defend_a_fact_either():
    crowd = [c("200", "1890-01-01", f"x{i}") for i in range(50)]
    new = [mine("900", "1890-01-05", who) for who in ("ann", "bob")]
    assert on_top(*crowd, *new) == ["900"]


def test_nobody_can_take_back_or_move_someone_elses_word():
    ann, bob = mine("900", "1890", "ann"), mine("900", "1892", "bob")
    old = mine("200", "1720", "cat")
    assert on_top(old, ann, c("200", "1891", "ann"), bob) == ["900"]  # not Ann changing her mind
    timeline = reconcile([ann, c("900", "1890", "ann", seen="1895", never=True)], S)
    assert not timeline.struck and timeline.facts[0].doubted_by == ("ann [unsigned]",)
    assert reconcile([ann, c("900", "1890", "ann", by="ann", seen="1895", never=True)], S).struck


def test_an_unverified_claim_cannot_block_or_trigger_a_settlement():
    old, ann, bob = mine("200", "1720", "cat"), mine("900", "1890", "ann"), mine("900", "1890", "bob")
    timeline = reconcile([old, ann, bob, c("950", "1890", "x")], S)
    assert [f.value for f in timeline.facts] == ["200", "900"] and not timeline.facts[1].contested
    # Three back 200, and Ann's new report waits. A stranger can't wave it away.
    backed = [mine("200", "1890-01-01", who) for who in ("bob", "cat")] + [c("200", "1890-01-01", "z", by="harness")]
    report = mine("900", "1890-01-05", "ann")
    assert on_top(*backed, report, c("200", "1890-01-06", "x")) == ["200", "900"]
    assert on_top(*backed, report, mine("200", "1890-01-06", "bob")) == ["200"]


def test_an_unverified_doubt_cannot_finish_off_a_fact():
    """Two signed doubts fall short while the backers are fresh. A stranger, years later, adds nothing."""
    keys = {n: generate_signing_keypair() for n in "abcdef"}
    rules = Schema(OPEN, signers={n: Signer(k[1].hex()) for n, k in keys.items()})
    say = lambda n, seen, **kw: c("river", "1890-01-01", n, key="has", seen=seen, source=f"{n}'s map", **kw)
    backed = [say(n, "1890-01-01").signed(keys[n][0]) for n in "abcd"]
    doubts = [say(n, "1890-01-05", never=True).signed(keys[n][0]) for n in "ef"]
    assert not reconcile(backed + doubts, rules).struck
    assert not reconcile(backed + doubts + [say("x", "1899-01-01", never=True)], rules).struck
    assert reconcile(backed + doubts + [say("e", "1899-01-01", never=True).signed(keys["e"][0])], rules).struck


def test_a_signer_can_change_keys_and_stay_one_voice():
    both = Schema(OPEN, signers={"ann": Signer((PUB["ann"], PUB["mallory"])), "bob": Signer(PUB["bob"])})
    said = [c("900", "1890", "ann", by="ann"), c("900", "1890", "ann", by="mallory")]
    assert on_top(c("200", "1720", "bob", by="bob"), *said, rules=both) == ["200", "900"]


def test_dropping_a_signer_drops_their_votes(shell):
    shell.observe([mine("200", "1720", "cat"), mine("900", "1890", "ann"), mine("900", "1890", "bob")])
    assert [f.value for f in shell.surface("Harrow").facts] == ["900"]
    shell.migrate(replace(S, signers={n: s for n, s in S.signers.items() if n != "bob"}))
    assert [f.value for f in shell.surface("Harrow").facts] == ["200", "900"]
    assert Nautilus(shell.root).schema == shell.schema  # the list is saved


def test_the_trust_list_is_checked():
    with pytest.raises(ValueError, match="share a key"):
        Schema(signers={"ann": Signer(PUB["ann"]), "bob": Signer(PUB["ann"])})
    with pytest.raises(ValueError, match="twice"):
        Schema(signers={"ann": Signer(PUB["ann"]), "ANN": Signer(PUB["bob"])})
    for name in ("", "ann [bob]", "Session 7"):
        with pytest.raises(ValueError):
            Schema(signers={name: Signer(PUB["ann"])})
    for bad in ("", "abc", (), PUB["ann"].upper() + "0"):
        with pytest.raises(ValueError):
            Signer(bad)


def test_a_denial_aimed_at_a_stranger_is_not_held_against_a_trusted_claim():
    stranger = c("river", "1890-01-01", "x", key="has")
    said = [mine("river", "1890-01-01", "ann", key="has", ended=True, source="photo 1"),
            mine("river", "1890-01-02", "cat", key="has"),
            mine("river", "1890-01-03", "bob", key="has", ended=True, source="photo 2")]
    assert on_top(*said) == on_top(stranger, *said) == ["river"]
    assert on_top(stranger, said[0], said[2]) == []  # the stranger's claim can still be buried


claims = st.lists(st.builds(
    lambda v, day, who, key, kind, source, signed: c(
        v, f"2026-01-{day:02d}", who, key=key, by=who if signed else None,
        seen=f"2026-01-{day + (kind == 'never'):02d}", ended=kind == "ended", never=kind == "never", source=source),
    st.sampled_from("12"), st.integers(1, 4), st.sampled_from(["ann", "bob", "cat"]), st.sampled_from(["has", "people"]),
    st.sampled_from(["is", "is", "ended", "never"]), st.sampled_from([None, "x", "y", "z"]), st.booleans()), max_size=12)


@settings(max_examples=250, deadline=None)
@given(claims, st.randoms())
def test_only_trusted_voices_settle_anything(batch, rng):
    timeline = reconcile(batch, S)
    for f in timeline.facts:
        if f.closed_by in ("ended", "replaced"):
            assert len(f.closed_by_whom) >= 2 and set(f.closed_by_whom) <= {"ann", "bob", "cat"}
    shuffled = batch + batch[:2]
    rng.shuffle(shuffled)
    assert reconcile(shuffled, S) == timeline


@settings(max_examples=250, deadline=None)
@given(claims)
def test_strangers_never_change_what_trusted_voices_settled(batch):
    """When it began, whether it ended, why, and who by: the same as if nobody else had spoken."""
    settled = lambda t: ([(f.key, f.renderings, f.start, f.end, f.closed_by, f.closed_by_whom, f.replaced_by, f.agreement)
                          for f in t.facts if f.agreement], [s for s in t.struck if "[" not in "".join(s.claimed_by)])
    alone, together = reconcile([x for x in batch if x.signed_by], S), reconcile(batch, S)
    assert settled(alone) == settled(together)
    assert set(together.verdicts) == {x.id for x in batch}
    for f in together.facts:  # no value is on record twice at once
        assert not [g for g in together.facts if g is not f and (g.key, g.canonical) == (f.key, f.canonical)
                    and g.start < (f.end or "9") and f.start < (g.end or "9")]


# ── from the review of #13 ───────────────────────────────────────────


def test_removing_the_last_signer_does_not_turn_signing_off(shell):
    """The thief's two names must not outvote Ann the moment her key is dropped."""
    shell.migrate(Schema(OPEN, signers={"ann": Signer(PUB["ann"])}))
    shell.observe([mine("200", "1720", "ann"), c("900", "1890", "x", by="ann"), c("900", "1890", "y", by="ann")])
    shell.migrate(replace(shell.schema, signers={}))
    again = Nautilus(shell.root)
    assert again.schema.signers == {} and {f.value for f in again.surface("Harrow").facts} == {"200", "900"}
    assert not any(f.agreement for f in again.surface("Harrow").facts)
    again.migrate(replace(again.schema, signers=None))  # only this turns it off
    assert [f.value for f in again.surface("Harrow").facts] == ["900"]


def test_confirming_an_old_fact_keeps_its_earlier_history(shell):
    shell.observe(c("mill", "1890", "x", key="has"))
    shell.observe(mine("mill", "2026", "ann", key="has"))
    fact, = shell.surface("Harrow").facts
    assert (fact.start, fact.unverified_since, fact.agreement) == ("2026", "1890", 1)
    assert shell.as_of("Harrow", "1950").text() == "Harrow, as of 1950\n  has: mill  [unverified]"
    assert shell.as_of("Harrow", "2026").text() == "Harrow, as of 2026\n  has: mill"
    assert not shell.as_of("Harrow", "1880").facts
    assert shell.context("Harrow", compact=True) == "Harrow.has=mill"


@settings(max_examples=200, deadline=None)
@given(st.data())
def test_agreeing_with_a_stranger_never_removes_what_they_said(data):
    batch = [x for x in data.draw(claims) if not x.never and not x.ended and x.key == "has"]
    agree = mine(data.draw(st.sampled_from("12")), f"2026-01-0{data.draw(st.integers(1, 5))}", "cat", key="has")
    for day in range(1, 7):
        held = lambda said: {f.canonical for f in reconcile(said, S).facts if f.held_at(f"2026-01-0{day}")}
        assert held(batch) <= held([*batch, agree])


def test_as_of_through_the_layers_still_equals_replaying(tmp_path):
    said = [c("200", "1720", "x"), mine("200", "1800", "ann"), mine("900", "1890", "bob"), mine("900", "1891", "cat"),
            c("mill", "1700", "x", key="has"), mine("mill", "1750", "ann", key="has")]
    shell = Nautilus(tmp_path, S)
    shell.observe(said)
    for year in ("1699", "1710", "1730", "1760", "1850", "1890", "1891", "1900"):
        assert shell.as_of("Harrow", year).facts == shell.as_of("Harrow", year, known_at="2100").facts


def test_recording_an_undated_file_again_adds_nothing(shell):
    line = Claim("Harrow", "has", "mill", "1890", "ann")
    for _ in range(3):
        shell.observe(line, key=KEYS["ann"][0])
    assert len(shell.claims("Harrow")) == 1 and shell.surface("Harrow").facts[0].agreement == 1


def test_a_pattern_is_read_from_trusted_claims_only(shell):
    gate = lambda hour, who, **kw: c("open", "1890", who, key="gate", given={"hour": hour}, **kw)
    shell.observe([gate(h, "ann", by="ann") for h in ("noon", "dusk", "dawn")])
    before = shell.pattern("Harrow").text()
    shell.observe([gate("night", "x", ended=True), gate("noon", "x", ended=True), c("shut", "1890", "x", key="gate", given={"hour": "noon"}),
                   *(c("dragon", "1890", "x", key="has", given={"hour": h}) for h in ("noon", "dusk"))])
    assert shell.pattern("Harrow").text() == before and "gate" in before


def test_one_instant_spelled_two_ways_gives_one_answer(tmp_path):
    """Set order changes between processes, so this has to be checked across them."""
    import subprocess
    import sys
    code = """
from nautilus_memory import *
seeds = {n: bytes([i]) * 32 for i, n in enumerate(("ann", "bob"), 1)}
say = lambda v, at, who: Claim("Harrow", "people", v, at, who, observed_at=at)
said = [say("200", "1890", "bob").signed(seeds["bob"]), say("900", "1891-01-01", "ann").signed(seeds["ann"])]
trust = {c.observer: Signer(c.signed_by) for c in said}
print(reconcile([*said, say("950", "1891", "x")], Schema({"people": Attribute("one")}, signers=trust)))
"""
    out = {subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                          env={**os.environ, "PYTHONHASHSEED": str(seed)}).stdout for seed in range(6)}
    assert len(out) == 1


def test_a_stranger_cannot_put_a_doubt_in_someone_elses_name():
    river = lambda at, who, seen, **kw: c("river", at, who, key="has", seen=seen, **kw)
    said = [river("1890", "ann", "1890", by="ann"), river("1880", "bob", "1895", by="bob", never=True)]
    assert reconcile(said, S).facts[0].doubted_by == ()
    assert reconcile([*said, river("1880", "x", "1880")], S).facts[0].doubted_by == ()


def test_trusted_spellings_win(shell):
    shell.observe(mine("mill", "1890", "ann", key="tool"))
    shell.observe(Claim("HARROW...", "TOOL", "inn", "1890", "x", given={"hour": "noon"}))
    assert shell.context("Harrow", compact=True).splitlines() == [
        "Harrow.tool=inn (only when hour is noon; unverified)", "Harrow.tool=mill"]
    assert shell.as_of("Harrow", "1900", given={"hour": "dusk"}).elsewhere == ()


# ── from the command line ────────────────────────────────────────────


def test_the_command_line(tmp_path):
    run = lambda *args, **kw: CliRunner().invoke(main, ["--store", str(tmp_path / "s"), *map(str, args)], **kw)
    key = tmp_path / "ann.key"
    public = run("keygen", key).output.strip()
    assert len(public) == 64 and "already exists" in run("keygen", key).output
    if os.name == "posix":
        assert stat.S_IMODE(key.stat().st_mode) == 0o600
    line = json.dumps(dict(entity="Harrow", key="has", value="river", at="1890", observer="ann"))
    run("observe", "-", input=line)
    assert run("trust", "ann", public).exit_code == 0
    assert "river (unverified)" in run("context", "Harrow").output
    assert "without a trusted signature" in run("observe", "-", input=line.replace("river", "mill")).output
    assert "without" not in run("observe", "-", "--key", key, input=line).output
    assert "river\n" in run("context", "Harrow").output
    assert "unverified" in run("as-of", "Harrow", "1900").output and "unverified" in run("due", "Harrow").output
    # A new schema file that doesn't mention signers must not switch signing off.
    run("schema", "-", input=json.dumps({"attributes": {"has": {"holds": "many"}}}))
    assert Nautilus(tmp_path / "s").schema.signers["ann"].keys == (public,)
    assert run("distrust", "ann").exit_code == 0 and Nautilus(tmp_path / "s").schema.signers == {}
    assert "not trusted" in run("distrust", "ann").output


def test_only_the_same_vouched_session_can_take_back_its_word():
    said = c("river", "1890", "claude", key="has", by="harness", session="s1")
    never = lambda session, by: c("river", "1890", "claude", key="has", by=by, seen="1895", never=True, session=session)
    assert reconcile([said, never("s1", "harness")], S).struck
    assert not reconcile([said, never("s2", "harness")], S).struck  # a later session is a new witness
    assert not reconcile([said, never("s1", None)], S).struck       # a stranger claiming to be that session
    assert not reconcile([said, never("s1", "ann")], S).struck


def test_an_unverified_denial_cannot_finish_off_a_fact():
    """Two signed denials fall short of four fresh backers. A stranger speaking up later doesn't tip it."""
    keys = {n: generate_signing_keypair() for n in "abcdef"}
    rules = Schema(OPEN, signers={n: Signer(k[1].hex()) for n, k in keys.items()})
    say = lambda n, at, **kw: c("river", at, n, key="has", source=f"{n}'s map", **kw)
    base = [say(n, "1890-01-01").signed(keys[n][0]) for n in "abcd"]
    base += [say(n, "1890-01-05", ended=True).signed(keys[n][0]) for n in "ef"]
    assert on_top(*base, say("x", "1899-01-01", ended=True), rules=rules) == ["river"]
    assert on_top(*base, say("e", "1899-01-01", ended=True).signed(keys["e"][0]), rules=rules) == []


def test_a_stranger_cannot_open_the_question():
    """Whether a value was already on record is judged among trusted voices only."""
    ann = [mine("200", "1890-01-02", "ann"), mine("200", "1890-01-03", "ann", ended=True)]
    alone = reconcile(ann, S).facts[0]
    crowded = next(f for f in reconcile([c("900", "1890-01-01", "x"), *ann], S).facts if f.value == "200")
    assert alone.end is None and crowded.end is None


def test_trust_says_what_it_reopened(tmp_path):
    Nautilus(tmp_path, Schema(OPEN)).observe([c("200", "1720", "ann"), c("900", "1890", "ann"), c("900", "1890", "bob")])
    out = CliRunner().invoke(main, ["--store", str(tmp_path), "trust", "ann", PUB["ann"]]).output
    assert "1 buried or struck before, now back on the surface" in out
