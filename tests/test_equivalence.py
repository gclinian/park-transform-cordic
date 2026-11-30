"""Every phase code on the RTL, and bit-equivalence of schedules (SPEC.md
section 2: "Expect bit-for-bit agreement with folded outputs at equal N";
docs/DESIGN.md sections 9.1 to 9.3).

    source env.sh && python -m pytest tests/test_equivalence.py

Every configuration in ``params/manifest.json``, and the parameter corners
below, simulates the same seeded stream: every one of the 65,536 phase codes
once, with a random vector and alternating modes, followed by 10,000 requests
drawn over the full code ranges.  Each must match the integer oracle with its
contract latency and II (requests are offered on every cycle), which
exercises every ROM word of every LUT and every coefficient of every CORDIC
configuration.

Configurations of one arithmetic family with equal precision
(``Config.family`` and ``Config.precision``) are schedules of one
recurrence: folded or pipelined, at every UNROLL.  Their RTL must also
produce identical (u, v) transaction by transaction; each group is compared
with its folded UNROLL = 1 member.  The groups hold folded and pipelined
CORDIC at every N of the manifest, the unrolling study at N = 14 and the
rotator cores (section 9.4), and the corners of the parameter ranges outside
the manifest, for all four architectures UNROLL applies to: N_ITER = 1,
N_ITER = 24, UNROLL = N_ITER (a one-cycle rotation), and UNROLL values that
do not divide N_ITER, so that copies pass their input through in the last
rotation cycle (10/3, 24/5, 24/23; the manifest adds 14/4).  The summary lists
the corners after the manifest rows with the role ``corner``; they also run
the protocol batch of tests/test_protocol.py.  Under ``--sim=xrun`` the
cross-simulator subset of ``conftest.py`` runs the stream (``cross_sim``).
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import numpy as np
import pytest

import rtlsim
import scoreboard
from parkfx import Config, load_manifest

ROOT = Path(__file__).resolve().parents[1]
SEEDS = json.loads((ROOT / "params" / "manifest.json").read_text())["seeds"]

ARCHES = ("fold", "pipe", "rfold", "rpipe")       # the cores that UNROLL applies to
CORNERS = {1: (1,), 10: (1, 3, 10), 24: (1, 5, 23, 24)}   # N_ITER -> UNROLL values
MANIFEST_CONFIGS = [entry.config for entry in load_manifest()]
CORNER_CONFIGS = [cfg for cfg in dict.fromkeys(
    Config(arch, n_iter=n, unroll=u) for n, unrolls in CORNERS.items()
    for arch in ARCHES for u in unrolls) if cfg not in MANIFEST_CONFIGS]
CONFIGS = MANIFEST_CONFIGS + CORNER_CONFIGS

RANDOM_TAIL = 10_000
PHASES = 1 << 16
# Seed of this stream: the manifest's random_regression seed plus a stream
# label, so it does not repeat the draws of tests/test_random.py.
STREAM_LABEL = 6
STREAM_SEEDS = {"random_regression": SEEDS["random_regression"], "stream_label": STREAM_LABEL}


def schedule_groups(configs: list[Config]) -> dict[str, tuple[Config, ...]]:
    """Configurations with the same family and precision, where there are
    several; the folded UNROLL = 1 member (the reference) first."""
    groups: dict[str, list[Config]] = defaultdict(list)
    for cfg in configs:
        groups[f"{cfg.family}{cfg.precision}"].append(cfg)
    return {key: tuple(sorted(group, key=lambda c: (not c.folded, c.unroll)))
            for key, group in groups.items() if len(group) > 1}


GROUPS = schedule_groups(CONFIGS)


def phase_sweep_requests() -> dict[str, np.ndarray]:
    rng = np.random.default_rng([SEEDS["random_regression"], STREAM_LABEL])
    n = PHASES + RANDOM_TAIL
    theta = np.concatenate([np.arange(PHASES), rng.integers(0, PHASES, RANDOM_TAIL)])
    mode = np.concatenate([np.arange(PHASES) % 2, rng.integers(0, 2, RANDOM_TAIL)])
    x, y = rng.integers(-(1 << 15), 1 << 15, (2, n))
    return {"mode": mode, "theta": theta, "x": x, "y": y}


def run_phase_sweep(cfg: Config, sim: str, extra_defines: dict | None = None) -> rtlsim.Stream:
    return rtlsim.run_stream(cfg, **phase_sweep_requests(), sim=sim, extra_defines=extra_defines)


SIM_JOBS = {"phase_sweep": run_phase_sweep}


@pytest.fixture
def phase_sweep(sim_jobs, cfg, sim):
    return sim_jobs.get("phase_sweep", cfg, sim)


@pytest.mark.rtl
@pytest.mark.cross_sim
@pytest.mark.parametrize("cfg", CONFIGS, ids=str)
def test_every_phase_matches_integer_oracle(phase_sweep, cfg, sim, evidence, measure):
    req = phase_sweep_requests()
    report = scoreboard.check_stream(cfg, req["mode"], req["theta"], req["x"], req["y"],
                                     phase_sweep)
    evidence.add("phase_sweep", cfg, sim, report, seeds=STREAM_SEEDS,
                 full_rate_intervals=report.intervals)
    measure("every_phase", cfg, sim, phases=len(set(req["theta"].tolist())),
            transactions=report.accepted, mismatches=len(report.mismatches))
    report.assert_ok()
    assert set(req["theta"][:PHASES].tolist()) == set(range(PHASES))
    assert set(report.latencies.tolist()) == {cfg.latency}
    assert set(report.intervals.tolist()) == {cfg.ii}


def test_schedules_of_one_family_are_grouped():
    """Folded and pipelined cores of one family pair up at every N the
    manifest has for both; every arch-extension row and every corner is in a
    group whose reference is its family's folded UNROLL = 1 core; the corners
    named in the module docstring occur for all four architectures."""
    for name, group in GROUPS.items():
        assert len({(cfg.family, cfg.precision) for cfg in group}) == 1
        assert len(set(group)) == len(group)
        assert group[0].folded and group[0].unroll == 1, name
    for family in ("cordic", "rotator"):
        paired = {cfg.n_iter for group in GROUPS.values() for cfg in group
                  if cfg.family == family}
        folded = {cfg.n_iter for cfg in CONFIGS if cfg.family == family and cfg.folded}
        pipelined = {cfg.n_iter for cfg in CONFIGS if cfg.family == family and not cfg.folded}
        assert paired >= folded & pipelined, family
    grouped = {cfg for group in GROUPS.values() for cfg in group}
    extension = [e.config for e in load_manifest() if e.role == "arch-extension"]
    assert set(extension) | set(CORNER_CONFIGS) <= grouped
    for arch in ARCHES:
        mine = [c for c in CONFIGS if c.arch == arch]
        assert any(c.n_iter == 1 for c in mine) and any(c.n_iter == 24 for c in mine)
        assert any(c.unroll == c.n_iter > 1 for c in mine)
        assert any(c.n_iter % c.unroll and c.rotation_cycles > 1 for c in mine)
        assert any(c.rotation_cycles == 2 and c.n_iter % c.unroll for c in mine)   # 24/23


@pytest.mark.rtl
@pytest.mark.parametrize("group", GROUPS.values(), ids=GROUPS.keys())
def test_schedules_of_one_family_agree_bit_for_bit(sim_jobs, group, sim, measure):
    first, *others = group
    reference = sim_jobs.get("phase_sweep", first, sim)
    req = phase_sweep_requests()
    for cfg in others:
        stream = sim_jobs.get("phase_sweep", cfg, sim)
        assert len(stream.u) == len(reference.u) == len(req["mode"])
        differ = np.flatnonzero((stream.u != reference.u) | (stream.v != reference.v))
        measure("schedules_agree", cfg, sim, against=first.name,
                transactions=len(stream.u), differing=int(differ.size))
        if differ.size:
            i = differ[0]
            pytest.fail(f"{differ.size} transactions differ; first is #{i}: mode {req['mode'][i]} "
                        f"theta {req['theta'][i]} x {req['x'][i]} y {req['y'][i]} -> "
                        f"{first} ({reference.u[i]}, {reference.v[i]}), "
                        f"{cfg} ({stream.u[i]}, {stream.v[i]})")
