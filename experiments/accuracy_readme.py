"""results/accuracy/README.md, generated from the result files.

Every number in the README is copied from a CSV or JSON file of the same
directory by this module; the findings are sentences built from those values.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from parkfx import Config

from experiments.accuracy_bounds import E_OUT
from experiments.accuracy_stimulus import ONE

Column = tuple[str, Callable[[dict], object]]
MODE = {"0": "fwd", "1": "inv"}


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
    return lambda r: f"{100 * float(r[key]):.1f}" if r.get(key) else ""


def pu(code: str) -> str:
    """An output or input code with its p.u. value."""
    return f"{code} ({int(code) / ONE:+.5f})"


def bold_if_default(r: dict) -> str:
    return f"**{r['config']}**" if r["role"] == "default" else r["config"]


def worst_input(r: dict) -> str:
    return (f"{MODE[r['worst_mode']]}, theta {r['worst_theta_code']} ({float(r['worst_theta_deg']):.3f} deg), "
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
                                       int(r["config"][len(r["arch"]):])))


def listing(names: list[str]) -> str:
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


# --------------------------------------------------------------------------
# Findings
# --------------------------------------------------------------------------

def finding_verdicts(combined: list[dict], target: str) -> list[str]:
    out = []
    for family in families(combined):
        rows = by_precision([r for r in combined if r["arch"] == family])
        fail = [f"{r['config']} ({short(r['peak_abs_err_pu'])})" for r in rows
                if r["meets_target"] == "fail"]
        passing = [r for r in rows if r["meets_target"] == "pass"]
        text = f"**{family}**: "
        verb = "misses" if len(fail) == 1 else "miss"
        text += (f"{listing(fail)} {verb} the {target} p.u. target" if fail
                 else "no configuration fails")
        if passing:
            text += (f"; {listing([r['config'] for r in passing])} meet it "
                     f"(least precise passing: {passing[0]['config']}, peak "
                     f"{short(passing[0]['peak_abs_err_pu'])} p.u.)")
        else:
            text += "; no configuration meets it"
        out.append(text + ".")
    return out


def finding_prediction(predictions: list[dict]) -> list[str]:
    covered = [r for r in predictions if r.get("predicted_ub_pu")]
    outside = [r["config"] for r in covered if r["axis_peak_within_lb_ub"] != "yes"]
    above = [r["config"] for r in covered if r["disk_peak_at_most_ub"] != "yes"]
    disagree = [r["config"] for r in covered if r["verdict_agrees"] == "no"]
    uncovered = [r["config"] for r in predictions if not r.get("predicted_ub_pu")]
    text = (f"Every one of the {len(covered)} predicted configurations has its measured axis-sweep peak "
            "inside the predicted [LB, UB] and its unit-disk peak below UB" if not (outside or above)
            else f"Outside the predicted window: axis sweep {listing(outside) or 'none'}, unit disk "
                 f"{listing(above) or 'none'} (see 'Predicted against measured')")
    text += ("; every predicted pass/fail verdict agrees with the measured one" if not disagree
             else f"; predicted and measured verdicts disagree for {listing(disagree)}")
    if uncovered:
        text += f". No derivation covers {listing(uncovered)}"
    return [text + "."]


def share_range(rows: list[dict], term: str) -> str:
    shares = [100 * float(r[f"{term}_share_of_peak"]) for r in rows]
    low, high = min(shares), max(shares)
    return f"{low:.0f}" if f"{low:.0f}" == f"{high:.0f}" else f"{low:.0f} to {high:.0f}"


def twins(summary: list[dict]) -> dict[str, str]:
    """Family -> an earlier family whose errors are identical at every common precision."""
    keys = ("stimulus_set", "peak_abs_err_pu", "rmse_pu", "worst_theta_code", "worst_rtl_u_code",
            "worst_rtl_v_code")
    rows_of: dict[str, dict[int, list[tuple]]] = {}
    for r in summary:
        number = int(r["config"][len(r["arch"]):])
        rows_of.setdefault(r["arch"], {}).setdefault(number, []).append(tuple(r[k] for k in keys))
    found: dict[str, str] = {}
    archs = families(summary)
    for i, a in enumerate(archs):
        for b in archs[i + 1:]:
            common = set(rows_of[a]) & set(rows_of[b])
            if b not in found and common and all(rows_of[a][n] == rows_of[b][n] for n in common):
                found[b] = a
    return found


def finding_identical(summary: list[dict]) -> list[str]:
    return [f"{a} and {b} give identical peak, RMSE and worst-case input in every stimulus set "
            "at every common precision. Both matched the same integer model bit for bit on every "
            "transaction, so their outputs are bit-identical, as the contract requires."
            for b, a in twins(summary).items()]


def finding_dominant(decomposition: list[dict], same_as: dict[str, str]) -> list[str]:
    """Per family: which term leads, by how much, and the size of the word term."""
    out = []
    for family in families(decomposition):
        if family in same_as:
            out.append(f"**{family}** error source: the same as {same_as[family]}.")
            continue
        rows = by_precision([r for r in decomposition if r["arch"] == family])
        groups: dict[str, list[dict]] = {}
        for r in rows:
            groups.setdefault(r["dominant_term"], []).append(r)
        parts = []
        for terms, members in groups.items():
            names = listing([m["config"] for m in members])
            leaders = terms.split(" ~ ")
            if len(leaders) == 1:
                parts.append(f"{members[0]['dominant_term_label']} dominates in {names} "
                             f"({share_range(members, leaders[0])} % of the peak)")
            else:
                shares = ", ".join(f"{t} {share_range(members, t)} %" for t in leaders)
                parts.append(f"no single term dominates in {names}: "
                             f"{members[0]['dominant_term_label']} are comparable ({shares} of the peak)")
        word = max(100 * float(r["word_share_of_peak"]) for r in rows if r.get("word_share_of_peak"))
        out.append(f"**{family}** error source: {'; '.join(parts)}. The word term stays at or below "
                   f"{word:.1f} % of the peak.")
    return out


def finding_cost(lowest: list[dict], target: str) -> list[str]:
    out = []
    best = [r for r in lowest if r.get("cheapest_qualifying")]
    if best:
        parts = [f"{r['family']}: {r['cheapest_qualifying']} ({float(r['area_total_cell_um2']):,.0f} um^2, "
                 + ("the smallest" if float(r["area_vs_cheapest_family_pct"]) == 0
                    else f"+{r['area_vs_cheapest_family_pct']} %")
                 + f"; II {r['ii_cycles']}, latency {r['latency_cycles']} cycles)"
                 for r in best]
        out.append(f"Lowest-area configuration meeting {target} p.u., per family, at the common "
                   f"{best[0]['common_period_ns']} ns clock: " + "; ".join(parts) + ".")
    for r in lowest:
        if r.get("margin_exceeds_variation") == "no":
            out.append(f"{r['family']}: the next qualifying configuration by area, {r['runner_up']} "
                       f"(peak {short(r['runner_up_peak_pu'])} p.u.), is only "
                       f"{r['margin_to_runner_up_pct']} % larger than {r['cheapest_qualifying']}, less "
                       f"than the {r['synthesis_variation_pct']} % that synthesis alone varies the "
                       "identical datapath: this comparison cannot separate their areas.")
        if not r.get("cheapest_qualifying"):
            out.append(f"{r['family']}: no synthesised configuration meets the target.")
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
- **peak** = largest absolute component error; **RMSE** = root mean square over
  all components; **worst-case input** = the first transaction, in stimulus
  order, that reaches the peak;
- **target** {target} p.u. peak (`params/manifest.json`, `accuracy_target_pu`),
  applied to the combined norm <= 1 set: pass when peak <= target.

| Stimulus set | Definition |
|---|---|
| `axis_sweep` | {sets['axis_sweep']} |
| `unit_disk` | {sets['unit_disk']}; seed `unit_disk` = {record['seeds']['unit_disk']} (`params/manifest.json`) |
| `combined` | `axis_sweep` and `unit_disk` together: the ordinary vectors of norm <= 1 |
| `saturation` | {sets['saturation']}; reported only in `saturation_summary.csv`, never in the main table |

**Computed, not measured:** the predicted bounds (`prediction_check.csv`)
and the phase and word terms of the decomposition (`error_decomposition.csv`)
come from the design constants and the integer model. **Taken from another
experiment:** cell areas, from `results/synth/synth_summary.csv`. Latency
and II in the cost tables are the `parkfx.Config` contract values; the
scoreboard confirmed the latency of every transaction and the accept
interval of every stream (`accuracy_summary.csv`, `*_observed` columns).
"""


def section_main(combined: list[dict], by_set: dict[str, dict[str, dict]]) -> str:
    rows = by_precision(combined)
    main = table(rows, [
        ("Config", bold_if_default), ("Role", col("role")),
        ("Peak, axis sweep (p.u.)", lambda r: short(by_set[r["config"]]["axis_sweep"]["peak_abs_err_pu"])),
        ("Peak, unit disk (p.u.)", lambda r: short(by_set[r["config"]]["unit_disk"]["peak_abs_err_pu"])),
        ("Peak, combined (p.u.)", num("peak_abs_err_pu")), ("Peak (output LSB)", col("peak_abs_err_lsb")),
        ("RMSE, combined (p.u.)", num("rmse_pu")), ("Target (p.u.)", col("target_pu")),
        ("Verdict", col("meets_target")), ("Clipped components", col("clipped_components")),
        ("RTL vs oracle mismatches", col("rtl_vs_oracle_mismatches"))])
    worst = table(rows, [("Config", bold_if_default), ("Worst-case input (combined set)", worst_input),
                         ("Component", col("worst_component")), ("Outputs", worst_output),
                         ("Error (p.u.)", num("worst_err_pu"))])
    return f"""## Main table: vectors of norm <= 1

From `accuracy_summary.csv` (one row per configuration and stimulus set; the
rows below are the `combined` set with the per-set peaks beside them). Every
configuration of the manifest is listed, failing ones included; defaults in
bold. One output LSB is 2^-14 p.u.

{main}

Worst-case inputs. Codes are signed 16-bit with 14 fractional bits (p.u. in
brackets); theta is the 16-bit phase code; fwd = forward Park (mode 0),
inv = inverse (mode 1).

{worst}
"""


def section_prediction(predictions: list[dict]) -> str:
    rows = by_precision(predictions)
    body = table(rows, [
        ("Config", bold_if_default), ("Derivation", col("derivation")),
        ("Predicted LB, axis sweep (p.u.)", num("predicted_lb_axis_pu")),
        ("Predicted UB (p.u.)", num("predicted_ub_pu")), ("Predicted verdict", col("predicted_verdict")),
        ("Measured peak, axis (p.u.)", num("measured_peak_axis_pu")),
        ("Measured peak, disk (p.u.)", num("measured_peak_disk_pu")),
        ("Axis peak in [LB, UB]", col("axis_peak_within_lb_ub")),
        ("Disk peak <= UB", col("disk_peak_at_most_ub")),
        ("Position in [LB, UB]", col("axis_position_in_window")),
        ("Measured verdict", col("measured_verdict")), ("Verdicts agree", col("verdict_agrees"))])
    return f"""## Predicted against measured

`docs/related_work.md` section 3 derives, for each engine, an upper bound UB on
the peak error of any input of norm <= 1 and a lower bound LB on the peak of
the unit-axis sweep (sources in `docs/references.md`). `accuracy_bounds.py`
recomputes both from the stated formulas and the design constants; the
recomputed values equal the tables of related_work.md to their printed
digits (`tests/test_accuracy.py`). A peak "in [LB, UB]" is compared with a
relative allowance of 1e-12 for float64 evaluation noise only. "Position" is
0 at LB and 1 at UB. From `prediction_check.csv`:

{body}

The LUT window is narrow by construction: LB = sin(eps_max) is reached
exactly at the last code of an interval next to an axis (exact ROM entries,
output exactly 0), and UB adds only the ROM-word and output rounding.
"""


def section_diagnosis(decomposition: list[dict], figures: list[str]) -> str:
    rows = by_precision(decomposition)
    body = table(rows, [
        ("Config", bold_if_default), ("Measured peak (p.u.)", num("measured_peak_pu")),
        ("Phase term peak (p.u.)", num("phase_term_peak_pu")), ("Phase share (%)", pct("phase_share_of_peak")),
        ("Word term peak (p.u.)", num("word_term_peak_pu")), ("Word share (%)", pct("word_share_of_peak")),
        ("Output rounding peak (p.u.)", num("output_term_peak_pu")),
        ("Output share (%)", pct("output_share_of_peak")),
        ("Dominant", col("dominant_term_label")), ("Identity residual (p.u.)", num("identity_residual_pu"))])
    return f"""## Diagnosis: which error source dominates

The axis-sweep error of every transaction is split exactly into three terms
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
value, and the three add up to the measured error ("identity residual" is
the largest float64 discrepancy of that sum). Peaks of each term, from
`error_decomposition.csv` (RMS values are in the file):

{body}

![Peak of each error term against precision]({figures[1]})

![Error against phase, default configurations]({figures[2]})

![Measured peak and RMSE against precision, with predicted bounds]({figures[0]})
"""


def section_cost(lowest: list[dict], costs: list[dict], figures: list[str], target: str) -> str:
    best = table(lowest, [
        ("Family", col("family")), ("Lowest-area qualifying", col("cheapest_qualifying")),
        ("Area (um^2)", col("area_total_cell_um2")), ("vs cheapest family (%)", col("area_vs_cheapest_family_pct")),
        ("Measured peak (p.u.)", num("measured_peak_pu")), ("Latency (cycles)", col("latency_cycles")),
        ("II (cycles)", col("ii_cycles")), ("Runner-up", col("runner_up")),
        ("Runner-up area (um^2)", col("runner_up_area_um2")),
        ("Runner-up peak (p.u.)", num("runner_up_peak_pu")), ("Margin (%)", col("margin_to_runner_up_pct")),
        ("Synthesis variation (%)", col("synthesis_variation_pct")),
        ("Margin > variation", col("margin_exceeds_variation"))])
    rows = by_precision(costs)
    every = table(rows, [
        ("Config", bold_if_default), ("Measured peak (p.u.)", num("measured_peak_pu")),
        ("Meets target", col("meets_target")), ("Timing met", col("timing_met")),
        ("Qualifies", col("qualifies")), ("Total area (um^2)", col("area_total_cell_um2")),
        ("Trig engine (um^2)", col("area_trig_engine_um2")), ("Sine ROMs (um^2)", col("area_rom_um2")),
        ("Datapath (um^2)", col("area_datapath_um2")), ("Flip-flops", col("ff_count")),
        ("Latency", col("latency_cycles")), ("II", col("ii_cycles"))])
    first = costs[0]
    return f"""## Lowest-cost qualifying point per family

Conditions of the comparison: cost is the total cell area of
`results/synth/synth_summary.csv`, campaign `common`: the whole `park_core`,
registers and alignment buffering included, synthesised by Design Compiler
{first.get('dc_version', '')} (`compile_ultra`) with library {first.get('library', '')} and
identical constraints at one common clock period of {first['common_period_ns']} ns;
post-synthesis, no layout (see `results/synth/README.md`). Accuracy is the
measured peak over the combined norm <= 1 set against the same {target} p.u.
target for every family, at the same input scale (vectors of norm <= 1) and the
same Q2.14 output word. A configuration
qualifies when it meets the target and its synthesis met timing. "Synthesis
variation" is the spread (max - min) / mean of the datapath area over all
configurations: the datapath RTL is identical everywhere, so area differences
below it are not architectural. From `lowest_cost_qualifying.csv`:

{best}

All configurations, from `cost_accuracy.csv`:

{every}

![Cell area against measured peak error]({figures[3]})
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
| `accuracy_summary.csv` | measured peak, RMSE, worst-case input, verdict, clipping and scoreboard counts per configuration and set (`axis_sweep`, `unit_disk`, `combined`) |
| `saturation_summary.csv` | the directed norm > 1 set: clipping and error, per configuration |
| `axis_sweep_rtl.npz` | RTL output codes of the whole axis sweep, every configuration (`numpy.load`; arrays (transaction, u/v, phase code), delta-coded along phase: `numpy.cumsum(a, axis=-1)`) |
| `prediction_check.csv` | predicted [LB, UB] against measured peaks |
| `error_decomposition.csv` | peak and RMS of the phase, word and output terms |
| `cost_accuracy.csv`, `lowest_cost_qualifying.csv` | the join with the synthesis results |
| `run_record.json` | tools, commands, parameters, seeds, source hashes, scoreboard |
| `*.png` | figures, drawn from the files above |
"""


def write(out: Path, record: dict, target: float, summary: list[dict], saturation: list[dict],
          predictions: list[dict], decomposition: list[dict], costs: list[dict],
          lowest: list[dict], figures: list[str]) -> None:
    combined = [r for r in summary if r["stimulus_set"] == "combined"]
    by_set: dict[str, dict[str, dict]] = {}
    for r in summary:
        by_set.setdefault(r["config"], {})[r["stimulus_set"]] = r
    goal = f"{target:g}"
    findings = (finding_verdicts(combined, goal) + finding_prediction(predictions)
                + finding_identical(summary) + finding_dominant(decomposition, twins(summary))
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
        section_prediction(predictions),
        section_diagnosis(decomposition, figures),
        section_cost(lowest, costs, figures, goal),
        section_saturation(saturation),
        section_files(record),
    ])
    (out / "README.md").write_text(text.rstrip() + "\n")
