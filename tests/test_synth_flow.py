"""Tests of the synthesis track's scripts (syn/); no tool needed.

    source env.sh && python -m pytest tests/test_synth_flow.py -q
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "syn"))

import check_synth  # noqa: E402
import parse_reports  # noqa: E402

DC_SCRIPT = ROOT / "syn" / "dc_synth.tcl"
PLACEHOLDER_LOG = """Loaded alib file './alib-52/saed32rvt_ss0p95v125c.db.alib' (placeholder)
Warning: Only placeholder alibs were found. Proceeding with library analysis. (OPT-1311)
Stored alib file './alib-52/saed32rvt_ss0p95v125c.db.alib'
"""


def tcl_commands(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines()
            if line.strip() and not line.strip().startswith("#")]


def test_the_library_is_analysed_afresh_before_compile():
    """Left to compile_ultra, the library analysis raced the compile: a
    compile that got there first found only a placeholder alib (OPT-1311)
    and mapped identical inputs to another netlist (lut256 17,569.23 against
    17,568.47 um^2)."""
    commands = tcl_commands(DC_SCRIPT.read_text())

    def first(pattern: str) -> int:
        return next(i for i, command in enumerate(commands) if re.fullmatch(pattern, command))

    order = [first(r"set_app_var target_library .*"),
             first(r"set alib_dir \[file join \$OUT_DIR alib\]"),
             first(r"file delete -force \$alib_dir"),
             first(r"set_app_var alib_library_analysis_path \$alib_dir"),
             first(r"must alib_analyze_libs"),
             first(r"must compile_ultra .*")]
    assert order == sorted(order)


def test_a_run_compiled_with_a_placeholder_alib_fails_the_checks(tmp_path):
    log = tmp_path / "dc.log"
    log.write_text("Information: Performing leakage power optimization. (PWR-850)\n" + PLACEHOLDER_LOG)
    messages = parse_reports.parse_dc_log(log)["messages"]
    assert messages["OPT-1311"][:2] == ["Warning", 1]
    runs = {"sweep": [{"config": "lut256", "period_constraint_ns": "1.900", "_messages": messages}],
            "common": [{"config": "fold14", "period_constraint_ns": "1.900",
                        "_messages": {"PWR-850": ["Information", 1, ""]}}]}
    assert check_synth.placeholder_alib_runs(runs) == ["sweep/lut256_1900ps"]
