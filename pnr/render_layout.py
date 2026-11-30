#!/usr/bin/env python3
"""Draw the placed-and-routed cores without a GUI (matplotlib, Agg backend).

Input: the placement extracts results/pnr/placement/<config>_<period>ps.json.gz
that parse_pnr.py builds from IC Compiler's DEF (cell positions; outlines from
the LEF macro sizes) and cell table (block of every cell, clock-tree cells),
or a DEF directly with --def/--cells.  Annotations (core area, cell count,
clock) come from results/pnr/pnr_summary.csv.

Output, all at the same physical scale (SCALE_PX_PER_UM pixels per um of die):
  results/pnr/layout_<config>.png         one core, cells coloured by block
  results/pnr/layout_all.png              every core side by side, for slides
  results/pnr/layout_all_routing.png      routed signal wire density of every
                                          core, same scale; the colour scale is
                                          capped at the 99.5th percentile of the
                                          bins (DENSITY_CAP_PERCENTILE), denser
                                          bins saturate (arrow on the colour bar)

Fillers are not drawn; the core rows show as a pale background.  The renderer
is deterministic: fixed sizes and DPI, no timestamp in the PNG metadata.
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
SCALE_PX_PER_UM = 2.6          # identical for every figure: 1 um of die = 2.6 px
MARGIN_PX = {"left": 30, "right": 30, "top": 110, "bottom": 120}
FONT = "DejaVu Sans"

# Block colours (validated categorical slots: blue, orange, aqua; ROM b a darker
# step of the ROM hue; clock tree near-black; top-level glue neutral grey).
COLOURS = {
    "datapath": "#257de0",
    "trig": "#f47230",
    "rom_a": "#00b894",
    "rom_b": "#0e6b57",
    "clock": "#191919",
    "top": "#6b6b6b",
}
LABELS = {
    "datapath": "shared datapath (u_dp)",
    "trig": "trig engine (u_trig, without ROM)",
    "rom_a": "sine ROM copy a (u_rom_a)",
    "rom_b": "sine ROM copy b (u_rom_b)",
    "clock": "clock-tree buffers",
    "top": "top-level buffers/inverters",
}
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


def draw_core(ax, ext: dict, mode: str = "blocks", vmax: float | None = None) -> None:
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
        # clock-tree cells last, so the few of them stay visible on top
        order = [names.index(k) for k in names if k != "clock"] + \
                ([names.index("clock")] if "clock" in names else [])
        for idx in order:
            sel = cat == idx
            if not sel.any():
                continue
            colour = COLOURS.get(names[idx], "#888888")
            ax.add_collection(PolyCollection(verts[sel], facecolors=colour, edgecolors="none",
                                             antialiased=False))
        # direct labels for each ROM copy (secondary encoding besides colour)
        for idx, name in enumerate(names):
            if not name.startswith("rom_"):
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


def annotation(row: dict) -> list[str]:
    return [
        f"core {float(row['core_width_um']):.0f} x {float(row['core_height_um']):.0f} um "
        f"= {float(row['core_area_um2']) / 1000:.1f}k um²",
        f"{int(row['total_cells']):,} cells, {int(row['ff_count']):,} flip-flops",
        f"cell area {float(row['area_std_cells_um2']) / 1000:.1f}k um², "
        f"placement util. {float(row['placement_util_pct']):.0f} %",
    ]


def scale_bar(fig, ax, length_um: float, label: str) -> None:
    """Scale bar under ax, in figure pixels, length_um long."""
    fig_w, fig_h = fig.get_size_inches() * DPI
    bbox = ax.get_position()
    px = length_um * SCALE_PX_PER_UM
    x_left = bbox.x0
    y = 38 / fig_h
    # butt caps: the default projecting caps would add half the line width at each end
    fig.add_artist(plt.Line2D([x_left, x_left + px / fig_w], [y, y], color=TEXT, lw=3,
                              solid_capstyle="butt", transform=fig.transFigure))
    fig.text(x_left + px / fig_w + 8 / fig_w, y, label, va="center", ha="left", fontsize=12,
             color=TEXT, family=FONT)


def present(ext: dict) -> set[str]:
    """Categories that have at least one drawn cell."""
    return {ext["categories"][i] for i in set(ext["cells"]["c"])}


def legend_handles(categories: set[str]) -> list[Patch]:
    return [Patch(facecolor=COLOURS[c], edgecolor="none", label=LABELS[c])
            for c in layout.CATEGORIES if c in categories]


def figure_size(dies: list[list[float]], gap_px: float, extra_top: float = 0.0) -> tuple[float, float, list]:
    """Figure size (px) for dies side by side at SCALE_PX_PER_UM, tops aligned."""
    widths = [(d[2] - d[0]) * SCALE_PX_PER_UM for d in dies]
    heights = [(d[3] - d[1]) * SCALE_PX_PER_UM for d in dies]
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


def render_combined(exts: list[dict], summary: dict, out: Path, mode: str = "blocks") -> None:
    gap = 70.0
    # each column needs room for its title and three annotation lines
    min_col = 330.0
    dies = [e["die"] for e in exts]
    W, H, boxes = figure_size(dies, gap, extra_top=60)
    # widen columns narrower than the annotation text, keeping the scale
    shift = 0.0
    new_boxes = []
    for (x, y, w, h) in boxes:
        pad = max(0.0, min_col - w)
        new_boxes.append((x + shift + pad / 2, y, w, h))
        shift += pad
    W += shift
    fig = plt.figure(figsize=(W / DPI, H / DPI), dpi=DPI, facecolor=SURFACE)
    vmax = None
    if mode == "routing":
        vmax = max(float(np.percentile(np.asarray(e["density"]["um"], float), DENSITY_CAP_PERCENTILE)) for e in exts) \
            / exts[0]["density"]["bin_um"] ** 2
    for ext, box in zip(exts, new_boxes):
        ax = add_axes_px(fig, box, W, H)
        draw_core(ax, ext, mode, vmax)
        row = summary_row(summary, ext)
        x, y, w, h = box
        cx = (x + w / 2) / W
        fig.text(cx, (y + h + 70) / H, ext["config"], ha="center", va="bottom", fontsize=20,
                 fontweight="bold", color=TEXT, family=FONT)
        for k, line in enumerate(annotation(row)):
            fig.text(cx, (y + h + 52 - 19 * k) / H, line, ha="center", va="bottom", fontsize=12.5,
                     color=TEXT_2, family=FONT)
    period = exts[0]["period_ns"]
    title = ("Placed and routed park_core, SAED32 RVT, IC Compiler, common clock "
             f"{float(period):.1f} ns" if mode == "blocks" else
             f"Routed signal wire density, common clock {float(period):.1f} ns")
    fig.text(MARGIN_PX["left"] / W, (H - 22) / H, title, ha="left", va="top", fontsize=20,
             color=TEXT, family=FONT)
    if mode == "blocks":
        handles = legend_handles(set().union(*(present(e) for e in exts)))
        fig.legend(handles=handles, loc="lower right", ncol=3, frameon=False, fontsize=12.5,
                   bbox_to_anchor=(1 - MARGIN_PX["right"] / W, 2 / H), handlelength=1.2,
                   columnspacing=1.2)
    else:
        sm = plt.cm.ScalarMappable(cmap="Blues", norm=plt.Normalize(0, vmax))
        cax = fig.add_axes([(W - MARGIN_PX["right"] - 420) / W, 78 / H, 400 / W, 14 / H])
        cb = fig.colorbar(sm, cax=cax, orientation="horizontal", extend="max")
        cb.set_label(f"signal wire per area (um / um²), all metal layers\n"
                     f"scale capped at the {DENSITY_CAP_PERCENTILE:g}th percentile of the bins", fontsize=12)
        cb.ax.tick_params(labelsize=11)
    scale_bar(fig, fig.axes[0], 50.0, "50 um")
    fig.savefig(out, dpi=DPI, facecolor=SURFACE, metadata={"Software": None})
    plt.close(fig)


def render_single(ext: dict, summary: dict, out: Path) -> None:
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
    for k, line in enumerate(annotation(row)):
        fig.text(0.5, (H - 52 - 19 * k) / H, line, ha="center", va="top", fontsize=12.5,
                 color=TEXT_2, family=FONT)
    fig.legend(handles=legend_handles(present(ext)), loc="lower center", ncol=2, frameon=False,
               fontsize=11.5, bbox_to_anchor=(0.5, 50 / H), handlelength=1.2)
    scale_bar(fig, ax, 50.0, "50 um")
    fig.savefig(out, dpi=DPI, facecolor=SURFACE, metadata={"Software": None})
    plt.close(fig)


def load_extracts(paths: list[Path] | None = None) -> list[dict]:
    paths = paths or sorted((RESULTS_DIR / "placement").glob("*.json.gz"))
    exts = [layout.read_json_gz(p) for p in paths]
    order = {"lut": 0, "fold": 1, "pipe": 2}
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
    args.out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for ext in exts:
        out = args.out_dir / f"layout_{ext['config']}.png"
        render_single(ext, summary, out)
        written.append(out)
    render_combined(exts, summary, args.out_dir / "layout_all.png", "blocks")
    render_combined(exts, summary, args.out_dir / "layout_all_routing.png", "routing")
    written += [args.out_dir / "layout_all.png", args.out_dir / "layout_all_routing.png"]
    for p in written:
        print(f"wrote {p.relative_to(REPO_ROOT) if p.is_relative_to(REPO_ROOT) else p}")


if __name__ == "__main__":
    main()
