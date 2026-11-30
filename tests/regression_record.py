"""Regression evidence written by ``pytest --record DIR`` (docs/DESIGN.md section 8).

Tests hand their scoreboard reports to :meth:`Evidence.add` and the measured
values of the SPEC.md section 3 checks to :meth:`Evidence.measure`; conftest
notes the outcome of every test.  :func:`write` then produces, for one
simulator ``<sim>``:

    summary_<sim>.json/.csv  one row per configuration: scoreboard totals,
                             latency and II observed against the contract,
                             test outcomes, and ok (all of them clean)
    runs_<sim>.csv           one row per simulator run of a configuration:
                             what its accepted requests exercised (modes,
                             clipped results, rounding ties) and its failures
    checks_<sim>.csv         one row per SPEC section 3 check and configuration:
                             the measured values, the test and its outcome
    versions_<sim>.json      tools, exact commands, parameter sets, seeds and
                             source hashes (see conftest)

Everything is computed from the simulator runs of the session.  Rows keep
failures visible: a configuration whose test failed, or whose run crashed
before reaching the scoreboard, has ``ok`` false and its failing tests listed.
"""
from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from parkfx import Config, load_manifest
from scoreboard import Report, coverage

SUMMARY_FIELDS = {
    "transactions": "input transfers (accepted requests)",
    "delivered": "outputs matched to an accepted request",
    "flushed_by_reset": "accepted requests still in flight at a reset edge (due at it or later)",
    "mismatches": "delivered (u, v) different from the integer oracle",
    "losses": "accepted requests neither delivered nor flushed",
    "duplicates": "outputs with no outstanding request (duplicate or spurious out_valid)",
    "stale": "outputs within the core latency after a reset edge (pre-reset work)",
    "latency_errors": "delivered transactions whose latency differs from the contract",
    "testbench_errors": "E events: timeouts, unknown values, in_ready following in_valid, "
                        "malformed commands",
    "protocol_errors": "event-order errors (sequence numbers, edge order)",
    "latency_expected": "contract latency (Config.latency, docs/DESIGN.md 3.6)",
    "latency_observed": "distinct output edge - input edge values",
    "ii_expected": "contract initiation interval (Config.ii)",
    "ii_observed": "distinct accept intervals while a request was offered on every cycle",
    "tests_passed": "tests of this configuration on this simulator that passed",
    "tests_failed": "tests of this configuration that failed or errored (see failed_tests)",
    "tests_skipped": "tests of this configuration that were skipped",
    "ok": "no scoreboard failure, no failed test, observed latency and II equal the contract",
    "mode0": "accepted forward-mode requests",
    "mode1": "accepted inverse-mode requests",
    "clipped": "accepted requests with a component the integer oracle saturates",
    "ties_u_pos": "requests whose u before the output rounding (the datapath sum, a rotator's "
                  "x_N) lies exactly half an output LSB between codes, and is > 0",
    "ties_u_neg": "as ties_u_pos, sum < 0",
    "ties_v_pos": "as ties_u_pos for v",
    "ties_v_neg": "as ties_u_pos for v, sum < 0",
}
# Failure counts -> the scoreboard Report list they count.
FAILURE_COUNTS = {"mismatches": "mismatches", "losses": "lost", "duplicates": "unexpected",
                  "stale": "stale", "latency_errors": "latency_errors",
                  "testbench_errors": "tb_errors", "protocol_errors": "protocol_errors"}
COVERAGE = ("mode0", "mode1", "clipped", "ties_u_pos", "ties_u_neg", "ties_v_pos", "ties_v_neg")

# SPEC.md section 3 checks that tests report measured values for.
CHECKS = {
    "directed_angles": "both modes at 0/90/180/270 deg and +-1 code (with the 65535 -> 0 wrap) "
                       "for zero, signed axes, extrema and mixed signs: zero oracle mismatches",
    "signs_at_plus_90": "at +90 deg forward maps (1, 0) to (0, -1) and inverse to (0, +1), "
                        "within the axis tolerance in output codes",
    "saturation": "directed saturation cases equal the integer oracle, each clipped "
                  "component on its rail",
    "rounding_ties": "exact output rounding ties of both signs on u and v equal the oracle",
    "protocol": "alternating modes, bubbles, bursts, mid-flight and multi-edge resets, "
                "requests during reset: no mismatch, loss, duplicate or stale result",
    "random_per_mode": "seeded random vectors per mode (at least 10,000 on each default "
                       "architecture) equal the oracle",
    "every_phase": "all 65,536 phase codes plus a random tail equal the oracle",
    "schedules_agree": "folded and pipelined CORDIC at equal N give identical (u, v)",
    "cycle_contract": "latency and II measured from the event logs equal the contract",
    "gate_level": "the synthesized netlist matches the integer oracle",
    "hold_register": "with HOLD_COEF = 1 the register after a folded core's rotation changes only "
                     "on the edges at which out_valid rises; with HOLD_COEF = 0 its coefficient "
                     "also changes in between (VCD of a six-request batch)",
    "coefficient_hold": "a folded core built with HOLD_COEF = 0 gives the event log of its "
                        "HOLD_COEF = 1 build for every batch and stream stimulus that checks values",
}


@dataclass(frozen=True)
class RunRecord:
    """The scoreboard result of one simulator run of the regression."""
    run: str
    cfg: Config
    sim: str
    report: Report
    seeds: dict[str, int]
    full_rate_intervals: np.ndarray    # accept intervals with a request on every cycle


@dataclass(frozen=True)
class Measurement:
    """Values a test measured for one SPEC check of one configuration."""
    check: str
    cfg: Config
    sim: str
    test: str
    values: dict


def _distinct(arrays) -> list[int]:
    """Sorted distinct values of several integer arrays."""
    values = [np.asarray(a, dtype=np.int64).ravel() for a in arrays]
    return np.unique(np.concatenate(values)).tolist() if values else []


def _totals(records: list[RunRecord]) -> dict:
    """Transaction counts, failure counts and observed cycle numbers."""
    reports = [r.report for r in records]
    totals = {"transactions": sum(r.accepted for r in reports),
              "delivered": sum(r.delivered for r in reports),
              "flushed_by_reset": sum(r.flushed for r in reports)}
    totals.update({name: sum(len(getattr(r, attr)) for r in reports)
                   for name, attr in FAILURE_COUNTS.items()})
    totals["latency_observed"] = _distinct(r.latencies for r in reports)
    totals["ii_observed"] = _distinct(r.full_rate_intervals for r in records)
    totals["scoreboard_ok"] = all(r.ok for r in reports)
    return totals


class Evidence:
    """Scoreboard reports, measurements and test outcomes of one session.

    Several tests check the same simulator run; the first report handed in
    for a run is kept, so no transaction is counted twice.
    """

    def __init__(self):
        self._runs: dict[tuple[str, str, str], RunRecord] = {}
        self._measurements: list[Measurement] = []
        self._outcomes: dict[str, str] = {}                  # node id -> outcome
        self._subjects: dict[str, tuple[str, set[str]]] = {}  # node id -> (sim, config names)

    # ---- collection ------------------------------------------------------
    def add(self, run: str, cfg: Config, sim: str, report: Report, *,
            seeds: dict[str, int], full_rate_intervals=()) -> None:
        key = (run, cfg.name, sim)
        if key not in self._runs:
            self._runs[key] = RunRecord(run, cfg, sim, report, dict(seeds),
                                        np.asarray(full_rate_intervals, dtype=np.int64))

    def measure(self, test: str, check: str, cfg: Config, sim: str, **values) -> None:
        if check not in CHECKS:
            raise KeyError(f"unknown check {check!r}; add it to CHECKS")
        self._measurements.append(Measurement(check, cfg, sim, test, values))

    def note(self, test: str, sim: str, configs: set[str], outcome: str) -> None:
        """Outcome of one test phase: "passed", "skipped", "failed" or "error".
        The worst phase decides (an error in teardown fails a passed test)."""
        rank = ("passed", "skipped", "failed", "error")
        self._subjects[test] = (sim, configs)
        if rank.index(outcome) >= rank.index(self._outcomes.get(test, "passed")):
            self._outcomes[test] = outcome

    # ---- tables ----------------------------------------------------------
    def _records(self, sim: str, cfg: Config) -> list[RunRecord]:
        return [r for r in self._runs.values() if r.sim == sim and r.cfg == cfg]

    def _tests(self, sim: str, cfg: Config) -> dict[str, str]:
        return {test: self._outcomes[test] for test, (test_sim, names) in self._subjects.items()
                if test_sim == sim and cfg.name in names}

    def _roles(self, sim: str) -> dict[Config, str]:
        """Manifest configurations with their roles, in manifest order, then
        configurations outside the manifest that this session ran (the
        parameter corners of tests/test_equivalence.py), in the order they were
        first recorded, with the role ``corner``."""
        roles = {entry.config: entry.role for entry in load_manifest()}
        for record in self._runs.values():
            if record.sim == sim:
                roles.setdefault(record.cfg, "corner")
        return roles

    def summary(self, sim: str) -> list[dict]:
        """One row per configuration that this session ran or tested: the
        manifest rows, then the corners (see :meth:`_roles`)."""
        rows = []
        for cfg, role in self._roles(sim).items():
            records, tests = self._records(sim, cfg), self._tests(sim, cfg)
            if not (records or tests):
                continue
            totals = _totals(records)
            failed = sorted(t for t, outcome in tests.items() if outcome in ("failed", "error"))
            row = {"config": cfg.name, "role": role, **cfg.parameters,
                   **{k: totals[k] for k in ("transactions", "delivered", "flushed_by_reset",
                                             *FAILURE_COUNTS)},
                   "latency_expected": cfg.latency, "latency_observed": totals["latency_observed"],
                   "ii_expected": cfg.ii, "ii_observed": totals["ii_observed"],
                   "tests_passed": sum(o == "passed" for o in tests.values()),
                   "tests_failed": len(failed),
                   "tests_skipped": sum(o == "skipped" for o in tests.values())}
            row["ok"] = (totals["scoreboard_ok"] and not failed and row["tests_passed"] > 0
                         and totals["latency_observed"] in ([], [cfg.latency])
                         and totals["ii_observed"] in ([], [cfg.ii]))
            row["seeds"] = dict(sorted({k: v for r in records for k, v in r.seeds.items()}.items()))
            row["runs"] = sorted(r.run for r in records)
            row["failed_tests"] = failed
            rows.append(row)
        return rows

    def runs(self, sim: str) -> list[dict]:
        """One row per simulator run, in summary order, then run name."""
        order = {cfg.name: i for i, cfg in enumerate(self._roles(sim))}
        records = sorted((r for r in self._runs.values() if r.sim == sim),
                         key=lambda r: (order.get(r.cfg.name, len(order)), r.run))
        rows = []
        for r in records:
            totals = _totals([r])
            rows.append({"config": r.cfg.name, "run": r.run,
                         **{k: totals[k] for k in ("transactions", "delivered",
                                                   "flushed_by_reset")},
                         **coverage(r.cfg, r.report.requests),
                         **{k: totals[k] for k in FAILURE_COUNTS},
                         "latency_observed": totals["latency_observed"],
                         "ii_observed": totals["ii_observed"],
                         "seeds": r.seeds, "ok": totals["scoreboard_ok"]})
        return rows

    def checks(self, sim: str) -> list[dict]:
        """One row per measurement, in CHECKS order, then summary order."""
        order = {cfg.name: i for i, cfg in enumerate(self._roles(sim))}
        found = sorted((m for m in self._measurements if m.sim == sim),
                       key=lambda m: (list(CHECKS).index(m.check),
                                      order.get(m.cfg.name, len(order)), m.test))
        return [{"check": m.check, "config": m.cfg.name, "measured": m.values,
                 "test": m.test, "outcome": self._outcomes.get(m.test, "not run"),
                 "spec": CHECKS[m.check]} for m in found]


# --------------------------------------------------------------------------
# Files
# --------------------------------------------------------------------------

def _cell(value) -> str:
    """One CSV cell: dicts as key=value pairs, lists space-separated, tuples
    (pairs such as (u, v)) in parentheses."""
    if isinstance(value, dict):
        return " ".join(f"{k}={_cell(v)}" for k, v in value.items())
    if isinstance(value, tuple):
        return "(" + ", ".join(map(str, value)) + ")"
    if isinstance(value, list):
        return " ".join(map(str, value))
    return str(value)


def _write_csv(path: Path, columns: list[str], rows: list[dict]) -> None:
    with open(path, "w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, restval="", extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: _cell(v) for k, v in row.items() if k in columns})


SUMMARY_COLUMNS = ["config", "role", "ARCH", "LUT_BITS", "N_ITER", "UNROLL", "transactions",
                   "delivered", "flushed_by_reset", *FAILURE_COUNTS, "latency_expected", "latency_observed",
                   "ii_expected", "ii_observed", "tests_passed", "tests_failed", "tests_skipped",
                   "runs", "seeds", "ok"]
RUN_COLUMNS = ["config", "run", "transactions", "delivered", "flushed_by_reset", *COVERAGE,
               *FAILURE_COUNTS, "latency_observed", "ii_observed", "seeds", "ok"]
CHECK_COLUMNS = ["check", "config", "measured", "outcome", "test", "spec"]


def write(directory: Path, sim: str, evidence: Evidence, *, simulator: str, exit_status: int,
          outcomes: dict[str, int]) -> None:
    """summary_<sim>.json/.csv, runs_<sim>.csv and checks_<sim>.csv in ``directory``."""
    rows, runs, checks = evidence.summary(sim), evidence.runs(sim), evidence.checks(sim)
    totals = {key: sum(row[key] for row in rows)
              for key in ("transactions", "delivered", "flushed_by_reset", *FAILURE_COUNTS)}
    summary = {
        "simulator": simulator,
        "pytest_exit_status": exit_status,
        "pytest_outcomes": outcomes,
        "regression_ok": bool(rows) and all(row["ok"] for row in rows) and exit_status == 0,
        "totals": totals,
        "fields": SUMMARY_FIELDS,
        "configs": rows,
        "runs": runs,
        "checks": checks,
    }
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"summary_{sim}.json").write_text(json.dumps(summary, indent=1) + "\n")
    _write_csv(directory / f"summary_{sim}.csv", SUMMARY_COLUMNS, rows)
    _write_csv(directory / f"runs_{sim}.csv", RUN_COLUMNS, runs)
    _write_csv(directory / f"checks_{sim}.csv", CHECK_COLUMNS, checks)
