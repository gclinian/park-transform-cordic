"""results/accuracy/README.md, generated from the result files.

Every number in the README is copied from a CSV or JSON file of the same
directory (or the axis-sweep archive) by this module; the findings are
sentences built from those values, and each states only what the code checks.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

import numpy as np

from parkfx import Config

from experiments.accuracy_bounds import E_OUT, engine_of
from experiments.accuracy_metrics import TIE_TOLERANCE, precision
from experiments.accuracy_stimulus import ONE

Column = tuple[str, Callable[[dict], object]]
MODE = {"0": "fwd", "1": "inv"}
SET_TITLES = {"axis_sweep": "axis sweep", "unit_disk": "unit disk", "aimed": "aimed"}
PRECISION_UNIT = {"lut": "ROM interval", "cordic": "iteration"}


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


def finding_coverage(predictions: list[dict]) -> list[str]:
    """How much the aimed set adds, and whether the pass verdicts cover untested inputs."""
    def peak(r: dict, key: str) -> float:
        return float(r[f"measured_peak_{key}_pu"])
    gain = {r["config"]: peak(r, "aimed") / max(peak(r, "axis"), peak(r, "disk")) - 1
            for r in predictions}
    raised = [name for name, g in gain.items() if g > 0]
    gap = {r["config"]: (float(r["computed_bound_pu"]) - peak(r, "combined")) / E_OUT
           for r in predictions}
    text = (f"The aimed vectors find a larger error than the axis sweep and the unit disk in "
            f"{len(raised)} of {len(predictions)} configurations"
            + (f", by up to {100 * max(gain.values()):.1f} % ({max(gain, key=gain.get)})"
               if raised else "")
            + ". The peak over the tested vectors lies within "
            f"{max(gap.values()):.2f} half output LSB ({max(gap, key=gap.get)}) below the "
            "computed bound max |coefficient error| + 2^-15, which no input of norm <= 1 can "
            "exceed")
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


def _unresolved(r: dict) -> str:
    """Why the cheapest point of a family is not resolved from its runner-up."""
    base = (f"{r['cheapest_qualifying']} is the cheapest by single-run area only: "
            f"{float(r['margin_to_runner_up_um2']):,.0f} um^2 ({r['margin_to_runner_up_pct']} %) "
            f"below {r['runner_up']}, while synthesis alone spreads the identical datapath by "
            f"{float(r['datapath_spread_um2']):,.0f} um^2")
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


def _no_cost_point(r: dict) -> str:
    members = [*r["qualifying_by_area"].split(), *r["non_qualifying"].split()]
    missing = r["not_synthesised"].split()
    if members and set(missing) == set(members):
        return (f"{r['family']}: not synthesised (no row in campaign `common` of "
                "`results/synth`), so it has no cost point.")
    text = f"{r['family']}: no synthesised configuration meets the target with timing met"
    return text + (f"; not synthesised: {listing(missing)}." if missing else ".")


def finding_cost(lowest: list[dict], target: str) -> list[str]:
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
                   f"{best[0]['common_period_ns']} ns clock: " + "; ".join(parts) + ".")
    for r in lowest:
        if r.get("cheapest_resolved") == "no":
            out.append(_unresolved(r))
        if not r.get("cheapest_qualifying"):
            out.append(_no_cost_point(r))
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


# --------------------------------------------------------------------------
# Sections
# --------------------------------------------------------------------------

def section_method(record: dict, target: str) -> str:
    sets = record["stimulus_sets"]
    runs = record["scoreboard"]
    transactions = sum(r["transactions"] for r in runs)
    mismatches = sum(r["mismatches"] for r in runs)
    latency = sum(r["latency_errors"] for r in runs)
    return f"""## What was measured, and how

**Measured:** the output codes of the `park_core` RTL, simulated with
{record['simulator']} through `rtlsim.run_stream` (one simulator run per
configuration and stimulus set, a request offered on every cycle). Every
output was checked bit for bit against the integer oracle by
`scoreboard.check_stream`: {transactions:,} transactions in {len(runs)} runs,
{mismatches} mismatches, {latency} latency errors (`run_record.json`). The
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
  applied to the union of the three norm <= 1 sets (`combined`): pass when its
  peak <= target.

| Stimulus set | Definition |
|---|---|
| `axis_sweep` | {sets['axis_sweep']} |
| `unit_disk` | {sets['unit_disk']}; seed `unit_disk` = {record['seeds']['unit_disk']} (`params/manifest.json`) |
| `aimed` | {sets['aimed']} |
| `combined` | the three sets above together: the vectors of norm <= 1 |
| `saturation` | {sets['saturation']}; reported only in `saturation_summary.csv`, never in the main table |

The aimed set exists because the error of an output is (x, y) . d + r, with d
that output's row of the coefficient error and |r| <= 2^-15 the single output
rounding: it peaks for an input along d, which the axis sweep and random
vectors rarely hit. The same algebra gives the **computed bound**
max over theta of |(dc, ds)| + 2^-15, which no input of norm <= 1 can exceed
(`experiments/accuracy_aimed.py`).

**Computed, not measured:** the predicted bounds and the computed bound
(`prediction_check.csv`), and the phase and word terms of the decomposition
(`error_decomposition.csv`), come from the design constants and the integer
model. **Taken from another experiment:** cell areas, from
`results/synth/synth_summary.csv`. Latency and II columns named `*_contract`
are the `parkfx.Config` contract values; `*_observed` are what the scoreboard
measured on these streams (a request on every cycle). Columns `ARCH`,
`LUT_BITS`, `N_ITER` are the compile defines; the precision define an
architecture ignores is left blank (`run_record.json` has every value passed).
"""


def section_main(combined: list[dict], by_set: dict[str, dict[str, dict]]) -> str:
    rows = by_precision(combined)

    def per_set(name: str, key: str) -> Callable[[dict], object]:
        return lambda r: short(by_set[r["config"]][name][key])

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
rows below are the `combined` set with the per-set values beside them). Every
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
        ("Computed bound (p.u.)", num("computed_bound_pu")),
        ("Verdict from computed bound", col("computed_bound_verdict"))])
    return f"""## Predicted against measured

`docs/related_work.md` section 3 derives, for each engine, an upper bound UB on
the peak error of any input of norm <= 1 and a lower bound LB on the peak of
the unit-axis sweep (sources in `docs/references.md`). `accuracy_bounds.py`
recomputes both from the stated formulas and the design constants; the
recomputed values equal the tables of related_work.md to their printed
digits (`tests/test_accuracy.py`). A peak "in [LB, UB]" is compared with a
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
- **word**: the finite coefficient word at that angle. LUT: rounding of the
  ROM words to Q2.16. CORDIC: the internal word length (floor shifts in
  Q2.22, the rounded start value X0 and gain), then rounding to Q2.16.
- **output**: rounding the exact product sum once to Q2.14; at most half an
  output LSB, {E_OUT:.4e} p.u.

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


def section_cost(lowest: list[dict], costs: list[dict], figures: dict[str, str | None],
                 target: str) -> str:
    best = table(lowest, [
        ("Family", col("family")), ("Lowest-area qualifying", col("cheapest_qualifying")),
        ("Area (um^2)", col("area_total_cell_um2")),
        ("vs cheapest family (%)", col("area_vs_cheapest_family_pct")),
        ("Measured peak (p.u.)", num("measured_peak_pu")),
        ("Latency, contract (cycles)", col("latency_contract")),
        ("II, contract (cycles)", col("ii_contract")), ("Runner-up", col("runner_up")),
        ("Runner-up area (um^2)", col("runner_up_area_um2")),
        ("Margin (um^2)", col("margin_to_runner_up_um2")), ("Margin (%)", col("margin_to_runner_up_pct")),
        ("Datapath spread (um^2)", col("datapath_spread_um2")),
        ("Margin > spread", col("margin_exceeds_datapath_spread")),
        ("Family slope (um^2 per ROM interval or iteration)", lambda r: (f"{r['family_slope_um2_per_unit']} +/- "
                                                    f"{r['family_slope_stderr_um2']}"
                                                    if r.get("family_slope_um2_per_unit") else "")),
        ("Family R^2", col("family_fit_r2")), ("Slope p", col("family_slope_p_value")),
        ("Area tracks precision", col("family_area_tracks_precision")),
        ("Cheapest resolved", col("cheapest_resolved"))])
    every = table(by_precision(costs), [
        ("Config", bold_if_default), ("Measured peak (p.u.)", num("measured_peak_pu")),
        ("Meets target", col("meets_target")), ("Timing met", col("timing_met")),
        ("Qualifies", col("qualifies")), ("Total area (um^2)", col("area_total_cell_um2")),
        ("Trig engine (um^2)", col("area_trig_engine_um2")), ("Sine ROMs (um^2)", col("area_rom_um2")),
        ("Datapath (um^2)", col("area_datapath_um2")), ("Flip-flops", col("ff_count")),
        ("Latency, contract", col("latency_contract")), ("Latency, observed", col("latency_observed")),
        ("II, contract", col("ii_contract")), ("Accept interval, observed", col("accept_interval_observed"))])
    first = next((r for r in costs if r.get("dc_version")), costs[0])
    return f"""## Lowest-cost qualifying point per family

Conditions of the comparison: cost is the total cell area of
`results/synth/synth_summary.csv`, campaign `common`: the whole `park_core`,
registers and alignment buffering included, synthesised by Design Compiler
{first.get('dc_version', '')} (`compile_ultra`) with library {first.get('library', '')} and
identical constraints at one common clock period of {first['common_period_ns']} ns;
post-synthesis, no layout (see `results/synth/README.md`). Accuracy is the
measured peak over all tested norm <= 1 vectors against the same {target} p.u.
target for every family, at the same input scale (vectors of norm <= 1) and the
same Q2.14 output word. A configuration qualifies when it meets the target and
its synthesis met timing.

Is the cheapest point really cheaper than the next one? Two pieces of
evidence from the same campaign, both in um^2: the **datapath spread**
(max - min of the datapath area; its RTL is identical in every configuration,
so the spread is what synthesis alone varies near the timing limit), and the
**family trend**, a least-squares line of total area against the precision
number of the name (ROM intervals, iterations) over every synthesised member
of the family. When the slope is not significantly different from zero
(two-sided p >= 0.05), the family's area does not measurably depend on
precision. "Cheapest resolved" requires a margin above the spread *and* an
area that tracks precision. From `lowest_cost_qualifying.csv`:

{best}

All configurations, from `cost_accuracy.csv`:

{every}

{figure(figures, 'cost', 'Cell area against measured peak error')}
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
python -m experiments.accuracy run      # RTL simulation of every configuration (VCS)
python -m experiments.accuracy report   # no simulator: bounds, diagnosis, cost join, figures, README
```

`python -m experiments.accuracy` runs both; `--configs lut256 fold8 ...`
selects configurations (default: every row of `params/manifest.json`, so new
configurations run unchanged) and `--out DIR` writes elsewhere. The run that
produced these files: `{record['command']}`; {record['simulator']}, Python
{record['python']}, {versions}. `run_record.json` holds the exact compile
command of every configuration, the run command, parameter sets, seeds,
stimulus definitions, SHA-256 of every RTL source and the scoreboard result of
every run.

| File | Contents |
|---|---|
| `accuracy_summary.csv` | measured peak, RMSE, worst-case input, verdict, clipping and scoreboard counts per configuration and set (`axis_sweep`, `unit_disk`, `aimed`, `combined`) |
| `saturation_summary.csv` | the directed norm > 1 set: clipping and error, per configuration |
| `axis_sweep_rtl.npz` | RTL output codes of the whole axis sweep, every configuration (`numpy.load`; arrays (transaction, u/v, phase code), delta-coded along phase: `numpy.cumsum(a, axis=-1)`) |
| `prediction_check.csv` | predicted [LB, UB] and the computed bound against measured peaks |
| `error_decomposition.csv` | phase, word and output terms: peak and RMS over the axis sweep, and their split at its worst-case input |
| `cost_accuracy.csv`, `lowest_cost_qualifying.csv` | the join with the synthesis results |
| `run_record.json` | tools, commands, parameters, seeds, source hashes, scoreboard |
| `*.png` | figures, drawn from the files above |
"""


def write(out: Path, record: dict, target: float, summary: list[dict], saturation: list[dict],
          predictions: list[dict], decomposition: list[dict], costs: list[dict],
          lowest: list[dict], figures: dict[str, str | None], axis: list) -> None:
    combined = [r for r in summary if r["stimulus_set"] == "combined"]
    by_set: dict[str, dict[str, dict]] = {}
    for r in summary:
        by_set.setdefault(r["config"], {})[r["stimulus_set"]] = r
    goal = f"{target:g}"
    same_as = twins(summary, axis)
    findings = (finding_verdicts(combined, goal) + finding_coverage(predictions)
                + finding_prediction(predictions) + finding_lb_edge(predictions)
                + finding_identical(same_as) + finding_dominant(decomposition, same_as)
                + finding_cost(lowest, goal) + finding_clipping(combined, saturation))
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
        section_diagnosis(decomposition, figures),
        section_cost(lowest, costs, figures, goal),
        section_saturation(saturation),
        section_files(record),
    ])
    (out / "README.md").write_text(text.rstrip() + "\n")
