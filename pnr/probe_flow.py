#!/usr/bin/env python3
"""Probes behind two decisions of the place-and-route flow, rerunnable.

1. Tool choice.  What runs with the installed SAED32 data:
     icc2_ndm   IC Compiler II library manager: build an NDM reference
                library from the EDK's LEF, .db and Milkyway technology file
     innovus    Cadence Innovus: read the EDK's cell LEF
   (IC Compiler itself is exercised by every flow run.)

2. Power plan.  The whole IC Compiler flow (pnr/icc_flow.tcl) on one
   synthesised netlist with other power plans or technology files, through
   routing; recorded per variant: dropped power vias (PGRT-030 warnings),
   floating power shapes and pins (verify_pg_nets), routing DRCs and open
   nets (verify_zrt_route), opens, shorts and minimum-area errors
   (verify_lvs), wall time.

3. Timing closure without the implementation margin.  The flow at a fixed
   period (--closure-period-ns, default 2.0 ns) with MARGIN_NS = 0, as is and
   with more post-route optimisation (two extra `route_opt -incremental`
   passes, or `route_opt -effort high`), each signed off in PrimeTime
   (pnr/pt_signoff.tcl: setup, hold on both corners, design rules; met when
   all are clean and the router reports no DRC).  These variants run on a copy of pnr/icc_flow.tcl
   whose route step is replaced; the copy is kept next to the run.

4. The other two implementation margins, each removed once: the flow with
   the hold margin 0 (on --hold-syn-dir, pipe14 by default, the core with
   the tightest fast-corner hold) and the flow with design-rule scale 1.0
   (IC Compiler fixes to the library limits), at --margin-period-ns
   (default 1.9 ns), signed off in PrimeTime like a flow run.

Results: results/pnr/probes.csv and results/pnr/probes_log.txt (scrubbed key
lines).  Runs go to build/pnr_probe/ (never mixed with the flow runs).

    python pnr/probe_flow.py [--syn-dir build/pnr/ladder/syn/lut256_<common period>ps]
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BUILD_DIR = REPO_ROOT / "build" / "pnr_probe"
RESULTS_DIR = REPO_ROOT / "results" / "pnr"
ICC_SCRIPT = REPO_ROOT / "pnr" / "icc_flow.tcl"
sys.path.insert(0, str(REPO_ROOT / "pnr"))
sys.path.insert(0, str(REPO_ROOT / "syn"))

import parse_pnr  # noqa: E402
import run_synth  # noqa: E402

RING = """must create_rectangular_rings -nets {{VDD VSS}} -around core \\
    -left_offset 1 -right_offset 1 -bottom_offset 1 -top_offset 1 \\
    -left_segment_layer {v} -right_segment_layer {v} -bottom_segment_layer {h} -top_segment_layer {h} \\
    -left_segment_width 1 -right_segment_width 1 -bottom_segment_width 1 -top_segment_width 1
"""
STRAPS = """set core [get_attribute [get_core_area] bbox]
lassign [lindex $core 0] cx0 cy0
lassign [lindex $core 1] cx1 cy1
must create_power_straps -nets {{VDD VSS}} -direction vertical -layer {layer} -width 0.5 \\
    -configure step_and_stop -start_at [expr {{$cx0 + 10}}] -step 20 -stop [expr {{$cx1 - 5}}] \\
    -pitch_within_group 2 -extend_low_ends to_first_target -extend_high_ends to_first_target
"""
RAILS = "must preroute_standard_cells -nets {VDD VSS} -connect horizontal -fill_empty_rows\n"

# name: (technology file or None for the flow's, power-plan script or None for the flow's, description)
PG_VARIANTS = {
    "flow": (None, None, "the flow's plan: M1 rails ending on an M2/M3 core ring, no straps"),
    "straps_m6": (None, RING.format(v="M6", h="M7") + STRAPS.format(layer="M6") + RAILS,
                  "M6/M7 ring, vertical VDD/VSS strap pairs on M6 every 20 um, M1 rails"),
    "straps_m4": (None, RING.format(v="M4", h="M5") + STRAPS.format(layer="M4") + RAILS,
                  "M4/M5 ring, strap pairs on M4 every 20 um, M1 rails"),
    "straps_m2": (None, RING.format(v="M2", h="M3") + STRAPS.format(layer="M2") + RAILS,
                  "M2/M3 ring, strap pairs on M2 every 20 um, M1 rails"),
    "v9tf_straps_m6": ("saed32nm_1p9m_mw.v9.tf", RING.format(v="M6", h="M7") + STRAPS.format(layer="M6") + RAILS,
                       "as straps_m6, with the EDK's older technology file saed32nm_1p9m_mw.v9.tf"),
    "v9tf_ring_m6": ("saed32nm_1p9m_mw.v9.tf", RING.format(v="M6", h="M7") + RAILS,
                     "M6/M7 ring and M1 rails, no straps, technology file saed32nm_1p9m_mw.v9.tf"),
}


def run(cmd: list[str], cwd: Path, log: Path, timeout: int = 7200) -> tuple[int, float]:
    cwd.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    with open(log, "w") as fh:
        proc = subprocess.run(cmd, cwd=cwd, stdout=fh, stderr=subprocess.STDOUT,
                              stdin=subprocess.DEVNULL, timeout=timeout)
    return proc.returncode, time.time() - t0


def pg_variant(name: str, syn_dir: Path, period: str) -> dict:
    tech, plan, what = PG_VARIANTS[name]
    work = BUILD_DIR / "pg" / name
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    settings = {"CONFIG": "probe", "PERIOD_NS": period, "NETLIST": syn_dir / "park_core.v",
                "SDC": syn_dir / "park_core.sdc", "OUT_DIR": "."}
    if tech:
        settings["PROBE_TECH_FILE"] = tech
    if plan:
        (work / "powerplan.tcl").write_text(plan)
        settings["PROBE_POWERPLAN"] = work / "powerplan.tcl"
    script = "; ".join(f"set {k} {run_synth.tcl_word(v)}" for k, v in settings.items())
    cmd = ["icc_shell", "-64bit", "-no_home_init", "-no_local_init", "-x",
           script + f"; source {run_synth.tcl_word(ICC_SCRIPT)}"]
    code, wall = run(cmd, work, work / "icc.log")
    log = (work / "icc.log").read_text(errors="replace")
    row = {"probe": f"power plan: {name}", "description": what, "tool": "IC Compiler",
           "exit_code": code, "wall_s": f"{wall:.0f}", "period_ns": period,
           "dropped_power_vias_PGRT-030": len(re.findall(r"\(PGRT-030\)", log))}
    rpt = work / "reports"
    try:
        pg = parse_pnr.parse_pg_check(rpt / "pg_check.rpt")
        row["pg_floating_shapes"] = sum(v["floating_shapes"] for v in pg.values())
        row["pg_floating_pins"] = sum(v["floating_pins"] for v in pg.values())
        drc = parse_pnr.parse_route_drc(rpt / "route_drc.rpt")
        row["route_drc_violations"] = drc["drc"]
        row["route_open_nets"] = drc["open_nets"]
        lvs = parse_pnr.parse_lvs(rpt / "lvs.rpt")
        row["lvs_open_nets"], row["lvs_short_nets"] = lvs["open_nets"], lvs["short_nets"]
        row["lvs_area_errors"] = lvs["area_errors"] if lvs["area_errors"] is not None else ""
        row["outcome"] = ("usable" if not (row["pg_floating_shapes"] or row["pg_floating_pins"]
                                           or drc["drc"] or drc["open_nets"] or lvs["open_nets"]
                                           or lvs["short_nets"] or lvs["area_errors"] is None
                                           or lvs["area_errors"]) else "rejected")
    except (OSError, ValueError, IndexError) as exc:
        row["outcome"] = f"did not finish ({type(exc).__name__})"
    keep = [ln for ln in log.splitlines() if "PGRT-030" in ln][:3]
    return {**row, "_log": keep}


ROUTE_VARIANTS = {
    "margin0": (None, "MARGIN_NS 0, the flow's route step (one route_opt)"),
    "margin0_incremental2": ("    must route_opt\n    route_opt -incremental\n    route_opt -incremental\n",
                             "MARGIN_NS 0, route_opt followed by two route_opt -incremental passes"),
    "margin0_effort_high": ("    must route_opt -effort high\n", "MARGIN_NS 0, route_opt -effort high"),
}


# name: (ICC settings, description); syn dir and period from the command line
MARGIN_VARIANTS = {
    "hold_margin0": ({"PROBE_HOLD_MARGIN_NS": "0"}, "the flow with hold margin 0 (IC Compiler fixes hold to zero slack)"),
    "drv_scale1": ({"PROBE_DRV_SCALE": "1.0"}, "the flow with design-rule scale 1.0 (IC Compiler fixes to the "
                   "library limits)"),
}


def margin_variant(name: str, syn_dir: Path, period_ps: int) -> dict:
    settings, what = MARGIN_VARIANTS[name]
    row = closure_variant(name, syn_dir, period_ps, settings, what, group="margin", kind="margin")
    row["netlist"] = f"{syn_dir.parent.parent.name}/syn/{syn_dir.name}"
    return row


def closure_variant(name: str, syn_dir: Path, period_ps: int, extra: dict | None = None, what: str = "",
                    group: str = "closure", kind: str = "timing closure") -> dict:
    import run_pnr
    body, what = ROUTE_VARIANTS[name] if name in ROUTE_VARIANTS else (None, what)
    work = BUILD_DIR / group / name
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    script = ICC_SCRIPT
    if body:
        text = ICC_SCRIPT.read_text()
        old = "step route {\n    must route_opt\n}"
        if text.count(old) != 1:
            raise SystemExit("pnr/icc_flow.tcl route step changed; update probe_flow.py")
        script = work / "icc_flow_variant.tcl"
        script.write_text(text.replace(old, "step route {\n" + body + "}"))
    sdc = run_pnr.write_sdc(syn_dir, period_ps, work / "constraints.sdc")
    settings = {"CONFIG": "probe", "PERIOD_NS": f"{period_ps / 1000:.3f}", "NETLIST": syn_dir / "park_core.v",
                "SDC": work / "constraints.sdc", "OUT_DIR": "."}
    settings.update(extra if extra is not None else {"IMPL_MARGIN_NS": "0"})
    tcl = "; ".join(f"set {k} {run_synth.tcl_word(v)}" for k, v in settings.items())
    code, wall = run(["icc_shell", "-64bit", "-no_home_init", "-no_local_init", "-x",
                      tcl + f"; source {run_synth.tcl_word(script)}"], work, work / "icc.log")
    row = {"probe": f"{kind}: {name}", "description": what, "tool": "IC Compiler + PrimeTime",
           "exit_code": code, "wall_s": f"{wall:.0f}", "period_ns": f"{sdc['period_ns']:.3f}"}
    if not (work / "park_core_pnr.spef.max").exists():
        return {**row, "outcome": "did not finish", "_log": []}
    pt_dir = work / "pt"
    pt_settings = {"NETLIST": work / "park_core_pnr.v", "SPEF_MAX": work / "park_core_pnr.spef.max",
                   "SPEF_MIN": work / "park_core_pnr.spef.min", "SDC": work / "constraints.sdc", "OUT_DIR": "."}
    tcl = "; ".join(f"set {k} {run_synth.tcl_word(v)}" for k, v in pt_settings.items())
    run(["pt_shell", "-no_init", "-x", tcl + f"; source {run_synth.tcl_word(REPO_ROOT / 'pnr' / 'pt_signoff.tcl')}"],
        pt_dir, pt_dir / "pt.log")
    info = parse_pnr.synparse.parse_kv(pt_dir / "run_info.txt")
    qor = parse_pnr.parse_icc_qor(work / "reports" / "qor.rpt")
    drc = parse_pnr.parse_route_drc(work / "reports" / "route_drc.rpt")
    drv = parse_pnr.pt_drv_counts(pt_dir / "reports" / "constraints.rpt")
    lvs = parse_pnr.parse_lvs(work / "reports" / "lvs.rpt")
    setup, hold, hold_fast = (float(info[k]) for k in ("setup_wns_ns", "hold_wns_ns", "hold_fast_wns_ns"))
    clean = (setup >= 0 and hold >= 0 and hold_fast >= 0 and not drc["drc"] and not drv["max_cap_violations"]
             and not drv["max_tran_violations"] and not drv["other_violations"] and not lvs["open_nets"]
             and not lvs["short_nets"] and lvs["area_errors"] == 0)
    row.update({"setup_wns_ns": f"{setup:.4f}", "hold_wns_ns": f"{hold:.4f}", "hold_fast_wns_ns": f"{hold_fast:.4f}",
                "pt_max_cap_violations": drv["max_cap_violations"], "pt_max_tran_violations": drv["max_tran_violations"],
                "cell_area_um2": f"{qor['cell_area']:.2f}", "route_drc_violations": drc["drc"],
                "outcome": "met" if clean else "not met",
                "lvs_area_errors": lvs["area_errors"] if lvs["area_errors"] is not None else ""})
    return {**row, "_log": []}


def tool_icc2() -> dict:
    saed = Path(os.environ["SAED32_ROOT"])
    work = BUILD_DIR / "icc2_ndm"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    tcl = work / "lm.tcl"
    tcl.write_text(
        f"create_workspace -flow normal -technology {saed}/tech/milkyway/saed32nm_1p9m_mw.tf saed32rvt\n"
        f"read_db {saed}/lib/stdcell_rvt/db_nldm/saed32rvt_ss0p95v125c.db\n"
        f"read_lef {saed}/lib/stdcell_rvt/lef/saed32nm_rvt_1p9m.lef\n"
        "check_workspace\ncommit_workspace -output saed32rvt.ndm\nexit\n")
    lm = Path(os.environ["ICC2_HOME"]) / "bin" / "icc2_lm_shell" if os.environ.get("ICC2_HOME") else "icc2_lm_shell"
    code, wall = run([str(lm), "-f", str(tcl)], work, work / "lm.log")
    log = (work / "lm.log").read_text(errors="replace")
    errors = re.findall(r"^Error: (.*)$", log, re.M)
    kinds = sorted({re.sub(r"\S+/\S+/design", "<cell>", e) for e in errors})
    ok = "Workspace check succeeded" in log and (work / "saed32rvt.ndm").exists()
    return {"probe": "tool: IC Compiler II reference library", "tool": "icc2_lm_shell",
            "description": "NDM from the EDK LEF + ss0p95v125c .db + Milkyway technology file",
            "exit_code": code, "wall_s": f"{wall:.0f}",
            "errors": len(errors), "outcome": "NDM written" if ok else "no NDM",
            "_log": [f"{len(errors)} errors of {len(kinds)} kind(s): " + "; ".join(kinds[:3])]
            + [ln for ln in log.splitlines() if "Workspace check" in ln or "wrote" in ln][:3]}


def tool_innovus() -> dict:
    saed = Path(os.environ["SAED32_ROOT"])
    work = BUILD_DIR / "innovus_lef"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    (work / "lef.tcl").write_text(f"read_physical -lef {saed}/lib/stdcell_rvt/lef/saed32nm_rvt_1p9m.lef\nexit\n")
    inn = Path(os.environ["INNOVUS_HOME"]) / "bin" / "innovus" if os.environ.get("INNOVUS_HOME") else "innovus"
    code, wall = run([str(inn), "-stylus", "-nowin", "-batch", "-files", "lef.tcl"], work, work / "innovus.log")
    log = (work / "innovus.log").read_text(errors="replace")
    errors = re.findall(r"\*\*ERROR: \((\S+)\):\s*(.*)", log)
    lef_layers = sum(1 for ln in open(saed / "lib" / "stdcell_rvt" / "lef" / "saed32nm_rvt_1p9m.lef",
                                      errors="replace") if ln.startswith("LAYER"))
    return {"probe": "tool: Cadence Innovus", "tool": "innovus", "exit_code": code, "wall_s": f"{wall:.0f}",
            "description": f"read the EDK cell LEF (it has {lef_layers} LAYER definitions; "
                           "no technology LEF, QRC tech file or capacitance table in the EDK)",
            "errors": len(errors), "outcome": "LEF rejected" if errors else "LEF read",
            "_log": [f"**ERROR: ({c}): {m}" for c, m in errors[:4]]}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--syn-dir", type=Path, default=None,
                    help="a synthesis run (build/pnr/<campaign>/syn/<config>_<period>ps) whose netlist and "
                         "SDC the power-plan probes place and route (default: lut256 of campaign ladder at "
                         "its common period)")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--closure-period-ns", type=float, default=2.0,
                    help="clock period of the timing-closure probes")
    ap.add_argument("--hold-syn-dir", type=Path, default=None,
                    help="synthesis run for the hold-margin probe (default: pipe14 next to --syn-dir)")
    ap.add_argument("--margin-period-ns", type=float, default=None,
                    help="clock period of the hold-margin and design-rule-scale probes (default: the period "
                         "the --syn-dir netlist was synthesised at)")
    ap.add_argument("--only", nargs="*", help="probe names to run (default: all)")
    args = ap.parse_args()
    if args.syn_dir is None:
        common = parse_pnr.ladder_record("ladder").get("common_ps")
        if not common:
            sys.exit("build/pnr/ladder has no common period; give --syn-dir")
        args.syn_dir = parse_pnr.BUILD_DIR / "ladder" / "syn" / f"lut256_{common}ps"
    syn_dir = args.syn_dir.resolve()
    if not (syn_dir / "park_core.v").exists():
        sys.exit(f"{syn_dir} has no synthesised netlist")
    period = f"{float(parse_pnr.synparse.parse_kv(syn_dir / 'run_info.txt')['period_ns']):.3f}"
    hold_syn = (args.hold_syn_dir or syn_dir.parent / syn_dir.name.replace(syn_dir.name.split("_")[0], "pipe14")).resolve()
    margin_ps = round(float(period) * 1000) if args.margin_period_ns is None else round(args.margin_period_ns * 1000)
    jobs = ([(tool_icc2, ()), (tool_innovus, ())] + [(pg_variant, (n, syn_dir, period)) for n in PG_VARIANTS]
            + [(closure_variant, (n, syn_dir, round(args.closure_period_ns * 1000))) for n in ROUTE_VARIANTS]
            + [(margin_variant, ("hold_margin0", hold_syn, margin_ps)),
               (margin_variant, ("drv_scale1", syn_dir, margin_ps))])
    if args.only:
        jobs = [j for j in jobs if (j[1][0] if j[1] else j[0].__name__) in args.only]
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        rows = list(pool.map(lambda j: j[0](*j[1]), jobs))
    scrub = parse_pnr.make_scrubber()
    netlist = f"{syn_dir.parent.parent.name}/syn/{syn_dir.name}"
    columns: list[str] = []
    for r in rows:
        r.setdefault("netlist", netlist if not r["probe"].startswith("tool") else "")
        columns += [k for k in r if not k.startswith("_") and k not in columns]
    with open(RESULTS_DIR / "probes.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    lines = ["Key lines of the probe logs (pnr/probe_flow.py, scrubbed)", ""]
    for r in rows:
        lines.append(f"[{r['probe']}]")
        lines += [f"  {scrub(ln.strip())}" for ln in r["_log"]]
        lines.append("")
    (RESULTS_DIR / "probes_log.txt").write_text("\n".join(lines))
    parse_pnr.assert_clean([RESULTS_DIR / "probes.csv", RESULTS_DIR / "probes_log.txt"])
    for r in rows:
        print(f"{r['probe']}: {r['outcome']}")


if __name__ == "__main__":
    main()
