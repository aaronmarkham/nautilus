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
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, ContextManager

from spiritwriter.fabric import TraceEmitter, emitter, latest_trace_ref, parse_trace_ref, verify_trace_chain
from spiritwriter.fabric.emitter import TraceChainError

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
        # Spiritwriter locks the file itself where the system lets it. On Windows
        # it can't, so we hold the store's lock and carry the chain on by hand.
        shared = emitter.fcntl is not None
        try:
            with nullcontext() if shared else self._lock():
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

    def intact(self) -> bool:
        """Has nothing been edited, dropped or put in since it was written?

        Cutting whole events off the end can't be seen from the file alone. Keep
        the latest ref somewhere else if that matters.
        """
        if not self.path.exists():
            return True
        try:
            return self.path.read_bytes()[-1:] in (b"", b"\n") and verify_trace_chain(self.events())
        except ValueError:
            return False


def changes(before: Timeline | None, after: Timeline) -> list[dict[str, Any]]:
    """What is different, fact by fact. A plain restatement is no change."""
    def named(kind: str, f: Any, **more: Any) -> dict[str, Any]:
        return {"what": kind, "key": f.key, "value": f.value, **({"given": dict(f.given)} if f.given else {}), **more}

    was = {(f.fact_id, f.start): f for f in before.facts} if before else {}
    out = []
    for f in after.facts:
        old = was.pop((f.fact_id, f.start), None)
        if old is None:
            out.append(named("opened", f, at=f.start))
        elif old.end is not None and f.end is None:
            out.append(named("reopened", f))
        if f.end is not None and (old is None or old.end != f.end):
            out.append(named("sealed", f, at=f.end, why=f.closed_by, who=list(f.closed_by_whom),
                             **({"replaced_by": f.replaced_by} if f.replaced_by else {})))
        elif f.end is None and f.contested != bool(old and old.end is None and old.contested):
            out.append(named("disputed" if f.contested else "settled", f))
    known = set(before.struck) if before else set()
    struck = [s for s in after.struck if s not in known]
    out += [named("struck", s, who=list(s.struck_by)) for s in struck]
    gone = {(s.key, s.value, s.given) for s in struck}
    # A late claim can redraw the past, so that something began or ended elsewhere.
    out += [named("redrawn", f, at=f.start) for f in was.values() if (f.key, f.value, f.given) not in gone]
    return out
