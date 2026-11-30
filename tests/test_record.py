"""Tests of the regression record (tests/regression_record.py); no simulator.

    source env.sh && python -m pytest tests/test_record.py -q
"""
from __future__ import annotations

import csv
import json

import pytest

import scoreboard
from parkfx import Config
from regression_record import Evidence, write
from rtlsim import Accept, Drained, Output, Reset

LUT256, FOLD14 = Config.from_name("lut256"), Config.from_name("fold14")
ONE = 1 << 14
TEST = "tests/test_x.py::test_y[vcs-lut256]"


def clean_report() -> scoreboard.Report:
    """lut256: two back-to-back transactions at +90 degrees, latency 4."""
    return scoreboard.check_events(LUT256, [
        Reset(0), Reset(1), Accept(2, 0, 0, ONE, ONE, 0), Accept(3, 1, 1, ONE, ONE, 0),
        Output(6, 0, -ONE), Output(7, 0, ONE), Drained(7)])


def evidence_with(outcome: str, intervals=(1,)) -> Evidence:
    evidence = Evidence()
    evidence.add("protocol", LUT256, "vcs", clean_report(), seeds={"protocol": 1},
                  full_rate_intervals=intervals)
    evidence.note(TEST, "vcs", {"lut256"}, outcome)
    return evidence


def test_a_clean_configuration_is_ok():
    [row] = evidence_with("passed").summary("vcs")
    assert row["ok"] and (row["tests_passed"], row["tests_failed"]) == (1, 0)
    assert (row["latency_observed"], row["ii_observed"]) == ([4], [1])
    assert row["runs"] == ["protocol"] and row["failed_tests"] == []


@pytest.mark.parametrize("outcome", ["failed", "error"])
def test_a_failed_test_makes_the_configuration_not_ok(outcome):
    """The scoreboard is clean, but a test of the configuration failed (an II
    check, say, or a crash before the scoreboard)."""
    [row] = evidence_with(outcome).summary("vcs")
    assert not row["ok"] and row["tests_failed"] == 1 and row["failed_tests"] == [TEST]


def test_an_initiation_interval_off_the_contract_is_not_ok():
    [row] = evidence_with("passed", intervals=(2,)).summary("vcs")
    assert row["ii_observed"] == [2] and not row["ok"]


def test_the_worst_phase_of_a_test_decides():
    evidence = evidence_with("passed")
    evidence.note(TEST, "vcs", {"lut256"}, "error")          # teardown after a passed call
    evidence.note(TEST, "vcs", {"lut256"}, "passed")
    assert evidence.summary("vcs")[0]["failed_tests"] == [TEST]


def test_a_configuration_with_only_a_failed_test_still_gets_a_row():
    evidence = Evidence()
    evidence.note("tests/test_x.py::test_z[vcs-fold14]", "vcs", {"fold14"}, "error")
    [row] = evidence.summary("vcs")
    assert (row["config"], row["transactions"], row["ok"]) == ("fold14", 0, False)


def test_files_name_only_the_parameters_in_use(tmp_path):
    evidence = evidence_with("passed")
    evidence.measure(TEST, "signs_at_plus_90", LUT256, "vcs", forward_uv=(0, -ONE))
    write(tmp_path, "vcs", evidence, simulator="sim 1", exit_status=0,
          outcomes={"passed": 1})
    [row] = csv.DictReader(open(tmp_path / "summary_vcs.csv"))
    assert (row["ARCH"], row["LUT_BITS"], row["N_ITER"], row["ok"]) == ("0", "8", "", "True")
    [run] = csv.DictReader(open(tmp_path / "runs_vcs.csv"))
    assert (run["run"], run["mode0"], run["mode1"], run["seeds"]) == ("protocol", "1", "1",
                                                                      "protocol=1")
    [check] = csv.DictReader(open(tmp_path / "checks_vcs.csv"))
    assert (check["check"], check["measured"], check["outcome"]) == (
        "signs_at_plus_90", f"forward_uv=(0, {-ONE})", "passed")
    summary = json.loads((tmp_path / "summary_vcs.json").read_text())
    assert summary["regression_ok"] and summary["totals"]["transactions"] == 2


def test_an_unknown_check_is_refused():
    with pytest.raises(KeyError):
        Evidence().measure(TEST, "no_such_check", LUT256, "vcs")
