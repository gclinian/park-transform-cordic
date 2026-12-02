"""Tests of the figure generator (docs/figures/); no simulator or EDA tool needed.

    source env.sh && python -m pytest tests/test_figures.py -q

The results trees used here are fixtures written into tmp_path with round,
obviously synthetic numbers; they exercise the reading and checking code of
fig_measured.py, never the committed results.
"""
from __future__ import annotations

import csv
import getpass
import hashlib
import json
import re
import shutil
import socket
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
FIG_DIR = ROOT / "docs" / "figures"
sys.path.insert(0, str(FIG_DIR))
sys.path.insert(0, str(ROOT / "syn"))

import matplotlib  # noqa: E402

_SESSION_RC = {k: v for k, v in matplotlib.rcParams.items() if k != "backend"}
import schematic  # noqa: E402  (Agg backend; sets the figure rcParams on import)
import matplotlib.pyplot as plt  # noqa: E402

# Leave the rest of the pytest session's rcParams as they were; the tests
# here draw inside rc_context(schematic.RC) instead (fixture below).
matplotlib.rcParams.update({k: _SESSION_RC[k] for k in schematic.RC})

import check_synth  # noqa: E402
import fig_area  # noqa: E402
import fig_measured as fm  # noqa: E402
import fig_overview  # noqa: E402
import make_figures  # noqa: E402
from fig_stages import (DATAPATH_BITS, checked_plan, pipe_stage_steps,  # noqa: E402
                        register_bits, stage_plan, unrolled_index)
from layout_check import PAGE_HEIGHT_IN, PAGE_WIDTH_IN, check_layout  # noqa: E402
from parkfx.config import Config, load_manifest, supported_configs  # noqa: E402

OVERVIEW = [c.name for c in fm.OVERVIEW_CONFIGS]


@pytest.fixture(autouse=True)
def figure_settings():
    with matplotlib.rc_context(schematic.RC):
        yield
# Figures whose content depends only on the RTL contract (not on other tracks' results).
STRUCTURAL = [f for f in make_figures.FIGURES if not f.measured]


# --------------------------------------------------------------------------
# Stage plans, UNROLL indices, register counts
# --------------------------------------------------------------------------

def test_every_supported_configuration_has_a_stage_plan_matching_the_contract():
    """One register load per edge up to Config.latency, and a folded core's
    rot register busy for exactly II edges, for all 1,205 configurations."""
    configs = supported_configs()
    assert len(configs) == 1205
    for cfg in configs:
        offsets = checked_plan(cfg)
        names = [s.name for s in stage_plan(cfg)]
        if cfg.arch in ("pipe", "rpipe"):
            prefix = "P" if cfg.arch == "pipe" else "R"
            assert names[0] == f"{prefix}0" and len(
                [n for n in names if n.startswith(prefix)]) == cfg.rotation_cycles + 2
        if cfg.folded:
            assert offsets["rot"] == list(range(cfg.rotation_cycles + 1))
        assert ("D1" in names) == cfg.has_datapath


@pytest.mark.parametrize("n", range(1, 25))
def test_unrolled_copies_apply_every_micro_rotation_once_in_order(n):
    """DESIGN 9.1: copy j applies c*U + j in cycle c; copies past N-1 pass
    through, only in the last cycle; the pipeline's stages partition 0..N-1."""
    for u in range(1, n + 1):
        cfg = Config("fold", n_iter=n, unroll=u)
        c = cfg.rotation_cycles
        applied = [unrolled_index(k, j, cfg) for k in range(c) for j in range(u)]
        assert [i for i in applied if i is not None] == list(range(n))
        assert all(i is not None for i in applied[:(c - 1) * u])
        steps = pipe_stage_steps(Config("pipe", n_iter=n, unroll=u))
        assert [i for s in steps for i in s] == list(range(n)) and len(steps) == c


def test_unroll_figure_examples():
    f2, f4 = Config.from_name("fold14u2"), Config.from_name("fold14u4")
    assert [unrolled_index(k, 0, f2) for k in range(7)] == [0, 2, 4, 6, 8, 10, 12]
    assert [unrolled_index(k, 1, f2) for k in range(7)] == [1, 3, 5, 7, 9, 11, 13]
    assert [j for j in range(4) if unrolled_index(3, j, f4) is None] == [2, 3]


def test_declared_register_bits_equal_the_synthesis_tracks_hand_count():
    """fig_stages counts declarations by role; syn/check_synth counts the
    DESIGN.md registers and subtracts the bits the RTL leaves out.  The two
    were written independently and must agree on every manifest row.  The
    synthesis count includes the idle u_dp of the rotators (park_core
    instantiates park_datapath for every ARCH); register_bits leaves it out."""
    manifest = json.loads((ROOT / "params" / "manifest.json").read_text())
    rows = manifest["configs"]
    assert len(rows) == 43
    for row in rows:
        cfg = Config.from_name(row["name"])
        idle_dp = 0 if cfg.has_datapath else DATAPATH_BITS
        expected = check_synth.design_md_count(row) - check_synth.rtl_omitted_bits(row)
        assert register_bits(cfg)["total_b"] + idle_dp == expected, row["name"]


def test_register_bits_by_role():
    rfold = register_bits(Config.from_name("rfold14"))
    rpipe = register_bits(Config.from_name("rpipe14"))
    assert rfold["alignment_b"] == rpipe["alignment_b"] == 0
    assert rfold["datapath_b"] == rpipe["datapath_b"] == 0
    assert rpipe["state_b"] == 14 * (25 + 25 + 24) + 2 * 25           # R0..R13 x,y,z; R14 x,y
    for name in ("lut256", "fold14", "pipe14u2", "rpipe14u7"):
        bits = register_bits(Config.from_name(name))
        assert bits["total_b"] == sum(v for k, v in bits.items() if k != "total_b")


# --------------------------------------------------------------------------
# Reading other tracks' results (fixture trees)
# --------------------------------------------------------------------------

def _write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = list(dict.fromkeys(k for r in rows for k in r))
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, restval="")
        w.writeheader()
        w.writerows(rows)


def make_tree(root: Path, *, synth_rtl="current", pnr_rtl="current", tests_rtl="current",
              breakdown_ok=True, observed=None, critical_fail="1.900", mult_area=7000,
              variation=True, rot_reg2reg=("-0.012", "-0.000"), inputs_rtl=None,
              variation_min="1.750", flow=True) -> Path:
    """A repository tree with a two-file RTL and results of round, synthetic
    numbers.  synth_rtl / pnr_rtl / tests_rtl: 'current', 'other' or None (no
    record); observed: {config: (latency, II)} the regression reports instead
    of the designed values; critical_fail: the first failing period that
    critical_paths.csv names (achieved_clock*.csv says 1.900); mult_area: the
    multiplier cone of every datapath core (None: column absent); variation:
    whether variation.csv exists; rot_reg2reg: the register-to-register slack
    of rfold14 and rpipe14 one step below their achieved clock (their input
    paths fail by 0.030); inputs_rtl: the RTL record of the ablation campaign
    'inputs' (None: as synth_rtl); variation_min: the shortest period of the variation set (its
    longest is 1.850); flow: whether flow_record.txt exists.

    Areas: at 2.000 ns (campaign common, rotators extension) with a breakdown,
    and at 3.000 ns (sweep, extension); lut64 adds a fourth u_dp at both.
    1.900 ns runs fail and are never compared."""
    (root / "rtl").mkdir(parents=True)
    (root / "rtl" / "files.f").write_text("# order\nrtl/a.sv\nrtl/b.sv\n")
    (root / "rtl" / "a.sv").write_text("module a; endmodule\n")
    (root / "rtl" / "b.sv").write_text("module b; endmodule\n")
    rtl = fm.current_rtl(root)

    def record(kind):
        return rtl if kind == "current" else {**rtl, "rtl/a.sv": "0" * 64}

    if synth_rtl:
        _write_csv(root / fm.SYNTH_RTL, [{"campaign": c, "file": f, "sha256": h}
                                         for c in ("sweep", "common", "extension")
                                         for f, h in record(synth_rtl).items()]
                   + [{"campaign": "inputs", "file": f, "sha256": h}
                      for f, h in record(inputs_rtl or synth_rtl).items()])
    parts = {"lut256": (10000, 2000, 1000, 0, 100), "fold14": (10000, 4000, 0, 0, 100),
             "pipe14": (10000, 20000, 0, 0, 100), "rfold14": (0, 0, 0, 8000, 100),
             "rpipe14": (0, 0, 0, 30000, 100)}
    rows = []
    for name, (dp, eng, rom, rot, rest) in parts.items():
        camp = "extension" if name.startswith("r") else "common"
        total = dp + eng + rom + rot + rest + (0 if breakdown_ok else 50)
        row = {"config": name, "campaign": camp, "period_constraint_ns": "2.000", "met": "yes",
               "hold_coef": "1" if name in ("fold14", "rfold14") else "",
               "reg2reg_worst_slack_ns": "0.010", "in2reg_worst_slack_ns": "0.020",
               "area_total_cell_um2": f"{total:.2f}", "area_datapath_um2": f"{dp:.2f}",
               "area_trig_engine_um2": f"{eng:.2f}", "area_rom_um2": f"{rom:.2f}" if rom else "",
               "area_rotator_um2": f"{rot:.2f}", "area_remainder_um2": f"{rest:.2f}",
               "dc_version": "V-test", "library": "test_library", "variant": "",
               "wire_load_model": "test_wlm", "timing_stage": "post-synthesis (test stage)"}
        if mult_area is not None:
            row[fm.MULT_COLUMN] = f"{mult_area:.2f}" if dp else "0.00"
        rows.append(row)
        # The run one ladder step below the achieved period: rotators fail input to register.
        rows.append({**row, "campaign": "extension" if name.startswith("r") else "sweep",
                     "period_constraint_ns": "1.900", "met": "no",
                     "reg2reg_worst_slack_ns": "0.005" if name.startswith("r") else "-0.010",
                     "in2reg_worst_slack_ns": "-0.030" if name.startswith("r") else "0.100"})
    rows.append({**rows[2], "hold_coef": "0", "variant": "hold0",              # ablation row
                 "area_total_cell_um2": "1.00"})
    # A fourth core with the datapath: the u_dp spread at 2.000 ns is 1.00 %.
    rows.append({**rows[0], "config": "lut64", "area_datapath_um2": "10100.00",
                 "area_total_cell_um2": "13200.00"})
    # Every core met at 3.000 ns; u_dp 9000 .. 9200 (2.22 %); closest pair lut256 / fold14.
    for name, total, dp in (("lut256", 12000, 9000), ("fold14", 12500, 9100),
                            ("pipe14", 25000, 9200), ("rfold14", 7000, 0),
                            ("rpipe14", 20000, 0), ("lut64", 12100, 9050)):
        rows.append({"config": name, "campaign": "extension" if name.startswith("r") else "sweep",
                     "period_constraint_ns": "3.000", "met": "yes", "variant": "",
                     "hold_coef": "1" if name in ("fold14", "rfold14") else "",
                     "area_total_cell_um2": f"{total:.2f}", "area_datapath_um2": f"{dp:.2f}"})
    # The untimed-inputs variant is an ablation, not a default build.
    rows.append({**rows[6], "config": "rfold14-inputs0", "campaign": "inputs",
                 "variant": "inputs0", "area_total_cell_um2": "100.00"})
    _write_csv(root / fm.SYNTH_SUMMARY, rows)
    achieved = [{"config": n, "stage": "post-synthesis (test)", "achieved_period_ns": "2.000",
                 "first_fail_below_ns": "1.900"} for n in OVERVIEW]
    _write_csv(root / fm.SYNTH_ACHIEVED, achieved[:3])
    _write_csv(root / fm.SYNTH_ACHIEVED_EXT, achieved[3:])
    _write_csv(root / fm.SYNTH_ABLATION, [
        {"config": f"{n}-inputs0", "variant": "inputs0", "campaign": "inputs",
         "stage": "post-synthesis (test)", "achieved_period_ns": period,
         "first_fail_below_ns": "1.400", "limiting_class_at_first_fail": "reg2reg"}
        for n, period in (("rfold14", "1.500"), ("rpipe14", "1.200"))]
        + [{"config": "fold14-hold0", "variant": "hold0", "campaign": "hold",
            "achieved_period_ns": "2.000"}])
    if flow:
        (root / fm.SYNTH_FLOW).write_text(
            "Synthesis flow record\n"
            "I/O constraints        input and output delay 0.25 x period, driving cell X\n")
    reg2reg = dict(zip(("rfold14", "rpipe14"), rot_reg2reg))
    critical = []
    for n in OVERVIEW:
        rotator = n.startswith("r")
        for clock, period in (("common", "2.000"), ("achieved", "2.000")):
            achieved_row = clock == "achieved"
            critical.append({
                "config": n, "clock": clock, "period_constraint_ns": period,
                "crit_end": "u_dp/p_xs_reg_30_",   # the zero-slack path: not what is drawn
                "first_fail_below_ns": critical_fail if achieved_row else "",
                "limiting_stage_at_first_fail": (("rot_rotation" if rotator else "mult")
                                                 if achieved_row else ""),
                "limiting_class_at_first_fail": (("in2reg" if rotator else "reg2reg")
                                                  if achieved_row else ""),
                "failing_stages_at_first_fail": (("rot_rotation:-0.030" if rotator else
                                                  "mult:-0.010 dp_sum:-0.002")
                                                 if achieved_row else ""),
                "reg2reg_slack_at_first_fail_ns": (reg2reg.get(n, "-0.010")
                                                   if achieved_row else ""),
                "in2reg_slack_at_first_fail_ns": (("-0.030" if rotator else "0.100")
                                                  if achieved_row else "")})
    _write_csv(root / fm.SYNTH_CRITICAL, critical)
    if variation:
        _write_csv(root / fm.SYNTH_VARIATION, [
            # The area tie: the widest u_dp spread, 3.00 % (syn/variation.py).
            {"quantity": "area_um2", "set": "test area set", "members": "18", "min": "10000.00",
             "min_config": "fold8", "max": "10300.00", "max_config": "fold10",
             "spread_pct": "3.000", "threshold_pct": "3.000", "sets_threshold": "yes"},
            {"quantity": "area_um2", "set": "narrow set", "min": "10000.00",
             "min_config": "lut64", "max": "10100.00", "max_config": "lut128",
             "spread_pct": "1.000", "threshold_pct": "3.000", "sets_threshold": ""},
            # Rounded spread_pct (5.7) is below the set's own (1.850 / 1.750 - 1) = 5.71 %.
            {"quantity": "period_ns", "set": "test period set", "members": "17",
             "min": variation_min, "min_config": "lut64", "max": "1.850", "max_config": "fold6",
             "spread_pct": "5.7", "threshold_pct": "5.7", "sets_threshold": "yes"}])
    _write_csv(root / fm.PNR_ACHIEVED, [{"campaign": "ladder", "config": n,
                                         "stage": "post-route (test)",
                                         "achieved_period_ns": "2.500"} for n in OVERVIEW[:3]])
    if pnr_rtl:
        (root / fm.PNR_RTL).parent.mkdir(parents=True, exist_ok=True)
        (root / fm.PNR_RTL).write_text(json.dumps(record(pnr_rtl)))
    observed = observed or {}
    _write_csv(root / fm.TESTS_SUMMARY, [
        {"config": n, "latency_expected": c.latency, "ii_expected": c.ii,
         "latency_observed": observed.get(n, (c.latency, c.ii))[0],
         "ii_observed": observed.get(n, (c.latency, c.ii))[1]}
        for n, c in ((n, Config.from_name(n)) for n in OVERVIEW)])
    if tests_rtl:
        sources = {f: h for f, h in record(tests_rtl).items() if f != "rtl/files.f"}
        (root / fm.TESTS_VERSIONS).write_text(json.dumps(
            {"sources_sha256": {**sources, "tb/tb_park_core.sv": "1" * 64}}))
    return root


def test_results_of_this_revision_are_read_exactly(tmp_path):
    m = fm.read_measured(make_tree(tmp_path))
    assert m.notes == ["No post-route clock of rfold14, rpipe14: no row of campaign ladder in "
                       "results/pnr/achieved_clock.csv."]
    assert m.get("fold14", "area_total_cell_um2").value == "14100.00"   # not the HOLD_COEF = 0 row
    assert m.get("rpipe14", "area_rotator_um2").value == "30000.00"
    assert (m.get("rpipe14", "area_total_cell_um2").row
            == "campaign extension, period_constraint_ns 2.000")
    assert {m.get(n, "period_constraint_ns").value for n in OVERVIEW} == {"2.000"}
    assert m.get("pipe14", "achieved_period_ns").value == "2.000"
    assert m.get("pipe14", "limiting_stage_at_first_fail").value == "mult"
    assert m.get("rfold14", "limiting_class_at_first_fail").value == "in2reg"
    assert m.get("rfold14", "limiting_stage_at_first_fail").source == fm.SYNTH_CRITICAL
    assert m.get("fold14", "failing_stages_at_first_fail").value == "mult:-0.010 dp_sum:-0.002"
    assert m.get("lut256", fm.MULT_COLUMN).value == "7000.00"
    assert m.get("rfold14", fm.MULT_COLUMN) is None                      # no u_dp
    assert m.get("lut256", "multiplier_share_pct").value == "53.4"      # 7000 / 13100
    assert m.get("-", "variation_period_pct").value == "5.71"           # not the rounded 5.7
    assert m.get("-", "variation_area_pct").value == "3.00"   # the sets_threshold row
    assert m.get("lut64", "variation_period_min_ns").value == "1.750"
    spread = next(v for v in m.values if v.quantity == "achieved_period_spread_pct")
    assert spread.value == "0.00" and spread.kind == "derived"
    assert m.get(" ".join(OVERVIEW), "achieved_period_ladder_steps").value == "0"
    assert m.get(" ".join(OVERVIEW), "achieved_period_spread_against_variation").value == "within"
    assert m.get("-", "io_delay_fraction").value == "0.25"
    assert m.get("-", "timing_stage").value == "post-synthesis (test stage)"
    assert m.get("rfold14", "achieved_period_inputs_untimed_ns").value == "1.500"
    assert m.get("rpipe14", "limiting_class_inputs_untimed").value == "reg2reg"
    assert m.get("fold14", "achieved_period_inputs_untimed_ns") is None  # hold0 is no such run
    assert m.get("rpipe14", "reg2reg_slack_at_first_fail_ns").value == "-0.000"
    assert m.get("lut256", "postroute_period_ns").value == "2.500"
    assert m.get("rfold14", "postroute_period_ns") is None
    tput = m.get("fold14", "throughput_mtps")
    assert tput.kind == "derived" and float(tput.value) == round(1000 / (2.0 * 15), 1)
    assert m.get("lut256", "throughput_mtps").value == "500.0"
    assert m.get("rpipe14", "latency_observed").value == "16"
    assert m.get("rfold14", "ii_observed").value == "15"
    by_path = {i.path: i for i in m.inputs}
    for rel in fm.INPUT_FILES:
        assert by_path[rel].sha256 == hashlib.sha256((tmp_path / rel).read_bytes()).hexdigest()
    assert by_path[fm.SYNTH_RTL].describes == ("campaign sweep: this revision; campaign common: "
                                               "this revision; campaign extension: this revision; "
                                               "campaign inputs: this revision")


def test_areas_are_compared_at_every_constraint_where_all_five_close(tmp_path):
    """2.000 and 3.000 ns (1.900 fails); variants and other revisions are not
    used; the threshold is the area tie of variation.csv (3.00 %), the
    u_dp spread at each constraint is shown beside it."""
    m = fm.read_measured(make_tree(tmp_path))
    assert m.periods() == ["2.000", "3.000"]
    assert m.at("2.000", "rfold14 / fold14", "area_change_pct").value == "-42.6"  # 8100 / 14100
    assert m.at("2.000", "rpipe14 / rfold14", "area_change_pct").value == "+271.6"
    assert m.at("3.000", "pipe14 / fold14", "area_change_pct").value == "+100.0"   # 25000 / 12500
    assert m.at("3.000", "rfold14", "area_total_cell_um2").value == "7000.00"
    assert m.at("2.000", "pipe14 / rpipe14", "closest_area_difference_pct").value == "0.00"
    assert m.at("2.000", "u_dp", "identical_rtl_area_spread_pct").value == "1.00"  # lut64 10100
    assert m.at("2.000", "pipe14 / rpipe14", "closest_pair_resolved").value == "no"
    assert m.at("3.000", "fold14 / lut256", "closest_area_difference_pct").value == "4.17"
    assert m.at("3.000", "u_dp", "identical_rtl_area_spread_pct").value == "2.22"
    assert m.at("3.000", "fold14 / lut256", "closest_pair_resolved").value == "yes"
    assert all(v.config != "rfold14-inputs0" for _, v in m.at_constraint)
    m = fm.read_measured(make_tree(tmp_path / "other", synth_rtl="other"))
    assert m.at_constraint == []
    assert any(n.startswith("No area comparison across constraints") for n in m.notes)


def test_resolution_is_decided_unrounded(tmp_path):
    """Closest pair 2.004 % against an area tie of 2.0049 %: both print as
    2.00, and the pair is not resolved."""
    tree = make_tree(tmp_path)
    rows = list(csv.DictReader(open(tree / fm.SYNTH_SUMMARY)))
    for r in rows:
        if r["period_constraint_ns"] == "3.000":
            r["area_total_cell_um2"] = {"lut256": "10000.00", "fold14": "10200.40",
                                        "pipe14": "30000.00", "rfold14": "5000.00",
                                        "rpipe14": "40000.00"}.get(r["config"],
                                                                   r["area_total_cell_um2"])
    _write_csv(tree / fm.SYNTH_SUMMARY, rows)
    variation = list(csv.DictReader(open(tree / fm.SYNTH_VARIATION)))
    for r in variation:
        if r["sets_threshold"] == "yes" and r["quantity"] == "area_um2":
            r["max"] = "10200.49"
    _write_csv(tree / fm.SYNTH_VARIATION, variation)
    m = fm.read_measured(tree)
    closest = m.at("3.000", "fold14 / lut256", "closest_area_difference_pct")
    assert closest.value == "2.00" and m.get("-", "variation_area_pct").value == "2.00"
    assert m.at("3.000", "fold14 / lut256", "closest_pair_resolved").value == "no"


def test_clock_spread_is_set_against_the_variation_unrounded(tmp_path):
    """1.750 .. 1.850 ns (5.714 %) against a set of 1.7501 .. 1.850 ns (5.708 %):
    both print as 5.71 %, and the five are larger, not within."""
    tree = make_tree(tmp_path, variation_min="1.7501")
    periods = {"lut256": "1.750", "fold14": "1.850", "pipe14": "1.800", "rfold14": "1.800",
               "rpipe14": "1.800"}
    for rel in (fm.SYNTH_ACHIEVED, fm.SYNTH_ACHIEVED_EXT):
        rows = list(csv.DictReader(open(tree / rel)))
        for r in rows:
            r["achieved_period_ns"] = periods[r["config"]]
            r["first_fail_below_ns"] = f"{float(periods[r['config']]) - 0.05:.3f}"
        _write_csv(tree / rel, rows)
    m = fm.read_measured(tree)
    five = " ".join(OVERVIEW)
    assert m.get(five, "achieved_period_spread_pct").value == "5.71"
    assert m.get("-", "variation_period_pct").value == "5.71"
    assert m.get(five, "achieved_period_spread_against_variation").value == "larger"
    assert m.get(five, "achieved_period_ladder_steps").value == "2"
    assert ("That is more than 17 runs limited by the identical multiplier stage span"
            in fig_overview.clock_line(m))


def test_untimed_inputs_and_input_delay_only_when_recorded(tmp_path):
    m = fm.read_measured(make_tree(tmp_path / "a", inputs_rtl="other"))
    assert m.get("rfold14", "achieved_period_inputs_untimed_ns") is None
    assert ("No achieved clock with untimed inputs of rfold14, rpipe14: synthesis campaign inputs "
            "measured another revision of the RTL (results/synth/rtl_sources.csv).") in m.notes
    m = fm.read_measured(make_tree(tmp_path / "b", flow=False))
    assert m.get("-", "io_delay_fraction") is None
    assert "No input delay: results/synth/flow_record.txt is absent." in m.notes


def test_results_of_another_revision_are_left_out_and_said_so(tmp_path):
    m = fm.read_measured(make_tree(tmp_path, synth_rtl="other", pnr_rtl="other",
                                   tests_rtl="other"))
    assert m.values == []
    assert any("No area of lut256, fold14, pipe14: synthesis campaign common measured another "
               "revision" in n for n in m.notes)
    assert any("No post-route clock of lut256, fold14, pipe14: place-and-route campaign ladder "
               "measured another revision" in n for n in m.notes)
    by_path = {i.path: i for i in m.inputs}
    assert by_path[fm.PNR_ACHIEVED].describes == "campaign ladder: another revision"
    assert by_path[fm.SYNTH_SUMMARY].used_for == "nothing"


def test_unrecorded_rtl_counts_as_unknown_and_tracks_are_judged_separately(tmp_path):
    m = fm.read_measured(make_tree(tmp_path, synth_rtl=None, pnr_rtl="current"))
    assert {v.quantity for v in m.values} == {"postroute_period_ns", "latency_observed",
                                              "ii_observed"}
    assert any("No area of lut256, fold14, pipe14: synthesis campaign common has no RTL record "
               "in results/synth/rtl_sources.csv." == n for n in m.notes)


def test_absent_results_give_a_design_only_overview(tmp_path):
    tree = tmp_path / "repo"
    (tree / "rtl").mkdir(parents=True)
    (tree / "rtl" / "files.f").write_text("rtl/a.sv\n")
    (tree / "rtl" / "a.sv").write_text("module a; endmodule\n")
    m = fm.read_measured(tree)
    assert m.values == []
    assert all(i.sha256 == "" and i.describes == "absent" for i in m.inputs)
    assert "No areas: results/synth/synth_summary.csv is absent." in m.notes


def test_the_regression_counts_only_when_it_simulated_this_revision(tmp_path):
    m = fm.read_measured(make_tree(tmp_path / "a", tests_rtl="other"))
    assert m.get("fold14", "latency_observed") is None
    assert ("No observed latency and II of lut256, fold14, pipe14, rfold14, rpipe14: the RTL "
            "regression measured another revision of the RTL "
            "(results/tests/versions_vcs.json).") in m.notes
    m = fm.read_measured(make_tree(tmp_path / "b", tests_rtl=None))
    assert any("the RTL regression has no RTL record" in n for n in m.notes)


def test_an_observed_latency_other_than_the_design_is_drawn(tmp_path):
    m = fm.read_measured(make_tree(tmp_path, observed={"fold14": (19, 15)}))
    fig = fig_overview.draw_overview(m)
    try:
        assert check_layout(fig) == []
        texts = _texts(fig)
        assert "RTL simulation observed latency 19, II 15" in texts
        assert ("observed them for lut256, pipe14, rfold14, rpipe14 of "
                "lut256, fold14, pipe14, rfold14, rpipe14; a cell says where it observed others"
                ) in " ".join(texts.split())
    finally:
        plt.close(fig)


def test_a_breakdown_that_does_not_add_up_is_not_drawn(tmp_path):
    m = fm.read_measured(make_tree(tmp_path, breakdown_ok=False))
    assert m.get("fold14", "area_total_cell_um2") is not None
    assert m.get("fold14", "area_datapath_um2") is None
    assert any(n.startswith("No area breakdown of lut256") for n in m.notes)


def test_failing_stages_come_from_critical_paths_only_when_they_match(tmp_path):
    m = fm.read_measured(make_tree(tmp_path / "a", critical_fail="1.850"))
    assert m.get("pipe14", "failing_stages_at_first_fail") is None
    assert m.get("pipe14", "first_fail_below_ns").value == "1.900"
    assert any(n.startswith("No failing stages of lut256, fold14, pipe14, rfold14, rpipe14: no "
                            "achieved row in results/synth/critical_paths.csv at 2.000 ns with "
                            "first failing period 1.900 ns") for n in m.notes)
    tree = make_tree(tmp_path / "b")
    (tree / fm.SYNTH_CRITICAL).unlink()
    m = fm.read_measured(tree)
    assert ("No failing stages of lut256, fold14, pipe14, rfold14, rpipe14: "
            "results/synth/critical_paths.csv is absent.") in m.notes


def _limiter(stages: str, reg2reg: str, in2reg: str) -> fm.Measured:
    return fm.Measured(values=[fm.Value("x", q, v, "", "measured", "", "", "") for q, v in (
        ("failing_stages_at_first_fail", stages), ("reg2reg_slack_at_first_fail_ns", reg2reg),
        ("in2reg_slack_at_first_fail_ns", in2reg))])


@pytest.mark.parametrize("stages, reg2reg, in2reg, parts", [
    # Every failing stage, worst first, as critical_paths.csv lists them.
    ("mult:-0.019 lut_rom:-0.015 dp_sum:-0.008", "-0.019", "-0.015",
     [("multipliers", "-0.019"), ("θ → ROM read", "-0.015"), ("datapath sums", "-0.008")]),
    # The rotation registers alone: both path classes when both fail ...
    ("rot_rotation:-0.028", "-0.013", "-0.028",
     [("inputs → pre", "-0.028"), ("rotation chain", "-0.013")]),
    # ... including a violation below 0.5 ps, printed -0.000 ...
    ("rot_rotation:-0.015", "-0.000", "-0.015",
     [("inputs → pre", "-0.015"), ("rotation chain", "-0.000")]),
    # ... and only the failing one otherwise.
    ("rot_rotation:-0.020", "0.004", "-0.020", [("inputs → pre", "-0.020")]),
    ("rotation:-0.006", "-0.006", "0.300", [("rotation chain", "-0.006")]),
    # With another stage failing too, the class slacks cannot be attributed.
    ("rot_rotation:-0.024 rot_out:-0.003", "-0.024", "0.100",
     [("rotation registers", "-0.024"), ("output register", "-0.003")]),
])
def test_failing_parts(stages, reg2reg, in2reg, parts):
    assert fig_overview.failing_parts(_limiter(stages, reg2reg, in2reg), "x") == parts


def test_a_failing_register_path_is_never_dropped():
    """Whenever the register-to-register slack is negative (or -0.000) and the
    rotation registers are the only failing stage, the rotation chain is named."""
    for reg2reg in ("-0.000", "-0.001", "-0.013", "-0.050"):
        words = [w for w, _ in fig_overview.failing_parts(
            _limiter("rot_rotation:-0.050", reg2reg, "-0.020"), "x")]
        assert "rotation chain" in words, reg2reg


def test_every_stage_of_the_synthesis_track_has_words():
    import parse_reports
    assert {key for key, _, _ in parse_reports.STAGES} <= set(fig_overview.STAGE_WORDS)


def test_variation_of_another_revision_or_absent_is_left_out(tmp_path):
    m = fm.read_measured(make_tree(tmp_path / "a", variation=False))
    assert m.get("-", "variation_period_pct") is None
    assert any(n.startswith("No synthesis variation: results/synth/variation.csv is absent")
               for n in m.notes)
    tree = make_tree(tmp_path / "b")
    rtl_rows = list(csv.DictReader(open(tree / fm.SYNTH_RTL)))
    for r in rtl_rows:
        if r["campaign"] == "common" and r["file"] == "rtl/a.sv":
            r["sha256"] = "0" * 64
    _write_csv(tree / fm.SYNTH_RTL, rtl_rows)
    m = fm.read_measured(tree)
    assert m.get("-", "variation_period_pct") is None
    assert ("No synthesis variation: results/synth/variation.csv is derived from "
            "campaigns common, sweep, extension. Synthesis campaign common measured another "
            "revision of the RTL (results/synth/rtl_sources.csv).") in m.notes


def test_a_multiplier_area_outside_the_datapath_is_not_drawn(tmp_path):
    m = fm.read_measured(make_tree(tmp_path / "a", mult_area=12000))
    assert m.get("fold14", fm.MULT_COLUMN) is None
    assert m.get("fold14", "multiplier_share_pct") is None
    assert any(n.startswith("No multiplier area of fold14: area_dp_products_um2 12000.00 um^2 "
                            "does not lie within u_dp's 10000.00 um^2") for n in m.notes)
    m = fm.read_measured(make_tree(tmp_path / "b", mult_area=None))
    assert any(n == "No multiplier area of lut256: results/synth/synth_summary.csv has no "
               "area_dp_products_um2." for n in m.notes)
    fig = fig_area.draw_area(m)
    try:
        assert check_layout(fig) == []
        assert "multipliers 5" not in _texts(fig)
    finally:
        plt.close(fig)


def test_readme_findings_come_from_the_values(tmp_path):
    tree = make_tree(tmp_path / "repo")
    out = _records(tmp_path / "records", tree)
    text = " ".join(make_figures.write_readme(out, fm.read_measured(tree).notes)
                    .read_text().split())
    assert "## What the overview figures' numbers show" in text
    assert ("changes the area by -42.6 % folded (rfold14 against fold14) and +0.0 % pipelined "
            "(rpipe14 against pipe14)") in text
    assert "Over the 2 constraints at which all five close timing (2.000 to 3.000 ns)" in text
    assert ("pipe14 against fold14 +100.0 to +113.5 %") in text
    assert ("lut256 is smaller than fold14" not in text)          # the closest pair differs
    assert "fold14 at 1.900 ns: multipliers -0.010, datapath sums -0.002 ns" in text
    assert "rfold14 at 1.900 ns: inputs → pre -0.030, rotation chain -0.012 ns" in text
    assert "rpipe14 at 1.900 ns: inputs → pre -0.030, rotation chain -0.000 ns" in text
    assert "rfold14 mult" not in text and "rfold14 rot_rotation (in2reg)" in text
    assert "0.25 x period of input delay" in text and "0.75 of the period" in text
    assert "rfold14 closes at 1.500 ns" in text and "rpipe14 closes at 1.200 ns" in text
    assert "not a limit of the chain itself" in text
    assert "| u_dp | identical_rtl_area_spread_pct | % | 1.00 | 2.22 |" in text
    # Without any number, no findings section.
    m = fm.read_measured(make_tree(tmp_path / "other", synth_rtl="other", tests_rtl="other"))
    fm.write_records(m, out)
    assert "## What the overview figures' numbers show" not in make_figures.write_readme(
        out, m.notes).read_text()


def _records(out: Path, tree: Path) -> Path:
    """Every CSV file next to the figures, for a fixture tree."""
    out.mkdir()
    fm.write_records(fm.read_measured(tree), out)
    make_figures.write_csv(out / "figures.csv", make_figures.FIGURE_FIELDS,
                           make_figures.figure_rows([f.name for f in make_figures.FIGURES]))
    make_figures.write_csv(out / "register_bits.csv",
                           ("config", "arch") + make_figures.REGISTER_FIELDS,
                           make_figures.register_rows())
    return out


# --------------------------------------------------------------------------
# Drawing, layout, staleness, README, scrubbing
# --------------------------------------------------------------------------

def _texts(fig) -> str:
    return "\n".join(t.get_text() for t in fig.axes[0].texts)


def test_overview_draws_every_measured_number_and_passes_the_layout_check(tmp_path):
    m = fm.read_measured(make_tree(tmp_path))
    fig = fig_overview.draw_overview(m)
    try:
        assert make_figures.checked_at_both_resolutions(fig) == []
        texts = _texts(fig)
        flat = " ".join(texts.split())
        assert "area 14,100 µm² at 2.000 ns, clock 2.000 ns" in texts              # fold14
        # Both failing path classes of a rotator, the register one also at -0.000.
        assert "at 1.900 ns fail: inputs → pre −0.030, rotation chain −0.012 ns" in flat
        assert "at 1.900 ns fail: inputs → pre −0.030, rotation chain −0.000 ns" in flat
        assert "at 1.900 ns fail: multipliers −0.010, datapath sums −0.002 ns" in flat
        assert "data-input paths untimed: clock 1.500 ns" in texts
        assert "data-input paths untimed: clock 1.200 ns" in texts
        assert "input and output delay 0.25 × period (results/synth/flow_record.txt)" in flat
        assert "post-synthesis (test stage)" in flat
        assert "(0.75 of the period)" in flat
        assert ("Post-synthesis clocks 2.000 to 2.000 ns (0.00 %, 0 ladder steps of 0.100 ns). "
                "17 runs limited by the identical multiplier stage span as much (lut64 1.750 to "
                "fold6 1.850 ns") in flat
        assert "the clock does not separate the five" in flat
        assert "clock 2.500 ns post-route" in texts
        assert "33.3 M transforms/s = 1 / (2.000 ns × II 15)" in texts
        assert "observed them for all five (results/tests/summary_vcs.csv)" in flat
        # UNROLL moves no core into the other column (F10).
        assert "moves a core between" not in flat
        assert "a folded core's II becomes C+1 with C = ceil(N / U); a pipeline keeps II 1" in flat
        # The area chart is its own figure now.
        assert "Cell area by part" not in texts
    finally:
        plt.close(fig)


def test_area_figure_draws_the_bars_and_every_constraint(tmp_path):
    m = fm.read_measured(make_tree(tmp_path))
    fig = fig_area.draw_area(m)
    try:
        assert make_figures.checked_at_both_resolutions(fig) == []
        texts = _texts(fig)
        flat = " ".join(texts.split())
        assert "Cell area by part at the common clock constraint 2.000 ns" in texts
        assert "14,100 µm²   multipliers 49.6 %" in texts                       # fold14
        assert "17,100 µm²   multipliers 49.6 %" not in texts                   # no such row
        assert texts.count("2.000") >= 1 and "3.000" in texts
        assert "rfold14 / fold14: rotator, folded" in texts
        assert "−42.6" in texts and "+100.0" in texts
        assert "u_dp spread, identical RTL (%)" in texts
        assert ("Rotator instead of CORDIC coefficients + 4 multipliers: −44.0 to −42.6 % "
                "folded") in flat
        assert ("The closest pair at each constraint, against the area tie threshold (3.00 %, the "
                "widest spread of u_dp, identical RTL, over the met runs at one constraint; "
                "results/synth/variation.csv): 2.000 ns pipe14 against rpipe14 0.00 %, not "
                "resolved; 3.000 ns fold14 against lut256 4.17 %, resolved.") in flat
        assert "rfold N multiplies by a different constant X0[N]" in flat
        assert "(Design Compiler (V-test, test_library), post-synthesis (test stage)" not in flat
        assert "Cell area from Design Compiler (V-test, test_library), post-synthesis" in flat
    finally:
        plt.close(fig)


@pytest.mark.parametrize("variant", ["design-only", "other revision"])
def test_overview_without_numbers_says_why(tmp_path, variant):
    m = None if variant == "design-only" else fm.read_measured(
        make_tree(tmp_path, synth_rtl="other", pnr_rtl="other"))
    fig = fig_overview.draw_overview(m)
    area = fig_area.draw_area(m)
    try:
        assert check_layout(fig) == [] and check_layout(area) == []
        texts = _texts(fig)
        assert "µm²" not in texts and "ns post-route" not in texts
        assert "µm²)" not in _texts(area) and "1.900" not in _texts(area)
        assert "No measured area" in _texts(area)
        if m is not None:
            assert texts.count("area, clock: none for this RTL (notes below)") == 5
            assert "another revision" in texts
    finally:
        plt.close(fig)
        plt.close(area)


def test_folded_icons_read_post_from_the_rotation_register():
    """rtl/trig_cordic_folded.sv: coef = cordic_post(rot, ...); park_rot_folded:
    u <= rot_post(rot.x).  post is fed from a tap on the rotation register's
    output, in parallel with the step, and no wire runs from step to post."""
    for name in ("fold14", "rfold14"):
        fig, ax = schematic.sheet(20.0)
        try:
            b = fig_overview.engine_icon(ax, Config.from_name(name), 2.0, 10.0)
            segments = [((x0, y0), (x1, y1)) for ln in ax.lines
                        for (x0, y0), (x1, y1) in zip(ln.get_xydata()[:-1], ln.get_xydata()[1:])]
            rot, step, post = b["rot"], b["step"], b["post"]
            assert rot.r < b["tap_x"] < step.l and b["tap_x"] < post.l
            # post's input is the register output on the signal line (y = 10) ...
            assert any(np.allclose(sg, ((rot.r, 10.0), (post.l, 10.0))) for sg in segments), name
            # ... and the step's output goes back to the register, never to post.
            for ln in ax.lines:
                xy = ln.get_xydata()
                if np.allclose(xy[0], step.right()):
                    assert np.allclose(xy[-1], (rot.cx, rot.t)), name
                assert not np.allclose(xy[-1], post.left()) or xy[0][0] <= rot.r + 1e-9, name
        finally:
            plt.close(fig)


def test_alignment_and_valid_are_counted_apart_in_every_figure():
    """The register split of register_bits.csv (alignment_b, valid_b) is what the
    pipelined CORDIC, rotator and UNROLL figures print."""
    from fig_cores import draw_pipe_core
    from fig_rotators import draw_rot_pipe_core
    from fig_unroll import draw_unroll
    pipe, pipe2 = register_bits(Config.from_name("pipe14")), register_bits(
        Config.from_name("pipe14u2"))
    for draw, wanted in ((draw_pipe_core, [f"= {pipe['alignment_b']} b",
                                           f"= {pipe['valid_b']} b"]),
                         (draw_rot_pipe_core, [f"{pipe['alignment_b']} b alignment and "
                                               f"{pipe['valid_b']} b valid"]),
                         (draw_unroll, [f"{pipe['alignment_b']} b alignment (q, mode, x, y) + "
                                        f"{pipe['valid_b']} b valid",
                                        f"{pipe2['alignment_b']} b alignment (q, mode, x, y) + "
                                        f"{pipe2['valid_b']} b valid"])):
        fig = draw()
        try:
            flat = " ".join(_texts(fig).split())
            for w in wanted:
                assert w in flat, (draw.__name__, w)
            total = pipe["alignment_b"] + pipe["valid_b"]
            assert f"{total} b" not in flat, draw.__name__          # the old mixed count
        finally:
            plt.close(fig)


def test_rotator_pre_draws_the_bias_inside_the_constant_multiplication():
    """rtl/rot_common.sv rot_scale: v * X0[N] + 2^13 - v[15] in one 41-bit sum,
    then >>> 14; no separate rounding block after a finished product."""
    from fig_rotators import draw_rot_folded_core, draw_rot_pipe_core
    for draw in (draw_rot_folded_core, draw_rot_pipe_core):
        fig = draw()
        try:
            texts = _texts(fig)
            assert "x · X0[N] + 2$^{13}$ − x[15]" in texts and "y · X0[N] + 2$^{13}$ − y[15]" in texts
            assert "41 b, >>> 14 → Q3.22" in texts
            assert "rha(·, 14)" not in texts and "× X0[N]" not in texts.replace("each × X0[N]", "")
        finally:
            plt.close(fig)


def test_a_sheet_taller_than_a_page_fails_the_layout_check():
    limit = PAGE_HEIGHT_IN * 7.0 / PAGE_WIDTH_IN / schematic.UNIT_IN     # sheet units
    for height, fails in ((limit - 0.5, False), (limit + 0.5, True)):
        fig, ax = schematic.sheet(height)
        try:
            problems = check_layout(fig)
            assert any("more than a page" in p for p in problems) == fails, height
        finally:
            plt.close(fig)


def test_structural_figures_pass_the_layout_check_and_are_committed_current(tmp_path):
    """Every figure that depends only on the RTL contract renders without a
    layout problem and byte-identical to its committed SVG; the overview,
    which also reads results/synth and results/pnr, is left to make
    figures-check (a rerun of those tracks makes it stale by design)."""
    for figure in STRUCTURAL:
        fig = figure.draw()
        try:
            assert check_layout(fig) == [], figure.name
            out = tmp_path / f"{figure.name}.svg"
            fig.savefig(out, format="svg", metadata=make_figures.SVG_METADATA)
            assert out.read_bytes() == (FIG_DIR / f"{figure.name}.svg").read_bytes(), figure.name
        finally:
            plt.close(fig)


def test_check_detects_stale_missing_and_orphaned_files(tmp_path, monkeypatch):
    figures = tuple(f for f in make_figures.FIGURES if f.name == "architectures_overview")
    monkeypatch.setattr(make_figures, "FIGURES", figures)
    tree = make_tree(tmp_path / "repo")
    out, good = tmp_path / "figures", tmp_path / "good"
    make_figures.write_all(out, png=True, root=tree)
    shutil.copytree(out, good)
    assert make_figures.check(out, root=tree) == 0

    def restore():
        shutil.rmtree(out)
        shutil.copytree(good, out)

    # The synthesis track's results change: the overview and its records are stale.
    summary = tree / fm.SYNTH_SUMMARY
    original = summary.read_bytes()
    summary.write_bytes(original.replace(b"14100.00", b"14200.00"))
    assert make_figures.check(out, root=tree) == 1
    summary.write_bytes(original)
    (out / "README.md").write_text((out / "README.md").read_text() + "edited by hand\n")
    assert make_figures.check(out, root=tree) == 1
    restore()
    (out / "architectures_overview.svg").unlink()
    assert make_figures.check(out, root=tree) == 1
    restore()
    (out / "old_figure.svg").write_text("<svg/>")
    assert make_figures.check(out, root=tree) == 1
    restore()
    # A PNG that is not the one drawn: another figure's, or one changed pixel.
    from PIL import Image
    png = out / "architectures_overview.png"
    fig = STRUCTURAL[0].draw()
    fig.savefig(png, format="png", dpi=make_figures.PNG_DPI)
    plt.close(fig)
    assert make_figures.check(out, root=tree) == 1
    restore()
    img = Image.open(png)
    img.putpixel((10, 10), (0, 0, 0, 255))
    img.save(png)
    assert make_figures.check(out, root=tree) == 1
    restore()
    # The same pixels encoded differently are up to date.
    Image.open(good / png.name).save(png, compress_level=1)
    assert png.read_bytes() != (good / png.name).read_bytes()
    assert make_figures.check(out, root=tree) == 0


def _readme_table(text: str, header_start: str) -> list[list[str]]:
    lines = text.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith(header_start))
    rows = []
    for ln in lines[start + 2:]:
        if not ln.startswith("|"):
            break
        rows.append([c.strip() for c in ln.strip("|").split("|")])
    return rows


def test_committed_readme_tables_are_the_csv_files():
    readme = (FIG_DIR / "README.md").read_text()
    with open(FIG_DIR / "area_constraints.csv", newline="") as f:
        constraints = list(csv.DictReader(f))
    periods = list(dict.fromkeys(r["period_constraint_ns"] for r in constraints))
    at = {(r["config"], r["quantity"]): {} for r in constraints}
    for r in constraints:
        at[(r["config"], r["quantity"])][r["period_constraint_ns"]] = r["value"]
    table = _readme_table(readme, "| Configuration | Quantity | Unit |")
    assert [row[:2] for row in table] == [list(k) for k in at]
    assert [row[3:] for row in table] == [[at[k].get(p, "-") for p in periods] for k in at]
    with open(FIG_DIR / "register_bits.csv", newline="") as f:
        bits = list(csv.DictReader(f))
    table = _readme_table(readme, "| Configuration | state |")
    assert table == [[r["config"], r["state_b"], r["result_b"], r["alignment_b"], r["control_b"],
                      r["valid_b"], r["datapath_b"], r["total_b"]] for r in bits]
    with open(FIG_DIR / "overview_inputs.csv", newline="") as f:
        inputs = list(csv.DictReader(f))
    table = _readme_table(readme, "| File | SHA-256")
    assert [(r[0].strip("`"), r[1]) for r in table] == [(i["file"], i["sha256"][:16] or "-")
                                                        for i in inputs]
    with open(FIG_DIR / "figures.csv", newline="") as f:
        names = [r["figure"] for r in csv.DictReader(f)]
    assert names == [f.name for f in make_figures.FIGURES]
    assert [r[0].strip("`") for r in _readme_table(readme, "| Figure |")] == names


def test_generated_text_names_no_site_path_host_or_user(tmp_path):
    tree = make_tree(tmp_path / "repo")
    out = tmp_path / "records"
    out.mkdir()
    m = fm.read_measured(tree)
    fm.write_records(m, out)
    make_figures.write_csv(out / "figures.csv", make_figures.FIGURE_FIELDS,
                           make_figures.figure_rows([f.name for f in make_figures.FIGURES]))
    make_figures.write_csv(out / "register_bits.csv",
                           ("config", "arch") + make_figures.REGISTER_FIELDS,
                           make_figures.register_rows())
    make_figures.write_readme(out, m.notes)
    host, user = socket.gethostname().split(".")[0], getpass.getuser()
    # The checkout's top-level mount and the home directory, as found at run
    # time: the site's names are never written into this file.
    mount, home = "/" + ROOT.resolve().parts[1], str(Path.home())
    identity = re.compile(rf"(\b{re.escape(host)}\b|\b{re.escape(user)}\b|{re.escape(mount)}/|"
                          rf"{re.escape(home)}|/home/|/tmp/|"
                          rf"{re.escape(str(ROOT))}|{re.escape(str(tmp_path))})")
    for path in [*out.iterdir(), *(FIG_DIR / n for n in ("README.md", "figures.csv",
                                                       "register_bits.csv", "overview_inputs.csv",
                                                       "overview_values.csv",
                                                       "area_constraints.csv"))]:
        match = identity.search(path.read_text())
        assert match is None, f"{path.name} names {match.group(0)!r}"


def test_manifest_holds_the_drawn_configurations():
    names = {e.config.name for e in load_manifest()}
    assert set(OVERVIEW) | {"fold14u2", "pipe14u2"} <= names


def test_a_post_route_clock_is_drawn_with_its_tool_noise_range(tmp_path):
    """results/pnr quotes each achieved period with the periods its measured
    tool noise does not separate (achieved_range_ns); the overview draws both."""
    tree = make_tree(tmp_path)
    rows = list(csv.DictReader(open(tree / fm.PNR_ACHIEVED)))
    rows[0]["achieved_range_ns"], rows[0]["achieved_range_why"] = "2.400..2.500", "fails 2.400 ns by 9.0 ps"
    rows[1]["achieved_range_ns"], rows[1]["achieved_range_why"] = "2.500..2.500", ""
    _write_csv(tree / fm.PNR_ACHIEVED, rows)
    m = fm.read_measured(tree)
    assert m.get(rows[0]["config"], "postroute_period_range_ns").value == "2.400..2.500"
    first = Config.from_name(rows[0]["config"])
    second = Config.from_name(rows[1]["config"])
    assert "clock 2.500 ns post-route (2.4–2.5 within tool noise)" in fig_overview.measured_lines(first, m)
    assert "clock 2.500 ns post-route" in fig_overview.measured_lines(second, m)


def test_only_inputs_of_another_or_unrecorded_revision_are_called_stale():
    """The README's 'another revision' sentence lists the inputs that describe
    another or an unrecorded revision; the synthesis flow record describes no
    revision and is not one of them (it used to trigger the sentence)."""
    import fig_readme
    rows = [{"file": "rtl digest", "sha256": "a", "describes": fm.CURRENT},
            {"file": "results/synth/flow_record.txt", "sha256": "b",
             "describes": "the synthesis flow of every campaign"},
            {"file": "results/synth/synth_summary.csv", "sha256": "c",
             "describes": f"campaign common: {fm.CURRENT}; campaign sweep: {fm.OTHER}"},
            {"file": "results/tests/summary_vcs.csv", "sha256": "d",
             "describes": f"regression (vcs): {fm.UNRECORDED}"},
            {"file": "results/pnr/achieved_clock.csv", "sha256": "", "describes": fm.ABSENT}]
    assert fig_readme.other_revision_inputs(rows) == ["results/synth/synth_summary.csv",
                                                       "results/tests/summary_vcs.csv"]
    committed = list(csv.DictReader(open(FIG_DIR / "overview_inputs.csv")))
    readme = (FIG_DIR / "README.md").read_text()
    stale = fig_readme.other_revision_inputs(committed)
    assert ("describe another revision of the RTL" in readme) == bool(stale)


def test_readme_states_the_post_route_clocks_it_draws(tmp_path):
    """When the overview draws post-route clocks, 'What the overview figures'
    numbers show' quotes them with their tool-noise ranges, and its Limits
    bullet no longer says that no number is after layout."""
    import fig_readme
    tree = make_tree(tmp_path)
    rows = list(csv.DictReader(open(tree / fm.PNR_ACHIEVED)))
    rows = [{**r, "achieved_range_ns": "2.400..2.500", "achieved_range_why": "fails 2.400 ns by 9.0 ps",
             "impl_margin_ns": "0.050", "tool_noise_setup_ns": "0.0154"} for r in rows]
    rows += [{**rows[0], "config": n, "achieved_range_ns": "2.500..2.500"} for n in OVERVIEW[3:]]
    _write_csv(tree / fm.PNR_ACHIEVED, rows)
    m = fm.read_measured(tree)
    values = [{"config": v.config, "quantity": v.quantity, "value": v.value, "unit": v.unit,
               "kind": v.kind, "conditions": v.conditions, "source": v.source, "row": v.row}
              for v in m.values]
    text = "\n".join(fig_readme._overview_findings(values, []))
    assert "**Post-route clock.**" in text and "2.400 to 2.500 within tool noise" in text
    assert "setup margin of 0.050 ns" in text and "15.4 ps" in text
    assert "no post-route number is drawn" not in text
    committed = (FIG_DIR / "README.md").read_text()
    if any(r["quantity"] == "postroute_period_ns"
           for r in csv.DictReader(open(FIG_DIR / "overview_values.csv"))):
        assert "**Post-route clock.**" in committed and "not after layout; no post-route" not in committed
