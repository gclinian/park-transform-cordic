"""Derived tables, computed from the joined design table only.

* ``pareto_time``: area against time per transform (II x period), each
  configuration at its own achieved post-synthesis clock;
* ``pareto_latency``: area against latency in ns at the same clocks (the
  cost of one isolated transform, which is what a single feedback loop pays);
* ``pareto_ii``: area at the common clock against II in cycles;
* ``cost_accuracy`` and ``cheapest``: area at the common clock against the
  measured peak error, per architecture, and the cheapest configuration of
  each that meets the accuracy target;
* ``defaults``: the five default designs, post-synthesis and post-route.

Fronts are computed over the configurations that meet the accuracy target;
the others are listed with the status ``fails the accuracy target``. The
variants (HOLD_COEF = 0, input paths untimed) are ablations and stay out of
every front.
"""
from __future__ import annotations

from analysis import pareto
from analysis.thresholds import Thresholds

NOT_QUALIFIED = "fails the accuracy target"
NO_COMMON = "no run at the common clock"
ARCH_ORDER = ("lut", "fold", "pipe", "rfold", "rpipe")
STATUS_ORDER = (pareto.FRONT, pareto.TIED, pareto.FRONT_BY_TIE, pareto.DOMINATED, NOT_QUALIFIED, NO_COMMON)


def f(row: dict, col: str) -> float:
    return float(row[col])


def manifest_rows(designs: list[dict]) -> list[dict]:
    return [r for r in designs if not r["variant"]]


def qualifies(row: dict) -> bool:
    return row["acc_meets_target"] == "pass"


def _front_table(designs, xcol, ycol, tol_x, tol_y, extra_cols, require=None, missing_status=NO_COMMON):
    rows = manifest_rows(designs)
    have = [r for r in rows if r[xcol] and r[ycol] and (require is None or require(r))]
    pts = [pareto.Point(r["config"], f(r, xcol), f(r, ycol)) for r in have if qualifies(r)]
    verdicts = pareto.classify(pts, tol_x, tol_y)
    out = []
    for r in rows:
        v = verdicts.get(r["config"])
        if v is not None:
            status = v.status
        elif r in have:
            status = NOT_QUALIFIED
        else:
            status = missing_status
        out.append({
            "config": r["config"], "arch": r["arch"], "unroll": r["unroll"], "default_design": r["default_design"],
            **{c: r[c] for c in extra_cols},
            "x": r[xcol] if r in have else "", "y": r[ycol] if r in have else "",
            "acc_peak_err_pu": r["acc_peak_err_pu"], "acc_meets_target": r["acc_meets_target"],
            "exact_front": "" if v is None else ("yes" if v.exact_front else "no"),
            "status": status,
            "not_excluded": "" if v is None else ("yes" if v.not_excluded else "no"),
            "dominated_beyond_variation_by": "" if v is None else " ".join(v.dominated_by),
            "tied_in_both_with": "" if v is None else " ".join(v.ties),
        })
    out.sort(key=lambda o: (STATUS_ORDER.index(o["status"]), float(o["x"]) if o["x"] else 1e30,
                            float(o["y"]) if o["y"] else 1e30, o["config"]))
    return out


def pareto_time(designs, th: Thresholds) -> list[dict]:
    t = _front_table(designs, "time_per_transform_ns", "syn_ach_area_um2", th.period_pct, th.area_pct,
                     ["cyc_ii_cycles", "syn_ach_period_ns"])
    for o in t:
        o["time_per_transform_ns"], o["syn_ach_area_um2"] = o.pop("x"), o.pop("y")
    return t


def pareto_latency(designs, th: Thresholds) -> list[dict]:
    t = _front_table(designs, "latency_ns", "syn_ach_area_um2", th.period_pct, th.area_pct,
                     ["cyc_latency_cycles", "syn_ach_period_ns"])
    for o in t:
        o["latency_ns"], o["syn_ach_area_um2"] = o.pop("x"), o.pop("y")
    return t


def pareto_ii(designs, th: Thresholds) -> list[dict]:
    t = _front_table(designs, "cyc_ii_cycles", "syn_common_area_um2", 0.0, th.area_pct,
                     ["syn_common_period_ns", "syn_common_campaign"],
                     require=lambda r: r["syn_common_met"] == "yes")
    for o in t:
        o["cyc_ii_cycles"], o["syn_common_area_um2"] = o.pop("x"), o.pop("y")
    return t


def common_clock_rows(designs) -> list[dict]:
    return [r for r in manifest_rows(designs) if r["syn_common_met"] == "yes"]


def cheapest(designs, th: Thresholds) -> list[dict]:
    """Per architecture: the cheapest qualifying configuration at the common clock."""
    out = []
    rows = common_clock_rows(designs)
    for arch in ARCH_ORDER:
        mine = [r for r in rows if r["arch"] == arch and qualifies(r)]
        costs = {r["config"]: f(r, "syn_common_area_um2") for r in mine}
        c = pareto.cheapest(costs, th.area_pct)
        best = next(r for r in mine if r["config"] == c.key)
        failing = [r["config"] for r in rows if r["arch"] == arch and not qualifies(r)]
        out.append({
            "arch": arch, "cheapest": c.key, "syn_common_area_um2": best["syn_common_area_um2"],
            "acc_peak_err_pu": best["acc_peak_err_pu"], "cyc_latency_cycles": best["cyc_latency_cycles"],
            "cyc_ii_cycles": best["cyc_ii_cycles"], "runner_up": c.runner_up or "",
            "runner_up_area_um2": "" if c.runner_up is None else next(
                r["syn_common_area_um2"] for r in mine if r["config"] == c.runner_up),
            "margin_pct": "" if c.margin_pct is None else f"{c.margin_pct:.2f}",
            "area_threshold_pct": f"{th.area_pct:.2f}",
            "resolved": "yes" if c.resolved else "no",
            "tied_with": " ".join(c.tied_with),
            "qualifying": " ".join(sorted(costs, key=lambda k: (costs[k], k))),
            "failing_target": " ".join(failing),
        })
    return out


def cost_accuracy(designs, th: Thresholds) -> list[dict]:
    rows = common_clock_rows(designs)
    best = {c["arch"]: c for c in cheapest(designs, th)}
    out = []
    for arch in ARCH_ORDER:
        for r in sorted((r for r in rows if r["arch"] == arch), key=lambda r: (int(r["precision"]), r["unroll"])):
            b = best[arch]
            role = ("cheapest" if r["config"] == b["cheapest"] else
                    "tied with the cheapest" if r["config"] in b["tied_with"].split() else
                    NOT_QUALIFIED if not qualifies(r) else "costs more")
            out.append({"arch": arch, "config": r["config"], "precision_parameter": r["precision_parameter"],
                        "precision": r["precision"], "unroll": r["unroll"], "default_design": r["default_design"],
                        "acc_peak_err_pu": r["acc_peak_err_pu"], "acc_target_pu": r["acc_target_pu"],
                        "acc_meets_target": r["acc_meets_target"], "acc_measured_on": r["acc_measured_on"],
                        "syn_common_area_um2": r["syn_common_area_um2"],
                        "area_vs_cheapest_pct": f"{100 * (f(r, 'syn_common_area_um2') / float(b['syn_common_area_um2']) - 1):.2f}",
                        "role": role})
    return out


def defaults(designs) -> list[dict]:
    """The five default designs, post-synthesis and post-route side by side."""
    out = []
    for r in designs:
        if r["default_design"] != "yes":
            continue
        ii = int(r["cyc_ii_cycles"])
        out.append({"config": r["config"], "arch": r["arch"], "stage": "post-synthesis",
                    "clock_period_ns": r["gls_period_ns"], "cell_area_um2": r["syn_common_area_um2"],
                    "time_per_transform_ns": f"{ii * f(r, 'gls_period_ns'):.3f}",
                    "energy_per_transform_pj": r["gls_energy_per_transform_pj"],
                    "dynamic_energy_per_transform_pj": r["gls_dynamic_energy_per_transform_pj"],
                    "stream_power_uw": r["gls_stream_power_uw"], "robot_duty_power_uw": r["gls_duty_power_uw"],
                    "energy_source": "results/gls (Design Compiler report_power, gate-level activity)"})
        out.append({"config": r["config"], "arch": r["arch"], "stage": "post-route",
                    "clock_period_ns": r["pnr_common_period_ns"], "cell_area_um2": r["pnr_cell_area_um2"],
                    "time_per_transform_ns": f"{ii * f(r, 'pnr_common_period_ns'):.3f}",
                    "energy_per_transform_pj": r["pnr_energy_per_transform_pj"],
                    "dynamic_energy_per_transform_pj": r["pnr_dynamic_energy_per_transform_pj"],
                    "stream_power_uw": r["pnr_stream_power_uw"], "robot_duty_power_uw": "",
                    "energy_source": "results/pnr (PrimePower, routed-netlist activity)"})
    return out
