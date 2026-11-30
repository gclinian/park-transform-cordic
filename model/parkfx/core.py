"""Integer oracles for the full ``park_core``: trig engine followed by the
datapath, or for the rotator cores (ARCH 3, 4) the direct vector rotation.

These are the bit-exact references the RTL scoreboard compares against.  They
model values only; cycle timing is described by :class:`parkfx.config.Config`,
and ``unroll`` never changes a value.
"""
from __future__ import annotations

import numpy as np

from .config import Config
from .datapath import park_dp, park_dp_vec
from .engines import trig_cordic, trig_cordic_vec, trig_lut, trig_lut_vec
from .rotator import park_rot, park_rot_vec


def _require_engine(cfg: Config) -> None:
    if not cfg.has_datapath:
        raise ValueError(f"{cfg.name} has no trig engine: it rotates the input vector itself")


def trig_int(cfg: Config, theta: int) -> tuple[int, int]:
    """Coefficients ``(cos, sin)`` in Q2.16 produced by the engine of ``cfg``."""
    _require_engine(cfg)
    if cfg.family == "lut":
        return trig_lut(theta, cfg.lut_bits)
    return trig_cordic(theta, cfg.n_iter)       # folded and pipelined: same recurrence


def trig_int_vec(cfg: Config, theta) -> tuple[np.ndarray, np.ndarray]:
    """Array version of :func:`trig_int`."""
    _require_engine(cfg)
    if cfg.family == "lut":
        return trig_lut_vec(theta, cfg.lut_bits)
    return trig_cordic_vec(theta, cfg.n_iter)


def park_int(cfg: Config, mode: int, theta: int, x: int, y: int) -> tuple[int, int, bool, bool]:
    """One transaction -> ``(u, v, sat_u, sat_v)``, all codes as plain ints."""
    if cfg.family == "rotator":
        return park_rot(mode, theta, x, y, cfg.n_iter)
    c, s = trig_int(cfg, theta)
    return park_dp(mode, x, y, c, s)


def park_int_vec(cfg: Config, mode, theta, x, y):
    """Array version of :func:`park_int`; ``mode, theta, x, y`` broadcast.

    The engine runs on ``theta`` alone before broadcasting, so a sweep shaped
    ``theta[:, None]`` against vectors ``x[None, :]`` costs one engine
    evaluation per phase code.  A rotator core has no engine and rotates every
    broadcast vector.
    """
    if cfg.family == "rotator":
        return park_rot_vec(mode, theta, x, y, cfg.n_iter)
    c, s = trig_int_vec(cfg, theta)
    return park_dp_vec(mode, x, y, c, s)
