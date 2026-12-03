#!/usr/bin/env python3
"""Write results/gls/README.md from the CSV and JSON files of the gate-level track.

    python syn/gls/report.py

Every number in the README is read from a file in results/gls/ (or, for the
committed synthesis results, results/synth/); the tables name their file.
The sentences around them are fixed text with those numbers filled in, and
statements that depend on an outcome (pass, fail, equal, larger, smaller)
are chosen from it.  Explanations of a mechanism in the RTL (MECHANISMS) are
bound to the SHA-256 of the RTL file they were checked in, and the report
stops when the measured netlists come from another version of that file.
"""
from __future__ import annotations

import json
from collections import defaultdict
from typing import Callable

import glslib
import glsim
from power import DATAPATH_DESIGN
from timing import MAX_X_EDGES

R = glslib.RESULTS

PART_LABELS = {
    "multipliers": "multipliers (u_dp product cone)",
    "datapath_sums": "datapath sums, rounding, saturation",
    "result_logic": "logic of the register after the rotation",
    "input_logic": "input logic (from the x, y, theta pins to the first registers)",
    "rotation_logic": "rotation logic (micro-rotation chain, load multiplexers of the rotation registers)",
    "other_logic": "other logic (control)",
    "datapath_registers": "datapath registers",
    "result_register": "register after the rotation",
    "rotation_registers": "rotation registers",
    "other_registers": "other registers (control, pipeline copies)",
    "clock_net": "clock net",
}


GROUP_LABELS = {
    "group_rotation_loop_pj": "rotation loop: rotation logic + rotation registers",
    "group_datapath_pj": "datapath: multipliers + sums + datapath registers",
    "group_result_pj": "register after the rotation + its logic",
    "input_logic_dynamic_pj": "input logic, dynamic part",
    "input_logic_leakage_pj": "input logic, leakage part",
}


def table(header: list[str], rows: list[list]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)


def names(items: list[str]) -> str:
    return ", ".join(items[:-1]) + (" and " if len(items) > 1 else "") + items[-1] if items else "none"


def number(text: str | float, digits: int = 1) -> str:
    return f"{float(text):,.{digits}f}"


def signed(text: str, digits: int = 1) -> str:
    """A percentage from a table with its sign: "2.5" -> "+2.5"."""
    return f"{float(text):+.{digits}f}"


def pct(new: float, old: float, digits: int = 1) -> str:
    return f"{100 * (new - old) / old:+.{digits}f} %"


def by_config(rows: list[dict], key: str = "config") -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        grouped[r[key]].append(r)
    return grouped


def optional_csv(name: str) -> list[dict]:
    path = R / name
    return glslib.read_csv(path) if path.is_file() else []


# --------------------------------------------------------------------------
# RTL revision
# --------------------------------------------------------------------------

def measured_rtl() -> dict[str, str]:
    """SHA-256 of the RTL files the measured netlists were synthesised from."""
    return glslib.measured_rtl()


def current_rtl() -> dict[str, str]:
    """SHA-256 of rtl/files.f and the files it lists, as they are now."""
    return glslib.current_rtl()


def rtl_scope(measured: dict[str, str], current: dict[str, str]) -> str:
    """A note when the measured netlists are not of the current RTL."""
    differing = sorted(f for f in set(measured) | set(current) if measured.get(f) != current.get(f))
    if not differing:
        return ""
    return (f"\n**RTL revision.** The netlists were synthesised from the RTL that "
            f"`results/synth/rtl_sources.csv` records (campaign `common`; `netlist_check.csv`, "
            f"`rtl_sha256`), and {len(differing)} of the current RTL files differ from it or are new: "
            f"{names([f'`{f}`' for f in differing])}. Every number below describes that earlier "
            "revision of the RTL.\n")


def synth_scope() -> str:
    """Whether the synthesis numbers this report quotes describe the measured RTL."""
    record = json.loads((R / "compare_record.json").read_text())
    revision = record["results_synth_revision"]
    if revision["same_rtl"]:
        return (f"Every campaign of `results/synth` ({names(revision['campaigns'])}) synthesised the RTL of "
                "the measured netlists (`compare_record.json`, which also holds the SHA-256 of every file "
                "read).")
    return (f"The campaigns {names(revision['differing'])} of `results/synth` synthesised other RTL than the "
            "measured netlists; their achieved clocks are left out below (`compare_record.json`).")


# --------------------------------------------------------------------------
# Sections
# --------------------------------------------------------------------------

def scope_line(configs: list[str]) -> str:
    designs = [c for c in configs if not glslib.design(c).is_variant]
    variants = [c for c in configs if glslib.design(c).is_variant]
    text = f"the designs {names(designs)}"
    if variants:
        text += (f", and {names(variants)}: the same folded cores with HOLD_COEF = 0, an ablation that "
                 "loads the register after the rotation on every edge (docs/DESIGN.md 3.5, 9.2) and exists "
                 "only so that the hold can be measured")
    return text


def header(configs: list[str], period_ns: float, scope: str = "") -> str:
    return f"""# Gate-level simulation and activity-based power

Generated by `python syn/gls/report.py` from the files in this directory; each
table names the file its numbers come from. Scope: {scope_line(configs)}; each
netlist synthesised at the common clock of the synthesis results,
{period_ns:.3f} ns (`results/synth/campaigns.csv`).
{scope}
**Measured, estimated, static.** Measured by simulation: event lists,
scoreboard counts, latency, initiation interval (II), timing-check violations,
passing and failing clock periods, switching activity and toggle counts.
Estimated: every power and energy number (columns `est_*`), computed by Design
Compiler's `report_power`, plus the clock net's switching power (section 4),
from that switching activity (recorded state- and path-dependent) on the
synthesised netlist with pre-layout wire-load parasitics at the slow corner
ss0p95v125c and an ideal clock (no clock tree). Static: Design Compiler's post-synthesis timing and cell area of
the same netlist (columns `sta_*`, `area_*`). The only target is the
clock-period constraint of the synthesis run.

**Terms.** A *transform* is one request through the core (one Park or inverse
Park transform of one vector). *Energy per transform* is the core's total
power in a continuous stream at its own II times the clock period times II:
the energy one transform costs when the core is kept busy. The *robot duty*
is the workload of the robot joint: one forward and one inverse transform per
100 us control tick, idle otherwise; its figure of merit is average power.
*Time per transform* is clock period x II. The *register after the rotation*
is the folded CORDIC engine's coefficient register (`out_cos`, `out_sin` and
the aligned `out_mode`, `out_x`, `out_y`) or the folded rotator's output
register (`u`, `v`); *the hold* (HOLD_COEF = 1, the default) loads it only
when a result is ready.
"""


def count_text(n: int, noun: str) -> str:
    return f"{'zero' if n == 0 else f'{n:,}'} {noun}"


def function_bullet(functional: list[dict]) -> str:
    """The summary's sentence on the functional runs, from the counts in functional.csv."""
    configs = list(dict.fromkeys(r["config"] for r in functional))
    ok = [r for r in functional if r["ok"] == "yes"]
    total = lambda key: sum(int(r[key]) for r in functional)  # noqa: E731
    equal = sum(r["events_equal_rtl"] == "yes" for r in functional)
    violations = sum(total(k) for k in ("setup_violations", "hold_violations", "other_violations"))
    text = (f"**Function.** {len(ok)} of {len(functional)} functional runs of the {len(configs)} netlists pass "
            f"({total('transactions'):,} transactions, from unknown register values, no register initialised): "
            f"{count_text(total('mismatches'), 'mismatches')} against each architecture's integer model, "
            f"{count_text(total('x_outputs'), 'unknown outputs')}, {count_text(total('losses'), 'losses')}, "
            f"{count_text(total('latency_errors'), 'latency errors')}, events equal to the RTL's in {equal} of "
            f"{len(functional)} runs, {count_text(violations, 'timing-check violations')} at non-reset edges")
    failing = [f"{r['config']} {r['scenario']}" for r in functional if r["ok"] != "yes"]
    if failing:
        text += f"; failing: {names(failing)}"
    return text + " (`functional.csv`, `x_census.csv`)."


def summary_section() -> str:
    """The main findings, each with its number and file (details in the sections below)."""
    functional = glslib.read_csv(R / "functional.csv")
    timing = glslib.read_csv(R / "timing_summary.csv")
    power = {(r["config"], r["workload"]): r for r in glslib.read_csv(R / "power.csv")}
    configs = list(dict.fromkeys(r["config"] for r in functional))
    designs = [c for c in configs if not glslib.design(c).is_variant]
    bullets = [function_bullet(functional)]
    common = [t["config"] for t in timing if t["common_period_pass"] == "yes"]
    pairs = ", ".join(f"{t['config']} {t['sim_min_passing_period_ps']} / "
                      f"{t.get('sta_limit_min_period_ps') or t['sta_predicted_min_period_ps']}" for t in timing)
    bullets.append(
        f"**Timing.** With SDF delays, {len(common)} of {len(timing)} netlists pass at the common clock; "
        f"shortest passing period against the static prediction, ps: {pairs} (`timing_summary.csv`).")
    energy = ", ".join(f"{c} {power[c, 'stream']['est_energy_per_transform_pj']} pJ" for c in designs)
    duty = ", ".join(f"{c} {number(power[c, 'duty']['est_total_uw'])} uW" for c in designs)
    period = int(power[designs[0], "stream"]["clock_period_ps"]) / 1000
    bullets.append(f"**Energy per transform at full rate** (estimate, {period:.3f} ns clock): {energy}. "
                   f"**Average power at the robot duty**: {duty} (`power.csv`).")
    hold = {(r["pair"], r["key"]): r for r in optional_csv("hold.csv")}
    rates = {r["pair"]: r for r in optional_csv("hold_rate.csv")}
    if ("fold14", "total_hold_pj") in hold:
        h = lambda k, c: hold["fold14", k][c]  # noqa: E731
        n = hold_numbers(hold, "fold14")
        bullets.append(
            f"**The coefficient hold (fold14).** Coefficient-input toggles {h('coef_toggles', 'hold_coef_0')} -> "
            f"{h('coef_toggles', 'hold_coef_1')} per transform, datapath energy {h('datapath_pj', 'hold_coef_0')} -> "
            f"{h('datapath_pj', 'hold_coef_1')} pJ, total {h('total_pj', 'hold_coef_0')} -> "
            f"{h('total_pj', 'hold_coef_1')} pJ per transform ({signed(h('total_pj', 'change_pct'))} %). Its "
            f"multiplexers take {n['area_hold']:+.2f} um^2 ({n['area_hold_pct']:+.2f} % of the core) and leak "
            f"{n['leakage_hold']:+.1f} uW, so at the robot duty the parts it changes draw {n['duty_hold']:+.1f} uW "
            f"({n['duty_hold_pct']:+.2f} %); " + (rate_text(rates["fold14"]) if "fold14" in rates else "")
            + " (`hold.csv`, `hold_rate.csv`, `hold_prediction.csv`).")
    if ("rfold14", "total_hold_pj") in hold:
        h = lambda k, c: hold["rfold14", k][c]  # noqa: E731
        n = hold_numbers(hold, "rfold14")
        noisy = all(rest_decides(n, k) for k in ("area", "total", "duty"))
        bullets.append(
            f"**The output hold (rfold14).** Output toggles {h('output_toggles', 'hold_coef_0')} -> "
            f"{h('output_toggles', 'hold_coef_1')} per transform. In the parts it changes, energy per transform "
            f"{n['total_hold']:+.2f} pJ ({n['total_hold_pct']:+.2f} % of the core), area {n['area_hold']:+.2f} um^2 "
            f"({n['area_hold_pct']:+.2f} %), robot-duty power {n['duty_hold']:+.2f} uW ({n['duty_hold_pct']:+.2f} %); "
            + (rate_text(rates["rfold14"]) if "rfold14" in rates else "")
            + (". The whole-core differences (" + ", ".join(f"{n[k]:+.2f} {u}" for k, u in
                                                          (("total", "pJ"), ("area", "um^2"), ("duty", "uW")))
               + ") do not measure the hold: the rest of the core, with the same RTL and activity, differs by "
               f"at least {100 * REST_SHARE:.0f} % as much" if noisy else "")
            + " (`hold.csv`, `hold_rate.csv`).")
    eat = {r["config"]: r for r in optional_csv("energy_area_time.csv")}

    def fixed_share(c: str) -> float:
        """Clocking (clock pins and clock net) and leakage as a share of the stream power."""
        p = power[c, "stream"]
        return 100 * sum(float(p[k]) for k in ("est_clock_network_dynamic_uw", "est_clock_net_switching_uw",
                                                "est_leakage_uw")) / float(p["est_total_uw"])

    parts = {(r["config"], r["part"]): r for r in optional_csv("energy_parts.csv") if r["workload"] == "stream"}

    def part_pj(c: str, part: str) -> float:
        """Dynamic energy per transform of a part in the stream (pJ)."""
        if (c, part) not in parts:
            return 0.0
        uw = float(parts[c, part]["est_internal_uw"]) + float(parts[c, part]["est_switching_uw"])
        return uw * period * glslib.design(c).ii / 1000

    def fixed_pj(c: str) -> float:
        return fixed_share(c) / 100 * float(power[c, "stream"]["est_energy_per_transform_pj"])

    for folded, pipelined in (("fold14", "pipe14"), ("rfold14", "rpipe14")):
        if folded in eat and pipelined in eat:
            f_, p_ = eat[folded], eat[pipelined]
            bullets.append(
                f"**Folding against energy ({folded} / {pipelined}).** Folding the rotation cuts the cell area "
                f"to {float(f_['area_um2']) / float(p_['area_um2']):.2f} times but raises the energy per transform "
                f"{float(f_['est_energy_per_transform_pj']) / float(p_['est_energy_per_transform_pj']):.2f} times. "
                f"Clocking (the flip-flops' clock-pin power, data capture included, and the clock net) and leakage, "
                f"which a folded core pays for II = {f_['ii']} cycles per transform, take "
                f"{fixed_pj(folded):.1f} pJ per transform in {folded} against {fixed_pj(pipelined):.1f} pJ in "
                f"{pipelined}; the switching of data takes "
                f"{float(f_['est_energy_per_transform_pj']) - fixed_pj(folded):.1f} against "
                f"{float(p_['est_energy_per_transform_pj']) - fixed_pj(pipelined):.1f} pJ, of which the rotation "
                f"logic's dynamic energy is {part_pj(folded, 'rotation_logic'):.1f} against "
                f"{part_pj(pipelined, 'rotation_logic'):.1f} pJ (`energy_parts.csv`; the folded chain has variable "
                f"shifters and load multiplexers that switch on every cycle). At the robot duty, where nearly all power is clocking and leakage, the smaller "
                f"folded core draws {float(f_['est_duty_power_uw']) / float(p_['est_duty_power_uw']):.2f} times the "
                f"power (`energy_area_time.csv`, `power.csv`).")
    rot = {(r["comparison"], r["key"]): r for r in optional_csv("rotator.csv")}
    for comp in dict.fromkeys(c for c, _ in rot):
        g = lambda k: rot[comp, k]["rotator_over_multiplier"]  # noqa: E731
        rotor, mult = comp.split(" vs ")
        bullets.append(
            f"**{rotor} against {mult}**, rotator / multiplier design: energy per transform {g('total_pj')}, "
            f"cell area {g('area_um2')}, robot-duty power {g('duty_uw')}, flip-flops {g('ff')} (`rotator.csv`).")
    return "\n## Summary\n\n" + "\n".join(f"* {b}" for b in bullets) + "\n"


def commands() -> str:
    return """
## Commands

From the repository root, after `source env.sh` (the configuration list is
optional; the default is `glslib.TRACK_CONFIGS`). `make gls` runs them all.
The netlist step comes first; the next four steps are independent of each
other; compare, plot and report read their results.

```
python syn/gls/netlists.py   [CONFIG ...]   # Design Compiler netlist, SDF, SDC; check against results/synth
python syn/gls/functional.py [CONFIG ...]   # functional gate-level simulation (harness)
python syn/gls/timing.py     [CONFIG ...]   # SDF-annotated simulation, clock-period search
python syn/gls/sdf_check.py  [CONFIG ...]   # simulated cell delays and worst paths against the SDF
python syn/gls/power.py      [CONFIG ...]   # SAIF switching activity, Design Compiler power
python syn/gls/compare.py                   # hold, rotator and energy-area-time tables
python syn/gls/plot.py                      # energy_power.png, energy_area_time.png
python syn/gls/report.py                    # this README
python -m pytest tests/test_gls_flow.py tests/test_gls_compare.py   # parsers and tables (+1 simulator test)
```

Tool versions, exact commands, parameter sets and seeds are in
`netlists_record.json`, `functional_record.json`, `timing_record.json`,
`power_record.json` and `compare_record.json`.
"""


def netlist_section() -> str:
    rows = glslib.read_csv(R / "netlist_check.csv")
    by = defaultdict(dict)
    for r in rows:
        by[r["config"]][r["quantity"]] = r
    body = []
    for config, q in by.items():
        equal = sum(r["equal"] == "yes" for r in q.values())
        body.append([config, q["synth_campaign"]["committed"] if "synth_campaign" in q else "common",
                     q["area_total_cell_um2"]["committed"], q["area_total_cell_um2"]["rerun"],
                     q["ff_count"]["rerun"], q["total_cells"]["rerun"], q["worst_slack_ns"]["rerun"],
                     q["rtl_sha256"]["equal"],
                     q["netlist_sha256"]["equal"] if "netlist_sha256" in q else "not compared",
                     f"{equal} of {len(q)}"])
    differing = [f"{r['config']} {r['quantity']}" for r in rows if r["equal"] != "yes"]
    verdict = ("Every compared quantity of every rerun equals the committed synthesis result, the "
               "netlist text included, so the netlists simulated below are the ones the synthesis "
               "tables describe."
               if not differing else
               f"These quantities differ from the committed synthesis result: {names(differing)}.")
    return f"""
## 1. Netlists

`syn/gls/netlists.py` reruns `syn/dc_synth.tcl` through `syn/run_synth.py`'s own
job runner (same RTL snapshot mechanism, same `dc_shell` command and settings)
at the common clock with `WRITE_NETLIST=1`, which writes `park_core.v`,
`park_core.sdf` and `park_core.sdc`; a `-hold0` name sets `HOLD_COEF = 0`
exactly as the synthesis track's ablation runs do. The reports of the rerun
are parsed by `syn/parse_reports.py` and compared, as text, with the committed
row of `results/synth/synth_summary.csv` at the same period, campaign
`common`, or `hold` for the `-hold0` variants (`netlist_check.csv`: area by
class, flip-flops, cells, worst slack and critical path, the vectorless power
estimate, the SHA-256 of the netlist without its date line, and the SHA-256
of all RTL files).

{table(["Config", "Committed campaign", "Area committed (um^2)", "Area rerun (um^2)", "Flip-flops", "Cells",
        "Worst slack (ns)", "RTL files equal", "Netlist equal", "Quantities equal"], body)}

{verdict}
"""


def functional_section() -> str:
    rows = glslib.read_csv(R / "functional.csv")
    record = json.loads((R / "functional_record.json").read_text())
    clock_ns = record["testbench_clock_ps"] / 1000
    body = [[r["config"], r["scenario"], f"{r['transactions']} ({r['requests_mode0']} / {r['requests_mode1']})",
             r["mismatches"], r["losses"], r["duplicates"], r["stale"], r["x_outputs"],
             f"{r['latency_contract']} / {r['latency_rtl']} / {r['latency_gls']}",
             f"{r['ii_contract']} / {r['ii_rtl']} / {r['ii_gls']}", r["events_equal_rtl"],
             f"{r['setup_violations']} / {r['hold_violations']} / {r['other_violations']} "
             f"({r['violations_at_reset_edges']})"] for r in rows]
    failing = [f"{r['config']} {r['scenario']}" for r in rows if r["ok"] != "yes"]
    violations = sum(int(r[k]) for r in rows for k in ("setup_violations", "hold_violations",
                                                         "other_violations", "violations_at_reset_edges"))
    random = [r for r in rows if r["scenario"] == "random"]
    transactions = sum(int(r["transactions"]) for r in rows)
    verdict = (f"All {len(rows)} runs pass ({transactions:,} transactions): zero integer-oracle mismatches, "
               "losses, duplicates and stale post-reset results, latency and II equal to the contract, every "
               "event (value, accept edge, output edge, reset edge) identical to the RTL run of the same "
               "commands, and no timing-check violation at a non-reset edge."
               if not failing else f"Failing runs: {names(failing)} (`functional.csv`).")
    verdict += (" No timing check of the cell models fired in any run, reset edges included "
                "(the simulator logs are in `raw/<config>/functional_<run>.log`)." if not violations else
                f" The cell models reported {violations} distinct timing-check violations in all; "
                "see the last column and `raw/<config>/functional_<run>.log`.")
    census = glslib.read_csv(R / "x_census.csv")
    census_body = [[c["config"], c["flip_flops"], c["x_flops_after_reset"], c["first_output_edge"],
                    c["x_flops_at_first_output"], c["all_known_from_edge"], c["x_flops_at_last_edge"]]
                   for c in census]
    stuck = [c["config"] for c in census if c["x_flops_at_last_edge"] != "0"]
    late = [c["config"] for c in census if "never" in (c["all_known_from_edge"],)
            or c["first_output_edge"] == "none" or int(c["all_known_from_edge"]) > int(c["first_output_edge"])]
    at_output = [c["config"] for c in census if c["all_known_from_edge"] == c["first_output_edge"]]
    held = [c for c in at_output if glslib.design(c).folded and not glslib.design(c).is_variant]
    return f"""
## 2. Functional gate-level simulation

`syn/gls/functional.py` compiles each netlist with the harness,
`rtlsim.build(cfg, gls_netlist=...)`, against the SAED32 Verilog cell models
(their built-in specify delays and timing checks, no SDF) and runs that
simulator with the harness's plusargs and the testbench's own {clock_ns:g} ns clock,
keeping the simulator log so that timing-check violations are counted
(`glsim.run_harness_gls`; `rtlsim.run_batch` deletes the log of a clean
run). No register is initialised: every flip-flop starts as X (unknown), as
the simulator leaves it. The stimulus is the directed protocol scenario of
`tests/test_harness.py` (axes and one code either side, saturation, rounding
ties, bursts, bubbles, a request during reset, a mid-flight reset) and both
random parts of `tests/test_random.py` (full code range and unit disk,
{random[0]['seeds'] if random else ''}), {int(random[0]['requests_mode0']) // 2 if random else 0:,}
requests per mode in each part, the first half of each part at full request
rate. The same commands run on the RTL, built with the same HOLD_COEF; the
scoreboard checks the gate-level events against the integer oracle of each
architecture (`parkfx.park_int`: the LUT, CORDIC or rotator model) and the
event lists are compared one to one.

`functional.csv` (latency and II: contract / RTL / gate level; transactions:
accepted, mode 0 / mode 1 requests; timing-check violations of the cell
models: setup / hold / other at non-reset edges, and in brackets at reset
edges, distinct per register and edge):

{table(["Config", "Run", "Transactions", "Mismatches", "Losses", "Duplicates", "Stale",
        "X outputs", "Latency", "II", "Events = RTL", "Timing-check violations"], body)}

{verdict}

**X census.** Only the valid, busy and done flags are reset; data registers
are not (docs/DESIGN.md 4.1), so in gate-level simulation they start as X.
`x_census.csv` counts, from a VCD of the protocol run, the flip-flops whose
output is X when an edge samples it:

{table(["Config", "Flip-flops", "X after reset", "First output edge", "X at first output",
        "All known from edge", "X at last edge"], census_body)}

The testbench never saw X on `in_ready`, `out_valid` or on `u`/`v` at an output
edge (columns X outputs and testbench errors in `functional.csv`). In
{"every configuration" if not late else "all configurations except " + names(late)} all
flip-flops hold known values from the edge in column "All known from edge",
no later than the first output edge. Registers that load on every edge take
known values from the testbench's idle inputs, which are zero from time 0;
registers that load only for an accepted request (the folded cores' rotation
and held registers) take them at the first request; and the register after
the rotation of a folded core with the hold loads only with the first result,
which is why {names(held) if held else "no configuration"} {"become" if len(held) != 1 else "becomes"}
fully known only at the first output edge, while {"their" if len(held) != 1 else "its"} HOLD_COEF = 0
variants, which load it on every edge, are known earlier.
{"No flip-flop is X at the end of any run." if not stuck else "Still X at the end: " + names(stuck) + "."}
X pessimism of the cell models therefore never reaches a result in these runs.
"""


def delay_check_rows() -> tuple[list[list], list[str]]:
    """Per configuration: isolated delays checked and their split; and the
    cell types with delays taken from the opposite input edge."""
    rows = glslib.read_csv(R / "sdf_delay_check.csv")
    totals: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0, 0])
    opposite = set()
    for r in rows:
        t = totals[r["config"]]
        for i, key in enumerate(("delays_checked", "equal_to_sdf", "equal_to_opposite_input_edge", "other")):
            t[i] += int(r[key])
        if int(r["equal_to_opposite_input_edge"]):
            opposite.add(r["cell"])
    body = [[c, f"{n:,}", f"{100 * eq / n:.1f}", f"{100 * op / n:.1f}", f"{100 * other / n:.1f}"]
            for c, (n, eq, op, other) in totals.items()]
    return body, sorted(opposite)


def path_check(config: str, path: str, rows: list[dict]) -> dict | None:
    """The worst static path of ``path`` class in ``config`` as the simulator
    times it (sdf_path_check.csv): static limit (arcs plus setup), the path as
    observed in simulation (arcs timed with the opposite input edge's value
    there), and how much shorter it could be (arcs whose opposite-edge value
    is shorter and that were not seen to use the SDF value)."""
    mine = [r for r in rows if r["config"] == config and r["path"] == path]
    arcs = [r for r in mine if r["to_transition"] != "setup check"]
    setup = [r for r in mine if r["to_transition"] == "setup check"]
    if not arcs or not setup:
        return None
    sdf = lambda r: int(r["sdf_ps"])  # noqa: E731
    opp = lambda r: int(r["sdf_opposite_edge_ps"]) if r["sdf_opposite_edge_ps"] else None  # noqa: E731
    simulated = sum(opp(r) if r["sim_applied"] == "opposite" else sdf(r) for r in arcs) + sdf(setup[0])
    open_arcs = [r for r in arcs if r["sim_applied"] != "sdf" and opp(r) is not None and opp(r) < sdf(r)]
    return {
        "arcs": len(arcs), "observed": sum(r["sim_applied"] != "not observed" for r in arcs),
        "opposite": [r for r in arcs if r["sim_applied"] == "opposite"],
        "static_ps": sum(int(r["sta_incr_ps"]) for r in mine),
        "sdf_ps": sum(sdf(r) for r in arcs) + sdf(setup[0]),
        "simulated_ps": simulated,
        "shortest_ps": simulated - sum(sdf(r) - opp(r) for r in open_arcs if r["sim_applied"] != "opposite"),
    }


def timing_section(period_ns: float) -> str:
    summary = glslib.read_csv(R / "timing_summary.csv")
    runs = glslib.read_csv(R / "timing_runs.csv")
    annotation = glslib.read_csv(R / "timing_annotation.csv")
    record = json.loads((R / "timing_record.json").read_text())
    ann_body = [[a["config"], f"{a['annotated_instances']} / {a['total_instances']}",
                 f"{a['annotated_iopath']} / {a['sdf_iopath_entries']}",
                 a["sdf_interconnect_entries"], f"{a['annotated_timing_checks']} / {a['model_timing_checks']}",
                 a["annotated_negative_checks"]] for a in annotation]
    delay_body, opposite_cells = delay_check_rows()
    sum_body = [[s["config"], s["common_period_pass"], s["sim_min_passing_period_ps"],
                 s["sim_first_failing_period_ps"], s["sim_first_failure"], s["sim_failure_registers"],
                 s["sta_slack_ns"], f"{s['sta_worst_reg2reg_start']} -> {s['sta_worst_reg2reg_end']}",
                 s["sta_predicted_min_period_ps"], s.get("sta_in2reg_predicted_min_period_ps", ""),
                 s.get("sta_limit_class", "reg2reg"), s.get("sta_limit_min_period_ps", s["sta_predicted_min_period_ps"]),
                 s.get("sim_minus_sta_limit_ps", s["sim_minus_sta_prediction_ps"])] for s in summary]
    run_body = [[r["config"], r["period_ps"], r["stage"], r["pass"], r["mismatches"], r["x_outputs"],
                 r["aborted_on_x_control"], r["setup_violations"], r["hold_violations"],
                 r["other_violations"], r["violations_at_reset_edges"], r["first_violation"]] for r in runs]
    path_rows = optional_csv("sdf_path_check.csv")
    checks = {}
    for row in summary:
        limit = row.get("sta_limit_class", "reg2reg")
        checks[row["config"]] = path_check(row["config"], limit, path_rows)
    path_body = [[c, row.get("sta_limit_class", "reg2reg"), k["arcs"], k["observed"], len(k["opposite"]),
                  k["static_ps"], k["sdf_ps"], k["simulated_ps"], k["shortest_ps"], row["sim_min_passing_period_ps"]]
                 for row in summary for c, k in [(row["config"], checks[row["config"]])] if k]
    common_ok = [s["config"] for s in summary if s["common_period_pass"] == "yes"]
    common_fail = [s["config"] for s in summary if s["common_period_pass"] != "yes"]
    reset_viol = {r["config"]: r["violations_at_reset_edges"] for r in runs if r["stage"] == "common"}
    hold = sum(int(r["hold_violations"]) for r in runs)
    periods = record["periods"]
    per_config = []
    for s in summary:
        if not s["sim_first_failing_period_ps"]:
            per_config.append(f"{s['config']} did not fail down to the shortest period tried")
            continue
        if not s["sim_min_passing_period_ps"]:
            per_config.append(f"{s['config']} fails already at the common period, "
                              f"{s['sim_first_failing_period_ps']} ps (`timing_runs.csv`)")
            continue
        passing, failing = int(s["sim_min_passing_period_ps"]), int(s["sim_first_failing_period_ps"])
        predicted = int(s.get("sta_limit_min_period_ps") or s["sta_predicted_min_period_ps"])
        limit = s.get("sta_limit_class", "reg2reg")
        sta_end = s["sta_worst_reg2reg_end"] if limit == "reg2reg" else s["sta_worst_in2reg_end"]
        sta_group = glsim.register_group(sta_end)
        groups = [w.split("(")[0] for w in s["sim_failure_registers"].split()]
        per_config.append(
            f"{s['config']} passes at {passing} ps and fails at {failing} ps, so its slowest "
            f"exercised path lies between them, {failing - predicted:+d} to "
            f"{passing - predicted:+d} ps from the static prediction ({predicted} ps, {limit}); the first "
            f"failing run's violations are at {names(groups) if groups else 'no flip-flop (a wrong result without a timing check)'}"
            + (", the register of the worst static path" if sta_group in groups else
               f" (the worst static path ends at {sta_group})")
            + (f"; it passes {predicted - passing} ps below the static limit" + below_limit_text(
                checks.get(s["config"]), passing, periods["fine_step_ps"])
               if predicted - passing > periods["fine_step_ps"] else ""))
    harmless = [f"{r['config']} {r['period_ps']} ps" for r in runs
                if r["pass"] == "no" and r["mismatches"] == "0" and r["x_outputs"] == "0"
                and r["events_equal_rtl"] == "yes"]
    harmless_note = (f" In {names(harmless)} timing checks fired but every result was right: the X "
                     "values the violated flip-flops took never reached an output. The pass rule "
                     "still counts these runs as failures." if harmless else "")
    if common_fail:
        common = (f"{names(common_ok) or 'No configuration'} pass with cell delays and timing checks "
                  f"active; {names(common_fail)} fail (`timing_runs.csv`).")
    else:
        common = ("Every configuration passes with cell delays and timing checks active: every "
                  "event equals the RTL run's.")
    resets = ", ".join(f"{k} {v}" for k, v in reset_viol.items())
    in2reg_rows = [s for s in summary if s.get("sta_in2reg_predicted_min_period_ps")]
    in2reg_note = ""
    if in2reg_rows:
        lim_in = [s["config"] for s in in2reg_rows if s.get("sta_limit_class") == "in2reg"]
        in2reg_note = (
            " The input-to-register paths are predicted the same way after subtracting the time at which "
            "the constraints let an input port change (input external delay, 20 % of the period, plus the "
            "driving cell's delay; `sta_in2reg_input_at_ns`), because the testbench changes its inputs at "
            "the clock edge. "
            + (f"That prediction is the larger one in {names(lim_in)}." if lim_in else
               "In every configuration the register-to-register prediction is the larger one, so in "
               "simulation the input paths of the rotators, which limit their synthesised clock, are not "
               "the limit."))
    return f"""
## 3. Timing-annotated simulation

**How.** The harness has no SDF option, and the testbench clock is a 10 ns
`localparam` that no plusarg changes. `syn/gls/timing.py` therefore compiles
the unchanged testbench, netlist and cell models plus `syn/gls/gls_clock.sv`,
a second top-level module that forces `tb_park_core.clk` to a clock of
`+period_ps`, with `vcs -sdf max:tb_park_core.dut:park_core.sdf +neg_tchk
-negdelay`. These runs switch the testbench's in_ready probe off
(`+probe=0`, docs/DESIGN.md 5): it restores `in_valid` at 60 % of the period,
which leaves `in_valid`'s paths 40 % of it instead of the 80 % the synthesis
constraint grants an input. {probe_text()} The functional runs of section 2,
at the testbench's own clock, keep it. Command protocol, event stream, edge
convention, scoreboard and
the RTL comparison are those of section 2; the stimulus is the protocol
scenario followed by both random parts in one run. A run passes when the
scoreboard finds nothing wrong, its events equal the RTL run's, and no timing
check fires at a non-reset edge.

SDF annotation as VCS reports it (`timing_annotation.csv`; the instances
without an SDF entry are the hierarchical modules and the testbench):

{table(["Config", "Instances annotated", "IOPATH annotated / in SDF", "INTERCONNECT entries",
        "Timing checks annotated / in models", "Negative checks"], ann_body)}

All INTERCONNECT delays are 0.000: the synthesis flow's best_case_tree wire
model gives nets capacitance but no RC delay. Which delay a cell then uses is
measured by `syn/gls/sdf_check.py` (`sdf_delay_check.csv`): every isolated
cell delay in a VCD of a short run at the common clock (one input changes,
the output follows) compared with the SDF value for that input pin, input
edge and output direction.

{table(["Config", "Delays checked", "Equal to SDF (%)", "Equal to the opposite input edge's SDF value (%)",
        "Neither (%)"], delay_body)}

The delays that take the opposite input edge's value are in {names(opposite_cells)}:
DC writes their delays per input edge, while their Verilog models describe
each path by an input condition and an output polarity, without an input
edge; for some transitions the simulator then applies the value DC wrote for
the other edge of the same input. The difference is up to the cell's
rise/fall asymmetry, tens of ps per cell, in either direction. The remaining
delays include output changes the isolation rule cannot attribute (for
example after an input leaves X). Simulated path delays through adders and
XOR trees can therefore differ from the static ones by a few tens of ps.

**At the common clock ({period_ns:.3f} ns).** {common} Timing checks fired
only at reset edges (distinct violations: {resets}): at the first edge,
{period_ns / 2:.2f} ns after time 0, a data register's input is still settling from the
testbench's initial input values; that edge is a reset edge and the register
is reloaded before its value is used. {"No hold check fired in any run." if not hold else f"{hold} hold violations in total (see below)."}

**Shortening the clock** (steps of {periods['coarse_step_ps']} ps below the
common period until a run fails, then {periods['fine_step_ps']} ps steps, so the
boundary is known to {periods['fine_step_ps']} ps; `timing_summary.csv`). The static prediction for
a register-to-register path is its arrival plus the library setup time,
which equals period minus clock uncertainty minus slack: the simulation has
no uncertainty margin, and outputs are sampled a full period later instead
of 20 % of the period before the edge.{in2reg_note} The static limit is the
larger of the two predictions.

{table(["Config", "Passes at common clock", "Shortest passing (ps)", "First failing (ps)",
        "First failure", "Violated registers at first failing period (count)", "STA slack (ns)",
        "STA worst reg-to-reg path", "STA reg-to-reg predicted (ps)", "STA in-to-reg predicted (ps)",
        "STA limit", "STA limit (ps)", "Shortest passing - STA limit (ps)"], sum_body)}

{". ".join(per_config)}.{harmless_note}

**The worst static path in simulation** (`syn/gls/sdf_check.py`,
`sdf_path_check.csv`). Each cell arc of the path that sets the static limit,
with the SDF value the static timing used for its input edge, the value of
the opposite input edge of the same pin, and how the arc's isolated
transitions in the delay check's VCD were timed; the endpoint's setup check
from the SDF. "As simulated" sums each arc's SDF value, or the opposite
edge's where every observed transition of that arc took it; "at most" also
takes the opposite edge's value where it is shorter and the arc was not seen
to use the SDF value (not observed, or both values seen):

{table(["Config", "Path", "Cell arcs", "Observed in isolation", "Timed with the opposite edge's value",
        "Static path: report increments + setup (ps)", "SDF values + setup (ps)", "As simulated (ps)",
        "At most this short (ps)",
        "Shortest passing (ps)"], path_body)}

{path_summary(checks, summary, periods['fine_step_ps'])}

Every run (`timing_runs.csv`; violations counted at non-reset edges, distinct
per register and edge; aborted = stopped after {MAX_X_EDGES} edges with X on
`in_ready`/`out_valid`):

{table(["Config", "Period (ps)", "Stage", "Pass", "Mismatches", "X outputs", "Aborted", "Setup",
        "Hold", "Other", "At reset edges", "First violation"], run_body)}
"""


def probe_text() -> str:
    """What the in_ready probe does to the common-period SDF runs
    (probe_check.csv, timing.py's repeat of each with the probe on)."""
    rows = optional_csv("probe_check.csv")
    if not rows:
        return "No run with the probe on was made (`probe_check.csv` is absent)."
    on = [r for r in rows if r["in_ready_probe"] == "on"]
    off = {r["config"]: r for r in rows if r["in_ready_probe"] != "on"}
    period = on[0]["period_ps"]
    failed = [r for r in on if r["pass"] != "yes"]
    passed = [r["config"] for r in on if r["pass"] == "yes"]
    if not failed:
        return (f"Repeated with the probe on, every common-period run ({period} ps) still passes "
                "(`probe_check.csv`), so switching it off changes no outcome here.")
    detail = "; ".join(
        f"{r['config']} {int(r['setup_violations']):,} setup and {int(r['hold_violations']):,} hold "
        f"violations at non-reset edges, {int(r['mismatches']):,} mismatches, {int(r['x_outputs']):,} "
        f"unknown outputs and {r['testbench_errors']} testbench errors"
        + (", stopped on unknown control signals" if r["aborted_on_x_control"] == "yes" else "")
        + f", against {int(off[r['config']]['setup_violations']):,} setup violations and "
        + ("a pass" if off[r["config"]]["pass"] == "yes" else "a failure") + " without the probe"
        for r in failed)
    one = len(failed) == 1
    return (f"Each common-period run ({period} ps) was repeated with the probe on (`probe_check.csv`): "
            f"{names([r['config'] for r in failed])} then fail{'s' if one else ''} ({detail})"
            + (f", while {names(passed)} pass{'es' if len(passed) == 1 else ''} either way" if passed else "")
            + ((". " + ("It passes" if one else "Each of them passes") + " without the probe, so the failure "
                "comes from the probe's pulse, not from the netlist at this clock, and every timing run keeps "
                "the probe off.")
               if all(off[r["config"]]["pass"] == "yes" for r in failed) else
               ". Not every one of them passes without the probe either (table of section 3)."))


def below_limit_text(check: dict | None, passing: int, step: int) -> str:
    """Why a netlist passes below its static limit, from its path check."""
    if check is None:
        return ""
    if not check["opposite"]:
        return ("; no arc of its worst static path was seen to take the opposite input edge's delay, so the "
                "stimulus probably never drives that path with its slowest transitions")
    arcs = names([f"{r['instance']} ({r['cell']}, {r['from_pin']} {r['from_edge']} to {r['to_pin']} "
                  f"{r['to_transition']}: {r['sdf_ps']} ps in the SDF, {r['sdf_opposite_edge_ps']} ps for the "
                  f"opposite edge, the latter in all {r['sim_equal_opposite_edge']} isolated transitions observed)"
                  for r in check["opposite"]])
    close = abs(check["simulated_ps"] - passing) <= step
    return (f": on its worst static path the simulator times {arcs}, so that path takes "
            f"{check['simulated_ps']} ps in simulation against {check['static_ps']} ps in the static analysis"
            + (", within one search step of the shortest passing period. That is the likely reason it passes "
               "below the static limit; the paths with the next largest static delays were not checked"
               if close else f", {check['simulated_ps'] - passing:+d} ps from the shortest passing period"))


def path_summary(checks: dict[str, dict | None], summary: list[dict], step: int) -> str:
    """One paragraph on what the path checks show for all netlists."""
    known = {c: k for c, k in checks.items() if k}
    if not known:
        return ""
    row = {s["config"]: s for s in summary}
    limit = lambda c: int(row[c].get("sta_limit_min_period_ps") or row[c]["sta_predicted_min_period_ps"])  # noqa: E731
    passing = {c: int(row[c]["sim_min_passing_period_ps"]) for c in known if row[c]["sim_min_passing_period_ps"]}
    agree = [c for c, k in known.items() if k["sdf_ps"] == k["static_ps"]]
    shorter = {c: k["static_ps"] - k["simulated_ps"] for c, k in known.items() if k["opposite"]}
    below = [c for c in passing if limit(c) - passing[c] > step]
    held = [c for c in shorter if c in passing and c not in below and shorter[c] > step]
    spread = max(k["static_ps"] - k["shortest_ps"] for k in known.values())
    text = (f"The SDF values plus the setup check add up to the static report's increments plus its setup time "
            f"in {len(agree)} of {len(known)} netlists; these sums of rounded increments differ from the static "
            f"limits of the table above by up to {max(abs(k['static_ps'] - limit(c)) for c, k in known.items())} ps. ")
    if shorter:
        text += (f"In {names([f'{c} ({d} ps)' for c, d in shorter.items()])} the simulator times at least one arc "
                 "of the limiting path with the opposite input edge's value, which makes that path shorter in "
                 "simulation by the amount in brackets. ")
    if held:
        text += (f"Yet {names(held)} still fail{'s' if len(held) == 1 else ''} within one search step of the "
                 "static limit: other paths, whose static delay is close to the worst one, limit the simulation "
                 "there. ")
    text += (f"{'Only ' + names(below) + ' passes' if below else 'No netlist passes'} more than one step below the "
             "static limit. The worst static path alone therefore does not predict where a timing simulation "
             "fails; it shows how one can pass below the static limit with no error in either, by up to "
             f"{spread} ps on these paths, so a timing simulation of these netlists does not check the static "
             "limit more closely than that. It confirms that each netlist works at the clock it was built for.")
    return text


def span_text(values, fmt: str) -> str:
    """"a to b", or "a" when all values print the same."""
    low, high = fmt.format(min(values)), fmt.format(max(values))
    return low if low == high else f"{low} to {high}"


def toggles_text(change: dict[str, float], flops: dict[str, tuple[float, float]]) -> str:
    """What taking the pins as independent does to energy per transform."""
    if not change:
        return ""
    verb = ("overstates" if min(change.values()) > 0 else "understates" if max(change.values()) < 0 else "changes")
    logic = max(abs(d - f) for f, d in flops.values())
    return (f"Taking the pins as independent {verb} energy per transform by "
            f"{span_text(change.values(), '{:+.1f}')} % here. The difference is in the flip-flops, whose parts "
            f"change by {span_text([f for f, _ in flops.values()], '{:+.2f}')} pJ per transform; the logic parts "
            f"change by no more than {logic:.2f} pJ.")


def datapath_energy(configs: list[str]) -> tuple[str, str, dict[str, dict[str, float]]]:
    """Instance, design and per-configuration energy parts (pJ) of the datapath
    block, from block_energy.csv."""
    parts = ("energy_per_transform", "leakage", "idle_dynamic", "data_dependent")
    rows = [b for b in glslib.read_csv(R / "block_energy.csv") if b["design"].startswith(DATAPATH_DESIGN)]
    energy = {b["config"]: {p: float(b[f"est_{p}_pj"]) for p in parts} for b in rows}
    return rows[0]["instance"], rows[0]["design"], {c: energy[c] for c in configs if c in energy}


def power_section(period_ns: float) -> str:
    rows = glslib.read_csv(R / "power.csv")
    record = json.loads((R / "power_record.json").read_text())
    configs = list(dict.fromkeys(r["config"] for r in rows))
    cfgs = {c: glslib.design(c) for c in configs}
    sim = {(r["config"], r["workload"]): r for r in rows if r["workload"] in ("stream", "duty")}
    vect = by_config([r for r in rows if r["workload"] == "vectorless"])
    f = lambda c, w, k, d=1: number(sim[c, w][k], d)  # noqa: E731

    split = {r["config"]: r for r in glslib.read_csv(R / "energy_area_time.csv")}
    stream_body = [[c, cfgs[c].ii, sim[c, "stream"]["transforms_in_window"], sim[c, "stream"]["window_cycles"],
                    f(c, "stream", "est_switching_uw"), f(c, "stream", "est_internal_uw"),
                    f(c, "stream", "est_clock_net_switching_uw"), f(c, "stream", "est_leakage_uw"),
                    f(c, "stream", "est_total_uw"), sim[c, "stream"]["est_energy_per_transform_pj"],
                    split[c]["est_switching_energy_per_transform_pj"],
                    split[c]["est_internal_energy_per_transform_pj"],
                    split[c]["est_clock_net_energy_per_transform_pj"],
                    split[c]["est_leakage_energy_per_transform_pj"],
                    f(c, "stream", "est_data_input_nets_switching_uw"),
                    sim[c, "stream"]["saif_nets_annotated_pct"], sim[c, "stream"]["saif_conflicts"]]
                   for c in configs]
    duty_body = [[c, sim[c, "duty"]["transforms_in_window"], sim[c, "duty"]["window_cycles"],
                  f(c, "duty", "est_switching_uw"), f(c, "duty", "est_internal_uw"),
                  f(c, "duty", "est_clock_net_switching_uw"),
                  f(c, "duty", "est_leakage_uw"), f(c, "duty", "est_total_uw"),
                  sim[c, "duty"]["est_energy_per_tick_nj"], f(c, "duty", "est_data_input_nets_switching_uw", 3),
                  sim[c, "duty"]["saif_nets_annotated_pct"], sim[c, "duty"]["saif_conflicts"]]
                 for c in configs]

    clock_nets = {c: record["configs"][c]["clock_nets"] for c in configs}
    clock_body = []
    pin_ratio = {}
    for c in configs:
        d = sim[c, "duty"]
        load, wire = float(d["est_clock_net_load_ff"]), float(d["est_clock_net_wire_ff"])
        pins, nominal = float(d["est_clock_net_pins_ff"]), float(d["est_clock_net_pins_nominal_ff"])
        pin_ratio[c] = pins / nominal
        clock_uw = float(d["est_clock_net_switching_uw"])
        clock_body.append([c, sum(n["load_pins"] for n in clock_nets[c]), number(load), number(wire),
                           number(pins), number(nominal), number(clock_uw), number(clock_uw * wire / load),
                           f"{100 * clock_uw / float(d['est_total_uw']):.1f}"])
    wire_load = record["configs"][configs[0]]["wire_load"]
    toggles_body, toggles_change, toggles_flops = [], {}, {}
    tparts = {(r["config"], r["part"]): r for r in glslib.read_csv(R / "energy_parts.csv")
              if r["workload"] == "stream_toggles"}
    sparts = {(r["config"], r["part"]): r for r in glslib.read_csv(R / "energy_parts.csv")
              if r["workload"] == "stream"}
    for c in configs:
        t = next((r for r in rows if r["config"] == c and r["workload"] == "stream_toggles"), None)
        if t is None:
            continue
        state, toggles = float(sim[c, "stream"]["est_energy_per_transform_pj"]), float(t["est_energy_per_transform_pj"])
        flops = sum(float(tparts[c, p]["est_energy_per_transform_pj"]) - float(sparts[c, p]["est_energy_per_transform_pj"])
                    for (cc, p), r in tparts.items() if cc == c and r["kind"] == "flip-flops")
        logic = sum(float(tparts[c, p]["est_energy_per_transform_pj"]) - float(sparts[c, p]["est_energy_per_transform_pj"])
                    for (cc, p), r in tparts.items() if cc == c and r["kind"] == "logic")
        toggles_change[c] = 100 * (toggles - state) / state
        toggles_flops[c] = (flops, toggles - state)
        toggles_body.append([c, f"{state:.2f}", f"{toggles:.2f}", f"{toggles - state:+.2f}",
                             f"{toggles_change[c]:+.1f}", f"{flops:+.2f}", f"{logic:+.2f}"])

    group_body = [[c, w, f(c, w, "est_clock_network_dynamic_uw"), f(c, w, "est_clock_net_switching_uw"),
                   f(c, w, "est_register_dynamic_uw", 3), f(c, w, "est_combinational_dynamic_uw", 3),
                   f(c, w, "est_leakage_uw"), f(c, w, "est_total_uw")]
                  for c in configs for w in ("stream", "duty")]

    block_body = [[b["config"], b["instance"], b["design"], b["est_stream_share_pct"],
                   b["est_energy_per_transform_pj"], b["est_leakage_pj"], b["est_idle_dynamic_pj"],
                   b["est_data_dependent_pj"]] for b in glslib.read_csv(R / "block_energy.csv")]

    parts = [p for p in glslib.read_csv(R / "energy_parts.csv") if p["workload"] == "stream"]
    part_names = [p for p in PART_LABELS if any(r["part"] == p for r in parts)]
    part_of = {(r["config"], r["part"]): r for r in parts}
    part_body = [[c, *(f"{float(part_of[c, p]['est_energy_per_transform_pj']):.2f} "
                       f"({part_of[c, p]['est_share_pct']})" if float(part_of[c, p]["cells"] or 0)
                       or p == "clock_net" else "-" for p in part_names),
                  sim[c, "stream"]["est_energy_per_transform_pj"]] for c in configs]
    duty_parts = {(r["config"], r["part"]): r for r in glslib.read_csv(R / "energy_parts.csv")
                  if r["workload"] == "duty"}
    duty_part_body = [[c, *(f"{float(duty_parts[c, p]['est_total_uw']):.1f} ({duty_parts[c, p]['est_share_pct']})"
                            if float(part_of[c, p]["cells"] or 0) or p == "clock_net" else "-" for p in part_names),
                       f(c, "duty", "est_total_uw")] for c in configs]
    duty_blocks = [[b["config"], b["instance"], b["design"], b["est_switching_uw"], b["est_internal_uw"],
                    b["est_leakage_uw"], b["est_total_uw"], b["share_pct"]]
                   for b in glslib.read_csv(R / "power_blocks.csv") if b["workload"] == "duty" and b["depth"] == "1"]
    areas = {(r["config"], r["part"]): r["area_um2"] for r in parts}
    area_body = [[c, *(number(areas[c, p], 0) if float(areas[c, p]) else "-" for p in part_names
                       if p != "clock_net")] for c in configs]

    inputs = by_config(glslib.read_csv(R / "datapath_inputs.csv"))
    dp_configs = [c for c in configs if c in inputs]
    ports = [r["port"] for r in inputs[dp_configs[0]]] if dp_configs else []
    toggles = {c: {r["port"]: float(r["toggles_per_transform"]) for r in inputs[c]} for c in dp_configs}
    input_body = [[c, *(f"{toggles[c][p]:.2f}" for p in ports)] for c in dp_configs]
    port_rows = by_config(optional_csv("port_toggles.csv"))
    out_ports = [r["port"] for r in port_rows[configs[0]] if r["direction"] == "output"] if port_rows else []
    port_body = [[c, *(next(r["toggles_per_transform"] for r in port_rows[c] if r["port"] == p) for p in out_ports)]
                 for c in configs if c in port_rows]

    vect_body, reproduced = [], []
    for c in configs:
        committed, low, medium = vect[c][:3]
        ratio = float(sim[c, "stream"]["est_dc_total_uw"]) / float(committed["est_dc_total_uw"])
        vect_body.append([c, number(committed["est_dc_total_uw"]), number(low["est_dc_total_uw"]),
                          number(medium["est_dc_total_uw"]), f(c, "stream", "est_dc_total_uw"),
                          f"{ratio:.2f}", f(c, "duty", "est_dc_total_uw"), number(low["est_clock_net_switching_uw"])])
        reproduced.append(abs(float(medium["est_dc_total_uw"]) / float(committed["est_dc_total_uw"]) - 1))

    designs = [c for c in configs if not cfgs[c].is_variant]
    energies = {c: float(sim[c, "stream"]["est_energy_per_transform_pj"]) for c in configs}
    order = sorted(designs, key=energies.get)
    vectorless_order = sorted(designs, key=lambda c: float(vect[c][0]["est_dc_total_uw"]))
    duty_order = sorted(designs, key=lambda c: float(sim[c, "duty"]["est_total_uw"]))
    duty_rest = {c: float(sim[c, "duty"]["est_data_dynamic_uw"]) for c in configs}
    clocking = {c: (float(sim[c, "duty"]["est_clock_network_dynamic_uw"])
                    + float(sim[c, "duty"]["est_clock_net_switching_uw"])) / float(sim[c, "duty"]["est_total_uw"])
                for c in configs}
    leak_share = {c: float(sim[c, "duty"]["est_leakage_uw"]) / float(sim[c, "duty"]["est_total_uw"])
                  for c in configs}
    netlist = {(r["config"], r["quantity"]): r["rerun"] for r in glslib.read_csv(R / "netlist_check.csv")}
    ff_order = sorted(designs, key=lambda c: int(netlist[c, "ff_count"]))
    slice_info = record["configs"][configs[0]]["robot_slice"]
    traces = sorted({record["configs"][c]["robot_slice"]["trace"] for c in configs})
    trace_of = {c: record["configs"][c]["robot_slice"]["trace"] for c in configs}
    float_trace = [c for c in configs if trace_of[c].endswith("trace_float.csv")]

    instance, design, dp = datapath_energy(configs)
    fixed = {c: dp[c]["leakage"] + dp[c]["idle_dynamic"] for c in dp}
    lo, hi = min(dp, key=lambda c: dp[c]["data_dependent"]), max(dp, key=lambda c: dp[c]["data_dependent"])

    def per_config(values: dict[str, float]) -> str:
        return names([f"{v:.1f} pJ in {c}" for c, v in values.items()])

    datapath_note = (
        f"\n* The datapath `{instance}` ({design}) is the same RTL in every core that has one. Per "
        f"transform in the stream it takes {per_config({c: dp[c]['energy_per_transform'] for c in dp})} "
        "(`block_energy.csv`). Its leakage and idle dynamic power (mostly flip-flop clock pins) "
        f"accrue on each of the II cycles a transform occupies: {per_config(fixed)}. The "
        f"data-dependent rest is {per_config({c: dp[c]['data_dependent'] for c in dp})}; {hi} takes "
        f"{dp[hi]['data_dependent'] / dp[lo]['data_dependent']:.1f} times as much as {lo}. Section 5 "
        "measures how much of that the hold removes.")
    feedback = ", ".join(f"{record['configs'][c]['robot_slice']['forward_feedback_reproduced']} ({c})"
                         for c in configs)
    float_note = (f" No closed-loop trace of {names(sorted({glslib.design(c).base.name for c in float_trace}))} "
                  "is in `results/robot`, so their slice comes from the float model's loop, "
                  "`trace_float.csv`, whose feedback is unquantised and is not compared."
                  if float_trace else "")
    cores_csv = glslib.ROOT / "results" / "robot" / "cores.csv"
    peaks = {r["config"]: r for r in glslib.read_csv(cores_csv)} if cores_csv.is_file() else {}
    loaded = [peaks[glslib.design(c).base.name] for c in configs if glslib.design(c).base.name in peaks]
    load_note = ""
    if loaded and all(r.get("fwd_input_peak_code") and r.get("inv_input_peak_code") for r in loaded):
        fwd = max(int(r["fwd_input_peak_code"]) for r in loaded) / 32768
        inv = max(int(r["inv_input_peak_code"]) for r in loaded) / 32768
        load_note = (f" At this load the forward inputs (currents) reach at most {100 * fwd:.1f} % and the "
                     f"inverse inputs (voltages) {100 * inv:.1f} % of the 16-bit word "
                     "(`results/robot/cores.csv`, `fwd_input_peak_code`, `inv_input_peak_code`): the duty "
                     "power is that of small operands, while the stream covers the unit disk.")
    return f"""
## 4. Power and energy per transform

`syn/gls/power.py` records SAIF switching activity of `tb_park_core.dut` from
the SDF-annotated build of section 3 clocked at {period_ns:.3f} ns (VCS
`$toggle_start` / `$toggle_report`, gate-level monitoring on), for two
workloads, and checks that each run passes the scoreboard and that its events
equal the RTL run's. Before it records, the simulator reads a library forward
SAIF that Design Compiler's `lib2saif` wrote for the cell library
(`$read_lib_saif`), so the SAIF holds state- and path-dependent activity: for
each flip-flop, for example, how often its clock rose with D equal to Q and
with D different from Q, which the library charges differently (capturing a
new value costs more). `power.py` refuses a SAIF without such entries. Design
Compiler (`syn/gls/dc_power.tcl`) reads the netlist and its SDC (library,
operating conditions, wire-load model, driving cells and loads of the
synthesis run), then each SAIF, and reports power.

* **stream**: {record['stream_transforms']:,} requests offered on every cycle
  (unit-disk vectors, uniform phase codes, both modes; seed unit_disk =
  {record['seeds']['unit_disk']}), the same requests for every core. The window
  starts when the pipeline is full and ends at the last acceptance: a whole
  number of initiation intervals, each with one input and one output transfer.
* **duty**: the robot control tick, {record['duty_tick_cycles']:,} cycles
  (100 us at {period_ns:.3f} ns, rounded to whole cycles): one forward and one
  inverse transform, then idle. Inputs are {record['duty_ticks'] + 2} consecutive
  ticks of a closed-loop trace ({names([f'`{t}`' for t in traces])}; a `-hold0` variant uses
  its base configuration's) from t = {slice_info['first_tick_s']} s, mid-lift,
  re-quantised as `robot/backends.py` does; the integer oracle on the
  re-quantised forward request reproduces the recorded i_d, i_q feedback in
  {feedback} ticks.{float_note}{load_note} The first tick is a lead-in; the window
  holds the next {record['duty_ticks']} ticks.

![Energy per transform and robot-duty power](energy_power.png)

All power and energy numbers are **ESTIMATES** from gate-level switching
activity with pre-layout wire-load parasitics at the slow corner
ss0p95v125c and an ideal clock (no clock tree) (`power.csv`). SAIF coverage
is the share of nets DC annotated from the file (`report_saif`); conflicts
are nets whose hierarchical aliases carried different counts (PWR-19; DC
uses the higher).

**What the totals contain.** *Switching* power is the charging of net
capacitance (wire-load wire plus pins), *internal* power the short-circuit
and internal-node power of the cells, *leakage* the static power of every
cell. Design Compiler's `report_power` leaves out the switching power of nets
driven by input ports, and the clock net is one of them: on every cycle the
clock charges the clock pins of all flip-flops and the clock wire.
`power.py` reports it with `report_power -net -include_input_nets` and adds
it to every total below ("clock net"). The data inputs' nets are charged by
whatever drives the core, as the core charges its own output loads; their
switching power is listed but not added. Energy per transform = total power
x {period_ns:.3f} ns x II.

Continuous stream at the core's own II (power in uW, energy per transform in pJ):

{table(["Config", "II", "Transforms in window", "Window cycles", "Switching (uW)", "Internal (uW)",
        "Clock net (uW)", "Leakage (uW)", "Total (uW)", "Energy / transform (pJ)", "of which switching",
        "internal", "clock net", "leakage", "Data input nets, not in total (uW)", "SAIF nets annotated (%)",
        "SAIF conflicts"], stream_body)}

Robot duty cycle:

{table(["Config", "Transforms in window", "Window cycles", "Switching (uW)", "Internal (uW)", "Clock net (uW)",
        "Leakage (uW)", "Average total (uW)", "Energy per 100 us tick (nJ)",
        "Data input nets, not in total (uW)", "SAIF nets annotated (%)", "SAIF conflicts"], duty_body)}

**Why state-dependent activity.** The same stream recorded without the
library forward SAIF (workload `stream_toggles` of `power.csv` and
`energy_parts.csv`: toggle counts and static probabilities only) leaves
Design Compiler to take the pins of every cell as independent. It then
charges a flip-flop's capture energy on a share of the cycles computed from
the static probabilities of D and Q, also in registers that hold their value
for most cycles. Energy per transform in pJ, the same netlists, stimulus and
window:

{table(["Config", "State-dependent SAIF", "Toggle counts only", "Difference", "Difference (%)",
        "of which flip-flops", "of which logic"], toggles_body)}

{toggles_text(toggles_change, toggles_flops)} Every other number in this directory uses
the state-dependent SAIF. (The previous revision of this directory used toggle
counts only.)

**The clock net** (`raw/<config>/clock_nets.rpt`, `input_nets_*.rpt`). Its
load is the flip-flops' clock-pin capacitance plus the wire capacitance of the
wire-load model {wire_load['model']}, whose table ends at fanout
{wire_load['table_max_fanout']}; beyond that DC extrapolates the wire length
linearly (slope {wire_load['slope']:g}), so for a net of hundreds or thousands of
loads the wire part is a rough guess at what a clock tree's wires would add.
`high_fanout_net_threshold` is set to 0 so that the clock net is modelled like
every other net (with DC's default of 1000, a net with more loads gets a
placeholder capacitance instead). The clock net's switching power is the same
in every workload, because the clock toggles on every cycle.

The load is the one `report_power` charges: the wire-load wire plus the clock
pins at the upper end of their Liberty rise-capacitance range (`report_net`'s
LoadUR column, which `power.py` checks against it), {span_text(pin_ratio.values(), "{:.3f}")} times
their nominal capacitance. The wire part is the same in
every capacitance figure of the net (`total_capacitance_max` minus the pins'
nominal capacitance).

{table(["Config", "Clock load pins", "Clock-net load, as report_power charges it (fF)",
        "of which wire-load wire (fF)", "of which clock pins, upper rise capacitance (fF)",
        "Clock pins, nominal capacitance (fF)", "Clock-net switching (uW)", "of which wire (uW)",
        "Share of the duty total (%)"], clock_body)}

Dynamic power by power group, the clock net, and leakage (uW). DC's
clock-network group is the flip-flops' internal power at their clock pins, as
there are no clock-tree cells: it includes the energy of capturing a new
value, which the library charges at the clock pin when D differs from Q; the
register group is the rest of the flip-flops' power:

{table(["Config", "Workload", "Clock pins (clock-network group, incl. data capture)", "Clock net", "Registers",
        "Combinational", "Leakage, all cells", "Total"], group_body)}

**By block** (`block_energy.csv`; DC's hierarchical report, which prints
three significant digits and has no clock net, as the clock net belongs to
the top level). Energy per transform in the stream = block power x
{period_ns:.3f} ns x II, split into leakage, idle dynamic (the block's dynamic
power in the duty workload, which is idle but for two transforms per tick)
and the data-dependent rest (stream minus idle dynamic power). The rotator
cores have one block: synthesis removes every cell of their idle `u_dp`.

{table(["Config", "Block", "Design", "Share of the DC-scope total, stream (%)", "Energy / transform (pJ)",
        "Leakage (pJ)", "Idle dynamic (pJ)", "Data-dependent (pJ)"], block_body)}

**By part** (`energy_parts.csv`, `raw/<config>/parts*.rpt`). The hierarchy
does not separate multipliers from sums, or a rotator's input scaling from
its rotation chain, so `dc_power.tcl` puts every leaf cell into exactly one
part and reports each part's power (`report_power -cell`, which charges each
net's switching to the cell that drives it). Logic is assigned by the cones
of `syn/dc_synth.tcl` (`results/synth`, `cones.rpt`), taken in this order so
that a cell in two cones is counted once: the multipliers (cells inside
`u_dp` in the fan-in of the product registers), the datapath sums, the logic
in front of the register after the rotation, the rotation loop (the fan-in of
the rotation registers that is also in their fan-out: the micro-rotation
chain and, in a folded core, the multiplexers that load either the next
rotation state or a new request), the logic in the fan-out of the x, y and
theta pins up to the first registers (ROMs, z0 and quadrant, the rotators'
gain-compensation constant multipliers and quarter turn), the rest of the
rotation registers' fan-in (counted as rotation logic too: a pipelined core's
first stage fed by its input registers), and other logic (control);
flip-flops by register name. The rotation loop comes before the input logic
because a folded rotator's load multiplexers are in the fan-out of the pins
as well (its rotation registers load the scaled input); taken the other way
round they would count as input logic there but as rotation logic in the
folded engine. The parts add up to `report_power`'s total of the same run
within {100 * 0.005:.1f} % (checked by `power.py`). Energy per transform in the stream in pJ,
share of the total with the clock net in brackets (%):

{table(["Config", *[PART_LABELS[p] for p in part_names], "Total (pJ)"], part_body)}

The same parts at the robot duty (average power in uW, share of the total
with the clock net in brackets, %; `energy_parts.csv`, workload duty):

{table(["Config", *[PART_LABELS[p] for p in part_names], "Total (uW)"], duty_part_body)}

and by block (`power_blocks.csv`, workload duty; DC's hierarchical report,
without the clock net):

{table(["Config", "Block", "Design", "Switching (uW)", "Internal (uW)", "Leakage (uW)", "Total (uW)",
        "Share of the DC-scope total (%)"], duty_blocks)}

Cell area of each part (um^2, `energy_parts.csv`; the logic parts are not
the synthesis cones, which overlap):

{table(["Config", *[PART_LABELS[p] for p in part_names if p != "clock_net"]], area_body)}

Toggles per transform of every input port of the datapath `{instance}` in the
stream window, summed over the port's bits (`datapath_inputs.csv`, counted
from the stream SAIF; a measurement, not an estimate), and of the outputs of
`park_core` (`port_toggles.csv`; `u`, `v` are the nets of the core's last
register):

{table(["Config", *ports], input_body)}

{table(["Config", *out_ports], port_body)}

**Against the vectorless estimate** (total power, uW, in `report_power`'s own
scope, without the clock net, which the committed estimate leaves out as
well). The committed synthesis estimate (`results/synth/synth_summary.csv`)
assumes a toggle rate of 0.1 per cycle on every input. On the reloaded
netlist DC reproduces it within {100 * max(reproduced):.2f} % at analysis effort
medium; its default (low) effort propagates different internal activities:

{table(["Config", "Vectorless, synthesis run", "Vectorless, reloaded, low", "Vectorless, reloaded, medium",
        "SAIF stream", "SAIF stream / synthesis vectorless", "SAIF duty", "Clock net, not in these columns"],
       vect_body)}

**Findings.**
* Energy per transform in the stream, lowest first, designs only: {", ".join(f"{c} {energies[c]:.2f} pJ" for c in order)}.
  The vectorless estimate orders the same cores {" < ".join(vectorless_order)} by power at an
  assumed activity; it says nothing about energy per transform, which also
  depends on II.{datapath_note}
* In the robot duty cycle the average power is clocking, the flip-flops'
  clock-pin power plus the clock net's switching power
  ({", ".join(f"{100 * clocking[c]:.0f} % in {c}" for c in designs)}), and leakage
  ({", ".join(f"{100 * leak_share[c]:.0f} %" for c in designs)}); all other
  switching, the two transforms per tick included, adds {", ".join(f"{duty_rest[c]:.3f} uW ({c})" for c in designs)}.
  The duty-cycle order {" < ".join(duty_order)} is
  {"the" if duty_order == ff_order else "not the"} order of the flip-flop counts
  ({", ".join(f"{c} {netlist[c, 'ff_count']}" for c in designs)}). Gating the clock while
  the core is idle (this flow inserts no clock gating) would remove the
  clocking part; leakage would remain.
"""


# --------------------------------------------------------------------------
# Mechanism notes, bound to the RTL they were checked in
# --------------------------------------------------------------------------

def hold_value(hold: dict[tuple[str, str], dict], pair: str, key: str, column: str) -> float:
    return float(hold[pair, key][column])


def folded_engine_note(hold: dict[tuple[str, str], dict]) -> str:
    """What the folded CORDIC engine's two HOLD_COEF settings do, as read in
    rtl/trig_cordic_folded.sv, and what the measurement shows of it."""
    v = lambda key, col: hold_value(hold, "fold14", key, col)  # noqa: E731
    return (
        "\n* **fold14, how.** In the `rtl/trig_cordic_folded.sv` these netlists were synthesised from, block "
        "`g_hold` (HOLD_COEF = 1) loads the coefficient register `out_cos`, `out_sin` = `cordic_post(rot, "
        "held.quad)` and the aligned `out_mode`, `out_x`, `out_y` only at the edge at which `done` is high, "
        "one per transform; block `g_every_edge` (HOLD_COEF = 0) loads them on every edge. `out_valid` marks "
        f"the same edge in both. `rot` changes on each of the {glslib.design('fold14').rotation_cycles} rotation "
        "cycles, so without the hold the "
        "datapath's `in_cos` and `in_sin`, and through them the four multipliers and the product registers "
        "(`park_datapath.sv` loads `p_xc` .. `p_yc` on every edge), follow every intermediate rotation "
        f"state: {v('coef_toggles', 'hold_coef_0'):.1f} coefficient-input toggles per transform against "
        f"{v('coef_toggles', 'hold_coef_1'):.1f} with the hold. The x, y and mode copies change only when "
        "a new request is accepted either way.")


def folded_rotator_note(hold: dict[tuple[str, str], dict]) -> str:
    """What the folded rotator's two settings do, as read in rtl/park_rot_folded.sv."""
    v = lambda key, col: hold_value(hold, "rfold14", key, col)  # noqa: E731
    return (
        "\n* **rfold14, how.** In the `rtl/park_rot_folded.sv` these netlists were synthesised from, "
        "`park_core` passes HOLD_COEF as HOLD_OUT; block `g_hold` loads the output register `u`, `v` = "
        "`rot_post(rot.x)`, `rot_post(rot.y)` only when `done` is high, block `g_every_edge` (HOLD_OUT = 0) "
        "on every edge. Here nothing inside the core follows that register: `u` and `v` are `park_core`'s "
        "output pins. Without the hold they follow every intermediate rotation state "
        f"({v('output_toggles', 'hold_coef_0'):.1f} toggles per transform on `u` and `v` against "
        f"{v('output_toggles', 'hold_coef_1'):.1f}), so the saving is that register's own switching and "
        "that of the output nets, each loaded with the output load of the synthesis constraints, plus "
        "whatever a downstream block would do with values that change on every cycle.")


# Explanations of a measured mechanism, each checked in one RTL file at the
# SHA-256 given.  A note is written only for netlists synthesised from
# exactly that file: for any other RTL the report stops until the note has
# been checked against it (the explanation of the folded engine written for
# the RTL before HOLD_COEF became false when the hold was added).
MECHANISMS: dict[str, tuple[Callable[[dict], str], str, str]] = {
    "fold": (folded_engine_note, "rtl/trig_cordic_folded.sv",
             "b70a75d734e7b456477a639aab09c8a82e9ffe5e79bcde8c697d810d3369b232"),
    "rfold": (folded_rotator_note, "rtl/park_rot_folded.sv",
              "bdbdc5c0ff37038c56f3b16db5be955810675a555abfb2f88954001e31b39ec8"),
}


def mechanism_notes(archs: list[str], hold: dict[tuple[str, str], dict], measured: dict[str, str]) -> str:
    """The MECHANISMS notes of the architectures in ``archs`` that have one;
    ``measured`` maps RTL files to the SHA-256 the netlists were made from."""
    notes = []
    for arch in dict.fromkeys(archs):
        if arch not in MECHANISMS:
            continue
        note, rel, checked = MECHANISMS[arch]
        if measured.get(rel) != checked:
            raise SystemExit(f"syn/gls/report.py: the {arch} note was checked in {rel} with SHA-256 "
                             f"{checked[:12]}..., but the netlists were synthesised from "
                             f"{(measured.get(rel) or 'no such file')[:12]}...; check the note "
                             "against that RTL and update MECHANISMS")
        notes.append(note(hold))
    return "".join(notes)


# --------------------------------------------------------------------------
# Hold, rotators, energy against area and time
# --------------------------------------------------------------------------

def variation_note() -> str:
    """The synthesis area variation the area costs must be read against."""
    record = json.loads((R / "compare_record.json").read_text())
    area = record.get("synth_variation_threshold_pct", {}).get("area_um2")
    if not area:
        return ""
    return (f"Each setting is one synthesis run, and synthesis alone moves the area of identical RTL by up to "
            f"{area} % (`results/synth/variation.csv`); the split by part above separates the hold's own cells "
            "from that variation")


def above_idle_text(config: str, reference: str) -> str:
    """The datapath's dynamic energy per transform above its duty level
    (the rule's data-dependent part) by part, ``config`` against
    ``reference`` (energy_parts.csv)."""
    parts = {(r["config"], r["workload"], r["part"]): r for r in glslib.read_csv(R / "energy_parts.csv")}
    period_ns = glslib.common_period_ps() / 1000

    def above(c: str, part: str) -> float:
        dyn = lambda w: float(parts[c, w, part]["est_internal_uw"]) + float(parts[c, w, part]["est_switching_uw"])  # noqa: E731
        return (dyn("stream") - dyn("duty")) * period_ns * glslib.design(c).ii / 1000

    labels = {"multipliers": "multipliers", "datapath_sums": "sums", "datapath_registers": "registers"}
    if not all((c, w, p) in parts for c in (config, reference) for w in ("stream", "duty") for p in labels):
        return ""
    split = ", ".join(f"{label} {above(config, p):.2f} against {above(reference, p):.2f}" for p, label in labels.items())
    return (f"The datapath's dynamic energy per transform above its level at the duty, which the rule takes "
            f"from {reference}, is by part ({config} against {reference}, pJ, `energy_parts.csv`): {split}. ")


def hold_numbers(hold: dict[tuple[str, str], dict], pair: str) -> dict[str, float]:
    """Differences HOLD_COEF 1 - 0 of one pair (hold.csv): the whole core, the
    parts the hold changes (``*_hold``) and the rest of the core (``*_rest``),
    and the shares of the core (``*_pct``)."""
    d = lambda key: float(hold[pair, key]["hold1_minus_hold0"])  # noqa: E731
    pct = lambda key: float(hold[pair, key]["change_pct_of_core"] or hold[pair, key]["change_pct"])  # noqa: E731
    out = {}
    for name, whole, hold_key, rest_key in (("area", "area_um2", "area_hold_um2", "area_elsewhere_um2"),
                                            ("total", "total_pj", "total_hold_pj", "total_elsewhere_pj"),
                                            ("duty", "duty_uw", "duty_hold_uw", "duty_elsewhere_uw"),
                                            ("leakage", "duty_leakage_uw", "duty_leakage_hold_uw",
                                             "duty_leakage_elsewhere_uw"),
                                            ("dynamic", "dynamic_pj", "dynamic_hold_pj", "dynamic_elsewhere_pj")):
        out.update({name: d(whole), f"{name}_hold": d(hold_key), f"{name}_rest": d(rest_key),
                    f"{name}_pct": pct(whole), f"{name}_hold_pct": pct(hold_key)})
    for name, key in (("area", "area_elsewhere_largest_part_um2"), ("total", "total_elsewhere_largest_part_pj"),
                      ("duty", "duty_elsewhere_largest_part_uw")):
        if (pair, key) in hold:
            out[f"{name}_largest"] = d(key)
            out[f"{name}_largest_part"] = hold[pair, key]["part_set"]
    return out


def short_label(part: str) -> str:
    return PART_LABELS.get(part, part).split(" (")[0]


def largest_text(n: dict, name: str, unit: str) -> str:
    """"the <part>, the unchanged part that differs most, by <value> <unit>"."""
    if f"{name}_largest" not in n:
        return ""
    return (f"the {short_label(n[f'{name}_largest_part'])}, the unchanged part that differs most, by "
            f"{n[f'{name}_largest']:+.2f} {unit}")


def scale_text(n: dict) -> str:
    """For scale: the unchanged part that differs most in energy per transform and at the duty."""
    if "total_largest" not in n or "duty_largest" not in n:
        return ""
    if n["total_largest_part"] == n["duty_largest_part"]:
        return (f"For scale: of the parts with the same RTL and activity in both netlists, the "
                f"{short_label(n['total_largest_part'])} differs most, by {n['total_largest']:+.2f} pJ per "
                f"transform and {n['duty_largest']:+.2f} uW at the duty. ")
    return (f"For scale: of the parts with the same RTL and activity in both netlists, the "
            f"{short_label(n['total_largest_part'])} differs most in energy per transform "
            f"({n['total_largest']:+.2f} pJ) and the {short_label(n['duty_largest_part'])} at the duty "
            f"({n['duty_largest']:+.2f} uW). ")


# A whole-core difference does not measure the hold when the rest of the
# core, which the hold does not change, differs by at least this share of
# what the parts the hold changes differ by.
REST_SHARE = 0.5


def rest_decides(n: dict[str, float], key: str) -> bool:
    return abs(n[f"{key}_rest"]) >= REST_SHARE * abs(n[f"{key}_hold"])


def whole_core_note(n: dict[str, float]) -> str:
    """Which whole-core differences of a pair the rest of the core decides."""
    units = {"area": "um^2", "total": "pJ per transform", "duty": "uW at the duty"}
    noisy = [k for k in units if rest_decides(n, k)]
    listed = names([f"{n[k]:+.2f} {units[k]} (rest of the core {n[f'{k}_rest']:+.2f})" for k in units])
    if not noisy:
        return (f"The whole-core differences, {listed}, are dominated by the parts the hold changes. ")
    what = {"area": "area", "total": "energy per transform", "duty": "duty power"}
    return (f"The whole-core differences are {listed}. In "
            f"{'all three' if len(noisy) == 3 else names([what[k] for k in noisy])} the rest of the core, whose "
            f"RTL and activity are the same in both settings, differs by at least {100 * REST_SHARE:.0f} % of what "
            "the parts the hold changes differ by, so "
            + ("those whole-core numbers mix" if len(noisy) > 1 else "that whole-core number mixes")
            + " the hold with the variation between two synthesis runs and do"
            + ("" if len(noisy) > 1 else "es") + " not measure it. ")


def rate_text(rate: dict, prefix: str = "hold_parts_") -> str:
    """The break-even rate of one row of hold_rate.csv, to two significant figures."""
    value = rate.get(f"{prefix}break_even_rate_per_s")
    if not value:
        saved = float(rate[f"{prefix}dynamic_energy_saved_per_transform_pj"])
        idle = float(rate[f"{prefix}idle_difference_uw"])
        if saved > 0:
            return "it lowers average power at every rate"
        return ("it does not lower average power at any rate" if idle >= 0 else
                "it lowers average power only at low rates (it costs dynamic energy per transform)")
    return (f"it lowers average power only above about {float(value):,.0f} transforms per second (one every "
            f"{rate[prefix + 'break_even_interval_us']} us, {rate[prefix + 'break_even_over_duty_rate']} times the "
            f"robot's rate, the core busy {rate[prefix + 'break_even_busy_pct']} % of the time)")


def hold_section() -> str:
    rows = optional_csv("hold.csv")
    if not rows:
        return ""
    hold = {(r["pair"], r["key"]): r for r in rows}
    pairs = list(dict.fromkeys(r["pair"] for r in rows))
    whole = [r for r in rows if not r.get("part_set")]
    split = [r for r in rows if r.get("part_set")]
    body = [[r["pair"], r["quantity"], r["unit"], r["kind"], r["hold_coef_0"], r["hold_coef_1"],
             r["hold1_minus_hold0"], r["change_pct"], f"`{r['source']}`"] for r in whole]
    split_body = [[r["pair"], r["quantity"], r["unit"], r["part_set"], r["hold_coef_0"], r["hold_coef_1"],
                   r["hold1_minus_hold0"], r["change_pct_of_core"]] for r in split]
    prediction = optional_csv("hold_prediction.csv")
    pred_body = [[r["revision"], r["quantity"], r["unit"], r["every_edge_measured"], r["predicted_with_hold"],
                  r["measured_with_hold"] or "not measured", r["measured_minus_predicted"]] for r in prediction]
    rates = {r["pair"]: r for r in optional_csv("hold_rate.csv")}
    rate_body = []
    for r in rates.values():
        for label, prefix, duty_key in (("whole core", "", "duty_difference_uw"),
                                        ("parts the hold changes", "hold_parts_", "hold_parts_duty_difference_uw")):
            be = r[f"{prefix}break_even_rate_per_s"]
            rate_body.append([r["pair"], label, f"{int(r['duty_rate_per_s']):,}", r[duty_key],
                              r[f"{prefix}dynamic_energy_saved_per_transform_pj"],
                              r[f"{prefix}idle_difference_uw"], f"{float(be):,.0f}" if be else "none",
                              r[f"{prefix}break_even_interval_us"] or "-",
                              r[f"{prefix}break_even_over_duty_rate"] or "-",
                              r[f"{prefix}break_even_busy_pct"] or "-"])
    notes = mechanism_notes([glslib.design(p).arch for p in pairs], hold, measured_rtl())
    findings = []
    v = lambda pair, key, col: float(hold[pair, key][col])  # noqa: E731
    if "fold14" in pairs:
        n = hold_numbers(hold, "fold14")
        saved = -n["total"]
        dp_saved = -v("fold14", "datapath_pj", "hold1_minus_hold0")
        rate = rates.get("fold14")
        findings.append(
            f"* **fold14, measured.** The hold cuts the coefficient-input toggles from "
            f"{v('fold14', 'coef_toggles', 'hold_coef_0'):.1f} to {v('fold14', 'coef_toggles', 'hold_coef_1'):.1f} "
            f"per transform ({signed(hold['fold14', 'coef_toggles']['change_pct'])} %), the datapath's energy from "
            f"{v('fold14', 'datapath_pj', 'hold_coef_0'):.2f} to {v('fold14', 'datapath_pj', 'hold_coef_1'):.2f} pJ "
            f"per transform ({dp_saved:.2f} pJ less, {signed(hold['fold14', 'datapath_pj']['change_pct'])} %; the "
            f"multipliers alone {-v('fold14', 'multipliers_pj', 'hold1_minus_hold0'):.2f} pJ less) and the core's "
            f"total from {v('fold14', 'total_pj', 'hold_coef_0'):.2f} to {v('fold14', 'total_pj', 'hold_coef_1'):.2f} pJ "
            f"({saved:.2f} pJ less, {signed(hold['fold14', 'total_pj']['change_pct'])} %), of which "
            f"{-n['total_hold']:.2f} pJ in the parts the hold changes. The register itself costs "
            f"{v('fold14', 'result_register_pj', 'hold_coef_0'):.2f} against "
            f"{v('fold14', 'result_register_pj', 'hold_coef_1'):.2f} pJ; the saving is downstream of it. Without "
            f"the hold the core's own outputs `u`, `v` also follow the intermediate states, because the "
            f"datapath's output register loads its sums on every edge "
            f"({v('fold14', 'output_toggles', 'hold_coef_0'):.1f} toggles per transform against "
            f"{v('fold14', 'output_toggles', 'hold_coef_1'):.1f}).")
        findings.append(
            f"* **fold14, cost.** The hold's multiplexers (the logic in front of the register; the library has no "
            f"enable flip-flop, so each held bit gets a recirculating multiplexer, `results/synth/hold.csv`) take "
            f"{n['area_hold']:+.2f} um^2 ({n['area_hold_pct']:+.2f} % of the core; the whole core "
            f"{n['area']:+.2f} um^2, {v('fold14', 'cells', 'hold1_minus_hold0'):+.0f} cells, the same "
            f"{v('fold14', 'ff', 'hold_coef_1'):.0f} flip-flops) and leak {n['leakage_hold']:+.1f} uW. At the robot "
            f"duty the parts the hold changes draw {n['duty_hold']:+.1f} uW ({n['duty_hold_pct']:+.2f} % of the "
            f"core; the whole core {n['duty']:+.1f} uW, {signed(hold['fold14', 'duty_uw']['change_pct'])} %): two "
            f"transforms per 100 us tick save about {2 * -n['dynamic_hold'] / 100:.2f} uW, less than the added "
            f"leakage. Extrapolated linearly in the rate (`hold_rate.csv`, an estimate between two workloads), "
            f"{rate_text(rate) if rate else 'no rate was computed'}. " + whole_core_note(n)
            + variation_note() + ".")
        this = {r["key"]: r for r in prediction if r["revision"] == "this"}
        earlier = {r["key"]: r for r in prediction if r["revision"] != "this"}
        if this:
            dp, tot = this["datapath_pj"], this["total_pj"]
            mult = this.get("multipliers_dynamic_pj")
            commit = earlier["datapath_pj"]["revision"].split("(")[-1].rstrip(")") if earlier else ""
            miss = float(tot["measured_minus_predicted"])
            noise = max(abs(n["total_rest"]), abs(n.get("total_largest", 0.0)))
            within = abs(miss) <= noise
            findings.append(
                "* **Prediction against measurement.** "
                + (f"The earlier report measured the folded engine without the hold on the RTL before the "
                   f"single-adder recoding (results at commit {commit}): "
                   f"{float(earlier['coef_toggles']['every_edge_measured']):.1f} coefficient-input toggles, "
                   f"{float(earlier['datapath_pj']['every_edge_measured']):.2f} pJ of datapath energy and "
                   f"{float(earlier['total_pj']['every_edge_measured']):.2f} pJ in total per transform, and "
                   f"predicted {float(earlier['datapath_pj']['predicted_with_hold']):.2f} and "
                   f"{float(earlier['total_pj']['predicted_with_hold']):.2f} pJ with the hold. That RTL was never "
                   "built with the hold, and that measurement took the pins of every cell as independent (section 4). "
                   if earlier else "")
                + f"The same rule applied to this revision's HOLD_COEF = 0 measurement "
                f"({float(dp['every_edge_measured']):.2f} pJ datapath, {float(tot['every_edge_measured']):.2f} pJ "
                f"total) predicts {float(dp['predicted_with_hold']):.2f} and {float(tot['predicted_with_hold']):.2f} pJ. "
                f"Measured with the hold: {float(dp['measured_with_hold']):.2f} and "
                f"{float(tot['measured_with_hold']):.2f} pJ, {float(dp['measured_minus_predicted']):+.2f} and "
                f"{miss:+.2f} pJ from the prediction: the hold saves "
                f"{float(tot['every_edge_measured']) - float(tot['measured_with_hold']):.2f} pJ where the rule "
                f"expected {float(tot['every_edge_measured']) - float(tot['predicted_with_hold']):.2f} pJ. "
                + (f"At the multipliers the rule holds: their dynamic energy per transform with the hold is "
                   f"{float(mult['measured_with_hold']):.2f} pJ against {float(mult['predicted_with_hold']):.2f} pJ in "
                   f"{dp['basis'].rsplit(': ', 1)[1]} ({float(mult['every_edge_measured']):.2f} pJ without the hold). "
                   + above_idle_text("fold14", dp["basis"].rsplit(": ", 1)[1]) if mult else "")
                + (f"The {abs(miss):.2f} pJ left is no larger than the differences between the two netlists in "
                   f"parts the hold does not change (the rest of the core {n['total_rest']:+.2f} pJ in all, "
                   f"{largest_text(n, 'total', 'pJ')}), so this comparison cannot resolve it: the prediction is "
                   "met within the variation between two synthesis runs. " if within else
                   f"The {abs(miss):.2f} pJ left exceeds the differences between the two netlists in parts the "
                   f"hold does not change (the rest of the core {n['total_rest']:+.2f} pJ in all, "
                   f"{largest_text(n, 'total', 'pJ')}); where it lies is shown by part above, and its cause was "
                   "not isolated. ")
                + "(`hold_prediction.csv`, `hold.csv`.)")
    if "rfold14" in pairs:
        n = hold_numbers(hold, "rfold14")
        rate = rates.get("rfold14")
        verdict = ("raises" if n["duty_hold"] > 0 else "lowers")
        findings.append(
            f"* **rfold14, measured.** The hold cuts the output toggles from "
            f"{v('rfold14', 'output_toggles', 'hold_coef_0'):.1f} to "
            f"{v('rfold14', 'output_toggles', 'hold_coef_1'):.1f} per transform. Judged on the parts it changes "
            f"(the output register and the logic in front of it, `hold.csv` rows with a part set), it changes the "
            f"energy per transform by {n['total_hold']:+.2f} pJ ({n['total_hold_pct']:+.2f} % of the core), the "
            f"cell area by {n['area_hold']:+.2f} um^2 ({n['area_hold_pct']:+.2f} %) and the leakage by "
            f"{n['leakage_hold']:+.2f} uW, so at the robot duty it {verdict} the average power by "
            f"{abs(n['duty_hold']):.2f} uW ({n['duty_hold_pct']:+.2f} %); {rate_text(rate) if rate else ''}. "
            + scale_text(n)
            + whole_core_note(n)
            + ("Is the hold worth its area here? Not for the robot: inside the core it saves "
               f"{abs(n['total_hold_pct']):.1f} % of the energy per transform for {n['area_hold_pct']:.1f} % more "
               "area and raises the average power at the robot's rate. "
               if n["duty_hold"] > 0 and n["total_hold"] < 0 else "")
            + "The pins carry the synthesis output load only; a real consumer of `u`, `v` (a register bank "
            "or a bus) would add its own switching, which the hold also removes, and that is not measured here.")
    return f"""
## 5. The hold of the register after the rotation, measured

The folded cores reuse one rotation stage for {glslib.design('fold14').rotation_cycles} cycles per
transform. HOLD_COEF decides whether the register after the rotation loads
only the finished result (1, the default) or the rotation state on every
edge (0). It changes no output value and no cycle (section 2: both settings'
event lists equal the RTL's; `tests/test_hold.py` checks the same in the
regression). Each pair below is the same RTL, synthesised with the same
script at the same clock, simulated on the same stimulus and analysed the same
way; only HOLD_COEF differs (`hold.csv`; areas from `netlist_check.csv`, which
equal `results/synth/synth_summary.csv`, campaigns `common` and `hold`).

{table(["Pair", "Quantity", "Unit", "Kind", "HOLD_COEF = 0", "HOLD_COEF = 1", "1 - 0", "Change (%)",
        "Source"], body)}
{notes}

**The parts the hold changes, and the rest.** Each setting is one synthesis
run, and two runs of the same RTL do not give the same netlist: the parts of
the core whose RTL and activity are the same in both settings differ too. The
whole-core differences above are therefore split by part (`energy_parts.csv`).
The hold changes the structure of one part, the logic in front of the register
(its multiplexers; the post-rotation logic there is the same RTL, synthesised
again): its area, leakage and idle dynamic power are the hold's standing
cost. It changes the activity of the register, that logic and, in fold14, the
datapath they feed: their data-dependent dynamic energy per transform (stream
minus duty power, times clock period x II, as in `block_energy.csv`) is its
effect per transform. Their idle dynamic power, mostly flip-flop clock pins,
does not depend on the hold, because every held register sees D = Q while the
core is idle in either setting, so a difference there is the cell choice of
the two synthesis runs. That, every other part and the clock net are "rest of
the core": their difference is the variation between the two runs. Change in
% of the whole core's value without the hold:

{table(["Pair", "Quantity", "Unit", "Parts", "HOLD_COEF = 0", "HOLD_COEF = 1", "1 - 0", "Of the core (%)"],
       split_body)}

{chr(10).join(findings)}

The prediction and its basis, for the earlier revision and for this one
(`hold_prediction.csv`; "not measured": that RTL was never built with the hold):

{table(["Revision", "Quantity", "Unit", "Every edge, measured", "With hold, predicted", "With hold, measured",
        "Measured - predicted"], pred_body)}

Average power against the transform rate (`hold_rate.csv`, ESTIMATE): the
robot-duty power of both settings, extrapolated linearly in the rate with the
dynamic energy per transform the hold saves in the stream, for the whole core
and for the parts the hold changes; "idle" is that line at zero rate. Rates
are given to two significant figures: they come from two workloads only (the
duty at {int(next(iter(rates.values()))['duty_rate_per_s']):,} transforms per second and the full-rate
stream), and the leakage part of the difference is one synthesis run per
setting. "Busy" is the break-even rate over the core's own full rate (one
transform per II cycles):

{table(["Pair", "Basis", "Duty rate (1/s)", "1 - 0 at the duty (uW)", "Dynamic energy saved per transform (pJ)",
        "1 - 0 idle (uW)", "Break-even rate (1/s)", "Break-even interval (us)", "Break-even / duty rate",
        "Busy at break-even (%)"], rate_body)}
"""


def own_trace(config: str, trace: str | None) -> bool:
    """Whether a duty workload's trace is ``config``'s own closed-loop RTL run
    (results/robot/trace_<config>_rtl.csv, robot/run_demo.py; a -hold0
    variant reads its base configuration's, power.robot_trace)."""
    return trace == f"results/robot/trace_{config.split('-')[0]}_rtl.csv"


def rotator_section() -> str:
    rows = optional_csv("rotator.csv")
    if not rows:
        return ""
    comparisons = list(dict.fromkeys(r["comparison"] for r in rows))
    by = {(r["comparison"], r["key"]): r for r in rows}
    keys = ["total_pj", "switching_pj", "internal_pj", "clock_net_pj", "leakage_pj",
            *[f"part_{p}_pj" for p in PART_LABELS], "group_rotation_loop_pj", "group_datapath_pj", "group_result_pj",
            "input_logic_dynamic_pj", "input_logic_leakage_pj", "duty_uw", "area_um2", "ff", "ii"]
    body = []
    for key in keys:
        cells = []
        for comp in comparisons:
            r = by.get((comp, key))
            if r is None:
                cells += ["", "", ""]
                continue
            cells += [r["multiplier_value"], r["rotator_value"], r["rotator_over_multiplier"]]
        if key.startswith("part_") and all(c in ("0.000", "", "") for c in cells[0::3] + cells[1::3]):
            continue
        sample = next(by[c, key] for c in comparisons if (c, key) in by)
        label = PART_LABELS[key[5:-3]] if key.startswith("part_") else GROUP_LABELS.get(key, sample["quantity"])
        body.append([label, sample["unit"], *cells])
    header_cells = []
    for comp in comparisons:
        rot, mult = comp.split(" vs ")
        header_cells += [mult, rot, f"{rot} / {mult}"]

    parts = [p for p in glslib.read_csv(R / "energy_parts.csv") if p["workload"] == "stream"]
    record = json.loads((R / "power_record.json").read_text())
    trace = {c: record["configs"][c]["robot_slice"]["trace"] for c in record["configs"]}
    power_rows = {(r["config"], r["workload"]): r for r in glslib.read_csv(R / "power.csv")}
    findings = []
    trace_notes = []
    for comp in comparisons:
        rot, mult = comp.split(" vs ")
        if trace.get(rot) != trace.get(mult):
            data = max(float(power_rows[c, "duty"]["est_data_dynamic_uw"]) for c in (rot, mult))
            trace_notes.append(
                f"{mult} reads `{trace.get(mult)}`, {rot} `{trace.get(rot)}`, "
                + ("each core's own closed-loop RTL trace, " if all(own_trace(c, trace.get(c)) for c in (rot, mult))
                   else "")
                + "so their duty inputs differ; the data switching they drive is at most "
                f"{data:.2f} uW in either core (`power.csv`, `est_data_dynamic_uw`), which bounds the effect")
    for comp in comparisons:
        rot, mult = comp.split(" vs ")
        t = by[comp, "total_pj"]
        mine = sorted((p for p in parts if p["config"] == rot and float(p["est_total_uw"]) > 0),
                      key=lambda p: -float(p["est_total_uw"]))
        top = ", ".join(f"{short_label(p['part'])} {float(p['est_energy_per_transform_pj']):.2f} pJ "
                        f"({p['est_share_pct']} %)" for p in mine[:4])
        mult_parts = {p["part"]: p for p in parts if p["config"] == mult}
        removed = sum(float(mult_parts[k]["est_energy_per_transform_pj"]) for k in
                      ("multipliers", "datapath_sums", "datapath_registers") if k in mult_parts)
        diffs = sorted(((short_label(k[5:-3]), float(by[comp, k]["rotator_minus_multiplier"]))
                        for k in (f"part_{p}_pj" for p in PART_LABELS) if (comp, k) in by),
                       key=lambda d: -abs(d[1]))
        changes = ", ".join(f"{label} {d:+.2f}" for label, d in diffs[:6])
        loop = by.get((comp, "group_rotation_loop_pj"))
        inp_dyn, inp_leak = by.get((comp, "input_logic_dynamic_pj")), by.get((comp, "input_logic_leakage_pj"))
        loop_text = ""
        if loop and inp_dyn and inp_leak:
            loop_text = (f" Grouped: the rotation loop (rotation logic and rotation registers) takes "
                         f"{float(loop['rotator_value']):.2f} pJ of {t['rotator_value']} in {rot} "
                         f"({100 * float(loop['rotator_value']) / float(t['rotator_value']):.0f} %) against "
                         f"{float(loop['multiplier_value']):.2f} pJ in {mult}; the input logic of {rot} (its "
                         f"gain-compensation constant multipliers, quarter turn and z0) "
                         f"{float(inp_dyn['rotator_value']):.2f} pJ dynamic plus "
                         f"{float(inp_leak['rotator_value']):.2f} pJ leakage per transform, the leakage accruing on "
                         f"each of the II = {by[comp, 'ii']['rotator_value']} cycles.")
        findings.append(
            f"* **{rot} against {mult}.** {t['rotator_value']} against {t['multiplier_value']} pJ per "
            f"transform ({t['rotator_over_multiplier']} times; {float(t['rotator_minus_multiplier']):+.2f} pJ) "
            f"at the same clock, II ({by[comp, 'ii']['rotator_value']}) and stimulus. The parts the rotator "
            f"does not have (multipliers, datapath sums and datapath registers) take {removed:.2f} pJ per "
            f"transform in {mult}. The largest differences, rotator minus multiplier design, in pJ per "
            f"transform: {changes}. Where {rot}'s energy goes, largest first: {top} "
            f"(`energy_parts.csv`).{loop_text} Area {by[comp, 'area_um2']['rotator_value']} against "
            f"{by[comp, 'area_um2']['multiplier_value']} um^2, flip-flops {by[comp, 'ff']['rotator_value']} "
            f"against {by[comp, 'ff']['multiplier_value']}; robot-duty power {by[comp, 'duty_uw']['rotator_value']} "
            f"against {by[comp, 'duty_uw']['multiplier_value']} uW.")
    return f"""
## 6. Rotator against multiplier designs

The rotator cores (ARCH 3, 4, docs/DESIGN.md 9.2) rotate the input vector
itself with a rotation-mode CORDIC on a 25-bit word, after scaling both inputs
by the constant X0[14] (shift-and-add constant multipliers between the pins
and the first register); they have no coefficient datapath and no general
multiplier. Each is compared with the core of the same schedule and N_ITER = 14
(`rotator.csv`): same clock ({period_text()}), same stream stimulus, same
analysis; the results are not bit-identical (different arithmetic, each
checked against its own integer oracle in section 2).{(" At the robot duty: " + "; ".join(trace_notes) + ".") if trace_notes else ""}
Energy per transform in pJ, power in uW, area in um^2:

{table(["Quantity", "Unit", *header_cells], body)}

{chr(10).join(findings)}
"""


def period_text() -> str:
    return f"{glslib.common_period_ps() / 1000:.3f} ns"


def variation_text() -> str:
    """The synthesis variation that applies to the area and clock columns."""
    record = json.loads((R / "compare_record.json").read_text())
    v = record.get("synth_variation_threshold_pct", {})
    if not v:
        return ""
    return (f"Synthesis variation (`results/synth/variation.csv`: identical RTL moves by up to "
            f"{v.get('area_um2', '?')} % in area and {v.get('period_ns', '?')} % in achieved period between "
            "synthesis runs) applies to the area and clock columns.")


def energy_area_time_section() -> str:
    rows = optional_csv("energy_area_time.csv")
    if not rows:
        return ""
    body = [[r["config"], r["ii"], r["latency"], number(r["area_um2"], 0), r["ff_count"], r["time_per_transform_ns"],
             r["est_energy_per_transform_pj"], r["est_dynamic_energy_per_transform_pj"],
             r["est_leakage_energy_per_transform_pj"], number(r["est_duty_power_uw"]),
             r["synth_achieved_period_ns"] or "n/a", r["synth_time_per_transform_ns"] or "n/a"] for r in rows]
    designs = [r for r in rows if not glslib.design(r["config"]).is_variant]
    lowest_e = min(designs, key=lambda r: float(r["est_energy_per_transform_pj"]))
    smallest = min(designs, key=lambda r: float(r["area_um2"]))
    fastest = min(designs, key=lambda r: float(r["time_per_transform_ns"]))
    lowest_duty = min(designs, key=lambda r: float(r["est_duty_power_uw"]))
    front = [r["config"] for r in designs
             if not any(float(o["est_energy_per_transform_pj"]) <= float(r["est_energy_per_transform_pj"])
                        and float(o["area_um2"]) <= float(r["area_um2"]) and o is not r
                        and (float(o["est_energy_per_transform_pj"]) < float(r["est_energy_per_transform_pj"])
                             or float(o["area_um2"]) < float(r["area_um2"])) for o in designs)]
    return f"""
## 7. Energy against area and time per transform

One row per netlist (`energy_area_time.csv`): cell area and energy per
transform of the same netlist at the common clock, time per transform at
that clock (period x II, the condition the energy was measured at), and,
for placing the numbers next to the synthesis trade-offs, the achieved clock
and time per transform of `results/synth` (`performance.csv`; the `-hold0`
variants from `achieved_clock_ablation.csv`). Energy at the achieved clocks
was not measured: to first order, dynamic energy per transform does not depend
on the clock, while leakage energy per transform scales with the time per transform. {synth_scope()}

{table(["Config", "II", "Latency", "Area (um^2)", "Flip-flops", "Time / transform at the common clock (ns)",
        "Energy / transform (pJ)", "of which dynamic", "of which leakage", "Robot-duty power (uW)",
        "Achieved clock, synthesis (ns)", "Time / transform at the achieved clock (ns)"], body)}

![Energy per transform against area and against time per transform](energy_area_time.png)

Among the five designs (the `-hold0` rows are ablations): lowest energy per
transform {lowest_e['config']} ({lowest_e['est_energy_per_transform_pj']} pJ), smallest
area {smallest['config']} ({number(smallest['area_um2'], 0)} um^2), shortest time per transform
{names([r['config'] for r in designs if r['time_per_transform_ns'] == fastest['time_per_transform_ns']])}
({fastest['time_per_transform_ns']} ns at the common clock), lowest robot-duty power
{lowest_duty['config']} ({number(lowest_duty['est_duty_power_uw'])} uW). Not improved on in both
energy per transform and area by another design: {names(front)}. {variation_text()}
No repeat of the power analysis was made, so its own run-to-run variation is
not known.
"""


def limitations(stream: str) -> str:
    return f"""
## Limitations

* Pre-layout only: wire-load capacitance without wire resistance, no clock
  tree (the clock is ideal in synthesis, simulation and power), no
  place-and-route parasitics. The totals include the clock net's own
  switching power, whose wire part is the wire-load model extrapolated far
  beyond its table; a clock tree would add its buffers' power, which grows
  with the flip-flop count, and clock skew to the timing.
* One corner, ss0p95v125c. The simulations use the max field of the SDF for
  setup and hold checks alike, so they say little about hold margins.
* The period search finds where this stimulus first fails. A stimulus that
  excites the worst static path more often could fail at a slightly longer
  period; the simulated delays also differ from the static ones for the
  cells listed in section 3.
* The SAIF windows are short ({stream} transforms in the stream, a few robot
  ticks). The stream uses random unit-disk vectors, which toggle more bits
  than slowly varying motor currents; the duty workload uses the robot's own
  inputs. Energy is measured at the common clock only, on one netlist per
  configuration: two synthesis runs of the same RTL give different netlists,
  and section 5 shows how much their power differs in parts with the same RTL
  and activity; the spread over more runs is not known.
* The power comes from Design Compiler's `report_power` (the synthesis
  tool's power analysis), not from PrimeTime PX or PrimePower. The SAIF holds
  state- and path-dependent toggle counts from the library forward SAIF, but
  not separate rise and fall counts per path (`lib2saif`'s default); the
  clock pins are charged at the upper end of their Liberty rise-capacitance
  range (section 4). Each part's power charges a net's switching to the cell
  that drives it, so a part that drives a heavily loaded net carries that
  net's power.
* The output pins carry the synthesis output load only; the switching of
  whatever consumes `u`, `v` outside the core is not in any number here.
"""


def files() -> str:
    return """
## Files

| File | Contents |
|---|---|
| `netlist_check.csv`, `netlists_record.json` | rerun against the committed synthesis result; DC command and version |
| `functional.csv`, `x_census.csv`, `functional_record.json` | functional gate-level runs, X census, compile commands and seeds |
| `timing_runs.csv`, `timing_summary.csv`, `timing_annotation.csv`, `timing_record.json` | every timing-annotated run, the period search against static timing, SDF annotation counts |
| `probe_check.csv` | each common-period timing run with the in_ready probe off (as every timing run) and repeated with it on |
| `sdf_delay_check.csv`, `sdf_path_check.csv` | simulated cell delays against the SDF, per cell type; the worst static paths arc by arc, as the simulator times them |
| `power.csv`, `power_blocks.csv`, `power_record.json` | power and energy estimates (workloads stream, duty and, for comparison, stream_toggles), per block, workload windows, robot slice, clock nets |
| `block_energy.csv`, `datapath_inputs.csv`, `port_toggles.csv` | energy per transform of each block split into leakage, idle and data-dependent parts; datapath input and core port toggles per transform |
| `energy_parts.csv` | power and energy per transform of every part (multipliers, rotation logic, registers, clock net, ...), workloads stream, duty and stream_toggles |
| `hold.csv`, `hold_prediction.csv`, `hold_rate.csv` | the hold of the register after the rotation, both settings; the earlier prediction against the measurement; the transform rate above which the hold lowers average power |
| `rotator.csv` | rotator against multiplier designs |
| `energy_area_time.csv`, `compare_record.json` | energy, area and time per transform of each netlist; files read and their SHA-256 |
| `energy_power.png`, `energy_area_time.png` | the figures above |
| `raw/<config>/` | scrubbed DC power reports and simulator logs (functional runs; timing runs at the common and the first failing period) |
"""


def main() -> None:
    period_ns = glslib.common_period_ps() / 1000
    configs = list(dict.fromkeys(r["config"] for r in glslib.read_csv(R / "netlist_check.csv")))
    stream = json.loads((R / "power_record.json").read_text())["stream_transforms"]
    scope = rtl_scope(measured_rtl(), current_rtl())
    text = "".join([header(configs, period_ns, scope), summary_section(), commands(), netlist_section(),
                    functional_section(),
                    timing_section(period_ns), power_section(period_ns), hold_section(), rotator_section(),
                    energy_area_time_section(), limitations(f"{stream:,}"), files()])
    out = R / "README.md"
    out.write_text(text)
    glslib.assert_clean([out])
    print(f"wrote {glslib.relative(out)}")


if __name__ == "__main__":
    main()
