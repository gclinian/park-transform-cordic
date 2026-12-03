#!/usr/bin/env python3
"""Post-route gate-level simulation of the placed-and-routed park_core netlists.

For every configuration of the ladder campaign at its common period (the runs
the layout figures show) and at its achieved period (the fastest at which it
closes, a separate layout; build/pnr/ladder/campaign.json), each at its own
clock period, this simulates IC
Compiler's post-route netlist with its SDF on the project's own harness
(docs/DESIGN.md sections 5 and 6: tb/tb_park_core.sv, sim/rtlsim.py,
sim/scoreboard.py, the integer oracle in model/parkfx, which dispatches on the
configuration's family, so the rotator cores meet their own oracle) and
requires zero oracle mismatches, losses, duplicates and stale results.  The
simulation starts from unknown register values: nothing is initialised, the
testbench's reset is the only way out of X:

  protocol   the directed protocol scenario of tests/test_harness.py
             (resets, axes, saturation, rounding ties, bursts, bubbles,
             reset with a request, mid-flight reset), checked by
             scoreboard.check_events
  random     --random seeded transactions over the full code ranges, both
             modes, gaps 0..2, checked by scoreboard.check_stream

Kind of simulation: VCS with the SAED32 Verilog cell models and the
post-route SDF of IC Compiler (cell and interconnect delays and timing-check
limits of the extracted layout), timing checks of the cell models enabled, at
the run's clock period, once per corner of the SDF's min:typ:max triplets:

  max   the slow corner ss0p95v125c with Cmax ($sdf_annotate "MAXIMUM")
  min   the fast corner ff1p16vn40c with Cmin ($sdf_annotate "MINIMUM"),
        where hold is tightest

Three changes against the harness's defaults make that possible, all in
build/ only:

  * the testbench is copied with its fixed 10 ns clock replaced by the run's
    period (CLK_HALF_PERIOD becomes a realtime of period/2) and the clock
    starting high, so that the first rising edge comes a full period after
    time 0 (edge numbering is unchanged);
  * every run switches the testbench's in_ready probe off with its plusarg
    (PROBE_OFF, passed through the harness's run_args; docs/DESIGN.md 5).
    The probe inverts in_valid for a tenth of the period from each falling
    edge; behind the wrapper's input delay below (0.2 x period, longer than
    the pulse, which the delay therefore filters) the core would not see it,
    and a pulse that did reach it, at 0.7 to 0.8 x period, would leave
    in_valid's paths less time than the sign-off grants them.  The rule the
    probe enforces (in_ready does not follow in_valid combinationally) is
    therefore not checked on the routed netlists;
  * a wrapper module park_core delays every data input by the STA input
    delay (0.2 x period, the value of the SDC) before the routed netlist,
    which the wrapper instantiates as park_core_pnr.  The testbench drives
    inputs right at the clock edge; without that delay the propagated clock
    of the routed netlist (insertion delay) would let an input flop capture
    the new value one edge early, a situation the STA excludes by its input
    delay.  The wrapper also calls $sdf_annotate on the routed instance.

The harness itself is used unchanged and read-only from --harness-root
(default: this repository); its build and scratch directories are redirected
to build/pnr/gls/ so nothing is written there.  Results go to
results/pnr/gls.csv and results/pnr/gls_log.txt (scrubbed simulator lines
about SDF annotation and timing checks).

    python pnr/gls_pnr.py --harness-root <checkout> [--random 4000]
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import json
import re
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BUILD_DIR = REPO_ROOT / "build" / "pnr" / "gls"
RESULTS_DIR = REPO_ROOT / "results" / "pnr"
sys.path.insert(0, str(REPO_ROOT / "pnr"))

import parse_pnr  # noqa: E402

IO_DELAY_FRACTION = 0.20         # syn/dc_synth.tcl: input and output delay = 20 % of the period
TB_CLOCK_LINE = "    localparam int CLK_HALF_PERIOD = 5;      // ns; 10 ns clock"
TB_CLOCK_INIT = "    logic               clk      = 1'b0;"
# The testbench plusarg that switches its in_ready probe off (docs/DESIGN.md 5).
PROBE_OFF = "+probe=0"
# VCS messages worth keeping: SDF annotation summary and timing-check violations.
KEEP_LOG = re.compile(r"(SDF|sdf|Timing violation|\$setup|\$hold|\$width|\$recovery|\$removal)")
TIMING_VIOLATION = re.compile(r"Timing violation", re.IGNORECASE)


def import_harness(root: Path):
    for sub in ("model", "sim"):
        sys.path.insert(0, str(root / sub))
    import rtlsim
    import scoreboard
    import parkfx
    spec = importlib.util.spec_from_file_location("park_test_harness", root / "tests" / "test_harness.py")
    harness = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(harness)
    return rtlsim, scoreboard, parkfx, harness


def top_ports(netlist: str) -> list[tuple[str, str, str]]:
    """(direction, range, name) of the top module park_core's ports."""
    body = netlist.split("\nmodule park_core (", 1)[1]
    body = body.split(";", 1)[1].split("\nwire", 1)[0]
    ports = []
    for direction, rng, name in re.findall(r"^(input|output)\s+(\[\d+:\d+\])?\s*(\w+)\s*;", body, re.M):
        ports.append((direction, rng, name))
    return ports


SDF_CORNERS = {"max": ("MAXIMUM", "ss0p95v125c, Cmax"), "min": ("MINIMUM", "ff1p16vn40c, Cmin")}
# The routed netlist inside the testbench: tb_park_core.dut is the wrapper, u_pnr the netlist.
SAIF_SCOPE = "tb_park_core/dut/u_pnr"


# Why a run is simulated (gls.csv column run_role).
ROLE_COMMON = "common period"
ROLE_ACHIEVED = "achieved period"


def figure_targets(record: dict | None = None) -> list[tuple[str, str, str, str, str]]:
    """(campaign, run, config, period, role) of every configuration of the
    ladder campaign at its common period (the runs the layout figures and the
    power analysis use) and at its achieved period, the fastest at which it
    closes (a different layout, from the netlist synthesised at that period),
    each simulated at its own clock period.  A run that is both is listed once,
    with both roles."""
    record = parse_pnr.ladder_record("ladder") if record is None else record
    common = record.get("common_ps")
    if not common:
        sys.exit("build/pnr/ladder has no common period (run pnr/run_pnr.py ladder first)")
    achieved = record.get("achieved_ps", {})
    targets = []
    for config in record["configs"]:
        periods = {common: [ROLE_COMMON]}
        if achieved.get(config):
            periods.setdefault(achieved[config], []).append(ROLE_ACHIEVED)
        else:
            sys.exit(f"build/pnr/ladder/campaign.json has no achieved period for {config}")
        for period, roles in sorted(periods.items()):
            run = f"{config}_{period}ps"
            if not parse_pnr.run_outcome(parse_pnr.BUILD_DIR / "ladder" / run)["met"]:
                sys.exit(f"ladder/{run} did not close")
            targets.append(("ladder", run, config, f"{period / 1000:.3f}", " and ".join(roles)))
    return targets


def write_wrapper(netlist_path: Path, sdf_path: Path, out_dir: Path, period_ns: float, corner: str = "max",
                  saif: tuple[Path, int, int] | None = None) -> Path:
    """Routed netlist renamed park_core_pnr, plus a park_core wrapper with input delays and SDF.

    ``saif`` = (path, first_edge, stop_edge) also records the switching
    activity of the routed netlist over the clock cycles first_edge ..
    stop_edge - 1 (from 1 ps before rising edge first_edge to 1 ps before
    rising edge stop_edge; rising edge k is at (k + 1) x period, the
    testbench copy's clock starting high) and writes it as SAIF."""
    text = netlist_path.read_text()
    if text.count("\nmodule park_core (") != 1:
        raise ValueError(f"{netlist_path}: expected one top module park_core")
    ports = top_ports(text)
    names = {n for _, _, n in ports}
    if not {"clk", "rst", "in_valid", "in_ready", "mode", "theta", "x", "y", "out_valid", "u", "v"} <= names:
        raise ValueError(f"{netlist_path}: unexpected top-level ports {sorted(names)}")
    sdf_text = sdf_path.read_text()
    if sdf_text.count('(CELLTYPE "park_core")') != 1:
        raise ValueError(f"{sdf_path}: expected one top-level CELLTYPE entry")
    sdf_copy = out_dir / "park_core_pnr.sdf"
    sdf_copy.write_text(sdf_text.replace('(CELLTYPE "park_core")', '(CELLTYPE "park_core_pnr")'))
    delay = IO_DELAY_FRACTION * period_ns
    lines = ["`timescale 1ns/1ps",
             text.replace("\nmodule park_core (", "\nmodule park_core_pnr ("),
             "",
             "`timescale 1ns/1ps",
             "// Wrapper written by pnr/gls_pnr.py: data inputs arrive "
             f"{delay:.3f} ns ({IO_DELAY_FRACTION:.2f} x {period_ns:.3f} ns) after the clock edge,",
             "// as the STA input delay assumes; the routed netlist is annotated with its SDF.",
             f"module park_core ({', '.join(n for _, _, n in ports)});"]
    for direction, rng, name in ports:
        lines.append(f"    {direction} {rng + ' ' if rng else ''}{name};")
    conns = []
    for direction, rng, name in ports:
        if direction == "input" and name != "clk":
            lines.append(f"    wire {rng + ' ' if rng else ''}{name}_d;")
            lines.append(f"    assign #({delay:.4f}) {name}_d = {name};")
            conns.append(f".{name}({name}_d)")
        else:
            conns.append(f".{name}({name})")
    lines.append(f"    park_core_pnr u_pnr ({', '.join(conns)});")
    lines.append(f'    initial $sdf_annotate("{sdf_copy}", u_pnr, , "{out_dir / "sdf_annotate.log"}", '
                 f'"{SDF_CORNERS[corner][0]}");')
    if saif is not None:
        path, first, stop = saif
        if not 1 <= first < stop:
            raise ValueError(f"SAIF window {first}..{stop} is empty")
        start_ns = (first + 1) * period_ns - 0.001
        length_ns = (stop - first) * period_ns
        lines += [
            "    // switching activity of the routed netlist, clock cycles "
            f"{first} .. {stop - 1} (written by pnr/gls_pnr.py)",
            "    initial begin",
            '        $set_gate_level_monitoring("on");',
            "        $set_toggle_region(u_pnr);",
            f"        #({start_ns:.4f});",
            "        $toggle_start;",
            f"        #({length_ns:.4f});",
            "        $toggle_stop;",
            f'        $toggle_report("{path}", 1.0e-12, "{SAIF_SCOPE.replace("/", ".")}");',
            "    end",
        ]
    lines.append("endmodule")
    out = out_dir / "park_core_gls.v"
    out.write_text("\n".join(lines) + "\n")
    return out


def testbench_sha256(tb_src: Path) -> dict[str, str]:
    """SHA-256 of the harness's testbench the runs copy, under its repository
    path (results records carry it; tests/test_provenance.py checks it)."""
    return {"tb/tb_park_core.sv": hashlib.sha256(Path(tb_src).read_bytes()).hexdigest()}


def write_testbench(tb_src: Path, out_dir: Path, period_ns: float) -> Path:
    text = tb_src.read_text()
    if text.count(TB_CLOCK_LINE) != 1:
        raise ValueError(f"{tb_src}: clock line not found; the testbench changed, update gls_pnr.py")
    half = period_ns / 2
    text = text.replace(TB_CLOCK_LINE, f"    localparam realtime CLK_HALF_PERIOD = {half:.4f};  "
                                       f"// ns; {period_ns:.3f} ns clock (gls_pnr.py copy)")
    # Start the clock high, so the first rising edge comes one full period after
    # time 0 (with clk = 0 it comes after half a period, and the inputs set at
    # time 0 would have half a cycle to reach the first flip-flops).
    if text.count(TB_CLOCK_INIT) != 1:
        raise ValueError(f"{tb_src}: clock declaration not found; update gls_pnr.py")
    text = text.replace(TB_CLOCK_INIT, "    logic               clk      = 1'b1;   // gls_pnr.py copy: first rising edge at one period")
    out = out_dir / "tb_park_core.sv"
    out.write_text(text)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--harness-root", type=Path, default=REPO_ROOT,
                    help="checkout holding model/, sim/, tb/, tests/ (default: this repository)")
    ap.add_argument("--random", type=int, default=4000, help="random transactions per netlist")
    ap.add_argument("--seed", type=int, default=None, help="random seed (default: manifest random_regression)")
    ap.add_argument("--corners", nargs="+", default=list(SDF_CORNERS), choices=list(SDF_CORNERS),
                    help="SDF delay corners to simulate (default: both)")
    ap.add_argument("--run", action="append", default=[],
                    help="CAMPAIGN/CONFIG_PERIODps under build/pnr/ instead of the figure runs (repeatable); "
                         "results then go to build/pnr/gls/ only")
    args = ap.parse_args()
    root = args.harness_root.resolve()
    rtlsim, scoreboard, parkfx, harness = import_harness(root)
    # Keep every build product of the harness under build/pnr/gls/.
    rtlsim.BUILD_ROOT = BUILD_DIR / "harness_build"
    rtlsim.RUN_ROOT = BUILD_DIR / "harness_run"
    tb_original = rtlsim.TESTBENCH
    manifest = json.loads((REPO_ROOT / "params" / "manifest.json").read_text())
    seed = args.seed if args.seed is not None else manifest["seeds"]["random_regression"]

    # Capture the simulator log of each run before the harness removes it.
    captured: list[str] = []
    original_log_failure = rtlsim._log_failure

    def log_failure(path):
        try:
            captured.append(Path(path).read_text(errors="replace"))
        except OSError:
            pass
        return original_log_failure(path)

    rtlsim._log_failure = log_failure

    if args.run:
        targets = []
        for spec in args.run:
            campaign, run_name = spec.split("/")
            config, period_ps = run_name.rsplit("_", 1)
            targets.append((campaign, run_name, config, f"{int(period_ps[:-2]) / 1000:.3f}", "requested"))
        out_dir = BUILD_DIR
    else:
        targets = figure_targets()
        out_dir = RESULTS_DIR
    scrub = parse_pnr.make_scrubber()
    out_rows, log_lines = [], []
    import numpy as np
    for (campaign, run_name, config, period_text, role), corner in [(tg, c) for tg in targets for c in args.corners]:
        run_dir = parse_pnr.BUILD_DIR / campaign / run_name
        row = {"campaign": campaign, "config": config, "period_constraint_ns": period_text, "sdf_corner": corner,
               "run_role": role}
        period = float(period_text)
        runner = json.loads((run_dir / "runner.json").read_text())["config"]
        try:
            cfg = parkfx.Config(runner["arch"], lut_bits=int(runner["lut_bits"]), n_iter=int(runner["n_iter"]),
                                unroll=int(runner.get("unroll", 1)))
        except (ValueError, TypeError) as exc:
            print(f"{run_name}: no integer oracle for this configuration ({exc}); skipped")
            continue
        work = BUILD_DIR / f"{run_name}_{corner}"
        work.mkdir(parents=True, exist_ok=True)
        netlist = write_wrapper(run_dir / "icc" / "park_core_pnr.v", run_dir / "icc" / "park_core_pnr.sdf",
                                work, period, corner)
        rtlsim.TESTBENCH = write_testbench(tb_original, work, period)
        kind = (f"SDF-annotated gate level (VCS, SAED32 cell models, IC Compiler post-route SDF, "
                f"{corner} delays, {SDF_CORNERS[corner][1]}), cell timing checks on, clock {period:.3f} ns, "
                f"inputs {IO_DELAY_FRACTION * period:.3f} ns after the edge, registers not initialised, "
                f"in_ready probe off")
        t0 = time.time()
        captured.clear()
        commands = [cmd for seg in harness.PROTOCOL.values() for cmd in [*seg, ("D",)]]
        events = rtlsim.run_batch(cfg, commands, gls_netlist=netlist, allow_errors=True,
                                  run_args=[PROBE_OFF])
        rep = scoreboard.check_events(cfg, events)
        logs = list(captured)
        out_rows.append({**result_row(row, "protocol (tests/test_harness.py)", kind, rep, logs, time.time() - t0),
                         **sdf_stats(work / "sdf_annotate.log"), **role_col(row)})
        print(f"{run_name} {corner}: protocol {'ok' if rep.ok else 'FAILED'}\n{rep.summary()}")

        rng = np.random.default_rng(seed)
        n = args.random
        mode = rng.integers(0, 2, n)
        theta = rng.integers(0, 1 << 16, n)
        x, y = rng.integers(-(1 << 15), 1 << 15, (2, n))
        gap = rng.integers(0, 3, n)
        t0 = time.time()
        captured.clear()
        try:
            stream = rtlsim.run_stream(cfg, mode, theta, x, y, gap, gls_netlist=netlist,
                                       run_args=[PROBE_OFF])
            rep = scoreboard.check_stream(cfg, mode, theta, x, y, stream)
            out_rows.append({**result_row(row, f"random ({n} transactions, seed {seed}, gaps 0..2)", kind, rep,
                                          list(captured), time.time() - t0),
                             **sdf_stats(work / "sdf_annotate.log"), **role_col(row)})
            print(f"{run_name} {corner}: random {'ok' if rep.ok else 'FAILED'}\n{rep.summary()}")
        except rtlsim.RtlSimError as exc:
            out_rows.append({**base_cols(row), "scenario": f"random ({n} transactions, seed {seed})",
                             "simulation": kind, "ok": "no", "error": scrub(str(exc).splitlines()[0]),
                             **role_col(row)})
            print(f"{run_name} {corner}: random FAILED: {exc}")
        for text in captured or logs:
            for line in text.splitlines():
                if KEEP_LOG.search(line):
                    log_lines.append(f"{run_name} {corner}: {scrub(line.strip())}")
    columns: list[str] = []
    for r in out_rows:
        columns += [k for k in r if k not in columns]
    for r in out_rows:     # an unannotated or partly annotated netlist does not count
        if r.get("sdf_annotated") != "yes" or r.get("sdf_other_errors") != 0:
            r["ok"] = "no"
    out_dir.mkdir(parents=True, exist_ok=True)
    with open(out_dir / "gls.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=columns, lineterminator="\n")
        w.writeheader()
        w.writerows(out_rows)
    (out_dir / "gls_log.txt").write_text(
        "Simulator lines about SDF annotation and timing checks (pnr/gls_pnr.py, scrubbed)\n"
        + "\n".join(dict.fromkeys(log_lines)) + "\n")
    (out_dir / "gls_record.json").write_text(json.dumps(
        {"step": "post-route functional check (pnr/gls_pnr.py)",
         "runs": [f"{t[0]}/{t[1]} {c}" for t in targets for c in args.corners],
         "sources_sha256": testbench_sha256(tb_original),
         "testbench_copy": "the clock lines only (write_testbench); every run passes "
                           f"{PROBE_OFF} through the harness's run_args"},
        indent=1, sort_keys=True) + "\n")
    parse_pnr.assert_clean([out_dir / "gls.csv", out_dir / "gls_log.txt", out_dir / "gls_record.json"])
    bad = [r for r in out_rows if r["ok"] != "yes"]
    if bad:
        sys.exit(f"{len(bad)} gate-level check(s) failed; see results/pnr/gls.csv")


def sdf_stats(log: Path) -> dict:
    """Counts from the $sdf_annotate log: negative hold limits clamped to 0 (VCS
    without +neg_tchk; this makes the hold checks stricter, not looser) and any
    other annotation error or warning (e.g. an instance the SDF names but the
    netlist lacks)."""
    text = log.read_text(errors="replace") if log.exists() else ""
    clamped = len(re.findall(r"Negative HOLD value replaced by 0", text))
    total = re.search(r"Total errors:\s+(\d+)", text)
    warnings = re.search(r"Total warnings:\s+(\d+)", text)
    errors = int(total.group(1)) if total else -1
    return {"sdf_annotated": "yes" if "SDF annotation completed" in text else "no",
            "sdf_negative_hold_clamped": clamped,
            "sdf_other_errors": errors - clamped if errors >= 0 else "",
            "sdf_warnings": int(warnings.group(1)) if warnings else ""}


def base_cols(row: dict) -> dict:
    return {"campaign": row["campaign"], "config": row["config"],
            "period_constraint_ns": row["period_constraint_ns"], "sdf_corner": row["sdf_corner"]}


def role_col(row: dict) -> dict:
    """run_role, appended after the original columns of gls.csv."""
    return {"run_role": row["run_role"]}


def result_row(row: dict, scenario: str, kind: str, rep, logs: list[str], wall: float) -> dict:
    timing_violations = sum(len(TIMING_VIOLATION.findall(t)) for t in logs)
    return {
        **base_cols(row), "scenario": scenario, "simulation": kind,
        "accepted": rep.accepted, "delivered": rep.delivered, "flushed_by_reset": rep.flushed,
        "mismatches": len(rep.mismatches), "latency_errors": len(rep.latency_errors),
        "lost": len(rep.lost), "stale": len(rep.stale), "unexpected": len(rep.unexpected),
        "tb_errors": len(rep.tb_errors), "protocol_errors": len(rep.protocol_errors),
        "latency_cycles": (f"{int(rep.latencies.min())}" if rep.latencies.size and rep.latencies.min() == rep.latencies.max()
                           else (f"{int(rep.latencies.min())}..{int(rep.latencies.max())}" if rep.latencies.size else "")),
        "timing_check_violations": timing_violations,
        "ok": "yes" if rep.ok and timing_violations == 0 and rep.accepted > 0 else "no",
        "error": "",
        "wall_s": f"{wall:.1f}",
    }


if __name__ == "__main__":
    main()
