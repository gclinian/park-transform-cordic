"""Tests of the synthesis report parsers, checks and tables (syn/); no tool needed.

    source env.sh && python -m pytest tests/test_synth_reports.py -q
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "syn"))

import analyse_synth  # noqa: E402


def _load(name: str, path: Path):
    """Import ``path`` as module ``name`` (once)."""
    import importlib.util
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


import check_synth  # noqa: E402
import parse_reports  # noqa: E402
import run_synth  # noqa: E402

MANIFEST = run_synth.load_manifest()

REGISTERS = """# register  lib_cell  feedback=0|1  pin=driver_lib_cell(driver_pin) ...
g_rfold_u_rot/busy_reg DFFSSRX2_RVT feedback=1 D=AOI21X1_RVT(Y) SETB=OR2X2_RVT(Y) RSTB=INVX1_RVT(Y)
g_rfold_u_rot/rot_reg_x__0_ DFFX1_RVT feedback=1 D=OR2X1_RVT(Y)
g_rfold_u_rot/u_reg_0_ DFFX1_RVT feedback=1 D=AO21X1_RVT(Y)
g_rfold_u_rot/u_reg_1_ DFFX2_RVT feedback=0 D=port(x[1])
"""
ELABORATED = """# register bits inferred at elaboration (hierarchical name, cell)
g_rfold.u_rot/busy_reg **SEQGEN**
g_rfold.u_rot/rot_reg[x][0] **SEQGEN**
g_rfold.u_rot/rot_reg[x][1] **SEQGEN**
g_rfold.u_rot/u_reg[0] **SEQGEN**
g_rfold.u_rot/u_reg[1] **SEQGEN**
g_rfold.u_rot/out_valid_reg **SEQGEN**
u_dp/out_valid_reg **SEQGEN**
u_dp/p_xc_reg[3] **SEQGEN**
"""
DC_LOG = """Information: The register 'rot_reg[x][1]' is a constant and will be removed. (OPT-1206)
Information: The register 'out_valid_reg' will be removed. (OPT-1207)
Information: In design 'park_core', the register 'g_pipe.u_trig/rot_z_reg[1][22]' is removed because it is merged to 'g_pipe.u_trig/rot_z_reg[1][21]'. (OPT-1215)
"""


def test_register_names_of_elaboration_messages_and_netlist_are_made_equal():
    assert parse_reports.canonical_register("g_pipe.u_trig/rot_z_reg[5][0]") == "g_pipe_u_trig/rot_z_reg_5__0_"
    assert parse_reports.canonical_register("g_fold.u_trig/rot_reg[x][3]") == "g_fold_u_trig/rot_reg_x__3_"
    assert parse_reports.register_group("g_pipe_u_trig/rot_z_reg_5__0_") == "g_pipe_u_trig/rot_z_reg"
    assert parse_reports.register_group("u_dp/out_valid_reg") == "u_dp/out_valid_reg"


def test_register_inventory_and_chain(tmp_path):
    (tmp_path / "registers.rpt").write_text(REGISTERS)
    (tmp_path / "registers_elab.rpt").write_text(ELABORATED)
    (tmp_path / "dc.log").write_text(DC_LOG)
    regs = parse_reports.parse_registers(tmp_path / "registers.rpt")
    assert [r["feedback"] for r in regs] == [True, True, True, False]
    assert regs[0]["pins"] == {"D": "AOI21X1_RVT(Y)", "SETB": "OR2X2_RVT(Y)", "RSTB": "INVX1_RVT(Y)"}
    elab = parse_reports.parse_elaborated_registers(tmp_path / "registers_elab.rpt")
    removed = parse_reports.parse_dc_log(tmp_path / "dc.log")["removed_names"]
    assert removed["merged"] == ["g_pipe.u_trig/rot_z_reg[1][22]"]
    chain = parse_reports.register_chain(elab, [r["name"] for r in regs],
                                         {"constant": removed["constant"], "unloaded": removed["unloaded"]})
    # 'rot_reg[x][1]' names no instance: it is the one elaborated bit it ends.
    assert chain["removed"]["constant"] == ["g_rfold_u_rot/rot_reg_x__1_"]
    # 'out_valid_reg' ends two elaborated bits; both are unmapped, the first is taken
    assert len(chain["removed"]["unloaded"]) == 1
    assert len(chain["silent"]) == 2 and "u_dp/p_xc_reg_3_" in chain["silent"]
    assert chain["unmatched"] == [] and chain["not_elaborated"] == []


def test_cones_resources_and_empty_timing_reports(tmp_path):
    (tmp_path / "cones.rpt").write_text("# cone  combinational_cells  area_um2\ndp_products 3140 9901.450240\n"
                                        "in_xy 0 0.000000\n")
    assert parse_reports.parse_cones(tmp_path / "cones.rpt") == {"dp_products": (3140, 9901.45024),
                                                                 "in_xy": (0, 0.0)}
    (tmp_path / "resources.rpt").write_text("""
Design : park_datapath
Resource Report for this hierarchy in file
| Cell           | Module         | Parameters | Contained Operations       |
| mult_x_2       | DW_mult_tc     | a_width=16 | mult_43 (park_datapath.sv:43) |
| mult_x_3       | DW_mult_tc     | a_width=16 | mult_44 (park_datapath.sv:44) |
Implementation Report
| mult_x_2           | DW_mult_tc       | pparch (area,speed)                 |
Design : park_rot_folded_14_1_1
Resource Report for this hierarchy in file
| ashr_5         | DW_rightsh     | A_width=25 | sra_121 (rot_common.sv:121) |
Datapath Report for DP_OP_69J1_122_7343
| DP_OP_69J1_122_7343  | mult_62_C84_C108_S2_rn (rot_common.sv:62)           |
|                      | add_63 (rot_common.sv:63)           |
Implementation Report
| ashr_5             | DW_rightsh       | astr (area)        |
""")
    res = parse_reports.parse_resources(tmp_path / "resources.rpt")
    assert res["parts"] == {"park_datapath": {"DW_mult_tc": 2}, "park_rot_folded_14_1_1": {"DW_rightsh": 1}}
    assert res["dp_mults"] == {"park_rot_folded_14_1_1": ["mult_62_C84_C108_S2_rn"]}
    assert res["mult_impl"] == ["pparch"]
    (tmp_path / "timing_in2out.rpt").write_text("Report : timing\nWire Load Model Mode: top\nNo paths.\n")
    assert parse_reports.parse_timing_optional(tmp_path / "timing_in2out.rpt") is None
    assert parse_reports.parse_timing_optional(tmp_path / "missing.rpt") is None
    (tmp_path / "timing_in2reg.rpt").write_text(
        "  Startpoint: x[2] (input port clocked by clk)\n  Endpoint: r_reg\n  Path Group: (none)\n"
        "  Point   Incr   Path\n  ------------------------------\n  x[2] (in)   0.046   0.646 r\n"
        "  data arrival time   4.908\n  ---------------\n  (Path is unconstrained)\n")
    assert parse_reports.parse_timing_optional(tmp_path / "timing_in2reg.rpt") is None
    assert parse_reports.limiting_class({"reg2reg": {"slack_ns": 0.2}, "in2reg": {"slack_ns": 0.0},
                                         "reg2out": None, "in2out": None}) == "in2reg"
    assert parse_reports.limiting_class({"reg2reg": {"slack_ns": 0.0}, "in2reg": {"slack_ns": 0.0},
                                         "reg2out": {"slack_ns": 1.2}, "in2out": None}) == "reg2reg=in2reg"


def test_scrubbed_reports_name_no_site_path(tmp_path):
    scrub = parse_reports.scrubber()
    snapshot = tmp_path / "rtl_snapshot"
    text = (f"        {snapshot}/rtl/park_rot_folded.sv\n"
            f"        {ROOT}/rtl/park_core.sv\n        /opt/site/tools/lib/x.db\n")
    out = scrub(text, tmp_path / "run", snapshot)
    assert "<rtl_snapshot>/rtl/park_rot_folded.sv" in out and "<repo>/rtl/park_core.sv" in out
    assert "<site-path>" in out
    assert not parse_reports.SITE_PATH.search(out.replace("<site-path>", ""))


CONSTRAINTS = """
   max_delay/setup ('clk' group)

                             Required        Actual
   Endpoint                 Path Delay     Path Delay        Slack
   -----------------------------------------------------------------
   u_dp/p_xs_reg_27_/D         1.651          1.670 r       -0.019  (VIOLATED)
   g_lut_u_trig/b_l1_reg_14_/D    1.651       1.666 r       -0.015  (VIOLATED)
   u_dp/v_reg_0_/D             1.651          1.659 r       -0.008  (VIOLATED)
   u_dp/p_yc_reg_3_/D          1.651          1.660 r       -0.009  (VIOLATED)
   u_dp/v_reg_14_/D            1.651          1.651 r        0.000  (VIOLATED: increase significant digits)


   max_transition

                             Required        Actual
   Net                      Transition     Transition        Slack
   -----------------------------------------------------------------
   g_fold_u_trig/N421          0.086          0.102         -0.017  (VIOLATED)
       PIN :   g_fold_u_trig/rot_reg_y__23_/Q    0.086    0.102   -0.017 (VIOLATED)
"""


def test_failing_endpoints_are_sorted_into_pipeline_stages(tmp_path):
    """Section 3 names what limits a clock from the endpoints that fail one
    ladder step below it, not from the worst path at the achieved period."""
    (tmp_path / "constraints.rpt").write_text(CONSTRAINTS)
    viol = parse_reports.parse_setup_violators(tmp_path / "constraints.rpt")
    assert len(viol) == 5 and viol[-1] == ("u_dp/v_reg_14_/D", parse_reports.SUB_PS_VIOLATION)
    slacks = parse_reports.stage_slacks(viol)
    assert slacks == {"mult": -0.019, "lut_rom": -0.015, "dp_sum": -0.008}
    assert parse_reports.stages_text(slacks) == "mult:-0.019 lut_rom:-0.015 dp_sum:-0.008"
    assert parse_reports.tied_worst(slacks) == ["mult", "lut_rom"]          # 4 ps apart: a tie
    assert parse_reports.tied_worst({"mult": -0.019, "lut_rom": -0.013}) == ["mult"]
    assert parse_reports.tied_worst({"mult": 0.001}) == []
    # a violation below the report's resolution prints as -0.000, not -0.001
    assert parse_reports.stages_text({"dp_sum": parse_reports.SUB_PS_VIOLATION}) == "dp_sum:-0.000"
    (tmp_path / "met.rpt").write_text("\n   max_transition\n")
    assert parse_reports.parse_setup_violators(tmp_path / "met.rpt") == []
    stage = parse_reports.endpoint_stage
    assert [stage(e) for e in ("u_dp/p_xc_reg_3_/D", "u_dp/out_valid_reg/D", "g_lut_u_trig/a_l1_reg_2_/D",
                               "g_fold_u_trig/out_cos_reg_1_/D", "g_pipe_u_trig/rot_z_reg_4__23_/D",
                               "g_fold_u_trig/cnt_reg_0_/D", "g_rpipe_u_rot/rot_x_reg_0__12_/D",
                               "g_rfold_u_rot/u_reg_3_/D", "g_rfold_u_rot/busy_reg/SETB", "u[3]")] == [
        "mult", "dp_sum", "lut_rom", "coef", "rotation", "engine_ctrl", "rot_rotation", "rot_out", "rot_ctrl",
        "output"]


def test_the_path_class_that_fails_first_ignores_classes_that_meet():
    def path(slack, met):
        return {"slack_ns": slack, "met": met}
    row = {"_split": {"reg2reg": path(-0.002, False), "in2reg": path(0.0, False), "reg2out": path(1.1, True),
                      "in2out": None}}
    assert parse_reports.first_fail_classes(row) == ["reg2reg", "in2reg"]   # in2reg fails below 0.5 ps
    row["_split"]["in2reg"] = path(0.0, True)
    assert parse_reports.first_fail_classes(row) == ["reg2reg"]
    row["_split"]["in2reg"] = path(-0.028, False)
    row["_split"]["reg2reg"] = path(-0.013, False)
    assert parse_reports.first_fail_classes(row) == ["in2reg"]


def test_xinit_rows_come_from_the_check_record(tmp_path, monkeypatch):
    build = tmp_path / "build"
    run = build / "xinit" / "fold14u4_4000ps"
    run.mkdir(parents=True)
    (run / "park_core.v").write_text("// Date : today\nmodule park_core;\nendmodule\n")
    (build / "xinit" / "rtl_snapshot").mkdir()
    (build / "xinit" / "rtl_snapshot" / "hashes.json").write_text("{}")
    record = {"simulator": "VCS X", "starts": ["x", "0"], "netlists": [{
        "config": "fold14u4", "campaign": "xinit", "period_ps": 4000,
        "netlist_sha256": parse_reports.netlist_sha256(run / "park_core.v"),
        "rtl_sha256": run_synth.current_rtl_hashes(ROOT),
        "runs": [{"start": "x", "compile_option": "", "run_option": "", "outcome": "testbench error",
                  "total_outputs": 7, "total_unknown": 7, "total_zero_outputs": 0, "total_zero_requests": 0,
                  "detail": f"protocol: malformed event line 'O 14 x x' in {tmp_path}/run/sim.log"},
                 {"start": "0", "compile_option": "+vcs+initreg+random", "run_option": "+vcs+initreg+0",
                  "outcome": "oracle", "transactions": 10, "mismatches": 0, "latency_cycles": [8],
                  "ii_cycles": [5], "total_outputs": 7, "total_unknown": 0, "detail": ""}]}]}
    (build / "xinit" / "xinit_check.json").write_text(__import__("json").dumps(record))
    monkeypatch.setattr(parse_reports, "BUILD_DIR", build)
    rows = parse_reports.xinit_rows(parse_reports.scrubber())
    assert [(r["start"], r["outcome"]) for r in rows] == [("x", "testbench error"), ("0", "oracle")]
    assert rows[1]["latency_cycles"] == "8" and rows[1]["ii_cycles"] == "5"
    assert all(r["netlist_is_the_campaigns"] == "yes" and r["rtl_is_current"] == "yes" for r in rows)
    assert str(tmp_path) not in rows[0]["detail"]
    (run / "park_core.v").write_text("module other;\nendmodule\n")
    assert parse_reports.xinit_rows(parse_reports.scrubber())[0]["netlist_is_the_campaigns"] == "no"


def test_the_multiplier_cone_is_restricted_to_the_datapath():
    """all_fanin -flat crosses instance boundaries: the product cone took about
    80 um^2 of operand buffers inside the engine until it was filtered."""
    text = (ROOT / "syn" / "dc_synth.tcl").read_text()
    assert re.search(r'dp_products fanin \[data_pins_of "u_dp/p_\*_reg\*"\] u_dp/', text)
    assert re.search(r'dp_products_fanin fanin \[data_pins_of "u_dp/p_\*_reg\*"\] ""', text)
    assert 'filter_collection $cells "full_name=~${within}*"' in text
    assert parse_reports.CONES["dp_products_fanin"] == "area_dp_products_fanin_um2"


# ---------------------------------------------------------------------------
# Ties: synthesis variation and the per-micro-rotation delay
# ---------------------------------------------------------------------------
def _summary_row(config, campaign, period, area_dp, met="yes", variant=""):
    return {"config": config, "campaign": campaign, "period_constraint_ns": period, "met": met,
            "variant": variant, "area_datapath_um2": area_dp}


def test_variation_thresholds_come_from_identical_rtl_only():
    """syn/variation.py: the area threshold is the widest u_dp spread over the
    met default runs at one constraint; rotators (no datapath), failing runs,
    ablation variants and reruns are left out; the period threshold is the
    multiplier-limited set; both exact from min and max."""
    summary = [_summary_row("lut64", "common", "1.900", "100.00"),
               _summary_row("lut128", "common", "1.900", "102.00"),
               _summary_row("lut128", "sweep", "1.900", "150.00"),           # a rerun: the common run is taken
               _summary_row("fold14", "common", "1.900", "130.00", met="no"),  # fails: not a member
               _summary_row("fold14-hold0", "hold", "1.900", "90.00", variant="hold0"),
               _summary_row("rfold8", "common", "1.900", "0"),                 # no datapath
               _summary_row("lut64", "sweep", "5.000", "100.00"),
               _summary_row("pipe8", "sweep", "5.000", "103.50"),
               _summary_row("pipe6", "sweep", "9.000", "50.00")]               # alone: no set
    perf = [{"config": c, "family": f, "unroll": u, "limiting_stage_at_first_fail": s, "achieved_period_ns": p,
             "time_per_transform_ns": tt, "area_um2": a, "area_time_um2_ns": str(round(float(tt) * float(a))),
             "pareto": pa}
            for c, f, u, s, p, tt, a, pa in (
                ("lut64", "lut", "", "mult", "1.750", "1.750", "100.00", "yes"),
                ("lut128", "lut", "", "mult=lut_rom", "1.850", "1.850", "102.00", ""),
                ("rfold8", "rotator", "1", "rot_rotation", "1.900", "17.100", "90.00", "yes"),
                ("rfold10", "rotator", "1", "rot_rotation", "1.850", "20.350", "200.00", ""))]

    class FakeInputs:
        pass
    inputs = FakeInputs()
    inputs.summary = summary
    rows, th = analyse_synth.variation(inputs, perf)
    area = [r for r in rows if r["quantity"] == "area_um2"]
    assert [(r["period_constraint_ns"], r["members"], r["min_config"], r["max_config"]) for r in area] == [
        ("1.900", 2, "lut64", "lut128"), ("5.000", 2, "lut64", "pipe8")]
    assert [r["sets_threshold"] for r in rows] == ["", "yes", "yes"]
    assert th["area_um2"].pct == pytest.approx(3.5) and th["area_um2"].min_config == "lut64"
    # 1.850 / 1.750: the set's own maximum is within its threshold, unrounded.
    assert th["period_ns"].within("1.850", "1.750") and rows[-1]["spread_pct"] == "5.714"
    assert th["area_time"].pct == pytest.approx(100 * (1.035 * 1.85 / 1.75 - 1))
    analyse_synth.mark_ties(perf, th)
    by = {r["config"]: r for r in perf}
    assert by["lut128"]["within_variation_of_fastest"] == "yes"       # 5.7 % slower: the set's edge, a tie
    assert by["rfold8"]["within_variation_of_fastest"] == ""
    assert by["lut64"]["pareto_not_separated_from"] == "lut128"
    assert by["rfold8"]["pareto_not_separated_from"] == ""
    assert by["lut64"]["within_variation_of_smallest"] == "" and by["rfold8"]["within_variation_of_smallest"] == "yes"


def test_every_consumer_reads_the_thresholds_from_the_one_definition():
    """The thresholds are defined once (syn/variation.py); every report that
    calls a difference a tie takes them through it, none parses the rounded
    percentages of variation.csv."""
    readers = ["syn/analyse_synth.py", "syn/write_readme.py", "experiments/accuracy_synth.py",
               "experiments/workload.py", "robot/synth_inputs.py", "syn/gls/compare.py", "pnr/parse_pnr.py",
               "docs/figures/fig_measured.py"]
    for name in readers:
        text = (ROOT / name).read_text()
        assert "variation" in text and ("import variation" in text or "from syn import variation" in text), name
        assert 'float(r["threshold_pct"])' not in text and "float(row.get(\"threshold_pct\"" not in text, name


def test_the_committed_variation_rows_are_identical_rtl():
    rows = committed("variation.csv")
    assert {r["quantity"] for r in rows} == {"area_um2", "period_ns"}
    for r in rows:
        if r["quantity"] == "area_um2":
            assert r["set"].startswith("u_dp at a clock constraint of ") and r["period_constraint_ns"]
    widest = [r for r in rows if r["sets_threshold"] == "yes"]
    assert sorted(r["quantity"] for r in widest) == ["area_um2", "period_ns"]


def test_the_micro_rotation_delay_comes_from_chain_limited_rows_only(monkeypatch):
    def achieved(name, p, ff, stage, cls):
        return {"achieved_period_ns": p, "first_fail_below_ns": ff, "limiting_stage_at_first_fail": stage,
                "limiting_class_at_first_fail": cls, "crit_arrival_at_achieved_ns": "",
                "crit_arrival_at_first_fail_ns": ""}
    ach = {"pipe14": achieved("pipe14", "1.800", "1.750", "mult", "reg2reg"),
           "pipe14u2": achieved("pipe14u2", "2.000", "1.950", "rotation", "reg2reg"),
           "pipe14u4": achieved("pipe14u4", "3.200", "3.100", "rotation", "reg2reg"),
           "pipe14u7": achieved("pipe14u7", "5.000", "4.900", "rotation=mult", "reg2reg")}

    class FakeInputs:
        achieved = ach

        def at_achieved(self, name):
            return {"dw_shifter_parts": 0, "area_rotation_um2": "1"}
    perf = [{"config": c, "latency_cycles": "1", "ii_cycles": "1", "achieved_period_ns": a["achieved_period_ns"],
             "bracket_pct": "1", "area_um2": "10", "ff_count": "1", "time_per_transform_ns": a["achieved_period_ns"],
             "latency_ns": "1", "area_time_um2_ns": "10", "limiting_class": ""} for c, a in ach.items()]
    from fractions import Fraction
    import variation as tie_rule
    rows = analyse_synth.unroll_table(perf, FakeInputs(), {
        "period_ns": tie_rule.Threshold("period_ns", Fraction(105, 100)),
        "area_time": tie_rule.Threshold("area_time", Fraction(110, 100))})
    by = {r["unroll"]: r for r in rows}
    assert by[1]["chain_limited"] == "no" and by[2]["chain_limited"] == "yes"
    assert by[2]["period_per_added_microrotation_ns"] == "" and by[2]["step_note"].startswith("limiting path changes")
    assert by[4]["period_per_added_microrotation_ns"] == "0.600"
    assert by[4]["resolution_per_microrotation_ns"] == "0.075"              # (0.1 + 0.05) / 2
    assert by[7]["period_per_added_microrotation_ns"] == "0.600"            # a tie with the chain counts
    fits = analyse_synth.unroll_fit(rows, FakeInputs())
    full = next(f for f in fits if f["fit"] == "chain-limited rows")
    assert full["unroll_points"] == "2 4 7" and full["slope_ns_per_microrotation"] == "0.600"
    assert full["r2"] == "1.0000"


def test_readme_helpers_name_stages_and_judge_the_shifters():
    assert write_readme.limit_text("mult=lut_rom", "reg2reg=in2reg") == "multiplier stage = LUT ROM read"
    assert write_readme.limit_text("rot_rotation", "in2reg") == "rotator input path"
    assert write_readme.limit_text("rot_rotation", "reg2reg=in2reg") == "rotator input path = rotator chain"
    assert write_readme.stages_list("mult:-0.019 dp_sum:-0.000") == "multiplier stage -0.019, datapath sum stage -0.000"
    assert write_readme.shifter_verdict("0.046", "0.114", "-0.067", "-0.089").startswith("Both differences")
    assert write_readme.shifter_verdict("-0.010", "0.114", "-0.067", "-0.089").startswith("These differences do not")


# ---------------------------------------------------------------------------
# The register inventory of docs/DESIGN.md
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("name, design_md, omitted, unread", [
    ("lut256", 140 + 171, 0, 0),
    ("fold14", 72 + 4 + 2 + 35 + 70 + 171, 0, 0),
    ("fold14u4", 72 + 2 + 2 + 35 + 70 + 171, 0, 0),     # C = 4: a 2-bit counter
    ("fold14u14", 72 + 1 + 2 + 35 + 70 + 171, 0, 0),    # C = 1: CNT_W = 1
    ("pipe14", 15 * 108 + 70 + 171, 72, 23),
    ("pipe14u2", 8 * 108 + 70 + 171, 72, 0),            # last stage chains two: every z bit read
    ("pipe14u4", 5 * 108 + 70 + 171, 72, 0),
    ("rfold14", 74 + 4 + 2 + 33 + 171, 0, 0),
    ("rpipe14", 14 * 75 + 51 + 33 + 171, 0, 23),
    ("rpipe14u14", 1 * 75 + 51 + 33 + 171, 0, 0),
])
def test_design_md_register_inventory(name, design_md, omitted, unread):
    cfg = run_synth.config_row(name, MANIFEST)
    assert check_synth.design_md_count(cfg) == design_md
    assert check_synth.rtl_omitted_bits(cfg) == omitted
    assert check_synth.unread_bits(cfg) == unread


def test_only_predicted_bits_may_vanish_without_a_message():
    pipe8 = run_synth.config_row("pipe8", MANIFEST)
    assert check_synth.predicted_silent(pipe8, "g_pipe_u_trig/rot_z_reg_5__0_")
    assert check_synth.predicted_silent(pipe8, "g_pipe_u_trig/rot_z_reg_6__0_")
    assert not check_synth.predicted_silent(pipe8, "g_pipe_u_trig/rot_z_reg_5__1_")
    assert not check_synth.predicted_silent(pipe8, "g_pipe_u_trig/rot_z_reg_8__0_")   # P(C) has no z
    assert not check_synth.predicted_silent(pipe8, "u_dp/p_xc_reg_3_")
    rfold = run_synth.config_row("rfold14-hold0", MANIFEST)
    assert check_synth.predicted_silent(rfold, "u_dp/p_xc_reg_3_")
    assert not check_synth.predicted_silent(rfold, "g_rfold_u_rot/u_reg_0_")
    assert check_synth.predicted_silent(run_synth.config_row("rpipe14", MANIFEST), "g_rpipe_u_rot/rot_z_reg_13__0_")


def test_reruns_must_agree_apart_from_the_netlist_date():
    def row(campaign, area="100.00", sha="a"):
        return {"config": "fold14", "period_constraint_ns": "1.900", "campaign": campaign,
                "area_total_cell_um2": area, "total_cells": "5", "ff_count": "3", "worst_slack_ns": "0.000",
                "crit_start": "s", "crit_end": "e", "area_seq_um2": "1", "est_power_dynamic_uw": "2",
                "netlist_sha256": sha}
    rows, ok = check_synth.rerun_check({"common": [row("common")], "netlists": [row("netlists")],
                                        "sweep": [row("sweep", sha="")]}, MANIFEST)
    assert ok and {r["netlist_without_date_line"] for r in rows} == {"equal", "not both written"}
    rows, ok = check_synth.rerun_check({"common": [row("common")], "netlists": [row("netlists", "100.01", "b")]},
                                       MANIFEST)
    assert not ok and rows[0]["differing"] == "area_total_cell_um2" and rows[0]["netlist_without_date_line"] == "differ"


def test_netlist_hash_ignores_the_date_line(tmp_path):
    a, b = tmp_path / "a.v", tmp_path / "b.v"
    a.write_text("// Date      : Tue Dec  1 07:00:00 2026\nmodule park_core;\nendmodule\n")
    b.write_text("// Date      : Wed Dec  2 08:00:00 2026\nmodule park_core;\nendmodule\n")
    assert parse_reports.netlist_sha256(a) == parse_reports.netlist_sha256(b)
    b.write_text("// Date      : Wed Dec  2 08:00:00 2026\nmodule park_core ;\nendmodule\n")
    assert parse_reports.netlist_sha256(a) != parse_reports.netlist_sha256(b)


def test_the_counter_width_is_the_rtls_and_the_readme_says_so():
    assert [check_synth.counter_bits(c) for c in (1, 2, 4, 7, 14, 16)] == [1, 1, 2, 3, 4, 4]
    if (ROOT / "results" / "synth" / "README.md").exists():
        assert "max(1, ceil(log2 C))" in (ROOT / "results" / "synth" / "README.md").read_text()


def test_pareto_front_keeps_points_nothing_beats_in_both():
    points = [(1.0, 10.0), (2.0, 5.0), (2.0, 6.0), (3.0, 5.0), (0.5, 20.0)]
    assert analyse_synth.pareto(points) == [True, True, False, False, True]


def test_the_netlist_guard_names_the_make_target():
    text = (ROOT / "tests" / "test_gls.py").read_text()
    guard = text[text.index("def test_the_default_configurations_have_netlists"):]
    assert "make netlists" in guard
    makefile = (ROOT / "Makefile").read_text()
    recipe = re.search(r"^netlists:.*\n((?:\t.*\n)+)", makefile, re.M)
    assert recipe and "syn/run_synth.py xinit netlists" in recipe.group(1)
    assert set(MANIFEST["defaults"]) <= set(run_synth.REGRESSION_NETLISTS)


# ---------------------------------------------------------------------------
# The committed directory is generated, not edited
# ---------------------------------------------------------------------------
import shutil  # noqa: E402

# syn/write_readme.py and pnr/write_readme.py share a module name; each test
# module loads its own by path, so the order the suite imports them in does
# not decide which one a test gets.
write_readme = _load("synth_write_readme", ROOT / "syn" / "write_readme.py")

COMMITTED = ROOT / "results" / "synth"
ANALYSIS_TABLES = ("area_common.csv", "rotator_vs_datapath.csv", "fold_vs_pipe.csv", "performance.csv",
                   "variation.csv", "critical_paths.csv", "inputs_ablation.csv", "unroll.csv", "unroll_fit.csv",
                   "hold.csv", "analysis_sources.csv")


@pytest.mark.skipif(not (COMMITTED / "performance.csv").exists(), reason="no committed analysis tables")
def test_the_analysis_tables_are_regenerated_from_the_committed_csv(tmp_path, monkeypatch):
    work = tmp_path / "synth"
    shutil.copytree(COMMITTED, work)
    for name in ANALYSIS_TABLES:
        (work / name).unlink()
    monkeypatch.setattr(analyse_synth, "RESULTS_DIR", work)
    analyse_synth.main()
    for name in ANALYSIS_TABLES:
        assert (work / name).read_text() == (COMMITTED / name).read_text(), name


@pytest.mark.skipif(not (COMMITTED / "performance.csv").exists(), reason="no committed analysis tables")
def test_the_readme_is_generated_from_the_committed_csv(tmp_path, monkeypatch):
    work = tmp_path / "synth"
    shutil.copytree(COMMITTED, work)
    (work / "README.md").unlink()
    monkeypatch.setattr(write_readme, "RESULTS_DIR", work)
    write_readme.main()
    assert (work / "README.md").read_text() == (COMMITTED / "README.md").read_text()
    # a file the README does not describe is refused
    (work / "stale.csv").write_text("x\n")
    with pytest.raises(SystemExit, match="stale.csv"):
        write_readme.main()


def test_committed_results_name_no_site_path_host_or_user():
    texts = [p for p in COMMITTED.rglob("*") if p.is_file() and p.suffix != ".png"]
    assert texts
    parse_reports.assert_clean(texts)      # exits with the offending text otherwise


# ---------------------------------------------------------------------------
# Statements of the committed README that the verification found wrong once
# ---------------------------------------------------------------------------
def committed(name: str) -> list[dict]:
    import csv
    with open(COMMITTED / name, newline="") as fh:
        return list(csv.DictReader(fh))


@pytest.mark.skipif(not (COMMITTED / "hold.csv").exists(), reason="no committed tables")
def test_the_hold_cost_is_quoted_only_where_both_runs_meet_timing():
    readme = (COMMITTED / "README.md").read_text()
    section = readme[readme.index("## 5."):readme.index("## 6.")]
    for r in committed("hold.csv"):
        if r["hold_coef"] != "1" or not r["area_change_vs_hold0_um2"]:
            continue
        quoted = f"{float(r['area_change_vs_hold0_um2']):+,.2f} um^2" in section
        assert quoted == (r["both_met"] == "yes"), (r["config"], r["period_constraint_ns"])
    assert "within the bracket" not in section


@pytest.mark.skipif(not (COMMITTED / "unroll.csv").exists(), reason="no committed tables")
def test_a_micro_rotation_delay_is_given_only_between_chain_limited_rows():
    rows = committed("unroll.csv")
    for prev, row in zip(rows, rows[1:]):
        if row["kind"] != prev["kind"]:
            continue
        has = bool(row["period_per_added_microrotation_ns"])
        assert has == (row["chain_limited"] == prev["chain_limited"] == "yes"), row["config"]
    assert not any(r["period_per_added_microrotation_ns"] for r in rows if r["unroll"] == "2")


@pytest.mark.skipif(not (COMMITTED / "critical_paths.csv").exists(), reason="no committed tables")
def test_every_clock_limit_is_read_one_ladder_step_below():
    for r in committed("critical_paths.csv"):
        if r["clock"] == "achieved":
            assert r["first_fail_below_ns"] and r["limiting_stage_at_first_fail"], r["config"]
            assert float(r["first_fail_below_ns"]) < float(r["period_constraint_ns"])


@pytest.mark.skipif(not (COMMITTED / "inputs_ablation.csv").exists(), reason="no committed tables")
def test_the_ablation_areas_are_not_compared():
    readme = (COMMITTED / "README.md").read_text()
    for r in committed("inputs_ablation.csv"):
        para = readme[readme.index(f"**{r['config']} without the input paths.**"):]
        para = para[:para.index("\n")]
        assert f"{float(r['area_inputs_false_um2']):,.0f}" not in para and "not compared" in para


@pytest.mark.skipif(not (COMMITTED / "checks.csv").exists(), reason="no committed tables")
def test_every_check_says_what_it_established():
    for r in committed("checks.csv"):
        assert r["pass"] == "yes" and len(r["detail"]) > 40, r["check"]


def test_the_xinit_check_passes_its_starts_through_the_public_harness_arguments(monkeypatch, tmp_path):
    import check_xinit
    import rtlsim
    from parkfx import Config
    monkeypatch.setenv("SAED32_ROOT", str(tmp_path))
    cfg = Config.from_name("fold14u4")
    assert [check_xinit.run_option(s) for s in check_xinit.STARTS] == [
        "", "+vcs+initreg+0", "+vcs+initreg+1", "+vcs+initreg+12345", "+vcs+initreg+777"]
    assert check_xinit.start_args("x") == {}
    args = check_xinit.start_args("seed 777")
    assert args == {"compile_args": ["+vcs+initreg+random"], "run_args": ["+vcs+initreg+777"]}
    plain = rtlsim._compile_command(cfg, "vcs", tmp_path, tmp_path / "n.v")[0]
    argv = rtlsim._compile_command(cfg, "vcs", tmp_path, tmp_path / "n.v",
                                   compile_args=args["compile_args"])[0]
    assert argv == [*plain, "+vcs+initreg+random"]
    run = rtlsim._run_command("vcs", tmp_path / "simv", ["+cmd=c"], tmp_path / "l", args["run_args"])
    assert "+cmd=c" in run and "+vcs+initreg+777" in run
    # A build with compile arguments has a directory of its own.
    assert (rtlsim.build_dir(cfg, "vcs", tmp_path / "n.v", compile_args=args["compile_args"])
            != rtlsim.build_dir(cfg, "vcs", tmp_path / "n.v"))
    # The regression's zero start is check_xinit's start 0.
    assert rtlsim.INITIAL_ZERO["vcs"] == (tuple(check_xinit.start_args("0")["compile_args"]),
                                          tuple(check_xinit.start_args("0")["run_args"]))
    # check_xinit no longer replaces anything inside the harness.
    source = Path(check_xinit.__file__).read_text()
    assert "rtlsim._" not in source and "rtlsim.build_dir =" not in source
    scrub = parse_reports.scrubber()
    text = (f"vcs run of fold14u4 failed; kept {ROOT}/build/run/x\nfirst\n"
            "testbench reported 2 error(s)\n  E unknown value on u at edge 9\n  E other")
    assert check_xinit.first_error(text, scrub) == "2 error(s): E unknown value on u at edge 9"


def test_the_unknown_start_is_counted_output_by_output():
    import check_xinit
    lines = ["Z 0", "A 3 0 0 100 0 0", "A 4 1 0 100 5 6", "O 10 0 0", "O 11 x x", "O 12 -3 x", "E unknown value"]
    assert check_xinit.tally(lines) == {"outputs": 3, "unknown": 2, "zero_outputs": 1, "zero_requests": 1}
    row = {"outputs": "3", "outputs_unknown": "2", "outputs_zero": "1", "requests_zero_vector": "1"}
    text = write_readme.xstart_text(row)
    assert text.startswith("From unknown flip-flops 2 of the 3 outputs") and "all u = v = 0" in text
    assert "harness stops" in write_readme.xstart_text({**row, "outputs_unknown": "3"})


def test_pareto_pairs_say_which_way_each_test_went():
    """mark_ties is one-sided (other <= member x (1 + threshold)); the README
    says per pair whether the other configuration is faster or slower and
    smaller or larger, instead of 'each within' both thresholds."""
    member = {"config": "rfold12", "time_per_transform_ns": "24.050", "area_um2": "8916.64"}
    faster = {"config": "rfold8", "time_per_transform_ns": "17.100", "area_um2": "9203.32"}
    text = write_readme.pareto_pair(member, faster, 5.714, 3.383)
    assert text == ("rfold12 is not separated from rfold8 (rfold8: faster per transform; "
                    "3.2 % larger, within the 3.4 % area variation)")
    lut64 = {"config": "lut64", "time_per_transform_ns": "1.750", "area_um2": "16439.30"}
    lut128 = {"config": "lut128", "time_per_transform_ns": "1.800", "area_um2": "16594.33"}
    assert "2.9 % slower per transform, within the 5.7 % period variation; 0.9 % larger" in \
        write_readme.pareto_pair(lut64, lut128, 5.714, 3.383)
    readme = (ROOT / "results" / "synth" / "README.md").read_text()
    front = next(line for line in readme.splitlines() if line.startswith("- **Pareto front**"))
    assert "each within" not in front


def test_readme_quotes_the_makefile_commands_of_synth_and_netlists():
    """The make targets are quoted from the Makefile's recipes, so they cannot
    drift from it; a campaign run by two command lines lists both pools."""
    synth = write_readme.make_commands("synth")
    netlists = write_readme.make_commands("netlists")
    assert netlists == ["python syn/run_synth.py xinit netlists --jobs $(JOBS)"]
    assert len(synth) == 2 and synth[1] == "python syn/run_synth.py netlists --jobs $(JOBS)"
    assert write_readme.pools("netlists; xinit netlists") == [["netlists"], ["xinit", "netlists"]]
    readme = (ROOT / "results" / "synth" / "README.md").read_text()
    for command in synth + netlists:
        assert f"`{command}`" in readme
    assert "in one pool." not in readme and "(`python syn/run_synth.py netlists`)" not in readme
