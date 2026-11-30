"""Pre-render checks and metrics of closed-loop traces.

Checks (each returns a dict with a ``passed`` entry, ``None`` when it does not
apply to the run):

* two transactions per tick: every tick holds one forward and one inverse
  transaction, sequence ids are consecutive (forward ``2k + s0``, inverse
  ``2k + s0 + 1``), each result leaves after it was accepted, and the
  transactions of one tick do not overlap (the inverse input depends on the
  forward result);
* finite: every float column is finite;
* follows the command: the criteria block of ``params/robot.json`` (peak
  tracking error; lift completed; return completed);
* regenerates identically: a repeated run gives bit-identical float64 columns
  and the same CSV bytes.

Cycle budget.  The hardware contribution of one tick is the sum of the two
non-overlapping transform latencies, ``(fwd_out - fwd_acc) + (inv_out -
inv_acc)``.  It excludes the software controller time, the turnaround between
the forward result and the inverse request, and any transfer time to and from
the core.  Under a clock of ``f`` Hz a tick misses its budget when
``cycles / f > transform_budget_ticks * Ts``; the slowest clock that meets the
budget on every tick is ``max(cycles) / (transform_budget_ticks * Ts)``.
"""
from __future__ import annotations

import csv
import math

import numpy as np

from .params import REPO_ROOT, ClockAssumption, RobotParams
from .trace import FLOAT_COLUMNS, ROW_COLUMNS, Trace


def _deg(x: float) -> float:
    return math.degrees(float(x))


def _window(trace: Trace, window: tuple[float, float]) -> np.ndarray | None:
    """Mask of ticks inside ``[start, end)``, or None when the run ends before ``end``."""
    t = trace["time_s"]
    start, end = window
    if t[-1] + (t[1] - t[0]) < end - 1e-12:
        return None
    return (t >= start - 1e-12) & (t < end - 1e-12)


# --------------------------------------------------------------------------
# Checks
# --------------------------------------------------------------------------

def check_transactions(trace: Trace) -> dict:
    if not trace.has_transactions:
        return {"passed": None, "note": "float reference: no transactions"}
    n = len(trace)
    s0 = int(trace["fwd_seq"][0])
    k = np.arange(n)
    fwd_acc, fwd_out = trace["fwd_accept_cycle"], trace["fwd_output_cycle"]
    inv_acc, inv_out = trace["inv_accept_cycle"], trace["inv_output_cycle"]
    violations = {
        "fwd_seq_not_consecutive": int(np.sum(trace["fwd_seq"] != s0 + 2 * k)),
        "inv_seq_not_consecutive": int(np.sum(trace["inv_seq"] != s0 + 2 * k + 1)),
        "output_not_after_accept": int(np.sum(fwd_out <= fwd_acc) + np.sum(inv_out <= inv_acc)),
        "inverse_overlaps_forward": int(np.sum(inv_acc <= fwd_out)),
        "next_tick_overlaps_inverse": int(np.sum(fwd_acc[1:] <= inv_out[:-1])),
    }
    return {"passed": not any(violations.values()), "ticks": n,
            "completed_transactions": 2 * n, "first_seq": s0, "violations": violations}


def check_finite(trace: Trace) -> dict:
    bad = [c for c in FLOAT_COLUMNS if not np.all(np.isfinite(trace[c]))]
    return {"passed": not bad, "non_finite_columns": bad}


def check_follows_command(params: RobotParams, trace: Trace) -> dict:
    """Quantitative tracking criteria; windows not covered by a short run are
    reported as not evaluated and do not count."""
    c = params.criteria
    err = trace["theta_rad"] - trace["theta_ref_rad"]
    peak = float(np.max(np.abs(err)))
    result = {
        "peak_tracking_error_deg": _deg(peak),
        "peak_tracking_error_limit_deg": _deg(c.peak_tracking_error_rad),
        "peak_ok": peak <= c.peak_tracking_error_rad,
    }
    for name, window, tol in (("lift", c.lift_window_s, c.lift_tolerance_rad),
                              ("return", c.return_window_s, c.return_tolerance_rad)):
        mask = _window(trace, window)
        if mask is None:
            result[f"{name}_completed"] = None
            continue
        worst = float(np.max(np.abs(err[mask])))
        result[f"{name}_window_s"] = list(window)
        result[f"{name}_window_max_error_deg"] = _deg(worst)
        result[f"{name}_tolerance_deg"] = _deg(tol)
        result[f"{name}_completed"] = worst <= tol
    result["passed"] = all(v for k, v in result.items()
                           if k.endswith(("_ok", "_completed")) and v is not None)
    return result


def check_regeneration(first: Trace, second: Trace) -> dict:
    """Bit-identical float64 columns and identical CSV text."""
    same_arrays = (first.data.keys() == second.data.keys() and
                   all(np.array_equal(first[c], second[c]) for c in first.data))
    same_csv = first.to_csv() == second.to_csv()
    return {"passed": same_arrays and same_csv,
            "arrays_bit_identical": same_arrays, "csv_identical": same_csv}


# --------------------------------------------------------------------------
# Metrics
# --------------------------------------------------------------------------

def tracking_metrics(trace: Trace) -> dict:
    err = trace["theta_rad"] - trace["theta_ref_rad"]
    return {"tracking_rmse_deg": _deg(np.sqrt(np.mean(err ** 2))),
            "tracking_peak_deg": _deg(np.max(np.abs(err)))}


def deviation_from(trace: Trace, reference: Trace) -> dict:
    """RMS and peak deviation of the joint angle and of the plant i_q."""
    dth = trace["theta_rad"] - reference["theta_rad"]
    diq = trace["iq_true_a"] - reference["iq_true_a"]
    return {"theta_rms_deg": _deg(np.sqrt(np.mean(dth ** 2))),
            "theta_peak_deg": _deg(np.max(np.abs(dth))),
            "iq_rms_a": float(np.sqrt(np.mean(diq ** 2))),
            "iq_peak_a": float(np.max(np.abs(diq)))}


def cycles_per_tick(trace: Trace) -> np.ndarray:
    return ((trace["fwd_output_cycle"] - trace["fwd_accept_cycle"]) +
            (trace["inv_output_cycle"] - trace["inv_accept_cycle"]))


def cycle_metrics(trace: Trace) -> dict:
    cycles = cycles_per_tick(trace)
    lat_f = trace["fwd_output_cycle"] - trace["fwd_accept_cycle"]
    lat_i = trace["inv_output_cycle"] - trace["inv_accept_cycle"]
    return {"cycles_per_tick_min": int(cycles.min()), "cycles_per_tick_max": int(cycles.max()),
            "forward_latency_min": int(lat_f.min()), "forward_latency_max": int(lat_f.max()),
            "inverse_latency_min": int(lat_i.min()), "inverse_latency_max": int(lat_i.max())}


def resolve_clock(clock: ClockAssumption, config: str) -> dict:
    """Frequency of one declared clock for ``config``, or why it is not available."""
    entry = {"clock": clock.name, "kind": clock.kind}
    if clock.kind == "assumed":
        return entry | {"available": True, "frequency_hz": clock.frequency_hz}
    path = REPO_ROOT / clock.source
    if not path.is_file():
        return entry | {"available": False, "frequency_hz": None,
                        "reason": f"{clock.source} not found"}
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        if row.get(clock.config_column) == config:
            value = row.get(clock.frequency_column, "")
            try:
                freq = float(value) * clock.frequency_scale_hz
            except ValueError:
                break
            if math.isfinite(freq) and freq > 0:
                return entry | {"available": True, "frequency_hz": freq, "source": clock.source}
            break
    return entry | {"available": False, "frequency_hz": None,
                    "reason": f"no usable {clock.frequency_column!r} for {config!r} in {clock.source}"}


def budget_metrics(params: RobotParams, trace: Trace) -> dict:
    cycles = cycles_per_tick(trace)
    budget_s = params.timing.budget_s
    clocks = []
    for clock in params.clocks:
        entry = resolve_clock(clock, trace.config)
        if entry["available"]:
            f = entry["frequency_hz"]
            entry["budget_cycles"] = f * budget_s
            entry["missed_ticks"] = int(np.sum(cycles / f > budget_s))
        else:
            entry["budget_cycles"] = None
            entry["missed_ticks"] = None
        clocks.append(entry)
    return {"transform_budget_s": budget_s, "clocks": clocks,
            "slowest_clock_meeting_budget_hz": float(cycles.max()) / budget_s}


def compare_traces(rtl: Trace, model: Trace) -> dict:
    """Tick-for-tick comparison of an RTL run with the ModelPark run of the
    same configuration.  Every value column and both sequence ids must be
    bit-identical, and so must each transaction's latency.  Absolute cycle
    stamps depend on how the harness schedules dependent transactions (idle
    edges between them, an initial reset), so they are compared and reported
    but are not part of the verdict."""
    stamp_columns = ("fwd_accept_cycle", "fwd_output_cycle", "inv_accept_cycle", "inv_output_cycle")
    value_columns = [c for c in ROW_COLUMNS if c not in stamp_columns]
    if len(rtl) != len(model):
        return {"passed": False, "reason": f"{len(rtl)} vs {len(model)} ticks"}
    first_mismatch = {}
    for c in value_columns:
        diff = np.flatnonzero(rtl[c] != model[c])
        if diff.size:
            first_mismatch[c] = int(diff[0])
    latency_same = all(
        np.array_equal(rtl[f"{d}_output_cycle"] - rtl[f"{d}_accept_cycle"],
                       model[f"{d}_output_cycle"] - model[f"{d}_accept_cycle"])
        for d in ("fwd", "inv"))
    stamps_same = all(np.array_equal(rtl[c], model[c]) for c in stamp_columns)
    return {"passed": not first_mismatch and latency_same,
            "value_columns_identical": not first_mismatch,
            "first_mismatch_tick": first_mismatch,
            "latencies_identical": latency_same,
            "absolute_cycle_stamps_identical": stamps_same,
            "accept_cycle_offset_first_tick": int(rtl["fwd_accept_cycle"][0] - model["fwd_accept_cycle"][0]),
            "accept_cycle_offset_last_tick": int(rtl["fwd_accept_cycle"][-1] - model["fwd_accept_cycle"][-1])}
