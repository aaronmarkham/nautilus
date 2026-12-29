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

## An older idea underneath

Keeping beliefs with their support, and revising them when the support changes, is
the job of a truth maintenance system. Doyle described one in 1979. In 1986 Johan de
Kleer turned it around: instead of holding one consistent picture and backtracking,
his assumption-based system labels every fact with the sets of assumptions it depends
on, so many pictures can be held at once and compared.

Two of his ideas matter here:

- A fact that depends on no assumptions holds in every context. That is the ford in
  the river: whatever else you suppose, it is still there.
- A set of assumptions that leads to a contradiction is recorded as a *nogood*, so
  nobody has to rediscover that it fails.

`survey` borrows the labels. The difference is where they come from: de Kleer derives
them from justifications, and `survey` infers them from the looks that were made. They
are only as good as the framings tried, so `untried()` lists the gaps.

- J. Doyle, "A Truth Maintenance System", *Artificial Intelligence* 12 (1979), 231-272.
- J. de Kleer, "[An Assumption-based TMS](https://www.dekleer.org/Publications/An%20Assumption-Based%20TMS.pdf)",
  *Artificial Intelligence* 28 (1986), 127-162.

## Decisions

**Reconciliation is a pure function of the set of claims.** Layers are recomputed
from the ledger instead of being patched. Arrival order, duplicates and reruns
cannot change the result, and a late claim lands where it belongs in time. The
price is that writing to a place re-reads every claim about it.

**"The same fact" is a byte comparison.** A value is normalized, declared swaps
are applied, and the results are compared. Because that is a function of the
value alone, sameness is a true equivalence. Fact ids are hashes of the
canonical form, so stores that never communicated agree on them.

**Not seeing is not denying.** Silence in the ledger was never a vote. A look goes
further and says what was in view, so "I couldn't tell from here" and "I looked and it
wasn't there" are different answers, and only the second counts against a fact.

**A survey is one observer.** Looking from many places tests stability. It does not add
independent witnesses, because one source has the same blind spots in every pass. Nor is
polling different models a substitute: on subjective questions they flip often enough
that disagreement says more about the models than the fact. Independence should come
from different evidence.

**States are recorded, causes are read.** A door seen open at noon in summer and shut at
night in winter could depend on the hour or the season. Recording either would be a
guess, and recording both would make the door open and shut at once. So the record says
what was seen and in which state, and `pattern` infers what it seems to depend on when
asked. The one generalization stored is `core`, which has its own setting, `framings`,
because how many places a fact was checked from is a different question from how many
observers agree.

**Whatever every look that could see a fact supposed stays in its label.** Nobody
checked what happens without it, so it cannot be called core.

**Two clocks.** `at` is when something was true, and `observed_at` is when we
learned it. `as_of(at)` answers from the layers. `as_of(at, known_at)` replays
only the claims known by then, which needs the ledger and so costs more.

**Disagreement holds everything up.** If observers give different values for the
same moment, nothing sinks until later claims meet the quorum. When they do, the losing values close at the time of settlement. The timeline does not
pretend it knew sooner.

**Sinking takes a quorum.** Burying something true is the worse mistake, so it
takes `quorum` distinct observers, two by default, to replace or end a fact.
Only an observer's latest word counts. A
proposal whose backers have all changed their minds is closed as `withdrawn`.
A fact sinks when the quorum is met, not when the change was first reported:
between the two, both values were held and `as_of` says so.

**Support makes a fact harder to sink, and it wears off.** Two people should not be able
to erase a river that fifty have seen. So a challenge needs more votes than `resistance`
(half, by default) times the fact's fresh backers, with the quorum as the floor. The
danger is entrenchment: rivers do get dammed. Only fresh backing counts in a fact's
defence, and an observer who changes their mind moves to the other side. Votes for a
change count from when the question opened, so slow evidence can add up, and one person
restating the old fact does not wipe them: they still count while fresh. Freshness is
measured no later than when a claim was learned, so dating a claim ahead does not make
today's sightings look old. Someone who says a thing ended still vouches that it was once
there, so they defend it against "it never was".

**Saying no is cheap.** Naming a different value puts something on the table that others
can check. A bare denial doesn't, so letting it count in full, or pile onto other people's
claims, would let a crowd bury a true fact with nothing to show. So a bare denial counts for
`bare_denial` of a vote, and denials alone sink nothing without a quorum of distinct
sources. The same goes for "it never was". When a rival value has a quorum behind it by name,
denials of the old value add to its total, but they never choose the winner. People citing
one source are one voice on either side, because ten readers of one paper are one report.
Someone with several sources can speak for any one of them, so the count is the most people
who can each be paired with a source of their own.

**Meaning the same is a claim.** Matching by likeness can't be part of `reconcile`. A score has
a cutoff, so A can match B and B match C while A doesn't match C, and what merges would depend
on what came first. It also can't tell a change of words from a change of meaning. So likeness
only suggests. Whether two wordings are one is put to the vote with `same_as`, and what is
agreed becomes part of the schema that the rest is folded under. It carries: if A is B and B is
C, then A is C. That is the risk to watch, since one bad link joins two groups. `wording`, the
one automatic rule, is a function of the value alone, like every normalizer.

A join puts the lesser of two values out of view, so it takes as many voices as sinking that one
would, and the value goes by what most people call it. If either is said to be over or wrong, it
takes as many as sinking the better one, since that denial would then be about both. For an
attribute that holds one value, the same goes for any value that the join would put out of view,
now or in the past. That is found by folding the claims both ways. Each side
is everything already joined to it, so there is no way around through a third value. That can undo itself: if many more come to
back the lesser one, the join needs more votes, and until it has them they are two again.

**A lone find is parked, not promoted.** Nothing marks a learning as promoted. It is a matter of
how many voices it has, which is worked out each time, so there is no status to go stale.

**Sharing is swapping claims.** Layers depend only on the set of claims, so a union of two
ledgers is all a merge takes. There are no conflicts to resolve and no server to agree with.
That is a grow-only set, the simplest kind of CRDT. Layers from elsewhere are refused, since
taking someone's conclusions would skip the vote. The stores do need the same schema to agree,
and the same signers, so a team should keep those in one place. They aren't sent along, because
a list of who to trust shouldn't come from whoever wants to be on it. A ledger can't be
unwritten, so a claim that makes `reconcile` fail would do so forever. Each is tried first.

**The log explains, it doesn't decide.** Each decision is one event in a hash-chained
Spiritwriter trace beside the store: what changed, and which claims did it. Layers never read
it, so losing it loses the story and not the memory, and a log that can't be written only
warns. The chain shows an edit or a gap. It can't show that events were cut off the end.
Every claim is in it as well, said by whom and about when, even if nothing
came of it. So the log is enough to draw the whole process, and `nautilus-live` uses nothing
else: its tests check that what it draws is what `reconcile` gives.
Outcomes go in it too. `credibility` treats a report that something helped as testimony that
it holds, from an observer of its own ("builder, from use"), so whoever reports badly loses
weight there and not as a source of claims. They are not claims and never vote.

**Documentation gets a quorum of one, and disagreement on a day stays open.** `nautilus ask`
declares its keys that way. One page is enough to put a fact on record, two that differ on the
same day are a dispute, and a page that says something new later replaces what it said. In a
dispute the page speaks again, in the same voice: it takes back the bare statement and makes the
one with its condition. That is no vote, only a page being read properly.

**A rules file lies on top of the schema.** `nautilus.yaml` holds only what someone wants different.
The schema keeps what code and `nautilus ask` declared, and the file's settings are laid over it
when a key is looked up. So nothing declared is lost, nobody has to merge anything, and taking a
line out undoes it. The file wins, or it couldn't change what a program says. The store remembers
which settings its layers were built by, and marks a change while it is being applied, so that one
cut short is finished by whoever opens the store next. Until it is done, they wait. The file
can't say whose signatures count: that should not hang on a file that is easy to edit.

**A session is the voice, not the agent.** An agent has one memory per session, so what it says
ten times in one is one observation, and what it finds again in a fresh one is a second. The
claim points at the session's trace, and the trace's run id is who gets counted. Sub-agents
share their parent's trace, so they share its voice. Two sessions on the same task still count
as two, because they can catch different things, but that agreement is marked
(`shared_task`). Being strict later loses nothing, since the claims keep both.

**A signature needs a list.** Anyone can make a hundred keys, so signing alone would only
change what a fake looks like. What counts is `Schema.signers`, which is part of the rules,
so `reconcile` stays a function of the claims and the schema. A claim checks its own signature
when it is made, so a signed claim that exists is genuine.

**No signature, no vote, but still a voice.** Refusing unsigned claims would lose evidence and
empty every existing store the day signing is turned on. So they are kept, shown as
unverified, and can raise a question. They can't answer one. Trusted claims are reconciled on
their own first, as if nobody else had spoken, and strangers' claims are laid on top. So when
a trusted fact began, whether it ended and why are the same with or without them, by
construction. The cost is that a stranger can still flag a fact as disputed.

**One key, one voice, unless it runs the sessions.** An agent that holds a key could name any
number of sessions, so sessions count only when the key is trusted to vouch for them. Handing
each session a key of its own, vouched for by the harness, would need no shared trust in the
harness process. Spiritwriter's delegation chains can do that, and it is the natural next step.

**The key is part of the address.** The store ignores a shard it already has, so signing a
claim already on record would otherwise be dropped. The signature is Spiritwriter's own, so
its tools can check it without us.

**A later session invalidates, it doesn't take back.** A session's claims are its memory of
that moment, fixed once written. Only the same session can withdraw its own word, and even
that is a new claim beside the old one. Any later session is a separate witness. Letting it
strike an earlier one's claim alone because the agent has the same name would give every
"claude" a veto over every other.

**An atom has to make sense by itself.** A condition, a dispute or a "no longer" is one of
Spiritwriter's `qualifiers` or its `status`, which it always prints to an agent. The layer's
digest is in each atom's `source_ref`, which is part of the address but never shown.

**Claims keep the form they were written in.** Before Spiritwriter 0.12.5 had those fields, we
spelled them out in the value, and before that they were left out. Older claims still open. A
signed one keeps its old form for good, since the signature covers how it was written.

**Metadata on a stored shard is fixed.** `ShardStore.put` ignores a shard it already has, and
the address doesn't cover metadata, so a changed status is silently dropped. Anything that can
change needs its own shard pointing at the original.

**A correction is not a change.** Something that ended belongs in the past. Something
that was never true belongs nowhere in it. So a correction (`never=True`) sets the
mistaken claims aside and folds the rest again, as if they had not been made. It aims at
one episode, the one that covers its `at`, so a real fort and a later misreading can be
told apart. It only reaches claims made before it, so new evidence can put a struck fact
back on record.

**Freshness is declared, not guessed.** Votes cast since the question opened
always count. An earlier sighting counts only within the attribute's `fresh_for`,
so a stale one cannot vote down a real change, while an evergreen one always can.
Votes are weighed when someone speaks for a value, so a lone new report is flagged
and never dismissed on arrival, even against a well-supported fact. The default of
90 days matches spiritwriter's `stable` decay class.

**Rules are versioned.** The store remembers which reconciliation rules built its
layers, and rebuilds them when opened under newer ones.

**Layers are content-addressed and chained.** Each shard's atoms carry a digest
of its record, and the record names the layer below. An edited layer fails its
own address when read.

## Better ways to weigh votes

What we have is a placeholder: a few fixed rules, picked because they are easy to follow and
easy to test. The numbers (a quorum of two, half the backers, half a vote) are choices, not
measurements. Known gaps:

- It checks that a source was given, not that it exists, is any good, or says what is claimed.
- Every observer counts the same, whatever their record.
- It only catches copying that shows up as the same source name.
- Two sources can be wrong together, and models often are.

The field that works on this is called **truth discovery**: given conflicting claims,
estimate what is true and how reliable each source is, together. Start here:

- **[A Survey on Truth Discovery](https://arxiv.org/abs/1505.02463)** (Li et al., 2015) maps
  the field, including copying, truths that change, and sources with too few claims to judge.
  It names our shortcut's main flaw: plain voting assumes "all the sources are equally reliable".

Then, for the parts closest to ours:

- [Integrating Conflicting Data: The Role of Source Dependence](https://lunadong.com/publication/dependence_vldb.pdf)
  (Dong, Berti-Equille and Srivastava, VLDB 2009) spots copying from shared mistakes,
  especially rare ones. We only see it when people cite the same thing.
- [On the Discovery of Evolving Truth](https://cse.buffalo.edu/~jing/doc/kdd15_evolve.pdf)
  (Li et al., KDD 2015) updates both the truth and each source's reliability as claims arrive.
- [Consensus is Not Verification](https://arxiv.org/abs/2603.06612) (Denisov-Blanch et al.,
  2026) finds that models' errors are strongly correlated, so polling them can amplify a
  shared misconception.
- [Where Is the Truth When AI Agents Disagree?](https://arxiv.org/abs/2611.04805)
  (Berti-Equille, 2026) counts agents built on one base model as about one vote. It helped on
  some pools and hurt on others, and nothing they tried told them in advance which.

**Closest to a blueprint.** Our case needs three things at once: facts that change, sources
that copy each other, and trust learned over time.

- [Truth Discovery and Copying Detection in a Dynamic World](https://lunadong.com/publication/lifespan_vldb.pdf)
  (Dong, Berti-Equille and Srivastava, VLDB 2009) works out when each fact changed and who
  was copying whom, together. It scores a source on coverage (how many changes it catches),
  exactness (how often it is right) and freshness (how soon it notices). The ledger already
  holds who said what and when, which is what those scores start from. It was tested on
  restaurant listings, not agents.
- [Truth Discovery of Source Dependency Perception in Dynamic Scenarios](https://link.springer.com/chapter/10.1007/978-981-97-2387-4_4)
  (APWeb-WAIM 2023) looks like a newer take on the same problem. Listed from its title only:
  we have not read it.

**Recent work on agent memory**, each covering part of it:

- [Epistemic Admission in Shared Agent Memory](https://arxiv.org/abs/2609.30813) (Li et al.,
  2026) tests which claims should get into a memory several agents share. Merging copies kept
  false claims out, but many true ones too, which is a warning for "one source, one voice".
- [More Agents, More Echo](https://arxiv.org/abs/2612.24280) (Huang et al., 2026) finds that
  adding agents mostly repeats what they all know and drowns out what only one of them knows.
- [TOKI](https://arxiv.org/abs/2606.06240) (Wang, 2026) keeps when something was true apart
  from when it was recorded, as we do, and is careful about concurrent writes. It does not
  estimate how reliable sources are or whether they copy.

In a search in December 2026 we found nothing that does all three for agent memory. It was
not exhaustive, so check again before claiming that as new.

Two things to keep whatever replaces this. The answer has to depend only on the set of
claims, never their order. And learned reliability would let a claim about one place change
the layers of another, which today can't happen, so that needs designing first. The code to
replace is `_votes` and `_against` in `reconcile.py`.

## Scoring observers

`trust.py` estimates how reliable each observer is and how likely each value is, together,
since each depends on the other. It reads the whole ledger and changes nothing.

**What it is built from**

- [Latent Credibility Analysis](https://archives.iw3c2.org/www2013/proceedings/p1009.pdf)
  (Pasternack and Roth, WWW 2013). We use SimpleLCA for attributes that hold one value: an
  observer names the truth with some probability, or else any other value. Saying nothing is
  not a vote. The paper has no notion of time, and lists copying as future work.
- [A Bayesian Approach to Discovering Truth from Conflicting Sources](https://arxiv.org/abs/1203.0058)
  (Zhao et al., 2012), for attributes that hold many values, each present or absent. It also
  uses Gibbs sampling, and shows why a prior is needed: without one, the model can call
  everyone a liar and fit the claims just as well. Unlike theirs, ours has one score per
  observer, not one each for missing things and making them up.
- [On the Discovery of Evolving Truth](https://pmc.ncbi.nlm.nih.gov/articles/PMC4688022/) (Li et
  al., 2015), for letting old hits and misses fade. Theirs measures numeric error and only
  looks back, so we took the idea and not the formula.

**What we added.** Facts and observers are both chains through time. Between two sightings a
fact stays as it was, or changes, with a chance that grows with the gap next to `fresh_for`. An
observer's reliability does the same over `remembers` days. Observers citing one source share
a vote, and so do one voice's repeats. An agent keeps one record across its sessions, which share
credit for what they agree on, so nobody earns a record by agreeing with themselves.

**How it is worked out.** Gibbs sampling: draw every fact's history given how reliable people
are, then how reliable they are given those histories, and repeat. Each history is drawn whole,
which mixes much better than one moment at a time. Four separate runs are compared, and the
result says so if they disagree. The random numbers are seeded from the claims, so the same
claims give the same scores. On a small case the sampler matches an exact sum over every
possibility.

**How well it does.** On made-up worlds where the truth is known (`examples/credibility/run.py`),
the share of facts it gets right, averaged over 12 worlds each (`main(12)` in that file, about
three minutes):

| World | Most voices | Scores that never fade | Scores |
|---|---|---|---|
| Some observers are poor | 91% | 99% | 99% |
| And the facts change | 77% | 81% | 81% |
| And the observers change | 71% | 75% | 79% |
| Five copy each other, and say so | 39% | 89% | 89% |
| Five copy each other, and don't | 39% | 42% | 43% |

These worlds are ours and suit the model, so they show that it works as intended, not how it
does on real claims.

**What it can't do**

- See undeclared copying. [Reliable Truth Discovery for Dynamic and Dependent Sources](https://ieeexplore.ieee.org/document/11239509/)
  (Zhang et al., TKDE 2026) uses hidden Markov models for copying that changes over time. It is
  the closest thing we know of to what is missing. We have read only its abstract.
- Know that a denial with a source is better than one without, or that two facts depend on each
  other.
- Be quick. It is plain Python: a second or two for 500 claims.
- Promise the last digit. Different machines can round logarithms differently, which could
  send a run another way.

**Why it doesn't vote yet.** Scores are learned across places, so using them in `reconcile`
would let a claim about one place change the layers of another. Today that can't happen, and
layers can be checked one place at a time. A score would also have to be frozen and named in
the layer that used it. That should be decided on its own, after trying the scores on real
claims.

## Limits

- Changing the past rewrites every layer above it, and the superseded shards stay
  on disk. Nothing garbage-collects them yet.
- `1850` means the first moment of 1850, so `as_of("1850")` does not see a change
  dated June 1850.
- Substitutions match whole tokens in normalized text, in declared order, and
  apply to all of time.
- If a process dies between recording claims and writing layers, the surface is
  stale until the next `observe` or `rebuild` for that entity.
- If a process dies half way through a change of schema, some places are already built
  under the new one. Make the same change again to finish it.

## Open questions

1. **Assumptions that interact over time.** Conditional facts under different
   assumptions never compete. Should a specific one override a general one when
   both apply?
2. **Independence.** People citing one source, or in one session, are counted once. Sharing a
   task is only marked. Should it, or a shared model or prompt, count for less?
3. **Cost beyond depth.** Some buried facts explain a lot of what sits above
   them. Should those be cheaper to reach?
4. **Declaring attributes.** Could `one` or `many` be proposed from the data for
   a person to confirm?
