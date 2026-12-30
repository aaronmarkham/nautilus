# nautilus-memory

Layered memory on top of the open-source `spiritwriter` package.

- `schema.py`: what the caller declares (one/many, substitutions)
- `claims.py`: the append-only record
- `reconcile.py`: pure function, claims to timeline. No I/O, no clock
- `framings.py`: pure function, looks to findings. A survey speaks as one observer
- `trust.py`: pure function, claims to scores. Advice only: no layer may depend on it
- `wording.py`: suggests pairs that may mean the same. Never merges on a score
- `log.py`: decisions, recalls and outcomes, as a spiritwriter trace. No layer may depend on it
- `share.py`: passing claims between stores. Never layers, and never who to trust
- `shell.py`: the store, layers, and reads
- `rules.py`: `nautilus.yaml`, laid over the schema when a key is looked up. All of it applies or none
- `ask.py`: a question, to pages, to claims, to an answer. Nothing a model says counts without a
  quote that is on the page. The model never gets tools, and page text never gets into a command
- `cli.py`, `demo.py`

`nautilus-live/` is a separate Go program, standard library only, that draws a store's log in
the terminal and starts `nautilus ask`. It decides nothing. `library.go` serves `library.html` to
this computer only. Text from the store never becomes markup there: no `innerHTML`. What it can be asked to run
(`/ask`, `/refresh`, `/stop`) needs the key that only the page it served has. If the log changes, run `nautilus-live/testdata/make.py`, then
`go test .` in there.

Rules that must keep holding, each with a test:

- `reconcile` depends only on the set of claims, never their order.
- `as_of` through the layers equals replaying the ledger.
- Nothing sinks without its quorum of distinct observers. Denials alone need that many
  distinct sources, and people citing one source, or in one session, are one voice.
- Once a schema lists signers, claims without a trusted signature never change what the
  others bury or strike.
- An atom's value never leaves out a condition, a dispute or a "no longer".
- The vote weighing (`_votes`, `_against`) is a placeholder. Keep saying so in the docs.
- Stores with the same schema and claims have identical layers. Anything fetched is checked
  against its address, and only counts if this store trusts who signed it.
- Bump `RULES` in `reconcile.py` if the same claims would give different layers.

Run `python -m pytest tests/`. `tests/test_library_page.py` drives the library in Chrome: it needs Go, Chrome and
`pip install playwright`, and is skipped without them. Work in feature branches with PRs, not on main.
