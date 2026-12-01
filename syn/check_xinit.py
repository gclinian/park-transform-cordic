#!/usr/bin/env python3
"""Gate-level runs of the xinit netlists from unknown and from defined register values.

    python syn/check_xinit.py

The xinit campaign of syn/run_synth.py writes the netlists of XINIT_NETLISTS
(fold14u4) at their achieved period without handing them to the regression,
because tests/test_gls.py fails on them: started, as the regression starts
every netlist, with every flip-flop unknown, its outputs stay unknown
(run_synth.REGRESSION_NETLISTS says why).  This script records that, and
whether the same netlist computes the integer oracle's results once its
flip-flops start from defined values:

  start x      the regression's own gate-level run (tests/test_gls.py): every
               flip-flop starts unknown;
  start 0, 1   compiled with +vcs+initreg+random and run with +vcs+initreg+0
               or +1: every register bit of the netlist and of the cell models
               starts at 0 or 1;
  start seed N the same with +vcs+initreg+N: every bit starts at a value
               drawn from seed N.

Every start runs the stimuli of tests/test_gls.py (the protocol scenario, the
directed batch, the two seeded random streams of GLS_PER_MODE requests per
mode and part) on VCS, and is scored as tests/test_gls.py scores it: every
output equal to the integer oracle, latency and II of the contract, no
testbench error.  Only the start value differs between the runs.

The harness (sim/rtlsim.py) has no option for extra compile or run arguments,
so the initialised runs wrap its compile and run command builders while they
run; the testbench, cell models, netlist and stimuli are the regression's.

Writes build/syn/xinit/xinit_check.json; syn/parse_reports.py turns it into
results/synth/xinit_check.csv.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
for sub in ("syn", "model", "sim", "tests"):
    if str(REPO_ROOT / sub) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT / sub))

import run_synth  # noqa: E402

XINIT_DIR = run_synth.BUILD_DIR / "xinit"
OUT = XINIT_DIR / "xinit_check.json"
SIM = "vcs"                       # +vcs+initreg is a VCS option
COMPILE_INIT = "+vcs+initreg+random"
SEEDS = (12345, 777)              # arbitrary; any defined start must give the oracle's results
STARTS = ("x", "0", "1", *(f"seed {s}" for s in SEEDS))


def run_option(start: str) -> str:
    return "" if start == "x" else f"+vcs+initreg+{start.split()[-1]}"


@contextlib.contextmanager
def initialised(start: str):
    """While active, gate-level builds of rtlsim compile with COMPILE_INIT into
    a directory of their own and every run gets the start's +vcs+initreg value."""
    import rtlsim
    if start == "x":
        yield
        return
    compile_command, run_command, build_dir = rtlsim._compile_command, rtlsim._run_command, rtlsim.build_dir

    def compile_init(cfg, sim, out, gls_netlist, extra_defines=None):
        argv, watched = compile_command(cfg, sim, out, gls_netlist, extra_defines)
        return [*argv, COMPILE_INIT], watched

    def run_init(sim, built, plusargs, log):
        return run_command(sim, built, [*plusargs, run_option(start)], log)

    def build_dir_init(cfg, sim="vcs", gls_netlist=None, extra_defines=None):
        path = build_dir(cfg, sim, gls_netlist, extra_defines)
        return path.with_name(path.name + "-initreg")

    rtlsim._compile_command, rtlsim._run_command, rtlsim.build_dir = compile_init, run_init, build_dir_init
    try:
        yield
    finally:
        rtlsim._compile_command, rtlsim._run_command, rtlsim.build_dir = compile_command, run_command, build_dir


def tally(lines: list[str]) -> dict[str, int]:
    """Outputs of one event stream: all, unknown (u or v not a number), those
    equal to u = v = 0, and the accepted requests with x = y = 0."""
    outputs = [ln.split() for ln in lines if ln.startswith("O ")]
    accepts = [ln.split() for ln in lines if ln.startswith("A ")]
    unknown = sum(any(not f.lstrip("-").isdigit() for f in o[2:]) for o in outputs)
    return {"outputs": len(outputs), "unknown": unknown,
            "zero_outputs": sum(o[2:] == ["0", "0"] for o in outputs),
            "zero_requests": sum(a[5:7] == ["0", "0"] for a in accepts)}


@contextlib.contextmanager
def counting_outputs(counts: dict):
    """While active, the harness's event parser tallies (``tally``) the events of
    every run it parses, per job (the thread-local ``job`` the yielded object
    carries), before parsing them as the harness does, which stops at the
    first unknown value.  Batch runs always pass through it; a stream run only
    when the testbench reported an error."""
    import threading
    import rtlsim
    parse, lock, local = rtlsim.parse_events, threading.Lock(), threading.local()

    def counting(lines):
        lines = list(lines)
        with lock:
            counts[getattr(local, "job", "other")] = tally(lines)
        return parse(lines)

    rtlsim.parse_events = counting
    try:
        yield local
    finally:
        rtlsim.parse_events = parse


def netlist_sha256(path: Path) -> str:
    """SHA-256 without DC's date line (as tests/test_gls.py records it)."""
    lines = [ln for ln in path.read_bytes().splitlines(keepends=True) if not ln.startswith(b"// Date")]
    return hashlib.sha256(b"".join(lines)).hexdigest()


def first_error(text: str, scrub) -> str:
    """The testbench's first reported error of an RtlSimError, without paths."""
    lines = [ln.strip() for ln in text.splitlines()]
    errors = [ln for ln in lines if ln.startswith("E ")]
    picked = errors[0] if errors else (lines[0] if lines else "")
    count = next((ln for ln in lines if "testbench reported" in ln), "")
    count = count.split("testbench reported", 1)[1].strip() if count else ""
    return scrub(f"{count}: {picked}" if count else picked)


def run_start(cfg, netlist: Path, start: str, scrub) -> dict:
    """All gate-level stimuli of tests/test_gls.py from one start value, scored."""
    import rtlsim
    import scoreboard
    import test_arith
    import test_gls
    import test_protocol
    import test_random
    record = {"start": start, "compile_option": "" if start == "x" else COMPILE_INIT,
              "run_option": run_option(start)}
    parts = test_gls.random_parts(cfg)
    counts: dict = {}
    with initialised(start), counting_outputs(counts) as local:
        # Compile once before the three runs share the build.
        try:
            rtlsim.build(cfg, SIM, netlist)
        except rtlsim.RtlSimError as exc:
            return {**record, "outcome": "compile failed", "detail": first_error(str(exc), scrub)}
        jobs = {"protocol": lambda: test_protocol.run_protocol(cfg, SIM, gls_netlist=netlist),
                "directed": lambda: test_arith.run_directed(cfg, SIM, gls_netlist=netlist),
                "random": lambda: test_random.run_parts(cfg, SIM, parts, gls_netlist=netlist)}

        def tagged(name):
            local.job = name
            return jobs[name]()
        with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
            futures = {name: pool.submit(tagged, name) for name in jobs}
        results, errors = {}, {}
        for name, fut in futures.items():
            try:
                results[name] = fut.result()
            except rtlsim.RtlSimError as exc:
                errors[name] = first_error(str(exc), scrub)
    if "random" in results and "random" not in counts:
        # A stream run that the testbench did not object to is never parsed line by line.
        s = results["random"]
        req = {k: np.concatenate([p[k] for p in parts.values()]) for k in ("x", "y")}
        counts["random"] = {"outputs": len(s.u), "unknown": 0,
                            "zero_outputs": int(((s.u == 0) & (s.v == 0)).sum()),
                            "zero_requests": int(((req["x"] == 0) & (req["y"] == 0)).sum())}
    record["outputs_per_run"] = counts
    for key in ("outputs", "unknown", "zero_outputs", "zero_requests"):
        record[f"total_{key}"] = sum(c[key] for c in counts.values())
    if errors:
        return {**record, "outcome": "testbench error",
                "detail": "; ".join(f"{k}: {v}" for k, v in errors.items()),
                "runs_with_error": sorted(errors)}
    reports = {"protocol": scoreboard.check_events(cfg, results["protocol"]),
               "directed": scoreboard.check_events(cfg, results["directed"])}
    full_rate = test_protocol.full_rate_intervals(test_protocol.split_segments(cfg, results["protocol"]))
    for part, stream in test_random.split_stream(parts, results["random"]).items():
        req = parts[part]
        reports[part] = scoreboard.check_stream(cfg, req["mode"], req["theta"], req["x"], req["y"], stream)
    latencies = sorted({int(n) for r in reports.values() for n in r.latencies})
    intervals = sorted({int(n) for n in full_rate.tolist()})
    ok = all(r.ok for r in reports.values()) and latencies == [cfg.latency] and intervals == [cfg.ii]
    return {**record, "outcome": "oracle" if ok else "mismatch",
            "transactions": sum(r.accepted for r in reports.values()),
            "mismatches": sum(len(r.mismatches) for r in reports.values()),
            "latency_cycles": latencies, "ii_cycles": intervals,
            "contract_latency_cycles": cfg.latency, "contract_ii_cycles": cfg.ii,
            "detail": "" if ok else "; ".join(f"{k}: {r.summary().splitlines()[0]}" for k, r in reports.items()
                                              if not r.ok)}


def main() -> None:
    import rtlsim
    from parkfx import Config
    from parse_reports import scrubber
    if shutil.which("vcs") is None:
        sys.exit("vcs is not on PATH (source env.sh)")
    rec_path = XINIT_DIR / "campaign.json"
    if not rec_path.exists():
        sys.exit("no xinit campaign under build/syn (python syn/run_synth.py xinit)")
    rec = json.loads(rec_path.read_text())
    scrub = scrubber()
    out = {"simulator": rtlsim.simulator_version(SIM), "starts": list(STARTS), "netlists": []}
    for name in rec["configs"]:
        period = rec["periods_ps"][name]
        run_dir = XINIT_DIR / f"{name}_{period}ps"
        netlist = run_dir / "park_core.v"
        if not netlist.is_file():
            sys.exit(f"{netlist.relative_to(REPO_ROOT)} is missing (python syn/run_synth.py xinit)")
        cfg = Config.from_name(name)
        runs = []
        for start in STARTS:
            print(f"[xinit] {name} from start {start}", flush=True)
            runs.append(run_start(cfg, netlist, start, scrub))
            print(f"[xinit] {name} start {start}: {runs[-1]['outcome']}", flush=True)
        out["netlists"].append({"config": name, "campaign": "xinit", "period_ps": period,
                                "netlist": str(netlist.relative_to(REPO_ROOT)),
                                "netlist_sha256": netlist_sha256(netlist),
                                "rtl_sha256": json.loads((XINIT_DIR / "rtl_snapshot" / "hashes.json").read_text()),
                                "runs": runs})
    OUT.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
    print(f"wrote {OUT.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
