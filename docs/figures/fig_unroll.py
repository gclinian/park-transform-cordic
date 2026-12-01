"""What UNROLL does to the folded and the pipelined engine (docs/DESIGN.md
section 9.1), drawn for N = 14 at UNROLL = 1 against UNROLL = 2.

Folded (trig_cordic_folded, park_rot_folded): U chained copies of the step
in one clock period; the counter counts rotation cycles c = 0 .. C-1 and copy
j applies micro-rotation c*U + j (cordic_unrolled_index).  Pipelined
(trig_cordic_pipe, park_rot_pipe): a register stage after every U
micro-rotations.  The per-copy indices, the stage positions, C, latency and
II are computed here from parkfx.config and checked against the stage plan.
"""
from __future__ import annotations

import schematic as sc
from fig_stages import (checked_plan, cnt_bits, folded_register_bits, pipe_register_bits,
                        pipe_stage_steps, unrolled_index)
from parkfx.config import Config
from parkfx.fixed import RW, XW, ZW
from schematic import register, text, wire

N = 14
FOLDED = (Config("fold", n_iter=N, unroll=1), Config("fold", n_iter=N, unroll=2))
PIPED = (Config("pipe", n_iter=N, unroll=1), Config("pipe", n_iter=N, unroll=2))


def _backbone(ax, x0, x1, y):
    """Signal path drawn behind the blocks and registers of a strip."""
    ax.plot([x0, x1], [y, y], color=sc.INK, linewidth=sc.LW, zorder=1, label=sc.WIRE)


def _folded_panel(ax, x0, cfg: Config, top: float):
    """One folded engine: load mux, rot register, the U chained step copies,
    the feedback, the counter and the table of applied micro-rotations."""
    u, c = cfg.unroll, cfg.rotation_cycles
    y = top - 8.6                                    # centre line of the rotation path
    text(ax, x0, top, f"U = {u} ({cfg.name}): {u} step cop{'y' if u == 1 else 'ies'} per clock, "
         f"C = {c}", size=sc.FS, ha="left", weight="bold")

    mux = sc.mux(ax, x0 + 5.8, y - 3.6, 2.0, 7.2)
    text(ax, x0 + 4.6, y - 1.8, "pre", ha="right", style="italic")
    wire(ax, [(x0 + 4.8, y - 1.8), (mux.l, y - 1.8)])
    rot, _ = sc.stacked_register(ax, x0 + 9.8, y - 3.6, 4.4,
                                 (("x", XW), ("y", XW), ("z", ZW)), field_h=2.4)
    wire(ax, [mux.right(), (rot.l, y)])
    text(ax, rot.cx, rot.t + 1.0, "rot", weight="bold")
    copy_w, gap = (7.4, 0.0) if u == 1 else (7.0, 1.2)
    copies = []
    x = rot.r + 2.4
    for j in range(u):
        label = "i = cnt" if u == 1 else f"i = {u}·cnt + {j}" if j else f"i = {u}·cnt"
        copies.append(sc.block(ax, x, y - 3.0, copy_w, 6.0, f"copy {j}\nstep\n{label}"))
        wire(ax, [(copies[-1].l - (2.4 if j == 0 else gap), y), (copies[-1].l, y)])
        x = copies[-1].r + gap
    loop_x, loop_top = copies[-1].r + 1.6, top - 2.6
    wire(ax, [copies[-1].right(), (loop_x, y), (loop_x, loop_top), (x0 + 4.2, loop_top),
              (x0 + 4.2, y + 1.8), (mux.l, y + 1.8)], lw=1.6)

    # Counter and the micro-rotation each copy applies in each rotation cycle.
    cnt_y = y - 6.6
    cnt = register(ax, x0 + 9.8, cnt_y - 1.2, 5.8, 2.4, f"cnt {cnt_bits(cfg)} b", reset=True)
    if u == 1:
        wire(ax, [(cnt.r, cnt_y), (copies[0].cx, cnt_y), (copies[0].cx, copies[0].b)])
    else:
        table = sc.block(ax, copies[0].l, cnt_y - 1.8, copies[-1].r - copies[0].l, 3.6,
                         "index table on cnt\n(cordic_unrolled_index)")
        wire(ax, [cnt.right(), table.left()])
        for cp in copies:
            wire(ax, [(cp.cx, table.t), (cp.cx, cp.b)])

    rows = [("cnt", [str(k) for k in range(c)])]
    for j in range(u):
        rows.append((f"copy {j}: i", [str(unrolled_index(k, j, cfg)) for k in range(c)]))
    col_w = 1.9 if c > 8 else 3.4
    label_w, row_h = 5.8, 1.9
    t_top = cnt_y - 3.2
    for r, (name, cells) in enumerate(rows):
        yy = t_top - r * row_h
        text(ax, x0, yy, name, ha="left", weight="bold" if r == 0 else "normal")
        for k, cell in enumerate(cells):
            text(ax, x0 + label_w + (k + 0.5) * col_w, yy, cell)
    ax.plot([x0, x0 + label_w + c * col_w], [t_top - row_h / 2] * 2, color=sc.INK, linewidth=0.5)
    bits = folded_register_bits(cfg)
    hw = ("one step: 2 variable shifters, an ATAN multiplexer\nof N = 14 entries and 3 adders"
          if u == 1 else
          f"{u} steps in series; each copy has its own 2 shifters\n"
          f"and an ATAN multiplexer of only C = {c} entries")
    text(ax, x0, t_top - len(rows) * row_h,
         f"latency C+4 = {cfg.latency}, II C+1 = {cfg.ii};  "
         f"registers declared: {sum(bits.values())} b\n{hw}",
         ha="left", va="top", color=sc.NOTE_INK)
    return t_top - len(rows) * row_h - 4.6


def _pipe_strip(ax, cfg: Config, y: float, x_step):
    """One pipelined engine as a strip of its N micro-rotations, a register
    after every U of them, then post and the coefficient register."""
    steps = pipe_stage_steps(cfg)
    c = cfg.rotation_cycles
    reg_h, step_w, bar_w = 3.2, 2.3, 0.75
    plan = checked_plan(cfg)
    names = sorted((name for name in plan if name.startswith("P")), key=lambda s: plan[s][0])
    assert len(names) == c + 2, cfg
    _backbone(ax, 9.4, 67.6, y)
    bar_x = [9.4]
    for stage in steps:
        for i in stage:
            sc.block(ax, x_step(i), y - reg_h / 2, step_w, reg_h, str(i))
        bar_x.append(x_step(stage[-1]) + step_w + 0.35)
    post_x = x_step(N - 1) + step_w + 0.35 + bar_w + 0.35
    sc.block(ax, post_x, y - reg_h / 2, 2.6, reg_h, "post")
    bar_x.append(post_x + 2.6 + 0.35)
    for k, bx in enumerate(bar_x):             # stage k of the plan is register P<k>
        register(ax, bx, y - reg_h / 2 - 0.2, bar_w, reg_h + 0.4)
        text(ax, bx + bar_w / 2, y + reg_h / 2 + 1.0, f"P{k}")
    return bar_x


def draw_unroll():
    for cfg in FOLDED + PIPED:
        checked_plan(cfg)
    fig, ax = sc.sheet(81.0, bottom=15.0)
    sc.title(ax, 95.2, f"UNROLL: micro-rotations per clock (ARCH 1-4), drawn for N = {N}, "
             "U = 1 against U = 2",
             "The recurrence, its order and therefore every output are unchanged (DESIGN.md 9.1); "
             "only the registers move.\nC = ceil(N / U) rotation cycles.  Designed structure "
             "and cycle numbers, not measurements.")

    # ---------------- folded engine
    text(ax, 0.8, 87.0, "Folded engine (trig_cordic_folded): U chained copies of the step "
         "inside one clock period", size=sc.FS, ha="left", weight="bold")
    _folded_panel(ax, 0.8, FOLDED[0], 83.6)
    bottom = _folded_panel(ax, 35.4, FOLDED[1], 83.6)

    # ---------------- pipelined engine
    top = bottom - 1.0
    text(ax, 0.8, top, "Pipelined engine (trig_cordic_pipe): one register stage after every "
         "U micro-rotations", size=sc.FS, ha="left", weight="bold")

    def x_step(i):
        return 10.5 + 3.75 * i

    rows = []
    for k, cfg in enumerate(PIPED):
        y = top - 6.4 - 11.4 * k
        text(ax, 0.8, y, f"U = {cfg.unroll}\n{cfg.name}", ha="left", size=sc.FS, weight="bold")
        _pipe_strip(ax, cfg, y, x_step)
        bits = pipe_register_bits(cfg)
        longest = "1 step" if cfg.unroll == 1 else f"{cfg.unroll} steps in series"
        text(ax, 9.4, y - 2.9,
             f"C = {cfg.rotation_cycles} rotation stages, latency C+4 = {cfg.latency}, "
             f"II {cfg.ii}; between two registers: {longest}.\nRegisters declared: "
             f"{bits['rotation']} b rotation state and coefficients + {bits['alignment']} b "
             f"alignment (q, mode, x, y) + {bits['valid']} b valid",
             ha="left", va="top", color=sc.NOTE_INK)
        rows.append(y)

    # ---------------- what else follows from 9.1
    u4 = Config("fold", n_iter=N, unroll=4)
    c4 = u4.rotation_cycles
    idle = [j for j in range(u4.unroll) if unrolled_index(c4 - 1, j, u4) is None]
    rf, rp = Config("rfold", n_iter=N, unroll=2), Config("rpipe", n_iter=N, unroll=2)
    last = sc.legend(ax, 0.8, rows[-1] - 8.4, ("reg", "reset", "comb"))
    sc.notes(ax, 0.8, last - 1.8, [
        f"The rotators apply the same rule to their {RW}-bit step: park_rot_folded chains U copies "
        f"({rf.name}: latency C+2 = {rf.latency}, II {rf.ii}),",
        f"park_rot_pipe registers R1 … RC after every U micro-rotations ({rp.name}: latency "
        f"{rp.latency}, II {rp.ii}).  When U does not divide N,",
        "the copies past micro-rotation N−1 pass their input through in the last cycle "
        f"(g_pass_last): {u4.name} (C = {c4}) has copies",
        f"{' and '.join(map(str, idle))} idle in cycle {c4 - 1}.  Register counts are declarations "
        "in the RTL before synthesis; the folded counts",
        "include the counter, busy, done, the held tag and the coefficient register."])
    return fig
