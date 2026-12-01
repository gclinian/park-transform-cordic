#!/usr/bin/env python3
"""Tables of the architecture questions, from the CSV files of results/synth/.

Reads what syn/parse_reports.py wrote (synth_summary.csv, achieved_clock*.csv,
campaigns.csv) and the cycle counts the regression observed in RTL
simulation (results/tests/summary_vcs.csv, recorded with the SHA-256 of the
RTL it simulated), and writes, under results/synth/:

  area_common.csv          every UNROLL = 1 row at the common clock: area by
                           class, by block and by cone (the four multipliers,
                           the rotators' input scaling), flip-flops, cells
  rotator_vs_datapath.csv  each rotator core against the core with the
                           datapath at equal N_ITER and schedule: what the
                           rotator removes and what it adds
  fold_vs_pipe.csv         folded against pipelined core per family and N_ITER
  performance.csv          every configuration at its own achieved clock:
                           time per transform (II x period), latency, throughput,
                           area x time, and the area-time Pareto front
  critical_paths.csv       the worst path, and the register-to-register and
                           input-to-register paths apart, at the achieved and
                           at the common clock
  inputs_ablation.csv      rfold14 and rpipe14 with and without the input paths
                           constrained: the clock of the rotators' own stages
  unroll.csv               the four CORDIC kinds at N = 14 over UNROLL
  unroll_fit.csv           period per micro-rotation: straight-line fits of
                           the achieved period over UNROLL, rows limited by
                           the rotation chain only
  hold.csv                 fold14 and rfold14 with HOLD_COEF = 1 and 0
  variation.csv            how much synthesis alone moves area and achieved
                           period (sets of runs whose architecture says they
                           should be equal); differences below these
                           thresholds are reported as ties, not as findings
  analysis_sources.csv     SHA-256 of every file read, and whether the file
                           describes the RTL as it is now

Nothing here is a new measurement: every number is a measured value of
those files or arithmetic on them (named in the column), and products such
as time per transform combine a measured period with the cycle counts.
"""

from __future__ import annotations

import csv
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_synth  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
RESULTS_DIR = REPO_ROOT / "results" / "synth"
TESTS_DIR = REPO_ROOT / "results" / "tests"
KINDS = ("fold", "pipe", "rfold", "rpipe")          # the four CORDIC kinds
UNROLLS = (1, 2, 4, 7, 14)
STUDY_N = 14


def read_csv(path: Path) -> list[dict]:
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


def write_csv(path: Path, rows: list[dict]) -> None:
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def label(path: Path) -> str:
    """A file's name as the record gives it: results/synth/<name> or
    results/tests/<name>, wherever the directory is (tests use copies)."""
    if path.parent == RESULTS_DIR:
        return f"results/synth/{path.name}"
    if path.parent == TESTS_DIR:
        return f"results/tests/{path.name}"
    return str(path.relative_to(REPO_ROOT))


def f2(x: float) -> str:
    return f"{x:.2f}"


def f3(x: float) -> str:
    return f"{x:.3f}"


class Inputs:
    """The CSV files this script reads, each with its hash and revision status."""

    def __init__(self, manifest: dict):
        self.manifest = manifest
        self.sources: list[dict] = []
        current = run_synth.current_rtl_hashes(REPO_ROOT)
        synth_rtl = {}
        for r in self.load(RESULTS_DIR / "rtl_sources.csv", "synthesised RTL of every campaign"):
            synth_rtl.setdefault(r["campaign"], {})[r["file"]] = r["sha256"]
        self.synth_current = all(h == current for h in synth_rtl.values())
        self.summary = self.load(RESULTS_DIR / "synth_summary.csv", "every run")
        self.achieved = {r["config"]: r for name in ("achieved_clock.csv", "achieved_clock_extension.csv",
                                                     "achieved_clock_ablation.csv")
                         for r in self.load(RESULTS_DIR / name, "achieved clocks")}
        self.campaigns = {r["campaign"]: r for r in self.load(RESULTS_DIR / "campaigns.csv", "campaign record")}
        self.common_period = self.campaigns["common"]["common_period_ns"]
        self.cycles, self.cycles_current = self.observed_cycles(current)
        for s in self.sources:
            if s["file"].startswith("results/synth/"):
                s["describes_current_rtl"] = "yes" if self.synth_current else "no"

    def load(self, path: Path, what: str) -> list[dict]:
        self.sources.append({"file": label(path), "sha256": sha256(path), "read_for": what,
                             "describes_current_rtl": ""})
        return read_csv(path)

    def observed_cycles(self, current: dict) -> tuple[dict, bool]:
        """Latency and II the regression observed per configuration, and
        whether that record simulated the current RTL."""
        path = TESTS_DIR / "summary_vcs.csv"
        versions = json.loads((TESTS_DIR / "versions_vcs.json").read_text())["sources_sha256"]
        same = all(versions.get(rel) == digest for rel, digest in current.items() if rel != "rtl/files.f")
        rows = self.load(path, "latency and II observed in RTL simulation")
        self.sources[-1]["describes_current_rtl"] = "yes" if same else "no"
        self.sources.append({"file": "results/tests/versions_vcs.json",
                             "sha256": sha256(TESTS_DIR / "versions_vcs.json"),
                             "read_for": "RTL hashes of that regression", "describes_current_rtl": ""})
        return {r["config"]: r for r in rows}, same

    def row(self, config: str, campaign: str, period: str) -> dict | None:
        return next((r for r in self.summary if (r["config"], r["campaign"], r["period_constraint_ns"])
                     == (config, campaign, period)), None)

    def common(self, config: str) -> dict | None:
        return self.row(config, "common", self.common_period) or self.row(config, "hold", self.common_period)

    def at_achieved(self, config: str) -> dict | None:
        a = self.achieved.get(config)
        if not a or not a["achieved_period_ns"]:
            return None
        return self.row(config, a["campaign"], a["achieved_period_ns"])


def cycles(inputs: Inputs, cfg: dict) -> tuple[int, int, str]:
    """Latency and II in cycles: observed in RTL simulation when the
    regression record holds the configuration and simulated the current RTL
    and the observation equals the contract; else the contract (DESIGN.md 9.3)."""
    from parkfx import Config
    base = cfg.get("variant_of", cfg["name"])
    c = Config.from_name(base)
    obs = inputs.cycles.get(base)
    if obs and inputs.cycles_current and obs["latency_observed"] and obs["ii_observed"]:
        lat, ii = int(obs["latency_observed"]), int(obs["ii_observed"])
        if (lat, ii) != (c.latency, c.ii):
            sys.exit(f"{base}: the regression observed latency/II {lat}/{ii}, the contract says "
                     f"{c.latency}/{c.ii}")
        return lat, ii, "observed (results/tests/summary_vcs.csv), equal to the contract"
    return c.latency, c.ii, "contract (docs/DESIGN.md 9.3); no current regression record"


def precision(cfg: dict) -> str:
    return str(cfg.get("lut_bits") if cfg["arch"] == "lut" else cfg.get("n_iter"))


# ---------------------------------------------------------------------------
# Q1: area at the common clock
# ---------------------------------------------------------------------------
def area_common(inputs: Inputs) -> list[dict]:
    out = []
    for cfg in run_synth.common_configs(inputs.manifest):
        r = inputs.common(cfg["name"])
        if r is None:
            continue
        total = float(r["area_total_cell_um2"])
        mult = float(r["area_dp_products_um2"] or 0)
        out.append({
            "config": r["config"], "arch": r["arch"], "family": r["family"], "precision": precision(cfg),
            "role": r["role"], "period_constraint_ns": r["period_constraint_ns"], "met": r["met"],
            "worst_slack_ns": r["worst_slack_ns"],
            "area_total_cell_um2": r["area_total_cell_um2"],
            "area_comb_excl_bufinv_um2": r["area_comb_excl_bufinv_um2"], "area_bufinv_um2": r["area_bufinv_um2"],
            "area_seq_um2": r["area_seq_um2"],
            "area_table_um2": r["area_rom_um2"], "area_engine_um2": r["area_trig_engine_um2"],
            "area_datapath_um2": r["area_datapath_um2"], "area_rotator_um2": r["area_rotator_um2"],
            "area_remainder_um2": r["area_remainder_um2"],
            "area_multipliers_um2": r["area_dp_products_um2"],
            "multiplier_share_pct": f"{100 * mult / total:.1f}",
            "area_multipliers_fanin_um2": r["area_dp_products_fanin_um2"],
            "area_operand_buffers_outside_dp_um2": (
                f2(float(r["area_dp_products_fanin_um2"]) - mult) if r["area_dp_products_fanin_um2"] else ""),
            "area_dp_sums_um2": r["area_dp_sums_um2"], "area_in_xy_um2": r["area_in_xy_um2"],
            "area_rotation_um2": r["area_rotation_um2"], "area_post_um2": r["area_post_um2"],
            "ff_count": r["ff_count"], "total_cells": r["total_cells"], "nand2_eq_gates": r["nand2_eq_gates"],
        })
    return out


def rotator_vs_datapath(area: list[dict], inputs: Inputs) -> list[dict]:
    """rfold N against fold N, rpipe N against pipe N, at the common clock."""
    by = {r["config"]: r for r in area}
    out = []
    for base, rot in (("fold", "rfold"), ("pipe", "rpipe")):
        for n in sorted({int(r["precision"]) for r in area if r["arch"] == rot}):
            a, b = by.get(f"{base}{n}"), by.get(f"{rot}{n}")
            if not (a and b):
                continue
            ta, tb = float(a["area_total_cell_um2"]), float(b["area_total_cell_um2"])
            removed = float(a["area_datapath_um2"]) + float(a["area_engine_um2"])
            added = float(b["area_rotator_um2"])
            out.append({
                "schedule": "folded" if base == "fold" else "pipelined", "n_iter": n,
                "datapath_core": a["config"], "rotator_core": b["config"],
                "area_datapath_core_um2": a["area_total_cell_um2"], "area_rotator_core_um2": b["area_total_cell_um2"],
                "area_change_um2": f2(tb - ta), "area_change_pct": f"{100 * (tb - ta) / ta:.1f}",
                "removed_datapath_um2": a["area_datapath_um2"], "removed_multipliers_um2": a["area_multipliers_um2"],
                "removed_engine_um2": a["area_engine_um2"], "removed_total_um2": f2(removed),
                "added_rotator_um2": f2(added),
                "added_input_scaling_um2": b["area_in_xy_um2"],
                "ff_datapath_core": a["ff_count"], "ff_rotator_core": b["ff_count"],
                "ff_change": int(b["ff_count"]) - int(a["ff_count"]),
                "cells_datapath_core": a["total_cells"], "cells_rotator_core": b["total_cells"],
            })
    return out


def fold_vs_pipe(area: list[dict], inputs: Inputs) -> list[dict]:
    by = {r["config"]: r for r in area}
    period = float(inputs.common_period)
    out = []
    for family, fold, pipe in (("cordic", "fold", "pipe"), ("rotator", "rfold", "rpipe")):
        for n in sorted({int(r["precision"]) for r in area if r["arch"] == fold}):
            a, b = by.get(f"{fold}{n}"), by.get(f"{pipe}{n}")
            if not (a and b):
                continue
            _, ii_a, src = cycles(inputs, run_synth.config_row(a["config"], inputs.manifest))
            _, ii_b, _ = cycles(inputs, run_synth.config_row(b["config"], inputs.manifest))
            ta, tb = float(a["area_total_cell_um2"]), float(b["area_total_cell_um2"])
            out.append({
                "family": family, "n_iter": n, "folded": a["config"], "pipelined": b["config"],
                "area_folded_um2": a["area_total_cell_um2"], "area_pipelined_um2": b["area_total_cell_um2"],
                "area_ratio_pipelined_to_folded": f"{tb / ta:.2f}",
                "area_engine_folded_um2": a["area_engine_um2"] or a["area_rotator_um2"],
                "area_engine_pipelined_um2": b["area_engine_um2"] or b["area_rotator_um2"],
                "ff_folded": a["ff_count"], "ff_pipelined": b["ff_count"],
                "ii_folded": ii_a, "ii_pipelined": ii_b, "cycles_source": src,
                "common_period_ns": inputs.common_period,
                "time_per_transform_folded_ns": f3(ii_a * period), "time_per_transform_pipelined_ns": f3(ii_b * period),
                "area_time_folded_um2_ns": f"{ta * ii_a * period:.0f}",
                "area_time_pipelined_um2_ns": f"{tb * ii_b * period:.0f}",
            })
    return out


# ---------------------------------------------------------------------------
# Q2: every configuration at its achieved clock
# ---------------------------------------------------------------------------
def pareto(points: list[tuple[float, float]]) -> list[bool]:
    """True for points no other point beats in both coordinates (smaller is better)."""
    out = []
    for i, (x, y) in enumerate(points):
        out.append(not any((x2 <= x and y2 <= y and (x2 < x or y2 < y))
                           for j, (x2, y2) in enumerate(points) if j != i))
    return out


def variation(area: list[dict], perf: list[dict]) -> tuple[list[dict], dict[str, float]]:
    """How far synthesis alone moves area and achieved period.

    Each set holds runs that the architecture says should be equal: the
    identical datapath RTL across the configurations that have it, the folded
    cores over N (one stage reused, N only changes the angle table and the
    counter), and the achieved period of the configurations whose clock the
    identical multiplier stage limits.  The spread of a set is its largest
    relative difference, (max - min) / min.  The thresholds are the largest
    spread of each quantity; differences below them are ties, not findings.
    """
    rows = []

    def add(quantity: str, name: str, why: str, members: list[tuple[str, float]]) -> None:
        if len(members) < 2:
            return
        values = [v for _, v in members]
        lo, hi = min(values), max(values)
        fmt = f2 if quantity == "area_um2" else f3
        rows.append({"quantity": quantity, "set": name, "why_equal": why, "members": len(members),
                     "min": fmt(lo), "min_config": next(c for c, v in members if v == lo),
                     "max": fmt(hi), "max_config": next(c for c, v in members if v == hi),
                     "spread_pct": f"{100 * (hi - lo) / lo:.1f}"})
    dp = [r for r in area if r["family"] != "rotator"]
    add("area_um2", "datapath u_dp at the common clock", "identical RTL in every configuration with the datapath",
        [(r["config"], float(r["area_datapath_um2"])) for r in dp])
    for arch in ("fold", "rfold"):
        add("area_um2", f"{arch} N = {', '.join(sorted((r['precision'] for r in area if r['arch'] == arch), key=int))}, whole core "
            "at the common clock", "one stage reused: N changes only the angle table and the counter",
            [(r["config"], float(r["area_total_cell_um2"])) for r in area if r["arch"] == arch])
    mult = [r for r in perf if r["family"] in ("lut", "cordic") and str(r["unroll"]) in ("", "1")
            and "mult" in r["limiting_stage_at_first_fail"].split("=")]
    add("period_ns", "achieved period of the UNROLL = 1 configurations with the datapath whose first failing "
        "path ends in the multiplier stage", "the identical multiplier stage of u_dp limits each of them",
        [(r["config"], float(r["achieved_period_ns"])) for r in mult])
    thresholds = {}
    for quantity in ("area_um2", "period_ns"):
        spreads = [float(r["spread_pct"]) for r in rows if r["quantity"] == quantity]
        thresholds[quantity] = max(spreads) if spreads else 0.0
    for r in rows:
        r["threshold_pct"] = f"{thresholds[r['quantity']]:.1f}"
        r["sets_threshold"] = "yes" if float(r["spread_pct"]) == thresholds[r["quantity"]] else ""
    # Area x time: the relative variations of area and period add (first order).
    thresholds["area_time"] = thresholds["area_um2"] + thresholds["period_ns"]
    return rows, thresholds


def within(value: float, best: float, pct: float) -> bool:
    """Whether ``value`` exceeds ``best`` by less than ``pct`` percent."""
    return value <= best * (1 + pct / 100) + 1e-12


def mark_ties(perf: list[dict], thresholds: dict[str, float]) -> None:
    """Pareto front members that synthesis variation does not separate from
    another configuration, and the rows within variation of the best time,
    area and area x time."""
    pt, pa, pat = thresholds["period_ns"], thresholds["area_um2"], thresholds["area_time"]
    best_t = min(float(r["time_per_transform_ns"]) for r in perf)
    best_a = min(float(r["area_um2"]) for r in perf)
    best_at = min(float(r["area_time_um2_ns"]) for r in perf)
    for r in perf:
        t, a = float(r["time_per_transform_ns"]), float(r["area_um2"])
        r["within_variation_of_fastest"] = "yes" if within(t, best_t, pt) else ""
        r["within_variation_of_smallest"] = "yes" if within(a, best_a, pa) else ""
        r["within_variation_of_smallest_area_time"] = "yes" if within(float(r["area_time_um2_ns"]), best_at, pat) else ""
        near = [o["config"] for o in perf if o is not r and r["pareto"]
                and within(float(o["time_per_transform_ns"]), t, pt) and within(float(o["area_um2"]), a, pa)]
        r["pareto_not_separated_from"] = " ".join(near)


def performance(inputs: Inputs) -> list[dict]:
    out = []
    for cfg in inputs.manifest["configs"]:
        a = inputs.achieved.get(cfg["name"])
        r = inputs.at_achieved(cfg["name"])
        if not (a and r):
            continue
        lat, ii, src = cycles(inputs, cfg)
        p = float(a["achieved_period_ns"])
        area = float(a["area_at_achieved_um2"])
        out.append({
            "config": cfg["name"], "arch": cfg["arch"], "family": r["family"], "precision": precision(cfg),
            "unroll": cfg.get("unroll", 1) if cfg["arch"] != "lut" else "", "role": cfg["role"],
            "latency_cycles": lat, "ii_cycles": ii, "cycles_source": src,
            "achieved_period_ns": a["achieved_period_ns"], "achieved_freq_mhz": a["achieved_freq_mhz"],
            "first_fail_below_ns": a["first_fail_below_ns"], "bracket_pct": a["bracket_pct"],
            "area_um2": a["area_at_achieved_um2"], "ff_count": r["ff_count"], "total_cells": r["total_cells"],
            "time_per_transform_ns": f3(ii * p), "latency_ns": f3(lat * p),
            "throughput_mtps": f"{1000 / (ii * p):.1f}",
            "area_time_um2_ns": f"{area * ii * p:.0f}",
            "limiting_class": a["limiting_class"], "campaign": a["campaign"], "stage": a["stage"],
            "limiting_stage_at_first_fail": a["limiting_stage_at_first_fail"],
            "limiting_class_at_first_fail": a["limiting_class_at_first_fail"],
            "failing_stages_at_first_fail": a["failing_stages_at_first_fail"],
        })
    front = pareto([(float(r["time_per_transform_ns"]), float(r["area_um2"])) for r in out])
    for r, on in zip(out, front):
        r["pareto"] = "yes" if on else ""
    return out


# ---------------------------------------------------------------------------
# Q3: what limits each clock
# ---------------------------------------------------------------------------
def critical_paths(inputs: Inputs) -> list[dict]:
    """The worst paths at the achieved and the common clock, and, for the
    achieved clock, what fails one ladder step below it (achieved_clock*.csv):
    at the achieved period DC leaves many paths at zero slack, so the worst
    path reported there is one of them, picked at 1 ps resolution."""
    out = []
    names = [c["name"] for c in inputs.manifest["configs"]] + list(run_synth.HOLD_VARIANTS)
    for name in names:
        for clock, r in (("achieved", inputs.at_achieved(name)), ("common", inputs.common(name))):
            if r is None:
                continue
            a = inputs.achieved.get(name, {}) if clock == "achieved" else {}
            out.append({
                "config": name, "arch": r["arch"], "unroll": r["unroll"], "clock": clock,
                "period_constraint_ns": r["period_constraint_ns"], "met": r["met"],
                "worst_slack_ns": r["worst_slack_ns"], "limiting_class": r["limiting_class"],
                "crit_start": r["crit_start"], "crit_end": r["crit_end"], "crit_block": r["crit_block"],
                "crit_arrival_ns": r["crit_path_arrival_ns"],
                "reg2reg_slack_ns": r["reg2reg_worst_slack_ns"], "reg2reg_arrival_ns": r["reg2reg_arrival_ns"],
                "reg2reg_start": r["reg2reg_start"], "reg2reg_end": r["reg2reg_end"],
                "in2reg_slack_ns": r["in2reg_worst_slack_ns"], "in2reg_arrival_ns": r["in2reg_arrival_ns"],
                "in2reg_start": r["in2reg_start"], "in2reg_end": r["in2reg_end"],
                "reg2out_slack_ns": r["reg2out_worst_slack_ns"], "in2out_slack_ns": r["in2out_worst_slack_ns"],
                "stage": r["timing_stage"],
                "first_fail_below_ns": a.get("first_fail_below_ns", ""),
                "limiting_stage_at_first_fail": a.get("limiting_stage_at_first_fail", ""),
                "limiting_class_at_first_fail": a.get("limiting_class_at_first_fail", ""),
                "failing_stages_at_first_fail": a.get("failing_stages_at_first_fail", ""),
                "reg2reg_slack_at_first_fail_ns": a.get("reg2reg_slack_at_first_fail_ns", ""),
                "in2reg_slack_at_first_fail_ns": a.get("in2reg_slack_at_first_fail_ns", ""),
                "worst_slack_at_first_fail_ns": a.get("slack_at_first_fail_ns", ""),
            })
    return out


def inputs_ablation(inputs: Inputs) -> list[dict]:
    out = []
    for variant in run_synth.INPUTS_VARIANTS:
        base = variant.split("-")[0]
        a, b = inputs.achieved.get(base), inputs.achieved.get(variant)
        if not (a and b and a["achieved_period_ns"] and b["achieved_period_ns"]):
            continue
        pa, pb = float(a["achieved_period_ns"]), float(b["achieved_period_ns"])
        out.append({
            "config": base,
            "achieved_period_inputs_constrained_ns": a["achieved_period_ns"],
            "limiting_class_constrained": a["limiting_class"],
            "achieved_period_inputs_false_ns": b["achieved_period_ns"],
            "limiting_class_inputs_false": b["limiting_class"],
            "period_reduction_ns": f3(pa - pb), "period_reduction_pct": f"{100 * (pa - pb) / pa:.1f}",
            "bracket_constrained_pct": a["bracket_pct"], "bracket_inputs_false_pct": b["bracket_pct"],
            "area_constrained_um2": a["area_at_achieved_um2"], "area_inputs_false_um2": b["area_at_achieved_um2"],
            "area_comparable": "no: different period and constraint set (input paths untimed in the ablation)",
            "reg2reg_arrival_inputs_false_ns": b["reg2reg_arrival_at_achieved_ns"],
            "stage": a["stage"],
        })
    return out


# ---------------------------------------------------------------------------
# Q4: unfolding
# ---------------------------------------------------------------------------
CHAIN_STAGES = ("rotation", "rot_rotation")   # parse_reports.STAGES: rotation registers


def chain_limited(a: dict) -> bool:
    """Whether the rotation chain limits a configuration's clock: at its first
    failing period the worst failing paths (ties within parse_reports.TIE_NS)
    include register-to-register paths into a rotation register."""
    stages = a.get("limiting_stage_at_first_fail", "").split("=")
    classes = a.get("limiting_class_at_first_fail", "").split("=")
    return any(s in CHAIN_STAGES for s in stages) and "reg2reg" in classes


def bracket_ns(a: dict) -> float:
    return float(a["achieved_period_ns"]) - float(a["first_fail_below_ns"])


def unroll_table(perf: list[dict], inputs: Inputs, thresholds: dict[str, float]) -> list[dict]:
    """The four CORDIC kinds at N = 14 over UNROLL, each row at its own
    achieved clock.  The period added per micro-rotation is given only
    between two rows whose clocks the rotation chain limits; where the
    limiting path changes (U = 1, set by the multiplier stage or the input
    path, against U = 2) the step is named instead."""
    by = {r["config"]: r for r in perf}
    out = []
    for kind in KINDS:
        rows = []
        for u in UNROLLS:
            name = f"{kind}{STUDY_N}" + (f"u{u}" if u > 1 else "")
            r, a = by.get(name), inputs.achieved.get(name)
            if r and a:
                rows.append((u, r, a))
        best_t = min((float(r["time_per_transform_ns"]) for _, r, _ in rows), default=None)
        best_at = min((float(r["area_time_um2_ns"]) for _, r, _ in rows), default=None)
        prev = None
        for u, r, a in rows:
            p = float(r["achieved_period_ns"])
            chain = chain_limited(a)
            marg = res = note = ""
            if prev:
                pu, pp, pa, pchain = prev
                if chain and pchain:
                    marg = f3((p - pp) / (u - pu))
                    res = f3((bracket_ns(a) + bracket_ns(pa)) / (u - pu))
                else:
                    note = (f"limiting path changes: {pa['limiting_stage_at_first_fail']} "
                            f"({pa['limiting_class_at_first_fail']}) at U = {pu} -> "
                            f"{a['limiting_stage_at_first_fail']} ({a['limiting_class_at_first_fail']})")
            out.append({
                "kind": kind, "config": r["config"], "unroll": u, "rotation_cycles": -(-STUDY_N // u),
                "latency_cycles": r["latency_cycles"], "ii_cycles": r["ii_cycles"],
                "achieved_period_ns": r["achieved_period_ns"], "bracket_pct": r["bracket_pct"],
                "area_um2": r["area_um2"], "ff_count": r["ff_count"],
                "time_per_transform_ns": r["time_per_transform_ns"], "latency_ns": r["latency_ns"],
                "area_time_um2_ns": r["area_time_um2_ns"],
                "limiting_class": r["limiting_class"],
                "limiting_stage_at_first_fail": a["limiting_stage_at_first_fail"],
                "limiting_class_at_first_fail": a["limiting_class_at_first_fail"],
                "chain_limited": "yes" if chain else "no",
                "crit_arrival_ns": a["crit_arrival_at_achieved_ns"],
                "crit_arrival_at_first_fail_ns": a["crit_arrival_at_first_fail_ns"],
                "period_per_added_microrotation_ns": marg,
                "resolution_per_microrotation_ns": res,
                "step_note": note,
                "variable_shifters": (inputs.at_achieved(r["config"]) or {}).get("dw_shifter_parts", ""),
                "area_rotation_cone_um2": (inputs.at_achieved(r["config"]) or {}).get("area_rotation_um2", ""),
                "fastest_transform": "yes" if float(r["time_per_transform_ns"]) == best_t else "",
                "smallest_area_time": "yes" if float(r["area_time_um2_ns"]) == best_at else "",
                "within_variation_of_fastest": (
                    "yes" if within(float(r["time_per_transform_ns"]), best_t, thresholds["period_ns"]) else ""),
                "within_variation_of_smallest_area_time": (
                    "yes" if within(float(r["area_time_um2_ns"]), best_at, thresholds["area_time"]) else ""),
            })
            prev = (u, p, a, chain)
    return out


def linear_fit(xs: list[float], ys: list[float]) -> tuple[float, float, float]:
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    slope = sxy / sxx
    intercept = my - slope * mx
    ss_tot = sum((y - my) ** 2 for y in ys)
    ss_res = sum((y - intercept - slope * x) ** 2 for x, y in zip(xs, ys))
    return slope, intercept, (1 - ss_res / ss_tot) if ss_tot else 1.0


def unroll_fit(unroll: list[dict], inputs: Inputs) -> list[dict]:
    """Period per micro-rotation from the rows the rotation chain limits:
    straight-line fits of the achieved period over UNROLL, (a) over every
    such row, (b) over U = 2, 4, 7, where the folded engines chain a variable
    shifter per copy, and (c) the step U = 7 -> 14, after which the folded
    engines have none.  Resolution: the brackets of the first and last row
    divided by their UNROLL distance (synthesis variation comes on top)."""
    out = []
    fits = (("chain-limited rows", None), ("U 2, 4, 7", (2, 4, 7)), ("step U 7 -> 14", (7, 14)))
    slopes: dict[tuple[str, str], float] = {}
    for kind in KINDS:
        chain = [r for r in unroll if r["kind"] == kind and r["chain_limited"] == "yes"]
        for name, us in fits:
            pts = [r for r in chain if us is None or r["unroll"] in us]
            if len(pts) < 2 or (us is not None and len(pts) != len(us)):
                continue
            xs = [r["unroll"] for r in pts]
            ys = [float(r["achieved_period_ns"]) for r in pts]
            slope, intercept, r2 = linear_fit(xs, ys)
            first, last = (inputs.achieved[pts[0]["config"]], inputs.achieved[pts[-1]["config"]])
            slopes[(kind, name)] = slope
            out.append({
                "fit": name, "kind": kind, "unroll_points": " ".join(map(str, xs)),
                "achieved_periods_ns": " ".join(r["achieved_period_ns"] for r in pts),
                "slope_ns_per_microrotation": f3(slope), "intercept_ns": f3(intercept),
                "r2": f"{r2:.4f}" if len(pts) > 2 else "",
                "resolution_ns_per_microrotation": f3((bracket_ns(first) + bracket_ns(last)) / (xs[-1] - xs[0])),
                "variable_shifters": " ".join(str(r["variable_shifters"]) for r in pts),
            })
    for row in out:
        other = {"fold": "pipe", "rfold": "rpipe"}.get(row["kind"])
        row["slope_minus_pipelined_ns"] = (f3(slopes[(row["kind"], row["fit"])] - slopes[(other, row["fit"])])
                                           if other and (other, row["fit"]) in slopes else "")
    return out


# ---------------------------------------------------------------------------
# Q5: HOLD_COEF
# ---------------------------------------------------------------------------
def hold_table(inputs: Inputs) -> list[dict]:
    """fold14 and rfold14 with HOLD_COEF = 1 and 0, both at every period that
    is the common clock or the achieved clock of one of the two, so that each
    pair is compared at equal constraints."""
    out = []
    for base in ("fold14", "rfold14"):
        names = ((base, 1), (f"{base}-hold0", 0))
        periods = {inputs.common_period: "common"}
        for name, hold in names:
            a = inputs.achieved.get(name)
            if a and a["achieved_period_ns"]:
                label = f"achieved by HOLD_COEF = {hold}"
                periods[a["achieved_period_ns"]] = (periods[a["achieved_period_ns"]] + ", " + label
                                                    if a["achieved_period_ns"] in periods else label)
        for period in sorted(periods, key=float):
            pair = {}
            for name, hold in names:
                r = next((inputs.row(name, c, period) for c in ("common", "hold", "sweep", "extension")
                          if inputs.row(name, c, period)), None)
                if r is not None:
                    pair[hold] = r
            for hold, r in sorted(pair.items(), key=lambda kv: -kv[0]):
                a = inputs.achieved.get(r["config"], {})
                ref = pair.get(0)
                out.append({
                    "config": base, "hold_coef": hold, "run": r["config"], "clock": periods[period],
                    "campaign": r["campaign"], "period_constraint_ns": period, "met": r["met"],
                    "worst_slack_ns": r["worst_slack_ns"], "reg2reg_slack_ns": r["reg2reg_worst_slack_ns"],
                    "limiting_class": r["limiting_class"],
                    "achieved_period_ns": a.get("achieved_period_ns", ""), "bracket_pct": a.get("bracket_pct", ""),
                    "area_total_cell_um2": r["area_total_cell_um2"], "area_seq_um2": r["area_seq_um2"],
                    "area_comb_excl_bufinv_um2": r["area_comb_excl_bufinv_um2"], "area_bufinv_um2": r["area_bufinv_um2"],
                    "total_cells": r["total_cells"], "ff_count": r["ff_count"],
                    "held_register_ffs": r["post_ffs"], "held_register_ffs_with_feedback": r["post_ffs_feedback"],
                    "held_register_cells": r["post_ff_cells"], "area_post_cone_um2": r["area_post_um2"],
                    "est_power_total_uw": r["est_power_total_uw"],
                    "area_change_vs_hold0_um2": (f2(float(r["area_total_cell_um2"]) - float(ref["area_total_cell_um2"]))
                                                 if ref else ""),
                    "cells_change_vs_hold0": int(r["total_cells"]) - int(ref["total_cells"]) if ref else "",
                    # A cost is only a cost at equal, met constraints: both runs of the pair meet the period.
                    "both_met": ("yes" if all(x["met"] == "yes" for x in pair.values()) else "no")
                                if len(pair) == 2 else "",
                })
    return out


def main() -> None:
    manifest = run_synth.load_manifest()
    sys.path.insert(0, str(REPO_ROOT / "model"))
    inputs = Inputs(manifest)
    area = area_common(inputs)
    perf = performance(inputs)
    var, thresholds = variation(area, perf)
    mark_ties(perf, thresholds)
    unroll = unroll_table(perf, inputs, thresholds)
    tables = {
        "area_common.csv": area,
        "rotator_vs_datapath.csv": rotator_vs_datapath(area, inputs),
        "fold_vs_pipe.csv": fold_vs_pipe(area, inputs),
        "performance.csv": perf,
        "variation.csv": var,
        "critical_paths.csv": critical_paths(inputs),
        "inputs_ablation.csv": inputs_ablation(inputs),
        "unroll.csv": unroll,
        "unroll_fit.csv": unroll_fit(unroll, inputs),
        "hold.csv": hold_table(inputs),
    }
    for name, rows in tables.items():
        if rows:
            write_csv(RESULTS_DIR / name, rows)
    write_csv(RESULTS_DIR / "analysis_sources.csv", inputs.sources)
    stale = [s["file"] for s in inputs.sources if s["describes_current_rtl"] == "no"]
    print(f"analysis tables written to {label(RESULTS_DIR / 'x').rsplit('/', 1)[0]}/"
          + (f"; describing other RTL than the current: {', '.join(stale)}" if stale else ""))


if __name__ == "__main__":
    main()
