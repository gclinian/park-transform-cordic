"""Transform backends: the Park / inverse-Park pair that sits in the control loop.

Every backend offers the same two calls,

    forward(i_alpha, i_beta, theta_e) -> TransformResult(i_d, i_q, ...)
    inverse(v_d, v_q, theta_e)        -> TransformResult(v_alpha, v_beta, ...)

with inputs and outputs in SI units (A, V; ``theta_e`` in electrical radians)
and per-transaction metadata.

``FloatPark``
    float64 rotation, no quantisation.  Its run is the floating-point control
    reference; its transaction fields are empty.
``ModelPark(cfg)``
    quantises exactly like the hardware path and evaluates the bit-exact
    integer oracle ``parkfx.park_int``; cycle stamps are synthesised from the
    configuration's latency and initiation interval.  A fast stand-in for the
    RTL used for development and the unit tests.
``RtlPark(cfg)``
    the same quantisation, but every transform is one transaction on a
    persistent RTL simulator process (``rtlsim.RtlSession``, docs/DESIGN.md
    section 6); one simulator instance per run.

Every backend states where its transaction ids come from in ``seq_source``
(``None`` for the float backend, which has no transactions).  ``RtlPark``
also scores the simulator's complete event log when it closes
(``scoreboard``).

Quantisation (both fixed-point backends): currents are divided by the 4 A base
and voltages by the 16 V base, then rounded half away from zero to signed Q2.14
and saturated (``parkfx.quantize_clip``); a clamp is reported per transaction.
The electrical angle code is ``round(theta_e / (2 pi) * 65536) mod 65536`` with
``theta_e = p theta_m``.  Outputs are decoded exactly and scaled back by the base.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace

from parkfx import Config, decode, park_int, quantize_clip
from parkfx.fixed import PHASE_CODES, round_half_away

from .frames import inverse_park, park

FORWARD, INVERSE = 0, 1     # the RTL mode bit


@dataclass(frozen=True)
class TransformResult:
    out0: float                    # i_d (forward) or v_alpha (inverse), SI units
    out1: float                    # i_q (forward) or v_beta (inverse)
    theta_code: int | None = None  # phase code sent with the transaction
    input_clipped: bool | None = None
    seq: int | None = None         # accepted-transaction index
    accept_cycle: int | None = None
    output_cycle: int | None = None
    x_code: int | None = None      # Q2.14 input and output words of the transaction
    y_code: int | None = None
    u_code: int | None = None
    v_code: int | None = None


def angle_code(theta_e: float) -> int:
    """Unsigned 16-bit phase code of an electrical angle in radians."""
    return round_half_away(theta_e / (2.0 * math.pi) * PHASE_CODES) % PHASE_CODES


SEQ_FROM_MODEL = "synthesised by ModelPark (accepted-transaction counter)"
SEQ_FROM_HARNESS = "returned by the RTL harness (testbench accepted-transaction index)"
SEQ_COUNTED_LOCALLY = ("counted by RtlPark: the harness result carries no sequence id, so the "
                       "consecutive-id check only checks RtlPark; transaction order is "
                       "evidenced by the cycle stamps")


class _Backend:
    """Context-manager plumbing shared by all backends."""
    kind: str
    name: str
    seq_source: str | None = None

    def close(self) -> None:
        """Release external resources (only the RTL backend holds any)."""

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        self.close()


class FloatPark(_Backend):
    kind = "float"
    name = "float"

    def forward(self, i_alpha: float, i_beta: float, theta_e: float) -> TransformResult:
        return TransformResult(*park(i_alpha, i_beta, theta_e))

    def inverse(self, v_d: float, v_q: float, theta_e: float) -> TransformResult:
        return TransformResult(*inverse_park(v_d, v_q, theta_e))


class _QuantisedPark(_Backend):
    """Quantise, run one transaction per transform, decode."""

    def __init__(self, cfg: Config, current_base: float, voltage_base: float):
        self.cfg = cfg
        self.name = cfg.name
        self.current_base = current_base
        self.voltage_base = voltage_base

    def forward(self, i_alpha: float, i_beta: float, theta_e: float) -> TransformResult:
        return self._run(FORWARD, i_alpha, i_beta, theta_e, self.current_base)

    def inverse(self, v_d: float, v_q: float, theta_e: float) -> TransformResult:
        return self._run(INVERSE, v_d, v_q, theta_e, self.voltage_base)

    def _run(self, mode: int, a: float, b: float, theta_e: float, base: float) -> TransformResult:
        x, clip_x = quantize_clip(a / base)
        y, clip_y = quantize_clip(b / base)
        code = angle_code(theta_e)
        u, v, seq, accept, output = self._transact(mode, code, x, y)
        return TransformResult(decode(u) * base, decode(v) * base, code,
                               clip_x or clip_y, seq, accept, output, x, y, u, v)

    def _transact(self, mode: int, theta: int, x: int, y: int) -> tuple[int, int, int, int, int]:
        """One transaction -> ``(u, v, seq, accept_cycle, output_cycle)``."""
        raise NotImplementedError


class ModelPark(_QuantisedPark):
    """Bit-exact integer oracle with synthesised cycle stamps.

    Stamps follow the edge convention of docs/DESIGN.md 4.1 for a chain of
    dependent transactions on an always-ready sink: transaction n is accepted
    at the earliest edge allowed both by the data dependency (its inputs are
    computed from the previous result, which is sampled at that result's
    output edge, so the request can transfer one edge later) and by the core's
    initiation interval; it is output ``cfg.latency`` edges after acceptance.
    The first transaction is accepted at edge 0.
    """
    kind = "model"
    seq_source = SEQ_FROM_MODEL

    def __init__(self, cfg: Config, current_base: float, voltage_base: float):
        super().__init__(cfg, current_base, voltage_base)
        self._seq = 0
        self._next_accept = 0

    def _transact(self, mode, theta, x, y):
        u, v, _, _ = park_int(self.cfg, mode, theta, x, y)
        seq, accept = self._seq, self._next_accept
        output = accept + self.cfg.latency
        self._seq += 1
        self._next_accept = max(output + 1, accept + self.cfg.ii)
        return u, v, seq, accept, output


class RtlPark(_QuantisedPark):
    """One persistent RTL simulator session; every transform is one transaction.

    ``RtlSession.transact(mode, theta, x, y)`` may return either the 4-tuple
    ``(u, v, accept_cycle, output_cycle)`` that docs/DESIGN.md section 6
    specifies, or an object with those attributes plus, optionally, ``seq``
    (the testbench's accepted-transaction index from its ``A`` event).  Without
    a harness ``seq`` the transactions are numbered here; ``seq_source`` records
    which of the two applied, and the result shape must not change within a run.
    """
    kind = "rtl"

    def __init__(self, cfg: Config, current_base: float, voltage_base: float, session=None):
        super().__init__(cfg, current_base, voltage_base)
        if session is None:
            # Imported here so that everything else in the package runs without
            # a simulator installation (sim/ is on PYTHONPATH after `source env.sh`).
            import rtlsim
            session = rtlsim.RtlSession(cfg)
        self._session = session
        self._sent = 0
        self.scoreboard: dict | None = None

    def _transact(self, mode, theta, x, y):
        result = self._session.transact(mode, theta, x, y)
        if hasattr(result, "accept_cycle"):
            u, v = result.u, result.v
            accept, output = result.accept_cycle, result.output_cycle
            seq = getattr(result, "seq", None)
        else:
            u, v, accept, output = result
            seq = None
        source = SEQ_COUNTED_LOCALLY if seq is None else SEQ_FROM_HARNESS
        if self.seq_source not in (None, source):
            raise RuntimeError("the harness changed its transact() result shape within one run")
        self.seq_source = source
        if seq is None:
            seq = self._sent
        self._sent += 1
        return u, v, seq, accept, output

    def close(self) -> None:
        """Close the session (which watches for a spurious output after the last
        result), then replay its whole event log through the regression's
        scoreboard against the integer oracle (``scoreboard.check_events``):
        an account of the run that does not depend on this module's own
        bookkeeping.  A stand-in session without an event log is not scored."""
        self._session.close()
        events = getattr(self._session, "events", None)
        if events is not None and self.scoreboard is None:
            import scoreboard
            self.scoreboard = scoreboard_record(scoreboard.check_events(self.cfg, events))


def scoreboard_record(report) -> dict:
    """Counts of a ``scoreboard.Report`` (JSON-ready)."""
    failures = {name: len(getattr(report, name)) for name in report._FAILURES}
    lat = report.latencies
    return {"ok": bool(report.ok), "accepted": int(report.accepted),
            "delivered": int(report.delivered), "flushed_by_reset": int(report.flushed),
            "latency_min": int(lat.min()) if lat.size else None,
            "latency_max": int(lat.max()) if lat.size else None,
            "failures": failures}


class ZeroVoltageFault(_Backend):
    """Fault injection: the inverse transform's returned stationary voltages are
    replaced by zero.  Both transactions still run on the wrapped backend, so
    the transaction bookkeeping of the faulty run stays complete."""

    def __init__(self, inner: _Backend):
        self.inner = inner
        self.kind = inner.kind
        self.name = inner.name

    @property
    def seq_source(self) -> str | None:
        return self.inner.seq_source

    def forward(self, i_alpha: float, i_beta: float, theta_e: float) -> TransformResult:
        return self.inner.forward(i_alpha, i_beta, theta_e)

    def inverse(self, v_d: float, v_q: float, theta_e: float) -> TransformResult:
        return replace(self.inner.inverse(v_d, v_q, theta_e), out0=0.0, out1=0.0)

    @property
    def scoreboard(self) -> dict | None:
        return getattr(self.inner, "scoreboard", None)

    def close(self) -> None:
        self.inner.close()


BACKEND_KINDS = ("model", "rtl")


def make_backend(kind: str, config_name: str, current_base: float,
                 voltage_base: float) -> _Backend:
    """Backend of ``kind`` ("float", "model" or "rtl") for one configuration."""
    if kind == "float":
        return FloatPark()
    cls = {"model": ModelPark, "rtl": RtlPark}.get(kind)
    if cls is None:
        raise ValueError(f"unknown backend kind {kind!r}")
    return cls(Config.from_name(config_name), current_base, voltage_base)
