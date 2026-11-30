"""Rotator cores on the RTL: their two rounding points and their hierarchy
(docs/DESIGN.md section 9.2, ARCH 3 and 4).

    source env.sh && python -m pytest tests/test_rotator.py

A rotator core rounds twice, both times with rha (ties away from zero): the
gain product x * X0[N] to Q3.22 in pre, and x_N, y_N to Q2.14 in post.  How
a tie is broken shows at the pins only when the tie is there and, for the
gain product, only when its one LSB of Q3.22 survives the RF - F bits that
post drops; random traffic rarely provides either.  Every rotator
configuration in ``params/manifest.json`` therefore runs one directed batch,
chosen with the integer model's stage functions (``parkfx.rotator``) from
seeded random requests:

* ``output_ties``: x_N or y_N lies exactly halfway between two output codes;
  four requests each for a negative and a positive tie on each component.
* ``gain_ties``: x or y is a code at which x * X0[N] is an exact tie, and
  rounding that tie the other way (towards zero) would change u or v; four
  requests each for a negative and a positive tie on each component.

The scoreboard checks every result bit for bit against the integer oracle.
The two default-precision rotators (rfold14, rpipe14) also dump a waveform,
which must show the rotator at its section 9.2 instance path and the
datapath instance ``u_dp`` idle.  Both rotator modules must mark their reset
for Design Compiler (section 9.2).
"""
from __future__ import annotations

import functools
import json
import tempfile
from pathlib import Path

import numpy as np
import pytest

import rtlsim
import scoreboard
from parkfx import Config, load_manifest
from parkfx.constants import cordic_x0
from parkfx.fixed import PHASE_CODES
from parkfx.rotator import GAIN_SHIFT, POST_SHIFT, rot_post_vec, rot_pre_vec, rot_step_vec

ROOT = Path(__file__).resolve().parents[1]
SEEDS = json.loads((ROOT / "params" / "manifest.json").read_text())["seeds"]
CONFIGS = [entry.config for entry in load_manifest() if not entry.config.has_datapath]
WAVEFORM_CONFIGS = [Config("rfold", n_iter=14), Config("rpipe", n_iter=14)]

PER_KIND = 4            # requests per (component, tie sign)
CANDIDATES = 1 << 17    # seeded random requests searched per configuration
# Seed of the search: the manifest's random_regression seed plus a label,
# plus N_ITER.
STREAM_LABEL = 10


# ---------------------------------------------------------------------------
# Stimulus
# ---------------------------------------------------------------------------

def _rotate(mode, theta, x, y, n_iter: int, start_offset=(0, 0)):
    """The integer model, stage by stage, with ``start_offset`` (in LSB of the
    gain products, before the quadrant turn) added to the start vector.
    Returns the final x_N, y_N and the outputs (u, v, sat_u, sat_v)."""
    xs, ys, z = rot_pre_vec(mode, theta, x, y, n_iter)
    # The quadrant turns the scaled pair (xs, ys) by q * 90 degrees, so an
    # offset of the pair is turned the same way: R(90) (a, b) = (-b, a).
    phi = np.where(mode == 1, theta, -theta & (PHASE_CODES - 1))
    q = phi >> 14
    dx, dy = (np.broadcast_to(d, np.shape(q)) for d in start_offset)
    xs = xs + np.choose(q, [dx, -dy, -dx, dy])
    ys = ys + np.choose(q, [dy, dx, -dy, -dx])
    for i in range(n_iter):
        xs, ys, z = rot_step_vec(xs, ys, z, i)
    return xs, ys, rot_post_vec(xs, ys)


def _pick(kinds: dict[tuple[int, int], np.ndarray], table: np.ndarray) -> list[tuple]:
    """The first PER_KIND requests of every (component, sign) kind, as T commands."""
    rows = []
    for key, chosen in kinds.items():
        index = np.flatnonzero(chosen)[:PER_KIND]
        assert len(index) == PER_KIND, f"too few requests of kind {key}"
        rows += [("T", *map(int, table[i]), 0) for i in index]
    return rows


def output_tie_requests(cfg: Config) -> list[tuple]:
    rng = np.random.default_rng([SEEDS["random_regression"], STREAM_LABEL, cfg.n_iter])
    mode = rng.integers(0, 2, CANDIDATES)
    theta = rng.integers(0, PHASE_CODES, CANDIDATES)
    x, y = rng.integers(-(1 << 15), 1 << 15, (2, CANDIDATES))
    x_n, y_n, (_, _, sat_u, sat_v) = _rotate(mode, theta, x, y, cfg.n_iter)
    half = 1 << (POST_SHIFT - 1)
    kinds = {}
    for component, (word, clipped) in enumerate(((x_n, sat_u), (y_n, sat_v))):
        tie = (word % (1 << POST_SHIFT) == half) & ~clipped
        kinds[(component, -1)] = tie & (word < 0)
        kinds[(component, +1)] = tie & (word > 0)
    return _pick(kinds, np.stack([mode, theta, x, y], axis=1))


def gain_tie_codes(n_iter: int) -> np.ndarray:
    """Input codes c with c * X0[N] exactly halfway between two Q3.22 values."""
    codes = np.arange(-(1 << 15), 1 << 15)
    return codes[(codes * cordic_x0(n_iter)) % (1 << GAIN_SHIFT) == 1 << (GAIN_SHIFT - 1)]


def gain_tie_requests(cfg: Config) -> list[tuple]:
    rng = np.random.default_rng([SEEDS["random_regression"], STREAM_LABEL, cfg.n_iter])
    mode = rng.integers(0, 2, CANDIDATES)
    theta = rng.integers(0, PHASE_CODES, CANDIDATES)
    tied = rng.choice(gain_tie_codes(cfg.n_iter), CANDIDATES)
    other = rng.integers(-(1 << 15), 1 << 15, CANDIDATES)
    on_y = rng.integers(0, 2, CANDIDATES).astype(bool)
    x, y = np.where(on_y, other, tied), np.where(on_y, tied, other)
    _, _, (u, v, _, _) = _rotate(mode, theta, x, y, cfg.n_iter)
    # rha breaks the tie away from zero; the other choice is one LSB nearer zero.
    toward_zero = -np.sign(tied)
    offset = (np.where(on_y, 0, toward_zero), np.where(on_y, toward_zero, 0))
    _, _, (u_alt, v_alt, _, _) = _rotate(mode, theta, x, y, cfg.n_iter, offset)
    visible = (u != u_alt) | (v != v_alt)
    kinds = {(int(component), sign): visible & (on_y == component) & (np.sign(tied) == sign)
             for component in (0, 1) for sign in (-1, +1)}
    return _pick(kinds, np.stack([mode, theta, x, y], axis=1))


@functools.lru_cache(maxsize=None)
def tie_segments(cfg: Config) -> dict[str, list[tuple]]:
    return {"output_ties": output_tie_requests(cfg), "gain_ties": gain_tie_requests(cfg)}


def run_ties(cfg: Config, sim: str, extra_defines: dict | None = None) -> list[rtlsim.Event]:
    commands = [("R", 2)]
    for requests in tie_segments(cfg).values():
        commands += [*requests, ("D",)]
    return rtlsim.run_batch(cfg, commands, sim=sim, extra_defines=extra_defines)


def run_with_vcd(cfg: Config, sim: str) -> tuple[list[rtlsim.Event], str]:
    """Two transactions with a VCD dump; returns the events and the VCD text."""
    with tempfile.TemporaryDirectory() as tmp:
        vcd = Path(tmp) / "wave.vcd"
        events = rtlsim.run_batch(cfg, ["R 2", "T 0 0 16384 0 0", "T 1 4096 -100 200 0", "D"],
                                  sim=sim, vcd=vcd)
        return events, vcd.read_text()


SIM_JOBS = {"tie_events": run_ties, "vcd_run": run_with_vcd}


@pytest.fixture
def tie_events(sim_jobs, cfg, sim):
    return sim_jobs.get("tie_events", cfg, sim)


@pytest.fixture
def vcd_run(sim_jobs, cfg, sim):
    return sim_jobs.get("vcd_run", cfg, sim)


# ---------------------------------------------------------------------------
# The stimulus (no simulator)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("module", ["park_rot_folded", "park_rot_pipe"])
def test_rotator_marks_its_reset_for_design_compiler(module):
    """Without the directive Design Compiler built the reset of rfold14's
    cycle counter as a multiplexer selected by the counter bit itself, which a
    gate-level simulation cannot bring out of X."""
    text = (ROOT / "rtl" / f"{module}.sv").read_text()
    assert '\n    // synopsys sync_set_reset "rst"\n' in text


@pytest.mark.parametrize("n_iter", sorted({cfg.n_iter for cfg in CONFIGS}))
def test_gain_tie_codes_are_exact_ties_of_both_signs(n_iter):
    codes = gain_tie_codes(n_iter)
    assert (codes < 0).any() and (codes > 0).any()
    products = codes.astype(object) * cordic_x0(n_iter)
    assert all(p % (1 << GAIN_SHIFT) == 1 << (GAIN_SHIFT - 1) for p in products)


# ---------------------------------------------------------------------------
# RTL
# ---------------------------------------------------------------------------

@pytest.mark.rtl
@pytest.mark.parametrize("cfg", CONFIGS, ids=str)
def test_rounding_ties_match_the_oracle(tie_events, cfg, sim, evidence):
    report = scoreboard.check_events(cfg, tie_events)
    evidence.add("rotator_ties", cfg, sim, report,
                 seeds={"random_regression": SEEDS["random_regression"]})
    report.assert_ok()
    assert report.accepted == sum(map(len, tie_segments(cfg).values())) == 8 * PER_KIND
    assert set(report.latencies.tolist()) == {cfg.latency}


def vcd_scopes(vcd: str) -> dict[str, dict[str, str]]:
    """Scope path -> {variable name: VCD identifier}.  VCS writes a generate
    block and the instance inside it as one scope "g_x.u_y", Xcelium as two;
    both give the path "...g_x.u_y"."""
    scopes, stack = {}, []
    for line in vcd.split("$enddefinitions")[0].splitlines():
        fields = line.split()
        if fields[:1] == ["$scope"]:
            stack.append(fields[2])
            scopes[".".join(stack)] = {}
        elif fields[:1] == ["$upscope"]:
            stack.pop()
        elif fields[:1] == ["$var"]:
            scopes[".".join(stack)][fields[4]] = fields[3]
    return scopes


@pytest.mark.rtl
@pytest.mark.parametrize("sim", rtlsim.SIMULATORS)
@pytest.mark.parametrize("cfg", WAVEFORM_CONFIGS, ids=str)
def test_waveform_shows_the_rotator_and_an_idle_datapath(vcd_run, cfg, sim):
    events, vcd = vcd_run
    scoreboard.check_events(cfg, events).assert_ok()
    scopes = vcd_scopes(vcd)
    block = {"rfold": "g_rfold", "rpipe": "g_rpipe"}[cfg.arch]
    assert {"out_valid", "u", "v", "in_ready"} <= set(scopes[f"tb_park_core.dut.{block}.u_rot"])
    assert not any(".g_lut" in s or ".g_fold" in s or ".g_pipe" in s for s in scopes)
    datapath = scopes["tb_park_core.dut.u_dp"]
    changes = vcd.split("$enddefinitions")[1].split()
    for signal in ("in_valid", "valid_d1", "out_valid"):
        assert "1" + datapath[signal] not in changes, f"u_dp.{signal} rose"
