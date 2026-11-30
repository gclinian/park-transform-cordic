"""ROM contents and CORDIC constants, computed from their defining formulas.

This module recomputes the tables of docs/DESIGN.md section 3.3 on its own
rather than reading params/constants.json, so that a test comparing the two
checks the generator script (and hence rtl/gen/park_const_pkg.sv) against an
independent implementation of the same formulas.

    SIN_ROM[M][k] = round(sin(pi*k / 2**(M+1)) * 2**CF),  k = 0 .. 2**M
    ATAN[i]       = round(atan(2**-i) / (2*pi) * 2**ZW),  i = 0 .. nmax-1
    K_N           = prod_{i<N} sqrt(1 + 2**-2i)
    X0[N]         = round(2**XF / K_N)

``round`` is round-half-away-from-zero on the float64 value.  A value within
``TIE_MARGIN`` LSB of a tie is rejected, because its rounding could then depend
on the last bit of the platform's libm.  Tables are cached and returned as
tuples so that callers cannot modify the shared copy.
"""
from __future__ import annotations

import math
from functools import lru_cache

from .fixed import CF, NMAX, XF, ZW, round_half_away

TIE_MARGIN = 1e-6


def _round_constant(value: float, what: str) -> int:
    frac = abs(value) - math.floor(abs(value))
    if abs(frac - 0.5) < TIE_MARGIN:
        raise ValueError(f"{what} = {value!r} is too close to a rounding tie")
    return round_half_away(value)


@lru_cache(maxsize=None)
def sin_rom(lut_bits: int) -> tuple[int, ...]:
    """Quarter-wave sine ROM: ``2**lut_bits + 1`` entries of 17-bit unsigned."""
    if lut_bits < 0:
        raise ValueError(f"lut_bits must be non-negative, got {lut_bits}")
    n = 1 << lut_bits
    return tuple(_round_constant(math.sin(math.pi * k / (2 * n)) * (1 << CF),
                                 f"SIN_ROM[{lut_bits}][{k}]")
                 for k in range(n + 1))


@lru_cache(maxsize=None)
def atan_table(nmax: int = NMAX) -> tuple[int, ...]:
    """``atan(2**-i)`` for ``i < nmax`` in residual-phase units (turn = 2**ZW)."""
    return tuple(_round_constant(math.atan(2.0 ** -i) / (2 * math.pi) * (1 << ZW),
                                 f"ATAN[{i}]")
                 for i in range(nmax))


def cordic_gain(n: int) -> float:
    """Magnitude gain ``K_n`` of ``n`` circular micro-rotations (``K_0 = 1``)."""
    gain = 1.0
    for i in range(n):
        gain *= math.sqrt(1.0 + 2.0 ** (-2 * i))
    return gain


@lru_cache(maxsize=None)
def cordic_x0(n: int) -> int:
    """Start value ``2**XF / K_n`` (Q2.22) that cancels the gain of ``n`` steps."""
    return _round_constant((1 << XF) / cordic_gain(n), f"X0[{n}]")
