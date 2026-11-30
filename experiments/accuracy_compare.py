"""Predicted bounds against measured peaks, one row per configuration.

A measurement is "inside" its prediction when the unit-axis sweep peak lies in
[lb, ub] and the unit-disk peak is at most ub.  The comparison allows a
relative 1e-12 for float64 evaluation noise (the LUT peak sits exactly on its
lower bound sin(eps_max), evaluated along two different float paths); nothing
else is adjusted.
"""
from __future__ import annotations

from parkfx import Config

from experiments.accuracy_bounds import Bounds, engine_of, predicted_bounds
from experiments.accuracy_metrics import e

FLOAT_TOLERANCE = 1e-12


def _yes_no(flag: bool) -> str:
    return "yes" if flag else "no"


def at_most(value: float, limit: float) -> bool:
    return value <= limit * (1 + FLOAT_TOLERANCE)


def at_least(value: float, limit: float) -> bool:
    return value >= limit * (1 - FLOAT_TOLERANCE)


def window_position(value: float, bounds: Bounds) -> str:
    """Where the axis peak sits in [lb, ub]: 0 at lb, 1 at ub."""
    position = round((value - bounds.lb) / (bounds.ub - bounds.lb), 3) + 0.0   # no "-0.000"
    return f"{position:.3f}"


def prediction_row(cfg: Config, role: str, measured: dict[str, float], target: float) -> dict:
    """``measured``: peak (p.u.) per stimulus set ``axis_sweep``, ``unit_disk``, ``combined``."""
    axis, disk, combined = (measured[k] for k in ("axis_sweep", "unit_disk", "combined"))
    row = {"config": cfg.name, "arch": cfg.arch, "role": role, "engine": engine_of(cfg) or "",
           "measured_peak_axis_pu": e(axis), "measured_peak_disk_pu": e(disk),
           "measured_peak_combined_pu": e(combined),
           "measured_verdict": "pass" if combined <= target else "fail"}
    bounds = predicted_bounds(cfg)
    if bounds is None:
        return {**row, "derivation": "none for this architecture"}
    inside = at_least(axis, bounds.lb) and at_most(axis, bounds.ub)
    return {**row, "derivation": bounds.derivation,
            "predicted_lb_axis_pu": e(bounds.lb) if bounds.lb > 0 else "none",
            "predicted_ub_pu": e(bounds.ub), "predicted_verdict": bounds.verdict(target),
            "axis_peak_within_lb_ub": _yes_no(inside),
            "disk_peak_at_most_ub": _yes_no(at_most(disk, bounds.ub)),
            "axis_position_in_window": window_position(axis, bounds),
            "verdict_agrees": _yes_no(bounds.verdict(target) == row["measured_verdict"])
            if bounds.verdict(target) != "undecided" else "n/a (undecided)"}
