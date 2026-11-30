"""Cycle behaviour of one measurement run, computed from its testbench event log.

A measurement run (``experiments/cycle.py``) is: a reset, one isolated request
into the idle core, a drain, a few idle edges, a burst of requests offered on
every available cycle, and a second drain.  The two drains split the event log
into the isolated segment and the burst segment.  Everything here works on the
event log alone (docs/DESIGN.md section 4.1 edge convention):

* latency = output transfer edge - input transfer edge, per transaction; the
  k-th output of a segment belongs to its k-th accepted request, because the
  core delivers in order and nothing is reset inside a segment;
* II = distance between consecutive input transfer edges of the burst.  The
  intervals that start before the first output of the burst are the start-up
  ("fill") intervals; the rest are the steady-state intervals ("after
  start-up");
* burst duration = last output transfer edge - first input transfer edge of the
  burst, and the accept span = last - first input transfer edge.

The design-intent numbers next to them come from ``parkfx.Config`` only, and
the integer-oracle comparison from ``scoreboard.check_events``.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

import numpy as np

import scoreboard
from parkfx import Config
from rtlsim import Accept, Drained, Event, Output

PASS, FAIL, NOT_APPLICABLE = "pass", "FAIL", "n/a"


class MeasurementError(ValueError):
    """The event log does not have the shape of a measurement run."""


@dataclass(frozen=True)
class Spread:
    """Smallest and largest value of a set of edge counts."""
    lo: int
    hi: int

    @classmethod
    def of(cls, values: Iterable[int]) -> Spread | None:
        values = np.asarray(list(values), dtype=np.int64)
        return cls(int(values.min()), int(values.max())) if values.size else None

    def equals(self, value: int) -> bool:
        return self.lo == self.hi == value


@dataclass(frozen=True)
class CycleMetrics:
    """Measured cycle numbers of one run (all in clock edges)."""
    isolated_latency: int
    latency: Spread              # every transaction of the run
    latency_forward: Spread | None
    latency_inverse: Spread | None
    burst_requests: int
    ii_fill: Spread | None       # burst intervals that start before the first burst output
    ii_steady: Spread | None     # burst intervals from the first burst output on
    output_interval: Spread      # distance between consecutive burst outputs
    burst_accept_span: int       # last - first burst input transfer edge
    burst_duration: int          # last burst output - first burst input transfer edge


@dataclass(frozen=True)
class DesignIntent:
    """The same numbers as docs/DESIGN.md section 3.6 predicts them."""
    latency: int
    ii: int
    burst_accept_span: int
    burst_duration: int


def split_at_drains(events: Sequence[Event]) -> list[list[Event]]:
    """Consecutive segments of ``events``, each ending with a ``D`` event."""
    segments, current = [], []
    for event in events:
        current.append(event)
        if isinstance(event, Drained):
            segments.append(current)
            current = []
    if current:
        raise MeasurementError("the event log does not end with a drain")
    return segments


def transfers(segment: Sequence[Event]) -> tuple[list[Accept], list[Output]]:
    """Input and output transfers of one segment, in order."""
    return ([e for e in segment if isinstance(e, Accept)],
            [e for e in segment if isinstance(e, Output)])


def _paired(accepts: list[Accept], outputs: list[Output], what: str) -> None:
    if len(accepts) != len(outputs):
        raise MeasurementError(f"{what}: {len(accepts)} input transfers, "
                               f"{len(outputs)} output transfers")


def measure(events: Sequence[Event]) -> CycleMetrics:
    """Cycle metrics of a measurement run (isolated segment, then burst segment)."""
    segments = split_at_drains(events)
    if len(segments) != 2:
        raise MeasurementError(f"expected 2 drained segments, found {len(segments)}")
    iso_in, iso_out = transfers(segments[0])
    if len(iso_in) != 1 or len(iso_out) != 1:
        raise MeasurementError(f"isolated segment: {len(iso_in)} input and "
                               f"{len(iso_out)} output transfers, expected 1 and 1")
    burst_in, burst_out = transfers(segments[1])
    _paired(burst_in, burst_out, "burst")
    if len(burst_in) < 2:
        raise MeasurementError("the burst needs at least two requests")

    accepted = np.array([a.cycle for a in iso_in + burst_in], dtype=np.int64)
    delivered = np.array([o.cycle for o in iso_out + burst_out], dtype=np.int64)
    modes = np.array([a.mode for a in iso_in + burst_in], dtype=np.int64)
    latency = delivered - accepted

    starts = accepted[1:]
    intervals = np.diff(starts)
    first_output = burst_out[0].cycle
    fill = starts[:-1] < first_output
    return CycleMetrics(
        isolated_latency=int(latency[0]),
        latency=Spread.of(latency),
        latency_forward=Spread.of(latency[modes == 0]),
        latency_inverse=Spread.of(latency[modes == 1]),
        burst_requests=len(burst_in),
        ii_fill=Spread.of(intervals[fill]),
        ii_steady=Spread.of(intervals[~fill]),
        output_interval=Spread.of(np.diff([o.cycle for o in burst_out])),
        burst_accept_span=int(starts[-1] - starts[0]),
        burst_duration=int(burst_out[-1].cycle - starts[0]),
    )


def design_intent(cfg: Config, burst_requests: int) -> DesignIntent:
    """Latency, II and burst timing that ``cfg`` is designed for."""
    span = (burst_requests - 1) * cfg.ii
    return DesignIntent(latency=cfg.latency, ii=cfg.ii, burst_accept_span=span,
                        burst_duration=span + cfg.latency)


def _verdict(ok: bool) -> str:
    return PASS if ok else FAIL


def checks(cfg: Config, m: CycleMetrics) -> dict[str, str]:
    """Pass/fail of every cycle check (``n/a`` where a check does not apply).

    The brief requires II = 1 for the LUT and pipelined cores; ``check_ii_1``
    applies to every configuration whose design II is 1, which are exactly
    those today and any architecture added later with the same intent.
    """
    intent = design_intent(cfg, m.burst_requests)
    ii_spreads = [s for s in (m.ii_fill, m.ii_steady) if s is not None]
    ii_ok = bool(ii_spreads) and all(s.equals(intent.ii) for s in ii_spreads)
    return {
        "check_latency_constant": _verdict(m.latency.lo == m.latency.hi),
        "check_latency_vs_design": _verdict(m.latency.equals(intent.latency)),
        "check_ii_vs_design": _verdict(ii_ok),
        "check_ii_1": (_verdict(m.ii_steady is not None and m.ii_steady.equals(1))
                       if intent.ii == 1 else NOT_APPLICABLE),
        "check_burst_vs_design": _verdict(m.burst_duration == intent.burst_duration
                                          and m.burst_accept_span == intent.burst_accept_span),
    }


def oracle_counts(cfg: Config, events: Sequence[Event]) -> dict[str, int]:
    """Integer-oracle comparison of every delivered result (``scoreboard``)."""
    report = scoreboard.check_events(cfg, events)
    return {
        "oracle_transactions": report.accepted,
        "oracle_delivered": report.delivered,
        "oracle_mismatches": len(report.mismatches),
        "oracle_losses": len(report.lost),
        "oracle_duplicates": len(report.unexpected),
        "oracle_stale": len(report.stale),
        "oracle_tb_errors": len(report.tb_errors) + len(report.protocol_errors),
    }


def oracle_ok(counts: dict[str, int]) -> bool:
    return (counts["oracle_delivered"] == counts["oracle_transactions"]
            and not any(v for k, v in counts.items()
                        if k not in ("oracle_transactions", "oracle_delivered")))


# --------------------------------------------------------------------------
# CSV rows
# --------------------------------------------------------------------------

# Column -> meaning.  "measured" columns come from the RTL event log, "design"
# columns from parkfx.Config, "check" columns compare the two.
COLUMNS: dict[str, str] = {
    "config": "configuration name (params/manifest.json)",
    "role": "default, sweep or extension",
    "arch": "architecture family (parkfx.Config.arch)",
    "defines": "compile-time defines of the simulated park_core",
    "sim": "simulator of this row",
    "simulator": "simulator version",
    "transactions": "accepted requests in the run (1 isolated + burst)",
    "burst_requests": "requests in the burst, offered on every available cycle",
    "measured_latency_isolated": "latency of the isolated request (edges)",
    "measured_latency_min": "smallest latency over all transactions (edges)",
    "measured_latency_max": "largest latency over all transactions (edges)",
    "measured_latency_forward_min": "smallest latency of forward (mode 0) transactions",
    "measured_latency_forward_max": "largest latency of forward (mode 0) transactions",
    "measured_latency_inverse_min": "smallest latency of inverse (mode 1) transactions",
    "measured_latency_inverse_max": "largest latency of inverse (mode 1) transactions",
    "measured_ii_fill_min": "smallest burst accept interval before the first burst output",
    "measured_ii_fill_max": "largest burst accept interval before the first burst output",
    "measured_ii_steady_min": "smallest burst accept interval after start-up (from the first "
                              "burst output on)",
    "measured_ii_steady_max": "largest burst accept interval after start-up",
    "measured_output_interval_min": "smallest distance between consecutive burst outputs",
    "measured_output_interval_max": "largest distance between consecutive burst outputs",
    "measured_burst_accept_span": "last - first burst input transfer edge",
    "measured_burst_duration": "last burst output transfer - first burst input transfer edge",
    "design_latency": "core latency of docs/DESIGN.md 3.6 (parkfx.Config.latency)",
    "design_ii": "initiation interval of docs/DESIGN.md 3.6 (parkfx.Config.ii)",
    "design_burst_accept_span": "(burst_requests - 1) * design_ii",
    "design_burst_duration": "design_burst_accept_span + design_latency",
    "check_latency_constant": "measured latency min = max",
    "check_latency_vs_design": "every measured latency = design_latency",
    "check_ii_vs_design": "every burst accept interval (fill and steady) = design_ii",
    "check_ii_1": "steady II = 1 where the design II is 1 (LUT and pipelined cores), else n/a",
    "check_burst_vs_design": "measured burst span and duration = design values",
    "oracle_transactions": "input transfers seen by the scoreboard",
    "oracle_delivered": "outputs matched to an accepted request",
    "oracle_mismatches": "delivered (u, v) different from the integer oracle",
    "oracle_losses": "accepted requests never delivered",
    "oracle_duplicates": "outputs with no outstanding request",
    "oracle_stale": "outputs within the latency after a reset edge",
    "oracle_tb_errors": "testbench error and event-order errors",
    "check_oracle": "every request delivered once, bit-exact to the integer oracle",
    "event_log": "the run's event log (relative to this directory)",
    "event_log_sha256": "SHA-256 of the event log",
    "check_cross_sim": "event log byte-identical to the reference simulator's log of the "
                       "same configuration (n/a on reference-simulator rows)",
    "error": "why the row has no complete measurement (empty when it has one)",
}


def _spread_cells(name: str, spread: Spread | None) -> dict[str, str]:
    lo, hi = (spread.lo, spread.hi) if spread is not None else ("", "")
    return {f"{name}_min": str(lo), f"{name}_max": str(hi)}


def measured_cells(m: CycleMetrics) -> dict[str, str]:
    cells = {"transactions": str(m.burst_requests + 1), "burst_requests": str(m.burst_requests),
             "measured_latency_isolated": str(m.isolated_latency)}
    for name, spread in (("measured_latency", m.latency),
                         ("measured_latency_forward", m.latency_forward),
                         ("measured_latency_inverse", m.latency_inverse),
                         ("measured_ii_fill", m.ii_fill),
                         ("measured_ii_steady", m.ii_steady),
                         ("measured_output_interval", m.output_interval)):
        cells.update(_spread_cells(name, spread))
    cells["measured_burst_accept_span"] = str(m.burst_accept_span)
    cells["measured_burst_duration"] = str(m.burst_duration)
    return cells


def design_cells(cfg: Config, burst_requests: int) -> dict[str, str]:
    intent = design_intent(cfg, burst_requests)
    return {"design_latency": str(intent.latency), "design_ii": str(intent.ii),
            "design_burst_accept_span": str(intent.burst_accept_span),
            "design_burst_duration": str(intent.burst_duration)}


def identity_cells(cfg: Config, role: str, sim: str, simulator: str) -> dict[str, str]:
    return {"config": cfg.name, "role": role, "arch": cfg.arch,
            "defines": " ".join(f"{k}={v}" for k, v in cfg.defines.items()),
            "sim": sim, "simulator": simulator}


def result_row(cfg: Config, role: str, sim: str, simulator: str, events: Sequence[Event],
               burst_requests: int) -> dict[str, str]:
    """One CSV row from a run's events.  A log that is not a complete
    measurement run still gives a row: its checks fail and ``error`` says why."""
    row = dict.fromkeys(COLUMNS, "")
    row.update(identity_cells(cfg, role, sim, simulator))
    row.update(design_cells(cfg, burst_requests))
    counts = oracle_counts(cfg, events)
    row.update({k: str(v) for k, v in counts.items()})
    row["check_oracle"] = _verdict(oracle_ok(counts))
    try:
        metrics = measure(events)
    except MeasurementError as exc:
        row.update({k: FAIL for k in COLUMNS if k.startswith("check_")})
        row["error"] = str(exc)
        return row
    row.update(measured_cells(metrics))
    row.update(checks(cfg, metrics))
    return row


def failed_row(cfg: Config, role: str, sim: str, simulator: str, burst_requests: int,
               error: str) -> dict[str, str]:
    """Row of a run that produced no event log (the simulator failed)."""
    row = dict.fromkeys(COLUMNS, "")
    row.update(identity_cells(cfg, role, sim, simulator))
    row.update(design_cells(cfg, burst_requests))
    row.update({k: FAIL for k in COLUMNS if k.startswith("check_")})
    row["error"] = error
    return row


def row_ok(row: dict[str, str]) -> bool:
    """No check of the row failed."""
    return not row["error"] and all(row[k] != FAIL for k in row if k.startswith("check_"))
