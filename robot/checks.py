"""Pre-render checks and metrics of closed-loop traces.

Checks (each returns a dict with a ``passed`` entry, ``None`` when it does not
apply to the run):

* two transactions per tick: every tick holds one forward and one inverse
  transaction, sequence ids are consecutive (forward ``2k + s0``, inverse
  ``2k + s0 + 1``), each result leaves after it was accepted, and the
  transactions of one tick do not overlap (the inverse input depends on the
  forward result); the record names the source of the ids;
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
``cycles / f > transform_budget_ticks * Ts``, evaluated as ``cycles * fs >
f * transform_budget_ticks`` (``fs = 1 / Ts``) so that a clock exactly at the
limit is not misjudged by rounding; the slowest clock that meets the budget on
every tick is ``max(cycles) * fs / transform_budget_ticks``.

Achieved clock.  Read from the synthesis summary when the report runs
(``params/robot.json`` clocks); given the hashes of the simulated RTL, only
rows of a synthesis campaign of that same RTL count (:mod:`robot.synth_inputs`),
and the SHA-256 of the file read is recorded with the clock.

RTL against ModelPark.  :func:`compare_traces` requires every value column and
both sequence ids to be bit-identical and every cycle stamp to be identical
after subtracting one constant, the start offset of the first forward accept
(an initial reset or idle period in the harness).
"""
from __future__ import annotations

import csv
import math
from pathlib import Path

import numpy as np

from . import synth_inputs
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
            "completed_transactions": 2 * n, "first_seq": s0, "seq_source": trace.seq_source,
            "violations": violations}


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


def tick_span(trace: Trace) -> np.ndarray:
    """Edges from the forward input transfer to the inverse output transfer of
    each tick: both latencies plus the hand-off between the forward result and
    the dependent inverse request.  This is what one tick's transform pair
    occupies, so the budget is checked against it."""
    return trace["inv_output_cycle"] - trace["fwd_accept_cycle"]


BUDGET_BASIS = ("tick span: forward input transfer edge to inverse output transfer edge, both "
                "latencies plus the hand-off between the dependent transactions; the controller's "
                "software time and transfers to and from the core are excluded")


def cycle_metrics(trace: Trace) -> dict:
    """Latencies, their sum per tick, and the span of a tick's two transactions
    (forward input transfer to inverse output transfer, which adds the hand-off
    edges between the forward result and the inverse request)."""
    cycles = cycles_per_tick(trace)
    lat_f = trace["fwd_output_cycle"] - trace["fwd_accept_cycle"]
    lat_i = trace["inv_output_cycle"] - trace["inv_accept_cycle"]
    span = tick_span(trace)
    return {"cycles_per_tick_min": int(cycles.min()), "cycles_per_tick_max": int(cycles.max()),
            "forward_latency_min": int(lat_f.min()), "forward_latency_max": int(lat_f.max()),
            "inverse_latency_min": int(lat_i.min()), "inverse_latency_max": int(lat_i.max()),
            "tick_span_cycles_min": int(span.min()), "tick_span_cycles_max": int(span.max())}


def resolve_clock(clock: ClockAssumption, config: str, root: Path = REPO_ROOT,
                  rtl: dict[str, str] | None = None) -> dict:
    """Frequency of one declared clock for ``config``, or why it is not available.

    An achieved clock is the highest frequency among the configuration's rows of
    the synthesis summary that met timing; violating rows are never used.  With
    ``rtl`` (SHA-256 per RTL file of the simulated core) only rows whose
    synthesis campaign recorded that same RTL are used.  ``period_ns`` is the
    period constraint of the selected rows (None without that column); the
    budget arithmetic of :func:`budget_metrics` uses it instead of the
    frequency column, which is rounded to 0.1 MHz.
    """
    entry = {"clock": clock.name, "kind": clock.kind}
    if clock.kind == "assumed":
        return entry | {"available": True, "frequency_hz": clock.frequency_hz}

    def unavailable(reason: str) -> dict:
        return entry | {"available": False, "frequency_hz": None, "reason": reason}

    path = root / clock.source
    if not path.is_file():
        return unavailable(f"{clock.source} not found")
    with open(path, newline="") as f:
        reader = csv.DictReader(f)
        columns = (clock.config_column, clock.frequency_column, clock.timing_met_column)
        missing = [c for c in columns if c not in (reader.fieldnames or ())]
        if missing:
            return unavailable(f"{clock.source} has no column {', '.join(map(repr, missing))}")
        rows = [r for r in reader if r[clock.config_column] == config]
    entry["source_sha256"] = synth_inputs.sha256_file(path)
    met = [r for r in rows if r[clock.timing_met_column] == clock.timing_met_value]
    met, revision_reason = synth_inputs.usable_rows(met, rtl, root)
    if revision_reason:
        return unavailable(revision_reason)
    freqs = []
    for row in met:
        try:
            freq = float(row[clock.frequency_column]) * clock.frequency_scale_hz
        except ValueError:
            continue
        if math.isfinite(freq) and freq > 0:
            freqs.append((freq, row))
    if not freqs:
        return unavailable(f"no row for {config!r} in {clock.source} met timing "
                           f"({len(rows)} rows for the configuration)")
    best = max(f for f, _ in freqs)
    # The frequency column is rounded (0.1 MHz); the period of the same rows is
    # the constraint as synthesised, so times are computed from it when present
    # (the clock's declared period_column, else synth_inputs.PERIOD_COLUMN).
    column = clock.period_column or synth_inputs.PERIOD_COLUMN
    periods = sorted({synth_inputs.SynthNumber(r[column]) for f, r in freqs
                      if f == best and r.get(column, "") != ""})
    return entry | {"available": True, "frequency_hz": best,
                    "period_ns": periods[0] if periods else None, "source": clock.source,
                    "selection": "highest frequency among the configuration's rows that met timing",
                    "rows_for_config": len(rows), "rows_met_timing": len(met),
                    "campaigns": sorted({r.get("campaign", "") for r in met}),
                    "same_rtl_as_simulated": None if rtl is None else True}


def budget_metrics(params: RobotParams, trace: Trace, root: Path = REPO_ROOT,
                   rtl: dict[str, str] | None = None) -> dict:
    """Per declared clock: the budget in cycles, the ticks whose span
    (:func:`tick_span`) exceeds it, and the time and budget share of the
    cycles per tick (both latencies, without the hand-off); and the slowest
    clock at which the longest measured span still fits the budget."""
    cycles, span = cycles_per_tick(trace), tick_span(trace)
    fs, budget_ticks = params.timing.sample_rate_hz, params.timing.budget_ticks
    clocks = []
    for clock in params.clocks:
        entry = resolve_clock(clock, trace.config, root, rtl)
        if entry["available"] and entry.get("period_ns"):
            # The synthesised period (exact) rather than its rounded frequency.
            period_s, budget_s = entry["period_ns"] * 1e-9, budget_ticks / fs
            entry["budget_cycles"] = budget_s / period_s
            entry["missed_ticks"] = int(np.sum(span * period_s > budget_s))
            entry["transform_time_per_tick_max_s"] = float(cycles.max()) * period_s
            entry["budget_share_max_pct"] = 100.0 * float(cycles.max()) * period_s / budget_s
        elif entry["available"]:
            f = entry["frequency_hz"]
            entry["budget_cycles"] = f * budget_ticks / fs
            entry["missed_ticks"] = int(np.sum(span * fs > f * budget_ticks))
            entry["transform_time_per_tick_max_s"] = float(cycles.max()) / f
            entry["budget_share_max_pct"] = 100.0 * float(cycles.max()) * fs / (f * budget_ticks)
        else:
            entry["budget_cycles"] = None
            entry["missed_ticks"] = None
        clocks.append(entry)
    return {"transform_budget_s": params.timing.budget_s, "clocks": clocks,
            "missed_ticks_basis": BUDGET_BASIS,
            # At this clock the longest span fills the tick exactly (zero margin).
            "slowest_clock_meeting_budget_hz": float(span.max()) * fs / budget_ticks,
            "slowest_clock_basis_cycles": int(span.max())}


STAMP_COLUMNS = ("fwd_accept_cycle", "fwd_output_cycle", "inv_accept_cycle", "inv_output_cycle")


def compare_traces(rtl: Trace, model: Trace) -> dict:
    """Tick-for-tick comparison of an RTL run with the ModelPark run of the
    same configuration.

    Verdict: every value column and both sequence ids are bit-identical, and
    every cycle stamp is identical after subtracting one constant, the offset
    of the first forward accept edge (the harness may reset or idle before its
    first transaction; ModelPark starts at edge 0).  Any other difference in
    scheduling, for example an extra idle edge between two dependent
    transactions or a stall on one tick, fails the verdict.  Whether the
    per-transaction latencies agree is reported separately, so that a schedule
    difference of the harness can be told apart from a latency difference of
    the core; the first mismatching tick of each column is reported too.
    """
    value_columns = [c for c in ROW_COLUMNS if c not in STAMP_COLUMNS]
    if len(rtl) != len(model):
        return {"passed": False, "reason": f"{len(rtl)} vs {len(model)} ticks"}

    def first_mismatches(columns, offset=0) -> dict:
        found = {}
        for c in columns:
            diff = np.flatnonzero(rtl[c] - offset != model[c])
            if diff.size:
                found[c] = int(diff[0])
        return found

    value_mismatch = first_mismatches(value_columns)
    offset = int(rtl["fwd_accept_cycle"][0] - model["fwd_accept_cycle"][0])
    stamp_mismatch = first_mismatches(STAMP_COLUMNS, offset)
    latency_same = all(
        np.array_equal(rtl[f"{d}_output_cycle"] - rtl[f"{d}_accept_cycle"],
                       model[f"{d}_output_cycle"] - model[f"{d}_accept_cycle"])
        for d in ("fwd", "inv"))
    return {"passed": not value_mismatch and not stamp_mismatch,
            "value_columns_identical": not value_mismatch,
            "first_value_mismatch_tick": value_mismatch,
            "start_offset_cycles": offset,
            "stamps_identical_after_start_offset": not stamp_mismatch,
            "first_stamp_mismatch_tick": stamp_mismatch,
            "latencies_identical": latency_same,
            "absolute_stamps_identical": offset == 0 and not stamp_mismatch}
