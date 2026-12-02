#!/usr/bin/env python3
"""Turn the Design Compiler reports of park_core runs into CSV files.

Reads every finished run under build/syn/<campaign>/ (written by
syn/run_synth.py and syn/dc_synth.tcl; campaigns sweep, common, extension,
hold, inputs, netlists) and writes, under results/synth/:

  synth_summary.csv     one row per run (every campaign)
  achieved_clock.csv    per configuration of the brief (17 rows): smallest passing period of the sweep
  achieved_clock_extension.csv   the same for the 26 arch-extension rows (extension campaign)
  achieved_clock_ablation.csv    the same for the HOLD_COEF = 0 and CONSTRAIN_INPUTS = 0 variants
  cell_types.csv        cell count and area per library cell, every configuration, common clock
  messages.csv          elaboration / check_design / compile message counts, common clock
  rtl_sources.csv       SHA-256 of every RTL file each campaign synthesised
  flow_sources.csv      SHA-256 of the syn/dc_synth.tcl each campaign ran
  wire_load_models.csv  the library's wire-load models and its area-based selection table
  campaigns.csv         run counts, concurrency and wall time per campaign
  flow_record.txt       tool, library, settings and the exact commands
  raw/<config>_<period>ps/   scrubbed raw reports of the regression's UNROLL = 1
                        configurations and the HOLD_COEF = 0 variants at the common clock

syn/analyse_synth.py turns these into the tables of the architecture questions.
Every value is read from a DC report; nothing is estimated here.  Columns whose
name starts with est_ are DC's own vectorless power estimates.
"""

from __future__ import annotations

import csv
import getpass
import hashlib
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

CAMPAIGNS = ("sweep", "common", "extension", "hold", "inputs", "xinit", "netlists")
# Path classes of the timing split (dc_synth.tcl timing_<class>.rpt); their
# worst slacks together give the worst slack of the design.
PATH_CLASSES = ("reg2reg", "in2reg", "reg2out", "in2out")
# Cones of dc_synth.tcl's cones.rpt and the summary column of each.
CONES = {"dp_products": "area_dp_products_um2", "dp_products_fanin": "area_dp_products_fanin_um2",
         "dp_sums": "area_dp_sums_um2",
         "in_xy": "area_in_xy_um2", "in_theta": "area_in_theta_um2",
         "rotation": "area_rotation_um2", "post": "area_post_um2"}
# The register after the rotation of the folded cores, which HOLD_COEF holds
# (docs/DESIGN.md 3.5, 9.2), by base name.
POST_REGISTERS = {"fold": ("out_cos_reg", "out_sin_reg", "out_mode_reg", "out_x_reg", "out_y_reg"),
                  "rfold": ("u_reg", "v_reg")}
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


def parse_timing_optional(path: Path) -> dict | None:
    """Worst constrained path of a report that may hold none: no file, "No
    paths.", or only an unconstrained path (a class declared false, as the
    input paths of a CONSTRAIN_INPUTS = 0 run)."""
    if not path.exists():
        return None
    text = read(path)
    if "  Startpoint: " not in text or "(Path is unconstrained)" in text:
        return None
    return parse_timing_text(text)


def canonical_register(name: str) -> str:
    """One register bit's name as elaboration, messages and the mapped netlist
    write it, made equal: 'g_pipe.u_trig/rot_z_reg[5][0]' (elaboration and
    messages) and 'g_pipe_u_trig/rot_z_reg_5__0_' (after change_names) both
    become the second form."""
    return re.sub(r"\[([^\]]*)\]", r"_\1_", name).replace(".", "_")


def register_group(name: str) -> str:
    """'g_pipe_u_trig/rot_z_reg_5__0_' -> 'g_pipe_u_trig/rot_z_reg': the
    register a bit belongs to, by instance and base name."""
    inst, _, leaf = canonical_register(name).rpartition("/")
    base = re.sub(r"_reg(_.*)?$", "_reg", leaf)
    return f"{inst}/{base}" if inst else base


def parse_registers(path: Path) -> list[dict]:
    """registers.rpt: every mapped flip-flop, its cell, whether its output
    reaches its own data input (feedback) and the driver of each input pin."""
    rows = []
    for line in read(path).splitlines():
        if line.startswith("#") or not line.strip():
            continue
        name, cell, feedback, *pins = line.split()
        rows.append({"name": canonical_register(name), "cell": cell,
                     "feedback": feedback == "feedback=1",
                     "pins": dict(p.split("=", 1) for p in pins)})
    return rows


def parse_elaborated_registers(path: Path) -> list[str]:
    """registers_elab.rpt: every register bit inferred at elaboration."""
    return [canonical_register(line.split()[0]) for line in read(path).splitlines()
            if line.strip() and not line.startswith("#")]


def parse_cones(path: Path) -> dict[str, tuple[int, float]]:
    """cones.rpt: label -> (combinational cells, area um^2)."""
    out = {}
    for line in read(path).splitlines():
        if line.startswith("#") or not line.strip():
            continue
        label, cells, area = line.split()
        out[label] = (int(cells), float(area))
    return out


def parse_resources(path: Path) -> dict:
    """report_resources: the DesignWare parts per design, and the operations
    datapath extraction put into DP_OP blocks.

    Returns {"parts": {design: {module: count}}, "dp_mults": {design: [op, ...]},
    "mult_impl": [implementation of the DW_mult parts]}."""
    parts: dict[str, dict[str, int]] = {}
    dp_mults: dict[str, list[str]] = {}
    impl: set[str] = set()
    design, section = None, None
    for line in read(path).splitlines():
        m = re.match(r"Design : (\S+)", line)
        if m:
            design, section = m.group(1), None
            parts.setdefault(design, {})
            continue
        if line.startswith("Resource Report"):
            section = "resource"
        elif line.startswith("Datapath Report for "):
            section = "datapath"
        elif line.startswith("Implementation Report"):
            section = "implementation"
        if design is None or section is None:
            continue
        m = re.match(r"\| (\S+)\s+\| (DW\w+)\s+\|", line)
        if section == "resource" and m:
            parts[design][m.group(2)] = parts[design].get(m.group(2), 0) + 1
        elif section == "implementation" and m and m.group(2).startswith("DW_mult"):
            impl.add(line.split("|")[3].strip().split()[0])
        elif section == "datapath":
            dp_mults.setdefault(design, []).extend(re.findall(r"\| (mult_\S+) \(", line))
    return {"parts": parts, "dp_mults": dp_mults, "mult_impl": sorted(impl)}


def register_chain(elaborated: list[str], mapped: list[str], removed: dict[str, list[str]]) -> dict:
    """Follow every elaborated register bit to the mapped netlist or to the
    DC message that removed it.

    ``removed`` maps a reason (constant, unloaded, merged) to the bit names
    DC's messages give; a name without instance path (DC names a register
    relative to the design it is compiling) is matched to the one elaborated
    bit it ends, preferring bits that are not mapped and not yet matched.
    Returns the bits removed per reason, the bits removed without any
    message ("silent"), message names that match no elaborated bit, and
    mapped bits that were not elaborated."""
    elab = set(elaborated)
    mapped_set = set(mapped)
    by_leaf: dict[str, list[str]] = {}
    for name in sorted(elab):
        by_leaf.setdefault(name.rsplit("/", 1)[-1], []).append(name)
    taken: set[str] = set()
    out: dict[str, list[str]] = {reason: [] for reason in removed}
    unmatched = []
    for reason, names in removed.items():
        for raw in names:
            name = canonical_register(raw)
            if name in elab:
                hit = name
            else:
                options = [e for e in by_leaf.get(name.rsplit("/", 1)[-1], [])
                           if e.endswith("/" + name) or e == name]
                fresh = [e for e in options if e not in mapped_set and e not in taken]
                hit = fresh[0] if fresh else None
            if hit is None:
                unmatched.append(name)
                continue
            taken.add(hit)
            out[reason].append(hit)
    silent = sorted(elab - mapped_set - taken)
    return {"removed": out, "silent": silent, "unmatched": unmatched,
            "not_elaborated": sorted(mapped_set - elab), "removed_but_mapped": sorted(taken & mapped_set)}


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


FAMILY = {"lut": "lut", "fold": "cordic", "pipe": "cordic", "rfold": "rotator", "rpipe": "rotator"}


def limiting_class(split: dict) -> str:
    """The path class with the smallest worst slack ('' without the split);
    classes whose worst slacks tie (as report_timing prints them, to 1 ps)
    are all named, 'reg2reg=in2reg'."""
    present = {k: v["slack_ns"] for k, v in split.items() if v}
    if not present:
        return ""
    worst = min(present.values())
    return "=".join(k for k in PATH_CLASSES if k in present and present[k] - worst < 0.0005)


def _count(items) -> dict:
    out: dict = {}
    for item in items:
        out[item] = out.get(item, 0) + 1
    return out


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


# Pipeline stage of a timing endpoint (a register data pin or an output port),
# by the register names of the RTL (docs/DESIGN.md sections 3, 9): which stage
# a failing path ends in.  First match wins.
STAGES = (
    ("mult", r"^u_dp/p_\w+_reg", "multiplier stage (u_dp product registers, D1)"),
    ("dp_sum", r"^u_dp/", "datapath sum stage and control (u_dp u, v, out_valid, mode, valid)"),
    ("lut_rom", r"^g_lut_u_trig/\w+_l1_reg", "LUT first stage (theta to ROM read, L1 registers)"),
    ("coef", r"u_trig/out_\w+_reg", "engine coefficient register (L2 / post-rotation)"),
    ("rotation", r"u_trig/rot\w*_reg", "engine rotation registers"),
    ("engine_ctrl", r"u_trig/", "engine counter, tag and valid registers"),
    ("rot_rotation", r"u_rot/rot\w*_reg", "rotator rotation registers"),
    ("rot_out", r"u_rot/(u|v|out_valid)_reg", "rotator output register"),
    ("rot_ctrl", r"u_rot/", "rotator counter and valid registers"),
    ("output", r"^[^/]+$", "output port"),
)
STAGE_LABEL = {key: label for key, _, label in STAGES}
# Slack differences smaller than this are treated as ties when the limiting
# stage or path class of a run is named: half the 10 ps grid of the refined
# ladder (run_synth.REFINE_GRID_PS), so a tie is a difference that a ladder
# step could not resolve.
TIE_NS = 0.005
# A violation that report_timing prints as 0.000 (below its 1 ps resolution).
SUB_PS_VIOLATION = -0.0004


def endpoint_stage(endpoint: str) -> str:
    """Stage key (STAGES) of a timing endpoint, given as a pin 'inst/reg/D' or a port."""
    name = re.sub(r"/[A-Z]\w*$", "", endpoint) if "/" in endpoint else endpoint
    for key, pattern, _ in STAGES:
        if re.search(pattern, name):
            return key
    raise ValueError(f"no pipeline stage for timing endpoint {endpoint}")


def parse_setup_violators(path: Path) -> list[tuple[str, float]]:
    """Every setup-violating endpoint of report_constraint -all_violators with
    its slack in ns (the max_delay/setup section; empty when timing is met).
    A violation smaller than the report's resolution prints as 0.000; it is
    kept as SUB_PS_VIOLATION, which prints as -0.000."""
    out = []
    section = None
    for line in read(path).splitlines():
        head = re.match(r"   ([a-z][a-z_/]*)(?:\s+\(.*\))?\s*$", line)
        if head:
            section = head.group(1)
            continue
        if section == "max_delay/setup" and "(VIOLATED" in line:
            endpoint = line.split()[0]
            slack = float(re.findall(r"-?\d+\.\d+", line.split("(VIOLATED")[0])[-1])
            out.append((endpoint, slack if slack < 0 else SUB_PS_VIOLATION))
    return out


def stage_slacks(violators: list[tuple[str, float]]) -> dict[str, float]:
    """Worst violating slack per stage key, worst first."""
    worst: dict[str, float] = {}
    for endpoint, slack in violators:
        key = endpoint_stage(endpoint)
        worst[key] = min(worst.get(key, 0.0), slack)
    return dict(sorted(worst.items(), key=lambda kv: kv[1]))


def stages_text(slacks: dict[str, float]) -> str:
    """'mult:-0.019 lut_rom:-0.015': failing stages with their worst slack, worst first."""
    return " ".join(f"{k}:{v:.3f}" for k, v in slacks.items())


def tied_worst(slacks: dict[str, float], tie: float = TIE_NS) -> list[str]:
    """Keys whose (negative) slack lies within ``tie`` of the worst one."""
    failing = {k: v for k, v in slacks.items() if v < 0}
    if not failing:
        return []
    worst = min(failing.values())
    return [k for k, v in sorted(failing.items(), key=lambda kv: kv[1]) if v - worst < tie - 1e-9]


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
        "removed_names": {
            "constant": re.findall(r"register '([^']+)' is a constant and will be removed\. \(OPT-1206\)", t),
            "unloaded": re.findall(r"register '([^']+)' will be removed\. \(OPT-1207\)", t),
            "merged": re.findall(r"register '([^']+)' is removed because it is merged to '[^']+'\. \(OPT-1215\)", t),
        },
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
    import run_synth  # noqa: E402  (the runner owns configuration names and variants)
    info = parse_kv(run_dir / "run_info.txt")
    rpt = run_dir / "reports"
    cfg = run_synth.config_row(info["config"], manifest)
    area = parse_area(rpt / "area.rpt")
    flat = parse_area(rpt / "area_flat.rpt")
    qor = parse_qor(rpt / "qor.rpt")
    timing = parse_timing(rpt / "timing.rpt")
    blocks = parse_timing_blocks(rpt / "timing_blocks.rpt")
    # The engine of ARCH 0..2, or the rotator of ARCH 3, 4 (no engine, no datapath).
    trig_path = blocks.get("trig_engine") or blocks.get("rotator")
    split = {kind: parse_timing_optional(rpt / f"timing_{kind}.rpt") for kind in PATH_CLASSES}
    power = parse_power(rpt / "power.rpt")
    insts = parse_instances(rpt / "instances.rpt")
    hier = parse_area_hier(rpt / "area_hier.rpt")
    refs = parse_reference(rpt / "reference_flat.rpt")
    log = parse_dc_log(run_dir / "dc.log")
    viol = parse_constraints(rpt / "constraints.rpt")
    setup_viol = parse_setup_violators(rpt / "constraints.rpt")
    design = parse_design(rpt / "design.rpt")
    runner = json.loads(read(run_dir / "runner.json")) if (run_dir / "runner.json").exists() else {}
    # Reports added with the extensions; a run of an earlier script lacks them.
    regs = parse_registers(rpt / "registers.rpt") if (rpt / "registers.rpt").exists() else None
    elab_regs = (parse_elaborated_registers(rpt / "registers_elab.rpt")
                 if (rpt / "registers_elab.rpt").exists() else None)
    cones = parse_cones(rpt / "cones.rpt") if (rpt / "cones.rpt").exists() else {}
    res = parse_resources(rpt / "resources.rpt") if (rpt / "resources.rpt").exists() else None
    post_names = POST_REGISTERS.get(cfg["arch"], ())
    post = ([r for r in regs if register_group(r["name"]).rsplit("/", 1)[-1] in post_names]
            if regs is not None and post_names else None)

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
    if all(kind in split for kind in PATH_CLASSES) and any(split.values()):
        # The four path classes cover every constrained path: the smallest
        # class slack is the design's worst slack.
        worst = min(s["slack_ns"] for s in split.values() if s)
        assert abs(worst - timing["slack_ns"]) < 1e-9, "path-class split misses the worst path"
    if regs is not None:
        assert len(regs) == flat["seq_cells"], "registers.rpt and report_area count different flip-flops"
    assert (design["wire_load_model"], design["wire_load_mode"]) == (info["wire_load_model"], info["wire_load_mode"]), \
        "report_design shows a different wire-load model than the script set"
    drc_nets = {k: v["objects"] for k, v in viol.items() if k in DRC_TYPES}
    drc_union = set().union(*drc_nets.values())
    assert len(drc_union) == qor["drc_nets"], "violating nets differ from report_qor"
    assert bool(setup_viol) == (not timing["met"]), "setup violators disagree with the worst path"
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
        "reg2reg_worst_slack_ns": slack_text(split["reg2reg"]) if split["reg2reg"] else "",
        "in2reg_worst_slack_ns": slack_text(split["in2reg"]) if split["in2reg"] else "",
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
        # Columns added with the extensions (docs/DESIGN.md section 9).
        "family": FAMILY[cfg["arch"]],
        "variant": "-".join(cfg["name"].split("-")[1:]),
        "constrain_inputs": info.get("constrain_inputs", "1"),
        "timing_stage": timing_stage(info, design["interconnect"]),
        "limiting_class": limiting_class(split),
        "failing_endpoints": len(setup_viol),
        "failing_stages": stages_text(stage_slacks(setup_viol)),
        **{f"{kind}_{field}": value for kind in PATH_CLASSES[2:]
           for field, value in (("worst_slack_ns", slack_text(split[kind]) if split[kind] else ""),)},
        **{f"{kind}_{field}": value for kind in PATH_CLASSES[:2] for field, value in (
            ("arrival_ns", f"{split[kind]['arrival_ns']:.3f}" if split[kind] else ""),
            ("start", split[kind]["start"] if split[kind] else ""),
            ("end", split[kind]["end"] if split[kind] else ""))},
        **{col: f"{cones[label][1]:.2f}" if label in cones else "" for label, col in CONES.items()},
        "ff_with_feedback": sum(r["feedback"] for r in regs) if regs is not None else "",
        "post_ffs": len(post) if post is not None else "",
        "post_ffs_feedback": sum(r["feedback"] for r in post) if post is not None else "",
        "post_ff_cells": " ".join(f"{c}:{n}" for c, n in sorted(_count(r["cell"] for r in post).items()))
                         if post else "",
        "dw_mult_parts": sum(n for d in res["parts"].values() for m, n in d.items() if m.startswith("DW_mult"))
                         if res else "",
        "dw_mult_impl": " ".join(res["mult_impl"]) if res else "",
        "dw_shifter_parts": sum(n for d in res["parts"].values() for m, n in d.items()
                                if m in ("DW_rightsh", "DW_sra", "DW_rash", "DW_shifter", "DW_sla", "DW_leftsh"))
                            if res else "",
        "dp_const_mult_ops": sum(len(v) for v in res["dp_mults"].values()) if res else "",
        "netlist_sha256": netlist_sha256(run_dir / "park_core.v") if (run_dir / "park_core.v").exists() else "",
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
        "_cfg": cfg,
        "_split": split,
        "_stage_slacks": stage_slacks(setup_viol),
        "_registers": regs,
        "_elaborated": elab_regs,
        "_removed_names": log["removed_names"],
        "_resources": res,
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
    runs: dict[str, list[dict]] = {c: [] for c in CAMPAIGNS}
    runs["common-attempt"] = []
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
    """Manifest order; a variant (fold14-hold0) sorts right after its base."""
    order = {c["name"]: i for i, c in enumerate(manifest["configs"])}

    class Order(dict):
        def __missing__(self, name):
            base, _, suffix = name.partition("-")
            return order.get(base, len(order)) + (0.5 if suffix else 0)
    return Order(order)


def netlist_sha256(path: Path) -> str:
    """SHA-256 of a netlist without Design Compiler's "// Date" header line
    (tests/test_gls.py hashes netlists the same way)."""
    lines = [ln for ln in path.read_bytes().splitlines(keepends=True) if not ln.startswith(b"// Date")]
    return hashlib.sha256(b"".join(lines)).hexdigest()


def constraint_ns(row: dict) -> float:
    """Clock period constraint of a run."""
    return float(row["period_constraint_ns"])


def achieved_clock(sweep_rows: list[dict], manifest: dict,
                   roles: tuple[str, ...] = ("default", "sweep"), configs: list[dict] | None = None) -> list[dict]:
    """Per configuration: the smallest period of its ladder with non-negative
    worst slack, the bracket below it, and the run there.  ``configs``
    (default: the manifest rows of ``roles``) may hold variant rows."""
    out = []
    required = configs if configs is not None else [c for c in manifest["configs"] if c["role"] in roles]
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
            # Columns added with the extensions.
            "unroll": cfg.get("unroll", 1) if cfg["arch"] != "lut" else "",
            "variant": "-".join(cfg["name"].split("-")[1:]),
            "campaign": rows[0]["campaign"],
            "ff_at_achieved": best["ff_count"] if best else "",
            "cells_at_achieved": best["total_cells"] if best else "",
            "limiting_class": best["limiting_class"] if best else "",
            "reg2reg_slack_at_achieved_ns": best["reg2reg_worst_slack_ns"] if best else "",
            "in2reg_slack_at_achieved_ns": best["in2reg_worst_slack_ns"] if best else "",
            "reg2reg_arrival_at_achieved_ns": best["reg2reg_arrival_ns"] if best else "",
            "in2reg_arrival_at_achieved_ns": best["in2reg_arrival_ns"] if best else "",
            "crit_arrival_at_achieved_ns": best["crit_path_arrival_ns"] if best else "",
            "crit_arrival_at_first_fail_ns": fail["crit_path_arrival_ns"] if fail else "",
            "reg2reg_arrival_at_first_fail_ns": fail["reg2reg_arrival_ns"] if fail else "",
            # What fails one ladder step below the achieved period: at the
            # achieved period DC leaves many paths at exactly zero slack, so
            # the worst path reported there names one of them at 1 ps
            # resolution; the paths that fail at the first failing period
            # show which stage and path class give way first.  Stages and
            # classes whose worst slacks lie within TIE_NS of the worst are
            # named together ("mult=lut_rom", "reg2reg=in2reg").
            "limiting_class_at_first_fail": "=".join(first_fail_classes(fail)) if fail else "",
            "reg2reg_slack_at_first_fail_ns": fail["reg2reg_worst_slack_ns"] if fail else "",
            "in2reg_slack_at_first_fail_ns": fail["in2reg_worst_slack_ns"] if fail else "",
            "limiting_stage_at_first_fail": "=".join(tied_worst(fail["_stage_slacks"])) if fail else "",
            "failing_stages_at_first_fail": fail["failing_stages"] if fail else "",
            "failing_endpoints_at_first_fail": fail["failing_endpoints"] if fail else "",
        })
    return out


def first_fail_classes(row: dict) -> list[str]:
    """Path classes of a failing run whose worst slack is negative and within
    TIE_NS of the worst class slack, in PATH_CLASSES order."""
    slacks = {k: v["slack_ns"] if v["met"] else min(v["slack_ns"], SUB_PS_VIOLATION)
              for k, v in row["_split"].items() if v}
    tied = set(tied_worst(slacks))
    return [k for k in PATH_CLASSES if k in tied]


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
        pools = sorted({" ".join(i.get("pool", [campaign])) for i in inv})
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
            # Columns added with the extensions.  wall_s is the span from the
            # campaign's first run start to its last run end; run_wall_s the
            # sum of its runs' wall times; pool the campaigns that shared the
            # dc_shell processes in an invocation.
            "run_wall_s": round(sum(i.get("run_wall_s", 0) for i in inv), 1),
            "runs_finished": len([d for d in (BUILD_DIR / campaign).glob("*_*ps") if (d / "run_info.txt").exists()
                                  and "status=done" in read(d / "run_info.txt")]),
            "pool": "; ".join(pools),
            "period_rule": rec.get("period_rule", ""),
            "ladder_walk": {True: "downwards", False: "full ladder"}.get(rec.get("ladder_walk"), ""),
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


def netlist_rows(runs: dict[str, list[dict]]) -> list[dict]:
    """The regression's gate-level netlists (netlists campaign): the period
    each was written at, where that period came from, and the timing there."""
    path = BUILD_DIR / "netlists" / "campaign.json"
    rec = json.loads(read(path)) if path.exists() else {}
    sources = rec.get("period_sources", {})
    out = []
    order = config_order(load_manifest())
    for r in sorted(runs["netlists"], key=lambda r: order[r["config"]]):
        out.append({"config": r["config"], "period_constraint_ns": r["period_constraint_ns"],
                    "period_source": sources.get(r["config"], ""), "met": r["met"],
                    "worst_slack_ns": r["worst_slack_ns"], "area_total_cell_um2": r["area_total_cell_um2"],
                    "ff_count": r["ff_count"], "netlist_sha256": r["netlist_sha256"],
                    "gls_directory": f"build/syn/gls/{r['config']}/"})
    return out


def xinit_rows(scrub) -> list[dict]:
    """syn/check_xinit.py's gate-level runs of the xinit netlists (build/syn/xinit/
    xinit_check.json): one row per netlist and start value of the flip-flops."""
    path = BUILD_DIR / "xinit" / "xinit_check.json"
    if not path.exists():
        return []
    rec = json.loads(read(path))
    current = None
    snapshot = BUILD_DIR / "xinit" / "rtl_snapshot" / "hashes.json"
    out = []
    for net in rec["netlists"]:
        run_dir = BUILD_DIR / "xinit" / f"{net['config']}_{net['period_ps']}ps"
        same_netlist = (run_dir / "park_core.v").exists() and netlist_sha256(run_dir / "park_core.v") == net["netlist_sha256"]
        if current is None:
            import run_synth  # noqa: E402
            current = run_synth.current_rtl_hashes(REPO_ROOT)
        for run in net["runs"]:
            out.append({
                "config": net["config"], "campaign": net["campaign"],
                "period_constraint_ns": f"{net['period_ps'] / 1000:.3f}",
                "simulator": rec["simulator"], "start": run["start"],
                "compile_option": run["compile_option"], "run_option": run["run_option"],
                "outcome": run["outcome"],
                "transactions": run.get("transactions", ""), "mismatches": run.get("mismatches", ""),
                "outputs": run.get("total_outputs", ""),
                "outputs_unknown": run.get("total_unknown", ""),
                "outputs_zero": run.get("total_zero_outputs", ""),
                "requests_zero_vector": run.get("total_zero_requests", ""),
                "latency_cycles": " ".join(map(str, run.get("latency_cycles", []))),
                "ii_cycles": " ".join(map(str, run.get("ii_cycles", []))),
                "contract_latency_cycles": run.get("contract_latency_cycles", ""),
                "contract_ii_cycles": run.get("contract_ii_cycles", ""),
                "detail": scrub(run.get("detail", "")),
                "netlist_sha256": net["netlist_sha256"],
                "netlist_is_the_campaigns": "yes" if same_netlist else "no",
                "rtl_is_current": "yes" if net["rtl_sha256"] == current else "no",
                "testbench_sha256": rec.get("testbench_sha256", ""),
            })
    return out


def flow_source_rows() -> list[dict]:
    """SHA-256 of the syn/dc_synth.tcl each campaign ran, against the current file."""
    current = hashlib.sha256((REPO_ROOT / "syn" / "dc_synth.tcl").read_bytes()).hexdigest()
    out = []
    for campaign in CAMPAIGNS:
        path = BUILD_DIR / campaign / "rtl_snapshot" / "flow_hashes.json"
        if path.exists():
            for rel, digest in sorted(json.loads(read(path)).items()):
                out.append({"campaign": campaign, "file": rel, "sha256": digest,
                            "equals_current_file": "yes" if digest == current else "no"})
    return out


# Raw reports committed: the regression's UNROLL = 1 rows and the HOLD_COEF = 0
# variants, at the common clock.
RAW_CONFIGS = ("lut256", "fold14", "pipe14", "rfold14", "rpipe14", "fold14-hold0", "rfold14-hold0")


def copy_raw_reports(common_rows: list[dict], manifest: dict, scrub) -> list[Path]:
    raw_root = RESULTS_DIR / "raw"
    if raw_root.exists():
        shutil.rmtree(raw_root)
    written = []
    for r in common_rows:
        if r["config"] not in RAW_CONFIGS:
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


def library_sequential_cells(library: str) -> str:
    """Families of the library's flip-flop and latch cells (drive strengths
    folded), from the Liberty source next to the .db: which register cells
    the mapping could choose from (e.g. whether a clock-enable flip-flop exists)."""
    lib = Path(os.environ["SAED32_ROOT"]) / "lib" / "stdcell_rvt" / "db_nldm" / f"{library}.lib"
    names = re.findall(r'^\s*cell\s*\(\s*"?(\w*(?:DFF|LATCH)\w*?)X\d+_RVT"?\s*\)', read(lib), re.M)
    return " ".join(sorted(set(names)))


def flow_record(rows: list[dict], scrub) -> str:
    info = rows[0]["_info"]
    jobs = {r["campaign"]: r["jobs_limit"] for r in campaign_rows()}
    cmd = json.loads(read(rows[0]["_run_dir"] / "command.json"))["argv"]
    # Settings that are DC defaults rather than script variables are read back
    # from every run, so the record states them only if they really were equal.
    for key, what in (("interconnect_tree", "interconnect model"), ("_stage", "timing stage")):
        values = {r[key] for r in rows}
        if len(values) != 1:
            sys.exit(f"runs differ in their {what}: {sorted(values)}")
    # The phases are DC's choice per design (design-rule fixing runs only for
    # the rules a design breaks); listed with the number of runs of each.
    phase_sets: dict[tuple, int] = {}
    for r in rows:
        phase_sets[r["_compile_phases"]] = phase_sets.get(r["_compile_phases"], 0) + 1
    phases = max(phase_sets, key=phase_sets.get)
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
        f"Compile phases         dc.log, 'Beginning ...'; {len(phase_sets)} distinct sequence(s) in {len(rows)} runs;",
        f"                       the most common one ({phase_sets[phases]} runs):",
        *(f"                       {i}. {phase}" for i, phase in enumerate(phases, 1)),
        *(f"                       other: {' / '.join(p for p in seq if p not in phases) or '(fewer phases)'}"
          f" instead of {' / '.join(p for p in phases if p not in seq) or '-'}: {n} runs"
          for seq, n in sorted(phase_sets.items(), key=lambda kv: -kv[1]) if seq != phases),
        *(["                       The leakage phase is DC's default leakage optimisation towards",
           "                       max_leakage_power 0 (PWR-850); this flow does not switch it off."]
          if any(p.startswith("Leakage Power Optimization") for p in phases) else []),
        f"Clock                  one clock 'clk', setup uncertainty {info['clock_uncertainty_ns']} ns, "
        f"transition {info['clock_transition_ns']} ns, ideal network",
        f"I/O constraints        input and output delay {info['io_delay_fraction']} x period, "
        f"driving cell {info['driving_cell']}, output load {float(info['output_load_ff']):.3f} fF (4 x DFFX1_RVT/D)",
        f"Gate-equivalent unit   {info['unit_nand2']} = {info['unit_nand2_area_um2']} um2",
        "Sequential lib cells   " + library_sequential_cells(info["library"]),
        f"Python                 {platform.python_version()}, numpy {numpy.__version__}, matplotlib {matplotlib.__version__}",
        "",
        "dc_shell command of one run (the runner fills CONFIG, ARCH, LUT_BITS, N_ITER, UNROLL, PERIOD_NS",
        "per run, and HOLD_COEF or CONSTRAIN_INPUTS for a -hold0 or -inputs0 variant; RTL_ROOT is the",
        "campaign's snapshot of the RTL and of syn/dc_synth.tcl, the working directory the run directory):",
        "  " + scrub(" ".join(f"'{a}'" if " " in a or ";" in a else a for a in cmd)),
        "",
        "Campaign commands (from the repository root, after `source env.sh`; the job limit is the one",
        "recorded in campaigns.csv; `make synth` runs exactly these):",
        f"  python syn/run_synth.py sweep common hold inputs extension xinit --jobs {max(jobs.values() or [8])}",
        f"  python syn/run_synth.py netlists --jobs {max(jobs.values() or [8])}",
        "  python syn/check_xinit.py      (VCS: the xinit netlists from unknown and from defined register values)",
        "  python syn/parse_reports.py",
        "  python syn/check_synth.py",
        "  python syn/analyse_synth.py",
        "  python syn/plot_synth.py",
        "  python syn/write_readme.py",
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


def reference_rows(runs: dict[str, list[dict]], manifest: dict) -> list[dict]:
    """One run per configuration for the per-configuration tables and checks:
    every UNROLL = 1 row at the common clock (campaign common), the HOLD_COEF = 0
    variants at the common clock (campaign hold), and every UNROLL > 1 row at
    its achieved period (campaign extension), in manifest order."""
    order = config_order(manifest)
    common = runs["common"]
    period = common[0]["period_constraint_ns"] if common else None
    out = list(common)
    out += [r for r in runs["hold"] if r["period_constraint_ns"] == period]
    for a in achieved_clock(runs["extension"], manifest, roles=("arch-extension",)):
        if a["achieved_period_ns"] and a["unroll"] != 1:
            out += [r for r in runs["extension"]
                    if r["config"] == a["config"] and r["period_constraint_ns"] == a["achieved_period_ns"]]
    return sorted(out, key=lambda r: order[r["config"]])


def main() -> None:
    import run_synth  # noqa: E402
    manifest = load_manifest()
    order = config_order(manifest)
    runs = collect_runs(manifest)
    all_rows = []
    for campaign in ("common", "common-attempt", "sweep", "extension", "hold", "inputs", "xinit", "netlists"):
        all_rows += sorted(runs[campaign], key=lambda r: (order[r["config"]], constraint_ns(r)))
    if not all_rows:
        sys.exit("no finished runs under build/syn/ (run syn/run_synth.py first)")
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    scrub = scrubber()
    outputs = []

    def csv_out(name: str, rows: list[dict]) -> None:
        if rows:
            write_csv(RESULTS_DIR / name, rows)
            outputs.append(RESULTS_DIR / name)

    csv_out("synth_summary.csv", all_rows)
    csv_out("achieved_clock.csv", achieved_clock(runs["sweep"], manifest,
                                                 configs=run_synth.baseline_configs(manifest)))
    csv_out("achieved_clock_extension.csv", achieved_clock(runs["extension"], manifest, roles=("arch-extension",)))
    variants = [run_synth.config_row(n, manifest) for n in run_synth.HOLD_VARIANTS + run_synth.INPUTS_VARIANTS]
    csv_out("achieved_clock_ablation.csv", achieved_clock(runs["hold"] + runs["inputs"], manifest, configs=variants))
    reference = reference_rows(runs, manifest)
    if runs["common"]:
        common = sorted(runs["common"], key=lambda r: order[r["config"]])
        csv_out("cell_types.csv", cell_type_rows(reference))
        csv_out("messages.csv", message_rows(reference, scrub))
        period = common[0]["period_constraint_ns"]
        outputs += copy_raw_reports(common + [r for r in runs["hold"] if r["period_constraint_ns"] == period],
                                    manifest, scrub)
    info = all_rows[0]["_info"]
    csv_out("wire_load_models.csv", wire_load_rows(info["library"], info["wire_load_model"]))
    csv_out("rtl_sources.csv", rtl_source_rows())
    csv_out("flow_sources.csv", flow_source_rows())
    csv_out("netlists.csv", netlist_rows(runs))
    csv_out("campaigns.csv", campaign_rows())
    csv_out("xinit_check.csv", xinit_rows(scrub))
    (RESULTS_DIR / "flow_record.txt").write_text(flow_record(all_rows, scrub))
    outputs.append(RESULTS_DIR / "flow_record.txt")
    assert_clean(outputs)
    print(f"parsed {len(all_rows)} runs into {RESULTS_DIR.relative_to(REPO_ROOT)}/")


if __name__ == "__main__":
    main()
