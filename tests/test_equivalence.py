"""Bit-equivalence of the folded and pipelined CORDIC RTL (SPEC.md section 2:
"Expect bit-for-bit agreement with folded outputs at equal N").

    source env.sh && python -m pytest tests/test_equivalence.py

fold<N> and pipe<N> for N = 10, 14 and 16 each simulate the same seeded
stream: every one of the 65,536 phase codes once, with a random vector and
alternating modes, followed by 10,000 requests drawn over the full code
ranges.  The two RTL schedules must produce identical (u, v) transaction by
transaction, and each must also match the integer oracle with the contract
latency.  Requests are offered on every cycle, so the stream also shows the
folded II of N + 1 against the pipelined II of 1.  VCS only.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

import rtlsim
import scoreboard
from parkfx import Config

ROOT = Path(__file__).resolve().parents[1]
SEEDS = json.loads((ROOT / "params" / "manifest.json").read_text())["seeds"]

N_ITERS = (10, 14, 16)
RANDOM_TAIL = 10_000
PHASES = 1 << 16
# Seed of this stream: the manifest's random_regression seed plus a stream
# label, so it does not repeat the draws of tests/test_random.py.
STREAM_LABEL = 6

PAIRS = {n: (Config("fold", n_iter=n), Config("pipe", n_iter=n)) for n in N_ITERS}


def equivalence_requests() -> dict[str, np.ndarray]:
    rng = np.random.default_rng([SEEDS["random_regression"], STREAM_LABEL])
    n = PHASES + RANDOM_TAIL
    theta = np.concatenate([np.arange(PHASES), rng.integers(0, PHASES, RANDOM_TAIL)])
    mode = np.concatenate([np.arange(PHASES) % 2, rng.integers(0, 2, RANDOM_TAIL)])
    x, y = rng.integers(-(1 << 15), 1 << 15, (2, n))
    return {"mode": mode, "theta": theta, "x": x, "y": y}


def run_equivalence(cfg: Config, sim: str) -> rtlsim.Stream:
    return rtlsim.run_stream(cfg, **equivalence_requests(), sim=sim)


SIM_JOBS = {"equivalence_stream": run_equivalence}


@pytest.fixture
def equivalence_stream(sim_jobs, cfg, sim):
    return sim_jobs.get("equivalence_stream", cfg, sim)


@pytest.mark.rtl
@pytest.mark.parametrize("cfg", [cfg for pair in PAIRS.values() for cfg in pair], ids=str)
def test_stream_matches_integer_oracle(equivalence_stream, cfg, sim, evidence):
    req = equivalence_requests()
    report = scoreboard.check_stream(cfg, req["mode"], req["theta"], req["x"], req["y"],
                                     equivalence_stream)
    evidence.add("equivalence", cfg, sim, report,
                 seeds={"random_regression": SEEDS["random_regression"]},
                 full_rate_intervals=report.intervals)
    report.assert_ok()
    assert set(report.latencies.tolist()) == {cfg.n_iter + 4}
    assert set(report.intervals.tolist()) == {cfg.n_iter + 1 if cfg.arch == "fold" else 1}


@pytest.mark.rtl
@pytest.mark.parametrize("n_iter", N_ITERS)
def test_folded_and_pipelined_rtl_agree_bit_for_bit(sim_jobs, n_iter, sim):
    fold_cfg, pipe_cfg = PAIRS[n_iter]
    fold = sim_jobs.get("equivalence_stream", fold_cfg, sim)
    pipe = sim_jobs.get("equivalence_stream", pipe_cfg, sim)
    req = equivalence_requests()
    assert len(fold.u) == len(pipe.u) == len(req["mode"])
    differ = np.flatnonzero((fold.u != pipe.u) | (fold.v != pipe.v))
    if differ.size:
        i = differ[0]
        pytest.fail(f"{differ.size} transactions differ; first is #{i}: mode {req['mode'][i]} "
                    f"theta {req['theta'][i]} x {req['x'][i]} y {req['y'][i]} -> "
                    f"{fold_cfg} ({fold.u[i]}, {fold.v[i]}), {pipe_cfg} ({pipe.u[i]}, {pipe.v[i]})")
    assert np.array_equal(fold.output_cycle - fold.accept_cycle,
                          pipe.output_cycle - pipe.accept_cycle)
