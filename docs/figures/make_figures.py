#!/usr/bin/env python3
"""Draw the architecture and timing diagrams of park_core.

    python docs/figures/make_figures.py            # (re)write every SVG and PNG
    python docs/figures/make_figures.py --check    # exit 1 if a committed SVG is stale

Figures (designed behaviour from docs/DESIGN.md sections 3-4 and the RTL):
    park_datapath        common vector datapath, stages D1 and D2
    lut_core             quarter-wave LUT engine (L1, L2) + datapath
    cordic_folded_core   word-serial CORDIC: one shared micro-rotation, N+1-cycle II
    cordic_pipe_core     unrolled CORDIC: stages P0 .. P(N+1), II 1
    timing_comparison    designed accept/output edges of lut256, fold14, pipe14

Word widths come from parkfx.fixed and latencies / initiation intervals from
parkfx.config, the same definitions the integer oracles and experiments use.
The stage names and load edges printed on the core figures come from
stage_plan(), which is checked against Config.latency and Config.ii on every
run.  Every figure must also pass layout_check before it is saved.

Output is deterministic: a fixed SVG hash salt, text converted to paths and
no date or software metadata, so the SVGs are byte-identical from run to run.
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402  (backend must be chosen first)

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "model"))

from parkfx.config import Config  # noqa: E402
from parkfx.fixed import A as A_BITS  # noqa: E402
from parkfx.fixed import CF, CW, F, PF, PW, SW, W, XF, XW, ZW  # noqa: E402

import schematic as sc  # noqa: E402
from layout_check import check_layout  # noqa: E402
from schematic import bus_width, dot, input_pin, register, stage_line, text, wire  # noqa: E402

PNG_DPI = 200
SVG_METADATA = {"Date": None, "Creator": None, "Format": None, "Type": None}
PNG_METADATA = {"Software": None}

matplotlib.rcParams.update({
    "svg.hashsalt": "park-core-figures",
    "svg.fonttype": "path",
    "font.family": "DejaVu Sans",
    "hatch.linewidth": 0.6,
    "path.simplify": False,
})

LUT_CFG = Config("lut", lut_bits=8)
FOLD_CFG = Config("fold", n_iter=14)
PIPE_CFG = Config("pipe", n_iter=14)

TAG_BITS = 2 + 1 + W + W     # quadrant, mode, x, y carried beside the rotation
PIN_X = 6.4                  # input wires start just right of the port names


def q_format(bits: int, frac: int) -> str:
    """Signed fixed-point name, integer bits counting the sign: Q2.14 for (16, 14)."""
    return f"Q{bits - frac}.{frac}"


# ==========================================================================
# Register stages of one transaction
# ==========================================================================

@dataclass(frozen=True)
class Stage:
    name: str      # as printed on the stage boundary
    offset: int    # load edge minus the input transfer edge E


def stage_plan(cfg: Config) -> list[Stage]:
    """Register loads of one transaction, one per edge from its input transfer
    edge E (docs/DESIGN.md sections 3.4-3.5 and the RTL).

    The folded engine's rot register appears once per edge it loads: the
    initial vector at E and micro-rotations 0 .. N-1 at E+1 .. E+N.
    """
    n = cfg.n_iter
    if cfg.arch == "lut":
        engine = ["L1", "L2"]
    elif cfg.arch == "pipe":
        engine = ["P0"] + ["PN" if k == n else f"P{k}" for k in range(1, n + 1)] + ["P(N+1)"]
    else:
        engine = ["rot"] * (n + 1) + ["coefficient register"]
    return [Stage(name, k) for k, name in enumerate(engine + ["D1", "D2"])]


def edge_label(offset: int, cfg: Config) -> str:
    """Load edge relative to E; CORDIC edges near the end are written with N."""
    if cfg.arch != "lut" and offset >= cfg.n_iter - 1:
        k = offset - cfg.n_iter
        return "E+N" + ("" if k == 0 else f"+{k}" if k > 0 else f"−{-k}")
    return "E" if offset == 0 else f"E+{offset}"


def checked_plan(cfg: Config) -> dict[str, list[int]]:
    """Stage plan of cfg as name -> load offsets, after checking it against the
    contract: one register load per edge, the output transfer one edge after
    D2 at Config.latency, and (folded) rot occupied for exactly II edges."""
    plan = stage_plan(cfg)
    assert [s.offset for s in plan] == list(range(cfg.latency)), cfg
    offsets: dict[str, list[int]] = {}
    for s in plan:
        offsets.setdefault(s.name, []).append(s.offset)
    if cfg.arch == "fold":
        assert len(offsets["rot"]) == cfg.ii, cfg
    return offsets


def stage_labels(cfg: Config) -> dict[str, tuple[str, str]]:
    """name -> (name, edge text) for the stage boundaries of a core figure."""
    labels = {}
    for name, offsets in checked_plan(cfg).items():
        edges = [edge_label(k, cfg) for k in offsets]
        labels[name] = (name, edges[0] if len(edges) == 1 else f"{edges[0]} … {edges[-1]}")
    return labels


# ==========================================================================
# Figure 1: common vector datapath
# ==========================================================================

def draw_datapath():
    fig, ax = sc.sheet(61.0)
    sc.title(ax, 60.2, "park_datapath: common vector datapath of all three cores",
             "Four full-width products (D1), then mode-selected add/subtract, one rounding\n"
             "and one saturation (D2).  Latency 2, II 1.")

    text(ax, 0.8, 54.0,
         "from the engine output register (L2, CORDIC coefficient register or P(N+1))",
         ha="left", style="italic", color=sc.NOTE_INK)

    # Input rails: each operand enters at the left and runs down to its last tap.
    mul_x, mul_r = 15.6, 1.6
    rows = {"xc": 37.0, "ys": 31.0, "yc": 25.0, "xs": 19.0}
    operands = {"xc": ("x", "cos"), "ys": ("y", "sin"), "yc": ("y", "cos"), "xs": ("x", "sin")}
    inputs = [("x", W, F, 51.0, 6.6), ("y", W, F, 48.2, 8.0),
              ("cos", CW, CF, 45.4, 9.4), ("sin", CW, CF, 42.6, 10.8)]
    rail_x = {name: rx for name, _, _, _, rx in inputs}
    tap_dy = 0.9
    tap_y = {}
    for key, cy in rows.items():
        a, b = operands[key]
        tap_y[(key, a)] = cy + tap_dy
        tap_y[(key, b)] = cy - tap_dy
    for name, bits, frac, y_in, rx in inputs:
        text(ax, 0.8, y_in, name, size=sc.FS, ha="left", weight="bold")
        text(ax, 0.8, y_in - 1.35, q_format(bits, frac), ha="left", color=sc.NOTE_INK)
        bus_width(ax, 4.6, y_in, bits, side=-1)
        lowest = min(y for (_, op), y in tap_y.items() if op == name)
        wire(ax, [(3.4, y_in), (rx, y_in), (rx, lowest)], arrow=False)
    tap_end = mul_x - (mul_r ** 2 - tap_dy ** 2) ** 0.5
    for (_, op), y in tap_y.items():
        dot(ax, rail_x[op], y)
        wire(ax, [(rail_x[op], y), (tap_end, y)])

    d1_x, reg_w, reg_h = 20.6, 5.4, 3.4
    for key, cy in rows.items():
        sc.op_circle(ax, mul_x, cy, mul_r, "×")
        wire(ax, [(mul_x + mul_r, cy), (d1_x, cy)])
        bus_width(ax, 18.8, cy, PW)
        text(ax, 18.8, cy - 1.35, q_format(PW, PF), color=sc.NOTE_INK)
        register(ax, d1_x, cy - reg_h / 2, reg_w, reg_h, f"p_{key}", size=sc.FS)

    # mode and valid travel beside the products.
    y_mode, y_valid = 13.0, 9.6
    text(ax, 0.8, y_mode, "mode", size=sc.FS, ha="left", weight="bold")
    text(ax, 0.8, y_valid, "valid", size=sc.FS, ha="left", weight="bold")
    wire(ax, [(4.8, y_mode), (d1_x, y_mode)])
    wire(ax, [(4.8, y_valid), (d1_x, y_valid)])
    mode_d1 = register(ax, d1_x, y_mode - 1.3, reg_w, 2.6, "mode_d1")
    valid_d1 = register(ax, d1_x, y_valid - 1.3, reg_w, 2.6, "valid_d1", reset=True)

    # Add/subtract, one per output; the sign of the second operand follows mode_d1.
    add_x, add_w = 28.6, 5.0
    sums = {"u": ("xc", "ys", "±", "su"), "v": ("yc", "xs", "∓", "sv")}
    add_boxes = {}
    for out, (k1, k2, sign2, sum_name) in sums.items():
        y1, y2 = rows[k1], rows[k2]
        box = sc.block(ax, add_x, y2 - 2.0, add_w, y1 - y2 + 4.0, rounded=False)
        add_boxes[out] = box
        wire(ax, [(d1_x + reg_w, y1), (add_x, y1)])
        wire(ax, [(d1_x + reg_w, y2), (add_x, y2)])
        text(ax, add_x + 0.9, y1, "+", size=10)
        text(ax, add_x + 0.9, y2, sign2, size=10)
        text(ax, box.cx + 0.6, box.cy, "add /\nsub")
        text(ax, box.r + 0.3, box.cy + 0.45, sum_name, ha="left", va="bottom", style="italic")

    # mode_d1 picks the sign of the second operand in both adders.
    ctrl_x, branch_x = add_x + add_w / 2, 27.0
    wire(ax, [mode_d1.right(), (ctrl_x, y_mode), (ctrl_x, add_boxes["v"].b)])
    dot(ax, branch_x, y_mode)
    branch_y = (add_boxes["u"].b + add_boxes["v"].t) / 2
    wire(ax, [(branch_x, y_mode), (branch_x, branch_y), (ctrl_x, branch_y),
              (ctrl_x, add_boxes["u"].b)])

    # Round once, saturate, register.
    rnd_x, rnd_w = 38.4, 6.6
    sat_x, sat_w = 49.6, 5.2
    d2_x = 57.6
    rounded_bits = SW + 1 - CF
    for out, box in add_boxes.items():
        cy = box.cy
        wire(ax, [box.right(), (rnd_x, cy)])
        bus_width(ax, 36.0, cy, SW)
        text(ax, 36.0, cy - 1.35, q_format(SW, PF), color=sc.NOTE_INK)
        sc.block(ax, rnd_x, cy - 2.7, rnd_w, 5.4, f"round half\naway from 0\ndrop {CF} b")
        wire(ax, [(rnd_x + rnd_w, cy), (sat_x, cy)])
        bus_width(ax, 46.8, cy, rounded_bits)
        text(ax, 46.8, cy - 1.35, q_format(rounded_bits, F), color=sc.NOTE_INK)
        sc.block(ax, sat_x, cy - 2.7, sat_w, 5.4, f"saturate\nto {W} b")
        wire(ax, [(sat_x + sat_w, cy), (d2_x, cy)])
        bus_width(ax, 55.8, cy, W)
        register(ax, d2_x, cy - reg_h / 2, reg_w, reg_h, out, size=sc.FS)
        wire(ax, [(d2_x + reg_w, cy), (sc.SHEET_W - 0.4, cy)])
        bus_width(ax, 64.6, cy, W)
        text(ax, 64.6, cy - 1.35, q_format(W, F), color=sc.NOTE_INK)
        text(ax, sc.SHEET_W - 0.4, cy + 0.55, out, size=sc.FS, ha="right", va="bottom",
             weight="bold")

    out_valid = register(ax, d2_x, y_valid - 1.3, reg_w, 2.6, "out_valid", reset=True)
    wire(ax, [valid_d1.right(), out_valid.left()])
    sc.output_pin(ax, out_valid.r, sc.SHEET_W - 0.4, y_valid, "out_valid")

    stage_line(ax, d1_x + reg_w / 2, 7.6, 40.0, "D1", "E+T")
    stage_line(ax, d2_x + reg_w / 2, 7.6, 40.0, "D2", "E+T+1")

    text(ax, 31.0, 47.0,
         "mode 0 (forward):  su = p_xc + p_ys,   sv = p_yc − p_xs\n"
         "mode 1 (inverse):  su = p_xc − p_ys,   sv = p_xs + p_yc",
         ha="left")
    sc.legend(ax, 0.8, 4.8, ("reg", "reset", "comb", "stage"))
    sc.notes(ax, 0.8, 2.6, [
        "E = input transfer edge of the core, T = engine register stages (LUT 2, CORDIC N+2); "
        "out_valid is high",
        "(output transfer) at edge E+T+2."])
    return fig


# ==========================================================================
# Figure 2: LUT core
# ==========================================================================

def draw_lut_core():
    m = LUT_CFG.lut_bits
    grid_bits, addr_bits, rom_words = m + 2, m + 1, (1 << m) + 1
    rom_bits = CF + 1
    stages = stage_labels(LUT_CFG)
    fig, ax = sc.sheet(69.0)
    sc.title(ax, 68.2, f"LUT core (ARCH 0), drawn for {LUT_CFG.name}: M = LUT_BITS = {m}",
             "Quarter-wave sine ROM, two copies read in the same cycle; engine stages L1, L2,\n"
             f"then datapath stages D1, D2.  Latency {LUT_CFG.latency}, II {LUT_CFG.ii}.")

    y_a, y_b, y_q = 45.0, 38.5, 32.0
    y_mode, y_x, y_y, y_valid, y_ready = 26.0, 23.0, 20.0, 16.5, 12.6
    stage_top = 51.0
    reg_w, reg_h = 4.4, 3.2

    input_pin(ax, y_a, "theta", bits=A_BITS)
    input_pin(ax, y_mode, "mode")
    input_pin(ax, y_x, "x", bits=W)
    input_pin(ax, y_y, "y", bits=W)
    input_pin(ax, y_valid, "in_valid")
    text(ax, 6.0, y_ready, "in_ready", size=sc.FS, ha="right", weight="bold")
    wire(ax, [(9.4, y_ready), (PIN_X, y_ready)])
    text(ax, 9.8, y_ready, "1  (constant: always ready)", ha="left", color=sc.NOTE_INK)

    # Phase grid and the bus split into quadrant and index.
    grid = sc.block(ax, 8.8, y_a - 3.0, 6.0, 6.0, f"phase grid\nθ[15 : {A_BITS - 2 - m}]")
    wire(ax, [(PIN_X, y_a), grid.left()])
    split_x = 17.0
    ax.add_patch(plt.Rectangle((split_x - 0.3, y_q - 1.0), 0.6, y_a - y_q + 2.0,
                               facecolor=sc.INK, edgecolor=sc.INK, zorder=3))
    wire(ax, [grid.right(), (split_x - 0.3, y_a)], arrow=False)
    bus_width(ax, 15.75, y_a, grid_bits)
    text(ax, split_x + 0.6, y_a + 0.6, "i", ha="left", va="bottom", style="italic")
    text(ax, split_x + 0.6, y_q + 0.6, "q", ha="left", va="bottom", style="italic")
    text(ax, 16.0, y_q - 2.4, f"g = {{q, i}}:  q = g[{m + 1}:{m}],  i = g[{m - 1}:0]",
         ha="left", color=sc.NOTE_INK)

    # Two ROM copies, one address each.
    rom_x, rom_w, rom_h = 23.8, 7.0, 5.0
    branch_x = 19.7
    rom_label = f"sin ROM\n{rom_words} × {rom_bits} b"
    rom_a = sc.block(ax, rom_x, y_a - rom_h / 2, rom_w, rom_h, rom_label)
    text(ax, rom_a.cx, rom_a.t + 0.5, "u_rom_a:  a = SIN_ROM[i]", va="bottom", style="italic")
    wire(ax, [(split_x + 0.3, y_a), rom_a.left()])
    dot(ax, branch_x, y_a)
    bus_width(ax, 21.6, y_a, addr_bits)
    text(ax, 21.6, y_a - 1.35, "{0, i}", color=sc.NOTE_INK)
    sub = sc.block(ax, branch_x - 1.6, y_b - 1.6, 3.2, 3.2, f"2$^{{{m}}}$−i")
    wire(ax, [(branch_x, y_a), (branch_x, sub.t)])
    rom_b = sc.block(ax, rom_x, y_b - rom_h / 2, rom_w, rom_h, rom_label)
    text(ax, rom_b.cx, rom_b.b - 0.5, f"u_rom_b:  b = SIN_ROM[2$^{{{m}}}$−i]", va="top",
         style="italic")
    wire(ax, [sub.right(), rom_b.left()])
    bus_width(ax, 22.0, y_b, addr_bits)

    # Stage L1: ROM words, quadrant, and the operands carried alongside.
    l1_x = 33.2
    reg_a = register(ax, l1_x, y_a - reg_h / 2, reg_w, reg_h, "a", size=sc.FS)
    reg_b = register(ax, l1_x, y_b - reg_h / 2, reg_w, reg_h, "b", size=sc.FS)
    reg_q = register(ax, l1_x, y_q - reg_h / 2, reg_w, reg_h, "q", align=True, size=sc.FS)
    wire(ax, [rom_a.right(), reg_a.left()])
    wire(ax, [rom_b.right(), reg_b.left()])
    bus_width(ax, 31.6, y_a, rom_bits)
    bus_width(ax, 31.6, y_b, rom_bits)
    wire(ax, [(split_x + 0.3, y_q), reg_q.left()])
    bus_width(ax, 27.0, y_q, 2)
    side_rows = (("mode", y_mode, False), ("x", y_x, False), ("y", y_y, False),
                 ("valid", y_valid, True))
    l1_side = {}
    for name, yy, rst in side_rows:
        l1_side[name] = register(ax, l1_x, yy - 1.3, reg_w, 2.6, name, align=not rst,
                                 reset=rst)
        wire(ax, [(PIN_X, yy), (l1_x, yy)])

    # Quadrant reconstruction: zero-extend, negate, select by q.
    rec = sc.block(ax, 39.0, y_b - 3.5, 7.6, y_a - y_b + 7.0,
                   f"zero-extend\nto {CW} b,\nnegate,\nselect by q")
    wire(ax, [reg_a.right(), (rec.l, y_a)])
    wire(ax, [reg_b.right(), (rec.l, y_b)])
    wire(ax, [reg_q.right(), (rec.cx, y_q), (rec.cx, rec.b)])

    # Stage L2: signed coefficients and the aligned operands.
    l2_x = 49.0
    reg_c = register(ax, l2_x, y_a - reg_h / 2, reg_w, reg_h, "cos", size=sc.FS)
    reg_s = register(ax, l2_x, y_b - reg_h / 2, reg_w, reg_h, "sin", size=sc.FS)
    wire(ax, [(rec.r, y_a), reg_c.left()])
    wire(ax, [(rec.r, y_b), reg_s.left()])
    bus_width(ax, 47.4, y_a, CW)
    bus_width(ax, 47.4, y_b, CW)
    for name, yy, rst in side_rows:
        register(ax, l2_x, yy - 1.3, reg_w, 2.6, name, align=not rst, reset=rst)
        wire(ax, [l1_side[name].right(), (l2_x, yy)])

    # Quadrant table above the reconstruction block.
    table_x, table_y = rec.cx - 3.6, 60.6
    text(ax, rec.cx, table_y + 1.9,
         f"φ = i · 90° / 2$^{{{m}}}$:  a = sin φ,  b = cos φ",
         color=sc.NOTE_INK)
    for col, head in enumerate(("q", "cos", "sin")):
        text(ax, table_x + 3.6 * col, table_y, head, weight="bold")
    for row, cells in enumerate((("+b", "+a"), ("−a", "+b"), ("−b", "−a"),
                                 ("+a", "−b"))):
        yy = table_y - 1.45 * (row + 1)
        for col, cell in enumerate((str(row),) + cells):
            text(ax, table_x + 3.6 * col, yy, cell)

    rows_in = (y_a, y_b, y_mode, y_x, y_y, y_valid)
    sc.datapath_block(ax, 55.0, y_valid - 2.5, y_a + 3.0, [(yy, l2_x + reg_w) for yy in rows_in],
                      {"u": (y_a, W), "v": (y_b, W), "out_valid": (y_valid, None)},
                      stage_top=stage_top, d1=stages["D1"], d2=stages["D2"],
                      out_end=sc.SHEET_W - 0.4)

    stage_line(ax, l1_x + reg_w / 2, 14.6, stage_top, *stages["L1"])
    stage_line(ax, l2_x + reg_w / 2, 14.6, stage_top, *stages["L2"])
    last = sc.legend(ax, 0.8, 9.0, ("reg", "align", "reset", "comb", "stage"))
    sc.notes(ax, 0.8, last - 1.8, [
        f"Input transfer at edge E loads L1; out_valid is high at edge E+{LUT_CFG.latency} "
        f"(latency {LUT_CFG.latency}).  M = {m}: grid {grid_bits} b, index {m} b, "
        f"addresses {addr_bits} b,",
        f"{rom_words} × {rom_bits} b per ROM copy."])
    return fig


# ==========================================================================
# Figure 3: folded CORDIC core
# ==========================================================================

def cnt_bits(n_iter: int) -> int:
    """Width of the folded engine's iteration counter (CNT_W in the RTL)."""
    return max(1, (n_iter - 1).bit_length())


def net_label(ax, x, y, name, *, ha="left", va="center"):
    """Named connection: the signal is driven elsewhere in the figure."""
    text(ax, x, y, name, ha=ha, va=va, style="italic")


def schedule_strip(ax, x, y, col_w, label_w, header, rows, *, row_h=2.2, shade_cols=()):
    """Small table: one header row of edges and labelled rows of per-edge entries."""
    n = len(header)
    width = label_w + n * col_w
    height = row_h * (len(rows) + 1)
    for k in shade_cols:
        ax.add_patch(plt.Rectangle((x + label_w + k * col_w, y), col_w, height,
                                   facecolor=sc.SHARED_FILL, edgecolor="none", zorder=0))
    ax.add_patch(plt.Rectangle((x, y), width, height, facecolor="none", edgecolor=sc.INK,
                               linewidth=0.8, zorder=1))
    for r in range(1, len(rows) + 1):
        yy = y + height - r * row_h
        ax.plot([x, x + width], [yy, yy], color=sc.INK, linewidth=0.5, zorder=1)
    for c in range(n + 1):
        xx = x + label_w + c * col_w
        ax.plot([xx, xx], [y, y + height], color=sc.INK, linewidth=0.5, zorder=1)
    top = y + height - row_h / 2
    text(ax, x + 0.5, top, "edge", ha="left", weight="bold")
    for c, h in enumerate(header):
        text(ax, x + label_w + (c + 0.5) * col_w, top, h, weight="bold")
    for r, (name, cells) in enumerate(rows, start=1):
        yy = top - r * row_h
        text(ax, x + 0.5, yy, name, ha="left")
        for c, cell in enumerate(cells):
            text(ax, x + label_w + (c + 0.5) * col_w, yy, cell)


def folded_schedule(cfg: Config):
    """Columns and rows of the folded schedule table, from the stage plan."""
    n, plan = cfg.n_iter, stage_plan(cfg)
    shown = [0, 1, 2, None, n] + list(range(n + 1, cfg.latency + 1))   # None: ellipsis
    short = {"coefficient register": "coef. reg."}

    def cell(k, fn):
        return "…" if k is None else fn(k)

    def rot_load(k):
        if k == 0:
            return "x0, y0, z0"
        if k <= n:
            return "step " + ("N−1" if k == n else str(k - 1))
        return "next load" if k % cfg.ii == 0 else ""

    def result(k):
        if k == cfg.latency:
            return "output"
        return short.get(plan[k].name, plan[k].name) if k >= n else ""

    header = [cell(k, lambda k: edge_label(k, cfg)) for k in shown]
    rows = (("rot loads", [cell(k, rot_load) for k in shown]),
            ("in_ready", [cell(k, lambda k: "1" if k % cfg.ii == 0 else "0") for k in shown]),
            ("result in", [cell(k, result) for k in shown]))
    busy_cols = [c for c, k in enumerate(shown) if k is None or 1 <= k <= n]
    return header, rows, busy_cols


def draw_folded_core():
    cfg = FOLD_CFG
    n = cfg.n_iter
    cw = cnt_bits(n)
    stages = stage_labels(cfg)
    fig, ax = sc.sheet(96.0)
    sc.title(ax, 95.2, f"Folded CORDIC core (ARCH 1), drawn for {cfg.name}: N = N_ITER = {n}",
             f"One micro-rotation stage reused N times per angle (folding).  "
             f"Latency N+4 = {cfg.latency}, II N+1 = {cfg.ii}.")

    # ---------------- upper band: pre-rotation, load mux, rot register, shared stage
    y_main, y_init, y_fb = 77.0, 73.5, 80.5
    rot_x, rot_w, field_h = 28.4, 4.8, 3.0
    input_pin(ax, y_init, "theta", bits=A_BITS)
    pre = sc.block(ax, 8.8, y_init - 5.5, 12.0, 11.0,
                   "pre-rotation\nq = θ[15:14]\nz0 = {00, θ[13:0], 0$^8$}\n"
                   "x0 = X0[N],  y0 = 0")
    wire(ax, [(PIN_X, y_init), pre.left()])
    mux_box = sc.mux(ax, 23.0, y_main - 6.5, 2.6, 13.0)
    text(ax, mux_box.l + 0.7, y_fb, "0")
    text(ax, mux_box.l + 0.7, y_init, "1")
    wire(ax, [(pre.r, y_init), (mux_box.l, y_init)])
    sel_x = mux_box.cx
    wire(ax, [(sel_x, 68.8), (sel_x, mux_box.b + 0.22 * mux_box.h / 2)])
    net_label(ax, sel_x, 68.2, "accept", ha="center", va="top")

    rot, _ = sc.stacked_register(ax, rot_x, y_main - 1.5 * field_h, rot_w,
                                 (("x", XW), ("y", XW), ("z", ZW)), field_h=field_h)
    wire(ax, [mux_box.right(), (rot_x, y_main)])
    bus_width(ax, 26.6, y_main, 3 * XW)
    text(ax, rot.cx, rot.b - 0.4, "en: accept\n∨ busy", va="top", style="italic")
    stage_line(ax, rot.cx, rot.b, 83.0, *stages["rot"])

    # Shared micro-rotation: the only rotation hardware in the engine.
    region = sc.Box(35.4, 62.6, 28.6, 23.4)
    ax.add_patch(plt.Rectangle((region.x, region.y), region.w, region.h,
                               facecolor=sc.SHARED_FILL, edgecolor=sc.NOTE_INK, linewidth=0.8,
                               linestyle=(0, (2, 1.5)), zorder=0))
    text(ax, region.l + 0.7, region.t - 0.6,
         "shared micro-rotation stage\none instance, applied for i = cnt = 0, 1, …, N−1",
         ha="left", va="top", weight="bold")
    addsub = sc.block(ax, 50.4, 64.0, 11.0, 14.6,
                      f"add / sub × 3\n{XW} b each\n\nd = sign(z)\n"
                      "x' = x − d·(y >>> i)\ny' = y + d·(x >>> i)\n"
                      "z' = z − d·ATAN[i]")
    shifter = sc.block(ax, 40.0, 69.6, 6.6, 4.4, "x >>> cnt\ny >>> cnt")
    atan = sc.block(ax, 40.0, 63.6, 6.6, 4.4, f"ATAN[cnt]\nN × {ZW} b")
    wire(ax, [rot.right(0.5), (addsub.l, y_main)])
    bus_width(ax, 48.6, y_main, 3 * XW)
    tap_x = 36.8
    dot(ax, tap_x, y_main)
    wire(ax, [(tap_x, y_main), (tap_x, shifter.cy), shifter.left()])
    bus_width(ax, tap_x, 74.6, 2 * XW, vertical=True)
    wire(ax, [shifter.right(), (addsub.l, shifter.cy)])
    bus_width(ax, 48.4, shifter.cy, 2 * XW)
    wire(ax, [atan.right(), (addsub.l, atan.cy)])
    bus_width(ax, 48.4, atan.cy, ZW)
    text(ax, shifter.cx, shifter.t + 0.4, "variable shift", va="bottom", color=sc.NOTE_INK)

    # Feedback: the step result goes back into the same registers.
    loop_top, loop_x = 88.4, 66.4
    wire(ax, [addsub.right(0.5), (loop_x, addsub.cy), (loop_x, loop_top), (21.7, loop_top),
              (21.7, y_fb), (mux_box.l, y_fb)], lw=2.0)
    bus_width(ax, loop_x, 76.0, 3 * XW, vertical=True)
    text(ax, 43.9, loop_top + 0.8,
         f"feedback: x', y', z' written back into rot at each of the N edges "
         f"{edge_label(1, cfg)} … {edge_label(n, cfg)}", va="bottom", weight="bold")

    # ---------------- middle band: accept and the iteration controller
    y_acc, y_ready = 56.0, 50.6
    acc = sc.block(ax, 12.6, y_acc - 2.6, 11.0, 5.2, "accept = in_valid\n∧ in_ready ∧ ¬rst")
    input_pin(ax, y_acc, "in_valid")
    wire(ax, [(PIN_X, y_acc), acc.left()])
    text(ax, 6.0, y_ready, "in_ready", size=sc.FS, ha="right", weight="bold")
    wire(ax, [(13.2, y_ready), (PIN_X, y_ready)])
    net_label(ax, 13.6, y_ready, "= ¬busy, does not depend on in_valid")

    ctrl = sc.block(ax, 36.0, 49.6, 33.0, 11.6, rounded=False)
    text(ax, ctrl.r - 0.6, ctrl.t - 0.4, "iteration control", ha="right", va="top",
         weight="bold")
    creg_x, creg_w, creg_h = 37.0, 5.6, 2.6
    rule_rows = ((f"cnt {cw} b", "cnt ← 0 on accept, else cnt + 1 while busy"),
                 ("busy", "busy ← 1 on accept, 0 at the edge of step N−1"),
                 ("done", "done ← busy ∧ (cnt = N−1): rot holds the result"))
    regs = []
    for k, (name, rule) in enumerate(rule_rows):
        yy = 57.4 - 3.1 * k
        regs.append(register(ax, creg_x, yy - creg_h / 2, creg_w, creg_h, name, reset=True))
        text(ax, creg_x + creg_w + 0.8, yy, rule, ha="left")
    wire(ax, [acc.right(), (ctrl.l, y_acc)])

    # cnt selects the shift amount and the arctangent of the shared stage.
    cnt_x, branch_y = 38.4, 68.8
    wire(ax, [(cnt_x, regs[0].t), (cnt_x, branch_y), (shifter.cx, branch_y),
              (shifter.cx, shifter.b)])
    dot(ax, cnt_x, atan.cy)
    wire(ax, [(cnt_x, atan.cy), atan.left()])
    bus_width(ax, cnt_x, 61.9, cw, vertical=True, side=-1)

    # ---------------- lower band: held operands, post-rotation, coefficient register
    y_cos, y_sin = 42.6, 39.6
    y_q, y_mode, y_x, y_y, y_valid = 36.0, 33.0, 30.0, 27.0, 23.6
    held_x, reg_w = 22.0, 5.0
    input_pin(ax, y_mode, "mode")
    input_pin(ax, y_x, "x", bits=W)
    input_pin(ax, y_y, "y", bits=W)
    held = {}
    for name, yy in (("q", y_q), ("mode", y_mode), ("x", y_x), ("y", y_y)):
        held[name] = register(ax, held_x, yy - 1.3, reg_w, 2.6, name, align=True)
    for name in ("mode", "x", "y"):
        wire(ax, [(PIN_X, held[name].cy), held[name].left()])
    q_drop_x = 10.6
    wire(ax, [(q_drop_x, pre.b), (q_drop_x, y_q), held["q"].left()])
    bus_width(ax, q_drop_x, 64.4, 2, vertical=True)
    text(ax, held_x + reg_w / 2, y_y - 1.8, "held copy", va="top", weight="bold")
    text(ax, held_x + reg_w / 2, y_y - 3.2, f"en: accept\nloads at {edge_label(0, cfg)}",
         va="top", style="italic")

    post = sc.block(ax, 36.0, 37.6, 11.0, 7.0,
                    f"post-rotation\nrha(·, {XF - CF}) → {q_format(CW, CF)}\n"
                    "rotate by q · 90°")
    drop_x, drop_y = 34.2, 43.4
    dot(ax, drop_x, y_main)
    wire(ax, [(drop_x, y_main), (drop_x, drop_y), (post.l, drop_y)])
    bus_width(ax, drop_x, 46.6, 2 * XW, vertical=True, side=-1)
    wire(ax, [held["q"].right(), (post.cx, y_q), (post.cx, post.b)])

    coef_x = 50.0
    reg_cos = register(ax, coef_x, y_cos - 1.3, reg_w, 2.6, "cos", size=sc.FS)
    reg_sin = register(ax, coef_x, y_sin - 1.3, reg_w, 2.6, "sin", size=sc.FS)
    wire(ax, [(post.r, y_cos), reg_cos.left()])
    wire(ax, [(post.r, y_sin), reg_sin.left()])
    bus_width(ax, 48.2, y_cos, CW)
    bus_width(ax, 48.2, y_sin, CW, side=-1)
    for name, yy in (("mode", y_mode), ("x", y_x), ("y", y_y)):
        register(ax, coef_x, yy - 1.3, reg_w, 2.6, name, align=True)
        wire(ax, [held[name].right(), (coef_x, yy)])
    register(ax, coef_x, y_valid - 1.3, reg_w, 2.6, "valid", reset=True)
    wire(ax, [(coef_x - 2.6, y_valid), (coef_x, y_valid)])
    net_label(ax, coef_x - 2.9, y_valid, "done", ha="right")
    text(ax, 50.3, y_valid - 1.8, "loads every edge;\nvalid only when done", va="top",
         color=sc.NOTE_INK)

    stage_top = 44.4
    name, edge = stages["coefficient register"]
    stage_line(ax, coef_x + reg_w / 2, y_valid - 1.3, stage_top, "coefficient\nregister", edge)
    rows_in = (y_cos, y_sin, y_mode, y_x, y_y, y_valid)
    sc.datapath_block(ax, 56.0, 21.4, stage_top - 0.4, [(yy, coef_x + reg_w) for yy in rows_in],
                      {"u": (y_cos, W), "v": (y_sin - 1.0, W), "out_valid": (y_valid, None)},
                      stage_top=stage_top, d1=stages["D1"], d2=stages["D2"],
                      out_end=sc.SHEET_W - 0.4)

    # ---------------- schedule of one transaction
    header, rows_s, busy_cols = folded_schedule(cfg)
    text(ax, 0.8, 16.6, "Schedule of one transaction with a request offered on every cycle "
         "(shaded: rot busy, in_ready = 0):", ha="left", va="bottom", weight="bold")
    schedule_strip(ax, 0.8, 7.6, 6.65, 8.4, header, rows_s, row_h=2.2, shade_cols=busy_cols)
    sc.legend(ax, 0.8, 5.0, ("reg", "align", "reset", "comb", "shared", "stage"))
    return fig


# ==========================================================================
# Figure 4: pipelined CORDIC core
# ==========================================================================

def pipe_register_bits(n_iter: int) -> dict[str, int]:
    """Flip-flop bits declared by trig_cordic_pipe, grouped by role.

    rotation   z in P0, x/y/z in P1 .. P(N-1), x/y in PN, cos/sin in P(N+1)
    alignment  tag (q, mode, x, y) + vld in P0 .. PN, mode/x/y + valid in P(N+1)

    These are design counts from the register declarations; synthesis may
    remove bits that turn out constant (for example P1's x after step 0).
    """
    rotation = ZW + (n_iter - 1) * (2 * XW + ZW) + 2 * XW + 2 * CW
    alignment = (n_iter + 1) * (TAG_BITS + 1) + (TAG_BITS - 2) + 1
    return {"rotation": rotation, "alignment": alignment}


def folded_alignment_bits() -> dict[str, int]:
    """Alignment bits declared by trig_cordic_folded: the held copy of the tag
    (q, mode, x, y) and, in the coefficient register, mode/x/y + out_valid."""
    return {"held": TAG_BITS, "output": (TAG_BITS - 2) + 1}


def draw_pipe_core():
    cfg = PIPE_CFG
    n = cfg.n_iter
    stages = stage_labels(cfg)
    fig, ax = sc.sheet(66.0)
    sc.title(ax, 65.2, f"Pipelined CORDIC core (ARCH 2), drawn for {cfg.name}: N = N_ITER = {n}",
             "The micro-rotation unrolled into N copies with a register after each (unfolding).\n"
             f"Latency N+4 = {cfg.latency}, II {cfg.ii}.")

    y_rot, y_tag, y_valid = 46.0, 31.0, 21.6
    stage_top = 56.4
    reg_w, field_h, tag_h = 4.4, 3.0, 2.6
    tag_fields = (("q", 2), ("mode", 1), ("x", W), ("y", W))
    tag_rows = {name: y_tag + (len(tag_fields) / 2 - k - 0.5) * tag_h
                for k, (name, _) in enumerate(tag_fields)}

    # Column plan, left to right.  The ellipsis stands for P2 .. P(N-1) and
    # micro-rotations 1 .. N-2, which repeat the step / register pattern.
    pre_x, p0_x, s0_x, p1_x = 8.8, 12.9, 18.4, 24.3
    dots_x = 30.15
    sl_x, pn_x, post_x, pn1_x, dp_x = 32.2, 39.3, 44.8, 50.5, 55.9

    def rot_register(x, fields):
        return sc.stacked_register(ax, x, y_rot - len(fields) * field_h / 2, reg_w, fields,
                                   field_h=field_h)

    def tag_register(x, fields=tag_fields):
        return sc.stacked_register(ax, x, y_tag - len(fields) * tag_h / 2, reg_w, fields,
                                   field_h=tag_h, align=True)

    def vld_register(x, name="vld"):
        return register(ax, x, y_valid - 1.3, reg_w, 2.6, name, reset=True)

    def step_block(x, w, k, atan):
        return sc.block(ax, x, y_rot - 4.5, w, 9.0, f"step {k}\n>>> {k}\n{atan}")

    def hop(x0, x1, yy, bits=None):
        """Stage-to-stage connection; field widths are printed in the registers,
        so only the multi-field tag buses get a width mark."""
        wire(ax, [(x0, yy), (x1, yy)])
        if bits:
            bus_width(ax, (x0 + x1) / 2 - 0.3, yy, bits)

    # Inputs and pre-rotation.
    input_pin(ax, y_rot, "theta", bits=A_BITS)
    input_pin(ax, tag_rows["mode"], "mode")
    input_pin(ax, tag_rows["x"], "x", bits=W)
    input_pin(ax, tag_rows["y"], "y", bits=W)
    input_pin(ax, y_valid, "in_valid")
    text(ax, 6.0, 17.6, "in_ready", size=sc.FS, ha="right", weight="bold")
    wire(ax, [(9.4, 17.6), (PIN_X, 17.6)])
    text(ax, 9.8, 17.6, "1  (constant)", ha="left", color=sc.NOTE_INK)
    pre = sc.block(ax, pre_x, y_rot - 4.0, 3.0, 8.0, "pre\nq, z0")
    wire(ax, [(PIN_X, y_rot), pre.left()])

    # P0: residual angle only (the start vector X0[N], 0 is a constant), the tag and vld.
    p0, _ = rot_register(p0_x, (("z", ZW),))
    hop(pre.r, p0_x, y_rot)
    tag_register(p0_x)
    vld_register(p0_x)
    wire(ax, [(pre.cx, pre.b), (pre.cx, tag_rows["q"]), (p0_x, tag_rows["q"])])
    for name in ("mode", "x", "y"):
        wire(ax, [(PIN_X, tag_rows[name]), (p0_x, tag_rows[name])])
    wire(ax, [(PIN_X, y_valid), (p0_x, y_valid)])

    # Micro-rotations 0, 1, ..., N-1: fixed shift and constant arctangent in each copy.
    xyz = (("x", XW), ("y", XW), ("z", ZW))
    st0 = step_block(s0_x, 4.8, "0", "ATAN[0]")
    hop(p0.r, st0.l, y_rot)
    text(ax, st0.cx, 54.6, "x0 = X0[N]\ny0 = 0", color=sc.NOTE_INK)
    wire(ax, [(st0.cx, 53.0), (st0.cx, st0.t)])
    rot_register(p1_x, xyz)
    hop(st0.r, p1_x, y_rot)
    stl = step_block(sl_x, 6.0, "N−1", "ATAN[N−1]")
    pn, _ = rot_register(pn_x, (("x", XW), ("y", XW)))
    hop(stl.r, pn_x, y_rot)

    for x in (p1_x, pn_x):
        tag_register(x)
        vld_register(x)
    hop(p0_x + reg_w, p1_x, y_tag, TAG_BITS)
    hop(p0_x + reg_w, p1_x, y_valid)
    for yy, x_in in ((y_rot, stl.l), (y_tag, pn_x), (y_valid, pn_x)):
        wire(ax, [(p1_x + reg_w, yy), (dots_x - 0.9, yy)], arrow=False)
        text(ax, dots_x, yy, "⋯", size=12)
        wire(ax, [(dots_x + 0.9, yy), (x_in, yy)])
    text(ax, dots_x, 52.4, "P2 … P(N−1)", color=sc.NOTE_INK)

    # Post-rotation; P(N+1) holds the coefficients and the tag without q.
    post = sc.block(ax, post_x, y_rot - 4.5, 4.6, 9.0,
                    f"post\nrha(·, {XF - CF})\nq · 90°")
    hop(pn.r, post.l, y_rot)
    wire(ax, [(pn_x + reg_w, tag_rows["q"]), (post.cx, tag_rows["q"]), (post.cx, post.b)])
    _, coef_rows = rot_register(pn1_x, (("cos", CW), ("sin", CW)))
    hop(post.r, pn1_x, y_rot)
    _, out_rows = tag_register(pn1_x, (("mode", 1), ("x", W), ("y", W)))
    hop(pn_x + reg_w, pn1_x, y_tag, TAG_BITS - 2)
    vld_register(pn1_x, "valid")
    hop(pn_x + reg_w, pn1_x, y_valid)

    for x, name in ((p0_x, "P0"), (p1_x, "P1"), (pn_x, "PN"), (pn1_x, "P(N+1)")):
        stage_line(ax, x + reg_w / 2, 19.6, stage_top, *stages[name])

    rows_in = (coef_rows["cos"], coef_rows["sin"], out_rows["mode"], out_rows["x"],
               out_rows["y"], y_valid)
    sc.datapath_block(ax, dp_x, y_valid - 2.4, y_rot + 5.0, [(yy, pn1_x + reg_w) for yy in rows_in],
                      {"u": (coef_rows["cos"], W), "v": (coef_rows["sin"] - 1.0, W),
                       "out_valid": (y_valid, None)},
                      stage_top=stage_top, d1=stages["D1"], d2=stages["D2"],
                      out_end=sc.SHEET_W - 0.4)

    # Alignment cost: the bracket spans every stage that carries the full tag.
    br_y, br_l, br_r = 16.0, p0_x, pn_x + reg_w
    ax.plot([br_l, br_l, br_r, br_r], [br_y + 0.8, br_y, br_y, br_y + 0.8], color=sc.INK,
            linewidth=0.9)
    text(ax, (br_l + br_r) / 2, br_y - 0.5,
         f"alignment (hatched) + vld in each of the N+1 stages P0 … PN:  "
         f"{TAG_BITS} + 1 = {TAG_BITS + 1} b per stage", va="top", weight="bold")
    bits, fold = pipe_register_bits(n), folded_alignment_bits()
    carried = (n + 1) * (TAG_BITS + 1)
    sc.notes(ax, 0.8, 12.6, [
        f"Register bits declared in the RTL at N = {n} (design counts before synthesis): "
        f"alignment {carried} + {bits['alignment'] - carried} = {bits['alignment']} b,",
        f"rotation state and coefficients {bits['rotation']} b.  The folded core aligns with "
        f"{fold['held']} + {fold['output']} = {sum(fold.values())} b: one held "
        f"{fold['held']}-b copy instead of P0 … PN, then",
        f"the same {fold['output']}-b output tag and valid.  P0 stores only z (the start vector "
        f"is constant); PN drops z, which post does not use."])
    sc.legend(ax, 0.8, 5.0, ("reg", "align", "reset", "comb", "stage"))
    return fig


# ==========================================================================
# Figure 5: designed timing of the three default cores
# ==========================================================================

def draw_timing():
    cores = (LUT_CFG, FOLD_CFG, PIPE_CFG)
    for cfg in cores:
        checked_plan(cfg)

    first, last = -1, 35
    t0, t1 = first - 0.8, last + 0.45
    x0, dx = 13.0, 1.5
    rise = 0.12            # registered signals change just after the edge that loads them

    def xe(t):
        return x0 + dx * (t - t0)

    fig, ax = sc.sheet(76.0)
    sc.title(ax, 75.2,
             "Designed cycle behaviour, request offered on every cycle (not a measurement)",
             "Cycle numbers from the design contract (docs/DESIGN.md sections 3.6 and 4.1)\n"
             "as encoded in parkfx.config; the sink is always ready.")
    label_x = x0 - 0.8

    def unknown(y, t_end, h):
        """Level not defined before the first reset edge: a grey band."""
        ax.add_patch(plt.Rectangle((xe(t0), y - h / 2), xe(t_end) - xe(t0), h,
                                   facecolor="#bdbdbd", edgecolor=sc.INK, linewidth=0.8,
                                   zorder=3))

    def digital(y, changes, initial, *, label=None, h=1.6, x_until=None):
        """Two-level waveform; x_until starts it after an unknown band."""
        start = t0 if x_until is None else x_until
        if x_until is not None:
            unknown(y, x_until, h)
        level = initial
        pts = [(xe(start), y - h / 2 + h * level)]
        for t in sorted(changes):
            if start < t < t1:
                pts += [(xe(t), y - h / 2 + h * level), (xe(t), y - h / 2 + h * (1 - level))]
                level = 1 - level
        pts.append((xe(t1), y - h / 2 + h * level))
        ax.plot([p[0] for p in pts], [p[1] for p in pts], color=sc.INK, linewidth=1.0,
                solid_joinstyle="miter", zorder=3)
        if label:
            text(ax, label_x, y, label, ha="right")

    def markers(y, edges, up, numbered, label):
        text(ax, label_x, y, label, ha="right")
        for k, e in enumerate(edges):
            if not first <= e <= last:
                continue
            tip = (xe(e), y + (0.55 if up else -0.55))
            base = y - 0.55 if up else y + 0.55
            ax.add_patch(plt.Polygon([tip, (xe(e) - 0.45, base), (xe(e) + 0.45, base)],
                                     closed=True, facecolor=sc.INK, edgecolor=sc.INK,
                                     linewidth=0.5, zorder=4))
            if k < numbered:
                text(ax, xe(e), y - 1.3 if up else y + 1.3, str(k), color=sc.NOTE_INK)

    # Edge grid and the shared signals.
    grid_top, grid_bottom = 66.0, 6.6
    for e in range(first, last + 1):
        major = e % 5 == 0 or e == first
        ax.plot([xe(e), xe(e)], [grid_bottom, grid_top],
                color="#9a9a9a" if major else "#d4d4d4", linewidth=0.6 if major else 0.5,
                zorder=0, label=sc.GRID)
        if major:
            text(ax, xe(e), grid_top + 1.0, str(e).replace("-", "−"), color=sc.NOTE_INK)
    text(ax, label_x, grid_top + 1.0, "edge", ha="right", weight="bold")
    clock_changes = [e + d for e in range(first - 1, last + 1) for d in (0.0, 0.5)]
    digital(63.6, clock_changes, 1, label="clk", h=1.4)
    digital(60.6, [first + rise], 1, label="rst")
    digital(57.6, [first + rise], 0, label="in_valid")

    family = {"lut": "LUT core", "fold": "Folded CORDIC core", "pipe": "Pipelined CORDIC core"}
    group_top, group_h = 53.8, 16.4
    for g, cfg in enumerate(cores):
        top = group_top - g * group_h
        accepts = list(range(0, last + 1, cfg.ii))
        outputs = [a + cfg.latency for a in accepts]
        ready_name = "¬busy" if cfg.arch == "fold" else "constant 1"
        sc.label_background(text(
            ax, 0.8, top, f"{family[cfg.arch]} ({cfg.name}):  latency {cfg.latency}, "
            f"II {cfg.ii}, in_ready {ready_name}", size=sc.FS, ha="left", weight="bold"))
        y_ready, y_ii, y_in = top - 2.5, top - 4.6, top - 6.0
        y_out_valid, y_out = top - 9.6, top - 12.8
        reset_done = first + rise
        if cfg.arch == "fold":
            # busy rises after each accept and falls after the last micro-rotation.
            changes = []
            for a in accepts:
                changes += [a + rise, a + cfg.n_iter + rise]
            digital(y_ready, changes, 1, label="in_ready", x_until=reset_done)
        else:
            digital(y_ready, [], 1, label="in_ready")
        numbered = len(accepts) if cfg.arch == "fold" else 3
        markers(y_in, accepts, True, numbered, "input transfer")
        valid_changes = []
        for o in outputs:
            valid_changes += [o - 1 + rise, o + rise]
        # Back-to-back results keep out_valid high: drop the coinciding fall/rise pairs.
        valid_changes = [t for t in valid_changes if valid_changes.count(t) == 1]
        digital(y_out_valid, valid_changes, 0, label="out_valid", x_until=reset_done)
        markers(y_out, outputs, False, numbered, "output transfer")

        # Initiation interval: bracket from accept 0 to accept 1, label to its right.
        ax.plot([xe(0), xe(0), xe(cfg.ii), xe(cfg.ii)], [y_ii - 0.4, y_ii, y_ii, y_ii - 0.4],
                color=sc.INK, linewidth=0.9)
        ii_text = f"II {cfg.ii}" if cfg.arch != "fold" else f"II N+1 = {cfg.ii}"
        sc.label_background(text(ax, xe(cfg.ii) + 0.5, y_ii, ii_text, ha="left", weight="bold"))
        # Latency of transaction 0: from below its input marker to its output marker.
        ax.plot([xe(0), xe(0)], [y_in - 2.0, y_out], color=sc.INK, linewidth=0.7,
                linestyle=(0, (1.5, 1.5)))
        wire(ax, [(xe(0), y_out), (xe(cfg.latency) - 0.6, y_out)], lw=0.9)
        lat_text = (f"latency {cfg.latency}" if cfg.arch == "lut"
                    else f"latency N+4 = {cfg.latency}")
        sc.label_background(text(ax, (xe(0) + xe(cfg.latency)) / 2, y_out - 1.3, lat_text,
                                 weight="bold"))

    sc.notes(ax, 0.8, 4.6, [
        "A value at edge k is the value just before rising edge k.  Input transfer at edge k: "
        "in_valid ∧ in_ready ∧ ¬rst;",
        "output transfer: out_valid ∧ ¬rst.  Grey: unknown until the reset edge "
        "(busy and the valid flags have no initial value)."])
    return fig


# ==========================================================================
# Output
# ==========================================================================

FIGURES = {
    "park_datapath": draw_datapath,
    "lut_core": draw_lut_core,
    "cordic_folded_core": draw_folded_core,
    "cordic_pipe_core": draw_pipe_core,
    "timing_comparison": draw_timing,
}


def write_all(outdir: Path, png: bool = True) -> list[Path]:
    """Draw, check and save every figure; raise if one fails the layout check."""
    outdir.mkdir(parents=True, exist_ok=True)
    written = []
    for name, draw in FIGURES.items():
        fig = draw()
        problems = check_layout(fig)
        if problems:
            plt.close(fig)
            raise SystemExit(f"{name}: {len(problems)} layout problem(s)\n  "
                             + "\n  ".join(problems))
        svg_path = outdir / f"{name}.svg"
        fig.savefig(svg_path, format="svg", metadata=SVG_METADATA)
        written.append(svg_path)
        if png:
            png_path = outdir / f"{name}.png"
            fig.savefig(png_path, format="png", dpi=PNG_DPI, metadata=PNG_METADATA)
            written.append(png_path)
        plt.close(fig)
    return written


def check() -> int:
    """Regenerate the SVGs in a scratch directory and compare with the committed ones."""
    stale = []
    with tempfile.TemporaryDirectory() as tmp:
        for fresh in write_all(Path(tmp), png=False):
            committed = HERE / fresh.name
            if not committed.exists() or committed.read_bytes() != fresh.read_bytes():
                stale.append(committed.name)
    if stale:
        print("stale or missing figures: " + ", ".join(stale), file=sys.stderr)
        return 1
    print(f"all {len(FIGURES)} SVG figures are up to date and pass the layout check")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true",
                        help="do not write; exit 1 if a committed SVG differs from a fresh render")
    args = parser.parse_args(argv)
    if args.check:
        return check()
    for path in write_all(HERE):
        print(path.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
