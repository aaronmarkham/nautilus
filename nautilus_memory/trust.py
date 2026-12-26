"""How often each observer is right, worked out from who agreed with whom.

Nobody is told what is true. Truth and trust are estimated together: a fact is
likelier if reliable people back it, and people are more reliable if what they
back is likely. This only gives advice. No layer depends on it.

The model, for an attribute that holds one value, is SimpleLCA (Pasternack and
Roth, "Latent Credibility Analysis", 2013): an observer names the true value
with probability ``a``, or else any other one. For an attribute that holds
many, each value is present or absent, as in the Latent Truth Model (Zhao et
al., 2012). Three things are added here:

* **The truth can change.** Each value is a chain through time, and the longer
  the gap between two sightings, next to the attribute's ``fresh_for``, the more
  likely it moved. So people who saw different things years apart don't
  contradict each other.
* **People can change.** Each observer's reliability is a chain as well. The
  further back a hit or a miss, the less it says about them now. Fading old
  evidence comes from Li et al., "On the Discovery of Evolving Truth" (2015);
  their version measures numeric error, so this is not their formula.
* **Echoes are discounted.** Observers citing one source share one vote. So do
  one voice's repeats, until its last sighting is no longer fresh.

Silence is not a vote. Being unopposed is no credit either: a claim only says
something about its author when somebody else spoke about the same thing.

Inference is Gibbs sampling: guess how reliable everyone is, draw a history of
every fact given that, draw reliabilities given those histories, and repeat. The
random numbers are seeded from the claims, so the same claims give the same
answer. It cannot see copying that nobody declares: a bloc that is wrong
together, and large enough, will look reliable.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from collections import defaultdict
from dataclasses import dataclass
from functools import cached_property
from typing import Iterable

from nautilus_memory.claims import Claim, Given, instant, same_voice, shown
from nautilus_memory.reconcile import linked
from nautilus_memory.schema import EVERGREEN, Schema, text

RIGHT, WRONG = 4.0, 1.0    # what we assume of a stranger: right four times in five, loosely held
SLOW = 10                  # after `fresh_for` days, about a one in ten chance that it changed
STILL = 0.001              # chance that something "evergreen" changed between two sightings
REMEMBERS = 730            # days until a track record has mostly faded (to about a third)
CHAINS, WARM, KEEP = 4, 100, 250
LEVELS = [(n + 0.5) / 25 for n in range(25)]   # the reliabilities considered, 0.02 to 0.98


@dataclass(frozen=True)
class Score:
    """How often this observer seems to be right lately, with a 90% range."""

    observer: str
    right: float
    low: float
    high: float
    informed: bool   # False if the claims say little more than we assumed at the start
    history: tuple[tuple[str, float], ...] = ()   # (when, how right they seemed then)


@dataclass(frozen=True)
class Belief:
    """How likely a value was to be true when its subject was last spoken of."""

    entity: str
    key: str
    canonical: str
    given: Given
    at: str
    probability: float


@dataclass(frozen=True)
class Credibility:
    scores: tuple[Score, ...]     # most reliable first
    beliefs: tuple[Belief, ...]
    agreed: bool                  # False if separate runs gave different answers: don't rely on it

    def of(self, observer: str) -> Score | None:
        return next((s for s in self.scores if text(s.observer) == text(observer)), None)

    def belief(self, entity: str, key: str, canonical: str, given: Given = ()) -> float | None:
        return self._odds.get((text(entity), text(key), canonical, given))

    @cached_property
    def _odds(self) -> dict[tuple, float]:
        return {(text(b.entity), text(b.key), b.canonical, b.given): b.probability for b in self.beliefs}

    def text(self) -> str:
        lines = ["How often each observer seems to be right lately (90% range)"]
        lines += [f"  {shown(s.observer)}: {s.right:.2f} ({s.low:.2f} to {s.high:.2f})"
                  + ("" if s.informed else "  little to go on") for s in self.scores]
        if not self.agreed:
            lines.append("Separate runs disagreed, so don't rely on these numbers.")
        return "\n".join(lines)


@dataclass(frozen=True)
class _Said:
    slot: int       # who said it, and in which stretch of their record
    state: int      # which value it is about
    denied: bool
    weight: float
    credit: float   # what it says about its author: their own sessions share this


@dataclass
class _Chain:
    """One subject through time: a value for "one", present or absent for "many"."""

    entity: str
    key: str
    given: Given
    values: list[str]               # what the first states mean
    size: int                       # number of states
    at: list[str]
    said: list[list[_Said]]         # per moment
    moved: list[float]              # chance it changed since the moment before
    learns: bool                    # did more than one author speak?
    echoes: bool                    # did one author speak in several sessions?


@dataclass
class _Record:
    """One observer through time, in stretches of about a month."""

    first: int             # their slot for the first stretch
    at: list[str]
    moved: list[float]     # chance that they changed since the stretch before


def credibility(claims: Iterable[Claim], schema: Schema, remembers: int | str = REMEMBERS,
                reports: Iterable[Claim] = ()) -> Credibility:
    """Estimate how reliable observers are. Claims may be about many entities.

    ``remembers`` is how many days a track record lasts: after that long, about a
    third of its weight is left. ``"evergreen"`` never forgets.

    An agent is scored under its own name across all its sessions, though each
    session still speaks as one voice. With signers in the schema, only trusted
    claims are read.

    ``reports`` are read like claims, but have no say in which values mean the same.
    """
    if remembers != EVERGREEN and (type(remembers) is not int or remembers < 1):
        raise ValueError(f"remembers must be a number of days or {EVERGREEN!r}, got {remembers!r}")
    unique = {c.id: c for c in claims if schema.voice(c)[1]}
    heard = {c.id: c for c in reports if schema.voice(c)[1]}
    places: dict[str, list[Claim]] = defaultdict(list)
    for c in unique.values():
        places[text(c.entity)].append(c)
    schemas = {place: linked(said, schema)[0] for place, said in places.items()}
    unique |= heard
    for c in heard.values():
        schemas.setdefault(text(c.entity), schema)
    ordered = [unique[i] for i in sorted(unique) if not unique[i].same_as]
    names: dict[str, str] = {}
    for c in ordered:
        who = _author(c, schema)
        names[text(who)] = min(names.get(text(who), who), who)
    records, slots = _records(ordered, schema, remembers)
    chains = _chains(ordered, schemas, slots)

    recipe = json.dumps([sorted(unique), schema.to_dict(), RIGHT, WRONG, SLOW, STILL, remembers, CHAINS, WARM, KEEP],
                        sort_keys=True)
    runs = [_run(chains, list(records.values()), random.Random(hashlib.sha256(f"{n}{recipe}".encode()).hexdigest()))
            for n in range(CHAINS)]

    gap = 0.0
    scores = []
    start = _range(_STRANGER)
    for n, (who, record) in enumerate(records.items()):
        now = [sum(run[0][n][z] for run in runs) / CHAINS for z in range(len(LEVELS))]
        means = [_mean(run[0][n]) for run in runs]
        gap = max(gap, max(means) - min(means))
        low, high = _range(now)
        past = [sum(run[1][record.first + p] for run in runs) / CHAINS for p in range(len(record.at))]
        scores.append(Score(names[who], round(_mean(now), 2), round(low, 2), round(high, 2),
                            high - low < 0.7 * (start[1] - start[0]),
                            tuple((at, round(a, 2)) for at, a in zip(record.at, past))))
    beliefs = []
    for n, chain in enumerate(chains):
        for state, value in enumerate(chain.values):
            means = [run[2][n][state] for run in runs]
            gap = max(gap, max(means) - min(means))
            beliefs.append(Belief(chain.entity, chain.key, value, chain.given, chain.at[-1],
                                  round(sum(means) / CHAINS, 2)))
    scores.sort(key=lambda s: (-s.right, text(s.observer)))
    return Credibility(tuple(scores), tuple(beliefs), gap < 0.1)


def _author(c: Claim, schema: Schema) -> str:
    """Whose track record this is. A session ends, so the record belongs to who was in it."""
    if schema.signers is None:
        return c.observer
    name, signer = schema.signer(c)
    return f"{c.observer} [{name}]" if signer.sessions else name


def _records(ordered: list[Claim], schema: Schema, remembers: int | str):
    """Split each observer's record into stretches, and say which one each claim is in."""
    spoke: dict[str, dict] = defaultdict(dict)
    for c in ordered:
        when = instant(c.at)
        spoke[text(_author(c, schema))].setdefault(when, set()).add(c.at)
    step = 0 if remembers == EVERGREEN else remembers / 24
    records, slots, first = {}, {}, 0
    for who in sorted(spoke):
        starts: list = []
        for when in sorted(spoke[who]):
            if not starts or (step and (when - starts[-1]).total_seconds() / 86400 > step):
                starts.append(when)
            slots[who, when] = first + len(starts) - 1
        moved = [0.0] + [1 - math.exp(-(b - a).total_seconds() / 86400 / remembers) for a, b in zip(starts, starts[1:])]
        records[who] = _Record(first, [min(spoke[who][when]) for when in starts], moved)
        first += len(starts)
    return records, slots


def _chains(ordered: list[Claim], schemas: dict[str, Schema], slots: dict) -> list[_Chain]:
    subjects: dict[tuple, list[Claim]] = defaultdict(list)
    for c in ordered:
        schema = schemas[text(c.entity)]
        rival = "" if schema.attribute(c.key).holds == "one" else schema.canonical(c.key, c.value)
        subjects[text(c.entity), text(c.key), rival, c.given].append(c)

    out = []
    for (place, _, rival, given), members in sorted(subjects.items(), key=lambda kv: kv[0]):
        schema = schemas[place]
        attribute = schema.attribute(members[0].key)
        # Each voice's latest word on each moment. A correction is a later word.
        word: dict[tuple, dict[str, list[Claim]]] = defaultdict(dict)
        voices = {c.id: same_voice(schema.voice(c)[0]) for c in members}
        for c in sorted(members, key=lambda c: (instant(c.observed_at or c.at), c.id)):
            here = word[instant(c.at)].setdefault(voices[c.id], [])
            if here and instant(here[-1].observed_at or here[-1].at) != instant(c.observed_at or c.at):
                here.clear()
            here.append(c)
        heard: dict[str, list[tuple]] = defaultdict(list)   # voice -> (moment, value, denied, source, slot)
        for moment in sorted(word):
            for voice, said in word[moment].items():
                yes = {schema.canonical(c.key, c.value) for c in said if not (c.ended or c.never)}
                no = {schema.canonical(c.key, c.value) for c in said if c.ended or c.never}
                if len(yes) > 1 or yes & no:
                    continue   # gave two answers at once, so backs neither
                c = min(said, key=lambda c: (c.ended or c.never, c.id))
                for value in sorted(yes or no):
                    heard[voice].append((moment, value, not yes, text(c.source or ""), 
                                         slots[text(_author(c, schema)), moment]))
        if not heard:
            continue

        one = attribute.holds == "one"
        # Repeats by one voice, and voices citing one source, share a vote.
        weights: dict[tuple, float] = {}
        cited: dict[tuple, set[str]] = defaultdict(set)
        for voice, rows in heard.items():
            runs: dict[tuple, list[int]] = {}   # (value, denied) -> the run it is in
            for n, (moment, value, denied, *_) in enumerate(rows):
                run = runs.setdefault((value, denied), [])
                if run and not attribute.fresh(rows[run[0]][0], moment):
                    run = runs[value, denied] = []
                run.append(n)
                for i in run:
                    weights[voice, i] = 1 / len(run)
                # Changing their mind ends the runs that it contradicts.
                for other in [p for p in runs if p != (value, denied)]:
                    if (other[0] == value) or (one and not denied and not other[1]):
                        del runs[other]
            for row in rows:
                if row[3]:
                    cited[row[1:4]].add(voice)
        authors = {voices[c.id]: text(_author(c, schema)) for c in members}
        # One author's sessions share the credit, if they spoke around the same time.
        said_by: dict[tuple, list[tuple]] = defaultdict(list)
        for voice, rows in heard.items():
            for n, row in enumerate(rows):
                said_by[authors[voice], row[1], row[2]].append((row[0], voice, n))
        share: dict[tuple, set[str]] = {}
        for rows in said_by.values():
            began, together = None, set()
            for when, voice, n in sorted(rows):
                if began is None or not attribute.fresh(began, when):
                    began, together = when, set()
                together.add(voice)
                share[voice, n] = together
        moments = sorted({row[0] for rows in heard.values() for row in rows})
        spelled = {m: min(c.at for c in members if instant(c.at) == m) for m in moments}
        values = sorted({row[1] for rows in heard.values() for row in rows}) if one else [rival]
        slot = {m: n for n, m in enumerate(moments)}
        said_at: list[list[_Said]] = [[] for _ in moments]
        for voice in sorted(heard):
            for n, (moment, value, denied, source, spot) in enumerate(heard[voice]):
                weight = weights[voice, n] / (len(cited[value, denied, source]) if source else 1)
                own = len(share[voice, n])
                said_at[slot[moment]].append(_Said(spot, values.index(value), denied, weight, weight / own))
        moved = [0.0] + [_moved((b - a).total_seconds() / 86400, attribute.fresh_for)
                         for a, b in zip(moments, moments[1:])]
        # The extra state is "something nobody has named", or "absent".
        out.append(_Chain(min(c.entity for c in members), min(c.key for c in members), given, values,
                          len(values) + 1, [spelled[m] for m in moments], said_at, moved, len({authors[v] for v in heard}) > 1,
                          any(s.credit != s.weight for said in said_at for s in said)))
    return out


def _moved(days: float, fresh_for: int | str) -> float:
    if fresh_for == EVERGREEN:
        return STILL
    return 1.0 if fresh_for == 0 else 1 - math.exp(-days / (SLOW * fresh_for))


def _run(chains: list[_Chain], records: list[_Record], rng: random.Random):
    """One Markov chain.

    Returns the odds of each reliability for each observer now, the average for
    each stretch of their record, and the odds of each subject's last state.
    """
    slots = sum(len(r.at) for r in records)
    level = [_pick(_STRANGER, rng) for _ in range(slots)]
    now = [[0.0] * len(LEVELS) for _ in records]
    past = [0.0] * slots
    last = [[0.0] * c.size for c in chains]
    for sweep in range(WARM + KEEP):
        keep = sweep >= WARM
        yes, no = [_YES[z] for z in level], [_NO[z] for z in level]
        good, bad = [0.0] * slots, [0.0] * slots
        for n, chain in enumerate(chains):
            if not chain.learns and not keep:
                continue
            # People are judged against a truth that their own sessions don't get to outvote.
            states, end = _history(chain, yes, no, rng, "credit")
            if keep:
                if chain.echoes:
                    _, end = _history(chain, yes, no, rng, "weight")
                for z, p in enumerate(end):
                    last[n][z] += p / KEEP
            if chain.learns:
                for z, said in zip(states, chain.said):
                    for s in said:
                        # Right if they named the truth, or denied something untrue.
                        (good if (z == s.state) != s.denied else bad)[s.slot] += s.credit
        for n, record in enumerate(records):
            stretch = range(record.first, record.first + len(record.at))
            scores = [[good[p] * y + bad[p] * m for y, m in zip(_YES, _NO)] for p in stretch]
            drawn, end = _sample(_STRANGER, record.moved, scores, rng)
            level[record.first:record.first + len(drawn)] = drawn
            if keep:
                for z, p in enumerate(end):
                    now[n][z] += p / KEEP
                for p, z in zip(stretch, drawn):
                    past[p] += LEVELS[z] / KEEP
    return now, past, last


def _history(chain: _Chain, yes: list[float], no: list[float], rng: random.Random,
             counted: str) -> tuple[list[int], list[float]]:
    size, others = chain.size, math.log(chain.size - 1)
    scores = []
    for said in chain.said:
        score = [0.0] * size
        for s in said:
            # A wrong answer could have been any of the others, so naming a value
            # says more the more there are. A denial is right or wrong and no more.
            here = no[s.slot] if s.denied else yes[s.slot]
            elsewhere = yes[s.slot] if s.denied else no[s.slot] - others
            score[s.state] += getattr(s, counted) * (here - elsewhere)
        scores.append(score)
    return _sample([1 / size] * size, chain.moved, scores, rng)


def _sample(base: list[float], moved: list[float], scores: list[list[float]], rng: random.Random):
    """Draw a whole history at once: filter forwards through time, then sample back.

    At each step things stay as they were, or, with chance ``moved``, start again
    from ``base``. Returns the draw, and the odds of each state at the end.
    """
    ahead: list[list[float]] = []
    belief = base
    for m, score in zip(moved, scores):
        top = max(score)
        belief = [((1 - m) * b + m * r) * math.exp(x - top) for b, r, x in zip(belief, base, score)]
        total = sum(belief)
        belief = [b / total for b in belief]
        ahead.append(belief)
    states = [_pick(belief, rng)]
    for step in range(len(ahead) - 1, 0, -1):
        m, after = moved[step], states[-1]
        odds = [b * ((1 - m) * (z == after) + m * base[after]) for z, b in enumerate(ahead[step - 1])]
        states.append(_pick(odds, rng))
    return states[::-1], belief


def _pick(odds: list[float], rng: random.Random) -> int:
    mark = rng.random() * sum(odds)
    for z, p in enumerate(odds):
        mark -= p
        if mark < 0:
            return z
    return max(range(len(odds)), key=odds.__getitem__)


def _mean(odds: list[float]) -> float:
    return sum(a * p for a, p in zip(LEVELS, odds))


def _range(odds: list[float]) -> tuple[float, float]:
    """The middle 90%, read between levels."""
    def at(share: float) -> float:
        total = 0.0
        for a, p in zip(LEVELS, odds):
            if total + p >= share:
                return a + ((share - total) / p - 0.5) / len(LEVELS)
            total += p
        return LEVELS[-1]
    return at(0.05), at(0.95)


_YES, _NO = [math.log(a) for a in LEVELS], [math.log(1 - a) for a in LEVELS]
_STRANGER = [a ** (RIGHT - 1) * (1 - a) ** (WRONG - 1) for a in LEVELS]
_STRANGER = [p / sum(_STRANGER) for p in _STRANGER]
