"""Tests of the cycle track's extension parts: the five designs, rotation cycles
and the derived counter row of the waveforms, the RTL revision check and input
record of the workload step, and the unrolling study (experiments/cycle_unroll.py).

    source env.sh && python -m pytest tests/test_cycle_extensions.py -q

No simulator is needed.
"""
from __future__ import annotations

import csv
import hashlib
import json
from fractions import Fraction

import pytest

from experiments import cycle, cycle_readme, waveform, workload
from experiments import cycle_metrics as cm
from experiments import cycle_record as rec
from experiments import cycle_unroll as unroll
from experiments import waveform_plot as wp
from experiments import waveform_vcd as wv
from experiments.waveform_vcd import SignalSpec
from parkfx import Config


# --------------------------------------------------------------------------
# The five designs
# --------------------------------------------------------------------------

def test_the_five_designs_are_the_defaults_and_their_rotator_counterparts():
    assert cycle.designs() == ["lut256", "fold14", "pipe14", "rfold14", "rpipe14"]
    assert cycle.rotator_counterpart(Config.from_name("pipe14u4")).name == "rpipe14u4"
    assert cycle.rotator_counterpart(Config.from_name("lut256")) is None
    assert cycle.rotator_counterpart(Config.from_name("rfold14")) is None


def test_waveform_configurations_and_comparison_set():
    assert waveform.default_configs() == [*cycle.designs(), "fold14u2"]
    assert waveform.compared(["lut256", "fold14u2", "rpipe14"]) == ["lut256", "rpipe14"]
    assert waveform.compared(["fold14u2"]) == ["fold14u2"]


# --------------------------------------------------------------------------
# Waveforms: signals, rotation cycles, derived row
# --------------------------------------------------------------------------

def spec(label: str, width: int = 1, group: str = "internal") -> SignalSpec:
    return SignalSpec(label, f"tb_park_core.dut.{label}", width, group=group)


def wave(cfg: Config, signals: list[SignalSpec], values: dict, accepts: list[int],
         latency: int) -> wp.Wave:
    txns = [wp.Transaction(i, 0, 0, 0, 0, a, a + latency, 0, 0) for i, a in enumerate(accepts)]
    return wp.Wave(cfg, "sim", signals, values, txns)


def folded_wave(cfg: Config, accepts: list[int], edges: int) -> wp.Wave:
    """busy high for C edges after every acceptance, cnt counting rotation cycles."""
    c = cfg.rotation_cycles
    busy, cnt = [0] * edges, [0] * edges
    for a in accepts:
        for k in range(c):
            busy[a + 1 + k], cnt[a + 1 + k] = 1, k
    signals = [spec("u_trig.busy"), spec("u_trig.cnt", 3)]
    return wave(cfg, signals, {"u_trig.busy": busy, "u_trig.cnt": cnt}, accepts, cfg.latency)


def test_rotation_cycles_of_a_folded_core_count_the_busy_edges():
    cfg = Config.from_name("fold14u2")
    w = folded_wave(cfg, [3, 14, 22], 40)
    assert wp.rotation_cycles(w) == [7, 7, 7]
    w.values["u_trig.busy"][20] = 0
    assert wp.rotation_cycles(w)[1] == 5


def test_rotation_cycles_of_a_pipelined_core_pair_the_last_stage_in_order():
    cfg = Config.from_name("rpipe14u4")      # C = 4: vld[0..4]
    accepts, edges = [3, 10, 11, 12], 25
    last = [0] * edges
    for a in accepts:
        last[a + cfg.rotation_cycles + 1] = 1
    signals = [spec("u_rot.vld[0]"), spec("u_rot.vld[4]"), spec("u_rot.vld[2]")]
    values = {"u_rot.vld[0]": [0] * edges, "u_rot.vld[4]": last, "u_rot.vld[2]": [0] * edges}
    w = wave(cfg, signals, values, accepts, cfg.latency)
    assert wp.rotation_cycles(w) == [4, 4, 4, 4]
    values["u_rot.vld[4]"][24] = 1
    with pytest.raises(ValueError, match="high at 5 edges"):
        wp.rotation_cycles(w)


def test_a_core_without_rotation_has_no_rotation_cycles():
    cfg = Config.from_name("lut256")
    w = wave(cfg, [spec("trig_valid")], {"trig_valid": [0] * 10}, [3, 5, 6], 4)
    assert wp.rotation_cycles(w) is None
    cells = waveform.rotation_cells(w)
    assert cells["check_rotation_cycles"] == cm.NOT_APPLICABLE
    assert cells["design_rotation_cycles"] == "0"


def test_rotation_cells_compare_with_c():
    cfg = Config.from_name("fold14u2")
    w = folded_wave(cfg, [3, 14, 22], 40)
    assert waveform.rotation_cells(w)["check_rotation_cycles"] == cm.PASS
    w.values["u_trig.busy"][5] = 0
    assert waveform.rotation_cells(w)["check_rotation_cycles"] == cm.FAIL


def test_derived_row_only_for_an_unrolled_folded_core():
    cfg = Config.from_name("fold14u2")
    w = wp.with_derived_rows(folded_wave(cfg, [3, 14, 22], 40))
    labels = [s.label for s in w.signals]
    assert labels == ["u_trig.busy", "u_trig.cnt", "2·cnt (derived)"]
    derived = w.signals[2]
    assert derived.group == "derived" and derived.qualifier == "u_trig.busy"
    assert w.values[derived.label][4:11] == [0, 2, 4, 6, 8, 10, 12]
    assert "not an RTL signal" in wp.derived_note(w)
    plain = folded_wave(Config.from_name("fold14"), [3], 20)
    assert wp.with_derived_rows(plain) is plain and wp.derived_note(plain) == ""


def test_single_figure_renders_with_rotation_band_and_derived_row():
    cfg = Config.from_name("fold14u2")
    w = folded_wave(cfg, [3, 14, 22, 30], 45)
    for name in ("rst", "in_valid", "in_ready", "out_valid"):
        w.signals.append(spec(name, group="interface"))
        w.values[name] = [0] * 45
    fig = wp.single_figure(w)
    fig.canvas.draw()
    texts = [t.get_text() for ax in fig.axes for t in ax.texts]
    assert "7 rotation cycles" in texts
    assert "Rotation cycles, measured: 7 per request" in wp.rotation_text(w)


def test_rotators_get_no_datapath_rows():
    from tests.test_cycle import tb_waveform
    text, _ = tb_waveform(accept=3, output=7)
    vcd = wv.parse(text)
    with_dp = [s.label for s in wv.select_signals(vcd)]
    without = [s.label for s in wv.select_signals(vcd, datapath=False)]
    assert {"trig_valid", "u_dp.valid_d1"} <= set(with_dp)
    assert not {"trig_valid", "u_dp.valid_d1"} & set(without)
    assert {"in_valid", "out_valid", "u", "v"} <= set(without)


def test_committed_waveforms_show_the_rotation_cycles_of_their_design():
    rows = {r["config"]: r for r in rec.read_csv(waveform.SUMMARY_PATH)}
    for name, r in rows.items():
        cfg = Config.from_name(name)
        assert r["design_rotation_cycles"] == str(cfg.rotation_cycles)
        if cfg.rotation_cycles:
            assert r["measured_rotation_cycles_min"] == r["measured_rotation_cycles_max"] \
                == str(cfg.rotation_cycles)
    extract = json.loads((waveform.EXTRACT_DIR / "rfold14.json").read_text())
    assert not any("u_dp" in s["path"] or s["label"] == "trig_valid" for s in extract["signals"])


# --------------------------------------------------------------------------
# Workload: RTL revision check and input record
# --------------------------------------------------------------------------

def write_rtl_sources(path, campaigns: dict[str, dict[str, str]]) -> None:
    with open(path, "w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["campaign", "file", "sha256"])
        for c, files in campaigns.items():
            for name, digest in files.items():
                w.writerow([c, name, digest])


def test_revisions_compare_every_rtl_file(tmp_path, monkeypatch):
    current = {"rtl/files.f": "a", "rtl/x.sv": "b"}
    path = tmp_path / "rtl_sources.csv"
    write_rtl_sources(path, {"sweep": current, "common": {"rtl/files.f": "a", "rtl/x.sv": "c"},
                             "extension": {"rtl/files.f": "a"}})
    monkeypatch.setattr(workload, "RTL_SOURCES_PATH", path)
    monkeypatch.setattr(rec, "ROOT", tmp_path)
    r = workload.load_revisions(current)
    assert r["sweep"].current and r["sweep"].why() == ""
    assert not r["common"].current and r["common"].differing == ("rtl/x.sv",)
    assert r["extension"].differing == ("rtl/x.sv",)       # a file the campaign lacks
    assert "1 files differ (rtl/x.sv)" in r["common"].why()
    path.unlink()
    missing = workload.load_revisions(current)
    assert not missing["sweep"].current and "no RTL record" in missing["sweep"].why()


def test_a_clock_of_other_rtl_is_left_out():
    row = {"achieved_period_ns": "1.800", "stage": "s",
           "_file": rec.relative(workload.ACHIEVED_EXTENSION_PATH)}
    other = {"extension": workload.Revision("extension", False, ("rtl/x.sv",)),
             "sweep": workload.Revision("sweep", True, ())}
    left = workload.achieved_clock("rfold14", {"rfold14": row}, other)
    assert left.hz is None and "left out" in left.source and left.rtl == workload.OTHER_RTL
    used = workload.achieved_clock("rfold14", {"rfold14": {**row, "_file": rec.relative(
        workload.ACHIEVED_PATH)}}, other)
    assert used.hz == Fraction(10**9) / Fraction("1.8") and used.rtl == workload.CURRENT_RTL
    common = workload.CommonPeriod("1.900", frozenset({"lut256"}), frozenset({"lut256"}))
    assert workload.common_clock("lut256", common, "s",
                                 workload.Revision("common", False, ("a",))).hz is None
    assert workload.common_clock("lut256", common, "s",
                                 workload.Revision("common", True, ())).rtl == "current"


def test_missing_clocks_are_grouped_by_reason():
    rows = [{"config": "a", "clock_mhz": "", "clock_source": "r1"},
            {"config": "b", "clock_mhz": "", "clock_source": "r1"},
            {"config": "c", "clock_mhz": "", "clock_source": "r2"},
            {"config": "d", "clock_mhz": "100.0", "clock_source": "r1"}]
    assert workload.missing_clocks(rows) == ["a, b: r1", "c: r2"]


def test_load_achieved_reads_both_files_and_refuses_a_duplicate(tmp_path, monkeypatch):
    base, ext = tmp_path / "achieved_clock.csv", tmp_path / "achieved_clock_extension.csv"
    base.write_text("config,achieved_period_ns,stage\nlut256,1.800,s\n")
    ext.write_text("config,achieved_period_ns,stage\nrfold14,2.000,t\n")
    monkeypatch.setattr(workload, "ACHIEVED_CAMPAIGN", {base: "sweep", ext: "extension"})
    monkeypatch.setattr(rec, "ROOT", tmp_path)
    got = workload.load_achieved()
    assert set(got) == {"lut256", "rfold14"} and got["rfold14"]["_file"] == ext.name
    ext.write_text("config,achieved_period_ns,stage\nlut256,2.000,t\n")
    with pytest.raises(SystemExit, match="two files"):
        workload.load_achieved()


def test_tick_idle_is_the_rest_of_the_tick():
    m = workload.Measured(Config.from_name("fold14"), "default", 18, 18, 15, cm.PASS)
    clock = workload.Clock("assumed 100 MHz", "assumed", Fraction(10**8), "test")
    row = workload.workload_row(m, clock, workload.Tick(Fraction(10_000), Fraction(1)), {})
    assert (row["tick_share_pct"], row["tick_idle_pct"]) == ("0.3600", "99.6400")
    assert row["clock_rtl"] == ""


def test_workload_record_hashes_the_files_read_now():
    record = json.loads(workload.RECORD_PATH.read_text())
    paths = workload.inputs_read(bool(workload.load_closed_loops()))
    assert record["inputs_sha256"] == {
        rec.relative(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}, \
        "stale: run python -m experiments.workload"
    assert record["current_rtl_sha256"] == workload.current_rtl()
    assert rec.relative(workload.RTL_SOURCES_PATH) in record["inputs_sha256"]
    revisions = workload.load_revisions(workload.current_rtl())
    assert {k: v["read_current_rtl"] for k, v in record["synthesis_campaigns"].items()} == {
        k: v.current for k, v in revisions.items()}


def test_committed_workload_uses_no_clock_of_other_rtl():
    revisions = workload.load_revisions(workload.current_rtl())
    for r in rec.read_csv(workload.CSV_PATH):
        if r["clock_kind"] == "assumed":
            assert r["clock_rtl"] == ""
        elif r["clock_mhz"]:
            assert r["clock_rtl"] == workload.CURRENT_RTL, r
    assert set(revisions) == {"sweep", "extension", "common"}


# --------------------------------------------------------------------------
# Unrolling study
# --------------------------------------------------------------------------

def test_the_study_is_the_unrolling_rows_of_the_manifest():
    names = [c.name for c in unroll.study()]
    assert len(names) == 20
    for arch in ("fold", "pipe", "rfold", "rpipe"):
        assert [n for n in names if Config.from_name(n).arch == arch] == [
            f"{arch}14" + ("" if u == 1 else f"u{u}") for u in (1, 2, 4, 7, 14)]


def measured_row(cfg: Config, latency: int, ii: int) -> dict[str, str]:
    return {"measured_latency_min": str(latency), "measured_latency_max": str(latency),
            "measured_ii_steady_min": str(ii), "measured_ii_steady_max": str(ii),
            "measured_burst_duration": str(1023 * ii + latency)}


def test_unroll_rows_compare_with_unroll_1_and_convert_with_a_clock():
    configs = [Config("fold", n_iter=14, unroll=u) for u in (1, 2, 14)]
    measured = {c.name: measured_row(c, c.latency, c.ii) for c in configs}
    clock = workload.Clock("achieved", "achieved", Fraction(10**9, 2), "src", "stage")
    rows = unroll.build_rows(configs, measured, {"fold14u2": clock})
    assert list(rows[0]) == list(unroll.COLUMNS)
    assert [r["check_vs_design"] for r in rows] == [cm.PASS] * 3
    assert [r["measured_latency_saved"] for r in rows] == ["0", "7", "13"]
    assert [r["measured_ii_speedup"] for r in rows] == ["1.00", "1.88", "7.50"]
    assert (rows[1]["achieved_period_ns"], rows[1]["latency_ns"], rows[1]["ii_ns"],
            rows[1]["stream_throughput_mtps"]) == ("2.000", "22.00", "16.00", "62.5")
    assert rows[0]["latency_ns"] == "" and rows[2]["clock_source"] == ""
    measured["fold14u2"] = measured_row(configs[1], 12, 8)
    assert unroll.build_rows(configs, measured, {})[1]["check_vs_design"] == cm.FAIL


def test_unroll_figure_and_tables_render():
    rows = rec.read_csv(unroll.CSV_PATH)
    fig = unroll.figure(rows)
    fig.canvas.draw()
    assert len(fig.axes) == 2
    assert unroll.unroll_table(rows).count("\n") == len(rows) + 2
    assert "No time" in unroll.clock_note([{**rows[0], "achieved_period_ns": "",
                                            "clock_source": "why"}])


def test_committed_unroll_uses_no_clock_of_other_rtl():
    achieved = {r["config"]: r for r in rec.read_csv(workload.CSV_PATH)
                if r["clock_kind"] == "achieved"}
    for r in rec.read_csv(unroll.CSV_PATH):
        if r["achieved_period_ns"]:
            assert achieved[r["config"]]["clock_rtl"] == workload.CURRENT_RTL, r["config"]
        else:
            assert r["clock_source"], r["config"]


def test_unroll_csv_is_regenerated_from_its_inputs():
    configs = unroll.study()
    rows = unroll.build_rows(configs, unroll._cycle_rows(), unroll.achieved_clocks(configs),
                             workload.load_period_variation())
    assert rows == rec.read_csv(unroll.CSV_PATH), "stale: run python -m experiments.cycle_unroll"
    assert all(r["check_vs_design"] == cm.PASS for r in rows)


# --------------------------------------------------------------------------
# README
# --------------------------------------------------------------------------

def test_readme_findings_name_both_folded_and_pipelined_pairs():
    s = cycle_readme.Sources()
    text = cycle_readme.throughput_finding(s)
    assert "pipe14 and fold14 have the same latency" in text
    assert "rpipe14 and rfold14 have the same latency" in text
    assert "idle almost all the time" in cycle_readme.idle_finding(s)
    assert "Unfolding shortens the schedule" in cycle_readme.unroll_finding(s)


# --------------------------------------------------------------------------
# Workload figure: cycles and time
# --------------------------------------------------------------------------

def _bars(ax) -> list[float]:
    """Bar lengths of one panel in the order of the figure's configurations
    (y = 0 at the bottom)."""
    bars = sorted(ax.patches, key=lambda b: b.get_y())
    return [round(b.get_width(), 6) for b in bars]


def test_workload_figure_draws_times_at_the_achieved_clock():
    """Panels (b) and (d) encode ns and M transforms/s at each configuration's
    achieved clock, not cycles: fold14u14 is the shortest bar of its kind in
    cycles and the longest in time."""
    measured, _ = workload.load_measured(None)
    _, assumed = workload.load_tick_and_assumed()
    clocks = {m.cfg.name: workload.achieved_clock(m.cfg.name, workload.load_achieved(),
                                                  workload.load_revisions(workload.current_rtl()))
              for m in measured}
    fig = workload.figure(measured, assumed[0], clocks)
    fig.canvas.draw()
    assert len(fig.axes) == 4
    items = sorted(measured, key=workload._order, reverse=True)
    timed = [m for m in items if clocks[m.cfg.name].hz is not None]
    if not timed:
        pytest.skip("no achieved clock of the current RTL")
    hz = {m.cfg.name: clocks[m.cfg.name].hz for m in timed}
    assert _bars(fig.axes[0]) == [m.joint_cycles for m in items]
    assert _bars(fig.axes[1]) == [round(float(Fraction(m.joint_cycles * 10**9) / hz[m.cfg.name]), 6)
                                  for m in timed]
    assert _bars(fig.axes[3]) == [round(float(hz[m.cfg.name] / m.ii / 10**6), 6) for m in timed]
    assert "achieved post-synthesis clock" in fig._suptitle.get_text()


def test_workload_figure_never_mixes_clocks_in_a_time_panel():
    measured, _ = workload.load_measured(["fold14", "pipe14"])
    _, assumed = workload.load_tick_and_assumed()
    half = {"fold14": workload.Clock("a", "achieved", Fraction(10**9, 2), "s")}
    fig = workload.figure(measured, assumed[0], half)
    assert len(fig.axes[1].patches) == 1                     # pipe14: no clock, no bar
    assert "no clock" in [t.get_text() for t in fig.axes[1].texts]
    fig = workload.figure(measured, assumed[0], {})
    assert _bars(fig.axes[1]) == [360.0, 360.0]             # all at the assumed 100 MHz
    assert "assumed 100 MHz" in fig._suptitle.get_text()


def test_readme_caption_names_rows_that_cycles_and_time_rank_differently():
    s = cycle_readme.Sources()
    caption = cycle_readme.workload_caption(s)
    load = {r["config"]: r for r in s.load_rows("achieved") if r["clock_mhz"]}
    if "fold14u14" not in load:
        pytest.skip("no achieved clock")
    a, b = load["fold14"], load["fold14u14"]
    if float(b["joint_update_ns"]) > float(a["joint_update_ns"]):
        assert (f"fold14u14 ({b['joint_update_cycles']} against {a['joint_update_cycles']} "
                f"cycles, {b['joint_update_ns']} against {a['joint_update_ns']} ns)") in caption
    assert caption in cycle_readme.README_PATH.read_text()


def test_loop_rate_finding_quotes_the_rate_with_hand_offs():
    """The transforms-only loop rate leaves out the one-edge hand-off the robot
    loop measures; the finding quotes the rate with it beside it."""
    if not (workload.OUT_DIR / "workload.csv").is_file():
        pytest.skip("no committed workload results")
    readme = (workload.OUT_DIR / "README.md").read_text()
    rows = list(csv.DictReader(open(workload.OUT_DIR / "workload.csv")))
    slow = [r for r in rows if r["clock_kind"] == "assumed" and r["config"] == "fold14"][0]
    sentence = next(line for line in readme.splitlines() if "Single joint update" in line)
    assert f"{float(slow['max_control_rate_handoff_khz']):,.1f} kHz with the one-edge hand-offs" in sentence
