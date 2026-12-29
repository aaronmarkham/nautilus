#!/usr/bin/env python3
"""Feed the Everest and S3 stories into a store, a claim at a time, so there is something to watch.

    python examples/live/play.py /tmp/demo          # in one terminal
    nautilus-live /tmp/demo                         # in another

Everest comes first, then the S3 link.
"""

from __future__ import annotations

import argparse
import runpy
import time
from pathlib import Path

from nautilus_memory import Attribute, Nautilus, Schema

EXAMPLES = Path(__file__).resolve().parents[1]


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("store", type=Path, help="a folder that isn't a store yet")
    p.add_argument("--wait", type=float, default=2.5, help="seconds between steps")
    a = p.parse_args()
    if (a.store / "nautilus-schema.json").exists():
        p.error(f"{a.store} already holds a store")
    everest = runpy.run_path(str(EXAMPLES / "everest" / "build.py"))
    journeys = runpy.run_path(str(EXAMPLES / "journeys" / "build.py"))
    shell = Nautilus(a.store, Schema({
        **everest["schema"](True).attributes, journeys["LASTS"]: Attribute("one", fresh_for="evergreen")}))
    mountain = [("Everest", step[-1]) for step in everest["STEPS"]]
    link = [("S3 link", step[-1]) for step in journeys["LINK"]]
    for entity, claims in mountain + link:
        if entity == "S3 link" and not shell.claims(entity):
            shell.recall("Everest", by="reporter")      # the first story is over
            time.sleep(a.wait)
        for claim in claims:
            shell.observe(claim)
            time.sleep(a.wait / max(2, len(claims)))
        time.sleep(a.wait / 2)
    shell.recall("S3 link", by="developer")


if __name__ == "__main__":
    main()
