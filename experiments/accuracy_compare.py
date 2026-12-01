"""Predicted bounds against measured peaks, one row per configuration.

A measurement is "inside" its prediction when the unit-axis sweep peak lies in
[lb, ub] and the peak over every tested vector of norm <= 1 is at most ub.
The comparison allows a relative 1e-12 for float64 evaluation noise (the LUT
peak can sit exactly on its lower bound sin(eps_max), evaluated along two
different float paths); nothing else is adjusted.

Two more columns place the measurement:

* the computed bound (``accuracy_aimed.computed_bound``), which holds for every
  input of norm <= 1, says whether a measured pass covers inputs that were not
  tested;
* where the derivation predicts the axis-sweep peak at its lower bound
  (``Bounds.peak_at_lb``), whether it sits within ``EDGE_FRACTION`` of the
  window from LB;
* the tightness of UB: the peak over every tested vector divided by UB.
"""
from __future__ import annotations

from parkfx import Config

from experiments.accuracy_bounds import Bounds, engine_of, predicted_bounds
from experiments.accuracy_metrics import e

FLOAT_TOLERANCE = 1e-12
EDGE_FRACTION = 0.1          # "at the lower edge": within this fraction of [LB, UB] from LB
SETS = {"axis": "axis_sweep", "disk": "unit_disk", "aimed": "aimed", "combined": "combined"}
OPTIONAL_SETS = {"aimed_cross": "aimed_cross"}     # blank where the configuration has none


def _yes_no(flag: bool) -> str:
    return "yes" if flag else "no"


def at_most(value: float, limit: float) -> bool:
    return value <= limit * (1 + FLOAT_TOLERANCE)


def at_least(value: float, limit: float) -> bool:
    return value >= limit * (1 - FLOAT_TOLERANCE)


def position(value: float, bounds: Bounds) -> float:
    """Where the axis peak sits in [lb, ub]: 0 at lb, 1 at ub (rounded to 3 decimals)."""
    return round((value - bounds.lb) / (bounds.ub - bounds.lb), 3) + 0.0   # no "-0.000"


def window_position(value: float, bounds: Bounds) -> str:
    return f"{position(value, bounds):.3f}"


def verdict(upper: float, measured: float, target: float) -> str:
    """``pass`` when an upper bound meets the target, ``fail`` when the measured
    peak misses it, else ``undecided``."""
    if upper <= target:
        return "pass"
    return "fail" if measured > target else "undecided"


def prediction_row(cfg: Config, role: str, measured: dict[str, float], target: float,
                   computed: float) -> dict:
    """``measured``: peak (p.u.) per stimulus set ``axis_sweep``, ``unit_disk``,
    ``aimed``, ``combined`` and, where run, ``aimed_cross``; ``computed``: the
    computed bound of ``cfg``."""
    axis, combined = measured[SETS["axis"]], measured[SETS["combined"]]
    row = {"config": cfg.name, "arch": cfg.arch, "role": role, "engine": engine_of(cfg) or "",
           **{f"measured_peak_{key}_pu": e(measured[name]) for key, name in SETS.items()},
           **{f"measured_peak_{key}_pu": e(measured[name]) if name in measured else ""
              for key, name in OPTIONAL_SETS.items()},
           "measured_verdict": "pass" if combined <= target else "fail",
           "computed_bound_pu": e(computed),
           "computed_bound_verdict": verdict(computed, combined, target),
           "combined_peak_at_most_computed_bound": _yes_no(at_most(combined, computed))}
    bounds = predicted_bounds(cfg)
    if bounds is None:
        return {**row, "derivation": "none for this architecture"}
    predicted = bounds.verdict(target)
    return {**row, "derivation": bounds.derivation,
            "predicted_lb_axis_pu": e(bounds.lb) if bounds.lb > 0 else "none",
            "predicted_ub_pu": e(bounds.ub), "predicted_verdict": predicted,
            "axis_peak_within_lb_ub": _yes_no(at_least(axis, bounds.lb)
                                              and at_most(axis, bounds.ub)),
            "combined_peak_at_most_ub": _yes_no(at_most(combined, bounds.ub)),
            "axis_position_in_window": window_position(axis, bounds),
            "lb_edge_predicted": _yes_no(bounds.peak_at_lb),
            "axis_peak_at_lb_edge": _yes_no(position(axis, bounds) <= EDGE_FRACTION)
            if bounds.peak_at_lb else "",
            "verdict_agrees": _yes_no(predicted == row["measured_verdict"])
            if predicted != "undecided" else "n/a (undecided)",
            "combined_peak_over_ub": f"{combined / bounds.ub:.3f}"}
