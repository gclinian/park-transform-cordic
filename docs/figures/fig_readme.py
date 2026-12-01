"""The index of the figures (figures.csv), the declared register bits
(register_bits.csv) and README.md, which is generated from the CSV files in
the output directory: every table in it is read back from one of them, and
every number in its prose comes from parkfx.config or from those tables.
"""
from __future__ import annotations

import csv
from pathlib import Path

from fig_measured import (AREA_PAIRS, CURRENT, OVERVIEW_CONFIGS, PNR_ACHIEVED, SYNTH_RTL,
                          SYNTH_SUMMARY, TESTS_VERSIONS)
from fig_rotators import GAIN_SHIFT, GAIN_SUM_BITS
from fig_stages import DATAPATH_BITS, REGISTER_FIELDS, register_bits
from layout_check import ARROW_CLEARANCE_IN, MIN_PRINTED_PT, PAGE_WIDTH_IN
from parkfx.config import Config
from parkfx.fixed import CW, RW, W, XW
from schematic import FS_SMALL, SHEET_W, UNIT_IN

FIGURE_FIELDS = ("figure", "drawn_for", "shows")
REGISTER_CONFIGS = ("lut256", "fold14", "fold14u2", "pipe14", "pipe14u2", "rfold14", "rfold14u2",
                    "rpipe14", "rpipe14u2")


def _cfg(name: str) -> Config:
    return Config.from_name(name)


def _cycles(names) -> str:
    """'latency 4 / 18, II 1 / 15' for the configurations named."""
    cfgs = [_cfg(n) for n in names]
    return (f"latency {' / '.join(str(c.latency) for c in cfgs)}, "
            f"II {' / '.join(str(c.ii) for c in cfgs)}")


def figure_rows(names: list[str]) -> list[dict]:
    """One row per figure: what it is drawn for and what it shows."""
    lut, fold, pipe = _cfg("lut256"), _cfg("fold14"), _cfg("pipe14")
    rfold, rpipe, f2, p2 = _cfg("rfold14"), _cfg("rpipe14"), _cfg("fold14u2"), _cfg("pipe14u2")
    m = lut.lut_bits
    timing = ("lut256", "fold14", "fold14u2", "pipe14", "rfold14", "rpipe14")
    overview = ("lut256", "fold14", "pipe14", "rfold14", "rpipe14")
    pipe_bits = register_bits(pipe)["total_b"] - register_bits(pipe)["datapath_b"]
    rpipe_bits = register_bits(rpipe)["total_b"]
    shows = {
        "architectures_overview": (
            "The five architectures in one grid at block level. Rows: how cos and sin are made "
            "and used (quarter-wave table, or CORDIC coefficients, each feeding the four 16 x 18 "
            "multipliers of park_datapath; or a CORDIC that rotates (x, y) itself with no "
            "multiplier). Columns: one micro-rotation stage reused (II = C+1) or a new transform "
            f"every cycle (II = 1). Module names and designed cycles ({_cycles(overview)} for "
            f"{', '.join(overview)}); measured cell area with the multipliers' part, achieved "
            "clocks, the stage that fails first below them, the derived throughput and area "
            "comparisons only where results/synth and results/pnr describe this RTL (see "
            "below)."),
        "park_datapath": (
            "Common vector datapath of ARCH 0..2: four 16 x 18 -> 34-bit products in D1, "
            "mode-selected 35-bit add/subtract, one round-half-away and saturation to Q2.14 in "
            "D2 (latency 2, II 1)."),
        "lut_core": (
            f"LUT core at lut256: phase truncation to the 2^(M+2) grid (M = {m}), quadrant/index "
            "split, two ROM copies with addresses i and 2^M - i, L1, sign reconstruction, L2, the "
            f"x/y/mode/valid alignment registers, then the datapath (latency {lut.latency}, II "
            f"{lut.ii})."),
        "cordic_folded_core": (
            "Folded CORDIC at fold14: pre-rotation, one shared micro-rotation fed back into the "
            "rot (x, y, z) register, the counter that selects shift and arctangent, busy/done and "
            "in_ready = ~busy, the held q/mode/x/y copy, post-rotation, and the coefficient "
            "register with done as the load enable of cos, sin, mode, x, y (HOLD_COEF = 1, the "
            "default; a note says what HOLD_COEF = 0 changes), plus a per-edge schedule in which "
            f"that register loads once and holds (latency N+4 = {fold.latency}, II N+1 = "
            f"{fold.ii})."),
        "cordic_pipe_core": (
            "Pipelined CORDIC at pipe14: P0, the unrolled micro-rotations with constant shifts and "
            "arctangents, a register after every step, the q/mode/x/y tag and valid carried "
            "through P0 ... PN, post-rotation into P(N+1), and the register cost of that alignment "
            f"compared with the folded core (latency N+4 = {pipe.latency}, II {pipe.ii})."),
        "rot_folded_core": (
            "Folded rotator (ARCH 3, park_rot_folded) at rfold14: pre between the pins and rot "
            "(rotation angle +theta or -theta by mode, quadrant and residual phase, x and y each "
            "times the constant X0[14] with the rounding bias in the same "
            f"{GAIN_SUM_BITS}-bit sum and one shift by {GAIN_SHIFT} to Q3.22 (rot_scale), the "
            "quarter turn), the shared 25-bit micro-rotation fed back into rot (x, y, "
            "z), cnt/busy/done, post (one rounding to Q2.14 and saturation) and the u, v output "
            "register with done as its load enable; no multiplier datapath and no alignment "
            f"register (latency N+2 = {rfold.latency}, II N+1 = {rfold.ii})."),
        "rot_pipe_core": (
            "Pipelined rotator (ARCH 4, park_rot_pipe) at rpipe14: the same pre into R0 (x, y, z), "
            "micro-rotations with constant shifts between R0 ... RN, RN without z, post into "
            f"R(N+1) (u, v); valid flags only. {rpipe_bits} declared register bits against "
            f"{pipe_bits} for pipe14's engine, alignment and valid counted apart as in "
            f"register_bits.csv (latency N+2 = {rpipe.latency}, II {rpipe.ii})."),
        "cordic_unroll": (
            "UNROLL = 2 against 1 at N = 14. Folded: two chained step copies in one clock, the "
            "rotation-cycle counter (4 b, 0..13 against 3 b, 0..6) and the index table "
            "cordic_unrolled_index (copy 0 applies 0, 2, ..., 12, copy 1 applies 1, 3, ..., 13). "
            "Pipelined: the 14 micro-rotations in a row with a register after every one "
            "(P0 ... P15) or every second (P0 ... P8). "
            f"fold14 / fold14u2: {_cycles(('fold14', 'fold14u2'))}; "
            f"pipe14 / pipe14u2: {_cycles(('pipe14', 'pipe14u2'))}."),
        "timing_comparison": (
            f"Designed accept and output edges of {', '.join(timing)} on one edge axis (-1 ... 35) "
            f"with a request offered on every cycle: {_cycles(timing)}. in_ready is drawn where it "
            "is not constant; levels unknown until the reset edge are grey."),
    }
    drawn_for = {"architectures_overview": " ".join(overview), "park_datapath": "",
                 "lut_core": lut.name, "cordic_folded_core": fold.name,
                 "cordic_pipe_core": pipe.name, "rot_folded_core": rfold.name,
                 "rot_pipe_core": rpipe.name,
                 "cordic_unroll": f"{fold.name} {f2.name} {pipe.name} {p2.name}",
                 "timing_comparison": " ".join(timing)}
    return [{"figure": n, "drawn_for": drawn_for[n], "shows": shows[n]} for n in names]


def register_rows() -> list[dict]:
    rows = []
    for name in REGISTER_CONFIGS:
        cfg = _cfg(name)
        rows.append({"config": name, "arch": cfg.arch, **register_bits(cfg)})
    return rows


# --------------------------------------------------------------------------
# README.md
# --------------------------------------------------------------------------

def _read(path: Path) -> list[dict]:
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    out += ["| " + " | ".join(cells) + " |" for cells in rows]
    return out


def _register_findings(bits: dict[str, dict]) -> list[str]:
    def t(name, field="total_b"):
        return int(bits[name][field])
    engine = {n: t(n) - t(n, "datapath_b") for n in bits}
    return [
        f"- **Pipelining costs registers, mostly for alignment.** pipe14 declares {t('pipe14')} b "
        f"against {t('fold14')} b for fold14 (both including park_datapath's "
        f"{t('fold14', 'datapath_b')} b); {t('pipe14', 'alignment_b')} b of pipe14's are copies of "
        "q, mode, x and y carried beside the rotation, against "
        f"{t('fold14', 'alignment_b')} b in fold14 (`register_bits.csv`).",
        f"- **The rotators carry nothing beside the rotation.** rfold14 declares {t('rfold14')} b "
        f"and rpipe14 {t('rpipe14')} b outside the idle u_dp: no alignment register and no "
        "datapath, although their "
        f"rotation words are {RW} b instead of {XW} b and rpipe14's R0 stores x, y and z (pipe14's "
        f"P0 stores only z). rpipe14's {t('rpipe14')} b compare with {engine['pipe14']} b for "
        "pipe14's engine alone (`register_bits.csv`).",
        f"- **UNROLL = 2 halves the pipeline's stages, not the folded core's registers.** "
        f"pipe14u2 declares {t('pipe14u2')} b against {t('pipe14')} b and rpipe14u2 "
        f"{t('rpipe14u2')} b against {t('rpipe14')} b; fold14u2 keeps fold14's registers "
        f"({t('fold14u2')} b against {t('fold14')} b, one counter bit fewer) and gains a second "
        "copy of the step, which is logic and not counted here (`register_bits.csv`).",
    ]


def _overview_findings(values: list[dict]) -> list[str]:
    """What the overview's numbers say about the architectures, every number
    read from overview_values.csv; empty when the overview drew none."""
    val = {(r["config"], r["quantity"]): r for r in values}

    def v(config, quantity):
        r = val.get((config, quantity))
        return None if r is None else r["value"]

    names = [c.name for c in OVERVIEW_CONFIGS]
    out = []
    if all(v(n, "area_total_cell_um2") for n in names):
        period = v(names[0], "period_constraint_ns")
        areas = ", ".join(f"{n} {float(v(n, 'area_total_cell_um2')):,.2f}" for n in names)
        change = {r["config"]: r["value"] for r in values if r["quantity"] == "area_change_pct"}

        def changes(kind):
            return " and ".join(f"{change[f'{a} / {b}']} % {same} ({a} against {b})"
                                for a, b, k, same in AREA_PAIRS
                                if k == kind and f"{a} / {b}" in change)
        line = (f"- **Area at the same constraint.** Post-synthesis cell area at {period} ns, "
                f"all met: {areas} um^2. Replacing the coefficient engine and the four "
                f"multipliers by the rotator changes the area by {changes('rotator')}; "
                f"pipelining instead of folding (II {Config.from_name('fold14').ii} -> "
                f"{Config.from_name('pipe14').ii}) changes it by {changes('pipelined')}.")
        shares = [f"{n} {v(n, 'multiplier_share_pct')} %" for n in names
                  if v(n, "multiplier_share_pct")]
        if shares:
            line += (" The four multipliers (combinational cells of u_dp feeding the product "
                     f"registers) are {', '.join(shares)} of the core's area")
            if v("pipe14", "area_trig_engine_um2"):
                line += (f"; in pipe14 the pipelined engine u_trig is the larger part "
                         f"({float(v('pipe14', 'area_trig_engine_um2')):,.2f} um^2)")
            line += "."
        out.append(line + " (`overview_values.csv`, from `results/synth/synth_summary.csv`.)")
        closest = next((r for r in values if r["quantity"] == "closest_area_difference_pct"),
                       None)
        var = v("-", "variation_area_pct")
        if closest and var:
            word = "above" if float(closest["value"]) > float(var) else "not above"
            out.append(f"- **These area differences are resolved.** The closest pair, "
                       f"{closest['config'].replace(' / ', ' against ')}, differs by "
                       f"{closest['value']} %, {word} the {var} % by which synthesis alone moves "
                       "runs that should be equal (`results/synth/variation.csv`)."
                       if word == "above" else
                       f"- **Not every area difference is resolved.** The closest pair, "
                       f"{closest['config'].replace(' / ', ' against ')}, differs by "
                       f"{closest['value']} %, not above the {var} % by which synthesis alone "
                       "moves runs that should be equal (`results/synth/variation.csv`).")
    if all(v(n, "achieved_period_ns") for n in names):
        clocks = ", ".join(f"{n} {v(n, 'achieved_period_ns')}" for n in names)
        spread = next((r for r in values if r["quantity"] == "achieved_period_spread_pct"), None)
        var = v("-", "variation_period_pct")
        line = f"- **Clock.** Achieved post-synthesis periods: {clocks} ns."
        if spread and var:
            var_row = val[("-", "variation_period_pct")]
            if float(spread["value"]) <= float(var):
                line += (f" Their spread, {spread['value']} %, is not larger than the {var} % "
                         "spread among runs that should be equal (set: "
                         f"{var_row['conditions'].split(': ', 1)[1]}; "
                         "`results/synth/variation.csv`), so the clock does not separate these "
                         "five architectures, and their throughput differs by the II (derived: "
                         + ", ".join(f"{n} {v(n, 'throughput_mtps')}" for n in names)
                         + " M transforms/s). The rotators are limited by another stage than "
                         "the datapath cores (next item), so this says that the differences are "
                         "no larger than what synthesis alone produces, not that the limiting "
                         "paths are equal.")
            else:
                line += (f" Their spread, {spread['value']} %, is larger than the {var} % "
                         "spread among runs that should be equal (`results/synth/variation.csv`).")
        out.append(line)
        lim = [f"{n} at {v(n, 'first_fail_below_ns')} ns: {v(n, 'limiting_stage_at_first_fail')}"
               f" ({v(n, 'limiting_class_at_first_fail')})"
               for n in names if v(n, "limiting_stage_at_first_fail")]
        if lim:
            out.append("- **What fails first one ladder step below the achieved clock** (stage "
                       "and path class as `results/synth/critical_paths.csv` names them; `=` "
                       f"joins ties): {'; '.join(lim)}. `mult` is the multiplier stage of "
                       "u_dp, `lut_rom` the ROM read into L1, `dp_sum` the datapath sum stage, "
                       "and `rot_rotation` the rotator's rotation registers, which an `in2reg` "
                       "path reaches from the inputs through pre (the two multiplications by "
                       "X0[N] and the quadrant map).")
    if out:
        out += ["- **Limits.** Areas and clocks are post-synthesis (wire-load model, no "
                "layout); no post-route number is drawn unless `results/pnr/` describes this "
                "RTL. Areas are at one common constraint, not at each core's achieved clock. "
                "Accuracy, power and latency in time are not part of the overview.", ""]
        out = ["## What the overview's numbers show", "",
               "Generated from `overview_values.csv`; the conditions of each number are in its "
               "row.", ""] + out
    return out


def write_readme(outdir: Path, notes: list[str]) -> Path:
    """README.md from figures.csv, register_bits.csv, overview_inputs.csv and
    overview_values.csv in outdir; notes are fig_measured's reasons for every
    number the overview leaves out."""
    figures = _read(outdir / "figures.csv")
    bits = {r["config"]: r for r in _read(outdir / "register_bits.csv")}
    inputs = _read(outdir / "overview_inputs.csv")
    values = _read(outdir / "overview_values.csv")
    lines = [
        "# Architecture and timing diagrams",
        "",
        "Generated by `docs/figures/make_figures.py` from the CSV files in this directory; do not "
        "edit by hand.",
        "",
        "These figures show the designed structure and cycle behaviour of `park_core` "
        "(`docs/DESIGN.md` sections 3, 4 and 9): which blocks and registers each architecture "
        "has, the word formats between them, and at which edge each register loads. They are "
        "drawn from the RTL's structure as the design contract and `parkfx` encode it, not "
        "measured; measured latency and II come from RTL simulation (`results/cycle/`, "
        "`results/tests/`). The one exception is `architectures_overview`, which adds measured "
        "cell area and achieved clocks read from `results/synth/` and `results/pnr/` when, and "
        "only when, those results describe the RTL of this revision (section *Numbers the "
        "overview reads from other tracks*).",
        "",
        "Terms used throughout: *E* is the edge at which a transaction is accepted (input "
        "transfer); *N* = `N_ITER`, the number of CORDIC micro-rotations; *U* = `UNROLL`, "
        "micro-rotations evaluated in one clock period; *C* = ceil(N / U), the rotation cycles "
        "(C = N at U = 1); *latency* = output transfer edge minus input transfer edge; *II* "
        "(initiation interval) = edges between two accepted requests when one is offered on "
        "every cycle. *Alignment registers* carry operands (q, mode, x, y) beside the angle "
        "path so that they reach the datapath together with the coefficients they belong to; "
        "valid flags travel with them but are counted apart, in every figure as in "
        "`register_bits.csv`.",
        "",
        "## Figures",
        "",
        "Each figure is an `.svg` and a 200 dpi `.png` of the same name (`figures.csv`).",
        "",
    ]
    lines += _table(["Figure", "Drawn for", "What it shows"],
                    [[f"`{r['figure']}`", r["drawn_for"] or "-", r["shows"]] for r in figures])
    lines += [
        "",
        "## Declared register bits",
        "",
        "Counted from the register declarations of the RTL by `fig_stages.register_bits` "
        "(`register_bits.csv`). These are design counts before synthesis, which removes bits "
        "that are constant or never read (`results/synth/ff_count_check.csv` compares them with "
        "the mapped flip-flops). *state*: what the engine computes on (ROM words and quadrant, "
        "or x, y, z of the rotation); *result*: the register after the engine (cos, sin, or the "
        "rotator's u, v); *alignment*: q, mode, x, y copies; *control*: cnt, busy, done of the "
        "folded cores; *valid*: valid flags; *park_datapath*: the D1 and D2 registers of "
        "ARCH 0..2. park_core instantiates park_datapath for every ARCH; in the rotators "
        f"`u_dp` idles, synthesis removes it, and its {DATAPATH_BITS} declared bits are not "
        "counted here. With them added, every one of the 43 manifest rows equals "
        "`syn/check_synth.py`'s independent count from DESIGN.md (`tests/test_figures.py`).",
        "",
    ]
    lines += _table(["Configuration", "state", "result", "alignment", "control", "valid",
                     "park_datapath", "total"],
                    [[r["config"]] + [r[f] for f in REGISTER_FIELDS] for r in bits.values()])
    lines += ["", *_register_findings(bits), "",
              "Area, clock and power follow from synthesis, not from these counts; the overview "
              "shows the measured areas when they exist.", ""]

    lines += ["## Numbers the overview reads from other tracks", "",
              "`fig_measured.py` reads these files when the figures are drawn and records each "
              "with its SHA-256 (`overview_inputs.csv`; the first row is the digest of this "
              "revision's RTL: SHA-256 over the sorted `path sha256` lines of `rtl/files.f` and "
              "every file it lists). A number is drawn only when the campaign that produced it "
              f"recorded exactly that RTL (`{SYNTH_RTL}` per synthesis campaign, "
              "`results/pnr/raw/<campaign>/rtl_hashes.json` for place and route, "
              f"`{TESTS_VERSIONS}` for the RTL regression); numbers of "
              "another revision, of an unrecorded one or of an absent file are left out, and the "
              "figure and this section say why.", ""]
    lines += _table(["File", "SHA-256 (first 16 hex digits)", "Numbers of", "Used for"],
                    [[f"`{r['file']}`" if " " not in r["file"] else r["file"],
                      r["sha256"][:16] or "-", r["describes"] or "-",
                      r["used_for"]] for r in inputs])
    lines.append("")
    if values:
        lines += ["Every number the overview draws (`overview_values.csv`). *measured*: read from "
                  "a tool report by the track named; *derived*: computed here from measured and "
                  "designed values; *constraint*: a target given to the tool.", ""]
        lines += _table(["Configuration", "Quantity", "Value", "Unit", "Kind", "Conditions",
                         "File, row"],
                        [[r["config"], r["quantity"], r["value"], r["unit"], r["kind"],
                          r["conditions"], f"`{r['source']}`, {r['row']}"] for r in values])
        lines.append("")
    if any(r["quantity"] in ("area_total_cell_um2", "achieved_period_ns", "postroute_period_ns")
           for r in values):
        comparable = (f"All areas are post-synthesis cell areas at one clock constraint, from "
                      f"`{SYNTH_SUMMARY}`; the clocks are the smallest period of each core's "
                      "ladder that closes, after synthesis and, where present, after place and "
                      f"route (`{PNR_ACHIEVED}`). Post-synthesis and post-route clocks are "
                      "different stages and are not compared with each other here.")
        lines += [comparable, ""]
    if not values:
        lines += ["The overview draws no measured number for this revision.", ""]
    if notes:
        lines += ["Left out:", ""] + [f"- {n}" for n in notes] + [""]
    if any(r["sha256"] and CURRENT not in r["describes"] for r in inputs[1:]):
        lines += ["Some of these results describe another revision of the RTL. Once their "
                  "tracks have rerun on this one, `make figures` draws their numbers, and "
                  "`make figures-check` fails until it has.", ""]
    lines += _overview_findings(values)

    printed_pt = FS_SMALL * PAGE_WIDTH_IN / (SHEET_W * UNIT_IN)
    lines += [
        "## Making and checking the figures",
        "",
        "From the repository root:",
        "",
        "```",
        "make figures          # python docs/figures/make_figures.py: SVG, PNG, CSV, README.md",
        "make figures-check    # python docs/figures/make_figures.py --check",
        "```",
        "",
        "The script needs Matplotlib and the `parkfx` models in `model/`, which it finds from its "
        "own path; the overview also reads `results/synth/` and `results/pnr/` as above. Word "
        "widths come from `parkfx.fixed` and latency, II and C from `parkfx.config`. The stage "
        "names and load edges printed on the figures (L1, L2, rot, the coefficient and output "
        "registers, P0 ... P(C+1), R0 ... R(C+1), D1, D2) come from one stage plan per "
        "configuration (`fig_stages.stage_plan`); every run asserts that each plan has one "
        "register load per edge from E up to `Config.latency` and that a folded core's `rot` "
        "register is busy for exactly `Config.ii` edges. The schedule tables, the per-copy "
        "micro-rotation indices of `cordic_unroll` and the register counts are computed from the "
        "same definitions.",
        "",
        "Every figure passes `layout_check.py` before it is written, and the script stops with a "
        "list of problems if one does not: no text below "
        f"{MIN_PRINTED_PT} pt when the {SHEET_W * UNIT_IN:.1f} in sheet is scaled to a "
        f"{PAGE_WIDTH_IN} in page width (the smallest text is {FS_SMALL:.0f} pt on the sheet "
        f"and prints at {printed_pt:.1f} pt), no overlapping texts, no text off the "
        "canvas, no line through a text, no text straddling a box outline, and no arrowhead "
        f"within {ARROW_CLEARANCE_IN} in of a wire or bus-width slash other than its own.",
        "",
        "Output is deterministic: a fixed SVG hash salt, text as paths and no date or version "
        "metadata. `--check` draws everything into a scratch directory and fails if an SVG, CSV "
        "or this README differs from the committed file, or if a committed `.svg`, `.png` or "
        "`.csv` here is no longer generated. PNGs are not compared, because rasterisation can "
        "differ between FreeType builds. The overview depends on `results/synth/` and "
        "`results/pnr/`, so a rerun of those tracks makes it stale until `make figures` is run "
        "again; that is the check working.",
        "",
        "## Drawing conventions",
        "",
        "- Grey box with a clock wedge: register. Hatched box: alignment register. Black dot in "
        "the corner: the register is cleared by the synchronous `rst`; data registers have no "
        "reset.",
        "- White rounded box: combinational logic. A slash with a number: bus width in bits. A "
        "black bar: wires joined into or split from one bus.",
        "- Dashed vertical line: register stage boundary, labelled with its stage name and the "
        "edge at which it loads, relative to E.",
        "- Grey dashed region: hardware reused every cycle (the folded cores' micro-rotation "
        "step). Dashed outline: an instance (park_datapath) or a combinational stage (the "
        "rotators' pre).",
        "- A thin line ending in a register's left edge without an arrowhead is its load enable "
        "(`done` for the register after a folded core's rotation).",
        "",
        "## What the figures do not show",
        "",
        "- Configurations other than the defaults: other `LUT_BITS` and `N_ITER` change widths "
        "and counts, not the structure; `UNROLL` is drawn only at 2 (and its last-cycle "
        "pass-through is described in a note of `cordic_unroll`).",
        "- `HOLD_COEF = 0` is described in notes, not drawn; it changes no value and no cycle.",
        "- Logic depth, cell area, timing and power. Those are measured by the synthesis, "
        "gate-level and place-and-route tracks (`results/synth/`, `results/gls/`, "
        "`results/pnr/`); only the overview quotes area and clock from them.",
        f"- Word widths at the bit level inside blocks: the figures give widths on the wires "
        f"(for example {W}-bit data, {CW}-bit coefficients, {XW}-bit CORDIC and {RW}-bit rotator "
        "words), not the internal widths of each adder.",
        "",
    ]
    path = outdir / "README.md"
    path.write_text("\n".join(lines))
    return path
