#!/usr/bin/env python3
"""Build the narrated deck slides/park_transform.pptx from the registry of claims.

    python -m slides.build_slides            write the deck and everything made with it
    python -m slides.build_slides --check    fail if a rule is broken or a committed file is stale

(``make slides`` and ``make slides-check``.) No EDA tool is needed.

What it writes, all from one layout description (``slides/layout.py``):

* ``slides/park_transform.pptx``: 16:9, one idea per slide, speaker notes
  with the narration and its time budget on every slide;
* ``slides/preview/slide_NN.png``: every slide drawn with PIL from the same
  description, to look at without PowerPoint;
* ``slides/script.md`` and ``slides/script_zh.md``: the narration with
  timings, in English and in Traditional Chinese (Taiwan), drafts for the
  students to make their own;
* ``slides/figures/``: the figures, drawn for the slide (``slides/figures.py``);
* ``slides/deck.json``: the description itself, every number still marked
  with its claim; ``slides/numbers.csv``: every number of the slides and the
  narration with its claim, value, kind, stage and source file and column;
  ``slides/figures.csv``: what each figure shows and reads.

Every number comes from a claim of report/claims.py evaluated on the
committed results; a claim whose statement no longer holds, or whose
statement a slide relied on and that has since changed, stops the build.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from analysis.sources import ROOT  # noqa: E402
from report.claims import ClaimFailure, by_id, context_from_files, evaluate, number_record  # noqa: E402
from report.provenance import plain  # noqa: E402
from slides import content as C  # noqa: E402
from slides import figures as F  # noqa: E402
from slides.layout import (INK, INK_2, PLACEHOLDER_INK, Para, Run, Shape, Slide, notes_text,  # noqa: E402
                           preview_family, render_preview, write_pptx)
from slides.numbers import SPM_ZH, WPM_EN, Number, markers, resolve, seconds_en, seconds_zh  # noqa: E402

DECK = "slides/park_transform.pptx"
PREVIEW_DIR = "slides/preview"
FIG_DIR = "slides/figures"
SCRIPT = "slides/script.md"
SCRIPT_ZH = "slides/script_zh.md"
DESCRIPTION = "slides/deck.json"
NUMBERS = "slides/numbers.csv"
FIGURES = "slides/figures.csv"
REFERENCES = "docs/references.md"

TOTAL_LIMIT_S = 570          # 9 min 30 s of narration at 140 words per minute (course limit 10 min)

# geometry (inches) of a 13.333 x 7.5 in slide
TITLE_BOX = (0.5, 0.25, 12.333, 1.2)
FIG_BOX = (0.5, 1.5, 12.333, 3.6)
TEXT_BOX = (0.5, 5.15, 12.333, 1.6)
FOOTER_BOX = (0.5, 6.8, 11.2, 0.65)
PAGE_BOX = (11.8, 7.0, 1.033, 0.45)
TITLE_PT, BODY_PT, SMALL_PT = 28, 20, 16

PLACEHOLDER_RE = re.compile(r"\[(?:TEAM|MEMBER)[^\]]*\]")


class BasisChanged(RuntimeError):
    """A claim a slide relied on now states something else."""


def runs_of(marked: str, size: float, bold: bool = False, color: str = INK) -> list[Run]:
    """``marked`` as runs, team placeholders in their own colour."""
    out, pos = [], 0
    for m in PLACEHOLDER_RE.finditer(marked):
        if m.start() > pos:
            out.append(Run(marked[pos:m.start()], size, bold, color))
        out.append(Run(m.group(0), size, bold, PLACEHOLDER_INK))
        pos = m.end()
    if pos < len(marked) or not out:
        out.append(Run(marked[pos:], size, bold, color))
    return out


def check_basis(R: dict) -> list[str]:
    bad = []
    for s in C.SLIDES:
        for cid, phrase in s.basis.items():
            st = R[cid].claim.statement if cid in R else None
            if st is None or phrase not in st:
                bad.append(f"slide '{s.id}' relies on claim {cid} stating '{phrase}'; it now states: {st!r}. "
                           f"Reword the slide and its narration, then update its basis.")
    return bad


def reference_entries(root: Path, numbers=C.CITED) -> list[str]:
    """The cited entries of docs/references.md, as printed on the slide:
    markdown and the reading labels removed, the long links left to the file."""
    text = (root / REFERENCES).read_text()
    out = []
    for n in numbers:
        m = re.search(rf"^\[{n}\] (.*?)(?:\n\n|\Z)", text, re.S | re.M)
        if not m:
            raise ValueError(f"{REFERENCES}: no entry [{n}]")
        e = " ".join(m.group(1).split())
        e = e.split("**[")[0].strip()
        e = re.sub(r"\[Online\]\. Available: \S+", "", e)
        e = re.sub(r"\*+", "", e)
        e = re.sub(r"\s+", " ", e).strip().rstrip(".") + "."
        out.append(f"[{n}] {e}")
    return out


# ------------------------------------------------------------------ building

class Build:
    def __init__(self, root: Path):
        self.root = root
        self.ctx = context_from_files(root)
        self.results = evaluate(self.ctx)          # raises ClaimFailure when a claim no longer holds
        self.R = by_id(self.results)
        problems = check_basis(self.R)
        if problems:
            raise BasisChanged("\n".join(problems))
        self.files: dict[str, bytes] = {}
        self.numbers: list[tuple[int, str, Number]] = []
        self.fig_rows: list[dict] = []
        self.slides: list[Slide] = []

    def res(self, template: str, lang: str, n: int, where: str) -> str:
        nums: list[Number] = []
        out = resolve(template, self.R, lang, nums)
        self.numbers += [(n, where, x) for x in nums]
        return out

    def figure(self, name: str, box) -> str:
        import matplotlib
        with matplotlib.rc_context():       # the slide style stays inside this figure
            return self._figure(name, box)

    def _figure(self, name: str, box) -> str:
        F.setup_style()
        fx = F.FigCtx(self.ctx, self.R)
        size = (box[2], box[3])
        fn = F.FIGURES[name]
        fig = fn(fx, size, self.root) if name in F.NEEDS_ROOT else fn(fx, size)
        smallest = F.min_font_pt(fig)
        if smallest < F.MIN_FONT_PT:
            raise ValueError(f"figure {name}: text at {smallest} pt, below {F.MIN_FONT_PT} pt")
        rel = f"{FIG_DIR}/{name}.png"
        self.files[rel] = F.save_png(fig)
        self.fig_rows.append({"figure": rel, "drawn_by": f"slides/figures.py: fig_{name}",
                              "size_in": f"{size[0]:.3f} x {size[1]:.3f}", "dpi": F.DPI,
                              "smallest_text_pt": f"{smallest:g}",
                              "claims": " ".join(sorted(fx.claims)) or "none (a diagram)",
                              "reads": "; ".join(sorted({f"{f}: {c}" for f, c in fx.sources}))})
        self._fig_claims = sorted(fx.claims)
        return rel

    def footer(self, n: int, claims: list[str], total: int) -> list[Shape]:
        out = []
        if claims:
            out.append(Shape("text", "footer", FOOTER_BOX, [Para(runs_of(
                "Numbers from report/claims.py: " + ", ".join(claims), SMALL_PT, color=INK_2))], anchor="bottom"))
        out.append(Shape("text", "page", PAGE_BOX, [Para([Run(f"{n} / {total}", SMALL_PT, color=INK_2)],
                                                         align="right")], anchor="bottom"))
        return out

    def build(self) -> None:
        total = len(C.SLIDES)
        for n, st in enumerate(C.SLIDES, 1):
            self._fig_claims = []
            title = self.res(st.title, "slide", n, "title")
            lines = [self.res(t, "slide", n, "text") for t in st.lines]
            notes_en = self.res(st.notes_en, "en", n, "notes_en")
            notes_zh = self.res(st.notes_zh, "zh", n, "notes_zh")
            shapes: list[Shape] = []
            if st.layout == "title":
                shapes.append(Shape("title", "title", (0.5, 1.45, 12.333, 2.0),
                                    [Para(runs_of(title, 36, True))], anchor="bottom"))
                shapes.append(Shape("text", "subtitle", (0.5, 3.65, 12.333, 0.6), [Para(runs_of(lines[0], 24))]))
                shapes.append(Shape("text", "team", (0.5, 4.35, 12.333, 0.95), [Para(runs_of(lines[1], BODY_PT))]))
                shapes.append(Shape("text", "note", (0.5, 5.55, 12.333, 1.0),
                                    [Para(runs_of(lines[2], SMALL_PT, color=INK_2))]))
            else:
                shapes.append(Shape("title", "title", TITLE_BOX, [Para(runs_of(title, TITLE_PT, True))]))
            if st.layout == "wide":
                fig_box = (FIG_BOX[0], FIG_BOX[1], FIG_BOX[2], st.fig_h)
                top = FIG_BOX[1] + st.fig_h + 0.05
                text_box = (TEXT_BOX[0], top, TEXT_BOX[2], TEXT_BOX[1] + TEXT_BOX[3] - top)
                shapes.append(Shape("picture", "figure", fig_box, image=self.figure(st.figure, fig_box),
                                    alt=F.ALT[st.figure]))
                shapes.append(Shape("text", "lines", text_box,
                                    [Para(runs_of(t, BODY_PT), space_before=6) for t in lines]))
            elif st.layout == "robot":
                shapes += self.robot_shapes(lines)
            elif st.layout == "ai":
                shapes += self.ai_shapes()
            elif st.layout == "refs":
                entries = reference_entries(self.root)
                shapes.append(Shape("text", "references", (0.5, 1.5, 12.333, 5.2),
                                    [Para([Run(e, SMALL_PT)], space_before=10) for e in entries]))
                shapes.append(Shape("text", "footer", FOOTER_BOX, [Para([Run(
                    "Full entries in docs/references.md, which marks what the AI agents read; the team's reading: "
                    "previous page.", SMALL_PT, color=INK_2)])], anchor="bottom"))
            face = sorted({cid for t in [title] + lines for _, cid, _, _ in markers(t)} | set(self._fig_claims))
            if st.layout not in ("title", "refs"):
                shapes += self.footer(n, face, total) if st.layout != "ai" else self.footer(n, [], total)
            elif st.layout == "refs":
                shapes += [s for s in self.footer(n, [], total) if s.name == "page"]
            cited = sorted({cid for t in [title] + lines + [notes_en, notes_zh] for _, cid, _, _ in markers(t)}
                           | set(self._fig_claims) | set(st.basis) | set(st.claims))
            self.slides.append(Slide(n, st.id, st.budget_s, shapes, notes_en, notes_zh, cited, dict(st.basis)))

    def robot_shapes(self, lines: list[str]) -> list[Shape]:
        gif, ginfo = F.robot_gif(self.root)
        still, sinfo = F.robot_still(self.root)
        self.files[f"{FIG_DIR}/robot_arm.gif"] = gif
        self.files[f"{FIG_DIR}/robot_still.png"] = still
        gw = 7.8
        gh = gw * ginfo["size_px"][1] / ginfo["size_px"][0]
        sw = 3.6
        sh = sw * sinfo["size_px"][1] / sinfo["size_px"][0]
        for name, info, w in (("robot_arm.gif", ginfo, gw), ("robot_still.png", sinfo, sw)):
            self.fig_rows.append({"figure": f"{FIG_DIR}/{name}", "drawn_by": "slides/figures.py: robot_gif"
                                  if name.endswith("gif") else "slides/figures.py: robot_still",
                                  "size_in": f"{w:.3f} x {w * info['size_px'][1] / info['size_px'][0]:.3f}",
                                  "dpi": f"{info['size_px'][0] / w:.0f}", "smallest_text_pt": "n/a (animation frames)",
                                  "claims": "robot.tracking rq2.loop",
                                  "reads": f"{info['source']}: " + (f"{info['frames']} frames, cropped below the header"
                                                                    if "frames" in info else
                                                                    f"frame {info['frame']}, arm panel")})
        return [Shape("picture", "animation", (0.5, 1.5, gw, gh), image=f"{FIG_DIR}/robot_arm.gif",
                      alt=F.ALT["robot_arm"]),
                Shape("picture", "still", (8.65, 1.5, sw, sh), image=f"{FIG_DIR}/robot_still.png",
                      alt=F.ALT["robot_still"]),
                Shape("text", "animation_caption", (0.5, 1.5 + gh + 0.04, 7.8, 0.45),
                      [Para([Run("Animated in the slide show: the arm and its q-axis current", SMALL_PT,
                                 color=INK_2)])]),
                Shape("text", "still_caption", (8.65, 1.5 + sh + 0.04, 3.9, 0.66),
                      [Para([Run("Still frame for print: the arm at the top of the lift", SMALL_PT, color=INK_2)])]),
                Shape("text", "lines", (0.5, 5.42, 12.333, 1.36),
                      [Para(runs_of(t, BODY_PT), space_before=6) for t in lines])]

    def ai_shapes(self) -> list[Shape]:
        def block(head, body, first):
            paras = [Para([Run(head, 18, True)], space_before=0 if first else 12)]
            for k, line in enumerate(body.split("\n")):
                paras.append(Para(runs_of(line, SMALL_PT), space_before=4))
            return paras
        b = C.AI_BLOCKS
        left = block(*b[0], True) + block(*b[1], False)
        right = block(*b[2], True) + block(*b[3], False)
        return [Shape("text", "ai_left", (0.5, 1.5, 6.05, 5.25), left),
                Shape("text", "ai_right", (6.78, 1.5, 6.05, 5.25), right)]

    # -------------------------------------------------------------- outputs

    def write_all(self) -> dict[str, bytes]:
        self.build()
        self.files[DECK] = write_pptx(self.slides, self._staged_root(), C.DECK_TITLE)
        for s in self.slides:
            buf = io.BytesIO()
            render_preview(s, self._staged_root()).save(buf, format="PNG", optimize=False)
            self.files[f"{PREVIEW_DIR}/slide_{s.n:02d}.png"] = buf.getvalue()
        self.files[SCRIPT] = script_md(self.slides, "en").encode()
        self.files[SCRIPT_ZH] = script_md(self.slides, "zh").encode()
        self.files[DESCRIPTION] = (json.dumps(describe(self.slides, preview_family()), ensure_ascii=False,
                                              indent=1) + "\n").encode()
        self.files[NUMBERS] = numbers_csv(self.numbers, self.R, self.ctx).encode()
        self.files[FIGURES] = table_csv(self.fig_rows, ["figure", "drawn_by", "size_in", "dpi", "smallest_text_pt",
                                                        "claims", "reads"]).encode()
        return self.files

    def _staged_root(self) -> Path:
        """A root where generated pictures can be read before they are written:
        the pictures are staged in a temporary directory that mirrors the
        repository for the paths the deck embeds."""
        if not hasattr(self, "_stage"):
            import tempfile
            self._stage = Path(tempfile.mkdtemp(prefix="slides-"))
        for rel, data in self.files.items():
            if rel.startswith(FIG_DIR + "/"):
                p = self._stage / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                if not p.exists() or p.read_bytes() != data:
                    p.write_bytes(data)
        return self._stage


def describe(slides: list[Slide], family: str) -> dict:
    return {
        "generated_by": "slides/build_slides.py (make slides); do not edit",
        "slide_in": [13.333, 7.5], "deck_font": "Calibri", "preview_font": family,
        "markers": "a number is written ⟦printed‖claim:key|style⟧; the deck prints the text without the markers",
        "slides": [{
            "n": s.n, "id": s.id, "budget_s": s.budget_s, "claims": s.claims, "basis": s.basis,
            "notes_en": s.notes_en, "notes_zh": s.notes_zh,
            "shapes": [{"kind": sh.kind, "name": sh.name, "box": list(sh.box), "image": sh.image, "alt": sh.alt,
                        "anchor": sh.anchor,
                        "paras": [{"align": p.align, "space_before": p.space_before,
                                   "runs": [{"text": r.text, "size": r.size, "bold": r.bold, "color": r.color}
                                            for r in p.runs]} for p in sh.paras]}
                       for sh in s.shapes]} for s in slides]}


def table_csv(rows: list[dict], cols: list[str]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({c: r.get(c, "") for c in cols})
    return buf.getvalue()


def numbers_csv(numbers, R, ctx) -> str:
    rows = []
    for n, where, x in numbers:
        kind, stage = number_record(ctx, R[x.claim].claim, x.sources, x.derived)
        rows.append({"slide": n, "where": where, "printed": x.printed, "claim": x.claim, "key": x.key,
                     "value": repr(x.value), "kind": kind, "stage": stage,
                     "sources": "; ".join(f"{f}: {col}" for f, col in x.sources)})
    return table_csv(rows, ["slide", "where", "printed", "claim", "key", "value", "kind", "stage", "sources"])


def mmss(s: float) -> str:
    s = round(s)
    return f"{s // 60}:{s % 60:02d}"


def script_md(slides: list[Slide], lang: str) -> str:
    en = lang == "en"
    secs = [seconds_en(s.notes_en) if en else seconds_zh(s.notes_zh) for s in slides]
    budget = sum(s.budget_s for s in slides)
    if en:
        head = ["# Narration script (draft)", "",
                "**Draft for the students to make their own.** Generated by `make slides` from "
                "`slides/content.py`; every number is computed from the measurements by `report/claims.py` "
                "(`slides/numbers.csv` gives each number's claim, file and column). The same text is in the speaker "
                f"notes of `slides/park_transform.pptx`. Read aloud at {WPM_EN} words per minute it takes about "
                f"{mmss(sum(secs))} (time budgets add up to {mmss(budget)}; the course limit is 10:00 for the "
                "recorded deck). Placeholders in square brackets are for the team to fill in.", ""]
    else:
        head = ["# 講稿（草稿，繁體中文）", "",
                "**這是草稿，請同學改寫成自己的說法。** 本檔由 `make slides` 從 `slides/content.py` 產生；所有數字都由 "
                "`report/claims.py` 從量測結果計算而來，與英文講稿使用同一組數字（每個數字的來源見 "
                f"`slides/numbers.csv`）。以每分鐘約 {SPM_ZH} 個音節估計，唸完約需 "
                f"{mmss(sum(secs))}；各頁時間預算合計 {mmss(budget)}，課程上限為 10:00。方括號內是需要團隊自行填寫的地方。",
                ""]
    out = head
    for s, sec in zip(slides, secs):
        notes = plain(s.notes_en if en else s.notes_zh)
        if en:
            out += [f"## Slide {s.n}: {s.title}", "",
                    f"*Budget {s.budget_s} s; this text about {sec:.0f} s. Claims: {', '.join(s.claims) or 'none'}.*",
                    "", notes, ""]
        else:
            out += [f"## 第 {s.n} 頁：{s.title}", "",
                    f"*時間預算 {s.budget_s} 秒；本段約 {sec:.0f} 秒。數字來源：{', '.join(s.claims) or '無'}。*", "",
                    notes, ""]
    return "\n".join(out)


# --------------------------------------------------------------------- main

def expected_files(root: Path = ROOT) -> dict[str, bytes]:
    return Build(root).write_all()


def write(root: Path = ROOT) -> list[str]:
    files = expected_files(root)
    for d in (PREVIEW_DIR, FIG_DIR):
        for p in sorted((root / d).glob("*")) if (root / d).is_dir() else []:
            if f"{d}/{p.name}" not in files:
                p.unlink()
    for rel, data in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    return sorted(files)


def check(root: Path = ROOT) -> list[str]:
    from slides import rules
    try:
        files = expected_files(root)
    except (ClaimFailure, BasisChanged, KeyError, ValueError) as e:
        return [f"{type(e).__name__}: {e}"]
    problems = []
    for rel, data in sorted(files.items()):
        p = root / rel
        if not p.exists():
            problems.append(f"missing: {rel} (run `make slides` and commit)")
        elif p.read_bytes() != data:
            problems.append(f"stale: {rel} (run `make slides` and commit)")
    for d in (PREVIEW_DIR, FIG_DIR):
        for p in sorted((root / d).glob("*")) if (root / d).is_dir() else []:
            if f"{d}/{p.name}" not in files:
                problems.append(f"unexpected: {d}/{p.name} (not written by the build)")
    problems += rules.check_deck(root)
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m slides.build_slides", description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="fail if a rule is broken or a committed file is stale")
    args = ap.parse_args(argv)
    if args.check:
        problems = check()
        for p in problems:
            print(p, file=sys.stderr)
        if problems:
            return 1
        print(f"{DECK}, its previews, scripts and records are up to date and pass every rule")
        return 0
    for rel in write():
        print(rel)
    return 0


if __name__ == "__main__":
    sys.exit(main())
