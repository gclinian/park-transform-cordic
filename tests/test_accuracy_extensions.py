"""Tests of the accuracy track's extensions (docs/DESIGN.md section 9).

    source env.sh && python -m pytest tests/test_accuracy_extensions.py

Model-only, no simulator: the rotator derivation and its aimed set and
decomposition, the cross-family aimed set and the comparison of the two CORDIC
families on identical stimulus, the schedule-variant comparison, the word-length model study
(its copy of the integer arithmetic reproduces ``parkfx`` at the contract's
word lengths), the provenance check of the synthesis results, the cost join
with rotator and UNROLL rows, and an end-to-end report on model-made
measurement files that must not contain site paths.
"""
from __future__ import annotations

import dataclasses
import json
import math
import shutil
from pathlib import Path

import numpy as np
import pytest

from parkfx import Config, park_float_vec, park_int_vec
from parkfx.config import supported_configs
from parkfx.constants import atan_table, cordic_x0, sin_rom
from parkfx.fixed import CF, PHASE_CODES, RF, ZW

from experiments import accuracy
from experiments.accuracy_aimed import CROSS, aimed_set, computed_bound, cross_set
from experiments.accuracy_bounds import (E_COEF, E_OUT, atan_halving_violations, cordic_bounds,
                                         engine_of, predicted_bounds, residual_phase_enumerated,
                                         rotator_bounds, rotator_terms)
from experiments.accuracy_cost import (NO_ESTIMATE, cost_rows,
                                       family_trend, lowest_cost_rows, runner_up_fields,
                                       tie_fields)
from experiments.accuracy_diagnosis import decompose, decomposition_row
from experiments.accuracy_files import read_csv, write_csv
from experiments.accuracy_metrics import SetResult, concatenate, error_row
from experiments.accuracy_rotator import (NOT_COMPARED, TIE, axis_agreement, bound_rows,
                                          comparison_rows, overall)
from experiments.accuracy_schedule import (HOLD_COEF, UNROLL, Variant, equivalence_row,
                                           identical_variants, outputs_sha256,
                                           schedule_variants)
from experiments.accuracy_stimulus import (ONE, Stimulus, axis_sweep, describe, saturation_set,
                                           stimulus_sha256, union_sha256, unit_disk)
from experiments.accuracy_synth import (MEASURED, area_variation, compare_rtl, read_synth,
                                        rtl_only)
from experiments.accuracy_readme import (aimed_miss_text, cross_misses, finding_cost,
                                         finding_rotator_vs_cordic)
from experiments import accuracy_wordlength as wl

ROOT = Path(__file__).resolve().parents[1]
SYNTH = ROOT / "results" / "synth"
SEED = accuracy.manifest()["seeds"]["unit_disk"]
TARGET = accuracy.manifest()["accuracy_target_pu"]
ROTATOR_N = sorted({e.n_iter for e, _ in accuracy.selected_configs(None) if e.family == "rotator"})


def model_result(cfg: Config, stim: Stimulus, role: str = "test") -> SetResult:
    u, v = park_int_vec(cfg, stim.mode, stim.theta, stim.x, stim.y)[:2]
    return SetResult(cfg, role, stim, u, v, 0, 0, (cfg.latency,), (cfg.ii,))


def thin(stim: Stimulus, step: int) -> Stimulus:
    return Stimulus(stim.name, *(getattr(stim, f)[::step] for f in ("mode", "theta", "x", "y")))


def peak(cfg: Config, stim: Stimulus) -> float:
    u, v = park_int_vec(cfg, stim.mode, stim.theta, stim.x, stim.y)[:2]
    fu, fv = park_float_vec(stim.mode, stim.theta, stim.x, stim.y)
    return float(max(np.max(np.abs(u / ONE - fu)), np.max(np.abs(v / ONE - fv))))


# --------------------------------------------------------------------------
# Rotator derivation (README "Rotator bounds", R1-R6)
# --------------------------------------------------------------------------

def test_derivations_are_keyed_by_arithmetic_family():
    assert [engine_of(Config.from_name(n)) for n in ("lut64", "fold8", "pipe14u2", "rfold8",
                                                     "rpipe16u4")] == \
        ["lut", "cordic", "cordic", "rotator", "rotator"]
    assert rotator_bounds(3) is None and rotator_bounds(6) is not None


def test_rounded_arctangent_table_does_not_halve_and_its_residual_is_enumerated():
    """R2: the comments of tests/test_models.py, recomputed from the table."""
    atan = atan_table()
    assert atan_halving_violations() == [15, 17, 21, 23]
    t16 = rotator_terms(16)
    assert (t16["m_n_units"], t16["atan_last_units"]) == (82, 81)       # m_16 > ATAN[15]
    for n in range(6, 25):
        assert residual_phase_enumerated(n) <= atan[n - 1] <= rotator_terms(n)["m_n_units"]
    # The enumeration is the z recurrence of the rotator model itself.
    z = np.arange(1 << 14) << (ZW - 16)
    for a in atan[:14]:
        z = z - np.where(z >= 0, 1, -1) * a
    assert residual_phase_enumerated(14) == int(np.abs(z).max()) == 325


@pytest.mark.parametrize("n_iter", ROTATOR_N)
def test_rotator_bound_terms_add_up_and_differ_from_cordic_by_the_coefficient_rounding(n_iter):
    t = rotator_terms(n_iter)
    ub = (2 * math.sin(t["eps_max_rad"] / 2) + t["gain_error"] + t["scaling_rounding_pu"]
          + t["shift_error_pu"] + E_OUT)
    assert ub == pytest.approx(t["ub_pu"], rel=1e-15)
    # Only the rounding term differs: Q2.16 coefficients against the scaled inputs at Q3.22.
    assert cordic_bounds(n_iter).ub - t["ub_pu"] == pytest.approx(
        E_COEF - t["scaling_rounding_pu"], rel=1e-9)
    # Tighter than the looser bound of tests/test_models.py (rotator_error_bound).
    loose = (math.atan(2.0 ** (1 - n_iter)) + (n_iter + 1) * math.pi / (1 << ZW)
             + (1.5 * n_iter + 1) * 2.0 ** -22 + 2.0 ** -15)
    assert t["ub_pu"] <= loose
    assert 0 <= t["lb_pu"] < t["ub_pu"]


@pytest.mark.parametrize("n_iter", ROTATOR_N)
def test_rotator_model_lies_between_lb_and_the_computed_bound_below_ub(n_iter):
    """On the full axis sweep and the aimed set, as the RTL is tested."""
    cfg = Config("rpipe", n_iter=n_iter)
    bounds = predicted_bounds(cfg)
    axis = peak(cfg, axis_sweep())
    aimed = peak(cfg, aimed_set(cfg))
    computed = computed_bound(cfg)
    assert bounds.lb <= axis <= bounds.ub
    assert max(axis, aimed) <= computed <= bounds.ub
    assert aimed > axis                                     # the aimed set finds more


def test_rotator_aimed_set_stays_inside_the_unit_disk():
    aimed = aimed_set(Config.from_name("rfold10"))
    assert len(aimed) == 4 * PHASE_CODES
    assert np.all(aimed.x ** 2 + aimed.y ** 2 <= ONE * ONE)


@pytest.mark.parametrize("name", ["rfold8", "rpipe14"])
def test_rotator_decomposition_adds_up_and_shares_the_cordic_phase_term(name):
    cfg = Config.from_name(name)
    stim = thin(axis_sweep(), 3)
    result = model_result(cfg, stim)
    terms = decompose(cfg, stim, result.u, result.v)
    assert np.max(np.abs(terms["total"] - terms["phase"] - terms["word"] - terms["output"])) < 1e-15
    assert np.max(np.abs(terms["output"])) <= E_OUT * (1 + 1e-12)
    # The word term is R3 + R4 at most.
    t = rotator_terms(cfg.n_iter)
    assert np.max(np.abs(terms["word"])) <= t["gain_error"] + t["scaling_rounding_pu"] + \
        t["shift_error_pu"]
    cordic = Config("fold", n_iter=cfg.n_iter)
    full = axis_sweep()
    rot, cor = model_result(cfg, full), model_result(cordic, full)
    rot_row = decomposition_row(cfg, "t", full, rot.u, rot.v)
    cor_row = decomposition_row(cordic, "t", full, cor.u, cor.v)
    assert rot_row["phase_term_peak_pu"] == cor_row["phase_term_peak_pu"]
    assert float(rot_row["word_term_peak_pu"]) < float(cor_row["word_term_peak_pu"])


def summary_by_set(cfg: Config, sets: list[Stimulus]) -> dict[str, dict]:
    """Main-table rows of ``cfg`` on ``sets`` and their union, from the integer model."""
    parts = [model_result(cfg, s) for s in sets]
    rows = [error_row(r, TARGET) for r in [*parts, concatenate("combined", parts)]]
    return {r["stimulus_set"]: r for r in rows}


def test_rotator_bound_rows_and_comparison_rows():
    configs = [Config.from_name(n) for n in ("fold14", "pipe14", "rfold14", "rpipe14", "rfold8")]
    rows = bound_rows(configs)
    assert [r["n_iter"] for r in rows] == [8, 14] and rows[1]["configs"] == "rfold14 rpipe14"
    axis = axis_sweep()
    items = [(cfg, "t", axis, (r := model_result(cfg, axis)).u, r.v) for cfg in configs]
    aimed = {cfg.name: thin(aimed_set(cfg), 4) for cfg in configs if cfg.n_iter == 14}
    shared = [axis, thin(unit_disk(SEED), 4)]
    plan = accuracy.stimulus_plan([c for c in configs if c.n_iter == 14], shared, aimed)
    by_set = {cfg.name: summary_by_set(cfg, plan[cfg.name]) for cfg in configs
              if cfg.n_iter == 14}
    by_set["rfold8"] = summary_by_set(configs[-1], [axis])
    decomposition = {it[0].name: decomposition_row(*it) for it in items}
    (row,) = comparison_rows(by_set, decomposition, {}, items)
    assert row["n_iter"] == 14 and row["stimulus_identical"] == "yes"
    assert row["more_accurate"] == "rotator"
    assert all(row[f"lower_on_{s}"] == "rotator"
               for s in ("axis_sweep", "unit_disk", "aimed", "combined"))
    assert row["cordic_configs"] == "fold14 pipe14" and row["rotator_configs"] == "rfold14 rpipe14"
    assert float(row["model_axis_identical_to_cordic_unrounded_pct"]) > 98
    assert float(row["axis_identical_to_cordic_rtl_pct"]) < 80
    # Agreement counts compare codes, not peaks.
    same = axis_agreement(Config.from_name("fold14"), items[0], items[0])
    assert same["axis_identical_to_cordic_rtl"] == len(axis)
    # Without the other family's aimed set the two ran different vectors: no winner.
    alone = {name: {k: v for k, v in sets.items() if k != CROSS} for name, sets in by_set.items()}
    for name in ("fold14", "pipe14", "rfold14", "rpipe14"):
        parts = [model_result(Config.from_name(name), s) for s in plan[name][:3]]
        alone[name]["combined"] = error_row(concatenate("combined", parts), TARGET)
    (row,) = comparison_rows(alone, decomposition, {}, items)
    assert row["stimulus_identical"] == "no" and row["more_accurate"] == NOT_COMPARED


def _sets(**peaks: tuple[float, float]) -> tuple[dict, dict]:
    """Summary rows of fold10 and rfold10 with the given (CORDIC, rotator) peak per
    set, all on the same vectors."""
    a, b = {}, {}
    for name, (pa, pb) in peaks.items():
        a[name] = {"peak_abs_err_pu": f"{pa:.12e}", "stimulus_sha256": name}
        b[name] = {"peak_abs_err_pu": f"{pb:.12e}", "stimulus_sha256": name}
    for side in (a, b):
        side["combined"] = {"peak_abs_err_pu": f"{max(float(r['peak_abs_err_pu']) for r in side.values()):.12e}",
                            "stimulus_sha256": "union"}
    return a, b


def test_comparison_names_a_winner_only_when_every_set_agrees():
    """F1 of the review: at small N the order of the two families changes between
    stimulus sets; that is a tie, not a win."""
    tie_a, tie_b = _sets(axis_sweep=(1.970946e-3, 1.975125e-3), unit_disk=(1.93644e-3, 1.93644e-3),
                         aimed=(1.984336e-3, 1.980642e-3), aimed_cross=(1.980115e-3, 1.983322e-3))
    (row,) = comparison_rows({"fold10": tie_a, "rfold10": tie_b}, {}, {}, [])
    assert row["stimulus_identical"] == "yes" and row["more_accurate"] == TIE
    assert (row["lower_on_axis_sweep"], row["lower_on_unit_disk"], row["lower_on_aimed"],
            row["lower_on_combined"]) == ("cordic", "equal", "rotator", "rotator")
    assert row["difference_aimed_half_output_lsb"] == f"{(1.984336e-3 - 1.983322e-3) / E_OUT:+.3f}"
    win_a, win_b = _sets(axis_sweep=(2.0, 1.0), unit_disk=(1.0, 1.0), aimed=(3.0, 2.0))
    (row,) = comparison_rows({"fold10": win_a, "rfold10": win_b}, {}, {}, [])
    assert row["more_accurate"] == "rotator"
    assert overall(["equal", "equal"]) == "equal" and overall(["cordic", "equal"]) == "cordic"
    assert overall(["cordic", "rotator"]) == TIE
    # Different vectors: no verdict at all.
    tie_b["combined"]["stimulus_sha256"] = "other union"
    (row,) = comparison_rows({"fold10": tie_a, "rfold10": tie_b}, {}, {}, [])
    assert row["stimulus_identical"] == "no" and row["more_accurate"] == NOT_COMPARED


def test_comparison_finding_reports_ties_and_their_span():
    rows = [{"n_iter": "8", "more_accurate": TIE, "stimulus_identical": "yes",
             "difference_axis_half_output_lsb": "+0.301", "difference_disk_half_output_lsb": "+0.000",
             "difference_aimed_half_output_lsb": "-0.063", "difference_half_output_lsb": "-0.063",
             "difference_cordic_minus_rotator_pu": "-1.9e-6", "difference_pct_of_cordic": "-0.02",
             "cordic_peak_pu": "7.8376e-3", "rotator_peak_pu": "7.8396e-3"},
            {"n_iter": "14", "more_accurate": "rotator", "stimulus_identical": "yes",
             "difference_axis_half_output_lsb": "+0.256", "difference_disk_half_output_lsb": "+0.149",
             "difference_aimed_half_output_lsb": "+0.245", "difference_half_output_lsb": "+0.245",
             "difference_cordic_minus_rotator_pu": "7.486e-6", "difference_pct_of_cordic": "+4.67",
             "cordic_peak_pu": "1.602e-4", "rotator_peak_pu": "1.527e-4"}]
    (text,) = finding_rotator_vs_cordic(rows)
    assert "on identical stimulus" in text
    assert "the rotator has the lower peak on every set at N = 14" in text
    assert "at N = 8 the order changes from set to set (CORDIC - rotator -0.063 to +0.301" in text
    assert "a tie" in text and "N = 14: rotator 1.527e-04 against CORDIC 1.602e-04" in text


def test_cross_set_is_the_other_familys_aimed_set_once():
    """The counterpart's aimed set at equal N, each distinct set once; none for the
    LUT or for an N the other family does not have."""
    def stim(value: int) -> Stimulus:
        a = np.full(4, value, dtype=np.int64)
        return Stimulus("aimed", a, a, a, a)
    configs = [Config.from_name(n) for n in ("lut256", "fold6", "fold10", "pipe10", "rfold10",
                                             "rpipe10")]
    aimed = {"lut256": stim(1), "fold6": stim(2), "fold10": stim(3), "pipe10": stim(3),
             "rfold10": stim(4), "rpipe10": stim(5)}
    assert cross_set(configs[0], configs, aimed) is None
    assert cross_set(configs[1], configs, aimed) is None
    onto_rotator = cross_set(Config.from_name("rfold10"), configs, aimed)
    assert onto_rotator.name == CROSS and np.array_equal(onto_rotator.x, aimed["fold10"].x)
    onto_cordic = cross_set(Config.from_name("fold10"), configs, aimed)
    assert len(onto_cordic) == 8 and set(onto_cordic.x) == {4, 5}
    plan = accuracy.stimulus_plan(configs, [stim(0)], aimed)
    assert [len(plan[n]) for n in ("lut256", "fold6", "fold10", "rfold10")] == [2, 2, 3, 3]
    assert plan["fold10"][1] is aimed["fold10"] and plan["fold10"][2].name == CROSS


def test_stimulus_identity_is_order_free_for_unions_and_exact_for_sets():
    a = axis_sweep()
    b = Stimulus(a.name, a.mode, a.theta, a.x.copy(), a.y)
    assert stimulus_sha256(a) == stimulus_sha256(b)
    b.x[7] += 1
    assert stimulus_sha256(a) != stimulus_sha256(b)
    assert union_sha256(["x", "y"]) == union_sha256(["y", "x"]) != union_sha256(["x", "x"])
    parts = [model_result(Config.from_name("rfold8"), thin(s, 64)) for s in (a, unit_disk(SEED))]
    row = error_row(concatenate("combined", parts), TARGET)
    assert row["stimulus_sha256"] == union_sha256([stimulus_sha256(p.stimulus) for p in parts])


def test_the_cordic_aimed_set_finds_a_larger_rotator_error_at_n10():
    """F2 of the review, on the model (bit-exact with the RTL): the rotator's own
    aimed set misses its worst tested input at N = 10; fold10's finds it."""
    rotator, cordic = Config.from_name("rfold10"), Config.from_name("fold10")
    own, other = peak(rotator, aimed_set(rotator)), peak(rotator, aimed_set(cordic))
    assert other > own and (other - own) / E_OUT < 0.2
    assert other <= computed_bound(rotator)


def test_aimed_miss_sentence_names_the_configurations():
    rows = [{"config": "rfold10", "measured_peak_aimed_pu": "1.980642e-3",
             "measured_peak_aimed_cross_pu": "1.983322e-3"},
            {"config": "fold10", "measured_peak_aimed_pu": "1.984336e-3",
             "measured_peak_aimed_cross_pu": "1.980115e-3"},
            {"config": "lut256", "measured_peak_aimed_pu": "6e-3", "measured_peak_aimed_cross_pu": ""}]
    crossed, misses = cross_misses(rows)
    assert [r["config"] for r in crossed] == ["rfold10", "fold10"] and list(misses) == ["rfold10"]
    text = aimed_miss_text(crossed, misses)
    assert "in 1 of 2: rfold10 (+0.088 half output LSB)" in text


RESULTS = ROOT / "results" / "accuracy"


def test_committed_comparison_is_on_identical_stimulus():
    """The check that would have caught F1: every CORDIC/rotator pair at equal N in
    the committed results ran the same vectors, and no winner is named without it."""
    summary = read_csv(RESULTS / "accuracy_summary.csv")
    if "stimulus_sha256" not in summary[0]:
        pytest.skip("results/accuracy predates the stimulus identity")
    union: dict[tuple[str, int], set[str]] = {}
    for r in summary:
        cfg = Config.from_name(r["config"])
        if r["stimulus_set"] == "combined" and cfg.family in ("cordic", "rotator"):
            union.setdefault((cfg.family, cfg.n_iter), set()).add(r["stimulus_sha256"])
    shared = {n for f, n in union if f == "rotator"} & {n for f, n in union if f == "cordic"}
    assert shared
    for n in shared:
        assert len(union[("cordic", n)] | union[("rotator", n)]) == 1, n
    rows = read_csv(RESULTS / "rotator_vs_cordic.csv")
    assert sorted(int(r["n_iter"]) for r in rows) == sorted(shared)
    assert all(r["stimulus_identical"] == "yes" for r in rows)
    for r in rows:
        orders = {r[f"lower_on_{s}"] for s in ("axis_sweep", "unit_disk", "aimed", "combined")}
        if r["more_accurate"] in ("rotator", "cordic"):
            assert orders <= {r["more_accurate"], "equal"}
        else:
            assert r["more_accurate"] == TIE and {"rotator", "cordic"} <= orders
    predictions = read_csv(RESULTS / "prediction_check.csv")
    for r in predictions:
        tested = [r[f"measured_peak_{k}_pu"] for k in ("axis", "disk", "aimed", "aimed_cross")]
        assert float(r["measured_peak_combined_pu"]) == max(float(x) for x in tested if x)


# --------------------------------------------------------------------------
# Schedule variants
# --------------------------------------------------------------------------

def test_schedule_variants_follow_the_manifest_and_need_their_reference():
    entries = accuracy.manifest_entries()
    every = schedule_variants(entries, {c.name for c, _ in entries})
    unroll = [v for v in every if v.parameter == UNROLL]
    assert len(unroll) == 16 and all(v.reference.unroll == 1 for v in unroll)
    assert {v.reference.name for v in unroll} == {"fold14", "pipe14", "rfold14", "rpipe14"}
    hold = [v for v in every if v.parameter == HOLD_COEF]
    assert [(v.label, v.extra_defines) for v in hold] == [
        ("fold14 HOLD_COEF=0", {HOLD_COEF: 0}), ("rfold14 HOLD_COEF=0", {HOLD_COEF: 0})]
    assert all(v.cfg.folded for v in hold)
    assert schedule_variants(entries, {"pipe14"}) == [v for v in unroll if v.reference.arch == "pipe"]


def _variant(label: str = "fold14u2") -> Variant:
    cfg = Config.from_name(label)
    return Variant(label, cfg, "arch-extension", dataclasses.replace(cfg, unroll=1), UNROLL,
                   cfg.unroll, 1)


def test_equivalence_row_counts_differing_outputs_and_records_both_hashes():
    stim = thin(axis_sweep(), 101)
    reference = model_result(Config.from_name("fold14"), stim)
    same = model_result(Config.from_name("fold14u2"), stim)
    row = equivalence_row(_variant(), same, reference)
    assert (row["identical"], row["outputs_differing"]) == ("yes", 0)
    assert row["variant_outputs_sha256"] == row["reference_outputs_sha256"]
    assert row["latency_contract"] == 11 and row["ii_contract"] == 8
    u = same.u.copy()
    u[3] += 1
    other = dataclasses.replace(same, u=u, mismatches=1)
    bad = equivalence_row(_variant(), other, reference)
    assert (bad["identical"], bad["outputs_differing"]) == ("no", 1)
    assert bad["variant_outputs_sha256"] != bad["reference_outputs_sha256"]
    assert identical_variants([row]) == {"fold14u2": "fold14"}
    assert identical_variants([row, bad]) == {}
    with pytest.raises(ValueError, match="differs from the reference"):
        equivalence_row(_variant(), model_result(Config.from_name("fold14u2"), thin(stim, 2)),
                        reference)


def test_outputs_hash_is_of_little_endian_int32_codes():
    u, v = np.array([1, -2]), np.array([3, 32767])
    expected = __import__("hashlib").sha256(
        np.array([1, -2, 3, 32767], dtype="<i4").tobytes()).hexdigest()
    assert outputs_sha256(u, v) == expected


# --------------------------------------------------------------------------
# Word-length model study
# --------------------------------------------------------------------------

def test_shift_round_is_rha_no_rounding_or_an_exact_left_shift():
    v = np.array([-6, -5, -3, -2, 2, 3, 5, 6])
    assert wl.shift_round(v, 2).tolist() == [-2, -1, -1, -1, 1, 1, 1, 2]   # ties away from zero
    assert wl.shift_round(v, 0).tolist() == v.tolist()
    assert wl.shift_round(v, -3).tolist() == (v * 8).tolist()


def test_word_length_constants_equal_the_contract_constants():
    for m in range(6, 11):
        assert wl.sin_rom(m, CF).tolist() == list(sin_rom(m))
    for n in range(1, 25):
        assert wl.start_value(n, 22) == cordic_x0(n)


CONTRACT_CHECK = [*(Config("lut", lut_bits=m) for m in range(6, 11)),
                  *(Config(a, n_iter=n) for a in ("fold", "rfold") for n in (1, 2, 5, 8, 14, 16, 24))]


@pytest.mark.parametrize("cfg", CONTRACT_CHECK, ids=str)
def test_word_length_model_reproduces_parkfx_at_the_contract(cfg):
    """Every phase code with the unit axis vectors, and seeded full-range vectors
    (saturation included)."""
    rng = np.random.default_rng(SEED)
    n = 20_000
    full = Stimulus("full", rng.integers(0, 2, n), rng.integers(0, PHASE_CODES, n),
                    rng.integers(-32768, 32768, n), rng.integers(-32768, 32768, n))
    wl.validate(cfg, [axis_sweep(), full, saturation_set()])


def test_word_length_model_differs_from_parkfx_off_the_contract():
    stim = thin(axis_sweep(), 7)
    cfg = Config.from_name("fold14")
    ref = park_int_vec(cfg, stim.mode, stim.theta, stim.x, stim.y)[0]
    assert not np.array_equal(wl.outputs(cfg, wl.Words(xf=16), stim)[0], ref)
    rot = Config.from_name("rfold14")
    ref = park_int_vec(rot, stim.mode, stim.theta, stim.x, stim.y)[0]
    assert not np.array_equal(wl.outputs(rot, wl.Words(rf=16), stim)[0], ref)


def test_knee_is_the_first_word_length_from_which_every_peak_is_near_the_floor():
    floor = 1e-4
    peaks = [1e-2, 1e-3, floor + 2 * E_OUT, floor + 0.5 * E_OUT, floor + 1.5 * E_OUT,
             floor + 0.2 * E_OUT, floor]
    assert wl.knee_bits(list(range(10, 17)), peaks) == 15
    assert wl.knee_bits([1, 2], [floor, floor]) == 1


def test_sweep_rows_mark_the_contract_and_the_knee():
    sweeps = (wl.Sweep("coefficient", "coefficient fraction bits (Q2.cf)", "lut64", "cf", (12, 16)),
              wl.Sweep("rotator_word", "rotator word fraction bits (Q3.rf)", "rfold8", "rf", (14, 22)))
    rows = wl.sweep_rows(SEED, TARGET, sweeps)
    contract = [r for r in rows if r["is_contract"] == "yes"]
    assert [(r["config"], r["bits"]) for r in contract] == [("lut64", 16), ("rfold8", 22)]
    assert all(r["matches_contract_model"] == "yes" for r in contract)
    # The contract point is the parkfx model on the same sets: its peak is the model's.
    lut = Config.from_name("lut64")
    sets = [axis_sweep(), unit_disk(SEED), aimed_set(lut)]
    assert float(contract[0]["peak_combined_pu"]) == pytest.approx(max(peak(lut, s) for s in sets),
                                                                   rel=1e-12)
    assert {r["knee_bits"] for r in rows if r["config"] == "rfold8"} == {22}
    assert set(rows[0]) == set(wl.COLUMNS)
    # Model values are labelled as such in the CSV itself (F6 of the review).
    assert {r["source"] for r in rows} == {wl.SOURCE} and "not RTL" in wl.SOURCE
    with pytest.raises(ValueError, match="misses the contract point"):
        wl.sweep_rows(SEED, TARGET, (dataclasses.replace(sweeps[0], bits=(12, 13)),))


def _wl_row(config: str, parameter: str, title: str, floor: float, contract_peak: float,
            contract_bits: int) -> dict:
    return {"config": config, "parameter": parameter, "title": title, "floor_pu": f"{floor:.12e}",
            "peak_combined_pu": f"{contract_peak:.12e}", "contract_bits": str(contract_bits)}


def test_word_length_floor_names_the_word_held_at_the_contract():
    """F4 of the review: the fold14 xf floor is 0.26 half LSB above the residual
    angle plus half an output LSB because cf stays at 16 during that sweep."""
    from experiments.accuracy_readme import held_word_text
    cf = _wl_row("fold14", "cf", "coefficient fraction bits (Q2.cf)", 1.523e-4, 1.602e-4, 16)
    xf = _wl_row("fold14", "xf", "CORDIC internal fraction bits (Q2.xf)", 1.602e-4, 1.602e-4, 22)
    lut = _wl_row("lut256", "cf", "coefficient fraction bits (Q2.cf)", 6.070e-3, 6.078e-3, 16)
    text = held_word_text(xf, [lut, cf, xf], 0.26)
    assert text.startswith(" The remaining +0.26 half LSB is the rounding at cf = 16 "
                           "(coefficient fraction bits (Q2.cf)), held at its contract value "
                           "during this sweep")
    assert "peak at 16 bits equal to 1.602e-04 (+0.00 half LSB from this floor)" in text
    assert "comes down to 1.523e-04 only with a wider word" in text
    assert held_word_text(cf, [lut, cf, xf], 0.0) == ""
    assert "a term this study does not sweep" in held_word_text(lut, [lut], 0.5)


def test_committed_word_length_section_explains_every_floor():
    sweep = read_csv(RESULTS / "word_length_sweep.csv")
    if "source" not in sweep[0]:
        pytest.skip("results/accuracy predates the floor attribution")
    rows = [r for r in sweep if r["config"] == "fold14" and r["parameter"] == "xf"]
    assert rows and all(r["source"] == wl.SOURCE for r in sweep)
    readme = (RESULTS / "README.md").read_text()
    (bullet,) = [line for line in readme.splitlines()
                 if line.startswith("- fold14, CORDIC internal fraction bits")]
    assert "is the rounding at cf = 16 (coefficient fraction bits (Q2.cf))" in bullet


def test_figure_and_csv_labels_say_what_is_computed():
    """F6, F7 of the review: the CORDIC word term includes the Q2.16 rounding, and
    model or predicted columns carry the label in their name."""
    from experiments.accuracy_plots import SHORT_TERM
    from experiments.accuracy_rotator import BOUND_COLUMNS, COMPARISON_COLUMNS, BOUND_SOURCE
    assert "Q2.16" in SHORT_TERM["cordic"]["word"]
    assert all(c.startswith("model_") for c in COMPARISON_COLUMNS if "unrounded" in c)
    assert all("predicted" in c for c in COMPARISON_COLUMNS if c.endswith("_ub_pu"))
    assert "source" in BOUND_COLUMNS and "prediction" in BOUND_SOURCE
    (row,) = bound_rows([Config.from_name("rfold14")])
    assert row["source"] == BOUND_SOURCE


def test_phase_term_equality_is_stated_as_a_relative_tolerance():
    row = {"n_iter": "14", "more_accurate": "rotator", "stimulus_identical": "yes",
           "difference_cordic_minus_rotator_pu": "7.5e-6", "difference_half_output_lsb": "+0.245",
           "difference_pct_of_cordic": "+4.67", "cordic_peak_pu": "1.602e-4",
           "rotator_peak_pu": "1.527e-4", "cordic_phase_term_peak_pu": "1.217e-4",
           "rotator_phase_term_peak_pu": "1.217e-4", "cordic_word_term_peak_pu": "8.7e-6",
           "rotator_word_term_peak_pu": "1.6e-6", "axis_identical_to_cordic_rtl_pct": "77.17",
           "model_axis_identical_to_cordic_unrounded_pct": "98.80"}
    (text,) = finding_rotator_vs_cordic([row])
    assert "phase-term peaks equal to within a relative 1e-9 at every N" in text


# --------------------------------------------------------------------------
# Synthesis provenance and the cost join
# --------------------------------------------------------------------------

SUMMARY_COLUMNS = ["config", "arch", "campaign", "period_constraint_ns", "hold_coef", "met",
                   "area_total_cell_um2", "area_trig_engine_um2", "area_rom_um2",
                   "area_datapath_um2", "area_rotator_um2", "ff_count", "dc_version", "library",
                   "worst_slack_ns", "variant", "constrain_inputs"]
RTL = {"rtl/a.sv": "1" * 64, "rtl/b.sv": "2" * 64}


def synth_dir(tmp_path: Path, rows: list[dict], rtl: dict[str, dict[str, str]],
              period: str = "1.900") -> Path:
    out = tmp_path / "synth"
    out.mkdir(exist_ok=True)
    full = [{"hold_coef": "", "met": "yes", "area_trig_engine_um2": "1", "area_rom_um2": "",
             "area_datapath_um2": "100.00", "area_rotator_um2": "0.00", "ff_count": "1",
             "dc_version": "V", "library": "L", "worst_slack_ns": "0.000",
             "period_constraint_ns": period, **r} for r in rows]
    write_csv(out / "synth_summary.csv", full, SUMMARY_COLUMNS)
    write_csv(out / "campaigns.csv", [{"campaign": "common", "common_period_ns": period},
                                      {"campaign": "extension", "common_period_ns": ""}],
              ["campaign", "common_period_ns"])
    write_csv(out / "rtl_sources.csv",
              [{"campaign": c, "file": f, "sha256": h} for c, files in rtl.items()
               for f, h in {**files, "rtl/files.f": "f" * 64}.items()],
              ["campaign", "file", "sha256"])
    return out


def _row(config: str, campaign: str = "common", area: float = 100.0, **extra) -> dict:
    return {"config": config, "arch": Config.from_name(config).arch, "campaign": campaign,
            "area_total_cell_um2": f"{area:.2f}", **extra}


def test_read_synth_uses_only_campaigns_of_the_measured_rtl(tmp_path):
    rows = [_row("lut256"), _row("fold14", area=120),
            _row("rfold14", "extension", 90, area_datapath_um2="0.00"),
            _row("rfold14", "extension", 95, period_constraint_ns="2.000"),
            _row("fold14u2", "extension", 130),
            _row("fold14", "extension_ablation"),
            {**_row("rfold8", "extension", 80, area_datapath_um2="0.00"), "hold_coef": "0"}]
    other = {**RTL, "rtl/b.sv": "3" * 64}
    inputs = read_synth(synth_dir(tmp_path, rows, {"common": RTL, "extension": other}),
                        RTL, RTL, "results/synth")
    assert inputs.period == "1.900"
    assert set(inputs.rows) == {"lut256", "fold14"}                     # common: measured RTL
    assert set(inputs.stale) == {"rfold14", "fold14u2"}                 # extension: other RTL
    assert inputs.status("common") == MEASURED
    assert inputs.status("extension") == "other RTL revision (1 files differ)"
    assert inputs.campaigns["extension"]["files_differing_from_measured"] == ["rtl/b.sv"]
    assert inputs.stale["rfold14"]["area_total_cell_um2"] == "90.00"    # the common period
    assert all(len(inputs.files[f]) == 64 for f in ("synth_summary.csv", "campaigns.csv",
                                                    "rtl_sources.csv"))
    assert inputs.files["variation.csv"] == "missing" and inputs.area_tie == {}
    assert inputs.record()["directory"] == "results/synth"


def test_read_synth_prefers_common_skips_ablations_and_records_repeats(tmp_path):
    rotator = {"area_datapath_um2": "0.00"}
    rows = [_row("rfold14", area=90, **rotator), _row("rfold14", "extension", 90, **rotator),
            _row("rpipe14", area=150, **rotator), _row("rpipe14", "extension", 151, **rotator),
            _row("fold14", area=120), _row("pipe14u2", "extension", 140),
            _row("fold14u4", "extension", 160, period_constraint_ns="4.000"),
            _row("fold14u4", "extension", 150, period_constraint_ns="5.000"),
            # Ablations at the common period: never cost points, never duplicates.
            _row("rfold14", "extension", 70, variant="inputs0", constrain_inputs="0", **rotator),
            _row("fold14", area=115, hold_coef="0", variant="hold0")]
    inputs = read_synth(synth_dir(tmp_path, rows, {"common": RTL, "extension": RTL}), RTL, RTL)
    assert inputs.rows["rfold14"]["campaign"] == "common"
    assert inputs.rows["rfold14"]["area_total_cell_um2"] == "90.00"
    assert inputs.rows["fold14"]["area_total_cell_um2"] == "120.00"
    assert inputs.rows["pipe14u2"]["campaign"] == "extension"
    assert inputs.repeats == {
        "rfold14": {"used": "common", "not_used": "extension", "same_result": "yes"},
        "rpipe14": {"used": "common", "not_used": "extension", "same_result": "no"}}
    assert inputs.other_periods == {"fold14u4": ["4.000", "5.000"]}
    record = inputs.record()
    assert record["rows_used"]["pipe14u2"] == "extension"
    assert record["only_at_other_periods"] == {"fold14u4": ["4.000", "5.000"]}
    # A configuration twice in one campaign at one period is an error of the summary.
    second = tmp_path / "second"
    second.mkdir()
    with pytest.raises(ValueError, match="two runs of fold14 at 1.900 ns in campaign common"):
        read_synth(synth_dir(second, [_row("fold14"), _row("fold14", area=101)], {"common": RTL}),
                   RTL, RTL)


def test_read_synth_takes_the_run_of_the_measured_rtl_first(tmp_path):
    rows = [_row("rfold14", area=95, area_datapath_um2="0.00"),
            _row("rfold14", "extension", 90, area_datapath_um2="0.00")]
    other = {**RTL, "rtl/a.sv": "9" * 64}
    inputs = read_synth(synth_dir(tmp_path, rows, {"common": other, "extension": RTL}), RTL, RTL)
    assert inputs.rows["rfold14"]["campaign"] == "extension" and not inputs.stale
    assert inputs.repeats["rfold14"] == {"used": "extension", "not_used": "common",
                                         "same_result": "no"}


def test_cost_rows_separate_rows_run_only_at_other_periods(tmp_path):
    rows = [_row("fold14", area=120), _row("fold8", area=119),
            _row("fold14u4", "extension", 160, period_constraint_ns="4.000")]
    inputs = read_synth(synth_dir(tmp_path, rows, {"common": RTL, "extension": RTL}), RTL, RTL)
    configs = [(Config.from_name(n), _combined(), "") for n in ("fold14", "fold8", "fold6")]
    configs.append((Config.from_name("fold14u4"), _combined(), "fold14"))
    by = {r["config"]: r for r in cost_rows(configs, inputs)}
    assert by["fold14u4"]["timing_met"] == "no run at the common clock"
    assert by["fold6"]["timing_met"] == "no synthesis row"
    (fold,) = lowest_cost_rows(list(by.values()), inputs.rows)
    assert fold["not_run_at_common_clock"] == "fold14u4" and fold["not_synthesised"] == "fold6"
    texts = finding_cost([fold], "0.01", list(by.values()))
    (unroll,) = [t for t in texts if t.startswith("UNROLL > 1 rows")]
    assert "of the 1, 0 were synthesised at the common clock" in unroll
    assert "The other 1 (fold14u4) were synthesised only at longer periods" in unroll


def test_finding_cost_states_the_step_and_slope_of_a_resolved_family():
    row = {"family": "pipe", "cheapest_qualifying": "pipe8", "area_total_cell_um2": "25572.73",
           "area_vs_cheapest_family_pct": "0.0", "ii_contract": "1", "latency_contract": "12",
           "common_period_ns": "1.900", "runner_up": "pipe10", "runner_up_peak_pu": "1.98e-03",
           "margin_to_runner_up_um2": "3706.95", "margin_to_runner_up_pct": "14.5",
           "family_slope_um2_per_unit": "1851.6",
           "family_slope_stderr_um2": "17.8", "family_fit_r2": "0.9996", "family_points": "6",
           "cheapest_resolved": "yes", "qualifying_by_area": "pipe8 pipe10",
           "non_qualifying": "", "not_synthesised": "", "synth_area_tie_pct": "3.4",
           "margin_exceeds_synth_area_tie": "yes"}
    texts = finding_cost([row], "0.01")
    assert ("pipe: pipe8 is resolved as the cheapest: the next qualifying configuration, pipe10 "
            "(peak 1.980e-03 p.u.), costs 3,707 um^2 (14.5 %) more, above the 3.4 % area "
            "variation of identical RTL that every report calls a tie "
            "(`results/synth/variation.csv`), and the family's area grows 1851.6 +/- 17.8 um^2 "
            "per iteration (R^2 = 0.9996, 6 configurations).") in texts


VARIATION = [
    {"quantity": "area_um2", "set": "u_dp at a clock constraint of 1.900 ns", "why_equal": "",
     "period_constraint_ns": "1.900", "members": "18", "min": "13329.60", "min_config": "pipe14u2",
     "max": "13597.47", "max_config": "fold10", "spread_pct": "2.010", "threshold_pct": "3.383",
     "sets_threshold": ""},
    {"quantity": "area_um2", "set": "u_dp at a clock constraint of 5.000 ns", "why_equal": "",
     "period_constraint_ns": "5.000", "members": "22", "min": "9089.97", "min_config": "pipe14u7",
     "max": "9397.48", "max_config": "pipe8", "spread_pct": "3.383", "threshold_pct": "3.383",
     "sets_threshold": "yes"},
    {"quantity": "period_ns", "set": "achieved period", "why_equal": "", "period_constraint_ns": "",
     "members": "17", "min": "1.750", "min_config": "lut64", "max": "1.850", "max_config": "fold6",
     "spread_pct": "5.714", "threshold_pct": "5.714", "sets_threshold": "yes"}]


def test_area_tie_comes_from_the_one_definition_of_the_thresholds():
    area, tie = area_variation(VARIATION)
    assert [r["set"] for r in area] == [VARIATION[0]["set"], VARIATION[1]["set"]]
    assert tie == {"threshold_pct": 3.383, "set": VARIATION[1]["set"], "members": 22,
                   "min": "9089.97", "min_config": "pipe14u7", "max": "9397.48", "max_config": "pipe8"}
    assert tie_fields(tie) == {"synth_area_tie_pct": "3.4", "synth_area_tie_set": VARIATION[1]["set"]}
    assert area_variation(VARIATION[2:]) == ([], {})


def test_rotator_and_datapath_margins_are_judged_with_the_same_area_tie():
    """rfold12's 318 um^2 (3.6 %) margin over rfold16 lies above the 3.4 % tie of
    identical RTL, so it is resolved, as results/synth judges areas: the
    family trend is reported, not a second criterion."""
    tie = area_variation(VARIATION)[1]
    best = {"config": "rfold12", "area_total_cell_um2": "8732.64", "measured_peak_pu": "5e-4"}
    runner = {"config": "rfold16", "area_total_cell_um2": "9051.08", "measured_peak_pu": "6e-5"}
    tracks = {"family_area_tracks_precision": "yes"}
    row = runner_up_fields(best, runner, tracks, tie)
    assert row["margin_exceeds_synth_area_tie"] == "yes" and row["cheapest_resolved"] == "yes"
    flat = {"family_area_tracks_precision": "no"}
    assert runner_up_fields(best, runner, flat, tie)["cheapest_resolved"] == "yes"
    assert runner_up_fields(best, runner, tracks)["margin_exceeds_synth_area_tie"] == NO_ESTIMATE
    assert runner_up_fields(best, runner, tracks)["cheapest_resolved"] == "no"
    # Exactly at the set's own ratio is a tie, compared unrounded.
    edge = {**runner, "area_total_cell_um2": f"{8732.64 * 9397.48 / 9089.97:.2f}"}
    close = {**runner, "area_total_cell_um2": "8950.00"}            # +2.5 %
    assert runner_up_fields(best, close, tracks, tie)["cheapest_resolved"] == "no"
    lut = {"config": "lut256", "area_total_cell_um2": "17568.47", "measured_peak_pu": "6e-3"}
    step = {"config": "lut512", "area_total_cell_um2": "20470.03", "measured_peak_pu": "3e-3"}
    assert runner_up_fields(lut, step, tracks, tie)["cheapest_resolved"] == "yes"
    assert runner_up_fields(best, edge, tracks, tie)["margin_exceeds_synth_area_tie"] in ("yes", "no")


def test_rotator_sentences_name_the_tie_and_the_trend_without_a_second_rule():
    """A margin above the tie is resolved whatever the trend; a family without a
    trend is never said to cost 'the same within synthesis noise' (a second tie
    rule that contradicted results/synth)."""
    row = {"family": "rfold", "cheapest_qualifying": "rfold12", "runner_up": "rfold16",
           "runner_up_peak_pu": "6.2e-05",
           "margin_to_runner_up_um2": "318.44", "margin_to_runner_up_pct": "3.6",
           "synth_area_tie_pct": "3.4", "margin_exceeds_synth_area_tie": "yes",
           "synth_area_tie_set": "u_dp at a clock constraint of 5.000 ns",
           "family_area_tracks_precision": "no",
           "family_points": "5", "family_slope_um2_per_unit": "-15.3",
           "family_slope_stderr_um2": "30.4", "family_fit_r2": "0.0780",
           "family_slope_p_value": "0.65", "cheapest_resolved": "yes",
           "area_total_cell_um2": "8732.64", "area_vs_cheapest_family_pct": "0.0",
           "ii_contract": "13", "latency_contract": "14", "common_period_ns": "1.900",
           "qualifying_by_area": "rfold12 rfold16", "non_qualifying": "", "not_synthesised": ""}
    text = next(t for t in finding_cost([row], "0.01") if t.startswith("rfold: "))
    assert ("rfold12 is resolved as the cheapest: the next qualifying configuration, rfold16 "
            "(peak 6.200e-05 p.u.), costs 318 um^2 (3.6 %) more, above the 3.4 % area variation of "
            "identical RTL that every report calls a tie") in text
    assert "no significant trend with precision" in text and "p = 0.65" in text
    assert "synthesis noise" not in text and "datapath spread" not in text
    within = {**row, "margin_exceeds_synth_area_tie": "no", "cheapest_resolved": "no",
              "margin_to_runner_up_um2": "100.00", "margin_to_runner_up_pct": "1.1"}
    text = next(t for t in finding_cost([within], "0.01") if t.startswith("rfold: "))
    assert "below rfold16, within the 3.4 % area variation" in text and "not resolved" in text
    assert "synthesis noise" not in text


def test_area_tie_is_read_only_with_a_measured_common_campaign(tmp_path):
    rows = [_row("lut256"), _row("rfold12", area=90, area_datapath_um2="0.00")]
    out = synth_dir(tmp_path, rows, {"common": RTL, "extension": RTL})
    write_csv(out / "variation.csv", VARIATION, list(VARIATION[0]))
    inputs = read_synth(out, RTL, RTL)
    assert inputs.area_tie["threshold_pct"] == 3.383 and len(inputs.area_variation) == 2
    assert inputs.files["variation.csv"] != "missing"
    assert inputs.record()["area_tie"]["set"] == VARIATION[1]["set"]
    stale = read_synth(out, {**RTL, "rtl/a.sv": "9" * 64}, RTL)
    assert stale.area_tie == {} and stale.area_variation == []


def test_committed_area_tie_matches_the_synthesis_readme_threshold():
    """The tie the cost join uses is the threshold results/synth reports."""
    if not (SYNTH / "variation.csv").is_file():
        pytest.skip("results/synth has no variation.csv")
    area, tie = area_variation(read_csv(SYNTH / "variation.csv"))
    assert area and tie["threshold_pct"] == max(float(r["spread_pct"]) for r in area)
    assert all(r["set"].startswith("u_dp at a clock constraint of ") for r in area)


def test_committed_cost_verdicts_agree_with_the_synthesis_report():
    """results/accuracy and results/synth judge the same areas by the same tie
    rule: a family's cheapest point is resolved exactly when its runner-up's
    area at the common clock (area_common.csv) lies outside the area variation
    of syn/variation.py, and neither report applies another rule."""
    import sys
    sys.path.insert(0, str(ROOT / "syn"))
    import variation as tie_rule
    lowest = RESULTS / "lowest_cost_qualifying.csv"
    if not (lowest.is_file() and (SYNTH / "variation.csv").is_file()):
        pytest.skip("results/accuracy or results/synth is not committed")
    area = tie_rule.read(SYNTH / "variation.csv")[tie_rule.AREA]
    common = {r["config"]: r["area_total_cell_um2"] for r in read_csv(SYNTH / "area_common.csv")}
    for r in read_csv(lowest):
        if not r.get("runner_up"):
            continue
        assert common[r["cheapest_qualifying"]] == r["area_total_cell_um2"]
        resolved = not area.within(common[r["runner_up"]], common[r["cheapest_qualifying"]])
        assert r["cheapest_resolved"] == ("yes" if resolved else "no"), r["family"]
    readme = (RESULTS / "README.md").read_text()
    assert "within synthesis noise" not in readme
    smallest = min(common, key=lambda c: float(common[c]))
    assert f"the smallest is {smallest}" in (SYNTH / "README.md").read_text()


def test_read_synth_without_rtl_record_or_files(tmp_path):
    out = synth_dir(tmp_path, [_row("lut256")], {"common": RTL})
    (out / "rtl_sources.csv").unlink()
    inputs = read_synth(out, RTL, RTL)
    assert inputs.files["rtl_sources.csv"] == "missing" and not inputs.rows
    assert inputs.status("common") == "RTL of the campaign not recorded"
    empty = read_synth(tmp_path / "nowhere", RTL, RTL)
    assert empty.period == "" and set(empty.files.values()) == {"missing"}


def test_rtl_comparison_ignores_the_file_list_and_names_every_difference():
    assert rtl_only({"rtl/files.f": "x", "rtl/a.sv": "1", "tb/t.sv": "2"}) == {"rtl/a.sv": "1"}
    assert compare_rtl({"rtl/a.sv": "1", "rtl/b.sv": "2"}, {"rtl/a.sv": "1", "rtl/c.sv": "3"}) == \
        ["rtl/b.sv", "rtl/c.sv"]


def _combined(peak_pu: str = "1.0e-04", verdict: str = "pass") -> dict:
    return {"role": "r", "peak_abs_err_pu": peak_pu, "meets_target": verdict,
            "latency_observed": "1", "accept_interval_observed": "1"}


def test_cost_rows_take_unroll_accuracy_and_skip_areas_of_another_revision(tmp_path):
    rows = [_row("fold14", area=120), _row("fold8", area=118), _row("fold10", area=119),
            _row("rfold14", "extension", 90, area_datapath_um2="0.00"),
            _row("rfold8", "extension", 85, area_datapath_um2="0.00"),
            _row("fold14u2", "extension", 125)]
    inputs = read_synth(synth_dir(tmp_path, rows, {"common": RTL, "extension": RTL}), RTL, RTL)
    configs = [(Config.from_name(n), _combined(), "") for n in ("fold14", "fold8", "rfold14",
                                                               "rfold8", "rpipe8")]
    configs.append((Config.from_name("fold14u2"), _combined(), "fold14"))
    costs = cost_rows(configs, inputs)
    by = {r["config"]: r for r in costs}
    assert by["fold14u2"]["accuracy_from"] == "fold14" and by["fold14u2"]["unroll"] == 2
    assert by["rfold14"]["synth_campaign"] == "extension" and by["rfold14"]["qualifies"] == "yes"
    assert by["rpipe8"]["timing_met"] == "no synthesis row" and by["rpipe8"]["qualifies"] == "no"
    lowest = {r["family"]: r for r in lowest_cost_rows(costs, inputs.rows)}
    assert lowest["rfold"]["cheapest_qualifying"] == "rfold8"
    assert lowest["fold"]["cheapest_qualifying"] == "fold8"
    assert "fold14u2" in lowest["fold"]["qualifying_by_area"]
    # The trend uses UNROLL = 1 members only.
    assert family_trend(inputs.rows, "fold")["family_points"] == 3
    second = tmp_path / "second"
    second.mkdir()
    stale = read_synth(synth_dir(second, rows, {"common": {**RTL, "rtl/a.sv": "9" * 64},
                                                "extension": RTL}), RTL, RTL)
    by = {r["config"]: r for r in cost_rows(configs, stale)}
    assert by["fold14"]["timing_met"] == "not used" and not by["fold14"].get("area_total_cell_um2")
    assert by["fold14"]["synth_rtl"].startswith("other RTL revision")
    assert by["rfold14"]["qualifies"] == "yes"


# --------------------------------------------------------------------------
# The report on model-made files: rotators, variants, provenance, no site paths
# --------------------------------------------------------------------------

def test_report_covers_the_extensions_and_writes_no_site_paths(tmp_path):
    names = ["fold14", "rfold8", "rfold14", "rpipe14"]
    configs = accuracy.selected_configs(names)
    variants = [v for v in accuracy.selected_variants(configs)
                if v.label in ("rfold14u4", "rpipe14u7", "fold14u2", "rfold14 HOLD_COEF=0")]
    sets = [thin(axis_sweep(), 1), thin(unit_disk(SEED), 8), saturation_set()]
    aimed = {cfg.name: thin(aimed_set(cfg), 16) for cfg, _ in configs}
    plan = accuracy.stimulus_plan([cfg for cfg, _ in configs], sets, aimed)
    results = {(cfg.name, s.name): model_result(cfg, s, role) for cfg, role in configs
               for s in plan[cfg.name]}
    vres = {(v.label, s.name): model_result(v.cfg, s, v.role) for v in variants
            for s in [*sets, aimed[v.reference.name]]}
    record = {"simulator": "integer model (test)", "command": "test", "python": "test",
              "packages": {}, "seeds": {"unit_disk": SEED},
              "stimulus_sets": {**describe(), "aimed": "test", CROSS: "test"},
              "stimulus_sha256": "test encoding",
              "sources_sha256": accuracy.rtl_hashes(),
              "scoreboard": [*(accuracy.scoreboard_entry(r) for r in results.values()),
                             *(accuracy.scoreboard_entry(r, k[0]) for k, r in vres.items())]}
    out = tmp_path / "acc"
    accuracy.write_measurements(out, configs, results, TARGET, record, variants, vres)
    wl_sweeps = (wl.Sweep("rotator_word", "rotator word fraction bits (Q3.rf)", "rfold14", "rf",
                          (21, 22)),)
    write_csv(out / accuracy.WORDLENGTH_FILE, wl.sweep_rows(SEED, TARGET, wl_sweeps), wl.COLUMNS)
    # A synthesis stand-in of the checkout's RTL, outside the repository.
    rtl = {f: h for f, h in accuracy.rtl_hashes().items() if f.startswith("rtl/")}
    rows = [_row("fold14", area=120), _row("lut256", area=110),
            _row("rfold14", area=90, area_datapath_um2="0.00"),
            _row("rfold14", "extension", 90, area_datapath_um2="0.00"),
            _row("rpipe14", "extension", 150, area_datapath_um2="0.00"),
            _row("fold14u2", "extension", 125),
            _row("rfold14u4", "extension", 140, period_constraint_ns="3.000")]
    synth = synth_dir(tmp_path, rows, {"common": rtl, "extension": rtl})
    accuracy.report(out, synth)

    schedule = read_csv(out / accuracy.SCHEDULE_FILE)
    assert {r["variant"] for r in schedule} == {v.label for v in variants}
    assert all(r["identical"] == "yes" for r in schedule)
    readme = (out / "README.md").read_text()
    runs = len(results) + len(vres)
    assert (f"in {runs} simulator runs ({len(results)} runs of the configurations in the tables, "
            f"{len(vres)} of the schedule variants)") in readme
    for text in ("## Rotator bounds", "## Rotator against the multiplier CORDIC",
                 "## UNROLL and HOLD_COEF change no value", "## Word length against error",
                 "rfold and rpipe give bit-identical", "HOLD_COEF changes no output value",
                 "rfold: rfold14", "](word_length.png)"):
        assert text in readme, text
    (versus,) = read_csv(out / "rotator_vs_cordic.csv")
    assert versus["n_iter"] == "14" and versus["stimulus_identical"] == "yes"
    assert versus["more_accurate"] in ("rotator", "cordic", "equal", TIE)
    assert "on identical stimulus" in readme and "| `aimed_cross` | test |" in readme
    assert {r["stimulus_set"] for r in read_csv(out / "accuracy_summary.csv")
            if r["config"] == "rfold8"} == {"axis_sweep", "unit_disk", "aimed", "combined"}
    costs = {r["config"]: r for r in read_csv(out / "cost_accuracy.csv")}
    assert costs["fold14u2"]["accuracy_from"] == "fold14"
    assert costs["rfold14"]["synth_rtl"] == MEASURED
    assert costs["rfold14"]["synth_campaign"] == "common"
    assert costs["rfold14u4"]["timing_met"] == "no run at the common clock"
    for text in ("the run of `common` is used, not that of `extension`",
                 "same total area, flip-flop count, worst slack and timing verdict in 1 of 1",
                 "1 UNROLL rows (rfold14u4) were synthesised only at longer periods",
                 "campaign `common` for 2 configurations (fold14 and rfold14) and campaign "
                 "`extension` for 2 configurations (rpipe14 and fold14u2)"):
        assert text in readme, text
    provenance = json.loads((out / "synth_inputs.json").read_text())
    assert provenance["directory"] == "<outside the repository>/synth"
    assert provenance["measured_rtl_matches_checkout"] == "yes"
    # No absolute location of the repository, the temporary directory or the user's home.
    home = str(Path.home())
    for path in out.iterdir():
        if path.suffix in (".csv", ".json", ".md"):
            text = path.read_text()
            for site in (str(ROOT), str(tmp_path), home):
                assert site not in text, (path.name, site)
