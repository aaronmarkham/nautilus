"""nautilus-live is in Go and has its own tests. They need a log to read, which has to be what we write now."""

import json
import runpy
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "nautilus-live" / "testdata"
PASSING = ("ts", "event_id", "hash", "prev_event_hash")


def test_the_log_that_nautilus_live_is_tested_on_is_what_we_write_now(tmp_path):
    fresh = runpy.run_path(str(DATA / "make.py"))["make"](tmp_path)
    assert fresh == json.loads((DATA / "expected.json").read_text(encoding="utf-8")), "run nautilus-live/testdata/make.py"
    then, now = ([{k: v for k, v in json.loads(line).items() if k not in PASSING}
                  for line in (d / "nautilus-log.jsonl").read_bytes().splitlines()] for d in (DATA, tmp_path))
    assert now == then, "run nautilus-live/testdata/make.py"


def test_the_demo_that_comes_with_it_is_up_to_date(tmp_path):
    runpy.run_path(str(DATA / "make.py"))["demo"](tmp_path / "demo.jsonl")

    quoted = {q["claim"] for e in map(json.loads, (tmp_path / "demo.jsonl").read_bytes().splitlines())
              if e["type"] == "facts_quoted" for q in e["quotes"]}
    said = [s["claim"] for e in map(json.loads, (tmp_path / "demo.jsonl").read_bytes().splitlines())
            for s in e.get("said") or ()]
    assert said and set(said) == quoted     # every one of them can be read for yourself

    def told(path):     # claim ids hold the time they were made
        lines = [json.loads(line) for line in path.read_bytes().splitlines()]
        return [(e["type"], e.get("entity"), e.get("changes"), [(s["who"], s["key"], s["value"], s["at"]) for s in e.get("said") or ()])
                for e in lines]
    assert told(DATA.parent / "demo.jsonl") == told(tmp_path / "demo.jsonl"), "run nautilus-live/testdata/make.py"


def test_there_is_something_to_watch(tmp_path, monkeypatch):
    play = Path(__file__).resolve().parents[1] / "examples" / "live" / "play.py"
    monkeypatch.setattr("sys.argv", [str(play), str(tmp_path / "demo"), "--wait", "0"])
    runpy.run_path(str(play), run_name="__main__")
    events = [json.loads(line) for line in (tmp_path / "demo" / "nautilus-log.jsonl").read_bytes().splitlines()]
    assert {"Everest", "S3 link"} <= {e.get("entity") for e in events}
