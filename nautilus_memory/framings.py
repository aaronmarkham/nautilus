"""One observer, looking from several places.

Two people in a town see a river. A third, behind a hill, does not. That is not
evidence against the river: they could not have seen it from there. Someone
standing where the river should be, looking at dry ground, is another matter.

A :class:`Look` is one pass over a subject, made while supposing something. It
says what it saw and what was in view.

What goes on record is the state each thing was seen in: "open, at noon in
summer". Not why. The one generalization stored is that a fact is core, because
it held wherever it could be seen, in enough different framings.

What a fact seems to depend on is a reading of those states, made when someone
asks. :func:`survey` finds the smallest sets of assumptions that account for
where the fact was seen. A later look can sharpen the reading without anything
on record having to be undone.

The labels are de Kleer's (An Assumption-based TMS, 1986), with one difference.
He derives them from justifications, and here they are inferred from the looks
that were made, so they are only as good as the framings tried.
:meth:`Survey.untried` lists the ones that were not. Whatever
every look that could see a fact supposed stays in its label, since nobody
checked what happens without it.

A survey is a stability test, not a vote. However many looks it contains, it
speaks as one observer, because one source keeps its blind spots wherever it
stands. Independent evidence is what the quorum is for.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from enum import Enum
from itertools import combinations, islice, product
from typing import Iterable, Mapping

from nautilus_memory.claims import Claim, Given, assuming, shown, worded
from nautilus_memory.reconcile import Fact
from nautilus_memory.schema import Schema, text

#: Labels take time exponential in the assumptions of a single look.
MAX_ASSUMPTIONS = 12


@dataclass(frozen=True)
class Look:
    """One pass over the subject, supposing ``given``.

    ``saw`` lists ``(key, value)`` pairs. ``in_view`` lists what the look could
    have seen: a key, if it would have seen everything about it, or a
    ``(key, value)`` pair for one particular thing. Anything seen was in view.
    Leaving something out of both means "I couldn't tell from here".
    """

    given: Given
    saw: tuple[tuple[str, str], ...] = ()
    in_view: tuple[str | tuple[str, str], ...] = ()
    impossible: bool = False   # these assumptions cannot hold together

    def __post_init__(self) -> None:
        object.__setattr__(self, "given", assuming(self.given))
        object.__setattr__(self, "saw", tuple(tuple(s) for s in self.saw))
        object.__setattr__(self, "in_view", tuple(
            v if isinstance(v, str) else tuple(v) for v in self.in_view))
        if len(self.given) > MAX_ASSUMPTIONS:
            raise ValueError(f"a look can suppose at most {MAX_ASSUMPTIONS} things")
        if self.impossible and self.saw:
            raise ValueError("an impossible framing cannot have seen anything")


class Standing(str, Enum):
    CORE = "core"                # held wherever it could be seen
    CONDITIONAL = "conditional"  # depends on the assumptions in its label
    GLIMPSED = "glimpsed"        # never denied, but seen from too few places
    DISPUTED = "disputed"        # seen, but denied by a look supposing the same or more


@dataclass(frozen=True)
class Finding:
    key: str
    value: str
    canonical: str
    standing: Standing
    label: tuple[Given, ...]     # smallest sets of assumptions that explain it
    seen: tuple[Given, ...]
    denied: tuple[Given, ...]    # it was in view, and was not there
    blind: tuple[Given, ...]     # it could not have been seen from here

    def text(self) -> str:
        line = f"{self.key}: {self.value}"
        if self.standing is Standing.CONDITIONAL:
            line += ", if " + ", or if ".join(worded(g) for g in self.label)
        return shown(line)


@dataclass(frozen=True)
class Survey:
    looks: tuple[Look, ...]
    schema: Schema
    findings: tuple[Finding, ...]
    nogoods: tuple[Given, ...]   # combinations found to be impossible

    def standing(self, standing: Standing | str) -> tuple[Finding, ...]:
        return tuple(f for f in self.findings if f.standing == Standing(standing))

    @property
    def undeclared(self) -> tuple[str, ...]:
        """Keys with several values that the schema says nothing about.

        If such a key can only have one value, declare it. Until then its values
        do not contradict each other, and any of them may look like core.
        """
        found: dict[str, int] = defaultdict(int)
        for f in self.findings:
            found[f.key] += 1
        return tuple(sorted(k for k, n in found.items() if n > 1 and not self.schema.declared(k)))

    def untried(self, limit: int = 100) -> list[Given]:
        """Combinations of the assumptions in play that nobody looked from.

        At most ``limit`` of them, since the number grows very fast.
        """
        values: dict[str, set[str]] = defaultdict(set)
        for look in self.looks:
            for name, value in look.given:
                values[name].add(value)
        names = sorted(values)
        tried = {look.given for look in self.looks}
        every = (tuple(zip(names, combo)) for combo in product(*(sorted(values[n]) for n in names)))
        return list(islice((g for g in every if g not in tried and not _ruled_out(g, self.nogoods)), limit))

    def claims(self, entity: str, at: str, observer: str,
               known: Iterable[Fact] = (), source: str | None = None,
               session: str | None = None, task: str | None = None) -> list[Claim]:
        """What to put on record, as one observer.

        A core fact is stated without conditions. Anything else is stated once
        for each state it was seen in, and marked absent in each state where it
        was looked for and not found. Labels are never recorded. Disputed facts
        are left out: they need another look.

        Pass the facts already on the surface as ``known`` to also report the
        ones this survey looked for and did not find. Silence about something
        out of view reports nothing.

        ``source`` names what the looks were taken at. Without it, anything the
        survey reports as gone is a bare denial. ``session`` and ``task`` go on
        every claim, as in :class:`Claim`.
        """
        stated: dict[tuple[str, str, Given], str] = {}
        absent: dict[tuple[str, str, Given], str] = {}
        unsure = set()
        for f in self.findings:
            if f.standing is Standing.DISPUTED:
                unsure.add((text(f.key), f.canonical))
                continue
            for given in ((),) if f.standing is Standing.CORE else f.seen:
                stated[text(f.key), f.canonical, given] = f.value
            if self.schema.attribute(f.key).holds == "many":  # else another value says it
                for given in f.denied:
                    absent[text(f.key), f.canonical, given] = f.value
        names = {text(f.key): f.key for f in self.findings}
        out = [Claim(entity, names[key], value, at, observer, given=given, source=source)
               for (key, _, given), value in stated.items()]
        out += [Claim(entity, names[key], value, at, observer, ended=True, given=given, source=source)
                for (key, _, given), value in absent.items()]

        replaced = {(key, given) for key, _, given in stated
                    if self.schema.attribute(key).holds == "one"}
        for f in known:
            key = text(f.key)
            covered = any(k == key and v == f.canonical and set(g) <= set(f.given) for k, v, g in stated)
            if (covered or (key, f.canonical, f.given) in absent or (key, f.canonical) in unsure
                    or (key, f.given) in replaced):
                continue
            judges = {look.given for look in self._live() if set(look.given) >= set(f.given)
                      and _in_view(look, key, f.canonical, self.schema)}
            if (len(judges) >= (1 if f.given else self.schema.attribute(key).framings)
                    and _shared(judges) <= set(f.given)):
                out.append(Claim(entity, f.key, f.value, at, observer, ended=True, given=f.given,
                                 source=source))
        return [replace(c, session=session, task=task) for c in out]

    def _live(self) -> list[Look]:
        return [x for x in self.looks if not x.impossible and not _ruled_out(x.given, self.nogoods)]

    def text(self) -> str:
        titles = {
            Standing.CORE: "Core: held wherever it could be seen",
            Standing.CONDITIONAL: "Conditional: seems to depend on what you suppose",
            Standing.GLIMPSED: "Glimpsed: never denied, but seen from too few places",
            Standing.DISPUTED: "Disputed: some looks supposing the same or more deny it",
        }
        lines = []
        for standing, title in titles.items():
            found = self.standing(standing)
            if found:
                lines += [title] + [f"  {f.text()}" + (
                    f"  (out of view from {len(f.blind)} of {len(f.seen) + len(f.denied) + len(f.blind)})"
                    if f.blind else "") for f in found]
        lines += [shown(f"note: {k} has several values and is not in the schema") for k in self.undeclared]
        gaps = len(self.untried())
        if gaps and self.standing(Standing.CONDITIONAL):
            count = "1 combination was" if gaps == 1 else f"{gaps}{'+' if gaps == 100 else ''} combinations were"
            lines.append(f"note: {count} not looked at, so these conditions could still change")
        return "\n".join(lines)


def _shared(framings: Iterable[Given]) -> set[tuple[str, str]]:
    """What all of them suppose, so what none of them can speak without."""
    sets = [set(g) for g in framings]
    return set.intersection(*sets) if sets else set()


def _ruled_out(given: Given, nogoods: Iterable[Given]) -> bool:
    return any(set(n) <= set(given) for n in nogoods)


def _saw(look: Look, key: str, schema: Schema) -> set[str]:
    return {schema.canonical(k, v) for k, v in look.saw if text(k) == key}


def _in_view(look: Look, key: str, canonical: str, schema: Schema) -> bool:
    seen = _saw(look, key, schema)
    if canonical in seen or (seen and schema.attribute(key).holds == "one"):
        return True  # seeing its one value means the spot was in view
    return any(text(v) == key if isinstance(v, str)
               else text(v[0]) == key and schema.canonical(*v) == canonical
               for v in look.in_view)


def _label(seen: set[Given], denied: set[Given]) -> tuple[tuple[Given, ...], bool]:
    """Smallest assumption sets found with the fact and never without it.

    Also says whether some sighting has no such set, which means a look that
    supposed the same, or more, was in a position to see the fact and did not.
    """
    smallest: list[Given] = []
    disputed = False
    against = [set(d) for d in denied]
    for sighting in sorted(seen):
        explained = False
        for size in range(len(sighting) + 1):
            for env in combinations(sighting, size):
                if any(set(env) <= d for d in against):
                    continue
                explained = True
                if not any(set(s) <= set(env) for s in smallest):
                    smallest = [s for s in smallest if not set(env) <= set(s)] + [env]
        disputed |= not explained
    return tuple(sorted(smallest, key=lambda g: (len(g), g))), disputed


def survey(looks: Iterable[Look], schema: Schema | None = None) -> Survey:
    """Compare looks at one subject. Order and repeats make no difference."""
    schema = schema or Schema()
    ordered = tuple(sorted(set(looks), key=repr))
    nogoods = tuple(sorted({x.given for x in ordered if x.impossible}))
    live = [x for x in ordered if not x.impossible and not _ruled_out(x.given, nogoods)]

    names: dict[str, str] = {}
    wording: dict[tuple[str, str], str] = {}
    for look in live:
        for key, value in look.saw:
            fact = (text(key), schema.canonical(key, value))
            names[fact[0]] = min(names.get(fact[0], key), key)
            wording[fact] = min(wording.get(fact, value), value)

    findings = []
    for (key, canonical), value in sorted(wording.items()):
        seen, denied, blind = set(), set(), set()
        for look in live:
            side = (seen if canonical in _saw(look, key, schema)
                    else denied if _in_view(look, key, canonical, schema) else blind)
            side.add(look.given)
        label, disputed = _label(seen, denied)
        always = _shared(seen | denied)
        label = tuple(sorted({tuple(sorted(always | set(env))) for env in label},
                             key=lambda g: (len(g), g)))
        if disputed:
            standing = Standing.DISPUTED
        elif not denied and len(seen) < schema.attribute(key).framings:
            standing = Standing.GLIMPSED
        elif label != ((),):
            standing = Standing.CONDITIONAL
        else:
            standing = Standing.CORE
        findings.append(Finding(names[key], value, canonical, standing, label,
                                *(tuple(sorted(s)) for s in (seen, denied, blind - seen - denied))))
    return Survey(ordered, schema, tuple(findings), nogoods)
