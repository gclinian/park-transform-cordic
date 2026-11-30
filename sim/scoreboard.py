"""Scoreboard: checks testbench events against the integer oracle.

:func:`check_events` replays an event list from :mod:`rtlsim` (a batch run or
``RtlSession.events``) in order, keyed by accepted transaction order
(docs/DESIGN.md sections 4.1 and 5):

* ``A`` opens a transaction; its expected ``(u, v)`` comes from
  ``parkfx.park_int_vec``, the array form of ``park_int``, which dispatches
  on the architecture (section 9.3).
* ``O`` closes the oldest open transaction accepted before that edge and
  compares the values; the latency of every transaction must equal
  ``cfg.latency``, since every core has a constant latency.
* ``Z`` (reset edge) discards every open transaction that was still in
  flight, i.e. due at the reset edge or later: those are *flushed*, not lost.
  An open transaction whose output edge came before the reset edge is *lost*:
  the reset did not discard it, its output never came.  An output within
  ``cfg.latency`` edges after a reset edge is *stale*: nothing accepted after
  the reset can complete that early, so it can only be pre-reset work that
  escaped the flush.
* Any other output with no open transaction to close is *unexpected*
  (a duplicate or a spurious ``out_valid``).
* Transactions still open at the end of the log are *lost*.

:func:`check_stream` applies the same value, latency and interval checks to
the arrays returned by ``rtlsim.run_stream``.  Both return a :class:`Report`,
which also keeps the accepted requests; :func:`coverage` counts what they
exercised (modes, clipped results, rounding ties).
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Iterable

import numpy as np

from parkfx import Config, park_int_vec, trig_int_vec
from parkfx.datapath import OUT_SHIFT, park_sums_vec
from parkfx.rotator import POST_SHIFT, rot_final_vec
from rtlsim import Accept, Drained, Event, Output, Reset, Stream, TbError

SHOW = 8   # failures listed per category in a summary


@dataclass(frozen=True)
class Transaction:
    """An accepted request and the result the integer oracle predicts for it."""
    seq: int
    accept_cycle: int
    mode: int
    theta: int
    x: int
    y: int
    expected: tuple[int, int]

    def __str__(self) -> str:
        return (f"seq {self.seq} (mode {self.mode}, theta {self.theta}, x {self.x}, "
                f"y {self.y}) accepted at edge {self.accept_cycle}, "
                f"expected (u, v) = {self.expected}")


@dataclass(frozen=True)
class Delivery:
    """A transaction and the output that closed it."""
    txn: Transaction
    output_cycle: int
    got: tuple[int, int]

    @property
    def latency(self) -> int:
        return self.output_cycle - self.txn.accept_cycle

    @property
    def matches(self) -> bool:
        return self.got == self.txn.expected

    def __str__(self) -> str:
        return (f"{self.txn}, got {self.got} at edge {self.output_cycle} "
                f"(latency {self.latency})")


@dataclass
class Report:
    """Outcome of a scoreboard check.  ``ok`` is true when nothing is wrong."""
    cfg: Config
    accepted: int = 0
    delivered: int = 0
    flushed: int = 0
    # Accepted requests in order, one row (mode, theta, x, y) each.
    requests: np.ndarray = field(default_factory=lambda: np.empty((0, 4), dtype=np.int64))
    latencies: np.ndarray = field(default_factory=lambda: np.empty(0, dtype=np.int64))
    intervals: np.ndarray = field(default_factory=lambda: np.empty(0, dtype=np.int64))
    mismatches: list[Delivery] = field(default_factory=list)
    latency_errors: list[Delivery] = field(default_factory=list)
    lost: list[Transaction] = field(default_factory=list)
    stale: list[Output] = field(default_factory=list)
    unexpected: list[Output] = field(default_factory=list)
    tb_errors: list[str] = field(default_factory=list)
    protocol_errors: list[str] = field(default_factory=list)

    _FAILURES = ("mismatches", "latency_errors", "lost", "stale", "unexpected",
                 "tb_errors", "protocol_errors")

    @property
    def ok(self) -> bool:
        return not any(getattr(self, name) for name in self._FAILURES)

    def summary(self) -> str:
        """Counts, latency and interval statistics, then every failure category
        with up to ``SHOW`` entries in full context."""
        lines = [f"{self.cfg.name}: {self.accepted} accepted, {self.delivered} delivered, "
                 f"{self.flushed} flushed by reset"]
        if self.latencies.size:
            lines.append(f"  latency {_spread(self.latencies)} (expected {self.cfg.latency})")
        if self.intervals.size:
            lines.append(f"  accept intervals {_spread(self.intervals)}")
        for name in self._FAILURES:
            items = getattr(self, name)
            if items:
                lines.append(f"  {name.replace('_', ' ')}: {len(items)}")
                lines.extend(f"    {item}" for item in items[:SHOW])
                if len(items) > SHOW:
                    lines.append(f"    ... {len(items) - SHOW} more")
        return "\n".join(lines)

    def assert_ok(self) -> None:
        if not self.ok:
            raise AssertionError("scoreboard found errors\n" + self.summary())


def _spread(values: np.ndarray) -> str:
    lo, hi = int(values.min()), int(values.max())
    return f"{lo}" if lo == hi else f"{lo}..{hi}"


def _transactions(cfg: Config, accepts: list[Accept]) -> list[Transaction]:
    """Attach the oracle's prediction to every accepted request."""
    if not accepts:
        return []
    _, _, mode, theta, x, y = np.array(accepts, dtype=np.int64).T
    u, v = park_int_vec(cfg, mode, theta, x, y)[:2]
    return [Transaction(a.seq, a.cycle, a.mode, a.theta, a.x, a.y, (int(eu), int(ev)))
            for a, eu, ev in zip(accepts, u.tolist(), v.tolist())]


def check_events(cfg: Config, events: Iterable[Event], first_seq: int = 0) -> Report:
    """Replay ``events`` (in log order) against the integer oracle of ``cfg``.

    ``first_seq`` is the sequence number of the first accepted transaction:
    nonzero for a stretch cut from a longer run after a drain, when nothing
    accepted earlier is outstanding."""
    events = list(events)
    accepts = [e for e in events if isinstance(e, Accept)]
    report = Report(cfg, requests=np.array([[a.mode, a.theta, a.x, a.y] for a in accepts],
                                           dtype=np.int64).reshape(-1, 4))
    transactions = iter(_transactions(cfg, accepts))
    open_txns: deque[Transaction] = deque()
    deliveries: list[Delivery] = []
    last_reset = None
    last_cycle = {Accept: -1, Output: -1, Reset: -1}

    for event in events:
        kind = type(event)
        if kind in last_cycle:
            if event.cycle <= last_cycle[kind]:
                report.protocol_errors.append(f"{event}: not after the previous "
                                              f"{kind.__name__} event at edge {last_cycle[kind]}")
            last_cycle[kind] = event.cycle

        if kind is Accept:
            if event.seq != first_seq + report.accepted:
                report.protocol_errors.append(f"{event}: seq should be "
                                              f"{first_seq + report.accepted}")
            report.accepted += 1
            open_txns.append(next(transactions))
        elif kind is Output:
            if last_reset is not None and event.cycle <= last_reset + cfg.latency:
                report.stale.append(event)
            elif open_txns and open_txns[0].accept_cycle < event.cycle:
                deliveries.append(Delivery(open_txns.popleft(), event.cycle, (event.u, event.v)))
            else:
                report.unexpected.append(event)
        elif kind is Reset:
            overdue = [txn for txn in open_txns if txn.accept_cycle + cfg.latency < event.cycle]
            report.lost.extend(overdue)
            report.flushed += len(open_txns) - len(overdue)
            open_txns.clear()
            last_reset = event.cycle
        elif kind is TbError:
            report.tb_errors.append(event.text)
        elif kind is not Drained:
            raise TypeError(f"not a testbench event: {event!r}")

    report.lost.extend(open_txns)
    report.delivered = len(deliveries)
    report.latencies = np.array([d.latency for d in deliveries], dtype=np.int64)
    report.intervals = np.diff(np.array([a.cycle for a in accepts], dtype=np.int64))
    report.mismatches = [d for d in deliveries if not d.matches]
    report.latency_errors = [d for d in deliveries if d.latency != cfg.latency]
    return report


def check_stream(cfg: Config, mode, theta, x, y, stream: Stream) -> Report:
    """Check a ``rtlsim.run_stream`` result against the integer oracle.

    ``mode, theta, x, y`` are the arrays given to ``run_stream``.  The stream
    has already been checked for losses and extra outputs; this adds the
    values, the per-transaction latency and the accept intervals.
    """
    mode, theta, x, y = (np.ravel(a) for a in np.broadcast_arrays(mode, theta, x, y))
    n = len(stream.u)
    if len(mode) != n:
        raise ValueError(f"{len(mode)} requests but {n} stream results")
    exp_u, exp_v = park_int_vec(cfg, mode, theta, x, y)[:2]
    latencies = stream.output_cycle - stream.accept_cycle
    report = Report(cfg, accepted=n, delivered=n, latencies=latencies,
                    intervals=np.diff(stream.accept_cycle),
                    requests=np.stack([mode, theta, x, y], axis=1).astype(np.int64))

    def delivery(i: int) -> Delivery:
        txn = Transaction(i, int(stream.accept_cycle[i]), int(mode[i]), int(theta[i]),
                          int(x[i]), int(y[i]), (int(exp_u[i]), int(exp_v[i])))
        return Delivery(txn, int(stream.output_cycle[i]), (int(stream.u[i]), int(stream.v[i])))

    wrong_value = np.flatnonzero((stream.u != exp_u) | (stream.v != exp_v))
    wrong_latency = np.flatnonzero(latencies != cfg.latency)
    report.mismatches = [delivery(i) for i in wrong_value]
    report.latency_errors = [delivery(i) for i in wrong_latency]
    return report


def coverage(cfg: Config, requests: np.ndarray) -> dict[str, int]:
    """What accepted requests (rows of mode, theta, x, y) exercise in ``cfg``:
    requests per mode, requests with a component the integer oracle clips,
    and exact output rounding ties per output and sign: the word that the
    output rounding drops bits of (the datapath's sum, or a rotator core's
    final x_N or y_N) lies exactly half an output LSB between two codes."""
    mode, theta, x, y = np.asarray(requests, dtype=np.int64).reshape(-1, 4).T
    if cfg.family == "rotator":
        words, shift = rot_final_vec(mode, theta, x, y, cfg.n_iter), POST_SHIFT
    else:
        cos, sin = trig_int_vec(cfg, theta)
        words, shift = park_sums_vec(mode, x, y, cos, sin), OUT_SHIFT
    clip_u, clip_v = park_int_vec(cfg, mode, theta, x, y)[2:]
    counts = {"mode0": int(np.sum(mode == 0)), "mode1": int(np.sum(mode == 1)),
              "clipped": int(np.sum(clip_u | clip_v))}
    half, mask = 1 << (shift - 1), (1 << shift) - 1
    for name, total in zip("uv", words):
        tie = (total & mask) == half
        counts[f"ties_{name}_pos"] = int(np.sum(tie & (total > 0)))
        counts[f"ties_{name}_neg"] = int(np.sum(tie & (total < 0)))
    return counts
