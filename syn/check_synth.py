#!/usr/bin/env python3
"""Checks of the synthesis results (results/synth/README.md, "Checks").

1. Flip-flops, from docs/DESIGN.md to the netlist, for every configuration
   (UNROLL = 1 rows and the HOLD_COEF = 0 variants at the common clock,
   UNROLL > 1 rows at their achieved period).  The count of DESIGN.md's
   register inventory, read literally (sections 3.2-3.5, 9.1, 9.2), minus
   the registers the RTL leaves out because their content is constant or
   unused (predicted below, as the RTL header comments state), minus the
   bits elaboration drops because nothing reads them (predicted below), must
   equal the bits elaboration infers.  Then every elaborated bit is followed
   by name (registers_elab.rpt) to the mapped netlist (registers.rpt) or to
   the message that removed it: constant (OPT-1206), unloaded (OPT-1207) or
   merged into an identical register (OPT-1215).  A bit removed without any
   message must be one the design predicts to vanish: every bit of the idle
   u_dp of the rotator cores (docs/DESIGN.md 9.2), and the least significant
   residual-phase bit of a pipelined stage, whose value is fixed by the
   arctangent table (residual_lsb_constant below).  Any other bit removed
   silently fails the check.
2. Area scaling at the common clock: the pipelined cores (CORDIC and
   rotator) grow about linearly with N_ITER (one stage per micro-rotation),
   the folded ones stay nearly flat (one stage reused).
3. Library analysis: no run compiled with only a placeholder alib (OPT-1311).
4. Structure of every run: no latch inferred; the cores with the common
   datapath have exactly four DesignWare multipliers (DW_mult), the rotator
   cores none, and their gain compensation is two multiplications by a
   constant inside datapath-extracted (DP_OP) blocks.
5. Path classes: in every run the worst slack is the smallest of the
   register-to-register, input-to-register, register-to-output and
   input-to-output worst slacks (the split of the timing report is complete).
6. Reruns: two runs of the same configuration, variant and period in
   different campaigns must give the same area, cell and flip-flop counts,
   worst slack and critical path, and, when both wrote a netlist, the same
   netlist apart from Design Compiler's date line.

Writes results/synth/ff_count_check.csv, scaling_check.csv, rerun_check.csv
and checks.csv (one row per check) and exits non-zero if a check fails.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from parse_reports import (RESULTS_DIR, achieved_clock, collect_runs, config_order,  # noqa: E402
                           load_manifest, reference_rows, register_chain, register_group, write_csv)

# Formats of docs/DESIGN.md sections 3 and 9.2.
W, CW, PW, ROMW, XW, ZW, RW = 16, 18, 34, 17, 24, 24, 25
TAG = 2 + 1 + W + W            # quadrant, mode, x_in, y_in carried with a rotation
COEF_STAGE = 1 + 2 * CW + 1 + 2 * W   # engine output register: valid, cos, sin, mode, x, y
DATAPATH = (4 * PW + 1 + 1) + (2 * W + 1)   # section 3.2: D1 products, mode, valid; D2 u, v, out_valid

# Fold check: total area spread over the precision range allowed for "nearly flat".
FOLD_FLAT_SPREAD = 0.10
# Pipe check: minimum coefficient of determination of a straight-line fit.
PIPE_LINEAR_R2 = 0.98


def rotation_cycles(n: int, unroll: int) -> int:
    return -(-n // unroll)


def counter_bits(c: int) -> int:
    """Width of a folded engine's cycle counter (CNT_W in the RTL)."""
    return max(1, math.ceil(math.log2(c))) if c > 1 else 1


def lut_ffs() -> int:
    """Section 3.4: L1 a, b, q, x, y, mode, valid; L2 coefficient stage."""
    return (2 * ROMW + 2 + 2 * W + 1 + 1) + COEF_STAGE


def folded_ffs(n: int, unroll: int = 1) -> int:
    """Sections 3.5, 9.1 folded: x, y, z, cnt, busy, done, held q/mode/x/y, coefficient stage."""
    return (2 * XW + ZW) + counter_bits(rotation_cycles(n, unroll)) + 1 + 1 + TAG + COEF_STAGE


def pipe_ffs(n: int, unroll: int = 1) -> int:
    """Sections 3.5, 9.1 pipelined, read literally: P0 registers pre (z0, x0,
    y0), P1 .. PC register the rotation cycles (x, y, z), each stage with
    valid and the tag; P(C+1) is the coefficient stage."""
    return (rotation_cycles(n, unroll) + 1) * (1 + 2 * XW + ZW + TAG) + COEF_STAGE


def rfold_ffs(n: int, unroll: int = 1) -> int:
    """Section 9.2 folded rotator: x, y (RW), z, cnt, busy, done; output u, v, out_valid."""
    return (2 * RW + ZW) + counter_bits(rotation_cycles(n, unroll)) + 1 + 1 + (2 * W + 1)


def rpipe_ffs(n: int, unroll: int = 1) -> int:
    """Section 9.2 pipelined rotator: R0 .. R(C-1) x, y, z, valid; RC x, y,
    valid (it drops z); R(C+1) u, v, out_valid."""
    c = rotation_cycles(n, unroll)
    return c * (2 * RW + ZW + 1) + (2 * RW + 1) + (2 * W + 1)


def engine_ffs(cfg: dict) -> int:
    n, u = cfg.get("n_iter", 14), cfg.get("unroll", 1)
    return {"lut": lut_ffs, "fold": lambda: folded_ffs(n, u), "pipe": lambda: pipe_ffs(n, u),
            "rfold": lambda: rfold_ffs(n, u), "rpipe": lambda: rpipe_ffs(n, u)}[cfg["arch"]]()


def design_md_count(cfg: dict) -> int:
    """Register bits of one configuration as docs/DESIGN.md lists them: the
    engine or rotator plus park_datapath, which park_core instantiates for
    every ARCH (section 4; idle for the rotators, section 9.2)."""
    return engine_ffs(cfg) + DATAPATH


def rtl_omitted_bits(cfg: dict) -> int:
    """DESIGN.md register bits the RTL does not declare, because their content
    is constant or unused (stated in the header comment of trig_cordic_pipe):
    P0 does not store the start vector (x0, y0) = (X0[N], 0), a constant, and
    PC does not store z, which post-rotation does not read.  (The rotator's
    RC without z is already in DESIGN.md's inventory.)"""
    return 2 * XW + ZW if cfg["arch"] == "pipe" else 0


def last_stage_steps(cfg: dict) -> int:
    n, u = cfg.get("n_iter", 14), cfg.get("unroll", 1)
    return n - (rotation_cycles(n, u) - 1) * u


def unread_bits(cfg: dict) -> int:
    """Register bits the RTL writes but never reads.

    In a pipelined engine the residual phase registered in front of the last
    rotation stage feeds that stage's micro-rotations.  When the stage holds
    exactly one, only the residual's sign (its direction) is read, and the
    new residual is not registered, so its ZW-1 lower bits have no reader.
    With two or more chained in the last stage every bit is read."""
    if cfg["arch"] in ("pipe", "rpipe") and last_stage_steps(cfg) == 1:
        return ZW - 1
    return 0


def residual_lsb_constant(cfg: dict) -> set[str]:
    """Residual-phase bits of the pipelined engines whose value is fixed.

    z0 = {2'b00, theta[13:0], 8'b0} is even, and a micro-rotation adds or
    subtracts ATAN[i], so bit 0 of the residual after micro-rotations
    0 .. k-1 is the parity of ATAN[0] + ... + ATAN[k-1] for every input:
    a constant in every stage that registers z.  Returned as register-group
    and bit names of the stages that hold a residual (P1 .. P(C-1), R1 ..
    R(C-1))."""
    if cfg["arch"] not in ("pipe", "rpipe"):
        return set()
    c = rotation_cycles(cfg["n_iter"], cfg.get("unroll", 1))
    inst = "g_pipe_u_trig" if cfg["arch"] == "pipe" else "g_rpipe_u_rot"
    return {f"{inst}/rot_z_reg_{k}__0_" for k in range(1, c)}


def predicted_silent(cfg: dict, name: str) -> str:
    """Why a register bit removed without a message was predicted to go, or ''."""
    if cfg["arch"] in ("rfold", "rpipe") and register_group(name).startswith("u_dp/"):
        return "idle datapath of a rotator core (DESIGN.md 9.2)"
    if name in residual_lsb_constant(cfg):
        return "residual-phase bit 0, fixed by the parity of the arctangent table"
    return ""


def ff_check(reference: list[dict]) -> tuple[list[dict], bool]:
    rows, ok = [], True
    for r in reference:
        cfg = r["_cfg"]
        design_md = design_md_count(cfg)
        rtl = design_md - rtl_omitted_bits(cfg)
        elab = r["_elab_ff_bits"]
        mapped = int(r["ff_count"])
        elab_ok = rtl - elab == unread_bits(cfg)
        chain = None
        if r["_elaborated"] is not None and r["_registers"] is not None:
            chain = register_chain(r["_elaborated"], [x["name"] for x in r["_registers"]], r["_removed_names"])
        silent = chain["silent"] if chain else []
        explained = {n: predicted_silent(cfg, n) for n in silent}
        unexplained = [n for n, why in explained.items() if not why]
        # The rotators' datapath idles (docs/DESIGN.md 9.2): none of its bits may survive.
        idle_kept = ([x["name"] for x in r["_registers"] if x["name"].startswith("u_dp/")]
                     if cfg["arch"] in ("rfold", "rpipe") and r["_registers"] is not None else [])
        names_ok = bool(chain) and len(r["_elaborated"]) == elab and not chain["unmatched"] \
            and not chain["not_elaborated"] and not chain["removed_but_mapped"] and not unexplained \
            and not idle_kept
        removed = {k: len(v) for k, v in chain["removed"].items()} if chain else {}
        compile_ok = bool(chain) and elab - sum(removed.values()) - len(silent) == mapped
        ok &= elab_ok and compile_ok and names_ok and r["_elab_latch_bits"] == 0
        groups = {}
        for n in silent:
            index = n.rsplit("_reg", 1)[1].strip("_")
            groups.setdefault(register_group(n), []).append("".join(f"[{i}]" for i in index.split("__")) if index else "")
        rows.append({
            "config": r["config"], "arch": r["arch"], "unroll": r["unroll"], "hold_coef": r["hold_coef"],
            "role": r["role"], "campaign": r["campaign"], "period_constraint_ns": r["period_constraint_ns"],
            "design_md_count_ff": design_md,
            "rtl_omitted_bits": rtl_omitted_bits(cfg),
            "rtl_register_bits": rtl,
            "predicted_unread_bits": unread_bits(cfg),
            "elaborated_ff_bits": elab,
            "elaborated_latch_bits": r["_elab_latch_bits"],
            "removed_constant": removed.get("constant", ""),
            "removed_unloaded": removed.get("unloaded", ""),
            "merged": removed.get("merged", ""),
            "removed_without_message": len(silent),
            "removed_without_message_bits": "; ".join(
                f"{g} " + (" ".join(b) if any(b) and len(b) <= 8 else f"({len(b)} bits)")
                for g, b in sorted(groups.items())),
            "removed_without_message_reason": "; ".join(sorted(set(explained.values()))) if silent else "",
            "unexplained_bits": " ".join(unexplained),
            "residual_lsb_bits_mapped": (len(residual_lsb_constant(cfg) & {x["name"] for x in r["_registers"]})
                                         if r["_registers"] is not None and cfg["arch"] in ("pipe", "rpipe") else ""),
            "mapped_ff": mapped,
            "design_md_minus_mapped": design_md - mapped,
            "elaboration_explained": "yes" if elab_ok else "no",
            "compile_explained": "yes" if compile_ok and names_ok else "no",
        })
    return rows, ok


def linear_fit(xs: list[float], ys: list[float]) -> tuple[float, float, float]:
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    slope = sxy / sxx
    intercept = my - slope * mx
    ss_res = sum((y - (intercept + slope * x)) ** 2 for x, y in zip(xs, ys))
    ss_tot = sum((y - my) ** 2 for y in ys)
    return slope, intercept, 1 - ss_res / ss_tot


def scaling_check(common: list[dict]) -> tuple[list[dict], bool]:
    rows, ok = [], True
    block = {"pipe": "area_trig_engine_um2", "fold": "area_trig_engine_um2",
             "rpipe": "area_rotator_um2", "rfold": "area_rotator_um2"}
    for arch in ("pipe", "fold", "rpipe", "rfold"):
        pts = sorted((int(r["n_iter"]), r) for r in common if r["arch"] == arch and not r["variant"])
        if len(pts) < 3:
            continue
        xs = [n for n, _ in pts]
        for metric in ("area_total_cell_um2", block[arch]):
            ys = [float(r[metric]) for _, r in pts]
            slope, intercept, r2 = linear_fit(xs, ys)
            spread = (max(ys) - min(ys)) / (sum(ys) / len(ys))
            if arch in ("pipe", "rpipe"):
                passed = r2 >= PIPE_LINEAR_R2
                criterion = f"straight-line fit R^2 >= {PIPE_LINEAR_R2}"
            elif metric == "area_total_cell_um2":
                passed = spread <= FOLD_FLAT_SPREAD
                criterion = f"(max - min) / mean <= {FOLD_FLAT_SPREAD:.0%}"
            else:
                passed = None
                criterion = "reported only"
            ok &= passed is not False
            rows.append({
                "family": arch, "metric": metric, "points": "N_ITER " + " ".join(map(str, xs)),
                "values_um2": " ".join(f"{y:.0f}" for y in ys),
                "slope_um2_per_iteration": f"{slope:.1f}", "intercept_um2": f"{intercept:.0f}",
                "r2": f"{r2:.4f}", "spread_pct": f"{100 * spread:.1f}",
                "criterion": criterion, "pass": {True: "yes", False: "no", None: ""}[passed],
            })
    # The datapath RTL is identical in every configuration that has one, so the
    # spread of its area at the common clock shows how much synthesis alone
    # varies a block.
    dp = [float(r["area_datapath_um2"]) for r in common if r["family"] != "rotator" and not r["variant"]]
    mean = sum(dp) / len(dp)
    rows.append({
        "family": "lut, fold, pipe", "metric": "area_datapath_um2", "points": f"{len(dp)} configurations",
        "values_um2": f"min {min(dp):.0f} max {max(dp):.0f} mean {mean:.0f}",
        "slope_um2_per_iteration": "", "intercept_um2": "", "r2": "",
        "spread_pct": f"{100 * (max(dp) - min(dp)) / mean:.1f}",
        "criterion": "reported only: same RTL in every configuration", "pass": "",
    })
    return rows, ok


# DC's warning that it found only a placeholder alib and analyses the library
# during compile instead.
PLACEHOLDER_ALIB = "OPT-1311"


def placeholder_alib_runs(runs: dict[str, list[dict]]) -> list[str]:
    """Runs, as campaign/config_period, whose compile found only a placeholder alib."""
    return [f"{campaign}/{r['config']}_{round(float(r['period_constraint_ns']) * 1000)}ps"
            for campaign, rows in runs.items() for r in rows if PLACEHOLDER_ALIB in r["_messages"]]


def run_name(r: dict) -> str:
    return f"{r['campaign']}/{r['config']}_{round(float(r['period_constraint_ns']) * 1000)}ps"


def structure_problems(r: dict) -> list[str]:
    """Latches, multipliers and the rotators' constant multiplication of one run."""
    problems = []
    if r["_elab_latch_bits"]:
        problems.append(f"{r['_elab_latch_bits']} latch bits")
    if r["dw_mult_parts"] == "":
        return problems + ["no resources report"]
    if r["family"] == "rotator":
        if r["dw_mult_parts"] != 0:
            problems.append(f"{r['dw_mult_parts']} DesignWare multipliers in a rotator core")
        if r["dp_const_mult_ops"] != 2:
            problems.append(f"{r['dp_const_mult_ops']} constant multiplications in DP_OP blocks, not 2")
    else:
        if r["dw_mult_parts"] != 4:
            problems.append(f"{r['dw_mult_parts']} DesignWare multipliers, not 4")
        if r["dp_const_mult_ops"] != 0:
            problems.append(f"{r['dp_const_mult_ops']} multiplications in DP_OP blocks")
    return problems


def split_problems(r: dict) -> list[str]:
    """The path-class split must hold the worst path (parse_reports asserts
    it while parsing; here it is counted for the record)."""
    split = r["_split"]
    if not any(split.values()):
        return ["no path-class reports"]
    worst = min(s["slack_ns"] for s in split.values() if s)
    if abs(worst - float(r["worst_slack_ns"])) < 0.0015:
        return []
    return [f"smallest class slack {worst:.3f} against worst slack {r['worst_slack_ns']}"]


RERUN_COLUMNS = ("area_total_cell_um2", "total_cells", "ff_count", "worst_slack_ns", "crit_start", "crit_end",
                 "area_seq_um2", "est_power_dynamic_uw")


def rerun_check(runs: dict[str, list[dict]], manifest: dict) -> tuple[list[dict], bool]:
    """Runs of the same configuration, variant and period in different campaigns."""
    order = config_order(manifest)
    groups: dict[tuple, list[dict]] = {}
    for campaign, rows in runs.items():
        for r in rows:
            groups.setdefault((r["config"], r["period_constraint_ns"]), []).append(r)
    out, ok = [], True
    for (config, period), rows in sorted(groups.items(), key=lambda kv: (order[kv[0][0]], float(kv[0][1]))):
        if len(rows) < 2:
            continue
        for i, ref in enumerate(rows):
            for other in rows[i + 1:]:
                differ = [c for c in RERUN_COLUMNS if ref[c] != other[c]]
                hashes = [x["netlist_sha256"] for x in (ref, other) if x["netlist_sha256"]]
                netlist = ("equal" if len(hashes) == 2 and hashes[0] == hashes[1] else
                           "differ" if len(hashes) == 2 else "not both written")
                same = not differ and netlist != "differ"
                ok &= same
                out.append({"config": config, "period_constraint_ns": period,
                            "run_a": run_name(ref), "run_b": run_name(other),
                            "compared": " ".join(RERUN_COLUMNS), "differing": " ".join(differ),
                            "netlist_without_date_line": netlist, "same": "yes" if same else "no"})
    return out, ok


def ff_detail(ff_rows: list[dict]) -> str:
    """What the passing flip-flop check established, from its rows."""
    silent = [r for r in ff_rows if r["removed_without_message"]]
    by_reason: dict[str, list[str]] = {}
    for r in silent:
        for reason in r["removed_without_message_reason"].split("; "):
            by_reason.setdefault(reason, []).append(r["config"])
    parts = [f"{reason}: {len(cs)} rows" + ("" if len(cs) > 6 else f" ({', '.join(cs)})")
             for reason, cs in sorted(by_reason.items())]
    return (f"every elaborated bit of the {len(ff_rows)} rows followed by name to the mapped netlist or to the "
            f"OPT-1206/1207/1215 message that removed it; {len(silent)} rows lose bits without a message, all of "
            "them predicted: " + "; ".join(parts))


def scaling_detail(sc_rows: list[dict]) -> str:
    parts = []
    for r in sc_rows:
        if r["pass"] != "yes" or r["metric"] != "area_total_cell_um2":
            continue
        if r["criterion"].startswith("straight"):
            parts.append(f"{r['family']} grows linearly with N (R^2 {r['r2']}, {r['slope_um2_per_iteration']} "
                         "um^2 per iteration)")
        else:
            parts.append(f"{r['family']} stays flat ((max - min) / mean {r['spread_pct']} %)")
    return "; ".join(parts)


def structure_detail(every: list[dict]) -> str:
    dp = [r for r in every if r["family"] != "rotator"]
    rot = [r for r in every if r["family"] == "rotator"]
    return (f"0 latch bits in all {len(every)} runs; 4 DesignWare multipliers (DW_mult) in each of the {len(dp)} "
            f"runs of a core with the datapath and 0 in each of the {len(rot)} rotator runs; the rotators' gain "
            "compensation is 2 multiplications by a constant inside DP_OP blocks in every rotator run, and no "
            "core with the datapath has one")


def rerun_detail(rr_rows: list[dict]) -> str:
    both = sum(r["netlist_without_date_line"] == "equal" for r in rr_rows)
    return (f"area, cells, flip-flops, worst slack, critical path, sequential area and power estimate equal in all "
            f"{len(rr_rows)} pairs; {both} pairs both wrote a netlist, and the two netlists of each are identical "
            "apart from DC's date line")


def main() -> None:
    manifest = load_manifest()
    runs = collect_runs(manifest)
    if not runs["common"]:
        sys.exit("the common-clock campaign has not run yet")
    reference = reference_rows(runs, manifest)
    common = [r for r in reference if r["campaign"] == "common"]
    ff_rows, ff_ok = ff_check(reference)
    sc_rows, sc_ok = scaling_check(common)
    rr_rows, rr_ok = rerun_check(runs, manifest)
    placeholder = placeholder_alib_runs(runs)
    every = [r for rows in runs.values() for r in rows]
    structure = {run_name(r): structure_problems(r) for r in every}
    split = {run_name(r): split_problems(r) for r in every}
    write_csv(RESULTS_DIR / "ff_count_check.csv", ff_rows)
    write_csv(RESULTS_DIR / "scaling_check.csv", sc_rows)
    write_csv(RESULTS_DIR / "rerun_check.csv", rr_rows or [{"config": "", "same": ""}])

    def failing(found: dict[str, list[str]]) -> str:
        bad = {k: v for k, v in found.items() if v}
        return "; ".join(f"{k}: {', '.join(v)}" for k, v in sorted(bad.items())[:10])

    checks = [
        ("flip-flops", f"{len(ff_rows)} configurations and variants (UNROLL = 1 rows and the HOLD_COEF = 0 "
         "variants at the common clock, UNROLL > 1 rows at their achieved period)", ff_ok,
         ff_detail(ff_rows) if ff_ok else "; ".join(
             f"{r['config']}: {r['unexplained_bits'] or 'count'}" for r in ff_rows
             if r["elaboration_explained"] != "yes" or r["compile_explained"] != "yes")),
        ("scaling", f"{len(common)} UNROLL = 1 rows at the common clock", sc_ok,
         scaling_detail(sc_rows) if sc_ok else
         "; ".join(f"{r['family']} {r['metric']}: {r['criterion']}" for r in sc_rows if r["pass"] == "no")),
        ("library analysis", f"{len(every)} runs, every campaign", not placeholder,
         f"no run printed {PLACEHOLDER_ALIB}: every compile used the library analysis of its own run "
         "(alib_analyze_libs), none a placeholder" if not placeholder else " ".join(placeholder)),
        ("structure", f"{len(every)} runs, every campaign", not any(structure.values()),
         structure_detail(every) if not any(structure.values()) else failing(structure)),
        ("path-class split", f"{len(every)} runs, every campaign", not any(split.values()),
         f"in all {len(every)} runs the worst slack equals the smallest of the reg2reg, in2reg, reg2out and "
         "in2out worst slacks" if not any(split.values()) else failing(split)),
        ("reruns", f"{len(rr_rows)} pairs of runs of one configuration and period in two campaigns", rr_ok,
         rerun_detail(rr_rows) if rr_ok else
         "; ".join(f"{r['config']} {r['period_constraint_ns']}: {r['differing']} {r['netlist_without_date_line']}"
                   for r in rr_rows if r["same"] == "no")),
    ]
    write_csv(RESULTS_DIR / "checks.csv", [
        {"check": name, "scope": scope, "pass": "yes" if passed else "no", "detail": detail}
        for name, scope, passed, detail in checks])
    for name, _, passed, detail in checks:
        print(f"{name}: {'pass' if passed else 'FAIL'}" + (f" ({detail})" if detail and not passed else ""))
    if not all(passed for _, _, passed, _ in checks):
        sys.exit(1)


if __name__ == "__main__":
    main()
