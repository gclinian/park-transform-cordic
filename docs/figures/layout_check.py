"""Geometric checks that every rendered figure must pass.

make_figures.py runs these on each figure before saving it, so "nothing
overlaps" and "readable at page width" are properties of the generator, not
of one visual inspection.  A figure fails if

  * the sheet, scaled to PAGE_WIDTH_IN, is taller than PAGE_HEIGHT_IN, so
    that it would not fit on one report page;
  * a text is smaller than MIN_PRINTED_PT once the sheet is scaled to
    PAGE_WIDTH_IN, or does not lie wholly on the canvas;
  * two texts overlap;
  * a line crosses a text, unless the text sits inside an opaque box drawn
    over the line (a stage boundary passing behind a register) or the line
    is labelled GRID (the edge grid of the timing chart, on which the
    transaction numbers sit);
  * a text straddles a shape outline: it must be either inside a box or
    clear of it, which also keeps labels off arrowheads, dots and wedges;
  * an arrowhead comes within ARROW_CLEARANCE_IN of a wire or bus-width
    slash other than the wire that ends at its tip.

Positions in the messages are in sheet units (0.1 inch) from the lower-left
corner, the same units as the drawing code.
"""
from __future__ import annotations

from itertools import combinations

import numpy as np

from schematic import ARROWHEAD, BUS_SLASH, GRID, UNIT_IN, WIRE

PAGE_WIDTH_IN = 6.5     # text width of a one-column report page (A4 or Letter)
PAGE_HEIGHT_IN = 9.0    # text height of that page (Letter 11 in, A4 11.7 in, less 1 in margins)
MIN_PRINTED_PT = 6.5    # smallest acceptable text once the figure is scaled to that width
SLIDE_IN = (13.333, 7.5)   # a 16:9 slide; only reported (figures.csv), not a rule
ARROW_CLEARANCE_IN = 0.03   # free space around an arrowhead; closer lines read as touching


def _where(fig, bbox) -> str:
    """Lower-left corner of a display-space box, in sheet units."""
    to_units = 1.0 / (fig.dpi * UNIT_IN)
    return f"({bbox.x0 * to_units:.1f}, {bbox.y0 * to_units:.1f})"


def _contains(outer, inner) -> bool:
    return (outer.x0 <= inner.x0 and inner.x1 <= outer.x1
            and outer.y0 <= inner.y0 and inner.y1 <= outer.y1)


def _point_segment_distance(p, a, b) -> float:
    ab, ap = b - a, p - a
    t = np.clip(np.dot(ap, ab) / max(np.dot(ab, ab), 1e-12), 0.0, 1.0)
    return float(np.hypot(*(ap - t * ab)))


def _segments_cross(a, b, c, d) -> bool:
    def side(p, q, r):
        return np.sign((q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0]))
    return side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0


def _polyline_polygon_distance(line, polygon) -> float:
    """Smallest distance between an open polyline and a closed polygon outline,
    zero if they cross or the polygon contains a line vertex."""
    if polygon.contains_points(line.vertices).any():
        return 0.0
    edges = list(zip(polygon.vertices[:-1], polygon.vertices[1:]))
    best = np.inf
    for a, b in zip(line.vertices[:-1], line.vertices[1:]):
        for c, d in edges:
            if _segments_cross(a, b, c, d):
                return 0.0
            best = min(best, _point_segment_distance(a, c, d), _point_segment_distance(b, c, d),
                       _point_segment_distance(c, a, b), _point_segment_distance(d, a, b))
    return best


def _display_path(artist):
    return artist.get_transform().transform_path(artist.get_path())


def _covers(patch, line, box, renderer) -> bool:
    """True if patch is opaque, drawn above line and wholly contains box."""
    face = patch.get_facecolor()
    return (patch.get_zorder() > line.get_zorder() and face[3] == 1.0
            and _contains(patch.get_window_extent(renderer), box))


def slide_text_pt(width_in: float, height_in: float, smallest_pt: float) -> float:
    """Smallest text in points once a width_in x height_in sheet is fitted to SLIDE_IN."""
    return smallest_pt * min(SLIDE_IN[0] / width_in, SLIDE_IN[1] / height_in)


def check_layout(fig) -> list[str]:
    """All layout violations of a drawn sheet, as readable messages."""
    renderer = fig.canvas.get_renderer()
    ax = fig.axes[0]
    texts = [(t, t.get_window_extent(renderer)) for t in ax.texts if t.get_text().strip()]
    problems = []

    def name(t):
        return repr(t.get_text().replace("\n", " | "))

    scale = PAGE_WIDTH_IN / fig.get_figwidth()
    printed_h = fig.get_figheight() * scale
    if printed_h > PAGE_HEIGHT_IN + 1e-9:
        problems.append(f"the sheet prints {printed_h:.2f} in tall at {PAGE_WIDTH_IN} in page "
                        f"width, more than a page's {PAGE_HEIGHT_IN} in")
    for t, box in texts:
        printed = t.get_fontsize() * scale
        if printed < MIN_PRINTED_PT - 1e-9:
            problems.append(f"text {name(t)} prints at {printed:.1f} pt at "
                            f"{PAGE_WIDTH_IN} in page width")
        if not _contains(fig.bbox, box):
            problems.append(f"text {name(t)} at {_where(fig, box)} runs off the canvas")

    for (t1, b1), (t2, b2) in combinations(texts, 2):
        if b1.overlaps(b2):
            problems.append(f"texts {name(t1)} and {name(t2)} overlap at {_where(fig, b1)}")

    lines = [(ln, _display_path(ln)) for ln in ax.lines if ln.get_label() != GRID]
    for t, box in texts:
        for ln, path in lines:
            if path.intersects_bbox(box, filled=False) and not any(
                    _covers(p, ln, box, renderer) for p in ax.patches):
                problems.append(f"a line crosses text {name(t)} at {_where(fig, box)}")
                break

    for patch in ax.patches:
        outline = patch.get_window_extent(renderer)
        for t, box in texts:
            if box.overlaps(outline) and not _contains(outline, box):
                problems.append(f"text {name(t)} straddles the outline of a "
                                f"{type(patch).__name__} at {_where(fig, outline)}")

    clearance = ARROW_CLEARANCE_IN * fig.dpi
    wires = [(ln, path) for ln, path in lines if ln.get_label() in (WIRE, BUS_SLASH)]
    for head in (p for p in ax.patches if p.get_label() == ARROWHEAD):
        tip = head.get_xy()[0]
        head_path = _display_path(head)
        for ln, path in wires:
            if ln.get_label() == WIRE and np.allclose(ln.get_xydata()[-1], tip):
                continue
            if _polyline_polygon_distance(path, head_path) < clearance:
                kind = "bus-width slash" if ln.get_label() == BUS_SLASH else "wire"
                problems.append(f"arrowhead at {_where(fig, head.get_window_extent(renderer))}"
                                f" is within {ARROW_CLEARANCE_IN} in of a {kind}")
    return problems
