"""Simulator harness for ``tb/tb_park_core.sv`` (docs/DESIGN.md sections 5 and 6).

    build(cfg, sim, gls_netlist, force, extra_defines, compile_args)
                                           compile the testbench once per configuration
    run_batch(cfg, commands, ...)          one simulator run over a command list -> events
    run_stream(cfg, mode, theta, x, y)     many transactions as NumPy arrays (fast path)
    RtlSession(cfg, ...)                   persistent simulator process over named pipes
    simulator_version(sim)                 version string for logs

``sim`` is ``"vcs"`` (Synopsys VCS, the primary simulator) or ``"xrun"``
(Cadence Xcelium).  Build products go to ``build/<sim>/<config>/``; every run
gets a fresh scratch directory under ``build/run/``, removed after a clean run
and kept, with its simulator log and the simulator's own console output
(``stdout.log``), when the run fails.  A compile, run or session start whose
license checkout fails (the server turns away a burst of checkouts now and
then) is retried a few times after growing pauses.  The tools' own license
queueing is not used: a queued VCS elaboration was seen to wait for minutes
while new checkouts succeeded.

Two keyword arguments pass extra simulator arguments through, for what the
harness does not model itself: ``compile_args`` (appended to the VCS compile or
the Xcelium elaboration; a build with them gets a directory of its own) and
``run_args`` (appended to every simulator run), accepted by :func:`build`,
:func:`run_batch`, :func:`run_stream` and :class:`RtlSession`.  Examples: the
testbench's ``+probe=0`` (docs/DESIGN.md 5), or a defined register start
(:data:`INITIAL_ZERO`).

Events come back as the small named tuples :class:`Accept`, :class:`Output`,
:class:`Reset`, :class:`Drained` and :class:`TbError`, one per line of the
testbench's event stream.
"""
from __future__ import annotations

import fcntl
import functools
import hashlib
import itertools
import json
import operator
import os
import random
import re
import select
import shutil
import subprocess
import tempfile
import time
import weakref
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable, NamedTuple, Union

import numpy as np

from parkfx import Config

ROOT = Path(__file__).resolve().parents[1]
BUILD_ROOT = ROOT / "build"
RUN_ROOT = BUILD_ROOT / "run"
FILELIST = ROOT / "rtl" / "files.f"
TESTBENCH = ROOT / "tb" / "tb_park_core.sv"
TB_TOP = "tb_park_core"
SIMULATORS = ("vcs", "xrun")

BUILD_TIMEOUT = 900.0   # s; a compile includes license checkouts
RUN_TIMEOUT = 3600.0    # s; whole batch run
START_TIMEOUT = 300.0   # s; persistent session: simulator start-up until its first reply
REPLY_TIMEOUT = 60.0    # s; persistent session: longest wait for one reply

# A failed run is recognised from its log as well as its exit status, because
# VCS simv exits with status 0 after $fatal.
_LOG_FAILURE = re.compile(r"^(?:Fatal|Error)[:-]|\*[EF],", re.MULTILINE)
# A simulator that cannot start (no license, say) reports it only on its
# console, before it opens its -l log; runs keep that output here.
CONSOLE_LOG = "stdout.log"
# How VCS and Xcelium report a failed license checkout, and how often such a
# start is retried (after about LICENSE_PAUSE, LICENSE_PAUSE * 2, ... seconds,
# each pause drawn from 0.5 to 1.5 times that so that runs refused together
# do not return together: at most about 5 minutes in all).
_LICENSE_FAILURE = re.compile(r"Failed to obtain license|Cannot connect to the license server|"
                              r"Unable to checkout license|\*[EF],NOLICN", re.IGNORECASE)
LICENSE_RETRIES = 6
LICENSE_PAUSE = 10.0

# Every register bit of the design and of the cell models starts at 0 instead
# of X: (compile_args, run_args) per simulator.  VCS takes +vcs+initreg+random
# at compile time and the start value at run time.  Xcelium needs
# -xminitialize at elaboration and at run time, and -delay_udp_xminitialize:
# the cell models' flip-flops are UDPs with a timing-check notifier input, and
# initialising that notifier from X to 0 in the same delta cycle as the UDP
# drives the UDP's output back to X.  tests/test_gls.py uses it for the
# netlists that syn/run_synth.py names in XINIT_NETLISTS (docs/DESIGN.md 8).
_XCELIUM_ZERO = ("-xminitialize", "0", "-delay_udp_xminitialize")
INITIAL_ZERO = {"vcs": (("+vcs+initreg+random",), ("+vcs+initreg+0",)),
                "xrun": (_XCELIUM_ZERO, _XCELIUM_ZERO)}


class RtlSimError(RuntimeError):
    """The simulator failed, or the testbench reported an error event."""


class RtlTimeout(RtlSimError):
    """A persistent session did not answer in time; the simulator was killed."""


# --------------------------------------------------------------------------
# Events (testbench -> Python)
# --------------------------------------------------------------------------

class Accept(NamedTuple):
    """``A cycle seq mode theta x y``: input transfer at edge ``cycle``."""
    cycle: int
    seq: int
    mode: int
    theta: int
    x: int
    y: int

    def __str__(self) -> str:
        return f"A {self.cycle} {self.seq} {self.mode} {self.theta} {self.x} {self.y}"


class Output(NamedTuple):
    """``O cycle u v``: output transfer at edge ``cycle``."""
    cycle: int
    u: int
    v: int

    def __str__(self) -> str:
        return f"O {self.cycle} {self.u} {self.v}"


class Reset(NamedTuple):
    """``Z cycle``: ``rst`` sampled high at edge ``cycle``."""
    cycle: int

    def __str__(self) -> str:
        return f"Z {self.cycle}"


class Drained(NamedTuple):
    """``D cycle``: drain complete; ``cycle`` is the last edge simulated."""
    cycle: int

    def __str__(self) -> str:
        return f"D {self.cycle}"


class TbError(NamedTuple):
    """``E text``: testbench error (timeout, unknown value, malformed command)."""
    text: str

    def __str__(self) -> str:
        return f"E {self.text}"


Event = Union[Accept, Output, Reset, Drained, TbError]
_NUMERIC_EVENTS = {"A": Accept, "O": Output, "Z": Reset, "D": Drained}


def parse_event(line: str) -> Event:
    """One event line of the testbench -> event tuple."""
    kind, _, rest = line.strip().partition(" ")
    if kind == "E":
        return TbError(rest)
    try:
        return _NUMERIC_EVENTS[kind](*(int(field) for field in rest.split()))
    except (KeyError, ValueError, TypeError):
        raise RtlSimError(f"malformed event line {line!r}") from None


def parse_events(lines: Iterable[str]) -> list[Event]:
    return [parse_event(line) for line in lines if line.strip()]


# --------------------------------------------------------------------------
# Commands (Python -> testbench)
# --------------------------------------------------------------------------

_COMMAND_ARITY = {"T": 5, "V": 5, "X": 5, "R": 1, "I": 1, "D": 0, "Q": 0}
_MIN_COUNT = {"T": 0, "V": 1, "X": 1, "R": 1, "I": 0}     # least legal gap / edge count


def _check_fields(mode: int, theta: int, x: int, y: int) -> None:
    if mode not in (0, 1):
        raise ValueError(f"mode must be 0 or 1, got {mode}")
    if not 0 <= theta <= 0xFFFF:
        raise ValueError(f"theta must be an unsigned 16-bit code, got {theta}")
    for name, value in (("x", x), ("y", y)):
        if not -0x8000 <= value <= 0x7FFF:
            raise ValueError(f"{name} must be a signed 16-bit code, got {value}")


def format_command(command) -> str:
    """One command as a protocol line, after checking its arguments.

    ``command`` is a string such as ``"T 0 16384 100 -5 0"`` or a sequence
    such as ``("T", 0, 16384, 100, -5, 0)``.
    """
    fields = command.split() if isinstance(command, str) else list(command)
    if not fields or fields[0] not in _COMMAND_ARITY:
        raise ValueError(f"unknown command {command!r}")
    op, args = fields[0], fields[1:]
    if len(args) != _COMMAND_ARITY[op]:
        raise ValueError(f"command {op} takes {_COMMAND_ARITY[op]} arguments: {command!r}")
    try:
        args = [int(a) if isinstance(a, str) else operator.index(a) for a in args]
    except (TypeError, ValueError):
        raise ValueError(f"command arguments must be integers: {command!r}") from None
    if op in ("T", "V", "X"):
        _check_fields(*args[:4])
    if op in _MIN_COUNT and args[-1] < _MIN_COUNT[op]:
        raise ValueError(f"command {op} needs a count of at least {_MIN_COUNT[op]}: {command!r}")
    return " ".join([op, *map(str, args)])


# --------------------------------------------------------------------------
# Build
# --------------------------------------------------------------------------

def rtl_sources() -> list[Path]:
    """RTL files in compile order (``rtl/files.f``, paths relative to the repo root)."""
    return [ROOT / line.strip() for line in FILELIST.read_text().splitlines() if line.strip()]


def _cell_models() -> Path:
    root = os.environ.get("SAED32_ROOT")
    if not root:
        raise RtlSimError("gate-level simulation needs SAED32_ROOT (source env.sh)")
    return Path(root) / "lib" / "stdcell_rvt" / "verilog" / "saed32nm.v"


def _check_sim(sim: str) -> None:
    if sim not in SIMULATORS:
        raise ValueError(f"sim must be one of {SIMULATORS}, got {sim!r}")


def _check_extra_defines(cfg: Config, gls_netlist, extra_defines) -> dict[str, int]:
    """Extra testbench macros beyond ``cfg.defines``, e.g. ``{"HOLD_COEF": 0}``:
    switches that are not part of a configuration's name (docs/DESIGN.md 5)."""
    extra = dict(extra_defines or {})
    if extra and gls_netlist is not None:
        raise ValueError("a gate-level netlist takes no parameter defines")
    clash = sorted(extra.keys() & cfg.defines.keys())
    if clash:
        raise ValueError(f"{clash} are configuration defines; use another Config instead")
    return extra


def build_dir(cfg: Config, sim: str = "vcs", gls_netlist: Path | str | None = None,
              extra_defines: dict[str, int] | None = None,
              compile_args: Iterable[str] | None = None) -> Path:
    """``build/<sim>/<config>/``; a gate-level build gets its own directory per
    netlist, a build with extra defines one per set of them
    (``build/<sim>/<config>-HOLD_COEF0/``), a build with extra compile
    arguments one per list of them (``-args<digest>``).

    The netlist's digest is of its path relative to the repository (absolute
    only outside it), so the directory name, which results records quote, is
    the same in every checkout."""
    _check_sim(sim)
    name = cfg.name
    if gls_netlist is not None:
        digest = hashlib.sha1(_portable_path(gls_netlist).encode()).hexdigest()[:8]
        name = f"{name}-gls-{digest}"
    name += "".join(f"-{key}{value}" for key, value in sorted((extra_defines or {}).items()))
    args = _arg_list(compile_args, "compile_args")
    if args:
        name += "-args" + hashlib.sha1("\0".join(args).encode()).hexdigest()[:8]
    return BUILD_ROOT / sim / name


def _portable_path(path: Path | str) -> str:
    """``path`` relative to the repository when it lies inside it, else absolute."""
    resolved = Path(path).resolve()
    try:
        return resolved.relative_to(ROOT).as_posix()
    except ValueError:
        return str(resolved)


def _arg_list(args: Iterable[str] | None, what: str) -> list[str]:
    """``compile_args`` or ``run_args`` as a list of strings (a single string
    would otherwise be split into characters)."""
    if args is None:
        return []
    if isinstance(args, (str, bytes)):
        raise TypeError(f"{what} takes a list of arguments, not one string")
    return [str(a) for a in args]


def _compile_command(cfg: Config, sim: str, out: Path, gls_netlist: Path | None,
                     extra_defines: dict[str, int] | None = None,
                     compile_args: Iterable[str] | None = None) -> tuple[list[str], list[Path]]:
    """Compile command line, and the files whose changes call for a rebuild."""
    if gls_netlist is None:
        defines = [f"+define+{key}={value}"
                   for key, value in {**cfg.defines, **(extra_defines or {})}.items()]
        sources = [*rtl_sources(), TESTBENCH]
        watched = [FILELIST, *sources]
    else:
        defines = ["+define+GLS"]
        sources = [_cell_models(), gls_netlist, TESTBENCH]
        watched = sources
    files = [str(path) for path in sources]
    if sim == "vcs":
        argv = ["vcs", "-full64", "-sverilog", "-timescale=1ns/1ps",
                f"-Mdir={out / 'csrc'}", "-o", str(out / "simv"), "-top", TB_TOP,
                *defines, *files]
    else:
        # -access +r lets $dumpvars see every signal, as VCS does by default.
        argv = ["xrun", "-64bit", "-sv", "-timescale", "1ns/1ps", "-elaborate",
                "-access", "+r", "-nowarn", "DSEMEL", "-xmlibdirpath", str(out),
                "-snapshot", TB_TOP, "-top", TB_TOP, *defines, *files]
    return [*argv, *_arg_list(compile_args, "compile_args")], watched


@contextmanager
def _locked(path: Path):
    """Exclusive inter-process lock held while the block runs."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def build(cfg: Config, sim: str = "vcs", gls_netlist: Path | str | None = None,
          force: bool = False, extra_defines: dict[str, int] | None = None,
          compile_args: Iterable[str] | None = None) -> Path:
    """Compile the testbench for ``cfg`` and return the built simulator.

    The result is ``build/vcs/<config>/simv`` for VCS and the Xcelium library
    directory holding the ``tb_park_core`` snapshot for xrun.  The build is
    reused while the compile command and the modification times of its
    sources stay as they were when it was compiled.  A file lock makes
    concurrent calls for the same configuration wait for one compile instead
    of racing.  ``gls_netlist`` compiles a
    synthesized ``park_core`` netlist with the SAED32 cell models instead of
    the RTL.  ``extra_defines`` adds testbench macros that no Config name
    carries, such as ``{"HOLD_COEF": 0}`` (the testbench default is 1); such
    a build gets its own directory.  ``compile_args`` are appended to the
    compile (VCS) or elaboration (Xcelium) command, also in a directory of
    their own.
    """
    extra = _check_extra_defines(cfg, gls_netlist, extra_defines)
    netlist = Path(gls_netlist).resolve() if gls_netlist is not None else None
    if netlist is not None and not netlist.is_file():
        raise FileNotFoundError(netlist)
    out = build_dir(cfg, sim, netlist, extra, compile_args)
    stamp = out / "build.json"
    built = out / "simv" if sim == "vcs" else out

    with _locked(out.with_name(out.name + ".lock")):
        argv, watched = _compile_command(cfg, sim, out, netlist, extra, compile_args)
        # Taken before compiling, so an edit made during the compile triggers
        # the next rebuild.
        record = {"argv": argv, "mtime_ns": {str(p): p.stat().st_mtime_ns for p in watched}}
        if not force and stamp.is_file() and json.loads(stamp.read_text()) == record:
            return built

        log = out / "compile.log"
        for attempt in itertools.count(1):
            shutil.rmtree(out, ignore_errors=True)
            out.mkdir(parents=True)
            with open(log, "wb") as handle:
                result = subprocess.run(argv, cwd=out, stdout=handle, stderr=subprocess.STDOUT,
                                        stdin=subprocess.DEVNULL, timeout=BUILD_TIMEOUT)
            if result.returncode == 0 or not _retry_license(log, attempt):
                break
        failure = _log_failure(log)
        if result.returncode != 0 or failure:
            raise RtlSimError(f"{sim} compile of {out.name} failed (exit {result.returncode})"
                              f"; see {log}\n{failure or _tail(log)}")
        stamp.write_text(json.dumps(record, indent=1) + "\n")
    return built


def _run_command(sim: str, built: Path, plusargs: list[str], log: Path,
                 run_args: Iterable[str] | None = None) -> list[str]:
    extra = _arg_list(run_args, "run_args")
    if sim == "vcs":
        return [str(built), *plusargs, *extra, "-l", str(log)]
    return ["xrun", "-64bit", "-R", "-xmlibdirpath", str(built), "-snapshot", TB_TOP,
            "-nowarn", "DSEM2009", "-l", str(log), *plusargs, *extra]


def _plusargs(cmd: Path, rsp: Path, vcd: Path | str | None,
              edge_timeout: int | None) -> list[str]:
    args = [f"+cmd={cmd}", f"+rsp={rsp}"]
    if vcd is not None:
        args.append(f"+vcd={Path(vcd).resolve()}")
    if edge_timeout is not None:
        args.append(f"+timeout={operator.index(edge_timeout)}")
    return args


def _tail(path: Path, lines: int = 15) -> str:
    try:
        return "\n".join(path.read_text(errors="replace").splitlines()[-lines:])
    except OSError:
        return f"({path} is missing)"


def _log_failure(path: Path) -> str | None:
    """The first failure line of a simulator log, or None."""
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return f"({path} is missing)"
    match = _LOG_FAILURE.search(text)
    if match is None:
        return None
    start = text.rfind("\n", 0, match.start()) + 1
    return "\n".join(text[start:].splitlines()[:4])


def _retry_license(log: Path, attempt: int) -> bool:
    """After a failed start: when the simulator log or its console blames the
    license checkout and attempts remain, pause and return True (retry)."""
    texts = [path.read_text(errors="replace")
             for path in (log, log.with_name(CONSOLE_LOG)) if path.is_file()]
    if attempt > LICENSE_RETRIES or not any(_LICENSE_FAILURE.search(text) for text in texts):
        return False
    time.sleep(LICENSE_PAUSE * attempt * random.uniform(0.5, 1.5))
    return True


def _diagnosis(log: Path) -> str:
    """Why a run failed: the first failure line of its simulator log, else the
    log's tail; the tail of the console output when the log was never opened."""
    if not log.is_file():
        return (f"({log.name} is missing; the simulator printed:)\n"
                f"{_tail(log.with_name(CONSOLE_LOG))}")
    return _log_failure(log) or _tail(log)


def _new_run_dir(sim: str, cfg: Config) -> Path:
    RUN_ROOT.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=f"{sim}-{cfg.name}-", dir=RUN_ROOT))


@functools.lru_cache(maxsize=None)
def simulator_version(sim: str = "vcs") -> str:
    """Version string of a simulator, e.g. ``"VCS Q-2020.03"`` or ``"xrun 22.03-s003"``."""
    _check_sim(sim)
    if sim == "vcs":
        argv, pattern = ["vcs", "-ID"], r"Compiler version = (.+)"
    else:
        argv, pattern = ["xrun", "-version"], r"TOOL:\s+(\S+)\s+(\S+)"
    result = subprocess.run(argv, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                            timeout=300)
    match = re.search(pattern, result.stdout + result.stderr)
    if match is None:
        raise RtlSimError(f"cannot read the {sim} version from `{' '.join(argv)}`")
    return " ".join(match.groups()).strip()


# --------------------------------------------------------------------------
# Batch runs
# --------------------------------------------------------------------------

def _simulate(cfg: Config, sim: str, command_text: str, vcd, gls_netlist,
              edge_timeout: int | None, timeout: float,
              extra_defines: dict[str, int] | None = None,
              compile_args: Iterable[str] | None = None,
              run_args: Iterable[str] | None = None) -> bytes:
    """Run the simulator over ``command_text``; return the raw event stream."""
    built = build(cfg, sim, gls_netlist, extra_defines=extra_defines, compile_args=compile_args)
    for attempt in itertools.count(1):
        run_dir = _new_run_dir(sim, cfg)
        cmd, rsp, log = run_dir / "cmd.txt", run_dir / "rsp.txt", run_dir / "sim.log"
        cmd.write_text(command_text)
        argv = _run_command(sim, built, _plusargs(cmd, rsp, vcd, edge_timeout), log, run_args)
        try:
            with open(run_dir / CONSOLE_LOG, "wb") as console:
                result = subprocess.run(argv, cwd=run_dir, stdout=console,
                                        stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                        timeout=timeout)
        except subprocess.TimeoutExpired:
            raise RtlSimError(f"{sim} run of {cfg.name} exceeded {timeout:.0f} s; "
                              f"kept {run_dir}") from None
        if result.returncode == 0 and not _log_failure(log) and rsp.is_file():
            data = rsp.read_bytes()
            shutil.rmtree(run_dir, ignore_errors=True)
            return data
        if not _retry_license(log, attempt):
            raise RtlSimError(f"{sim} run of {cfg.name} failed (exit {result.returncode}); "
                              f"kept {run_dir}\n{_diagnosis(log)}")
        shutil.rmtree(run_dir, ignore_errors=True)


def _raise_on_errors(events: list[Event], what: str) -> None:
    errors = [e for e in events if isinstance(e, TbError)]
    if errors:
        listed = "\n".join(f"  {e}" for e in errors[:10])
        raise RtlSimError(f"{what}: testbench reported {len(errors)} error(s)\n{listed}")


def run_batch(cfg: Config, commands: Iterable, sim: str = "vcs", vcd: Path | str | None = None,
              *, gls_netlist: Path | str | None = None, edge_timeout: int | None = None,
              allow_errors: bool = False, timeout: float = RUN_TIMEOUT,
              extra_defines: dict[str, int] | None = None,
              compile_args: Iterable[str] | None = None,
              run_args: Iterable[str] | None = None) -> list[Event]:
    """Run one simulation over ``commands`` and return its events in order.

    Commands are protocol lines or tuples (see :func:`format_command`).  The
    stream runs exactly as given; it normally starts with a reset (``R n``)
    and ends with a drain (``D``).  ``vcd`` dumps a waveform, ``edge_timeout``
    sets the testbench ``+timeout`` in edges, ``extra_defines`` builds with
    extra testbench macros, ``compile_args`` and ``run_args`` pass extra
    simulator arguments (see :func:`build` and the module docstring).  An
    ``E`` event raises :class:`RtlSimError` unless ``allow_errors`` is set.
    """
    text = "".join(format_command(c) + "\n" for c in commands)
    data = _simulate(cfg, sim, text, vcd, gls_netlist, edge_timeout, timeout, extra_defines,
                     compile_args, run_args)
    events = parse_events(data.decode().splitlines())
    if not allow_errors:
        _raise_on_errors(events, f"{sim} run of {cfg.name}")
    return events


class Stream(NamedTuple):
    """Result of :func:`run_stream`: one entry per transaction, in input order."""
    accept_cycle: np.ndarray
    output_cycle: np.ndarray
    u: np.ndarray
    v: np.ndarray


STREAM_RESET_EDGES = 2
# Quiet edges beyond the latency, after the last result of a stream or a
# session, in which no output may appear (a duplicate or spurious out_valid).
QUIET_TAIL = 4


def _stream_inputs(mode, theta, x, y, gap) -> np.ndarray:
    """Broadcast and range-check the stream fields -> int64 array (n, 5)."""
    columns = np.broadcast_arrays(*(np.asarray(c) for c in (mode, theta, x, y, gap)))
    for name, col in zip(("mode", "theta", "x", "y", "gap"), columns):
        if not np.issubdtype(col.dtype, np.integer):
            raise TypeError(f"{name} must hold integers, got dtype {col.dtype}")
    table = np.stack([c.astype(np.int64).ravel() for c in columns], axis=1)
    bounds = {"mode": (0, 1), "theta": (0, 0xFFFF), "x": (-0x8000, 0x7FFF),
              "y": (-0x8000, 0x7FFF), "gap": (0, np.iinfo(np.int32).max)}
    for col, (name, (lo, hi)) in enumerate(bounds.items()):
        if table.size and (table[:, col].min() < lo or table[:, col].max() > hi):
            raise ValueError(f"{name} values must lie in [{lo}, {hi}]")
    return table


def _event_table(data: bytes, kind: bytes, width: int) -> np.ndarray:
    """All events of one kind as an int64 array (rows, width)."""
    rows = re.findall(rb"^" + kind + rb" (.*)$", data, re.MULTILINE)
    if not rows:
        return np.empty((0, width), dtype=np.int64)
    flat = np.fromstring(b" ".join(rows).decode(), dtype=np.int64, sep=" ")
    return flat.reshape(-1, width)


def run_stream(cfg: Config, mode, theta, x, y, gap=0, sim: str = "vcs", *,
               gls_netlist: Path | str | None = None, timeout: float = RUN_TIMEOUT,
               extra_defines: dict[str, int] | None = None,
               compile_args: Iterable[str] | None = None,
               run_args: Iterable[str] | None = None) -> Stream:
    """Fast path for long streams of independent transactions.

    The fields are integer arrays (or scalars) that broadcast to one length;
    ``gap`` is the number of idle edges before each request (0 offers a
    request on every available cycle).  The run is a reset of
    ``STREAM_RESET_EDGES`` edges, the transactions, a drain, and
    ``cfg.latency + QUIET_TAIL`` idle edges that must stay quiet.  Commands are
    written and events parsed in bulk, so Python costs about 2 s per million
    transactions.  Outputs are paired with inputs in order, which holds
    because nothing is reset mid-stream; any loss, extra output, field
    mismatch or ``E`` event raises :class:`RtlSimError` (rerun the stream
    with :func:`run_batch` and the scoreboard to diagnose it).  Check the
    values with ``scoreboard.check_stream``.
    """
    table = _stream_inputs(mode, theta, x, y, gap)
    n = len(table)
    body = "".join(map("T %d %d %d %d %d\n".__mod__, map(tuple, table.tolist())))
    text = f"R {STREAM_RESET_EDGES}\n{body}D\nI {cfg.latency + QUIET_TAIL}\nD\n"
    data = _simulate(cfg, sim, text, None, gls_netlist, None, timeout, extra_defines,
                     compile_args, run_args)

    what = f"{sim} stream of {n} transactions on {cfg.name}"
    if re.search(rb"^E ", data, re.MULTILINE):
        _raise_on_errors(parse_events(data.decode().splitlines()), what)
    accepts = _event_table(data, b"A", 6)
    outputs = _event_table(data, b"O", 3)
    resets = _event_table(data, b"Z", 1)
    if len(resets) != STREAM_RESET_EDGES:
        raise RtlSimError(f"{what}: {len(resets)} reset edges, expected {STREAM_RESET_EDGES}")
    if len(accepts) != n or len(outputs) != n:
        raise RtlSimError(f"{what}: {len(accepts)} accepted, {len(outputs)} delivered")
    if not (np.array_equal(accepts[:, 1], np.arange(n))
            and np.array_equal(accepts[:, 2:], table[:, :4])):
        raise RtlSimError(f"{what}: accepted fields differ from the requests")
    return Stream(accept_cycle=accepts[:, 0], output_cycle=outputs[:, 0],
                  u=outputs[:, 1], v=outputs[:, 2])


# --------------------------------------------------------------------------
# Persistent session
# --------------------------------------------------------------------------

class TransactionResult(NamedTuple):
    """One completed :meth:`RtlSession.transact` call."""
    u: int
    v: int
    accept_cycle: int
    output_cycle: int
    seq: int

    @property
    def latency(self) -> int:
        return self.output_cycle - self.accept_cycle


class _SimProcess:
    """The resources of a session: the simulator process, the Python ends of
    its two pipes and its run directory.  ``release`` frees them exactly once;
    it is also registered as a finalizer, so an abandoned session leaves no
    simulator behind."""

    def __init__(self, run_dir: Path):
        self.run_dir = run_dir
        self.proc: subprocess.Popen | None = None
        self.cmd_fd: int | None = None
        self.rsp_fd: int | None = None

    def release(self, keep_run_dir: bool = False, grace: float = 10.0) -> int | None:
        """Close the pipes, stop the simulator, delete the run directory.

        Closing the command pipe ends the testbench's command stream, so a
        healthy simulator finishes by itself; one still running after
        ``grace`` seconds is killed.  Returns the simulator's exit status.
        """
        for name in ("cmd_fd", "rsp_fd"):
            fd = getattr(self, name)
            if fd is not None:
                setattr(self, name, None)
                os.close(fd)
        status = None
        if self.proc is not None:
            try:
                status = self.proc.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                status = self.proc.wait()
        if not keep_run_dir:
            shutil.rmtree(self.run_dir, ignore_errors=True)
        return status


class RtlSession:
    """A persistent simulator process driven over two named pipes.

    ::

        with RtlSession(Config.from_name("lut256")) as rtl:
            r = rtl.transact(0, 0x4000, 16384, 0)     # r.u, r.v, r.accept_cycle, ...

    The session starts with a reset of ``reset_edges`` edges.  Every call
    sends its command followed by a drain and reads events up to the drain,
    so the core is idle between calls and simulation time stands still while
    Python works.  Edges are counted from the start of the session.
    ``events`` holds every event received, in order, for the scoreboard.

    Both pipes are opened before the simulator starts: the command pipe for
    reading and writing, the event pipe for non-blocking reading.  The
    testbench's own opens then never wait, whatever order the simulator
    performs them in (Xcelium opens the event pipe first).  Because this side
    also holds the command pipe's read end, a write cannot fail when the
    simulator has died; that is noticed while waiting for its reply instead.

    No call waits forever: start-up is bounded by ``start_timeout`` seconds
    and each reply by ``timeout`` seconds, and a dead simulator is detected
    within half a second.  On any failure the simulator is stopped, the pipes
    are removed and the run directory is kept for its log.  A start that the
    license server refuses is repeated in a fresh run directory.
    """

    def __init__(self, cfg: Config, sim: str = "vcs", vcd: Path | str | None = None, *,
                 gls_netlist: Path | str | None = None, reset_edges: int = 2,
                 timeout: float = REPLY_TIMEOUT, start_timeout: float = START_TIMEOUT,
                 compile_args: Iterable[str] | None = None,
                 run_args: Iterable[str] | None = None):
        self.cfg = cfg
        self.sim = sim
        self.timeout = timeout
        self.events: list[Event] = []
        self._buffer = b""
        self._run_args = _arg_list(run_args, "run_args")
        built = build(cfg, sim, gls_netlist, compile_args=compile_args)
        for attempt in itertools.count(1):
            try:
                self._start(built, vcd, reset_edges, start_timeout)
                return
            except RtlSimError:
                if not _retry_license(self._log, attempt):
                    raise
                shutil.rmtree(self.run_dir, ignore_errors=True)
                self.events.clear()
                self._buffer = b""

    def _start(self, built: Path, vcd, reset_edges: int, start_timeout: float) -> None:
        """Start the simulator in a fresh run directory and reset the core."""
        self.run_dir = _new_run_dir(self.sim, self.cfg)
        self._res = _SimProcess(self.run_dir)
        self._finalizer = weakref.finalize(self, self._res.release)
        self._log = self.run_dir / "sim.log"
        cmd, rsp = self.run_dir / "cmd.pipe", self.run_dir / "rsp.pipe"
        os.mkfifo(cmd)
        os.mkfifo(rsp)
        try:
            self._res.rsp_fd = os.open(rsp, os.O_RDONLY | os.O_NONBLOCK)
            self._res.cmd_fd = os.open(cmd, os.O_RDWR | os.O_NONBLOCK)
            with open(self.run_dir / CONSOLE_LOG, "wb") as console:
                self._res.proc = subprocess.Popen(
                    _run_command(self.sim, built, _plusargs(cmd, rsp, vcd, None), self._log,
                                 self._run_args),
                    cwd=self.run_dir, stdout=console, stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL)
            self._reset(reset_edges, start_timeout)
        except BaseException:
            self._fail()
            raise

    # ---- public API --------------------------------------------------------
    def transact(self, mode: int, theta: int, x: int, y: int) -> TransactionResult:
        """Send one request, wait for its result."""
        events = self._exchange(format_command(("T", mode, theta, x, y, 0)), self.timeout)
        if [type(e) for e in events] != [Accept, Output, Drained]:
            self._fail()
            raise RtlSimError(f"{self.cfg.name}: transaction ({mode}, {theta}, {x}, {y}) "
                              f"expected one A and one O event before D, got "
                              f"{[str(e) for e in events]}")
        accept, output = events[0], events[1]
        return TransactionResult(u=output.u, v=output.v, accept_cycle=accept.cycle,
                                 output_cycle=output.cycle, seq=accept.seq)

    def reset(self, n: int = 2) -> None:
        """Hold ``rst`` high for ``n`` edges."""
        self._reset(n, self.timeout)

    def idle(self, n: int) -> None:
        """Let ``n`` edges pass with no request."""
        events = self._exchange(format_command(("I", n)), self.timeout)
        if [type(e) for e in events] != [Drained]:
            self._fail()
            raise RtlSimError(f"{self.cfg.name}: idle gave {[str(e) for e in events]}")

    def close(self) -> None:
        """Watch ``cfg.latency + QUIET_TAIL`` idle edges for a spurious output,
        finish the simulation and clean up; raises if an output appeared or
        the simulator failed."""
        if not self._finalizer.alive:
            return
        self.idle(self.cfg.latency + QUIET_TAIL)
        try:
            self._send(b"Q\n", time.monotonic() + self.timeout)
        except RtlSimError:
            pass                    # not reading any more; the exit status below tells
        self._finalizer.detach()
        status = self._res.release(keep_run_dir=True)
        if status != 0 or _log_failure(self._log):
            raise RtlSimError(f"{self.sim} session of {self.cfg.name} ended with exit "
                              f"{status}; kept {self.run_dir}\n{_diagnosis(self._log)}")
        shutil.rmtree(self.run_dir, ignore_errors=True)

    def __enter__(self) -> RtlSession:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if exc_type is None:
            self.close()
        else:
            self._fail()

    # ---- pipe plumbing -----------------------------------------------------
    def _reset(self, n: int, timeout: float) -> None:
        events = self._exchange(format_command(("R", n)), timeout)
        if [type(e) for e in events] != [Reset] * n + [Drained]:
            self._fail()
            raise RtlSimError(f"{self.cfg.name}: reset of {n} edges gave "
                              f"{[str(e) for e in events]}")

    def _fail(self) -> None:
        """Kill the simulator and remove the pipes, keeping the run directory
        with its logs."""
        if self._finalizer.alive:
            self._finalizer.detach()
            self._res.release(keep_run_dir=True, grace=0)
            for pipe in ("cmd.pipe", "rsp.pipe"):
                (self.run_dir / pipe).unlink(missing_ok=True)

    def _check_alive(self, waiting_for: str) -> None:
        if self._res.proc is None:
            raise RtlSimError(f"{self.sim} session of {self.cfg.name} is closed")
        status = self._res.proc.poll()
        if status is not None:
            raise RtlSimError(f"{self.sim} session of {self.cfg.name} exited (status {status}) "
                              f"while {waiting_for}; kept {self.run_dir}\n"
                              f"{_diagnosis(self._log)}")

    def _send(self, data: bytes, deadline: float) -> None:
        while data:
            self._check_alive("reading commands")
            try:
                data = data[os.write(self._res.cmd_fd, data):]
            except BlockingIOError:     # pipe full: the testbench is not reading
                if time.monotonic() > deadline:
                    raise RtlTimeout(f"{self.sim} session of {self.cfg.name} stopped "
                                     f"reading commands") from None
                select.select([], [self._res.cmd_fd], [], 0.5)

    def _read_line(self, deadline: float) -> str:
        while b"\n" not in self._buffer:
            if time.monotonic() > deadline:
                raise RtlTimeout(f"{self.sim} session of {self.cfg.name} gave no reply in time")
            readable, _, _ = select.select([self._res.rsp_fd], [], [], 0.5)
            chunk = os.read(self._res.rsp_fd, 65536) if readable else None
            if chunk:
                self._buffer += chunk
                continue
            # A timeout, or end of file because the testbench has not opened
            # its end of the pipe yet or has closed it.
            self._check_alive("replying")
            if chunk == b"":
                time.sleep(0.01)
        line, self._buffer = self._buffer.split(b"\n", 1)
        return line.decode()

    def _exchange(self, command: str, timeout: float) -> list[Event]:
        """Send one command plus a drain; return the events up to the ``D`` line."""
        try:
            deadline = time.monotonic() + timeout
            self._send(f"{command}\nD\n".encode(), deadline)
            events = []
            while not events or not isinstance(events[-1], Drained):
                events.append(parse_event(self._read_line(deadline)))
                self.events.append(events[-1])
            _raise_on_errors(events, f"{self.sim} session of {self.cfg.name}")
            return events
        except BaseException:
            self._fail()
            raise
