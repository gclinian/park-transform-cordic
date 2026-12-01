"""Fast tests of the place-and-route parsers, report steps and figure code (pnr/); no tool needed.

    source env.sh && python -m pytest tests/test_pnr_parse.py -q

The report fixtures under tests/fixtures/pnr/ are scrubbed copies of real
PrimeTime and PrimePower reports of this flow (rpipe14 and fold14 at 1.9 ns),
and of the constraint reports of PrimeTime (fold14 routed at 1.7 ns) and of
Design Compiler (lut256 synthesised at 1.7 and 1.9 ns).
"""
from __future__ import annotations

import csv
import getpass
import json
import socket
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "pnr"
sys.path.insert(0, str(ROOT / "pnr"))

import check_pnr  # noqa: E402
import gls_pnr  # noqa: E402
import layout  # noqa: E402
import parse_pnr  # noqa: E402
import render_layout  # noqa: E402
import write_readme  # noqa: E402


# ---------------------------------------------------------------- blocks
def test_block_of_knows_every_block_of_the_five_architectures():
    assert layout.block_of("u_dp/p_xc_reg_3_") == "datapath"
    assert layout.block_of("g_lut_u_trig/u_rom_a/U12") == "rom_a"
    assert layout.block_of("g_lut_u_trig/out_x_reg_1_") == "trig"
    assert layout.block_of("g_fold_u_trig/rot_reg_x__3_") == "trig"
    assert layout.block_of("g_rfold_u_rot/rot_reg_y__18_") == "rotator"
    assert layout.block_of("g_rpipe_u_rot/rot_y_reg_2__24_") == "rotator"
    assert layout.block_of("TIEH_RVT!U1") == "top"
    assert "rotator" in layout.CATEGORIES
    assert parse_pnr.SYN_BLOCK_NAMES["u_rot"] == "rotator"


def test_display_classes_follow_the_architecture():
    cls = render_layout.display_class
    assert cls("trig", "lut256") == cls("rom_a", "lut256") == cls("rom_b", "lut256") == "table"
    assert cls("trig", "fold14") == cls("trig", "pipe14") == "cordic"
    assert cls("rotator", "rfold14") == "rotator"
    assert cls("datapath", "pipe14") == "datapath"
    assert cls("clock", "rpipe14") == "clock"
    assert cls("top", "lut256") == "remainder"
    assert set(render_layout.DISPLAY_ORDER) == set(render_layout.COLOURS) == set(render_layout.LABELS)


def test_the_combined_figure_fits_its_width_at_one_scale():
    dies = [[0, 0, 183, 183], [0, 0, 189, 189], [0, 0, 271, 271], [0, 0, 134, 134], [0, 0, 226, 226]]
    scale = render_layout.combined_scale(dies)
    width, _, boxes = render_layout.combined_layout(dies, scale)
    assert width <= render_layout.COMBINED_WIDTH_PX
    assert render_layout.combined_layout(dies, scale + 0.01)[0] > render_layout.COMBINED_WIDTH_PX
    # one scale: every box is its die times the same factor
    assert {round(w / (d[2] - d[0]), 6) for (_, _, w, _), d in zip(boxes, dies)} == {round(scale, 6)}
    assert 50 <= render_layout.scale_bar_um(scale) * scale <= 120


# ---------------------------------------------------------------- PrimeTime path groups
def test_timing_groups_give_the_worst_path_of_each_group():
    groups = parse_pnr.parse_pt_groups(FIX / "timing_groups_rpipe14.rpt")
    assert set(groups) == {"reg2reg", "in2reg", "reg2out"}
    assert groups["in2reg"]["start"] == "x[7]"
    assert groups["in2reg"]["end"] == "g_rpipe_u_rot/rot_y_reg_0__20_"
    assert groups["in2reg"]["slack"] == pytest.approx(0.011)
    assert groups["reg2reg"]["slack"] == pytest.approx(0.033)
    assert groups["reg2reg"]["crit_block"] == "rotator"
    assert groups["reg2out"]["end"] == "v[14]"


def test_a_group_without_a_path_is_none(tmp_path):
    rpt = tmp_path / "timing_groups.rpt"
    rpt.write_text("GROUP reg2reg: worst setup path\nNo constrained paths.\n")
    assert parse_pnr.parse_pt_groups(rpt) == {"reg2reg": None}


# ---------------------------------------------------------------- PrimePower
def test_power_report_totals_and_groups_in_microwatts():
    p = parse_pnr.parse_pt_power(FIX / "power_fold14.rpt")
    assert p["total_uw"] == pytest.approx(4922.0)
    assert p["leakage_uw"] == pytest.approx(1193.0)
    assert p["groups"]["clock_network"]["total_uw"] == pytest.approx(1616.0)
    assert p["internal_uw"] + p["switching_uw"] + p["leakage_uw"] == pytest.approx(p["total_uw"], rel=1e-3)


def test_power_report_whose_parts_do_not_add_up_is_refused(tmp_path):
    text = (FIX / "power_fold14.rpt").read_text().replace("Cell Leakage Power   = 1.193e-03",
                                                           "Cell Leakage Power   = 2.193e-03")
    bad = tmp_path / "power.rpt"
    bad.write_text(text)
    with pytest.raises(ValueError, match="!= total"):
        parse_pnr.parse_pt_power(bad)


def test_power_hierarchy_and_activity():
    hier = parse_pnr.parse_pt_power_hier(FIX / "power_hier_fold14.rpt")
    assert hier == {"park_core": pytest.approx(4920.0), "g_fold_u_trig": pytest.approx(2830.0),
                    "u_dp": pytest.approx(1930.0)}
    act = parse_pnr.parse_pt_activity(FIX / "activity_fold14.rpt")
    assert act == {"from_file": 7266, "not_annotated": 0, "total": 7266}


def _power_run(tmp_path: Path, period: str = "1.900", ii: int = 15) -> Path:
    run = tmp_path / "fold14_1900ps"
    rpt = run / "power" / "reports"
    rpt.mkdir(parents=True)
    for src, dst in (("power_fold14.rpt", "power.rpt"), ("power_hier_fold14.rpt", "power_hier.rpt"),
                     ("activity_fold14.rpt", "activity.rpt")):
        (rpt / dst).write_text((FIX / src).read_text())
    (run / "power" / "run_info.txt").write_text(
        f"pt_version=T-2022.03\nlibrary=saed32rvt_ss0p95v125c\nclock_period_ns={period}\nstatus=done\n")
    window = {"first_edge": 32, "stop_edge": 7487, "cycles": 7455, "transforms": 497, "first_request": 2,
              "ii": ii, "latency": 18}
    (run / "power" / "window.json").write_text(json.dumps({
        "config": "fold14", "period_ns": "1.900", "stimulus": "s", "sdf_corner": "max", "window": window,
        "accepted": 500, "delivered": 500, "mismatches": 0, "lost": 0, "stale": 0, "stream_ok": True,
        "saif_run_events_equal": True, "sdf_annotated": "yes", "licenses_checked_out": ["PrimePower"],
        "simulation_wall_s": 1.0, "pt_wall_s": 2.0}))
    return run


def test_energy_per_transform_is_power_times_period_times_ii(tmp_path):
    row = parse_pnr.power_row(_power_run(tmp_path), "ladder", {"est_power_total_uw": "4600.0"})
    assert row["power_total_uw"] == "4922.0"
    assert float(row["energy_per_transform_pj"]) == pytest.approx(4922.0 * 1.9 * 15 / 1000, abs=0.006)
    assert float(row["leakage_energy_per_transform_pj"]) == pytest.approx(1193.0 * 1.9 * 15 / 1000, abs=0.006)
    assert row["power_datapath_uw"] == "1930" and row["power_trig_engine_uw"] == "2830"
    assert row["power_top_level_uw"] == "160" and row["power_rotator_uw"] == ""
    assert row["saif_nets_not_annotated"] == 0 and row["license"] == "PrimePower"
    assert row["est_vectorless_total_uw"] == "4600.0"


def test_a_power_run_at_another_clock_than_its_record_is_refused(tmp_path):
    with pytest.raises(ValueError, match="PrimePower clock"):
        parse_pnr.power_row(_power_run(tmp_path, period="2.000"), "ladder")


def test_no_power_stage_gives_no_row(tmp_path):
    assert parse_pnr.power_row(tmp_path / "nothing", "ladder") is None


# ---------------------------------------------------------------- results/synth provenance
RTL = {"rtl/files.f": "a" * 64, "rtl/park_core.sv": "b" * 64}


def _synth_dir(tmp_path: Path, rtl: dict) -> Path:
    d = tmp_path / "synth"
    d.mkdir()
    with open(d / "rtl_sources.csv", "w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["campaign", "file", "sha256"])
        for f, h in rtl.items():
            w.writerow(["common", f, h])
    (d / "achieved_clock.csv").write_text("config,achieved_period_ns,first_fail_below_ns,crit_end\n"
                                          "lut256,1.800,1.750,u_dp/p_xc_reg_1_\n")
    return d


def test_results_of_the_same_rtl_are_used_with_their_hashes(tmp_path, monkeypatch):
    monkeypatch.setattr(parse_pnr, "SYNTH_RESULTS", _synth_dir(tmp_path, RTL))
    ref = parse_pnr.synth_reference(RTL)
    assert ref["same_rtl"] is True
    assert set(ref["files"]) == {"results/synth/rtl_sources.csv", "results/synth/achieved_clock.csv"}
    assert all(len(h) == 64 for h in ref["files"].values())
    assert parse_pnr.synth_achieved(ref)["lut256"]["achieved_period_ns"] == "1.800"


def test_results_of_other_rtl_are_named_and_not_used(tmp_path, monkeypatch):
    monkeypatch.setattr(parse_pnr, "SYNTH_RESULTS", _synth_dir(tmp_path, {**RTL, "rtl/park_core.sv": "c" * 64}))
    ref = parse_pnr.synth_reference(RTL)
    assert ref["same_rtl"] is False
    assert "other RTL" in ref["note"] and "rtl/park_core.sv" in ref["note"]
    assert parse_pnr.synth_achieved(ref) == {}


def test_achieved_rows_leave_out_post_synthesis_numbers_of_other_rtl(tmp_path, monkeypatch):
    record = {"configs": ["lut256"], "common_ps": 1900}
    monkeypatch.setattr(parse_pnr, "ladder_record", lambda campaign="ladder": record)
    rows = [{"campaign": "ladder", "config": "lut256", "period_constraint_ns": p, "met": m,
             "setup_wns_ns": "0.010", "hold_wns_ns": "0.1", "hold_fast_wns_ns": "0.02",
             "setup_wns_exact_ns": "-0.01", "outcome_reason": "setup", "impl_margin_ns": "0.050",
             "syn_period_ns": p} for p, m in (("1.800", "no"), ("1.900", "yes"))]
    monkeypatch.setattr(parse_pnr, "SYNTH_RESULTS", _synth_dir(tmp_path, {**RTL, "rtl/files.f": "d" * 64}))
    (row,) = parse_pnr.achieved_rows(rows, {}, "ladder", rtl=RTL)
    assert row["achieved_period_ns"] == "1.900" and row["first_failing_below_ns"] == "1.800"
    assert row["post_synth_achieved_period_ns"] == "" and row["clock_degradation_max_pct"] == ""
    assert "other RTL" in row["post_synth_source"]
    other = tmp_path / "same"
    other.mkdir()
    monkeypatch.setattr(parse_pnr, "SYNTH_RESULTS", _synth_dir(other, RTL))
    (row,) = parse_pnr.achieved_rows(rows, {}, "ladder", rtl=RTL)
    assert row["post_synth_achieved_period_ns"] == "1.800"
    assert row["post_synth_source"].startswith("results/synth/achieved_clock.csv (sha256 ")


# ---------------------------------------------------------------- what fails first, netlist identity
def test_failing_stages_of_a_primetime_and_a_design_compiler_report(tmp_path):
    """Both tools' report_constraint -all_violators, grouped by the synthesis
    track's stages; stages within 5 ps of the worst are named together."""
    assert parse_pnr.failing_stage_columns(FIX / "constraints_pt_fold14_1700.rpt") == (
        "mult:-0.143 rotation:-0.058 dp_sum:-0.015", "mult")
    assert parse_pnr.failing_stage_columns(FIX / "constraints_dc_lut256_1700.rpt") == (
        "mult:-0.019 lut_rom:-0.015 dp_sum:-0.008", "mult=lut_rom")
    # met: only the leakage-power section, which is not a setup violation
    assert parse_pnr.failing_stage_columns(FIX / "constraints_dc_lut256_1900_met.rpt") == ("", "")
    assert parse_pnr.failing_stage_columns(tmp_path / "missing.rpt") == ("", "")


def test_the_limiting_path_class_uses_the_five_ps_tie_rule():
    row = {"reg2reg_wns_ns": "-0.019", "in2reg_wns_ns": "-0.014", "reg2out_wns_ns": "1.000"}
    assert parse_pnr.limiting_class(row) == "reg2reg"          # 5 ps apart: not a tie
    assert parse_pnr.limiting_class({**row, "in2reg_wns_ns": "-0.015"}) == "reg2reg=in2reg"
    # a violation below the print resolution still fails, and ties with a 4 ps one
    assert parse_pnr.limiting_class({"reg2reg_wns_ns": "-0.000", "in2reg_wns_ns": "-0.004"}) == "reg2reg=in2reg"
    assert parse_pnr.limiting_class({"reg2reg_wns_ns": "0.033", "in2reg_wns_ns": "-0.039"}) == "in2reg"
    assert parse_pnr.limiting_class({"reg2reg_wns_ns": "0.010"}) == ""


def test_the_netlist_hash_leaves_out_the_date_and_survives_without_the_netlist(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    for d, date in ((a, "Tue Dec  1 06:56:03 2026"), (b, "Wed Dec  2 01:00:00 2026")):
        d.mkdir()
        (d / "park_core.v").write_text(f"// Created by: dc\n// Date      : {date}\nmodule park_core ();\nendmodule\n")
    assert parse_pnr.syn_netlist_sha256(a) == parse_pnr.syn_netlist_sha256(b) \
        == parse_pnr.synparse.netlist_sha256(a / "park_core.v")
    recorded = tmp_path / "raw"
    recorded.mkdir()
    (recorded / parse_pnr.NETLIST_HASH_FILE).write_text(parse_pnr.syn_netlist_sha256(a) + "\n")
    assert parse_pnr.syn_netlist_sha256(recorded) == parse_pnr.syn_netlist_sha256(a)
    assert parse_pnr.syn_netlist_sha256(tmp_path) == ""


def test_check_3c_compares_netlist_hashes_only_where_results_synth_has_one():
    mine = {"syn_netlist_sha256": "a" * 64}
    assert check_pnr.netlist_hash_problem(mine, [{"netlist_sha256": ""}]) == ""
    assert check_pnr.netlist_hash_problem(mine, [{"netlist_sha256": ""}, {"netlist_sha256": "a" * 64}]) == ""
    assert "differs" in check_pnr.netlist_hash_problem(mine, [{"netlist_sha256": "b" * 64}])
    assert "this run none" in check_pnr.netlist_hash_problem({"syn_netlist_sha256": ""},
                                                             [{"netlist_sha256": "b" * 64}])


def _clock_rows(post: dict, syn: dict) -> list[dict]:
    return [{"config": c, "achieved_period_ns": post[c], "first_failing_below_ns": f"{float(post[c]) - 0.1:.3f}",
             "post_synth_achieved_period_ns": syn[c],
             "post_synth_first_fail_below_ns": f"{float(syn[c]) - 0.05:.3f}"} for c in post]


def test_the_clock_order_is_compared_pair_by_pair():
    post = {"lut256": "1.800", "fold14": "1.800", "pipe14": "1.900", "rfold14": "2.000", "rpipe14": "1.900"}
    syn = {"lut256": "1.750", "fold14": "1.800", "pipe14": "1.800", "rfold14": "1.850", "rpipe14": "1.850"}
    swapped, split, tied = write_readme.order_changes(_clock_rows(post, syn), "post_synth_achieved_period_ns",
                                                      "achieved_period_ns")
    name = lambda pairs: {(a["config"], b["config"]) for a, b in pairs}  # noqa: E731
    assert swapped == []
    assert name(split) == {("fold14", "pipe14"), ("rfold14", "rpipe14")}
    assert name(tied) == {("lut256", "fold14"), ("pipe14", "rpipe14")}
    text = write_readme.clock_order_text(_clock_rows(post, syn), None)
    assert text.startswith("No pair of designs swaps places") and "within 50 ps" in text and "within 100 ps" in text
    variation = {"threshold_pct": "5.7", "spread_pct": "5.7", "set": "a set", "_file": "results/synth/variation.csv"}
    assert "not resolved beyond that variation" in write_readme.clock_order_text(_clock_rows(post, syn), variation)
    reversed_ = write_readme.clock_order_text(_clock_rows({"lut256": "1.900", "fold14": "1.800"},
                                                          {"lut256": "1.750", "fold14": "1.800"}), None)
    assert reversed_.startswith("Layout changes the order: layout reverses lut256 and fold14")


def test_a_class_change_at_the_tie_threshold_is_flagged_as_not_firm():
    assert "not a firm change" in write_readme.class_gap_note(
        {"reg2reg_wns_failing_below_ns": "-0.019", "in2reg_wns_failing_below_ns": "-0.014"})
    assert write_readme.class_gap_note(
        {"reg2reg_wns_failing_below_ns": "-0.030", "in2reg_wns_failing_below_ns": "-0.010"}) == ""


def test_layout_stage_shift_names_the_stage_that_loses_most():
    rows = [{"config": "lut256", "first_failing_below_ns": "1.700", "syn_met_failing_below": "no",
             "syn_failing_stages_failing_below": "mult:-0.019 lut_rom:-0.015 dp_sum:-0.008",
             "failing_stages_failing_below": "mult:-0.064 dp_sum:-0.006"},
            {"config": "pipe14", "first_failing_below_ns": "1.800", "syn_met_failing_below": "yes",
             "syn_failing_stages_failing_below": "", "failing_stages_failing_below": "mult:-0.024"}]
    text, mult_worst = write_readme.layout_stage_shift(rows)
    assert text == "lut256 at 1.700 ns mult -0.019 -> -0.064, lut_rom -0.015 -> met, dp_sum -0.008 -> -0.006"
    assert mult_worst == ["lut256"]


# ---------------------------------------------------------------- post-route simulation harness
def test_the_testbench_copy_runs_at_the_period_with_the_probe_off(tmp_path):
    out = gls_pnr.write_testbench(ROOT / "tb" / "tb_park_core.sv", tmp_path, 1.9)
    text = out.read_text()
    assert "localparam realtime CLK_HALF_PERIOD = 0.9500;" in text
    assert "logic               clk      = 1'b1;" in text
    assert "bit probe_ready = 1'b0;" in text and "bit probe_ready = 1'b1;" not in text


NETLIST = """
module park_core (clk , rst , in_valid , in_ready , mode , theta , x , y , out_valid , u , v );
input clk;
input rst;
input in_valid;
output in_ready;
input mode;
input [15:0] theta;
input [15:0] x;
input [15:0] y;
output out_valid;
output [15:0] u;
output [15:0] v;
wire n1;
endmodule
"""


def test_the_wrapper_records_activity_over_whole_cycles(tmp_path):
    (tmp_path / "n.v").write_text(NETLIST)
    (tmp_path / "n.sdf").write_text('(DELAYFILE (CELL (CELLTYPE "park_core") (INSTANCE )))')
    plain = gls_pnr.write_wrapper(tmp_path / "n.v", tmp_path / "n.sdf", tmp_path, 2.0, "max").read_text()
    assert "$toggle_start" not in plain
    saif = tmp_path / "s.saif"
    text = gls_pnr.write_wrapper(tmp_path / "n.v", tmp_path / "n.sdf", tmp_path, 2.0, "max",
                                 saif=(saif, 10, 25)).read_text()
    # rising edge k at (k + 1) x period: start 1 ps before edge 10, stop 1 ps before edge 25
    assert "#(21.9990);" in text and "#(30.0000);" in text
    assert f'$toggle_report("{saif}", 1.0e-12, "tb_park_core.dut.u_pnr");' in text
    assert "assign #(0.4000) in_valid_d = in_valid;" in text
    with pytest.raises(ValueError, match="empty"):
        gls_pnr.write_wrapper(tmp_path / "n.v", tmp_path / "n.sdf", tmp_path, 2.0, "max", saif=(saif, 5, 5))


# ---------------------------------------------------------------- scrubbing
def test_the_scrubber_removes_site_paths_hosts_users_and_license_servers(tmp_path):
    scrub = parse_pnr.make_scrubber()
    host = socket.gethostname().split(".")[0]
    user = getpass.getuser()
    run_dir = parse_pnr.BUILD_DIR / "ladder" / "rfold14_1900ps"
    text = (f"Information: Checked out license 'PrimePower' (PT-019)\nLicense path:  26585@{host}-lic:27000@srv2\n"
            f"Reading {run_dir}/icc/park_core_pnr.v\nlibrary /usr/cad/synopsys/SAED32_EDK/lib/x.db\n"
            f"user {user} on {host}\nhome {Path.home()}/x\nrepo {ROOT}/pnr/pt_power.tcl\n")
    out = tmp_path / "report.rpt"
    out.write_text(scrub(text, run_dir))
    parse_pnr.assert_clean([out])
    cleaned = out.read_text()
    assert "PrimePower" in cleaned and "Reading park_core_pnr.v" in cleaned
    for leaked in (host, user, "/usr/cad", str(ROOT)):
        assert leaked not in cleaned
