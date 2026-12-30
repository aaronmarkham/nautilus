# Changelog

## [0.2.0] - unreleased

### Added
- `Attribute.quorum`: how many distinct observers must agree before a value is
  replaced or ended. New verdict `pending`, new `closed_by` value `withdrawn`.
- `Attribute.fresh_for`: how many days a sighting stays good, or `"evergreen"`.
  Fresh sightings of an existing fact count as votes for it. `Nautilus.due` and
  `nautilus due` list facts that need confirming again.

- `Look` and `survey`: compare one observer's passes under different assumptions, and
  separate what is core from what is conditional, with the smallest conditions that
  explain it. Facts are recorded with the state they were seen in (`Claim.given`), and
  `as_of(given=...)` asks about one. `Nautilus.pattern` reads what they seem to depend on.
- `Attribute.framings`: how many different framings a fact must hold in to be core.

- `Attribute.resistance`: a well-supported fact takes more votes to sink, more than half
  its fresh backers by default. It applies to replacing, ending and striking.
- `Attribute.bare_denial`: a denial with no source counts for half a vote by default, and
  denials alone need a quorum of distinct sources to sink or strike anything. Observers
  citing the same source are one voice. Denials of an old value now count toward a rival that
  has its own quorum. These rules are a placeholder; docs/design.md points to better models.
- `Survey.claims(source=...)` says what the looks were taken at.
- `Claim.session` and `Claim.task`. Everyone in a session is one voice, and agreement that
  all came from one task is marked (`Fact.shared_task`). A session can be a spiritwriter
  trace ref.
- Signed claims: `Claim.signed(key)`, `Schema(signers=...)`, `nautilus keygen`, `nautilus
  trust`, `nautilus distrust` and `nautilus observe --key`. Once any signer is trusted, only their claims get a
  vote. The rest are kept and marked unverified. `Report.unverified` lists them.
- `credibility`, `Nautilus.credibility` and `nautilus credibility`: how reliable each observer
  has been lately, and how likely each value is. Both facts and observers can change over time.
  Advice only: the layers don't depend on it.
- `Fact.voices`: like `agreement`, but people citing one source count once.
- `nautilus log --check --since REF` checks that a ref you kept is still in the log. A line that
  was cut short is moved aside, and the log goes on.
- `Nautilus.share` and `Nautilus.fetch` pass claims between stores, through a `Folder` or any
  spiritwriter network backend. `Signer.about` limits a key to some places.
- Learnings: `Attribute.kind` shows a value to agents as a decision, convention, instruction or
  preference, and marks it while only one voice has it. `Nautilus.parked` lists those.
- `Claim.same_as` says two wordings mean the same, and is voted on. `Nautilus.similar` suggests
  pairs. The `wording` normalizer ignores differences that hardly ever matter.
- A log of every decision (`Nautilus.log`, `nautilus log`), and of what was recalled and
  whether it helped (`recall`, `outcome`). `credibility` learns from the outcomes.
- `Nautilus.context` and `nautilus context`: what is current, ready to give to an agent.
- Sealed facts say what replaced them (`replaced_by`) and whose votes sank them
  (`closed_by_whom`).
- `Claim(never=True)` corrects the record. What was never true leaves the layers, and
  what it buried comes back. `Nautilus.struck` and `nautilus struck` list it, and
  `Fact.doubted_by` marks a correction still short of the votes it needs.
- `nautilus ask`: works out an answer from AWS documentation. Facts need a quote that is on the
  page, pages that disagree are read again, and the answer cites the facts.
- `nautilus-live`, an app for the terminal in Go: ask, watch it being worked out, and look around
  in what was found. It draws from the log alone, so it can watch any store.
- `nautilus.yaml` beside a store changes quorum, freshness and the rest without code, for all keys, a
  pattern or one key. `nautilus rules` shows what is in force. `nautilus-live --feed` takes `--rules`,
  and uses a new temporary store unless you name one with `--store`. `NAUTILUS_STORE` doesn't count there.
- The library can ask: a question at the desk becomes a new shell, with its answer. And it can play
  a shell back, in the round or flat, from every event in its log.
- `nautilus-live --library`: the store in a browser, as shells and the books they came from, with old
  editions beside newer ones.
- Every claim in the Everest and S3 stories has a page to read and a line from it. A claim fed in with a
  `quote` can have a `note` as well, and the library shows both when it has no copy of the page.
- `nautilus refresh`: fetch the pages behind a subject again, and read only those that changed.
- `nautilus observe --live` and `nautilus-live --feed`: record claims one at a time and watch them.
- The log has every claim as it arrives (`said`, or a `claims_recorded` event if nothing came of
  it). Changes say which spell of a fact they are about (`since`), and strikes which ones they
  took off the record (`took`). A strike is no longer logged again when a later claim moves
  when the fact would have ended.

### Changed
- Needs spiritwriter 0.12.5. Conditions, disputes, denials and sessions use its own
  `qualifiers`, `status` and `session` instead of our stand-ins. An older spiritwriter can't
  read shards written this way. Older claims still open, signed ones included.
- **Behaviour change:** the quorum defaults to 2, where one claim used to be
  enough. Declare `quorum=1` for attributes with a single source. Existing stores
  rebuild their layers when next opened.

### Fixed
- Reading a place while another process wrote to it could say nothing was recorded there.
- Agents given our shards through spiritwriter lost conditions and dispute flags, and read
  denials as claims. The value of the atom now says so. The layer digest no longer shows.
- Text is folded until it stops changing, so odd punctuation can no longer make an
  entity unreadable.
- Claims with values of the wrong type, such as `"ended": "false"`, are refused.
- Values cannot forge lines or hide text in printed output.
- A store that is already open picks up a migration made by another process.

## [0.1.0] - 2026-12-26

First cut: claims ledger, reconciliation run, chained layers, `as_of` with two
clocks, and the `nautilus` command.
