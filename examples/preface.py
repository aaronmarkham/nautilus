"""The lead-in every example page opens with: what Nautilus is, and why there is a shell.

Each page has its own last line, which says what the shell is about to be used for.
"""

from __future__ import annotations

import math

BODY, EACH = 130, 64
GROW = math.log(3) / 360  # the shell triples in width each turn, as on the pages below it


def _r(a: float) -> float:
    return 300 * math.exp(-GROW * a)


def _at(a: float, r: float | None = None) -> tuple[float, float]:
    t = math.radians(a + 20)
    r = _r(a) if r is None else r
    return r * math.cos(t), -r * math.sin(t)


def _p(q: tuple[float, float]) -> str:
    return f"{q[0]:.1f} {q[1]:.1f}"


def _arc(a: float, b: float, off: float = 0) -> str:
    n = max(2, math.ceil(abs(b - a) / 5))
    return "L".join(_p(_at(x, _r(x + off))) for x in (a + (b - a) * i / n for i in range(n + 1)))


def _wall(a: float, out: bool = False) -> str:
    return f"Q{_p(_at(a + 14, (_r(a) + _r(a + 360)) / 2))} {_p(_at(a, _r(a) if out else _r(a + 360)))}"


def _cell(a: float, b: float) -> str:
    return f"M{_arc(a, b)}{_wall(b)}L{_arc(b, a, 360)}{_wall(a, True) if a else ''}Z"


def _shell() -> str:
    """One open chamber and three sealed ones, named for what they hold."""
    def label(a: float, size: int, *lines: str, cls: str = "", f: float = .5) -> str:
        x, y = _at(a, _r(a + 360) + (_r(a) - _r(a + 360)) * f)
        return "".join(f'<text{cls} x="{x:.0f}" y="{y + (i - (len(lines) - 1) / 2) * size * 1.05 + size * .3:.0f}" '
                       f'font-size="{size}">{t}</text>' for i, t in enumerate(lines))

    rim = [_at(a) for a in range(0, 361, 4)]
    x, y = [q[0] for q in rim], [q[1] for q in rim]
    box = f"{min(x) - 6:.0f} {min(y) - 6:.0f} {max(x) - min(x) + 12:.0f} {max(y) - min(y) + 12:.0f}"
    ends = [BODY + i * EACH for i in range(4)]
    sealed = "".join(f'<path class="old" d="{_cell(a, b)}"/>' for a, b in zip(ends, ends[1:]))
    old = ' class="was"'
    return (f'<svg viewBox="{box}" role="img" aria-label="A nautilus shell. The large open chamber holds what is true now. '
            f'Behind it, sealed chambers hold what was true before, and before that.">'
            f'<path class="coil" d="M{_arc(ends[-1], 1000)}"/>{sealed}<path class="open" d="{_cell(0, BODY)}"/>'
            + label(64, 44, "True now") + label(ends[0] + 35, 28, "True", "before", cls=old)
            + label(ends[1] + 34, 24, "Before", "that", cls=old) + label(ends[2] + 33, 19, "Older", "still", cls=old)
            + "</svg>")


CSS = """<style>
.pre{display:grid;gap:8px 40px;align-items:center;padding-block:clamp(20px,3vw,36px);margin-bottom:clamp(14px,2vw,24px);border-bottom:1px solid var(--soft)}
@media(min-width:680px){.pre{grid-template-columns:minmax(0,1.5fr) minmax(0,1fr)}}
.pre .name{font:400 clamp(32px,4.6vw,46px)/1.06 "Instrument Serif",Georgia,serif;color:var(--ink);margin:0 0 12px;max-width:none;text-wrap:balance}
.pre p{font-size:17px;line-height:1.5;margin:0 0 10px;max-width:58ch;color:var(--body)}.pre b{color:var(--ink)}.pre .next{color:var(--ink);font-weight:600;margin:0}
.pre svg{display:block;width:100%;max-width:330px;height:auto;margin:0 auto}
@media(max-width:679px){.pre svg{max-width:250px;margin-top:8px}}
.pre path{stroke:var(--wall);stroke-width:2;stroke-linejoin:round}.pre .coil{fill:none;opacity:.35}.pre .old{fill:var(--pearl)}.pre .open{fill:var(--now)}
.pre text{font-family:"Instrument Serif",Georgia,serif;text-anchor:middle;fill:var(--on-now)}.pre .was{fill:var(--ink)}
</style>"""


def preface(then: str) -> str:
    return f"""{CSS}
<section class="pre" aria-label="What Nautilus is">
<div><p class="name">Nautilus is a memory that grows like a shell</p>
<p>It gives AI agents somewhere to keep facts, and it stores them in layers.</p>
<p>A real nautilus lives in the outermost chamber of its shell. As it grows, it builds a bigger one and <b>seals the old chamber behind it</b>. The old chambers are still there, further in.</p>
<p>Facts work the same way here. What\u2019s still true stays in the open chamber, however old it is. When something is replaced, it gets sealed in a chamber behind. Nothing is deleted, but the further back you look, the more walls you go through.</p>
<p class="next">{then}</p></div>
{_shell()}
</section>"""
