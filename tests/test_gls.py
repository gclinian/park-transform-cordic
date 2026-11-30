"""Gate-level simulation of the synthesized netlists.

    source env.sh && python -m pytest tests/test_gls.py

``make synth`` leaves the netlist of each default configuration in
``build/syn/gls/<config>/park_core.v`` (``syn/run_synth.py``).  For every
manifest configuration with a netlist there, the netlist (SAED32 cell models,
``+define+GLS``) runs the regression's own stimuli: the protocol scenario of
tests/test_protocol.py, the directed batch of tests/test_arith.py and the
seeded random streams of tests/test_random.py, shortened to GLS_PER_MODE
requests per mode and part (a gate-level cycle costs far more than an RTL
one).  Every output must equal the
integer oracle at the contract latency and II, and the testbench's checks
(unknown values, the in_ready probe) must stay quiet.  A configuration with
no netlist is skipped with that reason.  The record notes each netlist's
SHA-256 and whether ``results/synth/rtl_sources.csv`` says it was synthesized
from the RTL as it is now.  Under ``--sim=xrun`` the default configurations
run (``cross_sim``).
"""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pytest

import rtlsim
import scoreboard
import test_arith
import test_protocol
import test_random
from parkfx import Config, load_manifest

ROOT = Path(__file__).resolve().parents[1]
SEEDS = json.loads((ROOT / "params" / "manifest.json").read_text())["seeds"]
NETLISTS = ROOT / "build" / "syn" / "gls"
SYNTH_SOURCES = ROOT / "results" / "synth" / "rtl_sources.csv"
SYNTH_CAMPAIGN = "common"          # the campaign syn/run_synth.py takes the netlists from
GLS_PER_MODE = 500


def netlist(cfg: Config) -> Path:
    return NETLISTS / cfg.name / "park_core.v"


def config_param(cfg: Config):
    path = netlist(cfg)
    marks = () if path.is_file() else pytest.mark.skip(
        reason=f"no gate-level netlist {path.relative_to(ROOT)} (make synth writes the "
               f"netlists of the default configurations)")
    return pytest.param(cfg, marks=marks, id=cfg.name)


pytestmark = [pytest.mark.rtl, pytest.mark.cross_sim,
              pytest.mark.parametrize("cfg", [config_param(e.config) for e in load_manifest()])]


def random_parts(cfg: Config) -> dict[str, dict]:
    return {part: test_random.stream_part(part, GLS_PER_MODE, cfg.ii + test_random.EXTRA_GAP)
            for part in test_random.PARTS}


def run_gate_level(cfg: Config, sim: str) -> dict:
    path = netlist(cfg)
    return {"protocol": test_protocol.run_protocol(cfg, sim, gls_netlist=path),
            "directed": test_arith.run_directed(cfg, sim, gls_netlist=path),
            "random": test_random.run_parts(cfg, sim, random_parts(cfg), gls_netlist=path)}


SIM_JOBS = {"gate_level": run_gate_level}


@pytest.fixture
def gate_level(sim_jobs, cfg, sim):
    return sim_jobs.get("gate_level", cfg, sim)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def synthesized_from_current_rtl() -> bool:
    """True when the synthesis record lists exactly the current RTL sources."""
    if not SYNTH_SOURCES.is_file():
        return False
    with open(SYNTH_SOURCES, newline="") as handle:
        recorded = {row["file"]: row["sha256"] for row in csv.DictReader(handle)
                    if row["campaign"] == SYNTH_CAMPAIGN}
    current = {str(p.relative_to(ROOT)): sha256(p) for p in [rtlsim.FILELIST, *rtlsim.rtl_sources()]}
    return recorded == current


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
    measure("gate_level", cfg, sim, netlist_sha256=sha256(netlist(cfg)),
            synthesized_from_current_rtl=synthesized_from_current_rtl(),
            transactions=sum(r.accepted for r in reports.values()),
            mismatches=sum(len(r.mismatches) for r in reports.values()),
            latency=latencies, ii=sorted(set(full_rate.tolist())))
    for report in reports.values():
        report.assert_ok()
    assert latencies == [cfg.latency]
    assert set(full_rate.tolist()) == {cfg.ii}
