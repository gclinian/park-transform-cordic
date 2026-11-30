"""The aimed set: inputs of norm <= 1 steered at the largest error of every output.

The error of one output component is linear in the input plus one rounding:

    error = (x, y) . d + r,    |r| <= 2**-15

where ``d`` is that output's row of the coefficient error (the engine's Q2.16
coefficients minus the exact cosine and sine, arranged as in the Park matrix)
and ``r`` the single rounding of the exact product sum to Q2.14 (docs/DESIGN.md
3.2, ``parkfx.datapath``).  Over the unit disk the first term peaks at |d|,
with the input along d, and every row of the Park matrix has |d| = |(dc, ds)|.
Hence

    computed bound = max over all phase codes of |(dc, ds)| + 2**-15

bounds the error of *every* input of norm <= 1.  It is computed from the
integer model's coefficients, not from a formula of docs/related_work.md, and
it is labelled "computed" wherever it appears.

The axis sweep and the unit-disk vectors seldom point along d, so their peak
can fall short of the worst input.  The aimed set closes that gap: for every
phase code, mode and output component it holds the input along d that, among
``AIM_RADII`` candidate radii, gives that component the largest error in the
integer model (``trig_int_vec`` then ``park_dp_vec``, which is ``park_int_vec``
with the coefficients computed once; bit-exact with the RTL).  The candidates
differ only in how the final rounding falls.  The set therefore depends on the configuration; the RTL
then runs it like every other set.
"""
from __future__ import annotations

import numpy as np

from parkfx import Config, park_float_vec, trig_int_vec
from parkfx.datapath import park_dp_vec
from parkfx.fixed import CF, PHASE_CODES

from experiments.accuracy_bounds import E_OUT
from experiments.accuracy_diagnosis import rotate
from experiments.accuracy_metrics import SCALE
from experiments.accuracy_stimulus import ONE, Stimulus

AIMED = "aimed"                            # stimulus set name
AIM_RADII = 16                             # candidate radii ONE, ONE - 1, ..., ONE - 15 codes
AIM_ROWS = ((0, 0), (0, 1), (1, 0), (1, 1))  # (mode, output component: 0 = u, 1 = v)


def coefficient_error(c: np.ndarray, s: np.ndarray,
                      theta: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(dc, ds) in p.u.: Q2.16 coefficients minus the exact cosine and sine of ``theta``."""
    angle = 2.0 * np.pi * theta / PHASE_CODES
    return c / (1 << CF) - np.cos(angle), s / (1 << CF) - np.sin(angle)


def computed_bound(cfg: Config) -> float:
    """max |(dc, ds)| over every phase code + 2**-15: no input of norm <= 1 errs more."""
    theta = np.arange(PHASE_CODES)
    dc, ds = coefficient_error(*trig_int_vec(cfg, theta), theta)
    return float(np.max(np.hypot(dc, ds))) + E_OUT


def row_error(mode: int, component: int, dc: np.ndarray,
              ds: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The coefficient-error row d of one output: its response to (1, 0) and to (0, 1)."""
    return rotate(mode, ONE, 0, dc, ds)[component], rotate(mode, 0, ONE, dc, ds)[component]


def candidate(ux: np.ndarray, uy: np.ndarray, radius: int) -> tuple[np.ndarray, np.ndarray]:
    """Integer vectors nearest to ``radius`` * (ux, uy), truncated towards zero
    where rounding would leave the unit disk."""
    x, y = np.rint(radius * ux), np.rint(radius * uy)
    outside = x * x + y * y > ONE * ONE
    x = np.where(outside, np.trunc(radius * ux), x)
    y = np.where(outside, np.trunc(radius * uy), y)
    return x.astype(np.int64), y.astype(np.int64)


def aimed_vectors(theta: np.ndarray, c: np.ndarray, s: np.ndarray, mode: int,
                  component: int) -> tuple[np.ndarray, np.ndarray]:
    """Per phase code, the candidate along d with the largest error of ``component``
    (the first such radius on a tie); along (1, 0) where d = 0.  ``c, s``: the
    engine's coefficients at ``theta``."""
    ex, ey = row_error(mode, component, *coefficient_error(c, s, theta))
    norm = np.hypot(ex, ey)
    safe = np.where(norm > 0, norm, 1.0)
    ux, uy = np.where(norm > 0, ex / safe, 1.0), np.where(norm > 0, ey / safe, 0.0)
    modes = np.full(theta.shape, mode)
    best = np.full(theta.shape, -1.0)
    bx, by = np.zeros(theta.shape, np.int64), np.zeros(theta.shape, np.int64)
    for k in range(AIM_RADII):
        x, y = candidate(ux, uy, ONE - k)
        out = park_dp_vec(modes, x, y, c, s)[component]
        err = np.abs(out / SCALE - park_float_vec(modes, theta, x, y)[component])
        better = err > best
        best = np.where(better, err, best)
        bx, by = np.where(better, x, bx), np.where(better, y, by)
    return bx, by


def aimed_set(cfg: Config) -> Stimulus:
    """Every phase code with one aimed vector per ``AIM_ROWS`` entry, phase-major."""
    theta = np.arange(PHASE_CODES)
    c, s = trig_int_vec(cfg, theta)
    xs, ys = zip(*(aimed_vectors(theta, c, s, mode, comp) for mode, comp in AIM_ROWS))
    modes = np.array([mode for mode, _ in AIM_ROWS], dtype=np.int64)
    return Stimulus(AIMED, np.tile(modes, PHASE_CODES), np.repeat(theta, len(AIM_ROWS)),
                    np.stack(xs, axis=1).ravel(), np.stack(ys, axis=1).ravel())


def describe_aimed() -> str:
    """One-line definition of the aimed set, for the run record and the README."""
    return (f"per configuration: for each of the {PHASE_CODES} phase codes, each mode and each "
            "output component, the integer vector of norm <= 1 along that output's "
            "coefficient-error row that gives it the largest error among "
            f"{AIM_RADII} radii ({ONE} down to {ONE - AIM_RADII + 1} codes), chosen with the "
            f"integer model: {PHASE_CODES * len(AIM_ROWS)} transactions, different for every "
            "configuration by construction")
