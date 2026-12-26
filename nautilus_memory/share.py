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
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from spiritwriter.fabric.network import IntegrityError, ShardLocation, ShardManifest
from spiritwriter.fabric.shard import MemoryShard

from nautilus_memory.claims import Claim

SCOPE = "nautilus:claims"
_HASH = re.compile(r"[0-9a-f]{64}")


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
    refused: tuple[str, ...]        # there, but not what it says it is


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
        if path.exists():
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(raw)
        os.replace(tmp, path)   # so nobody reads half a file

    def publish(self, shard: MemoryShard) -> ShardLocation:
        self._write(self._path("shards", shard.shard_id), shard.to_json())
        return ShardLocation(shard.shard_id)

    def resolve(self, shard_id: str) -> MemoryShard | None:
        path = self._path("shards", shard_id)
        if not path.exists():
            return None
        try:
            shard = MemoryShard.from_json(path.read_text("utf-8"))
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise IntegrityError(f"shard {shard_id} is damaged: {e}") from e
        if shard.shard_id != shard_id:
            raise IntegrityError(f"shard {shard_id} holds something else")
        return shard

    def publish_manifest(self, manifest: ShardManifest) -> str:
        self._write(self._path("manifests", manifest.manifest_id), manifest.to_json())
        return manifest.manifest_id

    def resolve_manifest(self, cid: str) -> ShardManifest | None:
        path = self._path("manifests", cid)
        if not path.exists():
            return None
        try:
            manifest = ShardManifest.from_json(path.read_text("utf-8"))
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise IntegrityError(f"manifest {cid} is damaged: {e}") from e
        if manifest.manifest_id != cid:
            raise IntegrityError(f"manifest {cid} holds something else")
        return manifest

    def manifests(self) -> list[str]:
        """Every list anyone has put here."""
        names = (p.parent.name + p.stem for p in (self.root / "manifests").glob("??/*.json"))
        return sorted(n for n in names if _HASH.fullmatch(n))


def collect(carrier: Carrier, ref: str, have: set[str], only: set[str] | None = None):
    """Fetch the claims a manifest lists, checking each one. Records nothing."""
    from nautilus_memory.schema import text

    manifest = carrier.resolve_manifest(ref)
    if manifest is None:
        raise LookupError(f"there is no list of claims at {ref!r}")
    if manifest.scope != SCOPE:
        raise ValueError(f"{ref!r} lists {manifest.scope}, not claims")
    new, missing, refused = [], [], []
    for wanted in sorted({e.shard_id for e in manifest.entries} - have):
        try:
            shard = carrier.resolve(wanted)
            if shard is None:
                missing.append(wanted)
                continue
            claim = Claim.from_shard(shard)
            if shard.shard_id != wanted:
                raise ValueError("not the shard that was asked for")
            if claim.observed_at is None:
                raise ValueError("a claim has to say when it was observed")
        except (IntegrityError, ValueError, KeyError, TypeError, IndexError):
            refused.append(wanted)
            continue
        if only is None or text(claim.entity) in only:
            new.append(claim)
    return manifest, new, missing, refused
