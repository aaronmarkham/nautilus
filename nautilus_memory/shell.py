"""The store: an append-only ledger of claims, and layers built from it.

A nautilus builds a new chamber as it grows and seals the old ones behind it.
They are still there, just behind a wall.

The surface is one shard holding everything still true, however old. Below it,
one shard per moment at which something stopped being true, each naming the
address of the next one down. Seeing the present costs one read. Digging costs
one read per layer, and a layer exists only where something actually sank, so
restatements never make the past harder to reach.

Claims are the record. Layers are derived and can always be rebuilt.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterable, Iterator, Mapping

from spiritwriter.fabric.shard import AtomKind, AtomStatus, DecayClass, MemoryShard, ShardAtom
from spiritwriter.fabric.network import ShardManifest
from spiritwriter.fabric.store import ShardStore

from nautilus_memory.claims import Claim, assuming, claims_scope, instant, now, shown, worded
from nautilus_memory.log import Log, Recall, changes, said
from nautilus_memory.reconcile import RULES, Fact, Kind, Struck, Timeline, linked, reconcile
from nautilus_memory import rules
from nautilus_memory.schema import Overrides, Schema, text
from nautilus_memory.share import SCOPE, Carrier, Fetched, collect
from nautilus_memory.wording import Similar, likeness, similar
from nautilus_memory.trust import REMEMBERS, Credibility, credibility

if TYPE_CHECKING:
    from nautilus_memory.framings import Survey

_REF = "surface/"
logger = logging.getLogger(__name__)


def _fits(entity: str) -> bool:
    """Can the name be a file name? The surface of a place is a file named after it."""
    cost = lambda ch: 3 if ord(ch) < 32 or ch in '<>:"/\\|?*%' else len(ch.encode("utf-8"))
    return sum(map(cost, text(entity))) <= 200


class SchemaMismatch(ValueError):
    """The store was built with a different schema. See :meth:`Nautilus.migrate`."""


@dataclass(frozen=True)
class Verdict:
    claim: Claim
    kind: Kind


@dataclass(frozen=True)
class Report:
    """What one call to :meth:`Nautilus.observe` amounted to."""

    verdicts: tuple[Verdict, ...]
    undeclared: tuple[tuple[str, str], ...]  # (entity, key) worth declaring
    unverified: tuple[Claim, ...] = ()  # recorded without a vote: no trusted signature

    @property
    def counts(self) -> dict[str, int]:
        return dict(Counter(v.kind.value for v in self.verdicts))


@dataclass(frozen=True)
class Layer:
    entity: str
    depth: int                  # 0 is the surface
    sank: str | None            # when these stopped being true
    facts: tuple[Fact, ...]
    shard_id: str
    below: str | None           # address of the next layer down
    below_sank: str | None      # so a dig knows when to stop without reading it

    def text(self) -> str:
        head = shown(f"{self.entity}, " + ("now" if self.depth == 0 else f"until {self.sank}"))
        return "\n".join([head] + [f"  {_describe(f)}" for f in self.facts])


@dataclass(frozen=True)
class AsOf:
    entity: str
    at: str
    facts: tuple[Fact, ...]
    reads: int                  # shards read to answer: the cost of the dig
    elsewhere: tuple[str, ...] = ()  # seen in other states, but not in the one asked about

    def text(self) -> str:
        lines = [shown(f"{self.entity}, as of {self.at}")]
        for f in self.facts:
            mark = "  [contested]" if f.contested_at(self.at) else ""
            mark += "  [unverified]" if f.unverified_at(self.at) else ""
            lines.append("  " + shown(f"{f.key}: {f.value_at(self.at)}{_condition(f)}") + mark)
        lines += ["  " + shown(f"{key}: nobody has seen it in this state") for key in self.elsewhere]
        return "\n".join(lines)


@dataclass(frozen=True)
class Leg:
    """A moment where the place changed. Everything between legs is unchanged."""

    at: str
    opened: tuple[Fact, ...]
    sank: tuple[Fact, ...]


def _condition(f: Fact) -> str:
    return f", when {worded(f.given)}" if f.given else ""


def _describe(f: Fact) -> str:
    span = f"since {f.start}" if f.end is None else f"{f.start} to {f.end}, {f.closed_by}"
    if f.replaced_by is not None:
        span += f" by {f.replaced_by}"
    if f.closed_by_whom:
        span += f", says {' and '.join(f.closed_by_whom)}"
    if f.end is None and f.doubted_by:
        span += f"; never true, says {' and '.join(f.doubted_by)}"
    if f.unverified and not f.agreement:
        span += "; unverified"
    if f.unverified_since:
        span += f"; unverified since {f.unverified_since}"
    if f.shared_task:
        span += f"; everyone was on the same task, {f.shared_task}"
    return shown(f"{f.key}: {f.value}{_condition(f)} ({span})") + ("  [contested]" if f.end is None and f.contested else "")


def _notes(f: Fact) -> list[str]:
    """What an agent must not miss. Spiritwriter prints these after the value."""
    notes = [f"only when {worded(f.given)}"] if f.given else []
    if f.closed_by == "withdrawn":
        notes.append(f"proposed {f.start}, taken back {f.end}, never settled")
    elif f.end is not None:
        notes.append(f"held {f.start} to {f.end}")
    elif f.contested:
        notes.append("disputed")
    if f.kind != "fact" and f.end is None and f.voices == 1:
        notes.append("one voice so far")
    notes += ["unverified"] if f.unverified and not f.agreement else []
    notes += ["may never have been true"] if f.doubted_by else []
    return [shown(n) for n in notes]


def _digest(record: dict[str, Any]) -> str:
    raw = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _layer_shard(record: dict[str, Any], facts: Iterable[Fact]) -> MemoryShard:
    # meta is outside the content address, so every atom points at its digest.
    # That also chains each layer to the one below, which the record names. A
    # source_ref is part of the address but is never shown to an agent.
    ref, entity = f"nautilus:record:{_digest(record)}", shown(record["entity"])
    over = lambda f: AtomStatus.ENDED if f.end is not None and f.closed_by != "withdrawn" else None
    # Spiritwriter shows an instruction by its text, and everything else by its value.
    words = lambda f: shown(f.value) if f.kind == "instruction" else f"{entity} / {_describe(f)}"
    atoms = [ShardAtom(text=words(f), kind=AtomKind(f.kind), entity=entity, key=shown(f.key),
                       value=shown(f.value), qualifiers=_notes(f), status=over(f), source_ref=ref) for f in facts]
    atoms = atoms or [ShardAtom(text=f"Nothing is known to be true of {entity} now.",
                                kind=AtomKind.CONTEXT, source_ref=ref)]
    return MemoryShard(atoms=atoms, scope=f"nautilus:layers:{text(record['entity'])}",
                       origin="nautilus-memory", decay_class=DecayClass.PERMANENT,
                       parent_shard_id=record["below"], meta={"record": record},
                       tags=["now" if record["sank"] is None else f"until {record['sank']}"])


class Nautilus:
    """Layered memory in a directory."""

    def __init__(self, root: str | Path, schema: Schema | None = None):
        self.root = Path(root)
        self.store = ShardStore(self.root)
        self._schema_path = self.root / "nautilus-schema.json"
        self.log = Log(self.root / "nautilus-log.jsonl", self.store._index_lock)
        if not self._schema_path.exists():
            with self.store._index_lock():
                if not self._schema_path.exists():  # nobody made one while we waited
                    self.schema = schema or Schema()
                    self._save_schema()
        if self._open(schema) != RULES:
            with self.store._index_lock():
                if self._open(schema) != RULES:
                    self.migrate(self.schema)
        if self._rules_file() != self.schema.overrides:
            with self.store._index_lock():
                self._reload_schema()
                if self._rules_file() != self.schema.overrides:  # nobody applied it while we waited
                    self.migrate(lambda now: now)

    def _rules_file(self) -> Overrides:
        """What ``nautilus.yaml`` says now, if there is one."""
        path = self.root / rules.FILE
        return rules.load(path) if path.exists() or path.is_symlink() else ()   # a broken link is a mistake

    def _open(self, wanted: Schema | None) -> Any:
        """Read the store's schema, and return the rules its layers were built by."""
        raw = json.loads(self._schema_path.read_text("utf-8"))
        self.schema = Schema.from_dict(raw)
        # A rules file is there to change what the program says, so it is no mismatch.
        if wanted is not None and replace(wanted, overrides=()).to_dict() != replace(self.schema, overrides=()).to_dict():
            raise SchemaMismatch(
                f"{self.root} was built with a different schema; open it without "
                "one and call migrate(new_schema) to rebuild its layers")
        return raw.get("rules")

    def _reload_schema(self) -> None:
        """Pick up a migration made by another process since we opened."""
        raw = json.loads(self._schema_path.read_text("utf-8"))
        if raw.get("applying"):     # somebody is at it now, so wait for them
            with self.store._index_lock():
                raw = json.loads(self._schema_path.read_text("utf-8"))
        if raw.get("rules") != RULES:
            raise SchemaMismatch(f"a change of rules in {self.root} was cut short; open it again to finish that" if raw.get("applying")
                                 else f"{self.root} is in use by another version of nautilus-memory")
        self.schema = Schema.from_dict(raw)

    def _save_schema(self, applying: bool = False) -> None:
        """Save it. While a change is ``applying`` no rules are named, so that if we die half way,
        whoever opens the store next rebuilds everything."""
        fd, tmp = tempfile.mkstemp(dir=self.root, prefix="nautilus-schema.", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"rules": 0, "applying": True, **self.schema.to_dict()} if applying
                      else {"rules": RULES, **self.schema.to_dict()}, f, indent=2, ensure_ascii=False)
        os.replace(tmp, self._schema_path)

    # ── writing ──────────────────────────────────────────────────────

    def observe(self, claims: Claim | Iterable[Claim], key: bytes | str | None = None) -> Report:
        """Record claims, reconcile the places they touch, report verdicts.

        With ``key``, sign them first. Use this for claims with no date of their
        own: ``Claim.signed`` has to date them, and then every repeat is news.
        """
        self._reload_schema()
        given = [claims] if isinstance(claims, Claim) else list(claims)
        for c in given:
            if not _fits(c.entity):
                raise ValueError(f"the name {c.entity[:40]!r}... is too long to keep")
        incoming = [c.signed(key) if key else c.stamped() for c in given]
        dated = {id(new) for old, new in zip(given, incoming) if old.observed_at is not None}
        by_entity: dict[str, list[Claim]] = defaultdict(list)
        for c in incoming:
            by_entity[text(c.entity)].append(c)

        kinds: dict[int, Kind] = {}
        undeclared: list[tuple[str, str]] = []
        for entity, batch in by_entity.items():
            timeline = self._record(entity, batch, dated, kinds)
            undeclared += [(timeline.entity, key) for key in timeline.undeclared]
        return Report(tuple(Verdict(c, kinds[id(c)]) for c in incoming), tuple(undeclared),
                      tuple(c for c in incoming if not self.schema.voice(c)[1]))

    def _record(self, entity: str, batch: list[Claim], dated: set[int], kinds: dict[int, Kind]) -> Timeline:
        # Held from reading the ledger to writing the log, so that what the log
        # puts down to these claims isn't the work of another process.
        with self.store._index_lock():
            self._reload_schema()   # it may have changed while we waited
            earliest: dict[tuple, str] = {}
            ledger = self.claims(entity)
            known = {c.id for c in ledger}
            schema, _ = linked(ledger + batch, self.schema)
            corrected = {(text(c.key), schema.canonical(c.key, c.value)) for c in ledger + batch if c.never and not c.same_as}
            pair = lambda c: (text(c.key), frozenset(self.schema.canonical(c.key, v) for v in (c.value, c.same_as)))
            unlinked = {pair(c) for c in ledger + batch if c.same_as and (c.never or c.ended)}
            for c in ledger:
                seen = earliest.get(c.said())
                if seen is None or instant(c.observed_at) < instant(seen):
                    earliest[c.said()] = c.observed_at
            for c in batch:
                seen = earliest.get(c.said())
                # The same observer repeating itself is already on record. But a
                # new sighting, dated by the caller or following a correction, is
                # new evidence even when the words are the same.
                evidence = id(c) in dated or (
                    pair(c) in unlinked if c.same_as else (text(c.key), schema.canonical(c.key, c.value)) in corrected)
                if c.id in known or (
                        not evidence and seen is not None and instant(seen) <= instant(c.observed_at)):
                    kinds[id(c)] = Kind.RESTATEMENT
                    continue
                self.store.put(c.to_shard())
                earliest[c.said()] = c.observed_at
            timeline = self._absorbed(entity, ledger, [c for c in batch if id(c) not in kinds])
            for c in batch:
                if id(c) not in kinds:
                    kinds[id(c)] = timeline.verdicts[c.id]
            return timeline

    def _unusable(self, entity: str, ledger: list[Claim], batch: list[Claim]) -> set[str]:
        """Claims that would leave a place impossible to work out, found before any is recorded."""
        if not _fits(entity):
            return {c.id for c in batch}

        def works(claims: list[Claim]) -> bool:
            try:
                reconcile([*ledger, *claims], self.schema)
                return True
            except Exception:  # whatever it is, recording it would make it permanent
                return False
        if works(batch):
            return set()
        kept: list[Claim] = []
        for c in batch:
            if works([*kept, c]):
                kept.append(c)
        return {c.id for c in batch} - {c.id for c in kept}

    def _absorbed(self, entity: str, ledger: list[Claim], new: list[Claim]) -> Timeline:
        """Rebuild a place that just gained claims, and log what that changed."""
        before = reconcile(ledger, self.schema) if ledger else None
        old = self._top(entity)
        timeline, top = self._rebuild(entity)
        changed = changes(before, timeline)
        heard = [said(c, timeline.verdicts.get(c.id), self.schema.canonical(c.key, c.value)) for c in new]
        if changed:
            self.log.add("shard_superseded" if old else "shard_created", entity=timeline.entity,
                         **({"old_shard_id": old, "new_shard_id": top} if old else {"shard_id": top}),
                         changes=changed, claims=sorted({c.id for c in new}), said=heard or None)
        elif heard:
            self.log.add("claims_recorded", entity=timeline.entity, said=heard)
        return timeline

    # ── sharing ──────────────────────────────────────────────────────

    def share(self, carrier: Carrier, entities: Iterable[str] | None = None, publisher: str = "") -> str:
        """Put claims where other stores can fetch them. Returns a ref to the list.

        All places, or only the ones named. Claims go as they were recorded, with
        their observers, sources and signatures.
        """
        chosen = self.entities() if entities is None else [text(e) for e in entities]
        shards = []
        for entity in chosen:
            claims = self.claims(entity)
            if not claims:
                raise KeyError(entity)
            shards += [c.to_shard() for c in claims]
        found = [carrier.publish(s) for s in sorted(shards, key=lambda s: s.shard_id)]
        return carrier.publish_manifest(ShardManifest(SCOPE, found, publisher_id=publisher))

    def fetch(self, carrier: Carrier, ref: str, entities: Iterable[str] | None = None,
              unsigned: bool = False) -> Fetched:
        """Add the claims that another store shared to this one.

        With signers in the schema, only claims signed by them get a vote, whoever
        passed them on. Without, everyone in the list would be taken at their
        word, so that has to be asked for with ``unsigned``.
        """
        self._reload_schema()
        if self.schema.signers is None and not unsigned:
            raise ValueError("this store trusts no one in particular, so anything fetched would get a vote; "
                             "list signers in the schema, or pass unsigned=True")
        ledgers = {e: self.claims(e) for e in self.entities()}
        have = {i for claims in ledgers.values() for c in claims for i in c.ids()}
        only = None if entities is None else {text(e) for e in entities}
        manifest, new, missing, refused = collect(carrier, ref, have, only)
        places: dict[str, list[Claim]] = defaultdict(list)
        for c in new:
            places[text(c.entity)].append(c)
        unusable: set[str] = set()
        for entity, batch in places.items():
            unusable |= self._unusable(entity, ledgers.get(entity, []), batch)
        new = [c for c in new if c.id not in unusable]
        refused = sorted([*refused, *unusable])
        if new or refused:  # counts and a few examples, as a list can be as long as its author likes
            self.log.add("claims_fetched", ref=ref, publisher=str(manifest.publisher_id)[:200], new=len(new),
                         missing=len(missing), refused=len(refused), for_example=refused[:3])
        # Places whose claims were all here already too, in case the last fetch was
        # cut off after recording them.
        listed = {e.shard_id for e in manifest.entries}
        places = {e: [] for e, claims in ledgers.items() if any(listed & c.ids() for c in claims)}
        for c in new:
            places.setdefault(text(c.entity), []).append(c)
        for entity, batch in places.items():
            with self.store._index_lock():
                self._reload_schema()
                ledger = self.claims(entity)
                for c in batch:
                    self.store.put(c.to_shard())
                self._absorbed(entity, ledger, batch)
        return Fetched(tuple(new), tuple(c for c in new if not self.schema.voice(c)[1]), tuple(missing), tuple(refused))

    def rebuild(self, entity: str) -> Timeline:
        """Recompute an entity's layers from its claims."""
        with self.store._index_lock():
            self._reload_schema()
            return self._rebuild(entity)[0]

    def _rebuild(self, entity: str) -> tuple[Timeline, str]:
        claims = self.claims(entity)
        if not claims:
            raise KeyError(entity)
        while True:
            timeline = reconcile(claims, self.schema)
            top = self._write_layers(timeline)
            # Another process may have added a claim since we read. Whoever
            # points the ref last re-reads after doing so, so none is missed.
            latest = self.claims(entity)
            if {c.id for c in latest} == {c.id for c in claims}:
                return timeline, top
            claims = latest

    def migrate(self, schema: Schema | Callable[[Schema], Schema]) -> None:
        """Adopt a schema and rebuild every place under it.

        To change part of the schema, pass a function that takes the current one.
        A whole schema is refused if somebody else changed it since we last read
        it, or their change would be lost.
        """
        # Held to the end, so nobody can write under the old schema in between.
        with self.store._index_lock():
            saved = Schema.from_dict(json.loads(self._schema_path.read_text("utf-8")))
            if callable(schema):
                schema = schema(saved)
            elif saved.to_dict() != self.schema.to_dict():
                self.schema = saved
                raise SchemaMismatch(f"somebody else changed the schema of {self.root} just now; "
                                     "look at it again, or pass a function that changes only what you mean to")
            self._adopt(saved, replace(schema, overrides=self._rules_file()))

    def _adopt(self, old: Schema, schema: Schema) -> None:
        settled = json.loads(self._schema_path.read_text("utf-8")).get("rules") == RULES
        self.schema = old
        self._save_schema(applying=True)
        self.schema = schema
        moved: list[str] = []
        try:
            self.store.delete_ref(_REF)  # older versions could leave one with no name
            # Go by the claims, so that a place whose surface was never written gets one.
            for scope in self.store.list_scopes():
                if scope.startswith(claims_scope("")) and _fits(entity := scope[len(claims_scope("")):]):
                    moved.append(entity)
                    self._move(entity, old)
            self._save_schema()
        except BaseException:
            self.schema = old   # what the file still says
            for entity in moved if old.to_dict() != schema.to_dict() else ():
                try:
                    self._move(entity, schema)
                except Exception as e:
                    settled = False
                    logger.warning("%s was left half way through a change of schema, and will be rebuilt when the store is next opened: %s", entity, e)
            if settled:     # it is as it was
                self._save_schema()
            raise
        self.log.add("rules_changed", rules=RULES, schema=self.schema.to_dict(),
                     file=rules.FILE if old.overrides != schema.overrides else None)

    def _move(self, entity: str, old: Schema) -> None:
        """Rebuild one place under a new schema, and log what that changed there."""
        with self.store._index_lock():
            claims = self.claims(entity)
            if not claims:
                return
            before = self._top(entity)
            try:  # what was on record, whatever rules it was worked out under
                facts = tuple(f for layer in self.dig(entity) for f in layer.facts)
            except (KeyError, LookupError, ValueError, TypeError):
                facts = None   # an older version's layers may be out of reach
            timeline, top = self._rebuild(entity)
            if facts is None:
                return
            changed = changes(replace(timeline, facts=facts, struck=reconcile(claims, old).struck), timeline)
            # What a value counts as can have changed too, and the log said that when it was claimed.
            meant = {(c.key, c.value): self.schema.canonical(c.key, c.value) for c in claims
                     if self.schema.canonical(c.key, c.value) != old.canonical(c.key, c.value)}
            if changed or meant:
                self.log.add("shard_superseded", entity=timeline.entity, old_shard_id=before, new_shard_id=top,
                             changes=changed, claims=[], because="the rules or the schema changed",
                             meanings=[{"key": k, "value": v, "canonical": to} for (k, v), to in meant.items()] or None)

    def _write_layers(self, timeline: Timeline) -> str:
        buried: dict[Any, list[Fact]] = defaultdict(list)
        surface = []
        for f in timeline.facts:
            if f.end is None:
                surface.append(f)
            else:
                buried[instant(f.end)].append(f)
        below, below_sank = None, None
        moments = sorted(buried)
        for i, moment in enumerate(moments):  # deepest first
            sank = min(f.end for f in buried[moment])
            below = self._write_layer(timeline.entity, len(moments) - i, sank,
                                      buried[moment], below, below_sank)
            below_sank = sank
        top = self._write_layer(timeline.entity, 0, None, surface, below, below_sank)
        self.store.set_ref(_REF + text(timeline.entity), top)
        return top

    def _write_layer(self, entity, depth, sank, facts, below, below_sank) -> str:
        record = {
            "entity": entity, "depth": depth, "sank": sank, "below": below,
            "below_sank": below_sank, "facts": [f.to_dict() for f in facts],
        }
        return self.store.put(_layer_shard(record, facts)).shard_id

    # ── reading ──────────────────────────────────────────────────────

    def entities(self) -> list[str]:
        return [name[len(_REF):] for name in self.store.list_refs(_REF) if name != _REF]

    def claims(self, entity: str) -> list[Claim]:
        """Everything anyone said about it. The full record, not a cheap read."""
        return [Claim.from_shard(s) for s in self.store.by_scope(claims_scope(entity))]

    def _read(self, shard_id: str) -> Layer:
        shard = self.store.get(shard_id)
        if shard is None:
            raise LookupError(f"layer {shard_id} is missing; rebuild the entity")
        record = shard.meta["record"]
        facts = tuple(Fact.from_dict(f) for f in record["facts"])
        if _layer_shard(record, facts).shard_id != shard_id:
            raise ValueError(f"layer {shard_id} does not match its own address")
        return Layer(record["entity"], record["depth"], record["sank"], facts,
                     shard_id, record["below"], record["below_sank"])

    def _top(self, entity: str) -> str | None:
        """Where the surface is. Spiritwriter empties a ref before it writes the new one."""
        for _ in range(100):
            top = self.store.get_ref(_REF + text(entity))
            if top != "":
                return top
            time.sleep(0.01)
        return None

    def surface(self, entity: str) -> Layer:
        """Everything still true, whatever its age. One read."""
        top = self._top(entity)
        if not top:
            raise KeyError(entity)
        return self._read(top)

    def context(self, entity: str, compact: bool = False, settled: bool = False) -> str:
        """What is current, rendered by spiritwriter to put in front of an agent.

        Conditions and disputes are spelled out. Use this and not
        ``store.by_entity``, which returns the claims, today's layers and every
        layer they replaced, with nothing to say which are current. ``settled``
        leaves out whatever is disputed or still short of its quorum.
        """
        return self._told(self.surface(entity), compact, settled)

    def _told(self, layer: Layer, compact: bool, settled: bool = False) -> str:
        # Built again from what was just checked, since tags on disk aren't.
        facts = [f for f in layer.facts if not settled or self._agreed(f)]
        top = _layer_shard(self.store.get(layer.shard_id).meta["record"], facts)
        if not facts and layer.facts:
            return "Nothing is settled yet."
        return top.hydrate_compact() if compact else top.hydrate_context()

    def _agreed(self, f: Fact) -> bool:
        return not f.contested and not f.doubted_by and f.voices >= self.schema.attribute(f.key).quorum

    def parked(self, entity: str) -> tuple[Fact, ...]:
        """What too few voices have backed so far. Kept, because one of them may be onto something."""
        return tuple(f for f in self.surface(entity).facts
                     if f.voices < self.schema.attribute(f.key).quorum)

    def similar(self, entity: str, least: float = 0.6,
                score: Callable[[str, str], float] = likeness) -> tuple[Similar, ...]:
        """Pairs on the surface that may be one thing in different words.

        Suggestions only. To join a pair, say so: ``Claim(..., value=one,
        same_as=other)``. A pair that somebody has already ruled on is left out.
        """
        ruled = {(text(c.key), frozenset((self.schema.canonical(c.key, c.value), self.schema.canonical(c.key, c.same_as))))
                 for c in self.claims(entity) if c.same_as and (c.ended or c.never) and self.schema.voice(c)[1]}
        return tuple(s for s in similar(self.surface(entity).facts, least, score)
                     if (text(s.a.key), frozenset((s.a.canonical, s.b.canonical))) not in ruled)

    def due(self, entity: str, at: str | None = None) -> tuple[Fact, ...]:
        """Facts on the surface nobody has confirmed within their window.

        They stay on the surface: unconfirmed is not the same as untrue.
        Evergreen facts are never due. One read.
        """
        when = instant(at or now())
        return tuple(f for f in self.surface(entity).facts
                     if not self.schema.attribute(f.key).fresh(instant(f.last_seen), when))

    def dig(self, entity: str, depth: int | None = None) -> Iterator[Layer]:
        """Yield layers from the surface down, reading each only when asked."""
        layer = self.surface(entity)
        yield layer
        while layer.below and (depth is None or layer.depth < depth):
            layer = self._read(layer.below)
            yield layer

    def as_of(self, entity: str, at: str, known_at: str | None = None,
              given: Mapping[str, str] | None = None) -> AsOf:
        """What was true then.

        With ``known_at``, what we would have answered at that time, using only
        claims already observed. That replays the ledger, so it costs more.

        With ``given``, only what was seen in that state: facts that held
        everywhere, and facts whose every condition is met. Things seen only in
        other states are named in ``elsewhere``, not guessed at. Without
        ``given``, every fact is included and says what state it was seen in.
        """
        supposed = None if given is None else set(assuming(given))

        def answer(name: str, facts: Iterable[Fact], reads: int) -> AsOf:
            held = sorted(facts, key=lambda f: (text(f.key), instant(f.start), f.canonical, f.given))
            if supposed is None:
                return AsOf(name, at, tuple(held), reads)
            fits = [f for f in held if supposed.issuperset(f.given)]
            # Something true everywhere needn't be repeated for this state.
            fits = [f for f in fits if not any(
                (g.key, g.canonical) == (f.key, f.canonical) and set(g.given) < set(f.given) for g in fits)]
            missing = {f.key for f in held} - {f.key for f in fits}
            return AsOf(name, at, tuple(fits), reads, tuple(sorted(missing)))
        if known_at is not None:
            claims = self.claims(entity)
            if not claims:
                raise KeyError(entity)
            known = [c for c in claims if instant(c.observed_at) <= instant(known_at)]
            facts = reconcile(known, self.schema).facts
            return answer(min(c.entity for c in claims), (f for f in facts if f.held_at(at)), len(claims))

        found: list[Fact] = []
        reads = 0
        for layer in self.dig(entity):
            reads += 1
            found += [f for f in layer.facts if f.held_at(at)]
            if layer.below_sank is None or instant(layer.below_sank) <= instant(at):
                break  # everything deeper had already sunk by then
        return answer(layer.entity, found, reads)

    def pattern(self, entity: str, at: str | None = None) -> Survey:
        """What the recorded states seem to depend on. A reading, never stored.

        Reads the ledger as well as the layers, because where something was
        looked for and not found is only in the claims. Once the schema lists
        signers, only trusted claims are read.
        """
        from nautilus_memory.framings import Look, survey

        when = at or now()
        saw: dict[Any, list] = defaultdict(list)
        missed: dict[Any, list] = defaultdict(list)
        held, unsure = set(), set()
        claims = [c for c in self.claims(entity) if self.schema.voice(c)[1]]
        schema, _ = linked(claims, self.schema)
        claims, everything = [c for c in claims if not c.same_as], claims
        facts = self.as_of(entity, when).facts if self.schema.signers is None else [
            f for f in reconcile(everything, self.schema).facts if f.held_at(when)]
        for f in facts:
            where = (f.given, text(f.key), f.canonical)
            held.add(where)
            if f.contested_at(when):
                unsure.add((f.given, text(f.key)))
            elif f.given:
                saw[f.given].append((f.key, f.value_at(when)))
        for c in claims:
            where = (c.given, text(c.key), schema.canonical(c.key, c.value))
            if c.given and c.ended and where not in held and where[:2] not in unsure \
                    and instant(c.at) <= instant(when):
                missed[c.given].append((c.key, c.value))
        return survey((Look(g, saw[g], missed[g]) for g in {*saw, *missed}), schema)

    # ── being used ───────────────────────────────────────────────────

    def recall(self, entity: str, by: str, session: str | None = None, compact: bool = False) -> Recall:
        """:meth:`context`, and a note in the log of who was shown it."""
        layer = self.surface(entity)
        shown_ = [{"fact_id": f.fact_id, "key": f.key, "value": f.value, "given": dict(f.given)} for f in layer.facts]
        ref = self.log.add("shard_resolved", by, shard_id=layer.shard_id, resolved_by=by, entity=layer.entity,
                           facts=shown_, session=session)
        return Recall(self._told(layer, compact), ref, layer.facts)

    def outcome(self, recall: Recall | str, helped: bool, by: str, about: Iterable[str] = (),
                note: str | None = None) -> str | None:
        """Say whether what was recalled turned out to help.

        ``about`` names the facts it came down to, as ``key`` or ``key=value``.
        Without it, only a recall of a single fact says anything about that fact.
        """
        ref = recall.ref if isinstance(recall, Recall) else recall
        if ref is None:
            return None
        event = self.log.find(ref)
        if event["type"] != "shard_resolved":
            raise ValueError("an outcome is about something recalled, and that ref is something else")
        if not isinstance(helped, bool):
            raise ValueError(f"'helped' must be true or false, got {helped!r}")
        named = {text(a) for a in ([about] if isinstance(about, str) else about)}
        facts = [f for f in event["facts"] if {text(f["key"]), text(f"{f['key']}={f['value']}")} & named]
        missing = named - {n for f in facts for n in (text(f["key"]), text(f"{f['key']}={f['value']}"))}
        if missing:
            raise ValueError(f"that recall did not include {', '.join(sorted(missing))}")
        if not named and len(event["facts"]) == 1:
            facts = event["facts"]
        return self.log.add("memory_outcome", by, recall=ref, entity=event["entity"], helped=helped,
                            facts=facts, note=note)

    def _outcomes(self) -> Iterator[Claim]:
        """Outcomes as testimony: it helped, so it holds. Or it didn't, so perhaps not."""
        try:
            events = [e for e in self.log.events() if e["type"] == "memory_outcome"]
        except ValueError as e:
            logger.warning("left out what was reported to help, as %s can't be read: %s", self.log.path, e)
            return
        schemas, said = {}, {}
        for place in {text(e["entity"]) for e in events}:
            claims = self.claims(place)
            schemas[place], _ = linked(claims, self.schema)
            said[place] = {(text(c.key), schemas[place].canonical(c.key, c.value), text(c.observer)) for c in claims if not c.same_as}
        for e in events:
            place = text(e["entity"])
            for f in e["facts"]:
                # Nobody gets to be their own witness.
                if (text(f["key"]), schemas[place].canonical(f["key"], f["value"]), text(e["agent_id"])) not in said[place]:
                    yield Claim(e["entity"], f["key"], f["value"], e["ts"], f"{e['agent_id']}, from use",
                                ended=not e["helped"], observed_at=e["ts"], given=f["given"])

    def credibility(self, remembers: int | str = REMEMBERS) -> Credibility:
        """How reliable each observer seems, judged across every place on record.

        Reports of what helped are read too, except on what the reporter claimed
        themselves. Whoever gives them is scored for that apart from what they claim. With signers they are left out, as the log
        isn't signed. Advice only: it reads everything and changes nothing.
        """
        said = [c for e in self.entities() for c in self.claims(e)]
        return credibility(said, self.schema, remembers, reports=self._outcomes())

    def struck(self, entity: str) -> tuple[Struck, ...]:
        """What was once on record but turned out never to have been true.

        Struck facts are not in any layer, so digging never meets them. They
        stay in the ledger, and ``as_of(..., known_at=...)`` still shows what we
        believed before the correction.
        """
        claims = self.claims(entity)
        if not claims:
            raise KeyError(entity)
        return reconcile(claims, self.schema).struck

    def legs(self, entity: str) -> list[Leg]:
        """Every moment something changed, oldest first. Digs to the bottom."""
        opened, sank, label = defaultdict(list), defaultdict(list), {}
        for layer in self.dig(entity):
            for f in layer.facts:
                opened[instant(f.start)].append(f)
                label[instant(f.start)] = min(label.get(instant(f.start), f.start), f.start)
                if f.end is not None:
                    sank[instant(f.end)].append(f)
                    label[instant(f.end)] = min(label.get(instant(f.end), f.end), f.end)
        return [Leg(label[t], tuple(opened[t]), tuple(sank[t])) for t in sorted(label)]
