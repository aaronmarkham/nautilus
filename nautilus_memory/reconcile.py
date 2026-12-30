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
* ``unmatched``     ends or corrects something that was never recorded as true
* ``correction``    takes back something that was never true
* ``struck``        an earlier claim that a correction took back

A correction is not a change. "The fort was torn down" belongs in the past, so
the fort sinks. "There never was a fort" means the claims were wrong, so they
are set aside and the timeline is folded again as if they had not been made.
Whatever they had pushed down comes back up.

**How votes are weighed is a placeholder.** A denial with no source counts for
less, denials alone need sources to sink anything, and observers citing the same
source are one vote. Those are fixed rules of thumb. They never ask whether a
source is any good. The field that does is called truth discovery, and
docs/design.md says where to start. ``_votes`` and ``_against`` are the places to
swap a better model in.
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import Enum
from fractions import Fraction
from itertools import groupby
from typing import Any, Iterable, NamedTuple

from spiritwriter.fabric.shard import AtomKind, ShardAtom

from nautilus_memory.claims import Claim, Given, instant, same_voice
from nautilus_memory.schema import Attribute, Schema, text


# Bump when the same claims would give different layers. Stores built under
# older rules rebuild themselves when opened.
RULES = 14


class Kind(str, Enum):
    EVENT = "event"
    SUBSTITUTION = "substitution"
    RESTATEMENT = "restatement"
    PENDING = "pending"
    CONTESTED = "contested"
    UNMATCHED = "unmatched"
    CORRECTION = "correction"
    STRUCK = "struck"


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
    replaced_by: str | None = None            # the value that took its place
    closed_by_whom: tuple[str, ...] = ()      # observers whose votes sank it
    doubted_by: tuple[str, ...] = ()          # say it was never true, too few to strike it
    unverified: tuple[str, ...] = ()          # observers whose word got no vote
    unverified_since: str | None = None       # strangers had it from here, before anyone trusted did
    kind: str = "fact"                        # what sort of thing it is, see schema.KINDS
    independent: int | None = None            # voices once shared sources count as one, if that is fewer
    shared_task: str | None = None            # set if every voice behind it was on this one task

    @property
    def value(self) -> str:
        return self.renderings[-1][1]

    @property
    def agreement(self) -> int:
        """How many distinct observers whose word counts have ever backed this."""
        return len({same_voice(o) for o in self.observers} - {same_voice(o) for o in self.unverified})

    @property
    def voices(self) -> int:
        """Like ``agreement``, but people who cite the same source are one voice."""
        return self.agreement if self.independent is None else self.independent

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
        return _covers(self.unverified_since or self.start, self.end, instant(when))

    def unverified_at(self, when: str) -> bool:
        """Did it rest on nothing but unverified claims then?"""
        return bool(self.unverified) and (not self.agreement or instant(when) < instant(self.start))

    def to_dict(self) -> dict[str, Any]:
        return {
            "fact_id": self.fact_id, "key": self.key, "canonical": self.canonical,
            "renderings": [list(r) for r in self.renderings],
            "start": self.start, "end": self.end, "closed_by": self.closed_by,
            "observers": list(self.observers),
            "disputes": [list(d) for d in self.disputes],
            "last_seen": self.last_seen,
            **({"given": [list(g) for g in self.given]} if self.given else {}),
            "replaced_by": self.replaced_by, "closed_by_whom": list(self.closed_by_whom),
            "doubted_by": list(self.doubted_by),
            **({"unverified": list(self.unverified)} if self.unverified else {}),
            **({"unverified_since": self.unverified_since} if self.unverified_since else {}),
            **({"kind": self.kind} if self.kind != "fact" else {}),
            **({"independent": self.independent} if self.independent is not None else {}),
            **({"shared_task": self.shared_task} if self.shared_task else {}),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Fact:
        return cls(**{
            **d,
            "renderings": tuple(tuple(r) for r in d["renderings"]),
            "observers": tuple(d["observers"]),
            "disputes": tuple(tuple(x) for x in d["disputes"]),
            "given": tuple(tuple(g) for g in d.get("given", ())),
            "closed_by_whom": tuple(d.get("closed_by_whom", ())),
            "doubted_by": tuple(d.get("doubted_by", ())),
            "unverified": tuple(d.get("unverified", ())),
        })


def _covers(start: str, end: str | None, when: datetime) -> bool:
    return instant(start) <= when and (end is None or when < instant(end))


@dataclass(frozen=True)
class Struck:
    """Something once on record that was never true. Kept, but out of the layers."""

    key: str
    value: str
    start: str
    end: str | None
    given: Given
    claimed_by: tuple[str, ...]
    struck_by: tuple[str, ...]
    struck_at: str               # when we learned it was wrong


@dataclass(frozen=True)
class Timeline:
    entity: str
    facts: tuple[Fact, ...]
    verdicts: dict[str, Kind]        # claim id -> verdict
    undeclared: tuple[str, ...]      # undeclared keys holding several values
    struck: tuple[Struck, ...] = ()  # taken back by corrections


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
    unverified: set[str] = field(default_factory=set)
    tasks: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))  # voice -> tasks
    votes: dict[str, _Vote] = field(default_factory=dict)   # everyone who ever backed it

    def independent(self) -> int | None:
        voices = _votes(self.votes)
        return voices if voices < sum(v.counts for v in self.votes.values()) else None

    def shared_task(self) -> str | None:
        """The task every voice was on, if there are several and they share one."""
        shared = set.intersection(*self.tasks.values()) if len(self.tasks) > 1 else set()
        return min(shared, default=None)


_Side = dict[str, list[Claim]]  # canonical value -> claims


class _Vote(NamedTuple):
    seen: datetime
    sources: frozenset[str] = frozenset()  # everything they went on, folded
    tasks: frozenset[str] = frozenset()
    counts: bool = True  # False if the schema wants signatures and this has no trusted one


_Votes = dict[str, _Vote]  # folded voice (a session, or an observer) -> where they stand


def _cast(votes: _Votes, who: str, c: Claim, seen: datetime, counts: bool,
          before: _Vote | None = None) -> None:
    """Record a vote. Repeating yourself without your source doesn't lose it."""
    had = votes.get(who) or before or _Vote(seen)
    new = lambda said: frozenset({text(said or "")} - {""})
    votes[who] = _Vote(seen, had.sources | new(c.source), had.tasks | new(c.task), counts)


def _votes(votes: _Votes) -> int:
    """Independent voices. However many people cite one source, it is one voice.

    Someone with several sources can speak for any one of them, so this is the
    most people who can each be paired with a source of their own.
    """
    votes = {who: v for who, v in votes.items() if v.counts}
    speaks_for: dict[str, str] = {}

    def pair(who: str, tried: set[str]) -> bool:
        for source in sorted(votes[who].sources - tried):
            tried.add(source)
            if source not in speaks_for or pair(speaks_for[source], tried):
                speaks_for[source] = who
                return True
        return False

    return sum(pair(who, set()) if votes[who].sources else 1 for who in sorted(votes))


def _against(denials: _Votes, attribute: Attribute, rival: _Votes | None = None) -> tuple[Fraction, int]:
    """What a challenge weighs, and how many of its voices have something to show.

    Someone who names what is true instead can be checked, so they count in
    full. So does a denial with a source. A bare denial only adds its discount.
    """
    weight = attribute.denial_weight
    rival = rival or {}
    denials = {who: v for who, v in denials.items() if v.counts and who not in rival}  # nobody votes twice
    solid = _votes({**rival, **{who: v for who, v in denials.items() if v.sources or weight == 1}})
    bare = 0 if weight == 1 else sum(not v.sources for v in denials.values())
    return solid + weight * bare, solid


class _Track:
    """Folds one attribute's claims, oldest first."""

    def __init__(self, entity: str, key: str, schema: Schema, given: Given = ()):
        self.entity, self.key, self.schema, self.given = entity, key, schema, given
        self.held: dict[str, _Held] = {}
        self.done: list[Fact] = []
        self.names: dict[str, str] = {}   # folded observer name -> as written
        self.left: dict[str, set[str]] = defaultdict(set)  # who took a proposal back
        self.verdicts: dict[str, Kind] = {}
        # Who backs each value, who says it ended, and when they last said so.
        # While a question is open: when it opened, and what was already there.
        self.unsettled = False
        self.opened_at: datetime | None = None
        self.backers: dict[str, _Votes] = defaultdict(dict)
        self.enders: dict[str, _Votes] = defaultdict(dict)
        self.clock: datetime | None = None  # what freshness is measured against
        self.incumbents: set[str] = set()
        self.abandoned: set[str] = set()  # values whose last backer changed their mind

    def _name(self, c: Claim) -> str:
        return self.schema.voice(c)[0]

    def _votes(self, c: Claim) -> bool:
        return self.schema.voice(c)[1]

    def _finish(self, canonical: str, end: str | None = None, why: str | None = None,
                by: str | None = None):
        cast = lambda votes: {who for who, v in self._counted(votes).items() if v.counts}
        voters = {"replaced": cast(self.backers[by]) | cast(self.enders[canonical]) if by else (),
                  "ended": cast(self.enders[canonical]),
                  "withdrawn": self.left.get(canonical, ())}.get(why or "", ())
        whom = tuple(sorted(self.names[v] for v in voters))
        h = self.held.pop(canonical)
        # Votes about a sunk value are spent, whichever way they went. A rival
        # that never took hold is different: its backers may be early, so their
        # word is kept, and counts for as long as it is fresh.
        early = self.backers.pop(canonical, None)
        if why == "replaced" and canonical not in self.incumbents and early:
            self.backers[canonical] = early
        self.enders.pop(canonical, None)
        self.left.pop(canonical, None)
        self.abandoned.discard(canonical)
        if end and instant(end) == instant(h.start):
            return  # raised without a vote and settled in the same instant, so it never held
        self.done.append(Fact(
            fact_id=fact_id(self.entity, self.key, canonical, self.given), key=self.key,
            canonical=canonical, renderings=tuple(h.renderings), start=h.start,
            end=end, closed_by=why, observers=tuple(sorted(h.observers)),
            disputes=tuple(h.disputes), last_seen=h.last_seen, given=self.given,
            replaced_by=self.held[by].renderings[-1][1] if by else None, closed_by_whom=whom,
            kind=self.schema.attribute(self.key).kind,
            unverified=tuple(sorted(h.unverified)), shared_task=h.shared_task(), independent=h.independent(),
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

    def _fresh(self, seen: datetime) -> bool:
        return self.schema.attribute(self.key).fresh(seen, self.clock)

    def _counted(self, votes: _Votes) -> _Votes:
        """Votes that count: cast since the question opened, or still fresh."""
        return {who: v for who, v in votes.items() if v.seen >= self.opened_at or self._fresh(v.seen)}

    def _ends(self, canonical: str) -> bool:
        """Is there enough to say it's over, without saying what came next?"""
        attribute = self.schema.attribute(self.key)
        weight, solid = _against(self._counted(self.enders[canonical]), attribute)
        return solid >= attribute.quorum and weight >= self._needed(canonical)

    def _wins(self, winner: str) -> bool:
        """Can this value replace everything else held?

        It needs the quorum behind it by name. Denials of the old value then
        help it over the line, but they never choose the winner.
        """
        attribute = self.schema.attribute(self.key)
        behind = self._counted(self.backers[winner])
        return _votes(behind) >= attribute.quorum and all(
            _against(self._counted(self.enders[v]), attribute, behind)[0] >= self._needed(v)
            for v in self.held if v != winner)

    def _needed(self, canonical: str) -> int:
        """Votes it takes to sink a held value, given who still vouches for it.

        Only fresh backing counts, so a fact nobody has seen lately gets easier
        to replace, and a real change can always win in the end.
        """
        return self.schema.attribute(self.key).needed(
            _votes({who: v for who, v in self.backers[canonical].items() if self._fresh(v.seen)}))

    def _take_sides(self, asserted: _Side, ended: _Side, now: datetime) -> None:
        """Record where each observer stands. Only their latest word counts."""
        stood = {v: dict(votes) for v, votes in self.backers.items()}

        def leave(canonical: str, observer: str) -> None:
            if self.backers[canonical].pop(observer, None):
                self.left[canonical].add(observer)
                if not self.backers[canonical]:
                    self.abandoned.add(canonical)

        for canonical, claims in ended.items():
            for c in claims:
                leave(canonical, same_voice(self._name(c)))
                if canonical in self.held or canonical in asserted:
                    _cast(self.enders[canonical], same_voice(self._name(c)), c, now, self._votes(c))
        choices: dict[str, set[str]] = defaultdict(set)
        for canonical, claims in asserted.items():
            for c in claims:
                choices[same_voice(self._name(c))].add(canonical)
        for observer, chosen in choices.items():
            for other in list(self.backers):
                leave(other, observer)
            unsaid = {v for v in chosen if any(same_voice(self._name(c)) == observer for c in ended.get(v, ()))}
            for canonical in chosen:
                self.enders[canonical].pop(observer, None)
            # Naming two values at once, or saying and unsaying one, backs nothing.
            if len(chosen) == 1 and not unsaid:
                (canonical,) = chosen
                for c in asserted[canonical]:
                    if same_voice(self._name(c)) == observer:
                        _cast(self.backers[canonical], observer, c, now, self._votes(c),
                              stood.get(canonical, {}).get(observer))
                self.abandoned.discard(canonical)

    def step(self, group: list[Claim]) -> None:
        """Advance to one instant.

        A value sinks only when enough distinct observers back its replacement
        or its end: the quorum, or more if the value is well supported. A
        sighting from before the question opened counts only while it is fresh,
        so a stale one cannot vote down a change.
        """
        now = instant(group[0].at)
        votes = self._votes(group[0])  # the same for the whole group
        # A claim about the future must not make today's sightings look old.
        self.clock = min(now, max(_learned(c) for c in group))
        when = min(c.at for c in group)  # same instant, maybe written differently
        asserted: _Side = defaultdict(list)
        ended: _Side = defaultdict(list)
        for c in group:
            self.names[same_voice(self._name(c))] = min(self.names.get(same_voice(self._name(c)), self._name(c)), self._name(c))
            side = ended if c.ended else asserted
            side[self.schema.canonical(self.key, c.value)].append(c)

        if not self.unsettled:
            self.opened_at = now
            self.incumbents = set(self.held)
            self.left = defaultdict(set)
            self.abandoned = set()
        self._take_sides(asserted, ended, now)
        disputed = len(asserted) > 1 or bool(asserted.keys() & ended.keys())
        # Everyone who proposed these has since changed their mind.
        withdrawn = self.abandoned - self.incumbents - set(asserted)
        before = set(self.held)

        for canonical in ended:
            if canonical in asserted or canonical not in self.held:
                continue
            if votes and self._ends(canonical):
                self._finish(canonical, when, "ended")
            elif canonical in withdrawn:
                self._finish(canonical, when, "withdrawn")

        opened = set(asserted) - set(self.held)
        for canonical, claims in asserted.items():
            wording = self._wording(canonical, claims)
            h = self.held.get(canonical)
            if h is None:
                self.held[canonical] = h = _Held(when, [(when, wording)], set(), set(), when)
                # Anyone who proposed it before it took hold still stands behind it.
                for who, v in self._counted(self.backers[canonical]).items():
                    h.observers.add(self.names[who])
                    h.votes[who] = v
                    if v.counts:
                        h.tasks[who] |= v.tasks
                    else:
                        h.unverified.add(self.names[who])
            elif self._plain(h.renderings[-1][1]) != self._plain(wording) and not self.schema.reworded(self.key, wording):
                h.renderings.append((when, wording))

        sank = decided = False
        for canonical in sorted(withdrawn & set(self.held)):
            self._finish(canonical, when, "withdrawn")
            sank = True
        if asserted and not disputed:
            (winner,) = asserted
            decided = votes and self._wins(winner)
        elif votes and not asserted and any(v in self.held for v in ended):
            # A denial can tip the balance for a rival already on the table. It
            # can't dismiss a new report by itself, so only newcomers can gain.
            tipped = [v for v in self.held if v not in self.incumbents and v not in ended and self._wins(v)]
            if len(tipped) == 1:
                (winner,), decided = tipped, True
        if decided:
            for other in [v for v in self.held if v != winner]:
                self._finish(other, when, "replaced", winner)
                sank = True

        self.unsettled = not decided and (
            disputed or len(self.held) > 1 or any(self._counted(self.enders[v]) for v in self.held))

        for canonical, claims in ended.items():
            kind = (Kind.CONTESTED if canonical in asserted else Kind.UNMATCHED if canonical not in before
                    else Kind.PENDING if canonical in self.held else Kind.EVENT)
            for i, c in enumerate(claims):
                self.verdicts[c.id] = Kind.RESTATEMENT if kind is Kind.EVENT and i else kind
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
                h.observers.add(self._name(c))
                _cast(h.votes, same_voice(self._name(c)), c, now, self._votes(c))
                if self._votes(c):
                    h.tasks[same_voice(self._name(c))] |= {text(c.task)} if c.task else set()
                else:
                    h.unverified.add(self._name(c))
                self.verdicts[c.id] = kind

        if self.unsettled:
            self._flag(when)
        else:
            self._settle(when)

    def close(self) -> None:
        for canonical in list(self.held):
            self._finish(canonical)


def _fold(ordered: list[Claim], schema: Schema) -> tuple[list[Fact], dict[str, Kind]]:
    # A "one" attribute is a single track, so values compete. A "many"
    # attribute gives each value its own track, so they never do. Claims under
    # different assumptions describe different situations and never compete.
    tracks: dict[tuple[str, str, Given], list[Claim]] = defaultdict(list)
    names: dict[str, str] = {}
    for c in ordered:
        rival = "" if schema.attribute(c.key).holds == "one" else schema.canonical(c.key, c.value)
        tracks[(text(c.key), rival, c.given)].append(c)
        names[text(c.key)] = min(names.get(text(c.key), c.key), c.key)

    facts: list[Fact] = []
    verdicts: dict[str, Kind] = {}
    for (key, _, given), members in tracks.items():
        track = _Track(ordered[0].entity, names[key], schema, given)
        # Claims with no vote go first at each instant and in a step of their own,
        # so they can't stand in the way of what the others settle there.
        members.sort(key=lambda c: (instant(c.at), schema.voice(c)[1]))
        for _, group in groupby(members, key=lambda c: (instant(c.at), schema.voice(c)[1])):
            track.step(list(group))
        track.close()
        facts += track.done
        verdicts |= track.verdicts
    facts.sort(key=lambda f: (text(f.key), instant(f.start), f.canonical, f.given))
    return facts, verdicts


def _learned(c: Claim) -> datetime:
    return instant(c.observed_at or c.at)


def _weigh(fact: Fact, said: list[Claim], against: list[Claim], schema: Schema):
    """Replay one disputed episode in the order its claims were learned.

    Returns the claims taken back, a verdict per correction, who is left
    doubting, and who struck it when, if nothing is left standing.
    """
    attribute = schema.attribute(fact.key)
    events = sorted([(_learned(c), c.never, c.id, c) for c in said + against], key=lambda e: e[:3])
    standing: dict[str, Claim] = {}
    backing: _Votes = {}
    doubting: dict[str, Claim] = {}
    doubts: _Votes = {}
    gone: set[str] = set()
    verdicts: dict[str, Kind] = {}
    last: tuple[tuple[str, ...], str] | None = None
    for when, never, _, c in events:
        name, counts = schema.voice(c)
        who = same_voice(name)
        if not never:
            standing[c.id] = c
            _cast(backing, who, c, when, counts)
            doubting.pop(who, None), doubts.pop(who, None)
            continue
        if not standing:
            verdicts[c.id] = Kind.UNMATCHED  # nothing had been claimed yet, or it is already struck
            continue
        own = {i for i, x in standing.items() if same_voice(schema.voice(x)[0]) == who}
        backing.pop(who, None)
        doubting[who] = c
        _cast(doubts, who, c, when, counts)
        # Saying it ended still vouches that it was there, so only taking it
        # back, or time, removes someone from its defence.
        weight, solid = _against(doubts, attribute)
        enough = counts and solid >= attribute.quorum and weight >= attribute.needed(
            _votes({who: v for who, v in backing.items() if attribute.fresh(v.seen, when)}))
        taken = set(standing) if enough else own
        gone |= taken
        for i in taken:
            del standing[i]
        verdicts[c.id] = Kind.CORRECTION if taken else Kind.PENDING
        if not standing:
            verdicts |= {x.id: Kind.CORRECTION for x in doubting.values()}
            last = tuple(sorted({schema.voice(x)[0] for x in doubting.values()})), c.observed_at or c.at
            backing, doubting, doubts = {}, {}, {}  # spent: striking new evidence takes new votes
    return gone, verdicts, list(doubting.values()), last if not standing else None


def _correct(claims: list[Claim], corrections: list[Claim], schema: Schema):
    """Decide which claims the corrections take back.

    Anyone can take back their own word. For a session, that is only while it
    lasts: a later one is a new witness, even under the same name. Taking back other people's follows the
    same rule as sinking a fact: the quorum, or more if it is well supported.
    Support here is judged by when things were said, since a correction weighs
    testimony about the past. Only what was claimed before a correction is
    affected, so fresh evidence can put a struck fact back on record.
    """
    void: set[str] = set()
    struck: list[Struck] = []
    doubts: list[tuple[Claim, str]] = []
    verdicts: dict[str, Kind] = {}
    waiting = corrections
    while waiting:
        live = [c for c in claims if c.id not in void]
        facts, _ = _fold(live, schema)
        aimed: dict[Fact, list[Claim]] = defaultdict(list)
        missed = []
        for c in waiting:
            target = next((f for f in facts if text(f.key) == text(c.key) and f.given == c.given
                           and f.canonical == schema.canonical(c.key, c.value) and f.held_at(c.at)), None)
            if target is None:
                missed.append(c)
            else:
                aimed[target].append(c)
        if not aimed:
            break
        for fact, against in aimed.items():
            said = [c for c in live if not c.ended and text(c.key) == text(fact.key) and c.given == fact.given
                    and schema.canonical(c.key, c.value) == fact.canonical and fact.held_at(c.at)]
            gone, ruled, doubting, last = _weigh(fact, said, against, schema)
            void |= gone
            verdicts |= ruled
            doubts += [(c, fact.canonical) for c in doubting]
            if last:
                struck.append(Struck(fact.key, fact.value, fact.start, fact.end, fact.given,
                                     fact.observers, *last))
        waiting = missed  # striking one value can bring back another they were about
    verdicts |= {c.id: Kind.UNMATCHED for c in waiting}
    verdicts |= {i: Kind.STRUCK for i in void}
    struck.sort(key=lambda x: (text(x.key), instant(x.start), x.value, x.given))
    return void, tuple(struck), doubts, verdicts


def reconcile(claims: Iterable[Claim], schema: Schema) -> Timeline:
    """Fold every claim about one entity into its timeline."""
    unique = {c.id: c for c in claims}
    ordered = [c for _, c in sorted(unique.items(), key=lambda kv: (instant(kv[1].at), kv[0]))]
    if len({text(c.entity) for c in ordered}) > 1:
        raise ValueError("reconcile takes claims about one entity at a time")
    schema, said = linked(ordered, schema)
    place = min((c.entity for c in ordered), default="")
    ordered = [c for c in ordered if c.id not in said]
    if not ordered:  # nothing but claims about words
        return Timeline(place, (), said, (), ())
    trusted = [c for c in ordered if schema.voice(c)[1]]
    everyone = _timeline(ordered, schema)
    everyone.verdicts.update(said)
    if not trusted or len(trusted) == len(ordered):
        return everyone
    strangers = {schema.voice(c)[0] for c in ordered if not schema.voice(c)[1]}
    return _overlay(_timeline(trusted, schema), everyone, strangers, schema)


def linked(claims: Iterable[Claim], schema: Schema) -> tuple[Schema, dict[str, Kind]]:
    """Read the claims about which values mean the same.

    Returns the schema with the agreed ones treated as one value, and a verdict
    for each such claim. A pair is agreed when more voices say so than deny it,
    and they are enough to sink whatever the join puts at risk. That is the lesser
    side, which goes from view. If anyone says that one of the two is over or
    wrong, it is the better side as well, since that denial would now be about both.
    Where only one value holds at a time, it is also any value that the join would
    put out of view, now or in the past, found by folding the claims both ways.

    What means the same as the same thing means the same, so each side is
    everything already joined to it. Meaning isn't dated, so only each voice's
    latest word on a pair counts.
    """
    claims = list(claims)
    pairs: dict[tuple[str, str, str], list[Claim]] = defaultdict(list)
    for c in claims:
        if c.same_as:
            a, b = sorted((schema.canonical(c.key, c.value), schema.canonical(c.key, c.same_as)))
            pairs[text(c.key), a, b].append(c)
    if not pairs:
        return schema, {}
    backers, denied = _support(claims, schema)
    ordered = sorted({c.id: c for c in claims if not c.same_as and schema.voice(c)[1]}.values(),
                     key=lambda c: (instant(c.at), c.id))
    group = {(key, v): {v} for key, a, b in pairs for v in (a, b)}

    folded: dict[str, tuple[Fact, ...]] = {}   # how each key folds with the joins so far
    known_strength: dict[tuple[str, frozenset[str]], int] = {}

    def strength(key: str, side: set[str]) -> int:
        place = key, frozenset(side)
        if place not in known_strength:
            known_strength[place] = _strength([votes for v in side for votes in backers.get((key, v), ())])
        return known_strength[place]

    ruled = []
    for (key, a, b), members in pairs.items():
        sides: dict[bool, _Votes] = {True: {}, False: {}}
        for c in sorted(members, key=lambda c: (_learned(c), not (c.ended or c.never), c.id)):
            name, counts = schema.voice(c)
            yes, who = not (c.ended or c.never), same_voice(name)
            sides[not yes].pop(who, None)
            _cast(sides[yes], who, c, _learned(c), counts)
        ruled.append((_votes(sides[True]), _votes(sides[False]), key, a, b, members))

    verdicts: dict[str, Kind] = {}
    for yes, no, key, a, b, members in sorted(ruled, key=lambda r: (-r[0], r[2:5])):  # best supported first
        one, other, attribute = group[key, a], group[key, b], schema.attribute(key)
        agreed = a != b and yes > no and yes >= attribute.quorum
        if agreed and one is not other:
            behind = [strength(key, one), strength(key, other)]
            risk = max if any((key, v) in denied for v in one | other) else min
            stake, then = [risk(behind)], ()
            # Folding is slow, so only where it could tip the balance.
            if attribute.holds == "one" and attribute.needed(stake[0]) <= yes < attribute.needed(
                    max(strength(key, group.get((key, v)) or {v}) for k, v in backers.keys() | group.keys() if k == key)):
                # Fold it both ways. At stake is whatever the join would put out of view, now or in the past.
                about = [c for c in ordered if text(c.key) == key]
                same = {(k, v): min(g) for (k, v), g in group.items()}
                joined = same | {(key, v): min(one | other) for v in one | other}
                was = folded.get(key) or _timeline(about, schema.saying(same)).facts
                then = _timeline(about, schema.saying(joined)).facts
                folded[key] = was
                stake += [strength(key, group.get((key, f.canonical)) or {f.canonical}) for f in was if not any(
                    g.canonical == joined.get((key, f.canonical), f.canonical) and g.given == f.given and _spans(g, f)
                    for g in then)]
            agreed = yes >= attribute.needed(max(stake))
            if agreed:
                folded[key] = then
                one |= other
                for v in other:
                    group[key, v] = one
        for c in members:
            won = agreed != (c.ended or c.never)
            verdicts[c.id] = Kind.UNMATCHED if a == b else Kind.SUBSTITUTION if agreed and won else Kind.PENDING
    # Known by whatever most people call it.
    known = {(key, v): min(side, key=lambda x: (-_strength(backers.get((key, x), ())), x))
             for (key, v), side in group.items() if len(side) > 1}
    return schema.saying(known) if known else schema, verdicts


def _support(claims: list[Claim], schema: Schema) -> tuple[dict[tuple[str, str], list[_Votes]], set[tuple[str, str]]]:
    """Who stands behind each value in each state, however long ago they spoke, and what is denied.

    Someone who saw it in one state and not in another still stands behind it.
    """
    latest: dict[tuple, tuple[bool, _Votes]] = {}
    for c in sorted((c for c in claims if not c.same_as), key=lambda c: (_learned(c), c.ended or c.never, c.id)):
        name, counts = schema.voice(c)
        if not counts:
            continue
        who, place = same_voice(name), (text(c.key), schema.canonical(c.key, c.value))
        against = c.ended or c.never
        was = latest.get((place, who, c.given))
        votes: _Votes = dict(was[1]) if was and was[0] == against else {}
        _cast(votes, who, c, _learned(c), True)
        latest[place, who, c.given] = against, votes
    states: dict[tuple, _Votes] = defaultdict(dict)
    denied = set()
    for (place, _, given), (against, votes) in latest.items():
        if against:
            denied.add(place)
        else:
            states[place, given].update(votes)
    backers: dict[tuple[str, str], list[_Votes]] = defaultdict(list)
    for (place, _), votes in states.items():
        backers[place].append(votes)
    return dict(backers), denied


def _strength(sides: Iterable[_Votes]) -> int:
    """How many voices these add up to.

    Never fewer than the strongest of them. Someone who saw it for themselves
    once is not less of a witness for having cited a survey about another state.
    """
    sides = list(sides)
    return max([_votes(_together(sides)), *map(_votes, sides)])


def _together(sides: Iterable[_Votes]) -> _Votes:
    """Everyone on any of these sides, each as one voice with all their sources."""
    out: _Votes = {}
    for votes in sides:
        for who, v in votes.items():
            had = out.get(who, v)
            out[who] = _Vote(max(had.seen, v.seen), had.sources | v.sources, had.tasks | v.tasks, had.counts or v.counts)
    return out


def _overlay(trusted: Timeline, everyone: Timeline, strangers: set[str], schema: Schema) -> Timeline:
    """What trusted voices settled, with strangers' claims laid on top.

    The trusted timeline is worked out as if nobody else had spoken, and is
    taken as it is. Strangers can only add a value nobody trusted holds, or put
    a mark on one that they do. So whatever they say, they cannot change when a
    trusted fact began, whether it ended, or why.
    """
    place = lambda x: (text(x.key), schema.canonical(x.key, x.value), x.given)
    seen: dict[tuple, list[Fact]] = defaultdict(list)
    for f in everyone.facts:
        seen[place(f)].append(f)
    known = {place(f) for f in trusted.facts}
    spelled = {text(x.key): x.key for x in (*trusted.struck, *trusted.facts)}  # trusted spellings win
    mine = lambda x: replace(x, key=spelled.get(text(x.key), x.key))

    facts = [mine(f) for f in everyone.facts if not f.agreement and not any(
        _overlaps(f, t) for t in trusted.facts if place(t) == place(f))]
    for f in trusted.facts:
        near = [m for m in seen[place(f)] if _overlaps(f, m)]
        joined = {o for m in near for o in m.unverified}
        # What strangers already had on record before a trusted voice confirmed it.
        before = [t.end for t in trusted.facts if place(t) == place(f) and t.end and instant(t.end) <= instant(f.start)]
        since = min((max([m.start, *before], key=_moment) for m in near if m.unverified), key=_moment, default=f.start)
        facts.append(replace(
            f, unverified=tuple(sorted(joined)), observers=tuple(sorted({*f.observers, *joined})),
            unverified_since=since if instant(since) < instant(f.start) else None,
            doubted_by=tuple(sorted({*f.doubted_by, *(o for m in near for o in m.doubted_by if o in strangers)})),
            disputes=_joined([d for x in (f, *near) for d in x.disputes], f)))
    facts.sort(key=lambda f: (text(f.key), instant(f.start), f.canonical, f.given))

    struck = [*trusted.struck, *(mine(s) for s in everyone.struck if place(s) not in known | set(map(place, trusted.struck)))]
    struck.sort(key=lambda x: (text(x.key), instant(x.start), x.value, x.given))
    verdicts = everyone.verdicts | {i: k for i, k in trusted.verdicts.items() if k is not Kind.UNMATCHED}
    return Timeline(trusted.entity, tuple(facts), verdicts, _undeclared(facts, schema), tuple(struck))


def _moment(when: str) -> tuple[datetime, str]:
    """For sorting. One instant can be written two ways, so the spelling breaks ties."""
    return instant(when), when


def _spans(a: Fact, b: Fact) -> bool:
    """Did ``a`` hold for all of the time that ``b`` did?"""
    return instant(a.start) <= instant(b.start) and (
        a.end is None or (b.end is not None and instant(a.end) >= instant(b.end)))


def _overlaps(a: Fact, b: Fact) -> bool:
    return (a.end is None or instant(b.start) < instant(a.end)) and (
        b.end is None or instant(a.start) < instant(b.end))


def _joined(disputes: list[tuple[str, str | None]], f: Fact) -> tuple[tuple[str, str | None], ...]:
    """Dispute spans that touch a fact, trimmed to it, with overlapping ones run together."""
    out: list[tuple[str, str | None]] = []
    for a, b in sorted(set(disputes), key=lambda d: (_moment(d[0]), d[1] or "")):
        a = max(a, f.start, key=_moment)
        if (f.end and instant(a) >= instant(f.end)) or (b and instant(b) <= instant(a)):
            continue
        if f.end and b and instant(b) > instant(f.end):
            b = None  # still unsettled when the fact ended
        if out and (out[-1][1] is None or instant(a) <= instant(out[-1][1])):
            last = out.pop()
            a, b = last[0], None if last[1] is None or b is None else max(last[1], b, key=_moment)
        out.append((a, b))
    return tuple(out)


def _timeline(ordered: list[Claim], schema: Schema) -> Timeline:
    entity = min((c.entity for c in ordered), default="")
    stated = [c for c in ordered if not c.never]
    corrections = [c for c in ordered if c.never]
    struck: tuple[Struck, ...] = ()
    doubts: list[tuple[Claim, str]] = []
    outcome: dict[str, Kind] = {}
    if corrections:
        void, struck, doubts, outcome = _correct(stated, corrections, schema)
        stated = [c for c in stated if c.id not in void]
    facts, verdicts = _fold(stated, schema)
    verdicts |= outcome
    if doubts:
        facts = [replace(f, doubted_by=tuple(sorted({
            schema.voice(c)[0] for c, canonical in doubts if text(c.key) == text(f.key)
            and c.given == f.given and canonical == f.canonical and f.held_at(c.at)}))) for f in facts]

    return Timeline(entity, tuple(facts), verdicts, _undeclared(facts, schema), struck)


def _undeclared(facts: Iterable[Fact], schema: Schema) -> tuple[str, ...]:
    current: dict[tuple[str, Given], int] = defaultdict(int)
    for f in facts:
        if f.end is None:
            current[f.key, f.given] += 1
    return tuple(sorted({k for (k, _), n in current.items() if n > 1 and not schema.declared(k)}))
