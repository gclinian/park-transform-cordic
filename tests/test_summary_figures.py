"""Labels of the design-space figures (analysis/figures.py) are placed by rule and checked.

A label must not overlap another label or cover a point, and either the point
nearest to it is clearly its own or a leader line joins it to its point. The
rule is shown to catch a label set beside the wrong point and two overlapping
labels, and the placement to find a position in a crowded column. No EDA tool
is needed.
"""
from __future__ import annotations

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from analysis import figures as F  # noqa: E402


def _axes():
    fig, ax = plt.subplots(figsize=(4, 3), dpi=100)
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 10)
    return fig, ax


def test_a_label_beside_another_point_is_caught():
    fig, ax = _axes()
    pts = [(2, 5), (4, 5)]
    t = ax.annotate("a", (2, 5), xytext=(4, 5), textcoords="data", ha="center", va="center")
    assert any("as near" in p for p in F.label_problems(fig, ax, [(t, (2, 5))], pts))
    plt.close(fig)


def test_overlapping_labels_and_covered_points_are_caught():
    fig, ax = _axes()
    pts = [(5, 5), (5.2, 5)]
    a = ax.annotate("first label", (5, 5), xytext=(5, 7), textcoords="data", ha="center")
    b = ax.annotate("second label", (5.2, 5), xytext=(5.2, 7), textcoords="data", ha="center")
    c = ax.annotate("third", (8, 2), xytext=(5, 5), textcoords="data", ha="center", va="center")
    bad = F.label_problems(fig, ax, [(a, (5, 5)), (b, (5.2, 5)), (c, (8, 2))], pts + [(8, 2)], clear=2)
    assert any("overlap" in p for p in bad) and any("covers a point" in p for p in bad)
    plt.close(fig)


def test_placement_in_a_crowded_column_passes_its_own_check():
    fig, ax = _axes()
    pts = [(1.0, y) for y in (2, 3, 4, 5, 6, 7, 8)] + [(6, 5)]
    items = [(f"p{i}", p, (9, 0), False) for i, p in enumerate(pts[:4])]

    def make(text, xy, off, bold, leader):
        return ax.annotate(text, xy, xytext=off, textcoords="offset points", va="center",
                           ha="center" if off[0] == 0 else ("left" if off[0] > 0 else "right"),
                           arrowprops=dict(arrowstyle="-") if leader else None)
    placed = F.place_labels(fig, ax, items, pts, make, clear=3)
    assert not F.label_problems(fig, ax, placed, pts, 3)
    plt.close(fig)
