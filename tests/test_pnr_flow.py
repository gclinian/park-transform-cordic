"""Tests of the place-and-route track's checks (pnr/); no tool needed.

    source env.sh && python -m pytest tests/test_pnr_flow.py -q

``pnr/check_pnr.py`` works from the committed results/pnr alone, so the
regression runs it: a change elsewhere (a flow script, results/synth) that
leaves the committed place-and-route results inconsistent fails here, and
not only when someone next runs ``make pnr-report``.  It matches script
versions against the git history, so it is skipped outside a git checkout.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pnr"))

import parse_pnr  # noqa: E402

CURRENT = {"pnr/icc_flow.tcl": "a" * 64, "pnr/pt_signoff.tcl": "b" * 64, "syn/dc_synth.tcl": "c" * 64}
EARLIER = "d" * 64


def versions(rel: str) -> dict[str, str]:
    """A git history in which only syn/dc_synth.tcl has an earlier version."""
    return {EARLIER: "0123456789ab"} if rel == parse_pnr.SYNTH_SCRIPT else {}


def test_a_run_with_the_current_scripts_has_nothing_to_report():
    assert parse_pnr.flow_script_status(dict(CURRENT), CURRENT, versions) == ([], {})


def test_an_earlier_committed_synthesis_script_is_reported_not_failed():
    """The synthesis track's committed results may predate the current
    script; a run must synthesise what they describe."""
    scripts = {**CURRENT, "syn/dc_synth.tcl": EARLIER}
    assert parse_pnr.flow_script_status(scripts, CURRENT, versions) == (
        [], {"syn/dc_synth.tcl": "0123456789ab"})


def test_a_changed_track_script_or_an_uncommitted_synthesis_script_fails():
    problems, _ = parse_pnr.flow_script_status({**CURRENT, "pnr/icc_flow.tcl": EARLIER}, CURRENT, versions)
    assert problems == ["pnr/icc_flow.tcl differs from the committed one, and the campaign is not retired"]
    problems, _ = parse_pnr.flow_script_status({**CURRENT, "syn/dc_synth.tcl": "e" * 64}, CURRENT, versions)
    assert problems == ["syn/dc_synth.tcl with SHA-256 eeeeeeeeeeee... is no committed version"]
    problems, _ = parse_pnr.flow_script_status({"pnr/icc_flow.tcl": "a" * 64}, CURRENT, versions)
    assert problems and problems[0].startswith("records the scripts")


def _in_git_checkout() -> bool:
    result = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--is-inside-work-tree"],
                            capture_output=True, text=True)
    return result.returncode == 0 and result.stdout.strip() == "true"


@pytest.mark.skipif(not _in_git_checkout(), reason="check_pnr.py reads script versions from git")
def test_committed_place_and_route_results_pass_their_checks():
    result = subprocess.run([sys.executable, str(ROOT / "pnr" / "check_pnr.py")], cwd=ROOT,
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-2000:]
    assert "all place-and-route checks passed" in result.stdout


def test_post_route_testbench_copy_changes_only_the_clock(tmp_path):
    """pnr/gls_pnr.py's testbench copy changes the clock lines and nothing else
    (the in_ready probe is switched off by plusarg, not by editing), and the
    README describes it so."""
    import gls_pnr
    tb = ROOT / "tb" / "tb_park_core.sv"
    copy = gls_pnr.write_testbench(tb, tmp_path, 1.9)
    before, after = tb.read_text().splitlines(), copy.read_text().splitlines()
    assert len(before) == len(after)
    changed = [old for old, new in zip(before, after) if old != new]
    assert changed == [gls_pnr.TB_CLOCK_LINE, gls_pnr.TB_CLOCK_INIT]
    readme = (ROOT / "results" / "pnr" / "README.md").read_text()
    assert f"Every run passes `{gls_pnr.PROBE_OFF}`" in readme
    assert "whose only change is its clock" in readme and "fixed 1 ns window" not in readme
