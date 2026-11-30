"""Bit-equivalence of every schedule of one arithmetic family on the RTL
(docs/DESIGN.md sections 9.1 to 9.3): folded or pipelined, at every UNROLL.

    source env.sh && python -m pytest tests/test_schedules.py

The configurations fall into groups of equal ``Config.family`` and
``Config.precision`` (N_ITER).  UNROLL and the folded or pipelined schedule
move registers but never change a value, so every member of a group must
deliver the same (u, v) for the same requests:

* the CORDIC cores at N = 14 with UNROLL 1, 2, 4, 7 and 14, folded and
  pipelined (the unrolling study of section 9.4);
* the rotator cores (ARCH 3, 4) likewise at N = 14, and folded against
  pipelined at N = 8, 10, 12 and 16 (the rotator precision study);
* corners of the parameter ranges outside the manifest, for all four
  architectures: N_ITER = 1, N_ITER = 24, UNROLL = N_ITER (a one-cycle
  rotation), and UNROLL values that do not divide N_ITER, so that copies pass
  their input through in the last rotation cycle (10/3, 24/5, 24/23; the
  manifest adds 14/4).  The summary lists these with the role ``corner``.

Every configuration simulates the same seeded stream: each of the 65,536 phase
codes once, with a random vector and alternating modes, then 10,000 requests
drawn over the full code ranges, offered on every cycle.  Each configuration
must match the integer oracle with the latency of the section 9.3 table and
accept at its initiation interval (``Config.latency`` and ``Config.ii``, which
tests/test_models.py holds to the table), and every member of a group must
agree with the group's first member, its folded UNROLL = 1 core, transaction
by transaction.  VCS only.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

import rtlsim
import scoreboard
from parkfx import Config, load_manifest

ROOT = Path(__file__).resolve().parents[1]
SEEDS = json.loads((ROOT / "params" / "manifest.json").read_text())["seeds"]

ARCHES = ("fold", "pipe", "rfold", "rpipe")       # the cores that UNROLL applies to
UNROLLS_AT_14 = (1, 2, 4, 7, 14)                   # section 9.4
ROTATOR_N_ITERS = (8, 10, 12, 16)                  # section 9.4, besides 14
CORNERS = {1: (1,), 10: (1, 3, 10), 24: (1, 5, 23, 24)}   # N_ITER -> UNROLL values

RANDOM_TAIL = 10_000
PHASES = 1 << 16
# Seed of this stream: the manifest's random_regression seed plus a stream
# label, so it repeats neither tests/test_random.py nor tests/test_equivalence.py.
STREAM_LABEL = 9


def schedule_configs() -> list[Config]:
    """Every configuration of this module, without repeats, in group order."""
    configs = [Config(arch, n_iter=14, unroll=u) for arch in ARCHES for u in UNROLLS_AT_14]
    configs += [Config(arch, n_iter=n) for n in ROTATOR_N_ITERS for arch in ("rfold", "rpipe")]
    configs += [Config(arch, n_iter=n, unroll=u) for n, unrolls in CORNERS.items()
                for arch in ARCHES for u in unrolls]
    return list(dict.fromkeys(configs))


CONFIGS = schedule_configs()


def group_name(cfg: Config) -> str:
    return f"{cfg.family}{cfg.precision}"


GROUPS: dict[str, list[Config]] = {}
for _cfg in CONFIGS:
    GROUPS.setdefault(group_name(_cfg), []).append(_cfg)


def schedule_requests() -> dict[str, np.ndarray]:
    rng = np.random.default_rng([SEEDS["random_regression"], STREAM_LABEL])
    n = PHASES + RANDOM_TAIL
    theta = np.concatenate([np.arange(PHASES), rng.integers(0, PHASES, RANDOM_TAIL)])
    mode = np.concatenate([np.arange(PHASES) % 2, rng.integers(0, 2, RANDOM_TAIL)])
    x, y = rng.integers(-(1 << 15), 1 << 15, (2, n))
    return {"mode": mode, "theta": theta, "x": x, "y": y}


def run_schedule(cfg: Config, sim: str) -> rtlsim.Stream:
    return rtlsim.run_stream(cfg, **schedule_requests(), sim=sim)


SIM_JOBS = {"schedule_stream": run_schedule}


@pytest.fixture
def schedule_stream(sim_jobs, cfg, sim):
    return sim_jobs.get("schedule_stream", cfg, sim)


# ---------------------------------------------------------------------------
# The groups (no simulator)
# ---------------------------------------------------------------------------

def test_groups_cover_the_extension_rows_and_the_parameter_corners():
    """Every arch-extension row of the manifest is here with an UNROLL = 1
    folded reference of its group, and the corners named in the module
    docstring occur for all four architectures."""
    extension = [e.config for e in load_manifest() if e.role == "arch-extension"]
    assert set(extension) <= set(CONFIGS)
    for name, members in GROUPS.items():
        first = members[0]
        assert first.folded and first.unroll == 1, name
        assert len(members) > 1 and len({(c.family, c.precision) for c in members}) == 1
    for arch in ARCHES:
        mine = [c for c in CONFIGS if c.arch == arch]
        assert any(c.n_iter == 1 for c in mine) and any(c.n_iter == 24 for c in mine)
        assert any(c.unroll == c.n_iter > 1 for c in mine)
        assert any(c.n_iter % c.unroll and c.rotation_cycles > 1 for c in mine)
        assert any(c.rotation_cycles == 2 and c.n_iter % c.unroll for c in mine)   # 24/23


# ---------------------------------------------------------------------------
# RTL
# ---------------------------------------------------------------------------

@pytest.mark.rtl
@pytest.mark.parametrize("cfg", CONFIGS, ids=str)
def test_stream_matches_integer_oracle_at_the_contract_cycles(schedule_stream, cfg, sim,
                                                               evidence):
    req = schedule_requests()
    report = scoreboard.check_stream(cfg, req["mode"], req["theta"], req["x"], req["y"],
                                     schedule_stream)
    evidence.add("schedules", cfg, sim, report,
                 seeds={"random_regression": SEEDS["random_regression"]},
                 full_rate_intervals=report.intervals)
    report.assert_ok()
    assert set(report.latencies.tolist()) == {cfg.latency}
    assert set(report.intervals.tolist()) == {cfg.ii}


@pytest.mark.rtl
@pytest.mark.parametrize("group", GROUPS)
def test_schedules_of_one_family_agree_bit_for_bit(sim_jobs, group, sim):
    reference, *others = GROUPS[group]
    ref = sim_jobs.get("schedule_stream", reference, sim)
    req = schedule_requests()
    assert len(ref.u) == len(req["mode"])
    for cfg in others:
        got = sim_jobs.get("schedule_stream", cfg, sim)
        differ = np.flatnonzero((got.u != ref.u) | (got.v != ref.v))
        if differ.size:
            i = differ[0]
            pytest.fail(f"{differ.size} transactions differ; first is #{i}: mode "
                        f"{req['mode'][i]} theta {req['theta'][i]} x {req['x'][i]} "
                        f"y {req['y'][i]} -> {reference} ({ref.u[i]}, {ref.v[i]}), "
                        f"{cfg} ({got.u[i]}, {got.v[i]})")
