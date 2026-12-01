"""The rotator cores against their derivation and against the multiplier CORDIC.

``rotator_bounds.csv``: every term of the rotator derivation (README,
"Rotator bounds", steps R1 to R6) for each measured rotator precision, beside
the coefficient CORDIC's bound at the same N.  Computed from the design
constants; nothing is measured here.

``rotator_vs_cordic.csv``: at every N measured for both arithmetic families,
the measured peaks of the rotator and of the coefficient CORDIC, which is more
accurate and by how much, and the evidence for which term makes the
difference.  The two are compared on identical stimulus only: each also ran
the other's aimed set (``aimed_cross``), and the comparison checks the
``stimulus_sha256`` of their sets before it names a winner.  A family is
called more accurate only when its peak is lower or equal on every stimulus
set (axis sweep, unit disk, the two aimed sets together) and over all of
them, lower on at least one; when the order changes from set to set the two
are tied, because which core's final rounding happens to fall worse then
decides, not an architectural term.  The evidence for the term:

* the three terms of the axis-sweep decomposition of each
  (``error_decomposition.csv``);
* how many axis-sweep transactions give identical RTL outputs on both cores,
  and how many would if the CORDIC kept its coefficients at its internal 22
  fractional bits instead of rounding them to Q2.16 (the CORDIC side of that
  second count is the word-length model of ``accuracy_wordlength``, not RTL,
  hence its columns' prefix ``model_``; the bounds' columns say ``predicted``).
"""
from __future__ import annotations

import numpy as np

from parkfx import Config
from parkfx.fixed import XF

from experiments.accuracy_bounds import (DERIVATION, E_COEF, cordic_bounds, rotator_bounds,
                                         rotator_terms)
from experiments.accuracy_aimed import AIMED, CROSS
from experiments.accuracy_metrics import e, precision
from experiments.accuracy_stimulus import Stimulus
from experiments.accuracy_wordlength import Words, outputs

BOUND_COLUMNS = [
    "n_iter", "configs", "derivation", "m_n_units", "atan_last_units", "residual_enumerated_units",
    "eps_max_rad", "eps_star_rad", "atan_table_error_rad", "angle_term_pu", "gain_error",
    "scaling_rounding_pu", "shift_error_pu", "output_rounding_pu", "rotator_ub_pu",
    "rotator_lb_axis_pu", "cordic_ub_pu", "cordic_coefficient_rounding_pu",
    "ub_difference_cordic_minus_rotator_pu", "source"]
BOUND_SOURCE = "computed from the design constants: a prediction, not a measurement"
COMPARISON_COLUMNS = [
    "n_iter", "cordic_configs", "rotator_configs", "cordic_peak_pu", "rotator_peak_pu",
    "difference_cordic_minus_rotator_pu", "difference_half_output_lsb", "difference_pct_of_cordic",
    "more_accurate", "cordic_axis_peak_pu", "rotator_axis_peak_pu", "cordic_phase_term_peak_pu",
    "rotator_phase_term_peak_pu", "cordic_word_term_peak_pu", "rotator_word_term_peak_pu",
    "cordic_output_term_peak_pu", "rotator_output_term_peak_pu", "cordic_predicted_ub_pu",
    "rotator_predicted_ub_pu",
    "axis_transactions", "axis_identical_to_cordic_rtl", "axis_identical_to_cordic_rtl_pct",
    "model_axis_identical_to_cordic_unrounded", "model_axis_identical_to_cordic_unrounded_pct",
    "stimulus_identical", "cordic_disk_peak_pu", "rotator_disk_peak_pu", "cordic_aimed_peak_pu",
    "rotator_aimed_peak_pu", "difference_axis_half_output_lsb", "difference_disk_half_output_lsb",
    "difference_aimed_half_output_lsb", "lower_on_axis_sweep", "lower_on_unit_disk",
    "lower_on_aimed", "lower_on_combined"]
COMBINED = "combined"
# Stimulus sets compared one by one: (column key, summary set names whose union it is).
SET_GROUPS = (("axis", "axis_sweep", ("axis_sweep",)), ("disk", "unit_disk", ("unit_disk",)),
              ("aimed", "aimed", (AIMED, CROSS)))
TIE = "tie: the order depends on the stimulus set"
NOT_COMPARED = "not compared: different stimulus"
HALF_LSB = 2.0 ** -15
UNROUNDED = Words(cf=XF)        # the CORDIC with its coefficients kept at Q2.22


def bound_rows(configs: list[Config]) -> list[dict]:
    """One row per rotator precision among ``configs`` that has a derivation."""
    by_n: dict[int, list[str]] = {}
    for cfg in configs:
        if cfg.family == "rotator" and rotator_bounds(cfg.n_iter) is not None:
            by_n.setdefault(cfg.n_iter, []).append(cfg.name)
    rows = []
    for n, names in sorted(by_n.items()):
        t = rotator_terms(n)
        cordic = cordic_bounds(n)
        rows.append({"n_iter": n, "configs": " ".join(names), "derivation": DERIVATION["rotator"],
                     "m_n_units": t["m_n_units"], "atan_last_units": t["atan_last_units"],
                     "residual_enumerated_units": t["residual_enumerated_units"],
                     **{k: e(t[k]) for k in ("eps_max_rad", "eps_star_rad", "atan_table_error_rad",
                                             "angle_term_pu", "gain_error", "scaling_rounding_pu",
                                             "shift_error_pu", "output_rounding_pu")},
                     "rotator_ub_pu": e(t["ub_pu"]),
                     "rotator_lb_axis_pu": e(t["lb_pu"]) if t["lb_pu"] > 0 else "none",
                     "cordic_ub_pu": e(cordic.ub), "cordic_coefficient_rounding_pu": e(E_COEF),
                     "ub_difference_cordic_minus_rotator_pu": e(cordic.ub - t["ub_pu"]),
                     "source": BOUND_SOURCE})
    return rows


def _members(names: list[str], family: str, n_iter: int) -> list[str]:
    return [m for m in names if (c := Config.from_name(m)).family == family and c.n_iter == n_iter]


def _pct(count: int, total: int) -> str:
    return f"{100 * count / total:.2f}"


def lower(cordic: float, rotator: float) -> str:
    """The family with the lower peak, or ``equal``."""
    return "rotator" if cordic > rotator else "cordic" if cordic < rotator else "equal"


def overall(orders: list[str]) -> str:
    """The more accurate family: lower or equal everywhere and lower somewhere;
    ``equal`` when equal everywhere; else ``TIE``."""
    winners = set(orders) - {"equal"}
    if not winners:
        return "equal"
    return winners.pop() if len(winners) == 1 else TIE


def group_peak(sets: dict[str, dict], names: tuple[str, ...]) -> float | None:
    """The peak over the union of the named sets that ``sets`` (set -> summary row) has."""
    peaks = [float(sets[n]["peak_abs_err_pu"]) for n in names if n in sets]
    return max(peaks) if peaks else None


def same_stimulus(a: dict[str, dict], b: dict[str, dict]) -> bool:
    """True when two configurations ran identical vectors: equal ``stimulus_sha256`` of
    the axis sweep, the unit disk and the union of all their norm <= 1 sets (so the
    aimed sets they ran are the same ones too)."""
    keys = ("axis_sweep", "unit_disk", COMBINED)
    return all(a.get(k, {}).get("stimulus_sha256")
               and a[k]["stimulus_sha256"] == b.get(k, {}).get("stimulus_sha256") for k in keys)


def comparison_rows(by_set: dict[str, dict[str, dict]], decomposition: dict[str, dict],
                    predictions: dict[str, dict], axis: list) -> list[dict]:
    """``by_set``: config -> stimulus set -> summary row; ``decomposition``,
    ``predictions``: config -> row; ``axis``: (config, role, stimulus, u, v) of the
    axis-sweep archive.  One row per N measured for both families."""
    names = list(by_set)
    codes = {item[0].name: item for item in axis}
    rows = []
    shared = sorted({c.n_iter for c in map(Config.from_name, names) if c.family == "rotator"}
                    & {c.n_iter for c in map(Config.from_name, names) if c.family == "cordic"})
    for n in shared:
        cordic, rotator = _members(names, "cordic", n), _members(names, "rotator", n)
        a, b = cordic[0], rotator[0]
        sa, sb = by_set[a], by_set[b]
        pa, pb = float(sa[COMBINED]["peak_abs_err_pu"]), float(sb[COMBINED]["peak_abs_err_pu"])
        diff = pa - pb
        identical = same_stimulus(sa, sb)
        row = {"n_iter": n, "cordic_configs": " ".join(cordic), "rotator_configs": " ".join(rotator),
               "cordic_peak_pu": e(pa), "rotator_peak_pu": e(pb),
               "difference_cordic_minus_rotator_pu": e(diff),
               "difference_half_output_lsb": f"{diff / HALF_LSB:+.3f}",
               "difference_pct_of_cordic": f"{100 * diff / pa:+.2f}",
               "cordic_predicted_ub_pu": predictions.get(a, {}).get("predicted_ub_pu", ""),
               "rotator_predicted_ub_pu": predictions.get(b, {}).get("predicted_ub_pu", ""),
               "stimulus_identical": "yes" if identical else "no",
               "lower_on_combined": lower(pa, pb)}
        for side, name in (("cordic", a), ("rotator", b)):
            d = decomposition.get(name, {})
            row[f"{side}_axis_peak_pu"] = d.get("measured_peak_pu", "")
            for term in ("phase", "word", "output"):
                row[f"{side}_{term}_term_peak_pu"] = d.get(f"{term}_term_peak_pu", "")
        orders = []
        for key, set_name, members in SET_GROUPS:
            ca, cb = group_peak(sa, members), group_peak(sb, members)
            if ca is None or cb is None:
                continue
            if key != "axis":
                row.update({f"cordic_{key}_peak_pu": e(ca), f"rotator_{key}_peak_pu": e(cb)})
            row[f"difference_{key}_half_output_lsb"] = f"{(ca - cb) / HALF_LSB:+.3f}"
            row[f"lower_on_{set_name}"] = lower(ca, cb)
            orders.append(lower(ca, cb))
        row["more_accurate"] = overall([*orders, row["lower_on_combined"]]) if identical \
            else NOT_COMPARED
        if a in codes and b in codes:
            row.update(axis_agreement(Config.from_name(a), codes[a], codes[b]))
        rows.append(row)
    return rows


def axis_agreement(cordic: Config, cordic_axis: tuple, rotator_axis: tuple) -> dict:
    """Axis-sweep transactions with identical outputs on the rotator (RTL) and on the
    CORDIC: as measured (RTL), and as modelled without the Q2.16 coefficient rounding."""
    stim: Stimulus = rotator_axis[2]
    ru, rv = rotator_axis[3], rotator_axis[4]
    cu, cv = cordic_axis[3], cordic_axis[4]
    mu, mv = outputs(cordic, UNROUNDED, stim)
    total = len(stim)
    measured = int(np.sum((ru == cu) & (rv == cv)))
    unrounded = int(np.sum((ru == mu) & (rv == mv)))
    return {"axis_transactions": total, "axis_identical_to_cordic_rtl": measured,
            "axis_identical_to_cordic_rtl_pct": _pct(measured, total),
            "model_axis_identical_to_cordic_unrounded": unrounded,
            "model_axis_identical_to_cordic_unrounded_pct": _pct(unrounded, total)}


def rotator_precisions(names: list[str]) -> list[int]:
    return sorted({precision(c) for c in map(Config.from_name, names) if c.family == "rotator"})
