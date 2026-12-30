# nautilus-memory

Layered memory for agents. What is still true stays on the surface, however old
it is. What was replaced sinks. Digging down to it costs effort, and the cost
tracks how much has really changed, not how much was written.

A nautilus builds a new chamber as it grows and seals the old ones behind it.
They are still there, just behind a wall.

Built on [spiritwriter](https://pypi.org/project/spiritwriter/). No LLM, no
embeddings and no similarity scores: the same claims always give the same layers.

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
    Claim("Harrow", "population", "5,000", at="1890", observer="census"),
])

print(shell.surface("Harrow").text())      # the ford and 5000: one read
print(shell.as_of("Harrow", "1850").text())  # the ford and 200: two reads
```

## See it

**[How Nautilus remembers](https://aaronmarkham.github.io/nautilus/)** is the short
version: a field by a river becomes a town, in seven steps.

**[The Everest argument](https://aaronmarkham.github.io/nautilus/everest.html)** is a real
one: 170 years of surveys disagreeing about how tall the mountain is. Two switches show
how the record would have gone wrong.

**[Nautilus Journeys](https://aaronmarkham.github.io/nautilus/journeys.html)** is the
deep dive. It steps through ten how-to jobs traced
across AWS documentation while a shell grows a chamber each time something stops
being true, and shows what gets buried when three readings of a page disagree.

They all live in `docs/`, and each opens with the same short preface from
`examples/preface.py`. To run them locally or rebuild them:

```bash
python -m http.server -d docs                              # then open localhost:8000
python examples/town/build.py                              # rebuild the short one
python examples/everest/build.py                           # rebuild the Everest one
python examples/journeys/build.py ../semantic-ruler       # rebuild the deep dive
```

The deep dive's data comes from [semantic-ruler](https://github.com/aaronmarkham/semantic-ruler).
The jobs and links are real, but the walk is a model's reading order, not recorded
user behaviour.

## Ask it something

![A question about AWS being worked out in a terminal](docs/live.gif)

```bash
pip install -e .                                     # the engine
go build -C nautilus-live -o nautilus-live.exe .     # the app (any name will do)
./nautilus-live/nautilus-live.exe "how do I run a Lambda function every weekday at 9am in my local time zone?"
```

Type `/` in the app to ask something else, or start it with no question to look around in what
it found before. `nautilus ask "..."` does the same work without the app, and prints the answer.

1. It searches AWS documentation through the
   [AWS Knowledge MCP server](https://knowledge-mcp.global.api.aws), and picks pages to read.
2. A model takes the facts out of each page. **A fact needs a quote, and the quote has to be on
   the page**, or it is refused. The facts go into the store as ordinary claims.
3. Where pages disagree, those passages are read again to find what each one depends on. That
   needs a quote too. If the passages don't settle it, it stays a dispute. The model may also
   say that two values are one in other words. That is its judgement, so it is only taken if no
   number and no "not" differs.
4. The answer is written from the facts that came through, and every line cites them. Anything
   worked out, such as a filled-in command, says so.

Everything is explorable afterwards: open a fact to see who said it, the exact words, and what
became of it. Ask the same question in a few months, and the pages are read again. What they no
longer say sinks. A fact whose quote is gone, but which may only be worded differently now, is
kept and flagged.

**Your own data.** Put one claim on a line, and watch them come in one at a time. This needs no
model and no network, and starts a new store in a temporary folder unless you give it `--store`:

```bash
nautilus-live --feed examples/live/claims.jsonl --rules examples/live/rules.yaml
```

```json
{"entity": "Queue service", "key": "maximum message size", "value": "1 MB", "at": "2025-08-10", "observer": "release notes", "source": "https://...", "quote": "The maximum message size is now 1 MB.", "given": {"queue type": "standard"}}
```

`source`, `quote`, `given` and a `note` to go with the quote are optional. A program can also pipe its claims to
`nautilus observe - --live`.

**Your own rules.** The rules file says how facts are judged. Change it, run the feed again, and
watch the difference. With `quorum: 1` the newest wins, so the blog post's 14 days replaces the
developer guide's 4. With `quorum: 2` both stay, marked as disputed.

```yaml
everything:
  holds: one               # one right value at a time, so two values are a disagreement
  quorum: 2                # how many sources have to agree before a fact is replaced

keys:
  "*timeout*":             # every key with "timeout" in it
    fresh_for: 30 days     # how long a sighting counts as support
  "maximum message size":
    quorum: 1
    resistance: 0          # however many sources back the old value
```

For a store you keep, put the file in its folder as `nautilus.yaml`. It applies the next time
anything opens the store, and every fact is judged again. It has the last word over a schema set
in code, and taking a line out brings back what was there before. A mistake in it is an error, and
none of it is applied. `nautilus rules` shows what is in force, and `nautilus rules --init` writes
a starter file with every setting explained. Signers and substitutions stay in the schema.

**The library.** The same memory in a browser, with the pages it came from:

![A shell and its books on the reading table](docs/library.png)

```bash
nautilus-live --library            # or press b in the app
```

Ask at the desk, and the answer comes back as a new shell. You watch it grow while Claude reads.
The settings are how many pages to read and which Claude reads them. It is the same as
`nautilus ask`, so it looks in the AWS documentation and uses your own account.

*Play this shell* goes through everything that ever happened to it, a claim at a time, in the round
or flat. When two sources disagree, it looks into the mouth, where both are kept until something
settles it. Click a chamber or a light to see what it is, and from there go to the page behind it.

![The Everest shell, with its sealed chambers](docs/shell.png)

The shells are what is known and the books are the pages it was read from. Take a shell out of its
case, and its books come to the table, open at the quoted line. A page that has changed since is an
old edition, and looks it. The helper on it points out the newer one on the shelf, and puts the two
side by side.

*Check for newer editions* fetches the pages again and compares them, without a model. *Read the
newer ones* reads only those that changed, and what they no longer say sinks. `nautilus refresh
"Weekday Lambda schedule"` does the same, with `--check` for the first part. The slider shows
how things stood on an earlier day.

It runs on your computer, for your computer: nothing is loaded from elsewhere or sent anywhere,
except when you ask something or have pages fetched again.

**The picture.** Each thing to know is a lane. The rim is what is true now, and what used to be
true lies further in along its lane. Claims fly in from the pages on the left, and a lane turns
red while its values are fighting.

| Key | |
|-----|---|
| `/` | ask |
| up, down, enter, esc | pick a fact or a page, open it, go back |
| left, right | answer, facts, pages |
| tab | other subjects |
| `o` | open the page in a browser |
| `b` | open the library |
| space, `r`, `+`, `-` | pause, replay, speed |

The reading is done by [Claude Code](https://code.claude.com) if it is installed, as whoever is
signed in, with no tools and no settings. If nobody is, the app offers to sign you in as it starts. A question takes about 10 calls. Otherwise it uses an
Anthropic API key from the spiritwriter keychain or `ANTHROPIC_API_KEY`. Any other program that
takes a prompt and prints a reply will do: `--with "command"`, or `NAUTILUS_MODEL_CMD`.

The app is one Go program with no dependencies. It only reads the store's log, and checks the
hash of each event as it arrives, so it works as well for a store that your own agents write to:
`nautilus-live ~/.nautilus`.

## How it works

**Claims** are what observers said. They are kept forever and never edited.

**The reconciliation run** folds every claim about a place into a timeline and
gives each claim a verdict:

| Verdict | Meaning | Effect |
|---|---|---|
| `event` | something opened, sank, or both | changes the layers |
| `substitution` | the same fact after a declared swap, such as a rename | updates the wording |
| `restatement` | the same fact again | adds an observer |
| `pending` | would sink something, but too few observers agree yet | everything stays on the surface, flagged |
| `contested` | observers disagree about the same moment | everything stays on the surface, flagged |
| `unmatched` | something ended that was never recorded | none |

**Layers** are one shard for the surface, then one for each moment at which
something stopped being true. Each names the address of the next one down, so
reading the past means walking the chain.

## When does a new fact push an old one down?

When you have declared that it can, and enough observers agree.

**Declared.** An attribute holds `one` value at a
time (population) or `many` (has a market, has a mill). A different value
replaces the old one under `one`. Under `many`, things sink only when a claim
says they `ended`. Undeclared attributes are `many`, because burying something
true is the worse mistake, and `observe` reports the ones that hold several
values so you can declare them.

**Enough observers.** Each attribute has a `quorum`, two by default: that many
distinct observers must back a replacement, or an ending, before anything sinks.
A brand-new fact needs only one, since adding buries nothing. Until the quorum is
met, both values sit on the surface, flagged. If an attribute has only one source,
declare it with `quorum=1`, or nothing about it will ever sink.

**Fresh enough.** `fresh_for` says how long a sighting stays good: a number of
days (90 by default), or `"evergreen"`. When a new value is proposed, earlier
sightings of the old one still count as votes for it while they are fresh.

**Well-known facts are harder to bury.** A challenge must also outnumber `resistance`,
a share of the observers who back the fact and are still fresh: half, by default. With
ten recent backers it takes six, and with fifty it takes twenty-six. As sightings go
stale it gets easier again, so a real change can always win. An `"evergreen"` fact never
gets easier, so keep that for things that cannot change. `resistance=0` turns this off.

**Just saying no counts for less.** "It's 900" can be checked. "It's not 200" can't, and a
crowd repeating it may all be repeating one person. So:

- A denial with no `source` counts for `bare_denial` of a vote: half, by default.
- Denials alone need sources from a quorum of people to sink anything. Without those they
  only flag the fact. If enough people agree on what is true instead, bare denials can help
  them over the line.
- Everyone citing the same `source` is one voice, for a fact or against it. Name the
  particular item, such as "photo 14 May, north bank", and not just "photo".

With `quorum=1` you have said one source is trusted, so its word counts in full unless you
set `bare_denial` yourself.

> **This is a placeholder.** The rules see whether someone gave a source, not whether it is
> any good, so a bad link counts in full. They don't use what is known about who tends to be
> right, and they can't spot copying nobody admits to. Much better models exist, in a field called truth
> discovery. Start with [A Survey on Truth Discovery](https://arxiv.org/abs/1505.02463)
> (Li et al., 2015), then see [what we'd look at next](docs/design.md#better-ways-to-weigh-votes).

**Who tends to be right?** `nautilus credibility` works out how reliable each observer has
been lately, from who agreed with whom, and points out where that disagrees with the surface:

```
How often each observer seems to be right lately (90% range)
  ann: 0.94 (0.82 to 1.00)
  dan: 0.24 (0.09 to 0.42)

Disputed, and how likely each side looks
  mill / color: blue (0.95)
  mill / color: gold (0.02)
```

It is advice for now, and doesn't change the layers. It allows for facts that change and for
observers who get better or worse, but it can't see copying that nobody declares: a bloc that
is wrong together looks reliable. [How it works, and how well](docs/design.md#scoring-observers).

`shell.due(place)` lists facts nobody has confirmed within their window. They stay
on the surface, since unconfirmed is not the same as untrue.

```python
Schema({
    "founded":    Attribute("one", fresh_for="evergreen"),  # never needs rechecking
    "population": Attribute("one", "number", fresh_for=365),
    "open hours": Attribute("one", fresh_for=14),
})
```

## Sealed facts keep their story

A buried fact says why it is there: whether it was `replaced`, `ended` or `withdrawn`,
what took its place, and whose votes sank it.

```
population: 200 (1720 to 1895, replaced by 5000, says census and survey)
```

**Stopped being true is not the same as never true.** "The fort was torn down" is
history, so the fort sinks. "There never was a fort" means someone misread, so the claim
is struck: it leaves the layers, and whatever it had pushed down comes back up.

```python
shell.observe(Claim("Harrow", "has", "a castle", at="1750", observer="survey", never=True))
shell.struck("Harrow")   # what was on record but never true, and who said so
```

Anyone can take back their own word. Striking someone else's takes the same votes, and
the same evidence, as burying a fact. Until then the fact stays, marked as doubted. The claims are never deleted, so
`as_of(..., known_at=...)` can still say what we believed before the correction.

## Looking from several places

Three people look at a town. Two see a river, and the third is behind a hill. That
is not evidence against the river. A `Look` says what it supposed, what it saw and
what was in view, and `survey` works out what each fact depends on.

```python
from nautilus_memory import Attribute, Look, Nautilus, Schema, survey

schema = Schema({"site can be changed": Attribute("one")})  # yes or no, never both
shell = Nautilus("./buckets", schema)
result = survey([
    Look({"key": "safe",   "public access": "open"}, saw=[("site can be changed", "no")]),
    Look({"key": "leaked", "public access": "open"}, saw=[("site can be changed", "yes")]),
    Look({"key": "leaked", "public access": "blocked"}, saw=[("site can be changed", "no")]),
], schema)
shell.observe(result.claims("bucket", at="2026-01-10", observer="policy check"))

shell.as_of("bucket", "2026-02", given={"key": "leaked", "public access": "open"})   # yes
shell.as_of("bucket", "2026-02", given={"key": "safe", "public access": "blocked"})  # nobody has looked
shell.pattern("bucket").text()   # yes, if key is leaked and public access is open
```

**States go on record, causes don't.** What gets stored is "yes, when key is leaked and
public access is open", because that is what was seen. If you ask about a state nobody
looked at, the answer says so. `pattern` works out what a fact *seems* to depend on, each
time you ask. A later look can sharpen that reading without undoing anything stored.

| Standing | Meaning | Recorded as |
|---|---|---|
| `core` | held wherever it could be seen, in at least `framings` different framings (2 by default) | always true |
| `conditional` | seen in some states and denied in others | each state it was seen in |
| `glimpsed` | never denied, but seen in too few framings | each state it was seen in |
| `disputed` | seen, but a look supposing the same or more denies it | nothing, look again |

A survey counts as **one observer**, however many looks are in it. It tests whether a
fact is stable, and a source keeps its blind spots wherever it stands. For a second
vote, bring different evidence: a document and a scan, not the same reader twice.

`python examples/security/run.py` shows two tolerable settings combining into a real
hole, which no single look reveals.

## Working with agents

**What to show them.** `shell.context(place)` gives an agent what is current, with conditions
and disputes spelled out:

```
- [fact] Harrow.door = open (only when hour is noon)
- [fact] Harrow.people = 900 (disputed)
```

Use it rather than `store.by_entity`, which returns the claims, today's layers and every layer
they replaced, with nothing to say which are current.

**One session, one voice.** Say which session a claim came from. Everyone in it counts as one
voice, sub-agents included, so a session that repeats itself can't outvote anyone. The same
agent in two sessions is two voices.

```python
from spiritwriter.fabric import TraceEmitter

trace = TraceEmitter(run_id="session-42", agent_id="builder", out_path="session-42.jsonl")
trace.emit("tests_passed")
shell.observe(Claim("api", "retry limit", "3", at="2026-12-26", observer="builder",
                    session=trace.current_trace_ref(), task="fix the retry bug"))
```

`session` can be a plain id, or a trace ref from [spiritwriter](https://pypi.org/project/spiritwriter/),
which leads back to the exact step. If you record Claude Code or
Kiro sessions with Spiritwriter's hooks, `spiritwriter-claude-hook ref` (or
`spiritwriter-kiro-hook ref`) prints it.

**A finished session's word stands.** It is what was known at the time, and it is never
edited. A later session that finds it wrong says so in a claim of its own, even if the agent
has the same name. One such claim marks the fact as doubted or disputed. Sinking or striking
it takes the usual votes.

**One task, marked.** Two sessions doing the same job may only agree because they were given
the same starting point. They still count as two, but if everyone behind a fact shares a
`task`, the surface says so.

A session is only as honest as whoever names it. On its own this stops accidental echoes,
not someone inventing sessions. For that, sign the claims.

**Did it help?** `shell.recall` is `context` with a note of who was shown it. Report back
what came of it, naming the fact it came down to:

```python
got = shell.recall("api", by="builder", session="session-43")
...
shell.outcome(got, helped=False, by="builder", about=["retry limit"], note="still timed out")
```

Those reports count toward who tends to be right in `credibility`, except on an agent's own claims. A vague one, about a recall
of several facts, is logged but blames nobody.

**What was decided, and why.** Every time something is sealed, struck, disputed or settled, the
store logs it with the claims that did it. `nautilus log Harrow` shows the story, and `nautilus
log --check` finds damage and careless edits. Someone who redoes the hashes can still rewrite it,
so keep the latest ref somewhere else and pass it with `--since`, which checks everything up to
that ref. It is a Spiritwriter trace, so its
tools can read it too.

## Learnings

What a session learns is a claim too. Declare what sort of thing it is, and agents are shown it
as that:

```python
shell = Nautilus("./store", Schema({
    "learning": Attribute("many", "wording", kind="convention"),
    "how to":   Attribute("many", "wording", kind="instruction"),
}))
shell.observe(Claim("build", "learning", "Pin the numpy version", at="2026-12-26",
                    observer="claude", session="s1"))
```

**One session's find is kept, and marked** `(one voice so far)`. `shell.parked("build")` lists
them, and `shell.context("build", settled=True)` leaves them out. When another session finds the
same thing, even months later, it has its second voice.

Three agents who read the same post are one voice too, if they cite it.

**The same thing in other words.** `"wording"` ignores what hardly ever matters: capitals, commas,
a closing full stop, "the", and "don't" for "do not". Quotes and anything that looks like code count. Beyond that, nothing is merged on how alike it
looks: "retry limit is 3" and "retry limit is 5" are 94% the same text. `shell.similar("build")`
suggests pairs and says what makes them doubtful. If two do mean the same, say so:

```python
Claim("build", "learning", "Lock numpy to one version", same_as="Pin the numpy version",
      at="2026-12-27", observer="claude", session="s2")
```

That is a claim like any other, so it takes a quorum, or more if both are well supported. It can be disputed or taken back, and it
is on record who said it. To compare by meaning instead of spelling, pass your own `score`, for
example with embeddings.

## Signing

Names can be borrowed. Without signing, one script calling itself Ann and Bob is two voices.

```bash
nautilus keygen ann.key                      # keep this file private; it prints the public key
nautilus trust ann 3f9c...                   # give that key a vote
nautilus observe claims.jsonl --key ann.key  # sign what you record
```

From the first `trust` on, only claims signed by a trusted key get a vote. The rest are still
recorded. They can add a fact, shown as `(unverified)`, or put one in dispute, but they can't
bury, strike or defend anything, or take back anyone else's word.

**One key, one voice,** whatever names or sessions it uses. The exception is a key that runs
the sessions rather than speaking in one, such as an agent harness. Trust it with
`--sessions` and each session it signs for is a voice. Don't give that key to the agents.

In Python, pass the key to `observe`, or use `claim.signed(seed)` to sign without recording.
Sign last, since any change after that is refused:

```python
seed, public = generate_signing_keypair()   # from spiritwriter.fabric
shell = Nautilus("./store", Schema(signers={"harness": Signer(public.hex(), sessions=True)}))
shell.observe(Claim("api", "retry limit", "3", at="2026-12-26", observer="builder",
                    session="session-42"), key=seed)
```

- **New key, same person:** run `trust` again with the new one. The old one keeps working.
- **Stolen key:** `nautilus distrust ann`, and everything it signed loses its vote. Signing
  stays on even if nobody is left on the list. Only `Schema(signers=None)` turns it off.
- **Turning it on later loses nothing, but it does reopen things.** Facts on record stay,
  marked unverified until someone trusted confirms them. Whatever unsigned votes had buried
  or struck comes back up too, since those votes no longer count. `trust` says how many.

What it doesn't do: a signature proves who said something, not that it is true. And anyone who
can write to the store's files can change who is trusted, so keep those as safe as the keys.

## Sharing between machines

Each machine keeps its own store and passes on its claims:

```bash
nautilus share /mnt/team                 # put this store's claims in a folder you all can reach
nautilus --store ./mine fetch /mnt/team  # add everything that was shared there
nautilus share s3://bucket/nautilus api  # or S3, and only about "api". Prints a ref to fetch by
```

Layers are never sent, because each store works out its own. Two stores with the same schema and
the same claims end up with the same layers, down to the address, whatever order things came in.
In Python, `shell.share` and `shell.fetch` take a `Folder`, or any of spiritwriter's network
backends, such as S3 (`pip install "spiritwriter[s3]"`) or IPFS.

- **Trust stays with whoever said it.** Only claims signed by someone on your own list get a
  vote, whoever passed them on. With no signers in the schema, `fetch` refuses, unless you say
  `--unsigned`, which gives everyone in there a vote.
- **Trust can be limited to some places:** `nautilus trust ops 3f9c... --about "deploy*"`.
  Anywhere else, that key is a stranger.
- **Each claim is checked** against its address, and tried out before it is recorded. One that
  was damaged, changed or can't be worked with is refused and the rest still arrive. One that
  hasn't turned up yet is reported, so fetch again later.
- **Nothing is encrypted.** Whoever can read the folder or bucket can read the claims, and there
  is no taking them back, so be choosy about what you share.

## Command line

```bash
nautilus ask "how do I ...?"       # work it out from AWS documentation
nautilus rules --init              # a commented nautilus.yaml, to change how facts are judged
nautilus schema schema.json        # set the schema, rebuild all layers
nautilus observe claims.jsonl      # one claim per line, add --key to sign them
nautilus keygen ann.key            # make a signing key
nautilus trust ann 3f9c...         # give a public key a vote
nautilus distrust ann              # take it away again
nautilus surface Harrow
nautilus context Harrow            # the same, ready to give to an agent
nautilus parked build              # what too few voices have backed so far
nautilus similar build             # pairs that may be one thing in other words
nautilus dig Harrow --depth 2
nautilus due Harrow                # facts that need confirming again
nautilus struck Harrow             # what turned out never to have been true
nautilus as-of Harrow 1850 --known-at 2025-06
nautilus as-of bucket 2026-02 --given "key=leaked"
nautilus pattern bucket            # what it seems to depend on
nautilus recall Harrow --by builder       # context, noting who was shown it
nautilus outcome REF --hurt --by builder  # say what came of it
nautilus log Harrow                # what was decided and why, add --check to verify it
nautilus credibility               # who tends to be right, and what that casts doubt on
```

The store is `~/.nautilus`, or set `NAUTILUS_STORE`.

## Not in this version

- **Extraction in the store.** Claims arrive structured. `nautilus ask` gets them out of prose with
  a model, which can still miss things or misread them. It can't invent a quote.
- **Judging sources.** How votes are weighed is a placeholder, as described above.
- **Checking independence.** Observers count as one voice only if they share a session or
  cite the same source. Three copies of one model under three names, citing nothing, count as three
  and will make the same mistake together, so name observers by what makes them differ.
- **Entity resolution.** Names match after case and spacing are folded. Use
  spiritwriter's `CanonicalRegistry` first if yours need more.

See [docs/design.md](docs/design.md) for the reasoning and the open questions.

## License

Apache 2.0.
