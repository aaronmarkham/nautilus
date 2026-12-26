"""Regressions from the first review of framings and conditional claims."""

import pytest
from click.testing import CliRunner

from nautilus_memory import Attribute, Claim, Look, Nautilus, Schema, reconcile, survey
from nautilus_memory.cli import main

S = Schema({"has": Attribute("many"), "one": Attribute("one", quorum=1)})
RIVER = ("has", "a river")


def test_odd_punctuation_in_an_assumption_can_be_read_back(tmp_path):
    shell = Nautilus(tmp_path)
    for _ in range(2):
        shell.observe(Claim("t", "k", "v", "2020", "o", given={"hour": "noon. ."}))
    assert len(shell.surface("t").facts) == 1


def test_different_assumptions_never_share_an_address():
    one, two = (Claim("t", "k", "v", "2020", "o", given=g, observed_at="2020")
                for g in ({"a": "x and b is y"}, {"a": "x", "b": "y"}))
    assert one.id != two.id
    assert len(reconcile([one, two], S).facts) == 2


def test_a_look_that_could_not_see_adds_no_support():
    looks = [Look({"m": "1", "h": h}, [RIVER]) for h in "12"]
    before = survey(looks, S).findings[0]
    after = survey(looks + [Look({"m": "2"})], S).findings[0]
    assert before.label == after.label == ((("m", "1"),),)
    assert after.standing == "conditional" and len(after.blind) == 1


def test_a_narrower_known_condition_is_not_ended_by_a_broader_one(tmp_path):
    shell = Nautilus(tmp_path, S)
    shell.observe(Claim("t", "one", "open", "2025", "o", given={"a": "1", "b": "1"}))
    looks = [Look({"a": a, "b": b}, [("one", "open" if a == "1" else "shut")]) for a in "12" for b in "12"]
    claims = survey(looks, S).claims("t", "2026", "o", shell.surface("t").facts)
    assert not [c for c in claims if c.ended]


def test_untried_is_bounded():
    looks = [Look({f"a{i}": v for i in range(12)}, [RIVER]) for v in "123"]
    assert len(survey(looks, S).untried(limit=5)) == 5


def test_a_repeated_assumption_on_the_command_line_is_refused(tmp_path):
    Nautilus(tmp_path).observe(Claim("t", "k", "v", "2020", "o"))
    for again in ("a=2", "A=2"):
        out = CliRunner().invoke(main, ["--store", str(tmp_path), "as-of", "t", "2021",
                                        "--given", "a=1", "--given", again])
        assert out.exit_code != 0 and "one value" in out.output


def test_an_assumption_cannot_forge_lines(tmp_path):
    shell = Nautilus(tmp_path)
    shell.observe(Claim("t", "k", "v", "2020", "o", given={"a": "x\x1b[2K"}))
    assert "\x1b" not in shell.surface("t").text() + shell.as_of("t", "2021").text()
    result = survey([Look({"a": "1"}, [("has", "x\nCore: y")])], S)
    assert "\nCore: y" not in result.text()
