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
  explain it. `Claim.given`, `Fact.given` and `as_of(given=...)` keep and query them.

### Changed
- **Behaviour change:** the quorum defaults to 2, where one claim used to be
  enough. Declare `quorum=1` for attributes with a single source. Existing stores
  rebuild their layers when next opened.

## [0.1.0] - 2026-12-26

First cut: claims ledger, reconciliation run, chained layers, `as_of` with two
clocks, and the `nautilus` command.
