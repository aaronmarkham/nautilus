# nautilus-memory

Layered memory on top of the open-source `spiritwriter` package.

- `schema.py`: what the caller declares (one/many, substitutions)
- `claims.py`: the append-only record
- `reconcile.py`: pure function, claims to timeline. No I/O, no clock
- `shell.py`: the store, layers, and reads
- `cli.py`, `demo.py`

Rules that must keep holding, each with a test:

- `reconcile` depends only on the set of claims, never their order.
- `as_of` through the layers equals replaying the ledger.
- Nothing sinks without a declared attribute, an `ended` claim, or agreement.

Run `python -m pytest tests/`. Work in feature branches with PRs, not on main.
