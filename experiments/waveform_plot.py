"""Timing diagrams drawn from the per-edge waveform extracts.

A value sampled at edge ``k`` (what the flops capture there) is drawn over the
interval ``[k - 1, k]``, so a transfer at edge ``k`` sits at the right end of
the high ``in_valid``/``in_ready`` or ``out_valid`` interval, where a vertical
line marks it: solid for an input transfer, dashed for an output transfer,
each tagged with the transaction number (adjacent tags that would overlap
share one tag ``#first–#last``).  Brackets above the rows give the latency of
the isolated request, the II of the first two burst requests (a start-up
interval: it begins before the first burst output) and the first-to-last burst
duration, all read from the event log.  A shaded band marks the rotation
cycles of every transaction of a CORDIC or rotator core, measured in the
waveform (:func:`rotation_cycles`), and a bracket gives their number for the
isolated request.  A valid bus segment shows its value where the value fits
and otherwise its transaction number; a new segment starts after every
transfer, and the bus is grey where it is not valid.  A folded core that
applies several micro-rotations per clock (``UNROLL`` > 1) gets one derived
row under its counter, ``UNROLL * cnt``: the first micro-rotation of the
cycle (docs/DESIGN.md 9.1); it is computed from ``cnt`` and is not an RTL
signal.  The table under the diagram lists every transaction in full.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Sequence

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.patches import Polygon, Rectangle
from matplotlib.ticker import MultipleLocator

from experiments import cycle_style as st
from experiments.waveform_vcd import SignalSpec
from parkfx import Config
from rtlsim import Accept, Event, Output

HI, LO = 0.22, 0.78          # signal levels inside a row; rows grow downwards
SLANT = 0.15                 # half-width of a bus transition, in edges
ROW_IN = 0.30                # inches per signal row
FONT = 9
SMALL = 8
TINY = 6.5                   # short labels (counter values, tags) that do not fit at SMALL
TINY_CHARS = 2
BUS_FONT = "DejaVu Sans Mono"   # narrow digits: a two-character label fits one edge
WIDTH_IN = 12.0
LEFT_IN, RIGHT_IN = 1.7, 0.3
OUT_LABEL_Y, IN_LABEL_Y, II_Y, SPAN_Y, TOP_Y = -0.5, -1.25, -2.15, -3.05, -3.7
OUTPUT_DASH = (0, (4, 2.5))


@dataclass(frozen=True)
class Transaction:
    """One request of the scenario: its fields, edges and result."""
    seq: int
    mode: int
    theta: int
    x: int
    y: int
    accept: int
    output: int
    u: int
    v: int

    @property
    def latency(self) -> int:
        return self.output - self.accept


@dataclass(frozen=True)
class AfterStartup:
    """II after start-up from the long measurement run of the same configuration."""
    ii: str              # "15", or "lo..hi" if it varies
    burst: int           # requests in that run's burst
    source: str          # e.g. "cycle.csv, VCS Q-2020.03"


@dataclass(frozen=True)
class Wave:
    """Everything a diagram needs for one configuration."""
    cfg: Config
    simulator: str
    signals: list[SignalSpec]
    values: dict[str, list[int | None]]
    transactions: list[Transaction]
    after_startup: AfterStartup | None = None

    @property
    def last_edge(self) -> int:
        return len(next(iter(self.values.values()))) - 1


def transactions(events: Sequence[Event]) -> list[Transaction]:
    """Accepted requests paired in order with their outputs (no mid-run reset)."""
    accepts = [e for e in events if isinstance(e, Accept)]
    outputs = [e for e in events if isinstance(e, Output)]
    if len(accepts) != len(outputs):
        raise ValueError(f"{len(accepts)} input and {len(outputs)} output transfers")
    return [Transaction(a.seq, a.mode, a.theta, a.x, a.y, a.cycle, o.cycle, o.u, o.v)
            for a, o in zip(accepts, outputs)]


def edges(n: int) -> str:
    return f"{n} edge" if n == 1 else f"{n} edges"


# --------------------------------------------------------------------------
# Rotation cycles, measured in the waveform
# --------------------------------------------------------------------------

_STAGE_VALID = re.compile(r".*\.vld\[(\d+)\]")


def _internal(wave: Wave, name: str) -> list[SignalSpec]:
    return [s for s in wave.signals if s.group == "internal" and s.label.rsplit(".", 1)[-1] == name]


def _last_stage_valid(wave: Wave) -> SignalSpec | None:
    """The valid bit of the last rotation stage: the highest ``vld[k]`` (stage
    ``P0``/``R0`` is ``vld[0]``, stage ``Pk``/``Rk`` registers rotation cycle k)."""
    stages = [(int(m.group(1)), s) for s in wave.signals if s.group == "internal"
              and (m := _STAGE_VALID.fullmatch(s.label))]
    return max(stages, key=lambda t: t[0])[1] if stages else None


def rotation_cycles(wave: Wave) -> list[int] | None:
    """Rotation cycles of every transaction, from the waveform alone:

    * folded core: the edges after its acceptance at which ``busy`` is sampled
      high (micro-rotations registered at each of them);
    * pipelined core: the k-th edge at which the last rotation stage's valid is
      sampled high belongs to the k-th accepted request (the stages are in
      order), and that stage registered the request's last rotation cycle one
      edge earlier: edge - acceptance - 1;
    * ``None`` for a core with neither signal (the LUT: no rotation).
    """
    busy = _internal(wave, "busy")
    if busy:
        values = wave.values[busy[0].label]
        out = []
        for t in wave.transactions:
            k = t.accept + 1
            while k <= wave.last_edge and values[k] == 1:
                k += 1
            out.append(k - t.accept - 1)
        return out
    last = _last_stage_valid(wave)
    if last is None:
        return None
    high = [k for k, v in enumerate(wave.values[last.label]) if v == 1]
    if len(high) != len(wave.transactions):
        raise ValueError(f"{last.label} is high at {len(high)} edges for "
                         f"{len(wave.transactions)} transactions")
    return [k - t.accept - 1 for k, t in zip(high, wave.transactions)]


def with_derived_rows(wave: Wave) -> Wave:
    """``wave`` with the row ``UNROLL * cnt`` under the counter of a folded core
    with ``UNROLL`` > 1 (the first micro-rotation the chain applies in that
    cycle; valid while ``busy``)."""
    u = wave.cfg.unroll
    counter, busy = _internal(wave, "cnt"), _internal(wave, "busy")
    if u == 1 or not counter or not busy:
        return wave
    cnt = counter[0]
    label = f"{u}\u00b7cnt (derived)"
    spec = SignalSpec(label, "", max(cnt.width, (u * (2 ** cnt.width - 1)).bit_length()),
                      qualifier=busy[0].label, group="derived")
    values = {**wave.values, label: [None if c is None else u * c for c in wave.values[cnt.label]]}
    at = wave.signals.index(cnt) + 1
    return replace(wave, signals=[*wave.signals[:at], spec, *wave.signals[at:]], values=values)


def cycle_numbers(txns: list[Transaction]) -> dict[str, int]:
    """Latency of the isolated request, II of the first two burst requests and the
    first-to-last burst duration, from the transactions of the scenario."""
    burst = txns[1:]
    return {"latency": txns[0].latency, "ii": burst[1].accept - burst[0].accept,
            "first": burst[0].accept, "last": burst[-1].output,
            "duration": burst[-1].output - burst[0].accept}


# --------------------------------------------------------------------------
# Rows
# --------------------------------------------------------------------------

def _span(k: int) -> tuple[float, float]:
    """Interval over which the value sampled at edge ``k`` is drawn (time 0 is
    half a period before edge 0)."""
    return (k - 1.0 if k > 0 else -0.5, float(k))


def _segments(values: list[int | None], valid: list[bool],
              breaks: frozenset[int] = frozenset()) -> list[tuple[float, float, int | None, bool]]:
    """Runs of equal (value, valid) as ``(x0, x1, value, valid)``; a run also
    ends at every edge in ``breaks`` (a transfer: the next value belongs to the
    next transaction even if it is equal)."""
    runs: list[list] = []
    for k, (value, ok) in enumerate(zip(values, valid)):
        x0, x1 = _span(k)
        if runs and runs[-1][2] == value and runs[-1][3] == ok and k - 1 not in breaks:
            runs[-1][1] = x1
        else:
            runs.append([x0, x1, value, ok])
    return [tuple(r) for r in runs]


def _draw_clock(ax, row: int, last_edge: int) -> None:
    xs, ys = [-0.5], [row + LO]
    for k in range(last_edge + 1):
        xs += [k, k, k + 0.5, k + 0.5] if k < last_edge else [k, k]
        ys += [row + LO, row + HI, row + HI, row + LO] if k < last_edge else [row + LO, row + HI]
    ax.plot(xs, ys, color=st.INK, lw=1.0, solid_joinstyle="miter")


def _unknown(ax, x0: float, x1: float, row: int) -> None:
    ax.add_patch(Rectangle((x0, row + HI), x1 - x0, LO - HI, facecolor=st.SURFACE,
                           edgecolor=st.AXIS, hatch="////", lw=0.6))


def _draw_bit(ax, row: int, values: list[int | None], color: str) -> None:
    xs: list[float] = []
    ys: list[float] = []
    for x0, x1, value, _ in _segments(values, [True] * len(values)):
        if value is None:
            _unknown(ax, x0, x1, row)
            ax.plot(xs, ys, color=st.INK, lw=1.1)
            xs, ys = [], []
            continue
        level = row + (HI if value else LO)
        if value:
            ax.fill_between([x0, x1], row + LO, level, color=color, alpha=0.18, lw=0)
        xs += [x0, x1]
        ys += [level, level]
    ax.plot(xs, ys, color=st.INK, lw=1.1)


def _bus_text(spec: SignalSpec, value: int) -> str:
    return f"{value:0{(spec.width + 3) // 4}X}" if spec.radix == "hex" else str(value)


def _px(ax, width_data: float) -> float:
    return ax.transData.transform((width_data, 0))[0] - ax.transData.transform((0, 0))[0]


def _fitted_text(ax, x: float, y: float, labels: Sequence[tuple[str, str]],
                 width_data: float) -> None:
    """The first ``(text, colour)`` of ``labels`` that fits ``width_data`` edges,
    centred at ``(x, y)``: every label at SMALL first, then those of at most
    TINY_CHARS characters at TINY; nothing if none fits (the transaction table
    carries every value).  Values are in ink; a label in another colour is a
    transaction tag and set in bold, like the tags of the transfer lines."""
    renderer = ax.figure.canvas.get_renderer()
    tries = [(*label, SMALL) for label in labels] + [
        (*label, TINY) for label in labels if len(label[0]) <= TINY_CHARS]
    for label, color, size in tries:
        text = ax.text(x, y, label, ha="center", va="center", fontsize=size, color=color,
                       family=BUS_FONT, fontweight="normal" if color == st.INK else "bold")
        if text.get_window_extent(renderer).width <= _px(ax, width_data):
            return
        text.remove()


def _draw_bus(ax, row: int, spec: SignalSpec, values: list[int | None], valid: list[bool],
              tags: dict[int, int], color: str) -> None:
    """A bus row; ``tags`` maps the transfer edges of its qualifier to the
    transaction number shown where the value does not fit."""
    mid = row + 0.5
    for x0, x1, value, ok in _segments(values, valid, frozenset(tags)):
        s = min(SLANT, (x1 - x0) / 2)
        shape = [(x0, mid), (x0 + s, row + HI), (x1 - s, row + HI), (x1, mid),
                 (x1 - s, row + LO), (x0 + s, row + LO)]
        known = value is not None
        face = st.SURFACE if (ok or not known) else st.NOT_VALID
        edge = st.INK if (ok and known) else st.AXIS
        ax.add_patch(Polygon(shape, closed=True, facecolor=face, edgecolor=edge, lw=0.9,
                             hatch=None if known else "////"))
        if known and ok:
            labels = [(_bus_text(spec, value), st.INK)]
            if round(x1) in tags:
                labels.append((f"#{tags[round(x1)]}", color))
            _fitted_text(ax, (x0 + x1) / 2, mid, labels, x1 - x0 - s)


ROW_NOTE = {"mode": " (1 = inverse)"}
# The qualifier of a bus row and the transfer that ends each of its valid values.
TRANSFER_OF = {"in_valid": "accept", "out_valid": "output"}


def _transfer_tags(wave: Wave, qualifier: str | None) -> dict[int, int]:
    """Transfer edge -> transaction number for the transfers ``qualifier`` marks."""
    edge = TRANSFER_OF.get(qualifier or "")
    return {getattr(t, edge): t.seq for t in wave.transactions} if edge else {}


def _row_label(spec: SignalSpec) -> str:
    suffix = {"hex": " (hex)"}.get(spec.radix, "") if spec.width > 1 else ""
    return spec.label + suffix + ROW_NOTE.get(spec.label, "")


def draw_rows(ax, wave: Wave, labels: Sequence[str], color: str) -> list[str]:
    """Clock row plus ``labels`` (signal rows); returns the y tick labels."""
    specs = {s.label: s for s in wave.signals}
    _draw_clock(ax, 0, wave.last_edge)
    ticks = ["clk"]
    for row, label in enumerate(labels, start=1):
        spec = specs[label]
        values = wave.values[label]
        if spec.width == 1:
            _draw_bit(ax, row, values, color)
        else:
            qual = wave.values[spec.qualifier] if spec.qualifier else [1] * len(values)
            _draw_bus(ax, row, spec, values, [q == 1 for q in qual],
                      _transfer_tags(wave, spec.qualifier), color)
        ticks.append(_row_label(spec))
    return ticks


# --------------------------------------------------------------------------
# Transfers and brackets
# --------------------------------------------------------------------------

TAG_GAP_PX = 3


def _tag(ax, group: list[tuple[int, int]], y: float, color: str):
    """One tag over the marks ``(edge, seq)`` of ``group``: ``#seq`` or ``#first–#last``."""
    (x0, first), (x1, last) = group[0], group[-1]
    label = f"#{first}" if len(group) == 1 else f"#{first}\u2013#{last}"
    return ax.text((x0 + x1) / 2, y, label, ha="center", va="center", fontsize=SMALL,
                   color=color, fontweight="bold")


def _overlap(ax, left: list[tuple[int, int]], right: list[tuple[int, int]], y: float) -> bool:
    renderer = ax.figure.canvas.get_renderer()
    texts = [_tag(ax, g, y, "none") for g in (left, right)]
    a, b = (t.get_window_extent(renderer) for t in texts)
    for t in texts:
        t.remove()
    return b.x0 < a.x1 + TAG_GAP_PX


def _tags(ax, marks: list[tuple[int, int]], y: float, color: str) -> None:
    """Transaction tags at the edges of ``marks`` (``(edge, seq)``); neighbours
    whose tags would overlap share one tag ``#first–#last``."""
    groups: list[list[tuple[int, int]]] = []
    for mark in sorted(marks):
        groups.append([mark])
        while len(groups) > 1 and _overlap(ax, groups[-2], groups[-1], y):
            tail = groups.pop()
            groups[-1] += tail
    for group in groups:
        _tag(ax, group, y, color)


def draw_transfers(ax, txns: list[Transaction], bottom: float, color: str) -> None:
    for t in txns:
        ax.plot([t.accept, t.accept], [IN_LABEL_Y + 0.3, bottom], color=color, lw=1.4, zorder=5)
        ax.plot([t.output, t.output], [OUT_LABEL_Y + 0.3, bottom], color=color, lw=1.4,
                ls=OUTPUT_DASH, zorder=5)
    _tags(ax, [(t.accept, t.seq) for t in txns], IN_LABEL_Y, color)
    _tags(ax, [(t.output, t.seq) for t in txns], OUT_LABEL_Y, color)


def bracket(ax, x0: float, x1: float, y: float, text: str) -> None:
    ax.annotate("", xy=(x1, y), xytext=(x0, y),
                arrowprops=dict(arrowstyle="<|-|>", color=st.INK, lw=0.9, shrinkA=0, shrinkB=0,
                                mutation_scale=7))
    for x in (x0, x1):
        ax.plot([x, x], [y - 0.18, y + 0.18], color=st.INK, lw=0.9)
    ax.text((x0 + x1) / 2, y - 0.22, text, ha="center", va="bottom", fontsize=SMALL + 0.5,
            color=st.INK)


ROTATION_COLOR = "#3d4a5c"     # neutral slate: distinct from every family colour
ROTATION_ALPHA = 0.09


def draw_rotation(ax, txns: list[Transaction], cycles: list[int] | None, bottom: float) -> None:
    """A band over the rotation cycles ``[accept, accept + C]`` of every
    transaction (the clock periods whose ends register its micro-rotations) and
    a bracket with their number over the isolated request."""
    if not cycles:
        return
    for t, c in zip(txns, cycles):
        if c > 0:
            ax.add_patch(Rectangle((t.accept, 0), c, bottom, facecolor=ROTATION_COLOR,
                                   alpha=ROTATION_ALPHA, lw=0, zorder=0))
            ax.plot([t.accept + c] * 2, [0, bottom], color=ROTATION_COLOR, lw=0.8,
                    ls=":", alpha=0.6, zorder=1)
    if cycles[0] > 0:
        bracket(ax, txns[0].accept, txns[0].accept + cycles[0], II_Y,
                f"{cycles[0]} rotation cycle{'s' if cycles[0] != 1 else ''}")


def draw_brackets(ax, txns: list[Transaction], compact: bool) -> None:
    """Latency of the isolated request and II of the first two burst requests;
    unless ``compact``, also the first-to-last burst duration."""
    n = cycle_numbers(txns)
    iso, first, second = txns[0], txns[1], txns[2]
    unit = "" if compact else " edges"
    bracket(ax, iso.accept, iso.output, SPAN_Y, f"latency {n['latency']}{unit}")
    bracket(ax, first.accept, second.accept, II_Y, f"II {n['ii']} (start-up)")
    if not compact:
        bracket(ax, n["first"], n["last"], SPAN_Y, f"burst of {len(txns) - 1}: first input "
                                                   f"to last output {edges(n['duration'])}")


X_LABEL = "rising clock edge (edge 0 = first reset edge)"


def _x_axis(ax, x_max: float, label: bool) -> None:
    ax.xaxis.set_major_locator(MultipleLocator(1 if x_max <= 24 else 5))
    ax.xaxis.set_minor_locator(MultipleLocator(1))
    ax.grid(True, axis="x", which="both", color=st.GRID, linewidth=0.6)
    ax.tick_params(axis="x", which="minor", length=2, color=st.AXIS)
    if label:
        ax.set_xlabel(X_LABEL, fontsize=FONT, color=st.INK_SECONDARY)


def _y_axis(ax, ticks: list[str]) -> None:
    rows = len(ticks)
    ax.set_yticks([OUT_LABEL_Y, IN_LABEL_Y, *[r + 0.5 for r in range(rows)]])
    ax.set_yticklabels(["output transfer", "input transfer", *ticks], fontsize=FONT)
    ax.tick_params(axis="y", length=0)
    for side in ("left", "top", "right"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(st.AXIS)


def _diagram(ax, wave: Wave, labels: Sequence[str], x_max: float, compact: bool,
             x_label: bool = True) -> None:
    color = st.family_color(wave.cfg.arch)
    # Limits first: bus labels are fitted in display units.
    ax.set_xlim(-0.8, x_max)
    ax.set_ylim(len(labels) + 1.05, TOP_Y)
    ticks = draw_rows(ax, wave, labels, color)
    draw_rotation(ax, wave.transactions, rotation_cycles(wave), len(ticks))
    draw_transfers(ax, wave.transactions, len(ticks), color)
    draw_brackets(ax, wave.transactions, compact)
    _x_axis(ax, x_max, x_label)
    _y_axis(ax, ticks)


# --------------------------------------------------------------------------
# Figures
# --------------------------------------------------------------------------

LEGEND = ("Solid line: input transfer, the accept edge (in_valid and in_ready sampled high, "
          "rst low).  Dashed line: output transfer, the result edge (out_valid sampled high).\n"
          "Slate band, ending at a dotted line: rotation cycles, measured (folded: busy high; "
          "pipelined: the last rotation stage's valid); darker where several requests rotate "
          "at once.\nOne isolated request, then a burst offered on every cycle.  Each value is "
          "drawn over the clock cycle that ends at the edge which samples it.\n"
          "Grey bus: not valid.  Hatched: unknown (x).")


def _table(ax, txns: list[Transaction]) -> None:
    ax.axis("off")
    header = ["#", "mode", "theta (hex)", "x", "y", "input edge", "output edge", "latency",
              "u", "v"]
    rows = [[str(t.seq), "inverse" if t.mode else "forward", f"{t.theta:04X}", str(t.x),
             str(t.y), str(t.accept), str(t.output), str(t.latency), str(t.u), str(t.v)]
            for t in txns]
    table = ax.table(cellText=rows, colLabels=header, loc="upper left", cellLoc="right",
                     colLoc="right", edges="horizontal")
    table.auto_set_font_size(False)
    table.set_fontsize(SMALL + 0.5)
    for (r, _), cell in table.get_celld().items():
        cell.set_edgecolor(st.AXIS)
        cell.set_height(1.0 / (len(rows) + 1))
        if r == 0:
            cell.set_text_props(fontweight="bold", color=st.INK)


def _canvas(height_in: float) -> Figure:
    fig = Figure(figsize=(WIDTH_IN, height_in), facecolor=st.SURFACE)
    FigureCanvasAgg(fig)
    return fig


def _axes(fig: Figure, top_in: float, height_in: float):
    w, h = fig.get_size_inches()
    return fig.add_axes([LEFT_IN / w, 1 - (top_in + height_in) / h,
                         1 - (LEFT_IN + RIGHT_IN) / w, height_in / h])


def _rows_height(rows: int) -> float:
    return (rows + 1 - TOP_Y) * ROW_IN


def after_startup_text(wave: Wave) -> str:
    """The after-start-up II of the long run, or why it is not shown."""
    a = wave.after_startup
    if a is None:
        return "no long measurement run of this configuration"
    unit = "edge" if a.ii == "1" else "edges"
    return f"{a.ii} {unit} over the burst of {a.burst:,} ({a.source})"


def rotation_text(wave: Wave) -> str:
    """Measured rotation cycles against the design's C, or why there are none."""
    cycles = rotation_cycles(wave)
    if cycles is None:
        return "Rotation cycles: none (ROM lookup)."
    lo, hi = min(cycles), max(cycles)
    measured = str(lo) if lo == hi else f"{lo}..{hi}"
    return (f"Rotation cycles, measured: {measured} per request; design C = "
            f"ceil({wave.cfg.n_iter} / {wave.cfg.unroll}) = {wave.cfg.rotation_cycles}.")


def derived_note(wave: Wave) -> str:
    derived = [s for s in wave.signals if s.group == "derived"]
    if not derived:
        return ""
    u = wave.cfg.unroll
    return (f"Row {derived[0].label} is computed from the counter, not an RTL signal: in a "
            f"cycle with counter value cnt the {u} chained copies apply micro-rotations "
            f"{u}\u00b7cnt .. {u}\u00b7cnt + {u - 1}.")


LINE_IN = 0.21               # one line of the subtitle
LEGEND_IN = 0.75             # the four legend lines


def single_figure(wave: Wave) -> Figure:
    """One configuration: every selected signal (and a derived counter row),
    transfers, rotation cycles, brackets and a table."""
    wave = with_derived_rows(wave)
    n = cycle_numbers(wave.transactions)
    cfg = wave.cfg
    lines = [f"Measured in RTL simulation ({wave.simulator}): latency {edges(n['latency'])}; II "
             f"{edges(n['ii'])} between the first two burst requests (a start-up interval).",
             f"II after start-up, measured in the long run: {after_startup_text(wave)}. "
             f"Design intent: latency {cfg.latency}, II {cfg.ii}.",
             rotation_text(wave)]
    lines += [derived_note(wave)] if derived_note(wave) else []
    legend_top = 0.5 + LINE_IN * len(lines) + 0.08
    labels = [s.label for s in wave.signals]
    diagram_h = _rows_height(len(labels))
    table_h = 0.26 * (len(wave.transactions) + 1)
    title_h, axis_h, gap = legend_top + LEGEND_IN, 0.55, 0.15
    fig = _canvas(title_h + diagram_h + axis_h + table_h + gap)
    ax = _axes(fig, title_h, diagram_h)
    _diagram(ax, wave, labels, wave.last_edge + 0.6, compact=False)
    _table(_axes(fig, title_h + diagram_h + axis_h, table_h), wave.transactions)

    h = fig.get_size_inches()[1]
    fig.text(0.012, 1 - 0.2 / h,
             f"{cfg.name} ({st.family_title(cfg.arch)}): one isolated request, then a burst of "
             f"{len(wave.transactions) - 1} offered on every cycle", fontsize=12, color=st.INK,
             va="top")
    fig.text(0.012, 1 - 0.5 / h, "\n".join(lines), fontsize=FONT + 0.5, color=st.INK,
             va="top", linespacing=1.5)
    fig.text(0.012, 1 - legend_top / h, LEGEND, fontsize=SMALL, color=st.INK_SECONDARY,
             va="top", linespacing=1.5)
    return fig


COMPARE_ROWS = ("in_valid", "in_ready", "out_valid")


def comparison_figure(waves: list[Wave]) -> Figure:
    """The same scenario on several configurations, one panel each, common edge axis."""
    x_max = max(w.last_edge for w in waves) + 0.6
    panel_h = _rows_height(len(COMPARE_ROWS))
    title_h, tick_h, head_h, label_h = 0.5 + LEGEND_IN + 0.1, 0.3, 0.3, 0.3
    fig = _canvas(title_h + len(waves) * (head_h + panel_h + tick_h) + label_h)
    top = title_h
    for i, wave in enumerate(waves):
        n = cycle_numbers(wave.transactions)
        ax = _axes(fig, top + head_h, panel_h)
        _diagram(ax, wave, COMPARE_ROWS, x_max, compact=True, x_label=i == len(waves) - 1)
        h = fig.get_size_inches()[1]
        cycles = rotation_cycles(wave)
        rotation = "no rotation" if cycles is None else f"{cycles[0]} rotation cycles"
        fig.text(LEFT_IN / WIDTH_IN, 1 - (top + 0.12) / h,
                 f"{wave.cfg.name} ({st.family_title(wave.cfg.arch)}): latency {n['latency']}, "
                 f"{rotation}, II {n['ii']} at start-up; burst of "
                 f"{len(wave.transactions) - 1}: first input to last output "
                 f"{edges(n['duration'])}", fontsize=FONT + 1,
                 color=st.family_color(wave.cfg.arch), fontweight="bold", va="top")
        top += head_h + panel_h + tick_h
    h = fig.get_size_inches()[1]
    sims = ", ".join(sorted({w.simulator for w in waves}))
    fig.text(0.012, 1 - 0.18 / h,
             "Same requests on every core, one time axis in clock cycles (measured, RTL "
             f"simulation, {sims})", fontsize=12, color=st.INK, va="top")
    fig.text(0.012, 1 - 0.46 / h, LEGEND, fontsize=SMALL, color=st.INK_SECONDARY, va="top",
             linespacing=1.5)
    return fig
