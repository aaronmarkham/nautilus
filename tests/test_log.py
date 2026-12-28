"""The log: what was decided, who was shown it, and whether it helped."""

import json
import logging
import subprocess
import sys

import pytest
from click.testing import CliRunner
from spiritwriter.fabric import emitter

from nautilus_memory import Attribute, Claim, Nautilus, Schema
from nautilus_memory.cli import main

S = Schema({"people": Attribute("one", "number"), "has": Attribute("many")})


def c(value, at, who="ann", key="people", **kw):
    return Claim("Harrow", key, value, at, who, **{"observed_at": at, **kw})


@pytest.fixture(params=["posix", "windows"])
def shell(tmp_path, request, monkeypatch):
    if request.param == "windows":  # spiritwriter can't lock the trace there
        monkeypatch.setattr(emitter, "fcntl", None)
    return Nautilus(tmp_path / "store", S)


def said(shell):
    return [[(x["what"], x["value"]) for x in e["changes"]] for e in shell.log.events() if "changes" in e]


def test_every_decision_is_logged_with_what_caused_it(shell):
    shell.observe(c("200", "1720"))
    shell.observe(c("900", "1890"))
    last = c("900", "1890", "bob")
    shell.observe(last)
    shell.observe(c("900", "1891", "cat"))  # nothing new
    assert said(shell) == [[("opened", "200")], [("disputed", "200"), ("opened", "900"), ("disputed", "900")],
                           [("sealed", "200"), ("settled", "900")]]
    event = [e for e in shell.log.events() if "changes" in e][-1]
    assert event["claims"] == [last.id] and event["new_shard_id"] != event["old_shard_id"]
    sealed = event["changes"][0]
    assert (sealed["why"], sealed["replaced_by"], sealed["who"]) == ("replaced", "900", ["ann", "bob"])
    assert shell.log.intact()


def test_striking_and_what_it_brings_back(shell):
    shell.observe([c("200", "1720"), c("9000", "1800", "bob"), c("9000", "1800", "cat")])
    shell.observe([c("9000", "1800", w, never=True, observed_at="1801") for w in ("bob", "cat")])
    assert said(shell)[-1] == [("reopened", "200"), ("struck", "9000")]


def test_a_late_claim_that_redraws_the_past(shell):
    shell.observe(c("200", "1720"))
    shell.observe(c("200", "1700", "bob"))
    assert said(shell)[-1] == [("opened", "200"), ("redrawn", "200")]


def test_tampering_shows(shell):
    shell.observe([c("200", "1720"), c("mill", "1720", key="has")])
    shell.observe(c("900", "1890"))
    path = shell.log.path
    whole = path.read_bytes()
    path.write_bytes(whole.replace(b'"900"', b'"901"'))
    assert not shell.log.intact()
    path.write_bytes(b"\n".join(whole.split(b"\n")[1:]))
    assert not shell.log.intact()
    path.write_bytes(whole)
    assert shell.log.intact()


def test_a_broken_log_never_stops_a_claim(shell, caplog):
    shell.observe(c("200", "1720"))
    with open(shell.log.path, "ab") as f:
        f.write(b'{"half": ')
    with caplog.at_level(logging.WARNING):
        shell.observe([c("900", "1890"), c("900", "1890", "bob")])
    assert [f.value for f in shell.surface("Harrow").facts] == ["900"]
    assert "cut short" in caplog.text
    # The broken line is put aside, and the log goes on.
    assert shell.log.intact() and [e["type"] for e in shell.log.events()] == [
        "shard_created", "log_mended", "shard_superseded"]
    assert shell.log.path.with_suffix(".torn").read_bytes() == b'{"half": \n'
    assert shell.recall("Harrow", by="b").ref


def test_the_layers_do_not_depend_on_the_log(shell):
    shell.observe([c("200", "1720"), c("900", "1890"), c("900", "1890", "bob")])
    top = shell.surface("Harrow").shard_id
    shell.log.path.unlink()
    shell.rebuild("Harrow")
    assert shell.surface("Harrow").shard_id == top


def test_several_processes_keep_one_chain(tmp_path):
    Nautilus(tmp_path, S)
    code = ("import sys;from nautilus_memory import *;n=Nautilus(sys.argv[1]);"
            "[n.observe(Claim(f'place {sys.argv[2]} {i}','has','mill','1900','ann')) for i in range(6)]")
    jobs = [subprocess.Popen([sys.executable, "-c", code, str(tmp_path), str(n)]) for n in range(4)]
    assert not any(j.wait() for j in jobs)
    log = Nautilus(tmp_path).log
    assert len(log.events()) == 24 and log.intact()


# ── being used ───────────────────────────────────────────────────────


def test_an_outcome_leads_back_to_what_was_shown(shell):
    shell.observe([c("200", "1720"), c("mill", "1720", key="has")])
    got = shell.recall("harrow", by="builder", session="s1")
    assert got.text == shell.context("Harrow") and {f.value for f in got.facts} == {"200", "mill"}
    shell.outcome(got, helped=False, by="builder", about=["people"], note="ran out of chairs")
    event = shell.log.events()[-1]
    assert [f["value"] for f in event["facts"]] == ["200"] and event["recall"] == got.ref
    assert shell.log.find(got.ref)["session"] == "s1"


def test_bad_outcomes_are_refused(shell):
    shell.observe([c("200", "1720"), c("mill", "1720", key="has")])
    got = shell.recall("Harrow", by="builder")
    first = shell.log.events()[0]
    for bad in (dict(about=["castle"]), dict(helped="yes"), dict(recall=got.ref[:-1] + "0" if got.ref[-1] != "0" else got.ref[:-1] + "1"),
                dict(recall=f"chain:{first['run_id']}#{first['hash']}")):
        with pytest.raises(ValueError):
            shell.outcome(**{"recall": got, "helped": True, "by": "builder", **bad})


def test_what_helped_counts_toward_who_is_right(shell):
    """Ann and Bob each say something different, everywhere. Using it settles who to believe."""
    for i in range(8):
        shell.observe([Claim(f"house {i}", "people", v, "2026-01-01", w, observed_at="2026-01-01")
                       for v, w in (("3", "ann"), (str(10 + i), "bob"))])
    before = shell.credibility()
    assert abs(before.of("ann").right - before.of("bob").right) < 0.05
    for i in range(8):
        got = shell.recall(f"house {i}", by="builder")
        shell.outcome(got, helped=True, by="builder", about=["people=3"])
        shell.outcome(got, helped=False, by="builder", about=[f"people={10 + i}"])
    after = shell.credibility()
    assert after.of("ann").right > after.of("bob").right + 0.05
    assert after.of("builder, from use") and after.of("builder") is None


def test_a_vague_outcome_blames_nobody(shell):
    shell.observe([c("200", "1720"), c("mill", "1720", key="has")])
    shell.outcome(shell.recall("Harrow", by="builder"), helped=False, by="builder")
    assert shell.log.events()[-1]["facts"] == [] and shell.credibility().of("builder, from use") is None


def test_the_command_line(tmp_path):
    run = lambda *a, **kw: CliRunner().invoke(main, ["--store", str(tmp_path), *a], **kw)
    line = json.dumps(dict(entity="Harrow", key="has", value="mill", at="1890", observer="ann"))
    run("observe", "-", input=line)
    ref = run("recall", "Harrow", "--by", "builder").output.split("ref: ")[1].strip()
    assert run("outcome", ref, "--hurt", "--by", "builder", "--note", "it burned down").exit_code == 0
    out = run("log", "harrow").output
    assert "opened  Harrow / has: mill" in out and "builder was shown Harrow" in out
    assert "builder says it did not help: Harrow / has: mill (it burned down)" in out
    assert "intact" in run("log", "--check").output
    assert run("outcome", ref, "--by", "builder").exit_code != 0  # helped or hurt has to be said


def test_the_log_says_who_said_what_even_when_nothing_changes(tmp_path):
    shell = Nautilus(tmp_path)
    shell.observe([Claim("Everest", "height", "8848", "1955", "India", given={"measured to": "snow"})])
    shell.observe([Claim("Everest", "height", "8848", "1975", "China", given={"measured to": "snow"})])
    shell.observe([Claim("Everest", "height", "8848", "1975", "China", given={"measured to": "snow"})])  # nothing new
    first, second = shell.log.events()
    assert first["type"] == "shard_created" and [c["who"] for c in first["said"]] == ["India"]
    assert second["type"] == "claims_recorded" and "changes" not in second
    (c,) = second["said"]
    assert (c["who"], c["value"], c["at"], c["given"]) == ("China", "8848", "1975", {"measured to": "snow"})
    assert c["claim"] in {x.id for x in shell.claims("Everest")}


def test_a_change_says_which_spell_of_a_fact_it_is_about(tmp_path):
    shell = Nautilus(tmp_path, Schema({"use": Attribute("one", quorum=1)}))
    for value, at in (("field", "1600"), ("town", "1700"), ("field", "1800"), ("town", "1900")):
        shell.observe(Claim("Harrow", "use", value, at, "survey"))
    sealed = [(x["value"], x["since"], x["at"]) for e in shell.log.events() for x in e["changes"] if x["what"] == "sealed"]
    assert sealed == [("field", "1600", "1700"), ("town", "1700", "1800"), ("field", "1800", "1900")]


def test_a_strike_is_logged_once_however_the_rest_turns_out(tmp_path):
    shell = Nautilus(tmp_path, Schema({"tallest": Attribute("one", quorum=1)}))

    def top(value, at, who, **more):
        shell.observe(Claim("Everest", "tallest", value, at, who, **more))

    top("Kangchenjunga", "1850", "India")
    top("Kangchenjunga", "1856", "India", never=True)
    top("Everest", "1857", "India")
    top("Everest", "1987", "Desio")
    struck = [x for e in shell.log.events() for x in e.get("changes", ()) if x["what"] == "struck"]
    assert [x["value"] for x in struck] == ["Kangchenjunga"]
