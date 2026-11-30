"""Regression tests for the numeric models in model/parkfx (no simulator needed).

    source env.sh && python -m pytest tests/test_models.py -q

The RTL is checked bit for bit against parkfx; the "known answers" section
checks parkfx against the contract itself, re-derived here from the text of
SPEC.md and docs/DESIGN.md 3.3-3.5 without parkfx's code, constants or
quadrant tables, for every configuration park_core accepts.  The CORDIC
word-range test prints the largest magnitudes it saw for each iteration
count; add ``-rP`` to show them.
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

import numpy as np
import pytest

from parkfx import (DEFAULTS, Config, fixed, float_oracle, load_manifest, park_float,
                    park_float_vec, park_int, park_int_vec, supported_configs, trig_int,
                    trig_int_vec)
from parkfx.config import LUT_BITS_RANGE, N_ITER_RANGE
from parkfx.constants import atan_table, cordic_gain, cordic_x0, sin_rom
from parkfx.datapath import park_dp, park_dp_vec
from parkfx.engines import trig_lut
from parkfx.fixed import (A, CF, CW, F, NMAX, PHASE_CODES, W, XF, XW, ZW, decode, quantize,
                          quantize_clip, rha, rha_vec, sat, sat_vec)

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = json.loads((ROOT / "params" / "manifest.json").read_text())
CONSTANTS = json.loads((ROOT / "params" / "constants.json").read_text())

ENTRIES = load_manifest()
ALL_CONFIGS = [e.config for e in ENTRIES]
SUPPORTED = supported_configs()

TARGET = MANIFEST["accuracy_target_pu"]     # 0.01 p.u. peak component error
ONE = 1 << F                                # data code of +1.0
COEF_ONE = 1 << CF                          # coefficient code of +1.0
DATA_MIN, DATA_MAX = -(1 << (W - 1)), (1 << (W - 1)) - 1
QUARTER = PHASE_CODES // 4                  # phase code of +90 degrees
AXES = (0, QUARTER, 2 * QUARTER, 3 * QUARTER)
ALL_PHASES = np.arange(PHASE_CODES)


def peak_error(codes: np.ndarray, reference: np.ndarray) -> float:
    return float(np.max(np.abs(decode(codes) - reference)))


def unit_disk_codes(rng: np.random.Generator, n: int) -> tuple[np.ndarray, np.ndarray]:
    """``n`` integer vectors whose decoded norm is at most 1, uniform over the disk."""
    xy = rng.integers(-ONE, ONE + 1, size=(2 * n, 2))
    xy = xy[(xy ** 2).sum(axis=1) <= ONE * ONE][:n]
    assert len(xy) == n
    return xy[:, 0], xy[:, 1]


def round_exact(value: Fraction) -> int:
    """Independent rational reference: nearest integer, ties away from zero."""
    n = math.floor(abs(value) + Fraction(1, 2))
    return n if value >= 0 else -n


def round_saturate_exact(value: Fraction) -> tuple[int, bool]:
    """Round, clamp to the 16-bit output word, and report whether it clamped."""
    code = round_exact(value)
    clamped = min(max(code, DATA_MIN), DATA_MAX)
    return clamped, clamped != code


# --------------------------------------------------------------------------
# Rounding, saturation, quantisation
# --------------------------------------------------------------------------

def test_rha_rounds_exact_ties_away_from_zero():
    assert (rha(1, 1), rha(-1, 1)) == (1, -1)           # +-0.5
    assert (rha(3, 1), rha(-3, 1)) == (2, -2)           # +-1.5
    assert (rha(5, 1), rha(-5, 1)) == (3, -3)           # +-2.5: not round-half-even
    half = 1 << 15                                      # half an output LSB at shift 16
    assert (rha(half, 16), rha(-half, 16)) == (1, -1)
    assert (rha(half - 1, 16), rha(-(half - 1), 16)) == (0, 0)
    assert (rha(3 * half, 16), rha(-3 * half, 16)) == (2, -2)
    with pytest.raises(ValueError):
        rha(5, 0)


@pytest.mark.parametrize("sh", range(1, 8))
def test_rha_matches_rational_rounding(sh):
    values = range(-700, 701)
    got = [rha(v, sh) for v in values]
    assert got == [round_exact(Fraction(v, 1 << sh)) for v in values]
    assert all(rha(-v, sh) == -rha(v, sh) for v in values)       # odd symmetry
    assert all(abs(rha(v, sh) * (1 << sh) - v) <= 1 << (sh - 1) for v in values)
    assert rha_vec(np.array(values), sh).tolist() == got


def test_sat_clamps_to_signed_range():
    assert [sat(v, 16) for v in (-40000, -32769, -32768, -1, 0, 32767, 32768, 40000)] == \
        [-32768, -32768, -32768, -1, 0, 32767, 32767, 32767]
    assert (sat(131072, CW), sat(-131073, CW), sat(131071, CW)) == (131071, -131072, 131071)
    values = np.arange(-70000, 70001, 7)
    assert sat_vec(values, 16).tolist() == [sat(int(v), 16) for v in values]


def test_quantize_and_decode():
    lsb = 2.0 ** -F
    assert quantize(1.0) == ONE
    assert (quantize(0.5 * lsb), quantize(-0.5 * lsb)) == (1, -1)          # exact ties
    assert (quantize(1.5 * lsb), quantize(-1.5 * lsb)) == (2, -2)
    assert quantize(0.49999999999999994 * lsb) == 0                        # just below a tie
    assert quantize_clip(2.0 - lsb) == (DATA_MAX, False)
    assert quantize_clip(2.0) == (DATA_MAX, True)
    assert quantize_clip(-2.0) == (DATA_MIN, False)                         # -2.0 is representable
    assert quantize_clip(-2.0 - lsb) == (DATA_MIN, True)
    assert quantize(0.75, frac_bits=CF, width=CW) == 49152
    with pytest.raises(ValueError):
        quantize(float("nan"))
    assert (decode(ONE), decode(DATA_MIN), decode(1 << CF, CF)) == (1.0, -2.0, 1.0)
    codes = np.arange(DATA_MIN, DATA_MAX + 1)
    assert all(quantize(float(decode(c))) == c for c in codes)
    assert np.array_equal(decode(codes) * ONE, codes)


# --------------------------------------------------------------------------
# Generated constants
# --------------------------------------------------------------------------

def test_formats_agree_with_manifest_and_constants_json():
    for name, value in MANIFEST["formats"].items():
        assert getattr(fixed, name) == value, name
    for name, value in CONSTANTS["formats"].items():
        assert getattr(fixed, name) == value, name


@pytest.mark.parametrize("lut_bits", range(6, 11))
def test_sin_rom_equals_constants_json(lut_bits):
    rom = sin_rom(lut_bits)
    assert list(rom) == CONSTANTS["sin_rom"][str(lut_bits)]
    assert len(rom) == (1 << lut_bits) + 1
    assert rom[0] == 0 and rom[-1] == COEF_ONE
    assert all(0 <= word < 1 << 17 for word in rom)          # 17-bit unsigned ROM words


def test_rom_copy_a_needs_17_bit_words_from_lut_bits_9():
    """DESIGN.md 3.4: copy A never reads the endpoint SIN_ROM[2^M], but for
    M >= 9 the entries just below it round to 2^16 as well, so its words
    (and its L1 register) keep all 17 bits."""
    at_one = {m: [k for k in range(1 << m) if sin_rom(m)[k] == COEF_ONE] for m in LUT_BITS_RANGE}
    assert at_one == {6: [], 7: [], 8: [], 9: [511], 10: [1022, 1023]}


def test_generated_rtl_package_and_json_are_current():
    """rtl/gen/park_const_pkg.sv and params/constants.json are what
    scripts/gen_constants.py writes now (`make gen-check`), so a hand edit or
    a stale package fails here, not only where a stimulus happens to read it."""
    result = subprocess.run([sys.executable, str(ROOT / "scripts" / "gen_constants.py"), "--check"],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_cordic_tables_equal_constants_json():
    assert list(atan_table(NMAX)) == CONSTANTS["atan"]
    assert atan_table(NMAX)[0] == 1 << (ZW - 3)               # 45 degrees = 1/8 turn
    assert [cordic_x0(n) for n in range(NMAX + 1)] == CONSTANTS["x0"]
    assert [cordic_gain(n) for n in range(NMAX + 1)] == CONSTANTS["gain"]


# --------------------------------------------------------------------------
# Configurations
# --------------------------------------------------------------------------

def test_default_configs_and_cycle_numbers():
    lut, fold, pipe = DEFAULTS
    assert [c.name for c in DEFAULTS] == MANIFEST["defaults"] == ["lut256", "fold14", "pipe14"]
    assert [c.arch_code for c in DEFAULTS] == [0, 1, 2]
    assert [c.latency for c in DEFAULTS] == [4, 18, 18]
    assert [c.ii for c in DEFAULTS] == [1, 15, 1]
    assert lut.defines == {"ARCH": 0, "LUT_BITS": 8, "N_ITER": 14}
    assert fold.defines == {"ARCH": 1, "LUT_BITS": 8, "N_ITER": 14}
    assert Config("fold", n_iter=10).latency == 14 and Config("fold", n_iter=10).ii == 11
    assert Config("pipe", n_iter=16).latency == 20 and Config("pipe", n_iter=16).ii == 1


# docs/DESIGN.md 3.6, written out here so that Config is held to the contract
# table.  A new architecture has to add its row (KeyError until it does).
CONTRACT_CYCLES = {
    "lut": lambda cfg: (4, 1),
    "fold": lambda cfg: (cfg.n_iter + 4, cfg.n_iter + 1),
    "pipe": lambda cfg: (cfg.n_iter + 4, 1),
}


def test_config_cycles_follow_the_contract_table():
    """Latency and II of every configuration park_core accepts; every other
    test and script takes them from Config."""
    for cfg in SUPPORTED:
        assert (cfg.latency, cfg.ii) == CONTRACT_CYCLES[cfg.arch](cfg), cfg
    assert [Config.from_name(c.name) for c in SUPPORTED] == SUPPORTED
    assert {c.arch: c.arch_code for c in SUPPORTED} == MANIFEST["arch_codes"]


def test_parameters_name_only_what_the_architecture_uses():
    lut, fold, pipe = DEFAULTS
    assert (lut.parameters, fold.parameters, pipe.parameters) == (
        {"ARCH": 0, "LUT_BITS": 8}, {"ARCH": 1, "N_ITER": 14}, {"ARCH": 2, "N_ITER": 14})
    assert (lut.engine, fold.engine, pipe.engine) == ("lut", "cordic", "cordic")


def test_manifest_entries_round_trip_and_roles():
    assert [e.config.name for e in ENTRIES] == [row["name"] for row in MANIFEST["configs"]]
    for entry in ENTRIES:
        assert Config.from_name(entry.config.name) == entry.config
    assert tuple(e.config for e in ENTRIES if e.role == "default") == DEFAULTS
    assert {e.config.name for e in ENTRIES if e.role == "sweep"} == {
        "lut64", "lut1024", "fold10", "fold16", "pipe10", "pipe16"}


@pytest.mark.parametrize("make", [
    lambda: Config("cordic"),
    lambda: Config("lut", lut_bits=5),
    lambda: Config("lut", lut_bits=11),
    lambda: Config("fold", n_iter=0),
    lambda: Config("pipe", n_iter=NMAX + 1),
    lambda: Config.from_name("lut100"),       # not a power of two
    lambda: Config.from_name("lut32"),        # lut_bits 5 is out of range
    lambda: Config.from_name("pipe014"),
    lambda: Config.from_name("fold"),
])
def test_config_rejects_invalid_parameters(make):
    with pytest.raises(ValueError):
        make()


def test_models_reject_out_of_range_inputs():
    cfg = DEFAULTS[0]
    with pytest.raises(ValueError):
        park_int(cfg, 0, PHASE_CODES, 0, 0)
    with pytest.raises(ValueError):
        park_int(cfg, 2, 0, 0, 0)
    with pytest.raises(OverflowError):
        park_int(cfg, 0, 0, DATA_MAX + 1, 0)
    with pytest.raises(TypeError):
        park_int(cfg, 0, 0.5, 0, 0)
    with pytest.raises(TypeError):
        park_int_vec(cfg, 0, np.array([1.0]), 0, 0)
    with pytest.raises(ValueError):
        park_float(0, -1, 0, 0)


# --------------------------------------------------------------------------
# Known angles and signs
# --------------------------------------------------------------------------

@pytest.mark.parametrize("lut_bits", range(6, 11))
def test_lut_engine_is_exact_on_the_axes(lut_bits):
    expected_cs = [(COEF_ONE, 0), (0, COEF_ONE), (-COEF_ONE, 0), (0, -COEF_ONE)]
    assert [trig_lut(theta, lut_bits) for theta in AXES] == expected_cs
    cfg = Config("lut", lut_bits=lut_bits)
    # (1, 0) maps to (c, -s) forward and (c, s) inverse, exactly.
    for theta, (c, s) in zip(AXES, expected_cs):
        c, s = c >> (CF - F), s >> (CF - F)
        assert park_int(cfg, 0, theta, ONE, 0) == (c, -s, False, False)
        assert park_int(cfg, 1, theta, ONE, 0) == (c, s, False, False)


KNOWN_PHASES = sorted({(axis + d) % PHASE_CODES for axis in AXES for d in (-1, 0, 1)})
KNOWN_VECTORS = [(ONE, 0), (0, ONE), (-ONE, 0), (0, -ONE),
                 (11585, 11585), (-9830, 13107), (DATA_MIN // 2, 0)]


def test_known_phases_include_the_wrap():
    assert KNOWN_PHASES[:2] == [0, 1] and KNOWN_PHASES[-1] == PHASE_CODES - 1


@pytest.mark.parametrize("cfg", DEFAULTS, ids=str)
@pytest.mark.parametrize("mode", [0, 1])
def test_axes_and_neighbours_against_float_oracle(cfg, mode):
    """0, 90, 180, 270 degrees and +-1 code around each, within TARGET p.u."""
    for theta in KNOWN_PHASES:
        for x, y in KNOWN_VECTORS:
            u, v, sat_u, sat_v = park_int(cfg, mode, theta, x, y)
            u_ref, v_ref = park_float(mode, theta, x, y)
            assert not (sat_u or sat_v)
            assert abs(decode(u) - u_ref) <= TARGET, (theta, x, y)
            assert abs(decode(v) - v_ref) <= TARGET, (theta, x, y)


@pytest.mark.parametrize("cfg", DEFAULTS, ids=str)
def test_signs_at_plus_90_degrees(cfg):
    """Forward maps (1, 0) to (0, -1); inverse maps (1, 0) to (0, +1)."""
    assert park_float(0, QUARTER, ONE, 0) == pytest.approx((0.0, -1.0), abs=1e-15)
    assert park_float(1, QUARTER, ONE, 0) == pytest.approx((0.0, 1.0), abs=1e-15)
    u, v, _, _ = park_int(cfg, 0, QUARTER, ONE, 0)
    assert v < 0 and abs(decode(v) + 1) <= TARGET and abs(decode(u)) <= TARGET
    u, v, _, _ = park_int(cfg, 1, QUARTER, ONE, 0)
    assert v > 0 and abs(decode(v) - 1) <= TARGET and abs(decode(u)) <= TARGET


@pytest.mark.parametrize("cfg", ALL_CONFIGS, ids=str)
def test_quadrant_symmetry_for_every_phase(cfg):
    """cos(theta + 90deg) == -sin(theta) and sin(theta + 90deg) == cos(theta), as integers."""
    cos, sin = trig_int_vec(cfg, ALL_PHASES)
    cos90, sin90 = trig_int_vec(cfg, (ALL_PHASES + QUARTER) % PHASE_CODES)
    assert np.array_equal(cos90, -sin)
    assert np.array_equal(sin90, cos)


# --------------------------------------------------------------------------
# Scalar reference == vectorised model; folded == pipelined
# --------------------------------------------------------------------------

@lru_cache(maxsize=None)
def scalar_coefficients_all_phases(engine: str, precision: int) -> np.ndarray:
    """Scalar engine output for every phase code, computed once per engine: the
    scalar CORDIC takes about a second per sweep, and fold/pipe share it."""
    cfg = next(c for c in SUPPORTED if (c.engine, c.precision) == (engine, precision))
    return np.array([trig_int(cfg, theta) for theta in range(PHASE_CODES)]).T


@pytest.mark.parametrize("cfg", ALL_CONFIGS, ids=str)
def test_scalar_equals_vectorised(cfg):
    """Engine on all 65,536 phases; whole core on seeded full-range vectors."""
    cos, sin = trig_int_vec(cfg, ALL_PHASES)
    scalar_cos, scalar_sin = scalar_coefficients_all_phases(cfg.engine, cfg.precision)
    assert np.array_equal(cos, scalar_cos) and np.array_equal(sin, scalar_sin)

    rng = np.random.default_rng(MANIFEST["seeds"]["random_regression"])
    n = 2000
    mode = rng.integers(0, 2, n)
    theta = rng.integers(0, PHASE_CODES, n)
    x = rng.integers(DATA_MIN, DATA_MAX + 1, n)          # full range, includes clamping
    y = rng.integers(DATA_MIN, DATA_MAX + 1, n)
    vec = np.stack(park_int_vec(cfg, mode, theta, x, y))
    scalar = np.array([park_int(cfg, *map(int, args)) for args in zip(mode, theta, x, y)]).T
    assert np.array_equal(vec, scalar)


def test_datapath_scalar_equals_vectorised_on_extremes():
    """Every combination of extreme data and coefficient words, both modes.  Also
    exercises the 35-bit sum claim: (-2**15)(-2**17) + (-2**15)(-2**17) = 2**33."""
    data = [DATA_MIN, DATA_MIN + 1, -1, 0, 1, ONE, DATA_MAX]
    coef = [-(1 << (CW - 1)), -COEF_ONE, -1, 0, 1, COEF_ONE, (1 << (CW - 1)) - 1]
    grid = np.array(np.meshgrid([0, 1], data, data, coef, coef, indexing="ij")).reshape(5, -1)
    vec = np.stack(park_dp_vec(*grid))
    scalar = np.array([park_dp(*map(int, args)) for args in grid.T]).T
    assert np.array_equal(vec, scalar)


# --------------------------------------------------------------------------
# Saturation
# --------------------------------------------------------------------------

def test_datapath_directed_saturation():
    # Forward at +90 degrees (c = 0, s = +1): v = -x*s.  x = -32768 gives +2.0,
    # one LSB above the largest code, so it clamps; u = y*s = 0 does not.
    assert park_dp(0, DATA_MIN, 0, 0, COEF_ONE) == (0, DATA_MAX, False, True)
    # The same input at 0 degrees gives u = -2.0, which is representable.
    assert park_dp(0, DATA_MIN, 0, COEF_ONE, 0) == (DATA_MIN, 0, False, False)
    # Inverse at +90 degrees: u = -y*s with y = -32768 clamps the same way.
    assert park_dp(1, 0, DATA_MIN, 0, COEF_ONE) == (DATA_MAX, 0, True, False)
    # s one LSB below 1.0: 32768 * 65535 / 65536 = 32767.5 is a tie, rounds away
    # to 32768 and clamps; two LSB below gives exactly 32767 with no clamp.
    assert park_dp(0, DATA_MIN, 0, 0, COEF_ONE - 1) == (0, DATA_MAX, False, True)
    assert park_dp(0, DATA_MIN, 0, 0, COEF_ONE - 2) == (0, DATA_MAX, False, False)
    # 45 degrees on the extreme corners: |u| is about 2*sqrt(2), clamped at either end.
    c45 = quantize(math.sqrt(0.5), frac_bits=CF, width=CW)
    assert park_dp(0, DATA_MAX, DATA_MAX, c45, c45) == (DATA_MAX, 0, True, False)
    assert park_dp(0, DATA_MIN, DATA_MIN, c45, c45) == (DATA_MIN, 0, True, False)
    assert park_dp(1, DATA_MAX, DATA_MIN, c45, c45)[::2] == (DATA_MAX, True)


@pytest.mark.parametrize("lut_bits", range(6, 11))
def test_most_negative_input_clamps_through_lut_core(lut_bits):
    cfg = Config("lut", lut_bits=lut_bits)
    assert park_int(cfg, 0, QUARTER, DATA_MIN, 0) == (0, DATA_MAX, False, True)
    assert park_int(cfg, 0, 3 * QUARTER, 0, DATA_MIN) == (DATA_MAX, 0, True, False)
    assert park_int(cfg, 1, 2 * QUARTER, DATA_MIN, DATA_MIN) == (DATA_MAX, DATA_MAX, True, True)


SATURATION_VECTORS = [(DATA_MIN, 0), (0, DATA_MIN), (DATA_MIN, DATA_MIN), (DATA_MAX, DATA_MAX),
                      (DATA_MIN, DATA_MAX), (DATA_MAX, DATA_MIN)]
SATURATION_PHASES = KNOWN_PHASES + [QUARTER // 2 + k * QUARTER for k in range(4)]


@pytest.mark.parametrize("cfg", ALL_CONFIGS, ids=str)
def test_saturation_matches_rational_reference(cfg):
    """Extreme inputs at the axes, their neighbours and the diagonals, checked
    against exact rational arithmetic on the engine's own coefficients."""
    for theta in SATURATION_PHASES:
        c, s = trig_int(cfg, theta)
        for mode in (0, 1):
            for x, y in SATURATION_VECTORS:
                if mode == 0:
                    exact = (x * c + y * s, y * c - x * s)
                else:
                    exact = (x * c - y * s, x * s + y * c)
                (u, sat_u), (v, sat_v) = (round_saturate_exact(Fraction(e, COEF_ONE))
                                          for e in exact)
                assert park_int(cfg, mode, theta, x, y) == (u, v, sat_u, sat_v), (theta, x, y)


# --------------------------------------------------------------------------
# Accuracy against the float64 oracle
# --------------------------------------------------------------------------

def test_float_oracle_shares_no_code_with_integer_model():
    """Only format constants may come from the rest of the package."""
    borrowed = [name for name, obj in vars(float_oracle).items()
                if callable(obj) and getattr(obj, "__module__", "").startswith("parkfx")
                and obj.__module__ != float_oracle.__name__]
    assert borrowed == []


def test_float_oracle_scalar_matches_vectorised():
    rng = np.random.default_rng(MANIFEST["seeds"]["unit_disk"])
    mode, theta = rng.integers(0, 2, 500), rng.integers(0, PHASE_CODES, 500)
    x, y = rng.integers(DATA_MIN, DATA_MAX + 1, (2, 500))
    vec = np.stack(park_float_vec(mode, theta, x, y))
    scalar = np.array([park_float(*map(int, a)) for a in zip(mode, theta, x, y)]).T
    assert np.allclose(vec, scalar, rtol=0, atol=1e-14)


@pytest.mark.parametrize("cfg", DEFAULTS, ids=str)
@pytest.mark.parametrize("mode", [0, 1])
def test_unit_vector_sweep_over_all_phases_meets_target(cfg, mode):
    u, v, sat_u, sat_v = park_int_vec(cfg, mode, ALL_PHASES, ONE, 0)
    u_ref, v_ref = park_float_vec(mode, ALL_PHASES, ONE, 0)
    assert not (sat_u.any() or sat_v.any())
    assert max(peak_error(u, u_ref), peak_error(v, v_ref)) < TARGET


def test_cordic_accuracy_stops_improving_at_21_iterations():
    """DESIGN.md 3.5: with ZW = 24, ATAN[i] is 1 unit for i = 21, 22 and 0 for
    i = 23, so N_ITER beyond 21 leaves the peak coefficient error unchanged."""
    assert atan_table(NMAX)[21:] == (1, 1, 0)
    angle = 2 * np.pi * ALL_PHASES / PHASE_CODES
    peaks = {}
    for n_iter in range(20, NMAX + 1):
        cos, sin = trig_int_vec(Config("fold", n_iter=n_iter), ALL_PHASES)
        peaks[n_iter] = max(np.abs(cos / COEF_ONE - np.cos(angle)).max(),
                            np.abs(sin / COEF_ONE - np.sin(angle)).max())
    assert peaks[20] > peaks[21] and len({peaks[n] for n in range(21, NMAX + 1)}) == 1


@pytest.mark.parametrize("cfg", DEFAULTS, ids=str)
def test_seeded_unit_disk_vectors_meet_target(cfg):
    rng = np.random.default_rng(MANIFEST["seeds"]["unit_disk"])
    n = 100_000
    x, y = unit_disk_codes(rng, n)
    mode, theta = rng.integers(0, 2, n), rng.integers(0, PHASE_CODES, n)
    u, v, sat_u, sat_v = park_int_vec(cfg, mode, theta, x, y)
    u_ref, v_ref = park_float_vec(mode, theta, x, y)
    assert not (sat_u.any() or sat_v.any())
    assert max(peak_error(u, u_ref), peak_error(v, v_ref)) < TARGET


# --------------------------------------------------------------------------
# Known answers: the engines re-derived from the contract text
# --------------------------------------------------------------------------
# Written from SPEC.md section 2 and DESIGN.md 3.3-3.5 alone, with different
# formulas from parkfx where the contract allows: grid angles go straight into
# cos/sin (no quarter-wave ROM, no quadrant table), the quadrant is restored
# by an explicit rotation by q * 90 degrees, rounding is "round |v| half up,
# then put the sign back", shifts are floor divisions, and the constants are
# recomputed here.  Every phase code, every precision park_core accepts.

ROUNDING_MARGIN = 1e-6      # LSB; a reference value this close to a tie is ambiguous


def round_half_away_exact(v: np.ndarray) -> np.ndarray:
    """Round reals to integers, ties away from zero, after checking that none
    is so close to a tie that float64 error could decide it."""
    frac = np.abs(v) - np.floor(np.abs(v))
    assert np.all(np.abs(frac - 0.5) > ROUNDING_MARGIN)
    return (np.sign(v) * np.floor(np.abs(v) + 0.5)).astype(np.int64)


def round_shift(v: np.ndarray, sh: int) -> np.ndarray:
    """Exact integer v / 2**sh rounded to nearest, ties away from zero."""
    return np.sign(v) * ((np.abs(v) + (1 << (sh - 1))) // (1 << sh))


def reference_lut(theta: np.ndarray, lut_bits: int) -> tuple[np.ndarray, np.ndarray]:
    """SPEC: truncate the phase to the full-circle grid of 2**(M+2) points,
    then take cos and sin of the grid angle, rounded to Q2.16."""
    grid = theta // (1 << (A - 2 - lut_bits))
    angle = 2 * np.pi * grid / (1 << (lut_bits + 2))
    return (round_half_away_exact(np.cos(angle) * (1 << CF)),
            round_half_away_exact(np.sin(angle) * (1 << CF)))


def reference_atan(n_iter: int) -> np.ndarray:
    """atan(2**-i) for i < n_iter in units of 2**-ZW turns, rounded."""
    i = np.arange(n_iter)
    return round_half_away_exact(np.arctan(2.0 ** -i) / (2 * np.pi) * (1 << ZW))


def reference_x0(n_iter: int) -> int:
    """2**XF divided by the gain prod sqrt(1 + 2**-2i) of exactly n_iter steps."""
    gain = math.prod(math.sqrt(1 + 4.0 ** -i) for i in range(n_iter))
    return int(round_half_away_exact(np.array((1 << XF) / gain)))


def reference_cordic(theta: np.ndarray, n_iter: int) -> tuple[np.ndarray, np.ndarray, int, int]:
    """SPEC / DESIGN.md 3.5: first-quadrant residue in 2**ZW units per turn,
    x preloaded with the inverse gain of exactly n_iter steps, d = +1 when the
    residual is >= 0, floor shifts, Q2.22 -> Q2.16 rounded half away from
    zero, then the vector (xr, yr) rotated by q * 90 degrees.  Also returns
    the largest |x|, |y| and |z| of the recurrence."""
    atan_codes = reference_atan(n_iter)
    x = np.full(theta.shape, reference_x0(n_iter), dtype=np.int64)
    y = np.zeros(theta.shape, dtype=np.int64)
    quadrant, residue = theta // (PHASE_CODES // 4), theta % (PHASE_CODES // 4)
    z = residue * ((1 << ZW) // PHASE_CODES)
    peak_xy, peak_z = int(np.abs(x).max()), int(np.abs(z).max())
    for i in range(n_iter):
        d = np.where(z >= 0, 1, -1)
        x, y, z = x - d * (y // (1 << i)), y + d * (x // (1 << i)), z - d * atan_codes[i]
        peak_xy = max(peak_xy, int(np.abs(x).max()), int(np.abs(y).max()))
        peak_z = max(peak_z, int(np.abs(z).max()))
    xr, yr = round_shift(x, XF - CF), round_shift(y, XF - CF)
    c_q = np.array([1, 0, -1, 0])[quadrant]            # cos(q * 90 deg)
    s_q = np.array([0, 1, 0, -1])[quadrant]            # sin(q * 90 deg)
    return c_q * xr - s_q * yr, s_q * xr + c_q * yr, peak_xy, peak_z


def reference_coefficients(cfg: Config) -> tuple[np.ndarray, np.ndarray]:
    if cfg.engine == "lut":
        return reference_lut(ALL_PHASES, cfg.lut_bits)
    return reference_cordic(ALL_PHASES, cfg.n_iter)[:2]


def reference_core(cfg: Config, mode, theta, x, y) -> tuple[np.ndarray, np.ndarray]:
    """SPEC section 1 on the reference coefficients: exact sums, one rounding
    half away from zero, then saturation to 16 bits."""
    c, s = (coef[theta] for coef in reference_coefficients(cfg))
    su = np.where(mode == 0, x * c + y * s, x * c - y * s)
    sv = np.where(mode == 0, y * c - x * s, x * s + y * c)
    return tuple(np.clip(round_shift(total, CF), DATA_MIN, DATA_MAX) for total in (su, sv))


def test_reference_constants_equal_the_generated_ones():
    """The tables recomputed here equal params/constants.json, which the
    generator check above ties to rtl/gen/park_const_pkg.sv."""
    for m in LUT_BITS_RANGE:
        k = np.arange((1 << m) + 1)
        assert reference_lut(k << (A - 2 - m), m)[1].tolist() == CONSTANTS["sin_rom"][str(m)]
    assert reference_atan(NMAX).tolist() == CONSTANTS["atan"]
    assert [reference_x0(n) for n in N_ITER_RANGE] == CONSTANTS["x0"][N_ITER_RANGE.start:]


@pytest.mark.parametrize("engine", sorted({c.engine for c in SUPPORTED}))
def test_engines_equal_the_contract_reference_for_every_phase(engine):
    """Phase truncation, quadrant signs, d at z = 0, the gain for the actual N,
    and the rounding of the CORDIC result are all pinned here: each changes
    some coefficient of some configuration."""
    for cfg in [c for c in SUPPORTED if c.engine == engine]:
        cos, sin = trig_int_vec(cfg, ALL_PHASES)
        ref_cos, ref_sin = reference_coefficients(cfg)
        assert np.array_equal(cos, ref_cos) and np.array_equal(sin, ref_sin), cfg


@pytest.mark.parametrize("engine", sorted({c.engine for c in SUPPORTED}))
def test_core_equals_the_contract_reference_on_seeded_vectors(engine):
    rng = np.random.default_rng(MANIFEST["seeds"]["random_regression"])
    n = 4096
    mode, theta = rng.integers(0, 2, n), rng.integers(0, PHASE_CODES, n)
    x, y = rng.integers(DATA_MIN, DATA_MAX + 1, (2, n))
    for cfg in [c for c in SUPPORTED if c.engine == engine]:
        u, v = park_int_vec(cfg, mode, theta, x, y)[:2]
        ref_u, ref_v = reference_core(cfg, mode, theta, x, y)
        assert np.array_equal(u, ref_u) and np.array_equal(v, ref_v), cfg


# --------------------------------------------------------------------------
# CORDIC word ranges
# --------------------------------------------------------------------------

def test_cordic_words_fit_for_every_iteration_count():
    """The recurrence sees only the 14-bit residue below the quadrant field, so
    the first-quadrant codes cover every state either schedule can reach.  The
    model raises OverflowError on a 24-bit x/y/z wrap or a coefficient beyond
    18 bits; the reference's peaks show the remaining margin."""
    residues = np.arange(QUARTER)
    for n_iter in N_ITER_RANGE:
        cos, sin = trig_int_vec(Config("fold", n_iter=n_iter), residues)
        _, _, peak_xy, peak_z = reference_cordic(residues, n_iter)
        peak_coef = int(max(np.abs(cos).max(), np.abs(sin).max()))
        print(f"N={n_iter}: max|x|,|y| = {peak_xy} (limit {(1 << (XW - 1)) - 1}), "
              f"max|z| = {peak_z} (limit {(1 << (ZW - 1)) - 1}), "
              f"max|coefficient| = {peak_coef} (limit {(1 << (CW - 1)) - 1})")
        assert peak_xy < 1 << (XW - 1) and peak_z < 1 << (ZW - 1)
        assert peak_coef < 1 << (CW - 1)
