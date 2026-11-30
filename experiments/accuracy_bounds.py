"""Predicted bounds on the peak component error.

The formulas are those of docs/related_work.md sections 3.2 (CORDIC) and 3.3
(LUT), and for the rotator cores of docs/DESIGN.md section 9.2 the derivation
written out in results/accuracy/README.md ("Rotator bounds", steps R1 to R6,
generated from :func:`rotator_terms`).  All are evaluated on the design
constants of ``parkfx.constants`` and the formats of ``parkfx.fixed``; nothing
here is fitted to a measurement.

* ``ub`` bounds the peak absolute component error of any input of norm <= 1.
* ``lb`` bounds from below the peak over the unit-axis sweep (all phase
  codes, unit axis vectors); 0 when the derivation gives no positive bound.

A derivation belongs to an arithmetic family (``parkfx.Config.family``: the
integer model), not to a configuration name or schedule: folded and pipelined
cores of one family share it.  A family without a derivation gets no
prediction.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from parkfx import Config
from parkfx.config import FAMILIES
from parkfx.constants import atan_table, cordic_gain, cordic_x0
from parkfx.fixed import A, CF, F, PHASE_CODES, RF, XF, ZW

DERIVATION = {"lut": "related_work.md 3.3", "cordic": "related_work.md 3.2",
              "rotator": "README, rotator bounds R1-R6"}

QUADRANT_BITS = A - 2                       # phase bits below the quadrant field
RESIDUAL_UNIT_RAD = 2 * math.pi / (1 << ZW)  # one unit of the CORDIC residual phase
E_OUT = 2.0 ** -(F + 1)                     # half an output LSB: rounding to Q2.14
E_COEF = math.sqrt(2) * 2.0 ** -(CF + 1)    # coefficient vector rounded to Q2.16
E_SHIFT = 2.0 ** -XF                        # floor shift of one Q2.22 component
E_ROT_SHIFT = 2.0 ** -RF                    # floor shift of one rotator Q3.22 component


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
    """The arithmetic family whose derivation applies to ``cfg``, None when no
    derivation covers it (an architecture unknown to ``parkfx.config.FAMILIES``,
    or a family without one)."""
    family = FAMILIES.get(getattr(cfg, "arch", None))
    return family if family in DERIVATION else None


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


def rotator_effective_angle(theta: np.ndarray, mode: int, n_iter: int) -> np.ndarray:
    """The angle (rad) a rotator turns the vector by: the quarter turns of the
    pre stage plus the angle sum of its micro-rotations, for the rotation angle
    phi = theta (inverse) or -theta mod 2**16 (forward)."""
    phi = theta if mode == 1 else -theta & (PHASE_CODES - 1)
    quadrant = phi >> QUADRANT_BITS
    return quadrant * (math.pi / 2) + cordic_rotation(phi & ((1 << QUADRANT_BITS) - 1), n_iter)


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


# --------------------------------------------------------------------------
# Rotator (docs/DESIGN.md 9.2; derivation R1-R6 in results/accuracy/README.md)
# --------------------------------------------------------------------------

@lru_cache(maxsize=None)
def residual_phase_enumerated(n_iter: int) -> int:
    """max |z_N| in residual units over every reduced start phase: the residual
    the rounded table actually leaves (z does not depend on the vector)."""
    z = np.arange(1 << QUADRANT_BITS, dtype=np.int64) << (ZW - A)
    for a in atan_table()[:n_iter]:
        z = z - np.where(z >= 0, 1, -1) * a
    return int(np.max(np.abs(z)))


def atan_halving_violations() -> list[int]:
    """Indices i at which the rounded table does not halve: ATAN[i-1] > 2 ATAN[i]."""
    atan = atan_table()
    return [i for i in range(1, len(atan)) if atan[i - 1] > 2 * atan[i]]


def rotator_scaling_error(n_iter: int) -> float:
    """R3: x * X0 and y * X0 rounded to Q3.22, half an LSB each, a vector error
    of at most sqrt(2) 2**-(RF+1), grown by the N-step gain K_N."""
    return cordic_gain(n_iter) * math.sqrt(2) * 2.0 ** -(RF + 1)


def rotator_shift_error(n_iter: int) -> float:
    """R4: floor shifts of steps 1 .. N-1 on the Q3.22 vector, grown by the later
    steps; the formula of the CORDIC's E_dp with the rotator's LSB."""
    return sum(math.sqrt(2) * E_ROT_SHIFT * cordic_gain(n_iter) / cordic_gain(i + 1)
               for i in range(1, n_iter))


def rotator_terms(n_iter: int) -> dict[str, float]:
    """Every term of the rotator derivation (R1-R6), in p.u. or as named."""
    eps_max = cordic_angle_error_max(n_iter)
    eps_star = cordic_angle_error_enumerated(n_iter)
    gain = cordic_gain_error(n_iter)
    scaling = rotator_scaling_error(n_iter)
    shift = rotator_shift_error(n_iter)
    other = gain + scaling + shift
    angle = 2 * math.sin(eps_max / 2)
    return {"m_n_units": cordic_residual_bound(n_iter),
            "atan_last_units": atan_table()[n_iter - 1],
            "residual_enumerated_units": residual_phase_enumerated(n_iter),
            "eps_max_rad": eps_max, "eps_star_rad": eps_star,
            "atan_table_error_rad": eps_max - cordic_residual_bound(n_iter) * RESIDUAL_UNIT_RAD,
            "angle_term_pu": angle, "gain_error": gain, "scaling_rounding_pu": scaling,
            "shift_error_pu": shift, "output_rounding_pu": E_OUT,
            "ub_pu": angle + other + E_OUT,
            "lb_pu": max((2 * math.sin(eps_star / 2) - other) / math.sqrt(2) - E_OUT, 0.0)}


def rotator_bounds(n_iter: int) -> Bounds | None:
    """UB (R5) and unit-axis LB (R6); None outside the convergence range, which
    the rotator shares with the coefficient CORDIC (same residues, same table)."""
    if not cordic_converges(n_iter):
        return None
    t = rotator_terms(n_iter)
    return Bounds(DERIVATION["rotator"], lb=t["lb_pu"], ub=t["ub_pu"],
                  coefficient_ub=t["ub_pu"] - E_OUT)


def predicted_bounds(cfg: Config) -> Bounds | None:
    """The bounds of ``cfg``'s arithmetic family, or None when no derivation covers it."""
    engine = engine_of(cfg)
    if engine == "lut":
        return lut_bounds(cfg.lut_bits)
    if engine == "cordic":
        return cordic_bounds(cfg.n_iter)
    if engine == "rotator":
        return rotator_bounds(cfg.n_iter)
    return None
