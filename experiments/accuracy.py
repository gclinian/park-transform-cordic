"""Accuracy and precision experiment (SPEC.md section 3; docs/DESIGN.md section 7).

    source env.sh
    python -m experiments.accuracy run       # RTL simulation (VCS), writes the measurement files
    python -m experiments.accuracy report    # bounds, diagnosis, cost join, figures, README
    python -m experiments.accuracy           # both

``run`` simulates every configuration of ``params/manifest.json`` that this
track supports (or the names given with ``--configs``) on four stimulus sets with
``rtlsim.run_stream``: the axis sweep, the seeded unit-disk vectors and the
directed saturation set of ``experiments/accuracy_stimulus.py``, and the
configuration's own aimed set of ``experiments/accuracy_aimed.py``.  It checks
every output bit for bit against the integer oracle with
``scoreboard.check_stream`` and measures the RTL outputs against the float64
oracle.  It writes ``accuracy_summary.csv``, ``saturation_summary.csv``, the
axis-sweep archive ``axis_sweep_rtl.npz`` and ``run_record.json``.

``report`` needs no simulator: it reads those files and
``results/synth``, and writes ``prediction_check.csv``,
``error_decomposition.csv``, ``cost_accuracy.csv``,
``lowest_cost_qualifying.csv``, the figures and ``README.md``.

Configurations this track does not measure (:func:`unsupported_reason`): the
rotator cores of docs/DESIGN.md section 9.2, whose error has no derivation
here and which have no coefficient words for the computed bound, the aimed
set and the error decomposition; and rows with UNROLL > 1 (section 9.1),
whose outputs are those of their UNROLL = 1 row.  ``run`` names the manifest
rows it leaves out and refuses them when they are named explicitly.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import platform
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

import rtlsim
import scoreboard
from parkfx import Config, load_manifest

from experiments import accuracy_plots, accuracy_readme
from experiments.accuracy_aimed import AIMED, aimed_set, computed_bound, describe_aimed
from experiments.accuracy_bounds import predicted_bounds
from experiments.accuracy_compare import prediction_row
from experiments.accuracy_cost import common_clock, cost_row, lowest_cost_rows
from experiments.accuracy_diagnosis import TERM_COLUMNS, TERMS, decomposition_row
from experiments.accuracy_files import (read_axis_archive, read_csv, read_json,
                                        write_axis_archive, write_csv, write_json)
from experiments.accuracy_metrics import SetResult, concatenate, error_row, saturation_row
from experiments.accuracy_stimulus import (AXIS_VECTORS, Stimulus, axis_sweep, describe,
                                           saturation_set, unit_disk)

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_FILE = ROOT / "params" / "manifest.json"
DEFAULT_OUT = ROOT / "results" / "accuracy"
SYNTH_DIR = ROOT / "results" / "synth"
MAIN_SETS = ("axis_sweep", "unit_disk", AIMED)     # the vectors of norm <= 1
COMBINED = "combined"
PACKAGES = ("numpy", "matplotlib")

CONFIG_COLUMNS = ["config", "arch", "role", "ARCH", "LUT_BITS", "N_ITER", "stimulus_set",
                  "transactions", "components", "rtl_vs_oracle_mismatches", "latency_errors"]
SUMMARY_COLUMNS = [
    *CONFIG_COLUMNS, "latency_observed", "latency_contract", "accept_interval_observed",
    "ii_contract", "max_input_norm_pu", "clipped_components", "peak_abs_err_pu",
    "peak_abs_err_lsb", "rmse_pu", "target_pu", "meets_target", "worst_stimulus_set",
    "worst_mode", "worst_theta_code", "worst_theta_deg", "worst_x_code", "worst_y_code",
    "worst_component", "worst_ties", "worst_rtl_u_code", "worst_rtl_v_code", "worst_float_u_pu",
    "worst_float_v_pu", "worst_err_pu"]
SATURATION_COLUMNS = [
    *CONFIG_COLUMNS, "min_input_norm_pu", "max_input_norm_pu", "clipped_components",
    "clipped_and_required", "clipped_not_required", "required_not_clipped", "peak_clip_depth_pu",
    "peak_abs_err_unclipped_pu", "unclipped_over_norm_scaled_ub",
    "peak_abs_err_vs_ideal_saturation_pu"]
PREDICTION_COLUMNS = [
    "config", "arch", "role", "engine", "derivation", "predicted_lb_axis_pu", "predicted_ub_pu",
    "predicted_verdict", "computed_bound_pu", "computed_bound_verdict", "measured_peak_axis_pu",
    "measured_peak_disk_pu", "measured_peak_aimed_pu", "measured_peak_combined_pu",
    "measured_verdict", "axis_peak_within_lb_ub", "combined_peak_at_most_ub",
    "combined_peak_at_most_computed_bound", "axis_position_in_window", "lb_edge_predicted",
    "axis_peak_at_lb_edge", "verdict_agrees"]
DECOMPOSITION_COLUMNS = [
    "config", "arch", "role", "engine", "stimulus_set", "measured_peak_pu", "measured_rms_pu",
    *(f"{t}_{c}" for t in TERMS for c in TERM_COLUMNS if c not in ("term_at_worst_pu",
                                                                    "share_at_worst")),
    "half_output_lsb_pu", "dominant_term", "dominant_term_label", "worst_mode",
    "worst_theta_code", "worst_x_code", "worst_y_code", "worst_component", "worst_err_pu",
    *(f"{t}_{c}" for t in TERMS for c in ("term_at_worst_pu", "share_at_worst"))]
COST_COLUMNS = [
    "config", "arch", "role", "measured_peak_pu", "meets_target", "timing_met", "qualifies",
    "area_total_cell_um2", "area_trig_engine_um2", "area_rom_um2", "area_datapath_um2",
    "ff_count", "latency_contract", "latency_observed", "ii_contract", "accept_interval_observed",
    "common_period_ns", "dc_version", "library"]
LOWEST_COST_COLUMNS = [
    "family", "cheapest_qualifying", "area_total_cell_um2", "area_vs_cheapest_family_pct",
    "measured_peak_pu", "latency_contract", "ii_contract", "common_period_ns", "runner_up",
    "runner_up_area_um2", "runner_up_peak_pu", "margin_to_runner_up_um2",
    "margin_to_runner_up_pct", "datapath_spread_um2", "margin_exceeds_datapath_spread",
    "family_points", "family_slope_um2_per_unit", "family_slope_stderr_um2", "family_fit_r2",
    "family_slope_p_value", "family_area_tracks_precision", "cheapest_resolved",
    "qualifying_by_area", "non_qualifying", "not_synthesised"]


# --------------------------------------------------------------------------
# Configurations
# --------------------------------------------------------------------------

def manifest() -> dict:
    return json.loads(MANIFEST_FILE.read_text())


def unsupported_reason(cfg: Config) -> str | None:
    """Why this track does not measure ``cfg``; None when it does."""
    if not cfg.has_datapath:
        return ("rotator core (docs/DESIGN.md 9.2): no derivation of its error, and no "
                "coefficient words for the computed bound, aimed set and decomposition")
    if cfg.unroll != 1:
        stands_for = Config(cfg.arch, lut_bits=cfg.lut_bits, n_iter=cfg.n_iter)
        return f"UNROLL changes no value (docs/DESIGN.md 9.1); {stands_for} stands for it"
    return None


def skipped_configs() -> list[tuple[Config, str]]:
    """(config, reason) of the manifest rows this track leaves out."""
    return [(entry.config, reason) for entry in load_manifest(MANIFEST_FILE)
            if (reason := unsupported_reason(entry.config)) is not None]


def selected_configs(names: list[str] | None) -> list[tuple[Config, str]]:
    """(config, role) in manifest order, without the rows of :func:`skipped_configs`,
    or the named ones (role ``explicit`` when the manifest does not list them);
    naming a configuration this track does not support is an error."""
    entries = load_manifest(MANIFEST_FILE)
    if not names:
        return [(entry.config, entry.role) for entry in entries
                if unsupported_reason(entry.config) is None]
    roles = {entry.config.name: entry.role for entry in entries}
    configs = [Config.from_name(name) for name in names]
    for cfg in configs:
        if (reason := unsupported_reason(cfg)) is not None:
            raise SystemExit(f"accuracy: {cfg} is not supported: {reason}")
    return [(cfg, roles.get(cfg.name, "explicit")) for cfg in configs]


# --------------------------------------------------------------------------
# run: simulate and measure
# --------------------------------------------------------------------------

def simulate(cfg: Config, role: str, stim: Stimulus, sim: str) -> SetResult:
    """One RTL stream of ``stim`` on ``cfg``, checked against the integer oracle."""
    stream = rtlsim.run_stream(cfg, stim.mode, stim.theta, stim.x, stim.y, sim=sim)
    report = scoreboard.check_stream(cfg, stim.mode, stim.theta, stim.x, stim.y, stream)
    return SetResult(cfg, role, stim, stream.u, stream.v, len(report.mismatches),
                     len(report.latency_errors), tuple(np.unique(report.latencies).tolist()),
                     tuple(np.unique(report.intervals).tolist()))


def simulate_aimed(cfg: Config, role: str, sim: str) -> SetResult:
    """The configuration's own aimed set, built and simulated."""
    return simulate(cfg, role, aimed_set(cfg), sim)


def simulate_all(configs: list[tuple[Config, str]], sets: list[Stimulus], sim: str,
                 jobs: int) -> dict[tuple[str, str], SetResult]:
    """Every (configuration, set) stream, the shared ``sets`` and each configuration's
    aimed set, concurrently; keyed by (config name, set name)."""
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = {(cfg.name, stim.name): pool.submit(simulate, cfg, role, stim, sim)
                   for cfg, role in configs for stim in sets}
        futures.update({(cfg.name, AIMED): pool.submit(simulate_aimed, cfg, role, sim)
                        for cfg, role in configs})
        return {key: future.result() for key, future in futures.items()}


def axis_codes(result: SetResult) -> np.ndarray:
    """Axis-sweep outputs as (transaction, component, phase) codes."""
    per_phase = len(AXIS_VECTORS)
    return np.stack([result.u.reshape(-1, per_phase).T, result.v.reshape(-1, per_phase).T], axis=1)


def portable(text: str) -> str:
    """``text`` with the repository's absolute location replaced by ``.``."""
    return text.replace(str(ROOT) + "/", "").replace(str(ROOT), ".")


def compile_command(cfg: Config, sim: str) -> str:
    stamp = rtlsim.build_dir(cfg, sim) / "build.json"
    return portable(" ".join(json.loads(stamp.read_text())["argv"]))


def run_command_template(sim: str) -> str:
    built = Path("build", sim, "<config>", "simv" if sim == "vcs" else "")
    run_dir = Path("<run>")
    argv = rtlsim._run_command(sim, built, rtlsim._plusargs(run_dir / "cmd.txt",
                                                            run_dir / "rsp.txt", None, None),
                               run_dir / "sim.log")
    return " ".join(map(str, argv))


def measurement_command(names: list[str] | None, sim: str) -> str:
    """The command line that reproduces the measurement; ``--out`` and ``--jobs``
    change where and how fast, not what, so they are left out."""
    words = ["python -m experiments.accuracy run"]
    if names:
        words += ["--configs", *names]
    if sim != "vcs":
        words += ["--sim", sim]
    return " ".join(words)


def run_record(configs: list[tuple[Config, str]], results: dict, sim: str, seed: int,
               command: str) -> dict:
    """Tools, exact commands, parameters, seeds, stimulus definitions and scoreboard totals."""
    sources = [*rtlsim.rtl_sources(), rtlsim.TESTBENCH]
    return {
        "experiment": "accuracy and precision, SPEC.md section 3",
        "command": command,
        "simulator": rtlsim.simulator_version(sim),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "packages": {name: importlib.metadata.version(name) for name in PACKAGES},
        "compile_commands": {cfg.name: compile_command(cfg, sim) for cfg, _ in configs},
        "run_command": run_command_template(sim),
        "run_directory": "<run> = a fresh directory under build/run/, removed after the run",
        "parameter_sets": {cfg.name: cfg.defines for cfg, _ in configs},
        "roles": {cfg.name: role for cfg, role in configs},
        "seeds": {"unit_disk": seed},
        "stimulus_sets": {**describe(), AIMED: describe_aimed()},
        "sources_sha256": {portable(str(p)): hashlib.sha256(p.read_bytes()).hexdigest()
                           for p in sources},
        "scoreboard": [{"config": r.cfg.name, "stimulus_set": r.stimulus.name,
                        "transactions": len(r.stimulus), "mismatches": r.mismatches,
                        "latency_errors": r.latency_errors,
                        "latency_observed": list(r.latencies),
                        "accept_interval_observed": list(r.intervals)}
                       for r in results.values()],
    }


def write_measurements(out: Path, configs: list[tuple[Config, str]],
                       results: dict[tuple[str, str], SetResult], target: float,
                       record: dict) -> None:
    """The measurement files of ``run`` from the simulated (configuration, set) results."""
    main_rows, sat_rows, archive = [], [], {}
    for cfg, _ in configs:
        parts = [results[(cfg.name, name)] for name in MAIN_SETS]
        for part in [*parts, concatenate(COMBINED, parts)]:
            main_rows.append(error_row(part, target))
        sat_rows.append(saturation_row(results[(cfg.name, "saturation")], predicted_bounds(cfg)))
        archive[cfg.name] = axis_codes(results[(cfg.name, "axis_sweep")])
    out.mkdir(parents=True, exist_ok=True)
    write_csv(out / "accuracy_summary.csv", main_rows, SUMMARY_COLUMNS)
    write_csv(out / "saturation_summary.csv", sat_rows, SATURATION_COLUMNS)
    write_axis_archive(out / "axis_sweep_rtl.npz", archive, AXIS_VECTORS)
    write_json(out / "run_record.json", record)


def run(out: Path, names: list[str] | None, sim: str, jobs: int) -> None:
    configs = selected_configs(names)
    if not names:
        for cfg, reason in skipped_configs():
            print(f"run: {cfg} not measured: {reason}")
    info = manifest()
    seed, target = info["seeds"]["unit_disk"], info["accuracy_target_pu"]
    sets = [axis_sweep(), unit_disk(seed), saturation_set()]
    results = simulate_all(configs, sets, sim, jobs)
    write_measurements(out, configs, results, target,
                       run_record(configs, results, sim, seed, measurement_command(names, sim)))
    failures = sum(r.mismatches + r.latency_errors for r in results.values())
    print(f"run: {len(configs)} configurations x {len(sets) + 1} stimulus sets, "
          f"{sum(len(r.stimulus) for r in results.values())} RTL transactions, "
          f"{failures} scoreboard failures -> {portable(str(out))}/")


# --------------------------------------------------------------------------
# report: everything derived from the measurement files
# --------------------------------------------------------------------------

def axis_results(out: Path, roles: dict[str, str]) -> list[tuple[Config, str, Stimulus,
                                                                  np.ndarray, np.ndarray]]:
    """(config, role, axis stimulus, u, v) of every configuration in the archive."""
    vectors, codes = read_axis_archive(out / "axis_sweep_rtl.npz")
    if vectors != [tuple(v) for v in AXIS_VECTORS]:
        raise ValueError(f"archive axis vectors {vectors} differ from {AXIS_VECTORS}")
    stim = axis_sweep()
    return [(Config.from_name(name), roles[name], stim, c[:, 0, :].T.ravel(), c[:, 1, :].T.ravel())
            for name, c in codes.items()]


def summary_by_set(summary: list[dict]) -> dict[str, dict[str, dict]]:
    """config -> stimulus set -> row."""
    table: dict[str, dict[str, dict]] = {}
    for row in summary:
        table.setdefault(row["config"], {})[row["stimulus_set"]] = row
    return table


def report(out: Path, synth_dir: Path) -> None:
    target = manifest()["accuracy_target_pu"]
    summary = read_csv(out / "accuracy_summary.csv")
    by_set = summary_by_set(summary)
    roles = {name: sets[COMBINED]["role"] for name, sets in by_set.items()}
    configs = [Config.from_name(name) for name in by_set]

    predictions = [prediction_row(cfg, roles[cfg.name],
                                  {k: float(v["peak_abs_err_pu"]) for k, v in by_set[cfg.name].items()},
                                  target, computed_bound(cfg)) for cfg in configs]
    axis = axis_results(out, roles)
    decomposition = [decomposition_row(*item) for item in axis]
    period, synth = common_clock(synth_dir)
    costs = [cost_row(cfg, by_set[cfg.name][COMBINED], synth.get(cfg.name), period)
             for cfg in configs]
    lowest = lowest_cost_rows(costs, synth)

    write_csv(out / "prediction_check.csv", predictions, PREDICTION_COLUMNS)
    write_csv(out / "error_decomposition.csv", decomposition, DECOMPOSITION_COLUMNS)
    write_csv(out / "cost_accuracy.csv", costs, COST_COLUMNS)
    write_csv(out / "lowest_cost_qualifying.csv", lowest, LOWEST_COST_COLUMNS)
    figures = accuracy_plots.draw_all(out, summary, predictions, decomposition, costs, lowest,
                                      axis, manifest()["defaults"], target)
    accuracy_readme.write(out, read_json(out / "run_record.json"), target, summary,
                          read_csv(out / "saturation_summary.csv"), predictions, decomposition,
                          costs, lowest, figures, axis)
    print(f"report: {len(configs)} configurations, {len(figures)} figures -> "
          f"{portable(str(out))}/")


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------

def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m experiments.accuracy",
                                     description=__doc__.split("\n\n")[0])
    parser.add_argument("step", nargs="?", choices=("run", "report", "all"), default="all")
    parser.add_argument("--configs", nargs="+", metavar="NAME",
                        help="configuration names (default: every manifest configuration)")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT,
                        help="result directory (default results/accuracy)")
    parser.add_argument("--synth", type=Path, default=SYNTH_DIR,
                        help="synthesis results to join (default results/synth)")
    parser.add_argument("--sim", choices=rtlsim.SIMULATORS, default="vcs")
    parser.add_argument("--jobs", type=int, default=24, help="concurrent simulator runs")
    return parser.parse_args(argv)


def main(argv: list[str]) -> None:
    args = parse_args(argv)
    if args.step in ("run", "all"):
        run(args.out, args.configs, args.sim, args.jobs)
    if args.step in ("report", "all"):
        report(args.out, args.synth)


if __name__ == "__main__":
    main(sys.argv[1:])
