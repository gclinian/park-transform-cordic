"""The joined design table: one row per configuration, every track's numbers.

Rows: the 43 configurations of ``params/manifest.json`` in manifest order,
then the named variants of ``results/synth/achieved_clock_ablation.csv``
(HOLD_COEF = 0, input paths untimed). The key is the configuration name, the
same string in every results directory; a variant is ``<base>-<variant>``.

Conventions (stated again in the generated column dictionary):

* values are copied as the source file writes them; derived values are
  computed here and say so in the dictionary;
* an empty cell means *not measured* (or not applicable), never zero;
* the kind (measured, estimated, derived, design value, target) and the
  stage of every value column are given once, in the column dictionary.
  Where a row's value comes from somewhere other than the column states,
  the row's provenance column says so (``acc_measured_on``,
  ``cyc_measured_on``, ``syn_common_campaign``, ``syn_ach_source``,
  ``gls_duty_trace``).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from analysis.sources import Sources

MANIFEST = "params/manifest.json"
F_ACC = "results/accuracy/accuracy_summary.csv"
F_EQUIV = "results/accuracy/schedule_equivalence.csv"
F_CYC = "results/cycle/cycle.csv"
F_TESTS = "results/tests/summary_vcs.csv"
F_CAMPAIGNS = "results/synth/campaigns.csv"
F_SYN = "results/synth/synth_summary.csv"
F_PERF = "results/synth/performance.csv"
F_ACH = "results/synth/achieved_clock.csv"
F_ACH_EXT = "results/synth/achieved_clock_extension.csv"
F_ACH_ABL = "results/synth/achieved_clock_ablation.csv"
F_GLS = "results/gls/energy_area_time.csv"
F_GLS_REC = "results/gls/power_record.json"
F_PNR_CLK = "results/pnr/achieved_clock.csv"
F_PNR_PWR = "results/pnr/power.csv"
F_ROBOT = "results/robot/cores.csv"

VARIANT_MEANING = {"hold0": "HOLD_COEF = 0", "inputs0": "input paths untimed"}


class JoinError(RuntimeError):
    """A source row is missing, duplicated or inconsistent with another track."""


@dataclass(frozen=True)
class Column:
    name: str
    unit: str
    kind: str
    stage: str          # key of STAGE_TEXT, resolved when the dictionary is written
    source: str
    definition: str


# Kinds
ID, DESIGN, MEAS, EST, DERIVED, TARGET, PROV = (
    "identifier", "design value", "measured", "estimated", "derived from measured values", "target", "provenance")

COLUMNS: list[Column] = [
    Column("config", "", ID, "contract", MANIFEST + "; " + F_ACH_ABL + ": config",
           "configuration name (docs/DESIGN.md 9.3); a variant is <base>-<variant>"),
    Column("base_config", "", ID, "contract", "derived from config",
           "the manifest configuration a variant modifies; the configuration itself otherwise"),
    Column("variant", "", DESIGN, "contract", F_ACH_ABL + ": variant",
           "empty for a manifest configuration; HOLD_COEF = 0 (folded cores loading the register after the "
           "rotation on every edge) or input paths untimed (every path from a data input declared false in "
           "synthesis: another constraint set, not another design)"),
    Column("arch", "", DESIGN, "contract", MANIFEST + ": arch",
           "lut (quarter-wave table), fold / pipe (folded / pipelined CORDIC feeding four multipliers), "
           "rfold / rpipe (folded / pipelined CORDIC rotating the input vector, no multiplier)"),
    Column("family", "", DESIGN, "contract", "model/parkfx Config.family",
           "lut, cordic or rotator: configurations of one family and precision compute bit-identical results"),
    Column("schedule", "", DESIGN, "contract", "model/parkfx Config.folded",
           "folded (one stage reused, in_ready = ~busy), pipelined (a register after every UNROLL "
           "micro-rotations) or table (LUT)"),
    Column("has_multipliers", "", DESIGN, "contract", "model/parkfx Config.has_datapath",
           "yes when the trig engine feeds the four multipliers of park_datapath"),
    Column("role", "", DESIGN, "contract", MANIFEST + ": role", "manifest role; ablation for a variant"),
    Column("default_design", "", DESIGN, "contract", MANIFEST + ": defaults, and their rotator counterparts",
           "yes for the five designs every track measures (the manifest defaults and the rotator cores with "
           "the same N_ITER)"),
    Column("precision_parameter", "", DESIGN, "contract", "model/parkfx Config", "LUT_BITS or N_ITER"),
    Column("precision", "", DESIGN, "contract", MANIFEST + ": lut_bits or n_iter",
           "value of the precision parameter"),
    Column("rom_intervals", "intervals", DESIGN, "contract", "2^LUT_BITS",
           "quarter-wave table intervals (LUT rows only)"),
    Column("unroll", "", DESIGN, "contract", MANIFEST + ": unroll (default 1)",
           "micro-rotations per clock (CORDIC and rotator rows only)"),
    Column("rotation_cycles", "cycles", DESIGN, "contract", "model/parkfx Config.rotation_cycles",
           "C = ceil(N_ITER / UNROLL) (CORDIC and rotator rows only)"),
    Column("hold_coef", "", DESIGN, "contract", "docs/DESIGN.md 3.5, 9.2; variant",
           "folded rows only: 1 = the register after the rotation loads only with a result"),
    # accuracy
    Column("acc_peak_err_pu", "p.u.", MEAS, "rtl_accuracy", F_ACC + ": peak_abs_err_pu, stimulus_set combined",
           "largest absolute component error of the RTL outputs against the float64 oracle over every tested "
           "vector of norm <= 1 (union of the stimulus sets)"),
    Column("acc_peak_err_lsb", "output LSB", MEAS, "rtl_accuracy", F_ACC + ": peak_abs_err_lsb, combined",
           "the same peak in output LSB (2^-14 p.u.)"),
    Column("acc_rmse_axis_sweep_pu", "p.u.", MEAS, "rtl_accuracy", F_ACC + ": rmse_pu, stimulus_set axis_sweep",
           "component RMS error over every phase code of the unit axis vectors, both modes"),
    Column("acc_rmse_unit_disk_pu", "p.u.", MEAS, "rtl_accuracy", F_ACC + ": rmse_pu, stimulus_set unit_disk",
           "component RMS error over seeded random vectors of the unit disk"),
    Column("acc_target_pu", "p.u.", TARGET, "contract", MANIFEST + ": accuracy_target_pu",
           "the common accuracy target: peak component error"),
    Column("acc_meets_target", "", DERIVED, "rtl_accuracy", F_ACC + ": meets_target, combined",
           "pass when acc_peak_err_pu <= acc_target_pu"),
    Column("acc_peak_found_in", "", PROV, "rtl_accuracy", F_ACC + ": worst_stimulus_set, combined",
           "the stimulus set whose vector gave the peak (aimed: the error-model search; aimed_cross: the other "
           "family's aimed set)"),
    Column("acc_measured_on", "", PROV, "rtl_accuracy", F_ACC + "; " + F_EQUIV,
           "the configuration whose RTL outputs the accuracy columns are; for an UNROLL > 1 row or a HOLD_COEF = 0 "
           "variant, its UNROLL = 1 / default row, whose output sequence it reproduced bit for bit on every "
           "stimulus set of results/accuracy; for an input-paths-untimed variant, the same RTL"),
    Column("acc_equivalence_sets", "sets", MEAS, "rtl_accuracy", F_EQUIV + ": identical",
           "stimulus sets on which this row's RTL gave output sequences identical to acc_measured_on "
           "(rows measured on another configuration only)"),
    # cycles
    Column("cyc_latency_cycles", "cycles", MEAS, "rtl_cycles", F_CYC + ": measured_latency_min (= max), sim vcs",
           "output transfer edge minus input transfer edge, the same for all transactions of the run"),
    Column("cyc_ii_cycles", "cycles", MEAS, "rtl_cycles", F_CYC + ": measured_ii_steady_min (= max), sim vcs",
           "initiation interval: edges between consecutive accepted inputs with a request offered on every cycle"),
    Column("cyc_latency_contract", "cycles", DESIGN, "contract", "model/parkfx Config.latency",
           "latency of the design contract (docs/DESIGN.md 9.3)"),
    Column("cyc_ii_contract", "cycles", DESIGN, "contract", "model/parkfx Config.ii",
           "II of the design contract (docs/DESIGN.md 9.3)"),
    Column("cyc_measured_on", "", PROV, "rtl_cycles", F_CYC + "; " + F_EQUIV,
           "where the cycle columns were measured: results/cycle for a manifest row, the accuracy track's "
           "HOLD_COEF = 0 streams (latency_observed, accept_interval_observed) for that variant, the base "
           "configuration's run for an input-paths-untimed variant (same RTL)"),
    Column("reg_ok", "", MEAS, "rtl_regression", F_TESTS + ": ok",
           "regression outcome: scoreboard clean, no failed test, contract cycles observed"),
    Column("reg_transactions", "", MEAS, "rtl_regression", F_TESTS + ": transactions",
           "transactions the regression scored on this configuration"),
    # synthesis at the common clock
    Column("syn_common_period_ns", "ns", TARGET, "syn", F_SYN + ": period_constraint_ns",
           "clock constraint of the run used: the common clock of the synthesis track (" + F_CAMPAIGNS
           + ": common_period_ns)"),
    Column("syn_common_campaign", "", PROV, "syn", F_SYN + ": campaign",
           "synthesis campaign of the run used (common; extension for the two UNROLL > 1 rows that met the "
           "common clock; hold or inputs for a variant); empty when no run at the common clock met timing"),
    Column("syn_common_met", "", MEAS, "syn", F_SYN + ": met", "timing met at the common clock"),
    Column("syn_common_area_um2", "um^2", MEAS, "syn", F_SYN + ": area_total_cell_um2", "total standard-cell area"),
    Column("syn_common_area_seq_um2", "um^2", MEAS, "syn", F_SYN + ": area_seq_um2", "sequential cell area"),
    Column("syn_common_area_rom_um2", "um^2", MEAS, "syn", F_SYN + ": area_rom_um2",
           "the two sine-table copies (LUT rows)"),
    Column("syn_common_area_engine_um2", "um^2", MEAS, "syn", F_SYN + ": area_trig_engine_um2",
           "trig engine u_trig without the sine tables"),
    Column("syn_common_area_datapath_um2", "um^2", MEAS, "syn", F_SYN + ": area_datapath_um2",
           "park_datapath u_dp (four multipliers, sums, rounding, registers)"),
    Column("syn_common_area_multipliers_um2", "um^2", MEAS, "syn", F_SYN + ": area_dp_products_um2",
           "combinational cells of u_dp in the fan-in of its four product registers: the four multipliers"),
    Column("syn_common_area_rotator_um2", "um^2", MEAS, "syn", F_SYN + ": area_rotator_um2",
           "rotator u_rot (rotator rows)"),
    Column("syn_common_area_input_scaling_um2", "um^2", MEAS, "syn", F_SYN + ": area_in_xy_um2",
           "logic between the x, y pins and the first registers (the rotators' gain compensation)"),
    Column("syn_common_ff", "", MEAS, "syn", F_SYN + ": ff_count", "flip-flops"),
    Column("syn_common_cells", "", MEAS, "syn", F_SYN + ": total_cells", "standard cells"),
    # synthesis at the achieved clock
    Column("syn_ach_period_ns", "ns", MEAS, "syn", F_PERF + " (" + F_ACH_ABL + "): achieved_period_ns",
           "smallest clock period of the synthesis ladder with non-negative worst slack"),
    Column("syn_ach_first_fail_ns", "ns", MEAS, "syn", F_PERF + " (" + F_ACH_ABL + "): first_fail_below_ns",
           "largest failing ladder period below it: the true limit lies between the two"),
    Column("syn_ach_bracket_pct", "%", DERIVED, "syn", F_PERF + " (" + F_ACH_ABL + "): bracket_pct",
           "relative width of that bracket"),
    Column("syn_ach_limiting_stage", "", MEAS, "syn", F_PERF + " (" + F_ACH_ABL + "): limiting_stage_at_first_fail",
           "pipeline stage that fails first one ladder step below (a = b: tied within the synthesis track's slack resolution)"),
    Column("syn_ach_limiting_class", "", MEAS, "syn", F_PERF + " (" + F_ACH_ABL + "): limiting_class_at_first_fail",
           "path class that fails first there (reg2reg, in2reg)"),
    Column("syn_ach_in2reg_slack_at_first_fail_ns", "ns", MEAS, "syn",
           F_ACH + ", " + F_ACH_EXT + ", " + F_ACH_ABL + ": in2reg_slack_at_first_fail_ns",
           "worst input-to-register slack one ladder step below: zero or negative means the achieved clock "
           "may depend on the input delay the synthesis flow assumes"),
    Column("syn_ach_area_um2", "um^2", MEAS, "syn", F_PERF + ": area_um2 (" + F_ACH_ABL + ": area_at_achieved_um2)",
           "total cell area of the run at the achieved period"),
    Column("syn_ach_ff", "", MEAS, "syn", F_PERF + ": ff_count (" + F_ACH_ABL + ": ff_at_achieved)",
           "flip-flops of that run"),
    Column("syn_ach_source", "", PROV, "syn", F_PERF + "; " + F_ACH_ABL, "file and campaign of the achieved-clock run"),
    Column("time_per_transform_ns", "ns", DERIVED, "derived_syn",
           "cyc_ii_cycles x syn_ach_period_ns", "interval between independent transforms at full rate"),
    Column("latency_ns", "ns", DERIVED, "derived_syn", "cyc_latency_cycles x syn_ach_period_ns",
           "time from input to output transfer of one transform"),
    Column("throughput_mtps", "M transforms/s", DERIVED, "derived_syn", "1000 / time_per_transform_ns",
           "sustained rate of independent transforms"),
    # gate level
    Column("gls_period_ns", "ns", TARGET, "gls", F_GLS + ": clock_period_ns",
           "clock of the gate-level simulation and power analysis (the synthesis common clock)"),
    Column("gls_energy_per_transform_pj", "pJ", EST, "gls", F_GLS + ": est_energy_per_transform_pj",
           "core power in a full-rate stream x period x II (switching, internal, clock net, leakage)"),
    Column("gls_dynamic_energy_per_transform_pj", "pJ", EST, "gls", F_GLS + ": est_dynamic_energy_per_transform_pj",
           "the same without leakage"),
    Column("gls_stream_power_uw", "uW", EST, "gls", F_GLS + ": est_stream_power_uw",
           "average power in the full-rate stream"),
    Column("gls_duty_power_uw", "uW", EST, "gls", F_GLS + ": est_duty_power_uw",
           "average power at the robot duty: one forward and one inverse transform per control tick of params/robot.json, idle otherwise"),
    Column("gls_duty_trace", "", PROV, "gls", F_GLS_REC + ": configs.<config>.robot_slice.trace",
           "robot trace whose inputs drove the duty workload"),
    # place and route
    Column("pnr_achieved_period_ns", "ns", MEAS, "pnr", F_PNR_CLK + ": achieved_period_ns, campaign ladder",
           "fastest closing ladder period after layout, with IC Compiler's implementation margin"),
    Column("pnr_achieved_range_min_ns", "ns", DERIVED, "pnr", F_PNR_CLK + ": achieved_range_ns",
           "lower end of the achieved period allowing for the measured tool noise"),
    Column("pnr_achieved_range_max_ns", "ns", DERIVED, "pnr", F_PNR_CLK + ": achieved_range_ns",
           "upper end of that range"),
    Column("pnr_first_fail_ns", "ns", MEAS, "pnr", F_PNR_CLK + ": first_failing_below_ns",
           "next ladder period below, which failed"),
    Column("pnr_time_per_transform_ns", "ns", DERIVED, "derived_pnr", "cyc_ii_cycles x pnr_achieved_period_ns",
           "interval between independent transforms at the post-route achieved clock"),
    Column("pnr_common_period_ns", "ns", TARGET, "pnr", F_PNR_CLK + ": common_period_ns",
           "fastest ladder period at which all five placed designs close"),
    Column("pnr_cell_area_um2", "um^2", MEAS, "pnr", F_PNR_CLK + ": area_std_cells_at_common_um2",
           "standard-cell area after place and route at the common period (clock tree and hold buffers included, "
           "fillers excluded)"),
    Column("pnr_syn_cell_area_um2", "um^2", MEAS, "syn", F_PNR_CLK + ": syn_area_at_common_um2",
           "post-synthesis cell area of the netlist that was placed (synthesised at the place-and-route common period)"),
    Column("pnr_area_growth_pct", "%", DERIVED, "pnr", F_PNR_CLK + ": area_growth_at_common_pct",
           "growth of the cell area in place and route"),
    Column("pnr_energy_per_transform_pj", "pJ", EST, "pnr_power", F_PNR_PWR + ": energy_per_transform_pj",
           "post-route power in a full-rate stream x period x II"),
    Column("pnr_dynamic_energy_per_transform_pj", "pJ", EST, "pnr_power", F_PNR_PWR + ": dynamic_energy_per_transform_pj",
           "the same without leakage"),
    Column("pnr_stream_power_uw", "uW", EST, "pnr_power", F_PNR_PWR + ": power_total_uw",
           "post-route average power in the full-rate stream"),
    # robot
    Column("robot_cycles_per_tick", "cycles", MEAS, "robot", F_ROBOT + ": cycles_per_tick_min (= max)",
           "forward plus inverse latency per control tick in the closed loop"),
    Column("robot_tracking_peak_deg", "deg", MEAS, "robot", F_ROBOT + ": tracking_peak_deg",
           "largest joint-angle tracking error over the trajectory"),
    Column("robot_dev_float_peak_deg", "deg", MEAS, "robot", F_ROBOT + ": dev_float_theta_peak_deg",
           "largest joint-angle deviation from the float64 run of the same loop"),
]

STAGE_TEXT_STATIC = {
    "contract": "design contract (params/manifest.json, docs/DESIGN.md, model/parkfx); no measurement",
    "rtl_accuracy": "RTL simulation (VCS) of every output against the float64 oracle of the decoded input codes",
    "rtl_cycles": "RTL simulation (VCS), zero delay: event log of a continuous stream with an always-ready sink",
    "rtl_regression": "RTL regression (VCS, make test)",
    "robot": "closed-loop robot simulation with the RTL in the loop (VCS), one trajectory",
}


@dataclass
class Coverage:
    """Which rows of each source file the join used, and why the rest not."""

    rows: list[dict[str, str]] = field(default_factory=list)

    def add(self, file: str, selection: str, count: int, used: bool, reason: str) -> None:
        self.rows.append({"file": file, "rows": selection, "count": str(count),
                          "used": "yes" if used else "no", "reason": reason})


def _one(rows: list[dict], what: str) -> dict:
    if len(rows) != 1:
        raise JoinError(f"{what}: expected one source row, found {len(rows)}")
    return rows[0]


def _unique(rows: list[dict], keys: tuple[str, ...], what: str) -> None:
    seen = set()
    for r in rows:
        k = tuple(r[c] for c in keys)
        if k in seen:
            raise JoinError(f"{what}: duplicate row {dict(zip(keys, k))}")
        seen.add(k)


def _variant_base(name: str) -> tuple[str, str]:
    base, _, variant = name.partition("-")
    if variant not in VARIANT_MEANING:
        raise JoinError(f"unknown variant '{variant}' of {name} in {F_ACH_ABL}")
    return base, variant


def build_designs(src: Sources) -> tuple[list[dict[str, str]], Coverage, dict[str, str]]:
    """The joined rows, the coverage record, and the resolved stage texts."""
    from parkfx import Config  # model/ is on the path (pytest.ini, env.sh)

    cov = Coverage()
    manifest = src.json(MANIFEST)
    target = manifest["accuracy_target_pu"]
    configs = [c["name"] for c in manifest["configs"]]
    roles = {c["name"]: c["role"] for c in manifest["configs"]}
    defaults = list(manifest["defaults"])
    five = defaults + ["r" + d for d in defaults if Config.from_name(d).arch in ("fold", "pipe")]

    ablation = src.csv(F_ACH_ABL)
    _unique(ablation, ("config",), F_ACH_ABL)
    variants = [r["config"] for r in ablation]
    names = configs + variants
    rows: dict[str, dict[str, str]] = {n: {} for n in names}

    # identity
    for n in names:
        base, variant = (n, "") if n in configs else _variant_base(n)
        cfg = Config.from_name(base)
        r = rows[n]
        r.update(config=n, base_config=base, variant=VARIANT_MEANING.get(variant, ""), arch=cfg.arch,
                 family=cfg.family,
                 schedule="table" if cfg.arch == "lut" else ("folded" if cfg.folded else "pipelined"),
                 has_multipliers="yes" if cfg.has_datapath else "no",
                 role=roles[n] if n in configs else "ablation",
                 default_design="yes" if n in five else "no",
                 precision_parameter="LUT_BITS" if cfg.arch == "lut" else "N_ITER",
                 precision=str(cfg.precision),
                 rom_intervals=str(2 ** cfg.precision) if cfg.arch == "lut" else "",
                 unroll="" if cfg.arch == "lut" else str(cfg.unroll),
                 rotation_cycles="" if cfg.arch == "lut" else str(cfg.rotation_cycles),
                 hold_coef=("0" if variant == "hold0" else "1") if cfg.folded else "",
                 cyc_latency_contract=str(cfg.latency), cyc_ii_contract=str(cfg.ii))

    # accuracy
    acc = src.csv(F_ACC)
    _unique(acc, ("config", "stimulus_set"), F_ACC)
    equiv = src.csv(F_EQUIV)
    _unique(equiv, ("variant", "stimulus_set"), F_EQUIV)
    used_sets = {"combined", "axis_sweep", "unit_disk"}
    for n in names:
        r = rows[n]
        base = r["base_config"]
        cfg = Config.from_name(base)
        measured_on = base
        if r["variant"] == "" and cfg.unroll != 1:
            measured_on = Config(cfg.arch, n_iter=cfg.n_iter).name
            eq = [e for e in equiv if e["variant"] == n]
        elif r["variant"] == VARIANT_MEANING["hold0"]:
            eq = [e for e in equiv if e["config"] == base and e["parameter"] == "HOLD_COEF" and e["value"] == "0"]
        else:
            eq = None
        if eq is not None:
            if not eq or any(e["reference"] != measured_on for e in eq):
                raise JoinError(f"{F_EQUIV}: no equivalence rows of {n} against {measured_on}")
            if any(e["identical"] != "yes" or e["outputs_differing"] != "0" for e in eq):
                raise JoinError(f"{F_EQUIV}: {n} does not reproduce {measured_on}; its accuracy is not that of {measured_on}")
            r["acc_equivalence_sets"] = str(len(eq))
        mine = {a["stimulus_set"]: a for a in acc if a["config"] == measured_on}
        comb = mine.get("combined")
        if comb is None:
            raise JoinError(f"{F_ACC}: no combined row of {measured_on}")
        if comb["rtl_vs_oracle_mismatches"] != "0":
            raise JoinError(f"{F_ACC}: {measured_on} has RTL-oracle mismatches")
        if float(comb["target_pu"]) != float(target):
            raise JoinError(f"{F_ACC}: target {comb['target_pu']} differs from {MANIFEST} {target}")
        r.update(acc_peak_err_pu=comb["peak_abs_err_pu"], acc_peak_err_lsb=comb["peak_abs_err_lsb"],
                 acc_rmse_axis_sweep_pu=mine["axis_sweep"]["rmse_pu"],
                 acc_rmse_unit_disk_pu=mine["unit_disk"]["rmse_pu"],
                 acc_target_pu=str(target), acc_meets_target=comb["meets_target"],
                 acc_peak_found_in=comb["worst_stimulus_set"],
                 acc_measured_on="itself" if measured_on == n else measured_on)
    for s in sorted({a["stimulus_set"] for a in acc}):
        k = sum(a["stimulus_set"] == s for a in acc)
        cov.add(F_ACC, f"stimulus_set {s}", k, s in used_sets,
                "peak of the union, RMS error per set" if s in used_sets
                else "per-set peak; the combined row holds the largest of them")
    eq_used = {e["variant"] for e in equiv if e["variant"] in names or " HOLD_COEF=0" in e["variant"]}
    cov.add(F_EQUIV, "every row", len(equiv), True,
            f"{len(eq_used)} variants: their outputs equal those of the row whose accuracy they take")

    # cycles
    cyc = src.csv(F_CYC)
    for n in configs:
        c = _one([x for x in cyc if x["config"] == n and x["sim"] == "vcs"], f"{F_CYC} {n} vcs")
        if c["measured_latency_min"] != c["measured_latency_max"] or c["measured_ii_steady_min"] != c["measured_ii_steady_max"]:
            raise JoinError(f"{F_CYC}: {n} latency or II not constant")
        if (c["design_latency"], c["design_ii"]) != (rows[n]["cyc_latency_contract"], rows[n]["cyc_ii_contract"]):
            raise JoinError(f"{F_CYC}: {n} design cycles differ from model/parkfx")
        rows[n].update(cyc_latency_cycles=c["measured_latency_min"], cyc_ii_cycles=c["measured_ii_steady_min"],
                       cyc_measured_on="itself")
    xr = [x for x in cyc if x["sim"] != "vcs"]
    cov.add(F_CYC, "sim vcs", len(cyc) - len(xr), True, "one continuous-stream run per manifest configuration")
    cov.add(F_CYC, "sim xrun", len(xr), False,
            "cross-check on a second simulator (check_cross_sim: " + ", ".join(sorted({x["check_cross_sim"] for x in xr})) + ")")
    for n in variants:
        r = rows[n]
        if r["variant"] == VARIANT_MEANING["hold0"]:
            eq = [e for e in equiv if e["config"] == r["base_config"] and e["parameter"] == "HOLD_COEF"]
            lat = {e["latency_observed"] for e in eq}
            ii = {e["accept_interval_observed"] for e in eq}
            if len(lat) != 1 or len(ii) != 1:
                raise JoinError(f"{F_EQUIV}: {n} cycles not constant")
            r.update(cyc_latency_cycles=lat.pop(), cyc_ii_cycles=ii.pop(), cyc_measured_on="itself (" + F_EQUIV + ")")
        else:
            b = rows[r["base_config"]]
            r.update(cyc_latency_cycles=b["cyc_latency_cycles"], cyc_ii_cycles=b["cyc_ii_cycles"],
                     cyc_measured_on=r["base_config"] + " (same RTL)")
        if (r["cyc_latency_cycles"], r["cyc_ii_cycles"]) != (r["cyc_latency_contract"], r["cyc_ii_contract"]):
            raise JoinError(f"{n}: measured cycles differ from the contract")

    # regression
    tests = src.csv(F_TESTS)
    for n in configs:
        t = _one([x for x in tests if x["config"] == n], f"{F_TESTS} {n}")
        rows[n].update(reg_ok="yes" if t["ok"] == "True" else "no", reg_transactions=t["transactions"])
    corners = [x for x in tests if x["config"] not in configs]
    cov.add(F_TESTS, "manifest rows", len(tests) - len(corners), True, "regression outcome per configuration")
    cov.add(F_TESTS, "role corner", len(corners), False, "parameter corners outside the manifest")

    # synthesis at the common clock
    camp = _one([c for c in src.csv(F_CAMPAIGNS) if c["campaign"] == "common"], f"{F_CAMPAIGNS} common")
    common = float(camp["common_period_ns"])
    syn = src.csv(F_SYN)
    at_common = [s for s in syn if abs(float(s["period_constraint_ns"]) - common) < 1e-9]
    used_ids = set()
    prefer = {"": ("common", "extension"), "hold0": ("hold",), "inputs0": ("inputs",)}
    for n in names:
        variant = "" if n in configs else _variant_base(n)[1]
        cands = [s for s in at_common if s["config"] == n and s["met"] == "yes"]
        chosen = None
        for campaign in prefer[variant]:
            hit = [s for s in cands if s["campaign"] == campaign]
            if hit:
                chosen = _one(hit, f"{F_SYN} {n} {campaign} at the common clock")
                break
        if chosen is None:
            continue
        for s in cands:
            if s is not chosen and (s["area_total_cell_um2"], s["ff_count"]) != (chosen["area_total_cell_um2"], chosen["ff_count"]):
                raise JoinError(f"{F_SYN}: {n} at the common clock differs between campaigns {chosen['campaign']} and {s['campaign']}")
        used_ids.add(id(chosen))
        rows[n].update(syn_common_period_ns=chosen["period_constraint_ns"], syn_common_campaign=chosen["campaign"],
                       syn_common_met=chosen["met"], syn_common_area_um2=chosen["area_total_cell_um2"],
                       syn_common_area_seq_um2=chosen["area_seq_um2"], syn_common_area_rom_um2=chosen["area_rom_um2"],
                       syn_common_area_engine_um2=chosen["area_trig_engine_um2"],
                       syn_common_area_datapath_um2=chosen["area_datapath_um2"],
                       syn_common_area_multipliers_um2=chosen["area_dp_products_um2"],
                       syn_common_area_rotator_um2=chosen["area_rotator_um2"],
                       syn_common_area_input_scaling_um2=chosen["area_in_xy_um2"],
                       syn_common_ff=chosen["ff_count"], syn_common_cells=chosen["total_cells"])
    dup = [s for s in at_common if id(s) not in used_ids and s["met"] == "yes" and s["config"] in names]
    other = [s for s in at_common if id(s) not in used_ids and s not in dup]
    cov.add(F_SYN, "runs at the common clock used", len(used_ids), True, "one run per configuration that met it")
    cov.add(F_SYN, "repeats at the common clock", len(dup), False,
            "the same configuration and period in another campaign, same area and flip-flops (checked)")
    if other:
        cov.add(F_SYN, "other runs at the common clock", len(other), False,
                "timing not met, or a configuration outside this table: " + ", ".join(sorted({f"{s['config']} ({s['campaign']})" for s in other})))
    cov.add(F_SYN, "runs at other periods", len(syn) - len(at_common), False,
            "ladder points; the achieved clock is read from the achieved-clock tables")

    # synthesis at the achieved clock
    perf = src.csv(F_PERF)
    stage_syn = {p["stage"] for p in perf}
    ach_rows = src.csv(F_ACH) + src.csv(F_ACH_EXT) + ablation
    _unique(ach_rows, ("config",), "achieved-clock tables")
    ach = {a["config"]: a for a in ach_rows}
    for n in names:
        r = rows[n]
        a = ach.get(n)
        if a is None:
            raise JoinError(f"no achieved-clock row of {n}")
        if n in configs:
            p = _one([x for x in perf if x["config"] == n], f"{F_PERF} {n}")
            if (p["latency_cycles"], p["ii_cycles"]) != (r["cyc_latency_cycles"], r["cyc_ii_cycles"]):
                raise JoinError(f"{F_PERF}: {n} cycles differ from {F_CYC}")
            if p["achieved_period_ns"] != a["achieved_period_ns"]:
                raise JoinError(f"{F_PERF}: {n} achieved period differs from its achieved-clock table")
            r.update(syn_ach_period_ns=p["achieved_period_ns"], syn_ach_first_fail_ns=p["first_fail_below_ns"],
                     syn_ach_bracket_pct=p["bracket_pct"], syn_ach_limiting_stage=p["limiting_stage_at_first_fail"],
                     syn_ach_limiting_class=p["limiting_class_at_first_fail"], syn_ach_area_um2=p["area_um2"],
                     syn_ach_ff=p["ff_count"], syn_ach_source=f"{F_PERF}, campaign {p['campaign']}")
        else:
            stage_syn.add(a["stage"])
            r.update(syn_ach_period_ns=a["achieved_period_ns"], syn_ach_first_fail_ns=a["first_fail_below_ns"],
                     syn_ach_bracket_pct=a["bracket_pct"], syn_ach_limiting_stage=a["limiting_stage_at_first_fail"],
                     syn_ach_limiting_class=a["limiting_class_at_first_fail"], syn_ach_area_um2=a["area_at_achieved_um2"],
                     syn_ach_ff=a["ff_at_achieved"], syn_ach_source=f"{F_ACH_ABL}, campaign {a['campaign']}")
        r["syn_ach_in2reg_slack_at_first_fail_ns"] = a["in2reg_slack_at_first_fail_ns"]
        period = float(r["syn_ach_period_ns"])
        tpt = int(r["cyc_ii_cycles"]) * period
        r.update(time_per_transform_ns=f"{tpt:.3f}", latency_ns=f"{int(r['cyc_latency_cycles']) * period:.3f}",
                 throughput_mtps=f"{1000.0 / tpt:.2f}")
        if n in configs:
            p = _one([x for x in perf if x["config"] == n], n)
            if abs(float(p["time_per_transform_ns"]) - tpt) > 5e-4:
                raise JoinError(f"{F_PERF}: {n} time per transform {p['time_per_transform_ns']} != II x period {tpt}")
    cov.add(F_PERF, "every row", len(perf), True, "achieved clock of every manifest configuration")
    cov.add(F_ACH_ABL, "every row", len(ablation), True, "the variants and their achieved clocks")
    if len(stage_syn) != 1:
        raise JoinError(f"synthesis stage differs between rows: {sorted(stage_syn)}")

    # gate level
    gls = src.csv(F_GLS)
    _unique(gls, ("config",), F_GLS)
    if not set(five) <= {g["config"] for g in gls}:
        raise JoinError(f"{F_GLS}: misses {sorted(set(five) - {g['config'] for g in gls})} of the five designs")
    rec = src.json(F_GLS_REC)["configs"]
    for g in gls:
        n = g["config"]
        if n not in rows:
            raise JoinError(f"{F_GLS}: {n} is not a row of the table")
        r = rows[n]
        if g["area_um2"] != r.get("syn_common_area_um2") or g["clock_period_ns"] != r.get("syn_common_period_ns"):
            raise JoinError(f"{F_GLS}: {n} netlist area or clock differs from the synthesis run at the common clock")
        if (g["ii"], g["latency"]) != (r["cyc_ii_cycles"], r["cyc_latency_cycles"]):
            raise JoinError(f"{F_GLS}: {n} cycles differ")
        r.update(gls_period_ns=g["clock_period_ns"], gls_energy_per_transform_pj=g["est_energy_per_transform_pj"],
                 gls_dynamic_energy_per_transform_pj=g["est_dynamic_energy_per_transform_pj"],
                 gls_stream_power_uw=g["est_stream_power_uw"], gls_duty_power_uw=g["est_duty_power_uw"],
                 gls_duty_trace=rec[n]["robot_slice"]["trace"])
    cov.add(F_GLS, "every row", len(gls), True, "one netlist per row")
    gls_basis = {p["basis"] for p in src.csv("results/gls/power.csv") if p["workload"] in ("stream", "duty")}
    if len(gls_basis) != 1:
        raise JoinError(f"gate-level power basis differs between rows: {sorted(gls_basis)}")

    # place and route
    pclk = src.csv(F_PNR_CLK)
    ladder = [p for p in pclk if p["campaign"] == "ladder"]
    _unique(ladder, ("config",), F_PNR_CLK + " campaign ladder")
    if sorted(p["config"] for p in ladder) != sorted(five):
        raise JoinError(f"{F_PNR_CLK}: campaign ladder holds {sorted(p['config'] for p in ladder)}, not the five designs {sorted(five)}")
    ppwr = src.csv(F_PNR_PWR)
    stage_pnr = {p["stage"] for p in ladder}
    stage_pwr = {p["stage"] for p in ppwr}
    for p in ladder:
        n = p["config"]
        r = rows[n]
        lo, _, hi = p["achieved_range_ns"].partition("..")
        w = _one([x for x in ppwr if x["config"] == n and x["campaign"] == "ladder"], f"{F_PNR_PWR} {n}")
        if abs(float(w["period_constraint_ns"]) - float(p["common_period_ns"])) > 1e-9:
            raise JoinError(f"{F_PNR_PWR}: {n} power not at the common period")
        if w["ii"] != r["cyc_ii_cycles"]:
            raise JoinError(f"{F_PNR_PWR}: {n} II differs")
        r.update(pnr_achieved_period_ns=p["achieved_period_ns"], pnr_achieved_range_min_ns=lo,
                 pnr_achieved_range_max_ns=hi, pnr_first_fail_ns=p["first_failing_below_ns"],
                 pnr_time_per_transform_ns=f"{int(r['cyc_ii_cycles']) * float(p['achieved_period_ns']):.3f}",
                 pnr_common_period_ns=p["common_period_ns"], pnr_cell_area_um2=p["area_std_cells_at_common_um2"],
                 pnr_syn_cell_area_um2=p["syn_area_at_common_um2"], pnr_area_growth_pct=p["area_growth_at_common_pct"],
                 pnr_energy_per_transform_pj=w["energy_per_transform_pj"],
                 pnr_dynamic_energy_per_transform_pj=w["dynamic_energy_per_transform_pj"],
                 pnr_stream_power_uw=w["power_total_uw"])
    cov.add(F_PNR_CLK, "campaign ladder", len(ladder), True, "the place-and-route flow with its implementation margin")
    for c in sorted({p["campaign"] for p in pclk} - {"ladder"}):
        cov.add(F_PNR_CLK, f"campaign {c}", sum(p["campaign"] == c for p in pclk), False,
                "flow-sensitivity probe; results/pnr states that these are not clock limits of the designs")
    cov.add(F_PNR_PWR, "every row", len(ppwr), True, "post-route power at the common period")

    # robot
    rob = src.csv(F_ROBOT)
    _unique(rob, ("config",), F_ROBOT)
    if sorted(c["config"] for c in rob) != sorted(five):
        raise JoinError(f"{F_ROBOT}: holds {sorted(c['config'] for c in rob)}, not the five designs {sorted(five)}")
    for c in rob:
        n = c["config"]
        if c["cycles_per_tick_min"] != c["cycles_per_tick_max"]:
            raise JoinError(f"{F_ROBOT}: {n} cycles per tick not constant")
        r = rows[n]
        if int(c["cycles_per_tick_min"]) != 2 * int(r["cyc_latency_cycles"]):
            raise JoinError(f"{F_ROBOT}: {n} cycles per tick != twice the measured latency")
        r.update(robot_cycles_per_tick=c["cycles_per_tick_min"], robot_tracking_peak_deg=c["tracking_peak_deg"],
                 robot_dev_float_peak_deg=c["dev_float_theta_peak_deg"])
    cov.add(F_ROBOT, "every row", len(rob), True, "the five designs in the closed loop")

    stages = dict(STAGE_TEXT_STATIC)
    stages["syn"] = stage_syn.pop()
    stages["gls"] = gls_basis.pop()
    stages["pnr"] = "; ".join(sorted(stage_pnr))
    stages["pnr_power"] = "; ".join(sorted(stage_pwr))
    stages["derived_syn"] = f"measured II or latency (RTL simulation) x achieved period ({stages['syn']})"
    stages["derived_pnr"] = f"measured II (RTL simulation) x post-route achieved period ({stages['pnr']})"

    out = []
    names_set = {c.name for c in COLUMNS}
    for n in names:
        extra = set(rows[n]) - names_set
        if extra:
            raise JoinError(f"{n}: values without a column definition: {sorted(extra)}")
        out.append({c.name: rows[n].get(c.name, "") for c in COLUMNS})
    return out, cov, stages


def column_dictionary(stages: dict[str, str]) -> list[dict[str, str]]:
    return [{"column": c.name, "unit": c.unit, "kind": c.kind, "stage": stages[c.stage],
             "source": c.source, "definition": c.definition} for c in COLUMNS]
