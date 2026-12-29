"""``nautilus.yaml``: a plain file beside a store that says how its facts are judged.

    everything:
      quorum: 2                # two sources before a fact is replaced
    keys:
      "maximum message size":
        holds: one             # one right value at a time
      "*timeout*":             # any key with "timeout" in it
        fresh_for: 30 days

Only what the file says changes. Everything else stays as the schema has it, whoever
set it, and taking a line out brings that back. Where both say something, the file wins.
Settings for a key win over a pattern, a later pattern over an earlier one, and all of
them over ``everything``.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Iterable

import yaml

from nautilus_memory.schema import NORMALIZERS, Attribute, Overrides, Schema, text

FILE = "nautilus.yaml"
MOST = 1_000_000    # bytes

# In the order they are explained. What each takes is checked by Attribute.
SETTINGS = {
    "holds": "one: a new value replaces the old one. many: they can all be true at once",
    "quorum": "how many sources have to agree before a fact is replaced, ended or struck out",
    "resistance": "a well-backed fact takes more: the share of its fresh backers a challenge has to beat, 0 to 1",
    "fresh_for": "how long a sighting counts as support, such as 90 days, or evergreen",
    "bare_denial": "what a denial with no source counts for, 0 to 1",
    "normalize": f"what counts as the same value: {', '.join(NORMALIZERS)}",
    "framings": "how many framings it has to hold in to be core",
    "kind": "what an agent is told these are: fact, decision, convention, instruction or preference",
}


class _Loader(yaml.SafeLoader):
    """The safe loader, except that saying something twice is a mistake and not a way to change it."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        seen = set()
        for k, _ in node.value:
            if isinstance(k, yaml.ScalarNode):
                if k.value in seen:
                    raise yaml.constructor.ConstructorError(None, None, f"{k.value!r} is there twice", k.start_mark)
                seen.add(k.value)
        return super().construct_mapping(node, deep)


def load(path: Path) -> Overrides:
    """Read a rules file. A mistake anywhere in it is a ValueError of one line, and none of it counts."""
    try:
        with open(path, "rb") as f:
            raw = f.read(MOST + 1)
    except OSError as e:
        raise ValueError(f"{path} can't be read: {e.strerror or e}") from e
    if len(raw) > MOST:
        raise ValueError(f"{path} is too big to be a rules file")
    try:
        found = yaml.load(raw.decode("utf-8-sig"), _Loader)  # noqa: S506 - a SafeLoader
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f", line {mark.line + 1}" if mark else ""
        raise ValueError(f"{path.name}{where}: {getattr(e, 'problem', None) or 'this is not YAML'}") from e
    except (UnicodeDecodeError, RecursionError, ValueError) as e:
        raise ValueError(f"{path.name}: this is not YAML in UTF-8") from e
    try:
        return _parse(found)
    except ValueError as e:
        raise ValueError(f"{path.name}: {e}") from None


def _mapping(found: Any, what: str) -> dict[Any, Any]:
    if found is None:       # a heading with everything under it commented out
        return {}
    if not isinstance(found, dict):
        raise ValueError(f"{what} should have settings under it, not {found!r:.60}")
    return found


def _parse(found: Any) -> Overrides:
    top = _mapping(found, "the file")
    for name in top:
        if name not in ("everything", "keys"):
            raise ValueError(f"unknown section {name!r}; use 'everything' and 'keys'")
    out: list[tuple[str, dict[str, Any]]] = []
    if everything := _settings(top.get("everything"), "everything"):
        out.append(("*", everything))
    seen = set()
    patterns, exact = [], []
    for key, settings in _mapping(top.get("keys"), "'keys'").items():
        if not isinstance(key, str) or not text(key):
            raise ValueError(f"the key {key!r} should be text; put it in quotes")
        if text(key) in seen:
            raise ValueError(f"the key {key!r} is there twice")
        seen.add(text(key))
        if got := _settings(settings, repr(key)):
            (patterns if "*" in key else exact).append((text(key), got))
    return tuple(out + patterns + exact)


def _settings(found: Any, what: str) -> dict[str, Any]:
    out = {}
    for name, value in _mapping(found, what).items():
        if name not in SETTINGS:
            raise ValueError(f"{what}: unknown setting {name!r}; use {', '.join(SETTINGS)}")
        if name == "fresh_for" and isinstance(value, str) and (days := re.fullmatch(r"\s*(\d{1,6})\s*days?\s*", value)):
            value = int(days[1])
        try:
            Attribute(**{name: value})
        except (ValueError, TypeError) as e:
            raise ValueError(f"{what}: {e if isinstance(e, ValueError) else f'{name} can not be {value!r:.60}'}") from None
        out[name] = value
    return out


def show(schema: Schema, keys: Iterable[str]) -> str:
    """What is in force for these keys, with a mark on what the file decided."""
    lines = []
    for key in keys:
        a, ours = schema.attribute(key), schema.overridden(key)
        said = [f"{name} {value}{'*' if name in ours else ''}" for name in SETTINGS
                if (value := getattr(a, name)) != getattr(Attribute(), name) or name in ours or name in ("holds", "quorum")]
        lines.append(f"{key}: {', '.join(said)}")
    return "\n".join(lines)


def starter(schema: Schema, keys: Iterable[str]) -> str:
    """A file that changes nothing yet: what is in force now, commented out and explained."""
    plain = Attribute()
    out = ["# How facts are judged in this store. Take the # off a line to change it, and save.",
           "# It applies the next time the store is opened. Taking a line out undoes it.", "#", "# The settings:"]
    out += [f"#   {name + ':':<12} {what}" for name, what in SETTINGS.items()]
    out += ["", "everything:         # every key, unless it has something of its own below",
            f"  # quorum: {plain.quorum}", f"  # resistance: {plain.resistance}", f"  # fresh_for: {plain.fresh_for} days",
            "", "keys:", '  # "*timeout*":     # a pattern: every key with "timeout" in it', "  #   quorum: 1"]
    for key in keys:
        a = schema.attribute(key)
        out += ["", f"  # {json.dumps(key, ensure_ascii=False)}:", f"  #   holds: {a.holds}", f"  #   quorum: {a.quorum}",
                f"  #   fresh_for: {a.fresh_for}{'' if isinstance(a.fresh_for, str) else ' days'}"]
    return "\n".join(out) + "\n"


def install(source: Path, root: Path) -> Path | None:
    """Copy a rules file to a store, once it is known to be good. A different one there is kept as ``.old``."""
    load(source)
    new, target, kept = source.read_bytes(), root / FILE, None
    root.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if target.read_bytes() == new:
            return None
        kept = target.with_name(FILE + ".old")
        os.replace(target, kept)
    tmp = target.with_name(FILE + ".tmp")
    tmp.write_bytes(new)
    os.replace(tmp, target)
    return kept
