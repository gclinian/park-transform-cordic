"""Tests of scripts/reproducibility.py, the record of `make all` against the
commit it started from (results/REPRODUCIBILITY.md); no tool needed.

    python -m pytest tests/test_reproducibility.py -q
"""
from __future__ import annotations

import csv
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import reproducibility as rep  # noqa: E402


def diff_of(kind_fn, old: str, new: str) -> rep.Diff:
    d = rep.Diff()
    kind_fn(d, old, new)
    return d


def test_dates_and_run_times_are_volatile_measured_numbers_are_not():
    d = diff_of(rep.compare_lines, "Date   : Tue Dec  1 23:11:05 2026\narea 1142.50\n",
                "Date   : Wed Dec  2 03:11:05 2026\narea 1142.50\n")
    assert d.fields == {rep.DATE: 1} and not d.other
    d = diff_of(rep.compare_lines, "| sweep | 255 | 5,635 s |\n", "| sweep | 255 | 5,700 s |\n")
    assert d.fields == {rep.RUN_TIME: 1} and not d.other
    d = diff_of(rep.compare_lines, "=== 9 passed in 8.81s (0:00:08) ====\n", "=== 9 passed in 20.01s (0:00:20) ===\n")
    assert not d.other
    # The counts of a pytest summary line are not masked with its run time.
    d = diff_of(rep.compare_lines, "==== 2950 passed, 37 skipped in 717.69s (0:11:57) ====\n",
                "==== 2949 passed, 38 skipped in 666.55s (0:11:06) ====\n")
    assert d.other == ["line 1: '2950' -> '2949'", "line 1: '37' -> '38'"]
    # Tool run times and the machine's load are volatile lines.
    d = diff_of(rep.compare_lines,
                "CPU Load: 67%, Ram Free: 100 GB\n  Overall Compile Time:               94.70\ncompile_seconds=97\n"
                "CPU usage for this session 200 seconds ( 0.06 hours ).\n",
                "CPU Load: 152%, Ram Free: 114 GB\n  Overall Compile Time:              109.96\ncompile_seconds=112\n"
                "CPU usage for this session 228 seconds ( 0.06 hours ).\n")
    assert not d.other and d.fields == {rep.RUN_TIME: 4}
    d = diff_of(rep.compare_lines, "step_seconds_place=86\n    Total Proc Memory(MB): 2502\n",
                "step_seconds_place=119\n    Total Proc Memory(MB): 2501\n")
    assert not d.other and d.fields == {rep.RUN_TIME: 2}
    # A measured number, even a four-digit one next to a unit, is a difference.
    d = diff_of(rep.compare_lines, "area 1142.50 um^2 at 1.900 ns\n", "area 1143.50 um^2 at 1.900 ns\n")
    assert d.other == ["line 1: '1142.50' -> '1143.50'"]
    d = diff_of(rep.compare_lines, "clock 1.900 ns\n", "clock 1.950 ns\n")
    assert d.other and not d.fields


def test_csv_and_json_fields_are_judged_by_name_and_value():
    d = diff_of(rep.compare_csv, "config,area,compile_wall_s,dc_session_s\na,1.00,12,30\n",
                "config,area,compile_wall_s,dc_session_s\na,1.00,13,31\n")
    assert d.fields == {rep.RUN_TIME: 2} and not d.other
    d = diff_of(rep.compare_csv, "config,area,wall_s\na,1.00,12\n", "config,area,wall_s\na,1.01,12\n")
    assert d.other == ["row 2 area: '1.00' -> '1.01'"]
    d = diff_of(rep.compare_csv, "a,b\n1,2\n", "a,c\n1,2\n")
    assert d.other and d.other[0].startswith("header")
    d = diff_of(rep.compare_json, json.dumps({"date_utc": "2026-12-01T00:00:00+00:00", "x": {"wall_s": 3.5},
                                              "peak": 0.1}),
                json.dumps({"date_utc": "2026-12-02T01:00:00+00:00", "x": {"wall_s": 4.5}, "peak": 0.1}))
    assert d.fields == {rep.DATE: 1, rep.RUN_TIME: 1} and not d.other
    d = diff_of(rep.compare_json, json.dumps({"peak": 0.1}), json.dumps({"peak": 0.2}))
    assert d.other == [".peak: '0.1' -> '0.2'"]


def test_a_hash_is_volatile_only_when_it_is_of_a_file_with_volatile_differences():
    rec_old = b"wall_s,area\n3,1.00\n"
    rec_new = b"wall_s,area\n4,1.00\n"
    meas_old, meas_new = b"area\n1.00\n", b"area\n1.01\n"
    old = {"results/a/record.csv": rec_old, "results/a/meas.csv": meas_old,
           "results/a/index.json": json.dumps({"record": rep.sha256(rec_old),
                                               "meas": rep.sha256(meas_old)}).encode(),
           "results/a/chain.json": json.dumps({"index": "0" * 64}).encode(),
           "results/a/same.txt": b"x\n", "results/a/gone.txt": b"y\n"}
    new = {"results/a/record.csv": rec_new, "results/a/meas.csv": meas_new,
           "results/a/index.json": json.dumps({"record": rep.sha256(rec_new),
                                               "meas": rep.sha256(meas_new)}).encode(),
           "results/a/chain.json": json.dumps({"index": "0" * 64}).encode(),
           "results/a/same.txt": b"x\n", "results/a/new.txt": b"z\n"}
    rows = {r["path"]: r for r in rep.classify(old, new)}
    assert rows["results/a/record.csv"]["status"] == rep.VOLATILE
    assert rows["results/a/meas.csv"]["status"] == rep.DIFFERENT
    index = rows["results/a/index.json"]
    assert index["status"] == rep.DIFFERENT and "which differs in more than volatile fields" in index["example"]
    assert "hash of results/a/record.csv (1)" in index["volatile_fields"]
    assert rows["results/a/same.txt"]["status"] == rep.IDENTICAL
    assert rows["results/a/gone.txt"]["status"] == rep.REMOVED
    assert rows["results/a/new.txt"]["status"] == rep.ADDED
    # A printed prefix of a hash resolves like the whole one.
    md_old = f"record {rep.sha256(rec_old)[:16]}\n".encode()
    md_new = f"record {rep.sha256(rec_new)[:16]}\n".encode()
    rows = {r["path"]: r for r in rep.classify({**old, "results/a/m.md": md_old}, {**new, "results/a/m.md": md_new})}
    assert rows["results/a/m.md"]["status"] == rep.VOLATILE
    # Only the volatile hash: the file is volatile, by a fixed point over the tree.
    only = dict(new)
    only["results/a/index.json"] = json.dumps({"record": rep.sha256(rec_new),
                                               "meas": rep.sha256(meas_old)}).encode()
    only["results/a/meas.csv"] = meas_old
    rows = {r["path"]: r for r in rep.classify(old, only)}
    assert rows["results/a/index.json"]["status"] == rep.VOLATILE


def test_compare_and_report_on_a_repository(tmp_path):
    root = tmp_path / "repo"
    (root / "results" / "x").mkdir(parents=True)
    (root / "docs" / "figures").mkdir(parents=True)
    (root / "scripts").mkdir()
    (root / "results" / "x" / "t.csv").write_text("config,area,wall_s\na,1.00,3\n")
    (root / "results" / "x" / "m.csv").write_text("config,area\na,1.00\n")
    (root / "docs" / "figures" / "f.svg").write_text("<svg/>\n")

    def git(*args):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
    git("init", "-q")
    git("add", ".")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "start")
    before = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, check=True,
                            capture_output=True, text=True).stdout.strip()
    (root / "results" / "x" / "t.csv").write_text("config,area,wall_s\na,1.00,4\n")
    (root / "results" / "x" / "m.csv").write_text("config,area\na,1.02\n")
    steps = tmp_path / "steps.csv"
    steps.write_text("step,command,start_utc,end_utc,wall_s,exit_status\n"
                     "synth,make synth,2026-12-01T00:00:00Z,2026-12-01T01:00:00Z,3600,0\n")
    (root / "scripts" / "reproducibility_notes.csv").write_text("pattern,explanation\n")
    rep.compare(before, steps, root)
    files = {r["path"]: r for r in csv.DictReader(open(root / rep.FILES_CSV))}
    assert files["results/x/t.csv"]["status"] == rep.VOLATILE
    assert files["results/x/m.csv"]["status"] == rep.DIFFERENT
    assert files["docs/figures/f.svg"]["status"] == rep.IDENTICAL
    assert rep.REPORT_MD not in files and rep.FILES_CSV not in files
    unexplained = rep.report(root)
    assert [r["path"] for r in unexplained] == ["results/x/m.csv"]
    text = (root / rep.REPORT_MD).read_text()
    assert "3 files compared: 1 byte-identical, 1 differing only in volatile fields, 1 differing" in text
    assert "**unexplained**" in text and "Total wall time of the steps: 1 h 00 min (3,600 s)." in text
    (root / "scripts" / "reproducibility_notes.csv").write_text(
        "pattern,explanation\nresults/x/m.csv,the input changed\n")
    assert rep.report(root) == []
    assert "Unexplained differences: 0." in (root / rep.REPORT_MD).read_text()


def test_the_committed_record_regenerates_and_explains_every_difference(tmp_path):
    if not (ROOT / rep.FILES_CSV).is_file():
        pytest.skip("no committed reproducibility record yet (make all writes it)")
    work = tmp_path / "copy"
    for rel in (rep.FILES_CSV, rep.STEPS_CSV, rep.RUN_JSON, rep.REPORT_MD, rep.NOTES):
        (work / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, work / rel)
    assert rep.report(work) == []
    for rel in (rep.FILES_CSV, rep.REPORT_MD):
        assert (work / rel).read_bytes() == (ROOT / rel).read_bytes(), f"{rel} is stale: make reproducibility-report"


def test_tool_versions_are_read_from_the_records(tmp_path):
    (tmp_path / "results" / "pnr").mkdir(parents=True)
    (tmp_path / "results" / "pnr" / "flow_record.txt").write_text(
        "Place and route        icc_shell V-2023.12 (IC Compiler, Milkyway flow, Zroute)\n"
        "Post-route STA         pt_shell T-2022.03 (PrimeTime), pnr/pt_signoff.tcl\n")
    assert rep.tool_versions(tmp_path) == {"IC Compiler": "V-2023.12", "PrimeTime and PrimePower": "T-2022.03"}
