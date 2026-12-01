"""Tests of the cycle-behaviour, waveform and workload experiments (experiments/).

    source env.sh && python -m pytest tests/test_cycle.py -q

Most tests need no simulator: they check the metrics, the VCD reader, the
workload arithmetic and the provenance helpers on synthetic inputs, and that
the committed files in results/cycle/ are exactly what the scripts compute
from the committed event logs, extracts and inputs (so nothing was edited by
hand and nothing is stale).  Tests marked ``rtl`` run the measurement stream
and the waveform scenario on the default configurations.
"""
from __future__ import annotations

import dataclasses
import json
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

import rtlsim
from experiments import cycle, cycle_readme, waveform, workload
from experiments import cycle_metrics as cm
from experiments import cycle_record as rec
from experiments import cycle_style as st
from experiments import waveform_plot as wp
from experiments import waveform_vcd as wv
from experiments.cycle_markdown import spread, table
from parkfx import DEFAULTS, Config, park_int
from rtlsim import Accept, Drained, Output, Reset

LUT256, FOLD14, PIPE14 = (Config.from_name(n) for n in ("lut256", "fold14", "pipe14"))


# --------------------------------------------------------------------------
# Synthetic event logs
# --------------------------------------------------------------------------

def requests(n: int, seed: int = 1) -> np.ndarray:
    return cycle.stimulus(n, seed)


def fake_run(cfg: Config, n_burst: int, latency: int, ii: int, start: int = 3,
             gap: int = 3) -> list[rtlsim.Event]:
    """An event log of the measurement stream with the given latency and II and
    correct integer-oracle results."""
    reqs = requests(n_burst + 1)
    events: list[rtlsim.Event] = [Reset(0), Reset(1)]

    def transfer(seq: int, edge: int) -> tuple[Accept, Output]:
        mode, theta, x, y = map(int, reqs[seq])
        u, v = park_int(cfg, mode, theta, x, y)[:2]
        return Accept(edge, seq, mode, theta, x, y), Output(edge + latency, u, v)

    a, o = transfer(0, start)
    events += [a, o, Drained(o.cycle)]
    first = o.cycle + gap
    pairs = [transfer(k + 1, first + k * ii) for k in range(n_burst)]
    merged = sorted([p[0] for p in pairs] + [p[1] for p in pairs],
                    key=lambda e: (e.cycle, isinstance(e, Accept)))
    return events + merged + [Drained(pairs[-1][1].cycle)]


@pytest.mark.parametrize("cfg", [LUT256, FOLD14, PIPE14], ids=str)
def test_measure_matches_the_design_of_a_correct_log(cfg):
    events = fake_run(cfg, 40, cfg.latency, cfg.ii)
    m = cm.measure(events)
    assert m.isolated_latency == cfg.latency
    assert m.latency == cm.Spread(cfg.latency, cfg.latency)
    assert m.ii_steady == cm.Spread(cfg.ii, cfg.ii)
    assert m.burst_duration == 39 * cfg.ii + cfg.latency
    assert set(cm.checks(cfg, m).values()) <= {cm.PASS, cm.NOT_APPLICABLE}
    assert cm.checks(cfg, m)["check_ii_1"] == (cm.PASS if cfg.ii == 1 else cm.NOT_APPLICABLE)


def test_start_up_intervals_are_those_before_the_first_burst_output():
    m = cm.measure(fake_run(LUT256, 10, latency=4, ii=1))
    # Accepts at f..f+9, first output at f+4: intervals starting at f..f+3 are start-up.
    assert (m.ii_fill, m.ii_steady) == (cm.Spread(1, 1), cm.Spread(1, 1))
    events = fake_run(FOLD14, 3, latency=18, ii=15)
    m = cm.measure(events)
    assert m.ii_fill == cm.Spread(15, 15) and m.ii_steady is None
    assert m.output_interval == cm.Spread(15, 15)


def test_checks_fail_on_a_wrong_latency_or_ii():
    m = cm.measure(fake_run(PIPE14, 20, latency=19, ii=2))
    verdict = cm.checks(PIPE14, m)
    assert verdict["check_latency_constant"] == cm.PASS
    assert verdict["check_latency_vs_design"] == cm.FAIL
    assert verdict["check_ii_vs_design"] == cm.FAIL
    assert verdict["check_ii_1"] == cm.FAIL
    assert verdict["check_burst_vs_design"] == cm.FAIL


def test_forward_and_inverse_latencies_are_split_by_mode():
    m = cm.measure(fake_run(LUT256, 30, latency=4, ii=1))
    assert m.latency_forward == m.latency_inverse == cm.Spread(4, 4)


@pytest.mark.parametrize("damage, message", [
    (lambda ev: ev[:-1], "does not end with a drain"),
    (lambda ev: [e for e in ev if not isinstance(e, Drained)][:-1] + [ev[-1]], "segments"),
    (lambda ev: [e for e in ev if not (isinstance(e, Output) and e.cycle == ev[-1].cycle)],
     "input transfers"),
])
def test_malformed_logs_are_rejected(damage, message):
    with pytest.raises(cm.MeasurementError, match=message):
        cm.measure(damage(fake_run(LUT256, 8, latency=4, ii=1)))


def test_result_row_reports_oracle_mismatches_and_keeps_broken_rows():
    events = fake_run(LUT256, 16, latency=4, ii=1)
    good = cm.result_row(LUT256, "default", "vcs", "VCS x", events, 16)
    assert cm.row_ok(good) and good["oracle_mismatches"] == "0"
    assert list(good) == list(cm.COLUMNS)

    bad_output = next(i for i, e in enumerate(events) if isinstance(e, Output))
    o = events[bad_output]
    corrupted = events[:bad_output] + [Output(o.cycle, o.u + 1, o.v)] + events[bad_output + 1:]
    row = cm.result_row(LUT256, "default", "vcs", "VCS x", corrupted, 16)
    assert row["oracle_mismatches"] == "1" and row["check_oracle"] == cm.FAIL
    assert not cm.row_ok(row)

    broken = cm.result_row(LUT256, "default", "vcs", "VCS x", events[:-1], 16)
    assert broken["error"] and broken["check_latency_vs_design"] == cm.FAIL
    assert broken["design_latency"] == "4"

    failed = cm.failed_row(FOLD14, "default", "xrun", "xrun y", 16, "no license")
    assert failed["error"] == "no license" and failed["design_ii"] == "15"
    assert not cm.row_ok(failed)


# --------------------------------------------------------------------------
# Stimulus and tables
# --------------------------------------------------------------------------

def test_stimulus_is_seeded_and_inside_the_unit_disk():
    a, b = cycle.stimulus(2000, 7), cycle.stimulus(2000, 7)
    assert np.array_equal(a, b) and not np.array_equal(a, cycle.stimulus(2000, 8))
    mode, theta, x, y = a.T
    assert set(mode.tolist()) == {0, 1}
    assert theta.min() >= 0 and theta.max() < 1 << 16
    assert np.all(x.astype(np.int64) ** 2 + y.astype(np.int64) ** 2 <= (1 << 14) ** 2)


def test_stimulus_is_prefix_stable():
    """The waveform scenario's requests are the start of the measurement stream."""
    long = cycle.stimulus(cycle.MIN_BURST + 1, 20261130)
    for n in (1, 4, 50):
        assert np.array_equal(cycle.stimulus(n, 20261130), long[:n])
    assert cycle.stimulus(0, 1).shape == (0, 4)


def test_command_stream_isolates_request_zero_and_bursts_the_rest():
    cmds = cycle.commands(requests(6))
    ts = [c for c in cmds if c[0] == "T"]
    assert len(ts) == 6 and all(c[-1] == 0 for c in ts)
    assert cmds[0] == ("R", cycle.RESET_EDGES) and cmds[-1] == ("D",)
    assert [c[0] for c in cmds[:5]] == ["R", "I", "T", "D", "I"]
    assert cycle.command_text(cmds).count("\n") == len(cmds)


def test_cross_sim_check_compares_event_logs(tmp_path, monkeypatch):
    monkeypatch.setattr(cycle, "OUT_DIR", tmp_path)
    log = "".join(f"{e}\n" for e in fake_run(LUT256, 8, latency=4, ii=1))
    (tmp_path / "events").mkdir()
    for name, text in (("a_vcs", log), ("a_xrun", log), ("b_vcs", log),
                       ("b_xrun", log.replace("Z 1", "Z 1\nZ 2"))):
        (tmp_path / "events" / f"{name}.log").write_text(text)
    runs = [{"config": "lut256", "role": "default", "sim": sim, "event_log": f"events/{n}_{sim}.log",
             "error": ""} for n in ("a",) for sim in ("vcs", "xrun")]
    record = {"reference_simulator": "vcs", "simulators": {"vcs": "V", "xrun": "X"},
              "stimulus": {"burst_requests": 8}, "runs": runs}
    rows = cycle.tabulate(record)
    assert [r["check_cross_sim"] for r in rows] == [cm.NOT_APPLICABLE, cm.PASS]
    record["runs"][1]["event_log"] = "events/b_xrun.log"
    assert cycle.tabulate(record)[1]["check_cross_sim"] == cm.FAIL
    record["runs"][1]["error"] = "license"
    assert cycle.tabulate(record)[1]["error"] == "license"


def test_markdown_table_escapes_and_aligns():
    text = table(["a", "b"], [["x|y", "1"]], [False, True])
    assert text.splitlines() == ["| a | b |", "| --- | ---: |", "| x\\|y | 1 |"]
    assert (spread("4", "4"), spread("4", "6"), spread("", "")) == ("4", "4..6", "–")
    with pytest.raises(ValueError):
        table(["a"], [["1", "2"]])


# --------------------------------------------------------------------------
# Provenance helpers
# --------------------------------------------------------------------------

def test_site_specific_content_is_refused(tmp_path):
    import getpass
    assert rec.site_leaks("vcs -Mdir=build/vcs/x -timescale=1ns/1ps") == []
    assert rec.site_leaks('kept "/opt/tools/bin/vcs" here') == ["/opt/tools/bin/vcs"]
    assert rec.site_leaks("-Mdir=/scratch/x") == ["/scratch/x"]
    user = getpass.getuser()
    if len(user) >= 3:
        assert user in rec.site_leaks(f"run by {user}")
    assert rec.portable(f"{rec.ROOT}/rtl/a.sv {rec.ROOT}") == "rtl/a.sv ."
    assert rec.scrub("failed; kept /data/run7") == "failed; kept <site>"
    with pytest.raises(ValueError, match="site-specific"):
        rec.write_text(tmp_path / "x.txt", "path /etc/passwd")


# --------------------------------------------------------------------------
# VCD reader
# --------------------------------------------------------------------------

VCS_STYLE = """$date today $end
$version VCS $end
$timescale 1ps $end
$scope module tb_park_core $end
$var reg 1 ! clk $end
$var reg 2 " bus [1:0] $end
$scope module dut $end
$var wire 1 ! clk $end
$scope module g_x.u_trig $end
$var reg 1 # busy $end
$var reg 1 $ vld[0] $end
$upscope $end
$upscope $end
$upscope $end
$enddefinitions $end
#0
$dumpvars
0!
bx "
0#
x$
$end
#5
1!
b1 "
#7
1$
#10
0!
#15
1!
1#
"""

XCELIUM_SCOPES = """$timescale
    1 ps
$end
$scope module tb_park_core $end
$var reg 1 ! clk $end
$scope module dut $end
$scope begin g_x $end
$scope module u_trig $end
$var reg       1 #    busy $end
$upscope $end
$upscope $end
$upscope $end
$upscope $end
$enddefinitions $end
#0
0!
0#
#5
1!
"""


def test_vcd_reader_paths_values_and_edges():
    vcd = wv.parse(VCS_STYLE)
    assert vcd.timescale_ps == 1.0
    assert vcd.var("tb_park_core.dut.clk").code == vcd.var("tb_park_core.clk").code
    assert "tb_park_core.dut.g_x.u_trig.busy" in vcd.variables
    edges = wv.rising_edges(vcd, "tb_park_core.clk")
    assert edges == [5, 15]
    assert vcd.sample("tb_park_core.bus", [0, 5, 15]) == ["xx", "xx", "01"]
    assert vcd.sample("tb_park_core.dut.g_x.u_trig.busy", edges) == ["0", "0"]
    assert wv.off_edge_changes(vcd, ["tb_park_core.dut.g_x.u_trig.vld[0]"], edges) == [
        ("tb_park_core.dut.g_x.u_trig.vld[0]", 7)]
    with pytest.raises(wv.WaveformError):
        vcd.var("tb_park_core.nothing")


def test_vcd_reader_gives_the_same_path_for_both_scope_styles():
    vcd = wv.parse(XCELIUM_SCOPES)
    assert "tb_park_core.dut.g_x.u_trig.busy" in vcd.variables
    with pytest.raises(wv.WaveformError, match="timescale"):
        wv.parse("$enddefinitions $end\n#0\n")


@pytest.mark.parametrize("bits, signed, value", [
    ("0101", False, 5), ("1111", True, -1), ("1000", False, 8), ("10x0", False, None),
    ("z", False, None), ("0", True, 0)])
def test_to_int(bits, signed, value):
    assert wv.to_int(bits, signed) == value


def test_thinning_keeps_first_two_middle_and_last_of_an_indexed_group():
    paths = [f"p.vld[{k}]" for k in range(15)] + ["p.busy"]
    assert wv._thin(paths) == ["p.vld[0]", "p.vld[1]", "p.vld[7]", "p.vld[14]", "p.busy"]


def synthetic_vcd(per_edge: dict[str, list[int]], widths: dict[str, int]) -> str:
    """A tb_park_core-shaped VCD whose signals take ``per_edge[name][k]`` as the
    value sampled at edge k (set at the previous edge, as RTL registers do)."""
    names = list(per_edge)
    codes = {n: chr(34 + i) for i, n in enumerate(names)}
    lines = ["$timescale 1ps $end", "$scope module tb_park_core $end", "$var reg 1 ! clk $end"]
    for n in names:
        scope = n.split(".")[:-1]
        lines += [f"$scope module {s} $end" for s in scope]
        lines.append(f"$var reg {widths.get(n, 1)} {codes[n]} {n.split('.')[-1]} $end")
        lines += ["$upscope $end"] * len(scope)
    lines += ["$upscope $end", "$enddefinitions $end"]
    edges = len(next(iter(per_edge.values())))

    def value(n: str, v: int) -> str:
        width = widths.get(n, 1)
        return f"{v}{codes[n]}" if width == 1 else f"b{v & ((1 << width) - 1):b} {codes[n]}"

    lines += ["#0", "0!"] + [value(n, per_edge[n][0]) for n in names]
    for k in range(edges):
        lines += [f"#{5 + 10 * k}", "1!"]
        if k + 1 < edges:
            lines += [value(n, per_edge[n][k + 1]) for n in names]
        lines += [f"#{10 + 10 * k}", "0!"]
    return "\n".join(lines) + "\n"


def tb_waveform(accept: int, output: int, edges: int = 8) -> tuple[str, list[rtlsim.Event]]:
    def one_hot(k: int) -> list[int]:
        return [int(i == k) for i in range(edges)]

    per_edge = {"rst": [1, 1] + [0] * (edges - 2), "in_valid": one_hot(accept),
                "in_ready": [1] * edges, "mode": [0] * edges, "theta": [16] * edges,
                "x": [100] * edges, "y": [-3] * edges, "out_valid": one_hot(output),
                "u": [7] * edges, "v": [-9] * edges, "cycle": list(range(edges)),
                "dut.trig_valid": one_hot(output - 2), "dut.u_dp.valid_d1": one_hot(output - 1)}
    widths = {n: 16 for n in ("theta", "x", "y", "u", "v")} | {"cycle": 32}
    events = rtlsim.parse_events(["Z 0", "Z 1", f"A {accept} 0 0 16 100 -3", f"O {output} 7 -9",
                                  f"D {edges - 1}"])
    return synthetic_vcd(per_edge, widths), events


def test_extract_checks_edges_and_transfers_against_the_event_log():
    text, events = tb_waveform(accept=3, output=7)
    ex = wv.extract(wv.parse(text), events, last_edge=7)
    assert [s.label for s in ex.signals] == ["rst", "in_valid", "in_ready", "mode", "theta", "x",
                                             "y", "trig_valid", "u_dp.valid_d1", "out_valid",
                                             "u", "v"]
    assert ex.values["x"][3] == 100 and ex.values["y"][3] == -3 and ex.values["theta"][3] == 16
    assert (ex.first_edge_ps, ex.period_ps) == (5.0, 10.0)

    with pytest.raises(wv.WaveformError, match="transfer edges"):
        wv.extract(wv.parse(text), rtlsim.parse_events(["A 4 0 0 16 100 -3", "O 7 7 -9"]), 7)
    with pytest.raises(wv.WaveformError, match="differs"):
        wv.extract(wv.parse(text), rtlsim.parse_events(["A 3 0 0 16 101 -3", "O 7 7 -9"]), 7)
    with pytest.raises(wv.WaveformError, match="rising edges"):
        wv.extract(wv.parse(text), events, last_edge=20)


def test_compare_finds_a_differing_signal():
    a, _ = tb_waveform(accept=3, output=7)
    b, _ = tb_waveform(accept=3, output=6)
    shared, edges, differ = wv.compare(wv.parse(a), wv.parse(b), 7)
    assert edges == 8 and shared >= 10
    assert "tb_park_core.out_valid" in differ and "tb_park_core.x" not in differ
    assert wv.compare(wv.parse(a), wv.parse(a), 7)[2] == []


# --------------------------------------------------------------------------
# Waveform figures
# --------------------------------------------------------------------------

def small_wave() -> wp.Wave:
    """Drawing input: the synthetic waveform's rows with the transactions of a
    core of latency 4 and II 2 (the figure code does not re-check transfers)."""
    text, _ = tb_waveform(accept=3, output=7, edges=16)
    events = rtlsim.parse_events(["Z 0", "Z 1", "A 3 0 0 16 100 -3", "O 7 7 -9", "D 7",
                                  "A 8 1 1 16 100 -3", "A 10 2 0 16 100 -3", "O 12 7 -9",
                                  "O 14 7 -9", "D 15"])
    vcd = wv.parse(text)
    signals = wv.select_signals(vcd)
    edges = wv.rising_edges(vcd, "tb_park_core.clk")
    values = {s.label: [wv.to_int(b, s.signed) for b in vcd.sample(s.path, edges)]
              for s in signals}
    values["in_ready"][9] = 0     # the stalled edge between the two burst acceptances
    return wp.Wave(LUT256, "sim 1.0", signals, values, wp.transactions(events))


def test_cycle_numbers_and_stall_edges_of_a_wave():
    wave = small_wave()
    assert wp.cycle_numbers(wave.transactions) == {"latency": 4, "ii": 2, "first": 8,
                                                   "last": 14, "duration": 6}
    assert waveform.ready_low_edges(wave) == [1]
    assert wp.edges(1) == "1 edge" and wp.edges(15) == "15 edges"


def test_segments_merge_equal_runs():
    assert wp._segments([1, 1, None, 2], [True, True, True, False]) == [
        (-0.5, 1.0, 1, True), (1.0, 2.0, None, True), (2.0, 3.0, 2, False)]


def test_segments_end_at_every_transfer():
    # Two transactions with the same value, transferred at edges 1 and 2.
    assert wp._segments([5, 5, 5], [True] * 3, frozenset({1, 2})) == [
        (-0.5, 1.0, 5, True), (1.0, 2.0, 5, True)]


def axes(x_max: float):
    fig = wp._canvas(2.0)
    ax = fig.add_axes([0.1, 0.1, 0.8, 0.8])
    ax.set_xlim(0, x_max)
    ax.set_ylim(1, -1)
    return ax


@pytest.mark.parametrize("x_max, tags", [(20, ["#1", "#2", "#3"]), (400, ["#1\u2013#3"])])
def test_transfer_tags_that_would_overlap_share_one_tag(x_max, tags):
    ax = axes(x_max)
    wp._tags(ax, [(10, 1), (11, 2), (12, 3)], 0.0, "black")
    assert [t.get_text() for t in ax.texts] == tags


def test_bus_shows_the_transaction_tag_where_the_value_does_not_fit():
    labels = [("-3756", st.INK), ("#2", "red")]
    wide, narrow = axes(10), axes(60)       # about 140 and 24 px per edge
    wp._fitted_text(wide, 5, 0, labels, 1.0)
    wp._fitted_text(narrow, 5, 0, labels, 1.0)
    assert [t.get_text() for t in wide.texts] == ["-3756"]
    assert [t.get_text() for t in narrow.texts] == ["#2"]


def test_a_partial_waveform_run_keeps_the_other_extracts(tmp_path, monkeypatch):
    monkeypatch.setattr(waveform, "EXTRACT_DIR", tmp_path)
    for name in ("lut256", "pipe14", "gone"):
        (tmp_path / f"{name}.json").write_text("{}")
    # Named first in manifest order, configurations outside the manifest dropped.
    assert waveform.drawn_configs(["fold14"]) == ["lut256", "fold14", "pipe14"]
    assert waveform.drawn_configs(["fold4"]) == ["lut256", "pipe14", "fold4"]


def test_figures_render():
    wave = small_wave()
    for fig in (wp.single_figure(wave), wp.comparison_figure([wave, wave])):
        fig.canvas.draw()
        assert fig.get_size_inches()[0] == wp.WIDTH_IN
    assert "no long measurement run" in wp.after_startup_text(wave)
    wave = dataclasses.replace(wave, after_startup=wp.AfterStartup("15", 1024, "x"))
    assert wp.after_startup_text(wave) == "15 edges over the burst of 1,024 (x)"


# --------------------------------------------------------------------------
# Workload arithmetic
# --------------------------------------------------------------------------

def measured(cfg: Config) -> workload.Measured:
    return workload.Measured(cfg, "default", cfg.latency, cfg.latency, cfg.ii, cm.PASS)


TICK = workload.Tick(Fraction(10_000), Fraction(1))
BUDGET_100MHZ = workload.budget_cycles(Fraction(10**8), TICK)


@pytest.mark.parametrize("cfg, sequential, with_handoff, streamed, stream", [
    (LUT256, 1250, 1000, 4998, 9997), (FOLD14, 277, 263, 333, 666),
    (PIPE14, 277, 263, 4991, 9983)])
def test_joints_per_tick_at_100_mhz(cfg, sequential, with_handoff, streamed, stream):
    m = measured(cfg)
    assert BUDGET_100MHZ == 10_000
    assert workload.joints_sequential(m, BUDGET_100MHZ, 0) == sequential
    assert workload.joints_sequential(m, BUDGET_100MHZ, 1) == with_handoff
    assert workload.joints_streamed(m, BUDGET_100MHZ, 0) == streamed
    assert workload.joints_streamed(m, BUDGET_100MHZ, 1) == streamed
    assert workload.transforms_per_tick(m, BUDGET_100MHZ) == stream
    # Both bounds are tight: one more joint does not fit.
    for h in (0, 1):
        n = workload.joints_sequential(m, BUDGET_100MHZ, h)
        assert n * m.joint_cycles + (2 * n - 1) * h <= 10_000 < (n + 1) * m.period(h) - h
    assert (workload.streamed_makespan(m, streamed, 0) <= 10_000
            < workload.streamed_makespan(m, streamed + 1, 0))


@pytest.mark.parametrize("cfg", [LUT256, FOLD14, PIPE14], ids=str)
@pytest.mark.parametrize("joints", [1, 2, 3, 20])
@pytest.mark.parametrize("handoff", [0, 1])
def test_streamed_makespan_is_the_largest_lower_bound(cfg, joints, handoff):
    """2J requests need (2J - 1) II + L_inv; the last forward request's inverse
    needs (J - 1) II + L_fwd + h + L_inv.  The schedule meets the larger one."""
    m = measured(cfg)
    bounds = ((2 * joints - 1) * m.ii + m.latency_inverse,
              (joints - 1) * m.ii + m.latency_forward + handoff + m.latency_inverse)
    assert workload.streamed_makespan(m, joints, handoff) == max(bounds)


def test_nothing_fits_a_budget_shorter_than_the_latency():
    m = measured(FOLD14)
    assert workload.joints_streamed(m, Fraction(35), 0) == 0
    assert workload.joints_sequential(m, Fraction(35), 0) == 0
    assert workload.transforms_per_tick(m, Fraction(17)) == 0


def loop(lat_f: int, lat_i: int, handoff: int, period: int) -> workload.ClosedLoop:
    one = cm.Spread
    return workload.ClosedLoop(one(lat_f, lat_f), one(lat_i, lat_i), one(handoff, handoff),
                               one(lat_f + handoff + lat_i, lat_f + handoff + lat_i),
                               one(period, period))


def test_workload_row_derives_times_and_keeps_rows_without_a_clock():
    m = measured(FOLD14)
    clock = workload.Clock("assumed 100 MHz", "assumed", Fraction(10**8), "test")
    row = workload.workload_row(m, clock, TICK, {"fold14": loop(18, 18, 1, 38)})
    assert list(row) == list(workload.COLUMNS)
    assert (row["joint_update_cycles"], row["joint_update_ns"]) == ("36", "360.0")
    assert (row["joint_update_handoff_cycles"], row["joint_period_handoff_cycles"]) == ("37", "38")
    assert (row["stream_throughput_mtps"], row["max_control_rate_khz"]) == ("6.67", "2777.8")
    assert row["max_control_rate_handoff_khz"] == "2631.6"
    assert (row["tick_share_pct"], row["robot_span_edges"]) == ("0.3600", "37")
    assert row["check_robot_latencies"] == row["check_robot_handoff"] == cm.PASS
    missing = workload.achieved_clock("fold6", {})
    row = workload.workload_row(m, missing, TICK, {"fold14": loop(18, 19, 2, 41)})
    assert row["clock_mhz"] == "" and row["joint_update_ns"] == "" and row["clock_kind"] == "achieved"
    assert row["check_robot_latencies"] == row["check_robot_handoff"] == cm.FAIL
    cells = workload.robot_cells(measured(LUT256), {})
    assert cells["check_robot_latencies"] == cells["check_robot_handoff"] == cm.NOT_APPLICABLE


def test_achieved_clock_is_the_reciprocal_of_the_period():
    clock = workload.achieved_clock("x", {"x": {"achieved_period_ns": "1.800", "stage": "s"}})
    assert clock.hz == Fraction(10**9) / Fraction("1.8") and clock.stage == "s"


def test_common_clock_needs_met_timing():
    common = workload.CommonPeriod("1.900", frozenset({"lut128"}))
    met, failed = (workload.common_clock(n, common, "stage") for n in ("lut128", "fold12"))
    assert met.hz == Fraction(10**9) / Fraction("1.9") and met.stage == "stage"
    assert failed.hz is None and "not met" in failed.source and "fold12" not in failed.source
    assert met.label == failed.label == "common post-synthesis 526.3 MHz"
    sweep = rec.relative(workload.ACHIEVED_PATH)
    with pytest.raises(SystemExit, match="one timing stage"):
        workload.synthesis_stage({"a": {"stage": "x", "_file": sweep},
                                  "b": {"stage": "y", "_file": sweep}})
    # The extension sweep may name its stage differently; the common clock
    # takes the baseline sweep's.
    assert workload.synthesis_stage({"a": {"stage": "x", "_file": sweep},
                                     "b": {"stage": "y", "_file": "other.csv"}}) == "x"


def test_common_clock_of_a_configuration_the_campaign_did_not_run():
    common = workload.CommonPeriod("1.900", frozenset({"lut128"}), frozenset({"lut128", "fold6"}))
    assert "not run" in workload.common_clock("rfold14", common, "s").source
    assert "not met" in workload.common_clock("fold6", common, "s").source


def test_closed_loop_reads_the_transfer_edges_of_a_robot_trace(tmp_path):
    trace = tmp_path / "trace.csv"
    trace.write_text("fwd_accept_cycle,fwd_output_cycle,inv_accept_cycle,inv_output_cycle,x\n"
                     "2,6,7,11,a\n12,16,17,21,b\n22,26,28,32,c\n")
    got = workload.closed_loop(trace)
    assert (got.latency_forward, got.latency_inverse) == (cm.Spread(4, 4), cm.Spread(4, 4))
    assert (got.handoff, got.span, got.period) == (cm.Spread(1, 2), cm.Spread(9, 10),
                                                   cm.Spread(10, 10))


def test_robot_trace_revision_is_current_other_or_not_recorded():
    filelist = workload.FILELIST_NAME
    assert filelist == "rtl/files.f"
    current = {filelist: "f", "rtl/a.sv": "1", "rtl/b.sv": "2"}
    assert workload.rtl_revision(None, current) == (workload.NOT_RECORDED, ())
    # A record of the sources alone (as results/accuracy keeps it) can be current.
    assert workload.rtl_revision({"rtl/a.sv": "1", "rtl/b.sv": "2"}, current) == (
        workload.CURRENT_RTL, ())
    assert workload.rtl_revision({"rtl/a.sv": "1", "rtl/b.sv": "3"}, current) == (
        workload.OTHER_RTL, ("rtl/b.sv",))
    assert workload.rtl_revision({"rtl/a.sv": "1"}, current) == (workload.OTHER_RTL, ("rtl/b.sv",))
    assert workload.rtl_revision({filelist: "g", "rtl/a.sv": "1", "rtl/b.sv": "2"}, current) == (
        workload.OTHER_RTL, (filelist,))
    # The run's own record wins over the provenance; files outside rtl/ do not count.
    run, provenance = {"rtl_sha256": {"rtl/a.sv": "1", "tb/t.sv": "9"}}, {"sources_sha256": {}}
    assert workload.recorded_rtl(run, provenance) == {"rtl/a.sv": "1"}
    assert workload.recorded_rtl({}, provenance) == {}
    assert workload.recorded_rtl({}, {"params_sha256": "x"}) is None


def write_robot_run(tmp_path, provenance: dict) -> None:
    (tmp_path / "trace.csv").write_text(
        "fwd_accept_cycle,fwd_output_cycle,inv_accept_cycle,inv_output_cycle\n"
        "2,20,21,39\n40,58,59,77\n")
    (tmp_path / "metrics.json").write_text(json.dumps({"provenance": provenance, "runs": [
        {"config": "float", "backend": "float", "trace_csv": "none.csv"},
        {"config": "fold14", "backend": "rtl", "trace_csv": "trace.csv"}]}))


def test_closed_loops_carry_the_rtl_revision_of_their_trace(tmp_path, monkeypatch):
    monkeypatch.setattr(rec, "ROOT", tmp_path)
    monkeypatch.setattr(workload, "ROBOT_METRICS_PATH", tmp_path / "metrics.json")
    current = {"rtl/a.sv": "1"}
    write_robot_run(tmp_path, {"params_sha256": "p"})
    loop = workload.load_closed_loops(current)["fold14"]
    assert (loop.rtl, loop.rtl_differing, loop.span) == (workload.NOT_RECORDED, (),
                                                         cm.Spread(37, 37))
    cells = workload.robot_cells(measured(FOLD14), {"fold14": loop})
    assert cells["robot_rtl"] == workload.NOT_RECORDED and cells["check_robot_latencies"] == cm.PASS
    assert "does not record" in workload.robot_revision_text({"fold14": loop})
    write_robot_run(tmp_path, {"rtl_sha256": current})
    assert workload.load_closed_loops(current)["fold14"].rtl == workload.CURRENT_RTL
    write_robot_run(tmp_path, {"rtl_sha256": {"rtl/a.sv": "0"}})
    loops = workload.load_closed_loops(current)
    assert (loops["fold14"].rtl, loops["fold14"].rtl_differing) == (workload.OTHER_RTL,
                                                                    ("rtl/a.sv",))
    record = workload.make_record([], current, {}, loops=loops)
    assert record["robot_traces"]["runs"] == {
        "fold14": {"rtl": workload.OTHER_RTL, "differing_files": ["rtl/a.sv"]}}
    rows = [workload.workload_row(measured(FOLD14), workload.Clock(
        "assumed 100 MHz", "assumed", Fraction(10**8), "t"), TICK, loops)]
    assert "are not known to come from the RTL measured here" in workload.tables(rows)
    assert "| other revision |" in workload.tables(rows)
    current_rows = [{**rows[0], "robot_rtl": workload.CURRENT_RTL}]
    assert "not known" not in workload.tables(current_rows)


def test_committed_robot_comparison_states_the_revision_of_its_traces():
    loops = workload.load_closed_loops()
    record = json.loads(workload.RECORD_PATH.read_text())
    assert record["robot_traces"]["runs"] == {
        n: {"rtl": loop.rtl, "differing_files": list(loop.rtl_differing)}
        for n, loop in loops.items()}, "stale: run python -m experiments.workload"
    for r in rec.read_csv(workload.CSV_PATH):
        assert r["robot_rtl"] == (loops[r["config"]].rtl if r["config"] in loops else "")
    s = cycle_readme.Sources()
    finding, limitation = cycle_readme.robot_finding(s), cycle_readme.handoff_limitation(s)
    if not loops:
        pytest.skip("no robot run")
    if all(loop.rtl == workload.CURRENT_RTL for loop in loops.values()):
        assert "run on the current RTL" in finding and "remains an estimate" not in limitation
    else:
        # Never present traces of an unknown or other revision as the current RTL's loop.
        assert "Closed-loop latencies equal the stream latencies" not in finding
        assert "does not measure the closed loop of the current RTL" in finding
        assert "remains an estimate" in limitation and "confirms" not in limitation
    assert finding in cycle_readme.README_PATH.read_text()


def test_readme_robot_sentences_for_traces_of_the_current_rtl():
    s = cycle_readme.Sources()
    if not any(r["robot_span_edges"] for r in s.load):
        pytest.skip("no robot run")
    s.load = [{**r, "robot_rtl": workload.CURRENT_RTL} if r["robot_span_edges"] else r
              for r in s.load]
    assert "Closed-loop latencies equal the stream latencies" in cycle_readme.robot_finding(s)
    assert "run on the current RTL, measures it" in cycle_readme.handoff_limitation(s)


# --------------------------------------------------------------------------
# README findings
# --------------------------------------------------------------------------

def test_extreme_names_every_tied_configuration():
    rows = [{"config": "a", "v": "1"}, {"config": "b", "v": "3"}, {"config": "c", "v": "3"}]
    assert cycle_readme._extreme(rows, "v") == (rows[1], "b and c")
    assert cycle_readme._extreme(rows, "v", min)[1] == "a"


def test_the_answer_does_not_depend_on_which_configurations_are_defaults():
    s = cycle_readme.Sources()
    s.defaults = ["lut256", "fold14", "pipe16"]
    text = cycle_readme.answer(s)
    assert "Answer to the research question" in text and "fold14 = pipe14" in text
    assert "pipe14 and fold14 have the same latency" in cycle_readme.throughput_finding(s)
    unique = {}
    for r in s.load:
        unique.setdefault(r["joint_update_cycles"], r["config"])
    s.load = [r for r in s.load if unique[r["joint_update_cycles"]] == r["config"]]
    assert cycle_readme.latency_groups(s.load_rows("assumed")) == []
    assert "no pair that shows it directly" in cycle_readme.answer(s)


# --------------------------------------------------------------------------
# The committed results are what the scripts compute
# --------------------------------------------------------------------------

def test_cycle_csv_is_regenerated_from_the_committed_event_logs():
    record = json.loads(cycle.RECORD_PATH.read_text())
    assert cycle.tabulate(record) == rec.read_csv(cycle.CSV_PATH), \
        "stale: run python -m experiments.cycle --from-logs"


def test_committed_cycle_results_cover_the_manifest_and_pass():
    rows = rec.read_csv(cycle.CSV_PATH)
    names = {r["config"] for r in rows}
    assert {e.config.name for e in cycle.load_manifest()} <= names
    assert all(cm.row_ok(r) for r in rows), [r["config"] for r in rows if not cm.row_ok(r)]
    assert all(int(r["burst_requests"]) >= cycle.MIN_BURST for r in rows)


def test_waveform_summary_is_regenerated_from_the_committed_extracts():
    rows = rec.read_csv(waveform.SUMMARY_PATH)
    assert [waveform.summary_row(*waveform.load_wave(r["config"])) for r in rows] == rows, \
        "stale: run python -m experiments.waveform --from-extract"


def test_committed_waveforms_cover_the_manifest_defaults():
    drawn = [r["config"] for r in rec.read_csv(waveform.SUMMARY_PATH)]
    assert set(cycle.manifest()["defaults"]) <= set(drawn)
    assert set(waveform.default_configs()) <= set(drawn)
    assert sorted(p.name for p in waveform.EXTRACT_DIR.iterdir()) == sorted(
        f"{n}.{ext}" for n in drawn for ext in ("csv", "json"))
    assert sorted(p.name for p in cycle.OUT_DIR.glob("waveform_*.png")) == sorted(
        [f"waveform_{n}.png" for n in drawn] + ["waveform_compare.png"])


def test_waveform_transfers_are_the_start_of_the_measured_stream():
    """Same requests, same edges: the waveform's A and O events are the first
    ones of the long run's event log (reference simulator)."""
    reference = json.loads(cycle.RECORD_PATH.read_text())["reference_simulator"]
    for r in rec.read_csv(waveform.SUMMARY_PATH):
        record = json.loads((waveform.EXTRACT_DIR / f"{r['config']}.json").read_text())
        long = (cycle.EVENTS_DIR / f"{r['config']}_{reference}.log").read_text().splitlines()
        for kind in "AO":
            wave = [e for e in record["events"] if e.startswith(kind)]
            assert wave == [e for e in long if e.startswith(kind)][:len(wave)], r["config"]


def test_workload_csv_is_regenerated_from_its_inputs():
    measured_rows, unmeasured = workload.load_measured(None)
    tick, assumed = workload.load_tick_and_assumed()
    revisions = workload.load_revisions(workload.current_rtl())
    rows = workload.build_rows(measured_rows, tick, assumed, workload.load_achieved(),
                               workload.load_common(), workload.load_closed_loops(), revisions)
    assert not unmeasured
    assert rows == rec.read_csv(workload.CSV_PATH), "stale: run python -m experiments.workload"


def test_readme_is_regenerated_from_the_results():
    assert cycle_readme.readme(cycle_readme.Sources()) == cycle_readme.README_PATH.read_text(), \
        "stale: run python -m experiments.cycle_readme"


def test_committed_text_results_hold_no_site_specific_content():
    out = cycle.OUT_DIR
    for path in sorted(p for p in out.rglob("*") if p.suffix in {".csv", ".json", ".md", ".log"}):
        assert rec.site_leaks(path.read_text()) == [], path.name


# --------------------------------------------------------------------------
# RTL
# --------------------------------------------------------------------------

@pytest.mark.rtl
@pytest.mark.cross_sim
@pytest.mark.parametrize("cfg", DEFAULTS, ids=str)
def test_measurement_stream_on_the_rtl(cfg, sim):
    burst = 64
    events = cycle.run_batch(cfg, cycle.commands(requests(burst + 1)), sim)
    row = cm.result_row(cfg, "default", sim, rtlsim.simulator_version(sim), events, burst)
    assert cm.row_ok(row), row
    assert row["measured_ii_steady_max"] == str(cfg.ii)


@pytest.mark.rtl
@pytest.mark.cross_sim
@pytest.mark.parametrize("cfg", DEFAULTS, ids=str)
def test_waveform_extract_on_the_rtl(cfg, sim, tmp_path, monkeypatch):
    monkeypatch.setattr(waveform, "VCD_DIR", tmp_path)
    events, vcd = waveform.simulate(cfg, sim, waveform.scenario(2))
    ex = wv.extract(vcd, events, events[-1].cycle)
    assert {"in_valid", "in_ready", "out_valid", "u_dp.valid_d1"} <= set(ex.values)
    accepts = [e.cycle for e in events if isinstance(e, Accept)]
    assert accepts[2] - accepts[1] == cfg.ii
    assert Path(tmp_path / f"{cfg.name}_{sim}.vcd").is_file()
