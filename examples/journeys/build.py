"""Run real documentation journeys through Nautilus and save what it remembers.

    python examples/journeys/build.py PATH_TO_SEMANTIC_RULER

Reads two result files from github.com/aaronmarkham/semantic-ruler (Apache 2.0):

* ``experiments/explainer/trail.json``: ten how-to jobs, with every page the
  prerequisites lead to, up to three levels or twelve pages.
* ``experiments/doc_ordering/``: three separate model readings of each page.

Writes ``docs/journeys.json``, and ``docs/journeys.html`` from ``page.html``. The page only filters what is in that file by
step, so every fact on it, and when it sank, came out of the library.
"""

from __future__ import annotations

import json
import re
import runpy
import sys
import tempfile
from collections import Counter
from pathlib import Path

from nautilus_memory import Attribute, Claim, Nautilus, Schema

DOCS = Path(__file__).resolve().parents[2] / "docs"
OUT = DOCS / "journeys.json"
PREFACE = runpy.run_path(str(Path(__file__).parents[1] / "preface.py"))["preface"]
ON_PAGE, OTHER_PAGE, NOWHERE = 0, 1, 2

# There is one walker, so one observer has to be enough here.
WALK = Schema({
    "goal": Attribute("one", quorum=1),
    "reading": Attribute("one", quorum=1),
    "open page": Attribute("many", quorum=1),
    "need": Attribute("many", quorum=1),
})


def moment(step: int) -> str:
    """Steps are stored as years, so the library's clock can order them."""
    return f"{step:04d}"


def walk(chain: dict) -> tuple[list[Claim], list[dict]]:
    """Read each page top to bottom, following a link where it is needed."""
    nodes, claims, steps = chain["nodes"], [], []
    seen = Counter(n["t"] for n in nodes)
    titles = [n["t"] if seen[n["t"]] == 1 else f"{n['t']} ({i + 1})" for i, n in enumerate(nodes)]

    def step(kind: str, node: int, what: str = "") -> str:
        steps.append({"kind": kind, "page": node, "what": what})
        return moment(len(steps))

    def say(key: str, value: str, at: str, ended: bool = False) -> None:
        claims.append(Claim("journey", key, value, at, "walker", ended, observed_at=at))

    def read(i: int, at: str) -> None:
        say("reading", titles[i], at)
        say("open page", titles[i], at)
        for item in nodes[i]["items"]:
            label = f"{item['w']} \u00b7 {titles[i]}"  # the same words on two pages are two needs
            say("need", label, step("need", i, item["w"]))
            if item["c"] >= 0:
                child = item["c"]
                read(child, step("open", child, item["w"]))
                at = step("back", i, item["w"])
                say("open page", titles[child], at, ended=True)
                say("reading", titles[i], at)
                say("need", label, at, ended=True)
            elif item["k"] == ON_PAGE:
                say("need", label, step("done", i, item["w"]), ended=True)

    first = step("start", 0)
    say("goal", chain["g"], first)
    read(0, first)
    return claims, steps


def remember(root: Path, name: str, claims: list[Claim], schema: Schema):
    shell = Nautilus(root / name, schema)
    shell.observe(claims)
    return shell


def journeys(trail: dict, root: Path) -> list[dict]:
    out = []
    for n, chain in enumerate(trail["chains"]):
        claims, steps = walk(chain)
        shell = remember(root, f"walk-{n}", claims, WALK)
        facts = [[f.key, f.value, int(f.start), int(f.end) if f.end else None]
                 for layer in shell.dig("journey") for f in layer.facts]
        facts.sort(key=lambda f: (f[2], f[0], f[1]))
        # What the page will derive by filtering must match what the library says.
        for t in range(1, len(steps) + 1):
            answer = shell.as_of("journey", moment(t))
            expected = sorted((k, v) for k, v, a, b in facts if a <= t and (b is None or t < b))
            assert sorted((f.key, f.value) for f in answer.facts) == expected
            sank = {b for _, _, _, b in facts if b is not None and b > t}
            assert answer.reads == 1 + len(sank)
        out.append({
            "service": chain["s"], "goal": chain["g"], "claims": len(claims),
            "claims_by_step": [sum(int(c.at) <= t for c in claims) for t in range(1, len(steps) + 1)],
            "pages": [{"title": p["t"], "url": p["u"], "depth": p["depth"]} for p in chain["nodes"]],
            "steps": steps, "facts": facts,
        })
    return out


# ── three readings of the same page ─────────────────────────────────────

WHERE = {"on_page": "on this page", "other_page": "on another page", "none": "nowhere"}


def words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", s.lower()) if len(w) > 2}


def match(a: list[dict], b: list[dict]) -> dict[int, int]:
    """Pair prerequisites between readings. Same rule as semantic-ruler's stability.py."""
    scored = []
    for i, p in enumerate(a):
        for j, q in enumerate(b):
            if p["type"] == q["type"]:
                x, y = words(p["what"]), words(q["what"])
                scored.append((len(x & y) / max(1, len(x | y)), i, j))
    pairs: dict[int, int] = {}
    for score, i, j in sorted(scored, reverse=True):
        lone = (sum(p["type"] == a[i]["type"] for p in a) == 1
                and sum(q["type"] == b[j]["type"] for q in b) == 1)
        if i not in pairs and j not in pairs.values() and (score >= 0.2 or lone):
            pairs[i] = j
    return pairs


def readings(folder: Path) -> list[dict]:
    """Every prerequisite that all three readings of a how-to page found."""
    def load(name: str) -> dict:
        return json.loads((folder / name).read_text("utf-8"))

    first = {**load("extractions_all.json"), **load("extractions.json")}
    some, rest = load("extractions_runs.json"), load("extractions_all_runs.json")
    second, third = ({**some.get(k, {}), **rest.get(k, {})} for k in ("2", "3"))
    out = []
    for url, one in sorted(first.items()):
        if url not in second or url not in third or not one.get("is_procedure"):
            continue
        a, b, c = (r[url]["prerequisites"] for r in (first, second, third))
        ab, ac = match(a, b), match(a, c)
        for i in sorted(ab.keys() & ac.keys()):
            out.append({"service": one["service"], "url": url, "what": a[i]["what"],
                        "said": [WHERE[x["instructions"]] for x in (a[i], b[ab[i]], c[ac[i]])]})
    return out


def votes(said: list[str], quorum: int, fresh: bool) -> list[dict]:
    """Which readings stand behind each answer, and which of them count."""
    backing: dict[str, list[int]] = {}
    opened, out = 0, []
    for t, answer in enumerate(said, 1):
        if len(backing) < 2:
            opened = t
        backing.setdefault(answer, []).append(t)
        counted = {v: [i for i in seen if fresh or i >= opened] for v, seen in backing.items()}
        if len(counted[answer]) >= quorum:
            backing, counted = {answer: backing[answer]}, {answer: counted[answer]}
        out.append({"backing": {v: list(i) for v, i in backing.items()}, "counted": counted})
    return out


def decide(found: list[dict], root: Path) -> dict:
    """Feed the readings in, first to third, under each quorum.

    ``fresh`` lets the first reading vote once a rival turns up, and ``stale``
    does not. All three readings were made within days of each other, so the
    library's 90-day default treats them as fresh. ``resistance`` is off, so the
    quorum is the only thing that varies.
    """
    disputed = [r for r in found if len(set(r["said"])) > 1]
    for r in disputed:
        r["outcomes"] = {"fresh": {}, "stale": {}}
    for mode, fresh_for in (("fresh", "evergreen"), ("stale", 0)):
        for quorum in (1, 2, 3):
            shell = Nautilus(root / f"{mode}-{quorum}", Schema(
                {"steps are": Attribute("one", quorum=quorum, fresh_for=fresh_for, resistance=0)}))
            shell.observe([
                Claim(f"item {n}", "steps are", said, moment(t), f"reading {t}", observed_at=moment(t))
                for n, r in enumerate(disputed) for t, said in enumerate(r["said"], 1)])
            for n, r in enumerate(disputed):
                sunk = [f for x in shell.dig(f"item {n}") for f in x.facts if f.end]
                after = r["outcomes"][mode][quorum] = []
                tally = votes(r["said"], quorum, mode == "fresh")
                for t in (1, 2, 3):  # what memory held after each reading
                    now = shell.as_of(f"item {n}", moment(t)).facts
                    after.append({
                        "surface": [f.value for f in now],
                        "flagged": any(f.contested_at(moment(t)) for f in now),
                        "buried": [[f.value, int(f.end)] for f in sunk if int(f.end) <= t],
                        "backing": tally[t - 1]["backing"], "counted": tally[t - 1]["counted"],
                    })
                    # The tally only explains the outcome. The library decides it.
                    assert sorted(tally[t - 1]["backing"]) == sorted(after[-1]["surface"])
    return {"found": len(found), "disputed": disputed}


def everest(root: Path) -> dict:
    """The Everest argument, as ``examples/everest`` runs it through the library."""
    source = runpy.run_path(str(Path(__file__).parents[1] / "everest" / "build.py"))
    steps = [{"when": label, "head": head, "said": said, "source": source["SOURCES"][at]}
             for _, label, head, said, at, _ in source["STEPS"]]
    return {"steps": steps, "held": source["run"](root / "everest", votes=True, labels=True)}


# ── how long does an S3 download link last? ─────────────────────────────

LASTS = "how long the link lasts"
GUIDE = "https://docs.aws.amazon.com/AmazonS3/latest/userguide/"
PAGES = {
    "cli": ("AWS CLI reference: presign", "https://docs.aws.amazon.com/cli/latest/reference/s3/presign.html"),
    "download": ("Amazon S3 User Guide: Downloading objects", GUIDE + "download-objects.html"),
    "presigned": ("Amazon S3 User Guide: Download and upload objects with presigned URLs", GUIDE + "using-presigned-url.html"),
    "repost": ("AWS re:Post: \u201cRequest has expired\u201d", "https://repost.aws/knowledge-center/request-has-expired-s3-object"),
}
KEYS, CONSOLE, ROLE = "AWS CLI or SDK, long-term keys", "S3 console", "signed by a role, by default"


# The line behind each claim, by who said it and what, and what the line leaves out.
READ = {
    ("CLI reference", "7 days"): ("cli", "Maximum is 604800 seconds.", "604,800 seconds is 7 days."),
    ("Download page", "12 hours"): ("download", "the maximum expiration time for a presigned URL is 12 hours", ""),
    ("Presigned URL page", "1 hour"): ("presigned", "the presigned URL expires when the role session ends, which by default is 1 hour", ""),
    ("re:Post", "7 days"): ("repost", "you can set the expiration time up to 7 days when you use AWS Command Line Interface", ""),
    ("re:Post", "12 hours"): ("repost", "You can set the URL to expire between 1 minute and 12 hours", "With the S3 console."),
}


def read(c: Claim) -> tuple[str, str, str, str]:
    """Where a claim about the link can be read: the page's title, its address, the line, and a note on it."""
    page, quote, note = READ[c.observer, c.value]
    return (*PAGES[page], quote, note)


def lasts(value: str, step: int, who: str, made: str = "", **kw) -> Claim:
    return Claim("S3 link", LASTS, value, moment(step), who, given={"made with": made} if made else (),
                 **{"observed_at": moment(step), **kw})


# The first three claims drop the condition, as a hurried reader does. Step 4 takes them back:
# without the condition, none of them was ever true.
FIRST = [("7 days", 1, "CLI reference", KEYS), ("12 hours", 2, "Download page", CONSOLE), ("1 hour", 3, "Presigned URL page", ROLE)]
LINK = [
    ("Seven days, then", "You want to send someone a file, so you make a download link in S3. How long can it last? The command line reference says at most 604,800 seconds. That\u2019s 7 days.", "cli",
     [lasts(*FIRST[0][:3])]),
    ("No, twelve hours", "The page on downloading files says the most you can have is 12 hours.", "download",
     [lasts(*FIRST[1][:3])]),
    ("Or is it one?", "A third page explains why links die early. If a role signed it, the link ends with the role\u2019s session, which by default is 1 hour.", "presigned",
     [lasts(*FIRST[2][:3])]),
    ("They were all right", "Read them again. Each page is talking about a different way of making the link. The number was never the whole answer.", "presigned",
     [c for value, step, who, made in FIRST for c in (
         lasts(value, step, who, observed_at=moment(4), never=True), lasts(value, 4, who, made))]),
    ("So ask how it\u2019s signed", "Another AWS page backs the 7 days and the 12 hours. And whatever you ask for, the link also stops when the credentials that signed it expire. Whichever comes first.", "repost",
     [lasts("7 days", 5, "re:Post", KEYS), lasts("12 hours", 5, "re:Post", CONSOLE)]),
]


def link(root: Path) -> dict:
    """Three pages give three answers, and each is right about its own case."""
    shell = Nautilus(root / "link", Schema({LASTS: Attribute("one", fresh_for="evergreen")}))
    steps, held, ledger = [], [], []

    def fact(f) -> dict:
        made = dict(f.given).get("made with", "")  # the library lowercases conditions, so put the names back
        return {"key": f.key, "value": f.value, "to": next((m for m in (KEYS, CONSOLE, ROLE) if m.lower() == made), made)}

    def backing(f) -> dict:
        who = sorted({c.observer for c in ledger if (c.value, c.given) == (f.value, f.given) and not c.never})
        return {"who": who, "before": [], "votes": len(who)}

    for head, said, page, claims in LINK:
        shell.observe(claims)
        ledger += claims
        surface, *sunk = shell.dig("S3 link")
        assert not any(x.facts for x in sunk)  # nobody was wrong, so nothing is sealed off
        steps.append({"head": head, "said": said, "source": PAGES[page]})
        held.append({"open": [{**fact(f), "flagged": f.contested, **backing(f)} for f in surface.facts], "sealed": [],
                     "struck": [{**fact(x), "who": list(x.struck_by)} for x in shell.struck("S3 link")]})
    return {"steps": steps, "held": held}


def fragment() -> str:
    return Path(__file__).with_name("page.html").read_text("utf-8").replace("<!--PREFACE-->", PREFACE(
        "Pick a story below and watch the shell fill up: two real disagreements, then ten how-to jobs."))


def site() -> str:
    """The page as GitHub Pages serves it."""
    return (
        '<!doctype html>\n<html lang="en">\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">\n'
        + fragment())


def check_links(data: dict) -> None:
    """The page turns these into links, so nothing but https gets through."""
    urls = [p["url"] for j in data["journeys"] for p in j["pages"]]
    urls += [r["url"] for r in data["readings"]["disputed"]]
    urls += [s["source"][1] for k in ("everest", "link") for s in data.get(k, {"steps": []})["steps"]]
    bad = [u for u in urls if not u.startswith("https://")]
    if bad:
        raise ValueError(f"not an https link: {bad[0]!r}")


def main() -> None:
    ruler = Path(sys.argv[1])
    trail = json.loads((ruler / "experiments/explainer/trail.json").read_text("utf-8"))
    with tempfile.TemporaryDirectory() as tmp:
        data = {"everest": everest(Path(tmp)), "link": link(Path(tmp)), "journeys": journeys(trail, Path(tmp)),
                "readings": decide(readings(ruler / "experiments/doc_ordering"), Path(tmp))}
    check_links(data)
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), "utf-8")
    (DOCS / "journeys.html").write_text(site(), "utf-8")
    for j in data["journeys"]:
        last = len(j["steps"])
        live = sum(b is None for *_, b in j["facts"])
        print(f"{j['service']:<20}{len(j['pages']):>3} pages {last:>4} steps {j['claims']:>4} claims "
              f"{live:>3} still true {len({b for *_, b in j['facts'] if b}):>3} layers")
    r = data["readings"]
    print(f"{r['found']} matched, {len(r['disputed'])} disputed; patterns",
          Counter("".join("ABC"[sorted(set(x["said"]), key=x["said"].index).index(s)] for s in x["said"])
                  for x in r["disputed"]))
    for mode in ("fresh", "stale"):
        for q in (1, 2, 3):
            ends = [(x["said"], x["outcomes"][mode][q][-1]["surface"]) for x in r["disputed"]]
            print(f"{mode} quorum {q}: settled {sum(len(v) == 1 for _, v in ends)},",
                  f"flagged {sum(len(v) > 1 for _, v in ends)},",
                  f"odd one out won {sum(len(v) == 1 and said.count(v[0]) == 1 for said, v in ends)}")
    print(f"wrote {OUT} ({OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
