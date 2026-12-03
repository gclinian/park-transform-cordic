"""Tests of the gate-level track's scripts (syn/gls/).

    source env.sh && python -m pytest tests/test_gls_flow.py -q

The parsers, window and period logic need no tool and run on small texts in
the formats VCS and Design Compiler write.  The test marked ``rtl`` simulates
the lut256 netlist with the harness; it is skipped when VCS is not on PATH or
the netlist has not been built (python syn/gls/netlists.py lut256).
"""
from __future__ import annotations

import json
import sys
import importlib.util
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "syn" / "gls"))

import functional  # noqa: E402
import glsim  # noqa: E402
import plot  # noqa: E402
import power  # noqa: E402
import rtlsim  # noqa: E402
import sdf_check  # noqa: E402
import timing  # noqa: E402
import xcensus  # noqa: E402
from parkfx import Config  # noqa: E402
from rtlsim import Accept, Drained, Output, Reset, TbError  # noqa: E402


def _load_gls_report():
    """syn/gls/report.py under its own module name: imported as ``report`` it
    would take the name of the repository's report package for every test
    module collected after this one."""
    spec = importlib.util.spec_from_file_location("gls_report", ROOT / "syn" / "gls" / "report.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


report = _load_gls_report()

LUT256, FOLD14 = Config.from_name("lut256"), Config.from_name("fold14")


# --------------------------------------------------------------------------
# glsim: events, commands, violations, logs
# --------------------------------------------------------------------------

def test_events_with_unknown_outputs_parse_as_none():
    text = "Z 0\nA 2 0 0 16384 100 -5\nO 6 x x\nE unknown value on u or v at edge 6\nD 6\n"
    events = glsim.parse_events(text)
    assert events == [Reset(0), Accept(2, 0, 0, 16384, 100, -5), Output(6, None, None),
                      TbError("unknown value on u or v at edge 6"), Drained(6)]
    with pytest.raises(rtlsim.RtlSimError):
        glsim.parse_events("A 1 x\n")


def test_unknown_output_counts_as_mismatch_and_difference():
    rtl = [Reset(0), Reset(1), Accept(2, 0, 0, 16384, 16384, 0), Output(6, 0, -16384), Drained(6)]
    gls = rtl[:3] + [Output(6, None, None), Drained(6)]
    commands = [("R", 2), ("T", 0, 16384, 16384, 0, 0), ("D",)]
    check = glsim.check_run(LUT256, commands, gls, rtl)
    assert check.x_outputs == 1 and len(check.report.mismatches) == 1
    assert not check.ok and "event 3" in check.difference
    assert glsim.check_run(LUT256, commands, rtl, rtl).ok


def test_a_run_stuck_at_x_fails_with_a_bounded_event_log():
    """The testbench reports unknown values 8 times and then once more that
    it stops (docs/DESIGN.md 5); such a run still fails the gate-level check."""
    rtl = [Reset(0), Reset(1), Accept(2, 0, 0, 16384, 16384, 0), Output(6, 0, -16384), Drained(6)]
    stuck = [Reset(0), Reset(1),
             *(TbError(f"unknown value on in_ready or out_valid at edge {k}") for k in range(2, 10)),
             TbError("unknown values reported 8 times; those from edge 10 on are not reported"),
             TbError("request not accepted within 5 edges, abandoned at edge 6"), Drained(46)]
    commands = [("R", 2), ("T", 0, 16384, 16384, 0, 0), ("D",)]
    check = glsim.check_run(LUT256, commands, stuck, rtl)
    assert not check.ok and len(check.report.tb_errors) == 10 and check.report.accepted == 0


def test_full_rate_mask_marks_back_to_back_requests_only():
    commands = [("R", 2), ("T", 0, 0, 0, 0, 0), ("T", 0, 0, 0, 0, 0), ("T", 0, 0, 0, 0, 2),
                ("D",), ("T", 0, 0, 0, 0, 0), ("T", 1, 0, 0, 0, 0)]
    assert glsim.full_rate_mask(commands).tolist() == [True, False, False, True]
    events = [Accept(c, i, 0, 0, 0, 0) for i, c in enumerate([2, 3, 6, 20, 21])]
    assert glsim.full_rate_intervals(commands, events).tolist() == [1, 1]
    assert glsim.full_rate_intervals(commands, events[:-1]).size == 0


VCS_LOG = '''Doing SDF annotation ...... Done

"$SAED32_ROOT/lib/stdcell_rvt/verilog/saed32nm.v", 6433: Timing violation in tb_park_core.dut.u_dp.p_xc_reg_30_
    $setuphold( posedge CLK &&& D_DEFCHK:23750, negedge D:23740, limits: (32,-5) );

"$SAED32_ROOT/lib/stdcell_rvt/verilog/saed32nm.v", 6423: Timing violation in tb_park_core.dut.u_dp.p_xc_reg_30_
    $setuphold( posedge CLK:23750, negedge D:23740, limits: (32,-5) );

"$SAED32_ROOT/lib/stdcell_rvt/verilog/saed32nm.v", 6423: Timing violation in tb_park_core.dut.g_fold_u_trig.cnt_reg_0_
    $setuphold( posedge CLK:25650, posedge D:25652, limits: (44,12) );

"$SAED32_ROOT/lib/stdcell_rvt/verilog/saed32nm.v", 6429: Timing violation in tb_park_core.dut.u_dp.v_reg_3_
    $width( negedge CLK:27000, : 27050, limits: (66,0) );
'''


def test_violations_are_deduplicated_and_classified():
    found = glsim.parse_violations(VCS_LOG)
    assert [(v.instance.rsplit(".", 1)[1], v.kind, v.clock_time_ps, v.data_time_ps) for v in found] == [
        ("p_xc_reg_30_", "setup", 23750, 23740),
        ("cnt_reg_0_", "hold", 25650, 25652),
        ("v_reg_3_", "width", 27000, 27050),
    ]
    assert glsim.register_of(found[0].instance) == "u_dp/p_xc_reg_30_"


def test_violations_split_at_reset_edges_and_count_by_kind():
    found = glsim.parse_violations(VCS_LOG)            # edges 12, 13 and 14 of a 1900 ps clock
    operational, at_reset = glsim.split_violations(found, [Reset(11), Reset(12)], 1900)
    assert at_reset == found[:1] and operational == found[1:]
    assert glsim.violation_columns(operational, at_reset) == {
        "setup_violations": 0, "hold_violations": 1, "other_violations": 1, "violations_at_reset_edges": 1}
    assert glsim.violation_columns([], []) == dict.fromkeys(
        ("setup_violations", "hold_violations", "other_violations", "violations_at_reset_edges"), 0)


def test_testbench_period_is_read_from_the_testbench():
    assert glsim.testbench_period_ps("`timescale 1ns/1ps\n    localparam int CLK_HALF_PERIOD = 5;   // ns") == 10_000
    assert glsim.testbench_period_ps("`timescale 1ps/1ps\nlocalparam int CLK_HALF_PERIOD = 950;") == 1900
    with pytest.raises(SystemExit):
        glsim.testbench_period_ps("`timescale 1ns/1ps\nlocalparam int HALF = 5;")
    assert glsim.edge_of(5_000, glsim.testbench_period_ps()) == 0


def test_register_groups_follow_dc_flop_names():
    assert glsim.register_group("u_dp/p_xc_reg_30_") == "u_dp/p_xc"
    assert glsim.register_group("u_dp/valid_d1_reg") == "u_dp/valid_d1"
    assert glsim.register_group("g_fold_u_trig/rot_reg_x__0_") == "g_fold_u_trig/rot.x"
    assert glsim.register_group("g_pipe_u_trig/tag_reg_14__mode_") == "g_pipe_u_trig/tag.mode"
    assert glsim.register_group("g_pipe_u_trig/rot_x_reg_4__17_") == "g_pipe_u_trig/rot_x"
    assert glsim.register_group("busy_reg") == "busy"


def test_edge_index_follows_gls_clock_waveform():
    # gls_clock: first rising edge at period - period // 2, then every period.
    assert glsim.edge_of(950, 1900) == 0
    assert glsim.edge_of(950 + 12 * 1900, 1900) == 12
    assert glsim.edge_of(926 + 5 * 1851, 1851) == 5


def test_scrub_log_removes_dates_cpu_times_and_cuts_long_logs():
    text = ("Compiler version Q-2020.03_Full64; Runtime version Q-2020.03_Full64;  Nov 30 23:40 2026\n"
            "CPU Time:     48.640 seconds;       Data structure size:   1.6Mb\n"
            "Mon Nov 30 23:41:42 2026\n")
    scrubbed = glsim.scrub_log(text)
    assert "2026" not in scrubbed and "48.640" not in scrubbed
    assert scrubbed.count("<date>") == 2 and "CPU Time: <cpu> seconds;" in scrubbed
    long = "\n".join(f"line {i}" for i in range(1000))
    cut = glsim.scrub_log(long).splitlines()
    assert len(cut) == glsim.LOG_HEAD_LINES + 1 + glsim.LOG_TAIL_LINES
    assert cut[glsim.LOG_HEAD_LINES].startswith("[... 680 lines omitted")
    assert cut[-1] == "line 999"


def test_license_failures_are_recognised():
    assert glsim.is_license_failure(rtlsim.RtlSimError("compile failed\n Failed to obtain license..."))
    assert glsim.is_license_failure(rtlsim.RtlSimError(
        "vcs run of lut256 failed (exit 255); kept build/run/x\n(build/run/x/sim.log is missing)"))
    assert not glsim.is_license_failure(rtlsim.RtlSimError("vcs run of lut256 failed (exit 1)\nError-[X]"))


def test_random_stimulus_holds_the_requested_count_per_mode():
    commands = glsim.random_commands(LUT256, per_mode=50)
    requests = [c for c in commands if c[0] == "T"]
    assert commands[0] == ("R", rtlsim.STREAM_RESET_EDGES) and commands[-1] == ("D",)
    assert len(requests) == 200 and sum(c[1] for c in requests) == 100
    assert commands == glsim.random_commands(LUT256, per_mode=50)      # seeded


# --------------------------------------------------------------------------
# xcensus: netlist flip-flops and VCD values
# --------------------------------------------------------------------------

NETLIST = """module sub ( clk, d, q );
  input clk, d;
  output q;
  DFFX1_RVT q_reg ( .D(d), .CLK(clk), .Q(q), .QN() );
endmodule
module park_core ( clk, a, b );
  input clk, a;
  output [1:0] b;
  wire n1;
  DFFX1_RVT b_reg_1_ ( .D(a), .CLK(clk), .Q(b[1]), .QN(n1)
         );
  DFFX1_RVT b_reg_0_ ( .D(a), .CLK(clk), .Q(), .QN(b[0]) );
  INVX0_RVT U1 ( .A(a), .Y(n1) );
  sub u_sub ( .clk(clk), .d(a), .q() );
endmodule
"""

VCD = """$timescale
	1ps
$end
$scope module tb $end
$var reg 1 ! clk $end
$scope module dut $end
$var wire 2 " b [1:0] $end
$scope module u_sub $end
$var wire 1 # q $end
$upscope $end
$upscope $end
$upscope $end
$enddefinitions $end
#0
$dumpvars
0!
bx "
x#
$end
#5
1!
#10
0!
#12
b1 "
#15
1!
#18
1#
#20
0!
#25
1!
"""


def test_netlist_flops_walk_the_hierarchy():
    flops = xcensus.netlist_flops(NETLIST, {"DFFX1_RVT"})
    assert flops == [xcensus.Flop("", "b_reg_1_", "b[1]"), xcensus.Flop("", "b_reg_0_", "b[0]"),
                     xcensus.Flop("u_sub", "q_reg", "q")]
    assert flops[0].path == "b_reg_1_" and flops[2].path == "u_sub/q_reg"
    assert flops[2].vcd_key("tb.dut") == ("tb.dut.u_sub", "q")


def test_census_of_a_run_without_outputs_is_written_not_raised():
    """A netlist stuck at X delivers no output; its census row must still be
    written, so that the failure reaches functional.csv."""
    unknown = np.array([[True, True, True, True], [True, False, False, False]])
    events = [Reset(0), Reset(1), Accept(2, 0, 0, 0, 0, 0)]
    row = functional.census_columns(unknown, ["u/a_reg_0_", "u/b_reg_1_"], events)
    assert row["first_output_edge"] == "none" and row["x_flops_at_first_output"] == "none"
    assert (row["first_edge_after_reset"], row["x_flops_after_reset"]) == (2, 1)
    assert row["all_known_from_edge"] == "never" and row["registers_x_at_last_edge"] == "u/a"
    done = functional.census_columns(unknown[1:], ["u/b_reg_1_"], [*events, Output(3, 1, 2)])
    assert (done["first_output_edge"], done["x_flops_at_first_output"], done["all_known_from_edge"]) == (3, 0, 1)
    assert functional.census_columns(unknown, ["a", "b"], [])["first_edge_after_reset"] == "none"


def test_failing_functional_runs_are_named():
    rows = [{"config": "lut256", "scenario": "protocol", "ok": "yes"},
            {"config": "lut256", "scenario": "random", "ok": "no"}]
    assert functional.failing_runs(rows) == ["lut256 random"]
    assert functional.failing_runs(rows[:1]) == []


def test_vcd_values_at_edges(tmp_path):
    path = tmp_path / "t.vcd"
    path.write_text(VCD)
    flops = xcensus.netlist_flops(NETLIST, {"DFFX1_RVT"})
    wanted = {f.vcd_key("tb.dut") for f in flops} | {("tb", "clk")}
    changes, unit_ps = xcensus.read_vcd(path, wanted)
    assert unit_ps == 1
    edges = xcensus.rising_edges(changes[("tb", "clk")])
    assert edges == [5, 15, 25]
    # b = 2'b01 from t = 12 (vector value "1" extends with 0); q = 1 from t = 18.
    unknown = xcensus.unknown_matrix(changes, "tb.dut", flops, edges)
    assert unknown.tolist() == [[True, False, False], [True, False, False], [True, True, False]]


SDF = """(DELAYFILE
(TIMESCALE 1ns)
(CELL
  (CELLTYPE "park_core")
  (INSTANCE)
  (DELAY (ABSOLUTE (INTERCONNECT a/Q b/A (0.000:0.000:0.000))))
)
(CELL
  (CELLTYPE "XOR2X1_RVT")
  (INSTANCE u_dp/U1)
  (DELAY
    (ABSOLUTE
    (IOPATH (posedge A1) Y (0.068:0.075:0.075) (0.072:0.119:0.119))
    (IOPATH (negedge A1) Y (0.068:0.114:0.114) (0.073:0.080:0.080))
    )
  )
)
(CELL
  (CELLTYPE "DFFX1_RVT")
  (INSTANCE u_dp/r_reg)
  (DELAY
    (ABSOLUTE
    (IOPATH (posedge CLK) Q (0.168:0.172:0.172) (0.174:0.179:0.179))
    )
  )
)
)
"""


def test_sdf_delays_are_compared_per_input_edge():
    paths = sdf_check.sdf_iopaths(SDF)
    assert set(paths) == {"u_dp/U1", "u_dp/r_reg"}
    assert paths["u_dp/U1"][("A1", "Y", "posedge")] == sdf_check.PathDelay(75, 119)
    # A1 rises, Y rises 75 ps later (SDF posedge rise); A1 falls, Y falls 119 ps
    # later, which is the posedge entry's fall value instead of the negedge's 80.
    xor = {"A1": [(0, "0"), (1000, "1"), (3000, "0")], "Y": [(0, "0"), (1075, "1"), (3119, "0")]}
    assert sdf_check.classify(paths["u_dp/U1"], xor) == ["equal", "other_edge"]
    # A flip-flop's Q is timed from the last rising clock edge, never a falling one.
    clock = [(0, "0"), (1000, "1"), (1950, "0"), (2900, "1")]
    assert sdf_check.classify(paths["u_dp/r_reg"], {"CLK": clock, "Q": [(0, "0"), (2900 + 172, "1")]}) == ["equal"]
    assert sdf_check.classify(paths["u_dp/r_reg"], {"CLK": clock, "Q": [(0, "0"), (1950 + 172, "1")]}) == ["other"]


SINGLE_TRIPLE_SDF = """(CELL
  (CELLTYPE "INVX16_RVT")
  (INSTANCE u/U809)
  (DELAY
    (ABSOLUTE
    (IOPATH A Y (0.027:0.030:0.030))
    )
  )
)
"""


def test_a_single_sdf_triple_serves_rise_and_fall():
    assert sdf_check.sdf_iopaths(SINGLE_TRIPLE_SDF)["u/U809"] == {("A", "Y", None): sdf_check.PathDelay(30, 30)}


PATH_SDF = """(DELAYFILE
(CELL
  (CELLTYPE "park_core")
  (INSTANCE)
  (DELAY
    (ABSOLUTE
    (INTERCONNECT u/r_reg/QN u/U1/A (0.000:0.000:0.000))
    (INTERCONNECT u/U1/Y u/U408/A1 (0.000:0.000:0.000))
    (INTERCONNECT u/U3/Y u/U408/A2 (0.000:0.000:0.000))
    (INTERCONNECT u/U408/Y u/e_reg/D (0.000:0.000:0.000))
    )
  )
)
(CELL
  (CELLTYPE "DFFX1_RVT")
  (INSTANCE u/r_reg)
  (DELAY
    (ABSOLUTE
    (IOPATH (posedge CLK) Q (0.183:0.189:0.189) (0.191:0.198:0.198))
    (IOPATH (posedge CLK) QN (0.151:0.157:0.157) (0.139:0.146:0.146))
    )
  )
)
(CELL
  (CELLTYPE "INVX1_RVT")
  (INSTANCE u/U1)
  (DELAY
    (ABSOLUTE
    (IOPATH A Y (0.040:0.050:0.050) (0.030:0.034:0.034))
    )
  )
)
(CELL
  (CELLTYPE "XOR2X1_RVT")
  (INSTANCE u/U408)
  (DELAY
    (ABSOLUTE
    (IOPATH (posedge A1) Y (0.068:0.071:0.071) (0.073:0.116:0.116))
    (IOPATH (negedge A1) Y (0.066:0.107:0.107) (0.070:0.073:0.073))
    )
  )
)
(CELL
  (CELLTYPE "DFFX1_RVT")
  (INSTANCE u/e_reg)
  (DELAY
    (ABSOLUTE
    (IOPATH (posedge CLK) Q (0.183:0.189:0.189) (0.191:0.198:0.198))
    )
  )
  (TIMINGCHECK
    (SETUP (posedge D) (posedge CLK) (0.044:0.046:0.046))
    (SETUP (negedge D) (posedge CLK) (0.031:0.038:0.038))
  )
)
)
"""

PATH_REPORT = """  Startpoint: u/r_reg
              (rising edge-triggered flip-flop clocked by clk)
  Endpoint: u/e_reg (rising edge-triggered flip-flop clocked by clk)
  Point                                                Incr       Path
  -----------------------------------------------------------------------
  clock clk (rise edge)                               0.000      0.000
  clock network delay (ideal)                         0.000      0.000
  u/r_reg/CLK (DFFX1_RVT)                             0.000 #    0.000 r
  u/r_reg/QN (DFFX1_RVT)                              0.157      0.157 r
  u/U1/Y (INVX1_RVT)                                  0.034      0.191 f
  u (some_module)                                     0.000      0.191 f
  u/U408/Y (XOR2X1_RVT)                               0.116      0.307 f
  u/e_reg/D (DFFX1_RVT)                               0.000      0.307 f
  data arrival time                                              0.307
  clock clk (rise edge)                               1.900      1.900
  u/e_reg/CLK (DFFX1_RVT)                             0.000      1.850 r
  library setup time                                 -0.038      1.812
"""


def test_the_worst_path_is_followed_arc_by_arc_through_the_sdf():
    delays = sdf_check.sdf_iopaths(PATH_SDF)
    points = sdf_check.path_points(PATH_REPORT, set(delays) | {"u/e_reg"})
    assert [p[0] for p in points] == ["u/r_reg/CLK", "u/r_reg/QN", "u/U1/Y", "u/U408/Y", "u/e_reg/D"]
    arcs = sdf_check.path_arcs(points, sdf_check.sdf_loads(PATH_SDF))
    assert [(a.instance, a.pin, a.edge, a.out_pin, a.rise, a.sta_ps) for a in arcs] == [
        ("u/r_reg", "CLK", "posedge", "QN", True, 157), ("u/U1", "A", "posedge", "Y", False, 34),
        ("u/U408", "A1", "negedge", "Y", False, 116)]
    # The XOR's A1 falls (the inverter's output) and Y falls: 73 ps in the SDF for that edge.
    # (The report's 116 ps is the posedge value; the test report is made up.)
    cfg = Config.from_name("rpipe14")
    a1_falls = {"A1": [(0, "1"), (1000, "0")], "A2": [(0, "0")], "Y": [(0, "1"), (1073, "0")]}
    transitions = sdf_check.isolated_transitions(delays["u/U408"], a1_falls)
    row = sdf_check.arc_row(cfg, "reg2reg", 2, arcs[2], delays["u/U408"], transitions)
    assert (row["sdf_ps"], row["sdf_opposite_edge_ps"], row["sim_isolated"], row["sim_equal_sdf"]) == (73, 116, 1, 1)
    assert row["sim_applied"] == "sdf"
    # A1 falls, Y falls 116 ps later: the simulator used the opposite (posedge) entry.
    late = {"A1": [(0, "1"), (1000, "0")], "A2": [(0, "0")], "Y": [(0, "1"), (1116, "0")]}
    row = sdf_check.arc_row(cfg, "reg2reg", 2, arcs[2], delays["u/U408"],
                            sdf_check.isolated_transitions(delays["u/U408"], late))
    assert (row["sim_equal_opposite_edge"], row["sim_applied"]) == (1, "opposite")
    row = sdf_check.arc_row(cfg, "reg2reg", 0, arcs[0], delays["u/r_reg"], [])
    assert (row["sdf_ps"], row["sdf_opposite_edge_ps"], row["sim_applied"]) == (157, "", "not observed")
    with pytest.raises(SystemExit, match="cannot tell which input"):
        sdf_check.path_arcs(points, {})
    # The endpoint's setup check: D falls, the SDF's negedge SETUP against the report's library setup time.
    assert sdf_check.sdf_setups(PATH_SDF)["u/e_reg"] == {("D", "posedge"): 46, ("D", "negedge"): 38}
    setup = sdf_check.setup_row(cfg, "reg2reg", 3, PATH_REPORT, points, sdf_check.sdf_setups(PATH_SDF))
    assert (setup["instance"], setup["from_edge"], setup["sta_incr_ps"], setup["sdf_ps"]) == ("u/e_reg", "negedge", 38, 38)


FUNCTIONAL_ROW = {"config": "lut256", "scenario": "protocol", "ok": "yes", "transactions": "100", "mismatches": "0",
                  "x_outputs": "0", "losses": "0", "latency_errors": "0", "events_equal_rtl": "yes",
                  "setup_violations": "0", "hold_violations": "0", "other_violations": "0"}


def test_the_summary_sentence_on_function_comes_from_the_counts():
    good = report.function_bullet([FUNCTIONAL_ROW, {**FUNCTIONAL_ROW, "scenario": "random"}])
    assert "2 of 2 functional runs" in good and "zero mismatches" in good and "in 2 of 2 runs" in good
    assert "failing" not in good
    bad = report.function_bullet([FUNCTIONAL_ROW, {**FUNCTIONAL_ROW, "scenario": "random", "ok": "no",
                                                   "mismatches": "3", "events_equal_rtl": "no"}])
    assert "1 of 2 functional runs" in bad and "3 mismatches" in bad and "in 1 of 2 runs" in bad
    assert "failing: lut256 random" in bad


def test_a_whole_core_difference_is_read_against_the_rest_of_the_core():
    """rfold14-like numbers: the rest of the core, which the hold does not
    change, differs by about as much as the parts it does."""
    n = {"area": 30.75, "area_hold": 94.29, "area_rest": -63.54, "total": -1.71, "total_hold": -0.74,
         "total_rest": -0.97, "duty": 0.10, "duty_hold": 3.40, "duty_rest": -3.30}
    assert all(report.rest_decides(n, k) for k in ("area", "total", "duty"))
    assert "In all three the rest of the core" in report.whole_core_note(n)
    fold = {**n, "area_rest": 17.8, "area_hold": 439.66, "total_rest": 0.36, "total_hold": -60.16,
            "duty_rest": 13.98, "duty_hold": 21.32}
    assert [k for k in ("area", "total", "duty") if report.rest_decides(fold, k)] == ["duty"]
    assert "In duty power the rest" in report.whole_core_note(fold) and "that whole-core number mixes" in \
        report.whole_core_note(fold)


def test_readme_span_and_toggle_sentences():
    assert report.span_text([1.1441, 1.1439], "{:.3f}") == "1.144"
    assert report.span_text([1.1, 7.0], "{:+.1f}") == "+1.1 to +7.0"
    text = report.toggles_text({"a": 1.1, "b": 7.0}, {"a": (0.17, 0.17), "b": (7.93, 7.82)})
    assert "overstates energy per transform by +1.1 to +7.0 %" in text and "no more than 0.11 pJ" in text
    assert "understates" in report.toggles_text({"a": -1.0}, {"a": (-1.0, -1.0)})


def test_readme_helpers():
    assert report.table(["a", "b"], [[1, 2]]) == "| a | b |\n|---|---|\n| 1 | 2 |"
    assert report.names(["x"]) == "x" and report.names(["x", "y", "z"]) == "x, y and z"
    assert report.names([]) == "none"


# --------------------------------------------------------------------------
# timing: period search and static timing
# --------------------------------------------------------------------------

def test_min_passing_needs_every_longer_period_to_pass():
    assert timing.min_passing({1900: True, 1850: True, 1800: False, 1750: True}) == (1850, 1800)
    assert timing.min_passing({1900: True, 1850: True}) == (1850, None)
    assert timing.min_passing({1900: False, 1850: True}) == (None, 1900)


def test_timing_pass_needs_a_clean_scoreboard_as_well_as_rtl_equality():
    commands = [("R", 2), ("T", 0, 16384, 16384, 0, 0), ("D",)]
    good = [Reset(0), Reset(1), Accept(2, 0, 0, 16384, 16384, 0), Output(6, 0, -16384), Drained(6)]
    wrong = good[:3] + [Output(6, 1, 1), Drained(6)]      # RTL and netlist agree, the oracle does not
    clean = glsim.SimResult(events=good, log="", aborted=False)

    def run(events, sim=clean, operational=()):
        return timing.PeriodRun(1900, "common", glsim.check_run(LUT256, commands, events, events),
                                sim, list(operational), [])

    assert run(good).passed
    assert run(wrong).check.equal_to_rtl and not run(wrong).passed
    assert not run(good, sim=glsim.SimResult(events=good, log="", aborted=True)).passed
    violation = glsim.Violation("tb_park_core.dut.u_dp.p_xc_reg_30_", "setup", 23750, 23740)
    assert not run(good, operational=[violation]).passed


STA = """  Startpoint: x[3] (input port clocked by clk)
  Endpoint: u_dp/p_xc_reg_30_
            (rising edge-triggered flip-flop clocked by clk)
  Path Group: clk
  data arrival time                                                    1.700
  library setup time                                       -0.040      1.810
  slack (MET)                                                          0.000

  Startpoint: g_lut_u_trig/out_x_reg_13_
              (rising edge-triggered flip-flop clocked by clk)
  Endpoint: u_dp/p_xc_reg_30_
            (rising edge-triggered flip-flop clocked by clk)
  Path Group: clk
  data arrival time                                                    1.798
  library setup time                                       -0.051      1.799
  slack (MET)                                                          0.001
"""


def test_worst_register_path_skips_port_paths():
    path = timing.worst_register_path(STA)
    assert (path["start"], path["end"]) == ("g_lut_u_trig/out_x_reg_13_", "u_dp/p_xc_reg_30_")
    assert (path["arrival_ns"], path["setup_ns"], path["slack_ns"]) == (1.798, 0.051, 0.001)


# --------------------------------------------------------------------------
# power: workloads and Design Compiler reports
# --------------------------------------------------------------------------

def test_duty_tick_has_exactly_the_tick_length():
    pairs = [((0, 100, 1, 2), (1, 100, 3, 4))] * 3
    commands = power.duty_commands(FOLD14, pairs, 52632)
    tick = commands[1:6]
    edges = sum(1 + FOLD14.latency for c in tick if c[0] == "T") + sum(c[1] for c in tick if c[0] == "I")
    assert [c[0] for c in tick] == ["T", "D", "T", "D", "I"] and edges == 52632


def test_stream_window_is_a_whole_number_of_intervals():
    n = 40
    events = [Accept(10 + FOLD14.ii * i, i, 0, 0, 0, 0) for i in range(n)]
    window = power.stream_workload(FOLD14, n, events)
    first = -(-FOLD14.latency // FOLD14.ii)
    assert window.first_edge == 10 + FOLD14.ii * first and window.stop_edge == 10 + FOLD14.ii * (n - 1)
    assert window.transforms == n - 1 - first
    assert (window.stop_edge - window.first_edge) == window.transforms * FOLD14.ii
    with pytest.raises(SystemExit):
        power.stream_workload(FOLD14, n, events[:-1])


POWER = """  Cell Internal Power  =   5.2028 mW   (73%)
  Net Switching Power  =   1.9172 mW   (27%)
                         ---------
Total Dynamic Power    =   7.1199 mW  (100%)

Cell Leakage Power     = 915.8940 uW

                 Internal         Switching           Leakage            Total
Power Group      Power            Power               Power              Power   (   %    )  Attrs
--------------------------------------------------------------------------------------------------
io_pad             0.0000            0.0000            0.0000            0.0000  (   0.00%)
clock_network  1.1361e+03            0.0000            0.0000        1.1361e+03  (  14.14%)  i
register         495.9893          111.8926        1.6539e+08          773.2737  (   9.62%)
combinational  3.5707e+03        1.8053e+03        7.5050e+08        6.1265e+03  (  76.24%)
--------------------------------------------------------------------------------------------------
Total          5.2028e+03 uW     1.9172e+03 uW     9.1589e+08 pW     8.0358e+03 uW
"""

POWER_HIER = """    Leakage Power Units = 1pW
Hierarchy                              Power    Power    Power    Power    %
--------------------------------------------------------------------------------
park_core                              1.92e+03 5.20e+03 9.16e+08 8.04e+03 100.0
  u_dp (park_datapath)                 1.47e+03 4.10e+03 6.94e+08 6.26e+03  77.9
    u_rom_b (sin_rom_LUT_BITS8_0)       122.636  185.528 6.60e+07  374.209   4.7
"""

SAIF = """Warning: There are 7 switching activity information conflicts. (PWR-19)
 Nets         7022(99.97%)      2(0.03%)          0(0.00%)           7024
 Ports        86(100.00%)       0(0.00%)          0(0.00%)           86
 Pins         22436(99.99%)     2(0.01%)          0(0.00%)           22438
"""


def test_power_report_parsers():
    p = power.parse_power(POWER)
    assert p["dynamic_uw"] == pytest.approx(7119.9) and p["leakage_uw"] == pytest.approx(915.894)
    assert p["total_uw"] == pytest.approx(8035.794)
    assert p["clock_network_dynamic_uw"] == pytest.approx(1136.1)
    assert p["register_dynamic_uw"] == pytest.approx(495.9893 + 111.8926)
    assert p["sequential_dynamic_uw"] == 0.0
    assert p["data_dynamic_uw"] == pytest.approx(495.9893 + 111.8926 + 3570.7 + 1805.3)
    hier = power.parse_power_hier(POWER_HIER)
    assert [(h["instance"], h["design"], h["depth"]) for h in hier] == [
        ("park_core", "park_core", 0), ("u_dp", "park_datapath", 1), ("u_rom_b", "sin_rom_LUT_BITS8_0", 2)]
    assert hier[1]["leakage_uw"] == pytest.approx(694.0) and hier[2]["total_uw"] == pytest.approx(374.209)
    cov = power.parse_saif_coverage(SAIF)
    assert (cov["saif_nets_annotated_pct"], cov["saif_pins_default_pct"], cov["saif_conflicts"]) == \
        ("99.97", "0.01", "7")


def test_energy_per_transform_is_power_with_clock_net_times_period_times_ii():
    power_uw = {"dynamic_uw": 1000.0, "leakage_uw": 500.0, "total_uw": 1500.0, "clock_net_switching_uw": 100.0}
    stream = power.Workload("stream", [], 100, 100 + 15 * 10, 10, "test")
    row = power.power_row(FOLD14, 1900, "stream", "test", power_uw, stream)
    assert row["cycles_per_transform"] == "15.0" and row["est_energy_per_tick_nj"] == ""
    assert (row["est_dc_total_uw"], row["est_total_uw"], row["est_dynamic_uw"]) == ("1500.0", "1600.0", "1100.0")
    assert row["est_energy_per_transform_pj"] == f"{1600.0 * 1.9 * 15 / 1000:.2f}"
    assert row["est_dynamic_energy_per_transform_pj"] == f"{1100.0 * 1.9 * 15 / 1000:.2f}"
    duty = power.Workload("duty", [], 1000, 1000 + 3 * 52632, 6, "test")
    row = power.power_row(FOLD14, 1900, "duty", "test", power_uw, duty)
    assert row["est_energy_per_transform_pj"] == ""
    assert row["est_energy_per_tick_nj"] == f"{1600.0 * 1.9 * 52632 / 1e6:.2f}"
    # A source without the clock net (the committed vectorless estimate) has no total.
    row = power.power_row(FOLD14, 1900, "vectorless", "test", {"dynamic_uw": 1000.0, "leakage_uw": 500.0,
                                                              "total_uw": 1500.0})
    assert (row["est_dc_total_uw"], row["est_total_uw"], row["est_clock_net_switching_uw"]) == ("1500.0", "", "")


NET_POWER = """    Dynamic Power Units = 1uW    (derived from V,C,T units)
                             Total      Static   Toggle   Switching
Net                          Net Load   Prob.    Rate     Power      Attrs
--------------------------------------------------------------------------------
clk                          486.105    0.500    1.0526    230.9000  a
theta[6]                       1.980    0.625    0.12e-5  1.117e-06  a
rst                            1.720    0.000    0.0000      0.0000  a
--------------------------------------------------------------------------------
Total (3 nets)                                             230.9000 uW
"""

CLOCK_NETS = "clock_net clk port clk load_pins 310 total_capacitance_max_ff 458.8200 pin_capacitance_max_ff 189.8780\n"


def test_clock_net_power_is_split_from_the_data_inputs():
    nets = power.parse_net_power(NET_POWER)
    assert nets["clk"] == {"load_ff": 486.105, "switching_uw": 230.9} and len(nets) == 3
    clocks = power.parse_clock_nets(CLOCK_NETS)
    assert clocks == [{"net": "clk", "port": "clk", "load_pins": 310, "total_ff": 458.82, "pins_ff": 189.878}]
    summary = power.input_net_power(nets, clocks)
    assert summary["clock_net_switching_uw"] == 230.9 and summary["clock_net_load_ff"] == 486.105
    assert summary["data_input_nets_switching_uw"] == pytest.approx(1.117e-06)
    assert summary["clock_net_wire_ff"] == pytest.approx(458.82 - 189.878)
    with pytest.raises(SystemExit):
        power.parse_net_power(NET_POWER.replace("Total (3 nets)", "Total (4 nets)"))
    with pytest.raises(SystemExit):
        power.input_net_power({k: v for k, v in nets.items() if k != "clk"}, clocks)


CLOCK_NETS_WITH_TABLE = CLOCK_NETS + """
Net Fanout Fanin     Load      LoadUR    LoadUF    LoadLR    LoadLF    Resist    Pins      Attr
-----------------------------------------------------------------------------------------------
clk    310      1      458.82    486.11    484.32    425.80    423.39     20.80     311    dr
-----------------------------------------------------------------------------------------------
Total 1 nets    310      1   458.82   486.11   484.32   425.80   423.39    20.80    311
Maximum    310      1   458.82   486.11    484.32    425.80    423.39     20.80     311
"""


def test_clock_net_load_is_split_into_wire_and_pins_as_report_power_charges_them():
    """report_power charges the clock pins at the upper end of their rise-
    capacitance range (report_net's LoadUR); the wire-load wire is the same
    in every capacitance figure of the net."""
    nets = power.parse_net_power(NET_POWER)
    clocks = power.parse_clock_nets(CLOCK_NETS_WITH_TABLE)
    assert clocks[0]["net_load_ff"] == 458.82 and clocks[0]["net_load_upper_rise_ff"] == 486.11
    summary = power.input_net_power(nets, clocks)
    assert summary["clock_net_load_ff"] == 486.105
    assert summary["clock_net_wire_ff"] == pytest.approx(458.82 - 189.878)
    assert summary["clock_net_pins_ff"] == pytest.approx(486.105 - (458.82 - 189.878))
    assert summary["clock_net_pins_nominal_ff"] == pytest.approx(189.878)
    with pytest.raises(SystemExit, match="upper rise load"):
        power.input_net_power(nets, power.parse_clock_nets(CLOCK_NETS_WITH_TABLE.replace("486.11", "490.00")))
    with pytest.raises(SystemExit, match="total_capacitance_max"):
        power.input_net_power(nets, power.parse_clock_nets(CLOCK_NETS_WITH_TABLE.replace("458.82    486", "450.00    486")))
    row = power.power_row(LUT256, 1900, "duty", "test", {"dynamic_uw": 1.0, "leakage_uw": 1.0, "total_uw": 2.0,
                                                         **summary})
    assert (row["est_clock_net_load_ff"], row["est_clock_net_pins_ff"], row["est_clock_net_pins_nominal_ff"]) == \
        ("486.105", f"{486.105 - (458.82 - 189.878):.3f}", "189.878")


RECORDED_SAIF = """(SAIFILE
(SAIFVERSION "2.0")
(DIRECTION "backward")
(INSTANCE tb_park_core
   (INSTANCE dut
      (INSTANCE r_reg (PORT (CLK
         (COND (D*!Q) (RISE) (TC 3) (IG 0)
          COND (!D*Q) (RISE) (TC 2) (IG 0)
          COND_DEFAULT (RISE) (TC 10) (IG 0))))
         (Q (IOPATH CLK (TC 5)))
      )
   )
)
)
"""


def test_saif_dependency_entries_are_counted():
    """The power step refuses a SAIF without state-dependent entries: with
    toggle counts only, DC takes every cell's pins as independent."""
    assert power.saif_direction(RECORDED_SAIF) == "backward"
    assert power.saif_direction('(SAIFILE\n(DIRECTION "forward")\n') == "forward"
    assert power.saif_direction("(SAIFILE)") == ""
    assert power.saif_dependency_counts(RECORDED_SAIF) == {"cond_entries": 2, "iopath_entries": 1}
    assert power.saif_dependency_counts(TOP_SAIF_FOR_COUNTS) == {"cond_entries": 0, "iopath_entries": 0}


TOP_SAIF_FOR_COUNTS = "(SAIFILE (INSTANCE dut (NET (clk (TC 40)))))"


def test_the_library_forward_saif_reaches_the_simulator_only_with_a_saif_window():
    window = glsim.SaifWindow(Path("/w/s.saif"), 5, 9, Path("/w/lib.fwd.saif"))
    args = glsim.timing_plusargs(1900, saif=window)
    assert args == ["+period_ps=1900", "+probe=0", "+saif=/w/s.saif", "+saif_from=5", "+saif_to=9",
                    "+lib_saif=/w/lib.fwd.saif"]
    assert "+lib_saif" not in " ".join(glsim.timing_plusargs(1900, saif=glsim.SaifWindow(Path("/w/s.saif"), 5, 9)))
    clock = (ROOT / "syn" / "gls" / "gls_clock.sv").read_text()
    body = clock.split("initial begin : activity", 1)[1]
    # read before monitoring starts, and only when the plusarg is given
    assert body.index("$read_lib_saif(lib_saif_path)") < body.index("$set_gate_level_monitoring")
    assert 'if ($value$plusargs("lib_saif=%s", lib_saif_path))' in body


def test_the_rotation_loop_is_taken_before_the_input_logic():
    """A folded core's rotation registers load either a new request or the
    next rotation state; the multiplexers that choose are in the fan-out of
    the pins as well, and must count as rotation logic in every architecture."""
    tcl = (ROOT / "syn" / "gls" / "dc_power.tcl").read_text()
    order = [line.split()[1] for line in tcl.splitlines() if line.startswith("take_part ")]
    assert order[:6] == ["multipliers", "datapath_sums", "result_logic", "rotation_logic", "input_logic",
                         "rotation_logic"]
    assert "set rotation_loop [remove_from_collection -intersect $rotation_fanin $rotation_fanout]" in tcl
    assert "lset PARTS $index" in tcl       # a second take adds to the same part


WIRE_LOAD = """Wire load model:   ForQA
Slope          :   30.2854

Fanout   Length   Points         Cap  Deviation   Deviation
--------------------------------------------------------------
     1     8.28
     2    18.49
    20   366.27
--------------------------------------------------------------
"""


def test_wire_load_table():
    assert power.parse_wire_load(WIRE_LOAD) == {"model": "ForQA", "table_max_fanout": 20, "slope": 30.2854}


def test_block_energy_splits_leakage_idle_and_data_dependent_parts():
    stream = power.parse_power_hier(POWER_HIER)
    duty = [dict(h, switching_uw=0.0, internal_uw=500.0) for h in stream]
    rows = power.block_energy_rows(LUT256, 1900, stream, duty)
    assert [r["instance"] for r in rows] == ["u_dp"]           # top-level blocks only
    pj = 1.9 * LUT256.ii / 1000
    row = rows[0]
    assert row["est_leakage_pj"] == f"{694.0 * pj:.2f}" and row["est_idle_dynamic_pj"] == f"{500.0 * pj:.2f}"
    assert row["est_data_dependent_pj"] == f"{(1470.0 + 4100.0 - 500.0) * pj:.2f}"
    assert row["est_energy_per_transform_pj"] == f"{(694.0 + 1470.0 + 4100.0) * pj:.2f}"


SAIF_TEXT = """(SAIFILE
(DIVIDER / )
(INSTANCE tb
   (INSTANCE dut
      (NET
         (in_x\\[1\\]
            (T0 10) (T1 10) (TX 0)
            (TC 7) (IG 0)
         )
      )
      (INSTANCE u_dp
         (NET
            (in_x\\[0\\] (T0 5) (T1 15) (TX 0) (TC 3) (IG 0))
            (in_x\\[1\\] (T0 5) (T1 15) (TX 0) (TC 4) (IG 0))
            (clk (T0 10) (T1 10) (TX 0) (TC 20) (IG 0))
         )
         (INSTANCE r_reg (PORT (Q (T0 1) (T1 1) (TC 99))))
      )
   )
)
)
"""

DATAPATH = """module park_datapath ( clk, in_x, in_mode,
        u );
  input [1:0] in_x;
  output [1:0] u;
  input clk, in_mode;
  DFFX1_RVT r_reg ( .D(in_mode), .CLK(clk), .Q(u[0]) );
endmodule
"""


def test_datapath_input_toggles_come_from_its_own_saif_scope():
    assert power.saif_toggle_counts(SAIF_TEXT, "tb/dut/u_dp") == {"in_x[0]": 3, "in_x[1]": 4, "clk": 20}
    assert power.saif_toggle_counts(SAIF_TEXT, "tb/dut") == {"in_x[1]": 7}
    assert power.module_inputs(DATAPATH, "park_datapath") == {"in_x": 2, "clk": 1, "in_mode": 1}
    block = {"instance": "u_dp", "design": "park_datapath"}
    with pytest.raises(SystemExit):                     # in_mode has no toggle count in the SAIF
        power.datapath_input_rows(LUT256, DATAPATH, block, SAIF_TEXT.replace("tb/", ""), 2)
    netlist = DATAPATH.replace("input clk, in_mode;", "input clk;")
    rows = power.datapath_input_rows(LUT256, netlist, block,
                                     SAIF_TEXT.replace("(INSTANCE tb\n", "(INSTANCE tb_park_core\n"), 2)
    assert [(r["port"], r["toggles"], r["toggles_per_transform"]) for r in rows] == [
        ("in_x", 7, "3.50"), ("clk", 20, "10.00")]


def test_figure_segments_add_up_to_the_total():
    power_uw = {**power.parse_power(POWER), "clock_net_switching_uw": 230.9}
    row = power.power_row(LUT256, 1900, "stream", "test", power_uw)
    assert row["est_data_dynamic_uw"] == f"{495.9893 + 111.8926 + 3570.7 + 1805.3:.3f}"
    parts = plot.segments_uw(row)
    assert parts["clocking"] == pytest.approx(1136.1 + 230.9)
    # DC prints the summary and the group table to about 0.1 uW each.
    assert sum(parts.values()) == pytest.approx(float(row["est_total_uw"]), abs=0.5)


HOLD = {(pair, key): {"hold_coef_0": h0, "hold_coef_1": h1}
        for pair, key, h0, h1 in (("fold14", "coef_toggles", "170.00", "18.00"),
                                  ("rfold14", "output_toggles", "200.00", "16.00"))}


def test_mechanism_notes_only_for_architectures_checked_in_their_rtl():
    from parkfx.config import ARCH_CODES
    assert set(report.MECHANISMS) <= set(ARCH_CODES)
    measured = {rel: checked for _, rel, checked in report.MECHANISMS.values()}
    assert report.mechanism_notes(["lut", "pipe", "rpipe"], HOLD, measured) == ""
    note = report.mechanism_notes(["fold", "fold", "rfold"], HOLD, measured)
    assert note.count("\n* ") == 2 and "fold14, how" in note and "rfold14, how" in note
    assert "170.0 coefficient-input toggles" in note and "200.0 toggles" in note


def test_a_mechanism_note_is_refused_for_other_rtl():
    """Each note describes the register after the rotation as the RTL it was
    checked in builds it; the note written before the hold existed became
    false with it, so a note is refused for any other version of its file."""
    for arch, (_, rel, checked) in report.MECHANISMS.items():
        with pytest.raises(SystemExit, match="check the note against that RTL"):
            report.mechanism_notes([arch], HOLD, {rel: "0" * 64})
    assert all(report.current_rtl()[rel] == checked for _, rel, checked in report.MECHANISMS.values()), \
        "an RTL file a note is bound to changed: check the note against it and update MECHANISMS"


def test_the_report_names_the_rtl_files_that_differ_from_the_measured_ones():
    assert report.rtl_scope({"a.sv": "1", "b.sv": "2"}, {"a.sv": "1", "b.sv": "2"}) == ""
    scope = report.rtl_scope({"a.sv": "1", "b.sv": "2"}, {"a.sv": "1", "b.sv": "3", "c.sv": "4"})
    assert "2 of the current RTL files differ from it or are new: `b.sv` and `c.sv`" in scope


# --------------------------------------------------------------------------
# Gate-level simulation of a built netlist
# --------------------------------------------------------------------------

@pytest.mark.rtl
def test_lut256_netlist_events_equal_the_rtl_events():
    import glslib
    netlist = glslib.netlist_dir(LUT256, glslib.common_period_ps()) / "park_core.v"
    if not netlist.is_file():
        pytest.skip("lut256 netlist not built (python syn/gls/netlists.py lut256)")
    commands = glsim.protocol_commands()
    gls = glsim.run_harness_gls(LUT256, netlist, commands)
    rtl = glsim.harness_events(LUT256, commands)
    check = glsim.check_run(LUT256, commands, gls.events, rtl)
    assert check.ok, check.difference or check.report.summary()
    operational, _ = glsim.split_violations(gls.violations, gls.events, glsim.testbench_period_ps())
    assert not operational and "V C S   S i m u l a t i o n   R e p o r t" in gls.log
    assert check.latency_observed == [LUT256.latency] and check.ii_observed == [LUT256.ii]
    assert np.all(np.asarray(check.rtl_latency) == LUT256.latency)


def test_duty_trace_note_names_each_core_s_own_trace():
    """The rotator section says which closed-loop trace drives each core's
    duty workload; it must not deny a trace that power_record.json used."""
    assert report.own_trace("rfold14", "results/robot/trace_rfold14_rtl.csv")
    assert report.own_trace("fold14-hold0", "results/robot/trace_fold14_rtl.csv")
    assert not report.own_trace("rfold14", "results/robot/trace_float.csv")
    record = json.loads((ROOT / "results" / "gls" / "power_record.json").read_text())
    readme = (ROOT / "results" / "gls" / "README.md").read_text()
    for config, meta in record["configs"].items():
        trace = meta["robot_slice"]["trace"]
        if report.own_trace(config, trace):
            assert (ROOT / trace).is_file()
            assert f"no closed-loop RTL trace of {config}" not in readme


def test_probe_check_text_follows_the_runs(monkeypatch):
    """Section 3 states what the in_ready probe does to the SDF runs only from
    probe_check.csv (timing.py), never as an unrecorded measurement."""
    row = {"config": "rfold14", "period_ps": "1900", "pass": "yes", "setup_violations": "0",
           "hold_violations": "0", "mismatches": "0", "x_outputs": "0", "testbench_errors": "0",
           "aborted_on_x_control": "no"}
    rows = [{**row, "in_ready_probe": "off (+probe=0)"},
            {**row, "in_ready_probe": "on", "pass": "no", "setup_violations": "12"},
            {**row, "config": "lut256", "in_ready_probe": "off (+probe=0)"},
            {**row, "config": "lut256", "in_ready_probe": "on"}]
    monkeypatch.setattr(report, "optional_csv", lambda name: rows if name == "probe_check.csv" else [])
    text = report.probe_text()
    assert "rfold14 then fails (rfold14 12 setup" in text and "lut256 passes either way" in text
    assert "comes from the probe's pulse" in text
    monkeypatch.setattr(report, "optional_csv", lambda name: [])
    assert "No run with the probe on" in report.probe_text()
