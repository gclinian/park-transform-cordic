"""Integer model of the common vector datapath ``park_datapath`` (DESIGN.md 3.2).

    mode 0 (forward):  u = x c + y s    v = -x s + y c
    mode 1 (inverse):  u = x c - y s    v =  x s + y c

Inputs are Q2.14 data and Q2.16 coefficients.  The four products are kept at
full width, the sums get one carry bit, and rounding happens exactly once, after
the sum, followed by saturation to the 16-bit output word.  Both functions also
return whether each output was clamped; those flags exist only for verification.
"""
from __future__ import annotations

import operator

import numpy as np

from .fixed import (CW, F, PF, PW, SW, W, int_array, rha, rha_vec, require_width,
                    require_width_vec, sat, sat_vec)

OUT_SHIFT = PF - F      # product scale 2**-30 -> output scale 2**-14


def _mode(mode) -> int:
    mode = operator.index(mode)
    if mode not in (0, 1):
        raise ValueError(f"mode must be 0 (forward) or 1 (inverse), got {mode}")
    return mode


def park_dp(mode: int, x: int, y: int, c: int, s: int) -> tuple[int, int, bool, bool]:
    """One transaction through the datapath -> ``(u, v, sat_u, sat_v)``."""
    mode = _mode(mode)
    x, y, c, s = (operator.index(n) for n in (x, y, c, s))
    require_width(x, W, "x")
    require_width(y, W, "y")
    require_width(c, CW, "cos")
    require_width(s, CW, "sin")

    # Stage D1: the four full-width products.
    p_xc, p_ys, p_xs, p_yc = x * c, y * s, x * s, y * c
    for p, what in ((p_xc, "x*cos"), (p_ys, "y*sin"), (p_xs, "x*sin"), (p_yc, "y*cos")):
        require_width(p, PW, what)

    # Stage D2: sum/difference of sign-extended products.  The forward -x*s term
    # is a subtraction of the product, never a product with a negated input, so
    # x = -32768 needs no extra width.
    if mode == 0:
        su, sv = p_xc + p_ys, p_yc - p_xs
    else:
        su, sv = p_xc - p_ys, p_xs + p_yc
    require_width(su, SW, "u sum")
    require_width(sv, SW, "v sum")

    ru, rv = rha(su, OUT_SHIFT), rha(sv, OUT_SHIFT)
    u, v = sat(ru, W), sat(rv, W)
    return u, v, u != ru, v != rv


def park_sums_vec(mode, x, y, c, s) -> tuple[np.ndarray, np.ndarray]:
    """The two stage-D2 sums of :func:`park_dp_vec` before rounding (35-bit,
    scale 2**-30); arguments broadcast against each other."""
    mode = int_array(mode, "mode")
    x, y, c, s = (int_array(n, what) for n, what in ((x, "x"), (y, "y"), (c, "cos"), (s, "sin")))
    if np.any((mode != 0) & (mode != 1)):
        raise ValueError("mode must be 0 (forward) or 1 (inverse)")
    require_width_vec(x, W, "x")
    require_width_vec(y, W, "y")
    require_width_vec(c, CW, "cos")
    require_width_vec(s, CW, "sin")

    p_xc, p_ys, p_xs, p_yc = x * c, y * s, x * s, y * c
    for p, what in ((p_xc, "x*cos"), (p_ys, "y*sin"), (p_xs, "x*sin"), (p_yc, "y*cos")):
        require_width_vec(p, PW, what)

    inverse = mode == 1
    su = np.where(inverse, p_xc - p_ys, p_xc + p_ys)
    sv = np.where(inverse, p_xs + p_yc, p_yc - p_xs)
    require_width_vec(su, SW, "u sum")
    require_width_vec(sv, SW, "v sum")
    return su, sv


def park_dp_vec(mode, x, y, c, s) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Array version of :func:`park_dp`; arguments broadcast against each other."""
    su, sv = park_sums_vec(mode, x, y, c, s)
    ru, rv = rha_vec(su, OUT_SHIFT), rha_vec(sv, OUT_SHIFT)
    u, v = sat_vec(ru, W), sat_vec(rv, W)
    return u, v, u != ru, v != rv
