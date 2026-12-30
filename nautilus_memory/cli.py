"""``nautilus``: observe, look, dig."""

from __future__ import annotations

import json
import os
import time
from dataclasses import replace
from pathlib import Path

import click
from spiritwriter.fabric.shard import generate_signing_keypair

from nautilus_memory import Attribute, Claim, Schema, Signer, Nautilus, demo, rules
from nautilus_memory.ask import SERVER, AskFailed, Library, ask, pick, refresh
from nautilus_memory.claims import shown, worded
from nautilus_memory.schema import text
from nautilus_memory.share import Folder, IntegrityError, NetworkTimeout, NetworkUnavailable
from nautilus_memory.trust import REMEMBERS

DEFAULT_STORE = Path.home() / ".nautilus"


class _Group(click.Group):
    def invoke(self, ctx):
        try:
            return super().invoke(ctx)
        except KeyError as e:
            raise click.ClickException(f"nothing is recorded about {e.args[0]!r}") from e
        except (ValueError, TypeError, LookupError, IntegrityError, NetworkUnavailable, NetworkTimeout) as e:
            raise click.ClickException(shown(str(e))) from e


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


@main.command("refresh")
@click.argument("entity", nargs=-1, required=True)
@click.option("--check", is_flag=True, help="Only see whether the pages have changed. Uses no model.")
@click.option("--model", default="sonnet", show_default=True, help="Which model Claude Code should use.")
@click.option("--with", "line", envvar="NAUTILUS_MODEL_CMD", metavar="COMMAND", help="Another program to do the reading.")
@click.option("--server", envvar="NAUTILUS_DOCS_MCP", default=SERVER, show_default=True, help="Where the pages are.")
@click.pass_obj
def refresh_command(store, entity, check, model, line, server):
    """Fetch the pages behind ENTITY again, and read those that changed."""
    changed = refresh(Nautilus(store), " ".join(entity), None if check else pick(line, model), lambda: Library(server),
                      tell=lambda said: click.echo(shown(said), err=True))
    click.echo(f"changed: {len(changed)}")


@main.command("ask")
@click.argument("question", nargs=-1, required=True)
@click.option("--pages", default=6, show_default=True, type=click.IntRange(1, 20), help="How many pages to read.")
@click.option("--model", default="sonnet", show_default=True, help="Which model Claude Code should use.")
@click.option("--with", "line", envvar="NAUTILUS_MODEL_CMD", metavar="COMMAND",
              help="Another program to do the reading: a prompt goes in, a reply comes out.")
@click.option("--server", envvar="NAUTILUS_DOCS_MCP", default=SERVER, show_default=True, help="Where to look things up.")
@click.pass_obj
def ask_command(store, question, pages, model, line, server):
    """Look something up in AWS documentation, and work out what is true.

    Every step goes in the log, so nautilus-live can show it as it happens. The
    model is Claude Code if you have it, or else an Anthropic API key.
    """
    out = ask(Nautilus(store), " ".join(question), pick(line, model), pages=pages, library=lambda: Library(server),
              tell=lambda said: click.echo(shown(said), err=True))
    for line in out.text.splitlines():
        click.echo(shown(line))
    for n, f in enumerate(out.facts, 1):
        click.echo(shown(f"[{n}] {f.key}: {f.value}" + (f", when {worded(f.given)}" if f.given else "")
                         + (" (pages disagree)" if f.contested else "") + f": {', '.join(f.observers)}"))
    for what in out.missing:
        click.echo(shown(f"Not settled: {what}"))
    click.echo(shown(f"Kept under {out.entity!r}"), err=True)


@main.command()
@click.argument("schema", type=click.File(encoding="utf-8"))
@click.pass_obj
def schema(store, schema):
    """Set the schema from a JSON file and rebuild every layer under it.

    Trusted signers are kept unless the file lists its own.
    """
    shell, raw = Nautilus(store), json.load(schema)
    new = Schema.from_dict(raw)
    shell.migrate(lambda now: new if "signers" in raw else replace(new, signers=now.signers))
    if both := [k for k in new.attributes if shell.schema.overridden(k)]:
        click.echo(shown(f"note: {rules.FILE} has the last word on {', '.join(sorted(both))}"), err=True)


@main.command()
@click.argument("path", type=click.Path(path_type=Path))
def keygen(path):
    """Make a signing key at PATH and print its public half."""
    seed, public = generate_signing_keypair()
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise click.ClickException(f"{path} already exists") from None
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(seed.hex() + "\n")
    click.echo(public.hex())


@main.command()
@click.argument("name")
@click.argument("public_key")
@click.option("--sessions", is_flag=True, help="This key runs sessions. Count each as a voice.")
@click.option("--about", multiple=True, metavar="PATTERN", help='Only about these places, such as "build*". Repeatable.')
@click.pass_obj
def trust(store, name, public_key, sessions, about):
    """Give NAME a vote when they sign with PUBLIC_KEY.

    From the first one on, claims without a trusted signature get no vote. Run it
    again with a new key to add one. The old key keeps working.
    """
    def change(signers):
        known = signers.get(name)
        signer = Signer((public_key, *(known.keys if known else ())), sessions or bool(known and known.sessions),
                        about or (known.about if known else ("*",)))
        return {**signers, name: signer}

    _set_signers(Nautilus(store), change)


@main.command()
@click.argument("name")
@click.pass_obj
def distrust(store, name):
    """Take NAME off the list. Everything they signed loses its vote.

    Signing stays on, even if nobody is left on the list.
    """
    def change(signers):
        if name not in signers:
            raise click.ClickException(f"{name} is not trusted")
        return {n: s for n, s in signers.items() if n != name}

    _set_signers(Nautilus(store), change)


def _set_signers(shell, change):
    """Changing who has a vote can undo what votes had settled, so say so."""
    on_top = lambda: {(e, f.fact_id) for e in shell.entities() for f in shell.surface(e).facts}
    before = on_top()
    shell.migrate(lambda now: replace(now, signers=change(now.signers or {})))
    after = on_top()
    if after - before:
        click.echo(f"note: {len(after - before)} buried or struck before, now back on the surface, "
                   "because the votes that settled them no longer count")
    if before - after:
        click.echo(f"note: {len(before - after)} no longer on the surface")


@main.command()
@click.argument("claims", type=click.File(encoding="utf-8"))
@click.option("--key", type=click.File(encoding="utf-8"), help="Sign them with this private key.")
@click.option("--live", is_flag=True, help="Record each line as it comes, so that it can be watched. A line may have a \"quote\".")
@click.option("--wait", default=0.0, type=click.FloatRange(0), help="With --live, seconds between lines.")
@click.option("--rules", "rules_file", type=click.Path(path_type=Path, dir_okay=False, exists=True),
              help="Use this rules file from now on. It is copied into the store as nautilus.yaml.")
@click.option("--one", is_flag=True, help="With --live, take it that a key the schema doesn't mention has one right value.")
@click.pass_obj
def observe(store, claims, key, live, wait, rules_file, one):
    """Record claims from a JSONL file, or - for stdin."""
    if rules_file:
        _use_rules(store, rules_file)
    if live:
        return _observe_live(Nautilus(store), claims, key.read().strip() if key else None, wait, one)
    batch = [Claim.from_dict(json.loads(line)) for line in claims if line.strip()]
    report = Nautilus(store).observe(batch, key.read().strip() if key else None)
    for kind, n in sorted(report.counts.items()):
        click.echo(f"{kind}: {n}")
    if report.unverified:
        click.echo(f"note: {len(report.unverified)} without a trusted signature, so recorded without a vote")
    for entity, key in report.undeclared:
        click.echo(shown(f"note: {entity} / {key}") + " holds several values and is not in the schema")


def _use_rules(store, source):
    kept = rules.install(source, store)
    if kept:
        click.echo(shown(f"note: the rules this store had are in {kept}"), err=True)


@main.command("rules")
@click.option("--init", is_flag=True, help="Write a starter file, with every key in the store, that changes nothing yet.")
@click.option("--use", type=click.Path(path_type=Path, dir_okay=False, exists=True), help="Copy this file into the store and apply it.")
@click.pass_obj
def rules_command(store, init, use):
    """How facts are judged here: what is in force, and what nautilus.yaml says.

    Put a nautilus.yaml in the store's folder to change quorum, freshness and so
    on. It applies the next time anything opens the store.
    """
    if use:
        _use_rules(store, use)
    shell = Nautilus(store)
    names = {}
    for e in shell.entities():
        for c in shell.claims(e):
            names.setdefault(text(c.key), c.key)
    keys = [names.get(k, k) for k in sorted({*names, *shell.schema.attributes})]
    path = Path(store) / rules.FILE
    if init:
        try:
            with open(path, "x", encoding="utf-8", newline="\n") as f:
                f.write(rules.starter(shell.schema, keys))
        except FileExistsError:
            raise click.ClickException(shown(f"{path} is there already")) from None
        click.echo(shown(f"wrote {path}"))
        return
    click.echo(shown_lines(rules.show(shell.schema, keys)))
    for name in rules.unused(shell.schema, keys):
        click.echo(shown(f"note: nothing in this store is called {name!r} yet"))
    click.echo(shown(f"* from {path}" if path.exists() else f"There is no {path}. To make one: nautilus rules --init"))


def shown_lines(said):
    return "\n".join(map(shown, said.splitlines()))


def _observe_live(shell, lines, key, wait, one):
    done = 0
    for n, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            d = json.loads(line)
            quote, note = d.pop("quote", None), d.pop("note", None)
            claim = Claim.from_dict(d).stamped()
        except (ValueError, TypeError, AttributeError) as e:
            raise click.ClickException(shown(f"line {n}: {e}")) from None
        if one and text(claim.key) not in {text(k) for k in shell.schema.attributes}:
            shell.migrate(lambda now: replace(now, attributes={**now.attributes, claim.key: Attribute("one")}))
        if quote:
            shell.log.add("facts_quoted", entity=claim.entity, url=claim.source or "", title=claim.observer,
                          quotes=[{"claim": claim.id, "quote": " ".join(str(quote).split())[:400],
                                   **({"note": " ".join(str(note).split())[:400]} if note else {})}])
        shell.observe(claim, key)
        done += 1
        time.sleep(wait)
    click.echo(f"recorded: {done}")


@main.command()
@click.argument("entity")
@click.pass_obj
def surface(store, entity):
    """Everything still true about ENTITY."""
    click.echo(Nautilus(store).surface(entity).text())


@main.command()
@click.argument("entity")
@click.option("--compact", is_flag=True, help="Fewer tokens.")
@click.option("--settled", is_flag=True, help="Leave out what is disputed or has too few voices.")
@click.pass_obj
def context(store, entity, compact, settled):
    """What is current about ENTITY, ready to give to an agent."""
    click.echo(Nautilus(store).context(entity, compact, settled))


@main.command()
@click.argument("entity")
@click.pass_obj
def parked(store, entity):
    """What too few voices have backed so far about ENTITY."""
    facts = Nautilus(store).parked(entity)
    for f in facts:
        click.echo(shown(f"{f.key}: {f.value} (says {' and '.join(f.observers)})"))
    if not facts:
        click.echo("nothing is parked")


@main.command()
@click.argument("entity")
@click.option("--least", type=click.FloatRange(0, 1), default=0.6, show_default=True, help="How alike, at least.")
@click.pass_obj
def similar(store, entity, least):
    """Pairs about ENTITY that may be one thing in different words. Joins nothing."""
    pairs = Nautilus(store).similar(entity, least)
    for s in pairs:
        click.echo(shown(f"{s.score:.2f}  {s.a.key}: {s.a.value}  |  {s.b.value}"
                         + (f"  (careful: {' and '.join(s.doubts)})" if s.doubts else "")))
    if not pairs:
        click.echo("nothing looks alike")


@main.command()
@click.argument("entity")
@click.option("--at", help="Judge freshness as of this time instead of now.")
@click.pass_obj
def due(store, entity, at):
    """What nobody has confirmed about ENTITY within its window."""
    facts = Nautilus(store).due(entity, at)
    for f in facts:
        click.echo(shown(f"{f.key}: {f.value} (last seen {f.last_seen}{', unverified' if f.unverified and not f.agreement else ''})"))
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


@main.command()
@click.argument("entity")
@click.option("--by", required=True, help="Who is asking.")
@click.option("--session", help="Their session.")
@click.option("--compact", is_flag=True, help="Fewer tokens.")
@click.pass_obj
def recall(store, entity, by, session, compact):
    """Like context, but logs who was shown it. Prints a ref for `outcome`."""
    got = Nautilus(store).recall(entity, by, session, compact)
    click.echo(got.text)
    click.echo(f"ref: {got.ref}", err=True)


@main.command()
@click.argument("ref")
@click.option("--helped/--hurt", required=True, default=None, help="Did it help?")
@click.option("--by", required=True, help="Who is saying so.")
@click.option("--about", multiple=True, metavar="KEY[=VALUE]", help="The fact it came down to. Repeatable.")
@click.option("--note", help="What happened.")
@click.pass_obj
def outcome(store, ref, helped, by, about, note):
    """Say whether what was recalled under REF helped."""
    if Nautilus(store).outcome(ref, helped, by, about, note) is None:
        raise click.ClickException("the log could not be written")


@main.command()
@click.argument("entity", required=False)
@click.option("--check", is_flag=True, help="Only say whether the log is intact.")
@click.option("--since", metavar="REF", help="With --check: a ref you kept, which must still be in the log.")
@click.pass_obj
def log(store, entity, check, since):
    """What was decided, and what became of it. All of it, or about ENTITY."""
    book = Nautilus(store).log
    if check:
        if not book.intact(since):
            raise click.ClickException("the log has been changed or cut short")
        events = book.events()
        click.echo("the log is intact")
        if since is not None:
            after = len(events) - 1 - events.index(book.find(since))
            click.echo(f"Everything up to that ref is as it was. {after} came after it, and those it can't vouch for.")
        if events:
            click.echo(f"latest: chain:{events[-1]['run_id']}#{events[-1]['hash']}")
        if since is None:
            click.echo("Someone who rewrote it with care wouldn't show. Keep the latest ref somewhere else and pass "
                       "it next time with --since, to check everything up to it.")
        return
    for e in book.events():
        if entity and text(e.get("entity", "")) != text(entity):
            continue
        for line in _told(e):
            click.echo(shown(f"{e['ts'][:19]}  {line}"))


_ASKED = {  # what nautilus ask says about its work
    "ask_started": lambda e: f"asked: {e['question']}",
    "ask_searched": lambda e: f"searched {e['phrase']!r}: {len(e['found'])} pages",
    "ask_chose": lambda e: f"chose {len(e['pages'])} pages to read",
    "page_read": lambda e: f"read {e['title']} ({e['url']})",
    "page_checked": lambda e: f"{e['title']}: " + (f"could not be fetched, {e['why']}" if "why" in e
                                                   else "there is a newer edition" if e["changed"] else "the same as before"),
    "page_failed": lambda e: f"could not use {e['title']}: {e['why']}",
    "facts_quoted": lambda e: f"{len(e['quotes'])} facts quoted from {e['title']}"
                              + (f", {len(e['refused'])} refused" if e.get("refused") else ""),
    "facts_found": lambda e: f"{len(e['quotes'])} facts found on {e['title']} again",
    "ask_settling": lambda e: f"pages disagree about {', '.join(e['keys'])}",
    "ask_answered": lambda e: "answered: " + " ".join(line["text"] for line in e["lines"]),
    "ask_failed": lambda e: f"stopped: {e['why']}",
}


def _told(e):
    name = lambda f: f"{e['entity']} / {f['key']}: {f['value']}" + (
        f", when {worded(tuple(f['given'].items()))}" if f.get("given") else "")
    if e["type"] == "rules_changed":
        yield (f"{e['file']} changed" if e.get("file") else "the rules or the schema changed") + ", and every layer was rebuilt"
    elif e["type"] == "claims_fetched":
        yield f"{e['new']} claims fetched" + (f" from {e['publisher']}" if e["publisher"] else "")
    elif e["type"] == "log_mended":
        yield f"the log was cut short here, and the broken line was moved to {e['moved_to']}"
    elif e["type"] == "shard_resolved":
        yield f"{e['resolved_by']} was shown {e['entity']}"
    elif e["type"] == "memory_outcome":
        what = ", ".join(name(f) for f in e["facts"]) or e["entity"]
        yield f"{e['agent_id']} says it {'helped' if e['helped'] else 'did not help'}: {what}" + (
            f" ({e['note']})" if e.get("note") else "")
    elif e["type"] in _ASKED:
        yield _ASKED[e["type"]](e)
    elif e["type"] == "claims_recorded":
        for c in e["said"]:
            verb = "says this was never true:" if c.get("never") else "says this ended:" if c.get("ended") else "says"
            yield f"{c['who']} {verb} {name(c)}. Nothing changed" + (f" ({c['verdict']})" if c.get("verdict") else "")
    for c in e.get("changes", ()):
        more = f", {c['why']}" + (f" by {c['replaced_by']}" if c.get("replaced_by") else "") if c.get("why") else ""
        yield f"{c['what']}  {name(c)}{more}" + (f", says {' and '.join(c['who'])}" if c.get("who") else "")


@main.command()
@click.option("--remembers", default=str(REMEMBERS), show_default=True, metavar="DAYS",
              help="Days until a track record has mostly faded, or 'evergreen'.")
@click.pass_obj
def credibility(store, remembers):
    """How reliable each observer seems, and where that disagrees with the surface.

    Advice only. Nothing on record changes.
    """
    shell = Nautilus(store)
    scored = shell.credibility(int(remembers) if remembers.isdigit() else remembers)
    click.echo(scored.text())
    on_top = [(e, f, scored.belief(e, f.key, f.canonical, f.given))
              for e in shell.entities() for f in shell.surface(e).facts]
    for title, rows in (("Disputed, and how likely each side looks", [r for r in on_top if r[1].contested and r[2] is not None]),
                        ("Settled, but looks unlikely", [r for r in on_top if not r[1].contested and r[2] is not None and r[2] < 0.5])):
        if rows:
            click.echo(f"\n{title}")
            for e, f, odds in rows:
                when = f", when {worded(f.given)}" if f.given else ""
                click.echo("  " + shown(f"{e} / {f.key}: {f.value}{when} ({odds:.2f})"))


def _carrier(where):
    if not where.startswith("s3://"):
        return Folder(where)
    from spiritwriter.fabric.backends.s3 import S3Backend, S3Config

    bucket, _, prefix = where[len("s3://"):].partition("/")
    return S3Backend(S3Config(bucket=bucket, prefix=prefix))


@main.command()
@click.argument("where")
@click.argument("entities", nargs=-1)
@click.option("--as", "publisher", default="", help="Who is sharing.")
@click.pass_obj
def share(store, where, entities, publisher):
    """Put claims at WHERE, a shared folder or s3://bucket/prefix. All, or about ENTITIES."""
    click.echo(Nautilus(store).share(_carrier(where), entities or None, publisher))


@main.command()
@click.argument("where")
@click.argument("refs", nargs=-1)
@click.option("--about", multiple=True, metavar="ENTITY", help="Only about this. Repeatable.")
@click.option("--unsigned", is_flag=True, help="Give everyone fetched a vote. Only without signers.")
@click.pass_obj
def fetch(store, where, refs, about, unsigned):
    """Add claims from WHERE. From a folder, everything shared there unless REFS are given."""
    shell, carrier = Nautilus(store), _carrier(where)
    if not refs and not isinstance(carrier, Folder):
        raise click.ClickException("give the ref that `nautilus share` printed")
    got, skipped = [], 0
    for ref in refs:
        got.append(shell.fetch(carrier, ref, about or None, unsigned))
    if not refs:
        if shell.schema.signers is None and not unsigned:
            raise click.ClickException("this store trusts no one in particular. Run `nautilus trust` first, "
                                       "or pass --unsigned to give everyone fetched a vote")
        found = carrier.manifests()
        if not found:
            raise click.ClickException(f"nothing has been shared at {where!r}")
        for ref in found:  # one that is damaged, or something else, must not hold up the rest
            try:
                got.append(shell.fetch(carrier, ref, about or None, unsigned))
            except (IntegrityError, ValueError, LookupError):
                skipped += 1
    click.echo(f"{sum(len(g.new) for g in got)} new")
    for what, n in (("without a trusted signature, so recorded without a vote", sum(len(g.unverified) for g in got)),
                    ("listed but not there yet", len({i for g in got for i in g.missing})),
                    ("refused, as they were damaged, not claims or unusable", len({i for g in got for i in g.refused})),
                    ("lists skipped, as they were damaged or not of claims", skipped)):
        if n:
            click.echo(f"note: {n} {what}")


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
