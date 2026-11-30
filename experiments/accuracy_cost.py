"""Measured accuracy joined with synthesised area: the lowest-cost qualifying point per family.

Cost is the total cell area of campaign ``common`` in
``results/synth/synth_summary.csv``: every configuration synthesised with
the same script, library and constraints at one common clock period (read
from ``campaigns.csv``).  A configuration qualifies when its measured peak
error over the tested vectors of norm <= 1 meets the target and its synthesis
met timing.  A family is an architecture code (``Config.arch``).

Whether the cheapest qualifying point is really cheaper than the next one is
judged on two pieces of evidence from the same synthesis campaign, both in
um^2 so that nothing is compared across different bases:

* single-run noise: synthesis alone varies the area of identical RTL near the
  timing limit.  The datapath RTL is the same in every configuration, so the
  spread (max - min) of its area estimates that noise;
* the family trend: a least-squares line of total area against the precision
  number of the configuration name (ROM intervals, iterations) over every
  member of the family in the synthesis campaign, measured for accuracy or not.  When its slope is not significantly
  different from zero (two-sided p >= ``TREND_P``), the family's area does not
  measurably depend on precision, and a single-run difference between two
  members is not an architectural difference.

The cheapest point is "resolved" only when its margin over the runner-up
exceeds the datapath spread and the family area tracks precision.
"""
from __future__ import annotations

from pathlib import Path

from scipy import stats

from parkfx import Config

from experiments.accuracy_files import read_csv
from experiments.accuracy_metrics import precision

AREA = "area_total_cell_um2"
TREND_P = 0.05
MIN_TREND_POINTS = 3


def common_clock(synth_dir: Path) -> tuple[str, dict[str, dict]]:
    """Common period (ns, as written) and the campaign-``common`` row of each configuration."""
    campaigns = {r["campaign"]: r for r in read_csv(synth_dir / "campaigns.csv")}
    period = campaigns["common"]["common_period_ns"]
    rows = {r["config"]: r for r in read_csv(synth_dir / "synth_summary.csv")
            if r["campaign"] == "common" and r["period_constraint_ns"] == period}
    return period, rows


def datapath_spread_um2(synth: dict[str, dict]) -> float:
    """max - min of the datapath area, whose RTL is identical in every configuration."""
    areas = [float(r["area_datapath_um2"]) for r in synth.values()]
    return max(areas) - min(areas)


def cost_row(cfg: Config, summary: dict, synth: dict | None, period: str) -> dict:
    """``summary``: the ``combined`` row of the main table for ``cfg``."""
    row = {"config": cfg.name, "arch": cfg.arch, "role": summary["role"],
           "measured_peak_pu": summary["peak_abs_err_pu"], "meets_target": summary["meets_target"],
           "latency_contract": cfg.latency, "latency_observed": summary["latency_observed"],
           "ii_contract": cfg.ii, "accept_interval_observed": summary["accept_interval_observed"],
           "common_period_ns": period}
    if synth is None:
        return {**row, "timing_met": "no synthesis row", "qualifies": "no"}
    qualifies = summary["meets_target"] == "pass" and synth["met"] == "yes"
    return {**row, "timing_met": synth["met"], AREA: synth[AREA],
            "area_trig_engine_um2": synth["area_trig_engine_um2"],
            "area_rom_um2": synth["area_rom_um2"], "area_datapath_um2": synth["area_datapath_um2"],
            "ff_count": synth["ff_count"], "dc_version": synth["dc_version"],
            "library": synth["library"], "qualifies": "yes" if qualifies else "no"}


def _pct(a: float, b: float) -> str:
    return f"{100 * (a - b) / b:.1f}"


def family_order(rows: list[dict]) -> list[str]:
    """Architectures in ARCH-code order (``Config.arch_code``)."""
    codes = {r["arch"]: Config.from_name(r["config"]).arch_code for r in rows}
    return sorted(codes, key=codes.get)


def family_trend(synth: dict[str, dict], family: str) -> dict:
    """Least-squares total area against precision number over the family's
    synthesised configurations; blank with fewer than ``MIN_TREND_POINTS`` of them."""
    points = sorted((precision(Config.from_name(name)), float(r[AREA]))
                    for name, r in synth.items() if r["arch"] == family)
    if len(points) < MIN_TREND_POINTS:
        return {}
    fit = stats.linregress(*zip(*points))
    return {"family_points": len(points),
            "family_slope_um2_per_unit": f"{fit.slope:.1f}",
            "family_slope_stderr_um2": f"{fit.stderr:.1f}",
            "family_fit_r2": f"{fit.rvalue ** 2:.4f}",
            "family_slope_p_value": f"{fit.pvalue:.2g}",
            "family_area_tracks_precision": "yes" if fit.pvalue < TREND_P else "no"}


def runner_up_fields(best: dict, runner: dict, spread: float, trend: dict) -> dict:
    """The next qualifying configuration by area and whether the margin to it is resolved."""
    margin = float(runner[AREA]) - float(best[AREA])
    exceeds = margin > spread
    resolved = exceeds and trend.get("family_area_tracks_precision") != "no"
    return {"runner_up": runner["config"], "runner_up_area_um2": runner[AREA],
            "runner_up_peak_pu": runner["measured_peak_pu"],
            "margin_to_runner_up_um2": f"{margin:.2f}",
            "margin_to_runner_up_pct": _pct(float(runner[AREA]), float(best[AREA])),
            "margin_exceeds_datapath_spread": "yes" if exceeds else "no",
            "cheapest_resolved": "yes" if resolved else "no"}


def lowest_cost_rows(rows: list[dict], synth: dict[str, dict]) -> list[dict]:
    """Per family: the cheapest qualifying configuration, its runner-up, the margin,
    the family trend, and the members that do not qualify or were not synthesised."""
    spread_um2 = datapath_spread_um2(synth)
    out = []
    for family in family_order(rows):
        members = [r for r in rows if r["arch"] == family]
        passing = sorted((r for r in members if r["qualifies"] == "yes"), key=lambda r: float(r[AREA]))
        trend = family_trend(synth, family)
        row = {"family": family, "qualifying_by_area": " ".join(r["config"] for r in passing),
               "non_qualifying": " ".join(r["config"] for r in members if r["qualifies"] != "yes"),
               "not_synthesised": " ".join(r["config"] for r in members if not r.get(AREA)),
               "datapath_spread_um2": f"{spread_um2:.2f}", **trend}
        if passing:
            best = passing[0]
            row.update({"cheapest_qualifying": best["config"], AREA: best[AREA],
                        "measured_peak_pu": best["measured_peak_pu"],
                        "latency_contract": best["latency_contract"],
                        "ii_contract": best["ii_contract"],
                        "common_period_ns": best["common_period_ns"]})
        if len(passing) > 1:
            row.update(runner_up_fields(passing[0], passing[1], spread_um2, trend))
        out.append(row)
    cheapest = [float(r[AREA]) for r in out if r.get(AREA)]
    for r in out:
        if r.get(AREA):
            r["area_vs_cheapest_family_pct"] = _pct(float(r[AREA]), min(cheapest))
    return out
