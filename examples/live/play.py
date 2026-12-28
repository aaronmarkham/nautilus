#!/usr/bin/env python3
"""Feed the Everest and S3 stories into a store, a claim at a time, so there is something to watch.

    python examples/live/play.py /tmp/demo          # in one terminal
    nautilus-live /tmp/demo                         # in another

The two stories are told at once, as if different agents were at work.
"""

from __future__ import annotations

import argparse
import runpy
import time
from itertools import zip_longest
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
    for pair in zip_longest(mountain, link):
        for entity, claims in filter(None, pair):
            for claim in claims:
                shell.observe(claim)
                time.sleep(a.wait / max(2, len(claims)))
            time.sleep(a.wait / 2)
    for entity, year in (("Everest", "1990"), ("Everest", "1900")):
        print(shell.as_of(entity, year).text())
    shell.recall("Everest", by="reporter")


if __name__ == "__main__":
    main()
