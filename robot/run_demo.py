"""Robot demonstration, simulation step: closed-loop runs, then the report step.

    python -m robot.run_demo                       float reference + params demo.default_configs on
                                                   ModelPark, written to build/robot-model
    python -m robot.run_demo --backend rtl         the same configurations on the live RTL simulator,
                                                   written to results/robot
    python -m robot.run_demo --backend rtl --configs lut256 fold14 pipe14 rfold14 rpipe14 \\
                             --animate lut256 rfold14                    (what `make demo` runs)
    python -m robot.run_demo --configs fold10 pipe16 --no-render --out build/robot

What one invocation simulates, in order:

1. the float reference run (FloatPark), twice, to check regeneration;
2. each configuration on the chosen backend, twice (a fresh backend, and for
   ``rtl`` a fresh simulator process, per run); with ``--backend rtl`` also the
   ModelPark run of the same configuration, compared tick for tick on the
   full-precision traces, and the simulator's event log of the first run
   replayed by the regression's scoreboard;
3. the fault-injection run (returned stationary voltages forced to zero) of
   every configuration in ``--fault-configs`` (default: all of ``--configs``);
4. the step-halving convergence check of the RK4 integration (float model);
5. the tuning record (gain derivation, loop analysis, float-run headroom,
   limiter exercise), written to ``tuning.json``.

It writes the traces, ``tuning.json`` and ``simulation_record.json`` (what the
report step needs and cannot recompute: regeneration, RTL against model,
scoreboard, step-halving, simulator version, SHA-256 of every trace, of the
parameters, of the RTL, testbench and integer model), then runs the report
step (:mod:`robot.report`), which computes every metric, table, figure and
animation from those files and ``results/synth`` alone; ``python -m
robot.report`` repeats it without simulating.  Finally every ``trace_*.csv``,
``arm_*.mp4``, ``arm_*.gif``, ``summary.png`` and ``cores.png`` in ``--out``
that this invocation did not write is deleted, so the directory never mixes
runs.

Outputs go to ``--out``: by default ``results/robot`` for ``--backend rtl`` and
``build/robot-<backend>`` otherwise.  ``results/robot`` holds the committed runs
with the RTL in the loop, so a run on another backend is refused there (it
would replace the RTL traces and animations).  The exit status is 0 only
when every check passed, every fault run failed the lift as intended and, for
``--backend rtl``, every RTL trace matched its ModelPark trace.
"""
from __future__ import annotations

import argparse
import json
import math
import platform
import sys
import time
from importlib import metadata
from pathlib import Path

from . import checks, report, synth_inputs
from .backends import BACKEND_KINDS, FloatPark, ZeroVoltageFault, make_backend
from .loop import run_closed_loop
from .params import REPO_ROOT, RobotParams, load_params, with_substeps
from .trace import Trace
from .tuning import tuning_record

# Sub-step counts compared with twice as many; the configured count is always added.
CONVERGENCE_SUBSTEPS = (1, 2, 5, 10)

# Outputs whose names depend on the run (configuration, backend, rendering);
# metrics.json, metrics.md, README.md, cores.csv, core_pairs.csv, tuning.json
# and simulation_record.json are rewritten by every invocation.
RUN_OUTPUT_PATTERNS = ("trace_*.csv", "arm_*.mp4", "arm_*.gif", "summary.png", "cores.png")
DEFAULT_OUT = REPO_ROOT / "results" / "robot"
# Only runs with the RTL in the loop may write DEFAULT_OUT.
RESULTS_BACKEND = "rtl"
_display_path = report.display_path
MODEL_SOURCES = REPO_ROOT / "model" / "parkfx"
TESTBENCH = Path("tb") / "tb_park_core.sv"


def default_out(backend: str) -> Path:
    """Output directory of a run without ``--out``."""
    return DEFAULT_OUT if backend == RESULTS_BACKEND else REPO_ROOT / "build" / f"robot-{backend}"


def out_refusal(backend: str, out: Path) -> str | None:
    """Why ``out`` may not receive a run on ``backend`` (None when it may)."""
    if backend != RESULTS_BACKEND and out.resolve() == DEFAULT_OUT.resolve():
        return (f"{_display_path(DEFAULT_OUT)} holds the runs with the RTL in the loop; a run on the "
                f"{backend} backend would replace their traces and animations. Write it elsewhere "
                f"(default {_display_path(default_out(backend))}).")
    return None


def remove_stale_outputs(out: Path, written: set[str]) -> list[str]:
    """Delete the files in ``out`` that match :data:`RUN_OUTPUT_PATTERNS` but are
    not named in ``written``; return their names."""
    return report.remove_stale(out, RUN_OUTPUT_PATTERNS, written)


def _quantised_backend(params: RobotParams, kind: str, config: str):
    return lambda: make_backend(kind, config, params.drive.current_base_a, params.drive.voltage_base_v)


def _run_twice(params: RobotParams, make, run: str, duration_s: float | None = None):
    """Two independent runs; return the first, the regeneration check, the first
    backend's scoreboard record (None without a simulator) and the wall time
    of the first run."""
    traces, boards, walls = [], [], []
    for _ in range(2):
        start = time.monotonic()
        with make() as backend:
            traces.append(run_closed_loop(params, backend, run, duration_s))
        boards.append(getattr(backend, "scoreboard", None))
        walls.append(time.monotonic() - start)
    return traces[0], checks.check_regeneration(*traces), boards[0], walls[0]


def _trace_entry(trace: Trace, path: Path, sha: str) -> dict:
    return {"run": trace.run, "config": trace.config, "backend": trace.backend,
            "trace_file": path.name, "trace_csv": _display_path(path), "trace_sha256": sha,
            "ticks": len(trace), "seq_source": trace.seq_source}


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


def _versions(backend: str) -> dict:
    versions = {"python": platform.python_version()}
    for pkg in ("numpy", "matplotlib", "pillow", "imageio-ffmpeg"):
        versions[pkg] = metadata.version(pkg)
    if backend == "rtl":
        import rtlsim
        versions["simulator"] = "Synopsys " + rtlsim.simulator_version("vcs")
    return versions


def _source_hashes(backend: str) -> dict:
    """SHA-256 of the integer model and, for RTL runs, of the RTL and testbench."""
    hashes = {"model_sha256": {_display_path(p): synth_inputs.sha256_file(p)
                               for p in sorted(MODEL_SOURCES.glob("*.py"))}}
    if backend == "rtl":
        hashes["rtl_sha256"] = synth_inputs.rtl_hashes()
        hashes["testbench_sha256"] = {str(TESTBENCH): synth_inputs.sha256_file(REPO_ROOT / TESTBENCH)}
    else:
        hashes["rtl_sha256"] = None
        hashes["testbench_sha256"] = None
    return hashes


def command_line(args: argparse.Namespace) -> str:
    """The invocation in explicit form (defaults spelled out, ``--out`` as a
    repository path), so that records name no site path."""
    parts = ["python -m robot.run_demo", "--backend", args.backend, "--configs", *args.configs,
             "--animate", *args.animate, "--fault-configs", *args.fault_configs]
    if args.out.resolve() != DEFAULT_OUT.resolve():
        parts += ["--out", _display_path(args.out)]
    if not args.render:
        parts.append("--no-render")
    return " ".join(parts)


def simulate(params: RobotParams, args: argparse.Namespace, log) -> tuple[dict, set[str]]:
    """Run every closed loop, write the traces and tuning.json; return the
    simulation record and the names of the files written."""
    out, kind = args.out, args.backend
    written: set[str] = set()

    def write(trace: Trace) -> dict:
        path = out / f"trace_{trace.run}.csv"
        written.add(path.name)
        return _trace_entry(trace, path, trace.write_csv(path))

    log("float reference run")
    reference, regen, _, wall = _run_twice(params, FloatPark, "float")
    runs = [write(reference) | {"regenerates_identically": regen, "scoreboard": None, "wall_s": round(wall, 1)}]

    comparisons = []
    for config in args.configs:
        name = f"{config}_{kind}"
        log(f"{name} run")
        trace, regen, board, wall = _run_twice(params, _quantised_backend(params, kind, config), name)
        runs.append(write(trace) | {"regenerates_identically": regen, "scoreboard": board,
                                    "wall_s": round(wall, 1)})
        if kind == "rtl":
            with _quantised_backend(params, "model", config)() as model:
                model_trace = run_closed_loop(params, model, f"{config}_model")
            comparisons.append({"config": config} | checks.compare_traces(trace, model_trace))

    faults = []
    for config in args.fault_configs:
        log(f"fault-injection run ({config}, {kind})")
        start = time.monotonic()
        with ZeroVoltageFault(_quantised_backend(params, kind, config)()) as backend:
            trace = run_closed_loop(params, backend, f"fault_{config}_{kind}", params.fault_duration_s)
        faults.append(write(trace) | {"duration_s": params.fault_duration_s,
                                      "scoreboard": backend.scoreboard,
                                      "wall_s": round(time.monotonic() - start, 1)})

    log("RK4 step-halving check")
    convergence = _convergence_record(params, reference)
    log("tuning record and limiter exercise")
    tuning_path = out / report.TUNING_NAME
    tuning_path.write_text(json.dumps(tuning_record(params, reference), indent=2) + "\n")

    record = {
        "description": ("Written by the simulation step of the robot demonstration (robot.run_demo). "
                        "The report step (robot.report) builds every metric, table, figure and "
                        "animation of this directory from this record, the traces it names and "
                        "results/synth, without simulating."),
        "command": command_line(args),
        "backend": kind,
        "configs": list(args.configs),
        "animate": list(args.animate),
        "fault_configs": list(args.fault_configs),
        "params_file": _display_path(params.source),
        "params_sha256": synth_inputs.sha256_file(params.source),
        "versions": _versions(kind),
        **_source_hashes(kind),
        "runs": runs,
        "rtl_vs_model": comparisons,
        "fault_runs": faults,
        "convergence": convergence,
        "tuning_json": _display_path(tuning_path),
        "tuning_sha256": synth_inputs.sha256_file(tuning_path),
    }
    (out / report.RECORD_NAME).write_text(json.dumps(record, indent=2) + "\n")
    return record, written


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(prog="python -m robot.run_demo", description=__doc__.split("\n\n")[0])
    parser.add_argument("--configs", nargs="+", metavar="NAME",
                        help="core configurations to run (default: params/robot.json demo.default_configs)")
    parser.add_argument("--backend", choices=BACKEND_KINDS, default="model",
                        help="transform backend for the non-float runs (default: model)")
    parser.add_argument("--out", type=Path, default=None,
                        help="output directory (default: results/robot for --backend rtl, "
                             "build/robot-<backend> otherwise; results/robot accepts only rtl runs); "
                             "trace_*.csv, arm_*.mp4, arm_*.gif, summary.png and cores.png files in "
                             "it that this run does not write are deleted")
    parser.add_argument("--render", action=argparse.BooleanOptionalAction, default=True,
                        help="render the figures and the animations (default: on)")
    parser.add_argument("--animate", nargs="+", metavar="NAME",
                        help="configurations shown in an animation each (default: demo.animation_config)")
    parser.add_argument("--fault-configs", nargs="+", metavar="NAME",
                        help="configurations of the fault-injection runs (default: every --configs entry)")
    args = parser.parse_args(argv)
    args.out = default_out(args.backend) if args.out is None else args.out
    refusal = out_refusal(args.backend, args.out)
    if refusal:
        parser.error(refusal)

    params = load_params()
    args.configs = list(dict.fromkeys(args.configs or params.default_configs))
    args.animate = list(dict.fromkeys(args.animate or [params.animation_config]))
    args.fault_configs = list(dict.fromkeys(args.fault_configs or args.configs))
    if args.render:
        missing = [c for c in args.animate if c not in args.configs]
        if missing:
            parser.error(f"--animate {' '.join(missing)} is not among the configurations run: {args.configs}")
    else:
        args.animate = [c for c in args.animate if c in args.configs]
    args.out.mkdir(parents=True, exist_ok=True)

    def log(msg: str) -> None:
        print(msg, flush=True)

    _, written = simulate(params, args, log)
    report_argv = [] if args.out.resolve() == DEFAULT_OUT.resolve() else ["--out", _display_path(args.out)]
    if not args.render:
        report_argv.append("--no-render")
    status, report_written = report.report(args.out, args.render, report_argv, log)
    for name in remove_stale_outputs(args.out, written | report_written):
        log(f"removed {name} (not written by this run)")
    return status


if __name__ == "__main__":
    sys.exit(main())
