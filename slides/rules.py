"""The rules the deck must keep, checked on the committed files.

The deck is read back with python-pptx, not taken from the build, so the
checks see what PowerPoint will open:

* it opens, is 16:9, and every slide has a title and speaker notes;
* every text box's text fits its box when set in Arial's widths (Liberation
  Sans), which are wider than Calibri's, at a line height of 1.25;
* no shape lies outside the slide and no two shapes overlap;
* no text is smaller than 16 pt, and every font is the deck font;
* the narration of each slide fits its time budget at 140 words per minute
  (English) and 240 syllables per minute (Chinese), the budgets add up to at
  most 8 min 8 s, and the whole narration takes at most 9 min 30 s even for a
  slower speaker (120 words or 200 syllables per minute);
* every number in the slide text and the notes resolves to a claim: it is
  printed from a named value of a claim that holds, and no other digit
  appears except the constants and names listed in ALLOWED;
* placeholders for the team are marked ([TEAM ...], [MEMBER ...]) and drawn
  in the placeholder colour, and no other bracket or to-do word is left;
* every picture is embedded at 96 to 400 pixels per inch of its box, without
  stretching, with its alternative text; the robot animation is an animated
  GIF, and no figure prints text below 16 pt.
"""
from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path

from PIL import Image

from report.claims import by_id, context_from_files, evaluate
from report.provenance import TAG_RE, plain
from slides.layout import (CHECK_LINE_SPACING, DECK_FONT, PLACEHOLDER_INK, SLIDE_H, SLIDE_W, Para, Run, Shape,
                           check_family, font_file, measure)
from slides.numbers import (SPM_ZH, SPM_ZH_SLOW, WPM_EN, WPM_EN_SLOW, markers, render_value, seconds_en,
                            seconds_zh)

MIN_PT = 16.0
MIN_PPI, MAX_PPI = 96.0, 400.0
EMU = 914400.0

# Digits allowed outside a number marker, each with the reason it is not a measurement.
ALLOWED = [
    (r"\b(?:lut|fold|pipe|rfold|rpipe)\d+(?:u\d+)?\b", "configuration names (params/manifest.json)"),
    (r"\brq[12]\.[\w.]+", "claim ids of report/claims.py"),
    (r"\bfloat64\b", "the name of the float oracle's type"),
    (r"\bSAED ?32(?: nm)?\b", "the name of the standard-cell library"),
    (r"\bClaude (?:Fable 5\.2|Opus 5\.5)\b", "model names of the AI-usage statement"),
    (r"\b16-bit\b|\b16 位元|\b14 fractional bits\b", "contract word widths (SPEC.md 1, docs/DESIGN.md 3)"),
    (r"\b16 x 18\b", "the multiplier operand widths (docs/DESIGN.md 3.2)"),
    (r"\bN = 14\b", "the brief's default iteration count (SPEC.md 2)"),
    (r"\bII = (?:1|N \+ 1|C \+ 1)\b", "the contract's II formulas (docs/DESIGN.md 3.6, 9.1)"),
    (r"\bUNROLL (?:1|2|14)\b", "UNROLL values named by the claim statements (params/manifest.json)"),
    (r"\b65,536\b", "the number of 16-bit angle codes (SPEC.md 3)"),
    (r"\b45 (?:degrees?|度)", "the brief's lift angle (SPEC.md 4)"),
    (r"\[\d+\](?:, \[\d+\])*", "citations of docs/references.md"),
    (r"\[(?:TEAM|MEMBER)[^\]]*\]", "placeholders the team fills in"),
]
ALLOWED_RE = [(re.compile(p), why) for p, why in ALLOWED]
TODO_RE = re.compile(r"\b(?:TODO|TBD|FIXME|XXX|lorem)\b", re.I)
BRACKET_RE = re.compile(r"\[[^\]]*\]")
PLACEHOLDER_RE = re.compile(r"\[(?:TEAM|MEMBER)[^\]]*\]")
CITATION_RE = re.compile(r"^\[\d+\]$")


def stray_numbers(marked: str) -> list[str]:
    """Digits of ``marked`` outside number markers and the allowed patterns."""
    t = TAG_RE.sub(" ", marked)
    for rx, _ in ALLOWED_RE:
        t = rx.sub(" ", t)
    return re.findall(r"[^\s]{0,25}\d[^\s]{0,25}", t)


def bad_brackets(text: str) -> list[str]:
    out = []
    for m in BRACKET_RE.finditer(text):
        b = m.group(0)
        if CITATION_RE.match(b) or PLACEHOLDER_RE.fullmatch(b):
            continue
        out.append(b)
    return out + TODO_RE.findall(text)


def _shape_from_pptx(sh) -> Shape:
    paras = []
    for p in sh.text_frame.paragraphs:
        runs = [Run(r.text, r.font.size.pt if r.font.size else 0.0, bool(r.font.bold),
                    str(r.font.color.rgb) if r.font.color and r.font.color.type is not None else "")
                for r in p.runs]
        sb = p.space_before.pt if p.space_before is not None else 0.0
        paras.append(Para(runs or [Run("", 0.0)], space_before=sb))
    box = (sh.left / EMU, sh.top / EMU, sh.width / EMU, sh.height / EMU)
    return Shape("text", sh.name, box, paras)


def _overlap(a, b) -> float:
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return w * h if w > 1e-6 and h > 1e-6 else 0.0


def check_layout(prs) -> list[str]:
    """Bounds, overlaps, fonts, fit, titles and notes of an opened deck."""
    from slides.build_slides import TOTAL_LIMIT_S  # noqa: F401  (documented limit lives there)
    bad = []
    if abs(prs.slide_width / EMU - SLIDE_W) > 0.01 or abs(prs.slide_height / EMU - SLIDE_H) > 0.01:
        bad.append(f"slide size {prs.slide_width / EMU:.3f} x {prs.slide_height / EMU:.3f} in is not 16:9")
    fam = check_family()
    for n, slide in enumerate(prs.slides, 1):
        title = slide.shapes.title
        if title is None or not title.text_frame.text.strip():
            bad.append(f"slide {n}: no title")
        if not slide.has_notes_slide or not slide.notes_slide.notes_text_frame.text.strip():
            bad.append(f"slide {n}: no speaker notes")
        boxes = []
        for sh in slide.shapes:
            box = (sh.left / EMU, sh.top / EMU, sh.width / EMU, sh.height / EMU)
            if box[0] < -1e-6 or box[1] < -1e-6 or box[0] + box[2] > SLIDE_W + 1e-6 or box[1] + box[3] > SLIDE_H + 1e-6:
                bad.append(f"slide {n}: {sh.name} lies outside the slide {tuple(round(v, 3) for v in box)}")
            for other_name, ob in boxes:
                if _overlap(box, ob) > 0:
                    bad.append(f"slide {n}: {sh.name} overlaps {other_name}")
            boxes.append((sh.name, box))
            if sh.has_text_frame:
                s = _shape_from_pptx(sh)
                for p in s.paras:
                    for r in p.runs:
                        if r.plain.strip() and r.size < MIN_PT:
                            bad.append(f"slide {n}: {sh.name}: text at {r.size} pt < {MIN_PT} pt: {r.plain[:40]!r}")
                for p in sh.text_frame.paragraphs:
                    for r in p.runs:
                        if r.text.strip() and r.font.name != DECK_FONT:
                            bad.append(f"slide {n}: {sh.name}: font {r.font.name} is not {DECK_FONT}")
                f = measure(s, fam, CHECK_LINE_SPACING)
                if not f.fits:
                    bad.append(f"slide {n}: {sh.name}: text does not fit its box in {fam} widths: "
                               f"{f.lines} lines, {f.height_in:.2f} of {f.avail_h_in:.2f} in high, widest line "
                               f"{f.width_in:.2f} of {f.avail_w_in:.2f} in")
                for p in sh.text_frame.paragraphs:
                    for r in p.runs:
                        for m in PLACEHOLDER_RE.finditer(r.text):
                            col = str(r.font.color.rgb) if r.font.color and r.font.color.type is not None else ""
                            if m.group(0) != r.text or col != PLACEHOLDER_INK:
                                bad.append(f"slide {n}: placeholder {m.group(0)} is not a run of its own in the "
                                           f"placeholder colour")
            if sh.shape_type == 13:     # picture
                im = Image.open(io.BytesIO(sh.image.blob))
                ppi = im.size[0] / box[2]
                if not MIN_PPI <= ppi <= MAX_PPI:
                    bad.append(f"slide {n}: {sh.name}: {im.size[0]} px over {box[2]:.2f} in = {ppi:.0f} px/in, "
                               f"outside {MIN_PPI:g} to {MAX_PPI:g}")
                ratio = (im.size[0] / im.size[1]) / (box[2] / box[3])
                if abs(ratio - 1) > 0.01:
                    bad.append(f"slide {n}: {sh.name}: picture stretched by {ratio:.3f}")
    return bad


def check_description(desc: dict, prs, R: dict, root: Path) -> list[str]:
    """The deck equals its description; every number resolves to a claim;
    timings, placeholders, references."""
    from slides.build_slides import BUDGET_LIMIT_S, TOTAL_LIMIT_S, reference_entries
    from slides.layout import notes_text
    bad = []
    slides = desc["slides"]
    if len(slides) != len(prs.slides):
        return [f"the description has {len(slides)} slides, the deck {len(prs.slides)}"]
    total_en = total_zh = 0.0
    for d, slide in zip(slides, prs.slides):
        n = d["n"]
        pptx_shapes = {sh.name: sh for sh in slide.shapes}
        texts = []
        for s in d["shapes"]:
            sh = pptx_shapes.get(s["name"])
            if sh is None:
                bad.append(f"slide {n}: shape {s['name']} of the description is not in the deck")
                continue
            if s["kind"] == "picture":
                descr = sh._element.nvPicPr.cNvPr.get("descr", "")
                if not s.get("alt") or descr != s["alt"]:
                    bad.append(f"slide {n}: picture {s['name']} has no alternative text, or not the described one")
                for x in stray_numbers(s.get("alt", "")):
                    bad.append(f"slide {n}: alternative text of {s['name']}: a number that resolves to no claim: "
                               f"{x!r}")
                continue
            marked = "\n".join("".join(r["text"] for r in p["runs"]) for p in s["paras"])
            if sh.text_frame.text != plain(marked).replace("\n", "\n"):
                bad.append(f"slide {n}: {s['name']}: the deck's text differs from the description")
            if s["name"] == "references":
                want = "\n".join(reference_entries(root))
                if plain(marked) != want:
                    bad.append(f"slide {n}: the references differ from docs/references.md")
                continue
            if s["name"] == "page":
                if not re.fullmatch(r"\d+ / \d+", plain(marked)):
                    bad.append(f"slide {n}: page number {plain(marked)!r}")
                continue
            texts.append(("slide", s["name"], marked))
        texts += [("en", "notes_en", d["notes_en"]), ("zh", "notes_zh", d["notes_zh"])]
        for lang, where, marked in texts:
            for printed, cid, key, style in markers(marked):
                if cid not in R:
                    bad.append(f"slide {n}: {where}: {printed!r} names no claim ({cid})")
                    continue
                if not R[cid].holds:
                    bad.append(f"slide {n}: {where}: {printed!r} comes from {cid}, which no longer holds")
                v = R[cid].values.get(key)
                if v is None:
                    bad.append(f"slide {n}: {where}: claim {cid} has no value {key}")
                elif render_value(v, style, lang) != printed:
                    bad.append(f"slide {n}: {where}: {printed!r} is not {cid}:{key} printed as {style} "
                               f"({render_value(v, style, lang)!r})")
            # the team line of the title slide holds names and student numbers, not results
            for s in ([] if where == "team" else stray_numbers(marked)):
                bad.append(f"slide {n}: {where}: a number that resolves to no claim: {s!r}")
            for b in bad_brackets(plain(marked)):
                bad.append(f"slide {n}: {where}: unmarked placeholder or to-do: {b!r}")
        notes = slide.notes_slide.notes_text_frame.text
        from slides.layout import Slide as _S
        want = notes_text(_S(n, d["id"], d["budget_s"], [], d["notes_en"], d["notes_zh"], d["claims"], d["basis"]))
        if notes != want:
            bad.append(f"slide {n}: the speaker notes differ from the description")
        if not notes.startswith(f"Time budget: {d['budget_s']} s."):
            bad.append(f"slide {n}: the notes do not start with the time budget")
        t_en, t_zh = seconds_en(d["notes_en"]), seconds_zh(d["notes_zh"])
        total_en += t_en
        total_zh += t_zh
        if t_en > d["budget_s"] + 1e-9:
            bad.append(f"slide {n}: the narration takes about {t_en:.1f} s at {WPM_EN} words per minute, over its "
                       f"budget of {d['budget_s']} s")
        if t_zh > d["budget_s"] + 1e-9:
            bad.append(f"slide {n}: the Chinese narration takes about {t_zh:.1f} s at {SPM_ZH} syllables per minute, "
                       f"over its budget of {d['budget_s']} s")
        for cid, phrase in d["basis"].items():
            st = R[cid].claim.statement if cid in R else None
            if not st or phrase not in st:
                bad.append(f"slide {n}: relies on {cid} stating {phrase!r}; it now states {st!r}")
    budgets = sum(d["budget_s"] for d in slides)
    if budgets > BUDGET_LIMIT_S:
        bad.append(f"the time budgets add up to {budgets} s, over {BUDGET_LIMIT_S} s")
    slow_en, slow_zh = total_en * WPM_EN / WPM_EN_SLOW, total_zh * SPM_ZH / SPM_ZH_SLOW
    if slow_en > TOTAL_LIMIT_S:
        bad.append(f"the English narration takes {slow_en:.0f} s at {WPM_EN_SLOW} words per minute, over "
                   f"{TOTAL_LIMIT_S} s")
    if slow_zh > TOTAL_LIMIT_S:
        bad.append(f"the Chinese narration takes about {slow_zh:.0f} s at {SPM_ZH_SLOW} syllables per minute, over "
                   f"{TOTAL_LIMIT_S} s")
    return bad


def check_glyphs(desc: dict) -> list[str]:
    """Every character of the deck exists in Calibri's metric twin, Carlito
    (so PowerPoint needs no fallback font)."""
    p = font_file("Carlito")
    if p is None:
        return []
    from fontTools.ttLib import TTFont
    cmap = TTFont(str(p)).getBestCmap()
    chars = set()
    for d in desc["slides"]:
        for s in d["shapes"]:
            for para in s["paras"]:
                for r in para["runs"]:
                    chars |= set(plain(r["text"]))
        chars |= set(plain(d["notes_en"]))
    missing = sorted(c for c in chars if c.strip() and ord(c) not in cmap)
    return [f"characters without a glyph in Calibri / Carlito: {''.join(missing)}"] if missing else []


def check_figures(root: Path, rel: str) -> list[str]:
    bad = []
    with open(root / rel, newline="") as fh:
        for r in csv.DictReader(fh):
            t = r["smallest_text_pt"]
            if t.replace(".", "", 1).isdigit() and float(t) < MIN_PT:
                bad.append(f"{r['figure']}: text at {t} pt")
            if r["figure"].endswith(".gif"):
                im = Image.open(root / r["figure"])
                if getattr(im, "n_frames", 1) < 2:
                    bad.append(f"{r['figure']}: not animated")
    return bad


def check_deck(root: Path) -> list[str]:
    """Every rule, on the committed deck and description."""
    from pptx import Presentation

    from slides.build_slides import DECK, DESCRIPTION, FIGURES
    try:
        prs = Presentation(str(root / DECK))
    except Exception as e:      # noqa: BLE001 - any failure to open is the finding
        return [f"{DECK} does not open with python-pptx: {e}"]
    desc = json.loads((root / DESCRIPTION).read_text())
    R = by_id(evaluate(context_from_files(root), strict=False))
    return (check_layout(prs) + check_description(desc, prs, R, root) + check_glyphs(desc)
            + check_figures(root, FIGURES))
