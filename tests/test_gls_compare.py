"""Tests of the gate-level track's variants, parts, port toggles and comparisons.

    source env.sh && python -m pytest tests/test_gls_compare.py -q

No tool is needed: the inputs are small texts in the formats Design Compiler
and VCS write, and small tables in the formats of results/gls/.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "syn" / "gls"))

import compare  # noqa: E402
import glslib  # noqa: E402
import glsim  # noqa: E402
import power  # noqa: E402
import timing  # noqa: E402
from parkfx import Config  # noqa: E402


# --------------------------------------------------------------------------
# glslib: HOLD_COEF variants
# --------------------------------------------------------------------------

def test_a_hold0_design_is_its_base_configuration_with_another_name():
    held, every = glslib.design("fold14"), glslib.design("fold14-hold0")
    assert (held.name, every.name) == ("fold14", "fold14-hold0")
    assert every.base == Config.from_name("fold14") and every.is_variant and not held.is_variant
    assert (every.ii, every.latency, every.defines) == (held.ii, held.latency, held.defines)
    assert every.extra_defines == {"HOLD_COEF": 0} and held.extra_defines is None
    assert every != held and len({every, held}) == 2
    assert glsim.rtl_extra_defines(every) == {"HOLD_COEF": 0}
    assert glsim.rtl_extra_defines(Config.from_name("fold14")) is None
    with pytest.raises(ValueError, match="only the folded cores"):
        glslib.design("pipe14-hold0")
    with pytest.raises(ValueError):
        glslib.design("fold14-hold1")


def test_track_configurations_sort_with_each_variant_after_its_base():
    names = [c.name for c in sorted(glslib.select_configs(None), key=glslib.config_order)]
    assert names == ["lut256", "fold14", "fold14-hold0", "pipe14", "rfold14", "rfold14-hold0", "rpipe14"]
    assert [c.name for c in glslib.select_configs(["rpipe14", "lut256"])] == ["rpipe14", "lut256"]


def test_manifest_rows_follow_the_synthesis_runner():
    row = glslib.manifest_row(glslib.design("rfold14-hold0"))
    assert row["settings"] == {"HOLD_COEF": 0} and row["variant_of"] == "rfold14"
    assert glslib.manifest_row(glslib.design("fold14"))["role"] == "default"
    assert glslib.manifest_row(glslib.design("pipe20"))["role"] == "other"


SUMMARY = [
    {"config": "fold14", "campaign": "sweep", "period_constraint_ns": "1.900", "x": "1"},
    {"config": "fold14", "campaign": "common", "period_constraint_ns": "1.900", "x": "2"},
    {"config": "fold14-hold0", "campaign": "hold", "period_constraint_ns": "1.900", "x": "3"},
    {"config": "fold14-hold0", "campaign": "hold", "period_constraint_ns": "1.800", "x": "4"},
]


def test_committed_row_is_the_common_campaign_else_the_hold_campaign():
    assert glslib.committed_synthesis_row(glslib.design("fold14"), 1900, SUMMARY)["x"] == "2"
    assert glslib.committed_synthesis_row(glslib.design("fold14-hold0"), 1900, SUMMARY)["x"] == "3"
    assert glslib.committed_synthesis_row(glslib.design("fold14-hold0"), 1850, SUMMARY) is None
    assert glslib.committed_synthesis_row(glslib.design("pipe14"), 1900, SUMMARY) is None


# --------------------------------------------------------------------------
# timing: input-to-register prediction
# --------------------------------------------------------------------------

IN2REG = """  Startpoint: theta[0] (input port clocked by clk)
  Endpoint: g_rfold_u_rot/rot_reg_y__13_
            (rising edge-triggered flip-flop clocked by clk)
  Path Group: clk
  Point                                                Incr       Path
  -----------------------------------------------------------------------
  clock clk (rise edge)                               0.000      0.000
  clock network delay (ideal)                         0.000      0.000
  input external delay                                0.380      0.380 r
  theta[0] (in)                                       0.010      0.390 r
  g_rfold_u_rot/U1107/Y (OR2X1_RVT)                   0.073      0.463 r
  g_rfold_u_rot/rot_reg_y__13_/D (DFFX1_RVT)          0.000      1.801 r
  data arrival time                                              1.801
  library setup time                                 -0.049      1.801
  slack (MET)                                                    0.000
"""

REG2REG = """  Startpoint: g_rfold_u_rot/rot_reg_z__3_
              (rising edge-triggered flip-flop clocked by clk)
  Endpoint: g_rfold_u_rot/rot_reg_x__24_
            (rising edge-triggered flip-flop clocked by clk)
  Path Group: clk
  data arrival time                                              1.790
  library setup time                                 -0.060      1.790
  slack (MET)                                                    0.000
"""


def test_input_paths_are_predicted_from_the_time_the_port_changes(tmp_path):
    path = timing.worst_input_path(IN2REG)
    assert path["input_at_ns"] == pytest.approx(0.390) and path["setup_ns"] == pytest.approx(0.049)
    assert timing.predicted_min_period_ps(path) == round(1000 * (1.801 - 0.390 + 0.049))
    reg = timing.worst_register_path(REG2REG)
    assert reg["input_at_ns"] == 0.0 and timing.predicted_min_period_ps(reg) == 1850
    assert timing.worst_input_path(REG2REG) is None
    (tmp_path / "timing.rpt").write_text(REG2REG)
    (tmp_path / "timing_in2reg.rpt").write_text(IN2REG)
    reg_path, in_path = timing.static_paths(tmp_path)
    assert reg_path["end"] == "g_rfold_u_rot/rot_reg_x__24_" and in_path["start"] == "theta[0]"


# --------------------------------------------------------------------------
# power: parts and ports
# --------------------------------------------------------------------------

PARTS = """# part kind cells area_um2 (every leaf cell in exactly one part)
part multipliers kind logic cells 0 area_um2 0.0000
part input_logic kind logic cells 1919 area_um2 4811.7084
part result_register kind flip-flops cells 32 area_um2 160.1200
leaf_cells 3457
"""

PARTS_POWER = """part multipliers kind logic cells 0 |
part input_logic kind logic cells 1919 | Totals (1919 cells)      567.675uW 281.991uW   849.666uW (67%)  236.788uW
part result_register kind flip-flops cells 32 | Totals (32 cells)        118.718uW 141.623nW   118.859uW (100%)  17.049uW
"""


def test_parts_and_their_power_are_parsed():
    areas = power.parse_parts(PARTS)
    assert areas["input_logic"] == {"kind": "logic", "cells": 1919, "area_um2": 4811.7084}
    assert areas["multipliers"]["cells"] == 0
    parts = power.parse_parts_power(PARTS_POWER)
    assert parts["multipliers"] == {"kind": "logic", "cells": 0, "internal_uw": 0.0, "switching_uw": 0.0,
                                    "leakage_uw": 0.0}
    assert parts["result_register"]["switching_uw"] == pytest.approx(0.141623)
    assert parts["input_logic"]["leakage_uw"] == pytest.approx(236.788)
    with pytest.raises(SystemExit):
        power.parse_parts_power("part x kind logic cells 3 | Totals garbled\n")


def test_part_rows_add_up_to_report_power_and_carry_the_clock_net():
    parts = power.parse_parts_power(PARTS_POWER)
    areas = power.parse_parts(PARTS)
    dynamic = 567.675 + 281.991 + 118.718 + 0.141623
    leakage = 236.788 + 17.049
    total = dynamic + leakage
    summary = {"dynamic_uw": dynamic, "leakage_uw": leakage, "total_uw": total, "clock_net_switching_uw": 50.0}
    cfg = glslib.design("rfold14")
    rows = power.energy_part_rows(cfg, 1900, "stream", parts, areas, summary)
    assert [r["part"] for r in rows] == ["multipliers", "input_logic", "result_register", "clock_net"]
    assert rows[-1]["est_total_uw"] == "50.000" and rows[-1]["kind"] == "clock net"
    pj = 1.9 * cfg.ii / 1000
    assert rows[1]["est_energy_per_transform_pj"] == f"{(567.675 + 281.991 + 236.788) * pj:.3f}"
    assert sum(float(r["est_share_pct"]) for r in rows) == pytest.approx(100, abs=0.2)
    assert power.energy_part_rows(cfg, 1900, "duty", parts, areas, summary)[0]["est_energy_per_transform_pj"] == ""
    with pytest.raises(SystemExit, match="differs from report_power"):
        power.energy_part_rows(cfg, 1900, "stream", parts, areas, {**summary, "dynamic_uw": dynamic * 1.01})


TOP = """module park_core ( clk, rst, in_valid, in_ready, mode, theta, x, y, out_valid,
        u, v );
  input [1:0] theta;
  output [1:0] u;
  input clk, rst;
  output in_ready, out_valid;
endmodule
"""

TOP_SAIF = """(SAIFILE
(INSTANCE tb_park_core
   (INSTANCE dut
      (NET
         (theta\\[0\\] (T0 1) (TC 3)) (theta\\[1\\] (TC 1))
         (u\\[0\\] (TC 10)) (u\\[1\\] (TC 20))
         (clk (TC 40)) (rst (TC 0)) (in_ready (TC 0)) (out_valid (TC 4))
      )
      (INSTANCE u_dp (NET (u\\[0\\] (TC 99))))
   )
)
)
"""


def test_port_toggles_come_from_the_top_instance():
    ports = power.module_ports(TOP, "park_core")
    assert ports == {"theta": ("input", 2), "u": ("output", 2), "clk": ("input", 1), "rst": ("input", 1),
                     "in_ready": ("output", 1), "out_valid": ("output", 1)}
    assert power.module_inputs(TOP, "park_core") == {"theta": 2, "clk": 1, "rst": 1}
    rows = power.port_toggle_rows(glslib.design("rfold14"), TOP, TOP_SAIF, 2)
    got = {r["port"]: (r["direction"], r["toggles"], r["toggles_per_transform"]) for r in rows}
    assert got["u"] == ("output", 30, "15.00") and got["theta"] == ("input", 4, "2.00")
    with pytest.raises(SystemExit):
        power.port_toggle_rows(glslib.design("rfold14"), TOP.replace("input [1:0] theta", "input [2:0] theta"),
                               TOP_SAIF, 2)


def test_rotators_and_variants_read_the_trace_of_their_base_configuration():
    trace = power.robot_trace(glslib.design("fold14-hold0"))
    assert trace.name in ("trace_fold14_rtl.csv", "trace_float.csv")
    assert power.robot_trace(glslib.design("fold14")) == trace


# --------------------------------------------------------------------------
# compare: hold, prediction, rotator, energy-area-time
# --------------------------------------------------------------------------

def stream_row(config: str, energy: float, dynamic: float, leakage_uw: float, duty_uw: float) -> list[dict]:
    return [{"config": config, "workload": "stream", "clock_period_ps": "1900", "est_energy_per_transform_pj":
             f"{energy:.2f}", "est_dynamic_energy_per_transform_pj": f"{dynamic:.2f}",
             "est_leakage_uw": f"{leakage_uw:.1f}", "est_switching_uw": "100.0", "est_internal_uw": "200.0",
             "est_clock_net_switching_uw": "50.0", "est_total_uw": "400.0"},
            {"config": config, "workload": "duty", "clock_period_ps": "1900", "est_total_uw": f"{duty_uw:.1f}",
             "est_switching_uw": "1.0", "est_internal_uw": "900.0", "est_clock_net_switching_uw": "250.0",
             "est_leakage_uw": "849.0", "est_dynamic_uw": "1151.0", "transforms_in_window": "16",
             "window_cycles": "421056"}]


class FakeResults(compare.Results):
    """compare.Results over in-memory tables instead of results/gls."""

    def __init__(self) -> None:
        rows = []
        for config, e in (("fold14", 100.0), ("fold14-hold0", 160.0), ("pipe14", 40.0), ("lut256", 15.0),
                          ("rfold14", 50.0), ("rfold14-hold0", 52.0), ("rpipe14", 30.0)):
            rows += stream_row(config, e, e - 20, 500.0, 2000.0)
        self.power = compare.by_key(rows, "config", "workload")
        self.blocks = [
            {"config": "fold14", "design": "park_datapath", "est_energy_per_transform_pj": "45.00",
             "est_leakage_pj": "20.00", "est_idle_dynamic_pj": "15.00", "est_data_dependent_pj": "10.00"},
            {"config": "fold14-hold0", "design": "park_datapath", "est_energy_per_transform_pj": "105.00",
             "est_leakage_pj": "20.00", "est_idle_dynamic_pj": "15.00", "est_data_dependent_pj": "70.00"},
            {"config": "pipe14", "design": "park_datapath", "est_energy_per_transform_pj": "12.00",
             "est_leakage_pj": "1.30", "est_idle_dynamic_pj": "1.00", "est_data_dependent_pj": "9.70"},
            {"config": "lut256", "design": "park_datapath", "est_energy_per_transform_pj": "12.10",
             "est_leakage_pj": "1.30", "est_idle_dynamic_pj": "1.00", "est_data_dependent_pj": "9.80"},
        ]
        toggles = {"fold14": 18.0, "fold14-hold0": 170.0, "pipe14": 17.9, "lut256": 18.0}
        self.inputs = {(c, p): {"toggles_per_transform": f"{t / 2:.2f}"} for c, t in toggles.items()
                       for p in ("in_cos", "in_sin")}
        self.ports = {(c, p): {"toggles_per_transform": "8.00" if c != "rfold14-hold0" else "100.00"}
                      for c in ("fold14", "fold14-hold0", "pipe14", "lut256", "rfold14", "rfold14-hold0", "rpipe14")
                      for p in ("u", "v")}
        self.parts = {}
        for config in ("fold14", "fold14-hold0", "pipe14", "rfold14", "rfold14-hold0", "rpipe14"):
            for part in compare.PART_ORDER:
                for workload in ("stream", "duty"):
                    self.parts[config, workload, part] = {
                        "est_energy_per_transform_pj": "1.000" if workload == "stream" else "",
                        "est_total_uw": "1.0", "est_internal_uw": "0.5", "est_switching_uw": "0.2",
                        "est_leakage_uw": "0.3", "area_um2": "100.00" if part != "clock_net" else "0.00"}
        self.netlist = {}
        for config, area in (("fold14", 18972.1), ("fold14-hold0", 18514.64), ("pipe14", 36454.16),
                             ("lut256", 17568.47), ("rfold14", 9057.44), ("rfold14-hold0", 9026.69),
                             ("rpipe14", 27685.43)):
            self.netlist.update({(config, "area_total_cell_um2"): f"{area:.2f}", (config, "ff_count"): "100",
                                 (config, "total_cells"): "1000"})
        self.configs = list(dict.fromkeys(c for c, _ in self.power))


def test_hold_rows_compare_both_settings_of_each_folded_core():
    rows = compare.hold_rows(FakeResults())
    fold = {r["key"]: r for r in rows if r["pair"] == "fold14"}
    coef = fold["coef_toggles"]
    assert (coef["hold_coef_0"], coef["hold_coef_1"], coef["hold1_minus_hold0"]) == ("170.00", "18.00", "-152.00")
    assert fold["total_pj"]["change_pct"] == "-37.5"
    assert fold["area_um2"]["hold1_minus_hold0"] == "457.46"
    rfold = {r["key"]: r for r in rows if r["pair"] == "rfold14"}
    assert not any(k in rfold for k in ("coef_toggles", "datapath_pj", "multipliers_pj"))
    assert rfold["output_toggles"]["hold1_minus_hold0"] == "-184.00"
    assert rfold["area_um2"]["hold1_minus_hold0"] == "30.75"
    assert {r["kind"] for r in rows} == {"measured", "estimate", "synthesis"}


def test_prediction_uses_the_cheapest_core_whose_coefficients_change_once_per_transform():
    rows = compare.prediction_rows(FakeResults(), None)
    got = {r["key"]: r for r in rows}
    dp = got["datapath_pj"]
    # 20 + 15 (leakage and idle of fold14-hold0's datapath) + 9.70 (pipe14's data-dependent part).
    assert (dp["every_edge_measured"], dp["predicted_with_hold"], dp["measured_with_hold"]) == \
        ("105.00", "44.70", "45.00")
    assert dp["measured_minus_predicted"] == "0.30" and "pipe14" in dp["basis"]
    total = got["total_pj"]
    assert total["predicted_with_hold"] == f"{160.0 - (105.0 - 44.7):.2f}"
    assert got["coef_toggles"]["predicted_with_hold"] == "17.90"


def test_prediction_of_the_earlier_revision_is_recomputed_from_its_tables():
    earlier = {
        "block_energy.csv": [
            {"config": "fold14", "design": "park_datapath", "est_energy_per_transform_pj": "110.09",
             "est_leakage_pj": "19.84", "est_idle_dynamic_pj": "15.52", "est_data_dependent_pj": "74.74"},
            {"config": "pipe14", "design": "park_datapath", "est_energy_per_transform_pj": "12.02",
             "est_leakage_pj": "1.32", "est_idle_dynamic_pj": "1.03", "est_data_dependent_pj": "9.66"},
            {"config": "lut256", "design": "park_datapath", "est_energy_per_transform_pj": "12.07",
             "est_leakage_pj": "1.32", "est_idle_dynamic_pj": "1.03", "est_data_dependent_pj": "9.73"}],
        "power.csv": [{"config": c, "workload": "stream", "est_energy_per_transform_pj": e}
                      for c, e in (("fold14", "195.98"), ("pipe14", "41.13"), ("lut256", "15.90"))],
        "datapath_inputs.csv": [{"config": c, "port": p, "toggles_per_transform": t}
                                for c, p, t in (("fold14", "in_cos", "85.61"), ("fold14", "in_sin", "85.29"),
                                                ("pipe14", "in_cos", "8.98"), ("pipe14", "in_sin", "8.96"),
                                                ("lut256", "in_cos", "9.02"), ("lut256", "in_sin", "8.93"))]}
    rows = [r for r in compare.prediction_rows(FakeResults(), earlier) if r["revision"].startswith("earlier")]
    got = {r["key"]: r for r in rows}
    assert got["datapath_pj"]["predicted_with_hold"] == "45.02"
    assert got["total_pj"]["predicted_with_hold"] == "130.91"
    assert got["coef_toggles"]["every_edge_measured"] == "170.90"
    assert all(r["measured_with_hold"] == "" for r in rows)


def test_rotator_rows_pair_each_rotator_with_its_multiplier_design():
    rows = compare.rotator_rows(FakeResults())
    assert {r["comparison"] for r in rows} == {"rfold14 vs fold14", "rpipe14 vs pipe14"}
    total = next(r for r in rows if r["comparison"] == "rpipe14 vs pipe14" and r["key"] == "total_pj")
    assert (total["rotator_minus_multiplier"], total["rotator_over_multiplier"]) == ("-10.00", "0.750")
    parts = [r for r in rows if r["comparison"] == "rfold14 vs fold14" and r["key"].startswith("part_")]
    assert len(parts) == len(compare.PART_ORDER)


def test_energy_area_time_rows_take_synthesis_clocks_only_for_the_same_rtl():
    res = FakeResults()
    clocks = {"fold14": {"achieved_period_ns": "1.800", "time_per_transform_ns": "27.000",
                         "source": "performance.csv"}}
    rows = {r["config"]: r for r in compare.energy_area_time_rows(res, clocks)}
    assert rows["fold14"]["time_per_transform_ns"] == "28.500" and rows["pipe14"]["time_per_transform_ns"] == "1.900"
    assert rows["fold14"]["synth_time_per_transform_ns"] == "27.000"
    assert rows["pipe14"]["synth_achieved_period_ns"] == "" and rows["pipe14"]["synth_source"] == ""
    # 100 uW of switching for 1.9 ns x II 15
    assert rows["fold14"]["est_switching_energy_per_transform_pj"] == f"{100 * 1.9 * 15 / 1000:.2f}"
    assert rows["fold14"]["est_duty_clock_net_uw"] == "250.0"
    assert compare.synth_clocks(False) == {}


def test_synthesis_revision_check_names_campaigns_of_other_rtl(monkeypatch):
    tables = {"common": {"a": "1"}, "hold": {"a": "2"}}
    monkeypatch.setattr(glslib, "read_csv", lambda path: [{"campaign": c} for c in tables])
    monkeypatch.setattr(glslib, "synth_rtl", lambda campaign: tables[campaign])
    assert compare.synth_revision({"a": "1"}) == {"campaigns": ["common", "hold"], "differing": ["hold"],
                                                  "same_rtl": False}


# --------------------------------------------------------------------------
# Forced clock and committed files
# --------------------------------------------------------------------------

def test_the_probe_follows_the_forced_clock_and_the_timing_runs_switch_it_off():
    """The testbench's in_ready probe lasts a fifth of the high phase from each
    falling edge (1 ns of its own 10 ns clock), so under gls_clock.sv's forced
    clock it ends at 60 % of the period, never at a rising edge, and no
    hierarchical force is needed.  The timing-annotated runs switch it off
    with its plusarg (docs/DESIGN.md 5)."""
    clock = (ROOT / "syn" / "gls" / "gls_clock.sv").read_text()
    testbench = (ROOT / "tb" / "tb_park_core.sv").read_text()
    assert "force tb_park_core.probe_ready" not in clock
    assert "localparam int PROBE_FRACTION  = 5;" in testbench
    assert "window        = ($realtime - last_rise) / PROBE_FRACTION;" in testbench
    assert 'value$plusargs("probe=%d", probe_arg)' in testbench
    saif = glsim.SaifWindow(path=Path("a.saif"), first_edge=1, stop_edge=2)
    assert glsim.PROBE_OFF == "+probe=0"
    assert glsim.PROBE_OFF in glsim.timing_plusargs(1900, saif=saif)
    assert glsim.PROBE_OFF in glsim.timing_plusargs(1900, max_x_edges=100)


def test_committed_results_name_no_site_path_host_or_user():
    files = [p for p in (ROOT / "results" / "gls").rglob("*") if p.is_file() and p.suffix != ".png"]
    assert files
    glslib.assert_clean(files)


def test_break_even_rate_extrapolates_the_duty_power_with_the_stream_saving():
    res = FakeResults()
    for config, duty in (("fold14", 2337.6), ("fold14-hold0", 2306.4), ("rfold14", 912.7), ("rfold14-hold0", 913.6)):
        res.power[config, "duty"].update({"est_total_uw": f"{duty:.1f}", "transforms_in_window": "16",
                                          "window_cycles": "421056"})
    rows = {r["pair"]: r for r in compare.hold_rate_rows(res)}
    fold = rows["fold14"]
    rate = 16 / (421056 * 1900e-12)
    saved = (160.0 - 20) - (100.0 - 20)                     # dynamic pJ per transform, hold0 - hold1
    idle = 31.2 + rate * saved * 1e-6
    assert fold["duty_rate_per_s"] == f"{rate:.0f}" and fold["duty_difference_uw"] == "31.2"
    # A linear extrapolation between two workloads: two significant figures.
    assert fold["break_even_rate_per_s"] == f"{compare.sig2(idle / (saved * 1e-6)):.0f}"
    assert float(fold["break_even_interval_us"]) == pytest.approx(1e6 * saved * 1e-6 / idle, rel=0.05)
    # rfold14: the hold is cheaper at the duty already and saves energy per transform: no break-even.
    assert rows["rfold14"]["break_even_rate_per_s"] == "" and rows["rfold14"]["duty_difference_uw"] == "-0.9"


def test_prediction_is_also_checked_at_the_multipliers():
    res = FakeResults()
    res.parts["fold14-hold0", "stream", "multipliers"] = {"est_internal_uw": "1500.0", "est_switching_uw": "500.0",
                                                          "est_energy_per_transform_pj": "0", "est_total_uw": "0"}
    res.parts["pipe14", "stream", "multipliers"] = {"est_internal_uw": "3000.0", "est_switching_uw": "1000.0",
                                                    "est_energy_per_transform_pj": "0", "est_total_uw": "0"}
    res.parts["fold14", "stream", "multipliers"] = {"est_internal_uw": "200.0", "est_switching_uw": "80.0",
                                                    "est_energy_per_transform_pj": "0", "est_total_uw": "0"}
    row = next(r for r in compare.prediction_rows(res, None) if r["key"] == "multipliers_dynamic_pj")
    assert row["every_edge_measured"] == f"{2000 * 1.9 * 15 / 1000:.2f}"
    assert row["predicted_with_hold"] == f"{4000 * 1.9 / 1000:.2f}"
    assert row["measured_with_hold"] == f"{280 * 1.9 * 15 / 1000:.2f}"


def set_part(res: FakeResults, config: str, workload: str, part: str, dynamic: float, leakage: float,
             area: float = 100.0) -> None:
    energy = (dynamic + leakage) * 1.9 * glslib.design(config).ii / 1000 if workload == "stream" else None
    res.parts[config, workload, part] = {"est_internal_uw": f"{dynamic:.3f}", "est_switching_uw": "0.000",
                                         "est_leakage_uw": f"{leakage:.3f}", "area_um2": f"{area:.2f}",
                                         "est_total_uw": f"{dynamic + leakage:.3f}",
                                         "est_energy_per_transform_pj": f"{energy:.3f}" if energy else ""}


def test_the_hold_is_judged_on_the_parts_it_changes():
    """rfold14: the hold adds multiplexers (area, leakage) to the logic in front
    of the output register and changes the activity of that register and its
    logic; every other part has the same RTL and activity, so what differs
    there is the variation between two synthesis runs."""
    res = FakeResults()
    pj = 1.9 * 15 / 1000
    set_part(res, "rfold14-hold0", "stream", "result_logic", 60.0, 20.0, 450.0)
    set_part(res, "rfold14", "stream", "result_logic", 55.0, 24.0, 545.0)
    set_part(res, "rfold14-hold0", "stream", "result_register", 150.0, 17.0)
    set_part(res, "rfold14", "stream", "result_register", 130.0, 17.0)
    set_part(res, "rfold14-hold0", "duty", "result_logic", 0.1, 20.0, 450.0)
    set_part(res, "rfold14", "duty", "result_logic", 0.1, 24.0, 545.0)
    # Noise elsewhere: the input logic leaks 7 uW less in the held netlist.
    set_part(res, "rfold14-hold0", "duty", "input_logic", 0.1, 240.0)
    set_part(res, "rfold14", "duty", "input_logic", 0.1, 233.0)
    rows = {r["key"]: r for r in compare.hold_rows(res) if r["pair"] == "rfold14"}
    assert rows["area_hold_um2"]["hold1_minus_hold0"] == "95.00"
    assert rows["area_hold_um2"]["part_set"] == "result_logic"
    assert rows["duty_leakage_hold_uw"]["hold1_minus_hold0"] == "4.00"
    # Data-dependent: stream minus duty dynamic power of the register and its logic.
    assert rows["dynamic_hold_pj"]["hold1_minus_hold0"] == f"{(185.0 - 210.0) * pj:.2f}"
    assert rows["dynamic_hold_pj"]["part_set"] == "result_register + result_logic"
    assert rows["total_hold_pj"]["hold1_minus_hold0"] == f"{(185.0 + 24.0 - 210.0 - 20.0) * pj:.2f}"
    # Whole core minus the hold parts: the rest of the core.
    whole = float(rows["duty_uw"]["hold1_minus_hold0"])
    assert float(rows["duty_hold_uw"]["hold1_minus_hold0"]) + float(rows["duty_elsewhere_uw"]["hold1_minus_hold0"]) \
        == pytest.approx(whole, abs=0.02)
    assert rows["area_hold_um2"]["change_pct_of_core"] == f"{100 * 95.0 / 9026.69:.2f}"
    assert float(rows["area_hold_um2"]["hold1_minus_hold0"]) + float(rows["area_elsewhere_um2"]["hold1_minus_hold0"]) \
        == pytest.approx(float(rows["area_um2"]["hold1_minus_hold0"]), abs=0.02)
    # The part of the rest that differs most shows the variation part by part.
    largest = rows["duty_elsewhere_largest_part_uw"]
    assert (largest["part_set"], largest["hold1_minus_hold0"]) == ("input_logic", "-7.00")
    fold = {r["key"]: r for r in compare.hold_rows(res) if r["pair"] == "fold14"}
    assert fold["dynamic_hold_pj"]["part_set"] == ("result_register + result_logic + multipliers + datapath_sums + "
                                                   "datapath_registers")


def test_break_even_of_the_parts_the_hold_changes():
    res = FakeResults()
    for config, leak in (("rfold14-hold0", 20.0), ("rfold14", 23.6)):
        set_part(res, config, "duty", "result_logic", 0.0, leak)
    set_part(res, "rfold14-hold0", "stream", "result_register", 150.0, 17.0)
    set_part(res, "rfold14", "stream", "result_register", 125.0, 17.0)     # 25 uW x 28.5 ns = 0.7125 pJ saved
    for config in ("rfold14", "rfold14-hold0"):
        res.power[config, "duty"].update({"transforms_in_window": "16", "window_cycles": "421056"})
    row = next(r for r in compare.hold_rate_rows(res) if r["pair"] == "rfold14")
    saved = 25.0 * 1.9 * 15 / 1000
    rate = 16 / (421056 * 1900e-12)
    # At the duty: the multiplexers' leakage, less the duty rate times the register's saving per transform;
    # at zero rate: the leakage alone.
    idle = 3.6
    assert row["hold_parts_dynamic_energy_saved_per_transform_pj"] == f"{saved:.2f}"
    assert row["hold_parts_duty_difference_uw"] == f"{3.6 - rate * saved * 1e-6:.2f}"
    assert row["hold_parts_idle_difference_uw"] == "3.60"
    assert row["hold_parts_break_even_rate_per_s"] == f"{float(f'{idle / (saved * 1e-6):.2g}'):.0f}"
    assert row["full_rate_per_s"] == f"{1e12 / (1900 * 15):.0f}"
    assert float(row["hold_parts_break_even_busy_pct"]) == pytest.approx(
        float(f"{100 * idle / (saved * 1e-6) / (1e12 / (1900 * 15)):.2g}"))


def test_rates_are_rounded_to_two_significant_figures():
    assert compare.sig2(559139.0) == 560000.0 and compare.sig2(1.7884) == 1.8 and compare.sig2(27.95) == 28.0
    cols = compare.break_even_columns("", 20000.0, 35e6, 559139.0)
    assert (cols["break_even_rate_per_s"], cols["break_even_interval_us"], cols["break_even_over_duty_rate"]) == \
        ("560000", "1.8", "28")
    assert compare.break_even_columns("x_", 1.0, 1.0, None)["x_break_even_rate_per_s"] == ""


def test_rotator_rows_group_the_rotation_loop_and_split_the_input_logic():
    res = FakeResults()
    rows = {(r["comparison"], r["key"]): r for r in compare.rotator_rows(res)}
    loop = rows["rfold14 vs fold14", "group_rotation_loop_pj"]
    assert loop["rotator_value"] == "2.000" and loop["quantity"].endswith("rotation_logic + rotation_registers")
    leak = rows["rfold14 vs fold14", "input_logic_leakage_pj"]
    assert leak["rotator_value"] == f"{0.3 * 1.9 * 15 / 1000:.3f}"


def test_idle_clock_power_of_the_registers_is_not_counted_as_the_hold():
    """At idle every held register has D = Q with or without the hold, so a
    difference in the flip-flops' idle (clock-pin) power is the cell choice of
    two synthesis runs: it goes to the rest of the core, not to the hold."""
    res = FakeResults()
    for config, idle in (("fold14-hold0", 488.4), ("fold14", 497.6)):
        set_part(res, config, "duty", "datapath_registers", idle, 82.0)
        set_part(res, config, "stream", "datapath_registers", idle + 100.0, 82.0)
    rows = {r["key"]: r for r in compare.hold_rows(res) if r["pair"] == "fold14"}
    assert rows["dynamic_hold_pj"]["hold1_minus_hold0"] == "0.00"
    assert rows["duty_hold_uw"]["hold1_minus_hold0"] == "0.00"
