"""Measured accuracy joined with synthesised area: the lowest-cost qualifying point per family.

Cost is the total cell area of campaign ``common`` in
``results/synth/synth_summary.csv``: every configuration synthesised with
the same script, library and constraints at one common clock period (read
from ``campaigns.csv``).  A configuration qualifies when its measured peak
error over the vectors of norm <= 1 meets the target and its synthesis met
timing.  A family is an architecture code (``Config.arch``).

Near the timing limit synthesis alone varies the area of identical RTL by a
few percent.  That variation is estimated from the same file as the spread,
(max - min) / mean, of the datapath area, whose RTL is the same in every
configuration; an area difference below it is not an architectural difference.
"""
from __future__ import annotations

from pathlib import Path

from parkfx import Config

from experiments.accuracy_files import read_csv

AREA = "area_total_cell_um2"


def common_clock(synth_dir: Path) -> tuple[str, dict[str, dict]]:
    """Common period (ns, as written) and the campaign-``common`` row of each configuration."""
    campaigns = {r["campaign"]: r for r in read_csv(synth_dir / "campaigns.csv")}
    period = campaigns["common"]["common_period_ns"]
    rows = {r["config"]: r for r in read_csv(synth_dir / "synth_summary.csv")
            if r["campaign"] == "common" and r["period_constraint_ns"] == period}
    return period, rows


def synthesis_variation_pct(synth: dict[str, dict]) -> float:
    areas = [float(r["area_datapath_um2"]) for r in synth.values()]
    return 100 * (max(areas) - min(areas)) / (sum(areas) / len(areas))


def cost_row(cfg: Config, summary: dict, synth: dict | None, period: str) -> dict:
    """``summary``: the ``combined`` row of the main table for ``cfg``."""
    row = {"config": cfg.name, "arch": cfg.arch, "role": summary["role"],
           "measured_peak_pu": summary["peak_abs_err_pu"], "meets_target": summary["meets_target"],
           "latency_cycles": cfg.latency, "ii_cycles": cfg.ii, "common_period_ns": period}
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


def lowest_cost_rows(rows: list[dict], variation_pct: float) -> list[dict]:
    """Per family: the cheapest qualifying configuration, its runner-up and the margin."""
    out = []
    for family in family_order(rows):
        members = [r for r in rows if r["arch"] == family]
        passing = sorted((r for r in members if r["qualifies"] == "yes"), key=lambda r: float(r[AREA]))
        failing = [r["config"] for r in members if r["qualifies"] != "yes"]
        row = {"family": family, "qualifying_by_area": " ".join(r["config"] for r in passing),
               "non_qualifying": " ".join(failing),
               "synthesis_variation_pct": f"{variation_pct:.1f}"}
        if passing:
            best = passing[0]
            row.update({"cheapest_qualifying": best["config"], AREA: best[AREA],
                        "measured_peak_pu": best["measured_peak_pu"],
                        "latency_cycles": best["latency_cycles"], "ii_cycles": best["ii_cycles"],
                        "common_period_ns": best["common_period_ns"]})
        if len(passing) > 1:
            runner = passing[1]
            margin = 100 * (float(runner[AREA]) - float(best[AREA])) / float(best[AREA])
            row.update({"runner_up": runner["config"], "runner_up_area_um2": runner[AREA],
                        "runner_up_peak_pu": runner["measured_peak_pu"],
                        "margin_to_runner_up_pct": f"{margin:.1f}",
                        "margin_exceeds_variation": "yes" if margin > variation_pct else "no"})
        out.append(row)
    cheapest = [float(r[AREA]) for r in out if r.get(AREA)]
    for r in out:
        if r.get(AREA):
            r["area_vs_cheapest_family_pct"] = _pct(float(r[AREA]), min(cheapest))
    return out
