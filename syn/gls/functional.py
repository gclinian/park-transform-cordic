#!/usr/bin/env python3
"""Functional gate-level simulation of the synthesised netlists, through the harness.

    python syn/gls/functional.py [CONFIG ...] [--jobs N]

CONFIG defaults to glslib.TRACK_CONFIGS; their netlists come from
syn/gls/netlists.py.  Each netlist is compiled by the harness,
``rtlsim.build(cfg, gls_netlist=...)``, with the SAED32 Verilog cell models,
and simulated with the testbench's own clock and the cell models' built-in
specify delays and timing checks (no SDF; see syn/gls/timing.py for that).
The runs use the harness's simulator and plusargs through
``glsim.run_harness_gls``, which keeps the simulator log so that the timing-
check violations of the cell models are counted; their scrubbed logs are
committed.  The testbench's ``+timeout`` is cut to four times latency plus
II (no correct run comes near it), so a netlist stuck at X fails quickly.
Two runs per configuration, each repeated on the RTL (``rtlsim.run_batch``,
built with the design's HOLD_COEF) with the same commands:

  protocol  the directed protocol scenario of tests/test_harness.py
            (axes, saturation, rounding ties, bursts, bubbles, a request
            during reset, a mid-flight reset), dumped to a VCD file
  random    both random parts of tests/test_random.py (full code range and
            unit disk, seeds from params/manifest.json), 10,000 requests per
            mode each, half of them at full request rate

Every gate-level run is checked by the scoreboard against the integer oracle
(mismatches, losses, duplicates, stale post-reset results, latency) and its
event list is compared with the RTL run's, which also compares every accept
and output edge.  A run passes when both checks pass and no timing check
fired at an edge where the core was not in reset.  The VCD of the protocol run gives the X census: how many
flip-flops are unknown at the first edge after reset, at the first output
and at the end.

Outputs: results/gls/functional.csv, results/gls/x_census.csv,
results/gls/functional_record.json, results/gls/raw/<config>/functional_<run>.log.
"""
from __future__ import annotations

import argparse
import json
import platform
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

import glslib
import glsim
import rtlsim
import xcensus
from parkfx import Config
from rtlsim import Output

SCENARIOS = ("protocol", "random")


def commands_of(cfg: Config, scenario: str) -> list[tuple]:
    return glsim.protocol_commands() if scenario == "protocol" else glsim.random_commands(cfg)


def vcd_path(cfg: Config) -> Path:
    return glslib.BUILD / "vcd" / f"{cfg.name}-protocol.vcd"


def gls_run(cfg: Config, scenario: str, netlist: Path) -> glsim.SimResult:
    """One gate-level run of the harness's build; the protocol run dumps a VCD."""
    vcd = vcd_path(cfg) if scenario == "protocol" else None
    if vcd is not None:
        vcd.parent.mkdir(parents=True, exist_ok=True)
    return glsim.run_harness_gls(cfg, netlist, commands_of(cfg, scenario), vcd=vcd,
                                 edge_timeout=glsim.edge_timeout(cfg))


def scenario_row(cfg: Config, scenario: str, sim: glsim.SimResult, rtl_events: list) -> dict:
    commands = commands_of(cfg, scenario)
    check = glsim.check_run(cfg, commands, sim.events, rtl_events)
    operational, at_reset = glsim.split_violations(sim.violations, sim.events, glsim.testbench_period_ps())
    requests = [c for c in commands if c[0] == "T"]
    seeds = glslib.seeds()["protocol"] if scenario == "protocol" else glsim.random_seeds()
    return {
        "config": cfg.name, "scenario": scenario,
        "requests_mode0": sum(c[1] == 0 for c in requests),
        "requests_mode1": sum(c[1] == 1 for c in requests),
        **glsim.check_columns(cfg, check),
        **glsim.violation_columns(operational, at_reset),
        "seeds": (f"protocol={seeds}" if isinstance(seeds, int)
                  else " ".join(f"{k}={v}" for k, v in seeds.items())),
        "ok": "yes" if check.ok and not operational else "no",
    }


def save_log(cfg: Config, scenario: str, sim: glsim.SimResult) -> Path:
    path = glslib.RESULTS / "raw" / cfg.name / f"functional_{scenario}.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(glsim.scrub_log(sim.log))
    return path


def sequential_cells(cfg: Config, period_ps: int) -> set[str]:
    """Library cells DC reports as sequential (attribute n) in this netlist."""
    import parse_reports
    report = glslib.netlist_dir(cfg, period_ps) / "reports" / "reference_flat.rpt"
    return {r["cell"] for r in parse_reports.parse_reference(report)
            if "n" in r["attrs"].replace(",", " ").split()}


def census_row(cfg: Config, period_ps: int, events: list[rtlsim.Event]) -> dict:
    """X census of the protocol run from its VCD."""
    netlist = glslib.netlist_files(cfg, period_ps)["v"].read_text()
    flops = xcensus.netlist_flops(netlist, sequential_cells(cfg, period_ps))
    clock = (glsim.TB_TOP, "clk")
    wanted = {f.vcd_key(glsim.DUT_SCOPE) for f in flops} | {clock}
    changes, _ = xcensus.read_vcd(vcd_path(cfg), wanted)
    edges = xcensus.rising_edges(changes[clock])
    unknown = xcensus.unknown_matrix(changes, glsim.DUT_SCOPE, flops, edges)
    return {"config": cfg.name, **census_columns(unknown, [f.path for f in flops], events)}


def census_columns(unknown: np.ndarray, flops: list[str], events: list[rtlsim.Event]) -> dict:
    """X census columns from ``unknown`` (flip-flop x edge: X when sampled)
    and the run's events.  A run without a reset or without an output (a
    netlist stuck at X never delivers one) gets "none" for the edges it
    lacks, not an exception, so that the failure reaches functional.csv."""
    edges = unknown.shape[1]
    last = edges - 1
    resets = glsim.reset_edges(events)
    after_reset: int | str = "none"
    if resets:
        after_reset = min(resets) + 1
        while after_reset in resets:
            after_reset += 1
    outputs = [e.cycle for e in events if isinstance(e, Output)]
    first_output = min(outputs) if outputs else "none"

    def x_at(edge: int | str) -> int | str:
        return int(unknown[:, edge].sum()) if isinstance(edge, int) and 0 <= edge <= last else "none"

    ever_unknown_after = np.flatnonzero(unknown.any(axis=0))
    known_from = int(ever_unknown_after.max()) + 1 if ever_unknown_after.size else 0
    stuck = sorted({glsim.register_group(flops[i]) for i in np.flatnonzero(unknown[:, last])}) if edges else []
    return {
        "flip_flops": len(flops), "edges_simulated": edges,
        "first_edge_after_reset": after_reset,
        "x_flops_after_reset": x_at(after_reset),
        "first_output_edge": first_output,
        "x_flops_at_first_output": x_at(first_output),
        "all_known_from_edge": known_from if known_from <= last else "never",
        "x_flops_at_last_edge": x_at(last),
        "registers_x_at_last_edge": " ".join(stuck),
    }


def gls_build_command(cfg: Config, netlist: Path) -> str:
    stamp = rtlsim.build_dir(cfg, "vcs", netlist) / "build.json"
    return glslib.scrub(" ".join(json.loads(stamp.read_text())["argv"]))


def record(configs: list[Config], period_ps: int) -> dict:
    import test_random
    netlists = {cfg.name: glslib.netlist_files(cfg, period_ps)["v"] for cfg in configs}
    return {
        "step": "functional gate-level simulation",
        "simulator": rtlsim.simulator_version("vcs"),
        "python": platform.python_version(),
        "numpy": np.__version__,
        "testbench_clock_ps": glsim.testbench_period_ps(),
        "sources_sha256": glsim.simulated_sources_sha256(with_clock=False),
        "netlists": {name: glslib.relative(path) for name, path in netlists.items()},
        "cell_models": "$SAED32_ROOT/lib/stdcell_rvt/verilog/saed32nm.v (built-in specify delays and timing checks, no SDF)",
        "compile_commands": {name: gls_build_command(glslib.design(name), path)
                             for name, path in netlists.items()},
        "run": "glsim.run_harness_gls(cfg, <netlist>, commands): the harness's simv of "
               "rtlsim.build(cfg, gls_netlist=<netlist>), run as " + " ".join(glsim.simv_argv(
                   "<build>/simv", "<run>/cmd.txt", "<run>/rsp.txt", ["+timeout=<4 x (latency + II)>"],
                   "<run>/sim.log"))
               + "; the protocol run also with +vcd=build/gls/vcd/<config>-protocol.vcd",
        "edge_timeouts": {cfg.name: glsim.edge_timeout(cfg) for cfg in configs},
        "pass_rule": "scoreboard clean (integer oracle, losses, duplicates, stale, latency), "
                     "events equal to the RTL run, no timing-check violation at a non-reset edge",
        "stimulus": {
            "protocol": "tests/test_harness.py PROTOCOL, each segment followed by a drain",
            "random": f"tests/test_random.py stream_part(part, {glsim.GLS_PER_MODE}, II + "
                      f"{test_random.EXTRA_GAP}) for parts {list(test_random.PARTS)}, after a "
                      f"{rtlsim.STREAM_RESET_EDGES}-edge reset",
        },
        "seeds": {"protocol": glslib.seeds()["protocol"], **glsim.random_seeds()},
        "parameter_sets": {cfg.name: {**cfg.defines, "HOLD_COEF": cfg.hold_coef} for cfg in configs},
        "reference": "the same commands on the RTL (rtlsim.run_batch without gls_netlist, "
                     "extra_defines HOLD_COEF = 0 for the -hold0 variants)",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("configs", nargs="*", help="configuration names (default: glslib.TRACK_CONFIGS)")
    parser.add_argument("--jobs", type=int, default=8, help="concurrent simulator runs")
    args = parser.parse_args()
    configs = sorted(glslib.select_configs(args.configs), key=glslib.config_order)
    period_ps = glslib.common_period_ps()
    netlists = {cfg: glslib.netlist_files(cfg, period_ps)["v"] for cfg in configs}

    with ThreadPoolExecutor(args.jobs) as pool:
        gls = {(cfg, s): pool.submit(gls_run, cfg, s, netlists[cfg]) for cfg in configs for s in SCENARIOS}
        rtl = {(cfg, s): pool.submit(glsim.harness_events, cfg, commands_of(cfg, s))
               for cfg in configs for s in SCENARIOS}
        rows = [scenario_row(cfg, s, gls[cfg, s].result(), rtl[cfg, s].result())
                for cfg in configs for s in SCENARIOS]
        census = list(pool.map(lambda cfg: census_row(cfg, period_ps, gls[cfg, "protocol"].result().events),
                               configs))
        logs = [save_log(cfg, s, gls[cfg, s].result()) for cfg in configs for s in SCENARIOS]

    outputs = [glslib.RESULTS / name for name in ("functional.csv", "x_census.csv", "functional_record.json")]
    glslib.write_csv(outputs[0], rows)
    glslib.write_csv(outputs[1], census)
    glslib.write_json(outputs[2], record(configs, period_ps))
    glslib.assert_clean(outputs + logs)
    for row in rows:
        print(f"{row['config']:8s} {row['scenario']:8s} {row['transactions']:6d} transactions, "
              f"ok={row['ok']}, equal to RTL={row['events_equal_rtl']}, "
              f"setup/hold/other violations {row['setup_violations']}/{row['hold_violations']}/"
              f"{row['other_violations']}")
    failing = failing_runs(rows)
    if failing:
        raise SystemExit(f"functional gate-level runs failed: {', '.join(failing)} (written to functional.csv)")


def failing_runs(rows: list[dict]) -> list[str]:
    """"<config> <scenario>" of every row of functional.csv that did not pass."""
    return [f"{r['config']} {r['scenario']}" for r in rows if r["ok"] != "yes"]


if __name__ == "__main__":
    main()
