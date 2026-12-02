#!/usr/bin/env python3
"""Write results/synth/README.md from the CSV files next to it.

Every number in the README is read from a CSV file of results/synth/ (named
with each table) or from the flow record; the prose is fixed here, and the
statements that depend on the results (which path limits a clock, where an
optimum lies, which checks pass) are computed from the same files.  Run
after parse_reports.py, check_synth.py, analyse_synth.py and plot_synth.py.
It fails if results/synth/ holds a file the README does not describe.

    python syn/write_readme.py
"""

from __future__ import annotations

import csv
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
RESULTS_DIR = REPO_ROOT / "results" / "synth"
STAGE = ("post-synthesis, pre-layout static timing on the NLDM slow corner ss0p95v125c, ideal clock "
         "network, wire-load model ForQA in top mode, best_case_tree interconnect (net capacitance only, "
         "no wire RC delay)")
KEY = ("lut256", "fold14", "pipe14", "rfold14", "rpipe14")
DATAPATH_BITS = 171   # docs/DESIGN.md 3.2, the register inventory check_synth.py counts
sys.path.insert(0, str(Path(__file__).resolve().parent))
from parse_reports import TIE_NS  # noqa: E402  (the tie rule of the first-fail attribution)
import variation as tie_rule  # noqa: E402  (the one definition of the tie thresholds)
TIE_PS = round(TIE_NS * 1000)
# What each warning code found in the runs means for this design (reviewed by
# hand against the messages' text in messages.csv; a new code prints as "not
# reviewed" until it is added here).
WARNINGS = {
    "DDB-74": "the top design inherits DesignWare license information from a sub-design; bookkeeping",
    "LINT-1": "check_design: a generic cell of the elaborated design drives no net (logic whose result the "
              "RTL does not use); compile removes it",
    "LINT-2": "check_design: unloaded nets, e.g. the outputs of the idle `u_dp` of the rotator cores (DESIGN.md 9.2)",
    "LINT-28": "check_design: unused input bits, the `theta` bits below the LUT's phase grid (truncation by design)",
    "LINT-32": "check_design: pins tied to constants (the ROM address bit that is always 0, the idle `u_dp`'s inputs)",
    "LINT-33": "check_design: one net on several pins of a cell (a constant on several inputs)",
    "LINT-52": "check_design: constant outputs, e.g. `in_ready` = 1 of the LUT and pipelined engines",
    "TIM-134": "a high-fanout net: the ideal clock net `clk` with more than 1,000 loads; timing uses the "
               "ideal clock, so the net delay is not modelled",
    "VER-61": "unreachable `case` items in the generated ATAN/X0 functions (indices above N_ITER)",
    "VO-4": "the written netlist contains `assign` statements (constant or feed-through outputs), which "
            "Verilog simulators accept",
}
ARCH_NAME = {"lut": "quarter-wave LUT", "fold": "folded CORDIC", "pipe": "pipelined CORDIC",
             "rfold": "folded rotator", "rpipe": "pipelined rotator"}


def read_csv(name: str) -> list[dict]:
    path = RESULTS_DIR / name
    if not path.exists():
        return []
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


def table(header: list[str], rows: list[list]) -> str:
    out = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def xstart_text(r: dict) -> str:
    """What the netlist delivered from unknown flip-flops (xinit_check.csv)."""
    if r["outputs"] in ("", "0"):
        return ""
    total, unknown, zero = int(r["outputs"]), int(r["outputs_unknown"]), int(r["outputs_zero"])
    text = f"From unknown flip-flops {unknown:,} of the {total:,} outputs the testbench printed are unknown"
    if unknown == total:
        return text + "; the harness stops at the first one. "
    known = total - unknown
    return (text + f"; the other {known:,} are " + ("all u = v = 0" if zero == known else f"{zero:,} times u = v = 0")
            + f" (the accepted requests include {int(r['requests_zero_vector']):,} with x = y = 0, whose result is 0 "
            "whatever the rotation), and the harness stops at the first unknown one. ")


def shifter_verdict(fold_mid: str, rfold_mid: str, fold_step: str, rfold_step: str) -> str:
    """What the folded-minus-pipelined slopes say about the variable shifters."""
    try:
        mid, step = (float(fold_mid), float(rfold_mid)), (float(fold_step), float(rfold_step))
    except ValueError:
        return ""
    if min(mid) > 0 and max(step) < 0:
        return (f"Both differences point to the variable shifters costing the folded forms about {min(mid):.2f} to "
                f"{max(mid):.2f} ns per copy, but they are at the resolution of these measurements.")
    return "These differences do not show a consistent cost of the variable shifters."


def num(text: str, digits: int = 0) -> str:
    """A CSV number with thousands separators for prose."""
    return f"{float(text):,.{digits}f}"


def pct(a: float, b: float) -> str:
    return f"{100 * (a - b) / b:+.1f} %"


def make_commands(target: str, makefile: Path = REPO_ROOT / "Makefile") -> list[str]:
    """The run_synth.py command lines of a Makefile target's recipe, as written
    there without the env.sh prefix (quoted in the README, so they cannot drift)."""
    lines, inside = makefile.read_text().splitlines(), False
    out = []
    for line in lines:
        if re.match(rf"^{re.escape(target)}:", line):
            inside = True
            continue
        if inside and not line.startswith("\t"):
            break
        if inside and "run_synth.py" in line:
            out.append(line.strip().removeprefix("$(ENV)").strip())
    return out


def pools(pool_column: str) -> list[list[str]]:
    """campaigns.csv 'pool': the campaigns of each command line that ran the
    campaign, one list per invocation (separated by '; ')."""
    return [p.split() for p in pool_column.split(";") if p.strip()]


def common_smallest(area: list[dict], threshold) -> str:
    """The smallest configuration at the common clock (area_common.csv, every
    core at one constraint, the comparison results/accuracy makes) and which
    others lie within the area variation of it, by the same tie rule."""
    met = [r for r in area if r.get("met") == "yes"]
    if not met or threshold is None:
        return ""
    best = min(met, key=lambda r: float(r["area_total_cell_um2"]))
    others = sorted((r for r in met if r is not best), key=lambda r: float(r["area_total_cell_um2"]))
    near = [r["config"] for r in others if threshold.within(r["area_total_cell_um2"], best["area_total_cell_um2"])]
    nxt = others[0] if others else None
    text = (f" At the common {best['period_constraint_ns']} ns clock (`area_common.csv`, every core at one "
            f"constraint, as results/accuracy compares cost) the smallest is {best['config']} "
            f"({num(best['area_total_cell_um2'])} um^2)")
    if near:
        return text + f"; within the area variation also {joined(near)}."
    if nxt:
        gap = 100 * (float(nxt["area_total_cell_um2"]) / float(best["area_total_cell_um2"]) - 1)
        text += (f", smaller than every other configuration by more than the area variation (next: "
                 f"{nxt['config']}, +{gap:.1f} %)")
    return text + "."


def pareto_pair(r: dict, other: dict, pt: float, pa: float) -> str:
    """Why front member ``r`` is not separated from ``other``: ``other``'s time
    per transform and area against ``r``'s, each within its tie threshold
    (analyse_synth.mark_ties tests other <= r x (1 + threshold) in both)."""
    def side(mine: str, theirs: str, better: str, worse: str, tie: float, what: str) -> str:
        a, b = float(mine), float(theirs)
        if b < a:
            return better
        if b == a:
            return f"equal in {what}"
        return f"{100 * (b / a - 1):.1f} % {worse}, within the {tie:.1f} % {what} variation"
    time = side(r["time_per_transform_ns"], other["time_per_transform_ns"], "faster per transform",
                "slower per transform", pt, "period")
    area = side(r["area_um2"], other["area_um2"], "smaller", "larger", pa, "area")
    return f"{r['config']} is not separated from {other['config']} ({other['config']}: {time}; {area})"


def joined(items: list[str]) -> str:
    items = list(items)
    return ", ".join(items[:-1]) + " and " + items[-1] if len(items) > 1 else (items[0] if items else "")


def path_text(start: str, end: str) -> str:
    return f"`{start}` to `{end}`"


def block_of(point: str) -> str:
    """Block of a timing start or end point (instance names of docs/DESIGN.md section 4)."""
    if point.startswith("u_dp/p_"):
        return "a product register of the datapath (after the multipliers)"
    if re.match(r"u_dp/[uv]_reg", point):
        return "an output register of the datapath (after sum, rounding, saturation)"
    if "u_rot/rot" in point:
        return "a rotation register of the rotator"
    if "u_rot/" in point:
        return "the rotator's output register" if re.search(r"/[uv]_reg", point) else "a rotator register"
    if "u_trig/rot" in point:
        return "a rotation register of the engine"
    if "u_trig/out_" in point:
        return "the engine's coefficient register"
    if "u_trig/" in point:
        return "a register of the trig engine"
    if "/" not in point:
        return f"input pin `{point}`"
    return f"`{point}`"


# Short names of parse_reports.STAGES for the tables.
STAGE_SHORT = {"mult": "multiplier stage", "dp_sum": "datapath sum stage", "lut_rom": "LUT ROM read",
               "coef": "coefficient register", "rotation": "rotation chain", "engine_ctrl": "engine control",
               "rot_rotation": "rotator rotation registers", "rot_out": "rotator output",
               "rot_ctrl": "rotator control", "output": "output port"}


def limit_text(stages: str, classes: str) -> str:
    """'multiplier stage = LUT ROM read', 'rotator input path', ...: the stages
    that fail first (ties joined by '='); for the rotators, whose input and
    register paths end in the same rotation registers, the path class tells
    them apart."""
    if not stages:
        return ""
    names = []
    cs = classes.split("=")
    for s in stages.split("="):
        if s == "rot_rotation":
            names += (["rotator input path"] if "in2reg" in cs else []) + (["rotator chain"] if "reg2reg" in cs else [])
        else:
            names.append(STAGE_SHORT.get(s, s))
    return " = ".join(dict.fromkeys(names))


def stages_list(text: str, classes_slack: dict | None = None) -> str:
    """'mult:-0.019 lut_rom:-0.015' -> 'multiplier stage -0.019, LUT ROM read -0.015'."""
    parts = []
    for item in text.split():
        key, slack = item.rsplit(":", 1)
        parts.append(f"{STAGE_SHORT.get(key, key)} {slack}")
    return ", ".join(parts)


class Readme:
    def __init__(self):
        self.parts: list[str] = []
        self.files: set[str] = set()

    def w(self, text: str = "") -> None:
        self.parts.append(text)

    def cite(self, name: str) -> str:
        self.files.add(name)
        return f"`{name}`"

    def text(self) -> str:
        return "\n".join(self.parts).rstrip() + "\n"


def main() -> None:
    summary = read_csv("synth_summary.csv")
    campaigns = {r["campaign"]: r for r in read_csv("campaigns.csv")}
    area = read_csv("area_common.csv")
    area_by = {r["config"]: r for r in area}
    perf = read_csv("performance.csv")
    perf_by = {r["config"]: r for r in perf}
    paths = read_csv("critical_paths.csv")
    ablation = read_csv("inputs_ablation.csv")
    unroll = read_csv("unroll.csv")
    hold = read_csv("hold.csv")
    checks = read_csv("checks.csv")
    ffc = read_csv("ff_count_check.csv")
    scaling = read_csv("scaling_check.csv")
    reruns = [r for r in read_csv("rerun_check.csv") if r.get("config")]
    rot = read_csv("rotator_vs_datapath.csv")
    fvp = read_csv("fold_vs_pipe.csv")
    nets = read_csv("netlists.csv")
    variation = read_csv("variation.csv")
    fits = read_csv("unroll_fit.csv")
    xinit = read_csv("xinit_check.csv")
    sources = read_csv("analysis_sources.csv")
    flows = read_csv("flow_sources.csv")
    wlm = read_csv("wire_load_models.csv")
    achieved = {r["config"]: r for name in ("achieved_clock.csv", "achieved_clock_extension.csv",
                                            "achieved_clock_ablation.csv") for r in read_csv(name)}
    period = campaigns["common"]["common_period_ns"]
    common = [r for r in summary if r["campaign"] == "common" and r["period_constraint_ns"] == period]
    first = common[0]
    md = Readme()
    w, cite = md.w, md.cite

    # ------------------------------------------------------------------ intro
    w("# Synthesis and timing results")
    w()
    w("Resource cost and clock of `park_core` (SPEC.md section 3, \"Resource cost\"; docs/DESIGN.md "
      "section 9): all 43 configurations of `params/manifest.json` (the 17 rows of the brief and the 26 "
      "arch-extension rows) and four ablation variants (the folded cores without their coefficient hold, the "
      "rotator cores without constraints on their input paths), synthesised to the SAED 32 nm "
      "RVT standard-cell library with Synopsys Design Compiler, one script and one set of constraints. "
      "Every number below is generated from a CSV file in this directory, which is named with each "
      "table; areas are DC cell areas in um^2.")
    w()
    w("**What is measured and what is not.** Cell areas, cell and flip-flop counts, slacks, path delays "
      "and critical paths are measured: DC reports them for the synthesised netlist. Columns starting "
      "with `est_` are DC's vectorless power *estimates*, not measurements. Targets are the clock "
      "constraints given to DC (`period_constraint_ns`, also for runs that fail them). Cycle counts "
      "(latency, initiation interval II) are those the regression observed in RTL simulation "
      "(`results/tests/summary_vcs.csv`), which equal the design contract of docs/DESIGN.md table 9.3; "
      "products such as time per transform = II x period are arithmetic on these measured values. "
      f"**Every timing number belongs to one stage: {STAGE}.** No layout is involved here "
      "(results/pnr is the place-and-route track).")
    stale = [s["file"] for s in sources if s.get("describes_current_rtl") == "no"]
    if stale:
        w()
        w(f"**Revision warning.** {joined(stale)} describe other RTL than the current one "
          f"({cite('analysis_sources.csv')}); the numbers taken from them belong to that revision.")
    w()
    w("Questions answered below, each with a table and a figure: 1. area at one common clock; 2. the "
      "achieved clock and time per transform of every configuration; 3. what limits each clock; 4. "
      "whether unfolding the micro-rotations pays; 5. what the coefficient hold of the folded cores "
      "costs; 6. checks; 7. the gate-level netlists of the regression.")

    # ------------------------------------------------------------------ flow
    w()
    w("## Flow")
    w()
    w("`syn/dc_synth.tcl` synthesises one configuration at one clock period; `syn/run_synth.py` runs "
      "campaigns of them as parallel `dc_shell` processes, each in its own directory "
      "`build/syn/<campaign>/<config>_<period>ps/`; `syn/parse_reports.py` turns the reports into "
      "`synth_summary.csv` and the other per-run files, `syn/check_synth.py` runs the checks, "
      "`syn/analyse_synth.py` writes the tables of the questions, `syn/plot_synth.py` the figures and "
      "`syn/write_readme.py` this file. `make synth` runs all of it (hours), `make synth-report` "
      f"only the report steps. Tool, library, settings and the exact commands are in {cite('flow_record.txt')}.")
    w()
    w(table(["Setting", "Value, identical for every run"], [
        ["Tool", f"Design Compiler {first['dc_version']}, `compile_ultra -no_autoungroup`"],
        ["Target and link library", f"`$SAED32_ROOT/lib/stdcell_rvt/db_nldm/{first['library']}.db` only "
                                    "(slow-slow, 0.95 V, 125 C), analysed into a fresh run-local alib before "
                                    "compile (`alib_analyze_libs`)"],
        ["Synthetic library", "`dw_foundation.sldb` (DesignWare Foundation, built from the same standard cells)"],
        ["Memories", "none: no SRAM/ROM macro library is linked; the sine ROM becomes standard-cell logic"],
        ["Hierarchy", "kept (`-no_autoungroup`): `u_dp`, `u_trig` (with `u_rom_a`, `u_rom_b`) or `u_rot` "
                      "stay separate instances; boundary optimisation on"],
        ["Not used", "register retiming (no `-retime`), clock-gating insertion, scan"],
        ["Clock", "one clock `clk`; setup uncertainty 0.05 ns; clock transition 0.05 ns; ideal network"],
        ["Inputs", "input delay 0.20 x period, driving cell `NBUFFX2_RVT` (every input except `clk`)"],
        ["Outputs", "output delay 0.20 x period, load 4 x `DFFX1_RVT/D`"],
        ["Wire load", f"`{first['wire_load_model']}`, `auto_wire_load_selection false`"],
        ["Interconnect", f"`{first['interconnect_tree']}`: a net adds wire-load capacitance to its driver's "
                         "load but no resistance"],
        ["Leakage optimisation", "DC default, left on (goal `max_leakage_power` 0, PWR-850)"],
        ["Gate equivalent", first["unit_nand2"]],
        ["Ablation variables", "`HOLD_COEF = 0` (`-hold0` runs) and `CONSTRAIN_INPUTS = 0` (`-inputs0` runs: "
                               "every path from a data input declared false); off in every other run"],
    ]))
    w()
    current = {f["campaign"]: f["equals_current_file"] for f in flows}
    w(f"Every campaign ran a copy of `syn/dc_synth.tcl` taken when it started; {cite('flow_sources.csv')} "
      "holds its SHA-256 per campaign, "
      + ("equal to the committed file for every campaign." if all(v == "yes" for v in current.values())
         else f"which differs from the committed file for {joined([k for k, v in current.items() if v != 'yes'])}.")
      + f" {cite('rtl_sources.csv')} holds the SHA-256 of every RTL file each campaign synthesised.")
    auto = {}
    for m in wlm:
        if m["auto_selected_for_area_um2"]:
            lo, hi = (float(x) for x in m["auto_selected_for_area_um2"].split("-"))
            auto[m["model"]] = (lo, hi)

    def auto_model(a: float) -> str:
        return next((k for k, (lo, hi) in auto.items() if lo <= a < hi), "?")
    lut, pipe = area_by.get("lut256"), area_by.get("pipe14")
    if lut and pipe:
        w()
        w(f"**Wire-load model.** The library's default model is `ForQA`; with DC's automatic area-based "
          f"selection ({cite('wire_load_models.csv')}) lut256 ({num(lut['area_total_cell_um2'])} um^2 at the "
          f"common clock) would be timed with model `{auto_model(float(lut['area_total_cell_um2']))}` and "
          f"pipe14 ({num(pipe['area_total_cell_um2'])} um^2) with `{auto_model(float(pipe['area_total_cell_um2']))}`, "
          "so differently sized designs would get different wire models. Every run therefore uses `ForQA` "
          "for every net; it is also the only model whose wire capacitance is of the order of a pin load "
          "(column `net_cap_fanout4_ff`).")
    w()
    w("**Constraints.** The input and output delays model a core embedded between registers of a larger "
      "controller, with 20 % of the cycle spent outside the core on each side; tying them to the period "
      "keeps that share equal across a ladder. The input delay matters for the rotator cores, which scale "
      "their inputs before the first register (section 3).")
    w()
    w("**Reports added for the architecture questions** (queries that do not modify the design; the "
      "compiled netlist is the one the script compiled before they were added): the worst path of "
      "each path class (`timing_{reg2reg,in2reg,reg2out,in2out}.rpt`), every register bit after "
      "elaboration (`registers_elab.rpt`) and in the mapped netlist with its cell and whether its output "
      "feeds back to its input (`registers.rpt`), and the combinational area of logic cones the "
      "hierarchy does not separate (`cones.rpt`: the cells inside `u_dp` in the fan-in of the datapath's "
      "product registers, i.e. the four multipliers, and the same fan-in without that restriction; the "
      "logic between the x/y pins and the first registers, i.e. the rotators' gain-compensation constant "
      "multipliers; and others). Every report that existed before is unchanged; "
      "`report_constraint -all_violators` (`constraints.rpt`) lists every endpoint that fails its setup "
      "check, which section 3 sorts into pipeline stages.")

    # ------------------------------------------------------------------ campaigns
    w()
    w("## Campaigns")
    w()
    rows = []
    for name in ("sweep", "extension", "inputs", "hold", "common", "xinit", "netlists"):
        c = campaigns.get(name)
        if c:
            rows.append([name, c["runs_finished"], c["runs_launched"], c["jobs_limit"], c["peak_concurrency"],
                         c["license_retries"], c["failed_runs"], f"{float(c['wall_s']):,.0f} s",
                         f"{float(c['run_wall_s']):,.0f} s", c["pool"]])
    w(table(["Campaign", "Finished runs", "Launched", "Job limit", "Peak", "License retries", "Failed",
             "Wall time (first start to last end)", "Sum of run wall times", "Shared pool"], rows))
    w()
    invocations = list(dict.fromkeys(" ".join(p) for c in campaigns.values() for p in pools(c["pool"])))
    w(f"({cite('campaigns.csv')}.) Campaigns named on one command line share one pool of `dc_shell` "
      "processes, so their wall times overlap; the sum of run wall times is the work each campaign took. "
      "`make synth` runs " + " then ".join(f"`{c}`" for c in make_commands("synth"))
      + "; `make netlists` runs " + " and ".join(f"`{c}`" for c in make_commands("netlists"))
      + " (Makefile). Column *Shared pool* lists the campaigns of each command line that ran a campaign, "
      "separated by `;` when more than one did"
      + (f" (here: {'; '.join(invocations)})" if invocations else "") + ".")
    w()
    w("- **sweep**: the 17 configurations of the brief over the ladder 5.0, 4.0, 3.0, 2.5, 2.2, 2.0, 1.9, "
      "1.8, 1.7, 1.6, 1.5, 1.4, 1.2, 1.0 ns; then each configuration's ladder is refined (on a 10 ps grid) "
      "until its smallest passing period and the largest failing period below it are within 5 % of each "
      f"other ({cite('achieved_clock.csv')}).")
    w("- **extension**: the 26 arch-extension rows; each walks the same ladder downwards from 5.0 ns and "
      "stops two failing points below its smallest passing period (a row that fails at 5.0 ns is tried at "
      f"1.5 times its largest period until one passes), then refines like the sweep ({cite('achieved_clock_extension.csv')}).")
    w("- **inputs** and **hold**: the ablation variants rfold14-inputs0, rpipe14-inputs0, fold14-hold0 and "
      "rfold14-hold0, walked like the extension; the hold variants also at the common clock, with "
      f"netlists ({cite('achieved_clock_ablation.csv')}).")
    attempts = campaigns["common"]["period_attempts"]
    w(f"- **common**: every UNROLL = 1 row (27) at one period, with netlists. Rule: {campaigns['common']['period_rule']}. "
      f"Attempts: {attempts.replace(';', '; ')}. **The common clock is {float(period):.3f} ns.**")
    w("- **xinit**: fold14u4's netlist at its achieved period, for the gate-level check of section 7, "
      "handed to the regression with a start from registers at 0.")
    w("- **netlists**: the gate-level netlists of the regression (section 7).")
    w()
    w("\"Achieved period\" is the smallest ladder period with non-negative worst slack; the true limit lies "
      "between it and the first failing period below (`first_fail_below_ns`, `bracket_pct`).")

    # ------------------------------------------------------------------ Q1
    w()
    w(f"## 1. Area at the common clock ({float(period):.3f} ns)")
    w()
    rows = []
    for r in area:
        rows.append([("**" + r["config"] + "**") if r["config"] in KEY else r["config"],
                     r["area_total_cell_um2"], r["area_comb_excl_bufinv_um2"], r["area_bufinv_um2"],
                     r["area_seq_um2"], r["ff_count"], r["total_cells"],
                     f"{r['area_multipliers_um2']} ({r['multiplier_share_pct']} %)" if r["family"] != "rotator" else "0",
                     r["area_table_um2"], r["area_engine_um2"], r["area_datapath_um2"], r["area_rotator_um2"],
                     r["area_in_xy_um2"] if r["family"] == "rotator" else "", r["worst_slack_ns"]])
    w(table(["Config", "Area", "Comb. excl. buf/inv", "Buf/inv", "Seq.", "FF", "Cells",
             "Four multipliers (share)", "Sine ROMs", "Engine excl. ROM", "Datapath u_dp", "Rotator u_rot",
             "Rotator input scaling", "Slack (ns)"], rows))
    w()
    unmet = [r["config"] for r in area if r["met"] != "yes"]
    remainder = max(abs(float(r["area_remainder_um2"] or 0)) for r in area)
    bufs = [float(r["area_operand_buffers_outside_dp_um2"]) for r in area
            if r.get("area_operand_buffers_outside_dp_um2") and r["family"] != "rotator"]
    w(f"({cite('area_common.csv')}; "
      + ("every run met the common clock" if not unmet else f"not met by {joined(unmet)}")
      + ". Areas in um^2. \"Four multipliers\" "
      "is the combinational area of the cells inside `u_dp` in the fan-in cone of the datapath's four "
      "product registers; the same cone without the restriction to `u_dp` also holds "
      + (f"{min(bufs):.2f} to {max(bufs):.2f} um^2 of buffers on the coefficient register's outputs inside "
         "the engine (column `area_operand_buffers_outside_dp_um2`)" if bufs else
         "the buffers on the coefficient register's outputs inside the engine")
      + ". \"Rotator input scaling\" is the combinational area between the x/y pins and the first "
      "registers, i.e. the two gain-compensation constant multipliers, their rounding, the quarter turn "
      "and the load multiplexers of the rotator. Blocks: sine ROMs = table, engine = `u_trig` without the "
      f"ROMs, datapath = `u_dp`, rotator = `u_rot`; the remainder at top level is at most {remainder:.2f} um^2.)")
    w()
    dp_rows = [r for r in area if r["family"] != "rotator"]
    shares = [float(r["multiplier_share_pct"]) for r in dp_rows]
    mults = [float(r["area_multipliers_um2"]) for r in dp_rows]
    dps = [float(r["area_datapath_um2"]) / float(r["area_total_cell_um2"]) * 100 for r in dp_rows]
    findings = [f"**The four 16 x 18 multipliers** take {min(mults):,.0f} to {max(mults):,.0f} um^2 in the 17 "
                f"configurations with the datapath, {min(shares):.1f} % to {max(shares):.1f} % of the core; "
                + joined([f"{c} {area_by[c]['multiplier_share_pct']} %" for c in ("lut256", "fold14", "pipe14")
                          if c in area_by])
                + f". The whole datapath `u_dp` is {min(dps):.1f} % to {max(dps):.1f} % of these cores."]
    for r in rot:
        if r["n_iter"] == "14":
            findings.append(
                f"**{r['rotator_core']} against {r['datapath_core']}** ({r['schedule']}): "
                f"{num(r['area_rotator_core_um2'], 2)} against {num(r['area_datapath_core_um2'], 2)} um^2, "
                f"{r['area_change_pct']} %. The rotator removes the datapath ({num(r['removed_datapath_um2'], 2)} um^2, "
                f"of it {num(r['removed_multipliers_um2'], 2)} um^2 multipliers) and the coefficient engine "
                f"({num(r['removed_engine_um2'], 2)} um^2), and adds the rotator ({num(r['added_rotator_um2'], 2)} um^2), "
                f"of which {num(r['added_input_scaling_um2'], 2)} um^2 lie between the x/y pins and the first "
                f"register (gain compensation, quarter turn, load). Flip-flops {r['ff_datapath_core']} -> "
                f"{r['ff_rotator_core']}.")
    w("\n".join(f"- {f}" for f in findings))
    w()
    if rot:
        w(table(["Schedule", "N", "Datapath core", "Rotator core", "Area change", "Removed: datapath "
                 "(multipliers)", "Removed: engine", "Added: rotator (input scaling)", "FF", "Cells"],
                [[r["schedule"], r["n_iter"], f"{r['datapath_core']} {r['area_datapath_core_um2']}",
                  f"{r['rotator_core']} {r['area_rotator_core_um2']}",
                  f"{r['area_change_um2']} ({r['area_change_pct']} %)",
                  f"{r['removed_datapath_um2']} ({r['removed_multipliers_um2']})", r["removed_engine_um2"],
                  f"{r['added_rotator_um2']} ({r['added_input_scaling_um2']})",
                  f"{r['ff_datapath_core']} -> {r['ff_rotator_core']}",
                  f"{r['cells_datapath_core']} -> {r['cells_rotator_core']}"] for r in rot]))
        w()
        w(f"({cite('rotator_vs_datapath.csv')}, common clock.) The rotator's word is one bit wider (x, y of 25 "
          "bits against 24, docs/DESIGN.md 9.2), but a pipelined rotator stage carries only x, y, z and valid "
          "(75 bits), where a pipelined CORDIC stage also carries the 35-bit tag of the transaction (quadrant, "
          "mode, x, y) beside x, y, z and valid (108 bits; register inventory in section 6).")
    if fvp:
        w()
        w(table(["Family", "N", "Folded", "Pipelined", "Pipelined / folded area", "FF", "II",
                 "II x common period (ns)", "Area x (II x period) (um^2 ns)"],
                [[r["family"], r["n_iter"], f"{r['folded']} {r['area_folded_um2']}",
                  f"{r['pipelined']} {r['area_pipelined_um2']}", r["area_ratio_pipelined_to_folded"],
                  f"{r['ff_folded']} / {r['ff_pipelined']}", f"{r['ii_folded']} / {r['ii_pipelined']}",
                  f"{r['time_per_transform_folded_ns']} / {r['time_per_transform_pipelined_ns']}",
                  f"{r['area_time_folded_um2_ns']} / {r['area_time_pipelined_um2_ns']}"] for r in fvp]))
        w()
        w(f"({cite('fold_vs_pipe.csv')}; folded / pipelined, at the common clock.)")
    w()
    w("![Area at the common clock](area_common.png)")
    md.files.add("area_common.png")

    # ------------------------------------------------------------------ Q2
    w()
    w("## 2. Every configuration at its own achieved clock")
    w()
    rows = []
    for r in perf:
        rows.append([("**" + r["config"] + "**") if r["config"] in KEY else r["config"], r["unroll"],
                     r["latency_cycles"], r["ii_cycles"], r["achieved_period_ns"], r["achieved_freq_mhz"],
                     r["first_fail_below_ns"], r["area_um2"], r["ff_count"], r["time_per_transform_ns"],
                     r["latency_ns"], r["throughput_mtps"], r["area_time_um2_ns"],
                     limit_text(r["limiting_stage_at_first_fail"], r["limiting_class_at_first_fail"]),
                     "yes" if r["pareto"] else ""])
    w(table(["Config", "U", "Latency (cycles)", "II (cycles)", "Achieved period (ns)", "MHz",
             "First fail below (ns)", "Area (um^2)", "FF", "Time per transform II x P (ns)", "Latency (ns)",
             "Throughput (M transforms/s)", "Area x time (um^2 ns)", "Fails first (section 3)", "Pareto"], rows))
    w()
    w(f"({cite('performance.csv')}; stage: {STAGE}. Latency and II as observed by the regression; "
      "time per transform is the interval between independent transforms at full rate, latency the time "
      "from input to output transfer of one transform; area x time = area x II x period.)")
    th = tie_rule.thresholds_of(variation)
    pt = th[tie_rule.PERIOD].pct if tie_rule.PERIOD in th else 0.0
    pa = th[tie_rule.AREA].pct if tie_rule.AREA in th else 0.0
    pat = th[tie_rule.AREA_TIME].pct if tie_rule.AREA_TIME in th else 0.0
    front = [r for r in perf if r["pareto"]]
    if front and variation:
        w()
        w(f"**Ties.** Synthesis alone moves identical RTL by up to {pt:.1f} % in achieved period and {pa:.1f} % "
          f"in area ({cite('variation.csv')}; Limitations says on which runs and what that can resolve); "
          "differences smaller than that are reported as ties here, not as findings, and area x time "
          f"differences below {pat:.1f} % ((1 + area) x (1 + period) - 1) likewise. \"Within the period "
          "variation\" compares the time per transform, II x period.")
        w()
        best_t = min(float(r["time_per_transform_ns"]) for r in perf)
        exact = [r["config"] for r in perf if float(r["time_per_transform_ns"]) == best_t]
        near = [r["config"] for r in perf if r["within_variation_of_fastest"] and r["config"] not in exact]
        smallest = min(perf, key=lambda r: float(r["area_um2"]))
        small = [r["config"] for r in perf if r["within_variation_of_smallest"] and r is not smallest]
        best_at = min(perf, key=lambda r: float(r["area_time_um2_ns"]))
        at = [r["config"] for r in perf if r["within_variation_of_smallest_area_time"] and r is not best_at]
        w(f"- **Fastest per transform**: {best_t:.3f} ns ({1000 / best_t:.1f} M transforms/s), reached by "
          f"{joined(exact)}" + (f"; within the period variation also {joined(near)}, so these "
                                f"{len(exact) + len(near)} configurations are not separated by speed" if near else "")
          + ".")
        w(f"- **Smallest** at each configuration's own achieved clock: {smallest['config']} "
          f"({num(smallest['area_um2'])} um^2)"
          + (f"; within the area variation also {joined(small)}" if small else "") + "."
          + common_smallest(area, th.get(tie_rule.AREA)))
        w(f"- **Smallest area x time**: {best_at['config']} ({num(best_at['area_time_um2_ns'])} um^2 ns)"
          + (f"; within the variation also {joined(at)}" if at else "") + ".")
        unresolved = [r for r in front if r["pareto_not_separated_from"]]
        by_name = {r["config"]: r for r in perf}
        w(f"- **Pareto front** (no other configuration is both smaller and faster per transform, compared "
          "exactly): " + joined([f"{r['config']} ({r['time_per_transform_ns']} ns, {num(r['area_um2'])} um^2)"
                                 for r in sorted(front, key=lambda r: float(r["time_per_transform_ns"]))])
          + ". " + ("Within the variation, " + "; ".join(
              pareto_pair(r, by_name[o], pt, pa) for r in unresolved for o in r["pareto_not_separated_from"].split())
              + ": within the variation each of these could be as fast and as small as the front member, so "
              "that member's place on the front is not resolved"
              + (f"; no other configuration comes within the variation of "
                 f"{joined([r['config'] for r in front if not r['pareto_not_separated_from']])} in both time and area"
                 if len(unresolved) < len(front) else "") + "." if unresolved else
              "Every member is separated from the others by more than the variation.")
          + " The front weighs area against time only; the accuracy of each configuration (which of them "
          "meet the 0.01 p.u. target) is in results/accuracy.")
    w()
    w("![Area against time per transform](pareto.png)")
    w()
    w("![Area against clock constraint](area_vs_period.png)")
    w()
    w("![Area against clock constraint, every UNROLL = 1 configuration](area_vs_period_all.png)")
    md.files.update({"pareto.png", "area_vs_period.png", "area_vs_period_all.png"})
    grow = [float(achieved[c]["area_growth_pct"]) for c in area_by if achieved.get(c, {}).get("area_growth_pct")
            and achieved[c]["relaxed_period_ns"] == "5.000"]
    if grow:
        w()
        w(f"Tightening the constraint from 5.0 ns to the achieved period costs {min(grow):.1f} % to "
          f"{max(grow):.1f} % more area in the {len(grow)} UNROLL = 1 configurations (`area_growth_pct` of "
          "the achieved-clock files): DC buys speed with area.")

    # ------------------------------------------------------------------ Q3
    w()
    w("## 3. What limits each clock")
    w()
    ach_paths = {r["config"]: r for r in paths if r["clock"] == "achieved"}
    w("**Method.** At its achieved period DC has driven many paths of a design to exactly zero slack, so the "
      "worst path reported there is one of them, picked at the report's 1 ps resolution, and does not show "
      "what limits the clock. What does is what gives way one ladder step lower: at the first failing period "
      "below the achieved one (`first_fail_below_ns`), every endpoint that fails its setup check "
      "(`constraints.rpt`) is sorted into the pipeline stage its register belongs to, and the register-to-register "
      "and input-to-register worst slacks are read apart. The stage (and path class) with the worst failing slack "
      f"fails first; stages within {TIE_PS} ps of it are a tie (half the 10 ps grid of the refined ladder, a "
      "difference no ladder step resolves) and are named together, joined by `=`. Stages, by register: "
      "multiplier stage = the datapath's product registers `u_dp/p_*` (D1, after the four multipliers); datapath "
      "sum stage = `u_dp` u, v, out_valid and the D1 mode/valid copies; LUT ROM read = the LUT engine's first-stage "
      "registers `*_l1`, fed from the theta pins through the ROMs; coefficient register = the engine's `out_*`; "
      "rotation chain = the CORDIC engines' rotation registers; for the rotators the input path (in2reg: x, y, "
      "theta pins, after the 0.2 x period input delay, through gain compensation, rounding and quarter turn into "
      "the first rotation register) and the rotator chain (reg2reg into a rotation register) are told apart by "
      "their path class.")
    w()
    rows = []
    for name in [r["config"] for r in perf]:
        r = ach_paths.get(name)
        if r:
            rows.append([name, r["period_constraint_ns"], r["first_fail_below_ns"],
                         limit_text(r["limiting_stage_at_first_fail"], r["limiting_class_at_first_fail"]),
                         stages_list(r["failing_stages_at_first_fail"]), r["reg2reg_slack_at_first_fail_ns"],
                         r["in2reg_slack_at_first_fail_ns"], f"`{r['crit_start']}` -> `{r['crit_end']}`"])
    w(table(["Config", "Achieved period (ns)", "First fail (ns)", "Fails first", "Failing stages at first fail "
             "(worst slack, ns)", "reg2reg slack at first fail", "in2reg slack at first fail",
             "Worst path reported at the achieved period (one of its zero-slack paths)"], rows))
    w()
    w(f"({cite('critical_paths.csv')}, which also holds every UNROLL = 1 row at the common clock and the class "
      f"slacks and arrivals at the achieved period; stage: {STAGE}. Path classes: register to register "
      "(reg2reg), input pin to register (in2reg, its arrival includes the 0.2 x period input delay), register "
      "to output pin (reg2out); "
      + ("input to output has no path in any run" if not any(r["in2out_worst_slack_ns"] for r in summary)
         else "input to output (in2out) in `synth_summary.csv`")
      + ". In every run of every campaign the worst slack equals the smallest of the class slacks (check "
      "`path-class split`, section 6), so the split covers every constrained path. A slack printed -0.000 "
      "is a violation below 0.5 ps.)")
    w()
    dp_names = [c for c in perf_by if perf_by[c]["family"] in ("lut", "cordic") and perf_by[c]["unroll"] in ("", "1")]
    rot_names = [c for c in perf_by if perf_by[c]["family"] == "rotator" and perf_by[c]["unroll"] == "1"]
    unrolled = [c for c in perf_by if perf_by[c]["unroll"] not in ("", "1")]

    def stages_of(c):
        return ach_paths[c]["limiting_stage_at_first_fail"].split("=")

    def classes_of(c):
        return ach_paths[c]["limiting_class_at_first_fail"].split("=")
    mult = [c for c in dp_names if c in ach_paths and "mult" in stages_of(c)]
    alone = [c for c in mult if stages_of(c) == ["mult"]]
    tied = [c for c in mult if c not in alone]
    other = [c for c in dp_names if c not in mult]
    w(f"- **Cores with the datapath** (UNROLL = 1): a path into the multiplier stage fails first in "
      f"{len(mult)} of the {len(dp_names)}" + (f" (not in {joined(other)})" if other else "")
      + (f"; alone in {len(alone)}, and tied within {TIE_PS} ps in " + joined(
          [f"{c} (with the {limit_text('=' .join(s for s in stages_of(c) if s != 'mult'), ach_paths[c]['limiting_class_at_first_fail'])})"
           for c in tied]) if tied else "")
      + ". So the multiplier stage of the shared datapath sets the clock of these cores; where it ties, the "
      "other stage is as long within the resolution.")
    if rot_names:
        inp = [c for c in rot_names if c in ach_paths and "in2reg" in classes_of(c)]
        both = [c for c in inp if "reg2reg" in classes_of(c)]
        rr_fail = [c for c in inp if c not in both and ach_paths[c]["reg2reg_slack_at_first_fail_ns"].startswith("-")]
        w(f"- **Rotator cores** (UNROLL = 1): the input path fails first in {len(inp)} of the {len(rot_names)}"
          + (f", tied within {TIE_PS} ps with the rotator chain in {joined(both)}" if both else "")
          + (f"; in {joined(rr_fail)} register-to-register paths fail too, by more than {TIE_PS} ps less"
             if rr_fail else "")
          + ". The rotators' clock is set by the gain compensation in front of their first register, not by "
          "their micro-rotations.")
    if unrolled:
        chain = [c for c in unrolled if c in ach_paths and any(s in ("rotation", "rot_rotation") for s in stages_of(c))
                 and "reg2reg" in classes_of(c)]
        tie = [c for c in chain if len(stages_of(c)) > 1]
        w(f"- **UNROLL > 1**: the rotation chain (reg2reg into a rotation register) fails first in {len(chain)} of "
          f"the {len(unrolled)}" + (f"; tied within {TIE_PS} ps with another stage in " + joined(
              [f"{c} ({limit_text(ach_paths[c]['limiting_stage_at_first_fail'], ach_paths[c]['limiting_class_at_first_fail'])})"
               for c in tie]) if tie else "") + ".")
    w()
    lines = []
    for name in KEY:
        r = ach_paths.get(name)
        if not r:
            continue
        lines.append(f"**{name}** (achieved {r['period_constraint_ns']} ns, first fail {r['first_fail_below_ns']} ns): "
                     f"fails first: {limit_text(r['limiting_stage_at_first_fail'], r['limiting_class_at_first_fail'])}; "
                     f"failing stages {stages_list(r['failing_stages_at_first_fail'])}; reg2reg slack "
                     f"{r['reg2reg_slack_at_first_fail_ns']} ns, in2reg slack {r['in2reg_slack_at_first_fail_ns']} ns.")
    w("\n".join(f"- {x}" for x in lines))
    for r in ablation:
        w()
        w(f"**{r['config']} without the input paths.** Declaring every path from a data input false "
          f"(`CONSTRAIN_INPUTS = 0`, ablation), {r['config']} closes at {r['achieved_period_inputs_false_ns']} ns "
          f"instead of {r['achieved_period_inputs_constrained_ns']} ns ({r['period_reduction_pct']} % shorter; "
          f"brackets {r['bracket_inputs_false_pct']} % and {r['bracket_constrained_pct']} %), and then its "
          f"register-to-register paths fail first: that is how fast its own stages run when the input cycle is not "
          f"the limit ({cite('inputs_ablation.csv')}). The two runs differ in period and in constraint set (the "
          "input logic is untimed in the ablation), so their areas are not compared.")
    w()
    w("![What fails first one ladder step below the achieved period](critical_paths.png)")
    md.files.add("critical_paths.png")

    # ------------------------------------------------------------------ Q4
    w()
    w("## 4. Does unfolding pay? (UNROLL at N = 14)")
    w()

    def mark(r):
        out = []
        if r["fastest_transform"]:
            out.append("fastest")
        elif r["within_variation_of_fastest"]:
            out.append("ties fastest")
        if r["smallest_area_time"]:
            out.append("smallest A x T")
        elif r["within_variation_of_smallest_area_time"]:
            out.append("ties smallest A x T")
        return ", ".join(out)
    rows = [[r["config"], r["unroll"], r["rotation_cycles"], r["latency_cycles"], r["ii_cycles"],
             r["achieved_period_ns"], r["bracket_pct"], r["area_um2"], r["ff_count"], r["time_per_transform_ns"],
             r["latency_ns"], r["area_time_um2_ns"],
             limit_text(r["limiting_stage_at_first_fail"], r["limiting_class_at_first_fail"]),
             (f"{r['period_per_added_microrotation_ns']} +/- {r['resolution_per_microrotation_ns']}"
              if r["period_per_added_microrotation_ns"] else ("limit changes" if r["step_note"] else "")),
             mark(r)] for r in unroll]
    w(table(["Config", "U", "C", "Latency", "II", "Achieved period (ns)", "Bracket %", "Area", "FF",
             "II x P (ns)", "Latency x P (ns)", "Area x time", "Fails first", "Period per added micro-rotation (ns)",
             "Best per kind"], rows))
    w()
    w(f"({cite('unroll.csv')}; each row at its own achieved clock; stage: {STAGE}. \"Period per added "
      "micro-rotation\" is the change of the achieved period from the previous row divided by the change in "
      "UNROLL, given only where the rotation chain limits both rows (section 3), with the resolution the two "
      "brackets allow; \"limit changes\" marks the step U = 1 -> 2, where the limiting path changes. \"Ties\" "
      f"means within the synthesis variation of the best row of its kind ({pt:.1f} % in time, {pat:.1f} % in "
      "area x time).)")
    w()
    fast = [r for r in unroll if int(r["unroll"]) > 1 and float(r["achieved_period_ns"]) <= float(period)]
    fast_text = joined([f"{r['config']} ({r['achieved_period_ns']} ns)" for r in fast])
    w(f"Of the {sum(int(r['unroll']) > 1 for r in unroll)} rows with UNROLL > 1, "
      + (f"{fast_text} close at or below the common clock of {float(period):.3f} ns; the others miss it."
         if fast else f"none closes at the common clock of {float(period):.3f} ns."))
    w()
    for kind in ("fold", "pipe", "rfold", "rpipe"):
        rs = [r for r in unroll if r["kind"] == kind]
        if not rs:
            continue
        base = rs[0]

        def best(col):
            return min(rs, key=lambda r: float(r[col]))
        bt, bl, ba = best("time_per_transform_ns"), best("latency_ns"), best("area_time_um2_ns")
        t1, l1 = float(base["time_per_transform_ns"]), float(base["latency_ns"])
        plateau = [r for r in rs if r["within_variation_of_fastest"]]
        at_ties = [r for r in rs if r["within_variation_of_smallest_area_time"]]
        pays = bt["unroll"] != "1" and not base["within_variation_of_fastest"]
        verdict = ("unfolding pays in throughput" if pays else
                   "unfolding does not pay in throughput" + (": II is 1 already, so a longer period only slows it"
                                                             if base["ii_cycles"] == "1" else ""))
        others = [r for r in plateau if r is not bt]
        if bt is base:
            speed = (f"the shortest of the kind"
                     + (f"; U = {joined([r['unroll'] for r in others])} ("
                        + ", ".join(r["time_per_transform_ns"] for r in others)
                        + f" ns) within {pt:.1f} % of it" if others else "")
                     + "; every larger U is slower")
        else:
            speed = (f"shortest {bt['time_per_transform_ns']} ns at U = {bt['unroll']} "
                     f"({pct(float(bt['time_per_transform_ns']), t1)} against U = 1, area {num(base['area_um2'])} -> "
                     f"{num(bt['area_um2'])} um^2)"
                     + (f", but U = {joined([r['unroll'] for r in plateau])} ("
                        + ", ".join(r["time_per_transform_ns"] for r in plateau)
                        + f" ns) lie within {pt:.1f} % of each other: a plateau, not a single optimum"
                        if len(plateau) > 1 else ""))
        at_others = [r for r in at_ties if r is not ba]
        at_text = ((f"smallest area x time at U = {ba['unroll']} ({num(ba['area_time_um2_ns'])} um^2 ns"
                    + (f" against {num(base['area_time_um2_ns'])} at U = 1)" if ba is not base else ")"))
                   + (", tied within the variation with U = " + joined([r["unroll"] for r in at_others])
                      if at_others else ""))
        w(f"- **{kind}14** ({verdict}): time per transform {base['time_per_transform_ns']} ns at U = 1, {speed}; "
          f"latency {base['latency_ns']} ns at U = 1, shortest {bl['latency_ns']} ns at U = {bl['unroll']} "
          f"({pct(float(bl['latency_ns']), l1)}); {at_text}; flip-flops {base['ff_count']} at U = 1, "
          f"{rs[-1]['ff_count']} at U = {rs[-1]['unroll']}.")
    free = [r for r in unroll if r["unroll"] == "2" and r["kind"] in ("pipe", "rpipe")
            and tie_rule.PERIOD in th
            and th[tie_rule.PERIOD].within(
                r["achieved_period_ns"],
                next(x["achieved_period_ns"] for x in unroll if x["kind"] == r["kind"] and x["unroll"] == "1"))]
    if free:
        w()
        w("**A second micro-rotation per stage costs the pipelined cores no clock that synthesis resolves**: "
          + joined([f"{r['config']} closes at {r['achieved_period_ns']} ns against "
                    f"{next(x['achieved_period_ns'] for x in unroll if x['kind'] == r['kind'] and x['unroll'] == '1')} ns "
                    f"at U = 1" for r in free])
          + ", because at U = 1 their clock is set elsewhere (the multiplier stage of the datapath, or the "
          "input path of the rotator, section 3) and two chained micro-rotations still fit in that period. "
          "Halving the stage count then shortens the latency and removes flip-flops at nearly the same clock "
          "and area (rows above).")
    if fits:
        w()
        by_fit = {(r["kind"], r["fit"]): r for r in fits}
        names = list(dict.fromkeys(r["fit"] for r in fits))
        rows = []
        for kind in ("fold", "pipe", "rfold", "rpipe"):
            row = [kind]
            for name in names:
                r = by_fit.get((kind, name))
                row.append("" if not r else f"{r['slope_ns_per_microrotation']} +/- {r['resolution_ns_per_microrotation']}"
                           + (f" (R^2 {r['r2']})" if r["r2"] else ""))
            for name in names:
                r = by_fit.get((kind, name))
                row.append(r["slope_minus_pipelined_ns"] if r else "")
            rows.append(row)
        n_chain = sum(r["chain_limited"] == "yes" for r in unroll if r["unroll"] != "1")
        n_unrolled = sum(r["unroll"] != "1" for r in unroll)
        w("**Delay per micro-rotation.** Only rows whose clock the rotation chain limits measure it (section 3: "
          + (f"every UNROLL > 1 row" if n_chain == n_unrolled else f"{n_chain} of the {n_unrolled} UNROLL > 1 rows")
          + "). At U = 1 the multiplier stage (fold14, pipe14) or the input path (rfold14, "
          "rpipe14) sets the clock instead, so the step from U = 1 to 2 is a change of limiting path, not the "
          f"delay of a micro-rotation. Straight-line fits of the achieved period over U ({cite('unroll_fit.csv')}; "
          "slope in ns per micro-rotation, +/- the resolution the brackets of the end points allow; synthesis "
          f"variation of up to {pt:.1f} % per period comes on top):")
        w()
        w(table(["Kind"] + [f"Slope: {n}" for n in names] + [f"Folded minus pipelined: {n}" for n in names], rows))
        w()
        allfit = [by_fit[(k, names[0])] for k in ("fold", "pipe", "rfold", "rpipe") if (k, names[0]) in by_fit]
        slopes = [float(r["slope_ns_per_microrotation"]) for r in allfit]
        r2 = [float(r["r2"]) for r in allfit if r["r2"]]
        mid, step = (names[1], names[2]) if len(names) > 2 else (None, None)

        def d(kind, name):
            return by_fit[(kind, name)]["slope_minus_pipelined_ns"] if (kind, name) in by_fit else "?"

        def res(kind, name):
            return by_fit[(kind, name)]["resolution_ns_per_microrotation"] if (kind, name) in by_fit else "?"

        def steps(kind):
            return ", ".join(r["period_per_added_microrotation_ns"] for r in unroll
                             if r["kind"] == kind and r["period_per_added_microrotation_ns"])
        shifters = {r["config"]: r["variable_shifters"] or "0" for r in unroll}
        w(f"Each micro-rotation added to the chain lengthens the period by {min(slopes):.3f} to {max(slopes):.3f} ns "
          f"over the chain-limited rows (R^2 {min(r2):.4f} or more). "
          + (f"Over U = 2, 4, 7, where every copy of a folded engine carries a variable shifter whose shift amount "
             "comes from the cycle counter through a table (`DW_rightsh` parts: "
             + ", ".join(f"{k}14u{u} {shifters.get(f'{k}14u{u}')}" for k in ("fold", "rfold") for u in (2, 4, 7))
             + "), the folded "
             f"slope exceeds the pipelined one by {d('fold', mid)} ns (CORDIC) and {d('rfold', mid)} ns (rotator), "
             f"against a resolution of {res('fold', mid)} to {res('rfold', mid)} ns. At U = 14 there is one rotation "
             "cycle, every shift amount and arctangent is a constant and no variable shifter is left "
             f"(fold14u14 {shifters.get('fold14u14')}, rfold14u14 {shifters.get('rfold14u14')}); over the step "
             f"U = 7 -> 14 the folded forms add less per micro-rotation than the pipelined ones ({d('fold', step)} and "
             f"{d('rfold', step)} ns). " + shifter_verdict(d('fold', mid), d('rfold', mid), d('fold', step),
                                                           d('rfold', step)) + " The pipelined forms, "
             "whose shifts are fixed wiring at every U (0 variable shifters), also add less per micro-rotation as U "
             f"grows (steps {steps('pipe')} ns for pipe, {steps('rpipe')} ns for rpipe): part of the decline belongs "
             "to the chain itself, and these measurements do not isolate its cause."
             if mid and step else ""))
    w()
    w("![Unfolding](unroll.png)")
    md.files.add("unroll.png")

    # ------------------------------------------------------------------ Q5
    w()
    w("## 5. The coefficient hold of the folded cores (HOLD_COEF)")
    w()
    rows = [[r["config"], r["hold_coef"], r["clock"], r["period_constraint_ns"], r["met"], r["worst_slack_ns"],
             r["area_total_cell_um2"], r["area_change_vs_hold0_um2"], r["area_seq_um2"], r["total_cells"],
             r["ff_count"], f"{r['held_register_ffs_with_feedback']} of {r['held_register_ffs']}",
             r["held_register_cells"], r["achieved_period_ns"], r["both_met"]] for r in hold]
    w(table(["Config", "HOLD_COEF", "Clock", "Period (ns)", "Met", "Slack", "Area", "Area - HOLD_COEF 0 run",
             "Seq. area", "Cells", "FF", "Held-register FF with feedback", "Held-register cells",
             "Achieved period of the variant (ns)", "Both runs met"], rows))
    w()
    bits = {r["config"]: r["held_register_ffs"] for r in hold if r["hold_coef"] == "1"}
    w(f"({cite('hold.csv')}; the held register is the coefficient register with its aligned mode/x/y copies "
      f"(fold14, {bits.get('fold14', '?')} flip-flops) or the output register u, v (rfold14, "
      f"{bits.get('rfold14', '?')} flip-flops). \"Feedback\" means the flip-flop's "
      "own output reaches its data input through logic (`registers.rpt`): the hold is built as a "
      "multiplexer that recirculates Q in front of an ordinary flip-flop.)")
    w()
    for config in ("fold14", "rfold14"):
        rs = [r for r in hold if r["config"] == config]
        pairs = [(r, next(x for x in rs if x["hold_coef"] == "0" and x["period_constraint_ns"] == r["period_constraint_ns"]))
                 for r in rs if r["hold_coef"] == "1"
                 and any(x["hold_coef"] == "0" and x["period_constraint_ns"] == r["period_constraint_ns"] for x in rs)]
        if not pairs:
            continue
        met = [(a, b) for a, b in pairs if a["both_met"] == "yes"]
        unmet = [(a, b) for a, b in pairs if a["both_met"] != "yes"]
        cost = "; ".join(f"{float(a['area_change_vs_hold0_um2']):+,.2f} um^2 "
                         f"({100 * float(a['area_change_vs_hold0_um2']) / float(b['area_total_cell_um2']):+.1f} %) and "
                         f"{int(a['cells_change_vs_hold0']):+d} cells at {a['period_constraint_ns']} ns"
                         for a, b in met)
        if met and tie_rule.AREA in th:
            resolved = [a for a, b in met
                        if not th[tie_rule.AREA].tie(a["area_total_cell_um2"], b["area_total_cell_um2"])]
            cost += (" (" + ("each within" if not resolved else "beyond" if len(resolved) == len(met)
                             else "partly beyond") + f" the {pa:.1f} % area variation"
                     + (", so the whole-core difference does not resolve the hold's area; results/gls "
                        "measures it on the parts the hold changes" if not resolved else "") + ")")
        skipped = "; ".join(
            f"at {a['period_constraint_ns']} ns the HOLD_COEF = {x['hold_coef']} run fails (slack {x['worst_slack_ns']} ns), "
            "so that pair is not a cost at met timing and is not quoted"
            for a, b in unmet for x in (a, b) if x["met"] != "yes")
        ff = {r["ff_count"] for r in rs}
        ach = {r["hold_coef"]: r["achieved_period_ns"] for r in rs}
        own = {h: next((r for r in rs if r["hold_coef"] == h and r["period_constraint_ns"] == ach.get(h)), None)
               for h in ("1", "0")}
        if ach.get("1") == ach.get("0"):
            timing = f"Achieved period {ach.get('1')} ns with and without the hold (equal)."
        else:
            worse = "0" if float(ach["0"]) > float(ach["1"]) else "1"
            better = "1" if worse == "0" else "0"
            miss = next((r for r in rs if r["hold_coef"] == worse and r["period_constraint_ns"] == ach[better]), None)
            diff = 100 * abs(float(ach["0"]) - float(ach["1"])) / min(float(ach["0"]), float(ach["1"]))
            tied = tie_rule.PERIOD in th and th[tie_rule.PERIOD].tie(ach["0"], ach["1"])
            timing = (f"Achieved period {ach['1']} ns with the hold, {ach['0']} ns without"
                      + (f"; the HOLD_COEF = {worse} run misses {ach[better]} ns by {abs(float(miss['worst_slack_ns'])):.3f} ns"
                         + (f", less than the {TIE_PS} ps tie of section 3" if abs(float(miss['worst_slack_ns'])) < TIE_NS else "")
                         if miss else "")
                      + (f". A {diff:.1f} % difference in achieved period between two different netlists is within the "
                         f"{pt:.1f} % synthesis variation ({cite('variation.csv')}), so no timing effect of the hold is "
                         "resolved." if tied else
                         f". The {diff:.1f} % difference in achieved period exceeds the {pt:.1f} % synthesis variation "
                         f"({cite('variation.csv')})."))
        own_text = ("At each variant's own achieved clock: " + "; ".join(
            f"{own[h]['area_total_cell_um2']} um^2 at {own[h]['period_constraint_ns']} ns "
            + ("with" if h == "1" else "without") + " the hold" for h in ("1", "0") if own[h]) + ".")
        w(f"- **{config}**: the hold costs " + (cost if cost else "nothing measurable at met timing")
          + (f" (both runs of each pair meet the period)" if met and not unmet else "")
          + (f"; {skipped}" if skipped else "")
          + f"; flip-flops {'unchanged, ' + joined(sorted(ff)) if len(ff) == 1 else joined(sorted(ff))}. "
          f"All {pairs[0][0]['held_register_ffs']} held flip-flops feed back to their own input with HOLD_COEF = 1 and "
          f"{pairs[0][1]['held_register_ffs_with_feedback']} with HOLD_COEF = 0. {timing} {own_text}")
    record = (RESULTS_DIR / "flow_record.txt").read_text()
    families = re.search(r"Sequential lib cells\s+(.*)", record)
    families = families.group(1).split() if families else []
    enable = [f for f in families if re.search(r"(^E|EN|DFFE)", f)]
    if families and not enable:
        w(f"- The library offers no clock-enable flip-flop (its {len(families)} sequential cell families are "
          "listed in `flow_record.txt`; the SDFF families are scan flip-flops, and this flow inserts no scan), so "
          "a register that holds is an ordinary flip-flop behind a multiplexer that feeds its output back.")
    w("- The power the hold saves is not measured here: results/gls simulates these netlists for that.")
    w()
    w("![HOLD_COEF](hold.png)")
    md.files.add("hold.png")

    # ------------------------------------------------------------------ Q6
    w()
    w("## 6. Checks")
    w()
    w(table(["Check", "Scope", "Pass", "Detail"], [[r["check"], r["scope"], r["pass"], r["detail"]] for r in checks]))
    w()
    w(f"({cite('checks.csv')}; `syn/check_synth.py` exits non-zero when one fails, which stops `make synth-report`.)")
    w()
    w("**Flip-flops from docs/DESIGN.md to the netlist** "
      f"({cite('ff_count_check.csv')}). The register inventory of docs/DESIGN.md, read literally: datapath "
      "171 bits (four 34-bit products, mode, valid; u, v, out_valid); LUT engine 140; folded CORDIC "
      "72 + counter + 2 + 35 + 70 (x, y, z; max(1, ceil(log2 C)) counter bits; busy, done; held quadrant, mode, x, y; "
      "coefficient stage); pipelined CORDIC (C + 1) x 108 + 70 (P0 .. PC each with x, y, z, valid and the "
      "35-bit tag; coefficient stage); folded rotator 74 + counter + 2 + 33 (x, y of 25 bits, z; the same counter; busy, done; "
      "u, v, out_valid); pipelined rotator C x 75 + 51 + 33 (R0 .. R(C-1) x, y, z, valid; RC x, y, valid; "
      "R(C+1) u, v, out_valid). Every core also instantiates the datapath (idle in the rotators). From there "
      "the chain is: minus what the RTL leaves out (pipelined CORDIC: P0's constant start vector and PC's "
      "unread z, 72 bits) = declared bits; minus the bits nothing reads (the residual phase in front of a "
      "last stage of one micro-rotation: 23 bits) = elaborated bits; then every elaborated bit is followed "
      "by name to the netlist or to the message that removed it.")
    w()
    rows = [[r["config"], r["design_md_count_ff"], r["rtl_omitted_bits"], r["predicted_unread_bits"],
             r["elaborated_ff_bits"], r["removed_constant"], r["removed_unloaded"], r["merged"],
             r["removed_without_message"], r["mapped_ff"], r["elaboration_explained"], r["compile_explained"]]
            for r in ffc]
    w(table(["Config", "DESIGN.md", "Not declared", "Unread", "Elaborated", "Constant (OPT-1206)",
             "Unloaded (OPT-1207)", "Merged (OPT-1215)", "Removed without message", "Mapped",
             "Elaboration explained", "Compile explained"], rows))
    silent = [r for r in ffc if r["removed_without_message"] not in ("", "0")]
    if silent:
        w()
        groups: dict[str, list[dict]] = {}
        for r in silent:
            for reason in r["removed_without_message_reason"].split("; "):
                groups.setdefault(reason, []).append(r)
        parts = []
        for reason, rs in groups.items():
            if reason.startswith("idle datapath"):
                parts.append(f"{reason}: all {DATAPATH_BITS} bits of `u_dp` in {len(rs)} rotator rows, some by OPT-1207 "
                             "messages and the rest without one")
            else:
                parts.append(f"{reason}: " + joined([f"{r['config']} (`{r['removed_without_message_bits'].split('; ')[0]}`)"
                                                    for r in rs]))
        pipes = [r for r in ffc if r["residual_lsb_bits_mapped"] != ""]
        kept = [r["config"] for r in pipes if r["residual_lsb_bits_mapped"] != "0"]
        w("**Bits removed without a message.** DC's `Constant Register Removal` and later phases also "
          "remove registers without printing OPT-1206/1207/1215. The chain identifies each such bit by name and "
          "accepts it only if the design predicts it: " + "; ".join(parts) + ". The residual-phase bit: "
          "z0 = {2'b00, theta[13:0], 8'b0} is even and every micro-rotation adds or subtracts ATAN[i], so bit 0 "
          "of the residual after k micro-rotations is the parity of ATAN[0] + ... + ATAN[k-1], the same for every "
          "input. " + (f"No pipelined row keeps one of these bits as a flip-flop ({len(pipes)} rows, column "
                       "`residual_lsb_bits_mapped`): " if not kept else
                       f"{joined(kept)} keep some of these bits as flip-flops (`residual_lsb_bits_mapped`); ")
          + "DC reports them as constant (OPT-1206) or, once constant, unloaded (OPT-1207) in most rows, and in "
          "the rows named here it removes those of the later stages without a message. These are the bits behind "
          "the count-only chain that did not close for pipe8 and pipe10 before this check followed bits by name.")
    w()
    w(f"**Scaling** ({cite('scaling_check.csv')}, common clock):")
    w()
    w(table(["Family", "Metric", "Points", "Values (um^2)", "Slope (um^2 per iteration)", "R^2", "Spread %",
             "Criterion", "Pass"],
            [[r["family"], r["metric"], r["points"], r["values_um2"], r["slope_um2_per_iteration"], r["r2"],
              r["spread_pct"], r["criterion"], r["pass"]] for r in scaling]))
    w()
    w("![Area against N_ITER](scaling.png)")
    md.files.add("scaling.png")
    w()
    same = sum(r["same"] == "yes" for r in reruns)
    hashes = sum(r["netlist_without_date_line"] == "equal" for r in reruns)
    kinds = sorted({" against ".join(sorted((r["run_a"].split("/")[0], r["run_b"].split("/")[0]))) for r in reruns})
    w(f"**Reruns** ({cite('rerun_check.csv')}): {len(reruns)} pairs of runs of one configuration at one period "
      f"in two campaigns ({', '.join(kinds)}); "
      f"{same} of them give the same area, cells, flip-flops, slack, critical path and power estimate, and "
      f"{hashes} pairs that both wrote a netlist give the same netlist apart from DC's date line.")
    w()
    msgs = read_csv("messages.csv")
    warn: dict[tuple, set] = {}
    for m in msgs:
        if m["severity"] in ("Warning", "Error"):
            warn.setdefault((m["severity"], m["code"], m["source"]), set()).add(m["config"])
    configs = {m["config"] for m in msgs}
    w(f"**Messages** ({cite('messages.csv')}: elaboration, compile and check_design messages of the reference "
      f"run of each of the {len(configs)} configurations and variants: UNROLL = 1 rows and variants at the common "
      "clock, UNROLL > 1 rows at their achieved period). "
      + ("No message has severity Error. " if not any(k[0] == "Error" for k in warn) else "")
      + "Warnings, with what each means here:")
    w()
    w(table(["Severity", "Code", "Source", "Configurations", "Meaning"],
            [[s, c, src, len(v), WARNINGS.get(c, "not reviewed")] for (s, c, src), v in sorted(warn.items())]))
    w()
    w(f"{cite('cell_types.csv')} lists every library cell used in those runs.")

    # ------------------------------------------------------------------ Q7
    w()
    w("## 7. Gate-level netlists for the regression")
    w()
    w("`make netlists` (" + " and ".join(f"`{c}`" for c in make_commands("netlists")) + ") synthesises "
      "the netlists `tests/test_gls.py` simulates, in parallel: the netlists campaign the rows of the table "
      "below, the xinit campaign fold14u4 (the paragraph after it). Each is copied to "
      "`build/syn/gls/<config>/` "
      "(`park_core.v`, `.sdf`, `.sdc`, and `rtl_sources.json` with the campaign, period and RTL hashes). "
      "Periods: the common clock for UNROLL = 1 rows, the achieved period for the others, taken from the "
      "campaigns under `build/syn` when they synthesised the current RTL, else from this directory. Where "
      "Design Compiler is installed `make test` fails without the default netlists and its message names "
      "`make netlists`, so a fresh clone runs `make netlists test`.")
    if nets:
        w()
        w(table(["Config", "Period (ns)", "Period from", "Met", "Slack", "Area", "FF"],
                [[r["config"], r["period_constraint_ns"], r["period_source"], r["met"], r["worst_slack_ns"],
                  r["area_total_cell_um2"], r["ff_count"]] for r in nets]))
        w()
        net = campaigns.get("netlists")
        w(f"({cite('netlists.csv')}; the campaign took {float(net['wall_s']):,.0f} s of wall time with up to "
          f"{net['peak_concurrency']} concurrent runs.) The netlists of fold14 and rfold14 with HOLD_COEF = 0 at the common clock are in "
          "the hold campaign (`build/syn/hold/<config>-hold0_<period>ps/park_core.v`, rows `fold14-hold0` and "
          "`rfold14-hold0` of `synth_summary.csv`, campaign `hold`); `python syn/run_synth.py netlists "
          "--configs fold14-hold0 rfold14-hold0` builds them by name, and `run_synth.config_row` resolves "
          "such a name for the gate-level track's own runner.")
    w()
    w("**fold14u4 starts the regression from registers at 0.** Its netlist meets timing at its achieved period, "
      "but from the testbench's unknown start its outputs stay unknown: DC maps part of the rotation register's "
      "load path onto `MUX21X1_RVT` cells whose select comes from that register's own data, which starts unknown "
      "(the data registers have no reset, docs/DESIGN.md 4.1), and the library's simulation primitive "
      "`s_mux21x1` has no table row for an unknown select with equal data inputs, so such a multiplexer whose two "
      "inputs are both 0 still drives X. The xinit campaign therefore hands it to `build/syn/gls/` marked "
      "`register_start` 0, and `tests/test_gls.py` simulates it with every register bit of the netlist and the "
      "cell models at 0 (`rtlsim.INITIAL_ZERO`); every other netlist of the regression starts unknown "
      "(docs/DESIGN.md 8).")
    if xinit:
        w()
        w(f"`syn/check_xinit.py` records both behaviours ({cite('xinit_check.csv')}): the xinit campaign's netlist "
          "runs the stimuli of `tests/test_gls.py` (protocol scenario, directed batch, two seeded random streams), "
          "scored against the integer oracle as that test scores them, once from unknown flip-flops as the "
          "regression starts them, and once from each defined start: compiled with `+vcs+initreg+random` and run "
          "with `+vcs+initreg+0`, `+1` or a seed, which set every register bit before the first edge.")
        w()
        w(table(["Config", "Period (ns)", "Start of the flip-flops", "Run option", "Outcome", "Transactions scored",
                 "Mismatches", "Latency / II (cycles)", "Outputs: unknown / all", "Detail"],
                [[r["config"], r["period_constraint_ns"], r["start"], f"`{r['run_option']}`" if r["run_option"] else "",
                  r["outcome"], r["transactions"], r["mismatches"],
                  f"{r['latency_cycles']} / {r['ii_cycles']}" if r["latency_cycles"] else "",
                  f"{r['outputs_unknown']} / {r['outputs']}" if r["outputs"] != "" else "",
                  r["detail"]] for r in xinit]))
        w()
        x = [r for r in xinit if r["start"] == "x"]
        defined = [r for r in xinit if r["start"] != "x"]
        ok = [r for r in defined if r["outcome"] == "oracle"]
        w(f"({xinit[0]['simulator']}; the netlist is the campaign's: "
          + ("yes" if all(r["netlist_is_the_campaigns"] == "yes" for r in xinit) else "NO")
          + "; RTL current: " + ("yes" if all(r["rtl_is_current"] == "yes" for r in xinit) else "NO") + ".) "
          + (xstart_text(x[0]) if x else "")
          + (f"From every one of the {len(defined)} defined starts the same netlist delivers the oracle's results "
             f"for all {defined[0]['transactions']} transactions, at the contract latency and II. So the netlist "
             "computes the right results whatever defined values its flip-flops start from, and the unknown outputs "
             "come from the simulation model, not from the netlist; only a defined start (a harness option, or a "
             "reset of the rotation registers in the RTL) removes them. The multiplexer mechanism above was traced "
             "by hand in a waveform; this script does not test it."
             if defined and len(ok) == len(defined) else
             f"Only {len(ok)} of {len(defined)} defined starts deliver the oracle's results."))
    else:
        w()
        w("The gate-level check of fold14u4 from defined register values (`syn/check_xinit.py`, VCS) has not run "
          "for this build, so this README states nothing about that netlist's results.")

    # ------------------------------------------------------------------ ROM
    w()
    w("## ROM lowering")
    w()
    roms = [r for r in common if r["arch"] == "lut"]
    if roms:
        w("No memory macro exists in this flow: the quarter-wave sine table is a `case`-statement function that "
          "DC maps to logic, in two purely combinational instances, `u_rom_a` (address `i`) and `u_rom_b` "
          "(address `2^M - i`), one per read address. At the common clock (`synth_summary.csv`):")
        w()
        w(table(["Config", "Entries x 17 bit", "Logical ROM bits", "Copies", "Bits incl. copies",
                 "u_rom_a area / cells", "u_rom_b area / cells", "ROM area", "Core area"],
                [[r["config"], r["rom_entries"], r["rom_logical_bits"], r["rom_copies"], r["rom_bits_incl_copies"],
                  f"{r['area_rom_a_um2']} / {r['cells_rom_a']}", f"{r['area_rom_b_um2']} / {r['cells_rom_b']}",
                  r["area_rom_um2"], r["area_total_cell_um2"]] for r in sorted(roms, key=lambda r: int(r["lut_bits"]))]))
        w()
        w("`u_rom_a` never sees address bit M set, so boundary optimisation leaves it only the 2^M reachable "
          "entries; `u_rom_b` receives `2^M - i`, which DC cannot bound, so it also decodes addresses above 2^M.")

    # ------------------------------------------------------------------ limits
    w()
    w("## Limitations")
    w()
    w("- **No layout, no clock tree.** Ideal clock with a 50 ps uncertainty; net capacitance from a "
      "statistical wire-load model and no wire resistance. results/pnr measures the effect of layout.")
    w("- **One corner.** Only ss0p95v125c; no hold, multi-corner or on-chip-variation analysis.")
    brackets = [float(r["bracket_pct"]) for r in achieved.values() if r.get("bracket_pct")]
    w("- **Achieved periods are ladder points.** The true limit lies within the bracket (`bracket_pct`, "
      + (f"{min(brackets):.1f} % to {max(brackets):.1f} % after refinement" if brackets else "at most 5 %")
      + "); differences smaller than the bracket are not resolved.")
    if variation:
        areas = [r for r in variation if r["quantity"] == tie_rule.AREA]
        wa = next((r for r in areas if r["sets_threshold"] == "yes"), None)
        wp = next((r for r in variation if r["quantity"] == tie_rule.PERIOD), None)
        common_row = next((r for r in areas if r["period_constraint_ns"] == period), None)
        parts = []
        if wa:
            parts.append(
                f"in area, u_dp (park_datapath, the same RTL in every core with the datapath) spreads by "
                f"{min(float(r['spread_pct']) for r in areas):.1f} to {pa:.1f} % over the runs that meet timing at "
                f"each of {len(areas)} clock constraints, widest at {wa['period_constraint_ns']} ns ({wa['members']} "
                f"runs, {wa['min_config']} {wa['min']} to {wa['max_config']} {wa['max']} um^2)"
                + (f", {float(common_row['spread_pct']):.1f} % at the common clock ({common_row['members']} runs)"
                   if common_row and common_row is not wa else ""))
        if wp:
            parts.append(
                f"in achieved period, the {wp['members']} UNROLL = 1 cores whose identical multiplier stage fails "
                f"first span {wp['min']} to {wp['max']} ns ({pt:.1f} %, two ladder steps)")
        w("- **Synthesis variation.** Design Compiler is deterministic (the same RTL at the same period gives "
          "the same netlist, check `reruns`), but identical RTL moves with its surroundings and constraint: "
          + "; ".join(parts) + f" ({cite('variation.csv')}; syn/variation.py holds the one definition every "
          f"report of this project uses). Differences below {pa:.1f} % in area, {pt:.1f} % in period or "
          f"{pat:.1f} % in area x time are therefore reported as ties, not as architectural effects. What "
          "this can resolve: area differences above the threshold at any constraint, and achieved periods "
          "more than two ladder steps apart near 1.8 ns. What it cannot: whether whole cores, which are "
          "different hardware and up to three times larger than u_dp, vary more or less than this one "
          "block; one-step period differences (each period is known only to its bracket); and the variation "
          "of paths other than the multiplier stage (the rotation chain and the input paths that limit the "
          "UNROLL > 1 rows and the rotators borrow the multiplier stage's). Sets of whole cores that differ "
          "in hardware (folded cores over N, whose angle table, counter and, for the rotators, gain constant "
          "change with N) are not used.")
    w(f"- **Ties in slack.** Stages or path classes whose failing slacks lie within {TIE_PS} ps of each other "
      "are named together (section 3).")
    w("- **Power is an estimate** (`est_*`: vectorless, default toggle rate). Measured power of the netlists "
      "is in results/gls.")
    w("- **Cones overlap**: a cell feeding two cones is counted in both; the cone areas are not a partition.")
    w("- **SAED32 is an educational library**; areas compare with each other, not with a production process.")

    # ------------------------------------------------------------------ files
    w()
    w("## Files")
    w()
    described = {
        "README.md": "this file (syn/write_readme.py)",
        "synth_summary.csv": "one row per run of every campaign; `period_constraint_ns` is the constraint, met or not",
        "achieved_clock.csv": "achieved period of the 17 rows of the brief (sweep), with bracket and critical path",
        "achieved_clock_extension.csv": "the same for the 26 arch-extension rows",
        "achieved_clock_ablation.csv": "the same for the -hold0 and -inputs0 variants",
        "campaigns.csv": "runs, pool, license retries, wall time per campaign; `common_period_ns`",
        "area_common.csv": "section 1", "rotator_vs_datapath.csv": "section 1", "fold_vs_pipe.csv": "section 1",
        "performance.csv": "section 2", "critical_paths.csv": "section 3", "inputs_ablation.csv": "section 3",
        "unroll.csv": "section 4", "unroll_fit.csv": "section 4", "hold.csv": "section 5",
        "variation.csv": "sections 2, 4, 5 and Limitations: synthesis variation, the threshold of a tie",
        "xinit_check.csv": "section 7: fold14u4's netlist from unknown and from defined register values",
        "checks.csv": "section 6",
        "ff_count_check.csv": "section 6", "scaling_check.csv": "section 6", "rerun_check.csv": "section 6",
        "netlists.csv": "section 7",
        "cell_types.csv": "cell count and area per library cell, reference run of every configuration",
        "messages.csv": "DC messages of the reference runs",
        "wire_load_models.csv": "the library's wire-load models and selection table",
        "rtl_sources.csv": "SHA-256 of every RTL file each campaign synthesised",
        "flow_sources.csv": "SHA-256 of the syn/dc_synth.tcl each campaign ran",
        "analysis_sources.csv": "SHA-256 of every file analyse_synth.py read, and whether it describes the current RTL",
        "flow_record.txt": "tool, library, settings, exact commands",
        "raw": "scrubbed DC reports and log of lut256, fold14, pipe14, rfold14, rpipe14, fold14-hold0 and "
               "rfold14-hold0 at the common clock",
    }
    for png in sorted(p.name for p in RESULTS_DIR.glob("*.png")):
        described.setdefault(png, "figure, shown above")
    w(table(["File", "Contents"], [[f"`{k}`", v] for k, v in described.items()]))
    w()
    w("Reports and logs are scrubbed of site paths, host and user names before they are written here "
      "(`<repo>`, `<rtl_snapshot>`, `$SAED32_ROOT`, `$SYN_HOME`).")
    present = {p.name for p in RESULTS_DIR.iterdir()}
    unknown = sorted(present - set(described))
    if unknown:
        sys.exit(f"results/synth holds files the README does not describe: {', '.join(unknown)}")
    missing = sorted(f for f in md.files if f not in present)
    if missing:
        sys.exit(f"the README cites files that do not exist: {', '.join(missing)}")
    (RESULTS_DIR / "README.md").write_text(md.text())
    print(f"wrote {RESULTS_DIR / 'README.md'}")


if __name__ == "__main__":
    main()
