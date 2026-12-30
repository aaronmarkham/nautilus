"""The library, in a real browser. These need Go, Chrome and Playwright, and are skipped without them."""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from nautilus_memory import Attribute, Claim, Nautilus, Schema
from nautilus_memory.ask import AskFailed, ask, refresh
from tests.test_ask import FACTS, Q, RULES, SCHEDULER, SETTLED, Docs, Reader, Stops, fact

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright
HERE = Path(__file__).resolve().parent
TEN = RULES.replace("5 targets", "10 targets")
NEW = {"rules": [FACTS["rules"][0], fact("targets", "10", "A rule can have 10 targets")]}


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    if not shutil.which("go"):
        pytest.skip("Go isn't installed")
    out = tmp_path_factory.mktemp("bin") / "nautilus-live"
    subprocess.run(["go", "build", "-o", str(out), "."], cwd=HERE.parent / "nautilus-live", check=True)
    return out


@pytest.fixture(scope="module")
def chrome():
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="chrome", args=["--no-proxy-server"])
        except Exception as e:
            pytest.skip(f"Chrome didn't start: {str(e).splitlines()[0]}")
        yield browser
        browser.close()


@pytest.fixture
def visit(app, chrome, tmp_path):
    """Open the library on a store. ``pages`` is what the documentation says now, if it is to be fetched."""
    running, contexts = [], []

    def go(pages=None, width=1300, hash="", **how):
        fake = tmp_path / "fake.py"
        fake.write_text(f"import sys\nsys.path[:0] = [{str(HERE.parent)!r}]\nfrom tests.test_ask import *\nimport nautilus_memory.cli as cli\n"
                        f"cli.Library = lambda server: Docs({pages!r})\nread = Reader({how.get('facts')!r}, {how.get('rulings', ())!r})\n"
                        f"def slow(prompt):\n    import time; time.sleep({how.get('slow', 0)})\n    return read(prompt)\n"
                        f"def chosen(line, model):\n    print('model', model, file=open({str(tmp_path / 'model')!r}, 'w')); return slow\n"
                        f"cli.pick = chosen\nopen({str(tmp_path / 'argv')!r}, 'w').write(repr(sys.argv))\ncli.main()\n", "utf-8")
        env = {**os.environ, "BROWSER": "true", "NAUTILUS_CMD": f"{sys.executable} {fake}"}
        running.append(subprocess.Popen([str(app), "--library", "--store", str(tmp_path / "s")], stdout=subprocess.PIPE, text=True, env=env))
        url = re.search(r"http://\S+", running[-1].stdout.readline())[0]
        contexts.append(chrome.new_context(viewport={"width": width, "height": 900}, reduced_motion=how.get("motion", "reduce"),
                                             timezone_id=how.get("timezone", "UTC")))
        page = contexts[-1].new_page()
        page.wrong = []
        page.on("pageerror", lambda e: page.wrong.append(str(e)))
        page.goto(url + hash)
        page.wait_for_selector("form.desk")
        if (tmp_path / "s" / "nautilus-log.jsonl").exists():
            page.wait_for_selector(".shell")
        return page
    yield go
    for c in contexts:
        c.close()
    for p in running:
        p.terminate()
        p.wait()


def asked(tmp_path, *versions, reader=NEW, last="2027-01-0"):
    """A store that asked once, and then refreshed for each later version of a page."""
    shell, docs = Nautilus(tmp_path / "s"), Docs({"rules": RULES, "scheduler": SCHEDULER})
    ask(shell, Q, Reader(FACTS, SETTLED), docs, today="2026-12-28")
    for n, (page, facts) in enumerate(versions, 1):
        docs.pages["rules"] = page
        refresh(shell, "Local schedule", Reader({"rules": facts}), docs, today=f"{last}{n}")
    return shell


def pick(page, name):
    page.locator(".fact", has=page.get_by_text(name, exact=True)).first.click()
    page.wait_for_function("() => [...document.querySelectorAll('.text')].every(x => x.textContent !== '…')")


def test_a_page_that_went_back_to_what_it_was_is_not_old(tmp_path, visit):
    asked(tmp_path, (TEN, NEW["rules"]), (RULES, FACTS["rules"]))
    page = visit()
    page.click(".shell")
    pick(page, "5")
    assert "from an old edition" not in page.locator(".facts").inner_text()
    assert page.locator(".book .stamp").count() == 0 and page.locator(".text mark").first.inner_text() == "A rule can have 5 targets"


def test_a_fact_that_the_new_page_still_has_is_not_from_an_old_edition(tmp_path, visit):
    asked(tmp_path, (TEN, NEW["rules"][1:]))
    page = visit()
    page.click(".shell")
    pick(page, "UTC")
    assert "from an old edition" not in page.locator(".facts").inner_text()
    assert page.locator(".book .stamp").count() == 0 and page.locator(".text mark").count()
    assert page.get_by_text("Read the newer ones").count() == 0


def test_an_edition_that_dropped_a_line_is_not_behind_it(tmp_path, visit):
    asked(tmp_path, (RULES.replace("A rule can have 5 targets.", "Rules are grand."), []))
    page = visit()
    page.click(".shell")
    pick(page, "5")
    assert page.locator(".cover:not(.dim)").all_inner_texts() == ["rules\nold edition"]


def test_nobody_is_said_to_have_said_what_they_did_not(tmp_path, visit):
    shell = Nautilus(tmp_path / "s", Schema({k: Attribute("one", quorum=1) for k in ("size", "colour", "shape", "smell", "taste")}))
    say = lambda key, value, at, who, **kw: Claim("Queue", key, value, at, who, observed_at=at, **kw)  # noqa: E731
    size = say("size", "1 MB", "2025-01-01", "blog", source="https://a.example/one")
    shell.log.add("facts_quoted", entity="Queue", url=size.source, title="blog", quotes=[{"claim": size.id, "quote": "The size is 1 MB."}])
    for c in (size, say("colour", "red", "2025-02-01", "blog", source="https://b.example/two"), say("shape", "round", "2025-02-01", "blog"),
              say("smell", "bad", "2025-01-15", "zed"), say("smell", "bad", "2025-02-01", "ann", never=True),
              say("taste", "sweet", "2025-01-15", "zed"), say("taste", "sweet", "2025-03-15", "bob", ended=True)):
        shell.observe(c)
    page = visit()
    books = {}
    for n in range(page.locator(".spine").count()):
        page.locator(".spine").nth(n).click(force=True)
        page.wait_for_timeout(150)
        books.setdefault(re.sub(r"\n+", "\n", page.locator(".leaf header").inner_text()), page.locator(".text").inner_text())
        page.get_by_text("Put it back").click()
    assert "The size is 1 MB." in books["blog\na.example/one"] and "colour" not in books["blog\na.example/one"] and "round" not in books["blog\na.example/one"]
    assert "colour: red" in books["blog\nb.example/two"] and "No line was quoted" in books["blog\nb.example/two"]
    assert "shape: round" in books["blog"] and "red" not in books["blog"]
    assert "smell: never bad" in books["ann"] and "taste: no longer sweet" in books["bob"] and "smell: bad" in books["zed"]


def test_a_quote_that_is_on_the_page_is_marked(tmp_path, visit):
    text = ("# Setup\n\n- Create a role\n- Attach the policy\n\n⚠️ Rules use the **UTC** time zone, see [the guide](https://x/y).\n\n"
            "```\naws s3 presign s3://<bucket>/key --expires-in 604800\n```\n\nनमस्ते दुनिया यहाँ है।")
    quotes = ["- Create a role\n- Attach the policy", "⚠️ Rules use the UTC time zone, see the guide",
              "aws s3 presign s3://<bucket>/key --expires-in 604800", "नमस्ते दुनिया यहाँ"]
    ask(Nautilus(tmp_path / "s"), Q, Reader({"rules": [fact(f"k{n}", f"v{n}", q) for n, q in enumerate(quotes)]}), Docs({"rules": text}))
    page = visit()
    page.click(".shell")
    for n in range(len(quotes)):
        pick(page, f"v{n}")
        assert page.locator(".text mark").count() and not page.locator(".gonenote").is_visible(), quotes[n]


def test_the_keyboard_and_the_reader_stay_where_they_were(tmp_path, visit):
    long = "\n\n".join(f"Paragraph {n} of many." for n in range(400))
    shell = Nautilus(tmp_path / "s")
    ask(shell, Q, Reader({"rules": [fact("targets", "5", "A rule can have 5 targets")]}), Docs({"rules": RULES + "\n\n" + long}))
    page = visit()
    focused = "document.activeElement.dataset.k || document.activeElement.tagName"
    page.focus(".shell")
    page.keyboard.press("Enter")
    assert page.evaluate(focused).startswith("shell|")
    page.focus(".fact")
    page.keyboard.press("Enter")
    assert page.evaluate(focused).startswith("fact|")
    page.wait_for_function("() => document.querySelector('.text').textContent.length > 1000")
    page.evaluate("document.querySelector('.text').scrollTop = 4000")
    shell.observe(Claim("Something else", "k", "v", "2026-01-01", "ann"))
    page.get_by_text("Something else").wait_for()
    assert page.evaluate("document.querySelector('.text').scrollTop") == 4000 and page.evaluate(focused).startswith("fact|")
    page.focus(".text")
    shell.observe(Claim("A third thing", "k", "v", "2026-01-01", "ann"))
    page.get_by_text("A third thing").wait_for()
    assert page.evaluate("document.activeElement.className") == "text"
    page.focus(".shut")
    page.keyboard.press("Enter")
    assert page.evaluate(focused).startswith("cover|") and not page.wrong
    page.get_by_text("Put it all back").focus()
    page.keyboard.press("Enter")
    assert page.evaluate(focused).startswith("shell|")


def test_the_focus_stays_on_a_button_that_is_at_work(tmp_path, visit):
    asked(tmp_path)
    page = visit({"rules": RULES, "scheduler": SCHEDULER}, facts=NEW)
    page.click(".shell")
    page.get_by_text("Check for newer editions").focus()
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.textContent") == "Checking…"
    page.locator(".note", has_text="Every page is the same").wait_for(timeout=20000)
    assert page.evaluate("document.activeElement.textContent") == "Check for newer editions"


def test_another_number_is_not_the_same_line(tmp_path, visit):
    shell, docs = Nautilus(tmp_path / "s"), Docs({"rules": "# Limits\n\nThe limit is 1.5 MB for each message."})
    ask(shell, Q, Reader({"rules": [fact("limit", "1.5 MB", "The limit is 1.5 MB")]}), docs, today="2026-12-28")
    docs.pages["rules"] = docs.pages["rules"].replace("1.5", "15")
    refresh(shell, "Local schedule", None, docs)
    page = visit()
    page.click(".shell")
    page.locator(".helper > button").click()
    page.get_by_text("Bring it here").click()
    page.locator(".gonenote", has_text="isn’t in this edition any more").wait_for()
    assert page.locator(".text mark").first.inner_text() == "The limit is 1.5 MB"


def test_a_book_without_its_page_shows_each_new_line(tmp_path, visit):
    shell = Nautilus(tmp_path / "s")
    ask(shell, Q, Reader(FACTS), Docs({"rules": RULES}))
    shutil.rmtree(tmp_path / "s" / "pages")
    page = visit()
    page.locator(".spine").first.click(force=True)
    page.get_by_text("Only these lines were kept").wait_for()
    c = Claim("Local schedule", "retries", "3", "2026-12-29", "rules", source="https://docs.example/rules").stamped()
    shell.log.add("facts_quoted", entity=c.entity, url=c.source, title="rules", quotes=[{"claim": c.id, "quote": "It is tried 3 times"}])
    shell.observe(c)
    page.get_by_text("It is tried 3 times").wait_for()


@pytest.mark.parametrize("pages, note", [
    ({"rules": None, "scheduler": None}, "none of the pages could be fetched"), ({"rules": None, "scheduler": SCHEDULER}, "Couldn’t fetch rules the last time"),
    ({"rules": RULES, "scheduler": SCHEDULER}, "Every page is the same"), ({"rules": TEN, "scheduler": SCHEDULER}, None)])
def test_a_check_says_what_it_found(tmp_path, visit, pages, note):
    asked(tmp_path)
    page = visit(pages, facts=NEW)
    page.click(".shell")
    page.get_by_text("Check for newer editions").click()
    if note:
        page.locator(".note", has_text=note).first.wait_for(timeout=20000)
        assert note.startswith("Every") or "Every page" not in page.locator(".stand").inner_text()
        return
    page.get_by_text("Read the newer ones").click(timeout=20000)
    page.locator(".fact.now", has_text="10").wait_for(timeout=20000)
    assert "from an old edition" not in page.locator(".facts").inner_text()


def test_the_slider_has_the_books_of_the_day(tmp_path, visit, monkeypatch):
    # An evening in California, when it is the next day already where the pages get their dates from.
    monkeypatch.setattr("spiritwriter.fabric.emitter._now_iso", lambda: "2026-12-29T03:00:00.000000Z")
    asked(tmp_path)
    monkeypatch.undo()
    Nautilus(tmp_path / "s").observe(Claim("Local schedule", "note", "later", "2027-01-05", "ann"))
    page = visit(timezone="America/Los_Angeles")
    page.click(".shell")
    days = page.locator("#day")
    for _ in range(int(days.get_attribute("max"))):
        days.evaluate("e => { e.value = e.value - 1; e.dispatchEvent(new Event('input')) }")
        for f in range(page.locator(".fact").count()):
            page.locator(".fact").nth(f).click()
            assert page.locator(".spine").count() >= 2 and page.locator(".book").count()
    assert not page.wrong


def test_odd_addresses_a_damaged_record_and_a_very_narrow_screen(tmp_path, visit):
    asked(tmp_path)
    page = visit(hash="#%", width=320)
    assert page.locator("#chain").inner_text().endswith("chain intact") and not page.wrong
    a, b = (page.locator(s).bounding_box() for s in (".when span", "#day"))
    assert a["x"] + a["width"] <= b["x"] or a["y"] + a["height"] <= b["y"]
    assert page.evaluate("document.documentElement.scrollWidth") == 320
    with open(tmp_path / "s" / "nautilus-log.jsonl", "a", encoding="utf-8") as f:
        f.write("garbage{\n")
    page.get_by_text("A line of the record can’t be read").wait_for()


def test_two_wordings_of_a_value_are_two_sources_of_one_fact(tmp_path, visit):
    shell = Nautilus(tmp_path / "s", Schema({"zone": Attribute("one"), "n": Attribute("one", normalize="number")}))
    shell.observe(Claim("Job", "zone", "the time zone you pick", "2026-01-01", "ann"))
    shell.migrate(Schema({"zone": Attribute("one", normalize="wording"), "n": Attribute("one", normalize="number")}))
    shell.observe([Claim("Job", "zone", "time zone you pick", "2026-01-02", "bob"),
                   Claim("Job", "n", "8,848", "2026-01-01", "ann"), Claim("Job", "n", "8848", "2026-01-03", "cat")])
    page = visit()
    data = json.loads(page.evaluate("fetch('data').then(r => r.text())"))
    who = {k["name"]: {v["who"] for f in k["facts"] for v in f["voices"]} for k in data["shells"][0]["keys"]}
    assert who == {"zone": {"ann", "bob"}, "n": {"ann", "cat"}}


DOCS = {"rules": RULES, "scheduler": SCHEDULER}


def test_a_question_asked_here_becomes_a_shell_with_an_answer(tmp_path, visit):
    page = visit(DOCS, facts=FACTS, rulings=SETTLED, slow=1.2)     # long enough to be seen at work
    assert page.locator(".shell").count() == 0
    page.get_by_text("Settings").click()
    page.get_by_label("Haiku").check()
    page.locator("#pages").evaluate("e => { e.value = 3; e.dispatchEvent(new Event('input')) }")
    page.locator("#q").fill(Q)
    page.keyboard.press("Enter")
    page.locator("#stage", has_text="…").wait_for()
    page.locator("#progress li", has_text="rules").wait_for(timeout=20000)
    page.locator(".glass").wait_for(timeout=20000)                          # it grows while you watch
    page.locator(".answer", has_text="It depends.").wait_for(timeout=30000)
    assert page.locator("#q").input_value() == "" and page.locator("#halt").is_hidden()
    assert (tmp_path / "model").read_text().split() == ["model", "haiku"]
    assert "'--pages', '3'" in (tmp_path / "argv").read_text()
    assert page.locator(".answer").inner_text().strip() == "It depends. [1][2][3]"
    page.locator(".cite").first.click()
    page.locator(".text mark").first.wait_for()     # once the page has come
    assert page.locator(".fact.on").count() == 1
    assert {f["title"] for e in Nautilus(tmp_path / "s").log.events() if e["type"] == "ask_chose" for f in e["pages"]} == {"rules", "scheduler"}
    page.reload()
    page.get_by_text("Settings").click()
    assert page.get_by_label("Haiku").is_checked() and page.locator("#npages").inner_text() == "3" and not page.wrong


def test_a_question_can_be_stopped(tmp_path, visit):
    page = visit(DOCS, facts=FACTS, slow=8)
    page.locator("#q").fill(Q)
    page.get_by_text("Find out").click()
    page.wait_for_function("() => document.querySelector('#stage').textContent.startsWith('Working out')")
    page.locator("#halt").click()
    page.locator("#go", has_text="Find out").wait_for(timeout=15000)
    assert page.locator("#q").input_value() == Q and page.evaluate("document.activeElement.id") == "q"
    assert [e["type"] for e in Nautilus(tmp_path / "s").log.events()][-1] == "ask_failed"


def test_only_the_page_itself_can_ask(tmp_path, visit):
    page = visit(DOCS, facts=FACTS)
    send = """([path, key, body]) => fetch(path, {method: 'POST', headers: key ? {'X-Nautilus-Key': key} : {}, body}).then(r => r.status)"""
    key = page.locator("body").get_attribute("data-key")
    good = json.dumps({"question": "x", "model": "sonnet", "pages": 6})
    assert [page.evaluate(send, [p, k, good]) for p in ("ask", "stop", "refresh?shell=x") for k in ("", "0" * 32)] == [403] * 6
    for bad in ("", "{", '{"question": " "}', json.dumps({"question": "x", "model": "--with=sh", "pages": 6}), json.dumps({"question": "x" * 501, "model": "opus", "pages": 6}),
                json.dumps({"question": "x", "model": "opus", "pages": 21})):
        assert page.evaluate(send, ["ask", key, bad]) == 400
    assert not (tmp_path / "s" / "nautilus-log.jsonl").exists()


def test_a_shell_can_be_played(tmp_path, visit):
    shell = asked(tmp_path, (TEN, NEW["rules"]))
    page = visit()
    page.click(".shell")
    page.get_by_role("button", name="Play this shell").click()
    page.locator(".count", has_text="Step").wait_for()
    steps = json.loads(page.evaluate("fetch('steps?shell=Local%20schedule').then(r => r.text())"))
    assert page.locator(".count").inner_text().startswith(f"Step {len(steps)} of {len(steps)}")     # nothing moves by itself for this visitor
    facts = {}
    for s in steps:
        facts.update({f["id"]: f for f in s["facts"]})
        for n in s["gone"]:
            del facts[n]
    held = shell.dig("Local schedule")
    assert sorted((f["key"], f["value"], f["end"] or None) for f in facts.values()) == sorted((f.key, f.value, f.end) for x in held for f in x.facts)
    seen = [page.locator(".event").inner_text()]
    while page.get_by_label("Previous step").get_attribute("aria-disabled") != "true":
        page.get_by_label("Previous step").click()
        seen.append(page.locator(".event").inner_text())
    assert len(seen) == len(steps) and any("They disagree" in x for x in seen) and any("sealed off" in x for x in seen)
    drawn = "(() => { const c = document.querySelector('.dome canvas'), d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let n = 0; for (let i = 3; i < d.length; i += 4) n += d[i] > 0; return n })()"
    for view in ("In the round", "Flat"):
        page.get_by_role("button", name=view).click()
        page.wait_for_timeout(200)
        assert page.evaluate(drawn) > 5000
    page.locator(".held .fact").first.click()       # back to the table, with that fact's book
    assert page.locator(".glass").count() == 0 and page.locator(".fact.on").count() == 1 and page.locator(".book").count()
    page.get_by_role("button", name="Play this shell").click()
    page.get_by_text("Back to the table").click()
    assert page.evaluate("document.activeElement.textContent") == "Play this shell" and not page.wrong


def test_it_plays_and_a_chamber_can_be_picked(tmp_path, visit):
    asked(tmp_path, (TEN, NEW["rules"]))
    page = visit(motion="no-preference")
    page.click(".shell")
    page.get_by_role("button", name="Play this shell").click()
    assert page.evaluate("document.activeElement.textContent") in ("Play", "Pause")
    page.locator(".count", has_text="Step 3 of").wait_for(timeout=15000)      # by itself
    page.get_by_role("button", name="Pause").click()
    page.locator("#step").evaluate("e => { e.value = e.max; e.dispatchEvent(new Event('input')) }")
    page.get_by_role("button", name="Flat").click()
    page.wait_for_timeout(1500)
    page.locator(".dome").scroll_into_view_if_needed()
    spot = page.evaluate("""() => { const c = document.querySelector('.dome canvas'), x = c.getContext('2d'), d = x.getImageData(0, 0, c.width, c.height).data, b = c.getBoundingClientRect(), hits = [];
        for (let i = 0; i < d.length; i += 4) if (Math.abs(d[i] - 150) < 3 && Math.abs(d[i + 1] - 118) < 3 && Math.abs(d[i + 2] - 186) < 3) hits.push(i / 4);
        const n = hits[hits.length >> 1]; return [b.left + n % c.width * b.width / c.width, b.top + Math.floor(n / c.width) * b.height / c.height] }""")
    page.mouse.click(*spot)
    page.locator(".held h3", has_text="Sealed 1").wait_for()
    assert page.locator(".held .fact").all_inner_texts()[0].startswith("5")
    # News about something else leaves it picked, and the focus where it was.
    page.locator(".held .fact").first.focus()
    Nautilus(tmp_path / "s").observe(Claim("Something else", "k", "v", "2026-01-01", "ann"))
    page.get_by_text("Something else").wait_for()
    assert page.locator(".held .fact").count() == 1 and page.evaluate("document.activeElement.className").startswith("fact")
    page.get_by_text("Show all that’s true").click()
    page.locator(".held .fact.past").first.focus()      # and by keyboard
    page.keyboard.press("Enter")
    assert page.locator(".held .fact").count() == 1
    page.keyboard.press("Escape")
    assert page.locator(".glass").count() == 0 and page.locator(".book").count() and not page.wrong


def test_a_shell_grows_while_it_is_read_for_anyone(tmp_path, visit):
    page = visit(DOCS, facts=FACTS, slow=3)
    page.locator("#q").fill(Q)
    page.keyboard.press("Enter")
    page.locator(".count", has_text="Step").wait_for(timeout=30000)
    first = int(page.locator(".count").inner_text().split()[1])
    Nautilus(tmp_path / "s").observe(Claim("Local schedule", "retries", "3", "2026-12-29", "ann"))
    page.wait_for_function("n => { const [, at, , of] = document.querySelector('.count')?.textContent.split(/[ ,]/) || []; return +at > n && at === of }",
                           arg=first, timeout=8000)


def test_the_player_says_what_a_claim_did(tmp_path, visit):
    shell = Nautilus(tmp_path / "s", Schema({k: Attribute("one", quorum=2) for k in ("size", "use")}))
    say = lambda key, value, who, at="2025-01-01", **kw: shell.observe(Claim("Queue", key, value, at, who, observed_at=at, **kw))  # noqa: E731
    page = None

    def play():
        page.reload()       # it comes back with the same shell out
        page.wait_for_selector(".shell")
        if page.locator(".stand").count() == 0:
            page.click(".shell")
        page.get_by_role("button", name="Play this shell").click()
        page.locator(".count", has_text="Step").wait_for()
        return page.locator(".event").inner_text()
    for who, how, words in (("ann", {}, "on record now"), ("bob", {}, "one more behind it"), ("dan", {"never": True}, "Nothing moves.")):
        say("size", "1 MB", who, **how)
        page = page or visit()
        got = play()
        assert words in got and ("one more behind" in got) == (who == "bob"), got
    say("size", "1 MB", "cat", "2025-02-01", given={"using": "batch"})
    say("size", "5 MB", "eve", "2025-02-01")
    assert "in dispute" in play() or "They disagree" in play()
    # The words in the mouth are drawn, so listen to what is written.
    page.evaluate("() => { window.wrote = []; const f = CanvasRenderingContext2D.prototype.fillText; CanvasRenderingContext2D.prototype.fillText = function (s, ...a) { window.wrote.push(s); return f.call(this, s, ...a) } }")
    page.get_by_role("button", name="Look in the mouth").click()
    page.wait_for_function("() => window.wrote.includes('eve')")
    assert "ann, bob" in page.evaluate("window.wrote") and not any("cat" in w for w in page.evaluate("window.wrote"))


def test_looking_at_something_else_is_left_alone(tmp_path, visit):
    Nautilus(tmp_path / "s").observe(Claim("Queue", "size", "1 MB", "2025-01-01", "ann"))
    page = visit(DOCS, facts=FACTS, rulings=SETTLED, slow=1.2)
    page.locator("#q").fill(Q)
    page.keyboard.press("Enter")
    page.locator(".glass").wait_for(timeout=20000)
    page.locator(".shell", has_text="Queue").click()
    # Somebody asks something in the terminal, too.
    Nautilus(tmp_path / "s").log.add("ask_started", entity="Queue", question="What is a queue?")
    page.locator("#stage", has_text="Done. The answer is with the shell “Local schedule”.").wait_for(timeout=30000)
    assert page.locator(".facts h2").inner_text() == "Queue" and page.locator(".glass").count() == 0


@pytest.mark.parametrize("title", ["Queue limits", "Harbour"])
def test_asking_by_the_name_of_a_shell_leaves_that_shell(tmp_path, visit, title):
    shell = Nautilus(tmp_path / "s")
    for name in ("Queue", "Harbour"):
        shell.observe(Claim(name, "size", "256 KB", "2025-01-01", "ann"))

    class Named(Reader):
        def __call__(self, prompt):
            return super().__call__(prompt).replace("Local schedule", title)
    ask(shell, "Queue", Named(FACTS, SETTLED), Docs(DOCS))
    page = visit()
    assert page.locator(".shell .plate").all_inner_texts() == ["Queue", "Harbour"] + ([title] if title != "Harbour" else [])
    page.locator(".shell", has=page.get_by_text("Queue", exact=True)).click()
    assert "256 KB" in page.locator(".facts").inner_text() and page.locator(".answer").count() == 0


def test_an_answer_stays_until_there_is_a_new_one(tmp_path, visit):
    shell = Nautilus(tmp_path / "s")
    ask(shell, Q, Reader(FACTS, SETTLED), Docs(DOCS))
    with pytest.raises(AskFailed):
        ask(shell, Q, Stops("Answer", FACTS, SETTLED), Docs(DOCS))
    page = visit()
    page.click(".shell")
    said = page.locator(".answer").inner_text()
    assert "It depends." in said and "wasn’t answered: usage limit reached" in said and "from before" in said


def test_a_question_arrives_as_it_was_typed(tmp_path, visit):
    page = visit(DOCS, facts=FACTS)
    typed = ["मैं सुबह 9 बजे कैसे चलाऊँ?", "ฉันจะรันมันตอนเช้าได้อย่างไร", "cafe\u0301 at 9?"]
    for q in typed:
        page.locator("#q").fill(q)
        page.keyboard.press("Enter")
        page.locator(".answer").wait_for(timeout=30000)
        page.wait_for_function("() => document.querySelector('#go').textContent === 'Find out'")
        page.reload()
        page.wait_for_selector(".shell")
    assert [e["question"] for e in Nautilus(tmp_path / "s").log.events() if e["type"] == "ask_started"] == typed


def test_an_answer_to_another_question_says_so(tmp_path, visit):
    shell = Nautilus(tmp_path / "s")
    ask(shell, Q, Reader(FACTS, SETTLED), Docs(DOCS))
    other = "Does a local schedule do weekends too?"
    shell.log.add("ask_started", entity="Local schedule", question=other)       # and it's cut off, with no word of that
    page = visit()
    page.click(".shell")
    assert page.locator(".facts .q").inner_text() == other
    assert f"This is the answer from before, to “{Q}”." in page.locator(".answer").inner_text()
    shell.log.add("ask_failed", entity="Local schedule", why="KeyboardInterrupt")
    page.locator(".answer", has_text="wasn’t answered: it was stopped").wait_for()
    assert f"to “{Q}”." in page.locator(".answer").inner_text() and not page.wrong


def test_a_doubt_stays_with_the_answer_from_before(tmp_path, visit):
    shell = asked(tmp_path, (RULES.replace("A rule can have 5 targets", "Up to 5 targets for a rule"), []))
    for kind, more in (("ask_started", {"question": Q}), ("ask_planned", {"question": Q, "keys": []}), ("ask_failed", {"why": "usage limit reached"})):
        shell.log.add(kind, entity="Local schedule", **more)
    page = visit()
    page.click(".shell")
    assert "not found the last time it was read" in page.locator(".facts").inner_text() and "from before" in page.locator(".answer").inner_text()


@pytest.mark.parametrize("what", [".fact", ".spine"])
def test_reading_something_and_typing_the_next_question_are_left_alone(tmp_path, visit, what):
    Nautilus(tmp_path / "s").observe([Claim("Queue", "size", "1 MB", "2025-01-01", "ann"), Claim("Queue", "size", "2 MB", "2025-01-01", "bob")])
    page = visit(DOCS, facts=FACTS, rulings=SETTLED, slow=0.7, hash="#Queue")
    page.locator("#q").fill(Q)
    page.keyboard.press("Enter")
    page.locator("#stage", has_text="…").wait_for()
    page.locator(what).last.click()
    page.locator("#q").fill("half typed")
    page.locator("#stage", has_text="Done. The answer is with the shell “Local schedule”.").wait_for(timeout=30000)
    assert page.locator(".facts h2").inner_text() == "Queue" and page.locator("#q").input_value() == "half typed"
    assert page.locator(".glass").count() == 0 and not page.wrong


def test_a_reload_in_the_middle_still_hears_of_the_answer(tmp_path, visit):
    page = visit(DOCS, facts=FACTS, rulings=SETTLED, slow=1)
    page.locator("#q").fill(Q)
    page.keyboard.press("Enter")
    page.locator("#stage", has_text="…").wait_for()
    page.wait_for_timeout(500)
    page.reload()
    page.locator("#stage", has_text="Done. The answer is with the shell").wait_for(timeout=30000)


def test_a_page_starts_afresh_with_the_app(tmp_path, visit):
    asked(tmp_path)
    page = visit()
    def again(route):
        got = route.fetch()
        if got.status != 200:
            return route.fulfill(response=got)
        route.fulfill(response=got, json={**got.json(), "start": "another run"})
    page.get_by_text("Settings").click()
    page.locator("#q").fill("half typed")
    page.locator("#pages").evaluate("e => { e.value = 12; e.dispatchEvent(new Event('input')) }")
    with page.expect_navigation():
        page.route("**/data?*", again)
        Nautilus(tmp_path / "s").log.add("ask_started", entity="Local schedule", question="Another?")
    page.wait_for_selector(".shell")
    assert page.locator("#q").input_value() == "half typed" and page.locator("#npages").text_content() == "12"


@pytest.mark.parametrize("box", [Q, "the next one"])
def test_a_question_that_was_cut_off_is_named(tmp_path, visit, box):
    page = visit(DOCS, facts=FACTS, slow=8)
    page.locator("#q").fill(Q)
    page.keyboard.press("Enter")
    page.wait_for_function("() => document.querySelector('#stage').textContent.startsWith('Working out')")
    page.locator("#q").fill(box)

    def again(route):
        got = route.fetch()
        route.fulfill(response=got, json={**got.json(), "start": "another run", "doing": ""}) if got.status == 200 else route.fulfill(response=got)
    with page.expect_navigation():
        page.route("**/data?*", again)
        Nautilus(tmp_path / "s").observe(Claim("Queue", "size", "1 MB", "2025-01-01", "ann"))
    page.locator("#stage", has_text="before that was answered" if box == Q else f"before “{Q}” was answered").wait_for()
    assert page.locator("#q").input_value() == box


def test_a_book_from_the_shelf_can_be_read_while_a_shell_is_playing(tmp_path, visit):
    asked(tmp_path)
    page = visit(hash="#Local%20schedule")
    page.get_by_role("button", name="Play this shell").click()
    page.locator(".glass").wait_for()
    page.locator(".spine").first.click()
    page.locator(".book").first.wait_for()
    assert page.locator(".glass").count() == 0 and not page.wrong


def test_the_same_voice_again_is_not_one_more(tmp_path, visit):
    shell = Nautilus(tmp_path / "s")
    for who, at in (("ann", "2025-01-01"), ("ann", "2025-02-01"), ("bob", "2025-03-01")):
        shell.observe(Claim("Queue", "size", "1 MB", at, who))
    page = visit(hash="#Queue")
    page.get_by_role("button", name="Play this shell").click()
    said = page.locator(".event b")
    assert "one more behind it" in said.inner_text()
    page.get_by_role("button", name="Previous step").click()
    assert said.inner_text() == "ann has said so before. Nothing moves."


def test_a_voice_that_took_it_back_and_says_it_again_is_one_more(tmp_path, visit):
    shell = Nautilus(tmp_path / "s", Schema({"size": Attribute("one", quorum=2)}))
    for who, how in (("ann", {}), ("bob", {}), ("cat", {}), ("ann", {"never": True}), ("ann", {})):
        shell.observe(Claim("Queue", "size", "1 MB", "2025-01-01", who, **how))
    page = visit(hash="#Queue")
    page.get_by_role("button", name="Play this shell").click()
    assert "one more behind it" in page.locator(".event b").inner_text()
