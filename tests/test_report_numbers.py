"""No copied number in the deliverables.

Every number of report/REPORT.md, the README and the measured blocks of
docs/related_work.md comes from a claim of report/claims.py. The text written
by hand (the report template, the README outside its generated blocks, the
captions of report/build.py) may contain only constants of the brief and of
the design contract, listed below with the reason each is allowed; and in the
rendered files every number with a unit outside a table either links to its
source or is one of those constants. No EDA tool is needed.
"""
from __future__ import annotations

import re

import pytest

from analysis.sources import ROOT
from report import build

# Constants of the brief (SPEC.md) and the design contract (docs/DESIGN.md),
# names and identifiers. Each pattern is removed before the remaining text is
# searched for digits.
ALLOWED = [
    (r"\b(?:lut|fold|pipe|rfold|rpipe)\d+(?:u\d+)?\b", "configuration names (params/manifest.json)"),
    (r"\b(?:float64|SAED ?32(?:/28)?(?: nm)?|SAED32|Q2\.14|Q2\.16|Q2\.22|Q3\.22)\b", "names of formats and the library"),
    (r"\bClaude (?:Fable 5\.2|Opus 5\.5)\b", "model names of the AI-usage statement"),
    (r"\bPython 3\.12\b", "the Python version requirements.txt is pinned for"),
    (r"\b(?:16|18|24|25)-bit\b", "contract word widths (DESIGN.md 3, 9.2)"),
    (r"\b(?:14|16|22) fractional bits\b", "contract fraction widths (DESIGN.md 3)"),
    (r"\b16 x 18\b", "the multiplier operand widths (DESIGN.md 3.2)"),
    (r"2\^(?:24|−i|M)\b", "contract constants and symbols (DESIGN.md 3.3, 3.5)"),
    (r"\b(?:N|C) \+ [124]\b", "contract cycle formulas (DESIGN.md 3.6, 9.3)"),
    (r"\bII (?:is|=) (?:1|C \+ 1|N \+ 1)\b", "contract II formulas (DESIGN.md 3.6, 9.3)"),
    (r"\b(?:UNROLL|HOLD_COEF) = [01]\b", "parameter values named in the contract (DESIGN.md 4, 9)"),
    (r"\bN = 14\b", "the brief's default iteration count (SPEC.md 2)"),
    (r"\b65,536\b", "the number of 16-bit angle codes (SPEC.md 3)"),
    (r"\b0\.01 p\.u\.", "the brief's accuracy target (SPEC.md 3)"),
    (r"\b(?:sections?|Section|Table|Figure)\s+\d+(?:\s+(?:to|and)\s+\d+)?", "references to sections, tables, figures"),
    (r"\[\d+\]", "citations of docs/references.md"),
    (r"\bPG105\b", "the title of reference [2]"),
    (r"\bnorm <= 1\b", "the brief's accuracy set: vectors of norm at most 1 (SPEC.md 1)"),
    (r"\[MEMBER \d", "placeholders the team fills in"),
    (r"^#+ \d+\.", "section numbers"),
]
ALLOWED_RE = [(re.compile(p, re.M), why) for p, why in ALLOWED]


def strip_markup(text: str) -> str:
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"`[^`\n]*`", " ", text)
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text)            # images
    text = re.sub(r"\]\([^)]*\)", "]", text)                    # link targets
    text = re.sub(r"<[^>]+>", " ", text)
    return text


def stray_numbers(text: str) -> list[str]:
    text = strip_markup(text)
    for rx, _ in ALLOWED_RE:
        text = rx.sub(" ", text)
    return re.findall(r"[^\n]{0,30}\d[^\n]{0,30}", text)


def without_blocks(text: str) -> str:
    return build.BLOCK.sub(lambda m: m.group(1) + m.group(4), text)


def test_the_report_template_holds_no_number_of_its_own():
    t = build.PLACEHOLDER.sub(" ", (ROOT / build.TEMPLATE).read_text())
    assert not stray_numbers(t), stray_numbers(t)


def test_the_readme_holds_no_number_outside_its_generated_blocks():
    t = without_blocks((ROOT / build.README).read_text())
    assert not stray_numbers(t), stray_numbers(t)


def test_the_captions_of_the_builder_hold_no_number_of_their_own():
    from report.claims import context_from_files, evaluate, by_id
    R = by_id(evaluate(context_from_files()))
    caption = build.readme_blocks(R)["five-designs"].split("\n\n", 1)[1]
    for text in (caption, build.MEASURED_LEAD):
        assert not stray_numbers(text), stray_numbers(text)


def test_the_check_finds_a_copied_number():
    assert stray_numbers("lut256 needs 17,568 um^2")
    assert stray_numbers("the five designs close at 1.900 ns")
    assert not stray_numbers("lut256 and fold14 at N = 14, see section 3 and [2]")


UNIT = (r"(?:µm²|um\^2|ns|ps|µs|us|ms|min|h|s|pJ|µW|uW|mW|%|p\.u\.|LSB|MHz|kHz|Hz|deg|microdegree|mA|mV|"
        r"cycles|edges|bits|M transforms/s)")
NUMBER_WITH_UNIT = re.compile(rf"(?<![\w.^−-])[-+−]?\d[\d,]*(?:\.\d+)?(?:e[-+−]?\d+)?\s?{UNIT}(?![\w^²])")


def unlinked_numbers_with_unit(text: str) -> list[str]:
    """Numbers with a unit outside links and tables, after the allowed constants."""
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"`[^`\n]*`", " ", text)
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    text = re.sub(r"!?\[(?:[^\]\[]|\[[^\]]*\])*\]\([^)]*\)", " ", text)   # linked text carries its source
    text = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("|"))  # tables: header links
    for rx, _ in ALLOWED_RE:
        text = rx.sub(" ", text)
    return NUMBER_WITH_UNIT.findall(text)


@pytest.mark.parametrize("rel", [build.REPORT if hasattr(build, "REPORT") else "report/REPORT.md",
                                 build.README, build.RELATED])
def test_no_number_with_a_unit_outside_a_link_in_the_rendered_files(rel):
    text = (ROOT / rel).read_text()
    if rel == build.RELATED:
        # only the generated blocks are ours; the verified citations keep their own numbers
        text = "\n".join(m.group(3) for m in build.BLOCK.finditer(text))
    bad = unlinked_numbers_with_unit(text)
    assert not bad, bad


def test_tables_link_every_numeric_column_header():
    """A number in a table cell carries no link of its own; its column header or its row label does."""
    text = (ROOT / "report/REPORT.md").read_text().split("## Appendix")[0]
    for block in re.findall(r"(?:^\|.*\n)+", text, flags=re.M):
        lines = block.strip().split("\n")
        header = [c.strip() for c in lines[0].strip("|").split("|")]
        for line in lines[2:]:
            cells = [c.strip() for c in line.strip("|").split("|")]
            for h, c in zip(header, cells):
                if re.search(r"\d", re.sub(r"`[^`]*`", "", c)) and "](" not in c:
                    assert "](" in h or "](" in cells[0], (h, cells[0], c)
