"""Passing claims between stores.

A place is the set of claims about it, and layers are worked out from that set.
So sharing is only a matter of swapping claims: two stores with the same schema
and the same claims have the same layers, down to the address, in whatever order
they arrived. Layers are never sent, and never taken from anyone.

Anything that speaks spiritwriter's ``NetworkResolver`` can carry them, such as
its S3 and IPFS backends. ``Folder`` needs nothing but a directory both sides can
reach.
"""

from __future__ import annotations

import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from spiritwriter.fabric.network import IntegrityError, NetworkTimeout, NetworkUnavailable, ShardLocation, ShardManifest
from spiritwriter.fabric.shard import MemoryShard

from nautilus_memory.claims import Claim

SCOPE = "nautilus:claims"
_HASH = re.compile(r"[0-9a-f]{64}")
# What reading something damaged can raise. Deep nesting gives a RecursionError, and
# a date at the end of time an ArithmeticError.
BROKEN = (IntegrityError, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError, ArithmeticError)


class Carrier(Protocol):
    """The part of spiritwriter's ``NetworkResolver`` that is needed here."""

    def publish(self, shard: MemoryShard) -> ShardLocation: ...
    def resolve(self, shard_id: str) -> MemoryShard | None: ...
    def publish_manifest(self, manifest: ShardManifest) -> str: ...
    def resolve_manifest(self, cid: str) -> ShardManifest | None: ...


@dataclass(frozen=True)
class Fetched:
    """What came of :meth:`Nautilus.fetch`."""

    new: tuple[Claim, ...]
    unverified: tuple[Claim, ...]   # of those, recorded without a vote
    missing: tuple[str, ...]        # listed, but not there. Fetch again later
    refused: tuple[str, ...]        # there, but damaged, not a claim, or impossible to use


class Folder:
    """A directory that several stores share: a network drive, a synced folder, a repo.

    Everything is in the clear, so share what everyone with access may read.
    """

    def __init__(self, root: str | Path):
        self.root = Path(root)

    def _path(self, sort: str, name: str) -> Path:
        if not _HASH.fullmatch(name):
            raise ValueError(f"not an address: {name!r}")
        return self.root / sort / name[:2] / f"{name[2:]}.json"

    def _write(self, path: Path, raw: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            # Not tempfile, which makes files that only their owner can read.
            with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666), "w", encoding="utf-8") as f:
                f.write(raw)
            os.replace(tmp, path)   # so nobody reads half a file
        finally:
            tmp.unlink(missing_ok=True)

    def _present(self, read, name: str) -> bool:
        """Is it here and sound? A damaged one gets replaced."""
        try:
            return read(name) is not None
        except IntegrityError:
            return False

    def publish(self, shard: MemoryShard) -> ShardLocation:
        if not self._present(self.resolve, shard.shard_id):
            self._write(self._path("shards", shard.shard_id), shard.to_json())
        return ShardLocation(shard.shard_id)

    def resolve(self, shard_id: str) -> MemoryShard | None:
        path = self._path("shards", shard_id)
        if not path.exists():
            return None
        try:
            shard = MemoryShard.from_json(path.read_text("utf-8"))
        except BROKEN as e:
            raise IntegrityError(f"shard {shard_id} is damaged: {e}") from e
        if shard.shard_id != shard_id:
            raise IntegrityError(f"shard {shard_id} holds something else")
        return shard

    def publish_manifest(self, manifest: ShardManifest) -> str:
        if not self._present(self.resolve_manifest, manifest.manifest_id):
            self._write(self._path("manifests", manifest.manifest_id), manifest.to_json())
        return manifest.manifest_id

    def resolve_manifest(self, cid: str) -> ShardManifest | None:
        """The list at this address, or None if there isn't one."""
        path = self._path("manifests", cid)
        if not path.exists():
            return None
        try:
            manifest = ShardManifest.from_json(path.read_text("utf-8"))
        except BROKEN as e:
            raise IntegrityError(f"manifest {cid} is damaged: {e}") from e
        if manifest.manifest_id != cid:
            raise IntegrityError(f"manifest {cid} holds something else")
        return manifest

    def manifests(self) -> list[str]:
        """Every list anyone has put here. No folder is an error, not an empty answer."""
        if not self.root.is_dir():
            raise LookupError(f"there is no folder at {str(self.root)!r}")
        names = (p.parent.name + p.stem for p in (self.root / "manifests").glob("??/*.json"))
        return sorted(n for n in names if _HASH.fullmatch(n))


def _by_cid(carrier, cid: str) -> MemoryShard | None:
    """IPFS finds by address only what this machine published. The list has the rest."""
    try:
        raw = carrier.resolve_by_cid(cid)
    except (AttributeError, NetworkUnavailable, NetworkTimeout):
        return None
    return MemoryShard.from_json(raw.decode("utf-8"))


def collect(carrier: Carrier, ref: str, have: set[str], only: set[str] | None = None):
    """Fetch the claims a manifest lists, checking each one. Records nothing."""
    from nautilus_memory.schema import text

    manifest = carrier.resolve_manifest(ref)
    if manifest is None:
        raise LookupError(f"there is no list of claims at {ref!r}")
    if manifest.scope != SCOPE:
        raise ValueError(f"{ref!r} lists {manifest.scope!r}, not claims")
    if not all(isinstance(e.shard_id, str) for e in manifest.entries):
        raise ValueError(f"the list at {ref!r} is damaged")
    where = {e.shard_id: e.cid for e in manifest.entries}
    new, missing, refused = [], [], []
    for wanted in sorted(where.keys() - have):
        try:
            shard = carrier.resolve(wanted)
            if shard is None and where[wanted]:
                shard = _by_cid(carrier, where[wanted])
            if shard is None:
                missing.append(wanted)
                continue
            claim = Claim.from_shard(shard)
            if shard.shard_id != wanted:
                raise ValueError("not the shard that was asked for")
            if claim.observed_at is None:
                raise ValueError("a claim has to say when it was observed")
        except BROKEN:
            refused.append(wanted)
            continue
        if only is None or text(claim.entity) in only:
            new.append(claim)
    return manifest, new, missing, refused
