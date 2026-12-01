"""Tests of what the cycle track reads from results/synth beyond the clocks:
the clock limiter, the synthesis period variation (tie rule), the input-path
ablation, the common period's rule, and the README sentences built on them
(experiments/workload.py, cycle_unroll.py, cycle_readme.py).

    source env.sh && python -m pytest tests/test_cycle_synth_link.py -q

No simulator is needed.
"""
from __future__ import annotations

import json
from fractions import Fraction

import pytest

from experiments import cycle_readme, workload
from experiments import cycle_metrics as cm
from experiments import cycle_record as rec
from experiments import cycle_unroll as unroll
from parkfx import Config

VARIATION_HEADER = ("quantity,set,why_equal,members,min,min_config,max,max_config,spread_pct,"
                    "threshold_pct,sets_threshold\n")


# --------------------------------------------------------------------------
# Synthesis inputs
# --------------------------------------------------------------------------

def test_period_variation_is_exact_and_the_largest_period_set(tmp_path, monkeypatch):
    path = tmp_path / "variation.csv"
    path.write_text(VARIATION_HEADER
                    + "area_um2,a,w,2,100.00,x,200.00,y,100.0,100.0,yes\n"
                    + "period_ns,p,w,17,1.750,lut64,1.850,fold6,5.7,5.7,yes\n"
                    + "period_ns,q,w,3,2.000,a,2.050,b,2.5,5.7,\n")
    monkeypatch.setattr(workload, "VARIATION_PATH", path)
    v = workload.load_period_variation()
    assert v.pct == Fraction(100, 1750) * 100 and v.sets == ("p",)   # 5.714... %, not 5.7
    # The set that defines the threshold is itself a tie under it, as in results/synth.
    assert v.within(Fraction("1.850"), Fraction("1.750"))
    assert not v.within(Fraction("1.851"), Fraction("1.750"))
    path.write_text(VARIATION_HEADER + "area_um2,a,w,2,1,x,2,y,100.0,100.0,yes\n")
    assert workload.load_period_variation() is None
    path.unlink()
    assert workload.load_period_variation() is None


def test_clock_limiter_joins_class_and_stage():
    row = {"limiting_class_at_first_fail": "reg2reg=in2reg",
           "limiting_stage_at_first_fail": "mult=lut_rom"}
    assert workload.clock_limiter(row) == "reg2reg=in2reg mult=lut_rom"
    assert workload.clock_limiter({"achieved_period_ns": "1.8"}) == ""


def test_achieved_clock_carries_its_limiter_into_the_row_only_with_a_clock():
    row = {"achieved_period_ns": "1.850", "stage": "s", "_file": "x.csv",
           "limiting_class_at_first_fail": "in2reg", "limiting_stage_at_first_fail": "rot_rotation"}
    clock = workload.achieved_clock("rfold14", {"rfold14": row})
    assert clock.limiter == "in2reg rot_rotation"
    m = workload.Measured(Config.from_name("rfold14"), "default", 16, 16, 15, cm.PASS)
    tick = workload.Tick(Fraction(10_000), Fraction(1))
    assert workload.workload_row(m, clock, tick, {})["clock_limiter"] == "in2reg rot_rotation"
    other = {"extension": workload.Revision("extension", False, ("rtl/x.sv",))}
    row["_file"] = rec.relative(workload.ACHIEVED_EXTENSION_PATH)
    left = workload.achieved_clock("rfold14", {"rfold14": row}, other)
    assert workload.workload_row(m, left, tick, {})["clock_limiter"] == ""


def write_ablation(path, rows):
    path.write_text("config,achieved_period_ns,variant,limiting_class_at_first_fail,"
                    "limiting_stage_at_first_fail\n" + "".join(f"{r}\n" for r in rows))


def test_input_ablation_pairs_each_inputs0_row_with_its_constrained_clock(tmp_path, monkeypatch):
    path = tmp_path / "achieved_clock_ablation.csv"
    write_ablation(path, ["fold14-hold0,1.800,hold0,reg2reg,mult",
                          "rfold14-inputs0,1.550,inputs0,reg2reg,rot_rotation",
                          "rpipe14-inputs0,,inputs0,,",
                          "rfold9-inputs0,1.500,inputs0,reg2reg,rot_rotation"])
    monkeypatch.setattr(workload, "ABLATION_PATH", path)
    monkeypatch.setattr(workload, "RTL_SOURCES_PATH", tmp_path / "rtl_sources.csv")
    monkeypatch.setattr(rec, "ROOT", tmp_path)
    achieved = {"rfold14": {"achieved_period_ns": "1.850",
                            "limiting_class_at_first_fail": "in2reg",
                            "limiting_stage_at_first_fail": "rot_rotation"},
                "rpipe14": {"achieved_period_ns": "1.850"}}
    rows = workload.load_input_ablation(achieved)
    assert rows == [{"config": "rfold14", "achieved_period_ns": "1.850",
                     "clock_limiter": "in2reg rot_rotation", "inputs_false_period_ns": "1.550",
                     "inputs_false_clock_limiter": "reg2reg rot_rotation",
                     "source": "achieved_clock_ablation.csv: rfold14-inputs0"}]
    current = {c: workload.Revision(c, True, ()) for c in ("sweep", "extension", "common")}
    assert workload.current_ablation(achieved, current,
                                     workload.Revision("inputs", True, ()))[0] == rows
    rows_out, why = workload.current_ablation(achieved, current,
                                              workload.Revision("inputs", False, ("rtl/a.sv",)))
    assert rows_out == [] and "campaign inputs" in why and "rtl/a.sv" in why
    # A stale common campaign does not matter here: no common clock is quoted.
    stale_common = {**current, "common": workload.Revision("common", False, ("rtl/b.sv",))}
    assert workload.current_ablation(achieved, stale_common,
                                     workload.Revision("inputs", True, ()))[0] == rows
    path.unlink()
    assert workload.load_input_ablation(achieved) == []


def test_common_clock_note_quotes_the_rule_of_the_period():
    rows = [{"config": "lut256", "clock": "common post-synthesis 526.3 MHz",
             "clock_kind": "common", "clock_mhz": "526.3", "clock_stage": "s",
             "clock_source": "x"}]
    note = workload.clock_notes(rows, "largest achieved period of the rows")
    assert "chosen as the largest achieved period of the rows (`period_rule`)" in note
    assert "results/synth/README.md" in workload.clock_notes(rows)


def test_record_keeps_rule_variation_and_ablation():
    v = workload.PeriodVariation(Fraction(40, 7), ("p",))
    common = workload.CommonPeriod("1.900", frozenset(), frozenset(), "rule")
    record = workload.make_record([], {}, {}, common, v, ([{"config": "rfold14"}], ""))
    assert record["common_period_rule"] == "rule"
    assert record["period_variation"]["pct"] == "5.714"
    assert record["inputs_false_ablation"]["rows"] == [{"config": "rfold14"}]
    assert workload.make_record([], {}, {})["period_variation"] is None


# --------------------------------------------------------------------------
# Unrolling: shortest time per kind and ties
# --------------------------------------------------------------------------

def measured_row(latency: int, ii: int) -> dict[str, str]:
    return {"measured_latency_min": str(latency), "measured_latency_max": str(latency),
            "measured_ii_steady_min": str(ii), "measured_ii_steady_max": str(ii),
            "measured_burst_duration": str(1023 * ii + latency)}


def test_unroll_marks_the_shortest_time_of_each_kind_and_its_ties():
    configs = [Config("fold", n_iter=14, unroll=u) for u in (1, 2, 7, 14)]
    measured = {c.name: measured_row(c.latency, c.ii) for c in configs}
    periods = {"fold14": "1.800", "fold14u2": "2.500", "fold14u7": "5.940", "fold14u14": "9.380"}
    clocks = {n: workload.Clock("a", "achieved", Fraction(10**9) / Fraction(p), "src", "st",
                                "current", "reg2reg rotation") for n, p in periods.items()}
    variation = workload.PeriodVariation(Fraction(40, 7), ("p",))
    rows = {r["config"]: r for r in unroll.build_rows(configs, measured, clocks, variation)}
    assert rows["fold14u2"]["latency_ns_shortest"] == unroll.SHORTEST       # 27.50 ns
    assert rows["fold14"]["latency_ns_shortest"] == ""                       # 32.40 ns, +17.8 %
    assert rows["fold14"]["latency_ns_vs_shortest_pct"] == "17.8"
    assert rows["fold14u7"]["ii_ns_shortest"] == unroll.SHORTEST            # 17.82 ns
    assert rows["fold14u14"]["ii_ns_shortest"] == unroll.TIE                # 18.76 ns, +5.3 %
    assert rows["fold14u14"]["clock_limiter"] == "reg2reg rotation"
    # Without a variation there is no tie decision at all.
    plain = unroll.build_rows(configs, measured, clocks)
    assert all(r["latency_ns_shortest"] == r["ii_ns_shortest"] == "" for r in plain)


def test_unroll_table_marks_shortest_and_tie():
    row = {c: "" for c in unroll.COLUMNS}
    row.update({"config": "x", "unroll": "1", "design_rotation_cycles": "14",
                "measured_latency": "18", "design_latency_formula": "C + 4",
                "design_latency": "18", "measured_ii": "15", "design_ii_formula": "C + 1",
                "design_ii": "15", "measured_burst_duration": "15363",
                "achieved_period_ns": "1.800", "clock_limiter": "reg2reg mult",
                "latency_ns": "32.40", "ii_ns": "27.00", "latency_ns_shortest": "tie",
                "ii_ns_shortest": "shortest", "clock_stage": "st"})
    text = unroll.unroll_table([row])
    assert "32.40 (tie)" in text and "27.00 (shortest)" in text and "reg2reg mult" in text
    assert "5.7 % synthesis period variation" in unroll.clock_note([row], "5.714")


# --------------------------------------------------------------------------
# The committed results
# --------------------------------------------------------------------------

def test_committed_record_quotes_the_variation_and_ablation_it_reads_now():
    record = json.loads(workload.RECORD_PATH.read_text())
    v = workload.load_period_variation()
    assert (record["period_variation"] or {}).get("pct") == (
        None if v is None else f"{float(v.pct):.3f}"), "stale: run python -m experiments.workload"
    current = workload.current_rtl()
    expected = workload.current_ablation(
        workload.load_achieved(), workload.load_revisions(current),
        workload.load_revisions(current, (workload.ABLATION_CAMPAIGN,))[workload.ABLATION_CAMPAIGN])
    assert record["inputs_false_ablation"]["rows"] == expected[0]
    assert record["inputs_false_ablation"]["left_out"] == expected[1]


def test_committed_limiters_are_those_of_the_achieved_clock_files():
    achieved = workload.load_achieved()
    for r in rec.read_csv(workload.CSV_PATH):
        if r["clock_kind"] == "achieved" and r["clock_mhz"]:
            assert r["clock_limiter"] == workload.clock_limiter(achieved[r["config"]]), r["config"]
        else:
            assert r["clock_limiter"] == "", r["config"]


def test_committed_unroll_ties_follow_the_recorded_variation():
    record = json.loads(workload.RECORD_PATH.read_text())
    if not record["period_variation"]:
        pytest.skip("no synthesis period variation")
    pct = float(record["period_variation"]["pct"])
    rows = rec.read_csv(unroll.CSV_PATH)
    for arch in {r["arch"] for r in rows}:
        mine = [r for r in rows if r["arch"] == arch and r["latency_ns"]]
        for key in ("latency_ns", "ii_ns"):
            best = min(float(r[key]) for r in mine)
            for r in mine:
                over = float(r[f"{key}_vs_shortest_pct"])
                assert (r[f"{key}_shortest"] == unroll.SHORTEST) == (over == 0), r["config"]
                if r[f"{key}_shortest"] == unroll.TIE:
                    assert over <= pct + 0.05, r["config"]
                elif r[f"{key}_shortest"] == "":
                    assert over >= pct - 0.05 and float(r[key]) > best, r["config"]


# --------------------------------------------------------------------------
# README sentences
# --------------------------------------------------------------------------

def test_readme_states_time_ties_limiters_and_the_input_ablation():
    s = cycle_readme.Sources()
    text = cycle_readme.unroll_time_finding(s)
    if not text:
        pytest.skip("no achieved clock of the current RTL")
    assert "Unfolding in time" in text and "(tie)" in text and "clock_limiter" in text
    assert "are ties" in text
    limits = cycle_readme.rotator_limit(s)
    assert "rotator configurations the achieved clock is set first by the input path" in limits
    if cycle_readme.ablation_rows(s):
        assert "With every input path declared false" in limits
        assert "never uses in its tables" in text
    assert "At their achieved clocks" in cycle_readme.throughput_finding(s)


def test_readme_without_synthesis_facts_falls_back(monkeypatch):
    s = cycle_readme.Sources()
    s.load_record = {**s.load_record, "period_variation": None,
                     "inputs_false_ablation": {"rows": []}}
    assert cycle_readme.tie_text(s) == ""
    assert cycle_readme.ablation_text(s, "unroll") == ""
    s.load = [{**r, "clock_mhz": ""} if r["clock_kind"] == "achieved" else r for r in s.load]
    assert "can be set by its input path" in cycle_readme.rotator_limit(s)
    assert cycle_readme.achieved_span(s, "lut256") == ""
    s.unroll = [{**r, "latency_ns": ""} for r in s.unroll]
    assert cycle_readme.unroll_time_finding(s) == ""
    assert "does not measure" in cycle_readme.unroll_finding(s)
