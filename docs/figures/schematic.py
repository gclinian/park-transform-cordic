"""Drawing primitives for the park_core block diagrams.

Every figure is drawn on a "sheet": a Matplotlib axes that fills the whole
figure, with data units of 0.1 inch and y pointing up, so positions and sizes
in the figure scripts read directly as layout distances.  All sheets are
SHEET_W units (7.0 in) wide, about the text width of a report page, so the
point sizes below are close to the printed sizes and every figure prints at
the same scale.

Visual vocabulary (kept identical in every figure and explained by `legend`):

    register            grey box with a clock wedge on its bottom edge
    alignment register  hatched box with a clock wedge: carries operands
                        (x, y, mode) or the quadrant alongside the angle path
    reset dot           filled dot in the top-right corner: the register is
                        cleared by the synchronous rst (valid/control bits)
    combinational block white box with rounded corners
    bus                 line with an arrowhead; a slash and a number give
                        its width in bits
    stage boundary      dashed vertical line through a register column,
                        labelled with the stage name and its load edge

Only Matplotlib artists with explicit coordinates are used, so the output
depends on nothing but the arguments (no automatic layout).  Wires, bus-width
slashes, arrowheads and grid lines carry the artist labels below so that
layout_check can tell them apart.  Importing this module selects the Agg
backend and the fixed SVG settings (hash salt, text as paths), so a figure
drawn anywhere (the generator or a test) renders identically.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402  (backend must be chosen first)
from matplotlib.font_manager import FontProperties  # noqa: E402
from matplotlib.patches import FancyBboxPatch, Polygon, Rectangle  # noqa: E402

RC = {                        # the settings every figure is drawn with
    "svg.hashsalt": "park-core-figures",
    "svg.fonttype": "path",
    "font.family": "DejaVu Sans",
    "hatch.linewidth": 0.6,
    "path.simplify": False,
}
matplotlib.rcParams.update(RC)

UNIT_IN = 0.1                 # one data unit in inches
SHEET_W = 70.0                # sheet width in units
PIN_X = 6.4                   # input wires start just right of the port names

INK = "#000000"
REG_FILL = "#cfcfcf"          # registers
ALIGN_HATCH = "////"          # alignment registers
ALIGN_HATCH_INK = "#7a7a7a"
SHARED_FILL = "#ececec"       # background of a reused (folded) region
NOTE_INK = "#404040"          # annotations that are not signals

FS = 8.0                      # port names, register names, headings (points)
FS_SMALL = 7.0                # everything else; the smallest text in any figure
FS_TITLE = 10.0
LW = 1.0                      # line width of blocks and wires, points
DASH_STAGE = (0, (4.0, 3.0))  # stage boundaries

# Artist labels read by layout_check.
WIRE = "wire"
BUS_SLASH = "bus-slash"
ARROWHEAD = "arrowhead"
GRID = "grid"


def sheet(height: float, bottom: float = 0.0):
    """A figure SHEET_W x height units whose axes span the whole canvas; y runs
    from bottom to bottom + height."""
    fig = plt.figure(figsize=(SHEET_W * UNIT_IN, height * UNIT_IN))
    ax = fig.add_axes((0.0, 0.0, 1.0, 1.0))
    ax.set_xlim(0.0, SHEET_W)
    ax.set_ylim(bottom, bottom + height)
    ax.set_aspect("equal")
    ax.axis("off")
    return fig, ax


def text(ax, x, y, s, *, size=FS_SMALL, ha="center", va="center", weight="normal",
         style="normal", color=INK, zorder=6):
    return ax.text(x, y, s, fontsize=size, ha=ha, va=va, fontweight=weight,
                   fontstyle=style, color=color, zorder=zorder, linespacing=1.15)


def title(ax, top, s, sub):
    """Figure title in the top-left corner with a subtitle (may span lines)."""
    text(ax, 1.0, top, s, size=FS_TITLE, ha="left", va="top", weight="bold")
    text(ax, 1.0, top - 1.9, sub, size=FS, ha="left", va="top", color=NOTE_INK)


def notes(ax, x, top, lines):
    """Explanatory text block, one entry per line, hanging from top."""
    text(ax, x, top, "\n".join(lines), ha="left", va="top", color=NOTE_INK)


def text_width(ax, s, size=FS_SMALL) -> float:
    """Rendered width of the one-line string s in sheet units."""
    renderer = ax.figure.canvas.get_renderer()
    width, _, _ = renderer.get_text_width_height_descent(s, FontProperties(size=size),
                                                         ismath=False)
    return width / ax.figure.dpi / UNIT_IN


# --------------------------------------------------------------------------
# Wires
# --------------------------------------------------------------------------

def _arrowhead(ax, tip, prev, length, half_width):
    dx, dy = tip[0] - prev[0], tip[1] - prev[1]
    n = math.hypot(dx, dy)
    ux, uy = dx / n, dy / n
    bx, by = tip[0] - ux * length, tip[1] - uy * length
    pts = [tip, (bx - uy * half_width, by + ux * half_width),
           (bx + uy * half_width, by - ux * half_width)]
    ax.add_patch(Polygon(pts, closed=True, facecolor=INK, edgecolor=INK, linewidth=0.5,
                         zorder=4, label=ARROWHEAD))


def wire(ax, pts, *, arrow=True, lw=LW):
    """Polyline through pts; an arrowhead marks the signal direction at the end."""
    xs, ys = zip(*pts)
    ax.plot(xs, ys, color=INK, linewidth=lw, solid_capstyle="butt", solid_joinstyle="miter",
            zorder=3, label=WIRE)
    if arrow:
        scale = max(1.0, lw / 1.6)          # heavier wires get a larger head
        _arrowhead(ax, pts[-1], pts[-2], 0.9 * scale, 0.36 * scale)


def bus_width(ax, x, y, bits, *, vertical=False, side=1):
    """Bus-width mark: a short slash across the wire at (x, y) and the width.

    side = +1 puts the number above (horizontal wire) or right (vertical
    wire) of the slash, -1 below or left.
    """
    d = 0.55
    ax.plot([x - d * 0.7, x + d * 0.7], [y - d, y + d], color=INK, linewidth=0.8, zorder=4,
            label=BUS_SLASH)
    if vertical:
        text(ax, x + side * 0.9, y, str(bits), ha="left" if side > 0 else "right")
    else:
        text(ax, x, y + side * 1.3, str(bits))


def dot(ax, x, y):
    """Junction: the wires meeting here are connected."""
    ax.add_patch(plt.Circle((x, y), 0.32, facecolor=INK, edgecolor=INK, zorder=5))


def input_pin(ax, y, name, *, label_x=6.0, bits=None, tick_x=7.2):
    """Input port name right-aligned at label_x; a bus gets a width mark at tick_x."""
    text(ax, label_x, y, name, size=FS, ha="right", weight="bold")
    if bits:
        bus_width(ax, tick_x, y, bits)


def net_label(ax, x, y, name, *, ha="left", va="center"):
    """Named connection: the signal is driven elsewhere in the figure."""
    return text(ax, x, y, name, ha=ha, va=va, style="italic")


def output_pin(ax, x0, x1, y, name, *, bits=None):
    """Output wire from x0 to x1, its port name above the wire end and the
    width, if a bus, under a slash near the start."""
    wire(ax, [(x0, y), (x1, y)])
    text(ax, x1, y + 0.55, name, size=FS, ha="right", va="bottom", weight="bold")
    if bits:
        bus_width(ax, x0 + 1.6, y, bits, side=-1)


# --------------------------------------------------------------------------
# Blocks
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Box:
    """Placed rectangle: left, bottom, width, height in sheet units."""
    x: float
    y: float
    w: float
    h: float

    @property
    def l(self):  # noqa: E743 - edge names read naturally in layout code
        return self.x

    @property
    def r(self):
        return self.x + self.w

    @property
    def b(self):
        return self.y

    @property
    def t(self):
        return self.y + self.h

    @property
    def cx(self):
        return self.x + self.w / 2

    @property
    def cy(self):
        return self.y + self.h / 2

    def left(self, frac=0.5):
        """Point on the left edge, frac of the height above the bottom."""
        return (self.l, self.b + frac * self.h)

    def right(self, frac=0.5):
        """Point on the right edge, frac of the height above the bottom."""
        return (self.r, self.b + frac * self.h)


def block(ax, x, y, w, h, label="", *, size=FS_SMALL, dashed=False, rounded=True, zorder=2):
    """Combinational block (rounded white box) centred on its text."""
    style = "round,pad=0,rounding_size=0.6" if rounded else "square,pad=0"
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle=style, facecolor="white",
                                edgecolor=INK, linewidth=LW, zorder=zorder,
                                linestyle=(0, (4.0, 2.5)) if dashed else "-"))
    if label:
        text(ax, x + w / 2, y + h / 2, label, size=size)
    return Box(x, y, w, h)


def label_background(artist):
    """White patch behind a label so hatching or grid lines stay behind it."""
    artist.set_bbox(dict(boxstyle="square,pad=0.08", facecolor="white", edgecolor="none"))


def register(ax, x, y, w, h, label="", *, align=False, reset=False, size=FS_SMALL):
    """Register: filled box with a clock wedge on the bottom edge.

    align=True draws the hatched alignment style; reset=True adds the
    synchronous-reset dot, and the label is then centred in the space left
    of it.
    """
    rect = Rectangle((x, y), w, h, facecolor="white" if align else REG_FILL, edgecolor=INK,
                     linewidth=LW, zorder=2)
    if align:
        rect.set_hatch(ALIGN_HATCH)
        rect.set_hatchcolor(ALIGN_HATCH_INK)
    ax.add_patch(rect)
    wedge_w, wedge_h = min(1.4, 0.45 * w), min(0.8, 0.3 * h)
    ax.add_patch(Polygon([(x + w / 2 - wedge_w / 2, y), (x + w / 2 + wedge_w / 2, y),
                          (x + w / 2, y + wedge_h)], closed=True, facecolor="white",
                         edgecolor=INK, linewidth=0.8, zorder=3))
    if reset:
        ax.add_patch(plt.Circle((x + w - 0.5, y + h - 0.5), 0.27, facecolor=INK,
                                edgecolor=INK, zorder=4))
    if label:
        tx = x + (w - 0.8) / 2 if reset else x + w / 2
        t = text(ax, tx, y + h / 2 + 0.3, label, size=size, zorder=5)
        if align:
            label_background(t)
    return Box(x, y, w, h)


def stacked_register(ax, x, y, w, fields, *, field_h=3.0, align=False):
    """One register holding several fields, listed top to bottom as (name, bits).

    Returns the Box of the whole register and the centre y of every field.
    """
    h = field_h * len(fields)
    box = register(ax, x, y, w, h, align=align)
    centres = {}
    for k, (name, bits) in enumerate(fields):
        top = y + h - k * field_h
        if k:
            ax.plot([x, x + w], [top, top], color=INK, linewidth=0.6, zorder=4)
        cy = top - field_h / 2
        # The bottom field is nudged up to clear the clock wedge.
        t = text(ax, x + w / 2, cy + (0.25 if k == len(fields) - 1 else 0.0), f"{name} {bits}",
                 zorder=7)
        if align:
            label_background(t)
        centres[name] = cy
    return box, centres


def mux(ax, x, y, w, h):
    """2:1 multiplexer: trapezoid, wide side on the left (inputs)."""
    inset = 0.22 * h
    ax.add_patch(Polygon([(x, y), (x + w, y + inset), (x + w, y + h - inset), (x, y + h)],
                         closed=True, facecolor="white", edgecolor=INK, linewidth=LW, zorder=2))
    return Box(x, y, w, h)


def op_circle(ax, cx, cy, r, symbol):
    """Arithmetic operator (multiplier) drawn as a circle."""
    ax.add_patch(plt.Circle((cx, cy), r, facecolor="white", edgecolor=INK, linewidth=LW,
                            zorder=2))
    text(ax, cx, cy, symbol, size=11, zorder=3)
    return Box(cx - r, cy - r, 2 * r, 2 * r)


def stage_line(ax, x, y0, y1, name, edge):
    """Dashed stage boundary from y0 up to y1, labelled with its name and load edge."""
    ax.plot([x, x], [y0, y1], color=INK, linewidth=0.8, linestyle=DASH_STAGE, zorder=1)
    text(ax, x, y1 + 1.6, name, size=FS, weight="bold", va="bottom")
    text(ax, x, y1 + 0.3, edge, va="bottom", color=NOTE_INK)


# Compact park_datapath for the core figures: two register columns in a
# dashed outline, DP_W units wide.
DP_W = 7.6
DP_D1, DP_D2, DP_BAR_W = 2.1, 6.3, 1.0      # bar centres from the left edge


def datapath_block(ax, x, y0, y1, inputs, outputs, *, stage_top, d1, d2, out_end):
    """park_datapath drawn compactly: D1 and D2 as tall bars on their stage lines.

    inputs is a list of (y, x_from): wires from x_from into D1.  outputs maps
    a port name to (y, bits or None); its wire runs from D2 to out_end.
    d1 and d2 are (name, edge) label pairs for the stage lines.
    """
    block(ax, x, y0, DP_W, y1 - y0, rounded=False, dashed=True, zorder=1)
    text(ax, x + DP_W / 2, y0 - 0.6, "park_datapath\n(own figure)", va="top", style="italic")
    bars = []
    for centre, (name, edge) in ((DP_D1, d1), (DP_D2, d2)):
        bx = x + centre - DP_BAR_W / 2
        register(ax, bx, y0 + 0.8, DP_BAR_W, y1 - y0 - 1.6)
        stage_line(ax, x + centre, y0 - 0.3, stage_top, name, edge)
        bars.append(bx)
    for yy, x_from in inputs:
        wire(ax, [(x_from, yy), (bars[0], yy)])
    for name, (yy, bits) in outputs.items():
        output_pin(ax, bars[1] + DP_BAR_W, out_end, yy, name, bits=bits)
    return Box(x, y0, DP_W, y1 - y0)


def schedule_strip(ax, x, y, col_w, label_w, header, rows, *, row_h=2.2, shade_cols=()):
    """Small table: one header row of edges and labelled rows of per-edge entries."""
    n = len(header)
    width = label_w + n * col_w
    height = row_h * (len(rows) + 1)
    for k in shade_cols:
        ax.add_patch(Rectangle((x + label_w + k * col_w, y), col_w, height,
                               facecolor=SHARED_FILL, edgecolor="none", zorder=0))
    ax.add_patch(Rectangle((x, y), width, height, facecolor="none", edgecolor=INK,
                           linewidth=0.8, zorder=1))
    for r in range(1, len(rows) + 1):
        yy = y + height - r * row_h
        ax.plot([x, x + width], [yy, yy], color=INK, linewidth=0.5, zorder=1)
    for c in range(n + 1):
        xx = x + label_w + c * col_w
        ax.plot([xx, xx], [y, y + height], color=INK, linewidth=0.5, zorder=1)
    top = y + height - row_h / 2
    text(ax, x + 0.5, top, "edge", ha="left", weight="bold")
    for c, h in enumerate(header):
        text(ax, x + label_w + (c + 0.5) * col_w, top, h, weight="bold")
    for r, (name, cells) in enumerate(rows, start=1):
        yy = top - r * row_h
        text(ax, x + 0.5, yy, name, ha="left")
        for c, cell in enumerate(cells):
            text(ax, x + label_w + (c + 0.5) * col_w, yy, cell)


# --------------------------------------------------------------------------
# Legend
# --------------------------------------------------------------------------

LEGEND_TEXT = {
    "reg": "register",
    "align": "alignment register (delay matching)",
    "reset": "cleared by rst",
    "comb": "combinational logic",
    "stage": "register stage boundary",
    "shared": "hardware reused every cycle",
}


def legend(ax, x, y, items, *, right=SHEET_W - 1.0, row_gap=3.0):
    """Legend of the drawing conventions in rows centred on y, y - row_gap, ...

    An entry that would pass `right` starts a new row.  Returns the centre y
    of the last row.
    """
    cx = x
    for key in items:
        sample_w = 1.6 if key == "stage" else 3.8
        label_w = text_width(ax, LEGEND_TEXT[key])
        if cx > x and cx + sample_w + label_w > right:
            cx, y = x, y - row_gap
        if key == "stage":
            ax.plot([cx + 0.6, cx + 0.6], [y - 1.2, y + 1.2], color=INK, linewidth=0.8,
                    linestyle=DASH_STAGE)
        elif key == "shared":
            ax.add_patch(Rectangle((cx, y - 1.0), 3.0, 2.0, facecolor=SHARED_FILL,
                                   edgecolor=NOTE_INK, linewidth=0.8, linestyle=(0, (2, 1.5))))
        elif key == "comb":
            block(ax, cx, y - 1.0, 3.0, 2.0)
        else:
            register(ax, cx, y - 1.0, 3.0, 2.0, align=key == "align", reset=key == "reset")
        cx += sample_w
        text(ax, cx, y, LEGEND_TEXT[key], ha="left")
        cx += label_w + 2.5
    return y
