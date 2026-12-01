#!/usr/bin/env python3
"""Draw the placed-and-routed cores without a GUI (matplotlib, Agg backend).

Input: the placement extracts results/pnr/placement/<config>_<period>ps.json.gz
that parse_pnr.py builds from IC Compiler's DEF (cell positions; outlines from
the LEF macro sizes) and cell table (block of every cell, clock-tree cells).
Annotations (areas, cell count) come from results/pnr/pnr_summary.csv, the
closing clock of each design from results/pnr/achieved_clock.csv (campaign
ladder).

Cells are coloured by display class (DISPLAY_CLASS): the sine table engine
of ARCH 0 (its ROM copies labelled in the single-design figure), the CORDIC
engine of ARCH 1, 2, the multiplier datapath, the rotator of ARCH 3, 4, the
clock tree, and the remainder (top-level cells).

Output:
  results/pnr/layout_<config>.png         one core, SCALE_PX_PER_UM pixels per
                                          um of die, the same scale for every core
  results/pnr/layout_all.png              every core side by side at one scale,
                                          the largest at which the figure is
                                          COMBINED_WIDTH_PX wide (for a slide)
  results/pnr/layout_all_routing.png      routed signal wire density of every
                                          core at that scale; the colour scale is
                                          capped at the 99.5th percentile of the
                                          bins (DENSITY_CAP_PERCENTILE), denser
                                          bins saturate (arrow on the colour bar)

Fillers are not drawn; the core rows show as a pale background.  The renderer
is deterministic: fixed sizes and DPI, no timestamp in the PNG metadata.
Nothing site-specific is drawn: names, numbers and the library name only.
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.collections import PolyCollection  # noqa: E402
from matplotlib.patches import Patch, Rectangle  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
RESULTS_DIR = REPO_ROOT / "results" / "pnr"
sys.path.insert(0, str(REPO_ROOT / "pnr"))
import layout  # noqa: E402

DPI = 100
SCALE_PX_PER_UM = 2.6          # every single-design figure: 1 um of die = 2.6 px
COMBINED_WIDTH_PX = 1600       # layout_all*.png: this wide, all cores at one scale
MARGIN_PX = {"left": 30, "right": 30, "top": 110, "bottom": 120}
FONT = "DejaVu Sans"

# Display classes and their colours.  Blue, orange and aqua are slots 1-3 of
# the validated categorical palette (they pass every pairwise colour-vision
# check together); violet (slot 7) marks the rotator, which never shares a die
# with another coloured class.  Clock tree near-black, remainder neutral grey.
COLOURS = {
    "table": "#00b894",
    "cordic": "#f47230",
    "datapath": "#257de0",
    "rotator": "#6a4ce2",
    "clock": "#191919",
    "remainder": "#a0a0a0",
}
LABELS = {
    "table": "sine table engine (ROM copies + quadrant logic)",
    "cordic": "CORDIC engine",
    "datapath": "multiplier datapath (4 multipliers)",
    "rotator": "rotator (CORDIC on the vector itself)",
    "clock": "clock-tree buffers",
    "remainder": "remainder (top-level cells)",
}
DISPLAY_ORDER = ("table", "cordic", "datapath", "rotator", "clock", "remainder")


def display_class(category: str, config: str) -> str:
    """Display class of a cell category of layout.block_of in a configuration:
    the trig engine is the sine table of a LUT core and the CORDIC engine of
    a fold/pipe core."""
    if category in ("rom_a", "rom_b"):
        return "table"
    if category == "trig":
        return "table" if config.startswith("lut") else "cordic"
    return {"datapath": "datapath", "rotator": "rotator", "clock": "clock", "top": "remainder"}[category]
SURFACE = "#ffffff"
CORE_BG = "#f1f1f1"
DIE_EDGE = "#666666"
TEXT = "#191919"
TEXT_2 = "#555555"
DENSITY_CAP_PERCENTILE = 99.5  # routing map: top of the colour scale


def load_summary() -> dict[str, dict]:
    path = RESULTS_DIR / "pnr_summary.csv"
    with open(path, newline="") as fh:
        rows = list(csv.DictReader(fh))
    return {(r["campaign"], r["config"], r["period_constraint_ns"]): r for r in rows}


def load_achieved() -> dict[tuple[str, str], dict]:
    path = RESULTS_DIR / "achieved_clock.csv"
    if not path.exists():
        return {}
    with open(path, newline="") as fh:
        return {(r["campaign"], r["config"]): r for r in csv.DictReader(fh)}


def summary_row(summary: dict, ext: dict) -> dict:
    campaign = ext["run"].split("/")[0]
    return summary[(campaign, ext["config"], ext["period_ns"])]


def cell_polys(ext: dict):
    c = ext["cells"]
    x, y, w, h = (np.asarray(c[k], dtype=float) for k in ("x", "y", "w", "h"))
    cat = np.asarray(c["c"], dtype=int)
    verts = np.stack([np.stack([x, y], 1), np.stack([x + w, y], 1),
                      np.stack([x + w, y + h], 1), np.stack([x, y + h], 1)], 1)
    return verts, cat


def draw_core(ax, ext: dict, mode: str = "blocks", vmax: float | None = None, rom_labels: bool = True,
              scale: float = SCALE_PX_PER_UM) -> None:
    """Draw one die into ax in die coordinates (um)."""
    x0, y0, x1, y1 = ext["die"]
    cx0, cy0, cx1, cy1 = ext["core"]
    # clip_on=False: the axes end exactly at the die edge, so a clipped outline
    # would lose the half of its width outside the axes on every side
    ax.add_patch(Rectangle((x0, y0), x1 - x0, y1 - y0, facecolor=SURFACE, edgecolor=DIE_EDGE, lw=0.8,
                           clip_on=False))
    ax.add_patch(Rectangle((cx0, cy0), cx1 - cx0, cy1 - cy0, facecolor=CORE_BG, edgecolor="none"))
    if mode == "blocks":
        verts, cat = cell_polys(ext)
        names = ext["categories"]
        classes = [display_class(n, ext["config"]) for n in names]
        # clock-tree cells last, so the few of them stay visible on top
        for cls in [c for c in DISPLAY_ORDER if c != "clock"] + ["clock"]:
            sel = np.isin(cat, [i for i, c in enumerate(classes) if c == cls])
            if not sel.any():
                continue
            # cells narrower than a pixel would vanish without an outline in their own colour
            ax.add_collection(PolyCollection(verts[sel], facecolors=COLOURS[cls],
                                             edgecolors=COLOURS[cls] if scale < 2 else "none",
                                             linewidths=0.3 if scale < 2 else 0, antialiased=False))
        # direct labels for each ROM copy (where the table engine's cells are)
        for idx, name in enumerate(names):
            if not rom_labels or not name.startswith("rom_"):
                continue
            sel = cat == idx
            if sel.sum() < 5:
                continue
            cxm = float(np.median(verts[sel, 0, 0]))
            cym = float(np.median(verts[sel, 0, 1]))
            ax.text(cxm, cym, "ROM " + name[4:], ha="center", va="center", fontsize=11,
                    color="#ffffff", fontweight="bold", family=FONT,
                    bbox=dict(boxstyle="round,pad=0.2", fc="#191919", ec="none", alpha=0.75))
    else:
        dens = ext["density"]
        grid = np.asarray(dens["um"], dtype=float) / (dens["bin_um"] ** 2)   # um of wire per um^2
        ax.imshow(grid, origin="lower", extent=(x0, x0 + dens["nx"] * dens["bin_um"],
                                                y0, y0 + dens["ny"] * dens["bin_um"]),
                  cmap="Blues", vmin=0, vmax=vmax, interpolation="nearest", zorder=1)
        ax.add_patch(Rectangle((cx0, cy0), cx1 - cx0, cy1 - cy0, facecolor="none",
                               edgecolor=TEXT_2, lw=0.6, zorder=2))
    # I/O pins: short ticks on the die edge (inputs left, outputs right in this flow)
    pins = ext.get("pins", [])
    if pins:
        tick = 0.012 * (x1 - x0)
        for p in pins:
            px, py = p["x"], p["y"]
            if px - x0 < 0.5:
                ax.plot([x0, x0 + tick], [py, py], color=TEXT_2, lw=0.8, solid_capstyle="butt", zorder=3)
            elif x1 - px < 0.5:
                ax.plot([x1 - tick, x1], [py, py], color=TEXT_2, lw=0.8, solid_capstyle="butt", zorder=3)
    ax.set_xlim(x0, x1)
    ax.set_ylim(y0, y1)
    ax.set_aspect("equal")
    ax.axis("off")


def closing_clock(achieved: dict, ext: dict) -> str:
    """'closes at 1.8 ns' from achieved_clock.csv (the ext's campaign)."""
    a = achieved.get((ext["run"].split("/")[0], ext["config"]), {})
    return f"closes at {float(a['achieved_period_ns']):.1f} ns" if a.get("achieved_period_ns") \
        else "no closing ladder period"


def signoff_note(achieved: dict, ext: dict, short: bool = False) -> str:
    """What 'closes at' means: the sign-off that decided it and the margin
    IC Compiler optimised with (achieved_clock.csv, the ext's campaign)."""
    a = achieved.get((ext["run"].split("/")[0], ext["config"]), {})
    margin = a.get("impl_margin_ns", "")
    if short:
        return (f"post-route sign-off ss0p95v125c / ff1p16vn40c, "
                f"IC Compiler margin {float(margin):.2f} ns" if margin else "post-route sign-off")
    return ("closes at = the fastest 100 ps clock step whose layout meets post-route sign-off: PrimeTime setup and "
            "design rules on ss0p95v125c/Cmax,\nhold on ff1p16vn40c/Cmin, zero routing DRC and LVS errors"
            + (f"; IC Compiler optimised with a {float(margin):.2f} ns setup margin over sign-off." if margin else "."))


def annotation(row: dict, clock: str, note: str = "") -> list[str]:
    return [
        f"cell area {float(row['area_std_cells_um2']) / 1000:.1f}k µm², "
        f"core {float(row['core_area_um2']) / 1000:.1f}k µm²",
        f"{int(row['total_cells']):,} cells, {int(row['ff_count']):,} flip-flops, "
        f"util. {float(row['placement_util_pct']):.0f} %",
        f"{clock} (routed here at {float(row['period_constraint_ns']):.1f} ns)",
        *([note] if note else []),
    ]


def short_annotation(row: dict, clock: str) -> list[str]:
    """Caption lines of layout_all.png, short enough for a narrow column."""
    return [
        f"cell area {float(row['area_std_cells_um2']) / 1000:.1f}k µm²",
        f"core {float(row['core_area_um2']) / 1000:.1f}k µm²",
        clock,
    ]


def scale_bar(fig, ax, length_um: float, label: str, scale: float = SCALE_PX_PER_UM, y_px: float = 38) -> None:
    """Scale bar under ax, in figure pixels, length_um long, y_px above the bottom edge."""
    fig_w, fig_h = fig.get_size_inches() * DPI
    bbox = ax.get_position()
    px = length_um * scale
    x_left = bbox.x0
    y = y_px / fig_h
    # butt caps: the default projecting caps would add half the line width at each end
    fig.add_artist(plt.Line2D([x_left, x_left + px / fig_w], [y, y], color=TEXT, lw=3,
                              solid_capstyle="butt", transform=fig.transFigure))
    fig.text(x_left + px / fig_w + 8 / fig_w, y, label, va="center", ha="left", fontsize=12,
             color=TEXT, family=FONT)


def present(ext: dict) -> set[str]:
    """Categories that have at least one drawn cell."""
    return {ext["categories"][i] for i in set(ext["cells"]["c"])}


def present_classes(ext: dict) -> set[str]:
    return {display_class(c, ext["config"]) for c in present(ext)}


def legend_handles(classes: set[str]) -> list[Patch]:
    return [Patch(facecolor=COLOURS[c], edgecolor="none", label=LABELS[c])
            for c in DISPLAY_ORDER if c in classes]


def figure_size(dies: list[list[float]], gap_px: float, extra_top: float = 0.0,
                scale: float = SCALE_PX_PER_UM) -> tuple[float, float, list]:
    """Figure size (px) for dies side by side at scale px/um, tops aligned."""
    widths = [(d[2] - d[0]) * scale for d in dies]
    heights = [(d[3] - d[1]) * scale for d in dies]
    W = MARGIN_PX["left"] + MARGIN_PX["right"] + sum(widths) + gap_px * (len(dies) - 1)
    H = MARGIN_PX["top"] + extra_top + MARGIN_PX["bottom"] + max(heights)
    boxes = []
    x = MARGIN_PX["left"]
    for w, h in zip(widths, heights):
        boxes.append((x, MARGIN_PX["bottom"] + max(heights) - h, w, h))
        x += w + gap_px
    return W, H, boxes


def add_axes_px(fig, box, W, H):
    x, y, w, h = box
    return fig.add_axes([x / W, y / H, w / W, h / H])


COMBINED_GAP_PX = 40.0
FOOTNOTE_PX = 44.0             # layout_all.png: two caption lines under the legend
COMBINED_MIN_COL_PX = 205.0    # a column holds the caption lines of short_annotation


def combined_layout(dies: list[list[float]], scale: float) -> tuple[float, float, list]:
    """Width, height and die boxes (px) of the combined figure at ``scale``;
    columns narrower than their caption are widened, the scale kept."""
    W, H, boxes = figure_size(dies, COMBINED_GAP_PX, extra_top=60, scale=scale)
    shift = 0.0
    new_boxes = []
    for (x, y, w, h) in boxes:
        pad = max(0.0, COMBINED_MIN_COL_PX - w)
        new_boxes.append((x + shift + pad / 2, y, w, h))
        shift += pad
    return W + shift, H, new_boxes


def combined_scale(dies: list[list[float]]) -> float:
    """The largest scale (px/um, 0.01 steps) at which the combined figure is at
    most COMBINED_WIDTH_PX wide."""
    scale = 0.01
    while combined_layout(dies, scale + 0.01)[0] <= COMBINED_WIDTH_PX:
        scale += 0.01
    return round(scale, 2)


def scale_bar_um(scale: float) -> float:
    """A round scale-bar length of about 80 px."""
    return min((10, 20, 25, 50, 100, 200), key=lambda um: abs(um * scale - 80))


def render_combined(exts: list[dict], summary: dict, achieved: dict, out: Path, mode: str = "blocks") -> float:
    dies = [e["die"] for e in exts]
    scale = combined_scale(dies)
    W, H, new_boxes = combined_layout(dies, scale)
    # every figure is exactly COMBINED_WIDTH_PX wide: the slack goes to both margins
    extra = COMBINED_WIDTH_PX - W
    new_boxes = [(x + extra / 2, y, w, h) for (x, y, w, h) in new_boxes]
    W = COMBINED_WIDTH_PX
    # room under the legend for the two-line note on what 'closes at' means
    foot = FOOTNOTE_PX if mode == "blocks" else 0
    H += foot
    new_boxes = [(x, y + foot, w, h) for (x, y, w, h) in new_boxes]
    fig = plt.figure(figsize=(W / DPI, H / DPI), dpi=DPI, facecolor=SURFACE)
    vmax = None
    if mode == "routing":
        vmax = max(float(np.percentile(np.asarray(e["density"]["um"], float), DENSITY_CAP_PERCENTILE)) for e in exts) \
            / exts[0]["density"]["bin_um"] ** 2
    for ext, box in zip(exts, new_boxes):
        ax = add_axes_px(fig, box, W, H)
        draw_core(ax, ext, mode, vmax, rom_labels=False, scale=scale)
        row = summary_row(summary, ext)
        x, y, w, h = box
        cx = (x + w / 2) / W
        fig.text(cx, (y + h + 70) / H, ext["config"], ha="center", va="bottom", fontsize=18,
                 fontweight="bold", color=TEXT, family=FONT)
        for k, line in enumerate(short_annotation(row, closing_clock(achieved, ext))):
            fig.text(cx, (y + h + 50 - 19 * k) / H, line, ha="center", va="bottom", fontsize=13,
                     color=TEXT_2, family=FONT)
    periods = sorted({float(e["period_ns"]) for e in exts})
    routed = (f"all routed at {periods[0]:.1f} ns" if len(periods) == 1
              else "routed at " + ", ".join(f"{e['config']} {float(e['period_ns']):.1f} ns" for e in exts))
    count = {3: "three", 4: "four", 5: "five", 6: "six"}.get(len(exts), str(len(exts)))
    title = (f"park_core after place and route: {count} architectures, {routed}, one scale (SAED32 RVT)"
             if mode == "blocks" else f"Routed signal wire density, {routed}, one scale")
    fig.text(MARGIN_PX["left"] / W, (H - 22) / H, title, ha="left", va="top", fontsize=17,
             color=TEXT, family=FONT)
    if mode == "blocks":
        handles = legend_handles(set().union(*(present_classes(e) for e in exts)))
        fig.legend(handles=handles, loc="lower right", ncol=3, frameon=False, fontsize=12.5,
                   bbox_to_anchor=(1 - MARGIN_PX["right"] / W, (2 + foot) / H), handlelength=1.2,
                   columnspacing=1.2)
    else:
        sm = plt.cm.ScalarMappable(cmap="Blues", norm=plt.Normalize(0, vmax))
        cax = fig.add_axes([(W - MARGIN_PX["right"] - 420) / W, 78 / H, 400 / W, 14 / H])
        cb = fig.colorbar(sm, cax=cax, orientation="horizontal", extend="max")
        cb.set_label(f"signal wire per area (µm / µm²), all metal layers\n"
                     f"scale capped at the {DENSITY_CAP_PERCENTILE:g}th percentile of the bins", fontsize=12)
        cb.ax.tick_params(labelsize=11)
    bar = scale_bar_um(scale)
    scale_bar(fig, fig.axes[0], bar, f"{bar:g} µm", scale, y_px=38 + foot)
    if foot:
        fig.text(MARGIN_PX["left"] / W, 6 / H, signoff_note(achieved, exts[0]), ha="left", va="bottom",
                 fontsize=11.5, color=TEXT_2, family=FONT, linespacing=1.4)
    fig.savefig(out, dpi=DPI, facecolor=SURFACE, metadata={"Software": None})
    plt.close(fig)
    return scale


def render_single(ext: dict, summary: dict, achieved: dict, out: Path) -> None:
    # title and three annotation lines above the die (130 px), legend and scale bar below (150 px)
    W, H, boxes = figure_size([ext["die"]], 0, extra_top=20)
    min_w = 720.0
    pad = max(0.0, min_w - W)
    W += pad
    extra_bottom = 30
    H += extra_bottom
    box = (boxes[0][0] + pad / 2, boxes[0][1] + extra_bottom, boxes[0][2], boxes[0][3])
    fig = plt.figure(figsize=(W / DPI, H / DPI), dpi=DPI, facecolor=SURFACE)
    ax = add_axes_px(fig, box, W, H)
    draw_core(ax, ext, "blocks")
    row = summary_row(summary, ext)
    fig.text(0.5, (H - 18) / H, f"{ext['config']} at {float(ext['period_ns']):.1f} ns", ha="center",
             va="top", fontsize=20, fontweight="bold", color=TEXT, family=FONT)
    for k, line in enumerate(annotation(row, closing_clock(achieved, ext), signoff_note(achieved, ext, short=True))):
        fig.text(0.5, (H - 48 - 18 * k) / H, line, ha="center", va="top", fontsize=12.5 if k < 3 else 11,
                 color=TEXT_2, family=FONT)
    fig.legend(handles=legend_handles(present_classes(ext)), loc="lower center", ncol=2, frameon=False,
               fontsize=11.5, bbox_to_anchor=(0.5, 50 / H), handlelength=1.2)
    scale_bar(fig, ax, 50.0, "50 µm")
    fig.savefig(out, dpi=DPI, facecolor=SURFACE, metadata={"Software": None})
    plt.close(fig)


def load_extracts(paths: list[Path] | None = None) -> list[dict]:
    paths = paths or sorted((RESULTS_DIR / "placement").glob("*.json.gz"))
    exts = [layout.read_json_gz(p) for p in paths]
    order = {"lut": 0, "fold": 1, "pipe": 2, "rfold": 3, "rpipe": 4}
    exts.sort(key=lambda e: (order.get("".join(ch for ch in e["config"] if ch.isalpha()), 9), e["config"]))
    return exts


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out-dir", type=Path, default=RESULTS_DIR, help="where the PNGs go")
    args = ap.parse_args()
    exts = load_extracts()
    if not exts:
        sys.exit("no placement extracts in results/pnr/placement/ (run pnr/parse_pnr.py)")
    summary = load_summary()
    achieved = load_achieved()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for ext in exts:
        out = args.out_dir / f"layout_{ext['config']}.png"
        render_single(ext, summary, achieved, out)
        written.append(out)
    render_combined(exts, summary, achieved, args.out_dir / "layout_all.png", "blocks")
    render_combined(exts, summary, achieved, args.out_dir / "layout_all_routing.png", "routing")
    written += [args.out_dir / "layout_all.png", args.out_dir / "layout_all_routing.png"]
    for p in written:
        print(f"wrote {p.relative_to(REPO_ROOT) if p.is_relative_to(REPO_ROOT) else p}")


if __name__ == "__main__":
    main()
