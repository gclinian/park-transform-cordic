"""Integer models of the two trigonometric engines (docs/DESIGN.md 3.4, 3.5).

Each engine maps an unsigned ``A``-bit phase code to ``(cos, sin)`` in signed
Q2.16.  The scalar functions are the readable reference: they follow the RTL
register stages and check every word-width claim of the contract.  The ``*_vec``
functions compute the same integers on NumPy int64 arrays for large sweeps.

The folded and pipelined CORDIC schedules execute the same recurrence with the
same constants, so a single CORDIC model serves both.
"""
from __future__ import annotations

import operator
from functools import lru_cache

import numpy as np

from .constants import atan_table, cordic_x0, sin_rom
from .fixed import (A, CF, CW, NMAX, PHASE_CODES, XF, XW, ZW, int_array, rha, rha_vec,
                    require_width, require_width_vec)

QUADRANT_BITS = A - 2                 # phase bits below the quadrant field
POST_SHIFT = XF - CF                  # CORDIC Q2.22 -> coefficient Q2.16


def _phase(theta) -> int:
    theta = operator.index(theta)
    if not 0 <= theta < PHASE_CODES:
        raise ValueError(f"theta = {theta} is not an unsigned {A}-bit phase code")
    return theta


def _phase_vec(theta) -> np.ndarray:
    theta = int_array(theta, "theta")
    if np.any((theta < 0) | (theta >= PHASE_CODES)):
        raise ValueError(f"theta holds values outside the unsigned {A}-bit range")
    return theta


def _check_n_iter(n_iter: int) -> None:
    if not 1 <= n_iter <= NMAX:
        raise ValueError(f"n_iter must be in 1..{NMAX}, got {n_iter}")


# --------------------------------------------------------------------------
# Quarter-wave LUT engine (trig_lut)
# --------------------------------------------------------------------------

def trig_lut(theta: int, lut_bits: int) -> tuple[int, int]:
    """Quarter-wave sine LUT with ``2**lut_bits`` intervals -> ``(cos, sin)``."""
    theta = _phase(theta)
    m = lut_bits
    rom = sin_rom(m)

    # Stage L1: keep the top M+2 phase bits (the full-circle grid), split them
    # into quadrant and in-quadrant index, and read both ROM copies.  Reading
    # index 2**M - i gives cos(phi) = sin(pi/2 - phi), including the exact
    # endpoint SIN_ROM[2**M] = 1.0 that makes the axes exact.
    g = theta >> (QUADRANT_BITS - m)
    q = g >> m
    i = g & ((1 << m) - 1)
    a = rom[i]                   # sin(phi)
    b = rom[(1 << m) - i]        # cos(phi)

    # Stage L2: reflect into the quadrant.  The 17-bit ROM words are
    # zero-extended to 18-bit signed before negation, so -65536 is in range.
    if q == 0:
        cos, sin = b, a
    elif q == 1:
        cos, sin = -a, b
    elif q == 2:
        cos, sin = -b, -a
    else:
        cos, sin = a, -b
    require_width(cos, CW, "LUT cos")
    require_width(sin, CW, "LUT sin")
    return cos, sin


@lru_cache(maxsize=None)
def _rom_array(lut_bits: int) -> np.ndarray:
    rom = np.array(sin_rom(lut_bits), dtype=np.int64)
    rom.flags.writeable = False
    return rom


def trig_lut_vec(theta, lut_bits: int) -> tuple[np.ndarray, np.ndarray]:
    """Array version of :func:`trig_lut`."""
    theta = _phase_vec(theta)
    m = lut_bits
    rom = _rom_array(m)
    g = theta >> (QUADRANT_BITS - m)
    q = g >> m
    i = g & ((1 << m) - 1)
    a = rom[i]
    b = rom[(1 << m) - i]
    cos = np.choose(q, [b, -a, -b, a])
    sin = np.choose(q, [a, b, -a, -b])
    require_width_vec(cos, CW, "LUT cos")
    require_width_vec(sin, CW, "LUT sin")
    return cos, sin


# --------------------------------------------------------------------------
# CORDIC engine (trig_cordic_folded and trig_cordic_pipe)
# --------------------------------------------------------------------------

def cordic_pre(theta: int, n_iter: int) -> tuple[int, int, int, int]:
    """Pre-rotation: quadrant ``q`` and the start state ``(x, y, z)``.

    The residue below the quadrant field becomes the residual phase, scaled to
    the 2**ZW-unit turn, so ``z`` starts in [0, 2**(ZW-2)), i.e. [0, 90 deg).
    ``x`` starts at 1/K_N so that the N-step gain brings the result to 1.0.
    """
    theta = _phase(theta)
    _check_n_iter(n_iter)
    q = theta >> QUADRANT_BITS
    z = (theta & ((1 << QUADRANT_BITS) - 1)) << (ZW - A)
    return q, cordic_x0(n_iter), 0, z


def cordic_step(x: int, y: int, z: int, i: int) -> tuple[int, int, int]:
    """Micro-rotation ``i``: rotate by ``d*atan(2**-i)`` with ``d`` steering ``z`` to 0.

    ``>>`` on Python ints is the floor (arithmetic) shift of the RTL ``>>>``.
    """
    d = 1 if z >= 0 else -1
    x_next = x - d * (y >> i)
    y_next = y + d * (x >> i)
    z_next = z - d * atan_table()[i]
    require_width(x_next, XW, f"CORDIC x after step {i}")
    require_width(y_next, XW, f"CORDIC y after step {i}")
    require_width(z_next, ZW, f"CORDIC z after step {i}")
    return x_next, y_next, z_next


def cordic_post(x: int, y: int, q: int) -> tuple[int, int]:
    """Post-rotation: round Q2.22 to Q2.16 first, then restore the quadrant."""
    xr = rha(x, POST_SHIFT)
    yr = rha(y, POST_SHIFT)
    require_width(xr, CW, "CORDIC rounded x")
    require_width(yr, CW, "CORDIC rounded y")
    if q == 0:
        cos, sin = xr, yr
    elif q == 1:
        cos, sin = -yr, xr
    elif q == 2:
        cos, sin = -xr, -yr
    else:
        cos, sin = yr, -xr
    require_width(cos, CW, "CORDIC cos")
    require_width(sin, CW, "CORDIC sin")
    return cos, sin


def trig_cordic(theta: int, n_iter: int) -> tuple[int, int]:
    """``n_iter``-step rotation-mode CORDIC -> ``(cos, sin)``.

    There is no special case for the axes: theta = 0 runs the full recurrence,
    so axis results are approximate, unlike the LUT engine's.
    """
    q, x, y, z = cordic_pre(theta, n_iter)
    for i in range(n_iter):
        x, y, z = cordic_step(x, y, z, i)
    return cordic_post(x, y, q)


def trig_cordic_vec(theta, n_iter: int) -> tuple[np.ndarray, np.ndarray]:
    """Array version of :func:`trig_cordic`."""
    theta = _phase_vec(theta)
    _check_n_iter(n_iter)
    q = theta >> QUADRANT_BITS
    z = (theta & ((1 << QUADRANT_BITS) - 1)) << (ZW - A)
    x = np.full(theta.shape, cordic_x0(n_iter), dtype=np.int64)
    y = np.zeros(theta.shape, dtype=np.int64)
    for i, atan_i in enumerate(atan_table()[:n_iter]):
        d = np.where(z >= 0, 1, -1)
        x, y, z = x - d * (y >> i), y + d * (x >> i), z - d * atan_i
        require_width_vec(x, XW, f"CORDIC x after step {i}")
        require_width_vec(y, XW, f"CORDIC y after step {i}")
        require_width_vec(z, ZW, f"CORDIC z after step {i}")
    xr = rha_vec(x, POST_SHIFT)
    yr = rha_vec(y, POST_SHIFT)
    require_width_vec(xr, CW, "CORDIC rounded x")
    require_width_vec(yr, CW, "CORDIC rounded y")
    cos = np.choose(q, [xr, -yr, -xr, yr])
    sin = np.choose(q, [yr, xr, -yr, -xr])
    require_width_vec(cos, CW, "CORDIC cos")
    require_width_vec(sin, CW, "CORDIC sin")
    return cos, sin
