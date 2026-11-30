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
parkfx.config, the same definitions the integer oracles and experiments use,
so a contract change shows up here on the next run.

Output is deterministic: a fixed SVG hash salt, text converted to paths and
no date or software metadata, so the SVGs are byte-identical from run to run.
"""
from __future__ import annotations

import argparse
import sys
import tempfile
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
from schematic import bus_width, dot, register, stage_line, text, wire  # noqa: E402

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


def q_format(bits: int, frac: int) -> str:
    """Signed fixed-point name, integer bits counting the sign: Q2.14 for (16, 14)."""
    return f"Q{bits - frac}.{frac}"


# ==========================================================================
# Figure 1: common vector datapath
# ==========================================================================

def draw_datapath():
    fig, ax = sc.sheet(93.0, 64.0)
    sc.title(ax, 1.0, 63.0, "park_datapath: common vector datapath of all three cores",
             "Four full-width products (D1), mode-selected add/subtract, one rounding and one "
             "saturation (D2).  Latency 2, II 1.")

    # Multipliers, top to bottom in the order the two sums consume them.
    mul_x, mul_r = 23.0, 1.8
    rows = {"xc": 41.0, "ys": 33.5, "yc": 26.0, "xs": 18.5}
    operands = {"xc": ("x", "cos"), "ys": ("y", "sin"), "yc": ("y", "cos"), "xs": ("x", "sin")}

    # Input rails: each operand enters at the top-left and runs down to its last tap.
    text(ax, 1.0, 56.0,
         "from the engine output register (L2, CORDIC coefficient register or P(N+1))",
         ha="left", size=sc.FS_SMALL, color=sc.NOTE_INK, style="italic")
    inputs = [("x", W, F, 53.0, 11.0), ("y", W, F, 50.0, 13.0),
              ("cos", CW, CF, 47.0, 15.0), ("sin", CW, CF, 44.0, 17.0)]
    rail_x = {name: rx for name, _, _, _, rx in inputs}
    tap_dy = 0.9
    tap_y = {}
    for key, cy in rows.items():
        a, b = operands[key]
        tap_y[(key, a)] = cy + tap_dy
        tap_y[(key, b)] = cy - tap_dy
    for name, bits, frac, y_in, rx in inputs:
        text(ax, 1.0, y_in, name, ha="left", weight="bold")
        text(ax, 4.0, y_in, q_format(bits, frac), ha="left", size=sc.FS_SMALL,
             color=sc.NOTE_INK)
        bus_width(ax, 9.0, y_in, bits)
        lowest = min(y for (_, op), y in tap_y.items() if op == name)
        wire(ax, [(7.6, y_in), (rx, y_in), (rx, lowest)], arrow=False)
    tap_end = mul_x - (mul_r ** 2 - tap_dy ** 2) ** 0.5
    for (_, op), y in tap_y.items():
        dot(ax, rail_x[op], y)
        wire(ax, [(rail_x[op], y), (tap_end, y)])

    d1_x, reg_w, reg_h = 29.5, 6.0, 3.4
    for key, cy in rows.items():
        sc.op_circle(ax, mul_x, cy, mul_r, "\u00d7")
        wire(ax, [(mul_x + mul_r, cy), (d1_x, cy)])
        bus_width(ax, 26.8, cy, PW)
        text(ax, 26.8, cy - 1.4, q_format(PW, PF), size=sc.FS_SMALL, color=sc.NOTE_INK)
        register(ax, d1_x, cy - reg_h / 2, reg_w, reg_h, f"p_{key}")

    # mode and valid travel beside the products.
    y_mode, y_valid = 12.0, 8.0
    text(ax, 1.0, y_mode, "mode", ha="left", weight="bold")
    text(ax, 1.0, y_valid, "valid", ha="left", weight="bold")
    wire(ax, [(7.6, y_mode), (d1_x, y_mode)])
    wire(ax, [(7.6, y_valid), (d1_x, y_valid)])
    mode_d1 = register(ax, d1_x, y_mode - 1.3, reg_w, 2.6, "mode_d1", size=sc.FS_SMALL)
    valid_d1 = register(ax, d1_x, y_valid - 1.3, reg_w, 2.6, "valid_d1", reset=True,
                        size=sc.FS_SMALL)

    # Add/subtract, one per output; the sign of the second operand follows mode_d1.
    add_x, add_w = 41.0, 6.5
    sums = {"u": ("xc", "ys", "\u00b1", "su"), "v": ("yc", "xs", "\u2213", "sv")}
    add_boxes = {}
    for out, (k1, k2, sign2, sum_name) in sums.items():
        y1, y2 = rows[k1], rows[k2]
        box = sc.block(ax, add_x, y2 - 2.0, add_w, y1 - y2 + 4.0, rounded=False)
        add_boxes[out] = box
        wire(ax, [(d1_x + reg_w, y1), (add_x, y1)])
        wire(ax, [(d1_x + reg_w, y2), (add_x, y2)])
        text(ax, add_x + 1.0, y1, "+", size=10)
        text(ax, add_x + 1.0, y2, sign2, size=10)
        text(ax, box.cx + 0.8, box.cy, "add /\nsub", size=sc.FS_SMALL)
        text(ax, box.r + 0.4, box.cy + 1.3, sum_name, size=sc.FS_SMALL, ha="left",
             style="italic")

    # mode_d1 picks the sign of the second operand in both adders.
    ctrl_x, branch_x = add_x + add_w / 2, 38.5
    wire(ax, [mode_d1.right(), (ctrl_x, y_mode), (ctrl_x, add_boxes["v"].b)])
    dot(ax, branch_x, y_mode)
    branch_y = (add_boxes["u"].b + add_boxes["v"].t) / 2
    wire(ax, [(branch_x, y_mode), (branch_x, branch_y), (ctrl_x, branch_y),
              (ctrl_x, add_boxes["u"].b)])

    # Round once, saturate, register.
    rnd_x, rnd_w = 54.0, 9.0
    sat_x, sat_w = 67.0, 7.5
    d2_x, out_end = 79.0, 92.0
    rounded_bits = SW + 1 - CF
    for out, box in add_boxes.items():
        cy = box.cy
        wire(ax, [box.right(), (rnd_x, cy)])
        bus_width(ax, 51.2, cy, SW)
        text(ax, 51.2, cy - 1.4, q_format(SW, PF), size=sc.FS_SMALL, color=sc.NOTE_INK)
        sc.block(ax, rnd_x, cy - 2.6, rnd_w, 5.2, f"round half\naway from 0\ndrop {CF} b",
                 size=sc.FS_SMALL)
        wire(ax, [(rnd_x + rnd_w, cy), (sat_x, cy)])
        bus_width(ax, 65.0, cy, rounded_bits)
        text(ax, 65.0, cy - 1.4, q_format(rounded_bits, F), size=sc.FS_SMALL,
             color=sc.NOTE_INK)
        sc.block(ax, sat_x, cy - 2.6, sat_w, 5.2, f"saturate\nto {W} b", size=sc.FS_SMALL)
        wire(ax, [(sat_x + sat_w, cy), (d2_x, cy)])
        bus_width(ax, 76.8, cy, W)
        register(ax, d2_x, cy - reg_h / 2, reg_w, reg_h, out)
        wire(ax, [(d2_x + reg_w, cy), (out_end, cy)])
        bus_width(ax, 88.5, cy, W)
        text(ax, 88.5, cy - 1.4, q_format(W, F), size=sc.FS_SMALL, color=sc.NOTE_INK)

    out_valid = register(ax, d2_x, y_valid - 1.3, reg_w, 2.6, "out_valid", reset=True,
                         size=sc.FS_SMALL)
    wire(ax, [valid_d1.right(), out_valid.left()])
    wire(ax, [out_valid.right(), (out_end, y_valid)])

    stage_line(ax, d1_x + reg_w / 2, 5.5, 45.5, "D1", "edge E+T")
    stage_line(ax, d2_x + reg_w / 2, 5.5, 45.5, "D2", "edge E+T+1")

    text(ax, 50.0, 13.0,
         "mode 0 (forward):  su = p_xc + p_ys    sv = p_yc \u2212 p_xs\n"
         "mode 1 (inverse):  su = p_xc \u2212 p_ys    sv = p_xs + p_yc",
         size=sc.FS_SMALL, ha="left", va="center")
    sc.legend(ax, 1.0, 3.6, items=("reg", "reset", "comb", "stage"))
    text(ax, 1.0, 0.4,
         "E = input transfer edge of the core, T = engine register stages (LUT 2, CORDIC N+2); "
         "out_valid is sampled high (output transfer) at edge E+T+2.",
         size=sc.FS_SMALL, ha="left", va="bottom", color=sc.NOTE_INK)
    return fig


# ==========================================================================
# Figure 2: LUT core
# ==========================================================================

def input_pins(ax, pins, *, label_x=6.4, tick_x=8.4):
    """Input names right-aligned at label_x; buses get a width mark at tick_x."""
    for name, yy, bits in pins:
        text(ax, label_x, yy, name, ha="right", weight="bold")
        if bits:
            bus_width(ax, tick_x, yy, bits)


def draw_lut_core():
    m = LUT_CFG.lut_bits
    grid_bits, addr_bits, rom_words = m + 2, m + 1, (1 << m) + 1
    rom_bits = CF + 1
    fig, ax = sc.sheet(100.0, 66.0)
    sc.title(ax, 1.0, 65.0, f"LUT core (ARCH 0), drawn for {LUT_CFG.name}: M = LUT_BITS = {m}",
             f"Quarter-wave sine ROM, two copies read in the same cycle; engine stages L1, L2 "
             f"+ datapath D1, D2.  Latency {LUT_CFG.latency}, II {LUT_CFG.ii}.")

    y_a, y_b, y_q = 46.0, 38.5, 31.0
    y_mode, y_x, y_y, y_valid = 24.0, 20.5, 17.0, 13.0
    stage_top = 51.5
    reg_w, reg_h = 5.5, 3.2
    wire_x0 = 6.8

    input_pins(ax, (("theta", y_a, A_BITS), ("mode", y_mode, None), ("x", y_x, W),
                    ("y", y_y, W), ("in_valid", y_valid, None)))
    text(ax, 6.4, 8.6, "in_ready", ha="right", weight="bold")
    wire(ax, [(9.4, 8.6), (wire_x0, 8.6)])
    text(ax, 9.9, 8.6, "1  (constant: always ready)", ha="left", size=sc.FS_SMALL,
         color=sc.NOTE_INK)

    # Phase grid and the bus split into quadrant and index.
    grid = sc.block(ax, 10.5, y_a - 3.0, 8.5, 6.0,
                    f"phase grid\n\u03b8[15 : {A_BITS - 2 - m}]", size=sc.FS_SMALL)
    wire(ax, [(wire_x0, y_a), grid.left()])
    split_x = 22.0
    ax.add_patch(plt.Rectangle((split_x - 0.3, y_q - 1.0), 0.6, y_a - y_q + 2.0,
                               facecolor=sc.INK, edgecolor=sc.INK, zorder=3))
    wire(ax, [grid.right(), (split_x - 0.3, y_a)])
    bus_width(ax, 20.5, y_a, grid_bits)
    text(ax, split_x + 0.8, y_a + 1.3, "i", size=sc.FS_SMALL, ha="left", style="italic")
    text(ax, split_x + 0.8, y_q + 1.3, "q", size=sc.FS_SMALL, ha="left", style="italic")
    text(ax, split_x - 0.8, y_q - 2.4, f"g = {{q, i}}: q = g[{m + 1}:{m}], i = g[{m - 1}:0]",
         size=sc.FS_SMALL, ha="left", color=sc.NOTE_INK)

    # Two ROM copies, one address each.
    rom_x, rom_w = 32.0, 9.0
    branch_x = 25.0
    rom_label = f"sin ROM\n{rom_words} \u00d7 {rom_bits} b"
    rom_a = sc.block(ax, rom_x, y_a - 3.0, rom_w, 6.0, rom_label, size=sc.FS_SMALL)
    text(ax, rom_a.cx, rom_a.t + 0.9, "u_rom_a:  a = SIN_ROM[i]", size=sc.FS_SMALL,
         style="italic")
    wire(ax, [(split_x + 0.3, y_a), rom_a.left()])
    dot(ax, branch_x, y_a)
    bus_width(ax, 29.6, y_a, addr_bits)
    text(ax, 29.6, y_a - 1.4, "{0, i}", size=sc.FS_SMALL, color=sc.NOTE_INK)
    sub = sc.block(ax, branch_x + 0.4, y_b - 2.0, 4.0, 4.0, f"2$^{{{m}}}$\u2212i",
                   size=sc.FS_SMALL)
    wire(ax, [(branch_x, y_a), (branch_x, y_b + 2.8), (sub.cx, y_b + 2.8), (sub.cx, sub.t)])
    rom_b = sc.block(ax, rom_x, y_b - 3.0, rom_w, 6.0, rom_label, size=sc.FS_SMALL)
    text(ax, rom_b.cx, rom_b.b - 0.9, f"u_rom_b:  b = SIN_ROM[2$^{{{m}}}$\u2212i]",
         size=sc.FS_SMALL, style="italic")
    wire(ax, [sub.right(), rom_b.left()])
    bus_width(ax, 30.6, y_b, addr_bits)

    # Stage L1: ROM words, quadrant, and the operands carried alongside.
    l1_x = 45.0
    reg_a = register(ax, l1_x, y_a - reg_h / 2, reg_w, reg_h, "a")
    reg_b = register(ax, l1_x, y_b - reg_h / 2, reg_w, reg_h, "b")
    reg_q = register(ax, l1_x, y_q - reg_h / 2, reg_w, reg_h, "q", align=True)
    wire(ax, [rom_a.right(), reg_a.left()])
    wire(ax, [rom_b.right(), reg_b.left()])
    bus_width(ax, 43.1, y_a, rom_bits)
    bus_width(ax, 43.1, y_b, rom_bits)
    wire(ax, [(split_x + 0.3, y_q), reg_q.left()])
    bus_width(ax, 27.0, y_q, 2)
    side_rows = (("mode", y_mode, False), ("x", y_x, False), ("y", y_y, False),
                 ("valid", y_valid, True))
    l1_side = {}
    for name, yy, rst in side_rows:
        l1_side[name] = register(ax, l1_x, yy - 1.4, reg_w, 2.8, name, align=not rst,
                                 reset=rst, size=sc.FS_SMALL)
        wire(ax, [(wire_x0, yy), (l1_x, yy)])

    # Quadrant reconstruction: zero-extend, negate, select by q.
    rec = sc.block(ax, 54.0, y_b - 3.5, 11.0, y_a - y_b + 7.0,
                   f"zero-extend\nto {CW} b,\nnegate,\nselect by q", size=sc.FS_SMALL)
    wire(ax, [reg_a.right(), (rec.l, y_a)])
    wire(ax, [reg_b.right(), (rec.l, y_b)])
    wire(ax, [reg_q.right(), (rec.cx, y_q), (rec.cx, rec.b)])

    # Stage L2: signed coefficients and the aligned operands.
    l2_x = 69.5
    reg_c = register(ax, l2_x, y_a - reg_h / 2, reg_w, reg_h, "cos")
    reg_s = register(ax, l2_x, y_b - reg_h / 2, reg_w, reg_h, "sin")
    wire(ax, [(rec.r, y_a), reg_c.left()])
    wire(ax, [(rec.r, y_b), reg_s.left()])
    bus_width(ax, 67.5, y_a, CW)
    bus_width(ax, 67.5, y_b, CW)
    for name, yy, rst in side_rows:
        register(ax, l2_x, yy - 1.4, reg_w, 2.8, name, align=not rst, reset=rst,
                 size=sc.FS_SMALL)
        wire(ax, [l1_side[name].right(), (l2_x, yy)])

    # Quadrant table above the reconstruction block.
    table_x, table_y = rec.l + 1.4, 58.0
    text(ax, rec.cx, table_y + 2.2,
         f"\u03c6 = i \u00b7 90\u00b0 / 2$^{{{m}}}$:  a = sin \u03c6,  b = cos \u03c6",
         size=sc.FS_SMALL, color=sc.NOTE_INK)
    for col, head in enumerate(("q", "cos", "sin")):
        text(ax, table_x + 3.6 * col, table_y, head, size=sc.FS_SMALL, weight="bold")
    for row, cells in enumerate((("+b", "+a"), ("\u2212a", "+b"), ("\u2212b", "\u2212a"),
                                 ("+a", "\u2212b"))):
        yy = table_y - 1.4 * (row + 1)
        for col, cell in enumerate((str(row),) + cells):
            text(ax, table_x + 3.6 * col, yy, cell, size=sc.FS_SMALL)

    rows_in = {"cos": y_a, "sin": y_b, "mode": y_mode, "x": y_x, "y": y_y, "valid": y_valid}
    dp = sc.datapath_block(ax, 77.0, y_valid - 2.5, y_a + 3.0, rows_in,
                           {"u": (y_a - 2.0, W), "v": (y_b, W), "out_valid": (y_valid, None)},
                           stage_top=stage_top, d1_edge="edge E+2", d2_edge="edge E+3",
                           label_y=y_q - 3.0, out_len=5.5)
    for yy in rows_in.values():
        wire(ax, [(l2_x + reg_w, yy), (dp.l, yy)], arrow=False)

    stage_line(ax, l1_x + reg_w / 2, 10.0, stage_top, "L1", "edge E")
    stage_line(ax, l2_x + reg_w / 2, 10.0, stage_top, "L2", "edge E+1")
    sc.legend(ax, 1.0, 4.4)
    text(ax, 1.0, 0.6,
         f"Input transfer at edge E loads L1; out_valid is sampled high at edge "
         f"E+{LUT_CFG.latency} (latency {LUT_CFG.latency}).  M = {m}: grid {grid_bits} b, "
         f"index {m} b, "
         f"addresses {addr_bits} b, {rom_words} \u00d7 {rom_bits} b per ROM copy.",
         size=sc.FS_SMALL, ha="left", va="bottom", color=sc.NOTE_INK)
    return fig


# ==========================================================================
# Figure 3: folded CORDIC core
# ==========================================================================

def cnt_bits(n_iter: int) -> int:
    """Width of the folded engine's iteration counter (CNT_W in the RTL)."""
    return max(1, (n_iter - 1).bit_length())


def net_label(ax, x, y, name, *, ha="left"):
    """Named connection: the signal is driven elsewhere in the figure."""
    text(ax, x, y, name, size=sc.FS_SMALL, ha=ha, style="italic")


def schedule_strip(ax, x, y, col_w, label_w, header, rows, *, row_h=2.4, shade_cols=()):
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
    text(ax, x + 0.6, top, "edge", size=sc.FS_SMALL, ha="left", weight="bold")
    for c, h in enumerate(header):
        text(ax, x + label_w + (c + 0.5) * col_w, top, h, size=sc.FS_SMALL, weight="bold")
    for r, (name, cells) in enumerate(rows, start=1):
        yy = top - r * row_h
        text(ax, x + 0.6, yy, name, size=sc.FS_SMALL, ha="left")
        for c, cell in enumerate(cells):
            text(ax, x + label_w + (c + 0.5) * col_w, yy, cell, size=sc.FS_SMALL)


def draw_folded_core():
    n = FOLD_CFG.n_iter
    cw = cnt_bits(n)
    fig, ax = sc.sheet(97.0, 104.0)
    sc.title(ax, 1.0, 103.0,
             f"Folded CORDIC core (ARCH 1), drawn for {FOLD_CFG.name}: N = N_ITER = {n}",
             f"One micro-rotation stage reused N times per angle (folding).  "
             f"Latency N+4 = {FOLD_CFG.latency}, II N+1 = {FOLD_CFG.ii}.")

    # ---------------- upper band: pre-rotation, load mux, rot register, shared stage
    y_main, y_init, y_fb = 85.0, 81.5, 88.5
    rot_x, rot_w, field_h = 30.5, 6.5, 3.4
    pre = sc.block(ax, 9.5, 76.0, 12.5, 11.0,
                   "pre-rotation\nq = \u03b8[15:14]\nz0 = {00, \u03b8[13:0], 0$^8$}\n"
                   "x0 = X0[N],  y0 = 0", size=sc.FS_SMALL)
    input_pins(ax, (("theta", y_init, A_BITS),))
    wire(ax, [(6.8, y_init), pre.left((y_init - pre.b) / pre.h)])
    mux_box = sc.mux(ax, 24.6, 78.0, 3.2, 14.0)
    text(ax, 25.3, y_fb, "0", size=sc.FS_SMALL)
    text(ax, 25.3, y_init, "1", size=sc.FS_SMALL)
    wire(ax, [(pre.r, y_init), (mux_box.l, y_init)])
    bus_width(ax, 23.3, y_init, 3 * XW, side=-1)
    sel_x = mux_box.cx
    wire(ax, [(sel_x, 76.4), (sel_x, mux_box.b + 0.75)])
    net_label(ax, sel_x, 75.4, "accept", ha="center")

    rot, _ = sc.stacked_register(ax, rot_x, y_main - 1.5 * field_h, rot_w,
                                    (("x", XW), ("y", XW), ("z", ZW)), field_h=field_h)
    wire(ax, [mux_box.right(), (rot_x, y_main)])
    text(ax, rot.cx, rot.t + 1.0, "rot", size=sc.FS, weight="bold", va="bottom")
    text(ax, rot.cx, rot.b - 0.8, "en: accept \u2228 busy", size=sc.FS_SMALL, va="top",
         style="italic")
    text(ax, rot.cx, rot.b - 2.6, "edges E \u2026 E+N", size=sc.FS_SMALL, va="top",
         color=sc.NOTE_INK)

    # Shared micro-rotation: the only rotation hardware in the engine.
    region = (40.0, 66.0, 33.0, 28.0)
    ax.add_patch(plt.Rectangle(region[:2], region[2], region[3], facecolor=sc.SHARED_FILL,
                               edgecolor=sc.NOTE_INK, linewidth=0.8, linestyle=(0, (2, 1.5)),
                               zorder=0))
    text(ax, region[0] + 0.8, region[1] + region[3] - 0.9,
         "shared micro-rotation stage", size=sc.FS_SMALL, ha="left", va="top", weight="bold")
    text(ax, region[0] + 0.8, region[1] + region[3] - 2.7,
         "one instance, applied for i = cnt = 0, 1, \u2026, N\u22121", size=sc.FS_SMALL,
         ha="left", va="top")
    addsub = sc.block(ax, 59.5, 68.0, 12.5, 21.0,
                      "add / sub \u00d7 3\n24 b each\n\nd = sign(z)\n\n"
                      "x' = x \u2212 d\u00b7(y>>>i)\ny' = y + d\u00b7(x>>>i)\n"
                      "z' = z \u2212 d\u00b7ATAN[i]",
                      size=sc.FS_SMALL)
    shifter = sc.block(ax, 47.0, 75.5, 9.0, 5.0, "x >>> cnt\ny >>> cnt", size=sc.FS_SMALL)
    atan = sc.block(ax, 47.0, 68.5, 9.0, 5.0, f"ATAN[cnt]\ni < N, {ZW} b each",
                    size=sc.FS_SMALL)
    wire(ax, [rot.right(0.5), (addsub.l, y_main)])
    bus_width(ax, 57.6, y_main, 3 * XW)
    dot(ax, 43.0, y_main)
    wire(ax, [(43.0, y_main), (43.0, shifter.cy), shifter.left()])
    bus_width(ax, 45.2, shifter.cy, 2 * XW)
    wire(ax, [shifter.right(), (addsub.l, shifter.cy)])
    bus_width(ax, 58.0, shifter.cy, 2 * XW)
    wire(ax, [atan.right(), (addsub.l, atan.cy)])
    bus_width(ax, 58.0, atan.cy, ZW)
    text(ax, shifter.cx, shifter.t + 0.9, "variable shift", size=sc.FS_SMALL,
         color=sc.NOTE_INK)

    # Feedback: the step result goes back into the same registers.
    loop_top = 97.0
    loop = [addsub.right(0.5), (75.5, addsub.cy), (75.5, loop_top), (23.0, loop_top),
            (23.0, y_fb), (mux_box.l, y_fb)]
    wire(ax, loop, lw=2.0)
    bus_width(ax, 73.9, addsub.cy, 3 * XW, side=-1)
    text(ax, 48.75, loop_top + 0.8,
         "feedback: x', y', z' written back into rot on each of the N edges E+1 \u2026 E+N",
         size=sc.FS_SMALL, va="bottom", weight="bold")

    # ---------------- middle band: accept and the iteration controller
    acc = sc.block(ax, 17.0, 57.0, 17.0, 6.0,
                   "accept = in_valid\n\u2227 in_ready \u2227 \u00acrst", size=sc.FS_SMALL)
    input_pins(ax, (("in_valid", 61.5, None),))
    wire(ax, [(6.8, 61.5), (acc.l, 61.5)])
    text(ax, 6.4, 54.5, "in_ready", ha="right", weight="bold")
    wire(ax, [(16.0, 54.5), (6.8, 54.5)])
    net_label(ax, 16.4, 54.5, "= \u00acbusy  (does not depend on in_valid)")

    ctrl = sc.block(ax, 40.0, 50.5, 33.0, 13.5, rounded=False)
    text(ax, ctrl.r - 0.6, ctrl.t - 0.4, "iteration control", size=sc.FS_SMALL, ha="right",
         va="top", weight="bold")
    creg_x, creg_w, creg_h = 42.0, 6.0, 2.6
    cnt_reg = register(ax, creg_x, 57.6, creg_w, creg_h, f"cnt {cw} b", reset=True,
                       size=sc.FS_SMALL)
    register(ax, creg_x, 54.3, creg_w, creg_h, "busy", reset=True, size=sc.FS_SMALL)
    register(ax, creg_x, 51.0, creg_w, creg_h, "done", reset=True, size=sc.FS_SMALL)
    rules = ("cnt \u2190 0 on accept, else cnt + 1 while busy",
             "busy \u2190 1 on accept, 0 at the edge of step N\u22121",
             "done \u2190 busy \u2227 (cnt = N\u22121): rot holds the result")
    for k, rule in enumerate(rules):
        text(ax, 49.0, cnt_reg.cy - 3.3 * k, rule, size=sc.FS_SMALL, ha="left")
    wire(ax, [acc.right(), (ctrl.l, acc.cy)])
    # cnt selects the shift amount and the arctangent of the shared stage.
    cnt_x = 45.0
    wire(ax, [(cnt_x, cnt_reg.t), (cnt_x, 74.2), (shifter.cx, 74.2), (shifter.cx, shifter.b)])
    dot(ax, cnt_x, 67.2)
    wire(ax, [(cnt_x, 67.2), (atan.cx, 67.2), (atan.cx, atan.b)])
    bus_width(ax, cnt_x, 65.0, cw, vertical=True, side=-1)

    # ---------------- lower band: held operands, post-rotation, coefficient register
    y_cos, y_sin = 42.5, 38.0
    y_q, y_mode, y_x, y_y, y_valid = 33.5, 29.5, 26.0, 22.5, 19.0
    held_x, reg_w = 30.0, 6.5
    input_pins(ax, (("mode", y_mode, None), ("x", y_x, W), ("y", y_y, W)))
    held = {}
    for name, yy in (("q", y_q), ("mode", y_mode), ("x", y_x), ("y", y_y)):
        held[name] = register(ax, held_x, yy - 1.4, reg_w, 2.8, name, align=True,
                              size=sc.FS_SMALL)
    for name in ("mode", "x", "y"):
        wire(ax, [(6.8, held[name].cy), held[name].left()])
    q_drop_x = pre.l + 2.5
    wire(ax, [(q_drop_x, pre.b), (q_drop_x, y_q), held["q"].left()])
    bus_width(ax, q_drop_x, 50.0, 2, vertical=True)
    text(ax, held_x + reg_w / 2, y_y - 2.4, "held copy", size=sc.FS_SMALL, va="top",
         weight="bold")
    text(ax, held_x + reg_w / 2, y_y - 4.0, "en: accept", size=sc.FS_SMALL, va="top",
         style="italic")
    text(ax, held_x + reg_w / 2, y_y - 5.8, "edge E", size=sc.FS_SMALL, va="top",
         color=sc.NOTE_INK)

    post = sc.block(ax, 46.0, 36.0, 12.0, 9.5,
                    f"post-rotation\nrha(\u00b7, {XF - CF}) \u2192 {q_format(CW, CF)}\n"
                    "rotate by q \u00b7 90\u00b0", size=sc.FS_SMALL)
    wire(ax, [(39.0, y_main), (39.0, 44.0), (post.l, 44.0)])
    dot(ax, 39.0, y_main)
    bus_width(ax, 41.5, 44.0, 2 * XW)
    text(ax, 41.5, 45.6, "x, y", size=sc.FS_SMALL, color=sc.NOTE_INK, va="bottom")
    wire(ax, [held["q"].right(), (post.cx, y_q), (post.cx, post.b)])

    coef_x = 62.0
    reg_cos = register(ax, coef_x, y_cos - 1.6, reg_w, 3.2, "cos")
    reg_sin = register(ax, coef_x, y_sin - 1.6, reg_w, 3.2, "sin")
    wire(ax, [(post.r, y_cos), reg_cos.left()])
    wire(ax, [(post.r, y_sin), reg_sin.left()])
    bus_width(ax, 60.2, y_cos, CW)
    bus_width(ax, 60.2, y_sin, CW)
    for name, yy in (("mode", y_mode), ("x", y_x), ("y", y_y)):
        register(ax, coef_x, yy - 1.4, reg_w, 2.8, name, align=True, size=sc.FS_SMALL)
        wire(ax, [held[name].right(), (coef_x, yy)])
    register(ax, coef_x, y_valid - 1.4, reg_w, 2.8, "valid", reset=True, size=sc.FS_SMALL)
    wire(ax, [(coef_x - 3.0, y_valid), (coef_x, y_valid)])
    net_label(ax, coef_x - 3.3, y_valid, "done", ha="right")
    text(ax, coef_x + reg_w / 2, y_valid - 2.0, "loads every edge;\nvalid only when done",
         size=sc.FS_SMALL, va="top", color=sc.NOTE_INK)

    stage_top = 47.5
    stage_line(ax, coef_x + reg_w / 2, y_valid - 1.4, stage_top, "coefficient register",
               "edge E+N+1")
    rows_in = {"cos": y_cos, "sin": y_sin, "mode": y_mode, "x": y_x, "y": y_y, "valid": y_valid}
    dp = sc.datapath_block(ax, 74.5, 16.5, 45.0, rows_in,
                           {"u": (y_cos - 1.0, W), "v": (y_sin - 1.0, W),
                            "out_valid": (y_valid, None)},
                           stage_top=stage_top, d1_edge="edge E+N+2", d2_edge="edge E+N+3",
                           label_y=y_q, out_len=5.5)
    for yy in rows_in.values():
        wire(ax, [(coef_x + reg_w, yy), (dp.l, yy)], arrow=False)

    # ---------------- schedule of one transaction
    header = ("E", "E+1", "E+2", "\u2026", "E+N", "E+N+1", "E+N+2", "E+N+3", "E+N+4")
    rows_s = (
        ("rot loads", ("x0, y0, z0", "step 0", "step 1", "\u2026", "step N\u22121",
                       "next x0, y0, z0", "", "", "")),
        ("in_ready", ("1", "0", "0", "\u2026", "0", "1", "0", "0", "0")),
        ("result in", ("", "", "", "", "rot", "coef. register", "D1", "D2", "output transfer")),
    )
    text(ax, 1.0, 13.3, "Schedule with a request offered on every cycle:", size=sc.FS_SMALL,
         ha="left", va="bottom", weight="bold")
    schedule_strip(ax, 1.0, 3.6, 9.6, 9.0, header, rows_s, row_h=2.2, shade_cols=(1, 2, 3, 4))
    sc.legend(ax, 1.0, 1.2, items=("reg", "align", "reset", "comb", "shared"))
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


def draw_pipe_core():
    n = PIPE_CFG.n_iter
    fig, ax = sc.sheet(101.0, 66.0)
    sc.title(ax, 1.0, 65.0,
             f"Pipelined CORDIC core (ARCH 2), drawn for {PIPE_CFG.name}: N = N_ITER = {n}",
             f"The micro-rotation unrolled into N copies with a register after each (unfolding).  "
             f"Latency N+4 = {PIPE_CFG.latency}, II {PIPE_CFG.ii}.")

    y_rot, y_tag, y_valid = 46.0, 30.0, 20.5
    stage_top = 57.0
    reg_w, step_w, field_h, tag_h = 4.4, 6.0, 3.0, 2.8
    tag_fields = (("q", 2), ("mode", 1), ("x", W), ("y", W))
    tag_rows = {name: y_tag + (len(tag_fields) / 2 - k - 0.5) * tag_h
                for k, (name, _) in enumerate(tag_fields)}

    # Column plan, left to right.  The ellipsis stands for P3 .. P(N-1) and
    # micro-rotations 2 .. N-2, which repeat the P2 / step pattern.
    pre_x, p0_x, s0_x, p1_x, s1_x, p2_x = 9.4, 15.4, 21.6, 29.4, 35.6, 43.4
    dots_x = 50.0
    sl_x, pn_x, post_x, pn1_x, dp_x = 52.2, 60.0, 66.2, 74.0, 80.4

    def rot_register(x, fields):
        return sc.stacked_register(ax, x, y_rot - len(fields) * field_h / 2, reg_w, fields,
                                   field_h=field_h)

    def tag_register(x, fields=tag_fields):
        return sc.stacked_register(ax, x, y_tag - len(fields) * tag_h / 2, reg_w, fields,
                                   field_h=tag_h, align=True)

    def vld_register(x, name="vld"):
        return register(ax, x, y_valid - 1.3, reg_w, 2.6, name, reset=True, size=sc.FS_SMALL)

    def step_block(x, k, atan):
        return sc.block(ax, x, y_rot - 4.5, step_w, 9.0, f"step {k}\n>>> {k}\n{atan}",
                        size=sc.FS_SMALL)

    def hop(x0, x1, yy, bits=None):
        """Stage-to-stage connection; field widths are printed in the registers,
        so only the multi-field tag buses get a width mark."""
        wire(ax, [(x0, yy), (x1, yy)])
        if bits:
            bus_width(ax, (x0 + x1) / 2 - 0.3, yy, bits)

    # Inputs and pre-rotation.
    input_pins(ax, (("theta", y_rot, A_BITS), ("mode", tag_rows["mode"], None),
                    ("x", tag_rows["x"], W), ("y", tag_rows["y"], W),
                    ("in_valid", y_valid, None)))
    text(ax, 6.4, 16.8, "in_ready", ha="right", weight="bold")
    wire(ax, [(9.4, 16.8), (6.8, 16.8)])
    text(ax, 9.9, 16.8, "1  (constant)", ha="left", size=sc.FS_SMALL, color=sc.NOTE_INK)
    pre = sc.block(ax, pre_x, y_rot - 4.0, 4.6, 8.0, "pre\nq, z0", size=sc.FS_SMALL)
    wire(ax, [(6.8, y_rot), pre.left()])

    # P0: residual angle only (the start vector X0[N], 0 is a constant), the tag and vld.
    p0, _ = rot_register(p0_x, (("z", ZW),))
    hop(pre.r, p0_x, y_rot)
    tag_register(p0_x)
    vld_register(p0_x)
    wire(ax, [(pre.cx, pre.b), (pre.cx, tag_rows["q"]), (p0_x, tag_rows["q"])])
    for name in ("mode", "x", "y"):
        wire(ax, [(6.8, tag_rows[name]), (p0_x, tag_rows[name])])
    wire(ax, [(6.8, y_valid), (p0_x, y_valid)])

    # Micro-rotations 0, 1, ..., N-1: fixed shift and constant arctangent in each copy.
    xyz = (("x", XW), ("y", XW), ("z", ZW))
    st0 = step_block(s0_x, "0", "ATAN[0]")
    hop(p0.r, st0.l, y_rot)
    text(ax, st0.cx, st0.t + 2.6, "x0 = X0[N]\ny0 = 0", size=sc.FS_SMALL, color=sc.NOTE_INK)
    wire(ax, [(st0.cx, st0.t + 1.3), (st0.cx, st0.t)])
    p1, _ = rot_register(p1_x, xyz)
    hop(st0.r, p1_x, y_rot)
    st1 = step_block(s1_x, "1", "ATAN[1]")
    hop(p1.r, st1.l, y_rot)
    rot_register(p2_x, xyz)
    hop(st1.r, p2_x, y_rot)
    stl = step_block(sl_x, "N\u22121", "ATAN[N\u22121]")
    pn, _ = rot_register(pn_x, (("x", XW), ("y", XW)))
    hop(stl.r, pn_x, y_rot)

    for x in (p1_x, p2_x, pn_x):
        tag_register(x)
        vld_register(x)
    hop(p0_x + reg_w, p1_x, y_tag, TAG_BITS)
    hop(p1_x + reg_w, p2_x, y_tag)
    hop(p0_x + reg_w, p1_x, y_valid)
    hop(p1_x + reg_w, p2_x, y_valid)
    for yy, x_in in ((y_rot, stl.l), (y_tag, pn_x), (y_valid, pn_x)):
        wire(ax, [(p2_x + reg_w, yy), (dots_x - 1.2, yy)], arrow=False)
        text(ax, dots_x, yy, "\u22ef", size=12)
        wire(ax, [(dots_x + 1.2, yy), (x_in, yy)])
    text(ax, dots_x, y_rot + 6.3, "P3 \u2026 P(N\u22121)", size=sc.FS_SMALL,
         color=sc.NOTE_INK)

    # Post-rotation; P(N+1) holds the coefficients and the tag without q.
    post = sc.block(ax, post_x, y_rot - 4.5, 6.0, 9.0,
                    f"post\nrha(\u00b7, {XF - CF})\nq \u00b7 90\u00b0", size=sc.FS_SMALL)
    hop(pn.r, post.l, y_rot)
    wire(ax, [(pn_x + reg_w, tag_rows["q"]), (post.cx, tag_rows["q"]), (post.cx, post.b)])
    _, coef_rows = rot_register(pn1_x, (("cos", CW), ("sin", CW)))
    hop(post.r, pn1_x, y_rot)
    _, out_rows = tag_register(pn1_x, (("mode", 1), ("x", W), ("y", W)))
    hop(pn_x + reg_w, pn1_x, y_tag, TAG_BITS - 2)
    vld_register(pn1_x, "valid")
    hop(pn_x + reg_w, pn1_x, y_valid)

    for x, name, edge in ((p0_x, "P0", "edge E"), (p1_x, "P1", "edge E+1"),
                          (p2_x, "P2", "edge E+2"), (pn_x, "PN", "edge E+N"),
                          (pn1_x, "P(N+1)", "edge E+N+1")):
        stage_line(ax, x + reg_w / 2, 17.8, stage_top, name, edge)

    rows_in = {"cos": coef_rows["cos"], "sin": coef_rows["sin"], "mode": out_rows["mode"],
               "x": out_rows["x"], "y": out_rows["y"], "valid": y_valid}
    dp = sc.datapath_block(ax, dp_x, y_valid - 2.5, y_rot + 5.0, rows_in,
                           {"u": (coef_rows["cos"], W), "v": (coef_rows["sin"] - 1.0, W),
                            "out_valid": (y_valid, None)},
                           stage_top=stage_top, d1_edge="edge E+N+2", d2_edge="edge E+N+3",
                           label_y=38.0, out_len=4.4)
    for yy in rows_in.values():
        wire(ax, [(pn1_x + reg_w, yy), (dp.l, yy)], arrow=False)

    # Alignment cost: the bracket spans every stage that carries the full tag.
    bits = pipe_register_bits(n)
    br_y, br_l, br_r = 15.2, p0_x, pn_x + reg_w
    ax.plot([br_l, br_l, br_r, br_r], [br_y + 0.8, br_y, br_y, br_y + 0.8], color=sc.INK,
            linewidth=0.9)
    text(ax, (br_l + br_r) / 2, br_y - 0.6,
         f"alignment (hatched) + vld in each of the N+1 stages P0 \u2026 PN: "
         f"{TAG_BITS} + 1 = {TAG_BITS + 1} b per stage",
         size=sc.FS_SMALL, va="top", weight="bold")
    notes = (
        f"Register bits declared in the RTL at N = {n} (design count before synthesis): "
        f"alignment (N+1)\u00b7{TAG_BITS + 1} + {TAG_BITS - 1} = {bits['alignment']} b, "
        f"rotation and coefficients {bits['rotation']} b.  The folded core holds one "
        f"{TAG_BITS}-b copy instead.",
        "P0 stores only z (the start vector is constant); PN drops z, which the post-rotation "
        "does not use; q leaves the tag at the post-rotation.  Each step has a fixed shift and a "
        "constant ATAN[k]: no shifter or table.",
    )
    for k, line in enumerate(notes):
        text(ax, 1.0, 10.8 - 2.0 * k, line, size=sc.FS_SMALL, ha="left", color=sc.NOTE_INK)
    sc.legend(ax, 1.0, 3.6)
    return fig


# ==========================================================================
# Figure 5: designed timing of the three default cores
# ==========================================================================

def register_schedule(cfg: Config) -> list[str]:
    """Register loads of one transaction, one entry per edge from its input
    transfer edge E onwards (docs/DESIGN.md sections 3.2 and 3.4-3.5).

    The output transfer happens one edge after the last load, so the list
    length is the core latency; the timing chart asserts that it equals
    Config.latency, which ties the drawn stage names to the cycle numbers.
    """
    if cfg.arch == "lut":
        engine = ["L1", "L2"]
    elif cfg.arch == "pipe":
        engine = [f"P{k}" for k in range(cfg.n_iter + 1)] + ["P(N+1)"]
    else:
        engine = ["rot init"] + [f"rot step {k}" for k in range(cfg.n_iter)] + ["coef"]
    return engine + ["D1", "D2"]


def folded_occupancy(cfg: Config) -> int:
    """Edges the folded rot register is busy with one angle: load + N steps."""
    return 1 + cfg.n_iter


def draw_timing():
    cores = (LUT_CFG, FOLD_CFG, PIPE_CFG)
    for cfg in cores:
        assert len(register_schedule(cfg)) == cfg.latency, cfg
    assert FOLD_CFG.ii == folded_occupancy(FOLD_CFG)

    first, last = -1, 49
    x0, dx = 19.5, 1.6
    rise = 0.12            # registered signals change just after the edge that loads them

    def xe(t):
        return x0 + dx * t

    fig, ax = sc.sheet(100.0, 77.0)
    sc.title(ax, 1.0, 76.0,
             "Designed cycle behaviour with a request offered on every cycle (not a measurement)",
             "Cycle numbers from the design contract (docs/DESIGN.md sections 3.6 and 4.1) as "
             "encoded in parkfx.config; the sink is always ready.")

    def digital(y, changes, initial, *, label=None, h=1.8, t0=first - 0.45, t1=last + 0.45):
        level = initial
        pts = [(xe(t0), level)]
        for t in sorted(changes):
            if t0 < t < t1:
                pts += [(xe(t), level), (xe(t), 1 - level)]
                level = 1 - level
        pts.append((xe(t1), level))
        ax.plot([p[0] for p in pts], [y - h / 2 + h * p[1] for p in pts], color=sc.INK,
                linewidth=1.0, solid_joinstyle="miter", zorder=3)
        if label:
            text(ax, x0 - 2.2, y, label, size=sc.FS_SMALL, ha="right")

    def markers(y, edges, up, numbered, label):
        text(ax, x0 - 2.2, y, label, size=sc.FS_SMALL, ha="right")
        for k, e in enumerate(edges):
            if not first <= e <= last:
                continue
            tip = (xe(e), y + (0.55 if up else -0.55))
            base = y - 0.55 if up else y + 0.55
            ax.add_patch(plt.Polygon([tip, (xe(e) - 0.45, base), (xe(e) + 0.45, base)],
                                     closed=True, facecolor=sc.INK, edgecolor=sc.INK,
                                     linewidth=0.5, zorder=4))
            if k < numbered:
                text(ax, xe(e), y - 1.3, str(k), size=sc.FS_SMALL - 0.6, color=sc.NOTE_INK)

    # Edge grid and the shared signals.
    grid_top, grid_bottom = 67.6, 7.6
    for e in range(first, last + 1):
        ax.plot([xe(e), xe(e)], [grid_bottom, grid_top], color="#c8c8c8", linewidth=0.5,
                zorder=0)
        text(ax, xe(e), 69.0, str(e).replace("-", "\u2212"), size=5.6, color=sc.NOTE_INK)
    text(ax, x0 - 2.8, 69.0, "edge", size=sc.FS_SMALL, ha="right", weight="bold")
    clock_changes = [e + d for e in range(first, last + 1) for d in (0.0, 0.5)]
    digital(65.5, clock_changes, 0, label="clk", h=1.6)
    digital(62.2, [first + rise], 1, label="rst")
    digital(59.0, [first + rise], 0, label="in_valid (all cores)")

    family = {"lut": "LUT core", "fold": "Folded CORDIC core", "pipe": "Pipelined CORDIC core"}
    group_top = 55.0
    group_h = 16.2
    for g, cfg in enumerate(cores):
        top = group_top - g * group_h
        accepts = list(range(0, last + 1, cfg.ii))
        outputs = [a + cfg.latency for a in accepts]
        ready_name = "\u00acbusy" if cfg.arch == "fold" else "constant 1"
        text(ax, 1.0, top, f"{family[cfg.arch]} ({cfg.name}):  latency {cfg.latency}, "
             f"II {cfg.ii}, in_ready {ready_name}", size=sc.FS, ha="left", weight="bold")
        y_ready, y_in, y_out_valid, y_out = top - 2.8, top - 5.9, top - 9.0, top - 12.2
        if cfg.arch == "fold":
            # busy rises after each accept and falls after the last micro-rotation.
            changes = []
            for a in accepts:
                changes += [a + rise, a + cfg.n_iter + rise]
            digital(y_ready, changes, 1, label="in_ready")
        else:
            digital(y_ready, [], 1, label="in_ready")
        numbered = len(accepts) if cfg.arch == "fold" else 3
        markers(y_in, accepts, True, numbered, "input transfer")
        valid_changes = []
        for o in outputs:
            valid_changes += [o - 1 + rise, o + rise]
        # Back-to-back results keep out_valid high: drop the coinciding fall/rise pairs.
        valid_changes = [t for t in valid_changes if valid_changes.count(t) == 1]
        digital(y_out_valid, valid_changes, 0, label="out_valid")
        markers(y_out, outputs, False, numbered, "output transfer")

        # Latency of transaction 0 and the initiation interval.
        lat_y = y_out
        ax.annotate("", xy=(xe(cfg.latency) - 0.5, lat_y), xytext=(xe(0), lat_y),
                    arrowprops=dict(arrowstyle="-|>", color=sc.INK, linewidth=0.9,
                                    shrinkA=0, shrinkB=0, mutation_scale=7))
        ax.plot([xe(0), xe(0)], [y_in - 2.0, lat_y], color=sc.INK, linewidth=0.7,
                linestyle=(0, (1.5, 1.5)))
        lat_text = (f"latency {cfg.latency}" if cfg.arch == "lut"
                    else f"latency N+4 = {cfg.latency}")
        text(ax, (xe(0) + xe(cfg.latency)) / 2, lat_y - 1.3, lat_text, size=sc.FS_SMALL,
             weight="bold")
        br_y = y_in + 1.1
        ax.plot([xe(0), xe(0), xe(cfg.ii), xe(cfg.ii)], [br_y - 0.3, br_y, br_y, br_y - 0.3],
                color=sc.INK, linewidth=0.9)
        ii_text = f"II {cfg.ii}" if cfg.arch != "fold" else f"II N+1 = {cfg.ii}"
        if cfg.ii > 4:   # wide bracket: the label fits under it, between the markers
            text(ax, (xe(0) + xe(cfg.ii)) / 2, br_y - 0.4, ii_text, size=sc.FS_SMALL,
                 va="top", weight="bold")
        else:
            text(ax, xe(cfg.ii) + 0.5, br_y, ii_text, size=sc.FS_SMALL, ha="left",
                 weight="bold")

    notes = (
        "A value at edge k is the value just before rising edge k.  Input transfer at edge k: "
        "in_valid \u2227 in_ready \u2227 \u00acrst; output transfer: out_valid \u2227 \u00acrst.",
        "Registered signals are drawn changing just after the edge that loads them.  "
        "Transaction numbers count accepted inputs from 0.",
    )
    for k, line in enumerate(notes):
        text(ax, 1.0, 4.4 - 2.0 * k, line, size=sc.FS_SMALL, ha="left", color=sc.NOTE_INK)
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
    outdir.mkdir(parents=True, exist_ok=True)
    written = []
    for name, draw in FIGURES.items():
        fig = draw()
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
    print(f"all {len(FIGURES)} SVG figures are up to date")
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
