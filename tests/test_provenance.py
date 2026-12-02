"""Stale-input checks for every committed result that simulated the testbench.

A result describes the RTL and the testbench it simulated.  Each step's
record carries their SHA-256 by repository path; this module fails while a
recorded hash differs from the file in the tree, i.e. until the step is rerun
after a change of the testbench (or of gls_clock.sv, the second top of the
gate-level track's SDF-annotated runs, or of the RTL).  It fails by design
between such a change and the rerun, as the other stale-input tests do.

The regression's own record (results/tests/versions_*.json) is written by the
run that the check would be part of, so it is not checked here.
"""
from __future__ import annotations

import csv
import hashlib
import json
from functools import lru_cache
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"
TESTBENCH = "tb/tb_park_core.sv"
GLS_CLOCK = "syn/gls/gls_clock.sv"

# (record, key path to a {repository path: sha256} map, files it must name)
JSON_RECORDS = [
    ("accuracy/run_record.json", ("sources_sha256",), (TESTBENCH,)),
    ("cycle/cycle_record.json", ("sources_sha256",), (TESTBENCH,)),
    ("cycle/gaps_record.json", ("sources_sha256",), (TESTBENCH,)),
    ("robot/simulation_record.json", ("testbench_sha256",), (TESTBENCH,)),
    ("robot/simulation_record.json", ("rtl_sha256",), ()),
    ("robot/metrics.json", ("provenance", "testbench_sha256"), (TESTBENCH,)),
    ("robot/metrics.json", ("provenance", "rtl_sha256"), ()),
    ("gls/functional_record.json", ("sources_sha256",), (TESTBENCH,)),
    ("gls/timing_record.json", ("sources_sha256",), (TESTBENCH, GLS_CLOCK)),
    ("gls/power_record.json", ("sources_sha256",), (TESTBENCH, GLS_CLOCK)),
    ("pnr/gls_record.json", ("sources_sha256",), (TESTBENCH,)),
]
# Records that name the testbench (in a command line) but are checked through
# another record of the same run, with the reason.
COVERED_ELSEWHERE = {
    "reproducibility.csv": "lists hashes of result files, not of sources",
}


@lru_cache(maxsize=None)
def sha256(rel: str) -> str:
    return hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()


def stale(recorded: dict[str, str]) -> list[str]:
    """Paths whose recorded SHA-256 differs from the file in the tree (or that
    no longer exist)."""
    return [rel for rel, digest in recorded.items()
            if not (ROOT / rel).is_file() or sha256(rel) != digest]


def _lookup(record: dict, keys: tuple[str, ...]) -> dict:
    for key in keys:
        record = record[key]
    return record


def waveform_records() -> list[Path]:
    return sorted((RESULTS / "cycle" / "waveform").glob("*.json"))


def power_windows() -> list[Path]:
    return sorted((RESULTS / "pnr" / "raw").glob("*/*/power/window.json"))


@pytest.mark.parametrize("rel, keys, required", JSON_RECORDS,
                         ids=[f"{r}:{'.'.join(k)}" for r, k, _ in JSON_RECORDS])
def test_recorded_sources_are_the_files_in_the_tree(rel, keys, required):
    path = RESULTS / rel
    assert path.is_file(), f"results/{rel} is missing; its step writes it"
    recorded = _lookup(json.loads(path.read_text()), keys)
    assert set(required) <= set(recorded), f"results/{rel} records no hash of {set(required) - set(recorded)}"
    assert not stale(recorded), f"results/{rel} describes another version of {stale(recorded)}; rerun its step"


def test_every_waveform_and_post_route_power_run_records_its_testbench():
    for path in [*waveform_records(), *power_windows()]:
        recorded = json.loads(path.read_text()).get("sources_sha256", {})
        assert TESTBENCH in recorded, f"{path.relative_to(ROOT)} records no testbench hash"
        assert not stale(recorded), f"{path.relative_to(ROOT)} describes another version of {stale(recorded)}"


def test_the_x_start_check_records_its_testbench():
    path = RESULTS / "synth" / "xinit_check.csv"
    rows = list(csv.DictReader(open(path))) if path.is_file() else []
    if not rows:
        pytest.skip("no X-start check committed")
    assert {r.get("testbench_sha256", "") for r in rows} == {sha256(TESTBENCH)}


def test_every_record_that_names_the_testbench_is_checked():
    """A new record that simulates the testbench must join a list above."""
    checked = {r for r, _, _ in JSON_RECORDS} | set(COVERED_ELSEWHERE)
    checked |= {str(p.relative_to(RESULTS)) for p in [*waveform_records(), *power_windows()]}
    unchecked = []
    for path in sorted(RESULTS.rglob("*")):
        rel = str(path.relative_to(RESULTS))
        if (path.suffix not in (".json", ".csv", ".txt") or rel.startswith("tests/")
                or rel == "synth/xinit_check.csv"):
            continue
        if "tb_park_core.sv" in path.read_text(errors="replace") and rel not in checked:
            unchecked.append(rel)
    assert not unchecked, unchecked


def test_a_changed_source_is_reported_stale():
    assert stale({TESTBENCH: sha256(TESTBENCH)}) == []
    assert stale({TESTBENCH: "0" * 64}) == [TESTBENCH]
    assert stale({"tb/no_such_file.sv": "0" * 64}) == ["tb/no_such_file.sv"]
