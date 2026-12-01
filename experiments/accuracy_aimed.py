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

The rotator cores (docs/DESIGN.md 9.2) have no coefficient words, but their
output before the final rounding is linear in the input up to the rounding
inside the recurrence:

    x_N 2**-22 = G_N R(phi_eff) v + K_N R(phi_eff) delta + e_dp

with G_N = K_N X0[N] 2**-22, phi_eff the angle the micro-rotations turn,
|delta| <= sqrt(2) 2**-23 the rounding of the scaled inputs and e_dp the
floor shifts (``accuracy_bounds.rotator_scaling_error``,
``rotator_shift_error``).  G_N R(phi_eff) is a Park matrix with the
*effective* coefficients (G_N cos phi_eff, -+G_N sin phi_eff), which depend on
the mode because forward mode turns by -theta.  The aimed set and the
computed bound use them like the engine's coefficients; the computed bound
adds the two derived word-arithmetic terms, so for the rotator it is part
enumeration (the linear term, every phase code and mode) and part derivation.

The aimed set is a search guided by that linear model, not an exhaustive one:
it can miss the worst input by part of an output LSB (the rounding inside the
recurrence and the final rounding are not in the model), which the computed
bound covers.  Two configurations compared with each other must also run the
same vectors.  Both reasons give the cross-family set ``aimed_cross``: a
coefficient CORDIC (fold, pipe) and a rotator (rfold, rpipe) with the same N
each also run the other family's aimed set (:func:`cross_set`), so the two
families at equal N are measured on identical stimulus.
"""
from __future__ import annotations

from typing import Callable

import numpy as np

from parkfx import Config, park_float_vec, park_int_vec, trig_int_vec
from parkfx.constants import cordic_gain, cordic_x0
from parkfx.datapath import park_dp_vec
from parkfx.fixed import CF, PHASE_CODES, RF

from experiments.accuracy_bounds import (E_OUT, rotator_effective_angle, rotator_scaling_error,
                                         rotator_shift_error)
from experiments.accuracy_diagnosis import rotate
from experiments.accuracy_metrics import SCALE
from experiments.accuracy_stimulus import ONE, Stimulus, joined, stimulus_sha256

AIMED = "aimed"                            # stimulus set name
CROSS = "aimed_cross"                      # the other CORDIC family's aimed set at equal N
COUNTERPART = {"cordic": "rotator", "rotator": "cordic"}   # Config.family -> the other one
AIM_RADII = 16                             # candidate radii ONE, ONE - 1, ..., ONE - 15 codes
AIM_ROWS = ((0, 0), (0, 1), (1, 0), (1, 1))  # (mode, output component: 0 = u, 1 = v)


def coefficient_error(c: np.ndarray, s: np.ndarray,
                      theta: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(dc, ds) in p.u.: Q2.16 coefficients minus the exact cosine and sine of ``theta``."""
    angle = 2.0 * np.pi * theta / PHASE_CODES
    return c / (1 << CF) - np.cos(angle), s / (1 << CF) - np.sin(angle)


# Evaluates the integer outputs (u, v) of (mode, x, y) arrays at the set's phase codes.
Evaluate = Callable[[np.ndarray, np.ndarray, np.ndarray], tuple[np.ndarray, np.ndarray]]


def rotator_coefficient_error(theta: np.ndarray, mode: int, n_iter: int,
                              gain: float) -> tuple[np.ndarray, np.ndarray]:
    """(dc, ds) of the rotator's effective Park coefficients (G cos phi_eff,
    -+G sin phi_eff) against the exact cosine and sine of ``theta``."""
    turn = rotator_effective_angle(theta, mode, n_iter)
    angle = 2.0 * np.pi * theta / PHASE_CODES
    sign = 1.0 if mode == 1 else -1.0
    return gain * np.cos(turn) - np.cos(angle), sign * gain * np.sin(turn) - np.sin(angle)


def rotator_gain(n_iter: int, x0: int | None = None, frac_bits: int = RF) -> float:
    """G_N = K_N X0 2**-frac_bits: the gain left after the start scaling."""
    return cordic_gain(n_iter) * (cordic_x0(n_iter) if x0 is None else x0) / (1 << frac_bits)


def computed_bound(cfg: Config) -> float:
    """No input of norm <= 1 errs more than this (p.u.).

    Coefficient cores: max |(dc, ds)| over every phase code + 2**-15.  Rotator:
    max |(dc, ds)| of its effective coefficients over every phase code and both
    modes, plus the derived bounds of the input-scaling rounding and the floor
    shifts, + 2**-15.
    """
    theta = np.arange(PHASE_CODES)
    if cfg.has_datapath:
        dc, ds = coefficient_error(*trig_int_vec(cfg, theta), theta)
        return float(np.max(np.hypot(dc, ds))) + E_OUT
    gain = rotator_gain(cfg.n_iter)
    linear = max(float(np.max(np.hypot(*rotator_coefficient_error(theta, mode, cfg.n_iter, gain))))
                 for mode in (0, 1))
    return (linear + rotator_scaling_error(cfg.n_iter) + rotator_shift_error(cfg.n_iter)
            + E_OUT)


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


def aimed_along(theta: np.ndarray, dc: np.ndarray, ds: np.ndarray, mode: int, component: int,
                evaluate: Evaluate) -> tuple[np.ndarray, np.ndarray]:
    """Per phase code, the candidate along that output's row of the coefficient
    error ``(dc, ds)`` with the largest error of ``component`` (the first such
    radius on a tie); along (1, 0) where the row is 0."""
    ex, ey = row_error(mode, component, dc, ds)
    norm = np.hypot(ex, ey)
    safe = np.where(norm > 0, norm, 1.0)
    ux, uy = np.where(norm > 0, ex / safe, 1.0), np.where(norm > 0, ey / safe, 0.0)
    modes = np.full(theta.shape, mode)
    best = np.full(theta.shape, -1.0)
    bx, by = np.zeros(theta.shape, np.int64), np.zeros(theta.shape, np.int64)
    for k in range(AIM_RADII):
        x, y = candidate(ux, uy, ONE - k)
        out = evaluate(modes, x, y)[component]
        err = np.abs(out / SCALE - park_float_vec(modes, theta, x, y)[component])
        better = err > best
        best = np.where(better, err, best)
        bx, by = np.where(better, x, bx), np.where(better, y, by)
    return bx, by


def aimed_vectors(theta: np.ndarray, c: np.ndarray, s: np.ndarray, mode: int,
                  component: int) -> tuple[np.ndarray, np.ndarray]:
    """:func:`aimed_along` for a coefficient core; ``c, s``: the engine's
    coefficients at ``theta``."""
    return aimed_along(theta, *coefficient_error(c, s, theta), mode, component,
                       lambda m, x, y: park_dp_vec(m, x, y, c, s)[:2])


def aimed_stimulus(theta: np.ndarray, vectors: list[tuple[np.ndarray, np.ndarray]]) -> Stimulus:
    """The aimed set from one (x, y) pair per ``AIM_ROWS`` entry, phase-major."""
    xs, ys = zip(*vectors)
    modes = np.array([mode for mode, _ in AIM_ROWS], dtype=np.int64)
    return Stimulus(AIMED, np.tile(modes, len(theta)), np.repeat(theta, len(AIM_ROWS)),
                    np.stack(xs, axis=1).ravel(), np.stack(ys, axis=1).ravel())


def aimed_set(cfg: Config) -> Stimulus:
    """Every phase code with one aimed vector per ``AIM_ROWS`` entry, phase-major."""
    theta = np.arange(PHASE_CODES)
    if cfg.has_datapath:
        c, s = trig_int_vec(cfg, theta)
        return aimed_stimulus(theta, [aimed_vectors(theta, c, s, mode, comp)
                                      for mode, comp in AIM_ROWS])
    gain = rotator_gain(cfg.n_iter)
    errors = {mode: rotator_coefficient_error(theta, mode, cfg.n_iter, gain) for mode in (0, 1)}
    evaluate: Evaluate = lambda m, x, y: park_int_vec(cfg, m, theta, x, y)[:2]  # noqa: E731
    return aimed_stimulus(theta, [aimed_along(theta, *errors[mode], mode, comp, evaluate)
                                  for mode, comp in AIM_ROWS])


def describe_aimed() -> str:
    """One-line definition of the aimed set, for the run record and the README."""
    return (f"per configuration: for each of the {PHASE_CODES} phase codes, each mode and each "
            "output component, the integer vector of norm <= 1 along that output's "
            "coefficient-error row (a rotator: the error row of its effective coefficients "
            "G_N cos phi_eff, -+G_N sin phi_eff) that gives it the largest error among "
            f"{AIM_RADII} radii ({ONE} down to {ONE - AIM_RADII + 1} codes), chosen with the "
            f"integer model: {PHASE_CODES * len(AIM_ROWS)} transactions, different for every "
            "configuration by construction")


def counterparts(cfg: Config, configs: list[Config]) -> list[Config]:
    """The configurations of the other CORDIC arithmetic family (coefficient
    CORDIC <-> rotator) with the same N among ``configs``."""
    other = COUNTERPART.get(cfg.family)
    return [c for c in configs if c.family == other and c.n_iter == cfg.n_iter]


def cross_set(cfg: Config, configs: list[Config], aimed: dict[str, Stimulus]) -> Stimulus | None:
    """The aimed sets (``aimed``: config name -> set) of the counterparts of ``cfg``
    among ``configs``, each distinct set once, as one set named ``CROSS``; None
    when ``cfg`` has no counterpart.  The folded and pipelined forms of one family
    compute the same values, so their aimed sets are one set."""
    distinct: dict[str, Stimulus] = {}
    for other in counterparts(cfg, configs):
        distinct.setdefault(stimulus_sha256(aimed[other.name]), aimed[other.name])
    return joined(CROSS, list(distinct.values())) if distinct else None


def describe_cross() -> str:
    """One-line definition of the cross-family set, for the run record and the README."""
    return ("per coefficient CORDIC (fold, pipe) or rotator (rfold, rpipe) configuration that has "
            "a configuration of the other family at the same N: the other family's `aimed` set "
            "(each distinct set once; fold and pipe, rfold and rpipe have the same one), "
            f"{PHASE_CODES * len(AIM_ROWS)} transactions; so both families at equal N run "
            "identical vectors")
