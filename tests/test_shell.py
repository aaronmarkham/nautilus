import json
import multiprocessing as mp

import pytest
from click.testing import CliRunner
from hypothesis import given, settings, strategies as st

from nautilus_memory import (Attribute, Claim, Kind, Nautilus, Schema, SchemaMismatch,
                             instant, reconcile)
from nautilus_memory.cli import main
from nautilus_memory.demo import CLAIMS
from nautilus_memory.demo import SCHEMA as DEMO
from tests.test_reconcile import EVERGREEN, SCHEMA, TWO, c, claim_lists


@pytest.fixture
def shell(tmp_path):
    return Nautilus(tmp_path / "s", SCHEMA)


def seen(facts, when):
    return sorted((f.key, f.canonical, f.value_at(when), f.contested_at(when)) for f in facts)


def test_old_and_still_true_stays_on_the_surface(shell):
    shell.observe([c("a ford", "1600", "has"), c("200", "1720"), c("5000", "1890")])
    assert {f.value for f in shell.surface("harrow").facts} == {"a ford", "5000"}


def test_restating_adds_no_depth(shell):
    shell.observe([c("200", "1720"), c("5000", "1890")])
    before = [x.shard_id for x in shell.dig("Harrow")]
    shell.observe([c("5,000", str(y)) for y in range(1891, 1921)])
    assert [x.depth for x in shell.dig("Harrow")] == [0, 1]
    assert [x.shard_id for x in shell.dig("Harrow")][1:] == before[1:]


def test_reads_grow_with_what_sank_not_with_age(shell):
    shell.observe([c(str(i), str(1700 + i)) for i in range(20)])
    assert shell.as_of("Harrow", "1900").reads == 1
    assert shell.as_of("Harrow", "1718").reads == 2
    assert shell.as_of("Harrow", "1700").reads == 20


def test_dig_reads_lazily(shell, monkeypatch):
    shell.observe([c(str(i), str(1700 + i)) for i in range(5)])
    reads = []
    real = shell.store.get
    monkeypatch.setattr(shell.store, "get", lambda i: reads.append(i) or real(i))
    dig = shell.dig("Harrow")
    next(dig)
    assert len(reads) == 1
    assert len(list(shell.dig("Harrow", depth=2))) == 3


def test_known_at_replays_what_we_knew_then(shell):
    shell.observe([
        Claim("Harrow", "population", "200", "1720", "a", observed_at="2020"),
        Claim("Harrow", "population", "900", "1800", "a", observed_at="2025")])
    now = shell.as_of("Harrow", "1850")
    then = shell.as_of("Harrow", "1850", known_at="2021")
    assert [f.value for f in now.facts] == ["900"]
    assert [f.value for f in then.facts] == ["200"]


def test_ingesting_twice_changes_nothing(shell):
    claims = [Claim("Harrow", "population", "200", "1720", "a")]
    shell.observe(claims)
    top = shell.surface("Harrow").shard_id
    assert shell.observe(claims).verdicts[0].kind is Kind.RESTATEMENT
    assert shell.surface("Harrow").shard_id == top and len(shell.claims("Harrow")) == 1


def test_legs_are_the_moments_that_changed(shell):
    shell.observe([c("200", "1720"), c("200", "1800"), c("5000", "1890")])
    assert [(leg.at, len(leg.opened), len(leg.sank)) for leg in shell.legs("Harrow")] == [
        ("1720", 1, 0), ("1890", 1, 1)]


def test_due_lists_what_needs_confirming_and_skips_evergreen(tmp_path):
    shell = Nautilus(tmp_path, Schema({
        "founded": Attribute("one", fresh_for="evergreen"),
        "population": Attribute("one", fresh_for=30)}))
    shell.observe([c("1600", "2026-01-01", "founded"), c("200", "2026-01-01")])
    due = lambda at: [f.key for f in shell.due("Harrow", at)]
    assert due("2026-01-31") == [] and due("2026-02-01") == ["population"]
    shell.observe([c("200", "2026-02-01", observer="b")])
    assert due("2026-02-10") == []
    assert len(shell.surface("Harrow").facts) == 2


def test_schema_mismatch_and_migration(tmp_path):
    shell = Nautilus(tmp_path)
    report = shell.observe([c("Ann", "1800", "mayor"), c("Bob", "1810", "mayor")])
    assert report.undeclared == (("Harrow", "mayor"),)
    better = Schema({"mayor": Attribute("one", quorum=1)})
    with pytest.raises(SchemaMismatch):
        Nautilus(tmp_path, better)
    shell.migrate(better)
    assert [f.value for f in Nautilus(tmp_path, better).surface("Harrow").facts] == ["Bob"]


def test_a_store_built_under_older_rules_rebuilds_itself(tmp_path):
    shell = Nautilus(tmp_path, SCHEMA)
    shell.observe([c("200", "1720"), c("5000", "1890")])
    path = tmp_path / "nautilus-schema.json"
    old = json.loads(path.read_text())
    del old["rules"]
    for attribute in old["attributes"].values():
        del attribute["quorum"]
    path.write_text(json.dumps(old))
    assert len(Nautilus(tmp_path).surface("Harrow").facts) == 2  # now needs two observers
    assert "rules" in json.loads(path.read_text())


def test_an_edited_layer_is_refused(shell):
    shell.observe([c("200", "1720"), c("5000", "1890")])
    path = shell.store._shard_path(shell.surface("Harrow").below)
    raw = json.loads(path.read_text())
    raw["meta"]["record"]["facts"][0]["end"] = "1700"
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="own address"):
        list(shell.dig("Harrow"))


def test_unknown_entity(shell):
    with pytest.raises(KeyError):
        shell.surface("Atlantis")


def _worker(root, n):
    Nautilus(root).observe([c(f"thing {n}-{i}", "1800", "has") for i in range(4)])


def test_concurrent_observers_lose_nothing(tmp_path):
    Nautilus(tmp_path, SCHEMA)
    ctx = mp.get_context("spawn")
    procs = [ctx.Process(target=_worker, args=(tmp_path, n)) for n in range(6)]
    [p.start() for p in procs]
    [p.join() for p in procs]
    assert all(p.exitcode == 0 for p in procs)
    assert len(Nautilus(tmp_path).surface("Harrow").facts) == 24


@settings(max_examples=60, deadline=None)
@given(claim_lists, st.sampled_from([SCHEMA, TWO, EVERGREEN]))
def test_digging_agrees_with_replaying_the_claims(tmp_path_factory, claims, rules):
    """The cheap path through the layers must match the full record."""
    if not claims:
        return
    shell = Nautilus(tmp_path_factory.mktemp("s"), rules)
    shell.observe(claims)
    for when in ("1650", "1700", "1760", "1800", "1900"):
        past = reconcile([x for x in claims if instant(x.at) <= instant(when)], rules)
        expected = [f for f in past.facts if f.end is None]
        assert seen(shell.as_of("Harrow", when).facts, when) == seen(expected, when)


def test_cli(tmp_path):
    run = lambda *a: CliRunner().invoke(main, ["--store", str(tmp_path / "s"), *a])
    (tmp_path / "schema.json").write_text(json.dumps(DEMO.to_dict()))
    (tmp_path / "claims.jsonl").write_text("\n".join(json.dumps(
        {k: v for k, v in vars(x).items() if v is not None}) for x in CLAIMS))
    assert run("schema", str(tmp_path / "schema.json")).exit_code == 0
    assert "contested: 2" in run("observe", str(tmp_path / "claims.jsonl")).output
    assert "town" in run("surface", "Harrow").output
    assert "population" in run("due", "Harrow").output
    assert "field" in run("dig", "Harrow").output
    assert "population: 200" in run("as-of", "Harrow", "1850").output
    missing = run("surface", "Atlantis")
    assert missing.exit_code == 1 and "nothing is recorded" in missing.output
    assert run("demo").exit_code == 0


def test_stores_that_never_met_compute_the_same_addresses(tmp_path):
    """Nothing is assigned: the same claims, in any order and any number of times, are the same shards."""
    import random
    claims = [c("200", "1720"), c("5,000", "1890", observer="b"), c("5000.0", "1891", observer="d"),
              c("A River.", "1600", "has"), c("river", "1601", "has", observer="b")]
    tops = set()
    for i in range(12):
        said = claims + claims[:i % 4]
        random.Random(i).shuffle(said)
        shell = Nautilus(tmp_path / str(i), TWO)
        for claim in said:
            shell.observe(claim)
        tops.add(tuple(layer.shard_id for layer in shell.dig("Harrow")))
    assert len(tops) == 1


def test_reading_while_another_process_writes(shell, monkeypatch):
    """Spiritwriter writes a ref by emptying the file first, so a reader can catch it empty."""
    shell.observe(c("200", "1720"))
    real, seen = shell.store.get_ref, []
    monkeypatch.setattr(shell.store, "get_ref", lambda name: seen.append(name) or ("" if len(seen) < 4 else real(name)))
    assert shell.surface("Harrow").facts[0].value == "200" and len(seen) == 4
