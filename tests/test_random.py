"""Seeded random regression on the RTL (SPEC.md section 3, "Arithmetic and
protocol": at least 10,000 random vectors per mode per default architecture).

    source env.sh && python -m pytest tests/test_random.py

Each configuration runs one simulator stream made of two parts:

* ``full_range``: x, y and theta uniform over their whole code ranges (so
  the stream includes saturating outputs), seed ``random_regression``;
* ``unit_disk``: vectors uniform over the disk of norm <= 1, drawn by
  rejection sampling on integer codes, seed ``unit_disk``.

Each part holds exactly ``per_mode`` requests of each mode in random order.
The first half of each part offers a request on every cycle, the second half
waits a random 0 to II + 4 idle edges before each request.  Seeds come from
``params/manifest.json``.  The default configurations and their rotator
counterparts rfold14 and rpipe14 (docs/DESIGN.md section 9.4) run 10,000
requests per mode per part, the other manifest configurations a lighter
1,000.  Under ``--sim=xrun`` the cross-simulator subset of ``conftest.py``
runs the same streams (marker ``cross_sim``): a stream costs Xcelium nothing
next to its license wait.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

import numpy as np
import pytest

import rtlsim
import scoreboard
from parkfx import DEFAULTS, Config, load_manifest, park_int_vec

ROOT = Path(__file__).resolve().parents[1]
SEEDS = json.loads((ROOT / "params" / "manifest.json").read_text())["seeds"]
CONFIGS = [entry.config for entry in load_manifest()]
FULL_LENGTH = (*DEFAULTS, Config("rfold", n_iter=14), Config("rpipe", n_iter=14))

ONE = 1 << 14
MAX, MIN = (1 << 15) - 1, -(1 << 15)
EXTRA_GAP = 4
PARTS = {"full_range": "random_regression", "unit_disk": "unit_disk"}    # part -> seed name

pytestmark = [pytest.mark.rtl, pytest.mark.cross_sim,
              pytest.mark.parametrize("cfg", CONFIGS, ids=str)]


def per_mode(cfg: Config) -> int:
    return 10_000 if cfg in FULL_LENGTH else 1_000


def _vectors(part: str, rng: np.random.Generator, n: int) -> tuple[np.ndarray, np.ndarray]:
    """``n`` vectors: uniform codes, or uniform over the unit disk by rejection."""
    if part == "full_range":
        x, y = rng.integers(MIN, MAX + 1, (2, n))
        return x, y
    kept = np.empty((0, 2), dtype=np.int64)
    while len(kept) < n:
        draw = rng.integers(-ONE, ONE + 1, (2 * n, 2))
        kept = np.concatenate([kept, draw[(draw * draw).sum(axis=1) <= ONE * ONE]])
    return kept[:n, 0], kept[:n, 1]


def stream_part(part: str, n_per_mode: int, max_gap: int) -> dict[str, np.ndarray]:
    """Requests of one part: arrays mode, theta, x, y, gap."""
    rng = np.random.default_rng(SEEDS[PARTS[part]])
    n = 2 * n_per_mode
    mode = rng.permutation(np.repeat([0, 1], n_per_mode))
    theta = rng.integers(0, 1 << 16, n)
    x, y = _vectors(part, rng, n)
    gap = np.zeros(n, dtype=np.int64)
    gap[n // 2:] = rng.integers(0, max_gap + 1, n - n // 2)
    return {"mode": mode, "theta": theta, "x": x, "y": y, "gap": gap}


def stream_parts(cfg: Config) -> dict[str, dict[str, np.ndarray]]:
    # A gap counts from the previous acceptance, so the folded engine hides
    # gaps shorter than its II; up to II + 4 leaves idle cycles on every engine.
    return {part: stream_part(part, per_mode(cfg), cfg.ii + EXTRA_GAP) for part in PARTS}


def run_parts(cfg: Config, sim: str, parts: dict[str, dict[str, np.ndarray]],
              gls_netlist: Path | None = None, extra_defines: dict | None = None,
              compile_args=None, run_args=None) -> rtlsim.Stream:
    """One simulator stream of every part, in order (``compile_args``,
    ``run_args``: extra simulator arguments, see sim/rtlsim.py)."""
    fields = {key: np.concatenate([p[key] for p in parts.values()])
              for key in next(iter(parts.values()))}
    return rtlsim.run_stream(cfg, **fields, sim=sim, gls_netlist=gls_netlist,
                             extra_defines=extra_defines, compile_args=compile_args,
                             run_args=run_args)


def run_random(cfg: Config, sim: str, extra_defines: dict | None = None) -> rtlsim.Stream:
    return run_parts(cfg, sim, stream_parts(cfg), extra_defines=extra_defines)


SIM_JOBS = {"random_stream": run_random}


def split_stream(parts: dict[str, dict[str, np.ndarray]],
                 stream: rtlsim.Stream) -> dict[str, rtlsim.Stream]:
    """The results of each part, cut from the one stream that ran them all."""
    out, start = {}, 0
    for part, requests in parts.items():
        stop = start + len(requests["mode"])
        out[part] = rtlsim.Stream(*(column[start:stop] for column in stream))
        start = stop
    assert start == len(stream.u)
    return out


@pytest.fixture
def random_stream(sim_jobs, cfg, sim):
    return sim_jobs.get("random_stream", cfg, sim)


@pytest.fixture
def random_parts(random_stream, cfg, sim, evidence):
    """part -> (requests, stream slice, scoreboard report); every part recorded."""
    requests = stream_parts(cfg)
    parts = {}
    for part, results in split_stream(requests, random_stream).items():
        req = requests[part]
        report = scoreboard.check_stream(cfg, req["mode"], req["theta"], req["x"], req["y"],
                                         results)
        evidence.add(f"random_{part}", cfg, sim, report, seeds={PARTS[part]: SEEDS[PARTS[part]]},
                     full_rate_intervals=report.intervals[req["gap"][1:] == 0])
        parts[part] = (req, results, report)
    return parts


def check_part(cfg: Config, sim: str, part: str, req: dict, report: scoreboard.Report,
               measure: Callable) -> None:
    counts = np.bincount(req["mode"], minlength=2).tolist()
    measure("random_per_mode", cfg, sim, part=part, forward=counts[0], inverse=counts[1],
            mismatches=len(report.mismatches))
    report.assert_ok()
    assert counts == [per_mode(cfg)] * 2
    assert set(report.latencies.tolist()) == {cfg.latency}
    full_rate = report.intervals[req["gap"][1:] == 0]
    assert set(full_rate.tolist()) == {cfg.ii}
    assert report.intervals.max() > cfg.ii            # the gaps reached the core


def test_full_range_stream_matches_integer_oracle(random_parts, cfg, sim, measure):
    req, results, report = random_parts["full_range"]
    check_part(cfg, sim, "full_range", req, report, measure)
    clipped = np.logical_or(*park_int_vec(cfg, req["mode"], req["theta"], req["x"], req["y"])[2:])
    assert clipped.any() and not clipped.all()


def test_unit_disk_stream_matches_integer_oracle_and_never_clips(random_parts, cfg, sim, measure):
    req, results, report = random_parts["unit_disk"]
    check_part(cfg, sim, "unit_disk", req, report, measure)
    assert np.all(req["x"] ** 2 + req["y"] ** 2 <= ONE * ONE)
    sat_u, sat_v = park_int_vec(cfg, req["mode"], req["theta"], req["x"], req["y"])[2:]
    assert not (sat_u.any() or sat_v.any())
    for output in (results.u, results.v):
        assert output.min() > MIN and output.max() < MAX
