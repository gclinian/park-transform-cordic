"""Gate-level simulation runs of the gate-level track (syn/gls/).

Stimulus.  The directed protocol scenario of tests/test_harness.py and the
seeded random streams of tests/test_random.py (both parts, full code range and
unit disk, seeds from params/manifest.json), imported from those modules so
the gate-level runs use exactly the regression's stimulus.

Functional runs use the harness's gate-level build: ``rtlsim.build(cfg,
gls_netlist=...)`` compiles the netlist with the SAED32 cell models, and
:func:`run_harness_gls` runs that simulator with the testbench's own clock and
the harness's plusargs.  Unlike ``rtlsim.run_batch``, which deletes the log of
a clean run, it keeps the simulator log, so the timing-check violations of the
cell models can be counted.  RTL reference runs use ``rtlsim.run_batch``.

Timing runs need two things the harness does not offer: SDF annotation and a
testbench clock other than 10 ns.  :func:`timing_build` therefore compiles the
same testbench, netlist and cell models plus ``gls_clock.sv`` (a second
top-level module that forces the testbench clock to ``+period_ps``) with
``vcs -sdf``; :func:`run_timing` runs it.  Events are parsed with the
harness's parser, except that an output line with unknown (X) values becomes
an :class:`rtlsim.Output` whose ``u`` and ``v`` are ``None``, which the
scoreboard counts as a mismatch.
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, TypeVar

import numpy as np

import glslib
import rtlsim
import scoreboard
from parkfx import Config
from rtlsim import Accept, Event, Output, Reset

GLS_PER_MODE = 10_000          # random requests per mode in each random part
GLS_CLOCK = Path(__file__).with_name("gls_clock.sv")
TB_TOP = rtlsim.TB_TOP
DUT_SCOPE = f"{TB_TOP}.dut"
LICENSE_RETRIES = 20
LICENSE_PAUSE_S = 30.0
# The SDF triples all belong to the one ss0p95v125c corner; the max field holds
# the delays of DC's max (setup) analysis, the one the static timing reports.
SDF_CORNER = "max"
T = TypeVar("T")


# --------------------------------------------------------------------------
# Stimulus
# --------------------------------------------------------------------------

def protocol_commands() -> list[tuple]:
    """tests/test_harness.py's directed protocol run, segments joined by drains."""
    import test_harness
    return [cmd for segment in test_harness.PROTOCOL.values() for cmd in [*segment, ("D",)]]


def random_seeds() -> dict[str, int]:
    """Seed name -> value of the random parts (tests/test_random.py)."""
    import test_random
    return {name: test_random.SEEDS[name] for name in test_random.PARTS.values()}


def random_commands(cfg: Config, per_mode: int = GLS_PER_MODE) -> list[tuple]:
    """Both random parts of tests/test_random.py, ``per_mode`` requests per
    mode each, after a reset and followed by a drain."""
    import test_random
    commands: list[tuple] = [("R", rtlsim.STREAM_RESET_EDGES)]
    for part in test_random.PARTS:
        req = test_random.stream_part(part, per_mode, cfg.ii + test_random.EXTRA_GAP)
        rows = zip(req["mode"], req["theta"], req["x"], req["y"], req["gap"])
        commands += [("T", *map(int, row)) for row in rows]
    commands.append(("D",))
    return commands


def command_text(commands: Iterable) -> str:
    return "".join(rtlsim.format_command(c) + "\n" for c in commands)


def full_rate_mask(commands: Iterable[tuple]) -> np.ndarray:
    """For every request after the first: True when it was offered with no
    gap right after the previous request (no other command in between).
    Aligned with ``np.diff`` of the accept edges."""
    mask, previous_was_request = [], False
    for command in commands:
        if command[0] == "T":
            mask.append(previous_was_request and command[5] == 0)
        previous_was_request = command[0] == "T"
    return np.array(mask[1:], dtype=bool)


# --------------------------------------------------------------------------
# Events and checks
# --------------------------------------------------------------------------

def parse_events(text: str) -> list[Event]:
    """Event lines -> events; an ``O`` line with unknown values gets u = v = None."""
    events: list[Event] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            events.append(rtlsim.parse_event(line))
        except rtlsim.RtlSimError:
            kind, *fields = line.split()
            if kind != "O" or len(fields) != 3:
                raise
            events.append(Output(int(fields[0]), None, None))
    return events


def first_difference(got: list[Event], want: list[Event]) -> str:
    """Where two event lists first differ, or "" when they are equal."""
    for index, (a, b) in enumerate(zip(got, want)):
        if a != b:
            return f"event {index}: gate level '{a}', RTL '{b}'"
    if len(got) != len(want):
        return f"gate level has {len(got)} events, RTL {len(want)}"
    return ""


@dataclass
class RunCheck:
    """A gate-level run checked against the integer oracle and the RTL run."""
    report: scoreboard.Report
    difference: str                         # "" when the events equal the RTL events
    x_outputs: int                          # output transfers with unknown u or v
    latency_observed: list[int]
    ii_observed: list[int]                  # accept intervals at full request rate
    rtl_latency: list[int]
    rtl_ii: list[int]

    @property
    def equal_to_rtl(self) -> bool:
        return not self.difference

    @property
    def ok(self) -> bool:
        return self.report.ok and self.equal_to_rtl


def _distinct(values: np.ndarray) -> list[int]:
    return sorted(set(np.asarray(values, dtype=np.int64).tolist()))


def full_rate_intervals(commands: list[tuple], events: list[Event]) -> np.ndarray:
    """Accept intervals of requests offered at full rate; empty when some
    request was never accepted (the pairing with commands is then lost)."""
    accepts = np.array([e.cycle for e in events if isinstance(e, Accept)], dtype=np.int64)
    mask = full_rate_mask(commands)
    if len(accepts) != len(mask) + 1:
        return np.empty(0, dtype=np.int64)
    return np.diff(accepts)[mask]


def check_run(cfg: Config, commands: list[tuple], events: list[Event],
              rtl_events: list[Event]) -> RunCheck:
    report = scoreboard.check_events(cfg, events)
    rtl_report = scoreboard.check_events(cfg, rtl_events)
    return RunCheck(
        report=report,
        difference=first_difference(events, rtl_events),
        x_outputs=sum(isinstance(e, Output) and e.u is None for e in events),
        latency_observed=_distinct(report.latencies),
        ii_observed=_distinct(full_rate_intervals(commands, events)),
        rtl_latency=_distinct(rtl_report.latencies),
        rtl_ii=_distinct(full_rate_intervals(commands, rtl_events)),
    )


def check_columns(cfg: Config, check: RunCheck) -> dict:
    """Scoreboard counts and cycle numbers of a checked run, as CSV columns."""
    r = check.report
    return {
        "transactions": r.accepted, "delivered": r.delivered, "flushed_by_reset": r.flushed,
        "mismatches": len(r.mismatches), "x_outputs": check.x_outputs, "losses": len(r.lost),
        "duplicates": len(r.unexpected), "stale": len(r.stale),
        "latency_errors": len(r.latency_errors), "testbench_errors": len(r.tb_errors),
        "protocol_errors": len(r.protocol_errors),
        "latency_contract": cfg.latency,
        "latency_rtl": " ".join(map(str, check.rtl_latency)),
        "latency_gls": " ".join(map(str, check.latency_observed)),
        "ii_contract": cfg.ii,
        "ii_rtl": " ".join(map(str, check.rtl_ii)),
        "ii_gls": " ".join(map(str, check.ii_observed)),
        "events_equal_rtl": "yes" if check.equal_to_rtl else "no",
        "first_difference": check.difference,
    }


# --------------------------------------------------------------------------
# Harness runs (functional gate level and RTL reference)
# --------------------------------------------------------------------------

def is_license_failure(err: rtlsim.RtlSimError) -> bool:
    """A compile that reports a failed checkout, or a run that never wrote its
    log: a simv that gets no license exits before opening it."""
    text = str(err)
    return "license" in text.lower() or "sim.log is missing" in text


def with_license_retry(fn: Callable[..., T], *args, **kwargs) -> T:
    """Call ``fn``; on a failed license checkout wait and try again."""
    for attempt in range(LICENSE_RETRIES):
        try:
            return fn(*args, **kwargs)
        except rtlsim.RtlSimError as err:
            if not is_license_failure(err) or attempt == LICENSE_RETRIES - 1:
                raise
            time.sleep(LICENSE_PAUSE_S)
    raise AssertionError("unreachable")


def rtl_extra_defines(cfg: Config) -> dict[str, int] | None:
    """Testbench macros of the RTL build that matches ``cfg``'s netlist:
    HOLD_COEF = 0 for a glslib.Design variant, none otherwise."""
    return getattr(cfg, "extra_defines", None)


def harness_events(cfg: Config, commands: list[tuple], netlist: Path | None = None) -> list[Event]:
    """One harness batch run (RTL, or the netlist with ``netlist``); testbench
    error events are returned, not raised.  The RTL run is built with the
    design's HOLD_COEF (:func:`rtl_extra_defines`), so a netlist without the
    hold is compared with the RTL without it."""
    extra = None if netlist is not None else rtl_extra_defines(cfg)
    return with_license_retry(rtlsim.run_batch, cfg, commands, gls_netlist=netlist,
                              allow_errors=True, extra_defines=extra)


# --------------------------------------------------------------------------
# Timing-annotated build and runs
# --------------------------------------------------------------------------

def cell_models() -> Path:
    return Path(os.environ["SAED32_ROOT"]) / "lib" / "stdcell_rvt" / "verilog" / "saed32nm.v"


def timing_build_dir(cfg: Config) -> Path:
    return glslib.BUILD / "vcs" / f"{cfg.name}-sdf"


def timing_compile_argv(cfg: Config, netlist: Path, sdf: Path) -> list[str]:
    out = timing_build_dir(cfg)
    return ["vcs", "-full64", "-sverilog", "-timescale=1ns/1ps", "-licwait", "30",
            f"-Mdir={out / 'csrc'}", "-o", str(out / "simv"), "-top", TB_TOP, "-top", "gls_clock",
            "+define+GLS", "+neg_tchk", "-negdelay", "+sdfverbose", "-sdf", f"{SDF_CORNER}:{DUT_SCOPE}:{sdf}",
            str(cell_models()), str(netlist), str(rtlsim.TESTBENCH), str(GLS_CLOCK)]


def timing_build(cfg: Config, files: dict[str, Path]) -> Path:
    """Compile the SDF-annotated testbench of ``cfg``'s netlist; reused while
    the command and its source files are unchanged.  Returns the simv path."""
    out = timing_build_dir(cfg)
    argv = timing_compile_argv(cfg, files["v"], files["sdf"])
    watched = [cell_models(), files["v"], files["sdf"], rtlsim.TESTBENCH, GLS_CLOCK]
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out.with_name(out.name + ".lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)      # concurrent scripts wait for one compile
        record = {"argv": argv, "mtime_ns": {str(p): p.stat().st_mtime_ns for p in watched}}
        stamp = out / "build.json"
        if stamp.is_file() and json.loads(stamp.read_text()) == record:
            return out / "simv"
        shutil.rmtree(out, ignore_errors=True)
        out.mkdir(parents=True)
        log = out / "compile.log"
        with open(log, "wb") as handle:
            result = subprocess.run(argv, cwd=out, stdout=handle, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, timeout=rtlsim.BUILD_TIMEOUT)
        text = log.read_text(errors="replace")
        if result.returncode != 0 or re.search(r"^Error-", text, re.MULTILINE):
            raise rtlsim.RtlSimError(f"timing compile of {cfg.name} failed; see {log}")
        stamp.write_text(json.dumps(record, indent=1) + "\n")
    return out / "simv"


def sdf_annotation(cfg: Config) -> dict[str, int]:
    """VCS's SDF annotation summary of the timing build (sdfAnnotateInfo,
    which +sdfverbose makes VCS write into the compile directory)."""
    text = (timing_build_dir(cfg) / "sdfAnnotateInfo").read_text()
    def count(section: str, label: str) -> int:
        body = text.split(section, 1)[1]
        return int(re.search(rf"#\s+{re.escape(label)}\s*=\s*(\d+)", body).group(1))
    return {
        "sdf_iopath_entries": count("Static entries from SDF files", "IOPATH"),
        "sdf_interconnect_entries": count("Static entries from SDF files", "INTERCONNECT"),
        "sdf_timingcheck_entries": count("Static entries from SDF files", "TIMINGCHECK(ALL)"),
        "annotated_iopath": count("Annotated entries", "IOPATH Delays"),
        "annotated_timing_checks": count("Annotated entries", "Timing Checks"),
        "annotated_negative_checks": count("Annotated entries", "Negative Tchecks"),
        "annotated_instances": count("Annotated entries", "Annotated instances"),
        "total_instances": count("Annotated entries", "Total instances"),
        "model_iopaths": count("Static entries in elaborated design", "IOPATH Delays"),
        "model_timing_checks": count("Static entries in elaborated design", "Timing Checks"),
    }


@dataclass(frozen=True)
class SaifWindow:
    """Record switching activity of clock cycles ``first_edge .. stop_edge - 1``;
    with ``lib_saif`` (a library forward SAIF of lib2saif) state- and
    path-dependent activity as well (gls_clock.sv)."""
    path: Path
    first_edge: int
    stop_edge: int
    lib_saif: Path | None = None


@dataclass
class SimResult:
    events: list[Event]
    log: str                         # simulator log, unscrubbed
    aborted: bool                    # gls_clock stopped the run on unknown control signals
    violations: list["Violation"] = field(default_factory=list)


# The testbench plusarg that switches its in_ready probe off (docs/DESIGN.md 5).
PROBE_OFF = "+probe=0"


def simulated_sources_sha256(with_clock: bool) -> dict[str, str]:
    """SHA-256 of the testbench files a step simulates, by repository path: the
    harness's testbench, and gls_clock.sv for the SDF-annotated build.  The
    step's record carries them, and tests/test_provenance.py fails while they
    differ from the files in the tree (results describing another testbench)."""
    files = [rtlsim.TESTBENCH, *([GLS_CLOCK] if with_clock else [])]
    return {glslib.relative(path): glslib.sha256_file(path) for path in files}


def simv_argv(simv: str, cmd: str, rsp: str, plusargs: list[str], log: str) -> list[str]:
    """Command line of one simulator run: the harness's plusargs, then
    ``plusargs``; the run waits for a license instead of failing."""
    return [simv, f"+cmd={cmd}", f"+rsp={rsp}", *plusargs, "+vcs+lic+wait", "-l", log]


def timing_plusargs(period_ps: int | str, *, saif: SaifWindow | None = None, max_x_edges: int = 0,
                    edge_timeout: int | str | None = None, vcd: Path | None = None,
                    probe: bool = False) -> list[str]:
    """Plusargs of a run of the SDF-annotated build (gls_clock.sv and the testbench).

    Every such run switches the testbench's in_ready probe off (``+probe=0``,
    docs/DESIGN.md 5); ``probe`` keeps it on, for timing.py's run that
    measures what it does (results/gls/probe_check.csv).  The probe restores
    in_valid at 60 % of the period, which leaves in_valid's paths 40 % of it
    instead of the 80 % the synthesis constraint grants an input, so a run
    with it on can fail where the core meets its constraints.  In an activity
    run the probe's pulses would also be counted as switching the core never
    sees.  The rule is checked on these netlists by the runs at the
    testbench's own clock without SDF (functional.py, tests/test_gls.py)."""
    plusargs = [f"+period_ps={period_ps}", *([] if probe else [PROBE_OFF])]
    if saif is not None:
        plusargs += [f"+saif={saif.path}", f"+saif_from={saif.first_edge}", f"+saif_to={saif.stop_edge}"]
        if saif.lib_saif is not None:
            plusargs.append(f"+lib_saif={saif.lib_saif}")
    if max_x_edges:
        plusargs.append(f"+max_x_edges={max_x_edges}")
    if edge_timeout is not None:
        plusargs.append(f"+timeout={edge_timeout}")
    if vcd is not None:
        plusargs.append(f"+vcd={vcd}")
    return plusargs


def _run_simv(simv: Path, commands: list[tuple], plusargs: list[str], what: str,
              wanted: Iterable[Path] = (), timeout: float = rtlsim.RUN_TIMEOUT) -> SimResult:
    """Run a built simulator over ``commands`` in a scratch directory and keep
    its log.  ``wanted`` are files the run must write; ``timeout`` in seconds.
    A failed run keeps the directory."""
    (glslib.BUILD / "run").mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix=f"{what}-", dir=glslib.BUILD / "run"))
    cmd, rsp, log = run_dir / "cmd.txt", run_dir / "rsp.txt", run_dir / "sim.log"
    cmd.write_text(command_text(commands))
    argv = simv_argv(str(simv), str(cmd), str(rsp), plusargs, str(log))
    result = subprocess.run(argv, cwd=run_dir, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, timeout=timeout)
    text = log.read_text(errors="replace") if log.is_file() else ""
    if result.returncode != 0 or not rsp.is_file() or re.search(r"^(Fatal|Error)[:-]", text, re.M):
        raise rtlsim.RtlSimError(f"{what} run failed; kept {run_dir}")
    missing = [p for p in wanted if not p.is_file()]
    if missing:
        raise rtlsim.RtlSimError(f"{what} run wrote no {missing[0].name}; kept {run_dir}")
    sim = SimResult(events=parse_events(rsp.read_text()), log=text.replace(str(run_dir), "<run>"),
                    aborted="gls_clock: stopped at" in text,
                    violations=parse_violations(text))
    shutil.rmtree(run_dir, ignore_errors=True)
    return sim


def run_timing(cfg: Config, simv: Path, commands: list[tuple], period_ps: int, *,
               saif: SaifWindow | None = None, max_x_edges: int = 0,
               edge_timeout: int | None = None, vcd: Path | None = None,
               timeout: float = rtlsim.RUN_TIMEOUT, probe: bool = False) -> SimResult:
    """One run of the SDF-annotated build at clock period ``period_ps``
    (``timeout``: wall-clock limit in seconds; ``probe``: in_ready probe on)."""
    plusargs = timing_plusargs(period_ps, saif=saif, max_x_edges=max_x_edges,
                               edge_timeout=edge_timeout, vcd=vcd, probe=probe)
    return _run_simv(simv, commands, plusargs, f"sdf-{cfg.name}-{period_ps}{'-probe' if probe else ''}",
                     [saif.path] if saif is not None else [], timeout=timeout)


def run_harness_gls(cfg: Config, netlist: Path, commands: list[tuple],
                    vcd: Path | None = None, edge_timeout: int | None = None) -> SimResult:
    """One run of the harness's gate-level build of ``netlist``
    (``rtlsim.build(cfg, gls_netlist=netlist)``) with the testbench's own
    clock and the harness's plusargs, keeping the simulator log.
    ``edge_timeout`` sets the testbench's ``+timeout`` (edges), so that a
    netlist stuck at X fails within minutes instead of waiting out the
    default timeout for every request."""
    simv = with_license_retry(rtlsim.build, cfg, gls_netlist=netlist)
    plusargs = [f"+vcd={Path(vcd).resolve()}"] if vcd is not None else []
    if edge_timeout is not None:
        plusargs.append(f"+timeout={edge_timeout}")
    return with_license_retry(_run_simv, simv, commands, plusargs, f"gls-{cfg.name}")


def edge_timeout(cfg: Config) -> int:
    """A testbench ``+timeout`` (edges) that no correct run reaches: four
    times the longest wait for an acceptance plus a drain."""
    return 4 * (cfg.latency + cfg.ii)


# --------------------------------------------------------------------------
# Timing-check violations reported by the cell models
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Violation:
    """One timing-check violation of a cell model.  ``kind`` is setup or hold
    for $setuphold (data event before or after the clock event), otherwise
    the check's own name; times are in ps."""
    instance: str
    kind: str
    clock_time_ps: int
    data_time_ps: int | None


# VCS: <file>, <line>: Timing violation in <instance>
#          $setuphold( posedge CLK:950, negedge D:942, limits: (32,-5) );
_VIOLATION = re.compile(r"Timing violation in (\S+)\s*\n\s*\$(\w+)\(\s*([^;]*)\);")
_EVENT_TIME = re.compile(r":\s*(\d+)")


def parse_violations(log: str) -> list[Violation]:
    """Distinct violations of a simulator log, in log order.  The SAED32 flip-
    flop models state every $setuphold twice (once qualified by an always-true
    default-check net), so VCS reports each violation twice; duplicates are dropped."""
    seen: dict[Violation, None] = {}
    for instance, check, body in _VIOLATION.findall(log):
        times = [int(t) for t in _EVENT_TIME.findall(body.split("limits", 1)[0])]
        if not times:
            continue
        data = times[1] if len(times) > 1 else None
        kind = check
        if check == "setuphold" and data is not None:
            kind = "setup" if data <= times[0] else "hold"
        seen.setdefault(Violation(instance, kind, times[0], data), None)
    return list(seen)


_DATE = re.compile(r"\b(?:(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) )?(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
                   r" +\d+ \d\d:\d\d(?::\d\d)? \d{4}\b")
_CPU = re.compile(r"CPU Time:\s+[\d.]+ seconds")
LOG_HEAD_LINES = 300
LOG_TAIL_LINES = 20


def scrub_log(text: str) -> str:
    """A simulator log for committing: site paths, host and user removed
    (glslib.scrub), dates and CPU times replaced, and a long log cut to its
    first LOG_HEAD_LINES and last LOG_TAIL_LINES lines with a note."""
    text = _CPU.sub("CPU Time: <cpu> seconds", _DATE.sub("<date>", glslib.scrub(text)))
    lines = text.splitlines()
    if len(lines) > LOG_HEAD_LINES + LOG_TAIL_LINES:
        omitted = len(lines) - LOG_HEAD_LINES - LOG_TAIL_LINES
        lines = (lines[:LOG_HEAD_LINES] + [f"[... {omitted} lines omitted by syn/gls/glsim.py ...]"]
                 + lines[-LOG_TAIL_LINES:])
    return "\n".join(lines) + "\n"


def edge_of(time_ps: int, period_ps: int) -> int:
    """Index of the rising edge at ``time_ps`` under gls_clock's waveform."""
    return round((time_ps - (period_ps - period_ps // 2)) / period_ps)


def reset_edges(events: list[Event]) -> set[int]:
    return {e.cycle for e in events if isinstance(e, Reset)}


def split_violations(violations: list[Violation], events: list[Event],
                     period_ps: int) -> tuple[list[Violation], list[Violation]]:
    """(operational, at_reset): violations at edges where the testbench did
    not, and did, sample ``rst`` high.  VCS prints check times in the global
    time precision, 1 ps in both builds (the finest of the testbench's and
    the cell models' timescales)."""
    resets = reset_edges(events)
    operational: list[Violation] = []
    at_reset: list[Violation] = []
    for v in violations:
        (at_reset if edge_of(v.clock_time_ps, period_ps) in resets else operational).append(v)
    return operational, at_reset


def violation_columns(operational: list[Violation], at_reset: list[Violation]) -> dict[str, int]:
    """Counts of distinct violations as CSV columns: setup, hold and other
    checks at non-reset edges, and all checks at reset edges."""
    kinds = [v.kind for v in operational]
    return {"setup_violations": kinds.count("setup"), "hold_violations": kinds.count("hold"),
            "other_violations": sum(k not in ("setup", "hold") for k in kinds),
            "violations_at_reset_edges": len(at_reset)}


_TB_HALF_PERIOD = re.compile(r"localparam\s+int\s+CLK_HALF_PERIOD\s*=\s*(\d+)\s*;")
_TB_TIME_UNIT = re.compile(r"`timescale\s+1\s*(ns|ps)\s*/")


def testbench_period_ps(text: str | None = None) -> int:
    """Clock period of tb/tb_park_core.sv (its CLK_HALF_PERIOD localparam in
    the file's time unit), the clock of the harness's runs."""
    text = rtlsim.TESTBENCH.read_text() if text is None else text
    half, unit = _TB_HALF_PERIOD.search(text), _TB_TIME_UNIT.search(text)
    if half is None or unit is None:
        raise SystemExit(f"cannot read the clock period of {rtlsim.TESTBENCH.name}")
    return 2 * int(half.group(1)) * {"ns": 1000, "ps": 1}[unit.group(1)]


def register_group(path: str) -> str:
    """The RTL register a flip-flop instance belongs to, from DC's naming:
    ``u_dp/p_xc_reg_30_`` -> ``u_dp/p_xc``, ``g_fold_u_trig/rot_reg_x__0_`` ->
    ``g_fold_u_trig/rot.x``, ``g_pipe_u_trig/tag_reg_1__x__9_`` -> ``g_pipe_u_trig/tag.x``
    (bit and stage indices dropped, struct fields kept)."""
    scope, _, name = path.rpartition("/")
    head, _, tail = name.partition("_reg")
    fields = [part for part in tail.split("_") if part and not part.isdigit()]
    group = ".".join([head, *fields])
    return f"{scope}/{group}" if scope else group


def register_of(instance: str) -> str:
    """``tb_park_core.dut.u_dp.p_xc_reg_30_`` -> ``u_dp/p_xc_reg_30_`` (DC's naming)."""
    prefix = DUT_SCOPE + "."
    return (instance[len(prefix):] if instance.startswith(prefix) else instance).replace(".", "/")
