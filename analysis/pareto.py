"""Pareto fronts of two costs, both minimised, with ties.

A difference no larger than a metric's variation threshold is a tie
(:func:`analysis.thresholds.is_tie`); a threshold of 0 makes every difference
count (cycle counts are exact).

* ``a`` **dominates** ``b`` when it is no worse in both metrics and better in
  one (compared exactly).
* ``a`` **dominates ``b`` beyond the variation** when, metric by metric, it is
  better than ``b`` beyond the threshold or tied with it, and better beyond
  the threshold in at least one metric. Nothing ``b`` offers is then larger
  than the variation.

Each point gets one status:

``front``
    on the exact front, and no point dominates it beyond the variation;
``front by a tie``
    on the exact front, but another point dominates it beyond the variation:
    its only advantage lies inside the variation;
``tied with the front``
    dominated, but by no point beyond the variation;
``dominated``
    dominated beyond the variation.

The points that no point dominates beyond the variation (``front`` and
``tied with the front``) are the ones the measurements cannot exclude.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from analysis.thresholds import is_tie

# What a ringed point of the design-space figures is, in words, for every caption that explains the ring:
# a point no other qualifying point dominates beyond the variation (status front or tied with the front).
RING_RULE = ("no other configuration that meets the target is better beyond the variation in one quantity while "
             "tied with it or better in the other")
RING_RULE_SHORT = "not beaten beyond a tie"

FRONT = "front"
FRONT_BY_TIE = "front by a tie"
TIED = "tied with the front"
DOMINATED = "dominated"


@dataclass(frozen=True)
class Point:
    key: str
    x: float
    y: float


@dataclass
class Verdict:
    key: str
    exact_front: bool
    status: str
    dominated_by: list[str] = field(default_factory=list)   # beyond the variation
    ties: list[str] = field(default_factory=list)            # tied in both metrics

    @property
    def not_excluded(self) -> bool:
        return self.status in (FRONT, TIED)


def compare(a: float, b: float, tol_pct: float) -> int:
    """+1 when ``a`` is smaller than ``b`` beyond ``tol_pct``, -1 when larger,
    0 for a tie."""
    if tol_pct > 0 and is_tie(a, b, tol_pct):
        return 0
    if a == b:
        return 0
    return 1 if a < b else -1


def dominates(a: Point, b: Point) -> bool:
    return a.x <= b.x and a.y <= b.y and (a.x < b.x or a.y < b.y)


def dominates_beyond(a: Point, b: Point, tol_x: float, tol_y: float) -> bool:
    cx, cy = compare(a.x, b.x, tol_x), compare(a.y, b.y, tol_y)
    return cx >= 0 and cy >= 0 and (cx > 0 or cy > 0)


def classify(points: list[Point], tol_x: float, tol_y: float) -> dict[str, Verdict]:
    keys = [p.key for p in points]
    if len(set(keys)) != len(keys):
        raise ValueError(f"duplicate keys in {keys}")
    out = {}
    for p in points:
        others = [q for q in points if q.key != p.key]
        exact = not any(dominates(q, p) for q in others)
        beyond = [q.key for q in others if dominates_beyond(q, p, tol_x, tol_y)]
        ties = [q.key for q in others if compare(q.x, p.x, tol_x) == 0 and compare(q.y, p.y, tol_y) == 0]
        if exact:
            status = FRONT_BY_TIE if beyond else FRONT
        else:
            status = DOMINATED if beyond else TIED
        out[p.key] = Verdict(p.key, exact, status, beyond, ties)
    return out


@dataclass
class Cheapest:
    """The smallest-cost member of a set and who it is not separated from."""

    key: str
    cost: float
    runner_up: str | None
    runner_up_cost: float | None
    margin_pct: float | None
    tied_with: list[str]

    @property
    def resolved(self) -> bool:
        return not self.tied_with


def cheapest(costs: dict[str, float], tol_pct: float) -> Cheapest:
    """Lowest cost; ``tied_with`` lists every other member within the
    threshold of it (an empty list: the cheapest is resolved)."""
    if not costs:
        raise ValueError("no members")
    order = sorted(costs, key=lambda k: (costs[k], k))
    best = order[0]
    runner = order[1] if len(order) > 1 else None
    margin = None if runner is None else 100.0 * (costs[runner] - costs[best]) / costs[best]
    tied = [k for k in order[1:] if is_tie(costs[k], costs[best], tol_pct)]
    return Cheapest(best, costs[best], runner, None if runner is None else costs[runner], margin, tied)
