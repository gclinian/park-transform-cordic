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
    assert [(r["min_config"], r["max_config"], r["members"]) for r in v.rows] == [
        ("lut64", "fold6", "17")]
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


@pytest.mark.parametrize("slack, state", [
    ("-0.028", workload.FAILS), ("-0.000", workload.FAILS), ("0.000", workload.ZERO_SLACK),
    ("0.047", workload.MET), ("", "")])
def test_input_path_state_reads_the_slack_as_results_synth_prints_it(slack, state):
    assert workload.input_path_state(slack) == state


def test_achieved_clock_carries_the_slacks_one_step_below_into_both_tables():
    row = {"achieved_period_ns": "1.900", "stage": "s", "_file": "x.csv",
           "limiting_class_at_first_fail": "reg2reg", "limiting_stage_at_first_fail": "rot_rotation",
           "first_fail_below_ns": "1.850", "reg2reg_slack_at_first_fail_ns": "-0.000",
           "in2reg_slack_at_first_fail_ns": "0.000"}
    clock = workload.achieved_clock("rpipe14u2", {"rpipe14u2": row})
    m = workload.Measured(Config.from_name("rpipe14u2"), "x", 9, 9, 1, cm.PASS)
    tick = workload.Tick(Fraction(10_000), Fraction(1))
    got = workload.workload_row(m, clock, tick, {})
    assert (got["first_fail_below_ns"], got["reg2reg_slack_at_first_fail_ns"],
            got["in2reg_slack_at_first_fail_ns"], got["input_path_at_first_fail"]) == (
        "1.850", "-0.000", "0.000", workload.ZERO_SLACK)
    assumed = workload.Clock("assumed 100 MHz", "assumed", Fraction(10**8), "t")
    assert workload.workload_row(m, assumed, tick, {})["input_path_at_first_fail"] == ""
    cfg = Config.from_name("rpipe14u2")
    urow = unroll.build_rows([cfg], {cfg.name: measured_row(9, 1)}, {cfg.name: clock})[0]
    assert urow["input_path_at_first_fail"] == workload.ZERO_SLACK
    assert "zero slack (0.000)" in unroll.unroll_table([urow])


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
                     "clock_limiter": "in2reg rot_rotation", "first_fail_below_ns": "",
                     "reg2reg_slack_at_first_fail_ns": "", "in2reg_slack_at_first_fail_ns": "",
                     "inputs_false_period_ns": "1.550",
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
    if v is not None:
        assert [d["set"] for d in record["period_variation"]["defining_rows"]] == list(v.sets)
        assert [(d["min"], d["max"]) for d in record["period_variation"]["defining_rows"]] == [
            (r["min"], r["max"]) for r in v.rows]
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
            a = achieved[r["config"]]
            assert r["clock_limiter"] == workload.clock_limiter(a), r["config"]
            assert (r["first_fail_below_ns"], r["reg2reg_slack_at_first_fail_ns"],
                    r["in2reg_slack_at_first_fail_ns"]) == (
                a["first_fail_below_ns"], a["reg2reg_slack_at_first_fail_ns"],
                a["in2reg_slack_at_first_fail_ns"]), r["config"]
            assert r["input_path_at_first_fail"] == workload.input_path_state(
                a["in2reg_slack_at_first_fail_ns"]), r["config"]
        else:
            assert r["clock_limiter"] == r["input_path_at_first_fail"] == "", r["config"]
    load = {r["config"]: r for r in rec.read_csv(workload.CSV_PATH)
            if r["clock_kind"] == "achieved"}
    for r in rec.read_csv(unroll.CSV_PATH):
        for key in ("clock_limiter", "in2reg_slack_at_first_fail_ns", "input_path_at_first_fail"):
            assert r[key] == load[r["config"]][key], (r["config"], key)


def input_dependent_in_synth() -> set[str]:
    """Configurations whose in2reg slack one step below the achieved period, as
    results/synth prints it, is negative or zero."""
    return {name for name, a in workload.load_achieved().items()
            if a.get("in2reg_slack_at_first_fail_ns", "") != ""
            and float(a["in2reg_slack_at_first_fail_ns"]) <= 0}


def test_readme_names_every_configuration_whose_input_path_may_hold_the_clock():
    """Not only those whose input path fails first: a co-failing or zero-slack
    input path can hold the clock too (rpipe14: reg2reg -0.000 ns one step below,
    yet 1.100 ns with every input path false)."""
    s = cycle_readme.Sources()
    rows = [r for r in s.load_rows("achieved") if r["clock_mhz"]]
    if not rows:
        pytest.skip("no achieved clock of the current RTL")
    expected = input_dependent_in_synth() & {r["config"] for r in rows}
    text = cycle_readme.input_limit(s)
    assert f"In {len(expected)} of {len(rows)} configurations the input path" in text
    for name in expected:
        assert f"{name} " in text or f"{name}," in text or f"{name})" in text, name
    assert {r["config"] for r in rows if cycle_readme._input_dependent(r)} == expected
    assert text in cycle_readme.README_PATH.read_text()


def test_limiter_text_does_not_say_unroll_2_frees_a_rotator_from_its_input_path():
    s = cycle_readme.Sources()
    text = cycle_readme.limiter_text(s.unroll)
    if not text:
        pytest.skip("no limiter")
    assert "changes the path that sets the clock" not in text
    rows = {r["config"]: r for r in s.unroll}
    for name in ("rfold14u2", "rpipe14u2"):
        if cycle_readme._input_dependent(rows[name]):
            assert f"{name} (in2reg {rows[name]['in2reg_slack_at_first_fail_ns']} ns)" in text
    # Rotators whose input path clears at UNROLL 2 get no such sentence.
    cleared = [{**r, "input_path_at_first_fail": workload.MET} if r["unroll"] != "1" else r
               for r in s.unroll]
    assert "still fails" not in cycle_readme.limiter_text(cleared)
    assert "brings the rotation chain into the path that fails first" in text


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
    assert "are marked ties" in text
    limits = cycle_readme.input_limit(s)
    assert "fails or sits at zero slack one ladder step below the achieved period" in limits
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
    assert "can be set by its input path" in cycle_readme.input_limit(s)
    assert cycle_readme.achieved_span(s, "lut256") == ""
    s.unroll = [{**r, "latency_ns": ""} for r in s.unroll]
    assert cycle_readme.unroll_time_finding(s) == ""
    assert "does not measure" in cycle_readme.unroll_finding(s)


# --------------------------------------------------------------------------
# The input-path ablation: like with like
# --------------------------------------------------------------------------

def test_rotator_unroll_times_are_not_compared_across_constraint_sets():
    """The ablation ran only the UNROLL = 1 rotators, so no UNROLL comparison
    under it is stated; the rows it did not run whose input path may hold the
    clock are named instead."""
    s = cycle_readme.Sources()
    rows = cycle_readme.ablation_rows(s)
    if not rows:
        pytest.skip("no input-path ablation of the current RTL")
    text = cycle_readme.unroll_time_finding(s)
    assert "would be tied" not in text and "would be shorter" not in text
    scope = cycle_readme.ablation_scope(s)
    ran = {a["config"] for a in rows}
    for r in s.unroll:
        if (Config.from_name(r["config"]).arch in {Config.from_name(n).arch for n in ran}
                and r["config"] not in ran and cycle_readme._input_dependent(r)):
            assert f"{r['config']} (in2reg" in scope, r["config"]
    assert "not compared here" in scope and scope in text


def test_ablation_scope_ranks_unroll_only_when_the_ablation_ran_every_row():
    s = cycle_readme.Sources()
    rpipe = [r for r in s.unroll if r["arch"] == "rpipe"]
    periods = {"rpipe14": "1.100", "rpipe14u2": "1.500", "rpipe14u4": "3.000",
               "rpipe14u7": "5.000", "rpipe14u14": "9.000"}
    s.load_record = {**s.load_record, "inputs_false_ablation": {"rows": [
        {"config": n, "achieved_period_ns": "1", "clock_limiter": "", "first_fail_below_ns": "",
         "reg2reg_slack_at_first_fail_ns": "", "in2reg_slack_at_first_fail_ns": "",
         "inputs_false_period_ns": p} for n, p in periods.items()]}}
    assert len(rpipe) == len(periods)
    text = cycle_readme.ablation_scope(s)
    # rpipe14 16 x 1.100 = 17.60 ns, rpipe14u2 9 x 1.500 = 13.50 ns: compared within the ablation.
    assert "the shortest rpipe latency is at UNROLL 2 (13.50 ns)" in text
    assert "not measured" not in text
    del periods["rpipe14u4"]
    s.load_record["inputs_false_ablation"]["rows"] = [
        r for r in s.load_record["inputs_false_ablation"]["rows"] if r["config"] in periods]
    assert "not measured: the ablation ran rpipe at UNROLL 1, 2, 7 and 14 only" in (
        cycle_readme.ablation_scope(s))


def test_ablation_bound_needs_a_failing_reg2reg_path_and_a_shorter_ablation_period():
    s = cycle_readme.Sources()
    base = {"config": "rpipe14", "achieved_period_ns": "1.850", "clock_limiter": "",
            "first_fail_below_ns": "1.800", "reg2reg_slack_at_first_fail_ns": "-0.000",
            "in2reg_slack_at_first_fail_ns": "-0.015", "inputs_false_period_ns": "1.100"}
    s.load_record = {**s.load_record, "inputs_false_ablation": {"rows": [base]}}
    assert ("rpipe14 failed at 1.800 ns (slack -0.000 ns), yet with every input path false "
            "they closed at 1.100 ns (") in cycle_readme.ablation_bound(s)
    s.load_record["inputs_false_ablation"]["rows"] = [
        {**base, "reg2reg_slack_at_first_fail_ns": "0.004"}]
    assert cycle_readme.ablation_bound(s) == ""
    s.load_record["inputs_false_ablation"]["rows"] = [{**base, "inputs_false_period_ns": "1.800"}]
    assert cycle_readme.ablation_bound(s) == ""


# --------------------------------------------------------------------------
# The tie rule: where its threshold comes from and how far each tie is
# --------------------------------------------------------------------------

def test_ties_are_listed_with_their_margin_largest_first():
    rows = [{"config": "a", "latency_ns_shortest": "tie", "latency_ns_vs_shortest_pct": "2.0",
             "ii_ns_shortest": "", "ii_ns_vs_shortest_pct": "9.0"},
            {"config": "b", "latency_ns_shortest": "shortest", "latency_ns_vs_shortest_pct": "0.0",
             "ii_ns_shortest": "tie", "ii_ns_vs_shortest_pct": "5.3"}]
    assert cycle_readme._ties(rows) == [(5.3, "b result interval"), (2.0, "a latency")]


def test_readme_names_the_threshold_set_every_tie_and_the_ladder_step():
    s = cycle_readme.Sources()
    v = s.load_record.get("period_variation")
    ties = cycle_readme._ties(s.unroll)
    if not v or not ties:
        pytest.skip("no tie")
    text = cycle_readme.tie_text(s)
    for d in v["defining_rows"]:
        assert f"the spread of the {d['set']} ({d['members']} configurations" in text
    for pct, name in ties:
        assert f"{name} {pct:.1f} %" in text
        assert float(next(r["period_bracket_pct"] for r in s.unroll
                          if r["config"] == name.split()[0])) > 0
    # The tied UNROLL > 1 rows are limited by the rotation chain, the threshold set is not.
    if all("rotation" not in d["set"] for d in v["defining_rows"]):
        assert "borrowed" in text
    near = [name for pct, name in ties if pct >= float(v["pct"]) - 1]
    for name in near:
        assert name in text.split("least certain")[0].rsplit("borrowed from it", 1)[-1]
    assert "(`period_bracket_pct`)" in text and text in cycle_readme.README_PATH.read_text()
