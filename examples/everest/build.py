"""How tall is Everest? A real argument, run through Nautilus four ways.

    python examples/everest/build.py

The claims are what surveyors and governments actually said, from the sources
listed in ``SOURCES``. The same claims are fed in under two settings:

* **votes**: two observers must agree before a fact is replaced, or the newest
  claim simply wins.
* **labels**: each height says whether it was measured to the snow or the rock,
  or that label is stripped off and nothing else changes.

Writes ``docs/everest.html`` from ``page.html``. The page only shows what the
library held after each step.
"""

from __future__ import annotations

import json
import runpy
import tempfile
from pathlib import Path

from nautilus_memory import Attribute, Claim, Nautilus, Schema

HERE = Path(__file__).parent
PREFACE = runpy.run_path(str(Path(__file__).parents[1] / "preface.py"))["preface"]
OUT = HERE.parents[1] / "docs" / "everest.html"

SOURCES = {
    "presumed": ("Wikipedia: past presumed highest mountains",
                 "https://en.wikipedia.org/wiki/List_of_past_presumed_highest_mountains"),
    "everest": ("Wikipedia: Mount Everest", "https://en.wikipedia.org/wiki/Mount_Everest"),
    "desio": ("Himalayan Journal: Which is the highest mountain in the world?",
              "https://www.himalayanclub.org/hj/45/3/which-is-the-highest-mountain-in-the-world/"),
    "2010": ("The Irish Times, 2010", "https://www.irishtimes.com/news/everest-height-of-debate-settled-1.855951"),
    "2020": ("Dawn, 2020", "https://www.dawn.com/news/1594790"),
}

INDIA, CHINA, NEPAL = "Survey of India", "China", "Nepal"
TALLEST, HEIGHT = "tallest mountain", "height of Everest"


def tallest(value, at, who, **kw):
    return Claim("Everest", TALLEST, value, at, who, **{"observed_at": at, **kw})


def height(metres, to, at, who):
    """Whole metres, because that is the precision the older surveys can bear."""
    return Claim("Everest", HEIGHT, str(metres), at, who, given={"measured to": to}, observed_at=at)


# (date, label, headline, what was said, source, claims)
STEPS = [
    ("1847", "1847", "Kangchenjunga is the tallest", "Surveyors in British India think Kangchenjunga is the highest mountain on Earth.", "presumed",
     [tallest("Kangchenjunga", "1847", INDIA)]),
    ("1856", "1856", "No, it’s Peak XV", "The same survey announces that Peak XV, later named Everest, is higher: 8,840 metres. Kangchenjunga never was the tallest, so they take that back.", "everest",
     [tallest("Kangchenjunga", "1847", INDIA, observed_at="1856", never=True),
      tallest("Everest", "1856", INDIA), height(8840, "snow", "1856", INDIA)]),
    ("1955", "1955", "Make that 8,848", "A new Indian survey gets 8,848 metres to the top of the snow.", "everest",
     [height(8848, "snow", "1955", INDIA)]),
    ("1975", "1975", "China agrees", "A Chinese survey measures 8,848.13 metres, also to the snow. That’s two.", "everest",
     [height(8848, "snow", "1975", CHINA)]),
    ("1987-03", "Mar 1987", "Wait, is it K2?", "Astronomer George Wallerstein’s satellite measurement puts K2 at 8,859 metres, eleven above Everest. It makes the newspapers.", "desio",
     [tallest("K2", "1987-03", "George Wallerstein")]),
    ("1987-08", "Aug 1987", "Ardito Desio goes to check", "An Italian expedition measures both mountains in the same month. K2 comes out about 250 metres lower. Everest is still the tallest.", "desio",
     [tallest("Everest", "1987-08", "Ardito Desio")]),
    ("1999", "1999", "Someone measures the rock", "An American team uses GPS. The rock at the summit is at 8,850 metres, they say, with the snow a metre higher.", "everest",
     [height(8850, "rock", "1999", "American expedition"), height(8851, "snow", "1999", "American expedition")]),
    ("2005", "2005", "China measures the rock too", "China gets 8,844.43 metres for the rock, under three and a half metres of snow and ice. It calls 8,844 the official height. Nepal says 8,848.", "everest",
     [height(8844, "rock", "2005", CHINA), height(8848, "snow", "2005", CHINA)]),
    ("2010-04", "Apr 2010", "They were both right", "Nepal and China agree: 8,848 is the snow, 8,844 is the rock. “Both are correct heights,” says Nepal’s survey director.", "2010",
     [height(v, to, "2010-04", who) for who in (NEPAL, CHINA) for v, to in ((8848, "snow"), (8844, "rock"))]),
    ("2020-12", "Dec 2020", "One number, together", "After a joint survey, Nepal and China announce 8,848.86 metres to the top of the snow.", "2020",
     [height(8849, "snow", "2020-12", who) for who in (NEPAL, CHINA)]),
]


def schema(votes: bool) -> Schema:
    rule = {} if votes else {"quorum": 1, "resistance": 0}
    return Schema({
        TALLEST: Attribute("one", fresh_for="evergreen", **rule),  # which mountain wins doesn't go stale
        HEIGHT: Attribute("one", "number", **rule),
    })


def fact(f) -> dict:
    return {"key": f.key, "value": f.value, "to": dict(f.given).get("measured to", "")}


def backing(f, ledger: list[Claim]) -> dict:
    """Who stands behind an open fact now, and how many of them count.

    Once it is in dispute, only what was said since then is current: these
    surveys are decades apart. Someone who gives two answers at once backs neither.
    """
    since = f.disputes[-1][0] if f.contested else f.start
    last: dict[str, tuple[str, set[str]]] = {}
    for c in ledger:
        if (c.key, c.given) == (f.key, f.given) and not c.never and c.at >= since:
            when, said = last.get(c.observer, ("", set()))
            last[c.observer] = (c.at, {c.value} | (said if c.at == when else set()))
    who = [n for n, (_, said) in last.items() if f.value in said]
    return {"who": sorted(who), "before": [] if who else list(f.observers), "votes": sum(len(last[n][1]) == 1 for n in who)}


def run(root: Path, votes: bool, labels: bool) -> list[dict]:
    shell = Nautilus(root, schema(votes))
    out, ledger = [], []
    for when, *_, claims in STEPS:
        if not labels:
            claims = [Claim(**{**vars(c), "given": ()}) for c in claims]
        shell.observe(claims)
        ledger += claims
        layers = list(shell.dig("Everest"))
        out.append({
            "open": [{**fact(f), "flagged": f.contested, **backing(f, ledger)} for f in layers[0].facts],
            "sealed": [{**fact(f), "why": f.closed_by, "by": f.replaced_by, "who": list(f.closed_by_whom),
                        "end": f.end} for x in layers[1:] for f in x.facts],
            "struck": [{"key": s.key, "value": s.value, "who": list(s.struck_by)} for s in shell.struck("Everest")],
        })
    return out


def story(root: Path) -> dict:
    return {f"{'votes' if v else 'newest'}-{'labels' if g else 'bare'}": run(root / f"{v}{g}", v, g)
            for v in (True, False) for g in (True, False)}


def fragment() -> str:
    with tempfile.TemporaryDirectory() as root:
        runs = story(Path(root))
    steps = [{"label": label, "head": head, "said": said, "source": SOURCES[source]}
             for _, label, head, said, source, _ in STEPS]
    data = json.dumps({"when": [s[0] for s in STEPS], "steps": steps, "runs": runs}, ensure_ascii=False, separators=(",", ":"))
    page = (HERE / "page.html").read_text("utf-8").replace("<!--PREFACE-->", PREFACE(
        "Here it is with a real argument: 170 years of people disagreeing about how tall Everest is."))
    return page.replace("/*DATA*/null/*END*/", data.replace("</", "<\\/"))


def site() -> str:
    return ('<!doctype html>\n<html lang="en">\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">\n' + fragment())


if __name__ == "__main__":
    OUT.write_text(site(), "utf-8")
    print(f"wrote {OUT}")
    with tempfile.TemporaryDirectory() as tmp:
        for name, steps in story(Path(tmp)).items():
            print("\n##", name)
            for s, (when, *_) in zip(steps, STEPS):
                show = lambda f: f"{f['value']}{('/' + f['to']) if f['to'] else ''}{'*' if f.get('flagged') else ''}"
                print(f"{when:<8} open {', '.join(map(show, s['open'])):<62} sealed {', '.join(map(show, s['sealed']))}  struck {[x['value'] for x in s['struck']]}")
