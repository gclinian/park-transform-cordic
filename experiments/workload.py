"""Workload interpretation of the measured cycle numbers (SPEC.md section 3).

    python -m experiments.workload
    python -m experiments.workload --configs lut256 fold14 pipe14

Inputs, no simulator needed: ``results/cycle/cycle.csv`` (measured latencies
and II, reference simulator rows); ``results/synth/achieved_clock.csv`` and,
when the synthesis track has run its extension campaign,
``achieved_clock_extension.csv``, ``campaigns.csv`` and ``synth_summary.csv``
(post-synthesis clocks), ``rtl_sources.csv`` (the RTL each synthesis campaign
read);
``params/robot.json`` (control tick, transform budget per tick and the assumed
clock, the declarations the robot demo uses); ``results/robot/metrics.json``
and the RTL-in-the-loop traces it names (the robot demo's closed loop).

Two workloads, for every configuration and three clocks:

(a) **Isolated joint update** (forward Park -> software PI -> inverse Park).
    The inverse transform needs the controller's ``v_d, v_q``, which need the
    forward result, so the two transforms cannot overlap: the hardware
    contribution is forward latency + inverse latency (measured).  Excluded:
    the software controller's execution time, moving operands and results
    between processor and core, and the turnaround between the two
    transactions.  The turnaround is then estimated with ``HANDOFF_EDGES`` per
    dependent hand-off (the registered interface delivers a result at its
    output transfer edge, so a request computed from it transfers one edge later
    at the earliest) and compared with the robot traces, which measure it.
(b) **Stream of independent transforms.**  A new request every II cycles, so
    throughput = f_clk / II (measured II after start-up).

Per control tick, with budget B = f_clk x transform_budget_ticks /
sample_rate_hz cycles and h edges per hand-off (h = 0: transforms only;
h = HANDOFF_EDGES: estimate):

* fastest control rate of one joint: f_clk / (L_fwd + L_inv + 2h), the loop
  period when the next forward request depends on the inverse result;
* joints served one after another, each finished before the next starts: the
  largest J with J (L_fwd + L_inv) + (2J - 1) h <= B;
* joints streamed on one core, the forward requests of all joints back to back
  and each inverse request as soon as the core is free and its forward result
  is back: the largest J with (J - 1) II + max(J II, L_fwd + h) + L_inv <= B.
  No schedule of the 2J dependent transforms finishes sooner, so with h = 0
  this is an upper bound;
* independent transforms finished within B: (n - 1) II + L <= B.

Clocks are labelled: *assumed* (``params/robot.json``, 100 MHz); *achieved*
(``achieved_clock.csv``, ``achieved_clock_extension.csv``: f = 1 /
achieved_period_ns, the smallest period of a timing sweep with non-negative
worst slack, at the stage named in its ``stage`` column); *common*
(``campaigns.csv``: the period of the common-clock campaign, met by a
configuration when its row of that campaign in ``synth_summary.csv`` says so;
same timing stage).  A configuration without a clock keeps its row with the
time columns empty.

Revisions.  The cycle counts are measured on the RTL as it is now.  A
post-synthesis clock is used only when the synthesis campaign it comes from
(``sweep`` for ``achieved_clock.csv``, ``extension`` for
``achieved_clock_extension.csv``, ``common``) read exactly the current RTL:
``rtl/files.f`` and every file it lists, by SHA-256 in ``rtl_sources.csv``.
Otherwise the clock's columns stay empty and ``clock_source`` says which RTL
files differ, so that no time mixes the cycles of one RTL revision with the
clock of another.  ``workload_record.json`` keeps the SHA-256 of every file
read and the outcome of this check per campaign.

Writes ``results/cycle/workload.csv``, ``workload.md``, ``workload.png`` and
``workload_record.json``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import dataclass
from fractions import Fraction
from math import floor
from pathlib import Path

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from experiments import cycle
from experiments import cycle_metrics as cm
from experiments import cycle_record as rec
from experiments import cycle_style as st
from experiments.cycle_markdown import spread, table, thousands
from parkfx import Config
import rtlsim

OUT_DIR = rec.ROOT / "results" / "cycle"
CSV_PATH = OUT_DIR / "workload.csv"
MD_PATH = OUT_DIR / "workload.md"
FIGURE_PATH = OUT_DIR / "workload.png"
RECORD_PATH = OUT_DIR / "workload_record.json"
SYNTH_DIR = rec.ROOT / "results" / "synth"
ACHIEVED_PATH = SYNTH_DIR / "achieved_clock.csv"
ACHIEVED_EXTENSION_PATH = SYNTH_DIR / "achieved_clock_extension.csv"
CAMPAIGNS_PATH = SYNTH_DIR / "campaigns.csv"
SYNTH_SUMMARY_PATH = SYNTH_DIR / "synth_summary.csv"
RTL_SOURCES_PATH = SYNTH_DIR / "rtl_sources.csv"
# Achieved-clock file -> the synthesis campaign whose timing sweep it summarises.
ACHIEVED_CAMPAIGN = {ACHIEVED_PATH: "sweep", ACHIEVED_EXTENSION_PATH: "extension"}
ROBOT_PATH = rec.ROOT / "params" / "robot.json"
ROBOT_METRICS_PATH = rec.ROOT / "results" / "robot" / "metrics.json"
ACHIEVED_LABEL = "achieved post-synthesis"
COMMON_CAMPAIGN = "common"   # synthesis campaign that ran every configuration at one period
HANDOFF_EDGES = 1            # edges from a result to the dependent request's transfer, at least
CURRENT_RTL, OTHER_RTL = "current", "other revision"


@dataclass(frozen=True)
class Clock:
    label: str           # e.g. "assumed 100 MHz"
    kind: str            # "assumed", "achieved" or "common"
    hz: Fraction | None  # None: not available for this configuration
    source: str
    stage: str = ""      # timing stage of a post-synthesis clock
    rtl: str = ""        # post-synthesis clock: "current" or "other revision" of the RTL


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

    def span(self, handoff: int) -> int:
        """Forward input transfer to inverse output transfer of one joint update."""
        return self.joint_cycles + handoff

    def period(self, handoff: int) -> int:
        """Forward input transfers of consecutive updates of one loop."""
        return self.joint_cycles + 2 * handoff


@dataclass(frozen=True)
class ClosedLoop:
    """Per-tick edge counts of the robot demo's RTL-in-the-loop run (measured)."""
    latency_forward: cm.Spread
    latency_inverse: cm.Spread
    handoff: cm.Spread   # inverse input transfer - forward output transfer
    span: cm.Spread      # inverse output transfer - forward input transfer
    period: cm.Spread    # between the forward input transfers of consecutive ticks


@dataclass(frozen=True)
class CommonPeriod:
    period_ns: str
    met: frozenset[str]  # configurations that met timing at it
    run: frozenset[str] = frozenset()  # configurations the campaign ran at it


@dataclass(frozen=True)
class Revision:
    """Whether a synthesis campaign read the current RTL (``rtl_sources.csv``)."""
    campaign: str
    current: bool
    differing: tuple[str, ...]   # RTL files whose hash differs, or that one side lacks

    def why(self) -> str:
        if self.current:
            return ""
        if not self.differing:
            return f"no RTL record of campaign {self.campaign} in {rec.relative(RTL_SOURCES_PATH)}"
        return (f"campaign {self.campaign} of {rec.relative(RTL_SOURCES_PATH)} synthesised "
                f"another RTL revision: {len(self.differing)} files differ "
                f"({', '.join(self.differing)})")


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


def closed_loop(trace: Path) -> ClosedLoop:
    """Edge counts of every tick of one robot trace (one forward and one inverse
    transaction per tick, with their transfer edges)."""
    rows = rec.read_csv(trace)
    fa, fo, ia, io = ([int(r[c]) for r in rows] for c in (
        "fwd_accept_cycle", "fwd_output_cycle", "inv_accept_cycle", "inv_output_cycle"))
    return ClosedLoop(cm.Spread.of(o - a for a, o in zip(fa, fo)),
                      cm.Spread.of(o - a for a, o in zip(ia, io)),
                      cm.Spread.of(a - o for o, a in zip(fo, ia)),
                      cm.Spread.of(o - a for a, o in zip(fa, io)),
                      cm.Spread.of(b - a for a, b in zip(fa, fa[1:])))


def load_closed_loops() -> dict[str, ClosedLoop]:
    """The robot demo's RTL-in-the-loop runs by configuration (none without a demo run)."""
    if not ROBOT_METRICS_PATH.is_file():
        return {}
    runs = json.loads(ROBOT_METRICS_PATH.read_text())["runs"]
    return {r["config"]: closed_loop(rec.ROOT / r["trace_csv"])
            for r in runs if r.get("backend") == "rtl"}


def achieved_files() -> list[Path]:
    """The achieved-clock files the synthesis track has written."""
    return [p for p in ACHIEVED_CAMPAIGN if p.is_file()]


def load_achieved() -> dict[str, dict[str, str]]:
    """Achieved-clock rows by configuration, from every achieved-clock file;
    each row remembers its file in ``_file``."""
    out: dict[str, dict[str, str]] = {}
    for path in achieved_files():
        for r in rec.read_csv(path):
            if r["config"] in out:
                raise SystemExit(f"{r['config']} has an achieved clock in two files")
            out[r["config"]] = {**r, "_file": rec.relative(path)}
    return out


def load_common() -> CommonPeriod:
    """Period of the common-clock campaign, the configurations it ran at that
    period and those that met it."""
    row = next(r for r in rec.read_csv(CAMPAIGNS_PATH) if r["campaign"] == COMMON_CAMPAIGN)
    period = Fraction(row["common_period_ns"])
    rows = [r for r in rec.read_csv(SYNTH_SUMMARY_PATH)
            if r["campaign"] == COMMON_CAMPAIGN and Fraction(r["period_constraint_ns"]) == period]
    return CommonPeriod(row["common_period_ns"], frozenset(r["config"] for r in rows
                                                            if r["met"] == "yes"),
                        frozenset(r["config"] for r in rows))


def current_rtl() -> dict[str, str]:
    """SHA-256 of ``rtl/files.f`` and of every file it lists, as they are now."""
    files = [rtlsim.FILELIST, *rtlsim.rtl_sources()]
    return {rec.relative(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}


def load_revisions(current: dict[str, str]) -> dict[str, Revision]:
    """Per synthesis campaign of ``rtl_sources.csv``: did it read ``current``?
    A campaign missing from the file maps to a not-current revision."""
    recorded: dict[str, dict[str, str]] = {}
    if RTL_SOURCES_PATH.is_file():
        for r in rec.read_csv(RTL_SOURCES_PATH):
            recorded.setdefault(r["campaign"], {})[r["file"]] = r["sha256"]
    out = {}
    for campaign in (*ACHIEVED_CAMPAIGN.values(), COMMON_CAMPAIGN):
        files = recorded.get(campaign)
        if files is None:
            out[campaign] = Revision(campaign, False, ())
            continue
        differ = tuple(sorted(f for f in set(files) | set(current)
                              if files.get(f) != current.get(f)))
        out[campaign] = Revision(campaign, not differ, differ)
    return out


def synthesis_stage(achieved: dict[str, dict[str, str]]) -> str:
    """The timing stage of the baseline sweep (``achieved_clock.csv``), which is
    the flow of the common campaign as well (results/synth/README.md)."""
    rows = [r for r in achieved.values() if r["_file"] == rec.relative(ACHIEVED_PATH)]
    stages = {r["stage"] for r in rows}
    if len(stages) != 1:
        raise SystemExit(f"expected one timing stage in {rec.relative(ACHIEVED_PATH)}, "
                         f"found {sorted(stages)}")
    return stages.pop()


def achieved_clock(name: str, achieved: dict[str, dict[str, str]],
                   revisions: dict[str, Revision] | None = None) -> Clock:
    row = achieved.get(name)
    if row is None or not row["achieved_period_ns"]:
        files = " or ".join(rec.relative(p) for p in ACHIEVED_CAMPAIGN)
        return Clock(ACHIEVED_LABEL, "achieved", None, f"no achieved clock in {files}")
    source = row.get("_file", rec.relative(ACHIEVED_PATH))
    campaign = ACHIEVED_CAMPAIGN.get(rec.ROOT / source, "sweep")
    revision = (revisions or {}).get(campaign)
    if revision is not None and not revision.current:
        return Clock(ACHIEVED_LABEL, "achieved", None,
                     f"{source} left out: {revision.why()}", row["stage"], OTHER_RTL)
    hz = Fraction(10**9) / Fraction(row["achieved_period_ns"])
    return Clock(ACHIEVED_LABEL, "achieved", hz,
                 f"{source}: 1 / achieved_period_ns = 1 / {row['achieved_period_ns']} ns",
                 row["stage"], CURRENT_RTL if revision is not None else "")


def common_clock(name: str, common: CommonPeriod, stage: str,
                 revision: Revision | None = None) -> Clock:
    hz = Fraction(10**9) / Fraction(common.period_ns)
    label = f"common post-synthesis {float(hz) / 10**6:.1f} MHz"
    source = (f"{rec.relative(CAMPAIGNS_PATH)}: campaign {COMMON_CAMPAIGN}, "
              f"1 / common_period_ns = 1 / {common.period_ns} ns")
    summary = rec.relative(SYNTH_SUMMARY_PATH)
    if common.run and name not in common.run:
        return Clock(label, "common", None, f"{source}; not run in that campaign ({summary})")
    if name not in common.met:
        return Clock(label, "common", None, f"{source}; not met (met = no in {summary})")
    if revision is not None and not revision.current:
        return Clock(label, "common", None, f"{source} left out: {revision.why()}", stage,
                     OTHER_RTL)
    return Clock(label, "common", hz, f"{source}; met = yes in {summary}", stage,
                 CURRENT_RTL if revision is not None else "")


# --------------------------------------------------------------------------
# Derived numbers
# --------------------------------------------------------------------------

def budget_cycles(hz: Fraction, tick: Tick) -> Fraction:
    return hz * tick.budget_s


def joints_sequential(m: Measured, budget: Fraction, handoff: int) -> int:
    """Largest J with J (L_fwd + L_inv) + (2J - 1) h <= budget."""
    return floor((budget + handoff) / m.period(handoff))


def streamed_makespan(m: Measured, joints: int, handoff: int) -> int:
    """First forward input to last inverse output of ``joints`` joints streamed
    on one core (forward requests back to back, each inverse request as soon as
    the core is free and its forward result is back)."""
    return (joints - 1) * m.ii + max(joints * m.ii, m.latency_forward + handoff) + m.latency_inverse


def joints_streamed(m: Measured, budget: Fraction, handoff: int) -> int:
    """Largest J whose streamed makespan fits ``budget`` (0 if none fits)."""
    if streamed_makespan(m, 1, handoff) > budget:
        return 0
    # Once J II >= L_fwd + h the makespan is (2J - 1) II + L_inv.
    joints = max(1, floor((budget - m.latency_inverse + m.ii) / (2 * m.ii)))
    while streamed_makespan(m, joints, handoff) > budget:
        joints -= 1
    return joints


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
    "joint_update_cycles": "isolated joint update, transforms only = forward + inverse "
                           "latency, cycles (from measured latencies)",
    "handoff_edges_model": "edges from a result to the transfer of the request computed from "
                           "it (model: the minimum of the registered interface)",
    "joint_update_handoff_cycles": "estimate: forward input to inverse output transfer of one "
                                   "joint update = joint_update_cycles + one hand-off",
    "joint_period_handoff_cycles": "estimate: edges between consecutive updates of one loop run "
                                   "back to back = joint_update_cycles + two hand-offs",
    "clock": "clock of this row",
    "clock_kind": "assumed, achieved or common",
    "clock_mhz": "clock frequency, MHz",
    "clock_source": "where the clock comes from",
    "clock_stage": "timing stage of a post-synthesis clock (results/synth)",
    "joint_update_ns": "isolated joint update, transforms only, ns, at this clock",
    "tick_budget_cycles": "clock cycles in the transform budget of one control tick",
    "tick_share_pct": "joint update (transforms only) as a percentage of the tick budget",
    "max_control_rate_khz": "fastest control rate of one joint if only the transforms "
                            "counted: f_clk / joint_update_cycles, kHz",
    "max_control_rate_handoff_khz": "estimate: f_clk / joint_period_handoff_cycles, kHz",
    "stream_throughput_mtps": "independent transforms: f_clk / II, million transforms per second",
    "stream_interval_ns": "time between independent results, ns",
    "transforms_per_tick": "independent transforms completed within one tick budget",
    "joints_per_tick_sequential": "joints per tick, each joint's forward + inverse completed "
                                  "before the next starts, transforms only",
    "joints_per_tick_sequential_handoff": "estimate: the same with one hand-off before each "
                                          "dependent request",
    "joints_per_tick_streamed": "joints per tick, forward requests of all joints back to back, "
                                "each inverse request as soon as possible; transforms only, an "
                                "upper bound for any schedule on one core",
    "joints_per_tick_streamed_handoff": "estimate: the same with one hand-off before each "
                                        "inverse request",
    "robot_latency_forward": "forward latency per tick in the robot demo's closed loop with "
                             "the RTL in the loop, min..max (measured)",
    "robot_latency_inverse": "inverse latency per tick in the robot loop, min..max (measured)",
    "robot_handoff_edges": "inverse input transfer - forward output transfer per tick in the "
                           "robot loop, min..max (measured)",
    "robot_span_edges": "inverse output transfer - forward input transfer per tick in the robot "
                        "loop, min..max (measured)",
    "robot_period_edges": "edges between the forward input transfers of consecutive ticks in "
                          "the robot loop, which runs the ticks back to back (measured)",
    "check_robot_latencies": "closed-loop forward and inverse latencies equal the stream "
                             "latencies measured here (n/a without a robot run)",
    "check_robot_handoff": "robot hand-off, span and period equal the hand-off model "
                           "(n/a without a robot run)",
    "clock_rtl": "post-synthesis clock: whether its synthesis campaign read the current RTL "
                 "(current) or another revision (other revision: the clock is left out); "
                 "empty for the assumed clock",
    "tick_idle_pct": "100 - tick_share_pct: share of the tick budget in which the core has no "
                     "transform of a single joint in flight",
}


def _fixed(value: Fraction, digits: int) -> str:
    return f"{float(value):.{digits}f}"


def _spread(s: cm.Spread) -> str:
    return spread(str(s.lo), str(s.hi))


def robot_cells(m: Measured, loops: dict[str, ClosedLoop]) -> dict[str, str]:
    loop = loops.get(m.cfg.name)
    if loop is None:
        return {"check_robot_latencies": cm.NOT_APPLICABLE,
                "check_robot_handoff": cm.NOT_APPLICABLE}
    latencies = (loop.latency_forward.equals(m.latency_forward)
                 and loop.latency_inverse.equals(m.latency_inverse))
    handoff = (loop.handoff.equals(HANDOFF_EDGES) and loop.span.equals(m.span(HANDOFF_EDGES))
               and loop.period.equals(m.period(HANDOFF_EDGES)))
    return {"robot_latency_forward": _spread(loop.latency_forward),
            "robot_latency_inverse": _spread(loop.latency_inverse),
            "robot_handoff_edges": _spread(loop.handoff), "robot_span_edges": _spread(loop.span),
            "robot_period_edges": _spread(loop.period),
            "check_robot_latencies": cm.PASS if latencies else cm.FAIL,
            "check_robot_handoff": cm.PASS if handoff else cm.FAIL}


def clock_cells(m: Measured, clock: Clock, tick: Tick) -> dict[str, str]:
    """The columns that need a clock frequency."""
    budget = budget_cycles(clock.hz, tick)
    return {
        "clock_mhz": _fixed(clock.hz / 10**6, 1),
        "joint_update_ns": _fixed(Fraction(m.joint_cycles * 10**9) / clock.hz, 1),
        "tick_budget_cycles": str(floor(budget)),
        "tick_share_pct": _fixed(100 * m.joint_cycles / budget, 4),
        "tick_idle_pct": _fixed(100 - 100 * m.joint_cycles / budget, 4),
        "max_control_rate_khz": _fixed(clock.hz / m.period(0) / 1000, 1),
        "max_control_rate_handoff_khz": _fixed(clock.hz / m.period(HANDOFF_EDGES) / 1000, 1),
        "stream_throughput_mtps": _fixed(clock.hz / m.ii / 10**6, 2),
        "stream_interval_ns": _fixed(Fraction(m.ii * 10**9) / clock.hz, 2),
        "transforms_per_tick": str(transforms_per_tick(m, budget)),
        "joints_per_tick_sequential": str(joints_sequential(m, budget, 0)),
        "joints_per_tick_sequential_handoff": str(joints_sequential(m, budget, HANDOFF_EDGES)),
        "joints_per_tick_streamed": str(joints_streamed(m, budget, 0)),
        "joints_per_tick_streamed_handoff": str(joints_streamed(m, budget, HANDOFF_EDGES)),
    }


def workload_row(m: Measured, clock: Clock, tick: Tick,
                 loops: dict[str, ClosedLoop]) -> dict[str, str]:
    row = dict.fromkeys(COLUMNS, "")
    row.update(robot_cells(m, loops))
    row.update({
        "config": m.cfg.name, "role": m.role, "arch": m.cfg.arch, "cycle_checks": m.checks,
        "measured_latency_forward": str(m.latency_forward),
        "measured_latency_inverse": str(m.latency_inverse), "measured_ii": str(m.ii),
        "joint_update_cycles": str(m.joint_cycles), "handoff_edges_model": str(HANDOFF_EDGES),
        "joint_update_handoff_cycles": str(m.span(HANDOFF_EDGES)),
        "joint_period_handoff_cycles": str(m.period(HANDOFF_EDGES)),
        "clock": clock.label, "clock_kind": clock.kind, "clock_source": clock.source,
        "clock_stage": clock.stage, "clock_rtl": clock.rtl,
    })
    if clock.hz is not None:
        row.update(clock_cells(m, clock, tick))
    return row


def build_rows(measured: list[Measured], tick: Tick, assumed: list[Clock],
               achieved: dict[str, dict[str, str]], common: CommonPeriod,
               loops: dict[str, ClosedLoop],
               revisions: dict[str, Revision] | None = None) -> list[dict[str, str]]:
    """Rows for every configuration and clock.  With ``revisions`` a
    post-synthesis clock of a campaign that read other RTL is left out."""
    stage = synthesis_stage(achieved)
    common_revision = (revisions or {}).get(COMMON_CAMPAIGN)
    return [workload_row(m, clock, tick, loops) for m in measured
            for clock in [*assumed, achieved_clock(m.cfg.name, achieved, revisions),
                          common_clock(m.cfg.name, common, stage, common_revision)]]


def inputs_read(loops_present: bool) -> list[Path]:
    """Every file this step reads, in a fixed order."""
    paths = [cycle.CSV_PATH, cycle.RECORD_PATH, *achieved_files(), CAMPAIGNS_PATH,
             SYNTH_SUMMARY_PATH, RTL_SOURCES_PATH, ROBOT_PATH]
    if loops_present:
        runs = json.loads(ROBOT_METRICS_PATH.read_text())["runs"]
        paths += [ROBOT_METRICS_PATH, *(rec.ROOT / r["trace_csv"] for r in runs
                                        if r.get("backend") == "rtl")]
    return [p for p in paths if p.is_file()]


def make_record(paths: list[Path], current: dict[str, str],
                revisions: dict[str, Revision]) -> dict:
    return {
        "step": "python -m experiments.workload",
        "inputs_sha256": {rec.relative(p): hashlib.sha256(p.read_bytes()).hexdigest()
                          for p in paths},
        "current_rtl_sha256": current,
        "synthesis_campaigns": {
            name: {"read_current_rtl": r.current, "differing_files": list(r.differing),
                   "clocks": "used" if r.current else "left out"}
            for name, r in revisions.items()},
        "rule": "a post-synthesis clock is used only when its campaign's RTL "
                "(results/synth/rtl_sources.csv) equals the current RTL file by file",
    }


# --------------------------------------------------------------------------
# Markdown
# --------------------------------------------------------------------------

def _cell(value: str, digits: int | None = None) -> str:
    if value == "":
        return "n/a"
    return thousands(float(value), digits) if digits is not None else value


def single_loop_table(rows: list[dict[str, str]]) -> str:
    headers = ["Config", "Clock", "f (MHz)", "Forward + inverse latency (cycles, measured)",
               "Joint update (ns)", "Share of tick budget (%)",
               "Fastest control rate, transforms only (kHz)",
               "Loop period with hand-offs (cycles, estimate)",
               "Fastest control rate with hand-offs (kHz, estimate)",
               "Joints per tick one after another, transforms only",
               "Joints per tick one after another, with hand-offs (estimate)"]
    body = [[r["config"], r["clock"], _cell(r["clock_mhz"]), r["joint_update_cycles"],
             _cell(r["joint_update_ns"], 1), _cell(r["tick_share_pct"]),
             _cell(r["max_control_rate_khz"], 1), r["joint_period_handoff_cycles"],
             _cell(r["max_control_rate_handoff_khz"], 1),
             _cell(r["joints_per_tick_sequential"], 0),
             _cell(r["joints_per_tick_sequential_handoff"], 0)] for r in rows]
    return table(headers, body, [False, False, *[True] * 9])


def stream_table(rows: list[dict[str, str]]) -> str:
    headers = ["Config", "Clock", "f (MHz)", "II (cycles, measured)",
               "Stream throughput (M transforms/s)", "Result interval (ns)",
               "Independent transforms per tick",
               "Joints per tick streamed, transforms only (upper bound)",
               "Joints per tick streamed, with hand-offs (estimate)"]
    body = [[r["config"], r["clock"], _cell(r["clock_mhz"]), r["measured_ii"],
             _cell(r["stream_throughput_mtps"], 2), _cell(r["stream_interval_ns"], 2),
             _cell(r["transforms_per_tick"], 0), _cell(r["joints_per_tick_streamed"], 0),
             _cell(r["joints_per_tick_streamed_handoff"], 0)] for r in rows]
    return table(headers, body, [False, False, *[True] * 7])


def robot_table(rows: list[dict[str, str]]) -> str:
    """One line per configuration with a robot run (the columns do not depend on the clock)."""
    one = {r["config"]: r for r in rows if r["robot_span_edges"]}
    headers = ["Config", "Forward / inverse latency, stream (measured)",
               "Forward / inverse latency, robot loop (measured)",
               "Hand-off (edges): model / robot loop (measured)",
               "Forward input to inverse output (edges): estimate / robot loop",
               "Update period (edges): estimate / robot loop", "Latencies equal",
               "Hand-off model holds"]
    body = [[n, f"{r['measured_latency_forward']} / {r['measured_latency_inverse']}",
             f"{r['robot_latency_forward']} / {r['robot_latency_inverse']}",
             f"{r['handoff_edges_model']} / {r['robot_handoff_edges']}",
             f"{r['joint_update_handoff_cycles']} / {r['robot_span_edges']}",
             f"{r['joint_period_handoff_cycles']} / {r['robot_period_edges']}",
             r["check_robot_latencies"], r["check_robot_handoff"]]
            for n, r in one.items()]
    return table(headers, body, [False, True, True, True, True, True, False, False])


def missing_clocks(rows: list[dict[str, str]]) -> list[str]:
    """Why rows have no clock: one entry per reason (``clock_source``), naming
    the configurations it applies to."""
    reasons: dict[str, list[str]] = {}
    for r in rows:
        if not r["clock_mhz"]:
            reasons.setdefault(r["clock_source"], []).append(r["config"])
    return [f"{', '.join(dict.fromkeys(names))}: {reason}" for reason, names in reasons.items()]


def clock_notes(rows: list[dict[str, str]]) -> str:
    """One line per clock label: where it comes from and, if post-synthesis, its stage."""
    lines = []
    for label in dict.fromkeys(r["clock"] for r in rows):
        mine = [r for r in rows if r["clock"] == label]
        kind = mine[0]["clock_kind"]
        if kind == "assumed":
            lines.append(f"- *{label}*: an assumption, declared in `params/robot.json` "
                         "(`clocks`), the same one the robot demo uses.")
            continue
        stages = sorted({r["clock_stage"] for r in mine if r["clock_stage"]})
        missing = missing_clocks(mine)
        if kind == "achieved":
            line = (f"- *{label}*: f = 1 / `achieved_period_ns` of "
                    "`results/synth/achieved_clock.csv` (baseline rows) or "
                    "`achieved_clock_extension.csv` (section 9 rows), the smallest period of the "
                    "synthesis timing sweep with non-negative worst slack, per configuration, "
                    "used only when that sweep read the current RTL (`workload_record.json`).")
        else:
            line = (f"- *{label}*: f = 1 / `common_period_ns` of the `{COMMON_CAMPAIGN}` "
                    "campaign in `results/synth/campaigns.csv`, the period at which the "
                    "synthesis track compared all configurations (the shortest of its grid "
                    "that every configuration met, `results/synth/README.md`); a configuration "
                    f"has it when its `{COMMON_CAMPAIGN}` row in `synth_summary.csv` met timing.")
        line += f" Stage: {'; '.join(stages)}." if stages else ""
        line += "".join(f"\n  - No clock (columns n/a) for {m}." for m in missing)
        lines.append(line)
    return "\n".join(lines) + "\n"


def tables(rows: list[dict[str, str]]) -> str:
    """The three tables of the workload, for ``rows``."""
    robot = robot_table(rows) if any(r["robot_span_edges"] for r in rows) else ""
    return "".join([
        "### (a) Single feedback loop: isolated joint update\n\n", single_loop_table(rows),
        "\n### (b) Stream of independent transforms\n\n", stream_table(rows),
        *(["\n### Turnaround between the two transactions: model and robot loop\n\n", robot]
          if robot else []),
    ])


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
        "processor and core, and the turnaround between the two transactions. The *with "
        f"hand-offs* columns are estimates that add {HANDOFF_EDGES} edge per dependent hand-off "
        "(forward result to inverse request, inverse result to the next forward request), the "
        "minimum of the registered interface; the robot demo's closed loop measures it. "
        f"Control tick: {float(tick.rate_hz) / 1000:g} kHz, transform budget "
        f"{float(tick.budget_s) * 1e6:g} us per tick (`params/robot.json`).\n\n",
        "Clocks:\n\n", clock_notes(rows), "\n", tables(rows), missing,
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
    current = current_rtl()
    revisions = load_revisions(current)
    loops = load_closed_loops()
    rows = build_rows(measured, tick, assumed, load_achieved(), load_common(), loops, revisions)
    rec.write_csv(CSV_PATH, list(COLUMNS), rows)
    rec.write_json(RECORD_PATH, make_record(inputs_read(bool(loops)), current, revisions))
    rec.write_text(MD_PATH, markdown(rows, tick, unmeasured))
    st.save(figure(measured, assumed[0]), FIGURE_PATH)
    print(f"{len(rows)} rows written to {rec.relative(CSV_PATH)}"
          + (f"; no measurement for {', '.join(unmeasured)}" if unmeasured else ""))
    disagree = sorted({r["config"] for r in rows if cm.FAIL in (r["check_robot_latencies"],
                                                                 r["check_robot_handoff"])})
    if disagree:
        print(f"robot closed loop differs from the measured latencies or the hand-off model: "
              f"{disagree}")
    return 1 if unmeasured or disagree else 0


if __name__ == "__main__":
    sys.exit(main())
