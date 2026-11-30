"""Robot demonstration: closed-loop runs, pre-render checks, metrics, rendering.

    python -m robot.run_demo                       float reference + lut256, fold14, pipe14 on ModelPark
    python -m robot.run_demo --backend rtl         the same configurations on the live RTL simulator
    python -m robot.run_demo --configs fold10 pipe16 --no-render
    python -m robot.run_demo --animate fold14 --out build/robot

What one invocation does, in order:

1. the float reference run (FloatPark), twice, to check regeneration;
2. each configuration on the chosen backend, twice (a fresh backend, and for
   ``rtl`` a fresh simulator process, per run); with ``--backend rtl`` also the
   ModelPark run of the same configuration, compared tick for tick;
3. the fault-injection run (returned stationary voltages forced to zero);
4. the step-halving convergence check of the RK4 integration (float model);
5. the tuning record (gain derivation, loop analysis, float-run headroom,
   limiter exercise);
6. if every pre-render check passed and rendering is enabled: summary.png and
   the arm animation (MP4 + GIF) of the chosen configuration;
7. metrics.json and metrics.md; then every ``trace_*.csv``, ``arm_*.mp4``,
   ``arm_*.gif`` and ``summary.png`` in ``--out`` that this invocation did not
   write is deleted, so the directory never mixes runs (for example ModelPark
   traces left beside RTL traces, or a figure from before ``--no-render``).

Outputs go to ``--out`` (default ``results/robot``).  The exit status is 0 only
when every check passed, the fault run failed the lift as intended and, for
``--backend rtl``, every RTL trace matched its ModelPark trace.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import sys
from importlib import metadata
from pathlib import Path

from . import checks
from .backends import BACKEND_KINDS, FloatPark, ZeroVoltageFault, make_backend
from .loop import run_closed_loop
from .params import REPO_ROOT, RobotParams, load_params, with_substeps
from .trace import FORMAT_DESCRIPTION, SCHEMA, Trace
from .tuning import tuning_record

# Sub-step counts compared with twice as many; the configured count is always added.
CONVERGENCE_SUBSTEPS = (1, 2, 5, 10)

# Outputs whose names depend on the run (configuration, backend, rendering);
# metrics.json, metrics.md and tuning.json are rewritten by every invocation.
RUN_OUTPUT_PATTERNS = ("trace_*.csv", "arm_*.mp4", "arm_*.gif", "summary.png")


def remove_stale_outputs(out: Path, written: set[str]) -> list[str]:
    """Delete the files in ``out`` that match :data:`RUN_OUTPUT_PATTERNS` but are
    not named in ``written``; return their names."""
    stale = sorted({p.name for pattern in RUN_OUTPUT_PATTERNS for p in out.glob(pattern)} - written)
    for name in stale:
        (out / name).unlink()
    return stale


def _display_path(path: Path) -> str:
    """Repository-relative path for the records (never an absolute site path)."""
    try:
        return str(path.resolve().relative_to(REPO_ROOT))
    except ValueError:
        return path.name


def _run_twice(params: RobotParams, make, run: str, duration_s: float | None = None):
    """Two independent runs; return the first and the regeneration check."""
    traces = []
    for _ in range(2):
        with make() as backend:
            traces.append(run_closed_loop(params, backend, run, duration_s))
    return traces[0], checks.check_regeneration(*traces)


def _quantised_backend(params: RobotParams, kind: str, config: str):
    return lambda: make_backend(kind, config, params.drive.current_base_a, params.drive.voltage_base_v)


def _run_record(params: RobotParams, trace: Trace, csv_path: Path, sha: str, regeneration: dict,
                reference: Trace | None) -> dict:
    record = {
        "run": trace.run, "config": trace.config, "backend": trace.backend,
        "trace_csv": _display_path(csv_path), "trace_sha256": sha, "ticks": len(trace),
        "measured": checks.tracking_metrics(trace) | {
            "deviation_from_float": None if reference is None else checks.deviation_from(trace, reference),
            "current_limit_active_ticks": int(trace["iq_ref_limited"].sum()),
            "voltage_limit_active_ticks": int(trace["v_limited"].sum()),
        },
        "checks": {
            "two_transactions_per_tick": checks.check_transactions(trace),
            "finite": checks.check_finite(trace),
            "follows_command": checks.check_follows_command(params, trace),
            "regenerates_identically": regeneration,
        },
    }
    if trace.has_transactions:
        record["measured"]["quantisation_clip_ticks"] = {
            "forward_input": int(trace["fwd_input_clip"].sum()),
            "inverse_input": int(trace["inv_input_clip"].sum())}
        record["cycles"] = checks.cycle_metrics(trace) | {
            "source": ("measured in RTL simulation" if trace.backend == "rtl" else
                       "synthesised by ModelPark from the design latency (not a measurement)")}
        record["budget"] = checks.budget_metrics(params, trace)
    record["checks_passed"] = all(c["passed"] is not False for c in record["checks"].values())
    return record


def _fault_record(params: RobotParams, kind: str, path: Path) -> dict:
    config = params.fault_config
    make = _quantised_backend(params, kind, config)
    with ZeroVoltageFault(make()) as backend:
        trace = run_closed_loop(params, backend, f"fault_{config}_{kind}", params.fault_duration_s)
    sha = trace.write_csv(path)
    follows = checks.check_follows_command(params, trace)
    transactions = checks.check_transactions(trace)
    finite = checks.check_finite(trace)
    lift_failed = follows["lift_completed"] is False
    return {
        "run": trace.run, "config": config, "backend": kind, "duration_s": params.fault_duration_s,
        "injection": "stationary voltages returned by the inverse transform replaced by zero",
        "trace_csv": _display_path(path), "trace_sha256": sha,
        "measured": {
            "max_angle_deg": math.degrees(float(trace["theta_rad"].max())),
            "lift_window_max_error_deg": follows.get("lift_window_max_error_deg"),
            "final_angle_deg": math.degrees(float(trace["theta_rad"][-1])),
            "current_limit_active_ticks": int(trace["iq_ref_limited"].sum()),
            "voltage_limit_active_ticks": int(trace["v_limited"].sum()),
        },
        "criterion": follows,
        "two_transactions_per_tick": transactions,
        "finite": finite,
        "lift_completed": follows["lift_completed"],
        "passed": lift_failed and transactions["passed"] and finite["passed"],
    }


def _convergence_record(params: RobotParams, reference: Trace) -> dict:
    """Step-halving: each sub-step count N against 2N on the float loop."""
    runs = {params.timing.substeps: reference}

    def run_with(n: int) -> Trace:
        if n not in runs:
            with FloatPark() as backend:
                runs[n] = run_closed_loop(with_substeps(params, n), backend, f"float_rk4_{n}")
        return runs[n]

    ts = params.timing.period_s
    rows = []
    for n in sorted(set(CONVERGENCE_SUBSTEPS) | {params.timing.substeps}):
        coarse, fine = run_with(n), run_with(2 * n)
        rows.append({
            "substeps": n, "rk4_step_s": ts / n, "compared_with_substeps": 2 * n,
            "theta_peak_diff_deg": math.degrees(float(abs(coarse["theta_rad"] - fine["theta_rad"]).max())),
            "omega_peak_diff_rad_s": float(abs(coarse["omega_rad_s"] - fine["omega_rad_s"]).max()),
            "iq_peak_diff_a": float(abs(coarse["iq_true_a"] - fine["iq_true_a"]).max()),
        })
    used = next(r for r in rows if r["substeps"] == params.timing.substeps)
    limit = math.degrees(params.criteria.convergence_theta_peak_rad)
    return {"substeps_used": params.timing.substeps, "rk4_step_s": ts / params.timing.substeps,
            "step_halving": rows, "criterion_theta_peak_diff_deg": limit,
            "passed": used["theta_peak_diff_deg"] <= limit}


def _provenance(params: RobotParams, argv: list[str]) -> dict:
    versions = {"python": platform.python_version()}
    for pkg in ("numpy", "matplotlib", "pillow", "imageio-ffmpeg"):
        versions[pkg] = metadata.version(pkg)
    return {
        "command": " ".join(["python -m robot.run_demo", *argv]),
        "params_file": _display_path(params.source),
        "params_sha256": hashlib.sha256(params.source.read_bytes()).hexdigest(),
        "versions": versions,
    }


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
        "clock_assumptions": [{k: v for k, v in vars(c).items() if v is not None} for c in params.clocks],
    }


# --------------------------------------------------------------------------
# Markdown table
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
           f"Generated by `{metrics['provenance']['command']}` from "
           f"`{metrics['provenance']['params_file']}`. Every number below is copied from "
           "`metrics.json` in this directory. \"Measured\" means measured on the simulated "
           "closed loop; cycle counts are labelled with their source.", "",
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
            "| Return window max err. (deg) | Regenerates bit-identically |",
            "|---|---|---|---|---|---|---|"]
    for r in runs:
        c = r["checks"]
        f = c["follows_command"]
        out.append(f"| {r['run']} | {_check_cell(c['two_transactions_per_tick'])} "
                   f"| {_check_cell(c['finite'])} | {_check_cell(f)} "
                   f"| {_fmt(f.get('lift_window_max_error_deg'))} "
                   f"| {_fmt(f.get('return_window_max_error_deg'))} "
                   f"| {_check_cell(c['regenerates_identically'])} |")
    for source in dict.fromkeys(r["checks"]["two_transactions_per_tick"]["seq_source"]
                                for r in runs if r["checks"]["two_transactions_per_tick"]["passed"] is not None):
        out += ["", f"Transaction ids: {source}."]
    out += ["", f"Criteria (targets): peak tracking error <= {_fmt(crit['peak_tracking_error_deg'])} deg; "
            f"lift completed = within {_fmt(crit['lift_tolerance_deg'])} deg of the lift angle for all "
            f"t in [{crit['lift_window_s'][0]}, {crit['lift_window_s'][1]}) s; return completed = within "
            f"{_fmt(crit['return_tolerance_deg'])} deg of 0 for all t in "
            f"[{crit['return_window_s'][0]}, {crit['return_window_s'][1]}) s.", "",
            "## RTL cycles and the one-tick transform budget", "",
            f"Budget per tick: {_fmt(metrics['policy']['transform_budget_s'])} s. Cycles per tick = "
            "forward latency + inverse latency; software controller time, the turnaround between the "
            "two dependent transactions and transfer time are excluded. The achieved post-synthesis "
            "clock of a configuration is the highest frequency among its rows of the synthesis summary "
            "that met timing.", "",
            "| Run | Cycles per tick | Cycle source | Clock | Clock kind | Clock (MHz) "
            "| Budget (cycles) | Missed ticks | Slowest clock meeting budget (kHz) |",
            "|---|---|---|---|---|---|---|---|---|"]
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
            out.append(f"| {r['run']} | {span} | {source} | {clk['clock']} | {clk['kind']} | {freq} "
                       f"| {_fmt(clk['budget_cycles'], 6)} | {_fmt(clk['missed_ticks'])} "
                       f"| {_fmt(r['budget']['slowest_clock_meeting_budget_hz'] / 1e3)} |")
    clip = [(r["run"], r["measured"]["quantisation_clip_ticks"]) for r in runs
            if "quantisation_clip_ticks" in r["measured"]]
    out += ["", "Quantisation clipping (ticks with a saturated input code): "
            + "; ".join(f"{name} forward {c['forward_input']}, inverse {c['inverse_input']}" for name, c in clip)
            + "."]

    fault = metrics["fault_injection"]
    fm = fault["measured"]
    out += ["", "## Fault injection (returned stationary voltages forced to zero)", "",
            "| Run | Duration (s) | Max angle (deg) | Lift window max err. (deg) | Lift completed "
            "| Two transactions per tick | Expected outcome met |",
            "|---|---|---|---|---|---|---|",
            f"| {fault['run']} | {fault['duration_s']} | {_fmt(fm['max_angle_deg'])} "
            f"| {_fmt(fm['lift_window_max_error_deg'])} | {'yes' if fault['lift_completed'] else 'no'} "
            f"| {_check_cell(fault['two_transactions_per_tick'])} | {_fmt(fault['passed'])} |"]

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
                "columns identical after subtracting one constant start offset.", "",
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

def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(prog="python -m robot.run_demo", description=__doc__.split("\n\n")[0])
    parser.add_argument("--configs", nargs="+", metavar="NAME",
                        help="core configurations to run (default: params/robot.json demo.default_configs)")
    parser.add_argument("--backend", choices=BACKEND_KINDS, default="model",
                        help="transform backend for the non-float runs (default: model)")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "results" / "robot",
                        help="output directory (default: results/robot); trace_*.csv, arm_*.mp4, "
                             "arm_*.gif and summary.png files in it that this run does not write "
                             "are deleted")
    parser.add_argument("--render", action=argparse.BooleanOptionalAction, default=True,
                        help="render the summary figure and the animation (default: on)")
    parser.add_argument("--animate", metavar="NAME",
                        help="configuration shown in the animation (default: demo.animation_config)")
    args = parser.parse_args(argv)

    params = load_params()
    configs = list(args.configs or params.default_configs)
    animate = args.animate or params.animation_config
    if args.render and animate not in configs:
        parser.error(f"--animate {animate} is not among the configurations run: {configs}")
    out = args.out
    out.mkdir(parents=True, exist_ok=True)

    def log(msg: str) -> None:
        print(msg, flush=True)

    written = set()     # names of the run-dependent outputs this invocation writes

    log("float reference run")
    reference, regen = _run_twice(params, FloatPark, "float")
    path = out / "trace_float.csv"
    records = [_run_record(params, reference, path, reference.write_csv(path), regen, None)]
    written.add(path.name)

    traces, comparisons = {}, []
    for config in configs:
        name = f"{config}_{args.backend}"
        log(f"{name} run")
        trace, regen = _run_twice(params, _quantised_backend(params, args.backend, config), name)
        path = out / f"trace_{name}.csv"
        records.append(_run_record(params, trace, path, trace.write_csv(path), regen, reference))
        written.add(path.name)
        traces[config] = trace
        if args.backend == "rtl":
            with _quantised_backend(params, "model", config)() as model:
                model_trace = run_closed_loop(params, model, f"{config}_model")
            comparisons.append({"config": config} | checks.compare_traces(trace, model_trace))

    log(f"fault-injection run ({params.fault_config}, {args.backend})")
    path = out / f"trace_fault_{params.fault_config}_{args.backend}.csv"
    fault = _fault_record(params, args.backend, path)
    written.add(path.name)
    log("RK4 step-halving check")
    convergence = _convergence_record(params, reference)

    log("tuning record and limiter exercise")
    tuning = tuning_record(params, reference)
    (out / "tuning.json").write_text(json.dumps(tuning, indent=2) + "\n")

    c = params.criteria
    all_passed = (all(r["checks_passed"] for r in records) and fault["passed"]
                  and convergence["passed"] and all(cmp["passed"] for cmp in comparisons))
    metrics = {
        "provenance": _provenance(params, argv),
        "policy": _policy(params),
        "criteria": {
            "peak_tracking_error_deg": math.degrees(c.peak_tracking_error_rad),
            "lift_window_s": list(c.lift_window_s), "lift_tolerance_deg": math.degrees(c.lift_tolerance_rad),
            "return_window_s": list(c.return_window_s),
            "return_tolerance_deg": math.degrees(c.return_tolerance_rad),
            "model_deviation_theta_peak_deg": math.degrees(c.model_theta_peak_rad),
            "model_deviation_iq_peak_a": c.model_iq_peak_a,
        },
        "runs": records,
        "fault_injection": fault,
        "convergence": convergence,
        "rtl_vs_model": comparisons,
        "all_checks_passed": all_passed,
    }

    if args.render and all_passed:
        from .render import render_animation, render_summary
        log("rendering summary figure and animation")
        render_summary(out / "summary.png", reference, list(traces.values()), params)
        stem = f"arm_{animate}_{args.backend}"
        metrics["animation"] = render_animation(out / f"{stem}.mp4", out / f"{stem}.gif",
                                                traces[animate], reference, params) | {
            "mp4": _display_path(out / f"{stem}.mp4"), "gif": _display_path(out / f"{stem}.gif"),
            "summary_png": _display_path(out / "summary.png")}
        written |= {"summary.png", f"{stem}.mp4", f"{stem}.gif"}
    elif args.render:
        log("pre-render checks failed: nothing rendered")

    (out / "metrics.json").write_text(json.dumps(metrics, indent=2) + "\n")
    (out / "metrics.md").write_text(metrics_markdown(metrics, tuning))
    for name in remove_stale_outputs(out, written):
        log(f"removed {name} (not written by this run)")
    log(f"all checks passed: {all_passed}; results in {_display_path(out)}")
    return 0 if all_passed else 1


if __name__ == "__main__":
    sys.exit(main())
