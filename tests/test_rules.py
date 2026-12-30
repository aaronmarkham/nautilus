import json
import os
import shutil
import time
from pathlib import Path

import pytest
from click.testing import CliRunner

from nautilus_memory import Attribute, Claim, Nautilus, Schema, rules
from nautilus_memory.cli import main
from nautilus_memory.reconcile import reconcile
from nautilus_memory.shell import SchemaMismatch

LIVE = Path(__file__).resolve().parents[1] / "examples" / "live"
ONE = Schema({"size": Attribute("one"), "has": Attribute("many")})


def c(value, at, who, key="size"):
    return Claim("Queue", key, value, at, who, observed_at=at)


def facts(shell, key="size"):
    return {(f.value, f.end, f.contested) for f in reconcile(shell.claims("Queue"), shell.schema).facts if f.key == key}


def put(root, said):
    (Path(root) / rules.FILE).write_text(said, "utf-8")


@pytest.fixture
def root(tmp_path):
    Nautilus(tmp_path, ONE).observe([c("1", "2020", "ann"), c("2", "2021", "bob")])
    return tmp_path


DISPUTED = {("1", None, True), ("2", None, True)}
REPLACED = {("1", "2021", False), ("2", None, False)}


def test_a_change_applies_when_the_store_is_opened_and_goes_when_it_is_taken_out(root):
    assert facts(Nautilus(root)) == DISPUTED
    put(root, "everything:\n  quorum: 1\n")
    shell = Nautilus(root)
    assert facts(shell) == REPLACED
    assert [f.value for f in shell.surface("Queue").facts] == ["2"]     # the layers too
    changed = [e for e in shell.log.events() if e["type"] == "rules_changed"]
    assert [e.get("file") for e in changed] == ["nautilus.yaml"] and shell.log.intact()
    Nautilus(root)
    assert len([e for e in shell.log.events() if e["type"] == "rules_changed"]) == 1    # nothing new, nothing done
    (root / rules.FILE).unlink()
    assert facts(Nautilus(root)) == DISPUTED


def test_a_key_beats_a_pattern_which_beats_everything(tmp_path):
    put(tmp_path, """
everything: {quorum: 5, holds: one}
keys:
  "Read  TIMEOUT": {quorum: 1}
  "*timeout*": {quorum: 3, fresh_for: 30 days}
  "*timeout": {fresh_for: evergreen}
""")
    s = Nautilus(tmp_path).schema
    got = {k: (s.attribute(k).quorum, s.attribute(k).fresh_for) for k in ("read timeout", "idle timeout", "timeout in days", "size")}
    assert got == {"read timeout": (1, "evergreen"), "idle timeout": (3, "evergreen"), "timeout in days": (3, 30), "size": (5, 90)}
    assert s.attribute("anything").holds == "one" and s.declared("anything")


def test_only_what_the_file_says_changes(root):
    put(root, "keys:\n  size: {quorum: 1}\n")
    a = Nautilus(root).schema.attribute("size")
    assert (a.holds, a.quorum) == ("one", 1)


def test_nothing_declared_since_is_lost_and_the_file_keeps_the_last_word(root):
    put(root, "keys:\n  size: {quorum: 1}\n  new: {quorum: 4}\n")
    shell = Nautilus(root)
    shell.migrate(lambda now: Schema({**now.attributes, "new": Attribute("one", quorum=1), "size": Attribute("one", quorum=3)}))
    assert (shell.schema.attribute("new").holds, shell.schema.attribute("new").quorum) == ("one", 4)
    assert shell.schema.attribute("size").quorum == 1
    (root / rules.FILE).unlink()
    shell = Nautilus(root)
    assert (shell.schema.attribute("new").quorum, shell.schema.attribute("size").quorum) == (1, 3)


def test_a_program_that_names_its_schema_can_still_be_overruled(root):
    put(root, "everything: {quorum: 1}\n")
    for _ in range(2):
        assert facts(Nautilus(root, ONE)) == REPLACED
    with pytest.raises(SchemaMismatch):
        Nautilus(root, Schema({"size": Attribute("many")}))


def test_a_store_that_is_already_open_judges_by_what_was_last_applied(root):
    shell = Nautilus(root)
    put(root, "everything: {quorum: 1}\n")
    Nautilus(root)
    shell.observe(c("3", "2022", "cat"))
    assert ("3", None, False) in facts(shell)


@pytest.mark.parametrize("said, why", [
    ("everything: {quorom: 1}", "everything: unknown setting 'quorom'; use holds, quorum"),
    ("keys: {size: {quorum: two}}", "'size': quorum must be a whole number from 1, got 'two'"),
    ("keys: {size: {quorum: 0}}", "'size': quorum must be a whole number from 1, got 0"),
    ("keys: {size: {quorum: yes}}", "'size': quorum must be a whole number"),
    ("keys: {size: {holds: [one]}}", "'size': holds should be a single value, not a list"),
    ("keys: {size: {normalize: [text]}}", "'size': normalize should be a single value, not a list"),
    ("keys: {size: {fresh_for: 3 weeks}}", "'size': fresh_for must be 0 to 36500 days or 'evergreen', got '3 weeks'"),
    ("keys: {size: 2}", "'size' should have settings under it, not 2"),
    ("keys: {yes: {quorum: 1}}", "the key True should be text; put it in quotes"),
    ("keys: {size: {quorum: 1}, SIZE: {quorum: 2}}", "the key 'SIZE' is there twice"),
    ("everything:\n  quorum: 1\n  quorum: 2", "line 3: 'quorum' is there twice"),
    ("size: {quorum: 1}", "unknown section 'size'; use 'everything' and 'keys'"),
    ("- quorum", "the file should have settings under it"),
    ("keys:\n  size: {quorum: 1", "line 2: "),
    ("everything: !!python/object/apply:os.system [echo]", "line 1: could not determine a constructor"),
])
def test_a_mistake_is_one_clear_line_and_nothing_is_applied(root, said, why):
    put(root, "everything: {quorum: 1}\n")
    Nautilus(root)
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file() and p.name != rules.FILE}
    put(root, said)
    with pytest.raises(ValueError) as e:
        Nautilus(root)
    assert why in str(e.value) and str(e.value).startswith("nautilus.yaml") and "\n" not in str(e.value)
    assert {p: p.read_bytes() for p in before} == before
    out = CliRunner().invoke(main, ["--store", str(root), "surface", "Queue"])
    assert out.exit_code == 1 and out.output.startswith("Error: nautilus.yaml")


@pytest.mark.parametrize("said", ["", "# nothing\n", "everything:\nkeys:\n", "everything:\n  # quorum: 1\nkeys:\n  size:\n"])
def test_a_file_with_nothing_in_it_changes_nothing(root, said):
    put(root, said)
    shell = Nautilus(root)
    assert facts(shell) == DISPUTED and "rules_changed" not in [e["type"] for e in shell.log.events()]


def test_a_small_file_that_nests_a_huge_value_is_refused_at_once(root):
    rows = ["&a0 [x,x,x,x,x,x,x,x,x,x]"] + [f"&a{n} [{','.join([f'*a{n - 1}'] * 10)}]" for n in range(1, 12)]
    for said in (f"everything: {{quorum: [{', '.join(rows)}]}}", f"everything: [{', '.join(rows)}]"):
        put(root, said + "\n")
        with pytest.raises(ValueError) as e:
            Nautilus(root)
        assert len(str(e.value)) < 300


def test_the_starter_changes_nothing_until_a_line_is_uncommented(root):
    run = lambda *a: CliRunner().invoke(main, ["--store", str(root), "rules", *a])  # noqa: E731
    assert "size: holds one, quorum 2\n" in run().output
    assert run("--init").exit_code == 0
    assert facts(Nautilus(root)) == DISPUTED
    said = (root / rules.FILE).read_text("utf-8")
    for line in ('  # "size":\n', "  #   holds: one\n  #   quorum: 2\n"):
        assert said.count(line) == 1
        said = said.replace(line, line.replace("# ", "", line.count("# ")).replace("quorum: 2", "quorum: 1"))
    put(root, said)
    assert facts(Nautilus(root)) == REPLACED
    assert "size: holds one*, quorum 1*\n" in run().output
    again = run("--init")
    assert again.exit_code == 1 and "there already" in again.output


def test_the_same_feed_comes_out_differently_under_another_rule(tmp_path):
    said = (LIVE / "rules.yaml").read_text("utf-8")
    two = tmp_path / "two.yaml"
    two.write_text(said.replace("quorum: 1", "quorum: 2"), "utf-8")
    out = {}
    for name, file in (("1", LIVE / "rules.yaml"), ("2", two)):
        done = CliRunner().invoke(main, ["--store", str(tmp_path / name), "observe", "--live", "--rules", str(file), str(LIVE / "claims.jsonl")])
        assert done.exit_code == 0, done.output
        shell = Nautilus(tmp_path / name)
        out[name] = {(f.value, f.end, f.contested) for f in reconcile(shell.claims("Queue service"), shell.schema).facts
                     if f.key == "default retention"}
    assert out["1"] == {("4 days", "2025-09-01", False), ("14 days", None, False)}
    assert out["2"] == {("4 days", None, True), ("14 days", None, True)}


def test_using_a_file_keeps_the_one_that_was_there_and_checks_the_new_one_first(root, tmp_path_factory):
    new = tmp_path_factory.mktemp("rules") / "r.yaml"
    use = lambda: CliRunner().invoke(main, ["--store", str(root), "rules", "--use", str(new)])  # noqa: E731
    put(root, "everything: {quorum: 3}\n")
    new.write_text("everything: {quorum: none}\n", "utf-8")
    assert use().exit_code == 1 and Nautilus(root).schema.attribute("x").quorum == 3
    new.write_text("everything: {quorum: 1}\n", "utf-8")
    assert use().exit_code == 0 and facts(Nautilus(root)) == REPLACED
    assert (root / "nautilus.yaml.old").read_text("utf-8") == "everything: {quorum: 3}\n"
    use()   # the same again
    assert (root / "nautilus.yaml.old").read_text("utf-8") == "everything: {quorum: 3}\n"


def test_a_schema_survives_being_written_down(root):
    put(root, "everything: {resistance: 0.29}\nkeys: {'a*': {holds: one}}\n")
    s = Nautilus(root).schema
    assert Schema.from_dict(json.loads(json.dumps(s.to_dict()))).to_dict() == s.to_dict()
    assert "overrides" not in ONE.to_dict()     # a store without a file looks as it always did


def test_a_store_moved_with_its_file_behaves_the_same(root, tmp_path_factory):
    put(root, "everything: {quorum: 1}\n")
    Nautilus(root)
    there = tmp_path_factory.mktemp("x") / "copy"
    shutil.copytree(root, there)
    assert facts(Nautilus(there)) == REPLACED


def test_setting_a_schema_says_what_the_file_still_decides(root, tmp_path_factory):
    put(root, "keys: {size: {quorum: 1}}\n")
    new = tmp_path_factory.mktemp("s") / "s.json"
    new.write_text(json.dumps({"attributes": {"size": {"quorum": 2}, "has": {}}}), "utf-8")
    out = CliRunner().invoke(main, ["--store", str(root), "schema", str(new)])
    assert out.exit_code == 0 and "nautilus.yaml has the last word on size\n" in out.output


def test_an_older_version_does_not_leave_layers_that_nobody_repairs(root):
    put(root, "everything: {quorum: 1}")
    Nautilus(root)
    raw = json.loads((root / "nautilus-schema.json").read_text("utf-8"))
    assert raw["rules"] >= 14       # a version from before there were rules files rebuilds, says so, and we rebuild after it


def test_a_change_that_was_killed_half_way_is_finished_or_undone_by_the_next(tmp_path, monkeypatch):
    shell = Nautilus(tmp_path, ONE)
    places = ["A", "B", "C", "D"]
    for p in places:
        shell.observe([Claim(p, "size", "1", "2020", "ann"), Claim(p, "size", "2", "2021", "bob")])

    class Killed(BaseException):
        pass

    def values():
        s = Nautilus(tmp_path)
        return [sorted(f.value for f in s.surface(p).facts) for p in places]
    was, real = values(), Nautilus._move
    for undone in (True, False):
        moved = []

        def move(self, entity, old):
            if len(moved) == 2:
                raise Killed
            moved.append(entity)
            real(self, entity, old)
        put(tmp_path, "everything: {quorum: 1}")
        with monkeypatch.context() as m:
            m.setattr(Nautilus, "_move", move)
            with pytest.raises(Killed):
                Nautilus(tmp_path)
        if undone:
            (tmp_path / rules.FILE).unlink()
        assert values() == (was if undone else [["2"]] * 4)


@pytest.mark.parametrize("name", ["a\u2028  \"*\": {quorum: 1}\u2028  #", "bell\u007f", "nel\u0085x: 1", "quote\"s \\ 'here'", "select *",
                                  "\n*: {quorum: 1}", "tab\there", "# no", "é 山 🐚", "a" * 300])
def test_a_name_cannot_put_settings_into_the_starter_file(tmp_path, name):
    shell = Nautilus(tmp_path)
    shell.observe(Claim("Queue", name, "x", "2025", "stranger"))
    said = rules.starter(shell.schema, [c.key for c in shell.claims("Queue")])
    put(tmp_path, said)
    assert Nautilus(tmp_path).schema.overrides == ()
    # And uncommenting it changes that key, and no other.
    key = shell.claims("Queue")[0].key
    put(tmp_path, f"keys: {{{rules._quoted(key)}: {{quorum: 5}}}}")
    schema = Nautilus(tmp_path).schema
    assert schema.attribute(key).quorum == 5 and schema.attribute("select count").quorum == schema.attribute("other").quorum == 2


def test_a_star_can_be_only_a_star(tmp_path):
    put(tmp_path, r"""keys: {'select \*': {quorum: 3}, "drop *": {quorum: 4}, "＊": {quorum: 7}}""")
    schema = Nautilus(tmp_path).schema
    assert [schema.attribute(k).quorum for k in ("select *", "select count", "drop x")] == [3, 7, 7]   # the full-width one is a pattern


def test_there_is_always_a_file_while_a_new_one_goes_in(root, tmp_path_factory, monkeypatch):
    new = tmp_path_factory.mktemp("new") / "r.yaml"
    put(root, "everything: {quorum: 1}")
    assert facts(Nautilus(root)) == REPLACED
    new.write_text("everything: {quorum: 1, fresh_for: 5}", "utf-8")
    real = Path.write_bytes

    def full(self, data):
        if self.name.startswith(rules.FILE):
            assert facts(Nautilus(root)) == REPLACED
            raise OSError(28, "No space left on device")
        return real(self, data)
    with monkeypatch.context() as m:
        m.setattr(Path, "write_bytes", full)
        with pytest.raises(OSError):
            rules.install(new, root)
    assert facts(Nautilus(root)) == REPLACED and [p.name for p in root.glob("*.yaml*")] == [rules.FILE]
    for n in (5, 6, 7):
        new.write_text(f"everything: {{quorum: {n}}}", "utf-8")
        rules.install(new, root)
    kept = {p.name: p.read_text("utf-8") for p in root.glob("*.old*")}
    assert "quorum: 1" in kept["nautilus.yaml.old"] and "quorum: 5" in kept["nautilus.yaml.old.2"] and len(kept) == 3


def test_rules_are_read_once(root, tmp_path_factory, monkeypatch):
    source, reads, real = tmp_path_factory.mktemp("s") / "r.yaml", [], rules._read
    source.write_text("everything: {quorum: 1}", "utf-8")

    def once(path):     # like a pipe: there is nothing left the second time
        out = real(path)
        source.write_bytes(b"")
        reads.append(path)
        return out
    monkeypatch.setattr(rules, "_read", once)
    rules.install(source, root)
    assert (root / rules.FILE).read_text("utf-8") == "everything: {quorum: 1}" and len(reads) == 1


@pytest.mark.parametrize("said", ["quorum: 010", "fresh_for: 1:30", "quorum: 0x2", "quorum: 0b10", "quorum: 1_0", "resistance: 1:30.5"])
def test_numbers_that_are_not_what_they_look_like_are_refused(tmp_path, said):
    put(tmp_path, f"everything: {{{said}}}")
    with pytest.raises(ValueError, match="nautilus.yaml"):
        Nautilus(tmp_path)


def test_a_value_that_unfolds_is_not_written_out(tmp_path):
    lines = ["everything:", "  - &a0 [x,x,x,x,x,x,x,x,x,x]"]
    lines += [f"  - &a{n} [{','.join([f'*a{n - 1}'] * 10)}]" for n in range(1, 30)]
    put(tmp_path, "\n".join(lines))
    begun = time.monotonic()
    with pytest.raises(ValueError, match="should have settings"):
        Nautilus(tmp_path)
    assert time.monotonic() - begun < 2


@pytest.mark.skipif(os.name != "posix", reason="links need rights on Windows")
def test_a_broken_link_is_a_mistake_and_not_no_file(root):
    (root / rules.FILE).symlink_to("/nowhere/rules.yaml")
    with pytest.raises(ValueError, match="can't be read"):
        Nautilus(root)


def test_the_command_shows_all_of_it_and_names_that_fit_nothing(root):
    put(root, "everything: {fresh_for: 5, resistance: 0}\nkeys: {sise: {quorum: 1}, 'si*': {quorum: 2}}")
    said = CliRunner().invoke(main, ["--store", str(root), "rules"]).output
    assert "anything else: holds many, quorum 2, resistance 0*, fresh_for 5*" in said
    assert "nothing in this store is called 'sise' yet" in said and "'si*'" not in said
