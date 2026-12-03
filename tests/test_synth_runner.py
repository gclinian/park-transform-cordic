"""Tests of the campaign runner syn/run_synth.py with a stand-in dc_shell
(tests/fixtures/fake_dc/dc_shell: no tool, a threshold per configuration).

    source env.sh && python -m pytest tests/test_synth_runner.py -q
"""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "syn"))

import run_synth  # noqa: E402

FAKE_DC = ROOT / "tests" / "fixtures" / "fake_dc"
MANIFEST = run_synth.load_manifest()


def args(**kw) -> argparse.Namespace:
    base = dict(rtl_root=ROOT, jobs=4, period_ns="auto", configs=None, bracket=0.05, fresh=False)
    return argparse.Namespace(**{**base, **kw})


@pytest.fixture
def fake_dc(tmp_path, monkeypatch):
    """A build directory in tmp_path and the stand-in dc_shell first on PATH."""
    exe = FAKE_DC / "dc_shell"
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{FAKE_DC}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_DC_LOG", str(tmp_path / "calls.log"))
    monkeypatch.setattr(run_synth, "BUILD_DIR", tmp_path / "build")
    monkeypatch.setattr(run_synth, "GLS_DIR", tmp_path / "build" / "gls")
    monkeypatch.setattr(run_synth, "RESULTS_DIR", tmp_path / "results")
    monkeypatch.setattr(run_synth, "POLL_S", 0.01)

    def run(names, thresholds, **kw):
        monkeypatch.setenv("FAKE_DC_THRESHOLDS_PS", json.dumps(thresholds))
        a = args(**kw)
        campaigns = run_synth.build_campaigns(names, a, MANIFEST)
        for camp in campaigns:
            camp.prepare()
        run_synth.Pool(a.jobs, MANIFEST).run(campaigns)
        for camp in campaigns:
            camp.finish([c.name for c in campaigns])
        return {c.name: c for c in campaigns}

    run.calls = lambda: (tmp_path / "calls.log").read_text().splitlines()
    run.build = tmp_path / "build"
    return run


# ---------------------------------------------------------------------------
# Pure functions
# ---------------------------------------------------------------------------
def test_configuration_names_and_variants():
    assert run_synth.config_row("fold14", MANIFEST)["role"] == "default"
    row = run_synth.config_row("rfold14-hold0", MANIFEST)
    assert (row["arch"], row["n_iter"], row["role"], row["variant_of"]) == ("rfold", 14, "ablation", "rfold14")
    assert run_synth.config_params(row, MANIFEST) == {"ARCH": 3, "LUT_BITS": 8, "N_ITER": 14, "UNROLL": 1,
                                                      "HOLD_COEF": 0}
    inputs = run_synth.config_params(run_synth.config_row("rpipe14-inputs0", MANIFEST), MANIFEST)
    assert inputs["CONSTRAIN_INPUTS"] == 0 and inputs["ARCH"] == 4
    other = run_synth.config_row("pipe20u3", MANIFEST)
    assert (other["n_iter"], other["unroll"], other["role"]) == (20, 3, "other")
    with pytest.raises(ValueError, match="only the folded cores"):
        run_synth.config_row("pipe14-hold0", MANIFEST)
    with pytest.raises(ValueError, match="unknown variant"):
        run_synth.config_row("fold14-hold2", MANIFEST)


def test_the_common_clock_rows_are_every_unroll_1_row():
    names = [c["name"] for c in run_synth.common_configs(MANIFEST)]
    assert len(names) == 27 and "rfold14" in names and "rpipe16" in names
    assert not any(re.search(r"\du\d", n) for n in names)


def test_the_walk_stops_two_failures_below_the_smallest_pass():
    ladder = run_synth.SWEEP_LADDER_PS
    assert run_synth.walk_points({}, ladder) == [5000, 4000, 3000]
    out = {5000: True, 4000: True, 3000: True}
    assert run_synth.walk_points(out, ladder) == [2500, 2200, 2000]
    out.update({2500: True, 2200: False})
    assert run_synth.walk_points(out, ladder, {2000}) == [1900]      # 2000 still running
    out.update({2000: False})
    assert run_synth.walk_points(out, ladder) == []
    # a pass below a failure continues the walk
    out = {5000: True, 4000: False, 3000: True}
    assert run_synth.walk_points(out, ladder) == [2500, 2200, 2000]
    # failing at the top hands over to refinement, which goes upwards
    assert run_synth.walk_points({5000: False, 4000: False, 3000: False}, ladder) == []
    assert run_synth.refine_points({5000: False, 4000: False, 3000: False}, 0.05) == [7500]


# ---------------------------------------------------------------------------
# Campaigns with the stand-in dc_shell
# ---------------------------------------------------------------------------
THRESHOLDS = {"lut64": 1750, "lut256": 1760, "fold14": 1810, "pipe14": 1790, "lut1024": 1700,
              "rfold14": 1950, "fold14-hold0": 1800, "rfold14-hold0": 1940}


def test_one_pool_runs_sweep_common_and_hold_as_separate_invocations_would(fake_dc):
    camps = fake_dc(["sweep", "common", "hold", "extension"], THRESHOLDS)
    sweep, common, hold = camps["sweep"], camps["common"], camps["hold"]
    # the sweep: the whole ladder, then refined to 5 % per configuration
    assert sweep.points["fold14"] >= set(run_synth.SWEEP_LADDER_PS)
    passing = {p for p in sweep.points["fold14"] if p >= 1810}
    failing = {p for p in sweep.points["fold14"] if p < 1810}
    assert (min(passing) - max(failing)) / min(passing) <= 0.05
    # common: starts at the largest achieved period of the 27 UNROLL = 1 rows
    # (rfold14 needs 1950: its walk ends at 2000 against 1900)
    assert len(sweep.configs) == 17
    assert [a["period_ps"] for a in common.attempts] == [2000] and common.chosen == 2000
    assert len(common.batch) == 27
    # hold: walked, refined, and run at the common period, every run with a netlist
    assert common.chosen in hold.points["fold14-hold0"]
    for run in hold.jobs:
        assert (run.run_dir / "park_core.v").exists()
    assert "rfold14-hold0 2000 0 " in fake_dc.calls()
    record = json.loads((fake_dc.build / "common" / "campaign.json").read_text())
    assert record["period_ps"] == 2000
    assert record["invocations"][0]["pool"] == ["sweep", "common", "hold", "extension"]
    flow = json.loads((fake_dc.build / "hold" / "rtl_snapshot" / "flow_hashes.json").read_text())
    assert flow == {"syn/dc_synth.tcl": run_synth.sha256(run_synth.TCL_SCRIPT)}
    # the common campaign hands the regression its UNROLL = 1 netlists
    for name in ("lut256", "fold14", "pipe14", "rfold14", "rpipe14"):
        rec = json.loads((fake_dc.build / "gls" / name / "rtl_sources.json").read_text())
        assert rec["campaign"] == "common" and rec["period_ps"] == 2000

    # a second invocation of the sweep alone reuses every run and ends with the same ladder
    calls = len(fake_dc.calls())
    again = fake_dc(["sweep"], THRESHOLDS)["sweep"]
    assert len(fake_dc.calls()) == calls
    assert again.points == sweep.points


def test_the_netlists_campaign_takes_its_periods_from_the_campaigns(fake_dc):
    thresholds = {**THRESHOLDS, "rfold14u4": 2700}
    net = fake_dc(["sweep", "common", "extension", "netlists"], thresholds)["netlists"]
    periods = {k: v for k, (v, _) in net.periods.items()}
    alone = fake_dc(["netlists"], thresholds)["netlists"]       # later, from the build campaigns
    assert {k: v for k, (v, _) in alone.periods.items()} == periods
    assert alone.periods["lut256"][1] == "build/syn/common/campaign.json"
    assert periods["lut256"] == periods["rfold14"] == 2000
    assert 2700 <= periods["rfold14u4"] < 2700 * 1.06 and "fold14u4" not in periods
    for name in run_synth.REGRESSION_NETLISTS:
        rec = json.loads((fake_dc.build / "gls" / name / "rtl_sources.json").read_text())
        assert rec["campaign"] == "netlists" and rec["met"] is True
        assert rec["sha256"] == run_synth.current_rtl_hashes(ROOT)


def test_a_changed_dc_script_retires_the_campaign(fake_dc, monkeypatch, tmp_path):
    fake_dc(["netlists"], THRESHOLDS, configs=["lut256"], period_ns="1.9")
    script = tmp_path / "dc_synth.tcl"
    script.write_text(run_synth.TCL_SCRIPT.read_text() + "\n# changed\n")
    monkeypatch.setattr(run_synth, "TCL_SCRIPT", script)
    calls = len(fake_dc.calls())
    fake_dc(["netlists"], THRESHOLDS, configs=["lut256"], period_ns="1.9")
    assert len(fake_dc.calls()) == calls + 1


def test_the_fixed_job_interface_of_the_gate_level_track(fake_dc):
    """syn/gls/netlists.py drives prepare_campaign_dir, make_job and run_jobs itself."""
    fake_dc(["netlists"], THRESHOLDS, configs=["lut256"], period_ns="1.9")   # creates the build tree
    camp_dir = run_synth.prepare_campaign_dir("gls-netlists", ROOT, fresh=False)
    stats = run_synth.CampaignStats(2)
    rows = [run_synth.config_row(n, MANIFEST) for n in ("fold14", "fold14-hold0")]
    jobs = [run_synth.make_job("gls-netlists", camp_dir, row, 1900, True) for row in rows]
    run_synth.run_jobs(jobs, MANIFEST, camp_dir / "rtl_snapshot", stats)
    assert not stats.failed and stats.launched == 2
    for job in jobs:
        assert (job.run_dir / "park_core.v").exists()
    assert "fold14-hold0 1900 0 " in fake_dc.calls()


def test_the_xinit_campaign_hands_fold14u4_to_the_regression_with_a_zero_start(fake_dc):
    """From unknown flip-flops fold14u4's netlist keeps its outputs X (a
    pessimistic multiplexer model), so the xinit campaign hands it to
    tests/test_gls.py marked for a start with every register bit at 0, and to
    syn/check_xinit.py; the netlists of the netlists campaign start unknown."""
    thresholds = {**THRESHOLDS, "fold14u4": 3900}
    camps = fake_dc(["sweep", "common", "extension", "xinit", "netlists"], thresholds)
    xinit = camps["xinit"]
    assert [r["name"] for r in xinit.rows] == list(run_synth.XINIT_NETLISTS) == ["fold14u4"]
    period, source = xinit.periods["fold14u4"]
    assert 3900 <= period < 3900 * 1.06 and source == "build/syn/extension"
    assert (fake_dc.build / "xinit" / f"fold14u4_{period}ps" / "park_core.v").exists()
    collected = json.loads((fake_dc.build / "gls" / "fold14u4" / "rtl_sources.json").read_text())
    assert collected["register_start"] == run_synth.START_ZERO and collected["campaign"] == "xinit"
    assert (fake_dc.build / "gls" / "fold14u4" / "park_core.v").exists()
    lut = json.loads((fake_dc.build / "gls" / "lut256" / "rtl_sources.json").read_text())
    assert lut["register_start"] == run_synth.START_UNKNOWN
    assert "fold14u4" not in run_synth.REGRESSION_NETLISTS
    record = json.loads((fake_dc.build / "xinit" / "campaign.json").read_text())
    assert record["periods_ps"] == {"fold14u4": period}


def test_make_synth_runs_the_netlists_alone_then_the_xinit_check():
    makefile = (ROOT / "Makefile").read_text()
    recipe = re.search(r"^synth:.*\n((?:\t.*\n)+)", makefile, re.M).group(1).splitlines()
    assert "xinit" in recipe[0] and " netlists" not in recipe[0]
    assert "syn/run_synth.py netlists" in recipe[1]
    assert "syn/check_xinit.py" in recipe[2] and "synth-report" in recipe[3]
