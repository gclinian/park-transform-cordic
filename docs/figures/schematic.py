"""Drawing primitives for the park_core block diagrams.

Every figure is drawn on a "sheet": a Matplotlib axes that fills the whole
figure, with data units of 0.1 inch and y pointing up, so positions and sizes
in the figure scripts read directly as layout distances.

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
depends on nothing but the arguments (no automatic layout).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Polygon, Rectangle

UNIT_IN = 0.1                 # one data unit in inches

INK = "#000000"
REG_FILL = "#cfcfcf"          # registers
ALIGN_HATCH = "////"          # alignment registers
ALIGN_HATCH_INK = "#7a7a7a"
SHARED_FILL = "#ececec"       # background of a reused (folded) region
NOTE_INK = "#404040"          # annotations that are not signals

FS = 8.0                      # body text, points
FS_SMALL = 6.8                # bus widths, edge labels, field widths
FS_TITLE = 10.5
LW = 1.0                      # line width of blocks and wires, points
DASH_STAGE = (0, (4.0, 3.0))  # stage boundaries


def sheet(width: float, height: float):
    """A figure of width x height units whose axes span the whole canvas."""
    fig = plt.figure(figsize=(width * UNIT_IN, height * UNIT_IN))
    ax = fig.add_axes((0.0, 0.0, 1.0, 1.0))
    ax.set_xlim(0.0, width)
    ax.set_ylim(0.0, height)
    ax.set_aspect("equal")
    ax.axis("off")
    return fig, ax


def text(ax, x, y, s, *, size=FS, ha="center", va="center", weight="normal",
         style="normal", color=INK, zorder=6):
    return ax.text(x, y, s, fontsize=size, ha=ha, va=va, fontweight=weight,
                   fontstyle=style, color=color, zorder=zorder, linespacing=1.15)


def title(ax, x, y, s, sub):
    """Figure title at the top-left corner (x, y) with a one-line subtitle."""
    text(ax, x, y, s, size=FS_TITLE, ha="left", va="top", weight="bold")
    text(ax, x, y - 2.0, sub, size=FS, ha="left", va="top", color=NOTE_INK)


def text_width(ax, artist) -> float:
    """Rendered width of a text artist in sheet units."""
    bbox = artist.get_window_extent(renderer=ax.figure.canvas.get_renderer())
    return bbox.width / ax.figure.dpi / UNIT_IN


# --------------------------------------------------------------------------
# Wires
# --------------------------------------------------------------------------

def _arrowhead(ax, tip, prev, length=0.9, half_width=0.36):
    dx, dy = tip[0] - prev[0], tip[1] - prev[1]
    n = math.hypot(dx, dy)
    ux, uy = dx / n, dy / n
    bx, by = tip[0] - ux * length, tip[1] - uy * length
    pts = [tip, (bx - uy * half_width, by + ux * half_width),
           (bx + uy * half_width, by - ux * half_width)]
    ax.add_patch(Polygon(pts, closed=True, facecolor=INK, edgecolor=INK, linewidth=0.5,
                         zorder=4))


def wire(ax, pts, *, arrow=True, lw=LW):
    """Polyline through pts; an arrowhead marks the signal direction at the end."""
    xs, ys = zip(*pts)
    ax.plot(xs, ys, color=INK, linewidth=lw, solid_capstyle="butt", solid_joinstyle="miter",
            zorder=3)
    if arrow:
        _arrowhead(ax, pts[-1], pts[-2])


def bus_width(ax, x, y, bits, *, vertical=False, side=1):
    """Bus-width mark: a short slash across the wire at (x, y) and the width.

    side = +1 puts the number above (horizontal wire) or right (vertical
    wire) of the slash, -1 below or left.
    """
    d = 0.55
    ax.plot([x - d * 0.7, x + d * 0.7], [y - d, y + d], color=INK, linewidth=0.8, zorder=4)
    if vertical:
        text(ax, x + side * 0.9, y, str(bits), size=FS_SMALL, ha="left" if side > 0 else "right")
    else:
        text(ax, x, y + side * 1.25, str(bits), size=FS_SMALL)


def dot(ax, x, y):
    """Junction: the wires meeting here are connected."""
    ax.add_patch(plt.Circle((x, y), 0.32, facecolor=INK, edgecolor=INK, zorder=5))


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


def block(ax, x, y, w, h, label="", *, size=FS, dashed=False, rounded=True, zorder=2):
    """Combinational block (rounded white box) centred on its text."""
    style = "round,pad=0,rounding_size=0.6" if rounded else "square,pad=0"
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle=style, facecolor="white",
                                edgecolor=INK, linewidth=LW, zorder=zorder,
                                linestyle=(0, (4.0, 2.5)) if dashed else "-"))
    if label:
        text(ax, x + w / 2, y + h / 2, label, size=size)
    return Box(x, y, w, h)


def _label_background(artist):
    """White patch behind a label so the alignment hatching stays readable."""
    artist.set_bbox(dict(boxstyle="square,pad=0.08", facecolor="white", edgecolor="none"))


def register(ax, x, y, w, h, label="", *, align=False, reset=False, size=FS):
    """Register: filled box with a clock wedge on the bottom edge.

    align=True draws the hatched alignment style; reset=True adds the
    synchronous-reset dot.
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
        tx = x + w / 2 - (0.35 if reset else 0.0)   # keep clear of the reset dot
        t = text(ax, tx, y + h / 2 + 0.3, label, size=size, zorder=5)
        if align:
            _label_background(t)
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
                 size=FS_SMALL, zorder=7)
        if align:
            _label_background(t)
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
    text(ax, x, y1 + 1.0, name, weight="bold", va="bottom")
    text(ax, x, y1 + 0.2, edge, size=FS_SMALL, va="bottom", color=NOTE_INK)


def datapath_block(ax, x, y0, y1, inputs, outputs, *, stage_top, d1_edge, d2_edge, label_y,
                   out_len, w=16.0):
    """park_datapath drawn compactly for the core figures.

    A dashed outline holds the D1 and D2 register columns as tall bars on
    their stage lines.  inputs maps name -> y on the left edge; outputs maps
    name -> (y, bits or None) on the right edge, with wires out_len long.
    label_y places the operator captions on a row that no input crosses.
    """
    block(ax, x, y0, w, y1 - y0, rounded=False, dashed=True, zorder=1)
    text(ax, x + w / 2, y0 - 1.2, "park_datapath (Figure 1)", size=FS_SMALL, va="top",
         style="italic")
    d1_x, d2_x, bar_w = x + 4.6, x + 12.0, 1.6
    for bx in (d1_x, d2_x):
        register(ax, bx - bar_w / 2, y0 + 1.0, bar_w, y1 - y0 - 2.0)
    text(ax, x + 2.1, label_y, "4×\nmul", size=FS_SMALL)
    text(ax, (d1_x + d2_x) / 2, label_y, "±, round,\nsaturate", size=FS_SMALL)
    stage_line(ax, d1_x, y0 - 0.5, stage_top, "D1", d1_edge)
    stage_line(ax, d2_x, y0 - 0.5, stage_top, "D2", d2_edge)
    for yy in inputs.values():
        wire(ax, [(x - 0.01, yy), (d1_x - bar_w / 2, yy)])
    end = x + w + out_len
    for name, (yy, bits) in outputs.items():
        wire(ax, [(d2_x + bar_w / 2, yy), (end, yy)])
        text(ax, end, yy + 0.35, name, ha="right", va="bottom", weight="bold")
        if bits:
            bus_width(ax, x + w + 1.3, yy, bits, side=-1)
    return Box(x, y0, w, y1 - y0)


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


def legend(ax, x, y, items=("reg", "align", "reset", "comb", "stage")):
    """One-row legend of the drawing conventions, vertically centred on y."""
    cx = x
    for key in items:
        if key == "stage":
            ax.plot([cx + 0.6, cx + 0.6], [y - 1.2, y + 1.2], color=INK, linewidth=0.8,
                    linestyle=DASH_STAGE)
            cx += 1.6
        else:
            if key == "shared":
                ax.add_patch(Rectangle((cx, y - 1.0), 3.0, 2.0, facecolor=SHARED_FILL,
                                       edgecolor=NOTE_INK, linewidth=0.8,
                                       linestyle=(0, (2, 1.5))))
            elif key == "comb":
                block(ax, cx, y - 1.0, 3.0, 2.0)
            else:
                register(ax, cx, y - 1.0, 3.0, 2.0, align=key == "align", reset=key == "reset")
            cx += 3.8
        label = text(ax, cx, y, LEGEND_TEXT[key], size=FS_SMALL, ha="left")
        cx += text_width(ax, label) + 2.5
