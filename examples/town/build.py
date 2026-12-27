"""The short version: a field by a river becomes a town, in seven steps.

    python examples/town/build.py

Runs the story through Nautilus and writes ``docs/index.html`` from
``page.html``, so the shell in the picture is what the library really held.
"""

from __future__ import annotations

import json
import runpy
import tempfile
from pathlib import Path

from nautilus_memory import Attribute, Claim, Look, Nautilus, Schema, survey

HERE = Path(__file__).parent
PREFACE = runpy.run_path(str(Path(__file__).parents[1] / "preface.py"))["preface"]
OUT = HERE.parents[1] / "docs" / "index.html"
SCHEMA = Schema({
    "has": Attribute("many"),                # at least two, and more for a well-known river
    "land": Attribute("one", quorum=1),      # one surveyor keeps this record
})


def picture(shell: Nautilus, year: str, asked: str | None = None, votes: str = "",
            needed: int = 0) -> dict:
    layers = list(shell.dig("Harrow"))
    order = {"river": 0}
    shown = sorted(layers[0].facts, key=lambda f: order.get(f.value, 1))
    return {
        "year": f"{year}, looking back to {asked}" if asked else year,
        "open": [{"name": f.value, "flagged": f.contested} for f in shown],
        "sealed": [{"name": f.value} for layer in layers[1:] for f in layer.facts],
        "votes": votes, "needed": needed,
        "reads": shell.as_of("Harrow", asked).reads if asked else 0,
    }


def story(root: Path) -> list[dict]:
    shell = Nautilus(root, SCHEMA)
    say = lambda key, value, at, who="surveyor", ended=False, source=None: shell.observe(
        Claim("Harrow", key, value, at, who, ended, source=source))
    steps = []
    say("has", "river", "1600"), say("land", "field", "1600")
    steps.append(picture(shell, "1600"))
    say("land", "village", "1720")
    steps.append(picture(shell, "1720"))
    say("land", "town", "1890")
    steps.append(picture(shell, "1890"))
    steps.append(picture(shell, "1890", asked="1600"))
    assert [f.value for f in shell.as_of("Harrow", "1600").facts] == ["river", "field"]

    # Two see the river. From behind the hill nothing can be said either way.
    looks = survey([Look({"from": "bank"}, [("has", "river")]), Look({"from": "bridge"}, [("has", "river")]),
                    Look({"from": "behind the hill"})], SCHEMA)
    shell.observe(looks.claims("Harrow", "1900", "walkers", known=shell.surface("Harrow").facts))
    steps.append(picture(shell, "1900"))
    assert steps[-1]["open"] == steps[2]["open"]

    say("has", "river", "1901", "visitor", ended=True)
    steps.append(picture(shell, "1901"))
    assert steps[-1]["open"][0] == {"name": "river", "flagged": True}

    # Ten people have seen it lately, so two are not enough, even with a photo each.
    for i in range(10):
        say("has", "river", "1902-05", f"neighbour {i}")
    assert not shell.surface("Harrow").facts[0].contested
    for i in range(2):
        say("has", "river", "1902-06", f"visitor {i}", ended=True, source=f"visitor {i}'s photo")
    needed = SCHEMA.attribute("has").needed(10)
    steps.append(picture(shell, "1902", votes=f"2 of {needed} votes", needed=needed))
    assert steps[-1]["open"][0] == {"name": "river", "flagged": True}

    # Check the number on the page: one fewer leaves it, that many bury it.
    for i in range(2, needed):
        assert "river" in [f.value for f in shell.surface("Harrow").facts]
        say("has", "river", "1902-07", f"visitor {i}", ended=True, source=f"visitor {i}'s photo")
    assert "river" not in [f.value for f in shell.surface("Harrow").facts]
    return steps


def fragment() -> str:
    with tempfile.TemporaryDirectory() as root:
        data = json.dumps(story(Path(root)), separators=(",", ":"))
    page = (HERE / "page.html").read_text("utf-8").replace("<!--PREFACE-->", PREFACE(
        "Here it is with something simple: a field by a river that becomes a town."))
    return page.replace("/*DATA*/null/*END*/", data)


def site() -> str:
    return ('<!doctype html>\n<html lang="en">\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">\n' + fragment())


if __name__ == "__main__":
    OUT.write_text(site(), "utf-8")
    print(f"wrote {OUT}")
