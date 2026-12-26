"""Claims: what an observer said, kept forever and never edited."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any, Mapping

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from spiritwriter.fabric.emitter import parse_trace_ref
from spiritwriter.fabric.shard import (AtomKind, AtomStatus, DecayClass, MemoryShard, ShardAtom,
                                       pubkey_thumbprint)

from nautilus_memory.schema import text

_YEAR = re.compile(r"\d{4}")
_MONTH = re.compile(r"\d{4}-\d{2}")

# How claims have been written, newest first. Old ones still open, and a signed
# one stays in the form it was signed in.
#   2  status, qualifiers and session are spiritwriter's own (0.12.5)
#   1  the value spelled out "no longer" and "only when"
#   0  neither was in the value
FORMS = (2, 1, 0)
# Older versions took trace refs that spiritwriter now refuses, such as a run id
# with a tab in it. They still have to open.
_OLD_TRACE = re.compile(r"chain:(.+)#[0-9a-f]{64}")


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


def public_key(key: Any) -> bytes:
    """The raw bytes of an Ed25519 public key written as 64 hex digits."""
    if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key):
        raise ValueError(f"a public key is 64 lowercase hex digits, got {key!r}")
    return bytes.fromhex(key)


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

    ``same_as`` makes it a claim about words: that ``value`` means the same as
    this other value of the same key. Once enough voices say so, the two count as
    one, along with everyone behind them.

    ``signed_by`` and ``signature`` come from :meth:`signed`. A claim checks its
    own signature when it is made, so one that exists with a signature is
    genuine. Whether that key is trusted is up to ``Schema.signers``.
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
    same_as: str | None = None
    signed_by: str | None = None   # public key, hex
    signature: str | None = None   # hex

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
            if text(self.session).startswith("chain:"):
                self._run  # refuses anything malformed
        if self.same_as is not None:
            if not isinstance(self.same_as, str) or not text(self.same_as):
                raise ValueError(f"'same_as' must be non-empty text, got {self.same_as!r}")
            if self.given:
                raise ValueError("what words mean can't depend on a condition")
        instant(self.at)
        if self.observed_at is not None:
            instant(self.observed_at)
        if self.signed_by is not None or self.signature is not None:
            self._check_signature()

    def _check_signature(self) -> None:
        if not isinstance(self.signature, str) or self.observed_at is None:
            raise ValueError("a signed claim needs its key, its signature and 'observed_at'")
        _form_signed(self)

    def signed(self, key: bytes | str) -> Claim:
        """This claim, signed with a private key (32 bytes, or hex).

        ``spiritwriter.fabric.generate_signing_keypair`` makes one. Changing
        anything afterwards makes the signature wrong, so sign last.
        """
        seed = bytes.fromhex(key) if isinstance(key, str) else key
        draft = replace(self, signed_by=None, signature=None).stamped()
        pub = Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes_raw().hex()
        shard = draft._shard(FORMS[0], signed_by=pub)
        shard.sign(seed)
        return replace(draft, signed_by=pub, signature=shard.signature)

    @property
    def voice(self) -> str:
        """Who this counts as: the session if there is one, else the observer.

        That is by their own account. ``Schema.voice`` also asks who signed it.
        """
        if not self.session:
            # So that someone called "session 7" is not taken for session 7.
            borrowed = text(self.observer).startswith("session ")
            return f"observer {self.observer}" if borrowed else self.observer
        return f"session {self._run}"

    @property
    def _run(self) -> str | None:
        """The session's id, out of a trace ref if that is what we have."""
        if not self.session or not text(self.session).startswith("chain:"):
            return self.session
        try:
            return parse_trace_ref(self.session).run_id
        except ValueError:
            old = _OLD_TRACE.fullmatch(self.session)
            if old is None:
                raise
            return old[1]

    def said(self) -> tuple:
        """Everything except when it was learned, and where in the session."""
        return (self.entity, self.key, self.value, instant(self.at),
                self.observer, self.ended, self.source, self.given, self.never,
                self.session and self.voice, self.task, self.same_as, self.signed_by)

    def stamped(self) -> Claim:
        return self if self.observed_at else replace(self, observed_at=now())

    @property
    def id(self) -> str:
        return self.to_shard().shard_id

    def ids(self) -> set[str]:
        """Every address this claim may have been stored under, in older forms too."""
        return {self._shard(form, self.signed_by).shard_id for form in FORMS}

    def to_shard(self) -> MemoryShard:
        return self._stamped_shard(_form_signed(self) if self.signature else FORMS[0])

    def _stamped_shard(self, form: int) -> MemoryShard:
        shard = self._shard(form, self.signed_by)
        if self.signature:
            shard.created_by = pubkey_thumbprint(public_key(self.signed_by))
            shard.signature = self.signature
        return shard

    def _shard(self, form: int, signed_by: str | None = None) -> MemoryShard:
        # shard_id covers atoms, scope, origin and session but not meta. Every field
        # is therefore in one of those, and from_shard re-derives the id.
        meta = {"at": self.at, "ended": self.ended, "observed_at": self.observed_at}
        if self.given:
            meta["given"] = dict(self.given)
        if self.never:
            meta["never"] = True
        value, only = self.value, [f"only when {worded(self.given)}"] if self.given else []
        if self.same_as:
            only.append(f"not a claim that this holds, only that it means the same as: {self.same_as}")
        if form == 1:
            value = f"{'never ' if self.never else 'no longer ' if self.ended else ''}{value}"
            value += f" ({only[0]})" if only else ""
        if value != self.value:
            meta["value"] = self.value
        native = dict(qualifiers=only, status=AtomStatus.DENIED if self.never else
                      AtomStatus.ENDED if self.ended else None) if form == 2 else {}
        came = {k: v for k, v in (
            ("session", self.session), ("task", self.task), ("same_as", self.same_as), ("signed_by", signed_by)) if v}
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
                value=value, source_ref=self.source, **native,
            )],
            scope=claims_scope(self.entity),
            origin=self.observer,
            decay_class=DecayClass.PERMANENT,
            created_at=self.observed_at or now(),  # signed too, so it has to come out the same
            trace_ref=self.session if self._run != self.session else None,
            session=self._run if form == 2 else None,
            meta=meta,
        )

    @classmethod
    def from_shard(cls, shard: MemoryShard) -> Claim:
        atom = shard.atoms[0]
        claim = cls(**{
            "entity": atom.entity or "", "key": atom.key or "", "value": atom.value or "",
            "observer": shard.origin, "source": atom.source_ref, "signature": shard.signature, **shard.meta,
        })
        if shard.shard_id not in claim.ids():
            raise ValueError(f"claim {shard.shard_id} does not match its own address")
        return claim

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Claim:
        return cls(**d)


@lru_cache(maxsize=1 << 16)
def _form_signed(claim: Claim) -> int:
    """The form its signature fits. A signature covers how a claim was written down."""
    key = public_key(claim.signed_by)
    for form in FORMS:
        try:
            claim._stamped_shard(form).verify(key)
            return form
        except (InvalidSignature, ValueError):
            continue
    raise ValueError("this claim's signature does not match what it says")
