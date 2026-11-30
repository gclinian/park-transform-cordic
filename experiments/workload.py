"""Workload interpretation of the measured cycle numbers (SPEC.md section 3).

    python -m experiments.workload
    python -m experiments.workload --configs lut256 fold14 pipe14

Inputs: ``results/cycle/cycle.csv`` (measured latencies and II, reference
simulator rows), ``results/synth/achieved_clock.csv`` (achieved
post-synthesis clock) and ``params/robot.json`` (control tick, transform
budget per tick and the assumed clock, the same declarations the robot demo
uses).  No simulator is needed.

Two workloads, for every configuration and two clocks:

(a) **Isolated joint update** (forward Park -> software PI -> inverse Park).
    The inverse transform needs the controller's ``v_d, v_q``, which need the
    forward result, so the two transforms cannot overlap: the hardware
    contribution is forward latency + inverse latency (measured).  Excluded:
    the software controller's execution time, moving operands and results
    between processor and core, and the turnaround between the two
    transactions.
(b) **Stream of independent transforms.**  A new request every II cycles, so
    throughput = f_clk / II (measured II after start-up).

Per control tick (budget = f_clk x transform_budget_ticks / sample_rate_hz
cycles) the transform-only bounds are

* joints served one after another: floor(budget / (L_fwd + L_inv));
* joints served with the forward transforms of all joints issued back to
  back, then all inverse transforms back to back: the largest J with
  2 (J - 1) II + L_fwd + L_inv <= budget;
* the fastest control rate of one joint if the transforms were the only
  cost: f_clk / (L_fwd + L_inv).

Clocks are labelled: *assumed* (``params/robot.json``, 100 MHz) and
*achieved* (``results/synth/achieved_clock.csv``: f = 1 / achieved_period_ns,
the smallest sweep period with non-negative worst slack, at the stage named in
its ``stage`` column).  A configuration without an achieved-clock row keeps
its row with the time columns empty.

Writes ``results/cycle/workload.csv``, ``workload.md`` and ``workload.png``.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from fractions import Fraction
from math import floor

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from experiments import cycle
from experiments import cycle_metrics as cm
from experiments import cycle_record as rec
from experiments import cycle_style as st
from experiments.cycle_markdown import table, thousands
from parkfx import Config

OUT_DIR = rec.ROOT / "results" / "cycle"
CSV_PATH = OUT_DIR / "workload.csv"
MD_PATH = OUT_DIR / "workload.md"
FIGURE_PATH = OUT_DIR / "workload.png"
ACHIEVED_PATH = rec.ROOT / "results" / "synth" / "achieved_clock.csv"
ROBOT_PATH = rec.ROOT / "params" / "robot.json"
ROBOT_METRICS_PATH = rec.ROOT / "results" / "robot" / "metrics.json"
ACHIEVED_LABEL = "achieved post-synthesis"


@dataclass(frozen=True)
class Clock:
    label: str           # e.g. "assumed 100 MHz"
    kind: str            # "assumed" or "achieved"
    hz: Fraction | None  # None: not available for this configuration
    source: str
    stage: str = ""      # timing stage of an achieved clock


@dataclass(frozen=True)
class Tick:
    rate_hz: Fraction
    budget_ticks: Fraction

    @property
    def budget_s(self) -> Fraction:
        return self.budget_ticks / self.rate_hz


@dataclass(frozen=True)
class Measured:
    """Cycle numbers of one configuration from cycle.csv."""
    cfg: Config
    role: str
    latency_forward: int
    latency_inverse: int
    ii: int
    checks: str          # "pass" when every cycle check of the row passed

    @property
    def joint_cycles(self) -> int:
        return self.latency_forward + self.latency_inverse


# --------------------------------------------------------------------------
# Inputs
# --------------------------------------------------------------------------

def load_measured(names: list[str] | None) -> tuple[list[Measured], list[str]]:
    """Measured configurations, and those whose run gave no measurement."""
    record = json.loads(cycle.RECORD_PATH.read_text())
    rows = [r for r in rec.read_csv(cycle.CSV_PATH) if r["sim"] == record["reference_simulator"]]
    if names is not None:
        rows = [r for r in rows if r["config"] in names]
        missing = set(names) - {r["config"] for r in rows}
        if missing:
            raise SystemExit(f"no measurement in {rec.relative(cycle.CSV_PATH)} for "
                             f"{', '.join(sorted(missing))}")
    complete = [r for r in rows if r["measured_latency_forward_max"]
                and r["measured_latency_inverse_max"] and r["measured_ii_steady_max"]]
    measured = [Measured(Config.from_name(r["config"]), r["role"],
                         int(r["measured_latency_forward_max"]),
                         int(r["measured_latency_inverse_max"]), int(r["measured_ii_steady_max"]),
                         cm.PASS if cm.row_ok(r) else cm.FAIL) for r in complete]
    return measured, [r["config"] for r in rows if r not in complete]


def load_tick_and_assumed() -> tuple[Tick, list[Clock]]:
    robot = json.loads(ROBOT_PATH.read_text())
    timing = robot["timing"]
    tick = Tick(Fraction(str(timing["sample_rate_hz"])),
                Fraction(str(timing["transform_budget_ticks"])))
    assumed = [Clock(f"assumed {Fraction(str(c['frequency_hz'])) / 10**6:g} MHz", "assumed",
                     Fraction(str(c["frequency_hz"])), "params/robot.json clocks")
               for c in robot["clocks"] if c["kind"] == "assumed"]
    return tick, assumed


def load_robot_cycles() -> dict[str, tuple[int, int]]:
    """Cycles per control tick (min, max) of the robot demo's RTL-in-the-loop runs."""
    if not ROBOT_METRICS_PATH.is_file():
        return {}
    runs = json.loads(ROBOT_METRICS_PATH.read_text())["runs"]
    return {r["config"]: (r["cycles"]["cycles_per_tick_min"], r["cycles"]["cycles_per_tick_max"])
            for r in runs if r.get("backend") == "rtl" and "cycles" in r}


def load_achieved() -> dict[str, dict[str, str]]:
    return {r["config"]: r for r in rec.read_csv(ACHIEVED_PATH)}


def achieved_clock(name: str, achieved: dict[str, dict[str, str]]) -> Clock:
    source = rec.relative(ACHIEVED_PATH)
    row = achieved.get(name)
    if row is None or not row["achieved_period_ns"]:
        return Clock(ACHIEVED_LABEL, "achieved", None, f"no row for {name} in {source}")
    hz = Fraction(10**9) / Fraction(row["achieved_period_ns"])
    return Clock(ACHIEVED_LABEL, "achieved", hz,
                 f"{source}: 1 / achieved_period_ns = 1 / {row['achieved_period_ns']} ns",
                 row["stage"])


# --------------------------------------------------------------------------
# Derived numbers
# --------------------------------------------------------------------------

def budget_cycles(hz: Fraction, tick: Tick) -> Fraction:
    return hz * tick.budget_s


def joints_sequential(m: Measured, budget: Fraction) -> int:
    return floor(budget / m.joint_cycles)


def joints_streamed(m: Measured, budget: Fraction) -> int:
    """Largest J with 2 (J - 1) II + L_fwd + L_inv <= budget (0 if none fits)."""
    if budget < m.joint_cycles:
        return 0
    return floor((budget - m.joint_cycles) / (2 * m.ii)) + 1


def transforms_per_tick(m: Measured, budget: Fraction) -> int:
    """Independent transforms finished within one tick: (n - 1) II + L <= budget."""
    latency = max(m.latency_forward, m.latency_inverse)
    return 0 if budget < latency else floor((budget - latency) / m.ii) + 1


COLUMNS: dict[str, str] = {
    "config": "configuration",
    "role": "default, sweep or extension",
    "arch": "architecture family",
    "cycle_checks": "every cycle check of the configuration passed in cycle.csv",
    "measured_latency_forward": "forward-transform latency, cycles (measured, worst case)",
    "measured_latency_inverse": "inverse-transform latency, cycles (measured, worst case)",
    "measured_ii": "accept interval after start-up, cycles (measured, worst case)",
    "joint_update_cycles": "isolated joint update = forward + inverse latency, cycles",
    "clock": "clock of this row",
    "clock_kind": "assumed or achieved",
    "clock_mhz": "clock frequency, MHz",
    "clock_source": "where the clock comes from",
    "clock_stage": "timing stage of an achieved clock (results/synth/achieved_clock.csv)",
    "joint_update_ns": "isolated joint update, ns, at this clock",
    "tick_budget_cycles": "clock cycles in the transform budget of one control tick",
    "tick_share_pct": "joint update as a percentage of the tick budget",
    "max_control_rate_khz": "fastest control rate of one joint if only the transforms "
                            "counted: f_clk / joint_update_cycles, kHz",
    "stream_throughput_mtps": "independent transforms: f_clk / II, million transforms per second",
    "stream_interval_ns": "time between independent results, ns",
    "transforms_per_tick": "independent transforms completed within one tick budget",
    "joints_per_tick_sequential": "joints per tick, each joint's forward + inverse completed "
                                  "before the next joint starts (transform-only bound)",
    "joints_per_tick_streamed": "joints per tick, all forward transforms back to back, then "
                                "all inverse transforms back to back (transform-only bound)",
    "robot_cycles_per_tick": "cycles per tick measured in the robot demo's closed loop with the "
                             "RTL in the loop, min..max (results/robot/metrics.json)",
    "check_vs_robot": "robot cycles per tick = joint_update_cycles (n/a without a robot run)",
}


def _fixed(value: Fraction, digits: int) -> str:
    return f"{float(value):.{digits}f}"


def robot_cells(m: Measured, robot: dict[str, tuple[int, int]]) -> dict[str, str]:
    if m.cfg.name not in robot:
        return {"robot_cycles_per_tick": "", "check_vs_robot": cm.NOT_APPLICABLE}
    lo, hi = robot[m.cfg.name]
    ok = lo == hi == m.joint_cycles
    return {"robot_cycles_per_tick": str(lo) if lo == hi else f"{lo}..{hi}",
            "check_vs_robot": cm.PASS if ok else cm.FAIL}


def workload_row(m: Measured, clock: Clock, tick: Tick,
                 robot: dict[str, tuple[int, int]]) -> dict[str, str]:
    row = dict.fromkeys(COLUMNS, "")
    row.update(robot_cells(m, robot))
    row.update({
        "config": m.cfg.name, "role": m.role, "arch": m.cfg.arch, "cycle_checks": m.checks,
        "measured_latency_forward": str(m.latency_forward),
        "measured_latency_inverse": str(m.latency_inverse), "measured_ii": str(m.ii),
        "joint_update_cycles": str(m.joint_cycles), "clock": clock.label,
        "clock_kind": clock.kind, "clock_source": clock.source, "clock_stage": clock.stage,
    })
    if clock.hz is None:
        return row
    budget = budget_cycles(clock.hz, tick)
    row.update({
        "clock_mhz": _fixed(clock.hz / 10**6, 1),
        "joint_update_ns": _fixed(Fraction(m.joint_cycles * 10**9) / clock.hz, 1),
        "tick_budget_cycles": str(floor(budget)),
        "tick_share_pct": _fixed(100 * m.joint_cycles / budget, 4),
        "max_control_rate_khz": _fixed(clock.hz / m.joint_cycles / 1000, 1),
        "stream_throughput_mtps": _fixed(clock.hz / m.ii / 10**6, 2),
        "stream_interval_ns": _fixed(Fraction(m.ii * 10**9) / clock.hz, 2),
        "transforms_per_tick": str(transforms_per_tick(m, budget)),
        "joints_per_tick_sequential": str(joints_sequential(m, budget)),
        "joints_per_tick_streamed": str(joints_streamed(m, budget)),
    })
    return row


def build_rows(measured: list[Measured], tick: Tick, assumed: list[Clock],
               achieved: dict[str, dict[str, str]],
               robot: dict[str, tuple[int, int]]) -> list[dict[str, str]]:
    return [workload_row(m, clock, tick, robot) for m in measured
            for clock in [*assumed, achieved_clock(m.cfg.name, achieved)]]


# --------------------------------------------------------------------------
# Markdown
# --------------------------------------------------------------------------

def _cell(value: str, digits: int | None = None) -> str:
    if value == "":
        return "n/a"
    return thousands(float(value), digits) if digits is not None else value


def workload_table(rows: list[dict[str, str]]) -> str:
    headers = ["Config", "Clock", "f (MHz)", "Joint update (cycles, measured)",
               "Joint update (ns)", "Share of tick budget (%)",
               "Fastest control rate, transforms only (kHz)", "II (cycles, measured)",
               "Stream throughput (M transforms/s)", "Joints per tick, one after another",
               "Joints per tick, streamed"]
    body = [[r["config"], r["clock"], _cell(r["clock_mhz"]), r["joint_update_cycles"],
             _cell(r["joint_update_ns"], 1), _cell(r["tick_share_pct"]),
             _cell(r["max_control_rate_khz"], 1), r["measured_ii"],
             _cell(r["stream_throughput_mtps"], 2), _cell(r["joints_per_tick_sequential"], 0),
             _cell(r["joints_per_tick_streamed"], 0)] for r in rows]
    return table(headers, body, [False, False, *[True] * 9])


def clock_notes(rows: list[dict[str, str]]) -> str:
    """One line per clock label: where it comes from and, if achieved, its stage."""
    lines = []
    for label in dict.fromkeys(r["clock"] for r in rows):
        mine = [r for r in rows if r["clock"] == label]
        kind = mine[0]["clock_kind"]
        if kind == "assumed":
            lines.append(f"- *{label}*: an assumption, declared in `params/robot.json` "
                         "(`clocks`), the same one the robot demo uses.")
            continue
        stages = sorted({r["clock_stage"] for r in mine if r["clock_stage"]})
        missing = [r["config"] for r in mine if not r["clock_mhz"]]
        line = (f"- *{label}*: f = 1 / `achieved_period_ns` of "
                f"`results/synth/achieved_clock.csv`, the smallest period of the synthesis "
                f"sweep with non-negative worst slack. Stage: {'; '.join(stages)}.")
        if missing:
            line += f" No row there (columns n/a): {', '.join(missing)}."
        lines.append(line)
    return "\n".join(lines) + "\n"


def markdown(rows: list[dict[str, str]], tick: Tick, unmeasured: list[str]) -> str:
    missing = (f"\nNo measurement in `cycle.csv`, so no row: {', '.join(unmeasured)}.\n"
               if unmeasured else "")
    return "".join([
        "# Workload interpretation\n\n",
        "Generated by `python -m experiments.workload` from `workload.csv`. Cycle counts are "
        "measured (RTL simulation, `cycle.csv`); every time and rate is derived from them with "
        "the clock named in the row. The joint update is forward latency + inverse latency: "
        "the two transforms cannot overlap because the inverse needs the PI controller's "
        "output. **Excluded:** software controller time, operand and result transfer between "
        "processor and core, and the turnaround between the two transactions. "
        f"Control tick: {float(tick.rate_hz) / 1000:g} kHz, transform budget "
        f"{float(tick.budget_s) * 1e6:g} us per tick (`params/robot.json`).\n\n",
        "Clocks:\n\n", clock_notes(rows), "\n", workload_table(rows), missing,
    ])


# --------------------------------------------------------------------------
# Figure
# --------------------------------------------------------------------------

def _order(m: Measured) -> tuple:
    return (m.cfg.arch_code, tuple(m.cfg.defines.values()))


def figure(measured: list[Measured], assumed: Clock) -> Figure:
    """Left: single joint update in cycles; right: stream throughput per cycle."""
    items = sorted(measured, key=_order, reverse=True)       # first configuration on top
    y = range(len(items))
    names = [m.cfg.name + ("  (default)" if m.role == "default" else "") for m in items]
    colors = [st.family_color(m.cfg.arch) for m in items]
    fig = Figure(figsize=(12, 0.32 * len(items) + 1.9), facecolor=st.SURFACE)
    FigureCanvasAgg(fig)
    left, right = fig.subplots(1, 2, sharey=True)
    mhz = float(assumed.hz) / 10**6
    panels = [
        (left, [m.joint_cycles for m in items],
         "Single feedback loop: forward + inverse latency",
         "cycles per isolated joint update (measured; lower is better)",
         lambda m: f"{m.joint_cycles}  ({m.joint_cycles * 1000 / mhz:.0f} ns at {mhz:g} MHz)"),
        (right, [1 / m.ii for m in items],
         "Stream of independent transforms: 1 / II",
         "transforms per cycle after start-up (measured; higher is better)\n"
         "M/s = million independent transforms per second",
         lambda m: f"1/{m.ii}  ({mhz / m.ii:.3g} M/s at {mhz:g} MHz)"),
    ]
    tick_limits = [max(m.joint_cycles for m in items), 1.0]
    for (ax, values, title, xlabel, note), limit in zip(panels, tick_limits):
        st.style_axes(ax, grid_axis="x")
        ax.barh(list(y), values, color=colors, height=0.62)
        top = max(values)
        for yi, value, m in zip(y, values, items):
            ax.text(value + top * 0.015, yi, note(m), va="center", fontsize=8,
                    color=st.INK_SECONDARY)
        ax.set_xlim(0, top * 1.55)
        ax.set_xticks([t for t in ax.get_xticks() if 0 <= t <= limit + 1e-9])
        ax.set_title(title, loc="left", fontsize=11, color=st.INK)
        ax.set_xlabel(xlabel, fontsize=9, color=st.INK_SECONDARY)
    left.set_yticks(list(y))
    left.set_yticklabels(names, fontsize=9)
    fig.suptitle("Single feedback loop against a stream of independent transforms: measured "
                 f"cycles (RTL simulation); times at the {assumed.label} clock", x=0.01,
                 ha="left", fontsize=12, color=st.INK)
    fig.tight_layout()
    return fig


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m experiments.workload",
                                     description=__doc__.split("\n\n")[0])
    parser.add_argument("--configs", nargs="+", metavar="NAME",
                        help="configurations (default: every reference row of cycle.csv)")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    measured, unmeasured = load_measured(args.configs)
    tick, assumed = load_tick_and_assumed()
    rows = build_rows(measured, tick, assumed, load_achieved(), load_robot_cycles())
    rec.write_csv(CSV_PATH, list(COLUMNS), rows)
    rec.write_text(MD_PATH, markdown(rows, tick, unmeasured))
    st.save(figure(measured, assumed[0]), FIGURE_PATH)
    print(f"{len(rows)} rows written to {rec.relative(CSV_PATH)}"
          + (f"; no measurement for {', '.join(unmeasured)}" if unmeasured else ""))
    disagree = sorted({r["config"] for r in rows if r["check_vs_robot"] == cm.FAIL})
    if disagree:
        print(f"robot cycles per tick differ from the measured joint update: {disagree}")
    return 1 if unmeasured or disagree else 0


if __name__ == "__main__":
    sys.exit(main())
