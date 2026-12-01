"""Word length against error: a model study, not an RTL measurement.

docs/DESIGN.md section 3 fixes three word lengths: the coefficient word Q2.16
(``CF = 16`` fractional bits: ROM entries, the CORDIC result and the
multiplier operand), the CORDIC's internal x/y word Q2.22 (``XF = 22``) and
the rotator's word Q3.22 (``RF = 22``).  This module asks what those choices
buy.  It holds a parameterised copy of the integer arithmetic of
``parkfx`` in which each of the three is a free parameter, and sweeps one at
a time with the others at their contract value, at N = 14 micro-rotations
and a 256-interval ROM:

* coefficient fraction bits, for lut256 and fold14: ROM words
  round(sin * 2**cf), the CORDIC result rounded from its internal word to cf
  bits, and the datapath product sum rounded by cf bits to Q2.14;
* CORDIC internal fraction bits, for fold14: X0 = round(2**xf / K_N), the
  micro-rotations and their floor shifts on xf fractional bits, then the
  result rounded to cf = 16 bits;
* rotator fraction bits, for rfold14: X0 = round(2**rf / K_N), the scaled
  inputs rounded to rf bits, the micro-rotations on rf bits, then the result
  rounded to Q2.14.

The residual phase (24 bits per turn), the arctangent table, the data words
and the output rounding stay as in the contract.  Integer words are Python
ints in NumPy int64, so no word wraps; the contract's integer bits are
enough at its own fraction bits (``parkfx`` checks that), and the study does
not ask how many integer bits a narrower or wider word needs.

At the contract's word lengths the copy reproduces ``parkfx.park_int_vec``,
the model the RTL matches bit for bit: :func:`validate` checks it on every
stimulus set of the study before any row is written, and
``tests/test_accuracy_extensions.py`` on more configurations.

Each point is measured on the model over the stimulus sets of the RTL
experiment: the axis sweep, the seeded unit-disk vectors and an aimed set
built for that point's own arithmetic (``accuracy_aimed.aimed_along``).  The
**floor** of a sweep is its smallest peak; the **knee** is the smallest word
length from which on every peak lies within half an output LSB (2**-15 p.u.)
of the floor: beyond it, extra bits move the peak by less than the output's
own rounding.  Past the knee the peak still moves by a fraction of that, up
and down, because the aimed set of each point is built for its own
arithmetic and the final rounding falls differently; the floor is therefore
the smallest peak, not the peak at the widest word.
"""
from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass

import numpy as np

from parkfx import Config, park_float_vec, park_int_vec
from parkfx.constants import atan_table, cordic_gain
from parkfx.fixed import A, CF, F, PHASE_CODES, RF, W, XF, ZW, round_half_away

from experiments.accuracy_aimed import (AIM_ROWS, aimed_along, aimed_stimulus,
                                        coefficient_error, rotator_coefficient_error)
from experiments.accuracy_bounds import E_OUT
from experiments.accuracy_metrics import SCALE, e
from experiments.accuracy_stimulus import Stimulus, axis_sweep, unit_disk

QUADRANT_BITS = A - 2
CODE_MIN, CODE_MAX = -(1 << (W - 1)), (1 << (W - 1)) - 1
STUDY_N_ITER = 14
STUDY_LUT_BITS = 8
FLOAT_TOLERANCE = 1e-12        # relative: equal peaks evaluated along different float paths


@dataclass(frozen=True)
class Words:
    """The three swept fraction-bit counts; the defaults are the contract's."""
    cf: int = CF          # coefficient word (ROM, CORDIC result, multiplier operand)
    xf: int = XF          # CORDIC internal x/y word
    rf: int = RF          # rotator x/y word


CONTRACT = Words()


@dataclass(frozen=True)
class Sweep:
    """One series: a configuration and the field of :class:`Words` it varies."""
    study: str            # short key, the CSV's ``study`` column
    title: str            # what is swept, for the figure and README
    config: str
    field: str            # cf, xf or rf
    bits: tuple[int, ...]


SWEEPS = (
    Sweep("coefficient", "coefficient fraction bits (Q2.cf)", f"lut{1 << STUDY_LUT_BITS}", "cf",
          tuple(range(8, 23))),
    Sweep("coefficient", "coefficient fraction bits (Q2.cf)", f"fold{STUDY_N_ITER}", "cf",
          tuple(range(8, 23))),
    Sweep("cordic_internal", "CORDIC internal fraction bits (Q2.xf)", f"fold{STUDY_N_ITER}", "xf",
          tuple(range(12, 29))),
    Sweep("rotator_word", "rotator word fraction bits (Q3.rf)", f"rfold{STUDY_N_ITER}", "rf",
          tuple(range(12, 29))),
)

COLUMNS = [
    "study", "title", "config", "arch", "parameter", "bits", "contract_bits", "is_contract",
    "coef_frac_bits", "cordic_frac_bits", "rotator_frac_bits", "peak_axis_sweep_pu",
    "peak_unit_disk_pu", "peak_aimed_pu", "peak_combined_pu", "rmse_unit_disk_pu",
    "meets_target", "floor_pu", "above_floor_half_lsb", "knee_bits", "is_knee",
    "contract_bits_beyond_knee", "matches_contract_model", "source"]
SOURCE = "integer model (experiments/accuracy_wordlength.py), not RTL"   # every row


# --------------------------------------------------------------------------
# The parameterised arithmetic
# --------------------------------------------------------------------------

def shift_round(v: np.ndarray, sh: int) -> np.ndarray:
    """Drop ``sh`` fractional bits rounding half away from zero (``rha``); no
    rounding at ``sh = 0``; an exact left shift for ``sh < 0``."""
    if sh > 0:
        return (v + (1 << (sh - 1)) - (v < 0)) >> sh
    return v if sh == 0 else v << -sh


def sin_rom(lut_bits: int, cf: int) -> np.ndarray:
    """``round(sin(pi k / 2**(M+1)) * 2**cf)``, k = 0 .. 2**M, ties away from zero."""
    n = 1 << lut_bits
    return np.array([round_half_away(math.sin(math.pi * k / (2 * n)) * (1 << cf))
                     for k in range(n + 1)], dtype=np.int64)


def start_value(n_iter: int, frac_bits: int) -> int:
    """X0 = round(2**frac_bits / K_N)."""
    return round_half_away((1 << frac_bits) / cordic_gain(n_iter))


def lut_coefficients(theta: np.ndarray, lut_bits: int, words: Words) -> tuple[np.ndarray, np.ndarray]:
    rom = sin_rom(lut_bits, words.cf)
    g = theta >> (QUADRANT_BITS - lut_bits)
    q, i = g >> lut_bits, g & ((1 << lut_bits) - 1)
    a, b = rom[i], rom[(1 << lut_bits) - i]
    return np.choose(q, [b, -a, -b, a]), np.choose(q, [a, b, -a, -b])


def micro_rotations(x: np.ndarray, y: np.ndarray, z: np.ndarray,
                    n_iter: int) -> tuple[np.ndarray, np.ndarray]:
    """The recurrence of docs/DESIGN.md 3.5 / 9.2 on words of any fraction."""
    for i, a in enumerate(atan_table()[:n_iter]):
        d = np.where(z >= 0, 1, -1)
        x, y, z = x - d * (y >> i), y + d * (x >> i), z - d * a
    return x, y


def cordic_coefficients(theta: np.ndarray, n_iter: int,
                        words: Words) -> tuple[np.ndarray, np.ndarray]:
    q = theta >> QUADRANT_BITS
    z = (theta & ((1 << QUADRANT_BITS) - 1)) << (ZW - A)
    x = np.full(theta.shape, start_value(n_iter, words.xf), dtype=np.int64)
    x, y = micro_rotations(x, np.zeros_like(x), z, n_iter)
    xr, yr = shift_round(x, words.xf - words.cf), shift_round(y, words.xf - words.cf)
    return np.choose(q, [xr, -yr, -xr, yr]), np.choose(q, [yr, xr, -yr, -xr])


def coefficients(cfg: Config, theta: np.ndarray, words: Words) -> tuple[np.ndarray, np.ndarray]:
    if cfg.family == "lut":
        return lut_coefficients(theta, cfg.lut_bits, words)
    return cordic_coefficients(theta, cfg.n_iter, words)


def datapath(mode, x, y, c, s, words: Words) -> tuple[np.ndarray, np.ndarray]:
    """Exact products and sums, one rounding by cf bits to Q2.14, then saturation."""
    inverse = mode == 1
    su = np.where(inverse, x * c - y * s, x * c + y * s)
    sv = np.where(inverse, x * s + y * c, y * c - x * s)
    return (np.clip(shift_round(su, words.cf), CODE_MIN, CODE_MAX),
            np.clip(shift_round(sv, words.cf), CODE_MIN, CODE_MAX))


def rotator(mode, theta, x, y, n_iter: int, words: Words) -> tuple[np.ndarray, np.ndarray]:
    """docs/DESIGN.md 9.2 with the rotator word at rf fractional bits."""
    phi = np.where(mode == 1, theta, -theta & (PHASE_CODES - 1))
    q = phi >> QUADRANT_BITS
    z = (phi & ((1 << QUADRANT_BITS) - 1)) << (ZW - A)
    x0 = start_value(n_iter, words.rf)
    xs, ys = shift_round(x * x0, F), shift_round(y * x0, F)
    xr, yr = micro_rotations(np.choose(q, [xs, -ys, -xs, ys]), np.choose(q, [ys, xs, -ys, -xs]),
                             z, n_iter)
    return (np.clip(shift_round(xr, words.rf - F), CODE_MIN, CODE_MAX),
            np.clip(shift_round(yr, words.rf - F), CODE_MIN, CODE_MAX))


def outputs(cfg: Config, words: Words, stim: Stimulus) -> tuple[np.ndarray, np.ndarray]:
    """Output codes (u, v) of ``stim`` for ``cfg`` with ``words``."""
    if cfg.family == "rotator":
        return rotator(stim.mode, stim.theta, stim.x, stim.y, cfg.n_iter, words)
    c, s = coefficients(cfg, stim.theta, words)
    return datapath(stim.mode, stim.x, stim.y, c, s, words)


def aimed(cfg: Config, words: Words) -> Stimulus:
    """The aimed set of ``accuracy_aimed`` for this point's arithmetic."""
    theta = np.arange(PHASE_CODES)
    if cfg.family == "rotator":
        gain = cordic_gain(cfg.n_iter) * start_value(cfg.n_iter, words.rf) / (1 << words.rf)
        errors = {m: rotator_coefficient_error(theta, m, cfg.n_iter, gain) for m in (0, 1)}

        def evaluate(m, x, y):
            return rotator(m, theta, x, y, cfg.n_iter, words)
    else:
        c, s = coefficients(cfg, theta, words)
        scaled = (c * 2.0 ** (CF - words.cf), s * 2.0 ** (CF - words.cf))   # to the Q2.16 scale
        errors = {m: coefficient_error(*scaled, theta) for m in (0, 1)}

        def evaluate(m, x, y):
            return datapath(m, x, y, c, s, words)
    return aimed_stimulus(theta, [aimed_along(theta, *errors[m], m, comp, evaluate)
                                  for m, comp in AIM_ROWS])


# --------------------------------------------------------------------------
# Validation and the sweep
# --------------------------------------------------------------------------

def validate(cfg: Config, sets: list[Stimulus]) -> None:
    """Raise unless the copy at the contract's word lengths reproduces
    ``parkfx.park_int_vec`` on every set, code for code."""
    for stim in sets:
        ref = park_int_vec(cfg, stim.mode, stim.theta, stim.x, stim.y)[:2]
        got = outputs(cfg, CONTRACT, stim)
        if not all(np.array_equal(a, b) for a, b in zip(ref, got)):
            raise AssertionError(f"word-length model differs from parkfx for {cfg.name} on "
                                 f"{stim.name}")


def peak_rmse(cfg: Config, words: Words, stim: Stimulus) -> tuple[float, float]:
    u, v = outputs(cfg, words, stim)
    fu, fv = park_float_vec(stim.mode, stim.theta, stim.x, stim.y)
    err = np.concatenate([u / SCALE - fu, v / SCALE - fv])
    return float(np.max(np.abs(err))), float(np.sqrt(np.mean(err * err)))


def point_row(sweep: Sweep, bits: int, shared: list[Stimulus], target: float) -> dict:
    """Peaks of one word length; the contract point is validated first."""
    cfg = Config.from_name(sweep.config)
    words = dataclasses.replace(CONTRACT, **{sweep.field: bits})
    sets = [*shared, aimed(cfg, words)]
    contract = words == CONTRACT
    if contract:
        validate(cfg, sets)
    (pa, _), (pd, rd), (pm, _) = (peak_rmse(cfg, words, s) for s in sets)
    peak = max(pa, pd, pm)
    return {"study": sweep.study, "title": sweep.title, "config": cfg.name, "arch": cfg.arch,
            "parameter": sweep.field, "bits": bits,
            "contract_bits": getattr(CONTRACT, sweep.field), "is_contract": "yes" if contract else "no",
            "coef_frac_bits": words.cf, "cordic_frac_bits": words.xf if cfg.family == "cordic" else "",
            "rotator_frac_bits": words.rf if cfg.family == "rotator" else "",
            "peak_axis_sweep_pu": e(pa), "peak_unit_disk_pu": e(pd), "peak_aimed_pu": e(pm),
            "peak_combined_pu": e(peak), "rmse_unit_disk_pu": e(rd),
            "meets_target": "pass" if peak <= target else "fail",
            "matches_contract_model": "yes" if contract else "", "source": SOURCE}


def knee_bits(bits: list[int], peaks: list[float]) -> int:
    """The smallest word length from which on every peak lies within 2**-15 p.u.
    (half an output LSB) of the smallest peak."""
    floor = min(peaks)
    within = [p - floor <= E_OUT * (1 + FLOAT_TOLERANCE) for p in peaks]
    return next(b for k, b in enumerate(bits) if all(within[k:]))


def knee_fields(rows: list[dict]) -> None:
    """Add the floor and the knee to the rows of one sweep."""
    peaks = [float(r["peak_combined_pu"]) for r in rows]
    floor = min(peaks)
    knee = knee_bits([r["bits"] for r in rows], peaks)
    contract = rows[0]["contract_bits"]
    for r, p in zip(rows, peaks):
        r.update({"floor_pu": e(floor), "above_floor_half_lsb": f"{(p - floor) / E_OUT:.3f}",
                  "knee_bits": knee, "is_knee": "yes" if r["bits"] == knee else "no",
                  "contract_bits_beyond_knee": contract - knee})


def sweep_rows(seed: int, target: float, sweeps: tuple[Sweep, ...] = SWEEPS) -> list[dict]:
    """Every point of every sweep, in sweep order."""
    shared = [axis_sweep(), unit_disk(seed)]
    out = []
    for sweep in sweeps:
        rows = [point_row(sweep, bits, shared, target) for bits in sweep.bits]
        if not any(r["is_contract"] == "yes" for r in rows):
            raise ValueError(f"sweep {sweep.study}/{sweep.config} misses the contract point")
        knee_fields(rows)
        out += rows
    return out
