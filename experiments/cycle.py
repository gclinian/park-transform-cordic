"""Cycle-behaviour experiment (SPEC.md section 3, "Cycle behavior").

    python -m experiments.cycle                       # simulate, then tabulate
    python -m experiments.cycle --configs lut256 fold14 --xcheck-configs fold14
    python -m experiments.cycle --from-logs           # re-tabulate the committed logs

Every configuration of ``params/manifest.json`` (or the ones named) runs the
same seeded command stream on the reference simulator (VCS): a reset, one
isolated request into the idle core, a drain, two idle edges, then a burst of
at least 1,024 requests offered on every available cycle (``T ... 0``) to a
sink that is always ready, and a final drain.  The default configurations run
a second time on the cross-check simulator (Xcelium).

From each event log (``experiments.cycle_metrics``) the script measures the
latency of every transaction, the accept intervals of the burst during
start-up and after it, the output spacing and the first-to-last burst
duration, puts the design-intent numbers of ``parkfx.Config`` next to them,
checks II = 1 where the design promises it, and compares every result with the
integer oracle (``scoreboard.check_events``).  A cross-check run passes when
its event log is byte-identical to the reference simulator's.

Writes ``results/cycle/``:

    events/<config>_<sim>.log   raw event stream of every run (testbench format)
    cycle.csv, cycle.md         measured and design-intent cycle numbers, checks
    cycle_record.json           simulators, exact commands, stimulus, seed, sources

A run with ``--configs`` replaces the tables with the runs it names, because
the record holds one stimulus and one command line; the committed results come
from a run over the whole manifest (a test checks that they cover it).  The
exit status is 1 when any check fails; failing rows stay in the tables.
"""
from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import numpy as np

import rtlsim
from experiments import cycle_metrics as cm
from experiments import cycle_record as rec
from experiments.cycle_markdown import spread, table
from parkfx import Config, load_manifest
from parkfx.config import MANIFEST_PATH
from parkfx.fixed import A, F

OUT_DIR = rec.ROOT / "results" / "cycle"
EVENTS_DIR = OUT_DIR / "events"
CSV_PATH = OUT_DIR / "cycle.csv"
MD_PATH = OUT_DIR / "cycle.md"
RECORD_PATH = OUT_DIR / "cycle_record.json"

REFERENCE_SIM = "vcs"
CROSS_SIM = "xrun"
SEED_KEY = "random_regression"     # params/manifest.json "seeds"
MIN_BURST = 1024
RESET_EDGES = 2
IDLE_BEFORE_ISOLATED = 1
IDLE_BEFORE_BURST = 2
JOBS = 8                           # concurrent simulations: the machine is shared


@dataclass(frozen=True)
class Run:
    """One simulation of the measurement stream."""
    cfg: Config
    role: str
    sim: str

    @property
    def log_name(self) -> str:
        return f"events/{self.cfg.name}_{self.sim}.log"


# --------------------------------------------------------------------------
# Stimulus
# --------------------------------------------------------------------------

def manifest() -> dict:
    return json.loads(MANIFEST_PATH.read_text())


def rotator_counterpart(cfg: Config) -> Config | None:
    """The rotator core (ARCH 3, 4) with the schedule, precision and UNROLL of a
    CORDIC configuration: rfold14 for fold14, rpipe14 for pipe14 (docs/DESIGN.md
    9.4); ``None`` for a configuration of another family."""
    if cfg.family != "cordic":
        return None
    return Config("r" + cfg.arch, n_iter=cfg.n_iter, unroll=cfg.unroll)


def designs() -> list[str]:
    """The five designs: the manifest defaults and the rotator counterparts of
    the CORDIC ones that the manifest lists, in ARCH order."""
    listed = {e.config.name for e in load_manifest()}
    defaults = [Config.from_name(n) for n in manifest()["defaults"]]
    counterparts = [c for c in map(rotator_counterpart, defaults)
                    if c is not None and c.name in listed]
    return [c.name for c in sorted(defaults + counterparts, key=lambda c: c.arch_code)]


def _request(rng: np.random.Generator) -> tuple[int, int, int, int]:
    """One request: a random mode and phase code, then a vector drawn uniformly
    from the integer codes of the unit disk (rejection sampling)."""
    one = 1 << F
    mode, theta = int(rng.integers(0, 2)), int(rng.integers(0, 1 << A))
    while True:
        x, y = (int(c) for c in rng.integers(-one, one + 1, 2))
        if x * x + y * y <= one * one:
            return mode, theta, x, y


def stimulus(n: int, seed: int) -> np.ndarray:
    """``n`` requests ``(mode, theta, x, y)``, drawn one request after another,
    so the first ``k`` requests are the same for every ``n >= k`` (the waveform
    scenario is the start of the measurement stream)."""
    rng = np.random.default_rng(seed)
    return np.array([_request(rng) for _ in range(n)], dtype=np.int64).reshape(n, 4)


def commands(requests: np.ndarray) -> list[tuple]:
    """The measurement stream: request 0 isolated, the rest as one burst."""
    isolated, burst = requests[0], requests[1:]
    return [("R", RESET_EDGES), ("I", IDLE_BEFORE_ISOLATED), ("T", *map(int, isolated), 0),
            ("D",), ("I", IDLE_BEFORE_BURST),
            *(("T", *map(int, row), 0) for row in burst), ("D",)]


def command_text(cmds: list[tuple]) -> str:
    return "".join(rtlsim.format_command(c) + "\n" for c in cmds)


# --------------------------------------------------------------------------
# Simulation
# --------------------------------------------------------------------------

def run_batch(cfg: Config, cmds: list[tuple], sim: str, **kwargs) -> list[rtlsim.Event]:
    """``rtlsim.run_batch``.  A compile or run whose license checkout the server
    refuses is retried there (``rtlsim.LICENSE_RETRIES`` times after growing
    pauses), so this experiment adds no retry of its own."""
    return rtlsim.run_batch(cfg, cmds, sim=sim, **kwargs)


def simulate(run: Run, cmds: list[tuple]) -> str:
    """Run the stream, write the event log; return an error message or ``""``."""
    try:
        events = run_batch(run.cfg, cmds, run.sim, allow_errors=True)
    except (rtlsim.RtlSimError, OSError) as exc:
        return rec.scrub(f"{type(exc).__name__}: {exc}").splitlines()[0]
    rec.write_text(OUT_DIR / run.log_name, "".join(f"{e}\n" for e in events))
    return ""


def select_runs(configs: list[str] | None, xcheck: list[str] | None, sim: str,
                xcheck_sim: str) -> list[Run]:
    """Reference runs of ``configs`` (default: the manifest) and cross-check runs
    of ``xcheck`` (default: the manifest defaults among them)."""
    roles = {e.config.name: e.role for e in load_manifest()}
    names = configs if configs is not None else list(roles)
    if xcheck is None:
        xcheck = [n for n in manifest()["defaults"] if n in names]

    def run(name: str, on: str) -> Run:
        return Run(Config.from_name(name), roles.get(name, "not in manifest"), on)

    return [run(n, sim) for n in names] + [run(n, xcheck_sim) for n in xcheck]


def remove_stale_logs(runs: list[Run]) -> None:
    keep = {OUT_DIR / r.log_name for r in runs}
    for path in sorted(EVENTS_DIR.glob("*.log")):
        if path not in keep:
            path.unlink()


def run_all(runs: list[Run], cmds: list[tuple], jobs: int) -> dict[str, str]:
    """Simulate every run concurrently; errors by log name."""
    for run in runs:
        (OUT_DIR / run.log_name).unlink(missing_ok=True)
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        errors = list(pool.map(lambda r: simulate(r, cmds), runs))
    remove_stale_logs(runs)
    return {run.log_name: err for run, err in zip(runs, errors)}


def make_record(runs: list[Run], errors: dict[str, str], reference: str, cmds: list[tuple],
                seed: int, burst: int, argv: list[str]) -> dict:
    sims = sorted({r.sim for r in runs})
    text = command_text(cmds)
    return {
        "experiment": "cycle behaviour, SPEC.md section 3",
        "command": rec.portable(" ".join(["python -m experiments.cycle", *argv])).strip(),
        "reference_simulator": reference,
        "simulators": {sim: rtlsim.simulator_version(sim) for sim in sims},
        "stimulus": {
            "seed_key": SEED_KEY, "seed": seed,
            "generator": "numpy.random.default_rng(seed), one request after another: mode "
                         f"uniform in {{0, 1}}, theta uniform in 0..{(1 << A) - 1}, then (x, y) "
                         "uniform over the integer codes of the unit disk x^2 + y^2 <= "
                         f"{1 << F}^2 (rejection sampling); the first k requests do not depend "
                         "on the burst length",
            "isolated_requests": 1, "burst_requests": burst,
            "commands": f"R {RESET_EDGES} | I {IDLE_BEFORE_ISOLATED} | T <request 0> 0 | D | "
                        f"I {IDLE_BEFORE_BURST} | T <request k> 0 for k = 1..{burst} | D",
            "command_stream_sha256": rec.sha256_text(text),
            "edge_convention": "docs/DESIGN.md 4.1: values sampled at rising edges; edges "
                               "counted from 0 at the first reset edge; latency = output "
                               "transfer edge - input transfer edge",
        },
        "run_commands": {sim: rec.run_command_template(sim) for sim in sims},
        "runs": [{"config": r.cfg.name, "role": r.role, "sim": r.sim,
                  "parameter_set": r.cfg.defines,
                  "compile_command": rec.compile_command(r.cfg, r.sim),
                  "event_log": r.log_name, "error": errors[r.log_name]} for r in runs],
        **rec.python_record(),
        "sources_sha256": rec.sources_sha256(),
    }


# --------------------------------------------------------------------------
# Tables
# --------------------------------------------------------------------------

def tabulate(record: dict) -> list[dict[str, str]]:
    """One row per run of the record, from the event logs on disk."""
    burst = int(record["stimulus"]["burst_requests"])
    rows, digests = [], {}
    for entry in record["runs"]:
        cfg, sim = Config.from_name(entry["config"]), entry["sim"]
        simulator = record["simulators"][sim]
        log = OUT_DIR / entry["event_log"]
        if entry["error"] or not log.is_file():
            row = cm.failed_row(cfg, entry["role"], sim, simulator, burst,
                                entry["error"] or "event log missing")
        else:
            text = log.read_text()
            events = rtlsim.parse_events(text.splitlines())
            row = cm.result_row(cfg, entry["role"], sim, simulator, events, burst)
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


def _oracle_cell(row: dict[str, str]) -> str:
    if row["oracle_mismatches"] == "":
        return "–"
    return f"{row['oracle_mismatches']} / {row['oracle_transactions']}"


def _verdict_cell(row: dict[str, str]) -> str:
    return cm.PASS if cm.row_ok(row) else f"**{cm.FAIL}**"


def cycle_table(rows: list[dict[str, str]]) -> str:
    """Measured against design intent, one line per reference-simulator run."""
    headers = ["Config", "Role", "Latency, measured", "Latency, design",
               "II after start-up, measured", "II during start-up, measured", "II, design",
               "Burst duration, measured", "Burst duration, design", "II = 1 check",
               "Oracle mismatches / transactions", "All checks"]
    body = [[r["config"], r["role"],
             spread(r["measured_latency_min"], r["measured_latency_max"]), r["design_latency"],
             spread(r["measured_ii_steady_min"], r["measured_ii_steady_max"]),
             spread(r["measured_ii_fill_min"], r["measured_ii_fill_max"]), r["design_ii"],
             r["measured_burst_duration"] or "–", r["design_burst_duration"], r["check_ii_1"],
             _oracle_cell(r), _verdict_cell(r)] for r in rows]
    right = [False, False, *[True] * 7, False, True, False]
    return table(headers, body, right)


def cross_sim_table(rows: list[dict[str, str]], reference: str) -> str:
    headers = ["Config", "Simulator", "Latency, measured", "II after start-up, measured",
               "Burst duration, measured", "Oracle mismatches / transactions",
               f"Event log identical to {reference}", "All checks"]
    body = [[r["config"], r["simulator"],
             spread(r["measured_latency_min"], r["measured_latency_max"]),
             spread(r["measured_ii_steady_min"], r["measured_ii_steady_max"]),
             r["measured_burst_duration"] or "–", _oracle_cell(r), r["check_cross_sim"],
             _verdict_cell(r)] for r in rows]
    return table(headers, body, [False, False, True, True, True, True, False, False])


def failure_lines(rows: list[dict[str, str]]) -> str:
    failed = [r for r in rows if not cm.row_ok(r)]
    if not failed:
        return "No check failed.\n"
    return "".join(f"- **{r['config']} on {r['sim']}**: "
                   + (r["error"] or ", ".join(k for k in r if k.startswith("check_")
                                              and r[k] == cm.FAIL)) + "\n" for r in failed)


def markdown(rows: list[dict[str, str]], record: dict) -> str:
    reference = record["reference_simulator"]
    stim = record["stimulus"]
    main = [r for r in rows if r["sim"] == reference]
    other = [r for r in rows if r["sim"] != reference]
    parts = [
        "# Cycle behaviour: measured against design intent\n\n",
        f"Generated by `{record['command']}` from `cycle.csv`. Every configuration ran one "
        f"isolated request and then a burst of {stim['burst_requests']:,} requests offered on "
        f"every cycle (seed `{stim['seed_key']}` = {stim['seed']}). All numbers are clock "
        "edges. *Measured* columns come from the RTL event logs in `events/`; *design* "
        "columns from `parkfx.Config` (docs/DESIGN.md 3.6). Burst duration = last output "
        "transfer edge - first input transfer edge of the burst; start-up = the accept "
        "intervals that begin before the first burst output.\n\n",
        f"## Reference simulator: {main[0]['simulator'] if main else reference}\n\n",
        cycle_table(main),
    ]
    if other:
        parts += ["\n## Cross-check simulator\n\n", cross_sim_table(other, reference)]
    parts += ["\n## Failures\n\n", failure_lines(rows)]
    return "".join(parts)


def write_tables(record: dict) -> list[dict[str, str]]:
    rows = tabulate(record)
    rec.write_csv(CSV_PATH, list(cm.COLUMNS), rows)
    rec.write_text(MD_PATH, markdown(rows, record))
    return rows


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------

def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m experiments.cycle",
                                     description=__doc__.split("\n\n")[0])
    parser.add_argument("--configs", nargs="+", metavar="NAME",
                        help="configurations to simulate (default: every manifest entry)")
    parser.add_argument("--xcheck-configs", nargs="*", metavar="NAME",
                        help="configurations rerun on the cross-check simulator (default: the "
                             "manifest defaults among --configs; none when given empty)")
    parser.add_argument("--sim", choices=rtlsim.SIMULATORS, default=REFERENCE_SIM,
                        help=f"reference simulator (default {REFERENCE_SIM})")
    parser.add_argument("--xcheck-sim", choices=rtlsim.SIMULATORS, default=CROSS_SIM,
                        help=f"cross-check simulator (default {CROSS_SIM})")
    parser.add_argument("--burst", type=int, default=MIN_BURST,
                        help=f"requests in the burst (at least {MIN_BURST})")
    parser.add_argument("--jobs", type=int, default=JOBS,
                        help=f"concurrent simulations (default {JOBS})")
    parser.add_argument("--from-logs", action="store_true",
                        help="only rebuild cycle.csv and cycle.md from cycle_record.json "
                             "and the event logs (no simulator needed)")
    args = parser.parse_args(argv)
    if args.burst < MIN_BURST:
        parser.error(f"--burst must be at least {MIN_BURST}")
    if args.xcheck_sim == args.sim:
        parser.error("--xcheck-sim must differ from --sim")
    return args


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    args = parse_args(argv)
    if args.from_logs:
        record = json.loads(RECORD_PATH.read_text())
    else:
        seed = int(manifest()["seeds"][SEED_KEY])
        cmds = commands(stimulus(args.burst + 1, seed))
        runs = select_runs(args.configs, args.xcheck_configs, args.sim, args.xcheck_sim)
        errors = run_all(runs, cmds, args.jobs)
        record = make_record(runs, errors, args.sim, cmds, seed, args.burst, argv)
        rec.write_json(RECORD_PATH, record)
    rows = write_tables(record)
    failed = [r for r in rows if not cm.row_ok(r)]
    print(f"{len(rows)} runs tabulated in {rec.relative(CSV_PATH)}; {len(failed)} with a "
          f"failed check")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
