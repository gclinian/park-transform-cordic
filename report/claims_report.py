"""Claims of the final report, the README and docs/related_work.md.

They register into the one registry of ``report.claims`` (imported from
there) and follow its rules: every number is computed from a file when the
claim is evaluated and carries its source; a claim with a ``statement`` has an
assertion that stops the build when the statement no longer holds. Numeric
literals here are acceptance criteria or constants of the brief and the
design contract, never results.
"""
from __future__ import annotations

import re

from analysis.thresholds import is_tie, rel_diff_pct
from report.claims import _fit  # noqa: F401  (shared straight-line fit)
from report.claims import (DEFAULTS_ORDER, DERIVED, DESIGN, DESIGNS, ESTIMATED, MEASURED, MIXED, PAIRS_FILE,
                           PAIRS_SCHEDULE, PROVENANCE, RERUN, WORKLOAD, _pair, _u1, area, claim, cnt, md_table, names,
                           ns, num, pct, ratio_val, rerun_counts, thr_period, times)
from report.provenance import Val, tag

# files read here
SUMMARY_VCS = "results/tests/summary_vcs.json"
SUMMARY_XRUN = "results/tests/summary_xrun.json"
SUMMARY_VCS_CSV = "results/tests/summary_vcs.csv"
CHECKS_VCS = "results/tests/checks_vcs.csv"
VERSIONS_VCS = "results/tests/versions_vcs.json"
VERSIONS_XRUN = "results/tests/versions_xrun.json"
PYTEST_VCS = "results/tests/pytest_vcs.log"
PYTEST_XRUN = "results/tests/pytest_xrun.log"
ACC_RECORD = "results/accuracy/run_record.json"
ACC_SUMMARY = "results/accuracy/accuracy_summary.csv"
PREDICTION = "results/accuracy/prediction_check.csv"
ROT_VS_CORDIC = "results/accuracy/rotator_vs_cordic.csv"
DECOMP = "results/accuracy/error_decomposition.csv"
CYCLE = "results/cycle/cycle.csv"
GAPS = "results/cycle/gaps.csv"
WAVEFORM = "results/cycle/waveform.csv"
GLS_FUNC = "results/gls/functional.csv"
GLS_TIMING = "results/gls/timing_summary.csv"
GLS_HOLD = "results/gls/hold.csv"
GLS_HOLD_PRED = "results/gls/hold_prediction.csv"
GLS_HOLD_RATE = "results/gls/hold_rate.csv"
PNR_CLOCK = "results/pnr/achieved_clock.csv"
PNR_SENS = "results/pnr/sensitivity.csv"
PNR_GLS = "results/pnr/gls.csv"
PNR_SUMMARY = "results/pnr/pnr_summary.csv"
PNR_CAMPAIGN = "results/pnr/raw/{}/campaign.json"
ROBOT_CORES = "results/robot/cores.csv"
ROBOT_METRICS = "results/robot/metrics.json"
ROBOT_SIM = "results/robot/simulation_record.json"
ROBOT_PARAMS = "params/robot.json"
XINIT = "results/synth/xinit_check.csv"
CAMPAIGNS = "results/synth/campaigns.csv"
SYN_FLOW = "results/synth/flow_record.txt"
PNR_FLOW = "results/pnr/flow_record.txt"
REG_BITS = "docs/figures/register_bits.csv"
WORDLENGTH_FILE = "results/accuracy/word_length_sweep.csv"
AREA_CONSTRAINTS = "docs/figures/area_constraints.csv"


def _first(rows, **match):
    return next(r for r in rows if all(r.get(k) == v for k, v in match.items()))


def _datapath_u1(ctx):
    return [r for r in ctx.manifest() if r["has_multipliers"] == "yes" and _u1(r)]


def _rotators_u1(ctx):
    return [r for r in ctx.manifest() if r["has_multipliers"] == "no" and r["unroll"] == "1"]


def _unrolled(ctx):
    return [r for r in ctx.manifest() if r["arch"] != "lut" and r["unroll"] != "1"]


def _mult_share(ctx, c):
    return 100 * ctx.v(c, "syn_common_area_multipliers_um2") / ctx.v(c, "syn_common_area_um2")


# ============================================================================
# The answer, first half page
# ============================================================================

@claim("ans.fold_price", "ans", DERIVED, "derived_syn",
       [DESIGNS + ": time_per_transform_ns, syn_common_area_um2, cyc_ii_cycles of lut256, fold14, pipe14"],
       "the folded CORDIC's area saving costs throughput: at its own achieved clock its time per transform is more "
       "than ten times that of the table and the pipelined CORDIC")
def _fold_price(ctx):
    t = {c: ctx.v(c, "time_per_transform_ns") for c in ("lut256", "fold14", "pipe14")}
    holds = t["fold14"] > 10 * t["lut256"] and t["fold14"] > 10 * t["pipe14"]
    text = (f"The folded CORDIC buys its small area with throughput: at each core's own achieved post-synthesis clock "
            f"fold14 delivers one transform every {ns(t['fold14'])} (II {ctx.s('fold14', 'cyc_ii_cycles')}), "
            f"against {ns(t['pipe14'])} for pipe14 and {ns(t['lut256'])} for lut256 (II "
            f"{ctx.s('lut256', 'cyc_ii_cycles')}).")
    return holds, text, {**t, "ii_fold14": ctx.v("fold14", "cyc_ii_cycles")}


@claim("ans.cost_conditions", "ans", DERIVED, "syn",
       [DESIGNS + ": arch, unroll, acc_peak_err_pu, acc_target_pu, syn_common_area_um2, syn_common_met",
        AREA_CONSTRAINTS + ": closest_area_difference_pct, identical_rtl_area_spread_pct, closest_pair_resolved",
        "results/synth/variation.csv"],
       "the area order of the brief's architectures depends on the conditions: under the most relaxed clock the "
       "table and the folded CORDIC tie, and at half the accuracy target the folded CORDIC is the smallest of the "
       "three beyond the area variation")
def _cost_conditions(ctx):
    target = ctx.v(ctx.manifest()[0]["config"], "acc_target_pu")
    half = target / 2
    rows = [r for r in ctx.manifest() if _u1(r) and r["syn_common_met"] == "yes"]

    def qual(arch):
        q = [r["config"] for r in rows if r["arch"] == arch and float(r["acc_peak_err_pu"]) <= float(half)]
        return sorted(q, key=lambda c: float(ctx.row(c)["syn_common_area_um2"]))
    ql, qf, qp = qual("lut"), qual("fold"), qual("pipe")
    a = {c: ctx.v(c, "syn_common_area_um2") for c in ql + qf + qp}
    f_max = max((a[c] for c in qf), key=float)
    lead = _lead_by_period(ctx)
    p_hi, d_hi, s_hi, res_hi = lead[-1]
    holds = (bool(ql and qf and qp) and "lut256" not in ql and not res_hi
             and a[ql[0]] > f_max and not is_tie(a[ql[0]], f_max, ctx.th.area_pct)
             and a[qp[0]] > f_max and not is_tie(a[qp[0]], f_max, ctx.th.area_pct))
    text = (f"This order holds for the brief's target and the {ns(ctx.v('lut256', 'syn_common_period_ns'))} "
            f"constraint, not in general. Under a relaxed {ns(p_hi)} constraint fold14 and lut256 tie "
            f"({pct(d_hi, 2)} apart against a {pct(s_hi, 2)} spread of identical RTL; rw.rom). At half the target, "
            f"{num(half, 'g', 'p.u.')}, lut256 no longer qualifies: the cheapest qualifying table, {ql[0]} "
            f"({area(a[ql[0]])}), and the cheapest qualifying pipelined CORDIC, {qp[0]} ({area(a[qp[0]])}), are "
            f"{pct(rel_diff_pct(f_max, a[ql[0]]))} and {pct(rel_diff_pct(f_max, a[qp[0]]))} above the largest "
            f"qualifying folded CORDIC ({area(f_max)}), so the folded CORDIC becomes the smallest of the three.")
    return holds, text, {"half": half, "p_hi": p_hi, "d_hi": d_hi, "s_hi": s_hi, "lut_half": ql[0],
                         "lut_half_area": a[ql[0]], "pipe_half": qp[0], "pipe_half_area": a[qp[0]],
                         "fold_half_max": f_max,
                         "lut_over_fold_pct": rel_diff_pct(f_max, a[ql[0]])}


@claim("ans.throughput", "ans", MEASURED, "robot",
       [DESIGNS + ": cyc_ii_cycles, throughput_mtps, syn_ach_period_ns",
        PAIRS_FILE + ": closed_loop_values_identical, closed_loop_stamps_identical"],
       "in the feedback loop the folded and the pipelined core leave identical traces; in a stream the pipelined "
       "core sustains more than ten times the folded core's rate at a tied clock")
def _ans_throughput(ctx):
    p = _pair(ctx, "fold14", "pipe14")
    tf, tp = ctx.v("fold14", "throughput_mtps"), ctx.v("pipe14", "throughput_mtps")
    holds = (p["closed_loop_values_identical"] == "yes" and p["closed_loop_stamps_identical"] == "yes"
             and tp / tf > 10
             and is_tie(ctx.v("fold14", "syn_ach_period_ns"), ctx.v("pipe14", "syn_ach_period_ns"), ctx.th.period_pct))
    text = (f"In the closed robot loop, where each control tick runs a forward transform, the controller and an "
            f"inverse transform that needs the controller's result, fold14 (II {ctx.s('fold14', 'cyc_ii_cycles')}) "
            f"and pipe14 (II {ctx.s('pipe14', 'cyc_ii_cycles')}) leave identical traces, value for value and cycle "
            f"for cycle; for a stream of independent vectors pipe14 sustains {times(tp / tf, 1)} times fold14's rate "
            f"at achieved clocks that tie.")
    return holds, text, {"ratio": tp / tf, "ii_fold14": ctx.v("fold14", "cyc_ii_cycles"),
                         "ii_pipe14": ctx.v("pipe14", "cyc_ii_cycles")}


@claim("ans.conditions", "ans", MIXED, "syn",
       [DESIGNS + ": syn_common_period_ns, syn_common_met, unroll", "results/synth/variation.csv",
        RERUN + ": same", WORKLOAD + ": clock_kind, clock_mhz, tick_idle_pct", ROBOT_PARAMS + ": timing.sample_rate_hz"],
       "every UNROLL = 1 configuration meets the one common clock constraint, repeated synthesis runs are "
       "identical, and at the robot's tick every configuration leaves the core idle almost all the time")
def _conditions(ctx):
    u1 = [r for r in ctx.manifest() if _u1(r)]
    met = [r for r in u1 if r["syn_common_met"] == "yes"]
    assumed = [r for r in ctx.csv(WORKLOAD) if r["clock_kind"] == "assumed" and r["tick_idle_pct"]]
    idle_row = min(assumed, key=lambda r: float(r["tick_idle_pct"]))
    idle = ctx.cv(WORKLOAD, idle_row, "tick_idle_pct")
    mhz = ctx.cv(WORKLOAD, idle_row, "clock_mhz")
    rate = ctx.jv(ROBOT_PARAMS, "timing.sample_rate_hz") / 1000
    same, runs = rerun_counts(ctx)
    achieved = [float(r["tick_idle_pct"]) for r in ctx.csv(WORKLOAD) if r["clock_kind"] == "achieved"
                and r["tick_idle_pct"]]
    holds = (len(met) == len(u1) and idle > 99 and same == runs and len({r["clock_mhz"] for r in assumed}) == 1
             and achieved and min(achieved) >= float(idle))
    text = (f"Area is cell area in the SAED 32 nm educational library after synthesis at one common clock "
            f"constraint of {ns(ctx.v('lut256', 'syn_common_period_ns'))}, which all {len(u1)} configurations without "
            f"unrolling meet (slow corner, wire-load model, ideal clock); a clock is the shortest passing point of a "
            f"ladder of trial periods; a difference within {pct(ctx.area_thr, 2)} in area or "
            f"{pct(ctx.period_thr, 2)} in period is a tie: these are the largest spreads synthesis showed between "
            f"configurations expected to cost the same (results/synth/variation.csv), not run-to-run noise, for "
            f"{cnt(same)} of {cnt(runs)} repeated runs were identical (lim.ties); power and energy are tool "
            f"estimates; the robot loop is one trajectory at a {num(rate, 'g', 'kHz')} control tick, at which every "
            f"configuration leaves the core idle for at least {pct(idle)} of the tick at an assumed "
            f"{num(mhz, 'g', 'MHz')} clock (a larger share at its achieved clock).")
    return holds, text, {"period": ctx.v("lut256", "syn_common_period_ns"), "area_thr": ctx.area_thr,
                         "period_thr": ctx.period_thr, "rate_khz": rate, "idle": idle, "idle_mhz": mhz,
                         "tick_us": 1000 / rate, "reruns_same": same, "reruns": runs}


# ============================================================================
# Architectures
# ============================================================================

@claim("arch.registers", "arch", DESIGN, "figures",
       [REG_BITS + ": config, alignment_b, valid_b, total_b"],
       "pipelining replicates the alignment registers of the brief's CORDIC, while the rotators carry none")
def _registers(ctx):
    rb = {r["config"]: r for r in ctx.csv(REG_BITS)}

    def b(c, col):
        return ctx.cs(REG_BITS, rb[c], col, "bits")
    holds = (int(rb["pipe14"]["alignment_b"]) > 4 * int(rb["fold14"]["alignment_b"])
             and int(rb["rfold14"]["alignment_b"]) == 0 and int(rb["rpipe14"]["alignment_b"]) == 0)
    text = (f"Declared register bits (design counts before synthesis): pipe14 declares {b('pipe14', 'total_b')}, of "
            f"which {b('pipe14', 'alignment_b')} are copies of the quadrant, mode, x and y carried beside the "
            f"rotation, against {b('fold14', 'total_b')} for fold14 ({b('fold14', 'alignment_b')} of alignment) and "
            f"{b('lut256', 'total_b')} for lut256; the rotators carry no alignment register at all "
            f"(rfold14 {b('rfold14', 'total_b')}, rpipe14 {b('rpipe14', 'total_b')}), because the vector they rotate "
            f"is their data.")
    return holds, text, {**{f"{c}_{col}": ctx.cv(REG_BITS, rb[c], col) for c in DEFAULTS_ORDER for col in ("total_b", "alignment_b")}}


@claim("arch.motivation", "arch", MEASURED, "syn",
       [DESIGNS + ": syn_ach_limiting_stage, has_multipliers, unroll, syn_common_area_multipliers_um2, "
        "syn_common_area_um2"],
       "the multiplier stage of the shared datapath fails first in every datapath core with one micro-rotation per "
       "clock; the four multipliers are most of the area of lut256 and fold14 but not of pipe14")
def _motivation(ctx):
    dp = _datapath_u1(ctx)
    mult = [r for r in dp if "mult" in r["syn_ach_limiting_stage"].split("=")]
    alone = [r for r in dp if r["syn_ach_limiting_stage"] == "mult"]
    sh = {c: _mult_share(ctx, c) for c in ("lut256", "fold14", "pipe14")}
    holds = len(mult) == len(dp) and sh["lut256"] > 50 and sh["fold14"] > 50 and sh["pipe14"] < 50
    text = (f"In the cores with the shared datapath and one micro-rotation per clock, "
            f"the path that gives way first one ladder step below the achieved clock ends in the multiplier stage in "
            f"{len(mult)} of {len(dp)} (alone in {len(alone)}, tied with another stage in the rest), and "
            f"at the common clock the four 16 x 18 multipliers take {pct(sh['lut256'])} of lut256's area and "
            f"{pct(sh['fold14'])} of fold14's, but only {pct(sh['pipe14'])} of pipe14's, whose pipelined engine is "
            f"the larger part.")
    return holds, text, {"n_mult": Val(len(mult), {(DESIGNS, "syn_ach_limiting_stage")}),
                         "n_dp": Val(len(dp), {(DESIGNS, "has_multipliers"), (DESIGNS, "unroll")}),
                         **{f"share_{c}": sh[c] for c in sh},
                         **{f"mult_{c}": ctx.v(c, "syn_common_area_multipliers_um2") for c in sh}}


@claim("arch.hold_motivation", "arch", MEASURED, "gls",
       [GLS_HOLD_PRED + ": revision, key, every_edge_measured, measured_with_hold, predicted_with_hold"],
       "loading the register after the folded rotation on every edge makes the multipliers' coefficient inputs "
       "switch many times per transform; with the hold they switch as rarely as in the pipelined core")
def _hold_motivation(ctx):
    r = _first(ctx.csv(GLS_HOLD_PRED), revision="this", key="coef_toggles")
    e, h, p = (ctx.cv(GLS_HOLD_PRED, r, c, r["key"]) for c in ("every_edge_measured", "measured_with_hold",
                                                                 "predicted_with_hold"))
    holds = e > 5 * h and h == p
    text = (f"What motivated the coefficient hold: loaded on every edge (fold14 built with HOLD_COEF = 0), the "
            f"register after the folded rotation hands every intermediate rotation state to the four multipliers, "
            f"whose coefficient inputs then toggle {times(e)} times per transform in a gate-level simulation; with "
            f"the hold they toggle {times(h)} times, as many as in pipe14, whose coefficients change once per "
            f"transform.")
    return holds, text, {"every_edge": e, "with_hold": h}


# ============================================================================
# Verification
# ============================================================================

def _rows_by_role(ctx, rel, role):
    return [r for r in ctx.csv(rel) if r["role"] == role]


@claim("ver.regression", "ver", MEASURED, "rtl_regression",
       [SUMMARY_VCS + ": totals, regression_ok, pytest_outcomes", SUMMARY_XRUN + ": totals, regression_ok",
        SUMMARY_VCS_CSV + ": role", CHECKS_VCS + ": check gate_level"],
       "the regression found no mismatch, loss, duplicate or stale result on either simulator")
def _regression(ctx):
    v, x = ctx.json(SUMMARY_VCS), ctx.json(SUMMARY_XRUN)
    bad = ("mismatches", "losses", "duplicates", "stale", "latency_errors", "testbench_errors", "protocol_errors")
    holds = (all(v["totals"][k] == 0 and x["totals"][k] == 0 for k in bad) and v["regression_ok"] is True
             and x["regression_ok"] is True and v["pytest_outcomes"]["failed"] == 0
             and x["pytest_outcomes"]["failed"] == 0)
    rows = ctx.csv(SUMMARY_VCS_CSV)
    corners = [r for r in rows if r["role"] == "corner"]
    gl = [r["config"] for r in ctx.csv(CHECKS_VCS) if r["check"] == "gate_level" and r["outcome"] == "passed"]
    text = (f"The regression (`make test`) ran {cnt(ctx.jv(SUMMARY_VCS, 'totals.transactions'))} transactions on "
            f"{ctx.js(SUMMARY_VCS, 'simulator')} over {len(rows)} configurations (the {len(rows) - len(corners)} of the "
            f"manifest and {len(corners)} parameter corners) with {ctx.js(SUMMARY_VCS, 'totals.mismatches')} "
            f"mismatches against the integer model and no loss, duplicate or stale result "
            f"({cnt(ctx.jv(SUMMARY_VCS, 'pytest_outcomes.passed'))} tests passed, "
            f"{cnt(ctx.jv(SUMMARY_VCS, 'pytest_outcomes.skipped'))} skipped); the cross-simulator subset ran "
            f"{cnt(ctx.jv(SUMMARY_XRUN, 'totals.transactions'))} transactions on Xcelium "
            f"{ctx.js(SUMMARY_XRUN, 'simulator').replace('xrun ', '')}, "
            f"equally clean. Its gate-level part ran the synthesised netlists of {names(gl)} through the same "
            f"stimuli.")
    return holds, text, {"vcs_tx": ctx.jv(SUMMARY_VCS, "totals.transactions"),
                         "xrun_tx": ctx.jv(SUMMARY_XRUN, "totals.transactions"),
                         "mismatches": ctx.jv(SUMMARY_VCS, "totals.mismatches"),
                         "n_configs": Val(len(rows), {(SUMMARY_VCS_CSV, "config")})}


@claim("ver.experiments", "ver", MEASURED, "rtl_accuracy",
       [ACC_RECORD + ": scoreboard (transactions, mismatches, latency_errors)",
        CYCLE + ": oracle_*, check_cross_sim", GAPS + ": oracle_*, check_cross_sim"],
       "every RTL output of the accuracy and cycle experiments matched the integer model, and the event logs of "
       "the two simulators agree wherever both ran")
def _experiments(ctx):
    sb = ctx.json(ACC_RECORD)["scoreboard"]
    acc_n = Val(sum(r["transactions"] for r in sb), {(ACC_RECORD, "scoreboard.transactions")})
    acc_bad = sum(r["mismatches"] + r["latency_errors"] for r in sb)
    cyc = ctx.csv(CYCLE) + ctx.csv(GAPS)
    cyc_n = Val(sum(int(r["oracle_transactions"]) for r in cyc), {(CYCLE, "oracle_transactions"),
                                                                   (GAPS, "oracle_transactions")})
    cyc_bad = sum(int(r[k]) for r in cyc for k in ("oracle_mismatches", "oracle_losses", "oracle_duplicates",
                                                   "oracle_stale"))
    xs = {r["check_cross_sim"] for r in cyc}
    holds = acc_bad == 0 and cyc_bad == 0 and xs <= {"pass", "n/a"} and "pass" in xs
    text = (f"The accuracy experiment compared {cnt(acc_n)} RTL transactions in {len(sb)} simulator runs bit for bit "
            f"with the integer model, and the cycle experiments {cnt(cyc_n)} transactions in {len(cyc)} runs: no "
            f"mismatch, loss, duplicate or stale result, no latency error. Where Xcelium ran the same stimulus as VCS, "
            f"its event log is byte-identical.")
    return holds, text, {"acc_tx": acc_n, "cyc_tx": cyc_n}


@claim("ver.gate", "ver", MEASURED, "gls_sim",
       [GLS_FUNC + ": config, transactions, mismatches, x_outputs, ok", GLS_TIMING + ": common_period_pass",
        PNR_GLS + ": config, period_constraint_ns, mismatches, timing_check_violations, ok"],
       "every gate-level and post-route simulation computes the integer model's results without unknown outputs or "
       "timing-check violations")
def _gate(ctx):
    f, t, p = ctx.csv(GLS_FUNC), ctx.csv(GLS_TIMING), ctx.csv(PNR_GLS)
    nl = sorted({r["config"] for r in f})
    n = Val(sum(int(r["transactions"]) for r in f), {(GLS_FUNC, "transactions")})
    layouts = {(r["config"], r["period_constraint_ns"]) for r in p}
    holds = (all(r["ok"] == "yes" and int(r["mismatches"]) == 0 and int(r["x_outputs"]) == 0 for r in f)
             and all(r["common_period_pass"] == "yes" for r in t)
             and all(r["ok"] == "yes" and int(r["mismatches"]) == 0 and int(r["timing_check_violations"] or 0) == 0
                     for r in p))
    per = ctx.cv(GLS_TIMING, t[0], "common_period_ps") / 1000
    text = (f"Gate level: {len(f)} functional runs of {len(nl)} synthesised netlists (the five designs and the two "
            f"HOLD_COEF = 0 ablations), {cnt(n)} transactions started from unknown register values, gave no mismatch "
            f"and no unknown output, and with SDF delays all {len(t)} netlists pass at the common clock of "
            f"{ns(per)}. After layout, {len(p)} SDF-annotated simulations of the {len(layouts)} routed layouts, with "
            f"slow- and fast-corner delays, gave no mismatch and no timing-check violation.")
    return holds, text, {"gls_tx": n, "pnr_sims": Val(len(p), {(PNR_GLS, "config")}),
                         "layouts": Val(len(layouts), {(PNR_GLS, "config"), (PNR_GLS, "period_constraint_ns")})}


@claim("ver.robot", "ver", MEASURED, "robot",
       [ROBOT_CORES + ": transactions, model_replay_mismatches, rtl_trace_equals_model_trace, scoreboard_ok"],
       "the RTL in the robot loop computes what the integer model computes")
def _ver_robot(ctx):
    c = ctx.csv(ROBOT_CORES)
    n = Val(sum(int(r["transactions"]) for r in c), {(ROBOT_CORES, "transactions")})
    holds = all(int(r["model_replay_mismatches"]) == 0 and r["rtl_trace_equals_model_trace"] == "yes"
                and r["scoreboard_ok"] == "yes" for r in c)
    text = (f"In the robot loop the {cnt(n)} transactions of the {len(c)} cores replay on the integer model without a "
            f"mismatch, and each RTL run equals the run with the integer model in its place, value for value.")
    return holds, text, {"tx": n}


# ============================================================================
# Accuracy
# ============================================================================

@claim("acc.bounds", "acc", MEASURED, "acc_bounds",
       [PREDICTION + ": axis_peak_within_lb_ub, combined_peak_at_most_ub, verdict_agrees, combined_peak_over_ub"],
       "every measured peak lies inside its predicted window and below the predicted upper bound, so every predicted "
       "pass or fail agrees with the measurement")
def _bounds(ctx):
    rows = ctx.csv(PREDICTION)
    ok = [r for r in rows if r["axis_peak_within_lb_ub"] == "yes" and r["combined_peak_at_most_ub"] == "yes"]
    agree = [r for r in rows if r["verdict_agrees"] == "yes"]
    tight = [ctx.cv(PREDICTION, r, "combined_peak_over_ub") * 100 for r in rows]
    holds = len(ok) == len(rows) == len(agree)
    text = (f"Predicted against measured: an upper bound UB on the peak error of any input of norm <= 1 and a lower "
            f"bound LB on the peak of the unit-axis sweep, derived from the design constants before the RTL ran, "
            f"enclose the measured axis-sweep peak in {len(ok)} of {len(rows)} configurations; the peak over all "
            f"tested vectors reaches {pct(min(tight, key=float))} to {pct(max(tight, key=float))} of UB, and the "
            f"predicted pass or fail agrees with the measured one in {len(agree)} of {len(rows)}.")
    return holds, text, {}


@claim("acc.lut_edge", "acc", MEASURED, "acc_bounds",
       [PREDICTION + ": lb_edge_predicted, axis_peak_at_lb_edge, axis_position_in_window"],
       "the LUT derivation's expectation that the axis-sweep peak sits at the lower edge of its window does not hold "
       "for every table depth")
def _lut_edge(ctx):
    rows = sorted((r for r in ctx.csv(PREDICTION) if r["lb_edge_predicted"] == "yes"),
                  key=lambda r: int(re.sub(r"\D", "", r["config"])))
    at = [r["config"] for r in rows if r["axis_peak_at_lb_edge"] == "yes"]
    off = [r for r in rows if r["axis_peak_at_lb_edge"] != "yes"]
    holds = bool(off)
    text = (f"One prediction failed: the derivation for the table expects the axis-sweep peak at the lower edge LB "
            f"of its window. It sits there for {names(at)} only; "
            + names(f"{r['config']} ({num(ctx.cv(PREDICTION, r, 'axis_position_in_window'), '.3f')})" for r in off)
            + " lie well inside the window (0 at LB, 1 at UB), because away from the axes the output rounding, up to "
            "half an output LSB, adds to the same phase lag.")
    return holds, text, {}


@claim("acc.dominant", "acc", DERIVED, "acc_decomp",
       [DECOMP + ": config, dominant_term"],
       "phase truncation dominates every table configuration; the residual angle dominates the CORDIC and rotator "
       "configurations up to N = 14 and no longer dominates at N = 16")
def _dominant(ctx):
    d = {r["config"]: r["dominant_term"] for r in ctx.csv(DECOMP)}
    lut = [c for c in d if c.startswith("lut")]
    upto14 = [c for c in d if not c.startswith("lut") and int(re.sub(r"\D", "", c)) <= 14]
    n16 = [c for c in d if not c.startswith("lut") and int(re.sub(r"\D", "", c)) == 16]
    holds = (all(d[c] == "phase" for c in lut + upto14) and n16 and all(d[c] != "phase" for c in n16))
    text = ("Which error source dominates, from the split of every axis-sweep error into a phase term, a word term "
            "and the output rounding: phase truncation to the table grid in every table configuration; the residual "
            "angle of the micro-rotations in every CORDIC and rotator configuration up to N = 14; at N = 16 the "
            "residual angle and the single output rounding are comparable, so further micro-rotations buy little.")
    return holds, text, {}


@claim("acc.rotator", "acc", MEASURED, "rtl_accuracy",
       [ROT_VS_CORDIC + ": n_iter, more_accurate, difference_half_output_lsb, difference_axis_half_output_lsb, "
        "difference_disk_half_output_lsb, difference_aimed_half_output_lsb, lower_on_*, stimulus_identical"],
       "on identical stimulus the rotator is more accurate than the multiplier CORDIC at N = 12, 14 and 16 and tied "
       "with it at N = 8 and 10")
def _acc_rotator(ctx):
    rows = {int(r["n_iter"]): r for r in ctx.csv(ROT_VS_CORDIC)}
    better = [n for n, r in rows.items() if r["more_accurate"] == "rotator"]
    tie = [n for n, r in rows.items() if r["more_accurate"].startswith("tie")]
    sets = ("lower_on_axis_sweep", "lower_on_unit_disk", "lower_on_aimed", "lower_on_combined")
    holds = (set(better) == {12, 14, 16} and set(tie) == {8, 10}
             and all(rows[n][k] == "rotator" for n in better for k in sets)
             and all(rows[n]["stimulus_identical"] == "yes" for n in rows))
    comb = [ctx.cv(ROT_VS_CORDIC, rows[n], "difference_half_output_lsb") for n in better]
    per_set = [(ctx.cv(ROT_VS_CORDIC, rows[n], c), n) for n in better for c in
               ("difference_axis_half_output_lsb", "difference_disk_half_output_lsb", "difference_aimed_half_output_lsb")]
    big, big_n = max(per_set, key=lambda t: float(t[0]))
    text = (f"Rotator against multiplier CORDIC on identical stimulus: at N = {names(str(n) for n in sorted(better))} "
            f"the rotator has the lower peak on every stimulus set; its combined peak is "
            f"{num(min(comb, key=float), '.3f')} to {num(max(comb, key=float), '.3f')} half output LSB lower, and "
            f"on a single set the difference reaches {num(big, '.3f')} (N = {big_n}). At "
            f"N = {names(str(n) for n in sorted(tie))} the order changes from set to set, a tie. Both turn by the "
            f"same residual angle; the CORDIC adds the rounding of its coefficients to 16 fractional bits.")
    return holds, text, {"comb_min": min(comb, key=float), "comb_max": max(comb, key=float), "set_max": big}


@claim("acc.clipping", "acc", MEASURED, "rtl_accuracy",
       [ACC_SUMMARY + ": stimulus_set, components, clipped_components"],
       "no output of the norm <= 1 sets clipped, so saturation hides no coefficient error in the accuracy table")
def _clipping(ctx):
    rows = [r for r in ctx.csv(ACC_SUMMARY) if r["stimulus_set"] in ("axis_sweep", "unit_disk", "aimed", "aimed_cross")]
    comp = Val(sum(int(r["components"]) for r in rows), {(ACC_SUMMARY, "components")})
    clip = Val(sum(int(r["clipped_components"]) for r in rows), {(ACC_SUMMARY, "clipped_components")})
    holds = clip == 0
    text = (f"Saturation hides nothing in these peaks: {cnt(clip)} of the {cnt(comp)} output components of the norm "
            f"<= 1 sets clipped; clipping is reported apart, for a directed set of norm > 1.")
    return holds, text, {}


# ============================================================================
# Cycle behaviour
# ============================================================================

@claim("cyc.contract", "cyc", MEASURED, "rtl_cycles",
       [CYCLE + ": sim, check_latency_vs_design, check_ii_vs_design, check_burst_vs_design, measured_*"],
       "latency, II and burst duration measured in RTL simulation equal the designed values in every configuration")
def _cyc_contract(ctx):
    rows = [r for r in ctx.csv(CYCLE) if r["sim"] == "vcs"]
    ok = [r for r in rows if r["check_latency_vs_design"] == r["check_ii_vs_design"] == r["check_burst_vs_design"]
          == "pass"]
    holds = len(ok) == len(rows)
    five = {r["config"]: r for r in rows}

    def li(c):
        r = five[c]
        return f"{c} {ctx.cs(CYCLE, r, 'measured_latency_min')}/{ctx.cs(CYCLE, r, 'measured_ii_steady_min')}"
    text = (f"Measured in RTL simulation with a request offered on every cycle, latency and II equal the designed "
            f"values in {len(ok)} of {len(rows)} configurations; for the five designs latency/II in cycles are "
            f"{names(li(c) for c in DEFAULTS_ORDER)}. A burst of "
            f"{cnt(ctx.cv(CYCLE, five['lut256'], 'burst_requests'))} requests takes (requests - 1) x II + latency in "
            f"every configuration, so after start-up a result leaves the core every II cycles.")
    return holds, text, {"n_ok": Val(len(ok), {(CYCLE, "check_latency_vs_design")}), "n_all": Val(len(rows), {(CYCLE, "config")}),
                         **{f"lat_{c}": ctx.cv(CYCLE, five[c], "measured_latency_min") for c in DEFAULTS_ORDER},
                         **{f"ii_{c}": ctx.cv(CYCLE, five[c], "measured_ii_steady_min") for c in DEFAULTS_ORDER}}


@claim("cyc.waveform", "cyc", MEASURED, "rtl_waveform",
       [WAVEFORM + ": config, measured_latency_isolated, measured_rotation_cycles_min, check_rotation_cycles"],
       "the rotation cycles seen in the waveforms equal C; the rest of the latency is four register stages for "
       "the cores with the multiplier datapath and two for the rotators")
def _waveform(ctx):
    rows = ctx.csv(WAVEFORM)
    rest = {r["config"]: ctx.cv(WAVEFORM, r, "measured_latency_isolated") - ctx.cv(WAVEFORM, r, "measured_rotation_cycles_min")
            for r in rows if r["measured_rotation_cycles_min"]}
    holds = (all(r["check_rotation_cycles"] in ("pass", "n/a", "") for r in rows)
             and all(float(v) == 4 for c, v in rest.items() if c.startswith(("fold", "pipe")))
             and all(float(v) == 2 for c, v in rest.items() if c.startswith(("rfold", "rpipe"))))
    four = next(v for c, v in rest.items() if c.startswith(("fold", "pipe")))
    two = next(v for c, v in rest.items() if c.startswith(("rfold", "rpipe")))
    text = (f"In the waveforms of {len(rows)} configurations the rotation cycles counted from the RTL signals equal "
            f"C = ceil(N / UNROLL); latency minus rotation cycles is {cnt(four, 'cycles')} for the cores with the "
            f"multiplier datapath and {cnt(two, 'cycles')} for the rotators, which have no datapath behind their "
            f"rotation.")
    return holds, text, {}


@claim("cyc.gaps", "cyc", MEASURED, "rtl_gaps",
       [GAPS + ": config, sim, gap_min, gap_max, measured_mean_interval, measured_waiting_requests, requests"],
       "under random gaps the folded core's mean accept interval grows far less than its II")
def _gaps(ctx):
    g = {r["config"]: r for r in ctx.csv(GAPS) if r["sim"] == "vcs"}
    f, p = g["fold14"], g["pipe14"]
    ratio = ctx.cv(GAPS, f, "measured_mean_interval") / ctx.cv(GAPS, p, "measured_mean_interval")
    ii = ctx.v("fold14", "cyc_ii_cycles") / ctx.v("pipe14", "cyc_ii_cycles")
    holds = ratio < ii / 2
    text = (f"With random idle gaps of {ctx.cs(GAPS, f, 'gap_min')} to {ctx.cs(GAPS, f, 'gap_max', 'cycles')} between "
            f"requests, fold14 accepted a request every {num(ctx.cv(GAPS, f, 'measured_mean_interval'), '.3f')} "
            f"cycles on average against {num(ctx.cv(GAPS, p, 'measured_mean_interval'), '.3f')} for pipe14, "
            f"{times(ratio)} times as long although its II is {times(ii, 0)} times larger: "
            f"{ctx.cs(GAPS, f, 'measured_waiting_requests')} of its {ctx.cs(GAPS, f, 'requests')} requests waited, "
            f"each only as long as the handshake predicts.")
    return holds, text, {}


# ============================================================================
# Cost
# ============================================================================

@claim("cost.limits", "cost", MEASURED, "syn",
       [DESIGNS + ": syn_ach_limiting_stage, syn_ach_limiting_class, has_multipliers, unroll"],
       "the multiplier stage limits every datapath core with one micro-rotation per clock, the input path every "
       "rotator, and the rotation chain every configuration with more than one micro-rotation per clock")
def _limits(ctx):
    dp, rot, unr = _datapath_u1(ctx), _rotators_u1(ctx), _unrolled(ctx)
    dp_ok = [r for r in dp if "mult" in r["syn_ach_limiting_stage"].split("=")]
    alone = [r for r in dp if r["syn_ach_limiting_stage"] == "mult"]
    rot_ok = [r for r in rot if "in2reg" in r["syn_ach_limiting_class"].split("=")]
    unr_ok = [r for r in unr if any("rotation" in s for s in r["syn_ach_limiting_stage"].split("="))]
    holds = len(dp_ok) == len(dp) and len(rot_ok) == len(rot) and len(unr_ok) == len(unr)
    text = (f"What limits each post-synthesis clock, read from the paths that fail one ladder step below it: the "
            f"multiplier stage in {len(dp_ok)} of the {len(dp)} cores with the datapath and one micro-rotation per "
            f"clock (alone in {len(alone)}); the input path, from the pins through the gain compensation into the "
            f"first rotation register, in {len(rot_ok)} of the {len(rot)} rotators; the rotation chain in "
            f"{len(unr_ok)} of the {len(unr)} configurations with UNROLL > 1.")
    return holds, text, {}


@claim("cost.unfold_latency", "cost", DERIVED, "derived_syn",
       [DESIGNS + ": arch, precision, unroll, latency_ns, cyc_latency_cycles"],
       "unfolding shortens the latency of one transform only up to UNROLL 2: that is the shortest latency of every "
       "kind beyond the period variation, and full unfolding of the folded CORDIC is slower than none")
def _unfold_latency(ctx):
    parts, holds, vals = [], True, {}
    for arch in ("fold", "pipe", "rfold", "rpipe"):
        rows = sorted((r for r in ctx.manifest() if r["arch"] == arch and r["precision"] == "14"),
                      key=lambda r: int(r["unroll"]))
        lat = {r["unroll"]: ctx.v(r["config"], "latency_ns") for r in rows}
        best = min(lat, key=lambda u: float(lat[u]))
        holds &= best == "2" and all(not is_tie(lat[u], lat[best], ctx.th.period_pct) for u in lat if u != best)
        vals.update({f"{arch}_u1": lat["1"], f"{arch}_best": lat[best]})
        parts.append(f"{arch} {ns(lat['1'], 1)} at UNROLL 1, {ns(lat[best], 1)} at UNROLL {best}")
    f1, f14 = ctx.v("fold14", "latency_ns"), ctx.v("fold14u14", "latency_ns")
    holds &= f14 > f1
    text = (f"Unfolding shortens the latency of one transform only up to UNROLL 2, the shortest for every kind beyond "
            f"the {thr_period(ctx)} period variation ({'; '.join(parts)}). Beyond it the chained micro-rotations "
            f"stretch the period faster than the cycles shrink: fold14u14 needs "
            f"{ctx.s('fold14u14', 'cyc_latency_cycles', 'cycles')} instead of "
            f"{ctx.s('fold14', 'cyc_latency_cycles', 'cycles')} but {ns(f14, 1)} instead of {ns(f1, 1)}.")
    return holds, text, {**vals, "fold14_cycles": ctx.v("fold14", "cyc_latency_cycles"),
                         "fold14u14_cycles": ctx.v("fold14u14", "cyc_latency_cycles"), "fold14_ns": f1,
                         "fold14u14_ns": f14}


def _hold(ctx, pair, key):
    return _first(ctx.csv(GLS_HOLD), pair=pair, key=key)


@claim("cost.hold", "cost", MIXED, "gls",
       [GLS_HOLD_PRED + ": revision, key, predicted_with_hold, measured_with_hold, measured_minus_predicted",
        GLS_HOLD + ": pair, key, hold1_minus_hold0, change_pct, change_pct_of_core",
        GLS_HOLD_RATE + ": pair, duty_rate_per_s, hold_parts_*"],
       "the hold's measured saving matches its prediction within the variation between the two netlists; it saves "
       "energy per transform at full rate but raises power at the robot's rate")
def _cost_hold(ctx):
    pr = _first(ctx.csv(GLS_HOLD_PRED), revision="this", key="total_pj")
    pred = ctx.cv(GLS_HOLD_PRED, pr, "predicted_with_hold", pr["key"])
    meas = ctx.cv(GLS_HOLD_PRED, pr, "measured_with_hold", pr["key"])
    gap = abs(meas - pred)
    noise = abs(ctx.cv(GLS_HOLD, _hold(ctx, "fold14", "total_elsewhere_largest_part_pj"), "hold1_minus_hold0",
                       "total_elsewhere_largest_part_pj"))
    tot = _hold(ctx, "fold14", "total_pj")
    saved = -ctx.cv(GLS_HOLD, tot, "hold1_minus_hold0", "total_pj")
    e0 = ctx.cv(GLS_HOLD, tot, "hold_coef_0", "total_pj")
    area_h = _hold(ctx, "fold14", "area_hold_um2")
    leak = _hold(ctx, "fold14", "duty_leakage_hold_uw")
    rate = _first(ctx.csv(GLS_HOLD_RATE), pair="fold14")
    be = ctx.cv(GLS_HOLD_RATE, rate, "hold_parts_break_even_rate_per_s")
    duty = ctx.cv(GLS_HOLD_RATE, rate, "duty_rate_per_s")
    dpow = ctx.cv(GLS_HOLD_RATE, rate, "hold_parts_duty_difference_uw")
    holds = gap <= noise and saved > 0 and be > duty and dpow > 0
    text = (f"The coefficient hold of fold14 (gate-level estimates): a rule from an earlier analysis, applied to the "
            f"HOLD_COEF = 0 measurement, predicts {num(pred, '.2f', 'pJ')} per transform with the hold; the gate-level analysis gives "
            f"{num(meas, '.2f', 'pJ')}, closer than the {num(noise, '.2f', 'pJ')} by which the two netlists differ "
            f"in a part the hold does not touch. It saves {num(saved, '.2f', 'pJ')} "
            f"({pct(-ctx.cv(GLS_HOLD, tot, 'change_pct', 'total_pj'))}) per transform at full rate, but its multiplexers add "
            f"{num(ctx.cv(GLS_HOLD, area_h, 'hold1_minus_hold0', 'area_hold_um2'), ',.2f', 'um^2')} "
            f"({pct(ctx.cv(GLS_HOLD, area_h, 'change_pct_of_core', 'area_hold_um2'), 2)} of the core) and "
            f"{num(ctx.cv(GLS_HOLD, leak, 'hold1_minus_hold0', 'duty_leakage_hold_uw'), '.2f', 'uW')} of leakage, so it lowers average power "
            f"only above about {cnt(be)} transforms per second (a straight line between the duty and the full-rate "
            f"analysis, no analysis at the rates between); at the robot's {cnt(duty)} per second the parts it "
            f"changes draw {num(dpow, '.2f', 'uW')} more.")
    return holds, text, {"predicted": pred, "measured": meas, "noise": noise, "saved": saved, "without": e0,
                         "saved_pct": -ctx.cv(GLS_HOLD, tot, "change_pct", "total_pj"),
                         "area": ctx.cv(GLS_HOLD, area_h, "hold1_minus_hold0", "area_hold_um2"),
                         "area_pct": ctx.cv(GLS_HOLD, area_h, "change_pct_of_core", "area_hold_um2"),
                         "leakage": ctx.cv(GLS_HOLD, leak, "hold1_minus_hold0", "duty_leakage_hold_uw"),
                         "break_even": be,
                         "duty_rate": duty, "duty_extra": dpow,
                         "energy_saved_parts": ctx.cv(GLS_HOLD_RATE, rate, "hold_parts_dynamic_energy_saved_per_transform_pj"),
                         "full_rate": ctx.cv(GLS_HOLD_RATE, rate, "full_rate_per_s")}


@claim("cost.hold_rfold", "cost", MIXED, "gls",
       [GLS_HOLD + ": pair rfold14, keys total_hold_pj, area_hold_um2, duty_hold_uw",
        GLS_HOLD_RATE + ": pair rfold14, duty_rate_per_s, hold_parts_break_even_rate_per_s"],
       "the folded rotator's output hold is not worth its area at the robot's rate")
def _hold_rfold(ctx):
    e = ctx.cv(GLS_HOLD, _hold(ctx, "rfold14", "total_hold_pj"), "hold1_minus_hold0", "total_hold_pj")
    a = ctx.cv(GLS_HOLD, _hold(ctx, "rfold14", "area_hold_um2"), "hold1_minus_hold0", "area_hold_um2")
    d = ctx.cv(GLS_HOLD, _hold(ctx, "rfold14", "duty_hold_uw"), "hold1_minus_hold0", "duty_hold_uw")
    rate = _first(ctx.csv(GLS_HOLD_RATE), pair="rfold14")
    be = ctx.cv(GLS_HOLD_RATE, rate, "hold_parts_break_even_rate_per_s")
    duty = ctx.cv(GLS_HOLD_RATE, rate, "duty_rate_per_s")
    holds = d > 0 and be > duty
    text = (f"The same hold on the folded rotator's output register has little to save, since no multiplier follows "
            f"it: in the parts it changes it saves {num(-e, '.2f', 'pJ')} per transform, costs "
            f"{num(a, '.2f', 'um^2')} and raises robot-duty power by {num(d, '.2f', 'uW')}; it would pay only above "
            f"about {cnt(be)} transforms per second.")
    return holds, text, {"saved": -e, "area": a, "duty_extra": d, "break_even": be}


SYN_SUMMARY = "results/synth/synth_summary.csv"


@claim("cost.rom", "cost", MEASURED, "syn",
       [SYN_SUMMARY + ": campaign common, config lut*, rom_entries, rom_logical_bits, rom_copies, "
        "rom_bits_incl_copies, area_rom_a_um2, area_rom_b_um2, area_rom_um2"],
       "the table is lowered to standard-cell logic with one copy per read address, so the cells hold its logical "
       "bits twice")
def _cost_rom(ctx):
    r = _first(ctx.csv(SYN_SUMMARY), campaign="common", config="lut256")
    copies = ctx.cv(SYN_SUMMARY, r, "rom_copies")
    logical = ctx.cv(SYN_SUMMARY, r, "rom_logical_bits")
    total = ctx.cv(SYN_SUMMARY, r, "rom_bits_incl_copies")
    a, b = ctx.cv(SYN_SUMMARY, r, "area_rom_a_um2"), ctx.cv(SYN_SUMMARY, r, "area_rom_b_um2")
    holds = float(copies) == 2 and float(total) == float(logical) * float(copies) and a > 0 and b > 0
    entries = ctx.cv(SYN_SUMMARY, r, "rom_entries")
    text = (f"ROM lowering: no memory macro exists in this flow, so lut256's quarter-wave table, {cnt(entries)} "
            f"entries of {cnt(logical / entries, 'bits')} or {cnt(logical, 'bits')} of logical content, becomes "
            f"combinational logic, once per read address: {cnt(copies)} copies, {cnt(total, 'bits')} in all, taking "
            f"{area(a)} and {area(b)} at the common clock.")
    return holds, text, {"logical": logical, "copies": copies, "area_a": a, "area_b": b}


@claim("robot.fault", "robot", MEASURED, "robot",
       [ROBOT_METRICS + ": fault_injection_runs[].config, injection, measured.max_angle_deg, criterion.lift_completed",
        ROBOT_CORES + ": budget_share_pct_achieved"],
       "with the returned stationary voltages zeroed the arm does not complete the lift with any core, and no "
       "control tick of the normal runs misses its transform budget")
def _robot_fault(ctx):
    m = ctx.json(ROBOT_METRICS)
    runs = m["fault_injection_runs"]
    failed = [f for f in runs if f["criterion"]["lift_completed"] is False]
    peak = max((Val(f["measured"]["max_angle_deg"], {(ROBOT_METRICS, "fault_injection_runs[].measured.max_angle_deg")})
                for f in runs), key=float)
    cores = ctx.csv(ROBOT_CORES)
    share = max((ctx.cv(ROBOT_CORES, r, "budget_share_pct_achieved") for r in cores), key=float)
    holds = bool(runs) and len(failed) == len(runs) and share < 100
    text = (f"The integration test of the brief: with the stationary voltages returned by the inverse transform "
            f"replaced by zero, the arm completes the lift with none of the {len(runs)} cores (it rises to at most "
            f"{num(peak, '.1f', 'deg')}), so the loop's motion comes from the RTL's results. In the normal runs no "
            f"control tick misses its transform budget: the two transforms of a tick take at most {pct(share, 3)} "
            f"of it at each core's achieved clock.")
    return holds, text, {"n_fault": Val(len(runs), {(ROBOT_METRICS, "fault_injection_runs")}), "share": share}


@claim("conn.robot", "ans", MEASURED, "robot",
       [ROBOT_CORES + ": dev_float_theta_peak_deg, tracking_peak_deg"],
       "the joint-angle differences between the cores and the float64 run are below a hundredth of the tracking "
       "error")
def _conn_robot(ctx):
    cores = ctx.csv(ROBOT_CORES)
    dev = max((ctx.cv(ROBOT_CORES, r, "dev_float_theta_peak_deg") for r in cores), key=float)
    track = min((ctx.cv(ROBOT_CORES, r, "tracking_peak_deg") for r in cores), key=float)
    holds = dev < track / 100
    text = (f"The robot trace puts this in proportion: every core's joint angle stays within "
            f"{num(dev * 1e6, '.1f', 'microdegree')} of the float64 run, {pct(100 * dev / track, 3)} of the "
            f"{num(track, '.4f', 'deg')} peak tracking error, so at this load precision matters for meeting the "
            f"transform target and folding or pipelining matters for cost.")
    return holds, text, {"dev_udeg": dev * 1e6, "share": 100 * dev / track}


# ============================================================================
# Layout
# ============================================================================

def _pnr_ladder(ctx):
    return {r["config"]: r for r in ctx.csv(PNR_CLOCK) if r["campaign"] == "ladder"}


@claim("pnr.closure", "pnr", MEASURED, "pnr",
       [DESIGNS + ": pnr_achieved_period_ns, pnr_common_period_ns, syn_ach_period_ns",
        PNR_SENS + ": campaign, setup_wns_delta_ps, columns_identical"],
       "every default design closes after layout, and the measured tool noise is not zero")
def _closure(ctx):
    five = [ctx.row(c) for c in DEFAULTS_ORDER]
    common = ctx.v("lut256", "pnr_common_period_ns")
    sens = ctx.csv(PNR_SENS)
    noise = max((abs(ctx.cv(PNR_SENS, r, "setup_wns_delta_ps")) for r in sens if r["campaign"] != "repeat"), key=float)
    step = max((abs(ctx.cv(PNR_SENS, r, "impl_margin_ns") - ctx.cv(PNR_SENS, r, "ref_impl_margin_ns")) * 1000
                for r in sens if r["campaign"] != "repeat"), key=float)
    rep = [r for r in sens if r["campaign"] == "repeat"]

    def identical(r):
        a, b = r["columns_identical"].split(" of ")
        return a == b
    holds = (all(identical(r) for r in rep) and all(r["pnr_achieved_period_ns"] for r in five)
             and float(common) == max(float(r["pnr_achieved_period_ns"]) for r in five) and noise > 0 and step > 0)
    closes = names(c + " " + ns(ctx.v(c, "pnr_achieved_period_ns")) for c in DEFAULTS_ORDER)
    text = (f"After layout the five designs close at {closes}, against "
            f"{names(ns(ctx.v(c, 'syn_ach_period_ns')) for c in DEFAULTS_ORDER)} after synthesis; the common period is "
            f"{ns(common)}. A rerun with identical inputs reproduces every run exactly, but moving the layout tool's "
            f"margin by {num(step, '.0f', 'ps')} moves the sign-off setup slack by up to {num(noise, '.1f', 'ps')}: a run that "
            f"meets or misses its period by less could have gone either way.")
    pnr = [ctx.v(c, "pnr_achieved_period_ns") for c in DEFAULTS_ORDER]
    syn = [ctx.v(c, "syn_ach_period_ns") for c in DEFAULTS_ORDER]
    return holds, text, {"common": common, "noise": noise, "margin_step": step, "pnr_min": min(pnr, key=float),
                         "pnr_max": max(pnr, key=float), "syn_min": min(syn, key=float), "syn_max": max(syn, key=float),
                         **{f"pnr_{c}": ctx.v(c, "pnr_achieved_period_ns") for c in DEFAULTS_ORDER},
                         **{f"syn_{c}": ctx.v(c, "syn_ach_period_ns") for c in DEFAULTS_ORDER}}


@claim("pnr.effects", "pnr", MEASURED, "pnr",
       [DESIGNS + ": pnr_cell_area_um2, pnr_syn_cell_area_um2, pnr_area_growth_pct",
        PNR_CLOCK + ": campaign ladder, limiting_stage_failing_below, post_synth_limiting_stage_at_first_fail"],
       "layout changes neither the ranking by cell area nor the stage that limits the clock")
def _effects(ctx):
    g = [ctx.v(c, "pnr_area_growth_pct") for c in DEFAULTS_ORDER]
    syn = sorted(DEFAULTS_ORDER, key=lambda c: float(ctx.row(c)["pnr_syn_cell_area_um2"]))
    post = sorted(DEFAULTS_ORDER, key=lambda c: float(ctx.row(c)["pnr_cell_area_um2"]))
    lad = _pnr_ladder(ctx)

    def stages(s):
        return set(s.split("="))
    same = [c for c in DEFAULTS_ORDER
            if stages(lad[c]["limiting_stage_failing_below"]) & stages(lad[c]["post_synth_limiting_stage_at_first_fail"])]
    holds = syn == post and len(same) == len(DEFAULTS_ORDER)
    text = (f"Layout adds {pct(min(g, key=float))} to {pct(max(g, key=float))} of cell area at the common period "
            f"(clock tree, hold buffers, design-rule fixing), and the ranking by cell area, {' < '.join(post)}, is the "
            f"same after synthesis and after layout. The stage that gives way first one ladder step below the "
            f"closing period is one that gave way first after synthesis in {len(same)} of {len(DEFAULTS_ORDER)} "
            f"designs: layout moves the clock, not the limiter.")
    return holds, text, {"growth_min": min(g, key=float), "growth_max": max(g, key=float), "order": post,
                         "n_same": Val(len(same), {(PNR_CLOCK, "limiting_stage_failing_below")})}


@claim("pnr.energy", "pnr", ESTIMATED, "pnr_power",
       [DESIGNS + ": pnr_energy_per_transform_pj, gls_energy_per_transform_pj"],
       "after layout the table core spends the least and the folded CORDIC the most energy per transform, in the "
       "same order as before layout")
def _pnr_energy(ctx):
    e = {c: ctx.v(c, "pnr_energy_per_transform_pj") for c in DEFAULTS_ORDER}
    order = sorted(DEFAULTS_ORDER, key=lambda c: float(e[c]))
    pre = sorted(DEFAULTS_ORDER, key=lambda c: float(ctx.row(c)["gls_energy_per_transform_pj"]))
    holds = order[0] == "lut256" and order[-1] == "fold14" and order == pre
    listing = names(c + " " + num(e[c], ".2f", "pJ") for c in order)
    text = (f"Energy per transform in a full-rate stream after layout (PrimePower on the routed netlists at the "
            f"common period, estimates): {listing}, the same order as before layout.")
    return holds, text, {**{f"e_{c}": e[c] for c in DEFAULTS_ORDER}, "order": order}


@claim("pnr.nomargin", "pnr", MEASURED, "pnr",
       [PNR_CLOCK + ": campaign ladder_nomargin, clock_status, ladder_tried",
        PNR_SUMMARY + ": campaign, config, period_constraint_ns, outcome"],
       "without the layout tool's margin the flow fails netlists that close with it, so those runs measure the flow, "
       "not the designs")
def _nomargin(ctx):
    rows = [r for r in ctx.csv(PNR_CLOCK) if r["campaign"] == "ladder_nomargin"]
    flow = [r for r in rows if r["clock_status"].startswith("flow-limited")]
    unfinished = [r for r in ctx.csv(PNR_SUMMARY) if r["campaign"] == "ladder_nomargin" and "failed" in r["outcome"]]
    holds = len(flow) == len(rows) > 0
    text = (f"A failure kept visible: without the layout tool's setup margin (campaign ladder_nomargin) every one of "
            f"the {len(rows)} designs fails netlists that close with the margin at the same period, and "
            + (names(f"{r['config']} at {ns(ctx.cv(PNR_SUMMARY, r, 'period_constraint_ns'))}" for r in unfinished)
               + " did not finish routing within the time limit; " if unfinished else "")
            + "these runs measure how sensitive a margin-free flow is, not the designs.")
    return holds, text, {}


# ============================================================================
# Robot loop
# ============================================================================

@claim("robot.tracking", "robot", MEASURED, "robot",
       [ROBOT_METRICS + ": runs[].measured (tracking_rmse_deg, tracking_peak_deg, deviation_from_float.theta_peak_deg), "
        "criteria.model_deviation_theta_peak_deg"],
       "the choice of core does not change the tracking: every core's deviation from the float64 run stays far "
       "inside the limit set before the runs")
def _tracking(ctx):
    m = ctx.json(ROBOT_METRICS)
    runs = {r["config"]: r["measured"] for r in m["runs"]}

    def mv(cfg, key, sub=None):
        x = runs[cfg][key] if sub is None else runs[cfg][key][sub]
        return Val(x, {(ROBOT_METRICS, f"runs[{cfg}].measured.{key}" + (f".{sub}" if sub else ""))})
    cores = [c for c in runs if c != "float"]
    peaks = [mv(c, "tracking_peak_deg") for c in runs]
    spread = (max(peaks, key=float) - min(peaks, key=float)) * 1e6
    dev_cfg = max(cores, key=lambda c: runs[c]["deviation_from_float"]["theta_peak_deg"])
    dev = mv(dev_cfg, "deviation_from_float", "theta_peak_deg")
    limit = ctx.jv(ROBOT_METRICS, "criteria.model_deviation_theta_peak_deg")
    track = mv("float", "tracking_peak_deg")
    holds = dev < limit / 10 and spread * 1e-6 < limit / 10 and dev < track / 100
    text = (f"With each of the {len(cores)} cores in the loop the joint follows the 0 to 45 degree lift with a tracking "
            f"RMS error of {num(mv('float', 'tracking_rmse_deg'), '.4f', 'deg')} and a peak of "
            f"{num(mv('float', 'tracking_peak_deg'), '.4f', 'deg')}, as in the float64 run; the peaks of the "
            f"{len(runs)} runs differ by {num(spread, '.1f', 'microdegree')}. The largest deviation of a core's joint "
            f"angle from the float64 run is {num(dev * 1e6, '.1f', 'microdegree')} ({dev_cfg}), against a limit of "
            f"{num(limit, 'g', 'deg')} set before the runs.")
    return holds, text, {"rms": mv("float", "tracking_rmse_deg"), "peak": track, "spread_udeg": spread,
                         "dev_udeg": dev * 1e6, "dev_config": dev_cfg, "limit": limit}


@claim("robot.pairs", "robot", MEASURED, "robot",
       [PAIRS_FILE + ": open_loop_fwd_differing_pct, open_loop_fwd_distinct_differing_pct, "
                     "open_loop_fwd_zero_input_pct, open_loop_fwd_max_lsb, theta_peak_diff_deg"],
       "last-bit differences between cores do not grow in the loop; the table core differs from the CORDIC by more "
       "than the last bit")
def _pairs(ctx):
    fr, lf = _pair(ctx, "fold14", "rfold14"), _pair(ctx, "lut256", "fold14")
    holds = int(fr["open_loop_fwd_max_lsb"]) <= 1 and int(lf["open_loop_fwd_max_lsb"]) > 1
    text = (f"On identical inputs rfold14 differs from fold14 in {pct(ctx.cv(PAIRS_FILE, fr, 'open_loop_fwd_differing_pct'), 3)} "
            f"of the forward outputs, by at most {ctx.cs(PAIRS_FILE, fr, 'open_loop_fwd_max_lsb', 'LSB')}, and in the "
            f"closed loop their joint angles differ by at most "
            f"{num(ctx.cv(PAIRS_FILE, fr, 'theta_peak_diff_deg') * 1e6, '.1f', 'microdegree')}; lut256 differs from "
            f"fold14 in {pct(ctx.cv(PAIRS_FILE, lf, 'open_loop_fwd_differing_pct'))} of the forward outputs "
            f"({pct(ctx.cv(PAIRS_FILE, lf, 'open_loop_fwd_distinct_differing_pct'))} of the distinct forward inputs; "
            f"{pct(ctx.cv(PAIRS_FILE, lf, 'open_loop_fwd_zero_input_pct'))} of all are the zero input at rest), by up to "
            f"{ctx.cs(PAIRS_FILE, lf, 'open_loop_fwd_max_lsb', 'LSB')}, the phase truncation of its table, which "
            f"becomes {num(ctx.cv(PAIRS_FILE, lf, 'theta_peak_diff_deg') * 1e6, '.1f', 'microdegree')} of joint angle.")
    return holds, text, {"rfold_differing_pct": ctx.cv(PAIRS_FILE, fr, "open_loop_fwd_differing_pct"),
                         "lut_differing_pct": ctx.cv(PAIRS_FILE, lf, "open_loop_fwd_differing_pct"),
                         "lut_max_lsb": ctx.cv(PAIRS_FILE, lf, "open_loop_fwd_max_lsb"),
                         "lut_udeg": ctx.cv(PAIRS_FILE, lf, "theta_peak_diff_deg") * 1e6,
                         "rfold_udeg": ctx.cv(PAIRS_FILE, fr, "theta_peak_diff_deg") * 1e6}


# ============================================================================
# Existing architectures (docs/related_work.md)
# ============================================================================

def _ac(ctx, period, config, quantity):
    return _first(ctx.csv(AREA_CONSTRAINTS), period_constraint_ns=period, config=config, quantity=quantity)


def _lead_by_period(ctx):
    """Per synthesis clock constraint: fold14's area lead over lut256, the spread of identical RTL, resolved?"""
    rows = ctx.csv(AREA_CONSTRAINTS)
    pers = sorted({r["period_constraint_ns"] for r in rows if r["period_constraint_ns"]}, key=float)
    out = []
    for p in pers:
        d = ctx.cv(AREA_CONSTRAINTS, _ac(ctx, p, "fold14 / lut256", "closest_area_difference_pct"), "value",
                   "closest_area_difference_pct")
        sp = ctx.cv(AREA_CONSTRAINTS, _ac(ctx, p, "u_dp", "identical_rtl_area_spread_pct"), "value",
                    "identical_rtl_area_spread_pct")
        res = _ac(ctx, p, "fold14 / lut256", "closest_pair_resolved")["value"] == "yes"
        out.append((Val(float(p), {(AREA_CONSTRAINTS, "period_constraint_ns")}), d, sp, res))
    return out


@claim("rw.rom", "rw", MEASURED, "syn_constraints",
       [DESIGNS + ": syn_common_area_rom_um2, syn_common_area_um2",
        AREA_CONSTRAINTS + ": closest_area_difference_pct, identical_rtl_area_spread_pct, closest_pair_resolved"],
       "the table core is smaller than the folded CORDIC beyond the spread of identical RTL at every clock "
       "constraint up to a relaxed one, and not under the most relaxed one")
def _rom(ctx):
    rom, core = ctx.v("lut256", "syn_common_area_rom_um2"), ctx.v("lut256", "syn_common_area_um2")
    lead = _lead_by_period(ctx)
    flags = [res for *_, res in lead]
    k = flags.index(False) if False in flags else len(flags)
    holds = 0 < k < len(flags) and not any(flags[k:])
    (p_lo, d_lo, s_lo, _), (p_res, d_res, s_res, _) = lead[0], lead[max(k - 1, 0)]
    p_hi, d_hi, s_hi, _ = lead[min(k, len(lead) - 1)]
    text = (f"Without a memory macro the sine table is standard-cell logic: lut256's two table copies take "
            f"{area(rom)} of its {area(core)} ({pct(100 * rom / core)}). fold14's area is {pct(d_lo, 2)} above "
            f"lut256's at {ns(p_lo)}, more than the {pct(s_lo, 2)} by which synthesis spreads identical RTL there; "
            f"the lead stays resolved up to {ns(p_res)} ({pct(d_res, 2)} against {pct(s_res, 2)}) and is gone at "
            f"{ns(p_hi)} ({pct(d_hi, 2)} against {pct(s_hi, 2)}): the table's area lead over the folded CORDIC "
            f"depends on the clock constraint.")
    return holds, text, {"rom": rom, "core": core, "rom_pct": 100 * rom / core, "d_lo": d_lo, "s_lo": s_lo,
                         "p_lo": p_lo, "d_res": d_res, "s_res": s_res, "p_res": p_res, "d_hi": d_hi, "s_hi": s_hi,
                         "p_hi": p_hi}


@claim("rw.registers", "rw", MEASURED, "syn",
       [DESIGNS + ": syn_common_ff, syn_common_area_um2"],
       "pipeline registers are not free in a standard-cell flow: pipelining raises flip-flops and area beyond the "
       "variation for both the CORDIC and the rotator")
def _rw_registers(ctx):
    parts, holds = [], True
    for f, p in PAIRS_SCHEDULE:
        a = 100 * (ratio_val(ctx, p, f, "syn_common_area_um2") - 1)
        holds &= (int(ctx.row(p)["syn_common_ff"]) > int(ctx.row(f)["syn_common_ff"])
                  and not is_tie(ctx.v(p, "syn_common_area_um2"), ctx.v(f, "syn_common_area_um2"), ctx.th.area_pct))
        parts.append(f"{p} has {ctx.s(p, 'syn_common_ff')} flip-flops against {ctx.s(f, 'syn_common_ff')} in {f} and "
                     f"{pct(a)} more area")
    text = ("Pipeline registers are not free in this standard-cell flow: at the common clock " + "; ".join(parts) + ".")
    vals = {}
    for f, p in PAIRS_SCHEDULE:
        vals.update({f"{p}_ff": ctx.v(p, "syn_common_ff"), f"{f}_ff": ctx.v(f, "syn_common_ff"),
                     f"{p}_area_pct": 100 * (ratio_val(ctx, p, f, "syn_common_area_um2") - 1)})
    return holds, text, vals


@claim("rw.loop_bound", "rw", MEASURED, "syn",
       [DESIGNS + ": arch, unroll, syn_ach_limiting_stage", "syn/dc_synth.tcl: the compile_ultra command"],
       "at one micro-rotation per clock the folded CORDIC's loop does not set its clock by itself; with more than one "
       "it does; synthesis does not retime")
def _loop_bound(ctx):
    f1 = [r for r in ctx.manifest() if r["arch"] == "fold" and r["unroll"] == "1"]
    chain_alone = [r["config"] for r in f1 if r["syn_ach_limiting_stage"] == "rotation"]
    chain_tied = [r["config"] for r in f1 if "rotation" in r["syn_ach_limiting_stage"].split("=")
                  and r["syn_ach_limiting_stage"] != "rotation"]
    fu = [r for r in ctx.manifest() if r["arch"] == "fold" and r["unroll"] != "1"]
    fu_chain = [r for r in fu if "rotation" in r["syn_ach_limiting_stage"].split("=")]
    compile_cmd = [l.strip() for l in ctx.text("syn/dc_synth.tcl").splitlines()
                   if not l.lstrip().startswith("#") and re.search(r"\bcompile_ultra\b", l)]
    holds = not chain_alone and len(fu_chain) == len(fu) and compile_cmd and not any("-retime" in l for l in compile_cmd)
    text = (f"At one micro-rotation per clock the folded loop does not set the folded CORDIC's clock by itself: the "
            f"datapath's multiplier stage gives way first in every folded CORDIC, tied with the rotation chain only in "
            f"{names(chain_tied)}; with two or more micro-rotations per clock the rotation chain gives way first in "
            f"{len(fu_chain)} of {len(fu)} folded configurations. Synthesis moves no register: its compile command has no "
            f"retiming option (syn/dc_synth.tcl).")
    return holds, text, {}


@claim("rw.prediction_pair", "rw", MEASURED, "syn",
       [DESIGNS + ": arch, precision, acc_meets_target", "results/summary/cheapest.csv: arch, cheapest, resolved"],
       "the smallest qualifying table depth and iteration count are the predicted ones; by area the table and the "
       "pipelined CORDIC confirm the predicted pair, while every qualifying folded CORDIC costs the same")
def _prediction_pair(ctx):
    rows = ctx.manifest()

    def smallest(arch):
        q = [r for r in rows if r["arch"] == arch and r["acc_meets_target"] == "pass" and _u1(r)]
        return min(q, key=lambda r: int(r["precision"]))["config"]
    ch = {c["arch"]: c for c in ctx.tables["cheapest"]}
    holds = (smallest("lut") == "lut256" and smallest("fold") == "fold8" and smallest("pipe") == "pipe8"
             and ch["lut"]["cheapest"] == "lut256" and ch["lut"]["resolved"] == "yes"
             and ch["pipe"]["cheapest"] == "pipe8" and ch["pipe"]["resolved"] == "yes"
             and ch["fold"]["resolved"] == "no")
    text = (f"Measured: the smallest table depth that meets the target is {smallest('lut')} and the smallest iteration "
            f"count {smallest('fold')} and {smallest('pipe')}, as predicted. By area at the common clock "
            f"{ch['lut']['cheapest']} and {ch['pipe']['cheapest']} are the cheapest qualifying table and pipelined "
            f"CORDIC beyond the area variation, but every qualifying folded CORDIC costs the same within it, because "
            f"the folded core's area does not depend on N; the predicted N = 8 is therefore not cheaper than a more "
            f"accurate folded core.")
    return holds, text, {}


def _pred_rows(ctx, prefix):
    return {r["config"]: r for r in ctx.csv(PREDICTION) if r["config"].startswith(prefix)}


def _e(x, digits: int = 3) -> str:
    """A small number in the document's style of docs/related_work.md (e−4 with a minus sign)."""
    return num(x, f".{digits}e").replace("e-0", "e−").replace("e-", "e−").replace("e+0", "e")


@claim("rw.cordic_table", "rw", MEASURED, "acc_bounds",
       [PREDICTION + ": config, measured_peak_axis_pu, measured_peak_combined_pu, axis_peak_within_lb_ub, "
        "combined_peak_at_most_ub"],
       "the folded and the pipelined CORDIC measure identical peaks at every N, inside the predicted window")
def _cordic_table(ctx):
    fold, pipe = _pred_rows(ctx, "fold"), _pred_rows(ctx, "pipe")
    cells, holds = {}, True
    for name, r in fold.items():
        n = name[len("fold"):]
        p = pipe["pipe" + n]
        holds &= (r["measured_peak_axis_pu"] == p["measured_peak_axis_pu"]
                  and r["measured_peak_combined_pu"] == p["measured_peak_combined_pu"]
                  and r["axis_peak_within_lb_ub"] == "yes" and r["combined_peak_at_most_ub"] == "yes")
        cells[n] = (f"{_e(ctx.cv(PREDICTION, r, 'measured_peak_axis_pu'))} (axis sweep), "
                    f"{_e(ctx.cv(PREDICTION, r, 'measured_peak_combined_pu'))} (all tested); fold{n} = pipe{n}",
                    f"{ctx.cs(PREDICTION, r, 'axis_peak_within_lb_ub')} (axis sweep in [LB, UB]); all tested <= UB: "
                    f"{ctx.cs(PREDICTION, r, 'combined_peak_at_most_ub')}")
    text = ("Measured peaks of the folded and pipelined CORDIC, by N: "
            + "; ".join(f"N = {n}: {cells[n][0]}" for n in sorted(cells, key=int)) + ".")
    return holds, text, {"cells": cells}


@claim("rw.lut_table", "rw", MEASURED, "acc_bounds",
       [PREDICTION + ": config, measured_peak_axis_pu, measured_peak_combined_pu, axis_position_in_window"],
       "every table configuration's axis-sweep peak lies inside its predicted window")
def _lut_table(ctx):
    rows = _pred_rows(ctx, "lut")
    cells, holds = {}, True
    for name, r in rows.items():
        k = name[len("lut"):]
        holds &= r["axis_peak_within_lb_ub"] == "yes"
        cells[k] = (f"{_e(ctx.cv(PREDICTION, r, 'measured_peak_axis_pu'))} (axis sweep, at "
                    f"{num(ctx.cv(PREDICTION, r, 'axis_position_in_window'), '.2f')} of [LB, UB]), "
                    f"{_e(ctx.cv(PREDICTION, r, 'measured_peak_combined_pu'))} (all tested)")
    text = ("Measured peaks of the table configurations, by intervals: "
            + "; ".join(f"{k}: {cells[k]}" for k in sorted(cells, key=int)) + ".")
    return holds, text, {"cells": cells}


@claim("rw.folding", "rw", MEASURED, "syn",
       [DESIGNS + ": syn_common_area_um2, cyc_ii_cycles", "results/synth/variation.csv"],
       "folding saves area at the cost of throughput in these standard-cell implementations as in the published ones")
def _rw_folding(ctx):
    parts, holds = [], True
    for f, p in PAIRS_SCHEDULE:
        r = ratio_val(ctx, f, p, "syn_common_area_um2")
        holds &= r < 1 and not is_tie(ctx.v(f, "syn_common_area_um2"), ctx.v(p, "syn_common_area_um2"), ctx.th.area_pct)
        parts.append(f"{f} needs x{times(r)} of {p}'s area at II {ctx.s(f, 'cyc_ii_cycles')} against "
                     f"{ctx.s(p, 'cyc_ii_cycles')}")
    text = ("At the common clock " + "; ".join(parts) + ".")
    return holds, text, {**{f"{f}_area_ratio": ratio_val(ctx, f, p, "syn_common_area_um2") for f, p in PAIRS_SCHEDULE},
                         **{f"{c}_ii": ctx.v(c, "cyc_ii_cycles") for f, p in PAIRS_SCHEDULE for c in (f, p)}}


# ============================================================================
# The three connections the brief asks for
# ============================================================================

@claim("conn.folding", "ans", DERIVED, "syn",
       [DESIGNS + ": arch, precision, unroll, syn_common_area_um2, syn_common_ff, cyc_ii_cycles",
        "results/synth/variation.csv"],
       "the folded core's area does not grow with the iteration count, the pipelined core's does, and folding "
       "trades that area for an II of N + 1")
def _conn_folding(ctx):
    rows = [r for r in ctx.manifest() if r["unroll"] == "1" and r["syn_common_met"] == "yes"]
    fa = [ctx.v(r["config"], "syn_common_area_um2") for r in rows if r["arch"] == "fold"]
    spread = 100 * (max(fa, key=float) - min(fa, key=float)) / min(fa, key=float)
    pipe = sorted((r for r in rows if r["arch"] == "pipe"), key=lambda r: int(r["precision"]))
    step, _ = _fit([int(r["precision"]) for r in pipe], [ctx.v(r["config"], "syn_common_area_um2") for r in pipe])
    ar = ratio_val(ctx, "fold14", "pipe14", "syn_common_area_um2")
    holds = spread <= ctx.th.area_pct + 1e-9 and step > 0 and ar < 1
    text = (f"Measured: over N = {min(int(r['precision']) for r in rows if r['arch'] == 'fold')} to "
            f"{max(int(r['precision']) for r in rows if r['arch'] == 'fold')} the folded CORDIC's area stays within "
            f"{pct(spread)} while the pipelined one grows by {num(step, ',.0f', 'um^2')} per micro-rotation; at "
            f"N = 14 folding keeps x{times(ar)} of the area and {ctx.s('fold14', 'syn_common_ff')} of "
            f"{ctx.s('pipe14', 'syn_common_ff')} flip-flops, for an II of {ctx.s('fold14', 'cyc_ii_cycles', 'cycles')}.")
    return holds, text, {"spread": spread, "step": step, "area_ratio": ar}


@claim("conn.ii", "ans", MEASURED, "rtl_cycles",
       [DESIGNS + ": arch, cyc_ii_cycles, rotation_cycles, syn_ach_period_ns", "results/synth/variation.csv"],
       "the measured II is C + 1 for every folded and 1 for every pipelined configuration, and the five designs' "
       "achieved clocks differ by no more than the period variation, so II alone separates their stream rates")
def _conn_ii(ctx):
    rows = [r for r in ctx.manifest() if r["arch"] != "lut"]
    folded = [r for r in rows if r["schedule"] == "folded"]
    ok_f = all(int(r["cyc_ii_cycles"]) == int(r["rotation_cycles"]) + 1 for r in folded)
    ok_p = all(r["cyc_ii_cycles"] == "1" for r in rows if r["schedule"] == "pipelined")
    per = [ctx.v(c, "syn_ach_period_ns") for c in DEFAULTS_ORDER]
    spread = 100 * (max(per, key=float) - min(per, key=float)) / min(per, key=float)
    hi = max(folded, key=lambda r: int(r["cyc_ii_cycles"]))
    lo = min(folded, key=lambda r: int(r["cyc_ii_cycles"]))
    holds = ok_f and ok_p and spread <= ctx.th.period_pct + 1e-9
    text = (f"Measured: II equals the rotation cycles plus one in every folded configuration, from "
            f"{ctx.s(hi['config'], 'cyc_ii_cycles')} ({hi['config']}) down to {ctx.s(lo['config'], 'cyc_ii_cycles')} "
            f"({lo['config']}), and 1 in every pipelined one; the five designs' achieved clocks span "
            f"{pct(spread)}, no more than the {thr_period(ctx)} period variation, so their stream rates differ by their II.")
    return holds, text, {"spread": spread, "period_thr": ctx.period_thr}


@claim("conn.precision", "ans", MIXED, "rtl_accuracy",
       [DESIGNS + ": arch, precision, unroll, acc_peak_err_pu, acc_meets_target",
        WORDLENGTH_FILE + ": is_contract, contract_bits_beyond_knee"],
       "table depth and iteration count, not the internal word lengths, set the error and therefore the smallest "
       "configuration that meets the target")
def _conn_precision(ctx):
    lut = sorted((r for r in ctx.manifest() if r["arch"] == "lut"), key=lambda r: int(r["precision"]))
    le = [ctx.v(r["config"], "acc_peak_err_pu") for r in lut]
    lr = [a / b for a, b in zip(le, le[1:])]
    fold = sorted((r for r in ctx.manifest() if r["arch"] == "fold" and r["unroll"] == "1"),
                  key=lambda r: int(r["precision"]))
    fe = [ctx.v(r["config"], "acc_peak_err_pu") for r in fold]
    fr = [a / b for a, b in zip(fe, fe[1:])]
    wl = [r for r in ctx.csv(WORDLENGTH_FILE) if r["is_contract"] == "yes"]
    beyond = [ctx.cv(WORDLENGTH_FILE, r, "contract_bits_beyond_knee") for r in wl]
    holds = all(1.8 <= x <= 2.2 for x in lr) and all(x > 1 for x in fr) and min(beyond, key=float) >= 0
    text = (f"Measured: each doubling of the table divides the peak error by {times(min(lr, key=float))} to "
            f"{times(max(lr, key=float))} and each two more micro-rotations by {times(min(fr, key=float))} to "
            f"{times(max(fr, key=float))}; the contract's internal words lie {cnt(min(beyond, key=float))} to "
            f"{cnt(max(beyond, key=float), 'bits')} beyond the point where they stop mattering (an integer-model "
            f"prediction).")
    return holds, text, {"lut_min": min(lr, key=float), "lut_max": max(lr, key=float), "iter_min": min(fr, key=float),
                         "iter_max": max(fr, key=float), "bits_min": min(beyond, key=float),
                         "bits_max": max(beyond, key=float)}


# ============================================================================
# Limits kept visible
# ============================================================================

@claim("lim.xinit", "lim", MEASURED, "gls_sim",
       [XINIT + ": config, start, outcome, outputs, outputs_unknown, mismatches, transactions",
        SUMMARY_VCS + ": checks.measured.netlist_sha256, register_start, transactions, mismatches"],
       "one unrolled folded netlist cannot be simulated from unknown register values, although it is correct from "
       "every defined start tried; the regression starts that netlist alone from registers at 0")
def _xinit(ctx):
    rows = ctx.csv(XINIT)
    x = next(r for r in rows if r["start"] == "x")
    defined = [r for r in rows if r["start"] != "x"]
    holds = int(x["outputs_unknown"]) > 0 and all(r["outcome"] == "oracle" and int(r["mismatches"]) == 0
                                                   for r in defined)
    gate = [c["measured"] for c in ctx.json(SUMMARY_VCS)["checks"]
            if isinstance(c.get("measured"), dict) and "register_start" in c["measured"]]
    zero = [g for g in gate if g["register_start"] == "0"]
    holds = (holds and len(zero) == 1 and zero[0]["netlist_sha256"] == x["netlist_sha256"]
             and all(g["mismatches"] == 0 for g in gate)
             and all(g["register_start"] == "unknown" for g in gate if g is not zero[0]))
    src = {(SUMMARY_VCS, "checks.measured.register_start")}
    text = (f"A gate-level limit: started from unknown register values, the netlist of {x['config']} gives unknown "
            f"outputs for {cnt(ctx.cv(XINIT, x, 'outputs_unknown'))} of its {cnt(ctx.cv(XINIT, x, 'outputs'))} "
            f"outputs (the synthesis track traced this by hand to the library's multiplexer model, which keeps an "
            f"unknown select unknown; no script tests that cause); from each of {len(defined)} defined starts all "
            f"{cnt(ctx.cv(XINIT, defined[0], 'transactions'))} transactions match the integer model. The regression "
            f"therefore starts this netlist from registers at 0 and the other "
            f"{cnt(Val(len(gate) - 1, src))} gate-level netlists from unknown values; all "
            f"{cnt(Val(len(gate), src))} match the integer model.")
    return holds, text, {"config": x["config"], "unknown": ctx.cv(XINIT, x, "outputs_unknown"),
                         "outputs": ctx.cv(XINIT, x, "outputs")}


@claim("repro.provenance", "repro", PROVENANCE, "records",
       ["analysis/sources.py: rtl_records, the RTL hashes every results directory recorded, against rtl/",
        "analysis/sources.py: cross_track_inputs, the hashes one track recorded for another's files"],
       "every results directory the tables use measured the RTL of this checkout")
def _provenance(ctx):
    from analysis.sources import RevisionMismatch, check_rtl, cross_track_inputs
    from report.claims import stale_inputs_claim
    try:
        rows = check_rtl(ctx.src)
    except RevisionMismatch as e:
        return False, f"The results describe different RTL revisions: {e}", {}
    used = [r for r in rows if r["used_for"] != "not used here"]
    text = (f"Provenance: every results directory recorded the RTL it measured, and all {len(used)} records the tables "
            f"use equal the RTL of this checkout. " + stale_inputs_claim(cross_track_inputs(ctx.src)))
    return all(r["equals_checkout"] == "yes" for r in used), text, {}


# ============================================================================
# Reproduction
# ============================================================================

def _version(ctx, rel, label):
    m = re.search(rf"{label}\s+(\S+)", ctx.text(rel))
    return tag(m.group(1), {(rel, label)}) if m else ""


@claim("repro.versions", "repro", PROVENANCE, "records",
       [VERSIONS_VCS + ": simulator, python, packages", VERSIONS_XRUN + ": simulator", SYN_FLOW + ": Design Compiler",
        PNR_FLOW + ": Place and route, Post-route STA, Python"],
       "the regression, the synthesis and the layout records name one Python version")
def _versions(ctx):
    v = ctx.json(VERSIONS_VCS)
    py_syn = re.search(r"Python\s+(\S+),", ctx.text(SYN_FLOW))
    py_pnr = re.search(r"Python\s+(\S+),", ctx.text(PNR_FLOW))
    holds = bool(py_syn and py_pnr) and v["python"] == py_syn.group(1) == py_pnr.group(1)
    pk = v["packages"]
    text = (f"Tool versions as the runs recorded them: {ctx.js(VERSIONS_VCS, 'simulator')} and "
            f"Xcelium {ctx.js(VERSIONS_XRUN, 'simulator').replace('xrun ', '')} for simulation, Design Compiler "
            f"{_version(ctx, SYN_FLOW, 'dc_shell')} for synthesis, IC Compiler {_version(ctx, PNR_FLOW, 'icc_shell')} "
            f"for place and route, PrimeTime and PrimePower {_version(ctx, PNR_FLOW, 'pt_shell')} for sign-off timing "
            f"and post-route power, the SAED 32/28 nm educational library, and Python {ctx.js(VERSIONS_VCS, 'python')} "
            f"with " + ", ".join(f"{k} {tag(pk[k], {(VERSIONS_VCS, 'packages.' + k)})}" for k in sorted(pk)) + ".")
    return holds, text, {}


def _pytest_seconds(ctx, rel):
    m = re.search(r" in ([0-9.]+)s", ctx.text(rel).strip().splitlines()[-1])
    return Val(float(m.group(1)), {(rel, "last line")})


@claim("repro.times", "repro", PROVENANCE, "records",
       [PYTEST_VCS + ": last line", PYTEST_XRUN + ": last line",
        CAMPAIGNS + ": campaign, wall_s, run_wall_s, runs_finished, jobs_limit, failed_runs",
        "results/pnr/raw/<campaign>/campaign.json: invocations.wall_s", ROBOT_SIM + ": runs.wall_s"],
       "every synthesis campaign finished without a failed run")
def _times(ctx):
    camp = {r["campaign"]: r for r in ctx.csv(CAMPAIGNS)}
    holds = all(int(r["failed_runs"]) == 0 for r in camp.values())
    syn = [r for k, r in camp.items() if k != "netlists"]
    syn_runs = Val(sum(int(r["runs_finished"]) for r in syn), {(CAMPAIGNS, "runs_finished")})
    syn_tool_h = Val(sum(float(r["run_wall_s"]) for r in syn), {(CAMPAIGNS, "run_wall_s")}) / 3600
    longest = max(syn, key=lambda r: float(r["wall_s"]))
    longest_h = ctx.cv(CAMPAIGNS, longest, "wall_s") / 3600
    rel = PNR_CAMPAIGN.format("ladder")
    inv = ctx.json(rel).get("invocations") or [] if ctx.src.exists(rel) else []
    pnr_min = Val(sum(i.get("wall_s", 0) for i in inv), {(rel, "invocations.wall_s")}) / 60 if inv else None
    sim = ctx.json(ROBOT_SIM)
    robot = Val(sum(r.get("wall_s", 0) for r in sim["runs"] + sim.get("fault_runs", [])),
                {(ROBOT_SIM, "runs.wall_s, fault_runs.wall_s")})
    text = (f"Recorded run times on the shared machine used: the VCS regression "
            f"{num(_pytest_seconds(ctx, PYTEST_VCS), '.0f', 's')}, the Xcelium subset "
            f"{num(_pytest_seconds(ctx, PYTEST_XRUN), '.0f', 's')}; synthesis {cnt(syn_runs)} Design Compiler runs, "
            f"{num(syn_tool_h, '.1f', 'h')} of tool time in a pool of {ctx.cs(CAMPAIGNS, longest, 'jobs_limit')} jobs, "
            f"the longest campaign ({longest['campaign']}) spanning {num(longest_h, '.1f', 'h')}; the regression "
            f"netlists alone {num(ctx.cv(CAMPAIGNS, camp['netlists'], 'wall_s'), '.0f', 's')}"
            + (f"; the place-and-route ladder campaign {num(pnr_min, '.0f', 'min')} of wall time (the other "
               f"campaigns are in results/pnr/README.md)" if pnr_min is not None else "")
            + f"; the robot loop's {len(sim['runs']) + len(sim.get('fault_runs', []))} runs, fault runs included, "
              f"{num(robot, '.0f', 's')} of simulation.")
    return holds, text, {}


REPRO_FILES = "results/reproducibility.csv"
REPRO_STEPS = "results/reproducibility_steps.csv"


@claim("repro.clean_run", "repro", PROVENANCE, "records",
       [REPRO_STEPS + ": step, wall_s, exit_status", REPRO_FILES + ": path, status, explanation",
        "results/REPRODUCIBILITY.md (the same record as prose)"],
       "one make all from an empty build directory exited 0 in every step, and every file that differs in more than "
       "dates, run times or hashes has a recorded cause: the regression's place in the step order or the "
       "place-and-route run a time limit stops")
def _clean_run(ctx):
    steps = ctx.csv(REPRO_STEPS)
    files = ctx.csv(REPRO_FILES)
    by = {k: [r for r in files if r["status"] == k] for k in ("identical", "volatile", "different")}
    diff = by["different"]
    holds = (bool(steps) and all(r["exit_status"] == "0" for r in steps)
             and len(files) == sum(len(v) for v in by.values())
             and all(r["explanation"].strip() for r in diff)
             and all(r["path"].startswith(("results/tests/", "results/pnr/")) for r in diff))
    wall = sum(int(r["wall_s"]) for r in steps)
    src_files = {(REPRO_FILES, "status")}
    text = (f"One `make all` from an empty build directory regenerated every result: all "
            f"{cnt(Val(len(steps), {(REPRO_STEPS, 'exit_status')}))} steps exited 0, in "
            f"{tag(f'{wall // 3600} h {wall % 3600 // 60:02d} min', {(REPRO_STEPS, 'wall_s')})} of wall time on the "
            f"shared machine. Of the {cnt(Val(len(files), {(REPRO_FILES, 'path')}))} files under `results/` and "
            f"`docs/figures`, {cnt(Val(len(by['identical']), src_files))} are byte-identical to the ones the run "
            f"started from, {cnt(Val(len(by['volatile']), src_files))} differ only in dates, run times or hashes "
            f"of such files, and {cnt(Val(len(diff), src_files))} differ in more. Each of those has a recorded "
            f"cause, and there are two: the regression runs before the gate-level step and so skips one test, and "
            f"one place-and-route run is stopped by a time limit, so how far it got depends on the machine's load "
            f"while its outcome (failed) is the same. No measured table changed otherwise. The comparison was made "
            f"in one checkout location on one machine (results/REPRODUCIBILITY.md).")
    return holds, text, {}


# ============================================================================
# Tables
# ============================================================================

def _hdr(text: str, rel: str, col: str = "") -> str:
    return tag(text, {(rel, col)})


def _f(x: str, spec: str) -> str:
    """A table cell: the value formatted, or a dash where it was not measured."""
    return format(float(x), spec) if x not in ("", None) else "–"


@claim("table.five", "table", MIXED, "mixed",
       [DESIGNS + ": acc_peak_err_pu, cyc_latency_cycles, cyc_ii_cycles, syn_common_period_ns, syn_common_area_um2, "
        "syn_ach_period_ns, pnr_achieved_period_ns, time_per_transform_ns, gls_energy_per_transform_pj, "
        "pnr_energy_per_transform_pj"],
       "every default design has a value in every column")
def _five(ctx):
    per = ctx.v("lut256", "syn_common_period_ns")
    pnr_per = ctx.v("lut256", "pnr_common_period_ns")
    cols = ["acc_peak_err_pu", "cyc_latency_cycles", "cyc_ii_cycles", "syn_common_area_um2", "syn_ach_period_ns",
            "pnr_achieved_period_ns", "time_per_transform_ns", "gls_energy_per_transform_pj",
            "pnr_energy_per_transform_pj"]
    holds = all(ctx.row(c)[k] for c in DEFAULTS_ORDER for k in cols)
    header = ["Design",
              _hdr("Peak error (p.u.)", "results/accuracy/accuracy_summary.csv", "peak_abs_err_pu") + "<br>measured, RTL",
              _hdr("Latency / II (cycles)", "results/cycle/cycle.csv", "measured_latency_min") + "<br>measured, RTL",
              _hdr("Area (µm²)", "results/synth/synth_summary.csv", "area_total_cell_um2")
              + f"<br>measured, post-synthesis at {ns(per)}",
              _hdr("Clock (ns)", "results/synth/performance.csv", "achieved_period_ns") + "<br>measured, post-synthesis",
              _hdr("Clock (ns)", "results/pnr/achieved_clock.csv", "achieved_period_ns") + "<br>measured, post-route",
              _hdr("Time per transform (ns)", DESIGNS, "time_per_transform_ns") + "<br>derived: II x post-synthesis clock",
              _hdr("Energy per transform (pJ)", "results/gls/energy_area_time.csv", "est_energy_per_transform_pj")
              + f"<br>estimate, post-synthesis at {ns(ctx.v('lut256', 'gls_period_ns'))}",
              _hdr("Energy per transform (pJ)", "results/pnr/power.csv", "energy_per_transform_pj")
              + f"<br>estimate, post-route at {ns(pnr_per)}"]
    rows = []
    for c in DEFAULTS_ORDER:
        r = ctx.row(c)
        rows.append([f"`{c}`", _f(r["acc_peak_err_pu"], ".2e"),
                     f"{r['cyc_latency_cycles']} / {r['cyc_ii_cycles']}",
                     _f(r["syn_common_area_um2"], ",.0f"), r["syn_ach_period_ns"] or "–",
                     r["pnr_achieved_period_ns"] or "–", r["time_per_transform_ns"] or "–",
                     _f(r["gls_energy_per_transform_pj"], ".1f"), _f(r["pnr_energy_per_transform_pj"], ".1f")])
    return holds, md_table(header, rows, ["---"] + ["--:"] * (len(header) - 1)), {}


AREA_BLOCKS = [("syn_common_area_um2", "Total"), ("syn_common_area_multipliers_um2", "Four multipliers"),
               ("syn_common_area_rom_um2", "Sine ROMs"), ("syn_common_area_engine_um2", "Engine excl. ROM"),
               ("syn_common_area_datapath_um2", "Datapath u_dp"), ("syn_common_area_rotator_um2", "Rotator u_rot"),
               ("syn_common_area_input_scaling_um2", "Input logic (rotators: gain correction)"),
               ("syn_common_area_seq_um2", "Sequential"), ("syn_common_ff", "Flip-flops")]


@claim("table.area_blocks", "table", MEASURED, "syn",
       [DESIGNS + ": " + ", ".join(c for c, _ in AREA_BLOCKS)],
       "the four multipliers are part of the datapath, and the rotators have no datapath")
def _area_blocks(ctx):
    holds = all(float(ctx.row(c)["syn_common_area_multipliers_um2"]) < float(ctx.row(c)["syn_common_area_datapath_um2"])
                for c in ("lut256", "fold14", "pipe14")) and all(
        float(ctx.row(c)["syn_common_area_datapath_um2"] or 0) == 0 for c in ("rfold14", "rpipe14"))
    header = ["Block (µm²)"] + [f"`{c}`" for c in DEFAULTS_ORDER]
    rows = []
    for col, label in AREA_BLOCKS:
        cells = []
        for c in DEFAULTS_ORDER:
            x = ctx.row(c)[col]
            if not x or (col != "syn_common_ff" and float(x) == 0):
                cells.append("–")
            elif col == "syn_common_ff":
                cells.append(x)
            else:
                cells.append(f"{float(x):,.0f}")
        rows.append([_hdr(label, "results/synth/synth_summary.csv", col)] + cells)
        if col == "syn_common_area_multipliers_um2":
            share = [_f(str(100 * float(ctx.row(c)[col]) / float(ctx.row(c)["syn_common_area_um2"])), ".1f")
                     if ctx.row(c)[col] and float(ctx.row(c)[col]) else "–" for c in DEFAULTS_ORDER]
            rows.append([_hdr("Multipliers' share of the total (%)", "results/synth/synth_summary.csv",
                              "area_dp_products_um2 / area_total_cell_um2")] + share)
    return holds, md_table(header, rows, ["---"] + ["--:"] * len(DEFAULTS_ORDER)), {}


@claim("table.layout", "table", MIXED, "mixed",
       [DESIGNS + ": pnr_achieved_period_ns, pnr_achieved_range_min_ns, pnr_achieved_range_max_ns, "
        "pnr_cell_area_um2, pnr_area_growth_pct, pnr_energy_per_transform_pj, pnr_dynamic_energy_per_transform_pj",
        PNR_CLOCK + ": campaign ladder, limiting_stage_failing_below, limiting_class_failing_below"],
       "every default design has a post-route clock, area and energy")
def _layout_table(ctx):
    lad = _pnr_ladder(ctx)
    cols = ["pnr_achieved_period_ns", "pnr_cell_area_um2", "pnr_energy_per_transform_pj"]
    holds = all(ctx.row(c)[k] for c in DEFAULTS_ORDER for k in cols)
    header = ["Design",
              _hdr("Closes at (ns)", PNR_CLOCK, "achieved_period_ns") + "<br>measured",
              _hdr("Range with tool noise (ns)", PNR_CLOCK, "achieved_range_ns") + "<br>derived",
              _hdr("Gives way first one step below", PNR_CLOCK, "limiting_stage_failing_below") + "<br>measured",
              _hdr("Cell area (µm²)", PNR_CLOCK, "area_std_cells_at_common_um2")
              + f"<br>measured at {ns(ctx.v('lut256', 'pnr_common_period_ns'))}",
              _hdr("Growth over synthesis (%)", PNR_CLOCK, "area_growth_at_common_pct") + "<br>derived",
              _hdr("Energy per transform (pJ)", "results/pnr/power.csv", "energy_per_transform_pj") + "<br>estimate",
              _hdr("of which dynamic (pJ)", "results/pnr/power.csv", "dynamic_energy_per_transform_pj") + "<br>estimate"]
    rows = []
    for c in DEFAULTS_ORDER:
        r = ctx.row(c)
        lo, hi = r["pnr_achieved_range_min_ns"], r["pnr_achieved_range_max_ns"]
        rows.append([f"`{c}`", r["pnr_achieved_period_ns"] or "–", lo if lo == hi else f"{lo} to {hi}",
                     f"{lad[c]['limiting_stage_failing_below']} ({lad[c]['limiting_class_failing_below']})",
                     _f(r["pnr_cell_area_um2"], ",.0f"), r["pnr_area_growth_pct"] or "–",
                     _f(r["pnr_energy_per_transform_pj"], ".1f"), _f(r["pnr_dynamic_energy_per_transform_pj"], ".1f")])
    return holds, md_table(header, rows, ["---", "--:", "--:", "---", "--:", "--:", "--:", "--:"]), {}



@claim("cost.front", "cost", DERIVED, "derived_syn",
       ["results/summary/pareto_time.csv: config, status, time_per_transform_ns, syn_ach_area_um2",
        "results/synth/variation.csv"],
       "only lut256 and rfold8 are not beaten beyond the variation in both time per transform and area; rpipe8 ties "
       "lut256")
def _front(ctx):
    t = ctx.tables["pareto_time"]
    front = [r for r in t if r["status"] == "front"]
    tied = [r for r in t if r["status"] == "tied with the front"]
    by_tie = [r for r in t if r["status"] == "front by a tie"]
    q = [r for r in t if r["status"] not in ("fails the accuracy target", "no run at the common clock")]
    holds = ({r["config"] for r in front} == {"lut256", "rfold8"} and {r["config"] for r in tied} == {"rpipe8"})

    def pt(r):
        return (f"{r['config']} ({ns(ctx.tv(r, 'time_per_transform_ns'))}, "
                f"{area(ctx.tv(r, 'syn_ach_area_um2'))})")
    ties = "; ".join(f"{pt(r)} ties with {names(r['tied_in_both_with'].split())} in both" for r in tied)
    text = (f"The Pareto front of Figure 1: among the {len(q)} configurations that meet the target, each at its own "
            f"achieved clock, no other configuration is better beyond the variation in one of time per transform "
            f"and area while tied or better in the other than {names(pt(r) for r in front)}; {ties}; "
            f"{names(r['config'] for r in by_tie)} lies on the exact front only by a "
            f"difference inside the area variation; the other {len(q) - len(front) - len(tied) - len(by_tie)} are "
            f"beaten beyond it.")
    return holds, text, {}
