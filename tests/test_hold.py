"""HOLD_COEF: the register after a folded core's rotation holds its result,
and the setting changes no output value and no cycle (docs/DESIGN.md 3.5, 9.2).

    source env.sh && python -m pytest tests/test_hold.py

``HOLD_COEF = 1``, the default, makes the register after the rotation of a
folded core (the coefficient register of ``trig_cordic_folded`` with its
aligned mode, x, y copies, and the output register of ``park_rot_folded``)
load only on the edge that produces a result.  ``HOLD_COEF = 0`` loads it on
every edge, as the RTL did before, so that the saving can be measured with
the same source.  Two checks, on every folded configuration of the
regression (under ``--sim=xrun`` on the folded configurations of the
cross-simulator subset):

* ``hold_register``: both builds run one short batch with a VCD dump.  With
  ``HOLD_COEF = 1`` every output of that register may change only on an edge
  at which ``out_valid`` of the engine rises, i.e. at most once per result;
  with ``HOLD_COEF = 0`` the coefficient (``out_cos``, or a rotator's ``u``)
  must also change in between, so the two builds really differ.
* ``coefficient_hold``: the ``HOLD_COEF = 0`` build runs the regression's
  batch and stream stimuli that check values: the protocol batch
  (tests/test_protocol.py) and, where the configuration takes part in them,
  the directed batch (tests/test_arith.py), the random streams
  (tests/test_random.py), the phase sweep (tests/test_equivalence.py), the
  rotator's tie batch (tests/test_rotator.py) and the harness's protocol
  scenario and random stream (tests/test_harness.py).  Each event log must
  equal the one of the default build that those modules check, event for
  event (for a stream: every accept edge, output edge and (u, v)), so every
  value and cycle check of those modules holds for both settings.  Not
  repeated at ``HOLD_COEF = 0``: the harness's session, timeout, probe,
  unknown-value and waveform scenarios (they check the testbench and the
  harness), the waveform of tests/test_rotator.py and the RTL subset of
  tests/test_accuracy.py.
"""
from __future__ import annotations

import functools
import tempfile
from pathlib import Path

import numpy as np
import pytest

import rtlsim
import scoreboard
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

# The register after the rotation, per folded architecture: its instance
# under the testbench's DUT and the outputs HOLD_COEF governs, the
# coefficient (or result) word first.
HELD_REGISTER = {"fold": ("g_fold.u_trig", ("out_cos", "out_sin", "out_mode", "out_x", "out_y")),
                 "rfold": ("g_rfold.u_rot", ("u", "v"))}
# Six requests in both modes: back to back (each accepted on the edge that
# loads the previous result), after idle edges, and after a gap.
WAVEFORM_COMMANDS = ["R 2", "T 0 1000 16384 0 0", "T 1 4096 -100 200 0",
                     "T 0 30000 -32768 32767 0", "D", "I 7", "T 1 65535 5 -7 3",
                     "T 1 12345 1000 -2000 0", "T 0 40000 -5 9 0", "D"]
WAVEFORM_REQUESTS = sum(command.startswith("T") for command in WAVEFORM_COMMANDS)


def stimuli(cfg: Config) -> list[str]:
    return [name for name, (_, _, configs) in STIMULI.items() if cfg in configs]


def run_without_hold(cfg: Config, sim: str) -> dict:
    """Every stimulus of ``cfg`` on its HOLD_COEF = 0 build."""
    return {name: STIMULI[name][0].SIM_JOBS[STIMULI[name][1]](cfg, sim,
                                                              extra_defines=WITHOUT_HOLD)
            for name in stimuli(cfg)}


def _value(text: str):
    """A VCD value, with a binary vector as its integer (VCD may drop
    leading zeros) and anything holding x or z as written."""
    return int(text, 2) if text and set(text) <= {"0", "1"} else text


def vcd_changes(vcd: str, scope: str, signals) -> dict[str, list[tuple[int, object]]]:
    """Value changes of ``signals`` of ``scope`` after their first dumped
    value: name -> [(time, value)], values as :func:`_value` gives them."""
    idents = test_rotator.vcd_scopes(vcd)[scope]
    names: dict[str, list[str]] = {}
    for name in signals:
        names.setdefault(idents[name], []).append(name)
    changes = {name: [] for name in signals}
    last: dict[str, object] = {}
    time = 0
    for line in vcd.split("$enddefinitions", 1)[1].splitlines():
        line = line.strip()
        if not line or line.startswith("$"):
            continue
        if line.startswith("#"):
            time = int(line[1:])
            continue
        if line[0] in "bBrR":
            text, ident = line[1:].split()
        else:
            text, ident = line[0], line[1:]
        value = _value(text)
        for name in names.get(ident, ()):
            if name in last and last[name] != value:
                changes[name].append((time, value))
            last[name] = value
    return changes


def run_held_register(cfg: Config, sim: str, extra_defines: dict | None = None) -> dict:
    """WAVEFORM_COMMANDS with a VCD dump: the events, the edges (VCD times) at
    which the engine's out_valid rises, and the change times of every output
    of the register after the rotation."""
    scope, held = HELD_REGISTER[cfg.arch]
    with tempfile.TemporaryDirectory() as tmp:
        vcd = Path(tmp) / "wave.vcd"
        events = rtlsim.run_batch(cfg, WAVEFORM_COMMANDS, sim=sim, vcd=vcd,
                                  extra_defines=extra_defines)
        changes = vcd_changes(vcd.read_text(), f"tb_park_core.dut.{scope}", ("out_valid", *held))
    return {"events": events,
            "results": [time for time, value in changes.pop("out_valid") if value == 1],
            "changes": {name: [time for time, _ in found] for name, found in changes.items()}}


SIM_JOBS = {"without_hold": run_without_hold,
            "register_with_hold": run_held_register,
            "register_without_hold": functools.partial(run_held_register,
                                                       extra_defines=WITHOUT_HOLD)}


@pytest.fixture
def without_hold(sim_jobs, cfg, sim):
    return sim_jobs.get("without_hold", cfg, sim)


@pytest.fixture
def register_with_hold(sim_jobs, cfg, sim):
    return sim_jobs.get("register_with_hold", cfg, sim)


@pytest.fixture
def register_without_hold(sim_jobs, cfg, sim):
    return sim_jobs.get("register_without_hold", cfg, sim)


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
    assert set(HELD_REGISTER) == {cfg.arch for cfg in CONFIGS}
    names = {cfg.name for cfg in CONFIGS}
    assert {"fold14", "rfold14", "fold14u4", "rfold14u4", "fold1", "rfold24u23"} <= names
    assert {name for cfg in CONFIGS for name in stimuli(cfg)} == set(STIMULI)
    assert stimuli(Config("fold", n_iter=14)) == [
        "protocol", "directed", "random", "phase_sweep", "harness_protocol", "harness_random"]


# Both scope styles: VCS writes a generate block and its instance as one
# scope, Xcelium as two.  "!" is clk, '"' out_valid, "#" the held word.
VCD_VCS = """$scope module tb $end
$scope module g_fold.u_trig $end
$var wire 1 ! clk $end
$var wire 1 " out_valid $end
$var reg 4 # out_cos [3:0] $end
$upscope $end
$upscope $end
$enddefinitions $end
#0
$dumpvars
0!
x"
bx #
$end
#5
1!
0"
#10
0!
#15
1!
b101 #
1"
#25
1!
0"
b0101 #
#35
b11 #
"""
VCD_XRUN = VCD_VCS.replace("$scope module g_fold.u_trig $end",
                           "$scope module g_fold $end\n$scope module u_trig $end").replace(
    "$upscope $end\n$upscope $end", "$upscope $end\n$upscope $end\n$upscope $end")


@pytest.mark.parametrize("vcd", [VCD_VCS, VCD_XRUN], ids=["one_scope", "two_scopes"])
def test_vcd_changes_skip_the_dump_and_unchanged_values(vcd):
    changes = vcd_changes(vcd, "tb.g_fold.u_trig", ("out_valid", "out_cos"))
    assert changes == {"out_valid": [(5, 0), (15, 1), (25, 0)],
                       "out_cos": [(15, 5), (35, 3)]}     # b0101 at 25 is no change


@pytest.mark.rtl
@pytest.mark.cross_sim
@pytest.mark.parametrize("cfg", CONFIGS, ids=str)
def test_held_register_loads_only_with_a_result(register_with_hold, register_without_hold, cfg,
                                                sim, measure):
    """DESIGN 3.5 and 9.2: with HOLD_COEF = 1 every output of the register
    after the rotation changes only on an edge at which out_valid rises;
    with HOLD_COEF = 0 the coefficient also changes in between."""
    for run in (register_with_hold, register_without_hold):
        scoreboard.check_events(cfg, run["events"]).assert_ok()
    results = register_with_hold["results"]
    word = HELD_REGISTER[cfg.arch][1][0]

    def off_result_edges(run) -> dict[str, int]:
        return {name: len(set(times) - set(results)) for name, times in run["changes"].items()}

    held, every_edge = off_result_edges(register_with_hold), off_result_edges(register_without_hold)
    measure("hold_register", cfg, sim, results=len(results),
            changes_hold={n: len(t) for n, t in register_with_hold["changes"].items()},
            changes_every_edge={n: len(t) for n, t in register_without_hold["changes"].items()},
            off_result_edges_hold=held, off_result_edges_every_edge=every_edge)
    assert len(results) == WAVEFORM_REQUESTS
    assert register_without_hold["results"] == results
    assert not any(held.values()), f"HOLD_COEF = 1 loads between results: {held}"
    assert register_with_hold["changes"][word], f"{word} never loaded"
    assert every_edge[word] > 0, f"HOLD_COEF = 0 left {word} unchanged between results"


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
