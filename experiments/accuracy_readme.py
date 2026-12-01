"""results/accuracy/README.md, generated from the result files.

Every number in the README is copied from a CSV or JSON file of the same
directory (or the axis-sweep archive) by this module; the findings are
sentences built from those values, and each states only what the code checks.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Callable

import numpy as np

from parkfx import Config

from experiments.accuracy_bounds import E_COEF, E_OUT, atan_halving_violations, engine_of
from experiments.accuracy_cost import NO_COMMON_RUN
from experiments.accuracy_diagnosis import term_labels
from experiments.accuracy_metrics import TIE_TOLERANCE, precision
from experiments.accuracy_aimed import CROSS
from experiments.accuracy_rotator import TIE
from experiments.accuracy_stimulus import ONE

Column = tuple[str, Callable[[dict], object]]
MODE = {"0": "fwd", "1": "inv"}
SET_TITLES = {"axis_sweep": "axis sweep", "unit_disk": "unit disk", "aimed": "aimed",
              "aimed_cross": "other family's aimed"}
PRECISION_UNIT = {"lut": "ROM interval", "cordic": "iteration", "rotator": "iteration"}


def table(rows: list[dict], columns: list[Column]) -> str:
    """A Markdown table; ``columns`` are (header, cell function)."""
    lines = ["| " + " | ".join(h for h, _ in columns) + " |",
             "|" + "|".join("---" for _ in columns) + "|"]
    lines += ["| " + " | ".join(str(f(r)) for _, f in columns) + " |" for r in rows]
    return "\n".join(lines)


def col(key: str) -> Callable[[dict], object]:
    return lambda r: r.get(key, "") or ""


def short(value: str) -> str:
    """A full-precision error value from a CSV, shown to four significant digits."""
    try:
        return f"{float(value):.3e}"
    except ValueError:
        return value


def num(key: str) -> Callable[[dict], object]:
    return lambda r: short(r.get(key, "") or "")


def pct(key: str) -> Callable[[dict], object]:
    """A fraction as a percentage to one decimal, without a "-0.0"."""
    return lambda r: f"{round(100 * float(r[key]), 1) + 0.0:.1f}" if r.get(key) else ""


def pu(code: str) -> str:
    """An output or input code with its p.u. value."""
    return f"{code} ({int(code) / ONE:+.5f})"


def bold_if_default(r: dict) -> str:
    return f"**{r['config']}**" if r["role"] == "default" else r["config"]


def worst_input(r: dict) -> str:
    return (f"{MODE[r['worst_mode']]}, theta {r['worst_theta_code']} "
            f"({float(r['worst_theta_deg']):.3f} deg), "
            f"x {pu(r['worst_x_code'])}, y {pu(r['worst_y_code'])}")


def worst_output(r: dict) -> str:
    return (f"RTL ({r['worst_rtl_u_code']}, {r['worst_rtl_v_code']}) = "
            f"({int(r['worst_rtl_u_code']) / ONE:+.6f}, {int(r['worst_rtl_v_code']) / ONE:+.6f}); "
            f"float ({float(r['worst_float_u_pu']):+.6f}, {float(r['worst_float_v_pu']):+.6f})")


def families(rows: list[dict]) -> list[str]:
    archs = {r["arch"]: Config.from_name(r["config"]).arch_code for r in rows}
    return sorted(archs, key=archs.get)


def by_precision(rows: list[dict]) -> list[dict]:
    return sorted(rows, key=lambda r: (Config.from_name(r["config"]).arch_code,
                                       precision(Config.from_name(r["config"]))))


def listing(names: list[str]) -> str:
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def verb(names: list[str], singular: str, plural: str) -> str:
    return singular if len(names) == 1 else plural


def span(values: list[float], fmt: str) -> str:
    """'a' or 'a to b' for the smallest and largest value."""
    low, high = format(min(values), fmt), format(max(values), fmt)
    return low if low == high else f"{low} to {high}"


def figure(figures: dict[str, str | None], key: str, alt: str) -> str:
    return f"![{alt}]({figures[key]})" if figures.get(key) else ""


# --------------------------------------------------------------------------
# Findings
# --------------------------------------------------------------------------

def finding_verdicts(combined: list[dict], target: str) -> list[str]:
    out = []
    for family in families(combined):
        rows = by_precision([r for r in combined if r["arch"] == family])
        fail = [r["config"] for r in rows if r["meets_target"] == "fail"]
        passing = [r for r in rows if r["meets_target"] == "pass"]
        peaks = {r["config"]: short(r["peak_abs_err_pu"]) for r in rows}
        text = f"**{family}**: "
        text += (f"{listing([f'{n} ({peaks[n]})' for n in fail])} "
                 f"{verb(fail, 'misses', 'miss')} the {target} p.u. target" if fail
                 else f"no configuration misses the {target} p.u. target")
        if passing:
            names = [r["config"] for r in passing]
            text += (f"; {listing(names)} {verb(names, 'meets', 'meet')} it (least precise "
                     f"passing: {names[0]}, peak {peaks[names[0]]} p.u.)")
        else:
            text += "; no configuration meets it"
        out.append(text + ".")
    return out


def cross_misses(predictions: list[dict]) -> tuple[list[dict], dict[str, float]]:
    """The rows that ran the other family's aimed set, and, for those where it found a
    larger error than the configuration's own aimed set, by how much (half output LSB)."""
    crossed = [r for r in predictions if r.get("measured_peak_aimed_cross_pu")]
    misses = {r["config"]: (float(r["measured_peak_aimed_cross_pu"])
                            - float(r["measured_peak_aimed_pu"])) / E_OUT
              for r in crossed
              if float(r["measured_peak_aimed_cross_pu"]) > float(r["measured_peak_aimed_pu"])}
    return crossed, misses


def finding_coverage(predictions: list[dict]) -> list[str]:
    """How much the aimed set adds, where it misses, and whether the pass verdicts
    cover untested inputs."""
    def peak(r: dict, key: str) -> float:
        return float(r[f"measured_peak_{key}_pu"])
    gain = {r["config"]: peak(r, "aimed") / max(peak(r, "axis"), peak(r, "disk")) - 1
            for r in predictions}
    raised = [name for name, g in gain.items() if g > 0]
    crossed, misses = cross_misses(predictions)
    gap = {r["config"]: (float(r["computed_bound_pu"]) - peak(r, "combined")) / E_OUT
           for r in predictions}
    text = (f"The aimed vectors find a larger error than the axis sweep and the unit disk in "
            f"{len(raised)} of {len(predictions)} configurations"
            + (f", by up to {100 * max(gain.values()):.1f} % ({max(gain, key=gain.get)})"
               if raised else "")
            + (". " + aimed_miss_text(crossed, misses) if crossed else "")
            + ". The peak over the tested vectors lies within "
            f"{max(gap.values()):.2f} half output LSB ({max(gap, key=gap.get)}) below the "
            "computed bound (max |coefficient error| + 2^-15; for a rotator with its effective "
            "coefficients and the derived word-arithmetic terms added), which no input of "
            "norm <= 1 can exceed")
    passing = [r for r in predictions if r["measured_verdict"] == "pass"]
    covered = [r["config"] for r in passing if r["computed_bound_verdict"] == "pass"]
    open_ = [r["config"] for r in passing if r["computed_bound_verdict"] != "pass"]
    if passing and not open_:
        text += (f"; for all {len(covered)} passing configurations that bound is at most the "
                 "target, so each pass holds for every input of norm <= 1, not only the tested "
                 "ones")
    elif open_:
        text += (f"; for {listing(open_)} the bound exceeds the target, so the pass is shown for "
                 "the tested vectors only")
    return [text + " (`prediction_check.csv`)."]


def aimed_miss_text(crossed: list[dict], misses: dict[str, float]) -> str:
    """Whether the other family's aimed set found more than a configuration's own."""
    text = (f"The other family's aimed set at equal N (`aimed_cross`, run on the "
            f"{len(crossed)} CORDIC and rotator configurations that have a counterpart) finds a "
            "larger error than the configuration's own aimed set in "
            f"{len(misses)} of {len(crossed)}")
    if not misses:
        return text
    return (text + ": " + listing([f"{name} (+{gap:.3f} half output LSB)"
                                   for name, gap in misses.items()])
            + ". The aimed set is a search guided by the linear error model and can miss the "
              "worst input by that much; the peaks below include both aimed sets, and the "
              "computed bound covers what any search misses")


def finding_prediction(predictions: list[dict]) -> list[str]:
    covered = [r for r in predictions if r.get("predicted_ub_pu")]
    outside = [r["config"] for r in covered if r["axis_peak_within_lb_ub"] != "yes"]
    above = [r["config"] for r in covered if r["combined_peak_at_most_ub"] != "yes"]
    disagree = [r["config"] for r in covered if r["verdict_agrees"] == "no"]
    uncovered = [r["config"] for r in predictions if not r.get("predicted_ub_pu")]
    text = (f"Every one of the {len(covered)} predicted configurations has its measured "
            "axis-sweep peak inside the predicted [LB, UB] and its peak over all tested vectors "
            "below UB" if not (outside or above)
            else f"Outside the predicted window: axis sweep {listing(outside) or 'none'}, tested "
                 f"vectors above UB {listing(above) or 'none'} (see 'Predicted against measured')")
    text += ("; every predicted pass/fail verdict agrees with the measured one" if not disagree
             else f"; predicted and measured verdicts disagree for {listing(disagree)}")
    if uncovered:
        text += f". No derivation covers {listing(uncovered)}"
    return [text + "."]


def finding_lb_edge(predictions: list[dict]) -> list[str]:
    """The derivation's qualitative claim that the axis peak sits at LB, tested."""
    rows = by_precision([r for r in predictions if r.get("lb_edge_predicted") == "yes"])
    if not rows:
        return []
    at = [r for r in rows if r["axis_peak_at_lb_edge"] == "yes"]
    off = [r for r in rows if r["axis_peak_at_lb_edge"] != "yes"]
    where = lambda group: listing([f"{r['config']} ({r['axis_position_in_window']})"  # noqa: E731
                                   for r in group])
    if not off:
        return [f"As predicted, the axis-sweep peak sits at its lower bound LB in {where(at)} "
                "(position in [LB, UB] in brackets)."]
    text = (f"Not as predicted: {where(off)} {verb(off, 'has its', 'have their')} axis-sweep "
            "peak well above LB (position in [LB, UB] in brackets), although the derivation "
            "expects it at LB")
    if at:
        text += f"; {where(at)} {verb(at, 'sits', 'sit')} there as predicted"
    return [text + ". 'Predicted against measured' shows why: rounding adds to the same phase "
                   "lag away from the axes."]


def twins(summary: list[dict], axis: list) -> dict[str, str]:
    """Family -> an earlier family with bit-identical axis-sweep outputs and identical
    summary rows at every common precision, where every run of both matched the
    integer model (0 mismatches, 0 latency errors)."""
    keys = ("stimulus_set", "peak_abs_err_pu", "rmse_pu", "worst_theta_code", "worst_rtl_u_code",
            "worst_rtl_v_code", "rtl_vs_oracle_mismatches", "latency_errors")
    rows_of: dict[str, dict[int, list[tuple]]] = {}
    for r in summary:
        number = precision(Config.from_name(r["config"]))
        rows_of.setdefault(r["arch"], {}).setdefault(number, []).append(tuple(r[k] for k in keys))
    codes = {item[0].name: (item[3], item[4]) for item in axis}
    clean = {r["arch"] for r in summary} - {r["arch"] for r in summary
                                             if r["rtl_vs_oracle_mismatches"] != "0"
                                             or r["latency_errors"] != "0"}

    def same(a: str, b: str, n: int) -> bool:
        ca, cb = codes.get(f"{a}{n}"), codes.get(f"{b}{n}")
        return (rows_of[a][n] == rows_of[b][n] and ca is not None and cb is not None
                and all(np.array_equal(x, y) for x, y in zip(ca, cb)))

    found: dict[str, str] = {}
    archs = families(summary)
    for i, a in enumerate(archs):
        for b in archs[i + 1:]:
            common = set(rows_of[a]) & set(rows_of[b])
            if (b not in found and common and {a, b} <= clean
                    and all(same(a, b, n) for n in common)):
                found[b] = a
    return found


def finding_identical(same_as: dict[str, str]) -> list[str]:
    return [f"{a} and {b} give bit-identical axis-sweep outputs at every common precision "
            "(`axis_sweep_rtl.npz`, compared code for code) and identical peak, RMSE and "
            "worst-case input in every stimulus set; every run of both matched the integer model "
            "with 0 mismatches and 0 latency errors."
            for b, a in same_as.items()]


def finding_dominant(decomposition: list[dict], same_as: dict[str, str]) -> list[str]:
    """Per family: which term leads, its peak relative to the measured peak, its share of
    the error at the worst-case input, and the size of the word term."""
    out = []
    for family in families(decomposition):
        if family in same_as:
            out.append(f"**{family}** error source: the same as {same_as[family]}.")
            continue
        rows = by_precision([r for r in decomposition if r["arch"] == family])
        if not any(r["dominant_term"] for r in rows):
            continue
        groups: dict[str, list[dict]] = {}
        for r in rows:
            groups.setdefault(r["dominant_term"], []).append(r)
        parts = []
        for terms, members in groups.items():
            names = listing([m["config"] for m in members])
            leaders = terms.split(" ~ ")

            def share(term: str) -> str:
                return span([100 * float(m[f"{term}_share_at_worst"]) for m in members], ".0f")

            if len(leaders) == 1:
                ratio = span([100 * float(m[f"{leaders[0]}_peak_over_measured_peak"])
                              for m in members], ".0f")
                parts.append(f"{members[0]['dominant_term_label']} dominates in {names} (its peak "
                             f"is {ratio} % of the measured peak; at the worst-case input it "
                             f"makes {share(leaders[0])} % of the error)")
            else:
                shares = ", ".join(f"{t} {share(t)} %" for t in leaders)
                parts.append(f"no single term dominates in {names}: "
                             f"{members[0]['dominant_term_label']} are comparable (at the "
                             f"worst-case input {shares} of the error)")
        word = [100 * float(r["word_peak_over_measured_peak"]) for r in rows
                if r.get("word_peak_over_measured_peak")]
        tail = (f" The word term's peak is at most {max(word):.1f} % of the measured peak."
                if word else "")
        out.append(f"**{family}** error source: {'; '.join(parts)}.{tail}")
    return out


def _noise_text(r: dict) -> str:
    """The noise estimates a margin is compared with, as named in the README."""
    parts = []
    if r.get("synth_area_tie_pct"):
        parts.append(f"the {r['synth_area_tie_pct']} % area variation that `results/synth` "
                     "calls a tie (`variation.csv`)")
    if r.get("margin_exceeds_datapath_spread") not in (None, "", "n/a (no datapath)",
                                                       "no noise estimate"):
        parts.append(f"the {float(r['datapath_spread_um2']):,.0f} um^2 datapath spread")
    return " and ".join(parts) or "no noise estimate"


def _margin_against_noise(r: dict) -> str:
    """Whether the margin to the runner-up lies above or within each noise estimate."""
    tie = r.get("margin_exceeds_synth_area_tie")
    spread = r.get("margin_exceeds_datapath_spread")
    checks = [(f"the {r['synth_area_tie_pct']} % area variation that `results/synth` calls a "
               "tie (`variation.csv`)", tie) if r.get("synth_area_tie_pct") else None,
              (f"the {float(r['datapath_spread_um2']):,.0f} um^2 datapath spread", spread)
              if spread in ("yes", "no") else None]
    checks = [c for c in checks if c]
    if not checks:
        return "with no noise estimate that applies to this family"
    above = [name for name, flag in checks if flag == "yes"]
    within = [name for name, flag in checks if flag != "yes"]
    text = []
    if within:
        text.append("within " + " and ".join(within))
    if above:
        text.append(("but " if within else "") + "above " + " and ".join(above))
    return ", ".join(text)


def _unresolved(r: dict) -> str:
    """Why the cheapest point of a family is not resolved from its runner-up."""
    base = (f"{r['cheapest_qualifying']} is the cheapest by single-run area only: "
            f"{float(r['margin_to_runner_up_um2']):,.0f} um^2 ({r['margin_to_runner_up_pct']} %) "
            f"below {r['runner_up']}, {_margin_against_noise(r)}")
    if r.get("synth_area_tie_from_this_family") == "yes":
        base += (f" (that variation is the spread of this family's own members, "
                 f"`{r['synth_area_tie_set']}`, so it cannot separate two of them by itself; "
                 "the trend test is the independent evidence)")
    unit = PRECISION_UNIT.get(engine_of(Config.from_name(r["cheapest_qualifying"])),
                              "unit of the precision number")
    if r.get("family_area_tracks_precision") == "no":
        return (f"{r['family']}: total area shows no significant trend with precision over "
                f"{r['family_points']} synthesised configurations (slope "
                f"{r['family_slope_um2_per_unit']} +/- {r['family_slope_stderr_um2']} um^2 per "
                f"{unit}, R^2 = {r['family_fit_r2']}, p = {r['family_slope_p_value']}), so every "
                f"qualifying {r['family']} configuration costs the same within synthesis noise; "
                f"{base}.")
    return f"{r['family']}: {base}, so the two are not resolved."


def _resolved(r: dict) -> str:
    """The trade-off a resolved cheapest point stands for: the next qualifying step
    and the family's area per unit of precision."""
    unit = PRECISION_UNIT.get(engine_of(Config.from_name(r["cheapest_qualifying"])),
                              "unit of the precision number")
    trend = (f", and the family's area grows {r['family_slope_um2_per_unit']} +/- "
             f"{r['family_slope_stderr_um2']} um^2 per {unit} (R^2 = {r['family_fit_r2']}, "
             f"{r['family_points']} configurations)" if r.get("family_slope_um2_per_unit")
             else " (too few synthesised configurations for a family trend)")
    return (f"{r['family']}: {r['cheapest_qualifying']} is resolved as the cheapest: the next "
            f"qualifying configuration, {r['runner_up']} (peak {short(r['runner_up_peak_pu'])} "
            f"p.u.), costs {float(r['margin_to_runner_up_um2']):,.0f} um^2 "
            f"({r['margin_to_runner_up_pct']} %) more, above {_noise_text(r)}{trend}.")


def _not_at_common_clock(costs: list[dict]) -> list[str]:
    """UNROLL rows: which have a cost point at the common clock, and which were
    synthesised only at other periods."""
    unrolled = [r for r in costs if r.get("accuracy_from")]
    if not unrolled:
        return []
    with_area = [r for r in unrolled if r.get("area_total_cell_um2")]
    missing = [r["config"] for r in unrolled if r.get("timing_met") == NO_COMMON_RUN]
    by_name = {r["config"]: r for r in costs}
    parts = [f"{r['config']} {float(r['area_total_cell_um2']):,.2f} um^2 against "
             f"{float(by_name[r['accuracy_from']]['area_total_cell_um2']):,.2f} for "
             f"{r['accuracy_from']}" for r in with_area
             if by_name.get(r["accuracy_from"], {}).get("area_total_cell_um2")]
    text = (f"UNROLL > 1 rows take the accuracy of their UNROLL = 1 row; of the {len(unrolled)}, "
            f"{len(with_area)} were synthesised at the common clock"
            + (f" ({'; '.join(parts)})" if parts else "") + ".")
    if missing:
        text += (f" The other {len(missing)} ({listing(missing)}) were synthesised only at "
                 "longer periods, so they have no cost point here (`synth_inputs.json`, "
                 "`only_at_other_periods`; their areas at their own clock are in "
                 "`results/synth`).")
    return [text]


def _unsynthesised(r: dict) -> bool:
    """True when no member of the family has a synthesis of the measured RTL."""
    members = [*r["qualifying_by_area"].split(), *r["non_qualifying"].split()]
    return bool(members) and set(r["not_synthesised"].split()) == set(members)


def _no_cost_point(r: dict) -> str:
    missing = r["not_synthesised"].split()
    if _unsynthesised(r):
        return (f"{r['family']}: no synthesis of the measured RTL at the common clock in "
                "`results/synth`, so it has no cost point.")
    text = f"{r['family']}: no synthesised configuration meets the target with timing met"
    return text + (f"; not synthesised: {listing(missing)}." if missing else ".")


def finding_cost(lowest: list[dict], target: str, costs: list[dict] = ()) -> list[str]:
    out = []
    best = [r for r in lowest if r.get("cheapest_qualifying")]
    if best:
        parts = [f"{r['family']}: {r['cheapest_qualifying']} "
                 f"({float(r['area_total_cell_um2']):,.0f} um^2, "
                 + ("the smallest" if float(r["area_vs_cheapest_family_pct"]) == 0
                    else f"+{r['area_vs_cheapest_family_pct']} %")
                 + f"; contract II {r['ii_contract']}, latency {r['latency_contract']} cycles)"
                 for r in best]
        out.append(f"Lowest-area configuration meeting {target} p.u., per family, at the common "
                   f"{best[0]['common_period_ns']} ns clock (post-synthesis, "
                   "`results/synth`): " + "; ".join(parts) + ".")
    for r in lowest:
        if r.get("cheapest_resolved") == "yes":
            out.append(_resolved(r))
        elif r.get("cheapest_resolved") == "no":
            out.append(_unresolved(r))
    out += _not_at_common_clock(list(costs))
    none = [r for r in lowest if not r.get("cheapest_qualifying")]
    if len(none) > 1 and len(none) == len(lowest) and all(map(_unsynthesised, none)):
        out.append(f"No family ({listing([r['family'] for r in none])}) has a synthesis of the "
                   "measured RTL at the common clock in `results/synth`, so no cost point is "
                   "given.")
    else:
        out += [_no_cost_point(r) for r in none]
    return out


def count_range(rows: list[dict], key: str) -> str:
    values = [int(r[key]) for r in rows]
    return f"{min(values)}" if min(values) == max(values) else f"{min(values)} to {max(values)}"


def finding_clipping(combined: list[dict], saturation: list[dict]) -> list[str]:
    clipped = sum(int(r["clipped_components"]) for r in combined)
    total = sum(int(r["components"]) for r in combined)
    over = [r["config"] for r in saturation if r["unclipped_over_norm_scaled_ub"] not in ("", "0")]
    per_config = saturation[0]["components"]
    text = (f"Clipping: {clipped:,} of {total:,} output components of the norm <= 1 sets clipped, so "
            "no clipping is hidden in the main table. In the directed norm > 1 set "
            f"({per_config} components per configuration), outputs clip where the exact result "
            f"is out of range ({count_range(saturation, 'clipped_and_required')} per configuration); "
            "the coefficient error also pushes "
            f"{count_range(saturation, 'clipped_not_required')} components whose exact value fits "
            "over the rail, and pulls "
            f"{count_range(saturation, 'required_not_clipped')} whose exact value does not fit back "
            "inside it (`saturation_summary.csv`)")
    text += (". Every unclipped component of that set stays within the predicted bound scaled by "
             "its input norm" if not over
             else f". Unclipped components above the norm-scaled bound: {listing(over)}")
    return [text + "."]


def finding_transactions(record: dict) -> list[str]:
    runs = record["scoreboard"]
    variants = [r for r in runs if r.get("variant")]
    total = sum(r["transactions"] for r in runs)
    bad = sum(r["mismatches"] + r["latency_errors"] for r in runs)
    text = (f"{total:,} RTL transactions in {len(runs)} simulator runs "
            f"({len(runs) - len(variants)} runs of the configurations in the tables, "
            f"{len(variants)} of the schedule variants), every output compared bit for bit with "
            "the integer model of its architecture: "
            + ("all bit-exact, no latency error" if bad == 0
               else f"{bad} mismatches or latency errors")
            + f" (`run_record.json`, {record['simulator']}).")
    return [text]


def finding_tightness(predictions: list[dict]) -> list[str]:
    """How much of UB the measured peak uses, per derivation family."""
    out = []
    groups: dict[str, list[dict]] = {}
    for r in predictions:
        if r.get("combined_peak_over_ub"):
            groups.setdefault(r["engine"], []).append(r)
    for engine, rows in groups.items():
        rows = by_precision(rows)
        ratios = [float(r["combined_peak_over_ub"]) for r in rows]
        low, high = rows[ratios.index(min(ratios))], rows[ratios.index(max(ratios))]
        where = (f"{low['config']}" if low is high
                 else f"lowest {low['config']}, highest {high['config']}")
        out.append(f"Tightness of UB, {engine} ({rows[0]['derivation']}): the peak over all "
                   f"tested vectors is {span([100 * r for r in ratios], '.1f')} % of UB "
                   f"({where}; `prediction_check.csv`).")
    return out


def half_lsb_span(rows: list[dict]) -> str:
    """The range of CORDIC - rotator over the per-set and combined columns of ``rows``."""
    keys = ("difference_axis_half_output_lsb", "difference_disk_half_output_lsb",
            "difference_aimed_half_output_lsb", "difference_half_output_lsb")
    values = [float(r[k]) for r in rows for k in keys if r.get(k)]
    return f"{min(values):+.3f} to {max(values):+.3f}"


def finding_rotator_vs_cordic(comparison: list[dict]) -> list[str]:
    if not comparison:
        return []
    better = [r for r in comparison if r["more_accurate"] == "rotator"]
    worse = [r for r in comparison if r["more_accurate"] == "cordic"]
    tied = [r for r in comparison if r["more_accurate"] in (TIE, "equal")]
    apart = [r for r in comparison if r["stimulus_identical"] != "yes"]
    largest = max(comparison, key=lambda r: abs(float(r["difference_cordic_minus_rotator_pu"])))
    parts = []
    if better:
        parts.append("the rotator has the lower peak on every set at "
                     f"N = {listing([r['n_iter'] for r in better])}")
    if worse:
        parts.append("the multiplier CORDIC has the lower peak on every set at "
                     f"N = {listing([r['n_iter'] for r in worse])}")
    if tied:
        parts.append(f"at N = {listing([r['n_iter'] for r in tied])} the order changes from set "
                     f"to set (CORDIC - rotator {half_lsb_span(tied)} half output LSB over the "
                     "sets), a tie")
    if apart:
        parts.append(f"at N = {listing([r['n_iter'] for r in apart])} the two ran different "
                     "vectors and are not compared")
    text = (f"Rotator against multiplier CORDIC at equal N ({comparison[0]['n_iter']} to "
            f"{comparison[-1]['n_iter']}), on identical stimulus (each also ran the other's "
            "aimed set; axis sweep, unit disk and both aimed sets compared one by one and "
            "together): " + "; ".join(parts)
            + f". The largest difference over all tested vectors is at N = {largest['n_iter']}: "
            f"rotator {short(largest['rotator_peak_pu'])} against CORDIC "
            f"{short(largest['cordic_peak_pu'])} p.u., "
            f"{float(largest['difference_cordic_minus_rotator_pu']):.2e} p.u. "
            f"({largest['difference_half_output_lsb']} half output LSB, "
            f"{largest['difference_pct_of_cordic']} %)")
    word = [(float(r["cordic_word_term_peak_pu"]), float(r["rotator_word_term_peak_pu"]))
            for r in comparison if r.get("cordic_word_term_peak_pu")]
    same_phase = all(math.isclose(float(r["cordic_phase_term_peak_pu"]),
                                  float(r["rotator_phase_term_peak_pu"]), rel_tol=1e-9)
                     for r in comparison if r.get("cordic_phase_term_peak_pu"))
    if word:
        text += (". " + ("Both turn by the same residual angle (phase-term peaks equal to within "
                         "a relative 1e-9 at every N), which dominates the peak; the word term"
                         if same_phase else "The word term")
                 + f" is {min(c for c, _ in word):.2e} to "
                 f"{max(c for c, _ in word):.2e} p.u. for the CORDIC and "
                 f"{min(r for _, r in word):.2e} to {max(r for _, r in word):.2e} for the rotator. "
                 "The CORDIC's larger word term is its rounding of the coefficients to Q2.16: "
                 "kept at 22 fractional bits (model), the CORDIC gives the rotator's axis-sweep "
                 f"outputs in {span([float(r['model_axis_identical_to_cordic_unrounded_pct']) for r in comparison], '.1f')} % "
                 f"of the transactions, against {span([float(r['axis_identical_to_cordic_rtl_pct']) for r in comparison], '.1f')} % "
                 "for the RTL CORDIC. Where the residual angle is large against that term (small "
                 "N), the difference in peak is where the final rounding happens to fall, a "
                 "fraction of an output LSB either way (`rotator_vs_cordic.csv`)")
    return [text + "."]


def schedule_summary(schedule: list[dict]) -> list[dict]:
    """One row per variant, aggregated over its stimulus sets."""
    out: dict[str, dict] = {}
    for r in schedule:
        v = out.setdefault(r["variant"], {**r, "sets": 0, "transactions": 0, "outputs_compared": 0,
                                          "outputs_differing": 0, "rtl_vs_oracle_mismatches": 0,
                                          "latency_errors": 0, "identical": "yes",
                                          "latency": set(), "interval": set()})
        v["sets"] += 1
        for key in ("transactions", "outputs_compared", "outputs_differing",
                    "rtl_vs_oracle_mismatches", "latency_errors"):
            v[key] += int(r[key])
        v["identical"] = "yes" if v["identical"] == "yes" and r["identical"] == "yes" else "no"
        v["latency"] |= set(r["latency_observed"].split())
        v["interval"] |= set(r["accept_interval_observed"].split())
    for v in out.values():
        v["latency_observed"] = " ".join(sorted(v.pop("latency"), key=int))
        v["accept_interval_observed"] = " ".join(sorted(v.pop("interval"), key=int))
        v["cycles_as_contract"] = ("yes" if v["latency_observed"] == str(v["latency_contract"])
                                   and v["accept_interval_observed"] == str(v["ii_contract"])
                                   else "no")
        for key in ("sets", "rtl_vs_oracle_mismatches", "latency_errors", "outputs_differing"):
            v[key] = str(v[key])
    return list(out.values())


def finding_schedule(schedule: list[dict]) -> list[str]:
    if not schedule:
        return []
    rows = schedule_summary(schedule)
    out = []
    for parameter in dict.fromkeys(r["parameter"] for r in rows):
        group = [r for r in rows if r["parameter"] == parameter]
        same = [r for r in group if r["identical"] == "yes"]
        total = sum(r["transactions"] for r in group)
        differing = sum(int(r["outputs_differing"]) for r in group)
        off = [r["variant"] for r in group if r["cycles_as_contract"] != "yes"]
        text = (f"{parameter} changes no output value on the RTL: "
                if len(same) == len(group) else f"{parameter} changes outputs on the RTL: ")
        text += (f"{len(same)} of {len(group)} variants ({listing([r['variant'] for r in group])}) "
                 f"give output sequences identical to their reference's, {total:,} transactions "
                 f"over the four stimulus sets, {differing} outputs differing; "
                 + ("each observed latency and accept interval is the variant's own contract "
                    "value" if not off else f"latency or accept interval off the contract: "
                                            f"{listing(off)}")
                 + " (`schedule_equivalence.csv`).")
        out.append(text)
    return out


def wordlength_series(rows: list[dict]) -> list[list[dict]]:
    series: dict[tuple[str, str], list[dict]] = {}
    for r in rows:
        series.setdefault((r["study"], r["config"]), []).append(r)
    return list(series.values())


def finding_wordlength(rows: list[dict]) -> list[str]:
    if not rows:
        return []
    parts = []
    for points in wordlength_series(rows):
        first = points[0]
        contract = next(r for r in points if r["is_contract"] == "yes")
        parts.append(f"{first['config']} {first['parameter']} = {first['contract_bits']} "
                     f"bits is {first['contract_bits_beyond_knee']} beyond its knee at "
                     f"{first['knee_bits']} and {float(contract['above_floor_half_lsb']):.2f} "
                     "half output LSB above the floor")
    return ["Word length (model study, not RTL; `word_length_sweep.csv`): "
            + "; ".join(parts) + "."]


def finding_synth(provenance: dict | None) -> list[str]:
    if not provenance:
        return []
    out = []
    for name, check in provenance["campaigns"].items():
        if check["rtl_matches_measured"] != "yes":
            out.append(f"Synthesis campaign `{name}` of `results/synth` does not describe the RTL "
                       f"measured here ({len(check['files_differing_from_measured'])} RTL files "
                       "differ, `synth_inputs.json`), so its areas are left out of every cost "
                       "table; `make accuracy-report` must be rerun after results/synth is "
                       "regenerated.")
    if provenance.get("measured_rtl_matches_checkout") == "no":
        out.append("The accuracy run measured RTL other than the checkout: "
                   f"{listing(provenance['files_differing_measured_vs_checkout'])} differ.")
    return out


# --------------------------------------------------------------------------
# Sections
# --------------------------------------------------------------------------

def section_method(record: dict, target: str) -> str:
    sets = record["stimulus_sets"]
    runs = record["scoreboard"]
    transactions = sum(r["transactions"] for r in runs)
    mismatches = sum(r["mismatches"] for r in runs)
    latency = sum(r["latency_errors"] for r in runs)
    variants = [r for r in runs if r.get("variant")]
    cross_row = (f"| `{CROSS}` | {sets[CROSS]} |\n" if CROSS in sets else "")
    identity = (f"\nEach set is identified in `accuracy_summary.csv` by `stimulus_sha256` "
                f"({record['stimulus_sha256']}).\n" if record.get("stimulus_sha256") else "")
    return f"""## What was measured, and how

**Measured:** the output codes of the `park_core` RTL, simulated with
{record['simulator']} through `rtlsim.run_stream` (one simulator run per
configuration and stimulus set, a request offered on every cycle), for all
five architectures: the LUT (ARCH 0), the folded and pipelined coefficient
CORDIC (ARCH 1, 2) that feed the multiplier datapath, and the folded and
pipelined rotators (ARCH 3, 4, docs/DESIGN.md 9.2) that turn the input vector
itself. Every output was checked bit for bit against the integer oracle of its
architecture (`parkfx.park_int_vec`: trig engine and datapath, or
`parkfx.rotator`) by `scoreboard.check_stream`: {transactions:,} transactions
in {len(runs)} runs, {mismatches} mismatches, {latency} latency errors
(`run_record.json`). {len(variants)} of those runs are the schedule variants
of the section "UNROLL and HOLD_COEF change no value". The
errors below are errors **of the RTL outputs**, against
`parkfx.park_float_vec`: a float64 rotation of the exactly decoded input
codes, without coefficient quantisation, rounding or saturation.

- error of a component = RTL code / 2^14 - float64 value (p.u.); both outputs
  u and v of every transaction count as components;
- **peak** = largest absolute component error over the vectors of a set: a
  measurement over the *tested* vectors, which can only fall short of the peak
  over all inputs. The **computed bound** (below) closes the gap from above;
- **RMSE** = root mean square over all components of one set. It describes an
  input distribution, so it is given per set and not for the union of sets;
- **worst-case input** = the first transaction, in stimulus order, whose error
  is within a relative {TIE_TOLERANCE:g} of the peak. Inputs related by quadrant
  symmetry reach the same error exactly; "ties" counts the components that do;
- **target** {target} p.u. peak (`params/manifest.json`, `accuracy_target_pu`),
  applied to the union of a configuration's norm <= 1 sets (`combined`): pass
  when its peak <= target.

| Stimulus set | Definition |
|---|---|
| `axis_sweep` | {sets['axis_sweep']} |
| `unit_disk` | {sets['unit_disk']}; seed `unit_disk` = {record['seeds']['unit_disk']} (`params/manifest.json`) |
| `aimed` | {sets['aimed']} |
{cross_row}| `combined` | the sets above together: the vectors of norm <= 1 that the configuration ran |
| `saturation` | {sets['saturation']}; reported only in `saturation_summary.csv`, never in the main table |
{identity}

The aimed set exists because the error of an output is (x, y) . d + r, with d
that output's row of the coefficient error and |r| <= 2^-15 the single output
rounding: it peaks for an input along d, which the axis sweep and random
vectors rarely hit. The same algebra gives the **computed bound**
max over theta of |(dc, ds)| + 2^-15, which no input of norm <= 1 can exceed
(`experiments/accuracy_aimed.py`). The aimed set is a search guided by that
linear model, not an exhaustive one: the rounding inside the arithmetic is not
in the model, so it can miss the worst input by part of an output LSB (the
findings say where `aimed_cross` found more); the computed bound covers that.

For a rotator the "coefficient error" is that of its *effective* coefficients
G_N cos(phi_eff), -+G_N sin(phi_eff): its output before the final rounding is
G_N R(phi_eff) v plus the rounding inside the recurrence, so the aimed set
uses those rows, and its computed bound adds the derived bounds of that
rounding (steps R3 and R4 below) to the enumerated linear term.

**Computed, not measured:** the predicted bounds and the computed bound
(`prediction_check.csv`, `rotator_bounds.csv`), the phase and word terms of
the decomposition (`error_decomposition.csv`), the CORDIC-without-rounding
comparison of `rotator_vs_cordic.csv` (columns `model_*`; its UB columns are
`*_predicted_ub_pu`) and the whole word-length study (`word_length_sweep.csv`,
column `source`) come from the design constants and integer models;
`rotator_bounds.csv` says so in its `source` column.
**Taken from another experiment:** cell areas, from
`results/synth/synth_summary.csv`, read when the report runs
(`synth_inputs.json` records the SHA-256 of each file read). Latency and II columns named `*_contract`
are the `parkfx.Config` contract values; `*_observed` are what the scoreboard
measured on these streams (a request on every cycle). Columns `ARCH`,
`LUT_BITS`, `N_ITER` are the compile defines; the precision define an
architecture ignores is left blank (`run_record.json` has every value passed).
"""


def section_main(combined: list[dict], by_set: dict[str, dict[str, dict]]) -> str:
    rows = by_precision(combined)

    def per_set(name: str, key: str) -> Callable[[dict], object]:
        return lambda r: short(by_set[r["config"]].get(name, {}).get(key, ""))

    main = table(rows, [
        ("Config", bold_if_default), ("Role", col("role")),
        *((f"Peak, {SET_TITLES[s]} (p.u.)", per_set(s, "peak_abs_err_pu")) for s in SET_TITLES),
        ("Peak, all tested (p.u.)", num("peak_abs_err_pu")),
        ("Peak (output LSB)", col("peak_abs_err_lsb")),
        ("RMSE, axis sweep (p.u.)", per_set("axis_sweep", "rmse_pu")),
        ("RMSE, unit disk (p.u.)", per_set("unit_disk", "rmse_pu")),
        ("Target (p.u.)", col("target_pu")), ("Verdict", col("meets_target")),
        ("Clipped components", col("clipped_components")),
        ("RTL vs oracle mismatches", col("rtl_vs_oracle_mismatches"))])
    worst = table(rows, [("Config", bold_if_default), ("Set", col("worst_stimulus_set")),
                         ("Worst-case input", worst_input),
                         ("Component", col("worst_component")), ("Ties", col("worst_ties")),
                         ("Outputs", worst_output), ("Error (p.u.)", num("worst_err_pu"))])
    return f"""## Main table: vectors of norm <= 1

From `accuracy_summary.csv` (one row per configuration and stimulus set; the
rows below are the `combined` set with the per-set values beside them; the
other family's aimed set is blank where a configuration has none). Every
configuration of the manifest is listed, failing ones included; defaults in
bold. One output LSB is 2^-14 p.u.

{main}

Worst-case inputs over all tested vectors of norm <= 1 (the per-set worst
cases are in `accuracy_summary.csv`). Codes are signed 16-bit with 14
fractional bits (p.u. in brackets); theta is the 16-bit phase code; fwd =
forward Park (mode 0), inv = inverse (mode 1).

{worst}
"""


def section_prediction(predictions: list[dict], decomposition: list[dict],
                       figures: dict[str, str | None]) -> str:
    rows = by_precision(predictions)
    body = table(rows, [
        ("Config", bold_if_default), ("Derivation", col("derivation")),
        ("Predicted LB, axis sweep (p.u.)", num("predicted_lb_axis_pu")),
        ("Predicted UB (p.u.)", num("predicted_ub_pu")), ("Predicted verdict", col("predicted_verdict")),
        ("Measured peak, axis (p.u.)", num("measured_peak_axis_pu")),
        ("Measured peak, all tested (p.u.)", num("measured_peak_combined_pu")),
        ("Axis peak in [LB, UB]", col("axis_peak_within_lb_ub")),
        ("All tested <= UB", col("combined_peak_at_most_ub")),
        ("Position in [LB, UB]", col("axis_position_in_window")),
        ("Measured verdict", col("measured_verdict")), ("Verdicts agree", col("verdict_agrees")),
        ("Peak, all tested / UB", col("combined_peak_over_ub")),
        ("Computed bound (p.u.)", num("computed_bound_pu")),
        ("Verdict from computed bound", col("computed_bound_verdict"))])
    return f"""## Predicted against measured

`docs/related_work.md` section 3 derives, for the LUT and the coefficient
CORDIC, an upper bound UB on the peak error of any input of norm <= 1 and a
lower bound LB on the peak of the unit-axis sweep (sources in
`docs/references.md`); the section "Rotator bounds" below derives both for the
rotators in the same way. `accuracy_bounds.py` computes all of them from the
stated formulas and the design constants; the LUT and CORDIC values equal the
tables of related_work.md to their printed digits (`tests/test_accuracy.py`).
"Peak, all tested / UB" is the tightness of UB. A peak "in [LB, UB]" is compared with a
relative allowance of 1e-12 for float64 evaluation noise only. "Position" is
0 at LB and 1 at UB. The computed bound is not a formula of related_work.md:
it is evaluated on the integer model's coefficients (see the method section),
and a "pass" from it holds for every input of norm <= 1. From
`prediction_check.csv`:

{body}

{figure(figures, 'precision', 'Measured peak and RMSE against precision, with predicted bounds')}

{lb_edge_text(rows, {r['config']: r for r in decomposition})}
"""


def lb_edge_text(predictions: list[dict], decomposition: dict[str, dict]) -> str:
    """The LB-edge prediction against the measurement, with the decomposition at the
    worst-case axis input of every configuration it concerns."""
    rows = [r for r in predictions if r.get("lb_edge_predicted") == "yes"]
    if not rows:
        return ""
    valid = (" LB is still a lower bound of every one of these peaks; the \"lower edge\" "
             "statement holds only where that rounding happens not to add."
             if all(r["axis_peak_within_lb_ub"] == "yes" for r in rows) else "")
    body = table([{**r, **decomposition.get(r["config"], {})} for r in rows], [
        ("Config", bold_if_default), ("Position in [LB, UB]", col("axis_position_in_window")),
        ("At LB (<= 0.1)", col("axis_peak_at_lb_edge")),
        ("Worst-case axis input", lambda r: f"{MODE[str(r['worst_mode'])]}, theta "
                                            f"{r['worst_theta_code']}"),
        ("Predicted LB (p.u.)", num("predicted_lb_axis_pu")),
        ("Phase term there (p.u.)", num("phase_term_at_worst_pu")),
        ("Word term there (p.u.)", num("word_term_at_worst_pu")),
        ("Output rounding there (p.u.)", num("output_term_at_worst_pu")),
        ("Output rounding / 2^-15", lambda r: f"{float(r['output_term_at_worst_pu']) / E_OUT:+.3f}"
         if r.get("output_term_at_worst_pu") else "")])
    return f"""The derivation of a narrow LUT window also predicts *where* the peak sits:
LB = sin(eps_max) is reached exactly at the last code of an interval next to an
axis (exact ROM entries, output exactly 0), and related_work.md 3.3 step 5
concludes that the measured peak "should sit at its lower edge". The table tests
that, with the three error terms (`error_decomposition.csv`) at the worst-case
axis input. The same truncation lag also occurs at ROM indices away from the
axes, where the exact output is not 0: there the phase term alone is close to
LB, and output rounding (up to 2^-15) and ROM word rounding add to it. Where
they add up, the peak lies above LB.{valid}

{body}
"""


def section_diagnosis(decomposition: list[dict], figures: dict[str, str | None]) -> str:
    rows = by_precision(decomposition)
    peaks = table(rows, [
        ("Config", bold_if_default), ("Measured peak (p.u.)", num("measured_peak_pu")),
        ("Phase term peak (p.u.)", num("phase_term_peak_pu")),
        ("Phase peak / measured (%)", pct("phase_peak_over_measured_peak")),
        ("Word term peak (p.u.)", num("word_term_peak_pu")),
        ("Word peak / measured (%)", pct("word_peak_over_measured_peak")),
        ("Output rounding peak (p.u.)", num("output_term_peak_pu")),
        ("Output peak / measured (%)", pct("output_peak_over_measured_peak")),
        ("Dominant", col("dominant_term_label"))])
    split = table(rows, [
        ("Config", bold_if_default), ("Worst-case axis input", lambda r: (
            f"{MODE[str(r['worst_mode'])]}, theta {r['worst_theta_code']}, x {r['worst_x_code']}, "
            f"y {r['worst_y_code']}, {r['worst_component']}")),
        ("Measured error (p.u.)", num("worst_err_pu")),
        ("Phase (p.u.)", num("phase_term_at_worst_pu")), ("Phase (%)", pct("phase_share_at_worst")),
        ("Word (p.u.)", num("word_term_at_worst_pu")), ("Word (%)", pct("word_share_at_worst")),
        ("Output (p.u.)", num("output_term_at_worst_pu")),
        ("Output (%)", pct("output_share_at_worst"))])
    return f"""## Diagnosis: which error source dominates

The axis-sweep error of every transaction is split into three terms
(`accuracy_diagnosis.py`):

- **phase**: rotating by the engine's effective angle instead of theta. LUT:
  the phase truncated to the ROM grid of 2^(LUT_BITS+2) points per turn.
  CORDIC: the residual angle, i.e. the angle sum d_i atan(2^-i) that the
  micro-rotations actually turn (directions from the integer residual
  recurrence) differs from theta.
  Rotator: the same, for the rotation angle phi = theta (inverse) or -theta
  (forward).
- **word**: the finite word at that angle. LUT: rounding of the ROM words to
  Q2.16. CORDIC: the internal word length (floor shifts in Q2.22, the rounded
  start value X0 and gain), then rounding to Q2.16. Rotator: the gain left by
  the rounded X0, the rounding of the scaled inputs and the floor shifts, all
  on its Q3.22 word (its result before the final rounding minus the exact
  rotation by its effective angle).
- **output**: rounding once to Q2.14 (the exact product sum, or the rotator's
  Q3.22 result); at most half an output LSB, {E_OUT:.4e} p.u.

The phase and word terms are computed from the integer model and the
constants; the output term is the measured RTL output minus that computed
value. The three terms are differences of consecutive references, so they add
up to the measured error by construction. Two views, from
`error_decomposition.csv` (RMS values are in the file). First, each term's own
peak over the sweep against the measured peak; the peaks fall on different
inputs, so the percentages need not add up to 100. A term "dominates" when its
peak is at least twice every other term's; otherwise the comparable ones are
listed:

{peaks}

Second, the split of the error at the worst-case axis input itself, where the
signed terms add up to the measured error:

{split}

{figure(figures, 'decomposition', 'Peak of each error term against precision')}

{figure(figures, 'phase', 'Error against phase, one configuration per family')}
"""


def campaign_use(costs: list[dict]) -> str:
    """Which synthesis campaign each cost point comes from, from ``cost_accuracy.csv``."""
    used: dict[str, list[str]] = {}
    for r in costs:
        if r.get("area_total_cell_um2"):
            used.setdefault(r["synth_campaign"], []).append(r["config"])
    if not used:
        return "no run of the measured RTL is used"
    return " and ".join(
        f"campaign `{c}` for {len(names)} configuration{'s' if len(names) > 1 else ''}"
        + (f" ({listing(names)})" if len(names) <= 4 else "")
        for c, names in sorted(used.items(), key=lambda kv: -len(kv[1])))


def not_run_text(costs: list[dict]) -> str:
    missing = [r["config"] for r in costs if r.get("timing_met") == NO_COMMON_RUN]
    if not missing:
        return ""
    return (f"{len(missing)} UNROLL rows ({listing(missing)}) were synthesised only at longer "
            "periods and have no cost point. ")


def section_cost(lowest: list[dict], costs: list[dict], figures: dict[str, str | None],
                 target: str, provenance: dict | None = None) -> str:
    best = table(lowest, [
        ("Family", col("family")), ("Lowest-area qualifying", col("cheapest_qualifying")),
        ("Area (um^2)", col("area_total_cell_um2")),
        ("vs cheapest family (%)", col("area_vs_cheapest_family_pct")),
        ("Measured peak (p.u.)", num("measured_peak_pu")),
        ("Latency, contract (cycles)", col("latency_contract")),
        ("II, contract (cycles)", col("ii_contract")), ("Runner-up", col("runner_up")),
        ("Runner-up area (um^2)", col("runner_up_area_um2")),
        ("Margin (um^2)", col("margin_to_runner_up_um2")), ("Margin (%)", col("margin_to_runner_up_pct")),
        ("Area tie, results/synth (%)", col("synth_area_tie_pct")),
        ("Margin > area tie", col("margin_exceeds_synth_area_tie")),
        ("Datapath spread (um^2)", col("datapath_spread_um2")),
        ("Margin > datapath spread", col("margin_exceeds_datapath_spread")),
        ("Family slope (um^2 per ROM interval or iteration)", lambda r: (f"{r['family_slope_um2_per_unit']} +/- "
                                                    f"{r['family_slope_stderr_um2']}"
                                                    if r.get("family_slope_um2_per_unit") else "")),
        ("Family R^2", col("family_fit_r2")), ("Slope p", col("family_slope_p_value")),
        ("Area tracks precision", col("family_area_tracks_precision")),
        ("Cheapest resolved", col("cheapest_resolved"))])
    every = table(sorted(costs, key=lambda r: (Config.from_name(r["config"]).arch_code,
                                               precision(Config.from_name(r["config"])),
                                               Config.from_name(r["config"]).unroll)), [
        ("Config", bold_if_default), ("Measured peak (p.u.)", num("measured_peak_pu")),
        ("Accuracy of", lambda r: r.get("accuracy_from") or "itself"),
        ("Meets target", col("meets_target")), ("Timing met", col("timing_met")),
        ("Qualifies", col("qualifies")), ("Total area (um^2)", col("area_total_cell_um2")),
        ("Trig engine (um^2)", col("area_trig_engine_um2")), ("Sine ROMs (um^2)", col("area_rom_um2")),
        ("Datapath (um^2)", col("area_datapath_um2")), ("Rotator (um^2)", col("area_rotator_um2")),
        ("Flip-flops", col("ff_count")),
        ("Latency, contract", col("latency_contract")), ("Latency, observed", col("latency_observed")),
        ("II, contract", col("ii_contract")), ("Accept interval, observed", col("accept_interval_observed")),
        ("Synthesis", lambda r: (f"{r['synth_campaign']}: {r.get('synth_rtl', '')}"
                                 if r.get("synth_campaign") else r.get("synth_rtl", "")))])
    first = next((r for r in costs if r.get("dc_version")), costs[0])
    tie = (provenance or {}).get("area_tie") or {}
    tie_text = (f"{tie['threshold_pct']:.1f} %, the spread of its row "
                f"\"{tie['set']}\", {tie['min_config']} to {tie['max_config']}" if tie
                else "not available, so the rotator families are not resolved")
    tool = (f"by Design Compiler {first['dc_version']} (`compile_ultra`) with library "
            f"{first['library']}" if first.get("dc_version") else "by `syn/dc_synth.tcl`")
    return f"""## Lowest-cost qualifying point per family

Conditions of the comparison: cost is the total cell area in
`results/synth/synth_summary.csv` at the common clock period of
`campaigns.csv` ({first['common_period_ns'] or 'none recorded'} ns): {campaign_use(costs)},
the run at that same period. {not_run_text(costs)}In every run used, the whole `park_core`, registers and
alignment buffering included, is synthesised {tool}, with the same script and
constraints; post-synthesis, no layout (see `results/synth/README.md`). In a
rotator, the input scaling between the x/y pins and the first register can set
the clock (docs/DESIGN.md 9.2); "timing met" here is the whole core at the
common period, input paths included. Accuracy is the
measured peak over all tested norm <= 1 vectors against the same {target} p.u.
target for every family, at the same input scale (vectors of norm <= 1) and the
same Q2.14 output word; an UNROLL row takes the measured peak of its UNROLL = 1
row, whose outputs it reproduces (previous section). A configuration
qualifies when it meets the target, its synthesis met timing, and that
synthesis is of the measured RTL.

{section_provenance(provenance)}

Is the cheapest point really cheaper than the next one? Evidence from the
same synthesis results:

- the **area tie** of `results/synth`: the largest relative area difference
  between runs that the architecture says should be equal, below which the
  synthesis track reports a tie (`variation.csv`, `threshold_pct`, read when
  this report runs; {tie_text}). It applies to every family;
- for a family with the multiplier datapath, the **datapath spread**: max -
  min of the datapath area over the UNROLL = 1 configurations that have one,
  whose RTL is identical in all of them, so the spread is what synthesis alone
  varies near the timing limit. The rotators have no datapath, so it does not
  apply to them ("n/a");
- the **family trend**: a least-squares line of total area against the
  precision number of the name (ROM intervals, iterations) over every
  synthesised UNROLL = 1 member of the family. When the slope is not
  significantly different from zero (two-sided p >= 0.05), the family's area
  does not measurably depend on precision.

"Cheapest resolved" requires a margin above the area tie (and, with a
datapath, above the datapath spread) *and* an area that tracks precision. From
`lowest_cost_qualifying.csv`:

{best if any(r.get("cheapest_qualifying") for r in lowest) else "No family has a qualifying configuration with a synthesis of the measured RTL (see the provenance above and the table below)."}

All configurations, from `cost_accuracy.csv`:

{every}

{figure(figures, 'cost', 'Cell area against measured peak error')}
"""


def section_rotator_bounds(bounds: list[dict], predictions: list[dict]) -> str:
    if not bounds:
        return ""
    terms = table(bounds, [
        ("N", col("n_iter")), ("m_N (units)", col("m_n_units")),
        ("ATAN[N-1] (units)", col("atan_last_units")),
        ("max abs(z_N), enumerated (units)", col("residual_enumerated_units")),
        ("eps_max (rad), R2", num("eps_max_rad")), ("eps*_N enumerated (rad)", num("eps_star_rad")),
        ("Sum of ATAN errors (rad)", num("atan_table_error_rad")),
        ("abs(G_N - 1), R3", num("gain_error")), ("Scaling rounding (p.u.), R3", num("scaling_rounding_pu")),
        ("E_dp (p.u.), R4", num("shift_error_pu")), ("UB (p.u.), R5", num("rotator_ub_pu")),
        ("LB, axis sweep (p.u.), R6", num("rotator_lb_axis_pu")),
        ("CORDIC UB, related_work 3.2 (p.u.)", num("cordic_ub_pu")),
        ("CORDIC UB - rotator UB (p.u.)", num("ub_difference_cordic_minus_rotator_pu"))])
    rows = by_precision([r for r in predictions if r["engine"] == "rotator"])
    measured = table(rows, [
        ("Config", bold_if_default), ("Predicted LB, axis (p.u.)", num("predicted_lb_axis_pu")),
        ("Measured peak, axis (p.u.)", num("measured_peak_axis_pu")),
        ("Measured peak, all tested (p.u.)", num("measured_peak_combined_pu")),
        ("Computed bound (p.u.)", num("computed_bound_pu")),
        ("Predicted UB (p.u.)", num("predicted_ub_pu")),
        ("Axis peak in [LB, UB]", col("axis_peak_within_lb_ub")),
        ("Position in [LB, UB]", col("axis_position_in_window")),
        ("Peak, all tested / UB", col("combined_peak_over_ub")),
        ("Verdicts agree", col("verdict_agrees"))])
    halving = listing([str(i) for i in atan_halving_violations()])
    first = bounds[0]
    tightness = ""
    if rows:
        ratio = {r["config"]: float(r["combined_peak_over_ub"]) for r in rows}
        low, high = min(ratio, key=ratio.get), max(ratio, key=ratio.get)
        fixed = {r["n_iter"]: sum(float(r[k]) for k in ("gain_error", "scaling_rounding_pu",
                                                         "shift_error_pu", "output_rounding_pu"))
                 / float(r["rotator_ub_pu"]) for r in bounds}
        angle = {r["n_iter"]: float(r["eps_star_rad"]) / float(r["eps_max_rad"]) for r in bounds}
        tightness = (
            f"Tightness: the peak over all tested vectors is {100 * ratio[low]:.1f} % of UB for "
            f"{low} and {100 * ratio[high]:.1f} % for {high}. The angle term is nearly reached: "
            f"the enumerated eps*_N is {span([100 * a for a in angle.values()], '.1f')} % of "
            f"eps_max. What UB loses is the rounding terms R3 to R5, which it adds at their "
            f"worst at once; they are {100 * min(fixed.values()):.1f} % of UB at "
            f"N = {min(fixed, key=fixed.get)} and {100 * max(fixed.values()):.1f} % at "
            f"N = {max(fixed, key=fixed.get)}.")
    return f"""## Rotator bounds (derivation, docs/DESIGN.md 9.2)

The rotators turn the input vector itself. The derivation follows
`docs/related_work.md` 3.2 step by step; the numbers are computed by
`accuracy_bounds.rotator_terms` from the design constants
(`rotator_bounds.csv`) and are predictions, not measurements. Notation: N
micro-rotations on the Q3.22 word (LSB 2^-22); u = 2 pi / 2^24 rad, one unit of
the residual phase; v = (x, y) / 2^14 the decoded input, norm(v) <= 1; the exact
result is R(phi) v with phi = theta (inverse) or -theta (forward); phi_eff is
the angle the core actually turns the vector by (the quarter turns of R1 plus
the micro-rotations of R2).

- **R1, angle reduction.** phi is formed exactly on the 16-bit code (forward:
  its two's-complement negation). Its quadrant field becomes an exact quarter
  turn of the scaled inputs (negation in 25 bits), its 14-bit residue the start
  residual z0 = phi[13:0] 2^8 in [0, pi/2): the same 2^14 residues as the
  coefficient CORDIC, so its convergence argument (3.2 step 1) holds unchanged.
- **R2, residual angle.** The vector turns by sum d_i atan(2^-i) while z books
  sum d_i ATAN[i] u, so (3.2 steps 2, 3) abs(eps) <= eps_max = m_N u + sum
  abs(ATAN[i] u - atan(2^-i)), with m_N = max_i (ATAN[i] - sum_(j>i) ATAN[j]).
  The textbook abs(z_N) <= ATAN[N-1] assumes every entry is at most the sum
  of the later ones plus the last, which a table that halves at each step
  satisfies; the rounded table does not halve strictly (ATAN[i-1] >
  2 ATAN[i] at i = {halving}), and at N = 16 m_N exceeds ATAN[15] (table).
  Enumerating all 2^14 start residues (z does not depend on the vector) gives
  the residual the table actually leaves, max abs(z_N); it never exceeds
  ATAN[N-1] here (`tests/test_models.py`,
  `test_rotator_residual_phase_converges`). UB uses m_N, LB the enumerated
  maximum eps*_N of abs(eps).
- **R3, gain and input scaling.** x X0[N] and y X0[N] are exact products,
  each rounded once to Q3.22: the scaled input is v X0 2^-22 + delta with
  abs(delta_k) <= 2^-23. In exact arithmetic N micro-rotations multiply by
  K_N R(phi_eff), so the word the post stage rounds is
  G_N R(phi_eff) v + K_N R(phi_eff) delta + e_dp, with G_N = K_N X0[N] 2^-22:
  abs(G_N - 1) <= K_N 2^-23, and the scaling rounding adds at most
  K_N sqrt(2) 2^-23 ({short(first['scaling_rounding_pu'])} p.u. at N = {first['n_iter']}).
- **R4, shift truncation.** Step 0 shifts by 0 and is exact. In step i >= 1
  each floor shift errs by less than one LSB, a vector error below
  sqrt(2) 2^-22, and step j > i grows it by at most sqrt(1 + 2^-2j):
  e_dp <= E_dp = sum_(i=1..N-1) sqrt(2) 2^-22 K_N / K_(i+1). This term grows
  with N; it is the CORDIC's E_dp on the rotator word (same LSB, same steps).
- **R5, output and UB.** The operator norm of G R(phi_eff) - R(phi) is
  abs(G e^(i eps) - 1) <= 2 sin(abs(eps)/2) + abs(G_N - 1). One rounding to
  Q2.14 adds at most 2^-15 per component, and for norm(v) <= 1 no output
  saturates. Per component, **UB = 2 sin(eps_max/2) + abs(G_N - 1) +
  K_N sqrt(2) 2^-23 + E_dp + 2^-15**.
- **R6, LB for the unit-axis sweep** (3.2 step 9): at the residue of eps*_N
  the vector error is at least
  2 sin(eps*_N/2) - abs(G_N - 1) - K_N sqrt(2) 2^-23 - E_dp,
  its larger component at least that over sqrt(2), and the output rounding
  takes at most 2^-15 off it.

Every term but one is the coefficient CORDIC's: where the CORDIC rounds its
coefficient vector to Q2.16 (sqrt(2) 2^-17 = {E_COEF:.4e} p.u.), the rotator
rounds the scaled inputs at 22 fractional bits. Its UB is therefore lower by
the difference of those two terms at every N (last column).

{terms}

Prediction against measurement for every rotator row (from
`prediction_check.csv`; "position" is 0 at LB and 1 at UB):

{measured}

{tightness}
"""


def section_rotator_vs_cordic(comparison: list[dict]) -> str:
    if not comparison:
        return ""
    per_set = table(comparison, [
        ("N", col("n_iter")), ("CORDIC", col("cordic_configs")), ("Rotator", col("rotator_configs")),
        ("Same stimulus", col("stimulus_identical")),
        ("Peak, axis sweep, CORDIC / rotator (p.u.)",
         lambda r: f"{short(r['cordic_axis_peak_pu'])} / {short(r['rotator_axis_peak_pu'])}"),
        ("Peak, unit disk, CORDIC / rotator (p.u.)",
         lambda r: f"{short(r.get('cordic_disk_peak_pu', ''))} / "
                   f"{short(r.get('rotator_disk_peak_pu', ''))}"),
        ("Peak, both aimed sets, CORDIC / rotator (p.u.)",
         lambda r: f"{short(r.get('cordic_aimed_peak_pu', ''))} / "
                   f"{short(r.get('rotator_aimed_peak_pu', ''))}"),
        ("CORDIC - rotator, axis / disk / aimed (half output LSB)",
         lambda r: " / ".join(r.get(f"difference_{k}_half_output_lsb", "")
                              for k in ("axis", "disk", "aimed"))),
        ("Lower, axis / disk / aimed / all",
         lambda r: " / ".join(r.get(f"lower_on_{k}", "") for k in
                              ("axis_sweep", "unit_disk", "aimed", "combined")))])
    body = table(comparison, [
        ("N", col("n_iter")),
        ("CORDIC peak, all tested (p.u.)", num("cordic_peak_pu")),
        ("Rotator peak, all tested (p.u.)", num("rotator_peak_pu")),
        ("CORDIC - rotator (p.u.)", num("difference_cordic_minus_rotator_pu")),
        ("CORDIC - rotator (half output LSB)", col("difference_half_output_lsb")),
        ("More accurate", col("more_accurate")),
        ("Phase term peak, CORDIC / rotator (p.u.)",
         lambda r: f"{short(r['cordic_phase_term_peak_pu'])} / {short(r['rotator_phase_term_peak_pu'])}"),
        ("Word term peak, CORDIC / rotator (p.u.)",
         lambda r: f"{short(r['cordic_word_term_peak_pu'])} / {short(r['rotator_word_term_peak_pu'])}"),
        ("Axis sweep identical to RTL CORDIC (%)", col("axis_identical_to_cordic_rtl_pct")),
        ("Axis sweep identical to CORDIC without Q2.16 rounding (%, model)",
         col("model_axis_identical_to_cordic_unrounded_pct"))])
    return f"""## Rotator against the multiplier CORDIC at equal N

Both arithmetic families run the same recurrence with the same constants on a
word with 22 fractional bits. The coefficient CORDIC rotates the unit vector
(X0[N], 0), rounds the result to the Q2.16 coefficients, and the datapath
multiplies the input by them and rounds the product sum once to Q2.14. The
rotator scales the input by X0[N], rounding at 22 fractional bits, rotates it
and rounds once to Q2.14.

**Same stimulus.** The aimed set of a configuration is built for its own
arithmetic, so the two families' aimed sets differ. To compare them on the
same vectors, each CORDIC and rotator configuration also ran the other
family's aimed set at equal N (`aimed_cross`); "Same stimulus" is "yes" when
the `stimulus_sha256` of the two cores' axis sweep, unit disk and union of all
their norm <= 1 sets are equal. The peaks are compared set by set (both aimed
sets together) and over all of them. A family is "more accurate" only when its
peak is lower or equal on every set and lower on at least one; when the order
changes from set to set, the result is a **tie**: the aimed sets steer at the
linear error term, and which core's final rounding then falls worse is not an
architectural difference. Peaks are measured (RTL, `accuracy_summary.csv`).
From `rotator_vs_cordic.csv`:

{per_set}

**Which term.** On a unit axis input the rotator's scaled start vector is
exactly the CORDIC's (X0[N], 0) up to a quarter turn, so on the axis sweep the
two differ only where the quarter turn and the angle negation of forward mode
change which floor shifts fall where, and by the CORDIC's rounding to Q2.16.
The last two columns separate those: the share of axis-sweep transactions
where the rotator's RTL outputs equal the CORDIC's RTL outputs, and where they
equal a CORDIC that keeps its coefficients at 22 fractional bits
(`accuracy_wordlength` with cf = 22: a model, not RTL). The term peaks are the
axis-sweep decomposition of `error_decomposition.csv` (computed from the
integer model, see "Diagnosis").

{body}
"""


def section_schedule(schedule: list[dict]) -> str:
    if not schedule:
        return ""
    rows = schedule_summary(schedule)
    body = table(rows, [
        ("Variant", col("variant")), ("Parameter", lambda r: f"{r['parameter']} = {r['value']}"),
        ("Reference", lambda r: f"{r['reference']} ({r['parameter']} = {r['reference_value']})"),
        ("Stimulus sets", col("sets")), ("Transactions", lambda r: f"{r['transactions']:,}"),
        ("Outputs compared", lambda r: f"{r['outputs_compared']:,}"),
        ("Outputs differing", col("outputs_differing")), ("Identical", col("identical")),
        ("Latency, observed / contract", lambda r: f"{r['latency_observed']} / {r['latency_contract']}"),
        ("Accept interval, observed / contract (II)",
         lambda r: f"{r['accept_interval_observed']} / {r['ii_contract']}"),
        ("Cycles as contract", col("cycles_as_contract")),
        ("RTL vs oracle mismatches", col("rtl_vs_oracle_mismatches"))])
    return f"""## UNROLL and HOLD_COEF change no value

`UNROLL` (micro-rotations per clock, docs/DESIGN.md 9.1) and `HOLD_COEF`
(whether the register after a folded core's rotation loads only with a
result, 3.5 and 9.2) are meant to change the schedule or the switching, never
an output. Each variant below (manifest rows with UNROLL > 1, and folded
cores built with `+define+HOLD_COEF=0`) ran the four stimulus sets of
its reference (the same configuration at UNROLL = 1 and HOLD_COEF = 1: axis
sweep, unit disk, the reference's aimed set and the saturation set) on the
RTL; its output sequence was compared code for code with the reference's, and
each of its runs was also checked against the integer model by the
scoreboard. `schedule_equivalence.csv` has one row per set, with the SHA-256
of both output sequences. These variants have no error rows of their own; the
cost table gives an UNROLL row the accuracy of its reference.

{body}
"""


def contract_agreement(summary: list[dict], combined: dict[str, dict]) -> str:
    """Whether each contract point's model peak equals the RTL peak of the main table."""
    same, differ = [], []
    for row in summary:
        rtl = combined.get(row["config"])
        if rtl is None:
            continue
        equal = math.isclose(float(row["peak_combined_pu"]), float(rtl["peak_abs_err_pu"]),
                             rel_tol=1e-12)
        (same if equal else differ).append(f"{row['config']} ({row['parameter']})")
    if not same and not differ:
        return "The study's configurations have no RTL row in this directory to compare with."
    text = (f"At the contract point the model's peak equals the RTL peak of the main table for "
            f"{listing(same)}" if same else "")
    if differ:
        text += ("; it" if same else "At the contract point the model's peak") + \
            f" differs from the RTL peak for {listing(differ)}"
    return text + "."


FLOOR_RESIDUE = 0.1   # half output LSB: a floor further above phase + half LSB has another term


def held_word_text(row: dict, summary: list[dict], excess: float) -> str:
    """What makes a sweep's floor exceed its phase term plus half an output LSB: a
    word held at its contract value during the sweep, shown by that word's own sweep
    of the same configuration (its peak at the contract equals this floor, and it
    falls lower only with a wider word)."""
    if excess <= FLOOR_RESIDUE:
        return ""
    floor = float(row["floor_pu"])
    held = [s for s in summary if s["config"] == row["config"]
            and s["parameter"] != row["parameter"] and float(s["floor_pu"]) < floor]
    if not held:
        return (f" The remaining {excess:+.2f} half LSB is a term this study does not sweep for "
                f"{row['config']}.")
    parts = [f"{s['parameter']} = {s['contract_bits']} ({s['title']}), held at its contract "
             "value during this sweep: "
             f"its own sweep has its peak at {s['contract_bits']} bits equal to "
             f"{short(s['peak_combined_pu'])} ({(float(s['peak_combined_pu']) - floor) / E_OUT:+.2f}"
             f" half LSB from this floor) and comes down to {short(s['floor_pu'])} only with a "
             f"wider word" for s in held]
    return f" The remaining {excess:+.2f} half LSB is the rounding at " + "; ".join(parts) + "."


def section_wordlength(rows: list[dict], decomposition: list[dict],
                       figures: dict[str, str | None], combined: dict[str, dict]) -> str:
    if not rows:
        return ""
    series = wordlength_series(rows)
    summary = []
    for points in series:
        contract = next(r for r in points if r["is_contract"] == "yes")
        knee = next(r for r in points if r["is_knee"] == "yes")
        summary.append({**contract, "peak_at_knee": knee["peak_combined_pu"]})
    body = table(summary, [
        ("Swept", col("title")), ("Config", col("config")),
        ("Range (bits)", lambda r: span([int(x["bits"]) for x in rows
                                         if x["study"] == r["study"] and x["config"] == r["config"]], "d")),
        ("Floor (p.u.)", num("floor_pu")), ("Knee (bits)", col("knee_bits")),
        ("Peak at knee (p.u.)", num("peak_at_knee")), ("Contract (bits)", col("contract_bits")),
        ("Peak at contract (p.u.)", num("peak_combined_pu")),
        ("Contract above floor (half output LSB)", col("above_floor_half_lsb")),
        ("Contract bits beyond knee", col("contract_bits_beyond_knee")),
        ("Contract point = parkfx", col("matches_contract_model"))])
    decomp = {r["config"]: r for r in decomposition}
    sources = []
    for row in summary:
        d = decomp.get(row["config"])
        if not d or not d.get("phase_term_peak_pu"):
            continue
        floor, phase = float(row["floor_pu"]), float(d["phase_term_peak_pu"])
        excess = round((floor - phase - E_OUT) / E_OUT, 2) + 0.0
        sources.append(
            f"- {row['config']}, {row['title']}: floor {short(row['floor_pu'])} p.u.; the phase "
            f"term ({term_labels(Config.from_name(row['config']))['phase']}) alone peaks at "
            f"{short(d['phase_term_peak_pu'])} (axis sweep at the contract, "
            f"`error_decomposition.csv`), and that plus half an output LSB is "
            f"{short(str(phase + E_OUT))}, {excess:+.2f} "
            f"half LSB from the floor.{held_word_text(row, summary, excess)} Knee "
            f"{row['knee_bits']} bits; the contract's {row['contract_bits']} bits "
            f"lie {row['contract_bits_beyond_knee']} beyond it and "
            f"{float(row['above_floor_half_lsb']):.2f} half LSB above the floor.")
    return f"""## Word length against error (model study, not RTL)

The contract fixes the coefficient word at Q2.16, the CORDIC's internal word
at Q2.22 and the rotator's word at Q3.22. `experiments/accuracy_wordlength.py`
holds a parameterised copy of the integer arithmetic in which each of the
three fraction-bit counts is free; at the contract's values it reproduces
`parkfx.park_int_vec` (the model the RTL matches bit for bit) code for code on
every stimulus set of the study, which the study checks before it writes a
row. One count is swept at a time, the others at the contract's value, at
N = 14 and 256 ROM intervals; each point's peak is taken, on the model, over
the axis sweep, the unit-disk vectors and an aimed set built for that point's
own arithmetic. The **floor** is the smallest peak of a sweep; the **knee** is
the first word length from which every peak is within 2^-15 p.u. (half an
output LSB) of the floor. {contract_agreement(summary, combined)} Below the knee the error grows quickly: the
coefficient rounding (2^-(cf+1) per coefficient), or the floor shifts and
input rounding at 2^-xf, 2^-rf per step, overtake the angle error. Above it,
the floor is what the swept word length cannot remove: the phase term (the
LUT's phase truncation to the 256-interval grid; for N = 14 the residual angle
of the micro-rotations), the final rounding to Q2.14, and the rounding of any
word held at its contract value during the sweep. Per sweep, the floor
against the phase term plus half an output LSB, and what makes up the rest
when it is more than {FLOOR_RESIDUE:g} half LSB:

{chr(10).join(sources)}

From `word_length_sweep.csv`:

{body}

{figure(figures, 'wordlength', 'Peak error against word length, model study')}
"""


def section_provenance(provenance: dict | None) -> str:
    if not provenance:
        return ""
    files = table([{"file": k, "sha256": v} for k, v in provenance["files_sha256"].items()],
                  [("File read", lambda r: f"`{provenance['directory']}/{r['file']}`"),
                   ("SHA-256", col("sha256"))])
    campaigns = table([{"campaign": k, **v} for k, v in provenance["campaigns"].items()], [
        ("Campaign", col("campaign")), ("RTL = measured RTL", col("rtl_matches_measured")),
        ("RTL = checkout", col("rtl_matches_checkout")),
        ("Files differing from the measured RTL",
         lambda r: ", ".join(f"`{f}`" for f in r["files_differing_from_measured"]) or "none")])
    repeats = provenance.get("repeated_runs", {})
    same = [k for k, v in repeats.items() if v["same_result"] == "yes"]
    pairs = sorted({(v["used"], v["not_used"]) for v in repeats.values()})
    names = sorted(repeats, key=lambda n: (Config.from_name(n).arch_code,
                                           precision(Config.from_name(n))))
    repeated = (f" {len(repeats)} configurations ({listing(names)}) were synthesised at "
                "the common clock in two campaigns; "
                + "; ".join(f"the run of `{a}` is used, not that of `{b}`" for a, b in pairs)
                + ", and the two runs give the same total area, flip-flop count, worst "
                f"slack and timing verdict in {len(same)} of {len(repeats)} "
                "(`repeated_runs`)." if repeats else "")
    return f"""Provenance of the synthesis numbers (`synth_inputs.json`): the files read
when this report was generated, and whether each synthesis campaign used for
cost describes the RTL that the accuracy run measured (`run_record.json`)
and the RTL of the checkout. Areas are used only from a campaign of the
measured RTL. The RTL the accuracy run measured equals the checkout:
**{provenance['measured_rtl_matches_checkout']}**.{repeated}

{files}

{campaigns}
"""


def section_saturation(saturation: list[dict]) -> str:
    body = table(by_precision(saturation), [
        ("Config", bold_if_default), ("Transactions", col("transactions")),
        ("Input norm (p.u.)", lambda r: f"{r['min_input_norm_pu']} .. {r['max_input_norm_pu']}"),
        ("Clipped components", col("clipped_components")),
        ("Clipped, exact value out of range", col("clipped_and_required")),
        ("Clipped, exact value in range", col("clipped_not_required")),
        ("Not clipped, exact value out of range", col("required_not_clipped")),
        ("Peak clip depth (p.u.)", num("peak_clip_depth_pu")),
        ("Peak error, unclipped (p.u.)", num("peak_abs_err_unclipped_pu")),
        ("Unclipped above norm x E_c + 2^-15", col("unclipped_over_norm_scaled_ub")),
        ("Peak error vs ideal saturation (p.u.)", num("peak_abs_err_vs_ideal_saturation_pu")),
        ("RTL vs oracle mismatches", col("rtl_vs_oracle_mismatches"))])
    return f"""## Directed saturation set (reported apart)

Vectors of norm > 1 cannot be compared with the norm <= 1 target: their exact
result may lie outside the output range [-2, 2 - 2^-14]. Their clipping is
reported here and kept out of the main table. A component counts as clipped
when the integer oracle saturated it (the RTL matched the oracle bit for bit);
its exact value is "out of range" when the correctly rounded exact result does
not fit 16 bits. "Clip depth" is |exact - RTL| of a clipped component (2*sqrt(2) - 2
= 0.8285 p.u. for a corner vector on a diagonal). Unclipped components are
checked against the UB of the engine scaled by the input norm, norm x E_c +
2^-15, where E_c = UB - 2^-15 bounds the coefficient-vector error. From
`saturation_summary.csv`:

{body}
"""


def section_files(record: dict) -> str:
    versions = ", ".join(f"{k} {v}" for k, v in record["packages"].items())
    return f"""## Reproducing

```
source env.sh
python -m experiments.accuracy run          # RTL simulation of every configuration (VCS)
python -m experiments.accuracy wordlength   # no simulator: the word-length model study
python -m experiments.accuracy report       # no simulator: bounds, diagnosis, cost join, figures, README
```

`make accuracy` runs all three, `make accuracy-report` the last two (after
results/synth changes); `python -m experiments.accuracy` runs all three; `--configs lut256 fold8 ...`
selects configurations (default: every row of `params/manifest.json`, so new
configurations run unchanged) and `--out DIR` writes elsewhere. The run that
produced these files: `{record['command']}`; {record['simulator']}, Python
{record['python']}, {versions}. `run_record.json` holds the exact compile
command of every configuration, the run command, parameter sets, seeds,
stimulus definitions, SHA-256 of every RTL source and the scoreboard result of
every run.

| File | Contents |
|---|---|
| `accuracy_summary.csv` | measured peak, RMSE, worst-case input, verdict, clipping and scoreboard counts per configuration and set (`axis_sweep`, `unit_disk`, `aimed`, `aimed_cross` where run, `combined`), with the SHA-256 of each set's vectors |
| `saturation_summary.csv` | the directed norm > 1 set: clipping and error, per configuration |
| `axis_sweep_rtl.npz` | RTL output codes of the whole axis sweep, every configuration (`numpy.load`; arrays (transaction, u/v, phase code), delta-coded along phase: `numpy.cumsum(a, axis=-1)`) |
| `schedule_equivalence.csv` | UNROLL and HOLD_COEF variants against their reference, per stimulus set: outputs compared and differing, SHA-256 of both output sequences, scoreboard counts |
| `prediction_check.csv` | predicted [LB, UB], the computed bound and the tightness of UB against measured peaks |
| `rotator_bounds.csv` | every term of the rotator derivation (computed), beside the coefficient CORDIC's UB |
| `rotator_vs_cordic.csv` | rotator against coefficient CORDIC at equal N on identical stimulus: measured peaks per set and over all, which is lower where, term peaks, axis-sweep agreement |
| `error_decomposition.csv` | phase, word and output terms: peak and RMS over the axis sweep, and their split at its worst-case input |
| `word_length_sweep.csv` | the word-length model study (not RTL): peaks per word length, floor, knee, contract point |
| `cost_accuracy.csv`, `lowest_cost_qualifying.csv` | the join with the synthesis results |
| `synth_inputs.json` | the synthesis files read (SHA-256), the RTL check of each campaign, repeated runs, and the area rows and tie threshold taken from `variation.csv` |
| `run_record.json` | tools, commands, parameters, seeds, source hashes, scoreboard |
| `*.png` | figures, drawn from the files above |
"""


def write(out: Path, record: dict, target: float, summary: list[dict], saturation: list[dict],
          predictions: list[dict], decomposition: list[dict], costs: list[dict],
          lowest: list[dict], figures: dict[str, str | None], axis: list, *,
          schedule: list[dict] = (), bounds: list[dict] = (), comparison: list[dict] = (),
          wordlength: list[dict] = (), provenance: dict | None = None) -> None:
    combined = [r for r in summary if r["stimulus_set"] == "combined"]
    by_set: dict[str, dict[str, dict]] = {}
    for r in summary:
        by_set.setdefault(r["config"], {})[r["stimulus_set"]] = r
    goal = f"{target:g}"
    same_as = twins(summary, axis)
    findings = (finding_transactions(record) + finding_verdicts(combined, goal)
                + finding_coverage(predictions) + finding_prediction(predictions)
                + finding_tightness(predictions) + finding_lb_edge(predictions)
                + finding_identical(same_as) + finding_rotator_vs_cordic(list(comparison))
                + finding_schedule(list(schedule)) + finding_dominant(decomposition, same_as)
                + finding_wordlength(list(wordlength)) + finding_synth(provenance)
                + finding_cost(lowest, goal, costs) + finding_clipping(combined, saturation))
    text = "\n".join([
        "# Accuracy and precision of park_core",
        "",
        "SPEC.md section 3, \"Accuracy and precision\". Generated by "
        "`python -m experiments.accuracy report` from the files in this directory; do not edit.",
        "",
        "## Findings",
        "",
        *(f"- {f}" for f in findings),
        "",
        section_method(record, goal),
        section_main(combined, by_set),
        section_prediction(predictions, decomposition, figures),
        section_rotator_bounds(list(bounds), predictions),
        section_rotator_vs_cordic(list(comparison)),
        section_diagnosis(decomposition, figures),
        section_schedule(list(schedule)),
        section_wordlength(list(wordlength), decomposition, figures,
                           {r["config"]: r for r in combined}),
        section_cost(lowest, costs, figures, goal, provenance),
        section_saturation(saturation),
        section_files(record),
    ])
    (out / "README.md").write_text(text.rstrip() + "\n")
