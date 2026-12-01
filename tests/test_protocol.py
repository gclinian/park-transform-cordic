"""Protocol regression on the RTL: handshake, bubbles, bursts, resets and
throughput (SPEC.md sections 1 and 3; docs/DESIGN.md sections 3.6, 4.1 and 9.3).

    source env.sh && python -m pytest tests/test_protocol.py

Every configuration in ``params/manifest.json``, and every parameter corner
of tests/test_equivalence.py (N_ITER 1 and 24, UNROLL = N_ITER, UNROLL not
dividing N_ITER), runs one batch of named segments, each ending with a drain
so the events split back into segments:

* ``isolated``: one request into an idle core.
* ``alternating_modes``: forward and inverse on consecutive requests, gap 0.
* ``bubbles``: random gaps of 0 to II + 4 idle edges between requests.
* ``burst``: back-to-back requests, one offered on every cycle.
* ``long_idle_then_burst``: 500 idle edges, then a burst.
* ``reset_<k>``: one request accepted at edge E, reset at edge E + k, and new
  requests offered from the very next edge, for every k from 1 (just after
  the acceptance; the folded engine is busy) through the latency L (results
  about to emerge, and the output edge itself) to L + 1 (just after the
  output).
* ``reset_burst_in_flight``: a reset right after a burst, with up to L
  requests in flight, then a burst.
* ``long_reset``: a reset held for 4 edges in the middle of traffic.
* ``request_during_reset``: ``rst`` and ``in_valid`` high together (``X``);
  nothing may be accepted, and nothing may come out.
* ``request_held_through_reset``: a request offered during reset and still
  offered on the next edge, where it must be accepted.
* ``reset_with_request_in_flight``: a burst, then ``rst`` and ``in_valid``
  together while it is in flight (the folded engine busy), then traffic.
* ``request_pending_into_reset``: an accepted request, then a request
  offered without regard to ``in_ready`` (``V``; on the folded engine it
  waits), still offered through a reset and accepted on the edge after it.
* ``quiet_tail``: latency + 4 idle edges after the last drain; nothing may
  come out.

The scoreboard requires zero oracle mismatches, losses, duplicates and stale
post-reset results, and a constant latency equal to the contract value
(``Config.latency`` and ``Config.ii``; tests/test_models.py holds Config to
the contract table).  The whole run is checked once, and each segment test
checks its own segment, so a fault fails the tests of the segments it
touches.  Under ``--sim=xrun`` the cross-simulator subset of ``conftest.py`` runs
(``cross_sim``).
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

import rtlsim
import scoreboard
from parkfx import Config, load_manifest
from rtlsim import Accept, Output, Reset
from test_equivalence import CORNER_CONFIGS

ROOT = Path(__file__).resolve().parents[1]
SEEDS = json.loads((ROOT / "params" / "manifest.json").read_text())["seeds"]
# The manifest rows, then the parameter corners of tests/test_equivalence.py.
CONFIGS = [entry.config for entry in load_manifest()] + CORNER_CONFIGS

ONE = 1 << 14
LONG_IDLE = 500
BURST = 64
QUIET_TAIL = 4          # idle edges beyond the latency after the last result

# Every test here simulates every configuration, and all of them belong to
# the cross-simulator subset.  Each records the run, whichever is selected.
pytestmark = [pytest.mark.rtl, pytest.mark.cross_sim,
              pytest.mark.parametrize("cfg", CONFIGS, ids=str),
              pytest.mark.usefixtures("protocol_report")]


# ---------------------------------------------------------------------------
# Stimulus
# ---------------------------------------------------------------------------

def requests(rng: np.random.Generator, n: int, max_gap: int = 0, mode=None) -> list[tuple]:
    """``n`` T commands over the full code ranges; ``mode`` None draws modes at random."""
    modes = rng.integers(0, 2, n) if mode is None else np.resize(mode, n)
    theta = rng.integers(0, 1 << 16, n)
    x, y = rng.integers(-(1 << 15), 1 << 15, (2, n))
    gap = rng.integers(0, max_gap + 1, n)
    return [("T", *map(int, row)) for row in zip(modes, theta, x, y, gap)]


def protocol_segments(cfg: Config) -> dict[str, list[tuple]]:
    """The scenario of the module docstring as named command lists."""
    rng = np.random.default_rng(SEEDS["protocol"])
    latency, ii = cfg.latency, cfg.ii
    segments = {
        "reset": [("R", 2)],
        "isolated": [("I", 4), ("T", 0, 0x1000, ONE, 0, 0)],
        "alternating_modes": requests(rng, 32, mode=[0, 1]),
        # The gap counts from the previous acceptance, so the folded engine
        # hides gaps shorter than its II; up to II + 4 leaves real bubbles.
        "bubbles": requests(rng, 64, max_gap=ii + 4),
        "burst": requests(rng, BURST),
        "long_idle_then_burst": [("I", LONG_IDLE), *requests(rng, 32)],
    }
    # T is accepted at E; "I k-1" then puts the one reset edge at E + k.
    for k in range(1, latency + 2):
        segments[f"reset_{k}"] = [*requests(rng, 1), ("I", k - 1), ("R", 1), *requests(rng, 3)]
    segments["reset_burst_in_flight"] = [*requests(rng, latency + 2), ("R", 1),
                                         *requests(rng, 8)]
    segments["long_reset"] = [*requests(rng, 4, max_gap=1), ("R", 4), *requests(rng, 4)]
    # One request offered while rst is high; in the last segment it stays
    # offered after the reset.
    fields = requests(rng, 1)[0][1:5]
    segments["request_during_reset"] = [("X", *fields, 3), ("I", latency + 8)]
    segments["request_held_through_reset"] = [("X", *fields, 2), ("T", *fields, 0)]
    segments["reset_with_request_in_flight"] = [*requests(rng, latency // 2 + 1), ("X", *fields, 1),
                                                *requests(rng, 3)]
    pending = requests(rng, 2)
    # V offers the second request for two edges, on a folded core only for
    # edges on which it is still busy with the first (II - 1 of them; a
    # one-cycle rotation, section 9.3, has II = 2).
    offered = 2 if ii == 1 else min(2, ii - 1)
    segments["request_pending_into_reset"] = [pending[0], ("V", *pending[1][1:5], offered),
                                              ("X", *pending[1][1:5], 2), ("T", *pending[1][1:5], 0)]
    segments["quiet_tail"] = [("I", latency + QUIET_TAIL)]
    return segments


def run_protocol(cfg: Config, sim: str, gls_netlist: Path | None = None,
                 extra_defines: dict | None = None, compile_args=None,
                 run_args=None) -> list[rtlsim.Event]:
    commands = [cmd for segment in protocol_segments(cfg).values() for cmd in [*segment, ("D",)]]
    return rtlsim.run_batch(cfg, commands, sim=sim, gls_netlist=gls_netlist,
                            extra_defines=extra_defines, compile_args=compile_args,
                            run_args=run_args)


SIM_JOBS = {"protocol_events": run_protocol}


def split_segments(cfg: Config, events: list[rtlsim.Event]) -> dict[str, list[rtlsim.Event]]:
    chunks, current = [], []
    for event in events:
        current.append(event)
        if isinstance(event, rtlsim.Drained):
            chunks.append(current)
            current = []
    names = list(protocol_segments(cfg))
    assert len(chunks) == len(names) and not current
    return dict(zip(names, chunks))


def of_type(events, kind) -> list:
    return [e for e in events if isinstance(e, kind)]


def segment_report(cfg: Config, events: list[rtlsim.Event]) -> scoreboard.Report:
    """The scoreboard on one segment alone; it starts after a drain, with
    nothing outstanding."""
    accepts = of_type(events, Accept)
    return scoreboard.check_events(cfg, events, first_seq=accepts[0].seq if accepts else 0)


FULL_RATE_SEGMENTS = ("alternating_modes", "burst", "long_idle_then_burst")


def full_rate_intervals(segments: dict[str, list[rtlsim.Event]]) -> np.ndarray:
    """Accept intervals inside the segments that offer a request on every cycle."""
    return np.concatenate([np.diff([a.cycle for a in of_type(segments[name], Accept)])
                           for name in FULL_RATE_SEGMENTS])


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def protocol_events(sim_jobs, cfg, sim):
    return sim_jobs.get("protocol_events", cfg, sim)


@pytest.fixture
def segments(protocol_events, cfg):
    return split_segments(cfg, protocol_events)


@pytest.fixture
def protocol_report(protocol_events, segments, cfg, sim, evidence):
    report = scoreboard.check_events(cfg, protocol_events)
    evidence.add("protocol", cfg, sim, report, seeds={"protocol": SEEDS["protocol"]},
                 full_rate_intervals=full_rate_intervals(segments))
    return report


# ---------------------------------------------------------------------------
# Whole run
# ---------------------------------------------------------------------------

def test_protocol_run_passes_the_scoreboard(protocol_report, segments, cfg, sim, measure):
    """Zero mismatches, losses, duplicates and stale results; every delivered
    transaction has the contract latency."""
    measure("protocol", cfg, sim, segments=len(segments), accepted=protocol_report.accepted,
            delivered=protocol_report.delivered, flushed_by_reset=protocol_report.flushed,
            failures=sum(map(len, (protocol_report.mismatches, protocol_report.lost,
                                   protocol_report.unexpected, protocol_report.stale))))
    protocol_report.assert_ok()
    commands = [cmd for seg in protocol_segments(cfg).values() for cmd in seg]
    offered = sum(cmd[0] == "T" for cmd in commands)
    raw = sum(cmd[-1] for cmd in commands if cmd[0] == "V")
    assert offered <= protocol_report.accepted <= offered + raw
    assert set(protocol_report.latencies.tolist()) == {cfg.latency}
    assert protocol_report.flushed > 0


def test_isolated_request_latency(segments, cfg, sim):
    [accept] = of_type(segments["isolated"], Accept)
    [output] = of_type(segments["isolated"], Output)
    assert output.cycle - accept.cycle == cfg.latency
    segment_report(cfg, segments["isolated"]).assert_ok()


# ---------------------------------------------------------------------------
# Traffic shapes
# ---------------------------------------------------------------------------

def test_alternating_modes_back_to_back(segments, cfg, sim):
    accepts = of_type(segments["alternating_modes"], Accept)
    assert [a.mode for a in accepts] == [i % 2 for i in range(len(accepts))]
    assert set(np.diff([a.cycle for a in accepts]).tolist()) == {cfg.ii}
    segment_report(cfg, segments["alternating_modes"]).assert_ok()


def test_bubbles_reach_the_core(segments, cfg, sim):
    """Gaps longer than the II leave idle cycles at the core input."""
    accepts = of_type(segments["bubbles"], Accept)
    assert len(accepts) == len(protocol_segments(cfg)["bubbles"])
    assert max(np.diff([a.cycle for a in accepts])) > cfg.ii
    segment_report(cfg, segments["bubbles"]).assert_ok()


def test_full_rate_burst_throughput(segments, cfg, sim, measure):
    """With a request offered on every cycle each core accepts every II
    cycles (1 for the LUT and pipelined cores, C + 1 for the folded ones, C =
    ceil(N_ITER / UNROLL)); the results leave at the same spacing."""
    accepts = [a.cycle for a in of_type(segments["burst"], Accept)]
    outputs = [o.cycle for o in of_type(segments["burst"], Output)]
    [isolated_in] = of_type(segments["isolated"], Accept)
    [isolated_out] = of_type(segments["isolated"], Output)
    measure("cycle_contract", cfg, sim, latency=isolated_out.cycle - isolated_in.cycle,
            latency_expected=cfg.latency, burst=len(accepts),
            ii=sorted(set(np.diff(accepts).tolist())), ii_expected=cfg.ii,
            first_to_last_accept=accepts[-1] - accepts[0],
            first_accept_to_last_output=outputs[-1] - accepts[0])
    assert len(accepts) == len(outputs) == BURST
    assert set(np.diff(accepts).tolist()) == {cfg.ii}
    assert set(np.diff(outputs).tolist()) == {cfg.ii}
    assert accepts[-1] - accepts[0] == (BURST - 1) * cfg.ii
    segment_report(cfg, segments["burst"]).assert_ok()


def test_long_idle_then_burst(segments, cfg, sim):
    events = segments["long_idle_then_burst"]
    accepts, outputs = of_type(events, Accept), of_type(events, Output)
    previous_drain = segments["burst"][-1].cycle
    assert accepts[0].cycle == previous_drain + LONG_IDLE + 1
    assert set(np.diff([a.cycle for a in accepts]).tolist()) == {cfg.ii}
    assert [o.cycle - a.cycle for a, o in zip(accepts, outputs)] == [cfg.latency] * len(accepts)
    segment_report(cfg, events).assert_ok()


# ---------------------------------------------------------------------------
# Resets
# ---------------------------------------------------------------------------

def test_reset_at_every_offset_after_an_acceptance(segments, cfg, sim):
    """A reset k edges after the acceptance discards the request when k <= L
    (in flight, or due at the reset edge itself, where no output transfers),
    and delivers it when k = L + 1.  Traffic offered right after the reset is
    accepted on the next edge and delivered with the normal latency."""
    latency = cfg.latency
    for k in range(1, latency + 2):
        events = segments[f"reset_{k}"]
        first, *after = of_type(events, Accept)
        [reset] = of_type(events, Reset)
        assert reset.cycle - first.cycle == k
        delivered = [o.cycle for o in of_type(events, Output)]
        assert (first.cycle + latency in delivered) == (k > latency), f"reset_{k}"
        assert after[0].cycle == reset.cycle + 1, f"reset_{k}: first request after reset"
        assert delivered[-len(after):] == [a.cycle + latency for a in after], f"reset_{k}"
        segment_report(cfg, events).assert_ok()


def test_reset_flushes_every_request_in_flight(segments, cfg, sim):
    latency, ii = cfg.latency, cfg.ii
    events = segments["reset_burst_in_flight"]
    [reset] = of_type(events, Reset)
    before = [a for a in of_type(events, Accept) if a.cycle < reset.cycle]
    in_flight = [a for a in before if a.cycle + latency >= reset.cycle]
    outputs = of_type(events, Output)
    # Accepts II apart, the last one an edge before the reset: every one of
    # them younger than L edges is still in flight.
    assert len(in_flight) == min(len(before), (latency - 1) // ii + 1) > 1
    assert len(outputs) == len(of_type(events, Accept)) - len(in_flight)
    assert all(o.cycle < reset.cycle or o.cycle > reset.cycle + latency for o in outputs)
    segment_report(cfg, events).assert_ok()


def test_multi_edge_reset(segments, cfg, sim):
    events = segments["long_reset"]
    resets = [z.cycle for z in of_type(events, Reset)]
    assert resets == list(range(resets[0], resets[0] + 4))
    accepts = of_type(events, Accept)
    assert not any(resets[0] <= a.cycle <= resets[-1] for a in accepts)
    assert min(a.cycle for a in accepts if a.cycle > resets[-1]) == resets[-1] + 1
    segment_report(cfg, events).assert_ok()


def test_request_during_reset_is_not_accepted(segments, cfg, sim):
    events = segments["request_during_reset"]
    assert [type(e) for e in events] == [Reset] * 3 + [rtlsim.Drained]
    assert events[-1].cycle - events[-2].cycle == cfg.latency + 8


def test_request_held_through_reset_is_accepted_after_it(segments, cfg, sim):
    events = segments["request_held_through_reset"]
    resets = of_type(events, Reset)
    [accept] = of_type(events, Accept)
    [output] = of_type(events, Output)
    assert len(resets) == 2 and accept.cycle == resets[-1].cycle + 1
    assert output.cycle - accept.cycle == cfg.latency
    segment_report(cfg, events).assert_ok()


def test_reset_with_a_request_while_work_is_in_flight(segments, cfg, sim):
    """rst and in_valid high together while a burst is in flight (on the
    folded engine: while it is busy): the request is not accepted, the work
    in flight is flushed, and traffic resumes on the next edge."""
    events = segments["reset_with_request_in_flight"]
    [reset] = of_type(events, Reset)
    report = segment_report(cfg, events)
    report.assert_ok()
    before = [a for a in of_type(events, Accept) if a.cycle < reset.cycle]
    after = [a for a in of_type(events, Accept) if a.cycle > reset.cycle]
    assert report.flushed > 0 and before[-1].cycle + cfg.latency >= reset.cycle
    assert after[0].cycle == reset.cycle + 1 and len(after) == 3


def test_request_pending_into_reset_is_accepted_after_it(segments, cfg, sim):
    """A request offered while the core may be busy (the folded engine does
    not take it) stays offered through a two-edge reset; it is taken on the
    first edge after the reset, exactly once, and delivered normally."""
    events = segments["request_pending_into_reset"]
    resets = [z.cycle for z in of_type(events, Reset)]
    accepts = of_type(events, Accept)
    assert len(resets) == 2 and not any(resets[0] <= a.cycle <= resets[-1] for a in accepts)
    after = [a for a in accepts if a.cycle > resets[-1]]
    assert [a.cycle for a in after] == [resets[-1] + 1]
    if cfg.ii > 1:          # still busy with the first request: the pending one waited
        assert [a.cycle for a in accepts if a.cycle < resets[0]] == [accepts[0].cycle]
    segment_report(cfg, events).assert_ok()


def test_nothing_comes_out_after_the_last_result(segments, cfg, sim):
    """latency + 4 idle edges after the final drain stay quiet: no duplicate
    or spurious out_valid."""
    assert [type(e) for e in segments["quiet_tail"]] == [rtlsim.Drained]
