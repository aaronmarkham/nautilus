"""Spotting two statements that may mean the same thing. It only ever suggests.

Text that looks alike can say the opposite: "retry limit is 3" and "retry limit
is 5" are nearly the same string. So nothing is merged on a score. A pair worth
a look is suggested, with whatever makes it doubtful, and people then say
whether the two mean the same, which is a claim like any other
(``Claim(same_as=...)``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from itertools import combinations
from typing import Callable, Iterable

from spiritwriter.fabric import fuzzy_score

from nautilus_memory.reconcile import Fact
from nautilus_memory.schema import text, wording

_NO = {"not", "no", "never", "without", "avoid", "stop", "disable", "disabled", "unless", "except"}
_FILLER = {"a", "an", "the", "to", "of", "is", "are", "be", "you", "we", "it", "that", "this", "please",
           "always", "should", "must", "do", "does"}


@dataclass(frozen=True)
class Similar:
    """Two facts on the surface that might be one."""

    a: Fact
    b: Fact
    score: float              # 0 to 1, how alike they look
    doubts: tuple[str, ...]   # reasons they may not mean the same


def likeness(a: str, b: str) -> float:
    """How alike two statements look: as spelled, or by the words they share."""
    a, b = wording(a), wording(b)
    if a == b:
        return 1.0
    x, y = _words(a), _words(b)
    shared = len(x & y) / len(x | y) if x and y else 0.0
    return max(fuzzy_score(a, b), shared)


def doubts(a: str, b: str) -> tuple[str, ...]:
    """What could make two alike statements differ in meaning."""
    a, b = wording(a), wording(b)
    out = []
    if len(_NO & set(re.findall(r"\w+", a))) % 2 != len(_NO & set(re.findall(r"\w+", b))) % 2:
        out.append("one says not")
    if re.findall(r"\d+(?:\.\d+)*", a) != re.findall(r"\d+(?:\.\d+)*", b):
        out.append("the numbers differ")
    return tuple(out)


def similar(facts: Iterable[Fact], least: float = 0.6,
            score: Callable[[str, str], float] = likeness) -> tuple[Similar, ...]:
    """Pairs that might mean the same, most alike first.

    Only facts about the same thing in the same state are compared. Pass your own
    ``score`` to compare by meaning, for example with embeddings.
    """
    ordered = sorted(facts, key=lambda f: (text(f.key), f.given, f.canonical))
    out = []
    for a, b in combinations(ordered, 2):
        if (text(a.key), a.given) == (text(b.key), b.given):
            alike = score(a.value, b.value)
            if alike >= least:
                out.append(Similar(a, b, round(alike, 2), doubts(a.value, b.value)))
    return tuple(sorted(out, key=lambda s: (-s.score, s.a.canonical, s.b.canonical)))


def _words(statement: str) -> set[str]:
    """The words that carry it, with common endings off, so "running tests" meets "run the test"."""
    out = set()
    for w in re.findall(r"\w+", statement):
        if w in _FILLER:
            continue
        for end in ("ing", "ed", "es", "s"):
            if w.endswith(end) and len(w) - len(end) >= 3:
                w = w[: -len(end)]
                break
        out.add(w[:-1] if len(w) > 3 and w[-1] == w[-2] else w)
    return out
