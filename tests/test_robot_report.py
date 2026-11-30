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
import socket
import warnings
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from parkfx import Config, park_int
from robot import checks, compare, report, run_demo, synth_inputs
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


def test_closed_loop_difference(short_runs):
    a = short_runs["fold14"]
    same = compare.closed_loop_difference(a, short_runs["pipe14"])
    assert same["value_columns_identical"] and same["first_tick_words_differ"] is None
    assert same["theta_peak_deg"] == 0.0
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
    cores = report.read_csv_rows(recorded / "cores.csv")
    assert [c["config"] for c in cores] == ["fold14", "rfold14"]
    assert [c["cycles_per_tick_max"] for c in cores] == ["36", "32"]
    pairs = report.read_csv_rows(recorded / "core_pairs.csv")
    assert [(p["config_a"], p["config_b"]) for p in pairs] == [("fold14", "rfold14")]
    readme = (recorded / "README.md").read_text()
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
