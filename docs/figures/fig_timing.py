"""Designed cycle behaviour of the default cores on one edge axis, with a
request offered on every cycle (docs/DESIGN.md sections 3.6, 4.1, 9.3).

The five default designs (lut256, fold14, pipe14 and their rotator
counterparts rfold14, rpipe14) and fold14u2, drawn below fold14 to show
UNROLL = 2.  Accept and output edges, latency and II come from
parkfx.config; each configuration's stage plan is checked against them.
"""
from __future__ import annotations

import matplotlib.pyplot as plt

import schematic as sc
from fig_stages import c_symbol, checked_plan
from parkfx.config import Config
from schematic import text, wire

TIMING_CONFIGS = tuple(Config.from_name(name) for name in
                       ("lut256", "fold14", "fold14u2", "pipe14", "rfold14", "rpipe14"))
FAMILY_TITLE = {"lut": "LUT core", "fold": "Folded CORDIC core", "pipe": "Pipelined CORDIC core",
                "rfold": "Folded rotator core", "rpipe": "Pipelined rotator core"}


def cycle_formulas(cfg: Config) -> tuple[str, str]:
    """Latency and II as the figures write them: 'N+4 = 18', 'C+1 = 8', '4', '1'."""
    k = c_symbol(cfg)
    if cfg.family == "lut":
        latency = str(cfg.latency)
    else:
        latency = f"{k}+{cfg.latency - cfg.rotation_cycles} = {cfg.latency}"
    ii = f"{k}+1 = {cfg.ii}" if cfg.folded else str(cfg.ii)
    return latency, ii


def draw_timing():
    cores = TIMING_CONFIGS
    for cfg in cores:
        checked_plan(cfg)

    first, last = -1, 35
    t0, t1 = first - 0.8, last + 0.45
    x0, dx = 13.0, 1.5
    rise = 0.12            # registered signals change just after the edge that loads them

    def xe(t):
        return x0 + dx * (t - t0)

    group_h = {True: 12.6, False: 10.4}           # folded groups also draw in_ready
    header_h, footer_h = 21.0, 5.6
    height = header_h + sum(group_h[c.folded] for c in cores) + footer_h
    fig, ax = sc.sheet(height)
    top_y = height - 0.8
    sc.title(ax, top_y,
             "Designed cycle behaviour, request offered on every cycle (not a measurement)",
             "Cycle numbers from the design contract (docs/DESIGN.md sections 3.6, 9.3 and 4.1)\n"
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
    grid_top = height - 9.0
    grid_bottom = footer_h + 0.8
    for e in range(first, last + 1):
        major = e % 5 == 0 or e == first
        ax.plot([xe(e), xe(e)], [grid_bottom, grid_top],
                color="#9a9a9a" if major else "#d4d4d4", linewidth=0.6 if major else 0.5,
                zorder=0, label=sc.GRID)
        if major:
            text(ax, xe(e), grid_top + 1.0, str(e).replace("-", "−"), color=sc.NOTE_INK)
    text(ax, label_x, grid_top + 1.0, "edge", ha="right", weight="bold")
    clock_changes = [e + d for e in range(first - 1, last + 1) for d in (0.0, 0.5)]
    digital(grid_top - 2.4, clock_changes, 1, label="clk", h=1.4)
    digital(grid_top - 5.0, [first + rise], 1, label="rst")
    digital(grid_top - 7.6, [first + rise], 0, label="in_valid")

    top = grid_top - 10.8
    for cfg in cores:
        accepts = list(range(0, last + 1, cfg.ii))
        outputs = [a + cfg.latency for a in accepts]
        ready_name = "¬busy" if cfg.folded else "constant 1"
        unroll = f", UNROLL = {cfg.unroll}" if cfg.unroll > 1 else ""
        sc.label_background(text(
            ax, 0.8, top, f"{FAMILY_TITLE[cfg.arch]}{unroll} ({cfg.name}):  latency "
            f"{cfg.latency}, II {cfg.ii}, in_ready {ready_name}", size=sc.FS, ha="left",
            weight="bold"))
        reset_done = first + rise
        if cfg.folded:
            # busy rises after each accept and falls after the last rotation cycle.
            changes = []
            for a in accepts:
                changes += [a + rise, a + cfg.rotation_cycles + rise]
            digital(top - 2.4, changes, 1, label="in_ready", x_until=reset_done)
            y_ii = top - 4.3
        else:
            y_ii = top - 2.2
        y_in = y_ii - 1.3
        y_out = y_in - 3.8
        numbered = len(accepts) if cfg.folded else 3
        markers(y_in, accepts, True, numbered, "input transfer")
        markers(y_out, outputs, False, numbered, "output transfer")
        latency_text, ii_text = cycle_formulas(cfg)

        # Initiation interval: bracket from accept 0 to accept 1, label to its right.
        ax.plot([xe(0), xe(0), xe(cfg.ii), xe(cfg.ii)], [y_ii - 0.4, y_ii, y_ii, y_ii - 0.4],
                color=sc.INK, linewidth=0.9)
        sc.label_background(text(ax, xe(cfg.ii) + 0.5, y_ii, f"II {ii_text}", ha="left",
                                 weight="bold"))
        # Latency of transaction 0: from below its input marker to its output marker.
        ax.plot([xe(0), xe(0)], [y_in - 2.0, y_out], color=sc.INK, linewidth=0.7,
                linestyle=(0, (1.5, 1.5)))
        wire(ax, [(xe(0), y_out), (xe(cfg.latency) - 0.6, y_out)], lw=0.9)
        sc.label_background(text(ax, (xe(0) + xe(cfg.latency)) / 2, y_out - 1.3,
                                 f"latency {latency_text}", weight="bold"))
        top -= group_h[cfg.folded]

    sc.notes(ax, 0.8, footer_h - 0.4, [
        "A value at edge k is the value just before rising edge k.  Input transfer at edge k: "
        "in_valid ∧ in_ready ∧ ¬rst; output transfer:",
        "out_valid ∧ ¬rst, here out_valid itself after the reset edge, as the sink is always "
        "ready.  Grey: in_ready = ¬busy is unknown",
        "until the reset edge (busy has no initial value).  fold14u2 (UNROLL = 2) is drawn below "
        "fold14."])
    return fig
