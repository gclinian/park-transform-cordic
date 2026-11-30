"""A small four-state VCD reader and the per-edge signal extract of the waveforms.

:func:`parse` reads the subset of IEEE 1364 VCD that VCS and Xcelium write for
``tb_park_core``: scopes, ``$var`` declarations (aliases share an identifier
code), the time scale and scalar, vector and real value changes.  Paths are the
dotted scope names, so ``tb_park_core.dut.g_fold.u_trig.busy`` is the same
signal whether the simulator writes the generate block as its own scope
(Xcelium) or as part of a dotted scope name (VCS).

The RTL has no delays, so every signal changes only at a rising clock edge.
:func:`extract` therefore reduces a waveform to one value per edge: the value
a flip-flop captures at that edge, i.e. the last value before it
(docs/DESIGN.md 4.1).  It checks that reduction instead of assuming it, and
checks the edge numbering and every transfer against the testbench event log:

* edge ``k`` is the k-th rising edge of ``tb_park_core.clk``, and the
  testbench's own edge counter ``cycle`` reads ``k`` there;
* no extracted signal changes between edges;
* the edges where ``in_valid && in_ready && !rst`` hold are exactly the ``A``
  events, with the same fields, and the edges where ``out_valid && !rst``
  hold are exactly the ``O`` events, with the same ``u, v``.
"""
from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field
from typing import Iterator, Sequence

from rtlsim import Accept, Event, Output

TOP = "tb_park_core"
DUT = f"{TOP}.dut"
_UNITS_PS = {"s": 1e12, "ms": 1e9, "us": 1e6, "ns": 1e3, "ps": 1.0, "fs": 1e-3}
_SKIP_TO_END = {"$date", "$version", "$comment", "$timescale"}


class WaveformError(ValueError):
    """The waveform is malformed or disagrees with the event log."""


@dataclass(frozen=True)
class Var:
    path: str       # dotted hierarchical name
    width: int
    code: str       # VCD identifier code


@dataclass
class Vcd:
    timescale_ps: float
    variables: dict[str, Var]                                    # by path
    changes: dict[str, tuple[list[int], list[str]]] = field(default_factory=dict)  # by code

    def var(self, path: str) -> Var:
        try:
            return self.variables[path]
        except KeyError:
            raise WaveformError(f"{path} is not in the waveform") from None

    def history(self, path: str) -> tuple[list[int], list[str]]:
        """Change times and values (bit strings, MSB first) of ``path``."""
        return self.changes.get(self.var(path).code, ([], []))

    def sample(self, path: str, times: Sequence[int]) -> list[str]:
        """Value of ``path`` just before each of ``times``."""
        width = self.var(path).width
        stamps, values = self.history(path)
        out = []
        for t in times:
            i = bisect.bisect_left(stamps, t) - 1
            out.append(values[i] if i >= 0 else "x" * width)
        return out


# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------

def _until_end(tokens: Iterator[str]) -> list[str]:
    words = []
    for token in tokens:
        if token == "$end":
            return words
        words.append(token)
    raise WaveformError("unterminated VCD declaration")


def _timescale(words: list[str]) -> float:
    match = re.fullmatch(r"(1|10|100)\s*(s|ms|us|ns|ps|fs)", "".join(words))
    if match is None:
        raise WaveformError(f"unsupported $timescale {' '.join(words)!r}")
    return int(match.group(1)) * _UNITS_PS[match.group(2)]


def _normalise(value: str, width: int) -> str:
    """A VCD vector value as exactly ``width`` lower-case bits, MSB first."""
    value = value.lower()
    if len(value) < width:
        pad = "0" if value[0] in "01" else value[0]
        value = pad * (width - len(value)) + value
    return value[-width:]


def parse(text: str) -> Vcd:
    """Read a VCD file's text."""
    tokens = iter(text.split())
    scopes: list[str] = []
    variables: dict[str, Var] = {}
    widths: dict[str, int] = {}
    timescale = None
    for token in tokens:
        if token in _SKIP_TO_END:
            words = _until_end(tokens)
            if token == "$timescale":
                timescale = _timescale(words)
        elif token == "$scope":
            scopes.append(_until_end(tokens)[1])
        elif token == "$upscope":
            _until_end(tokens)
            scopes.pop()
        elif token == "$var":
            words = _until_end(tokens)
            width, code, name = int(words[1]), words[2], words[3]
            path = ".".join([*scopes, name])
            variables[path] = Var(path, width, code)
            widths[code] = width
        elif token == "$enddefinitions":
            _until_end(tokens)
            break
        else:
            raise WaveformError(f"unexpected token {token!r} in the VCD header")
    if timescale is None:
        raise WaveformError("the VCD has no $timescale")

    vcd = Vcd(timescale, variables)
    time = 0
    for token in tokens:
        head = token[0]
        if head == "#":
            time = int(token[1:])
        elif head == "$":
            if token == "$comment":
                _until_end(tokens)
        elif head in "bBrR":
            code = next(tokens)
            value = token[1:] if head in "bB" else token
            if head in "bB" and code in widths:
                value = _normalise(value, widths[code])
            _record(vcd, code, time, value)
        else:
            _record(vcd, token[1:], time, head.lower())
    return vcd


def _record(vcd: Vcd, code: str, time: int, value: str) -> None:
    stamps, values = vcd.changes.setdefault(code, ([], []))
    stamps.append(time)
    values.append(value)


# --------------------------------------------------------------------------
# Edges and values
# --------------------------------------------------------------------------

def rising_edges(vcd: Vcd, clock: str) -> list[int]:
    """Times of the 0 -> 1 transitions of ``clock``."""
    stamps, values = vcd.history(clock)
    return [t for t, prev, now in zip(stamps[1:], values, values[1:]) if prev == "0" and now == "1"]


def to_int(bits: str, signed: bool) -> int | None:
    """Integer value of a bit string, ``None`` when any bit is x or z."""
    if any(b not in "01" for b in bits):
        return None
    value = int(bits, 2)
    return value - (1 << len(bits)) if signed and bits[0] == "1" else value


def off_edge_changes(vcd: Vcd, paths: Sequence[str], edges: Sequence[int]) -> list[tuple[str, int]]:
    """Changes of ``paths`` at a time that is neither 0 nor a rising edge."""
    allowed = {0, *edges}
    return [(p, t) for p in paths for t in vcd.history(p)[0] if t not in allowed]


# --------------------------------------------------------------------------
# Signal selection
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class SignalSpec:
    """One row of a waveform figure."""
    label: str
    path: str
    width: int
    signed: bool = False
    radix: str = "dec"             # "dec" or "hex" for buses; ignored for 1-bit rows
    qualifier: str | None = None   # label of the 1-bit row that marks valid values
    group: str = "interface"       # "interface" or "internal"


# Interface rows of tb_park_core: (name, signed, radix, qualifier).
INPUTS = [("rst", False, "dec", None), ("in_valid", False, "dec", None),
          ("in_ready", False, "dec", None), ("mode", False, "dec", "in_valid"),
          ("theta", False, "hex", "in_valid"), ("x", True, "dec", "in_valid"),
          ("y", True, "dec", "in_valid")]
OUTPUTS = [("out_valid", False, "dec", None), ("u", True, "dec", "out_valid"),
           ("v", True, "dec", "out_valid")]
# Internal control signals, picked by name in the core's hierarchy: valid bits
# of register stages (valid_*, vld[k]), the folded engine's busy/done flags and
# its iteration counter.
CONTROL_NAME = re.compile(r"valid_\w+|vld\[\d+\]|busy|done|cnt")
ENGINE_OUT = f"{DUT}.trig_valid"
_INDEXED = re.compile(r"(.*)\[(\d+)\]")


def _interface(vcd: Vcd, rows) -> list[SignalSpec]:
    return [SignalSpec(name, f"{TOP}.{name}", vcd.var(f"{TOP}.{name}").width, signed, radix,
                       qualifier) for name, signed, radix, qualifier in rows]


def _thin(paths: list[str]) -> list[str]:
    """Of each indexed group ``name[k]`` keep the first two, the middle and the
    last element; other paths stay."""
    groups: dict[str, list[tuple[int, str]]] = {}
    for p in paths:
        m = _INDEXED.fullmatch(p)
        if m:
            groups.setdefault(m.group(1), []).append((int(m.group(2)), p))
    keep = set(p for p in paths if not _INDEXED.fullmatch(p))
    for members in groups.values():
        members.sort()
        picks = {0, 1, len(members) // 2, len(members) - 1}
        keep |= {members[i][1] for i in picks if i < len(members)}
    return [p for p in paths if p in keep]


def _short(path: str) -> str:
    return ".".join(path.split(".")[-2:]) if path.count(".") > 2 else path.split(".")[-1]


def internal_signals(vcd: Vcd, datapath: bool = True) -> list[SignalSpec]:
    """Control signals inside the core: engine first, then the engine output
    valid and the datapath's valid bits, in declaration order.  Without
    ``datapath`` (the rotator cores, docs/DESIGN.md 9.2, whose ``u_dp`` idles
    with constant inputs) only the engine's own signals."""
    inner = [p for p in vcd.variables
             if p.startswith(DUT + ".") and p.count(".") > 2
             and CONTROL_NAME.fullmatch(p.rsplit(".", 1)[1])]
    engine = [p for p in inner if ".u_dp." not in p]
    paths = _thin(engine)
    if datapath:
        paths += ([ENGINE_OUT] if ENGINE_OUT in vcd.variables else []) + [
            p for p in inner if ".u_dp." in p]
    return [SignalSpec(_short(p), p, vcd.variables[p].width, group="internal") for p in paths]


def select_signals(vcd: Vcd, datapath: bool = True) -> list[SignalSpec]:
    """Figure rows in data-flow order: inputs, internal control, outputs."""
    return (_interface(vcd, INPUTS) + internal_signals(vcd, datapath)
            + _interface(vcd, OUTPUTS))


# --------------------------------------------------------------------------
# Extract and its checks
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Extract:
    """Per-edge values of the selected signals, edges ``0 .. len(values) - 1``."""
    signals: list[SignalSpec]
    values: dict[str, list[int | None]]      # by label
    first_edge_ps: float
    period_ps: float


def _edge_times(vcd: Vcd, last_edge: int) -> list[int]:
    edges = rising_edges(vcd, f"{TOP}.clk")
    if len(edges) <= last_edge:
        raise WaveformError(f"the waveform has {len(edges)} rising edges, the event log "
                            f"reaches edge {last_edge}")
    edges = edges[:last_edge + 1]
    periods = {b - a for a, b in zip(edges, edges[1:])}
    if len(periods) > 1:
        raise WaveformError(f"the clock period varies: {sorted(periods)}")
    counter = [to_int(b, False) for b in vcd.sample(f"{TOP}.cycle", edges)]
    if counter != list(range(len(edges))):
        raise WaveformError("rising edge k of clk is not testbench edge k")
    return edges


def _check_transfers(values: dict[str, list[int | None]], events: Sequence[Event]) -> None:
    rst, in_valid, in_ready, out_valid = (values[n] for n in ("rst", "in_valid", "in_ready",
                                                               "out_valid"))
    edges = range(len(rst))
    accepts = [k for k in edges if rst[k] == 0 and in_valid[k] == 1 and in_ready[k] == 1]
    outputs = [k for k in edges if rst[k] == 0 and out_valid[k] == 1]
    logged_a = [e for e in events if isinstance(e, Accept)]
    logged_o = [e for e in events if isinstance(e, Output)]
    if accepts != [a.cycle for a in logged_a] or outputs != [o.cycle for o in logged_o]:
        raise WaveformError("transfer edges in the waveform differ from the event log")
    for a in logged_a:
        seen = tuple(values[n][a.cycle] for n in ("mode", "theta", "x", "y"))
        if seen != (a.mode, a.theta, a.x, a.y):
            raise WaveformError(f"edge {a.cycle}: waveform request {seen} differs from {a}")
    for o in logged_o:
        if (values["u"][o.cycle], values["v"][o.cycle]) != (o.u, o.v):
            raise WaveformError(f"edge {o.cycle}: waveform result differs from {o}")


def extract(vcd: Vcd, events: Sequence[Event], last_edge: int,
            datapath: bool = True) -> Extract:
    """Per-edge values of :func:`select_signals`, checked against ``events``."""
    edges = _edge_times(vcd, last_edge)
    signals = select_signals(vcd, datapath)
    late = off_edge_changes(vcd, [s.path for s in signals], edges)
    if late:
        raise WaveformError(f"signals change between clock edges: {late[:3]}")
    values = {s.label: [to_int(b, s.signed) for b in vcd.sample(s.path, edges)]
              for s in signals}
    _check_transfers(values, events)
    return Extract(signals, values, edges[0] * vcd.timescale_ps,
                   (edges[1] - edges[0]) * vcd.timescale_ps)


def _design_paths(vcd: Vcd) -> set[str]:
    """The core's signals and the testbench pins that drive or observe it
    (not testbench bookkeeping such as file handles)."""
    pins = {f"{TOP}.{name}" for name, *_ in [*INPUTS, *OUTPUTS, ("clk",)]}
    return {p for p in vcd.variables if p.startswith(DUT + ".") or p in pins}


def compare(a: Vcd, b: Vcd, last_edge: int) -> tuple[int, int, list[str]]:
    """Sample every design signal the two waveforms share at edges ``0 .. last_edge``.

    Returns the number of shared signals, of edges compared and the paths whose
    samples or widths differ.
    """
    shared = sorted(_design_paths(a) & _design_paths(b))
    times_a = rising_edges(a, f"{TOP}.clk")[:last_edge + 1]
    times_b = rising_edges(b, f"{TOP}.clk")[:last_edge + 1]
    if len(times_a) != len(times_b):
        raise WaveformError(f"{len(times_a)} and {len(times_b)} edges to compare")
    differ = [p for p in shared if a.var(p).width != b.var(p).width
              or a.sample(p, times_a) != b.sample(p, times_b)]
    return len(shared), len(times_a), differ
