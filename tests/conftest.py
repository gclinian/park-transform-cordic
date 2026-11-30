"""Shared pytest setup.

* ``--sim`` picks the simulator of the regression tests (``vcs``, the
  default, or ``xrun``).  A test that takes a ``sim`` argument without
  parametrizing it runs on that simulator.  Under ``--sim=xrun`` only the
  cross-simulator subset is collected: tests marked ``cross_sim``, on the
  three default configurations, their rotator counterparts rfold14 and
  rpipe14, and the UNROLL = 4 rows fold14u4, pipe14u4, rfold14u4 and
  rpipe14u4 (docs/DESIGN.md sections 9.4, 9.5).
* Tests marked ``rtl`` run a simulator: the test's ``sim`` parameter, VCS when
  it has none.  They are skipped when that simulator is not on PATH.
* Every simulator launch here waits for license checkouts (about 20 s for VCS
  and 60 s for Xcelium on this site), so simulations run in background
  threads.  Each test module lists its simulations in a ``SIM_JOBS`` dict; on
  first use the session submits the jobs of every selected test of every
  module at once, so the waits overlap instead of adding up.
* ``--record DIR`` writes the regression evidence when the session ends:
  per-configuration scoreboard totals (``summary_<sim>.json``/``.csv``) and
  the tool, command and parameter record (``versions_<sim>.json``).  Tests
  hand their scoreboard reports to the ``evidence`` fixture.  Configurations
  outside the manifest (the parameter corners of tests/test_schedules.py)
  follow the manifest rows with the role ``corner``.
* The report header records the simulator versions.
"""
from __future__ import annotations

import csv
import datetime
import hashlib
import importlib.metadata
import json
import os
import platform
import re
import shutil
import subprocess
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
import pytest

import rtlsim
from parkfx import DEFAULTS, Config, load_manifest
from scoreboard import Report

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = json.loads((ROOT / "params" / "manifest.json").read_text())

# Enough threads for every simulation of a full run to wait for its license
# at the same time (77 jobs; 60 concurrent VCS runs were measured to start as
# fast as one).
SIM_WORKERS = 96

# The cross-simulator subset: the defaults, their rotator counterparts, and
# one unrolled row of each architecture UNROLL applies to (14/4: chained
# copies, and copies that pass their input through in the last cycle).
CROSS_SIM_CONFIGS = (*DEFAULTS, Config("rfold", n_iter=14), Config("rpipe", n_iter=14),
                     *(Config(arch, n_iter=14, unroll=4)
                       for arch in ("fold", "pipe", "rfold", "rpipe")))


# --------------------------------------------------------------------------
# Options, simulator selection and the cross-simulator subset
# --------------------------------------------------------------------------

def pytest_addoption(parser):
    group = parser.getgroup("park_core regression")
    group.addoption("--sim", choices=rtlsim.SIMULATORS, default="vcs",
                    help="simulator of the regression tests (default vcs); xrun runs "
                         "only the cross_sim tests on the default configurations, "
                         "rfold14, rpipe14 and the 14u4 rows")
    group.addoption("--record", metavar="DIR", type=Path, default=None,
                    help="write the regression summary and tool record to DIR")


def pytest_report_header(config):
    versions = [rtlsim.simulator_version(sim) for sim in rtlsim.SIMULATORS if shutil.which(sim)]
    return "simulators: " + (", ".join(versions) or "none on PATH")


def _parametrizes(metafunc, argname: str) -> bool:
    """True when the test itself parametrizes ``argname``."""
    for marker in metafunc.definition.iter_markers("parametrize"):
        names = marker.args[0]
        if isinstance(names, str):
            names = [name.strip() for name in names.split(",")]
        if argname in names:
            return True
    return False


def pytest_generate_tests(metafunc):
    """A test that uses ``sim`` without parametrizing it runs on ``--sim``."""
    if "sim" in metafunc.fixturenames and not _parametrizes(metafunc, "sim"):
        metafunc.parametrize("sim", [metafunc.config.getoption("sim")])


def _param(item: pytest.Item, name: str, default=None):
    callspec = getattr(item, "callspec", None)
    return callspec.params.get(name, default) if callspec else default


def _simulator(item: pytest.Item) -> str:
    return _param(item, "sim", "vcs")


def _in_cross_sim_subset(item: pytest.Item) -> bool:
    return (item.get_closest_marker("cross_sim") is not None
            and _param(item, "cfg") in CROSS_SIM_CONFIGS)


def pytest_collection_modifyitems(config, items):
    if config.getoption("sim") != "vcs":
        dropped = [item for item in items if not _in_cross_sim_subset(item)]
        if dropped:
            config.hook.pytest_deselected(items=dropped)
            items[:] = [item for item in items if _in_cross_sim_subset(item)]
    for item in items:
        if item.get_closest_marker("rtl"):
            sim = _simulator(item)
            if shutil.which(sim) is None:
                item.add_marker(pytest.mark.skip(reason=f"{sim} is not on PATH (source env.sh)"))


# --------------------------------------------------------------------------
# Background simulations
# --------------------------------------------------------------------------

class SimulationPool:
    """Runs keyed simulation jobs in background threads, each key once."""

    def __init__(self, workers: int):
        self._executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="sim")
        self._jobs: dict[tuple, Future] = {}

    def submit(self, key: tuple, fn: Callable, *args) -> Future:
        if key not in self._jobs:
            self._jobs[key] = self._executor.submit(fn, *args)
        return self._jobs[key]

    def shutdown(self) -> None:
        self._executor.shutdown(wait=True, cancel_futures=True)


class ModuleJobs:
    """The simulation jobs of one test module, by name: ``fn(cfg, sim)``."""

    def __init__(self, pool: SimulationPool, module):
        self._pool = pool
        self._module = module

    def submit(self, name: str, cfg: Config, sim: str) -> Future:
        key = (self._module.__name__, name, sim, cfg.name)
        return self._pool.submit(key, self._module.SIM_JOBS[name], cfg, sim)

    def get(self, name: str, cfg: Config, sim: str):
        """Result of job ``name`` for ``cfg`` on ``sim``, started now if needed."""
        return self.submit(name, cfg, sim).result()


@pytest.fixture(scope="session")
def simulation_pool(request):
    """The session's simulations.  When first requested it submits the job
    behind every ``SIM_JOBS`` fixture used by a selected, runnable test of any
    module, keyed by that test's ``cfg`` and ``sim`` parameters."""
    pool = SimulationPool(SIM_WORKERS)
    for item in request.session.items:
        jobs = getattr(item.module, "SIM_JOBS", None)
        if jobs is None or item.get_closest_marker("skip"):
            continue
        for name in jobs.keys() & set(item.fixturenames):
            ModuleJobs(pool, item.module).submit(name, _param(item, "cfg"), _simulator(item))
    yield pool
    pool.shutdown()


@pytest.fixture(scope="module")
def sim_jobs(request, simulation_pool) -> ModuleJobs:
    """The simulation jobs of the requesting module (its ``SIM_JOBS`` dict)."""
    return ModuleJobs(simulation_pool, request.module)


# --------------------------------------------------------------------------
# Regression evidence (--record)
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class RunRecord:
    """The scoreboard result of one simulator run of the regression."""
    run: str
    cfg: Config
    sim: str
    report: Report
    seeds: dict[str, int]
    full_rate_intervals: np.ndarray    # accept intervals with a request on every cycle


SUMMARY_FIELDS = {
    "transactions": "input transfers (accepted requests)",
    "delivered": "outputs matched to an accepted request",
    "flushed_by_reset": "accepted requests discarded by a reset before their output edge",
    "mismatches": "delivered (u, v) different from the integer oracle",
    "losses": "accepted requests neither delivered nor flushed",
    "duplicates": "outputs with no outstanding request (duplicate or spurious out_valid)",
    "stale": "outputs within the core latency after a reset edge (pre-reset work)",
    "latency_errors": "delivered transactions whose latency differs from the contract",
    "testbench_errors": "E events: timeouts, unknown values, malformed commands",
    "protocol_errors": "event-order errors (sequence numbers, edge order)",
    "latency_observed": "distinct output edge - input edge values",
    "ii_observed": "distinct accept intervals while a request was offered on every cycle",
}
# Failure counts of the summary -> the scoreboard Report list they count.
_COUNTS = {"mismatches": "mismatches", "losses": "lost", "duplicates": "unexpected",
           "stale": "stale", "latency_errors": "latency_errors",
           "testbench_errors": "tb_errors", "protocol_errors": "protocol_errors"}


def _distinct(arrays) -> list[int]:
    """Sorted distinct values of several integer arrays."""
    values = [np.asarray(a, dtype=np.int64).ravel() for a in arrays]
    return np.unique(np.concatenate(values)).tolist() if values else []


class Evidence:
    """Scoreboard reports of the regression runs, one per (run, config, sim).

    Several tests check the same simulator run; the first report handed in
    for a run is kept, so no transaction is counted twice.
    """

    def __init__(self):
        self._runs: dict[tuple[str, str, str], RunRecord] = {}

    def add(self, run: str, cfg: Config, sim: str, report: Report, *,
            seeds: dict[str, int], full_rate_intervals=()) -> None:
        key = (run, cfg.name, sim)
        if key not in self._runs:
            self._runs[key] = RunRecord(run, cfg, sim, report, dict(seeds),
                                        np.asarray(full_rate_intervals, dtype=np.int64))

    def records(self, sim: str) -> list[RunRecord]:
        return [r for r in self._runs.values() if r.sim == sim]

    @staticmethod
    def _totals(records: list[RunRecord]) -> dict:
        """Transaction counts, failure counts and observed cycle numbers."""
        reports = [r.report for r in records]
        totals = {"transactions": sum(r.accepted for r in reports),
                  "delivered": sum(r.delivered for r in reports),
                  "flushed_by_reset": sum(r.flushed for r in reports)}
        totals.update({name: sum(len(getattr(r, attr)) for r in reports)
                       for name, attr in _COUNTS.items()})
        totals["latency_observed"] = _distinct(r.latencies for r in reports)
        totals["ii_observed"] = _distinct(r.full_rate_intervals for r in records)
        totals["ok"] = all(r.ok for r in reports)
        return totals

    def summary(self, sim: str) -> list[dict]:
        """One row per configuration, in manifest order, with per-run detail.
        Configurations outside the manifest follow, in the order they were
        first recorded, with the role ``corner``."""
        roles = {entry.config: entry.role for entry in load_manifest()}
        for record in self.records(sim):
            roles.setdefault(record.cfg, "corner")
        rows = []
        for cfg, role in roles.items():
            records = [r for r in self.records(sim) if r.cfg == cfg]
            if not records:
                continue
            totals = self._totals(records)
            rows.append({
                "config": cfg.name, "role": role, **cfg.defines,
                **{k: v for k, v in totals.items() if k in ("transactions", "delivered",
                                                            "flushed_by_reset", *_COUNTS)},
                "latency_expected": cfg.latency, "latency_observed": totals["latency_observed"],
                "ii_expected": cfg.ii, "ii_observed": totals["ii_observed"],
                "ok": totals["ok"],
                "seeds": dict(sorted({k: v for r in records for k, v in r.seeds.items()}.items())),
                "runs": {r.run: self._totals([r]) for r in records},
            })
        return rows


_EVIDENCE = pytest.StashKey[Evidence]()


def pytest_configure(config):
    config.stash[_EVIDENCE] = Evidence()


@pytest.fixture(scope="session")
def evidence(pytestconfig) -> Evidence:
    """Collects scoreboard reports for ``--record`` (always available)."""
    return pytestconfig.stash[_EVIDENCE]


def _portable(text: str) -> str:
    """``text`` with the repository's absolute location removed."""
    return text.replace(str(ROOT) + "/", "").replace(str(ROOT), ".")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _requirements() -> list[str]:
    lines = (ROOT / "requirements.txt").read_text().splitlines()
    return [re.split(r"[=<>~!\s]", line, maxsplit=1)[0] for line in lines
            if line.strip() and not line.lstrip().startswith("#")]


def _c_compiler() -> str:
    """First line of the C compiler's version banner (VCS compiles through it)."""
    compiler = os.environ.get("VCS_CC", "gcc")
    result = subprocess.run([compiler, "--version"], capture_output=True, text=True)
    return result.stdout.splitlines()[0] if result.returncode == 0 else f"{compiler}: unavailable"


def _tool_record(pytest_config, sim: str, configs: list[Config]) -> dict:
    """Simulator, Python and package versions, exact commands, parameters and seeds."""
    compile_commands = {}
    for cfg in configs:
        # The command line the harness compiled with, as stamped in the build.
        stamp = rtlsim.build_dir(cfg, sim) / "build.json"
        argv = json.loads(stamp.read_text())["argv"] if stamp.is_file() else None
        compile_commands[cfg.name] = _portable(" ".join(argv)) if argv else None
    # The harness's own run command line, with placeholders for its paths:
    # <config> is the configuration name, <run> a fresh build/run/ directory.
    built = Path("build", sim, "<config>", "simv" if sim == "vcs" else "")
    run_dir = Path("<run>")
    run_command = rtlsim._run_command(
        sim, built, rtlsim._plusargs(run_dir / "cmd.txt", run_dir / "rsp.txt", None, None),
        run_dir / "sim.log")
    record = {
        "date_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "simulator": rtlsim.simulator_version(sim),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "packages": {name: importlib.metadata.version(name) for name in _requirements()},
        "pytest_command": _portable(" ".join(["python -m pytest",
                                              *pytest_config.invocation_params.args])),
        "compile_commands": compile_commands,
        "compile_directory": f"build/{sim}/<config> (the paths above are absolute when run)",
        "run_command": " ".join(map(str, run_command)),
        "run_directory": "<run> = a fresh directory under build/run/",
        "parameter_sets": {cfg.name: cfg.defines for cfg in configs},
        "seeds": MANIFEST["seeds"],
        "sources_sha256": {_portable(str(p)): _sha256(p)
                           for p in [*rtlsim.rtl_sources(), rtlsim.TESTBENCH]},
    }
    if sim == "vcs":
        record["c_compiler"] = _c_compiler()
    return record


def _outcomes(session) -> dict[str, int]:
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    stats = reporter.stats if reporter is not None else {}
    return {key: len(stats.get(key, [])) for key in
            ("passed", "failed", "error", "skipped", "deselected")}


def pytest_sessionfinish(session, exitstatus):
    directory = session.config.getoption("record")
    if directory is None:
        return
    sim = session.config.getoption("sim")
    evidence = session.config.stash[_EVIDENCE]
    rows = evidence.summary(sim)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)

    totals = {key: sum(row[key] for row in rows)
              for key in ("transactions", "delivered", "flushed_by_reset", *_COUNTS)}
    summary = {
        "simulator": rtlsim.simulator_version(sim),
        "pytest_exit_status": int(exitstatus),
        "pytest_outcomes": _outcomes(session),
        "regression_ok": bool(rows) and all(row["ok"] for row in rows) and exitstatus == 0,
        "totals": totals,
        "fields": SUMMARY_FIELDS,
        "configs": rows,
    }
    (directory / f"summary_{sim}.json").write_text(json.dumps(summary, indent=1) + "\n")

    columns = ["config", "role", "ARCH", "LUT_BITS", "N_ITER", "UNROLL", "transactions",
               "delivered", "flushed_by_reset", *_COUNTS, "latency_expected", "latency_observed",
               "ii_expected", "ii_observed", "seeds", "ok"]
    with open(directory / f"summary_{sim}.csv", "w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            flat = dict(row)
            for key in ("latency_observed", "ii_observed"):
                flat[key] = " ".join(map(str, row[key]))
            flat["seeds"] = " ".join(f"{k}={v}" for k, v in row["seeds"].items())
            writer.writerow(flat)

    configs = [Config.from_name(row["config"]) for row in rows]
    record = _tool_record(session.config, sim, configs)
    (directory / f"versions_{sim}.json").write_text(json.dumps(record, indent=1) + "\n")
