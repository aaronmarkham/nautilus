"""The reconciliation run: a pure function from claims to a timeline.

Nothing here updates state in place. The whole history of a place is
recomputed from its claims, so running it twice, or feeding it the same claims
in a different order, gives the same answer. That is what makes a late or
corrected claim safe: it lands where it belongs in time and the layers above
it come out right.

Each claim gets one verdict:

* ``event``         something opened, sank, or both
* ``substitution``  the same fact after a declared swap
* ``restatement``   the same fact again
* ``contested``     observers disagree about the same moment, so nothing sinks
* ``unmatched``     says something ended that was never recorded as true
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from itertools import groupby
from typing import Any, Iterable

from spiritwriter.fabric.shard import AtomKind, ShardAtom

from nautilus_memory.claims import Claim, instant
from nautilus_memory.schema import Schema, text


class Kind(str, Enum):
    EVENT = "event"
    SUBSTITUTION = "substitution"
    RESTATEMENT = "restatement"
    CONTESTED = "contested"
    UNMATCHED = "unmatched"


@dataclass(frozen=True)
class Fact:
    """One value, over the interval ``[start, end)`` in which it held."""

    fact_id: str                              # computed, never assigned
    key: str
    canonical: str
    renderings: tuple[tuple[str, str], ...]   # (since, wording), oldest first
    start: str
    end: str | None = None
    closed_by: str | None = None              # "replaced" or "ended"
    observers: tuple[str, ...] = ()
    disputes: tuple[tuple[str, str | None], ...] = ()

    @property
    def value(self) -> str:
        return self.renderings[-1][1]

    @property
    def agreement(self) -> int:
        """How many distinct observers back this. Recorded, not yet acted on."""
        return len(self.observers)

    @property
    def contested(self) -> bool:
        """Still unsettled when the interval ended, or now if it is open."""
        return bool(self.disputes) and self.disputes[-1][1] is None

    def value_at(self, when: str) -> str:
        said = [v for since, v in self.renderings if instant(since) <= instant(when)]
        return said[-1] if said else self.renderings[0][1]

    def contested_at(self, when: str) -> bool:
        return any(_covers(a, b, instant(when)) for a, b in self.disputes)

    def held_at(self, when: str) -> bool:
        return _covers(self.start, self.end, instant(when))

    def to_dict(self) -> dict[str, Any]:
        return {
            "fact_id": self.fact_id, "key": self.key, "canonical": self.canonical,
            "renderings": [list(r) for r in self.renderings],
            "start": self.start, "end": self.end, "closed_by": self.closed_by,
            "observers": list(self.observers),
            "disputes": [list(d) for d in self.disputes],
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Fact:
        return cls(**{
            **d,
            "renderings": tuple(tuple(r) for r in d["renderings"]),
            "observers": tuple(d["observers"]),
            "disputes": tuple(tuple(x) for x in d["disputes"]),
        })


def _covers(start: str, end: str | None, when: datetime) -> bool:
    return instant(start) <= when and (end is None or when < instant(end))


@dataclass(frozen=True)
class Timeline:
    entity: str
    facts: tuple[Fact, ...]
    verdicts: dict[str, Kind]        # claim id -> verdict
    undeclared: tuple[str, ...]      # undeclared keys holding several values


def fact_id(entity: str, key: str, canonical: str) -> str:
    """Two systems that never met compute the same id for the same fact."""
    return ShardAtom(text="", kind=AtomKind.FACT, entity=text(entity),
                     key=text(key), value=canonical).content_hash


@dataclass
class _Held:
    start: str
    renderings: list[tuple[str, str]]
    wordings: set[str]
    observers: set[str]
    disputes: list[tuple[str, str | None]] = field(default_factory=list)


class _Track:
    """Folds one attribute's claims, oldest first."""

    def __init__(self, entity: str, key: str, schema: Schema):
        self.entity, self.key, self.schema = entity, key, schema
        self.held: dict[str, _Held] = {}
        self.done: list[Fact] = []
        self.verdicts: dict[str, Kind] = {}

    def _finish(self, canonical: str, end: str | None = None, why: str | None = None):
        h = self.held.pop(canonical)
        self.done.append(Fact(
            fact_id=fact_id(self.entity, self.key, canonical), key=self.key,
            canonical=canonical, renderings=tuple(h.renderings), start=h.start,
            end=end, closed_by=why, observers=tuple(sorted(h.observers)),
            disputes=tuple(h.disputes),
        ))

    def _plain(self, value: str) -> str:
        return self.schema.plain(self.key, value)

    def _wording(self, canonical: str, claims: list[Claim]) -> str:
        """Prefer wording that already has the declared swaps applied."""
        current = [c.value for c in claims
                   if self._plain(c.value) == canonical]
        return min(current or [c.value for c in claims])

    def _settle(self, when: str) -> None:
        for h in self.held.values():
            if h.disputes and h.disputes[-1][1] is None:
                h.disputes[-1] = (h.disputes[-1][0], when)

    def step(self, group: list[Claim]) -> None:
        when = min(c.at for c in group)  # same instant, maybe written differently
        asserted: dict[str, list[Claim]] = defaultdict(list)
        ended: dict[str, list[Claim]] = defaultdict(list)
        for c in group:
            side = ended if c.ended else asserted
            side[self.schema.canonical(self.key, c.value)].append(c)

        for canonical, claims in ended.items():
            if canonical in asserted:
                kind = Kind.CONTESTED
            elif canonical in self.held:
                self._finish(canonical, when, "ended")
                kind = Kind.EVENT
            else:
                kind = Kind.UNMATCHED
            for i, c in enumerate(claims):
                self.verdicts[c.id] = (
                    Kind.RESTATEMENT if kind is Kind.EVENT and i else kind)

        disputed = len(asserted) > 1 or bool(asserted.keys() & ended.keys())
        sank = False
        if asserted and not disputed:
            for other in [v for v in self.held if v not in asserted]:
                self._finish(other, when, "replaced")
                sank = True

        for canonical, claims in asserted.items():
            h = self.held.get(canonical)
            opened = h is None
            wording = self._wording(canonical, claims)
            if h is None:
                h = self.held[canonical] = _Held(when, [(when, wording)], set(), set())
            elif self._plain(h.renderings[-1][1]) != self._plain(wording):
                h.renderings.append((when, wording))
            for i, c in enumerate(claims):
                plain = self._plain(c.value)
                if disputed:
                    kind = Kind.CONTESTED
                elif i == 0 and (opened or sank):
                    kind = Kind.EVENT
                elif plain in h.wordings:
                    kind = Kind.RESTATEMENT
                else:
                    kind = Kind.SUBSTITUTION
                h.wordings.add(plain)
                h.observers.add(c.observer)
                self.verdicts[c.id] = kind

        if disputed:
            for h in self.held.values():
                if not h.disputes or h.disputes[-1][1] is not None:
                    h.disputes.append((when, None))
        elif asserted or len(self.held) <= 1:
            self._settle(when)

    def close(self) -> None:
        for canonical in list(self.held):
            self._finish(canonical)


def reconcile(claims: Iterable[Claim], schema: Schema) -> Timeline:
    """Fold every claim about one entity into its timeline."""
    unique = {c.id: c for c in claims}
    ordered = [c for _, c in sorted(unique.items(), key=lambda kv: (instant(kv[1].at), kv[0]))]
    if len({text(c.entity) for c in ordered}) > 1:
        raise ValueError("reconcile takes claims about one entity at a time")

    # A "one" attribute is a single track, so values compete. A "many"
    # attribute gives each value its own track, so they never do.
    tracks: dict[tuple[str, str], list[Claim]] = defaultdict(list)
    for c in ordered:
        rival = "" if schema.attribute(c.key).holds == "one" else schema.canonical(c.key, c.value)
        tracks[(text(c.key), rival)].append(c)

    names: dict[str, str] = {}
    for c in ordered:
        names[text(c.key)] = min(names.get(text(c.key), c.key), c.key)

    facts: list[Fact] = []
    verdicts: dict[str, Kind] = {}
    for (key, _), members in tracks.items():
        track = _Track(ordered[0].entity, names[key], schema)
        for _, group in groupby(members, key=lambda c: instant(c.at)):
            track.step(list(group))
        track.close()
        facts += track.done
        verdicts |= track.verdicts

    facts.sort(key=lambda f: (text(f.key), instant(f.start), f.canonical))
    current: dict[str, int] = defaultdict(int)
    for f in facts:
        if f.end is None:
            current[f.key] += 1
    undeclared = sorted(k for k, n in current.items() if n > 1 and not schema.declared(k))
    entity = min((c.entity for c in ordered), default="")
    return Timeline(entity, tuple(facts), verdicts, tuple(undeclared))
