"""The variation thresholds below which a difference is called a tie.

The synthesis track measures how far Design Compiler results differ between
configurations that the architecture says should cost the same
(``results/synth/variation.csv``) and calls a smaller difference a tie.
Repeated runs of one configuration are identical (``rerun_check.csv``), so a
threshold is a spread between configurations, not run-to-run noise. This module is the
only place that reads that file: its rows and columns are being revised, and
a revision should need a change here and nowhere else.

A tie is decided on the relative difference ``|a - b| / min(a, b)``, the same
form as the spread ``(max - min) / min`` the threshold is measured as, and a
difference equal to the threshold counts as a tie.
"""
from __future__ import annotations

from dataclasses import dataclass

from analysis.sources import Sources

VARIATION_FILE = "results/synth/variation.csv"


class ThresholdSchemaError(RuntimeError):
    """``variation.csv`` no longer has the rows or columns read here."""


@dataclass(frozen=True)
class Thresholds:
    """Relative thresholds in percent and where each came from."""

    area_pct: float
    period_pct: float
    area_set: str
    period_set: str
    area_basis: str
    period_basis: str
    source: str = VARIATION_FILE
    area_why: str = ""          # why the set's members are expected to be equal, as variation.csv says
    period_why: str = ""

    def describe(self, quantity: str) -> str:
        if quantity == "area":
            return f"{self.area_set} ({self.area_basis})"
        return f"{self.period_set} ({self.period_basis})"


def _quantity(row: dict[str, str]) -> str:
    q = row.get("quantity", "").lower()
    if q.startswith("area"):
        return "area"
    if q.startswith("period"):
        return "period"
    return ""


def _threshold(rows: list[dict[str, str]], quantity: str) -> tuple[float, str, str, str]:
    mine = [r for r in rows if _quantity(r) == quantity]
    if not mine:
        raise ThresholdSchemaError(f"{VARIATION_FILE}: no row with quantity '{quantity}...'; "
                                   "update analysis/thresholds.py to the file's new layout")
    if "threshold_pct" not in mine[0]:
        raise ThresholdSchemaError(f"{VARIATION_FILE}: no column threshold_pct; "
                                   "update analysis/thresholds.py to the file's new layout")
    stated = {float(r["threshold_pct"]) for r in mine}
    if len(stated) != 1:
        raise ThresholdSchemaError(f"{VARIATION_FILE}: {quantity} rows state different thresholds {sorted(stated)}")
    value = stated.pop()
    setter = [r for r in mine if r.get("sets_threshold", "").strip().lower() == "yes"]
    if len(setter) == 1 and {"min", "max"} <= setter[0].keys():
        lo, hi = float(setter[0]["min"]), float(setter[0]["max"])
        exact = 100.0 * (hi - lo) / lo
        # The stated value is the spread printed to one decimal: use the
        # unrounded spread when it rounds to the stated value, so that a
        # member at the edge of the set it was measured on is a tie with the
        # other edge.
        if abs(exact - value) <= 0.05 + 1e-9:
            return exact, setter[0].get("set", ""), (
                f"spread (max - min) / min of that set, {setter[0].get('min_config', '')} to "
                f"{setter[0].get('max_config', '')}, unrounded"), setter[0].get("why_equal", "")
    name = setter[0].get("set", "") if len(setter) == 1 else "; ".join(r.get("set", "") for r in mine)
    why = setter[0].get("why_equal", "") if len(setter) == 1 else ""
    return value, name, "threshold_pct as stated", why


def variation_thresholds(src: Sources) -> Thresholds:
    """Area and achieved-period thresholds, read from ``variation.csv``."""
    rows = src.csv(VARIATION_FILE)
    area, area_set, area_basis, area_why = _threshold(rows, "area")
    period, period_set, period_basis, period_why = _threshold(rows, "period")
    return Thresholds(area, period, area_set, period_set, area_basis, period_basis, area_why=area_why,
                      period_why=period_why)


def rel_diff_pct(a: float, b: float) -> float:
    """``|a - b| / min(a, b)`` in percent."""
    lo = min(a, b)
    return 100.0 * abs(a - b) / lo if lo > 0 else float("inf")


def is_tie(a: float, b: float, pct: float) -> bool:
    """Whether ``a`` and ``b`` differ by no more than ``pct`` percent."""
    return rel_diff_pct(a, b) <= pct + 1e-9
