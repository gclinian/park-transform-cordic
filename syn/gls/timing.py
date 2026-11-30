#!/usr/bin/env python3
"""Timing-annotated gate-level simulation at and below the common clock period.

    python syn/gls/timing.py [CONFIG ...] [--jobs N] [--coarse-ps 50] [--fine-ps 10]

CONFIG defaults to the manifest's default configurations.  Each netlist from
syn/gls/netlists.py is compiled with its SDF (``vcs -sdf max:...``, the slow
corner DC wrote, negative timing checks enabled) next to the unchanged
testbench, plus syn/gls/gls_clock.sv, which forces the testbench clock to the
period under test (the harness has no SDF option and the testbench clock is a
10 ns localparam; see glsim.py).  The stimulus is the functional step's: the
directed protocol scenario followed by both random parts, 10,000 requests per
mode each, in one run.

A run passes when the scoreboard finds nothing wrong (integer oracle, losses,
duplicates, stale results, latency), its event list equals the RTL run's
(every value, accept and output edge) and no timing check of a cell model
fired at an edge where the core was not in reset.  Checks that fire at a
reset edge are counted separately (the first edge comes 0.95 ns after time 0,
while the logic is still settling from the testbench's initial input values).

Periods: the common clock first, then batches of --coarse-ps steps below it
until a period fails, then a --fine-ps grid between the last passing and the
first failing coarse period.  The result is compared with Design Compiler's
static timing of the same netlist: the worst register-to-register path ends
at a flip-flop with arrival A and library setup time S, so the simulation, which
has no clock uncertainty, should start failing below A + S = period -
uncertainty - slack if the stimulus excites that path.

Outputs: results/gls/timing_runs.csv (every run), timing_summary.csv,
timing_annotation.csv, timing_record.json and the scrubbed simulator logs of
the common-period run and the first failing run in results/gls/raw/<config>/.
"""
from __future__ import annotations

import argparse
import platform
import re
from collections import Counter
from concurrent.futures import Executor, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import glslib
import glsim
import rtlsim
from parkfx import Config

COARSE_BATCH = 4            # coarse periods tried at once per configuration
FLOOR_FRACTION = 0.5        # never go below this fraction of the common period
MAX_X_EDGES = 100           # stop a run after this many edges with X on in_ready/out_valid
SHOWN_REGISTERS = 4         # violated registers named per run


@dataclass
class PeriodRun:
    period_ps: int
    stage: str                       # common, coarse or fine
    check: glsim.RunCheck
    sim: glsim.SimResult
    operational: list[glsim.Violation]
    at_reset: list[glsim.Violation]

    @property
    def passed(self) -> bool:
        """Scoreboard clean, events equal to the RTL run's, no timing-check
        violation at a non-reset edge and not stopped on unknown control signals."""
        return self.check.ok and not self.operational and not self.sim.aborted


def stimulus(cfg: Config) -> list[tuple]:
    return glsim.protocol_commands() + glsim.random_commands(cfg)


def run_period(cfg: Config, simv: Path, commands: list[tuple], rtl_events: list,
               period_ps: int, stage: str) -> PeriodRun:
    sim = glsim.run_timing(cfg, simv, commands, period_ps, max_x_edges=MAX_X_EDGES,
                           edge_timeout=4 * (cfg.latency + cfg.ii))
    operational, at_reset = glsim.split_violations(sim.violations, sim.events, period_ps)
    return PeriodRun(period_ps, stage, glsim.check_run(cfg, commands, sim.events, rtl_events),
                     sim, operational, at_reset)


def min_passing(passed: dict[int, bool]) -> tuple[int | None, int | None]:
    """Smallest period that passes with every longer tested period passing,
    and the longest failing period below it (None when there is none)."""
    passing = None
    for period in sorted(passed, reverse=True):
        if not passed[period]:
            return passing, period
        passing = period
    return passing, None


def outcomes(runs: dict[int, PeriodRun]) -> dict[int, bool]:
    return {period: run.passed for period, run in runs.items()}


def shmoo(cfg: Config, simv: Path, commands: list[tuple], rtl_events: list, common_ps: int,
          pool: Executor, coarse_ps: int, fine_ps: int) -> dict[int, PeriodRun]:
    """Run the common period, coarse steps below it until one fails, then the fine grid."""
    def batch(periods: list[int], stage: str) -> dict[int, PeriodRun]:
        futures = {p: pool.submit(run_period, cfg, simv, commands, rtl_events, p, stage) for p in periods}
        return {p: f.result() for p, f in futures.items()}

    runs = batch([common_ps], "common")
    floor = common_ps * FLOOR_FRACTION
    while min_passing(outcomes(runs))[1] is None:
        lowest = min(runs)
        periods = [lowest - coarse_ps * k for k in range(1, COARSE_BATCH + 1) if lowest - coarse_ps * k >= floor]
        if not periods:
            break
        runs.update(batch(periods, "coarse"))
    passing, failing = min_passing(outcomes(runs))
    if passing is not None and failing is not None:
        fine = [p for p in range(failing + fine_ps, passing, fine_ps) if p not in runs]
        runs.update(batch(fine, "fine"))
    return runs


# --------------------------------------------------------------------------
# Static timing of the same netlist
# --------------------------------------------------------------------------

_PATH_HEAD = re.compile(r"Startpoint: (\S+)\s+\(([^)]*)\)\s+Endpoint: (\S+)\s+\(([^)]*)\)")


def sta_paths(report: str) -> list[dict]:
    """Every path of a report_timing text: end points and their kinds, data
    arrival, library setup time and slack (ns)."""
    paths = []
    for chunk in report.split("  Startpoint: ")[1:]:
        head = _PATH_HEAD.match("Startpoint: " + chunk)
        number = lambda label: float(re.search(rf"{label}\s+(-?[\d.]+)", chunk).group(1))  # noqa: E731
        paths.append({
            "start": head.group(1), "start_kind": head.group(2), "end": head.group(3),
            "end_kind": head.group(4), "arrival_ns": number("data arrival time"),
            "setup_ns": -number("library setup time"), "slack_ns": number(r"slack \(\w+\)"),
        })
    return paths


def worst_register_path(report: str) -> dict:
    """The worst path from a flip-flop to a flip-flop (the report lists paths by slack)."""
    for path in sta_paths(report):
        if "flip-flop" in path["start_kind"] and "flip-flop" in path["end_kind"]:
            return path
    raise SystemExit("no register-to-register path among the reported paths")


# --------------------------------------------------------------------------
# Rows
# --------------------------------------------------------------------------

def violated_registers(violations: list[glsim.Violation]) -> str:
    counts = Counter(glsim.register_group(glsim.register_of(v.instance)) for v in violations)
    return " ".join(f"{name}({n})" for name, n in counts.most_common(SHOWN_REGISTERS))


def run_row(cfg: Config, run: PeriodRun) -> dict:
    first = min(run.operational, key=lambda v: v.clock_time_ps, default=None)
    columns = glsim.check_columns(cfg, run.check)
    return {
        "config": cfg.name, "period_ps": run.period_ps, "stage": run.stage,
        "pass": "yes" if run.passed else "no",
        **{k: columns[k] for k in ("transactions", "delivered", "mismatches", "x_outputs", "losses",
                                   "duplicates", "stale", "latency_errors", "testbench_errors",
                                   "latency_gls", "ii_gls", "events_equal_rtl")},
        "aborted_on_x_control": "yes" if run.sim.aborted else "no",
        **glsim.violation_columns(run.operational, run.at_reset),
        "first_violation_edge": glsim.edge_of(first.clock_time_ps, run.period_ps) if first else "",
        "first_violation": f"{first.kind} {glsim.register_of(first.instance)}" if first else "",
        "most_violated_registers": violated_registers(run.operational),
    }


def summary_row(cfg: Config, runs: dict[int, PeriodRun], common_ps: int) -> dict:
    run_dir = glslib.netlist_dir(cfg, common_ps)
    info = dict(line.split("=", 1) for line in (run_dir / "run_info.txt").read_text().splitlines())
    path = worst_register_path((run_dir / "reports" / "timing.rpt").read_text())
    uncertainty = float(info["clock_uncertainty_ns"])
    predicted_ps = round(1000 * (path["arrival_ns"] + path["setup_ns"]))
    passing, failing = min_passing(outcomes(runs))
    failed = runs[failing] if failing is not None else None
    return {
        "config": cfg.name,
        "common_period_ps": common_ps,
        "common_period_pass": "yes" if runs[common_ps].passed else "no",
        "sim_min_passing_period_ps": passing if passing is not None else "",
        "sim_first_failing_period_ps": failing if failing is not None else "",
        "sim_first_failure": (run_row(cfg, failed)["first_violation"] or "mismatch without timing-check "
                              "violation") if failed else "",
        "sim_failure_registers": violated_registers(failed.operational) if failed else "",
        "sta_slack_ns": f"{path['slack_ns']:.3f}",
        "sta_clock_uncertainty_ns": f"{uncertainty:.3f}",
        "sta_worst_reg2reg_start": path["start"],
        "sta_worst_reg2reg_end": path["end"],
        "sta_arrival_ns": f"{path['arrival_ns']:.3f}",
        "sta_setup_ns": f"{path['setup_ns']:.3f}",
        "sta_predicted_min_period_ps": predicted_ps,
        "sim_minus_sta_prediction_ps": passing - predicted_ps if passing is not None else "",
    }


def save_log(cfg: Config, run: PeriodRun) -> Path:
    path = glslib.RESULTS / "raw" / cfg.name / f"timing_{run.period_ps}ps.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(glsim.scrub_log(run.sim.log))
    return path


def record(configs: list[Config], common_ps: int, coarse_ps: int, fine_ps: int) -> dict:
    first = configs[0]
    return {
        "step": "timing-annotated gate-level simulation",
        "simulator": rtlsim.simulator_version("vcs"),
        "python": platform.python_version(),
        "compile_command_first_config": glslib.scrub(" ".join(glsim.timing_compile_argv(
            first, *(glslib.netlist_files(first, common_ps)[k] for k in ("v", "sdf"))))),
        "run_command": " ".join(glsim.simv_argv(
            "<build>/simv", "<run>/cmd.txt", "<run>/rsp.txt",
            glsim.timing_plusargs("<period>", max_x_edges=MAX_X_EDGES,
                                  edge_timeout="<4 x (latency + II)>"), "<run>/sim.log")),
        "build_directory": "build/gls/vcs/<config>-sdf",
        "sdf_corner": f"{glsim.SDF_CORNER}: the max-analysis field of DC's min:typ:max triples, "
                      "all of the single ss0p95v125c corner",
        "stimulus": "glsim.protocol_commands() + glsim.random_commands(cfg): the protocol "
                    "scenario of tests/test_harness.py, then both random parts of "
                    f"tests/test_random.py with {glsim.GLS_PER_MODE} requests per mode each",
        "seeds": {"protocol": glslib.seeds()["protocol"], **glsim.random_seeds()},
        "periods": {"common_ps": common_ps, "coarse_step_ps": coarse_ps, "fine_step_ps": fine_ps,
                    "coarse_batch": COARSE_BATCH, "floor_fraction": FLOOR_FRACTION},
        "pass_rule": "scoreboard clean (integer oracle, losses, duplicates, stale, latency), "
                     "events equal to the RTL run, no timing-check violation at a non-reset edge, "
                     "not stopped on unknown in_ready/out_valid",
        "parameter_sets": {cfg.name: cfg.defines for cfg in configs},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("configs", nargs="*", help="configuration names (default: manifest defaults)")
    parser.add_argument("--jobs", type=int, default=16, help="concurrent simulator runs")
    parser.add_argument("--coarse-ps", type=int, default=50, help="coarse period step")
    parser.add_argument("--fine-ps", type=int, default=10, help="fine period step")
    args = parser.parse_args()
    configs = sorted(glslib.select_configs(args.configs), key=glslib.config_order)
    common_ps = glslib.common_period_ps()

    with ThreadPoolExecutor(args.jobs) as pool, ThreadPoolExecutor(len(configs)) as per_config:
        builds = {cfg: pool.submit(glsim.timing_build, cfg, glslib.netlist_files(cfg, common_ps)) for cfg in configs}
        rtl = {cfg: pool.submit(glsim.harness_events, cfg, stimulus(cfg)) for cfg in configs}
        simv = {cfg: future.result() for cfg, future in builds.items()}
        annotation = [{"config": cfg.name, **glsim.sdf_annotation(cfg)} for cfg in configs]
        shmoos = {cfg: per_config.submit(shmoo, cfg, simv[cfg], stimulus(cfg), rtl[cfg].result(),
                                         common_ps, pool, args.coarse_ps, args.fine_ps) for cfg in configs}
        runs = {cfg: future.result() for cfg, future in shmoos.items()}

    outputs = [glslib.RESULTS / n for n in ("timing_runs.csv", "timing_summary.csv",
                                            "timing_annotation.csv", "timing_record.json")]
    glslib.write_csv(outputs[0], [run_row(cfg, runs[cfg][p]) for cfg in configs
                                  for p in sorted(runs[cfg], reverse=True)])
    summary = [summary_row(cfg, runs[cfg], common_ps) for cfg in configs]
    glslib.write_csv(outputs[1], summary)
    glslib.write_csv(outputs[2], annotation)
    glslib.write_json(outputs[3], record(configs, common_ps, args.coarse_ps, args.fine_ps))
    for cfg in configs:
        failing = min_passing(outcomes(runs[cfg]))[1]
        outputs += [save_log(cfg, runs[cfg][p]) for p in (common_ps, failing) if p is not None]
    glslib.assert_clean(outputs)
    for row in summary:
        print(f"{row['config']:8s} common {row['common_period_pass']}, min passing "
              f"{row['sim_min_passing_period_ps']} ps, STA predicts {row['sta_predicted_min_period_ps']} ps")


if __name__ == "__main__":
    main()
