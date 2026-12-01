#!/usr/bin/env python3
"""Launch Design Compiler runs of park_core as parallel dc_shell processes.

    python syn/run_synth.py CAMPAIGN [CAMPAIGN ...] [--jobs N] [options]

Every run is one (configuration, clock period) pair synthesised by
syn/dc_synth.tcl in its own directory build/syn/<campaign>/<config>_<period>ps/.
Campaigns (SPEC.md section 3, "Resource cost"; docs/DESIGN.md section 9):

  sweep      The 17 configurations of the brief (every manifest row but the
             arch-extension ones: the nine required rows and the eight that
             locate the accuracy boundary) over the full ladder of clock
             periods from relaxed to clearly failing (SWEEP_LADDER_PS); then
             each configuration's ladder is refined until its smallest passing
             period and the largest failing period below it are within
             --bracket of each other.

  extension  The arch-extension rows (docs/DESIGN.md section 9.4), refined like
             the sweep, but each row walks the ladder downwards from 5.0 ns and
             stops two failing points below its smallest passing one, so rows
             whose clock is far from 1 ns are not compiled against constraints
             they miss by a factor of five.  A row that fails at 5.0 ns is
             tried at 1.5 times its largest period until one passes.

  common     Every configuration with UNROLL = 1 (the 17 baseline rows of
             params/manifest.json and the ten rotator precision rows) at one
             clock period, with netlists.  --period-ns auto (the default)
             starts at the largest achieved period among them (sweep and
             extension campaigns) and tries every larger ladder period of
             those campaigns in turn until all of them meet timing: the
             smallest ladder period that every one of them meets.

  hold       The folded cores without the coefficient hold (fold14-hold0,
             rfold14-hold0: HOLD_COEF = 0, docs/DESIGN.md 3.5, 9.2), walked like
             the extension and also run at the common period, every run with a
             netlist.  The held versions are fold14 and rfold14 of the other
             campaigns.

  inputs     rfold14 and rpipe14 with every path from a data input declared
             false (rfold14-inputs0, rpipe14-inputs0: CONSTRAIN_INPUTS = 0),
             walked like the extension: the clock of the rotators' own stages.
             An ablation; its numbers are never compared at equal constraints.

  xinit      The netlists of XINIT_NETLISTS (fold14u4) at their achieved period,
             copied to build/syn/gls/<config>/ like those of the netlists
             campaign but marked for a defined register start: the
             regression simulates them with every register bit starting at 0
             (see REGRESSION_NETLISTS), and syn/check_xinit.py simulates them
             from undefined and from defined register values.

  netlists   The gate-level netlists the regression simulates (REGRESSION_NETLISTS,
             or the configurations named with --configs), each at a period it
             meets: UNROLL = 1 rows and variants at the common period, the
             others at their achieved period.  Periods come from the campaigns
             under build/syn when those synthesised the current RTL (named
             together with it, it waits for the common and extension
             campaigns), else from the committed results/synth.  The netlists
             are copied to build/syn/gls/<config>/ (tests/test_gls.py).

A configuration is a manifest name, any other name parkfx knows (e.g. lut128,
pipe20u3), or one of those with variant suffixes that set an optional variable
of syn/dc_synth.tcl: "-hold0" (HOLD_COEF = 0, ARCH 1 and 3 only) and
"-inputs0" (CONSTRAIN_INPUTS = 0).

Campaigns named together share one pool of --jobs dc_shell processes; each
configuration proceeds as soon as its own runs are finished (no global
rounds), and the common campaign starts when the sweep is complete, the hold
campaign's common-period runs when the common clock is known.  The ladder a
configuration ends with is the same whatever runs beside it.

At the start of a campaign the RTL files listed in <rtl-root>/rtl/files.f and
syn/dc_synth.tcl are copied into build/syn/<campaign>/rtl_snapshot/ with their
SHA-256 hashes (hashes.json for the RTL, flow_hashes.json for the script), and
every run of the campaign reads that snapshot, so a campaign is
self-consistent even if the sources change meanwhile.  Finished runs of an
existing campaign are reused only while both still match.

A run whose log shows a failed license checkout is put back in the queue after
a pause and the job limit drops by one.  Peak concurrency, retries and the
wall time of every campaign in every invocation are appended to
build/syn/<campaign>/campaign.json.
"""

from __future__ import annotations

import argparse
import csv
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
TCL_REL = "syn/dc_synth.tcl"
MANIFEST = REPO_ROOT / "params" / "manifest.json"
BUILD_DIR = REPO_ROOT / "build" / "syn"
RESULTS_DIR = REPO_ROOT / "results" / "synth"

# Initial sweep ladder (ps), relaxed to clearly failing for every architecture.
# Refinement adds points between them where a bracket is wider than --bracket.
SWEEP_LADDER_PS = [5000, 4000, 3000, 2500, 2200, 2000, 1900, 1800, 1700, 1600, 1500, 1400, 1200, 1000]
REFINE_GRID_PS = 10          # refined ladder points are multiples of this
MAX_REFINE_ROUNDS = 8        # refinement steps per configuration
WALK_CHUNK = 3               # ladder points a walking configuration runs at a time
WALK_STOP_FAILS = 2          # a walk stops this many failing points below its smallest pass
LICENSE_RETRY_PAUSE_S = 60
POLL_S = 2.0                 # how often the pool looks at its dc_shell processes
MAX_LICENSE_RETRIES = 5

# Optional variables of syn/dc_synth.tcl that a configuration-name suffix sets.
VARIANTS = {"hold0": {"HOLD_COEF": 0}, "inputs0": {"CONSTRAIN_INPUTS": 0}}
HOLD_ARCHS = ("fold", "rfold")          # the folded cores, the only ones HOLD_COEF changes
HOLD_VARIANTS = ("fold14-hold0", "rfold14-hold0")
INPUTS_VARIANTS = ("rfold14-inputs0", "rpipe14-inputs0")
# What tests/test_gls.py simulates from unknown register values, as the
# silicon starts (only the reset leads out of X): the defaults (whose
# netlists it requires where Design Compiler is installed), the rotator
# counterparts and an unrolled folded rotator.
REGRESSION_NETLISTS = ("lut256", "fold14", "pipe14", "rfold14", "rpipe14", "rfold14u4")
# What it simulates from a defined start instead, every register bit of the
# netlist and of the cell models at 0 (rtlsim.INITIAL_ZERO; docs/DESIGN.md 8).
# fold14u4's netlist at its achieved period computes the oracle's results
# from every defined start tried, but from the testbench's start, where the
# data registers (which have no reset, docs/DESIGN.md 4.1) are X, its outputs
# stay X (all but those of the requests with x = y = 0): DC maps part of the
# rotation register's load path onto MUX21X1_RVT cells whose select comes from
# that register's own stale data, and the library's simulation primitive
# (s_mux21x1) has no row for an unknown select with equal data inputs.  The
# xinit campaign builds it and hands it to the regression with that start
# recorded, and syn/check_xinit.py records both behaviours
# (results/synth/xinit_check.csv).
XINIT_NETLISTS = ("fold14u4",)
# register_start of a collected netlist (build/syn/gls/<config>/rtl_sources.json).
START_UNKNOWN, START_ZERO = "x", "0"
GLS_DIR = BUILD_DIR / "gls"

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


# ---------------------------------------------------------------------------
# Configurations
# ---------------------------------------------------------------------------
def config_row(name: str, manifest: dict) -> dict:
    """The manifest row of a configuration name, with variant suffixes applied.

    "fold14" is the manifest row; "fold14-hold0" is that row renamed, with
    role "ablation", "variant_of" the base name and "settings" the
    dc_synth.tcl variables the suffix sets.  A name the manifest does not list
    is built from parkfx's naming rule (role "other").
    """
    for row in manifest["configs"]:
        if row["name"] == name:
            return dict(row)
    base, *suffixes = name.split("-")
    if not suffixes:
        return _parkfx_row(name, manifest)
    row = config_row(base, manifest)
    settings: dict[str, int] = {}
    for suffix in suffixes:
        if suffix not in VARIANTS:
            raise ValueError(f"{name}: unknown variant suffix -{suffix} (known: {', '.join(VARIANTS)})")
        if suffix == "hold0" and row["arch"] not in HOLD_ARCHS:
            raise ValueError(f"{name}: HOLD_COEF changes only the folded cores ({', '.join(HOLD_ARCHS)})")
        settings.update(VARIANTS[suffix])
    return {**row, "name": name, "role": "ablation", "variant_of": base, "settings": settings}


def _parkfx_row(name: str, manifest: dict) -> dict:
    model = str(REPO_ROOT / "model")
    if model not in sys.path:
        sys.path.insert(0, model)
    from parkfx import Config  # noqa: E402  (the one place that knows the naming rule)
    try:
        cfg = Config.from_name(name)
    except Exception as exc:
        raise ValueError(f"unknown configuration {name!r}: {exc}") from None
    row = {"name": name, "arch": cfg.arch, "role": "other"}
    if cfg.arch == "lut":
        row["lut_bits"] = cfg.lut_bits
    else:
        row["n_iter"] = cfg.n_iter
        if cfg.unroll != 1:
            row["unroll"] = cfg.unroll
    return row


def config_params(cfg: dict, manifest: dict) -> dict:
    """ARCH / LUT_BITS / N_ITER / UNROLL for one manifest row (unused ones at the
    RTL defaults), plus the dc_synth.tcl variables a variant sets."""
    return {
        "ARCH": manifest["arch_codes"][cfg["arch"]],
        "LUT_BITS": cfg.get("lut_bits", 8),
        "N_ITER": cfg.get("n_iter", 14),
        "UNROLL": cfg.get("unroll", 1),
        **cfg.get("settings", {}),
    }


def required_configs(manifest: dict) -> list[dict]:
    return [c for c in manifest["configs"] if c["role"] in ("default", "sweep")]


def baseline_configs(manifest: dict) -> list[dict]:
    """Every row but the section 9 extensions (the 17 rows of the brief)."""
    return [c for c in manifest["configs"] if c["role"] != "arch-extension"]


def extension_configs(manifest: dict) -> list[dict]:
    return [c for c in manifest["configs"] if c["role"] == "arch-extension"]


def common_configs(manifest: dict) -> list[dict]:
    """The rows of the common clock: every manifest row with UNROLL = 1."""
    return [c for c in manifest["configs"] if c.get("unroll", 1) == 1]


# ---------------------------------------------------------------------------
# Source snapshot
# ---------------------------------------------------------------------------
def rtl_file_list(rtl_root: Path) -> list[str]:
    lines = (rtl_root / "rtl" / "files.f").read_text().splitlines()
    return [ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith(("#", "//"))]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def current_rtl_hashes(rtl_root: Path) -> dict[str, str]:
    files = ["rtl/files.f"] + rtl_file_list(rtl_root)
    return {rel: sha256(rtl_root / rel) for rel in files}


def current_flow_hashes() -> dict[str, str]:
    return {TCL_REL: sha256(TCL_SCRIPT)}


def prepare_campaign_dir(campaign: str, rtl_root: Path, fresh: bool) -> Path:
    """Create build/syn/<campaign>/ with a snapshot of the RTL and of
    syn/dc_synth.tcl; drop the earlier runs when either changed."""
    camp_dir = BUILD_DIR / campaign
    snap_dir = camp_dir / "rtl_snapshot"
    hash_file = snap_dir / "hashes.json"
    flow_file = snap_dir / "flow_hashes.json"
    hashes = current_rtl_hashes(rtl_root)
    flow = current_flow_hashes()
    if camp_dir.exists():
        old = json.loads(hash_file.read_text()) if hash_file.exists() else None
        old_flow = json.loads(flow_file.read_text()) if flow_file.exists() else None
        if fresh or old != hashes or old_flow != flow:
            reason = ("requested" if fresh else "RTL changed since the last snapshot" if old != hashes
                      else f"{TCL_REL} changed since the last snapshot")
            print(f"[{campaign}] removing previous runs ({reason})", flush=True)
            shutil.rmtree(camp_dir)
    if not snap_dir.exists():
        for rel in hashes:
            dst = snap_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(rtl_root / rel, dst)
        (snap_dir / "syn").mkdir(parents=True, exist_ok=True)
        shutil.copy2(TCL_SCRIPT, snap_dir / TCL_REL)
        hash_file.write_text(json.dumps(hashes, indent=1, sort_keys=True) + "\n")
        flow_file.write_text(json.dumps(flow, indent=1, sort_keys=True) + "\n")
    copied = {rel: sha256(snap_dir / rel) for rel in hashes}
    if copied != hashes or {TCL_REL: sha256(snap_dir / TCL_REL)} != flow:
        sys.exit(f"[{campaign}] sources changed while they were being copied; run again")
    return camp_dir


def snapshot_is_current(camp_dir: Path, rtl_root: Path = REPO_ROOT) -> bool:
    """Whether a campaign directory synthesised the RTL as it is now."""
    path = camp_dir / "rtl_snapshot" / "hashes.json"
    return path.exists() and json.loads(path.read_text()) == current_rtl_hashes(rtl_root)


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
    priority: int = 0
    finished: bool = False
    snapshot: Path | None = None
    stats: "CampaignStats | None" = None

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
    first_start: float | None = None
    last_end: float | None = None
    run_wall_s: float = 0.0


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
    tcl = snapshot / TCL_REL
    script += f"; source {tcl_word(tcl if tcl.exists() else TCL_SCRIPT)}"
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


class Pool:
    """At most ``limit`` dc_shell processes; campaigns hand it jobs as their
    earlier runs finish (Campaign.poll)."""

    def __init__(self, limit: int, manifest: dict):
        self.limit = limit
        self.manifest = manifest
        self.queue: list[Job] = []
        self.running: list[Job] = []
        self.peak = 0

    def submit(self, job: Job, stats: CampaignStats) -> None:
        job.stats = stats
        if run_done(job.run_dir):
            stats.reused += 1
            job.finished = True
        else:
            self.queue.append(job)

    def run(self, campaigns: list["Campaign"]) -> None:
        def state() -> tuple:
            return tuple((c.done, len(c.jobs), len(getattr(c, "finished_configs", ())),
                          sum(j.finished for j in c.jobs)) for c in campaigns)

        def poll_all() -> None:
            # Until nothing moves: a reused run, or a campaign that finished,
            # can let another campaign (or the same one) go on at once.
            before = None
            while before != state():
                before = state()
                for prio, camp in enumerate(campaigns):
                    for job in camp.poll():
                        job.priority = prio
                        self.submit(job, camp.stats)

        poll_all()
        while self.queue or self.running:
            changed = False
            now = time.time()
            ready = sorted((j for j in self.queue if j.not_before <= now), key=lambda j: j.priority)
            while ready and len(self.running) < self.limit:
                job = ready.pop(0)
                self.queue.remove(job)
                start_job(job, self.manifest, job.snapshot)
                self.running.append(job)
                stats = job.stats
                stats.launched += 1
                stats.first_start = stats.first_start or job.started
                self.peak = max(self.peak, len(self.running))
                stats.peak_concurrency = max(stats.peak_concurrency, len(self.running))
            time.sleep(POLL_S)
            for job in list(self.running):
                if job.proc.poll() is None:
                    continue
                changed = True
                self.running.remove(job)
                job.log_fh.close()
                end = time.time()
                wall = end - job.started
                stats = job.stats
                stats.run_wall_s += wall
                stats.last_end = end
                log_text = (job.run_dir / "dc.log").read_text(errors="replace")
                if run_done(job.run_dir):
                    job.finished = True
                    (job.run_dir / "runner.json").write_text(json.dumps(
                        {"wall_s": round(wall, 1), "license_retries": job.license_retries}) + "\n")
                    print(f"[{job.campaign}] {job.name} done in {wall:.0f} s "
                          f"({len(self.running)} running, {len(self.queue)} queued)", flush=True)
                elif LICENSE_FAILURE.search(log_text) and job.license_retries < MAX_LICENSE_RETRIES:
                    job.license_retries += 1
                    stats.license_retries += 1
                    job.not_before = time.time() + LICENSE_RETRY_PAUSE_S
                    self.queue.append(job)
                    self.limit = max(1, self.limit - 1)
                    print(f"[{job.campaign}] {job.name}: license checkout failed; "
                          f"retry in {LICENSE_RETRY_PAUSE_S} s, job limit now {self.limit}", flush=True)
                else:
                    job.finished = True
                    stats.failed.append(job.name)
                    print(f"[{job.campaign}] {job.name} FAILED (exit {job.proc.returncode}); "
                          f"see {job.run_dir / 'dc.log'}", flush=True)
            if changed:
                poll_all()


def run_jobs(jobs: list[Job], manifest: dict, snapshot: Path, stats: CampaignStats) -> None:
    """Run a fixed list of jobs with at most stats.jobs_limit dc_shell processes
    (the interface syn/gls/netlists.py uses)."""
    for job in jobs:
        job.snapshot = job.snapshot or snapshot
    Pool(stats.jobs_limit, manifest).run([FixedCampaign(jobs[0].campaign if jobs else "", jobs, stats)])


# ---------------------------------------------------------------------------
# Campaigns
# ---------------------------------------------------------------------------
def make_job(campaign: str, camp_dir: Path, cfg: dict, period_ps: int, netlist: bool) -> Job:
    return Job(campaign, cfg, period_ps, camp_dir / f"{cfg['name']}_{period_ps}ps", netlist,
               snapshot=camp_dir / "rtl_snapshot")


_MET_CACHE: dict[tuple[str, float], bool] = {}


def run_met(run_dir: Path) -> bool:
    """True when the worst setup path of the run is reported as MET (slack >= 0)."""
    from parse_reports import parse_timing  # the parser owns the report formats
    report = run_dir / "reports" / "timing.rpt"
    key = (str(report), report.stat().st_mtime)
    if key not in _MET_CACHE:
        _MET_CACHE[key] = parse_timing(report)["met"]
    return _MET_CACHE[key]


def period_of(run_dir: Path) -> int:
    return int(run_dir.name.rsplit("_", 1)[1][:-2])


def outcomes_of(camp_dir: Path, name: str) -> dict[int, bool]:
    """period_ps -> met, for the finished runs of one configuration of a campaign."""
    out = {}
    for run_dir in camp_dir.glob(f"{name}_*ps"):
        if run_dir.name.rsplit("_", 1)[0] == name and run_done(run_dir):
            out[period_of(run_dir)] = run_met(run_dir)
    return out



def refine_points(outcomes: dict[int, bool], bracket: float) -> list[int]:
    """New ladder points that move one configuration towards a tight bracket."""
    if not outcomes:
        return []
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


def walk_points(outcomes: dict[int, bool], ladder: list[int], tried: set[int] | None = None) -> list[int]:
    """The next ladder points of a configuration that walks the ladder
    downwards: WALK_CHUNK more at a time, until WALK_STOP_FAILS points below
    its smallest passing one have failed ([] when the walk is over).
    ``outcomes`` holds the finished runs (period -> met), ``tried`` every
    period already submitted, finished or not."""
    tried = set(outcomes) | (tried or set())
    done = sorted(outcomes, reverse=True)
    rest = [p for p in sorted(ladder, reverse=True) if p not in tried]
    if not done:
        return rest[:WALK_CHUNK]
    passing = [p for p in done if outcomes[p]]
    if not passing:
        return []                      # failed at the top: refinement goes upwards
    below = [p for p in done if p < min(passing)]
    if len(below) >= WALK_STOP_FAILS:
        return []
    lower = [p for p in rest if p < min(done)]
    return lower[:WALK_STOP_FAILS - len(below)] if below else lower[:WALK_CHUNK]


def write_campaign_record(camp_dir: Path, record: dict, stats: CampaignStats, wall_s: float,
                          pool: list[str] | None = None) -> None:
    """Update campaign.json; every invocation of the runner appends its own statistics.

    wall_s is the time from the campaign's first run start to its last run end
    in this invocation (0 when every run was reused); run_wall_s the sum of
    its runs' wall times; pool the campaigns that shared the dc_shell pool.
    """
    path = camp_dir / "campaign.json"
    old = json.loads(path.read_text()) if path.exists() else {}
    old.update(record)
    old["flow_sha256"] = json.loads((camp_dir / "rtl_snapshot" / "flow_hashes.json").read_text()) \
        if (camp_dir / "rtl_snapshot" / "flow_hashes.json").exists() else {}
    old.setdefault("invocations", []).append({
        "wall_s": round(wall_s, 1), "run_wall_s": round(stats.run_wall_s, 1),
        "jobs_limit": stats.jobs_limit, "pool": pool or [camp_dir.name],
        "peak_concurrency": stats.peak_concurrency, "license_retries": stats.license_retries,
        "runs_launched": stats.launched, "runs_reused": stats.reused, "failed_runs": stats.failed,
    })
    path.write_text(json.dumps(old, indent=1, sort_keys=True) + "\n")


class Campaign:
    """A campaign hands the pool new jobs from poll() as its runs finish."""
    name = ""

    def __init__(self, args, manifest: dict):
        self.args = args
        self.manifest = manifest
        self.stats = CampaignStats(args.jobs)
        self.camp_dir: Path | None = None
        self.jobs: list[Job] = []
        self.done = False

    def prepare(self) -> None:
        self.camp_dir = prepare_campaign_dir(self.name, self.args.rtl_root, self.args.fresh)

    def job(self, cfg: dict, period_ps: int, netlist: bool) -> Job:
        job = make_job(self.name, self.camp_dir, cfg, period_ps, netlist)
        self.jobs.append(job)
        return job

    def pending(self, name: str | None = None) -> bool:
        return any(not j.finished for j in self.jobs if name is None or j.config["name"] == name)

    def poll(self) -> list[Job]:
        raise NotImplementedError

    def record(self) -> dict:
        return {"campaign": self.name}

    def finish(self, pool: list[str]) -> None:
        stats = self.stats
        wall = (stats.last_end - stats.first_start) if stats.first_start and stats.last_end else 0.0
        write_campaign_record(self.camp_dir, self.record(), stats, wall, pool)


class FixedCampaign(Campaign):
    """A given list of jobs (run_jobs)."""

    def __init__(self, name: str, jobs: list[Job], stats: CampaignStats):
        self.name, self.stats, self.jobs, self.given = name, stats, [], list(jobs)
        self.done = False

    def poll(self) -> list[Job]:
        jobs, self.given = self.given, []
        self.jobs += jobs
        return jobs


class LadderCampaign(Campaign):
    """Configurations over the sweep ladder, refined to --bracket.

    walk=False runs every ladder point at once (the sweep); walk=True walks it
    downwards (walk_points).  extra_periods() may add points later (the hold
    campaign's common period); netlist(period) says which runs write one.
    """

    def __init__(self, name: str, configs: list[dict], args, manifest: dict, walk: bool):
        super().__init__(args, manifest)
        self.name = name
        self.configs = configs
        self.walk = walk
        self.points = {c["name"]: set() for c in configs}
        self.refined = {c["name"]: 0 for c in configs}
        self.finished_configs: set[str] = set()

    def extra_periods(self) -> set[int]:
        return set()

    def netlist(self, period_ps: int) -> bool:
        return False

    def next_points(self, cfg: dict) -> list[int]:
        name = cfg["name"]
        outcomes = outcomes_of(self.camp_dir, name)
        outcomes = {p: ok for p, ok in outcomes.items() if p in self.points[name]}
        if not self.points[name]:
            return walk_points({}, SWEEP_LADDER_PS) if self.walk else list(SWEEP_LADDER_PS)
        if self.walk:
            more = walk_points(outcomes, SWEEP_LADDER_PS, self.points[name])
            if more:
                return more
        new = [p for p in refine_points(outcomes, self.args.bracket) if p not in self.points[name] and p > 0]
        if new and self.refined[name] < MAX_REFINE_ROUNDS:
            self.refined[name] += 1
            return new
        if new:
            print(f"[{self.name}] {name}: refinement stopped at the round limit; "
                  "its bracket may be wider than requested", flush=True)
        return []

    def poll(self) -> list[Job]:
        jobs = []
        for cfg in self.configs:
            name = cfg["name"]
            if self.pending(name):
                continue
            new = [p for p in self.extra_periods() if p not in self.points[name]]
            if name not in self.finished_configs:
                more = self.next_points(cfg)
                if not more:
                    self.finished_configs.add(name)
                new += more
            for p in sorted(set(new), reverse=True):
                self.points[name].add(p)
                jobs.append(self.job(cfg, p, self.netlist(p)))
        self.done = len(self.finished_configs) == len(self.configs) and not jobs and not self.pending()
        return jobs

    def record(self) -> dict:
        return {"campaign": self.name, "bracket": self.args.bracket, "initial_ladder_ps": SWEEP_LADDER_PS,
                "ladder_walk": self.walk, "configs": [c["name"] for c in self.configs],
                "ladder_ps": {k: sorted(v) for k, v in self.points.items()}}


class HoldCampaign(LadderCampaign):
    def __init__(self, args, manifest: dict, common: "CommonCampaign | None"):
        super().__init__("hold", [config_row(n, manifest) for n in HOLD_VARIANTS], args, manifest, walk=True)
        self.common = common

    def extra_periods(self) -> set[int]:
        if self.common is not None:
            period = self.common.chosen
        else:
            period = finished_common_period() if snapshot_is_current(BUILD_DIR / "common") else None
        return {period} if period else set()

    def netlist(self, period_ps: int) -> bool:
        return True

    def poll(self) -> list[Job]:
        jobs = super().poll()
        if self.common is not None and not self.common.done:
            self.done = False       # the common period is still to come
        return jobs


def finished_common_period() -> int | None:
    """The common period of a finished common campaign under build/syn, if any."""
    path = BUILD_DIR / "common" / "campaign.json"
    return json.loads(path.read_text()).get("period_ps") if path.exists() else None


def ladder_campaign_of(cfg: dict) -> str:
    """The ladder campaign that finds a manifest row's achieved period."""
    return "extension" if cfg["role"] == "arch-extension" else "sweep"


def sweep_achieved(camp_dir: Path, configs: list[dict]) -> dict[str, int]:
    achieved = {}
    for c in configs:
        out = outcomes_of(camp_dir, c["name"])
        passing = [p for p, ok in out.items() if ok]
        if not passing:
            sys.exit(f"{c['name']} met timing at no period of {camp_dir.name}")
        achieved[c["name"]] = min(passing)
    return achieved


class CommonCampaign(Campaign):
    name = "common"

    def __init__(self, args, manifest: dict, after: list[LadderCampaign] = ()):
        super().__init__(args, manifest)
        self.after = list(after)    # ladder campaigns of this invocation it takes achieved periods from
        self.candidates: list[int] | None = None
        self.attempts: list[dict] = []
        self.chosen: int | None = None
        self.batch: list[Job] = []
        self.rule = ""

    def candidate_periods(self) -> list[int]:
        """Candidate common periods, smallest first.

        The first candidate is the largest achieved period among the rows of
        the common clock, i.e. the shortest period at which the slowest of
        them closes in its ladder campaign (sweep or extension); the
        following ones are the larger ladder periods of those campaigns.
        """
        if self.args.period_ns != "auto":
            self.rule = "given on the command line"
            return [round(float(self.args.period_ns) * 1000)]
        achieved, every = {}, set()
        for c in common_configs(self.manifest):
            camp_dir = BUILD_DIR / ladder_campaign_of(c)
            if not camp_dir.exists():
                sys.exit(f"--period-ns auto needs a finished {camp_dir.name} campaign (run it first)")
            achieved.update(sweep_achieved(camp_dir, [c]))
            every |= set(outcomes_of(camp_dir, c["name"]))
        start = max(achieved.values())
        self.rule = ("largest achieved period of the UNROLL = 1 rows (sweep and extension campaigns), then "
                     "the larger ladder periods until every one of them meets one")
        return sorted(p for p in every | {start} if p >= start)

    def ready(self) -> bool:
        """Whether every row's ladder of this invocation is complete."""
        rows = {c["name"] for c in common_configs(self.manifest)}
        for camp in self.after:
            mine = rows & set(camp.points)
            if any(n not in camp.finished_configs or camp.pending(n) for n in mine):
                return False
        return True

    def poll(self) -> list[Job]:
        if self.done or any(not j.finished for j in self.batch):
            return []
        if self.candidates is None:
            if not self.ready():
                return []
            self.candidates = self.candidate_periods()
        elif self.batch:
            period = self.batch[0].period_ps
            failing = [j.config["name"] for j in self.batch if not (run_done(j.run_dir) and run_met(j.run_dir))]
            self.attempts.append({"period_ps": period, "failing": failing})
            if not failing:
                self.chosen = period
                self.done = True
                collect_netlists(self.camp_dir, self.manifest, period,
                                 [n for n in REGRESSION_NETLISTS
                                  if any(c["name"] == n for c in common_configs(self.manifest))])
                return []
            print(f"[common] {period} ps not met by {', '.join(failing)}", flush=True)
        if not self.candidates:
            self.done = True
            print("[common] no candidate period was met by every configuration", flush=True)
            return []
        period = self.candidates.pop(0)
        configs = common_configs(self.manifest)
        print(f"[common] trying {period} ps for {len(configs)} configurations", flush=True)
        self.batch = [self.job(c, period, True) for c in configs]
        return list(self.batch)

    def record(self) -> dict:
        return {"campaign": "common", "period_rule": self.rule, "attempts": self.attempts,
                "period_ps": self.chosen, "configs": [c["name"] for c in common_configs(self.manifest)]}


def committed_csv(name: str) -> list[dict]:
    path = RESULTS_DIR / name
    if not path.exists():
        return []
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


def committed_rtl_is_current() -> bool:
    rows = [r for r in committed_csv("rtl_sources.csv") if r["campaign"] == "common"]
    return {r["file"]: r["sha256"] for r in rows} == current_rtl_hashes(REPO_ROOT)


def netlist_period(row: dict, manifest: dict, common_ps: int | None = None) -> tuple[int, str]:
    """A period at which a configuration meets timing, and where it comes from.

    UNROLL = 1 rows and variants: the common period; others: their achieved
    period.  From the campaigns under build/syn when they synthesised the
    current RTL (``common_ps``: the common period found in this invocation),
    else from the committed results/synth.
    """
    base = row.get("variant_of", row["name"])
    common_dir, ext_dir = BUILD_DIR / "common", BUILD_DIR / "extension"
    if row.get("unroll", 1) == 1:
        if common_ps:
            return common_ps, "common campaign of this invocation"
        if snapshot_is_current(common_dir) and finished_common_period():
            return finished_common_period(), "build/syn/common/campaign.json"
        rows = [r for r in committed_csv("campaigns.csv") if r["campaign"] == "common"]
        if rows and rows[0]["common_period_ns"]:
            return round(float(rows[0]["common_period_ns"]) * 1000), "results/synth/campaigns.csv"
    else:
        if snapshot_is_current(ext_dir):
            passing = [p for p, ok in outcomes_of(ext_dir, base).items() if ok]
            if passing:
                return min(passing), "build/syn/extension"
        for r in committed_csv("achieved_clock_extension.csv"):
            if r["config"] == base and r["achieved_period_ns"]:
                return round(float(r["achieved_period_ns"]) * 1000), "results/synth/achieved_clock_extension.csv"
    sys.exit(f"[netlists] no period known for {row['name']}; give one with --period-ns")


class NetlistCampaign(Campaign):
    name = "netlists"
    collect = True                    # copy the netlists to build/syn/gls/ (tests/test_gls.py)
    register_start = START_UNKNOWN    # how the regression starts them (rtl_sources.json)

    def default_configs(self) -> list[str]:
        return list(REGRESSION_NETLISTS)

    def __init__(self, args, manifest: dict, after: list[Campaign] = ()):
        super().__init__(args, manifest)
        names = (args.configs if self.collect else None) or self.default_configs()
        self.rows = [config_row(n, manifest) for n in names]
        self.periods: dict[str, tuple[int, str]] = {}
        self.started = False
        self.after = list(after)      # campaigns of this invocation whose periods it takes

    def poll(self) -> list[Job]:
        if self.started:
            if not self.pending():
                self.done = True
            return []
        if any(not c.done for c in self.after):
            return []
        self.started = True
        if not (snapshot_is_current(BUILD_DIR / "common") or committed_rtl_is_current()):
            print("[netlists] warning: results/synth describes other RTL; the periods taken from it "
                  "may not be met by the current RTL", flush=True)
        jobs = []
        for row in self.rows:
            if self.args.period_ns != "auto":
                self.periods[row["name"]] = (round(float(self.args.period_ns) * 1000), "--period-ns")
            else:
                common = next((c.chosen for c in self.after if isinstance(c, CommonCampaign)), None)
                self.periods[row["name"]] = netlist_period(row, self.manifest, common)
            jobs.append(self.job(row, self.periods[row["name"]][0], True))
        return jobs

    def finish(self, pool: list[str]) -> None:
        super().finish(pool)
        for job in self.jobs:
            if run_done(job.run_dir) and self.collect:
                collect_netlist(self.camp_dir, job.config["name"], job.period_ps, self.register_start)
        unmet = [j.name for j in self.jobs if run_done(j.run_dir) and not run_met(j.run_dir)]
        if unmet:
            print(f"[{self.name}] warning: timing not met by {', '.join(unmet)}", flush=True)

    def record(self) -> dict:
        return {"campaign": self.name, "configs": [r["name"] for r in self.rows],
                "periods_ps": {k: v[0] for k, v in self.periods.items()},
                "period_sources": {k: v[1] for k, v in self.periods.items()}}


class XinitCampaign(NetlistCampaign):
    """Netlists for syn/check_xinit.py: XINIT_NETLISTS at their achieved
    period, also copied to build/syn/gls/ with a defined register start
    (from an unknown one the regression would fail on them, see
    XINIT_NETLISTS)."""
    name = "xinit"
    register_start = START_ZERO

    def default_configs(self) -> list[str]:
        return list(XINIT_NETLISTS)


def collect_netlist(camp_dir: Path, name: str, period_ps: int, register_start: str = START_UNKNOWN) -> Path:
    """Copy one run's netlist to build/syn/gls/<config>/, with rtl_sources.json:
    the campaign, the period, the dc_synth.tcl variables of a variant, the
    SHA-256 of the RTL snapshot it was synthesised from (tests/test_gls.py
    reports from it whether a netlist is of the current RTL) and the register
    start the regression simulates it from (START_UNKNOWN or START_ZERO)."""
    hashes = json.loads((camp_dir / "rtl_snapshot" / "hashes.json").read_text())
    src = camp_dir / f"{name}_{period_ps}ps"
    dst = GLS_DIR / name
    dst.mkdir(parents=True, exist_ok=True)
    for ext in ("v", "sdf", "sdc"):
        shutil.copy2(src / f"park_core.{ext}", dst / f"park_core.{ext}")
    info = dict(ln.split("=", 1) for ln in (src / "run_info.txt").read_text().splitlines() if "=" in ln)
    record = {"campaign": camp_dir.name, "period_ps": period_ps, "sha256": hashes,
              "hold_coef": int(info.get("hold_coef", 1)), "met": run_met(src),
              "register_start": register_start}
    (dst / "rtl_sources.json").write_text(json.dumps(record, indent=1, sort_keys=True) + "\n")
    print(f"[{camp_dir.name}] gate-level netlist of {name}: {dst / 'park_core.v'}", flush=True)
    return dst


def collect_netlists(camp_dir: Path, manifest: dict, period_ps: int, names: list[str] | None = None) -> None:
    """Copy the netlists of ``names`` (default: the manifest defaults) to build/syn/gls/."""
    for name in names or manifest["defaults"]:
        collect_netlist(camp_dir, name, period_ps)


CAMPAIGN_ORDER = ("sweep", "common", "hold", "inputs", "extension", "xinit", "netlists")


def build_campaigns(names: list[str], args, manifest: dict) -> list[Campaign]:
    """Campaign objects in pool priority order (CAMPAIGN_ORDER), each told
    which other campaigns of this invocation it waits for."""
    by_name: dict[str, Campaign] = {}
    for name in CAMPAIGN_ORDER:
        if name not in names:
            continue
        if name == "sweep":
            camp = LadderCampaign("sweep", baseline_configs(manifest), args, manifest, walk=False)
        elif name == "extension":
            camp = LadderCampaign("extension", extension_configs(manifest), args, manifest, walk=True)
        elif name == "inputs":
            camp = LadderCampaign("inputs", [config_row(n, manifest) for n in INPUTS_VARIANTS],
                                  args, manifest, walk=True)
        elif name == "common":
            camp = CommonCampaign(args, manifest)
        elif name == "hold":
            camp = HoldCampaign(args, manifest, None)
        elif name == "xinit":
            camp = XinitCampaign(args, manifest)
        else:
            camp = NetlistCampaign(args, manifest)
        by_name[name] = camp
    ladders = [by_name[n] for n in ("sweep", "extension") if n in by_name]
    if "common" in by_name:
        by_name["common"].after = ladders
    if "hold" in by_name:
        by_name["hold"].common = by_name.get("common")
    for name in ("xinit", "netlists"):
        if name in by_name:
            by_name[name].after = [by_name[n] for n in ("common", "extension") if n in by_name]
    return list(by_name.values())


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("campaigns", nargs="+", choices=CAMPAIGN_ORDER, metavar="CAMPAIGN",
                    help=f"one or more of {', '.join(CAMPAIGN_ORDER)}")
    ap.add_argument("--rtl-root", type=Path, default=REPO_ROOT,
                    help="directory holding rtl/files.f (default: this repository)")
    ap.add_argument("--jobs", type=int, default=8, help="maximum concurrent dc_shell processes")
    ap.add_argument("--period-ns", default="auto",
                    help="common and netlists campaigns: clock period in ns, or 'auto'")
    ap.add_argument("--configs", nargs="+", default=None,
                    help="netlists campaign: configuration names (default: the regression's); "
                         "the xinit campaign always builds XINIT_NETLISTS")
    ap.add_argument("--bracket", type=float, default=0.05,
                    help="ladder campaigns: refine until (pass - fail) / pass <= this")
    ap.add_argument("--fresh", action="store_true", help="discard earlier runs of these campaigns")
    args = ap.parse_args()
    args.rtl_root = args.rtl_root.resolve()
    if shutil.which("dc_shell") is None or "SAED32_ROOT" not in os.environ:
        sys.exit("dc_shell and SAED32_ROOT must be set up first (source env.sh)")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    manifest = load_manifest()
    campaigns = build_campaigns(args.campaigns, args, manifest)
    for camp in campaigns:
        camp.prepare()
    pool = Pool(args.jobs, manifest)
    t0 = time.time()
    pool.run(campaigns)
    names = [c.name for c in campaigns]
    for camp in campaigns:
        camp.finish(names)
    print(f"{', '.join(names)}: {time.time() - t0:.0f} s, peak {pool.peak} dc_shell processes", flush=True)
    failed = [f"{c.name}/{run}" for c in campaigns for run in c.stats.failed]
    if failed:
        sys.exit(f"Design Compiler failed for {', '.join(failed)}")
    common = next((c for c in campaigns if isinstance(c, CommonCampaign)), None)
    if common is not None and common.chosen is None:
        sys.exit("[common] no candidate period was met by every configuration")


if __name__ == "__main__":
    main()
