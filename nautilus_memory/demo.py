"""Harrow: a field, then a settlement, then a town."""

from __future__ import annotations

import tempfile

import click

from nautilus_memory import Attribute, Claim, Schema, Substitution, Nautilus

SCHEMA = Schema(
    attributes={
        "population": Attribute(holds="one", normalize="number"),
        # Only the survey reports these, so one observer has to be enough.
        "land use": Attribute(holds="one", quorum=1),
        "has": Attribute(holds="many", quorum=1),
    },
    substitutions=(Substitution("Mill Lane", "Station Road"),),
)


def _c(key, value, at, observer="survey", **kw):
    return Claim("Harrow", key, value, at, observer, **kw)


CLAIMS = [
    _c("has", "a river ford", "1600"),
    _c("land use", "field", "1600"),
    _c("has", "a wooden fort", "1720"),
    _c("land use", "settlement", "1720"),
    _c("population", "200", "1720"),
    _c("has", "a wooden fort", "1810", ended=True),
    _c("has", "a market", "1810"),
    _c("has", "a market on Mill Lane", "1815"),
    _c("land use", "town", "1890"),
    _c("population", "5000", "1890"),
    # A second observer agrees, so 200 can finally sink.
    _c("population", "5,000", "1895", "census"),
    # Neither of these should add a layer.
    _c("has", "a market on Station Road", "1901", "gazetteer"),
    _c("has", "A river ford.", "1901", "gazetteer"),
    # Someone misread a map, then took it back. This one leaves no layer.
    _c("has", "a castle", "1750", "gazetteer"),
    _c("has", "a castle", "1750", "gazetteer", never=True),
    # Two observers, same moment, different answers.
    _c("population", "5200", "1901", "gazetteer"),
    _c("population", "6100", "1901", "census"),
]


def run() -> None:
    with tempfile.TemporaryDirectory() as root:
        shell = Nautilus(root, SCHEMA)
        report = shell.observe(CLAIMS)
        click.echo("Verdicts")
        for v in report.verdicts:
            verb = "was never" if v.claim.never else "ended" if v.claim.ended else "is"
            click.echo(f"  {v.kind.value:<13}{v.claim.at}  {v.claim.key} {verb} {v.claim.value}")
        click.echo("\nDigging down")
        for layer in shell.dig("Harrow"):
            click.echo(f"\n[layer {layer.depth}] {layer.text()}")
        click.echo("\nNever true, so not in any layer")
        for s in shell.struck("Harrow"):
            click.echo(f"  {s.key}: {s.value}, taken back by {' and '.join(s.struck_by)}")
        for year in ("1905", "1892", "1850", "1650"):
            answer = shell.as_of("Harrow", year)
            click.echo(f"\n{answer.text()}\n  ({answer.reads} shards read)")
