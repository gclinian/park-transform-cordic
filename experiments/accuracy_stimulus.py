"""Stimulus sets of the accuracy experiment (SPEC.md section 3, "Accuracy and precision").

Three sets, identical for every configuration:

* ``axis_sweep``: every one of the 2**A phase codes with the unit axis vectors
  (1, 0) and (0, 1) in both modes, four transactions per phase code.
* ``unit_disk``: seeded random vectors of norm <= 1 *as integer codes*
  (x**2 + y**2 <= 2**(2F)), each with its own random phase code, run in both
  modes.
* ``saturation``: directed vectors of norm > 1 (rails, corners, the
  most-negative code, radial sweeps up to norm 2) at a coarse phase grid.
  Its clipping is reported on its own and it never enters the main
  error table.

The first two are the "ordinary vectors of norm at most 1" of the brief.  A
fourth set of norm <= 1, aimed at the largest error of each output, depends on
the configuration and lives in ``experiments/accuracy_aimed.py`` (with the
cross-family set ``aimed_cross``); the accuracy target applies to all norm <= 1
sets of a configuration together.

Every set is identified by :func:`stimulus_sha256` of its transactions, and a
union of sets by :func:`union_sha256` of its parts, so that two
configurations can be shown to have run the same vectors.
"""
from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass

import numpy as np

from parkfx.fixed import F, PHASE_CODES, W

ONE = 1 << F                                   # data code of +1.0 p.u.
CODE_MIN, CODE_MAX = -(1 << (W - 1)), (1 << (W - 1)) - 1
QUARTER = PHASE_CODES // 4

# (mode, x, y) of the four axis-sweep transactions at every phase code.
AXIS_VECTORS = ((0, ONE, 0), (0, 0, ONE), (1, ONE, 0), (1, 0, ONE))

DISK_VECTORS = 32_768          # unit-disk vectors; each runs in both modes

SAT_PHASE_STEP = PHASE_CODES // 64             # coarse grid, 5.625 degrees
SAT_RADII = (1.25, 1.5, 1.75, 2.0)             # p.u., before clamping to the code range
SAT_DIRECTIONS = 16


@dataclass(frozen=True)
class Stimulus:
    """One stimulus set: parallel int64 arrays of transaction fields."""
    name: str
    mode: np.ndarray
    theta: np.ndarray
    x: np.ndarray
    y: np.ndarray

    def __len__(self) -> int:
        return len(self.mode)

    def norm_pu(self) -> np.ndarray:
        """Input vector norm in p.u. of every transaction."""
        return np.hypot(self.x, self.y) / ONE


STIMULUS_FIELDS = ("mode", "theta", "x", "y")
STIMULUS_ENCODING = ("SHA-256 of mode, theta, x and y as little-endian int32, all of one field "
                     "after the other; a union of sets: SHA-256 of the sorted hashes of its "
                     "parts, one per line")


def stimulus_sha256(stim: Stimulus) -> str:
    """See ``STIMULUS_ENCODING``: the identity of a set's transactions, in order."""
    return hashlib.sha256(b"".join(np.asarray(getattr(stim, f)).astype("<i4").tobytes()
                                   for f in STIMULUS_FIELDS)).hexdigest()


def union_sha256(hashes) -> str:
    """The identity of a union of sets from the hashes of its parts, whatever their order."""
    return hashlib.sha256("\n".join(sorted(hashes)).encode()).hexdigest()


def joined(name: str, parts: list[Stimulus]) -> Stimulus:
    """``parts`` one after the other as one set called ``name``."""
    return Stimulus(name, *(np.concatenate([getattr(p, f) for p in parts])
                            for f in STIMULUS_FIELDS))


def _stimulus(name: str, mode, theta, x, y) -> Stimulus:
    return Stimulus(name, *(np.asarray(a, dtype=np.int64) for a in (mode, theta, x, y)))


def axis_sweep() -> Stimulus:
    """All phase codes, phase-major, with the four ``AXIS_VECTORS`` at each."""
    vectors = np.array(AXIS_VECTORS, dtype=np.int64)
    theta = np.repeat(np.arange(PHASE_CODES), len(vectors))
    mode, x, y = (np.tile(vectors[:, k], PHASE_CODES) for k in range(3))
    return _stimulus("axis_sweep", mode, theta, x, y)


def disk_vectors(rng: np.random.Generator, n: int) -> tuple[np.ndarray, np.ndarray]:
    """``n`` integer vectors uniform over x**2 + y**2 <= ONE**2, by rejection."""
    kept = np.empty((0, 2), dtype=np.int64)
    while len(kept) < n:
        draw = rng.integers(-ONE, ONE + 1, (2 * n, 2))
        kept = np.concatenate([kept, draw[(draw * draw).sum(axis=1) <= ONE * ONE]])
    return kept[:n, 0], kept[:n, 1]


def unit_disk(seed: int, n: int = DISK_VECTORS) -> Stimulus:
    """``n`` seeded unit-disk vectors with random phases; each in mode 0 then mode 1."""
    rng = np.random.default_rng(seed)
    theta = rng.integers(0, PHASE_CODES, n)
    x, y = disk_vectors(rng, n)
    return _stimulus("unit_disk", np.tile([0, 1], n),
                     *(np.repeat(field, 2) for field in (theta, x, y)))


def _clamp_code(value: float) -> int:
    return min(max(round(value), CODE_MIN), CODE_MAX)


def saturation_vectors() -> list[tuple[int, int]]:
    """Rails, corners and radial vectors of norm 1.25 .. 2, all of norm > 1."""
    rails = [(CODE_MAX, 0), (CODE_MIN, 0), (0, CODE_MAX), (0, CODE_MIN)]
    corners = [(a, b) for a in (CODE_MAX, CODE_MIN) for b in (CODE_MAX, CODE_MIN)]
    radial = []
    for radius in SAT_RADII:
        for k in range(SAT_DIRECTIONS):
            angle = 2 * math.pi * k / SAT_DIRECTIONS
            radial.append((_clamp_code(radius * ONE * math.cos(angle)),
                           _clamp_code(radius * ONE * math.sin(angle))))
    return rails + corners + radial


def saturation_phases() -> list[int]:
    """The coarse grid (axes and diagonals included) plus one code either side of each axis."""
    beside_axes = [(axis * QUARTER + delta) % PHASE_CODES for axis in range(4) for delta in (-1, 1)]
    return sorted(set(range(0, PHASE_CODES, SAT_PHASE_STEP)) | set(beside_axes))


def saturation_set() -> Stimulus:
    """Every saturation vector at every saturation phase, in both modes."""
    rows = [(mode, theta, x, y) for theta in saturation_phases()
            for x, y in saturation_vectors() for mode in (0, 1)]
    return _stimulus("saturation", *np.array(rows, dtype=np.int64).T)


def describe() -> dict[str, str]:
    """One-line definition of every set, for the run record and the README."""
    return {
        "axis_sweep": f"all {PHASE_CODES} phase codes x (mode, x, y) in "
                      f"{[list(v) for v in AXIS_VECTORS]}: {PHASE_CODES * len(AXIS_VECTORS)} "
                      "transactions",
        "unit_disk": f"{DISK_VECTORS} vectors uniform over the integer codes with "
                     f"x^2 + y^2 <= {ONE}^2 (rejection sampling), one uniform random phase "
                     f"code each, each in mode 0 and mode 1: {2 * DISK_VECTORS} transactions; "
                     "numpy.random.default_rng(seed): phases first, then vectors",
        "saturation": f"{len(saturation_vectors())} vectors of norm > 1 (4 rails, 4 corners, "
                      f"radii {list(SAT_RADII)} p.u. at {SAT_DIRECTIONS} directions) x "
                      f"{len(saturation_phases())} phase codes (every {SAT_PHASE_STEP} codes "
                      "plus one code either side of each axis) x both modes: "
                      f"{len(saturation_set())} transactions",
    }
