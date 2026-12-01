"""Accuracy and precision experiment (SPEC.md section 3; docs/DESIGN.md sections 7 and 9).

    source env.sh
    python -m experiments.accuracy run          # RTL simulation (VCS), writes the measurement files
    python -m experiments.accuracy wordlength   # model study of word length against error
    python -m experiments.accuracy report       # bounds, diagnosis, cost join, figures, README
    python -m experiments.accuracy              # all three

``run`` simulates every UNROLL = 1 configuration of ``params/manifest.json``
(or the names given with ``--configs``), all five architectures, on four
stimulus sets with ``rtlsim.run_stream``: the axis sweep, the seeded unit-disk
vectors and the directed saturation set of ``experiments/accuracy_stimulus.py``,
the configuration's own aimed set of ``experiments/accuracy_aimed.py`` and, for a
coefficient CORDIC or rotator with a counterpart of the other family at the
same N, that counterpart's aimed set (``aimed_cross``), so that the two
families at equal N run identical vectors.  It checks every output bit for bit
against the integer oracle of the configuration's architecture with
``scoreboard.check_stream`` and measures the RTL outputs against the float64
oracle.  It also runs the schedule variants of
``experiments/accuracy_schedule.py`` (the manifest rows with UNROLL > 1, and
fold14 and rfold14 built with HOLD_COEF = 0) on their reference's four sets
and compares the output sequences code for code.  It writes
``accuracy_summary.csv``, ``saturation_summary.csv``,
``schedule_equivalence.csv``, the axis-sweep archive ``axis_sweep_rtl.npz`` and
``run_record.json``.

``wordlength`` needs no simulator: the parameterised integer model of
``experiments/accuracy_wordlength.py`` writes ``word_length_sweep.csv``.

``report`` needs no simulator: it reads those files and ``results/synth``
(recording the SHA-256 of every synthesis file it reads and checking which RTL
it describes, ``synth_inputs.json``), and writes ``prediction_check.csv``,
``error_decomposition.csv``, ``rotator_bounds.csv``, ``rotator_vs_cordic.csv``,
``cost_accuracy.csv``, ``lowest_cost_qualifying.csv``, the figures and
``README.md``.

A manifest row with UNROLL > 1 gets no error row of its own: its outputs are
those of its UNROLL = 1 row (docs/DESIGN.md 9.1), which ``run`` shows on the
RTL; naming one with ``--configs`` is refused.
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

from experiments import accuracy_plots, accuracy_readme, accuracy_wordlength
from experiments.accuracy_aimed import (AIMED, CROSS, aimed_set, computed_bound, cross_set,
                                        describe_aimed, describe_cross)
from experiments.accuracy_bounds import predicted_bounds
from experiments.accuracy_compare import prediction_row
from experiments.accuracy_cost import cost_rows, lowest_cost_rows
from experiments.accuracy_diagnosis import TERM_COLUMNS, TERMS, decomposition_row
from experiments.accuracy_files import (read_axis_archive, read_csv, read_json,
                                        write_axis_archive, write_csv, write_json)
from experiments.accuracy_metrics import SetResult, concatenate, error_row, saturation_row
from experiments.accuracy_rotator import (BOUND_COLUMNS, COMPARISON_COLUMNS, bound_rows,
                                          comparison_rows)
from experiments.accuracy_schedule import (OUTPUT_ENCODING, SCHEDULE_COLUMNS, UNROLL, Variant,
                                           equivalence_row, identical_variants,
                                           schedule_variants, unroll_reference)
from experiments.accuracy_stimulus import (AXIS_VECTORS, STIMULUS_ENCODING, Stimulus, axis_sweep,
                                           describe, saturation_set, unit_disk)
from experiments.accuracy_synth import read_synth, rtl_only

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_FILE = ROOT / "params" / "manifest.json"
DEFAULT_OUT = ROOT / "results" / "accuracy"
SYNTH_DIR = ROOT / "results" / "synth"
MAIN_SETS = ("axis_sweep", "unit_disk", AIMED)     # the vectors of norm <= 1, every configuration
OPTIONAL_SETS = (CROSS,)                           # norm <= 1, where the configuration has one
COMBINED = "combined"
PACKAGES = ("numpy", "matplotlib")
SCHEDULE_FILE = "schedule_equivalence.csv"
WORDLENGTH_FILE = "word_length_sweep.csv"

CONFIG_COLUMNS = ["config", "arch", "role", "ARCH", "LUT_BITS", "N_ITER", "stimulus_set",
                  "transactions", "components", "rtl_vs_oracle_mismatches", "latency_errors"]
SUMMARY_COLUMNS = [
    *CONFIG_COLUMNS, "latency_observed", "latency_contract", "accept_interval_observed",
    "ii_contract", "max_input_norm_pu", "clipped_components", "peak_abs_err_pu",
    "peak_abs_err_lsb", "rmse_pu", "target_pu", "meets_target", "worst_stimulus_set",
    "worst_mode", "worst_theta_code", "worst_theta_deg", "worst_x_code", "worst_y_code",
    "worst_component", "worst_ties", "worst_rtl_u_code", "worst_rtl_v_code", "worst_float_u_pu",
    "worst_float_v_pu", "worst_err_pu", "stimulus_sha256"]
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
    "axis_peak_at_lb_edge", "verdict_agrees", "combined_peak_over_ub",
    "measured_peak_aimed_cross_pu"]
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
    "common_period_ns", "dc_version", "library", "unroll", "accuracy_from", "area_rotator_um2",
    "worst_slack_ns", "synth_campaign", "synth_rtl"]
LOWEST_COST_COLUMNS = [
    "family", "cheapest_qualifying", "area_total_cell_um2", "area_vs_cheapest_family_pct",
    "measured_peak_pu", "latency_contract", "ii_contract", "common_period_ns", "runner_up",
    "runner_up_area_um2", "runner_up_peak_pu", "margin_to_runner_up_um2",
    "margin_to_runner_up_pct", "datapath_spread_um2", "margin_exceeds_datapath_spread",
    "family_points", "family_slope_um2_per_unit", "family_slope_stderr_um2", "family_fit_r2",
    "family_slope_p_value", "family_area_tracks_precision", "cheapest_resolved",
    "qualifying_by_area", "non_qualifying", "not_synthesised", "synth_campaign",
    "not_run_at_common_clock", "synth_area_tie_pct", "synth_area_tie_set",
    "synth_area_tie_from_this_family", "margin_exceeds_synth_area_tie"]


# --------------------------------------------------------------------------
# Configurations
# --------------------------------------------------------------------------

def manifest() -> dict:
    return json.loads(MANIFEST_FILE.read_text())


def manifest_entries() -> list[tuple[Config, str]]:
    return [(entry.config, entry.role) for entry in load_manifest(MANIFEST_FILE)]


def unsupported_reason(cfg: Config) -> str | None:
    """Why ``cfg`` gets no error row of its own; None when it does."""
    if cfg.unroll != 1:
        return (f"UNROLL changes no value (docs/DESIGN.md 9.1); its outputs are compared with "
                f"{unroll_reference(cfg)}'s on the RTL ({SCHEDULE_FILE})")
    return None


def skipped_configs() -> list[tuple[Config, str]]:
    """(config, reason) of the manifest rows that get no error row."""
    return [(cfg, reason) for cfg, _ in manifest_entries()
            if (reason := unsupported_reason(cfg)) is not None]


def selected_configs(names: list[str] | None) -> list[tuple[Config, str]]:
    """(config, role) in manifest order, without the rows of :func:`skipped_configs`,
    or the named ones (role ``explicit`` when the manifest does not list them);
    naming a configuration with UNROLL > 1 is an error."""
    entries = manifest_entries()
    if not names:
        return [(cfg, role) for cfg, role in entries if unsupported_reason(cfg) is None]
    roles = {cfg.name: role for cfg, role in entries}
    configs = [Config.from_name(name) for name in names]
    for cfg in configs:
        if (reason := unsupported_reason(cfg)) is not None:
            raise SystemExit(f"accuracy: {cfg} is not supported: {reason}")
    return [(cfg, roles.get(cfg.name, "explicit")) for cfg in configs]


def selected_variants(configs: list[tuple[Config, str]]) -> list[Variant]:
    """The schedule variants whose reference is among ``configs``."""
    return schedule_variants(manifest_entries(), {cfg.name for cfg, _ in configs})


# --------------------------------------------------------------------------
# run: simulate and measure
# --------------------------------------------------------------------------

def simulate(cfg: Config, role: str, stim: Stimulus, sim: str,
             extra_defines: dict | None = None) -> SetResult:
    """One RTL stream of ``stim`` on ``cfg``, checked against the integer oracle."""
    stream = rtlsim.run_stream(cfg, stim.mode, stim.theta, stim.x, stim.y, sim=sim,
                               extra_defines=extra_defines or None)
    report = scoreboard.check_stream(cfg, stim.mode, stim.theta, stim.x, stim.y, stream)
    return SetResult(cfg, role, stim, stream.u, stream.v, len(report.mismatches),
                     len(report.latency_errors), tuple(np.unique(report.latencies).tolist()),
                     tuple(np.unique(report.intervals).tolist()))


Results = dict[tuple[str, str], SetResult]


def stimulus_plan(configs: list[Config], sets: list[Stimulus],
                  aimed: dict[str, Stimulus]) -> dict[str, list[Stimulus]]:
    """config name -> the sets it runs: the shared ``sets``, its own aimed set and,
    where it has a counterpart of the other CORDIC family at the same N, the
    cross-family set (``accuracy_aimed.cross_set``)."""
    plan = {}
    for cfg in configs:
        cross = cross_set(cfg, configs, aimed)
        plan[cfg.name] = [*sets, aimed[cfg.name], *([cross] if cross is not None else [])]
    return plan


def simulate_all(configs: list[tuple[Config, str]], variants: list[Variant],
                 sets: list[Stimulus], sim: str, jobs: int) -> tuple[Results, Results]:
    """Every (configuration, set) stream of :func:`stimulus_plan`, and every variant
    on its reference's shared sets and aimed set, concurrently; keyed by (config
    name or variant label, set name)."""
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        aimed = dict(zip((cfg.name for cfg, _ in configs),
                         pool.map(aimed_set, (cfg for cfg, _ in configs))))
        plan = stimulus_plan([cfg for cfg, _ in configs], sets, aimed)
        futures = {(cfg.name, stim.name): pool.submit(simulate, cfg, role, stim, sim)
                   for cfg, role in configs for stim in plan[cfg.name]}
        variant_futures = {(v.label, stim.name): pool.submit(simulate, v.cfg, v.role, stim, sim,
                                                             v.extra_defines)
                           for v in variants for stim in [*sets, aimed[v.reference.name]]}
        return ({key: f.result() for key, f in futures.items()},
                {key: f.result() for key, f in variant_futures.items()})


def axis_codes(result: SetResult) -> np.ndarray:
    """Axis-sweep outputs as (transaction, component, phase) codes."""
    per_phase = len(AXIS_VECTORS)
    return np.stack([result.u.reshape(-1, per_phase).T, result.v.reshape(-1, per_phase).T], axis=1)


def portable(text: str) -> str:
    """``text`` with the repository's absolute location replaced by ``.``."""
    return text.replace(str(ROOT) + "/", "").replace(str(ROOT), ".")


def display_path(path: Path) -> str:
    """A directory as written into result files: relative to the repository, or
    only its name when it lies elsewhere (no site-specific absolute path)."""
    try:
        return str(path.resolve().relative_to(ROOT)) or "."
    except ValueError:
        return f"<outside the repository>/{path.name}"


def compile_command(cfg: Config, sim: str, extra_defines: dict | None = None) -> str:
    stamp = rtlsim.build_dir(cfg, sim, extra_defines=extra_defines or None) / "build.json"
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


def rtl_hashes() -> dict[str, str]:
    """SHA-256 of every RTL source and the testbench, by repository-relative path."""
    return {portable(str(p)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in [*rtlsim.rtl_sources(), rtlsim.TESTBENCH]}


def scoreboard_entry(r: SetResult, variant: str | None = None) -> dict:
    """One run of the record; a schedule variant's run carries its label."""
    entry = {"config": r.cfg.name, "stimulus_set": r.stimulus.name,
             "transactions": len(r.stimulus), "mismatches": r.mismatches,
             "latency_errors": r.latency_errors, "latency_observed": list(r.latencies),
             "accept_interval_observed": list(r.intervals)}
    return entry if variant is None else {**entry, "variant": variant}


def run_record(configs: list[tuple[Config, str]], results: Results, sim: str, seed: int,
               command: str, variants: list[Variant] = (),
               variant_results: Results | None = None) -> dict:
    """Tools, exact commands, parameters, seeds, stimulus definitions and scoreboard totals."""
    variant_results = variant_results or {}
    return {
        "experiment": "accuracy and precision, SPEC.md section 3",
        "command": command,
        "simulator": rtlsim.simulator_version(sim),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "packages": {name: importlib.metadata.version(name) for name in PACKAGES},
        "compile_commands": {**{cfg.name: compile_command(cfg, sim) for cfg, _ in configs},
                             **{v.label: compile_command(v.cfg, sim, v.extra_defines)
                                for v in variants}},
        "run_command": run_command_template(sim),
        "run_directory": "<run> = a fresh directory under build/run/, removed after the run",
        "parameter_sets": {**{cfg.name: cfg.defines for cfg, _ in configs},
                           **{v.label: {**v.cfg.defines, **v.extra_defines} for v in variants}},
        "roles": {**{cfg.name: role for cfg, role in configs},
                  **{v.label: v.role for v in variants}},
        "schedule_variants": {v.label: {"reference": v.reference.name, "parameter": v.parameter,
                                        "value": v.value, "reference_value": v.reference_value}
                              for v in variants},
        "outputs_sha256": OUTPUT_ENCODING,
        "stimulus_sha256": STIMULUS_ENCODING,
        "seeds": {"unit_disk": seed},
        "stimulus_sets": {**describe(), AIMED: describe_aimed(), CROSS: describe_cross()},
        "sources_sha256": rtl_hashes(),
        "scoreboard": [*(scoreboard_entry(r) for r in results.values()),
                       *(scoreboard_entry(r, label) for (label, _), r in variant_results.items())],
    }


def write_measurements(out: Path, configs: list[tuple[Config, str]], results: Results,
                       target: float, record: dict, variants: list[Variant] = (),
                       variant_results: Results | None = None) -> None:
    """The measurement files of ``run`` from the simulated (configuration, set) results."""
    main_rows, sat_rows, archive = [], [], {}
    for cfg, _ in configs:
        parts = [results[(cfg.name, name)] for name in MAIN_SETS]
        parts += [results[key] for key in ((cfg.name, name) for name in OPTIONAL_SETS)
                  if key in results]
        for part in [*parts, concatenate(COMBINED, parts)]:
            main_rows.append(error_row(part, target))
        sat_rows.append(saturation_row(results[(cfg.name, "saturation")], predicted_bounds(cfg)))
        archive[cfg.name] = axis_codes(results[(cfg.name, "axis_sweep")])
    schedule_rows = [equivalence_row(v, result, results[(v.reference.name, name)])
                     for v in variants
                     for (label, name), result in (variant_results or {}).items()
                     if label == v.label]
    out.mkdir(parents=True, exist_ok=True)
    write_csv(out / "accuracy_summary.csv", main_rows, SUMMARY_COLUMNS)
    write_csv(out / "saturation_summary.csv", sat_rows, SATURATION_COLUMNS)
    write_csv(out / SCHEDULE_FILE, schedule_rows, SCHEDULE_COLUMNS)
    write_axis_archive(out / "axis_sweep_rtl.npz", archive, AXIS_VECTORS)
    write_json(out / "run_record.json", record)


def run(out: Path, names: list[str] | None, sim: str, jobs: int) -> None:
    configs = selected_configs(names)
    variants = selected_variants(configs)
    if not names:
        for cfg, reason in skipped_configs():
            print(f"run: {cfg} has no error row: {reason}")
    info = manifest()
    seed, target = info["seeds"]["unit_disk"], info["accuracy_target_pu"]
    sets = [axis_sweep(), unit_disk(seed), saturation_set()]
    results, variant_results = simulate_all(configs, variants, sets, sim, jobs)
    record = run_record(configs, results, sim, seed, measurement_command(names, sim), variants,
                        variant_results)
    write_measurements(out, configs, results, target, record, variants, variant_results)
    every = [*results.values(), *variant_results.values()]
    failures = sum(r.mismatches + r.latency_errors for r in every)
    crossed = sum(1 for cfg, _ in configs if (cfg.name, CROSS) in results)
    print(f"run: {len(configs)} configurations x {len(sets) + 1} stimulus sets ({crossed} of them "
          f"also on the other family's aimed set) and {len(variants)} schedule variants x "
          f"{len(sets) + 1}, {sum(len(r.stimulus) for r in every)} RTL "
          f"transactions in {len(every)} runs, {failures} scoreboard failures -> "
          f"{portable(str(out))}/")


# --------------------------------------------------------------------------
# wordlength: the model study
# --------------------------------------------------------------------------

def wordlength(out: Path) -> None:
    """The model study of word length against error (no simulator)."""
    info = manifest()
    rows = accuracy_wordlength.sweep_rows(info["seeds"]["unit_disk"], info["accuracy_target_pu"])
    out.mkdir(parents=True, exist_ok=True)
    write_csv(out / WORDLENGTH_FILE, rows, accuracy_wordlength.COLUMNS)
    print(f"wordlength: {len(rows)} points of {len(accuracy_wordlength.SWEEPS)} sweeps; the "
          f"contract points reproduce parkfx -> {portable(str(out))}/{WORDLENGTH_FILE}")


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


def read_optional(path: Path) -> list[dict]:
    return read_csv(path) if path.is_file() else []


def unroll_cost_configs(schedule: list[dict],
                        by_set: dict[str, dict[str, dict]]) -> list[tuple[Config, dict, str]]:
    """(config, combined row, accuracy_from) of every UNROLL variant whose outputs
    equal its reference's in every set: the reference's accuracy, the variant's
    own role, observed latency and accept interval."""
    out = []
    for label, reference in identical_variants(schedule).items():
        rows = [r for r in schedule if r["variant"] == label]
        if rows[0]["parameter"] != UNROLL or reference not in by_set:
            continue
        observed = {k: " ".join(sorted({x for r in rows for x in r[k].split()}, key=int))
                    for k in ("latency_observed", "accept_interval_observed")}
        out.append((Config.from_name(label),
                    {**by_set[reference][COMBINED], "role": rows[0]["role"], **observed},
                    reference))
    return out


def provenance_record(synth, measured: dict[str, str], checkout: dict[str, str]) -> dict:
    """``synth_inputs.json``: the synthesis files read and which RTL they and the
    accuracy measurement describe."""
    differing = sorted(k for k in measured.keys() | checkout.keys()
                       if measured.get(k) != checkout.get(k))
    return {**synth.record(), "measured_rtl": "run_record.json, sources_sha256",
            "measured_rtl_matches_checkout": "no" if differing else "yes",
            "files_differing_measured_vs_checkout": differing}


def report(out: Path, synth_dir: Path) -> None:
    target = manifest()["accuracy_target_pu"]
    summary = read_csv(out / "accuracy_summary.csv")
    record = read_json(out / "run_record.json")
    by_set = summary_by_set(summary)
    roles = {name: sets[COMBINED]["role"] for name, sets in by_set.items()}
    configs = [Config.from_name(name) for name in by_set]

    predictions = [prediction_row(cfg, roles[cfg.name],
                                  {k: float(v["peak_abs_err_pu"]) for k, v in by_set[cfg.name].items()},
                                  target, computed_bound(cfg)) for cfg in configs]
    axis = axis_results(out, roles)
    decomposition = [decomposition_row(*item) for item in axis]
    schedule = read_optional(out / SCHEDULE_FILE)
    wordlength_rows = read_optional(out / WORDLENGTH_FILE)

    measured, checkout = rtl_only(record["sources_sha256"]), rtl_only(rtl_hashes())
    synth = read_synth(synth_dir, measured, checkout, display_path(synth_dir))
    provenance = provenance_record(synth, measured, checkout)
    costs = cost_rows([(cfg, by_set[cfg.name][COMBINED], "") for cfg in configs]
                      + unroll_cost_configs(schedule, by_set), synth)
    lowest = lowest_cost_rows(costs, synth.rows, synth.area_tie)
    bounds = bound_rows(configs)
    comparison = comparison_rows(by_set, {r["config"]: r for r in decomposition},
                                 {r["config"]: r for r in predictions}, axis)

    tables = {"prediction_check.csv": (predictions, PREDICTION_COLUMNS),
              "error_decomposition.csv": (decomposition, DECOMPOSITION_COLUMNS),
              "rotator_bounds.csv": (bounds, BOUND_COLUMNS),
              "rotator_vs_cordic.csv": (comparison, COMPARISON_COLUMNS),
              "cost_accuracy.csv": (costs, COST_COLUMNS),
              "lowest_cost_qualifying.csv": (lowest, LOWEST_COST_COLUMNS)}
    for name, (rows, columns) in tables.items():
        write_csv(out / name, rows, columns)
    write_json(out / "synth_inputs.json", provenance)
    # Figures and README are drawn from the files as written, never from memory.
    predictions, decomposition, bounds, comparison, costs, lowest = (
        read_csv(out / name) for name in tables)
    provenance = read_json(out / "synth_inputs.json")
    figures = accuracy_plots.draw_all(out, summary, predictions, decomposition, costs, lowest,
                                      axis, manifest()["defaults"], target, wordlength_rows)
    accuracy_readme.write(out, record, target, summary,
                          read_csv(out / "saturation_summary.csv"), predictions, decomposition,
                          costs, lowest, figures, axis, schedule=schedule, bounds=bounds,
                          comparison=comparison, wordlength=wordlength_rows,
                          provenance=provenance)
    for campaign, check in synth.campaigns.items():
        if check["rtl_matches_measured"] != "yes":
            print(f"report: results/synth campaign {campaign} does not describe the measured RTL "
                  f"({len(check['files_differing_from_measured'])} files differ); its areas are "
                  "left out")
    if provenance["measured_rtl_matches_checkout"] != "yes":
        print("report: the accuracy run measured another RTL revision than the checkout "
              f"({len(provenance['files_differing_measured_vs_checkout'])} files differ)")
    print(f"report: {len(configs)} configurations, {sum(map(bool, figures.values()))} figures -> "
          f"{portable(str(out))}/")


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------

def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m experiments.accuracy",
                                     description=__doc__.split("\n\n")[0])
    parser.add_argument("step", nargs="?", choices=("run", "wordlength", "report", "all"),
                        default="all")
    parser.add_argument("--configs", nargs="+", metavar="NAME",
                        help="configuration names (default: every UNROLL = 1 manifest row)")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT,
                        help="result directory (default results/accuracy)")
    parser.add_argument("--synth", type=Path, default=SYNTH_DIR,
                        help="synthesis results to join (default results/synth)")
    parser.add_argument("--sim", choices=rtlsim.SIMULATORS, default="vcs")
    parser.add_argument("--jobs", type=int, default=8,
                        help="concurrent simulator runs (default 8: the host is shared)")
    return parser.parse_args(argv)


def main(argv: list[str]) -> None:
    args = parse_args(argv)
    if args.step in ("run", "all"):
        run(args.out, args.configs, args.sim, args.jobs)
    if args.step in ("wordlength", "all"):
        wordlength(args.out)
    if args.step in ("report", "all"):
        report(args.out, args.synth)


if __name__ == "__main__":
    main(sys.argv[1:])
