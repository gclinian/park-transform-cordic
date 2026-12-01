#!/usr/bin/env python3
"""Do the SDF-annotated simulations use the delays Design Compiler wrote?

    python syn/gls/sdf_check.py [CONFIG ...] [--requests N] [--jobs N]

VCS reports how many SDF entries it annotated, not which delay a cell then
uses for which transition.  This script measures it.  For each configuration
it runs the SDF-annotated build of syn/gls/timing.py at the common clock with
a VCD dump, on a reset followed by the first N requests of the full-range
random part (offered at full rate), and compares every isolated cell delay in
the dump with the SDF.

A delay is isolated when exactly one input of the cell changed (0/1 to 1/0)
in the ISOLATION_PS before the output changed and the output did not change
in between; it is then the time from that input change to the output change.
Its SDF value is the max field of the IOPATH entry for that input pin, input
edge and output pin (rise or fall by the output's direction); for an entry
given for one input edge only (a flip-flop's posedge CLK) the trigger is the
last such edge.  Per cell type the result counts delays equal to the SDF value
(within 1 ps), delays equal to the value of the opposite input edge instead
(the cell model describes the path by input condition and output polarity,
not by input edge, so VCS can put both SDF edge entries of a pin onto the same
model path), and others.

The worst static paths.  For the worst register-to-register and input-to-
register path of each netlist (the reports of its Design Compiler run, as
timing.py reads them) the script lists every cell arc of the path: input pin
and edge (from the SDF's INTERCONNECT entries and the report's transitions),
output pin and transition, the SDF value the static timing used, the value of
the opposite input edge, and how the isolated transitions of that arc in the
same VCD were simulated.  The path's delay in simulation can be shorter than
the static one by the arcs the simulator times with the opposite input edge's
value (timing.py's period search can then pass below the static limit).

Outputs: results/gls/sdf_delay_check.csv, results/gls/sdf_path_check.csv.
"""
from __future__ import annotations

import argparse
import bisect
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import glslib
import glsim
import xcensus
from parkfx import Config

REQUESTS = 300
ISOLATION_PS = 400
TOLERANCE_PS = 1

_CELL = re.compile(r'\(CELLTYPE "(\w+)"\)\s*\(INSTANCE ([^)]*)\)')
# One triple serves rise and fall alike (DC writes it so for symmetric cells,
# e.g. "(IOPATH A Y (0.027:0.030:0.030))").
_IOPATH = re.compile(r"\(IOPATH (?:\((posedge|negedge) (\w+)\)|(\w+)) (\w+) "
                     r"\(([-\d.]+):([-\d.]+):([-\d.]+)\)(?: \(([-\d.]+):([-\d.]+):([-\d.]+)\))?\)")


@dataclass(frozen=True)
class PathDelay:
    rise_ps: int
    fall_ps: int


Delays = dict[tuple[str, str, str | None], PathDelay]     # (input pin, output pin, input edge)


def sdf_iopaths(sdf: str) -> dict[str, Delays]:
    """Instance -> {(input pin, output pin, input edge or None): max rise / fall delay in ps}."""
    out: dict[str, Delays] = defaultdict(dict)
    for block in re.split(r"\(CELL\s*(?=\(CELLTYPE)", sdf)[1:]:
        head = _CELL.search(block)
        if head is None or not head.group(2):
            continue
        for m in _IOPATH.finditer(block):
            edge, pin = (m.group(1), m.group(2)) if m.group(1) else (None, m.group(3))
            fall = m.group(10) if m.group(10) is not None else m.group(7)
            out[head.group(2)][(pin, m.group(4), edge)] = PathDelay(round(1000 * float(m.group(7))),
                                                                    round(1000 * float(fall)))
    return out


def _changes(history: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """(time, new value) of the 0 <-> 1 transitions of a signal."""
    out, previous = [], "x"
    for time, value in history:
        if value != previous and value in "01" and previous in "01":
            out.append((time, value))
        previous = value
    return out


@dataclass(frozen=True)
class Transition:
    """An isolated output transition of a cell: the input pin and edge that
    caused it, the output pin and its new value, the simulated delay, and the
    SDF values of that input edge and of the opposite one (ps, by the
    output's direction; None when the SDF has no entry for that edge)."""
    pin: str
    edge: str
    out_pin: str
    rise: bool
    measured_ps: int
    sdf_ps: int
    opposite_ps: int | None

    @property
    def outcome(self) -> str:
        if abs(self.measured_ps - self.sdf_ps) <= TOLERANCE_PS:
            return "equal"
        if self.opposite_ps is not None and abs(self.measured_ps - self.opposite_ps) <= TOLERANCE_PS:
            return "other_edge"
        return "other"


def isolated_transitions(paths: Delays, history: dict[str, list[tuple[int, str]]]) -> list[Transition]:
    """Every isolated output transition of one cell with SDF paths ``paths``
    that the SDF has an entry for; ``history`` maps its pins to their value changes."""
    inputs = {pin for pin, _, _ in paths}
    # An input given for posedge only (a clock) triggers on its rising edge alone.
    clocks = {pin for pin in inputs if all(e == "posedge" for p, _, e in paths if p == pin)}
    events = sorted((t, pin, new) for pin in inputs for t, new in _changes(history.get(pin, []))
                    if not (pin in clocks and new == "0"))
    times = [e[0] for e in events]
    out: list[Transition] = []
    for out_pin in sorted({o for _, o, _ in paths}):
        out_changes = _changes(history.get(out_pin, []))
        for index, (t_out, new_out) in enumerate(out_changes):
            last = bisect.bisect_left(times, t_out) - 1
            if last < 0:
                continue
            t_in, pin, new_in = events[last]
            if (last > 0 and times[last - 1] > t_in - ISOLATION_PS) or (index and out_changes[index - 1][0] > t_in):
                continue
            edge, opposite = ("posedge", "negedge") if new_in == "1" else ("negedge", "posedge")
            entry = paths.get((pin, out_pin, edge)) or paths.get((pin, out_pin, None))
            if entry is None:
                continue
            other = paths.get((pin, out_pin, opposite))
            pick = (lambda d: d.rise_ps if new_out == "1" else d.fall_ps)  # noqa: E731
            out.append(Transition(pin, edge, out_pin, new_out == "1", t_out - t_in, pick(entry),
                                  pick(other) if other is not None else None))
    return out


def classify(paths: Delays, history: dict[str, list[tuple[int, str]]]) -> list[str]:
    """equal / other_edge / other for every isolated output transition of one
    cell with SDF paths ``paths``; ``history`` maps its pins to their value changes."""
    return [t.outcome for t in isolated_transitions(paths, history)]


# --------------------------------------------------------------------------
# The worst static paths, arc by arc
# --------------------------------------------------------------------------

_INTERCONNECT = re.compile(r"\(INTERCONNECT (\S+) (\S+) \(")
# A pin line of report_timing -path full: "  u/U408/Y (XOR2X1_RVT)   0.116   1.809 f"
# (a "#", "*", "&" or "H" may follow the increment), or an input port "theta[0] (in)".
_POINT = re.compile(r"^\s+(\S+) \(([^)]+)\)\s+(-?[\d.]+)(?:\s+[#*&H])?\s+(-?[\d.]+)\s+([rf])\s*$")


_SETUP = re.compile(r"\(SETUP \((posedge|negedge) (\w+)\) \(posedge (\w+)\) \(([-\d.]+):([-\d.]+):([-\d.]+)\)\)")
_LIBRARY_SETUP = re.compile(r"library setup time\s+(-?[\d.]+)")


def sdf_setups(sdf: str) -> dict[str, dict[tuple[str, str], int]]:
    """Instance -> {(data pin, data edge): max SETUP value in ps} of the SDF's timing checks."""
    out: dict[str, dict[tuple[str, str], int]] = defaultdict(dict)
    for block in re.split(r"\(CELL\s*(?=\(CELLTYPE)", sdf)[1:]:
        head = _CELL.search(block)
        if head is None or not head.group(2):
            continue
        for m in _SETUP.finditer(block):
            out[head.group(2)][(m.group(2), m.group(1))] = round(1000 * float(m.group(6)))
    return out


def setup_row(cfg: Config, path: str, index: int, report: str, points: list[tuple[str, str, int, str]],
              setups: dict[str, dict[tuple[str, str], int]]) -> dict | None:
    """The setup check at the path's endpoint as a row of sdf_path_check.csv:
    the library setup time of the static report against the SDF's SETUP
    value for the data pin's transition (the simulator's check)."""
    pin, cell, _, edge = points[-1]
    instance, _, data_pin = pin.rpartition("/")
    library = _LIBRARY_SETUP.search(report)
    sdf = setups.get(instance, {}).get((data_pin, "posedge" if edge == "r" else "negedge"))
    if library is None or sdf is None:
        return None
    return {"config": cfg.name, "path": path, "arc": index, "instance": instance, "cell": cell,
            "from_pin": data_pin, "from_edge": "posedge" if edge == "r" else "negedge", "to_pin": "CLK",
            "to_transition": "setup check", "sta_incr_ps": round(-1000 * float(library.group(1))),
            "sdf_ps": sdf, "sdf_opposite_edge_ps": "", "sim_isolated": "", "sim_equal_sdf": "",
            "sim_equal_opposite_edge": "", "sim_other": "", "sim_applied": "setup check"}


def sdf_loads(sdf: str) -> dict[str, list[str]]:
    """Driver pin -> the load pins its INTERCONNECT entries name."""
    out: dict[str, list[str]] = defaultdict(list)
    for driver, load in _INTERCONNECT.findall(sdf):
        out[driver].append(load)
    return out


def path_points(report: str, cells: set[str] | None = None) -> list[tuple[str, str, int, str]]:
    """(pin, cell or "in", increment in ps, transition r/f) of the data path of
    the first path in a report_timing text, up to its data arrival time.
    With ``cells`` (instance paths of the library cells), pins of hierarchical
    module boundaries (zero increment, the module's name in brackets) are left out."""
    points = []
    for line in report.split("data arrival time", 1)[0].splitlines():
        m = _POINT.match(line)
        if m is None:
            continue
        instance = m.group(1).rpartition("/")[0]
        if cells is not None and m.group(2) != "in" and instance not in cells:
            continue
        points.append((m.group(1), m.group(2), round(1000 * float(m.group(3))), m.group(5)))
    return points


@dataclass(frozen=True)
class Arc:
    """One cell arc of a static path: ``instance`` from ``pin`` (edge) to
    ``out_pin`` (rise or fall), with the increment the static report gives it."""
    instance: str
    cell: str
    pin: str
    edge: str
    out_pin: str
    rise: bool
    sta_ps: int


def path_arcs(points: list[tuple[str, str, int, str]], loads: dict[str, list[str]]) -> list[Arc]:
    """The cell arcs of a path: each pin line after the first is the output
    of the next cell (its input pin is the load of the previous pin in the
    SDF), the launching flip-flop's output (from its clock pin) or the
    endpoint's data pin (no cell arc)."""
    arcs = []
    for (prev, _, _, prev_edge), (pin, cell, incr, edge) in zip(points, points[1:]):
        instance, _, out_pin = pin.rpartition("/")
        prev_instance, _, prev_pin = prev.rpartition("/")
        if pin in loads.get(prev, []):
            continue                                  # a wire into the endpoint (all INTERCONNECT delays are 0)
        if instance == prev_instance:
            in_pin = prev_pin                         # through the launching flip-flop
        else:
            inputs = [load.rpartition("/")[2] for load in loads.get(prev, [])
                      if load.rpartition("/")[0] == instance]
            if len(inputs) != 1:
                raise SystemExit(f"cannot tell which input of {instance} {prev} drives ({inputs})")
            in_pin = inputs[0]
        arcs.append(Arc(instance, cell, in_pin, "posedge" if prev_edge == "r" else "negedge", out_pin,
                        edge == "r", incr))
    return arcs


def arc_row(cfg: Config, path: str, index: int, arc: Arc, delays: Delays,
            transitions: list[Transition]) -> dict:
    """One row of sdf_path_check.csv: the arc's SDF values and how its
    isolated transitions in the VCD were simulated."""
    opposite = "negedge" if arc.edge == "posedge" else "posedge"
    pick = (lambda d: d.rise_ps if arc.rise else d.fall_ps)  # noqa: E731
    entry = delays.get((arc.pin, arc.out_pin, arc.edge)) or delays.get((arc.pin, arc.out_pin, None))
    other = delays.get((arc.pin, arc.out_pin, opposite))
    mine = [t for t in transitions if (t.pin, t.edge, t.out_pin, t.rise) == (arc.pin, arc.edge, arc.out_pin, arc.rise)]
    counts = {k: sum(t.outcome == k for t in mine) for k in ("equal", "other_edge", "other")}
    applied = ("sdf" if counts["equal"] and not counts["other_edge"] else
               "opposite" if counts["other_edge"] and not counts["equal"] else
               "both" if counts["equal"] else "not observed")
    return {"config": cfg.name, "path": path, "arc": index, "instance": arc.instance, "cell": arc.cell,
            "from_pin": arc.pin, "from_edge": arc.edge, "to_pin": arc.out_pin,
            "to_transition": "rise" if arc.rise else "fall", "sta_incr_ps": arc.sta_ps,
            "sdf_ps": pick(entry) if entry else "", "sdf_opposite_edge_ps": pick(other) if other else "",
            "sim_isolated": len(mine), "sim_equal_sdf": counts["equal"],
            "sim_equal_opposite_edge": counts["other_edge"], "sim_other": counts["other"],
            "sim_applied": applied}


def path_rows(cfg: Config, period_ps: int, sdf: str, delays: dict[str, Delays],
              transitions: dict[str, list[Transition]]) -> list[dict]:
    """Rows of sdf_path_check.csv for the worst reg-to-reg and in-to-reg path."""
    reports = glslib.netlist_dir(cfg, period_ps) / "reports"
    loads, setups = sdf_loads(sdf), sdf_setups(sdf)
    rows = []
    for path, name in (("reg2reg", "timing_reg2reg.rpt"), ("in2reg", "timing_in2reg.rpt")):
        report = reports / name
        if not report.is_file():
            continue
        text = report.read_text()
        first = "  Startpoint: " + text.split("  Startpoint: ", 1)[1] if "  Startpoint: " in text else ""
        points = path_points(first, set(delays) | set(setups))
        arcs = path_arcs(points, loads)
        for index, arc in enumerate(arcs):
            rows.append(arc_row(cfg, path, index, arc, delays.get(arc.instance, {}),
                                transitions.get(arc.instance, [])))
        setup = setup_row(cfg, path, len(arcs), first, points, setups)
        if setup is not None:
            rows.append(setup)
    return rows


def check_config(cfg: Config, period_ps: int, requests: int) -> tuple[list[dict], list[dict]]:
    files = glslib.netlist_files(cfg, period_ps)
    simv = glsim.timing_build(cfg, files)
    stream = glsim.random_commands(cfg)
    requests_at_full_rate = [("T", *c[1:5], 0) for c in stream if c[0] == "T"][:requests]
    commands = [stream[0], *requests_at_full_rate, ("D",)]
    vcd = glslib.BUILD / "vcd" / f"{cfg.name}-sdf-check.vcd"
    vcd.parent.mkdir(parents=True, exist_ok=True)
    glsim.run_timing(cfg, simv, commands, period_ps, vcd=vcd)
    cells = xcensus.netlist_cells(files["v"].read_text())
    delays = sdf_iopaths(files["sdf"].read_text())
    wanted = {xcensus.vcd_key(glsim.DUT_SCOPE, c.scope, net) for c in cells for net in c.pins.values() if net}
    changes, _ = xcensus.read_vcd(vcd, wanted)
    counts: dict[str, dict[str, int]] = defaultdict(lambda: {"equal": 0, "other_edge": 0, "other": 0})
    transitions: dict[str, list[Transition]] = {}
    for cell in cells:
        history = {pin: changes[xcensus.vcd_key(glsim.DUT_SCOPE, cell.scope, net)]
                   for pin, net in cell.pins.items() if net}
        transitions[cell.path] = isolated_transitions(delays.get(cell.path, {}), history)
        for t in transitions[cell.path]:
            counts[cell.type][t.outcome] += 1
    cell_rows = [{"config": cfg.name, "cell": cell, "delays_checked": sum(c.values()),
                  "equal_to_sdf": c["equal"], "equal_to_opposite_input_edge": c["other_edge"], "other": c["other"]}
                 for cell, c in sorted(counts.items())]
    return cell_rows, path_rows(cfg, period_ps, files["sdf"].read_text(), delays, transitions)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("configs", nargs="*", help="configuration names (default: glslib.TRACK_CONFIGS)")
    parser.add_argument("--requests", type=int, default=REQUESTS)
    parser.add_argument("--jobs", type=int, default=8, help="concurrent simulator runs")
    args = parser.parse_args()
    configs = sorted(glslib.select_configs(args.configs), key=glslib.config_order)
    period_ps = glslib.common_period_ps()
    with ThreadPoolExecutor(min(args.jobs, len(configs))) as pool:
        results = list(pool.map(lambda c: check_config(c, period_ps, args.requests), configs))
    rows = [r for cells, _ in results for r in cells]
    out = glslib.RESULTS / "sdf_delay_check.csv"
    glslib.write_csv(out, rows)
    paths = glslib.RESULTS / "sdf_path_check.csv"
    glslib.write_csv(paths, [r for _, arcs in results for r in arcs])
    glslib.assert_clean([out, paths])
    for cfg in configs:
        mine = [r for r in rows if r["config"] == cfg.name]
        total = sum(r["delays_checked"] for r in mine)
        print(f"{cfg.name}: {total} delays, {sum(r['equal_to_sdf'] for r in mine)} equal to the SDF, "
              f"{sum(r['equal_to_opposite_input_edge'] for r in mine)} equal to the opposite input edge")


if __name__ == "__main__":
    main()
