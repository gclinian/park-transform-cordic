"""The joined design table (analysis/join.py, analysis/sources.py, analysis/thresholds.py).

No EDA tool is needed: these tests read the committed results.
"""
from __future__ import annotations

import csv
import json

import pytest

from analysis import join, sources
from analysis.join import COLUMNS, JoinError, build_designs, column_dictionary
from analysis.sources import ROOT, RevisionMismatch, RtlRecord, Sources, check_rtl
from analysis.thresholds import ThresholdSchemaError, is_tie, variation_thresholds

KINDS = {join.ID, join.DESIGN, join.MEAS, join.EST, join.DERIVED, join.TARGET, join.PROV}


@pytest.fixture(scope="module")
def built():
    src = Sources()
    rows, cov, stages = build_designs(src)
    return src, rows, cov, stages


def _csv(rel):
    return list(csv.DictReader(open(ROOT / rel)))


def test_every_manifest_row_and_variant_once_in_order(built):
    _, rows, _, _ = built
    manifest = [c["name"] for c in json.loads((ROOT / "params/manifest.json").read_text())["configs"]]
    variants = [r["config"] for r in _csv("results/synth/achieved_clock_ablation.csv")]
    assert [r["config"] for r in rows] == manifest + variants
    assert len({r["config"] for r in rows}) == len(rows)
    for r in rows:
        assert (r["variant"] == "") == (r["config"] in manifest)
        assert r["base_config"] in manifest


def test_every_column_is_defined_with_kind_unit_and_stage(built):
    _, rows, _, stages = built
    names = [c.name for c in COLUMNS]
    assert len(names) == len(set(names))
    assert list(rows[0]) == names
    for c in column_dictionary(stages):
        assert c["kind"] in KINDS, c
        assert c["stage"] and c["source"] and c["definition"], c
    # every column that holds a number states its unit
    for c in COLUMNS:
        numeric = any(r[c.name] and _is_number(r[c.name]) for r in rows)
        if numeric and c.kind in (join.MEAS, join.EST, join.DERIVED, join.TARGET) and c.name not in (
                "reg_transactions", "syn_common_ff", "syn_common_cells", "syn_ach_ff", "acc_equivalence_sets"):
            assert c.unit, c.name


def _is_number(s):
    try:
        float(s)
        return True
    except ValueError:
        return False


def test_values_are_copied_as_written(built):
    _, rows, _, _ = built
    by = {r["config"]: r for r in rows}
    perf = {r["config"]: r for r in _csv("results/synth/performance.csv")}
    for name, p in perf.items():
        assert by[name]["syn_ach_period_ns"] == p["achieved_period_ns"]
        assert by[name]["syn_ach_area_um2"] == p["area_um2"]
    syn = [r for r in _csv("results/synth/synth_summary.csv") if r["campaign"] == "common"]
    for s in syn:
        assert by[s["config"]]["syn_common_area_um2"] == s["area_total_cell_um2"]


def test_units_of_derived_columns(built):
    _, rows, _, _ = built
    perf = {r["config"]: r for r in _csv("results/synth/performance.csv")}
    for r in rows:
        ii, lat, period = int(r["cyc_ii_cycles"]), int(r["cyc_latency_cycles"]), float(r["syn_ach_period_ns"])
        assert float(r["time_per_transform_ns"]) == pytest.approx(ii * period, abs=5e-4)
        assert float(r["latency_ns"]) == pytest.approx(lat * period, abs=5e-4)
        assert float(r["throughput_mtps"]) == pytest.approx(1000 / (ii * period), abs=5e-3)
        if r["config"] in perf:  # the synthesis track's own product, from the regression's cycles
            assert float(r["time_per_transform_ns"]) == pytest.approx(float(perf[r["config"]]["time_per_transform_ns"]), abs=5e-4)
        if r["pnr_achieved_period_ns"]:
            assert float(r["pnr_time_per_transform_ns"]) == pytest.approx(ii * float(r["pnr_achieved_period_ns"]), abs=5e-4)
        assert (r["cyc_latency_cycles"], r["cyc_ii_cycles"]) == (r["cyc_latency_contract"], r["cyc_ii_contract"])


def test_empty_means_not_measured(built):
    _, rows, _, _ = built
    placed = {r["config"] for r in _csv("results/pnr/achieved_clock.csv") if r["campaign"] == "ladder"}
    gls = {r["config"] for r in _csv("results/gls/energy_area_time.csv")}
    for r in rows:
        assert bool(r["pnr_cell_area_um2"]) == (r["config"] in placed)
        assert bool(r["gls_energy_per_transform_pj"]) == (r["config"] in gls)
        assert (r["default_design"] == "yes") == (r["config"] in placed)
        # a row synthesised only at longer periods has no common-clock area, not a zero
        if not r["syn_common_campaign"]:
            assert r["syn_common_area_um2"] == "" and r["unroll"] not in ("", "1")
    assert {r["config"] for r in rows if r["robot_cycles_per_tick"]} == placed


def test_accuracy_taken_from_another_row_only_where_outputs_are_identical(built):
    _, rows, _, _ = built
    equiv = _csv("results/accuracy/schedule_equivalence.csv")
    for r in rows:
        if r["acc_measured_on"] == "itself":
            continue
        assert r["acc_peak_err_pu"] == next(x for x in rows if x["config"] == r["acc_measured_on"])["acc_peak_err_pu"]
        if r["variant"] != "input paths untimed":
            assert int(r["acc_equivalence_sets"]) >= 1
            mine = [e for e in equiv if e["variant"] == r["config"] or (
                e["config"] == r["base_config"] and e["parameter"] == "HOLD_COEF" and r["hold_coef"] == "0")]
            assert mine and all(e["identical"] == "yes" for e in mine)


def test_coverage_accounts_for_every_source_row(built):
    _, _, cov, _ = built
    by_file = {}
    for c in cov.rows:
        by_file.setdefault(c["file"], 0)
        by_file[c["file"]] += int(c["count"])
    for f, n in by_file.items():
        assert n == len(_csv(f)), f
    for c in cov.rows:
        assert c["reason"], c


class _Dropping(Sources):
    """Sources that drop or duplicate rows of one file."""

    def __init__(self, rel, match, duplicate=False):
        super().__init__()
        self.rel, self.match, self.duplicate = rel, match, duplicate

    def csv(self, rel):
        rows = super().csv(rel)
        if rel != self.rel:
            return rows
        hit = [r for r in rows if self.match(r)]
        assert hit
        return rows + hit if self.duplicate else [r for r in rows if not self.match(r)]


@pytest.mark.parametrize("rel,match", [
    ("results/cycle/cycle.csv", lambda r: r["config"] == "fold14" and r["sim"] == "vcs"),
    ("results/accuracy/accuracy_summary.csv", lambda r: r["config"] == "pipe8" and r["stimulus_set"] == "combined"),
    ("results/synth/performance.csv", lambda r: r["config"] == "rfold14"),
    ("results/tests/summary_vcs.csv", lambda r: r["config"] == "lut256"),
    ("results/robot/cores.csv", lambda r: r["config"] == "rpipe14"),
])
def test_a_missing_or_duplicated_source_row_stops_the_join(rel, match):
    for dup in (False, True):
        with pytest.raises((JoinError, KeyError)):
            build_designs(_Dropping(rel, match, duplicate=dup))


def test_inconsistent_tracks_stop_the_join(monkeypatch):
    class Altered(Sources):
        def csv(self, rel):
            rows = super().csv(rel)
            if rel == "results/gls/energy_area_time.csv":
                rows[0] = dict(rows[0], area_um2="1.00")
            return rows
    with pytest.raises(JoinError, match="netlist area"):
        build_designs(Altered())


def test_rtl_revisions_all_equal_the_checkout():
    rows = check_rtl(Sources())
    assert rows and all(r["equals_checkout"] == "yes" for r in rows)
    assert {r["track"] for r in rows} >= {"tests", "accuracy", "cycle", "synth", "gls", "pnr", "robot"}


def test_a_different_rtl_revision_is_refused(monkeypatch):
    real = sources.rtl_records

    def altered(src):
        recs = real(src)
        r = recs[0]
        h = dict(r.hashes)
        h["rtl/park_core.sv"] = "0" * 64
        return [RtlRecord(r.track, r.record, r.used_for, h)] + recs[1:]

    monkeypatch.setattr(sources, "rtl_records", altered)
    with pytest.raises(RevisionMismatch, match="park_core.sv"):
        check_rtl(Sources())


def test_a_record_missing_a_source_file_is_refused(monkeypatch):
    real = sources.rtl_records

    def short(src):
        recs = real(src)
        r = recs[-1]
        h = {k: v for k, v in r.hashes.items() if k != "rtl/trig_lut.sv"}
        return recs[:-1] + [RtlRecord(r.track, r.record, r.used_for, h)]

    monkeypatch.setattr(sources, "rtl_records", short)
    with pytest.raises(RevisionMismatch, match="trig_lut"):
        check_rtl(Sources())


def test_files_read_are_hashed():
    src = Sources()
    build_designs(src)
    assert "results/synth/performance.csv" in src.read
    assert all(len(v) == 64 for v in src.read.values())


# ------------------------------------------------------------------ thresholds

def _variation(tmp_path, text):
    d = tmp_path / "results" / "synth"
    d.mkdir(parents=True)
    (d / "variation.csv").write_text(text)
    return Sources(tmp_path)


HEAD = "quantity,set,why_equal,members,min,min_config,max,max_config,spread_pct,threshold_pct,sets_threshold\n"


def test_thresholds_use_the_unrounded_spread_of_the_setting_row(tmp_path):
    src = _variation(tmp_path, HEAD
                     + "area_um2,a,x,2,100.0,a1,105.0,a2,5.0,5.0,yes\n"
                     + "period_ns,p,x,2,1.750,p1,1.850,p2,5.7,5.7,yes\n")
    th = variation_thresholds(src)
    assert th.area_pct == pytest.approx(5.0)
    assert th.period_pct == pytest.approx(100 * 0.1 / 1.75)
    assert is_tie(1.75, 1.85, th.period_pct)  # the two edges of the set it was measured on


def test_thresholds_fall_back_to_the_stated_value(tmp_path):
    src = _variation(tmp_path, "quantity,set,threshold_pct\narea_um2,a,2.0\nperiod_ns,p,3.0\n")
    th = variation_thresholds(src)
    assert (th.area_pct, th.period_pct) == (2.0, 3.0)
    assert th.area_basis == "threshold_pct as stated"


@pytest.mark.parametrize("text", [
    "quantity,set,spread_pct\narea_um2,a,2.0\nperiod_ns,p,3.0\n",           # no threshold column
    "quantity,set,threshold_pct\narea_um2,a,2.0\n",                          # no period row
    "quantity,set,threshold_pct\narea_um2,a,2.0\narea_um2,b,3.0\nperiod_ns,p,3.0\n",  # two area thresholds
])
def test_an_unknown_layout_stops_the_build(tmp_path, text):
    with pytest.raises(ThresholdSchemaError):
        variation_thresholds(_variation(tmp_path, text))


def test_is_tie_is_symmetric_and_includes_the_threshold():
    assert is_tie(100.0, 105.0, 5.0) and is_tie(105.0, 100.0, 5.0)
    assert not is_tie(100.0, 105.1, 5.0)
    assert not is_tie(1.0, 1.0 + 1e-6, 0.0) and is_tie(1.0, 1.0, 0.0)
