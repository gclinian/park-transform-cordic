"""Fixed-point formats and the single rounding/saturation definition.

Everything here follows docs/DESIGN.md section 3.  Scalar helpers take and
return plain Python ints (unbounded, so a value that would wrap in hardware is
caught by an explicit width check instead of silently wrapping).  The ``*_vec``
helpers are the NumPy int64 equivalents used by the vectorised models; int64
has ample headroom for every word in the design (the widest is 40 bits).
"""
from __future__ import annotations

import math

import numpy as np

# Word formats (DESIGN.md section 3 table).
A = 16                 # phase code width: code k is 2*pi*k / 2**A rad, wraps
PHASE_CODES = 1 << A   # codes per electrical turn
W, F = 16, 14          # data word, signed Q2.14
CW, CF = 18, 16        # trig coefficient, signed Q2.16 (+1.0 = 65536 exactly)
PW = W + CW            # full-width signed product, binary point at F + CF
SW = PW + 1            # sum/difference of two products: one extra carry bit
PF = F + CF            # fractional bits of products and sums (2**-30 scale)
XW, XF = 24, 22        # CORDIC internal x/y, signed Q2.22
ZW = 24                # CORDIC residual phase, signed, full turn = 2**ZW units
NMAX = 24              # largest supported CORDIC iteration count
RW, RF = 25, 22        # rotator x/y (ARCH 3, 4; section 9.2), signed Q3.22


def word_range(bits: int) -> tuple[int, int]:
    """Inclusive range of a signed two's-complement word of ``bits`` bits."""
    return -(1 << (bits - 1)), (1 << (bits - 1)) - 1


# --------------------------------------------------------------------------
# Scalar (plain int) primitives
# --------------------------------------------------------------------------

def rha(v: int, sh: int) -> int:
    """Drop ``sh >= 1`` fractional bits of ``v``, rounding half away from zero.

    ``rha(v, sh) = floor((v + 2**(sh-1) - [v < 0]) / 2**sh)``.  The ``- [v < 0]``
    term turns the usual "add half then floor" (which rounds ties up) into
    rounding ties away from zero, and costs only a carry-in in hardware.
    """
    if sh < 1:
        raise ValueError(f"rha needs sh >= 1, got {sh}")
    return (v + (1 << (sh - 1)) - (1 if v < 0 else 0)) >> sh


def sat(v: int, bits: int) -> int:
    """Clamp ``v`` to the signed ``bits``-bit range."""
    lo, hi = word_range(bits)
    return lo if v < lo else hi if v > hi else v


def fits(v: int, bits: int) -> bool:
    """True when ``v`` is representable as a signed ``bits``-bit word."""
    lo, hi = word_range(bits)
    return lo <= v <= hi


def require_width(v: int, bits: int, what: str) -> None:
    """Raise ``OverflowError`` unless ``v`` fits a signed ``bits``-bit word.

    The models use this to check the word-width claims of the contract: a
    failure means the RTL register of that width would have wrapped.
    """
    if not fits(v, bits):
        raise OverflowError(f"{what} = {v} does not fit {bits} signed bits")


# --------------------------------------------------------------------------
# Vectorised (NumPy int64) primitives, bit-identical to the scalar ones
# --------------------------------------------------------------------------

def int_array(values, what: str) -> np.ndarray:
    """Integer scalar or array-like as an int64 array; floats are rejected
    instead of being truncated silently."""
    arr = np.asarray(values)
    if not (np.issubdtype(arr.dtype, np.integer) or arr.dtype == np.bool_):
        raise TypeError(f"{what} must hold integer codes, got dtype {arr.dtype}")
    return arr.astype(np.int64)


def rha_vec(v: np.ndarray, sh: int) -> np.ndarray:
    """Element-wise :func:`rha` on an int64 array (``>>`` is a floor shift)."""
    if sh < 1:
        raise ValueError(f"rha needs sh >= 1, got {sh}")
    return (v + (1 << (sh - 1)) - (v < 0)) >> sh


def sat_vec(v: np.ndarray, bits: int) -> np.ndarray:
    """Element-wise :func:`sat`."""
    lo, hi = word_range(bits)
    return np.clip(v, lo, hi)


def require_width_vec(v: np.ndarray, bits: int, what: str) -> None:
    """Element-wise :func:`require_width`; reports the first offending value."""
    lo, hi = word_range(bits)
    bad = (v < lo) | (v > hi)
    if np.any(bad):
        first = np.asarray(v)[bad].flat[0]
        raise OverflowError(f"{what} = {first} does not fit {bits} signed bits")


# --------------------------------------------------------------------------
# Real <-> code conversion
# --------------------------------------------------------------------------

def round_half_away(value: float) -> int:
    """Round a finite real to the nearest integer, ties away from zero.

    Computed as ``floor(t)`` plus a comparison of the exact fractional part with
    one half, because ``floor(t + 0.5)`` misrounds values just below a tie
    (for example 0.49999999999999994 + 0.5 rounds up to 1.0 in float64).
    """
    if not math.isfinite(value):
        raise ValueError(f"cannot round non-finite value {value!r}")
    t = abs(value)
    whole = math.floor(t)
    n = whole + (1 if t - whole >= 0.5 else 0)
    return -n if value < 0 else n


def quantize_clip(value: float, frac_bits: int = F, width: int = W) -> tuple[int, bool]:
    """Real value to a signed fixed-point code, and whether it was clamped.

    Scales by ``2**frac_bits`` (exact in binary floating point), rounds half
    away from zero, then saturates to ``width`` bits.
    """
    code = round_half_away(value * (1 << frac_bits))
    clamped = sat(code, width)
    return clamped, clamped != code


def quantize(value: float, frac_bits: int = F, width: int = W) -> int:
    """Real value to a signed fixed-point code (see :func:`quantize_clip`)."""
    return quantize_clip(value, frac_bits, width)[0]


def decode(code, frac_bits: int = F):
    """Fixed-point code (int or array) to its exact real value."""
    return code / (1 << frac_bits)
