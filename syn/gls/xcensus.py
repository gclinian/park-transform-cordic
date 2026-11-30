"""Unknown (X) flip-flop states of a gate-level run, from its VCD dump.

The synthesised netlist's data registers have no reset (docs/DESIGN.md 4.1),
so in a gate-level simulation they hold X until something is clocked into
them.  This module finds every flip-flop of a netlist (instances of the
library's sequential cells, located through the module hierarchy) and reads
the value of its output net at every rising clock edge from a VCD file of the
testbench, which dumps the nets of the netlist modules but not the inside of
the cells.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

_MODULE = re.compile(r"^module\s+(\w+)\s*\(.*?\);(.*?)^endmodule", re.S | re.M)
_INSTANCE = re.compile(r"^\s*(\w+)\s+(\S+)\s*\((.*)\)\s*$", re.S)
_PIN = re.compile(r"\.(\w+)\(\s*([^(){}]*?)\s*\)")
_DECLARATIONS = ("input", "output", "inout", "wire", "assign")
_UNIT_PS = {"fs": 1e-3, "ps": 1, "ns": 1e3, "us": 1e6}


@dataclass(frozen=True)
class Flop:
    scope: str      # instance path below the top module, "/"-separated, "" for the top itself
    name: str       # cell instance name, e.g. a_l1_reg_15_
    net: str        # net on its Q pin (QN when Q is open), e.g. a_l1[15]

    @property
    def path(self) -> str:
        """Instance path below the top module: ``g_lut_u_trig/a_l1_reg_15_``."""
        return f"{self.scope}/{self.name}" if self.scope else self.name

    def vcd_key(self, dut_scope: str) -> tuple[str, str]:
        """(VCD scope, signal) of the output net, the DUT instantiated at ``dut_scope``."""
        return vcd_key(dut_scope, self.scope, self.net)


def vcd_key(dut_scope: str, scope: str, net: str) -> tuple[str, str]:
    """(VCD scope, signal) of a net of the netlist module instance at ``scope``."""
    return (".".join([dut_scope, *scope.split("/")]) if scope else dut_scope, net)


@dataclass(frozen=True)
class Cell:
    scope: str                  # instance path of the enclosing module, "" for the top
    name: str
    type: str
    pins: dict[str, str]        # pin -> connected net (empty when open)

    @property
    def path(self) -> str:
        return f"{self.scope}/{self.name}" if self.scope else self.name


def netlist_cells(netlist: str, top: str = "park_core") -> list[Cell]:
    """Every library-cell instance below ``top`` in a structural netlist."""
    modules: dict[str, list[tuple[str, str, dict[str, str]]]] = {}
    for name, body in _MODULE.findall(netlist):
        modules[name] = [(m.group(1), m.group(2), dict(_PIN.findall(m.group(3))))
                         for m in map(_INSTANCE.match, body.split(";"))
                         if m and m.group(1) not in _DECLARATIONS]
    cells: list[Cell] = []

    def walk(module: str, scope: str) -> None:
        for cell, inst, pins in modules[module]:
            if cell in modules:
                walk(cell, f"{scope}/{inst}" if scope else inst)
            else:
                cells.append(Cell(scope, inst, cell, pins))

    walk(top, "")
    return cells


def netlist_flops(netlist: str, sequential_cells: set[str], top: str = "park_core") -> list[Flop]:
    """Every instance of a sequential cell below ``top`` in a structural netlist."""
    return [Flop(c.scope, c.name, c.pins.get("Q") or c.pins["QN"])
            for c in netlist_cells(netlist, top) if c.type in sequential_cells]


@dataclass(frozen=True)
class _Var:
    width: int
    bits: tuple[tuple[str, str, int], ...]     # (scope, signal, index from the MSB)


def _vcd_vars(header: str) -> dict[str, _Var]:
    """VCD identifier -> its width and the 1-bit signals it carries."""
    out: dict[str, _Var] = {}
    scopes: list[str] = []
    for words in map(str.split, header.splitlines()):
        if not words:
            continue
        if words[0] == "$scope":
            scopes.append(words[2])
        elif words[0] == "$upscope":
            scopes.pop()
        elif words[0] == "$var":
            width, ident, name = int(words[2]), words[3], words[4]
            scope = ".".join(scopes)
            span = re.fullmatch(r"\[(\d+)(?::(\d+))?\]", words[5]) if len(words) > 6 else None
            if span is None:
                bits = ((scope, name, 0),) if width == 1 else ()
            elif span.group(2) is None:
                bits = ((scope, f"{name}[{span.group(1)}]", 0),)
            else:
                msb, lsb = int(span.group(1)), int(span.group(2))
                step = -1 if msb >= lsb else 1
                bits = tuple((scope, f"{name}[{bit}]", pos)
                             for pos, bit in enumerate(range(msb, lsb + step, step)))
            if bits:
                previous = out.get(ident)
                out[ident] = _Var(width, (previous.bits if previous else ()) + bits)
    return out


def _bit(value: str, width: int, pos: int) -> str:
    """Bit ``pos`` (from the MSB) of a VCD vector value, extended to ``width``
    the VCD way: with x or z when the leftmost given bit is x or z, else 0."""
    fill = value[0] if value[0] in "xz" else "0"
    return value.rjust(width, fill)[pos]


def read_vcd(path: Path, wanted: set[tuple[str, str]]) -> tuple[dict[tuple[str, str], list[tuple[int, str]]], float]:
    """Value changes ``[(time, value)]`` of the ``(scope, signal)`` pairs in
    ``wanted`` (1-bit nets, ``name`` or ``name[bit]`` as in the netlist), and
    the VCD time unit in ps."""
    header, body = path.read_text().split("$enddefinitions", 1)
    unit = re.search(r"\$timescale\s+(\d+)\s*(\w+)", header)
    unit_ps = int(unit.group(1)) * _UNIT_PS[unit.group(2)]
    wanted_vars = {}
    for ident, var in _vcd_vars(header).items():
        bits = tuple(b for b in var.bits if b[:2] in wanted)
        if bits:
            wanted_vars[ident] = _Var(var.width, bits)
    changes: dict[tuple[str, str], list[tuple[int, str]]] = {key: [] for key in wanted}
    time = 0
    for line in map(str.strip, body.splitlines()):
        if not line or line[0] == "$":
            continue
        if line[0] == "#":
            time = int(line[1:])
            continue
        value, ident = line[1:].split() if line[0] in "bB" else (line[0], line[1:])
        var = wanted_vars.get(ident)
        if var is not None:
            for scope, signal, pos in var.bits:
                changes[(scope, signal)].append((time, _bit(value.lower(), var.width, pos)))
    return changes, unit_ps


def rising_edges(changes: list[tuple[int, str]]) -> list[int]:
    """Times of the 0 -> 1 transitions of a clock."""
    edges, previous = [], "x"
    for when, value in changes:
        if value == "1" and previous == "0":
            edges.append(when)
        previous = value
    return edges


def unknown_matrix(changes: dict[tuple[str, str], list[tuple[int, str]]], dut_scope: str,
                   flops: list[Flop], edge_times: list[int]) -> np.ndarray:
    """Boolean (flop, edge) matrix: the flip-flop's output is X or Z when the
    edge samples it, i.e. its last change strictly before the edge (none: X)."""
    edges = np.asarray(edge_times, dtype=np.int64)
    out = np.ones((len(flops), len(edges)), dtype=bool)
    for row, flop in enumerate(flops):
        history = changes[flop.vcd_key(dut_scope)]
        if not history:
            continue
        times = np.array([t for t, _ in history], dtype=np.int64)
        unknown = np.array([v in "xz" for _, v in history], dtype=bool)
        last = np.searchsorted(times, edges, side="left") - 1
        out[row] = np.where(last < 0, True, unknown[np.maximum(last, 0)])
    return out
