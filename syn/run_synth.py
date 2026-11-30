#!/usr/bin/env python3
"""Launch Design Compiler runs of park_core as parallel dc_shell processes.

Every run is one (configuration, clock period) pair synthesised by
syn/dc_synth.tcl in its own directory build/syn/<campaign>/<config>_<period>ps/.
Three campaigns (SPEC.md section 3, "Resource cost"; docs/DESIGN.md section 9):

  sweep   The nine required configurations over a ladder of clock periods from
          relaxed to clearly failing.  After each round the ladder is refined
          per configuration until the smallest passing period and the largest
          failing period below it are within --bracket of each other.

  common  Every baseline configuration of params/manifest.json (all roles
          but arch-extension) at one clock period.
          --period-ns auto picks it from the finished sweep: the largest of
          the nine achieved periods, i.e. the shortest period at which the
          slowest required configuration closes.  If any configuration fails
          there, the next larger sweep period is tried, so the final period
          is one that every configuration meets.

  extension  The arch-extension rows (docs/DESIGN.md section 9.4) over the
          sweep ladder, refined like the sweep: each row's achieved period,
          and its area at every ladder period (1.9 ns among them).  They do
          not take part in choosing the common period.

At the start of a campaign the RTL files listed in <rtl-root>/rtl/files.f are
copied into build/syn/<campaign>/rtl_snapshot/ with their SHA-256 hashes, and
every run of the campaign reads that snapshot, so one campaign is
self-consistent even if the RTL changes meanwhile.  Finished runs of an
existing campaign are reused only while the snapshot hashes still match.

A run whose log shows a failed license checkout is put back in the queue after
a pause and the job limit drops by one.  Peak concurrency, retries and wall
time of every invocation are appended to build/syn/<campaign>/campaign.json.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TCL_SCRIPT = REPO_ROOT / "syn" / "dc_synth.tcl"
MANIFEST = REPO_ROOT / "params" / "manifest.json"
BUILD_DIR = REPO_ROOT / "build" / "syn"

# Initial sweep ladder (ps), relaxed to clearly failing for every architecture.
# Refinement adds points between them where a bracket is wider than --bracket.
SWEEP_LADDER_PS = [5000, 4000, 3000, 2500, 2200, 2000, 1900, 1800, 1700, 1600, 1500, 1400, 1200, 1000]
REFINE_GRID_PS = 10          # refined ladder points are multiples of this
MAX_REFINE_ROUNDS = 8
LICENSE_RETRY_PAUSE_S = 60
MAX_LICENSE_RETRIES = 5

# Phrases with which Synopsys tools report a failed license checkout.  Seen on
# this server besides the generic ones: dc_shell exiting at start with
# "Design Compiler is not enabled. (DCSH-1)", and IC Compiler with "Internal
# licensing error number 0 (SEC-17)" followed by "Must have an expert license
# to use 'compile -in_place' (OPT-190)".
LICENSE_FAILURE = re.compile(
    r"(unable to check ?out|license.{0,60}(not available|denied|failed|cannot be obtained)|"
    r"no such feature exists|licensed number of users already reached|SEC-50|"
    r"\(DCSH-1\)|\(SEC-17\)|Must have an? [\w-]+ license|\(OPT-190\))",
    re.IGNORECASE,
)


def load_manifest() -> dict:
    with open(MANIFEST) as fh:
        return json.load(fh)


def config_params(cfg: dict, manifest: dict) -> dict:
    """ARCH / LUT_BITS / N_ITER / UNROLL for one manifest row (unused ones at the RTL defaults)."""
    return {
        "ARCH": manifest["arch_codes"][cfg["arch"]],
        "LUT_BITS": cfg.get("lut_bits", 8),
        "N_ITER": cfg.get("n_iter", 14),
        "UNROLL": cfg.get("unroll", 1),
    }


def required_configs(manifest: dict) -> list[dict]:
    return [c for c in manifest["configs"] if c["role"] in ("default", "sweep")]


def baseline_configs(manifest: dict) -> list[dict]:
    """Every row but the section 9 extensions: the rows of the common clock."""
    return [c for c in manifest["configs"] if c["role"] != "arch-extension"]


def extension_configs(manifest: dict) -> list[dict]:
    return [c for c in manifest["configs"] if c["role"] == "arch-extension"]


# ---------------------------------------------------------------------------
# RTL snapshot
# ---------------------------------------------------------------------------
def rtl_file_list(rtl_root: Path) -> list[str]:
    lines = (rtl_root / "rtl" / "files.f").read_text().splitlines()
    return [ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith(("#", "//"))]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def current_rtl_hashes(rtl_root: Path) -> dict[str, str]:
    files = ["rtl/files.f"] + rtl_file_list(rtl_root)
    return {rel: sha256(rtl_root / rel) for rel in files}


def prepare_campaign_dir(campaign: str, rtl_root: Path, fresh: bool) -> Path:
    """Create build/syn/<campaign>/ with a snapshot of the RTL; drop stale runs."""
    camp_dir = BUILD_DIR / campaign
    snap_dir = camp_dir / "rtl_snapshot"
    hash_file = snap_dir / "hashes.json"
    hashes = current_rtl_hashes(rtl_root)
    if camp_dir.exists():
        old = json.loads(hash_file.read_text()) if hash_file.exists() else None
        if fresh or old != hashes:
            reason = "requested" if fresh else "RTL changed since the last snapshot"
            print(f"[{campaign}] removing previous runs ({reason})")
            shutil.rmtree(camp_dir)
    if not snap_dir.exists():
        for rel in hashes:
            dst = snap_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(rtl_root / rel, dst)
        hash_file.write_text(json.dumps(hashes, indent=1, sort_keys=True) + "\n")
    copied = {rel: sha256(snap_dir / rel) for rel in hashes}
    if copied != hashes:
        sys.exit(f"[{campaign}] RTL changed while it was being copied; run again")
    return camp_dir


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------
@dataclass
class Job:
    campaign: str
    config: dict
    period_ps: int
    run_dir: Path
    write_netlist: bool
    license_retries: int = 0
    not_before: float = 0.0
    proc: subprocess.Popen | None = None
    started: float = 0.0
    log_fh: object = None

    @property
    def name(self) -> str:
        return f"{self.config['name']}_{self.period_ps}ps"


@dataclass
class CampaignStats:
    jobs_limit: int
    peak_concurrency: int = 0
    license_retries: int = 0
    launched: int = 0
    reused: int = 0
    failed: list = field(default_factory=list)


def run_done(run_dir: Path) -> bool:
    info = run_dir / "run_info.txt"
    return info.exists() and "status=done" in info.read_text()


def tcl_word(value) -> str:
    """Brace-quote a value for a Tcl 'set' command."""
    text = str(value)
    if any(ch in text for ch in "{}\\"):
        raise ValueError(f"cannot pass {text!r} to Tcl")
    return "{" + text + "}"


def dc_command(job: Job, manifest: dict, snapshot: Path) -> list[str]:
    params = config_params(job.config, manifest)
    settings = {
        "CONFIG": job.config["name"],
        **params,
        "PERIOD_NS": f"{job.period_ps / 1000:.3f}",
        "RTL_ROOT": snapshot,
        "OUT_DIR": ".",
        "WRITE_NETLIST": int(job.write_netlist),
    }
    script = "; ".join(f"set {k} {tcl_word(v)}" for k, v in settings.items())
    script += f"; source {tcl_word(TCL_SCRIPT)}"
    return ["dc_shell", "-no_home_init", "-no_local_init", "-x", script]


def start_job(job: Job, manifest: dict, snapshot: Path) -> None:
    if job.run_dir.exists():
        shutil.rmtree(job.run_dir)
    job.run_dir.mkdir(parents=True)
    cmd = dc_command(job, manifest, snapshot)
    (job.run_dir / "command.json").write_text(json.dumps({"argv": cmd}, indent=1) + "\n")
    job.log_fh = open(job.run_dir / "dc.log", "w")
    job.started = time.time()
    job.proc = subprocess.Popen(cmd, cwd=job.run_dir, stdin=subprocess.DEVNULL,
                                stdout=job.log_fh, stderr=subprocess.STDOUT)


def run_jobs(jobs: list[Job], manifest: dict, snapshot: Path, stats: CampaignStats) -> None:
    """Run jobs with at most stats.jobs_limit dc_shell processes at a time."""
    queue = []
    for job in jobs:
        if run_done(job.run_dir):
            stats.reused += 1
        else:
            queue.append(job)
    running: list[Job] = []
    limit = stats.jobs_limit
    total = len(queue)
    finished = 0
    while queue or running:
        now = time.time()
        ready = [j for j in queue if j.not_before <= now]
        while ready and len(running) < limit:
            job = ready.pop(0)
            queue.remove(job)
            start_job(job, manifest, snapshot)
            running.append(job)
            stats.launched += 1
            stats.peak_concurrency = max(stats.peak_concurrency, len(running))
        time.sleep(2)
        for job in list(running):
            if job.proc.poll() is None:
                continue
            running.remove(job)
            job.log_fh.close()
            wall = time.time() - job.started
            log_text = (job.run_dir / "dc.log").read_text(errors="replace")
            if run_done(job.run_dir):
                finished += 1
                (job.run_dir / "runner.json").write_text(json.dumps(
                    {"wall_s": round(wall, 1), "license_retries": job.license_retries}) + "\n")
                print(f"[{job.campaign}] {finished}/{total} {job.name} done in {wall:.0f} s", flush=True)
            elif LICENSE_FAILURE.search(log_text) and job.license_retries < MAX_LICENSE_RETRIES:
                job.license_retries += 1
                stats.license_retries += 1
                job.not_before = time.time() + LICENSE_RETRY_PAUSE_S
                queue.append(job)
                limit = max(1, limit - 1)
                print(f"[{job.campaign}] {job.name}: license checkout failed; "
                      f"retry in {LICENSE_RETRY_PAUSE_S} s, job limit now {limit}", flush=True)
            else:
                finished += 1
                stats.failed.append(job.name)
                print(f"[{job.campaign}] {job.name} FAILED (exit {job.proc.returncode}); "
                      f"see {job.run_dir / 'dc.log'}", flush=True)


# ---------------------------------------------------------------------------
# Campaign bookkeeping
# ---------------------------------------------------------------------------
def make_job(campaign: str, camp_dir: Path, cfg: dict, period_ps: int, netlist: bool) -> Job:
    return Job(campaign, cfg, period_ps, camp_dir / f"{cfg['name']}_{period_ps}ps", netlist)


def run_met(run_dir: Path) -> bool:
    """True when the worst setup path of the run is reported as MET (slack >= 0)."""
    from parse_reports import parse_timing  # the parser owns the report formats
    return parse_timing(run_dir / "reports" / "timing.rpt")["met"]


def write_campaign_record(camp_dir: Path, record: dict, stats: CampaignStats, wall_s: float) -> None:
    """Update campaign.json; every invocation of the runner appends its own statistics."""
    path = camp_dir / "campaign.json"
    old = json.loads(path.read_text()) if path.exists() else {}
    old.update(record)
    old.setdefault("invocations", []).append({
        "wall_s": round(wall_s, 1), "jobs_limit": stats.jobs_limit,
        "peak_concurrency": stats.peak_concurrency, "license_retries": stats.license_retries,
        "runs_launched": stats.launched, "runs_reused": stats.reused, "failed_runs": stats.failed,
    })
    path.write_text(json.dumps(old, indent=1, sort_keys=True) + "\n")


def sweep_outcomes(camp_dir: Path, cfg: dict) -> dict[int, bool]:
    """period_ps -> met, for the finished sweep runs of one configuration."""
    out = {}
    for run_dir in camp_dir.glob(f"{cfg['name']}_*ps"):
        if run_done(run_dir):
            out[int(run_dir.name.rsplit("_", 1)[1][:-2])] = run_met(run_dir)
    return out


def refine_points(outcomes: dict[int, bool], bracket: float) -> list[int]:
    """New ladder points that move one configuration towards a tight bracket."""
    passing = sorted(p for p, ok in outcomes.items() if ok)
    if not passing:
        return [int(max(outcomes) * 1.5)]
    achieved = passing[0]
    below = [p for p, ok in outcomes.items() if not ok and p < achieved]
    if not below:
        step = max(REFINE_GRID_PS, round(achieved * 0.85 / REFINE_GRID_PS) * REFINE_GRID_PS)
        return [min(step, achieved - REFINE_GRID_PS)]
    fail = max(below)
    if (achieved - fail) / achieved <= bracket:
        return []
    mid = round((achieved + fail) / 2 / REFINE_GRID_PS) * REFINE_GRID_PS
    return [mid] if fail < mid < achieved else []


def campaign_sweep(args, manifest, campaign: str = "sweep") -> None:
    camp_dir = prepare_campaign_dir(campaign, args.rtl_root, args.fresh)
    snapshot = camp_dir / "rtl_snapshot"
    stats = CampaignStats(args.jobs)
    t0 = time.time()
    configs = required_configs(manifest) if campaign == "sweep" else extension_configs(manifest)
    points = {c["name"]: set(SWEEP_LADDER_PS) for c in configs}
    submitted: set[tuple[str, int]] = set()
    for round_no in range(MAX_REFINE_ROUNDS + 1):
        jobs = [make_job(campaign, camp_dir, c, p, False) for c in configs for p in sorted(points[c["name"]])
                if (c["name"], p) not in submitted]
        submitted.update((j.config["name"], j.period_ps) for j in jobs)
        print(f"[{campaign}] round {round_no}: {len(jobs)} runs", flush=True)
        run_jobs(jobs, manifest, snapshot, stats)
        added = 0
        for c in configs:
            new = [p for p in refine_points(sweep_outcomes(camp_dir, c), args.bracket)
                   if p not in points[c["name"]] and p > 0]
            points[c["name"]].update(new)
            added += len(new)
        if not added:
            break
    else:
        print(f"[{campaign}] refinement stopped at the round limit; some brackets may be wider than requested")
    write_campaign_record(camp_dir, {
        "campaign": campaign, "bracket": args.bracket, "initial_ladder_ps": SWEEP_LADDER_PS,
        "ladder_ps": {k: sorted(v) for k, v in points.items()},
    }, stats, time.time() - t0)


def common_candidates(manifest) -> list[int]:
    """Candidate common periods, smallest first.

    The first candidate is the largest achieved period among the required
    configurations, i.e. the shortest period at which the slowest of them
    closes in the sweep; the following ones are the larger sweep periods.
    """
    camp_dir = BUILD_DIR / "sweep"
    if not camp_dir.exists():
        sys.exit("--period-ns auto needs a finished sweep campaign (run the sweep first)")
    outcomes = {c["name"]: sweep_outcomes(camp_dir, c) for c in required_configs(manifest)}
    achieved = {}
    for name, out in outcomes.items():
        passing = [p for p, ok in out.items() if ok]
        if not passing:
            sys.exit(f"{name} met timing at no sweep period")
        achieved[name] = min(passing)
    start = max(achieved.values())
    every_period = {p for out in outcomes.values() for p in out} | {start}
    return sorted(p for p in every_period if p >= start)


def campaign_common(args, manifest) -> None:
    camp_dir = prepare_campaign_dir("common", args.rtl_root, args.fresh)
    snapshot = camp_dir / "rtl_snapshot"
    stats = CampaignStats(args.jobs)
    t0 = time.time()
    if args.period_ns == "auto":
        candidates = common_candidates(manifest)
        rule = "largest achieved period of the required configurations in the sweep"
    else:
        candidates = [round(float(args.period_ns) * 1000)]
        rule = "given on the command line"
    attempts = []
    chosen = None
    for period_ps in candidates:
        jobs = [make_job("common", camp_dir, c, period_ps, True) for c in baseline_configs(manifest)]
        print(f"[common] trying {period_ps} ps for {len(jobs)} configurations", flush=True)
        run_jobs(jobs, manifest, snapshot, stats)
        failing = [j.config["name"] for j in jobs if not (run_done(j.run_dir) and run_met(j.run_dir))]
        attempts.append({"period_ps": period_ps, "failing": failing})
        if not failing:
            chosen = period_ps
            break
        print(f"[common] {period_ps} ps not met by {', '.join(failing)}", flush=True)
    write_campaign_record(camp_dir, {
        "campaign": "common", "period_rule": rule, "attempts": attempts, "period_ps": chosen,
    }, stats, time.time() - t0)
    if chosen is None:
        sys.exit("[common] no candidate period was met by every configuration")
    collect_netlists(camp_dir, manifest, chosen)


def collect_netlists(camp_dir: Path, manifest: dict, period_ps: int) -> None:
    """Copy the default configurations' netlists to build/syn/gls/<config>/,
    with rtl_sources.json: the campaign, the period and the SHA-256 of the
    RTL snapshot they were synthesised from (tests/test_gls.py reports from
    it whether a netlist is of the current RTL)."""
    hashes = json.loads((camp_dir / "rtl_snapshot" / "hashes.json").read_text())
    for name in manifest["defaults"]:
        src = camp_dir / f"{name}_{period_ps}ps"
        dst = BUILD_DIR / "gls" / name
        dst.mkdir(parents=True, exist_ok=True)
        for ext in ("v", "sdf", "sdc"):
            shutil.copy2(src / f"park_core.{ext}", dst / f"park_core.{ext}")
        (dst / "rtl_sources.json").write_text(json.dumps(
            {"campaign": camp_dir.name, "period_ps": period_ps, "sha256": hashes},
            indent=1, sort_keys=True) + "\n")
        print(f"[common] gate-level netlist of {name}: {dst / 'park_core.v'}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("campaign", choices=["sweep", "common", "extension"])
    ap.add_argument("--rtl-root", type=Path, default=REPO_ROOT,
                    help="directory holding rtl/files.f (default: this repository)")
    ap.add_argument("--jobs", type=int, default=8, help="maximum concurrent dc_shell processes")
    ap.add_argument("--period-ns", default="auto", help="common campaign: clock period in ns, or 'auto'")
    ap.add_argument("--bracket", type=float, default=0.05,
                    help="sweep: refine until (pass - fail) / pass <= this")
    ap.add_argument("--fresh", action="store_true", help="discard earlier runs of this campaign")
    args = ap.parse_args()
    args.rtl_root = args.rtl_root.resolve()
    if shutil.which("dc_shell") is None or "SAED32_ROOT" not in os.environ:
        sys.exit("dc_shell and SAED32_ROOT must be set up first (source env.sh)")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    manifest = load_manifest()
    if args.campaign in ("sweep", "extension"):
        campaign_sweep(args, manifest, args.campaign)
    else:
        campaign_common(args, manifest)


if __name__ == "__main__":
    main()
