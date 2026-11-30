"""Predicted bounds on the peak component error (docs/related_work.md section 3).

The formulas are those of related_work.md sections 3.2 (CORDIC) and 3.3
(LUT), evaluated on the design constants of ``parkfx.constants`` and the
formats of ``parkfx.fixed``; nothing here is fitted to a measurement.

* ``ub`` bounds the peak absolute component error of any input of norm <= 1.
* ``lb`` bounds from below the peak over the unit-axis sweep (all phase
  codes, unit axis vectors); 0 when the derivation gives no positive bound.

A derivation belongs to a trigonometric engine, not to a configuration name:
``ENGINE_OF_ARCH`` says which engine each architecture code uses.  An
architecture missing from it gets no prediction.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from parkfx import Config
from parkfx.constants import atan_table, cordic_gain, cordic_x0
from parkfx.fixed import A, CF, F, PHASE_CODES, XF, ZW

ENGINE_OF_ARCH = {"lut": "lut", "fold": "cordic", "pipe": "cordic"}
DERIVATION = {"lut": "related_work.md 3.3", "cordic": "related_work.md 3.2"}

QUADRANT_BITS = A - 2                       # phase bits below the quadrant field
RESIDUAL_UNIT_RAD = 2 * math.pi / (1 << ZW)  # one unit of the CORDIC residual phase
E_OUT = 2.0 ** -(F + 1)                     # half an output LSB: rounding to Q2.14
E_COEF = math.sqrt(2) * 2.0 ** -(CF + 1)    # coefficient vector rounded to Q2.16
E_SHIFT = 2.0 ** -XF                        # floor shift of one Q2.22 component


@dataclass(frozen=True)
class Bounds:
    """Predicted peak absolute component error (p.u.) of one configuration."""
    derivation: str
    lb: float           # unit-axis sweep peak >= lb (0: no positive lower bound)
    ub: float           # peak over any input of norm <= 1 <= ub
    coefficient_ub: float   # bound on the coefficient-vector error E_c (ub - E_OUT)
    peak_at_lb: bool = False  # the derivation predicts the axis-sweep peak at its lower edge

    def verdict(self, target: float) -> str:
        """``pass`` when ub <= target, ``fail`` when lb > target, else ``undecided``."""
        if self.ub <= target:
            return "pass"
        return "fail" if self.lb > target else "undecided"


def engine_of(cfg: Config) -> str | None:
    return ENGINE_OF_ARCH.get(cfg.arch)


# --------------------------------------------------------------------------
# LUT (related_work.md 3.3)
# --------------------------------------------------------------------------

def lut_phase_error_max(lut_bits: int) -> float:
    """Largest truncation lag (rad): (2**s - 1) codes, s = dropped phase bits."""
    dropped = QUADRANT_BITS - lut_bits
    return ((1 << dropped) - 1) * 2 * math.pi / PHASE_CODES


def lut_bounds(lut_bits: int) -> Bounds:
    eps = lut_phase_error_max(lut_bits)
    coefficient = 2 * math.sin(eps / 2) + E_COEF
    return Bounds(DERIVATION["lut"], lb=math.sin(eps), ub=coefficient + E_OUT,
                  coefficient_ub=coefficient, peak_at_lb=True)   # 3.3 step 5


# --------------------------------------------------------------------------
# CORDIC (related_work.md 3.2)
# --------------------------------------------------------------------------

def cordic_rotation(residual: np.ndarray, n_iter: int) -> np.ndarray:
    """Angle (rad) that ``n_iter`` micro-rotations turn for each reduced phase code.

    The directions d_i come from the integer residual recurrence of the RTL
    (z0 = residual * 2**(ZW - A), d = sign(z), z -= d * ATAN[i]); the angle is
    sum d_i * atan(2**-i) in float64.
    """
    atan = atan_table()
    z = np.asarray(residual, dtype=np.int64) << (ZW - A)
    angle = np.zeros(z.shape)
    for i in range(n_iter):
        d = np.where(z >= 0, 1, -1)
        z = z - d * atan[i]
        angle = angle + d * math.atan(2.0 ** -i)
    return angle


def cordic_converges(n_iter: int) -> bool:
    """V1 (4.14): the largest reduced residual lies within sum ATAN[i], i < N."""
    largest = ((1 << QUADRANT_BITS) - 1) << (ZW - A)
    return largest <= sum(atan_table()[:n_iter])


def cordic_residual_bound(n_iter: int) -> int:
    """m_N = max_i (ATAN[i] - sum_{j=i+1}^{N-1} ATAN[j]) in residual units (step 2)."""
    atan = atan_table()[:n_iter]
    return max(atan[i] - sum(atan[i + 1:]) for i in range(n_iter))


def cordic_angle_error_max(n_iter: int) -> float:
    """eps_max = m_N u + sum |ATAN[i] u - atan(2**-i)| (step 3)."""
    table = sum(abs(a * RESIDUAL_UNIT_RAD - math.atan(2.0 ** -i))
                for i, a in enumerate(atan_table()[:n_iter]))
    return cordic_residual_bound(n_iter) * RESIDUAL_UNIT_RAD + table


def cordic_gain_error(n_iter: int) -> float:
    """|G_N - 1| with G_N = K_N X0[N] 2**-XF (step 4)."""
    return abs(cordic_gain(n_iter) * cordic_x0(n_iter) / (1 << XF) - 1)


def cordic_shift_error(n_iter: int) -> float:
    """E_dp: floor-shift errors of steps 1 .. N-1, grown by the later steps (step 5)."""
    return sum(math.sqrt(2) * E_SHIFT * cordic_gain(n_iter) / cordic_gain(i + 1)
               for i in range(1, n_iter))


@lru_cache(maxsize=None)
def cordic_angle_error_enumerated(n_iter: int) -> float:
    """eps*_N: largest |angle error| over every reduced phase code (step 9)."""
    residual = np.arange(1 << QUADRANT_BITS)
    exact = residual * 2 * math.pi / PHASE_CODES
    return float(np.max(np.abs(exact - cordic_rotation(residual, n_iter))))


def cordic_bounds(n_iter: int) -> Bounds | None:
    """UB (step 8) and unit-axis LB (step 9); None outside the convergence range."""
    if not cordic_converges(n_iter):
        return None
    other = cordic_gain_error(n_iter) + cordic_shift_error(n_iter) + E_COEF
    coefficient = 2 * math.sin(cordic_angle_error_max(n_iter) / 2) + other
    eps_star = cordic_angle_error_enumerated(n_iter)
    lb = (2 * math.sin(eps_star / 2) - other) / math.sqrt(2) - E_OUT
    return Bounds(DERIVATION["cordic"], lb=max(lb, 0.0), ub=coefficient + E_OUT,
                  coefficient_ub=coefficient)


def predicted_bounds(cfg: Config) -> Bounds | None:
    """The bounds of ``cfg``'s engine, or None when no derivation covers it."""
    engine = engine_of(cfg)
    if engine == "lut":
        return lut_bounds(cfg.lut_bits)
    if engine == "cordic":
        return cordic_bounds(cfg.n_iter)
    return None
