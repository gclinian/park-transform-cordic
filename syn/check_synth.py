#!/usr/bin/env python3
"""Sanity checks of the synthesis results (results/synth/README.md, "Checks").

1. Flip-flop count of every configuration at the common clock against a hand
   count of the registers listed in docs/DESIGN.md sections 3.2-3.5.  The chain
   DESIGN.md count -> register bits the RTL declares -> register bits inferred
   at elaboration -> mapped flip-flops must close: the RTL may leave out only
   the DESIGN.md registers whose content is constant or unused (predicted
   below, as its comments state), the elaboration may drop only register bits
   that nothing reads (predicted below), and the mapped count must equal the
   elaborated bits minus the registers DC reports as constant (OPT-1206),
   unloaded (OPT-1207) or merged into an identical register (OPT-1215).
2. Area scaling at the common clock: the pipelined CORDIC should grow about
   linearly with N_ITER (one micro-rotation stage per iteration), the folded
   CORDIC should stay nearly flat (one stage reused).
3. Library analysis: no run of any campaign compiled with only a placeholder
   alib of the target library (OPT-1311).  Such a run analyses the library
   during compile and can map identical inputs to a different netlist;
   syn/dc_synth.tcl analyses it before compile so that this cannot happen.

Writes results/synth/ff_count_check.csv and results/synth/scaling_check.csv and
exits non-zero if a check fails.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from parse_reports import RESULTS_DIR, collect_runs, load_manifest, write_csv  # noqa: E402

# Formats of docs/DESIGN.md section 3.
W, CW, PW, ROMW, XW, ZW = 16, 18, 34, 17, 24, 24
TAG = 2 + 1 + W + W            # quadrant, mode, x_in, y_in carried with a rotation
COEF_STAGE = 1 + 2 * CW + 1 + 2 * W   # engine output register: valid, cos, sin, mode, x, y

# Fold check: total area spread over N_ITER 6..16 allowed for "nearly flat".
FOLD_FLAT_SPREAD = 0.10
# Pipe check: minimum coefficient of determination of a straight-line fit.
PIPE_LINEAR_R2 = 0.98


def datapath_ffs() -> int:
    """Section 3.2: D1 four products + mode + valid; D2 u, v, out_valid."""
    return (4 * PW + 1 + 1) + (2 * W + 1)


def lut_ffs() -> int:
    """Section 3.4: L1 a, b, q, x, y, mode, valid; L2 coefficient stage."""
    return (2 * ROMW + 2 + 2 * W + 1 + 1) + COEF_STAGE


def folded_ffs(n: int) -> int:
    """Section 3.5 folded: x, y, z, cnt, busy, done, held q/mode/x/y, coefficient stage."""
    cnt_bits = max(1, math.ceil(math.log2(n)))
    return (2 * XW + ZW) + cnt_bits + 1 + 1 + TAG + COEF_STAGE


def pipe_ffs(n: int) -> int:
    """Section 3.5 pipelined, read literally: P0 registers pre (z0, x0, y0),
    P1 .. PN register the micro-rotations (x, y, z), each stage with valid and
    the tag; P(N+1) is the coefficient stage."""
    return (n + 1) * (1 + 2 * XW + ZW + TAG) + COEF_STAGE


def rtl_omitted_bits(cfg: dict) -> int:
    """DESIGN.md register bits the RTL does not declare, because their content
    is constant or unused (stated in the header comment of trig_cordic_pipe).

    P0 does not store the start vector (x0, y0) = (X0[N], 0), a constant, and
    PN does not store z, which post-rotation does not read.
    """
    return 2 * XW + ZW if cfg["arch"] == "pipe" else 0


def unread_bits(cfg: dict) -> int:
    """Register bits the RTL writes but never reads.

    In the pipelined CORDIC the residual phase of stage P(N-1) feeds only the
    direction (its sign bit) of the last micro-rotation, whose new residual is
    not registered, so its ZW-1 lower bits have no reader.
    """
    return ZW - 1 if cfg["arch"] == "pipe" else 0


def design_md_count(cfg: dict) -> int:
    """Register bits of one configuration as docs/DESIGN.md lists them: engine plus datapath."""
    engine = {"lut": lambda: lut_ffs(),
              "fold": lambda: folded_ffs(cfg["n_iter"]),
              "pipe": lambda: pipe_ffs(cfg["n_iter"])}[cfg["arch"]]()
    return engine + datapath_ffs()


def ff_check(common: list[dict], manifest: dict) -> tuple[list[dict], bool]:
    rows, ok = [], True
    for r in common:
        cfg = next(c for c in manifest["configs"] if c["name"] == r["config"])
        design_md = design_md_count(cfg)
        rtl = design_md - rtl_omitted_bits(cfg)
        elab = r["_elab_ff_bits"]
        removed = r["_const_regs_removed"] + r["_unloaded_regs_removed"] + r["_regs_merged"]
        mapped = int(r["ff_count"])
        elab_ok = rtl - elab == unread_bits(cfg)
        compile_ok = elab - removed == mapped
        ok &= elab_ok and compile_ok and r["_elab_latch_bits"] == 0
        rows.append({
            "config": r["config"], "role": r["role"], "period_constraint_ns": r["period_constraint_ns"],
            "design_md_count_ff": design_md,
            "rtl_omitted_bits": rtl_omitted_bits(cfg),
            "rtl_register_bits": rtl,
            "predicted_unread_bits": unread_bits(cfg),
            "elaborated_ff_bits": elab,
            "elaborated_latch_bits": r["_elab_latch_bits"],
            "removed_constant": r["_const_regs_removed"],
            "removed_unloaded": r["_unloaded_regs_removed"],
            "merged": r["_regs_merged"],
            "mapped_ff": mapped,
            "design_md_minus_mapped": design_md - mapped,
            "elaboration_explained": "yes" if elab_ok else "no",
            "compile_explained": "yes" if compile_ok else "no",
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
    for arch in ("pipe", "fold"):
        pts = sorted((int(r["n_iter"]), r) for r in common if r["arch"] == arch)
        xs = [n for n, _ in pts]
        for metric in ("area_total_cell_um2", "area_trig_engine_um2"):
            ys = [float(r[metric]) for _, r in pts]
            slope, intercept, r2 = linear_fit(xs, ys)
            spread = (max(ys) - min(ys)) / (sum(ys) / len(ys))
            if arch == "pipe":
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
    # The datapath RTL is identical in every configuration, so the spread of its
    # area at the common clock shows how much synthesis alone varies a block.
    dp = [float(r["area_datapath_um2"]) for r in common]
    mean = sum(dp) / len(dp)
    rows.append({
        "family": "all", "metric": "area_datapath_um2", "points": f"{len(dp)} configurations",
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


def main() -> None:
    manifest = load_manifest()
    order = {c["name"]: i for i, c in enumerate(manifest["configs"])}
    runs = collect_runs(manifest)
    common = sorted(runs["common"], key=lambda r: order[r["config"]])
    if not common:
        sys.exit("the common-clock campaign has not run yet")
    ff_rows, ff_ok = ff_check(common, manifest)
    sc_rows, sc_ok = scaling_check(common)
    placeholder = placeholder_alib_runs(runs)
    write_csv(RESULTS_DIR / "ff_count_check.csv", ff_rows)
    write_csv(RESULTS_DIR / "scaling_check.csv", sc_rows)
    for name, ok in (("flip-flop hand count", ff_ok), ("area scaling", sc_ok),
                     ("library analysis", not placeholder)):
        print(f"{name}: {'pass' if ok else 'FAIL'}")
    for run in placeholder:
        print(f"  {run}: compiled with a placeholder alib ({PLACEHOLDER_ALIB}); rerun it")
    if not (ff_ok and sc_ok) or placeholder:
        sys.exit(1)


if __name__ == "__main__":
    main()
