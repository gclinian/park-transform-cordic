#!/usr/bin/env python3
"""Turn the place-and-route runs of park_core into CSV files and records.

Reads every run under build/pnr/<campaign>/<config>_<period>ps/ (written by
pnr/run_pnr.py: syn/ Design Compiler, icc/ IC Compiler, pt/ PrimeTime) and
writes, under results/pnr/:

  pnr_summary.csv        one row per run, every campaign, failed runs included
  achieved_clock.csv     per configuration: fastest closing ladder period, the
                         common period, the post-synthesis numbers of the
                         same configuration for comparison, and what fails one
                         ladder step below (stages, path class)
  sensitivity.csv        the common-period runs rerun with identical inputs
                         (campaign repeat) and with the implementation margin
                         1 ps off (perturb_*), against campaign ladder: how far
                         slack and area move for a change that should not matter
  run_times.csv          wall-clock seconds per stage and per IC Compiler step
  flow_record.txt        tool versions, settings and the exact commands
  raw/<campaign>/<run>/  scrubbed tool reports every CSV number is read from
  raw/<campaign>/syn/<run>/  the synthesis record of the placed netlist, with
                         its SHA-256 (netlist_sha256.txt; the netlist itself
                         stays in build/)
  placement/<run>.json.gz  placement extract (cells, pins, routing density)
                         of the runs the layout figures show (common period)

Stage of every number (column `stage` and README): post-synthesis columns
(prefix syn_) come from Design Compiler with the synthesis track's script;
every other timing number is post-route PrimeTime with IC Compiler's TLU+
extraction and a propagated clock (slow corner ss0p95v125c/Cmax: setup, hold,
design rules; fast corner ff1p16vn40c/Cmin: hold, columns hold_fast_*);
areas, wire lengths, routing DRCs and clock-tree statistics are IC Compiler's
post-route reports.  Columns starting with est_ are vectorless power
estimates.  Nothing is estimated by this script.

Campaigns retired with `run_pnr.py retire` (an earlier flow version) are
parsed like the others and judged by the current outcome rule; reports their
flow did not write leave the columns empty.
"""

from __future__ import annotations

import csv
import json
import math
import os
import platform
import re
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BUILD_DIR = REPO_ROOT / "build" / "pnr"
RESULTS_DIR = REPO_ROOT / "results" / "pnr"
MANIFEST = REPO_ROOT / "params" / "manifest.json"
sys.path.insert(0, str(REPO_ROOT / "syn"))
sys.path.insert(0, str(REPO_ROOT / "pnr"))

import parse_reports as synparse  # noqa: E402  (DC report parsers and the scrubber)
import layout  # noqa: E402

LAYERS = [f"M{i}" for i in range(1, 10)]
STAGES = ("syn", "icc", "pt", "power")
TIMING_STAGE = ("post-route STA (PrimeTime), parasitics extracted by IC Compiler from TLU+, propagated clock; "
                "setup, hold and design rules on ss0p95v125c with Cmax, hold also on ff1p16vn40c with Cmin "
                "(hold_fast_*)")
# Raw reports committed per run, by stage directory.
RAW_REPORTS = {
    "syn": ["area.rpt", "area_hier.rpt", "qor.rpt", "timing.rpt", "timing_reg2reg.rpt", "timing_in2reg.rpt",
            "constraints.rpt", "run_info.txt"],
    "icc": ["qor.rpt", "area.rpt", "area_hier.rpt", "design_physical.rpt", "route_drc.rpt",
            "pg_check.rpt", "lvs.rpt", "clock_tree.rpt", "power.rpt", "cell_table.txt",
            "run_info.txt"],
    "pt": ["global_timing.rpt", "timing_max.rpt", "timing_min.rpt", "clock_summary.rpt",
           "annotation.rpt", "timing_blocks.rpt", "constraints.rpt", "interconnect.rpt",
           "global_timing_fast.rpt", "timing_min_fast.rpt", "annotation_fast.rpt", "timing_groups.rpt",
           "run_info.txt"],
    # PrimePower on the routed netlist with the stream's switching activity (pnr/power_pnr.py)
    "power": ["power.rpt", "power_hier.rpt", "activity.rpt", "units.rpt", "licenses.rpt", "port_nets.rpt",
              "run_info.txt", "window.json"],
}
# Long reports of which only the summary at the end is committed.
# Block names of the synthesis parser -> the names used here (layout.block_of).
SYN_BLOCK_NAMES = {"u_dp": "datapath", "u_trig": "trig", "u_rom_a": "rom_a", "u_rom_b": "rom_b", "u_rot": "rotator",
                   "top": "top"}
RAW_TAIL_LINES = {"route_drc.rpt": 60, "pg_check.rpt": 12}
# verify_lvs: every summary line is committed (the per-layer area totals
# included), its one-line-per-shape error list only up to this many lines.
RAW_LVS_ERROR_LINES = 20
# The netlist itself is not committed; its SHA-256 (without Design Compiler's
# date line, as the synthesis track hashes netlists) is, in this file of the
# synthesis record, so that check 3c can compare it with results/synth.
NETLIST_HASH_FILE = "netlist_sha256.txt"


def read(path: Path) -> str:
    return path.read_text(errors="replace")


# ---------------------------------------------------------------------------
# Flow script versions (runner.json, scripts_sha256)
# ---------------------------------------------------------------------------
# The place-and-route track's own scripts, and the synthesis track's script,
# which a run's first stage runs unchanged.
PNR_SCRIPTS = ("pnr/icc_flow.tcl", "pnr/pt_signoff.tcl")
SYNTH_SCRIPT = "syn/dc_synth.tcl"


def committed_versions(rel: str) -> dict[str, str]:
    """SHA-256 -> commit (12 digits) of every committed version of a file,
    newest commit first (empty without git)."""
    import hashlib
    import subprocess
    try:
        revs = subprocess.run(["git", "-C", str(REPO_ROOT), "rev-list", "HEAD", "--", rel], check=True,
                              capture_output=True, text=True).stdout.split()
    except (OSError, subprocess.CalledProcessError):
        return {}
    out = {}
    for rev in revs:
        blob = subprocess.run(["git", "-C", str(REPO_ROOT), "show", f"{rev}:{rel}"], capture_output=True)
        if blob.returncode == 0:
            out.setdefault(hashlib.sha256(blob.stdout).hexdigest(), rev[:12])
    return out


def current_scripts() -> dict[str, str]:
    """SHA-256 of the flow scripts as they are in this checkout."""
    import hashlib
    return {rel: hashlib.sha256((REPO_ROOT / rel).read_bytes()).hexdigest()
            for rel in (*PNR_SCRIPTS, SYNTH_SCRIPT)}


def flow_script_status(scripts: dict[str, str], current: dict[str, str],
                       versions=committed_versions) -> tuple[list[str], dict[str, str]]:
    """How the scripts a run of a current (not retired) campaign recorded
    relate to the scripts of this checkout: (problems, earlier).

    The track's own scripts must be the current ones; otherwise the campaign
    is rerun or retired (run_pnr.py retire).  The synthesis script may be an
    earlier committed version: the synthesis track's committed results can
    predate the current script, as they can predate the current RTL, and a
    run has to synthesise what they describe (check_pnr.py compares the two).
    ``earlier`` maps such a script to the commit of its version.
    """
    problems, earlier = [], {}
    if set(scripts) != set(current):
        problems.append(f"records the scripts {sorted(scripts)}, not {sorted(current)}")
    for rel in PNR_SCRIPTS:
        if rel in scripts and scripts[rel] != current[rel]:
            problems.append(f"{rel} differs from the committed one, and the campaign is not retired")
    digest = scripts.get(SYNTH_SCRIPT)
    if digest is not None and digest != current[SYNTH_SCRIPT]:
        commit = versions(SYNTH_SCRIPT).get(digest)
        if commit is None:
            problems.append(f"{SYNTH_SCRIPT} with SHA-256 {digest[:12]}... is no committed version")
        else:
            earlier[SYNTH_SCRIPT] = commit
    return problems, earlier


def stage_done(stage_dir: Path) -> bool:
    info = stage_dir / "run_info.txt"
    return info.exists() and "status=done" in read(info)


def report(run_dir: Path, stage: str, name: str) -> Path:
    sub = "reports" if name.endswith(".rpt") else ""
    return run_dir / stage / sub / name


def _num(text: str, pattern: str, cast=float, flags=0):
    m = re.search(pattern, text, flags)
    if not m:
        raise ValueError(f"pattern not found: {pattern}")
    return cast(m.group(1))


# ---------------------------------------------------------------------------
# IC Compiler reports
# ---------------------------------------------------------------------------
def parse_physical(path: Path) -> dict:
    """report_design -physical: floorplan, utilisation, signal wiring per layer, vias."""
    t = read(path)
    core = re.search(r"Core Size:\s+width ([\d.]+), height ([\d.]+); area ([\d.]+)", t)
    chip = re.search(r"Chip Size:\s+width ([\d.]+), height ([\d.]+); area ([\d.]+)", t)
    sig = t.split("Signal Wiring Statistics:")[1]
    wl = {f"M{n}": float(v) for n, v in re.findall(r"metal(\d) Wire Length\(count\):\s+([\d.]+)", sig.split("====")[0])}
    total_wl = _num(sig, r"Total Wire Length\(count\):\s+([\d.]+)")
    vias = _num(sig, r"Total Number of Contacts:\s+(\d+)", int)
    assert abs(sum(wl.values()) - total_wl) < 0.05 * len(wl) + 0.01, "per-layer wire lengths do not add up"
    rings = t.split("Ring Wiring Statistics:")[1].split("Stripe Wiring Statistics:")[0]
    stripes = t.split("Stripe Wiring Statistics:")[1].split("User Wiring Statistics:")[0]
    followpin = t.split("PG follow-pin Wiring Statistics:")[1].split("Signal Wiring Statistics:")[0]

    def wiring(text):
        return {f"M{n}": (float(v), int(c)) for n, v, c in
                re.findall(r"metal(\d) Wire Length\(count\):\s+([\d.]+)\((\d+)\)", text)}

    return {
        "core_w": float(core.group(1)), "core_h": float(core.group(2)), "core_area": float(core.group(3)),
        "die_w": float(chip.group(1)), "die_h": float(chip.group(2)), "die_area": float(chip.group(3)),
        "std_cell_area": _num(t, r"Total Std Cell Area:\s+([\d.]+)"),
        "util_pct": _num(t, r"Std cells utilization:\s+([\d.]+)%"),
        "rows": _num(t, r"Number of Cell Rows:\s+(\d+)", int),
        "wl": wl, "wl_total": total_wl, "vias": vias,
        "ring": wiring(rings), "stripe": wiring(stripes), "followpin": wiring(followpin),
    }


def parse_route_drc(path: Path) -> dict:
    """verify_zrt_route: the final summary block."""
    t = read(path).split("Verify Summary:")[-1]
    antenna = re.search(r"Total number of antenna violations = (.+)", t).group(1).strip()
    return {
        "drc": _num(t, r"Total number of DRCs = (\d+)", int),
        "open_nets": _num(t, r"Total number of open nets = (\d+)", int),
        "antenna": antenna,
    }


def parse_pg_check(path: Path) -> dict:
    """verify_pg_nets: floating shapes and pins per power net."""
    t = read(path)
    out = {}
    for net, body in re.findall(r"Checking \[(\w+)\]:\n(.*?)(?=Checking \[|Checked \d+ nets)", t, re.S):
        shapes = re.search(r"There are (\d+) floating shapes", body)
        pins = re.search(r"There are (\d+) floating pins", body)
        out[net] = {"floating_shapes": int(shapes.group(1)) if shapes else 0,
                    "floating_pins": int(pins.group(1)) if pins else 0}
    if not out:
        raise ValueError(f"{path}: no power net checked")
    return out


_LVS_AREA = re.compile(r"^Total area error in layer (\d+) is (\d+)\.", re.M)


def parse_lvs(path: Path) -> dict:
    """verify_lvs: open and short nets, electrical-equivalence errors, and the
    minimum-area errors it reports per layer ('Total area error in layer N is
    M'; one 'ERROR : area' line per shape below the layer's minArea).  A report
    without the per-layer lines (an earlier, cut raw copy) gives area_errors
    None."""
    t = read(path)
    layers = {int(k): int(v) for k, v in _LVS_AREA.findall(t)}
    return {
        "open_nets": _num(t, r"Total OPEN Nets are (\d+)", int),
        "short_nets": _num(t, r"Total SHORT Nets are (\d+)", int) if "SHORT Nets" in t else 0,
        "eeq_errors": _num(t, r"Total Electrical Equivalent Error are (\d+)", int),
        "area_errors": sum(layers.values()) if layers else None,
        "area_error_layers": {k: v for k, v in sorted(layers.items()) if v},
    }


def parse_clock_tree(path: Path) -> dict:
    t = read(path)
    m = re.search(r"^(\S+)\s+(\d+)\s+(\d+)\s+(\d+)\s+([\d.]+)\s+([\d.]+)\s+(\d+)\s+([\d.]+)\s*$", t, re.M)
    return {"clock": m.group(1), "sinks": int(m.group(2)), "ct_buffers": int(m.group(3)),
            "clk_cells": int(m.group(4)), "skew": float(m.group(5)), "longest_path": float(m.group(6)),
            "drc": int(m.group(7)), "buffer_area": float(m.group(8))}


def parse_icc_qor(path: Path) -> dict:
    t = read(path)
    return {
        "setup_wns": _num(t, r"Critical Path Slack:\s+(-?[\d.]+)"),
        "setup_tns": _num(t, r"Total Negative Slack:\s+(-?[\d.]+)"),
        "hold_wns": _num(t, r"Worst Hold Violation:\s+(-?[\d.]+)"),
        "cell_area": _num(t, r"Cell Area:\s+([\d.]+)"),
        "leaf_cells": _num(t, r"Leaf Cell Count:\s+(\d+)", int),
        "seq_cells": _num(t, r"Sequential Cell Count:\s+(\d+)", int),
        "bufinv_cells": _num(t, r"Buf/Inv Cell Count:\s+(\d+)", int),
        "ct_bufinv_cells": _num(t, r"CT Buf/Inv Cell Count:\s+(\d+)", int),
        "bufinv_area": _num(t, r"Buf/Inv Area:\s+([\d.]+)"),
        "seq_area": _num(t, r"Noncombinational Area:\s+([\d.]+)"),
        "drc_nets": _num(t, r"Nets With Violations:\s+(\d+)", int),
    }


_POWER_UW = {"pW": 1e-6, "nW": 1e-3, "uW": 1.0, "mW": 1e3, "W": 1e6}


def parse_power(path: Path) -> dict:
    t = read(path)

    def value(label):
        m = re.search(re.escape(label) + r"\s*=\s*([\d.e+-]+)\s*(pW|nW|uW|mW|W)\b", t)
        return float(m.group(1)) * _POWER_UW[m.group(2)]

    dyn, leak = value("Total Dynamic Power"), value("Cell Leakage Power")
    clock = re.search(r"^clock_network\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)", t, re.M)
    return {"dynamic_uw": dyn, "leakage_uw": leak, "total_uw": dyn + leak,
            "clock_network_uw": float(clock.group(4)),
            "toggle_rate": _num(t, r"power_default_toggle_rate\s*=\s*([\d.]+)"),
            "static_probability": _num(t, r"power_default_static_probability\s*=\s*([\d.]+)")}


# Library cells whose function is a buffer or an inverter (same rule as the
# synthesis track, syn/parse_reports.py), and tie-off cells.
BUF_INV_CELL = synparse.BUF_INV_CELL
TIE_CELL = re.compile(r"^TIE[HL]")


def cell_class(ref: str, sequential: bool) -> str:
    if sequential:
        return "seq"
    if BUF_INV_CELL.match(ref):
        return "bufinv"
    if TIE_CELL.match(ref):
        return "tie"
    return "comb"


def parse_cell_table(path: Path) -> dict:
    """cell_table.txt written by icc_flow.tcl.

    One line per standard cell (name, reference, area, sequential flag,
    clock-tree flag) and one '#physical_only' line per filler reference.
    Returns the cells with their category (block, or 'clock' for clock-tree
    cells) and class, and the physical-only totals.
    """
    import gzip
    opener = gzip.open if str(path).endswith(".gz") else open
    cells, fillers = [], {}
    with opener(path, "rt") as fh:
        for line in fh:
            if line.startswith("#physical_only"):
                _, ref, count, area = line.split()
                fillers[ref] = (int(count), float(area))
                continue
            if line.startswith("#") or not line.strip():
                continue
            name, ref, area, seq, clock = line.split()
            category = "clock" if clock == "1" else layout.block_of(name)
            cells.append({"name": name, "ref": ref, "area": float(area), "category": category,
                          "class": cell_class(ref, seq == "1"), "hier": layout.block_of(name)})
    return {"cells": cells, "fillers": fillers}


def cell_table_path(run_dir: Path) -> Path:
    plain = run_dir / "icc" / "cell_table.txt"
    return plain if plain.exists() else plain.with_name("cell_table.txt.gz")


def cell_totals(table: dict) -> dict:
    """(category, class) -> [count, area]; fillers under ('filler', 'filler')."""
    out: dict = defaultdict(lambda: [0, 0.0])
    for c in table["cells"]:
        entry = out[(c["category"], c["class"])]
        entry[0] += 1
        entry[1] += c["area"]
    for ref, (count, area) in table["fillers"].items():
        out[("filler", "filler")][0] += count
        out[("filler", "filler")][1] += area
    return {k: tuple(v) for k, v in out.items()}


# ---------------------------------------------------------------------------
# PrimeTime reports
# ---------------------------------------------------------------------------
def parse_pt_global(path: Path, kinds=("setup", "hold")) -> dict:
    t = read(path)
    out = {}
    for kind, label in (("setup", "Setup violations"), ("hold", "Hold violations")):
        if kind not in kinds:
            continue
        if f"No {kind} violations found" in t:
            out[kind] = {"wns": 0.0, "tns": 0.0, "num": 0}
            continue
        block = t.split(label)[1]
        out[kind] = {
            "wns": _num(block, r"^WNS\s+(-?[\d.]+)", flags=re.M),
            "tns": _num(block, r"^TNS\s+(-?[\d.]+)", flags=re.M),
            "num": _num(block, r"^NUM\s+(\d+)", int, flags=re.M),
        }
    return out


_PT_POINT = re.compile(r"^\s{2}(\S+) \((\S+)\)\s+(.*)$")


def parse_pt_path(text: str) -> dict:
    """Worst path of a PrimeTime report_timing -path_type full_clock_expanded
    -input_pins -nets report.

    Launch clock latency = arrival at the startpoint's clock pin; the data path
    runs from there to the endpoint.  Net delay = sum of the increments at cell
    input pins after the launch clock pin (and at an output port), i.e. the RC
    delay of the wires; cell delay = data path delay - net delay.  Data path
    delay is split per block by the instance path of each point.
    """
    if "Startpoint: " not in text:
        raise ValueError("no timing path in report")
    first = text.split("  Startpoint: ")[1]
    start = first.split()[0]
    end = re.search(r"Endpoint: (\S+)", first).group(1)
    slack_m = re.search(r"slack \((MET|VIOLATED)[^)]*\)\s+(-?[\d.]+)", first)
    arrival = float(re.search(r"data arrival time\s+(-?[\d.]+)", first).group(1))
    launch, capture = first.split("data arrival time", 1)
    # Start and end points are cell instances (their pins are <instance>/<pin>)
    # or top-level ports.  Capture clock latency: arrival at the endpoint's
    # clock pin in the required-time part, minus the capture edge.
    capture_latency = None
    end_is_port = " port" in first.split("Endpoint:")[1].split("Path Group")[0]
    start_is_port = " port" in first.split("Endpoint:")[0]
    if not end_is_port:
        end_inst = end
        for line in capture.splitlines():
            m = _PT_POINT.match(line)
            if m and m.group(1).rsplit("/", 1)[0] == end_inst:
                nums = re.findall(r"-?\d+\.\d+", m.group(3))
                capture_latency = float(nums[-1])
                break
        # the capture clock edge (one period) is included in that arrival
        edge = float(re.search(r"clock \S+ \((?:rise|fall) edge\)\s+(-?[\d.]+)", capture).group(1))
        capture_latency -= edge
    start_inst = None if start_is_port else start
    points = []
    for line in launch.splitlines():
        m = _PT_POINT.match(line)
        if not m or m.group(2) == "net":
            continue
        nums = re.findall(r"-?\d+\.\d+", m.group(3))
        points.append((m.group(1), m.group(2), [float(v) for v in nums]))
    # launch clock latency: path value at the startpoint's clock pin (0 for an input port)
    launch_latency = 0.0
    data_start = 0
    for k, (pin, ref, nums) in enumerate(points):
        inst = pin.rsplit("/", 1)[0] if "/" in pin else None
        if start_inst and inst == start_inst:
            launch_latency = nums[-1]
            data_start = k
            break
        if pin == start:          # input port startpoint
            data_start = k
            launch_latency = 0.0
            break
    net_delay = 0.0
    per_block: dict[str, float] = defaultdict(float)
    previous = points[data_start][2][-1]
    prev_inst = None
    for k in range(data_start, len(points)):
        pin, ref, nums = points[k]
        inst = pin.rsplit("/", 1)[0] if "/" in pin else None
        step = nums[-1] - previous
        previous = nums[-1]
        if k == data_start:
            prev_inst = inst
            continue
        if ref in ("in", "out", "inout"):
            block = "port"
            if ref == "out":
                net_delay += step
        else:
            block = layout.block_of(pin)
            if inst != prev_inst:     # first pin of a cell on the path is its input pin
                net_delay += step
        per_block[block] += step
        prev_inst = inst
    assert abs(previous - arrival) < 1e-6, "path steps do not end at the data arrival time"
    data_path = arrival - launch_latency
    logic = {k: v for k, v in per_block.items() if k != "port"}
    crit_block = max(logic, key=logic.get) if logic else "port"
    return {
        "start": start, "end": end, "met": slack_m.group(1) == "MET", "slack": float(slack_m.group(2)),
        "arrival": arrival, "launch_latency": launch_latency, "capture_latency": capture_latency,
        "data_path": data_path, "net_delay": net_delay, "crit_block": crit_block,
        "crit_block_delay": logic.get(crit_block, 0.0), "per_block": dict(per_block),
    }


def parse_pt_blocks(path: Path) -> dict[str, dict]:
    parts = re.split(r"^BLOCK (\S+): .*$", read(path), flags=re.M)
    out = {}
    for name, body in zip(parts[1::2], parts[2::2]):
        if "Startpoint: " in body:
            out[name] = parse_pt_path(body)
    return out


def parse_pt_groups(path: Path) -> dict[str, dict | None]:
    """timing_groups.rpt of pt_signoff.tcl: worst setup path per path group
    (reg2reg, in2reg, reg2out); None where the group has no constrained path."""
    parts = re.split(r"^GROUP (\w+): .*$", read(path), flags=re.M)
    return {name: (parse_pt_path(body) if "Startpoint: " in body else None)
            for name, body in zip(parts[1::2], parts[2::2])}


_PT_DRV = {"max_capacitance": "max_cap", "max_transition": "max_tran"}


def parse_pt_constraints(path: Path) -> dict:
    """report_constraint -all_violators: violating rows per section.

    Returns {section: [(object, slack), ...]} with the section names as PT
    prints them (max_delay/setup, min_delay/hold, max_capacitance,
    max_transition, ...).
    """
    out: dict[str, list] = {}
    section = None
    for line in read(path).splitlines():
        head = re.match(r"^   ([a-z_]+(?:/[a-z_]+)?)(?: \(.*\))?\s*$", line)
        if head:
            section = head.group(1)
            out.setdefault(section, [])
            continue
        m = re.match(r"^\s+(\S+)\s+.*?(-?\d+\.\d+)\s+\(VIOLATED\)", line)
        if m and section:
            out[section].append((m.group(1), float(m.group(2))))
    return out


def pt_drv_counts(path: Path) -> dict:
    """Design-rule violations of PrimeTime's report_constraint (slow corner, library limits)."""
    sections = parse_pt_constraints(path)
    timing = {"max_delay/setup", "min_delay/hold"}
    out = {}
    for name, short in _PT_DRV.items():
        rows = sections.get(name, [])
        out[f"{short}_violations"] = len(rows)
        out[f"{short}_worst"] = min((s for _, s in rows), default=None)
    out["other_violations"] = sum(len(v) for k, v in sections.items() if k not in timing and k not in _PT_DRV)
    out["other_sections"] = sorted(k for k, v in sections.items() if v and k not in timing and k not in _PT_DRV)
    return out


def parse_pt_clock_summary(path: Path) -> dict:
    t = read(path)

    def value(label):
        block = t.split(label)[1]
        return float(re.search(r"(-?\d+\.\d+)", block).group(1))

    return {
        "max_latency": value("Maximum setup launch latency:"),
        "min_latency": value("Minimum setup capture latency:"),
        "setup_skew": value("Maximum setup skew:"),
        "hold_skew": value("Maximum hold skew:"),
        "max_transition": value("Maximum active transition:"),
    }


def parse_pt_annotation(path: Path) -> dict:
    t = read(path)
    rows = {}
    section = None
    for line in t.splitlines():
        if line.startswith("Internal nets"):
            section = "internal"
        elif line.startswith("Boundary/port nets"):
            section = "boundary"
        m = re.match(r"\s+- (Pin to pin|Driverless|Loadless) nets\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*(\d+)", line)
        if m and section:
            rows[(section, m.group(1))] = [int(v) for v in m.groups()[1:]]
    pin_to_pin_unannotated = rows[("internal", "Pin to pin")][4] + rows[("boundary", "Pin to pin")][4]
    total = re.search(r"^\s+\|\s*(\d+)\s*\|\s*\d+\s*\|\s*\d+\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*$", t, re.M)
    return {"pin_to_pin_unannotated": pin_to_pin_unannotated,
            "nets": int(total.group(1)), "rc_networks": int(total.group(2)),
            "not_annotated": int(total.group(3))}


# ---------------------------------------------------------------------------
# PrimePower reports (pnr/pt_power.tcl, run by pnr/power_pnr.py)
# ---------------------------------------------------------------------------
POWER_GROUPS = ("clock_network", "register", "combinational", "sequential", "memory", "io_pad", "black_box")
# report_power prints watts (the library units of units.rpt are 1e-6 W internal, 1e-12 W leakage;
# the totals below, ~1e-3, are only consistent with watts); every value here is converted to uW.
_W_TO_UW = 1e6
POWER_STAGE = ("post-route power analysis (PrimePower, averaged mode): switching activity (SAIF) of the "
               "SDF-annotated gate-level simulation of the routed netlist (slow-corner delays), IC Compiler's "
               "Cmax parasitics, NLDM slow corner ss0p95v125c, propagated clock tree; a tool estimate of the "
               "layout's power for this stimulus, not a silicon measurement")


def parse_pt_power(path: Path) -> dict:
    """report_power (averaged): internal, switching, leakage and total power,
    and the four columns of every power group, in uW."""
    t = read(path)

    def value(label):
        return float(re.search(re.escape(label) + r"\s*=\s*([-\d.e+]+)", t).group(1)) * _W_TO_UW

    groups = {}
    for m in re.finditer(r"^(" + "|".join(POWER_GROUPS) + r")\s+([-\d.e+]+)\s+([-\d.e+]+)\s+([-\d.e+]+)\s+"
                         r"([-\d.e+]+)", t, re.M):
        groups[m.group(1)] = dict(zip(("internal_uw", "switching_uw", "leakage_uw", "total_uw"),
                                      (float(v) * _W_TO_UW for v in m.groups()[1:])))
    out = {"internal_uw": value("Cell Internal Power"), "switching_uw": value("Net Switching Power"),
           "leakage_uw": value("Cell Leakage Power"), "total_uw": value("Total Power"), "groups": groups}
    if set(groups) != set(POWER_GROUPS):
        raise ValueError(f"{path}: power groups {sorted(groups)}")
    parts = out["internal_uw"] + out["switching_uw"] + out["leakage_uw"]
    if abs(parts - out["total_uw"]) > 1e-3 * out["total_uw"]:
        raise ValueError(f"{path}: internal + switching + leakage {parts} != total {out['total_uw']}")
    if abs(sum(g["total_uw"] for g in groups.values()) - out["total_uw"]) > 2e-3 * out["total_uw"]:
        raise ValueError(f"{path}: the power groups do not add up to the total")
    return out


def parse_pt_power_hier(path: Path) -> dict[str, float]:
    """report_power -hierarchy -levels 1: total power (uW) of the top design
    (key 'park_core') and of each child instance."""
    rows = {}
    for m in re.finditer(r"^(\s*)(\S+)(?: \(\S+\))?\s+([-\d.e+]+)\s+([-\d.e+]+)\s+([-\d.e+]+)\s+([-\d.e+]+)"
                         r"\s+([\d.]+)\s*$", read(path), re.M):
        rows[m.group(2)] = float(m.group(6)) * _W_TO_UW
    if "park_core" not in rows:
        raise ValueError(f"{path}: no park_core row")
    return rows


def parse_pt_activity(path: Path) -> dict:
    """report_switching_activity: nets annotated from the SAIF, and not annotated."""
    t = read(path).split("Static Probability Overview")[0]
    m = re.search(r"^ Nets\s+(\d+)\(([\d.]+)%\)(.*)$", t, re.M)
    if not m:
        raise ValueError(f"{path}: no Nets row")
    counts = [int(v) for v in re.findall(r"(\d+)\([\d.]+%\)", m.group(3))]
    total = int(m.group(3).split()[-1])
    return {"from_file": int(m.group(1)), "not_annotated": counts[-1], "total": total}


def parse_port_nets(path: Path) -> list[dict]:
    """port_nets.rpt (pnr/pt_power.tcl): every net driven by an input port,
    with its extracted capacitance (fF, Cmax), its toggle rate from the SAIF
    (toggles per ns) and the switching power PrimePower gives it (W)."""
    out = []
    for line in read(path).splitlines():
        if line.startswith("#") or not line.strip():
            continue
        name, cap, rate, power = line.split()
        out.append({"net": name, "cap_ff": float(cap), "toggle_rate_per_ns": float(rate),
                    "switching_w": float(power)})
    if not out:
        raise ValueError(f"{path}: no port-driven net")
    return out


def excluded_net_power_uw(net: dict, v2: float) -> float:
    """Switching power (uW) of one net by PrimePower's own rule for the nets it
    does charge, 0.5 x C x V^2 x toggle rate, with V^2 the factor PrimePower
    applied to the cell-driven nets of the same run (switching_v2_factor)."""
    return 0.5 * net["cap_ff"] * 1e-15 * v2 * net["toggle_rate_per_ns"] * 1e9 * _W_TO_UW


def power_row(run_dir: Path, campaign: str, summary_row: dict | None = None) -> dict | None:
    """power.csv row of one run (None without a finished power stage)."""
    pdir = run_dir / "power"
    if not stage_done(pdir):
        return None
    rec = json.loads(read(pdir / "window.json"))
    info = synparse.parse_kv(pdir / "run_info.txt")
    power = parse_pt_power(report(run_dir, "power", "power.rpt"))
    hier = parse_pt_power_hier(report(run_dir, "power", "power_hier.rpt"))
    act = parse_pt_activity(report(run_dir, "power", "activity.rpt"))
    win = rec["window"]
    period = float(info["clock_period_ns"])
    if abs(period - float(rec["period_ns"])) > 1e-9:
        raise ValueError(f"{run_dir}: PrimePower clock {period} ns, run {rec['period_ns']} ns")
    per = period * win["ii"] / 1000          # uW x ns -> pJ, per transform
    blocks = {"datapath": 0.0, "trig": 0.0, "rotator": 0.0}
    for inst, uw in hier.items():
        if inst == "park_core":
            continue
        cat = layout.block_of(inst + "/x")
        if cat not in blocks:
            raise ValueError(f"{run_dir}: power of an unexpected instance {inst}")
        blocks[cat] += uw
    top = hier["park_core"] - sum(blocks.values())
    g = power["groups"]
    dyn = power["internal_uw"] + power["switching_uw"]
    row = {
        "campaign": campaign, "config": rec["config"], "period_constraint_ns": rec["period_ns"],
        "stage": POWER_STAGE, "stimulus": rec["stimulus"], "sdf_corner": rec["sdf_corner"],
        "ii": win["ii"], "latency": win["latency"],
        "window_first_edge": win["first_edge"], "window_stop_edge": win["stop_edge"],
        "window_cycles": win["cycles"], "window_transforms": win["transforms"],
        "stream_accepted": rec["accepted"], "stream_delivered": rec["delivered"],
        "stream_mismatches": rec["mismatches"], "stream_lost": rec["lost"], "stream_stale": rec["stale"],
        "stream_ok": "yes" if rec["stream_ok"] else "no",
        "saif_run_events_equal": "yes" if rec["saif_run_events_equal"] else "no",
        "sdf_annotated": rec["sdf_annotated"],
        "timing_check_violations": rec.get("timing_check_violations", ""),
        "saif_nets_annotated": act["from_file"], "saif_nets_not_annotated": act["not_annotated"],
        "nets": act["total"],
        "power_total_uw": f"{power['total_uw']:.1f}",
        "power_internal_uw": f"{power['internal_uw']:.1f}",
        "power_switching_uw": f"{power['switching_uw']:.1f}",
        "power_dynamic_uw": f"{dyn:.1f}",
        "power_leakage_uw": f"{power['leakage_uw']:.1f}",
        "power_clock_network_uw": f"{g['clock_network']['total_uw']:.1f}",
        "power_register_uw": f"{g['register']['total_uw']:.1f}",
        "power_combinational_uw": f"{g['combinational']['total_uw']:.1f}",
        # report_power -hierarchy prints three significant digits whatever -significant_digits says
        "power_datapath_uw": f"{blocks['datapath']:.0f}" if blocks["datapath"] else "",
        "power_trig_engine_uw": f"{blocks['trig']:.0f}" if blocks["trig"] else "",
        "power_rotator_uw": f"{blocks['rotator']:.0f}" if blocks["rotator"] else "",
        "power_top_level_uw": f"{top:.0f}",
        "energy_per_transform_pj": f"{power['total_uw'] * per:.2f}",
        "dynamic_energy_per_transform_pj": f"{dyn * per:.2f}",
        "leakage_energy_per_transform_pj": f"{power['leakage_uw'] * per:.2f}",
        "clock_network_energy_per_transform_pj": f"{g['clock_network']['total_uw'] * per:.2f}",
        "datapath_energy_per_transform_pj": f"{blocks['datapath'] * per:.1f}" if blocks["datapath"] else "",
        "est_vectorless_total_uw": (summary_row or {}).get("est_power_total_uw", ""),
        "pt_version": info["pt_version"], "library": info["library"],
        "license": " ".join(rec.get("licenses_checked_out", [])),
        "simulation_wall_s": rec["simulation_wall_s"], "pt_wall_s": rec["pt_wall_s"],
    }
    # Nets driven by input ports carry no switching power in PrimePower's
    # totals (it charges a net to its driving cell, and these have none in the
    # block: the clock port is an ideal source).  What they would add, by
    # PrimePower's own rule, is an estimate outside every number above.
    nets_path = report(run_dir, "power", "port_nets.rpt")
    if nets_path.exists() and "switching_v2_factor" in info:
        nets = parse_port_nets(nets_path)
        v2 = float(info["switching_v2_factor"])
        spread = (float(info["switching_v2_factor_max"]) - float(info["switching_v2_factor_min"])) / v2
        if spread > 1e-4:
            raise ValueError(f"{run_dir}: PrimePower's switching factor varies by {spread:.1e} between nets")
        if any(n["switching_w"] for n in nets):
            raise ValueError(f"{run_dir}: PrimePower charged switching power to a port-driven net")
        root = next((n for n in nets if n["net"] == info.get("clock_root_net")), None)
        if root is None:
            raise ValueError(f"{run_dir}: the clock root net is not among the port-driven nets")
        clock_uw = excluded_net_power_uw(root, v2)
        data_uw = sum(excluded_net_power_uw(n, v2) for n in nets if n is not root)
        row.update({
            "clock_port_driving_cell": info.get("clock_port_driving_cell") or "none (ideal source)",
            "clock_root_net_cap_ff": f"{root['cap_ff']:.1f}",
            "clock_root_toggle_rate_per_ns": f"{root['toggle_rate_per_ns']:.4f}",
            "switching_v2_factor": f"{v2:.4f}",
            "est_excluded_clock_root_uw": f"{clock_uw:.1f}",
            "est_excluded_data_input_nets_uw": f"{data_uw:.1f}",
            "est_excluded_share_pct": f"{100 * (clock_uw + data_uw) / power['total_uw']:.1f}",
            "est_excluded_clock_root_energy_per_transform_pj": f"{clock_uw * per:.2f}",
        })
    return row


# ---------------------------------------------------------------------------
# One run
# ---------------------------------------------------------------------------
def load_runner(run_dir: Path) -> dict:
    path = run_dir / "runner.json"
    return json.loads(read(path)) if path.exists() else {}


def syn_dir_for(run_dir: Path) -> Path:
    """The synthesis run whose netlist a layout run used (runner.json 'syn_run')."""
    runner = load_runner(run_dir)
    return run_dir.parent / runner["syn_run"] if runner.get("syn_run") else run_dir / "syn"


def parse_sdc(path: Path) -> dict:
    t = read(path)
    m = re.search(r"create_clock \[get_ports clk\]\s+-period (\S+)", t)
    io = {float(v) for v in re.findall(r"^set_(?:input|output)_delay -clock clk\s+(\S+)", t, re.M)}
    if len(io) != 1:
        raise ValueError(f"{path}: I/O delays {sorted(io)}")
    return {"period_ns": float(m.group(1)), "io_delay_ns": io.pop()}


def run_outcome(run_dir: Path) -> dict:
    """met / not met of one run and why.  A run closes when PrimeTime shows no
    negative setup or hold slack on the slow corner and no negative hold slack
    on the fast corner (full precision, run_info.txt), PrimeTime reports no
    design-rule violation (max capacitance, max transition, library limits),
    the router reports no DRC violation and no open net, the power nets have
    no floating shape or pin and verify_lvs finds no open, no short and no
    shape below a layer's minimum area."""
    if not stage_done(syn_dir_for(run_dir)):
        return {"met": False, "outcome": "failed (syn)", "reason": f"synthesis {syn_dir_for(run_dir).name} did not finish"}
    for stage in ("icc", "pt"):
        if not stage_done(run_dir / stage):
            runner = load_runner(run_dir)
            st = next((s for s in runner.get("stages", []) if s["stage"] == stage), {})
            reason = (f"{stage} stopped at its {st['timeout_s']} s time limit (run_pnr.py STAGE_TIMEOUT_S)"
                      if st.get("status") == "timeout" else
                      f"{stage} did not finish" + (f" (exit {st['exit']})" if "exit" in st else ""))
            return {"met": False, "outcome": f"failed ({stage})", "reason": reason}
    pt = synparse.parse_kv(run_dir / "pt" / "run_info.txt")
    setup, hold = float(pt["setup_wns_ns"]), float(pt["hold_wns_ns"])
    hold_fast = float(pt["hold_fast_wns_ns"]) if "hold_fast_wns_ns" in pt else None
    drv = pt_drv_counts(report(run_dir, "pt", "constraints.rpt"))
    drc = parse_route_drc(report(run_dir, "icc", "route_drc.rpt"))
    pg = parse_pg_check(report(run_dir, "icc", "pg_check.rpt"))
    lvs = parse_lvs(report(run_dir, "icc", "lvs.rpt"))
    problems = []
    if setup < 0:
        problems.append(f"setup slack {setup:.6f} ns")
    if hold < 0:
        problems.append(f"hold slack {hold:.6f} ns (slow corner)")
    if hold_fast is None:
        problems.append("fast-corner hold not analysed (flow without it)")
    elif hold_fast < 0:
        problems.append(f"hold slack {hold_fast:.6f} ns (fast corner)")
    if drv["max_cap_violations"]:
        problems.append(f"{drv['max_cap_violations']} max capacitance violations in PrimeTime "
                        f"(worst {drv['max_cap_worst']:.3f} fF)")
    if drv["max_tran_violations"]:
        problems.append(f"{drv['max_tran_violations']} max transition violations in PrimeTime "
                        f"(worst {drv['max_tran_worst']:.3f} ns)")
    if drv["other_violations"]:
        problems.append(f"{drv['other_violations']} other PrimeTime violations ({', '.join(drv['other_sections'])})")
    if drc["drc"]:
        problems.append(f"{drc['drc']} routing DRC violations")
    if drc["open_nets"]:
        problems.append(f"{drc['open_nets']} open nets")
    floating = sum(v["floating_shapes"] + v["floating_pins"] for v in pg.values())
    if floating:
        problems.append(f"{floating} floating power shapes/pins")
    if lvs["open_nets"] or lvs["short_nets"]:
        problems.append(f"verify_lvs: {lvs['open_nets']} open, {lvs['short_nets']} short nets")
    if lvs["area_errors"] is None:
        problems.append("verify_lvs: no per-layer area check in the report")
    elif lvs["area_errors"]:
        problems.append(f"verify_lvs: {lvs['area_errors']} minimum-area errors (layers "
                        + ", ".join(f"{k}: {v}" for k, v in lvs["area_error_layers"].items()) + ")")
    if not problems:
        return {"met": True, "outcome": "met", "reason": "setup, hold on both corners, design rules, routing DRC, opens, power nets and LVS clean"}
    kind = ("setup violated" if setup < 0
            else "hold violated" if hold < 0 or (hold_fast is not None and hold_fast < 0)
            else "design rules (PrimeTime)" if drv["max_cap_violations"] or drv["max_tran_violations"]
            or drv["other_violations"]
            else "routing DRC" if drc["drc"] or drc["open_nets"]
            else "power/LVS" if floating or lvs["open_nets"] or lvs["short_nets"] or lvs["area_errors"] is None
            or lvs["area_errors"]
            else "fast-corner hold not analysed")
    return {"met": False, "outcome": kind, "reason": "; ".join(problems)}


ICC_PROGRESS_FILE = "progress.txt"


def icc_progress_text(log_text: str) -> str:
    """The lines of an IC Compiler log that say how far an unfinished run
    got: the flow steps begun and ended, and the total routing violations
    after each detail-route iteration."""
    out = []
    for line in log_text.splitlines():
        if line.startswith("PARK-STEP:") or line.startswith("Start DR iteration"):
            out.append(line.strip())
        elif "TOTAL VIOLATIONS =" in line:
            out.append("TOTAL VIOLATIONS = " + line.split("=")[-1].strip())
    return "\n".join(out) + "\n"


def icc_progress(run_dir: Path) -> dict | None:
    """last_step, and from the route step on: dr_iterations, violations_last
    and violations_min of an IC Compiler run, from icc/progress.txt
    (committed under raw/) or, in build/, from its log; None when neither
    exists."""
    path = run_dir / "icc" / ICC_PROGRESS_FILE
    if path.exists():
        text = read(path)
    elif (run_dir / "icc" / "icc.log").exists():
        text = icc_progress_text(read(run_dir / "icc" / "icc.log"))
    else:
        return None
    lines = text.splitlines()
    begun = [ln.split("begin ", 1)[1] for ln in lines if ln.startswith("PARK-STEP: begin")]
    # signal routing starts with the route step; earlier totals are the clock nets' (step cts)
    start = next((i for i, ln in enumerate(lines) if ln == "PARK-STEP: begin route"), len(lines))
    totals = [int(ln.split("=")[1]) for ln in lines[start:] if ln.startswith("TOTAL VIOLATIONS")]
    return {"last_step": begun[-1] if begun else "", "text": text,
            "dr_iterations": sum(1 for ln in lines[start:] if ln.startswith("Start DR iteration")),
            "violations_first": totals[0] if totals else "",
            "violations_last": totals[-1] if totals else "", "violations_min": min(totals) if totals else ""}


def failing_stage_columns(path: Path) -> tuple[str, str]:
    """Setup-violating endpoints of a report_constraint -all_violators report
    (Design Compiler's or PrimeTime's), grouped by pipeline stage with the
    synthesis track's classification (syn/parse_reports.py STAGES):
    ('mult:-0.064 dp_sum:-0.006', 'mult'), i.e. every failing stage with its
    worst slack, worst first, and the stages within the synthesis track's
    tie threshold (TIE_NS, 5 ps) of the worst, joined by '='.  Both are empty
    when no setup path fails or the report is missing."""
    if not path.exists():
        return "", ""
    slacks = synparse.stage_slacks(synparse.parse_setup_violators(path))
    return synparse.stages_text(slacks), "=".join(synparse.tied_worst(slacks))


def syn_netlist_sha256(syn_dir: Path) -> str:
    """SHA-256 of the placed netlist without its date line: from the netlist
    under build/, or from the hash committed beside the synthesis record."""
    netlist = syn_dir / "park_core.v"
    if netlist.exists():
        return synparse.netlist_sha256(netlist)
    recorded = syn_dir / NETLIST_HASH_FILE
    return read(recorded).strip() if recorded.exists() else ""


def fmt(value, digits=3) -> str:
    if value is None or value == "":
        return ""
    text = f"{value:.{digits}f}"
    return "0." + "0" * digits if text == "-0." + "0" * digits and value > -0.5 * 10 ** -digits else text


def slack_str(value: float, met: bool) -> str:
    """3-decimal slack; a violation smaller than 0.5 ps keeps its minus sign."""
    text = f"{value:.3f}"
    if not met and not text.startswith("-"):
        text = "-" + text
    if met and text == "-0.000":
        text = "0.000"
    return text


def summarize(run_dir: Path, campaign: str, manifest: dict) -> dict:
    runner = load_runner(run_dir)
    cfg = runner.get("config", {})
    period_ps = int(run_dir.name.rsplit("_", 1)[1][:-2])
    name = run_dir.name.rsplit("_", 1)[0]
    outcome = run_outcome(run_dir)
    stage_wall = {s["stage"]: s["wall_s"] for s in runner.get("stages", [])}
    syn_record = syn_dir_for(run_dir) / "syn_runner.json"
    if syn_record.exists():
        stage_wall["syn"] = json.loads(read(syn_record))["stage"]["wall_s"]
    camp_record = run_dir.parent / "campaign.json"
    retired_from = json.loads(read(camp_record)).get("retired", {}) if camp_record.exists() else {}
    row = {
        "campaign": campaign,
        "flow": f"retired (earlier flow; was campaign {retired_from['original_campaign']})" if retired_from else "current",
        "config": name, "arch": cfg.get("arch", ""),
        "lut_bits": cfg.get("lut_bits", "") if cfg.get("arch") == "lut" else "",
        "n_iter": cfg.get("n_iter", "") if cfg.get("arch") != "lut" else "",
        "role": cfg.get("role", ""),
        "period_constraint_ns": f"{period_ps / 1000:.3f}",
        "freq_constraint_mhz": f"{1e6 / period_ps:.1f}",
        "outcome": outcome["outcome"], "met": "yes" if outcome["met"] else "no",
        "outcome_reason": outcome["reason"],
        "stage": TIMING_STAGE,
    }
    # Post-synthesis numbers of the netlist this run placed (synthesis track's parsers).
    syn_dir = syn_dir_for(run_dir)
    sdc = parse_sdc(run_dir / "constraints.sdc") if (run_dir / "constraints.sdc").exists() else None
    if sdc:
        assert abs(sdc["period_ns"] - period_ps / 1000) < 1e-9, f"{run_dir}: SDC period {sdc['period_ns']}"
    row.update({"syn_run": f"{syn_dir.parent.name}/{syn_dir.name}",
                "sdc_io_delay_ns": f"{sdc['io_delay_ns']:g}" if sdc else ""})
    # columns added after the first version of this file, appended at the end of a row
    added: dict = {}
    # added with the comparison against results/synth on the final RTL: the
    # placed netlist's hash and the stages that fail setup, after synthesis
    # (Design Compiler) and after layout (PrimeTime, slow corner)
    late: dict = {}
    if stage_done(syn_dir):
        syn_info = synparse.parse_kv(syn_dir / "run_info.txt")
        row["syn_period_ns"] = f"{float(syn_info['period_ns']):.3f}"
        arch_code = int(syn_info["arch"])
        added.update({
            "unroll": syn_info.get("unroll", "1") if arch_code else "",
            "hold_coef": syn_info.get("hold_coef", "1") if arch_code in (1, 3) else "",
        })
        for kind in ("reg2reg", "in2reg"):
            path = syn_dir / "reports" / f"timing_{kind}.rpt"
            text = read(path) if path.exists() else ""
            added[f"syn_{kind}_worst_slack_ns"] = (synparse.slack_text(synparse.parse_timing_text(text))
                                                   if "Startpoint: " in text else "")
        timing = synparse.parse_timing(syn_dir / "reports" / "timing.rpt")
        area = synparse.parse_area(syn_dir / "reports" / "area.rpt")
        sqor = synparse.parse_qor(syn_dir / "reports" / "qor.rpt")
        row.update({
            "syn_worst_slack_ns": synparse.slack_text(timing), "syn_met": "yes" if timing["met"] else "no",
            "syn_area_total_cell_um2": f"{area['cell_area']:.2f}", "syn_ff_count": sqor["seq_cells"],
            "syn_crit_start": timing["start"], "syn_crit_end": timing["end"],
            "syn_crit_block": SYN_BLOCK_NAMES.get(timing["crit_block"], timing["crit_block"]),
        })
        # per block, from report_area -hierarchy of the synthesised netlist
        shier = synparse.parse_area_hier(syn_dir / "reports" / "area_hier.rpt")
        trig_inst = next((k for k in shier if "/" not in k and k.endswith("u_trig")), None)
        roms = {k.rsplit("/", 1)[1]: v for k, v in shier.items() if trig_inst and k.startswith(trig_inst + "/u_rom_")}
        rot_inst = next((k for k in shier if "/" not in k and k.endswith("u_rot")), None)
        added["syn_area_rotator_um2"] = f"{shier[rot_inst]:.2f}" if rot_inst else ""
        syn_stages, syn_limit = failing_stage_columns(syn_dir / "reports" / "constraints.rpt")
        late.update({"syn_netlist_sha256": syn_netlist_sha256(syn_dir),
                     "syn_failing_stages": syn_stages, "syn_limiting_stage": syn_limit})
        row.update({
            "syn_area_datapath_um2": f"{shier.get('u_dp', 0.0):.2f}",
            "syn_area_trig_engine_um2": f"{shier[trig_inst] - sum(roms.values()):.2f}" if trig_inst else "",
            "syn_area_rom_a_um2": f"{roms['u_rom_a']:.2f}" if "u_rom_a" in roms else "",
            "syn_area_rom_b_um2": f"{roms['u_rom_b']:.2f}" if "u_rom_b" in roms else "",
        })
    if not (stage_done(run_dir / "icc") and stage_done(run_dir / "pt")):
        row.update({"syn_wall_s": stage_wall.get("syn", ""), "icc_wall_s": stage_wall.get("icc", ""),
                    "pt_wall_s": stage_wall.get("pt", ""), "run_wall_s": runner.get("wall_s", "")})
        row.update(added)
        row.update(late)
        # where an unfinished IC Compiler run was (icc/progress.txt, from its log)
        prog = icc_progress(run_dir)
        if prog:
            row.update({"icc_last_step": prog["last_step"], "icc_dr_iterations": prog["dr_iterations"],
                        "icc_route_violations_last": prog["violations_last"],
                        "icc_route_violations_min": prog["violations_min"],
                        "icc_route_violations_first": prog["violations_first"]})
        row["_run_dir"] = run_dir
        return row

    icc_info = synparse.parse_kv(run_dir / "icc" / "run_info.txt")
    phys = parse_physical(report(run_dir, "icc", "design_physical.rpt"))
    drc = parse_route_drc(report(run_dir, "icc", "route_drc.rpt"))
    pg = parse_pg_check(report(run_dir, "icc", "pg_check.rpt"))
    lvs = parse_lvs(report(run_dir, "icc", "lvs.rpt"))
    ct = parse_clock_tree(report(run_dir, "icc", "clock_tree.rpt"))
    iqor = parse_icc_qor(report(run_dir, "icc", "qor.rpt"))
    power = parse_power(report(run_dir, "icc", "power.rpt"))
    table = parse_cell_table(cell_table_path(run_dir))
    summary = cell_totals(table)
    area_rpt = synparse.parse_area(report(run_dir, "icc", "area.rpt"))
    hier = synparse.parse_area_hier(report(run_dir, "icc", "area_hier.rpt"))
    pt_info = synparse.parse_kv(run_dir / "pt" / "run_info.txt")
    glob = parse_pt_global(report(run_dir, "pt", "global_timing.rpt"))
    wmax = parse_pt_path(read(report(run_dir, "pt", "timing_max.rpt")))
    wmin = parse_pt_path(read(report(run_dir, "pt", "timing_min.rpt")))
    clk = parse_pt_clock_summary(report(run_dir, "pt", "clock_summary.rpt"))
    ann = parse_pt_annotation(report(run_dir, "pt", "annotation.rpt"))
    blocks = parse_pt_blocks(report(run_dir, "pt", "timing_blocks.rpt"))
    drv = pt_drv_counts(report(run_dir, "pt", "constraints.rpt"))
    # fast corner and interconnect analysis: absent in runs of the earlier flow
    fast = None
    if report(run_dir, "pt", "timing_min_fast.rpt").exists():
        fast = {"path": parse_pt_path(read(report(run_dir, "pt", "timing_min_fast.rpt"))),
                "glob": parse_pt_global(report(run_dir, "pt", "global_timing_fast.rpt"), ("hold",))["hold"],
                "ann": parse_pt_annotation(report(run_dir, "pt", "annotation_fast.rpt"))}
        assert abs(fast["path"]["slack"] - float(pt_info["hold_fast_wns_ns"])) < 0.0006, \
            f"{run_dir}: worst fast-corner hold path != WNS"
    wires = None
    if "crit_data_path_nowire_ns" in pt_info:
        wires = {k: float(pt_info[k]) for k in ("crit_wire_cap_ff", "crit_pin_cap_ff", "crit_data_path_ns",
                                                  "crit_data_path_nowire_ns", "crit_slack_nowire_ns")}

    # --- cross-checks between independent reports of the same layout -------
    def total(pred):
        cnt = sum(c for (cat, kl), (c, a) in summary.items() if pred(cat, kl))
        area = sum(a for (cat, kl), (c, a) in summary.items() if pred(cat, kl))
        return cnt, area

    std = lambda cat, kl: cat != "filler"  # noqa: E731
    n_std, a_std = total(std)
    assert abs(a_std - area_rpt["cell_area"]) < 0.05, f"{run_dir}: cell summary {a_std} != report_area"
    assert abs(a_std - phys["std_cell_area"]) < 0.05, f"{run_dir}: cell summary != report_design"
    assert n_std == iqor["leaf_cells"], f"{run_dir}: leaf cells {n_std} != report_qor {iqor['leaf_cells']}"
    n_seq, a_seq = total(lambda cat, kl: kl == "seq")
    assert n_seq == iqor["seq_cells"] and abs(a_seq - iqor["seq_area"]) < 0.05, f"{run_dir}: sequential"
    n_bi, a_bi = total(lambda cat, kl: cat != "filler" and kl == "bufinv")
    assert n_bi == iqor["bufinv_cells"] and abs(a_bi - iqor["bufinv_area"]) < 0.05, f"{run_dir}: buf/inv"
    n_ct, a_ct = total(lambda cat, kl: cat == "clock")
    assert n_ct == ct["ct_buffers"] and abs(a_ct - ct["buffer_area"]) < 0.01, f"{run_dir}: clock tree cells"
    # report_area -hierarchy: every hierarchical instance holds exactly the cells
    # named below it, clock-tree cells included.
    for inst, absolute in hier.items():
        if inst == "park_core":
            continue
        mine = sum(c["area"] for c in table["cells"] if c["name"].startswith(inst + "/"))
        assert abs(mine - absolute) < 0.05, f"{run_dir}: {inst} area {mine} != report_area {absolute}"
    assert abs(float(pt_info["setup_wns_ns"]) - glob["setup"]["wns"]) < 0.0006 or glob["setup"]["num"] == 0
    assert abs(wmax["slack"] - float(pt_info["setup_wns_ns"])) < 0.0006, f"{run_dir}: worst path != WNS"
    assert abs(wmin["slack"] - float(pt_info["hold_wns_ns"])) < 0.0006, f"{run_dir}: worst hold path != WNS"
    if wires:
        # the report's data path is the difference of two 3-decimal values: up to 1 ps off
        assert abs(wires["crit_data_path_ns"] - wmax["data_path"]) < 0.0011, f"{run_dir}: interconnect path != worst path"

    def cat_area(cat):
        return sum(a for (c_, kl), (c, a) in summary.items() if c_ == cat)

    def cat_count(cat):
        return sum(c for (c_, kl), (c, a) in summary.items() if c_ == cat)

    def class_area(kl):
        return sum(a for (cat, k_), (c, a) in summary.items() if k_ == kl and cat not in ("filler", "clock"))

    def class_count(kl):
        return sum(c for (cat, k_), (c, a) in summary.items() if k_ == kl and cat not in ("filler", "clock"))

    rom_cats = sorted(c for c in {cat for cat, _ in summary} if c.startswith("rom_"))
    syn_area = float(row.get("syn_area_total_cell_um2", "nan"))
    data_path = wmax["data_path"]
    trig = blocks.get(next((b for b in blocks if b.endswith("u_trig")), ""), None)
    rot = blocks.get(next((b for b in blocks if b.endswith("u_rot")), ""), None)
    dp = blocks.get("u_dp")
    groups_rpt = report(run_dir, "pt", "timing_groups.rpt")
    groups = parse_pt_groups(groups_rpt) if groups_rpt.exists() else {}
    def opt(value, form):
        return form.format(value) if value is not None else ""

    row.update({
        "setup_wns_ns": slack_str(wmax["slack"], wmax["met"]),
        "setup_wns_exact_ns": pt_info["setup_wns_ns"],
        "setup_tns_ns": f"{glob['setup']['tns']:.3f}",
        "setup_violating_endpoints": glob["setup"]["num"],
        "hold_wns_ns": slack_str(wmin["slack"], wmin["met"]),
        "hold_tns_ns": f"{glob['hold']['tns']:.3f}",
        "hold_violating_endpoints": glob["hold"]["num"],
        "hold_fast_wns_ns": slack_str(fast["path"]["slack"], fast["path"]["met"]) if fast else "",
        "hold_fast_tns_ns": f"{fast['glob']['tns']:.3f}" if fast else "",
        "hold_fast_violating_endpoints": fast["glob"]["num"] if fast else "",
        "hold_fast_start": fast["path"]["start"] if fast else "",
        "hold_fast_end": fast["path"]["end"] if fast else "",
        "pt_max_cap_violations": drv["max_cap_violations"],
        "pt_max_cap_worst_slack_ff": opt(drv["max_cap_worst"], "{:.3f}"),
        "pt_max_tran_violations": drv["max_tran_violations"],
        "pt_max_tran_worst_slack_ns": opt(drv["max_tran_worst"], "{:.3f}"),
        "pt_other_violations": drv["other_violations"],
        "crit_start": wmax["start"], "crit_end": wmax["end"],
        "crit_block": wmax["crit_block"], "crit_block_delay_ns": f"{wmax['crit_block_delay']:.3f}",
        "crit_arrival_ns": f"{wmax['arrival']:.3f}",
        "crit_launch_clock_latency_ns": f"{wmax['launch_latency']:.3f}",
        "crit_capture_clock_latency_ns": fmt(wmax["capture_latency"]),
        "crit_data_path_ns": f"{data_path:.3f}",
        "crit_net_rc_delay_ns": f"{wmax['net_delay']:.3f}",
        "crit_net_rc_delay_share_pct": f"{100 * wmax['net_delay'] / data_path:.1f}",
        "crit_wire_cap_ff": opt(wires and wires["crit_wire_cap_ff"], "{:.1f}"),
        "crit_pin_cap_ff": opt(wires and wires["crit_pin_cap_ff"], "{:.1f}"),
        "crit_wire_cap_share_pct": opt(wires and 100 * wires["crit_wire_cap_ff"]
                                       / (wires["crit_wire_cap_ff"] + wires["crit_pin_cap_ff"]), "{:.1f}"),
        "crit_data_path_nowire_ns": opt(wires and wires["crit_data_path_nowire_ns"], "{:.3f}"),
        "crit_wire_delay_ns": opt(wires and wires["crit_data_path_ns"] - wires["crit_data_path_nowire_ns"],
                                  "{:.3f}"),
        "crit_wire_delay_share_pct": opt(wires and 100 * (wires["crit_data_path_ns"] - wires["crit_data_path_nowire_ns"])
                                         / wires["crit_data_path_ns"], "{:.1f}"),
        "crit_slack_nowire_ns": opt(wires and wires["crit_slack_nowire_ns"], "{:.3f}"),
        "trig_worst_setup_slack_ns": slack_str(trig["slack"], trig["met"]) if trig else "",
        "trig_worst_end": trig["end"] if trig else "",
        "dp_worst_setup_slack_ns": slack_str(dp["slack"], dp["met"]) if dp else "",
        "dp_worst_end": dp["end"] if dp else "",
        "icc_setup_wns_with_margin_ns": f"{iqor['setup_wns']:.3f}",
        "icc_hold_worst_violation_ns": f"{iqor['hold_wns']:.3f}",
        "die_width_um": f"{phys['die_w']:.2f}", "die_height_um": f"{phys['die_h']:.2f}",
        "die_area_um2": f"{phys['die_area']:.2f}",
        "core_width_um": f"{phys['core_w']:.2f}", "core_height_um": f"{phys['core_h']:.2f}",
        "core_area_um2": f"{phys['core_area']:.2f}",
        "util_target": icc_info["util_target"], "aspect_target": icc_info["aspect_target"],
        "impl_margin_ns": f"{float(icc_info['impl_margin_ns']):.3f}",
        "icc_max_cap_scale": icc_info.get("drv_cap_scale", ""),
        "icc_max_tran_scale": icc_info.get("drv_tran_scale", ""),
        "icc_setup_uncertainty_ns": f"{float(icc_info['impl_setup_uncertainty_ns']):.3f}",
        "icc_hold_uncertainty_ns": f"{float(icc_info['impl_hold_margin_ns']):.3f}" if "impl_hold_margin_ns" in icc_info else "",
        "signoff_setup_uncertainty_ns": f"{float(icc_info['sdc_setup_uncertainty_ns']):.3f}",
        "placement_util_pct": f"{phys['util_pct']:.2f}",
        "area_std_cells_um2": f"{a_std:.2f}",
        "area_growth_vs_syn_pct": f"{100 * (a_std - syn_area) / syn_area:.1f}" if math.isfinite(syn_area) else "",
        "area_comb_excl_bufinv_um2": f"{class_area('comb') + class_area('tie'):.2f}",
        "area_bufinv_um2": f"{class_area('bufinv'):.2f}",
        "area_seq_um2": f"{class_area('seq'):.2f}",
        "area_clock_tree_um2": f"{cat_area('clock'):.2f}",
        "area_filler_um2": f"{cat_area('filler'):.2f}",
        "area_datapath_um2": f"{cat_area('datapath'):.2f}",
        "area_trig_engine_um2": f"{cat_area('trig'):.2f}",
        "area_rom_a_um2": f"{cat_area('rom_a'):.2f}" if "rom_a" in rom_cats else "",
        "area_rom_b_um2": f"{cat_area('rom_b'):.2f}" if "rom_b" in rom_cats else "",
        "area_top_um2": f"{cat_area('top'):.2f}",
        "total_cells": n_std, "ff_count": n_seq,
        "comb_cells_excl_bufinv": class_count("comb") + class_count("tie"),
        "bufinv_cells": class_count("bufinv"), "tie_cells": class_count("tie"),
        "clock_tree_cells": cat_count("clock"), "filler_cells": cat_count("filler"),
        "cells_datapath": cat_count("datapath"), "cells_trig_engine": cat_count("trig"),
        "cells_rom_a": cat_count("rom_a") if "rom_a" in rom_cats else "",
        "cells_rom_b": cat_count("rom_b") if "rom_b" in rom_cats else "",
        "wirelength_um": f"{phys['wl_total']:.1f}",
        **{f"wl_{l}_um": f"{phys['wl'].get(l, 0.0):.1f}" for l in LAYERS},
        "via_count": phys["vias"],
        "clock_sinks": ct["sinks"], "clock_tree_buffers": ct["ct_buffers"],
        "clock_skew_ns": f"{clk['setup_skew']:.3f}",
        "clock_insertion_max_ns": f"{clk['max_latency']:.3f}",
        "clock_insertion_min_ns": f"{clk['min_latency']:.3f}",
        "icc_cts_skew_ns": f"{ct['skew']:.4f}", "icc_cts_longest_ns": f"{ct['longest_path']:.4f}",
        "route_drc_violations": drc["drc"], "route_open_nets": drc["open_nets"],
        "antenna_check": drc["antenna"],
        "pg_floating_shapes": sum(v["floating_shapes"] for v in pg.values()),
        "pg_floating_pins": sum(v["floating_pins"] for v in pg.values()),
        "lvs_open_nets": lvs["open_nets"], "lvs_short_nets": lvs["short_nets"],
        "icc_drv_violating_nets": iqor["drc_nets"],
        "pt_unannotated_pin_to_pin_nets": ann["pin_to_pin_unannotated"],
        "pt_fast_unannotated_pin_to_pin_nets": fast["ann"]["pin_to_pin_unannotated"] if fast else "",
        "est_power_dynamic_uw": f"{power['dynamic_uw']:.1f}",
        "est_power_leakage_uw": f"{power['leakage_uw']:.1f}",
        "est_power_total_uw": f"{power['total_uw']:.1f}",
        "est_power_clock_network_uw": f"{power['clock_network_uw']:.1f}",
        "syn_wall_s": stage_wall.get("syn", ""), "icc_wall_s": stage_wall.get("icc", ""),
        "pt_wall_s": stage_wall.get("pt", ""), "run_wall_s": runner.get("wall_s", ""),
        "_run_dir": run_dir, "_icc_info": icc_info, "_pt_info": pt_info, "_phys": phys,
        "_summary": summary, "_wmax": wmax, "_power": power,
    })
    row.update(added)

    def group(kind, key):
        g = groups.get(kind)
        if not g:
            return ""
        return slack_str(g["slack"], g["met"]) if key == "slack" else g[key]

    row.update({
        "area_rotator_um2": f"{cat_area('rotator'):.2f}" if cat_count("rotator") else "",
        "cells_rotator": cat_count("rotator") if cat_count("rotator") else "",
        "rot_worst_setup_slack_ns": slack_str(rot["slack"], rot["met"]) if rot else "",
        "rot_worst_end": rot["end"] if rot else "",
        **{f"{kind}_wns_ns": group(kind, "slack") for kind in ("reg2reg", "in2reg", "reg2out")},
        **{f"{kind}_worst_{end}": group(kind, end) for kind in ("reg2reg", "in2reg") for end in ("start", "end")},
        "crit_group": next((k for k in ("reg2reg", "in2reg", "reg2out") if groups.get(k)
                            and abs(groups[k]["slack"] - wmax["slack"]) < 0.0006
                            and (groups[k]["start"], groups[k]["end"]) == (wmax["start"], wmax["end"])),
                           "") if groups else "",
    })
    row.update(late)
    stages, limit = failing_stage_columns(report(run_dir, "pt", "constraints.rpt"))
    row.update({"failing_stages": stages, "limiting_stage": limit})
    # added with the verification of the five-design round: verify_lvs's
    # minimum-area errors, the I/O pin shape, and the clock root (the net from
    # the ideal clk port to the first clock-tree buffers or flip-flops)
    row.update({
        "lvs_area_errors": lvs["area_errors"] if lvs["area_errors"] is not None else "",
        "pin_width_um": icc_info.get("pin_width_um", ""), "pin_depth_um": icc_info.get("pin_depth_um", ""),
        "clock_root_net_cap_ff": opt(float(pt_info["clock_root_net_cap_ff"]), "{:.1f}")
        if "clock_root_net_cap_ff" in pt_info else "",
        "clock_root_net_wire_cap_ff": opt(float(pt_info["clock_root_net_wire_cap_ff"]), "{:.1f}")
        if "clock_root_net_wire_cap_ff" in pt_info else "",
        "clock_root_net_loads": pt_info.get("clock_root_net_loads", ""),
        "clock_root_net_flip_flops": pt_info.get("clock_root_net_flip_flops", ""),
        "clock_port_driving_cell": (pt_info["clock_port_driving_cell"] or "none (ideal source)")
        if "clock_port_driving_cell" in pt_info else "",
    })
    return row


def _top_local(path: Path) -> float:
    """Local (non-hierarchical) cell area of the top design in report_area -hierarchy."""
    body = read(path).split("Hierarchical area distribution")[1]
    m = re.search(r"^park_core\s+[\d.]+\s+[\d.]+\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+park_core", body, re.M)
    return float(m.group(1)) + float(m.group(2)) + float(m.group(3))


# ---------------------------------------------------------------------------
# Collection and outputs
# ---------------------------------------------------------------------------
def load_manifest() -> dict:
    return json.loads(read(MANIFEST))


def campaign_dirs() -> list[Path]:
    return sorted(p for p in BUILD_DIR.glob("*") if (p / "rtl_snapshot").is_dir())


def collect_rows(manifest: dict) -> list[dict]:
    order = {c["name"]: i for i, c in enumerate(manifest["configs"])}
    rows = []
    for camp in campaign_dirs():
        for run_dir in sorted(camp.glob("*_*ps")):
            if (run_dir / "runner.json").exists():
                rows.append(summarize(run_dir, camp.name, manifest))
    rows.sort(key=lambda r: (r["campaign"], order.get(r["config"], len(order)), r["config"],
                             float(r["period_constraint_ns"])))
    return rows


def write_csv(path: Path, rows: list[dict]) -> None:
    """Columns in first-seen order over all rows (failed runs have fewer); '_' keys left out."""
    columns: list[str] = []
    for r in rows:
        columns += [k for k in r if not k.startswith("_") and k not in columns]
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def read_csv(path: Path) -> list[dict]:
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


def ladder_record(campaign: str = "ladder") -> dict:
    path = BUILD_DIR / campaign / "campaign.json"
    return json.loads(read(path)) if path.exists() else {}


def campaign_rtl(campaign: str = "ladder") -> dict:
    """SHA-256 of every RTL file a campaign implemented (its snapshot)."""
    path = BUILD_DIR / campaign / "rtl_snapshot" / "hashes.json"
    return json.loads(read(path)) if path.exists() else {}


# ---------------------------------------------------------------------------
# Results of the synthesis track (results/synth/), read when this runs
# ---------------------------------------------------------------------------
SYNTH_RESULTS = REPO_ROOT / "results" / "synth"
# The post-synthesis achieved clocks: the baseline sweep, and the extension
# rows (rotators) where the synthesis track writes them.
SYNTH_ACHIEVED = ("achieved_clock.csv", "achieved_clock_extension.csv")
# The synthesis track's measured run-to-run variation (its tie thresholds).
SYNTH_VARIATION = "variation.csv"


def file_sha256(path: Path) -> str:
    import hashlib
    return hashlib.sha256(path.read_bytes()).hexdigest()


def checkout_rtl() -> dict[str, str]:
    """SHA-256 of rtl/files.f and every file it lists, in this checkout."""
    import run_synth
    return run_synth.current_rtl_hashes(REPO_ROOT)


def synth_reference(rtl: dict[str, str]) -> dict:
    """Which RTL results/synth describes (rtl_sources.csv, campaign common)
    and whether it is ``rtl``, the RTL a place-and-route campaign implemented.

    Returns {"same_rtl": bool, "note": text, "files": {path: sha256}} with
    the SHA-256 of every results/synth file this track reads.  When the RTL
    differs, no number of results/synth may be used next to this track's.
    """
    files = {}
    src = SYNTH_RESULTS / "rtl_sources.csv"
    if not src.exists():
        return {"same_rtl": False, "files": files, "note": "results/synth/rtl_sources.csv is missing"}
    files[f"results/synth/{src.name}"] = file_sha256(src)
    for name in ("synth_summary.csv", *SYNTH_ACHIEVED, SYNTH_VARIATION):
        path = SYNTH_RESULTS / name
        if path.exists():
            files[f"results/synth/{name}"] = file_sha256(path)
    ref = {r["file"]: r["sha256"] for r in read_csv(src) if r["campaign"] == "common"}
    if ref == rtl:
        return {"same_rtl": True, "files": files,
                "note": "results/synth (campaign common) describes the same RTL as this campaign"}
    differ = sorted(k for k in set(ref) | set(rtl) if ref.get(k) != rtl.get(k))
    return {"same_rtl": False, "files": files,
            "note": f"results/synth (campaign common) describes other RTL than this campaign "
                    f"({len(differ)} of {len(set(ref) | set(rtl))} files differ: {', '.join(differ[:4])}"
                    f"{', ...' if len(differ) > 4 else ''}); its numbers are not used"}


def synth_achieved(reference: dict) -> dict[str, dict]:
    """Post-synthesis achieved clock per configuration from results/synth,
    or {} when results/synth describes other RTL."""
    if not reference["same_rtl"]:
        return {}
    out = {}
    for name in SYNTH_ACHIEVED:
        path = SYNTH_RESULTS / name
        if path.exists():
            for r in read_csv(path):
                out.setdefault(r["config"], {**r, "_file": f"results/synth/{name}"})
    return out


def synth_period_variation(reference: dict) -> dict | None:
    """The project's period tie threshold (syn/variation.py, from
    results/synth/variation.csv): {"threshold": the Threshold, "threshold_pct"
    to one decimal for prose, "set", "_file"}, or None when results/synth
    describes other RTL or has none."""
    sys.path.insert(0, str(REPO_ROOT))
    from syn import variation as tie_rule
    path = SYNTH_RESULTS / SYNTH_VARIATION
    if not reference["same_rtl"] or not path.exists():
        return None
    threshold = tie_rule.read(path).get(tie_rule.PERIOD)
    if threshold is None:
        return None
    return {"threshold": threshold, "threshold_pct": threshold.text(1), "set": threshold.set,
            "_file": f"results/synth/{SYNTH_VARIATION}"}


def retired(campaign: str) -> dict:
    """The 'retired' record of a campaign of an earlier flow version ({} for a current one)."""
    return ladder_record(campaign).get("retired", {})


def ladder_campaigns() -> list[str]:
    """Current (not retired) campaigns run by `run_pnr.py ladder` ('ladder' first)."""
    names = [c.name for c in campaign_dirs() if c.name.startswith("ladder") and "ladder_ps" in ladder_record(c.name)
             and not retired(c.name)]
    return sorted(names, key=lambda n: (n != "ladder", n))


# Reruns of the common-period runs of campaign ladder: `repeat` with identical
# inputs, `perturb_*` with IC Compiler's implementation margin 1 ps off.
REPEAT_CAMPAIGN = "repeat"
PERTURB_PREFIX = "perturb_"


def _f(row: dict, key: str) -> float | None:
    try:
        return float(row[key])
    except (KeyError, TypeError, ValueError):
        return None


def sensitivity_rows(rows: list[dict]) -> list[dict]:
    """One row per rerun of a common-period run of campaign ladder (campaign
    repeat: the same inputs; perturb_*: the same netlist with the
    implementation margin moved by 1 ps), with the differences against the
    ladder run: PrimeTime setup and hold slack, cell area, wire length, and
    whether the placed netlist is the same (SHA-256)."""
    ref = {(r["config"], r["period_constraint_ns"]): r for r in rows
           if r["campaign"] == "ladder" and r.get("flow", "current") == "current"}
    out = []
    for r in rows:
        camp = r["campaign"]
        if r.get("flow", "current") != "current" or not (camp == REPEAT_CAMPAIGN or camp.startswith(PERTURB_PREFIX)):
            continue
        a = ref.get((r["config"], r["period_constraint_ns"]))
        if a is None or _f(r, "setup_wns_exact_ns") is None or _f(a, "setup_wns_exact_ns") is None:
            continue
        # every column either row fills (the CSV gives both every column, empty where a run has none)
        cmp_cols = [k for k in dict.fromkeys([*r, *a]) if not k.startswith("_") and k != "campaign"
                    and not k.endswith("_wall_s") and (str(r.get(k, "")) != "" or str(a.get(k, "")) != "")]
        same_cols = sum(1 for k in cmp_cols if str(r.get(k, "")) == str(a.get(k, "")))

        def delta_ps(key):
            x, y = _f(r, key), _f(a, key)
            return f"{1000 * (x - y):.1f}" if x is not None and y is not None else ""

        def delta_pct(key):
            x, y = _f(r, key), _f(a, key)
            return f"{100 * (x - y) / y:.2f}" if x is not None and y else ""
        out.append({
            "campaign": camp, "config": r["config"], "period_constraint_ns": r["period_constraint_ns"],
            "perturbation": ("none (identical inputs)" if camp == REPEAT_CAMPAIGN else
                             f"implementation margin {r.get('impl_margin_ns', '')} ns instead of "
                             f"{a.get('impl_margin_ns', '')} ns"),
            "impl_margin_ns": r.get("impl_margin_ns", ""), "ref_campaign": "ladder",
            "ref_impl_margin_ns": a.get("impl_margin_ns", ""),
            "same_netlist": ("yes" if r.get("syn_netlist_sha256") and r.get("syn_netlist_sha256") == a.get("syn_netlist_sha256")
                             else "no" if r.get("syn_netlist_sha256") and a.get("syn_netlist_sha256") else ""),
            "met": r["met"], "ref_met": a["met"],
            "setup_wns_exact_ns": r["setup_wns_exact_ns"], "ref_setup_wns_exact_ns": a["setup_wns_exact_ns"],
            "setup_wns_delta_ps": delta_ps("setup_wns_exact_ns"),
            "hold_fast_wns_ns": r.get("hold_fast_wns_ns", ""), "ref_hold_fast_wns_ns": a.get("hold_fast_wns_ns", ""),
            "hold_fast_wns_delta_ps": delta_ps("hold_fast_wns_ns"),
            "area_std_cells_um2": r.get("area_std_cells_um2", ""), "ref_area_std_cells_um2": a.get("area_std_cells_um2", ""),
            "area_delta_pct": delta_pct("area_std_cells_um2"),
            "wirelength_delta_pct": delta_pct("wirelength_um"),
            "columns_identical": f"{same_cols} of {len(cmp_cols)}",
        })
    return out


def tool_noise(sens: list[dict]) -> dict | None:
    """The largest change of PrimeTime's setup slack (and of the fast-corner
    hold slack) that a 1 ps change of the implementation margin caused at the
    common period (perturb_* rows of sensitivity_rows), in ns; None when no
    perturbation was run."""
    pert = [s for s in sens if s["campaign"].startswith(PERTURB_PREFIX) and s["setup_wns_delta_ps"]]
    if not pert:
        return None
    setup = max(abs(float(s["setup_wns_delta_ps"])) for s in pert) / 1000
    hold = max((abs(float(s["hold_fast_wns_delta_ps"])) for s in pert if s["hold_fast_wns_delta_ps"]), default=0.0) / 1000
    return {"setup_ns": setup, "hold_ns": hold, "runs": len(pert),
            "campaigns": sorted({s["campaign"] for s in pert})}


def achieved_range(mine: list[dict], best: dict | None, fail: dict | None, ladder_ps: list[int],
                   noise: dict | None) -> tuple[str, str]:
    """(lo..hi, why) of a configuration's achieved period once the measured
    tool noise is allowed for: the failing run one step below could have
    closed if it failed setup by no more than the setup noise (lo = that
    period), and the closing run could have failed if its setup or hold slack
    is no larger than the noise (hi = the next ladder period above).  Empty
    without a noise measurement or an achieved period."""
    if noise is None or best is None:
        return "", ""
    p = float(best["period_constraint_ns"])
    lo = hi = p
    why = []
    if fail is not None and fail.get("outcome") == "setup violated" and _f(fail, "setup_wns_exact_ns") is not None \
            and abs(float(fail["setup_wns_exact_ns"])) <= noise["setup_ns"] + 1e-12:
        lo = float(fail["period_constraint_ns"])
        why.append(f"fails {fail['period_constraint_ns']} ns by {-1000 * float(fail['setup_wns_exact_ns']):.1f} ps")
    margins = [("setup", _f(best, "setup_wns_exact_ns"), noise["setup_ns"]),
               ("slow-corner hold", _f(best, "hold_wns_ns"), noise["hold_ns"]),
               ("fast-corner hold", _f(best, "hold_fast_wns_ns"), noise["hold_ns"])]
    near = [(k, v) for k, v, n in margins if v is not None and v <= n + 1e-12]
    above = [q / 1000 for q in sorted(ladder_ps) if q / 1000 > p + 1e-9]
    if near and above:
        hi = above[0]
        why += [f"meets {best['period_constraint_ns']} ns with {k} slack {1000 * v:.1f} ps" for k, v in near]
    return f"{lo:.3f}..{hi:.3f}", "; ".join(why)


def setup_reversal(mine: list[dict]) -> float | None:
    """Largest amount by which PrimeTime's setup slack at a longer period of
    one campaign falls below the slack at a shorter period (0 when the slack
    never decreases as the period grows), in ns."""
    pts = [(float(r["period_constraint_ns"]), float(r["setup_wns_exact_ns"])) for r in mine
           if _f(r, "setup_wns_exact_ns") is not None]
    if len(pts) < 2:
        return None
    pts.sort()
    return max([0.0] + [s1 - s2 for i, (_, s1) in enumerate(pts) for (_, s2) in pts[i + 1:]])


def closed_elsewhere(rows: list[dict], campaign: str, failing: list[dict]) -> list[str]:
    """'2.000 (ladder)' for every failing run of ``campaign`` whose netlist
    (same SHA-256) another current campaign closed at the same period: there
    the layout tool, not the design, decided the outcome."""
    out = []
    for f in failing:
        h = f.get("syn_netlist_sha256")
        if not h:
            continue
        others = sorted({r["campaign"] for r in rows if r["campaign"] != campaign and r.get("flow", "current") == "current"
                         and r["config"] == f["config"] and r["period_constraint_ns"] == f["period_constraint_ns"]
                         and r["met"] == "yes" and r.get("syn_netlist_sha256") == h})
        if others:
            out.append(f"{f['period_constraint_ns']} ({', '.join(others)})")
    return out


def achieved_rows(rows: list[dict], manifest: dict, campaign: str = "ladder",
                  rtl: dict | None = None) -> list[dict]:
    """Per configuration of the ladder campaign: fastest closing period, common
    period, and the post-synthesis numbers they compare with.  Those come from
    results/synth only when it describes the RTL the campaign implemented
    (``rtl``, default: the campaign's snapshot); otherwise they are left out
    and the row says why."""
    record = ladder_record(campaign)
    if not record:
        return []
    reference = synth_reference(campaign_rtl(campaign) if rtl is None else rtl)
    synth = synth_achieved(reference)
    common = record.get("common_ps")
    noise = tool_noise(sensitivity_rows(rows))
    out = []
    for name in record["configs"]:
        mine = sorted((r for r in rows if r["campaign"] == campaign and r["config"] == name),
                      key=lambda r: float(r["period_constraint_ns"]))
        passing = [r for r in mine if r["met"] == "yes"]
        best = passing[0] if passing else None
        below = [r for r in mine if r["met"] == "no" and best and
                 float(r["period_constraint_ns"]) < float(best["period_constraint_ns"])]
        fail = below[-1] if below else None
        at_common = next((r for r in mine if common and round(float(r["period_constraint_ns"]) * 1000) == common), None)
        s = synth.get(name, {})
        source = (f"{s['_file']} (sha256 {reference['files'][s['_file']][:12]}); {reference['note']}" if s
                  else reference["note"] if not reference["same_rtl"]
                  else f"{name} is not in {' or '.join('results/synth/' + n for n in SYNTH_ACHIEVED)}")
        syn_period = float(s["achieved_period_ns"]) if s.get("achieved_period_ns") else None
        syn_fail = float(s["first_fail_below_ns"]) if s.get("first_fail_below_ns") else None
        best_p = float(best["period_constraint_ns"]) if best else None
        fail_p = float(fail["period_constraint_ns"]) if fail else None
        margins = {r.get("impl_margin_ns", "") for r in mine}
        syn_periods = {r.get("syn_period_ns", "") for r in mine}
        matched = all(r.get("syn_period_ns") == r["period_constraint_ns"] for r in mine)
        # The true post-route limit lies in (fail_p, best_p], the post-synthesis one in
        # (syn_fail, syn_period]; the degradation is bracketed by the extremes.
        lo = 100 * (fail_p - syn_period) / syn_period if fail_p and syn_period else None
        hi = 100 * (best_p - syn_fail) / syn_fail if best_p and syn_fail else None
        failing = [r for r in mine if r["met"] == "no"]
        elsewhere = closed_elsewhere(rows, campaign, failing)
        if elsewhere:
            # a failing rung whose netlist another campaign closed: the
            # achieved period here is set by the layout tool, so no
            # post-synthesis-to-post-route degradation is derived from it
            lo = hi = None
        rng, rng_why = achieved_range(mine, best, fail, record.get("ladder_ps", []), noise)
        reversal = setup_reversal(mine)
        out.append({
            "campaign": campaign, "config": name,
            "impl_margin_ns": margins.pop() if len(margins) == 1 else "mixed",
            "stage": "post-route (PrimeTime setup and hold on both corners and design rules, extracted parasitics, "
                     "propagated clock), zero routing DRC, clean power nets",
            "syn_period_ns": ("each run's own period" if matched else syn_periods.pop() if len(syn_periods) == 1
                              else "mixed"),
            "ladder_tried": " ".join(f"{float(r['period_constraint_ns']):.3f}:{'met' if r['met'] == 'yes' else 'fail'}"
                                     for r in mine),
            "achieved_period_ns": f"{best_p:.3f}" if best else "",
            "achieved_freq_mhz": f"{1000 / best_p:.1f}" if best else "",
            "setup_wns_there_ns": best["setup_wns_ns"] if best else "",
            "hold_wns_there_ns": best["hold_wns_ns"] if best else "",
            "hold_fast_wns_there_ns": best.get("hold_fast_wns_ns", "") if best else "",
            "first_failing_below_ns": fail["period_constraint_ns"] if fail else "",
            "setup_wns_failing_below_exact_ns": fail.get("setup_wns_exact_ns", "") if fail else "",
            "outcome_there": fail["outcome_reason"] if fail else ("bottom of the ladder" if best else ""),
            "common_period_ns": f"{common / 1000:.3f}" if common else "",
            "met_at_common": at_common["met"] if at_common else "",
            "setup_wns_at_common_ns": at_common.get("setup_wns_ns", "") if at_common else "",
            "post_synth_achieved_period_ns": f"{syn_period:.3f}" if syn_period else "",
            "post_synth_first_fail_below_ns": f"{syn_fail:.3f}" if syn_fail else "",
            "post_synth_stage": f"{s['_file']} (DC, ideal clock, wire-load model)" if syn_period else "",
            "clock_degradation_min_pct": f"{lo:.1f}" if lo is not None else "",
            "clock_degradation_max_pct": f"{hi:.1f}" if hi is not None else "",
            "area_std_cells_at_common_um2": at_common.get("area_std_cells_um2", "") if at_common else "",
            "syn_area_at_common_um2": at_common.get("syn_area_total_cell_um2", "") if at_common else "",
            "area_growth_at_common_pct": at_common.get("area_growth_vs_syn_pct", "") if at_common else "",
            "crit_block_at_common": at_common.get("crit_block", "") if at_common else "",
            "syn_crit_block_at_common": at_common.get("syn_crit_block", "") if at_common else "",
            "crit_start_at_common": at_common.get("crit_start", "") if at_common else "",
            "crit_end_at_common": at_common.get("crit_end", "") if at_common else "",
            "post_synth_source": source,
            "crit_group_there": best.get("crit_group", "") if best else "",
            "reg2reg_wns_there_ns": best.get("reg2reg_wns_ns", "") if best else "",
            "in2reg_wns_there_ns": best.get("in2reg_wns_ns", "") if best else "",
            "area_std_cells_there_um2": best.get("area_std_cells_um2", "") if best else "",
            "reg2reg_wns_failing_below_ns": fail.get("reg2reg_wns_ns", "") if fail else "",
            "in2reg_wns_failing_below_ns": fail.get("in2reg_wns_ns", "") if fail else "",
            "crit_start_failing_below": fail.get("crit_start", "") if fail else "",
            "crit_end_failing_below": fail.get("crit_end", "") if fail else "",
            # What gives way first, one ladder step below the achieved period:
            # the stages and path classes that fail there after layout, the
            # stages Design Compiler found failing in the same netlist at that
            # period (empty when it met timing), and, from results/synth, the
            # synthesis track's limiter at its own first failing period.
            "limiting_stage_failing_below": fail.get("limiting_stage", "") if fail else "",
            "limiting_class_failing_below": limiting_class(fail) if fail else "",
            "failing_stages_failing_below": fail.get("failing_stages", "") if fail else "",
            "syn_met_failing_below": fail.get("syn_met", "") if fail else "",
            "syn_failing_stages_failing_below": fail.get("syn_failing_stages", "") if fail else "",
            "post_synth_limiting_stage_at_first_fail": s.get("limiting_stage_at_first_fail", ""),
            "post_synth_limiting_class_at_first_fail": s.get("limiting_class_at_first_fail", ""),
            "post_synth_failing_stages_at_first_fail": s.get("failing_stages_at_first_fail", ""),
            "post_synth_reg2reg_slack_at_first_fail_ns": s.get("reg2reg_slack_at_first_fail_ns", ""),
            "post_synth_in2reg_slack_at_first_fail_ns": s.get("in2reg_slack_at_first_fail_ns", ""),
            # How firm the achieved period is (added with the verification of
            # the five-design round).  clock_status: 'flow-limited' when a
            # failing rung's netlist closed at the same period in another
            # campaign; the IC Compiler's own final setup WNS (with its
            # uncertainty) at each failing rung; the largest drop of setup
            # slack towards longer periods; and the achieved period's range
            # once the measured tool noise (perturb_* campaigns) is allowed for.
            "clock_status": ("flow-limited: the same netlist closes at "
                             + "; ".join(elsewhere) if elsewhere else "closing clock" if best else ""),
            "icc_setup_wns_failing_ns": " ".join(f"{r['period_constraint_ns']}:{r['icc_setup_wns_with_margin_ns']}"
                                                 for r in failing if r.get("icc_setup_wns_with_margin_ns")),
            "setup_wns_reversal_max_ns": f"{reversal:.4f}" if reversal is not None else "",
            "tool_noise_setup_ns": f"{noise['setup_ns']:.4f}" if noise else "",
            "tool_noise_hold_ns": f"{noise['hold_ns']:.4f}" if noise else "",
            "achieved_range_ns": rng,
            "achieved_range_why": rng_why,
        })
    return out


PATH_CLASSES = ("reg2reg", "in2reg", "reg2out")


def limiting_class(row: dict) -> str:
    """Path classes of a failing run whose post-route worst slack (PrimeTime
    path groups, ``<class>_wns_ns``) is negative and within the synthesis
    track's tie threshold (5 ps) of the worst, joined by '='."""
    slacks = {k: float(row[f"{k}_wns_ns"]) for k in PATH_CLASSES if row.get(f"{k}_wns_ns")}
    slacks = {k: (v if v < 0 or not row[f"{k}_wns_ns"].startswith("-") else synparse.SUB_PS_VIOLATION)
              for k, v in slacks.items()}
    tied = set(synparse.tied_worst(slacks))
    return "=".join(k for k in PATH_CLASSES if k in tied)


def run_time_rows(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        info = r.get("_icc_info", {})
        out.append({
            "campaign": r["campaign"], "config": r["config"], "period_constraint_ns": r["period_constraint_ns"],
            "outcome": r["outcome"], "syn_wall_s": r.get("syn_wall_s", ""), "icc_wall_s": r.get("icc_wall_s", ""),
            "pt_wall_s": r.get("pt_wall_s", ""), "run_wall_s": r.get("run_wall_s", ""),
            **{k.replace("step_seconds_", "icc_step_") + "_s": v for k, v in info.items()
               if k.startswith("step_seconds_")},
        })
    return out


def first_path_only(text: str) -> str:
    """A report_timing text cut after its first (worst) path; the parsers read only that one."""
    parts = text.split("  Startpoint: ")
    if len(parts) <= 2:
        return text
    return ("  Startpoint: ".join(parts[:2]).rstrip() + "\n\n[the other paths of the tool report are left out; "
            "the worst path above is the one every CSV column is read from]\n")


def make_scrubber():
    base = synparse.scrubber()
    subs = []
    for var in ("ICC_HOME", "PT_HOME", "ICC2_HOME", "INNOVUS_HOME"):
        val = os.environ.get(var)
        if val:
            subs += [(val, f"${var}"), (os.path.realpath(val), f"${var}")]
    subs.sort(key=lambda s: -len(s[0]))

    def scrub(text: str, run_dir: Path | None = None) -> str:
        if run_dir is not None:
            for stage in STAGES:
                text = text.replace(str(run_dir / stage) + "/", "").replace(str(run_dir / stage), ".")
            text = text.replace(str(run_dir) + "/", "../").replace(str(run_dir), "..")
            for camp in (run_dir.parent, run_dir.parent.parent):
                text = text.replace(str(camp / "rtl_snapshot"), "<rtl_snapshot>")
            text = text.replace(str(BUILD_DIR) + "/", "build/pnr/")
        for old, new in subs:
            text = text.replace(old, new)
        return base(text)

    return scrub


def gzip_bytes(path: Path, data: bytes) -> None:
    import gzip
    with open(path, "wb") as fh, gzip.GzipFile(fileobj=fh, mode="wb", mtime=0, filename="") as gz:
        gz.write(data)


def lvs_raw_text(text: str, keep: int = RAW_LVS_ERROR_LINES) -> str:
    """verify_lvs report for raw/: every line but the per-shape 'ERROR :'
    lines beyond the first ``keep`` (their count stays in the per-layer
    totals, which parse_lvs reads)."""
    out, errors = [], 0
    for line in text.splitlines():
        if line.startswith("ERROR :"):
            errors += 1
            if errors > keep:
                continue
        out.append(line)
    if errors > keep:
        out.append(f"[{errors - keep} more 'ERROR :' lines of the tool report left out]")
    return "\n".join(out) + "\n"


def copy_raw(rows: list[dict], scrub) -> list[Path]:
    root = RESULTS_DIR / "raw"
    if root.exists():
        shutil.rmtree(root)
    written = []
    for r in rows:
        run_dir: Path = r["_run_dir"]
        dst_run = root / r["campaign"] / run_dir.name
        syn_dir = syn_dir_for(run_dir)
        dst_syn = root / r["campaign"] / "syn" / syn_dir.name
        if syn_dir.exists() and not dst_syn.exists():
            for name in RAW_REPORTS["syn"] + ["syn_runner.json"]:
                src = syn_dir / ("reports" if name.endswith(".rpt") else "") / name
                if src.exists():
                    dst = dst_syn / src.relative_to(syn_dir)
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    text = scrub(read(src), syn_dir)
                    dst.write_text(first_path_only(text) if name == "timing.rpt" else text)
                    written.append(dst)
            if r.get("syn_netlist_sha256"):
                dst = dst_syn / NETLIST_HASH_FILE
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_text(r["syn_netlist_sha256"] + "\n")
                written.append(dst)
        if not stage_done(run_dir / "icc"):
            prog = icc_progress(run_dir)
            if prog:
                dst = dst_run / "icc" / ICC_PROGRESS_FILE
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_text(prog["text"])
                written.append(dst)
        sdc = run_dir / "constraints.sdc"
        if sdc.exists():
            dst = dst_run / "constraints.sdc"
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(scrub(read(sdc), run_dir))
            written.append(dst)
        for stage, names in RAW_REPORTS.items():
            if stage == "syn":
                continue
            for name in names:
                src = report(run_dir, stage, name)
                if not src.exists():
                    continue
                dst = dst_run / src.relative_to(run_dir)
                dst.parent.mkdir(parents=True, exist_ok=True)
                text = scrub(read(src), run_dir)
                if name == "lvs.rpt":
                    text = lvs_raw_text(text)
                if name in RAW_TAIL_LINES:
                    lines = text.splitlines()
                    keep = RAW_TAIL_LINES[name]
                    if len(lines) > keep:
                        text = (f"[first {len(lines) - keep} lines of the tool report left out; "
                                f"the summary follows]\n" + "\n".join(lines[-keep:]) + "\n")
                if name.endswith(".txt") and name.startswith("cell_table"):
                    dst = dst.with_name(name + ".gz")
                    gzip_bytes(dst, text.encode())
                else:
                    dst.write_text(text)
                written.append(dst)
        camp_record = run_dir.parent / "campaign.json"
        dst = root / r["campaign"] / "campaign.json"
        if camp_record.exists() and not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(scrub(read(camp_record)))
            written.append(dst)
        # which RTL the campaign implemented: SHA-256 of every file of its snapshot
        hashes = run_dir.parent / "rtl_snapshot" / "hashes.json"
        dst = root / r["campaign"] / "rtl_hashes.json"
        if hashes.exists() and not dst.exists():
            dst.write_text(read(hashes))
            written.append(dst)
        runner = run_dir / "runner.json"
        if runner.exists():
            dst = dst_run / "runner.json"
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(scrub(read(runner), run_dir))
            written.append(dst)
    return written


# ---------------------------------------------------------------------------
# Placement extracts for the layout figures
# ---------------------------------------------------------------------------
DENSITY_BIN_UM = 2.0


def routing_density(wires: list[tuple], die: list[float]) -> dict:
    """Signal wire length (um) per DENSITY_BIN_UM square bin, all layers together."""
    import numpy as np
    nx = int(math.ceil((die[2] - die[0]) / DENSITY_BIN_UM))
    ny = int(math.ceil((die[3] - die[1]) / DENSITY_BIN_UM))
    grid = np.zeros((ny, nx))
    for _, x0, y0, x1, y1 in wires:
        if y0 == y1:      # horizontal
            lo, hi = sorted((x0, x1))
            row = min(int((y0 - die[1]) / DENSITY_BIN_UM), ny - 1)
            edges = np.arange(math.floor(lo / DENSITY_BIN_UM), math.floor(hi / DENSITY_BIN_UM) + 1)
            for e in edges:
                seg = min(hi, (e + 1) * DENSITY_BIN_UM) - max(lo, e * DENSITY_BIN_UM)
                if seg > 0:
                    grid[row, min(int(e), nx - 1)] += seg
        elif x0 == x1:    # vertical
            lo, hi = sorted((y0, y1))
            col = min(int((x0 - die[0]) / DENSITY_BIN_UM), nx - 1)
            edges = np.arange(math.floor(lo / DENSITY_BIN_UM), math.floor(hi / DENSITY_BIN_UM) + 1)
            for e in edges:
                seg = min(hi, (e + 1) * DENSITY_BIN_UM) - max(lo, e * DENSITY_BIN_UM)
                if seg > 0:
                    grid[min(int(e), ny - 1), col] += seg
        else:
            raise ValueError("diagonal wire segment in DEF")
    return {"bin_um": DENSITY_BIN_UM, "nx": nx, "ny": ny,
            "um": [[round(float(v), 1) for v in row] for row in grid]}


def placement_extract(row: dict, lef_sizes: dict) -> dict:
    run_dir: Path = row["_run_dir"]
    d = layout.read_def(run_dir / "icc" / "park_core.def", with_wires=True)
    table = parse_cell_table(run_dir / "icc" / "cell_table.txt")
    category = {c["name"]: c["category"] for c in table["cells"]}
    cats = list(layout.CATEGORIES)
    cells = {"x": [], "y": [], "w": [], "h": [], "c": []}
    fillers = 0
    for comp in d["components"]:
        if comp["name"] not in category:
            if comp["source"] == "DIST" or comp["macro"].startswith("SHFILL"):
                fillers += 1
                continue
            raise ValueError(f"{run_dir}: {comp['name']} is in the DEF but not in the cell table")
        w, h = lef_sizes[comp["macro"]]
        if comp["orient"] in ("E", "W", "FE", "FW"):
            w, h = h, w
        cat = category[comp["name"]]
        if cat not in cats:
            cats.append(cat)
        cells["x"].append(round(comp["x"], 3))
        cells["y"].append(round(comp["y"], 3))
        cells["w"].append(round(w, 3))
        cells["h"].append(round(h, 3))
        cells["c"].append(cats.index(cat))
    if len(cells["x"]) != len(table["cells"]):
        raise ValueError(f"{run_dir}: DEF has {len(cells['x'])} standard cells, cell table {len(table['cells'])}")
    if fillers != sum(n for n, _ in table["fillers"].values()):
        raise ValueError(f"{run_dir}: DEF fillers {fillers} != cell table")
    row_h = max(lef_sizes[c["macro"]][1] for c in d["components"][:50])
    core = [min(r[0] for r in d["rows"]), min(r[1] for r in d["rows"]),
            max(r[0] + r[2] for r in d["rows"]), max(r[1] for r in d["rows"]) + row_h]
    wl = Counter()
    for l, x0, y0, x1, y1 in d["wires"]:
        wl[l] += abs(x1 - x0) + abs(y1 - y0)
    return {
        "run": f"{row['campaign']}/{run_dir.name}", "config": row["config"],
        "period_ns": row["period_constraint_ns"], "die": d["die"], "core": core,
        "categories": cats, "cells": cells, "fillers": fillers,
        "pins": [{"x": p["x"], "y": p["y"], "dir": p["direction"]} for p in d["pins"]],
        "def_wirelength_um": {k: round(v, 1) for k, v in sorted(wl.items())},
        "density": routing_density(d["wires"], d["die"]),
    }


def figure_runs(rows: list[dict], campaign: str = "ladder") -> list[dict]:
    """The runs the layout figures show: every ladder configuration at the common period."""
    common = ladder_record(campaign).get("common_ps")
    if not common:
        return []
    return [r for r in rows if r["campaign"] == campaign and r["met"] == "yes"
            and round(float(r["period_constraint_ns"]) * 1000) == common]


# ---------------------------------------------------------------------------
# Flow record
# ---------------------------------------------------------------------------
def tcl_settings(path: Path) -> list[tuple[str, str, str]]:
    """'set NAME value ;# comment' lines of the flow-settings block of a Tcl script."""
    out = []
    for line in read(path).splitlines():
        m = re.match(r"set ([A-Z][A-Z0-9_]+)\s+(\S+(?: \S+)*?)\s*;#\s*(.*)$", line)
        if m:
            out.append(m.groups())
    return out


def synthesis_script_text(done: list[dict]) -> str:
    """Which syn/dc_synth.tcl the runs synthesised with, from their runner.json
    records: 'syn/dc_synth.tcl (the synthesis track's script, not modified by
    this track), SHA-256 c48e85e5..., the version of this checkout, in all 52
    runs'; an earlier version is named by its commit."""
    current = current_scripts()[SYNTH_SCRIPT]
    used: dict[str, int] = {}
    for r in done:
        digest = (load_runner(r["_run_dir"]).get("scripts_sha256") or {}).get(SYNTH_SCRIPT, "")
        used[digest] = used.get(digest, 0) + 1
    parts = []
    for digest, n in sorted(used.items(), key=lambda kv: -kv[1]):
        if digest == current:
            which = "the version of this checkout"
        else:
            commit = committed_versions(SYNTH_SCRIPT).get(digest)
            which = f"as committed in {commit}, not this checkout's version" if commit else "no committed version"
        parts.append(f"SHA-256 {digest[:12]}... ({which}) in {n} of {len(done)} runs")
    return f"{SYNTH_SCRIPT} (the synthesis track's script, not modified by this track): " + "; ".join(parts)


def flow_record(rows: list[dict], scrub) -> str:
    done = [r for r in rows if "_icc_info" in r and not retired(r["campaign"])]
    if not done:
        return "no finished place-and-route run\n"
    icc = done[0]["_icc_info"]
    pt = done[0]["_pt_info"]
    dc = synparse.parse_kv(syn_dir_for(done[0]["_run_dir"]) / "run_info.txt")
    for key in ("icc_version", "tech_file", "tluplus_max", "tluplus_min", "util_target", "aspect_target", "library",
                "min_library", "drv_cap_scale", "drv_tran_scale"):
        values = {r["_icc_info"][key] for r in done}
        if len(values) != 1:
            sys.exit(f"runs differ in {key}: {sorted(values)}")
    pt_versions = {r["_pt_info"]["pt_version"] for r in done}
    if len(pt_versions) != 1:
        sys.exit(f"runs differ in the PrimeTime version: {sorted(pt_versions)}")
    cmds = {}
    for stage in STAGES:
        # the power stage exists only for the figure runs
        run = next((r for r in done if stage == "syn" or (r["_run_dir"] / stage / "command.json").exists()), None)
        if run is None:
            continue
        sdir = syn_dir_for(run["_run_dir"]) if stage == "syn" else run["_run_dir"] / stage
        cmd = json.loads(read(sdir / "command.json"))["argv"]
        cmds[stage] = scrub(" ".join(f"'{a}'" if (" " in a or ";" in a) else a for a in cmd), run["_run_dir"])
    camp_lines = []
    for camp in campaign_dirs():
        rec = json.loads(read(camp / "campaign.json")) if (camp / "campaign.json").exists() else {}
        if rec.get("retired"):
            camp_lines.append(f"  {camp.name}: retired campaign {rec['retired']['original_campaign']} "
                              f"({rec['retired']['date']}): {rec['retired']['reason']}")
        for inv in rec.get("invocations", []):
            camp_lines.append(f"  {camp.name}: wall {inv['wall_s']} s, job limit {inv['jobs_limit']}, "
                              f"peak {inv['peak_concurrency']} tool processes, "
                              f"{inv['license_retries']} license retries")
    import numpy, matplotlib  # versions only
    settings = tcl_settings(REPO_ROOT / "pnr" / "icc_flow.tcl")
    synth_line = synthesis_script_text(done)
    lines = [
        "Place-and-route flow record (generated by pnr/parse_pnr.py from the run directories)",
        "",
        f"Synthesis              dc_shell {dc['dc_version']}, {synth_line}, "
        "WRITE_NETLIST=1, per configuration at each run's own clock period (run_pnr.py --syn-period-ns match)",
        "Constraints per run     DC's SDC (constraints.sdc of each run; clock period and input/output delays",
        "                       rescaled when a netlist synthesised at another period is placed); nothing else changed",
        f"Place and route        icc_shell {icc['icc_version']} (IC Compiler, Milkyway flow, Zroute)",
        f"Post-route STA         pt_shell {pt['pt_version']} (PrimeTime), pnr/pt_signoff.tcl",
        "Post-route power       pt_shell with power_enable_analysis (PrimePower, averaged mode), pnr/pt_power.tcl,",
        "                       run by pnr/power_pnr.py on the SAIF of an SDF-annotated simulation of the routed",
        "                       netlist (VCS, slow-corner delays), slow-corner library, Cmax SPEF",
        f"Library                $SAED32_ROOT/lib/stdcell_rvt/db_nldm/{icc['library']}.db (timing, power), "
        f"Milkyway reference library $SAED32_ROOT/lib/stdcell_rvt/milkyway/{icc['mw_reference_library']} (layout views)",
        f"Technology file        $SAED32_ROOT/tech/milkyway/{icc['tech_file']}",
        f"Extraction             IC Compiler extract_rc, min/max: $SAED32_ROOT/tech/star_rcxt/{icc['tluplus_max']} "
        f"and {icc['tluplus_min']} with saed32nm_tf_itf_tluplus.map; both SPEF files to PrimeTime",
        f"Corners                slow {icc['library']} with Cmax (setup, hold, design rules), fast {icc['min_library']} "
        "with Cmin (hold); IC Compiler: set_min_library + set_operating_conditions -analysis_type bc_wc",
        f"Timing stage           {TIMING_STAGE}",
        f"Floorplan              core utilisation target {icc['util_target']}, aspect ratio {icc['aspect_target']} "
        "(height/width), identical for every run",
        f"Python                 {platform.python_version()}, numpy {numpy.__version__}, matplotlib {matplotlib.__version__}",
        "",
        "Flow settings of pnr/icc_flow.tcl (identical for every run of the current flow; campaign ladder_nomargin",
        "sets MARGIN_NS to 0, campaigns perturb_m049 and perturb_m051 to 0.049 and 0.051, with run_pnr.py",
        "--impl-margin-ns):",
        *(f"  {k:<16} {v:<40} {c}" for k, v, c in settings),
        "",
        "Settings that differ from tool defaults:",
        "  - SDC from Design Compiler (clock, 0.05 ns setup uncertainty, I/O delays 20 % of the period,",
        "    driving cell, output load); after clock-tree synthesis the clock is propagated",
        "    (set_propagated_clock); no hold uncertainty in the SDC",
        "  - implementation margin: IC Compiler optimises with setup uncertainty = SDC value + MARGIN_NS",
        "    (campaign ladder: 0.05 ns, ladder_nomargin: 0, perturb_m049 / perturb_m051: 0.049 / 0.051 ns,",
        "    column impl_margin_ns); PrimeTime signs off with the SDC value",
        "  - hold margin: IC Compiler fixes hold with a hold uncertainty of HOLD_MARGIN_NS; PrimeTime signs off",
        "    with none",
        "  - set_fix_hold on the clock: hold fixed on the fast corner (min analysis)",
        "  - design-rule margin: IC Compiler works to DRV_CAP_SCALE x the library's max_capacitance and",
        "    DRV_TRAN_SCALE x its max_transition (set_attribute on the slow library's pins, in memory);",
        "    PrimeTime checks the unscaled library limits",
        "  - TIEH_RVT/TIEL_RVT (dont_use in the library) placed by connect_tie_cells for constant cell",
        "    inputs; the constant output port in_ready stays tied to VDD (derive_pg_connection -tie)",
        "  - I/O pins on M3, inputs on the left edge, outputs on the right edge, in port order; each pin",
        "    PIN_WIDTH_UM x PIN_DEPTH_UM, the pin layer's minWidth and the depth that gives its minArea",
        "    (technology file; column pin_width_um, pin_depth_um)",
        "  - the SDC sets no driving cell on clk: the clock enters from an ideal source",
        "  - fillers SHFILL128/64/3/2/1_RVT without metal after routing, then route_zrt_eco",
        "  - every other option of place_opt, clock_opt, route_zrt_group, route_opt, extract_rc is the tool default",
        "    (no signal-integrity/crosstalk analysis, no on-chip variation, no antenna rules)",
        "",
        "Exact tool commands of one run (run_pnr.py fills CONFIG, ARCH, LUT_BITS, N_ITER, PERIOD_NS; synthesis",
        "runs in build/pnr/<campaign>/syn/<config>_<syn period>ps/, the other stages in",
        "build/pnr/<campaign>/<config>_<period>ps/<stage>/):",
        *(f"  {stage}: {cmd}" for stage, cmd in cmds.items()),
        "",
        "Runner invocations (wall-clock time of the whole campaign, see run_times.csv for every run;",
        "there syn_wall_s is the configuration's synthesis, shared by all runs of a campaign):",
        *camp_lines,
        "",
        "Commands (from the repository root, after `source env.sh`; `make pnr` runs them in this order,",
        "with --jobs 4 for the campaigns and the probes; the runner invocations above give the job limit",
        "each campaign of these results ran with):",
        "  python pnr/run_pnr.py ladder --fresh",
        "  python pnr/run_pnr.py ladder --campaign ladder_nomargin --impl-margin-ns 0 --fresh",
        "  python pnr/run_pnr.py ladder --campaign repeat --at-common-of ladder --fresh",
        "  python pnr/run_pnr.py ladder --campaign perturb_m049 --at-common-of ladder --impl-margin-ns 0.049 --fresh",
        "  python pnr/run_pnr.py ladder --campaign perturb_m051 --at-common-of ladder --impl-margin-ns 0.051 --fresh",
        "  python pnr/probe_flow.py",
        "  python pnr/gls_pnr.py --random 4000",
        "  python pnr/power_pnr.py",
        "  python pnr/parse_pnr.py",
        "  python pnr/render_layout.py",
        "  python pnr/write_readme.py",
        "  python pnr/check_pnr.py",
    ]
    return "\n".join(lines) + "\n"


def assert_clean(paths: list[Path]) -> None:
    for p in paths:
        if p.suffix == ".gz":
            import gzip
            text = gzip.open(p, "rt").read()
            tmp = p.with_suffix(".check")
            tmp.write_text(text)
            try:
                synparse.assert_clean([tmp])
            finally:
                tmp.unlink()
        else:
            synparse.assert_clean([p])


def refresh_committed(manifest: dict) -> None:
    """Without runs under build/pnr/: rewrite only what this track derives from
    another track's results, achieved_clock.csv (post-synthesis clocks from
    results/synth), from the committed summary and campaign records.  This is
    what a change of results/synth asks for (pnr/check_pnr.py, checks 1 and 3c)."""
    summary = RESULTS_DIR / "pnr_summary.csv"
    if not summary.exists():
        sys.exit("no place-and-route runs under build/pnr/ and no results/pnr/pnr_summary.csv "
                 "(run pnr/run_pnr.py first)")
    rows = read_csv(summary)
    raw = RESULTS_DIR / "raw"
    out = []
    for camp in sorted((p.name for p in raw.iterdir() if (p / "campaign.json").exists()),
                       key=lambda n: (n != "ladder", n)):
        record = json.loads(read(raw / camp / "campaign.json"))
        if not camp.startswith("ladder") or "ladder_ps" not in record or record.get("retired"):
            continue
        rtl = json.loads(read(raw / camp / "rtl_hashes.json"))
        global ladder_record
        saved = ladder_record
        ladder_record = lambda campaign="ladder", _r=record: _r  # noqa: E731
        try:
            out += achieved_rows(rows, manifest, camp, rtl=rtl)
        finally:
            ladder_record = saved
    write_csv(RESULTS_DIR / "achieved_clock.csv", out)
    assert_clean([RESULTS_DIR / "achieved_clock.csv"])
    print(f"no runs under build/pnr/: rewrote {RESULTS_DIR.relative_to(REPO_ROOT)}/achieved_clock.csv from the "
          "committed summary, campaign records and results/synth; nothing else changed")


def main() -> None:
    manifest = load_manifest()
    if not campaign_dirs():
        refresh_committed(manifest)
        return
    rows = collect_rows(manifest)
    if not rows:
        sys.exit("no place-and-route runs under build/pnr/ (run pnr/run_pnr.py first)")
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    scrub = make_scrubber()
    outputs = []
    write_csv(RESULTS_DIR / "pnr_summary.csv", rows)
    outputs.append(RESULTS_DIR / "pnr_summary.csv")
    ach = [a for camp in ladder_campaigns() for a in achieved_rows(rows, manifest, camp)]
    if ach:
        write_csv(RESULTS_DIR / "achieved_clock.csv", ach)
        outputs.append(RESULTS_DIR / "achieved_clock.csv")
    sens = sensitivity_rows(rows)
    if sens:
        write_csv(RESULTS_DIR / "sensitivity.csv", sens)
        outputs.append(RESULTS_DIR / "sensitivity.csv")
    write_csv(RESULTS_DIR / "run_times.csv", run_time_rows(rows))
    outputs.append(RESULTS_DIR / "run_times.csv")
    power = [p for p in (power_row(r["_run_dir"], r["campaign"], r) for r in rows) if p]
    if power:
        write_csv(RESULTS_DIR / "power.csv", power)
        outputs.append(RESULTS_DIR / "power.csv")
    outputs += copy_raw(rows, scrub)
    (RESULTS_DIR / "flow_record.txt").write_text(flow_record(rows, scrub))
    outputs.append(RESULTS_DIR / "flow_record.txt")
    place_dir = RESULTS_DIR / "placement"
    if place_dir.exists():
        shutil.rmtree(place_dir)
    figs = figure_runs(rows)
    if figs:
        lef = layout.read_lef_sizes(Path(os.environ["SAED32_ROOT"]) / "lib" / "stdcell_rvt" / "lef"
                                    / "saed32nm_rvt_1p9m.lef")
        for r in figs:
            ext = placement_extract(r, lef)
            wl_icc = float(r["wirelength_um"])
            wl_def = sum(ext["def_wirelength_um"].values())
            assert abs(wl_def - wl_icc) / wl_icc < 0.03, \
                f"{r['config']}: DEF wire length {wl_def:.0f} um vs IC Compiler {wl_icc:.0f} um"
            path = place_dir / f"{r['config']}_{r['_run_dir'].name.rsplit('_', 1)[1]}.json.gz"
            layout.write_json_gz(path, ext)
            outputs.append(path)
    assert_clean(outputs)
    print(f"parsed {len(rows)} runs into {RESULTS_DIR.relative_to(REPO_ROOT)}/ "
          f"({sum(r['met'] == 'yes' for r in rows)} met), {len(figs)} placement extracts")


if __name__ == "__main__":
    main()
