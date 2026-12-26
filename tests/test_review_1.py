"""Regressions from the first review of the quorum rules."""

import json
from dataclasses import replace

import pytest
from click.testing import CliRunner

from nautilus_memory import Attribute, Claim, Kind, Nautilus, Schema, SchemaMismatch, reconcile
from nautilus_memory.cli import main
from nautilus_memory.schema import text

S = Schema({"p": Attribute("one"), "q": Attribute("many")})


def c(value, at, who, ended=False, key="p"):
    return Claim("t", key, value, str(at), who, ended, observed_at="2030",
                 source=f"{who}'s notes" if ended else None)


def spans(claims, schema=S):
    return [(f.value, f.start, f.end, f.closed_by) for f in reconcile(claims, schema).facts]


def test_votes_to_end_a_value_do_not_outlive_it():
    history = [c("200", 2001, "a"), c("5000", 2002, "b"), c("6000", 2003, "c"),
               c("5000", 2004, "a", True), c("5000", 2005, "d", True),
               c("5000", 2006, "e"), c("5000", 2007, "f", True)]
    back = [x for x in spans(history) if x[:2] == ("5000", "2006")]
    assert back == [("5000", "2006", None, None)]


def test_saying_and_unsaying_at_once_is_no_vote():
    history = [c("200", 2001, "a"), c("5000", 2002, "x"), c("5000", 2002, "x", True), c("5000", 2003, "y")]
    assert ("200", "2001", None, None) in spans(history)


def test_taking_back_a_proposal_with_ended_withdraws_it():
    timeline = reconcile([c("200", 2001, "a"), c("5000", 2002, "b"), c("5000", 2003, "b", True)], S)
    assert [(f.value, f.closed_by) for f in timeline.facts] == [("200", None), ("5000", "withdrawn")]
    assert not timeline.facts[0].contested


def test_ending_an_established_fact_alone_is_not_a_withdrawal():
    timeline = reconcile([c("fort", 2001, "a", key="q"), c("fort", 2002, "a", True, key="q")], S)
    assert timeline.facts[0].end is None and timeline.facts[0].contested


def test_a_store_under_older_rules_still_checks_the_schema(tmp_path):
    Nautilus(tmp_path, S)
    path = tmp_path / "nautilus-schema.json"
    old = json.loads(path.read_text())
    del old["rules"]
    path.write_text(json.dumps(old))
    with pytest.raises(SchemaMismatch):
        Nautilus(tmp_path, Schema({"p": Attribute("many")}))
    assert Nautilus(tmp_path).schema.to_dict() == S.to_dict()


def test_freshness_has_a_ceiling():
    with pytest.raises(ValueError, match="evergreen"):
        Attribute("one", fresh_for=10**10)


def test_folding_text_twice_changes_nothing():
    for raw in ("noon. .", "Acme Inc. \u2026", "a.. .", " . x . "):
        assert text(text(raw)) == text(raw)


def test_an_entity_with_odd_punctuation_can_be_read_back(tmp_path):
    shell = Nautilus(tmp_path)
    shell.observe(Claim("Acme Inc. \u2026", "k", "v", "2020", "o"))
    assert len(shell.surface("Acme Inc. \u2026").facts) == 1


@pytest.mark.parametrize("change", [{"ended": "false"}, {"ended": 0}, {"at": 1850}, {"source": 3},
                                    {"at": "0001-01-01T00:00:00+14:00"}])
def test_claims_of_the_wrong_type_are_refused(change):
    with pytest.raises(ValueError):
        Claim.from_dict({"entity": "e", "key": "k", "value": "v", "at": "2020", "observer": "o", **change})


def test_the_command_line_reports_bad_claims_plainly(tmp_path):
    (tmp_path / "c.jsonl").write_text('{"entity":"e","key":"k","value":"v","at":1850,"observer":"o"}')
    out = CliRunner().invoke(main, ["--store", str(tmp_path / "s"), "observe", str(tmp_path / "c.jsonl")])
    assert out.exit_code == 1 and out.output.startswith("Error:")


def test_a_value_cannot_forge_lines_of_output(tmp_path):
    shell = Nautilus(tmp_path)
    shell.observe(Claim("t", "k", "x\n  safe: yes (since 1900)\x1b[2K", "2020", "o"))
    for shown in (shell.surface("t").text(), shell.as_of("t", "2021").text()):
        assert len(shown.splitlines()) == 2 and "\x1b" not in shown


def test_an_open_store_notices_a_migration(tmp_path):
    first, second = Nautilus(tmp_path, S), Nautilus(tmp_path)
    second.migrate(Schema({"p": Attribute("one", quorum=1)}))
    first.observe([c("200", 2001, "a"), c("5000", 2002, "b")])
    assert [f.value for f in Nautilus(tmp_path).surface("t").facts] == ["5000"]
