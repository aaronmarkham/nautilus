# Changelog

## [0.2.0] - unreleased

### Added
- `Attribute.quorum`: how many distinct observers must agree before a value is
  replaced or ended. New verdict `pending`, new `closed_by` value `withdrawn`.

### Changed
- **Behaviour change:** the quorum defaults to 2, where one claim used to be
  enough. Declare `quorum=1` for attributes with a single source. Existing stores
  rebuild their layers when next opened.

## [0.1.0] - 2026-12-26

First cut: claims ledger, reconciliation run, chained layers, `as_of` with two
clocks, and the `nautilus` command.
