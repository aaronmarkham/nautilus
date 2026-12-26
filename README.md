# nautilus-memory

Layered memory for agents. What is still true stays on the surface, however old
it is. What was replaced sinks. Digging down to it costs effort, and the cost
tracks how much has really changed, not how much was written.

A nautilus builds a new chamber as it grows and seals the old ones behind it.
They are still there, just behind a wall.

Built on [spiritwriter](https://pypi.org/project/spiritwriter/). No LLM, no
embeddings and no thresholds: the same claims always give the same layers.

## Try it

```bash
pip install -e ".[dev]"
nautilus demo                # a field becomes a town
python -m pytest tests/
```

```python
from nautilus_memory import Attribute, Claim, Nautilus, Schema

shell = Nautilus("./store", Schema({
    "population": Attribute(holds="one", normalize="number"),
    "has": Attribute(holds="many"),
}))
shell.observe([
    Claim("Harrow", "has", "a river ford", at="1600", observer="survey"),
    Claim("Harrow", "population", "200", at="1720", observer="survey"),
    Claim("Harrow", "population", "5000", at="1890", observer="survey"),
])

print(shell.surface("Harrow").text())      # the ford and 5000: one read
print(shell.as_of("Harrow", "1850").text())  # the ford and 200: two reads
```

## How it works

**Claims** are what observers said. They are kept forever and never edited.

**The reconciliation run** folds every claim about a place into a timeline and
gives each claim a verdict:

| Verdict | Meaning | Effect |
|---|---|---|
| `event` | something opened, sank, or both | changes the layers |
| `substitution` | the same fact after a declared swap, such as a rename | updates the wording |
| `restatement` | the same fact again | adds an observer |
| `contested` | observers disagree about the same moment | everything stays on the surface, flagged |
| `unmatched` | something ended that was never recorded | none |

**Layers** are one shard for the surface, then one for each moment at which
something stopped being true. Each names the address of the next one down, so
reading the past means walking the chain.

## When does a new fact push an old one down?

Only when you have declared that it can. An attribute holds `one` value at a
time (population) or `many` (has a market, has a mill). A different value
replaces the old one under `one`. Under `many`, things sink only when a claim
says they `ended`. Undeclared attributes are `many`, because burying something
true is the worse mistake, and `observe` reports the ones that hold several
values so you can declare them.

## Command line

```bash
nautilus schema schema.json        # set the schema, rebuild all layers
nautilus observe claims.jsonl      # one claim per line
nautilus surface Harrow
nautilus dig Harrow --depth 2
nautilus as-of Harrow 1850 --known-at 2025-06
```

The store is `~/.nautilus`, or set `NAUTILUS_STORE`.

## Not in this version

- **Extraction.** Claims arrive structured. Getting them out of prose is the
  error-prone step, and it belongs upstream.
- **Weighing observers.** Each fact records who backs it (`Fact.agreement`), but
  nothing acts on it yet. One later claim is enough to settle a dispute.
- **Entity resolution.** Names match after case and spacing are folded. Use
  spiritwriter's `CanonicalRegistry` first if yours need more.

See [docs/design.md](docs/design.md) for the reasoning and the open questions.

## License

Apache 2.0.
