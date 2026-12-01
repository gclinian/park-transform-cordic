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

Output: results/gls/sdf_delay_check.csv.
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
_IOPATH = re.compile(r"\(IOPATH (?:\((posedge|negedge) (\w+)\)|(\w+)) (\w+) "
                     r"\(([-\d.]+):([-\d.]+):([-\d.]+)\) \(([-\d.]+):([-\d.]+):([-\d.]+)\)\)")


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
            out[head.group(2)][(pin, m.group(4), edge)] = PathDelay(round(1000 * float(m.group(7))),
                                                                    round(1000 * float(m.group(10))))
    return out


def _changes(history: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """(time, new value) of the 0 <-> 1 transitions of a signal."""
    out, previous = [], "x"
    for time, value in history:
        if value != previous and value in "01" and previous in "01":
            out.append((time, value))
        previous = value
    return out


def classify(paths: Delays, history: dict[str, list[tuple[int, str]]]) -> list[str]:
    """equal / other_edge / other for every isolated output transition of one
    cell with SDF paths ``paths``; ``history`` maps its pins to their value changes."""
    inputs = {pin for pin, _, _ in paths}
    # An input given for posedge only (a clock) triggers on its rising edge alone.
    clocks = {pin for pin in inputs if all(e == "posedge" for p, _, e in paths if p == pin)}
    events = sorted((t, pin, new) for pin in inputs for t, new in _changes(history.get(pin, []))
                    if not (pin in clocks and new == "0"))
    times = [e[0] for e in events]
    results = []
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
            measured = t_out - t_in
            pick = (lambda d: d.rise_ps if new_out == "1" else d.fall_ps)  # noqa: E731
            if abs(measured - pick(entry)) <= TOLERANCE_PS:
                results.append("equal")
            elif other is not None and abs(measured - pick(other)) <= TOLERANCE_PS:
                results.append("other_edge")
            else:
                results.append("other")
    return results


def check_config(cfg: Config, period_ps: int, requests: int) -> list[dict]:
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
    for cell in cells:
        history = {pin: changes[xcensus.vcd_key(glsim.DUT_SCOPE, cell.scope, net)]
                   for pin, net in cell.pins.items() if net}
        for outcome in classify(delays.get(cell.path, {}), history):
            counts[cell.type][outcome] += 1
    return [{"config": cfg.name, "cell": cell, "delays_checked": sum(c.values()),
             "equal_to_sdf": c["equal"], "equal_to_opposite_input_edge": c["other_edge"], "other": c["other"]}
            for cell, c in sorted(counts.items())]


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
        rows = [r for rs in pool.map(lambda c: check_config(c, period_ps, args.requests), configs) for r in rs]
    out = glslib.RESULTS / "sdf_delay_check.csv"
    glslib.write_csv(out, rows)
    glslib.assert_clean([out])
    for cfg in configs:
        mine = [r for r in rows if r["config"] == cfg.name]
        total = sum(r["delays_checked"] for r in mine)
        print(f"{cfg.name}: {total} delays, {sum(r['equal_to_sdf'] for r in mine)} equal to the SDF, "
              f"{sum(r['equal_to_opposite_input_edge'] for r in mine)} equal to the opposite input edge")


if __name__ == "__main__":
    main()
