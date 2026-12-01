"""Figures drawn for the slides, at the size they are shown.

Every figure is drawn at exactly the size of its box on the slide, so a
font size in points here is a font size on the slide; no text is smaller
than MIN_FONT_PT. The data come through the registry's context
(``report.claims.Context``: the joined table results/summary/designs.csv and
the other results files, every value carrying its source file and column)
or from the named values of a claim; :class:`FigCtx` records which claims
and which files each figure read, for ``slides/figures.csv``.

Two pictures are not plots: the layouts are redrawn from the placement
extracts of results/pnr/placement with the place-and-route track's own
renderer (pnr/render_layout.py), at slide scale with slide-size labels; the
robot animation is drawn here from the RTL runs' traces of results/robot,
with the robot track's link geometry, so its text is slide-size too.
"""
from __future__ import annotations

import importlib.util
import io
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, Rectangle  # noqa: E402
from matplotlib.text import Text  # noqa: E402
from PIL import Image  # noqa: E402

from slides.layout import font_file, preview_family  # noqa: E402

DPI = 200
MIN_FONT_PT = 16.0
INK, INK2, GRID = "#191919", "#555555", "#e6e6e6"
# validated categorical palette, slots in fixed order: one hue per architecture, everywhere
ARCH_COLOR = {"lut": "#257de0", "fold": "#f47230", "pipe": "#00b894", "rfold": "#f2a600", "rpipe": "#ee7fac"}
ARCH_NAME = {"lut": "table", "fold": "folded CORDIC", "pipe": "pipelined CORDIC", "rfold": "folded rotator",
             "rpipe": "pipelined rotator"}
DEFAULTS = ("lut256", "fold14", "pipe14", "rfold14", "rpipe14")
ACCENT = "#ec4647"


def u1(row: dict) -> bool:
    """A configuration with one micro-rotation per clock (every table configuration)."""
    return row["arch"] == "lut" or row["unroll"] == "1"


def arch_of(config: str) -> str:
    return "".join(ch for ch in config.split("u")[0] if ch.isalpha()) if not config.startswith("lut") else "lut"


class FigCtx:
    """The registry's context and claim results, recording what a figure reads."""

    def __init__(self, ctx, results: dict):
        self.ctx, self.R = ctx, results
        self.claims: set[str] = set()
        self.sources: set[tuple[str, str]] = set()

    def _note(self, v):
        self.sources |= set(getattr(v, "src", ()))
        return v

    def v(self, config: str, col: str):
        return self._note(self.ctx.v(config, col))

    def val(self, cid: str, key: str):
        self.claims.add(cid)
        return self._note(self.R[cid].values[key])

    def cv(self, rel: str, row: dict, col: str):
        return self._note(self.ctx.cv(rel, row, col))

    def manifest(self):
        return self.ctx.manifest()

    def row(self, config: str) -> dict:
        return self.ctx.row(config)

    def csv(self, rel: str):
        return self.ctx.csv(rel)


_FONTS_READY = False


def setup_style() -> None:
    global _FONTS_READY
    if not _FONTS_READY:
        for fam in ("Carlito", "Liberation Sans"):
            for bold in (False, True):
                p = font_file(fam, bold)
                if p:
                    font_manager.fontManager.addfont(str(p))
        _FONTS_READY = True
    fam = preview_family()
    plt.rcParams.update({
        "font.family": [fam, "DejaVu Sans"], "font.size": 16, "axes.labelsize": 18, "axes.titlesize": 18,
        "xtick.labelsize": 16, "ytick.labelsize": 16, "legend.fontsize": 16, "axes.edgecolor": INK2,
        "axes.labelcolor": INK, "xtick.color": INK2, "ytick.color": INK2, "text.color": INK,
        "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "grid.color": GRID,
        "grid.linewidth": 1.0, "axes.axisbelow": True, "mathtext.fontset": "dejavusans",
        "svg.hashsalt": "park", "path.simplify": True, "axes.titleweight": "bold", "axes.titlelocation": "left",
    })


def min_font_pt(fig) -> float:
    sizes = [t.get_fontsize() for t in fig.findobj(Text) if t.get_visible() and t.get_text().strip()]
    return min(sizes) if sizes else float("inf")


def save_png(fig) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=DPI, facecolor="white", metadata={"Software": None})
    plt.close(fig)
    return buf.getvalue()


def _box(ax, x, y, w, h, text, fc="#ffffff", ec=INK2, size=16, bold=False, color=INK, lw=1.6):
    ax.add_patch(FancyBboxPatch((x - w / 2, y - h / 2), w, h, boxstyle="round,pad=0,rounding_size=0.06",
                                fc=fc, ec=ec, lw=lw))
    ax.text(x, y, text, ha="center", va="center", fontsize=size, fontweight="bold" if bold else "normal",
            color=color, linespacing=1.15)


def _arrow(ax, p, q, color=INK2, lw=1.8, rad=0.0, style="-|>"):
    ax.add_patch(FancyArrowPatch(p, q, arrowstyle=style, mutation_scale=18, color=color, lw=lw,
                                 connectionstyle=f"arc3,rad={rad}", shrinkA=0, shrinkB=0))


def _canvas(size):
    fig = plt.figure(figsize=size, dpi=DPI)
    ax = fig.add_axes((0, 0, 1, 1))
    ax.set_xlim(0, size[0])
    ax.set_ylim(0, size[1])
    ax.axis("off")
    return fig, ax


def _lbl(fx: FigCtx, cid: str, key: str, style: str) -> str:
    from slides.numbers import render_value
    return render_value(fx.val(cid, key), style, "slide")


# =========================================================================
# 2. The two questions: one feedback loop against a stream
# =========================================================================

def fig_question(fx: FigCtx, size):
    fig, ax = _canvas(size)
    W, H = size
    tick = _lbl(fx, "ans.conditions", "tick_us", "us")
    ax.text(0.15, H - 0.2, f"One feedback loop: one joint, a tick every {tick}", fontsize=18, fontweight="bold",
            va="top")
    bw, bh = 2.25, 0.82
    xl, xr, yt, yb = 1.45, 4.75, H - 1.25, 1.05
    _box(ax, xl, yt, bw, bh, "forward Park\n(the core)", fc="#e9f1fc", ec=ARCH_COLOR["lut"])
    _box(ax, xr, yt, bw, bh, "PI controllers\n(software)")
    _box(ax, xr, yb, bw, bh, "inverse Park\n(the core)", fc="#e9f1fc", ec=ARCH_COLOR["lut"])
    _box(ax, xl, yb, bw, bh, "motor and arm\n(simulated)")
    _arrow(ax, (xl + bw / 2, yt), (xr - bw / 2, yt))
    _arrow(ax, (xr, yt - bh / 2), (xr, yb + bh / 2))
    _arrow(ax, (xr - bw / 2, yb), (xl + bw / 2, yb))
    _arrow(ax, (xl, yb + bh / 2), (xl, yt - bh / 2))
    ax.text((xl + xr) / 2, yt + 0.12, r"$i_d, i_q$", ha="center", va="bottom", fontsize=17)
    ax.text(xr + 0.12, (yt + yb) / 2, r"$v_d, v_q$", ha="left", va="center", fontsize=17)
    ax.text((xl + xr) / 2, yb + 0.12, r"$v_\alpha, v_\beta$", ha="center", va="bottom", fontsize=17)
    ax.text(xl - 0.12, (yt + yb) / 2, r"$i_\alpha, i_\beta, \theta$", ha="right", va="center", fontsize=17)
    ax.text(0.15, 0.12, "each transform needs the result of the one before it", fontsize=16, color=INK2,
            style="italic")
    # the stream
    x0 = 6.75
    ax.plot([x0 - 0.3, x0 - 0.3], [0.15, H - 0.15], color=GRID, lw=2)
    ax.text(x0, H - 0.2, "A stream of independent vectors", fontsize=18, fontweight="bold", va="top")
    yc = H / 2 - 0.1
    core_x, core_w = x0 + 2.85, 1.5
    for k in range(3):
        cx = x0 + 0.35 + k * 0.62
        _box(ax, cx, yc, 0.5, 0.5, "", fc="#fde7dc", ec=ARCH_COLOR["fold"], lw=1.4)
    ax.text(x0 + 0.35 + 0.62, yc - 0.55, "requests", ha="center", va="top", fontsize=16, color=INK2)
    _arrow(ax, (x0 + 1.92, yc), (core_x - core_w / 2 - 0.05, yc))
    _box(ax, core_x, yc, core_w, 1.0, "Park\ncore", fc="#e9f1fc", ec=ARCH_COLOR["lut"])
    _arrow(ax, (core_x + core_w / 2 + 0.05, yc), (core_x + core_w / 2 + 0.6, yc))
    for k in range(2):
        cx = core_x + core_w / 2 + 0.95 + k * 0.62
        _box(ax, cx, yc, 0.5, 0.5, "", fc="#dff5ef", ec=ARCH_COLOR["pipe"], lw=1.4)
    ax.text(core_x + core_w / 2 + 1.26, yc - 0.55, "results", ha="center", va="top", fontsize=16, color=INK2)
    ax.text(x0, 0.12, "requests overlap inside the core: one result every II cycles", fontsize=16, color=INK2,
            style="italic")
    return fig


# =========================================================================
# 3. The transform is a rotation
# =========================================================================

def fig_transform(fx: FigCtx, size):
    fx.sources.add(("SPEC.md", "section 1: the forward and inverse equations (a diagram, no measured number)"))
    fig = plt.figure(figsize=size, dpi=DPI)
    W, H = size
    side = H - 0.2
    ax = fig.add_axes((0.1 / W, 0.1 / H, side / W, side / H))
    ax.set_xlim(-0.25, 1.25)
    ax.set_ylim(-0.25, 1.25)
    ax.set_aspect("equal")
    ax.axis("off")
    th, ph = np.radians(30), np.radians(62)
    ax.annotate("", (1.2, 0), (-0.15, 0), arrowprops=dict(arrowstyle="-|>", color=INK2, lw=1.6))
    ax.annotate("", (0, 1.2), (0, -0.15), arrowprops=dict(arrowstyle="-|>", color=INK2, lw=1.6))
    ax.text(1.2, -0.05, r"$\alpha$", fontsize=20, va="top", ha="right", color=INK2)
    ax.text(0.04, 1.2, r"$\beta$", fontsize=20, va="top", color=INK2)
    for ang, name in ((th, "d"), (th + np.pi / 2, "q")):
        ax.annotate("", (1.12 * np.cos(ang), 1.12 * np.sin(ang)), (0, 0),
                    arrowprops=dict(arrowstyle="-|>", color=ARCH_COLOR["lut"], lw=2.0))
        ax.text(1.17 * np.cos(ang), 1.17 * np.sin(ang), name, fontsize=20, color=ARCH_COLOR["lut"],
                ha="center", va="center", fontweight="bold")
    vx, vy = np.cos(ph), np.sin(ph)
    ax.annotate("", (vx, vy), (0, 0), arrowprops=dict(arrowstyle="-|>", color=ACCENT, lw=2.6))
    ax.text(vx + 0.04, vy + 0.02, "i", fontsize=22, color=ACCENT, fontweight="bold", style="italic")
    proj = np.cos(ph - th)
    ax.plot([vx, proj * np.cos(th)], [vy, proj * np.sin(th)], ls="--", color=ACCENT, lw=1.4)
    arc = np.linspace(0, th, 30)
    ax.plot(0.32 * np.cos(arc), 0.32 * np.sin(arc), color=INK, lw=1.4)
    ax.text(0.36 * np.cos(th / 2), 0.36 * np.sin(th / 2), r"$\theta$", fontsize=20, va="center")
    tx = side + 0.6
    lines = [("Forward (mode 0): current into the rotor frame", 18, "bold"),
             (r"$i_d = x\,\cos\theta + y\,\sin\theta$", 22, "normal"),
             (r"$i_q = -x\,\sin\theta + y\,\cos\theta$", 22, "normal"),
             ("Inverse (mode 1): voltage back to the stator frame", 18, "bold"),
             (r"$v_\alpha = x\,\cos\theta - y\,\sin\theta$", 22, "normal"),
             (r"$v_\beta = x\,\sin\theta + y\,\cos\theta$", 22, "normal")]
    y = H - 0.35
    for text, fs, w in lines:
        fig.text(tx / W, y / H, text, fontsize=fs, fontweight=w, va="center")
        y -= 0.58 if fs > 20 else 0.52
    return fig


# =========================================================================
# 4. The three architectures of the brief
# =========================================================================

def fig_architectures(fx: FigCtx, size):
    """The brief's three engines and the shared datapath at register level: grey boxes are registers, hatched
    ones alignment registers carrying x, y and mode beside the angle path, white boxes logic."""
    fig, ax = _canvas(size)
    W, H = size
    rows = [("lut256", "Table", 3.0), ("fold14", "Folded CORDIC", 1.86), ("pipe14", "Pipelined CORDIC", 0.72)]
    dp_x0, dp_x1 = 9.55, W - 0.05
    out_x = {}
    for cfg, name, y in rows:
        lat = _lbl(fx, "cyc.contract", f"lat_{cfg}", "int")
        ii = _lbl(fx, "cyc.contract", f"ii_{cfg}", "int")
        ax.text(0.05, y + 0.2, name, fontsize=18, fontweight="bold", va="center", color=INK)
        ax.text(0.05, y - 0.17, f"{cfg}: latency {lat}, II {ii}", fontsize=16, va="center", color=INK2)
        col = ARCH_COLOR[arch_of(cfg)]
        light = {"lut": "#e9f1fc", "fold": "#fde7dc", "pipe": "#dff5ef"}[arch_of(cfg)]
        ya, yl = y - 0.4, y + 0.1           # alignment strip, main path
        if cfg.startswith("lut"):
            _box(ax, 3.1, yl, 1.08, 0.5, "phase grid", fc=light, ec=col)
            _box(ax, 4.33, yl, 1.0, 0.5, "ROM a, b", fc=light, ec=col)
            _reg(ax, 5.35, yl, 0.62, 0.5, "a b")
            _box(ax, 6.45, yl, 1.0, 0.5, "signs (q)", fc=light, ec=col)
            _reg(ax, 7.6, yl, 0.75, 0.5, "cos sin")
            for a, b in ((3.64, 3.83), (4.83, 5.04), (5.66, 5.95), (6.95, 7.22)):
                _arrow(ax, (a, yl), (b, yl))
            for x in (5.35, 7.6):
                _reg(ax, x, ya, 0.8, 0.34, "x y m", fc="white", hatch="//", size=16)
            last = 7.98
        elif cfg.startswith("fold"):
            _box(ax, 3.1, yl, 1.08, 0.5, "load z0", fc=light, ec=col)
            _mux(ax, 3.85, yl, h=0.6, w=0.26)
            _reg(ax, 4.45, yl, 0.62, 0.5, "x y z")
            _box(ax, 5.62, yl, 1.36, 0.5, "micro-rot. × N", fc=light, ec=col)
            ax.add_patch(FancyArrowPatch((5.6, yl + 0.25), (3.82, yl + 0.28), connectionstyle="arc3,rad=0.22",
                                         arrowstyle="-|>", mutation_scale=14, color=col, lw=1.8))
            _box(ax, 6.84, yl, 0.72, 0.5, "post", fc=light, ec=col)
            _reg(ax, 7.6, yl, 0.75, 0.5, "cos sin")
            for a, b in ((3.64, 3.72), (3.98, 4.14), (4.76, 4.94), (6.3, 6.48), (7.2, 7.22)):
                _arrow(ax, (a, yl), (b, yl))
            for x in (4.45, 7.6):
                _reg(ax, x, ya, 0.8, 0.34, "x y m", fc="white", hatch="//", size=16)
            last = 7.98
        else:
            _box(ax, 3.1, yl, 1.08, 0.5, "pre", fc=light, ec=col)
            xs = [3.95, 5.35, 6.55]
            for k, x in enumerate(xs):
                _reg(ax, x, yl, 0.6, 0.5, "z" if k == 0 else "x y z")
                _reg(ax, x, ya, 0.8, 0.34, "x y m", fc="white", hatch="//", size=16)
            _box(ax, 4.65, yl, 0.6, 0.5, "step", fc=light, ec=col, size=16)
            ax.text(5.95, yl, "...", ha="center", va="center", fontsize=20, color=INK2)
            _box(ax, 7.3, yl, 0.62, 0.5, "post", fc=light, ec=col)
            _reg(ax, 8.15, yl, 0.75, 0.5, "cos sin")
            for a, b in ((3.64, 3.65), (4.25, 4.35), (4.95, 5.05), (6.85, 6.99), (7.61, 7.77)):
                _arrow(ax, (a, yl), (b, yl))
            last = 8.53
        out_x[cfg] = (last, yl)
    ax.add_patch(FancyBboxPatch((dp_x0, 0.1), dp_x1 - dp_x0, H - 0.2, boxstyle="round,pad=0,rounding_size=0.08",
                                fc="#f6f6f6", ec=INK, lw=1.8))
    cx = (dp_x0 + dp_x1) / 2
    ax.text(cx, H - 0.3, "Shared datapath", fontsize=18, fontweight="bold", ha="center", va="center")
    _box(ax, cx, 2.62, dp_x1 - dp_x0 - 0.45, 0.5, "× 4, 16 x 18", fc="#fde3e3", ec=ACCENT)
    _reg(ax, cx, 1.95, dp_x1 - dp_x0 - 0.9, 0.48, "4 products")
    _box(ax, cx, 1.27, dp_x1 - dp_x0 - 0.45, 0.5, "add, round, saturate", fc="#ffffff")
    _reg(ax, cx, 0.58, dp_x1 - dp_x0 - 1.3, 0.48, "u v")
    for a, b in ((2.37, 2.19), (1.71, 1.52), (1.02, 0.82)):
        _arrow(ax, (cx, a), (cx, b))
    for cfg, (x, y) in out_x.items():
        _arrow(ax, (x, y), (dp_x0 - 0.02, y), lw=2.0)
    return fig


# =========================================================================
# 5. Verification
# =========================================================================

def fig_verification(fx: FigCtx, size):
    fig = plt.figure(figsize=size, dpi=DPI)
    W, H = size
    ax = fig.add_axes((3.6 / W, 0.75 / H, (W - 5.4) / W, (H - 1.2) / H))
    items = [("regression, VCS", fx.val("ver.regression", "vcs_tx")),
             ("regression, Xcelium", fx.val("ver.regression", "xrun_tx")),
             ("accuracy sweep", fx.val("ver.experiments", "acc_tx")),
             ("cycle experiments", fx.val("ver.experiments", "cyc_tx")),
             ("gate-level netlists", fx.val("ver.gate", "gls_tx")),
             ("robot loop", fx.val("ver.robot", "tx"))]
    labels = [a for a, _ in items][::-1]
    vals = [float(b) for _, b in items][::-1]
    yy = np.arange(len(vals))
    ax.barh(yy, vals, height=0.62, color=ARCH_COLOR["lut"])
    ax.set_xscale("log")
    ax.set_xlim(1e4, 4e8)
    ax.set_yticks(yy, labels)
    ax.tick_params(axis="y", length=0, labelsize=16, labelcolor=INK)
    ax.grid(axis="y", visible=False)
    for y, v in zip(yy, vals):
        ax.text(v * 1.15, y, f"{v:,.0f}", va="center", fontsize=16)
    mm = _lbl(fx, "ver.regression", "mismatches", "int")
    ax.set_xlabel(f"transactions compared with the integer model (log scale); mismatches in every set: {mm}")
    return fig


# =========================================================================
# 6. Accuracy
# =========================================================================

def _peak(fx, cfg):
    return float(fx.v(cfg, "acc_peak_err_pu"))


def fig_accuracy(fx: FigCtx, size):
    fig = plt.figure(figsize=size, dpi=DPI)
    W, H = size
    target = float(fx.val("rq1.target", "target"))
    half = float(fx.val("tech.iterations", "half_lsb"))
    fx.claims |= {"tech.depth", "tech.iterations"}
    man = [r for r in fx.manifest() if u1(r)]
    a1 = fig.add_axes((1.25 / W, 0.85 / H, 4.6 / W, (H - 1.3) / H))
    a2 = fig.add_axes((7.35 / W, 0.85 / H, 4.75 / W, (H - 1.3) / H))
    lut = sorted((r for r in man if r["arch"] == "lut"), key=lambda r: int(r["precision"]))
    x = [float(fx.v(r["config"], "rom_intervals")) for r in lut]
    y = [_peak(fx, r["config"]) for r in lut]
    ok = [r["acc_meets_target"] == "pass" for r in lut]
    a1.plot(x, y, color=ARCH_COLOR["lut"], lw=2.2, zorder=2)
    a1.scatter([a for a, o in zip(x, ok) if o], [b for b, o in zip(y, ok) if o], s=90, color=ARCH_COLOR["lut"],
               zorder=3, edgecolor="white", lw=1.5)
    a1.scatter([a for a, o in zip(x, ok) if not o], [b for b, o in zip(y, ok) if not o], s=90, facecolor="white",
               edgecolor=ARCH_COLOR["lut"], lw=2, zorder=3)
    a1.set_xscale("log", base=2)
    a1.set_xticks(x, [f"{int(v)}" for v in x])
    a1.minorticks_off()
    a1.set_xlabel("quarter-wave table intervals")
    for ax_ in (a1, a2):
        ax_.set_yscale("log")
        ax_.axhline(target, color=INK, ls="--", lw=1.6)
        ax_.set_ylim(2e-5, 6e-2)
    a1.set_ylabel("peak error (p.u.)")
    a1.text(x[-1], target * 1.25, "target", ha="right", va="bottom", fontsize=16)
    for arch, n_lo in (("fold", 6), ("rfold", 8)):
        rows = sorted((r for r in man if r["arch"] == arch), key=lambda r: int(r["precision"]))
        xs = [int(r["precision"]) for r in rows]
        ys = [_peak(fx, r["config"]) for r in rows]
        oks = [r["acc_meets_target"] == "pass" for r in rows]
        col = ARCH_COLOR[arch]
        a2.plot(xs, ys, color=col, lw=2.2, marker="o" if arch == "fold" else "s", ms=0, zorder=2)
        a2.scatter([a for a, o in zip(xs, oks) if o], [b for b, o in zip(ys, oks) if o], s=90, color=col,
                   marker="o" if arch == "fold" else "s", zorder=3, edgecolor="white", lw=1.5)
        a2.scatter([a for a, o in zip(xs, oks) if not o], [b for b, o in zip(ys, oks) if not o], s=90,
                   facecolor="white", edgecolor=col, lw=2, marker="o", zorder=3)
    a2.axhline(half, color=INK2, ls=":", lw=1.8)
    a2.text(6.1, half * 1.3, "output rounding: half an LSB", ha="left", va="bottom", fontsize=16, color=INK2)
    a2.text(16, target * 1.25, "target", ha="right", va="bottom", fontsize=16)
    from matplotlib.lines import Line2D
    a2.legend(handles=[Line2D([], [], color=ARCH_COLOR["fold"], lw=2.4, marker="o", ms=9, label="CORDIC"),
                       Line2D([], [], color=ARCH_COLOR["rfold"], lw=2.4, marker="s", ms=9, label="rotator")],
              loc="upper right", bbox_to_anchor=(1.0, 0.74), frameon=False, fontsize=16)
    a2.set_xticks([6, 8, 10, 12, 14, 16])
    a2.set_xlabel("micro-rotations N")
    a1.set_title("Table depth", pad=8)
    a2.set_title("Iteration count (folded = pipelined)", pad=8)
    a1.text(0.03, 0.06, "hollow: misses the target", transform=a1.transAxes, ha="left", fontsize=16, color=INK2)
    return fig


# =========================================================================
# 7. Area at equal accuracy (the brief's three)
# =========================================================================

def fig_area_accuracy(fx: FigCtx, size):
    fig = plt.figure(figsize=size, dpi=DPI)
    W, H = size
    ax = fig.add_axes((1.45 / W, 0.85 / H, (W - 4.4) / W, (H - 1.15) / H))
    target = float(fx.val("rq1.target", "target"))
    fx.claims.add("rq1.brief_order")
    man = [r for r in fx.manifest() if u1(r)]
    ends = {}
    for arch in ("lut", "fold", "pipe"):
        rows = sorted((r for r in man if r["arch"] == arch), key=lambda r: int(r["precision"]))
        xs = [_peak(fx, r["config"]) for r in rows]
        ys = [float(fx.v(r["config"], "syn_common_area_um2")) / 1e3 for r in rows]
        oks = [r["acc_meets_target"] == "pass" for r in rows]
        col = ARCH_COLOR[arch]
        ax.plot(xs, ys, color=col, lw=2.4, zorder=2)
        ax.scatter([a for a, o in zip(xs, oks) if o], [b for b, o in zip(ys, oks) if o], s=100, color=col,
                   edgecolor="white", lw=1.5, zorder=3)
        ax.scatter([a for a, o in zip(xs, oks) if not o], [b for b, o in zip(ys, oks) if not o], s=100,
                   facecolor="white", edgecolor=col, lw=2, zorder=3)
        ends[arch] = (xs[-1], ys[-1])
    lut = float(fx.val("rq1.brief_order", "lut")) / 1e3
    pipe = float(fx.val("rq1.brief_order", "pipe")) / 1e3
    fmin = float(fx.val("rq1.brief_order", "fold_min")) / 1e3
    fmax = float(fx.val("rq1.brief_order", "fold_max")) / 1e3
    lname = fx.R["rq1.brief_order"].values["lut_name"]
    pname = fx.R["rq1.brief_order"].values["pipe_name"]
    ax.scatter([_peak(fx, lname)], [lut], s=420, facecolor="none", edgecolor=INK, lw=2, zorder=4)
    ax.scatter([_peak(fx, pname)], [pipe], s=420, facecolor="none", edgecolor=INK, lw=2, zorder=4)
    ax.axvline(target, color=INK, ls="--", lw=1.6)
    ax.text(target * 0.9, 44, "target", ha="left", va="top", fontsize=16)
    half = float(fx.val("ans.cost_conditions", "half"))
    ax.axvline(half, color=INK2, ls=":", lw=1.8)
    ax.text(half * 0.9, 39.5, "half the\ntarget", ha="left", va="top", fontsize=16, color=INK2)
    ax.set_xscale("log")
    ax.invert_xaxis()
    ax.set_xlim(5e-2, 4e-5)
    ax.set_ylim(12, 45)
    ax.set_xlabel("peak error (p.u., log scale): more accurate to the right")
    ax.set_ylabel("cell area (thousand µm²)")
    ax.annotate(f"{lname} (cheapest table)", (_peak(fx, lname), lut), (2.2e-3, 13.6), fontsize=16,
                arrowprops=dict(arrowstyle="-", color=INK2, lw=1.2), va="center")
    ax.annotate(f"{pname} (cheapest pipelined)", (_peak(fx, pname), pipe), (2.0e-3, 28.0), fontsize=16,
                arrowprops=dict(arrowstyle="-", color=INK2, lw=1.2), va="center")
    ax.text(ends["fold"][0], fmax + 1.0, "folded: every N within the variation", ha="right", va="bottom", fontsize=16)
    ax_l = fig.add_axes(((W - 2.75) / W, 0.85 / H, 2.65 / W, (H - 1.15) / H))
    ax_l.axis("off")
    for k, arch in enumerate(("pipe", "fold", "lut")):
        yk = 0.92 - k * 0.15
        ax_l.plot([0.0, 0.16], [yk, yk], color=ARCH_COLOR[arch], lw=3, transform=ax_l.transAxes)
        ax_l.text(0.22, yk, ARCH_NAME[arch], va="center", fontsize=16, transform=ax_l.transAxes)
    ax_l.text(0.0, 0.0, "ring: cheapest\nmeeting the target\nhollow: misses it", fontsize=16, color=INK2,
              transform=ax_l.transAxes, va="bottom")
    return fig


# =========================================================================
# 8. Folding against pipelining
# =========================================================================

def fig_folding(fx: FigCtx, size):
    fig = plt.figure(figsize=size, dpi=DPI)
    W, H = size
    ax = fig.add_axes((4.9 / W, 0.85 / H, (W - 6.0) / W, (H - 1.1) / H))
    items = [("cell area", "fold_area_ratio", False), ("flip-flops", "fold_ff_ratio", False),
             ("latency", "fold_latency_ratio", False), ("initiation interval", "fold_ii_ratio", False),
             ("energy per transform (estimate)", "fold_energy_pre", True),
             ("power at the robot's duty (estimate)", "fold_duty_power", True)]
    items = items[::-1]
    yy = np.arange(len(items))
    for y, (lab, key, est) in zip(yy, items):
        v = float(fx.val("tech.folding", key))
        col = ARCH_COLOR["fold"]
        ax.barh(y, np.log10(v) if v != 1 else 0.0, left=0, height=0.6, color=col if not est else "white",
                edgecolor=col, hatch="//" if est else None, lw=1.8)
        txt = "×" + (f"{v:.2f}" if v < 10 else f"{v:.0f}")
        if abs(v - 1) < 1e-9:
            txt = "×1 (equal)"
        ax.text(np.log10(v) + (0.04 if v >= 1 else -0.04), y, txt, va="center",
                ha="left" if v >= 1 else "right", fontsize=17, fontweight="bold")
    ax.axvline(0, color=INK, lw=1.6)
    ax.set_yticks(yy, [a for a, _, _ in items])
    ax.tick_params(axis="y", length=0, labelcolor=INK)
    ax.grid(axis="y", visible=False)
    ticks = [0.1, 0.25, 0.5, 1, 2, 5, 10, 20]
    ax.set_xticks(np.log10(ticks), ["×" + f"{t:g}" for t in ticks])
    ax.set_xlim(np.log10(0.08), np.log10(30))
    ax.set_xlabel("fold14 relative to pipe14 (log scale)")
    return fig


# =========================================================================
# 9. Where the area goes: the multipliers, and the rotators without them
# =========================================================================

BLOCKS = [("four multipliers", ACCENT), ("rest of the datapath", "#f6c4c4"), ("sine ROMs", "#5f5f5f"),
          ("angle engine", "#aaaaaa"), ("rotator", "#6a4ce2"), ("other", "#dddddd")]


def block_areas(fx: FigCtx, cfg: str) -> list[float]:
    tot = float(fx.v(cfg, "syn_common_area_um2"))

    def g(col):
        r = fx.row(cfg)
        return float(fx.v(cfg, col)) if r.get(col, "") not in ("", None) else 0.0
    mult = g("syn_common_area_multipliers_um2")
    dp = g("syn_common_area_datapath_um2")
    rom = g("syn_common_area_rom_um2")
    eng = g("syn_common_area_engine_um2")
    rot = g("syn_common_area_rotator_um2")
    other = tot - dp - rom - eng - rot
    if other < -0.01 * tot:
        raise ValueError(f"{cfg}: the blocks add up to more than the total ({other:.1f} µm²)")
    return [mult, dp - mult, rom, eng, rot, max(other, 0.0)]


def fig_blocks(fx: FigCtx, size):
    fig = plt.figure(figsize=size, dpi=DPI)
    W, H = size
    ax = fig.add_axes((1.4 / W, 1.25 / H, (W - 1.6) / W, (H - 1.4) / H))
    fx.claims |= {"arch.motivation", "tech.rotator", "table.area_blocks"}
    cfgs = list(DEFAULTS)[::-1]
    yy = np.arange(len(cfgs))
    for y, cfg in zip(yy, cfgs):
        parts = block_areas(fx, cfg)
        left = 0.0
        for (name, col), a in zip(BLOCKS, parts):
            if a <= 0:
                continue
            ax.barh(y, a / 1e3, left=left, height=0.62, color=col, edgecolor="white", lw=1.5)
            left += a / 1e3
        tot = float(fx.v(cfg, "syn_common_area_um2"))
        ax.text(left + 0.3, y, f"{tot:,.0f} µm²", va="center", fontsize=16)
    ax.set_yticks(yy, cfgs)
    ax.tick_params(axis="y", length=0, labelcolor=INK, labelsize=17)
    ax.grid(axis="y", visible=False)
    ax.set_xlim(0, 42)
    ax.set_xlabel("cell area at the common clock (thousand µm²)")
    from matplotlib.patches import Patch
    fig.legend(handles=[Patch(color=c, label=n) for n, c in BLOCKS], loc="lower left", ncol=6, frameon=False,
               bbox_to_anchor=(0.1 / W, 0.0), handlelength=1.0, columnspacing=1.0, fontsize=16)
    return fig


def _reg(ax, x, y, w, h, label, fc="#d9d9d9", hatch=None, size=16):
    """A register: a filled box with a clock triangle on its lower edge (hatched: an alignment register)."""
    if hatch:
        ax.add_patch(Rectangle((x - w / 2, y - h / 2), w, h, fc=fc, ec="#b5b5b5", lw=0, hatch=hatch))
        ax.add_patch(Rectangle((x - w / 2, y - h / 2), w, h, fc="none", ec=INK, lw=1.6))
    else:
        ax.add_patch(Rectangle((x - w / 2, y - h / 2), w, h, fc=fc, ec=INK, lw=1.6))
    t = 0.11
    ax.add_patch(plt.Polygon([(x - t, y - h / 2), (x + t, y - h / 2), (x, y - h / 2 + t * 1.2)], closed=True,
                             fc="white", ec=INK, lw=1.2))
    ax.text(x, y + 0.06, label, ha="center", va="center", fontsize=size, color=INK, linespacing=1.1,
            bbox=dict(boxstyle="square,pad=0.05", fc="white", ec="none") if hatch else None)


def _mux(ax, x, y, h=0.9, w=0.32):
    ax.add_patch(plt.Polygon([(x - w / 2, y + h / 2), (x + w / 2, y + h / 2 - 0.14), (x + w / 2, y - h / 2 + 0.14),
                              (x - w / 2, y - h / 2)], closed=True, fc="white", ec=INK, lw=1.6))


ROT_LIGHT = "#d7cff8"
ROT_DARK = "#6a4ce2"
ROT_BLOCKS = [("four multipliers", ACCENT), ("rest of datapath", "#f6c4c4"), ("angle engine", "#aaaaaa"),
              ("gain correction", "#b7a8f2"), ("rotation", ROT_DARK), ("other", "#dddddd")]


def rotator_blocks(fx: FigCtx, cfg: str) -> list[float]:
    """Cell area of ``cfg`` split as ROT_BLOCKS (the input-scaling cone of a rotator is its gain correction)."""
    r = fx.row(cfg)

    def g(col):
        return float(fx.v(cfg, col)) if r.get(col, "") not in ("", None) else 0.0
    tot = g("syn_common_area_um2")
    mult, dp, eng, rot = (g("syn_common_area_multipliers_um2"), g("syn_common_area_datapath_um2"),
                          g("syn_common_area_engine_um2"), g("syn_common_area_rotator_um2"))
    gain = g("syn_common_area_input_scaling_um2") if rot else 0.0
    other = tot - dp - eng - rot
    if other < -0.01 * tot or gain > rot:
        raise ValueError(f"{cfg}: the blocks do not add up ({other:.1f} µm²)")
    return [mult, dp - mult, eng, gain, rot - gain, max(other, 0.0)]


def fig_rotator(fx: FigCtx, size):
    """Left: the folded rotator at register level. Right: where the area goes, CORDIC against rotator."""
    W, H = size
    fig, ax = _canvas(size)
    fx.claims |= {"tech.rotator", "table.area_blocks"}
    ax.text(0.05, H - 0.12, "Folded rotator (rfold14), registers shaded", fontsize=17, fontweight="bold", va="top")
    yt, yb = H - 1.15, 0.95
    ax.text(0.05, yt, "x, y", fontsize=17, va="center")
    _box(ax, 2.07, yt, 1.75, 0.78, "× X0, a constant\n(gain correction)", fc=ROT_LIGHT, ec=ROT_DARK)
    _arrow(ax, (0.55, yt), (1.19, yt))
    ax.text(0.05, yb, "θ, mode", fontsize=17, va="center")
    _box(ax, 2.07, yb, 1.75, 0.62, "quadrant, z0", fc="white")
    _arrow(ax, (0.93, yb), (1.19, yb))
    tx, ty = 3.3, (yt + yb) / 2 + 0.2
    _box(ax, tx, ty, 0.78, 0.62, "¼ turn", fc="white")
    _arrow(ax, (2.95, yt), (tx - 0.39, ty + 0.2))
    _arrow(ax, (2.95, yb), (tx - 0.39, ty - 0.2))
    mx, my = 4.0, ty
    _mux(ax, mx, my)
    _arrow(ax, (tx + 0.39, my), (mx - 0.16, my))
    _reg(ax, 4.62, my, 0.62, 1.15, "x\ny\nz")
    _arrow(ax, (mx + 0.16, my), (4.31, my))
    _box(ax, 5.68, my, 1.0, 0.9, "1 micro-\nrotation", fc=ROT_LIGHT, ec=ROT_DARK)
    _arrow(ax, (4.93, my), (5.18, my))
    ax.add_patch(FancyArrowPatch((5.68, my + 0.45), (mx - 0.02, my + 0.42), connectionstyle="arc3,rad=0.45",
                                 arrowstyle="-|>", mutation_scale=16, color=ROT_DARK, lw=1.8))
    ax.text(4.85, my + 1.02, "N times", ha="center", va="bottom", fontsize=16, color=INK2)
    _box(ax, 4.62, 0.42, 1.15, 0.55, "round, sat.", fc="white")
    _arrow(ax, (4.62, my - 0.58), (4.62, 0.70))
    _reg(ax, 5.85, 0.42, 0.62, 0.55, "u v", size=16)
    _arrow(ax, (5.2, 0.42), (5.54, 0.42))
    ax.plot([6.45, 6.45], [0.15, H - 0.15], color=GRID, lw=2)
    # right: area split
    a = fig.add_axes((7.85 / W, 1.32 / H, (W - 8.4) / W, (H - 1.75) / H))
    cfgs = ["rpipe14", "pipe14", "rfold14", "fold14"]
    for y, cfg in enumerate(cfgs):
        left = 0.0
        for (name, col), v in zip(ROT_BLOCKS, rotator_blocks(fx, cfg)):
            if v > 0:
                a.barh(y, v / 1e3, left=left, height=0.62, color=col, edgecolor="white", lw=1.2)
                left += v / 1e3
        a.text(left + 0.5, y, f"{float(fx.v(cfg, 'syn_common_area_um2')) / 1e3:.1f}", va="center", fontsize=16)
    a.set_yticks(range(len(cfgs)), cfgs)
    a.tick_params(axis="y", length=0, labelcolor=INK, labelsize=17)
    a.grid(axis="y", visible=False)
    a.set_xlim(0, 44)
    a.set_title("Cell area, thousand µm² (common clock)", pad=6)
    from matplotlib.patches import Patch
    fig.legend(handles=[Patch(color=c, label=n) for n, c in ROT_BLOCKS], loc="lower left", ncol=3, frameon=False,
               bbox_to_anchor=(6.6 / W, -0.03), handlelength=0.8, columnspacing=0.7, fontsize=16,
               labelspacing=0.15, handletextpad=0.4)
    return fig


# =========================================================================
# 10. Unfolding
# =========================================================================

UNROLLS = ("1", "2", "4", "7", "14")


def _unroll_cfg(arch: str, u: str) -> str:
    return f"{arch}14" + ("" if u == "1" else f"u{u}")


def fig_unfolding(fx: FigCtx, size):
    fig = plt.figure(figsize=size, dpi=DPI)
    W, H = size
    fx.claims |= {"tech.unfold_folded", "cost.unfold_latency"}
    a1 = fig.add_axes((1.15 / W, 0.85 / H, 4.4 / W, (H - 1.3) / H))
    a2 = fig.add_axes((7.0 / W, 0.85 / H, 3.65 / W, (H - 1.3) / H))
    xs = np.arange(len(UNROLLS))
    for arch in ("fold", "rfold"):
        ys = [float(fx.v(_unroll_cfg(arch, u), "time_per_transform_ns")) for u in UNROLLS]
        a1.plot(xs, ys, color=ARCH_COLOR[arch], lw=2.4, marker="o" if arch == "fold" else "s", ms=9,
                markeredgecolor="white")
    a1.set_ylim(0, 32)
    a1.set_title("Time per transform (II × clock)", pad=8)
    a1.set_ylabel("ns")
    for arch in ("fold", "pipe", "rfold", "rpipe"):
        ys = [float(fx.v(_unroll_cfg(arch, u), "latency_ns")) for u in UNROLLS]
        a2.plot(xs, ys, color=ARCH_COLOR[arch], lw=2.4, marker={"fold": "o", "pipe": "^", "rfold": "s",
                                                                 "rpipe": "D"}[arch], ms=8, markeredgecolor="white")
    a2.set_ylim(0, 85)
    a2.set_title("Latency of one transform", pad=8)
    a2.set_ylabel("ns")
    for a in (a1, a2):
        a.set_xticks(xs, UNROLLS)
        a.set_xlabel("UNROLL (micro-rotations per clock)")
        a.set_xlim(-0.3, len(UNROLLS) - 0.4)
    ax_l = fig.add_axes(((W - 1.5) / W, 0.85 / H, 1.45 / W, (H - 1.3) / H))
    ax_l.axis("off")
    for k, arch in enumerate(("fold", "pipe", "rfold", "rpipe")):
        yk = 0.9 - k * 0.24
        ax_l.plot([0.0, 0.22], [yk, yk], color=ARCH_COLOR[arch], lw=3, transform=ax_l.transAxes)
        ax_l.text(0.3, yk, arch + "14", va="center", fontsize=16, transform=ax_l.transAxes)
    return fig


# =========================================================================
# 11. Power and the coefficient hold
# =========================================================================

def fig_power(fx: FigCtx, size):
    fig = plt.figure(figsize=size, dpi=DPI)
    W, H = size
    fx.claims |= {"pnr.energy", "lim.estimates"}
    a1 = fig.add_axes((1.15 / W, 1.05 / H, 4.9 / W, (H - 1.5) / H))
    a2 = fig.add_axes((7.6 / W, 1.05 / H, (W - 7.85) / W, (H - 1.5) / H))
    xs = np.arange(len(DEFAULTS))
    pre = [float(fx.v(c, "gls_energy_per_transform_pj")) for c in DEFAULTS]
    post = [float(fx.v(c, "pnr_energy_per_transform_pj")) for c in DEFAULTS]
    for x, c, a, b in zip(xs, DEFAULTS, pre, post):
        col = ARCH_COLOR[arch_of(c)]
        a1.bar(x - 0.2, a, width=0.38, color="white", edgecolor=col, hatch="//", lw=1.8)
        a1.bar(x + 0.2, b, width=0.38, color=col, edgecolor="white", lw=1.0)
    a1.set_xticks(xs, DEFAULTS)
    a1.tick_params(axis="x", length=0, labelcolor=INK)
    a1.set_ylabel("pJ per transform")
    a1.set_title("Energy per transform (estimates)", pad=8)
    a1.set_ylim(0, 150)
    a1.grid(axis="x", visible=False)
    a1.text(0.98, 0.97, "hatched: before layout\nfilled: after layout", transform=a1.transAxes, fontsize=16,
            color=INK2, va="top", ha="right")
    # the hold: power difference in the parts it changes, against the transform rate
    duty = float(fx.val("cost.hold", "duty_rate"))
    extra = float(fx.val("cost.hold", "duty_extra"))
    saved = float(fx.val("cost.hold", "energy_saved_parts"))
    be = float(fx.val("cost.hold", "break_even"))
    rate = np.logspace(3.0, 6.5, 300)
    diff = extra - (rate - duty) * saved * 1e-6
    a2.plot(rate, diff, color=ARCH_COLOR["fold"], lw=2.6)
    a2.axhline(0, color=INK, lw=1.4)
    a2.set_xscale("log")
    a2.set_ylim(-40, 40)
    a2.set_xlim(rate[0], rate[-1])
    a2.axvline(duty, color=INK2, ls="--", lw=1.6)
    a2.axvline(be, color=INK2, ls=":", lw=1.8)
    a2.text(duty * 1.12, 37, "robot", fontsize=16, va="top")
    a2.text(be * 0.9, -37, "break-even", fontsize=16, va="bottom", ha="right")
    a2.text(rate[0] * 1.15, 3, "hold costs power", ha="left", va="bottom", fontsize=16, color=INK2)
    a2.text(rate[0] * 1.15, -3, "hold saves power", ha="left", va="top", fontsize=16, color=INK2)
    a2.set_xlabel("transforms per second (log scale)")
    a2.set_ylabel("µW")
    a2.set_title("fold14: the hold's effect on power", pad=8)
    return fig


# =========================================================================
# 12. Layout
# =========================================================================

def _render_layout_module(root: Path):
    spec = importlib.util.spec_from_file_location("render_layout", root / "pnr" / "render_layout.py")
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(root / "pnr"))
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(root / "pnr"))
    return mod


def fig_layout(fx: FigCtx, size, root: Path):
    rl = _render_layout_module(root)
    exts = [e for e in rl.load_extracts(sorted((root / "results/pnr/placement").glob("*.json.gz")))
            if e["config"] in DEFAULTS]
    exts.sort(key=lambda e: DEFAULTS.index(e["config"]))
    fx.sources.add(("results/pnr/placement", "cells, die, core (placement extracts)"))
    fx.claims |= {"pnr.closure", "pnr.effects"}
    W, H = size
    legend_w, top, bottom = 2.55, 1.05, 0.1
    col = (W - legend_w) / len(exts)
    dies = [e["die"] for e in exts]
    widths_um = [d[2] - d[0] for d in dies]
    heights_um = [d[3] - d[1] for d in dies]
    scale = min((H - top - bottom) / max(heights_um), (col - 0.2) / max(widths_um))   # inches per um, one scale
    fig = plt.figure(figsize=size, dpi=DPI)
    for k, (e, wu, hu) in enumerate(zip(exts, widths_um, heights_um)):
        w, h = wu * scale, hu * scale
        cx = col * (k + 0.5)
        ax = fig.add_axes(((cx - w / 2) / W, (H - top - h) / H, w / W, h / H))
        rl.draw_core(ax, e, "blocks", rom_labels=False, scale=scale * DPI)
        cfg = e["config"]
        clk = _lbl(fx, "pnr.closure", f"pnr_{cfg}", "ns3")
        area = float(fx.v(cfg, "pnr_cell_area_um2"))
        fig.text(cx / W, (H - 0.05) / H, cfg, ha="center", va="top", fontsize=19, fontweight="bold")
        fig.text(cx / W, (H - 0.40) / H, f"closes at {clk}", ha="center", va="top", fontsize=16)
        fig.text(cx / W, (H - 0.69) / H, f"{area:,.0f} µm² cells", ha="center", va="top", fontsize=16,
                 color=INK2)
    from matplotlib.patches import Patch
    present = sorted(set().union(*(rl.present_classes(e) for e in exts)), key=rl.DISPLAY_ORDER.index)
    short = {"table": "sine table engine", "cordic": "CORDIC engine", "datapath": "multiplier datapath",
             "rotator": "rotator", "clock": "clock tree", "remainder": "other"}
    fig.legend(handles=[Patch(color=rl.COLOURS[c], label=short[c]) for c in present], loc="upper left",
               ncol=1, frameon=False, bbox_to_anchor=((W - legend_w + 0.1) / W, (H - top + 0.05) / H),
               handlelength=1.0, fontsize=16, labelspacing=0.45)
    bar_um = 50.0
    x0 = W - legend_w + 0.25
    fig.add_artist(Rectangle((x0 / W, 0.55 / H), bar_um * scale / W, 0.05 / H, color=INK,
                             transform=fig.transFigure))
    fig.text((x0 + bar_um * scale + 0.12) / W, 0.575 / H, "50 µm", ha="left", va="center", fontsize=16)
    fig.text(x0 / W, 0.12 / H, "all five at one scale", ha="left", va="bottom", fontsize=16, color=INK2)
    return fig


# =========================================================================
# 14. The answer
# =========================================================================

def fig_answer(fx: FigCtx, size):
    fig = plt.figure(figsize=size, dpi=DPI)
    W, H = size
    fx.claims |= {"rq2.answer", "ans.fold_price"}
    a1 = fig.add_axes((1.4 / W, 0.85 / H, 4.3 / W, (H - 1.3) / H))
    a2 = fig.add_axes((7.75 / W, 0.85 / H, 4.3 / W, (H - 1.3) / H))
    cfgs = list(DEFAULTS)[::-1]
    yy = np.arange(len(cfgs))
    for ax, col_name, title in ((a1, "latency_ns", "Latency of one transform"),
                                (a2, "time_per_transform_ns", "A stream: time per transform")):
        vals = [float(fx.v(c, col_name)) for c in cfgs]
        for y, c, v in zip(yy, cfgs, vals):
            ax.barh(y, v, height=0.62, color=ARCH_COLOR[arch_of(c)])
            ax.text(v + 0.6, y, f"{v:.1f} ns" if col_name == "latency_ns" else f"{v:.2f} ns", va="center",
                    fontsize=16)
        ax.set_yticks(yy, cfgs)
        ax.tick_params(axis="y", length=0, labelcolor=INK, labelsize=17)
        ax.grid(axis="y", visible=False)
        ax.set_xlim(0, 41)
        ax.set_title(title, pad=8)
        ax.set_xlabel("ns at each core's achieved clock")
    return fig


# =========================================================================
# 15. Existing architectures: the table's lead needs a tight clock
# =========================================================================

AREA_CONSTRAINTS = "docs/figures/area_constraints.csv"


def fig_rom_lead(fx: FigCtx, size):
    fig = plt.figure(figsize=size, dpi=DPI)
    W, H = size
    fx.claims.add("rw.rom")
    ax = fig.add_axes((1.2 / W, 0.85 / H, (W - 4.3) / W, (H - 1.2) / H))
    rows = fx.csv(AREA_CONSTRAINTS)
    pers = sorted({r["period_constraint_ns"] for r in rows}, key=float)
    lead, spread = [], []
    for p in pers:
        a = [r for r in rows if r["period_constraint_ns"] == p and r["config"] == "fold14 / lut256"
             and r["quantity"] == "closest_area_difference_pct"]
        s = [r for r in rows if r["period_constraint_ns"] == p and r["config"] == "u_dp"
             and r["quantity"] == "identical_rtl_area_spread_pct"]
        lead.append(float(fx.cv(AREA_CONSTRAINTS, a[0], "value")) if a else np.nan)
        spread.append(float(fx.cv(AREA_CONSTRAINTS, s[0], "value")) if s else np.nan)
    xs = np.arange(len(pers))
    ax.bar(xs - 0.2, lead, width=0.38, color=ARCH_COLOR["lut"], label="lut256 smaller than fold14 by")
    ax.bar(xs + 0.2, spread, width=0.38, color="#bdbdbd", label="spread of identical RTL")
    ax.set_xticks(xs, [f"{float(p):.1f}" for p in pers])
    ax.set_xlabel("clock constraint of the synthesis run (ns)")
    ax.set_ylabel("% of area")
    ax.grid(axis="x", visible=False)
    ax.set_ylim(0, 10)
    ax_l = fig.add_axes(((W - 3.0) / W, 0.85 / H, 2.95 / W, (H - 1.2) / H))
    ax_l.axis("off")
    for k, (lab, col) in enumerate((("lut256's area lead\nover fold14", ARCH_COLOR["lut"]),
                                    ("spread of identical\nRTL (the datapath)", "#bdbdbd"))):
        yk = 0.85 - k * 0.32
        ax_l.add_patch(Rectangle((0.0, yk - 0.05), 0.12, 0.1, color=col, transform=ax_l.transAxes))
        ax_l.text(0.18, yk, lab, va="center", fontsize=16, transform=ax_l.transAxes)
    ax_l.text(0.0, 0.05, "a lead below the grey\nbar is not resolved", fontsize=16, color=INK2,
              transform=ax_l.transAxes, va="bottom")
    return fig


# =========================================================================
# 15. Existing architectures: the same directions, published and here
# =========================================================================

def fig_comparison(fx: FigCtx, size):
    """A table of four trade-offs: what the published designs show (direction only, cited, no copied number) and
    what was measured here (numbers from the claims)."""
    W, H = size
    fig, ax = _canvas(size)
    fx.claims |= {"rw.folding", "rw.registers", "rw.rom", "tech.rotator"}
    cols = (0.05, 2.85, 7.75)
    heads = ("Trade-off", "Published, FPGA (direction only)", "Here, SAED 32 nm (measured)")
    top = H - 0.08
    for x, h in zip(cols, heads):
        ax.text(x, top, h, fontsize=17, fontweight="bold", va="top")
    rows = [
        ("Folding saves area,\ncosts throughput",
         "[4] word-serial CORDIC: fewer logic cells\nand flip-flops than parallel; [15] folding: longer latency",
         f"fold14: {_lbl(fx, 'rw.folding', 'fold14_area_ratio', 'x2')} the area of pipe14,\n"
         f"II {_lbl(fx, 'rw.folding', 'fold14_ii', 'int')} instead of {_lbl(fx, 'rw.folding', 'pipe14_ii', 'int')}"),
        ("Pipeline registers\ncost flip-flops",
         "[16] pipelined rotation unit: same logic,\nseveral times the flip-flops; [3]: free in FPGA cells",
         f"pipe14: {_lbl(fx, 'rw.registers', 'pipe14_ff', 'int')} flip-flops against "
         f"{_lbl(fx, 'rw.registers', 'fold14_ff', 'int')},\n{_lbl(fx, 'rw.registers', 'pipe14_area_pct', 'pct1')} "
         f"more area"),
        ("A table is cheap where\nmemory is free",
         "[16]: the sine table sits in one block RAM",
         f"lut256's table is logic, {_lbl(fx, 'rw.rom', 'rom_pct', 'pct1')} of it;\nits lead over fold14 is gone "
         f"at {_lbl(fx, 'rw.rom', 'p_hi', 'ns3')}"),
        ("Rotating the vector\nremoves the multipliers",
         "[2] Rotate, [3]; [16] rotation units: no\nmultiplier, gain scaling left out",
         f"rfold14: {_lbl(fx, 'tech.rotator', 'rfold14_area_pct', 'apct1')} less area than fold14,\nwith the gain "
         f"correction kept"),
    ]
    row_h = (top - 0.5) / len(rows)
    y = top - 0.5
    for k, row in enumerate(rows):
        ax.plot([0.05, W - 0.05], [y + 0.04, y + 0.04], color=GRID, lw=1.6)
        for x, cell in zip(cols, row):
            ax.text(x, y - 0.06, cell, fontsize=16, va="top", linespacing=1.15,
                    fontweight="bold" if x == cols[0] else "normal", color=INK if x != cols[1] else INK2)
        y -= row_h
    return fig


# =========================================================================
# 16. Limits: what the clocks can and cannot rank
# =========================================================================

def fig_clocks(fx: FigCtx, size):
    fig = plt.figure(figsize=size, dpi=DPI)
    W, H = size
    fx.claims |= {"lim.ladder", "pnr.closure"}
    ax = fig.add_axes((1.4 / W, 0.85 / H, (W - 5.6) / W, (H - 1.1) / H))
    cfgs = list(DEFAULTS)[::-1]
    for y, c in enumerate(cfgs):
        col = ARCH_COLOR[arch_of(c)]
        ach = float(fx.v(c, "syn_ach_period_ns"))
        ff = float(fx.v(c, "syn_ach_first_fail_ns"))
        ax.plot([ff, ach], [y + 0.17, y + 0.17], color=col, lw=6, alpha=0.45, solid_capstyle="butt")
        ax.scatter([ach], [y + 0.17], s=110, facecolor="white", edgecolor=col, lw=2.4, zorder=3)
        p = float(fx.v(c, "pnr_achieved_period_ns"))
        lo, hi = float(fx.v(c, "pnr_achieved_range_min_ns")), float(fx.v(c, "pnr_achieved_range_max_ns"))
        if hi > lo:
            ax.plot([lo, hi], [y - 0.17, y - 0.17], color=col, lw=6, alpha=0.45, solid_capstyle="butt")
        ax.scatter([p], [y - 0.17], s=110, marker="s", color=col, zorder=3)
    ax.set_yticks(range(len(cfgs)), cfgs)
    ax.tick_params(axis="y", length=0, labelcolor=INK, labelsize=17)
    ax.grid(axis="y", visible=False)
    ax.set_xlim(1.6, 2.1)
    ax.set_xlabel("clock period (ns)")
    ax_l = fig.add_axes(((W - 4.0) / W, 0.85 / H, 3.95 / W, (H - 1.1) / H))
    ax_l.axis("off")
    ax_l.scatter([0.05], [0.86], s=110, facecolor="white", edgecolor=INK2, lw=2.4, transform=ax_l.transAxes)
    ax_l.text(0.12, 0.86, "after synthesis; bar: the\nlimit lies somewhere in it", va="center", fontsize=16,
              transform=ax_l.transAxes)
    ax_l.scatter([0.05], [0.5], s=110, marker="s", color=INK2, transform=ax_l.transAxes)
    ax_l.text(0.12, 0.5, "after layout; bar: range\nwith the tool's noise", va="center", fontsize=16,
              transform=ax_l.transAxes)
    ax_l.text(0.0, 0.05, "overlapping bars\ncannot be ranked", fontsize=16, color=INK2, transform=ax_l.transAxes,
              va="bottom")
    return fig


# =========================================================================
# 13. The robot loop: fold14 and pipe14 leave the same trace (an animation drawn at slide size)
# =========================================================================

ROBOT_TRACE = "results/robot/trace_{}_rtl.csv"
LOOP_PAIR = ("fold14", "pipe14")
LOOP_FRAMES, LOOP_FRAME_MS, LOOP_DPI = 40, 100, 144


def _robot_module(root: Path):
    """robot/render.py (link geometry), imported as the package it belongs to."""
    import importlib
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    return importlib.import_module("robot.render")


def robot_loop(fx: FigCtx, size, root: Path) -> tuple[bytes, dict]:
    """The arm with fold14's RTL in the loop beside its joint angle over time, pipe14's run drawn on top of it
    (the two are identical, rq2.loop): an animated GIF at the size of its box, every text at 16 pt or more."""
    import csv as _csv
    rr = _robot_module(root)
    fx.claims |= {"rq2.loop", "robot.tracking"}
    runs = {}
    for cfg in LOOP_PAIR:
        rel = ROBOT_TRACE.format(cfg)
        rows = list(_csv.DictReader(io.StringIO((root / rel).read_text())))
        runs[cfg] = (np.array([float(r["time_s"]) for r in rows]), np.array([float(r["theta_rad"]) for r in rows]),
                     np.array([float(r["theta_ref_rad"]) for r in rows]))
        fx.sources.add((rel, "time_s, theta_rad, theta_ref_rad"))
    t, th, ref = runs[LOOP_PAIR[0]]
    W, H = size
    fig = plt.figure(figsize=size, dpi=LOOP_DPI)
    fig.patch.set_facecolor("white")
    a_arm = fig.add_axes((0.02, 0.04, 3.3 / W, 0.86))
    a_arm.set_xlim(-0.07, 0.24)
    a_arm.set_ylim(-0.24, 0.03)
    a_arm.set_aspect("equal")
    a_arm.axis("off")
    L = rr.LINK_LENGTH_M
    a_arm.plot([0, 0], [-0.02, -1.08 * L], color="#c2c2c2", lw=1.5, ls=(0, (4, 4)))
    arc = np.linspace(0.0, ref.max(), 64)
    a_arm.plot(1.08 * L * np.sin(arc), -1.08 * L * np.cos(arc), color="#c2c2c2", lw=2)
    from matplotlib.patches import Polygon
    cmd = Polygon(rr._link_outline(ref[0], rr.COMMAND_HALF_WIDTH_M), closed=True, fill=False, ec="#8c8c8c", lw=1.5,
                  ls="--")
    arm = Polygon(rr._link_outline(th[0], rr.ARM_HALF_WIDTH_M * 1.4), closed=True, fc=ARCH_COLOR["fold"], ec="none")
    a_arm.add_patch(cmd)
    a_arm.add_patch(arm)
    a_arm.plot([0], [0], marker="o", ms=10, mfc=INK, mec="white", mew=2)
    fig.text(0.02, 0.97, "the arm, fold14's RTL in the loop", fontsize=17, fontweight="bold", va="top")
    a = fig.add_axes((4.45 / W, 0.2, (W - 7.6) / W, 0.66))
    deg = 180 / np.pi
    a.plot(t, ref * deg, color="#8c8c8c", lw=2, ls="--", label="command")
    ii = {c: _lbl(fx, "ans.throughput", f"ii_{c}", "int") for c in LOOP_PAIR}
    a.plot(t, runs[LOOP_PAIR[0]][1] * deg, color=ARCH_COLOR["fold"], lw=5,
           label=f"fold14 RTL\n(II {ii['fold14']})")
    a.plot(runs[LOOP_PAIR[1]][0], runs[LOOP_PAIR[1]][1] * deg, color=ARCH_COLOR["pipe"], lw=1.8,
           label=f"pipe14 RTL\n(II {ii['pipe14']}):\nthe same trace")
    cursor = a.axvline(t[0], color=INK, lw=1.4)
    a.set_xlim(t[0], t[-1])
    a.set_ylabel("joint angle (degrees)")
    a.set_xlabel("time (s)")
    a.legend(loc="center left", bbox_to_anchor=(1.02, 0.5), frameon=False, fontsize=16, labelspacing=0.9)
    a.set_title("Joint angle against time", pad=6)
    n = len(t)
    start = int(np.argmax(ref))                       # begin at the top of the lift: a print shows the arm raised
    idx = [(start + k * n // LOOP_FRAMES) % n for k in range(LOOP_FRAMES)]
    smallest = min_font_pt(fig)
    frames = []
    for i in idx:
        cmd.set_xy(rr._link_outline(ref[i], rr.COMMAND_HALF_WIDTH_M))
        arm.set_xy(rr._link_outline(th[i], rr.ARM_HALF_WIDTH_M * 1.4))
        cursor.set_xdata([t[i], t[i]])
        fig.canvas.draw()
        frames.append(Image.fromarray(np.asarray(fig.canvas.buffer_rgba())[:, :, :3].copy()))
    plt.close(fig)
    pal = frames[0].quantize(colors=128, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    q = [f.quantize(palette=pal, dither=Image.Dither.NONE) for f in frames]
    buf = io.BytesIO()
    q[0].save(buf, format="GIF", save_all=True, append_images=q[1:], duration=LOOP_FRAME_MS, loop=0, optimize=True,
              disposal=1)
    return buf.getvalue(), {"frames": len(q), "size_px": q[0].size, "smallest_pt": smallest,
                            "source": ", ".join(ROBOT_TRACE.format(c) for c in LOOP_PAIR)}


FIGURES = {
    "question": fig_question, "transform": fig_transform, "architectures": fig_architectures,
    "verification": fig_verification, "accuracy": fig_accuracy, "area_accuracy": fig_area_accuracy,
    "folding": fig_folding, "blocks": fig_blocks, "rotator": fig_rotator, "unfolding": fig_unfolding,
    "power": fig_power,
    "layout": fig_layout, "answer": fig_answer, "rom_lead": fig_rom_lead, "comparison": fig_comparison,
    "clocks": fig_clocks,
}
NEEDS_ROOT = {"layout"}

# Alternative text of every picture (what a reader without the image needs).
ALT = {
    "question": "Two diagrams: one joint's control loop, forward Park, PI controllers, inverse Park and the motor, "
                "each step waiting for the one before; and a stream of independent requests overlapping in the core.",
    "transform": "Vector diagram of the Park rotation by the electrical angle theta, with the forward and inverse "
                 "equations.",
    "architectures": "Register-level diagram: the table (phase grid, two ROM copies, a register, sign logic, the cos "
                     "and sin register), the folded CORDIC (a load multiplexer, the x, y, z register and one "
                     "micro-rotation fed back N times, then the cos and sin register) and the pipelined CORDIC (a "
                     "register after every micro-rotation), each with hatched alignment registers for x, y and "
                     "mode, feeding one shared datapath: four multipliers, the product registers, the adders with "
                     "one rounding and saturation, and the output register.",
    "verification": "Bar chart, log scale: transactions compared with the integer model in the regression on two "
                    "simulators, the accuracy sweep, the cycle experiments, the gate-level netlists and the robot "
                    "loop; no mismatch in any.",
    "accuracy": "Two log-scale line charts of peak error: against table depth for the table core, and against the "
                "number of micro-rotations for the CORDIC and the rotator, with the target and the output rounding.",
    "area_accuracy": "Line chart: cell area against peak error for the table, folded CORDIC and pipelined CORDIC "
                     "configurations, the target as a vertical line, the cheapest configurations meeting it ringed.",
    "folding": "Bar chart, log scale: fold14 relative to pipe14 in area, flip-flops, latency, initiation interval, "
               "energy per transform and power at the robot's duty.",
    "blocks": "Stacked bar chart: cell area of the five designs split into the four multipliers, the rest of the "
              "datapath, the sine ROMs, the angle engine and the rotator.",
    "rotator": "Register-level diagram of the folded rotator: inputs scaled by a constant gain correction, a quarter "
               "turn, a multiplexer into the x, y, z register, one micro-rotation fed back N times, rounding and the "
               "output register; beside it, the cell area of fold14, rfold14, pipe14 and rpipe14 split into the "
               "four multipliers, the rest of the datapath, the CORDIC angle engine, the gain correction, the "
               "rotation and other logic.",
    "unfolding": "Two line charts against UNROLL: time per transform of fold14 and rfold14, and latency of one "
                 "transform for the four CORDIC kinds.",
    "power": "Bar chart of energy per transform of the five designs before and after layout, and a line chart of "
             "the change in fold14's power from the coefficient hold against the transform rate.",
    "layout": "The five placed and routed cores drawn at one scale, cells coloured by block, each with its closing "
              "clock and cell area.",
    "answer": "Two bar charts for the five designs: latency of one transform, and time per transform in a stream.",
    "comparison": "Table of four trade-offs, each with what published FPGA designs show in direction only and what "
                  "was measured here: folding saves area at the cost of throughput; pipeline registers cost "
                  "flip-flops; a table is cheap where memory is free; rotating the vector removes the multipliers.",
    "rom_lead": "Bar chart: lut256's area lead over fold14 at each synthesis clock constraint, beside the spread of "
                "identical RTL.",
    "clocks": "Dot and range chart of the five designs' clock periods after synthesis and after layout, with the "
              "uncertainty of each.",
    "robot_loop": "Animation: the one-link arm lifting to 45 degrees and back with fold14's RTL in the loop, beside "
                  "its joint angle over time with the command; pipe14's run is drawn on top of fold14's and the two "
                  "traces are the same.",
}
