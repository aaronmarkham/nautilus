# nautilus-memory

Layered memory on top of the open-source `spiritwriter` package.

- `schema.py`: what the caller declares (one/many, substitutions)
- `claims.py`: the append-only record
- `reconcile.py`: pure function, claims to timeline. No I/O, no clock
- `framings.py`: pure function, looks to findings. A survey speaks as one observer
- `shell.py`: the store, layers, and reads
- `cli.py`, `demo.py`

Rules that must keep holding, each with a test:

- `reconcile` depends only on the set of claims, never their order.
- `as_of` through the layers equals replaying the ledger.
- Nothing sinks without its quorum of distinct observers.
- Bump `RULES` in `reconcile.py` if the same claims would give different layers.

Run `python -m pytest tests/`. Work in feature branches with PRs, not on main.
