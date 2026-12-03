"""Report step of the robot demonstration: everything in results/robot that is
computed from recorded traces, rebuilt without running the loop or a simulator.

    python -m robot.report                    rebuild results/robot from its simulation record
    python -m robot.report --no-render        tables and README only; figures and animations removed
    python -m robot.report --out build/robot  another output directory of robot.run_demo

Inputs, all read when the step runs:

* ``simulation_record.json`` (written by :mod:`robot.run_demo`): the runs, the
  trace file of each with its SHA-256, the checks that need the live run
  (bit-identical regeneration, the RTL trace against the integer-model trace,
  the scoreboard of the simulator's event log), the step-halving check, the
  simulator version and the SHA-256 of the RTL and testbench simulated;
* the ``trace_*.csv`` files it names (each must still have its recorded
  SHA-256, and must be rewritten byte for byte after loading);
* ``tuning.json`` (written by the simulation step, SHA-256 recorded);
* ``params/robot.json``, which must be the file the traces were simulated
  with (SHA-256);
* ``results/synth`` (:mod:`robot.synth_inputs`): achieved post-synthesis clock
  and cell area per core, used only from synthesis campaigns of the simulated
  RTL, and from the synthesis track's derived tables what limits each clock
  and the variation between equal runs; the achieved period and area are
  checked against those tables, and the SHA-256 of each file read is recorded.

Outputs: ``metrics.json``, ``metrics.md``, ``cores.csv`` (one row per core),
``core_pairs.csv`` (one row per pair of cores), ``README.md`` (its tables are
generated from the two CSV files), ``summary.png``, ``cores.png`` and one
``arm_<config>_<backend>.mp4`` / ``.gif`` per animated configuration.  Figures
and animations are rendered only when every check passed.  Report outputs of
an earlier invocation that this one did not write are deleted.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np
from parkfx import Config

from . import checks, compare, synth_inputs
from .params import REPO_ROOT, RobotParams, load_params
from .trace import FORMAT_DESCRIPTION, SCHEMA, Trace, load_csv

RECORD_NAME = "simulation_record.json"
TUNING_NAME = "tuning.json"
CORES_CSV = "cores.csv"
PAIRS_CSV = "core_pairs.csv"
REPORT_OUTPUT_PATTERNS = ("arm_*.mp4", "arm_*.gif", "summary.png", "cores.png")
DEFAULT_OUT = REPO_ROOT / "results" / "robot"


def display_path(path: Path) -> str:
    """Repository-relative path for the records (never an absolute site path)."""
    try:
        return str(path.resolve().relative_to(REPO_ROOT))
    except ValueError:
        return path.name


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def remove_stale(out: Path, patterns: tuple[str, ...], written: set[str]) -> list[str]:
    """Delete the files in ``out`` that match ``patterns`` but are not named in
    ``written``; return their names."""
    stale = sorted({p.name for pattern in patterns for p in out.glob(pattern)} - written)
    for name in stale:
        (out / name).unlink()
    return stale


# --------------------------------------------------------------------------
# Inputs
# --------------------------------------------------------------------------

class InputError(SystemExit):
    """The recorded inputs cannot be reported on (stale or altered)."""


def load_record(out: Path, params: RobotParams) -> dict:
    path = out / RECORD_NAME
    if not path.is_file():
        raise InputError(f"{display_path(path)} not found: run `python -m robot.run_demo` first")
    record = json.loads(path.read_text())
    params_sha = synth_inputs.sha256_file(params.source)
    if record["params_sha256"] != params_sha:
        raise InputError(f"{display_path(params.source)} changed since the traces were simulated "
                         "(SHA-256 differs from the simulation record): rerun the simulation step")
    tuning = out / TUNING_NAME
    if not tuning.is_file() or synth_inputs.sha256_file(tuning) != record["tuning_sha256"]:
        raise InputError(f"{display_path(tuning)} is missing or differs from the simulation record")
    return record


def load_trace(out: Path, entry: dict) -> tuple[Trace, dict]:
    """Load one recorded trace; check its file against the recorded SHA-256 and
    that the loaded trace writes the same bytes again."""
    path = out / entry["trace_file"]
    if not path.is_file():
        raise InputError(f"{display_path(path)} named in the simulation record is missing")
    file_sha = synth_inputs.sha256_file(path)
    if file_sha != entry["trace_sha256"]:
        raise InputError(f"{display_path(path)} differs from the file the simulation recorded")
    trace = load_csv(path, entry["run"], entry.get("seq_source"))
    rewrites = sha256_text(trace.to_csv()) == file_sha
    return trace, {"passed": rewrites, "sha256_matches_simulation_record": True,
                   "loaded_trace_rewrites_identical_bytes": rewrites}


def rtl_status(record: dict) -> dict:
    """The RTL the traces were simulated from, against the RTL as it is now."""
    current = synth_inputs.rtl_hashes()
    simulated = record.get("rtl_sha256")
    if simulated is None:
        return {"simulated": False, "note": "no RTL simulated (integer-model backend)",
                "current_sha256": current}
    differing = synth_inputs.differing_files(simulated, current)
    return {"simulated": True, "simulated_sha256": simulated,
            "testbench_sha256": record.get("testbench_sha256"),
            "current_rtl_matches_simulated": not differing, "differing_files": differing}


# --------------------------------------------------------------------------
# Per-run metrics
# --------------------------------------------------------------------------

def _scoreboard_check(entry: dict) -> dict:
    board = entry.get("scoreboard")
    if board is None:
        return {"passed": None, "note": "no simulator event log (not an RTL run)"}
    return {"passed": board["ok"]} | board


def run_metrics(params: RobotParams, trace: Trace, entry: dict, integrity: dict,
                reference: Trace | None, rtl: dict[str, str]) -> dict:
    record = {
        "run": trace.run, "config": trace.config, "backend": trace.backend,
        "trace_csv": entry["trace_csv"], "trace_sha256": entry["trace_sha256"], "ticks": len(trace),
        "measured": checks.tracking_metrics(trace) | {
            "deviation_from_float": None if reference is None else checks.deviation_from(trace, reference),
            "current_limit_active_ticks": int(trace["iq_ref_limited"].sum()),
            "voltage_limit_active_ticks": int(trace["v_limited"].sum()),
        },
        "checks": {
            "two_transactions_per_tick": checks.check_transactions(trace),
            "finite": checks.check_finite(trace),
            "follows_command": checks.check_follows_command(params, trace),
            "regenerates_identically": entry["regenerates_identically"],
            "trace_file": integrity,
            "transactions_replay_on_model": compare.replay_against_model(trace, params.drive),
            "scoreboard": _scoreboard_check(entry),
        },
    }
    if trace.has_transactions:
        record["measured"]["quantisation_clip_ticks"] = {
            "forward_input": int(trace["fwd_input_clip"].sum()),
            "inverse_input": int(trace["inv_input_clip"].sum())}
        record["measured"]["input_peak_code"] = compare.input_peak_codes(trace)
        record["cycles"] = checks.cycle_metrics(trace) | {
            "source": ("measured in RTL simulation" if trace.backend == "rtl" else
                       "synthesised by ModelPark from the design latency (not a measurement)")}
        record["budget"] = checks.budget_metrics(params, trace, rtl=rtl)
    record["checks_passed"] = all(c["passed"] is not False for c in record["checks"].values())
    return record


def _exercised(trace: Trace) -> dict:
    """Which inputs a run's transactions carried: distinct phase codes and
    their range, and the ticks with a nonzero input pair per direction."""
    theta = trace["theta_code"]
    nonzero = {d: int(np.count_nonzero((trace[f"{d}_x_code"] != 0) | (trace[f"{d}_y_code"] != 0)))
               for d in ("fwd", "inv")}
    return {"phase_codes_distinct": int(np.unique(theta).size),
            "phase_code_range": [int(theta.min()), int(theta.max())],
            "ticks_nonzero_forward_input": nonzero["fwd"],
            "ticks_nonzero_inverse_input": nonzero["inv"], "ticks": len(trace)}


def fault_metrics(params: RobotParams, trace: Trace, entry: dict, integrity: dict) -> dict:
    follows = checks.check_follows_command(params, trace)
    transactions = checks.check_transactions(trace)
    finite = checks.check_finite(trace)
    replay = compare.replay_against_model(trace, params.drive, outputs_reach_plant=False)
    board = _scoreboard_check(entry)
    lift_failed = follows["lift_completed"] is False
    return {
        "run": trace.run, "config": trace.config, "backend": trace.backend,
        "duration_s": entry["duration_s"],
        "injection": "stationary voltages returned by the inverse transform replaced by zero",
        "trace_csv": entry["trace_csv"], "trace_sha256": entry["trace_sha256"],
        "measured": {
            "max_angle_deg": math.degrees(float(trace["theta_rad"].max())),
            "lift_window_max_error_deg": follows.get("lift_window_max_error_deg"),
            "final_angle_deg": math.degrees(float(trace["theta_rad"][-1])),
            "current_limit_active_ticks": int(trace["iq_ref_limited"].sum()),
            "voltage_limit_active_ticks": int(trace["v_limited"].sum()),
            # What the run exercises of the core: the link does not move.
            **_exercised(trace),
        },
        "criterion": follows,
        "two_transactions_per_tick": transactions,
        "finite": finite,
        "trace_file": integrity,
        "transactions_replay_on_model": replay,
        "scoreboard": board,
        "lift_completed": follows["lift_completed"],
        "passed": (lift_failed and transactions["passed"] and finite["passed"] and replay["passed"]
                   and integrity["passed"] and board["passed"] is not False),
    }


# --------------------------------------------------------------------------
# Five-core comparison
# --------------------------------------------------------------------------

def _clock(budget: dict, kind: str) -> dict | None:
    return next((c for c in budget["clocks"] if c["kind"] == kind), None)


def core_rows(runs: list[dict], comparisons: dict[str, dict], pairs: list[dict],
              rtl: dict[str, str]) -> list[dict]:
    """One row per core run (``cores.csv``)."""
    rows = []
    for r in runs:
        if r["backend"] == "float":
            continue
        cfg = Config.from_name(r["config"])
        m, cyc = r["measured"], r["cycles"]
        dev = m["deviation_from_float"]
        twin = next((p["config_a"] for p in pairs if p["config_b"] == r["config"]
                     and p["closed_loop_values_identical"]), None)
        cmp = comparisons.get(r["config"])
        replay = r["checks"]["transactions_replay_on_model"]
        assumed, achieved = _clock(r["budget"], "assumed"), _clock(r["budget"], "achieved")
        area = synth_inputs.area_at_common_period(r["config"], rtl)
        row = {
            "config": r["config"], "arch": cfg.arch, "family": cfg.family, "backend": r["backend"],
            "latency_contract": cfg.latency, "ii_contract": cfg.ii,
            "forward_latency_cycles": cyc["forward_latency_max"],
            "inverse_latency_cycles": cyc["inverse_latency_max"],
            "cycles_per_tick_min": cyc["cycles_per_tick_min"],
            "cycles_per_tick_max": cyc["cycles_per_tick_max"],
            "tick_span_cycles": cyc["tick_span_cycles_max"],
            "cycle_source": "RTL simulation" if r["backend"] == "rtl" else "model (design latency)",
            "tracking_rmse_deg": m["tracking_rmse_deg"], "tracking_peak_deg": m["tracking_peak_deg"],
            "dev_float_theta_rms_deg": dev["theta_rms_deg"], "dev_float_theta_peak_deg": dev["theta_peak_deg"],
            "dev_float_iq_rms_a": dev["iq_rms_a"], "dev_float_iq_peak_a": dev["iq_peak_a"],
            "transactions": replay["transactions"], "model_replay_mismatches": replay["mismatches"],
            "rtl_trace_equals_model_trace": None if cmp is None else cmp["passed"],
            "scoreboard_ok": r["checks"]["scoreboard"]["passed"],
            "identical_values_to": twin,
            "clock_assumed_mhz": assumed["frequency_hz"] / 1e6 if assumed else None,
            "transform_ns_per_tick_assumed": (1e9 * assumed["transform_time_per_tick_max_s"]
                                              if assumed else None),
        }
        if achieved and achieved["available"]:
            row |= {"clock_achieved_mhz": achieved["frequency_hz"] / 1e6,
                    "transform_ns_per_tick_achieved": 1e9 * achieved["transform_time_per_tick_max_s"],
                    "budget_share_pct_achieved": achieved["budget_share_max_pct"],
                    "clock_achieved_note": "campaign " + ", ".join(achieved.get("campaigns", []))}
        else:
            row |= {"clock_achieved_mhz": None, "transform_ns_per_tick_achieved": None,
                    "budget_share_pct_achieved": None,
                    "clock_achieved_note": achieved["reason"] if achieved else "no achieved clock declared"}
        row |= {"area_um2": area["area_um2"], "area_period_ns": area.get("period_ns"),
                "area_note": (f"campaign {area['campaign']}" if area["available"] else area["reason"])}
        # Added after the columns above: the achieved period itself and what
        # the synthesis track measured about it (results/synth, read now).
        period = achieved.get("period_ns") if achieved and achieved["available"] else None
        limit = synth_inputs.clock_limit(r["config"], rtl)
        agree = synth_inputs.agreement(r["config"], period, area["area_um2"], rtl)
        row |= {"clock_achieved_period_ns": period,
                "clock_first_fail_below_ns": limit.get("first_fail_below_ns"),
                "clock_bracket_pct": limit.get("bracket_pct"),
                "clock_limiting_class_at_first_fail": limit.get("limiting_class_at_first_fail"),
                "clock_limiting_stage_at_first_fail": limit.get("limiting_stage_at_first_fail"),
                "reg2reg_slack_at_first_fail_ns": limit.get("reg2reg_slack_at_first_fail_ns"),
                "in2reg_slack_at_first_fail_ns": limit.get("in2reg_slack_at_first_fail_ns"),
                "clock_period_inputs_untimed_ns": limit.get("achieved_period_inputs_false_ns"),
                "clock_limit_note": (f"campaign {limit['achieved_campaign']}" if limit["available"]
                                     else limit["reason"]),
                "synthesis_tables_agree": agree["passed"]}
        # Added: the largest input word of each direction over the run.
        peaks = r["measured"]["input_peak_code"]
        row |= {"fwd_input_peak_code": peaks["fwd"], "inv_input_peak_code": peaks["inv"]}
        rows.append(row)
    return rows


# Columns of core_pairs.csv, in order; with a single core the file holds this
# header and no row.
PAIR_COLUMNS = (
    "config_a", "config_b", "family_a", "family_b", "same_family_and_precision",
    "closed_loop_values_identical", "first_tick_words_differ", "ticks_words_differ",
    "first_tick_theta_differs", "theta_rms_diff_deg", "theta_peak_diff_deg", "iq_rms_diff_a",
    "iq_peak_diff_a", "open_loop_inputs_of", "open_loop_fwd_differing_pct", "open_loop_fwd_max_lsb",
    "open_loop_inv_differing_pct", "open_loop_inv_max_lsb", "open_loop_fwd_count_by_lsb",
    "open_loop_inv_count_by_lsb",
    # Added: sequence ids and the four cycle stamps identical as well.
    "closed_loop_stamps_identical",
    # Added: transactions with a zero input, and the share of differing
    # outputs over distinct inputs instead of over transactions.
    "open_loop_fwd_zero_input_pct", "open_loop_inv_zero_input_pct",
    "open_loop_fwd_distinct_inputs", "open_loop_fwd_distinct_differing_pct",
    "open_loop_inv_distinct_inputs", "open_loop_inv_distinct_differing_pct")


def pair_rows(core_traces: dict[str, Trace], params: RobotParams) -> list[dict]:
    """One row per pair of cores (``core_pairs.csv``, columns
    :data:`PAIR_COLUMNS`): closed-loop difference and the open-loop difference
    of the two integer models on the first core's recorded inputs.  Empty for
    a single core."""
    names = list(core_traces)
    rows = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            ta, tb = core_traces[a], core_traces[b]
            closed = compare.closed_loop_difference(ta, tb)
            opened = compare.open_loop_difference(ta, b, params.drive)
            fa, fb = Config.from_name(a).family, Config.from_name(b).family
            rows.append({
                "config_a": a, "config_b": b, "family_a": fa, "family_b": fb,
                "same_family_and_precision": (fa == fb and Config.from_name(a).precision
                                              == Config.from_name(b).precision),
                "closed_loop_values_identical": closed["value_columns_identical"],
                "first_tick_words_differ": closed["first_tick_words_differ"],
                "ticks_words_differ": closed["ticks_words_differ"],
                "first_tick_theta_differs": closed["first_tick_theta_differs"],
                "theta_rms_diff_deg": closed["theta_rms_deg"], "theta_peak_diff_deg": closed["theta_peak_deg"],
                "iq_rms_diff_a": closed["iq_rms_a"], "iq_peak_diff_a": closed["iq_peak_a"],
                "open_loop_inputs_of": opened["inputs_of"],
                "open_loop_fwd_differing_pct": opened["fwd"]["differing_pct"],
                "open_loop_fwd_max_lsb": opened["fwd"]["max_lsb"],
                "open_loop_inv_differing_pct": opened["inv"]["differing_pct"],
                "open_loop_inv_max_lsb": opened["inv"]["max_lsb"],
                "open_loop_fwd_count_by_lsb": opened["fwd"]["count_by_lsb"],
                "open_loop_inv_count_by_lsb": opened["inv"]["count_by_lsb"],
                "closed_loop_stamps_identical": closed["schedule_columns_identical"],
                "open_loop_fwd_zero_input_pct": opened["fwd"]["zero_input_pct"],
                "open_loop_inv_zero_input_pct": opened["inv"]["zero_input_pct"],
                "open_loop_fwd_distinct_inputs": opened["fwd"]["distinct_inputs"],
                "open_loop_fwd_distinct_differing_pct": opened["fwd"]["distinct_differing_pct"],
                "open_loop_inv_distinct_inputs": opened["inv"]["distinct_inputs"],
                "open_loop_inv_distinct_differing_pct": opened["inv"]["distinct_differing_pct"],
            })
    return rows


# Numbers read from results/synth.  They are written back with the text
# results/synth wrote (synth_inputs.SynthNumber), never rounded; a plain float
# in one of these columns is written in its shortest exact form.
EXACT_COLUMNS = frozenset({
    "area_um2", "clock_achieved_period_ns", "clock_first_fail_below_ns", "clock_bracket_pct",
    "reg2reg_slack_at_first_fail_ns", "in2reg_slack_at_first_fail_ns", "clock_period_inputs_untimed_ns"})


def _csv_cell(value, exact: bool = False) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, synth_inputs.SynthNumber):
        return value.text
    if isinstance(value, float) and exact:
        return repr(value)
    if isinstance(value, float):
        return format(value, ".6g")
    if isinstance(value, dict):
        return " ".join(f"{k}:{v}" for k, v in value.items())
    return str(value)


def write_csv(path: Path, rows: list[dict], columns: tuple[str, ...] | None = None) -> None:
    """One line per row; ``columns`` (required when ``rows`` may be empty) fixes
    the header, and every row must have exactly those keys."""
    if columns is None:
        if not rows:
            raise ValueError(f"{path.name}: no rows and no columns given")
        columns = tuple(rows[0])
    for row in rows:
        if tuple(row) != tuple(columns):
            raise ValueError(f"{path.name}: row keys {list(row)} differ from the columns {list(columns)}")
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(columns), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: _csv_cell(v, k in EXACT_COLUMNS) for k, v in row.items()})


def read_csv_rows(path: Path) -> list[dict[str, str]]:
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


# --------------------------------------------------------------------------
# metrics.json
# --------------------------------------------------------------------------

def _policy(params: RobotParams) -> dict:
    t = params.timing
    return {
        "sample_rate_hz": t.sample_rate_hz,
        "command_delay_ticks": t.command_delay_ticks,
        "sample_and_hold": ("plant sampled at tick k; forward transform, controllers and inverse "
                            "transform run during tick k; returned stationary voltages applied "
                            f"from tick k+{t.command_delay_ticks} for one period (zero-order hold)"),
        "rk4_substeps_per_tick": t.substeps,
        "rk4_step_s": t.period_s / t.substeps,
        "transform_budget_s": t.budget_s,
        "cycles_per_tick_definition": ("forward latency + inverse latency (output transfer edge minus "
                                       "input transfer edge, summed); excludes software controller "
                                       "time, the turnaround between the two dependent transactions "
                                       "and transfer time to and from the core"),
        "budget_check_definition": ("missed ticks and the slowest clock meeting the budget use the "
                                    + checks.BUDGET_BASIS),
        "clock_assumptions": [{k: v for k, v in vars(c).items() if v is not None} for c in params.clocks],
    }


def _criteria(params: RobotParams) -> dict:
    c = params.criteria
    return {
        "peak_tracking_error_deg": math.degrees(c.peak_tracking_error_rad),
        "lift_window_s": list(c.lift_window_s), "lift_tolerance_deg": math.degrees(c.lift_tolerance_rad),
        "return_window_s": list(c.return_window_s),
        "return_tolerance_deg": math.degrees(c.return_tolerance_rad),
        "model_deviation_theta_peak_deg": math.degrees(c.model_theta_peak_rad),
        "model_deviation_iq_peak_a": c.model_iq_peak_a,
    }


def build_metrics(out: Path, params: RobotParams, argv: list[str]) -> tuple[dict, dict, dict]:
    """Every number of the report, from the recorded inputs.  Returns the
    metrics, the loaded traces by run name and the tuning record."""
    record = load_record(out, params)
    tuning = json.loads((out / TUNING_NAME).read_text())
    rtl_info = rtl_status(record)
    rtl = record.get("rtl_sha256") or rtl_info["current_sha256"]

    traces, integrity = {}, {}
    for entry in record["runs"] + record["fault_runs"]:
        traces[entry["run"]], integrity[entry["run"]] = load_trace(out, entry)
    reference_entry = next(e for e in record["runs"] if e["backend"] == "float")
    reference = traces[reference_entry["run"]]

    runs = [run_metrics(params, traces[e["run"]], e, integrity[e["run"]],
                        None if e is reference_entry else reference, rtl) for e in record["runs"]]
    faults = [fault_metrics(params, traces[e["run"]], e, integrity[e["run"]]) for e in record["fault_runs"]]
    core_traces = {e["config"]: traces[e["run"]] for e in record["runs"] if e["backend"] != "float"}
    comparisons = {c["config"]: c for c in record["rtl_vs_model"]}
    pairs = pair_rows(core_traces, params)
    cores = core_rows(runs, comparisons, pairs, rtl)
    agreement = {c["config"]: synth_inputs.agreement(c["config"], c["clock_achieved_period_ns"],
                                                     c["area_um2"], rtl) for c in cores}

    fault_default = next((f for f in faults if f["config"] == params.fault_config), faults[0] if faults else None)
    all_passed = (all(r["checks_passed"] for r in runs) and all(f["passed"] for f in faults)
                  and record["convergence"]["passed"] and all(c["passed"] for c in record["rtl_vs_model"])
                  and all(a["passed"] is not False for a in agreement.values()))
    metrics = {
        "provenance": {
            "command": record["command"],
            "report_command": " ".join(["python -m robot.report", *argv]),
            "simulation_record": display_path(out / RECORD_NAME),
            "simulation_record_sha256": synth_inputs.sha256_file(out / RECORD_NAME),
            "params_file": record["params_file"], "params_sha256": record["params_sha256"],
            "versions": record["versions"],
            # What the simulation step simulated (simulation_record.json), under the
            # keys other reports look for (experiments/workload.py ROBOT_RTL_KEYS).
            "rtl_sha256": record.get("rtl_sha256"),
            "testbench_sha256": record.get("testbench_sha256"),
        },
        "policy": _policy(params),
        "criteria": _criteria(params),
        "runs": runs,
        "fault_injection": fault_default,
        "fault_injection_runs": faults,
        "convergence": record["convergence"],
        "rtl_vs_model": record["rtl_vs_model"],
        "rtl": rtl_info,
        "synthesis_inputs": {
            "files_sha256": synth_inputs.file_record(),
            "revision": synth_inputs.revision_status(rtl),
            "rule": ("achieved clocks and areas are read from results/synth when the report runs; a "
                     "row counts only when its campaign synthesised the RTL the traces were simulated "
                     "from (rtl_sources.csv) and was a run of the default build (hold_coef 1, "
                     "constrain_inputs 1); the derived tables (achieved_clock*.csv, critical_paths.csv, "
                     "inputs_ablation.csv, variation.csv, area_common.csv) only when every campaign "
                     "synthesised that RTL"),
            "derived_tables_not_used_because": synth_inputs.derived_tables_usable(rtl),
            "variation_thresholds_pct": synth_inputs.variation_thresholds(rtl),
            "timing_stage": next((s for c in cores
                                  if (s := synth_inputs.clock_limit(c["config"], rtl).get("stage"))), None),
            "agreement_with_synthesis_tables": agreement,
        },
        "cores": cores,
        "core_pairs": pairs,
        "all_checks_passed": all_passed,
    }
    return metrics, traces, tuning


# --------------------------------------------------------------------------
# Markdown: metrics.md (every number copied from metrics.json)
# --------------------------------------------------------------------------

def _fmt(value, digits: int = 4) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, bool):
        return "pass" if value else "FAIL"
    if isinstance(value, int):
        return str(value)
    return f"{value:.{digits}g}"


def _check_cell(check: dict) -> str:
    return "n/a" if check["passed"] is None else _fmt(check["passed"])


def metrics_markdown(metrics: dict, tuning: dict) -> str:
    runs = metrics["runs"]
    out = ["# Robot demonstration metrics", "",
           f"Simulated by `{metrics['provenance']['command']}` and reported by "
           f"`{metrics['provenance']['report_command']}` from "
           f"`{metrics['provenance']['params_file']}`. Every number below is copied from "
           "`metrics.json` in this directory. \"Measured\" means measured on the simulated "
           "closed loop; cycle counts are labelled with their source. `README.md` explains the "
           "terms and the findings.", "",
           "## Tracking and deviation from the float reference (measured)", "",
           "| Run | Backend | Tracking RMSE (deg) | Tracking peak (deg) | Angle dev. RMS (deg) "
           "| Angle dev. peak (deg) | i_q dev. RMS (A) | i_q dev. peak (A) |",
           "|---|---|---|---|---|---|---|---|"]
    for r in runs:
        m, d = r["measured"], r["measured"]["deviation_from_float"] or {}
        out.append(f"| {r['run']} | {r['backend']} | {_fmt(m['tracking_rmse_deg'])} "
                   f"| {_fmt(m['tracking_peak_deg'])} | {_fmt(d.get('theta_rms_deg'))} "
                   f"| {_fmt(d.get('theta_peak_deg'))} | {_fmt(d.get('iq_rms_a'))} "
                   f"| {_fmt(d.get('iq_peak_a'))} |")
    crit = metrics["criteria"]
    out += ["", "Deviation limits (targets, not measurements): angle peak "
            f"{_fmt(crit['model_deviation_theta_peak_deg'])} deg, i_q peak "
            f"{_fmt(crit['model_deviation_iq_peak_a'])} A.", "",
            "## Pre-render checks", "",
            "| Run | Two transactions per tick | Finite | Follows command | Lift window max err. (deg) "
            "| Return window max err. (deg) | Regenerates bit-identically | Trace file intact "
            "| Transactions replay on the model | Scoreboard |",
            "|---|---|---|---|---|---|---|---|---|---|"]
    for r in runs:
        c = r["checks"]
        f = c["follows_command"]
        out.append(f"| {r['run']} | {_check_cell(c['two_transactions_per_tick'])} "
                   f"| {_check_cell(c['finite'])} | {_check_cell(f)} "
                   f"| {_fmt(f.get('lift_window_max_error_deg'))} "
                   f"| {_fmt(f.get('return_window_max_error_deg'))} "
                   f"| {_check_cell(c['regenerates_identically'])} | {_check_cell(c['trace_file'])} "
                   f"| {_check_cell(c['transactions_replay_on_model'])} | {_check_cell(c['scoreboard'])} |")
    for source in dict.fromkeys(r["checks"]["two_transactions_per_tick"]["seq_source"]
                                for r in runs if r["checks"]["two_transactions_per_tick"]["passed"] is not None):
        out += ["", f"Transaction ids: {source}."]
    out += ["", f"Criteria (targets): peak tracking error <= {_fmt(crit['peak_tracking_error_deg'])} deg; "
            f"lift completed = within {_fmt(crit['lift_tolerance_deg'])} deg of the lift angle for all "
            f"t in [{crit['lift_window_s'][0]}, {crit['lift_window_s'][1]}) s; return completed = within "
            f"{_fmt(crit['return_tolerance_deg'])} deg of 0 for all t in "
            f"[{crit['return_window_s'][0]}, {crit['return_window_s'][1]}) s. Trace file intact = the "
            "file has the SHA-256 the simulation recorded and the loaded trace writes the same bytes "
            "again. Transactions replay on the model = every recorded transaction, evaluated again "
            "with the integer model of its configuration, returns the recorded output words. "
            "Scoreboard = the simulator's complete event log replayed by the regression's scoreboard "
            "(RTL runs only).", "",
            "## RTL cycles and the one-tick transform budget", "",
            f"Budget per tick: {_fmt(metrics['policy']['transform_budget_s'])} s. Cycles per tick = "
            "forward latency + inverse latency; software controller time, the turnaround between the "
            "two dependent transactions and transfer time are excluded. Missed ticks and the slowest "
            "clock meeting the budget use the tick span instead (forward input transfer to inverse "
            "output transfer, which includes the turnaround); at that slowest clock the longest span "
            "fills the tick exactly. The achieved post-synthesis "
            "clock of a configuration is the highest frequency among its rows of the synthesis summary "
            "that met timing, counted only for synthesis campaigns of the simulated RTL; budget cycles "
            "and times use the period constraint of that row (the frequency column is rounded to "
            "0.1 MHz).", "",
            "| Run | Cycles per tick | Cycle source | Clock | Clock kind | Clock (MHz) "
            "| Budget (cycles) | Missed ticks | Slowest clock meeting budget (kHz) | Period (ns) "
            "| Tick span (cycles) |",
            "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in runs:
        if "cycles" not in r:
            continue
        cyc = r["cycles"]
        span = (str(cyc["cycles_per_tick_max"]) if cyc["cycles_per_tick_min"] == cyc["cycles_per_tick_max"]
                else f"{cyc['cycles_per_tick_min']}-{cyc['cycles_per_tick_max']}")
        source = "RTL simulation" if r["backend"] == "rtl" else "model (design latency)"
        for clk in r["budget"]["clocks"]:
            freq = (_fmt(clk["frequency_hz"] / 1e6) if clk["available"]
                    else f"not available ({clk['reason']})")
            period = (f"{clk['period_ns']:.3f}" if clk.get("period_ns") else
                      _fmt(1e9 / clk["frequency_hz"]) if clk["available"] else "n/a")
            out.append(f"| {r['run']} | {span} | {source} | {clk['clock']} | {clk['kind']} | {freq} "
                       f"| {_fmt(clk['budget_cycles'], 6)} | {_fmt(clk['missed_ticks'])} "
                       f"| {_fmt(r['budget']['slowest_clock_meeting_budget_hz'] / 1e3)} | {period} "
                       f"| {r['budget']['slowest_clock_basis_cycles']} |")
    clip = [(r["run"], r["measured"]["quantisation_clip_ticks"]) for r in runs
            if "quantisation_clip_ticks" in r["measured"]]
    out += ["", "Quantisation clipping (ticks with a saturated input code): "
            + "; ".join(f"{name} forward {c['forward_input']}, inverse {c['inverse_input']}" for name, c in clip)
            + "."]
    files = metrics["synthesis_inputs"]["files_sha256"]
    out += ["", "Synthesis files read (SHA-256): "
            + "; ".join(f"`{name}` {sha[:16] if sha else 'absent'}" for name, sha in files.items()) + "."]
    agreement = metrics["synthesis_inputs"]["agreement_with_synthesis_tables"]
    out += ["", "### Same numbers as the synthesis track's tables", "",
            "The achieved period found above and the cell area at the common clock, against the "
            "achieved period of `results/synth/achieved_clock*.csv` and the area of "
            "`results/synth/area_common.csv` for the same configuration.", "",
            "| Config | Achieved period, robot (ns) | Achieved period, synthesis tables (ns) "
            "| Area, robot (µm²) | Area, synthesis tables (µm²) | Agree |",
            "|---|---|---|---|---|---|"]
    for config, a in agreement.items():
        cmp = a.get("compared", {})
        per, area = cmp.get("achieved_period_ns", {}), cmp.get("area_common_um2", {})
        verdict = "n/a (" + a["reason"] + ")" if a["passed"] is None else _fmt(a["passed"])
        def num(value, decimals: int) -> str:
            return "n/a" if value is None else f"{value:.{decimals}f}"
        out.append(f"| {config} | {num(per.get('robot'), 3)} | {num(per.get('synthesis'), 3)} "
                   f"| {num(area.get('robot'), 2)} | {num(area.get('synthesis'), 2)} | {verdict} |")

    out += ["", "## Differences between cores (measured on the recorded traces)", "",
            "Closed loop: the two runs compared tick by tick. Open loop: the integer model of the second "
            "core evaluated on the inputs the first core's run recorded, against that run's outputs "
            "(LSB of the Q2.14 output word); differing shares per transaction of the run and, in the "
            "second table, per distinct input (phase code and input pair).", "",
            "| Core A | Core B | Values identical | Cycle stamps identical | First tick words differ "
            "| Angle diff. RMS (deg) | Angle diff. peak (deg) | i_q diff. peak (A) "
            "| Open loop fwd differing (%) | fwd max (LSB) | inv differing (%) | inv max (LSB) |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for p in metrics["core_pairs"]:
        out.append(f"| {p['config_a']} | {p['config_b']} | {'yes' if p['closed_loop_values_identical'] else 'no'} "
                   f"| {'yes' if p['closed_loop_stamps_identical'] else 'no'} "
                   f"| {_fmt(p['first_tick_words_differ'])} | {_fmt(p['theta_rms_diff_deg'])} "
                   f"| {_fmt(p['theta_peak_diff_deg'])} | {_fmt(p['iq_peak_diff_a'])} "
                   f"| {_fmt(p['open_loop_fwd_differing_pct'])} | {p['open_loop_fwd_max_lsb']} "
                   f"| {_fmt(p['open_loop_inv_differing_pct'])} | {p['open_loop_inv_max_lsb']} |")
    out += ["", "| Core A | Core B | fwd transactions with zero input (%) | fwd distinct inputs "
            "| fwd distinct inputs differing (%) | inv transactions with zero input (%) "
            "| inv distinct inputs | inv distinct inputs differing (%) |", "|---|---|---|---|---|---|---|---|"]
    for p in metrics["core_pairs"]:
        out.append(f"| {p['config_a']} | {p['config_b']} | {_fmt(p['open_loop_fwd_zero_input_pct'])} "
                   f"| {p['open_loop_fwd_distinct_inputs']} | {_fmt(p['open_loop_fwd_distinct_differing_pct'])} "
                   f"| {_fmt(p['open_loop_inv_zero_input_pct'])} | {p['open_loop_inv_distinct_inputs']} "
                   f"| {_fmt(p['open_loop_inv_distinct_differing_pct'])} |")

    out += ["", "## Fault injection (returned stationary voltages forced to zero)", "",
            "| Run | Duration (s) | Max angle (deg) | Lift window max err. (deg) | Lift completed "
            "| Two transactions per tick | Transactions replay on the model | Expected outcome met "
            "| Phase codes used | Ticks with nonzero forward input | Ticks with nonzero inverse input |",
            "|---|---|---|---|---|---|---|---|---|---|---|"]
    for fault in metrics["fault_injection_runs"]:
        fm = fault["measured"]
        low, high = fm["phase_code_range"]
        codes = f"{fm['phase_codes_distinct']} ({low}" + ("" if low == high else f" to {high}") + ")"
        out.append(f"| {fault['run']} | {fault['duration_s']} | {_fmt(fm['max_angle_deg'])} "
                   f"| {_fmt(fm['lift_window_max_error_deg'])} | {'yes' if fault['lift_completed'] else 'no'} "
                   f"| {_check_cell(fault['two_transactions_per_tick'])} "
                   f"| {_check_cell(fault['transactions_replay_on_model'])} | {_fmt(fault['passed'])} "
                   f"| {codes} | {fm['ticks_nonzero_forward_input']} of {fm['ticks']} "
                   f"| {fm['ticks_nonzero_inverse_input']} of {fm['ticks']} |")

    conv = metrics["convergence"]
    out += ["", "## RK4 step-halving (float loop, measured)", "",
            f"Sub-steps used: {conv['substeps_used']} per tick (h = {_fmt(conv['rk4_step_s'])} s); "
            f"criterion: angle difference to 2x sub-steps <= {_fmt(conv['criterion_theta_peak_diff_deg'])} deg "
            f"-> {_fmt(conv['passed'])}.", "",
            "| Sub-steps N | h (s) | vs N | Angle peak diff. (deg) | Speed peak diff. (rad/s) "
            "| i_q peak diff. (A) |", "|---|---|---|---|---|---|"]
    for row in conv["step_halving"]:
        out.append(f"| {row['substeps']} | {_fmt(row['rk4_step_s'])} | {row['compared_with_substeps']} "
                   f"| {_fmt(row['theta_peak_diff_deg'], 3)} | {_fmt(row['omega_peak_diff_rad_s'], 3)} "
                   f"| {_fmt(row['iq_peak_diff_a'], 3)} |")

    limits, nominal = tuning["limiter_exercise"], tuning["float_run"]
    current_ticks = sum(r["measured"]["current_limit_active_ticks"] for r in runs)
    voltage_ticks = sum(r["measured"]["voltage_limit_active_ticks"] for r in runs)
    out += ["", "## Current limit, voltage-vector limit and anti-windup (float model, measured)", "",
            f"Across the {len(runs)} demo runs above, the current-reference limit was active on "
            f"{current_ticks} ticks and the voltage-vector limit on {voltage_ticks} ticks; the float run "
            f"peaks at {_fmt(nominal['peak_iq_a'])} A against the {_fmt(nominal['current_limit_a'])} A "
            f"limit and at {_fmt(nominal['peak_voltage_v'])} V against the "
            f"{_fmt(nominal['voltage_limit_v'])} V vector limit. The limiter exercise (`tuning.json`, "
            "scenarios in `params/robot.json`) drives both limits with the frozen gains:", "",
            "| Scenario | Current-limit ticks | Peak i_q* (A) | Voltage-limit ticks "
            "| Peak voltage-command norm (V) | Vector limit (V) | Peak tracking error (deg) "
            "| Max angle (deg) | Final angle (deg) |",
            "|---|---|---|---|---|---|---|---|---|"]
    step, low = limits["step"], limits["reduced_bus"]
    for label, row in ((f"{_fmt(step['amplitude_deg'])} deg step, {_fmt(step['duration_s'])} s", step),
                       (f"{_fmt(low['dc_bus_v'])} V bus, with anti-windup, {_fmt(low['duration_s'])} s",
                        low["with_anti_windup"]),
                       (f"{_fmt(low['dc_bus_v'])} V bus, anti-windup disabled, {_fmt(low['duration_s'])} s",
                        low["without_anti_windup"])):
        out.append(f"| {label} | {row['current_limit_active_ticks']} | {_fmt(row['peak_iq_ref_a'])} "
                   f"| {row['voltage_limit_active_ticks']} | {_fmt(row['peak_voltage_command_v'])} "
                   f"| {_fmt(row['voltage_limit_v'])} | {_fmt(row['peak_tracking_error_deg'])} "
                   f"| {_fmt(row['max_angle_deg'])} | {_fmt(row['final_angle_deg'])} |")

    if metrics.get("rtl_vs_model"):
        out += ["", "## RTL trace against ModelPark trace (tick for tick)", "",
                "Verdict: all value columns and both sequence ids bit-identical, and all four cycle-stamp "
                "columns identical after subtracting one constant start offset. Compared in the "
                "simulation step, on the full-precision traces held in memory.", "",
                "| Config | Values and ids identical | Start offset (cycles) | Stamps identical after offset "
                "| Latencies identical | Verdict |", "|---|---|---|---|---|---|"]
        for cmp in metrics["rtl_vs_model"]:
            if "reason" in cmp:
                out.append(f"| {cmp['config']} | n/a | n/a | n/a | n/a | FAIL ({cmp['reason']}) |")
                continue
            out.append(f"| {cmp['config']} | {_fmt(cmp['value_columns_identical'])} "
                       f"| {cmp['start_offset_cycles']} "
                       f"| {_fmt(cmp['stamps_identical_after_start_offset'])} "
                       f"| {_fmt(cmp['latencies_identical'])} | {_fmt(cmp['passed'])} |")

    out += ["", "## Trace columns", "", "| Column | Unit | Format | Meaning |", "|---|---|---|---|"]
    out += [f"| `{name}` | {unit} | {FORMAT_DESCRIPTION[kind]} | {desc} |"
            for name, kind, unit, desc in SCHEMA]
    out += ["", f"All checks passed: **{'yes' if metrics['all_checks_passed'] else 'NO'}**", ""]
    return "\n".join(out)


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------

def report(out: Path, render: bool, argv: list[str], log=print) -> tuple[int, set[str]]:
    """Build every report output in ``out`` from its simulation record.  ``argv``
    is the report command's arguments as recorded (no site paths).  Returns
    the exit status and the names of the figures and animations written."""
    from . import readme   # imported here: robot.readme imports this module
    params = load_params()
    metrics, traces, tuning = build_metrics(out, params, argv)
    record = json.loads((out / RECORD_NAME).read_text())
    written: set[str] = set()

    if render and metrics["all_checks_passed"]:
        from .render import GIF_LIMIT_BYTES, render_animation, render_cores, render_summary
        log("rendering figures and animations")
        reference = next(traces[r["run"]] for r in metrics["runs"] if r["backend"] == "float")
        cores = [traces[r["run"]] for r in metrics["runs"] if r["backend"] != "float"]
        render_summary(out / "summary.png", reference, cores, params)
        float_run = next(r for r in metrics["runs"] if r["backend"] == "float")["measured"]
        assumed = next((c for c in params.clocks if c.kind == "assumed"), None)
        budget_note = ("Budget: one control tick = "
                       f"{1e6 * params.timing.budget_s:g} µs"
                       + (f" = {assumed.frequency_hz * params.timing.budget_s:,.0f} cycles at the assumed "
                          f"{assumed.frequency_hz / 1e6:g} MHz clock" if assumed else "") + ".")
        render_cores(out / "cores.png", metrics["cores"], metrics["core_pairs"], float_run, budget_note,
                     metrics["synthesis_inputs"]["variation_thresholds_pct"])
        written |= {"summary.png", "cores.png"}
        simulator = record["versions"].get("simulator")
        animations = []
        for config in record["animate"]:
            run = next(r for r in metrics["runs"] if r["config"] == config and r["backend"] != "float")
            stem = f"arm_{config}_{run['backend']}"
            stats = render_animation(out / f"{stem}.mp4", out / f"{stem}.gif", traces[run["run"]],
                                     reference, params, simulator)
            animations.append(stats | {"mp4": display_path(out / f"{stem}.mp4"),
                                       "gif": display_path(out / f"{stem}.gif"),
                                       "summary_png": display_path(out / "summary.png"),
                                       "cores_png": display_path(out / "cores.png")})
            written |= {f"{stem}.mp4", f"{stem}.gif"}
        metrics["animations"] = animations
        if animations:
            metrics["animation"] = animations[0]
        metrics["media_checks"] = {
            "gif_limit_bytes": GIF_LIMIT_BYTES,
            "passed": all(a["gif_within_limit"] for a in animations)}
        metrics["all_checks_passed"] = metrics["all_checks_passed"] and metrics["media_checks"]["passed"]
    elif render:
        log("checks failed: nothing rendered")

    (out / "metrics.json").write_text(json.dumps(metrics, indent=2) + "\n")
    write_csv(out / CORES_CSV, metrics["cores"])
    write_csv(out / PAIRS_CSV, metrics["core_pairs"], PAIR_COLUMNS)
    (out / "metrics.md").write_text(metrics_markdown(metrics, tuning))
    (out / "README.md").write_text(readme.readme(out, metrics))
    for name in remove_stale(out, REPORT_OUTPUT_PATTERNS, written):
        log(f"removed {name} (not written by this report)")
    log(f"all checks passed: {metrics['all_checks_passed']}; report in {display_path(out)}")
    return (0 if metrics["all_checks_passed"] else 1), written


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(prog="python -m robot.report", description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT,
                        help="directory holding simulation_record.json and the traces "
                             "(default: results/robot); report outputs go there too")
    parser.add_argument("--render", action=argparse.BooleanOptionalAction, default=True,
                        help="render the figures and the animations (default: on)")
    args = parser.parse_args(argv)
    recorded = [] if args.out.resolve() == DEFAULT_OUT.resolve() else ["--out", display_path(args.out)]
    if not args.render:
        recorded.append("--no-render")
    return report(args.out, args.render, recorded, log=lambda msg: print(msg, flush=True))[0]


if __name__ == "__main__":
    sys.exit(main())
