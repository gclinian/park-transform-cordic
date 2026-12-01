"""Numbers of the slides and the narration, taken from the registry of claims.

Slide text and notes are written as templates. A number is never typed into
a template: it is a placeholder ``{claim_id:key|style}`` that names a claim of
``report/claims.py`` (or ``report/claims_report.py``), one of the named
values that claim computes from the files under ``results/``, and a style
that says how to print it. The same placeholder prints differently on a
slide (``17,568 µm²``), in the English narration (``17.6 thousand square
micrometres``) and in the Traditional Chinese narration (``1.76 萬平方微米``),
so the three always say the same number.

Every resolved number is wrapped in the provenance markers of
``report/provenance.py`` (``⟦printed‖claim:key|style⟧``); ``plain`` drops
them for the deck, and the checks use them to show that every number in a
slide or a note resolves to a claim.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from report.provenance import CLOSE, OPEN, SEP, TAG_RE, plain  # noqa: F401  (plain re-exported)

LANGS = ("slide", "en", "zh")

PLACEHOLDER = re.compile(r"\{([a-z][\w.]*):(\w+)\|(\w+)\}")


def _trim(x: float, d: int) -> str:
    """``x`` with at most ``d`` decimals, trailing zeros dropped (spoken form)."""
    s = f"{x:.{d}f}"
    return s.rstrip("0").rstrip(".") if "." in s else s


def _wan(x: float) -> str:
    """``x`` in units of 萬 (ten thousand), as Taiwanese speakers count, to
    about three significant digits (580 萬, 92 萬, 1.76 萬)."""
    w = x / 1e4
    d = 0 if w >= 100 else (1 if w >= 10 else 2)
    return f"{_trim(w, d) if d else f'{w:,.0f}'} 萬"


def _big_en(x: float) -> str:
    if x >= 1e6:
        return f"{x / 1e6:.1f} million"
    if x >= 1e4:
        return f"{x / 1e3:,.0f} thousand"
    return f"{x:,.0f}"


# style: (on a slide, spoken in English, spoken in Traditional Chinese)
STYLES = {
    "area": (lambda v: f"{v:,.0f} µm²", lambda v: f"{v / 1e3:.1f} thousand square micrometres",
             lambda v: f"{v / 1e4:.2f} 萬平方微米"),
    "areak": (lambda v: f"{v:,.0f}", lambda v: f"{v / 1e3:.1f} thousand", lambda v: f"{v / 1e4:.2f} 萬"),
    "pct1": (lambda v: f"{v:.1f} %", lambda v: f"{v:.1f} percent", lambda v: f"百分之 {v:.1f}"),
    "pct2": (lambda v: f"{v:.2f} %", lambda v: f"{v:.2f} percent", lambda v: f"百分之 {v:.2f}"),
    "apct1": (lambda v: f"{abs(v):.1f} %", lambda v: f"{abs(v):.1f} percent", lambda v: f"百分之 {abs(v):.1f}"),
    "x2": (lambda v: f"×{v:.2f}", lambda v: f"{v:.2f} times", lambda v: f"{v:.2f} 倍"),
    "x1": (lambda v: f"×{v:.1f}", lambda v: f"{v:.1f} times", lambda v: f"{v:.1f} 倍"),
    "t1": (lambda v: f"{v:.1f} times", lambda v: f"{v:.1f} times", lambda v: f"{v:.1f} 倍"),
    "t0": (lambda v: f"{v:,.0f} times", lambda v: f"{v:,.0f} times", lambda v: f"{v:,.0f} 倍"),
    "f1": (lambda v: f"{v:.1f}", lambda v: f"{v:.1f}", lambda v: f"{v:.1f}"),
    "f2": (lambda v: f"{v:.2f}", lambda v: f"{v:.2f}", lambda v: f"{v:.2f}"),
    "int": (lambda v: f"{v:,.0f}", lambda v: f"{v:,.0f}", lambda v: f"{v:,.0f}"),
    "big": (lambda v: f"{v:,.0f}", _big_en, lambda v: _wan(v)),
    "rate": (lambda v: f"{v:,.0f}", lambda v: f"{v:,.0f}", lambda v: _wan(v)),
    "ns3": (lambda v: f"{v:.3f} ns", lambda v: f"{_trim(v, 3)} nanoseconds", lambda v: f"{_trim(v, 3)} 奈秒"),
    "ns1": (lambda v: f"{v:.1f} ns", lambda v: f"{v:.1f} nanoseconds", lambda v: f"{v:.1f} 奈秒"),
    "pj2": (lambda v: f"{v:.2f} pJ", lambda v: f"{v:.1f} picojoules", lambda v: f"{v:.1f} 皮焦耳"),
    "uw2": (lambda v: f"{v:.2f} µW", lambda v: f"{v:.1f} microwatts", lambda v: f"{v:.1f} 微瓦"),
    "ps1": (lambda v: f"{v:.1f} ps", lambda v: f"{v:.1f} picoseconds", lambda v: f"{v:.1f} 皮秒"),
    "ps0": (lambda v: f"{v:.0f} ps", lambda v: f"{v:.0f} picosecond" + ("" if round(v) == 1 else "s"),
            lambda v: f"{v:.0f} 皮秒"),
    "khz": (lambda v: f"{v:g} kHz", lambda v: f"{v:g} kilohertz", lambda v: f"{v:g} 千赫"),
    "mhz": (lambda v: f"{v:g} MHz", lambda v: f"{v:g} megahertz", lambda v: f"{v:g} MHz"),
    "khz0": (lambda v: f"{v:,.0f} kHz", lambda v: f"{v:,.0f} kilohertz", lambda v: f"{v:,.0f} 千赫"),
    "us": (lambda v: f"{v:g} µs", lambda v: f"{v:g} microseconds", lambda v: f"{v:g} 微秒"),
    "pu": (lambda v: f"{v:g} p.u.", lambda v: f"{v:g} per unit", lambda v: f"{v:g} 標么值"),
    "deg4": (lambda v: f"{v:.4f}°", lambda v: f"{v:.3f} degrees", lambda v: f"{v:.3f} 度"),
    "udeg": (lambda v: f"{v:.1f} microdegrees", lambda v: f"{v:.0f} microdegrees", lambda v: f"{v:.0f} 微度"),
    "bits": (lambda v: f"{v:.0f} bits", lambda v: f"{v:.0f} bits", lambda v: f"{v:.0f} 位元"),
}
# values that are names (configuration names, or a list of them), printed as written
NAME_STYLE = "name"


class TemplateError(ValueError):
    """A template names an unknown claim, key or style."""


@dataclass
class Number:
    """One number as printed, and where it comes from."""

    printed: str
    claim: str
    key: str
    style: str
    lang: str
    value: float
    sources: tuple
    derived: bool = False     # combines several read values (report.provenance.Val.derived)


def render_value(v, style: str, lang: str) -> str:
    if style == NAME_STYLE:
        if isinstance(v, (list, tuple)):
            if not v:
                raise TemplateError("an empty list of names: the sentence that prints it no longer holds")
            from report.claims import names
            return names(v) if lang != "zh" else "、".join(v)
        return str(v)
    if style not in STYLES:
        raise TemplateError(f"unknown style {style}")
    return STYLES[style][LANGS.index(lang)](float(v))


def resolve(template: str, results: dict, lang: str, numbers: list | None = None) -> str:
    """``template`` with every placeholder replaced by the marked, printed
    value of its claim. ``results`` maps claim id to an evaluated Result;
    ``numbers`` collects a :class:`Number` per printed number."""
    def rep(m):
        cid, key, style = m.groups()
        if cid not in results:
            raise TemplateError(f"unknown claim {cid} in {template!r}")
        vals = results[cid].values
        if key not in vals:
            raise TemplateError(f"claim {cid} has no value {key!r} (it has {sorted(vals)})")
        v = vals[key]
        text = render_value(v, style, lang)
        if style == NAME_STYLE:
            return text
        if numbers is not None:
            numbers.append(Number(text, cid, key, style, lang, float(v), tuple(sorted(getattr(v, "src", ()))),
                                  bool(getattr(v, "derived", False))))
        return f"{OPEN}{text}{SEP}{cid}:{key}|{style}{CLOSE}"
    out = PLACEHOLDER.sub(rep, template)
    if re.search(r"\{[a-z][\w.]*:", out):
        raise TemplateError(f"unresolved placeholder in {template!r}")
    return out


def markers(marked: str) -> list[tuple[str, str, str, str]]:
    """(printed, claim, key, style) of every marker in a marked string."""
    out = []
    for m in TAG_RE.finditer(marked):
        ref = m.group(2)
        cid, rest = ref.split(":", 1)
        key, style = rest.split("|", 1)
        out.append((m.group(1), cid, key, style))
    return out


# ------------------------------------------------------------- spoken time

WPM_EN = 140            # the speaking rate each slide's English narration must fit its budget at
SPM_ZH = 240            # syllables per minute each slide's Chinese narration must fit its budget at
WPM_EN_SLOW = 120       # a slower speaker (a second language, slide changes): the whole narration must still fit
SPM_ZH_SLOW = 200
_CJK = re.compile(r"[㐀-鿿豈-﫿]")
_DIGITS = re.compile(r"\d")


def spoken_words(text: str) -> float:
    """Words as spoken: a number takes longer than one word ("17.6" is
    "seventeen point six"), so a token with digits counts 1 + digits / 2
    (+1 for a decimal point)."""
    n = 0.0
    for tok in plain(text).split():
        d = len(_DIGITS.findall(tok))
        if d:
            n += 1 + d // 2 + (1 if re.search(r"\d\.\d", tok) else 0)
        elif re.search(r"\w", tok):
            n += 1
    return n


def seconds_en(text: str) -> float:
    return spoken_words(text) / WPM_EN * 60.0


def syllables_zh(text: str) -> float:
    """Spoken syllables of a Chinese text: one per character, about 1.5 per
    digit, two per Latin word (lut256, RTL, CORDIC are read as letters or
    names)."""
    t = plain(text)
    n = float(len(_CJK.findall(t)))
    for tok in re.findall(r"[A-Za-z][A-Za-z0-9_]*|\d[\d,]*(?:\.\d+)?", t):
        if tok[0].isdigit():
            digits = len(_DIGITS.findall(tok))
            n += math.ceil(1.5 * digits) + (1 if "." in tok else 0)
        else:
            n += 2 + len(_DIGITS.findall(tok)) // 2
    return n


def seconds_zh(text: str) -> float:
    return syllables_zh(text) / SPM_ZH * 60.0
