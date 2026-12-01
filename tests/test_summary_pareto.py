"""Pareto fronts with ties (analysis/pareto.py) and the derived tables (analysis/tables.py)."""
from __future__ import annotations

import pytest

from analysis import pareto, tables
from analysis.join import build_designs
from analysis.pareto import DOMINATED, FRONT, FRONT_BY_TIE, TIED, Point, cheapest, classify, compare
from analysis.sources import Sources
from analysis.thresholds import variation_thresholds


def _status(points, tx, ty):
    return {k: v.status for k, v in classify(points, tx, ty).items()}


def test_exact_front_without_tolerance():
    pts = [Point("a", 1, 10), Point("b", 2, 5), Point("c", 3, 6), Point("d", 4, 1)]
    assert _status(pts, 0, 0) == {"a": FRONT, "b": FRONT, "c": DOMINATED, "d": FRONT}


def test_equal_points_do_not_dominate_each_other():
    pts = [Point("a", 1, 1), Point("b", 1, 1)]
    v = classify(pts, 0, 0)
    assert v["a"].status == v["b"].status == FRONT
    assert v["a"].ties == ["b"]


def test_a_dominated_point_within_the_variation_is_tied_with_the_front():
    # b is worse than a in both, but only by 2 % and 3 %: inside 5 %
    pts = [Point("a", 100, 100), Point("b", 102, 103)]
    v = classify(pts, 5, 5)
    assert v["a"].status == FRONT and v["b"].status == TIED
    assert v["b"].dominated_by == [] and v["b"].ties == ["a"]


def test_a_front_point_whose_lead_is_a_tie_is_front_by_a_tie():
    # c is 3 % smaller than r (a tie) and 40 % slower (resolved): exact front, but no real advantage
    pts = [Point("r", 17.1, 9203), Point("c", 24.05, 8917)]
    v = classify(pts, 5.7, 5.4)
    assert v["c"].exact_front and v["c"].status == FRONT_BY_TIE and v["c"].dominated_by == ["r"]
    assert v["r"].status == FRONT
    # with a threshold below 3 % the area lead is resolved and c is on the front
    v = classify(pts, 5.7, 2.0)
    assert v["c"].status == FRONT


def test_dominated_beyond_the_variation():
    pts = [Point("a", 1, 1), Point("b", 2, 1.01)]
    v = classify(pts, 5, 5)
    assert v["b"].status == DOMINATED and v["b"].dominated_by == ["a"]
    assert v["b"].not_excluded is False and v["a"].not_excluded is True


def test_difference_equal_to_the_threshold_is_a_tie():
    assert compare(100.0, 105.0, 5.0) == 0
    assert compare(100.0, 105.0001, 5.0) == 1
    assert compare(105.0001, 100.0, 5.0) == -1
    assert compare(2.0, 3.0, 0.0) == 1


def test_duplicate_keys_are_rejected():
    with pytest.raises(ValueError):
        classify([Point("a", 1, 1), Point("a", 2, 2)], 0, 0)


def test_cheapest_resolved_and_tied():
    c = cheapest({"a": 100.0, "b": 120.0, "c": 130.0}, 5.0)
    assert (c.key, c.resolved, c.runner_up, round(c.margin_pct, 6)) == ("a", True, "b", 20.0)
    c = cheapest({"a": 100.0, "b": 104.0, "c": 105.0, "d": 106.0}, 5.0)
    assert (c.key, c.resolved, c.tied_with) == ("a", False, ["b", "c"])
    assert cheapest({"a": 1.0}, 5.0).runner_up is None


# ------------------------------------------------------------- on the results

@pytest.fixture(scope="module")
def data():
    src = Sources()
    designs, _, _ = build_designs(src)
    return designs, variation_thresholds(src)


@pytest.mark.parametrize("name,x,y,tx", [("pareto_time", "time_per_transform_ns", "syn_ach_area_um2", "period"),
                                         ("pareto_latency", "latency_ns", "syn_ach_area_um2", "period"),
                                         ("pareto_ii", "cyc_ii_cycles", "syn_common_area_um2", None)])
def test_front_tables_are_consistent(data, name, x, y, tx):
    designs, th = data
    t = getattr(tables, name)(designs, th)
    manifest = [r["config"] for r in designs if not r["variant"]]
    assert sorted(r["config"] for r in t) == sorted(manifest)          # every manifest row, no variant
    tol_x = th.period_pct if tx == "period" else 0.0
    q = [r for r in t if r["status"] in (FRONT, TIED, FRONT_BY_TIE, DOMINATED)]
    pts = {r["config"]: Point(r["config"], float(r[x]), float(r[y])) for r in q}
    for r in t:
        d = next(d for d in designs if d["config"] == r["config"])
        if r["status"] == tables.NOT_QUALIFIED:
            assert d["acc_meets_target"] != "pass"
        elif r["status"] == tables.NO_COMMON:
            assert name == "pareto_ii" and d["syn_common_met"] != "yes"
        else:
            assert d["acc_meets_target"] == "pass"
            me = pts[r["config"]]
            beyond = [k for k, p in pts.items() if k != me.key and pareto.dominates_beyond(p, me, tol_x, th.area_pct)]
            assert sorted(r["dominated_beyond_variation_by"].split()) == sorted(beyond)
            assert (r["status"] in (FRONT, TIED)) == (not beyond)
            assert (r["exact_front"] == "yes") == (not any(pareto.dominates(p, me) for k, p in pts.items() if k != me.key))


def test_cheapest_per_architecture(data):
    designs, th = data
    rows = tables.cheapest(designs, th)
    assert [r["arch"] for r in rows] == list(tables.ARCH_ORDER)
    for r in rows:
        q = [d for d in designs if d["arch"] == r["arch"] and not d["variant"] and d["syn_common_met"] == "yes"
             and d["acc_meets_target"] == "pass"]
        assert float(r["syn_common_area_um2"]) == min(float(d["syn_common_area_um2"]) for d in q)
        assert sorted(r["qualifying"].split()) == sorted(d["config"] for d in q)
        assert (r["resolved"] == "yes") == (r["tied_with"] == "")


def test_cheapest_agrees_with_the_accuracy_track(data):
    """Cross-track check: results/accuracy names the same cheapest configuration per architecture."""
    import csv
    from analysis.sources import ROOT
    designs, th = data
    acc = {r["family"]: r["cheapest_qualifying"] for r in csv.DictReader(open(ROOT / "results/accuracy/lowest_cost_qualifying.csv"))}
    for r in tables.cheapest(designs, th):
        assert acc[r["arch"]] == r["cheapest"]


def test_defaults_table_has_both_stages_and_leaves_unmeasured_cells_empty(data):
    designs, _ = data
    rows = tables.defaults(designs)
    assert len(rows) == 2 * sum(d["default_design"] == "yes" for d in designs)
    for r in rows:
        assert r["cell_area_um2"] and r["energy_per_transform_pj"]
        assert bool(r["robot_duty_power_uw"]) == (r["stage"] == "post-synthesis")
