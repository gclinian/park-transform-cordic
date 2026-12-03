"""The five architectures of park_core side by side at block level.

Rows: how cos and sin are made and used (quarter-wave table and the four
multipliers of park_datapath; CORDIC coefficients and the same multipliers;
a CORDIC that rotates (x, y) itself, without multipliers).  Columns: how the
work of one transform is scheduled (one stage reused, II = C+1; or a new
transform every cycle, II = 1).  Each cell draws the core's blocks with
the module names of docs/DESIGN.md section 4 and its designed latency and
II (table 9.3, from parkfx.config).  The area at the common constraint, the
achieved clock, every stage that fails one ladder step below it with its
slack, the clock with the data-input paths untimed, and the derived
throughput are drawn only when fig_measured found them in results/synth and
results/pnr for the RTL of this revision; otherwise the figure says why
they are missing.  The area breakdown and the area comparisons at every
constraint are the figure architectures_area (fig_area.py).
"""
from __future__ import annotations

import textwrap

import matplotlib.pyplot as plt

import schematic as sc
from fig_measured import Measured, failing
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
NOTE_WIDTH = 118               # characters per note line at 7 pt on the 68-unit text width
CELL_WIDTH = 50                # characters per wrapped line inside a cell
ICON_TOP = 4.4                 # a folded engine's outline reaches this far above the signal line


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


def engine_icon(ax, cfg: Config, x0: float, y: float) -> dict:
    """Register structure of the engine at block level, inside its outline;
    returns the named boxes.  A folded engine: pre loads the rotation
    register, the one step reads it and feeds it back (the loop above), and
    post reads the same register in parallel with the step (rtl/
    trig_cordic_folded.sv: coef = cordic_post(rot, ...); park_rot_folded.sv:
    u <= rot_post(rot.x)) into the register after it."""
    if cfg.arch == "lut":
        b = _chain(ax, y, [("blk", x0 + 0.5, 4.6, "ROM ×2"), ("reg", x0 + 5.7, 0.8),
                           ("blk", x0 + 7.1, 3.6, "q map"), ("reg", x0 + 11.3, 0.8)])
        return {"rom": b[0], "l1": b[1], "qmap": b[2], "l2": b[3]}
    if cfg.folded:
        b = _chain(ax, y, [("blk", x0 + 0.4, 2.6, "pre"), ("reg", x0 + 3.6, 0.9),
                           ("blk", x0 + 10.0, 2.4, "post"), ("reg", x0 + 12.9, 0.9)])
        reg = b[1]
        tap_x, y_step, y_loop = reg.r + 0.7, y + 2.6, y + 4.1
        sc.dot(ax, tap_x, y)
        step = sc.block(ax, tap_x + 0.8, y_step - 1.0, 3.0, 2.0, "step")
        wire(ax, [(tap_x, y), (tap_x, y_step), step.left()])
        back_x = step.r + 0.6
        wire(ax, [step.right(), (back_x, y_step), (back_x, y_loop), (reg.cx, y_loop),
                  (reg.cx, reg.t)])
        return {"pre": b[0], "rot": reg, "step": step, "post": b[2], "out": b[3],
                "tap_x": tap_x}
    b = _chain(ax, y, [("blk", x0 + 0.3, 2.4, "pre"), ("reg", x0 + 3.1, 0.8),
                       ("blk", x0 + 4.3, 2.4, "step"), ("reg", x0 + 7.1, 0.8), ("dots", x0 + 9.1),
                       ("reg", x0 + 10.3, 0.8), ("blk", x0 + 11.5, 2.6, "post"),
                       ("reg", x0 + 14.5, 0.8)])
    return {"pre": b[0], "step": b[2], "post": b[6]}


def _cell(ax, cfg: Config, x0: float, top: float, row_h: float, lines: list[str]):
    checked_plan(cfg)
    ax.add_patch(plt.Rectangle((x0, top - row_h + 0.6), CELL_W, row_h - 0.6, facecolor="none",
                               edgecolor=sc.NOTE_INK, linewidth=0.6, zorder=0))
    latency, ii = cycle_formulas(cfg)
    text(ax, x0 + 0.6, top - 1.4, cfg.name, size=sc.FS, ha="left", weight="bold")
    text(ax, x0 + CELL_W - 0.6, top - 1.4,
         f"ARCH {cfg.arch_code}:  latency {latency},  II {ii}", ha="right")

    y = top - 3.0 - ICON_TOP
    wire(ax, [(x0 + 0.4, y), (x0 + 2.2, y)])
    up = ICON_TOP if cfg.folded else 2.5
    engine = sc.block(ax, x0 + 2.2, y - 2.5, 15.6, 2.5 + up, zorder=1)
    engine_icon(ax, cfg, engine.l, y)
    text(ax, engine.cx, engine.b - 0.4, ENGINE[cfg.arch], va="top", style="italic")
    if cfg.has_datapath:
        dp = sc.block(ax, x0 + 19.8, y - 2.5, 6.0, 5.0, "4 mult.\n16 × 18")
        wire(ax, [(engine.r, y), dp.left()])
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
    """Text under a cell's diagram: the design lines, then the measured ones."""
    regs = f"registers declared in the RTL: {register_bits(cfg)['total_b']:,} b"
    if not cfg.has_datapath:
        regs += f", idle u_dp {DATAPATH_BITS} b"
    lines = [design_line(cfg), regs]
    if m is not None:
        lines += measured_lines(cfg, m) or ["area, clock: none for this RTL (notes below)"]
    return lines


# Pipeline stages of results/synth/critical_paths.csv (the endpoint of a
# failing path, by register name; syn/parse_reports.STAGES) in the words of
# the figures.  A path into the rotation registers starts at an input (pre)
# or at a register (the rotation chain); the two are told apart by their path
# class when the rotation registers are the only stage that fails.
STAGE_WORDS = {"mult": "multipliers", "dp_sum": "datapath sums", "lut_rom": "θ → ROM read",
               "coef": "coefficient register", "rotation": "rotation registers",
               "engine_ctrl": "engine control", "rot_rotation": "rotation registers",
               "rot_out": "output register", "rot_ctrl": "rotator control",
               "output": "output port"}
ROTATION_STAGES = ("rotation", "rot_rotation")
CLASS_WORDS = (("in2reg_slack_at_first_fail_ns", "inputs → pre"),
               ("reg2reg_slack_at_first_fail_ns", "rotation chain"))


def _minus(slack: str) -> str:
    return slack.replace("-", "−")


def failing_parts(m: Measured, name: str) -> list[tuple[str, str]]:
    """(words, slack) of every stage that fails one ladder step below the
    achieved clock, worst first (failing_stages_at_first_fail).  When the
    rotation registers are the only failing stage, they are split into the
    path from the inputs through pre and the rotation chain, each listed
    when its class fails (a slack of -0.000 fails by less than 0.5 ps)."""
    stages = m.get(name, "failing_stages_at_first_fail")
    if stages is None or not stages.value:
        return []
    parts = [item.rsplit(":", 1) for item in stages.value.split()]
    out = []
    for key, slack in parts:
        classes = [(words, m.get(name, col)) for col, words in CLASS_WORDS]
        if (key in ROTATION_STAGES and len(parts) == 1
                and all(v is not None and v.value for _, v in classes)):
            split = [(float(v.value), words, v.value) for words, v in classes if failing(v.value)]
            out += [(words, value) for _, words, value in sorted(split)]
        else:
            out.append((STAGE_WORDS.get(key, key), slack))
    return out


def failing_lines(m: Measured, name: str) -> list[str]:
    parts = failing_parts(m, name)
    if not parts:
        return []
    fail = float(m.get(name, "first_fail_below_ns").value)
    items = [f"{words} {_minus(slack)}" for words, slack in parts]
    items[-1] += " ns"
    lines, line = [], f"   at {fail:.3f} ns fail: {items[0]}"
    for item in items[1:]:                     # break between stages, not inside one
        if len(line) + 2 + len(item) <= CELL_WIDTH:
            line += f", {item}"
        else:
            lines.append(line + ",")
            line = f"   {item}"
    return lines + [line]


def measured_lines(cfg: Config, m: Measured) -> list[str]:
    """Measured (and derived) numbers of one cell; their stage and conditions
    are in the notes under the grid."""
    out = []
    lat, ii = m.get(cfg.name, "latency_observed"), m.get(cfg.name, "ii_observed")
    if lat is not None and (int(lat.value), int(ii.value)) != (cfg.latency, cfg.ii):
        out.append(f"RTL simulation observed latency {lat.value}, II {ii.value}")
    area, period = m.get(cfg.name, "area_total_cell_um2"), m.get(cfg.name, "period_constraint_ns")
    syn, route = m.get(cfg.name, "achieved_period_ns"), m.get(cfg.name, "postroute_period_ns")
    parts = []
    if area is not None:
        met = "" if m.get(cfg.name, "timing_met").value == "yes" else " (not met)"
        parts.append(f"area {float(area.value):,.0f} µm² at {period.value} ns{met}")
    if syn is not None:
        parts.append(f"clock {float(syn.value):.3f} ns")
    if parts:
        out.append(", ".join(parts))
    if syn is not None:
        out += failing_lines(m, cfg.name)
    untimed = m.get(cfg.name, "achieved_period_inputs_untimed_ns")
    if untimed is not None:
        out.append(f"   data-input paths untimed: clock {float(untimed.value):.3f} ns")
    if route is not None:
        span = m.get(cfg.name, "postroute_period_range_ns")
        lo, _, hi = span.value.partition("..") if span is not None else ("", "", "")
        noise = (f" ({float(lo):.1f}–{float(hi):.1f} within tool noise)"
                 if span is not None and float(lo) != float(hi) else "")
        out.append(f"clock {float(route.value):.3f} ns post-route{noise}")
    tput = m.get(cfg.name, "throughput_mtps")
    if tput is not None:
        out.append(f"{tput.value} M transforms/s = 1 / ({float(syn.value):.3f} ns × II {cfg.ii})")
    return out


def clock_line(m: Measured) -> str | None:
    """The clocks of the five against the synthesis variation of the clock."""
    spread = m.get(" ".join(CONFIG_ORDER), "achieved_period_spread_pct")
    if spread is None:
        return None
    clocks = [m.number(c, "achieved_period_ns") for c in CONFIG_ORDER]
    steps = m.get(" ".join(CONFIG_ORDER), "achieved_period_ladder_steps")
    span = f"{spread.value} %"
    if steps is not None:
        span += f", {steps.value} ladder {steps.unit}"
    line = f"Post-synthesis clocks {min(clocks):.3f} to {max(clocks):.3f} ns ({span})."
    verdict = m.get(" ".join(CONFIG_ORDER), "achieved_period_spread_against_variation")
    var = m.variation_period
    if verdict is None or var is None:
        return line
    runs = f"{var['members']} runs" if var.get("members") else "runs"
    span = (f"{var['min_config']} {var['min']:.3f} to {var['max_config']} {var['max']:.3f} ns, "
            "results/synth/variation.csv")
    if verdict.value == "within":
        return line + (f"  {runs.capitalize()} limited by the identical multiplier stage span as much "
                       f"({span}): at this ladder's resolution the clock does not separate the "
                       "five; their throughput differs by the II.")
    return line + f"  That is more than {runs} limited by the identical multiplier stage span ({span})."


def notes(m: Measured | None) -> list[str]:
    unroll = ("UNROLL = U chains U micro-rotations per clock (figure cordic_unroll): a folded "
              "core's II becomes C+1 with C = ceil(N / U); a pipeline keeps II 1 with U "
              "micro-rotations between two registers.")
    seen = ""
    observed = [c for c in CONFIG_ORDER if m is not None and m.get(c, "latency_observed")]
    if observed:
        same = [c for c in observed if (int(m.get(c, "latency_observed").value),
                                        int(m.get(c, "ii_observed").value))
                == (Config.from_name(c).latency, Config.from_name(c).ii)]
        if same == observed == list(CONFIG_ORDER):
            which = "for all five"
        elif same == observed:
            which = f"for {', '.join(observed)}"
        else:
            which = (f"for {', '.join(same) or 'none'} of {', '.join(observed)}; a cell says "
                     "where it observed others")
        seen = (f"; the RTL regression of this revision observed them {which} "
                "(results/tests/summary_vcs.csv)")
    lines = [f"Latency and II: designed (docs/DESIGN.md table 9.3){seen}.  {unroll}"]
    if m is None:
        return lines
    if any(m.get(c, "area_total_cell_um2") or m.get(c, "achieved_period_ns")
           for c in CONFIG_ORDER):
        stage = m.get("-", "timing_stage")
        io = m.get("-", "io_delay_fraction")
        cond = "Area and clock: " + (stage.value if stage is not None else "post-synthesis")
        if io is not None:
            cond += f"; input and output delay {io.value} × period (results/synth/flow_record.txt)"
        lines.append(cond + ".")
        rest = f" ({1 - float(io.value):.2f} of the period)" if io is not None else ""
        lines.append("Area: cell area at the common constraint (by part and at every constraint: "
                     "figure architectures_area).  Clock: smallest ladder period that closes.  'at "
                     "X ns fail': slack of each stage failing one ladder step below, worst first "
                     f"(−0.000: by less than 0.5 ps); inputs → pre: from the data inputs{rest}, "
                     "rotation chain: from a rotation register, into the rotation registers.  "
                     "'data-input paths untimed': the same flow with every path from a data input "
                     "declared false (results/synth).")
    clock = clock_line(m)
    if clock:
        lines.append(clock)
    lines += m.notes
    lines.append("Every file read with its SHA-256: overview_inputs.csv; every number drawn: "
                 "overview_values.csv.")
    return lines


def draw_overview(m: Measured | None = None):
    """The overview; m = None draws the design-only version (no file read)."""
    configs = {name: Config.from_name(name) for name in CELLS.values()}
    note_lines = [ln for para in notes(m) for ln in textwrap.wrap(para, NOTE_WIDTH)]
    lines = {name: cell_lines(cfg, m) for name, cfg in configs.items()}
    row_h = 3.0 + ICON_TOP + 4.3 + LINE_H * max(len(v) for v in lines.values()) + 1.0
    head_h, grid_h = 11.6, 3 * row_h
    notes_h = 1.4 + LINE_H * len(note_lines) + 0.8
    height = head_h + grid_h + notes_h
    fig, ax = sc.sheet(height)
    top = height - 0.8
    sc.title(ax, top, "park_core: five architectures at block level",
             "Rows: how cos and sin are made and used.  Columns: how the micro-rotations of one "
             "transform are scheduled.\nDrawn at the defaults (N = N_ITER = 14, LUT_BITS = 8, "
             "UNROLL = 1, HOLD_COEF = 1); module names as in the RTL.")

    head_y = height - 7.9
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

    sc.notes(ax, 0.8, grid_top - grid_h - 0.8, note_lines)
    return fig
