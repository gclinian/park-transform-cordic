"""HOLD_COEF changes no output value and no cycle (docs/DESIGN.md 3.5, 9.2).

    source env.sh && python -m pytest tests/test_hold.py

``HOLD_COEF = 1``, the default, makes the register after the rotation of a
folded core (the coefficient register of ``trig_cordic_folded`` with its
aligned mode, x, y copies, and the output register of ``park_rot_folded``)
load only on the edge that produces a result.  ``HOLD_COEF = 0`` loads it on
every edge, as the RTL did before, so that the saving can be measured with
the same source.

Every folded configuration of the regression is built a second time with
``+define+HOLD_COEF=0`` and runs every regression stimulus that its default
build runs: the protocol batch (tests/test_protocol.py) and, where the
configuration takes part in them, the directed batch (tests/test_arith.py),
the random streams (tests/test_random.py), the phase sweep
(tests/test_equivalence.py), the rotator's tie batch (tests/test_rotator.py)
and the harness's protocol scenario and random stream (tests/test_harness.py).
Each event log must equal the one of the default build that those modules
check, event for event (for a stream: every accept edge, output edge and
(u, v)), so every check of the regression holds for both settings.  Under
``--sim=xrun`` the folded configurations of the cross-simulator subset run.
"""
from __future__ import annotations

import numpy as np
import pytest

import rtlsim
import test_arith
import test_equivalence
import test_harness
import test_protocol
import test_random
import test_rotator
from conftest import ModuleJobs
from parkfx import Config

WITHOUT_HOLD = {"HOLD_COEF": 0}

# Stimulus -> (module, the name of its run in the module's SIM_JOBS, the
# configurations the module runs it on).
STIMULI = {
    "protocol": (test_protocol, "protocol_events", test_protocol.CONFIGS),
    "directed": (test_arith, "directed_events", test_arith.CONFIGS),
    "random": (test_random, "random_stream", test_random.CONFIGS),
    "phase_sweep": (test_equivalence, "phase_sweep", test_equivalence.CONFIGS),
    "rotator_ties": (test_rotator, "tie_events", test_rotator.CONFIGS),
    "harness_protocol": (test_harness, "protocol_events",
                         [*test_harness.DEFAULTS, *test_harness.ROTATORS]),
    "harness_random": (test_harness, "random_stream",
                       [*test_harness.DEFAULTS, *test_harness.ROTATORS]),
}
CONFIGS = [cfg for cfg in dict.fromkeys(c for _, _, configs in STIMULI.values() for c in configs)
           if cfg.folded]


def stimuli(cfg: Config) -> list[str]:
    return [name for name, (_, _, configs) in STIMULI.items() if cfg in configs]


def run_without_hold(cfg: Config, sim: str) -> dict:
    """Every stimulus of ``cfg`` on its HOLD_COEF = 0 build."""
    return {name: STIMULI[name][0].SIM_JOBS[STIMULI[name][1]](cfg, sim,
                                                              extra_defines=WITHOUT_HOLD)
            for name in stimuli(cfg)}


SIM_JOBS = {"without_hold": run_without_hold}


@pytest.fixture
def without_hold(sim_jobs, cfg, sim):
    return sim_jobs.get("without_hold", cfg, sim)


def transactions(log) -> int:
    if isinstance(log, rtlsim.Stream):
        return len(log.u)
    return sum(isinstance(event, rtlsim.Accept) for event in log)


def identical(a, b) -> bool:
    if isinstance(a, rtlsim.Stream):
        return all(np.array_equal(x, y) for x, y in zip(a, b))
    return a == b


def test_every_folded_configuration_of_the_regression_is_covered():
    assert all(cfg.arch in ("fold", "rfold") for cfg in CONFIGS)
    names = {cfg.name for cfg in CONFIGS}
    assert {"fold14", "rfold14", "fold14u4", "rfold14u4", "fold1", "rfold24u23"} <= names
    assert {name for cfg in CONFIGS for name in stimuli(cfg)} == set(STIMULI)
    assert stimuli(Config("fold", n_iter=14)) == [
        "protocol", "directed", "random", "phase_sweep", "harness_protocol", "harness_random"]


@pytest.mark.rtl
@pytest.mark.cross_sim
@pytest.mark.parametrize("cfg", CONFIGS, ids=str)
def test_hold_changes_no_event(without_hold, simulation_pool, cfg, sim, measure):
    differing = []
    for name, log in without_hold.items():
        module, job, _ = STIMULI[name]
        if not identical(log, ModuleJobs(simulation_pool, module).get(job, cfg, sim)):
            differing.append(name)
    measure("coefficient_hold", cfg, sim, stimuli=list(without_hold),
            transactions=sum(map(transactions, without_hold.values())), differing=differing)
    assert not differing
