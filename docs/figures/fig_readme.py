"""The index of the figures (figures.csv), the declared register bits
(register_bits.csv) and README.md, which is generated from the CSV files in
the output directory: every table in it is read back from one of them, and
every number in its prose comes from parkfx.config or from those tables.
"""
from __future__ import annotations

import csv
from pathlib import Path

from fig_measured import (AREA_CHANGES, AREA_PAIRS, CURRENT, OTHER, OVERVIEW_CONFIGS,
                          PNR_ACHIEVED, PNR_CAMPAIGN, SYNTH_RTL, SYNTH_SUMMARY, TESTS_VERSIONS,
                          UNRECORDED, Measured, Value)
from fig_overview import failing_parts
from fig_rotators import GAIN_SHIFT, GAIN_SUM_BITS
from fig_stages import DATAPATH_BITS, REGISTER_FIELDS, register_bits
from layout_check import (ARROW_CLEARANCE_IN, MIN_PRINTED_PT, PAGE_HEIGHT_IN, PAGE_WIDTH_IN,
                          SLIDE_IN, slide_text_pt)
from parkfx.config import Config
from parkfx.fixed import CW, RW, W, XW
from schematic import FS_SMALL, SHEET_W, UNIT_IN

FIGURE_FIELDS = ("figure", "drawn_for", "printed_in", "slide_text_pt", "shows")
REGISTER_CONFIGS = ("lut256", "fold14", "fold14u2", "pipe14", "pipe14u2", "rfold14", "rfold14u2",
                    "rpipe14", "rpipe14u2")


def _cfg(name: str) -> Config:
    return Config.from_name(name)


def _cycles(names) -> str:
    """'latency 4 / 18, II 1 / 15' for the configurations named."""
    cfgs = [_cfg(n) for n in names]
    return (f"latency {' / '.join(str(c.latency) for c in cfgs)}, "
            f"II {' / '.join(str(c.ii) for c in cfgs)}")


def figure_rows(names: list[str], sizes: dict | None = None) -> list[dict]:
    """One row per figure: what it is drawn for, what it shows and, when sizes
    gives each figure's (width in, height in, smallest text pt), its printed
    size at the page width and its smallest text on a 16:9 slide."""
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
            f"{', '.join(overview)}); the measured area at the common constraint, the achieved "
            "clock, the slack of every stage that fails one ladder step below it, the clock with "
            "the data-input paths untimed, and the derived throughput, only where results/synth "
            "and results/pnr describe this RTL (see below)."),
        "architectures_area": (
            "Cell area of the same five: by part at the common clock constraint (u_dp split into "
            "the four multipliers and the rest), and in a table at every constraint at which all "
            "five close timing, with the area trade-offs (rotator against CORDIC + multipliers, "
            "pipelined against folded), the closest pair and the spread of u_dp, identical RTL, "
            "at each constraint (measured after synthesis; comparisons derived)."),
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
    drawn_for = {"architectures_overview": " ".join(overview),
                 "architectures_area": " ".join(overview), "park_datapath": "",
                 "lut_core": lut.name, "cordic_folded_core": fold.name,
                 "cordic_pipe_core": pipe.name, "rot_folded_core": rfold.name,
                 "rot_pipe_core": rpipe.name,
                 "cordic_unroll": f"{fold.name} {f2.name} {pipe.name} {p2.name}",
                 "timing_comparison": " ".join(timing)}
    rows = []
    for n in names:
        printed = slide = ""
        if sizes and n in sizes:
            w, h, smallest = sizes[n]
            printed = f"{PAGE_WIDTH_IN} x {h * PAGE_WIDTH_IN / w:.1f}"
            slide = f"{slide_text_pt(w, h, smallest):.1f}"
        rows.append({"figure": n, "drawn_for": drawn_for[n], "printed_in": printed,
                     "slide_text_pt": slide, "shows": shows[n]})
    return rows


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


def _as_measured(values: list[dict]) -> Measured:
    """overview_values.csv read back, to reuse the figure's wording of failing stages."""
    return Measured(values=[Value(**{k: r[k] for k in Value.__dataclass_fields__})
                            for r in values])


def _signed(v: float) -> str:
    return f"{v:+.1f}"


def _runs(periods: list[str], selected: list[str]) -> str:
    """'1.900 to 4.000 ns' for consecutive entries of periods, ', '-joined."""
    groups, run = [], []
    for p in periods:
        if p in selected:
            run.append(p)
        elif run:
            groups.append(run)
            run = []
    if run:
        groups.append(run)
    return ", ".join(g[0] if len(g) == 1 else f"{g[0]} to {g[-1]}" for g in groups) + " ns"


def _area_findings(values: list[dict], constraints: list[dict]) -> list[str]:
    """The area trade-offs at every constraint and where the closest pair is
    resolved, from area_constraints.csv."""
    at = {(r["period_constraint_ns"], r["config"], r["quantity"]): r["value"] for r in constraints}
    periods = list(dict.fromkeys(r["period_constraint_ns"] for r in constraints))
    if not periods:
        return []
    common = next((r["value"] for r in values if r["quantity"] == "period_constraint_ns"), None)
    ref = common if common in periods else periods[0]
    fold_ii, pipe_ii = Config.from_name("fold14").ii, Config.from_name("pipe14").ii

    def change(p, a, b):
        return float(at[(p, f"{a} / {b}", "area_change_pct")])

    def at_ref(kind):
        return " and ".join(f"{_signed(change(ref, a, b))} % {same} ({a} against {b})"
                            for a, b, k, same in AREA_PAIRS if k == kind)
    ranges, signs = [], []
    for a, b, _, _ in AREA_PAIRS:
        vals = sorted(change(p, a, b) for p in periods)
        ranges.append(f"{a} against {b} {_signed(vals[0])} to {_signed(vals[-1])} %")
        signs.append(vals[0] * vals[-1] > 0)
    keep = ("each keeps its sign at every one of them" if all(signs) else
            "not every one keeps its sign")
    out = [f"- **Area trade-offs, and how they move with the constraint.** At {ref} ns, "
           f"{AREA_CHANGES['rotator']} changes the area by {at_ref('rotator')}; "
           f"{AREA_CHANGES['pipelined']} (II {fold_ii} -> {pipe_ii}) changes it by "
           f"{at_ref('pipelined')}. Over the {len(periods)} constraints at which all five close "
           f"timing ({_runs(periods, periods)}) the four changes range over {'; '.join(ranges)}: "
           f"{keep}, but their size depends on the constraint (`area_constraints.csv`, table "
           "below)."]
    closest = {p: next((r for r in constraints if r["period_constraint_ns"] == p
                        and r["quantity"] == "closest_area_difference_pct"), None)
               for p in periods}
    pairs = {r["config"] for r in closest.values() if r is not None}
    judged = [p for p in periods if closest[p] is not None
              and (p, closest[p]["config"], "closest_pair_resolved") in at]
    spreads = [float(at[(p, "u_dp", "identical_rtl_area_spread_pct")]) for p in judged
               if (p, "u_dp", "identical_rtl_area_spread_pct") in at]
    tie = next((r for r in values if r["config"] == "-" and r["quantity"] == "variation_area_pct"), None)
    tie_text = (f"{tie['value']} %, the widest spread of u_dp (park_datapath, the same RTL in every core "
                f"with a datapath) over the met runs at one clock constraint, {tie['conditions'].split(': ', 1)[-1]}"
                if tie else "the widest u_dp spread")
    span = (f" (at these constraints alone u_dp spreads by {min(spreads):.2f} to {max(spreads):.2f} %)"
            if spreads else "")
    if len(pairs) == 1 and judged:
        hi, lo = pairs.pop().split(" / ")
        yes = [p for p in judged if at[(p, f"{hi} / {lo}", "closest_pair_resolved")] == "yes"]
        no = [p for p in judged if p not in yes]

        def example(p):
            return f"{closest[p]['value']} % at {p} ns"
        if not no:
            where = f"at every constraint ({example(yes[0])})"
        elif not yes:
            where = f"at no constraint ({example(no[-1])})"
        else:
            where = (f"at {_runs(periods, yes)} ({example(yes[0])}), but not at "
                     f"{_runs(periods, no)} ({example(no[-1])}), where the two are within what "
                     "synthesis alone does to identical RTL")
        out.append(
            "- **Which area differences are resolved.** The threshold is the project's area tie "
            f"(`syn/variation.py`, `results/synth/variation.csv`): {tie_text}{span}. Sets of whole "
            "cores that differ in hardware, such as rfold N (pre multiplies by X0[N], a different "
            "constant for every N), are not used for it. The "
            f"closest pair of the five is {hi} against {lo} at every constraint; {lo} is smaller "
            f"than {hi} by more than that threshold {where}. Every other pair differs by more than "
            "the closest one, so it is resolved at least wherever the closest pair is "
            "(`area_constraints.csv`).")
    elif judged:
        each = "; ".join(
            f"{p} ns {closest[p]['config'].replace(' / ', ' against ')} {closest[p]['value']} %, "
            + ("resolved" if at[(p, closest[p]["config"], "closest_pair_resolved")] == "yes"
               else "not resolved") for p in judged)
        out.append(
            "- **Which area differences are resolved.** The threshold is the project's area tie "
            f"(`syn/variation.py`, `results/synth/variation.csv`): {tie_text}{span}; sets of whole "
            "cores that differ in hardware are not used for it. The closest pair at each "
            f"constraint: {each} (`area_constraints.csv`).")
    return out


def _postroute_finding(v, names: list[str]) -> str:
    """The post-route clocks with the periods the measured tool noise does not
    separate (overview_values.csv, from results/pnr/achieved_clock.csv)."""
    if not all(v(n, "postroute_period_ns") for n in names):
        return ""
    cells = []
    for n in names:
        span = v(n, "postroute_period_range_ns") or ""
        lo, _, hi = span.partition("..")
        cells.append(f"{n} {v(n, 'postroute_period_ns')}"
                     + (f" ({lo} to {hi} within tool noise)" if lo and lo != hi else ""))
    margin, noise = v("-", "postroute_impl_margin_ns"), v("-", "postroute_tool_noise_setup_ns")
    text = (f"- **Post-route clock.** Smallest period of each core's place-and-route ladder that "
            f"closes after routing (sign-off on both corners, propagated clock, extracted "
            f"parasitics): {', '.join(cells)} ns (`results/pnr/achieved_clock.csv`, campaign "
            f"{PNR_CAMPAIGN})")
    if margin:
        text += f"; IC Compiler optimises to a setup margin of {margin} ns over sign-off"
    if noise:
        text += (f". A change that should not matter (the margin 1 ps off) moves the setup slack by "
                 f"up to {float(noise) * 1000:.1f} ps (tool noise, a lower bound), so a core that "
                 "misses one ladder step lower by less than that may close there too: the ranges "
                 "above, and only cores whose ranges do not overlap are separated by the post-route "
                 "clock")
    return text + ". These are a different stage from the post-synthesis clocks above."


def _clock_findings(values: list[dict]) -> list[str]:
    """Clocks, what fails below them, and the rotators' input path, from
    overview_values.csv."""
    val = {(r["config"], r["quantity"]): r for r in values}

    def v(config, quantity):
        r = val.get((config, quantity))
        return None if r is None else r["value"]
    names = [c.name for c in OVERVIEW_CONFIGS]
    five = " ".join(names)
    if not all(v(n, "achieved_period_ns") for n in names):
        return []
    clocks = ", ".join(f"{n} {v(n, 'achieved_period_ns')}" for n in names)
    line = f"- **Clock.** Achieved post-synthesis periods: {clocks} ns"
    spread = v(five, "achieved_period_spread_pct")
    steps = val.get((five, "achieved_period_ladder_steps"))
    if spread:
        line += f", a spread of {spread} %"
        if steps:
            line += f", {steps['value']} ladder {steps['unit']}"
    line += "."
    verdict = v(five, "achieved_period_spread_against_variation")
    lo = next((r for r in values if r["quantity"] == "variation_period_min_ns"), None)
    hi = next((r for r in values if r["quantity"] == "variation_period_max_ns"), None)
    if verdict and lo and hi:
        runs = v("-", "variation_period_members")
        what = f"{runs} runs" if runs else "runs"
        set_name = lo["conditions"].split("of the set ", 1)[-1]
        tputs = ", ".join(f"{n} {v(n, 'throughput_mtps')}" for n in names)
        if verdict == "within":
            line += (f" The {what} that define the period tie threshold, whose identical "
                     f"multiplier stage limits each of them (`results/synth/variation.csv`, "
                     f"{set_name}: {lo['config']} {lo['value']} to {hi['config']} "
                     f"{hi['value']} ns), span as much (compared unrounded), so at this ladder's "
                     "resolution the clock does not separate the five, and their throughput "
                     f"differs by the II (derived: {tputs} M transforms/s). The rotators are "
                     "limited by other paths than that set (next items), so this compares "
                     "magnitudes, not causes.")
        else:
            line += (f" That is more than the {what} that define the period tie threshold "
                     f"span (`results/synth/variation.csv`, {lo['config']} "
                     f"{lo['value']} to {hi['config']} {hi['value']} ns).")
    out = [line]
    routed = _postroute_finding(v, names)
    if routed:
        out.append(routed)
    m = _as_measured(values)
    lim, named = [], []
    for n in names:
        parts = failing_parts(m, n)
        if parts:
            lim.append(f"{n} at {v(n, 'first_fail_below_ns')} ns: "
                       + ", ".join(f"{w} {s}" for w, s in parts) + " ns")
        if v(n, "limiting_stage_at_first_fail"):
            named.append(f"{n} {v(n, 'limiting_stage_at_first_fail')} "
                         f"({v(n, 'limiting_class_at_first_fail')})")
    if lim:
        out.append("- **What fails one ladder step below the achieved clock** (slack of every "
                   "failing stage, worst first; `results/synth/critical_paths.csv`): "
                   f"{'; '.join(lim)}. The synthesis track names as limiting: {', '.join(named)} "
                   "(stage and path class; `=` joins ties within its 5 ps). A slack of -0.000 is "
                   "a violation below 0.5 ps. *multipliers*: the product registers of u_dp; "
                   "*θ → ROM read*: the LUT core's first stage; *inputs → pre* and *rotation "
                   "chain*: the paths into the rotation registers from the data inputs through "
                   "pre (in the rotators: the two multiplications by X0[N] and the quadrant map) "
                   "and from a rotation register; they are told apart by path class when the "
                   "rotation registers are the only failing stage.")
    rot = [n for n in names if v(n, "achieved_period_inputs_untimed_ns")]
    io = v("-", "io_delay_fraction")
    if rot and io:
        untimed = " and ".join(f"{n} closes at {v(n, 'achieved_period_inputs_untimed_ns')} ns "
                               f"({v(n, 'limiting_class_inputs_untimed')} paths failing first "
                               "one step below)" for n in rot)
        timed = " and ".join(v(n, "achieved_period_ns") for n in rot)
        below = all(float(v(n, "achieved_period_inputs_untimed_ns"))
                    < float(v(n, "first_fail_below_ns") or 0) for n in rot)
        line = (f"- **The rotators' clock is set by their input path.** Every synthesis run puts "
                f"{io} x period of input delay in front of the core "
                f"(`results/synth/flow_record.txt`), so a path from a data input has "
                f"{1 - float(io):.2f} of the period, and in the rotators that path runs through "
                "pre before the first register. With every path from a data input declared false "
                f"(`CONSTRAIN_INPUTS = 0`, otherwise the same flow and RTL), {untimed}, instead "
                f"of {timed} ns (`results/synth/achieved_clock_ablation.csv`).")
        if below:
            line += (" Those periods lie below the first failing period of the constrained runs, "
                     "so the rotation chain's failure there (previous item) is not a limit of "
                     "the chain itself.")
        line += (" Registering the raw inputs (the `C + 3` variant of `docs/DESIGN.md` 9.2) would "
                 "take the input path out of the cycle for one more cycle of latency; it is not "
                 "built, so its clock is not measured.")
        out.append(line)
    return out


def other_revision_inputs(inputs: list[dict]) -> list[str]:
    """Files of overview_inputs.csv (after its first row, this revision's RTL
    digest) whose numbers describe another or an unrecorded revision; a file
    that describes no revision at all (the synthesis flow record) is not one."""
    return [r["file"] for r in inputs[1:]
            if r["sha256"] and (OTHER in r["describes"] or UNRECORDED in r["describes"])]


def _overview_findings(values: list[dict], constraints: list[dict]) -> list[str]:
    """What the overview figures' numbers say about the architectures, every
    number read from overview_values.csv and area_constraints.csv; empty when
    they hold none."""
    val = {(r["config"], r["quantity"]): r for r in values}

    def v(config, quantity):
        r = val.get((config, quantity))
        return None if r is None else r["value"]

    names = [c.name for c in OVERVIEW_CONFIGS]
    out = []
    if all(v(n, "area_total_cell_um2") for n in names):
        period = v(names[0], "period_constraint_ns")
        areas = ", ".join(f"{n} {float(v(n, 'area_total_cell_um2')):,.2f}" for n in names)
        line = (f"- **Area at the common constraint.** Post-synthesis cell area at {period} ns, "
                f"all met: {areas} um^2.")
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
    out += _area_findings(values, constraints)
    out += _clock_findings(values)
    if out:
        routed = all(v(n, "postroute_period_ns") for n in names)
        stages = ("Areas are post-synthesis cell areas, not after layout. The achieved clocks are "
                  "post-synthesis, at the slow corner with a wire-load model and an ideal clock; "
                  + ("the post-route clocks come from routed layouts (propagated clock, extracted "
                     "parasitics, sign-off on both corners) and are a different stage, not compared "
                     "with them here. "
                     if routed else
                     "no post-route number is drawn unless `results/pnr/` describes this RTL. "))
        out += ["- **Limits.** " + stages + "The area comparisons hold at the constraints of the "
                "table. The u_dp spread estimates from one block what synthesis does to identical "
                "RTL; whole cores may vary more. Clocks are points of a ladder: the achieved period "
                "and the first failing one below it differ by one step. Accuracy, power and latency "
                "in time are not part of these figures.", ""]
        out = ["## What the overview figures' numbers show", "",
               "Generated from `overview_values.csv` and `area_constraints.csv`; the conditions of "
               "each number are in its row.", ""] + out
    return out


def _constraint_table(constraints: list[dict]) -> list[str]:
    """area_constraints.csv as one row per (configuration, quantity) and one
    column per constraint."""
    periods = list(dict.fromkeys(r["period_constraint_ns"] for r in constraints))
    keys = list(dict.fromkeys((r["config"], r["quantity"], r["unit"]) for r in constraints))
    at = {(r["period_constraint_ns"], r["config"], r["quantity"]): r["value"]
          for r in constraints}
    return _table(["Configuration", "Quantity", "Unit"] + [f"{p} ns" for p in periods],
                  [[c, q, u] + [at.get((p, c, q), "-") for p in periods] for c, q, u in keys])


def write_readme(outdir: Path, notes: list[str]) -> Path:
    """README.md from figures.csv, register_bits.csv, overview_inputs.csv,
    overview_values.csv and area_constraints.csv in outdir; notes are
    fig_measured's reasons for every number the overview figures leave out."""
    figures = _read(outdir / "figures.csv")
    bits = {r["config"]: r for r in _read(outdir / "register_bits.csv")}
    inputs = _read(outdir / "overview_inputs.csv")
    values = _read(outdir / "overview_values.csv")
    constraints = _read(outdir / "area_constraints.csv")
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
        "`results/tests/`). The exceptions are `architectures_overview`, which adds measured "
        "cell area and achieved clocks, and `architectures_area`, which draws the measured "
        "areas at every clock constraint; both read `results/synth/` and `results/pnr/` when "
        "the figures are drawn and use a number only when it describes the RTL of this "
        "revision (section *Numbers the overview figures read from other tracks*).",
        "",
        "Terms used throughout: *E* is the edge at which a transaction is accepted (input "
        "transfer); *N* = `N_ITER`, the number of CORDIC micro-rotations; *U* = `UNROLL`, "
        "micro-rotations evaluated in one clock period; *C* = ceil(N / U), the rotation cycles "
        "(C = N at U = 1); *latency* = output transfer edge minus input transfer edge; *II* "
        "(initiation interval) = edges between two accepted requests when one is offered on "
        "every cycle; *ladder*: the clock periods at which the synthesis track runs each core, "
        "from relaxed to tight, whose smallest closing period is the achieved clock. *Alignment registers* carry operands (q, mode, x, y) beside the angle "
        "path so that they reach the datapath together with the coefficients they belong to; "
        "valid flags travel with them but are counted apart, in every figure as in "
        "`register_bits.csv`.",
        "",
        "## Figures",
        "",
        "Each figure is an `.svg` and a 200 dpi `.png` of the same name (`figures.csv`). "
        f"*Printed (in)*: its size when scaled to the {PAGE_WIDTH_IN} in text width of a report "
        f"page; every figure fits one page ({PAGE_HEIGHT_IN} in of text height). *Slide text "
        f"(pt)*: its smallest text when the whole figure is fitted to a {SLIDE_IN[0]:.2f} x "
        f"{SLIDE_IN[1]} in (16:9) slide.",
        "",
    ]
    lines += _table(["Figure", "Drawn for", "Printed (in)", "Slide text (pt)", "What it shows"],
                    [[f"`{r['figure']}`", r["drawn_for"] or "-", r["printed_in"] or "-",
                      r["slide_text_pt"] or "-", r["shows"]] for r in figures])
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

    lines += ["## Numbers the overview figures read from other tracks", "",
              "`fig_measured.py` reads these files when the figures are drawn and records each "
              "with its SHA-256 (`overview_inputs.csv`; the first row is the digest of this "
              "revision's RTL: SHA-256 over the sorted `path sha256` lines of `rtl/files.f` and "
              "every file it lists). A number is drawn only when the campaign that produced it "
              f"recorded exactly that RTL (`{SYNTH_RTL}` per synthesis campaign, "
              "`results/pnr/raw/<campaign>/rtl_hashes.json` for place and route, "
              f"`{TESTS_VERSIONS}` for the RTL regression); numbers of "
              "another revision, of an unrecorded one or of an absent file are left out, and the "
              "figures and this section say why.", ""]
    lines += _table(["File", "SHA-256 (first 16 hex digits)", "Numbers of", "Used for"],
                    [[f"`{r['file']}`" if " " not in r["file"] else r["file"],
                      r["sha256"][:16] or "-", r["describes"] or "-",
                      r["used_for"]] for r in inputs])
    lines.append("")
    if values:
        lines += ["Every number `architectures_overview` and the bars of `architectures_area` draw "
                  "(`overview_values.csv`). *measured*: read from a tool report by the track "
                  "named; *derived*: computed here from measured and designed values; "
                  "*constraint*: a target given to the tool; *condition*: a setting under which "
                  "the numbers were measured.", ""]
        lines += _table(["Configuration", "Quantity", "Value", "Unit", "Kind", "Conditions",
                         "File, row"],
                        [[r["config"], r["quantity"], r["value"], r["unit"], r["kind"],
                          r["conditions"], f"`{r['source']}`, {r['row']}"] for r in values])
        lines.append("")
    if constraints:
        lines += ["The areas of the five, their comparisons, the closest pair and the spread of "
                  "u_dp at every clock constraint at which all five close timing "
                  "(`area_constraints.csv`, one row per configuration and quantity; the "
                  "conditions of each value are in the CSV file):", ""]
        lines += _constraint_table(constraints)
        lines.append("")
    if any(r["quantity"] in ("area_total_cell_um2", "achieved_period_ns", "postroute_period_ns")
           for r in values):
        comparable = (f"All areas are post-synthesis cell areas from `{SYNTH_SUMMARY}`, compared "
                      "only at equal clock constraints; the clocks are the smallest period of "
                      "each core's ladder that closes, after synthesis and, where present, after "
                      f"place and route (`{PNR_ACHIEVED}`). Post-synthesis and post-route clocks "
                      "are different stages and are not compared with each other here.")
        lines += [comparable, ""]
    if not values:
        lines += ["The overview draws no measured number for this revision.", ""]
    if notes:
        lines += ["Left out:", ""] + [f"- {n}" for n in notes] + [""]
    other = other_revision_inputs(inputs)
    if other:
        lines += [f"These results describe another revision of the RTL, or an unrecorded one: "
                  f"{', '.join(f'`{f}`' for f in other)}. Once their tracks have rerun on this "
                  "one, `make figures` draws their numbers (and `make figures-check` fails until "
                  "it has run).", ""]
    lines += _overview_findings(values, constraints)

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
        f"list of problems if one does not: no sheet taller than {PAGE_HEIGHT_IN} in at a "
        f"{PAGE_WIDTH_IN} in page width, no text below "
        f"{MIN_PRINTED_PT} pt when the {SHEET_W * UNIT_IN:.1f} in sheet is scaled to a "
        f"{PAGE_WIDTH_IN} in page width (the smallest text is {FS_SMALL:.0f} pt on the sheet "
        f"and prints at {printed_pt:.1f} pt), no overlapping texts, no text off the "
        "canvas, no line through a text, no text straddling a box outline, and no arrowhead "
        f"within {ARROW_CLEARANCE_IN} in of a wire or bus-width slash other than its own.",
        "",
        "Output is deterministic: a fixed SVG hash salt, text as paths and no date or version "
        "metadata. `--check` draws everything into a scratch directory and fails if an SVG, CSV "
        "or this README differs byte for byte from the committed file, if a PNG differs in any "
        "decoded pixel, or if a committed `.svg`, `.png` or `.csv` here is no longer generated. "
        "The pixels depend on the rasteriser: Matplotlib's wheels bundle their own FreeType, so "
        "the version pinned in `requirements.txt` reproduces them; with another build every PNG "
        "differs while the SVGs match, and `--check` says so. The overview figures depend on "
        "`results/synth/` and `results/pnr/`, so a rerun of those tracks makes them stale until "
        "`make figures` is run again; that is the check working.",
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
        "`results/pnr/`); only the two overview figures quote area and clock from them.",
        f"- Word widths at the bit level inside blocks: the figures give widths on the wires "
        f"(for example {W}-bit data, {CW}-bit coefficients, {XW}-bit CORDIC and {RW}-bit rotator "
        "words), not the internal widths of each adder.",
        "",
    ]
    path = outdir / "README.md"
    path.write_text("\n".join(lines))
    return path
