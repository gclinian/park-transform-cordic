#!/usr/bin/env python3
"""Activity-based power and energy per transform of the synthesised netlists.

    python syn/gls/power.py [CONFIG ...] [--jobs N] [--stream-transforms N] [--duty-ticks N]

CONFIG defaults to glslib.TRACK_CONFIGS.  Switching activity
is recorded as SAIF from the SDF-annotated gate-level simulation of
syn/gls/timing.py's build, clocked at the common period, for two workloads:

  stream  continuous stream at the core's own initiation interval: requests
          offered on every cycle, seeded unit-disk vectors and uniform phase
          codes, modes mixed (tests/test_random.py's unit-disk generator,
          seed unit_disk of params/manifest.json).  The SAIF window starts at
          the acceptance of request ceil(latency / II), when the pipeline is
          full, and ends at the acceptance of the last request: a whole number
          of initiation intervals, each with one input and one output transfer.
  duty    the robot control tick: one forward and one inverse transform at the
          start of every 1 / sample_rate_hz control period (params/robot.json),
          idle for the rest of it.  The inputs are a slice of consecutive
          ticks of the committed closed-loop trace (results/robot/trace_<config>
          _rtl.csv of the configuration without -hold0, else trace_float.csv)
          from the middle of the lift, re-quantised as robot/backends.py does.
          A lead-in tick, then --duty-ticks ticks inside the SAIF window.

The simulator reads a library forward SAIF (lib2saif of the cell library)
before it records, so each SAIF holds state- and path-dependent activity: for
example how often a flip-flop's clock rose with D equal to Q and with D
different from Q, which the library charges differently.  Without it Design
Compiler has to take the pins of a cell as independent and computes such
condition probabilities from each pin's static probability.  To show how much
that matters, the stream is recorded a second time without the forward SAIF
(workload stream_toggles: toggle counts and static probabilities only) and
analysed the same way; every other number uses the state-dependent SAIF.

Each run's events must equal the RTL run's (the RTL built with the design's
HOLD_COEF).  Design Compiler then reads each
SAIF onto the same netlist (syn/gls/dc_power.tcl): same library, operating
conditions, wire-load model and constraints as the synthesis run.  Every power
number is an ESTIMATE from gate-level switching activity with pre-layout
wire-load parasitics at the slow corner (ss0p95v125c), ideal clock (no clock
tree).

Totals.  DC's report_power leaves out nets driven by input ports.  The total
here adds the clock net's switching power (the flip-flops' clock pins and the
wire-load model's clock wire, charged every cycle) to DC's total; the
switching power of the data input nets, charged by whatever drives the core,
is reported in its own column and not added.  Energy per transform = total
power x clock period x II.

Blocks.  Per top-level block, energy per transform in the stream is split into
leakage, idle dynamic power (the block's dynamic power in the duty workload,
which is idle but for two transforms per tick) and the data-dependent rest.
The datapath block's input-port toggles per transform (cores with the
datapath) and those of every port of park_core are counted from the stream
SAIF.

Parts.  dc_power.tcl puts every leaf cell into one part (multipliers,
datapath sums, the logic and the register after the rotation, input logic,
rotation chain and registers, other logic and registers; see its head) and
reports each part's power; energy_parts.csv gives each part's power and, in
the stream, energy per transform, plus the clock net as a part of its own.

Outputs: results/gls/power.csv, power_blocks.csv, block_energy.csv,
datapath_inputs.csv, port_toggles.csv, energy_parts.csv, power_record.json
and the scrubbed DC reports in results/gls/raw/<config>/.
"""
from __future__ import annotations

import argparse
import platform
import json
import math
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import glslib
import glsim
import rtlsim
from parkfx import Config, decode, park_int, quantize

STREAM_TRANSFORMS = 5000
DUTY_TICKS = 8
SAIF_INSTANCE = f"{glsim.TB_TOP}/dut"
DC_POWER_TCL = Path(__file__).with_name("dc_power.tcl")
ROBOT_PARAMS = glslib.ROOT / "params" / "robot.json"
ROBOT_RESULTS = glslib.ROOT / "results" / "robot"
BASIS = ("estimate: DC report_power, gate-level switching activity, pre-layout wire-load "
         "parasitics, slow corner ss0p95v125c, ideal clock (no clock tree); total = DC total "
         "+ clock-net switching")
VECTORLESS_BASIS = "estimate: DC vectorless (default toggle rate 0.1, static probability 0.5)"
REPORTS = ("power_vectorless", "power_vectorless_medium", "input_nets_vectorless", "clock_nets", "wire_load",
           "power_stream", "power_hier_stream", "input_nets_stream", "saif_stream", "parts_stream",
           "power_duty", "power_hier_duty", "input_nets_duty", "saif_duty", "parts_duty", "parts", "area",
           "power_stream_toggles", "saif_stream_toggles", "parts_stream_toggles")
# The stream recorded without the library forward SAIF (net toggle counts and
# static probabilities only), for comparison.
TOGGLES_ONLY = "stream_toggles"
# Wall-clock limit of one SAIF run: recording state- and path-dependent
# activity makes the runs several times slower than plain toggle counting.
SAIF_RUN_TIMEOUT_S = 4 * 3600.0
# Largest relative difference allowed between the sum of the parts and
# report_power's total of the same workload (each prints about 5 digits).
PARTS_TOLERANCE = 0.005
DATAPATH_DESIGN = "park_datapath"     # the shared datapath of every architecture (docs/DESIGN.md 3.2)


@dataclass
class Workload:
    name: str
    commands: list[tuple]
    first_edge: int            # SAIF window: clock cycles first_edge .. stop_edge - 1
    stop_edge: int
    transforms: int            # transforms accepted inside the window
    source: str


# --------------------------------------------------------------------------
# Workloads
# --------------------------------------------------------------------------

def stream_commands(n: int) -> list[tuple]:
    """``n`` unit-disk requests at full rate (tests/test_random.py's generator, gap 0)."""
    import test_random
    req = test_random.stream_part("unit_disk", n // 2, 0)
    rows = zip(req["mode"], req["theta"], req["x"], req["y"], req["gap"])
    return [("R", rtlsim.STREAM_RESET_EDGES), *(("T", *map(int, r)) for r in rows), ("D",)]


def stream_workload(cfg: Config, n: int, rtl_events: list) -> Workload:
    accepts = [e.cycle for e in rtl_events if isinstance(e, rtlsim.Accept)]
    if len(accepts) != n or {b - a for a, b in zip(accepts, accepts[1:])} != {cfg.ii}:
        raise SystemExit(f"{cfg.name}: the RTL stream is not accepted at II = {cfg.ii}")
    first = math.ceil(cfg.latency / cfg.ii)
    return Workload("stream", stream_commands(n), accepts[first], accepts[-1], n - 1 - first,
                    f"{n} unit-disk requests at full rate, seed unit_disk")


def robot_trace(cfg: Config) -> Path:
    """The closed-loop trace of the configuration (without -hold0, which
    changes no value), else the float model's."""
    base = cfg.base.name if hasattr(cfg, "base") else cfg.name
    own = ROBOT_RESULTS / f"trace_{base}_rtl.csv"
    return own if own.is_file() else ROBOT_RESULTS / "trace_float.csv"


def robot_requests(cfg: Config, ticks: int) -> tuple[list[tuple[tuple, tuple]], dict]:
    """(forward, inverse) request fields of ``ticks`` consecutive trace ticks
    from mid-lift, quantised like robot/backends.py; and provenance."""
    from robot.backends import angle_code
    from robot.frames import inverse_park
    params = json.loads(ROBOT_PARAMS.read_text())
    drive, trajectory = params["drive"], params["trajectory"]
    pole_pairs = params["motor_arm"]["pole_pairs"]
    start_s = trajectory["lift_start_s"] + trajectory["lift_duration_s"] / 2
    first = round(start_s * params["timing"]["sample_rate_hz"])
    trace = robot_trace(cfg)
    rows = glslib.read_csv(trace)[first:first + ticks]
    pairs, matched = [], 0
    for row in rows:
        theta_e = pole_pairs * float(row["theta_rad"])
        code = angle_code(theta_e)
        i_alpha, i_beta = inverse_park(float(row["id_true_a"]), float(row["iq_true_a"]), theta_e)
        fwd = (0, code, quantize(i_alpha / drive["current_base_a"]), quantize(i_beta / drive["current_base_a"]))
        inv = (1, code, quantize(float(row["vd_cmd_v"]) / drive["voltage_base_v"]),
               quantize(float(row["vq_cmd_v"]) / drive["voltage_base_v"]))
        pairs.append((fwd, inv))
        if row.get("theta_code") and int(row["theta_code"]) != code:
            raise SystemExit(f"{trace.name}: phase code of t = {row['time_s']} s does not match")
        matched += _reproduces_feedback(cfg, fwd, row, drive["current_base_a"])
    rtl_trace = trace.name.endswith("_rtl.csv")
    provenance = {"trace": glslib.relative(trace), "trace_sha256": glslib.sha256_file(trace),
                  "first_tick": first, "first_tick_s": start_s, "ticks": ticks,
                  # The float model's trace holds unquantised feedback: nothing to reproduce.
                  "forward_feedback_reproduced": f"{matched}/{len(rows)}" if rtl_trace else "n/a (float trace)"}
    return pairs, provenance


def _reproduces_feedback(cfg: Config, fwd: tuple, row: dict, base: float) -> bool:
    """True when the integer oracle on the re-quantised forward request gives
    the i_d, i_q feedback the trace recorded (7 significant digits)."""
    if not row.get("id_fb_a"):
        return False
    u, v = park_int(cfg, *fwd)[:2]
    return all(math.isclose(decode(code) * base, float(row[col]), rel_tol=1e-6, abs_tol=1e-9)
               for code, col in ((u, "id_fb_a"), (v, "iq_fb_a")))


def tick_cycles(period_ps: int) -> int:
    rate = json.loads(ROBOT_PARAMS.read_text())["timing"]["sample_rate_hz"]
    return round(1e12 / rate / period_ps)


def duty_commands(cfg: Config, pairs: list[tuple[tuple, tuple]], cycles: int) -> list[tuple]:
    """Per tick: forward request, drain, inverse request, drain, idle to the tick's end.
    A request plus its drain take 1 + latency edges."""
    idle = cycles - 2 * (1 + cfg.latency)
    commands: list[tuple] = [("R", rtlsim.STREAM_RESET_EDGES)]
    for fwd, inv in pairs:
        commands += [("T", *fwd, 0), ("D",), ("T", *inv, 0), ("D",), ("I", idle)]
    return commands + [("D",)]


def duty_window(cfg: Config, ticks: int, commands: list[tuple], rtl_events: list,
                cycles: int, provenance: dict) -> Workload:
    """The SAIF window of the duty workload: ``ticks`` whole ticks after the lead-in tick."""
    forward = [e.cycle for e in rtl_events if isinstance(e, rtlsim.Accept) and e.mode == 0]
    if {b - a for a, b in zip(forward, forward[1:])} != {cycles}:
        raise SystemExit(f"{cfg.name}: forward requests are not {cycles} cycles apart")
    source = (f"{ticks} robot ticks of {cycles} cycles, 2 transforms each, from "
              f"{provenance['trace']} at t = {provenance['first_tick_s']} s (after 1 lead-in tick)")
    return Workload("duty", commands, forward[1], forward[1 + ticks], 2 * ticks, source)


# --------------------------------------------------------------------------
# Design Compiler power analysis
# --------------------------------------------------------------------------

def power_dir(cfg: Config) -> Path:
    return glslib.BUILD / "power" / cfg.name


def netlist_library(cfg: Config, period_ps: int) -> str:
    """Target library of the synthesis run that wrote ``cfg``'s netlist (run_info.txt)."""
    info = dict(line.split("=", 1) for line in
                (glslib.netlist_dir(cfg, period_ps) / "run_info.txt").read_text().splitlines())
    return info["library"]


def lib_forward_saif(library: str) -> Path:
    """The library forward SAIF of ``library`` (Design Compiler's lib2saif),
    which the simulator reads before it records switching activity, so that
    the SAIF carries state- and path-dependent counts (gls_clock.sv).  Written
    once per library into build/gls/power/ and reused."""
    out = glslib.BUILD / "power" / f"{library}.fwd.saif"
    if out.is_file() and saif_direction(out.read_text(errors="replace")[:4096]) == "forward":
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    work = out.with_suffix(".work")
    work.mkdir(exist_ok=True)
    script = ("set_app_var search_path [list . [file join $::env(SAED32_ROOT) lib stdcell_rvt db_nldm]]; "
              f"set_app_var target_library {{{library}.db}}; set_app_var link_library {{* {library}.db}}; "
              f"lib2saif -output {{{out}}} {{{library}.db}}; exit")
    argv = ["dc_shell", "-no_home_init", "-no_local_init", "-x", script]
    with open(work / "lib2saif.log", "w") as handle:
        subprocess.run(argv, cwd=work, stdout=handle, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                       timeout=600)
    if not out.is_file() or saif_direction(out.read_text(errors="replace")[:4096]) != "forward":
        raise SystemExit(f"lib2saif wrote no forward SAIF for {library}; see {work / 'lib2saif.log'}")
    return out


def saif_direction(text: str) -> str:
    """DIRECTION of a SAIF file ("forward" for a library forward SAIF,
    "backward" for recorded activity), or "" when it has none."""
    m = re.search(r'\(DIRECTION\s+"(\w+)"\)', text)
    return m.group(1) if m else ""


_SAIF_COND = re.compile(r"\bCOND\b")          # not COND_DEFAULT
_SAIF_IOPATH = re.compile(r"\bIOPATH\b")


def saif_dependency_counts(text: str) -> dict[str, int]:
    """Number of state-dependent (COND) and path-dependent (IOPATH) entries in
    a recorded SAIF file; both are 0 when it holds net toggle counts only."""
    return {"cond_entries": len(_SAIF_COND.findall(text)), "iopath_entries": len(_SAIF_IOPATH.findall(text))}


def saif_path(cfg: Config, workload: str) -> Path:
    return power_dir(cfg) / f"{workload}.saif"


def dc_power(cfg: Config, period_ps: int, workloads: list[str]) -> Path:
    files = glslib.netlist_files(cfg, period_ps)
    info = dict(line.split("=", 1) for line in
                (glslib.netlist_dir(cfg, period_ps) / "run_info.txt").read_text().splitlines())
    out = power_dir(cfg) / "reports"
    pairs = " ".join("{" + f"{w} {saif_path(cfg, w)}" + "}" for w in workloads)
    script = (f"set NETLIST {{{files['v']}}}; set SDC {{{files['sdc']}}}; "
              f"set LIB_NAME {{{info['library']}}}; set SAIF_INSTANCE {{{SAIF_INSTANCE}}}; "
              f"set WORKLOADS {{{pairs}}}; set OUT_DIR {{{out}}}; source {{{DC_POWER_TCL}}}")
    argv = ["dc_shell", "-no_home_init", "-no_local_init", "-x", script]
    log = power_dir(cfg) / "dc.log"
    info_file = out / "run_info.txt"
    info_file.unlink(missing_ok=True)
    with open(log, "w") as handle:
        subprocess.run(argv, cwd=power_dir(cfg), stdout=handle, stderr=subprocess.STDOUT,
                       stdin=subprocess.DEVNULL, timeout=1800)
    if not info_file.is_file() or "status=done" not in info_file.read_text():
        raise SystemExit(f"{cfg.name}: Design Compiler power run failed; see {log}")
    (power_dir(cfg) / "command.json").write_text(json.dumps({"argv": argv}, indent=1) + "\n")
    return out


_UNIT_UW = {"pW": 1e-6, "nW": 1e-3, "uW": 1.0, "mW": 1e3, "W": 1e6}
_GROUPS = ("clock_network", "register", "combinational", "sequential", "memory", "io_pad", "black_box")


def parse_power(text: str) -> dict[str, float]:
    """report_power summary in uW: internal, switching, dynamic, leakage and
    total power, the dynamic power (internal + switching) of each power group,
    and that of all groups but the clock network (data switching)."""
    def value(label: str) -> float:
        m = re.search(re.escape(label) + r"\s*=\s*([-\d.e+]+)\s*(pW|nW|uW|mW|W)\b", text)
        return float(m.group(1)) * _UNIT_UW[m.group(2)]
    total = re.search(r"^Total\s+([-\d.e+]+) (\w+)\s+([-\d.e+]+) (\w+)\s+([-\d.e+]+) (\w+)\s+([-\d.e+]+) (\w+)",
                      text, re.M)
    internal_unit, switching_unit = _UNIT_UW[total.group(2)], _UNIT_UW[total.group(4)]
    out = {"internal_uw": value("Cell Internal Power"), "switching_uw": value("Net Switching Power"),
           "dynamic_uw": value("Total Dynamic Power"), "leakage_uw": value("Cell Leakage Power")}
    out["total_uw"] = out["dynamic_uw"] + out["leakage_uw"]
    for group in _GROUPS:
        m = re.search(rf"^{group}\s+([-\d.e+]+)\s+([-\d.e+]+)\s+([-\d.e+]+)\s+([-\d.e+]+)", text, re.M)
        out[f"{group}_dynamic_uw"] = (float(m.group(1)) * internal_unit + float(m.group(2)) * switching_unit
                                      if m else 0.0)
    # Everything but the clock pins, from the group table, which prints small
    # values with more digits than the summary does.
    out["data_dynamic_uw"] = sum(out[f"{g}_dynamic_uw"] for g in _GROUPS if g != "clock_network")
    return out


def parse_power_hier(text: str) -> list[dict]:
    """report_power -hierarchy rows: instance, design, switching, internal,
    leakage and total in uW (leakage is printed in the leakage unit, pW)."""
    leak_unit = _UNIT_UW[re.search(r"Leakage Power Units = 1(\w+)", text).group(1)]
    rows = []
    for m in re.finditer(r"^(\s*)(\S+)(?: \((\S+)\))?\s+([-\d.e+]+)\s+([-\d.e+]+)\s+([-\d.e+]+)\s+"
                         r"([-\d.e+]+)\s+([\d.]+)\s*$", text, re.M):
        rows.append({"instance": m.group(2), "design": m.group(3) or m.group(2),
                     "depth": len(m.group(1)) // 2, "switching_uw": float(m.group(4)),
                     "internal_uw": float(m.group(5)), "leakage_uw": float(m.group(6)) * leak_unit,
                     "total_uw": float(m.group(7))})
    return rows


def parse_saif_coverage(text: str) -> dict[str, str]:
    """report_saif: user-annotated share of nets, ports and pins, and the
    number of switching-activity conflicts (PWR-19)."""
    out = {}
    for kind in ("Nets", "Ports", "Pins"):
        m = re.search(rf"^\s*{kind}\s+(\d+)\(([\d.]+)%\)\s+(\d+)\(([\d.]+)%\)\s+(\d+)\(([\d.]+)%\)\s+(\d+)",
                      text, re.M)
        out[f"saif_{kind.lower()}_annotated_pct"] = m.group(2)
        out[f"saif_{kind.lower()}_default_pct"] = m.group(4)
        out[f"saif_{kind.lower()}_propagated_pct"] = m.group(6)
    conflicts = re.search(r"There are (\d+) switching activity information conflicts", text)
    out["saif_conflicts"] = conflicts.group(1) if conflicts else "0"
    return out


_NET_ROW = re.compile(r"^(\S+)\s+([\d.]+)\s+([\d.]+)\s+([-\d.e+]+)\s+([-\d.e+]+)(?:\s+[a-z]+)?\s*$", re.M)


def parse_net_power(text: str) -> dict[str, dict[str, float]]:
    """report_power -net rows: net -> total net load (fF) and switching power (uW)."""
    unit = _UNIT_UW[re.search(r"Dynamic Power Units = 1(\w+)", text).group(1)]
    rows = {m.group(1): {"load_ff": float(m.group(2)), "switching_uw": float(m.group(5)) * unit}
            for m in _NET_ROW.finditer(text)}
    total = re.search(r"^Total \((\d+) nets?\)", text, re.M)
    if total is None or int(total.group(1)) != len(rows):
        raise SystemExit("report_power -net: the rows do not add up to the Total line")
    return rows


_CLOCK_NET = re.compile(r"^clock_net (\S+) port (\S+) load_pins (\d+) total_capacitance_max_ff ([\d.]+) "
                        r"pin_capacitance_max_ff ([\d.]+)$", re.M)


def parse_clock_nets(text: str) -> list[dict]:
    """clock_nets.rpt of dc_power.tcl: each clock net, its load pins, its
    capacitance (wire-load wire plus the pins' nominal capacitance) and that
    of its pins alone (fF); and, when the report holds report_net's table,
    its Load and LoadUR columns (fF, two decimals): the nominal load and the
    load with every pin at the upper end of its rise-capacitance range."""
    out = []
    for m in _CLOCK_NET.finditer(text):
        row = {"net": m.group(1), "port": m.group(2), "load_pins": int(m.group(3)),
               "total_ff": float(m.group(4)), "pins_ff": float(m.group(5))}
        table = re.search(rf"^{re.escape(m.group(1))}\s+\d+\s+\d+\s+([\d.]+)\s+([\d.]+)\s", text, re.M)
        if table:
            row.update({"net_load_ff": float(table.group(1)), "net_load_upper_rise_ff": float(table.group(2))})
        out.append(row)
    return out


# report_net prints two decimals, report_power three.
NET_LOAD_TOLERANCE_FF = 0.011


def input_net_power(nets: dict[str, dict[str, float]], clocks: list[dict]) -> dict[str, float]:
    """Switching power (uW) of the clock nets and of the other input-port nets;
    the clock nets' load as report_power charges it, its wire-load wire part,
    and its pins as report_power charges them and at their nominal
    capacitance (fF).  The wire part is the same in every capacitance figure
    of the net (total_capacitance_max minus the pins' nominal capacitance);
    report_power charges the pins at the upper end of their Liberty
    rise-capacitance range (report_net's LoadUR), which is checked."""
    names = {c["net"] for c in clocks}
    if not names or not names <= set(nets):
        raise SystemExit("the input-net power report has no row for a clock net")
    load = sum(nets[n]["load_ff"] for n in names)
    wire = sum(c["total_ff"] - c["pins_ff"] for c in clocks)
    for c in clocks:
        if "net_load_ff" not in c:
            continue
        if abs(c["net_load_ff"] - c["total_ff"]) > NET_LOAD_TOLERANCE_FF:
            raise SystemExit(f"clock net {c['net']}: report_net's load {c['net_load_ff']} fF differs from "
                             f"total_capacitance_max {c['total_ff']} fF")
        if abs(c["net_load_upper_rise_ff"] - nets[c["net"]]["load_ff"]) > NET_LOAD_TOLERANCE_FF:
            raise SystemExit(f"clock net {c['net']}: report_power's load {nets[c['net']]['load_ff']} fF is not "
                             f"report_net's upper rise load {c['net_load_upper_rise_ff']} fF")
    return {
        "clock_net_switching_uw": sum(nets[n]["switching_uw"] for n in names),
        "data_input_nets_switching_uw": sum(r["switching_uw"] for n, r in nets.items() if n not in names),
        "clock_net_load_ff": load,
        "clock_net_wire_ff": wire,
        "clock_net_pins_ff": load - wire,
        "clock_net_pins_nominal_ff": sum(c["pins_ff"] for c in clocks),
    }


def parse_wire_load(text: str) -> dict:
    """report_wire_load: model name, largest fanout of its table, and the slope
    (length per extra fanout) that extrapolates beyond it."""
    rows = re.findall(r"^\s+(\d+)\s+[\d.]+\s*$", text, re.M)
    return {"model": re.search(r"Wire load model:\s+(\S+)", text).group(1),
            "table_max_fanout": max(map(int, rows)),
            "slope": float(re.search(r"Slope\s+:\s+([\d.]+)", text).group(1))}


_SAIF_TOKEN = re.compile(r"\(|\)|[^\s()]+")


def saif_toggle_counts(text: str, instance: str) -> dict[str, int]:
    """Toggle count (TC) of every net declared directly in the SAIF instance
    ``instance``, a "/"-separated path from the file's top instance."""
    want = instance.split("/")
    tokens = iter(_SAIF_TOKEN.findall(text))
    scope: list[str] = []
    stack: list[str] = []
    counts: dict[str, int] = {}
    for token in tokens:
        if token == ")":
            if stack.pop() == "INSTANCE":
                scope.pop()
            continue
        if token != "(":
            continue
        head = next(tokens)
        if head == "INSTANCE":
            scope.append(next(tokens))
        elif head == "TC" and stack and stack[-1].startswith("net:") and scope == want:
            counts[stack[-1][4:]] = int(next(tokens))
        elif stack and stack[-1] == "NET":
            head = "net:" + head.replace("\\", "")
        stack.append(head)
    return counts


def module_ports(netlist: str, module: str) -> dict[str, tuple[str, int]]:
    """Ports of ``module`` in a gate-level netlist -> (direction, width in bits),
    in declaration order."""
    found = re.search(rf"^module\s+{re.escape(module)}\s*\(.*?\);(.*?)^endmodule", netlist, re.S | re.M)
    if found is None:
        raise SystemExit(f"module {module} is not in the netlist")
    ports: dict[str, tuple[str, int]] = {}
    for m in re.finditer(r"^\s*(input|output)\s+(?:\[(\d+):(\d+)\]\s*)?([^;]+);", found.group(1), re.M):
        width = abs(int(m.group(2)) - int(m.group(3))) + 1 if m.group(2) else 1
        ports.update((name.strip(), (m.group(1), width)) for name in m.group(4).split(","))
    return ports


def module_inputs(netlist: str, module: str) -> dict[str, int]:
    """Input ports of ``module`` in a gate-level netlist -> width in bits."""
    return {name: width for name, (direction, width) in module_ports(netlist, module).items()
            if direction == "input"}


_PART = re.compile(r"^part (\w+) kind (\S+) cells (\d+) area_um2 ([\d.]+)$", re.M)
_PART_POWER = re.compile(r"^part (\w+) kind (\S+) cells (\d+) \|(.*)$", re.M)
_VALUE = r"([-\d.e+]+)\s*(pW|nW|uW|mW|W)"
_PART_TOTALS = re.compile(rf"Totals \((\d+) cells?\)\s+{_VALUE}\s+{_VALUE}\s+{_VALUE}\s+\([^)]*\)\s+{_VALUE}")


def parse_parts(text: str) -> dict[str, dict]:
    """parts.rpt of dc_power.tcl: part -> kind, cells and cell area (um^2)."""
    return {m.group(1): {"kind": m.group(2), "cells": int(m.group(3)), "area_um2": float(m.group(4))}
            for m in _PART.finditer(text)}


def parse_parts_power(text: str) -> dict[str, dict]:
    """parts_<workload>.rpt: part -> kind, cells with power data, internal,
    switching (of the nets the part's cells drive) and leakage power (uW);
    zeros for an empty part."""
    out = {}
    for m in _PART_POWER.finditer(text):
        totals = _PART_TOTALS.search(m.group(4))
        if totals is None and m.group(4).strip():
            raise SystemExit(f"cannot read the power of part {m.group(1)}: {m.group(4).strip()}")
        value = (lambda i: float(totals.group(i)) * _UNIT_UW[totals.group(i + 1)]) if totals else (lambda i: 0.0)
        out[m.group(1)] = {"kind": m.group(2), "cells": int(totals.group(1)) if totals else 0,
                           "internal_uw": value(2), "switching_uw": value(4), "leakage_uw": value(8)}
    return out


# --------------------------------------------------------------------------
# Rows
# --------------------------------------------------------------------------

def committed_vectorless(cfg: Config, period_ps: int) -> dict[str, float] | None:
    """DC's vectorless estimate in the committed synthesis results, in uW."""
    row = glslib.committed_synthesis_row(cfg, period_ps)
    if row is None:
        return None
    return {"dynamic_uw": float(row["est_power_dynamic_uw"]), "leakage_uw": float(row["est_power_leakage_uw"]),
            "total_uw": float(row["est_power_total_uw"])}


def fmt(value: float | None, digits: int = 1) -> str:
    return "" if value is None else f"{value:.{digits}f}"


SAIF_COLUMNS = ("saif_nets_annotated_pct", "saif_nets_default_pct", "saif_nets_propagated_pct",
                "saif_ports_annotated_pct", "saif_ports_default_pct", "saif_ports_propagated_pct",
                "saif_pins_annotated_pct", "saif_pins_default_pct", "saif_pins_propagated_pct",
                "saif_conflicts")


def with_clock_net(power: dict) -> dict[str, float | None]:
    """Dynamic and total power including the clock net's switching power;
    None when the clock net was not analysed."""
    clock = power.get("clock_net_switching_uw")
    if clock is None:
        return {"dynamic_uw": None, "total_uw": None}
    return {"dynamic_uw": power["dynamic_uw"] + clock, "total_uw": power["total_uw"] + clock}


def energy_columns(cfg: Config, period_ps: int, power: dict, window: Workload | None) -> dict[str, str]:
    """Stream: energy per transform = power x clock period x II (total and its
    dynamic part, clock net included).  Duty: energy per control tick = power x
    tick length."""
    ns = period_ps / 1000
    full = with_clock_net(power)
    stream = window is not None and window.name.startswith("stream")
    duty = window is not None and window.name == "duty"
    tick_cycles = (window.stop_edge - window.first_edge) * 2 / window.transforms if duty else 0
    return {
        "est_energy_per_transform_pj": fmt(full["total_uw"] * ns * cfg.ii / 1000, 2) if stream else "",
        "est_dynamic_energy_per_transform_pj": fmt(full["dynamic_uw"] * ns * cfg.ii / 1000, 2) if stream else "",
        "est_energy_per_tick_nj": fmt(full["total_uw"] * ns * tick_cycles / 1e6, 2) if duty else "",
    }


def power_row(cfg: Config, period_ps: int, workload: str, source: str, power: dict,
              window: Workload | None = None, coverage: dict | None = None,
              basis: str = BASIS) -> dict:
    """One row of power.csv.  ``power`` holds DC's report_power summary (uW),
    and the input-net power of :func:`input_net_power` when it was analysed."""
    cycles = window.stop_edge - window.first_edge if window else None
    full = with_clock_net(power)
    return {
        "config": cfg.name, "workload": workload, "activity_source": source,
        "clock_period_ps": period_ps, "ii": cfg.ii, "latency": cfg.latency,
        "window_cycles": cycles if cycles is not None else "",
        "window_us": fmt(cycles * period_ps / 1e6, 3) if cycles else "",
        "transforms_in_window": window.transforms if window else "",
        "cycles_per_transform": fmt(cycles / window.transforms, 1) if window else "",
        # report_power's own scope: cells, and nets driven inside the core.
        "est_internal_uw": fmt(power.get("internal_uw")),
        "est_switching_uw": fmt(power.get("switching_uw")),
        "est_dc_dynamic_uw": fmt(power["dynamic_uw"]),
        "est_leakage_uw": fmt(power["leakage_uw"]),
        "est_dc_total_uw": fmt(power["total_uw"]),
        # Nets driven by input ports: the clock net is added to the totals.
        "est_clock_net_switching_uw": fmt(power.get("clock_net_switching_uw")),
        "est_dynamic_uw": fmt(full["dynamic_uw"]),
        "est_total_uw": fmt(full["total_uw"]),
        # Three decimals: idle groups dissipate fractions of a uW.
        "est_clock_network_dynamic_uw": fmt(power.get("clock_network_dynamic_uw"), 3),
        "est_register_dynamic_uw": fmt(power.get("register_dynamic_uw"), 3),
        "est_combinational_dynamic_uw": fmt(power.get("combinational_dynamic_uw"), 3),
        "est_data_dynamic_uw": fmt(power.get("data_dynamic_uw"), 3),
        "est_data_input_nets_switching_uw": fmt(power.get("data_input_nets_switching_uw"), 3),
        "est_clock_net_load_ff": fmt(power.get("clock_net_load_ff"), 3),
        "est_clock_net_wire_ff": fmt(power.get("clock_net_wire_ff"), 3),
        # The clock pins as report_power charges them (upper end of the Liberty
        # rise-capacitance range) and at their nominal capacitance.
        "est_clock_net_pins_ff": fmt(power.get("clock_net_pins_ff"), 3),
        "est_clock_net_pins_nominal_ff": fmt(power.get("clock_net_pins_nominal_ff"), 3),
        **energy_columns(cfg, period_ps, power, window),
        **(coverage or dict.fromkeys(SAIF_COLUMNS, "")),
        "basis": basis,
    }


def block_rows(cfg: Config, workload: str, hier: list[dict]) -> list[dict]:
    top = hier[0]["total_uw"]
    return [{"config": cfg.name, "workload": workload, "instance": h["instance"], "design": h["design"],
             "depth": h["depth"], "est_switching_uw": fmt(h["switching_uw"]),
             "est_internal_uw": fmt(h["internal_uw"]), "est_leakage_uw": fmt(h["leakage_uw"]),
             "est_total_uw": fmt(h["total_uw"]), "share_pct": fmt(100 * h["total_uw"] / top)}
            for h in hier]


def block_energy_rows(cfg: Config, period_ps: int, stream: list[dict], duty: list[dict]) -> list[dict]:
    """Energy per transform of each top-level block in the stream (pJ), split
    into leakage, idle dynamic (the block's dynamic power in the duty workload,
    idle but for two transforms per tick) and the data-dependent rest."""
    pj = period_ps / 1000 * cfg.ii / 1000          # uW -> pJ per transform
    idle = {h["instance"]: h for h in duty}
    rows = []
    for h in (h for h in stream if h["depth"] == 1):
        idle_dynamic = idle[h["instance"]]["switching_uw"] + idle[h["instance"]]["internal_uw"]
        parts = {"leakage": h["leakage_uw"] * pj, "idle_dynamic": idle_dynamic * pj,
                 "data_dependent": (h["switching_uw"] + h["internal_uw"] - idle_dynamic) * pj}
        rows.append({"config": cfg.name, "instance": h["instance"], "design": h["design"], "ii": cfg.ii,
                     "clock_period_ps": period_ps,
                     "est_stream_share_pct": fmt(100 * h["total_uw"] / stream[0]["total_uw"]),
                     "est_energy_per_transform_pj": fmt(sum(parts.values()), 2),
                     **{f"est_{k}_pj": fmt(v, 2) for k, v in parts.items()}})
    return rows


def port_toggle_rows(cfg: Config, netlist: str, saif: str, transforms: int) -> list[dict]:
    """Toggles per transform of every port of park_core in the stream
    window, counted from the SAIF (measured).  The outputs u, v are the
    output register's own nets."""
    counts = saif_toggle_counts(saif, SAIF_INSTANCE)
    rows = []
    for port, (direction, width) in module_ports(netlist, "park_core").items():
        bits = [port] if width == 1 else [f"{port}[{i}]" for i in range(width)]
        missing = [b for b in bits if b not in counts]
        if missing:
            raise SystemExit(f"{cfg.name}: no toggle count of park_core/{missing[0]} in the SAIF")
        toggles = sum(counts[b] for b in bits)
        rows.append({"config": cfg.name, "workload": "stream", "port": port, "direction": direction,
                     "width": width, "toggles": toggles, "transforms_in_window": transforms,
                     "toggles_per_transform": fmt(toggles / transforms, 2)})
    return rows


def energy_part_rows(cfg: Config, period_ps: int, workload: str, parts: dict[str, dict],
                     areas: dict[str, dict], power: dict) -> list[dict]:
    """Power of every part of dc_power.tcl and of the clock net (uW) and, in
    the stream, energy per transform (pJ).  The parts must add up to
    report_power's total of the same workload within PARTS_TOLERANCE."""
    dynamic = sum(p["internal_uw"] + p["switching_uw"] for p in parts.values())
    leakage = sum(p["leakage_uw"] for p in parts.values())
    for what, got, want in (("dynamic", dynamic, power["dynamic_uw"]), ("leakage", leakage, power["leakage_uw"])):
        if abs(got - want) > PARTS_TOLERANCE * want:
            raise SystemExit(f"{cfg.name} {workload}: the parts' {what} power {got:.1f} uW differs from "
                             f"report_power's {want:.1f} uW")
    total = power["total_uw"] + power["clock_net_switching_uw"]
    pj = period_ps / 1000 * cfg.ii / 1000 if workload.startswith("stream") else None
    rows = []
    entries = [(name, p["kind"], p["cells"], areas[name]["area_um2"], p["internal_uw"], p["switching_uw"],
                p["leakage_uw"]) for name, p in parts.items()]
    entries.append(("clock_net", "clock net", 0, 0.0, 0.0, power["clock_net_switching_uw"], 0.0))
    for name, kind, cells, area, internal, switching, leak in entries:
        part_total = internal + switching + leak
        rows.append({"config": cfg.name, "workload": workload, "part": name, "kind": kind, "cells": cells,
                     "area_um2": fmt(area, 2), "est_internal_uw": fmt(internal, 3),
                     "est_switching_uw": fmt(switching, 3), "est_leakage_uw": fmt(leak, 3),
                     "est_total_uw": fmt(part_total, 3),
                     "est_energy_per_transform_pj": fmt(part_total * pj, 3) if pj else "",
                     "est_share_pct": fmt(100 * part_total / total, 1)})
    return rows


def datapath_input_rows(cfg: Config, netlist: str, block: dict, saif: str, transforms: int) -> list[dict]:
    """Toggles per transform of every input port of the datapath block in the
    stream window, counted from the SAIF (measured)."""
    counts = saif_toggle_counts(saif, f"{SAIF_INSTANCE}/{block['instance']}")
    rows = []
    for port, width in module_inputs(netlist, block["design"]).items():
        bits = [port] if width == 1 else [f"{port}[{i}]" for i in range(width)]
        missing = [b for b in bits if b not in counts]
        if missing:
            raise SystemExit(f"{cfg.name}: no toggle count of {block['instance']}/{missing[0]} in the SAIF")
        toggles = sum(counts[b] for b in bits)
        rows.append({"config": cfg.name, "workload": "stream", "instance": block["instance"],
                     "design": block["design"], "port": port, "width": width, "toggles": toggles,
                     "transforms_in_window": transforms, "toggles_per_transform": fmt(toggles / transforms, 2)})
    return rows


@dataclass
class ConfigResult:
    power: list[dict]
    blocks: list[dict]
    block_energy: list[dict]
    datapath_inputs: list[dict]
    port_toggles: list[dict]
    energy_parts: list[dict]
    meta: dict


def analyse(cfg: Config, period_ps: int, reports: Path, windows: dict[str, Workload]) -> ConfigResult:
    """Rows of every output file from the Design Compiler reports and the SAIF files."""
    read = lambda name: (reports / f"{name}.rpt").read_text()  # noqa: E731
    clocks = parse_clock_nets(read("clock_nets"))
    rows = []
    committed = committed_vectorless(cfg, period_ps)
    if committed:
        rows.append(power_row(cfg, period_ps, "vectorless", "DC vectorless, synthesis run "
                              "(results/synth/synth_summary.csv); input-port nets not analysed",
                              committed, basis=VECTORLESS_BASIS))
    vectorless_nets = input_net_power(parse_net_power(read("input_nets_vectorless")), clocks)
    for effort, report in (("low", "power_vectorless"), ("medium", "power_vectorless_medium")):
        rows.append(power_row(cfg, period_ps, "vectorless", f"DC vectorless, this netlist reloaded, "
                              f"analysis effort {effort}", {**parse_power(read(report)), **vectorless_nets},
                              basis=VECTORLESS_BASIS + "; total = DC total + clock-net switching"))
    hier, parts = {}, []
    areas = parse_parts(read("parts"))
    for name, window in windows.items():
        power = {**parse_power(read(f"power_{name}")),
                 **input_net_power(parse_net_power(read(f"input_nets_{name}")), clocks)}
        kind = ("toggle counts and static probabilities only, for comparison" if name == TOGGLES_ONLY else
                "state- and path-dependent")
        rows.append(power_row(cfg, period_ps, name, f"SAIF ({kind}) of SDF-annotated gate-level simulation: "
                              f"{window.source}", power, window, parse_saif_coverage(read(f"saif_{name}"))))
        hier[name] = parse_power_hier(read(f"power_hier_{name}"))
        parts += energy_part_rows(cfg, period_ps, name, parse_parts_power(read(f"parts_{name}")), areas, power)
    # The rotator cores have no datapath: synthesis removes every cell of u_dp.
    datapath = next((h for h in hier["stream"] if h["depth"] == 1 and h["design"].startswith(DATAPATH_DESIGN)),
                    None)
    if (datapath is not None) != cfg.has_datapath:
        raise SystemExit(f"{cfg.name}: datapath block {'found' if datapath else 'missing'} in the power "
                         "hierarchy, against the architecture")
    netlist = glslib.netlist_files(cfg, period_ps)["v"].read_text()
    saif = saif_path(cfg, "stream").read_text()
    return ConfigResult(
        power=rows,
        blocks=[b for name in windows for b in block_rows(cfg, name, hier[name])],
        block_energy=block_energy_rows(cfg, period_ps, hier["stream"], hier["duty"]),
        datapath_inputs=(datapath_input_rows(cfg, netlist, datapath, saif, windows["stream"].transforms)
                         if datapath else []),
        port_toggles=port_toggle_rows(cfg, netlist, saif, windows["stream"].transforms),
        energy_parts=parts,
        meta={"clock_nets": clocks, "wire_load": parse_wire_load(read("wire_load")),
              "parts": areas})


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def run_config(cfg: Config, period_ps: int, simv: Path, stream_n: int, duty_ticks: int,
               pool: ThreadPoolExecutor, lib_saif: Path) -> ConfigResult:
    cycles = tick_cycles(period_ps)
    pairs, provenance = robot_requests(cfg, duty_ticks + 2)
    duty = duty_commands(cfg, pairs, cycles)
    stream_rtl = pool.submit(glsim.harness_events, cfg, stream_commands(stream_n))
    duty_rtl = pool.submit(glsim.harness_events, cfg, duty)
    stream = stream_workload(cfg, stream_n, stream_rtl.result())
    rtl = {"stream": stream_rtl.result(), "duty": duty_rtl.result(), TOGGLES_ONLY: stream_rtl.result()}
    windows = {"stream": stream,
               "duty": duty_window(cfg, duty_ticks, duty, rtl["duty"], cycles, provenance),
               TOGGLES_ONLY: Workload(TOGGLES_ONLY, stream.commands, stream.first_edge, stream.stop_edge,
                                      stream.transforms, stream.source + "; toggle counts only")}
    power_dir(cfg).mkdir(parents=True, exist_ok=True)
    sims = {name: pool.submit(glsim.with_license_retry, glsim.run_timing, cfg, simv, w.commands, period_ps,
                              saif=glsim.SaifWindow(saif_path(cfg, name), w.first_edge, w.stop_edge,
                                                    None if name == TOGGLES_ONLY else lib_saif),
                              timeout=SAIF_RUN_TIMEOUT_S)
            for name, w in windows.items()}
    checks = {}
    for name, future in sims.items():
        sim = future.result()
        check = glsim.check_run(cfg, windows[name].commands, sim.events, rtl[name])
        operational, at_reset = glsim.split_violations(sim.violations, sim.events, period_ps)
        if not check.ok or operational:
            raise SystemExit(f"{cfg.name} {name}: gate-level run differs from the RTL or violates "
                             f"timing ({check.difference or check.report.summary() if not check.ok else operational[0]})")
        dependency = saif_dependency_counts(saif_path(cfg, name).read_text())
        if bool(dependency["cond_entries"]) != (name != TOGGLES_ONLY):
            raise SystemExit(f"{cfg.name} {name}: the SAIF holds {dependency['cond_entries']} state-dependent "
                             "(COND) entries; every workload but the toggle-count comparison needs them, or "
                             "the power analysis treats every cell's pins as independent")
        checks[name] = {"events_equal_rtl": True, "scoreboard_ok": True,
                        "transactions": check.report.accepted,
                        "operational_timing_violations": len(operational),
                        "violations_at_reset_edges": len(at_reset),
                        "saif_cond_entries": dependency["cond_entries"],
                        "saif_iopath_entries": dependency["iopath_entries"]}
    # Through the pool, so that simulators and dc_shell together stay within --jobs.
    reports = pool.submit(dc_power, cfg, period_ps, list(windows)).result()
    result = analyse(cfg, period_ps, reports, windows)
    for name in REPORTS:
        out = glslib.RESULTS / "raw" / cfg.name / f"{name}.rpt"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(glsim.scrub_log((reports / f"{name}.rpt").read_text()))
    result.meta.update({"robot_slice": provenance, "runs": checks,
                        "windows": {n: {"first_edge": w.first_edge, "stop_edge": w.stop_edge,
                                        "transforms": w.transforms} for n, w in windows.items()}})
    return result


def record(configs: list[Config], period_ps: int, stream_n: int, duty_ticks: int, meta: dict) -> dict:
    first = power_dir(configs[0]) / "command.json"
    dc_version = (power_dir(configs[0]) / "reports" / "run_info.txt").read_text().split("dc_version=")[1].split()[0]
    return {
        "step": "activity-based power",
        "simulator": rtlsim.simulator_version("vcs"),
        "python": platform.python_version(),
        "design_compiler": dc_version,
        "basis": BASIS,
        "totals": "DC report_power leaves out nets driven by input ports; est_total_uw adds the "
                  "clock net's switching power (report_power -net -include_input_nets), the data "
                  "input nets' switching power is reported apart (est_data_input_nets_switching_uw) "
                  "and not added; high_fanout_net_threshold 0, so the clock net gets wire-load and "
                  "pin capacitance like every other net",
        "clock_period_ps": period_ps,
        "sources_sha256": glsim.simulated_sources_sha256(with_clock=True),
        "saif": "VCS $read_lib_saif(<library forward SAIF>), $set_gate_level_monitoring(\"on\"), "
                "$toggle_start/$toggle_stop/$toggle_report on tb_park_core.dut, SDF-annotated build of "
                "syn/gls/timing.py; the stream_toggles workload without $read_lib_saif",
        "lib_forward_saif": "dc_shell: lib2saif -output <library>.fwd.saif <library>.db (defaults: state- and "
                            "path-dependent, not rise/fall-separated path-dependent; PWR-44)",
        "dc_command_first_config": glslib.scrub(" ".join(json.loads(first.read_text())["argv"])),
        "stream_transforms": stream_n, "duty_ticks": duty_ticks,
        "duty_tick_cycles": tick_cycles(period_ps),
        "seeds": {"unit_disk": glslib.seeds()["unit_disk"]},
        "parameter_sets": {cfg.name: {**cfg.defines, "HOLD_COEF": cfg.hold_coef} for cfg in configs},
        "parts": "dc_power.tcl: every leaf cell in one part; logic parts by the cones of "
                 "syn/dc_synth.tcl taken in the order multipliers, datapath_sums, result_logic, "
                 "input_logic, rotation_logic, other_logic; flip-flops by name",
        "configs": meta,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("configs", nargs="*", help="configuration names (default: glslib.TRACK_CONFIGS)")
    parser.add_argument("--jobs", type=int, default=8, help="concurrent simulator and Design Compiler runs")
    parser.add_argument("--stream-transforms", type=int, default=STREAM_TRANSFORMS)
    parser.add_argument("--duty-ticks", type=int, default=DUTY_TICKS)
    args = parser.parse_args()
    configs = sorted(glslib.select_configs(args.configs), key=glslib.config_order)
    period_ps = glslib.common_period_ps()
    libraries = {netlist_library(cfg, period_ps) for cfg in configs}
    if len(libraries) != 1:
        raise SystemExit(f"the netlists were synthesised against different libraries: {sorted(libraries)}")
    lib_saif = lib_forward_saif(libraries.pop())
    with ThreadPoolExecutor(args.jobs) as pool, ThreadPoolExecutor(len(configs)) as per_config:
        simv = {cfg: pool.submit(glsim.timing_build, cfg, glslib.netlist_files(cfg, period_ps)) for cfg in configs}
        results = {cfg: per_config.submit(run_config, cfg, period_ps, simv[cfg].result(),
                                          args.stream_transforms, args.duty_ticks, pool, lib_saif)
                   for cfg in configs}
        done = {cfg: f.result() for cfg, f in results.items()}
    rows = [r for cfg in configs for r in done[cfg].power]
    tables = {"power.csv": rows,
              "power_blocks.csv": [b for cfg in configs for b in done[cfg].blocks],
              "block_energy.csv": [b for cfg in configs for b in done[cfg].block_energy],
              "datapath_inputs.csv": [d for cfg in configs for d in done[cfg].datapath_inputs],
              "port_toggles.csv": [d for cfg in configs for d in done[cfg].port_toggles],
              "energy_parts.csv": [d for cfg in configs for d in done[cfg].energy_parts]}
    for name, table in tables.items():
        glslib.write_csv(glslib.RESULTS / name, table)
    outputs = [glslib.RESULTS / n for n in (*tables, "power_record.json")]
    glslib.write_json(outputs[-1], record(configs, period_ps, args.stream_transforms, args.duty_ticks,
                                          {cfg.name: done[cfg].meta for cfg in configs}))
    glslib.assert_clean(outputs + sorted((glslib.RESULTS / "raw").rglob("*.rpt")))
    for row in rows:
        if row["workload"] != "vectorless":
            print(f"{row['config']:8s} {row['workload']:7s} total {row['est_total_uw']} uW, "
                  f"energy/transform {row['est_energy_per_transform_pj'] or '-'} pJ")


if __name__ == "__main__":
    main()
