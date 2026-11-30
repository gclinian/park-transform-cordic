"""Tests of the cycle track's extension parts: the five designs, rotation cycles
and the derived counter row of the waveforms, the RTL revision check and input
record of the workload step, and the unrolling study (experiments/cycle_unroll.py).

    source env.sh && python -m pytest tests/test_cycle_extensions.py -q

No simulator is needed.
"""
from __future__ import annotations

import json

import pytest

from experiments import cycle, waveform
from experiments import cycle_metrics as cm
from experiments import cycle_record as rec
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
