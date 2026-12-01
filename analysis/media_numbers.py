"""Numbers of the shareable images and the post drafts, taken from the claims.

The text drawn into ``docs/media`` and written into the drafts under
``social/`` is written as templates. A number is never typed into a template:
it is a placeholder ``{claim_id:key|style}`` that names a claim of
``report/claims.py`` (or ``report/claims_report.py``), one of the named values
that claim computes from the files under ``results/``, and a style that says
how to print it. The same placeholder prints the same value in English and in
Traditional Chinese (``5.8 million`` and ``580 萬``).

Every resolved number is wrapped in the provenance markers of
``report/provenance.py`` (``⟦printed‖claim:key|style⟧``); ``plain`` drops them
for the image or the post, and the checks use them to show that every number
resolves to a claim. Digits outside a marker are allowed only where
``ALLOWED`` names them with the reason they are not a result (configuration
names, contract constants, the library name, thread numbering, placeholders).

This module also counts what the platforms count: X's weighted length (a link
counts 23, a CJK character 2) and words for the LinkedIn drafts.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from report.provenance import CLOSE, OPEN, SEP, TAG_RE, plain  # noqa: F401  (plain re-exported)

LANGS = ("en", "zh")
PLACEHOLDER = re.compile(r"\{([a-z][\w.]*):(\w+)\|(\w+)\}")
MINUS = "−"


def _signed(v: float, d: int) -> str:
    s = f"{v:.{d}f}"
    return s.replace("-", MINUS) if v < 0 else "+" + s


def _sci(v: float) -> str:
    """1.602e-04 printed as 1.602e-4 (the claims' three decimals, no padded exponent)."""
    m, e = f"{v:.3e}".split("e")
    return f"{m}e{int(e)}".replace("-", MINUS)


def _big(v: float, lang: str) -> str:
    if lang == "zh":
        w = v / 1e4
        return f"{w:,.0f} 萬" if w >= 100 else f"{w:.1f} 萬"
    return f"{v / 1e6:.1f} million" if v >= 1e6 else f"{v:,.0f}"


# style: (English, Traditional Chinese), both written (not spoken) forms
STYLES = {
    "area": (lambda v: f"{v:,.0f} µm²", lambda v: f"{v:,.0f} µm²"),
    "areak": (lambda v: f"{v:,.0f}", lambda v: f"{v:,.0f}"),
    "int": (lambda v: f"{v:,.0f}", lambda v: f"{v:,.0f}"),
    "big": (lambda v: _big(v, "en"), lambda v: _big(v, "zh")),
    "pct1": (lambda v: f"{v:.1f} %", lambda v: f"{v:.1f}%"),
    "apct1": (lambda v: f"{abs(v):.1f} %", lambda v: f"{abs(v):.1f}%"),
    "spct1": (lambda v: f"{_signed(v, 1)} %", lambda v: f"{_signed(v, 1)}%"),
    "x1": (lambda v: f"{v:.1f}×", lambda v: f"{v:.1f} 倍"),
    "x2": (lambda v: f"{v:.2f}×", lambda v: f"{v:.2f} 倍"),
    "f2": (lambda v: f"{v:.2f}", lambda v: f"{v:.2f}"),
    "ns3": (lambda v: f"{v:.3f} ns", lambda v: f"{v:.3f} ns"),
    "ns1": (lambda v: f"{v:.1f} ns", lambda v: f"{v:.1f} ns"),
    "pj1": (lambda v: f"{v:.1f} pJ", lambda v: f"{v:.1f} pJ"),
    "pj2": (lambda v: f"{v:.2f} pJ", lambda v: f"{v:.2f} pJ"),
    "deg4": (lambda v: f"{v:.4f}°", lambda v: f"{v:.4f}°"),
    "udeg": (lambda v: f"{v:.1f} microdegrees", lambda v: f"{v:.1f} 微度"),
    "pu": (lambda v: f"{v:g} p.u.", lambda v: f"{v:g} p.u."),
    "sci": (lambda v: f"{_sci(v)} p.u.", lambda v: f"{_sci(v)} p.u."),
    "khz": (lambda v: f"{v:g} kHz", lambda v: f"{v:g} kHz"),
    "cyc": (lambda v: f"{v:.0f} cycles", lambda v: f"{v:.0f} 個週期"),
}
NAME_STYLE = "name"


class TemplateError(ValueError):
    """A template names an unknown claim, key or style, or prints an empty list."""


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
            if lang == "zh":
                return "、".join(v)
            return v[0] if len(v) == 1 else ", ".join(v[:-1]) + " and " + v[-1]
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
        cid, rest = m.group(2).split(":", 1)
        key, style = rest.split("|", 1)
        out.append((m.group(1), cid, key, style))
    return out


def placeholder_claims(template: str) -> list[str]:
    return [m.group(1) for m in PLACEHOLDER.finditer(template)]


# ------------------------------------------------------------ stray digits

# Digits allowed outside a number marker, each with the reason it is not a result.
ALLOWED = [
    (r"\b(?:lut|fold|pipe|rfold|rpipe)\d+(?:u\d+)?\b", "configuration names (params/manifest.json)"),
    (r"\bfloat64\b", "the name of the float oracle's type"),
    (r"\bSAED ?32(?: nm)?\b|\b32 nm\b|\b32 奈米", "the name of the standard-cell library"),
    (r"\b16-bit\b|\b16 位元", "the contract word width (SPEC.md 1)"),
    (r"\bN = 14\b", "the brief's default iteration count (SPEC.md 2)"),
    (r"\bUNROLL > 1\b", "the unrolled configurations (params/manifest.json: unroll)"),
    (r"^\d+/\d+(?= )", "thread numbering at the start of a post"),
    (r"\[[A-Z][A-Z ,'/-]*\]", "placeholders the student fills in"),
]
ALLOWED_RE = [(re.compile(p, re.M), why) for p, why in ALLOWED]


def stray_numbers(marked: str, extra: tuple = ()) -> list[str]:
    """Digits of ``marked`` outside number markers and the allowed patterns."""
    t = TAG_RE.sub(" ", marked)
    for rx, _ in ALLOWED_RE + [(re.compile(p, re.M), "") for p in extra]:
        t = rx.sub(" ", t)
    return re.findall(r"[^\s]{0,25}\d[^\s]{0,25}", t)


# ------------------------------------------------------- platform counting

URL_RE = re.compile(r"https?://\S+|\b(?:github\.com|www\.)\S+")
X_LIMIT = 280
X_URL_WEIGHT = 23
# twitter-text 3: code points in these ranges weigh 1, every other weighs 2
_X_LIGHT = ((0, 4351), (8192, 8205), (8208, 8223), (8242, 8247))


def x_length(text: str) -> int:
    """Length of a post as X counts it: every link 23, each code point in the
    light ranges 1 (Latin, digits, common punctuation), every other code point
    2 (CJK characters and punctuation, most symbols)."""
    t = plain(text)
    n = 0
    for m in URL_RE.finditer(t):
        n += X_URL_WEIGHT
    t = URL_RE.sub("", t)
    for ch in t:
        cp = ord(ch)
        n += 1 if any(a <= cp <= b for a, b in _X_LIGHT) else 2
    return n


_CJK = re.compile(r"[㐀-鿿豈-﫿]")


def words(text: str, lang: str) -> float:
    """Words of a post. English: whitespace-separated tokens. Traditional
    Chinese: every Latin token counts one word and every two CJK characters
    count one word (the usual ratio of Chinese characters to English words)."""
    t = plain(text)
    if lang == "en":
        return float(len([w for w in t.split() if re.search(r"\w", w)]))
    cjk = len(_CJK.findall(t))
    latin = len(re.findall(r"[A-Za-z0-9][\w.,%×/+-]*", _CJK.sub(" ", t)))
    return cjk / 2 + latin


HASHTAG_RE = re.compile(r"(?<![\w#])#\w+")
# emoji and pictographs (an emoji string is a run of these)
EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF☀-➿️]")
