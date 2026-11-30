"""Core configurations (docs/DESIGN.md sections 3.6, 4, 7 and 9.3).

A :class:`Config` is one elaboration of ``park_core``: the architecture, its
precision parameter and, for the cores with micro-rotations, the number of
them per clock (``unroll``, section 9.1).  The parameter that the chosen
architecture does not use keeps its default and has no effect on the hardware
or the models.  ``unroll`` changes only the schedule, never a value.

Everything that differs between architectures is in the tables below and the
properties of :class:`Config`; scripts and tests take architecture names,
compile defines, latency and II from here.  The properties that group
configurations are:

* ``family``: the arithmetic, i.e. the integer model (``lut``, ``cordic`` or
  ``rotator``).  Configurations of one family with equal ``precision`` are
  schedules of one recurrence and compute bit-identical results.
* ``precision``: the value of the family's precision parameter
  (``LUT_BITS`` or ``N_ITER``).
* ``has_datapath``: a trig engine feeds the multiplier datapath (the ``lut``
  and ``cordic`` families); the rotator cores have neither.
* ``folded``: one rotation stage is reused for a whole transaction
  (``in_ready = ~busy``); the other cores accept on every cycle.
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
# Arithmetic family of each architecture: one integer model per family.
FAMILIES = {"lut": "lut", "fold": "cordic", "pipe": "cordic",
            "rfold": "rotator", "rpipe": "rotator"}
# Architectures that reuse one rotation stage per transaction.
FOLDED = frozenset({"fold", "rfold"})
# Families whose trig engine feeds park_datapath (ARCH 0..2).
DATAPATH_FAMILIES = frozenset({"lut", "cordic"})
# Precision parameter of each family: RTL parameter name and Config field.
PRECISION_PARAMETERS = {"lut": ("LUT_BITS", "lut_bits"), "cordic": ("N_ITER", "n_iter"),
                        "rotator": ("N_ITER", "n_iter")}
LUT_BITS_RANGE = range(6, 11)                   # ROMs emitted by gen_constants.py
N_ITER_RANGE = range(1, NMAX + 1)
PRECISION_RANGES = {"lut_bits": LUT_BITS_RANGE, "n_iter": N_ITER_RANGE}
DATAPATH_STAGES = 2                             # park_datapath registers D1, D2
ROTATOR_STAGES = 2                              # rotator pre and post registers R0, R(C+1)

MANIFEST_PATH = Path(__file__).resolve().parents[2] / "params" / "manifest.json"

_NAME_RE = re.compile(f"({'|'.join(ARCH_CODES)})([1-9][0-9]*)(?:u([1-9][0-9]*))?")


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
        """Value of the precision parameter of this family (``lut_bits`` or ``n_iter``)."""
        return getattr(self, PRECISION_PARAMETERS[self.family][1])

    @property
    def has_datapath(self) -> bool:
        """True when a trig engine feeds the multiplier datapath (ARCH 0..2); the
        rotator cores have neither."""
        return self.family in DATAPATH_FAMILIES

    @property
    def folded(self) -> bool:
        """True when one rotation stage is reused (``fold``, ``rfold``): the core
        is busy for a whole transaction and ``in_ready = ~busy``."""
        return self.arch in FOLDED

    @property
    def rotation_cycles(self) -> int:
        """``C = ceil(n_iter / unroll)`` clock cycles of micro-rotations (0 for the LUT)."""
        return 0 if self.family == "lut" else -(-self.n_iter // self.unroll)

    @property
    def trig_latency(self) -> int:
        """Register stages in the trig engine, input transfer to coefficients."""
        if not self.has_datapath:
            raise ValueError(f"{self.name} has no trig engine")
        return 2 if self.family == "lut" else self.rotation_cycles + 2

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

    @property
    def parameters(self) -> dict[str, int]:
        """The ``park_core`` parameters that matter: ARCH, the precision
        parameter of its family and, where there are micro-rotations, UNROLL."""
        params = {"ARCH": self.arch_code, PRECISION_PARAMETERS[self.family][0]: self.precision}
        if self.rotation_cycles:
            params["UNROLL"] = self.unroll
        return params

    def __str__(self) -> str:
        return self.name


DEFAULTS = (Config("lut", lut_bits=8), Config("fold", n_iter=14), Config("pipe", n_iter=14))


def supported_configs() -> list[Config]:
    """Every configuration ``park_core`` accepts, architecture by architecture:
    each precision and, for the architectures with micro-rotations, each
    UNROLL from 1 to N_ITER (1,205 in all)."""
    configs = []
    for arch, family in FAMILIES.items():
        field = PRECISION_PARAMETERS[family][1]
        for value in PRECISION_RANGES[field]:
            unrolls = range(1, value + 1) if family != "lut" else (1,)
            configs += [Config(arch, **{field: value}, unroll=u) for u in unrolls]
    return configs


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
