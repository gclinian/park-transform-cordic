"""Designed cycle behaviour of the default cores on one edge axis, with a
request offered on every cycle (docs/DESIGN.md sections 3.6, 4.1, 9.3)."""
from __future__ import annotations

import matplotlib.pyplot as plt

import schematic as sc
from fig_cores import FOLD_CFG, LUT_CFG, PIPE_CFG
from fig_stages import checked_plan
from schematic import text, wire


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
