"""The registry of claims.

A claim is one sentence (or one table) of a deliverable. It declares

* ``id``: a stable name that the report, the README, the slides and the
  narration cite;
* ``reads``: the files and columns its numbers come from (mostly the joined
  table ``results/summary/designs.csv``, whose column dictionary names the
  original file and column of every value);
* ``kind``: measured, estimated, predicted, derived from measured values,
  design value or provenance (a table states the kind of each column);
  ``stage``: where in the flow the numbers were taken;
* ``statement``: the qualitative statement the sentence makes (a ranking, a
  "smaller than", a tie), without numbers, or ``None`` for a claim that only
  reports values;
* a function that computes the numbers, renders the sentence and returns
  whether the statement still holds.

Every number a claim prints is formatted from a :class:`~report.provenance.Val`
and so carries its source file and column; ``Result.marked`` keeps those
markers (the report turns them into links), ``Result.text`` drops them.

``evaluate`` renders every claim; a claim whose statement no longer holds
stops the build (``ClaimFailure``) instead of printing a sentence that has
become false. Fix the claim (its statement and wording), not the check.
Nothing in this file is a measured number: every number is computed from the
results when the claims are evaluated. Numeric literals below are acceptance
criteria (for example 1.8 to 2.2 for "roughly halves"), not results.

``python -m report claims`` lists every claim with its values, kind, stage
and sources; ``python -m report claims --check`` evaluates every assertion.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

from analysis import tables as _tables
from analysis.join import COLUMNS
from analysis.sources import ROOT, Sources
from analysis.thresholds import Thresholds, is_tie, rel_diff_pct, variation_thresholds
from report.provenance import Val, fmt, plain, recording, sources_of, tag

DESIGNS = "results/summary/designs.csv"
DESIGN_COLUMNS = "results/summary/designs_columns.csv"
MEASURED, ESTIMATED, PREDICTED, DERIVED, DESIGN, PROVENANCE, MIXED = (
    "measured", "estimated", "predicted", "derived from measured values", "design value",
    "provenance (recorded by the runs)", "per number (stated with each value)")
TARGET, ASSUMED = "target", "assumed"
KINDS = (MEASURED, ESTIMATED, PREDICTED, DERIVED, DESIGN, PROVENANCE, MIXED, TARGET, ASSUMED)

# Sections: the summary README prints rq1, rq2, tech and lim; the report
# prints every section.
SECTIONS = {
    "ans": "the answer", "arch": "architectures", "ver": "verification", "acc": "accuracy",
    "cyc": "cycle behaviour", "cost": "cost", "pnr": "layout", "robot": "robot loop",
    "rw": "existing architectures", "repro": "reproduction", "table": "tables",
    "rq1": "research question, first half", "rq2": "research question, second half",
    "tech": "class techniques", "lim": "limits",
}
SUMMARY_SECTIONS = ("rq1", "rq2", "tech", "lim")

# Stage texts that the joined table's column dictionary does not define.
EXTRA_STAGES = {
    "acc_model": "integer model of the RTL (results/accuracy/word_length_sweep.csv), not RTL simulation",
    "acc_bounds": "bounds computed from the design constants (docs/related_work.md 3.2 and 3.3, results/accuracy "
                  "rotator bounds) against RTL simulation (VCS) of every output",
    "acc_decomp": "error terms computed from the integer model and the design constants; the output term is the RTL "
                  "output minus that computed value",
    "rtl_gaps": "RTL simulation (VCS), zero delay: event log of a stream with random idle gaps and resets, "
                "always-ready sink",
    "rtl_waveform": "RTL simulation (Xcelium, cross-checked on VCS) with a VCD dump of the internal control signals",
    "gls_sim": "gate-level simulation (VCS) of the synthesised netlists with SAED32 cell models, from unknown register "
               "values; the timing runs with the synthesis SDF delays",
    "pnr_sim": "SDF-annotated simulation (VCS) of the routed netlists with slow- and fast-corner delays, from unknown "
               "register values",
    "pnr_noise": "post-route timing of the same netlists with the layout tool's implementation margin moved by one "
                 "step (results/pnr/sensitivity.csv: impl_margin_ns against ref_impl_margin_ns)",
    "syn_constraints": "post-synthesis cell area at every clock constraint at which all five default designs close "
                       "(docs/figures/area_constraints.csv, from results/synth)",
    "figures": "declared register bits counted from the RTL (docs/figures/register_bits.csv); design counts before "
               "synthesis",
    "records": "tool versions and run times as the flows recorded them",
    "mixed": "per column, stated in the table",
    "params": "parameters set before the runs (params/manifest.json, params/robot.json); no measurement",
    "variation": "spread (max - min) / min of a set of post-synthesis results (results/synth/variation.csv, "
                 "results/synth/rerun_check.csv)",
    "workload": "cycle counts measured in RTL simulation (VCS), converted to time at the clock named with each "
                "value: an assumed clock, or the achieved or common post-synthesis clock (results/cycle/workload.csv)",
    "gls_activity": "gate-level simulation (VCS) of the synthesised netlists: switching activity counted per net "
                    "(results/gls/hold_prediction.csv)",
    "gls_rate": "estimate: a straight line between two gate-level power analyses, the robot duty and the full-rate "
                "stream, to other transform rates (results/gls/hold_rate.csv); no analysis at the rates between",
    "design_files": "design source and scripts as committed (rtl/, syn/); no measurement",
}


class ClaimFailure(RuntimeError):
    """A claim's qualitative statement no longer holds for the current results."""


# ----------------------------------------------------------- where values live

COLUMN_SOURCE = {c.name: c.source for c in COLUMNS}
_PATH_RE = re.compile(r"(?:results|params|docs)/[\w./-]*\.\w+")


def origin(col: str, row: dict | None = None) -> str:
    """The file a column of the joined table was read from (for one row: the
    variant or extension file where the column names one); the joined table
    itself for a column derived there."""
    paths = _PATH_RE.findall(COLUMN_SOURCE.get(col, ""))
    if not paths:
        return DESIGNS
    if row is not None:
        if row.get("variant"):
            alt = [p for p in paths if "ablation" in p]
            if alt:
                return alt[0]
        if row.get("role") == "arch-extension":
            alt = [p for p in paths if "extension" in p]
            if alt:
                return alt[0]
    return paths[0]


_PAIR_RE = re.compile(r"((?:results|params|docs)/[\w./-]*\.\w+): ([^();]+)")


def origin_column(col: str, file: str | None = None) -> str:
    """The column of the original file a joined-table column was copied from
    (``area_total_cell_um2`` for ``syn_common_area_um2``), or the joined
    column itself where it is derived in the join. Where the column comes
    from different columns of different files (a variant's row), ``file``
    picks the file's own column."""
    src = COLUMN_SOURCE.get(col, "")
    if not _PATH_RE.search(src) or ": " not in src:
        return col
    pairs = _PAIR_RE.findall(src)
    if len(pairs) > 1:
        text = next((cols for p, cols in pairs if p == file), pairs[0][1])
    else:
        text = src.rsplit(": ", 1)[1]
    first, *rest = [x.strip() for x in text.split(",")]
    return first + (f" ({', '.join(rest)})" if rest else "")


def _src(col: str, row: dict) -> tuple[str, str]:
    f = origin(col, row)
    return (f, col) if f == DESIGNS else (f, origin_column(col, f))


# ------------------------------------------------- kind and stage of a value

COLUMN_KIND = {c.name: (c.kind, c.stage) for c in COLUMNS}
_KIND_OF_COLUMN = {"provenance": PROVENANCE, "identifier": DESIGN}


def _reverse_columns() -> dict[tuple[str, str], str]:
    """(original file, original column) -> joined column, for every file a joined column names."""
    out: dict[tuple[str, str], str] = {}
    for c in COLUMNS:
        for p in _PATH_RE.findall(c.source):
            out.setdefault((p, origin_column(c.name, p)), c.name)
    return out


REVERSE_COLUMNS = _reverse_columns()

# (file pattern, column pattern or None, kind, stage key) for values read from
# files other than the joined table, first match wins.
FILE_RULES = [
    (r"^params/manifest\.json$", r"target", TARGET, "contract"),
    (r"^params/", None, DESIGN, "params"),
    (r"^results/gls/hold\.csv$", r"area", MEASURED, "syn"),
    (r"^results/gls/hold_prediction\.csv$", r"^predicted", PREDICTED, "gls"),
    (r"^results/gls/hold_prediction\.csv$", r"toggles", MEASURED, "gls_activity"),
    (r"^results/gls/hold_rate\.csv$", r"duty_rate|full_rate", DESIGN, "params"),
    (r"^results/gls/hold_rate\.csv$", None, ESTIMATED, "gls_rate"),
    (r"^results/gls/(?:functional|timing_summary|timing_runs|x_census|sdf_\w+)\.csv$", None, MEASURED, "gls_sim"),
    (r"^results/gls/", None, ESTIMATED, "gls"),
    (r"^results/pnr/power\.csv$", None, ESTIMATED, "pnr_power"),
    (r"^results/pnr/sensitivity\.csv$", None, MEASURED, "pnr_noise"),
    (r"^results/pnr/gls\.csv$", None, MEASURED, "pnr_sim"),
    (r"^results/pnr/raw/", None, PROVENANCE, "records"),
    (r"^results/pnr/flow_record\.txt$", None, PROVENANCE, "records"),
    (r"^results/pnr/", r"period_constraint", TARGET, "pnr"),
    (r"^results/pnr/", None, MEASURED, "pnr"),
    (r"^results/synth/(?:campaigns\.csv|flow_record\.txt)$", None, PROVENANCE, "records"),
    (r"^results/synth/(?:variation|rerun_check)\.csv$", None, DERIVED, "variation"),
    (r"^results/synth/xinit_check\.csv$", None, MEASURED, "gls_sim"),
    (r"^results/synth/", r"period_constraint", TARGET, "syn"),
    (r"^results/synth/", None, MEASURED, "syn"),
    (r"^results/accuracy/word_length_sweep\.csv$", None, PREDICTED, "acc_model"),
    (r"^results/accuracy/prediction_check\.csv$", r"^measured|^axis_peak|^combined_peak_at", MEASURED, "acc_bounds"),
    (r"^results/accuracy/prediction_check\.csv$", r"over_ub|position", DERIVED, "acc_bounds"),
    (r"^results/accuracy/prediction_check\.csv$", None, PREDICTED, "acc_bounds"),
    (r"^results/accuracy/error_decomposition\.csv$", None, DERIVED, "acc_decomp"),
    (r"^results/accuracy/", None, MEASURED, "rtl_accuracy"),
    (r"^results/cycle/workload\.csv$", r"clock_mhz", ASSUMED, "workload"),
    (r"^results/cycle/workload\.csv$", None, DERIVED, "workload"),
    (r"^results/cycle/gaps\.csv$", None, MEASURED, "rtl_gaps"),
    (r"^results/cycle/waveform\.csv$", None, MEASURED, "rtl_waveform"),
    (r"^results/cycle/", None, MEASURED, "rtl_cycles"),
    (r"^results/robot/simulation_record\.json$", r"wall_s", PROVENANCE, "records"),
    (r"^results/robot/", None, MEASURED, "robot"),
    (r"^results/reproducibility", None, PROVENANCE, "records"),
    (r"^results/tests/versions", None, PROVENANCE, "records"),
    (r"^results/tests/pytest", None, PROVENANCE, "records"),
    (r"^results/tests/", None, MEASURED, "rtl_regression"),
    (r"^docs/figures/area_constraints\.csv$", r"period_constraint", TARGET, "syn_constraints"),
    (r"^docs/figures/area_constraints\.csv$", r"pct", DERIVED, "syn_constraints"),
    (r"^docs/figures/area_constraints\.csv$", None, MEASURED, "syn_constraints"),
    (r"^docs/figures/register_bits\.csv$", None, DESIGN, "figures"),
    (r"^(?:rtl|syn)/", None, DESIGN, "design_files"),
    (r"^analysis/", None, PROVENANCE, "records"),
]
_FILE_RULES = [(re.compile(f), re.compile(c) if c else None, k, st) for f, c, k, st in FILE_RULES]


def source_kind(file: str, col: str) -> tuple[str, str]:
    """Kind and stage key of one value read from ``file``, column ``col``."""
    joined = col if file == DESIGNS else REVERSE_COLUMNS.get((file, col))
    if joined in COLUMN_KIND:
        kind, stage = COLUMN_KIND[joined]
        return _KIND_OF_COLUMN.get(kind, kind), stage
    for frx, crx, kind, stage in _FILE_RULES:
        if frx.search(file) and (crx is None or crx.search(col)):
            return kind, stage
    raise KeyError(f"no kind for a value read from {file}: {col}; add a rule to report.claims.FILE_RULES")


def value_kind(src, derived: bool = False) -> tuple[str, tuple[str, ...]]:
    """Kind and stage keys of a value read from ``src`` ((file, column)
    pairs): an estimate when any source is one (a ratio of two estimates is
    still an estimate); a prediction when any source is one; derived from
    measured values when it combines read values (``derived``), comes from
    several columns, or its own column is derived; otherwise the kind of its
    one source."""
    parts = [source_kind(f, c) for f, c in sorted(src)]
    if not parts:
        raise ValueError("a value without a source has no kind")
    kinds = {k for k, _ in parts}
    stages = tuple(dict.fromkeys(st for _, st in parts))
    if ESTIMATED in kinds:
        return ESTIMATED, tuple(st for k, st in dict.fromkeys(parts) if k == ESTIMATED)
    if PREDICTED in kinds:
        return PREDICTED, stages
    if len(kinds) == 1 and len(parts) == 1 and not derived:
        return parts[0][0], stages
    if kinds & {MEASURED, DERIVED}:
        return DERIVED, stages
    if len(kinds) == 1:
        return kinds.pop(), stages
    return DESIGN, stages


# Representative column of the joined table for each stage key, to read the
# stage texts back from the committed column dictionary.
STAGE_COLUMN = {"contract": "config", "rtl_accuracy": "acc_peak_err_pu", "rtl_cycles": "cyc_latency_cycles",
                "rtl_regression": "reg_ok", "robot": "robot_cycles_per_tick", "syn": "syn_common_area_um2",
                "gls": "gls_energy_per_transform_pj", "pnr": "pnr_achieved_period_ns",
                "pnr_power": "pnr_energy_per_transform_pj", "derived_syn": "time_per_transform_ns",
                "derived_pnr": "pnr_time_per_transform_ns"}


def stages_from_columns(rows: list[dict]) -> dict[str, str]:
    by = {r["column"]: r["stage"] for r in rows}
    return {k: by[c] for k, c in STAGE_COLUMN.items()}


def derived_tables(designs: list[dict], th: Thresholds) -> dict[str, list[dict]]:
    return {"pareto_time": _tables.pareto_time(designs, th), "pareto_latency": _tables.pareto_latency(designs, th),
            "pareto_ii": _tables.pareto_ii(designs, th), "cheapest": _tables.cheapest(designs, th),
            "cost_accuracy": _tables.cost_accuracy(designs, th), "defaults": _tables.defaults(designs)}


@dataclass
class Context:
    src: Sources
    designs: list[dict]
    th: Thresholds
    tables: dict[str, list[dict]]
    stages: dict[str, str]
    _files: dict = field(default_factory=dict)

    # joined table
    def row(self, config: str) -> dict:
        for r in self.designs:
            if r["config"] == config:
                return r
        raise KeyError(config)

    def v(self, config: str, col: str) -> Val:
        r = self.row(config)
        return Val(float(r[col]), {_src(col, r)})

    def s(self, config: str, col: str, unit: str = "") -> str:
        """A cell of the joined table as written, tagged with its source."""
        r = self.row(config)
        return tag(r[col] + (f" {unit}" if unit else ""), {_src(col, r)})

    def tv(self, trow: dict, col: str, dcol: str | None = None) -> Val:
        """A number of a derived table row, sourced like the joined table's column ``dcol`` (default ``col``)."""
        d = dcol or col
        config = trow.get("config") or trow["cheapest"]
        return Val(float(trow[col]), {_src(d, self.row(config))})

    def manifest(self) -> list[dict]:
        return [r for r in self.designs if not r["variant"]]

    # other files
    def csv(self, rel: str) -> list[dict]:
        if rel not in self._files:
            self._files[rel] = self.src.csv(rel)
        return self._files[rel]

    def json(self, rel: str):
        key = ("json", rel)
        if key not in self._files:
            self._files[key] = self.src.json(rel)
        return self._files[key]

    def text(self, rel: str) -> str:
        key = ("text", rel)
        if key not in self._files:
            self._files[key] = self.src.text(rel)
        return self._files[key]

    def cv(self, rel: str, r: dict, col: str, key: str = "") -> Val:
        """A number of another results file; ``key`` names the row of a long
        table (one quantity per row), so the source says which quantity it is."""
        return Val(float(r[col]), {(rel, f"{col} ({key})" if key else col)})

    def cs(self, rel: str, r: dict, col: str, unit: str = "") -> str:
        return tag(str(r[col]) + (f" {unit}" if unit else ""), {(rel, col)})

    def jv(self, rel: str, path: str) -> Val:
        d = self.json(rel)
        for k in path.split("."):
            d = d[k]
        return Val(float(d), {(rel, path)})

    def js(self, rel: str, path: str) -> str:
        d = self.json(rel)
        for k in path.split("."):
            d = d[k]
        return tag(str(d), {(rel, path)})

    # thresholds
    @property
    def area_thr(self) -> Val:
        return Val(self.th.area_pct, {(self.th.source, "area set: min, max")})

    @property
    def period_thr(self) -> Val:
        return Val(self.th.period_pct, {(self.th.source, "period set: min, max")})


def context_from_files(root: Path = ROOT) -> Context:
    """The context the report evaluates: the committed results/summary tables
    (``make summary`` writes them, ``make summary-check`` checks them), the
    thresholds of results/synth/variation.csv, and the other results files the
    claims read."""
    src = Sources(root)
    designs = src.csv(DESIGNS)
    th = variation_thresholds(src)
    stages = stages_from_columns(src.csv(DESIGN_COLUMNS))
    return Context(src, designs, th, derived_tables(designs, th), stages)


# ------------------------------------------------------------------- registry

@dataclass(frozen=True)
class Claim:
    id: str
    section: str
    kind: str
    stage: str
    reads: tuple[str, ...]
    statement: str | None
    fn: Callable[[Context], tuple[bool, str, dict]]


@dataclass
class Result:
    claim: Claim
    holds: bool
    marked: str
    values: dict
    stage: str
    numbers: list[tuple[str, frozenset]]
    derived: list[bool] = field(default_factory=list)

    @property
    def text(self) -> str:
        return plain(self.marked)

    def number_kinds(self) -> list[tuple[str, tuple[str, ...]]]:
        """Kind and stage keys of every printed number, in order (``value_kind``)."""
        flags = self.derived or [False] * len(self.numbers)
        return [value_kind(src, d) for (_, src), d in zip(self.numbers, flags)]

    def number_texts(self) -> list[str]:
        return [plain(t) for t, _ in self.numbers]

    def sources(self) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for _, src in self.numbers:
            for s in sorted(src):
                if s not in out:
                    out.append(s)
        return out


REGISTRY: list[Claim] = []


def claim(id: str, section: str, kind: str, stage: str, reads: list[str], statement: str | None):
    if section not in SECTIONS:
        raise ValueError(f"{id}: unknown section {section}")

    def deco(fn):
        if any(c.id == id for c in REGISTRY):
            raise ValueError(f"duplicate claim id {id}")
        REGISTRY.append(Claim(id, section, kind, stage, tuple(reads), statement, fn))
        return fn
    return deco


def stage_text(ctx: Context, key: str) -> str:
    return ctx.stages.get(key) or EXTRA_STAGES.get(key) or key


def number_record(ctx: Context, claim: "Claim", sources, derived: bool) -> tuple[str, str]:
    """Kind and stage text of one printed number, for the records of the
    deck, the images and the post drafts: from the number's own sources
    (``value_kind``), not from its claim, which may print several kinds."""
    if not sources:
        return claim.kind, stage_text(ctx, claim.stage)
    kind, stages = value_kind(sources, derived)
    return kind, "; ".join(stage_text(ctx, k) for k in stages)


def evaluate_one(ctx: Context, c: Claim) -> Result:
    with recording(c.id) as rec:
        holds, text, values = c.fn(ctx)
    return Result(c, bool(holds), text, values, stage_text(ctx, c.stage), list(rec.numbers), list(rec.derived))


def evaluate(ctx: Context, strict: bool = True, ids=None) -> list[Result]:
    out = [evaluate_one(ctx, c) for c in REGISTRY if ids is None or c.id in ids]
    bad = [r for r in out if not r.holds]
    if strict and bad:
        raise ClaimFailure("claims whose statement no longer holds:\n" + "\n".join(
            f"  {r.claim.id}: expected '{r.claim.statement}'; now: {r.text}" for r in bad))
    return out


def by_id(results: list[Result]) -> dict[str, Result]:
    return {r.claim.id: r for r in results}


# ---------------------------------------------------------------- formatting

def num(x, spec: str = "", unit: str = "") -> str:
    return fmt(x, format(x, spec) + (f" {unit}" if unit else ""))


def area(x) -> str:
    return num(x, ",.0f", "um^2")


def pct(x, d: int = 1) -> str:
    return num(x, f".{d}f", "%")


def times(x, d: int = 2) -> str:
    return num(x, f".{d}f")


def pu(x) -> str:
    return num(x, ".3e", "p.u.")


def ns(x, d: int = 3) -> str:
    return num(x, f".{d}f", "ns")


def cnt(x, unit: str = "") -> str:
    return num(x, ",.0f", unit)


def names(items) -> str:
    items = list(items)
    if not items:
        return "none"
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + " and " + items[-1]


def thr_area(ctx: Context) -> str:
    return pct(ctx.area_thr)


def thr_period(ctx: Context) -> str:
    return pct(ctx.period_thr)


def table(ctx: Context, name: str) -> list[dict]:
    return ctx.tables[name]


def status_set(rows: list[dict], *statuses: str) -> list[str]:
    return [r["config"] for r in rows if r["status"] in statuses]


def ratio_val(ctx: Context, a: str, b: str, col: str) -> Val:
    return ctx.v(a, col) / ctx.v(b, col)


def md_table(header: list[str], rows: list[list[str]], align: list[str] | None = None) -> str:
    align = align or ["---"] * len(header)
    out = ["| " + " | ".join(header) + " |", "|" + "|".join(align) + "|"]
    out += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(out)


DEFAULTS_ORDER = ("lut256", "fold14", "pipe14", "rfold14", "rpipe14")
PAIRS_SCHEDULE = (("fold14", "pipe14"), ("rfold14", "rpipe14"))
ARCH_LABEL = {"lut": "quarter-wave table", "fold": "folded CORDIC", "pipe": "pipelined CORDIC",
              "rfold": "folded rotator", "rpipe": "pipelined rotator"}


def _u1(r: dict) -> bool:
    return r["arch"] == "lut" or r["unroll"] == "1"


# ============================================================================
# Research question, first half: cost at comparable accuracy
# ============================================================================

@claim("rq1.target", "rq1", MEASURED, "rtl_accuracy",
       [DESIGNS + ": config, arch, default_design, acc_peak_err_pu, acc_meets_target, acc_target_pu"],
       "only LUT and CORDIC configurations below the default precision miss the target; every default design "
       "and every rotator configuration meets it")
def _target(ctx):
    rows = ctx.manifest()
    target = ctx.v(rows[0]["config"], "acc_target_pu")
    fail = [r for r in rows if r["acc_meets_target"] != "pass"]
    holds = (all(r["family"] in ("lut", "cordic") for r in fail)
             and all(r["acc_meets_target"] == "pass" for r in rows if r["default_design"] == "yes"))
    text = (f"Against the common target of {num(target, 'g', 'p.u.')} peak component error (RTL outputs against the "
            f"float64 oracle, every tested vector of norm <= 1), {len(fail)} of the {len(rows)} configurations fail: "
            + names(f"{r['config']} ({pu(ctx.v(r['config'], 'acc_peak_err_pu'))})" for r in fail)
            + f". The other {len(rows) - len(fail)} meet it, every rotator configuration among them.")
    return holds, text, {"failing": [r["config"] for r in fail], "target": target,
                         "n_fail": Val(len(fail), {(DESIGNS, "acc_meets_target")}),
                         "n_all": Val(len(rows), {(DESIGNS, "config")})}


EXPECT_CHEAPEST = {"lut": ("lut256", True), "fold": (None, False), "pipe": ("pipe8", True),
                   "rfold": ("rfold12", True), "rpipe": ("rpipe8", True)}


def _cheapest_claim(arch: str):
    expect_name, expect_resolved = EXPECT_CHEAPEST[arch]
    statement = (f"{expect_name} is the cheapest qualifying {arch} configuration, beyond the area variation"
                 if expect_resolved else
                 f"every qualifying {arch} configuration costs the same within the area variation")

    @claim(f"rq1.cheapest.{arch}", "rq1", MEASURED, "syn",
           [DESIGNS + ": arch, syn_common_area_um2, syn_common_met, acc_meets_target, acc_peak_err_pu, "
            "cyc_latency_cycles, cyc_ii_cycles", "results/synth/variation.csv (analysis/thresholds.py)"],
           statement)
    def fn(ctx):
        c = next(x for x in table(ctx, "cheapest") if x["arch"] == arch)
        best = c["cheapest"]
        lead = (f"{arch} ({ARCH_LABEL[arch]}): the smallest configuration that meets the target at the common "
                f"clock is {best}, {area(ctx.tv(c, 'syn_common_area_um2'))} (peak "
                f"{pu(ctx.v(best, 'acc_peak_err_pu'))}, latency {ctx.s(best, 'cyc_latency_cycles', 'cycles')}, "
                f"II {ctx.s(best, 'cyc_ii_cycles')})")
        qual = c["qualifying"].split()
        if c["resolved"] == "yes":
            text = (f"{lead}; the next one, {c['runner_up']}, costs "
                    f"{pct(ctx.tv(c, 'margin_pct', 'syn_common_area_um2'))} more, beyond the "
                    f"{thr_area(ctx)} area variation.")
            holds = expect_resolved and best == expect_name
        else:
            tied = c["tied_with"].split()
            spread = max((rel_diff_pct(ctx.v(k, "syn_common_area_um2"), ctx.tv(c, "syn_common_area_um2"))
                          for k in tied), key=float)
            text = (f"{lead}, but {names(tied)} lie within the {thr_area(ctx)} area variation of it (largest "
                    f"difference {pct(spread)}): "
                    + (f"every qualifying {arch} configuration costs the same within the variation"
                       if len(tied) == len(qual) - 1 else f"these {arch} configurations cost the same within the variation")
                    + ", and the cheapest is not resolved.")
            if ctx.th.area_set.startswith(f"{arch} N ="):
                text += (" The area variation is this architecture's own spread over N, so it cannot separate two of "
                         "its members by construction.")
            holds = (not expect_resolved) and len(tied) == len(qual) - 1
        return holds, text, {"cheapest": best, "resolved": c["resolved"], "tied_with": c["tied_with"]}
    return fn


for _a in ("lut", "fold", "pipe", "rfold", "rpipe"):
    _cheapest_claim(_a)


@claim("rq1.brief_order", "rq1", MEASURED, "syn",
       [DESIGNS + ": arch, syn_common_area_um2, acc_meets_target", "results/synth/variation.csv"],
       "at comparable accuracy the brief's three architectures order lut < fold < pipe in area, each step "
       "beyond the area variation")
def _brief_order(ctx):
    ch = {c["arch"]: c for c in table(ctx, "cheapest")}
    lut = ctx.tv(ch["lut"], "syn_common_area_um2")
    fold = [ctx.v(k, "syn_common_area_um2") for k in ch["fold"]["qualifying"].split()]
    fmin, fmax = min(fold, key=float), max(fold, key=float)
    pipe = ctx.tv(ch["pipe"], "syn_common_area_um2")
    holds = (lut < fmin and not is_tie(lut, fmin, ctx.th.area_pct)
             and fmax < pipe and not is_tie(fmax, pipe, ctx.th.area_pct))
    text = (f"Of the three architectures of the brief, at the common clock and each meeting the target, the "
            f"quarter-wave table is the smallest ({ch['lut']['cheapest']}, {area(lut)}), the folded CORDIC follows "
            f"({area(fmin)} to {area(fmax)} for every qualifying N, {pct(rel_diff_pct(lut, fmin))} or "
            f"more above {ch['lut']['cheapest']}) and the pipelined CORDIC is the largest ({ch['pipe']['cheapest']}, "
            f"{area(pipe)}, {pct(rel_diff_pct(fmax, pipe))} above the largest folded one); each step exceeds "
            f"the {thr_area(ctx)} area variation.")
    return holds, text, {"lut": lut, "fold_min": fmin, "fold_max": fmax, "pipe": pipe,
                         "lut_to_fold_pct": rel_diff_pct(lut, fmin), "fold_to_pipe_pct": rel_diff_pct(fmax, pipe),
                         "area_thr": ctx.area_thr, "lut_name": ch["lut"]["cheapest"],
                         "pipe_name": ch["pipe"]["cheapest"]}


@claim("rq1.rotators", "rq1", MEASURED, "syn",
       [DESIGNS + ": arch, syn_common_area_um2, cyc_ii_cycles, acc_meets_target", "results/synth/variation.csv"],
       "the cheapest folded rotator is smaller than every qualifying configuration of the brief's architectures "
       "beyond the variation, and the cheapest pipelined rotator ties with the cheapest table core")
def _rotators(ctx):
    ch = {c["arch"]: c for c in table(ctx, "cheapest")}
    rf = ctx.tv(ch["rfold"], "syn_common_area_um2")
    rf_max = max((ctx.v(k, "syn_common_area_um2") for k in ch["rfold"]["qualifying"].split()), key=float)
    lut = ctx.tv(ch["lut"], "syn_common_area_um2")
    rp = ctx.tv(ch["rpipe"], "syn_common_area_um2")
    holds = rf_max < lut and not is_tie(rf_max, lut, ctx.th.area_pct) and is_tie(rp, lut, ctx.th.area_pct)
    text = (f"Beyond the brief, the rotators replace the four multipliers by a constant gain correction: every "
            f"qualifying folded rotator "
            f"({area(rf)} to {area(rf_max)}) needs {times(rf / lut)} to {times(rf_max / lut)} of "
            f"{ch['lut']['cheapest']}'s area, "
            f"and the cheapest pipelined rotator, {ch['rpipe']['cheapest']} ({area(rp)}, II "
            f"{ctx.s(ch['rpipe']['cheapest'], 'cyc_ii_cycles')}), differs from {ch['lut']['cheapest']} by "
            f"{pct(rel_diff_pct(rp, lut))}, inside the {thr_area(ctx)} area variation: a tie.")
    return holds, text, {"rfold_min": rf, "rfold_max": rf_max, "rfold_over_lut": rf_max / lut,
                         "rfold_min_over_lut": rf / lut, "rpipe": rp,
                         "rpipe_vs_lut_pct": rel_diff_pct(rp, lut), "area_thr": ctx.area_thr}


@claim("rq1.defaults_accuracy", "rq1", MEASURED, "rtl_accuracy",
       [DESIGNS + ": acc_peak_err_pu of lut256, fold14, pipe14, rfold14, rpipe14"],
       "the default designs are not equally accurate: lut256's peak error is more than ten times that of the "
       "CORDIC and rotator defaults, and the rotator's is no larger than the CORDIC's at N = 14")
def _defaults_accuracy(ctx):
    lut, fold, pipe, rfold, rpipe = (ctx.v(c, "acc_peak_err_pu") for c in DEFAULTS_ORDER)
    holds = fold == pipe and rfold == rpipe and lut > 10 * fold and rfold <= fold
    text = (f"The five default designs meet the target with different margins: peak error {pu(lut)} for lut256 "
            f"against {pu(fold)} for fold14 and pipe14 (bit-identical outputs) and {pu(rfold)} for rfold14 and "
            f"rpipe14, so lut256's error is {times(lut / fold, 0)} times the CORDIC's. Comparing them at their "
            f"defaults compares different accuracies; the cheapest qualifying points above compare equal targets.")
    return holds, text, {"lut": lut, "fold": fold, "rfold": rfold, "lut_over_fold": lut / fold}


def _front_claim(cid: str, tname: str, xcol: str, ycol: str, xname: str, yname: str, expect_open: set,
                 expect_by_tie: set, intro: str, xfmt):
    @claim(cid, "rq1", DERIVED, "derived_syn",
           [f"results/summary/{tname}.csv: config, {xcol}, {ycol}, status, dominated_beyond_variation_by",
            "results/synth/variation.csv"],
           f"the configurations no other one dominates beyond the variation are {names(sorted(expect_open))}"
           + (f"; {names(sorted(expect_by_tie))} on the exact front only by a tie" if expect_by_tie else ""))
    def fn(ctx):
        t = table(ctx, tname)
        q = [r for r in t if r["status"] not in ("fails the accuracy target", "no run at the common clock")]
        open_ = status_set(t, "front", "tied with the front")
        by_tie = status_set(t, "front by a tie")
        holds = set(open_) == expect_open and set(by_tie) == expect_by_tie

        def find(c):
            return next(x for x in t if x["config"] == c)

        def pt(c):
            r = find(c)
            return f"{c} ({xfmt(ctx, r)}, {area(ctx.tv(r, ycol))})"
        parts = [f"{intro}, among the {len(q)} configurations that meet the target, no other configuration is "
                 f"better beyond the variation in one of {xname} and {yname} while tied or better in the other than "
                 f"{names(pt(c) for c in status_set(t, 'front'))}"]
        for c in status_set(t, "tied with the front"):
            parts.append(f"; {pt(c)} is tied with {names(find(c)['tied_in_both_with'].split())} in both")
        sentence = "".join(parts) + "."
        for c in by_tie:
            r = find(c)
            d = find(r["dominated_beyond_variation_by"].split()[0])
            sentence += (f" {c} lies on the exact front only because {d['config']}'s area is "
                         f"{pct(rel_diff_pct(ctx.tv(r, ycol), ctx.tv(d, ycol)))} above its own, inside the "
                         f"{thr_area(ctx)} area variation, while {d['config']} is better beyond the variation in "
                         f"{xname} ({xfmt(ctx, d)} against {xfmt(ctx, r)}).")
        others = len(q) - len(open_) - len(by_tie)
        sentence += f" The other {others} are dominated beyond the variation."
        return holds, sentence, {"not_excluded": open_, "front_by_tie": by_tie}
    return fn


_front_claim("rq1.front_time", "pareto_time", "time_per_transform_ns", "syn_ach_area_um2", "time per transform",
             "area", {"lut256", "rfold8", "rpipe8"}, {"rfold12"},
             "At each configuration's own achieved post-synthesis clock",
             lambda ctx, r: ns(ctx.tv(r, "time_per_transform_ns")))
_front_claim("rq1.front_ii", "pareto_ii", "cyc_ii_cycles", "syn_common_area_um2", "II", "area",
             {"lut256", "rfold8", "rfold12", "rpipe8"}, {"rfold10"},
             "At the common clock, with II in cycles (exact)", lambda ctx, r: f"II {r['cyc_ii_cycles']}")
_front_claim("rq1.front_latency", "pareto_latency", "latency_ns", "syn_ach_area_um2", "latency", "area",
             {"lut256", "rfold8"}, {"rfold12"},
             "For one isolated transform (latency in ns at each configuration's own achieved clock)",
             lambda ctx, r: f"latency {ns(ctx.tv(r, 'latency_ns'), 1)}")


# ============================================================================
# Research question, second half: who benefits from a lower II
# ============================================================================

PAIRS_FILE = "results/robot/core_pairs.csv"
WORKLOAD = "results/cycle/workload.csv"


def _pair(ctx, a, b):
    return next(r for r in ctx.csv(PAIRS_FILE) if (r["config_a"], r["config_b"]) == (a, b))


@claim("rq2.loop", "rq2", MEASURED, "robot",
       [DESIGNS + ": robot_cycles_per_tick, cyc_ii_cycles",
        "results/robot/core_pairs.csv: closed_loop_values_identical, closed_loop_stamps_identical"],
       "in the closed loop the folded and pipelined member of each pair take the same cycles per tick and give "
       "identical traces, although their II differs")
def _loop(ctx):
    out, holds = [], True
    for a, b in PAIRS_SCHEDULE:
        p = _pair(ctx, a, b)
        same = (ctx.row(a)["robot_cycles_per_tick"] == ctx.row(b)["robot_cycles_per_tick"]
                and p["closed_loop_values_identical"] == "yes" and p["closed_loop_stamps_identical"] == "yes"
                and ctx.row(a)["cyc_ii_cycles"] != ctx.row(b)["cyc_ii_cycles"])
        holds &= same
        out.append(f"{a} (II {ctx.s(a, 'cyc_ii_cycles')}) and {b} (II {ctx.s(b, 'cyc_ii_cycles')}) both take "
                   f"{ctx.s(a, 'robot_cycles_per_tick', 'cycles')} per tick")
    text = ("In the closed robot loop each control tick is a forward transform, the controller, and an inverse "
            "transform that needs the controller's result, so only latency counts: " + "; ".join(out)
            + ", and each pair's runs are identical in every value and every cycle stamp (results/robot/"
            "core_pairs.csv). The initiation interval never shows in this loop.")
    return holds, text, {"tick_fold14": ctx.v("fold14", "robot_cycles_per_tick"),
                         "tick_rfold14": ctx.v("rfold14", "robot_cycles_per_tick")}


def _workload(ctx, config, kind):
    return next(r for r in ctx.csv(WORKLOAD) if r["config"] == config and r["clock_kind"] == kind)


@claim("rq2.stream", "rq2", DERIVED, "derived_syn",
       [DESIGNS + ": cyc_ii_cycles, syn_ach_period_ns, throughput_mtps"],
       "for independent vectors the pipelined core of each pair sustains more than ten times the folded core's "
       "rate, in proportion to the II ratio, at achieved clocks that tie")
def _stream(ctx):
    parts, holds = [], True
    for f, p in PAIRS_SCHEDULE:
        tf, tp = ctx.v(f, "throughput_mtps"), ctx.v(p, "throughput_mtps")
        tie = is_tie(ctx.v(f, "syn_ach_period_ns"), ctx.v(p, "syn_ach_period_ns"), ctx.th.period_pct)
        holds &= tie and tp / tf > 10
        parts.append(f"{p} sustains {times(tp)} M transforms/s against {times(tf)} for {f}, {times(tp / tf, 1)} times "
                     f"as many (II {ctx.s(p, 'cyc_ii_cycles')} against {ctx.s(f, 'cyc_ii_cycles')}, achieved "
                     f"periods {ns(ctx.v(p, 'syn_ach_period_ns'))} and {ns(ctx.v(f, 'syn_ach_period_ns'))})")
    text = ("For a stream of independent vectors the rate is 1 / (II x clock period). At each core's achieved "
            "post-synthesis clock, " + "; ".join(parts) + ".")
    return holds, text, {c: ctx.v(c, "throughput_mtps") for c in ("fold14", "pipe14", "rfold14", "rpipe14")}


@claim("rq2.tick", "rq2", DERIVED, "rtl_cycles",
       ["results/cycle/workload.csv: config, clock_kind, clock_mhz, tick_budget_cycles, joint_update_cycles, "
        "tick_share_pct, joints_per_tick_sequential, joints_per_tick_streamed"],
       "at the robot's control tick every default design is idle almost all the time; a lower II raises the "
       "number of joints one core can serve only when their transforms are streamed")
def _tick(ctx):
    rows = [_workload(ctx, c, "assumed") for c in DEFAULTS_ORDER]
    share = max((ctx.cv(WORKLOAD, r, "tick_share_pct") for r in rows), key=float)
    worst = [r["config"] for r in rows if float(r["tick_share_pct"]) == share]
    f, p = _workload(ctx, "fold14", "achieved"), _workload(ctx, "pipe14", "achieved")
    a = rows[0]
    tick_us = ctx.cv(WORKLOAD, a, "tick_budget_cycles") / ctx.cv(WORKLOAD, a, "clock_mhz")
    holds = (share < 1.0 and f["joints_per_tick_sequential"] == p["joints_per_tick_sequential"]
             and float(p["joints_per_tick_streamed"]) > 10 * float(f["joints_per_tick_streamed"]))
    cyc_row = next(r for r in rows if r["config"] == worst[0])

    def j(r, col):
        return cnt(ctx.cv(WORKLOAD, r, col))
    text = (f"With one forward and one inverse transform per {num(tick_us, 'g', 'us')} control tick, the slowest "
            f"default designs ({names(worst)}, {ctx.cs(WORKLOAD, cyc_row, 'joint_update_cycles', 'cycles')} per "
            f"update) keep the core busy for {pct(share, 2)} of the tick at an assumed "
            f"{num(ctx.cv(WORKLOAD, a, 'clock_mhz'), 'g', 'MHz')} clock (results/cycle/workload.csv). Serving many "
            f"joints, one core could finish {j(p, 'joints_per_tick_sequential')} joints per tick one after "
            f"another with pipe14 and {j(f, 'joints_per_tick_sequential')} with fold14 at their achieved clocks, "
            f"the same number, but {j(p, 'joints_per_tick_streamed')} against "
            f"{j(f, 'joints_per_tick_streamed')} when the forward transforms of all joints are streamed (an "
            f"upper bound that counts no controller time).")
    return holds, text, {"tick_us": tick_us, "share": share, "clock_mhz": ctx.cv(WORKLOAD, a, "clock_mhz"),
                         "update_cycles": ctx.cv(WORKLOAD, cyc_row, "joint_update_cycles"),
                         "seq_pipe": ctx.cv(WORKLOAD, p, "joints_per_tick_sequential"),
                         "seq_fold": ctx.cv(WORKLOAD, f, "joints_per_tick_sequential"),
                         "stream_pipe": ctx.cv(WORKLOAD, p, "joints_per_tick_streamed"),
                         "stream_fold": ctx.cv(WORKLOAD, f, "joints_per_tick_streamed")}


ROBOT_CORES_FILE = "results/robot/cores.csv"


@claim("rq2.answer", "rq2", DERIVED, "derived_syn",
       [DESIGNS + ": cyc_latency_cycles, latency_ns, syn_ach_period_ns, default_design",
        WORKLOAD + ": config, clock_kind, clock_mhz, max_control_rate_khz",
        "params/robot.json: timing.sample_rate_hz",
        ROBOT_CORES_FILE + ": dev_float_theta_peak_deg, tracking_peak_deg",
        PAIRS_FILE + ": closed_loop_values_identical"],
       "faster sustained throughput benefits a stream of independent vectors, not a single feedback loop; at the "
       "robot's control rate neither II nor latency limits the loop")
def _answer(ctx):
    lat = {c: ctx.v(c, "latency_ns") for c in DEFAULTS_ORDER}
    best = min(lat, key=lambda c: float(lat[c]))
    others = [lat[c] for c in DEFAULTS_ORDER if c != best]
    rows = [_workload(ctx, c, "assumed") for c in DEFAULTS_ORDER]
    slow = min(rows, key=lambda r: float(r["max_control_rate_khz"]))
    slowest = [r["config"] for r in rows if r["max_control_rate_khz"] == slow["max_control_rate_khz"]]
    max_rate = ctx.cv(WORKLOAD, slow, "max_control_rate_khz")
    mhz = ctx.cv(WORKLOAD, slow, "clock_mhz")
    rate = ctx.jv("params/robot.json", "timing.sample_rate_hz") / 1000
    factor = max_rate / rate
    cores = ctx.csv(ROBOT_CORES_FILE)
    dev = max(float(r["dev_float_theta_peak_deg"]) for r in cores)
    track = min(float(r["tracking_peak_deg"]) for r in cores)
    pairs_same = all(_pair(ctx, a, b)["closed_loop_values_identical"] == "yes" for a, b in PAIRS_SCHEDULE)
    holds = (best == "lut256" and all(not is_tie(lat[best], o, ctx.th.period_pct) for o in others)
             and pairs_same and factor > 100 and dev < track / 100)
    text = (f"So a lower II (faster sustained throughput) benefits a stream of independent vectors and does not "
            f"benefit a single feedback loop, which waits for two dependent transforms per update. Latency is the "
            f"only cycle property such a loop could use, and at this robot's {num(rate, 'g', 'kHz')} control rate it "
            f"does not limit the loop either: the slowest default designs ({names(slowest)}, "
            f"{ctx.cs(WORKLOAD, slow, 'joint_update_cycles', 'cycles')} per update) would start to limit it only "
            f"above {num(max_rate, ',.0f', 'kHz')} at an assumed {num(mhz, 'g', 'MHz')} clock, {times(factor, 0)} "
            f"times the robot's rate, and every core tracks the lift like the float64 run (robot.tracking). Of the "
            f"default designs lut256 has the shortest latency, {ctx.s(best, 'cyc_latency_cycles', 'cycles')} per "
            f"transform or {ns(lat[best], 1)} at its achieved clock against {ns(min(others, key=float), 1)} to "
            f"{ns(max(others, key=float), 1)}; that lead would count only in a loop far faster than this one.")
    return holds, text, {"best": best, "best_cycles": ctx.v(best, "cyc_latency_cycles"), "best_ns": lat[best],
                         "others_min": min(others, key=float), "others_max": max(others, key=float),
                         "max_rate_khz": max_rate, "mhz": mhz, "factor": factor, "rate_khz": rate,
                         **{f"lat_{c}": lat[c] for c in DEFAULTS_ORDER}}


# ============================================================================
# Class techniques
# ============================================================================

ENERGY_PARTS = "results/gls/energy_parts.csv"
SYN_SCRIPT = "syn/dc_synth.tcl"


def duty_idle_share(ctx: Context, config: str) -> Val:
    """Share (%) of a core's robot-duty power estimate that is idle clocking and leakage: the flip-flops'
    internal power (mostly their clock pins), the clock net and the leakage of every part."""
    rows = [r for r in ctx.csv(ENERGY_PARTS) if r["config"] == config and r["workload"] == "duty"]
    tot = sum(float(r["est_total_uw"]) for r in rows)
    idle = sum(float(r["est_leakage_uw"]) for r in rows) + sum(
        float(r["est_internal_uw"]) for r in rows if r["kind"] == "flip-flops") + sum(
        float(r["est_switching_uw"]) for r in rows if r["kind"] == "clock net")
    return Val(100 * idle / tot, {(ENERGY_PARTS, "est_*_uw (workload duty)")}, True)


def compile_commands(ctx: Context) -> list[str]:
    return [l.strip() for l in ctx.text(SYN_SCRIPT).splitlines()
            if not l.lstrip().startswith("#") and re.search(r"\bcompile_ultra\b", l)]


@claim("tech.folding", "tech", MIXED, "syn",
       [DESIGNS + ": syn_common_area_um2, syn_common_ff, cyc_ii_cycles, cyc_latency_cycles, "
        "gls_energy_per_transform_pj, pnr_energy_per_transform_pj, gls_duty_power_uw, gls_period_ns",
        ENERGY_PARTS + ": config, workload duty, kind, est_internal_uw, est_switching_uw, est_leakage_uw, "
        "est_total_uw", SYN_SCRIPT + ": the compile_ultra command", "results/synth/variation.csv"],
       "folding (resource sharing) makes the core smaller beyond the variation at equal latency and raises the "
       "energy per transform, post-synthesis and post-route; at the robot duty, where idle clocking and leakage "
       "dominate an ungated core, the folded core draws less power")
def _folding(ctx):
    parts, holds = [], True
    for f, p in PAIRS_SCHEDULE:
        ar = ratio_val(ctx, f, p, "syn_common_area_um2")
        e1, e2 = ratio_val(ctx, f, p, "gls_energy_per_transform_pj"), ratio_val(ctx, f, p, "pnr_energy_per_transform_pj")
        dp = ratio_val(ctx, f, p, "gls_duty_power_uw")
        holds &= (ar < 1 and not is_tie(ctx.v(f, "syn_common_area_um2"), ctx.v(p, "syn_common_area_um2"), ctx.th.area_pct)
                  and e1 > 1 and e2 > 1 and dp < 1
                  and ctx.row(f)["cyc_latency_cycles"] == ctx.row(p)["cyc_latency_cycles"])
        if not parts:
            parts.append(f"{f} against {p}: area x{times(ar)} ({area(ctx.v(f, 'syn_common_area_um2'))} against "
                         f"{area(ctx.v(p, 'syn_common_area_um2'))}), {ctx.s(f, 'syn_common_ff')} against "
                         f"{ctx.s(p, 'syn_common_ff')} flip-flops, II {ctx.s(f, 'cyc_ii_cycles')} against "
                         f"{ctx.s(p, 'cyc_ii_cycles')} at the same latency of "
                         f"{ctx.s(f, 'cyc_latency_cycles', 'cycles')}; energy per transform x{times(e1)} before and "
                         f"x{times(e2)} after layout, robot-duty power x{times(dp)} (estimates)")
        else:
            parts.append(f"{f} against {p}: area x{times(ar)}, {ctx.s(f, 'syn_common_ff')} against "
                         f"{ctx.s(p, 'syn_common_ff')} flip-flops, energy x{times(e1)} and x{times(e2)}, duty power "
                         f"x{times(dp)}")
    shares = [duty_idle_share(ctx, c) for c in DEFAULTS_ORDER]
    low = min(shares, key=float)
    gated = any("-gate_clock" in c for c in compile_commands(ctx))
    holds &= float(low) >= 99 and not gated and bool(compile_commands(ctx))
    text = ("Folding reuses one micro-rotation stage for all N iterations of the iterated datapath. " + "; ".join(parts)
            + ". A folded core pays its clock, registers and leakage for II cycles per transform: it is smaller but "
            "spends more energy per transform. The robot-duty power is that of an ungated core clocked at "
            f"{ns(ctx.v('fold14', 'gls_period_ns'))} for two transforms per tick: idle clocking and leakage make up "
            f"{pct(low, 1)} or more of it in each of the five designs, so a duty-power ratio is close to the "
            "flip-flop ratio; clock gating, which this flow does not insert (no -gate_clock in syn/dc_synth.tcl), "
            "would remove most of it.")
    vals = {"duty_idle_min": low}
    for f, p in PAIRS_SCHEDULE:
        k = f.rstrip("0123456789")
        vals.update({f"{k}_area_ratio": ratio_val(ctx, f, p, "syn_common_area_um2"),
                     f"{k}_ff_ratio": ratio_val(ctx, f, p, "syn_common_ff"),
                     f"{k}_ff": ctx.v(f, "syn_common_ff"), f"{k}_ff_pipe": ctx.v(p, "syn_common_ff"),
                     f"{k}_ii": ctx.v(f, "cyc_ii_cycles"), f"{k}_ii_pipe": ctx.v(p, "cyc_ii_cycles"),
                     f"{k}_ii_ratio": ratio_val(ctx, f, p, "cyc_ii_cycles"),
                     f"{k}_latency": ctx.v(f, "cyc_latency_cycles"),
                     f"{k}_latency_ratio": ratio_val(ctx, f, p, "cyc_latency_cycles"),
                     f"{k}_energy_pre": ratio_val(ctx, f, p, "gls_energy_per_transform_pj"),
                     f"{k}_energy_post": ratio_val(ctx, f, p, "pnr_energy_per_transform_pj"),
                     f"{k}_duty_power": ratio_val(ctx, f, p, "gls_duty_power_uw"),
                     f"{k}_area": ctx.v(f, "syn_common_area_um2"), f"{k}_area_pipe": ctx.v(p, "syn_common_area_um2")})
    vals["gls_period"] = ctx.v("fold14", "gls_period_ns")
    return holds, text, vals


def _fit(xs, ys):
    slope, icpt = np.polyfit(xs, [float(y) for y in ys], 1)
    pred = slope * np.asarray(xs) + icpt
    ss = float(np.sum((np.asarray([float(y) for y in ys]) - pred) ** 2))
    tot = float(np.sum((np.asarray([float(y) for y in ys]) - np.mean([float(y) for y in ys])) ** 2))
    src = sources_of(*ys)
    return Val(float(slope), src, True), Val(1 - ss / tot, src, True)


@claim("tech.scaling", "tech", DERIVED, "syn",
       [DESIGNS + ": arch, precision, unroll, syn_common_area_um2", "results/synth/variation.csv"],
       "the folded CORDIC's area does not change with N beyond the variation; the folded rotator's area varies "
       "by more than the variation but follows no trend in N; the pipelined cores' area grows linearly with N")
def _scaling(ctx):
    rows = [r for r in ctx.manifest() if r["unroll"] == "1" and r["syn_common_met"] == "yes"]
    out, holds = [], True
    for arch in ("fold", "rfold"):
        mine = [r for r in rows if r["arch"] == arch]
        a = [ctx.v(r["config"], "syn_common_area_um2") for r in mine]
        lo, hi = min(a, key=float), max(a, key=float)
        spread = 100 * (hi - lo) / lo
        part = (f"the {arch} configurations span {pct(spread)} over N = "
                f"{min(int(r['precision']) for r in mine)} to {max(int(r['precision']) for r in mine)}")
        if arch == "fold":
            holds &= spread <= ctx.th.area_pct + 1e-9
        else:
            # Beyond the tie, but not a growth with N: a straight line explains little of it and the
            # smallest and the largest configuration are not the ones with the fewest and the most
            # micro-rotations.
            _, r2 = _fit([int(r["precision"]) for r in mine], a)
            small = min(mine, key=lambda r: float(ctx.v(r["config"], "syn_common_area_um2")))
            large = max(mine, key=lambda r: float(ctx.v(r["config"], "syn_common_area_um2")))
            n_lo, n_hi = min(int(r["precision"]) for r in mine), max(int(r["precision"]) for r in mine)
            holds &= (spread > ctx.th.area_pct and r2 < 0.5
                      and int(small["precision"]) != n_lo and int(large["precision"]) != n_hi)
            part += (f" with no trend in N (straight-line fit, R^2 {num(r2, '.2f')}; the smallest is "
                     f"{small['config']}, the largest {large['config']})")
        out.append(part)
    for arch in ("pipe", "rpipe"):
        mine = [r for r in rows if r["arch"] == arch]
        slope, r2 = _fit([int(r["precision"]) for r in mine], [ctx.v(r["config"], "syn_common_area_um2") for r in mine])
        holds &= slope > 0 and r2 >= 0.98
        out.append(f"the {arch} configurations grow by {num(slope, ',.0f', 'um^2')} per micro-rotation (straight-line "
                   f"fit, R^2 {num(r2, '.4f')})")
    text = ("At the common clock, " + names(out) + f": the folded CORDIC's area does not change with N beyond "
            f"the {thr_area(ctx)} area variation and the folded rotator's does not grow with N, while each pipeline "
            f"stage adds its registers and adders.")
    return holds, text, {}


def _unroll_rows(ctx, arch):
    rows = [r for r in ctx.manifest() if r["arch"] == arch and r["precision"] == "14"]
    return sorted(rows, key=lambda r: int(r["unroll"]))


@claim("tech.unfold_folded", "tech", DERIVED, "derived_syn",
       [DESIGNS + ": unroll, rotation_cycles, cyc_ii_cycles, time_per_transform_ns, syn_ach_period_ns, "
        "syn_ach_area_um2"],
       "unfolding the folded cores shortens the time per transform beyond the variation, with a plateau of tied "
       "UNROLL values, at a larger area; the II falls only to ceil(N / UNROLL) + 1")
def _unfold_folded(ctx):
    parts, holds, vals = [], True, {"period_thr": ctx.period_thr}
    comb = 100 * ((1 + ctx.th.area_pct / 100) * (1 + ctx.th.period_pct / 100) - 1)
    for arch in ("fold", "rfold"):
        rows = _unroll_rows(ctx, arch)
        u1 = rows[0]
        best = min(rows, key=lambda r: float(r["time_per_transform_ns"]))
        tb = ctx.v(best["config"], "time_per_transform_ns")
        t1 = ctx.v(u1["config"], "time_per_transform_ns")
        tied = [r["unroll"] for r in rows if r is not best
                and is_tie(float(r["time_per_transform_ns"]), tb, ctx.th.period_pct)]
        ii_ok = all(int(r["cyc_ii_cycles"]) == -(-int(r["precision"]) // int(r["unroll"])) + 1 for r in rows)
        at = {r["unroll"]: ctx.v(r["config"], "syn_ach_area_um2") * ctx.v(r["config"], "time_per_transform_ns")
              for r in rows}
        at_best = min(at, key=lambda u: float(at[u]))
        at_tied = [u for u in at if u != at_best and rel_diff_pct(at[u], at[at_best]) <= comb + 1e-9]
        holds &= (best is not u1 and not is_tie(tb, t1, ctx.th.period_pct) and bool(tied) and ii_ok
                  and float(best["syn_ach_area_um2"]) > float(u1["syn_ach_area_um2"]))
        a1, ab = ctx.v(u1["config"], "syn_ach_area_um2"), ctx.v(best["config"], "syn_ach_area_um2")
        vals.update({f"{arch}_t1": t1, f"{arch}_best": tb, f"{arch}_best_unroll": Val(float(best["unroll"]),
                     {(DESIGNS, "unroll")}), f"{arch}_change_pct": 100 * (tb / t1 - 1),
                     f"{arch}_tied": tied, f"{arch}_area_change_pct": 100 * (ab / a1 - 1),
                     f"{arch}_at_best_unroll": Val(float(at_best), {(DESIGNS, "unroll")}),
                     f"{arch}_at_tied": at_tied,
                     **({f"{arch}_at_tied_unroll": Val(float(at_tied[0]), {(DESIGNS, "unroll")})}
                        if len(at_tied) == 1 else {}),
                     **{f"{arch}_ii_u{r['unroll']}": ctx.v(r["config"], "cyc_ii_cycles") for r in rows}})
        parts.append(f"{u1['config']}: II {names(ctx.s(r['config'], 'cyc_ii_cycles') for r in rows)} for UNROLL "
                     f"{names(r['unroll'] for r in rows)}; {ns(t1)} per transform at UNROLL 1, shortest "
                     f"{ns(tb)} at UNROLL {best['unroll']} ({pct(100 * (tb / t1 - 1))}), "
                     f"tied within the {thr_period(ctx)} period variation with UNROLL {names(tied)}; area "
                     f"{area(a1)} -> {area(ab)} ({num(100 * (ab / a1 - 1), '+.1f', '%')}); area x time per transform lowest at "
                     f"UNROLL {at_best}"
                     + (f", within the combined area and period variation of UNROLL {names(at_tied)}" if at_tied
                        else ""))
    text = ("Unfolding chains UNROLL (U) micro-rotations in one clock period, so a folded core needs C = ceil(N / U) "
            "rotation cycles plus its load cycle: II = C + 1, while the chained micro-rotations lengthen the period. "
            "At each row's achieved clock: " + "; ".join(parts)
            + ". The time per transform reaches a plateau, not a single optimum: the load cycle stays and the "
            "period grows as the rotation cycles shrink.")
    return holds, text, vals


@claim("tech.unfold_pipelined", "tech", DERIVED, "derived_syn",
       [DESIGNS + ": unroll, syn_ach_period_ns, latency_ns, syn_ach_ff, time_per_transform_ns"],
       "coarser pipelining (UNROLL 2) keeps the pipelined cores' clock within the variation and shortens their "
       "latency beyond it with fewer flip-flops; larger UNROLL only slows them")
def _unfold_pipelined(ctx):
    parts, holds = [], True
    for arch in ("pipe", "rpipe"):
        rows = _unroll_rows(ctx, arch)
        u1, u2 = rows[0], rows[1]
        rest = rows[2:]
        p1, p2 = ctx.v(u1["config"], "syn_ach_period_ns"), ctx.v(u2["config"], "syn_ach_period_ns")
        l1, l2 = ctx.v(u1["config"], "latency_ns"), ctx.v(u2["config"], "latency_ns")
        holds &= (is_tie(p1, p2, ctx.th.period_pct) and l2 < l1 and not is_tie(l1, l2, ctx.th.period_pct)
                  and int(u2["syn_ach_ff"]) < int(u1["syn_ach_ff"])
                  and all(float(r["time_per_transform_ns"]) > p1
                          and not is_tie(float(r["time_per_transform_ns"]), p1, ctx.th.period_pct) for r in rest))
        parts.append(f"{u2['config']} closes at {ns(p2)} against {ns(p1)} for {u1['config']} (a tie), latency "
                     f"{ns(l1, 1)} -> {ns(l2, 1)}, flip-flops {ctx.s(u1['config'], 'syn_ach_ff')} -> "
                     f"{ctx.s(u2['config'], 'syn_ach_ff')}; UNROLL {names(r['unroll'] for r in rest)} close at "
                     f"{names(ns(ctx.v(r['config'], 'syn_ach_period_ns')) for r in rest)}")
    text = ("For the pipelined cores UNROLL is coarser pipelining: II stays 1, and only the stage count and the "
            "clock change. " + "; ".join(parts) + ". A second micro-rotation per stage fits in the period the "
            "multiplier stage or the input path already sets; more do not.")
    return holds, text, {}


@claim("tech.rotator", "tech", MIXED, "syn",
       [DESIGNS + ": syn_common_area_um2, syn_common_area_input_scaling_um2, cyc_latency_cycles, "
        "gls_energy_per_transform_pj, pnr_energy_per_transform_pj, acc_peak_err_pu, syn_ach_period_ns, "
        "syn_ach_limiting_class, pnr_achieved_period_ns", "results/synth/variation.csv"],
       "replacing the four multipliers by a constant gain correction makes both schedules smaller beyond the "
       "variation, two cycles shorter, lower in energy per transform and no less accurate at N = 14; the rotators' "
       "clock ties with the multiplier cores' and is limited by the input path, and after layout the folded rotator "
       "closes last")
def _rotator(ctx):
    parts, holds, vals = [], True, {}
    for r, m in (("rfold14", "fold14"), ("rpipe14", "pipe14")):
        da = 100 * (ctx.v(r, "syn_common_area_um2") / ctx.v(m, "syn_common_area_um2") - 1)
        e1, e2 = ratio_val(ctx, r, m, "gls_energy_per_transform_pj"), ratio_val(ctx, r, m, "pnr_energy_per_transform_pj")
        dl = ctx.v(m, "cyc_latency_cycles") - ctx.v(r, "cyc_latency_cycles")
        scale = 100 * ctx.v(r, "syn_common_area_input_scaling_um2") / ctx.v(r, "syn_common_area_um2")
        holds &= (da < 0 and not is_tie(ctx.v(r, "syn_common_area_um2"), ctx.v(m, "syn_common_area_um2"), ctx.th.area_pct)
                  and e1 < 1 and e2 < 1 and dl > 0 and ctx.v(r, "acc_peak_err_pu") <= ctx.v(m, "acc_peak_err_pu")
                  and is_tie(ctx.v(r, "syn_ach_period_ns"), ctx.v(m, "syn_ach_period_ns"), ctx.th.period_pct)
                  and "in2reg" in ctx.row(r)["syn_ach_limiting_class"])
        vals.update({f"{r}_area_pct": da, f"{r}_latency_less": dl, f"{r}_energy_pre": e1, f"{r}_energy_post": e2,
                     f"{r}_period": ctx.v(r, "syn_ach_period_ns"), f"{m}_period": ctx.v(m, "syn_ach_period_ns"),
                     f"{r}_scaling_pct": scale, f"{r}_pnr_period": ctx.v(r, "pnr_achieved_period_ns"),
                     f"{m}_pnr_period": ctx.v(m, "pnr_achieved_period_ns")})
        parts.append(f"{r} against {m}: area {pct(da)}, latency {cnt(dl, 'cycles')} shorter, energy per transform "
                     f"x{times(e1)} before and x{times(e2)} after layout (estimates), clock "
                     f"{ns(ctx.v(r, 'syn_ach_period_ns'))} against {ns(ctx.v(m, 'syn_ach_period_ns'))}, a tie")
    pnr = {c: float(ctx.row(c)["pnr_achieved_period_ns"]) for c in DEFAULTS_ORDER}
    last = [c for c in DEFAULTS_ORDER if pnr[c] == max(pnr.values())]
    holds &= last == ["rfold14"]
    abl = [ctx.row(c) for c in ("rfold14-inputs0", "rpipe14-inputs0")]
    text = ("Rotating the input vector itself instead of a unit vector, as a rotation-mode CORDIC does (a known "
            "technique: the Rotate configuration of [2], [3]), removes the coefficient datapath and its four general "
            "multipliers; the CORDIC gain is then corrected by multiplying both inputs by a constant, which synthesis "
            "builds from shifts and adds. " + "; ".join(parts) + ". That input scaling takes "
            f"{pct(vals['rfold14_scaling_pct'])} of rfold14's area and {pct(vals['rpipe14_scaling_pct'])} of "
            "rpipe14's, and its path from the pins sets the rotators' clock: with every input path untimed, another "
            "constraint set, "
            + names(f"{a['base_config']} closes at {ns(ctx.v(a['config'], 'syn_ach_period_ns'))}" for a in abl)
            + f". After layout rfold14 closes last of the five, at {ns(vals['rfold14_pnr_period'])} against "
              f"{ns(vals['fold14_pnr_period'])} for fold14 (lim.ladder).")
    vals.update({f"{a['base_config']}_untimed": ctx.v(a["config"], "syn_ach_period_ns") for a in abl})
    return holds, text, vals


@claim("tech.depth", "tech", MEASURED, "syn",
       [DESIGNS + ": arch, precision, acc_peak_err_pu, syn_common_area_rom_um2, syn_common_area_um2"],
       "each doubling of the table depth roughly halves the LUT's peak error and grows its table and core area")
def _depth(ctx):
    rows = sorted((r for r in ctx.manifest() if r["arch"] == "lut"), key=lambda r: int(r["precision"]))
    errs = [ctx.v(r["config"], "acc_peak_err_pu") for r in rows]
    ratios = [a / b for a, b in zip(errs, errs[1:])]
    roms = [ctx.v(r["config"], "syn_common_area_rom_um2") for r in rows]
    cores = [ctx.v(r["config"], "syn_common_area_um2") for r in rows]
    holds = (all(1.8 <= x <= 2.2 for x in ratios) and [float(x) for x in roms] == sorted(float(x) for x in roms)
             and [float(x) for x in cores] == sorted(float(x) for x in cores))
    text = (f"Table depth sets the LUT's error: each doubling of the quarter-wave intervals, from "
            f"{rows[0]['rom_intervals']} to {rows[-1]['rom_intervals']}, divides the peak error by "
            f"{times(min(ratios, key=float))} to {times(max(ratios, key=float))} (phase truncation to the table grid "
            f"dominates), while the two table copies grow from {area(roms[0])} to {area(roms[-1])} and the core from "
            f"{area(cores[0])} to {area(cores[-1])} at the common clock.")
    return holds, text, {"factor_min": min(ratios, key=float), "factor_max": max(ratios, key=float),
                         "rom_min": roms[0], "rom_max": roms[-1], "core_min": cores[0], "core_max": cores[-1]}


@claim("tech.iterations", "tech", MEASURED, "rtl_accuracy",
       [DESIGNS + ": arch, precision, unroll, acc_peak_err_pu"],
       "each two added micro-rotations lower the CORDIC and rotator peak error, by a factor that shrinks as the "
       "error approaches the output rounding")
def _iterations(ctx):
    out, holds, vals = [], True, {}
    for arch in ("fold", "rfold"):
        rows = sorted((r for r in ctx.manifest() if r["arch"] == arch and r["unroll"] == "1"),
                      key=lambda r: int(r["precision"]))
        errs = [ctx.v(r["config"], "acc_peak_err_pu") for r in rows]
        ratios = [a / b for a, b in zip(errs, errs[1:])]
        holds &= all(x > 1 for x in ratios) and ratios[-1] < ratios[0]
        vals.update({f"{arch}_first": ratios[0], f"{arch}_last": ratios[-1]})
        out.append(f"{arch} N = {rows[0]['precision']} to {rows[-1]['precision']}: factors "
                   f"{', '.join(times(x) for x in ratios)}")
    lsb = ctx.v("fold16", "acc_peak_err_pu") / ctx.v("fold16", "acc_peak_err_lsb")
    text = ("Iteration count, the precision of the angle path: each two more micro-rotations divide the peak error by "
            + "; ".join(out) + f" (the pipelined forms are bit-identical). The factor shrinks because the residual "
            f"angle falls towards the single output rounding, half an output LSB ({pu(lsb / 2)}).")
    vals["half_lsb"] = lsb / 2
    return holds, text, vals


WORDLENGTH = "results/accuracy/word_length_sweep.csv"


@claim("tech.wordlength", "tech", PREDICTED, "acc_model",
       [WORDLENGTH + ": config, parameter, title, bits, knee_bits, contract_bits_beyond_knee, is_contract"],
       "every contract word length lies at or beyond its knee, so no internal word dominates the error")
def _wordlength(ctx):
    rows = [r for r in ctx.csv(WORDLENGTH) if r["is_contract"] == "yes"]
    holds = all(int(r["contract_bits_beyond_knee"]) >= 0 for r in rows)
    text = ("Internal word lengths, from a one-parameter-at-a-time study of the integer model (a prediction, not "
            "an RTL measurement): " + "; ".join(
                f"{r['config']} {r['title']} {ctx.cs(WORDLENGTH, r, 'bits', 'bits')}, "
                f"{ctx.cs(WORDLENGTH, r, 'contract_bits_beyond_knee')} beyond the knee at "
                f"{ctx.cs(WORDLENGTH, r, 'knee_bits')}" for r in rows)
            + ". The contract widths do not limit the error; the precision parameters above do.")
    return holds, text, {}


# ============================================================================
# What the measurements cannot decide
# ============================================================================

RERUN = "results/synth/rerun_check.csv"
CONST_PKG = "rtl/gen/park_const_pkg.sv"


def rerun_counts(ctx: Context) -> tuple[Val, Val]:
    """Repeated synthesis runs of one configuration that gave identical results, and all repeated runs."""
    rows = ctx.csv(RERUN)
    same = Val(sum(r["same"] == "yes" for r in rows), {(RERUN, "same")})
    return same, Val(len(rows), {(RERUN, "config")})


def gain_constants(ctx: Context, ns: list[int]) -> dict[int, str]:
    """The rotators' gain-correction constant X0[N] for each N, as rtl/gen/park_const_pkg.sv defines it."""
    text = ctx.text(CONST_PKG)
    body = text[text.index("function automatic logic signed [23:0] cordic_x0"):]
    found = dict(re.findall(r"^\s*(\d+): return 24'sd(\d+);", body, re.M))
    return {n: found[str(n)] for n in ns}


def threshold_basis(ctx: Context) -> str:
    """What the two tie thresholds are, generated from variation.csv so that it follows its revision."""
    def sourced(name: str) -> str:
        # A set's name may quote the clock constraint it was measured at; that number has a source too.
        return re.sub(r"\d+\.\d+ ns", lambda m: tag(m.group(0), {(ctx.th.source, "period_constraint_ns")}), name)
    return (f"{pct(ctx.area_thr, 2)} in area, the spread of {sourced(ctx.th.area_set)}, and "
            f"{pct(ctx.period_thr, 2)} in achieved period, the spread of the {sourced(ctx.th.period_set)}")


@claim("lim.ties", "lim", DERIVED, "variation",
       ["results/synth/variation.csv (analysis/thresholds.py)", RERUN + ": same",
        "results/summary/pareto_*.csv: status", "results/summary/cheapest.csv: resolved",
        DESIGNS + ": arch, precision, syn_common_area_input_scaling_um2", CONST_PKG + ": cordic_x0"],
       "some rankings of this summary are ties at the variation thresholds, which are spreads between "
       "configurations expected to cost the same, not run-to-run noise")
def _ties(ctx):
    th = ctx.th
    unresolved = [c["arch"] for c in table(ctx, "cheapest") if c["resolved"] != "yes"]
    by_tie = sorted({r["config"] for t in ("pareto_time", "pareto_ii", "pareto_latency") for r in table(ctx, t)
                     if r["status"] in ("front by a tie", "tied with the front")})
    same, runs = rerun_counts(ctx)
    text = (f"Ties. Synthesis is deterministic: {cnt(same)} of {cnt(runs)} repeated runs of one configuration gave "
            f"identical area, cells, slack and netlist (results/synth/rerun_check.csv). The tie thresholds are "
            f"therefore the largest spreads results/synth/variation.csv found between configurations expected to "
            f"cost the same, not run-to-run noise: {threshold_basis(ctx)}. A difference no larger than these is a "
            f"tie. At these thresholds the cheapest qualifying {names(unresolved)} configuration"
            f"{'s are' if len(unresolved) > 1 else ' is'} not resolved, and the front status of {names(by_tie)} "
            f"rests on a tie. A smaller threshold resolves some of these ties, and the build stops at every claim "
            f"whose statement then changes.")
    holds = bool(unresolved or by_tie) and same == runs and float(runs) > 0
    m = re.match(r"rfold N = ([\d, ]+)", th.area_set)
    vals = {"unresolved": unresolved, "tie_statuses": by_tie, "area_thr": ctx.area_thr,
            "period_thr": ctx.period_thr, "reruns_same": same, "reruns": runs}
    if m:
        ns = [int(x) for x in m.group(1).split(",") if x.strip()]
        x0 = gain_constants(ctx, ns)
        cones = [ctx.v(f"rfold{n}", "syn_common_area_input_scaling_um2") for n in ns]
        k = Val(len(set(x0.values())), {(CONST_PKG, "cordic_x0")})
        text += (f" The area threshold's set is not identical RTL: for a rotator N also selects the gain constant "
                 f"of its input scaling ({cnt(k)} different values of X0 over N = {ns[0]} to {ns[-1]}, "
                 f"{CONST_PKG}), and the input-scaling logic alone spans {area(min(cones, key=float))} to "
                 f"{area(max(cones, key=float))} over the set. Part of that spread is a design difference, so the "
                 f"threshold is conservative, and it cannot separate two rfold configurations by construction.")
        holds = holds and float(k) > 1
        vals.update({"x0_values": k, "cone_min": min(cones, key=float), "cone_max": max(cones, key=float)})
    return holds, text, vals


@claim("lim.ladder", "lim", MEASURED, "pnr",
       [DESIGNS + ": syn_ach_bracket_pct, pnr_achieved_period_ns, pnr_achieved_range_min_ns, pnr_achieved_range_max_ns"],
       "achieved clocks are ladder points; after layout only some pairs of the five designs are ordered beyond "
       "the measured tool noise")
def _ladder(ctx):
    rows = ctx.manifest()
    br = [ctx.v(r["config"], "syn_ach_bracket_pct") for r in rows]
    five = [ctx.row(c) for c in DEFAULTS_ORDER]
    resolved = []
    for i, a in enumerate(five):
        for b in five[i + 1:]:
            if float(a["pnr_achieved_range_max_ns"]) < float(b["pnr_achieved_range_min_ns"]):
                resolved.append(f"{a['config']} faster than {b['config']}")
            elif float(b["pnr_achieved_range_max_ns"]) < float(a["pnr_achieved_range_min_ns"]):
                resolved.append(f"{b['config']} faster than {a['config']}")
    pairs = len(five) * (len(five) - 1) // 2
    text = (f"Clock resolution. A post-synthesis achieved period is the smallest passing point of a ladder; the "
            f"true limit lies within a bracket of {pct(min(br, key=float))} to {pct(max(br, key=float))} below it. "
            f"After layout, allowing for the tool noise results/pnr measured, {len(resolved)} of the {pairs} pairs of "
            f"the five designs are ordered ({names(resolved)}), and results/pnr calls even these weak because the "
            f"noise is a lower bound.")
    return len(resolved) < pairs, text, {"resolved_pairs": resolved,
                                         "n_ordered": Val(len(resolved), {(DESIGNS, "pnr_achieved_range_min_ns"),
                                                                          (DESIGNS, "pnr_achieved_range_max_ns")}),
                                         "n_pairs": Val(pairs, {(DESIGNS, "config")}),
                                         "bracket_min": min(br, key=float), "bracket_max": max(br, key=float)}


@claim("lim.input_path", "lim", MEASURED, "syn",
       [DESIGNS + ": syn_ach_in2reg_slack_at_first_fail_ns, config"],
       "a part of the achieved clocks, lut256's among them, may depend on the input delay the synthesis flow assumes")
def _input_path(ctx):
    rows = ctx.manifest()
    dep = [r["config"] for r in rows if float(r["syn_ach_in2reg_slack_at_first_fail_ns"]) <= 0]
    holds = "lut256" in dep and 0 < len(dep) < len(rows)
    rot1 = [r["config"] for r in rows if r["has_multipliers"] == "no" and r["unroll"] == "1"]
    shown = ([c for c in dep if c not in rot1] + [f"all {len(rot1)} rotators with UNROLL = 1"]
             if rot1 and set(rot1) <= set(dep) else dep)
    text = (f"Input timing. In {len(dep)} of the {len(rows)} configurations the input-to-register path fails or "
            f"has zero slack one ladder step below the achieved period ({names(shown)}), so their achieved clocks, "
            f"and every time derived from them here, may depend on the input delay the synthesis flow assumes "
            f"(a fixed share of the period). lut256's latency lead in a single loop is among them.")
    return holds, text, {"input_dependent": dep}


@claim("lim.estimates", "lim", ESTIMATED, "gls",
       [DESIGNS + ": gls_energy_per_transform_pj, pnr_energy_per_transform_pj, gls_duty_trace"],
       "power and energy are tool estimates; the two analyses order the five designs the same way by energy per "
       "transform")
def _estimates(ctx):
    pre = {c: ctx.v(c, "gls_energy_per_transform_pj") for c in DEFAULTS_ORDER}
    post = {c: ctx.v(c, "pnr_energy_per_transform_pj") for c in DEFAULTS_ORDER}
    order_pre = sorted(pre, key=lambda c: float(pre[c]))
    order_post = sorted(post, key=lambda c: float(post[c]))
    r = [post[c] / pre[c] for c in DEFAULTS_ORDER]
    float_trace = [c for c in DEFAULTS_ORDER if ctx.row(c)["gls_duty_trace"].endswith("trace_float.csv")]
    text = (f"Estimates. Every power and energy number is a tool estimate from simulated switching activity: "
            f"Design Compiler on the pre-layout netlist at the synthesis common clock (results/gls) and PrimePower on "
            f"the routed netlist at the place-and-route common period (results/pnr), both at the slow corner. The "
            f"post-route energy per transform is {times(min(r, key=float))} to {times(max(r, key=float))} times the "
            f"pre-layout one, and both order the five designs {' < '.join(order_post)}. Neither analysis was "
            f"repeated, so its own variation is not known.")
    if float_trace:
        text += (f" The robot-duty inputs of {names(float_trace)} came from the float64 loop, not from their own "
                 f"RTL loop (results/gls).")
    return order_pre == order_post, text, {"order": order_post}


@claim("lim.scope", "lim", MEASURED, "robot",
       ["results/robot/cores.csv: fwd_input_peak_code, inv_input_peak_code"],
       "the robot loop exercises a small part of the input word")
def _scope(ctx):
    c = ctx.csv("results/robot/cores.csv")
    fwd = max((ctx.cv("results/robot/cores.csv", r, "fwd_input_peak_code") for r in c), key=float)
    inv = max((ctx.cv("results/robot/cores.csv", r, "inv_input_peak_code") for r in c), key=float)
    full = 2 ** 15
    text = (f"Scope. One library corner (the slow corner named in every stage above), one educational standard-cell "
            f"library, one robot trajectory and one load: the largest forward input code was {cnt(fwd)} and the "
            f"largest inverse input code {cnt(inv)} of {full:,} ({pct(100 * fwd / full)} and {pct(100 * inv / full)} "
            f"of the signed 16-bit range), so the finding that the choice of core does not change the tracking holds "
            f"for this load only.")
    return fwd < full / 2, text, {"fwd_pct": 100 * fwd / full, "inv_pct": 100 * inv / full}


def stale_inputs_claim(rows: list[dict]) -> str:
    """Sentence on cross-track inputs recorded with other hashes (not a claim: provenance)."""
    stale = [r for r in rows if r["equal"] != "yes"]
    if not stale:
        return "Every hash one track recorded for another track's file equals the file as it is now."
    by = {}
    for r in stale:
        by.setdefault(r["consumer"], set()).add(r["file"])
    return ("Some tracks recorded other tracks' files with hashes that differ from the files as they are now, so "
            "their own reports were built from older inputs (the joined values are not affected: every track "
            "measured the same RTL): " + "; ".join(f"{k}: {names(sorted(v))}" for k, v in sorted(by.items())) + ".")


# The report's own claims (answer, architecture, verification, accuracy,
# cycles, cost, layout, robot, related work, reproduction, tables) are in
# report/claims_report.py; importing it registers them here.
from report import claims_report  # noqa: E402,F401
