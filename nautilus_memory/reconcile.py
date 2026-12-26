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
* ``pending``       would sink something, but too few observers agree so far
* ``contested``     observers disagree about the same moment, so nothing sinks
* ``unmatched``     says something ended that was never recorded as true
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from itertools import groupby
from typing import Any, Iterable

from spiritwriter.fabric.shard import AtomKind, ShardAtom

from nautilus_memory.claims import Claim, Given, instant
from nautilus_memory.schema import Schema, text


# Bump when the same claims would give different layers. Stores built under
# older rules rebuild themselves when opened.
RULES = 4


class Kind(str, Enum):
    EVENT = "event"
    SUBSTITUTION = "substitution"
    RESTATEMENT = "restatement"
    PENDING = "pending"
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
    closed_by: str | None = None              # "replaced", "ended" or "withdrawn"
    observers: tuple[str, ...] = ()
    disputes: tuple[tuple[str, str | None], ...] = ()
    last_seen: str = ""                       # latest time anyone backed it
    given: Given = ()                         # assumptions it depends on

    @property
    def value(self) -> str:
        return self.renderings[-1][1]

    @property
    def agreement(self) -> int:
        """How many distinct observers have ever backed this."""
        return len({text(o) for o in self.observers})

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
            "last_seen": self.last_seen,
            **({"given": [list(g) for g in self.given]} if self.given else {}),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Fact:
        return cls(**{
            **d,
            "renderings": tuple(tuple(r) for r in d["renderings"]),
            "observers": tuple(d["observers"]),
            "disputes": tuple(tuple(x) for x in d["disputes"]),
            "given": tuple(tuple(g) for g in d.get("given", ())),
        })


def _covers(start: str, end: str | None, when: datetime) -> bool:
    return instant(start) <= when and (end is None or when < instant(end))


@dataclass(frozen=True)
class Timeline:
    entity: str
    facts: tuple[Fact, ...]
    verdicts: dict[str, Kind]        # claim id -> verdict
    undeclared: tuple[str, ...]      # undeclared keys holding several values


def fact_id(entity: str, key: str, canonical: str, given: Given = ()) -> str:
    """Two systems that never met compute the same id for the same fact."""
    condition = json.dumps(given, ensure_ascii=False) if given else ""
    return ShardAtom(text=condition, kind=AtomKind.FACT, entity=text(entity),
                     key=text(key), value=canonical).content_hash


@dataclass
class _Held:
    start: str
    renderings: list[tuple[str, str]]
    wordings: set[str]
    observers: set[str]
    last_seen: str
    disputes: list[tuple[str, str | None]] = field(default_factory=list)


_Side = dict[str, list[Claim]]  # canonical value -> claims


class _Track:
    """Folds one attribute's claims, oldest first."""

    def __init__(self, entity: str, key: str, schema: Schema, given: Given = ()):
        self.entity, self.key, self.schema, self.given = entity, key, schema, given
        self.held: dict[str, _Held] = {}
        self.done: list[Fact] = []
        self.verdicts: dict[str, Kind] = {}
        # Who backs each held value and when they last said so. While a question
        # is open: when it opened, who says a value ended, and which values were
        # already there.
        self.unsettled = False
        self.opened_at: datetime | None = None
        self.backers: dict[str, dict[str, datetime]] = defaultdict(dict)
        self.enders: dict[str, set[str]] = defaultdict(set)
        self.incumbents: set[str] = set()
        self.abandoned: set[str] = set()  # values whose last backer changed their mind

    def _finish(self, canonical: str, end: str | None = None, why: str | None = None):
        h = self.held.pop(canonical)
        # Votes about a sunk value are spent, whichever way they went.
        self.backers.pop(canonical, None)
        self.enders.pop(canonical, None)
        self.abandoned.discard(canonical)
        self.done.append(Fact(
            fact_id=fact_id(self.entity, self.key, canonical, self.given), key=self.key,
            canonical=canonical, renderings=tuple(h.renderings), start=h.start,
            end=end, closed_by=why, observers=tuple(sorted(h.observers)),
            disputes=tuple(h.disputes), last_seen=h.last_seen, given=self.given,
        ))

    def _plain(self, value: str) -> str:
        return self.schema.plain(self.key, value)

    def _wording(self, canonical: str, claims: list[Claim]) -> str:
        """Prefer wording that already has the declared swaps applied."""
        current = [c.value for c in claims
                   if self._plain(c.value) == canonical]
        return min(current or [c.value for c in claims])

    def _flag(self, when: str) -> None:
        for h in self.held.values():
            if not h.disputes or h.disputes[-1][1] is not None:
                h.disputes.append((when, None))

    def _settle(self, when: str) -> None:
        for h in self.held.values():
            if h.disputes and h.disputes[-1][1] is None:
                h.disputes[-1] = (h.disputes[-1][0], when)

    def _votes(self, canonical: str, now: datetime) -> int:
        """Observers backing a value: since the question opened, or still fresh."""
        attribute = self.schema.attribute(self.key)
        return sum(seen >= self.opened_at or attribute.fresh(seen, now)
                   for seen in self.backers[canonical].values())

    def _take_sides(self, asserted: _Side, ended: _Side, now: datetime) -> None:
        """Record where each observer stands. Only their latest word counts."""
        def leave(canonical: str, observer: str) -> None:
            if self.backers[canonical].pop(observer, None) and not self.backers[canonical]:
                self.abandoned.add(canonical)

        for canonical, claims in ended.items():
            for c in claims:
                leave(canonical, text(c.observer))
                if canonical in self.held or canonical in asserted:
                    self.enders[canonical].add(text(c.observer))
        choices: dict[str, set[str]] = defaultdict(set)
        for canonical, claims in asserted.items():
            for c in claims:
                choices[text(c.observer)].add(canonical)
        for observer, chosen in choices.items():
            for other in list(self.backers):
                leave(other, observer)
            unsaid = {v for v in chosen if any(text(c.observer) == observer for c in ended.get(v, ()))}
            for canonical in chosen:
                self.enders[canonical].discard(observer)
            # Naming two values at once, or saying and unsaying one, backs nothing.
            if len(chosen) == 1 and not unsaid:
                (canonical,) = chosen
                self.backers[canonical][observer] = now
                self.abandoned.discard(canonical)

    def step(self, group: list[Claim]) -> None:
        """Advance to one instant.

        A value sinks only when ``quorum`` distinct observers back its
        replacement or its end. A sighting from before the question opened
        counts only while it is fresh, so a stale one cannot vote down a change.
        """
        now = instant(group[0].at)
        when = min(c.at for c in group)  # same instant, maybe written differently
        asserted: _Side = defaultdict(list)
        ended: _Side = defaultdict(list)
        for c in group:
            side = ended if c.ended else asserted
            side[self.schema.canonical(self.key, c.value)].append(c)

        if not self.unsettled:
            self.enders = defaultdict(set)
            self.opened_at = now
            self.incumbents = set(self.held)
            self.abandoned = set()
        self._take_sides(asserted, ended, now)
        disputed = len(asserted) > 1 or bool(asserted.keys() & ended.keys())
        # Everyone who proposed these has since changed their mind.
        withdrawn = self.abandoned - self.incumbents - set(asserted)
        quorum = self.schema.attribute(self.key).quorum

        for canonical, claims in ended.items():
            if canonical in asserted:
                kind = Kind.CONTESTED
            elif canonical not in self.held:
                kind = Kind.UNMATCHED
            elif len(self.enders[canonical]) >= quorum:
                self._finish(canonical, when, "ended")
                kind = Kind.EVENT
            elif canonical in withdrawn:
                self._finish(canonical, when, "withdrawn")
                kind = Kind.EVENT
            else:
                kind = Kind.PENDING
            for i, c in enumerate(claims):
                self.verdicts[c.id] = (
                    Kind.RESTATEMENT if kind is Kind.EVENT and i else kind)

        opened = set(asserted) - set(self.held)
        for canonical, claims in asserted.items():
            wording = self._wording(canonical, claims)
            h = self.held.get(canonical)
            if h is None:
                self.held[canonical] = _Held(when, [(when, wording)], set(), set(), when)
            elif self._plain(h.renderings[-1][1]) != self._plain(wording):
                h.renderings.append((when, wording))

        sank = decided = False
        for canonical in sorted(withdrawn & set(self.held)):
            self._finish(canonical, when, "withdrawn")
            sank = True
        if asserted and not disputed:
            (winner,) = asserted
            decided = self._votes(winner, now) >= quorum
            if decided:
                for other in [v for v in self.held if v != winner]:
                    self._finish(other, when, "replaced")
                    sank = True

        self.unsettled = not decided and (
            disputed or len(self.held) > 1 or any(self.enders[v] for v in self.held))

        for canonical, claims in asserted.items():
            h = self.held[canonical]
            h.last_seen = when
            for i, c in enumerate(claims):
                plain = self._plain(c.value)
                if disputed:
                    kind = Kind.CONTESTED
                elif i == 0 and sank:
                    kind = Kind.EVENT
                elif i == 0 and canonical in opened:
                    kind = Kind.PENDING if self.unsettled else Kind.EVENT
                elif plain in h.wordings:
                    kind = Kind.RESTATEMENT
                else:
                    kind = Kind.SUBSTITUTION
                h.wordings.add(plain)
                h.observers.add(c.observer)
                self.verdicts[c.id] = kind

        if self.unsettled:
            self._flag(when)
        else:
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
    # attribute gives each value its own track, so they never do. Claims under
    # different assumptions describe different situations and never compete.
    tracks: dict[tuple[str, str, Given], list[Claim]] = defaultdict(list)
    for c in ordered:
        rival = "" if schema.attribute(c.key).holds == "one" else schema.canonical(c.key, c.value)
        tracks[(text(c.key), rival, c.given)].append(c)

    names: dict[str, str] = {}
    for c in ordered:
        names[text(c.key)] = min(names.get(text(c.key), c.key), c.key)

    facts: list[Fact] = []
    verdicts: dict[str, Kind] = {}
    for (key, _, given), members in tracks.items():
        track = _Track(ordered[0].entity, names[key], schema, given)
        for _, group in groupby(members, key=lambda c: instant(c.at)):
            track.step(list(group))
        track.close()
        facts += track.done
        verdicts |= track.verdicts

    facts.sort(key=lambda f: (text(f.key), instant(f.start), f.canonical, f.given))
    current: dict[tuple[str, Given], int] = defaultdict(int)
    for f in facts:
        if f.end is None:
            current[f.key, f.given] += 1
    undeclared = sorted({k for (k, _), n in current.items() if n > 1 and not schema.declared(k)})
    entity = min((c.entity for c in ordered), default="")
    return Timeline(entity, tuple(facts), verdicts, tuple(undeclared))
