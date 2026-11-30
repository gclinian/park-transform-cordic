"""Regression tests for the numeric models in model/parkfx (no simulator needed).

    source env.sh && python -m pytest tests/test_models.py -q

The RTL is checked bit for bit against parkfx; the "known answers" section
checks parkfx against the contract itself, re-derived here from the text of
SPEC.md and docs/DESIGN.md 3.3-3.5 and 9.2 without parkfx's code, constants
or quadrant tables, for every configuration park_core accepts (every UNROLL
included: no value depends on it).  The CORDIC and rotator word-range tests
print the largest magnitudes they saw for each iteration count; add ``-rP``
to show them.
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
                    park_float_vec, park_int, park_int_vec, rotator, supported_configs,
                    trig_int, trig_int_vec)
from parkfx.config import ARCH_CODES, LUT_BITS_RANGE, N_ITER_RANGE
from parkfx.constants import atan_table, cordic_gain, cordic_x0, sin_rom
from parkfx.datapath import park_dp, park_dp_vec
from parkfx.engines import cordic_step, trig_lut
from parkfx.fixed import (A, CF, CW, F, NMAX, PHASE_CODES, RF, RW, W, XF, XW, ZW, decode,
                          quantize, quantize_clip, rha, rha_vec, sat, sat_vec)
from parkfx.rotator import (park_rot, park_rot_vec, rot_post, rot_post_vec, rot_pre,
                            rot_pre_vec, rot_step, rot_step_vec)

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = json.loads((ROOT / "params" / "manifest.json").read_text())
CONSTANTS = json.loads((ROOT / "params" / "constants.json").read_text())

ENTRIES = load_manifest()
ALL_CONFIGS = [e.config for e in ENTRIES]
ENGINE_CONFIGS = [c for c in ALL_CONFIGS if c.has_datapath]       # trig engine + datapath
ROTATOR_N_IN_MANIFEST = sorted({c.n_iter for c in ALL_CONFIGS if c.family == "rotator"})
SUPPORTED = supported_configs()
# One configuration per architecture and precision: UNROLL changes no value
# (test_core_equals_the_contract_reference_on_seeded_vectors checks every one).
SUPPORTED_U1 = [c for c in SUPPORTED if c.unroll == 1]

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
    assert lut.defines == {"ARCH": 0, "LUT_BITS": 8, "N_ITER": 14, "UNROLL": 1}
    assert fold.defines == {"ARCH": 1, "LUT_BITS": 8, "N_ITER": 14, "UNROLL": 1}
    assert Config("fold", n_iter=10).latency == 14 and Config("fold", n_iter=10).ii == 11
    assert Config("pipe", n_iter=16).latency == 20 and Config("pipe", n_iter=16).ii == 1


def rotation_cycles(cfg: Config) -> int:
    """C = ceil(N_ITER / UNROLL), docs/DESIGN.md 9.3."""
    return math.ceil(cfg.n_iter / cfg.unroll)


# docs/DESIGN.md 9.3 (which is the table of 3.6 at UNROLL = 1, where C =
# N_ITER), written out here so that Config is held to the contract table.  A
# new architecture has to add its row (KeyError until it does).
CONTRACT_CYCLES = {
    "lut": lambda cfg: (4, 1),
    "fold": lambda cfg: (rotation_cycles(cfg) + 4, rotation_cycles(cfg) + 1),
    "pipe": lambda cfg: (rotation_cycles(cfg) + 4, 1),
    "rfold": lambda cfg: (rotation_cycles(cfg) + 2, rotation_cycles(cfg) + 1),
    "rpipe": lambda cfg: (rotation_cycles(cfg) + 2, 1),
}


def test_config_cycles_follow_the_contract_table():
    """Latency and II of every configuration park_core accepts, every UNROLL
    included; every other test and script takes them from Config."""
    assert len(SUPPORTED) == 5 + 4 * sum(N_ITER_RANGE) == 1205
    for cfg in SUPPORTED:
        assert (cfg.latency, cfg.ii) == CONTRACT_CYCLES[cfg.arch](cfg), cfg
    assert [Config.from_name(c.name) for c in SUPPORTED] == SUPPORTED
    assert {c.arch: c.arch_code for c in SUPPORTED} == MANIFEST["arch_codes"]


def test_parameters_name_only_what_the_architecture_uses():
    lut, fold, pipe = DEFAULTS
    assert (lut.parameters, fold.parameters, pipe.parameters) == (
        {"ARCH": 0, "LUT_BITS": 8}, {"ARCH": 1, "N_ITER": 14, "UNROLL": 1},
        {"ARCH": 2, "N_ITER": 14, "UNROLL": 1})
    assert Config.from_name("rpipe12u5").parameters == {"ARCH": 4, "N_ITER": 12, "UNROLL": 5}
    assert (lut.family, fold.family, pipe.family) == ("lut", "cordic", "cordic")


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
        assert cfg.defines == {"ARCH": cfg.arch_code, "LUT_BITS": cfg.lut_bits, "N_ITER": n,
                               "UNROLL": 1}
        assert cfg.has_datapath and cfg.rotation_cycles == (0 if lut else n)
        assert (cfg.family, cfg.precision) == (("lut", cfg.lut_bits) if lut else ("cordic", n))
        assert cfg.folded == (cfg.arch == "fold")


# Known answers of section 9.3 (the table itself is CONTRACT_CYCLES): name,
# ARCH, N_ITER, UNROLL, rotation cycles C = ceil(N_ITER / UNROLL), core
# latency, II, worked out by hand.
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
    rot = Config("rfold")
    with pytest.raises(ValueError):
        park_int(rot, 0, PHASE_CODES, 0, 0)
    with pytest.raises(ValueError):
        park_int_vec(rot, np.array([0, 2]), 0, 0, 0)
    with pytest.raises(OverflowError):
        park_int(rot, 1, 0, 0, DATA_MIN - 1)
    with pytest.raises(OverflowError):
        park_int_vec(rot, 1, 0, np.array([0, DATA_MAX + 1]), 0)
    with pytest.raises(TypeError):
        park_int_vec(rot, 0, 0, np.array([0.5]), 0)
    with pytest.raises(ValueError):           # a rotator core has no coefficients
        trig_int(rot, 0)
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

@lru_cache(maxsize=None)
def scalar_coefficients_all_phases(family: str, precision: int) -> np.ndarray:
    """Scalar engine output for every phase code, computed once per family and
    precision: the scalar CORDIC takes about a second per sweep, and all
    schedules of one family share it."""
    cfg = next(c for c in SUPPORTED if (c.family, c.precision) == (family, precision))
    return np.array([trig_int(cfg, theta) for theta in range(PHASE_CODES)]).T


@pytest.mark.parametrize("cfg", ENGINE_CONFIGS, ids=str)
def test_scalar_equals_vectorised(cfg):
    """Engine on all 65,536 phases; whole core on seeded full-range vectors.
    (The rotator's stages are compared in test_rotator_scalar_equals_vectorised.)"""
    cos, sin = trig_int_vec(cfg, ALL_PHASES)
    scalar_cos, scalar_sin = scalar_coefficients_all_phases(cfg.family, cfg.precision)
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
# Written from SPEC.md sections 1 and 2 and DESIGN.md 3.3-3.5 and 9.2 alone,
# with different formulas from parkfx where the contract allows: grid angles
# go straight into cos/sin (no quarter-wave ROM, no quadrant table), the
# quadrant is restored by an explicit rotation by q * 90 degrees, rounding is
# "round |v| half up, then put the sign back", shifts are floor divisions, and
# the constants are recomputed here.  Every phase code, every precision
# park_core accepts.  None of these functions takes UNROLL: by DESIGN.md 9.1
# no value depends on it, so every UNROLL of a configuration is held to the
# same reference.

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


@lru_cache(maxsize=None)
def reference_coefficients(family: str, precision: int) -> tuple[np.ndarray, np.ndarray]:
    """Coefficients of every phase code; computed once per family and precision."""
    if family == "lut":
        return reference_lut(ALL_PHASES, precision)
    assert family == "cordic", family
    return reference_cordic(ALL_PHASES, precision)[:2]


def reference_rotator(mode, theta, x, y, n_iter: int):
    """SPEC section 1 and DESIGN.md 9.2: forward mode turns (x, y) by -theta,
    inverse mode by +theta.  The turn is split into q quarter turns and a
    residue below 90 degrees in 2**ZW units per turn; both inputs are first
    multiplied by the reference X0[N] and rounded half away from zero to
    Q3.22, then turned by q * 90 degrees (an exact rotation matrix), then the
    residue is driven to 0 by N micro-rotations with d = +1 when the residual
    is >= 0 and floor shifts, and the result is rounded half away from zero
    to Q2.14 and saturated.  Returns u, v and the largest |x|, |y| and |z|
    of the recurrence."""
    mode, theta, x, y = np.broadcast_arrays(*(np.asarray(a, dtype=np.int64)
                                              for a in (mode, theta, x, y)))
    angle = np.where(mode == 1, theta, (PHASE_CODES - theta) % PHASE_CODES)
    quadrant, residue = angle // (PHASE_CODES // 4), angle % (PHASE_CODES // 4)
    x0 = reference_x0(n_iter)
    xs, ys = round_shift(x * x0, F + XF - RF), round_shift(y * x0, F + XF - RF)
    c_q = np.array([1, 0, -1, 0])[quadrant]            # cos(q * 90 deg)
    s_q = np.array([0, 1, 0, -1])[quadrant]            # sin(q * 90 deg)
    rx, ry = c_q * xs - s_q * ys, s_q * xs + c_q * ys
    z = residue * ((1 << ZW) // PHASE_CODES)
    atan_codes = reference_atan(n_iter)
    peak_xy, peak_z = int(max(np.abs(rx).max(), np.abs(ry).max())), int(np.abs(z).max())
    for i in range(n_iter):
        d = np.where(z >= 0, 1, -1)
        rx, ry, z = rx - d * (ry // (1 << i)), ry + d * (rx // (1 << i)), z - d * atan_codes[i]
        peak_xy = max(peak_xy, int(np.abs(rx).max()), int(np.abs(ry).max()))
        peak_z = max(peak_z, int(np.abs(z).max()))
    u, v = (np.clip(round_shift(w, RF - F), DATA_MIN, DATA_MAX) for w in (rx, ry))
    return u, v, peak_xy, peak_z


def reference_core(cfg: Config, mode, theta, x, y) -> tuple[np.ndarray, np.ndarray]:
    """SPEC section 1: for a rotator core the turned vector of
    :func:`reference_rotator`; otherwise exact sums of products with the
    reference coefficients, one rounding half away from zero, then
    saturation to 16 bits."""
    if cfg.family == "rotator":
        return reference_rotator(mode, theta, x, y, cfg.n_iter)[:2]
    c, s = (coef[theta] for coef in reference_coefficients(cfg.family, cfg.precision))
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


@pytest.mark.parametrize("family", sorted({c.family for c in SUPPORTED if c.has_datapath}))
def test_engines_equal_the_contract_reference_for_every_phase(family):
    """Phase truncation, quadrant signs, d at z = 0, the gain for the actual N,
    and the rounding of the CORDIC result are all pinned here: each changes
    some coefficient of some configuration."""
    for cfg in [c for c in SUPPORTED_U1 if c.family == family]:
        cos, sin = trig_int_vec(cfg, ALL_PHASES)
        ref_cos, ref_sin = reference_coefficients(family, cfg.precision)
        assert np.array_equal(cos, ref_cos) and np.array_equal(sin, ref_sin), cfg


# Unit and extreme vectors that the rotator sweep turns through every phase code.
ROTATOR_SWEEP_VECTORS = [(ONE, 0), (0, -ONE), (DATA_MIN, DATA_MAX), (DATA_MAX, DATA_MIN), (-3, 7)]


@pytest.mark.parametrize("n_iter", N_ITER_RANGE)
def test_rotator_equals_the_contract_reference_for_every_phase(n_iter):
    """The rotator has no coefficients to compare; instead every phase code
    in both modes turns unit, extreme and tiny vectors.  The angle negation of
    forward mode, the quarter turns, the gain product and its rounding, d at
    z = 0, the floor shifts on the 25-bit word and the output rounding and
    saturation are pinned here: each changes some output of some N."""
    x, y = np.array(ROTATOR_SWEEP_VECTORS).T
    mode, theta = np.array([0, 1])[:, None, None], ALL_PHASES[None, :, None]
    u, v = park_int_vec(Config("rfold", n_iter=n_iter), mode, theta, x, y)[:2]
    ref_u, ref_v, peak_xy, peak_z = reference_rotator(mode, theta, x, y, n_iter)
    assert np.array_equal(u, ref_u) and np.array_equal(v, ref_v)
    assert peak_xy < 1 << (RW - 1) and peak_z < 1 << (ZW - 1)


@pytest.mark.parametrize("family", sorted({c.family for c in SUPPORTED}))
def test_core_equals_the_contract_reference_on_seeded_vectors(family):
    """Every configuration park_core accepts, each UNROLL from 1 to N_ITER
    included, against the reference, which takes no UNROLL."""
    rng = np.random.default_rng(MANIFEST["seeds"]["random_regression"])
    n = 4096
    mode, theta = rng.integers(0, 2, n), rng.integers(0, PHASE_CODES, n)
    x, y = rng.integers(DATA_MIN, DATA_MAX + 1, (2, n))
    reference = {}
    for cfg in [c for c in SUPPORTED if c.family == family]:
        u, v = park_int_vec(cfg, mode, theta, x, y)[:2]
        if cfg.precision not in reference:
            reference[cfg.precision] = reference_core(cfg, mode, theta, x, y)
        ref_u, ref_v = reference[cfg.precision]
        assert np.array_equal(u, ref_u) and np.array_equal(v, ref_v), cfg
    assert len({c.unroll for c in SUPPORTED if c.family == family}) == (
        1 if family == "lut" else NMAX)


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


# --------------------------------------------------------------------------
# Rotator cores (ARCH 3, 4; DESIGN.md section 9.2)
# --------------------------------------------------------------------------

X0_JSON = CONSTANTS["x0"]          # X0[N] and ATAN[i] as generated, not as the model
ATAN_JSON = CONSTANTS["atan"]      # computes them
EIGHTH = PHASE_CODES // 8          # phase code of +45 degrees
CORNERS = [(DATA_MIN, DATA_MIN), (DATA_MIN, DATA_MAX), (DATA_MAX, DATA_MIN), (DATA_MAX, DATA_MAX),
           (DATA_MIN, 0), (0, DATA_MIN)]

# Peak component error of an independent numerical prototype of the section
# 9.2 recurrence (all phase codes with unit axis vectors, and 400,000 unit-disk
# vectors), recorded when the contract was written.
PROTOTYPE_PEAK = {6: 3.12e-2, 8: 7.80e-3, 10: 1.98e-3, 12: 5.12e-4, 14: 1.51e-4, 16: 6.0e-5}


def rotator_error_bound(n_iter: int) -> float:
    """Peak component error (p.u.) of an ``n_iter``-step rotator for vectors of norm <= 1.

    The core turns the scaled, rounded start vector through sum d_i atan(2**-i)
    with a truncating shift in every step, multiplies its length by K_N, and
    rounds the result to Q2.14.  Against the exact rotation each component is
    off by at most the sum of

    * the residual angle: |z_N| <= ATAN[N-1], i.e. atan(2**(1-N)) rad plus
      pi / 2**ZW for the rounding of ATAN[N-1].  Halving does not prove it:
      ATAN[i-1] > 2 ATAN[i] at i = 15, 17, 21 and 23 of the rounded table.
      test_rotator_residual_phase_converges does, by enumerating all 2**14
      start residues.  Turning a vector of norm <= 1 by a wrong angle moves it
      by at most that angle;
    * the ATAN rounding: z books the rounded constants while the vector turns
      by the exact atan(2**-i), N constants within half a unit each: N pi / 2**ZW;
    * word arithmetic, in LSB = 2**-22: x * X0 rounded (0.71 LSB in norm, grown
      by K_N < 1.65 to 1.17), the relative error K_N / 2**23 of X0 itself
      (0.83 LSB), and the floor shifts of steps 1 .. N-1 (step 0 shifts by 0):
      under 1 LSB per component, so sqrt(2) LSB in norm, grown by at most
      K_N / K_2 < 1.042 in the later steps; together below (1.5 N + 1) LSB;
    * the rounding to Q2.14: half an output LSB, 2**-15.
    """
    return (math.atan(2.0 ** (1 - n_iter)) + (n_iter + 1) * math.pi / (1 << ZW)
            + (1.5 * n_iter + 1) * 2.0 ** -22 + 2.0 ** -15)


@lru_cache(maxsize=None)
def rotator_axis_sweep(n_iter: int) -> tuple[float, float]:
    """(peak, RMSE) of the component error against float64 over all phase codes
    with the unit axis vectors (1, 0) and (0, 1), both modes."""
    cfg = Config("rfold", n_iter=n_iter)
    errors = []
    for mode in (0, 1):
        for x, y in ((ONE, 0), (0, ONE)):
            u, v, sat_u, sat_v = park_int_vec(cfg, mode, ALL_PHASES, x, y)
            u_ref, v_ref = park_float_vec(mode, ALL_PHASES, x, y)
            assert not (sat_u.any() or sat_v.any())
            errors += [decode(u) - u_ref, decode(v) - v_ref]
    errors = np.concatenate(errors)
    return float(np.max(np.abs(errors))), float(np.sqrt(np.mean(errors ** 2)))


@pytest.mark.parametrize("n_iter", range(1, NMAX + 1))
def test_rotator_pre_stage(n_iter):
    """Gain removal by X0[N] and the exact quarter turns: (1, 0) and (0, 1) at
    the four axes in both modes, the most-negative inputs (negated after the
    scaling, in 25 bits, where 2 X0 fits) and the residual phase."""
    x0 = X0_JSON[n_iter]
    quarter_turns = [(x0, 0), (0, x0), (-x0, 0), (0, -x0)]     # (1, 0) turned k * 90 deg
    for k in range(4):
        assert rot_pre(1, k * QUARTER, ONE, 0, n_iter) == (*quarter_turns[k], 0)
        assert rot_pre(0, k * QUARTER, ONE, 0, n_iter) == (*quarter_turns[-k % 4], 0)
        assert rot_pre(1, k * QUARTER, 0, ONE, n_iter) == (*quarter_turns[(k + 1) % 4], 0)
    assert rot_pre(1, 2 * QUARTER, DATA_MIN, DATA_MIN, n_iter) == (2 * x0, 2 * x0, 0)
    assert rot_pre(1, QUARTER, DATA_MIN, 0, n_iter) == (0, -2 * x0, 0)
    assert rot_pre(1, 3 * QUARTER, 0, DATA_MIN, n_iter) == (-2 * x0, 0, 0)
    assert rot_pre(0, QUARTER, DATA_MIN, DATA_MIN, n_iter) == (-2 * x0, 2 * x0, 0)
    # The residue below the quadrant field, 2**(ZW-A) units per phase code.
    unit = 1 << (ZW - 16)
    assert rot_pre(1, 1, 0, 0, n_iter)[2] == unit
    assert rot_pre(1, QUARTER - 1, 0, 0, n_iter)[2] == (QUARTER - 1) * unit
    assert rot_pre(0, 1, 0, 0, n_iter)[2] == (QUARTER - 1) * unit      # -1 = 0xFFFF: q = 3
    assert rot_pre(0, QUARTER + 1, 0, 0, n_iter)[2] == (QUARTER - 1) * unit


@pytest.mark.parametrize("n_iter", [1, 6, 8, 14])
def test_rotator_gain_removal_on_every_input_code(n_iter):
    """x * X0[N] rounded once, half away from zero, for every 16-bit code.  X0[6]
    is even and the others odd, so exact ties occur at x = +-2**12 and +-2**13."""
    codes = np.arange(DATA_MIN, DATA_MAX + 1)
    product = codes * X0_JSON[n_iter]
    assert np.any(np.abs(product) % (1 << F) == 1 << (F - 1))          # ties present
    expected = np.sign(product) * ((np.abs(product) + (1 << (F - 1))) >> F)
    x, y, z = rot_pre_vec(1, 0, codes, codes[::-1], n_iter)
    assert np.array_equal(x, expected) and np.array_equal(y, expected[::-1]) and not z.any()
    assert [rot_pre(1, 0, int(c), 0, n_iter)[0] for c in codes[::97]] == expected[::97].tolist()


def test_rotator_forward_mode_negates_the_angle():
    """Forward turns by -theta, the A-bit negation of theta: at 0 and 0x8000 it
    is theta itself, so forward and inverse give the same integers there, and at
    every code forward(theta) equals inverse(-theta mod 2**16) bit for bit."""
    rng = np.random.default_rng(MANIFEST["seeds"]["random_regression"])
    x, y = rng.integers(DATA_MIN, DATA_MAX + 1, (2, PHASE_CODES))
    for n_iter in ROTATOR_N_IN_MANIFEST:
        for theta in (0, PHASE_CODES // 2):
            for vx, vy in [(ONE, 0), (0, -ONE), (DATA_MIN, DATA_MIN), (DATA_MAX, -7), (123, -4567)]:
                assert rot_pre(0, theta, vx, vy, n_iter) == rot_pre(1, theta, vx, vy, n_iter)
                assert park_rot(0, theta, vx, vy, n_iter) == park_rot(1, theta, vx, vy, n_iter)
        assert rot_pre(0, PHASE_CODES // 2, ONE, 0, n_iter) == (-X0_JSON[n_iter], 0, 0)
        forward = park_rot_vec(0, ALL_PHASES, x, y, n_iter)
        inverse = park_rot_vec(1, -ALL_PHASES % PHASE_CODES, x, y, n_iter)
        assert all(np.array_equal(a, b) for a, b in zip(forward, inverse))


def test_rotator_step_follows_the_contract_recurrence():
    """d = +1 at z = 0, floor (not truncating) shifts of negative words, and z
    books ATAN[i]; hand-computed values."""
    states = [(5, 9, 1, 0), (1000, -3, 0, 1), (-1001, 7, -5, 2), (-(1 << 23), 1 << 23, 0, 23)]
    expected = [
        (5 - 9, 9 + 5, 1 - ATAN_JSON[0]),
        (1000 + 2, -3 + 500, -ATAN_JSON[1]),            # z = 0 turns by +atan(1/2); -3 >> 1 = -2
        (-1001 + 1, 7 + 251, -5 + ATAN_JSON[2]),        # z < 0 turns back; -1001 >> 2 = -251
        (-(1 << 23) - 1, (1 << 23) - 1, -ATAN_JSON[23]),
    ]
    assert [rot_step(*s) for s in states] == expected
    for (x, y, z, i), want in zip(states, expected):
        got = rot_step_vec(np.array([x]), np.array([y]), np.array([z]), i)
        assert tuple(int(a[0]) for a in got) == want


def test_rotator_step_is_the_cordic_step():
    """The rotator's micro-rotation is the recurrence of section 3.5 on a wider
    word (DESIGN.md 9.2), written out twice in the RTL (rot_step, cordic_step)
    and in the models.  Both models agree on every state the CORDIC word
    holds, and each RTL copy is held bit-exact to its own model, so a change
    to one copy alone fails here or in the RTL regression."""
    rng = np.random.default_rng(MANIFEST["seeds"]["random_regression"])
    half = 1 << (XW - 2)         # |x|, |y|, |z| < 2**22: every result fits 24 bits
    edges = [-half, -half + 1, -1, 0, 1, half - 1]
    states = [(x, y, z) for x in edges for y in edges for z in edges]
    states += [tuple(row) for row in rng.integers(-half, half, (500, 3)).tolist()]
    for i in range(NMAX):
        for x, y, z in states:
            assert rot_step(x, y, z, i) == cordic_step(x, y, z, i), (x, y, z, i)


def test_rotator_post_stage():
    """Q3.22 -> Q2.14: one rounding, half away from zero, then the 16-bit clamp."""
    assert rot_post(128, -128) == (1, -1, False, False)              # +-0.5 output LSB
    assert rot_post(127, -127) == (0, 0, False, False)
    assert rot_post(383, -384) == (1, -2, False, False)              # 1.496, -1.5
    top, bottom = DATA_MAX << 8, DATA_MIN << 8
    assert rot_post(top + 127, bottom - 127) == (DATA_MAX, DATA_MIN, False, False)
    assert rot_post(top + 128, bottom - 128) == (DATA_MAX, DATA_MIN, True, True)   # 32767.5, -32768.5
    assert rot_post((1 << (RW - 1)) - 1, -(1 << (RW - 1))) == (DATA_MAX, DATA_MIN, True, True)
    rng = np.random.default_rng(MANIFEST["seeds"]["random_regression"])
    words = np.concatenate([np.arange(-1 << 12, 1 << 12), np.arange(top - 999, top + 999),
                            np.arange(bottom - 999, bottom + 999),
                            rng.integers(-(1 << (RW - 1)), 1 << (RW - 1), 20_000)])
    expected = [round_saturate_exact(Fraction(int(w), 1 << 8)) for w in words]
    u, v, sat_u, sat_v = rot_post_vec(words, words[::-1])
    assert list(zip(u.tolist(), sat_u.tolist())) == expected
    assert list(zip(v.tolist(), sat_v.tolist())) == expected[::-1]


def test_rotator_residual_phase_converges():
    """|z| <= ATAN[i] after step i for every start phase: the residual-angle
    term of rotator_error_bound.  z does not depend on the vector, and the 2**14
    residues below the quadrant field are all the start phases there are."""
    _, _, z = rot_pre_vec(1, np.arange(QUARTER), 0, 0, NMAX)
    zeros = np.zeros_like(z)
    for i in range(NMAX):
        _, _, z = rot_step_vec(zeros, zeros, z, i)
        assert np.abs(z).max() <= ATAN_JSON[i], i


@pytest.mark.parametrize("n_iter", sorted(PROTOTYPE_PEAK))
def test_rotator_accuracy_within_derived_bound(n_iter):
    """All phase codes with the unit axis vectors in both modes, and 100,000
    seeded unit-disk vectors, against float64, within rotator_error_bound(N).
    That bound is below the 0.01 p.u. target from N = 8 on."""
    bound = rotator_error_bound(n_iter)
    axis_peak, axis_rmse = rotator_axis_sweep(n_iter)
    rng = np.random.default_rng(MANIFEST["seeds"]["unit_disk"])
    n = 100_000
    x, y = unit_disk_codes(rng, n)
    mode, theta = rng.integers(0, 2, n), rng.integers(0, PHASE_CODES, n)
    u, v, sat_u, sat_v = park_int_vec(Config("rpipe", n_iter=n_iter), mode, theta, x, y)
    u_ref, v_ref = park_float_vec(mode, theta, x, y)
    assert not (sat_u.any() or sat_v.any())
    disk_peak = max(peak_error(u, u_ref), peak_error(v, v_ref))
    print(f"N={n_iter}: peak {axis_peak:.3e} (axes), {disk_peak:.3e} (disk), "
          f"RMSE {axis_rmse:.3e} (axes), bound {bound:.3e}")
    assert max(axis_peak, disk_peak) <= bound
    assert (bound < TARGET) == (n_iter >= 8)


def test_rotator_error_against_n_matches_the_prototype():
    """Peak error over all phase codes with the unit axis vectors: within 5 % of
    the prototype's figure at every N, falling by about 4 per two micro-rotations
    while the residual angle dominates."""
    peaks = {n: rotator_axis_sweep(n)[0] for n in PROTOTYPE_PEAK}
    for n, peak in peaks.items():
        assert peak == pytest.approx(PROTOTYPE_PEAK[n], rel=0.05), n
    for n in (6, 8, 10):
        assert 3.5 < peaks[n] / peaks[n + 2] < 4.5, n


@pytest.mark.parametrize("n_iter", ROTATOR_N_IN_MANIFEST)
def test_rotator_signs_on_the_axes(n_iter):
    """Section 2 at the four axes, both modes, both unit axis vectors, e.g. at
    +90 degrees forward maps (1, 0) to (0, -1) and inverse to (0, +1).  CORDIC
    axes are approximate: each component is within the bound of its exact value
    and has its sign.  The axis neighbours and other unit vectors are checked
    against float64 as for the baseline cores."""
    bound = rotator_error_bound(n_iter)
    cfg = Config("rpipe", n_iter=n_iter)
    for theta, (c, s) in zip(AXES, [(1, 0), (0, 1), (-1, 0), (0, -1)]):
        for x, y in ((1, 0), (0, 1)):
            exact = {0: (x * c + y * s, -x * s + y * c), 1: (x * c - y * s, x * s + y * c)}
            for mode in (0, 1):
                u, v, sat_u, sat_v = park_int(cfg, mode, theta, x * ONE, y * ONE)
                assert not (sat_u or sat_v)
                for code, want in zip((u, v), exact[mode]):
                    assert abs(decode(code) - want) <= bound, (mode, theta, x, y)
                    assert want == 0 or np.sign(code) == want, (mode, theta, x, y)
    for theta in KNOWN_PHASES:
        for mode in (0, 1):
            for x, y in KNOWN_VECTORS:
                u, v, _, _ = park_int(cfg, mode, theta, x, y)
                u_ref, v_ref = park_float(mode, theta, x, y)
                assert max(abs(decode(u) - u_ref), abs(decode(v) - v_ref)) <= bound, (theta, x, y)


def rotator_sample() -> np.ndarray:
    """Rows mode, theta, x, y: seeded full-range transactions plus every
    combination of extreme and small words at the axes, their neighbours and
    the diagonals, in both modes."""
    rng = np.random.default_rng(MANIFEST["seeds"]["random_regression"])
    n = 2000
    random = np.stack([rng.integers(0, 2, n), rng.integers(0, PHASE_CODES, n),
                       rng.integers(DATA_MIN, DATA_MAX + 1, n),
                       rng.integers(DATA_MIN, DATA_MAX + 1, n)])
    data = [DATA_MIN, DATA_MIN + 1, -ONE, -1, 0, 1, ONE, DATA_MAX]
    grid = np.array(np.meshgrid([0, 1], SATURATION_PHASES, data, data, indexing="ij")).reshape(4, -1)
    return np.concatenate([random, grid], axis=1)


@pytest.mark.parametrize("n_iter", sorted({1, *ROTATOR_N_IN_MANIFEST, NMAX}))
def test_rotator_scalar_equals_vectorised(n_iter):
    """Stage by stage (pre, every step, post) and through park_int / park_int_vec."""
    sample = rotator_sample()
    lanes = [tuple(map(int, args)) for args in sample.T]
    states = [rot_pre(*args, n_iter) for args in lanes]
    vec = rot_pre_vec(*sample, n_iter)
    assert np.array_equal(np.stack(vec), np.array(states).T)
    for i in range(n_iter):
        states = [rot_step(*state, i) for state in states]
        vec = rot_step_vec(*vec, i)
        assert np.array_equal(np.stack(vec), np.array(states).T), i
    out = np.array([rot_post(x, y) for x, y, _ in states]).T
    assert np.array_equal(np.stack(rot_post_vec(*vec[:2])), out)
    assert np.array_equal(np.stack(park_int_vec(Config("rfold", n_iter=n_iter), *sample)), out)
    scalar = [park_int(Config("rpipe", n_iter=n_iter), *args) for args in lanes]
    assert np.array_equal(np.array(scalar).T, out)


def test_one_family_and_precision_gives_identical_integers():
    """fold == pipe and rfold == rpipe at equal N_ITER, at every UNROLL: the
    schedule never changes a value (sections 9.1, 9.2).  The rotator is a
    different computation from the coefficient CORDIC at the same N."""
    rng = np.random.default_rng(MANIFEST["seeds"]["random_regression"])
    n = 5000
    args = (rng.integers(0, 2, n), rng.integers(0, PHASE_CODES, n),
            rng.integers(DATA_MIN, DATA_MAX + 1, n), rng.integers(DATA_MIN, DATA_MAX + 1, n))
    extra = [Config(arch, n_iter=14, unroll=u) for arch in ("fold", "rpipe") for u in (3, 5, 13)]
    groups: dict[tuple[str, int], list[Config]] = {}
    for cfg in ALL_CONFIGS + extra:
        groups.setdefault((cfg.family, cfg.precision), []).append(cfg)
    assert len(groups["rotator", 14]) == 2 + 8 + 3 and len(groups["cordic", 14]) == 2 + 8 + 3
    for members in groups.values():
        reference = np.stack(park_int_vec(members[0], *args))
        for cfg in members[1:]:
            assert np.array_equal(np.stack(park_int_vec(cfg, *args)), reference), cfg
    rotated, coefficients = (np.stack(park_int_vec(Config(arch, n_iter=14), *args))
                             for arch in ("rfold", "fold"))
    assert not np.array_equal(rotated, coefficients)


@pytest.mark.parametrize("n_iter", ROTATOR_N_IN_MANIFEST)
def test_rotator_saturation_at_the_rails(n_iter):
    """Extreme vectors (norm up to 2 sqrt 2) at every phase code, both modes.
    The angle and gain terms of rotator_error_bound (residual angle, ATAN and
    X0 rounding) grow in proportion to the norm, at most 2 sqrt 2; the
    word-arithmetic and rounding terms do not grow.  So each output lies within
    tol = 2 sqrt 2 * bound of the exact result clamped to [-2, 2 - 2**-14]
    (at N = 8 the worst case uses 99.4 % of it).  A result beyond a rail by
    more than tol is clamped to it and flagged, one inside by more than tol is
    not flagged, and a flag only comes with a rail code."""
    tol = 2 * math.sqrt(2) * rotator_error_bound(n_iter)
    x, y = np.array(SATURATION_VECTORS).T
    mode, theta = np.array([0, 1])[:, None, None], ALL_PHASES[None, :, None]
    u, v, sat_u, sat_v = park_rot_vec(mode, theta, x, y, n_iter)
    u_ref, v_ref = park_float_vec(mode, theta, x, y)
    lo, hi = decode(DATA_MIN), decode(DATA_MAX)
    for code, flag, ref in ((u, sat_u, u_ref), (v, sat_v, v_ref)):
        assert np.abs(decode(code) - np.clip(ref, lo, hi)).max() <= tol
        above, below = ref > hi + tol, ref < lo - tol
        assert above.any() and below.any()
        assert np.all(code[above] == DATA_MAX) and flag[above].all()
        assert np.all(code[below] == DATA_MIN) and flag[below].all()
        assert not flag[(ref > lo + tol) & (ref < hi - tol)].any()
        assert np.isin(code[flag], [DATA_MIN, DATA_MAX]).all()
    # 45 degrees on the corners: one component is 2 sqrt 2, far beyond a rail.
    assert park_rot(1, EIGHTH, DATA_MAX, DATA_MAX, n_iter)[1::2] == (DATA_MAX, True)
    assert park_rot(0, EIGHTH, DATA_MIN, DATA_MIN, n_iter)[::2] == (DATA_MIN, True)


@pytest.mark.parametrize("n_iter", ROTATOR_N_IN_MANIFEST)
def test_rotator_most_negative_inputs(n_iter):
    """-2.0 on either or both components at the axes, their neighbours and the
    diagonals, both modes: nothing wraps (the pre stage negates after scaling,
    in 25 bits), every output is the clamped exact result within tolerance, and
    -2.0 turned onto +2.0, one code above the largest word, ends at or just
    below the top rail, flagged only if it clamped."""
    tol = 2 * math.sqrt(2) * rotator_error_bound(n_iter)
    lo, hi = decode(DATA_MIN), decode(DATA_MAX)
    for theta in SATURATION_PHASES:
        for mode in (0, 1):
            for x, y in ((DATA_MIN, 0), (0, DATA_MIN), (DATA_MIN, DATA_MIN)):
                u, v, sat_u, sat_v = park_rot(mode, theta, x, y, n_iter)
                u_ref, v_ref = park_float(mode, theta, x, y)
                assert abs(decode(u) - min(max(u_ref, lo), hi)) <= tol, (mode, theta, x, y)
                assert abs(decode(v) - min(max(v_ref, lo), hi)) <= tol, (mode, theta, x, y)
    # Inverse at 180 degrees and forward at +90 degrees: -2.0 becomes +2.0.
    for mode, theta, x, y, k in ((1, 2 * QUARTER, DATA_MIN, 0, 0), (0, QUARTER, DATA_MIN, 0, 1),
                                 (1, QUARTER, 0, DATA_MIN, 0)):
        out = park_rot(mode, theta, x, y, n_iter)
        assert DATA_MAX - tol * ONE <= out[k] <= DATA_MAX and (out[k] == DATA_MAX or not out[k + 2])


# Inputs that drive each checked word to its extreme: the corners at the
# diagonals (norm 2 sqrt 2), residues of 2**13 and more (z0 >= 2**21) and
# x = -2**15 (largest |x * X0|).
WIDTH_PROBE = [(mode, theta, x, y) for mode in (0, 1) for theta in (EIGHTH, 3 * EIGHTH, 0x3000)
               for x, y in ((DATA_MIN, DATA_MIN), (DATA_MAX, DATA_MIN))]


@pytest.mark.parametrize("width, narrow, message", [
    ("RW", RW - 1, r"rotator [xy]"),           # the turned corners reach 0.707 * 2**24
    ("ZW", ZW - 2, r"rotator z0"),             # z0 reaches 2**22 - 2**8
    ("GAIN_PW", rotator.GAIN_PW - 3, r"[xy]\*X0"),   # |x * X0| reaches 1.2 * 2**36
])
def test_rotator_width_checks_fire(monkeypatch, width, narrow, message):
    """Each width claim is really checked: the probe passes at the contract
    widths and raises, in the scalar and the vectorised model, once the word is
    narrower than its values need."""
    mode, theta, x, y = np.array(WIDTH_PROBE).T
    for n_iter in (1, 14):
        park_rot_vec(mode, theta, x, y, n_iter)
        for args in WIDTH_PROBE:
            park_rot(*args, n_iter)
        with monkeypatch.context() as patch:
            patch.setattr(rotator, width, narrow)
            with pytest.raises(OverflowError, match=message):
                park_rot_vec(mode, theta, x, y, n_iter)
            with pytest.raises(OverflowError, match=message):
                for args in WIDTH_PROBE:
                    park_rot(*args, n_iter)


def test_rotator_step_overflows_exactly_past_25_bits():
    top = 1 << (RW - 2)
    assert rot_step(top, top - 1, 0, 0)[1] == (1 << (RW - 1)) - 1      # largest 25-bit word
    assert rot_step(-top, -top, 0, 0)[1] == -(1 << (RW - 1))           # smallest
    for x, y, what in ((top, top, "y"), (-top, -top - 1, "y"), (top, -top, "x")):
        with pytest.raises(OverflowError, match=f"rotator {what} after step 0"):
            rot_step(x, y, 0, 0)
        with pytest.raises(OverflowError, match=f"rotator {what} after step 0"):
            rot_step_vec(np.array([0, x]), np.array([0, y]), np.array([0, 0]), 0)


@pytest.mark.parametrize("n_iter", [1, 2, 3, 4, 8, 12, 14, 16, NMAX])
def test_rotator_words_fit_for_extreme_inputs(n_iter):
    """Every phase code in inverse mode (forward only negates the angle, so this
    covers every start phase) with the corner vectors of the largest norm,
    2 sqrt 2.  The stage functions raise on any word overflow; the peaks show
    the margins: the start words are at most 2 X0[N] (below 1.22 * 2**22 from
    N = 4 on, sqrt(2) * 2**22 at N = 1), |x|, |y| stay below 0.7072 * 2**24 (the
    norm 2 sqrt 2 in Q3.22, so all 25 bits are needed), |z| below 2**22 and
    |x * X0| below 2**37 (38 of the 40 product bits)."""
    x_in, y_in = np.array(CORNERS).T
    x, y, z = rot_pre_vec(1, ALL_PHASES[:, None], x_in, y_in, n_iter)
    x0 = X0_JSON[n_iter]
    peak_start = max(np.abs(x).max(), np.abs(y).max())
    assert peak_start == 2 * x0 < 1.42 * (1 << 22)
    assert n_iter < 4 or peak_start < 1.22 * (1 << 22)
    peak_xy, peak_z = peak_start, np.abs(z).max()
    for i in range(n_iter):
        x, y, z = rot_step_vec(x, y, z, i)
        peak_xy = max(peak_xy, np.abs(x).max(), np.abs(y).max())
        peak_z = max(peak_z, np.abs(z).max())
    print(f"N={n_iter}: max|x0|,|y0| = {peak_start}, max|x|,|y| = {peak_xy} "
          f"({peak_xy / (1 << (RW - 1)):.5f} * 2**24, limit {(1 << (RW - 1)) - 1}), "
          f"max|z| = {peak_z} (limit {(1 << (ZW - 1)) - 1}), max|x*X0| = {(1 << 15) * x0}")
    assert (1 << (RW - 2)) < peak_xy < 0.7072 * (1 << (RW - 1))
    assert peak_z < 1 << (ZW - 2)
    assert (1 << 15) * x0 < 1 << (rotator.GAIN_PW - 3)
