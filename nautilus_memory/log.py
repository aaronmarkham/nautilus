"""What the store decided, when and why, as a tamper-evident log.

The claims say what people said. This says what became of it: each time
something was sealed, struck, disputed or settled, which claims did it, who was
shown what, and whether it helped. It is a spiritwriter trace, so its tools can
read, follow and verify it.

The layers never depend on the log. If it can't be written, a warning is all
that happens.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, ContextManager

try:
    import fcntl
except ImportError:     # Windows
    fcntl = None  # type: ignore[assignment]

from spiritwriter.fabric import TraceEmitter, latest_trace_ref, parse_trace_ref, verify_trace_chain
from spiritwriter.fabric.emitter import TraceChainError

from nautilus_memory.claims import Claim, text
from nautilus_memory.reconcile import Fact, Timeline

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Recall:
    """What someone was shown. Pass it, or its ``ref``, to ``Nautilus.outcome``."""

    text: str
    ref: str | None     # None if the log could not be written
    facts: tuple[Fact, ...]


class Log:
    """An append-only file that several processes can share."""

    def __init__(self, path: Path, lock: Callable[[], ContextManager[Any]] = nullcontext):
        self.path = path
        self._lock = lock

    def add(self, kind: str, by: str = "nautilus-memory", **fields: Any) -> str | None:
        """Append one event and return a ref to it."""
        # Spiritwriter locks the file itself where the system has flock. On Windows
        # only some versions can, so we hold the store's lock and carry the chain on by hand.
        shared = fcntl is not None
        try:
            with nullcontext() if shared else self._lock():
                torn = self._mend()
                if torn:
                    logger.warning("the last line of %s was cut short, so it was moved to %s", self.path, torn)
                    self.add("log_mended", moved_to=torn.name)
                last = latest_trace_ref(str(self.path))
                if last is None:
                    said = json.dumps([kind, fields], sort_keys=True, default=str)
                    run = "nautilus-" + hashlib.sha256(said.encode()).hexdigest()[:16]
                else:
                    run = parse_trace_ref(last).run_id
                out = TraceEmitter(run, by, str(self.path), concurrent=shared)
                if not shared and last is not None:
                    out.prev_hash = parse_trace_ref(last).event_hash
                out.emit(kind, **{k: v for k, v in fields.items() if v is not None})
                return out.current_trace_ref()
        except (TraceChainError, OSError) as e:
            logger.warning("could not write to %s: %s", self.path, e)
            return None

    def _mend(self) -> Path | None:
        """Move a last line that was never finished out of the way, so the log can go on.

        Whoever was writing it has died: a live writer holds the lock.
        """
        if not self.path.exists():
            return None
        with open(self.path, "r+b") as f:
            if fcntl is not None:
                fcntl.flock(f.fileno(), fcntl.LOCK_EX)  # let go of on closing
            if f.seek(0, os.SEEK_END) == 0:
                return None
            f.seek(-1, os.SEEK_END)
            if f.read(1) == b"\n":
                return None
            f.seek(0)
            raw = f.read()
            keep = raw.rfind(b"\n") + 1
            aside = self.path.with_suffix(".torn")
            mode = os.fstat(f.fileno()).st_mode & 0o777   # as private as the log itself
            with os.fdopen(os.open(aside, os.O_WRONLY | os.O_CREAT | os.O_APPEND, mode), "ab") as g:
                g.write(raw[keep:] + b"\n")
            f.truncate(keep)
            return aside

    def events(self) -> list[dict[str, Any]]:
        """Everything logged, oldest first. A line still being written is left out."""
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_bytes().split(b"\n")[:-1] if line.strip()]

    def find(self, ref: str) -> dict[str, Any]:
        wanted = parse_trace_ref(ref)
        for event in self.events():
            if event["hash"] == wanted.event_hash and event["run_id"] == wanted.run_id:
                return event
        raise ValueError(f"nothing in this store's log matches {ref!r}")

    def intact(self, since: str | None = None) -> bool:
        """Does every event still follow from the one before?

        That catches damage and careless edits. It can't catch someone who works
        out the hashes again, or who deletes the end or the whole file, as the
        hashes have no key. To catch those, keep a ref from this log somewhere
        else and pass it as ``since``: everything up to it must still be there.
        """
        if not self.path.exists():
            return since is None
        try:
            if since is not None:
                self.find(since)
            return self.path.read_bytes()[-1:] in (b"", b"\n") and verify_trace_chain(self.events())
        except ValueError:
            return False


def _canonical(value: str, canonical: Any) -> dict[str, str]:
    """What a value counts as, if that can't be told by looking at it."""
    return {"canonical": str(canonical)} if text(str(canonical)) != text(value) else {}


def said(c: Claim, verdict: Any = None, canonical: Any = None) -> dict[str, Any]:
    """One claim as the log tells it. Many change nothing, and then this is all it says of them."""
    also = {k: v for k, v in (("given", dict(c.given)), ("same_as", c.same_as), ("ended", c.ended), ("never", c.never),
                              ("source", c.source)) if v}
    also |= _canonical(c.value, c.value if canonical is None else canonical)
    return {"claim": c.id, "key": c.key, "value": c.value, **also, "at": c.at, "who": c.observer,
            **({"verdict": verdict.value} if verdict is not None else {})}


def changes(before: Timeline | None, after: Timeline) -> list[dict[str, Any]]:
    """What is different, fact by fact. A plain restatement is no change."""
    def named(kind: str, f: Any, **more: Any) -> dict[str, Any]:
        return {"what": kind, "key": f.key, "value": f.value, **_canonical(f.value, getattr(f, "canonical", f.value)), **({"given": dict(f.given)} if f.given else {}), **more}

    was = {(f.fact_id, f.start): f for f in before.facts} if before else {}
    out = []
    for f in after.facts:
        old = was.pop((f.fact_id, f.start), None)
        if old is not None and old.value != f.value:    # the same thing, which goes by another of its wordings now
            out.append(named("respelled", f, since=f.start, was=old.value))
        if old is None:
            out.append(named("opened", f, at=f.start))
        elif old.end is not None and f.end is None:
            out.append(named("reopened", f, since=f.start))
        if f.end is not None and (old is None or old.end != f.end):
            out.append(named("sealed", f, since=f.start, at=f.end, why=f.closed_by, who=list(f.closed_by_whom),
                             **({"replaced_by": f.replaced_by} if f.replaced_by else {})))
        elif f.end is None and f.contested != bool(old and old.end is None and old.contested):
            out.append(named("disputed" if f.contested else "settled", f, since=f.start))
    # Claims about its rivals can still move when a struck fact would have ended. That is not news.
    def strike(s: Any) -> tuple[Any, ...]:
        return s.key, s.value, s.given, s.struck_by, s.struck_at

    known = {strike(s) for s in before.struck} if before else set()
    struck = [s for s in after.struck if strike(s) not in known]
    gone = {(s.key, s.value, s.given) for s in struck}
    for s in struck:    # "took" is which spells of it left the record, as it may have been true at other times
        took = sorted(f.start for f in was.values() if (f.key, f.value, f.given) == (s.key, s.value, s.given))
        out.append(named("struck", s, who=list(s.struck_by), took=took))
    # A late claim can redraw the past, so that something began or ended elsewhere.
    out += [named("redrawn", f, at=f.start) for f in was.values() if (f.key, f.value, f.given) not in gone]
    return out
