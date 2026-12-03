"""Robot demonstration: the report step and the five-core comparison.

The trace CSV round trip, the replay of recorded transactions on the integer
model, the closed- and open-loop comparison of cores, the reading of
results/synth with its RTL-revision rule, the report rebuilt from a recorded
simulation without simulating, and the absence of site information in its
outputs.  Everything runs on the float model or ModelPark and needs no
simulator, except the two tests marked ``rtl``, which put the rotator cores'
RTL in the loop.
"""
from __future__ import annotations

import getpass
import json
import math
import re
import shutil
import socket
import subprocess
import warnings
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from parkfx import Config, park_int
from robot import checks, compare, render, report, run_demo, synth_inputs
from robot.backends import FloatPark, ZeroVoltageFault, make_backend
from robot.loop import run_closed_loop
from robot.params import REPO_ROOT, load_params
from robot.render import GIF_LIMIT_BYTES, animation_caption, render_animation, render_cores
from robot.trace import CODE_COLUMNS, COLUMNS, Trace, load_csv

PARAMS = load_params()
DRIVE = PARAMS.drive
ROTATORS = ("rfold14", "rpipe14")
CORES = tuple(dict.fromkeys((*PARAMS.default_configs, *ROTATORS)))
SHORT_S = 0.3          # the lift starts at 0.2 s: the last 0.1 s carries nonzero transforms


def model_run(config: str, duration_s: float = SHORT_S) -> Trace:
    backend = make_backend("model", config, DRIVE.current_base_a, DRIVE.voltage_base_v)
    return run_closed_loop(PARAMS, backend, f"{config}_model", duration_s)


@pytest.fixture(scope="module")
def short_runs() -> dict[str, Trace]:
    return {c: model_run(c) for c in CORES}


def altered(trace: Trace, column: str, tick: int, delta) -> Trace:
    data = {k: v.copy() for k, v in trace.data.items()}
    data[column][tick] += delta
    return Trace(trace.run, trace.config, trace.backend, data, trace.seq_source)


# --------------------------------------------------------------------------
# Trace CSV: transaction words and the loader
# --------------------------------------------------------------------------

def test_code_columns_follow_the_existing_columns():
    """The eight word columns are appended after the text columns, so every
    column of an earlier trace keeps its position."""
    assert COLUMNS[-len(CODE_COLUMNS):] == CODE_COLUMNS
    assert COLUMNS[:COLUMNS.index("backend") + 1][-2:] == ("config", "backend")
    assert len(CODE_COLUMNS) == 8


@pytest.mark.parametrize("config", CORES)
def test_trace_csv_round_trip(tmp_path, short_runs, config):
    trace = short_runs[config]
    path = tmp_path / "t.csv"
    sha = trace.write_csv(path)
    loaded = load_csv(path, trace.run, trace.seq_source)
    assert (loaded.config, loaded.backend) == (config, "model")
    assert report.sha256_text(loaded.to_csv()) == sha
    for name in ("theta_rad", "theta_ref_rad", "iq_true_a", *CODE_COLUMNS, "theta_code", "fwd_accept_cycle"):
        assert np.array_equal(loaded[name], trace[name]), name
    assert checks.tracking_metrics(loaded) == checks.tracking_metrics(trace)


def test_float_trace_round_trip(tmp_path):
    trace = run_closed_loop(PARAMS, FloatPark(), "float", 0.05)
    path = tmp_path / "f.csv"
    sha = trace.write_csv(path)
    loaded = load_csv(path, "float")
    assert not loaded.has_transactions and report.sha256_text(loaded.to_csv()) == sha


def test_loader_rejects_foreign_files(tmp_path, short_runs):
    trace = short_runs["lut256"]
    text = trace.to_csv()
    bad_header = tmp_path / "h.csv"
    bad_header.write_text(text.replace("fwd_u_code", "fwd_u", 1))
    with pytest.raises(ValueError, match="columns differ"):
        load_csv(bad_header, "x")
    lines = text.splitlines()
    lines[5] = lines[5].replace(",lut256,", ",fold14,")
    mixed = tmp_path / "m.csv"
    mixed.write_text("\n".join(lines) + "\n")
    with pytest.raises(ValueError, match="column config holds 2 values"):
        load_csv(mixed, "x")


# --------------------------------------------------------------------------
# Comparisons
# --------------------------------------------------------------------------

@pytest.mark.parametrize("config", CORES)
def test_recorded_transactions_replay_on_the_model(short_runs, config):
    result = compare.replay_against_model(short_runs[config], DRIVE)
    assert result["passed"] and result["mismatches"] == 0
    assert result["transactions"] == 2 * len(short_runs[config])


def test_replay_detects_a_wrong_word_and_a_wrong_returned_value(short_runs):
    trace = short_runs["rfold14"]
    tick = len(trace) - 10
    result = compare.replay_against_model(altered(trace, "inv_v_code", tick, 1), DRIVE)
    assert not result["passed"] and result["mismatches"] == 1
    assert result["first_mismatch"] == {"tick": tick, "direction": "inv"}
    shifted = altered(trace, "iq_fb_a", tick, DRIVE.current_base_a / 2 ** 14)
    result = compare.replay_against_model(shifted, DRIVE)
    assert result["mismatches"] == 0 and not result["returned_columns_are_decoded_words"]


def test_replay_of_a_fault_run_ignores_the_zeroed_voltages():
    with ZeroVoltageFault(make_backend("model", "rfold14", DRIVE.current_base_a, DRIVE.voltage_base_v)) as b:
        trace = run_closed_loop(PARAMS, b, "fault", SHORT_S)
    assert not trace["valpha_v"].any()
    assert not compare.replay_against_model(trace, DRIVE)["passed"]       # zeros are not the core's words
    assert compare.replay_against_model(trace, DRIVE, outputs_reach_plant=False)["passed"]


def test_open_loop_difference_counts_lsb_against_park_int(short_runs):
    trace = short_runs["fold14"]
    result = compare.open_loop_difference(trace, "rfold14", DRIVE)
    cfg = Config.from_name("rfold14")
    expected = {"fwd": [], "inv": []}
    for k in range(len(trace)):
        for d, mode in (("fwd", 0), ("inv", 1)):
            u, v = park_int(cfg, mode, int(trace["theta_code"][k]), int(trace[f"{d}_x_code"][k]),
                            int(trace[f"{d}_y_code"][k]))[:2]
            expected[d].append(max(abs(u - trace[f"{d}_u_code"][k]), abs(v - trace[f"{d}_v_code"][k])))
    for d in ("fwd", "inv"):
        assert result[d]["max_lsb"] == max(expected[d])
        assert result[d]["differing"] == sum(e > 0 for e in expected[d])
        assert sum(result[d]["count_by_lsb"].values()) == len(trace)
    assert result["fwd"]["lsb_si"] == DRIVE.current_base_a / 2 ** 14
    assert compare.open_loop_difference(trace, "pipe14", DRIVE)["fwd"]["differing"] == 0
    # Per distinct input (phase code and input pair, each once) and zero inputs.
    for d in ("fwd", "inv"):
        by_input = {}
        for k in range(len(trace)):
            key = (int(trace["theta_code"][k]), int(trace[f"{d}_x_code"][k]), int(trace[f"{d}_y_code"][k]))
            by_input.setdefault(key, expected[d][k])
        zero = sum(1 for k in range(len(trace)) if trace[f"{d}_x_code"][k] == 0 == trace[f"{d}_y_code"][k])
        assert result[d]["distinct_inputs"] == len(by_input)
        assert result[d]["distinct_differing"] == sum(e > 0 for e in by_input.values())
        assert result[d]["distinct_differing_pct"] == pytest.approx(
            100.0 * result[d]["distinct_differing"] / len(by_input))
        assert result[d]["zero_input"] == zero > 0       # the link rests for the first 0.2 s
    peaks = compare.input_peak_codes(trace)
    assert peaks["fwd"] == max(abs(int(v)) for c in ("fwd_x_code", "fwd_y_code") for v in trace[c])
    assert peaks["inv"] == max(abs(int(v)) for c in ("inv_x_code", "inv_y_code") for v in trace[c])


def test_what_a_run_exercises(short_runs):
    trace = short_runs["rfold14"]
    seen = report._exercised(trace)
    assert seen["phase_codes_distinct"] == len(set(trace["theta_code"].tolist())) > 1
    assert seen["ticks_nonzero_forward_input"] == sum(
        1 for x, y in zip(trace["fwd_x_code"], trace["fwd_y_code"]) if x or y)
    assert seen["ticks"] == len(trace)


def test_closed_loop_difference(short_runs):
    a = short_runs["fold14"]
    same = compare.closed_loop_difference(a, short_runs["pipe14"])
    assert same["value_columns_identical"] and same["first_tick_words_differ"] is None
    assert same["theta_peak_deg"] == 0.0
    # Equal latency and two dependent transactions per tick: the cycle stamps
    # are identical too, so the trace cannot tell the folded from the pipelined core.
    assert same["schedule_columns_identical"]
    late = compare.closed_loop_difference(a, altered(short_runs["pipe14"], "inv_output_cycle", 3, 1))
    assert late["value_columns_identical"] and not late["schedule_columns_identical"]
    tick = len(a) - 5
    moved = compare.closed_loop_difference(a, altered(a, "theta_rad", tick, 1e-9))
    assert not moved["value_columns_identical"] and moved["first_tick_theta_differs"] == tick
    assert moved["first_tick_words_differ"] is None
    assert moved["theta_peak_deg"] == pytest.approx(math.degrees(1e-9))
    word = compare.closed_loop_difference(a, altered(a, "fwd_u_code", tick - 1, 1))
    assert word["first_tick_words_differ"] == tick - 1 and word["ticks_words_differ"] == 1


@pytest.mark.parametrize("config", ROTATORS)
def test_rotator_model_runs_follow_the_loop_checks(config):
    """The rotators in the full loop on the integer model: within the deviation
    limits, two dependent transactions per tick of C + 2 cycles each."""
    trace = model_run(config, PARAMS.trajectory.duration_s)
    reference = run_closed_loop(PARAMS, FloatPark(), "float")
    dev = checks.deviation_from(trace, reference)
    assert dev["theta_peak_deg"] <= math.degrees(PARAMS.criteria.model_theta_peak_rad)
    assert dev["iq_peak_a"] <= PARAMS.criteria.model_iq_peak_a
    assert checks.check_follows_command(PARAMS, trace)["passed"]
    assert checks.check_transactions(trace)["passed"]
    assert (checks.cycles_per_tick(trace) == 2 * Config.from_name(config).latency).all()


# --------------------------------------------------------------------------
# results/synth: hashes, revisions, default build
# --------------------------------------------------------------------------

SUMMARY = """config,campaign,period_constraint_ns,freq_constraint_mhz,met,hold_coef,area_total_cell_um2
fold14,common,1.900,526.3,yes,1,19000.5
fold14,common,1.800,555.6,yes,1,19100.0
fold14,ablation,1.700,588.2,yes,0,18500.0
fold14,old,1.600,625.0,yes,1,15000.0
pipe14,old,1.900,526.3,yes,,36000.0
"""


@pytest.fixture
def synth_root(tmp_path) -> tuple[Path, dict[str, str]]:
    """A repository with two RTL files and a results/synth of campaigns of
    that RTL (common, ablation) and of another revision (old)."""
    (tmp_path / "rtl").mkdir()
    (tmp_path / "rtl" / "a.sv").write_text("module a; endmodule\n")
    (tmp_path / "rtl" / "files.f").write_text("rtl/a.sv\n")
    rtl = synth_inputs.rtl_hashes(tmp_path)
    synth = tmp_path / "results" / "synth"
    synth.mkdir(parents=True)
    rows = ["campaign,file,sha256"]
    for campaign in ("common", "ablation"):
        rows += [f"{campaign},{f},{h}" for f, h in rtl.items()]
    rows += [f"old,{f},{'0' * 64}" for f in rtl]
    (synth / "rtl_sources.csv").write_text("\n".join(rows) + "\n")
    (synth / "synth_summary.csv").write_text(SUMMARY)
    (synth / "campaigns.csv").write_text("campaign,common_period_ns\nsweep,\ncommon,1.900\n")
    return tmp_path, rtl


def test_achieved_clock_uses_only_rows_of_the_simulated_rtl_and_default_build(synth_root):
    root, rtl = synth_root
    achieved = next(c for c in PARAMS.clocks if c.kind == "achieved")
    fold = checks.resolve_clock(achieved, "fold14", root=root, rtl=rtl)
    # 625 MHz is another revision, 588.2 MHz the HOLD_COEF = 0 ablation.
    assert fold["available"] and fold["frequency_hz"] == pytest.approx(555.6e6)
    assert fold["campaigns"] == ["common"]
    assert fold["source_sha256"] == synth_inputs.sha256_file(root / "results/synth/synth_summary.csv")
    pipe = checks.resolve_clock(achieved, "pipe14", root=root, rtl=rtl)
    assert not pipe["available"] and "another RTL revision" in pipe["reason"]
    # Without simulated RTL hashes there is no revision rule (the earlier behaviour).
    assert checks.resolve_clock(achieved, "fold14", root=root)["frequency_hz"] == pytest.approx(625e6)
    (root / "results/synth/rtl_sources.csv").unlink()
    blind = checks.resolve_clock(achieved, "fold14", root=root, rtl=rtl)
    assert not blind["available"] and "cannot tell which RTL" in blind["reason"]


def test_area_at_the_common_period(synth_root):
    root, rtl = synth_root
    area = synth_inputs.area_at_common_period("fold14", rtl, root)
    assert area["available"] and area["area_um2"] == 19000.5 and area["period_ns"] == "1.900"
    other = synth_inputs.area_at_common_period("pipe14", rtl, root)
    assert not other["available"] and "another RTL revision" in other["reason"]
    assert "no run of 'lut256'" in synth_inputs.area_at_common_period("lut256", rtl, root)["reason"]
    status = synth_inputs.revision_status(rtl, root)
    assert {c: s["same_rtl"] for c, s in status["campaigns"].items()} == {
        "ablation": True, "common": True, "old": False}
    assert synth_inputs.file_record(root)["results/synth/synth_summary.csv"] is not None


def test_rows_with_untimed_inputs_are_not_the_default_build(synth_root):
    """The inputs ablation (every input path false) closes faster; it is
    another constraint set and never the demo's clock or area."""
    root, rtl = synth_root
    summary = root / "results/synth/synth_summary.csv"
    lines = summary.read_text().splitlines()
    lines[0] += ",constrain_inputs"
    lines[1:] = [line + ",1" for line in lines[1:]]
    lines += ["fold14,common,1.500,666.7,yes,1,9000.0,0", "fold14,common,1.900,526.3,yes,1,8000.0,0"]
    summary.write_text("\n".join(lines) + "\n")
    achieved = next(c for c in PARAMS.clocks if c.kind == "achieved")
    fold = checks.resolve_clock(achieved, "fold14", root=root, rtl=rtl)
    assert fold["frequency_hz"] == pytest.approx(555.6e6) and fold["period_ns"] == 1.8
    assert synth_inputs.area_at_common_period("fold14", rtl, root)["area_um2"] == 19000.5
    assert not synth_inputs.default_build({"config": "x", "hold_coef": "1", "constrain_inputs": "0"})
    assert synth_inputs.default_build({"config": "x"})


def test_budget_uses_the_synthesised_period_not_the_rounded_frequency(synth_root):
    root, rtl = synth_root
    achieved = next(c for c in PARAMS.clocks if c.kind == "achieved")
    params = replace(PARAMS, clocks=(achieved,))
    trace = model_run("fold14", 0.01)
    clock = checks.budget_metrics(params, trace, root=root, rtl=rtl)["clocks"][0]
    assert clock["period_ns"] == 1.8 and clock["frequency_hz"] == pytest.approx(555.6e6)
    # 36 cycles x 1.800 ns, not 36 / 555.6 MHz = 64.7948 ns.
    assert 1e9 * clock["transform_time_per_tick_max_s"] == pytest.approx(64.8, abs=1e-9)
    assert clock["budget_cycles"] == pytest.approx(1e-4 / 1.8e-9)
    assert clock["missed_ticks"] == 0


DERIVED = {
    "achieved_clock.csv": ("config,achieved_period_ns,first_fail_below_ns,bracket_pct,campaign,stage\n"
                           "fold14,1.800,1.750,2.8,common,post-synthesis test stage\n"),
    "achieved_clock_extension.csv": ("config,achieved_period_ns,first_fail_below_ns,bracket_pct,campaign,stage\n"
                                     "rfold14,1.850,1.800,2.7,extension,post-synthesis test stage\n"),
    "critical_paths.csv": ("config,clock,limiting_class_at_first_fail,limiting_stage_at_first_fail,"
                           "failing_stages_at_first_fail,reg2reg_slack_at_first_fail_ns,"
                           "in2reg_slack_at_first_fail_ns\n"
                           "fold14,common,,,,,\n"
                           "fold14,achieved,reg2reg,mult,mult:-0.002,-0.002,0.753\n"
                           "rfold14,achieved,in2reg,rot_rotation,rot_rotation:-0.028,-0.013,-0.028\n"),
    "inputs_ablation.csv": "config,achieved_period_inputs_false_ns,limiting_class_inputs_false\nrfold14,1.550,reg2reg\n",
    "variation.csv": ("quantity,set,min,max,threshold_pct,sets_threshold\n"
                      "area_um2,a,100.00,101.00,3.383,\narea_um2,b,9089.97,9397.48,3.383,yes\n"
                      "period_ns,c,1.750,1.850,5.714,yes\n"),
    "area_common.csv": "config,area_total_cell_um2\nfold14,19000.50\n",
}


@pytest.fixture
def derived_root(synth_root):
    """synth_root with the synthesis track's derived tables, every campaign of
    the simulated RTL."""
    root, rtl = synth_root
    synth = root / "results" / "synth"
    rows = ["campaign,file,sha256"] + [f"{c},{f},{h}" for c in ("common", "extension") for f, h in rtl.items()]
    (synth / "rtl_sources.csv").write_text("\n".join(rows) + "\n")
    for name, text in DERIVED.items():
        (synth / name).write_text(text)
    return root, rtl


def test_clock_limit_and_thresholds_from_the_derived_tables(derived_root):
    root, rtl = derived_root
    rot = synth_inputs.clock_limit("rfold14", rtl, root)
    assert rot["available"] and rot["achieved_period_ns"] == 1.85 and rot["first_fail_below_ns"] == 1.8
    assert rot["limiting_class_at_first_fail"] == "in2reg"
    assert (rot["reg2reg_slack_at_first_fail_ns"], rot["in2reg_slack_at_first_fail_ns"]) == (-0.013, -0.028)
    assert rot["achieved_period_inputs_false_ns"] == 1.55 and rot["achieved_campaign"] == "extension"
    fold = synth_inputs.clock_limit("fold14", rtl, root)
    assert fold["limiting_stage_at_first_fail"] == "mult" and "achieved_period_inputs_false_ns" not in fold
    assert "no row for 'lut256'" in synth_inputs.clock_limit("lut256", rtl, root)["reason"]
    assert synth_inputs.variation_thresholds(rtl, root) == {
        "period_pct": 5.714, "area_pct": 3.383, "period_set": ["1.750", "1.850"],
        "area_set": ["9089.97", "9397.48"]}
    # The set's own ends are within its threshold, compared exactly.
    assert synth_inputs.within_variation("1.850", "1.750", ["1.750", "1.850"])
    assert not synth_inputs.within_variation("1.860", "1.750", ["1.750", "1.850"])
    record = synth_inputs.file_record(root)
    assert record["results/synth/critical_paths.csv"] and record["results/synth/variation.csv"]


def test_derived_tables_are_not_used_when_a_campaign_is_of_another_revision(derived_root):
    """They mix campaigns without naming each row's, so one stale campaign
    excludes all of them."""
    root, rtl = derived_root
    sources = root / "results/synth/rtl_sources.csv"
    sources.write_text(sources.read_text() + "".join(f"old,{f},{'0' * 64}\n" for f in rtl))
    limit = synth_inputs.clock_limit("rfold14", rtl, root)
    assert not limit["available"] and "another RTL revision (old)" in limit["reason"]
    assert synth_inputs.variation_thresholds(rtl, root) == {"period_pct": None, "area_pct": None}
    assert synth_inputs.agreement("fold14", 1.8, 19000.5, rtl, root)["passed"] is None
    assert synth_inputs.derived_tables_usable(None, root)


def test_agreement_with_the_synthesis_tables(derived_root):
    root, rtl = derived_root
    same = synth_inputs.agreement("fold14", 1.8, 19000.5, rtl, root)
    assert same["passed"] is True
    assert same["compared"]["area_common_um2"] == {
        "robot": 19000.5, "synthesis": 19000.5, "table": "results/synth/area_common.csv", "equal": True}
    assert synth_inputs.agreement("fold14", 1.75, 19000.5, rtl, root)["passed"] is False
    assert synth_inputs.agreement("fold14", 1.8, 19100.0, rtl, root)["passed"] is False
    # rfold14 has no area_common row here: only the period is compared.
    partial = synth_inputs.agreement("rfold14", 1.85, None, rtl, root)
    assert partial["passed"] is True and partial["compared"]["area_common_um2"]["equal"] is None
    assert synth_inputs.agreement("lut256", None, None, rtl, root)["passed"] is None


def test_synthesis_numbers_are_written_as_read(derived_root, tmp_path):
    """cores.csv carries the text results/synth wrote: a slack of -0.000 (a
    violation below 0.5 ps) must not become -0.0, which most readers take for
    zero, and 1.850 must not become 1.85."""
    root, rtl = derived_root
    synth = root / "results" / "synth"
    with open(synth / "achieved_clock_extension.csv", "a") as f:
        f.write("rpipe14,1.850,1.800,2.7,extension,post-synthesis test stage\n")
    with open(synth / "critical_paths.csv", "a") as f:
        f.write("rpipe14,achieved,in2reg,rot_rotation,rot_rotation:-0.015,-0.000,-0.015\n")
    limit = synth_inputs.clock_limit("rpipe14", rtl, root)
    slack = limit["reg2reg_slack_at_first_fail_ns"]
    assert slack == 0.0 and math.copysign(1.0, slack) < 0      # computes as the float it is
    area = synth_inputs.area_at_common_period("fold14", rtl, root)["area_um2"]
    achieved = next(c for c in PARAMS.clocks if c.kind == "achieved")
    period = checks.resolve_clock(achieved, "fold14", root=root, rtl=rtl)["period_ns"]
    row = {"config": "rpipe14", "reg2reg_slack_at_first_fail_ns": slack,
           "clock_achieved_period_ns": limit["achieved_period_ns"], "area_um2": area,
           "clock_first_fail_below_ns": period, "tracking_rmse_deg": 0.16391234}
    report.write_csv(tmp_path / "c.csv", [row])
    written = report.read_csv_rows(tmp_path / "c.csv")[0]
    assert written == {"config": "rpipe14", "reg2reg_slack_at_first_fail_ns": "-0.000",
                       "clock_achieved_period_ns": "1.850", "area_um2": "19000.5",
                       "clock_first_fail_below_ns": "1.800", "tracking_rmse_deg": "0.163912"}
    # Plain floats in those columns (not read from results/synth): shortest exact form.
    assert report._csv_cell(17568.47, exact=True) == "17568.47"
    assert report._csv_cell(17568.47) == "17568.5"
    assert {"area_um2", "clock_achieved_period_ns"} <= report.EXACT_COLUMNS


# --------------------------------------------------------------------------
# Report step on a recorded (shortened) simulation
# --------------------------------------------------------------------------

def _short_params(_path=None):
    params = load_params()
    return replace(params, trajectory=replace(params.trajectory, duration_s=SHORT_S))


@pytest.fixture(scope="module")
def recorded(tmp_path_factory) -> Path:
    """A model-backend simulation of two cores (shortened trajectory, full
    fault run), as robot.run_demo records it, without rendering."""
    out = tmp_path_factory.mktemp("robot")
    mp = pytest.MonkeyPatch()
    mp.setattr(run_demo, "load_params", _short_params)
    mp.setattr(report, "load_params", _short_params)
    try:
        with warnings.catch_warnings():
            # The tuning record's hold-window statistics are empty on the shortened trajectory.
            warnings.simplefilter("ignore", RuntimeWarning)
            status = run_demo.main(["--configs", "fold14", "rfold14", "--animate", "rfold14",
                                    "--out", str(out), "--no-render"])
    finally:
        mp.undo()
    assert status == 0
    return out


REPORT_TEXT = ("metrics.json", "metrics.md", "cores.csv", "core_pairs.csv", "README.md")


def test_report_regenerates_from_the_record_alone(recorded, monkeypatch):
    before = {name: (recorded / name).read_bytes() for name in REPORT_TEXT}
    monkeypatch.setattr(report, "load_params", _short_params)

    def no_simulation(*_args, **_kwargs):
        raise AssertionError("the report step ran the loop")
    monkeypatch.setattr("robot.loop.ClosedLoop.tick", no_simulation)
    monkeypatch.setattr("robot.backends.make_backend", no_simulation)
    assert report.main(["--out", str(recorded), "--no-render"]) == 0
    for name in REPORT_TEXT:
        assert (recorded / name).read_bytes() == before[name], name


def test_report_tables_and_record(recorded):
    metrics = json.loads((recorded / "metrics.json").read_text())
    record = json.loads((recorded / report.RECORD_NAME).read_text())
    assert [r["run"] for r in record["runs"]] == ["float", "fold14_model", "rfold14_model"]
    assert [f["config"] for f in record["fault_runs"]] == ["fold14", "rfold14"]
    assert all(f["passed"] for f in metrics["fault_injection_runs"])
    assert metrics["fault_injection"]["config"] == "fold14"    # params fault_config is not among them
    # The link never moves under the fault: one phase code, no forward input.
    for fault in metrics["fault_injection_runs"]:
        m = fault["measured"]
        assert m["phase_codes_distinct"] == 1 and m["phase_code_range"] == [0, 0]
        assert m["ticks_nonzero_forward_input"] == 0 and m["ticks"] == 12000
    cores = report.read_csv_rows(recorded / "cores.csv")
    assert [c["config"] for c in cores] == ["fold14", "rfold14"]
    assert [c["cycles_per_tick_max"] for c in cores] == ["36", "32"]
    pairs = report.read_csv_rows(recorded / "core_pairs.csv")
    assert [(p["config_a"], p["config_b"]) for p in pairs] == [("fold14", "rfold14")]
    assert pairs[0]["closed_loop_stamps_identical"] == "no"      # latency C + 4 against C + 2
    assert float(pairs[0]["open_loop_fwd_zero_input_pct"]) > 0
    assert 0 < int(pairs[0]["open_loop_fwd_distinct_inputs"]) <= int(metrics["runs"][1]["ticks"])
    assert all(int(c["fwd_input_peak_code"]) > 0 and int(c["inv_input_peak_code"]) > 0 for c in cores)
    readme = (recorded / "README.md").read_text()
    assert "% of the signed 16-bit range" in readme and "per transaction of this trajectory" in readme
    assert "carry phase code 0 only" in readme and "not a check of the core's arithmetic" in readme
    for c in cores:
        assert f"| `{c['config']}` | {c['family']} |" in readme
    assert metrics["synthesis_inputs"]["files_sha256"]
    for r in metrics["runs"]:
        assert r["checks"]["trace_file"]["passed"]


def test_report_refuses_altered_inputs(recorded, tmp_path, monkeypatch):
    monkeypatch.setattr(report, "load_params", _short_params)
    copy = tmp_path / "copy"
    copy.mkdir()
    for path in recorded.iterdir():
        (copy / path.name).write_bytes(path.read_bytes())
    trace = copy / "trace_rfold14_model.csv"
    trace.write_text(trace.read_text() + "\n")       # one byte more
    with pytest.raises(report.InputError, match="differs from the file the simulation recorded"):
        report.main(["--out", str(copy), "--no-render"])
    record = json.loads((copy / report.RECORD_NAME).read_text())
    record["params_sha256"] = "0" * 64
    (copy / report.RECORD_NAME).write_text(json.dumps(record))
    with pytest.raises(report.InputError, match="changed since the traces were simulated"):
        report.main(["--out", str(copy), "--no-render"])


def test_readme_states_what_identical_pairs_share(recorded, tmp_path, monkeypatch):
    """A pair of cores with identical values is described by what the trace
    shows: identical cycle stamps (equal latency, dependent transactions) or
    not, never assumed."""
    from robot import readme
    metrics = json.loads((recorded / "metrics.json").read_text())
    copy = tmp_path / "pairs"
    copy.mkdir()
    (copy / "cores.csv").write_bytes((recorded / "cores.csv").read_bytes())
    pair = report.read_csv_rows(recorded / "core_pairs.csv")[0]
    for stamps, expected in (("yes", "sequence ids and cycle stamps included"),
                             ("no", "their cycle stamps differ")):
        row = pair | {"config_b": "pipe14", "family_b": "cordic", "closed_loop_values_identical": "yes",
                      "closed_loop_stamps_identical": stamps}
        with open(copy / "core_pairs.csv", "w") as f:
            f.write(",".join(row) + "\n" + ",".join(f'"{v}"' for v in row.values()) + "\n")
        text = readme.readme(copy, metrics)
        assert expected in text
        assert ("only their cycle stamps differ" in text) is False


def test_report_of_a_single_core(recorded, tmp_path, monkeypatch):
    """One core has no pair to compare: core_pairs.csv is its header alone and
    the README and metrics.md are still written (the report used to stop with
    an IndexError and leave an empty core_pairs.csv)."""
    monkeypatch.setattr(report, "load_params", _short_params)
    copy = tmp_path / "one"
    copy.mkdir()
    for path in recorded.iterdir():
        (copy / path.name).write_bytes(path.read_bytes())
    record = json.loads((copy / report.RECORD_NAME).read_text())
    record["configs"], record["animate"] = ["fold14"], []
    record["runs"] = [r for r in record["runs"] if r["config"] != "rfold14"]
    record["fault_runs"] = [r for r in record["fault_runs"] if r["config"] != "rfold14"]
    (copy / report.RECORD_NAME).write_text(json.dumps(record, indent=2) + "\n")
    assert report.main(["--out", str(copy), "--no-render"]) == 0
    assert (copy / "core_pairs.csv").read_text() == ",".join(report.PAIR_COLUMNS) + "\n"
    assert [c["config"] for c in report.read_csv_rows(copy / "cores.csv")] == ["fold14"]
    assert "| `fold14` | cordic |" in (copy / "README.md").read_text()
    assert "All checks passed: **yes**" in (copy / "metrics.md").read_text()
    # The columns of a real pair are the declared ones, in order.
    assert tuple(report.read_csv_rows(recorded / "core_pairs.csv")[0]) == report.PAIR_COLUMNS
    with pytest.raises(ValueError, match="differ from the columns"):
        report.write_csv(tmp_path / "x.csv", [{"config_a": "a"}], report.PAIR_COLUMNS)


def test_model_runs_never_write_results_robot(monkeypatch):
    """results/robot holds the RTL-in-the-loop evidence: a run on the integer
    model there would delete the RTL traces and animations as stale outputs."""
    def no_simulation(*_args, **_kwargs):
        raise AssertionError("the refused run simulated")
    monkeypatch.setattr(run_demo, "simulate", no_simulation)
    for argv in (["--out", str(run_demo.DEFAULT_OUT)],
                 ["--backend", "model", "--out", str(run_demo.DEFAULT_OUT) + "/"]):
        with pytest.raises(SystemExit) as refused:
            run_demo.main(argv)
        assert refused.value.code == 2
    assert run_demo.default_out("model") == REPO_ROOT / "build" / "robot-model"
    assert run_demo.default_out("rtl") == run_demo.DEFAULT_OUT
    assert run_demo.out_refusal("rtl", run_demo.DEFAULT_OUT) is None
    assert run_demo.out_refusal("model", REPO_ROOT / "build" / "robot-model") is None


def test_make_targets_keep_results_robot_for_the_rtl():
    make = shutil.which("make")
    if make is None:
        pytest.skip("make is not installed")

    def dry_run(target: str) -> str:
        return subprocess.run([make, "-n", target], cwd=REPO_ROOT, capture_output=True, text=True,
                              check=True).stdout
    model = dry_run("demo-model")
    assert "robot.run_demo" in model and "--out build/robot-model" in model
    assert "results/robot" not in model
    demo = dry_run("demo")
    assert "robot.run_demo --backend rtl" in demo and "--out" not in demo


def test_outputs_name_no_site(recorded):
    """No absolute repository path, home directory, user or host name in any
    text the demo writes (scratch outputs live outside the repository here,
    and appear by their own name only)."""
    forbidden = {str(REPO_ROOT), str(Path.home()), str(recorded)}
    user, host = getpass.getuser(), socket.gethostname()
    for path in recorded.iterdir():
        if path.suffix not in (".json", ".md", ".csv"):
            continue
        text = path.read_text()
        for word in forbidden:
            assert word not in text, (path.name, word)
        words = re.sub(r"[0-9a-f]{64}", "", text)        # SHA-256 values are no site information
        for word in (user, host):
            assert len(word) < 3 or word not in words, (path.name, word)


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------

def test_animation_is_1200_px_names_its_source_and_stays_small(tmp_path, short_runs):
    run = Trace("rfold14_rtl", "rfold14", "rtl", short_runs["rfold14"].data)
    reference = run_closed_loop(PARAMS, FloatPark(), "float", SHORT_S)
    stats = render_animation(tmp_path / "a.mp4", tmp_path / "a.gif", run, reference, PARAMS,
                             "Synopsys VCS Q-2020.03")
    assert stats["video_size_px"] == [1200, 672] and stats["gif_within_limit"]
    assert Image.open(tmp_path / "a.gif").size == (1200, 672)
    assert stats["gif_bytes"] < GIF_LIMIT_BYTES
    caption = animation_caption(run, PARAMS, "Synopsys VCS Q-2020.03")
    assert "rfold14" in caption and "simulated RTL" in caption and "Every forward and inverse" in caption
    model = Trace("rfold14_model", "rfold14", "model", short_runs["rfold14"].data)
    assert "no RTL simulation" in animation_caption(model, PARAMS, None)


def test_cores_figure_renders(tmp_path):
    cores = [{"config": c, "tracking_peak_deg": 0.36, "tracking_rmse_deg": 0.16,
              "dev_float_theta_peak_deg": 2e-5, "forward_latency_cycles": Config.from_name(c).latency,
              "inverse_latency_cycles": Config.from_name(c).latency, "cycle_source": "RTL simulation"}
             for c in CORES]
    pairs = [{"config_a": a, "config_b": b, "theta_peak_diff_deg": 1e-5,
              "closed_loop_values_identical": False} for i, a in enumerate(CORES) for b in CORES[i + 1:]]
    render_cores(tmp_path / "c.png", cores, pairs, {"tracking_peak_deg": 0.36, "tracking_rmse_deg": 0.16},
                 "note")
    assert Image.open(tmp_path / "c.png").size[0] >= 1200
    # With the post-synthesis panels filled (results/synth of the simulated RTL).
    for c in cores:
        cycles = 2 * Config.from_name(c["config"]).latency
        c |= {"clock_achieved_period_ns": 1.85, "transform_ns_per_tick_achieved": cycles * 1.85,
              "area_um2": 9057.44, "area_period_ns": "1.900",
              "clock_limiting_class_at_first_fail": "in2reg" if c["config"] in ROTATORS else "reg2reg"}
    render_cores(tmp_path / "d.png", cores, pairs, {"tracking_peak_deg": 0.36, "tracking_rmse_deg": 0.16},
                 "note")
    assert Image.open(tmp_path / "d.png").size == Image.open(tmp_path / "c.png").size
    # With the synthesis track's resolution: ladder brackets and variation thresholds.
    for c, bracket in zip(cores, (2.9, 2.8, 2.8, 2.7, 2.7)):
        c["clock_bracket_pct"] = bracket
    variation = {"period_pct": 5.714, "area_pct": 3.383}
    time_note, area_note = render._resolution_notes(cores, variation)
    assert "up to 2.7-2.9 % below" in time_note and "up to 5.7 %" in time_note
    assert "not resolved" in time_note and "up to 3.4 %" in area_note
    assert all(len(line) <= render.NOTE_WIDTH for line in (time_note + "\n" + area_note).splitlines())
    assert render._resolution_notes(cores, None)[1] == ""
    render_cores(tmp_path / "f.png", cores, pairs, {"tracking_peak_deg": 0.36, "tracking_rmse_deg": 0.16},
                 "note", variation)
    assert Image.open(tmp_path / "f.png").size == Image.open(tmp_path / "c.png").size
    # A single core: no pair to show.
    render_cores(tmp_path / "e.png", cores[:1], [], {"tracking_peak_deg": 0.36, "tracking_rmse_deg": 0.16},
                 "note")
    assert Image.open(tmp_path / "e.png").size == Image.open(tmp_path / "c.png").size


# --------------------------------------------------------------------------
# Live RTL (needs sim/rtlsim.py and a simulator)
# --------------------------------------------------------------------------

@pytest.mark.rtl
@pytest.mark.parametrize("config", ROTATORS)
def test_rotator_rtl_loop_matches_model_loop(config):
    """The rotators' RTL in the loop through the start of the lift (nonzero
    transforms), against the integer-model loop and the scoreboard."""
    pytest.importorskip("rtlsim")
    with make_backend("rtl", config, DRIVE.current_base_a, DRIVE.voltage_base_v) as rtl:
        rtl_trace = run_closed_loop(PARAMS, rtl, f"{config}_rtl", SHORT_S)
    assert rtl.scoreboard["ok"] and rtl.scoreboard["accepted"] == 2 * len(rtl_trace)
    model_trace = model_run(config)
    result = checks.compare_traces(rtl_trace, model_trace)
    assert result["passed"], result
    assert np.count_nonzero(rtl_trace["fwd_v_code"]) > 0
    assert compare.replay_against_model(rtl_trace, DRIVE)["passed"]


def test_a_bare_run_simulates_every_core_that_make_demo_writes():
    """params/robot.json demo.default_configs is what a bare
    `python -m robot.run_demo --backend rtl` runs into results/robot; under
    the stale-output rule a shorter list would delete the other cores'
    traces and media.  It must equal the Makefile's DEMO_CONFIGS."""
    import re as _re
    makefile = (Path(__file__).resolve().parents[1] / "Makefile").read_text()
    demo = _re.search(r"^DEMO_CONFIGS\s*:=\s*(.+)$", makefile, _re.MULTILINE).group(1).split()
    assert list(PARAMS.default_configs) == demo


def test_tick_budget_sentence_names_every_core_that_ties():
    """fold14 and pipe14 both take 36 cycles per tick and span 37 edges; the
    README names both instead of calling one of them the slowest."""
    import csv
    path = REPO_ROOT / "results" / "robot" / "cores.csv"
    if not path.is_file():
        pytest.skip("no committed robot results")
    cores = list(csv.DictReader(open(path)))
    most = max(int(c["cycles_per_tick_max"]) for c in cores)
    slow = [c["config"] for c in cores if int(c["cycles_per_tick_max"]) == most]
    readme = (REPO_ROOT / "results" / "robot" / "README.md").read_text()
    sentence = next(line for line in readme.splitlines() if line.startswith("Against the"))
    assert all(f"`{name}`" in sentence.split(" with ")[0] for name in slow)
