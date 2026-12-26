"""Does scoring observers help? Made-up worlds, where we know the answer.

    python examples/credibility/run.py

Each world has 40 facts that can change over a year, and observers who are right
more or less often and mostly say nothing. Three ways of saying what is true at
the end are compared: whatever most voices said last, the Nautilus surface, and
the credibility scores. In the last world five observers copy each other and
nobody says so, which the scores cannot see.
"""

from __future__ import annotations

import random
from collections import Counter

from nautilus_memory import Attribute, Claim, Schema, credibility, reconcile

SCHEMA = Schema({"color": Attribute("one", fresh_for=90)})
COLORS = ("red", "green", "blue", "gold")
GOOD, POOR = {"ann": 0.9, "bea": 0.9, "cal": 0.85}, {"dan": 0.45, "eve": 0.4, "fay": 0.4, "gus": 0.35}
BLOC = [f"echo {i}" for i in range(5)]


def world(seed: int, changes: float = 0.0, bloc: str | None = None, decline: bool = False):
    rng = random.Random(seed)
    people = GOOD if bloc else GOOD | POOR
    claims, truth = [], {}
    wrong = lambda now: rng.choice([c for c in COLORS if c != now])
    for n in range(40):
        house, now = f"house {n}", rng.choice(COLORS)
        for month in range(1, 13):
            if rng.random() < changes:
                now = wrong(now)
            at = f"2026-{month:02d}-01"
            say = lambda who, value, **kw: claims.append(Claim(house, "color", value, at, who, observed_at=at, **kw))
            for who, right in people.items():
                if rng.random() < 0.25:
                    if decline and who in GOOD and month > 6:
                        right = 0.2   # the good ones go bad halfway through the year
                    elif decline and who not in GOOD and month > 6:
                        right = 0.8
                    say(who, now if rng.random() < right else wrong(now))
            if bloc and rng.random() < 0.25:
                value = now if rng.random() < 0.4 else wrong(now)
                for who in BLOC:
                    say(who, value, source=f"the rumour about {house}, {at}" if bloc == "declared" else None)
        truth[house] = now
    return claims, truth


def grade(claims: list[Claim], truth: dict[str, str]) -> dict[str, float]:
    scored, fixed = credibility(claims, SCHEMA), credibility(claims, SCHEMA, remembers="evergreen")
    pick = lambda by, house: max(COLORS, key=lambda v: by.belief(house, "color", v) or 0)
    got: Counter = Counter()
    asked = 0
    for house, now in truth.items():
        mine = [c for c in claims if c.entity == house]
        if not mine:
            continue
        asked += 1
        last = {c.observer: c.value for c in sorted(mine, key=lambda c: c.at)}
        top = Counter(last.values()).most_common()
        got["most voices"] += (now in [v for v, n in top if n == top[0][1]]) / sum(n == top[0][1] for _, n in top)
        held = [f for f in reconcile(mine, SCHEMA).facts if f.end is None]
        got["surface, settled"] += len(held) == 1
        got["surface, settled and right"] += len(held) == 1 and held[0].canonical == now
        got["scores, never forgetting"] += pick(fixed, house) == now
        got["scores"] += pick(scored, house) == now
    return {k: v / asked for k, v in got.items()} | {"agreed": scored.agreed}


WORLDS = {
    "some observers are poor": {},
    "and the facts change": {"changes": 0.08},
    "and the observers change": {"changes": 0.08, "decline": True},
    "five copy, and say so": {"changes": 0.04, "bloc": "declared"},
    "five copy, and don't say": {"changes": 0.04, "bloc": "hidden"},
}


def main(seeds: int = 5) -> dict[str, dict[str, float]]:
    results = {}
    for name, kw in WORLDS.items():
        runs = [grade(*world(seed, **kw)) for seed in range(seeds)]
        results[name] = {k: sum(r[k] for r in runs) / seeds for k in runs[0]}
    return results


if __name__ == "__main__":
    for name, r in main().items():
        print(f"\n{name}")
        for k, v in r.items():
            print(f"  {k:<28}{v:.0%}")
    print("\nHow reliable the scores think everyone is, in the second world (truth in brackets)")
    for s in credibility(world(0, changes=0.08)[0], SCHEMA).scores:
        print(f"  {s.observer}: {s.right:.2f} ({(GOOD | POOR)[s.observer]:.2f})")
