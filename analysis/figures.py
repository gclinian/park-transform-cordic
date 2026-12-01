"""Figures of the summary, drawn from the derived tables only.

Architecture is encoded twice, by marker shape and by colour (the
categorical palette of ``syn/plot_synth.py``, slots 1 to 5 in the fixed order
lut, fold, pipe, rfold, rpipe), so the figures also read in grey scale.
A filled marker meets the accuracy target, a hollow one fails it. A point
that no other point dominates beyond the variation is ringed and drawn with
its variation box (the area and period thresholds around it): any other
point inside that box is a tie with it, so no tie is drawn as a win.

``design_space`` is drawn twice: for a report page (6.5 in wide) and for a
16:9 slide (13.33 x 7.5 in) with larger type.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402
from matplotlib.ticker import FuncFormatter, LogLocator, NullFormatter  # noqa: E402

from analysis.pareto import RING_RULE_SHORT  # noqa: E402
from analysis.tables import ARCH_ORDER  # noqa: E402
from analysis.thresholds import Thresholds  # noqa: E402

SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac"]
TEXT, TEXT_MUTED, GRID, AXIS, SURFACE, BOX = "#191919", "#666666", "#e6e6e6", "#c2c2c2", "#ffffff", "#ececec"
COLOR = dict(zip(ARCH_ORDER, SERIES))
MARKER = {"lut": "s", "fold": "o", "pipe": "^", "rfold": "D", "rpipe": "v"}
NAME = {"lut": "lut: quarter-wave table + 4 multipliers", "fold": "fold: folded CORDIC + 4 multipliers",
        "pipe": "pipe: pipelined CORDIC + 4 multipliers", "rfold": "rfold: folded rotator, constant gain correction",
        "rpipe": "rpipe: pipelined rotator, constant gain correction"}
DPI = 200
PNG_METADATA = {"Software": None}


@dataclass(frozen=True)
class Style:
    width: float
    height: float
    font: float
    marker: float
    edge: float
    legend_below: bool = True

    @property
    def small(self) -> float:
        return self.font * 0.88


REPORT = Style(6.5, 6.2, 8.0, 5.5, 0.9, legend_below=True)
SLIDE = Style(13.33, 7.5, 15.0, 10.0, 1.6, legend_below=False)


def _axes(ax, style: Style) -> None:
    ax.set_facecolor(SURFACE)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(AXIS)
    ax.tick_params(colors=TEXT_MUTED, labelcolor=TEXT, labelsize=style.small, which="both")
    ax.grid(True, which="major", color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)


def _log_axis(axis, style: Style, subs=(1.0, 2.0, 5.0)) -> None:
    axis.set_major_locator(LogLocator(base=10, subs=subs))
    axis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:,.0f}" if v >= 1 else f"{v:g}"))
    axis.set_minor_formatter(NullFormatter())


def _marker(ax, x, y, arch, filled, style: Style, ring=False, zorder=3, scale=1.0):
    ax.plot([x], [y], marker=MARKER[arch], markersize=style.marker * scale, linestyle="none",
            markerfacecolor=COLOR[arch] if filled else SURFACE, markeredgecolor=COLOR[arch] if not filled else TEXT,
            markeredgewidth=style.edge if filled else style.edge * 1.4, zorder=zorder)
    if ring:
        ax.plot([x], [y], marker="o", markersize=style.marker * scale * 2.0, linestyle="none",
                markerfacecolor="none", markeredgecolor=TEXT, markeredgewidth=style.edge, zorder=zorder - 0.5)


def _box(ax, x, y, px, py):
    """Variation box: x and y each within the threshold of the point."""
    ax.add_patch(Rectangle((x / (1 + px / 100), y / (1 + py / 100)), x * (1 + px / 100) - x / (1 + px / 100),
                           y * (1 + py / 100) - y / (1 + py / 100), facecolor=BOX, edgecolor=AXIS,
                           linewidth=0.6, zorder=1))


def _legend(ax_or_fig, handles, style: Style, ncol=2):
    if style.legend_below:
        ax_or_fig.legend(handles=handles, loc="upper left", bbox_to_anchor=(0.0, -0.13), ncol=ncol, frameon=False,
                         fontsize=style.small, labelcolor=TEXT, borderaxespad=0, columnspacing=1.2)
    else:
        ax_or_fig.legend(handles=handles, loc="upper left", bbox_to_anchor=(1.01, 1.0), frameon=False,
                         fontsize=style.small, labelcolor=TEXT, borderaxespad=0)


def _legend_handles(style: Style, ring_label: str, archs=ARCH_ORDER, unroll=False):
    h = [Line2D([], [], marker=MARKER[a], linestyle="none", markersize=style.marker, markerfacecolor=COLOR[a],
                markeredgecolor=TEXT, markeredgewidth=style.edge, label=NAME[a]) for a in archs]
    h.append(Line2D([], [], marker="o", linestyle="none", markersize=style.marker, markerfacecolor=SURFACE,
                    markeredgecolor=TEXT_MUTED, markeredgewidth=style.edge * 1.4,
                    label="hollow: fails the accuracy target"))
    if ring_label:
        h.append(Line2D([], [], marker="o", linestyle="none", markersize=style.marker * 2.0, markerfacecolor="none",
                        markeredgecolor=TEXT, markeredgewidth=style.edge, label=ring_label))
        h.append(Rectangle((0, 0), 1, 1, facecolor=BOX, edgecolor=AXIS, linewidth=0.6,
                           label="its variation box: points inside are ties"))
    if unroll:
        h.append(Line2D([], [], marker="o", linestyle="none", markersize=style.marker * 0.72, markerfacecolor=TEXT_MUTED,
                        markeredgecolor=TEXT, markeredgewidth=style.edge, label="smaller marker: UNROLL > 1"))
    return h


def _label(ax, x, y, text, offset, style: Style, bold=False, leader=False):
    dx, dy = offset
    arrow = dict(arrowstyle="-", color=TEXT_MUTED, lw=style.edge * 0.6, shrinkA=1, shrinkB=style.marker * 0.6)
    return ax.annotate(text, (x, y), xytext=(dx * style.font / 8, dy * style.font / 8), textcoords="offset points",
                       fontsize=style.small, color=TEXT, fontweight="bold" if bold else "normal",
                       ha="center" if dx == 0 else ("left" if dx > 0 else "right"), va="center", zorder=6,
                       arrowprops=arrow if leader else None)


class LabelError(RuntimeError):
    """A point label overlaps another or sits nearer to another point than to its own."""


# Where a label may go around its point, in points at 8 pt type: right, left, above, below, then the diagonals.
CANDIDATES = [(9, 0), (-9, 0), (0, 11), (0, -11), (8, 8), (-8, 8), (8, -8), (-8, -8), (14, 0), (-14, 0),
              (0, 16), (0, -16), (12, 12), (-12, 12), (12, -12), (-12, -12)]
# Farther away a label gets a leader line to its point, which then says whose label it is.
LEADER_CANDIDATES = [(22, 0), (-22, 0), (0, 22), (0, -22), (20, 16), (-20, 16), (20, -16), (-20, -16)] + [
    (dx, dy) for dx in (30, -30, 40, -40, 52, -52, 64, -64) for dy in (0, 8, -8, 16, -16, 24, -24, 32, -32)]
LEADER_FROM = 18
# Without a leader line, every other point must be this much farther from the label than its own point.
NEAR_MARGIN = 1.4


def _text_box(t, rend):
    """The extent of a label's text alone (an annotation's own extent includes its leader line)."""
    from matplotlib.text import Text
    t.update_positions(rend) if hasattr(t, "update_positions") else None
    return Text.get_window_extent(t, rend)


def _same_spot(q, own, clear: float) -> bool:
    """A point drawn on top of the labelled one (closer than ``clear``): no label can tell them apart, so it is
    not counted against the label."""
    return ((q[0] - own[0]) ** 2 + (q[1] - own[1]) ** 2) ** 0.5 <= max(clear, 0.5)


def _leader_crosses(bb, own, pts, clear: float) -> bool:
    """Whether the leader line from ``own`` to the label box ``bb`` passes within ``clear`` of another point."""
    tx = min(max(own[0], bb.x0), bb.x1)
    ty = min(max(own[1], bb.y0), bb.y1)
    vx, vy = tx - own[0], ty - own[1]
    n2 = vx * vx + vy * vy or 1.0
    for q in pts:
        if _same_spot(q, own, clear):
            continue
        u = max(0.0, min(1.0, ((q[0] - own[0]) * vx + (q[1] - own[1]) * vy) / n2))
        px, py = own[0] + u * vx - q[0], own[1] + u * vy - q[1]
        if (px * px + py * py) ** 0.5 < clear:
            return True
    return False


def _covers(bb, q, clear: float) -> bool:
    return bb.x0 - clear <= q[0] <= bb.x1 + clear and bb.y0 - clear <= q[1] <= bb.y1 + clear


def place_labels(fig, ax, items, points, make, scale: float = 1.0, clear: float = 0.0) -> list:
    """Place each label of ``items`` ((text, (x, y), preferred offset, bold)) at the first offset, the preferred
    one first, where the point nearest to it is its own, it overlaps no label already placed and it stays inside
    the axes; ``make(text, xy, (dx, dy), bold)`` draws one label. Returns (artist, xy) pairs for
    :func:`label_problems`. Placing by rule instead of by a hand-tuned table keeps the labels readable when the
    points move."""
    fig.canvas.draw()
    rend = fig.canvas.get_renderer()
    to_px = ax.transData.transform
    pts = [tuple(to_px(p)) for p in points]
    frame = ax.get_window_extent(rend)
    placed, boxes = [], []
    for text, xy, pref, bold in items:
        own = tuple(to_px(xy))
        chosen = None
        # first pass: leader lines must also pass clear of other points; second pass: they may cross them
        for strict in (True, False):
            for dx, dy in [pref] + [c for c in CANDIDATES + LEADER_CANDIDATES if c != pref]:
                leader = max(abs(dx), abs(dy)) >= LEADER_FROM
                if not strict and not leader:
                    continue
                t = make(text, xy, (dx * scale, dy * scale), bold, leader)
                bb = _text_box(t, rend)

                def dist(q, bb=bb):
                    ex = max(bb.x0 - q[0], 0.0, q[0] - bb.x1)
                    ey = max(bb.y0 - q[1], 0.0, q[1] - bb.y1)
                    return (ex * ex + ey * ey) ** 0.5
                ok = ((leader or not any(dist(q) < NEAR_MARGIN * dist(own) + 2 for q in pts
                                         if not _same_spot(q, own, clear)))
                      and not any(_covers(bb, q, clear) for q in pts)
                      and not (strict and leader and _leader_crosses(bb, own, pts, clear))
                      and not any(bb.overlaps(b) for b in boxes)
                      and bb.x0 >= frame.x0 and bb.x1 <= frame.x1 and bb.y0 >= frame.y0 and bb.y1 <= frame.y1)
                if ok:
                    chosen = t
                    break
                t.remove()
            if chosen is not None:
                break
        if chosen is None:
            chosen = make(text, xy, (pref[0] * scale, pref[1] * scale), bold, False)
        boxes.append(_text_box(chosen, rend))
        placed.append((chosen, xy))
    return placed


def label_problems(fig, ax, labels, points, clear: float = 0.0) -> list[str]:
    """``labels``: (text artist, (x, y) of its point) in data coordinates; ``points``: every plotted point.
    A label must not overlap another label, and the plotted point nearest to its text must be its own, so
    that a reader never takes it for a neighbour's."""
    fig.canvas.draw()
    rend = fig.canvas.get_renderer()
    to_px = ax.transData.transform
    pts = [tuple(to_px(p)) for p in points]
    boxes = [(_text_box(t, rend), tuple(to_px(p)), t.get_text()) for t, p in labels]
    out = []
    for i, (bb, own, name) in enumerate(boxes):
        def dist(q, bb=bb):
            dx = max(bb.x0 - q[0], 0.0, q[0] - bb.x1)
            dy = max(bb.y0 - q[1], 0.0, q[1] - bb.y1)
            return (dx * dx + dy * dy) ** 0.5
        d_own = dist(own)
        leader = getattr(labels[i][0], "arrowprops", None) is not None
        if not leader and any(dist(q) < NEAR_MARGIN * d_own + 2 for q in pts if not _same_spot(q, own, clear)):
            out.append(f"label {name}: another point lies about as near to it as its own")
        if any(_covers(bb, q, clear) for q in pts):
            out.append(f"label {name}: covers a point")
        for bb2, _, name2 in boxes[i + 1:]:
            if bb.overlaps(bb2):
                out.append(f"labels {name} and {name2} overlap")
    return out


# Label offsets in points at 8 pt type (scaled with the font).
OFFSETS = {"lut256": (-9, 0), "rpipe8": (9, -6), "pipe14": (9, 0), "rpipe14": (9, 0), "fold14": (0, 11),
           "rfold14": (0, -12), "rfold8": (-8, -7), "rfold12": (4, -10), "rfold10": (6, 8)}


def design_space(rows: list[dict], th: Thresholds, path: Path, style: Style, title: str) -> None:
    """Area against time per transform, log axes, every manifest configuration."""
    fig, ax = plt.subplots(figsize=(style.width, style.height), dpi=DPI)
    fig.patch.set_facecolor(SURFACE)
    _axes(ax, style)
    ax.set_xscale("log")
    ax.set_yscale("log")
    pts = [r for r in rows if r["time_per_transform_ns"]]
    for r in pts:
        if r["not_excluded"] == "yes":
            _box(ax, float(r["time_per_transform_ns"]), float(r["syn_ach_area_um2"]), th.period_pct, th.area_pct)
    for r in pts:
        _marker(ax, float(r["time_per_transform_ns"]), float(r["syn_ach_area_um2"]), r["arch"],
                r["acc_meets_target"] == "pass", style, ring=r["not_excluded"] == "yes",
                scale=0.72 if r["unroll"] not in ("", "1") else 1.0)
    items = [(r["config"], (float(r["time_per_transform_ns"]), float(r["syn_ach_area_um2"])),
              OFFSETS.get(r["config"], (9, 0)), r["default_design"] == "yes") for r in pts
             if r["default_design"] == "yes" or r["not_excluded"] == "yes" or r["status"] == "front by a tie"]
    xs = [float(r["time_per_transform_ns"]) for r in pts]
    ys = [float(r["syn_ach_area_um2"]) for r in pts]
    ax.set_xlim(min(xs) / 1.35, max(xs) * 1.35)
    ax.set_ylim(min(ys) / 1.15, max(ys) * 1.12)
    _log_axis(ax.xaxis, style)
    _log_axis(ax.yaxis, style, subs=(1.0, 1.5, 2.0, 3.0, 4.0, 5.0, 7.0))
    ax.set_xlabel("time per transform = II x achieved clock period (ns), log scale", fontsize=style.font, color=TEXT)
    ax.set_ylabel("cell area at that clock (um^2), log scale", fontsize=style.font, color=TEXT)
    ax.set_title(title, loc="left", fontsize=style.font * 1.1, color=TEXT)
    _legend(ax, _legend_handles(style, f"ringed: {RING_RULE_SHORT}", unroll=True), style)
    fig.tight_layout()
    clear = style.marker * DPI / 72 / 2
    labels = place_labels(fig, ax, items, list(zip(xs, ys)),
                          lambda text, xy, off, bold, leader: _label(ax, *xy, text, off, style, bold=bold,
                                                                     leader=leader), clear=clear)
    bad = label_problems(fig, ax, labels, list(zip(xs, ys)), clear)
    if bad:
        plt.close(fig)
        raise LabelError(f"{path.name}: " + "; ".join(bad))
    fig.savefig(path, dpi=DPI, facecolor=SURFACE, metadata=PNG_METADATA)
    plt.close(fig)


def cost_ii(rows: list[dict], th: Thresholds, path: Path, style: Style = REPORT) -> None:
    """Area at the common clock against II in cycles (II is exact: the box is a bar in area only)."""
    fig, ax = plt.subplots(figsize=(style.width, 5.4), dpi=DPI)
    fig.patch.set_facecolor(SURFACE)
    _axes(ax, style)
    ax.set_yscale("log")
    pts = [r for r in rows if r["cyc_ii_cycles"]]
    for r in pts:
        x, y = float(r["cyc_ii_cycles"]), float(r["syn_common_area_um2"])
        if r["not_excluded"] == "yes":
            ax.add_patch(Rectangle((x - 0.25, y / (1 + th.area_pct / 100)), 0.5,
                                   y * (1 + th.area_pct / 100) - y / (1 + th.area_pct / 100),
                                   facecolor=BOX, edgecolor=AXIS, linewidth=0.6, zorder=1))
    for r in pts:
        _marker(ax, float(r["cyc_ii_cycles"]), float(r["syn_common_area_um2"]), r["arch"],
                r["acc_meets_target"] == "pass", style, ring=r["not_excluded"] == "yes",
                scale=0.72 if r["unroll"] not in ("", "1") else 1.0)
    off = {"lut256": (-9, -3), "rpipe8": (9, 3), "pipe14": (9, 0), "rpipe14": (9, 0), "fold14": (8, 4),
           "rfold14": (8, 4), "rfold8": (-8, -6), "rfold10": (0, -11), "rfold12": (0, -11)}
    items = [(r["config"], (float(r["cyc_ii_cycles"]), float(r["syn_common_area_um2"])), off.get(r["config"], (9, 0)),
              r["default_design"] == "yes") for r in pts
             if r["default_design"] == "yes" or r["not_excluded"] == "yes" or r["status"] == "front by a tie"]
    ys = [float(r["syn_common_area_um2"]) for r in pts]
    ax.set_ylim(min(ys) / 1.15, max(ys) * 1.12)
    ax.set_xlim(-0.5, max(float(r["cyc_ii_cycles"]) for r in pts) + 1.5)
    ax.set_xticks(sorted({int(r["cyc_ii_cycles"]) for r in pts}))
    _log_axis(ax.yaxis, style, subs=(1.0, 1.5, 2.0, 3.0, 4.0, 5.0, 7.0))
    ax.set_xlabel("initiation interval II (cycles, measured)", fontsize=style.font, color=TEXT)
    ax.set_ylabel("cell area at the common clock (um^2), log scale", fontsize=style.font, color=TEXT)
    ax.set_title("Area against II at one common clock constraint", loc="left", fontsize=style.font * 1.1, color=TEXT)
    _legend(ax, _legend_handles(style, f"ringed: {RING_RULE_SHORT}", unroll=True), style)
    fig.tight_layout()
    xy = [(float(r["cyc_ii_cycles"]), float(r["syn_common_area_um2"])) for r in pts]
    clear = style.marker * DPI / 72 / 2
    labels = place_labels(fig, ax, items, xy, lambda text, p, o, bold, leader: _label(ax, *p, text, o, style,
                                                                                    bold=bold, leader=leader),
                          clear=clear)
    bad = label_problems(fig, ax, labels, xy, clear)
    if bad:
        plt.close(fig)
        raise LabelError(f"{path.name}: " + "; ".join(bad))
    fig.savefig(path, dpi=DPI, facecolor=SURFACE, metadata=PNG_METADATA)
    plt.close(fig)


def cost_accuracy(rows: list[dict], cheapest: list[dict], target: float, path: Path, style: Style = REPORT) -> None:
    """Area at the common clock against measured peak error, one line per architecture."""
    fig, ax = plt.subplots(figsize=(style.width, 5.6), dpi=DPI)
    fig.patch.set_facecolor(SURFACE)
    _axes(ax, style)
    ax.set_xscale("log")
    ax.set_yscale("log")
    best = {c["arch"]: c for c in cheapest}
    for arch in ARCH_ORDER:
        line = [r for r in rows if r["arch"] == arch and r["unroll"] in ("", "1")]
        ax.plot([float(r["acc_peak_err_pu"]) for r in line], [float(r["syn_common_area_um2"]) for r in line],
                color=COLOR[arch], linewidth=1.0, zorder=2)
        for r in rows:
            if r["arch"] != arch:
                continue
            _marker(ax, float(r["acc_peak_err_pu"]), float(r["syn_common_area_um2"]), arch,
                    r["acc_meets_target"] == "pass", style, ring=r["config"] == best[arch]["cheapest"],
                    scale=0.72 if r["unroll"] not in ("", "1") else 1.0)
        b = best[arch]
        tied = b["tied_with"].split()
        text = b["cheapest"] + (f" (tie with {len(tied)} more)" if tied else "")
        r = next(r for r in rows if r["config"] == b["cheapest"])
        off = {"lut": (-8, -8), "fold": (8, 8), "pipe": (8, 6), "rfold": (8, -8), "rpipe": (8, -7)}[arch]
        _label(ax, float(r["acc_peak_err_pu"]), float(r["syn_common_area_um2"]), text, off, style, bold=True)
    ax.axvline(target, color=TEXT_MUTED, linestyle="--", linewidth=1.0, zorder=1)
    ax.annotate(f"target {target:g} p.u.", (target, 1), xycoords=("data", "axes fraction"), xytext=(-4, -4),
                textcoords="offset points", ha="right", va="top", fontsize=style.small, color=TEXT_MUTED)
    _log_axis(ax.yaxis, style, subs=(1.0, 1.5, 2.0, 3.0, 4.0, 5.0, 7.0))
    ax.set_xlabel("measured peak component error (p.u.), log scale; left is more accurate", fontsize=style.font,
                  color=TEXT)
    ax.set_ylabel("cell area at the common clock (um^2), log scale", fontsize=style.font, color=TEXT)
    ax.set_title("Cost against accuracy per architecture", loc="left", fontsize=style.font * 1.1, color=TEXT)
    handles = _legend_handles(style, "ringed: cheapest point meeting the target", unroll=True)
    _legend(ax, [h for h in handles if not isinstance(h, Rectangle)], style)
    fig.tight_layout()
    fig.savefig(path, dpi=DPI, facecolor=SURFACE, metadata=PNG_METADATA)
    plt.close(fig)


def defaults_energy(rows: list[dict], path: Path, style: Style = REPORT) -> None:
    """The five default designs: area against energy per transform and against robot-duty power."""
    fig, axes = plt.subplots(1, 2, figsize=(style.width, 3.6), dpi=DPI, sharey=True)
    fig.patch.set_facecolor(SURFACE)
    by = {}
    for r in rows:
        by.setdefault(r["config"], {})[r["stage"]] = r
    for ax, col, xlabel, title in (
            (axes[0], "energy_per_transform_pj", "energy per transform (pJ, estimate), log scale",
             "(a) area against energy per transform"),
            (axes[1], "robot_duty_power_uw", "average power at the robot duty (uW, estimate), log scale",
             "(b) area against robot-duty power")):
        _axes(ax, style)
        ax.set_xscale("log")
        ax.set_yscale("log")
        for config, st in by.items():
            arch = st["post-synthesis"]["arch"]
            syn, route = st["post-synthesis"], st["post-route"]
            if syn[col]:
                _marker(ax, float(syn[col]), float(syn["cell_area_um2"]), arch, False, style)
            if route[col]:
                _marker(ax, float(route[col]), float(route["cell_area_um2"]), arch, True, style)
                ax.annotate("", (float(route[col]), float(route["cell_area_um2"])),
                            (float(syn[col]), float(syn["cell_area_um2"])),
                            arrowprops=dict(arrowstyle="->", color=TEXT_MUTED, linewidth=0.7), zorder=2)
            last = route if route[col] else syn
            _label(ax, float(last[col]), float(last["cell_area_um2"]), config, (7, 0), style)
        _log_axis(ax.xaxis, style)
        _log_axis(ax.yaxis, style, subs=(1.0, 1.5, 2.0, 3.0, 4.0, 5.0, 7.0))
        ax.set_xlabel(xlabel, fontsize=style.small, color=TEXT)
        ax.set_title(title, loc="left", fontsize=style.font, color=TEXT)
        xs = [float(r[col]) for r in rows if r[col]]
        ax.set_xlim(min(xs) / 1.4, max(xs) * 2.2)
    axes[0].set_ylabel("cell area (um^2), log scale", fontsize=style.small, color=TEXT)
    axes[1].text(0.03, 0.97, "post-synthesis only:\nnot measured post-route", transform=axes[1].transAxes,
                 fontsize=style.small, color=TEXT_MUTED, va="top")
    handles = [Line2D([], [], marker="o", linestyle="none", markersize=style.marker, markerfacecolor=SURFACE,
                      markeredgecolor=TEXT_MUTED, markeredgewidth=style.edge * 1.4,
                      label="hollow: post-synthesis (pre-layout netlist, common synthesis clock)"),
               Line2D([], [], marker="o", linestyle="none", markersize=style.marker, markerfacecolor=TEXT_MUTED,
                      markeredgecolor=TEXT, markeredgewidth=style.edge,
                      label="filled: post-route (routed netlist, common place-and-route period)")]
    handles += [Line2D([], [], marker=MARKER[a], linestyle="none", markersize=style.marker, markerfacecolor=COLOR[a],
                       markeredgecolor=TEXT, markeredgewidth=style.edge, label=a) for a in ARCH_ORDER]
    fig.legend(handles=handles, loc="lower center", ncol=4, frameon=False, fontsize=style.small * 0.95,
               labelcolor=TEXT, bbox_to_anchor=(0.5, 0.0))
    fig.tight_layout(rect=(0, 0.17, 1, 1))
    fig.savefig(path, dpi=DPI, facecolor=SURFACE, metadata=PNG_METADATA)
    plt.close(fig)
