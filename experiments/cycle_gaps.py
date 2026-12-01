"""Cycle behaviour under random gaps and resets (SPEC.md section 3, "Cycle behavior").

    python -m experiments.cycle_gaps                  # simulate, then tabulate
    python -m experiments.cycle_gaps --configs rfold14 --xcheck-configs
    python -m experiments.cycle_gaps --from-logs      # re-tabulate the committed logs

``experiments.cycle`` offers a request on every cycle.  This experiment offers
the same requests with random idle gaps between them and resets the core with
work in flight, which the continuous stream never does.  Every configuration
of ``params/manifest.json`` runs one seeded command stream on the reference
simulator (VCS):

    R 2 | T <request 0> 0 | T <request k> g_k for k = 1..N | D

with ``g_k`` uniform in ``0..GAP_MAX`` and, right after the acceptance of the
requests in ``RESET_AFTER``, an ``R 1`` (one reset edge) whose next request is
offered with gap 0.  The ``RESET_BURST`` requests up to each such reset are
offered back to back (gap 0), so a reset finds several transactions in flight
in a pipelined core.  A ``T`` with gap ``g`` holds ``in_valid`` low for ``g``
edges after the edge that ended the previous command, then offers the request
until it is accepted (docs/DESIGN.md 5), so its *offer edge* is known from the
command stream and the event log alone.  The five designs (the manifest
defaults and their rotator counterparts) run a second time on the cross-check
simulator (Xcelium).

Measured from each event log (no design value is used to measure):

* the latency of every delivered transaction, pairing outputs with acceptances
  in order between resets (the core delivers in order; a reset discards what
  is in flight);
* the first request after every reset, the power-up reset included: edges from
  the last reset edge to its acceptance and to its output, and its latency;
* the *wait* of every request, acceptance edge - offer edge: the edges it was
  offered with ``in_ready`` low;
* the accept intervals between resets, their mean (the throughput the core
  delivers under this load) and the mean wait.

Design values (``parkfx.Config``, docs/DESIGN.md 9.3) are put next to them: the
latency, and the wait the handshake predicts, ``max(0, a_prev + II - offer)``
for a request offered after an acceptance ``a_prev`` of the same reset segment
(``in_ready`` is low for the ``II - 1`` edges after an acceptance and high
otherwise), 0 for the first request after a reset (a reset clears ``busy``).
The integer oracle checks every result (``scoreboard.check_events``).

Writes ``results/cycle/``:

    gaps/<config>_<sim>.log   raw event stream of every run (testbench format)
    gaps.csv, gaps.md         measured and design numbers, checks
    gaps_record.json          simulators, exact commands, stimulus, seed, sources

The exit status is 1 when any check fails; failing rows stay in the tables.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Sequence

import numpy as np

import rtlsim
import scoreboard
from experiments import cycle
from experiments import cycle_metrics as cm
from experiments import cycle_record as rec
from experiments.cycle_markdown import spread, table
from parkfx import Config, load_manifest
from rtlsim import Accept, Drained, Event, Output, Reset

OUT_DIR = cycle.OUT_DIR
EVENTS_DIR = OUT_DIR / "gaps"
CSV_PATH = OUT_DIR / "gaps.csv"
MD_PATH = OUT_DIR / "gaps.md"
RECORD_PATH = OUT_DIR / "gaps_record.json"

REQUESTS = 1024                    # requests after the first one
GAP_MAX = 31                       # gaps uniform in 0..31: shorter and longer than every
                                   # folded II of the manifest (2..17)
GAP_STREAM = 1                     # gaps: numpy.random.default_rng([seed, GAP_STREAM])
POWER_UP_RESET_EDGES = 2
RESET_AFTER = (256, 512, 768)      # an R 1 right after these requests' acceptance
RESET_BURST = 4                    # the requests up to each of them come back to back,
                                   # so a pipelined core has several in flight at the reset
MID_RUN_RESET_EDGES = 1


class GapError(ValueError):
    """The event log does not fit the command stream."""


# --------------------------------------------------------------------------
# Stimulus
# --------------------------------------------------------------------------

def gaps(n: int, seed: int) -> np.ndarray:
    """``n`` gaps uniform in ``0..GAP_MAX``, from a generator of their own, so the
    requests stay those of ``experiments.cycle``."""
    return np.random.default_rng([seed, GAP_STREAM]).integers(0, GAP_MAX + 1, n)


def commands(requests: np.ndarray, gap: np.ndarray) -> list[tuple]:
    """The gap stream: request 0 at the first edge after the power-up reset,
    request k after ``gap[k - 1]`` idle edges, a reset after the requests of
    ``RESET_AFTER``, gap 0 for the ``RESET_BURST`` requests up to a reset and
    for the request after it."""
    if len(gap) != len(requests) - 1:
        raise ValueError("one gap per request after the first")
    back_to_back = {k - j for k in RESET_AFTER for j in range(RESET_BURST)}
    cmds: list[tuple] = [("R", POWER_UP_RESET_EDGES), ("T", *map(int, requests[0]), 0)]
    after_reset = False
    for k in range(1, len(requests)):
        forced = after_reset or k in back_to_back
        cmds.append(("T", *map(int, requests[k]), 0 if forced else int(gap[k - 1])))
        after_reset = k in RESET_AFTER
        if after_reset:
            cmds.append(("R", MID_RUN_RESET_EDGES))
    return cmds + [("D",)]


# --------------------------------------------------------------------------
# Offers and transactions, from the command stream and the event log
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Offer:
    """One ``T`` command: when it was offered and accepted."""
    seq: int
    gap: int
    offer: int                   # first edge with the request offered
    accept: int                  # its input transfer edge
    previous: int | None         # acceptance before it in the same reset segment
    reset: int | None            # last reset edge, for the first request after a reset

    @property
    def wait(self) -> int:
        return self.accept - self.offer


def offers(cmds: Sequence[tuple], events: Sequence[Event]) -> list[Offer]:
    """The offer edge of every ``T``: the edge that ended the previous command
    (its last reset edge, its acceptance or the drain's last edge) + gap + 1."""
    accepts = iter([e for e in events if isinstance(e, Accept)])
    resets = iter([e for e in events if isinstance(e, Reset)])
    drains = iter([e for e in events if isinstance(e, Drained)])
    end, previous, reset, out = -1, None, None, []
    try:
        for c in cmds:
            if c[0] == "R":
                for _ in range(c[1]):
                    edge = next(resets).cycle
                    if edge != end + 1:
                        raise GapError(f"reset edge {edge}, expected {end + 1}")
                    end = edge
                previous, reset = None, end
            elif c[0] == "T":
                a = next(accepts)
                offer = end + c[-1] + 1
                if a.cycle < offer:
                    raise GapError(f"request {a.seq} accepted at edge {a.cycle}, before its "
                                   f"offer at edge {offer}")
                out.append(Offer(a.seq, c[-1], offer, a.cycle, previous, reset))
                end, previous, reset = a.cycle, a.cycle, None
            elif c[0] == "I":
                end += c[1]
            elif c[0] == "D":
                end = next(drains).cycle
            else:
                raise GapError(f"command {c[0]} is not part of a gap stream")
    except StopIteration:
        raise GapError("the event log ends before the command stream") from None
    if next(accepts, None) is not None:
        raise GapError("more input transfers than T commands")
    return out


@dataclass(frozen=True)
class Delivered:
    seq: int
    accept: int
    output: int

    @property
    def latency(self) -> int:
        return self.output - self.accept


def deliveries(events: Sequence[Event]) -> tuple[list[Delivered], int]:
    """Outputs paired in order with the acceptances of their reset segment, and
    the number of acceptances a reset discarded (in flight at the reset)."""
    open_: deque[Accept] = deque()
    out, flushed = [], 0
    for e in events:
        if isinstance(e, Accept):
            open_.append(e)
        elif isinstance(e, Output):
            if not open_:
                raise GapError(f"output at edge {e.cycle} with nothing accepted")
            a = open_.popleft()
            out.append(Delivered(a.seq, a.cycle, e.cycle))
        elif isinstance(e, Reset):
            flushed += len(open_)
            open_.clear()
    if open_:
        raise GapError(f"{len(open_)} accepted requests never delivered")
    return out, flushed


# --------------------------------------------------------------------------
# Metrics
# --------------------------------------------------------------------------

def predicted_wait(o: Offer, ii: int) -> int:
    """The handshake's wait: ``in_ready`` is low for the ``ii - 1`` edges after
    an acceptance; a reset leaves it high."""
    return 0 if o.previous is None else max(0, o.previous + ii - o.offer)


@dataclass(frozen=True)
class GapMetrics:
    requests: int
    resets: int
    gap: cm.Spread
    accepted: int
    delivered: int
    flushed: int
    latency: cm.Spread
    first_latency: cm.Spread          # first request after each reset
    reset_to_accept: cm.Spread        # its acceptance - last reset edge
    reset_to_output: cm.Spread        # its output - last reset edge (delivered ones)
    wait: cm.Spread
    wait_total: int
    waiting_requests: int
    interval: cm.Spread               # accept intervals between resets
    mean_interval: float
    mean_wait: float                  # over every request, waiting or not
    mean_wait_of_waiting: float | None  # over the requests that waited (None if none did)
    design_wait_total: int
    wait_mismatches: int              # requests whose wait differs from predicted_wait


def measure(cfg: Config, cmds: Sequence[tuple], events: Sequence[Event]) -> GapMetrics:
    offered = offers(cmds, events)
    done, flushed = deliveries(events)
    by_seq = {d.seq: d for d in done}
    firsts = [o for o in offered if o.reset is not None]
    first_done = [by_seq[o.seq] for o in firsts if o.seq in by_seq]
    waits = np.array([o.wait for o in offered], dtype=np.int64)
    predicted = np.array([predicted_wait(o, cfg.ii) for o in offered], dtype=np.int64)
    intervals = np.array([o.accept - o.previous for o in offered if o.previous is not None],
                         dtype=np.int64)
    return GapMetrics(
        requests=len(offered), resets=len(firsts),
        gap=cm.Spread.of(o.gap for o in offered),
        accepted=len(offered), delivered=len(done), flushed=flushed,
        latency=cm.Spread.of(d.latency for d in done),
        first_latency=cm.Spread.of(d.latency for d in first_done),
        reset_to_accept=cm.Spread.of(o.accept - o.reset for o in firsts),
        reset_to_output=cm.Spread.of(by_seq[o.seq].output - o.reset for o in firsts
                                     if o.seq in by_seq),
        wait=cm.Spread.of(waits), wait_total=int(waits.sum()),
        waiting_requests=int((waits > 0).sum()),
        interval=cm.Spread.of(intervals), mean_interval=float(intervals.mean()),
        mean_wait=float(waits.mean()),
        mean_wait_of_waiting=float(waits[waits > 0].mean()) if (waits > 0).any() else None,
        design_wait_total=int(predicted.sum()),
        wait_mismatches=int((waits != predicted).sum()),
    )


def checks(cfg: Config, m: GapMetrics) -> dict[str, str]:
    def verdict(ok: bool) -> str:
        return cm.PASS if ok else cm.FAIL

    return {
        "check_latency_vs_design": verdict(m.latency is not None
                                           and m.latency.equals(cfg.latency)),
        "check_first_after_reset": verdict(m.reset_to_accept is not None
                                           and m.reset_to_accept.equals(1)
                                           and m.first_latency is not None
                                           and m.first_latency.equals(cfg.latency)),
        "check_wait_vs_design": verdict(m.wait_mismatches == 0),
        "check_no_wait_at_ii_1": (verdict(m.wait.hi == 0) if cfg.ii == 1
                                  else cm.NOT_APPLICABLE),
    }


def oracle_counts(cfg: Config, events: Sequence[Event]) -> dict[str, int]:
    report = scoreboard.check_events(cfg, events)
    return {
        "oracle_transactions": report.accepted,
        "oracle_delivered": report.delivered,
        "oracle_flushed": report.flushed,
        "oracle_mismatches": len(report.mismatches),
        "oracle_losses": len(report.lost),
        "oracle_duplicates": len(report.unexpected),
        "oracle_stale": len(report.stale),
        "oracle_tb_errors": len(report.tb_errors) + len(report.protocol_errors),
    }


def oracle_ok(counts: dict[str, int]) -> bool:
    return (counts["oracle_delivered"] + counts["oracle_flushed"] == counts["oracle_transactions"]
            and not any(counts[k] for k in ("oracle_mismatches", "oracle_losses",
                                            "oracle_duplicates", "oracle_stale",
                                            "oracle_tb_errors")))


# --------------------------------------------------------------------------
# CSV rows
# --------------------------------------------------------------------------

COLUMNS: dict[str, str] = {
    "config": "configuration name (params/manifest.json)",
    "role": "default, sweep, extension or arch-extension",
    "arch": "architecture (parkfx.Config.arch)",
    "defines": "compile-time defines of the simulated park_core",
    "sim": "simulator of this row",
    "simulator": "simulator version",
    "requests": "T commands of the stream",
    "resets": "resets of the stream: the power-up reset and the mid-run ones",
    "gap_min": "smallest gap of a T command (idle edges before the offer)",
    "gap_max": "largest gap of a T command",
    "transactions": "accepted requests",
    "delivered": "results delivered (measured)",
    "flushed": "accepted requests a reset discarded while in flight (measured)",
    "measured_latency_min": "smallest latency of a delivered transaction (edges)",
    "measured_latency_max": "largest latency of a delivered transaction (edges)",
    "measured_first_latency_min": "smallest latency of the first request after a reset",
    "measured_first_latency_max": "largest latency of the first request after a reset",
    "measured_reset_to_accept_min": "smallest distance from the last reset edge to the "
                                    "acceptance of the next request, offered at the first "
                                    "edge after the reset",
    "measured_reset_to_accept_max": "largest such distance",
    "measured_reset_to_output_min": "smallest distance from the last reset edge to the first "
                                    "output after it",
    "measured_reset_to_output_max": "largest such distance",
    "measured_wait_min": "smallest wait: acceptance edge - offer edge of a request",
    "measured_wait_max": "largest wait",
    "measured_wait_total": "sum of the waits of all requests (edges)",
    "measured_waiting_requests": "requests that waited at least one edge for in_ready",
    "measured_mean_wait": "mean wait per request, over every request of the run, waiting or "
                          "not (edges): measured_wait_total / requests",
    "measured_mean_wait_of_waiting": "mean wait of the requests that waited at least one edge "
                                     "(edges): measured_wait_total / measured_waiting_requests; "
                                     "empty when no request waited",
    "measured_interval_min": "smallest accept interval within a reset segment",
    "measured_interval_max": "largest accept interval within a reset segment",
    "measured_mean_interval": "mean accept interval within reset segments (edges per "
                              "accepted request under this load)",
    "design_latency": "core latency of docs/DESIGN.md 9.3 (parkfx.Config.latency)",
    "design_ii": "initiation interval of docs/DESIGN.md 9.3 (parkfx.Config.ii)",
    "design_wait_total": "sum of the predicted waits max(0, previous acceptance + II - offer)",
    "wait_mismatches": "requests whose measured wait differs from the predicted wait",
    "check_latency_vs_design": "every delivered latency = design_latency",
    "check_first_after_reset": "every first request after a reset is accepted 1 edge after "
                               "the reset and has the design latency",
    "check_wait_vs_design": "every request's wait = the predicted wait",
    "check_no_wait_at_ii_1": "no request waited, where the design II is 1 (in_ready "
                             "constant 1), else n/a",
    "oracle_transactions": "input transfers seen by the scoreboard",
    "oracle_delivered": "outputs matched to an accepted request",
    "oracle_flushed": "accepted requests in flight at a reset (discarded by design)",
    "oracle_mismatches": "delivered (u, v) different from the integer oracle",
    "oracle_losses": "accepted requests neither delivered nor flushed",
    "oracle_duplicates": "outputs with no outstanding request",
    "oracle_stale": "outputs within the latency after a reset edge",
    "oracle_tb_errors": "testbench error and event-order errors",
    "check_oracle": "every request delivered once or flushed by a reset, bit-exact to the "
                    "integer oracle",
    "event_log": "the run's event log (relative to results/cycle)",
    "event_log_sha256": "SHA-256 of the event log",
    "check_cross_sim": "event log byte-identical to the reference simulator's log of the "
                       "same configuration (n/a on reference-simulator rows)",
    "error": "why the row has no complete measurement (empty when it has one)",
}


def _spread_cells(name: str, s: cm.Spread | None) -> dict[str, str]:
    return {f"{name}_min": "" if s is None else str(s.lo),
            f"{name}_max": "" if s is None else str(s.hi)}


def measured_cells(m: GapMetrics) -> dict[str, str]:
    cells = {"requests": str(m.requests), "resets": str(m.resets),
             "transactions": str(m.accepted), "delivered": str(m.delivered),
             "flushed": str(m.flushed), "measured_wait_total": str(m.wait_total),
             "measured_waiting_requests": str(m.waiting_requests),
             "measured_mean_wait": f"{m.mean_wait:.3f}",
             "measured_mean_wait_of_waiting": ("" if m.mean_wait_of_waiting is None
                                               else f"{m.mean_wait_of_waiting:.3f}"),
             "measured_mean_interval": f"{m.mean_interval:.3f}",
             "design_wait_total": str(m.design_wait_total),
             "wait_mismatches": str(m.wait_mismatches)}
    for name, s in (("gap", m.gap), ("measured_latency", m.latency),
                    ("measured_first_latency", m.first_latency),
                    ("measured_reset_to_accept", m.reset_to_accept),
                    ("measured_reset_to_output", m.reset_to_output),
                    ("measured_wait", m.wait), ("measured_interval", m.interval)):
        cells.update(_spread_cells(name, s))
    return cells


def _base_row(cfg: Config, role: str, sim: str, simulator: str) -> dict[str, str]:
    row = dict.fromkeys(COLUMNS, "")
    row.update(cm.identity_cells(cfg, role, sim, simulator))
    row.update({"design_latency": str(cfg.latency), "design_ii": str(cfg.ii)})
    return row


def result_row(cfg: Config, role: str, sim: str, simulator: str, cmds: Sequence[tuple],
               events: Sequence[Event]) -> dict[str, str]:
    """One CSV row from a run's events; a log that does not fit the stream still
    gives a row, with failed checks and ``error`` saying why."""
    row = _base_row(cfg, role, sim, simulator)
    counts = oracle_counts(cfg, events)
    row.update({k: str(v) for k, v in counts.items()})
    row["check_oracle"] = cm.PASS if oracle_ok(counts) else cm.FAIL
    try:
        metrics = measure(cfg, cmds, events)
    except (GapError, KeyError, ValueError) as exc:
        row.update({k: cm.FAIL for k in COLUMNS if k.startswith("check_")})
        row["error"] = str(exc)
        return row
    row.update(measured_cells(metrics))
    row.update(checks(cfg, metrics))
    return row


def failed_row(cfg: Config, role: str, sim: str, simulator: str, error: str) -> dict[str, str]:
    row = _base_row(cfg, role, sim, simulator)
    row.update({k: cm.FAIL for k in COLUMNS if k.startswith("check_")})
    row["error"] = error
    return row


# --------------------------------------------------------------------------
# Runs and record
# --------------------------------------------------------------------------

def log_name(name: str, sim: str) -> str:
    return f"gaps/{name}_{sim}.log"


def stream(seed: int, requests: int = REQUESTS) -> list[tuple]:
    return commands(cycle.stimulus(requests + 1, seed), gaps(requests, seed))


def select_runs(configs: list[str] | None, xcheck: list[str] | None, sim: str,
                xcheck_sim: str) -> list[cycle.Run]:
    """Reference runs of ``configs`` (default: the manifest) and cross-check runs
    of ``xcheck`` (default: the five designs among them)."""
    roles = {e.config.name: e.role for e in load_manifest()}
    names = configs if configs is not None else list(roles)
    if xcheck is None:
        xcheck = [n for n in cycle.designs() if n in names]

    def run(name: str, on: str) -> cycle.Run:
        return cycle.Run(Config.from_name(name), roles.get(name, "not in manifest"), on)

    return [run(n, sim) for n in names] + [run(n, xcheck_sim) for n in xcheck]


def simulate(run: cycle.Run, cmds: list[tuple]) -> str:
    try:
        events = cycle.run_batch(run.cfg, cmds, run.sim, allow_errors=True)
    except (rtlsim.RtlSimError, OSError) as exc:
        return rec.scrub(f"{type(exc).__name__}: {exc}").splitlines()[0]
    rec.write_text(OUT_DIR / log_name(run.cfg.name, run.sim), "".join(f"{e}\n" for e in events))
    return ""


def run_all(runs: list[cycle.Run], cmds: list[tuple], jobs: int) -> dict[str, str]:
    for r in runs:
        (OUT_DIR / log_name(r.cfg.name, r.sim)).unlink(missing_ok=True)
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        errors = list(pool.map(lambda r: simulate(r, cmds), runs))
    keep = {OUT_DIR / log_name(r.cfg.name, r.sim) for r in runs}
    for path in sorted(EVENTS_DIR.glob("*.log")):
        if path not in keep:
            path.unlink()
    return {log_name(r.cfg.name, r.sim): e for r, e in zip(runs, errors)}


def make_record(runs: list[cycle.Run], errors: dict[str, str], reference: str,
                cmds: list[tuple], seed: int, argv: list[str]) -> dict:
    sims = sorted({r.sim for r in runs})
    return {
        "experiment": "cycle behaviour under random gaps and resets, SPEC.md section 3",
        "command": rec.portable(" ".join(["python -m experiments.cycle_gaps", *argv])).strip(),
        "reference_simulator": reference,
        "simulators": {sim: rtlsim.simulator_version(sim) for sim in sims},
        "stimulus": {
            "seed_key": cycle.SEED_KEY, "seed": seed,
            "requests": "the first requests of the experiments.cycle stream (same seed)",
            "gaps": f"numpy.random.default_rng([seed, {GAP_STREAM}]).integers(0, {GAP_MAX + 1}, "
                    f"{REQUESTS}): gap of request k = 1..{REQUESTS}, uniform in 0..{GAP_MAX}; "
                    f"0 for the {RESET_BURST} requests up to a mid-run reset and for the "
                    "request after a reset",
            "commands": f"R {POWER_UP_RESET_EDGES} | T <request 0> 0 | T <request k> <gap k> "
                        f"for k = 1..{REQUESTS}, with R {MID_RUN_RESET_EDGES} right after "
                        f"requests {', '.join(map(str, RESET_AFTER))} | D",
            "command_stream": [rtlsim.format_command(c) for c in cmds],
            "command_stream_sha256": rec.sha256_text(cycle.command_text(cmds)),
            "offer_edge": "a T with gap g is offered from the edge that ended the previous "
                          "command + g + 1 until accepted (docs/DESIGN.md 5)",
        },
        "run_commands": {sim: rec.run_command_template(sim) for sim in sims},
        "runs": [{"config": r.cfg.name, "role": r.role, "sim": r.sim,
                  "parameter_set": r.cfg.defines,
                  "compile_command": rec.compile_command(r.cfg, r.sim),
                  "event_log": log_name(r.cfg.name, r.sim),
                  "error": errors[log_name(r.cfg.name, r.sim)]} for r in runs],
        **rec.python_record(),
        "sources_sha256": rec.sources_sha256(),
    }


def record_commands(record: dict) -> list[tuple]:
    """The command stream of a record, parsed back from its text."""
    out = []
    for line in record["stimulus"]["command_stream"]:
        op, *args = line.split()
        out.append((op, *map(int, args)))
    return out


def tabulate(record: dict) -> list[dict[str, str]]:
    cmds = record_commands(record)
    if rec.sha256_text(cycle.command_text(cmds)) != record["stimulus"]["command_stream_sha256"]:
        raise SystemExit(f"{rec.relative(RECORD_PATH)}: the command stream does not match "
                         "its hash")
    rows, digests = [], {}
    for entry in record["runs"]:
        cfg, sim = Config.from_name(entry["config"]), entry["sim"]
        simulator = record["simulators"][sim]
        log = OUT_DIR / entry["event_log"]
        if entry["error"] or not log.is_file():
            row = failed_row(cfg, entry["role"], sim, simulator,
                             entry["error"] or "event log missing")
        else:
            text = log.read_text()
            row = result_row(cfg, entry["role"], sim, simulator, cmds,
                             rtlsim.parse_events(text.splitlines()))
            row["event_log"], row["event_log_sha256"] = entry["event_log"], rec.sha256_text(text)
            digests[(cfg.name, sim)] = row["event_log_sha256"]
        rows.append(row)
    reference = record["reference_simulator"]
    for row in rows:
        ref = digests.get((row["config"], reference))
        if row["sim"] == reference or (row["error"] == "" and ref is None):
            row["check_cross_sim"] = cm.NOT_APPLICABLE
        elif row["error"] == "":
            row["check_cross_sim"] = cm.PASS if row["event_log_sha256"] == ref else cm.FAIL
    return rows


# --------------------------------------------------------------------------
# Markdown
# --------------------------------------------------------------------------

def _verdict(row: dict[str, str]) -> str:
    return cm.PASS if cm.row_ok(row) else f"**{cm.FAIL}**"


def gap_table(rows: list[dict[str, str]]) -> str:
    headers = ["Config", "Latency, measured", "Latency, design",
               "First request after a reset: accepted after (edges) / latency, measured",
               "II, design", "Requests that waited for in_ready", "Wait (edges), measured",
               "Mean wait (edges): per request / per waiting request",
               "Waits equal to the handshake's prediction", "Mean accept interval (edges)",
               "Flushed by reset", "Oracle mismatches / transactions", "All checks"]
    body = [[r["config"], spread(r["measured_latency_min"], r["measured_latency_max"]),
             r["design_latency"],
             f"{spread(r['measured_reset_to_accept_min'], r['measured_reset_to_accept_max'])} / "
             f"{spread(r['measured_first_latency_min'], r['measured_first_latency_max'])}",
             r["design_ii"], f"{r['measured_waiting_requests']} of {r['requests']}"
             if r["requests"] else "–",
             spread(r["measured_wait_min"], r["measured_wait_max"]),
             f"{r['measured_mean_wait']} / {r['measured_mean_wait_of_waiting'] or '–'}"
             if r["requests"] else "–",
             f"{int(r['requests']) - int(r['wait_mismatches'])} of {r['requests']}"
             if r["requests"] else "–",
             r["measured_mean_interval"] or "–", r["flushed"] or "–",
             f"{r['oracle_mismatches']} / {r['oracle_transactions']}"
             if r["oracle_mismatches"] != "" else "–", _verdict(r)] for r in rows]
    return table(headers, body, [False, True, True, True, True, True, True, True, True, True,
                                 True, True, False])


def cross_table(rows: list[dict[str, str]], reference: str) -> str:
    headers = ["Config", "Simulator", "Latency, measured", "Wait (edges), measured",
               f"Event log identical to {reference}", "All checks"]
    body = [[r["config"], r["simulator"],
             spread(r["measured_latency_min"], r["measured_latency_max"]),
             spread(r["measured_wait_min"], r["measured_wait_max"]), r["check_cross_sim"],
             _verdict(r)] for r in rows]
    return table(headers, body, [False, False, True, True, False, False])


def markdown(rows: list[dict[str, str]], record: dict) -> str:
    reference = record["reference_simulator"]
    stim = record["stimulus"]
    main = [r for r in rows if r["sim"] == reference]
    other = [r for r in rows if r["sim"] != reference]
    failed = [r for r in rows if not cm.row_ok(r)]
    parts = [
        "# Cycle behaviour under random gaps and resets\n\n",
        f"Generated by `{record['command']}` from `gaps.csv`. Every configuration ran "
        f"`{stim['commands']}` (seed `{stim['seed_key']}` = {stim['seed']}; gaps: "
        f"{stim['gaps']}). All numbers are clock edges. *Wait* = acceptance edge - offer edge "
        "of a request (the edges it was offered while `in_ready` was low); the offer edge "
        "follows from the command stream (`gaps_record.json`, `offer_edge`). *Measured* "
        "columns come from the event logs in `gaps/`; *design* columns from `parkfx.Config` "
        "(docs/DESIGN.md 9.3); the predicted wait is max(0, previous acceptance + II - offer "
        "edge) within a reset segment and 0 after a reset.\n\n",
        f"## Reference simulator: {main[0]['simulator'] if main else reference}\n\n",
        gap_table(main),
    ]
    if other:
        parts += ["\n## Cross-check simulator\n\n", cross_table(other, reference)]
    parts += ["\n## Failures\n\n"]
    parts += ["".join(f"- **{r['config']} on {r['sim']}**: "
                      + (r["error"] or ", ".join(k for k in r if k.startswith("check_")
                                                 and r[k] == cm.FAIL)) + "\n" for r in failed)
              if failed else "No check failed.\n"]
    return "".join(parts)


def write_tables(record: dict) -> list[dict[str, str]]:
    rows = tabulate(record)
    rec.write_csv(CSV_PATH, list(COLUMNS), rows)
    rec.write_text(MD_PATH, markdown(rows, record))
    return rows


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------

def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m experiments.cycle_gaps",
                                     description=__doc__.split("\n\n")[0])
    parser.add_argument("--configs", nargs="+", metavar="NAME",
                        help="configurations to simulate (default: every manifest entry)")
    parser.add_argument("--xcheck-configs", nargs="*", metavar="NAME",
                        help="configurations rerun on the cross-check simulator (default: the "
                             "five designs among --configs; none when given empty)")
    parser.add_argument("--sim", choices=rtlsim.SIMULATORS, default=cycle.REFERENCE_SIM)
    parser.add_argument("--xcheck-sim", choices=rtlsim.SIMULATORS, default=cycle.CROSS_SIM)
    parser.add_argument("--jobs", type=int, default=cycle.JOBS,
                        help=f"concurrent simulations (default {cycle.JOBS})")
    parser.add_argument("--from-logs", action="store_true",
                        help="only rebuild gaps.csv and gaps.md from gaps_record.json and the "
                             "event logs (no simulator needed)")
    args = parser.parse_args(argv)
    if args.xcheck_sim == args.sim:
        parser.error("--xcheck-sim must differ from --sim")
    return args


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    args = parse_args(argv)
    if args.from_logs:
        record = json.loads(RECORD_PATH.read_text())
    else:
        seed = int(cycle.manifest()["seeds"][cycle.SEED_KEY])
        cmds = stream(seed)
        runs = select_runs(args.configs, args.xcheck_configs, args.sim, args.xcheck_sim)
        errors = run_all(runs, cmds, args.jobs)
        record = make_record(runs, errors, args.sim, cmds, seed, argv)
        rec.write_json(RECORD_PATH, record)
    rows = write_tables(record)
    failed = [r for r in rows if not cm.row_ok(r)]
    print(f"{len(rows)} runs tabulated in {rec.relative(CSV_PATH)}; {len(failed)} with a "
          "failed check")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
