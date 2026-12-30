import json
import re
import subprocess
from dataclasses import replace

import pytest
from click.testing import CliRunner

import nautilus_memory.ask as ask_module
from nautilus_memory import Attribute, Claim, Nautilus, Schema
from nautilus_memory.ask import AskFailed, Library, Page, _cut, _overruled, around, ask, claude, command, fitted, on_page, pick, plain, refresh, reply, sections
from nautilus_memory.cli import main
from nautilus_memory.reconcile import reconcile

RULES = "# Rules (old)\n\nRules use the **UTC** time zone.\nA rule can have 5 targets."
SCHEDULER = "# Scheduler\n\n## Time zones\n\nScheduler runs in [the time zone](https://x) you pick.\n"
Q = "How do I run it at 9am local time?"


class Docs:
    def __init__(self, pages):
        self.pages, self.reads = pages, []

    def search(self, phrase):
        return [{"title": f"{name} | AWS Docs", "url": f"https://docs.example/{name}", "context": (body or "")[:80]}
                for name, body in self.pages.items()]

    def read(self, url):
        self.reads.append(url)
        body = self.pages[url.rsplit("/", 1)[1]]
        if body is None:
            raise AskFailed("not_found")
        return body


def fact(key, value, quote, **given):
    return {"key": key, "value": value, "quote": quote, "given": given}


class Reader:
    """A model that says what it is told to."""

    def __init__(self, facts, rulings=(), answer=None):
        self.facts, self.rulings, self.answer, self.seen = facts, rulings, answer, []

    def __call__(self, prompt):
        self.seen.append(prompt)
        if prompt.startswith("Someone"):
            return json.dumps({"title": "Local schedule", "searches": ["time zone", "schedule"],
                               "keys": [{"key": "time zone", "one": True}, {"key": "targets", "one": True}]})
        if prompt.startswith("Pick"):
            return '{"read": [2, 1]}'
        if prompt.startswith("You are taking"):
            return "Here you are:\n```json\n" + json.dumps({"facts": self.facts[prompt.split('The page is "')[1].split('"')[0]]}) + "\n```"
        if prompt.startswith("Pages"):
            ids = {line.split(": ", 1)[1]: int(line.split()[1][:-1]) for line in prompt.splitlines() if line.startswith("Statement")}
            return json.dumps({"rulings": [{**r, "id": ids[r["id"]], **({"same_as": ids[r["same_as"]]} if "same_as" in r else {})}
                                           for r in self.rulings]})
        listed = [line for line in prompt.splitlines() if line.startswith("[")]
        return json.dumps(self.answer or {"answer": [{"text": "It depends.", "facts": list(range(1, len(listed) + 1))},
                                                     {"text": "Trust me.", "facts": []}, {"text": "Also this.", "facts": [99]}]})


FACTS = {"rules": [fact("time zone", "UTC", "Rules use the UTC time zone"), fact("targets", "5", "A rule can have 5 targets")],
         "scheduler": [fact("time zone", "the one you pick", "Scheduler runs in the time zone you pick"),
                       fact("targets", "500", "Scheduler can have 500 targets")]}
SETTLED = [{"id": "UTC", "given": {"using": "rules"}, "because": "# Rules (old)"},
           {"id": "the one you pick", "given": {"using": "Scheduler"}, "because": "Scheduler runs in"}]


def now(shell, place="Local schedule"):
    return {(f.key, f.value, dict(f.given).get("using", ""), f.contested)
            for f in reconcile(shell.claims(place), shell.schema).facts if f.end is None}


def test_pages_that_disagree_are_read_again_and_both_turn_out_right(tmp_path):
    shell, reader = Nautilus(tmp_path), Reader(FACTS, SETTLED)
    out = ask(shell, Q, reader, Docs({"rules": RULES, "scheduler": SCHEDULER}), today="2026-12-28")
    assert now(shell) == {("time zone", "UTC", "rules", False), ("time zone", "the one you pick", "scheduler", False),
                          ("targets", "5", "", False)}
    assert out.entity == "Local schedule" and out.text == "It depends. [1][2][3]"     # what cites nothing is left out
    kinds = [e["type"] for e in shell.log.events()]
    assert [k for k in kinds if k.startswith("ask_")] == [
        "ask_started", "ask_named", "ask_planned", "ask_searched", "ask_searched", "ask_chose", "ask_settling",
        "ask_answered", "ask_finished"]
    assert shell.log.intact()


def test_a_quote_that_is_not_on_the_page_is_refused(tmp_path):
    shell = Nautilus(tmp_path)
    ask(shell, Q, Reader(FACTS, SETTLED), Docs({"rules": RULES, "scheduler": SCHEDULER}))
    refused = [q for e in shell.log.events() for q in e.get("refused") or ()]
    assert [(q["key"], q["value"]) for q in refused] == [("targets", "500")]
    assert "500" not in {c.value for c in shell.claims("Local schedule")}


def test_every_fact_leads_back_to_its_quote_and_its_page(tmp_path):
    shell = Nautilus(tmp_path)
    ask(shell, Q, Reader(FACTS, SETTLED), Docs({"rules": RULES, "scheduler": SCHEDULER}))
    quoted = {q["claim"]: (e["url"], q["quote"]) for e in shell.log.events() if e["type"] == "facts_quoted" for q in e["quotes"]}
    pages = {e["url"]: tmp_path / "pages" / f"{e['sha256']}.md" for e in shell.log.events() if e["type"] == "page_read"}
    for c in shell.claims("Local schedule"):
        if not c.never:
            url, quote = quoted[c.id]
            assert url == c.source and plain(quote) in plain(pages[url].read_text("utf-8"))


def test_a_ruling_without_evidence_leaves_the_dispute_open(tmp_path):
    shell = Nautilus(tmp_path)
    made_up = [{"id": "UTC", "given": {"using": "rules"}, "because": "Rules are only for people who like UTC"}]
    ask(shell, Q, Reader(FACTS, made_up), Docs({"rules": RULES, "scheduler": SCHEDULER}))
    assert ("time zone", "UTC", "", True) in now(shell)


def test_the_same_thing_in_other_words_is_one_fact(tmp_path):
    shell = Nautilus(tmp_path)
    same = [{"id": "the one you pick", "same_as": "UTC"}]
    ask(shell, Q, Reader(FACTS, same), Docs({"rules": RULES, "scheduler": SCHEDULER}))
    (f,) = [f for f in reconcile(shell.claims("Local schedule"), shell.schema).facts if f.key == "time zone"]
    assert not f.contested and set(f.observers) == {"rules", "scheduler"}


def test_asking_again_later_buries_what_the_page_no_longer_says(tmp_path):
    shell, docs = Nautilus(tmp_path), Docs({"rules": RULES})
    old = {"rules": [FACTS["rules"][1]]}
    ask(shell, Q, Reader(old), docs, today="2026-12-28")
    docs.pages = {"new": "# New\nnothing here", "rules": RULES.replace("5 targets", "10 targets")}
    new = {"rules": [fact("targets", "10", "A rule can have 10 targets")], "new": []}
    ask(shell, " how do i run it at 9am local time?", Reader(new), docs, pages=1, today="2027-03-01")
    assert docs.reads[-1].endswith("/rules")        # what was read before is read again first
    facts = reconcile(shell.claims("Local schedule"), shell.schema).facts
    assert [(f.value, f.end) for f in facts if f.key == "targets"] == [("5", "2027-03-01"), ("10", None)]
    assert shell.entities() == ["local schedule"]


def test_a_page_that_cannot_be_read_does_not_stop_the_rest(tmp_path):
    shell = Nautilus(tmp_path)
    ask(shell, Q, Reader(FACTS), Docs({"rules": RULES, "scheduler": None}))
    assert [e["title"] for e in shell.log.events() if e["type"] == "page_failed"] == ["scheduler"]
    with pytest.raises(AskFailed, match="none of the pages"):
        ask(shell, "Something else?", Reader(FACTS), Docs({"rules": None}))
    assert shell.log.events()[-1]["type"] == "ask_failed"


def test_nothing_a_page_says_becomes_part_of_a_command(tmp_path):
    # The prompt goes in on standard input, whatever is in it.
    script = tmp_path / "m.py"
    script.write_text("import sys; print(len(sys.argv), len(sys.stdin.read()))")
    import sys
    assert command([sys.executable, str(script)])('"; rm -rf / $(x)').split() == ["1", "16"]


def test_a_reply_that_is_not_json_is_asked_for_once_more():
    said = iter(["Sorry, no.", '{"ok": 1}'])
    assert reply(lambda prompt: next(said), "x") == {"ok": 1}
    with pytest.raises(AskFailed, match="JSON"):
        reply(lambda prompt: "no", "x")


def test_a_long_page_keeps_whole_sections_and_the_ones_that_matter():
    dull = "".join(f"## Part {i}\n\n{'word ' * 300}\n" for i in range(20))
    page = "# Guide\n\nAbout.\n\n" + dull + "## Time zones\n\nPick a time zone:\n\n```\n# not a heading\nzone = here\n```\n"
    got = fitted(page, ["time zone"], 5000)
    assert len(got) < 5100 and got.startswith("# Guide") and "[…]" in got
    assert "Pick a time zone:\n\n```\n# not a heading\nzone = here\n```" in got
    assert "".join(sections(page)) == page
    assert around(page, "zone = here").startswith("## Time zones")


def test_the_command_prints_the_answer_and_what_it_rests_on(tmp_path, monkeypatch):
    monkeypatch.setattr("nautilus_memory.cli.Library", lambda server: Docs({"rules": RULES}))
    monkeypatch.setattr("nautilus_memory.cli.pick", lambda line, model: Reader(FACTS))
    out = CliRunner().invoke(main, ["--store", str(tmp_path), "ask", *Q.split()])
    assert out.exit_code == 0, out.output
    assert "It depends. [1][2]" in out.output and "targets: 5: rules" in out.output
    told = CliRunner().invoke(main, ["--store", str(tmp_path), "log"]).output
    assert "asked: How do I run it" in told and "read rules" in told


def test_the_server_is_spoken_to_as_mcp(monkeypatch):
    calls = []

    class Reply:
        headers = {"content-type": "text/event-stream", "mcp-session-id": "s1"}
        encoding = "utf-8"

        def __init__(self, sent):
            args = sent.get("params", {}).get("arguments", {})
            r = {"tools/list": {"tools": [{"name": "aws___read_documentation"}, {"name": "aws___search_documentation"}]}}.get(sent["method"], {})
            if sent["method"] == "tools/call":
                if "requests" in args:
                    at = args["requests"][0]["start_index"]
                    found = [{"content": "abcdef"[at:at + 3], "truncated": at == 0, "end_index": at + 3}]
                else:
                    found = [{"title": "T", "url": "https://a/b#c", "context": "x"}, {"title": "no", "url": "javascript:x"}]
                r = {"content": [{"type": "text", "text": json.dumps({"content": {"result": found}})}]}
            self.text = f"event: message\ndata: {json.dumps({'jsonrpc': '2.0', 'id': sent.get('id'), 'result': r})}\n\n"

        def raise_for_status(self):
            pass

    monkeypatch.setattr("requests.Session.post", lambda self, url, json, timeout: calls.append(json) or Reply(json))
    docs = Library("https://docs.example")
    assert docs.search("x") == [{"title": "T", "url": "https://a/b", "context": "x"}]
    assert docs.read("https://a/b") == "abcdef"
    assert [c["method"] for c in calls][:3] == ["initialize", "notifications/initialized", "tools/list"]


def test_not_being_signed_in_says_what_to_do(monkeypatch):
    from subprocess import CompletedProcess
    said = json.dumps({"is_error": True, "result": "Not logged in · Please run /login"})
    monkeypatch.setattr("nautilus_memory.ask._run", lambda argv, prompt: CompletedProcess(argv, 1, said, ""))
    with pytest.raises(AskFailed, match="claude auth login"):
        claude("sonnet")("x")


def test_a_file_of_claims_can_be_watched_coming_in(tmp_path):
    lines = [{"entity": "Queue", "key": "max size", "value": v, "at": at, "observer": who, "source": src, "quote": f"up to {v}", "note": "per  message"}
             for v, at, who, src in (("256 KB", "2024", "guide", "https://a/guide"), ("1 MB", "2025", "blog", None),
                                     ("1 MB", "2025", "reference", "https://a/ref"))]
    feed = tmp_path / "f.jsonl"
    feed.write_text("\n".join(map(json.dumps, lines)) + "\n\n", "utf-8")
    run = lambda *a: CliRunner().invoke(main, ["--store", str(tmp_path / "s"), "observe", str(feed), "--live", *a])  # noqa: E731
    assert "recorded: 3" in run("--one").output
    shell = Nautilus(tmp_path / "s")
    said = [[(c["what"], c["value"]) for c in e["changes"]] for e in shell.log.events() if e.get("changes")]
    assert said == [[("opened", "256 KB")], [("disputed", "256 KB"), ("opened", "1 MB"), ("disputed", "1 MB")],
                    [("sealed", "256 KB"), ("settled", "1 MB")]]
    quotes = {q["claim"]: q["quote"] for e in shell.log.events() if e["type"] == "facts_quoted" for q in e["quotes"]}
    assert [quotes[c.id] for c in shell.claims("Queue")] == ["up to 256 KB", "up to 1 MB", "up to 1 MB"]
    assert {q["note"] for e in shell.log.events() if e["type"] == "facts_quoted" for q in e["quotes"]} == {"per message"}
    feed.write_text('{"entity": "Queue"}\n', "utf-8")
    assert "line 1:" in run().output


def test_asking_does_not_change_the_rules_for_what_others_know(tmp_path):
    shell = Nautilus(tmp_path)
    shell.observe([Claim("Harrow", "targets", "a", "2020", "ann"), Claim("Harrow", "targets", "b", "2021", "bob")])
    was = now(shell, "Harrow")
    ask(shell, Q, Reader(FACTS, SETTLED), Docs({"rules": RULES, "scheduler": SCHEDULER}))
    assert now(shell, "Harrow") == was and len(was) == 2
    assert ("targets (Local schedule)", "5", "", False) in now(shell)


@pytest.mark.parametrize("a, b, same", [
    ("60 seconds", "1 minute", True), ("7 days", "604,800 seconds", True), ("5", "500", False), ("on", "not on", False),
    ("a queue", "a list", True)])
def test_different_numbers_are_never_the_same_thing(tmp_path, a, b, same):
    pages = {"rules": f"The value is {a} here.", "scheduler": f"The value is {b} here."}
    facts = {name: [fact("targets", v, f"The value is {v} here")] for name, v in (("rules", a), ("scheduler", b))}
    shell = Nautilus(tmp_path)
    ask(shell, Q, Reader(facts, [{"id": b, "same_as": a}]), Docs(pages))
    assert len(now(shell)) == (1 if same else 2)


@pytest.mark.parametrize("page, quote, there", [
    ("A rule can have 15 targets per rule.", "5 targets per rule", False), ("About 1.5 targets per rule", "5 targets per rule", False),
    ("The limit is 5,000.", "The limit is 5", False), ("The limit is 5.", "The limit is 5", True),
    ("(5 targets per rule)", "5 targets per rule", True), ("Use `--rate 5`, always", "--rate 5, always", True)])
def test_a_quote_is_whole_words_and_whole_numbers(page, quote, there):
    assert on_page(plain(quote), plain(page)) is there


FIVE = "A rule can have 5 targets"


def again(tmp_path, page, facts=(), **pages):
    shell, docs = Nautilus(tmp_path), Docs({"rules": FIVE + ". More."})
    ask(shell, Q, Reader({"rules": [fact("targets", "5", FIVE), fact("extra", "blue", "5 targets. More")]}), docs, today="2026-12-28")
    docs.pages = {"rules": page, **pages}
    out = ask(shell, Q, Reader({"rules": list(facts), **{p: [] for p in pages}}), docs, today="2027-06-01")
    (said,) = [e for e in shell.log.events() if e["type"] == "ask_answered"][-1:]
    return shell, out, {f["value"]: f.get("unconfirmed", False) for f in said["facts"]}


def test_what_a_page_stopped_saying_sinks(tmp_path):
    shell, out, rests = again(tmp_path, "Rules have names now.", [fact("time zone", "UTC", "Rules have names now")])
    assert rests == {"UTC": False}
    ended = {(f.value, f.end) for f in reconcile(shell.claims("Local schedule"), shell.schema).facts if f.end}
    assert ended == {("5", "2027-06-01"), ("blue", "2027-06-01")}       # a key with many values too
    assert shell.log.intact()


def test_what_may_only_be_worded_differently_is_kept_and_flagged(tmp_path):
    assert again(tmp_path, "You get 5 of them, in blue.")[2] == {"5": True, "blue": True}


def test_a_quote_that_is_still_there_is_enough(tmp_path):
    assert again(tmp_path, "Intro. " + FIVE + ". More.")[2] == {"5": False, "blue": False}


def test_a_page_that_is_gone_leaves_its_facts_flagged(tmp_path):
    assert again(tmp_path, None, other="Something else entirely.")[2] == {"5": True, "blue": True}


def test_one_slow_page_or_an_odd_reply_costs_only_itself(tmp_path, monkeypatch):
    class Slow(Reader):
        def __call__(self, prompt):
            if 'The page is "rules"' in prompt:
                raise AskFailed("claude took more than 10 minutes over one reply")
            return super().__call__(prompt)
    shell = Nautilus(tmp_path)
    odd = {"answer": [{"text": "x", "facts": 1}, {"text": "Yes.", "facts": [1]}, "no"], "steps": 4, "missing": 7}
    out = ask(shell, Q, Slow(FACTS, answer=odd), Docs({"rules": RULES, "scheduler": SCHEDULER}))
    assert out.text == "Yes. [1]"

    def slow(*a, **k):
        raise subprocess.TimeoutExpired("x", 600)
    monkeypatch.setattr("subprocess.run", slow)
    with pytest.raises(AskFailed, match="10 minutes"):
        command("x")("y")


def test_no_network_is_said_plainly_and_logged(tmp_path):
    out = CliRunner().invoke(main, ["--store", str(tmp_path), "ask", "--server", "http://127.0.0.1:1", "--with", "cat", "x"])
    assert out.exit_code == 1 and out.output.startswith("Error: ") and isinstance(out.exception, SystemExit)
    assert [e["type"] for e in Nautilus(tmp_path).log.events()] == ["ask_started", "ask_failed"]


def test_without_claude_code_the_api_is_asked_and_gets_no_tools(monkeypatch):
    sent = []

    class Client:
        def __init__(self, api_key):
            self.messages = self

        def create(self, **what):
            sent.append(what)
            return type("R", (), {"content": [type("B", (), {"type": "text", "text": "hello"})]})

    monkeypatch.setattr("shutil.which", lambda name: None)
    monkeypatch.setattr("anthropic.Anthropic", Client)
    monkeypatch.setattr("spiritwriter.secrets.get_api_key", lambda name: "k")
    assert pick(None, "opus")("page") == "hello"
    assert sent[0]["model"] == "claude-opus-5-6" and "tools" not in sent[0]
    monkeypatch.setattr("spiritwriter.secrets.get_api_key", lambda name: None)
    with pytest.raises(AskFailed, match="ANTHROPIC_API_KEY"):
        pick(None, "opus")


def test_a_title_in_another_case_is_the_same_subject(tmp_path):
    shell = Nautilus(tmp_path)
    shell.observe(Claim("local SCHEDULE", "note", "x", "2020", "ann"))
    assert ask(shell, Q, Reader(FACTS, SETTLED), Docs({"rules": RULES, "scheduler": SCHEDULER})).entity == "local SCHEDULE"


def test_a_refresh_only_reads_what_changed(tmp_path):
    shell, docs = Nautilus(tmp_path), Docs({"rules": RULES, "scheduler": SCHEDULER})
    ask(shell, Q, Reader(FACTS, SETTLED), docs, today="2026-12-28")
    was = now(shell)
    same = Reader({})
    assert refresh(shell, "local SCHEDULE", same, docs) == [] and not same.seen     # not one call to the model
    docs.pages["rules"] = RULES.replace("5 targets", "10 targets")
    (page,) = refresh(shell, "Local schedule", None, docs)
    assert page.title == "rules" and now(shell) == was        # looking changes nothing
    reader = Reader({"rules": [fact("targets", "10", "A rule can have 10 targets")]})
    refresh(shell, "Local schedule", reader, docs, today="2027-03-01")
    assert sum(p.startswith("You are taking") for p in reader.seen) == 1
    facts = {(f.key, f.value): f.end for f in reconcile(shell.claims("Local schedule"), shell.schema).facts}
    assert facts == {("targets", "5"): "2027-03-01", ("targets", "10"): None, ("time zone", "UTC"): None,
                     ("time zone", "the one you pick"): None}
    (said,) = [e for e in shell.log.events() if e["type"] == "ask_answered"][-1:]
    assert not any(f.get("unconfirmed") for f in said["facts"])
    checked = [(e["title"], e["changed"]) for e in shell.log.events() if e["type"] == "page_checked"]
    assert sorted(checked) == [("rules", False), ("rules", True), ("rules", True)] + [("scheduler", False)] * 3
    assert refresh(shell, "Local schedule", same, docs) == [] and shell.log.intact()


def test_a_refresh_of_something_that_did_not_come_from_pages(tmp_path):
    shell = Nautilus(tmp_path)
    shell.observe(Claim("Harrow", "people", "200", "1720", "ann", source="https://a/b"))
    for name, why in (("Harrow", "didn't come from pages"), ("Nowhere", "nothing is recorded")):
        with pytest.raises(AskFailed, match=why):
            refresh(shell, name, None, Docs({}))
    ask(shell, Q, Reader(FACTS), Docs({"rules": RULES}))
    with pytest.raises(AskFailed, match="none of the pages could be fetched, so they may have changed: not_found"):
        refresh(shell, "Local schedule", None, Docs({"rules": None}))
    assert "not_found" in shell.log.events()[-1]["why"]


@pytest.mark.parametrize("stop", ["You are taking", "Answer"])
def test_a_refresh_that_was_stopped_is_finished_by_the_next(tmp_path, stop):
    class Stops(Reader):
        def __call__(self, prompt):
            if prompt.startswith(stop):
                raise AskFailed("usage limit reached")
            return super().__call__(prompt)
    shell, docs = Nautilus(tmp_path), Docs({"rules": RULES})
    ask(shell, Q, Reader(FACTS), docs, today="2026-12-28")
    docs.pages["rules"] = RULES.replace("5 targets", "10 targets")
    new = {"rules": [FACTS["rules"][0], fact("targets", "10", "A rule can have 10 targets")]}
    with pytest.raises(AskFailed, match="usage limit"):
        refresh(shell, "Local schedule", Stops(new), docs, today="2027-01-01")
    assert len(refresh(shell, "Local schedule", Reader(new), docs, today="2027-01-02")) == 1
    assert {v for k, v, *_ in now(shell) if k == "targets"} == {"10"}
    last = [e for e in shell.log.events() if e["type"] == "ask_answered"][-1]
    assert "10" in {f["value"] for f in last["facts"]} and "5" not in {f["value"] for f in last["facts"]}
    assert refresh(shell, "Local schedule", Reader({}), docs) == []


def test_a_refresh_keeps_the_condition_a_fact_was_found_to_have(tmp_path):
    shell, docs = Nautilus(tmp_path), Docs({"rules": RULES, "scheduler": SCHEDULER})
    ask(shell, Q, Reader(FACTS, SETTLED), docs, today="2026-12-28")
    docs.pages["rules"] = RULES.replace("5 targets", "10 targets")
    new = {"rules": [FACTS["rules"][0], fact("targets", "10", "A rule can have 10 targets")]}
    refresh(shell, "Local schedule", Reader(new), docs, today="2027-01-01")
    assert now(shell) == {("time zone", "UTC", "rules", False), ("time zone", "the one you pick", "scheduler", False),
                          ("targets", "10", "", False)}
    # The passage the condition came from is gone, so what the page says is taken as it stands.
    docs.pages["rules"] = docs.pages["rules"].replace("# Rules (old)", "# Something else")
    refresh(shell, "Local schedule", Reader(new, SETTLED[1:]), docs, today="2027-01-02")
    assert ("time zone", "UTC", "", True) in now(shell) or ("time zone", "UTC", "", False) in now(shell)


def test_new_facts_from_a_page_are_not_said_by_somebody_who_cited_it(tmp_path):
    shell, docs = Nautilus(tmp_path), Docs({"rules": RULES})
    ask(shell, Q, Reader(FACTS), docs)
    shell.observe(Claim("Local schedule", "note", "check this", "2026-12-29", "ann", source="https://docs.example/rules"))
    docs.pages["rules"] = RULES.replace("5 targets", "10 targets")
    new = {"rules": [FACTS["rules"][0], fact("targets", "10", "A rule can have 10 targets")]}
    refresh(shell, "Local schedule", Reader(new), docs, today="2027-01-01")
    ask(shell, Q, Reader(new), docs, today="2027-01-02")
    assert {c.observer for c in shell.claims("Local schedule") if c.key != "note"} == {"rules"}


def test_what_a_changed_page_no_longer_says_sinks_and_the_rest_is_left_alone(tmp_path):
    shell, docs = Nautilus(tmp_path), Docs({"rules": RULES, "scheduler": SCHEDULER})
    ask(shell, Q, Reader(FACTS, SETTLED), docs, today="2026-12-28")
    docs.pages["rules"] = RULES.replace("A rule can have 5 targets.", "Rules are grand.")
    refresh(shell, "Local schedule", Reader({"rules": []}), docs, today="2027-01-01")
    assert now(shell) == {("time zone", "UTC", "rules", False), ("time zone", "the one you pick", "scheduler", False)}
    found = [e for e in shell.log.events() if e["type"] == "facts_found"]
    assert "Rules use the UTC time zone" in {q["quote"] for e in found if e["title"] == "rules" for q in e["quotes"]}


def test_a_changed_page_can_disagree_with_one_that_did_not_change(tmp_path):
    shell, docs = Nautilus(tmp_path), Docs({"rules": RULES, "scheduler": SCHEDULER + "Scheduler can have 5 targets."})
    facts = {**FACTS, "scheduler": [FACTS["scheduler"][0], fact("targets", "5", "Scheduler can have 5 targets")]}
    ask(shell, Q, Reader(facts, SETTLED), docs, today="2026-12-28")
    docs.pages["rules"] = RULES.replace("5 targets", "10 targets")
    new = {"rules": [fact("targets", "10", "A rule can have 10 targets")]}
    settle = [{"id": "5", "given": {"using": "Scheduler"}, "because": "Scheduler can have"},
              {"id": "10", "given": {"using": "rules"}, "because": "A rule can have"}]
    refresh(shell, "Local schedule", Reader(new, settle), docs, today="2027-01-01")
    assert {x for x in now(shell) if x[0] == "targets"} == {("targets", "5", "scheduler", False), ("targets", "10", "rules", False)}


def test_asking_again_does_not_copy_a_rules_file_into_the_schema(tmp_path):
    docs = Docs({"rules": RULES, "scheduler": SCHEDULER})
    ask(Nautilus(tmp_path), Q, Reader(FACTS, SETTLED), docs)
    (tmp_path / "nautilus.yaml").write_text("keys: {region: {holds: one, quorum: 1}}", "utf-8")
    shell = Nautilus(tmp_path)
    shell.observe([Claim("Local schedule", "region", "a", "2026-01-01", "ann"), Claim("Local schedule", "region", "b", "2026-02-01", "bob")])
    ask(shell, Q, Reader(FACTS, SETTLED), docs)
    (tmp_path / "nautilus.yaml").unlink()
    shell = Nautilus(tmp_path)
    assert shell.schema.attribute("region").holds == "many"
    assert {f.value for f in shell.surface("Local schedule").facts if f.key == "region"} == {"a", "b"}


def targets(shell):
    return {(v, g, d) for k, v, g, d in now(shell) if k == "targets"}


class Stops(Reader):
    """A model that gives up at a step."""

    def __init__(self, step, *a):
        super().__init__(*a)
        self.step = step

    def __call__(self, prompt):
        if prompt.startswith(self.step):
            raise AskFailed("usage limit reached")
        return super().__call__(prompt)


def test_a_page_that_goes_back_after_a_refresh_that_failed_is_read_again(tmp_path):
    shell, docs = Nautilus(tmp_path), Docs({"rules": RULES})
    ask(shell, Q, Reader(FACTS), docs, today="2026-12-28")
    docs.pages["rules"] = RULES.replace("5 targets", "10 targets")
    with pytest.raises(AskFailed, match="usage limit"):
        refresh(shell, "Local schedule", Stops("Answer", {"rules": [FACTS["rules"][0], fact("targets", "10", "A rule can have 10 targets")]}),
                docs, today="2027-01-01")
    assert targets(shell) == {("10", "", False)}
    docs.pages["rules"] = RULES
    refresh(shell, "Local schedule", Reader(FACTS), docs, today="2027-01-02")
    assert targets(shell) == {("5", "", False)}


BOTH = {"rules": RULES, "scheduler": SCHEDULER + "Scheduler can have 5 targets."}
SAY = {**FACTS, "scheduler": [FACTS["scheduler"][0], fact("targets", "5", "Scheduler can have 5 targets")]}


def test_a_line_one_page_drops_and_another_keeps_stays_on_record(tmp_path):
    shell, docs = Nautilus(tmp_path), Docs(dict(BOTH))
    ask(shell, Q, Reader(SAY, SETTLED), docs, today="2026-12-28")
    docs.pages["rules"] = RULES.replace("A rule can have 5 targets.", "Rules are grand.")
    refresh(shell, "Local schedule", Reader({"rules": [FACTS["rules"][0]]}), docs, today="2027-01-01")
    assert {v for v, *_ in targets(shell)} == {"5"}
    before = len(shell.claims("Local schedule"))
    assert refresh(shell, "Local schedule", Stops("", {}), docs, today="2027-01-05") == []      # and that is the end of it
    assert len(shell.claims("Local schedule")) == before


@pytest.mark.parametrize("missed", ["fetch", "stopped"])
def test_a_page_that_missed_its_chance_to_object_gets_another(tmp_path, missed):
    shell, docs = Nautilus(tmp_path), Docs(dict(BOTH))
    ask(shell, Q, Reader(SAY, SETTLED), docs, today="2026-12-28")
    docs.pages["rules"] = RULES.replace("5 targets", "10 targets")
    new = {"rules": [FACTS["rules"][0], fact("targets", "10", "A rule can have 10 targets")]}
    if missed == "fetch":
        docs.pages["scheduler"] = None
        refresh(shell, "Local schedule", Reader(new), docs, today="2027-01-01")
        docs.pages["scheduler"] = BOTH["scheduler"]
    else:
        with pytest.raises(KeyboardInterrupt), pytest.MonkeyPatch.context() as m:
            m.setattr("nautilus_memory.ask._reread", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt))
            refresh(shell, "Local schedule", Reader(new), docs, today="2027-01-01")
    assert targets(shell) == {("10", "", False)}
    settle = [{"id": "5", "given": {"using": "Scheduler"}, "because": "Scheduler can have"},
              {"id": "10", "given": {"using": "rules"}, "because": "A rule can have"}]
    refresh(shell, "Local schedule", Reader(new, settle), docs, today="2027-01-02")
    assert {v for v, *_ in targets(shell)} == {"5", "10"}
    before = len(shell.claims("Local schedule"))
    refresh(shell, "Local schedule", Stops("", {}), docs, today="2027-02-02")
    assert len(shell.claims("Local schedule")) == before


def test_a_page_that_changes_on_the_day_it_was_read_is_not_at_odds_with_itself(tmp_path):
    shell, docs = Nautilus(tmp_path), Docs({"rules": RULES})
    new = {"rules": [FACTS["rules"][0], fact("targets", "10", "A rule can have 10 targets")]}
    ask(shell, Q, Reader(FACTS), docs, today="2026-12-28")
    for body, facts, value in ((RULES.replace("5 targets", "10 targets"), new, "10"), (RULES, FACTS, "5"), (RULES.replace("5 targets", "10 targets"), new, "10")):
        docs.pages["rules"] = body
        refresh(shell, "Local schedule", Reader(facts), docs, today="2026-12-28")
        assert targets(shell) == {(value, "", False)}


def limits(tmp_path, pages):
    """A store that asked about a limit, and a way to change a page and refresh. Pages say "NAME allows N targets"."""
    shell, docs = Nautilus(tmp_path), Docs({})

    def body(name, n):
        return f"# {name}\n\n{name} allows {n} targets." if n else f"# {name}\n\nNothing to see here."

    def say(name, n):
        return [fact("targets", str(n), f"{name} allows {n} targets")] if n else []

    def go(day, rulings=(), model=None, **now):
        docs.pages.update({k: body(k, n) if n != "gone" else None for k, n in now.items()})
        reader = (model or Reader)(*([] if model else [{k: say(k, n) for k, n in now.items()}, rulings]))
        docs.last = reader
        return refresh(shell, "Local schedule", reader, docs, today=day)

    docs.pages = {k: body(k, n) for k, n in pages.items()}
    class All(Reader):
        def __call__(self, prompt):
            return '{"read": [1, 2, 3]}' if prompt.startswith("Pick") else super().__call__(prompt)

    ask(shell, Q, All({k: say(k, n) for k, n in pages.items()}), docs, today="2026-12-01")
    return shell, go


def test_settling_a_dispute_does_not_bring_back_what_a_page_dropped_long_ago(tmp_path):
    shell, go = limits(tmp_path, {"rules": 5, "scheduler": None})
    go("2026-12-10", rules=10)
    # The scheduler's page has to be behind the subject before it can be read again.
    shell.observe(Claim("Local schedule", "note", "see also", "2026-12-10", "scheduler", source="https://docs.example/scheduler"))
    go("2026-12-20", rules=10, scheduler=20, rulings=[{"id": "10", "given": {"using": "rules"}, "because": "rules allows 10"},
                                                      {"id": "20", "given": {"using": "scheduler"}, "because": "scheduler allows 20"}])
    assert targets(shell) == {("10", "rules", False), ("20", "scheduler", False)}
    (five,) = [f for f in reconcile(shell.claims("Local schedule"), shell.schema).facts if f.value == "5"]
    assert five.end == "2026-12-10"


@pytest.mark.parametrize("who_else", ["said", "ended", "gone"])
def test_a_refresh_with_nothing_new_leaves_what_others_found_out_alone(tmp_path, who_else):
    shell, go = limits(tmp_path, {"rules": 5, "scheduler": 5} if who_else == "gone" else {"scheduler": 5})
    if who_else == "said":
        shell.observe(Claim("Local schedule", "targets", "10", "2026-12-05", "bob"))
    elif who_else == "ended":
        shell.observe(Claim("Local schedule", "targets", "5", "2026-12-05", "bob", ended=True))
    else:
        go("2026-12-05", rules=10, scheduler="gone")
    before = now(shell)
    go("2026-12-06", scheduler=5, **({"rules": "gone"} if who_else == "gone" else {}))
    assert now(shell) == before


def test_what_was_true_is_never_taken_back_for_a_second_reading(tmp_path):
    # Both lines are on the page, and the model picks one, and then the other.
    shell, both = Nautilus(tmp_path), "# rules\n\nA rule can have 5 targets. A bus can have 10 targets."
    for day, n, thing in (("2026-12-01", 5, "rule"), ("2026-12-28", 5, "rule"), ("2026-12-28", 10, "bus")):
        ask(shell, Q, Reader({"rules": [fact("targets", str(n), f"A {thing} can have {n} targets")]}), Docs({"rules": both}), today=day)
    assert not shell.struck("Local schedule") and ("5", "", True) in targets(shell)
    shell = Nautilus(tmp_path / "a")
    for n, thing in ((5, "rule"), (10, "bus")):
        ask(shell, Q, Reader({"rules": [fact("targets", str(n), f"A {thing} can have {n} targets")]}), Docs({"rules": both}), today="2026-12-28")
    assert not shell.struck("Local schedule") and {v for v, *_ in targets(shell)} == {"5", "10"}
    # And a page that did change that day was right until then.
    shell, go = limits(tmp_path / "b", {"rules": 5})
    ask(shell, Q, Reader({"rules": [fact("targets", "5", "rules allows 5 targets")]}), Docs({"rules": "# rules\n\nrules allows 5 targets."}), today="2026-12-28")
    go("2026-12-28", rules=10)
    assert "2026-12-01" in {f.start for f in reconcile(shell.claims("Local schedule"), shell.schema).facts if f.value == "5"}


def test_two_pages_that_change_on_the_day_they_were_read(tmp_path):
    shell, go = limits(tmp_path, {"rules": 5, "scheduler": 5})
    go("2026-12-01", rules=10, scheduler=10)
    assert targets(shell) == {("10", "", False)}
    go("2026-12-09", scheduler=20)      # and each can still speak up later
    assert targets(shell) == {("10", "", True), ("20", "", True)}


def test_a_line_said_again_is_filed_under_the_edition_that_has_it(tmp_path):
    shell, go = limits(tmp_path, {"rules": 5, "scheduler": 5})
    with pytest.raises(AskFailed):
        go("2026-12-02", model=lambda: Stops("You are taking", {}), rules=7)
    go("2026-12-09", rules=5, scheduler=20)
    quoted = [e for e in shell.log.events() if e["type"] == "facts_quoted" and e["title"] == "rules" and e["quotes"]]
    assert all("5 targets" in (tmp_path / "pages" / f"{e['sha256']}.md").read_text("utf-8") for e in quoted)


def test_pages_with_nothing_left_to_say_are_not_read_over_and_over(tmp_path):
    shell, go = limits(tmp_path, {"rules": 5})
    go("2026-12-02", rules=None)
    assert targets(shell) == set() and [e["type"] for e in shell.log.events()][-1] == "ask_finished"
    assert go("2026-12-03", model=lambda: Stops("", {})) == []


def test_a_value_that_comes_back_when_another_goes_is_looked_at_too(tmp_path):
    shell, _ = limits(tmp_path, {"rules": 5, "scheduler": 5, "guide": 10})
    assert {v for v, *_ in targets(shell)} == {"5", "10"}

    docs = Docs({"rules": "# rules\n\nrules allows 5 targets. New here.", "scheduler": "# scheduler\n\nNothing.", "guide": "# guide\n\nNothing."})
    refresh(shell, "Local schedule", Reader({"rules": [fact("targets", "5", "rules allows 5 targets")], "scheduler": [], "guide": []}), docs, today="2026-12-05")
    assert {v for v, *_ in targets(shell)} == {"5"}


def test_a_line_that_goes_on_the_day_it_was_read(tmp_path):
    shell, go = limits(tmp_path, {"rules": 5})
    go("2026-12-01", rules=None)
    assert targets(shell) == set()


def test_a_person_is_not_overruled_when_nobody_was_behind_what_they_replaced(tmp_path):
    shell, go = limits(tmp_path, {"rules": 5, "scheduler": 5})
    go("2026-12-05", rules=10, scheduler=5)
    go("2026-12-08", rules=None, scheduler=5)
    go("2026-12-08", rules=None, scheduler=10)
    shell.observe(Claim("Local schedule", "targets", "30", "2026-12-10", "ann"))
    before, claims = now(shell), len(shell.claims("Local schedule"))
    go("2026-12-12", model=lambda: Stops("", {}), rules=None, scheduler=10)
    assert now(shell) == before and len(shell.claims("Local schedule")) == claims


def test_a_dropped_value_goes_even_if_another_page_brings_it_back(tmp_path):
    shell, _ = limits(tmp_path, {"rules": 20, "scheduler": 5, "guide": 10})
    docs = Docs({"rules": "# rules\n\nrules allows 20 targets.", "scheduler": "# scheduler\n\nscheduler allows 5 targets. New here.", "guide": "# guide\n\nNothing."})
    refresh(shell, "Local schedule", Reader({"scheduler": [fact("targets", "5", "scheduler allows 5 targets")], "guide": []}), docs, today="2026-12-05")
    assert {v for v, *_ in targets(shell)} == {"5", "20"}


@pytest.mark.parametrize("how", [{"never": True}, {"ended": True}])
def test_a_person_talking_about_another_value_does_not_silence_a_page(tmp_path, how):
    shell, go = limits(tmp_path, {"rules": 5, "scheduler": 5})
    shell.observe(Claim("Local schedule", "targets", "7", "2026-12-05", "ann", **how))
    go("2026-12-05", rules=5, scheduler=10)
    assert targets(shell) == {("5", "", True), ("10", "", True)}


@pytest.mark.parametrize("person", [False, True])
def test_a_condition_on_one_page_leaves_what_others_said_without_it(tmp_path, person):
    shell, go = limits(tmp_path, {"rules": 10, "scheduler": None if person else 5, "guide": 5})
    if person:
        shell.observe(Claim("Local schedule", "targets", "5", "2026-12-01", "ann"))
    both = [{"given": {"using": "rules"}, "because": "rules allows 10"}, {"given": {"using": "guide"}, "because": "guide allows 5"}]

    class Picks(Reader):    # the ids are numbers in the prompt, so go by the passage
        def __call__(self, prompt):
            if "Disagreement about" not in prompt:
                return super().__call__(prompt)
            ids = {name: int(re.search(r"Statement (\d+): [^\n]*\nFrom \"" + name, prompt)[1]) for name in ("rules", "guide")}
            return json.dumps({"rulings": [{**r, "id": ids[n]} for r, n in zip(both, ("rules", "guide"))]})
    docs = Docs({"rules": "# rules\n\nrules allows 10 targets. New.", "scheduler": "# scheduler\n\n" + ("Nothing to see here." if person else "scheduler allows 5 targets."), "guide": "# guide\n\nguide allows 5 targets."})
    refresh(shell, "Local schedule", Picks({"rules": [fact("targets", "10", "rules allows 10 targets")]}), docs, today="2026-12-05")
    assert {(v, g) for v, g, _ in targets(shell)} == {("10", "rules"), ("5", "guide"), ("5", "")}
    (five,) = [f for f in reconcile(shell.claims("Local schedule"), shell.schema).facts if f.value == "5" and not f.given]
    assert set(five.observers) == {"ann" if person else "scheduler"} and five.start == "2026-12-01"
    if person:
        return
    go("2026-12-09", rules=10, scheduler=5, guide=20)      # and it can still disagree later
    assert ("5", "", True) in targets(shell) and ("20", "", True) in targets(shell)


def timed(tmp_path, first, then, rulings, between=lambda shell: None):
    """Pages that say how long, all read on one day and again on another, when the model gives rulings by page."""
    class Picks(Reader):
        def __call__(self, prompt):
            if prompt.startswith("Pick"):
                return '{"read": [1, 2, 3, 4]}'
            if "Disagreement about" not in prompt:
                return super().__call__(prompt)
            ids = {name: int(i) for i, name in re.findall(r'Statement (\d+): [^\n]*\nFrom "(\w+)"', prompt)}
            return json.dumps({"rulings": [{"id": ids[n], **({"same_as": ids[r]} if isinstance(r, str) else {"given": {"using": n}, "because": f"{n} waits"})}
                                           for n, r in rulings if n in ids] if self.settles else []})

    more = {}

    def read(pages, day, new, settles, act, changed=None):
        reader = Picks({n: [fact("targets", v, f"{n} waits {v}")] for n, v in pages.items()})
        reader.settles = settles
        for n in pages:
            more.setdefault(n, "")
        for n in changed or then or pages:
            more[n] = more.get(n, "") + new
        docs = Docs({n: f"# {n}\n\n{n} waits {v}." + more[n] for n, v in pages.items()})
        return act(reader, docs, day)
    shell = Nautilus(tmp_path)
    read(first, "2026-12-01", "", False, lambda r, d, day: ask(shell, Q, r, d, today=day))
    between(shell)
    again = lambda pages, day, settles, *only: read(pages, day, f" As of {day}.", settles, lambda r, d, day: refresh(shell, "Local schedule", r, d, today=day), only)
    again({**first, **then}, "2026-12-05", True)
    have = lambda: {(f.value, f.given[0][1] if f.given else "", f.contested) for f in reconcile(shell.claims("Local schedule"), shell.schema).facts if f.key == "targets" and f.end is None}
    return shell, again, have


def test_another_wording_of_what_a_page_took_back_stays_too(tmp_path):
    pages = {"rules": "10 minutes", "scheduler": "5 minutes", "guide": "300 seconds"}
    shell, again, have = timed(tmp_path, pages, {}, [("scheduler", "guide"), ("rules", 1), ("guide", 1)])
    assert {(g, c) for _, g, c in have()} == {("rules", False), ("guide", False), ("", False)}
    again({**pages, "guide": "20 minutes"}, "2026-12-09", False)
    assert sum(c for *_, c in have()) == 2


def test_what_was_sunk_only_by_a_statement_taken_back_is_said_again(tmp_path):
    pages = dict.fromkeys(("rules", "scheduler", "guide"), "20 minutes")
    _, _, have = timed(tmp_path, pages, {"guide": "5 minutes"}, [("scheduler", 1)])
    assert have() == {("20 minutes", "scheduler", False), ("20 minutes", "", True), ("5 minutes", "", True)}


def test_a_denial_still_counts_when_a_statement_is_put_back(tmp_path):
    pages = {"rules": "10 minutes", "scheduler": "5 minutes", "guide": "5 minutes"}
    deny = lambda shell: shell.observe(Claim("Local schedule", "targets", "5 minutes", "2026-12-01", "ann", never=True, source="https://a.example/b"))
    shell, _, have = timed(tmp_path, pages, {}, [("rules", 1), ("guide", 1)], deny)
    assert have() == {("10 minutes", "rules", False), ("5 minutes", "guide", False)}
    assert any("ann" in s.struck_by for s in shell.struck("Local schedule"))


def test_a_line_from_an_old_edition_is_not_asked_about_again(tmp_path):
    asked = []

    class Listens(Reader):
        def __call__(self, prompt):
            asked.append(prompt)
            return super().__call__(prompt)
    shell, go = limits(tmp_path, {"rules": 10, "scheduler": 10})
    go("2026-12-02", scheduler=5)
    docs = Docs({"rules": "# rules\n\nrules allows 10 targets. New.", "scheduler": "# scheduler\n\nscheduler allows 5 targets."})
    refresh(shell, "Local schedule", Listens({"rules": [fact("targets", "10", "rules allows 10 targets")]}), docs, today="2026-12-04")
    (settling,) = [p for p in asked if "Disagreement about" in p]
    assert set(re.findall(r'Statement \d+: (\d+)\nFrom "(\w+)"', settling)) == {("10", "rules"), ("5", "scheduler")}


def test_conditions_found_one_after_another_leave_the_last_page_its_say(tmp_path):
    pages = {"other": "10 minutes", "rules": "5 minutes", "scheduler": "5 minutes", "guide": "5 minutes"}
    rulings = [("rules", 1)]
    _, again, have = timed(tmp_path, pages, {}, rulings)
    rulings[:] = [("guide", 1)]
    again(pages, "2026-12-09", True)
    assert have() == {("10 minutes", "", True), ("5 minutes", "", True), ("5 minutes", "rules", False), ("5 minutes", "guide", False)}


def test_a_value_that_everybody_left_at_once_goes(tmp_path):
    pages = dict.fromkeys(("rules", "scheduler", "guide"), "5 minutes")
    _, _, have = timed(tmp_path, pages, {"rules": "10 minutes", "scheduler": "20 minutes"}, [("guide", 1)])
    assert have() == {("10 minutes", "", True), ("20 minutes", "", True), ("5 minutes", "guide", False)}


def test_a_very_long_quote_is_still_found_on_its_page(tmp_path):
    long = "A rule can have 5 targets " + "and " * 93 + "everything else that goes with them"
    assert len(long) > 400 and long[400] != " " != long[399]
    shell, docs = Nautilus(tmp_path), Docs({"rules": long + ". More."})
    ask(shell, Q, Reader({"rules": [fact("targets", "5", long)]}), docs, today="2026-12-01")
    ((_, quote),) = [(e, q["quote"]) for e in shell.log.events() if e["type"] == "facts_quoted" for q in e["quotes"]]
    assert len(quote) <= 400 and on_page(plain(quote), plain(long))


def test_a_value_that_was_ended_is_not_a_pages_last_word(tmp_path):
    pages = dict.fromkeys(("other", "rules", "scheduler", "guide"), "5 minutes")
    then = {"rules": "10 minutes", "scheduler": "10 minutes", "guide": "20 minutes"}
    rulings = [("other", 1)]
    _, again, have = timed(tmp_path, pages, then, rulings)
    rulings[:] = [("scheduler", 1)]
    again({**pages, **then}, "2026-12-09", True, "scheduler")
    assert {("10 minutes", "", True), ("20 minutes", "", True), ("10 minutes", "scheduler", False)} <= have()


@pytest.mark.parametrize("quote", ["Example: " + '{"MaxTargets":5,"Statement":[' + '"abc",' * 90 + "1]}", "See https://a/" + "bcd/" * 120])
def test_a_long_quote_without_spaces_keeps_most_of_itself(quote):
    assert 390 < len(_cut(quote)) <= 400 and quote.startswith(_cut(quote))


@pytest.mark.parametrize("who", ["scheduler", "ann"])
def test_what_was_struck_only_through_other_pages_is_said_again(tmp_path, who):
    """A later value can make an older correction cover more than it did, and with it what another page says."""
    shell = Nautilus(tmp_path, Schema({"targets": Attribute("one", quorum=1)}))
    five = Claim("Local schedule", "targets", "5", "2026-12-04", "rules", source="https://docs.example/rules").stamped()
    shell.log.add("facts_quoted", entity="Local schedule", url=five.source, title="rules", quotes=[{"claim": five.id, "quote": "rules allows 5"}])
    shell.observe([replace(five, at="2026-12-01", observer="other", source="https://docs.example/other"), five])
    taken = replace(five, at="2026-12-01", observer="other", source="https://docs.example/other", never=True, observed_at=None)
    shell.observe([taken, replace(taken, observer=who, source=f"https://docs.example/{who}")])
    assert not [f for f in shell.surface("Local schedule").facts]
    pages = [Page(n, f"https://docs.example/{n}", f"# {n}\n\n{n} allows 5 targets.") for n in ("rules", "other", "scheduler")]
    over = _overruled(type("Run", (), {"shell": shell, "entity": "Local schedule"}), shell.claims("Local schedule"), pages)
    assert [(p.title, c.value) for p, c, _ in over] == ([("rules", "5")] if who == "scheduler" else [])       # a person's word is left alone


def test_an_old_value_under_another_old_value_goes_too(tmp_path):
    five, ten, twenty = "5 minutes", "600 seconds", "20 minutes"
    days = [(twenty, "10 minutes", five, "300 seconds"), (twenty, five, five, five), (twenty, five, twenty, five),
            (twenty, ten, twenty, five), ("300 seconds", "300 seconds", twenty, twenty)]
    names = ("rules", "scheduler", "guide", "other")
    rulings = [[], [("rules", 1)], [("guide", 1)], [], [("rules", 1)]]
    now_ = []
    was = dict(zip(names, days[0]))
    _, again, have = timed(tmp_path, was, dict(zip(names, days[1])), now_)
    for i, day in enumerate(days[2:], 2):
        now_[:] = rulings[i]
        said = dict(zip(names, day))
        again(said, f"2026-12-{4 + 2 * i:02}", True, *[n for n in names if said[n] != was[n]])
        was = said
    assert "600 seconds" not in {v for v, *_ in have()}


@pytest.mark.parametrize("how", [{"value": "45 minutes"}, {"value": "5 minutes", "ended": True}])
@pytest.mark.parametrize("hurt", [False, True])
def test_what_a_person_said_since_is_not_replaced_by_an_old_line(tmp_path, monkeypatch, how, hurt):
    five, ten, twenty = "5 minutes", "10 minutes", "20 minutes"
    names, rulings = ("rules", "scheduler", "guide"), []
    if hurt:    # a store from before pages were asked again after an old value went
        still, calls = ask_module._still, []
        monkeypatch.setattr(ask_module, "_outlived", lambda run, studied, was=ask_module._outlived: (calls.append(1), was(run, studied)))
        monkeypatch.setattr(ask_module, "_still", lambda run, pages: None if calls else still(run, pages))
    shell, again, have = timed(tmp_path, dict(zip(names, (ten, ten, five))), {"guide": twenty}, rulings)
    rulings[:] = [("rules", 1), ("guide", 1)]
    said = dict(zip(names, (five, five, twenty)))
    if hurt:
        calls.clear()
    again(said, "2026-12-09", True, "rules", "scheduler")
    assert ((five, "", False) in have()) is not hurt
    monkeypatch.undo()
    shell.observe(Claim("Local schedule", "targets", at="2026-12-11", observer="ann", **how))
    was = have()
    docs = Docs({e["title"]: (tmp_path / "pages" / f"{e['sha256']}.md").read_text("utf-8")
                 for e in shell.log.events() if e["type"] == "page_read"})
    refresh(shell, "Local schedule", Reader({}), docs, today="2026-12-12")
    assert have() == was and (five, "", False) not in was
