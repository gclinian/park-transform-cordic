"""Float64 Park and inverse-Park rotations (SPEC.md section 1 sign convention).

    forward:  d =  a c + b s      q = -a s + b c
    inverse:  a =  d c - q s      b =  d s + q c        c, s = cos, sin(theta_e)

With the amplitude-invariant Clarke scaling assumed by the plant model, the
stationary (alpha, beta) components have the same amplitude as the phase
quantities and the Park transform is a pure rotation.  The plant uses these
functions at the true electrical angle; the float reference backend uses them
at the measured angle, which in this simulation is the same value.
"""
from __future__ import annotations

import math


def park(a: float, b: float, theta_e: float) -> tuple[float, float]:
    c, s = math.cos(theta_e), math.sin(theta_e)
    return a * c + b * s, b * c - a * s


def inverse_park(d: float, q: float, theta_e: float) -> tuple[float, float]:
    c, s = math.cos(theta_e), math.sin(theta_e)
    return d * c - q * s, d * s + q * c
