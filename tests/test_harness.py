"""Regression tests for the testbench, the simulator harness and the scoreboard.

    source env.sh && python -m pytest tests/test_harness.py -q

The scoreboard and protocol-handling tests need no simulator.  Tests marked
``rtl`` simulate the three default configurations (lut256, fold14, pipe14) and
their rotator counterparts (rfold14, rpipe14; docs/DESIGN.md section 9.4) on
VCS, and the ``sim="xrun"`` cases on Xcelium as well; their simulations are
started together in the background (see ``conftest.py``).
"""
from __future__ import annotations

import itertools
import json
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import pytest

import rtlsim
import scoreboard
from parkfx import DEFAULTS, Config, park_int, park_int_vec, trig_int
from rtlsim import Accept, Drained, Output, Reset, Stream, TbError

ROOT = Path(__file__).resolve().parents[1]
READY_FOLLOWS_VALID = ROOT / "tests" / "fixtures" / "park_core_ready_follows_valid.v"
UNKNOWN_OUTPUTS = ROOT / "tests" / "fixtures" / "park_core_unknown_outputs.v"
MANIFEST = json.loads((ROOT / "params" / "manifest.json").read_text())
SEEDS = MANIFEST["seeds"]
TOLERANCE = MANIFEST["accuracy_target_pu"] * (1 << 14)   # 0.01 p.u. in output codes

ONE = 1 << 14              # data code of +1.0
QUARTER = 1 << 14          # phase code of +90 degrees
LUT256, FOLD14 = Config.from_name("lut256"), Config.from_name("fold14")

ROTATORS = (Config("rfold", n_iter=14), Config("rpipe", n_iter=14))
on_defaults = pytest.mark.parametrize("cfg", (*DEFAULTS, *ROTATORS), ids=str)
on_vcs = pytest.mark.parametrize("sim", ["vcs"])
on_both_simulators = pytest.mark.parametrize("sim", rtlsim.SIMULATORS)


# --------------------------------------------------------------------------
# Scenarios and simulation jobs
# --------------------------------------------------------------------------

def _random_requests(rng: np.random.Generator, n: int, max_gap: int) -> list[tuple]:
    """``n`` requests over the full code ranges, modes mixed, gaps 0..max_gap."""
    mode = rng.integers(0, 2, n)
    theta = rng.integers(0, 1 << 16, n)
    x, y = rng.integers(-(1 << 15), 1 << 15, (2, n))
    gap = rng.integers(0, max_gap + 1, n)
    return [("T", *map(int, row)) for row in zip(mode, theta, x, y, gap)]


def protocol_scenario() -> dict[str, list[tuple]]:
    """The directed protocol run, as named segments of commands.

    Each segment is followed by a drain when the run is built, so the events
    split back into the same segments at the ``D`` events.
    """
    rng = np.random.default_rng(SEEDS["protocol"])
    near_axes = [(axis * QUARTER + delta) % (1 << 16) for axis in range(4) for delta in (-1, 0, 1)]
    vectors = [(0, 0), (ONE, 0), (0, ONE), (-ONE, 0), (0, -ONE), (ONE // 2, -ONE // 3)]
    # Modes alternate fastest; gaps cycle through 0, 1, 2 for bubbles.
    axes = [("T", mode, theta, x, y, i % 3) for i, (theta, (x, y), mode)
            in enumerate(itertools.product(near_axes, vectors, (0, 1)))]
    extremes = (-(1 << 15), (1 << 15) - 1)
    saturation = [("T", mode, theta, x, y, 0)
                  for theta in (0, 0x2000, 0x4000, 0x6000, 0xA000, 0xE000)
                  for x in extremes for y in extremes for mode in (0, 1)]
    # x or y = -2**15 times an odd coefficient puts a sum exactly on half an
    # output LSB, so these exercise the tie rule of the rounding.
    ties = [("T", mode, (0x0123 + k * 0x1000) % (1 << 16), x, y, 0)
            for k in range(16) for x, y in ((-(1 << 15), 0), (0, -(1 << 15))) for mode in (0, 1)]
    return {
        "reset": [("R", 2)],
        "single": [("I", 3), ("T", 0, 0, ONE, 0, 0)],
        "axes": axes,
        "saturation": saturation,
        "rounding_ties": ties,
        "burst": _random_requests(rng, 64, max_gap=0),
        "bubbles": _random_requests(rng, 64, max_gap=3),
        # The idle outlasts every default latency, so a request wrongly taken
        # during reset would deliver inside this segment.
        "x_command": [("X", 1, 0x1234, 1000, -1000, 3), ("I", 32)],
        "midflight_reset": (_random_requests(rng, 8, max_gap=0) + [("R", 1)]
                            + _random_requests(rng, 8, max_gap=2)),
    }


PROTOCOL = protocol_scenario()
PROTOCOL_REQUESTS = sum(cmd[0] == "T" for seg in PROTOCOL.values() for cmd in seg)


def run_protocol(cfg: Config, sim: str, extra_defines: dict | None = None) -> list[rtlsim.Event]:
    commands = [cmd for segment in PROTOCOL.values() for cmd in [*segment, ("D",)]]
    return rtlsim.run_batch(cfg, commands, sim=sim, extra_defines=extra_defines)


def segments(events: list[rtlsim.Event]) -> dict[str, list[rtlsim.Event]]:
    """Split a protocol run at its drains into the scenario's segments."""
    chunks, current = [], []
    for event in events:
        current.append(event)
        if isinstance(event, Drained):
            chunks.append(current)
            current = []
    assert len(chunks) == len(PROTOCOL) and not current
    return dict(zip(PROTOCOL, chunks))


def results_by_request(events: list[rtlsim.Event]) -> dict[tuple, tuple[int, int]]:
    """(mode, theta, x, y) -> (u, v) for a reset-free stretch of events."""
    accepts = [e for e in events if isinstance(e, Accept)]
    outputs = [e for e in events if isinstance(e, Output)]
    assert len(accepts) == len(outputs)
    return {(a.mode, a.theta, a.x, a.y): (o.u, o.v) for a, o in zip(accepts, outputs)}


STREAM_PER_MODE = 10_000


def stream_requests() -> tuple[np.ndarray, ...]:
    """Seeded random stream: 10,000 requests per mode, full code ranges, gaps 0..2."""
    rng = np.random.default_rng(SEEDS["random_regression"])
    n = 2 * STREAM_PER_MODE
    mode = rng.permutation(np.repeat([0, 1], STREAM_PER_MODE))
    theta = rng.integers(0, 1 << 16, n)
    x, y = rng.integers(-(1 << 15), 1 << 15, (2, n))
    gap = rng.integers(0, 3, n)
    return mode, theta, x, y, gap


def run_with_vcd(cfg: Config, sim: str) -> tuple[list[rtlsim.Event], str]:
    """One transaction with a VCD dump; returns the events and the VCD text."""
    with tempfile.TemporaryDirectory() as tmp:
        vcd = Path(tmp) / "wave.vcd"
        events = rtlsim.run_batch(cfg, ["R 2", "T 0 0 16384 0 0", "D"], sim=sim, vcd=vcd)
        return events, vcd.read_text()


def run_random_stream(cfg: Config, sim: str, extra_defines: dict | None = None) -> Stream:
    return rtlsim.run_stream(cfg, *stream_requests(), sim=sim, extra_defines=extra_defines)


def run_with_edge_timeout(cfg: Config, sim: str) -> list[rtlsim.Event]:
    """A second request offered while the folded engine is busy, and a drain,
    each given only 5 edges."""
    commands = ["R 2", "T 0 0 100 200 0", "T 0 0 300 400 0", "D"]
    return rtlsim.run_batch(cfg, commands, sim=sim, edge_timeout=5, allow_errors=True)


def run_unknown_outputs(cfg: Config, sim: str) -> list[rtlsim.Event]:
    """A stand-in netlist whose in_ready and out_valid are X on every edge: one
    request (abandoned after 5 edges) and 40 idle edges, 45 edges with X."""
    return rtlsim.run_batch(cfg, ["R 2", "T 0 0 100 200 0", "I 40", "D"], sim=sim,
                            gls_netlist=UNKNOWN_OUTPUTS, edge_timeout=5, allow_errors=True)


def run_ready_follows_valid(cfg: Config, sim: str) -> list[rtlsim.Event]:
    """A stand-in netlist whose in_ready is in_valid, compiled like a gate-level
    netlist: one request, a short idle and a drain that times out."""
    commands = ["R 2", "T 0 0 100 200 0", "I 2", "D"]
    return rtlsim.run_batch(cfg, commands, sim=sim, gls_netlist=READY_FOLLOWS_VALID,
                            edge_timeout=5, allow_errors=True)


def run_ready_follows_valid_probe_off(cfg: Config, sim: str) -> list[rtlsim.Event]:
    """The same run with the probe switched off by its plusarg, passed through
    the harness's public run_args (docs/DESIGN.md 5)."""
    commands = ["R 2", "T 0 0 100 200 0", "I 2", "D"]
    return rtlsim.run_batch(cfg, commands, sim=sim, gls_netlist=READY_FOLLOWS_VALID,
                            edge_timeout=5, allow_errors=True, run_args=["+probe=0"])


def open_session_with_short_timeout(cfg: Config, sim: str) -> rtlsim.RtlSession:
    return rtlsim.RtlSession(cfg, sim, timeout=2.0)


# Background simulations, keyed by the fixture that consumes them; each runs
# as fn(cfg, sim) for the cfg and sim parameters of the tests using it.
SIM_JOBS = {
    "protocol_events": run_protocol,
    "session": rtlsim.RtlSession,
    "killed_session": rtlsim.RtlSession,
    "short_timeout_session": open_session_with_short_timeout,
    "random_stream": run_random_stream,
    "timeout_events": run_with_edge_timeout,
    "vcd_run": run_with_vcd,
    "ready_follows_valid_events": run_ready_follows_valid,
    "ready_follows_valid_probe_off_events": run_ready_follows_valid_probe_off,
    "unknown_outputs_events": run_unknown_outputs,
}


@pytest.fixture
def protocol_events(sim_jobs, cfg, sim):
    return sim_jobs.get("protocol_events", cfg, sim)


@pytest.fixture
def protocol_report(protocol_events, cfg):
    return scoreboard.check_events(cfg, protocol_events)


@pytest.fixture
def session(sim_jobs, cfg, sim):
    return sim_jobs.get("session", cfg, sim)


@pytest.fixture
def killed_session(sim_jobs, cfg, sim):
    return sim_jobs.get("killed_session", cfg, sim)


@pytest.fixture
def short_timeout_session(sim_jobs, cfg, sim):
    return sim_jobs.get("short_timeout_session", cfg, sim)


@pytest.fixture
def random_stream(sim_jobs, cfg, sim):
    return sim_jobs.get("random_stream", cfg, sim)


@pytest.fixture
def timeout_events(sim_jobs, cfg, sim):
    return sim_jobs.get("timeout_events", cfg, sim)


@pytest.fixture
def vcd_run(sim_jobs, cfg, sim):
    return sim_jobs.get("vcd_run", cfg, sim)


@pytest.fixture
def ready_follows_valid_events(sim_jobs, cfg, sim):
    return sim_jobs.get("ready_follows_valid_events", cfg, sim)


@pytest.fixture
def ready_follows_valid_probe_off_events(sim_jobs, cfg, sim):
    return sim_jobs.get("ready_follows_valid_probe_off_events", cfg, sim)


# --------------------------------------------------------------------------
# Scoreboard on hand-made event logs (no simulator)
# --------------------------------------------------------------------------

FWD_90 = (0, QUARTER, ONE, 0)      # forward at +90 deg: (1, 0) -> (0, -1)
INV_90 = (1, QUARTER, ONE, 0)      # inverse at +90 deg: (1, 0) -> (0, +1)


def clean_log() -> list[rtlsim.Event]:
    """Two back-to-back lut256 transactions, delivered 4 edges later."""
    return [Reset(0), Reset(1),
            Accept(2, 0, *FWD_90), Accept(3, 1, *INV_90),
            Output(6, 0, -ONE), Output(7, 0, ONE), Drained(7)]


def test_assumptions_of_the_hand_made_logs():
    assert LUT256.latency == 4 and FOLD14.latency == 18 and FOLD14.ii == 15
    assert park_int(LUT256, *FWD_90)[:2] == (0, -ONE)
    assert park_int(LUT256, *INV_90)[:2] == (0, ONE)


def test_scoreboard_accepts_a_clean_log():
    report = scoreboard.check_events(LUT256, clean_log())
    report.assert_ok()
    assert (report.accepted, report.delivered, report.flushed) == (2, 2, 0)
    assert report.latencies.tolist() == [4, 4]
    assert report.intervals.tolist() == [1]


def test_scoreboard_reports_a_mismatch_with_context():
    log = clean_log()
    log[4] = Output(6, 1, -ONE)
    report = scoreboard.check_events(LUT256, log)
    assert not report.ok
    [bad] = report.mismatches
    assert (bad.txn.seq, bad.txn.expected, bad.got) == (0, (0, -ONE), (1, -ONE))
    text = str(bad)
    for detail in ("seq 0", "mode 0", f"theta {QUARTER}", f"x {ONE}", "y 0",
                   f"expected (u, v) = (0, {-ONE})", f"got (1, {-ONE})", "edge 6"):
        assert detail in text
    assert not (report.lost or report.unexpected or report.stale or report.latency_errors)


def test_scoreboard_reports_a_lost_transaction():
    log = [e for e in clean_log() if e != Output(7, 0, ONE)]
    report = scoreboard.check_events(LUT256, log)
    assert [t.seq for t in report.lost] == [1]
    assert (report.delivered, report.flushed) == (1, 0)
    assert not report.ok


def test_scoreboard_reports_a_result_missing_before_a_reset_as_lost():
    """A reset after the output edge does not excuse a missing output: the
    transaction is lost, not flushed.  One due at the reset edge itself is
    flushed (a result sampled at a reset edge is not delivered)."""
    accept = Accept(2, 0, *FWD_90)                  # due at edge 2 + 4 = 6
    for reset_edge, lost, flushed in ((9, 1, 0), (7, 1, 0), (6, 0, 1), (3, 0, 1)):
        report = scoreboard.check_events(LUT256, [Reset(0), Reset(1), accept, Reset(reset_edge),
                                                  Drained(reset_edge)])
        assert (len(report.lost), report.flushed) == (lost, flushed), reset_edge
        assert report.ok == (lost == 0)


def test_scoreboard_checks_a_stretch_cut_after_a_drain():
    """A segment of a longer run starts at a later sequence number."""
    stretch = [Accept(9, 5, *FWD_90), Output(13, 0, -ONE), Drained(13)]
    scoreboard.check_events(LUT256, stretch, first_seq=5).assert_ok()
    assert scoreboard.check_events(LUT256, stretch).protocol_errors


def test_scoreboard_reports_a_mismatch_in_v_alone():
    log = clean_log()
    log[5] = Output(7, 0, ONE - 1)
    report = scoreboard.check_events(LUT256, log)
    [bad] = report.mismatches
    assert (bad.txn.seq, bad.got) == (1, (0, ONE - 1))
    assert not report.ok


def test_scoreboard_reports_a_duplicate_output():
    log = clean_log()
    log.insert(6, Output(8, 0, ONE))
    report = scoreboard.check_events(LUT256, log)
    assert report.unexpected == [Output(8, 0, ONE)]
    assert not (report.mismatches or report.lost or report.stale)
    assert not report.ok


def test_scoreboard_flushes_on_reset_and_reports_stale_results():
    log = [Reset(0), Reset(1),
           Accept(2, 0, *FWD_90), Accept(3, 1, *INV_90),
           Reset(4),
           Output(6, 0, -ONE),                      # escaped the flush
           Accept(7, 2, *INV_90), Output(11, 0, ONE), Drained(11)]
    report = scoreboard.check_events(LUT256, log)
    assert report.flushed == 2
    assert report.stale == [Output(6, 0, -ONE)]
    assert report.delivered == 1 and report.latencies.tolist() == [4]
    assert not (report.lost or report.unexpected or report.mismatches)
    assert not report.ok
    without_stale = [e for e in log if e != Output(6, 0, -ONE)]
    scoreboard.check_events(LUT256, without_stale).assert_ok()


def test_scoreboard_reports_a_wrong_latency():
    log = clean_log()
    log[4:7] = [Output(7, 0, -ONE), Output(8, 0, ONE), Drained(8)]
    report = scoreboard.check_events(LUT256, log)
    assert [d.txn.seq for d in report.latency_errors] == [0, 1]
    assert report.latencies.tolist() == [5, 5]
    assert not (report.mismatches or report.lost)
    assert not report.ok


def test_scoreboard_reports_testbench_and_protocol_errors():
    log = clean_log()
    log.insert(-1, TbError("drain timeout"))
    log[3] = Accept(3, 2, *INV_90)                  # seq skips 1
    report = scoreboard.check_events(LUT256, log)
    assert report.tb_errors == ["drain timeout"]
    assert len(report.protocol_errors) == 1 and "seq should be 1" in report.protocol_errors[0]


def test_scoreboard_failure_message_names_every_problem():
    log = clean_log()
    log[4] = Output(6, 1, -ONE)
    del log[5]
    with pytest.raises(AssertionError) as failure:
        scoreboard.check_events(LUT256, log).assert_ok()
    message = str(failure.value)
    assert "mismatches: 1" in message and "lost: 1" in message and "seq 1" in message


def test_check_stream_reports_values_and_latency():
    mode = np.array([0, 1, 0])
    theta = np.array([0, QUARTER, 123])
    x = np.array([ONE, ONE, -500])
    y = np.array([0, 0, 700])
    u, v = park_int_vec(FOLD14, mode, theta, x, y)[:2]
    accept = np.array([2, 17, 32])
    good = Stream(accept, accept + FOLD14.latency, u, v)
    report = scoreboard.check_stream(FOLD14, mode, theta, x, y, good)
    report.assert_ok()
    assert report.intervals.tolist() == [15, 15]

    bad = Stream(accept, accept + np.array([18, 19, 18]), u, v + np.array([0, 0, 1]))
    report = scoreboard.check_stream(FOLD14, mode, theta, x, y, bad)
    assert [d.txn.seq for d in report.mismatches] == [2]
    assert [d.txn.seq for d in report.latency_errors] == [1]


def test_reports_keep_the_accepted_requests_and_count_their_coverage():
    report = scoreboard.check_events(LUT256, clean_log())
    assert report.requests.tolist() == [list(FWD_90), list(INV_90)]
    # 45 degrees: cos = sin = 46341 is odd, so x = -2**15 puts the forward u
    # sum (x cos) on a negative tie and the v sum (-x sin) on a positive one.
    c45 = trig_int(LUT256, 0x2000)
    assert c45 == (46341, 46341)
    counts = scoreboard.coverage(LUT256, [[0, 0x2000, -(1 << 15), 0], [1, 0, (1 << 15) - 1, 0],
                                          [0, 0x2000, -(1 << 15), -(1 << 15)]])
    assert counts == {"mode0": 2, "mode1": 1, "clipped": 1, "ties_u_pos": 0, "ties_u_neg": 1,
                      "ties_v_pos": 1, "ties_v_neg": 0}


# --------------------------------------------------------------------------
# Command and event handling (no simulator)
# --------------------------------------------------------------------------

def test_event_lines_parse_and_print_back():
    lines = ["A 2 0 1 65535 -32768 32767", "O 6 -5 7", "Z 0", "D 9", "E drain timeout: 1 left"]
    events = rtlsim.parse_events(lines)
    assert events == [Accept(2, 0, 1, 65535, -32768, 32767), Output(6, -5, 7), Reset(0),
                      Drained(9), TbError("drain timeout: 1 left")]
    assert [str(e) for e in events] == lines
    for bad in ("A 1 2 3", "Q 1", "O x 1 2"):
        with pytest.raises(rtlsim.RtlSimError):
            rtlsim.parse_event(bad)


def test_commands_are_checked_before_sending():
    assert rtlsim.format_command(("T", 1, 0xFFFF, -0x8000, 0x7FFF, 0)) == "T 1 65535 -32768 32767 0"
    assert rtlsim.format_command("R 2") == "R 2"
    assert rtlsim.format_command(("D",)) == "D"
    assert rtlsim.format_command("V 1 4 -5 6 2") == "V 1 4 -5 6 2"
    for bad in (("T", 2, 0, 0, 0, 0), ("T", 0, 1 << 16, 0, 0, 0), ("X", 0, 0, 1 << 15, 0, 1),
                ("T", 0, 0, 0, 0, -1), ("R", 0), ("X", 0, 0, 0, 0, 0), ("V", 0, 0, 0, 0, 0),
                ("V", 0, 0, 0, 1 << 15, 1), ("I", 1, 2),
                ("T", 0, 0, 0.5, 0, 0), ("W", 1), ()):
        with pytest.raises(ValueError):
            rtlsim.format_command(bad)


def test_run_batch_raises_on_testbench_errors(monkeypatch):
    canned = b"Z 0\nE drain timeout: 1 accepted transaction(s) outstanding\nD 9\n"
    monkeypatch.setattr(rtlsim, "_simulate", lambda *args: canned)
    with pytest.raises(rtlsim.RtlSimError, match="drain timeout"):
        rtlsim.run_batch(LUT256, ["R 1", "D"])
    events = rtlsim.run_batch(LUT256, ["R 1", "D"], allow_errors=True)
    assert events[1] == TbError("drain timeout: 1 accepted transaction(s) outstanding")


def test_only_a_refused_license_starts_a_retry(monkeypatch, tmp_path):
    """The lines with which VCS (run and compile) and Xcelium report a license
    they could not check out are recognised, in the simulator log or on the
    console; other failures are not retried."""
    monkeypatch.setattr(rtlsim, "LICENSE_PAUSE", 0.0)
    refused = ["Cannot connect to the license server.\nRetrying request.....\n\n"
               " Failed to obtain license...\nNote: Use +vcs+lic+wait to queue for license\n",
               "***Error: Unable to checkout license for VCS\n",
               "xmsim: *F,NOLICN: Unable to checkout license for the simulation.\n"]
    other = ["Error-[SE] Syntax error\n", "Fatal: tb_park_core: +cmd=<path> is required\n",
             "xmelab: *E,CUVMUR: instance of module/UDP not found\n"]
    for k, text in enumerate(refused + other):
        for name in ("sim.log", rtlsim.CONSOLE_LOG):
            run = tmp_path / f"{k}-{name}"
            run.mkdir()
            (run / name).write_text(text)
            assert rtlsim._retry_license(run / "sim.log", 1) == (k < len(refused)), (name, text)
    assert not rtlsim._retry_license(run / "sim.log", rtlsim.LICENSE_RETRIES + 1)


def test_run_reports_the_console_when_the_simulator_never_starts(monkeypatch, tmp_path):
    """A simulator that fails before opening its -l log (no license, say) only
    says why on its console; the error must carry that text."""
    fake = tmp_path / "simv"
    fake.write_text("#!/bin/sh\necho 'Failed to obtain license'\nexit 255\n")
    fake.chmod(0o755)
    monkeypatch.setattr(rtlsim, "build", lambda *args, **kwargs: fake)
    monkeypatch.setattr(rtlsim, "RUN_ROOT", tmp_path / "run")
    monkeypatch.setattr(rtlsim, "LICENSE_PAUSE", 0.01)      # retried, then reported
    with pytest.raises(rtlsim.RtlSimError,
                       match=r"(?s)exit 255.*sim.log is missing.*Failed to obtain license"):
        rtlsim.run_batch(LUT256, ["R 1", "D"])


# The stand-in simulator: a shell script starting Python on FLAKY_LICENSE_SIMV
# (a "#!<python>" line would break where the interpreter's path is longer than
# the kernel's limit for that line, 127 bytes on older Linux).
FLAKY_LICENSE_SIMV = """import sys
from pathlib import Path
marker = Path({marker!r})
if not marker.exists():
    marker.write_text("")
    print("Error: Failed to obtain license")
    sys.exit(255)
args = sys.argv[1:]
rsp = next(a[len("+rsp="):] for a in args if a.startswith("+rsp="))
Path(rsp).write_text("Z 0\\nD 0\\n")
Path(args[args.index("-l") + 1]).write_text("simulation ran\\n")
"""


def test_run_retries_a_failed_license_checkout(monkeypatch, tmp_path):
    fake, script = tmp_path / "simv", tmp_path / "simv.py"
    script.write_text(FLAKY_LICENSE_SIMV.format(marker=str(tmp_path / "tried")))
    fake.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
    fake.chmod(0o755)
    monkeypatch.setattr(rtlsim, "build", lambda *args, **kwargs: fake)
    monkeypatch.setattr(rtlsim, "RUN_ROOT", tmp_path / "run")
    monkeypatch.setattr(rtlsim, "LICENSE_PAUSE", 0.01)
    assert rtlsim.run_batch(LUT256, ["R 1", "D"]) == [Reset(0), Drained(0)]
    assert list((tmp_path / "run").iterdir()) == []          # the failed try left nothing


def test_run_stream_pairs_events_and_detects_losses(monkeypatch):
    requests = (np.array([0, 1]), np.array([QUARTER, QUARTER]), np.array([ONE, ONE]),
                np.array([0, 0]))
    complete = (b"Z 0\nZ 1\nA 2 0 0 16384 16384 0\nA 3 1 1 16384 16384 0\n"
                b"O 6 0 -16384\nO 7 0 16384\nD 7\n")
    monkeypatch.setattr(rtlsim, "_simulate", lambda *args: complete)
    stream = rtlsim.run_stream(LUT256, *requests)
    assert stream.accept_cycle.tolist() == [2, 3] and stream.output_cycle.tolist() == [6, 7]
    assert stream.u.tolist() == [0, 0] and stream.v.tolist() == [-ONE, ONE]

    monkeypatch.setattr(rtlsim, "_simulate", lambda *args: complete.replace(b"O 7 0 16384\n", b""))
    with pytest.raises(rtlsim.RtlSimError, match="2 accepted, 1 delivered"):
        rtlsim.run_stream(LUT256, *requests)

    spurious = complete + b"O 10 0 16384\nD 15\n"          # in the quiet tail after the drain
    monkeypatch.setattr(rtlsim, "_simulate", lambda *args: spurious)
    with pytest.raises(rtlsim.RtlSimError, match="2 accepted, 3 delivered"):
        rtlsim.run_stream(LUT256, *requests)


# An absolute path (not preceded by a word character, as in "1/2" or
# "build/vcs"), and a license server written port@host.
SITE_PATH = re.compile(r"(?<![\w.<>~-])/(?!/)[\w.+-]+/[\w.+/-]*")
LICENSE_SERVER = re.compile(r"\b\d{2,5}@[A-Za-z][\w.-]*")


def test_recorded_results_name_no_site_paths_or_hosts():
    """results/tests is published: no absolute path (which would carry the
    site layout and user name), license server or name of this host."""
    host = socket.gethostname().split(".")[0]
    for path in sorted((ROOT / "results" / "tests").iterdir()):
        text = path.read_text()
        assert not SITE_PATH.findall(text), (path.name, SITE_PATH.findall(text)[:3])
        assert not LICENSE_SERVER.findall(text), (path.name, LICENSE_SERVER.findall(text)[:3])
        assert len(host) < 3 or host not in text, path.name


def test_portable_log_replaces_this_machines_locations():
    """scripts/portable_log.py, the filter of `make test`'s log."""
    lines = [f"platform linux -- Python -- {sys.executable}",
             f'  File "{sys.base_prefix}/lib/python3/concurrent/futures/thread.py", line 59',
             f"{sys.prefix}/lib/site-packages/_pytest/runner.py:341: in from_call",
             f"rootdir: {ROOT}", f"{ROOT}/tests/test_harness.py:1: kept {ROOT}/build/run/x"]
    result = subprocess.run([sys.executable, str(ROOT / "scripts" / "portable_log.py")],
                            input="\n".join(lines) + "\n", capture_output=True, text=True,
                            check=True)
    assert not SITE_PATH.findall(result.stdout), result.stdout
    assert result.stdout.splitlines()[-2:] == ["rootdir: .",
                                               "./tests/test_harness.py:1: kept ./build/run/x"]


def test_site_path_pattern():
    assert SITE_PATH.findall("-- /opt/x/.venv/bin/python") == ["/opt/x/.venv/bin/python"]
    assert SITE_PATH.findall("kept ./build/run/vcs-lut256-1 and 1/2 code, build/vcs/<config>") == []
    assert LICENSE_SERVER.findall("SNPSLMD 27000@lic-host.example") == ["27000@lic-host.example"]


# --------------------------------------------------------------------------
# RTL: directed protocol run
# --------------------------------------------------------------------------

@pytest.mark.rtl
@on_both_simulators
@on_defaults
def test_protocol_run_passes_the_scoreboard(protocol_report, sim, cfg):
    protocol_report.assert_ok()
    assert protocol_report.accepted == PROTOCOL_REQUESTS
    assert set(protocol_report.latencies.tolist()) == {cfg.latency}


@pytest.mark.rtl
@on_vcs
@on_defaults
def test_signs_at_plus_90_degrees(protocol_events, sim, cfg):
    axes = results_by_request(segments(protocol_events)["axes"])
    forward, inverse = axes[FWD_90], axes[INV_90]
    if cfg.arch == "lut":                           # LUT axes are exact
        assert (forward, inverse) == ((0, -ONE), (0, ONE))
    assert abs(forward[0]) <= TOLERANCE and abs(forward[1] + ONE) <= TOLERANCE
    assert abs(inverse[0]) <= TOLERANCE and abs(inverse[1] - ONE) <= TOLERANCE


@pytest.mark.rtl
@on_vcs
@on_defaults
def test_saturation_cases_are_exercised(protocol_events, sim, cfg):
    requests = [cmd[1:5] for cmd in PROTOCOL["saturation"]]
    clamped = sum(any(park_int(cfg, *req)[2:]) for req in requests)
    assert clamped >= len(requests) // 4
    got = results_by_request(segments(protocol_events)["saturation"])
    assert all(got[req] == park_int(cfg, *req)[:2] for req in map(tuple, requests))


# The ties of the coefficient datapath; the rotator cores round elsewhere, and
# tests/test_rotator.py drives their ties.
@pytest.mark.rtl
@on_vcs
@pytest.mark.parametrize("cfg", DEFAULTS, ids=str)
def test_rounding_ties_of_both_signs_are_exercised(protocol_events, sim, cfg):
    tie_signs = set()
    for _, mode, theta, x, y, _ in PROTOCOL["rounding_ties"]:
        c, s = trig_int(cfg, theta)
        sums = (x * c - y * s, x * s + y * c) if mode else (x * c + y * s, y * c - x * s)
        tie_signs |= {np.sign(total) for total in sums if total % (1 << 16) == 1 << 15}
    assert tie_signs == {-1, 1}
    got = results_by_request(segments(protocol_events)["rounding_ties"])
    assert all(got[tuple(cmd[1:5])] == park_int(cfg, *cmd[1:5])[:2]
               for cmd in PROTOCOL["rounding_ties"])


@pytest.mark.rtl
@on_vcs
@on_defaults
def test_isolated_latency(protocol_events, sim, cfg):
    events = segments(protocol_events)["single"]
    [accept] = [e for e in events if isinstance(e, Accept)]
    [output] = [e for e in events if isinstance(e, Output)]
    assert output.cycle - accept.cycle == cfg.latency
    assert events[-1] == Drained(output.cycle)


@pytest.mark.rtl
@on_vcs
@on_defaults
def test_burst_initiation_interval(protocol_events, sim, cfg):
    events = segments(protocol_events)["burst"]
    accepts = [e.cycle for e in events if isinstance(e, Accept)]
    assert len(accepts) == len(PROTOCOL["burst"])
    assert set(np.diff(accepts).tolist()) == {cfg.ii}


@pytest.mark.rtl
@on_vcs
@on_defaults
def test_request_during_reset_is_not_accepted(protocol_events, protocol_report, sim, cfg):
    events = segments(protocol_events)["x_command"]
    assert [type(e) for e in events] == [Reset, Reset, Reset, Drained]
    assert events[-1].cycle == events[-2].cycle + 32
    assert not (protocol_report.stale or protocol_report.unexpected)


@pytest.mark.rtl
@on_vcs
@on_defaults
def test_midflight_reset_discards_outstanding_work(protocol_events, protocol_report, sim, cfg):
    events = segments(protocol_events)["midflight_reset"]
    reset_at = next(i for i, e in enumerate(events) if isinstance(e, Reset))
    before, after = events[:reset_at], events[reset_at:]
    in_flight = (sum(isinstance(e, Accept) for e in before)
                 - sum(isinstance(e, Output) for e in before))
    assert in_flight > 0
    assert protocol_report.flushed == in_flight     # the only reset with work in flight
    assert sum(isinstance(e, Accept) for e in after) == sum(isinstance(e, Output) for e in after) > 0
    protocol_report.assert_ok()                     # nothing stale, lost or extra


@pytest.mark.rtl
@pytest.mark.parametrize("sim", ["xrun"])
@on_defaults
def test_xcelium_events_equal_vcs_events(sim_jobs, sim, cfg):
    assert sim_jobs.get("protocol_events", cfg, "xrun") == sim_jobs.get("protocol_events", cfg, "vcs")


# --------------------------------------------------------------------------
# RTL: persistent session, stream fast path, testbench timeouts
# --------------------------------------------------------------------------

@pytest.mark.rtl
@on_both_simulators
@on_defaults
def test_session_matches_oracle_one_by_one(session, sim, cfg):
    rng = np.random.default_rng(SEEDS["random_regression"])
    with session as rtl:
        for seq in range(300):
            if seq == 150:
                rtl.reset(3)
                rtl.idle(5)
            mode = seq % 2
            theta, x, y = int(rng.integers(1 << 16)), *map(int, rng.integers(-(1 << 15), 1 << 15, 2))
            result = rtl.transact(mode, theta, x, y)
            expected = park_int(cfg, mode, theta, x, y)[:2]
            assert (result.u, result.v) == expected, \
                f"seq {seq}: mode {mode} theta {theta} x {x} y {y}: {result} != {expected}"
            assert result.seq == seq and result.latency == cfg.latency
    scoreboard.check_events(cfg, session.events).assert_ok()


@pytest.mark.rtl
@on_vcs
@on_defaults
def test_random_stream_matches_oracle(random_stream, sim, cfg):
    mode, theta, x, y, _ = stream_requests()
    report = scoreboard.check_stream(cfg, mode, theta, x, y, random_stream)
    report.assert_ok()
    assert report.accepted == 2 * STREAM_PER_MODE
    assert report.intervals.min() == cfg.ii


@pytest.mark.rtl
@on_both_simulators
@pytest.mark.parametrize("cfg", [LUT256], ids=str)
def test_vcd_dump_covers_testbench_and_dut(vcd_run, sim, cfg):
    events, vcd = vcd_run
    assert [type(e) for e in events] == [Reset, Reset, Accept, Output, Drained]
    for scope in ("tb_park_core", "dut", "u_dp", "u_rom_a"):
        assert f"$scope module {scope} $end" in vcd
    for signal in ("in_valid", "out_valid", "p_xc", "valid_l1"):
        assert f" {signal} $end" in vcd or f" {signal} [" in vcd


@pytest.mark.rtl
@on_both_simulators
@pytest.mark.parametrize("cfg", [LUT256], ids=str)
def test_testbench_reports_in_ready_following_in_valid(ready_follows_valid_events, sim, cfg):
    """docs/DESIGN.md 4.1: in_ready must not depend combinationally on in_valid.
    The probe reports a violation once, before the first edge; every run of
    the real RTL (all other tests) must not report it."""
    errors = [e.text for e in ready_follows_valid_events if isinstance(e, TbError)]
    probe = [text for text in errors if "in_ready follows in_valid" in text]
    assert probe == ["in_ready follows in_valid combinationally before edge 1"]


@pytest.mark.rtl
@on_both_simulators
@pytest.mark.parametrize("cfg", [LUT256], ids=str)
def test_the_probe_plusarg_switches_the_probe_off(ready_follows_valid_probe_off_events, sim, cfg):
    """+probe=0, passed as a run argument, silences the probe on the same
    stand-in netlist (the run's other error, the abandoned drain, remains)."""
    errors = [e.text for e in ready_follows_valid_probe_off_events if isinstance(e, TbError)]
    assert not [text for text in errors if "in_ready follows in_valid" in text]
    assert errors, "the stand-in's drain still times out"


def test_gate_level_build_directory_does_not_depend_on_the_checkout_location(tmp_path, monkeypatch):
    """results/gls records quote the harness's gate-level build directory, so
    its name must be the same in every checkout of the repository: the
    netlist's digest is of its repository-relative path."""
    names = []
    for checkout in (tmp_path / "a", tmp_path / "b" / "deeper"):
        netlist = checkout / "build" / "syn" / "gls" / "lut256" / "park_core.v"
        netlist.parent.mkdir(parents=True)
        netlist.write_text("module park_core; endmodule\n")
        monkeypatch.setattr(rtlsim, "ROOT", checkout)
        monkeypatch.setattr(rtlsim, "BUILD_ROOT", checkout / "build")
        names.append(rtlsim.build_dir(LUT256, "vcs", netlist).name)
        other = checkout / "build" / "syn" / "gls" / "fold14" / "park_core.v"
        assert rtlsim.build_dir(LUT256, "vcs", other).name != names[-1]
    assert names[0] == names[1] and names[0].startswith("lut256-gls-")
    outside = tmp_path / "elsewhere.v"
    assert rtlsim._portable_path(outside) == str(outside.resolve())


def test_extra_compile_and_run_arguments_reach_the_command_lines(tmp_path, monkeypatch):
    """The harness's public compile_args and run_args (docs/DESIGN.md 6): appended
    to the compile or elaboration and to every run, a build with compile
    arguments in a directory of its own, a single string refused."""
    monkeypatch.setenv("SAED32_ROOT", str(tmp_path))
    for sim in rtlsim.SIMULATORS:
        plain = rtlsim._compile_command(LUT256, sim, tmp_path, None)[0]
        extra = rtlsim._compile_command(LUT256, sim, tmp_path, None, compile_args=["-a", "b"])[0]
        assert extra == [*plain, "-a", "b"]
        run = rtlsim._run_command(sim, tmp_path, ["+cmd=c"], tmp_path / "l", ["+probe=0"])
        assert run[-1] == "+probe=0" or run[run.index("+probe=0") - 1] in ("+cmd=c",)
        assert "+probe=0" in run
        assert (rtlsim.build_dir(LUT256, sim, compile_args=["-a"])
                != rtlsim.build_dir(LUT256, sim))
        assert rtlsim.build_dir(LUT256, sim, compile_args=[]) == rtlsim.build_dir(LUT256, sim)
        compile_zero, run_zero = rtlsim.INITIAL_ZERO[sim]
        assert compile_zero and isinstance(compile_zero, tuple) and isinstance(run_zero, tuple)
    with pytest.raises(TypeError):
        rtlsim._compile_command(LUT256, "vcs", tmp_path, None, compile_args="+vcs+initreg+random")


@pytest.fixture
def unknown_outputs_events(sim_jobs, cfg, sim):
    return sim_jobs.get("unknown_outputs_events", cfg, sim)


@pytest.mark.rtl
@on_both_simulators
@pytest.mark.parametrize("cfg", [LUT256], ids=str)
def test_testbench_reports_unknown_values_a_bounded_number_of_times(unknown_outputs_events,
                                                                    sim, cfg):
    """docs/DESIGN.md 5: a netlist that never leaves X gets 8 unknown-value
    reports and one more line saying that later ones go unreported (it once
    gave one line per edge, 22 GB for a long stream).  The run still fails:
    the scoreboard counts the E events, and the run functions the gate-level
    regression (tests/test_gls.py) calls raise on them."""
    errors = [e.text for e in unknown_outputs_events if isinstance(e, TbError)]
    unknown = [t for t in errors if t.startswith("unknown value on in_ready or out_valid")]
    assert unknown == [f"unknown value on in_ready or out_valid at edge {k}" for k in range(2, 10)]
    assert [t for t in errors if t.startswith("unknown values reported")] == [
        "unknown values reported 8 times; those from edge 10 on are not reported"]
    assert len(errors) == 8 + 1 + 1                 # and the abandoned request
    assert isinstance(unknown_outputs_events[-1], Drained)
    assert len(scoreboard.check_events(cfg, unknown_outputs_events).tb_errors) == len(errors)
    assert not scoreboard.check_events(cfg, unknown_outputs_events).ok
    with pytest.raises(rtlsim.RtlSimError, match="unknown value on in_ready or out_valid"):
        rtlsim.run_batch(cfg, ["R 2", "T 0 0 100 200 0", "D"], sim=sim,
                         gls_netlist=UNKNOWN_OUTPUTS, edge_timeout=5)


@pytest.mark.rtl
@on_vcs
@pytest.mark.parametrize("cfg", [FOLD14], ids=str)
def test_testbench_gives_up_after_edge_timeout(timeout_events, sim, cfg):
    errors = [e.text for e in timeout_events if isinstance(e, TbError)]
    assert len(errors) == 2
    assert errors[0].startswith("request not accepted within 5 edges")
    assert errors[1].startswith("drain timeout: 1 accepted transaction(s) outstanding after 5 edges")
    assert isinstance(timeout_events[-1], Drained)


@pytest.mark.rtl
@on_vcs
@pytest.mark.parametrize("cfg", [LUT256], ids=str)
def test_session_detects_a_dead_simulator(killed_session, sim, cfg):
    rtl = killed_session
    rtl.transact(0, 0, ONE, 0)
    rtl._res.proc.kill()                            # white box: kill it behind the session's back
    start = time.monotonic()
    with pytest.raises(rtlsim.RtlSimError, match="exited"):
        rtl.transact(0, 0, ONE, 0)
    assert time.monotonic() - start < 5
    assert (rtl.run_dir / "sim.log").exists() and not (rtl.run_dir / "cmd.pipe").exists()
    shutil.rmtree(rtl.run_dir)


@pytest.mark.rtl
@on_vcs
@pytest.mark.parametrize("cfg", [LUT256], ids=str)
def test_session_times_out_instead_of_hanging(short_timeout_session, sim, cfg):
    rtl = short_timeout_session
    start = time.monotonic()
    with pytest.raises(rtlsim.RtlTimeout):
        rtl.idle(1 << 30)                           # far longer than the 2 s reply timeout
    assert time.monotonic() - start < 5
    with pytest.raises(rtlsim.RtlSimError, match="exited"):
        rtl.idle(1)                                 # the simulator was stopped
    shutil.rmtree(rtl.run_dir)
