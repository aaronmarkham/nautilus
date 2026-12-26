"""``nautilus``: observe, look, dig."""

from __future__ import annotations

import json
from pathlib import Path

import click

from nautilus_memory import Claim, Schema, Nautilus, demo
from nautilus_memory.claims import shown

DEFAULT_STORE = Path.home() / ".nautilus"


class _Group(click.Group):
    def invoke(self, ctx):
        try:
            return super().invoke(ctx)
        except KeyError as e:
            raise click.ClickException(f"nothing is recorded about {e.args[0]!r}") from e
        except (ValueError, TypeError, LookupError) as e:
            raise click.ClickException(str(e)) from e


@click.group(cls=_Group)
@click.option("--store", type=click.Path(path_type=Path), envvar="NAUTILUS_STORE",
              default=DEFAULT_STORE, show_default=True)
@click.pass_context
def main(ctx, store):
    """Layered memory. What is still true stays on the surface."""
    ctx.obj = store


@main.command("demo")
def demo_command():
    """Watch a field become a town. Uses a temporary store."""
    demo.run()


@main.command()
@click.argument("schema", type=click.File(encoding="utf-8"))
@click.pass_obj
def schema(store, schema):
    """Set the schema from a JSON file and rebuild every layer under it."""
    Nautilus(store).migrate(Schema.from_dict(json.load(schema)))


@main.command()
@click.argument("claims", type=click.File(encoding="utf-8"))
@click.pass_obj
def observe(store, claims):
    """Record claims from a JSONL file, or - for stdin."""
    batch = [Claim.from_dict(json.loads(line)) for line in claims if line.strip()]
    report = Nautilus(store).observe(batch)
    for kind, n in sorted(report.counts.items()):
        click.echo(f"{kind}: {n}")
    for entity, key in report.undeclared:
        click.echo(shown(f"note: {entity} / {key}") + " holds several values and is not in the schema")


@main.command()
@click.argument("entity")
@click.pass_obj
def surface(store, entity):
    """Everything still true about ENTITY."""
    click.echo(Nautilus(store).surface(entity).text())


@main.command()
@click.argument("entity")
@click.option("--compact", is_flag=True, help="Fewer tokens.")
@click.pass_obj
def context(store, entity, compact):
    """What is current about ENTITY, ready to give to an agent."""
    click.echo(Nautilus(store).context(entity, compact))


@main.command()
@click.argument("entity")
@click.option("--at", help="Judge freshness as of this time instead of now.")
@click.pass_obj
def due(store, entity, at):
    """What nobody has confirmed about ENTITY within its window."""
    facts = Nautilus(store).due(entity, at)
    for f in facts:
        click.echo(shown(f"{f.key}: {f.value} (last seen {f.last_seen})"))
    if not facts:
        click.echo("nothing is due a check")


@main.command()
@click.argument("entity")
@click.option("--depth", type=click.IntRange(min=0), help="Stop after this many layers.")
@click.pass_obj
def dig(store, entity, depth):
    """Go down through what used to be true."""
    for layer in Nautilus(store).dig(entity, depth):
        click.echo(f"[layer {layer.depth}] {layer.text()}")


@main.command()
@click.argument("entity")
@click.pass_obj
def struck(store, entity):
    """What was on record about ENTITY but was never true."""
    gone = Nautilus(store).struck(entity)
    for s in gone:
        click.echo(shown(f"{s.key}: {s.value}, claimed for {s.start} by {' and '.join(s.claimed_by)}, "
                         f"struck by {' and '.join(s.struck_by)}"))
    if not gone:
        click.echo("nothing has been struck from the record")


@main.command()
@click.argument("entity")
@click.option("--at", help="Read the states as they stood at this time.")
@click.pass_obj
def pattern(store, entity, at):
    """What ENTITY's recorded states seem to depend on."""
    click.echo(Nautilus(store).pattern(entity, at).text() or "nothing is recorded under conditions")


@main.command("as-of")
@click.argument("entity")
@click.argument("at")
@click.option("--known-at", help="Use only what had been observed by this time.")
@click.option("--given", multiple=True, metavar="NAME=VALUE",
              help="Suppose this, and show only what holds. Repeatable.")
@click.pass_obj
def as_of(store, entity, at, known_at, given):
    """What was true about ENTITY at a given time."""
    if any("=" not in g for g in given):
        raise click.BadParameter("write it as NAME=VALUE", param_hint="--given")
    supposed = tuple(tuple(g.split("=", 1)) for g in given) or None
    answer = Nautilus(store).as_of(entity, at, known_at, supposed)
    click.echo(answer.text())
    click.echo(f"({answer.reads} shards read)")


if __name__ == "__main__":
    main()
