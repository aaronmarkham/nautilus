# Design

## The picture

A place starts as a field. A settlement grows on it, then a town. The river is
still there under all of it, and still true. So depth is not age. Depth is being
replaced: old and still true stays on the surface, and only what stopped being
true gets buried.

Looking back should cost effort, in proportion to how much has changed since.

The borrowed idea comes from shtukas in number theory: an object that matches
its own transformed copy except at a few marked points, the legs. Here memory
matches its previous state except at the moments something changed.
`Nautilus.legs()` returns those moments. This is an analogy that shaped the
design. None of the mathematics is used.

## Decisions

**Reconciliation is a pure function of the set of claims.** Layers are recomputed
from the ledger instead of being patched. Arrival order, duplicates and reruns
cannot change the result, and a late claim lands where it belongs in time. The
price is that writing to a place re-reads every claim about it.

**"The same fact" is a byte comparison.** A value is normalized, declared swaps
are applied, and the results are compared. Because that is a function of the
value alone, sameness is a true equivalence. Fact ids are hashes of the
canonical form, so stores that never communicated agree on them.

**Two clocks.** `at` is when something was true, and `observed_at` is when we
learned it. `as_of(at)` answers from the layers. `as_of(at, known_at)` replays
only the claims known by then, which needs the ledger and so costs more.

**Disagreement holds everything up.** If observers give different values for the
same moment, nothing sinks until a later, undisputed claim settles it. When it
does, the losing values close at the time of settlement. The timeline does not
pretend it knew sooner.

**Layers are content-addressed and chained.** Each shard's atoms carry a digest
of its record, and the record names the layer below. An edited layer fails its
own address when read.

## Limits

- Changing the past rewrites every layer above it, and the superseded shards stay
  on disk. Nothing garbage-collects them yet.
- `1850` means the first moment of 1850, so `as_of("1850")` does not see a change
  dated June 1850.
- Substitutions match whole tokens in normalized text, in declared order, and
  apply to all of time.
- If a process dies between recording claims and writing layers, the surface is
  stale until the next `observe` or `rebuild` for that entity.

## Open questions

1. **Multiple observers.** How many independent observers should it take to sink
   something? Independence is the hard part: copies of one model make the same
   mistake together.
2. **Cost beyond depth.** Some buried facts explain a lot of what sits above
   them. Should those be cheaper to reach?
3. **Declaring attributes.** Could `one` or `many` be proposed from the data for
   a person to confirm?
