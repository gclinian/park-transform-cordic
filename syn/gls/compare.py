#!/usr/bin/env python3
"""Architecture comparisons from the gate-level power results.

    python syn/gls/compare.py

Reads the tables that syn/gls/netlists.py and power.py wrote in results/gls/
and, for the synthesis trade-offs, results/synth/performance.csv and
achieved_clock_ablation.csv when they run; it measures nothing itself.
Writes:

  hold.csv            the register after the rotation with and without the hold
                      (HOLD_COEF = 1 against 0, docs/DESIGN.md 3.5 and 9.2) for
                      fold14 and rfold14: toggles of that register's outputs,
                      energy per transform of the parts it drives, total energy
                      per transform, robot-duty power and cell area, each for
                      both settings and their difference; and the same
                      differences split into the parts the hold changes (its
                      logic for area and leakage; the register, its logic and
                      what it drives for dynamic power, HOLD_PARTS) and the
                      rest of the core, whose RTL and activity are the same in
                      both settings, so that its difference is the variation
                      between two synthesis runs of the same RTL
  hold_rate.csv       the transform rate above which the hold lowers average
                      power: the robot-duty measurement of both settings
                      extrapolated with the stream's dynamic energy saving,
                      for the whole core and for the parts the hold changes
  hold_prediction.csv the earlier prediction of the hold's saving against the
                      measurement: the rule of the earlier report (datapath
                      energy with the hold = the datapath's leakage and idle
                      dynamic energy + the data-dependent datapath energy of
                      the cheapest other datapath core), applied to the earlier
                      revision's committed results (git, EARLIER_REVISION) and
                      to this revision's HOLD_COEF = 0 measurement, next to the
                      HOLD_COEF = 1 measurement
  rotator.csv         rfold14 against fold14 and rpipe14 against pipe14:
                      energy per transform, its split into switching, internal,
                      leakage and clock net and into the parts of
                      energy_parts.csv, robot-duty power, area, flip-flops, II
  energy_area_time.csv  per netlist: area, time per transform and energy per
                      transform at the common clock, with the achieved clock
                      and time per transform of the synthesis results
  compare_record.json the files read, their SHA-256, and whether results/synth
                      describes the RTL the netlists were synthesised from

Every energy and power number is an ESTIMATE (see power.py); toggle counts
are measured; areas are Design Compiler's post-synthesis cell areas of the
netlists simulated.
"""
from __future__ import annotations

import csv
import io
import subprocess
from collections import defaultdict

import glslib
import variation as tie_rule   # syn/variation.py (glslib puts syn/ on the path)

R = glslib.RESULTS
# The commit whose results/gls/ held the measurement of the folded engine
# without the hold, and the prediction made from it (RTL before the
# single-adder recoding and before HOLD_COEF existed).
EARLIER_REVISION = "a61cf54"
HOLD_PAIRS = (("fold14", "fold14-hold0"), ("rfold14", "rfold14-hold0"))
# What the hold changes (docs/DESIGN.md 3.5, 9.2).  Its structure: the logic
# in front of the register after the rotation, where it adds a recirculating
# multiplexer per held bit (the post-rotation logic there is the same RTL,
# synthesised again).  Its activity: that register, its logic, and in a core
# with the datapath the datapath it feeds.  Every other part has the same RTL
# and the same inputs in both settings.
HOLD_STRUCTURE_PARTS = ("result_logic",)
HOLD_ACTIVITY_PARTS = ("result_register", "result_logic")
DATAPATH_PARTS = ("multipliers", "datapath_sums", "datapath_registers")
# Groups of parts for the rotator comparison.
PART_GROUPS = {"rotation_loop": ("rotation_logic", "rotation_registers"),
               "datapath": DATAPATH_PARTS,
               "result": ("result_register", "result_logic")}
ROTATOR_PAIRS = (("fold14", "rfold14"), ("pipe14", "rpipe14"))
PART_ORDER = ("multipliers", "datapath_sums", "result_logic", "input_logic", "rotation_logic", "other_logic",
              "datapath_registers", "result_register", "rotation_registers", "other_registers", "clock_net")
# Synthesis tables whose rows describe the configurations this track measures.
SYNTH_TABLES = ("performance.csv", "achieved_clock_ablation.csv", "rtl_sources.csv", "variation.csv")


def fnum(text: str | float | None, digits: int = 2) -> str:
    return "" if text in (None, "") else f"{float(text):.{digits}f}"


def by_key(rows: list[dict], *keys: str) -> dict[tuple, dict]:
    return {tuple(r[k] for k in keys): r for r in rows}


# --------------------------------------------------------------------------
# Inputs
# --------------------------------------------------------------------------

class Results:
    """The results/gls tables of this revision, indexed."""

    def __init__(self) -> None:
        self.power = by_key(glslib.read_csv(R / "power.csv"), "config", "workload")
        self.blocks = glslib.read_csv(R / "block_energy.csv")
        self.inputs = by_key(glslib.read_csv(R / "datapath_inputs.csv"), "config", "port")
        self.ports = by_key(glslib.read_csv(R / "port_toggles.csv"), "config", "port")
        self.parts = by_key(glslib.read_csv(R / "energy_parts.csv"), "config", "workload", "part")
        self.netlist = {(r["config"], r["quantity"]): r["rerun"] for r in glslib.read_csv(R / "netlist_check.csv")}
        self.configs = list(dict.fromkeys(c for c, _ in self.power))

    def has(self, config: str) -> bool:
        return (config, "stream") in self.power

    def energy(self, config: str, column: str = "est_energy_per_transform_pj") -> float:
        return float(self.power[config, "stream"][column])

    def duty_uw(self, config: str) -> float:
        return float(self.power[config, "duty"]["est_total_uw"])

    def block_energy(self, config: str, design_prefix: str) -> float | None:
        for b in self.blocks:
            if b["config"] == config and b["design"].startswith(design_prefix):
                return float(b["est_energy_per_transform_pj"])
        return None

    def part(self, config: str, part: str, workload: str = "stream") -> float:
        row = self.parts.get((config, workload, part))
        if row is None:
            return 0.0
        return float(row["est_energy_per_transform_pj" if workload == "stream" else "est_total_uw"])

    def to_pj(self, config: str) -> float:
        """pJ per transform for 1 uW in the stream (clock period x II)."""
        return int(self.power[config, "stream"]["clock_period_ps"]) / 1000 * glslib.design(config).ii / 1000

    def part_value(self, config: str, part: str, quantity: str, workload: str = "stream") -> float:
        """One quantity of a part (energy_parts.csv): area_um2, or the
        dynamic, leakage or total power (uW) in ``workload``; 0 for a part
        the core does not have."""
        row = self.parts.get((config, workload, part))
        if row is None:
            return 0.0
        if quantity == "area_um2":
            return float(row.get("area_um2") or 0.0)
        dynamic = float(row["est_internal_uw"]) + float(row["est_switching_uw"])
        leakage = float(row.get("est_leakage_uw") or 0.0)
        return {"dynamic_uw": dynamic, "leakage_uw": leakage, "total_uw": dynamic + leakage}[quantity]

    def parts_sum(self, config: str, parts: tuple[str, ...], quantity: str, workload: str = "stream") -> float:
        return sum(self.part_value(config, p, quantity, workload) for p in parts)

    def all_parts(self, config: str) -> tuple[str, ...]:
        return tuple(p for c, w, p in self.parts if c == config and w == "stream")

    def part_dynamic(self, config: str, part: str) -> float:
        """Dynamic (internal + switching) energy per transform of a part in the stream (pJ)."""
        row = self.parts.get((config, "stream", part))
        if row is None:
            return 0.0
        uw = float(row["est_internal_uw"]) + float(row["est_switching_uw"])
        return uw * int(self.power[config, "stream"]["clock_period_ps"]) / 1000 * glslib.design(config).ii / 1000

    def duty_rate(self, config: str) -> float:
        """Transforms per second of the duty workload."""
        row = self.power[config, "duty"]
        return int(row["transforms_in_window"]) / (int(row["window_cycles"]) * int(row["clock_period_ps"]) * 1e-12)

    def coef_toggles(self, config: str) -> float | None:
        if (config, "in_cos") not in self.inputs:
            return None
        return sum(float(self.inputs[config, p]["toggles_per_transform"]) for p in ("in_cos", "in_sin"))

    def output_toggles(self, config: str) -> float:
        return sum(float(self.ports[config, p]["toggles_per_transform"]) for p in ("u", "v"))

    def area(self, config: str) -> float:
        return float(self.netlist[config, "area_total_cell_um2"])

    def leakage_energy(self, config: str) -> float:
        row = self.power[config, "stream"]
        cfg = glslib.design(config)
        return float(row["est_leakage_uw"]) * int(row["clock_period_ps"]) / 1000 * cfg.ii / 1000


def earlier_tables() -> dict[str, list[dict]] | None:
    """power.csv, block_energy.csv and datapath_inputs.csv of results/gls at
    EARLIER_REVISION, or None when git cannot show them."""
    out = {}
    for name in ("power.csv", "block_energy.csv", "datapath_inputs.csv"):
        result = subprocess.run(["git", "show", f"{EARLIER_REVISION}:results/gls/{name}"], cwd=glslib.ROOT,
                                capture_output=True, text=True)
        if result.returncode != 0:
            return None
        out[name] = list(csv.DictReader(io.StringIO(result.stdout)))
    return out


def synth_revision(measured: dict[str, str]) -> dict[str, object]:
    """Whether every campaign of results/synth/rtl_sources.csv synthesised the
    RTL the measured netlists were made from."""
    campaigns = sorted({r["campaign"] for r in glslib.read_csv(glslib.SYNTH_RESULTS / "rtl_sources.csv")})
    differing = [c for c in campaigns if glslib.synth_rtl(c) != measured]
    return {"campaigns": campaigns, "differing": differing, "same_rtl": not differing}


# --------------------------------------------------------------------------
# Tables
# --------------------------------------------------------------------------

def diff_row(pair: str, register: str, key: str, quantity: str, unit: str, kind: str, hold0: float | None,
             hold1: float | None, source: str, digits: int = 2, core: float | None = None,
             part_set: str = "") -> dict:
    """One row of hold.csv.  ``core`` is the whole core's value of the same
    quantity without the hold, against which change_pct_of_core is taken;
    ``part_set`` names the parts a part-level row sums."""
    change = None if hold0 is None or hold1 is None else hold1 - hold0
    return {"pair": pair, "register": register, "key": key, "quantity": quantity, "unit": unit, "kind": kind,
            "hold_coef_0": fnum(hold0, digits), "hold_coef_1": fnum(hold1, digits),
            "hold1_minus_hold0": fnum(change, digits),
            "change_pct": fnum(100 * change / hold0, 1) if change is not None and hold0 else "",
            "source": source,
            "change_pct_of_core": fnum(100 * change / core, 2) if change is not None and core else "",
            "part_set": part_set}


def hold_activity_parts(config: str) -> tuple[str, ...]:
    """Parts whose activity the hold changes: the register after the
    rotation, its logic and, in a core with the datapath, the datapath."""
    return HOLD_ACTIVITY_PARTS + (DATAPATH_PARTS if glslib.design(config).has_datapath else ())


def hold_split(res: "Results", config: str) -> dict[str, float]:
    """The quantities of ``config`` that the hold changes, and the whole core
    (the rest of the core is whole minus hold; the clock net is in the rest).

    The hold's standing cost is the leakage and idle (duty) dynamic power of
    the structure it adds, HOLD_STRUCTURE_PARTS.  Its effect per transform is
    the data-dependent dynamic energy of the activity parts: their dynamic
    power in the stream minus that at the duty, times clock period x II (the
    split of block_energy.csv).  The activity parts' idle dynamic power, mostly
    their flip-flops' clock pins, does not depend on the hold (every held
    register sees D = Q when the core is idle, with the hold or without), so
    a difference there is the cell choice of two synthesis runs and counts as
    rest.  Robot-duty power the hold changes = standing cost + duty rate x the
    data-dependent energy of the activity parts outside the structure (whose
    duty power is already in the standing cost)."""
    structure, activity = HOLD_STRUCTURE_PARTS, hold_activity_parts(config)
    pj = res.to_pj(config)
    dyn = lambda parts, w: res.parts_sum(config, parts, "dynamic_uw", w)  # noqa: E731
    leak = lambda parts, w: res.parts_sum(config, parts, "leakage_uw", w)  # noqa: E731
    data_pj = lambda parts: (dyn(parts, "stream") - dyn(parts, "duty")) * pj  # noqa: E731
    outside = tuple(q for q in activity if q not in structure)
    return {
        "area_hold": res.parts_sum(config, structure, "area_um2"),
        "area_core": res.area(config),
        "leakage_hold_uw": leak(structure, "duty"),
        "leakage_core_uw": float(res.power[config, "duty"]["est_leakage_uw"]),
        "dynamic_hold_pj": data_pj(activity),
        "dynamic_core_pj": res.energy(config, "est_dynamic_energy_per_transform_pj"),
        "total_hold_pj": data_pj(activity) + (leak(structure, "stream") + dyn(structure, "duty")) * pj,
        "total_core_pj": res.energy(config),
        "duty_hold_uw": leak(structure, "duty") + dyn(structure, "duty") + res.duty_rate(config) * data_pj(outside) * 1e-6,
        "duty_core_uw": res.duty_uw(config),
    }


def hold_rows(res: Results) -> list[dict]:
    rows = []
    for held, every in HOLD_PAIRS:
        if not (res.has(held) and res.has(every)):
            continue
        cfg = glslib.design(held)
        register = ("coefficient register (out_cos, out_sin and aligned copies)" if cfg.has_datapath
                    else "output register (u, v)")

        def add(key, quantity, unit, kind, hold0, hold1, source, digits=2, core=None, part_set=""):
            rows.append(diff_row(held, register, key, quantity, unit, kind, hold0, hold1, source, digits,
                                 core, part_set))

        if cfg.has_datapath:
            add("coef_toggles", "datapath coefficient-input toggles per transform (in_cos + in_sin)", "toggles",
                "measured", res.coef_toggles(every), res.coef_toggles(held), "datapath_inputs.csv")
        add("output_toggles", "output toggles per transform (u + v)", "toggles", "measured",
            res.output_toggles(every), res.output_toggles(held), "port_toggles.csv")
        if cfg.has_datapath:
            add("datapath_pj", "datapath energy per transform (u_dp)", "pJ", "estimate",
                res.block_energy(every, "park_datapath"), res.block_energy(held, "park_datapath"),
                "block_energy.csv")
            add("multipliers_pj", "multiplier energy per transform", "pJ", "estimate",
                res.part(every, "multipliers"), res.part(held, "multipliers"), "energy_parts.csv")
        for part, label in (("result_register", "register after the rotation"),
                            ("result_logic", "logic in front of it (post-rotation, hold multiplexers)")):
            add(f"{part}_pj", f"energy per transform: {label}", "pJ", "estimate",
                res.part(every, part), res.part(held, part), "energy_parts.csv", digits=3)
        add("total_pj", "total energy per transform", "pJ", "estimate", res.energy(every), res.energy(held),
            "power.csv")
        add("dynamic_pj", "dynamic energy per transform", "pJ", "estimate",
            res.energy(every, "est_dynamic_energy_per_transform_pj"),
            res.energy(held, "est_dynamic_energy_per_transform_pj"), "power.csv")
        add("leakage_pj", "leakage energy per transform", "pJ", "estimate",
            res.leakage_energy(every), res.leakage_energy(held), "power.csv")
        add("duty_uw", "average power at the robot duty (2 transforms per 100 us)", "uW", "estimate",
            res.duty_uw(every), res.duty_uw(held), "power.csv", digits=1)
        duty = lambda c, col: float(res.power[c, "duty"][col])  # noqa: E731
        add("duty_leakage_uw", "leakage power at the robot duty", "uW", "estimate",
            duty(every, "est_leakage_uw"), duty(held, "est_leakage_uw"), "power.csv", digits=1)
        add("duty_dynamic_uw", "dynamic power at the robot duty, clock net included", "uW", "estimate",
            duty(every, "est_dynamic_uw"), duty(held, "est_dynamic_uw"), "power.csv", digits=1)
        add("area_um2", "cell area at the common clock", "um^2", "synthesis", res.area(every), res.area(held),
            "netlist_check.csv")
        for key, quantity, column in (("cells", "cells", "total_cells"), ("ff", "flip-flops", "ff_count")):
            add(key, quantity, "count", "synthesis", float(res.netlist[every, column]),
                float(res.netlist[held, column]), "netlist_check.csv", digits=0)
        # The same differences, split into the parts the hold changes and the rest of the core.
        h0, h1 = hold_split(res, every), hold_split(res, held)
        structure = " + ".join(HOLD_STRUCTURE_PARTS)
        activity = " + ".join(hold_activity_parts(held))
        what = "the register, its logic" + (" and the datapath" if cfg.has_datapath else "")
        for key, quantity, unit, kind, name, digits, parts in (
                ("area", "cell area of the logic in front of the register (post-rotation; with the hold, "
                 "its multiplexers)", "um^2", "synthesis", "area", 2, structure),
                ("duty_leakage", "leakage power of that logic at the robot duty", "uW", "estimate", "leakage",
                 2, structure),
                ("dynamic", f"data-dependent dynamic energy per transform (stream minus duty level) of {what}",
                 "pJ", "estimate", "dynamic", 2, activity),
                ("total", f"energy per transform the hold changes: data-dependent dynamic energy of {what}, "
                 "leakage and idle dynamic power of the logic in front of the register", "pJ", "estimate", "total",
                 2, f"data-dependent: {activity}; leakage and idle: {structure}"),
                ("duty", "robot-duty power the hold changes: leakage and idle dynamic power of the logic in front "
                 f"of the register, plus the duty rate times the data-dependent energy of {what}", "uW",
                 "estimate", "duty", 2, f"leakage and idle: {structure}; data-dependent: {activity}")):
            suffix = {"area": "", "leakage": "_uw", "dynamic": "_pj", "total": "_pj", "duty": "_uw"}[name]
            hold_key, core_key = f"{name}_hold{suffix}", f"{name}_core{suffix}"
            add(f"{key}_hold_{unit.replace('^2', '2').lower()}", quantity, unit, kind, h0[hold_key], h1[hold_key],
                "energy_parts.csv", digits, core=h0[core_key], part_set=parts)
            add(f"{key}_elsewhere_{unit.replace('^2', '2').lower()}",
                "the same, rest of the core (same RTL and activity in both settings)", unit, kind,
                h0[core_key] - h0[hold_key], h1[core_key] - h1[hold_key], "energy_parts.csv, power.csv",
                digits, core=h0[core_key], part_set=(
                    "every other part" if name in ("area", "leakage") else
                    "every other part, the clock net, the idle dynamic power of the parts above"))
        # The largest difference of a single part of the rest: the size of the variation between
        # two synthesis runs part by part, which the net difference of the rest can hide.
        for key, quantity, unit, workload, digits in (
                ("area", "area_um2", "um^2", "stream", 2), ("total", "total_uw", "pJ", "stream", 3),
                ("duty", "total_uw", "uW", "duty", 2)):
            changed = HOLD_STRUCTURE_PARTS if key == "area" else hold_activity_parts(held) + HOLD_STRUCTURE_PARTS
            rest = [q for q in res.all_parts(held) if q not in changed]
            scale = res.to_pj(held) if unit == "pJ" else 1.0
            value = lambda c, q: res.part_value(c, q, quantity, workload) * scale  # noqa: E731
            worst = max(rest, key=lambda q: abs(value(held, q) - value(every, q)))
            add(f"{key}_elsewhere_largest_part_{unit.replace('^2', '2').lower()}",
                "the same, the one part of the rest of the core that differs most", unit,
                "synthesis" if key == "area" else "estimate", value(every, worst), value(held, worst),
                "energy_parts.csv", digits, core=h0[f"{key}_core" + ("" if key == "area" else f"_{unit.lower()}")],
                part_set=worst)
    return rows


def predicted_datapath(fixed: float, data_dependent: float) -> float:
    """The earlier report's rule: with the hold, the datapath keeps its
    leakage and idle dynamic energy (they accrue on every cycle of the II)
    and its data-dependent part falls to that of a core whose coefficients
    change once per transform."""
    return fixed + data_dependent


def prediction_rows(res: Results, earlier: dict[str, list[dict]] | None) -> list[dict]:
    """The prediction against the measurement, for the earlier revision's
    committed numbers and for this revision's HOLD_COEF = 0 measurement."""
    rows = []
    rule = ("datapath with the hold = its leakage + idle dynamic energy per transform + the smallest "
            "data-dependent datapath energy per transform of the other datapath cores; total = total "
            "without the hold - (datapath without the hold - predicted datapath)")

    def add(revision: str, rtl: str, key: str, quantity: str, unit: str, every: float, predicted: float,
            measured: float | None, basis: str) -> None:
        rows.append({"revision": revision, "rtl": rtl, "key": key, "quantity": quantity, "unit": unit,
                     "every_edge_measured": fnum(every), "predicted_with_hold": fnum(predicted),
                     "measured_with_hold": fnum(measured),
                     "measured_minus_predicted": fnum(None if measured is None else measured - predicted),
                     "basis": basis})

    def apply(revision: str, rtl: str, blocks: list[dict], toggles: dict[str, float], totals: dict[str, float],
              every: str, held: dict[str, float] | None) -> None:
        dp = {b["config"]: b for b in blocks if b["design"].startswith("park_datapath")}
        # The cores whose coefficient register changes once per transform.
        others = [c for c in dp if not glslib.design(c).folded]
        best = min(others, key=lambda c: float(dp[c]["est_data_dependent_pj"]))
        fixed = float(dp[every]["est_leakage_pj"]) + float(dp[every]["est_idle_dynamic_pj"])
        dp_pred = predicted_datapath(fixed, float(dp[best]["est_data_dependent_pj"]))
        dp_every = float(dp[every]["est_energy_per_transform_pj"])
        basis = f"{rule}; cheapest other: {best}"
        add(revision, rtl, "coef_toggles", "coefficient-input toggles per transform", "toggles", toggles[every],
            toggles[best], held and held["toggles"], f"those of {best}, whose coefficients change once per transform")
        add(revision, rtl, "datapath_pj", "datapath energy per transform", "pJ", dp_every, dp_pred,
            held and held["datapath"], basis)
        add(revision, rtl, "total_pj", "total energy per transform", "pJ", totals[every],
            totals[every] - (dp_every - dp_pred), held and held["total"], basis)

    if earlier is not None:
        toggles = defaultdict(float)
        for r in earlier["datapath_inputs.csv"]:
            if r["port"] in ("in_cos", "in_sin"):
                toggles[r["config"]] += float(r["toggles_per_transform"])
        totals = {r["config"]: float(r["est_energy_per_transform_pj"]) for r in earlier["power.csv"]
                  if r["workload"] == "stream"}
        apply(f"earlier ({EARLIER_REVISION})", "before the single-adder recoding; folded engine loaded the "
              "coefficient register on every edge (no HOLD_COEF)", earlier["block_energy.csv"], toggles, totals,
              "fold14", None)
    if res.has("fold14") and res.has("fold14-hold0"):
        toggles = {c: res.coef_toggles(c) for c in res.configs if res.coef_toggles(c) is not None}
        totals = {c: res.energy(c) for c in res.configs}
        held = {"toggles": res.coef_toggles("fold14"), "total": res.energy("fold14"),
                "datapath": res.block_energy("fold14", "park_datapath")}
        rtl = "current RTL; every edge = fold14-hold0 (HOLD_COEF = 0), with hold = fold14"
        apply("this", rtl, res.blocks, toggles, totals, "fold14-hold0", held)
        # The same rule at the multipliers alone (energy_parts.csv, dynamic part only): with the
        # hold they switch once per transform, as in the cheapest other datapath core.
        best = next(r["basis"].rsplit(": ", 1)[1] for r in rows if r["revision"] == "this" and r["key"] == "datapath_pj")
        add("this", rtl, "multipliers_dynamic_pj", "multiplier dynamic energy per transform", "pJ",
            res.part_dynamic("fold14-hold0", "multipliers"), res.part_dynamic(best, "multipliers"),
            res.part_dynamic("fold14", "multipliers"),
            f"the multipliers' internal + switching energy per transform of {best} (energy_parts.csv)")
    return rows


def sig2(value: float) -> float:
    """``value`` rounded to two significant figures."""
    return float(f"{value:.2g}")


def break_even(duty_diff: float, saved: float, rate: float) -> tuple[float, float | None]:
    """(difference at zero rate in uW, break-even rate per second or None).
    ``duty_diff`` is hold - no hold at the duty (uW), ``saved`` the dynamic
    energy per transform the hold saves (pJ); average power is taken as
    linear in the rate.  None when the hold is lower at every rate (or
    higher at every rate: it saves nothing per transform)."""
    idle_diff = duty_diff + rate * saved * 1e-6
    return idle_diff, (idle_diff / (saved * 1e-6) if saved > 0 and idle_diff > 0 else None)


def break_even_columns(prefix: str, rate: float, full_rate: float, value: float | None) -> dict[str, str]:
    """Break-even rate, interval and ratios, to two significant figures (a
    linear extrapolation between two workloads; see hold_rate_rows)."""
    if value is None:
        return {f"{prefix}break_even_rate_per_s": "", f"{prefix}break_even_interval_us": "",
                f"{prefix}break_even_over_duty_rate": "", f"{prefix}break_even_busy_pct": ""}
    return {f"{prefix}break_even_rate_per_s": f"{sig2(value):.0f}",
            f"{prefix}break_even_interval_us": f"{sig2(1e6 / value):g}",
            f"{prefix}break_even_over_duty_rate": f"{sig2(value / rate):g}",
            f"{prefix}break_even_busy_pct": f"{sig2(100 * value / full_rate):g}"}


def hold_rate_rows(res: Results) -> list[dict]:
    """At which transform rate the hold starts to lower average power: the
    duty measurement (both settings at the robot's rate) extrapolated with the
    dynamic energy per transform the hold saves in the stream.  ESTIMATE,
    linear in the rate between the two workloads.  Once for the whole core
    and once for the parts the hold changes (hold_split); the difference
    between the two is the rest of the core, which the hold does not change."""
    rows = []
    for held, every in HOLD_PAIRS:
        if not (res.has(held) and res.has(every)):
            continue
        rate = res.duty_rate(held)
        cfg = glslib.design(held)
        full_rate = 1e12 / (int(res.power[held, "stream"]["clock_period_ps"]) * cfg.ii)
        duty_diff = res.duty_uw(held) - res.duty_uw(every)                       # uW, hold - no hold
        saved = (res.energy(every, "est_dynamic_energy_per_transform_pj")
                 - res.energy(held, "est_dynamic_energy_per_transform_pj"))     # pJ per transform
        idle_diff, whole = break_even(duty_diff, saved, rate)
        h0, h1 = hold_split(res, every), hold_split(res, held)
        part_duty = h1["duty_hold_uw"] - h0["duty_hold_uw"]
        part_saved = h0["dynamic_hold_pj"] - h1["dynamic_hold_pj"]
        part_idle, part = break_even(part_duty, part_saved, rate)
        elsewhere = duty_diff - part_duty
        rows.append({
            "pair": held, "duty_rate_per_s": f"{rate:.0f}",
            "duty_power_hold0_uw": f"{res.duty_uw(every):.1f}", "duty_power_hold1_uw": f"{res.duty_uw(held):.1f}",
            "duty_difference_uw": f"{duty_diff:.1f}",
            "dynamic_energy_saved_per_transform_pj": f"{saved:.2f}",
            "idle_difference_uw": f"{idle_diff:.1f}",
            **break_even_columns("", rate, full_rate, whole),
            "basis": "estimate: average power(rate) = duty power + (rate - duty rate) x (stream dynamic energy "
                     "per transform); the hold lowers average power above the rate where the two settings "
                     "are equal; empty when it is lower at every rate; rates to two significant figures. "
                     "hold_parts_*: the same for the parts the hold changes (hold.csv part_set), "
                     "elsewhere: the rest of the core, identical RTL and activity in both settings",
            "full_rate_per_s": f"{full_rate:.0f}",
            "hold_parts_duty_difference_uw": f"{part_duty:.2f}",
            "hold_parts_dynamic_energy_saved_per_transform_pj": f"{part_saved:.2f}",
            "hold_parts_idle_difference_uw": f"{part_idle:.2f}",
            **break_even_columns("hold_parts_", rate, full_rate, part),
            "elsewhere_duty_difference_uw": f"{elsewhere:.2f}",
            "duty_difference_larger_in": "hold parts" if abs(part_duty) >= abs(elsewhere) else "rest of the core",
        })
    return rows


def ratio_row(comparison: str, key: str, quantity: str, unit: str, kind: str, a: str, va: float, b: str,
              vb: float, source: str, digits: int = 2) -> dict:
    return {"comparison": comparison, "key": key, "quantity": quantity, "unit": unit, "kind": kind,
            "multiplier_design": a, "multiplier_value": fnum(va, digits), "rotator_design": b,
            "rotator_value": fnum(vb, digits), "rotator_minus_multiplier": fnum(vb - va, digits),
            "rotator_over_multiplier": fnum(vb / va, 3) if va else "", "source": source}


def stream_pj(res: Results, config: str, column: str) -> float:
    """A power.csv stream column (uW) as energy per transform (pJ)."""
    row = res.power[config, "stream"]
    return float(row[column]) * int(row["clock_period_ps"]) / 1000 * glslib.design(config).ii / 1000


def rotator_rows(res: Results) -> list[dict]:
    rows = []
    for mult, rot in ROTATOR_PAIRS:
        if not (res.has(mult) and res.has(rot)):
            continue
        comparison = f"{rot} vs {mult}"

        def add(key, quantity, unit, kind, va, vb, source, digits=2):
            rows.append(ratio_row(comparison, key, quantity, unit, kind, mult, va, rot, vb, source, digits))

        add("total_pj", "total energy per transform", "pJ", "estimate", res.energy(mult), res.energy(rot),
            "power.csv")
        for column, key, label in (("est_switching_uw", "switching_pj", "net switching"),
                                   ("est_internal_uw", "internal_pj", "cell internal"),
                                   ("est_leakage_uw", "leakage_pj", "leakage"),
                                   ("est_clock_net_switching_uw", "clock_net_pj", "clock net")):
            add(key, f"energy per transform: {label}", "pJ", "estimate", stream_pj(res, mult, column),
                stream_pj(res, rot, column), "power.csv")
        for part in PART_ORDER:
            add(f"part_{part}_pj", f"energy per transform, part {part}", "pJ", "estimate", res.part(mult, part),
                res.part(rot, part), "energy_parts.csv", 3)
        for group, parts in PART_GROUPS.items():
            add(f"group_{group}_pj", f"energy per transform, {' + '.join(parts)}", "pJ", "estimate",
                sum(res.part(mult, p) for p in parts), sum(res.part(rot, p) for p in parts), "energy_parts.csv", 3)
        for quantity in ("dynamic", "leakage"):
            add(f"input_logic_{quantity}_pj", f"{quantity} energy per transform, part input_logic", "pJ",
                "estimate", res.part_value(mult, "input_logic", f"{quantity}_uw") * res.to_pj(mult),
                res.part_value(rot, "input_logic", f"{quantity}_uw") * res.to_pj(rot), "energy_parts.csv", 3)
        add("duty_uw", "average power at the robot duty (2 transforms per 100 us)", "uW", "estimate",
            res.duty_uw(mult), res.duty_uw(rot), "power.csv", 1)
        add("area_um2", "cell area at the common clock", "um^2", "synthesis", res.area(mult), res.area(rot),
            "netlist_check.csv")
        add("ff", "flip-flops", "count", "synthesis", float(res.netlist[mult, "ff_count"]),
            float(res.netlist[rot, "ff_count"]), "netlist_check.csv", 0)
        add("ii", "initiation interval", "cycles", "contract", glslib.design(mult).ii, glslib.design(rot).ii,
            "docs/DESIGN.md 9.3", 0)
    return rows


def synth_clocks(revision_ok: bool) -> dict[str, dict]:
    """Achieved clock and time per transform of the synthesis results, per
    configuration name (performance.csv; the -hold0 ablations from
    achieved_clock_ablation.csv); empty when results/synth describes other RTL."""
    if not revision_ok:
        return {}
    out = {r["config"]: {"achieved_period_ns": r["achieved_period_ns"],
                         "time_per_transform_ns": r["time_per_transform_ns"], "source": "performance.csv"}
           for r in glslib.read_csv(glslib.SYNTH_RESULTS / "performance.csv")}
    for r in glslib.read_csv(glslib.SYNTH_RESULTS / "achieved_clock_ablation.csv"):
        if r["config"].endswith(glslib.HOLD0_SUFFIX) and r["achieved_period_ns"]:
            ii = glslib.design(r["config"]).ii
            out[r["config"]] = {"achieved_period_ns": r["achieved_period_ns"],
                                "time_per_transform_ns": f"{float(r['achieved_period_ns']) * ii:.3f}",
                                "source": "achieved_clock_ablation.csv"}
    return out


def synth_variation(revision_ok: bool) -> dict[str, str]:
    """The project's tie thresholds (syn/variation.py, from
    results/synth/variation.csv: the spread of identical RTL between
    synthesis runs), per quantity, in % to one decimal for the report."""
    if not revision_ok:
        return {}
    return {q: t.text(1) for q, t in tie_rule.read(glslib.SYNTH_RESULTS / "variation.csv").items()
            if q in (tie_rule.AREA, tie_rule.PERIOD)}


def energy_area_time_rows(res: Results, clocks: dict[str, dict]) -> list[dict]:
    rows = []
    for config in res.configs:
        cfg = glslib.design(config)
        stream, duty = res.power[config, "stream"], res.power[config, "duty"]
        period_ns = int(stream["clock_period_ps"]) / 1000
        synth = clocks.get(config, {})
        energy = float(stream["est_energy_per_transform_pj"])
        area = res.area(config)
        rows.append({
            "config": config, "arch": cfg.arch, "hold_coef": cfg.hold_coef, "ii": cfg.ii, "latency": cfg.latency,
            "clock_period_ns": f"{period_ns:.3f}",
            "area_um2": f"{area:.2f}", "ff_count": res.netlist[config, "ff_count"],
            "total_cells": res.netlist[config, "total_cells"],
            "time_per_transform_ns": f"{period_ns * cfg.ii:.3f}",
            "est_energy_per_transform_pj": stream["est_energy_per_transform_pj"],
            "est_dynamic_energy_per_transform_pj": stream["est_dynamic_energy_per_transform_pj"],
            "est_leakage_energy_per_transform_pj": f"{res.leakage_energy(config):.2f}",
            "est_switching_energy_per_transform_pj": f"{stream_pj(res, config, 'est_switching_uw'):.2f}",
            "est_internal_energy_per_transform_pj": f"{stream_pj(res, config, 'est_internal_uw'):.2f}",
            "est_clock_net_energy_per_transform_pj": f"{stream_pj(res, config, 'est_clock_net_switching_uw'):.2f}",
            "est_stream_power_uw": stream["est_total_uw"],
            "est_duty_power_uw": duty["est_total_uw"],
            "est_duty_switching_uw": duty["est_switching_uw"],
            "est_duty_internal_uw": duty["est_internal_uw"],
            "est_duty_clock_net_uw": duty["est_clock_net_switching_uw"],
            "est_duty_leakage_uw": duty["est_leakage_uw"],
            "est_energy_x_area_pj_mm2": f"{energy * area / 1e6:.4f}",
            "synth_achieved_period_ns": synth.get("achieved_period_ns", ""),
            "synth_time_per_transform_ns": synth.get("time_per_transform_ns", ""),
            "synth_source": f"results/synth/{synth['source']}" if synth else "",
        })
    return rows


def main() -> None:
    res = Results()
    measured = glslib.measured_rtl()
    revision = synth_revision(measured)
    earlier = earlier_tables()
    tables = {
        "hold.csv": hold_rows(res),
        "hold_prediction.csv": prediction_rows(res, earlier),
        "hold_rate.csv": hold_rate_rows(res),
        "rotator.csv": rotator_rows(res),
        "energy_area_time.csv": energy_area_time_rows(res, synth_clocks(revision["same_rtl"])),
    }
    outputs = []
    for name, rows in tables.items():
        if rows:
            glslib.write_csv(R / name, rows)
            outputs.append(R / name)
    inputs = [R / n for n in ("power.csv", "block_energy.csv", "datapath_inputs.csv", "port_toggles.csv",
                              "energy_parts.csv", "netlist_check.csv")]
    inputs += [glslib.SYNTH_RESULTS / n for n in SYNTH_TABLES]
    record = {
        "step": "architecture comparisons from the gate-level power results",
        "inputs_sha256": {glslib.relative(p): glslib.sha256_file(p) for p in inputs},
        "measured_rtl_sha256": measured,
        "results_synth_revision": {**revision, "note": (
            "every campaign of results/synth synthesised the RTL of the measured netlists"
            if revision["same_rtl"] else
            "results/synth describes other RTL; its achieved clocks are left out of energy_area_time.csv")},
        "synth_variation_threshold_pct": synth_variation(revision["same_rtl"]),
        "current_rtl_equals_measured": glslib.current_rtl() == measured,
        "earlier_revision": {"commit": EARLIER_REVISION, "read": earlier is not None,
                             "files": "results/gls/power.csv, block_energy.csv, datapath_inputs.csv"},
        "outputs": [glslib.relative(p) for p in outputs],
    }
    glslib.write_json(R / "compare_record.json", record)
    glslib.assert_clean(outputs + [R / "compare_record.json"])
    print(f"wrote {', '.join(p.name for p in outputs)} and compare_record.json")


if __name__ == "__main__":
    main()
