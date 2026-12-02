"""Measured numbers the overview figures take from other tracks, read when
the figures are drawn.

    results/synth/synth_summary.csv            cell areas (campaigns common, sweep, extension)
    results/synth/achieved_clock.csv           post-synthesis achieved period (campaign sweep)
    results/synth/achieved_clock_extension.csv the same for the arch-extension rows
    results/synth/achieved_clock_ablation.csv  the same with the data-input paths untimed
    results/synth/critical_paths.csv           what fails one ladder step below the achieved period
    results/synth/variation.csv                how far synthesis alone moves area and achieved period
    results/synth/flow_record.txt              the input and output delay of every run
    results/synth/rtl_sources.csv              SHA-256 of the RTL each synthesis campaign read
    results/pnr/achieved_clock.csv             post-route achieved period (campaign ladder)
    results/pnr/raw/ladder/rtl_hashes.json     SHA-256 of the RTL that campaign implemented
    results/tests/summary_vcs.csv              latency and II observed by the RTL regression
    results/tests/versions_vcs.json            SHA-256 of the sources that regression simulated

Nothing here is a constant copied from those files.  Every file read is
recorded with its SHA-256 (or as absent), and a number is used only when the
campaign that produced it recorded the RTL of this revision: the SHA-256 of
rtl/files.f and of every file it lists, as syn/run_synth.py records them.
Numbers of another revision, of an unrecorded one, or of a file that is
absent are left out, and `Measured.notes` says which and why.  The
throughput, the area comparisons and the spreads are derived (from measured
and designed values), and labelled so.

Areas are compared at every clock constraint at which all five cores close
timing, not at one only (`Measured.at_constraint`).  A difference between
two cores counts as resolved when it is larger than the project's area tie
threshold (syn/variation.py, read from variation.csv): the widest spread of
the one block whose RTL is identical in every core that has it,
park_datapath (u_dp), over the met runs at one constraint.  The spread at
each constraint is shown too, computed by the same definition.  Sets of whole
cores that differ in hardware (rfold N, for example, multiplies by a
different constant X0[N] for every N) are not used for the threshold.
"""
from __future__ import annotations

import csv
import hashlib
import itertools
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from parkfx.config import Config
from syn import variation as tie_rule

ROOT = Path(__file__).resolve().parents[2]
OVERVIEW_CONFIGS = tuple(Config.from_name(n) for n in
                         ("lut256", "fold14", "pipe14", "rfold14", "rpipe14"))

SYNTH = "results/synth"
PNR = "results/pnr"
SYNTH_SUMMARY = f"{SYNTH}/synth_summary.csv"
SYNTH_ACHIEVED = f"{SYNTH}/achieved_clock.csv"
SYNTH_ACHIEVED_EXT = f"{SYNTH}/achieved_clock_extension.csv"
SYNTH_ABLATION = f"{SYNTH}/achieved_clock_ablation.csv"
SYNTH_RTL = f"{SYNTH}/rtl_sources.csv"
SYNTH_CRITICAL = f"{SYNTH}/critical_paths.csv"
SYNTH_VARIATION = f"{SYNTH}/variation.csv"
SYNTH_FLOW = f"{SYNTH}/flow_record.txt"
PNR_ACHIEVED = f"{PNR}/achieved_clock.csv"
PNR_CAMPAIGN = "ladder"
PNR_RTL = f"{PNR}/raw/{PNR_CAMPAIGN}/rtl_hashes.json"
TESTS_SUMMARY = "results/tests/summary_vcs.csv"
TESTS_VERSIONS = "results/tests/versions_vcs.json"
INPUT_FILES = (SYNTH_SUMMARY, SYNTH_ACHIEVED, SYNTH_ACHIEVED_EXT, SYNTH_ABLATION, SYNTH_CRITICAL,
               SYNTH_VARIATION, SYNTH_FLOW, SYNTH_RTL, PNR_ACHIEVED, PNR_RTL, TESTS_SUMMARY,
               TESTS_VERSIONS)
# variation.csv is derived from these campaigns; the overview uses its sets of
# achieved periods only.
VARIATION_CAMPAIGNS = ("common", "sweep", "extension")
# Campaigns whose default builds give the areas at each constraint, in order of
# preference when a configuration was run at the same constraint by several.
AREA_CAMPAIGNS = ("common", "sweep", "extension")
# The ablation that declares every path from a data input false (CONSTRAIN_INPUTS = 0).
UNTIMED_VARIANT, UNTIMED_CAMPAIGN = "inputs0", "inputs"
IO_DELAY = re.compile(r"input and output delay ([0-9.]+) x period")
# Area comparisons the overview figures state (derived from the areas at one
# constraint): (configuration, reference, what changes, what stays).
AREA_PAIRS = (("rfold14", "fold14", "rotator", "folded"),
              ("rpipe14", "pipe14", "rotator", "pipelined"),
              ("pipe14", "fold14", "pipelined", "CORDIC + multipliers"),
              ("rpipe14", "rfold14", "pipelined", "rotator"))
AREA_CHANGES = {"rotator": "rotator instead of CORDIC coefficients + 4 multipliers",
                "pipelined": "pipelined instead of folded"}
CURRENT, OTHER, UNRECORDED, ABSENT = ("this revision", "another revision", "not recorded",
                                      "absent")


def _rtl_reason(who: str, status: str, record: str) -> str:
    """Why a campaign's numbers are left out: '<who> measured another revision ...'."""
    if status == OTHER:
        return f"{who} measured another revision of the RTL ({record})."
    return f"{who} has no RTL record in {record}."


# Area columns of synth_summary.csv whose sum is the total cell area.
AREA_PARTS = (("area_datapath_um2", "multiplier datapath (u_dp)"),
              ("area_trig_engine_um2", "trig engine without ROM (u_trig)"),
              ("area_rom_um2", "sine ROMs (u_rom_a, u_rom_b)"),
              ("area_rotator_um2", "rotator (u_rot)"),
              ("area_remainder_um2", "top level"))
AREA_TOLERANCE_UM2 = 0.06   # the parts are rounded to 0.01 um^2 each
# The four multipliers inside u_dp: combinational cells of u_dp in the fan-in of
# the four product registers (the synthesis track's cone, filtered to u_dp, so
# it is part of area_datapath_um2).
MULT_COLUMN = "area_dp_products_um2"
# What critical_paths.csv says about the first failing period below the achieved one.
LIMITER_COLUMNS = ("limiting_stage_at_first_fail", "limiting_class_at_first_fail",
                   "failing_stages_at_first_fail", "reg2reg_slack_at_first_fail_ns",
                   "in2reg_slack_at_first_fail_ns")


@dataclass(frozen=True)
class Input:
    path: str          # repository-relative
    sha256: str        # of the file's bytes; "" when absent
    describes: str     # the RTL revision(s) the file's numbers belong to
    used_for: str      # what the overview took from it, or why nothing


@dataclass(frozen=True)
class Value:
    config: str
    quantity: str
    value: str         # as written in the source, or as derived here
    unit: str
    kind: str          # measured | derived | constraint | condition
    conditions: str    # stage, corner, constraint: what makes values comparable
    source: str        # file
    row: str           # which row of the file


@dataclass
class Measured:
    inputs: list[Input] = field(default_factory=list)
    values: list[Value] = field(default_factory=list)
    # Areas and area comparisons at every constraint where all five close:
    # (period_constraint_ns, value), in rising period.
    at_constraint: list[tuple[str, Value]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    rtl_digest: str = ""
    # The project's tie thresholds (syn/variation.py, read from variation.csv),
    # when that file describes this RTL: the set of achieved periods that
    # defines the period threshold (min and max as numbers), and the area
    # threshold (a variation.Threshold).
    variation_period: dict | None = None
    variation_area: object = None

    def get(self, config: str, quantity: str) -> Value | None:
        return next((v for v in self.values if v.config == config and v.quantity == quantity),
                    None)

    def number(self, config: str, quantity: str) -> float | None:
        v = self.get(config, quantity)
        return None if v is None else float(v.value)

    def periods(self) -> list[str]:
        """The constraints of at_constraint, rising."""
        return list(dict.fromkeys(p for p, _ in self.at_constraint))

    def at(self, period: str, config: str, quantity: str) -> Value | None:
        return next((v for p, v in self.at_constraint
                     if p == period and v.config == config and v.quantity == quantity), None)


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def current_rtl(root: Path) -> dict[str, str]:
    """SHA-256 of rtl/files.f and of every file it lists, keyed by the
    repository-relative path (the record of syn/run_synth.py)."""
    lines = (root / "rtl" / "files.f").read_text().splitlines()
    files = ["rtl/files.f"] + [ln.strip() for ln in lines
                               if ln.strip() and not ln.strip().startswith(("#", "//"))]
    return {rel: sha256_file(root / rel) for rel in files}


def rtl_digest(hashes: dict[str, str]) -> str:
    """One digest for a set of file hashes: SHA-256 of the sorted 'path sha' lines."""
    text = "".join(f"{p} {h}\n" for p, h in sorted(hashes.items()))
    return hashlib.sha256(text.encode()).hexdigest()


def read_csv(path: Path) -> list[dict[str, str]]:
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def _default_hold(row: dict) -> bool:
    """A row of the default build: HOLD_COEF = 1 (or a column that does not apply)."""
    return row.get("hold_coef", "") in ("", "1")


def _default_build(row: dict) -> bool:
    """No ablation variant (HOLD_COEF = 0, inputs untimed) and the default hold."""
    return _default_hold(row) and row.get("variant", "") == ""


def _fmt_period(text: str) -> str:
    return f"{float(text):.3f}"


def failing(slack: str) -> bool:
    """A slack as the synthesis track writes it fails when it is negative,
    including -0.000 (a violation below the report's 1 ps resolution)."""
    return slack.strip().startswith("-")


class _Omissions:
    """Numbers left out, grouped by reason: 'No area of lut256, fold14: ...'."""

    def __init__(self):
        self.by_reason: dict[tuple[str, str], list[str]] = {}

    def add(self, what: str, config: str, reason: str) -> None:
        self.by_reason.setdefault((what, reason), []).append(config)

    def notes(self) -> list[str]:
        return [f"No {what} of {', '.join(configs)}: {reason}"
                for (what, reason), configs in self.by_reason.items()]


def read_measured(root: Path = ROOT) -> Measured:
    """Everything the overview figures may draw from results/synth, results/pnr
    and results/tests."""
    m = Measured()
    left_out = _Omissions()
    rtl = current_rtl(root)
    m.rtl_digest = rtl_digest(rtl)
    present = {rel: (root / rel).is_file() for rel in INPUT_FILES}
    used: dict[str, list[str]] = {rel: [] for rel in INPUT_FILES}
    describes: dict[str, str] = {rel: "" for rel in INPUT_FILES}

    # ---- which campaigns measured this revision
    synth_status: dict[str, str] = {}
    if present[SYNTH_RTL]:
        recorded: dict[str, dict[str, str]] = {}
        for r in read_csv(root / SYNTH_RTL):
            recorded.setdefault(r["campaign"], {})[r["file"]] = r["sha256"]
        synth_status = {camp: CURRENT if h == rtl else OTHER for camp, h in recorded.items()}
        describes[SYNTH_RTL] = "; ".join(f"campaign {c}: {s}" for c, s in synth_status.items())
        used[SYNTH_RTL].append("RTL check of the synthesis campaigns")

    def campaign_status(camp: str) -> str:
        if not present[SYNTH_RTL]:
            return UNRECORDED
        return synth_status.get(camp, UNRECORDED)

    pnr_status = ABSENT
    if present[PNR_RTL]:
        pnr_status = CURRENT if json.loads((root / PNR_RTL).read_text()) == rtl else OTHER
        describes[PNR_RTL] = f"campaign {PNR_CAMPAIGN}: {pnr_status}"
        used[PNR_RTL].append(f"RTL check of the place-and-route campaign {PNR_CAMPAIGN}")
    elif present[PNR_ACHIEVED]:
        pnr_status = UNRECORDED

    # ---- areas at the common clock constraint
    summary = read_csv(root / SYNTH_SUMMARY) if present[SYNTH_SUMMARY] else []
    if summary:
        campaigns = dict.fromkeys(r["campaign"] for r in summary)
        describes[SYNTH_SUMMARY] = "; ".join(f"campaign {c}: {campaign_status(c)}"
                                             for c in campaigns)
    common = [r for r in summary if r["campaign"] == "common"]
    periods = sorted({r["period_constraint_ns"] for r in common})
    if not present[SYNTH_SUMMARY]:
        m.notes.append(f"No areas: {SYNTH_SUMMARY} is absent.")
    elif len(periods) != 1:
        m.notes.append(f"No areas: {SYNTH_SUMMARY} holds {len(periods)} periods of campaign "
                       "common, not one common clock constraint.")
    else:
        period = periods[0]
        for cfg in OVERVIEW_CONFIGS:
            rows = [r for r in summary if r["config"] == cfg.name and _default_build(r)
                    and r["campaign"] in ("common", "extension")
                    and r["period_constraint_ns"] == period]
            rows.sort(key=lambda r: r["campaign"] != "common")      # common first
            if not rows:
                left_out.add("area", cfg.name, f"no run at the common constraint "
                             f"{_fmt_period(period)} ns in {SYNTH_SUMMARY}.")
                continue
            row = rows[0]
            status = campaign_status(row["campaign"])
            if status != CURRENT:
                left_out.add("area", cfg.name, _rtl_reason(
                    f"synthesis campaign {row['campaign']}", status, SYNTH_RTL))
                continue
            where = (f"campaign {row['campaign']}, "
                     f"period_constraint_ns {row['period_constraint_ns']}")
            cond = (f"post-synthesis (Design Compiler {row.get('dc_version', '')}), "
                    f"{row.get('library', '')}, clock constraint {_fmt_period(period)} ns")
            m.values.append(Value(cfg.name, "period_constraint_ns", _fmt_period(period), "ns",
                                  "constraint", cond, SYNTH_SUMMARY, where))
            m.values.append(Value(cfg.name, "timing_met", row["met"], "", "measured", cond,
                                  SYNTH_SUMMARY, where))
            m.values.append(Value(cfg.name, "area_total_cell_um2", row["area_total_cell_um2"],
                                  "um^2", "measured", cond, SYNTH_SUMMARY, where))
            parts = {col: row.get(col, "") or "0" for col, _ in AREA_PARTS}
            total = float(row["area_total_cell_um2"])
            if abs(sum(float(v) for v in parts.values()) - total) <= AREA_TOLERANCE_UM2:
                for col, value in parts.items():
                    m.values.append(Value(cfg.name, col, value, "um^2", "measured", cond,
                                          SYNTH_SUMMARY, where))
                _multipliers(m, cfg.name, row, float(parts["area_datapath_um2"]), cond, where)
            else:
                m.notes.append(f"No area breakdown of {cfg.name}: the parts in {SYNTH_SUMMARY} "
                               f"do not add up to its total {row['area_total_cell_um2']} um^2.")
            used[SYNTH_SUMMARY].append(f"{cfg.name} areas ({row['campaign']})")
        _conditions(m, [r for r in common if r["config"] in {c.name for c in OVERVIEW_CONFIGS}
                        and _default_build(r) and campaign_status(r["campaign"]) == CURRENT])
    m.variation_period, m.variation_area = _read_variation(root, present, describes, used,
                                                            campaign_status, m)
    _areas_by_constraint(m, summary, campaign_status, used, m.variation_area)

    # ---- achieved post-synthesis periods and what fails one ladder step below
    for rel, camp in ((SYNTH_ACHIEVED, "sweep"), (SYNTH_ACHIEVED_EXT, "extension")):
        if present[rel]:
            describes[rel] = f"campaign {camp}: {campaign_status(camp)}"
    critical = read_csv(root / SYNTH_CRITICAL) if present[SYNTH_CRITICAL] else []
    if present[SYNTH_CRITICAL]:
        describes[SYNTH_CRITICAL] = "; ".join(
            f"achieved rows of campaign {c}: {campaign_status(c)}" for c in ("sweep", "extension"))
    for cfg in OVERVIEW_CONFIGS:
        found = None
        for rel, camp in ((SYNTH_ACHIEVED, "sweep"), (SYNTH_ACHIEVED_EXT, "extension")):
            if not present[rel]:
                continue
            rows = [r for r in read_csv(root / rel) if r["config"] == cfg.name and _default_hold(r)
                    and r.get("achieved_period_ns")]
            if rows:
                found = (rel, camp, rows[0])
                break
        if found is None:
            left_out.add("post-synthesis clock", cfg.name,
                         f"no row in {SYNTH_ACHIEVED} or {SYNTH_ACHIEVED_EXT}.")
            continue
        rel, camp, row = found
        status = campaign_status(camp)
        if status != CURRENT:
            left_out.add("post-synthesis clock", cfg.name, _rtl_reason(
                f"synthesis campaign {camp}", status, SYNTH_RTL))
            continue
        cond = row.get("stage", "post-synthesis")
        where = f"config {cfg.name}"
        period = row["achieved_period_ns"]
        m.values.append(Value(cfg.name, "achieved_period_ns", period, "ns", "measured", cond,
                              rel, where))
        fail = row.get("first_fail_below_ns", "")
        if fail:
            m.values.append(Value(cfg.name, "first_fail_below_ns", fail, "ns", "measured", cond,
                                  rel, where))
            limiter = _limiter(critical, cfg.name, period, fail)
            if limiter is None:
                left_out.add("failing stages", cfg.name,
                             f"no achieved row in {SYNTH_CRITICAL} at {_fmt_period(period)} ns "
                             f"with first failing period {_fmt_period(fail)} ns."
                             if present[SYNTH_CRITICAL] else f"{SYNTH_CRITICAL} is absent.")
            else:
                for col in LIMITER_COLUMNS:
                    m.values.append(Value(
                        cfg.name, col, limiter[col], "ns" if col.endswith("_ns") else "",
                        "measured",
                        f"{cond}; endpoints that fail one ladder step below the achieved "
                        f"period, at {_fmt_period(fail)} ns, grouped by pipeline stage, worst "
                        "first; the stage and path class the synthesis track names as limiting, "
                        "ties within its 5 ps joined by '='; a slack of -0.000 is a violation "
                        "below 0.5 ps", SYNTH_CRITICAL, f"config {cfg.name}, clock achieved"))
                used[SYNTH_CRITICAL].append(f"{cfg.name} failing stages")
        mtps = 1000.0 / (float(period) * cfg.ii)
        m.values.append(Value(cfg.name, "throughput_mtps", f"{mtps:.1f}", "M transforms/s",
                              "derived", f"1 / (achieved_period_ns x II), II = {cfg.ii} (design)",
                              rel, where))
        used[rel].append(f"{cfg.name} achieved period")

    _read_untimed_inputs(root, present, describes, used, campaign_status, left_out, m)
    if present[SYNTH_FLOW]:
        describes[SYNTH_FLOW] = "the synthesis flow of every campaign"
    if any(v.source != SYNTH_FLOW and v.source.startswith(SYNTH) and v.kind == "measured"
           for v in m.values):
        _read_io_delay(root, present, describes, used, m)     # a condition of what is drawn

    # ---- post-route achieved periods
    if present[PNR_ACHIEVED]:
        describes[PNR_ACHIEVED] = f"campaign {PNR_CAMPAIGN}: {pnr_status}"
        rows = [r for r in read_csv(root / PNR_ACHIEVED) if r.get("campaign") == PNR_CAMPAIGN]
        for cfg in OVERVIEW_CONFIGS:
            row = next((r for r in rows if r["config"] == cfg.name and _default_hold(r)
                        and r.get("achieved_period_ns")), None)
            if row is None:
                left_out.add("post-route clock", cfg.name,
                             f"no row of campaign {PNR_CAMPAIGN} in {PNR_ACHIEVED}.")
                continue
            if pnr_status != CURRENT:
                left_out.add("post-route clock", cfg.name, _rtl_reason(
                    f"place-and-route campaign {PNR_CAMPAIGN}", pnr_status, PNR_RTL))
                continue
            m.values.append(Value(cfg.name, "postroute_period_ns", row["achieved_period_ns"], "ns",
                                  "measured", row.get("stage", "post-route"), PNR_ACHIEVED,
                                  f"campaign {PNR_CAMPAIGN}, config {cfg.name}"))
            used[PNR_ACHIEVED].append(f"{cfg.name} post-route period")
            # The periods the measured tool noise does not separate (place-and-route
            # track: quote post-route clocks with it, not as a ranking).
            span = row.get("achieved_range_ns", "")
            if re.fullmatch(r"\d+\.\d+\.\.\d+\.\d+", span):
                m.values.append(Value(cfg.name, "postroute_period_range_ns", span, "ns", "measured",
                                      "achieved periods within the measured tool noise of place and "
                                      f"route ({row.get('achieved_range_why') or 'no other period'})",
                                      PNR_ACHIEVED, f"campaign {PNR_CAMPAIGN}, config {cfg.name}, "
                                      "achieved_range_ns"))
        # The conditions under which every post-route clock above closes: the
        # setup margin IC Compiler optimises to, and the measured tool noise.
        drawn = [r for r in rows if r["config"] in {c.name for c in OVERVIEW_CONFIGS}
                 and _default_hold(r) and r.get("achieved_period_ns")]
        if pnr_status == CURRENT and drawn:
            first = drawn[0]
            for quantity, column, kind, what in (
                    ("postroute_impl_margin_ns", "impl_margin_ns", "condition",
                     "setup margin over sign-off that IC Compiler optimises to"),
                    ("postroute_tool_noise_setup_ns", "tool_noise_setup_ns", "measured",
                     "largest setup-slack change from a change that should not matter (the "
                     "margin 1 ps off; tool noise of place and route, a lower bound)")):
                if all(r.get(column) == first.get(column) for r in drawn) and first.get(column):
                    m.values.append(Value("-", quantity, first[column], "ns", kind, what,
                                          PNR_ACHIEVED, f"campaign {PNR_CAMPAIGN}, {column}"))
    else:
        m.notes.append(f"No post-route clock: {PNR_ACHIEVED} is absent.")

    _read_regression(root, rtl, present, describes, used, left_out, m)
    _derive(m, m.variation_period)
    m.notes += left_out.notes()
    for rel in INPUT_FILES:
        sha = sha256_file(root / rel) if present[rel] else ""
        what = "; ".join(used[rel]) if used[rel] else ("nothing" if present[rel] else "absent")
        m.inputs.append(Input(rel, sha, describes[rel] or ("" if present[rel] else ABSENT), what))
    return m


def _conditions(m: Measured, rows: list[dict]) -> None:
    """Tool, library, wire-load model and timing stage of the runs at the common
    constraint, when all five share them."""
    for col, quantity in (("dc_version", "dc_version"), ("library", "library"),
                          ("wire_load_model", "wire_load_model"),
                          ("timing_stage", "timing_stage")):
        seen = {r.get(col, "") for r in rows}
        if len(seen) == 1 and "" not in seen:
            m.values.append(Value("-", quantity, seen.pop(), "", "condition",
                                  "the same for the five at the common constraint",
                                  SYNTH_SUMMARY, f"campaign common, column {col}"))


def _read_regression(root, rtl, present, describes, used, left_out, m) -> None:
    """Latency and II the RTL regression observed (results/tests), used when
    it simulated the RTL of this revision: every file of rtl/files.f with the
    SHA-256 it has now (the regression records sources, not files.f)."""
    if not present[TESTS_SUMMARY]:
        for cfg in OVERVIEW_CONFIGS:
            left_out.add("observed latency and II", cfg.name, f"{TESTS_SUMMARY} is absent.")
        return
    status = UNRECORDED
    if present[TESTS_VERSIONS]:
        sources = json.loads((root / TESTS_VERSIONS).read_text()).get("sources_sha256", {})
        ran = {f: h for f, h in sources.items() if f.startswith("rtl/")}
        if ran:
            want = {f: h for f, h in rtl.items() if f != "rtl/files.f"}
            status = CURRENT if ran == want else OTHER
        describes[TESTS_VERSIONS] = f"regression (vcs): {status}"
        used[TESTS_VERSIONS].append("RTL check of the regression")
    describes[TESTS_SUMMARY] = f"regression (vcs): {status}"
    rows = {r["config"]: r for r in read_csv(root / TESTS_SUMMARY)}
    for cfg in OVERVIEW_CONFIGS:
        row = rows.get(cfg.name)
        if row is None or not row.get("latency_observed"):
            left_out.add("observed latency and II", cfg.name, f"no row in {TESTS_SUMMARY}.")
            continue
        if status != CURRENT:
            left_out.add("observed latency and II", cfg.name,
                         _rtl_reason("the RTL regression", status, TESTS_VERSIONS))
            continue
        cond = "RTL simulation (VCS regression), every transaction of the configuration"
        for quantity, col in (("latency_observed", "latency_observed"), ("ii_observed",
                                                                         "ii_observed")):
            m.values.append(Value(cfg.name, quantity, row[col], "cycles", "measured", cond,
                                  TESTS_SUMMARY, f"config {cfg.name}"))
        used[TESTS_SUMMARY].append(f"{cfg.name} latency and II")


def _limiter(critical: list[dict], config: str, period: str, fail: str) -> dict | None:
    """What fails one ladder step below the achieved period, from the achieved
    row of critical_paths.csv, used only when that row names the same achieved
    and first failing period as achieved_clock*.csv.  (At the achieved period
    itself many paths sit at zero slack, so the worst path reported there says
    little.)"""
    row = next((r for r in critical if r["config"] == config and r["clock"] == "achieved"), None)
    if row is None or not row.get("failing_stages_at_first_fail"):
        return None
    try:
        same = (abs(float(row["period_constraint_ns"]) - float(period)) < 5e-4
                and abs(float(row["first_fail_below_ns"]) - float(fail)) < 5e-4)
    except ValueError:
        return None
    return {col: row.get(col, "") for col in LIMITER_COLUMNS} if same else None


def _read_untimed_inputs(root, present, describes, used, campaign_status, left_out, m) -> None:
    """The achieved period of each core whose synthesis track also ran it with
    every path from a data input declared false (CONSTRAIN_INPUTS = 0): how
    fast its own registers run when the input cycle does not count."""
    if not present[SYNTH_ABLATION]:
        return
    status = campaign_status(UNTIMED_CAMPAIGN)
    describes[SYNTH_ABLATION] = f"campaign {UNTIMED_CAMPAIGN}: {status}"
    rows = read_csv(root / SYNTH_ABLATION)
    for cfg in OVERVIEW_CONFIGS:
        row = next((r for r in rows if r.get("variant") == UNTIMED_VARIANT
                    and r["config"] == f"{cfg.name}-{UNTIMED_VARIANT}"
                    and r.get("achieved_period_ns")), None)
        if row is None:
            continue
        if status != CURRENT:
            left_out.add("achieved clock with untimed inputs", cfg.name, _rtl_reason(
                f"synthesis campaign {UNTIMED_CAMPAIGN}", status, SYNTH_RTL))
            continue
        cond = (f"{row.get('stage', 'post-synthesis')}; CONSTRAIN_INPUTS = 0: every path from a "
                "data input declared false, otherwise the same flow")
        where = f"config {row['config']}"
        m.values.append(Value(cfg.name, "achieved_period_inputs_untimed_ns",
                              row["achieved_period_ns"], "ns", "measured", cond, SYNTH_ABLATION,
                              where))
        m.values.append(Value(cfg.name, "limiting_class_inputs_untimed",
                              row.get("limiting_class_at_first_fail", ""), "", "measured",
                              f"{cond}; path class failing first one ladder step below",
                              SYNTH_ABLATION, where))
        used[SYNTH_ABLATION].append(f"{cfg.name} achieved period with untimed inputs")


def _read_io_delay(root, present, describes, used, m) -> None:
    """The input and output delay of every synthesis run, as a fraction of the
    period: an input-to-register path has the rest of the cycle."""
    if not present[SYNTH_FLOW]:
        m.notes.append(f"No input delay: {SYNTH_FLOW} is absent.")
        return
    match = IO_DELAY.search((root / SYNTH_FLOW).read_text())
    if match is None:
        m.notes.append(f"No input delay: {SYNTH_FLOW} names no 'input and output delay'.")
        return
    m.values.append(Value("-", "io_delay_fraction", match.group(1), "x period", "constraint",
                          "input and output delay of every synthesis run", SYNTH_FLOW,
                          "I/O constraints"))
    used[SYNTH_FLOW].append("input and output delay")


def _multipliers(m: Measured, config: str, row: dict, datapath: float, cond: str,
                 where: str) -> None:
    """Area of the four multipliers inside u_dp, when the synthesis track
    measured it and it lies within u_dp's area."""
    if datapath <= 0:
        return
    text = row.get(MULT_COLUMN, "")
    if not text:
        m.notes.append(f"No multiplier area of {config}: {SYNTH_SUMMARY} has no {MULT_COLUMN}.")
        return
    if not 0 < float(text) <= datapath:
        m.notes.append(f"No multiplier area of {config}: {MULT_COLUMN} {text} um^2 does not lie "
                       f"within u_dp's {datapath:.2f} um^2.")
        return
    m.values.append(Value(config, MULT_COLUMN, text, "um^2", "measured",
                          f"{cond}; combinational cells of u_dp in the fan-in of the four "
                          "product registers", SYNTH_SUMMARY, where))


def _areas_by_constraint(m: Measured, summary: list[dict], campaign_status, used,
                         threshold: "tie_rule.Threshold | None") -> None:
    """At every clock constraint at which each of the five has a met default run
    in a campaign of this RTL: their areas, the comparisons of AREA_PAIRS, the
    closest pair, the spread of u_dp at that constraint (syn/variation.py's
    definition: identical RTL, met default runs), and whether the closest pair
    is resolved: whether it differs by more than the project's area tie
    ``threshold``, compared exactly (no verdict without one)."""
    names = [c.name for c in OVERVIEW_CONFIGS]
    rank = {c: k for k, c in enumerate(AREA_CAMPAIGNS)}
    current = [r for r in summary if campaign_status(r["campaign"]) == CURRENT]
    rows = sorted((r for r in current if r["campaign"] in rank and _default_build(r)
                   and r["met"] == "yes"), key=lambda r: rank[r["campaign"]])
    cores: dict[str, dict[str, dict]] = {}
    for r in rows:
        p = _fmt_period(r["period_constraint_ns"])
        if r["config"] in names:
            cores.setdefault(p, {}).setdefault(r["config"], r)
    udp = {_fmt_period(s["period_constraint_ns"]): s for s in tie_rule.area_sets(current)}
    periods = sorted((p for p, got in cores.items() if len(got) == len(names)), key=float)
    if summary and not periods:
        m.notes.append(f"No area comparison across constraints: no clock constraint in "
                       f"{SYNTH_SUMMARY} at which all five have a met run of this revision.")
    for p in periods:
        area = {n: float(cores[p][n]["area_total_cell_um2"]) for n in names}
        cond = f"post-synthesis cell area, clock constraint {p} ns, every run met, same script"

        def add(config, quantity, value, unit, kind, conditions, row):
            m.at_constraint.append((p, Value(config, quantity, value, unit, kind, conditions,
                                             SYNTH_SUMMARY, row)))
        for n in names:
            add(n, "area_total_cell_um2", cores[p][n]["area_total_cell_um2"], "um^2", "measured",
                cond, f"campaign {cores[p][n]['campaign']}, period_constraint_ns "
                f"{cores[p][n]['period_constraint_ns']}")
        for a, b, change, same in AREA_PAIRS:
            add(f"{a} / {b}", "area_change_pct", f"{100 * (area[a] / area[b] - 1):+.1f}", "%",
                "derived", f"{AREA_CHANGES[change]}, {same}; {cond}", "area_total_cell_um2")
        a, b = min(itertools.combinations(names, 2),
                   key=lambda q: max(area[q[0]], area[q[1]]) / min(area[q[0]], area[q[1]]))
        hi, lo = (a, b) if area[a] >= area[b] else (b, a)
        closest = area[hi] / area[lo] - 1
        add(f"{hi} / {lo}", "closest_area_difference_pct", f"{100 * closest:.2f}", "%",
            "derived", f"the closest pair of the {len(names)}; {cond}", "area_total_cell_um2")
        s = udp.get(p)
        if s is not None:
            spread = float(s["max"]) / float(s["min"]) - 1
            add("u_dp", "identical_rtl_area_spread_pct", f"{100 * spread:.2f}", "%", "derived",
                f"(max - min) / min of u_dp (park_datapath, the same RTL in every core with a "
                f"datapath) over the {s['members']} met default runs at {p} ns: {s['min_config']} "
                f"{s['min']} to {s['max_config']} {s['max']} um^2 (syn/variation.py)",
                "area_datapath_um2")
        if threshold is not None:
            resolved = not threshold.tie(cores[p][hi]["area_total_cell_um2"],
                                         cores[p][lo]["area_total_cell_um2"])
            add(f"{hi} / {lo}", "closest_pair_resolved", "yes" if resolved else "no", "",
                "derived", f"the closest pair differs by more than the area tie threshold of "
                f"{threshold.pct:.2f} % (results/synth/variation.csv, the widest u_dp spread "
                f"over the constraints; compared unrounded)", "area_total_cell_um2")
    if periods:
        used[SYNTH_SUMMARY].append(f"areas of the five and of u_dp at {len(periods)} constraints")


def _read_variation(root, present, describes, used, campaign_status, m):
    """The project's tie thresholds (syn/variation.py, from variation.csv):
    returns the period set's row with min and max as numbers (compared
    unrounded) and the area Threshold, each None when not available."""
    if not present[SYNTH_VARIATION]:
        m.notes.append(f"No synthesis variation: {SYNTH_VARIATION} is absent, so neither the "
                       "clock spread nor the closest areas are set against it.")
        return None, None
    status = {c: campaign_status(c) for c in VARIATION_CAMPAIGNS}
    describes[SYNTH_VARIATION] = "; ".join(f"campaign {c}: {s}" for c, s in status.items())
    stale = [c for c, s in status.items() if s != CURRENT]
    if stale:
        m.notes.append(f"No synthesis variation: {SYNTH_VARIATION} is derived from "
                       f"campaigns {', '.join(VARIATION_CAMPAIGNS)}. "
                       + _rtl_reason(f"Synthesis campaign {stale[0]}", status[stale[0]],
                                     SYNTH_RTL))
        return None, None
    thresholds = tie_rule.read(root / SYNTH_VARIATION)
    area = thresholds.get(tie_rule.AREA)
    if area is not None:
        row = f"quantity area_um2, set '{area.set}'"
        m.values.append(Value(
            "-", "variation_area_pct", f"{area.pct:.2f}", "%", "derived",
            f"(max - min) / min of the widest set of identical RTL ({area.members} runs): "
            f"{area.set}, {area.min_config} {area.min} to {area.max_config} {area.max} um^2",
            SYNTH_VARIATION, row))
        used[SYNTH_VARIATION].append("area tie threshold")
    period = thresholds.get(tie_rule.PERIOD)
    if period is None:
        m.notes.append(f"No synthesis variation of the clock: no period set in {SYNTH_VARIATION}.")
        return None, area
    spread = float(period.ratio) - 1
    row = f"quantity period_ns, set '{period.set}'"
    m.values.append(Value(
        "-", "variation_period_pct", f"{100 * spread:.2f}", "%", "derived",
        f"(max - min) / min of the set of achieved periods that defines the period tie threshold"
        f"{f' ({period.members} runs)' if period.members else ''}: {period.set}, {period.min_config} "
        f"{period.min} to {period.max_config} {period.max} ns", SYNTH_VARIATION, row))
    for end in ("min", "max"):
        m.values.append(Value(getattr(period, f"{end}_config"), f"variation_period_{end}_ns",
                              getattr(period, end), "ns", "measured",
                              f"the {'shortest' if end == 'min' else 'longest'} "
                              f"achieved period of the set '{period.set}'", SYNTH_VARIATION, row))
    if period.members:
        m.values.append(Value("-", "variation_period_members", str(period.members), "runs",
                              "measured", f"runs in the set '{period.set}'", SYNTH_VARIATION, row))
    used[SYNTH_VARIATION].append("period tie threshold")
    return ({"set": period.set, "members": str(period.members), "min": float(period.min),
             "max": float(period.max), "min_config": period.min_config,
             "max_config": period.max_config}, area)


def _derive(m: Measured, variation: dict | None) -> None:
    """Shares and clock comparisons the overview states, from the values read."""
    names = [c.name for c in OVERVIEW_CONFIGS]
    for n in names:
        mult, total = m.number(n, MULT_COLUMN), m.number(n, "area_total_cell_um2")
        if mult is not None and total:
            m.values.append(Value(n, "multiplier_share_pct", f"{100 * mult / total:.1f}", "%",
                                  "derived", "four multipliers in u_dp over the total cell area, "
                                  "at the common clock constraint", SYNTH_SUMMARY,
                                  f"{MULT_COLUMN} / area_total_cell_um2"))
    clocks = {n: m.number(n, "achieved_period_ns") for n in names}
    if not all(v is not None for v in clocks.values()):
        return
    lo, hi = min(clocks.values()), max(clocks.values())
    all_five = " ".join(names)
    sources = f"{SYNTH_ACHIEVED}, {SYNTH_ACHIEVED_EXT}"
    m.values.append(Value(all_five, "achieved_period_spread_pct", f"{100 * (hi / lo - 1):.2f}",
                          "%", "derived", f"(max - min) / min of the post-synthesis achieved "
                          f"periods, {lo:.3f} to {hi:.3f} ns", sources, "achieved_period_ns"))
    fails = {n: m.number(n, "first_fail_below_ns") for n in names}
    if all(v is not None for v in fails.values()):
        steps = {round(clocks[n] - fails[n], 6) for n in names}
        if len(steps) == 1:
            step = steps.pop()
            count = (hi - lo) / step
            if abs(count - round(count)) < 1e-6:
                m.values.append(Value(all_five, "achieved_period_ladder_steps",
                                      str(round(count)), f"steps of {step:.3f} ns", "derived",
                                      "(max - min) of the achieved periods over the ladder step "
                                      f"below each of them, {step:.3f} ns for all five", sources,
                                      "achieved_period_ns, first_fail_below_ns"))
    if variation is not None:
        within = hi / lo <= variation["max"] / variation["min"] * (1 + 1e-12)
        m.values.append(Value(all_five, "achieved_period_spread_against_variation",
                              "within" if within else "larger", "", "derived",
                              f"max / min of the five, {hi:.3f} / {lo:.3f}, against max / min of "
                              f"the widest set of variation.csv, {variation['max']:.3f} / "
                              f"{variation['min']:.3f}, compared unrounded",
                              f"{sources}, {SYNTH_VARIATION}", "achieved_period_ns; min, max"))


# --------------------------------------------------------------------------
# CSV records next to the figures
# --------------------------------------------------------------------------

INPUT_FIELDS = ("file", "sha256", "describes", "used_for")
VALUE_FIELDS = ("config", "quantity", "value", "unit", "kind", "conditions", "source", "row")
CONSTRAINT_FIELDS = ("period_constraint_ns",) + VALUE_FIELDS


def write_records(m: Measured, outdir: Path) -> list[Path]:
    """overview_inputs.csv (every file read, its SHA-256 and the RTL it
    describes; first row: this revision's RTL digest), overview_values.csv
    (every number architectures_overview and the area chart draw) and
    area_constraints.csv (the areas and comparisons at every constraint)."""
    inputs = outdir / "overview_inputs.csv"
    with open(inputs, "w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(INPUT_FIELDS)
        w.writerow(("rtl/files.f and the files it lists", m.rtl_digest, CURRENT,
                    "SHA-256 over the sorted 'path sha256' lines: the revision drawn"))
        for i in m.inputs:
            w.writerow((i.path, i.sha256, i.describes, i.used_for))
    values = outdir / "overview_values.csv"
    with open(values, "w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(VALUE_FIELDS)
        for v in m.values:
            w.writerow((v.config, v.quantity, v.value, v.unit, v.kind, v.conditions, v.source,
                        v.row))
    constraints = outdir / "area_constraints.csv"
    with open(constraints, "w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(CONSTRAINT_FIELDS)
        for p, v in m.at_constraint:
            w.writerow((p, v.config, v.quantity, v.value, v.unit, v.kind, v.conditions, v.source,
                        v.row))
    return [inputs, values, constraints]
