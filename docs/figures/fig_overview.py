"""The five architectures of park_core side by side at block level.

Rows: how cos and sin are made and used (quarter-wave table and the four
multipliers of park_datapath; CORDIC coefficients and the same multipliers;
a CORDIC that rotates (x, y) itself, without multipliers).  Columns: how the
work of one transform is scheduled (one stage reused, II = C+1; or a new
transform every cycle, II = 1).  Each cell draws the core's blocks with
the module names of docs/DESIGN.md section 4 and its designed latency and
II (table 9.3, from parkfx.config).  Area (with the four multipliers' part),
achieved clocks, the stage that fails first one ladder step below them, and
the comparisons derived from those are drawn only when fig_measured found
them in results/synth and results/pnr for the RTL of this revision;
otherwise the figure says why they are missing.  Differences are set against
the synthesis variation (results/synth/variation.csv) before they are called
resolved.
"""
from __future__ import annotations

import textwrap

import matplotlib.pyplot as plt

import schematic as sc
from fig_measured import AREA_CHANGES, AREA_PAIRS, AREA_PARTS, MULT_COLUMN, Measured
from fig_stages import DATAPATH_BITS, checked_plan, register_bits
from fig_timing import cycle_formulas
from parkfx.config import Config
from parkfx.constants import sin_rom
from schematic import register, text, wire

GRID_X = (10.4, 40.4)          # left edges of the folded and the pipelined column
CELL_W = 29.2
LINE_H = 1.15                  # one 7-pt text line in sheet units
CONFIG_ORDER = ("lut256", "fold14", "pipe14", "rfold14", "rpipe14")
CELLS = {("lut", 1): "lut256", ("cordic", 0): "fold14", ("cordic", 1): "pipe14",
         ("rotator", 0): "rfold14", ("rotator", 1): "rpipe14"}
ROW_LABELS = (("lut", "table lookup\n+ 4 multipliers"),
              ("cordic", "CORDIC cos, sin\n+ 4 multipliers"),
              ("rotator", "CORDIC rotates\n(x, y) itself,\nno multipliers"))
ENGINE = {"lut": "trig_lut", "fold": "trig_cordic_folded", "pipe": "trig_cordic_pipe",
          "rfold": "park_rot_folded", "rpipe": "park_rot_pipe"}
AREA_FILLS = {MULT_COLUMN: ("#383838", ""), "dp_rest": ("#7a7a7a", ""),
              "area_datapath_um2": ("#5a5a5a", ""), "area_trig_engine_um2": ("#bdbdbd", ""),
              "area_rom_um2": ("#e4e4e4", "////"), "area_rotator_um2": ("white", "xxxx"),
              "area_remainder_um2": ("white", "")}
SPLIT_NAMES = {MULT_COLUMN: "4 multipliers (u_dp cells feeding the product registers)",
               "dp_rest": "rest of u_dp (registers, sums)"}
NOTE_WIDTH = 118               # characters per note line at 7 pt on the 68-unit text width


def design_line(cfg: Config) -> str:
    n = cfg.n_iter
    if cfg.arch == "lut":
        return f"2 ROMs of {len(sin_rom(cfg.lut_bits))} × 17 b; stages L1, L2, D1, D2"
    if cfg.arch == "fold":
        return f"1 step reused {n} times; coef. register holds"
    if cfg.arch == "pipe":
        return f"{n} steps, registers P0 … P{n + 1}, then D1, D2"
    if cfg.arch == "rfold":
        return f"× X0[{n}] twice in pre; 1 step reused {n} times"
    return f"× X0[{n}] twice in pre; {n} steps, R0 … R{n + 1}"


def _segment(ax, x0, x1, y):
    ax.plot([x0, x1], [y, y], color=sc.INK, linewidth=sc.LW, zorder=3, label=sc.WIRE)


def _chain(ax, y, items):
    """Elements left to right, joined by plain segments: ('blk', x, w, label),
    ('reg', x, w) or ('dots', x).  Returns the boxes by index."""
    boxes, prev_r = {}, None
    for k, item in enumerate(items):
        kind, x = item[0], item[1]
        if kind == "dots":
            if prev_r is not None:
                _segment(ax, prev_r, x - 0.75, y)
            text(ax, x, y, "⋯", size=8)
            prev_r = x + 0.75
            continue
        w = item[2]
        if prev_r is not None:
            _segment(ax, prev_r, x, y)
        if kind == "blk":
            boxes[k] = sc.block(ax, x, y - 1.3, w, 2.6, item[3])
        else:
            boxes[k] = register(ax, x, y - 1.0, w, 2.0)
        prev_r = x + w
    return boxes


def _engine_icon(ax, cfg: Config, x0: float, y: float):
    """Register structure of the engine at block level, inside its outline."""
    if cfg.arch == "lut":
        _chain(ax, y, [("blk", x0 + 0.5, 4.6, "ROM ×2"), ("reg", x0 + 5.7, 0.8),
                       ("blk", x0 + 7.1, 3.6, "q map"), ("reg", x0 + 11.3, 0.8)])
        return
    pre = "pre"
    if cfg.folded:
        b = _chain(ax, y, [("blk", x0 + 0.4, 2.6, pre), ("reg", x0 + 3.6, 0.9),
                           ("blk", x0 + 5.1, 2.8, "step"), ("blk", x0 + 9.3, 2.8, "post"),
                           ("reg", x0 + 12.7, 0.9)])
        reg, step = b[1], b[2]
        loop_x = step.r + 0.5
        _segment(ax, step.r, loop_x, y)
        wire(ax, [(loop_x, y), (loop_x, y + 2.1), (reg.cx, y + 2.1), (reg.cx, reg.t)])
        return
    _chain(ax, y, [("blk", x0 + 0.3, 2.4, pre), ("reg", x0 + 3.1, 0.8),
                   ("blk", x0 + 4.3, 2.4, "step"), ("reg", x0 + 7.1, 0.8), ("dots", x0 + 9.1),
                   ("reg", x0 + 10.3, 0.8), ("blk", x0 + 11.5, 2.6, "post"),
                   ("reg", x0 + 14.5, 0.8)])


def _cell(ax, cfg: Config, x0: float, top: float, row_h: float, lines: list[str]):
    checked_plan(cfg)
    ax.add_patch(plt.Rectangle((x0, top - row_h + 0.6), CELL_W, row_h - 0.6, facecolor="none",
                               edgecolor=sc.NOTE_INK, linewidth=0.6, zorder=0))
    latency, ii = cycle_formulas(cfg)
    text(ax, x0 + 0.6, top - 1.4, cfg.name, size=sc.FS, ha="left", weight="bold")
    text(ax, x0 + CELL_W - 0.6, top - 1.4,
         f"ARCH {cfg.arch_code}:  latency {latency},  II {ii}", ha="right")

    y = top - 6.0
    wire(ax, [(x0 + 0.4, y), (x0 + 2.2, y)])
    engine = sc.block(ax, x0 + 2.2, y - 2.5, 15.6, 5.0, zorder=1)
    _engine_icon(ax, cfg, engine.l, y)
    text(ax, engine.cx, engine.b - 0.4, ENGINE[cfg.arch], va="top", style="italic")
    if cfg.has_datapath:
        dp = sc.block(ax, x0 + 19.8, y - 2.5, 6.0, 5.0, "4 mult.\n16 × 18")
        wire(ax, [engine.right(), dp.left()])
        text(ax, dp.cx, dp.b - 0.4, "park_datapath", va="top", style="italic")
        out_l = dp.r
    else:
        out_l = engine.r
        text(ax, x0 + 22.1, y + 0.9, "no multipliers", color=sc.NOTE_INK)
        text(ax, x0 + 22.1, y - 1.1, "u_dp idles", color=sc.NOTE_INK, style="italic")
    wire(ax, [(out_l, y), (x0 + CELL_W - 0.3, y)])
    text(ax, x0 + CELL_W - 1.6, y + 1.2, "u, v")
    text(ax, x0 + 0.6, y - 4.3, "\n".join(lines), ha="left", va="top")


def cell_lines(cfg: Config, m: Measured | None) -> list[str]:
    """Text under a cell's diagram: the design line, then the measured ones."""
    regs = f"registers declared in the RTL: {register_bits(cfg)['total_b']:,} b"
    if not cfg.has_datapath:
        regs += f", idle u_dp {DATAPATH_BITS} b"
    lines = [design_line(cfg), regs]
    if m is not None:
        lines += measured_lines(cfg, m) or ["area, clock: none for this RTL (notes below)"]
    return lines


# Pipeline stages of results/synth/critical_paths.csv (the endpoint of a
# failing path, by register name; syn/parse_reports.STAGES) in the words of
# the figures.  A path into the rotation registers is the micro-rotation
# chain when it starts at a register and pre when it starts at an input.
STAGE_WORDS = {"mult": "multipliers", "dp_sum": "datapath sums", "lut_rom": "θ → ROM read",
               "coef": "coefficient register", "engine_ctrl": "engine control",
               "rot_out": "output register", "rot_ctrl": "rotator control",
               "output": "output port"}
ROTATION_STAGES = ("rotation", "rot_rotation")


def limiter_words(stage: str, path_class: str) -> str:
    """'multipliers = θ → ROM read' for stage 'mult=lut_rom': the stages that
    fail first one ladder step below the achieved clock, ties joined by '='."""
    classes = path_class.split("=")
    words = []
    for key in stage.split("="):
        if key not in ROTATION_STAGES:
            words.append(STAGE_WORDS.get(key, key))
        elif classes == ["in2reg"]:
            words.append("inputs → pre → rotation reg.")
        elif classes == ["reg2reg"] or "in2reg" not in classes:
            words.append("rotation chain")
        else:
            words.append("inputs → pre = rotation chain")
    return " = ".join(words)


def measured_lines(cfg: Config, m: Measured) -> list[str]:
    """Measured (and derived) numbers of one cell, labelled with their stage."""
    out = []
    lat, ii = m.get(cfg.name, "latency_observed"), m.get(cfg.name, "ii_observed")
    if lat is not None and (int(lat.value), int(ii.value)) != (cfg.latency, cfg.ii):
        out.append(f"RTL simulation observed latency {lat.value}, II {ii.value}")
    area, period = m.get(cfg.name, "area_total_cell_um2"), m.get(cfg.name, "period_constraint_ns")
    if area is not None:
        met = "" if m.get(cfg.name, "timing_met").value == "yes" else ", not met"
        out.append(f"area {float(area.value):,.0f} µm² at {period.value} ns{met} (post-synth.)")
    syn, route = m.get(cfg.name, "achieved_period_ns"), m.get(cfg.name, "postroute_period_ns")
    if syn is not None:
        out.append(f"clock {float(syn.value):.3f} ns post-synthesis")
        stage = m.get(cfg.name, "limiting_stage_at_first_fail")
        if stage is not None:
            fail = m.get(cfg.name, "first_fail_below_ns").value
            words = limiter_words(stage.value, m.get(cfg.name,
                                                     "limiting_class_at_first_fail").value)
            out.append(f"   fails first at {float(fail):.3f} ns: {words}")
    if route is not None:
        out.append(f"clock {float(route.value):.3f} ns post-route")
    tput = m.get(cfg.name, "throughput_mtps")
    if tput is not None:
        out.append(f"{tput.value} M transforms/s, derived: 1 / ({float(syn.value):.3f} ns "
                   f"× II {cfg.ii})")
    return out


def _bar_parts(m: Measured, name: str) -> list[tuple[str, float]]:
    """(fill key, area) left to right; u_dp is split into the multipliers and
    the rest when the multiplier area was read."""
    out = []
    for col, _ in AREA_PARTS:
        value = float(m.get(name, col).value)
        mult = m.number(name, MULT_COLUMN)
        if col == "area_datapath_um2" and mult is not None:
            out += [(MULT_COLUMN, mult), ("dp_rest", value - mult)]
        else:
            out.append((col, value))
    return out


def _swatch(ax, x, y, key):
    face, hatch = AREA_FILLS[key]
    rect = plt.Rectangle((x, y - 0.7), 2.6, 1.4, facecolor=face, edgecolor=sc.INK, linewidth=0.5)
    if hatch:
        rect.set_hatch(hatch)
        rect.set_hatchcolor(sc.ALIGN_HATCH_INK)
    ax.add_patch(rect)


def area_lines(m: Measured) -> list[str]:
    """The comparisons derived from the areas: one sentence per kind of change."""
    change = {v.config: v.value for v in m.values if v.quantity == "area_change_pct"}
    lines = []
    for kind, words in AREA_CHANGES.items():
        parts = []
        for a, b, k, same in AREA_PAIRS:
            if k == kind and f"{a} / {b}" in change:
                parts.append(f"{change[f'{a} / {b}'].replace('-', '−')} % {same} "
                             f"({a} against {b})")
        if parts:
            ii = ""
            steps = {(Config.from_name(b).ii, Config.from_name(a).ii)
                     for a, b, k, _ in AREA_PAIRS if k == kind}
            if kind == "pipelined" and len(steps) == 1:
                ii = " (II {} → {})".format(*steps.pop())
            lines.append(f"{words[0].upper()}{words[1:]}{ii}: {', '.join(parts)}.")
    closest = next((v for v in m.values if v.quantity == "closest_area_difference_pct"), None)
    var = m.get("-", "variation_area_pct")
    if closest is not None and var is not None:
        resolved = float(closest.value) > float(var.value)
        lines.append(f"Synthesis alone moves the area of runs that should be equal by up to "
                     f"{var.value} % (results/synth/variation.csv); the closest pair of the five, "
                     f"{closest.config.replace(' / ', ' against ')}, differs by {closest.value} %"
                     + (", so every area difference between them is resolved." if resolved else
                        ", so not every area difference between them is resolved."))
    return lines


def _area_chart(ax, m: Measured, configs: list[Config], top: float) -> float:
    """Stacked cell-area bars of the configurations with a breakdown, then
    the derived comparisons; returns the y below the chart."""
    period = m.get(configs[0].name, "period_constraint_ns")
    text(ax, 0.8, top, f"Cell area at the common clock constraint {period.value} ns "
         "(measured, post-synthesis; the same constraint for all)", size=sc.FS, ha="left",
         weight="bold")
    totals = [float(m.get(c.name, "area_total_cell_um2").value) for c in configs]
    scale = 40.0 / max(totals)
    y = top - 2.6
    for cfg, total in zip(configs, totals):
        text(ax, 0.8, y, cfg.name, ha="left")
        x = 9.0
        for key, area in _bar_parts(m, cfg.name):
            w = area * scale
            if w <= 0:
                continue
            face, hatch = AREA_FILLS[key]
            rect = plt.Rectangle((x, y - 0.8), w, 1.6, facecolor=face, edgecolor=sc.INK,
                                 linewidth=0.5, zorder=2)
            if hatch:
                rect.set_hatch(hatch)
                rect.set_hatchcolor(sc.ALIGN_HATCH_INK)
            ax.add_patch(rect)
            x += w
        share = m.get(cfg.name, "multiplier_share_pct")
        label = f"{total:,.0f} µm²" + (f"   multipliers {share.value} %" if share else "")
        text(ax, x + 0.6, y, label, ha="left")
        y -= 2.4
    # Legend of the parts drawn, two per row.
    drawn = legend_keys(m, configs)
    names = dict(AREA_PARTS) | SPLIT_NAMES
    y -= 0.4
    for k, key in enumerate(drawn):
        x = LEGEND_X[k % 2]
        _swatch(ax, x, y, key)
        text(ax, x + 3.2, y, names[key], ha="left")
        if k % 2 == 1 or k == len(drawn) - 1:
            y -= 2.2
    lines = [ln for para in area_lines(m) for ln in textwrap.wrap(para, NOTE_WIDTH)]
    if lines:
        text(ax, 0.8, y, "\n".join(lines), ha="left", va="top")
        y -= LINE_H * len(lines)
    return y - 1.0


LEGEND_X = (0.8, 35.6)


def legend_keys(m: Measured, configs: list[Config]) -> list[str]:
    """Fill keys of the bar segments drawn, in legend order."""
    order = [MULT_COLUMN, "dp_rest"] + [col for col, _ in AREA_PARTS]
    drawn = {key for c in configs for key, area in _bar_parts(m, c.name) if area > 0}
    return [k for k in order if k in drawn]


def chart_height(m: Measured | None, configs: list[Config]) -> float:
    if not configs:
        return 0.0
    lines = [ln for para in area_lines(m) for ln in textwrap.wrap(para, NOTE_WIDTH)]
    legend_rows = -(-len(legend_keys(m, configs)) // 2)
    return 4.6 + 2.4 * len(configs) + 2.2 * legend_rows + LINE_H * len(lines)


def _notes(m: Measured | None, configs_with_area: list[Config]) -> list[str]:
    lines = ["Latency and II: designed (docs/DESIGN.md table 9.3, as encoded in parkfx.config).  "
             "UNROLL = U chains U micro-rotations per clock (figure cordic_unroll): C = "
             "ceil(N / U) moves a core between the two columns."]
    if m is None:
        return lines
    observed = [c for c in CONFIG_ORDER
                if m.get(c, "latency_observed") is not None]
    if observed:
        same = [c for c in observed if (int(m.get(c, "latency_observed").value),
                                        int(m.get(c, "ii_observed").value))
                == (Config.from_name(c).latency, Config.from_name(c).ii)]
        if same == observed:
            which = f"for all {len(observed)} ({', '.join(observed)})"
        else:
            which = (f"for {', '.join(same) or 'none'} of {', '.join(observed)}; a cell says "
                     "where it observed others")
        lines[0] += ("  The RTL regression of this revision observed them "
                     f"{which} (results/tests/summary_vcs.csv).")
    if configs_with_area:
        camps = sorted({m.get(c.name, "area_total_cell_um2").row.split(",")[0]
                        for c in configs_with_area})
        lines.append("Areas: Design Compiler cell area, every core synthesised at the same "
                     "clock constraint with the same script (results/synth/synth_summary.csv, "
                     f"{' and '.join(camps)}).")
    if any(m.get(c, "achieved_period_ns") is not None for c in CONFIG_ORDER):
        lines.append("Clocks: smallest period of each core's ladder that closes after "
                     "synthesis (results/synth/achieved_clock*.csv) and, where drawn, after place "
                     "and route (results/pnr/achieved_clock.csv, campaign ladder), two different "
                     "stages.  'fails first': stage of the worst failing endpoints one ladder "
                     "step below (results/synth/critical_paths.csv; '=' joins ties); 'pre': "
                     "inputs into the first rotation register.  Throughput: derived from the "
                     "post-synthesis clock and the designed II.")
    spread = next((v for v in m.values if v.quantity == "achieved_period_spread_pct"), None)
    var = m.get("-", "variation_period_pct")
    if spread is not None and var is not None:
        clocks = [m.number(c, "achieved_period_ns") for c in CONFIG_ORDER]
        lo, hi = f"{min(clocks):.3f}", f"{max(clocks):.3f}"
        if float(spread.value) <= float(var.value):
            verdict = ("not larger than the largest spread among runs that should be equal, "
                       f"{var.value} % (results/synth/variation.csv): the clock does not "
                       "separate the five; the II does")
        else:
            verdict = (f"larger than the largest spread among runs that should be equal, "
                       f"{var.value} % (results/synth/variation.csv)")
        lines.append(f"Post-synthesis clocks {lo} to {hi} ns: a spread of {spread.value} %, "
                     f"{verdict}.")
    lines += m.notes
    lines.append("Every file read and its SHA-256: overview_inputs.csv; every number drawn: "
                 "overview_values.csv (both next to this figure).")
    return lines


def draw_overview(m: Measured | None = None):
    """The overview; m = None draws the design-only version (no file read)."""
    configs = {name: Config.from_name(name) for name in CELLS.values()}
    with_area = [c for c in configs.values() if m is not None
                 and m.get(c.name, "area_total_cell_um2") is not None
                 and all(m.get(c.name, col) is not None for col, _ in AREA_PARTS)]
    notes = [ln for para in _notes(m, with_area)
             for ln in textwrap.wrap(para, NOTE_WIDTH)]
    lines = {name: cell_lines(cfg, m) for name, cfg in configs.items()}
    row_h = 11.6 + LINE_H * max(len(v) for v in lines.values())
    chart_h = chart_height(m, with_area)
    head_h, grid_h = 13.6, 3 * row_h
    notes_h = 1.6 + 1.15 * len(notes) * 1.0 + 1.0
    height = head_h + grid_h + chart_h + notes_h
    fig, ax = sc.sheet(height)
    top = height - 0.8
    sc.title(ax, top, "park_core: five architectures at block level",
             "Rows: how cos and sin are made and used.  Columns: how the micro-rotations of one "
             "transform are scheduled.\nDrawn at the defaults (N = N_ITER = 14, LUT_BITS = 8, "
             "UNROLL = 1, HOLD_COEF = 1); module names as in the RTL.")

    head_y = height - 9.2
    for x, (title, sub) in zip(GRID_X, (
            ("folded: one stage reused C times", "II = C+1, in_ready = ¬busy"),
            ("pipelined: a new transform every cycle", "II = 1, in_ready = 1"))):
        text(ax, x + CELL_W / 2, head_y, title, size=sc.FS, weight="bold")
        text(ax, x + CELL_W / 2, head_y - 1.7, sub)

    grid_top = height - head_h
    for r, (family, label) in enumerate(ROW_LABELS):
        row_top = grid_top - r * row_h
        text(ax, 0.8, row_top - 1.0, label, ha="left", va="top", weight="bold")
        for col, x in enumerate(GRID_X):
            name = CELLS.get((family, col))
            if name is not None:
                _cell(ax, configs[name], x, row_top, row_h, lines[name])
            else:
                ax.add_patch(plt.Rectangle((x, row_top - row_h + 0.6), CELL_W, row_h - 0.6,
                                           facecolor=sc.SHARED_FILL, edgecolor=sc.NOTE_INK,
                                           linewidth=0.6, linestyle=(0, (2, 1.5)), zorder=0))
                text(ax, x + CELL_W / 2, row_top - row_h / 2,
                     "no micro-rotations, nothing to fold:\nthe LUT core reads both ROM copies\n"
                     "in one cycle and accepts every cycle", color=sc.NOTE_INK, style="italic")

    y = grid_top - grid_h - 1.0
    if with_area:
        y = _area_chart(ax, m, with_area, y - 0.6)
    sc.notes(ax, 0.8, y - 0.4, notes)
    return fig
