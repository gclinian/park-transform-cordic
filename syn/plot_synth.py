#!/usr/bin/env python3
"""Figures of the synthesis results, drawn from the CSV files in results/synth/.

  area_common.png          cell area of every UNROLL = 1 row at the common clock,
                           stacked by cell class and by block
  area_vs_period.png       cell area against the clock constraint: lut256, fold14,
                           pipe14 and their rotator counterparts rfold14, rpipe14
  area_vs_period_all.png   the same for every UNROLL = 1 row, one panel per architecture
  critical_paths.png       what fails first one ladder step below the achieved clock
                           (worst failing slack per stage), and the rotators without
                           their input paths
  unroll.png               achieved period, time per transform and area against
                           UNROLL for the four CORDIC kinds at N = 14
  pareto.png               area against time per transform of all 43 configurations
                           at their achieved clocks, with the Pareto front
  hold.png                 fold14 and rfold14 with HOLD_COEF = 1 and 0
  scaling.png              area against N_ITER at the common clock, CORDIC and rotator cores

Colours follow the architecture: an architecture takes the categorical slot
of its ARCH code (LUT blue, folded CORDIC orange, pipelined CORDIC aqua,
folded rotator yellow, pipelined rotator magenta), as in the cycle and robot
figures.  Every figure states the stage of its timing numbers.
"""

from __future__ import annotations

import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
RESULTS_DIR = REPO_ROOT / "results" / "synth"

# Categorical slots in fixed order (reference light-mode palette), text inks.
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
TEXT = "#191919"
TEXT_MUTED = "#666666"
GRID = "#e6e6e6"
AXIS = "#c2c2c2"
SURFACE = "#ffffff"
ARCHS = ("lut", "fold", "pipe", "rfold", "rpipe")
ARCH_COLOR = {a: SERIES[i] for i, a in enumerate(ARCHS)}          # slot = ARCH code
ARCH_MARKER = {"lut": "o", "fold": "s", "pipe": "D", "rfold": "^", "rpipe": "v"}
FAMILY_TITLE = {"lut": "Quarter-wave LUT", "fold": "Folded CORDIC", "pipe": "Pipelined CORDIC",
                "rfold": "Folded rotator", "rpipe": "Pipelined rotator"}
STAGE = "post-synthesis, pre-layout, ss0p95v125c, ideal clock"
DPI = 150


def load(name: str) -> list[dict]:
    with open(RESULTS_DIR / name) as fh:
        return list(csv.DictReader(fh))


def style_axes(ax, grid: str = "both") -> None:
    ax.set_facecolor(SURFACE)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(AXIS)
    ax.tick_params(colors=TEXT_MUTED, labelcolor=TEXT, length=0, labelsize=9)
    if grid:
        ax.grid(True, axis=grid, color=GRID, linewidth=1)
    ax.set_axisbelow(True)


def thousands(ax, axis: str = "y") -> None:
    fmt = matplotlib.ticker.StrMethodFormatter("{x:,.0f}")
    (ax.yaxis if axis == "y" else ax.xaxis).set_major_formatter(fmt)


def log_axis(ax, axis: str, ticks: list[float]) -> None:
    """A log-scale axis with plain-number ticks at ``ticks`` (inside the data range)."""
    getattr(ax, f"set_{axis}scale")("log")
    lo, hi = getattr(ax, f"get_{axis}lim")()
    target = ax.xaxis if axis == "x" else ax.yaxis
    target.set_major_locator(matplotlib.ticker.FixedLocator([v for v in ticks if lo <= v <= hi]))
    target.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:g}"))
    target.set_minor_formatter(matplotlib.ticker.NullFormatter())


def end_labels(ax, items: list[tuple[float, float, str]], gap: float = 0.045) -> None:
    """Direct labels right of each series' last point, nudged apart vertically
    (gap in axes fraction) so that they do not overlap."""
    to_axes = ax.transData + ax.transAxes.inverted()
    height_pt = ax.bbox.height * 72 / ax.figure.dpi
    last = -1.0
    for x, y, text in sorted(items, key=lambda it: to_axes.transform((it[0], it[1]))[1]):
        actual = to_axes.transform((x, y))[1]
        target = max(actual, last + gap)
        last = target
        ax.annotate(text, (x, y), xytext=(8, (target - actual) * height_pt), textcoords="offset points",
                    va="center", fontsize=8.5, color=TEXT, annotation_clip=False)


TIME_TICKS = [0.5, 1, 2, 5, 10, 20, 50, 100, 200]


def save(fig, name: str) -> None:
    """PNG without a software tag, so reruns are byte-identical."""
    fig.savefig(RESULTS_DIR / name, dpi=DPI, facecolor=SURFACE, metadata={"Software": None})
    plt.close(fig)


def common_period() -> str:
    return {r["campaign"]: r for r in load("campaigns.csv")}["common"]["common_period_ns"]


def family_order(row: dict) -> tuple[int, int]:
    return (ARCHS.index(row["arch"]), int(row.get("precision") or row.get("lut_bits") or row.get("n_iter")))


# ---------------------------------------------------------------------------
def plot_area_common() -> None:
    rows = sorted(load("area_common.csv"), key=family_order, reverse=True)
    period = common_period()
    names = [r["config"] + ("  (default)" if r["role"] == "default" else "") for r in rows]
    y = range(len(rows))

    def dp_rest(r):
        return float(r["area_datapath_um2"]) - float(r["area_multipliers_um2"] or 0)
    panels = [
        ("By cell class", [("Combinational (excl. buf/inv)", lambda r: float(r["area_comb_excl_bufinv_um2"])),
                           ("Buffers / inverters", lambda r: float(r["area_bufinv_um2"])),
                           ("Sequential (flip-flops)", lambda r: float(r["area_seq_um2"]))]),
        ("By block", [("Four 16 x 18 multipliers (cells of u_dp feeding its product registers)",
                       lambda r: float(r["area_multipliers_um2"] or 0)),
                      ("Rest of datapath u_dp (sums, rounding, registers)", dp_rest),
                      ("Trig engine u_trig (excl. ROM)", lambda r: float(r["area_engine_um2"] or 0)),
                      ("Sine ROMs u_rom_a + u_rom_b", lambda r: float(r["area_table_um2"] or 0)),
                      ("Rotator u_rot", lambda r: float(r["area_rotator_um2"] or 0)),
                      ("Top level", lambda r: float(r["area_remainder_um2"] or 0))]),
    ]
    fig, axes = plt.subplots(1, 2, figsize=(14, 10), sharey=True, facecolor=SURFACE)
    for ax, (title, segments) in zip(axes, panels):
        style_axes(ax, "x")
        left = [0.0] * len(rows)
        for color, (label, value) in zip(SERIES, segments):
            width = [value(r) for r in rows]
            # A white edge leaves the 2 px surface gap between stacked segments.
            ax.barh(y, width, left=left, height=0.64, color=color, label=label,
                    edgecolor=SURFACE, linewidth=1.5)
            left = [a + b for a, b in zip(left, width)]
        for yi, total in zip(y, left):
            ax.text(total + 400, yi, f"{total:,.0f}", va="center", fontsize=8, color=TEXT_MUTED)
        ax.set_title(title, loc="left", color=TEXT, fontsize=11)
        ax.set_xlabel("Cell area (um$^2$)", color=TEXT)
        ax.set_xlim(0, max(left) * 1.14)
        thousands(ax, "x")
        ax.legend(loc="upper left", bbox_to_anchor=(0, -0.06), ncol=2, frameon=False,
                  fontsize=8.5, labelcolor=TEXT)
    axes[0].set_yticks(list(y))
    axes[0].set_yticklabels(names, fontsize=9)
    fig.suptitle(f"park_core cell area of every UNROLL = 1 configuration at the common clock "
                 f"({float(period):.3f} ns); measured, {STAGE}", x=0.01, ha="left", color=TEXT, fontsize=11)
    fig.tight_layout()
    save(fig, "area_common.png")


def ladder(summary: list[dict], config: str) -> list[dict]:
    """The ladder runs of a configuration: the sweep's, else the extension's."""
    for campaign in ("sweep", "extension", "hold", "inputs"):
        rows = [r for r in summary if r["campaign"] == campaign and r["config"] == config]
        if rows:
            return sorted(rows, key=lambda r: float(r["period_constraint_ns"]))
    return []


def draw_series(ax, summary, achieved, config, color, label) -> None:
    rows = ladder(summary, config)
    xs = [float(r["period_constraint_ns"]) for r in rows]
    ys = [float(r["area_total_cell_um2"]) for r in rows]
    met = [r["met"] == "yes" for r in rows]
    ax.plot(xs, ys, color=color, linewidth=2, solid_capstyle="round", label=label, zorder=2)
    ax.scatter([x for x, m in zip(xs, met) if m], [v for v, m in zip(ys, met) if m],
               s=36, color=color, edgecolor=SURFACE, linewidth=1.5, zorder=3)
    ax.scatter([x for x, m in zip(xs, met) if not m], [v for v, m in zip(ys, met) if not m],
               s=36, facecolor=SURFACE, edgecolor=color, linewidth=1.5, zorder=3)
    a = achieved.get(config)
    if a and a["achieved_period_ns"]:
        ax.scatter([float(a["achieved_period_ns"])], [float(a["area_at_achieved_um2"])], s=130,
                   facecolor="none", edgecolor=TEXT, linewidth=1.2, zorder=4)


def achieved_all() -> dict[str, dict]:
    return {r["config"]: r for name in ("achieved_clock.csv", "achieved_clock_extension.csv",
                                        "achieved_clock_ablation.csv") for r in load(name)}


def plot_area_vs_period(summary: list[dict]) -> None:
    achieved = achieved_all()
    period = float(common_period())
    fig, ax = plt.subplots(figsize=(9, 5.6), facecolor=SURFACE)
    style_axes(ax)
    ax.axvline(period, color=TEXT_MUTED, linewidth=1, zorder=1)
    ax.annotate(f"common clock {period:.3f} ns", (period, 1.0), xycoords=("data", "axes fraction"),
                xytext=(4, -12), textcoords="offset points", fontsize=8, color=TEXT_MUTED)
    for config in ("lut256", "fold14", "pipe14", "rfold14", "rpipe14"):
        arch = config.rstrip("0123456789")
        draw_series(ax, summary, achieved, config, ARCH_COLOR[arch], f"{config} ({FAMILY_TITLE[arch].lower()})")
    ax.set_xlabel("Clock period constraint (ns)", color=TEXT)
    ax.set_ylabel("Total cell area (um$^2$)", color=TEXT)
    thousands(ax)
    ax.set_title("Area against clock constraint (measured)\nfilled = timing met, hollow = violated, "
                 f"ring = achieved period; {STAGE}", loc="left", color=TEXT, fontsize=10)
    ax.legend(frameon=False, labelcolor=TEXT, fontsize=9)
    fig.tight_layout()
    save(fig, "area_vs_period.png")


def plot_area_vs_period_all(summary: list[dict]) -> None:
    achieved = achieved_all()
    area = load("area_common.csv")
    fig, axes = plt.subplots(1, 5, figsize=(22, 5), facecolor=SURFACE)
    for ax, arch in zip(axes, ARCHS):
        style_axes(ax)
        configs = sorted((r for r in area if r["arch"] == arch), key=family_order)
        for color, row in zip(SERIES, configs):
            label = row["config"] + (" (default)" if row["role"] == "default" else "")
            draw_series(ax, summary, achieved, row["config"], color, label)
        ax.set_title(FAMILY_TITLE[arch], loc="left", color=TEXT, fontsize=11)
        ax.set_xlabel("Clock period constraint (ns)", color=TEXT)
        thousands(ax)
        ax.legend(frameon=False, fontsize=8, labelcolor=TEXT)
    axes[0].set_ylabel("Total cell area (um$^2$)", color=TEXT)
    fig.suptitle("Area against clock constraint, every UNROLL = 1 configuration (measured; filled = met, "
                 f"hollow = violated, ring = achieved period); each panel has its own scale; {STAGE}",
                 x=0.01, ha="left", color=TEXT, fontsize=10)
    fig.tight_layout()
    save(fig, "area_vs_period_all.png")


# Stage groups of the first-fail figure (parse_reports.STAGES; the rotators'
# rotation registers split by path class), with their colour slots.
FAIL_GROUPS = (("mult", "Multiplier stage (u_dp products)"),
               ("dp_sum", "Datapath sum stage and control"),
               ("lut_rom", "LUT ROM read (theta to L1)"),
               ("rotation", "Engine rotation chain"),
               ("rot_in", "Rotator input path (in2reg)"),
               ("rot_chain", "Rotator chain (reg2reg)"),
               ("other", "Other stage"))


def first_fail_points(r: dict) -> dict[str, float]:
    """Worst failing slack (ns) per stage group at the first failing period."""
    out: dict[str, float] = {}
    for item in r["failing_stages_at_first_fail"].split():
        key, slack = item.rsplit(":", 1)
        if key == "rot_rotation":
            for cls, group in (("in2reg", "rot_in"), ("reg2reg", "rot_chain")):
                value = r[f"{cls}_slack_at_first_fail_ns"]
                if value and value.startswith("-"):
                    out[group] = float(value)
        else:
            group = key if key in dict(FAIL_GROUPS) else "other"
            out[group] = min(out.get(group, 0.0), float(slack))
    return out


def plot_critical_paths() -> None:
    rows = [r for r in load("critical_paths.csv") if r["clock"] == "achieved" and r["unroll"] in ("", "1")
            and r["first_fail_below_ns"] and r["config"] not in ("fold14-hold0", "rfold14-hold0")]
    rows.sort(key=lambda r: family_order({"arch": r["arch"], "precision": "".join(ch for ch in r["config"] if ch.isdigit())}),
              reverse=True)
    ablation = load("inputs_ablation.csv") if (RESULTS_DIR / "inputs_ablation.csv").exists() else []
    fig, (ax, ax2) = plt.subplots(1, 2, figsize=(14, 9.5), facecolor=SURFACE,
                                  gridspec_kw={"width_ratios": [3.2, 1]})
    style_axes(ax, "x")
    colors = {g: SERIES[i] for i, (g, _) in enumerate(FAIL_GROUPS)}
    used = set()
    for y, r in enumerate(rows):
        pts = first_fail_points(r)
        worst = min(pts.values()) if pts else 0.0
        # The tie band: stages within 5 ps of the worst fail first together.
        ax.plot([worst * 1000, worst * 1000 + 5], [y, y], color=GRID, linewidth=7, solid_capstyle="butt", zorder=1)
        for g, v in pts.items():
            ax.scatter([v * 1000], [y], s=55, color=colors[g], edgecolor=SURFACE, linewidth=1.2, zorder=3,
                       label=dict(FAIL_GROUPS)[g] if g not in used else None)
            used.add(g)
    ax.axvline(0, color=AXIS, linewidth=1)
    ax.set_yticks(range(len(rows)))
    ax.set_yticklabels([f"{r['config']}  ({r['period_constraint_ns']} -> {r['first_fail_below_ns']} ns)" for r in rows],
                       fontsize=8.5)
    ax.set_xlabel("Worst failing slack at the first failing period (ps; left = fails worst)", color=TEXT)
    ax.set_title("What fails one ladder step below the achieved period (measured)\n"
                 "grey band: within 5 ps of the worst stage, a tie; labels: achieved -> first failing period",
                 loc="left", color=TEXT, fontsize=10)
    ax.legend(frameon=False, fontsize=8.5, labelcolor=TEXT, loc="lower left")
    style_axes(ax2, "y")
    if ablation:
        names = [r["config"] for r in ablation]
        xs = range(len(names))
        con = [float(r["achieved_period_inputs_constrained_ns"]) for r in ablation]
        free = [float(r["achieved_period_inputs_false_ns"]) for r in ablation]
        ax2.bar([x - 0.2 for x in xs], con, width=0.36, color=TEXT_MUTED, edgecolor=SURFACE,
                label="input paths constrained")
        ax2.bar([x + 0.2 for x in xs], free, width=0.36, color=SERIES[6], edgecolor=SURFACE,
                label="input paths false (ablation)")
        for x, a, b in zip(xs, con, free):
            ax2.text(x - 0.2, a + 0.03, f"{a:.2f}", ha="center", fontsize=8, color=TEXT_MUTED)
            ax2.text(x + 0.2, b + 0.03, f"{b:.2f}", ha="center", fontsize=8, color=TEXT_MUTED)
        ax2.set_xticks(list(xs))
        ax2.set_xticklabels(names)
        ax2.set_ylim(0, max(con) * 1.3)
        ax2.set_ylabel("Achieved period (ns)", color=TEXT)
        ax2.set_title("Rotators without their input paths", loc="left", color=TEXT, fontsize=10)
        ax2.legend(frameon=False, fontsize=8.5, labelcolor=TEXT, loc="upper right")
    fig.suptitle(f"Clock limits of the UNROLL = 1 configurations; {STAGE}", x=0.01, ha="left", color=TEXT,
                 fontsize=10.5)
    fig.tight_layout()
    save(fig, "critical_paths.png")


def plot_unroll() -> None:
    rows = load("unroll.csv")
    panels = (("achieved_period_ns", "Achieved clock period (ns)"),
              ("time_per_transform_ns", "Time per transform = II x period (ns)"),
              ("area_um2", "Cell area at the achieved clock (um$^2$)"))
    fig, axes = plt.subplots(1, 3, figsize=(16, 5.2), facecolor=SURFACE)
    for ax, (col, title) in zip(axes, panels):
        style_axes(ax)
        ends = []
        for kind in ("fold", "pipe", "rfold", "rpipe"):
            pts = sorted((int(r["unroll"]), float(r[col]), r) for r in rows if r["kind"] == kind)
            if not pts:
                continue
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            ax.plot(xs, ys, color=ARCH_COLOR[kind], linewidth=2, marker=ARCH_MARKER[kind], markersize=8,
                    markeredgecolor=SURFACE, markeredgewidth=1.5, label=f"{kind}14u<U>", zorder=3)
            if col == "time_per_transform_ns":
                ring = [p for p in pts if p[2]["within_variation_of_fastest"]]
                ax.scatter([p[0] for p in ring], [p[1] for p in ring], s=180, facecolor="none", edgecolor=TEXT,
                           linewidth=1.2, zorder=4)
            ends.append((xs[-1], ys[-1], kind))
        ax.set_xscale("log", base=2)
        ax.set_xticks([1, 2, 4, 7, 14])
        ax.get_xaxis().set_major_formatter(matplotlib.ticker.ScalarFormatter())
        ax.minorticks_off()
        ax.set_xlim(0.85, 22)
        ax.set_xlabel("UNROLL (micro-rotations per clock), N = 14", color=TEXT)
        ax.set_title(title, loc="left", color=TEXT, fontsize=10.5)
        if col == "area_um2":
            thousands(ax)
        if col == "time_per_transform_ns":
            log_axis(ax, "y", TIME_TICKS)
        end_labels(ax, ends)
    axes[0].legend(frameon=False, fontsize=8.5, labelcolor=TEXT)
    fig.suptitle("Unfolding the micro-rotations: each configuration at its own achieved clock (measured "
                 f"periods and areas; II from the regression); {STAGE}\nrings: the fastest transform of each kind "
                 "and the rows within synthesis variation of it (README section 4)",
                 x=0.01, ha="left", color=TEXT, fontsize=10)
    fig.tight_layout()
    save(fig, "unroll.png")


def plot_pareto() -> None:
    rows = load("performance.csv")
    fig, ax = plt.subplots(figsize=(11, 6.8), facecolor=SURFACE)
    style_axes(ax)
    for arch in ARCHS:
        pts = [r for r in rows if r["arch"] == arch]
        ax.scatter([float(r["time_per_transform_ns"]) for r in pts], [float(r["area_um2"]) for r in pts],
                   s=60, marker=ARCH_MARKER[arch], color=ARCH_COLOR[arch], edgecolor=SURFACE, linewidth=1.5,
                   label=FAMILY_TITLE[arch], zorder=3)
    front = sorted((float(r["time_per_transform_ns"]), float(r["area_um2"]), r["config"])
                   for r in rows if r["pareto"] == "yes")
    xs, ys = [], []
    for i, (t, a, _) in enumerate(front):
        if i:
            xs.append(t)
            ys.append(front[i - 1][1])
        xs.append(t)
        ys.append(a)
    ax.plot(xs, ys, color=TEXT, linewidth=1.2, linestyle="--", zorder=2, label="Pareto front (area, time)")
    # Labels below the front, where no point lies (nothing is smaller at equal
    # or shorter time), each tied to its point by a leader line.
    for i, (t, a, name) in enumerate(front):
        ax.annotate(name, (t, a), xytext=(0, -26 - 10 * (i % 2)), textcoords="offset points", fontsize=8.5,
                    color=TEXT, ha="center", va="top",
                    arrowprops={"arrowstyle": "-", "color": TEXT_MUTED, "linewidth": 0.8, "shrinkA": 0, "shrinkB": 4})
    log_axis(ax, "x", TIME_TICKS)
    ax.set_xlabel("Time per transform at full rate = II x achieved period (ns, log scale)", color=TEXT)
    ax.set_ylabel("Cell area at the achieved clock (um$^2$)", color=TEXT)
    thousands(ax)
    areas = [float(r["area_um2"]) for r in rows]
    ax.set_ylim(min(areas) - 0.12 * (max(areas) - min(areas)), max(areas) + 0.04 * (max(areas) - min(areas)))
    ax.set_title(f"All {len(rows)} configurations at their own achieved clock (measured area and period; "
                 f"II from the regression)\n{STAGE}; lower left is better\nlabelled points are on the front "
                 "(exact comparison; the README names the ties within synthesis variation)",
                 loc="left", color=TEXT, fontsize=10)
    ax.legend(frameon=False, fontsize=9, labelcolor=TEXT, loc="upper right")
    fig.tight_layout()
    save(fig, "pareto.png")


def plot_hold() -> None:
    rows = load("hold.csv")
    configs = [c for c in ("fold14", "rfold14") if any(r["config"] == c for r in rows)]
    fig, axes = plt.subplots(1, len(configs), figsize=(7.5 * len(configs), 5.6), facecolor=SURFACE)
    for ax, config in zip(list(axes) if len(configs) > 1 else [axes], configs):
        style_axes(ax, "y")
        rs = sorted((r for r in rows if r["config"] == config),
                    key=lambda r: (float(r["period_constraint_ns"]), -int(r["hold_coef"])))
        xs, labels = [], []
        for i, r in enumerate(rs):
            group = sorted({x["period_constraint_ns"] for x in rs}, key=float).index(r["period_constraint_ns"])
            xs.append(group * 2.6 + (0 if r["hold_coef"] == "1" else 1))
            labels.append(f"HOLD_COEF = {r['hold_coef']}\n{float(r['period_constraint_ns']):.3f} ns"
                          + ("" if r["met"] == "yes" else "\n(not met)"))
        bottom = [0.0] * len(rs)
        for color, (label, col) in zip(SERIES, (("Combinational (excl. buf/inv)", "area_comb_excl_bufinv_um2"),
                                                ("Buffers / inverters", "area_bufinv_um2"),
                                                ("Sequential", "area_seq_um2"))):
            vals = [float(r[col]) for r in rs]
            ax.bar(xs, vals, bottom=bottom, color=color, width=0.85, label=label, edgecolor=SURFACE, linewidth=1.5)
            bottom = [a + b for a, b in zip(bottom, vals)]
        for x, total in zip(xs, bottom):
            ax.text(x, total * 1.01, f"{total:,.0f}", ha="center", fontsize=8.5, color=TEXT_MUTED)
        ax.set_xticks(xs)
        ax.set_xticklabels(labels, fontsize=8)
        ax.set_title(f"{config}: HOLD_COEF = 1 and 0 at the same constraints", loc="left", color=TEXT, fontsize=10)
        ax.set_ylim(0, max(bottom) * 1.12)
        thousands(ax)
        ax.set_ylabel("Cell area (um$^2$)", color=TEXT)
        ax.legend(frameon=False, fontsize=8, labelcolor=TEXT, loc="upper center", bbox_to_anchor=(0.5, -0.2),
                  ncol=3)
    fig.suptitle("Coefficient hold of the folded cores: area at the common clock and at each variant's achieved "
                 f"clock (measured); {STAGE}", x=0.01, ha="left", color=TEXT, fontsize=10)
    fig.tight_layout()
    save(fig, "hold.png")


def plot_scaling() -> None:
    rows = load("area_common.csv")
    fig, ax = plt.subplots(figsize=(9, 5.4), facecolor=SURFACE)
    style_axes(ax)
    ends = []
    for arch in ("fold", "pipe", "rfold", "rpipe"):
        pts = sorted((int(r["precision"]), float(r["area_total_cell_um2"])) for r in rows if r["arch"] == arch)
        if not pts:
            continue
        ax.plot([p[0] for p in pts], [p[1] for p in pts], color=ARCH_COLOR[arch], linewidth=2,
                marker=ARCH_MARKER[arch], markersize=8, markeredgecolor=SURFACE, markeredgewidth=1.5,
                label=FAMILY_TITLE[arch])
        ends.append((pts[-1][0], pts[-1][1], arch))
    end_labels(ax, ends)
    ax.set_xlabel("N_ITER (micro-rotations)", color=TEXT)
    ax.set_ylabel("Total cell area (um$^2$)", color=TEXT)
    thousands(ax)
    ax.set_title(f"Area against N_ITER at the common clock ({float(common_period()):.3f} ns; measured; "
                 f"{STAGE})\nfolding keeps one stage, pipelining adds one per micro-rotation",
                 loc="left", color=TEXT, fontsize=10)
    ax.legend(frameon=False, fontsize=9, labelcolor=TEXT)
    fig.tight_layout()
    save(fig, "scaling.png")


def main() -> None:
    summary = load("synth_summary.csv")
    plot_area_common()
    plot_area_vs_period(summary)
    plot_area_vs_period_all(summary)
    plot_critical_paths()
    plot_unroll()
    plot_pareto()
    plot_hold()
    plot_scaling()
    print(f"figures written to {RESULTS_DIR}/")


if __name__ == "__main__":
    main()
