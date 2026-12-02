"""Tests of the accuracy experiment (experiments/accuracy*.py).

    source env.sh && python -m pytest tests/test_accuracy.py

Everything except ``test_rtl_*`` runs on the models alone, in well under a
minute.  The rotator derivation, the schedule variants, the word-length model
study and the synthesis provenance have their own module,
tests/test_accuracy_extensions.py.  The bound tests pin the recomputed predictions to the tables of
docs/related_work.md section 3 at their printed precision; the model tests
check that the integer model (bit-exact with the RTL) lands inside them.
"""
from __future__ import annotations

import csv
import math
import re
import shutil
import types
from pathlib import Path

import numpy as np
import pytest

import parkfx.config
from parkfx import DEFAULTS, Config, load_manifest, park_int_vec
from parkfx.fixed import PHASE_CODES

from experiments import accuracy
from experiments.accuracy_aimed import aimed_set, computed_bound, describe_aimed
from experiments.accuracy_bounds import (E_OUT, cordic_bounds, cordic_converges, lut_bounds,
                                         predicted_bounds)
from experiments.accuracy_compare import prediction_row, window_position
from experiments.accuracy_cost import (common_clock, family_trend,
                                       lowest_cost_rows)
from experiments.accuracy_diagnosis import decompose, decomposition_row, dominance, effective_angle
from experiments.accuracy_files import (read_axis_archive, read_csv, write_axis_archive,
                                        write_csv)
from experiments.accuracy_metrics import (SetResult, concatenate, config_fields, error_row,
                                          peak_and_rmse, precision, required_clips,
                                          saturation_row, worst_case)
from experiments.accuracy_plots import (bounds_series, color, cost_error_range, error_limits,
                                        finite_runs, panel_title, panels, representatives,
                                        window_visible)
from experiments.accuracy_schedule import HOLD_COEF
from experiments.accuracy_readme import (finding_cost, finding_verdicts, short, table, twins)
from experiments.accuracy_stimulus import (AXIS_VECTORS, CODE_MAX, CODE_MIN, DISK_VECTORS, ONE,
                                           Stimulus, axis_sweep, describe, saturation_set,
                                           unit_disk)

ROOT = Path(__file__).resolve().parents[1]
SYNTH = ROOT / "results" / "synth"
# The manifest rows this track measures (experiments.accuracy.unsupported_reason).
CONFIGS = [cfg for cfg, _ in accuracy.selected_configs(None)]
BASELINE = [cfg for cfg in CONFIGS if cfg.has_datapath]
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


def peaks_of(cfg: Config, sets: list[Stimulus]) -> dict[str, float]:
    """Peak per set name and of their union (``combined``), from the integer model."""
    parts = [model_result(cfg, s) for s in sets]
    rows = [error_row(r, TARGET) for r in [*parts, concatenate("combined", parts)]]
    return {r["stimulus_set"]: float(r["peak_abs_err_pu"]) for r in rows}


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
    assert verdicts["rfold8"] == "pass" and verdicts["rpipe16"] == "pass"
    assert predicted_bounds(types.SimpleNamespace(arch="new_engine")) is None


@pytest.mark.parametrize("cfg", CONFIGS, ids=str)
def test_integer_model_axis_sweep_peak_lies_inside_the_predicted_bounds(cfg):
    result = model_result(cfg, axis_sweep())
    peak = float(error_row(result, TARGET)["peak_abs_err_pu"])
    row = prediction_row(cfg, "test", {"axis_sweep": peak, "unit_disk": 0.0, "aimed": 0.0,
                                       "combined": peak}, TARGET, computed_bound(cfg))
    assert row["axis_peak_within_lb_ub"] == "yes", row
    assert row["verdict_agrees"] == "yes"


@pytest.mark.parametrize("cfg", CONFIGS, ids=str)
def test_computed_bound_lies_below_the_derived_upper_bound(cfg):
    assert E_OUT < computed_bound(cfg) <= predicted_bounds(cfg).ub


# --------------------------------------------------------------------------
# Metrics
# --------------------------------------------------------------------------

def test_peak_rmse_and_worst_case_pick_the_first_largest_component():
    eu = np.array([0.1, -0.3, 0.3])
    ev = np.array([0.0, 0.2, -0.3])
    peak, rmse = peak_and_rmse(eu, ev)
    assert peak == 0.3
    assert math.isclose(rmse, math.sqrt((0.01 + 0.09 + 0.09 + 0.04 + 0.09) / 6))
    assert worst_case(eu, ev) == (1, "u", 3)
    assert worst_case(np.zeros(2), np.array([0.0, -1.0])) == (1, "v", 1)


def test_worst_case_ignores_float_noise_between_exact_ties():
    # The later value is larger by float noise only: the first transaction stays the worst.
    eu = np.array([0.0, 0.0, 0.0])
    ev = np.array([0.1, 0.25, 0.25 * (1 + 4e-16)])
    assert worst_case(eu, ev) == (1, "v", 2)


def test_lut_axis_sweep_worst_case_is_the_first_of_its_symmetric_ties():
    row = error_row(model_result(Config.from_name("lut256"), axis_sweep()), TARGET)
    assert row["worst_theta_code"] == 16383 and row["worst_ties"] == 16


def test_error_row_reports_the_worst_input_and_the_verdict():
    cfg = Config.from_name("lut64")
    stim = Stimulus("t", *(np.array(a) for a in ([0, 0], [255, 0], [ONE, ONE], [0, 0])))
    row = error_row(model_result(cfg, stim), TARGET)
    assert row["worst_theta_code"] == 255 and row["worst_component"] == "v"
    assert math.isclose(float(row["peak_abs_err_pu"]), lut_bounds(6).lb, rel_tol=1e-12)
    assert row["meets_target"] == "fail" and row["clipped_components"] == 0
    assert row["latency_contract"] == cfg.latency and row["ii_contract"] == cfg.ii
    assert row["worst_stimulus_set"] == "t" and row["rmse_pu"]


def test_error_row_of_a_union_names_the_worst_set_and_leaves_rmse_blank():
    cfg = Config.from_name("fold8")
    a = model_result(cfg, small(axis_sweep(), 4096))
    b = model_result(cfg, Stimulus("b", *(np.array(v) for v in ([0], [481], [ONE], [0]))))
    row = error_row(concatenate("combined", [a, b]), TARGET)
    assert row["worst_stimulus_set"] == "b" and row["rmse_pu"] == ""


def test_config_fields_blank_the_precision_define_the_architecture_ignores():
    lut, fold = Config.from_name("lut1024"), Config.from_name("fold16")
    assert config_fields(lut, "r") == {"config": "lut1024", "arch": "lut", "role": "r",
                                             "ARCH": 0, "LUT_BITS": 10, "N_ITER": ""}
    assert config_fields(fold, "r")["LUT_BITS"] == "" and config_fields(fold, "r")["N_ITER"] == 16


def test_concatenate_merges_sets_and_scoreboard_counts():
    cfg = Config.from_name("fold8")
    a = model_result(cfg, small(axis_sweep(), 4096))
    b = SetResult(cfg, "test", a.stimulus, a.u, a.v, 2, 1, (12, 13), (9,))
    both = concatenate("combined", [a, b])
    assert len(both.stimulus) == 2 * len(a.stimulus) and both.stimulus.name == "combined"
    assert (both.mismatches, both.latency_errors) == (2, 1)
    assert both.latencies == (12, 13)
    assert both.parts == (("axis_sweep", 64), ("axis_sweep", 64))


# --------------------------------------------------------------------------
# Aimed set
# --------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["lut256", "fold16"])
def test_aimed_set_finds_the_worst_inputs_of_norm_at_most_one(name):
    cfg = Config.from_name(name)
    aimed = aimed_set(cfg)
    assert len(aimed) == 4 * PHASE_CODES and np.all(aimed.x ** 2 + aimed.y ** 2 <= ONE * ONE)
    assert np.array_equal(aimed.theta, np.repeat(np.arange(PHASE_CODES), 4))
    peaks = peaks_of(cfg, [axis_sweep(), unit_disk(SEED), aimed])
    bound = computed_bound(cfg)
    assert peaks["aimed"] > max(peaks["axis_sweep"], peaks["unit_disk"])
    assert bound - 0.2 * E_OUT < peaks["combined"] == peaks["aimed"] <= bound


def test_aimed_set_is_described_for_the_record():
    assert "16 radii" in describe_aimed() and str(4 * PHASE_CODES) in describe_aimed()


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
    at_worst = sum(float(row[f"{t}_term_at_worst_pu"]) for t in ("phase", "word", "output"))
    assert math.isclose(at_worst, float(row["worst_err_pu"]), rel_tol=1e-9)
    assert abs(float(row["worst_err_pu"])) == float(row["measured_peak_pu"])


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

def _peaks(axis: float, other: float) -> dict[str, float]:
    return {"axis_sweep": axis, "unit_disk": other, "aimed": other, "combined": max(axis, other)}


def test_prediction_row_flags_a_peak_outside_its_window():
    cfg = Config.from_name("lut256")
    bounds = lut_bounds(8)
    below = prediction_row(cfg, "t", _peaks(bounds.lb * 0.99, bounds.lb), TARGET, bounds.ub)
    above = prediction_row(cfg, "t", _peaks(bounds.ub, bounds.ub * 1.01), TARGET, bounds.ub)
    assert below["axis_peak_within_lb_ub"] == "no"
    assert above["axis_peak_within_lb_ub"] == "yes" and above["combined_peak_at_most_ub"] == "no"
    assert above["combined_peak_at_most_computed_bound"] == "no"
    assert window_position(bounds.lb * (1 - 1e-15), bounds) == "0.000"


def test_prediction_row_tests_the_lower_edge_claim_only_where_it_is_made():
    lut, fold = Config.from_name("lut256"), Config.from_name("fold8")
    bounds = lut_bounds(8)
    at = prediction_row(lut, "t", _peaks(bounds.lb, 0.0), TARGET, bounds.ub)
    off = prediction_row(lut, "t", _peaks(bounds.lb + 0.5 * (bounds.ub - bounds.lb), 0.0),
                         TARGET, bounds.ub)
    cordic = prediction_row(fold, "t", _peaks(7.8e-3, 0.0), TARGET, 7.9e-3)
    assert (at["axis_peak_at_lb_edge"], off["axis_peak_at_lb_edge"]) == ("yes", "no")
    assert cordic["lb_edge_predicted"] == "no" and cordic["axis_peak_at_lb_edge"] == ""


def test_computed_bound_verdict_covers_untested_inputs_only_below_the_target():
    cfg = Config.from_name("fold8")
    assert prediction_row(cfg, "t", _peaks(5e-3, 0.0), TARGET, 9e-3)["computed_bound_verdict"] \
        == "pass"
    assert prediction_row(cfg, "t", _peaks(5e-3, 0.0), TARGET, 2e-2)["computed_bound_verdict"] \
        == "undecided"
    assert prediction_row(cfg, "t", _peaks(3e-2, 0.0), TARGET, 4e-2)["computed_bound_verdict"] \
        == "fail"


def _cost(config: str, area: float | None, qualifies: str) -> dict:
    cfg = Config.from_name(config)
    row = {"config": config, "arch": cfg.arch, "qualifies": qualifies, "measured_peak_pu": "1e-3",
           "latency_contract": cfg.latency, "ii_contract": cfg.ii, "common_period_ns": "1.900"}
    return row if area is None else {**row, "area_total_cell_um2": f"{area:.2f}"}


def _synth(areas: dict[str, float]) -> dict:
    """Synthesis rows: total areas."""
    return {name: {"arch": Config.from_name(name).arch, "area_total_cell_um2": f"{a:.2f}"}
            for name, a in areas.items()}


# An area tie of 3.5 %: the record accuracy_synth.area_variation makes of variation.csv.
TIE = {"threshold_pct": 3.5, "set": "u_dp at a clock constraint of 5.000 ns", "members": 22,
       "min": "100.00", "min_config": "a", "max": "103.50", "max_config": "b"}


def test_lowest_cost_rows_compare_the_margin_with_the_area_tie():
    areas = {"lut64": 100, "lut256": 120, "lut512": 150, "lut1024": 210,
             "fold6": 133, "fold8": 130, "fold10": 129, "fold14": 136}
    rows = [_cost(n, a, "no" if n in ("lut64", "fold6") else "yes") for n, a in areas.items()]
    lut, fold = lowest_cost_rows(rows, _synth(areas), TIE)
    assert lut["cheapest_qualifying"] == "lut256" and lut["margin_to_runner_up_um2"] == "30.00"
    assert lut["margin_exceeds_synth_area_tie"] == "yes" and lut["cheapest_resolved"] == "yes"
    assert lut["non_qualifying"] == "lut64" and lut["area_vs_cheapest_family_pct"] == "0.0"
    assert lut["synth_area_tie_pct"] == "3.5" and lut["family_area_tracks_precision"] == "yes"
    # fold10 is 1 um^2 (0.8 %) cheaper than fold8: within the tie, and fold area has no trend in N.
    assert fold["cheapest_qualifying"] == "fold10" and fold["runner_up"] == "fold8"
    assert fold["margin_exceeds_synth_area_tie"] == "no" and fold["cheapest_resolved"] == "no"
    assert fold["family_area_tracks_precision"] == "no"


def test_a_margin_above_the_tie_is_resolved_whether_or_not_area_tracks_precision():
    """One tie rule for every report (docs/DESIGN.md 8): the family trend is
    reported beside the verdict, not as a second criterion."""
    areas = {"fold6": 140, "fold8": 120, "fold10": 150, "fold12": 125}
    rows = [_cost(n, a, "yes") for n, a in areas.items()]
    (fold,) = lowest_cost_rows(rows, _synth(areas), TIE)
    assert fold["margin_exceeds_synth_area_tie"] == "yes"
    assert fold["family_area_tracks_precision"] == "no" and fold["cheapest_resolved"] == "yes"


def test_without_a_tie_threshold_no_family_is_resolved():
    areas = {"lut64": 100, "lut256": 120, "lut512": 150}
    (lut,) = lowest_cost_rows([_cost(n, a, "yes") for n, a in areas.items()], _synth(areas))
    assert lut["margin_exceeds_synth_area_tie"] == "no noise estimate" and lut["cheapest_resolved"] == "no"


def test_lowest_cost_rows_list_unsynthesised_members():
    rows = [_cost("fold4", None, "no"), _cost("fold8", 130, "yes")]
    (fold,) = lowest_cost_rows(rows, _synth({"fold8": 130}))
    assert fold["not_synthesised"] == "fold4" and fold["cheapest_qualifying"] == "fold8"
    assert "family_fit_r2" not in fold                 # one point: no trend


def test_family_trend_reproduces_the_synthesis_scaling_check():
    _, synth = common_clock(SYNTH)
    with open(SYNTH / "scaling_check.csv", newline="") as handle:
        published = {r["family"]: r for r in csv.DictReader(handle)
                     if r["metric"] == "area_total_cell_um2"}
    for family, row in published.items():
        trend = family_trend(synth, family)
        assert trend["family_slope_um2_per_unit"] == row["slope_um2_per_iteration"]
        assert trend["family_fit_r2"] == row["r2"]


def test_the_area_tie_is_the_synthesis_threshold_of_identical_rtl():
    """The cost join's noise estimate is the project's one area threshold
    (syn/variation.py), from u_dp, the same RTL in every core with a datapath."""
    from experiments.accuracy_synth import area_variation
    from syn import variation
    if not (SYNTH / "variation.csv").is_file():
        pytest.skip("results/synth has no variation.csv")
    rows = read_csv(SYNTH / "variation.csv")
    _, tie = area_variation(rows)
    threshold = variation.read(SYNTH / "variation.csv")["area_um2"]
    assert tie["threshold_pct"] == round(threshold.pct, 3)
    assert tie["set"].startswith("u_dp at a clock constraint of ")


def test_cost_labels_stay_inside_the_axes():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from experiments.accuracy_plots import place_labels
    fig, ax = plt.subplots(figsize=(4, 3))
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    place_labels(fig, ax, [("a corner label", 0.02, 0.02)], [], [])
    renderer = fig.canvas.get_renderer()
    frame, (note,) = ax.get_window_extent(renderer), ax.texts
    box = note.get_window_extent(renderer)
    assert box.x0 >= frame.x0 and box.y0 >= frame.y0 and box.x1 <= frame.x1
    plt.close(fig)


def test_common_clock_reads_the_committed_synthesis_campaign():
    period, rows = common_clock(SYNTH)
    assert float(period) > 0
    assert {cfg.name for cfg in BASELINE} <= set(rows)
    # u_dp is synthesised in every core with the datapath; the rotators keep
    # an empty one (docs/DESIGN.md 9.2), which no spread may count.
    dp = [float(r["area_datapath_um2"]) for n, r in rows.items() if Config.from_name(n).has_datapath]
    assert dp and all(a > 0 for a in dp)
    assert all(float(r["area_datapath_um2"] or 0) == 0 for n, r in rows.items()
               if not Config.from_name(n).has_datapath)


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
    assert keys == ["lut", "cordic", "rotator"]
    assert len({color(a) for a in ("lut", "fold", "pipe", "rfold", "rpipe")}) == 5
    assert short("6.068706011234e-03") == "6.069e-03" and short("none") == "none"
    assert table([{"a": 1}], [("A", lambda r: r["a"])]) == "| A |\n|---|\n| 1 |"


def test_panel_titles_name_the_families_actually_drawn():
    fold, pipe, lut = (Config.from_name(n) for n in ("fold8", "pipe8", "lut256"))
    assert panel_title("cordic", [fold, pipe]) == "CORDIC: fold and pipe"
    assert panel_title("cordic", [fold]) == "CORDIC: fold"
    assert panel_title("lut", [lut]) == "Quarter-wave LUT"


def test_axis_limits_widen_to_hold_every_value():
    assert error_limits([1e-3, 2e-5]) == (1e-7, 0.08)
    low, high = error_limits([0.124, 3e-5])
    assert high >= 0.124 * 1.5 and low == 1e-7
    assert error_limits([2e-8])[0] <= 1e-8
    left, right = cost_error_range([0.124, 1e-5])
    assert left > 0.124 and right < 1e-5


def test_bound_series_leave_the_window_open_where_no_lb_is_derived():
    cfgs = [Config.from_name(n) for n in ("fold14", "fold16")]
    predictions = {c.name: prediction_row(c, "t", _peaks(1e-4, 0.0), TARGET, 1e-4) for c in cfgs}
    x, lb, ub = bounds_series(cfgs, predictions)
    assert x == [14, 16] and np.isfinite(lb[0]) and np.isnan(lb[1])
    assert window_visible(lb, ub)
    luts = [Config.from_name(n) for n in ("lut64", "lut256")]
    _, lb, ub = bounds_series(luts, {c.name: prediction_row(c, "t", _peaks(1e-2, 0.0), TARGET,
                                                            1e-2) for c in luts})
    assert not window_visible(lb, ub)
    # The window is drawn per run of derived values; a lone value still gets a bar.
    assert finite_runs(np.array([0.7, np.nan, 0.5, 0.4, np.nan])) == [[0], [2, 3]]


def test_representatives_fall_back_to_the_least_precise_passing_configuration():
    items = [(Config.from_name(n), "t", None, None, None) for n in ("lut64", "lut512", "fold8",
                                                                     "fold14", "pipe6", "rfold8",
                                                                     "rfold14", "rpipe8")]
    verdicts = {"lut64": "fail", "lut512": "pass", "fold8": "pass", "fold14": "pass",
                "pipe6": "fail", "rfold8": "pass", "rfold14": "pass", "rpipe8": "pass"}
    chosen = representatives(items, ["fold14"], verdicts)
    # rfold has no default: its member at the default's N_ITER stands for it.
    assert [c.name for c, *_ in chosen] == ["lut512", "fold14", "pipe6", "rfold14", "rpipe8"]


def test_findings_agree_in_number_and_separate_unsynthesised_from_failing():
    rows = [{"config": "lut256", "arch": "lut", "meets_target": "pass",
             "peak_abs_err_pu": "6e-3"}]
    assert "lut256 meets it" in finding_verdicts(rows, "0.01")[0]
    assert "no configuration misses" in finding_verdicts(rows, "0.01")[0]
    unsynthesised = {"family": "fold", "qualifying_by_area": "", "non_qualifying": "fold4 fold18",
                     "not_synthesised": "fold4 fold18"}
    failing = {"family": "lut", "qualifying_by_area": "", "non_qualifying": "lut64",
               "not_synthesised": ""}
    texts = finding_cost([unsynthesised, failing], "0.01")
    assert texts[0].startswith("fold: no synthesis of the measured RTL")
    assert texts[1] == "lut: no synthesised configuration meets the target with timing met."
    # Every family without any synthesis of the measured RTL: one sentence.
    (text,) = finding_cost([unsynthesised, {**unsynthesised, "family": "rfold"}], "0.01")
    assert text.startswith("No family (fold and rfold) has a synthesis of the measured RTL")


def _summary_rows(name: str, mismatches: str = "0") -> list[dict]:
    cfg = Config.from_name(name)
    return [{"config": name, "arch": cfg.arch, "stimulus_set": s, "peak_abs_err_pu": "1",
             "rmse_pu": "1", "worst_theta_code": "1", "worst_rtl_u_code": "1",
             "worst_rtl_v_code": "1", "rtl_vs_oracle_mismatches": mismatches,
             "latency_errors": "0"} for s in ("axis_sweep", "combined")]


def test_twins_need_identical_codes_and_clean_runs():
    codes = np.zeros(4)
    axis = [(Config.from_name(n), "t", None, codes, codes) for n in ("fold8", "pipe8")]
    assert twins(_summary_rows("fold8") + _summary_rows("pipe8"), axis) == {"pipe": "fold"}
    assert twins(_summary_rows("fold8") + _summary_rows("pipe8", "3"), axis) == {}
    other = [axis[0], (axis[1][0], "t", None, codes + 1, codes)]
    assert twins(_summary_rows("fold8") + _summary_rows("pipe8"), other) == {}


# --------------------------------------------------------------------------
# The report step on measurement files made by the integer model
# --------------------------------------------------------------------------

def model_record(results: dict) -> dict:
    """The parts of ``run_record.json`` that the report reads; the RTL hashes are
    the checkout's, as if the model outputs had been simulated on it."""
    return {"simulator": "integer model (test)", "command": "test", "python": "test",
            "packages": {}, "seeds": {"unit_disk": SEED},
            "stimulus_sets": {**describe(), "aimed": describe_aimed()},
            "sources_sha256": accuracy.rtl_hashes(),
            "scoreboard": [{"transactions": len(r.stimulus), "mismatches": 0, "latency_errors": 0}
                           for r in results.values()]}


def current_synth(tmp_path: Path, extension: dict[str, str] | None = None) -> Path:
    """A results/synth stand-in that describes the checkout's RTL: the committed
    summary and campaigns with the RTL hashes of the checkout, plus, for each
    ``extension`` config -> template config, a campaign-``extension`` row copied
    from the template's common row at the common period."""
    out = tmp_path / "synth"
    out.mkdir()
    shutil.copy(SYNTH / "campaigns.csv", out)
    campaigns = read_csv(SYNTH / "campaigns.csv")
    period = next(r["common_period_ns"] for r in campaigns if r["campaign"] == "common")
    rows = read_csv(SYNTH / "synth_summary.csv")
    for name, template in (extension or {}).items():
        base = next(r for r in rows if r["config"] == template and r["campaign"] == "common"
                    and r["period_constraint_ns"] == period)
        cfg = Config.from_name(name)
        rows.append({**base, "config": name, "arch": cfg.arch, "campaign": "extension",
                     "area_datapath_um2": "0.00"})
    write_csv(out / "synth_summary.csv", rows, list(rows[0]))
    if extension:
        write_csv(out / "campaigns.csv", campaigns + [{**campaigns[0], "campaign": "extension",
                                                        "common_period_ns": ""}],
                  list(campaigns[0]))
    hashes = accuracy.rtl_hashes()
    write_csv(out / "rtl_sources.csv",
              [{"campaign": c, "file": f, "sha256": h} for c in ("common", "extension")
               for f, h in hashes.items() if f.startswith("rtl/")], ["campaign", "file", "sha256"])
    return out


@pytest.fixture(scope="module")
def model_files(tmp_path_factory) -> Path:
    """Measurement files of lut512 and fold8 (neither a manifest default), from the model."""
    out = tmp_path_factory.mktemp("model")
    configs = accuracy.selected_configs(["lut512", "fold8"])
    results = {(cfg.name, stim.name): model_result(cfg, stim, role) for cfg, role in configs
               for stim in (axis_sweep(), unit_disk(SEED), saturation_set(), aimed_set(cfg))}
    accuracy.write_measurements(out, configs, results, TARGET, model_record(results))
    return out


FIGURES = ("accuracy_vs_precision.png", "error_decomposition.png", "error_vs_phase.png",
           "cost_vs_accuracy.png")


def test_report_runs_on_a_subset_without_a_manifest_default(model_files, tmp_path):
    out = tmp_path / "subset"
    shutil.copytree(model_files, out)
    accuracy.report(out, current_synth(tmp_path))
    readme = (out / "README.md").read_text()
    assert all((out / name).exists() and f"]({name})" in readme for name in FIGURES)
    assert "lut512 meets it" in readme and "fold8 meets it" in readme
    assert "## UNROLL and HOLD_COEF" not in readme          # no variants were run


def test_report_leaves_out_areas_of_another_rtl_revision(model_files, tmp_path):
    """A synthesis campaign whose RTL hashes differ from the measured RTL gives no
    area anywhere, and the report says why."""
    out = tmp_path / "stale"
    shutil.copytree(model_files, out)
    synth = current_synth(tmp_path)
    rows = read_csv(synth / "rtl_sources.csv")
    rows[0]["sha256"] = "0" * 64
    write_csv(synth / "rtl_sources.csv", rows, list(rows[0]))
    accuracy.report(out, synth)
    costs = read_csv(out / "cost_accuracy.csv")
    assert all(not r["area_total_cell_um2"] and r["qualifies"] == "no" for r in costs)
    assert all(r["synth_rtl"].startswith("other RTL revision (1 files differ)") for r in costs)
    readme = (out / "README.md").read_text()
    assert "does not describe the RTL measured here (1 RTL files differ" in readme
    assert "](cost_vs_accuracy.png)" not in readme


def test_report_removes_a_figure_it_no_longer_draws(model_files, tmp_path):
    """A cost figure from an earlier report must not outlive the areas it showed."""
    out = tmp_path / "removed"
    shutil.copytree(model_files, out)
    (out / "cost_vs_accuracy.png").write_bytes(b"stale")
    (out / "word_length.png").write_bytes(b"stale")
    synth = current_synth(tmp_path)
    (synth / "rtl_sources.csv").unlink()
    accuracy.report(out, synth)
    assert not (out / "cost_vs_accuracy.png").exists() and not (out / "word_length.png").exists()


def _relabel(src: Path, dst: Path, rename: dict[str, str], arch: str) -> None:
    """Copy the measurement files with configurations renamed into a new family."""
    shutil.copytree(src, dst)
    for name in ("accuracy_summary.csv", "saturation_summary.csv"):
        rows = read_csv(src / name)
        for r in rows:
            if r["config"] in rename:
                r.update(config=rename[r["config"]], arch=arch)
        write_csv(dst / name, rows, list(rows[0]))
    vectors, codes = read_axis_archive(src / "axis_sweep_rtl.npz")
    write_axis_archive(dst / "axis_sweep_rtl.npz",
                       {rename.get(k, k): v for k, v in codes.items()}, vectors)


def test_unrolled_rows_get_no_error_row_and_run_as_schedule_variants():
    """Every manifest row with UNROLL > 1 is left out of the error tables (its
    outputs are its UNROLL = 1 row's) and runs as a schedule variant; naming one
    is refused.  The rotators are measured like every other architecture."""
    skipped = dict((cfg.name, reason) for cfg, reason in accuracy.skipped_configs())
    assert set(skipped) == {e.config.name for e in load_manifest() if e.config.unroll > 1}
    assert "compared with pipe14's on the RTL" in skipped["pipe14u2"]
    with pytest.raises(SystemExit, match="rpipe14u4 is not supported"):
        accuracy.selected_configs(["lut256", "rpipe14u4"])
    assert {"rfold8", "rpipe16"} <= {cfg.name for cfg in CONFIGS}
    variants = accuracy.selected_variants(accuracy.selected_configs(None))
    assert [v.label for v in variants] == [*skipped, f"fold14 {HOLD_COEF}=0", f"rfold14 {HOLD_COEF}=0"]
    assert accuracy.selected_variants(accuracy.selected_configs(["lut256", "fold8"])) == []
    assert precision(Config.from_name("fold14u7")) == 14
    assert "UNROLL" not in config_fields(Config.from_name("fold14u7"), "r")


def test_report_runs_for_an_architecture_without_derivation_or_synthesis(model_files, tmp_path,
                                                                         monkeypatch):
    """A new architecture of a new arithmetic family (here a coefficient engine
    called "hybrid" that computes like the CORDIC) has no derivation and no
    synthesis row; the report still covers it."""
    monkeypatch.setitem(parkfx.config.ARCH_CODES, "hyb", 5)
    monkeypatch.setitem(parkfx.config.FAMILIES, "hyb", "hybrid")
    monkeypatch.setitem(parkfx.config.PRECISION_PARAMETERS, "hybrid", ("N_ITER", "n_iter"))
    monkeypatch.setattr(parkfx.config, "DATAPATH_FAMILIES", frozenset({"lut", "cordic", "hybrid"}))
    monkeypatch.setattr(parkfx.config, "_NAME_RE",
                        re.compile(r"(lut|fold|pipe|rfold|rpipe|hyb)([1-9][0-9]*)(?:u([1-9][0-9]*))?"))
    out = tmp_path / "newarch"
    _relabel(model_files, out, {"fold8": "hyb8"}, "hyb")
    accuracy.report(out, current_synth(tmp_path))
    readme = (out / "README.md").read_text()
    assert "hyb: no synthesis of the measured RTL" in readme
    assert "No derivation covers hyb8" in readme
    (row,) = [r for r in read_csv(out / "error_decomposition.csv") if r["config"] == "hyb8"]
    assert row["phase_term_peak_pu"] == "" and row["word_term_peak_pu"]
    (pred,) = [r for r in read_csv(out / "prediction_check.csv") if r["config"] == "hyb8"]
    assert pred["predicted_ub_pu"] == "" and pred["computed_bound_verdict"] == "pass"
    assert all((out / name).exists() for name in FIGURES)


def test_selected_configs_follow_the_manifest_or_the_names_given():
    supported = [e.config.name for e in load_manifest() if e.config.unroll == 1]
    assert [c.name for c, _ in accuracy.selected_configs(None)] == supported
    assert accuracy.selected_configs(["fold20", "lut256"]) == [
        (Config.from_name("fold20"), "explicit"), (Config.from_name("lut256"), "default")]
    assert accuracy.measurement_command(None, "vcs") == "python -m experiments.accuracy run"


# --------------------------------------------------------------------------
# On the RTL
# --------------------------------------------------------------------------

def rtl_subset(cfg: Config, sim: str) -> list[SetResult]:
    """Thinned axis sweep, unit-disk and aimed sets, through the real harness."""
    sets = [small(axis_sweep(), 61), small(unit_disk(SEED), 16), small(aimed_set(cfg), 61)]
    return [accuracy.simulate(cfg, "test", stim, sim) for stim in sets]


SIM_JOBS = {"rtl_results": rtl_subset}


@pytest.fixture
def rtl_results(sim_jobs, cfg, sim):
    return sim_jobs.get("rtl_results", cfg, sim)


RTL_CONFIGS = [*DEFAULTS, Config.from_name("rfold14"), Config.from_name("rpipe14")]


@pytest.mark.rtl
@pytest.mark.parametrize("cfg", RTL_CONFIGS, ids=str)
def test_rtl_accuracy_runs_match_the_oracle_and_stay_inside_the_bounds(rtl_results, cfg, sim):
    bounds = predicted_bounds(cfg)
    for result in rtl_results:
        assert result.mismatches == 0 and result.latency_errors == 0
        assert result.latencies == (cfg.latency,) and result.intervals == (cfg.ii,)
        model = model_result(cfg, result.stimulus)
        assert np.array_equal(result.u, model.u) and np.array_equal(result.v, model.v)
        row = error_row(result, TARGET)
        assert float(row["peak_abs_err_pu"]) <= min(bounds.ub, computed_bound(cfg))
        assert row["clipped_components"] == 0 and row["meets_target"] == "pass"


def rtl_variant(cfg: Config, sim: str) -> list[SetResult]:
    """The thinned sets on a schedule variant: an UNROLL row as it is, a
    UNROLL = 1 folded row built with HOLD_COEF = 0."""
    extra = {HOLD_COEF: 0} if cfg.unroll == 1 else {}
    reference = Config(cfg.arch, n_iter=cfg.n_iter)
    sets = [small(axis_sweep(), 61), small(unit_disk(SEED), 16), small(aimed_set(reference), 61)]
    return [accuracy.simulate(cfg, "test", stim, sim, extra) for stim in sets]


SIM_JOBS["rtl_variant_results"] = rtl_variant


@pytest.fixture
def rtl_variant_results(sim_jobs, cfg, sim):
    return sim_jobs.get("rtl_variant_results", cfg, sim)


@pytest.mark.rtl
@pytest.mark.parametrize("cfg", [Config.from_name(n) for n in ("fold14u4", "rpipe14u7", "fold14",
                                                                "rfold14")], ids=str)
def test_rtl_schedule_variant_gives_its_reference_outputs(rtl_variant_results, cfg, sim):
    """``accuracy.simulate`` on a variant (UNROLL > 1, or HOLD_COEF = 0 for the
    folded UNROLL = 1 rows): the outputs are the UNROLL = 1 integer model's, at the
    variant's own latency and II."""
    reference = Config(cfg.arch, n_iter=cfg.n_iter)
    for result in rtl_variant_results:
        assert result.mismatches == 0 and result.latency_errors == 0
        assert result.latencies == (cfg.latency,) and result.intervals == (cfg.ii,)
        model = model_result(reference, result.stimulus)
        assert np.array_equal(result.u, model.u) and np.array_equal(result.v, model.v)
