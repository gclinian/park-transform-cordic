#!/usr/bin/env python3
"""Turn the Design Compiler reports of park_core runs into CSV files.

Reads every finished run under build/syn/{sweep,common}/ (written by
syn/run_synth.py and syn/dc_synth.tcl) and writes, under results/synth/:

  synth_summary.csv     one row per run (both campaigns)
  achieved_clock.csv    per required configuration: smallest passing period of the sweep
  cell_types.csv        cell count and area per library cell, every configuration, common clock
  messages.csv          elaboration / check_design / compile message counts, common clock
  rtl_sources.csv       SHA-256 of every RTL file each campaign synthesised
  wire_load_models.csv  the library's wire-load models and its area-based selection table
  campaigns.csv         run counts, concurrency and wall time per campaign
  flow_record.txt       tool, library, settings and the exact commands
  raw/<config>_<period>ps/   scrubbed raw reports of the default configurations at the common clock

Every value is read from a DC report; nothing is estimated here.  Columns whose
name starts with est_ are DC's own vectorless power estimates.
"""

from __future__ import annotations

import csv
import getpass
import json
import os
import platform
import re
import shutil
import socket
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BUILD_DIR = REPO_ROOT / "build" / "syn"
RESULTS_DIR = REPO_ROOT / "results" / "synth"
MANIFEST = REPO_ROOT / "params" / "manifest.json"

CAMPAIGNS = ("sweep", "common", "extension")
ROM_WORD_BITS = 17  # quarter-wave ROM word: unsigned 0 .. 2^16 (docs/DESIGN.md 3.3)
# Design-rule constraints whose violating nets are counted.  report_constraint
# also lists max_leakage_power: that is the goal of DC's default leakage
# optimisation (0 pW, a compile phase of every run, see flow_record.txt), a
# design-level cost and not a net violation, so it is not counted here.
DRC_TYPES = ("max_capacitance", "max_transition", "max_fanout")
# Library cells whose function is a buffer or an inverter (DC's Buf/Inv class).
BUF_INV_CELL = re.compile(r"^(INVX|NBUFFX|IBUFFX|AOBUFX|AOINVX|DELLN)")


# ---------------------------------------------------------------------------
# Report parsers
# ---------------------------------------------------------------------------
def read(path: Path) -> str:
    return path.read_text(errors="replace")


def parse_kv(path: Path) -> dict[str, str]:
    out = {}
    for line in read(path).splitlines():
        if "=" in line:
            key, val = line.split("=", 1)
            out[key.strip()] = val.strip()
    return out


def _number(text: str, label: str) -> float:
    m = re.search(re.escape(label) + r"\s*:?\s+(-?[\d.]+(?:e[-+]?\d+)?)", text)
    if not m:
        raise ValueError(f"'{label}' not found")
    return float(m.group(1))


def parse_area(path: Path) -> dict:
    """report_area summary (also used for the flattened copy)."""
    t = read(path)
    return {
        "comb_cells": int(_number(t, "Number of combinational cells:")),
        "seq_cells": int(_number(t, "Number of sequential cells:")),
        "macro_cells": int(_number(t, "Number of macros/black boxes:")),
        "bufinv_cells": int(_number(t, "Number of buf/inv:")),
        "comb_area": _number(t, "Combinational area:"),
        "bufinv_area": _number(t, "Buf/Inv area:"),
        "seq_area": _number(t, "Noncombinational area:"),
        "macro_area": _number(t, "Macro/Black Box area:"),
        "cell_area": _number(t, "Total cell area:"),
    }


def parse_qor(path: Path) -> dict:
    t = read(path)
    groups = re.findall(r"Timing Path Group '([^']+)'(.*?)\n\s*-{10,}\n\n", t, re.S)
    slacks = [_number(body, "Critical Path Slack:") for _, body in groups]
    return {
        "worst_slack_ns": min(slacks),
        "seq_cells": int(_number(t, "Sequential Cell Count:")),
        "compile_wall_s": _number(t, "Overall Compile Wall Clock Time:"),
        "drc_nets": int(_number(t, "Nets With Violations:")),
        "drc_max_transition_nets": int(_number(t, "Max Trans Violations:")),
        "drc_max_capacitance_nets": int(_number(t, "Max Cap Violations:")),
    }


def parse_design(path: Path) -> dict:
    """Operating conditions and wire model as DC applied them (report_design)."""
    t = read(path)
    return {
        "interconnect": re.search(r"Interconnect Model : (\S+)", t).group(1),
        "wire_load_model": re.search(r"Wire Loading Model:.*?\nName\s+:\s+(\S+)", t, re.S).group(1),
        "wire_load_mode": re.search(r"Wire Loading Model Mode: (\w+)\.", t).group(1),
    }


def timing_stage(info: dict, interconnect: str) -> str:
    """The analysis stage every timing number of a run belongs to.

    A best_case_tree interconnect models every load as adjacent to its driver:
    the wire-load model adds net capacitance to the driver's load but no wire
    resistance, so nets add no RC delay of their own (crit_path_wire_delay_ns).
    """
    wire = (f"wire-load model {info['wire_load_model']} ({info['wire_load_mode']} mode)"
            f", {interconnect} interconnect")
    wire += (": net capacitance only, no wire RC delay" if interconnect == "best_case_tree"
             else ": wire capacitance and resistance")
    return (f"post-synthesis (DC compile_ultra), pre-layout STA, NLDM slow corner "
            f"{info['operating_conditions']}, ideal clock, {wire}")


def block_of_cell(cell: str) -> str:
    """Block of a leaf cell given by its instance path: u_dp, u_trig, u_rom_a, u_rom_b,
    u_rot (rotator cores, ARCH 3, 4) or top."""
    parts = cell.split("/")
    if parts[0] == "u_dp":
        return "u_dp"
    if parts[0].endswith("u_rot"):
        return "u_rot"
    if parts[0].endswith("u_trig"):
        return parts[1] if len(parts) > 2 and parts[1].startswith("u_rom_") else "u_trig"
    return "top"


def parse_timing(path: Path) -> dict:
    """Worst setup path of report_timing (the first one in the report)."""
    return parse_timing_text(read(path))


# Points of a report_timing path: "<instance path>/<pin> (<cell or design>)"
# for a cell or hierarchical pin, "<port> (in|out|inout)" for a top-level port.
TIMING_PIN = re.compile(r"\s+(\S+)/\S+ \(\w+\)")
TIMING_PORT = re.compile(r"\s+\S+ \((in|out|inout)\)")
# Path contributions that belong to no block of the design.
NOT_A_BLOCK = ("clock", "input delay", "input port", "output port")


def parse_timing_text(t: str) -> dict:
    """First path of a report_timing text: end points, slack, delay per block.

    A point's delay is the step of the cumulative arrival time (Path column)
    from the previous point.  Adding these steps per block keeps the block
    delays summing exactly to the arrival time; adding the rounded Incr column
    instead lets the 3-decimal rounding errors of 40 to 60 points accumulate.
    """
    first = t.split("  Startpoint: ")[1]
    start = re.match(r"(\S+)", first).group(1)
    end = re.search(r"Endpoint: (\S+)", first).group(1)
    arrival = float(re.search(r"data arrival time\s+(-?[\d.]+)", first).group(1))
    m = re.search(r"slack \((MET|VIOLATED)[^)]*\)\s+(-?[\d.]+)", first)
    table = first.split("\n  Point", 1)[1].split("data arrival time")[0]
    columns, points = re.split(r"\n\s*-{20,}\n", table, maxsplit=1)
    # With -input_pins -transition_time -capacitance, a cell input pin carries
    # Trans, Incr and Path but no Cap; its step is the delay of the net feeding it.
    input_pin_columns = 3 if "Trans" in columns and "Cap" in columns else None
    per_part: dict[str, float] = {}
    wire_delay = 0.0
    previous = 0.0
    for line in points.splitlines():
        nums = re.findall(r"-?\d+\.\d+", line)
        if not nums:
            continue
        step = float(nums[-1]) - previous
        previous = float(nums[-1])
        pin, port = TIMING_PIN.match(line), TIMING_PORT.match(line)
        if line.strip().startswith("clock "):
            part = "clock"
        elif line.strip().startswith("input external delay"):
            part = "input delay"
        elif port:
            # At an input port the step is the delay of the driving cell that
            # set_driving_cell places outside the core; at an output port it is 0.
            part = "output port" if port.group(1) == "out" else "input port"
        elif pin:
            part = block_of_cell(pin.group(1))
            if len(nums) == input_pin_columns and pin.group(1) != start:
                wire_delay += step
        else:
            raise ValueError(f"unrecognised timing point: {line.strip()}")
        per_part[part] = per_part.get(part, 0.0) + step
    assert abs(previous - arrival) < 1e-9, "path steps do not end at the data arrival time"
    logic = {k: v for k, v in per_part.items() if k not in NOT_A_BLOCK}
    crit_block = max(logic, key=logic.get) if logic else "port"
    return {
        "start": start, "end": end, "arrival_ns": arrival,
        "met": m.group(1) == "MET", "slack_ns": float(m.group(2)),
        "crit_block": crit_block, "crit_block_delay_ns": logic.get(crit_block, 0.0),
        "wire_delay_ns": wire_delay if input_pin_columns else None,
    }


def parse_timing_blocks(path: Path) -> dict[str, dict | None]:
    """Worst path ending in the trig engine, in the datapath and at an output port."""
    parts = re.split(r"^BLOCK (\w+): .*$", read(path), flags=re.M)
    return {name: (parse_timing_text(body) if "Startpoint: " in body else None)
            for name, body in zip(parts[1::2], parts[2::2])}


def um2(value: float) -> str:
    """Area with two decimals; rounding noise around zero prints as 0.00, not -0.00."""
    return f"{value + 0.0:.2f}" if abs(value) >= 0.005 else "0.00"


def slack_text(path_info: dict) -> str:
    """Slack in ns with 3 decimals; a violation smaller than 0.5 ps prints as -0.000.

    report_timing rounds such a slack to 0.000 and marks it VIOLATED; the sign
    is kept so the CSV never shows a failing run with a non-negative slack.
    """
    text = f"{path_info['slack_ns']:.3f}"
    if not path_info["met"] and not text.startswith("-"):
        text = "-" + text
    return text


def parse_instances(path: Path) -> list[dict]:
    rows = []
    for line in read(path).splitlines():
        if line.startswith("#") or not line.strip():
            continue
        inst, design, cells, seq, area = line.split()
        rows.append({"instance": inst, "design": design, "cells": int(cells),
                     "seq_cells": int(seq), "area": float(area)})
    return rows


def parse_area_hier(path: Path) -> dict[str, float]:
    """Instance -> absolute total cell area from report_area -hierarchy."""
    out = {}
    body = read(path).split("Hierarchical area distribution")[1]
    for line in body.splitlines():
        m = re.match(r"(\S+)\s+(\d+\.\d+)\s+\d+\.\d+\s+\d+\.\d+\s+\d+\.\d+\s+\d+\.\d+\s+\S+$", line)
        if m:
            out[m.group(1)] = float(m.group(2))
    return out


_POWER_SCALE_UW = {"pW": 1e-6, "nW": 1e-3, "uW": 1.0, "mW": 1e3, "W": 1e6}


def parse_power(path: Path) -> dict:
    t = read(path)
    def value(label):
        m = re.search(re.escape(label) + r"\s*=\s*([\d.e+-]+)\s*(pW|nW|uW|mW|W)\b", t)
        return float(m.group(1)) * _POWER_SCALE_UW[m.group(2)]
    dyn, leak = value("Total Dynamic Power"), value("Cell Leakage Power")
    return {"dynamic_uw": dyn, "leakage_uw": leak, "total_uw": dyn + leak,
            "toggle_rate": float(re.search(r"power_default_toggle_rate\s*=\s*([\d.]+)", t).group(1))}


def parse_constraints(path: Path) -> dict[str, dict]:
    """Per constraint type of report_constraint -all_violators: the violating
    objects (nets for the design rules) and the largest violation, in the
    report's unit (ns, fF).  One net can appear under several constraint types."""
    out: dict[str, dict] = {}
    section = None
    for line in read(path).splitlines():
        head = re.match(r"   ([a-z][a-z_/]*)(?:\s+\(.*\))?\s*$", line)
        if head:
            section = head.group(1)
            continue
        # A violating net is followed by its violating pins ("PIN : ..."); take nets only.
        if section and "(VIOLATED" in line and not line.strip().startswith("PIN"):
            name = line.split()[0]
            slack = float(re.findall(r"-?\d+\.\d+", line.split("(VIOLATED")[0])[-1])
            entry = out.setdefault(section, {"objects": set(), "worst": 0.0})
            entry["objects"].add(name)
            entry["worst"] = max(entry["worst"], -slack)
    return out


def parse_reference(path: Path) -> list[dict]:
    rows = []
    for line in read(path).splitlines():
        m = re.match(r"(\S+)\s+(\S+)\s+(\d+\.\d+)\s+(\d+)\s+(\d+\.\d+)\s*(.*)$", line)
        if m and not m.group(1).startswith("Total"):
            rows.append({"cell": m.group(1), "unit_area": float(m.group(3)),
                         "count": int(m.group(4)), "area": float(m.group(5)),
                         "attrs": m.group(6).strip()})
    return rows


def parse_dc_log(path: Path) -> dict:
    """Elaboration register inference, warnings and register removals in compile."""
    t = read(path)
    ff_bits = latch_bits = 0
    for m in re.finditer(r"^\|\s+\S+\s+\|\s+(Flip-flop|Latch)\s+\|\s+(\d+)\s+\|", t, re.M):
        if m.group(1) == "Flip-flop":
            ff_bits += int(m.group(2))
        else:
            latch_bits += int(m.group(2))
    # A message starts with its severity and ends with its code, at most a few
    # lines further down; messages without a code are counted under "none".
    codes: dict[str, list] = {}
    lines = t.splitlines()
    for i, line in enumerate(lines):
        head = re.match(r"(Warning|Error|Information): ", line)
        if not head:
            continue
        text = " ".join(lines[i:i + 4])
        m = re.search(r"\(([A-Z]+-\d+)\)", text)
        code = m.group(1) if m else "none"
        body = text[len(head.group(0)):m.start()] if m else line[len(head.group(0)):]
        codes.setdefault(code, [head.group(1), 0, body.strip()])[1] += 1
    return {
        "elab_ff_bits": ff_bits,
        "elab_latch_bits": latch_bits,
        "const_regs_removed": len(re.findall(r"is a constant and will be removed\. \(OPT-1206\)", t)),
        "unloaded_regs_removed": len(re.findall(r"\(OPT-1207\)", t)),
        "regs_merged": len(re.findall(r"\(OPT-1215\)", t)),
        # Optimisation phases compile_ultra ran, in order (e.g. design-rule
        # fixing and the default leakage optimisation).
        "compile_phases": tuple(" ".join(p.split()) for p in re.findall(r"^  Beginning (.+)$", t, re.M)),
        "messages": codes,
    }


def parse_check_design(path: Path) -> dict[str, int]:
    return {code: int(n) for code, n in re.findall(r"\(([A-Z]+-\d+)\)\s+(\d+)\s*$", read(path), re.M)}


# ---------------------------------------------------------------------------
# One run -> one CSV row
# ---------------------------------------------------------------------------
def load_manifest() -> dict:
    with open(MANIFEST) as fh:
        return json.load(fh)


def summarize_run(run_dir: Path, campaign: str, manifest: dict) -> dict:
    info = parse_kv(run_dir / "run_info.txt")
    rpt = run_dir / "reports"
    cfg = next(c for c in manifest["configs"] if c["name"] == info["config"])
    area = parse_area(rpt / "area.rpt")
    flat = parse_area(rpt / "area_flat.rpt")
    qor = parse_qor(rpt / "qor.rpt")
    timing = parse_timing(rpt / "timing.rpt")
    blocks = parse_timing_blocks(rpt / "timing_blocks.rpt")
    # The engine of ARCH 0..2, or the rotator of ARCH 3, 4 (no engine, no datapath).
    trig_path = blocks.get("trig_engine") or blocks.get("rotator")
    split = {kind: parse_timing(rpt / f"timing_{kind}.rpt")
             for kind in ("reg2reg", "in2reg") if (rpt / f"timing_{kind}.rpt").exists()}
    power = parse_power(rpt / "power.rpt")
    insts = parse_instances(rpt / "instances.rpt")
    hier = parse_area_hier(rpt / "area_hier.rpt")
    refs = parse_reference(rpt / "reference_flat.rpt")
    log = parse_dc_log(run_dir / "dc.log")
    viol = parse_constraints(rpt / "constraints.rpt")
    design = parse_design(rpt / "design.rpt")
    runner = json.loads(read(run_dir / "runner.json")) if (run_dir / "runner.json").exists() else {}

    # Cross-checks between independent reports of the same netlist.
    total = area["cell_area"]
    assert abs(flat["cell_area"] - total) < 1e-3, "flat and hierarchical cell area differ"
    assert abs(sum(r["area"] for r in refs) - total) < 0.05, "reference_flat does not add up"
    assert flat["seq_cells"] == qor["seq_cells"], "sequential cell counts disagree"
    lib_cells = sum(r["count"] for r in refs)
    assert lib_cells == flat["comb_cells"] + flat["seq_cells"] + flat["macro_cells"]
    bufinv_area = sum(r["area"] for r in refs if BUF_INV_CELL.match(r["cell"]))
    assert abs(bufinv_area - area["bufinv_area"]) < 0.05, "buffer/inverter classification differs from DC"
    for row in insts:
        if row["instance"] != ".":
            assert abs(hier[row["instance"]] - row["area"]) < 0.01, f"area of {row['instance']}"
    assert timing["met"] == (qor["worst_slack_ns"] >= 0) or abs(timing["slack_ns"]) < 0.01
    assert (design["wire_load_model"], design["wire_load_mode"]) == (info["wire_load_model"], info["wire_load_mode"]), \
        "report_design shows a different wire-load model than the script set"
    drc_nets = {k: v["objects"] for k, v in viol.items() if k in DRC_TYPES}
    drc_union = set().union(*drc_nets.values())
    assert len(drc_union) == qor["drc_nets"], "violating nets differ from report_qor"
    for kind in ("max_transition", "max_capacitance"):
        assert len(drc_nets.get(kind, ())) == qor[f"drc_{kind}_nets"], f"{kind} nets differ from report_qor"

    top = next(r for r in insts if r["instance"] == ".")
    none = {"area": 0.0}
    dp = next((r for r in insts if r["design"].startswith("park_datapath")), none)
    trig = next((r for r in insts if r["design"].startswith("trig_")), none)
    rot = next((r for r in insts if r["design"].startswith("park_rot_")), none)
    roms = {r["instance"].rsplit("/", 1)[1]: r for r in insts if r["design"].startswith("sin_rom")}
    rom_area = sum(r["area"] for r in roms.values())
    arch_code = int(info["arch"])
    is_lut = arch_code == 0
    entries = (2 ** int(info["lut_bits"]) + 1) if is_lut else 0
    unit_nand2 = float(info["unit_nand2_area_um2"])
    period = float(info["period_ns"])

    return {
        "config": info["config"],
        "arch": cfg["arch"],
        "lut_bits": info["lut_bits"] if is_lut else "",
        "n_iter": "" if is_lut else info["n_iter"],
        "unroll": "" if is_lut else info.get("unroll", "1"),
        "hold_coef": info.get("hold_coef", "1") if arch_code in (1, 3) else "",
        "role": cfg["role"],
        "campaign": campaign,
        "period_constraint_ns": f"{period:.3f}",
        "freq_constraint_mhz": f"{1000 / period:.1f}",
        "worst_slack_ns": slack_text(timing),
        "met": "yes" if timing["met"] else "no",
        "crit_path_arrival_ns": f"{timing['arrival_ns']:.3f}",
        "crit_start": timing["start"],
        "crit_end": timing["end"],
        "crit_block": timing["crit_block"],
        "crit_block_delay_ns": f"{timing['crit_block_delay_ns']:.3f}",
        "crit_path_wire_delay_ns": f"{timing['wire_delay_ns']:.3f}",
        "trig_worst_slack_ns": slack_text(trig_path),
        "trig_worst_start": trig_path["start"],
        "trig_worst_end": trig_path["end"],
        "reg2reg_worst_slack_ns": slack_text(split["reg2reg"]) if "reg2reg" in split else "",
        "in2reg_worst_slack_ns": slack_text(split["in2reg"]) if "in2reg" in split else "",
        "area_comb_excl_bufinv_um2": f"{area['comb_area'] - area['bufinv_area']:.2f}",
        "area_bufinv_um2": f"{area['bufinv_area']:.2f}",
        "area_seq_um2": f"{area['seq_area']:.2f}",
        "area_macro_um2": f"{area['macro_area']:.2f}",
        "area_total_cell_um2": f"{total:.2f}",
        "ff_count": flat["seq_cells"],
        "comb_cells_excl_bufinv": flat["comb_cells"] - flat["bufinv_cells"],
        "bufinv_cells": flat["bufinv_cells"],
        "total_cells": lib_cells,
        "nand2_eq_gates": f"{total / unit_nand2:.0f}",
        "area_datapath_um2": f"{dp['area']:.2f}",
        "area_trig_engine_um2": f"{trig['area'] - rom_area:.2f}",
        "area_rotator_um2": f"{rot['area']:.2f}",
        "area_rom_um2": f"{rom_area:.2f}" if is_lut else "",
        "area_remainder_um2": um2(top["area"] - dp["area"] - trig["area"] - rot["area"]),
        "area_rom_a_um2": f"{roms['u_rom_a']['area']:.2f}" if is_lut else "",
        "area_rom_b_um2": f"{roms['u_rom_b']['area']:.2f}" if is_lut else "",
        "cells_rom_a": roms["u_rom_a"]["cells"] if is_lut else "",
        "cells_rom_b": roms["u_rom_b"]["cells"] if is_lut else "",
        "rom_entries": entries if is_lut else "",
        "rom_logical_bits": entries * ROM_WORD_BITS if is_lut else "",
        "rom_copies": len(roms) if is_lut else "",
        "rom_bits_incl_copies": entries * ROM_WORD_BITS * len(roms) if is_lut else "",
        "drc_violating_nets": len(drc_union),
        "drc_max_transition_nets": len(drc_nets.get("max_transition", ())),
        "drc_max_capacitance_nets": len(drc_nets.get("max_capacitance", ())),
        "drc_worst_transition_excess_ns": f"{viol.get('max_transition', {}).get('worst', 0.0):.3f}",
        "drc_worst_capacitance_excess_ff": f"{viol.get('max_capacitance', {}).get('worst', 0.0):.3f}",
        "est_power_dynamic_uw": f"{power['dynamic_uw']:.1f}",
        "est_power_leakage_uw": f"{power['leakage_uw']:.1f}",
        "est_power_total_uw": f"{power['total_uw']:.1f}",
        "dc_version": info["dc_version"],
        "library": info["library"],
        "wire_load_model": f"{info['wire_load_model']} ({info['wire_load_mode']})",
        "interconnect_tree": design["interconnect"],
        "unit_nand2": f"{info['unit_nand2']} ({unit_nand2} um2)",
        "compile_wall_s": f"{qor['compile_wall_s']:.0f}",
        "dc_session_s": info["dc_seconds"],
        "run_wall_s": runner.get("wall_s", ""),
        # Not written to the CSV; used by the checks and the messages table.
        "_stage": timing_stage(info, design["interconnect"]),
        "_compile_phases": log["compile_phases"],
        "_elab_ff_bits": log["elab_ff_bits"],
        "_elab_latch_bits": log["elab_latch_bits"],
        "_const_regs_removed": log["const_regs_removed"],
        "_unloaded_regs_removed": log["unloaded_regs_removed"],
        "_regs_merged": log["regs_merged"],
        "_messages": log["messages"],
        "_check_design": parse_check_design(rpt / "check_design.rpt"),
        "_refs": refs,
        "_info": info,
        "_run_dir": run_dir,
    }


# ---------------------------------------------------------------------------
# Scrubbing of raw reports before they are committed
# ---------------------------------------------------------------------------
# Any absolute path with at least two components that is left after the known
# roots have been replaced by their names (a slash preceded by a letter, digit,
# '>' or '$' belongs to a relative or already replaced path; '/park_core/...'
# is DC's name of an instance in the design, not a file).
SITE_PATH = re.compile(r"(?<![\w$<>.~])/(?!park_core/)(?:[\w.+-]+/)+[\w.+-]*")
LICENSE_SERVER = re.compile(r"\b\d{2,5}@[\w.-]+")

def scrubber():
    """Return a function that removes site paths, host and user names from text."""
    subs: list[tuple[str, str]] = []
    for var in ("SAED32_ROOT", "SYN_HOME", "VCS_HOME", "XCELIUM_HOME"):
        val = os.environ.get(var)
        if val:
            subs.append((val, f"${var}"))
            subs.append((os.path.realpath(val), f"${var}"))
    subs.append((str(REPO_ROOT), "<repo>"))
    subs.append((os.path.realpath(REPO_ROOT), "<repo>"))
    subs.append((str(Path.home()), "~"))
    subs.sort(key=lambda s: -len(s[0]))  # longest first, so nested paths are replaced whole
    host = socket.gethostname().split(".")[0]
    user = getpass.getuser()

    def scrub(text: str, run_dir: Path | None = None, snapshot: Path | None = None) -> str:
        if run_dir is not None:
            text = text.replace(str(run_dir) + "/", "").replace(str(run_dir), ".")
        if snapshot is not None:
            text = text.replace(str(snapshot), "<rtl_snapshot>")
        for old, new in subs:
            text = text.replace(old, new)
        text = SITE_PATH.sub("<site-path>", text)
        text = LICENSE_SERVER.sub("<license-server>", text)
        text = re.sub(rf"\b{re.escape(host)}\b", "<host>", text)
        text = re.sub(rf"\b{re.escape(user)}\b", "<user>", text)
        return text

    return scrub


# ---------------------------------------------------------------------------
# Outputs
# ---------------------------------------------------------------------------
def write_csv(path: Path, rows: list[dict]) -> None:
    """Write rows with the keys of the first row as columns, leaving out internal '_' keys."""
    columns = [k for k in rows[0] if not k.startswith("_")]
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def common_period_ps() -> int | None:
    path = BUILD_DIR / "common" / "campaign.json"
    return json.loads(read(path)).get("period_ps") if path.exists() else None


def collect_runs(manifest: dict) -> dict[str, list[dict]]:
    """Finished runs per campaign.  Common-campaign runs at a candidate period
    that was rejected (some configuration failed there) are labelled
    'common-attempt' so they are not mistaken for the common-clock comparison."""
    runs: dict[str, list[dict]] = {"sweep": [], "common": [], "common-attempt": [], "extension": []}
    chosen = common_period_ps()
    for campaign in CAMPAIGNS:
        for run_dir in sorted((BUILD_DIR / campaign).glob("*_*ps")):
            if not ((run_dir / "run_info.txt").exists() and "status=done" in read(run_dir / "run_info.txt")):
                continue
            label = campaign
            if campaign == "common" and int(run_dir.name.rsplit("_", 1)[1][:-2]) != chosen:
                label = "common-attempt"
            runs[label].append(summarize_run(run_dir, label, manifest))
    return runs


def config_order(manifest: dict) -> dict[str, int]:
    return {c["name"]: i for i, c in enumerate(manifest["configs"])}


def constraint_ns(row: dict) -> float:
    """Clock period constraint of a run."""
    return float(row["period_constraint_ns"])


def achieved_clock(sweep_rows: list[dict], manifest: dict,
                   roles: tuple[str, ...] = ("default", "sweep")) -> list[dict]:
    out = []
    required = [c for c in manifest["configs"] if c["role"] in roles]
    for cfg in required:
        rows = sorted((r for r in sweep_rows if r["config"] == cfg["name"]), key=constraint_ns)
        if not rows:
            continue
        passing = [r for r in rows if r["met"] == "yes"]
        best = passing[0] if passing else None
        failing = [r for r in rows if r["met"] == "no"]
        below = [r for r in failing if best and constraint_ns(r) < constraint_ns(best)]
        fail = below[-1] if below else None
        above_fail = [r for r in failing if best and constraint_ns(r) > constraint_ns(best)]
        relaxed = rows[-1]
        stages = {r["_stage"] for r in rows}
        assert len(stages) == 1, f"{cfg['name']}: sweep runs differ in timing stage"
        p = constraint_ns(best) if best else None
        out.append({
            "config": cfg["name"], "arch": cfg["arch"],
            "lut_bits": cfg.get("lut_bits", ""), "n_iter": cfg.get("n_iter", ""), "role": cfg["role"],
            "stage": stages.pop(),
            "achieved_period_ns": f"{p:.3f}" if best else "",
            "achieved_freq_mhz": f"{1000 / p:.1f}" if best else "",
            "slack_at_achieved_ns": best["worst_slack_ns"] if best else "",
            "area_at_achieved_um2": best["area_total_cell_um2"] if best else "",
            "first_fail_below_ns": fail["period_constraint_ns"] if fail else "",
            "slack_at_first_fail_ns": fail["worst_slack_ns"] if fail else "",
            "bracket_pct": f"{100 * (p - constraint_ns(fail)) / p:.1f}" if best and fail else "",
            "fails_above_achieved": len(above_fail),
            "ladder_points": len(rows),
            "relaxed_period_ns": relaxed["period_constraint_ns"],
            "area_at_relaxed_um2": relaxed["area_total_cell_um2"],
            "area_growth_pct": (f"{100 * (float(best['area_total_cell_um2']) / float(relaxed['area_total_cell_um2']) - 1):.1f}"
                                if best else ""),
            "crit_start": best["crit_start"] if best else "",
            "crit_end": best["crit_end"] if best else "",
            "crit_block": best["crit_block"] if best else "",
        })
    return out


def cell_type_rows(common_rows: list[dict]) -> list[dict]:
    out = []
    for r in common_rows:
        for ref in r["_refs"]:
            cls = ("sequential" if "n" in ref["attrs"].replace(",", " ").split()
                   else "buf_inv" if BUF_INV_CELL.match(ref["cell"]) else "combinational")
            out.append({"config": r["config"], "period_constraint_ns": r["period_constraint_ns"],
                        "cell": ref["cell"], "class": cls, "unit_area_um2": f"{ref['unit_area']:.6f}",
                        "count": ref["count"], "total_area_um2": f"{ref['area']:.4f}"})
    return out


def message_rows(common_rows: list[dict], scrub) -> list[dict]:
    out = []
    for r in common_rows:
        run_dir = r["_run_dir"]
        for code, (severity, count, text) in sorted(r["_messages"].items()):
            text = scrub(" ".join(text.split()), run_dir, run_dir.parent / "rtl_snapshot")
            out.append({"config": r["config"], "source": "dc.log", "severity": severity, "code": code,
                        "count": count, "first_text": text[:160]})
        for code, count in sorted(r["_check_design"].items()):
            out.append({"config": r["config"], "source": "check_design", "severity": "Warning",
                        "code": code, "count": count, "first_text": ""})
    return out


def campaign_rows() -> list[dict]:
    """One row per campaign; runner invocations (a resumed campaign has several) are summed."""
    out = []
    for campaign in CAMPAIGNS:
        path = BUILD_DIR / campaign / "campaign.json"
        if not path.exists():
            continue
        rec = json.loads(read(path))
        inv = rec["invocations"]
        out.append({
            "campaign": campaign,
            "invocations": len(inv),
            "runs_launched": sum(i["runs_launched"] for i in inv),
            "runs_reused": inv[0]["runs_reused"],
            "jobs_limit": max(i["jobs_limit"] for i in inv),
            "peak_concurrency": max(i["peak_concurrency"] for i in inv),
            "license_retries": sum(i["license_retries"] for i in inv),
            "failed_runs": len(inv[-1]["failed_runs"]),
            "wall_s": round(sum(i["wall_s"] for i in inv), 1),
            "common_period_ns": f"{rec['period_ps'] / 1000:.3f}" if rec.get("period_ps") else "",
            "period_attempts": ";".join(f"{a['period_ps']}ps:{'ok' if not a['failing'] else 'fail ' + ' '.join(a['failing'])}"
                                        for a in rec.get("attempts", [])),
        })
    return out


def rtl_source_rows() -> list[dict]:
    out = []
    for campaign in CAMPAIGNS:
        path = BUILD_DIR / campaign / "rtl_snapshot" / "hashes.json"
        if path.exists():
            for rel, digest in sorted(json.loads(read(path)).items()):
                out.append({"campaign": campaign, "file": rel, "sha256": digest})
    return out


def copy_raw_reports(common_rows: list[dict], manifest: dict, scrub) -> list[Path]:
    raw_root = RESULTS_DIR / "raw"
    if raw_root.exists():
        shutil.rmtree(raw_root)
    written = []
    for r in common_rows:
        if r["config"] not in manifest["defaults"]:
            continue
        run_dir: Path = r["_run_dir"]
        snapshot = run_dir.parent / "rtl_snapshot"
        dst = raw_root / run_dir.name
        dst.mkdir(parents=True)
        sources = sorted((run_dir / "reports").glob("*.rpt")) + [run_dir / "dc.log", run_dir / "run_info.txt"]
        for src in sources:
            out = dst / src.name
            out.write_text(scrub(read(src), run_dir, snapshot))
            written.append(out)
    return written


def wire_load_rows(library: str, used_model: str) -> list[dict]:
    """Wire-load models of the library and its area-based selection table.

    Read from the Liberty source next to the .db so the choice of a fixed
    model can be checked against the alternatives DC would otherwise pick.
    """
    lib = Path(os.environ["SAED32_ROOT"]) / "lib" / "stdcell_rvt" / "db_nldm" / f"{library}.lib"
    text = read(lib)
    selection = {}
    for lo, hi, model in re.findall(r'wire_load_from_area\(([\d.]+),\s*([\d.]+),\s*\\?\s*"([^"]+)"\)', text):
        selection[model] = f"{float(lo):.0f}-{float(hi):.0f}"
    default = re.search(r'default_wire_load : "([^"]+)"', text).group(1)
    rows = []
    for m in re.finditer(r'wire_load \(\s*"?(\w+)"?\s*\)\s*\{(.*?)\n\s*\}', text, re.S):
        name, body = m.group(1), m.group(2)
        if name.startswith("tc"):
            continue  # tree-type copies with identical values
        cap = float(re.search(r"capacitance : ([\d.e-]+)", body).group(1))
        length = {int(n): float(v) for n, v in re.findall(r'fanout_length\("(\d+)",\s*\\?\s*"([\d.]+)"\)', body)}
        rows.append({
            "model": name,
            "cap_per_length_ff": f"{cap:g}",
            "net_cap_fanout1_ff": f"{cap * length[1]:.4f}",
            "net_cap_fanout4_ff": f"{cap * length[4]:.4f}",
            "net_cap_fanout10_ff": f"{cap * length[10]:.4f}",
            "auto_selected_for_area_um2": selection.get(name, ""),
            "library_default": "yes" if name == default else "",
            "used_here": "yes" if name == used_model else "",
        })
    return rows


def flow_record(rows: list[dict], scrub) -> str:
    info = rows[0]["_info"]
    jobs = {r["campaign"]: r["jobs_limit"] for r in campaign_rows()}
    cmd = json.loads(read(rows[0]["_run_dir"] / "command.json"))["argv"]
    # Settings that are DC defaults rather than script variables are read back
    # from every run, so the record states them only if they really were equal.
    for key, what in (("_compile_phases", "compile phases"), ("interconnect_tree", "interconnect model"),
                      ("_stage", "timing stage")):
        values = {r[key] for r in rows}
        if len(values) != 1:
            sys.exit(f"runs differ in their {what}: {sorted(values)}")
    phases = rows[0]["_compile_phases"]
    import numpy, matplotlib  # versions only
    lines = [
        "Synthesis flow record (generated by syn/parse_reports.py from the run directories)",
        "",
        f"Design Compiler        dc_shell {info['dc_version']} (compile_ultra, DesignWare Foundation dw_foundation.sldb)",
        f"Target/link library    $SAED32_ROOT/lib/stdcell_rvt/db_nldm/{info['library']}.db (SAED 32/28 nm EDK, RVT, NLDM)",
        f"Operating conditions   {info['operating_conditions']} (slow-slow process, 0.95 V, 125 C)",
        f"Wire-load model        {info['wire_load_model']}, mode {info['wire_load_mode']}, auto_wire_load_selection false",
        f"Interconnect model     {rows[0]['interconnect_tree']} (tree_type of the library's operating conditions)",
        f"Timing stage           {rows[0]['_stage']}",
        f"Compile phases         identical in all {len(rows)} runs (dc.log, 'Beginning ...'):",
        *(f"                       {i}. {phase}" for i, phase in enumerate(phases, 1)),
        *(["                       The leakage phase is DC's default leakage optimisation towards",
           "                       max_leakage_power 0 (PWR-850); this flow does not switch it off."]
          if any(p.startswith("Leakage Power Optimization") for p in phases) else []),
        f"Clock                  one clock 'clk', setup uncertainty {info['clock_uncertainty_ns']} ns, "
        f"transition {info['clock_transition_ns']} ns, ideal network",
        f"I/O constraints        input and output delay {info['io_delay_fraction']} x period, "
        f"driving cell {info['driving_cell']}, output load {float(info['output_load_ff']):.3f} fF (4 x DFFX1_RVT/D)",
        f"Gate-equivalent unit   {info['unit_nand2']} = {info['unit_nand2_area_um2']} um2",
        f"Python                 {platform.python_version()}, numpy {numpy.__version__}, matplotlib {matplotlib.__version__}",
        "",
        "dc_shell command of one run (the runner fills CONFIG, ARCH, LUT_BITS, N_ITER, PERIOD_NS per run;",
        "RTL_ROOT is the campaign's RTL snapshot, the working directory is the run directory):",
        "  " + scrub(" ".join(f"'{a}'" if " " in a or ";" in a else a for a in cmd)),
        "",
        "Campaign commands (from the repository root, after `source env.sh`; the job limits are",
        "the ones recorded for the campaigns in campaigns.csv; --rtl-root, default this repository,",
        "pointed at the checkout that held the RTL when these results were produced):",
        f"  python syn/run_synth.py sweep  --jobs {jobs.get('sweep', 8)}",
        f"  python syn/run_synth.py common --jobs {jobs.get('common', 8)} --period-ns auto",
        "  python syn/parse_reports.py",
        "  python syn/check_synth.py",
        "  python syn/plot_synth.py",
    ]
    return "\n".join(lines) + "\n"


def assert_clean(paths: list[Path]) -> None:
    """Fail if a committed text still names a site path, the host or the user."""
    host = socket.gethostname().split(".")[0]
    user = getpass.getuser()
    identity = re.compile(rf"\b({re.escape(host)}|{re.escape(user)})\b")
    for p in paths:
        text = read(p)
        m = SITE_PATH.search(text) or LICENSE_SERVER.search(text) or identity.search(text)
        if m:
            sys.exit(f"{p} still contains '{m.group(0)}' after scrubbing")


def main() -> None:
    manifest = load_manifest()
    order = config_order(manifest)
    runs = collect_runs(manifest)
    all_rows = []
    for campaign in ("common", "common-attempt", "sweep", "extension"):
        all_rows += sorted(runs[campaign], key=lambda r: (order[r["config"]], constraint_ns(r)))
    if not all_rows:
        sys.exit("no finished runs under build/syn/ (run syn/run_synth.py first)")
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    scrub = scrubber()
    outputs = []

    write_csv(RESULTS_DIR / "synth_summary.csv", all_rows)
    outputs.append(RESULTS_DIR / "synth_summary.csv")
    if runs["sweep"]:
        write_csv(RESULTS_DIR / "achieved_clock.csv", achieved_clock(runs["sweep"], manifest))
        outputs.append(RESULTS_DIR / "achieved_clock.csv")
    if runs["extension"]:
        write_csv(RESULTS_DIR / "achieved_clock_extension.csv",
                  achieved_clock(runs["extension"], manifest, roles=("arch-extension",)))
        outputs.append(RESULTS_DIR / "achieved_clock_extension.csv")
    if runs["common"]:
        common = sorted(runs["common"], key=lambda r: order[r["config"]])
        write_csv(RESULTS_DIR / "cell_types.csv", cell_type_rows(common))
        write_csv(RESULTS_DIR / "messages.csv", message_rows(common, scrub))
        outputs += [RESULTS_DIR / "cell_types.csv", RESULTS_DIR / "messages.csv"]
        outputs += copy_raw_reports(common, manifest, scrub)
    info = all_rows[0]["_info"]
    write_csv(RESULTS_DIR / "wire_load_models.csv", wire_load_rows(info["library"], info["wire_load_model"]))
    outputs.append(RESULTS_DIR / "wire_load_models.csv")
    write_csv(RESULTS_DIR / "rtl_sources.csv", rtl_source_rows())
    write_csv(RESULTS_DIR / "campaigns.csv", campaign_rows())
    (RESULTS_DIR / "flow_record.txt").write_text(flow_record(all_rows, scrub))
    outputs += [RESULTS_DIR / "rtl_sources.csv", RESULTS_DIR / "campaigns.csv", RESULTS_DIR / "flow_record.txt"]
    assert_clean(outputs)
    print(f"parsed {len(all_rows)} runs into {RESULTS_DIR.relative_to(REPO_ROOT)}/")


if __name__ == "__main__":
    main()
