"""Tests of the figure generator (docs/figures/); no simulator or EDA tool needed.

    source env.sh && python -m pytest tests/test_figures.py -q

The results trees used here are fixtures written into tmp_path with round,
obviously synthetic numbers; they exercise the reading and checking code of
fig_measured.py, never the committed results.
"""
from __future__ import annotations

import csv
import getpass
import hashlib
import json
import re
import shutil
import socket
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIG_DIR = ROOT / "docs" / "figures"
sys.path.insert(0, str(FIG_DIR))
sys.path.insert(0, str(ROOT / "syn"))

import matplotlib  # noqa: E402

_SESSION_RC = {k: v for k, v in matplotlib.rcParams.items() if k != "backend"}
import schematic  # noqa: E402  (Agg backend; sets the figure rcParams on import)
import matplotlib.pyplot as plt  # noqa: E402

# Leave the rest of the pytest session's rcParams as they were; the tests
# here draw inside rc_context(schematic.RC) instead (fixture below).
matplotlib.rcParams.update({k: _SESSION_RC[k] for k in schematic.RC})

import check_synth  # noqa: E402
import fig_measured as fm  # noqa: E402
import fig_overview  # noqa: E402
import make_figures  # noqa: E402
from fig_stages import (DATAPATH_BITS, checked_plan, pipe_stage_steps,  # noqa: E402
                        register_bits, stage_plan, unrolled_index)
from layout_check import check_layout  # noqa: E402
from parkfx.config import Config, load_manifest, supported_configs  # noqa: E402

OVERVIEW = [c.name for c in fm.OVERVIEW_CONFIGS]


@pytest.fixture(autouse=True)
def figure_settings():
    with matplotlib.rc_context(schematic.RC):
        yield
# Figures whose content depends only on the RTL contract (not on other tracks' results).
STRUCTURAL = [f for f in make_figures.FIGURES if not f.measured]


# --------------------------------------------------------------------------
# Stage plans, UNROLL indices, register counts
# --------------------------------------------------------------------------

def test_every_supported_configuration_has_a_stage_plan_matching_the_contract():
    """One register load per edge up to Config.latency, and a folded core's
    rot register busy for exactly II edges, for all 1,205 configurations."""
    configs = supported_configs()
    assert len(configs) == 1205
    for cfg in configs:
        offsets = checked_plan(cfg)
        names = [s.name for s in stage_plan(cfg)]
        if cfg.arch in ("pipe", "rpipe"):
            prefix = "P" if cfg.arch == "pipe" else "R"
            assert names[0] == f"{prefix}0" and len(
                [n for n in names if n.startswith(prefix)]) == cfg.rotation_cycles + 2
        if cfg.folded:
            assert offsets["rot"] == list(range(cfg.rotation_cycles + 1))
        assert ("D1" in names) == cfg.has_datapath


@pytest.mark.parametrize("n", range(1, 25))
def test_unrolled_copies_apply_every_micro_rotation_once_in_order(n):
    """DESIGN 9.1: copy j applies c*U + j in cycle c; copies past N-1 pass
    through, only in the last cycle; the pipeline's stages partition 0..N-1."""
    for u in range(1, n + 1):
        cfg = Config("fold", n_iter=n, unroll=u)
        c = cfg.rotation_cycles
        applied = [unrolled_index(k, j, cfg) for k in range(c) for j in range(u)]
        assert [i for i in applied if i is not None] == list(range(n))
        assert all(i is not None for i in applied[:(c - 1) * u])
        steps = pipe_stage_steps(Config("pipe", n_iter=n, unroll=u))
        assert [i for s in steps for i in s] == list(range(n)) and len(steps) == c


def test_unroll_figure_examples():
    f2, f4 = Config.from_name("fold14u2"), Config.from_name("fold14u4")
    assert [unrolled_index(k, 0, f2) for k in range(7)] == [0, 2, 4, 6, 8, 10, 12]
    assert [unrolled_index(k, 1, f2) for k in range(7)] == [1, 3, 5, 7, 9, 11, 13]
    assert [j for j in range(4) if unrolled_index(3, j, f4) is None] == [2, 3]


def test_declared_register_bits_equal_the_synthesis_tracks_hand_count():
    """fig_stages counts declarations by role; syn/check_synth counts the
    DESIGN.md registers and subtracts the bits the RTL leaves out.  The two
    were written independently and must agree on every manifest row.  The
    synthesis count includes the idle u_dp of the rotators (park_core
    instantiates park_datapath for every ARCH); register_bits leaves it out."""
    manifest = json.loads((ROOT / "params" / "manifest.json").read_text())
    rows = manifest["configs"]
    assert len(rows) == 43
    for row in rows:
        cfg = Config.from_name(row["name"])
        idle_dp = 0 if cfg.has_datapath else DATAPATH_BITS
        expected = check_synth.design_md_count(row) - check_synth.rtl_omitted_bits(row)
        assert register_bits(cfg)["total_b"] + idle_dp == expected, row["name"]


def test_register_bits_by_role():
    rfold = register_bits(Config.from_name("rfold14"))
    rpipe = register_bits(Config.from_name("rpipe14"))
    assert rfold["alignment_b"] == rpipe["alignment_b"] == 0
    assert rfold["datapath_b"] == rpipe["datapath_b"] == 0
    assert rpipe["state_b"] == 14 * (25 + 25 + 24) + 2 * 25           # R0..R13 x,y,z; R14 x,y
    for name in ("lut256", "fold14", "pipe14u2", "rpipe14u7"):
        bits = register_bits(Config.from_name(name))
        assert bits["total_b"] == sum(v for k, v in bits.items() if k != "total_b")


# --------------------------------------------------------------------------
# Reading other tracks' results (fixture trees)
# --------------------------------------------------------------------------

def _write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def make_tree(root: Path, *, synth_rtl="current", pnr_rtl="current", tests_rtl="current",
              breakdown_ok=True, observed=None, critical_fail="1.900", mult_area=7000,
              variation=True) -> Path:
    """A repository tree with a two-file RTL and results of round, synthetic
    numbers.  synth_rtl / pnr_rtl / tests_rtl: 'current', 'other' or None (no
    record); observed: {config: (latency, II)} the regression reports instead
    of the designed values; critical_fail: the first failing period that
    critical_paths.csv names (achieved_clock*.csv says 1.900); mult_area: the
    multiplier cone of every datapath core (None: column absent); variation:
    whether variation.csv exists."""
    (root / "rtl").mkdir(parents=True)
    (root / "rtl" / "files.f").write_text("# order\nrtl/a.sv\nrtl/b.sv\n")
    (root / "rtl" / "a.sv").write_text("module a; endmodule\n")
    (root / "rtl" / "b.sv").write_text("module b; endmodule\n")
    rtl = fm.current_rtl(root)

    def record(kind):
        return rtl if kind == "current" else {**rtl, "rtl/a.sv": "0" * 64}

    if synth_rtl:
        _write_csv(root / fm.SYNTH_RTL, [{"campaign": c, "file": f, "sha256": h}
                                         for c in ("sweep", "common", "extension")
                                         for f, h in record(synth_rtl).items()])
    parts = {"lut256": (10000, 2000, 1000, 0, 100), "fold14": (10000, 4000, 0, 0, 100),
             "pipe14": (10000, 20000, 0, 0, 100), "rfold14": (0, 0, 0, 8000, 100),
             "rpipe14": (0, 0, 0, 30000, 100)}
    rows = []
    for name, (dp, eng, rom, rot, rest) in parts.items():
        camp = "extension" if name.startswith("r") else "common"
        total = dp + eng + rom + rot + rest + (0 if breakdown_ok else 50)
        row = {"config": name, "campaign": camp, "period_constraint_ns": "2.000", "met": "yes",
               "hold_coef": "1" if name in ("fold14", "rfold14") else "",
               "reg2reg_worst_slack_ns": "0.010", "in2reg_worst_slack_ns": "0.020",
               "area_total_cell_um2": f"{total:.2f}", "area_datapath_um2": f"{dp:.2f}",
               "area_trig_engine_um2": f"{eng:.2f}", "area_rom_um2": f"{rom:.2f}" if rom else "",
               "area_rotator_um2": f"{rot:.2f}", "area_remainder_um2": f"{rest:.2f}",
               "dc_version": "V-test", "library": "test_library"}
        if mult_area is not None:
            row[fm.MULT_COLUMN] = f"{mult_area:.2f}" if dp else "0.00"
        rows.append(row)
        # The run one ladder step below the achieved period: rotators fail input to register.
        rows.append({**row, "campaign": "extension" if name.startswith("r") else "sweep",
                     "period_constraint_ns": "1.900", "met": "no",
                     "reg2reg_worst_slack_ns": "0.005" if name.startswith("r") else "-0.010",
                     "in2reg_worst_slack_ns": "-0.030" if name.startswith("r") else "0.100"})
    rows.append({**rows[2], "hold_coef": "0", "area_total_cell_um2": "1.00"})   # ablation row
    _write_csv(root / fm.SYNTH_SUMMARY, rows)
    achieved = [{"config": n, "stage": "post-synthesis (test)", "achieved_period_ns": "2.000",
                 "first_fail_below_ns": "1.900"} for n in OVERVIEW]
    _write_csv(root / fm.SYNTH_ACHIEVED, achieved[:3])
    _write_csv(root / fm.SYNTH_ACHIEVED_EXT, achieved[3:])
    critical = []
    for n in OVERVIEW:
        rotator = n.startswith("r")
        for clock, period in (("common", "2.000"), ("achieved", "2.000")):
            achieved_row = clock == "achieved"
            critical.append({
                "config": n, "clock": clock, "period_constraint_ns": period,
                "crit_end": "u_dp/p_xs_reg_30_",   # the zero-slack path: not what is drawn
                "first_fail_below_ns": critical_fail if achieved_row else "",
                "limiting_stage_at_first_fail": (("rot_rotation" if rotator else "mult")
                                                 if achieved_row else ""),
                "limiting_class_at_first_fail": (("in2reg" if rotator else "reg2reg")
                                                  if achieved_row else ""),
                "failing_stages_at_first_fail": (("rot_rotation:-0.030" if rotator else
                                                  "mult:-0.010 dp_sum:-0.002")
                                                 if achieved_row else "")})
    _write_csv(root / fm.SYNTH_CRITICAL, critical)
    if variation:
        _write_csv(root / fm.SYNTH_VARIATION, [
            {"quantity": "area_um2", "set": "test area set", "min": "10000.00",
             "min_config": "fold8", "max": "10539.00", "max_config": "fold10",
             "spread_pct": "5.4", "threshold_pct": "5.4", "sets_threshold": "yes"},
            {"quantity": "area_um2", "set": "narrow set", "min": "10000.00",
             "min_config": "lut64", "max": "10100.00", "max_config": "lut128",
             "spread_pct": "1.0", "threshold_pct": "5.4", "sets_threshold": ""},
            # Rounded spread_pct (5.7) is below the set's own (1.850 / 1.750 - 1) = 5.71 %.
            {"quantity": "period_ns", "set": "test period set", "min": "1.750",
             "min_config": "lut64", "max": "1.850", "max_config": "fold6",
             "spread_pct": "5.7", "threshold_pct": "5.7", "sets_threshold": "yes"}])
    _write_csv(root / fm.PNR_ACHIEVED, [{"campaign": "ladder", "config": n,
                                         "stage": "post-route (test)",
                                         "achieved_period_ns": "2.500"} for n in OVERVIEW[:3]])
    if pnr_rtl:
        (root / fm.PNR_RTL).parent.mkdir(parents=True, exist_ok=True)
        (root / fm.PNR_RTL).write_text(json.dumps(record(pnr_rtl)))
    observed = observed or {}
    _write_csv(root / fm.TESTS_SUMMARY, [
        {"config": n, "latency_expected": c.latency, "ii_expected": c.ii,
         "latency_observed": observed.get(n, (c.latency, c.ii))[0],
         "ii_observed": observed.get(n, (c.latency, c.ii))[1]}
        for n, c in ((n, Config.from_name(n)) for n in OVERVIEW)])
    if tests_rtl:
        sources = {f: h for f, h in record(tests_rtl).items() if f != "rtl/files.f"}
        (root / fm.TESTS_VERSIONS).write_text(json.dumps(
            {"sources_sha256": {**sources, "tb/tb_park_core.sv": "1" * 64}}))
    return root


def test_results_of_this_revision_are_read_exactly(tmp_path):
    m = fm.read_measured(make_tree(tmp_path))
    assert m.notes == ["No post-route clock of rfold14, rpipe14: no row of campaign ladder in "
                       "results/pnr/achieved_clock.csv."]
    assert m.get("fold14", "area_total_cell_um2").value == "14100.00"   # not the HOLD_COEF = 0 row
    assert m.get("rpipe14", "area_rotator_um2").value == "30000.00"
    assert (m.get("rpipe14", "area_total_cell_um2").row
            == "campaign extension, period_constraint_ns 2.000")
    assert {m.get(n, "period_constraint_ns").value for n in OVERVIEW} == {"2.000"}
    assert m.get("pipe14", "achieved_period_ns").value == "2.000"
    assert m.get("pipe14", "limiting_stage_at_first_fail").value == "mult"
    assert m.get("rfold14", "limiting_class_at_first_fail").value == "in2reg"
    assert m.get("rfold14", "limiting_stage_at_first_fail").source == fm.SYNTH_CRITICAL
    assert m.get("fold14", "failing_stages_at_first_fail").value == "mult:-0.010 dp_sum:-0.002"
    assert m.get("lut256", fm.MULT_COLUMN).value == "7000.00"
    assert m.get("rfold14", fm.MULT_COLUMN) is None                      # no u_dp
    assert m.get("lut256", "multiplier_share_pct").value == "53.4"      # 7000 / 13100
    assert m.get("rfold14 / fold14", "area_change_pct").value == "-42.6"  # 8100 / 14100
    assert m.get("rpipe14 / rfold14", "area_change_pct").value == "+271.6"
    assert m.get("-", "variation_area_pct").value == "5.39"
    assert m.get("-", "variation_period_pct").value == "5.71"           # not the rounded 5.7
    spread = next(v for v in m.values if v.quantity == "achieved_period_spread_pct")
    assert spread.value == "0.00" and spread.kind == "derived"
    closest = next(v for v in m.values if v.quantity == "closest_area_difference_pct")
    assert (closest.config, closest.value) == ("pipe14 / rpipe14", "0.00")
    assert m.get("lut256", "postroute_period_ns").value == "2.500"
    assert m.get("rfold14", "postroute_period_ns") is None
    tput = m.get("fold14", "throughput_mtps")
    assert tput.kind == "derived" and float(tput.value) == round(1000 / (2.0 * 15), 1)
    assert m.get("lut256", "throughput_mtps").value == "500.0"
    assert m.get("rpipe14", "latency_observed").value == "16"
    assert m.get("rfold14", "ii_observed").value == "15"
    by_path = {i.path: i for i in m.inputs}
    for rel in fm.INPUT_FILES:
        assert by_path[rel].sha256 == hashlib.sha256((tmp_path / rel).read_bytes()).hexdigest()
    assert by_path[fm.SYNTH_RTL].describes == ("campaign sweep: this revision; campaign common: "
                                               "this revision; campaign extension: this revision")


def test_results_of_another_revision_are_left_out_and_said_so(tmp_path):
    m = fm.read_measured(make_tree(tmp_path, synth_rtl="other", pnr_rtl="other",
                                   tests_rtl="other"))
    assert m.values == []
    assert any("No area of lut256, fold14, pipe14: synthesis campaign common measured another "
               "revision" in n for n in m.notes)
    assert any("No post-route clock of lut256, fold14, pipe14: place-and-route campaign ladder "
               "measured another revision" in n for n in m.notes)
    by_path = {i.path: i for i in m.inputs}
    assert by_path[fm.PNR_ACHIEVED].describes == "campaign ladder: another revision"
    assert by_path[fm.SYNTH_SUMMARY].used_for == "nothing"


def test_unrecorded_rtl_counts_as_unknown_and_tracks_are_judged_separately(tmp_path):
    m = fm.read_measured(make_tree(tmp_path, synth_rtl=None, pnr_rtl="current"))
    assert {v.quantity for v in m.values} == {"postroute_period_ns", "latency_observed",
                                              "ii_observed"}
    assert any("No area of lut256, fold14, pipe14: synthesis campaign common has no RTL record "
               "in results/synth/rtl_sources.csv." == n for n in m.notes)


def test_absent_results_give_a_design_only_overview(tmp_path):
    tree = tmp_path / "repo"
    (tree / "rtl").mkdir(parents=True)
    (tree / "rtl" / "files.f").write_text("rtl/a.sv\n")
    (tree / "rtl" / "a.sv").write_text("module a; endmodule\n")
    m = fm.read_measured(tree)
    assert m.values == []
    assert all(i.sha256 == "" and i.describes == "absent" for i in m.inputs)
    assert "No areas: results/synth/synth_summary.csv is absent." in m.notes


def test_the_regression_counts_only_when_it_simulated_this_revision(tmp_path):
    m = fm.read_measured(make_tree(tmp_path / "a", tests_rtl="other"))
    assert m.get("fold14", "latency_observed") is None
    assert ("No observed latency and II of lut256, fold14, pipe14, rfold14, rpipe14: the RTL "
            "regression measured another revision of the RTL "
            "(results/tests/versions_vcs.json).") in m.notes
    m = fm.read_measured(make_tree(tmp_path / "b", tests_rtl=None))
    assert any("the RTL regression has no RTL record" in n for n in m.notes)


def test_an_observed_latency_other_than_the_design_is_drawn(tmp_path):
    m = fm.read_measured(make_tree(tmp_path, observed={"fold14": (19, 15)}))
    fig = fig_overview.draw_overview(m)
    try:
        assert check_layout(fig) == []
        texts = _texts(fig)
        assert "RTL simulation observed latency 19, II 15" in texts
        assert ("observed them for lut256, pipe14, rfold14, rpipe14 of "
                "lut256, fold14, pipe14, rfold14, rpipe14; a cell says where it observed others"
                ) in " ".join(texts.split())
    finally:
        plt.close(fig)


def test_a_breakdown_that_does_not_add_up_is_not_drawn(tmp_path):
    m = fm.read_measured(make_tree(tmp_path, breakdown_ok=False))
    assert m.get("fold14", "area_total_cell_um2") is not None
    assert m.get("fold14", "area_datapath_um2") is None
    assert any(n.startswith("No area breakdown of lut256") for n in m.notes)


def test_the_clock_limiter_comes_from_critical_paths_only_when_it_matches(tmp_path):
    m = fm.read_measured(make_tree(tmp_path / "a", critical_fail="1.850"))
    assert m.get("pipe14", "limiting_stage_at_first_fail") is None
    assert m.get("pipe14", "first_fail_below_ns").value == "1.900"
    assert any(n.startswith("No clock limiter of lut256, fold14, pipe14, rfold14, rpipe14: no "
                            "achieved row in results/synth/critical_paths.csv at 2.000 ns with "
                            "first failing period 1.900 ns") for n in m.notes)
    tree = make_tree(tmp_path / "b")
    (tree / fm.SYNTH_CRITICAL).unlink()
    m = fm.read_measured(tree)
    assert ("No clock limiter of lut256, fold14, pipe14, rfold14, rpipe14: "
            "results/synth/critical_paths.csv is absent.") in m.notes


@pytest.mark.parametrize("stage, path_class, words", [
    ("mult=lut_rom", "reg2reg=in2reg", "multipliers = θ → ROM read"),
    ("mult=dp_sum", "reg2reg", "multipliers = datapath sums"),
    ("rot_rotation", "in2reg", "inputs → pre → rotation reg."),
    ("rot_rotation", "reg2reg=in2reg", "inputs → pre = rotation chain"),
    ("rotation", "reg2reg", "rotation chain"),
    ("rotation=mult", "reg2reg", "rotation chain = multipliers"),
])
def test_limiter_words(stage, path_class, words):
    assert fig_overview.limiter_words(stage, path_class) == words


def test_every_stage_of_the_synthesis_track_has_words():
    import parse_reports
    assert {key for key, _, _ in parse_reports.STAGES} <= (set(fig_overview.STAGE_WORDS)
                                                          | set(fig_overview.ROTATION_STAGES))


def test_variation_of_another_revision_or_absent_is_left_out(tmp_path):
    m = fm.read_measured(make_tree(tmp_path / "a", variation=False))
    assert m.get("-", "variation_period_pct") is None
    assert any(n.startswith("No synthesis variation: results/synth/variation.csv is absent")
               for n in m.notes)
    tree = make_tree(tmp_path / "b")
    rtl_rows = list(csv.DictReader(open(tree / fm.SYNTH_RTL)))
    for r in rtl_rows:
        if r["campaign"] == "common" and r["file"] == "rtl/a.sv":
            r["sha256"] = "0" * 64
    _write_csv(tree / fm.SYNTH_RTL, rtl_rows)
    m = fm.read_measured(tree)
    assert m.get("-", "variation_area_pct") is None
    assert ("No synthesis variation: results/synth/variation.csv is derived from campaigns "
            "common and sweep. Synthesis campaign common measured another revision of the RTL "
            "(results/synth/rtl_sources.csv).") in m.notes


def test_a_multiplier_area_outside_the_datapath_is_not_drawn(tmp_path):
    m = fm.read_measured(make_tree(tmp_path / "a", mult_area=12000))
    assert m.get("fold14", fm.MULT_COLUMN) is None
    assert m.get("fold14", "multiplier_share_pct") is None
    assert any(n.startswith("No multiplier area of fold14: area_dp_products_um2 12000.00 um^2 "
                            "does not lie within u_dp's 10000.00 um^2") for n in m.notes)
    m = fm.read_measured(make_tree(tmp_path / "b", mult_area=None))
    assert any(n == "No multiplier area of lut256: results/synth/synth_summary.csv has no "
               "area_dp_products_um2." for n in m.notes)
    fig = fig_overview.draw_overview(m)
    try:
        assert check_layout(fig) == []
        assert "multipliers 5" not in _texts(fig)
    finally:
        plt.close(fig)


def test_readme_findings_come_from_the_values(tmp_path):
    tree = make_tree(tmp_path / "repo")
    out = tmp_path / "records"
    out.mkdir()
    m = fm.read_measured(tree)
    fm.write_records(m, out)
    make_figures.write_csv(out / "figures.csv", make_figures.FIGURE_FIELDS,
                           make_figures.figure_rows([f.name for f in make_figures.FIGURES]))
    make_figures.write_csv(out / "register_bits.csv",
                           ("config", "arch") + make_figures.REGISTER_FIELDS,
                           make_figures.register_rows())
    text = make_figures.write_readme(out, m.notes).read_text()
    assert "## What the overview's numbers show" in text
    assert ("-42.6 % folded (rfold14 against fold14) and +0.0 % pipelined (rpipe14 against "
            "pipe14)") in text
    assert "**Not every area difference is resolved.**" in text
    assert "fold14 at 1.900 ns: mult (reg2reg)" in text
    # Without any number, no findings section.
    m = fm.read_measured(make_tree(tmp_path / "other", synth_rtl="other", tests_rtl="other"))
    fm.write_records(m, out)
    assert "## What the overview's numbers show" not in make_figures.write_readme(
        out, m.notes).read_text()


# --------------------------------------------------------------------------
# Drawing, layout, staleness, README, scrubbing
# --------------------------------------------------------------------------

def _texts(fig) -> str:
    return "\n".join(t.get_text() for t in fig.axes[0].texts)


def test_overview_draws_every_measured_number_and_passes_the_layout_check(tmp_path):
    m = fm.read_measured(make_tree(tmp_path))
    fig = fig_overview.draw_overview(m)
    try:
        assert check_layout(fig) == []
        texts = _texts(fig)
        assert "area 14,100 µm² at 2.000 ns (post-synth.)" in texts                # fold14
        assert "clock 2.000 ns post-synthesis" in texts
        assert "fails first at 1.900 ns: inputs → pre → rotation reg." in texts  # rotators
        assert "fails first at 1.900 ns: multipliers" in texts
        assert "17,100 µm²   multipliers 49.6 %" not in texts                   # no such row
        assert "14,100 µm²   multipliers 49.6 %" in texts                       # fold14
        flat = " ".join(texts.split())
        assert ("Rotator instead of CORDIC coefficients + 4 multipliers: −42.6 % folded "
                "(rfold14 against fold14)") in flat
        assert "Pipelined instead of folded (II 15 → 1): +113.5 % CORDIC + multipliers" in flat
        assert "differs by 0.00 %, so not every area difference between them is resolved" in flat
        assert ("a spread of 0.00 %, not larger than the largest spread among runs that should "
                "be equal, 5.71 %") in flat
        assert "clock 2.500 ns post-route" in texts
        assert "33.3 M transforms/s, derived: 1 / (2.000 ns × II 15)" in texts
        assert "Cell area at the common clock constraint 2.000 ns" in texts
        assert "Latency and II: designed" in texts
        assert ("The RTL regression of this revision observed them for all 5 (lut256, fold14, "
                "pipe14, rfold14, rpipe14)") in flat
    finally:
        plt.close(fig)


@pytest.mark.parametrize("variant", ["design-only", "other revision"])
def test_overview_without_numbers_says_why(tmp_path, variant):
    m = None if variant == "design-only" else fm.read_measured(
        make_tree(tmp_path, synth_rtl="other", pnr_rtl="other"))
    fig = fig_overview.draw_overview(m)
    try:
        assert check_layout(fig) == []
        texts = _texts(fig)
        assert "µm²" not in texts and "ns post-route" not in texts
        if m is not None:
            assert texts.count("area, clock: none for this RTL (notes below)") == 5
            assert "another revision" in texts
    finally:
        plt.close(fig)


def test_alignment_and_valid_are_counted_apart_in_every_figure():
    """The register split of register_bits.csv (alignment_b, valid_b) is what the
    pipelined CORDIC, rotator and UNROLL figures print."""
    from fig_cores import draw_pipe_core
    from fig_rotators import draw_rot_pipe_core
    from fig_unroll import draw_unroll
    pipe, pipe2 = register_bits(Config.from_name("pipe14")), register_bits(
        Config.from_name("pipe14u2"))
    for draw, wanted in ((draw_pipe_core, [f"= {pipe['alignment_b']} b",
                                           f"= {pipe['valid_b']} b"]),
                         (draw_rot_pipe_core, [f"{pipe['alignment_b']} b alignment and "
                                               f"{pipe['valid_b']} b valid"]),
                         (draw_unroll, [f"{pipe['alignment_b']} b alignment (q, mode, x, y) + "
                                        f"{pipe['valid_b']} b valid",
                                        f"{pipe2['alignment_b']} b alignment (q, mode, x, y) + "
                                        f"{pipe2['valid_b']} b valid"])):
        fig = draw()
        try:
            flat = " ".join(_texts(fig).split())
            for w in wanted:
                assert w in flat, (draw.__name__, w)
            total = pipe["alignment_b"] + pipe["valid_b"]
            assert f"{total} b" not in flat, draw.__name__          # the old mixed count
        finally:
            plt.close(fig)


def test_rotator_pre_draws_the_bias_inside_the_constant_multiplication():
    """rtl/rot_common.sv rot_scale: v * X0[N] + 2^13 - v[15] in one 41-bit sum,
    then >>> 14; no separate rounding block after a finished product."""
    from fig_rotators import draw_rot_folded_core, draw_rot_pipe_core
    for draw in (draw_rot_folded_core, draw_rot_pipe_core):
        fig = draw()
        try:
            texts = _texts(fig)
            assert "x · X0[N] + 2$^{13}$ − x[15]" in texts and "y · X0[N] + 2$^{13}$ − y[15]" in texts
            assert "41 b, >>> 14 → Q3.22" in texts
            assert "rha(·, 14)" not in texts and "× X0[N]" not in texts.replace("each × X0[N]", "")
        finally:
            plt.close(fig)


def test_structural_figures_pass_the_layout_check_and_are_committed_current(tmp_path):
    """Every figure that depends only on the RTL contract renders without a
    layout problem and byte-identical to its committed SVG; the overview,
    which also reads results/synth and results/pnr, is left to make
    figures-check (a rerun of those tracks makes it stale by design)."""
    for figure in STRUCTURAL:
        fig = figure.draw()
        try:
            assert check_layout(fig) == [], figure.name
            out = tmp_path / f"{figure.name}.svg"
            fig.savefig(out, format="svg", metadata=make_figures.SVG_METADATA)
            assert out.read_bytes() == (FIG_DIR / f"{figure.name}.svg").read_bytes(), figure.name
        finally:
            plt.close(fig)


def test_check_detects_stale_missing_and_orphaned_files(tmp_path, monkeypatch):
    figures = tuple(f for f in make_figures.FIGURES if f.name == "architectures_overview")
    monkeypatch.setattr(make_figures, "FIGURES", figures)
    tree = make_tree(tmp_path / "repo")
    out, good = tmp_path / "figures", tmp_path / "good"
    make_figures.write_all(out, png=False, root=tree)
    shutil.copytree(out, good)
    assert make_figures.check(out, root=tree) == 0

    def restore():
        shutil.rmtree(out)
        shutil.copytree(good, out)

    # The synthesis track's results change: the overview and its records are stale.
    summary = tree / fm.SYNTH_SUMMARY
    original = summary.read_text()
    summary.write_text(original.replace("14100.00", "14200.00"))
    assert make_figures.check(out, root=tree) == 1
    summary.write_text(original)
    (out / "README.md").write_text((out / "README.md").read_text() + "edited by hand\n")
    assert make_figures.check(out, root=tree) == 1
    restore()
    (out / "architectures_overview.svg").unlink()
    assert make_figures.check(out, root=tree) == 1
    restore()
    (out / "old_figure.svg").write_text("<svg/>")
    assert make_figures.check(out, root=tree) == 1


def _readme_table(text: str, header_start: str) -> list[list[str]]:
    lines = text.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith(header_start))
    rows = []
    for ln in lines[start + 2:]:
        if not ln.startswith("|"):
            break
        rows.append([c.strip() for c in ln.strip("|").split("|")])
    return rows


def test_committed_readme_tables_are_the_csv_files():
    readme = (FIG_DIR / "README.md").read_text()
    with open(FIG_DIR / "register_bits.csv", newline="") as f:
        bits = list(csv.DictReader(f))
    table = _readme_table(readme, "| Configuration | state |")
    assert table == [[r["config"], r["state_b"], r["result_b"], r["alignment_b"], r["control_b"],
                      r["valid_b"], r["datapath_b"], r["total_b"]] for r in bits]
    with open(FIG_DIR / "overview_inputs.csv", newline="") as f:
        inputs = list(csv.DictReader(f))
    table = _readme_table(readme, "| File | SHA-256")
    assert [(r[0].strip("`"), r[1]) for r in table] == [(i["file"], i["sha256"][:16] or "-")
                                                        for i in inputs]
    with open(FIG_DIR / "figures.csv", newline="") as f:
        names = [r["figure"] for r in csv.DictReader(f)]
    assert names == [f.name for f in make_figures.FIGURES]
    assert [r[0].strip("`") for r in _readme_table(readme, "| Figure |")] == names


def test_generated_text_names_no_site_path_host_or_user(tmp_path):
    tree = make_tree(tmp_path / "repo")
    out = tmp_path / "records"
    out.mkdir()
    m = fm.read_measured(tree)
    fm.write_records(m, out)
    make_figures.write_csv(out / "figures.csv", make_figures.FIGURE_FIELDS,
                           make_figures.figure_rows([f.name for f in make_figures.FIGURES]))
    make_figures.write_csv(out / "register_bits.csv",
                           ("config", "arch") + make_figures.REGISTER_FIELDS,
                           make_figures.register_rows())
    make_figures.write_readme(out, m.notes)
    host, user = socket.gethostname().split(".")[0], getpass.getuser()
    identity = re.compile(rf"(\b{re.escape(host)}\b|\b{re.escape(user)}\b|/ibmnas|/home/|/tmp/|"
                          rf"{re.escape(str(ROOT))}|{re.escape(str(tmp_path))})")
    for path in [*out.iterdir(), *(FIG_DIR / n for n in ("README.md", "figures.csv",
                                                       "register_bits.csv", "overview_inputs.csv",
                                                       "overview_values.csv"))]:
        match = identity.search(path.read_text())
        assert match is None, f"{path.name} names {match.group(0)!r}"


def test_manifest_holds_the_drawn_configurations():
    names = {e.config.name for e in load_manifest()}
    assert set(OVERVIEW) | {"fold14u2", "pipe14u2"} <= names
