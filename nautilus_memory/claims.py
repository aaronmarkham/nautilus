"""Claims: what an observer said, kept forever and never edited."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Mapping

from spiritwriter.fabric.shard import AtomKind, DecayClass, MemoryShard, ShardAtom

from nautilus_memory.schema import text

_YEAR = re.compile(r"\d{4}")
_MONTH = re.compile(r"\d{4}-\d{2}")


def instant(when: str) -> datetime:
    """Parse ISO time of any precision to its first moment, in UTC.

    ``1850`` means the start of 1850, so it equals ``1850-01-01``.
    """
    if not isinstance(when, str):
        raise ValueError(f"a time must be text such as '1850' or '2024-03-01', got {when!r}")
    raw = when.strip()
    if _YEAR.fullmatch(raw):
        raw += "-01-01"
    elif _MONTH.fullmatch(raw):
        raw += "-01"
    if raw.endswith(("Z", "z")):
        raw = raw[:-1] + "+00:00"
    parsed = datetime.fromisoformat(raw)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    try:
        return parsed.astimezone(timezone.utc)
    except OverflowError:
        raise ValueError(f"{when!r} is outside the years that can be stored") from None


Given = tuple[tuple[str, str], ...]


def assuming(given: Mapping[str, str] | Given | None) -> Given:
    """Put a set of assumptions in one canonical order and spelling."""
    pairs = given.items() if isinstance(given, Mapping) else (given or ())
    folded = sorted((text(k), text(v)) for k, v in pairs)
    if any(not k or not v for k, v in folded):
        raise ValueError("an assumption needs a name and a value")
    if len({k for k, _ in folded}) != len(folded):
        raise ValueError("an assumption can only have one value at a time")
    return tuple(folded)


def worded(given: Given) -> str:
    return " and ".join(f"{k} is {v}" for k, v in given)


def shown(value: str) -> str:
    """Escape what could forge a line, or hide one, in text output."""
    return "".join(
        ch if ch.isprintable() or ch in "\u200c\u200d" else ch.encode("unicode_escape").decode()
        for ch in value)


def now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def claims_scope(entity: str) -> str:
    return f"nautilus:claims:{text(entity)}"


@dataclass(frozen=True)
class Claim:
    """``entity``'s ``key`` was ``value`` as of ``at``, says ``observer``.

    ``ended=True`` says the opposite: from ``at`` on, that value no longer
    holds. ``at`` is when it was true in the world; ``observed_at`` is when we
    learned it, and is filled in on arrival if left out. ``never=True`` corrects
    the record: what was claimed to hold at ``at`` was never true at all. ``given`` holds the
    assumptions the claim depends on, if any.

    ``source`` names what the observer is going on: a document, a photo, a scan.
    A denial without one counts for less, and everyone naming the same source
    counts as one voice, so name the particular item ("photo 14 May, north
    bank"), not its kind ("photo").
    """

    entity: str
    key: str
    value: str
    at: str
    observer: str
    ended: bool = False
    observed_at: str | None = None
    source: str | None = None
    given: Given = ()
    never: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "given", assuming(self.given))
        for name in ("entity", "key", "value", "observer"):
            if not isinstance(getattr(self, name), str) or not text(getattr(self, name)):
                raise ValueError(f"claim needs a non-empty string {name!r}")
        if not isinstance(self.ended, bool):
            raise ValueError(f"'ended' must be true or false, got {self.ended!r}")
        if not isinstance(self.never, bool):
            raise ValueError(f"'never' must be true or false, got {self.never!r}")
        if self.never and self.ended:
            raise ValueError("something that was never true cannot also have ended")
        if self.source is not None and not isinstance(self.source, str):
            raise ValueError(f"'source' must be text, got {self.source!r}")
        instant(self.at)
        if self.observed_at is not None:
            instant(self.observed_at)

    def said(self) -> tuple:
        """Everything except when it was learned."""
        return (self.entity, self.key, self.value, instant(self.at),
                self.observer, self.ended, self.source, self.given, self.never)

    def stamped(self) -> Claim:
        return self if self.observed_at else replace(self, observed_at=now())

    @property
    def id(self) -> str:
        return self.to_shard().shard_id

    def to_shard(self) -> MemoryShard:
        # shard_id covers atoms, scope and origin but not meta. Every field is
        # therefore in the atom or origin, and from_shard re-derives the id.
        meta = {"at": self.at, "ended": self.ended, "observed_at": self.observed_at}
        if self.given:
            meta["given"] = dict(self.given)
        if self.never:
            meta["never"] = True
        # As JSON, because assumptions can contain any words, "and" and "is" included.
        condition = f", given {json.dumps(self.given, ensure_ascii=False)}," if self.given else ""
        verb = "was never" if self.never else "no longer" if self.ended else "is"
        return MemoryShard(
            atoms=[ShardAtom(
                text=f"As of {self.at}{condition or ','} {self.entity} / {self.key} {verb} "
                     f"{self.value} (observed {self.observed_at})",
                kind=AtomKind.FACT, entity=self.entity, key=self.key,
                value=self.value, source_ref=self.source,
            )],
            scope=claims_scope(self.entity),
            origin=self.observer,
            decay_class=DecayClass.PERMANENT,
            meta=meta,
        )

    @classmethod
    def from_shard(cls, shard: MemoryShard) -> Claim:
        atom = shard.atoms[0]
        claim = cls(
            entity=atom.entity or "", key=atom.key or "", value=atom.value or "",
            observer=shard.origin, source=atom.source_ref, **shard.meta,
        )
        if claim.id != shard.shard_id:
            raise ValueError(f"claim {shard.shard_id} does not match its own address")
        return claim

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Claim:
        return cls(**d)
