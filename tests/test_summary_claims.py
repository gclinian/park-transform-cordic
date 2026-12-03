"""The claim registry (report/claims.py) and the committed results/summary."""
from __future__ import annotations

import copy
import re

import pytest

from analysis import tables
from analysis.build import check
from analysis.join import build_designs
from analysis.sources import ROOT, Sources
from analysis.thresholds import Thresholds, variation_thresholds
from report import claims
from report.claims import REGISTRY, ClaimFailure, Context, evaluate

KINDS = set(claims.KINDS)


def _context(designs=None, th=None):
    src = Sources()
    d, _, stages = build_designs(src)
    designs = designs or d
    th = th or variation_thresholds(src)
    tabs = {"pareto_time": tables.pareto_time(designs, th), "pareto_latency": tables.pareto_latency(designs, th),
            "pareto_ii": tables.pareto_ii(designs, th), "cheapest": tables.cheapest(designs, th),
            "cost_accuracy": tables.cost_accuracy(designs, th), "defaults": tables.defaults(designs)}
    return Context(src, designs, th, tabs, stages)


def test_every_claim_holds_on_the_committed_results():
    results = evaluate(_context())
    assert results and all(r.holds for r in results)


def test_claims_are_declared_completely():
    ids = [c.id for c in REGISTRY]
    assert len(ids) == len(set(ids))
    for c in REGISTRY:
        assert c.kind in KINDS, c.id
        assert c.reads and c.section in claims.SECTIONS, c.id
        if c.section in claims.SUMMARY_SECTIONS:
            assert c.statement, c.id
        # a statement says what must hold, not a measured value
        assert not re.search(r"\d+\.\d+", c.statement or ""), c.id


def test_a_claim_that_no_longer_holds_stops_the_build():
    ctx = _context()
    designs = copy.deepcopy(ctx.designs)
    # make the pipelined CORDIC smaller than the folded one at N = 14
    for r in designs:
        if r["config"] == "pipe14":
            r["syn_common_area_um2"] = "1000.00"
    with pytest.raises(ClaimFailure, match="tech.folding"):
        evaluate(_context(designs=designs))


def test_a_smaller_tie_threshold_names_the_claims_that_rest_on_ties():
    src = Sources()
    th = variation_thresholds(src)
    small = Thresholds(th.area_pct / 3, th.period_pct, th.area_set, th.period_set, "test", "test")
    results = evaluate(_context(th=small), strict=False)
    failed = {r.claim.id for r in results if not r.holds}
    assert "rq1.rotators" in failed                 # rpipe8 and lut256 differ by more than a third of the threshold
    assert "rq1.cheapest.lut" not in failed         # resolved by far more than the threshold


def test_readme_carries_every_claim_and_no_failed_one():
    text = (ROOT / "results/summary/README.md").read_text()
    for r in evaluate(_context()):
        if r.claim.section in claims.SUMMARY_SECTIONS:
            assert r.text in text, r.claim.id


def test_committed_summary_is_what_the_build_produces():
    problems = check()
    assert not problems, "\n".join(problems) + "\nrun `make summary` and commit results/summary"
