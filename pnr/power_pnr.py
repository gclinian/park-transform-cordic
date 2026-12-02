#!/usr/bin/env python3
"""Post-route power of the placed-and-routed park_core netlists (PrimePower).

For every configuration of the ladder campaign at its common period (the runs
the layout figures show), this

  1. simulates IC Compiler's routed netlist with its SDF (slow-corner delays,
     ss0p95v125c with Cmax) on the project's harness, exactly as
     pnr/gls_pnr.py does, over a continuous stream: one request offered on
     every cycle the core accepts one (gap 0), --transforms requests of
     tests/test_random.py's unit-disk generator (seed unit_disk of
     params/manifest.json, both modes), the stimulus of the gate-level
     track's power estimates (syn/gls/power.py, workload "stream");
     the events are checked against the integer oracle;
  2. runs the same stream again with the switching activity of the routed
     netlist recorded as SAIF over a window that starts at the acceptance of
     request ceil(latency / II), when the pipeline is full, and ends at the
     acceptance of the last request: a whole number of initiation intervals,
     each with one input and one output transfer; the events must equal
     those of step 1;
  3. runs PrimePower (pnr/pt_power.tcl: PrimeTime with power analysis,
     averaged mode) on the routed netlist with IC Compiler's Cmax parasitics,
     the slow-corner library, the run's SDC with a propagated clock, and the
     SAIF.

Energy per transform = total power x clock period x II (parse_pnr.py,
power.csv).  Everything goes to build/pnr/ladder/<run>/power/ (window.json,
reports/, run_info.txt); pnr/parse_pnr.py copies the scrubbed reports to
results/pnr/raw/ and writes results/pnr/power.csv from them.

    python pnr/power_pnr.py [--harness-root <checkout>] [--transforms 5000]
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BUILD_DIR = REPO_ROOT / "build" / "pnr" / "power"
PT_POWER = REPO_ROOT / "pnr" / "pt_power.tcl"
sys.path.insert(0, str(REPO_ROOT / "pnr"))
sys.path.insert(0, str(REPO_ROOT / "syn"))

import gls_pnr  # noqa: E402  (wrapper, testbench copy, harness import)
import parse_pnr  # noqa: E402
import run_synth  # noqa: E402  (license failure pattern, Tcl quoting)

TRANSFORMS = 5000
CORNER = "max"                 # SDF delays of the slow corner, the corner of the power analysis
LICENSE_RETRIES = 5
LICENSE_PAUSE_S = 60


def load_test_random(root: Path):
    spec = importlib.util.spec_from_file_location("park_test_random", root / "tests" / "test_random.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def stream_commands(test_random, rtlsim, n: int) -> tuple[list[tuple], str]:
    """n unit-disk requests at full rate (gap 0), after the stream's reset."""
    req = test_random.stream_part("unit_disk", n // 2, 0)
    rows = zip(req["mode"], req["theta"], req["x"], req["y"], req["gap"])
    seed = test_random.SEEDS[test_random.PARTS["unit_disk"]]
    commands = [("R", rtlsim.STREAM_RESET_EDGES), *(("T", *map(int, r)) for r in rows), ("D",)]
    return commands, (f"{n} requests at full rate (gap 0), vectors uniform on the unit disk, phase codes "
                      f"uniform, {n // 2} per mode (tests/test_random.py stream_part('unit_disk'), seed {seed})")


def window(cfg, events, rtlsim, n: int) -> dict:
    """SAIF window: from the acceptance of request ceil(latency / II) to that of the last request."""
    accepts = [e.cycle for e in events if isinstance(e, rtlsim.Accept)]
    if len(accepts) != n or {b - a for a, b in zip(accepts, accepts[1:])} != {cfg.ii}:
        raise SystemExit(f"{cfg.name}: the stream is not accepted at II = {cfg.ii}")
    first = math.ceil(cfg.latency / cfg.ii)
    return {"first_edge": accepts[first], "stop_edge": accepts[-1], "cycles": accepts[-1] - accepts[first],
            "transforms": n - 1 - first, "first_request": first, "ii": cfg.ii, "latency": cfg.latency}


def run_pt(run_dir: Path, saif: Path, out: Path) -> dict:
    settings = {"NETLIST": run_dir / "icc" / "park_core_pnr.v", "SPEF": run_dir / "icc" / "park_core_pnr.spef.max",
                "SDC": run_dir / "constraints.sdc", "SAIF": saif, "SAIF_SCOPE": gls_pnr.SAIF_SCOPE,
                "OUT_DIR": "."}
    cmd = ["pt_shell", "-no_init", "-x",
           "; ".join(f"set {k} {run_synth.tcl_word(v)}" for k, v in settings.items())
           + f"; source {run_synth.tcl_word(PT_POWER)}"]
    for attempt in range(LICENSE_RETRIES + 1):
        for name in ("reports", "run_info.txt"):
            target = out / name
            if target.is_dir():
                shutil.rmtree(target)
            elif target.exists():
                target.unlink()
        (out / "command.json").write_text(json.dumps({"argv": cmd}, indent=1) + "\n")
        t0 = time.time()
        with open(out / "pt.log", "w") as log:
            subprocess.run(cmd, cwd=out, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                           timeout=3600)
        wall = time.time() - t0
        text = (out / "pt.log").read_text(errors="replace")
        if parse_pnr.stage_done(out):
            return {"wall_s": round(wall, 1), "license_retries": attempt,
                    "licenses": sorted(set(re.findall(r"Checked out license '([\w-]+)'", text)))}
        if not run_synth.LICENSE_FAILURE.search(text) or attempt == LICENSE_RETRIES:
            break
        print(f"  {out.parent.name}: PrimeTime license checkout failed, retry in {LICENSE_PAUSE_S} s", flush=True)
        time.sleep(LICENSE_PAUSE_S)
    raise SystemExit(f"{out.parent.name}: PrimePower did not finish; see {out / 'pt.log'}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--harness-root", type=Path, default=REPO_ROOT,
                    help="checkout holding model/, sim/, tb/, tests/ (default: this repository)")
    ap.add_argument("--transforms", type=int, default=TRANSFORMS, help="requests in the stream")
    ap.add_argument("--configs", nargs="*", help="only these configurations (default: every figure run)")
    ap.add_argument("--run", action="append", default=[],
                    help="CAMPAIGN/CONFIG_PERIODps under build/pnr/ instead of the figure runs (repeatable)")
    args = ap.parse_args()
    root = args.harness_root.resolve()
    rtlsim, scoreboard, parkfx, _ = gls_pnr.import_harness(root)
    rtlsim.BUILD_ROOT = BUILD_DIR / "harness_build"
    rtlsim.RUN_ROOT = BUILD_DIR / "harness_run"
    tb_original = rtlsim.TESTBENCH
    # keep each simulator log for its timing-check violations (as pnr/gls_pnr.py does)
    captured: list[str] = []
    original_log_failure = rtlsim._log_failure

    def log_failure(path):
        try:
            captured.append(Path(path).read_text(errors="replace"))
        except OSError:
            pass
        return original_log_failure(path)

    rtlsim._log_failure = log_failure
    test_random = load_test_random(root)
    commands, stimulus = stream_commands(test_random, rtlsim, args.transforms)
    failures = []
    # the common-period runs (the layout figures), not the achieved-period runs gls_pnr.py also simulates
    targets = [t[:4] for t in gls_pnr.figure_targets() if gls_pnr.ROLE_COMMON in t[4]] if not args.run else [
        (spec.split("/")[0], spec.split("/")[1], spec.split("/")[1].rsplit("_", 1)[0],
         f"{int(spec.rsplit('_', 1)[1][:-2]) / 1000:.3f}") for spec in args.run]
    for campaign, run_name, config, period_text in targets:
        if args.configs and config not in args.configs:
            continue
        run_dir = parse_pnr.BUILD_DIR / campaign / run_name
        runner = json.loads((run_dir / "runner.json").read_text())["config"]
        cfg = parkfx.Config(runner["arch"], lut_bits=int(runner["lut_bits"]), n_iter=int(runner["n_iter"]),
                            unroll=int(runner.get("unroll", 1)))
        period = float(period_text)
        out = run_dir / "power"
        if out.exists():
            shutil.rmtree(out)
        out.mkdir(parents=True)
        work = BUILD_DIR / run_name
        if work.exists():
            shutil.rmtree(work)
        work.mkdir(parents=True)
        t0 = time.time()
        captured.clear()
        # 1. the stream, checked against the oracle
        netlist = gls_pnr.write_wrapper(run_dir / "icc" / "park_core_pnr.v", run_dir / "icc" / "park_core_pnr.sdf",
                                        work, period, CORNER)
        rtlsim.TESTBENCH = gls_pnr.write_testbench(tb_original, work, period)
        events = rtlsim.run_batch(cfg, commands, gls_netlist=netlist, allow_errors=True,
                                  run_args=[gls_pnr.PROBE_OFF])
        rep = scoreboard.check_events(cfg, events)
        win = window(cfg, events, rtlsim, args.transforms)
        # 2. the same stream with the SAIF window
        saif_dir = work / "saif"
        saif_dir.mkdir()
        saif = saif_dir / "stream.saif"
        netlist_saif = gls_pnr.write_wrapper(run_dir / "icc" / "park_core_pnr.v",
                                             run_dir / "icc" / "park_core_pnr.sdf", saif_dir, period, CORNER,
                                             saif=(saif, win["first_edge"], win["stop_edge"]))
        rtlsim.TESTBENCH = gls_pnr.write_testbench(tb_original, saif_dir, period)
        events_saif = rtlsim.run_batch(cfg, commands, gls_netlist=netlist_saif, allow_errors=True,
                                       run_args=[gls_pnr.PROBE_OFF])
        sim_wall = time.time() - t0
        violations = sum(len(gls_pnr.TIMING_VIOLATION.findall(text)) for text in captured)
        if not saif.exists():
            raise SystemExit(f"{run_name}: the simulation wrote no SAIF ({saif})")
        sdf = gls_pnr.sdf_stats(saif_dir / "sdf_annotate.log")
        # 3. PrimePower
        pt = run_pt(run_dir, saif, out)
        record = {
            "config": config, "campaign": campaign, "run": run_name, "period_ns": period_text,
            "stimulus": stimulus, "transforms_requested": args.transforms,
            "sdf_corner": f"{CORNER} ({gls_pnr.SDF_CORNERS[CORNER][1]})",
            "window": win, "saif_scope": gls_pnr.SAIF_SCOPE,
            "accepted": rep.accepted, "delivered": rep.delivered, "mismatches": len(rep.mismatches),
            "lost": len(rep.lost), "stale": len(rep.stale), "unexpected": len(rep.unexpected),
            "tb_errors": len(rep.tb_errors), "stream_ok": bool(rep.ok),
            "saif_run_events_equal": [str(e) for e in events] == [str(e) for e in events_saif],
            "sdf_annotated": sdf["sdf_annotated"], "sdf_other_errors": sdf["sdf_other_errors"],
            "timing_check_violations": violations, "simulator_and_compile_logs_checked": len(captured),
            "simulation_wall_s": round(sim_wall, 1), "pt_wall_s": pt["wall_s"],
            "pt_license_retries": pt["license_retries"], "licenses_checked_out": pt["licenses"],
            "scripts_sha256": {rel: run_synth.sha256(REPO_ROOT / rel)
                               for rel in ("pnr/pt_power.tcl", "pnr/power_pnr.py", "pnr/gls_pnr.py")},
            "sources_sha256": gls_pnr.testbench_sha256(tb_original),
        }
        (out / "window.json").write_text(json.dumps(record, indent=1, sort_keys=True) + "\n")
        ok = record["stream_ok"] and record["saif_run_events_equal"] and sdf["sdf_annotated"] == "yes" \
            and sdf["sdf_other_errors"] == 0 and violations == 0
        if not ok:
            failures.append(run_name)
        print(f"{run_name}: stream {'ok' if rep.ok else 'FAILED'}, SAIF window edges {win['first_edge']}.."
              f"{win['stop_edge'] - 1} ({win['transforms']} transforms), PrimePower done in {pt['wall_s']:.0f} s",
              flush=True)
    if failures:
        sys.exit(f"power runs with a failed stream or SAIF run: {failures}")


if __name__ == "__main__":
    main()
