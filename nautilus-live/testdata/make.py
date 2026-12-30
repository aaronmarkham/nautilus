#!/usr/bin/env python3
"""Make a log for the viewer's tests, and what the library itself says it adds up to.

    python nautilus-live/testdata/make.py [folder] [how many random histories] [seed]
"""

from __future__ import annotations

import json
import random
import runpy
import sys
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import Any

from nautilus_memory import Attribute, Claim, Nautilus, Schema
from nautilus_memory.reconcile import reconcile
from nautilus_memory.share import Folder

HERE = Path(__file__).resolve().parent
NOW = "2026-01-01"    # the same log each time, but for its hashes and the time
EVEREST = HERE.parents[1] / "examples" / "everest" / "build.py"


def expected(shell: Nautilus, place: str) -> dict[str, Any]:
    line = reconcile(shell.claims(place), shell.schema)
    facts = [[f.key, f.value, ", ".join(f"{k}: {v}" for k, v in sorted(f.given)), f.start, f.end or "",
              f.end is None and f.contested] for f in line.facts]
    return {"facts": sorted(facts), "chambers": len({f.end for f in line.facts if f.end})}


def make(folder: Path, histories: int = 24, seed: int = 7) -> dict[str, Any]:
    """Write the log into ``folder`` and return what every place should look like at the end of it."""
    everest = runpy.run_path(str(EVEREST))
    with tempfile.TemporaryDirectory() as tmp:
        shell = Nautilus(tmp, Schema({**everest["schema"](True).attributes, "use": Attribute("one", quorum=1),
                                      "owner": Attribute("one"), "has": Attribute("many", quorum=1)}))
        for step in everest["STEPS"]:
            for claim in step[-1]:
                shell.observe(claim)
        # Awkward characters, as these have to hash the same in both languages.
        shell.observe([Claim('Zürich "Süd" \\ 山', "use", "tab\there, <b> & ‘é’ 🐚\u2028", "1900", "Åsa", observed_at=NOW)])
        rng = random.Random(seed)
        for n in range(histories):
            for _ in range(rng.randint(4, 14)):
                key = rng.choice(["use", "use", "owner", "has"])
                how = rng.random()
                shell.observe(Claim(f"place {n}", key, rng.choice("abc"), str(rng.randint(1900, 1912)), rng.choice(["ann", "bob", "cat"]),
                                    given={"season": "winter"} if rng.random() < .15 else {},
                                    never=how < .12, ended=.12 <= how < .25, observed_at=NOW))
        # The same values in other words, while what counts as the same changes.
        for normalize in ("wording", "number", "text", "number"):
            for n in range(histories // 4):
                for _ in range(3):
                    shell.observe(Claim(f"wording {n}", rng.choice(["size", "sizes"]), rng.choice(["8,848", "8848", "the zone", "zone", "x"]),
                                        str(rng.randint(1900, 1906)), rng.choice(["ann", "bob", "cat"]), observed_at=NOW))
            shell.migrate(lambda now, to=normalize: replace(now, attributes={
                **now.attributes, "size": Attribute("one", quorum=1, normalize=to), "sizes": Attribute("many", quorum=1, normalize=to)}))
        # Another store's claims, some of them held back.
        other, shared = Nautilus(Path(tmp) / "other"), Folder(Path(tmp) / "shared")
        other.observe([Claim("place 2", "has", "mill", "1900", "dan", observed_at=NOW)])
        shell.fetch(shared, other.share(shared), unsigned=True)
        shell.recall("place 1", by="reader")
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "nautilus-log.jsonl").write_bytes((Path(tmp) / "nautilus-log.jsonl").read_bytes())
        return {place: expected(shell, place) for place in ["Everest", 'Zürich "Süd" \\ 山'] + [f"place {n}" for n in range(histories)]
                + [f"wording {n}" for n in range(histories // 4)]}


def demo(path: Path) -> None:
    """The story that ``nautilus-live --demo`` plays."""
    with tempfile.TemporaryDirectory() as tmp:
        argv, sys.argv = sys.argv, ["play.py", str(Path(tmp) / "demo"), "--wait", "0"]
        try:
            runpy.run_path(str(EVEREST.parents[1] / "live" / "play.py"), run_name="__main__")
        finally:
            sys.argv = argv
        path.write_bytes((Path(tmp) / "demo" / "nautilus-log.jsonl").read_bytes())


if __name__ == "__main__":
    where = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE
    out = make(where, *map(int, sys.argv[2:4]))
    (where / "expected.json").write_text(json.dumps(out, ensure_ascii=False, indent=0) + "\n", encoding="utf-8")
    if where == HERE:
        demo(HERE.parent / "demo.jsonl")
