"""What the caller declares in advance, so reconciliation never has to guess.

What can be declared:

* **Attributes.** ``one`` means a place holds a single value at a time
  (population), so a different value replaces the old one. ``many`` means
  values accumulate (has a market, has a mill), so nothing sinks unless
  observers say it ended. ``quorum`` is how many distinct observers must agree
  before anything sinks; set it to 1 when there is only one source.
  Well-supported facts take more: a challenge must also exceed ``resistance``,
  a share of the observers who back the fact and are still fresh.
  ``bare_denial`` is what "that's not true" counts for when it comes with no
  source. ``fresh_for`` is how long a sighting stays good: some days, or ``evergreen``.
  After that the fact is due a check, and the sighting no longer counts as a
  vote when a rival turns up later. Votes cast since the rival appeared always
  count, however slowly they come in. Undeclared attributes are ``many``: burying something
  true is the worse mistake, so sinking has to be opted into.
* **Substitutions.** Known swaps (a rename, a version bump). If a declared
  swap turns the old value into the new one exactly, nothing happened.
* **Signers.** Whose signatures to trust. With none, observers are taken at their
  word. With any, only claims signed by a listed key get a vote. The rest are
  still recorded, and can add or question a fact, but never settle anything. An
  empty list means nobody has a vote. Only ``signers=None`` turns signing off.
"""

from __future__ import annotations

import re
import unicodedata
from fnmatch import fnmatchcase
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from decimal import Context, Decimal, InvalidOperation
from fractions import Fraction
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from nautilus_memory.claims import Claim

EVERGREEN = "evergreen"
MAX_DAYS = 36_500
_GROUPED = re.compile(r"[+-]?\d{1,3}(,\d{3})+(\.\d+)?")


def text(value: str) -> str:
    """Fold case, Unicode form, whitespace and a trailing full stop."""
    # Each step can expose work for the others ("noon. ." ends in a full stop
    # again), so repeat until nothing changes. Addresses depend on it.
    while True:
        folded = " ".join(unicodedata.normalize("NFKC", value).casefold().split()).rstrip(". ")
        if folded == value:
            return folded
        value = folded


def number(value: str) -> str:
    """``5,000`` and ``5000.0`` are the same number. Anything else is text."""
    raw = text(value)
    if _GROUPED.fullmatch(raw):
        raw = raw.replace(",", "")
    try:
        parsed = Decimal(raw)
    except InvalidOperation:
        return raw
    if not parsed.is_finite():
        return raw
    if parsed == 0:
        return "0"
    # Past this it is not a number anyone means, and writing out the zeros of
    # "1e9999999" would take all day. Compare it as it was written.
    if abs(parsed.adjusted()) > 100 or len(parsed.as_tuple().digits) > 100:
        return raw
    return format(parsed.normalize(Context(prec=100)), "f")


_SHORT = [(r"\bwon't\b", "will not"), (r"\bcan't\b", "can not"), (r"\bcannot\b", "can not"), 
          (r"(?<![^\s(])([^\W\d_]+)n't\b", r"\1 not")]


def wording(value: str) -> str:
    """For statements: ignore "the", commas, closing punctuation and short forms like "don't".

    This merges without a vote, so it drops only what hardly ever matters, and
    leaves anything that could be code alone: quotes, "!= 200", "call save!", "git add .".
    """
    while True:
        # Not `text`, which would take the dot off "git add .".
        out = " ".join(unicodedata.normalize("NFKC", value).casefold().split())
        out = out.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
        for short, full in _SHORT:
            out = re.sub(short, full, out)
        out = re.sub(r"(?<!\S)(?!no,)([^\W\d_]+),(?!\S)", r"\1", out)  # a comma after a plain word
        out = re.sub(r"(?<!\S)([^\W\d_]+)[;:]$", r"\1", out)           # and these after the last one
        out = re.sub(r"(?<=[\w)\"'])\.$", "", out)
        out = re.sub(r"(?<!\S)the(?!\S)", " ", out)
        out = " ".join(out.split()) or value
        if out == value:
            return out
        value = out


# What an agent is told a value is. The names are spiritwriter's.
KINDS = ("fact", "decision", "convention", "instruction", "preference")

# Named rather than arbitrary callables, so a schema is plain data that two
# observers can exchange and get the same answer from.
NORMALIZERS = {"text": text, "number": number, "wording": wording}


@dataclass(frozen=True)
class Attribute:
    holds: str = "many"      # "one" value at a time, or "many"
    normalize: str = "text"  # a key of NORMALIZERS
    quorum: int = 2          # distinct observers needed before a value sinks
    fresh_for: int | str = 90  # days a sighting stays good, or "evergreen"

    framings: int = 2        # different framings it must hold in to be core
    resistance: float = 0.5  # share of a fact's fresh backers a challenge must exceed
    # What a denial with no source counts for, 0 to 1. Unset, it is half a vote,
    # or a whole one where the quorum is 1 and a single source is trusted anyway.
    bare_denial: float | None = None
    # What these are, one of KINDS. Anything but a fact is a learning: it is shown
    # as what it is, and says so while only one voice has it.
    kind: str = "fact"

    def __post_init__(self) -> None:
        if self.holds not in ("one", "many"):
            raise ValueError(f"holds must be 'one' or 'many', got {self.holds!r}")
        if self.kind not in KINDS:
            raise ValueError(f"unknown kind {self.kind!r}; use one of {', '.join(KINDS)}")
        if self.normalize not in NORMALIZERS:
            raise ValueError(
                f"unknown normalizer {self.normalize!r}; use one of {sorted(NORMALIZERS)}"
            )
        if type(self.resistance) not in (int, float) or not 0 <= self.resistance <= 100:
            raise ValueError(f"resistance must be a number from 0 to 100, got {self.resistance!r}")
        if self.bare_denial is not None and (
                type(self.bare_denial) not in (int, float) or not 0 <= self.bare_denial <= 1):
            raise ValueError(f"bare_denial must be a number from 0 to 1, got {self.bare_denial!r}")
        if type(self.framings) is not int or self.framings < 1:
            raise ValueError(f"framings must be a whole number from 1, got {self.framings!r}")
        if type(self.quorum) is not int or self.quorum < 1:
            raise ValueError(f"quorum must be a whole number from 1, got {self.quorum!r}")
        if self.fresh_for != EVERGREEN and (
                type(self.fresh_for) is not int or not 0 <= self.fresh_for <= MAX_DAYS):
            raise ValueError(
                f"fresh_for must be 0 to {MAX_DAYS} days or {EVERGREEN!r}, got {self.fresh_for!r}")

    def needed(self, backers: int) -> int:
        """Votes it takes to sink a fact with this many fresh backers."""
        # Through str, so 0.29 means 29/100 and not the nearest binary float.
        return max(self.quorum, backers * Fraction(str(self.resistance)) // 1 + 1)

    @property
    def denial_weight(self) -> Fraction:
        """What a denial with no source counts for."""
        if self.bare_denial is None:
            return Fraction(1) if self.quorum == 1 else Fraction(1, 2)
        return Fraction(str(self.bare_denial))

    def fresh(self, seen: datetime, when: datetime) -> bool:
        """Is something seen then still good now, or does it need checking?"""
        return self.fresh_for == EVERGREEN or when - seen <= timedelta(days=self.fresh_for)


@dataclass(frozen=True)
class Substitution:
    """A swap that is not a change. ``key=None`` applies to every attribute."""

    old: str
    new: str
    key: str | None = None

    def __post_init__(self) -> None:
        if not text(self.old):
            raise ValueError("a substitution needs a non-empty 'old'")

    def apply(self, value: str) -> str:
        # Whole tokens only: 1.2 must not match inside 1.2.3 or 11.2.
        pattern = rf"(?<!\w)(?<!\d\.){re.escape(text(self.old))}(?!\w)(?!\.\d)"
        return re.sub(pattern, lambda _: text(self.new), value)


@dataclass(frozen=True)
class Signer:
    """Someone whose signature is trusted. One signer is one voice.

    With ``sessions``, the key belongs to whatever runs the sessions, not to one
    agent, and it is believed about which session a claim came from. Each session
    is then a voice of its own. Several ``keys`` let one signer change keys
    without losing what the old one signed. ``about`` limits them to some places,
    as patterns such as ``"build*"``. Elsewhere they are a stranger.
    """

    keys: tuple[str, ...]    # public keys, 64 hex digits
    sessions: bool = False
    about: tuple[str, ...] = ("*",)

    def __post_init__(self) -> None:
        keys = (self.keys,) if isinstance(self.keys, str) else tuple(self.keys)
        if not keys or not all(isinstance(k, str) and re.fullmatch(r"[0-9a-f]{64}", k) for k in keys):
            raise ValueError("a signer needs public keys of 64 lowercase hex digits")
        if not isinstance(self.sessions, bool):
            raise ValueError(f"'sessions' must be true or false, got {self.sessions!r}")
        about = (self.about,) if isinstance(self.about, str) else tuple(self.about)
        if not about or not all(isinstance(p, str) and text(p) for p in about):
            raise ValueError("'about' needs at least one pattern, such as \"build*\"")
        object.__setattr__(self, "keys", tuple(sorted(set(keys))))
        object.__setattr__(self, "about", tuple(sorted({text(p) for p in about})))

    def covers(self, entity: str) -> bool:
        return any(fnmatchcase(text(entity), p) for p in self.about)


def one_pattern(said: str) -> re.Pattern[str]:
    """What a rules file means by a key: ``*`` is anything, and ``\\*`` is a star."""
    return re.compile("".join({"*": ".*", "\\*": re.escape("*")}.get(p) or re.escape(p)
                              for p in re.split(r"(\\?\*)", said)), re.S)


# Settings from a rules file, weakest first: a key or a pattern with *, and what it says.
Overrides = tuple[tuple[str, dict[str, Any]], ...]


@dataclass(frozen=True)
class Schema:
    attributes: dict[str, Attribute] = field(default_factory=dict)
    substitutions: tuple[Substitution, ...] = ()
    signers: dict[str, Signer] | None = None  # None is off, empty trusts nobody
    # What nautilus.yaml says, on top of the attributes. Only the store fills this in.
    overrides: Overrides = ()

    def __post_init__(self) -> None:
        folded: dict[str, Attribute] = {}
        for name, attribute in self.attributes.items():
            if text(name) in folded:
                raise ValueError(f"attribute {name!r} is declared twice")
            folded[text(name)] = attribute
        object.__setattr__(self, "attributes", folded)
        object.__setattr__(self, "substitutions", tuple(self.substitutions))
        owners: dict[str, tuple[str, Signer]] = {}
        for name, signer in (self.signers or {}).items():
            if not text(name) or name.endswith("]") or text(name).startswith("session "):
                raise ValueError(f"a signer can't be called {name!r}: it could pass for another voice")
            for key in signer.keys:
                if key in owners:
                    raise ValueError(f"{name!r} and {owners[key][0]!r} share a key, so they are one voice")
                owners[key] = name, signer
        if len({text(name) for name in self.signers or ()}) != len(self.signers or ()):
            raise ValueError("a signer is declared twice")
        object.__setattr__(self, "signers", None if self.signers is None else dict(self.signers))
        object.__setattr__(self, "_owners", owners)
        object.__setattr__(self, "_same", {})
        object.__setattr__(self, "overrides", tuple((p, dict(s)) for p, s in self.overrides))
        object.__setattr__(self, "_matching", [
            (one_pattern(p), s) for p, s in self.overrides])
        object.__setattr__(self, "_found", {})

    def saying(self, same: dict[tuple[str, str], str]) -> Schema:
        """This schema, with values that were found to mean the same treated as one."""
        out = replace(self)
        object.__setattr__(out, "_same", same)
        object.__setattr__(out, "_unjoined", self)
        return out

    def signer(self, claim: Claim) -> tuple[str, Signer]:
        """Whose trusted key signed it."""
        return self._owners[claim.signed_by]

    def voice(self, claim: Claim) -> tuple[str, bool]:
        """Who a claim counts as, and whether it gets a vote.

        The name in brackets is who vouches for a voice, or why nobody does.

        An unverified claim is kept apart from the person it names, or anyone
        could take back someone else's word by using their name.
        """
        if self.signers is None:
            return claim.voice, True
        if claim.signed_by not in self._owners:
            why = f"unknown key {claim.signed_by[:12]}" if claim.signed_by else "unsigned"
            return f"{claim.voice} [{why}]", False
        name, signer = self._owners[claim.signed_by]
        if not signer.covers(claim.entity):
            return f"{claim.voice} [{name}, not trusted about this]", False
        return (f"{claim.voice} [{name}]" if signer.sessions and claim.session else name), True

    def declared(self, key: str) -> bool:
        return text(key) in self.attributes or "holds" in self.overridden(key)

    def overridden(self, key: str) -> dict[str, Any]:
        """What a rules file says about this key."""
        out: dict[str, Any] = {}
        for pattern, settings in self._matching:
            if pattern.fullmatch(text(key)):
                out.update(settings)
        return out

    def attribute(self, key: str) -> Attribute:
        if not self.overrides:
            return self.attributes.get(text(key), Attribute())
        if key not in self._found:
            self._found[key] = replace(self.attributes.get(text(key), Attribute()), **self.overridden(key))
        return self._found[key]

    def plain(self, key: str, value: str) -> str:
        """Normalized, before substitutions."""
        return NORMALIZERS[self.attribute(key).normalize](value)

    def canonical(self, key: str, value: str) -> str:
        """Normalized, with every declared swap applied in declared order.

        Being a function of the value alone, "same canonical form" is a true
        equivalence, so arrival order cannot change what counts as the same.
        """
        out = self.plain(key, value)
        for sub in self.substitutions:
            if sub.key is None or text(sub.key) == text(key):
                out = sub.apply(out)
        return self._same.get((text(key), out), out)

    def reworded(self, key: str, value: str) -> bool:
        """Is this another way of putting a value that is better known in other words?"""
        return bool(self._same) and self._unjoined.canonical(key, value) != self.canonical(key, value)

    def to_dict(self) -> dict[str, Any]:
        return {
            "attributes": {
                name: {"holds": a.holds, "normalize": a.normalize, "quorum": a.quorum,
                       "fresh_for": a.fresh_for, "framings": a.framings,
                       "resistance": a.resistance, "bare_denial": a.bare_denial, "kind": a.kind}
                for name, a in sorted(self.attributes.items())
            },
            "substitutions": [
                {"old": s.old, "new": s.new, "key": s.key} for s in self.substitutions
            ],
            "signers": None if self.signers is None else {
                name: {"keys": list(s.keys), "sessions": s.sessions, "about": list(s.about)} for name, s in sorted(self.signers.items())},
            **({"overrides": [[p, s] for p, s in self.overrides]} if self.overrides else {}),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Schema:
        return cls(
            attributes={k: Attribute(**v) for k, v in d.get("attributes", {}).items()},
            substitutions=tuple(Substitution(**s) for s in d.get("substitutions", [])),
            signers=None if d.get("signers") is None else {
                name: Signer(**v) for name, v in d["signers"].items()},
            overrides=tuple((p, s) for p, s in d.get("overrides", ())),
        )
