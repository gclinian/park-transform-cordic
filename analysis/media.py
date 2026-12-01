#!/usr/bin/env python3
"""Shareable images, the posting animation and the post drafts, from the claims.

    python -m analysis.media            write docs/media and the post drafts under social/
    python -m analysis.media --check    fail if docs/media is stale, or an image or a draft breaks a rule

(``make media`` and ``make media-check``.) No EDA tool is needed.

What it writes:

* ``docs/media/hero.png`` (1600 x 900): the project in one image: the five
  placed-and-routed layouts at one scale, a frame of the arm, the few numbers
  that carry the story with their conditions, the repository name;
* ``docs/media/design_space.png`` (1600 x 900): area against time per
  transform for every configuration, with a one-line reading aid;
* ``docs/media/rotator.png`` (1600 x 900): what removing the four multipliers
  did, folded and pipelined, with the stage of every row;
* ``docs/media/arm.gif`` and ``arm.mp4``: the committed animation of the arm
  with the smallest of the five cores in the loop (``results/robot``), with a
  caption band drawn on top, within the platforms' limits;
* ``docs/media/numbers.csv``: every number drawn, with its claim, value,
  kind, stage and source file and column; ``docs/media/README.md``;
* the post drafts under ``social/`` (not committed; ``analysis/social.py``).

Every number drawn comes from a claim of report/claims.py evaluated on the
committed results (``analysis/media_numbers.py``); a claim whose statement no
longer holds, or whose statement an image relied on and that has since
changed, stops the build. Every text is drawn at ``MIN_TEXT_PX`` or larger
(legible at 400 px wide), inside the image and clear of every other text.
"""
from __future__ import annotations

import argparse
import csv
import io
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.patches import Polygon, Rectangle  # noqa: E402
from matplotlib.text import Annotation, Text  # noqa: E402
from matplotlib.ticker import FuncFormatter, LogLocator, NullFormatter  # noqa: E402
from PIL import Image  # noqa: E402

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from analysis import figures as SF  # noqa: E402
from analysis.pareto import RING_RULE  # noqa: E402
from analysis.media_numbers import Number, markers, plain, resolve, stray_numbers  # noqa: E402
from analysis.sources import ROOT  # noqa: E402
from report.claims import ClaimFailure, by_id, context_from_files, evaluate, number_record  # noqa: E402

MEDIA = "docs/media"
HERO, DESIGN, ROTATOR = f"{MEDIA}/hero.png", f"{MEDIA}/design_space.png", f"{MEDIA}/rotator.png"
GIF, MP4 = f"{MEDIA}/arm.gif", f"{MEDIA}/arm.mp4"
NUMBERS, README = f"{MEDIA}/numbers.csv", f"{MEDIA}/README.md"
REPO_NAME = "park-transform-cordic"

W, H, DPI = 1600, 900, 100
MIN_TEXT_PX = 30              # 7.5 px at 400 px wide; the smallest text of every image and caption
EDGE_PX = 16                  # no text closer than this to the edge of an image
PHONE_W = 400                 # the width at which the images are checked by eye
GIF_LIMIT_BYTES = 5_000_000   # X's limit for an animated GIF
GIF_MAX_W = 1280
MP4_MAX_S = 120.0
CAPTION_H = 140               # caption band of the animation (even, for H.264)

DEFAULTS = ("lut256", "fold14", "pipe14", "rfold14", "rpipe14")
KIND = {"lut256": ("sine", "table"), "fold14": ("folded", "CORDIC"), "pipe14": ("pipelined", "CORDIC"),
        "rfold14": ("folded", "rotator"), "rpipe14": ("pipelined", "rotator")}

INK, INK_2, GRID, AXIS, SURFACE, BOX = "#191919", "#555555", "#e6e6e6", "#c2c2c2", "#ffffff", "#ececec"
MULT_GREY = "#8c8c8c"
ROT_VIOLET = "#6a4ce2"
FONT = "DejaVu Sans"
PNG_META = {"Software": None}

# The claim statements each output relies on (claim id -> a phrase of its
# statement). The wording of the image was written against that statement; if
# the statement changes, the build stops here so the image is reworded too.
BASIS = {
    HERO: {"tech.rotator": "replacing the four multipliers by a constant gain correction makes both schedules "
                           "smaller beyond the variation",
           "ans.throughput": "in the feedback loop the folded and the pipelined core leave identical traces",
           "ver.regression": "no mismatch, loss, duplicate or stale result",
           "robot.tracking": "the choice of core does not change the tracking",
           "pnr.closure": "every default design closes after layout",
           "pnr.effects": "layout changes neither the ranking by cell area"},
    DESIGN: {"rq1.front_time": "the configurations no other one dominates beyond the variation are",
             "lim.ties": "spreads between configurations expected to cost the same, not run-to-run noise",
             "rq1.target": "only LUT and CORDIC configurations below the default precision miss the target"},
    ROTATOR: {"tech.rotator": "replacing the four multipliers by a constant gain correction makes both schedules "
                              "smaller beyond the variation, two cycles shorter, lower in energy per transform and "
                              "no less accurate at N = 14; the rotators' clock ties with the multiplier cores' and is "
                              "limited by the input path, and after layout the folded rotator closes last",
              "lim.ladder": "after layout only some pairs of the five designs are ordered beyond the measured tool "
                            "noise",
              "pnr.energy": "after layout",
              "rq1.defaults_accuracy": "the rotator's is no larger than the CORDIC's at N = 14",
              "cyc.contract": "equal the designed values in every configuration"},
    GIF: {"pnr.effects": "layout changes neither the ranking by cell area",
          "robot.tracking": "the choice of core does not change the tracking"},
}
BASIS[MP4] = BASIS[GIF]


class BasisChanged(RuntimeError):
    """A claim an image relied on now states something else."""


class RuleBroken(RuntimeError):
    """An image or a draft breaks a rule (size, text, numbers)."""


def pnr_module(name: str):
    """A module of pnr/ (``layout``, ``render_layout``), which imports its siblings by their bare names."""
    import importlib
    d = str(ROOT / "pnr")
    if d not in sys.path:
        sys.path.append(d)
    return importlib.import_module(name)


def check_basis(R: dict, basis: dict[str, dict[str, str]]) -> list[str]:
    bad = []
    for where, b in basis.items():
        for cid, phrase in b.items():
            st = R[cid].claim.statement if cid in R else None
            if st is None or phrase not in st:
                bad.append(f"{where} relies on claim {cid} stating '{phrase}'; it now states: {st!r}. "
                           f"Reword it, then update its basis.")
    return bad


# ------------------------------------------------------------------ drawing

@dataclass
class TextItem:
    file: str
    role: str                 # text, axis (tick label), scale (scale-bar length), frame (robot track's own)
    marked: str
    px: float
    bbox: tuple = ()          # (x0, y0, x1, y1) in image pixels, y down
    artist: object = None


class Canvas:
    """A figure of ``w`` x ``h`` pixels with an overlay axes in pixel
    coordinates (origin top left, y down). Every text goes through
    :meth:`text`, which resolves its template from the claims and records it
    for the checks."""

    def __init__(self, build: "Build", file: str, w: int = W, h: int = H):
        self.b, self.file, self.w, self.h = build, file, w, h
        self.fig = plt.figure(figsize=(w / DPI, h / DPI), dpi=DPI)
        self.fig.patch.set_facecolor(SURFACE)
        self.ax = self.fig.add_axes((0, 0, 1, 1))
        self.ax.set_xlim(0, w)
        self.ax.set_ylim(h, 0)
        self.ax.axis("off")
        self.items: list[TextItem] = []

    def text(self, x, y, template: str, px: float, role: str = "text", weight: str = "normal",
             color: str = INK, ha: str = "left", va: str = "top", ax=None, **kw) -> str:
        marked = self.b.res(self.file, template)
        target = ax if ax is not None else self.ax
        t = target.text(x, y, plain(marked), fontsize=px * 72 / DPI, fontweight=weight, color=color, ha=ha,
                        va=va, family=FONT, linespacing=1.15, **kw)
        self.items.append(TextItem(self.file, role, marked, px, artist=t))
        return marked

    def record(self, artist, template: str, px: float, role: str = "text") -> str:
        """Record a text drawn by matplotlib itself (an axis label, an annotation) under its template."""
        marked = self.b.res(self.file, template)
        self.items.append(TextItem(self.file, role, marked, px, artist=artist))
        return marked

    def right(self, marked: str) -> float:
        """Right edge (px) of the last text drawn, ``marked``."""
        it = self.items[-1]
        assert it.marked == marked
        bb = it.artist.get_window_extent(self.fig.canvas.get_renderer())
        return bb.x1

    def axes_px(self, x, y, w, h):
        return self.fig.add_axes((x / self.w, 1 - (y + h) / self.h, w / self.w, h / self.h))

    def rect(self, x, y, w, h, **kw):
        self.ax.add_patch(Rectangle((x, y), w, h, **kw))

    def finish(self) -> bytes:
        self.fig.canvas.draw()
        r = self.fig.canvas.get_renderer()
        for it in self.items:
            # an annotation's own extent includes its leader line; the text is what must stay legible
            bb = Text.get_window_extent(it.artist, r) if isinstance(it.artist, Annotation) else \
                it.artist.get_window_extent(r)
            it.bbox = (bb.x0, self.h - bb.y1, bb.x1, self.h - bb.y0)
        rgba = np.asarray(self.fig.canvas.buffer_rgba())
        plt.close(self.fig)
        img = Image.fromarray(np.ascontiguousarray(rgba[:, :, :3]))
        self.image = img
        return png_bytes(img)


def png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def tick_items(canvas: Canvas, ax) -> None:
    """Record the visible tick labels of ``ax`` (axis scales, not results)."""
    canvas.fig.canvas.draw()
    labels = []
    for axis, (lo, hi) in ((ax.xaxis, ax.get_xlim()), (ax.yaxis, ax.get_ylim())):
        for tick in axis.get_major_ticks():
            if min(lo, hi) <= tick.get_loc() <= max(lo, hi):
                labels.append(tick.label1)
    for lab in labels:
        if lab.get_visible() and lab.get_text().strip():
            canvas.items.append(TextItem(canvas.file, "axis", lab.get_text(), lab.get_fontsize() * DPI / 72,
                                         artist=lab))


def text_problems(items: list[TextItem], w: int, h: int, edge: float = EDGE_PX) -> list[str]:
    """Text below the minimum size, closer than ``edge`` to the edge of the image, or overlapping another text."""
    out = []
    for it in items:
        name = f"{it.file}: {plain(it.marked)[:60]!r}"
        if it.px < MIN_TEXT_PX - 1e-6:
            out.append(f"{name}: {it.px:.1f} px, below {MIN_TEXT_PX} px")
        x0, y0, x1, y1 = it.bbox
        if x0 < edge or y0 < edge / 2 or x1 > w - edge or y1 > h - edge / 2:
            out.append(f"{name}: outside the {w} x {h} image less its {edge:g} px margin "
                       f"({x0:.0f}, {y0:.0f}, {x1:.0f}, {y1:.0f})")
    boxes = [(it, it.bbox) for it in items if it.bbox]
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            (a, A), (b, B) = boxes[i], boxes[j]
            if min(A[2], B[2]) - max(A[0], B[0]) > 1 and min(A[3], B[3]) - max(A[1], B[1]) > 1:
                out.append(f"{a.file}: text {plain(a.marked)[:40]!r} overlaps {plain(b.marked)[:40]!r}")
    return out


def number_problems(items: list[TextItem], R: dict) -> list[str]:
    """Digits not from a claim, and markers that no longer print their claim's value."""
    from analysis.media_numbers import render_value
    out = []
    for it in items:
        if it.role in ("axis", "frame"):
            if it.role == "axis" and not re.fullmatch(r"[\d,.]+", it.marked):
                out.append(f"{it.file}: tick label {it.marked!r} is not a number of the axis scale")
            continue
        extra = (r"^\d+ µm$",) if it.role == "scale" else ()
        stray = stray_numbers(it.marked, extra)
        if stray:
            out.append(f"{it.file}: {plain(it.marked)[:60]!r} has digits that come from no claim: {stray}")
        for printed, cid, key, style in markers(it.marked):
            v = R[cid].values.get(key) if cid in R else None
            if v is None or render_value(v, style, "en") != printed:
                out.append(f"{it.file}: {printed!r} is not the current value of {cid}:{key}")
    return out


# --------------------------------------------------------------- the build

class Build:
    def __init__(self, root: Path = ROOT):
        self.root = root
        self.ctx = context_from_files(root)
        self.results = evaluate(self.ctx)          # raises ClaimFailure when a claim no longer holds
        self.R = by_id(self.results)
        problems = check_basis(self.R, BASIS)
        if problems:
            raise BasisChanged("\n".join(problems))
        self.numbers: list[tuple[str, Number]] = []
        self.items: list[TextItem] = []
        self.files: dict[str, bytes] = {}
        self.sizes: dict[str, tuple[int, int]] = {}
        self.claims_used: dict[str, list[str]] = {}

    def res(self, where: str, template: str, lang: str = "en") -> str:
        nums: list[Number] = []
        out = resolve(template, self.R, lang, nums)
        self.numbers += [(where, n) for n in nums]
        used = self.claims_used.setdefault(where, [])
        for n in nums:
            if n.claim not in used:
                used.append(n.claim)
        return out

    def v(self, cid: str, key: str):
        return self.R[cid].values[key]

    # ------------------------------------------------------------ shared
    def smallest_default(self) -> str:
        """The smallest of the five default designs by cell area: the first of
        pnr.effects' ranking (post-route, the same as post-synthesis by that
        claim), checked to be smaller than the next beyond the area variation
        after synthesis as well."""
        order = list(self.v("pnr.effects", "order"))
        first, second = order[0], order[1]
        th = float(self.v("rq1.brief_order", "area_thr"))
        a1 = float(self.ctx.row(first)["syn_common_area_um2"])
        a2 = float(self.ctx.row(second)["syn_common_area_um2"])
        if not 100 * (a2 / a1 - 1) > th:
            raise RuleBroken(f"{first} is not smaller than {second} beyond the {th:.1f} % area variation: "
                             "reword 'the smallest of the five' in the media and the drafts")
        return first

    def layout_order(self, a: str, b: str) -> str:
        """How ``b``'s post-route clock compares with ``a``'s: a tie unless lim.ladder orders the pair beyond the
        tool noise, then the direction (results/pnr calls every such order weak, which the row label says)."""
        pairs = list(self.v("lim.ladder", "resolved_pairs"))
        if f"{a} faster than {b}" in pairs:
            return "later"
        if f"{b} faster than {a}" in pairs:
            return "earlier"
        return "a tie"

    def placement(self, config: str) -> dict:
        """The placed cells of ``config``'s layout at the place-and-route common period (pnr.closure)."""
        ps = round(float(self.v("pnr.closure", "common")) * 1000)
        rel = f"results/pnr/placement/{config}_{ps}ps.json.gz"
        self.ctx.src.bytes(rel)
        return pnr_module("layout").read_json_gz(self.root / rel)

    # -------------------------------------------------------------- hero
    def hero(self) -> bytes:
        RL = pnr_module("render_layout")
        c = Canvas(self, HERO)
        c.text(40, 66, "One Park transform, five architectures", 46, weight="bold", va="baseline")
        c.text(1560, 60, REPO_NAME, 30, weight="bold", ha="right", color=INK_2, va="baseline")
        c.text(40, 114, "Fixed point, for a robot-joint motor controller: SystemVerilog RTL to routed layout", 30,
               color=INK_2, va="baseline")

        exts = [self.placement(cfg) for cfg in DEFAULTS]
        dies = [(e["die"][2] - e["die"][0], e["die"][3] - e["die"][1]) for e in exts]
        x0, x1, gap = 40, 1170, 40
        s = (x1 - x0 - gap * (len(dies) - 1)) / sum(d[0] for d in dies)          # px per um, one scale
        base = 410
        x = x0
        for cfg, e, (dw, dh) in zip(DEFAULTS, exts, dies):
            ax = c.axes_px(x, base - dh * s, dw * s, dh * s)
            RL.draw_core(ax, e, mode="blocks", rom_labels=False, scale=s)
            cx = x + dw * s / 2
            c.text(cx, base + 38, cfg, 32, weight="bold", ha="center", va="baseline")
            c.text(cx, base + 78, KIND[cfg][0], 30, color=INK_2, ha="center", va="baseline")
            c.text(cx, base + 116, KIND[cfg][1], 30, color=INK_2, ha="center", va="baseline")
            x += dw * s + gap
        # scale bar and colour key under the layouts
        bar_um = 50
        y = 576
        c.ax.plot([x0, x0 + bar_um * s], [y - 10, y - 10], color=INK, lw=5, solid_capstyle="butt")
        kx = x0 + bar_um * s + 12
        kx = c.right(c.text(kx, y, f"{bar_um} µm", 30, role="scale", va="baseline")) + 44
        for label, col in (("multipliers", RL.COLOURS["datapath"]), ("sine table", RL.COLOURS["table"]),
                           ("CORDIC", RL.COLOURS["cordic"]), ("rotator", RL.COLOURS["rotator"])):
            c.rect(kx, y - 24, 26, 26, facecolor=col, edgecolor="none")
            kx = c.right(c.text(kx + 36, y, label, 30, va="baseline")) + 40

        # a frame of the arm: the RTL run of the smallest core at the middle of the hold
        cfg = self.smallest_default()
        self.arm_frame(c, cfg, (1225, 140, 330, 300))
        c.text(1390, base + 38, f"{cfg} RTL in", 30, ha="center", va="baseline")
        c.text(1390, base + 78, "the loop of a", 30, ha="center", va="baseline")
        c.text(1390, base + 116, "simulated arm", 30, ha="center", va="baseline")

        # the numbers that carry the story
        c.ax.plot([40, 1560], [598, 598], color=GRID, lw=2)
        tiles = [
            ("{tech.rotator:rfold14_area_pct|spct1}", "cell area, folded", "rotator vs CORDIC"),
            ("{ans.throughput:ratio|x1}", "stream rate vs folded;", "loop: identical"),
            ("{ver.regression:vcs_tx|big}", "RTL transactions,", "{ver.regression:mismatches|int} mismatches"),
            ("{robot.tracking:rms|deg4}", "RMS tracking error,", "same with every core"),
        ]
        tx = 40
        for big, l1, l2 in tiles:
            c.text(tx, 660, big, 58, weight="bold", va="baseline")
            c.text(tx, 708, l1, 30, color=INK_2, va="baseline")
            c.text(tx, 746, l2, 30, color=INK_2, va="baseline")
            tx += 380
        c.ax.plot([40, 1560], [764, 764], color=GRID, lw=2)
        c.text(40, 802, "Area after synthesis at {ans.conditions:period|ns3}, SAED 32 nm educational library, "
                        "slow corner.", 30, color=INK_2, va="baseline")
        c.text(40, 840, "Rates at each core's own clock. Layouts at one scale, signed off at "
                        "{pnr.closure:common|ns3}.", 30, color=INK_2, va="baseline")
        c.text(40, 878, "Course project, built with an AI coding agent.", 30, color=INK_2, va="baseline")
        data = c.finish()
        self.items += c.items
        return data

    def arm_frame(self, c: Canvas, cfg: str, box) -> None:
        from robot.render import ARM_HALF_WIDTH_M, COMMAND_HALF_WIDTH_M, LINK_LENGTH_M, _link_outline
        rel = f"results/robot/trace_{cfg}_rtl.csv"
        rows = list(csv.DictReader(io.StringIO(self.ctx.src.text(rel))))
        ref = np.array([float(r["theta_ref_rad"]) for r in rows])
        th = np.array([float(r["theta_rad"]) for r in rows])
        hold = np.flatnonzero(ref >= ref.max() - 1e-12)
        k = int(hold[len(hold) // 2])
        x, y, w, h = box
        ax = c.axes_px(x, y, w, h)
        ax.set_xlim(-0.07, 0.22)
        ax.set_ylim(-0.235, 0.03)
        ax.set_aspect("equal")
        ax.axis("off")
        L = LINK_LENGTH_M
        ax.plot([0, 0], [-0.02, -1.08 * L], color=AXIS, lw=2, ls=(0, (4, 4)))           # at rest: straight down
        arc = np.linspace(0.0, ref.max(), 64)
        ax.plot(1.08 * L * np.sin(arc), -1.08 * L * np.cos(arc), color=AXIS, lw=3)          # the commanded swing
        ax.add_patch(Polygon(_link_outline(ref[k], COMMAND_HALF_WIDTH_M), closed=True, fill=False, ec=MULT_GREY,
                             lw=2, ls="--"))
        ax.add_patch(Polygon(_link_outline(th[k], ARM_HALF_WIDTH_M * 1.4), closed=True, fc=ROT_VIOLET, ec="none"))
        ax.add_patch(Polygon(np.array([[-0.035, 0.014], [0.035, 0.014], [0.024, 0.0], [-0.024, 0.0]]),
                             closed=True, fc=AXIS, ec="none"))
        ax.plot([0], [0], marker="o", ms=13, mfc=INK, mec="white", mew=2.5)

    # ------------------------------------------------------ design space
    def design_space(self) -> bytes:
        c = Canvas(self, DESIGN)
        c.text(40, 64, "Area against time per transform, {rq1.target:n_all|int} configurations", 44, weight="bold",
               va="baseline")
        c.text(40, 110, "Lower left is better: smaller and faster. Ringed: no configuration meeting the target is", 30,
               color=INK_2, va="baseline")
        c.text(40, 146, "better beyond a tie in one quantity while as good or better in the other.", 30,
               color=INK_2, va="baseline")
        ax = c.axes_px(205, 180, 880, 505)
        th = self.ctx.th
        rows = [r for r in self.ctx.tables["pareto_time"] if r["time_per_transform_ns"]]
        front = set(self.v("rq1.front_time", "not_excluded"))
        if {r["config"] for r in rows if r["not_excluded"] == "yes"} != front:
            raise RuleBroken("the ringed points differ from rq1.front_time's list")
        ax.set_xscale("log")
        ax.set_yscale("log")
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            ax.spines[side].set_color(AXIS)
            ax.spines[side].set_linewidth(1.5)
        ax.grid(True, which="major", color=GRID, linewidth=1.2)
        ax.set_axisbelow(True)
        style = SF.Style(16, 9, 20.0, 15.0, 2.0)
        for r in rows:
            if r["not_excluded"] == "yes":
                SF._box(ax, float(r["time_per_transform_ns"]), float(r["syn_ach_area_um2"]), th.period_pct,
                        th.area_pct)
        for r in rows:
            SF._marker(ax, float(r["time_per_transform_ns"]), float(r["syn_ach_area_um2"]), r["arch"],
                       r["acc_meets_target"] == "pass", style, ring=r["not_excluded"] == "yes",
                       scale=0.7 if r["unroll"] not in ("", "1") else 1.0)
        xs = [float(r["time_per_transform_ns"]) for r in rows]
        ys = [float(r["syn_ach_area_um2"]) for r in rows]
        ax.set_xlim(min(xs) / 1.45, max(xs) * 1.3)
        ax.set_ylim(min(ys) / 1.22, max(ys) * 1.12)
        for axis, subs in ((ax.xaxis, (1.0, 2.0, 5.0)), (ax.yaxis, (1.0, 2.0, 4.0))):
            axis.set_major_locator(LogLocator(base=10, subs=subs))
            axis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:,.0f}" if v >= 1 else f"{v:g}"))
            axis.set_minor_formatter(NullFormatter())
        ax.tick_params(labelsize=30 * 72 / DPI, colors=INK_2, labelcolor=INK, width=1.5, length=6, which="major")
        ax.tick_params(which="minor", length=0)
        xl = "time per transform: II × the core's own clock period (ns)"
        yl = "cell area (µm²)"
        c.record(ax.set_xlabel(xl, fontsize=30 * 72 / DPI, color=INK, family=FONT, labelpad=8), xl, 30)
        c.record(ax.set_ylabel(yl, fontsize=30 * 72 / DPI, color=INK, family=FONT, labelpad=10), yl, 30)
        # labels: the five default designs (bold) and the ringed points, placed by rule (analysis/figures.py
        # place_labels): the point nearest to a label is its own, or a leader line joins them
        k = 3.3                                         # candidate offsets (points at 8 pt type) to px
        pref = {"lut256": (12, 0), "rpipe8": (8, 8), "pipe14": (9, 0), "rpipe14": (9, 0), "fold14": (0, 12),
                "rfold14": (0, -12), "rfold8": (-12, 0)}
        items = [(r["config"], (float(r["time_per_transform_ns"]), float(r["syn_ach_area_um2"])),
                  pref.get(r["config"], (9, 0)), r["default_design"] == "yes") for r in rows
                 if r["default_design"] == "yes" or r["config"] in front]

        def make(text, xy, off, bold, leader):
            return ax.annotate(text, xy, xytext=(off[0] * 72 / DPI, off[1] * 72 / DPI), textcoords="offset points",
                               fontsize=30 * 72 / DPI, family=FONT, color=INK, va="center",
                               ha="center" if off[0] == 0 else ("left" if off[0] > 0 else "right"),
                               fontweight="bold" if bold else "normal", zorder=6,
                               arrowprops=dict(arrowstyle="-", color=INK_2, lw=1.5, shrinkA=2, shrinkB=12)
                               if leader else None)
        allxy = list(zip(xs, ys))
        placed = SF.place_labels(c.fig, ax, items, allxy, make, scale=k, clear=10)
        bad = SF.label_problems(c.fig, ax, placed, allxy, 10)
        if bad:
            raise RuleBroken(f"{DESIGN}: " + "; ".join(bad))
        for t, _ in placed:
            c.record(t, t.get_text(), 30)
        # key, right of the plot
        names = {"lut": "sine table", "fold": "folded CORDIC", "pipe": "pipelined CORDIC",
                 "rfold": "folded rotator", "rpipe": "pipelined rotator"}
        kx, ky = 1172, 216
        for arch in ("lut", "fold", "pipe", "rfold", "rpipe"):
            c.ax.plot([kx], [ky - 10], marker=SF.MARKER[arch], markersize=17, mfc=SF.COLOR[arch], mec=INK,
                      mew=2, linestyle="none")
            c.text(kx + 34, ky, names[arch], 30, va="baseline")
            ky += 46
        c.ax.plot([kx], [ky - 10], marker="o", markersize=17, mfc=SURFACE, mec=INK_2, mew=2.5, linestyle="none")
        c.text(kx + 34, ky, "hollow: misses", 30, va="baseline")
        c.text(kx + 34, ky + 36, "the target", 30, va="baseline")
        ky += 88
        c.ax.plot([kx], [ky - 10], marker="o", markersize=30, mfc="none", mec=INK, mew=2, linestyle="none")
        c.text(kx + 34, ky, "ringed: not beaten", 30, va="baseline")
        c.text(kx + 34, ky + 36, "beyond a tie", 30, va="baseline")
        ky += 88
        c.rect(kx - 14, ky - 26, 28, 28, facecolor=BOX, edgecolor=AXIS, lw=1.2)
        c.text(kx + 34, ky, "grey box: a tie", 30, va="baseline")
        c.text(kx + 34, ky + 36, "with the ringed point", 30, va="baseline")
        ky += 88
        c.ax.plot([kx], [ky - 10], marker="o", markersize=11, mfc=MULT_GREY, mec=INK, mew=2, linestyle="none")
        c.text(kx + 34, ky, "small: UNROLL > 1", 30, va="baseline")
        c.text(40, 836, "After synthesis, each at its own achieved clock (SAED 32 nm, slow corner). Target "
                        "{rq1.target:target|pu}", 30, color=INK_2, va="baseline")
        c.text(40, 872, "Tie: within {ans.conditions:area_thr|pct1} in area or {ans.conditions:period_thr|pct1} in "
                        "time, the spread of configurations expected equal.", 30, color=INK_2, va="baseline")
        tick_items(c, ax)
        data = c.finish()
        self.items += c.items
        return data

    # ----------------------------------------------------------- rotator
    def rotator(self) -> bytes:
        c = Canvas(self, ROTATOR)
        c.text(40, 64, "What replacing the four multipliers did", 46, weight="bold", va="baseline")
        c.text(40, 110, "Violet: a CORDIC that rotates the input vector itself (a known technique; a constant",
               30, color=INK_2, va="baseline")
        c.text(40, 146, "gain correction remains). Grey: the CORDIC feeding four multipliers. Both at N = 14.", 30,
               color=INK_2, va="baseline")
        col_x = (450, 1025)
        col_w = 535
        for x, head in zip(col_x, ("folded: fold14 → rfold14", "pipelined: pipe14 → rpipe14")):
            c.text(x, 206, head, 30, weight="bold", va="baseline")
        rows = [
            (("Cell area",), (("{tech.folding:fold_area|area}", "{tech.folding:rfold_area|area}",
                               "{tech.rotator:rfold14_area_pct|spct1}"),
                              ("{tech.folding:fold_area_pipe|area}", "{tech.folding:rfold_area_pipe|area}",
                               "{tech.rotator:rpipe14_area_pct|spct1}")),
             (("tech.folding", "fold_area", "rfold_area"), ("tech.folding", "fold_area_pipe", "rfold_area_pipe"))),
            (("Flip-flops",), (("{tech.folding:fold_ff|int}", "{tech.folding:rfold_ff|int}", ""),
                               ("{tech.folding:fold_ff_pipe|int}", "{tech.folding:rfold_ff_pipe|int}", "")),
             (("tech.folding", "fold_ff", "rfold_ff"), ("tech.folding", "fold_ff_pipe", "rfold_ff_pipe"))),
            (("Energy per transform", "(estimate)"), (("{pnr.energy:e_fold14|pj2}", "{pnr.energy:e_rfold14|pj2}",
                                            "{tech.rotator:rfold14_energy_post|x2}"),
                                           ("{pnr.energy:e_pipe14|pj2}", "{pnr.energy:e_rpipe14|pj2}",
                                            "{tech.rotator:rpipe14_energy_post|x2}")),
             (("pnr.energy", "e_fold14", "e_rfold14"), ("pnr.energy", "e_pipe14", "e_rpipe14"))),
            (("Latency",), (("{cyc.contract:lat_fold14|cyc}", "{cyc.contract:lat_rfold14|cyc}", ""),
                            ("{cyc.contract:lat_pipe14|cyc}", "{cyc.contract:lat_rpipe14|cyc}", "")),
             (("cyc.contract", "lat_fold14", "lat_rfold14"), ("cyc.contract", "lat_pipe14", "lat_rpipe14"))),
            (("Peak error",), (("{rq1.defaults_accuracy:fold|sci}", "{rq1.defaults_accuracy:rfold|sci}", ""),
                               ("{rq1.defaults_accuracy:fold|sci}", "{rq1.defaults_accuracy:rfold|sci}", "")),
             (("rq1.defaults_accuracy", "fold", "rfold"), ("rq1.defaults_accuracy", "fold", "rfold"))),
            (("Clock, synthesis",), (("{tech.rotator:fold14_period|ns3}", "{tech.rotator:rfold14_period|ns3}",
                                      "a tie"),
                                     ("{tech.rotator:pipe14_period|ns3}", "{tech.rotator:rpipe14_period|ns3}",
                                      "a tie")),
             (("tech.rotator", "fold14_period", "rfold14_period"), ("tech.rotator", "pipe14_period",
                                                                    "rpipe14_period"))),
            (("Clock, layout", "(any order weak)"), (("{tech.rotator:fold14_pnr_period|ns3}", "{tech.rotator:rfold14_pnr_period|ns3}",
                                   self.layout_order("fold14", "rfold14")),
                                  ("{tech.rotator:pipe14_pnr_period|ns3}", "{tech.rotator:rpipe14_pnr_period|ns3}",
                                   self.layout_order("pipe14", "rpipe14"))),
             (("tech.rotator", "fold14_pnr_period", "rfold14_pnr_period"), ("tech.rotator", "pipe14_pnr_period",
                                                                            "rpipe14_pnr_period"))),
        ]
        y = 222
        row_h = 80
        bar_w, bar_h = 190, 24
        for label, cells, vals in rows:
            c.ax.plot([40, 1560], [y, y], color=GRID, lw=1.5)
            for i, line in enumerate(label):
                c.text(40, y + 34 + 37 * i, line, 30, weight="normal" if line.startswith("(") else "bold",
                       color=INK_2 if line.startswith("(") else INK, va="baseline")
            for x, (t_m, t_r, change), (cid, km, kr) in zip(col_x, cells, vals):
                vm, vr = float(self.v(cid, km)), float(self.v(cid, kr))
                top = max(vm, vr)
                for i, (val, t, col) in enumerate(((vm, t_m, MULT_GREY), (vr, t_r, ROT_VIOLET))):
                    base = y + 34 + 37 * i
                    c.rect(x, base - bar_h + 2, bar_w * val / top, bar_h, facecolor=col, edgecolor="none")
                    c.text(x + bar_w + 14, base, t, 30, va="baseline")
                if change:
                    c.text(x + col_w, y + 52, change, 32, weight="bold", ha="right", va="baseline",
                           color=ROT_VIOLET if change[0] in "{−-0123456789" else INK_2)
            y += row_h
        c.ax.plot([40, 1560], [y, y], color=GRID, lw=1.5)
        c.text(40, 836, "Area, flip-flops: after synthesis at {ans.conditions:period|ns3} (SAED 32 nm, slow corner). "
                        "Rotator clock: input path.", 30, color=INK_2, va="baseline")
        c.text(40, 872, "Energy: PrimePower estimate after layout. Error: RTL vs float64. Tie: within "
                        "{ans.conditions:period_thr|pct1}.", 30, color=INK_2, va="baseline")
        data = c.finish()
        self.items += c.items
        return data

    # --------------------------------------------------------- animation
    def caption_band(self, cfg: str, width: int, file: str) -> Image.Image:
        c = Canvas(self, file, width, CAPTION_H)
        c.text(24, 42, f"{cfg} RTL in the loop of a simulated robot arm", 32, weight="bold", va="baseline")
        c.text(24, 82, "Smallest of the five cores: folded CORDIC rotator, no multipliers.", 30, va="baseline")
        c.text(24, 120, "Tracking error {robot.tracking:rms|deg4} RMS, the same with every core.", 30, color=INK_2,
               va="baseline")
        c.ax.plot([0, width], [CAPTION_H - 1.5, CAPTION_H - 1.5], color=AXIS, lw=3)
        c.finish()
        self.items += c.items
        return c.image

    def animation(self) -> tuple[bytes, bytes]:
        cfg = self.smallest_default()
        if not KIND[cfg][1] == "rotator" or not KIND[cfg][0] == "folded":
            raise RuleBroken(f"the caption says the smallest core is the folded rotator; it is now {cfg}")
        rel = f"results/robot/arm_{cfg}_rtl.gif"
        if not (self.root / rel).exists():
            raise RuleBroken(f"{rel} is missing: animate the smallest core ({cfg}) in make demo")
        src = Image.open(io.BytesIO(self.ctx.src.bytes(rel)))
        n, dur = src.n_frames, src.info.get("duration", 40)
        width = src.size[0]
        bands = {}
        for f in (GIF, MP4):
            bands[f] = self.caption_band(cfg, width, f)
        band = np.asarray(bands[GIF])
        frames = []
        for i in range(n):
            src.seek(i)
            fr = np.asarray(src.convert("RGB"))
            frames.append(np.ascontiguousarray(np.vstack([band, fr])))
        h, w = frames[0].shape[:2]
        if h % 2 or w % 2:
            raise RuleBroken(f"animation frame {w} x {h} is not even in both dimensions (H.264 4:2:0)")
        self.sizes[GIF] = self.sizes[MP4] = (w, h)
        self.anim = {"frames": n, "fps": 1000 / dur, "source": rel, "config": cfg}
        # GIF: one palette for every frame (from the middle frame), no dithering
        imgs = [Image.fromarray(f) for f in frames]
        pal = imgs[len(imgs) // 2].quantize(colors=128, method=Image.Quantize.MEDIANCUT)
        q = [im.quantize(palette=pal, dither=Image.Dither.NONE) for im in imgs]
        buf = io.BytesIO()
        q[0].save(buf, "GIF", save_all=True, append_images=q[1:], duration=dur, loop=0, optimize=True)
        gif = buf.getvalue()
        mp4 = encode_mp4(frames, 1000 / dur)
        return gif, mp4

    # ------------------------------------------------------------- write
    def images(self) -> dict[str, bytes]:
        """The three still images, drawn in matplotlib's default style whatever style the process holds."""
        with matplotlib.rc_context():
            matplotlib.rcdefaults()         # a style another builder set in this process must not leak in
            self.files[HERO] = self.hero()
            self.files[DESIGN] = self.design_space()
            self.files[ROTATOR] = self.rotator()
        for f in (HERO, DESIGN, ROTATOR):
            self.sizes[f] = (W, H)
        return {f: self.files[f] for f in (HERO, DESIGN, ROTATOR)}

    def build(self) -> dict[str, bytes]:
        self.images()
        with matplotlib.rc_context():
            matplotlib.rcdefaults()
            self.files[GIF], self.files[MP4] = self.animation()
        problems = self.problems()
        if problems:
            raise RuleBroken("\n".join(problems))
        self.files[NUMBERS] = numbers_csv(self.numbers, self.R, self.ctx).encode()
        self.files[README] = readme(self).encode()
        return self.files

    def problems(self) -> list[str]:
        out = []
        for f in (HERO, DESIGN, ROTATOR):
            out += text_problems([i for i in self.items if i.file == f], W, H)
        for f in (GIF, MP4):
            out += text_problems([i for i in self.items if i.file == f], self.sizes[f][0], CAPTION_H)
        out += number_problems(self.items, self.R)
        out += media_file_problems(self.files)
        return out


def encode_mp4(frames: list[np.ndarray], fps: float) -> bytes:
    """H.264 (yuv420p) MP4 from RGB frames, with the bundled ffmpeg; bit-exact
    flags and one thread, so the same frames give the same bytes."""
    import imageio_ffmpeg
    h, w = frames[0].shape[:2]
    with tempfile.TemporaryDirectory(prefix="media-") as d:
        out = Path(d) / "arm.mp4"
        cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
               "-s", f"{w}x{h}", "-r", f"{fps:g}", "-i", "-", "-an", "-c:v", "libx264", "-preset", "slow",
               "-crf", "22", "-pix_fmt", "yuv420p", "-threads", "1", "-x264-params", "threads=1",
               "-fflags", "+bitexact", "-flags:v", "+bitexact", "-map_metadata", "-1",
               "-movflags", "+faststart", str(out)]
        p = subprocess.run(cmd, input=b"".join(f.tobytes() for f in frames), capture_output=True)
        if p.returncode:
            raise RuntimeError(f"ffmpeg failed: {p.stderr.decode(errors='replace')[-800:]}")
        return out.read_bytes()


def mp4_info(data: bytes) -> dict:
    """Codec, pixel format, size, frame rate and duration of an MP4, as ffmpeg reports them."""
    import imageio_ffmpeg
    with tempfile.TemporaryDirectory(prefix="media-") as d:
        p = Path(d) / "v.mp4"
        p.write_bytes(data)
        r = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-i", str(p)], capture_output=True)
    err = r.stderr.decode(errors="replace")
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", err)
    v = re.search(r"Video: (\w+).*?, (\w+)\(?[^,]*?, (\d+)x(\d+)", err)
    fps = re.search(r"([\d.]+) fps", err)
    return {"duration_s": int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else None,
            "codec": v.group(1) if v else None, "pix_fmt": v.group(2) if v else None,
            "size": (int(v.group(3)), int(v.group(4))) if v else None, "fps": float(fps.group(1)) if fps else None}


def media_file_problems(files: dict[str, bytes]) -> list[str]:
    """Pixel sizes and the platforms' limits."""
    out = []
    for f in (HERO, DESIGN, ROTATOR):
        if f in files:
            im = Image.open(io.BytesIO(files[f]))
            if im.size != (W, H):
                out.append(f"{f}: {im.size[0]} x {im.size[1]} px, not {W} x {H}")
    if GIF in files:
        im = Image.open(io.BytesIO(files[GIF]))
        if len(files[GIF]) >= GIF_LIMIT_BYTES:
            out.append(f"{GIF}: {len(files[GIF]):,} bytes, not under {GIF_LIMIT_BYTES:,}")
        if im.size[0] > GIF_MAX_W:
            out.append(f"{GIF}: {im.size[0]} px wide, more than {GIF_MAX_W}")
        if getattr(im, "n_frames", 1) < 2:
            out.append(f"{GIF}: not animated")
    if MP4 in files:
        info = mp4_info(files[MP4])
        if info["codec"] != "h264" or info["pix_fmt"] != "yuv420p":
            out.append(f"{MP4}: {info['codec']} {info['pix_fmt']}, not h264 yuv420p")
        if not info["duration_s"] or info["duration_s"] >= MP4_MAX_S:
            out.append(f"{MP4}: duration {info['duration_s']} s, not under {MP4_MAX_S:g} s")
    return out


# ------------------------------------------------------------- records

def numbers_csv(numbers: list[tuple[str, Number]], R: dict, ctx) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=["file", "printed", "claim", "key", "value", "kind", "stage", "sources"],
                       lineterminator="\n")
    w.writeheader()
    seen = set()
    for where, n in numbers:
        key = (where, n.printed, n.claim, n.key)
        if key in seen:
            continue
        seen.add(key)
        kind, stage = number_record(ctx, R[n.claim].claim, n.sources, n.derived)
        w.writerow({"file": os.path.basename(where), "printed": n.printed, "claim": n.claim, "key": n.key,
                    "value": repr(n.value), "kind": kind, "stage": stage,
                    "sources": "; ".join(f"{f}: {col}" for f, col in n.sources)})
    return buf.getvalue()


SHOWS = {
    HERO: "The project in one image: the five default designs placed and routed (IC Compiler, every placed cell "
          "coloured by block, one scale, a scale bar), the arm at the middle of its hold with the RTL of the "
          "smallest core in the loop (drawn from that run's trace), four numbers (area saved by the folded rotator, "
          "stream rate of the pipelined against the folded CORDIC with the loop's identical traces, RTL transactions "
          "checked and mismatches, the arm's tracking error) and their conditions, the repository name.",
    DESIGN: "Every configuration that has an achieved clock: cell area after synthesis against time per transform "
            "(II x its own achieved period), log axes. Marker per architecture; hollow: misses the accuracy target; "
            "smaller: UNROLL > 1. Ringed: " + RING_RULE + "; its grey box is that variation. The reading aid "
            "under the title says how to read it.",
    ROTATOR: "fold14 against rfold14 and pipe14 against rpipe14: cell area, flip-flops, energy per transform "
             "(post-route estimate), latency, peak error and the clock after synthesis and after layout, each pair as "
             "two bars with their values; the change where a claim states it; the stage of every row in the footer. "
             "The rotators keep a constant gain correction of their inputs.",
    GIF: "The robot track's animation of the arm with the smallest of the five cores in the loop, unchanged, under "
         "a caption band that says what is shown. Loops.",
    MP4: "The same frames as arm.gif, H.264 (yuv420p), for platforms that take video.",
    NUMBERS: "Every number drawn in the images and captions: file, printed text, claim, named value, value, kind, "
             "stage, source file and column.",
}


def human(n: int) -> str:
    return f"{n / 1e6:.2f} MB" if n >= 1e6 else f"{n / 1e3:.0f} kB"


def readme(b: Build) -> str:
    rows = []
    for f in (HERO, DESIGN, ROTATOR, GIF, MP4, NUMBERS):
        name = os.path.basename(f)
        size = b.sizes.get(f)
        dims = f"{size[0]} x {size[1]} px, " if size else ""
        claims = sorted(set(b.claims_used.get(f, [])) | set(BASIS.get(f, {})))
        rows.append(f"| [`{name}`]({name}) | {dims}{human(len(b.files[f]))} | {SHOWS[f]} | "
                    f"{', '.join(f'`{c}`' for c in claims) or 'all of the above'} |")
    a = b.anim
    basis = []
    for f, bs in BASIS.items():
        for cid, phrase in bs.items():
            basis.append(f"| `{os.path.basename(f)}` | `{cid}` | {phrase} |")
    return "\n".join([
        "# Images and animation for sharing",
        "",
        "Generated by `python -m analysis.media` (`make media`) from the committed measurements; do not edit. "
        "`make media-check` fails when a file here is stale, an image breaks a rule below, or a number does not "
        "come from a claim. The same build writes drafts of posts for X and LinkedIn into `social/`, which is not "
        "committed.",
        "",
        "| File | Size | What it shows | Claims it uses |",
        "|---|---|---|---|",
        *rows,
        "",
        "## Where every number comes from",
        "",
        "Every number drawn in `hero.png`, `design_space.png`, `rotator.png` and the caption band of the "
        "animation is a named value of a claim of `report/claims.py`, evaluated on the files under `results/` "
        "when the images are built; `numbers.csv` lists each one with its claim, kind (measured, estimated, "
        "derived from measured values, design value, target), stage and source file and column. The only other digits "
        "are configuration names (`lut256`), the library name (SAED 32 nm), `N = 14`, the length of the scale "
        "bar (a drawing constant) and the axis tick labels of `design_space.png` (the scale of the plotted "
        "values). The points of `design_space.png` are the rows of `results/summary/pareto_time.csv` (the "
        "registry's context), and the ringed ones are checked to be the list of claim `rq1.front_time`.",
        "",
        f"The frames of the animation are `{a['source']}`, written by `robot/render.py` (`make demo-report`) "
        f"from the trace of that run: {a['frames']} frames at {a['fps']:g} frames per second, unchanged. Their "
        "own small text (title, simulator version, playback speed, the time, angle and clock-edge readout, axis "
        "ticks) is drawn by that script from the trace and `params/robot.json`, not by this build; only the "
        "caption band above them is.",
        "",
        "Each image's wording relies on these claim statements; if one of them changes, the build stops until "
        "the image is reworded:",
        "",
        "| File | Claim | Phrase of its statement |",
        "|---|---|---|",
        *basis,
        "",
        "## Rules the build checks",
        "",
        f"- `hero.png`, `design_space.png`, `rotator.png` are {W} x {H} px (16:9).",
        f"- Every text is at least {MIN_TEXT_PX} px high in font size, i.e. at least "
        f"{MIN_TEXT_PX * PHONE_W / W:g} px when an image is shown {PHONE_W} px wide on a phone; no text leaves "
        "its image or overlaps another text.",
        f"- `arm.gif` is under {GIF_LIMIT_BYTES / 1e6:g} MB and at most {GIF_MAX_W} px wide; `arm.mp4` is H.264 "
        f"(yuv420p) and shorter than {MP4_MAX_S / 60:g} minutes.",
        "- No digit outside a claim's number, except those named above; every printed number equals its claim's "
        "current value.",
        "- No site path, host or person's name.",
        "",
        "## What the images do not show",
        "",
        "- Power and energy are tool estimates (PrimePower after layout), not silicon measurements.",
        "- Area and clock are post-synthesis numbers at the slow corner of an educational library; the layouts "
        "are drawn at the place-and-route common period, where the clock ranking of the five designs is not "
        "resolved beyond the tool noise (`results/pnr`).",
        "- The robot arm is one simulated trajectory at one load; the tracking result holds for that load only.",
        "- The rotator (a CORDIC that rotates the vector itself) is a known technique "
        "(`docs/related_work.md`); what is this project's own is this implementation and its measurements.",
        "",
        "## Reproduce",
        "",
        "```",
        "source env.sh",
        "make media          # python -m analysis.media: docs/media and the drafts in social/",
        "make media-check    # rebuild in memory and compare; check every rule",
        "python -m pytest tests/test_media*.py",
        "```",
        "",
    ])


# --------------------------------------------------------------------- main

def expected_files(root: Path = ROOT) -> tuple[Build, dict[str, bytes]]:
    b = Build(root)
    return b, b.build()


def write(root: Path = ROOT) -> list[str]:
    from analysis import social
    b, files = expected_files(root)
    d = root / MEDIA
    d.mkdir(parents=True, exist_ok=True)
    for p in sorted(d.iterdir()):
        if f"{MEDIA}/{p.name}" not in files:
            p.unlink()
    for rel, data in files.items():
        (root / rel).write_bytes(data)
    drafts = social.build(b.R, b.ctx)
    written = social.write(root, drafts)
    return sorted(files) + written


def check(root: Path = ROOT) -> list[str]:
    from analysis import social
    try:
        b, files = expected_files(root)
    except (ClaimFailure, BasisChanged, RuleBroken, KeyError, ValueError) as e:
        return [f"{type(e).__name__}: {e}"]
    problems = []
    for rel, data in sorted(files.items()):
        p = root / rel
        if not p.exists():
            problems.append(f"missing: {rel} (run `make media` and commit)")
        elif p.read_bytes() != data:
            problems.append(f"stale: {rel} (run `make media` and commit)")
    d = root / MEDIA
    for p in sorted(d.iterdir()) if d.is_dir() else []:
        if f"{MEDIA}/{p.name}" not in files:
            problems.append(f"unexpected: {MEDIA}/{p.name} (not written by the build)")
    try:
        drafts = social.build(b.R, b.ctx)
    except (BasisChanged, RuleBroken, KeyError, ValueError) as e:
        return problems + [f"{type(e).__name__} in the post drafts: {e}"]
    problems += social.stale(root, drafts)
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m analysis.media", description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="fail if docs/media is stale or a rule is broken")
    args = ap.parse_args(argv)
    if args.check:
        problems = check()
        for p in problems:
            print(p, file=sys.stderr)
        if problems:
            return 1
        print(f"{MEDIA} is up to date and every image and post draft passes its rules")
        return 0
    for rel in write():
        print(rel)
    return 0


if __name__ == "__main__":
    sys.exit(main())
