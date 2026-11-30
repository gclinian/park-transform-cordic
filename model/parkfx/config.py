"""Core configurations (docs/DESIGN.md sections 3.6, 4, 7 and 9.3).

A :class:`Config` is one elaboration of ``park_core``: the architecture, its
precision parameter and, for the CORDIC-based cores, the number of
micro-rotations per clock (``unroll``, section 9.1).  The parameter that the
chosen architecture does not use keeps its default and has no effect on the
hardware or the models.  ``unroll`` changes only the schedule, never a value.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from .fixed import NMAX

ARCH_CODES = {"lut": 0, "fold": 1, "pipe": 2,   # value of the RTL ARCH parameter
              "rfold": 3, "rpipe": 4}
LUT_BITS_RANGE = range(6, 11)                   # ROMs emitted by gen_constants.py
N_ITER_RANGE = range(1, NMAX + 1)
DATAPATH_STAGES = 2                             # park_datapath registers D1, D2
ROTATOR_STAGES = 2                              # rotator pre and post registers R0, R(C+1)

# Arithmetic family of each architecture: one integer model per family.
FAMILIES = {"lut": "lut", "fold": "cordic", "pipe": "cordic",
            "rfold": "rotator", "rpipe": "rotator"}

MANIFEST_PATH = Path(__file__).resolve().parents[2] / "params" / "manifest.json"

_NAME_RE = re.compile(r"(lut|fold|pipe|rfold|rpipe)([1-9][0-9]*)(?:u([1-9][0-9]*))?")


@dataclass(frozen=True)
class Config:
    arch: str
    lut_bits: int = 8
    n_iter: int = 14
    unroll: int = 1

    def __post_init__(self) -> None:
        if self.arch not in ARCH_CODES:
            raise ValueError(f"arch must be one of {sorted(ARCH_CODES)}, got {self.arch!r}")
        if not isinstance(self.lut_bits, int) or self.lut_bits not in LUT_BITS_RANGE:
            raise ValueError(f"lut_bits must be an int in {LUT_BITS_RANGE.start}.."
                             f"{LUT_BITS_RANGE.stop - 1}, got {self.lut_bits!r}")
        if not isinstance(self.n_iter, int) or self.n_iter not in N_ITER_RANGE:
            raise ValueError(f"n_iter must be an int in {N_ITER_RANGE.start}.."
                             f"{N_ITER_RANGE.stop - 1}, got {self.n_iter!r}")
        if self.arch == "lut" and self.unroll != 1:
            raise ValueError(f"unroll must be 1 for the LUT core, got {self.unroll!r}")
        if not isinstance(self.unroll, int) or not 1 <= self.unroll <= self.n_iter:
            raise ValueError(f"unroll must be an int in 1..n_iter = 1..{self.n_iter}, "
                             f"got {self.unroll!r}")

    @property
    def name(self) -> str:
        """``lut<intervals>`` (quarter-wave ROM intervals) or ``<arch><N>``, followed
        by ``u<UNROLL>`` when UNROLL > 1: ``fold14``, ``pipe14u2``, ``rfold16``."""
        if self.arch == "lut":
            return f"lut{1 << self.lut_bits}"
        suffix = f"u{self.unroll}" if self.unroll > 1 else ""
        return f"{self.arch}{self.n_iter}{suffix}"

    @classmethod
    def from_name(cls, name: str) -> Config:
        m = _NAME_RE.fullmatch(name)
        if m is None:
            raise ValueError(f"not a configuration name: {name!r}")
        arch, number, unroll = m.group(1), int(m.group(2)), m.group(3)
        if arch == "lut":
            if unroll is not None:
                raise ValueError(f"{name!r}: the LUT core takes no UNROLL suffix")
            lut_bits = number.bit_length() - 1
            if 1 << lut_bits != number:
                raise ValueError(f"{name!r}: LUT interval count must be a power of two")
            return cls(arch, lut_bits=lut_bits)
        if unroll == "1":
            raise ValueError(f"{name!r}: UNROLL = 1 is written without a suffix")
        return cls(arch, n_iter=number, unroll=int(unroll or 1))

    @property
    def arch_code(self) -> int:
        return ARCH_CODES[self.arch]

    @property
    def family(self) -> str:
        """Arithmetic family: ``lut`` or ``cordic`` (trig engine and park_datapath)
        or ``rotator`` (ARCH 3, 4).  Configurations of one family with equal
        :attr:`precision` compute bit-identical results, whatever their schedule
        and ``unroll``."""
        return FAMILIES[self.arch]

    @property
    def precision(self) -> int:
        """The precision parameter: ``lut_bits`` for the LUT core, else ``n_iter``."""
        return self.lut_bits if self.arch == "lut" else self.n_iter

    @property
    def has_datapath(self) -> bool:
        """True when a trig engine feeds the multiplier datapath (ARCH 0..2); the
        rotator cores have neither."""
        return self.family != "rotator"

    @property
    def folded(self) -> bool:
        """True when one rotation stage is reused (``fold``, ``rfold``): the core
        is busy for a whole transaction and ``in_ready = ~busy``."""
        return self.arch in ("fold", "rfold")

    @property
    def rotation_cycles(self) -> int:
        """``C = ceil(n_iter / unroll)`` clock cycles of micro-rotations (0 for the LUT)."""
        return 0 if self.arch == "lut" else -(-self.n_iter // self.unroll)

    @property
    def trig_latency(self) -> int:
        """Register stages in the trig engine, input transfer to coefficients."""
        if not self.has_datapath:
            raise ValueError(f"{self.name} has no trig engine")
        return 2 if self.arch == "lut" else self.rotation_cycles + 2

    @property
    def latency(self) -> int:
        """Core latency in cycles: output transfer edge - input transfer edge."""
        if not self.has_datapath:
            return self.rotation_cycles + ROTATOR_STAGES
        return self.trig_latency + DATAPATH_STAGES

    @property
    def ii(self) -> int:
        """Initiation interval with a request offered on every cycle."""
        return self.rotation_cycles + 1 if self.folded else 1

    @property
    def defines(self) -> dict[str, int]:
        """Macro values for the simulator command line (``+define+ARCH=..``)."""
        return {"ARCH": self.arch_code, "LUT_BITS": self.lut_bits, "N_ITER": self.n_iter,
                "UNROLL": self.unroll}

    def __str__(self) -> str:
        return self.name


DEFAULTS = (Config("lut", lut_bits=8), Config("fold", n_iter=14), Config("pipe", n_iter=14))


class ManifestEntry(NamedTuple):
    config: Config
    role: str          # "default", "sweep", "extension" or "arch-extension"


def load_manifest(path: Path | str = MANIFEST_PATH) -> list[ManifestEntry]:
    """Configurations listed in ``params/manifest.json``, in file order."""
    with open(path) as f:
        manifest = json.load(f)
    entries = []
    for row in manifest["configs"]:
        params = {k: row[k] for k in ("lut_bits", "n_iter", "unroll") if k in row}
        cfg = Config(row["arch"], **params)
        if cfg.name != row["name"]:
            raise ValueError(f"manifest row {row['name']!r} describes {cfg.name!r}")
        entries.append(ManifestEntry(cfg, row["role"]))
    return entries
