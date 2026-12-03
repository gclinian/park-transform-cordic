"""Arithmetic regression on the RTL: directed angles and vectors, the sign
convention at +90 degrees, and saturation (SPEC.md section 3, "Arithmetic and
protocol"; docs/DESIGN.md sections 2 and 3).

    source env.sh && python -m pytest tests/test_arith.py

Every configuration in ``params/manifest.json`` runs one directed batch on
the simulator, split by drains into four segments and a quiet tail:

* ``grid``: both modes at 0, 90, 180 and 270 degrees and one phase code either
  side (65535, 0 and 1 run back to back across the wrap), for the zero
  vector, the four signed unit axes, the extreme codes +32767, -32767 and
  -32768 on each component and on both, and mixed-sign vectors.
* ``saturation``: vectors of norm > 1, including the most-negative code.
* ``disk_edge``: vectors on the unit circle at the grid phases, the odd
  multiples of 45 degrees and the phase where the engine's coefficient
  vector is longest (for a rotator core, docs/DESIGN.md section 9.2, where
  it lengthens a unit vector most).
* ``rounding_ties``: vectors whose u or v is an exact output rounding tie,
  of either sign, in both modes: for the engine's own coefficients, the u or
  v sum of the datapath; for a rotator core, its final x_N or y_N.
* a quiet tail of latency + 4 idle edges in which no output may appear.

The scoreboard checks every output bit for bit against the integer oracle,
and the tests below add the sign, saturation, tie and no-clipping checks.
Model-only checks run on every architecture and precision park_core accepts
(UNROLL changes no value, see tests/test_models.py), so that a configuration
added to the manifest later meets no false failure.  Under ``--sim=xrun`` the
cross-simulator subset of ``conftest.py`` runs (marker ``cross_sim``).  The
rotator's other rounding point, the gain product, is driven by
tests/test_rotator.py.
"""
from __future__ import annotations

import itertools
import json
import math
from functools import lru_cache
from pathlib import Path

import numpy as np
import pytest

import rtlsim
import scoreboard
from parkfx import (Config, load_manifest, park_float, park_int, park_int_vec,
                    supported_configs, trig_int_vec)
from parkfx.constants import cordic_gain, cordic_x0
from parkfx.datapath import OUT_SHIFT, park_sums_vec
from parkfx.fixed import CF, F, PHASE_CODES, RF
from parkfx.rotator import POST_SHIFT, rot_final_vec

ROOT = Path(__file__).resolve().parents[1]
SEEDS = json.loads((ROOT / "params" / "manifest.json").read_text())["seeds"]
CONFIGS = [entry.config for entry in load_manifest()]
# Every architecture and precision park_core accepts, at UNROLL = 1: no value
# depends on UNROLL (tests/test_models.py holds every UNROLL to the contract).
SUPPORTED = [cfg for cfg in supported_configs() if cfg.unroll == 1]
QUIET_TAIL = 4                    # idle edges beyond the latency after the last result

ONE = 1 << F                      # data code of +1.0
MAX, MIN = (1 << 15) - 1, -(1 << 15)
QUARTER = PHASE_CODES // 4        # phase code of +90 degrees
EIGHTH = PHASE_CODES // 8         # phase code of +45 degrees

on_every_config = pytest.mark.parametrize("cfg", CONFIGS, ids=str)
on_every_supported_config = pytest.mark.parametrize("cfg", SUPPORTED, ids=str)

# ---------------------------------------------------------------------------
# Stimulus
# ---------------------------------------------------------------------------

# Each axis and one code either side, in an order that crosses 65535 -> 0.
AXIS_PHASES = [(axis * QUARTER + delta) % PHASE_CODES for axis in range(4) for delta in (-1, 0, 1)]

UNIT_AXES = [(ONE, 0), (0, ONE), (-ONE, 0), (0, -ONE)]
EXTREMES = (MAX, -MAX, MIN)
EXTREME_VECTORS = ([(e, 0) for e in EXTREMES] + [(0, e) for e in EXTREMES]
                   + list(itertools.product(EXTREMES, repeat=2)))
MIXED_SIGNS = [(ONE // 2, -ONE // 3), (-ONE // 2, ONE // 3), (11585, -11585), (-3, 7)]
GRID_VECTORS = [(0, 0), *UNIT_AXES, *EXTREME_VECTORS, *MIXED_SIGNS]


def grid_requests() -> list[tuple[int, int, int, int]]:
    """(mode, theta, x, y) for every grid phase and vector; modes alternate."""
    return [(mode, theta, x, y) for theta, (x, y), mode
            in itertools.product(AXIS_PHASES, GRID_VECTORS, (0, 1))]


# Saturation.  An exact output beyond CLEAR_CLIP p.u. clips on every engine and
# one within CLEAR_FIT never does: the margins (0.25 p.u.) are several times
# the worst engine error at this input scale (fold6: about 0.09 p.u. at
# |output| = 2.83).  Outputs between the two are left to the integer oracle.
CLEAR_CLIP, CLEAR_FIT = 2.25, 1.75
DIAGONAL_PHASES = [EIGHTH * k for k in (1, 3, 5, 7)]       # 45, 135, 225, 315 degrees


def saturation_requests() -> list[tuple[int, int, int, int]]:
    """Directed vectors of norm > 1, both modes.

    * |x| = |y| = 2 at the diagonals: one output is +-2*sqrt(2), which clips,
      and the other is about 0.  Every sign pattern occurs, so each component
      clips on its own, towards either rail.
    * (2, 2) and (-2, 1.5) at 30 and 300 degrees: one output clips, the other
      is well inside the range.
    * the most-negative code -32768 on one or both components at the axes and
      one code beside +90 degrees: exact outputs of +-2.0.  +2.0 is code
      32768, one past the largest code, so it clips to 32767; -2.0 = -32768
      fits.  At 180 degrees in inverse mode both components are +2.0.
    """
    diagonal = [(mode, theta, x, y) for mode in (0, 1) for theta in DIAGONAL_PHASES
                for x in (MAX, MIN) for y in (MAX, MIN)]
    oblique = [(mode, theta, x, y) for mode in (0, 1) for theta in (0x1555, 0xD555)
               for x, y in ((MAX, MAX), (MIN, 3 * ONE // 2))]
    most_negative = [(mode, theta, x, y) for mode in (0, 1)
                     for theta in (0, QUARTER - 1, QUARTER, QUARTER + 1, 2 * QUARTER, 3 * QUARTER)
                     for x, y in ((MIN, 0), (0, MIN), (MIN, MIN))]
    return diagonal + oblique + most_negative


def unit_circle_vectors(directions: int = 16) -> list[tuple[int, int]]:
    """Codes on the unit circle, pulled inside it (x^2 + y^2 <= 2^28) where rounding overshoots."""
    vectors = []
    for k in range(directions):
        angle = 2 * math.pi * k / directions
        x, y = round(ONE * math.cos(angle)), round(ONE * math.sin(angle))
        while x * x + y * y > ONE * ONE:
            if abs(x) >= abs(y):
                x -= int(math.copysign(1, x))
            else:
                y -= int(math.copysign(1, y))
        vectors.append((x, y))
    return vectors


def longest_coefficient_phase(cfg: Config) -> int:
    """The phase code whose (cos, sin) pair has the largest norm for this engine.

    A rotator core has no coefficients; for it, the phase at which forward
    mode turns the unit vector (1, 0) into the longest output.
    """
    if not cfg.has_datapath:
        u, v = park_int_vec(cfg, 0, np.arange(PHASE_CODES), ONE, 0)[:2]
        return int(np.argmax(u * u + v * v))
    c, s = trig_int_vec(cfg, np.arange(PHASE_CODES))
    return int(np.argmax(c * c + s * s))


def disk_edge_requests(cfg: Config) -> list[tuple[int, int, int, int]]:
    phases = [*AXIS_PHASES, *DIAGONAL_PHASES, longest_coefficient_phase(cfg)]
    return [(mode, theta, x, y) for theta in phases for x, y in unit_circle_vectors()
            for mode in (0, 1)]


# Rounding ties.  With one component zero a sum is a single product, and
# operand * coefficient is an exact output tie when it is an odd multiple of
# 2^(OUT_SHIFT-1): +-2^j works for a coefficient with 15 - j trailing zero
# bits, -2^15 for an odd one.  A window around 45 degrees in each quadrant,
# away from the exact axes, has such coefficients on every engine.
TIE_OPERANDS = np.array([MIN] + [sign * (1 << j) for j in range(15) for sign in (1, -1)])
TIE_WINDOW = 1024


@lru_cache(maxsize=None)
def tie_requests(cfg: Config) -> tuple[tuple[int, int, int, int], ...]:
    """In each quadrant and mode, the first request (by phase, then operand)
    that puts the u or the v sum on a tie of each sign, through x or y; for a
    rotator core, see :func:`rotator_tie_requests`."""
    if cfg.family == "rotator":
        return rotator_tie_requests(cfg.n_iter)
    half, mask = 1 << (OUT_SHIFT - 1), (1 << OUT_SHIFT) - 1
    requests = set()
    for quadrant in range(4):
        phases = (2 * quadrant + 1) * EIGHTH - TIE_WINDOW // 2 + np.arange(TIE_WINDOW)
        c, s = trig_int_vec(cfg, phases)
        for mode, on_x in itertools.product((0, 1), (True, False)):
            x, y = (TIE_OPERANDS, 0) if on_x else (0, TIE_OPERANDS)
            for total in park_sums_vec(mode, x, y, c[:, None], s[:, None]):
                tie = (total & mask) == half
                for sign in (1, -1):
                    hits = np.argwhere(tie & (np.sign(total) == sign))
                    if len(hits):
                        phase, operand = int(phases[hits[0][0]]), int(TIE_OPERANDS[hits[0][1]])
                        requests.add((mode, phase, operand, 0) if on_x else (mode, phase, 0, operand))
    return tuple(sorted(requests))


# A rotator core rounds its final x_N, y_N (Q3.22) to the output; a tie there
# depends on the whole recurrence, so the candidates are seeded random
# requests in each quadrant and mode (about 1 in 2^8 of them ties a given word).
ROTATOR_TIE_CANDIDATES = 1 << 12
TIE_STREAM_LABEL = 11       # added to the random_regression seed, with N_ITER


@lru_cache(maxsize=None)
def rotator_tie_requests(n_iter: int) -> tuple[tuple[int, int, int, int], ...]:
    """In each quadrant of theta and mode, the first seeded random request
    that puts x_N or y_N exactly half an output LSB between two codes, of
    each sign, with that output not clipped (so the tie shows at the pins)."""
    rng = np.random.default_rng([SEEDS["random_regression"], TIE_STREAM_LABEL, n_iter])
    half, mask = 1 << (POST_SHIFT - 1), (1 << POST_SHIFT) - 1
    requests = set()
    for quadrant, mode in itertools.product(range(4), (0, 1)):
        theta = quadrant * QUARTER + rng.integers(0, QUARTER, ROTATOR_TIE_CANDIDATES)
        x, y = rng.integers(MIN, MAX + 1, (2, ROTATOR_TIE_CANDIDATES))
        clipped = park_int_vec(Config("rfold", n_iter=n_iter), mode, theta, x, y)[2:]
        for word, clip in zip(rot_final_vec(mode, theta, x, y, n_iter), clipped):
            tie = ((word & mask) == half) & ~clip
            for sign in (1, -1):
                hits = np.flatnonzero(tie & (np.sign(word) == sign))
                if len(hits):
                    i = hits[0]
                    requests.add((mode, int(theta[i]), int(x[i]), int(y[i])))
    return tuple(sorted(requests))


TIE_CLASSES = ("ties_u_pos", "ties_u_neg", "ties_v_pos", "ties_v_neg")


def tie_counts_by_mode(cfg: Config, requests) -> list[dict[str, int]]:
    return [scoreboard.coverage(cfg, [r for r in requests if r[0] == mode]) for mode in (0, 1)]


def directed_segments(cfg: Config) -> dict[str, list[tuple[int, int, int, int]]]:
    return {"grid": grid_requests(), "saturation": saturation_requests(),
            "disk_edge": disk_edge_requests(cfg), "rounding_ties": list(tie_requests(cfg))}


def run_directed(cfg: Config, sim: str, gls_netlist: Path | None = None,
                 extra_defines: dict | None = None, compile_args=None,
                 run_args=None) -> list[rtlsim.Event]:
    commands = [("R", 2)]
    for requests in directed_segments(cfg).values():
        commands += [("T", *request, 0) for request in requests] + [("D",)]
    commands += [("I", cfg.latency + QUIET_TAIL), ("D",)]
    return rtlsim.run_batch(cfg, commands, sim=sim, gls_netlist=gls_netlist,
                            extra_defines=extra_defines, compile_args=compile_args,
                            run_args=run_args)


SIM_JOBS = {"directed_events": run_directed}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def directed_events(sim_jobs, cfg, sim):
    return sim_jobs.get("directed_events", cfg, sim)


@pytest.fixture
def directed_report(directed_events, cfg, sim, evidence):
    report = scoreboard.check_events(cfg, directed_events)
    evidence.add("directed", cfg, sim, report, seeds={})
    return report


@pytest.fixture
def results(directed_events, directed_report, cfg):
    """Segment name -> list of ((mode, theta, x, y), (u, v)) in request order.

    Depends on ``directed_report`` so the run is always scoreboard-checked
    and recorded, whichever test asks first.
    """
    drains = [i for i, e in enumerate(directed_events) if isinstance(e, rtlsim.Drained)]
    *segment_ends, tail_end = drains
    assert directed_events[segment_ends[-1] + 1:tail_end] == [], "output in the quiet tail"
    bounds = zip([0, *segment_ends[:-1]], segment_ends)
    segments = {}
    for name, (start, stop) in zip(directed_segments(cfg), bounds, strict=True):
        events = directed_events[start:stop]
        accepts = [e for e in events if isinstance(e, rtlsim.Accept)]
        outputs = [e for e in events if isinstance(e, rtlsim.Output)]
        assert len(accepts) == len(outputs)
        segments[name] = [((a.mode, a.theta, a.x, a.y), (o.u, o.v))
                          for a, o in zip(accepts, outputs)]
    return segments


# ---------------------------------------------------------------------------
# Bit-exact match
# ---------------------------------------------------------------------------

@pytest.mark.rtl
@pytest.mark.cross_sim
@on_every_config
def test_directed_run_matches_integer_oracle(directed_report, results, cfg, sim, measure):
    measure("directed_angles", cfg, sim, phases=len(AXIS_PHASES), vectors=len(GRID_VECTORS),
            requests=len(results["grid"]), mismatches=len(directed_report.mismatches))
    directed_report.assert_ok()
    expected = sum(map(len, directed_segments(cfg).values()))
    assert directed_report.accepted == directed_report.delivered == expected
    assert set(directed_report.latencies.tolist()) == {cfg.latency}


def test_grid_covers_the_wrap_and_every_vector_class():
    requests = grid_requests()
    phases = [theta for _, theta, _, _ in requests]
    wrap = [(a, b) for a, b in zip(phases, phases[1:]) if (a, b) == (PHASE_CODES - 1, 0)]
    assert wrap, "no request at 0 directly follows one at 65535"
    assert set(phases) == set(AXIS_PHASES) and len(AXIS_PHASES) == 12
    vectors = {(x, y) for _, _, x, y in requests}
    assert {(0, 0), *UNIT_AXES, (MIN, MIN), (MAX, MIN), (-MAX, MAX), (-MAX, 0), (0, MIN)} <= vectors
    assert any(x * y < 0 for x, y in vectors)
    assert {mode for mode, *_ in requests} == {0, 1}


# ---------------------------------------------------------------------------
# Signs at +90 degrees and at the axes
# ---------------------------------------------------------------------------

def axis_tolerance(cfg: Config) -> int:
    """Largest allowed error, in output codes, of a unit input at an axis phase.

    LUT: 0.  Axis phases read SIN_ROM[0] = 0 and SIN_ROM[2^M] = 2^16 exactly
    (DESIGN.md 3.4), so the products, and with them the outputs, are exact.

    CORDIC with N micro-rotations: the residual angle after the last step is
    bounded by the last micro-rotation angle, |z_N| <= atan(2^-(N-1)) (shown
    by enumerating all 2^14 start residues in
    test_models.test_rotator_residual_phase_converges; z follows the same
    recurrence in both families), plus half a unit of 2*pi/2^24 for each
    of the N rounded ATAN constants.  A unit vector rotated by an angle off
    by eps moves by at most eps p.u., i.e. 2^14 * eps codes.  One more code
    covers everything else, which stays below 0.8 code: the X0 rounding and
    the truncating shifts (under (N+1)*1.65/256 code), the Q2.22 -> Q2.16
    coefficient rounding (1/8 code) and the output rounding (1/2 code).

    Rotator with N micro-rotations (docs/DESIGN.md section 9.2): the same
    steps turn the input vector itself, so the residual-angle term is the
    same, and the rest stays below 0.7 code: the X0 rounding, the rounded
    gain product and the truncating shifts on the Q3.22 word (under
    (1.5 N + 1)/256 code, as in test_models.rotator_error_bound) and the
    output rounding (1/2 code).
    """
    if cfg.family == "lut":
        return 0
    n = cfg.n_iter
    residual = math.atan(2.0 ** -(n - 1)) + n * math.pi / (1 << 24)
    return math.floor(ONE * residual) + 1


def axis_rotation(mode: int, theta: int, x: int, y: int) -> tuple[int, int]:
    """Exact output codes at an axis phase, where the rotation only permutes
    and negates the components (rounding removes float64's cos(pi/2) ~ 6e-17)."""
    return tuple(round(ONE * value) for value in park_float(mode, theta, x, y))


# A sign check needs a tolerance far below the 2^14 error a wrong sign causes.
# CORDIC engines shorter than this cannot place an axis within 1/16 p.u.; their
# signs are still checked bit for bit against the integer oracle.
SIGN_CHECK_MARGIN = ONE // 16
SIGN_CHECK_MIN_N = 5


def test_axis_tolerance_resolves_signs_from_five_iterations():
    """docs/DESIGN.md section 7: the +90 degree sign check has a margin on every
    LUT and on every CORDIC with N_ITER >= 5, and on no shorter one."""
    for cfg in SUPPORTED:
        resolves = axis_tolerance(cfg) < SIGN_CHECK_MARGIN
        assert resolves == (cfg.family == "lut" or cfg.n_iter >= SIGN_CHECK_MIN_N), cfg


@on_every_supported_config
def test_axis_tolerance_bounds_the_integer_model(cfg):
    """The stated tolerance holds for the integer oracle at every axis phase."""
    tolerance = axis_tolerance(cfg)
    for theta, mode, (x, y) in itertools.product(range(0, PHASE_CODES, QUARTER), (0, 1),
                                                 UNIT_AXES):
        u, v = park_int(cfg, mode, theta, x, y)[:2]
        exact_u, exact_v = axis_rotation(mode, theta, x, y)
        assert max(abs(u - exact_u), abs(v - exact_v)) <= tolerance


@pytest.mark.rtl
@pytest.mark.cross_sim
@on_every_config
def test_signs_at_plus_90_degrees(results, cfg, sim, measure):
    """Forward maps (1, 0) to (0, -1) and inverse maps it to (0, +1)."""
    got = dict(results["grid"])
    forward, inverse = got[(0, QUARTER, ONE, 0)], got[(1, QUARTER, ONE, 0)]
    tolerance = axis_tolerance(cfg)
    measure("signs_at_plus_90", cfg, sim, forward_uv=forward, inverse_uv=inverse,
            one=ONE, tolerance_codes=tolerance)
    assert abs(forward[0]) <= tolerance and abs(forward[1] - (-ONE)) <= tolerance, forward
    assert abs(inverse[0]) <= tolerance and abs(inverse[1] - ONE) <= tolerance, inverse
    if cfg.family == "lut":
        assert (forward, inverse) == ((0, -ONE), (0, ONE))


@pytest.mark.rtl
@pytest.mark.cross_sim
@on_every_config
def test_unit_axes_at_every_axis_phase(results, cfg, sim):
    """All four quadrant reconstructions in both modes: every unit input at an
    exact axis phase lands within the axis tolerance of the exact rotation."""
    tolerance = axis_tolerance(cfg)
    checked = 0
    for (mode, theta, x, y), (u, v) in results["grid"]:
        if theta % QUARTER == 0 and (x, y) in UNIT_AXES:
            exact_u, exact_v = axis_rotation(mode, theta, x, y)
            assert abs(u - exact_u) <= tolerance and abs(v - exact_v) <= tolerance, \
                f"mode {mode} theta {theta} ({x}, {y}) -> ({u}, {v})"
            checked += 1
    assert checked == 4 * 2 * len(UNIT_AXES)


# ---------------------------------------------------------------------------
# Saturation
# ---------------------------------------------------------------------------

def rail(value: float) -> int:
    return MAX if value > 0 else MIN


@pytest.mark.rtl
@pytest.mark.cross_sim
@on_every_config
def test_saturation_matches_oracle_including_the_clipped_component(results, cfg, sim, measure):
    clipped_alone = {"u": set(), "v": set()}       # rails reached by one component alone
    both_clipped = unclipped_at_min = 0
    oracle = [park_int(cfg, *request) for request, _ in results["saturation"]]
    measure("saturation", cfg, sim, requests=len(oracle),
            clipped_components=sum(flag_u + flag_v for *_, flag_u, flag_v in oracle),
            mismatches=sum(got != exp[:2] for (_, got), exp in zip(results["saturation"], oracle)))
    for request, got in results["saturation"]:
        mode, theta, x, y = request
        assert math.hypot(x, y) > ONE
        exp_u, exp_v, sat_u, sat_v = park_int(cfg, *request)
        assert got == (exp_u, exp_v), f"{request}: RTL {got}, oracle {(exp_u, exp_v)}"

        exact = park_float(*request)
        for name, value, flag, exact_value in zip("uv", got, (sat_u, sat_v), exact):
            if abs(exact_value) >= CLEAR_CLIP:
                assert flag, f"{request}: {name} = {exact_value:.3f} p.u. must clip"
            elif abs(exact_value) <= CLEAR_FIT:
                assert not flag, f"{request}: {name} = {exact_value:.3f} p.u. must not clip"
            elif cfg.family == "lut" and theta % QUARTER == 0:
                # Exact axes: +2.0 does not fit and clips, -2.0 fits exactly.
                assert flag == (exact_value > 0) and value == rail(exact_value), (request, name)
            if flag:
                assert value == rail(exact_value), f"{request}: clipped {name} = {value}"
        if sat_u != sat_v:
            clipped_alone["u" if sat_u else "v"].add(got[0] if sat_u else got[1])
        both_clipped += sat_u and sat_v
        unclipped_at_min += (exp_u == MIN and not sat_u) + (exp_v == MIN and not sat_v)

    assert clipped_alone == {"u": {MAX, MIN}, "v": {MAX, MIN}}
    if cfg.family == "lut":
        assert both_clipped and unclipped_at_min


@pytest.mark.rtl
@pytest.mark.cross_sim
@on_every_config
def test_most_negative_input_at_plus_90_degrees(results, cfg, sim):
    """Forward (-2, 0) at +90 degrees gives v = -x sin = +2.0 exactly, one code
    past the range.  Exact-axis LUT engines clip it to 32767; a CORDIC clips
    only when its sine at 0x4000 rounds to exactly 1.0, a rotator core only
    when the turned -2.0 rounds to exactly +2.0 (both N >= 10 here)."""
    got = dict(results["saturation"])[(0, QUARTER, MIN, 0)]
    expected = park_int(cfg, 0, QUARTER, MIN, 0)
    assert got == expected[:2]
    if cfg.family == "lut" or cfg.n_iter >= 10:
        assert expected[3] and got[1] == MAX


# ---------------------------------------------------------------------------
# Vectors of norm <= 1 never clip
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("cfg", [cfg for cfg in SUPPORTED if cfg.has_datapath], ids=str)
def test_no_vector_of_norm_at_most_one_can_clip(cfg):
    """Exhaustive bound over all 65,536 phases of the engine.

    For x^2 + y^2 <= 2^28 (norm <= 1), Cauchy-Schwarz gives
    |x c +- y s| <= 2^14 * sqrt(c^2 + s^2), so after dropping CF bits and
    rounding |u|, |v| <= 2^14 * max sqrt(c^2 + s^2) / 2^16 + 1/2.
    """
    c, s = trig_int_vec(cfg, np.arange(PHASE_CODES))
    longest = math.sqrt(int(np.max(c * c + s * s)))
    bound = ONE * longest / (1 << CF) + 0.5
    assert bound < MAX
    assert bound < 1.001 * ONE          # every engine's coefficient vector has norm ~1


@pytest.mark.parametrize("cfg", [cfg for cfg in SUPPORTED if not cfg.has_datapath], ids=str)
def test_no_vector_of_norm_at_most_one_can_clip_a_rotator(cfg):
    """The same bound for a rotator core (docs/DESIGN.md section 9.2), in
    units of 2^-RF.  For x^2 + y^2 <= 2^28 the rounded start vector has
    norm <= X0 + 1/sqrt(2); every micro-rotation multiplies the norm by
    sqrt(1 + 2^-2i) and, from i = 1 on, adds a floor-shift error of norm
    < sqrt(2), which the later steps grow by less than K_N.  So
    |x_N|, |y_N| <= K_N (X0 + 1/sqrt(2) + sqrt(2) (N - 1)), and after
    dropping RF - F bits and rounding |u|, |v| <= that / 2^(RF-F) + 1/2.
    """
    n = cfg.n_iter
    state = cordic_gain(n) * (cordic_x0(n) + math.sqrt(0.5) + math.sqrt(2) * (n - 1))
    bound = state / (1 << (RF - F)) + 0.5
    assert bound < MAX
    assert bound < 1.001 * ONE          # the rotator's gain K_N X0 / 2^RF is ~1


@pytest.mark.rtl
@pytest.mark.cross_sim
@on_every_config
def test_unit_circle_vectors_do_not_clip_on_rtl(results, cfg, sim):
    segment = results["disk_edge"]
    assert len(segment) == len(disk_edge_requests(cfg))
    for request, (u, v) in segment:
        assert request[2] ** 2 + request[3] ** 2 <= ONE * ONE
        assert not any(park_int(cfg, *request)[2:]), request
        assert MIN < u < MAX and MIN < v < MAX, (request, (u, v))


# ---------------------------------------------------------------------------
# Rounding ties
# ---------------------------------------------------------------------------

@on_every_supported_config
def test_tie_requests_hit_every_tie_class_in_both_modes(cfg):
    """Positive and negative ties on u and on v, in each mode, for every
    configuration park_core accepts."""
    for counts in tie_counts_by_mode(cfg, tie_requests(cfg)):
        assert all(counts[name] > 0 for name in TIE_CLASSES), (cfg, counts)


@pytest.mark.rtl
@pytest.mark.cross_sim
@on_every_config
def test_rounding_ties_of_both_signs_match_oracle_on_rtl(results, cfg, sim, measure):
    segment = results["rounding_ties"]
    counts = tie_counts_by_mode(cfg, [request for request, _ in segment])
    mismatches = sum(got != park_int(cfg, *request)[:2] for request, got in segment)
    measure("rounding_ties", cfg, sim, requests=len(segment), mismatches=mismatches,
            **{f"{name}_mode{mode}": counts[mode][name]
               for mode in (0, 1) for name in TIE_CLASSES})
    assert all(c[name] > 0 for c in counts for name in TIE_CLASSES)
    assert mismatches == 0
