"""Core configurations (docs/DESIGN.md sections 3.6, 4 and 7).

A :class:`Config` is one elaboration of ``park_core``: the architecture plus
its precision parameter.  The parameter that the chosen architecture does not
use keeps its default and has no effect on the hardware or the models.

Everything that differs between architectures is in the tables below and the
properties of :class:`Config`; scripts and tests take architecture names,
compile defines, latency and II from here.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from .fixed import NMAX

ARCH_CODES = {"lut": 0, "fold": 1, "pipe": 2}   # value of the RTL ARCH parameter
# Integer model of each architecture's coefficients.  Architectures with the
# same engine are different schedules of one recurrence: bit-identical outputs
# at equal precision.
ENGINES = {"lut": "lut", "fold": "cordic", "pipe": "cordic"}
# Precision parameter of each engine: RTL parameter name and Config field.
PRECISION_PARAMETERS = {"lut": ("LUT_BITS", "lut_bits"), "cordic": ("N_ITER", "n_iter")}
LUT_BITS_RANGE = range(6, 11)                   # ROMs emitted by gen_constants.py
N_ITER_RANGE = range(1, NMAX + 1)
PRECISION_RANGES = {"lut_bits": LUT_BITS_RANGE, "n_iter": N_ITER_RANGE}
DATAPATH_STAGES = 2                             # park_datapath registers D1, D2

MANIFEST_PATH = Path(__file__).resolve().parents[2] / "params" / "manifest.json"

_NAME_RE = re.compile(f"({'|'.join(ARCH_CODES)})([1-9][0-9]*)")


@dataclass(frozen=True)
class Config:
    arch: str
    lut_bits: int = 8
    n_iter: int = 14

    def __post_init__(self) -> None:
        if self.arch not in ARCH_CODES:
            raise ValueError(f"arch must be one of {sorted(ARCH_CODES)}, got {self.arch!r}")
        if not isinstance(self.lut_bits, int) or self.lut_bits not in LUT_BITS_RANGE:
            raise ValueError(f"lut_bits must be an int in {LUT_BITS_RANGE.start}.."
                             f"{LUT_BITS_RANGE.stop - 1}, got {self.lut_bits!r}")
        if not isinstance(self.n_iter, int) or self.n_iter not in N_ITER_RANGE:
            raise ValueError(f"n_iter must be an int in {N_ITER_RANGE.start}.."
                             f"{N_ITER_RANGE.stop - 1}, got {self.n_iter!r}")

    @property
    def name(self) -> str:
        """``lut<intervals>`` (quarter-wave ROM intervals) or ``fold<N>`` / ``pipe<N>``."""
        if self.arch == "lut":
            return f"lut{1 << self.lut_bits}"
        return f"{self.arch}{self.n_iter}"

    @classmethod
    def from_name(cls, name: str) -> Config:
        m = _NAME_RE.fullmatch(name)
        if m is None:
            raise ValueError(f"not a configuration name: {name!r}")
        arch, number = m.group(1), int(m.group(2))
        if arch == "lut":
            lut_bits = number.bit_length() - 1
            if 1 << lut_bits != number:
                raise ValueError(f"{name!r}: LUT interval count must be a power of two")
            return cls(arch, lut_bits=lut_bits)
        return cls(arch, n_iter=number)

    @property
    def arch_code(self) -> int:
        return ARCH_CODES[self.arch]

    @property
    def engine(self) -> str:
        """Integer model of the coefficients: ``"lut"`` or ``"cordic"``."""
        return ENGINES[self.arch]

    @property
    def precision(self) -> int:
        """Value of the precision parameter this architecture uses."""
        return getattr(self, PRECISION_PARAMETERS[self.engine][1])

    @property
    def trig_latency(self) -> int:
        """Register stages in the trig engine, input transfer to coefficients."""
        return 2 if self.arch == "lut" else self.n_iter + 2

    @property
    def latency(self) -> int:
        """Core latency in cycles: output transfer edge - input transfer edge."""
        return self.trig_latency + DATAPATH_STAGES

    @property
    def ii(self) -> int:
        """Initiation interval with a request offered on every cycle."""
        return self.n_iter + 1 if self.arch == "fold" else 1

    @property
    def defines(self) -> dict[str, int]:
        """Macro values for the simulator command line (``+define+ARCH=..``)."""
        return {"ARCH": self.arch_code, "LUT_BITS": self.lut_bits, "N_ITER": self.n_iter}

    @property
    def parameters(self) -> dict[str, int]:
        """The ``park_core`` parameters that matter: ARCH and its precision parameter."""
        return {"ARCH": self.arch_code, PRECISION_PARAMETERS[self.engine][0]: self.precision}

    def __str__(self) -> str:
        return self.name


DEFAULTS = (Config("lut", lut_bits=8), Config("fold", n_iter=14), Config("pipe", n_iter=14))


def supported_configs() -> list[Config]:
    """Every configuration ``park_core`` accepts, architecture by architecture."""
    configs = []
    for arch, engine in ENGINES.items():
        field = PRECISION_PARAMETERS[engine][1]
        configs += [Config(arch, **{field: value}) for value in PRECISION_RANGES[field]]
    return configs


class ManifestEntry(NamedTuple):
    config: Config
    role: str          # "default", "sweep" or "extension"


def load_manifest(path: Path | str = MANIFEST_PATH) -> list[ManifestEntry]:
    """Configurations listed in ``params/manifest.json``, in file order."""
    with open(path) as f:
        manifest = json.load(f)
    entries = []
    for row in manifest["configs"]:
        params = {k: row[k] for k in ("lut_bits", "n_iter") if k in row}
        cfg = Config(row["arch"], **params)
        if cfg.name != row["name"]:
            raise ValueError(f"manifest row {row['name']!r} describes {cfg.name!r}")
        entries.append(ManifestEntry(cfg, row["role"]))
    return entries
