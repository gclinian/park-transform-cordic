"""Integer model of the rotator cores ``park_rot_folded`` / ``park_rot_pipe``
(docs/DESIGN.md section 9.2, ARCH 3 and 4).

A rotation-mode CORDIC turns the input vector itself through the Park angle,
so these cores need neither coefficients nor the multiplier datapath:

    mode 0 (forward):  (u, v) = R(-theta) (x, y)
    mode 1 (inverse):  (u, v) = R(+theta) (x, y)

The pre stage removes the CORDIC gain by the constant ``X0[N]`` (one
full-width product per input, rounded once to Q3.22) and applies the quadrant
as an exact quarter turn; ``N`` micro-rotations follow on the 25-bit word, and
the post stage rounds once to Q2.14 and saturates.  The scalar functions are
the readable reference: they follow those stages and check every word-width
claim of the contract.  The ``*_vec`` functions compute the same integers on
NumPy int64 arrays.  The folded and pipelined schedules execute the same steps
in the same order at every UNROLL, so a single model serves both.
"""
from __future__ import annotations

import operator

import numpy as np

from .constants import atan_table, cordic_x0
from .datapath import _mode
from .engines import QUADRANT_BITS, _check_n_iter, _phase, _phase_vec
from .fixed import (A, F, PHASE_CODES, RF, RW, W, XF, XW, ZW, int_array, rha, rha_vec,
                    require_width, require_width_vec, sat, sat_vec)

GAIN_PW = W + XW          # x * X0[N]: Q2.14 data times the Q2.22 constant, full width
GAIN_SHIFT = F + XF - RF  # product scale 2**-(F+XF) -> rotator Q3.22
POST_SHIFT = RF - F       # rotator Q3.22 -> output Q2.14
PHASE_SHIFT = ZW - A      # phase code -> residual-phase units (turn = 2**ZW)


# --------------------------------------------------------------------------
# Scalar reference
# --------------------------------------------------------------------------

def rot_pre(mode: int, theta: int, x: int, y: int, n_iter: int) -> tuple[int, int, int]:
    """Pre stage (registered at the accept edge) -> start state ``(x, y, z)``.

    Forward mode rotates by -theta, so its angle is the A-bit two's-complement
    negation of theta (0 and 0x8000 map to themselves).  The quadrant field of
    the angle becomes an exact quarter turn of the scaled inputs, the residue
    below it the residual phase in [0, 2**(ZW-2)), as in the coefficient CORDIC.
    """
    mode = _mode(mode)
    theta = _phase(theta)
    _check_n_iter(n_iter)
    x, y = operator.index(x), operator.index(y)
    require_width(x, W, "x")
    require_width(y, W, "y")

    phi = theta if mode == 1 else -theta & (PHASE_CODES - 1)
    q = phi >> QUADRANT_BITS
    z = (phi & ((1 << QUADRANT_BITS) - 1)) << PHASE_SHIFT
    require_width(z, ZW, "rotator z0")

    # Gain removal: one full-width product per input, rounded once.
    x0 = cordic_x0(n_iter)
    p_x, p_y = x * x0, y * x0
    require_width(p_x, GAIN_PW, "x*X0")
    require_width(p_y, GAIN_PW, "y*X0")
    xs, ys = rha(p_x, GAIN_SHIFT), rha(p_y, GAIN_SHIFT)

    # q quarter turns, R(90 deg) (x, y) = (-y, x); the negations are taken in
    # the 25-bit word, where -xs cannot overflow.
    if q == 0:
        x, y = xs, ys
    elif q == 1:
        x, y = -ys, xs
    elif q == 2:
        x, y = -xs, -ys
    else:
        x, y = ys, -xs
    require_width(x, RW, "rotator x0")
    require_width(y, RW, "rotator y0")
    return x, y, z


def rot_step(x: int, y: int, z: int, i: int) -> tuple[int, int, int]:
    """Micro-rotation ``i``: the recurrence of :func:`parkfx.engines.cordic_step`
    on the 25-bit rotator word, ``d`` steering ``z`` to 0 (``d = +1`` at ``z = 0``).

    ``>>`` on Python ints is the floor (arithmetic) shift of the RTL ``>>>``.
    """
    d = 1 if z >= 0 else -1
    x_next = x - d * (y >> i)
    y_next = y + d * (x >> i)
    z_next = z - d * atan_table()[i]
    require_width(x_next, RW, f"rotator x after step {i}")
    require_width(y_next, RW, f"rotator y after step {i}")
    require_width(z_next, ZW, f"rotator z after step {i}")
    return x_next, y_next, z_next


def rot_post(x: int, y: int) -> tuple[int, int, bool, bool]:
    """Post stage: round Q3.22 to Q2.14 once, then saturate to the 16-bit word.

    Returns ``(u, v, sat_u, sat_v)``; the flags (clamp happened) exist only for
    verification, as in the datapath model.
    """
    ru, rv = rha(x, POST_SHIFT), rha(y, POST_SHIFT)
    u, v = sat(ru, W), sat(rv, W)
    return u, v, u != ru, v != rv


def park_rot(mode: int, theta: int, x: int, y: int, n_iter: int) -> tuple[int, int, bool, bool]:
    """One transaction through an ``n_iter``-step rotator -> ``(u, v, sat_u, sat_v)``.

    There is no special case for the axes: theta = 0 runs the full recurrence,
    so axis results are approximate.
    """
    x, y, z = rot_pre(mode, theta, x, y, n_iter)
    for i in range(n_iter):
        x, y, z = rot_step(x, y, z, i)
    return rot_post(x, y)


# --------------------------------------------------------------------------
# Vectorised (NumPy int64) equivalents
# --------------------------------------------------------------------------

def rot_pre_vec(mode, theta, x, y, n_iter: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Array version of :func:`rot_pre`; ``mode, theta, x, y`` broadcast."""
    mode = int_array(mode, "mode")
    if np.any((mode != 0) & (mode != 1)):
        raise ValueError("mode must be 0 (forward) or 1 (inverse)")
    theta = _phase_vec(theta)
    _check_n_iter(n_iter)
    x, y = int_array(x, "x"), int_array(y, "y")
    require_width_vec(x, W, "x")
    require_width_vec(y, W, "y")
    mode, theta, x, y = np.broadcast_arrays(mode, theta, x, y)

    phi = np.where(mode == 1, theta, -theta & (PHASE_CODES - 1))
    q = phi >> QUADRANT_BITS
    z = (phi & ((1 << QUADRANT_BITS) - 1)) << PHASE_SHIFT
    require_width_vec(z, ZW, "rotator z0")

    x0 = cordic_x0(n_iter)
    p_x, p_y = x * x0, y * x0
    require_width_vec(p_x, GAIN_PW, "x*X0")
    require_width_vec(p_y, GAIN_PW, "y*X0")
    xs, ys = rha_vec(p_x, GAIN_SHIFT), rha_vec(p_y, GAIN_SHIFT)

    x = np.choose(q, [xs, -ys, -xs, ys])
    y = np.choose(q, [ys, xs, -ys, -xs])
    require_width_vec(x, RW, "rotator x0")
    require_width_vec(y, RW, "rotator y0")
    return x, y, z


def rot_step_vec(x: np.ndarray, y: np.ndarray, z: np.ndarray,
                 i: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Array version of :func:`rot_step`."""
    d = np.where(z >= 0, 1, -1)
    x_next = x - d * (y >> i)
    y_next = y + d * (x >> i)
    z_next = z - d * atan_table()[i]
    require_width_vec(x_next, RW, f"rotator x after step {i}")
    require_width_vec(y_next, RW, f"rotator y after step {i}")
    require_width_vec(z_next, ZW, f"rotator z after step {i}")
    return x_next, y_next, z_next


def rot_post_vec(x: np.ndarray,
                 y: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Array version of :func:`rot_post`."""
    ru, rv = rha_vec(x, POST_SHIFT), rha_vec(y, POST_SHIFT)
    u, v = sat_vec(ru, W), sat_vec(rv, W)
    return u, v, u != ru, v != rv


def rot_final_vec(mode, theta, x, y, n_iter: int) -> tuple[np.ndarray, np.ndarray]:
    """The words ``x_N, y_N`` (Q3.22) that the post stage rounds, after pre and
    all ``n_iter`` steps: the rotator's counterpart of the datapath sums of
    :func:`parkfx.datapath.park_sums_vec`."""
    x, y, z = rot_pre_vec(mode, theta, x, y, n_iter)
    for i in range(n_iter):
        x, y, z = rot_step_vec(x, y, z, i)
    return x, y


def park_rot_vec(mode, theta, x, y,
                 n_iter: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Array version of :func:`park_rot`; ``mode, theta, x, y`` broadcast."""
    return rot_post_vec(*rot_final_vec(mode, theta, x, y, n_iter))
