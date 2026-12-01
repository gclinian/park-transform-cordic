#!/usr/bin/env python3
"""Run park_core from RTL to a routed, extracted and timed layout.

Synthesis and layout are separate stages in build/pnr/<campaign>/:

  syn/<config>_<syn period>ps/   Design Compiler with syn/dc_synth.tcl exactly as
        the synthesis track runs it (same script, same settings).  By default
        (--syn-period-ns match) every layout run gets the netlist synthesised
        at its own clock period, as the synthesis track's ladder does, so a
        post-route result at period P compares with the post-synthesis result
        at P.  With --syn-period-ns S every run of the campaign places the one
        netlist synthesised at S instead.
  <config>_<period>ps/           one layout run at one clock period:
        constraints.sdc  DC's SDC with the clock period and the I/O delays
                         (20 % of the period) rescaled to this period (an
                         unchanged copy when the netlist was synthesised at P)
        icc/  IC Compiler with pnr/icc_flow.tcl: floorplan, power plan,
              placement, clock tree, routing, post-route optimisation,
              fillers, extraction (Cmax and Cmin)
        pt/   PrimeTime with pnr/pt_signoff.tcl: post-route setup, hold and
              design rules on the slow corner, hold on the fast corner, of the
              routed netlist with the extracted parasitics, propagated clock

Commands (from the repository root, after `source env.sh`):

  python pnr/run_pnr.py ladder [--configs lut256 fold14 pipe14 rfold14 rpipe14]
        Walk the clock ladder per configuration, starting at --start-ns
        (1.900 ns, the synthesis track's common clock): downwards while runs
        close, upwards while they fail, until a closing period has a failing
        ladder neighbour below it (or the ladder ends).  Then find the common
        period: the smallest ladder period at which every configuration closes,
        running any configuration that has no run there yet.

  python pnr/run_pnr.py ladder --campaign repeat --at-common-of ladder
        Repeat the runs of campaign ladder at its common period from scratch.

  python pnr/run_pnr.py run --config NAME --period-ns P [--arch A --lut-bits M --n-iter N]
        One run.  NAME is a configuration of params/manifest.json; --arch,
        --lut-bits and --n-iter override its parameters (or define a
        configuration the manifest does not list).

  python pnr/run_pnr.py retire --campaign NAME --as NEW --reason TEXT
        Keep a campaign whose flow scripts have since changed: its directory
        is renamed (build/pnr/NEW/) and the reason recorded in its
        campaign.json; parse_pnr.py reports its runs under NEW, judged by the
        current outcome rule, and check_pnr.py matches its scripts to their
        committed versions.

A run "closes" when PrimeTime reports no negative setup or hold slack on
either corner and no design-rule violation, the router reports zero DRC
violations and no open net, and the power nets are fully connected
(parse_pnr.run_outcome).

At the start of a campaign the RTL files listed in <rtl-root>/rtl/files.f are
copied into build/pnr/<campaign>/rtl_snapshot/ with their SHA-256 hashes; every
run of the campaign reads that snapshot.  Finished stages are reused while the
snapshot hashes match.  A stage whose log shows a failed license checkout is
retried after a pause.  Wall-clock times per stage and per run go to
runner.json, campaign statistics to campaign.json.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "syn"))
sys.path.insert(0, str(REPO_ROOT / "pnr"))

import run_synth  # noqa: E402  (same DC invocation, snapshot and license handling)
import parse_pnr  # noqa: E402  (owns the report formats and the outcome rule)

DC_SCRIPT = REPO_ROOT / "syn" / "dc_synth.tcl"
ICC_SCRIPT = REPO_ROOT / "pnr" / "icc_flow.tcl"
PT_SCRIPT = REPO_ROOT / "pnr" / "pt_signoff.tcl"
MANIFEST = REPO_ROOT / "params" / "manifest.json"
BUILD_DIR = REPO_ROOT / "build" / "pnr"

# Declared clock ladder (ps).  The walk starts at START_PS.  It reaches down to
# 0.8 ns so that a core that closes faster than the multiplier designs (the
# rotators of docs/DESIGN.md 9.2) finds its own limit instead of stopping at
# theirs; a walk only visits the steps it needs.
LADDER_PS = [800, 900, 1000, 1100, 1200, 1300, 1400, 1500, 1600, 1700, 1800, 1900, 2000, 2100, 2200,
             2400, 2600, 2800, 3000]
START_PS = 1900          # the synthesis track's common clock
# The five default designs: the brief's three defaults (params/manifest.json)
# and their rotator counterparts (docs/DESIGN.md 9.4).
ROTATOR_DEFAULTS = ["rfold14", "rpipe14"]
MARGIN_OVERRIDE: str | None = None   # --impl-margin-ns; None keeps pnr/icc_flow.tcl's MARGIN_NS
LICENSE_RETRY_PAUSE_S = 60
MAX_LICENSE_RETRIES = 5
# Wall-clock limit per tool run.  A finished IC Compiler run of this flow
# takes 1.5 to 4.5 min on the shared machine (run_times.csv); one whose
# router does not converge (pipe14 at 2.6 ns without margin: about 14,000
# shorts and spacing violations, iteration after iteration) would otherwise
# hold the campaign for hours.  A run stopped here is recorded as timed out
# (runner.json, status 'timeout') and counts as not met.
STAGE_TIMEOUT_S = {"dc": 1800, "icc": 1200, "pt": 600}
STAGES = ("syn", "icc", "pt")


def load_manifest() -> dict:
    return json.loads(MANIFEST.read_text())


def default_configs(manifest: dict) -> list[str]:
    """The configurations a ladder campaign places by default: the manifest's
    defaults and their rotator counterparts."""
    names = {c["name"] for c in manifest["configs"]}
    missing = [n for n in ROTATOR_DEFAULTS if n not in names]
    if missing:
        sys.exit(f"{missing} not in params/manifest.json")
    return list(manifest["defaults"]) + ROTATOR_DEFAULTS


def resolve_config(name: str, manifest: dict, arch: str | None = None,
                   lut_bits: int | None = None, n_iter: int | None = None) -> dict:
    """Manifest row of NAME with explicit overrides applied.

    The result always carries arch, lut_bits and n_iter; a name that the
    manifest does not list needs at least --arch.
    """
    row = next((dict(c) for c in manifest["configs"] if c["name"] == name), None)
    if row is None:
        if arch is None:
            sys.exit(f"{name} is not in params/manifest.json; give --arch (and its parameter)")
        row = {"name": name, "role": "override"}
    if arch is not None:
        row["arch"] = arch
    if lut_bits is not None:
        row["lut_bits"] = lut_bits
    if n_iter is not None:
        row["n_iter"] = n_iter
    if row["arch"] not in manifest["arch_codes"]:
        sys.exit(f"unknown architecture {row['arch']!r}; params/manifest.json knows "
                 f"{sorted(manifest['arch_codes'])}")
    params = run_synth.config_params(row, manifest)
    row["lut_bits"], row["n_iter"], row["unroll"] = params["LUT_BITS"], params["N_ITER"], params["UNROLL"]
    row["arch_code"] = params["ARCH"]
    return row


# ---------------------------------------------------------------------------
# Campaign directory and RTL snapshot
# ---------------------------------------------------------------------------
def prepare_campaign(campaign: str, rtl_root: Path, fresh: bool) -> Path:
    camp_dir = BUILD_DIR / campaign
    snap_dir = camp_dir / "rtl_snapshot"
    hash_file = snap_dir / "hashes.json"
    hashes = run_synth.current_rtl_hashes(rtl_root)
    if camp_dir.exists():
        old = json.loads(hash_file.read_text()) if hash_file.exists() else None
        if fresh or old != hashes:
            reason = "requested" if fresh else "RTL changed since the last snapshot"
            print(f"[{campaign}] removing previous runs ({reason})", flush=True)
            shutil.rmtree(camp_dir)
    if not snap_dir.exists():
        for rel in hashes:
            dst = snap_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(rtl_root / rel, dst)
        hash_file.write_text(json.dumps(hashes, indent=1, sort_keys=True) + "\n")
    if {rel: run_synth.sha256(snap_dir / rel) for rel in hashes} != hashes:
        sys.exit(f"[{campaign}] RTL changed while it was being copied; run again")
    return camp_dir


# ---------------------------------------------------------------------------
# One run
# ---------------------------------------------------------------------------
def tcl_settings(settings: dict) -> str:
    return "; ".join(f"set {k} {run_synth.tcl_word(v)}" for k, v in settings.items())


def syn_command(cfg: dict, syn_ps: int, snapshot: Path) -> list[str]:
    settings = {"CONFIG": cfg["name"], "ARCH": cfg["arch_code"], "LUT_BITS": cfg["lut_bits"],
                "N_ITER": cfg["n_iter"], "UNROLL": cfg["unroll"], "PERIOD_NS": f"{syn_ps / 1000:.3f}",
                "RTL_ROOT": snapshot, "OUT_DIR": ".", "WRITE_NETLIST": 1}
    return ["dc_shell", "-no_home_init", "-no_local_init", "-x",
            tcl_settings(settings) + f"; source {run_synth.tcl_word(DC_SCRIPT)}"]


def stage_command(stage: str, cfg: dict, period_ps: int, run_dir: Path, syn_dir: Path,
                  margin_ns: str | None = None) -> list[str]:
    period = f"{period_ps / 1000:.3f}"
    sdc = run_dir / "constraints.sdc"
    if stage == "icc":
        settings = {"CONFIG": cfg["name"], "PERIOD_NS": period, "NETLIST": syn_dir / "park_core.v",
                    "SDC": sdc, "OUT_DIR": "."}
        if margin_ns is not None:
            settings["IMPL_MARGIN_NS"] = margin_ns
        return ["icc_shell", "-64bit", "-no_home_init", "-no_local_init", "-x",
                tcl_settings(settings) + f"; source {run_synth.tcl_word(ICC_SCRIPT)}"]
    settings = {"NETLIST": run_dir / "icc" / "park_core_pnr.v",
                "SPEF_MAX": run_dir / "icc" / "park_core_pnr.spef.max",
                "SPEF_MIN": run_dir / "icc" / "park_core_pnr.spef.min",
                "SDC": sdc, "OUT_DIR": "."}
    return ["pt_shell", "-no_init", "-x",
            tcl_settings(settings) + f"; source {run_synth.tcl_word(PT_SCRIPT)}"]


_CLOCK = re.compile(r"create_clock \[get_ports clk\]\s+-period (\S+)\s+-waveform \{0 (\S+)\}")
_IO = re.compile(r"^(set_(?:input|output)_delay -clock clk\s+)(\S+)(\s)", re.M)


def write_sdc(syn_dir: Path, period_ps: int, out: Path) -> dict:
    """DC's SDC with the clock period and the I/O delays rescaled to period_ps.

    Every other constraint (uncertainty, clock transition, driving cells,
    loads, operating conditions) is kept verbatim.  The I/O delay fraction is
    the one DC recorded in its run_info.txt.
    """
    info = parse_pnr.synparse.parse_kv(syn_dir / "run_info.txt")
    fraction = float(info["io_delay_fraction"])
    text = (syn_dir / "park_core.sdc").read_text()
    clocks = _CLOCK.findall(text)
    if len(clocks) != 1:
        raise ValueError(f"{syn_dir}/park_core.sdc: expected one create_clock on clk")
    old = float(clocks[0][0])
    new = period_ps / 1000
    text = _CLOCK.sub(f"create_clock [get_ports clk]  -period {new:g}  -waveform {{0 {new / 2:g}}}", text)
    delays = {float(m.group(2)) for m in _IO.finditer(text)}
    if delays != {round(fraction * old, 6)} and not all(abs(d - fraction * old) < 1e-6 for d in delays):
        raise ValueError(f"I/O delays {sorted(delays)} are not {fraction} x {old} ns")
    text, n = _IO.subn(lambda m: f"{m.group(1)}{fraction * new:g}{m.group(3)}", text)
    header = (f"# Written by pnr/run_pnr.py: the SDC of {syn_dir.parent.name}/{syn_dir.name} "
              f"(synthesised at {old:g} ns) with the clock period\n"
              f"# set to {new:g} ns and the {n} input/output delays to {fraction:g} x {new:g} ns; "
              "nothing else changed.\n")
    out.write_text(header + text)
    return {"syn_period_ns": old, "period_ns": new, "io_delay_ns": fraction * new, "io_constraints": n}


def stage_done(stage_dir: Path) -> bool:
    info = stage_dir / "run_info.txt"
    return info.exists() and "status=done" in info.read_text()


class Limiter:
    """At most N tool processes at a time, lowered by one after a license failure."""

    def __init__(self, limit: int):
        self.limit = limit
        self.active = 0
        self.peak = 0
        self.license_retries = 0
        self.cond = threading.Condition()

    def __enter__(self):
        with self.cond:
            while self.active >= self.limit:
                self.cond.wait()
            self.active += 1
            self.peak = max(self.peak, self.active)

    def __exit__(self, *exc):
        with self.cond:
            self.active -= 1
            self.cond.notify_all()

    def license_failure(self):
        with self.cond:
            self.license_retries += 1
            self.limit = max(1, self.limit - 1)


def run_stage(stage_dir: Path, tool: str, cmd: list[str], limiter: Limiter) -> dict:
    retries = 0
    while True:
        if stage_dir.exists():
            shutil.rmtree(stage_dir)
        stage_dir.mkdir(parents=True)
        (stage_dir / "command.json").write_text(json.dumps({"argv": cmd}, indent=1) + "\n")
        timed_out = False
        with limiter:
            t0 = time.time()
            with open(stage_dir / f"{tool}.log", "w") as log:
                # own process group, so a timeout stops the tool and the wrapper's children
                proc = subprocess.Popen(cmd, cwd=stage_dir, stdin=subprocess.DEVNULL, stdout=log,
                                        stderr=subprocess.STDOUT, start_new_session=True)
                try:
                    proc.wait(timeout=STAGE_TIMEOUT_S.get(tool))
                except subprocess.TimeoutExpired:
                    timed_out = True
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()
            wall = time.time() - t0
        if timed_out:
            return {"stage": stage_dir.name, "wall_s": round(wall, 1), "exit": proc.returncode,
                    "license_retries": retries, "status": "timeout", "timeout_s": STAGE_TIMEOUT_S[tool]}
        text = (stage_dir / f"{tool}.log").read_text(errors="replace")
        if stage_done(stage_dir):
            return {"stage": stage_dir.name, "wall_s": round(wall, 1), "exit": proc.returncode,
                    "license_retries": retries, "status": "done"}
        if run_synth.LICENSE_FAILURE.search(text) and retries < MAX_LICENSE_RETRIES:
            retries += 1
            limiter.license_failure()
            print(f"  {stage_dir.parent.name}/{stage_dir.name}: license checkout failed, retry in "
                  f"{LICENSE_RETRY_PAUSE_S} s", flush=True)
            time.sleep(LICENSE_RETRY_PAUSE_S)
            continue
        return {"stage": stage_dir.name, "wall_s": round(wall, 1), "exit": proc.returncode,
                "license_retries": retries, "status": "failed"}


_syn_locks: dict[str, threading.Lock] = {}
_syn_locks_guard = threading.Lock()


def run_syn(camp_dir: Path, cfg: dict, syn_ps: int, limiter: Limiter) -> tuple[Path, dict]:
    """Synthesise one configuration at syn_ps once per campaign (thread safe)."""
    syn_dir = camp_dir / "syn" / f"{cfg['name']}_{syn_ps}ps"
    with _syn_locks_guard:
        lock = _syn_locks.setdefault(syn_dir.name, threading.Lock())
    with lock:
        record_path = syn_dir / "syn_runner.json"
        config_record = {k: cfg[k] for k in ("name", "arch", "arch_code", "lut_bits", "n_iter", "unroll")}
        if record_path.exists() and stage_done(syn_dir):
            record = json.loads(record_path.read_text())
            if record.get("config") == config_record:
                return syn_dir, record
        print(f"  syn/{syn_dir.name}: start", flush=True)
        sha = run_synth.sha256(DC_SCRIPT)
        result = run_stage(syn_dir, "dc", syn_command(cfg, syn_ps, camp_dir / "rtl_snapshot"), limiter)
        record = {"config": config_record, "period_ps": syn_ps, "stage": result,
                  "script_sha256": {DC_SCRIPT.relative_to(REPO_ROOT).as_posix(): sha}}
        if result["status"] == "done":
            record_path.write_text(json.dumps(record, indent=1) + "\n")
        print(f"  syn/{syn_dir.name}: {result['status']} in {result['wall_s']:.0f} s", flush=True)
        return syn_dir, record


def run_one(camp_dir: Path, cfg: dict, period_ps: int, limiter: Limiter, syn_ps: int | None) -> dict:
    """Run (or reuse) one configuration at one period; return its outcome.

    syn_ps is the synthesis clock (None: synthesise at period_ps)."""
    syn_ps = syn_ps or period_ps
    run_dir = camp_dir / f"{cfg['name']}_{period_ps}ps"
    record_path = run_dir / "runner.json"
    config_record = {k: cfg[k] for k in ("name", "arch", "arch_code", "lut_bits", "n_iter", "unroll",
                                         "role")}
    syn_rel = f"syn/{cfg['name']}_{syn_ps}ps"
    if record_path.exists():
        record = json.loads(record_path.read_text())
        if (record.get("config") == config_record and record.get("syn_run") == syn_rel
                and record.get("impl_margin_override") == MARGIN_OVERRIDE
                and all(stage_done(run_dir / s) for s in ("icc", "pt"))):
            outcome = parse_pnr.run_outcome(run_dir)
            print(f"  {run_dir.name}: reused, {outcome['outcome']}", flush=True)
            return outcome
    syn_dir, syn_record = run_syn(camp_dir, cfg, syn_ps, limiter)
    if run_dir.exists():
        shutil.rmtree(run_dir)
    run_dir.mkdir(parents=True)
    print(f"  {run_dir.name}: start (netlist {syn_rel})", flush=True)
    # hashed before the tools read the scripts, so the record names what ran
    scripts = {s.relative_to(REPO_ROOT).as_posix(): run_synth.sha256(s) for s in (ICC_SCRIPT, PT_SCRIPT)}
    scripts.update(syn_record.get("script_sha256", {}))
    t0 = time.time()
    stages = []
    sdc = None
    if syn_record["stage"]["status"] == "done":
        sdc = write_sdc(syn_dir, period_ps, run_dir / "constraints.sdc")
        for stage, tool in (("icc", "icc"), ("pt", "pt")):
            result = run_stage(run_dir / stage, tool,
                               stage_command(stage, cfg, period_ps, run_dir, syn_dir, MARGIN_OVERRIDE), limiter)
            stages.append(result)
            print(f"  {run_dir.name}/{stage}: {result['status']} in {result['wall_s']:.0f} s", flush=True)
            if result["status"] != "done":
                break
    record = {"config": config_record, "period_ps": period_ps, "syn_run": syn_rel, "syn_period_ps": syn_ps,
              "impl_margin_override": MARGIN_OVERRIDE,
              "sdc": sdc, "stages": stages, "wall_s": round(time.time() - t0, 1), "scripts_sha256": scripts}
    record_path.write_text(json.dumps(record, indent=1) + "\n")
    outcome = parse_pnr.run_outcome(run_dir)
    print(f"  {run_dir.name}: {outcome['outcome']} ({outcome['reason']})", flush=True)
    return outcome


# ---------------------------------------------------------------------------
# Ladder walk and common period
# ---------------------------------------------------------------------------
def walk_ladder(camp_dir: Path, cfg: dict, limiter: Limiter, ladder: list[int], start: int,
                syn_ps: int | None) -> dict:
    """Outcomes {period_ps: met} of one configuration along the ladder."""
    outcomes: dict[int, bool] = {}
    idx = ladder.index(start)
    while 0 <= idx < len(ladder):
        period = ladder[idx]
        outcomes[period] = run_one(camp_dir, cfg, period, limiter, syn_ps)["met"]
        passing = [p for p, ok in outcomes.items() if ok]
        if outcomes[period]:
            lower = ladder[idx - 1] if idx > 0 else None
            if lower is None or lower in outcomes:
                break
            idx -= 1
        else:
            if passing and min(passing) > period:
                break           # the bracket is closed from below
            idx += 1
    return outcomes


def achieved(outcomes: dict[int, bool]) -> int | None:
    passing = [p for p, ok in outcomes.items() if ok]
    return min(passing) if passing else None


def campaign_ladder(args, manifest) -> None:
    camp_dir = prepare_campaign(args.campaign, args.rtl_root, args.fresh)
    configs = [resolve_config(name, manifest) for name in args.configs]
    ladder = sorted(args.ladder_ps)
    if args.start_ps not in ladder:
        sys.exit(f"--start-ns {args.start_ps / 1000} is not on the ladder")
    limiter = Limiter(args.jobs)
    t0 = time.time()
    print(f"[{args.campaign}] ladder {ladder} ps, start {args.start_ps} ps, "
          f"{len(configs)} configurations", flush=True)
    with ThreadPoolExecutor(max_workers=len(configs)) as pool:
        futures = {c["name"]: pool.submit(walk_ladder, camp_dir, c, limiter, ladder, args.start_ps,
                                           args.syn_ps)
                   for c in configs}
        walks = {name: f.result() for name, f in futures.items()}
    achieved_ps = {name: achieved(out) for name, out in walks.items()}
    print(f"[{args.campaign}] achieved: {achieved_ps}", flush=True)

    common = None
    attempts = []
    if all(achieved_ps.values()):
        for period in [p for p in ladder if p >= max(achieved_ps.values())]:
            with ThreadPoolExecutor(max_workers=len(configs)) as pool:
                met = dict(zip([c["name"] for c in configs],
                               pool.map(lambda c: run_one(camp_dir, c, period, limiter, args.syn_ps)["met"], configs)))
            for name, ok in met.items():
                walks[name][period] = ok
            attempts.append({"period_ps": period, "failing": [n for n, ok in met.items() if not ok]})
            if all(met.values()):
                common = period
                break
    print(f"[{args.campaign}] common period: {common} ps", flush=True)
    record_path = camp_dir / "campaign.json"
    old = json.loads(record_path.read_text()) if record_path.exists() else {}
    old.update({
        "campaign": args.campaign, "ladder_ps": ladder, "start_ps": args.start_ps,
        "syn_period_ps": args.syn_ps or "match", "impl_margin_ns": MARGIN_OVERRIDE or "script default",
        "configs": [c["name"] for c in configs],
        "outcomes": {n: {str(p): ok for p, ok in sorted(o.items())} for n, o in walks.items()},
        "achieved_ps": achieved_ps, "common_attempts": attempts, "common_ps": common,
    })
    old.setdefault("invocations", []).append({
        "wall_s": round(time.time() - t0, 1), "jobs_limit": args.jobs,
        "peak_concurrency": limiter.peak, "license_retries": limiter.license_retries,
    })
    record_path.write_text(json.dumps(old, indent=1, sort_keys=True) + "\n")


def campaign_retire(args) -> None:
    """Rename a finished campaign and record why it is no longer the current flow."""
    src, dst = BUILD_DIR / args.campaign, BUILD_DIR / args.as_name
    if not (src / "campaign.json").exists():
        sys.exit(f"{src} is not a campaign (no campaign.json)")
    if dst.exists():
        sys.exit(f"{dst} exists already")
    record = json.loads((src / "campaign.json").read_text())
    record["retired"] = {"original_campaign": args.campaign, "reason": args.reason,
                         "date": time.strftime("%Y-%m-%d")}
    (src / "campaign.json").write_text(json.dumps(record, indent=1, sort_keys=True) + "\n")
    src.rename(dst)
    print(f"{args.campaign} -> {args.as_name}: {args.reason}")


def campaign_single(args, manifest) -> None:
    camp_dir = prepare_campaign(args.campaign, args.rtl_root, args.fresh)
    cfg = resolve_config(args.config, manifest, args.arch, args.lut_bits, args.n_iter)
    period_ps = round(float(args.period_ns) * 1000)
    limiter = Limiter(args.jobs)
    t0 = time.time()
    outcome = run_one(camp_dir, cfg, period_ps, limiter, args.syn_ps)
    record_path = camp_dir / "campaign.json"
    old = json.loads(record_path.read_text()) if record_path.exists() else {"campaign": args.campaign}
    old.setdefault("invocations", []).append({
        "wall_s": round(time.time() - t0, 1), "jobs_limit": args.jobs, "config": cfg["name"],
        "period_ps": period_ps, "peak_concurrency": limiter.peak,
        "license_retries": limiter.license_retries, "outcome": outcome["outcome"],
    })
    record_path.write_text(json.dumps(old, indent=1, sort_keys=True) + "\n")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    ret = sub.add_parser("retire")
    ret.add_argument("--campaign", required=True)
    ret.add_argument("--as", dest="as_name", required=True)
    ret.add_argument("--reason", required=True)
    for name in ("ladder", "run"):
        p = sub.add_parser(name)
        p.add_argument("--rtl-root", type=Path, default=REPO_ROOT,
                       help="directory holding rtl/files.f (default: this repository)")
        p.add_argument("--jobs", type=int, default=6, help="maximum concurrent tool processes")
        p.add_argument("--campaign", default=name, help="build/pnr/<campaign>/ (default: the command name)")
        p.add_argument("--fresh", action="store_true", help="discard earlier runs of this campaign")
        p.add_argument("--impl-margin-ns", default=None,
                       help="IC Compiler's implementation margin in ns (default: MARGIN_NS of pnr/icc_flow.tcl)")
        p.add_argument("--syn-period-ns", default="match",
                       help="'match' (default): synthesise every run at its own period; or one synthesis "
                            "clock in ns for every run of the campaign")
    lad = sub.choices["ladder"]
    lad.add_argument("--configs", nargs="+", default=None,
                     help="configuration names (default: the manifest's defaults and rfold14, rpipe14)")
    lad.add_argument("--ladder-ns", default=",".join(f"{p / 1000:.3f}" for p in LADDER_PS),
                     help="comma-separated clock periods in ns")
    lad.add_argument("--start-ns", type=float, default=START_PS / 1000)
    lad.add_argument("--at-common-of", metavar="CAMPAIGN", default=None,
                     help="a one-step ladder at the common period of CAMPAIGN (build/pnr/CAMPAIGN/campaign.json), "
                          "e.g. to repeat its figure runs; overrides --ladder-ns and --start-ns")
    one = sub.choices["run"]
    one.add_argument("--config", required=True)
    one.add_argument("--period-ns", required=True)
    one.add_argument("--arch", choices=None, help="override: lut, fold, pipe, or another manifest arch code")
    one.add_argument("--lut-bits", type=int)
    one.add_argument("--n-iter", type=int)
    args = ap.parse_args()
    if args.command == "retire":
        campaign_retire(args)
        return
    args.rtl_root = args.rtl_root.resolve()
    for tool in ("dc_shell", "icc_shell", "pt_shell"):
        if shutil.which(tool) is None:
            sys.exit(f"{tool} is not on PATH (source env.sh)")
    if "SAED32_ROOT" not in os.environ:
        sys.exit("SAED32_ROOT is not set (source env.sh)")
    manifest = load_manifest()
    args.syn_ps = None if args.syn_period_ns == "match" else round(float(args.syn_period_ns) * 1000)
    global MARGIN_OVERRIDE
    if args.impl_margin_ns is not None:
        MARGIN_OVERRIDE = f"{float(args.impl_margin_ns):.3f}"
    if args.command == "ladder":
        args.configs = args.configs or default_configs(manifest)
        args.ladder_ps = [round(float(x) * 1000) for x in args.ladder_ns.split(",")]
        args.start_ps = round(args.start_ns * 1000)
        if args.at_common_of:
            record = BUILD_DIR / args.at_common_of / "campaign.json"
            common = json.loads(record.read_text()).get("common_ps") if record.exists() else None
            if not common:
                sys.exit(f"campaign {args.at_common_of} has no common period ({record})")
            args.ladder_ps, args.start_ps = [common], common
        campaign_ladder(args, manifest)
    else:
        campaign_single(args, manifest)


if __name__ == "__main__":
    main()
