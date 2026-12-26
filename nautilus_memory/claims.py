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
_TRACE = re.compile(r"chain:(.+)#[0-9a-f]{64}")  # what TraceEmitter.current_trace_ref() gives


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


def same_voice(voice: str) -> str:
    """What two spellings of one voice share. Session ids are exact, names are not."""
    return voice if voice.startswith("session ") else text(voice)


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

    ``session`` is the working session it came from: its id, or a trace ref
    from spiritwriter's ``TraceEmitter``. Everyone in a session is one voice,
    whatever they are called, and two sessions are two. ``task`` says what the
    session was doing, so agreement that all came from one task can be marked.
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
    session: str | None = None
    task: str | None = None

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
        for name in ("session", "task"):
            said = getattr(self, name)
            if said is not None and (not isinstance(said, str) or not text(said)):
                raise ValueError(f"{name!r} must be non-empty text, got {said!r}")
        if self.session:
            object.__setattr__(self, "session", self.session.strip())
            if text(self.session).startswith("chain:") and not _TRACE.fullmatch(self.session):
                raise ValueError(f"not a trace ref: {self.session!r}")
        instant(self.at)
        if self.observed_at is not None:
            instant(self.observed_at)

    @property
    def voice(self) -> str:
        """Who this counts as: the session if there is one, else the observer."""
        if not self.session:
            # So that someone called "session 7" is not taken for session 7.
            borrowed = text(self.observer).startswith("session ")
            return f"observer {self.observer}" if borrowed else self.observer
        trace = _TRACE.fullmatch(self.session)
        return f"session {trace[1] if trace else self.session}"

    def said(self) -> tuple:
        """Everything except when it was learned, and where in the session."""
        return (self.entity, self.key, self.value, instant(self.at),
                self.observer, self.ended, self.source, self.given, self.never,
                self.session and self.voice, self.task)

    def stamped(self) -> Claim:
        return self if self.observed_at else replace(self, observed_at=now())

    @property
    def id(self) -> str:
        return self.to_shard().shard_id

    def to_shard(self, plain: bool = False) -> MemoryShard:
        """``plain`` is how denials and conditional claims were written before 0.2.

        Readers that build context from an atom's value would take "no longer a
        river" for "a river", so the value now says so itself.
        """
        # shard_id covers atoms, scope and origin but not meta. Every field is
        # therefore in the atom or origin, and from_shard re-derives the id.
        meta = {"at": self.at, "ended": self.ended, "observed_at": self.observed_at}
        if self.given:
            meta["given"] = dict(self.given)
        if self.never:
            meta["never"] = True
        value = self.value
        if not plain:
            value = f"{'never ' if self.never else 'no longer ' if self.ended else ''}{value}"
            value += f" (only when {worded(self.given)})" if self.given else ""
        if value != self.value:
            meta["value"] = self.value
        came = {k: v for k, v in (("session", self.session), ("task", self.task)) if v}
        meta |= came
        # As JSON, because assumptions can contain any words, "and" and "is" included.
        condition = f", given {json.dumps(self.given, ensure_ascii=False)}," if self.given else ""
        verb = "was never" if self.never else "no longer" if self.ended else "is"
        return MemoryShard(
            atoms=[ShardAtom(
                text=f"As of {self.at}{condition or ','} {self.entity} / {self.key} {verb} "
                     f"{self.value} (observed {self.observed_at})"
                     + (f" {json.dumps(came, ensure_ascii=False)}" if came else ""),
                kind=AtomKind.FACT, entity=self.entity, key=self.key,
                value=value, source_ref=self.source,
            )],
            scope=claims_scope(self.entity),
            origin=self.observer,
            decay_class=DecayClass.PERMANENT,
            trace_ref=self.session if self.session and _TRACE.fullmatch(self.session) else None,
            meta=meta,
        )

    @classmethod
    def from_shard(cls, shard: MemoryShard) -> Claim:
        atom = shard.atoms[0]
        claim = cls(**{
            "entity": atom.entity or "", "key": atom.key or "", "value": atom.value or "",
            "observer": shard.origin, "source": atom.source_ref, **shard.meta,
        })
        if shard.shard_id not in (claim.id, claim.to_shard(plain=True).shard_id):
            raise ValueError(f"claim {shard.shard_id} does not match its own address")
        return claim

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Claim:
        return cls(**d)
