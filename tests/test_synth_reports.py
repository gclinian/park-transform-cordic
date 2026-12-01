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


def test_pareto_front_keeps_points_nothing_beats_in_both():
    points = [(1.0, 10.0), (2.0, 5.0), (2.0, 6.0), (3.0, 5.0), (0.5, 20.0)]
    assert analyse_synth.pareto(points) == [True, True, False, False, True]


def test_the_netlist_guard_names_the_make_target():
    text = (ROOT / "tests" / "test_gls.py").read_text()
    guard = text[text.index("def test_the_default_configurations_have_netlists"):]
    assert "make netlists" in guard
    makefile = (ROOT / "Makefile").read_text()
    recipe = re.search(r"^netlists:.*\n((?:\t.*\n)+)", makefile, re.M)
    assert recipe and "syn/run_synth.py netlists" in recipe.group(1)
    assert set(MANIFEST["defaults"]) <= set(run_synth.REGRESSION_NETLISTS)


# ---------------------------------------------------------------------------
# The committed directory is generated, not edited
# ---------------------------------------------------------------------------
import shutil  # noqa: E402

import write_readme  # noqa: E402

COMMITTED = ROOT / "results" / "synth"
ANALYSIS_TABLES = ("area_common.csv", "rotator_vs_datapath.csv", "fold_vs_pipe.csv", "performance.csv",
                   "critical_paths.csv", "inputs_ablation.csv", "unroll.csv", "hold.csv", "analysis_sources.csv")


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
