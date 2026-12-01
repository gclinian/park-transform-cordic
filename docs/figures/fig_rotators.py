"""Diagrams of the rotator cores of docs/DESIGN.md section 9.2: the folded
(park_rot_folded, ARCH 3) and the pipelined (park_rot_pipe, ARCH 4)
multiplier-free Park cores, drawn for rfold14 and rpipe14.

A rotation-mode CORDIC turns the input vector (x, y) itself by +theta
(inverse) or -theta (forward); the CORDIC gain is removed in pre by the
constant X0[N].  rot_scale adds the rounding bias of that product inside the
same sum (its sign term taken from the input), so pre draws one block per
component: x * X0[N] + bias, shifted once to Q3.22.  Blocks, register names and word formats follow
rtl/rot_common.sv, rtl/park_rot_folded.sv and rtl/park_rot_pipe.sv; widths
come from parkfx.fixed, stage names and load edges from fig_stages.
"""
from __future__ import annotations

import matplotlib.pyplot as plt

import schematic as sc
from fig_stages import (c_symbol, cnt_bits, edge_label, folded_schedule, pipe_register_bits,
                        rot_pipe_register_bits, stage_labels)
from parkfx.config import Config
from parkfx.constants import cordic_x0
from parkfx.fixed import A as A_BITS
from parkfx.fixed import RF, RW, F, W, XF, XW, ZW
from schematic import (PIN_X, bus_width, dot, input_pin, net_label, register, schedule_strip,
                       stage_line, text, wire)

RFOLD_CFG = Config("rfold", n_iter=14)
RPIPE_CFG = Config("rpipe", n_iter=14)
GAIN_PRODUCT_BITS = W + XW          # x * X0[N] at full width (rot_common GPW)
GAIN_SUM_BITS = GAIN_PRODUCT_BITS + 1   # rot_scale's biased sum, one bit wider
GAIN_SHIFT = F + XF - RF            # its arithmetic shift to Q3.22


def gain_note(cfg: Config) -> str:
    n = cfg.n_iter
    x0 = cordic_x0(n)
    return (f"X0[{n}] = {x0} = round(2$^{{{XF}}}$ / K$_{{{n}}}$) "
            f"≈ {x0 / 2 ** XF:.4f} · 2$^{{{XF}}}$; "
            "each × X0[N] multiplies by this constant (shifts and adds after synthesis);")


def rot_pre(ax, *, y_theta=86.5, y_mode=83.0, y_x=76.5, y_y=70.5, y_out=78.0):
    """pre of rot_common (rot_init), combinational, between the input pins and
    the first register: rotation angle, quadrant and residual phase, the two
    gain-constant multiplications (rot_scale: the product and the rounding
    bias 2^(shift-1) - sign in one sum, then one arithmetic shift), and the
    quarter turn.  Returns the x at which the 74-bit start state (x0, y0, z0) leaves
    the merge bar, at height y_out."""
    region = sc.block(ax, 8.2, 66.8, 27.7, 24.2, rounded=False, dashed=True, zorder=1)
    text(ax, region.l + 0.6, region.t - 0.5, "pre (rot_init), combinational", ha="left",
         va="top", style="italic")

    input_pin(ax, y_theta, "theta", bits=A_BITS)
    input_pin(ax, y_mode, "mode")
    input_pin(ax, y_x, "x", bits=W)
    input_pin(ax, y_y, "y", bits=W)

    ang = sc.block(ax, 8.8, 81.0, 9.2, 7.2, "rot_angle\nφ = θ (mode 1)\nφ = −θ (mode 0)")
    wire(ax, [(PIN_X, y_theta), (ang.l, y_theta)])
    wire(ax, [(PIN_X, y_mode), (ang.l, y_mode)])
    split = sc.block(ax, 20.8, 81.0, 12.6, 7.2, "q = φ[15:14]\nz0 = {00, φ[13:0], 0$^8$}")
    wire(ax, [ang.right(), split.left()])
    bus_width(ax, 18.65, ang.cy, A_BITS)

    # Gain: both components times the constant X0[N]; the rounding bias joins
    # the same sum (rot_scale), so product and rounding are one block.
    rounded = {}
    for name, yy in (("x", y_x), ("y", y_y)):
        rounded[name] = sc.block(
            ax, 8.8, yy - 2.0, 14.8, 4.0,
            f"{name} · X0[N] + 2$^{{{GAIN_SHIFT - 1}}}$ − {name}[{W - 1}]\n"
            f"{GAIN_SUM_BITS} b, >>> {GAIN_SHIFT} → Q{RW - RF}.{RF}")
        wire(ax, [(PIN_X, yy), rounded[name].left()])

    turn = sc.block(ax, 26.0, 67.6, 8.8, 10.8,
                    "q · 90° turn\nq=0 ( xs,  ys)\nq=1 (−ys,  xs)\nq=2 (−xs, −ys)\nq=3 ( ys, −xs)")
    for name, yy in (("x", y_x), ("y", y_y)):
        wire(ax, [rounded[name].right(), (turn.l, yy)])
        bus_width(ax, 24.45, yy, RW, side=1 if name == "x" else -1)
    q_x = 31.6
    wire(ax, [(q_x, split.b), (q_x, turn.t)])
    bus_width(ax, q_x, 80.35, 2, vertical=True)

    # Merge bar: z0 from the angle path, x0 and y0 from the quarter turn.
    bar_l, bar_w = 35.1, 0.6
    ax.add_patch(plt.Rectangle((bar_l, y_y - 1.0), bar_w, y_theta - y_y + 1.4,
                               facecolor=sc.INK, edgecolor=sc.INK, zorder=3))
    z_y = y_theta - 0.3
    wire(ax, [(split.r, z_y), (bar_l, z_y)], arrow=False)
    bus_width(ax, 34.25, z_y, ZW)
    for yy in (y_x, y_y):
        wire(ax, [(turn.r, yy), (bar_l, yy)], arrow=False)
    return bar_l + bar_w


# ==========================================================================
# Folded rotator (ARCH 3)
# ==========================================================================

def draw_rot_folded_core():
    cfg = RFOLD_CFG
    n = cfg.n_iter
    cw = cnt_bits(cfg)
    stages = stage_labels(cfg)
    fig, ax = sc.sheet(92.0, bottom=8.0)
    sc.title(ax, 99.2, f"Folded rotator core (ARCH 3, park_rot_folded), drawn for {cfg.name}: "
             f"N = N_ITER = {n}",
             "A rotation-mode CORDIC turns the input vector itself, one micro-rotation "
             "reused N times;\n"
             f"no multiplier datapath.  Latency N+2 = {cfg.latency}, II N+1 = {cfg.ii}.")

    # ---------------- upper band: pre, load mux, rot register, shared step, feedback
    y_main, y_init, y_fb = 78.0, 74.5, 81.5
    bar_r = rot_pre(ax, y_out=y_init)
    mux_box = sc.mux(ax, 38.2, y_main - 6.5, 2.6, 13.0)
    text(ax, mux_box.l + 0.7, y_fb, "0")
    text(ax, mux_box.l + 0.7, y_init, "1")
    wire(ax, [(bar_r, y_init), (mux_box.l, y_init)])
    bus_width(ax, 36.55, y_init, 2 * RW + ZW, side=-1)
    sel_x = mux_box.cx
    wire(ax, [(sel_x, 69.6), (sel_x, mux_box.b + 0.22 * mux_box.h / 2)])
    net_label(ax, sel_x, 69.2, "accept", ha="center", va="top")

    rot_x, rot_w, field_h = 43.4, 5.0, 3.0
    rot, _ = sc.stacked_register(ax, rot_x, y_main - 1.5 * field_h, rot_w,
                                 (("x", RW), ("y", RW), ("z", ZW)), field_h=field_h)
    wire(ax, [mux_box.right(), (rot_x, y_main)])
    bus_width(ax, 41.5, y_main, 2 * RW + ZW)
    text(ax, rot.cx, rot.b - 0.4, "en: accept\n∨ busy", va="top", style="italic")
    stage_line(ax, rot.cx, rot.b, 85.0, *stages["rot"])

    region = sc.Box(51.2, 70.6, 16.6, 17.4)
    ax.add_patch(plt.Rectangle((region.x, region.y), region.w, region.h,
                               facecolor=sc.SHARED_FILL, edgecolor=sc.NOTE_INK, linewidth=0.8,
                               linestyle=(0, (2, 1.5)), zorder=0))
    text(ax, region.l + 0.6, region.t - 0.5,
         "shared micro-rotation stage\nreused for i = cnt = 0 … N−1", ha="left", va="top",
         weight="bold")
    step = sc.block(ax, 52.2, 71.8, 14.6, 11.6,
                    "rot_step, one instance\nd = sign(z)\nx' = x − d·(y >>> i)\n"
                    "y' = y + d·(x >>> i)\nz' = z − d·ATAN[i]\n"
                    f"x, y >>> cnt; ATAN[cnt]\nadd/sub {RW}, {RW}, {ZW} b")
    wire(ax, [rot.right(0.5), (step.l, y_main)])
    bus_width(ax, 50.25, y_main, 2 * RW + ZW)

    loop_top, loop_x, loop_l = 90.0, 68.8, 37.2
    wire(ax, [step.right(0.5), (loop_x, y_main), (loop_x, loop_top), (loop_l, loop_top),
              (loop_l, y_fb), (mux_box.l, y_fb)], lw=2.0)
    bus_width(ax, loop_l, 86.0, 2 * RW + ZW, vertical=True)
    text(ax, 53.0, loop_top + 0.8,
         f"feedback into rot at each of the N edges {edge_label(1, cfg)} … {edge_label(n, cfg)}",
         va="bottom", weight="bold")

    # ---------------- middle band: accept and the iteration controller
    y_acc, y_ready = 61.0, 50.2
    acc = sc.block(ax, 8.8, y_acc - 2.6, 10.6, 5.2, "accept = in_valid\n∧ in_ready ∧ ¬rst")
    input_pin(ax, y_acc, "in_valid")
    wire(ax, [(PIN_X, y_acc), acc.left()])
    text(ax, 6.0, y_ready, "in_ready", size=sc.FS, ha="right", weight="bold")
    wire(ax, [(13.2, y_ready), (PIN_X, y_ready)])
    net_label(ax, 13.6, y_ready, "= ¬busy, does not depend on in_valid")

    ctrl = sc.block(ax, 21.6, 52.6, 26.4, 11.6, rounded=False)
    text(ax, ctrl.r - 0.6, ctrl.t - 0.4, "iteration control", ha="right", va="top",
         weight="bold")
    creg_x, creg_w, creg_h = 22.4, 5.0, 2.6
    rule_rows = ((f"cnt {cw} b", "cnt ← 0 on accept, + 1 while busy"),
                 ("busy", "busy ← 1 on accept, 0 with step N−1"),
                 ("done", "done ← busy ∧ (cnt = N−1)"))
    regs = []
    for k, (name, rule) in enumerate(rule_rows):
        yy = 60.0 - 3.1 * k
        regs.append(register(ax, creg_x, yy - creg_h / 2, creg_w, creg_h, name, reset=True))
        text(ax, creg_x + creg_w + 0.6, yy, rule, ha="left")
    wire(ax, [acc.right(), (ctrl.l, y_acc)])

    # cnt selects the shift amount and the arctangent of the shared step.
    cnt_x, route_y, cnt_in = 24.0, 65.6, 59.4
    wire(ax, [(cnt_x, regs[0].t), (cnt_x, route_y), (cnt_in, route_y), (cnt_in, step.b)])
    bus_width(ax, cnt_in, 68.4, cw, vertical=True)

    # ---------------- lower band: post and the output register
    y_u, y_v, y_valid = 46.4, 43.2, 39.6
    post = sc.block(ax, 51.0, 41.4, 9.0, 6.8,
                    f"post (rot_post)\nrha(·, {RF - F})\n→ Q{W - F}.{F},\nsaturate {W} b")
    drop_x, drop_y = 49.3, post.cy
    dot(ax, drop_x, y_main)
    wire(ax, [(drop_x, y_main), (drop_x, drop_y), (post.l, drop_y)])
    bus_width(ax, drop_x, 50.4, 2 * RW, vertical=True, side=-1)

    out_x, reg_w = 63.4, 3.6
    reg_u = register(ax, out_x, y_u - 1.3, reg_w, 2.6, "u", size=sc.FS)
    reg_v = register(ax, out_x, y_v - 1.3, reg_w, 2.6, "v", size=sc.FS)
    wire(ax, [(post.r, y_u), reg_u.left()])
    wire(ax, [(post.r, y_v), reg_v.left()])
    bus_width(ax, 60.9, y_u, W)
    bus_width(ax, 60.9, y_v, W, side=-1)
    valid = register(ax, out_x, y_valid - 1.3, reg_w, 2.6, "valid", reset=True)
    wire(ax, [(57.6, y_valid), valid.left()])
    net_label(ax, 57.3, y_valid, "done", ha="right")

    # HOLD_COEF = 1 (HOLD_OUT of park_rot_folded, g_hold): done enables u and v.
    en_x, en_dy = 62.0, 1.0
    dot(ax, en_x, y_valid)
    wire(ax, [(en_x, y_valid), (en_x, y_u - en_dy)], arrow=False)
    for yy in (y_u, y_v):
        wire(ax, [(en_x, yy - en_dy), (out_x, yy - en_dy)], arrow=False)
    text(ax, en_x - 0.4, y_valid + 1.0, "en", ha="right", style="italic")

    for (name, yy) in (("u", y_u), ("v", y_v)):
        sc.output_pin(ax, out_x + reg_w, sc.SHEET_W - 0.4, yy, name)
    bend_x, y_pin = 68.0, y_valid - 2.6
    wire(ax, [valid.right(), (bend_x, y_valid), (bend_x, y_pin), (sc.SHEET_W - 0.4, y_pin)])
    text(ax, sc.SHEET_W - 0.4, y_pin - 0.55, "out_valid", size=sc.FS, ha="right", va="top",
         weight="bold")
    name, edge = stages["output register"]
    stage_line(ax, out_x + reg_w / 2, y_valid - 1.3, 48.8, "output\nregister", edge)

    # ---------------- schedule of one transaction
    header, rows_s, busy_cols = folded_schedule(cfg)
    text(ax, 0.8, 33.4, "Schedule of one transaction with a request offered on every cycle "
         "(shaded: rot busy, in_ready = 0):", ha="left", va="bottom", weight="bold")
    schedule_strip(ax, 0.8, 33.2 - 2.2 * (len(rows_s) + 1), 8.4, 9.6, header, rows_s, row_h=2.2,
                   shade_cols=busy_cols)
    last = sc.legend(ax, 0.8, 19.0, ("reg", "reset", "comb", "shared", "stage"))
    sc.notes(ax, 0.8, last - 1.8, [
        gain_note(cfg),
        f"the rounding bias joins the same {GAIN_SUM_BITS}-bit sum (its sign term from x, not from "
        "the product), then one shift.  x, y are the data",
        "being rotated and mode only steers pre: no held copy, no alignment register.  park_core "
        "still instantiates u_dp with constant",
        "inputs; it idles and synthesis removes it.  HOLD_COEF = 1 (drawn): done enables u and v, "
        "which hold the result between results;",
        f"HOLD_COEF = 0 loads them on every edge.  Rotation x, y signed Q{RW - RF}.{RF} ({RW} b): "
        "the rotated vector reaches norm 2√2."])
    return fig


# ==========================================================================
# Pipelined rotator (ARCH 4)
# ==========================================================================

def draw_rot_pipe_core():
    cfg = RPIPE_CFG
    n, k = cfg.n_iter, c_symbol(cfg)
    stages = stage_labels(cfg)
    fig, ax = sc.sheet(87.0, bottom=13.0)
    sc.title(ax, 99.2, f"Pipelined rotator core (ARCH 4, park_rot_pipe), drawn for {cfg.name}: "
             f"N = N_ITER = {n}",
             "The rotator's micro-rotation unrolled into N copies with a register after each; "
             "no multiplier\ndatapath.  "
             f"Latency N+2 = {cfg.latency}, II {cfg.ii}.  The pipeline continues from the first "
             "row into the second.")

    reg_w, field_h = 4.4, 3.0
    xyz = (("x", RW), ("y", RW), ("z", ZW))

    def rot_register(x, yc, fields):
        return sc.stacked_register(ax, x, yc - len(fields) * field_h / 2, reg_w, fields,
                                   field_h=field_h)

    def vld_register(x, yy, name="vld"):
        return register(ax, x, yy - 1.3, reg_w, 2.6, name, reset=True)

    def step_block(x, w, yc, label, atan):
        return sc.block(ax, x, yc - 4.5, w, 9.0, f"step {label}\n>>> {label}\n{atan}")

    def continuation(x0, x1, yy):
        wire(ax, [(x0, yy), (x1 - 0.9, yy)], arrow=False)
        text(ax, x1, yy, "⋯", size=12)

    # ---------------- first row: pre, R0, step 0, R1, ...
    y1, y1_vld = 78.0, 62.4
    bar_r = rot_pre(ax, y_out=y1)
    r0_x, s0_x, r1_x = 38.4, 44.4, 51.0
    r0, _ = rot_register(r0_x, y1, xyz)
    wire(ax, [(bar_r, y1), (r0_x, y1)])
    bus_width(ax, 36.55, y1, 2 * RW + ZW, side=-1)
    st0 = step_block(s0_x, 5.0, y1, "0", "ATAN[0]")
    wire(ax, [r0.right(), st0.left()])
    r1, _ = rot_register(r1_x, y1, xyz)
    wire(ax, [st0.right(), r1.left()])
    input_pin(ax, y1_vld, "in_valid")
    v0 = vld_register(r0_x, y1_vld)
    wire(ax, [(PIN_X, y1_vld), v0.left()])
    v1 = vld_register(r1_x, y1_vld)
    wire(ax, [v0.right(), v1.left()])
    text(ax, 6.0, 58.6, "in_ready", size=sc.FS, ha="right", weight="bold")
    wire(ax, [(9.4, 58.6), (PIN_X, 58.6)])
    text(ax, 9.8, 58.6, "1  (constant)", ha="left", color=sc.NOTE_INK)
    for yy in (y1, y1_vld):
        continuation(r1_x + reg_w, 59.6, yy)
    text(ax, 64.2, 70.2, f"R2 … R({k}−1),\nsteps 1 … {k}−2:\ncontinued in\nthe row below",
         color=sc.NOTE_INK)
    for x, name in ((r0_x, "R0"), (r1_x, "R1")):
        stage_line(ax, x + reg_w / 2, y1_vld - 1.6, 85.6, *stages[name])

    # ---------------- second row: ..., step N-1, RN, post, R(N+1)
    y2, y2_vld = 44.0, 30.4
    sl_x, rn_x, post_x, rn1_x = 11.0, 18.6, 24.8, 35.6
    for yy in (y2, y2_vld):
        text(ax, 8.4, yy, "⋯", size=12)
    stl = step_block(sl_x, 6.0, y2, f"{k}−1", f"ATAN[{k}−1]")
    wire(ax, [(9.3, y2), stl.left()])
    rn, _ = rot_register(rn_x, y2, (("x", RW), ("y", RW)))
    wire(ax, [stl.right(), (rn_x, y2)])
    post = sc.block(ax, post_x, y2 - 4.5, 8.2, 9.0,
                    f"post\n(rot_post)\nrha(·, {RF - F})\n→ Q{W - F}.{F},\nsat. {W} b")
    wire(ax, [rn.right(), post.left()])
    _, out_rows = rot_register(rn1_x, y2, (("u", W), ("v", W)))
    wire(ax, [post.right(), (rn1_x, y2)])
    bus_width(ax, 33.75, y2, 2 * W)
    vn = vld_register(rn_x, y2_vld)
    wire(ax, [(9.3, y2_vld), vn.left()])
    vout = vld_register(rn1_x, y2_vld, "valid")
    wire(ax, [vn.right(), vout.left()])
    out_end = 46.4
    for name in ("u", "v"):
        sc.output_pin(ax, rn1_x + reg_w, out_end, out_rows[name], name, bits=W)
    sc.output_pin(ax, rn1_x + reg_w, out_end, y2_vld, "out_valid")
    for x, name in ((rn_x, f"R{k}"), (rn1_x, f"R({k}+1)")):
        stage_line(ax, x + reg_w / 2, y2_vld - 1.6, 52.4, *stages[name])

    bits, pipe_bits = rot_pipe_register_bits(cfg), pipe_register_bits(Config("pipe", n_iter=n))
    total = sum(bits.values())
    text(ax, 47.0, 51.6,
         f"Register bits declared in the RTL at N = {n}\n(design counts before synthesis):\n"
         f"x, y, z in R0 … R({k}−1), x, y in R{k}: {bits['rotation']} b\n"
         f"u, v in R({k}+1): {bits['output']} b;  vld, valid: {bits['valid']} b\n"
         f"alignment registers: none;  total {total} b\n"
         f"(pipe{n}'s engine: {sum(pipe_bits.values())} b, of them\n"
         f"{pipe_bits['alignment']} b alignment and {pipe_bits['valid']} b valid)",
         ha="left", va="top", color=sc.NOTE_INK)

    last = sc.legend(ax, 0.8, 23.0, ("reg", "reset", "comb", "stage"))
    sc.notes(ax, 0.8, last - 1.8, [
        gain_note(cfg),
        f"the rounding bias joins the same {GAIN_SUM_BITS}-bit sum (its sign term from x, not from "
        "the product), then one shift.  R0 stores x, y",
        "and z: the start vector is the scaled input (P0 of the pipelined CORDIC stores only z, its "
        "start vector being constant).",
        f"R{k} drops z, which post does not read.  Every stage carries vld and nothing else: x, y "
        "are the data being rotated and mode",
        "only steers pre.  park_core still instantiates u_dp with constant inputs; it idles and "
        "synthesis removes it."])
    return fig
