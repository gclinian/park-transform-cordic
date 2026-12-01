"""Numbers that remember where they come from.

A claim computes its numbers from files under ``results/`` (and
``docs/figures``, ``params``). Every value it reads is a :class:`Val`: a float
that carries the set of ``(file, column)`` pairs it was read from, and keeps
that set through arithmetic (a ratio of two areas carries both areas'
sources). When a claim formats a number, :func:`tag` wraps the printed text
in a marker that names the source, so the rendered sentence can link each
number to the file it comes from:

* one source file: the number links to that file;
* several files (a value derived from more than one table): the number links
  to the claim's entry in the report's appendix, which lists every file and
  column the claim read.

``plain`` drops the markers (the text of a claim as the summary README and
``claims.csv`` print it); ``markdown`` turns them into relative links from
the document being written.
"""
from __future__ import annotations

import os
import re
from contextlib import contextmanager
from dataclasses import dataclass, field

OPEN, SEP, CLOSE = "⟦", "‖", "⟧"
TAG_RE = re.compile(f"{OPEN}(.*?){SEP}(.*?){CLOSE}", re.S)

REPORT = "report/REPORT.md"


class Val(float):
    """A float with the ``(file, column)`` pairs it was computed from.

    ``derived`` is true once the value combines two read values (a ratio, a
    difference, a fit): a ratio of two measured areas is derived from measured
    values, not itself a measurement. Scaling by a plain number (a unit
    conversion, a percentage) keeps the flag as it was.
    """

    src: frozenset
    derived: bool

    def __new__(cls, x, src=(), derived=False):
        o = float.__new__(cls, x)
        o.src = frozenset(src)
        o.derived = bool(derived)
        return o

    def _op(self, other, f, swap=False):
        a, b = (float(other), float(self)) if swap else (float(self), float(other))
        both = isinstance(other, Val)
        return Val(f(a, b), self.src | getattr(other, "src", frozenset()),
                   self.derived or both or getattr(other, "derived", False))

    def __add__(self, o): return self._op(o, float.__add__)
    def __radd__(self, o): return self._op(o, float.__add__, True)
    def __sub__(self, o): return self._op(o, float.__sub__)
    def __rsub__(self, o): return self._op(o, float.__sub__, True)
    def __mul__(self, o): return self._op(o, float.__mul__)
    def __rmul__(self, o): return self._op(o, float.__mul__, True)
    def __truediv__(self, o): return self._op(o, float.__truediv__)
    def __rtruediv__(self, o): return self._op(o, float.__truediv__, True)
    def __pow__(self, o): return self._op(o, float.__pow__)
    def __neg__(self): return Val(-float(self), self.src, self.derived)
    def __abs__(self): return Val(abs(float(self)), self.src, self.derived)
    def __reduce__(self): return (Val, (float(self), tuple(self.src), self.derived))


def sources_of(*xs) -> frozenset:
    out = frozenset()
    for x in xs:
        out |= getattr(x, "src", frozenset())
    return out


@dataclass
class Recorder:
    """The numbers one claim printed, with their sources, in order."""

    claim_id: str = ""
    numbers: list[tuple[str, frozenset]] = field(default_factory=list)
    derived: list[bool] = field(default_factory=list)       # per number: combined from several read values


_REC: list[Recorder] = []


@contextmanager
def recording(claim_id: str):
    rec = Recorder(claim_id)
    _REC.append(rec)
    try:
        yield rec
    finally:
        _REC.pop()


def current_claim() -> str:
    return _REC[-1].claim_id if _REC else ""


def tag(text: str, src, derived: bool = False) -> str:
    """``text`` marked with its source (a set of (file, column) pairs, or one
    file name); ``derived`` when the number combines several read values."""
    if isinstance(src, str):
        src = frozenset({(src, "")})
    src = frozenset(src or ())
    if not src:
        return text
    if _REC:
        _REC[-1].numbers.append((text, src))
        _REC[-1].derived.append(bool(derived))
    files = sorted({f for f, _ in src})
    href = files[0] if len(files) == 1 else f"#claim-{current_claim()}"
    return f"{OPEN}{text}{SEP}{href}{CLOSE}"


def fmt(x, text: str) -> str:
    """Tag ``text`` (the formatted ``x``) with ``x``'s sources, if it has any."""
    return tag(text, getattr(x, "src", None), getattr(x, "derived", False))


def plain(s: str) -> str:
    return TAG_RE.sub(lambda m: m.group(1), s)


def hrefs(s: str) -> list[str]:
    return [m.group(2) for m in TAG_RE.finditer(s)]


UNIT_TEXT = [(re.compile(r"um\^2"), "µm²"), (re.compile(r"(?<=\d) uW\b"), " µW"),
             (re.compile(r"(?<=\d) us\b"), " µs")]


def pretty(s: str) -> str:
    """Units as a Markdown reader expects them (µm², µW, µs)."""
    for rx, rep in UNIT_TEXT:
        s = rx.sub(rep, s)
    return s


def link_target(href: str, doc: str) -> str:
    """``href`` (repository-relative file, or ``#claim-...`` anchor of the
    report) as a link from the document ``doc`` (repository-relative)."""
    base = os.path.dirname(doc)
    if href.startswith("#"):
        if doc == REPORT:
            return href
        return os.path.relpath(REPORT, base or ".") + href
    return os.path.relpath(href, base or ".")


def markdown(s: str, doc: str) -> str:
    """Markers turned into Markdown links relative to ``doc``."""
    def rep(m):
        return f"[{pretty(m.group(1))}]({link_target(m.group(2), doc)})"
    return TAG_RE.sub(rep, s)
