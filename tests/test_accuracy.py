"""Tests of the accuracy experiment (experiments/accuracy*.py).

    source env.sh && python -m pytest tests/test_accuracy.py

Everything except ``test_rtl_accuracy_*`` runs on the models alone, in a few
seconds.  The bound tests pin the recomputed predictions to the tables of
docs/related_work.md section 3 at their printed precision; the model tests
check that the integer model (bit-exact with the RTL) lands inside them.
"""
from __future__ import annotations

import math
import types
from pathlib import Path

import numpy as np
import pytest

from parkfx import DEFAULTS, Config, load_manifest, park_int_vec
from parkfx.fixed import PHASE_CODES

from experiments import accuracy
from experiments.accuracy_bounds import (E_OUT, cordic_bounds, cordic_converges, lut_bounds,
                                         predicted_bounds)
from experiments.accuracy_compare import prediction_row, window_position
from experiments.accuracy_cost import (common_clock, lowest_cost_rows, synthesis_variation_pct)
from experiments.accuracy_diagnosis import decompose, decomposition_row, dominance, effective_angle
from experiments.accuracy_files import (read_axis_archive, read_csv, write_axis_archive,
                                        write_csv)
from experiments.accuracy_metrics import (SetResult, concatenate, error_row, peak_and_rmse,
                                          required_clips, saturation_row, worst_case)
from experiments.accuracy_plots import color, panels, precision
from experiments.accuracy_readme import short, table
from experiments.accuracy_stimulus import (AXIS_VECTORS, CODE_MAX, CODE_MIN, DISK_VECTORS, ONE,
                                           Stimulus, axis_sweep, saturation_set, unit_disk)

ROOT = Path(__file__).resolve().parents[1]
CONFIGS = [entry.config for entry in load_manifest()]
SEED = accuracy.manifest()["seeds"]["unit_disk"]
TARGET = accuracy.manifest()["accuracy_target_pu"]

# docs/related_work.md section 3: (UB, LB) as printed; None = "none".
CORDIC_TABLE = {6: (3.128e-2, 2.204e-2), 8: (7.857e-3, 5.484e-3), 10: (1.998e-3, 1.341e-3),
                12: (5.346e-4, 3.045e-4), 14: (1.690e-4, 4.51e-5), 16: (7.848e-5, None)}
LUT_TABLE = {6: (2.4489e-2, 2.4445e-2), 7: (1.2217e-2, 1.2176e-2), 8: (6.0813e-3, 6.0400e-3),
             9: (3.0134e-3, 2.9721e-3), 10: (1.4794e-3, 1.4381e-3)}


def model_result(cfg: Config, stim: Stimulus, role: str = "test") -> SetResult:
    """A SetResult whose outputs come from the integer model (bit-exact with the RTL)."""
    u, v = park_int_vec(cfg, stim.mode, stim.theta, stim.x, stim.y)[:2]
    return SetResult(cfg, role, stim, u, v, 0, 0, (cfg.latency,), (cfg.ii,))


def printed(value: float, reference: float) -> bool:
    """``value`` equals ``reference`` to the significant digits ``reference`` was printed with."""
    digits = len(f"{reference:.4e}".split("e")[0].rstrip("0").replace(".", "")) - 1
    return f"{value:.{digits}e}" == f"{reference:.{digits}e}"


def small(stim: Stimulus, step: int) -> Stimulus:
    return Stimulus(stim.name, *(getattr(stim, f)[::step] for f in ("mode", "theta", "x", "y")))


# --------------------------------------------------------------------------
# Stimulus
# --------------------------------------------------------------------------

def test_axis_sweep_covers_every_phase_with_the_four_unit_axis_transactions():
    stim = axis_sweep()
    assert len(stim) == PHASE_CODES * len(AXIS_VECTORS)
    rows = np.stack([stim.mode, stim.x, stim.y], axis=1).reshape(PHASE_CODES, -1, 3)
    assert (rows == np.array(AXIS_VECTORS)).all()
    assert (stim.theta.reshape(PHASE_CODES, -1) == np.arange(PHASE_CODES)[:, None]).all()
    assert np.all(stim.norm_pu() == 1.0)


def test_unit_disk_is_seeded_inside_the_disk_and_runs_each_vector_in_both_modes():
    stim = unit_disk(SEED)
    assert len(stim) == 2 * DISK_VECTORS
    assert np.all(stim.x * stim.x + stim.y * stim.y <= ONE * ONE)
    assert (stim.mode == np.tile([0, 1], DISK_VECTORS)).all()
    for field in ("theta", "x", "y"):
        pairs = getattr(stim, field).reshape(-1, 2)
        assert (pairs[:, 0] == pairs[:, 1]).all()
    again = unit_disk(SEED)
    assert all(np.array_equal(getattr(stim, f), getattr(again, f)) for f in ("theta", "x", "y"))
    assert not np.array_equal(unit_disk(SEED + 1).x, stim.x)
    assert stim.norm_pu().max() > 0.999            # reaches the edge of the disk


def test_saturation_set_holds_only_vectors_of_norm_above_one_within_the_code_range():
    stim = saturation_set()
    assert np.all(stim.norm_pu() > 1.0)
    assert stim.x.min() == CODE_MIN and stim.x.max() == CODE_MAX
    assert set(stim.mode.tolist()) == {0, 1}


# --------------------------------------------------------------------------
# Predicted bounds (docs/related_work.md section 3)
# --------------------------------------------------------------------------

@pytest.mark.parametrize("n_iter", sorted(CORDIC_TABLE))
def test_cordic_bounds_reproduce_the_related_work_table(n_iter):
    ub, lb = CORDIC_TABLE[n_iter]
    bounds = cordic_bounds(n_iter)
    assert printed(bounds.ub, ub)
    assert (bounds.lb == 0) if lb is None else printed(bounds.lb, lb)


@pytest.mark.parametrize("lut_bits", sorted(LUT_TABLE))
def test_lut_bounds_reproduce_the_related_work_table(lut_bits):
    ub, lb = LUT_TABLE[lut_bits]
    bounds = lut_bounds(lut_bits)
    assert printed(bounds.ub, ub) and printed(bounds.lb, lb)


def test_cordic_bounds_at_n7_match_the_text_and_need_convergence():
    bounds = cordic_bounds(7)
    assert printed(bounds.lb, 1.101e-2) and printed(bounds.ub, 1.567e-2)
    assert cordic_converges(6) and not cordic_converges(3)
    assert cordic_bounds(3) is None


def test_predicted_verdicts_and_unknown_architectures():
    verdicts = {cfg.name: predicted_bounds(cfg).verdict(TARGET) for cfg in CONFIGS}
    assert verdicts["lut128"] == "fail" and verdicts["lut256"] == "pass"
    assert verdicts["fold6"] == "fail" and verdicts["pipe8"] == "pass"
    assert predicted_bounds(types.SimpleNamespace(arch="new_engine")) is None


@pytest.mark.parametrize("cfg", CONFIGS, ids=str)
def test_integer_model_axis_sweep_peak_lies_inside_the_predicted_bounds(cfg):
    result = model_result(cfg, axis_sweep())
    peak = float(error_row(result, TARGET)["peak_abs_err_pu"])
    row = prediction_row(cfg, "test", {"axis_sweep": peak, "unit_disk": 0.0, "combined": peak},
                         TARGET)
    assert row["axis_peak_within_lb_ub"] == "yes", row
    assert row["verdict_agrees"] == "yes"


# --------------------------------------------------------------------------
# Metrics
# --------------------------------------------------------------------------

def test_peak_rmse_and_worst_case_pick_the_first_largest_component():
    eu = np.array([0.1, -0.3, 0.3])
    ev = np.array([0.0, 0.2, -0.3])
    peak, rmse = peak_and_rmse(eu, ev)
    assert peak == 0.3
    assert math.isclose(rmse, math.sqrt((0.01 + 0.09 + 0.09 + 0.04 + 0.09) / 6))
    assert worst_case(eu, ev) == (1, "u")
    assert worst_case(np.zeros(2), np.array([0.0, -1.0])) == (1, "v")


def test_error_row_reports_the_worst_input_and_the_verdict():
    cfg = Config.from_name("lut64")
    stim = Stimulus("t", *(np.array(a) for a in ([0, 0], [255, 0], [ONE, ONE], [0, 0])))
    row = error_row(model_result(cfg, stim), TARGET)
    assert row["worst_theta_code"] == 255 and row["worst_component"] == "v"
    assert math.isclose(float(row["peak_abs_err_pu"]), lut_bounds(6).lb, rel_tol=1e-12)
    assert row["meets_target"] == "fail" and row["clipped_components"] == 0
    assert row["latency_contract"] == cfg.latency and row["ii_contract"] == cfg.ii


def test_concatenate_merges_sets_and_scoreboard_counts():
    cfg = Config.from_name("fold8")
    a = model_result(cfg, small(axis_sweep(), 4096))
    b = SetResult(cfg, "test", a.stimulus, a.u, a.v, 2, 1, (12, 13), (9,))
    both = concatenate("combined", [a, b])
    assert len(both.stimulus) == 2 * len(a.stimulus) and both.stimulus.name == "combined"
    assert (both.mismatches, both.latency_errors) == (2, 1)
    assert both.latencies == (12, 13)


def test_required_clips_rounds_half_away_from_zero_like_the_datapath():
    lsb = 1 / ONE
    values = np.array([2.0, 2.0 - 1.5 * lsb, 2.0 - 0.5 * lsb, -2.0, -2.0 - 0.5 * lsb])
    assert required_clips(values).tolist() == [True, False, True, False, True]


def test_saturation_row_separates_expected_and_coefficient_induced_clips():
    cfg = Config.from_name("lut256")
    # Inverse Park at 180 degrees: both outputs are exactly +2.0, one code past the range.
    stim = Stimulus("saturation", *(np.array([a]) for a in (1, 2 * PHASE_CODES // 4, CODE_MIN, CODE_MIN)))
    row = saturation_row(model_result(cfg, stim), predicted_bounds(cfg))
    assert row["clipped_components"] == 2 and row["clipped_and_required"] == 2
    assert row["clipped_not_required"] == 0 and row["required_not_clipped"] == 0
    assert row["peak_abs_err_unclipped_pu"] == ""
    assert float(row["peak_clip_depth_pu"]) == pytest.approx(1 / ONE)


def test_saturation_set_on_the_model_stays_within_the_norm_scaled_bound():
    for cfg in DEFAULTS:
        row = saturation_row(model_result(cfg, saturation_set()), predicted_bounds(cfg))
        assert row["unclipped_over_norm_scaled_ub"] == 0
        assert row["clipped_and_required"] > 0


# --------------------------------------------------------------------------
# Diagnosis
# --------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["lut256", "fold14"])
def test_decomposition_terms_add_up_and_output_rounding_is_at_most_half_an_lsb(name):
    cfg = Config.from_name(name)
    stim = small(axis_sweep(), 7)
    result = model_result(cfg, stim)
    terms = decompose(cfg, stim, result.u, result.v)
    assert np.max(np.abs(terms["total"] - terms["phase"] - terms["word"] - terms["output"])) < 1e-15
    assert np.max(np.abs(terms["output"])) <= E_OUT * (1 + 1e-12)
    row = decomposition_row(cfg, "test", stim, result.u, result.v)
    assert row["dominant_term"] == "phase"


def test_lut_effective_angle_is_the_phase_truncated_to_the_rom_grid():
    cfg = Config.from_name("lut256")              # 6 phase bits dropped
    angle = effective_angle(cfg, np.array([0, 63, 64, 16383 + 16384]))
    codes = angle * PHASE_CODES / (2 * math.pi)
    assert np.allclose(codes, [0, 0, 64, 32704])


def test_dominance_lists_comparable_terms():
    assert dominance({"phase": 5.0, "word": 1.0, "output": 2.0}) == ["phase"]
    assert dominance({"phase": 3.1, "word": 0.9, "output": 3.0}) == ["phase", "output"]


# --------------------------------------------------------------------------
# Comparison, cost join, files, presentation helpers
# --------------------------------------------------------------------------

def test_prediction_row_flags_a_peak_outside_its_window():
    cfg = Config.from_name("lut256")
    bounds = lut_bounds(8)
    below = prediction_row(cfg, "t", {"axis_sweep": bounds.lb * 0.99, "unit_disk": 0.0,
                                      "combined": bounds.lb}, TARGET)
    above = prediction_row(cfg, "t", {"axis_sweep": bounds.ub, "unit_disk": bounds.ub * 1.01,
                                      "combined": bounds.ub * 1.01}, TARGET)
    assert below["axis_peak_within_lb_ub"] == "no"
    assert above["axis_peak_within_lb_ub"] == "yes" and above["disk_peak_at_most_ub"] == "no"
    assert window_position(bounds.lb * (1 - 1e-15), bounds) == "0.000"


def _cost(config: str, area: float, qualifies: str) -> dict:
    cfg = Config.from_name(config)
    return {"config": config, "arch": cfg.arch, "area_total_cell_um2": f"{area:.2f}",
            "qualifies": qualifies, "measured_peak_pu": "1e-3", "latency_cycles": cfg.latency,
            "ii_cycles": cfg.ii, "common_period_ns": "1.900"}


def test_lowest_cost_rows_pick_the_cheapest_qualifying_point_per_family():
    rows = [_cost("lut64", 100, "no"), _cost("lut256", 120, "yes"), _cost("lut512", 150, "yes"),
            _cost("fold8", 130, "yes"), _cost("fold14", 131, "yes")]
    lut, fold = lowest_cost_rows(rows, variation_pct=2.6)
    assert lut["cheapest_qualifying"] == "lut256" and lut["margin_exceeds_variation"] == "yes"
    assert lut["non_qualifying"] == "lut64" and lut["area_vs_cheapest_family_pct"] == "0.0"
    assert fold["cheapest_qualifying"] == "fold8" and fold["margin_exceeds_variation"] == "no"
    assert fold["area_vs_cheapest_family_pct"] == "8.3"


def test_common_clock_reads_the_committed_synthesis_campaign():
    period, rows = common_clock(ROOT / "results" / "synth")
    assert float(period) > 0
    assert {cfg.name for cfg in CONFIGS} <= set(rows)
    assert 0 < synthesis_variation_pct(rows) < 10


def test_axis_archive_round_trips_and_is_byte_identical(tmp_path):
    rng = np.random.default_rng(1)
    codes = {"lut256": rng.integers(-ONE, ONE + 1, (4, 2, 64)),
             "fold14": rng.integers(CODE_MIN, CODE_MAX + 1, (4, 2, 64))}
    first, second = tmp_path / "a.npz", tmp_path / "b.npz"
    write_axis_archive(first, codes, AXIS_VECTORS)
    write_axis_archive(second, codes, AXIS_VECTORS)
    assert first.read_bytes() == second.read_bytes()
    vectors, back = read_axis_archive(first)
    assert vectors == list(AXIS_VECTORS)
    assert list(back) == ["lut256", "fold14"]
    assert all(np.array_equal(back[k], codes[k]) for k in codes)


def test_csv_round_trip_keeps_column_order_and_blanks(tmp_path):
    path = tmp_path / "t.csv"
    write_csv(path, [{"b": 2, "a": "x"}, {"a": "y"}], ["a", "b"])
    assert path.read_text().splitlines()[0] == "a,b"
    assert read_csv(path) == [{"a": "x", "b": "2"}, {"a": "y", "b": ""}]


def test_presentation_helpers():
    assert precision(Config.from_name("lut256")) == 256 and precision(Config.from_name("pipe8")) == 8
    keys = [key for key, _ in panels(CONFIGS)]
    assert keys == ["lut", "cordic"]
    assert len({color(a) for a in ("lut", "fold", "pipe")}) == 3
    assert short("6.068706011234e-03") == "6.069e-03" and short("none") == "none"
    assert table([{"a": 1}], [("A", lambda r: r["a"])]) == "| A |\n|---|\n| 1 |"


def test_selected_configs_follow_the_manifest_or_the_names_given():
    assert [c.name for c, _ in accuracy.selected_configs(None)] == [c.name for c in CONFIGS]
    assert accuracy.selected_configs(["fold20", "lut256"]) == [
        (Config.from_name("fold20"), "explicit"), (Config.from_name("lut256"), "default")]
    assert accuracy.measurement_command(None, "vcs") == "python -m experiments.accuracy run"


# --------------------------------------------------------------------------
# On the RTL
# --------------------------------------------------------------------------

def rtl_subset(cfg: Config, sim: str) -> list[SetResult]:
    """A thinned axis sweep and the first unit-disk vectors, through the real harness."""
    sets = [small(axis_sweep(), 61), small(unit_disk(SEED), 16)]
    return [accuracy.simulate(cfg, "test", stim, sim) for stim in sets]


SIM_JOBS = {"rtl_results": rtl_subset}


@pytest.fixture
def rtl_results(sim_jobs, cfg, sim):
    return sim_jobs.get("rtl_results", cfg, sim)


@pytest.mark.rtl
@pytest.mark.parametrize("cfg", DEFAULTS, ids=str)
def test_rtl_accuracy_runs_match_the_oracle_and_stay_inside_the_bounds(rtl_results, cfg, sim):
    bounds = predicted_bounds(cfg)
    for result in rtl_results:
        assert result.mismatches == 0 and result.latency_errors == 0
        assert result.latencies == (cfg.latency,) and result.intervals == (cfg.ii,)
        model = model_result(cfg, result.stimulus)
        assert np.array_equal(result.u, model.u) and np.array_equal(result.v, model.v)
        row = error_row(result, TARGET)
        assert float(row["peak_abs_err_pu"]) <= bounds.ub
        assert row["clipped_components"] == 0 and row["meets_target"] == "pass"
