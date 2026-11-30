"""Shared pytest setup.

* Tests marked ``rtl`` run a simulator: the test's ``sim`` parameter, VCS when
  it has none.  They are skipped when that simulator is not on PATH.
* Every simulator launch here waits for license checkouts (about 20 s for VCS
  and 60 s for Xcelium on this site), so simulations run in background
  threads: the ``sim_jobs`` fixture submits the simulations of all selected
  tests of a module at once and the waits overlap instead of adding up.
* The report header records the simulator versions.
"""
from __future__ import annotations

import shutil
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Callable

import pytest

import rtlsim


def _simulator(item: pytest.Item) -> str:
    callspec = getattr(item, "callspec", None)
    return callspec.params.get("sim", "vcs") if callspec else "vcs"


def pytest_report_header(config):
    versions = [rtlsim.simulator_version(sim) for sim in rtlsim.SIMULATORS if shutil.which(sim)]
    return "simulators: " + (", ".join(versions) or "none on PATH")


def pytest_collection_modifyitems(config, items):
    for item in items:
        if item.get_closest_marker("rtl"):
            sim = _simulator(item)
            if shutil.which(sim) is None:
                item.add_marker(pytest.mark.skip(reason=f"{sim} is not on PATH (source env.sh)"))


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


@pytest.fixture(scope="session")
def simulation_pool():
    pool = SimulationPool(workers=32)
    yield pool
    pool.shutdown()


class ModuleJobs:
    """The simulation jobs of one test module, by name: ``fn(cfg, sim)``."""

    def __init__(self, pool: SimulationPool, jobs: dict[str, Callable]):
        self._pool = pool
        self._jobs = jobs

    def submit(self, name: str, cfg, sim: str) -> Future:
        return self._pool.submit((name, sim, cfg.name), self._jobs[name], cfg, sim)

    def get(self, name: str, cfg, sim: str):
        """Result of job ``name`` for ``cfg`` on ``sim``, started now if needed."""
        return self.submit(name, cfg, sim).result()


@pytest.fixture(scope="module")
def sim_jobs(request, simulation_pool) -> ModuleJobs:
    """The simulation jobs of the requesting module (its ``SIM_JOBS`` dict).

    Before the first test of the module runs, the job behind every
    ``SIM_JOBS`` fixture used by a selected, runnable test of the module is
    submitted, keyed by that test's ``cfg`` and ``sim`` parameters.
    """
    jobs = ModuleJobs(simulation_pool, request.module.SIM_JOBS)
    for item in request.session.items:
        if item.module is not request.module or item.get_closest_marker("skip"):
            continue
        for name in request.module.SIM_JOBS.keys() & set(item.fixturenames):
            jobs.submit(name, item.callspec.params["cfg"], _simulator(item))
    return jobs
