"""A bucket seen from several places.

    python examples/security/run.py

Two settings on a storage bucket each look tolerable. Together they let a
stranger's file reach every visitor. No single look says so in general: it only
shows up by supposing different things and comparing what follows.

The looks come from a small access checker below, so they can be checked by
hand. It is a toy, far simpler than a real cloud policy engine. In practice each
look could be a model reasoning from one supposition, a scanner, or a test.
"""

from __future__ import annotations

import tempfile
from fnmatch import fnmatch
from itertools import product

from nautilus_memory import Attribute, Look, Nautilus, Schema, survey

BUCKET = "uploads bucket"

SCHEMA = Schema({
    # The checker is the only source, so it has to be able to change the record.
    key: Attribute("one", quorum=1) for key in
    ("plain http", "public read", "upload", "stranger can change the public site", "access log")
})


def policy(upload_to: str) -> list[dict]:
    return [
        {"who": "anyone", "may": "read", "path": "public/*"},
        {"who": "upload key", "may": "write", "path": upload_to},
    ]


def allowed(rules: list[dict], caller: str, action: str, path: str, https: bool, blocked: bool) -> bool:
    """Blocking public access switches off every rule granted to anyone."""
    return https and any(
        rule["may"] == action and fnmatch(path, rule["path"])
        and (rule["who"] == caller or (rule["who"] == "anyone" and not blocked))
        for rule in rules)


def look_from_outside(rules: list[dict], blocked: str, caller: str) -> Look:
    def can(action: str, path: str, https: bool = True) -> bool:
        return allowed(rules, caller, action, path, https, blocked == "on")

    def visitor_reads() -> bool:
        return allowed(rules, "nobody", "read", "public/index.html", True, blocked == "on")

    say = lambda yes: "allowed" if yes else "refused"
    return Look(
        given={"public access block": blocked, "caller holds": caller},
        saw=[
            ("plain http", say(can("read", "public/index.html", https=False))),
            ("public read", say(visitor_reads())),
            ("upload", say(can("write", "public/index.html") or can("write", "incoming/a.txt"))),
            ("stranger can change the public site",
             "yes" if can("write", "public/index.html") and visitor_reads() else "no"),
        ],
    )   # the access log is not in view from out here, so nothing is said about it


def look_from_the_console(blocked: str) -> Look:
    return Look(given={"public access block": blocked}, saw=[("access log", "on")])


def examine(rules: list[dict]):
    looks = [look_from_outside(rules, b, c)
             for b, c in product(("on", "off"), ("nothing", "upload key"))]
    return survey(looks + [look_from_the_console(b) for b in ("on", "off")], SCHEMA)


def main() -> None:
    with tempfile.TemporaryDirectory() as root:
        shell = Nautilus(root, SCHEMA)

        before = examine(policy("*"))
        print("January. The upload key can write anywhere.\n")
        print(before.text())
        shell.observe(before.claims(BUCKET, "2026-01-10", "policy check"))

        after = examine(policy("incoming/*"))
        shell.observe(after.claims(BUCKET, "2026-03-02", "policy check",
                                   known=shell.surface(BUCKET).facts))
        print("\nMarch. The key is limited to incoming/. What changed:\n")
        for fact in next(x for x in shell.dig(BUCKET, 1) if x.depth == 1).facts:
            print(f"  sank: {fact.key} is {fact.value}, when "
                  + " and ".join(f"{k} is {v}" for k, v in fact.given))

        worst = {"public access block": "off", "caller holds": "upload key"}
        print("\nSuppose public access is open and the key has leaked.\n")
        for when in ("2026-02-01", "2026-04-01"):
            print(shell.as_of(BUCKET, when, given=worst).text())


if __name__ == "__main__":
    main()
