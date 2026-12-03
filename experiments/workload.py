"""Workload interpretation of the measured cycle numbers (SPEC.md section 3).

    python -m experiments.workload
    python -m experiments.workload --configs lut256 fold14 pipe14

Inputs, no simulator needed: ``results/cycle/cycle.csv`` (measured latencies
and II, reference simulator rows); ``results/synth/achieved_clock.csv`` and,
when the synthesis track has run its extension campaign,
``achieved_clock_extension.csv``, ``campaigns.csv`` and ``synth_summary.csv``
(post-synthesis clocks), ``rtl_sources.csv`` (the RTL each synthesis campaign
read), ``variation.csv`` (how far synthesis alone moves the achieved period,
the threshold below which two times are a tie) and
``achieved_clock_ablation.csv`` (the rotators with every input path declared
false, quoted only in the record);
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

Each achieved clock carries ``clock_limiter``: the path class and pipeline
stage that fail first one ladder step below the achieved period, as the
synthesis track reports them, and the register-to-register and input-to-
register worst slacks there.  ``input_path_at_first_fail`` sorts the latter:
an input path that fails, or sits at zero slack, one step below can hold the
clock even when a register-to-register path fails first (the input-path
ablation of results/synth shows it), so the times of such a row depend on the
input delay the synthesis flow assumes.  The ``workload_record.json`` keeps the
synthesis period variation and, for each configuration that the synthesis
track also ran with every input path declared false, both achieved periods.

Revisions.  The cycle counts are measured on the RTL as it is now.  A
post-synthesis clock is used only when the synthesis campaign it comes from
(``sweep`` for ``achieved_clock.csv``, ``extension`` for
``achieved_clock_extension.csv``, ``common``) read exactly the current RTL:
``rtl/files.f`` and every file it lists, by SHA-256 in ``rtl_sources.csv``.
Otherwise the clock's columns stay empty and ``clock_source`` says which RTL
files differ, so that no time mixes the cycles of one RTL revision with the
clock of another.  ``workload_record.json`` keeps the SHA-256 of every file
read and the outcome of this check per campaign.  The robot traces get the
same check against the RTL SHA-256 that ``results/robot/metrics.json``
records for its RTL runs (``ROBOT_RTL_KEYS``); ``robot_rtl`` says whether they
come from the current RTL, another revision, or one that is not recorded, and
the comparison with them is labelled accordingly wherever it is quoted.

Writes ``results/cycle/workload.csv``, ``workload.md``, ``workload.png`` and
``workload_record.json``.
"""
from __future__ import annotations

import argparse
import dataclasses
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
from syn import variation as tie_rule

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
VARIATION_PATH = SYNTH_DIR / "variation.csv"
ABLATION_PATH = SYNTH_DIR / "achieved_clock_ablation.csv"
INPUTS_ABLATION_VARIANT = "inputs0"   # synthesis variant with every input path false
ABLATION_CAMPAIGN = "inputs"          # the synthesis campaign that ran that variant
# Achieved-clock file -> the synthesis campaign whose timing sweep it summarises.
ACHIEVED_CAMPAIGN = {ACHIEVED_PATH: "sweep", ACHIEVED_EXTENSION_PATH: "extension"}
ROBOT_PATH = rec.ROOT / "params" / "robot.json"
ROBOT_METRICS_PATH = rec.ROOT / "results" / "robot" / "metrics.json"
ACHIEVED_LABEL = "achieved post-synthesis"
COMMON_CAMPAIGN = "common"   # synthesis campaign that ran every configuration at one period
HANDOFF_EDGES = 1            # edges from a result to the dependent request's transfer, at least
CURRENT_RTL, OTHER_RTL = "current", "other revision"
NOT_RECORDED = "not recorded"   # a robot run whose record names no RTL hash
# Keys under which a robot run (or the provenance of metrics.json) may record
# the SHA-256 of the RTL it simulated, as {"rtl/<file>": sha256}.
ROBOT_RTL_KEYS = ("rtl_sha256", "sources_sha256")
FILELIST_NAME = rec.relative(rtlsim.FILELIST)   # "rtl/files.f"


@dataclass(frozen=True)
class Clock:
    label: str           # e.g. "assumed 100 MHz"
    kind: str            # "assumed", "achieved" or "common"
    hz: Fraction | None  # None: not available for this configuration
    source: str
    stage: str = ""      # timing stage of a post-synthesis clock
    rtl: str = ""        # post-synthesis clock: "current" or "other revision" of the RTL
    limiter: str = ""    # achieved clock: path class and stage that fail first below it
    first_fail_ns: str = ""   # achieved clock: the first failing ladder period below it
    bracket_pct: str = ""     # (achieved - first failing) / achieved period, %
    reg2reg_slack: str = ""   # worst reg2reg slack there, ns, as results/synth prints it
    in2reg_slack: str = ""    # worst in2reg slack there, ns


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
    rtl: str = ""        # RTL revision of the trace: current, other revision or not recorded
    rtl_differing: tuple[str, ...] = ()   # RTL files whose hash differs (other revision)


@dataclass(frozen=True)
class CommonPeriod:
    period_ns: str
    met: frozenset[str]  # configurations that met timing at it
    run: frozenset[str] = frozenset()  # configurations the campaign ran at it
    rule: str = ""       # how the synthesis track chose the period (campaigns.csv)


@dataclass(frozen=True)
class PeriodVariation:
    """How far synthesis alone moves the achieved period (``variation.csv``):
    the largest relative spread, (max - min) / min, of the period sets whose
    members the architecture says should be equal.  Two times whose relative
    difference is below it are a tie (the rule of results/synth)."""
    pct: Fraction
    sets: tuple[str, ...]
    rows: tuple[dict[str, str], ...] = ()   # the variation.csv rows of those sets

    def within(self, value: Fraction, best: Fraction) -> bool:
        """Whether ``value`` exceeds ``best`` by no more than the variation."""
        return value <= best * (1 + self.pct / 100)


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


def recorded_rtl(*records: dict) -> dict[str, str] | None:
    """The ``rtl/`` files and SHA-256 that the first of ``records`` naming any
    (under one of ``ROBOT_RTL_KEYS``) says it simulated; None when none does."""
    for record in records:
        for key in ROBOT_RTL_KEYS:
            files = record.get(key)
            if isinstance(files, dict):
                return {f: h for f, h in files.items() if f.startswith("rtl/")}
    return None


def rtl_revision(recorded: dict[str, str] | None,
                 current: dict[str, str]) -> tuple[str, tuple[str, ...]]:
    """``(CURRENT_RTL, ())`` when ``recorded`` names every current RTL source
    with its current hash and nothing else; ``(OTHER_RTL, differing files)``
    otherwise; ``(NOT_RECORDED, ())`` without a record.  The file list
    ``rtl/files.f`` is compared only when the record names it."""
    if recorded is None:
        return NOT_RECORDED, ()
    wanted = {f: h for f, h in current.items() if f != FILELIST_NAME or f in recorded}
    differ = tuple(sorted(f for f in set(recorded) | set(wanted)
                          if recorded.get(f) != wanted.get(f)))
    return (OTHER_RTL, differ) if differ else (CURRENT_RTL, ())


def load_closed_loops(current: dict[str, str] | None = None) -> dict[str, ClosedLoop]:
    """The robot demo's RTL-in-the-loop runs by configuration (none without a
    demo run), each with the RTL revision its record states against ``current``
    (default: the RTL as it is now)."""
    if not ROBOT_METRICS_PATH.is_file():
        return {}
    metrics = json.loads(ROBOT_METRICS_PATH.read_text())
    current = current_rtl() if current is None else current
    out = {}
    for r in metrics["runs"]:
        if r.get("backend") != "rtl":
            continue
        rtl, differ = rtl_revision(recorded_rtl(r, metrics.get("provenance", {})), current)
        out[r["config"]] = dataclasses.replace(closed_loop(rec.ROOT / r["trace_csv"]),
                                               rtl=rtl, rtl_differing=differ)
    return out


def robot_revision_text(loops: dict[str, ClosedLoop]) -> str:
    """One clause per RTL revision state of the robot traces, naming the
    configurations: "lut256, fold14 and pipe14: not recorded ..."."""
    states: dict[tuple[str, tuple[str, ...]], list[str]] = {}
    for name, loop in loops.items():
        states.setdefault((loop.rtl, loop.rtl_differing), []).append(name)
    source = rec.relative(ROBOT_METRICS_PATH)
    parts = []
    for (rtl, differ), names in states.items():
        what = {CURRENT_RTL: "the current RTL (the RTL SHA-256 recorded in "
                             f"{source} equal the current files)",
                OTHER_RTL: f"another RTL revision ({len(differ)} files differ from the "
                           f"current RTL: {', '.join(differ)})",
                NOT_RECORDED: f"an RTL revision that {source} does not record (no RTL SHA-256 "
                              "in the run or its provenance), so possibly not the current "
                              "one"}[rtl]
        parts.append(f"{', '.join(names)}: {what}")
    return "; ".join(parts)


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
                        frozenset(r["config"] for r in rows), row.get("period_rule", ""))


def load_period_variation() -> PeriodVariation | None:
    """The project's period tie threshold (syn/variation.py, the one
    definition), exact from the ``min`` and ``max`` of the ``period_ns`` set of
    ``variation.csv`` that sets it (None without the file or the set)."""
    threshold = tie_rule.read(VARIATION_PATH).get(tie_rule.PERIOD)
    if threshold is None:
        return None
    rows = tuple(r for r in rec.read_csv(VARIATION_PATH)
                 if r["quantity"] == tie_rule.PERIOD and r.get("sets_threshold") == "yes")
    return PeriodVariation(100 * (threshold.ratio - 1), (threshold.set,), rows)


def clock_limiter(row: dict[str, str]) -> str:
    """Path class and pipeline stage that fail first one ladder step below the
    achieved period ("in2reg rot_rotation"; "=" joins a tie), or "" when the
    achieved-clock file does not say."""
    parts = [row.get("limiting_class_at_first_fail", ""),
             row.get("limiting_stage_at_first_fail", "")]
    return " ".join(p for p in parts if p)


FAILS, ZERO_SLACK, MET = "fails", "zero slack", "met"
INPUT_DEPENDENT = (FAILS, ZERO_SLACK)   # input path states that can hold the clock


def input_path_state(slack: str) -> str:
    """The input path one ladder step below the achieved period, from its worst
    slack as results/synth prints it: ``fails`` when negative (``-0.000`` is a
    violation below 0.5 ps), ``zero slack`` at ``0.000``, ``met`` when positive,
    "" without a value."""
    if slack == "":
        return ""
    if slack.startswith("-"):
        return FAILS
    return ZERO_SLACK if Fraction(slack) == 0 else MET


def load_input_ablation(achieved: dict[str, dict[str, str]]) -> list[dict[str, str]]:
    """Configurations the synthesis track also ran with every input path declared
    false: both achieved periods, what limits each, and the slacks of the
    constrained run one step below its achieved period (``achieved_clock_ablation.csv``)."""
    if not ABLATION_PATH.is_file():
        return []
    out = []
    for r in rec.read_csv(ABLATION_PATH):
        if r.get("variant") != INPUTS_ABLATION_VARIANT or not r["achieved_period_ns"]:
            continue
        base = r["config"].removesuffix(f"-{INPUTS_ABLATION_VARIANT}")
        constrained = achieved.get(base)
        if constrained is None or not constrained["achieved_period_ns"]:
            continue
        out.append({"config": base,
                    "achieved_period_ns": constrained["achieved_period_ns"],
                    "clock_limiter": clock_limiter(constrained),
                    "first_fail_below_ns": constrained.get("first_fail_below_ns", ""),
                    "reg2reg_slack_at_first_fail_ns":
                        constrained.get("reg2reg_slack_at_first_fail_ns", ""),
                    "in2reg_slack_at_first_fail_ns":
                        constrained.get("in2reg_slack_at_first_fail_ns", ""),
                    "inputs_false_period_ns": r["achieved_period_ns"],
                    "inputs_false_clock_limiter": clock_limiter(r),
                    "source": f"{rec.relative(ABLATION_PATH)}: {r['config']}"})
    return out


def current_rtl() -> dict[str, str]:
    """SHA-256 of ``rtl/files.f`` and of every file it lists, as they are now."""
    files = [rtlsim.FILELIST, *rtlsim.rtl_sources()]
    return {rec.relative(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}


def load_revisions(current: dict[str, str],
                   campaigns: tuple[str, ...] | None = None) -> dict[str, Revision]:
    """Per synthesis campaign of ``rtl_sources.csv`` (by default those that feed
    clocks): did it read ``current``?  A campaign missing from the file maps to a
    not-current revision."""
    recorded: dict[str, dict[str, str]] = {}
    if RTL_SOURCES_PATH.is_file():
        for r in rec.read_csv(RTL_SOURCES_PATH):
            recorded.setdefault(r["campaign"], {})[r["file"]] = r["sha256"]
    out = {}
    for campaign in campaigns or (*ACHIEVED_CAMPAIGN.values(), COMMON_CAMPAIGN):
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
                 row["stage"], CURRENT_RTL if revision is not None else "", clock_limiter(row),
                 row.get("first_fail_below_ns", ""), row.get("bracket_pct", ""),
                 row.get("reg2reg_slack_at_first_fail_ns", ""),
                 row.get("in2reg_slack_at_first_fail_ns", ""))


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
    "check_robot_latencies": "closed-loop forward and inverse latencies of the robot trace "
                             "(of the RTL revision in robot_rtl) equal the stream latencies "
                             "measured here (n/a without a robot run)",
    "check_robot_handoff": "robot hand-off, span and period (trace of the revision in "
                           "robot_rtl) equal the hand-off model (n/a without a robot run)",
    "clock_rtl": "post-synthesis clock: whether its synthesis campaign read the current RTL "
                 "(current) or another revision (other revision: the clock is left out); "
                 "empty for the assumed clock",
    "tick_idle_pct": "100 - tick_share_pct: share of the tick budget in which the core has no "
                     "transform of a single joint in flight",
    "clock_limiter": "achieved post-synthesis clock: path class (reg2reg, in2reg) and pipeline "
                     "stage that fail first one ladder step below the achieved period "
                     "(results/synth achieved-clock files, limiting_class_at_first_fail and "
                     "limiting_stage_at_first_fail; '=' joins paths results/synth counts as "
                     "tied); empty for the other clocks",
    "robot_rtl": "RTL revision of the robot trace the robot_* columns and checks compare with: "
                 "current (the RTL SHA-256 recorded in results/robot/metrics.json equal the "
                 "current RTL file by file), other revision, or not recorded (metrics.json names "
                 "no RTL SHA-256 for the run); empty without a robot run",
    "first_fail_below_ns": "achieved post-synthesis clock: the first failing ladder period "
                           "below the achieved one, ns (results/synth); empty for the other "
                           "clocks",
    "period_bracket_pct": "achieved clock: (achieved - first failing period) / achieved "
                          "period, % (results/synth bracket_pct): the true limit lies within "
                          "this step below the achieved period",
    "reg2reg_slack_at_first_fail_ns": "achieved clock: worst register-to-register slack at "
                                      "first_fail_below_ns, ns (results/synth)",
    "in2reg_slack_at_first_fail_ns": "achieved clock: worst input-to-register slack at "
                                     "first_fail_below_ns, ns (results/synth; its arrival "
                                     "includes the input delay the synthesis flow assumes)",
    "input_path_at_first_fail": "achieved clock: the input path one step below the achieved "
                                "period: fails (in2reg slack negative, -0.000 included), zero "
                                "slack (0.000) or met (positive); fails and zero slack mean that "
                                "the achieved clock may depend on the input delay",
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
    return {"robot_rtl": loop.rtl or NOT_RECORDED,
            "robot_latency_forward": _spread(loop.latency_forward),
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
        row.update(synthesis_cells(clock))
    return row


def synthesis_cells(clock: Clock) -> dict[str, str]:
    """What results/synth says limits an achieved clock (empty for the others)."""
    return {"clock_limiter": clock.limiter, "first_fail_below_ns": clock.first_fail_ns,
            "period_bracket_pct": clock.bracket_pct,
            "reg2reg_slack_at_first_fail_ns": clock.reg2reg_slack,
            "in2reg_slack_at_first_fail_ns": clock.in2reg_slack,
            "input_path_at_first_fail": input_path_state(clock.in2reg_slack)}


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
             SYNTH_SUMMARY_PATH, RTL_SOURCES_PATH, VARIATION_PATH, ABLATION_PATH, ROBOT_PATH]
    if loops_present:
        runs = json.loads(ROBOT_METRICS_PATH.read_text())["runs"]
        paths += [ROBOT_METRICS_PATH, *(rec.ROOT / r["trace_csv"] for r in runs
                                        if r.get("backend") == "rtl")]
    return [p for p in paths if p.is_file()]


def current_ablation(achieved: dict[str, dict[str, str]], revisions: dict[str, Revision],
                     ablation_revision: Revision) -> tuple[list[dict[str, str]], str]:
    """The input-path ablation rows when the ablation campaign and every
    achieved-clock campaign read the current RTL, else none and the reason."""
    stale = [r for r in (*revisions.values(), ablation_revision)
             if r.campaign != COMMON_CAMPAIGN and not r.current]
    if stale:
        return [], "; ".join(r.why() for r in stale)
    return load_input_ablation(achieved), ""


def make_record(paths: list[Path], current: dict[str, str],
                revisions: dict[str, Revision], common: CommonPeriod | None = None,
                variation: PeriodVariation | None = None,
                ablation: tuple[list[dict[str, str]], str] = ([], ""),
                loops: dict[str, ClosedLoop] | None = None) -> dict:
    """Provenance of the step, and the facts the README quotes that are not
    columns of workload.csv: the common period's rule, the period variation, the
    input-path ablation (``current_ablation``) and the RTL revision of the robot
    traces."""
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
        "common_period_rule": common.rule if common is not None else "",
        "period_variation": None if variation is None else {
            "pct": f"{float(variation.pct):.3f}", "sets": list(variation.sets),
            "defining_rows": [{k: r.get(k, "") for k in ("set", "why_equal", "members", "min",
                                                         "min_config", "max", "max_config")}
                              for r in variation.rows],
            "source": rec.relative(VARIATION_PATH),
            "rule": "two times are a tie when the larger exceeds the smaller by no more than "
                    "pct percent (the tie rule of results/synth)"},
        "inputs_false_ablation": {
            "campaign": ABLATION_CAMPAIGN, "rows": ablation[0],
            "left_out": ablation[1],
            "note": "every input path declared false in synthesis; a different constraint set, "
                    "quoted beside the tables, never used in them"},
        "robot_traces": {
            "source": rec.relative(ROBOT_METRICS_PATH),
            "runs": {name: {"rtl": loop.rtl, "differing_files": list(loop.rtl_differing)}
                     for name, loop in (loops or {}).items()},
            "rule": "a robot trace describes the current RTL only when the RTL SHA-256 that "
                    f"metrics.json records for its run (keys {', '.join(ROBOT_RTL_KEYS)}, in the "
                    "run or its provenance) equal the current RTL file by file; the comparison "
                    "with any other trace is quoted with its revision state"},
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
    headers = ["Config", "RTL of the robot trace", "Forward / inverse latency, stream (measured)",
               "Forward / inverse latency, robot loop (measured)",
               "Hand-off (edges): model / robot loop (measured)",
               "Forward input to inverse output (edges): estimate / robot loop",
               "Update period (edges): estimate / robot loop", "Latencies equal",
               "Hand-off model holds"]
    body = [[n, r["robot_rtl"], f"{r['measured_latency_forward']} / {r['measured_latency_inverse']}",
             f"{r['robot_latency_forward']} / {r['robot_latency_inverse']}",
             f"{r['handoff_edges_model']} / {r['robot_handoff_edges']}",
             f"{r['joint_update_handoff_cycles']} / {r['robot_span_edges']}",
             f"{r['joint_period_handoff_cycles']} / {r['robot_period_edges']}",
             r["check_robot_latencies"], r["check_robot_handoff"]]
            for n, r in one.items()]
    return table(headers, body, [False, False, True, True, True, True, True, False, False])


def robot_note(rows: list[dict[str, str]]) -> str:
    """What the robot traces are, when any of them is not of the current RTL."""
    stale = list(dict.fromkeys(r["config"] for r in rows
                               if r["robot_span_edges"] and r["robot_rtl"] != CURRENT_RTL))
    if not stale:
        return ""
    names = stale[0] if len(stale) == 1 else ", ".join(stale[:-1]) + " and " + stale[-1]
    return (f"The robot traces of {names} are not known to come from the RTL "
            "measured here (column *RTL of the robot trace*, `robot_rtl`; "
            "`workload_record.json`: `robot_traces`): the table compares the stream "
            "measurements of the current RTL with those traces; it does not measure the "
            "closed loop of the current RTL.\n\n")


def missing_clocks(rows: list[dict[str, str]]) -> list[str]:
    """Why rows have no clock: one entry per reason (``clock_source``), naming
    the configurations it applies to."""
    reasons: dict[str, list[str]] = {}
    for r in rows:
        if not r["clock_mhz"]:
            reasons.setdefault(r["clock_source"], []).append(r["config"])
    return [f"{', '.join(dict.fromkeys(names))}: {reason}" for reason, names in reasons.items()]


def clock_notes(rows: list[dict[str, str]], common_rule: str = "") -> str:
    """One line per clock label: where it comes from and, if post-synthesis, its
    stage; ``common_rule`` is how the synthesis track chose the common period."""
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
            rule = (f"chosen as the {common_rule} (`period_rule`)" if common_rule
                    else "chosen as `results/synth/README.md` describes")
            line = (f"- *{label}*: f = 1 / `common_period_ns` of the `{COMMON_CAMPAIGN}` "
                    "campaign in `results/synth/campaigns.csv`, the one period at which the "
                    f"synthesis track ran every configuration of that campaign, {rule}; a "
                    f"configuration has it when its `{COMMON_CAMPAIGN}` row in "
                    "`synth_summary.csv` met timing.")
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
        *(["\n### Turnaround between the two transactions: model and robot loop\n\n",
           robot_note(rows), robot] if robot else []),
    ])


def markdown(rows: list[dict[str, str]], tick: Tick, unmeasured: list[str],
             common_rule: str = "") -> str:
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
        "minimum of the registered interface; the robot demo's closed loop measures it, on "
        "the RTL revision its traces record (`robot_rtl`). "
        f"Control tick: {float(tick.rate_hz) / 1000:g} kHz, transform budget "
        f"{float(tick.budget_s) * 1e6:g} us per tick (`params/robot.json`).\n\n",
        "Clocks:\n\n", clock_notes(rows, common_rule), "\n", tables(rows), missing,
    ])


# --------------------------------------------------------------------------
# Figure
# --------------------------------------------------------------------------

def _order(m: Measured) -> tuple:
    return (m.cfg.arch_code, tuple(m.cfg.defines.values()))


def figure_clocks(measured: list[Measured], assumed: Clock,
                  achieved: dict[str, Clock] | None) -> tuple[dict[str, Fraction], str]:
    """The clock that converts each configuration's cycles in the time panels,
    and its label: the achieved clock of every configuration that has one of the
    current RTL; the assumed clock for all of them when none has one, so that a
    time panel never mixes the two."""
    hz = {m.cfg.name: c.hz for m in measured
          if (c := (achieved or {}).get(m.cfg.name)) is not None and c.hz is not None}
    if hz:
        return hz, ("each configuration's achieved post-synthesis clock (results/synth, "
                    "pre-layout STA)")
    return {m.cfg.name: assumed.hz for m in measured}, f"the {assumed.label} clock"


def figure(measured: list[Measured], assumed: Clock,
           achieved: dict[str, Clock] | None = None) -> Figure:
    """Four panels on one configuration axis: the isolated joint update in cycles
    and in ns, and the stream rate in transforms per cycle and in million per
    second.  Times use ``figure_clocks``; a configuration without that clock
    gets no bar in the time panels."""
    items = sorted(measured, key=_order, reverse=True)       # first configuration on top
    y = list(range(len(items)))
    names = [m.cfg.name + ("  (default)" if m.role == "default" else "") for m in items]
    colors = [st.family_color(m.cfg.arch) for m in items]
    hz, clocks = figure_clocks(measured, assumed, achieved)
    fig = Figure(figsize=(18, 0.32 * len(items) + 2.3), facecolor=st.SURFACE)
    FigureCanvasAgg(fig)
    axes = fig.subplots(1, 4, sharey=True)

    def ns(m: Measured) -> float | None:
        f = hz.get(m.cfg.name)
        return None if f is None else float(Fraction(m.joint_cycles * 10**9) / f)

    def mtps(m: Measured) -> float | None:
        f = hz.get(m.cfg.name)
        return None if f is None else float(f / m.ii / 10**6)

    def mhz(m: Measured) -> str:
        return f"{float(hz[m.cfg.name]) / 10**6:.1f} MHz"

    panels = [
        ("(a) Single loop: forward + inverse latency",
         "cycles per isolated joint update (measured; lower is better)",
         [m.joint_cycles for m in items], lambda m, v: f"{v:g}"),
        ("(b) Single loop: the same in time",
         "ns per isolated joint update at the clock in each label (lower is better)",
         [ns(m) for m in items], lambda m, v: f"{v:.1f} ns at {mhz(m)}"),
        ("(c) Stream of independent transforms: 1 / II",
         "transforms per cycle after start-up (measured; higher is better)",
         [1 / m.ii for m in items], lambda m, v: f"1/{m.ii}"),
        ("(d) Stream: the same in time",
         "million transforms per second at the clock in (b) (higher is better)",
         [mtps(m) for m in items], lambda m, v: f"{v:.1f} M/s"),
    ]
    for ax, (title, xlabel, values, note) in zip(axes, panels):
        st.style_axes(ax, grid_axis="x")
        drawn = [v for v in values if v is not None]
        top = max(drawn) if drawn else 1.0
        ax.barh([yi for yi, v in zip(y, values) if v is not None], drawn,
                color=[c for c, v in zip(colors, values) if v is not None], height=0.62)
        for yi, value, m in zip(y, values, items):
            text = "no clock" if value is None else note(m, value)
            ax.text((value or 0) + top * 0.015, yi, text, va="center", fontsize=7.5,
                    color=st.INK_SECONDARY)
        ax.set_xlim(0, top * 1.6)
        ax.set_ylim(-0.7, len(items) - 0.3)
        ax.set_xticks([t for t in ax.get_xticks() if 0 <= t <= top * 1.0001])
        ax.set_title(title, loc="left", fontsize=10, color=st.INK)
        ax.set_xlabel(xlabel, fontsize=8.5, color=st.INK_SECONDARY)
    axes[0].set_yticks(y)
    axes[0].set_yticklabels(names, fontsize=9)
    fig.suptitle("Single feedback loop against a stream of independent transforms\n"
                 "(a), (c): measured cycles (RTL simulation); (b), (d): the same cycles at "
                 f"{clocks}", x=0.01, ha="left", fontsize=12, color=st.INK)
    fig.tight_layout(rect=(0, 0, 1, 0.985))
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
    loops = load_closed_loops(current)
    achieved, common = load_achieved(), load_common()
    rows = build_rows(measured, tick, assumed, achieved, common, loops, revisions)
    ablation = current_ablation(achieved, revisions,
                                load_revisions(current, (ABLATION_CAMPAIGN,))[ABLATION_CAMPAIGN])
    rec.write_csv(CSV_PATH, list(COLUMNS), rows)
    rec.write_json(RECORD_PATH, make_record(inputs_read(bool(loops)), current, revisions, common,
                                            load_period_variation(), ablation, loops))
    rec.write_text(MD_PATH, markdown(rows, tick, unmeasured, common.rule))
    st.save(figure(measured, assumed[0], {m.cfg.name: achieved_clock(m.cfg.name, achieved, revisions)
                                          for m in measured}), FIGURE_PATH)
    print(f"{len(rows)} rows written to {rec.relative(CSV_PATH)}"
          + (f"; no measurement for {', '.join(unmeasured)}" if unmeasured else ""))
    if loops:
        print(f"robot traces: {robot_revision_text(loops)}")
    disagree = sorted({r["config"] for r in rows if cm.FAIL in (r["check_robot_latencies"],
                                                                 r["check_robot_handoff"])})
    if disagree:
        print(f"robot closed loop differs from the measured latencies or the hand-off model: "
              f"{disagree}")
    return 1 if unmeasured or disagree else 0


if __name__ == "__main__":
    sys.exit(main())
