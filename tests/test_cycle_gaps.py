"""Tests of the random-gap and reset experiment (experiments/cycle_gaps.py).

    source env.sh && python -m pytest tests/test_cycle_gaps.py -q

The fast tests drive the metrics with event logs that a small model of the
testbench and of the core's handshake produces from the command stream (no
simulator), including cores that break the handshake, and check that the
committed files in results/cycle/ are what the script computes from the
committed logs.  Tests marked ``rtl`` run a short gap stream on the RTL.
"""
from __future__ import annotations

import json

import numpy as np
import pytest

import rtlsim
from experiments import cycle
from experiments import cycle_gaps as g
from experiments import cycle_metrics as cm
from experiments import cycle_record as rec
from parkfx import Config, park_int
from rtlsim import Accept, Drained, Output, Reset

FOLD14, PIPE14, RFOLD14 = (Config.from_name(n) for n in ("fold14", "pipe14", "rfold14"))


# --------------------------------------------------------------------------
# A model of the testbench and of a core with a given latency and II
# --------------------------------------------------------------------------

def model_events(cfg: Config, cmds: list[tuple], latency: int | None = None,
                 ii: int | None = None, ready_after_reset: int = 0) -> list[rtlsim.Event]:
    """The event log the testbench would write for ``cmds`` on a core that
    accepts a request ``ii`` edges after the previous one at the earliest and
    delivers it ``latency`` edges after acceptance; a reset discards what is in
    flight and leaves ``in_ready`` low for ``ready_after_reset`` edges."""
    latency = cfg.latency if latency is None else latency
    ii = cfg.ii if ii is None else ii
    events: list[rtlsim.Event] = []
    end, ready_at, seq = -1, 0, 0
    pending: list[tuple[int, int, int]] = []   # (output edge, u, v)

    def emit_outputs(upto: int) -> None:
        nonlocal pending
        for edge, u, v in sorted(p for p in pending if p[0] <= upto):
            events.append(Output(edge, u, v))
        pending = [p for p in pending if p[0] > upto]

    for c in cmds:
        if c[0] == "R":
            for _ in range(c[1]):
                end += 1
                emit_outputs(end - 1)
                pending = []
                events.append(Reset(end))
            ready_at = end + 1 + ready_after_reset
        elif c[0] == "T":
            mode, theta, x, y, gap = c[1:]
            accept = max(end + gap + 1, ready_at)
            emit_outputs(accept - 1)
            events.append(Accept(accept, seq, mode, theta, x, y))
            u, v = park_int(cfg, mode, theta, x, y)[:2]
            pending.append((accept + latency, u, v))
            emit_outputs(accept)     # an output at the acceptance edge follows the A line
            seq += 1
            end, ready_at = accept, accept + ii
        elif c[0] == "D":
            last = max([p[0] for p in pending], default=end)
            emit_outputs(last)
            end = last
            events.append(Drained(end))
    return events


def small_stream(n: int = 40, seed: int = 3, resets: tuple[int, ...] = (10, 25),
                 monkeypatch=None) -> list[tuple]:
    if monkeypatch is not None:
        monkeypatch.setattr(g, "RESET_AFTER", resets)
    return g.commands(cycle.stimulus(n + 1, seed), g.gaps(n, seed))


# --------------------------------------------------------------------------
# Stimulus
# --------------------------------------------------------------------------

def test_gaps_are_seeded_and_in_range():
    a, b = g.gaps(5000, 7), g.gaps(5000, 7)
    assert np.array_equal(a, b) and not np.array_equal(a, g.gaps(5000, 8))
    assert a.min() == 0 and a.max() == g.GAP_MAX


def test_the_gap_stream_keeps_the_requests_of_the_cycle_stream():
    seed = 20261130
    cmds = g.stream(seed, requests=600)
    ts = [c[1:5] for c in cmds if c[0] == "T"]
    assert np.array_equal(np.array(ts), cycle.stimulus(601, seed))


def test_command_stream_resets_and_forced_gaps(monkeypatch):
    cmds = small_stream(monkeypatch=monkeypatch)
    assert cmds[0] == ("R", g.POWER_UP_RESET_EDGES) and cmds[-1] == ("D",)
    assert cmds[1][0] == "T" and cmds[1][-1] == 0
    ts = [i for i, c in enumerate(cmds) if c[0] == "T"]
    assert len(ts) == 41
    for k in (10, 25):
        at = ts[k]
        assert cmds[at + 1] == ("R", g.MID_RUN_RESET_EDGES)       # right after request k
        assert cmds[at + 2][-1] == 0                               # gap 0 after the reset
        assert all(cmds[ts[k - j]][-1] == 0 for j in range(g.RESET_BURST))  # back to back
    with pytest.raises(ValueError):
        g.commands(cycle.stimulus(3, 1), g.gaps(3, 1))


# --------------------------------------------------------------------------
# Offers, deliveries, metrics
# --------------------------------------------------------------------------

@pytest.mark.parametrize("cfg", [FOLD14, PIPE14, RFOLD14, Config.from_name("lut256"),
                                 Config.from_name("fold14u4")], ids=str)
def test_a_core_that_keeps_the_handshake_passes_every_check(cfg, monkeypatch):
    cmds = small_stream(monkeypatch=monkeypatch)
    events = model_events(cfg, cmds)
    row = g.result_row(cfg, "x", "vcs", "V", cmds, events)
    assert cm.row_ok(row), row
    assert list(row) == list(g.COLUMNS)
    assert row["measured_latency_min"] == row["measured_latency_max"] == str(cfg.latency)
    assert row["measured_reset_to_accept_max"] == "1" and row["resets"] == "3"
    assert row["measured_reset_to_output_min"] == str(cfg.latency + 1)
    assert row["wait_mismatches"] == "0"
    assert int(row["flushed"]) >= 2
    if cfg.ii == 1:
        assert row["measured_wait_max"] == "0" and row["check_no_wait_at_ii_1"] == cm.PASS
    else:
        assert row["measured_wait_max"] == str(cfg.ii - 1)
        assert row["check_no_wait_at_ii_1"] == cm.NOT_APPLICABLE


def test_mean_wait_is_given_per_request_and_per_waiting_request(monkeypatch):
    """Two different means: over every request, and over those that waited."""
    cmds = small_stream(monkeypatch=monkeypatch)
    folded = g.result_row(FOLD14, "x", "vcs", "V", cmds, model_events(FOLD14, cmds))
    total, waiting = int(folded["measured_wait_total"]), int(folded["measured_waiting_requests"])
    assert 0 < waiting < int(folded["requests"])
    assert folded["measured_mean_wait"] == f"{total / int(folded['requests']):.3f}"
    assert folded["measured_mean_wait_of_waiting"] == f"{total / waiting:.3f}"
    assert float(folded["measured_mean_wait_of_waiting"]) > float(folded["measured_mean_wait"])
    pipe = g.result_row(PIPE14, "x", "vcs", "V", cmds, model_events(PIPE14, cmds))
    assert (pipe["measured_mean_wait"], pipe["measured_mean_wait_of_waiting"]) == ("0.000", "")
    assert "0.000 / –" in g.gap_table([pipe])


def test_offer_edges_follow_the_command_stream(monkeypatch):
    cmds = small_stream(monkeypatch=monkeypatch)
    offers = g.offers(cmds, model_events(FOLD14, cmds))
    gaps = [c[-1] for c in cmds if c[0] == "T"]
    assert [o.gap for o in offers] == gaps
    assert offers[0].offer == g.POWER_UP_RESET_EDGES and offers[0].reset == 1
    for prev, o in zip(offers, offers[1:]):
        if o.reset is None:
            assert o.offer == prev.accept + o.gap + 1 and o.previous == prev.accept
        else:
            assert o.offer == o.reset + 1 and o.previous is None
    assert all(o.wait == g.predicted_wait(o, FOLD14.ii) for o in offers)


@pytest.mark.parametrize("damage, failing", [
    (dict(latency=19), "check_latency_vs_design"),
    (dict(ii=16), "check_wait_vs_design"),
    (dict(ready_after_reset=1), "check_first_after_reset"),
])
def test_a_core_that_breaks_the_handshake_fails(damage, failing, monkeypatch):
    cmds = small_stream(monkeypatch=monkeypatch)
    row = g.result_row(FOLD14, "x", "vcs", "V", cmds, model_events(FOLD14, cmds, **damage))
    assert row[failing] == cm.FAIL and not cm.row_ok(row)


def test_an_ii_1_core_that_stalls_fails(monkeypatch):
    cmds = small_stream(monkeypatch=monkeypatch)
    row = g.result_row(PIPE14, "x", "vcs", "V", cmds, model_events(PIPE14, cmds, ii=2))
    assert row["check_no_wait_at_ii_1"] == cm.FAIL and row["check_wait_vs_design"] == cm.FAIL


def test_deliveries_pair_in_order_and_count_what_a_reset_discards():
    events = rtlsim.parse_events(["Z 0", "A 1 0 0 0 0 0", "A 2 1 0 0 0 0", "O 4 0 0", "Z 5",
                                  "A 6 2 0 0 0 0", "O 9 0 0", "D 9"])
    done, flushed = g.deliveries(events)
    assert [(d.seq, d.latency) for d in done] == [(0, 3), (2, 3)] and flushed == 1
    with pytest.raises(g.GapError, match="never delivered"):
        g.deliveries(events[:-2])
    with pytest.raises(g.GapError, match="nothing accepted"):
        g.deliveries(rtlsim.parse_events(["O 3 0 0"]))


def test_a_log_that_does_not_fit_the_stream_is_rejected(monkeypatch):
    cmds = small_stream(monkeypatch=monkeypatch)
    events = model_events(FOLD14, cmds)
    first = next(i for i, e in enumerate(events) if isinstance(e, Accept))
    a = events[first]
    early = events[:first] + [Accept(a.cycle - 1, *list(a)[1:])] + events[first + 1:]
    with pytest.raises(g.GapError, match="before its offer"):
        g.offers(cmds, early)
    with pytest.raises(g.GapError, match="ends before"):
        g.offers(cmds, [e for e in events if not isinstance(e, Drained)])
    row = g.result_row(FOLD14, "x", "vcs", "V", cmds, early)
    assert row["error"] and row["check_wait_vs_design"] == cm.FAIL
    failed = g.failed_row(FOLD14, "x", "vcs", "V", "no license")
    assert failed["error"] == "no license" and not cm.row_ok(failed)


def test_cross_sim_check_compares_event_logs(tmp_path, monkeypatch):
    cmds = small_stream(monkeypatch=monkeypatch)
    monkeypatch.setattr(g, "OUT_DIR", tmp_path)
    log = "".join(f"{e}\n" for e in model_events(FOLD14, cmds))
    (tmp_path / "gaps").mkdir()
    (tmp_path / "gaps" / "fold14_vcs.log").write_text(log)
    (tmp_path / "gaps" / "fold14_xrun.log").write_text(log)
    record = {"reference_simulator": "vcs", "simulators": {"vcs": "V", "xrun": "X"},
              "stimulus": {"command_stream": [rtlsim.format_command(c) for c in cmds],
                           "command_stream_sha256": rec.sha256_text(cycle.command_text(cmds))},
              "runs": [{"config": "fold14", "role": "default", "sim": sim,
                        "event_log": f"gaps/fold14_{sim}.log", "error": ""}
                       for sim in ("vcs", "xrun")]}
    rows = g.tabulate(record)
    assert [r["check_cross_sim"] for r in rows] == [cm.NOT_APPLICABLE, cm.PASS]
    (tmp_path / "gaps" / "fold14_xrun.log").write_text(log.replace("D ", "D 1", 1))
    assert g.tabulate(record)[1]["check_cross_sim"] == cm.FAIL
    record["stimulus"]["command_stream_sha256"] = "0"
    with pytest.raises(SystemExit, match="does not match"):
        g.tabulate(record)


# --------------------------------------------------------------------------
# The committed results are what the script computes
# --------------------------------------------------------------------------

def test_gaps_csv_is_regenerated_from_the_committed_event_logs():
    record = json.loads(g.RECORD_PATH.read_text())
    assert g.tabulate(record) == rec.read_csv(g.CSV_PATH), \
        "stale: run python -m experiments.cycle_gaps --from-logs"


def test_committed_gap_stream_is_the_seeded_stream():
    record = json.loads(g.RECORD_PATH.read_text())
    seed = int(cycle.manifest()["seeds"][cycle.SEED_KEY])
    assert record["stimulus"]["seed"] == seed
    assert g.record_commands(record) == g.stream(seed)


def test_committed_gap_results_cover_the_manifest_and_pass():
    record = json.loads(g.RECORD_PATH.read_text())
    rows = rec.read_csv(g.CSV_PATH)
    reference = [r["config"] for r in rows if r["sim"] == record["reference_simulator"]]
    assert reference == [e.config.name for e in cycle.load_manifest()]
    cross = [r["config"] for r in rows if r["sim"] != record["reference_simulator"]]
    assert cross == cycle.designs()
    assert all(cm.row_ok(r) for r in rows), [r["config"] for r in rows if not cm.row_ok(r)]
    assert sorted(p.name for p in g.EVENTS_DIR.iterdir()) == sorted(
        r["event_log"].split("/")[-1] for r in rows)


def test_committed_mean_waits_divide_the_same_total():
    for r in rec.read_csv(g.CSV_PATH):
        total, waiting = int(r["measured_wait_total"]), int(r["measured_waiting_requests"])
        assert r["measured_mean_wait"] == f"{total / int(r['requests']):.3f}", r["config"]
        assert r["measured_mean_wait_of_waiting"] == (
            f"{total / waiting:.3f}" if waiting else ""), r["config"]


def test_readme_does_not_pass_the_mean_over_all_requests_off_as_that_of_the_waiting():
    from experiments import cycle_readme
    s = cycle_readme.Sources()
    text = cycle_readme.gaps_finding(s)
    by = {r["config"]: r for r in s.gaps}
    for name in ("fold14", "rfold14"):
        r = by[name]
        assert (f"{r['measured_mean_wait']} edges per request on average over all "
                f"{int(r['requests']):,}, {r['measured_mean_wait_of_waiting']} edges per "
                "request that waited") in text


def test_committed_gap_record_holds_no_site_specific_content():
    for path in [g.RECORD_PATH, g.CSV_PATH, g.MD_PATH, *sorted(g.EVENTS_DIR.glob("*.log"))]:
        assert rec.site_leaks(path.read_text()) == [], path.name


# --------------------------------------------------------------------------
# RTL
# --------------------------------------------------------------------------

@pytest.mark.rtl
@pytest.mark.cross_sim
@pytest.mark.parametrize("cfg", [Config.from_name(n) for n in cycle.designs()], ids=str)
def test_gap_stream_on_the_rtl(cfg, sim, monkeypatch):
    cmds = small_stream(n=60, resets=(20, 40), monkeypatch=monkeypatch)
    events = cycle.run_batch(cfg, cmds, sim)
    row = g.result_row(cfg, "x", sim, rtlsim.simulator_version(sim), cmds, events)
    assert cm.row_ok(row), row
    # The model of the handshake predicts the RTL's event log exactly.
    assert [str(e) for e in events] == [str(e) for e in model_events(cfg, cmds)]
