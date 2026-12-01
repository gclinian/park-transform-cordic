"""Gate-level simulation of the synthesized netlists.

    source env.sh && python -m pytest tests/test_gls.py

``make netlists`` (``syn/run_synth.py xinit netlists``, a few minutes; ``make
synth`` runs both campaigns too) leaves the netlists of the default
configurations, of rfold14, rpipe14, rfold14u4 and fold14u4 in
``build/syn/gls/<config>/park_core.v``, each at a period it meets, with
``rtl_sources.json``: the SHA-256 of the RTL it was synthesised from and the
register start the regression simulates it from (``register_start``).  Every
netlist starts with every register bit unknown, as the silicon does, except
those of ``syn/run_synth.py`` XINIT_NETLISTS (fold14u4), which start with every
register bit of the netlist and of the cell models at 0
(``rtlsim.INITIAL_ZERO``, on both simulators): from an unknown start a pessimistic multiplexer
model keeps their outputs unknown (docs/DESIGN.md 8; results/synth/
xinit_check.csv shows them correct from four defined starts).
For every manifest configuration with a netlist there, the netlist (SAED32
cell models, ``+define+GLS``) runs the regression's own stimuli: the protocol
scenario of tests/test_protocol.py, the directed batch of tests/test_arith.py
and the seeded random streams of tests/test_random.py, shortened to
GLS_PER_MODE requests per mode and part (a gate-level cycle costs far more
than an RTL one).  Every output must equal the integer oracle at the contract
latency and II, and the testbench's checks (unknown values, the in_ready
probe) must stay quiet.  A configuration with no netlist is skipped with that
reason; but where Design Compiler is on PATH, a default configuration without
a netlist fails, so that the committed record never silently loses the
gate-level check.  The record notes each netlist's SHA-256 and whether its
``rtl_sources.json`` names the RTL as it is now.  Under ``--sim=xrun`` the
default configurations run (``cross_sim``).
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

import rtlsim
import scoreboard
import test_arith
import test_protocol
import test_random
from parkfx import DEFAULTS, Config, load_manifest

ROOT = Path(__file__).resolve().parents[1]
SEEDS = json.loads((ROOT / "params" / "manifest.json").read_text())["seeds"]
NETLISTS = ROOT / "build" / "syn" / "gls"
GLS_PER_MODE = 500


def netlist(cfg: Config) -> Path:
    return NETLISTS / cfg.name / "park_core.v"


def config_param(cfg: Config):
    path = netlist(cfg)
    marks = () if path.is_file() else pytest.mark.skip(
        reason=f"no gate-level netlist {path.relative_to(ROOT)} (make netlists writes the "
               f"netlists the regression simulates)")
    return pytest.param(cfg, marks=marks, id=cfg.name)


CONFIGS = [config_param(entry.config) for entry in load_manifest()]


def random_parts(cfg: Config) -> dict[str, dict]:
    return {part: test_random.stream_part(part, GLS_PER_MODE, cfg.ii + test_random.EXTRA_GAP)
            for part in test_random.PARTS}


START_UNKNOWN, START_ZERO = "x", "0"     # syn/run_synth.py register_start values


def register_start(cfg: Config) -> str:
    """How the netlist's registers start (``rtl_sources.json``): unknown,
    unless its synthesis campaign marked it for a start at 0."""
    record = netlist(cfg).with_name("rtl_sources.json")
    if not record.is_file():
        return START_UNKNOWN
    start = json.loads(record.read_text()).get("register_start", START_UNKNOWN)
    if start not in (START_UNKNOWN, START_ZERO):
        raise ValueError(f"{record}: unknown register_start {start!r}")
    return start


def start_args(cfg: Config, sim: str) -> dict:
    """The compile and run arguments of the netlist's register start."""
    if register_start(cfg) == START_UNKNOWN:
        return {}
    compile_args, run_args = rtlsim.INITIAL_ZERO[sim]
    return {"compile_args": compile_args, "run_args": run_args}


def run_gate_level(cfg: Config, sim: str) -> dict:
    path, start = netlist(cfg), start_args(cfg, sim)
    return {"protocol": test_protocol.run_protocol(cfg, sim, gls_netlist=path, **start),
            "directed": test_arith.run_directed(cfg, sim, gls_netlist=path, **start),
            "random": test_random.run_parts(cfg, sim, random_parts(cfg), gls_netlist=path, **start)}


SIM_JOBS = {"gate_level": run_gate_level}


@pytest.fixture
def gate_level(sim_jobs, cfg, sim):
    return sim_jobs.get("gate_level", cfg, sim)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def netlist_sha256(path: Path) -> str:
    """SHA-256 of a netlist without Design Compiler's "// Date" header line,
    so two synthesis runs of the same RTL record the same hash."""
    lines = [ln for ln in path.read_bytes().splitlines(keepends=True) if not ln.startswith(b"// Date")]
    return hashlib.sha256(b"".join(lines)).hexdigest()


def synthesized_from_current_rtl(cfg: Config) -> bool | str:
    """Whether the netlist's own synthesis record (rtl_sources.json, written
    beside it by syn/run_synth.py) lists exactly the current RTL sources;
    "unknown" for a netlist without one."""
    record = netlist(cfg).with_name("rtl_sources.json")
    if not record.is_file():
        return "unknown"
    current = {str(p.relative_to(ROOT)): sha256(p) for p in [rtlsim.FILELIST, *rtlsim.rtl_sources()]}
    return json.loads(record.read_text())["sha256"] == current


@pytest.mark.rtl
@pytest.mark.skipif(shutil.which("dc_shell") is None,
                    reason="Design Compiler is not on PATH, so no netlist can be made")
def test_the_default_configurations_have_netlists():
    """The regression record carries the gate-level check of the default
    configurations; a run without their netlists would drop it silently
    (every gate-level test skips), as the first record after the merge with
    the extensions did.  Marked rtl: it guards the simulator run, and a
    model-only run (-m "not rtl") needs no netlist."""
    missing = [cfg.name for cfg in DEFAULTS if not netlist(cfg).is_file()]
    assert not missing, (f"no gate-level netlist for {', '.join(missing)} in "
                         f"{NETLISTS.relative_to(ROOT)}; make them with `make netlists` (a few minutes, "
                         f"python syn/run_synth.py netlists), then run the regression again")


@pytest.mark.rtl
@pytest.mark.cross_sim
@pytest.mark.parametrize("cfg", CONFIGS)
def test_netlist_matches_integer_oracle(gate_level, cfg, sim, evidence, measure):
    protocol = scoreboard.check_events(cfg, gate_level["protocol"])
    segments = test_protocol.split_segments(cfg, gate_level["protocol"])
    full_rate = test_protocol.full_rate_intervals(segments)
    evidence.add("gls_protocol", cfg, sim, protocol, seeds={"protocol": SEEDS["protocol"]},
                 full_rate_intervals=full_rate)
    reports = {"protocol": protocol}
    reports["directed"] = scoreboard.check_events(cfg, gate_level["directed"])
    evidence.add("gls_directed", cfg, sim, reports["directed"], seeds={})
    parts = random_parts(cfg)
    for part, results in test_random.split_stream(parts, gate_level["random"]).items():
        req = parts[part]
        report = scoreboard.check_stream(cfg, req["mode"], req["theta"], req["x"], req["y"],
                                         results)
        seed = test_random.PARTS[part]
        evidence.add(f"gls_random_{part}", cfg, sim, report, seeds={seed: SEEDS[seed]},
                     full_rate_intervals=report.intervals[req["gap"][1:] == 0])
        reports[part] = report
    latencies = sorted({int(n) for r in reports.values() for n in r.latencies})
    measure("gate_level", cfg, sim, netlist_sha256=netlist_sha256(netlist(cfg)),
            synthesized_from_current_rtl=synthesized_from_current_rtl(cfg),
            register_start="unknown" if register_start(cfg) == START_UNKNOWN else "0",
            transactions=sum(r.accepted for r in reports.values()),
            mismatches=sum(len(r.mismatches) for r in reports.values()),
            latency=latencies, ii=sorted(set(full_rate.tolist())))
    for report in reports.values():
        report.assert_ok()
    assert latencies == [cfg.latency]
    assert set(full_rate.tolist()) == {cfg.ii}
