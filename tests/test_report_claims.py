"""The registry of claims (report/claims.py, report/claims_report.py).

* every claim resolves on the committed results and its statement holds;
* every claim is declared completely (kind, stage, files, a statement without
  numbers);
* every number with a unit that a claim prints carries its source;
* the report's context (read from results/summary) gives the same sentences
  as the summary build's in-memory join;
* every assertion can fail: for each claim with a statement, one CSV (or JSON)
  file is doctored in a copy of the repository and the claim must then report
  that its statement no longer holds.

No EDA tool is needed.
"""
from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path

import pytest

from analysis.join import build_designs
from analysis.sources import ROOT, Sources
from analysis.thresholds import variation_thresholds
from report import claims
from report.claims import (KINDS, REGISTRY, SECTIONS, Context, context_from_files, derived_tables, evaluate,
                           stage_text)
from report.provenance import CLOSE, OPEN, TAG_RE

D = "results/summary/designs.csv"


@pytest.fixture(scope="module")
def results():
    return evaluate(context_from_files())


def test_every_claim_resolves_and_holds(results):
    assert len(results) == len(REGISTRY)
    bad = [r.claim.id for r in results if not r.holds]
    assert not bad, bad
    for r in results:
        assert r.text.strip(), r.claim.id
        assert OPEN not in r.text and CLOSE not in r.text


def test_claims_are_declared_completely(results):
    ids = [c.id for c in REGISTRY]
    assert len(ids) == len(set(ids))
    ctx = context_from_files()
    for c in REGISTRY:
        assert c.kind in KINDS, c.id
        assert c.section in SECTIONS, c.id
        assert c.reads, c.id
        assert stage_text(ctx, c.stage) != c.stage or " " in c.stage, f"{c.id}: stage key {c.stage} has no text"
        if c.statement is not None:
            # a statement says what must hold; it carries no measured number
            bare = re.sub(r"\b(?:lut|fold|pipe|rfold|rpipe)\d+(?:u\d+)?\b", "", c.statement)
            assert not re.search(r"\d+\.\d+|\d{3,}", bare), c.id


UNIT = (r"(?:um\^2|µm²|ns|ps|µs|us|ms|min|h|s|pJ|uW|µW|mW|%|p\.u\.|LSB|MHz|kHz|Hz|deg|microdegree|mA|mV|cycles|"
        r"edges|bits|M transforms/s)")
NUMBER_WITH_UNIT = re.compile(rf"(?<![\w.^−-])[-+−]?\d[\d,]*(?:\.\d+)?(?:e[-+−]?\d+)?\s?{UNIT}(?![\w^])")


def untagged_numbers_with_unit(marked: str) -> list[str]:
    rest = TAG_RE.sub(" ⟨number⟩ ", marked)
    rest = re.sub(r"`[^`]*`", "", rest)
    return NUMBER_WITH_UNIT.findall(rest)


def test_every_number_with_a_unit_carries_its_source(results):
    for r in results:
        assert not untagged_numbers_with_unit(r.marked), (r.claim.id, untagged_numbers_with_unit(r.marked))


def test_the_untagged_check_finds_a_bare_number():
    assert untagged_numbers_with_unit("the core takes 17,568 um^2 at 1.900 ns")
    assert not untagged_numbers_with_unit(f"the core takes {OPEN}17,568 um^2‖x.csv{CLOSE}")


def test_every_tagged_number_names_an_existing_file_or_its_claim(results):
    for r in results:
        for text, src in r.numbers:
            for f, _ in src:
                assert (ROOT / f).is_file(), (r.claim.id, f)
        for m in TAG_RE.finditer(r.marked):
            href = m.group(2)
            assert href == f"#claim-{r.claim.id}" or (ROOT / href).is_file(), (r.claim.id, href)


def test_report_context_equals_the_summary_join(results):
    """The report reads the committed results/summary; the summary build joins
    in memory. Both must give the same sentences."""
    src = Sources()
    designs, _, stages = build_designs(src)
    th = variation_thresholds(src)
    mem = evaluate(Context(src, designs, th, derived_tables(designs, th), stages))
    assert [r.marked for r in mem] == [r.marked for r in results]


# ------------------------------------------------------------ doctored copies

def _mirror(dst: Path, src: Path, changed: dict[str, bytes], prefix: str = "") -> None:
    """``dst`` mirrors ``src`` by symbolic links, except the files of
    ``changed`` (repository-relative), written as given."""
    dst.mkdir(parents=True, exist_ok=True)
    for entry in src.iterdir():
        if entry.name in (".git", "build", ".pytest_cache", "__pycache__"):
            continue
        rel = prefix + entry.name
        under = [k for k in changed if k == rel or k.startswith(rel + "/")]
        if not under:
            (dst / entry.name).symlink_to(entry)
        elif rel in changed:
            (dst / entry.name).write_bytes(changed[rel])
        else:
            _mirror(dst / entry.name, entry, changed, rel + "/")


def _csv_edit(rel: str, edits: list[tuple[dict, str, str]]) -> bytes:
    text = (ROOT / rel).read_text()
    rows = list(csv.DictReader(io.StringIO(text)))
    fields = list(rows[0].keys())
    for match, col, value in edits:
        hit = [r for r in rows if all(r[k] == v for k, v in match.items())]
        assert hit, f"{rel}: no row {match}"
        for r in hit:
            assert col in r, f"{rel}: no column {col}"
            r[col] = value
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fields, lineterminator="\r\n" if "\r\n" in text else "\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue().encode()


def _text_edit(rel: str, old: str, new: str) -> bytes:
    text = (ROOT / rel).read_text()
    assert old in text, f"{rel}: no '{old}'"
    return text.replace(old, new).encode()


def _json_edit(rel: str, path, value) -> bytes:
    d = json.loads((ROOT / rel).read_text())
    node = d
    keys = path.split(".") if isinstance(path, str) else list(path)
    for k in keys[:-1]:
        node = node[int(k)] if isinstance(node, list) else node[k]
    node[keys[-1]] = value
    return json.dumps(d).encode()


def C(rel, match, col, value):
    return ("csv", rel, [(match, col, value)])


def CM(rel, *edits):
    return ("csv", rel, list(edits))


def J(rel, path, value):
    return ("json", rel, path, value)


def T(rel, old, new):
    return ("text", rel, old, new)


def cfg(name):
    return {"config": name}


PAIRS = "results/robot/core_pairs.csv"
PRED = "results/accuracy/prediction_check.csv"

# One doctoring per claim with a statement: the smallest change of one file
# that makes the statement false.
DOCTOR = {
    "rq1.target": C(D, cfg("pipe14"), "acc_meets_target", "fail"),
    "rq1.cheapest.lut": C(D, cfg("lut512"), "syn_common_area_um2", "17600.00"),
    "rq1.cheapest.fold": C(D, cfg("fold14"), "syn_common_area_um2", "30000.00"),
    "rq1.cheapest.pipe": C(D, cfg("pipe10"), "syn_common_area_um2", "25600.00"),
    "rq1.cheapest.rfold": C(D, cfg("rfold16"), "syn_common_area_um2", "8800.00"),
    "rq1.cheapest.rpipe": C(D, cfg("rpipe10"), "syn_common_area_um2", "18000.00"),
    "rq1.brief_order": C(D, cfg("lut256"), "syn_common_area_um2", "19000.00"),
    "rq1.rotators": C(D, cfg("rpipe8"), "syn_common_area_um2", "25000.00"),
    "rq1.defaults_accuracy": C(D, cfg("lut256"), "acc_peak_err_pu", "1.0e-03"),
    "rq1.front_time": C(D, cfg("rfold8"), "time_per_transform_ns", "40.000"),
    "rq1.front_ii": C(D, cfg("rfold8"), "syn_common_area_um2", "20000.00"),
    "rq1.front_latency": C(D, cfg("rfold8"), "latency_ns", "100.000"),
    "rq2.loop": C(PAIRS, {"config_a": "fold14", "config_b": "pipe14"}, "closed_loop_values_identical", "no"),
    "rq2.stream": C(D, cfg("pipe14"), "throughput_mtps", "40.00"),
    "rq2.tick": C("results/cycle/workload.csv", {"config": "pipe14", "clock_kind": "achieved"},
                  "joints_per_tick_sequential", "1000"),
    "rq2.answer": C(D, cfg("lut256"), "latency_ns", "40.000"),
    "rq2.answer#rate": C("results/cycle/workload.csv", {"config": "fold14", "clock_kind": "assumed"},
                         "max_control_rate_khz", "500.0"),
    "tech.folding": C(D, cfg("pipe14"), "syn_common_area_um2", "1000.00"),
    "tech.folding#idle": C("results/gls/energy_parts.csv",
                           {"config": "lut256", "workload": "duty", "part": "multipliers"}, "est_total_uw", "900.000"),
    "tech.folding#gating": T("syn/dc_synth.tcl", "must compile_ultra -no_autoungroup",
                             "must compile_ultra -no_autoungroup -gate_clock"),
    "tech.scaling": C(D, cfg("fold16"), "syn_common_area_um2", "25000.00"),
    "tech.unfold_folded": C(D, cfg("fold14"), "time_per_transform_ns", "10.000"),
    "tech.unfold_folded#ii": C(D, cfg("fold14u4"), "cyc_ii_cycles", "4"),
    "tech.unfold_pipelined": C(D, cfg("pipe14u2"), "syn_ach_period_ns", "2.500"),
    "tech.rotator": C(D, cfg("rfold14"), "syn_common_area_um2", "19000.00"),
    "tech.rotator#layout": C(D, cfg("rfold14"), "pnr_achieved_period_ns", "1.900"),
    "tech.depth": C(D, cfg("lut512"), "acc_peak_err_pu", "6.0e-03"),
    "tech.iterations": C(D, cfg("fold16"), "acc_peak_err_pu", "1.0e-03"),
    "tech.wordlength": C("results/accuracy/word_length_sweep.csv", {"config": "lut256", "is_contract": "yes"},
                         "contract_bits_beyond_knee", "-1"),
    "lim.ties": CM("results/synth/variation.csv", ({"quantity": "area_um2"}, "threshold_pct", "0.0"),
                   ({"quantity": "period_ns"}, "threshold_pct", "0.0")),
    "lim.ties#rerun": C("results/synth/rerun_check.csv", cfg("lut256"), "same", "no"),
    "repro.clean_run": C("results/reproducibility_steps.csv", {"step": "synth"}, "exit_status", "1"),
    "repro.clean_run#cause": C("results/reproducibility.csv", {"path": "results/pnr/pnr_summary.csv"},
                               "explanation", ""),
    "lim.ladder": CM(D, *[({"config": c}, k, v) for c, lo in
                          (("lut256", "1.0"), ("fold14", "2.0"), ("pipe14", "3.0"), ("rfold14", "4.0"),
                           ("rpipe14", "5.0"))
                          for k, v in (("pnr_achieved_range_min_ns", lo), ("pnr_achieved_range_max_ns", lo))]),
    "lim.input_path": C(D, cfg("lut256"), "syn_ach_in2reg_slack_at_first_fail_ns", "0.500"),
    "lim.estimates": C(D, cfg("lut256"), "pnr_energy_per_transform_pj", "200.00"),
    "lim.scope": C("results/robot/cores.csv", cfg("lut256"), "fwd_input_peak_code", "20000"),
    "ans.fold_price": C(D, cfg("fold14"), "time_per_transform_ns", "5.000"),
    "ans.cost_conditions": C(D, cfg("lut512"), "syn_common_area_um2", "19000.00"),
    "ans.cost_conditions#clock": C("docs/figures/area_constraints.csv",
                                   {"period_constraint_ns": "5.000", "config": "fold14 / lut256",
                                    "quantity": "closest_pair_resolved"}, "value", "yes"),
    "ans.throughput": C(PAIRS, {"config_a": "fold14", "config_b": "pipe14"}, "closed_loop_stamps_identical", "no"),
    "ans.conditions": C(D, cfg("pipe16"), "syn_common_met", "no"),
    "ans.conditions#rerun": C("results/synth/rerun_check.csv", cfg("lut256"), "same", "no"),
    "arch.registers": C("docs/figures/register_bits.csv", cfg("rpipe14"), "alignment_b", "10"),
    "arch.motivation": C(D, cfg("pipe14"), "syn_common_area_multipliers_um2", "30000.00"),
    "arch.hold_motivation": C("results/gls/hold_prediction.csv", {"revision": "this", "key": "coef_toggles"},
                              "measured_with_hold", "20.00"),
    "ver.regression": J("results/tests/summary_vcs.json", "totals.mismatches", 1),
    "ver.experiments": C("results/cycle/cycle.csv", {"config": "lut256", "sim": "vcs"}, "oracle_mismatches", "1"),
    "ver.gate": C("results/gls/functional.csv", {"config": "lut256", "scenario": "random"}, "mismatches", "1"),
    "ver.robot": C("results/robot/cores.csv", cfg("lut256"), "model_replay_mismatches", "1"),
    "acc.bounds": C(PRED, cfg("lut64"), "verdict_agrees", "no"),
    "acc.lut_edge": CM(PRED, *[({"config": c}, "axis_peak_at_lb_edge", "yes") for c in ("lut256", "lut512", "lut1024")]),
    "acc.dominant": C("results/accuracy/error_decomposition.csv", cfg("fold16"), "dominant_term", "phase"),
    "acc.rotator": C("results/accuracy/rotator_vs_cordic.csv", {"n_iter": "14"}, "more_accurate", "cordic"),
    "acc.rotator#set": C("results/accuracy/rotator_vs_cordic.csv", {"n_iter": "12"}, "lower_on_unit_disk", "cordic"),
    "acc.clipping": C("results/accuracy/accuracy_summary.csv", {"config": "lut256", "stimulus_set": "unit_disk"},
                      "clipped_components", "3"),
    "cyc.contract": C("results/cycle/cycle.csv", {"config": "fold14", "sim": "vcs"}, "check_ii_vs_design", "fail"),
    "cyc.waveform": C("results/cycle/waveform.csv", cfg("rfold14"), "measured_rotation_cycles_min", "13"),
    "cyc.gaps": C("results/cycle/gaps.csv", {"config": "fold14", "sim": "vcs"}, "measured_mean_interval", "200.000"),
    "cost.limits": C(D, cfg("pipe10"), "syn_ach_limiting_stage", "dp_sum"),
    "cost.unfold_latency": C(D, cfg("fold14u4"), "latency_ns", "20.000"),
    "cost.hold": C("results/gls/hold_rate.csv", {"pair": "fold14"}, "hold_parts_break_even_rate_per_s", "10000"),
    "cost.hold_rfold": C("results/gls/hold.csv", {"pair": "rfold14", "key": "duty_hold_uw"}, "hold1_minus_hold0",
                         "-1.00"),
    "cost.front": C(D, cfg("rfold8"), "time_per_transform_ns", "40.000"),
    "pnr.closure": C("results/pnr/sensitivity.csv", {"campaign": "repeat", "config": "lut256"}, "columns_identical",
                     "150 of 152"),
    "pnr.effects": C(D, cfg("lut256"), "pnr_cell_area_um2", "50000.00"),
    "pnr.energy": C(D, cfg("lut256"), "pnr_energy_per_transform_pj", "500.00"),
    "pnr.nomargin": C("results/pnr/achieved_clock.csv", {"campaign": "ladder_nomargin", "config": "lut256"},
                      "clock_status", "closing clock"),
    "robot.tracking": J("results/robot/metrics.json", "criteria.model_deviation_theta_peak_deg", 0.0001),
    "robot.pairs": C(PAIRS, {"config_a": "fold14", "config_b": "rfold14"}, "open_loop_fwd_max_lsb", "3"),
    "rw.rom": C("docs/figures/area_constraints.csv", {"period_constraint_ns": "5.000", "config": "fold14 / lut256",
                                                       "quantity": "closest_pair_resolved"}, "value", "yes"),
    "rw.rom#gap": C("docs/figures/area_constraints.csv", {"period_constraint_ns": "2.200", "config": "fold14 / lut256",
                                                           "quantity": "closest_pair_resolved"}, "value", "no"),
    "rw.registers": C(D, cfg("pipe14"), "syn_common_ff", "300"),
    "rw.loop_bound": C(D, cfg("fold8"), "syn_ach_limiting_stage", "rotation"),
    "rw.loop_bound#retime": T("syn/dc_synth.tcl", "must compile_ultra -no_autoungroup",
                              "must compile_ultra -no_autoungroup -retime"),
    "rw.prediction_pair": C(D, cfg("fold8"), "acc_meets_target", "fail"),
    "rw.cordic_table": C(PRED, cfg("pipe14"), "measured_peak_axis_pu", "1.6e-04"),
    "rw.lut_table": C(PRED, cfg("lut256"), "axis_peak_within_lb_ub", "no"),
    "rw.folding": C(D, cfg("fold14"), "syn_common_area_um2", "40000.00"),
    "conn.folding": C(D, cfg("fold10"), "syn_common_area_um2", "25000.00"),
    "conn.ii": C(D, cfg("fold14"), "cyc_ii_cycles", "14"),
    "conn.precision": C(D, cfg("lut512"), "acc_peak_err_pu", "6.0e-03"),
    "lim.xinit": C("results/synth/xinit_check.csv", {"start": "x"}, "outputs_unknown", "0"),
    "cost.rom": C("results/synth/synth_summary.csv", {"campaign": "common", "config": "lut256"}, "rom_copies", "1"),
    "robot.fault": J("results/robot/metrics.json", ("fault_injection_runs", "0", "criterion", "lift_completed"), True),
    "robot.fault#budget": C("results/robot/cores.csv", cfg("lut256"), "budget_share_pct_achieved", "120"),
    "conn.robot": C("results/robot/cores.csv", cfg("fold14"), "dev_float_theta_peak_deg", "0.01"),
    "repro.provenance": J("results/robot/simulation_record.json", ("rtl_sha256", "rtl/park_core.sv"), "0" * 64),
    "repro.versions": J("results/tests/versions_vcs.json", "python", "3.11.0"),
    "repro.times": C("results/synth/campaigns.csv", {"campaign": "sweep"}, "failed_runs", "1"),
    "table.five": C(D, cfg("pipe14"), "gls_energy_per_transform_pj", ""),
    "table.area_blocks": C(D, cfg("rfold14"), "syn_common_area_datapath_um2", "100.00"),
    "table.layout": C(D, cfg("rpipe14"), "pnr_cell_area_um2", ""),
}


def test_every_claim_with_a_statement_has_a_doctored_case():
    with_statement = {c.id for c in REGISTRY if c.statement is not None}
    assert with_statement <= set(DOCTOR), sorted(with_statement - set(DOCTOR))
    named = {k.split("#")[0] for k in DOCTOR}
    assert named <= {c.id for c in REGISTRY}, sorted(named - {c.id for c in REGISTRY})


@pytest.mark.parametrize("case", sorted(DOCTOR))
def test_each_assertion_fails_on_a_doctored_copy(case, tmp_path):
    spec = DOCTOR[case]
    cid = case.split("#")[0]
    if spec[0] == "csv":
        _, rel, edits = spec
        changed = {rel: _csv_edit(rel, edits)}
    elif spec[0] == "text":
        _, rel, old, new = spec
        changed = {rel: _text_edit(rel, old, new)}
    else:
        _, rel, path, value = spec
        changed = {rel: _json_edit(rel, path, value)}
    _mirror(tmp_path / "repo", ROOT, changed)
    ctx = context_from_files(tmp_path / "repo")
    c = next(c for c in REGISTRY if c.id == cid)
    r = claims.evaluate_one(ctx, c)
    assert not r.holds, f"{cid} still holds after doctoring {rel}: {r.text}"
    # and the same claim holds on the untouched files
    assert claims.evaluate_one(context_from_files(), c).holds


# ------------------------------------------------- kind and stage of each number

FAMILY = {claims.MEASURED: "measured", claims.DERIVED: "measured", claims.ESTIMATED: "estimated",
          claims.PREDICTED: "predicted"}
POWER_SOURCE = re.compile(r"^results/gls/energy_area_time\.csv$|^results/pnr/power\.csv$|^results/gls/hold_rate\.csv$")


def test_every_printed_number_has_a_kind_and_a_stage(results):
    for r in results:
        kinds = r.number_kinds()
        assert len(kinds) == len(r.numbers), r.claim.id
        for k, stages in kinds:
            assert k in KINDS and k != claims.MIXED, (r.claim.id, k)
            assert stages, r.claim.id


def test_a_claim_declares_the_kind_its_numbers_have(results):
    """A claim whose numbers are measured (or derived from measured values),
    estimated and predicted in any combination must say so (MIXED); one kind
    of number, one kind of claim. Targets, design values and assumptions are
    conditions and do not count."""
    for r in results:
        kinds = [k for k, _ in r.number_kinds()]
        fams = {FAMILY[k] for k in kinds if k in FAMILY}
        if r.claim.kind == claims.MIXED:
            assert len(set(kinds)) > 1, (r.claim.id, kinds)
        else:
            assert len(fams) <= 1, (r.claim.id, r.claim.kind, sorted(set(kinds)))
            if fams:
                assert FAMILY.get(r.claim.kind) == fams.pop(), (r.claim.id, r.claim.kind, sorted(set(kinds)))


def test_power_and_energy_are_never_labelled_measured(results):
    """Every number read from a power or energy estimate is an estimate,
    whatever arithmetic made it (a ratio of two estimates is an estimate)."""
    seen = 0
    for r in results:
        for (text, src), (k, _) in zip(r.numbers, r.number_kinds()):
            if any(POWER_SOURCE.search(f) and re.search(r"_pj|_uw|power|energy", c) for f, c in src):
                seen += 1
                assert k == claims.ESTIMATED, (r.claim.id, text, sorted(src), k)
    assert seen > 10


def test_the_accuracy_target_is_a_target_and_robot_parameters_are_design_values(results):
    R = {r.claim.id: r for r in results}
    target = R["rq1.target"].values["target"]
    assert claims.value_kind(target.src)[0] == claims.TARGET
    tick = R["ans.conditions"].values["tick_us"]
    assert claims.value_kind(tick.src, tick.derived) == (claims.DESIGN, ("params",))


def test_a_ratio_of_read_values_is_derived_and_a_unit_change_is_not():
    from report.provenance import Val
    a = Val(2.0, {("results/synth/synth_summary.csv", "area_total_cell_um2")})
    b = Val(4.0, {("results/synth/synth_summary.csv", "area_total_cell_um2")})
    assert (a / b).derived and (100 * (a / b - 1)).derived
    assert not (a * 1e6).derived and not (a / 1000).derived and not (-a).derived
    assert claims.value_kind((a / b).src, (a / b).derived)[0] == claims.DERIVED
    assert claims.value_kind(a.src, a.derived)[0] == claims.MEASURED
    e = Val(3.0, {("results/gls/energy_area_time.csv", "est_energy_per_transform_pj")})
    f = Val(1.0, {("results/pnr/power.csv", "energy_per_transform_pj")})
    k, st = claims.value_kind((e / f).src, True)
    assert k == claims.ESTIMATED and set(st) == {"gls", "pnr_power"}


def test_an_unknown_source_stops_instead_of_guessing():
    with pytest.raises(KeyError):
        claims.source_kind("results/new_track/thing.csv", "x")


def test_the_origin_column_of_a_variant_file_is_its_own():
    assert claims.origin_column("syn_ach_area_um2") == "area_um2"
    assert claims.origin_column("syn_ach_area_um2", "results/synth/achieved_clock_ablation.csv") == "area_at_achieved_um2"
    assert claims.origin_column("cyc_ii_cycles") == "measured_ii_steady_min (= max) (sim vcs)"
