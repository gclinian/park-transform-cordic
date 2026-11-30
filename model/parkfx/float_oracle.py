"""Independent float64 accuracy oracle.

Rotates the exactly decoded input codes (``x / 2**F``, ``y / 2**F``, angle
``2*pi*theta / 2**A``) with the float64 rotation matrix: no coefficient
quantisation, no rounding of the result and no saturation.  It deliberately
shares no code with the integer model (only the format constants), so an
error in the integer model cannot cancel out of an accuracy measurement.
Results are per-unit values, not codes.
"""
from __future__ import annotations

import math
import operator

import numpy as np

from .fixed import A, F, W

_TURN = 1 << A
_SCALE = float(1 << F)
_DATA_MIN, _DATA_MAX = -(1 << (W - 1)), (1 << (W - 1)) - 1


def _check_ranges(mode, theta, x, y) -> None:
    """Range checks written with operators that work on ints and arrays alike."""
    if np.any((mode != 0) & (mode != 1)):
        raise ValueError("mode must be 0 (forward) or 1 (inverse)")
    if np.any((theta < 0) | (theta >= _TURN)):
        raise ValueError(f"theta must be an unsigned {A}-bit phase code")
    for name, val in (("x", x), ("y", y)):
        if np.any((val < _DATA_MIN) | (val > _DATA_MAX)):
            raise ValueError(f"{name} must be a signed {W}-bit code")


def park_float(mode: int, theta: int, x: int, y: int) -> tuple[float, float]:
    """Exact-input rotation of one transaction -> ``(u, v)`` in p.u."""
    mode, theta, x, y = (operator.index(a) for a in (mode, theta, x, y))
    _check_ranges(mode, theta, x, y)
    angle = 2.0 * math.pi * theta / _TURN
    c, s = math.cos(angle), math.sin(angle)
    xf, yf = x / _SCALE, y / _SCALE
    if mode == 0:
        return xf * c + yf * s, yf * c - xf * s
    return xf * c - yf * s, xf * s + yf * c


def park_float_vec(mode, theta, x, y) -> tuple[np.ndarray, np.ndarray]:
    """Array version of :func:`park_float`; arguments broadcast."""
    mode, theta, x, y = (np.asarray(a) for a in (mode, theta, x, y))
    for name, arr in (("mode", mode), ("theta", theta), ("x", x), ("y", y)):
        if not np.issubdtype(arr.dtype, np.integer):
            raise TypeError(f"{name} must hold integer codes, got dtype {arr.dtype}")
    _check_ranges(mode, theta, x, y)
    angle = 2.0 * np.pi * theta / _TURN
    c, s = np.cos(angle), np.sin(angle)
    xf, yf = x / _SCALE, y / _SCALE
    forward = mode == 0
    u = np.where(forward, xf * c + yf * s, xf * c - yf * s)
    v = np.where(forward, yf * c - xf * s, xf * s + yf * c)
    return u, v
