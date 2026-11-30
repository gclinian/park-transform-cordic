"""Regression tests for the numeric models in model/parkfx (no simulator needed).

    source env.sh && python -m pytest tests/test_models.py -q

The CORDIC word-range test prints the largest magnitudes it saw for each
iteration count; add ``-rP`` to show them.
"""
from __future__ import annotations

import json
import math
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

import numpy as np
import pytest

from parkfx import (DEFAULTS, Config, fixed, float_oracle, load_manifest, park_float,
                    park_float_vec, park_int, park_int_vec, trig_int, trig_int_vec)
from parkfx.config import ARCH_CODES
from parkfx.constants import atan_table, cordic_gain, cordic_x0, sin_rom
from parkfx.datapath import park_dp, park_dp_vec
from parkfx.engines import cordic_post, cordic_pre, cordic_step, trig_lut
from parkfx.fixed import (CF, CW, F, NMAX, PHASE_CODES, W, XW, ZW, decode, quantize,
                          quantize_clip, rha, rha_vec, sat, sat_vec)

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = json.loads((ROOT / "params" / "manifest.json").read_text())
CONSTANTS = json.loads((ROOT / "params" / "constants.json").read_text())

ENTRIES = load_manifest()
ALL_CONFIGS = [e.config for e in ENTRIES]
ENGINE_CONFIGS = [c for c in ALL_CONFIGS if c.has_datapath]       # trig engine + datapath
CORDIC_N_IN_MANIFEST = sorted({c.n_iter for c in ALL_CONFIGS if c.family == "cordic"})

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
    assert lut.defines == {"ARCH": 0, "LUT_BITS": 8, "N_ITER": 14, "UNROLL": 1}
    assert fold.defines == {"ARCH": 1, "LUT_BITS": 8, "N_ITER": 14, "UNROLL": 1}
    assert Config("fold", n_iter=10).latency == 14 and Config("fold", n_iter=10).ii == 11
    assert Config("pipe", n_iter=16).latency == 20 and Config("pipe", n_iter=16).ii == 1


def test_manifest_entries_round_trip_and_roles():
    assert [e.config.name for e in ENTRIES] == [row["name"] for row in MANIFEST["configs"]]
    for entry in ENTRIES:
        assert Config.from_name(entry.config.name) == entry.config
    assert tuple(e.config for e in ENTRIES if e.role == "default") == DEFAULTS
    assert {e.config.name for e in ENTRIES if e.role == "sweep"} == {
        "lut64", "lut1024", "fold10", "fold16", "pipe10", "pipe16"}


# The configurations of DESIGN.md section 9.4.
SECTION_9_4 = ({f"{arch}14u{u}" for arch in ("fold", "pipe", "rfold", "rpipe") for u in (2, 4, 7, 14)}
               | {f"{arch}{n}" for arch in ("rfold", "rpipe") for n in (8, 10, 12, 14, 16)})


def test_manifest_arch_extension_rows():
    assert {e.config.name for e in ENTRIES if e.role == "arch-extension"} == SECTION_9_4
    assert {e.role for e in ENTRIES} == {"default", "sweep", "extension", "arch-extension"}
    assert MANIFEST["arch_codes"] == ARCH_CODES == {
        "lut": 0, "fold": 1, "pipe": 2, "rfold": 3, "rpipe": 4}
    for row in MANIFEST["configs"]:          # an unroll field exactly where the name has a suffix
        assert ("unroll" in row) == (Config.from_name(row["name"]).unroll > 1), row["name"]


def test_baseline_configs_are_unchanged():
    """Every configuration of sections 3.6 and 7 keeps its name, its cycle numbers
    and its defines; the only addition is UNROLL = 1."""
    baseline = [e.config for e in ENTRIES if e.role != "arch-extension"]
    assert len(baseline) == 17
    for cfg in baseline:
        n = cfg.n_iter
        lut = cfg.arch == "lut"
        assert cfg.arch in ("lut", "fold", "pipe") and cfg.unroll == 1
        assert cfg.name == (f"lut{1 << cfg.lut_bits}" if lut else f"{cfg.arch}{n}")
        assert cfg.trig_latency == (2 if lut else n + 2)
        assert cfg.latency == (4 if lut else n + 4)
        assert cfg.ii == (n + 1 if cfg.arch == "fold" else 1)
        assert cfg.defines == {"ARCH": cfg.arch_code, "LUT_BITS": cfg.lut_bits, "N_ITER": n,
                               "UNROLL": 1}
        assert cfg.has_datapath and cfg.rotation_cycles == (0 if lut else n)
        assert (cfg.family, cfg.precision) == (("lut", cfg.lut_bits) if lut else ("cordic", n))
        assert cfg.folded == (cfg.arch == "fold")


# Section 9.3, written out by hand: name, ARCH, N_ITER, UNROLL, rotation cycles
# C = ceil(N_ITER / UNROLL), core latency, II.
EXTENSION_CYCLES = [
    ("fold14u2",   1, 14, 2,  7,  11, 8),
    ("fold14u4",   1, 14, 4,  4,  8,  5),
    ("fold14u7",   1, 14, 7,  2,  6,  3),
    ("fold14u14",  1, 14, 14, 1,  5,  2),
    ("fold10u3",   1, 10, 3,  4,  8,  5),     # 3 + 3 + 3 + 1: the last cycle is partial
    ("pipe14u2",   2, 14, 2,  7,  11, 1),
    ("pipe14u14",  2, 14, 14, 1,  5,  1),
    ("rfold14",    3, 14, 1,  14, 16, 15),
    ("rfold14u4",  3, 14, 4,  4,  6,  5),
    ("rfold14u14", 3, 14, 14, 1,  3,  2),
    ("rfold8",     3, 8,  1,  8,  10, 9),
    ("rpipe14",    4, 14, 1,  14, 16, 1),
    ("rpipe14u7",  4, 14, 7,  2,  4,  1),
    ("rpipe16",    4, 16, 1,  16, 18, 1),
    ("rpipe16u5",  4, 16, 5,  4,  6,  1),
]


@pytest.mark.parametrize("name, arch_code, n_iter, unroll, cycles, latency, ii", EXTENSION_CYCLES)
def test_extension_names_and_cycle_numbers(name, arch_code, n_iter, unroll, cycles, latency, ii):
    cfg = Config.from_name(name)
    assert cfg.name == str(cfg) == name
    assert Config(cfg.arch, n_iter=n_iter, unroll=unroll) == cfg
    assert (cfg.arch_code, cfg.n_iter, cfg.unroll) == (arch_code, n_iter, unroll)
    assert (cfg.rotation_cycles, cfg.latency, cfg.ii) == (cycles, latency, ii)
    assert cfg.defines == {"ARCH": arch_code, "LUT_BITS": 8, "N_ITER": n_iter, "UNROLL": unroll}
    rotator_core = arch_code >= 3
    assert cfg.has_datapath == (not rotator_core)
    assert cfg.folded == (arch_code in (1, 3))
    assert (cfg.family, cfg.precision) == ("rotator" if rotator_core else "cordic", n_iter)
    if rotator_core:
        with pytest.raises(ValueError):
            cfg.trig_latency
    else:
        assert cfg.trig_latency == cycles + 2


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
    lambda: Config("lut", unroll=2),          # the LUT core has no micro-rotations
    lambda: Config("fold", unroll=0),
    lambda: Config("pipe", n_iter=10, unroll=11),
    lambda: Config("rfold", n_iter=NMAX + 1),
    lambda: Config("rpipe", unroll=2.0),
    lambda: Config.from_name("fold14u1"),     # UNROLL = 1 has no suffix
    lambda: Config.from_name("rpipe14u15"),   # more than N_ITER
    lambda: Config.from_name("rfold14u02"),
    lambda: Config.from_name("lut256u2"),
    lambda: Config.from_name("pipe14u"),
    lambda: Config.from_name("rlut256"),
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
    with pytest.raises(ValueError):           # a rotator core has no coefficients
        trig_int(Config("rfold"), 0)
    with pytest.raises(ValueError):
        trig_int_vec(Config("rpipe"), ALL_PHASES)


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


@pytest.mark.parametrize("cfg", ENGINE_CONFIGS, ids=str)
def test_quadrant_symmetry_for_every_phase(cfg):
    """cos(theta + 90deg) == -sin(theta) and sin(theta + 90deg) == cos(theta), as integers."""
    cos, sin = trig_int_vec(cfg, ALL_PHASES)
    cos90, sin90 = trig_int_vec(cfg, (ALL_PHASES + QUARTER) % PHASE_CODES)
    assert np.array_equal(cos90, -sin)
    assert np.array_equal(sin90, cos)


# --------------------------------------------------------------------------
# Scalar reference == vectorised model; folded == pipelined
# --------------------------------------------------------------------------

def engine_key(cfg: Config) -> tuple[str, int]:
    """Folded and pipelined configs run the same engine model."""
    return ("lut", cfg.lut_bits) if cfg.arch == "lut" else ("cordic", cfg.n_iter)


@lru_cache(maxsize=None)
def scalar_coefficients_all_phases(key: tuple[str, int]) -> np.ndarray:
    """Scalar engine output for every phase code, computed once per engine: the
    scalar CORDIC takes about a second per sweep, and fold/pipe share it."""
    cfg = Config("lut", lut_bits=key[1]) if key[0] == "lut" else Config("fold", n_iter=key[1])
    return np.array([trig_int(cfg, theta) for theta in range(PHASE_CODES)]).T


@pytest.mark.parametrize("cfg", ENGINE_CONFIGS, ids=str)
def test_scalar_equals_vectorised(cfg):
    """Engine on all 65,536 phases; whole core on seeded full-range vectors."""
    cos, sin = trig_int_vec(cfg, ALL_PHASES)
    scalar_cos, scalar_sin = scalar_coefficients_all_phases(engine_key(cfg))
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


@pytest.mark.parametrize("n_iter", CORDIC_N_IN_MANIFEST)
def test_folded_and_pipelined_give_identical_integers(n_iter):
    fold, pipe = Config("fold", n_iter=n_iter), Config("pipe", n_iter=n_iter)
    assert all(np.array_equal(a, b) for a, b in
               zip(trig_int_vec(fold, ALL_PHASES), trig_int_vec(pipe, ALL_PHASES)))
    rng = np.random.default_rng(MANIFEST["seeds"]["random_regression"])
    mode = rng.integers(0, 2, PHASE_CODES)
    x = rng.integers(DATA_MIN, DATA_MAX + 1, PHASE_CODES)
    y = rng.integers(DATA_MIN, DATA_MAX + 1, PHASE_CODES)
    assert all(np.array_equal(a, b) for a, b in
               zip(park_int_vec(fold, mode, ALL_PHASES, x, y),
                   park_int_vec(pipe, mode, ALL_PHASES, x, y)))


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


@pytest.mark.parametrize("cfg", ENGINE_CONFIGS, ids=str)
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
# CORDIC word ranges
# --------------------------------------------------------------------------

@pytest.mark.parametrize("n_iter", [6, 8, 10, 12, 14, 16])
def test_cordic_words_fit_for_every_first_quadrant_residue(n_iter):
    """The recurrence sees only the 14-bit residue below the quadrant field, so
    the 16,384 first-quadrant codes cover every state either schedule can reach.
    cordic_step raises OverflowError on a 24-bit wrap and cordic_post raises
    unless both coefficients fit 18 bits; the peaks show the remaining margin."""
    peak_xy = peak_z = peak_coef = 0
    for theta in range(QUARTER):
        q, x, y, z = cordic_pre(theta, n_iter)
        peak_xy, peak_z = max(peak_xy, abs(x)), max(peak_z, abs(z))
        for i in range(n_iter):
            x, y, z = cordic_step(x, y, z, i)
            peak_xy, peak_z = max(peak_xy, abs(x), abs(y)), max(peak_z, abs(z))
        cos, sin = cordic_post(x, y, q)
        peak_coef = max(peak_coef, abs(cos), abs(sin))
    print(f"N={n_iter}: max|x|,|y| = {peak_xy} (limit {(1 << (XW - 1)) - 1}), "
          f"max|z| = {peak_z} (limit {(1 << (ZW - 1)) - 1}), "
          f"max|coefficient| = {peak_coef} (limit {(1 << (CW - 1)) - 1})")
    assert peak_xy < 1 << (XW - 1) and peak_z < 1 << (ZW - 1)
    assert peak_coef < 1 << (CW - 1)
