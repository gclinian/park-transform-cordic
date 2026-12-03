#!/usr/bin/env python3
"""Write results/pnr/README.md from the committed CSV files.

Every number in the README is read from a file under results/pnr/ (named next
to each table or statement), or from results/synth/ where it says so and only
when results/synth describes the same RTL (parse_pnr.synth_reference); the
prose is fixed here, and statements that depend on the results (which design
closes where, rankings, which block and path group hold the critical path)
are computed from the same files.  Run after parse_pnr.py, render_layout.py,
gls_pnr.py, power_pnr.py (through parse_pnr.py) and probe_flow.py.

    python pnr/write_readme.py
"""

from __future__ import annotations

import csv
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
RESULTS_DIR = REPO_ROOT / "results" / "pnr"
sys.path.insert(0, str(REPO_ROOT / "pnr"))

import parse_pnr  # noqa: E402  (flow script versions, results/synth provenance)
from gls_pnr import PROBE_OFF  # noqa: E402  (the plusarg every post-route run passes)

BLOCK_NAMES = {"datapath": "multiplier datapath u_dp", "trig": "trig engine u_trig", "rom_a": "ROM copy u_rom_a",
               "rom_b": "ROM copy u_rom_b", "rotator": "rotator u_rot", "top": "top level", "port": "ports"}
GROUP_NAMES = {"reg2reg": "register to register", "in2reg": "input to register", "reg2out": "register to output"}
ROTATORS = ("rfold", "rpipe")


def read_csv(path: Path | str) -> list[dict]:
    path = RESULTS_DIR / path if isinstance(path, str) else path
    if not path.exists():
        return []
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


def table(header: list[str], rows: list[list[str]]) -> str:
    out = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def stage_of(end: str) -> str:
    """Block or datapath stage of a timing endpoint (register names of rtl/)."""
    if re.match(r"u_dp/p_\w+_reg", end):
        return "multiplier stage"
    if re.match(r"u_dp/[uv]_reg", end):
        return "sum and rounding stage"
    if end.startswith("g_") and "u_trig" in end:
        return "trig engine"
    if end.startswith("g_") and "u_rot" in end:
        return "rotator"
    return f"`{end}`"


def joined(items: list[str]) -> str:
    items = list(items)
    return ", ".join(items[:-1]) + " and " + items[-1] if len(items) > 1 else (items[0] if items else "")


def by_stage(pairs: list[tuple[str, str]]) -> str:
    """'the multiplier stage in lut256 and fold14; the rotator in rfold14' from (config, stage) pairs."""
    groups: dict[str, list[str]] = {}
    for config, stage in pairs:
        groups.setdefault(stage, []).append(config)
    return "; ".join(f"the {stage} in {joined(cfgs)}" for stage, cfgs in groups.items())


def synth_netlist_agreement(current: list[dict], synth_ref: dict) -> dict | None:
    """How many runs synthesised exactly what results/synth describes: same
    cell area and worst slack at the same configuration and period, and the
    same netlist SHA-256 where results/synth recorded one (None when
    results/synth describes other RTL)."""
    if not synth_ref["same_rtl"]:
        return None
    track: dict[tuple, list[dict]] = {}
    for r in read_csv(REPO_ROOT / "results" / "synth" / "synth_summary.csv"):
        track.setdefault((r["config"], r["period_constraint_ns"]), []).append(r)
    out = {"comparable": 0, "area_slack": 0, "hash_comparable": 0, "hash_equal": 0, "hash_periods": set()}
    for r in current:
        refs = track.get((r["config"], r.get("syn_period_ns", "")))
        if not refs:
            continue
        out["comparable"] += 1
        out["area_slack"] += any(s["area_total_cell_um2"] == r["syn_area_total_cell_um2"]
                                 and s["worst_slack_ns"] == r["syn_worst_slack_ns"] for s in refs)
        hashes = {s["netlist_sha256"] for s in refs if s.get("netlist_sha256")}
        if hashes:
            out["hash_comparable"] += 1
            out["hash_periods"].add(r["syn_period_ns"])
            out["hash_equal"] += r.get("syn_netlist_sha256", "") in hashes
    return out


def earlier_synthesis_scripts(current: list[dict]) -> list[str]:
    """Commits of the earlier syn/dc_synth.tcl versions that runs of the
    current campaigns synthesised with (empty when every run used the script
    of this checkout)."""
    scripts_now = parse_pnr.current_scripts()
    commits = []
    for r in current:
        runner = RESULTS_DIR / "raw" / r["campaign"] / \
            f"{r['config']}_{round(float(r['period_constraint_ns']) * 1000)}ps" / "runner.json"
        if runner.exists():
            scripts = json.loads(runner.read_text()).get("scripts_sha256") or {}
            commits += parse_pnr.flow_script_status(scripts, scripts_now)[1].values()
    return sorted(set(commits))


def um(v) -> str:
    return f"{float(v):,.0f}" if v not in ("", None) else ""


def is_rotator(config: str) -> bool:
    return config.startswith(ROTATORS)


def order_by(rows: list[dict], key: str) -> list[str]:
    """Config names sorted by a numeric column (ties keep the input order)."""
    return [r["config"] for r in sorted(rows, key=lambda r: float(r[key]))]


def ranking(names: list[str]) -> str:
    return " < ".join(names)


def tied_ranking(rows: list[dict], key: str, unit: str) -> str:
    """'lut256 = fold14 (1.800 ns) < pipe14 (1.900 ns)': names in increasing order of a column, equal values
    joined by '='."""
    groups: dict[float, list[str]] = {}
    for r in sorted(rows, key=lambda r: float(r[key])):
        groups.setdefault(float(r[key]), []).append(r["config"])
    text = {float(r[key]): r[key] for r in rows}
    return " < ".join(f"{' = '.join(names)} ({text[v]} {unit})" for v, names in groups.items())


def order_changes(rows: list[dict], before: str, after: str) -> tuple[list, list, list]:
    """How the order of designs by two period columns differs, pair by pair:
    (swapped, split, joined).  swapped: strictly ordered both times, in
    opposite directions; split: equal before, different after; joined:
    different before, equal after.  Each entry is a pair of rows."""
    def sign(x: float) -> int:
        return (x > 1e-9) - (x < -1e-9)
    swapped, split, joined_ = [], [], []
    for i, a in enumerate(rows):
        for b in rows[i + 1:]:
            s0 = sign(float(a[before]) - float(b[before]))
            s1 = sign(float(a[after]) - float(b[after]))
            if s0 and s1 and s0 != s1:
                swapped.append((a, b))
            elif s1 and not s0:
                split.append((a, b))
            elif s0 and not s1:
                joined_.append((a, b))
    return swapped, split, joined_


def clock_order_text(rows: list[dict], variation: dict | None) -> str:
    """Sentences on whether the order by post-synthesis achieved clock
    (post_synth_achieved_period_ns) survives layout (achieved_period_ns)."""
    before, after = "post_synth_achieved_period_ns", "achieved_period_ns"
    swapped, split, joined_ = order_changes(rows, before, after)
    if not (swapped or split or joined_):
        text = "The order survives layout."
    else:
        parts = []
        if swapped:
            parts.append("reverses " + joined([f"{a['config']} and {b['config']} ({a[before]} / {b[before]} ns "
                                               f"after synthesis, {a[after]} / {b[after]} ns after layout)"
                                               for a, b in swapped]))
        if split:
            parts.append("separates " + joined([f"{a['config']} and {b['config']} (both {a[before]} ns after "
                                                f"synthesis, {a[after]} / {b[after]} ns after layout)"
                                                for a, b in split]))
        if joined_:
            parts.append("ties " + joined([f"{a['config']} and {b['config']} ({a[before]} / {b[before]} ns "
                                                 f"after synthesis, both {a[after]} ns after layout)"
                                                 for a, b in joined_]))
        text = (("No pair of designs swaps places" if not swapped else "Layout changes the order")
                + ": layout " + "; ".join(parts) + ".")
    syn_steps = sorted({round(1000 * (float(r[before]) - float(r["post_synth_first_fail_below_ns"])))
                        for r in rows if r.get("post_synth_first_fail_below_ns")})
    post_steps = sorted({round(1000 * (float(r[after]) - float(r["first_failing_below_ns"])))
                         for r in rows if r.get("first_failing_below_ns")})
    text += (f" Each post-synthesis period is known to within {'/'.join(map(str, syn_steps))} ps (its bracket in "
             f"results/synth), each post-route period to within {'/'.join(map(str, post_steps))} ps.")
    if variation:
        periods = [r[before] for r in rows]
        lo, hi = min(periods, key=float), max(periods, key=float)
        spread = 100 * (float(hi) - float(lo)) / float(lo)
        within = variation["threshold"].within(hi, lo)
        text += (f" The post-synthesis clocks span {spread:.1f} % ({float(lo):.3f} to {float(hi):.3f} ns), "
                 + ("no more than" if within else "more than")
                 + f" the {variation['threshold_pct']} % that synthesis alone moves the achieved period of "
                   f"identical RTL, the project's tie threshold ({variation['_file']}: {variation['set']})"
                 + (", so the post-synthesis order is not resolved beyond that variation either."
                    if within else "."))
    return text


def class_gap_note(a: dict) -> str:
    """', 5 ps apart, at the tie threshold' when the post-route reg2reg and
    in2reg slacks one step below differ by no more than the 5 ps tie rule
    plus the 1 ps print resolution: such a class change is not firm."""
    try:
        gap = abs(float(a["reg2reg_wns_failing_below_ns"]) - float(a["in2reg_wns_failing_below_ns"]))
    except (KeyError, ValueError):
        return ""
    tie = parse_pnr.synparse.TIE_NS
    return (f"; {1000 * gap:.0f} ps apart, within 1 ps of the {1000 * tie:.0f} ps tie threshold, so not a firm "
            "change" if gap <= tie + 0.001 + 1e-9 else "")


def readable_stages(text: str) -> str:
    """'mult:-0.064 dp_sum:-0.006' -> 'mult -0.064, dp_sum -0.006'."""
    return ", ".join(part.replace(":", " ") for part in (text or "").split())


def stage_slack_map(text: str) -> dict[str, str]:
    return {part.split(":")[0]: part.split(":")[1] for part in (text or "").split()}


def layout_stage_shift(rows: list[dict]) -> tuple[str, list[str]]:
    """Per design that fails both after synthesis and after layout at the same
    period (one step below its achieved period): worst slack per stage
    synthesis -> layout, and the designs whose largest loss is in the
    multiplier stage."""
    parts, mult_worst = [], []
    for a in rows:
        if a.get("syn_met_failing_below") != "no" or not a.get("failing_stages_failing_below"):
            continue
        syn = stage_slack_map(a["syn_failing_stages_failing_below"])
        post = stage_slack_map(a["failing_stages_failing_below"])
        keys = list(dict.fromkeys([*syn, *post]))
        parts.append(f"{a['config']} at {a['first_failing_below_ns']} ns "
                     + ", ".join(f"{k} {syn.get(k, 'met')} -> {post.get(k, 'met')}" for k in keys))
        loss = {k: float(post.get(k, 0.0)) - float(syn.get(k, 0.0)) for k in keys}
        if min(loss, key=loss.get) == "mult":
            mult_worst.append(a["config"])
    return "; ".join(parts), mult_worst


def stage_legend(keys: set[str]) -> str:
    """'`mult` multiplier stage (...); ...' for the stage keys used, in the synthesis track's order."""
    labels = parse_pnr.synparse.STAGE_LABEL
    return "; ".join(f"`{k}` {labels[k]}" for k in labels if k in keys)


def stage_keys(*texts: str) -> set[str]:
    """Stage keys named in 'mult:-0.019 lut_rom:-0.015' or 'mult=lut_rom' texts."""
    out = set()
    for t in texts:
        for part in re.split(r"[ =]", t or ""):
            if part:
                out.add(part.split(":")[0])
    return out


def parse_range(text: str) -> tuple[float, float] | None:
    """'1.800..1.900' -> (1.8, 1.9)."""
    if not text or ".." not in text:
        return None
    lo, hi = text.split("..")
    return float(lo), float(hi)


def range_text(a: dict) -> str:
    """'1.800 ns' or '1.800 to 1.900 ns' from achieved_range_ns."""
    r = parse_range(a.get("achieved_range_ns", ""))
    if r is None:
        return ""
    return f"{r[0]:.3f} ns" if r[0] == r[1] else f"{r[0]:.3f} to {r[1]:.3f} ns"


def resolved_pairs(rows: list[dict]) -> tuple[list[tuple[dict, dict]], list[tuple[dict, dict]]]:
    """(resolved, unresolved) pairs of designs by their achieved-period ranges
    with the tool noise (achieved_range_ns): resolved when the ranges do not
    overlap, the faster design first."""
    res, unres = [], []
    for i, a in enumerate(rows):
        for b in rows[i + 1:]:
            ra, rb = parse_range(a.get("achieved_range_ns", "")), parse_range(b.get("achieved_range_ns", ""))
            if ra is None or rb is None:
                continue
            if ra[1] < rb[0] - 1e-9:
                res.append((a, b))
            elif rb[1] < ra[0] - 1e-9:
                res.append((b, a))
            else:
                unres.append((a, b))
    return res, unres


def deciding_margin(pairs: list[tuple[dict, dict]], noise_ns: float) -> tuple[float, str] | None:
    """The smallest excess over the setup noise (ps) among the runs that
    decide resolved pairs: the slower design's failing run one step below its
    achieved period, and the faster design's closing run, with a phrase
    naming that run.  None without pairs."""
    cands = []
    for fast, slow in pairs:
        if slow.get("setup_wns_failing_below_exact_ns"):
            miss = -1000 * float(slow["setup_wns_failing_below_exact_ns"])
            cands.append((miss - 1000 * noise_ns, f"{slow['config']} missing {slow['first_failing_below_ns']} ns "
                                                  f"by {miss:.1f} ps"))
        if fast.get("setup_wns_there_ns"):
            meet = 1000 * float(fast["setup_wns_there_ns"])
            cands.append((meet - 1000 * noise_ns, f"{fast['config']} meeting {fast['achieved_period_ns']} ns "
                                                  f"with {meet:.0f} ps"))
    return min(cands) if cands else None


def rtl_note(campaigns: list[str]) -> tuple[dict, dict, bool]:
    """(rtl of the first campaign, synth reference, every campaign the checkout's RTL)."""
    rtl = {}
    for camp in campaigns:
        path = RESULTS_DIR / "raw" / camp / "rtl_hashes.json"
        if path.exists():
            rtl = json.loads(path.read_text())
            break
    same_checkout = all((RESULTS_DIR / "raw" / c / "rtl_hashes.json").exists()
                        and json.loads((RESULTS_DIR / "raw" / c / "rtl_hashes.json").read_text())
                        == parse_pnr.checkout_rtl() for c in campaigns)
    return rtl, parse_pnr.synth_reference(rtl), same_checkout


def main() -> None:
    summary = read_csv("pnr_summary.csv")
    achieved = read_csv("achieved_clock.csv")
    probes = read_csv("probes.csv")
    gls = read_csv("gls.csv")
    power = read_csv("power.csv")
    times = read_csv("run_times.csv")
    if not summary:
        sys.exit("results/pnr/pnr_summary.csv missing")
    current = [r for r in summary if r.get("flow") == "current"]
    retired = [r for r in summary if r.get("flow") != "current"]
    campaigns = list(dict.fromkeys(r["campaign"] for r in current))
    rtl, synth_ref, rtl_current = rtl_note(campaigns)
    synth_ach = parse_pnr.synth_achieved(synth_ref)
    ladder = [r for r in current if r["campaign"] == "ladder"]
    main_ach = [a for a in achieved if a["campaign"] == "ladder"]
    common = main_ach[0]["common_period_ns"] if main_ach else ""
    configs = [a["config"] for a in main_ach]
    at_common = {r["config"]: r for r in ladder if r["period_constraint_ns"] == common}
    cols = [at_common[c] for c in configs if c in at_common]
    names = [c["config"] for c in cols]
    nomargin = {a["config"]: a for a in achieved if a["campaign"] == "ladder_nomargin"}
    nm_common = {r["config"]: r for r in current if r["campaign"] == "ladder_nomargin"
                 and r["period_constraint_ns"] == common}
    pw = {p["config"]: p for p in power if p["campaign"] == "ladder" and p["period_constraint_ns"] == common}
    mult = [a for a in main_ach if not is_rotator(a["config"])]
    rots = [a for a in main_ach if is_rotator(a["config"])]

    L: list[str] = []
    w = L.append
    w("# Place-and-route results")
    w("")
    w("Generated by `pnr/write_readme.py` from the CSV files in this directory; every number below is "
      "copied from the file named with its table or statement. Do not edit by hand.")
    w("")
    w(f"What was done: the five default designs of `park_core` ({joined([f'`{n}`' for n in configs])}: the "
      "three architectures of the brief, which feed a shared datapath of four 16 x 18 multipliers, and the two "
      "rotator cores of docs/DESIGN.md section 9.2, which rotate the input vector with a CORDIC and have no "
      "multiplier) were synthesised, placed, given a clock tree, routed, extracted and timed, each at a ladder "
      "of clock periods, then simulated as routed netlists and analysed for power. The questions: at which "
      "clock period does each design close after layout, what does layout add to the post-synthesis area and "
      "delay (wires, clock tree, hold fixing), does the ranking of the designs by area and by clock survive "
      "layout, and what does a transform cost in energy? Every configuration goes through one script per "
      "tool, from the RTL and the synthesis track's own Design Compiler script to a routed, filled, extracted "
      "and timed layout. Every layout run places the netlist synthesised at its own clock period (column "
      "`syn_period_ns`), so a post-route result at a period compares like for like with the post-synthesis "
      "result of the same netlist (columns `syn_*`).")
    w("")
    w("**Stage of every number.** Columns starting with `syn_` are post-synthesis numbers of the netlist a run "
      "placed (Design Compiler with the synthesis track's `syn/dc_synth.tcl`, not modified by this track, the "
      "version each run used named in `flow_record.txt`; at `syn_period_ns`, wire-load model, ideal clock). Every other timing number is **post-route static timing in PrimeTime** on IC Compiler's routed "
      "netlist with the parasitics IC Compiler extracted from the TLU+ data and a propagated clock, on two "
      "corners: setup, hold and the design rules (max capacitance, max transition, library limits) on the slow "
      "corner ss0p95v125c with Cmax parasitics, hold on the fast corner ff1p16vn40c with Cmin parasitics "
      "(columns `hold_fast_*`). Areas, wire lengths, via counts, routing DRC counts and clock-tree cell counts "
      "are IC Compiler's post-route reports. Power in `power.csv` is a **post-route power analysis** "
      "(PrimePower) of the switching activity that a gate-level simulation of the routed netlist recorded: a "
      "tool estimate for that stimulus, not a silicon measurement. `est_*` power columns of `pnr_summary.csv` "
      "are IC Compiler's vectorless **estimates** (default switching activity), kept for comparison. The only "
      "targets are the clock periods of the ladder (`period_constraint_ns`) and the floorplan targets "
      "(`util_target`, `aspect_target`); the implementation margins (`icc_*_uncertainty_ns`, "
      "`icc_max_*_scale`) are settings of IC Compiler only.")
    w("")
    w("**RTL and inputs from other tracks.** " + (
        "Every campaign implemented the RTL of this checkout (SHA-256 of `rtl/files.f` and every file it lists, "
        "`raw/<campaign>/rtl_hashes.json`; `pnr/check_pnr.py`, check 3b). " if rtl_current else
        "**Not every campaign implemented the RTL of this checkout** (`pnr/check_pnr.py`, check 3b); rerun "
        "`make pnr`. ")
      + "Post-synthesis achieved clocks come from `results/synth/`, read when this file is written: "
      + synth_ref["note"] + " ("
      + "; ".join(f"`{f}` SHA-256 `{h[:12]}`" for f, h in synth_ref["files"].items()) + ")."
      + ("" if synth_ref["same_rtl"] else
         " Every statement below that would need them says so; once `results/synth/` is regenerated on this "
         "RTL, `make pnr-report` (no tool needed) fills them in from the committed results."))
    w("")
    earlier = earlier_synthesis_scripts(current)
    if earlier:
        agree = synth_netlist_agreement(current, synth_ref)
        w(f"**Flow version.** The runs below synthesised with `syn/dc_synth.tcl` as committed in "
          f"{joined([f'`{c}`' for c in earlier])}; the script has changed since (`pnr/check_pnr.py`, check 2)"
          + (". The netlists are nevertheless the ones `results/synth/` describes: "
             f"{agree['area_slack']} of the {agree['comparable']} runs at a configuration and period the synthesis "
             "track also synthesised have its cell area and worst slack to the last digit, and "
             f"{agree['hash_equal']} of the {agree['hash_comparable']} runs at a period where it recorded the "
             "netlist's SHA-256 (" + joined(sorted({f"{p} ns" for p in agree['hash_periods']}))
             + ") placed a netlist with that SHA-256 (date line left out; column `syn_netlist_sha256`, "
             "`pnr/check_pnr.py` check 3c)." if agree else
             "; whether the netlists are those of `results/synth/` cannot be said here: " + synth_ref["note"] + "."))
        w("")

    # ---------------------------------------------------------------- findings
    ties = [a for a in achieved if a.get("setup_wns_failing_below_exact_ns")
            and -0.001 < float(a["setup_wns_failing_below_exact_ns"]) < 0]
    if cols and main_ach:
        w("## Findings")
        w("")
        closes = [a for a in main_ach if a["achieved_period_ns"]]
        noise = (float(main_ach[0]["tool_noise_setup_ns"]), float(main_ach[0]["tool_noise_hold_ns"])) \
            if main_ach[0].get("tool_noise_setup_ns") else None
        clock = ("- **Clock.** With the flow's implementation margin, "
                 + "; ".join(f"{a['config']} closes at {a['achieved_period_ns']} ns"
                             + (f" and fails at {a['first_failing_below_ns']} ns" if a["first_failing_below_ns"]
                                else "")
                             for a in closes)
                 + f" after layout (`achieved_clock.csv`, campaign `ladder`, 100 ps ladder steps); the common "
                   f"period, the fastest at which all five close, is {common} ns. Closing means PrimeTime setup and "
                   "design rules met on ss0p95v125c/Cmax, hold met on both corners, zero routing DRC, opens and "
                   "LVS errors, with IC Compiler optimising to "
                 + f"{main_ach[0]['impl_margin_ns']} ns more setup uncertainty than sign-off.")
        if noise:
            clock += (" Allowing for the tool noise measured below (a run that meets or misses its period by no "
                      "more than that could have gone the other way), the achieved periods lie at "
                      + "; ".join(f"{a['config']} {range_text(a)}"
                                  + (f" ({a['achieved_range_why']})" if a.get("achieved_range_why") else "")
                                  for a in closes) + " (`achieved_range_ns`).")
        w(clock)
        sens = read_csv("sensitivity.csv")
        pert = [s for s in sens if s["campaign"].startswith(parse_pnr.PERTURB_PREFIX)]
        rep_rows = [s for s in sens if s["campaign"] == parse_pnr.REPEAT_CAMPAIGN]
        if pert:
            identical = [s for s in rep_rows if s["columns_identical"].split(" of ")[0]
                         == s["columns_identical"].split(" of ")[1]]
            w("- **Tool noise.** "
              + (f"Rerunning the {len(rep_rows)} common-period runs from scratch with identical inputs (campaign "
                 f"`repeat`) reproduces {'every compared column of all of them' if len(identical) == len(rep_rows) else f'all compared columns of {len(identical)} of them'} "
                 "(`sensitivity.csv`, `columns_identical`): the flow is deterministic, so a repeat shows no noise. "
                 if rep_rows else "")
              + f"Moving IC Compiler's implementation margin by 1 ps ("
              + joined(sorted({f"{s['impl_margin_ns']} ns" for s in pert})) + " instead of "
              + f"{pert[0]['ref_impl_margin_ns']} ns; the same netlists, signed off with the same constraints) moves "
                "PrimeTime's setup slack by "
              + ", ".join(f"{s['setup_wns_delta_ps']} ps ({s['config']}, {s['impl_margin_ns']})" for s in pert)
              + f", at most {1000 * noise[0]:.1f} ps, the fast-corner hold slack by at most {1000 * noise[1]:.0f} ps, "
                "and the cell area by "
              + f"{min(float(s['area_delta_pct']) for s in pert):+.2f} to {max(float(s['area_delta_pct']) for s in pert):+.2f} % "
                "(`setup_wns_delta_ps`, `hold_fast_wns_delta_ps`, `area_delta_pct`). A change that should not "
                "matter moves the outcome by that much, so a run that meets or misses its period by less is "
                "decided by where the tool happened to stop, not by the design. This is measured at the common "
                "period with ten perturbed runs; it is a lower bound of the noise, not its distribution.")
        if nomargin:
            nm_rows = [a for a in nomargin.values()]
            limited = [a for a in nm_rows if a.get("clock_status", "").startswith("flow-limited")]
            nm_runs = [r for r in current if r["campaign"] == "ladder_nomargin"]
            icc_fail = [float(r["icc_setup_wns_with_margin_ns"]) for r in nm_runs
                        if r["met"] == "no" and r.get("icc_setup_wns_with_margin_ns")]
            worst_rev = max(nm_rows, key=lambda a: float(a.get("setup_wns_reversal_max_ns") or 0))
            rev_runs = [r for r in nm_runs if r["config"] == worst_rev["config"] and r.get("setup_wns_exact_ns")]
            text = ("- **Without the margin (campaign `ladder_nomargin`).** The same flow with IC Compiler optimising "
                    "to the sign-off constraint itself reaches "
                    + "; ".join(f"{a['config']} {a['achieved_period_ns'] or 'no ladder period'}"
                                + (" ns" if a["achieved_period_ns"] else "") for a in nm_rows)
                    + ". These are not clock limits of the designs. ")
            if limited:
                def closed_at(a):
                    parts = a["clock_status"].split("closes at ", 1)[1].split("; ")
                    return joined([part.split(" (")[0] for part in parts])
                others = sorted({c.strip() for a in limited for part in a["clock_status"].split("closes at ", 1)[1]
                                 .split("; ") for c in part.split(" (")[1].rstrip(")").split(",")})
                text += ("The campaign fails netlists (the same SHA-256) that " + joined([f"`{c}`" for c in others])
                         + " close at the same period with the same sign-off: "
                         + "; ".join(f"{a['config']} at {closed_at(a)} ns" for a in limited)
                         + " (`clock_status`); there the layout tool, not the design, decided the outcome. ")
            if icc_fail:
                short = sum(1 for v in icc_fail if v < 0)
                text += (f"IC Compiler's own final setup slack, which includes its setup uncertainty, is "
                         f"{min(icc_fail):.3f} to {max(icc_fail):.3f} ns at the {len(icc_fail)} failing steps "
                         f"(`icc_setup_wns_failing_ns`, 10 ps resolution), negative at {short} of them: it ended "
                         "short of or at its own target, never with room to spare. ")
            if rev_runs and float(worst_rev.get("setup_wns_reversal_max_ns") or 0) > 0:
                text += (f"PrimeTime's setup slack does not grow with the period either: {worst_rev['config']} "
                         + ", ".join(f"{float(r['setup_wns_exact_ns']):.4f}" for r in rev_runs) + " ns at "
                         + ", ".join(r["period_constraint_ns"] for r in rev_runs) + " ns (largest rise towards "
                         f"shorter periods {1000 * float(worst_rev['setup_wns_reversal_max_ns']):.1f} ps, "
                         "`setup_wns_reversal_max_ns`). ")
            no_common = [a for a in nm_rows if not a.get("common_period_ns")]
            if no_common:
                top_fail = sorted({r["config"] for r in nm_runs if r["met"] == "no" and float(r["period_constraint_ns"])
                                   == max(float(x["period_constraint_ns"]) for x in nm_runs)})
                text += ("It finds no period up to " + f"{max(float(x['period_constraint_ns']) for x in nm_runs):.3f}"
                         + " ns at which all five close: " + joined(top_fail) + " still fail there. ")
            text += ("Without a margin every run ends within a few tens of ps of zero slack and the sign decides the "
                     "outcome, so this campaign measures how sensitive a margin-free flow is, not the designs; no "
                     "post-synthesis-to-post-route degradation is derived from its flow-limited rows (their "
                     "degradation columns are empty).")
            w(text)
        if rots and mult and all(a["achieved_period_ns"] for a in main_ach):
            pairs_rm = []
            for a in rots:
                base = a["config"][1:]
                b = next((m for m in mult if m["config"] == base), None)
                if b:
                    pairs_rm.append((a, b))
            res, unres = resolved_pairs([x for ab in pairs_rm for x in ab])
            res = [(x, y) for x, y in res if {x["config"], y["config"]} in [{a["config"], b["config"]}
                                                                              for a, b in pairs_rm]]
            text = ("- **Rotators.** Against the multiplier design with the same schedule, with the margin: "
                    + "; ".join(f"{a['config']} closes at {a['achieved_period_ns']} ns, {b['config']} at "
                                f"{b['achieved_period_ns']} ns" for a, b in pairs_rm) + ". ")
            if noise:
                text += ("With the tool noise allowed for (`achieved_range_ns`): "
                         + "; ".join(f"{a['config']} {range_text(a)}, {b['config']} {range_text(b)}"
                                     for a, b in pairs_rm) + "; "
                         + (("resolved against the measured noise: "
                             + joined([f"{x['config']} faster than {y['config']}" for x, y in res])
                             + "; the other pair is not; the closest deciding run is "
                             + deciding_margin(res, noise[0])[1] + f" against {1000 * noise[0]:.1f} ps of noise, "
                             "itself a lower bound") if res else
                            "no clock difference between a rotator and its multiplier counterpart is resolved at the "
                            "ladder's 100 ps resolution")
                         + ". ")
            fails = "; ".join(
                f"{a['config']} fails at {a['first_failing_below_ns']} ns by "
                f"{-1000 * float(a['setup_wns_failing_below_exact_ns']):.1f} ps, register-to-register / "
                f"input-to-register setup WNS {a['reg2reg_wns_failing_below_ns']} / "
                f"{a['in2reg_wns_failing_below_ns']} ns, limited by the {a['limiting_class_failing_below']} path "
                f"`{a['crit_start_failing_below']}` -> `{a['crit_end_failing_below']}`"
                for a in rots if a["first_failing_below_ns"] and a.get("setup_wns_failing_below_exact_ns"))
            in2reg = [a for a in rots if "in2reg" in a.get("limiting_class_failing_below", "").split("=")]
            text += (fails + " (`achieved_clock.csv`). "
                     + (("The clock of " if len(in2reg) == 1 else "The clocks of ") + joined([a["config"] for a in in2reg])
                        + (" is" if len(in2reg) == 1 else " are")
                        + " set by the input-to-register path (input pins, the input scaling of docs/DESIGN.md 9.2, "
                          "first register), whose budget is the assumed input delay of 0.2 x period in the SDC, not "
                          "by the rotation stages; another input-delay assumption would move it. "
                        if in2reg else "")
                     + "The ladder reaches down to 0.8 ns (`pnr/run_pnr.py`), so no design was stopped by its bottom.")
            w(text)
        # ranking by clock
        syn_known = [a for a in closes if a["post_synth_achieved_period_ns"]]
        text = ("- **Ranking by clock.** After layout: " + tied_ranking(closes, "achieved_period_ns", "ns")
                + " (`achieved_period_ns`; a ladder step is 100 ps).")
        if len(syn_known) == len(closes):
            same = (tied_ranking(closes, "achieved_period_ns", "").split(" (")[0]
                    == tied_ranking(syn_known, "post_synth_achieved_period_ns", "").split(" (")[0])
            post_groups = [g.split(" (")[0] for g in tied_ranking(closes, "achieved_period_ns", "").split(" < ")]
            syn_groups = [g.split(" (")[0] for g in tied_ranking(syn_known, "post_synth_achieved_period_ns", "")
                          .split(" < ")]
            text += (" After synthesis: " + tied_ranking(syn_known, "post_synth_achieved_period_ns", "ns")
                     + " (`post_synth_achieved_period_ns`, from "
                     + joined(sorted({a["post_synth_stage"].split(" ")[0] for a in syn_known})) + "). "
                     + ("The order survives layout." if post_groups == syn_groups else
                        clock_order_text(syn_known, parse_pnr.synth_period_variation(synth_ref))))
        else:
            text += (" The post-synthesis achieved clocks are not given here: "
                     + (synth_ref["note"] if not synth_ref["same_rtl"] else
                        "results/synth has none for " + joined([a["config"] for a in closes
                                                                 if not a["post_synth_achieved_period_ns"]])) + ".")
        text += " " + _layout_cost_text(closes, ladder)
        w(text)
        spread_ps = 1000 * (max(float(a["achieved_period_ns"]) for a in closes)
                            - min(float(a["achieved_period_ns"]) for a in closes)) if closes else 0.0
        nm_runs = [r for r in current if r["campaign"] == "ladder_nomargin"]
        near = [r for r in nm_runs if r["met"] == "no" and r.get("setup_wns_exact_ns")
                and -0.001 < float(r["setup_wns_exact_ns"]) < 0]
        steps = round(spread_ps / 100)
        text = (f"- **How firm the clock ranking is.** With the margin the five designs close within {spread_ps:.0f} ps "
                f"of each other ({steps} ladder step{'s' if steps != 1 else ''}). ")
        if noise:
            res, unres = resolved_pairs(closes)
            margin = deciding_margin(res, noise[0]) if res else None
            text += ("With the tool noise allowed for (`achieved_range_ns`), "
                     + (("the pairs whose ranges do not overlap are "
                         + joined([f"{x['config']} faster than {y['config']}" for x, y in res])
                         + f"; the other {len(unres)} of {len(res) + len(unres)} pairs are not resolved by these "
                           f"ladders. Those {len(res)} rest on runs as little as {margin[0]:.1f} ps beyond the "
                           f"{1000 * noise[0]:.1f} ps measured noise ({margin[1]}), and that noise is a lower bound "
                           "from ten runs, so they are weak. ") if res else
                        f"none of the {len(unres)} pairs of designs has ranges that do not overlap: no clock "
                        "difference between the five designs is resolved by these ladders. "))
        if near:
            text += ("Runs of the no-margin campaign missed a period by less than 1 ps ("
                     + ", ".join(f"{r['config']} at {r['period_constraint_ns']} ns "
                                 f"{1000 * float(r['setup_wns_exact_ns']):.2f} ps" for r in near)
                     + ", `setup_wns_exact_ns`). ")
        text += ("A clock difference of one ladder step between two designs is an architectural result only when "
                 "both runs that decide it are farther from zero slack than the tool noise.")
        w(text)
        # ranking by area
        syn_area_order = order_by(cols, "syn_area_total_cell_um2")
        pnr_area_order = order_by(cols, "area_std_cells_um2")
        core_ratio = [float(c["syn_area_total_cell_um2"]) / float(c["core_area_um2"]) for c in cols]
        w(f"- **Area and its ranking.** At the common period ({common} ns) the standard-cell area grows in "
          "place and route by " + ", ".join(f"{c['area_growth_vs_syn_pct']} % ({c['config']})" for c in cols)
          + " over the synthesised netlist's (`area_growth_vs_syn_pct`): clock tree, hold buffers for the fast "
            "corner, design-rule fixing to the scaled limits and optimisation against the setup margin. "
            "Post-synthesis cell area: " + ranking([f"{n} ({um(at_common[n]['syn_area_total_cell_um2'])})"
                                                    for n in syn_area_order])
          + " um^2; post-route cell area: " + ranking([f"{n} ({um(at_common[n]['area_std_cells_um2'])})"
                                                      for n in pnr_area_order]) + " um^2. "
          + ("The ranking by cell area survives layout." if syn_area_order == pnr_area_order
             else "Layout changes the ranking by cell area.")
          + " The core area is not a layout result: the floorplan sizes the core from the synthesised netlist at "
            f"the {cols[0]['util_target']} utilisation target (post-synthesis cell area / core area "
          + f"{min(core_ratio):.3f} to {max(core_ratio):.3f}, rounded to whole rows), so its order is the "
            "post-synthesis order by construction; what layout adds shows as placement utilisation "
          + ", ".join(f"{c['placement_util_pct']} % ({c['config']})" for c in cols) + " (`placement_util_pct`).")
        # critical path
        post_stage = [(c["config"], stage_of(c["crit_end"])) for c in cols]
        syn_stage = [(c["config"], stage_of(c["syn_crit_end"])) for c in cols]
        w("- **Critical path.** At the common period the worst post-route path ends in " + by_stage(post_stage)
          + " (`crit_end`; the datapath's multiplier stage ends at the product registers `u_dp/p_*`, its sum "
            "and rounding stage at `u_dp/u_reg`, `u_dp/v_reg`); by path group it is "
          + "; ".join(f"{c['config']} {c['crit_group']} ({c['setup_wns_ns']} ns)" for c in cols)
          + " (`crit_group`). The same netlists' worst path after synthesis ends in " + by_stage(syn_stage)
          + " (`syn_crit_end`). Post-route worst slack register to register / input to register: "
          + "; ".join(f"{c['config']} {c['reg2reg_wns_ns']} / {c['in2reg_wns_ns']} ns" for c in cols)
          + " (`reg2reg_wns_ns`, `in2reg_wns_ns`), post-synthesis "
          + "; ".join(f"{c['config']} {c['syn_reg2reg_worst_slack_ns']} / {c['syn_in2reg_worst_slack_ns']} ns"
                      for c in cols) + " (`syn_reg2reg_worst_slack_ns`, `syn_in2reg_worst_slack_ns`). At a period "
            "it meets, Design Compiler leaves many paths at zero slack, so its worst path there is one of them "
            "and does not say what limits the clock; the next bullet reads that one ladder step below the "
            "achieved period.")
        fails = [a for a in main_ach if a["first_failing_below_ns"] and a["failing_stages_failing_below"]]
        if fails:
            same = [a for a in fails if a.get("post_synth_limiting_stage_at_first_fail")
                    and set(a["limiting_stage_failing_below"].split("="))
                    & set(a["post_synth_limiting_stage_at_first_fail"].split("="))]
            known = [a for a in fails if a.get("post_synth_limiting_stage_at_first_fail")]
            syn_fail = [a for a in fails if a["syn_met_failing_below"] == "no"]
            syn_met = [a for a in fails if a["syn_met_failing_below"] == "yes"]
            keys = stage_keys(*[a["failing_stages_failing_below"] for a in fails],
                              *[a["syn_failing_stages_failing_below"] for a in fails],
                              *[a.get("post_synth_failing_stages_at_first_fail", "") for a in known])
            text = ("- **What gives way first.** One ladder step below each achieved period, the endpoints that "
                    "fail setup after layout lie in these pipeline stages (worst slack per stage in ns, worst "
                    "first; `failing_stages_failing_below`): "
                    + "; ".join(f"{a['config']} at {a['first_failing_below_ns']} ns: "
                                f"{readable_stages(a['failing_stages_failing_below'])}" for a in fails)
                    + ". The path class that fails first there is "
                    + "; ".join(f"{a['config']} {a['limiting_class_failing_below']}" for a in fails)
                    + " (`limiting_class_failing_below`; classes and stages within 5 ps of the worst are named "
                      "together with `=`, the synthesis track's tie rule).")
            if syn_fail or syn_met:
                shift, mult_worst = layout_stage_shift(fails)
                text += (" Design Compiler, timing the same netlists at those periods, "
                         + (("finds " + "; ".join(f"{a['config']}: {readable_stages(a['syn_failing_stages_failing_below'])}"
                                                  for a in syn_fail)) if syn_fail else "")
                         + (("; " if syn_fail else "") + "meets the period for "
                            + joined([a["config"] for a in syn_met]) if syn_met else "")
                         + " (`syn_failing_stages_failing_below`). Same netlist and period, worst slack per stage "
                           "after synthesis -> after layout (ns): " + shift + "."
                         + (" The multiplier stage loses the most slack in layout in " + joined(mult_worst) + "."
                            if mult_worst else ""))
            if known:
                text += (" The synthesis track's own limiter, read the same way at its first failing period: "
                         + "; ".join(f"{a['config']} {a['post_synth_limiting_stage_at_first_fail']} "
                                     f"({a['post_synth_limiting_class_at_first_fail']}) at "
                                     f"{a['post_synth_first_fail_below_ns']} ns" for a in known)
                         + " (`post_synth_limiting_stage_at_first_fail`, from results/synth). "
                         + (f"The stage that gives way first after layout is one that gives way first after "
                            f"synthesis in {'all ' if len(same) == len(known) else ''}{len(same)} of {len(known)} "
                            "designs" + (": layout does not change which stage limits any of them (the two are "
                                         "read at the first failing period of each view, which can differ)."
                                         if len(same) == len(known) else
                                         "; it differs for " + joined([a['config'] for a in known if a not in same])
                                         + ".")))
                other_class = [a for a in known if a.get("post_synth_limiting_class_at_first_fail")
                               and not set(a["limiting_class_failing_below"].split("="))
                               & set(a["post_synth_limiting_class_at_first_fail"].split("="))]
                text += (" The path class into that stage " + (
                    "is the same as well." if not other_class else
                    "differs for " + joined([
                        f"{a['config']}: {a['post_synth_limiting_class_at_first_fail']} after synthesis "
                        f"(results/synth at {a['post_synth_first_fail_below_ns']} ns: reg2reg / in2reg "
                        f"{a['post_synth_reg2reg_slack_at_first_fail_ns']} / "
                        f"{a['post_synth_in2reg_slack_at_first_fail_ns']} ns), "
                        f"{a['limiting_class_failing_below']} after layout (at {a['first_failing_below_ns']} ns: "
                        f"{a['reg2reg_wns_failing_below_ns']} / {a['in2reg_wns_failing_below_ns']} ns"
                        + class_gap_note(a) + ")"
                        for a in other_class]) + "."))
            text += " Stages: " + stage_legend(keys) + " (syn/parse_reports.py, `STAGES`)."
            w(text)
        w("- **What layout adds.** On the worst path the RC propagation delay of the wires is only "
          + ", ".join(f"{c['crit_net_rc_delay_ns']} ns ({c['crit_net_rc_delay_share_pct']} %, {c['config']})"
                      for c in cols)
          + " of the data path (`crit_net_rc_delay_ns`), but the wires' capacitance loads every driving cell: "
            "timed again in PrimeTime with all wire resistance and capacitance removed, the same path is "
          + ", ".join(f"{c['crit_wire_delay_ns']} ns ({c['crit_wire_delay_share_pct']} %)" for c in cols)
          + " faster (`crit_wire_delay_ns`). The clock tree has "
          + ", ".join(f"{c['clock_tree_cells']} buffers ({c['config']})" for c in cols)
          + " for " + ", ".join(c["clock_sinks"] for c in cols) + " flip-flops, skew "
          + ", ".join(c["clock_skew_ns"] for c in cols) + " ns and insertion delay up to "
          + ", ".join(c["clock_insertion_max_ns"] for c in cols)
          + " ns (`clock_skew_ns`, `clock_insertion_max_ns`). "
          + ("The clock enters from an ideal source: the SDC gives the data inputs a driving cell but not clk "
             f"(`clock_port_driving_cell`: {cols[0]['clock_port_driving_cell']}), so the tree starts at a driver of "
             "unlimited strength and these counts exclude the root driver a chip would need; the root net from "
             "the port carries " + ", ".join(f"{c['clock_root_net_cap_ff']} fF ({c['config']}, "
                                             f"{c['clock_root_net_loads']} loads"
                                             + (f", all flip-flops" if c['clock_root_net_loads'] == c['clock_root_net_flip_flops']
                                                and c['clock_root_net_loads'] else "") + ")" for c in cols)
             + " (`clock_root_net_cap_ff`, `clock_root_net_loads`). " if cols[0].get("clock_port_driving_cell") else "")
          + "Fast-corner hold slack after hold fixing: "
          + ", ".join(c["hold_fast_wns_ns"] for c in cols) + " ns.")
        if pw:
            prow = [pw[n] for n in names if n in pw]
            pct = lambda p, k: f"{100 * float(p[k]) / float(p['power_total_uw']):.0f} %"  # noqa: E731
            w(f"- **Power and energy.** For a continuous stream at the common period ({common} ns), the routed "
              "netlists draw " + tied_ranking(prow, "power_total_uw", "uW")
              + " (`power_total_uw`, PrimePower on the routed netlist with the switching activity of its own "
                "SDF-annotated simulation, slow corner ss0p95v125c). Per transform, at each core's initiation "
                "interval (II), that is " + tied_ranking(prow, "energy_per_transform_pj", "pJ")
              + " (`energy_per_transform_pj` = power x period x II). The folded cores draw the least power but "
                "spend the most energy per transform: for II cycles per transform their clock tree, registers "
                "and leakage keep running (clock network "
              + ", ".join(f"{p['clock_network_energy_per_transform_pj']} pJ ({p['config']})" for p in prow)
              + " per transform; leakage, at 125 C, " + ", ".join(pct(p, "power_leakage_uw") for p in prow)
              + " of the power). The multiplier datapath costs "
              + ", ".join(f"{p['datapath_energy_per_transform_pj']} pJ ({p['config']})" for p in prow
                          if p["datapath_energy_per_transform_pj"])
              + " per transform (`datapath_energy_per_transform_pj`, from the three-digit hierarchical report). "
                "IC Compiler's vectorless estimate (`est_power_total_uw`, default toggle rate) is "
              + ", ".join(f"{100 * (float(p['est_vectorless_total_uw']) / float(p['power_total_uw']) - 1):+.0f} %"
                          for p in prow if p["est_vectorless_total_uw"])
              + " off the activity-based figure (" + ", ".join(p["config"] for p in prow) + ")."
              + (" PrimePower charges a net's switching power to the cell that drives it, so the nets driven by "
                 "the block's input ports are in none of these numbers: the clock root net from the ideal clk "
                 "port (" + ", ".join(f"{p['clock_root_net_cap_ff']} fF" for p in prow) + ") would add "
                 + ", ".join(f"{p['est_excluded_clock_root_uw']} uW ({p['config']})" for p in prow)
                 + " by PrimePower's own rule (0.5 x C x V^2 x toggle rate, V^2 = "
                 + f"{prow[0]['switching_v2_factor']} as PrimePower applies it to the other nets), the data-input "
                   "nets " + ", ".join(f"{p['est_excluded_data_input_nets_uw']} uW" for p in prow)
                 + "; together " + ", ".join(f"{p['est_excluded_share_pct']} %" for p in prow)
                 + " of the total (`est_excluded_*`, an estimate outside PrimePower's figures, not added to them)."
                 if all(p.get("est_excluded_clock_root_uw") for p in prow) else ""))
            ii = {p["config"]: int(p["ii"]) for p in prow}

            def ratio(a, b, key):
                return float(at_common[a][key]) / float(at_common[b][key])

            def eratio(a, b):
                return float(pw[a]["energy_per_transform_pj"]) / float(pw[b]["energy_per_transform_pj"])

            def dratio(a, b):
                return (float(pw[a]["dynamic_energy_per_transform_pj"])
                        / float(pw[b]["dynamic_energy_per_transform_pj"]))

            def at_ratio(a, b):
                return (float(at_common[a]["area_std_cells_um2"]) * ii[a]) / (float(at_common[b]["area_std_cells_um2"])
                                                                              * ii[b])
            pairs = [("fold14", "pipe14", "folding the CORDIC (one micro-rotation stage reused)"),
                     ("rfold14", "rpipe14", "folding the rotator"),
                     ("rpipe14", "pipe14", "rotating the vector instead of four multipliers (pipelined)"),
                     ("rfold14", "fold14", "rotating the vector instead of four multipliers (folded)"),
                     ("lut256", "pipe14", "a sine table instead of a pipelined CORDIC engine")]
            pairs = [(a, b, what) for a, b, what in pairs if a in at_common and b in at_common and a in ii and b in ii]
            if pairs:
                w("- **Architecture trade-offs after layout** (same clock constraint, the common period "
                  f"{common} ns; post-route cell area, energy per transform from `power.csv`, area x II as the "
                  "area-time cost of one transform at equal clock): "
                  + "; ".join(f"{what}, {a} against {b}: II {ii[a]} against {ii[b]}, cell area x"
                              f"{ratio(a, b, 'area_std_cells_um2'):.2f}, energy per transform x{eratio(a, b):.2f} "
                              f"(dynamic energy only x{dratio(a, b):.2f}), area x II x{at_ratio(a, b):.2f}"
                              for a, b, what in pairs)
                  + ". The total-energy ratios include leakage at 125 C, the worst-case temperature, where it is "
                    "largest; it is " + ", ".join(f"{pct(pw[n], 'power_leakage_uw')} of the power of {n}"
                                                 for n in names if n in pw)
                  + "; at a cooler operating point leakage is smaller and the ratios lie closer to the "
                    "dynamic-only ones (not analysed here). "
                  + _tradeoff_summary(pairs, ratio, eratio, at_ratio, main_ach))
        pin_w, pin_d = float(cols[0].get("pin_width_um") or 0), float(cols[0].get("pin_depth_um") or 0)
        hold_txt = ("- **Sign-off checks.** Every met run has non-negative setup and hold slack on both corners, "
                    "no PrimeTime design-rule violation, zero routing DRC violations, no open net, fully "
                    "connected power rails, and no open, short or minimum-area error in `verify_lvs` "
                    "(`lvs_open_nets`, `lvs_short_nets`, `lvs_area_errors`). "
                    + (f"The I/O pins are {pin_w:.3f} x {pin_d:.3f} um on M3 (`pin_width_um`, `pin_depth_um`): the "
                       "layer's minimum width, and the depth that gives its minimum area. IC Compiler's default "
                       f"pin, a {pin_w:.3f} um square ({pin_w * pin_w:.4f} um^2), is below that area, and "
                       "`verify_lvs` reports it on every pin no wire covers, such as lut256's unused theta[5:0] "
                       "inputs; an earlier version of this flow left those errors and did not count them."
                       if pin_w and pin_d else ""))
        w(hold_txt)
        if gls:
            ok = all(g["ok"] == "yes" for g in gls)
            corners = sorted({g.get("sdf_corner", "max") for g in gls})
            cnames = {"max": "the slow-corner (max)", "min": "the fast-corner (min)"}
            layouts = list(dict.fromkeys((g["config"], g["period_constraint_ns"]) for g in gls))
            ach_runs = [(c, p) for c, p in layouts if p != common]
            w("- **Simulation.** " + (
                f"The routed netlists of all {len(layouts)} layouts (" + str(len({g['config'] for g in gls}))
                + " designs at the common period"
                + ((", and " + joined([f"{c} at {p} ns" for c, p in ach_runs])
                    + ", the layouts at their achieved periods, each simulated at its own clock") if ach_runs else "")
                + ") pass the project's "
                "protocol scenario and random transactions in SDF-annotated simulation with "
                + joined([cnames.get(c, c) for c in corners]) + " delays, starting from unknown register values, "
                "with zero oracle mismatches and zero timing-check violations (`gls.csv`, `run_role`); the power "
                "streams pass the oracle as well (`power.csv`, `stream_mismatches`)."
                if ok else "See `gls.csv`: not every post-route simulation passed."))
        w("")

    # ---------------------------------------------------------------- tools
    w("## Tool choice")
    w("")
    w("Probed with the installed SAED32 EDK data (`probes.csv`, key log lines in `probes_log.txt`, "
      "`pnr/probe_flow.py`):")
    w("")
    tool_rows = [p for p in probes if p["probe"].startswith("tool:")]
    rows = [["IC Compiler (`icc_shell`)", "used for every run",
             "reads the EDK's Milkyway reference library, technology file and TLU+ files as shipped; "
             "every flow run below exercises it end to end"]]
    for p in tool_rows:
        rows.append([p["probe"].replace("tool: ", ""), p["outcome"], p["description"] +
                     (f"; {p['errors']} errors" if p.get("errors") else "")])
    rows.append(["PrimeTime power analysis", "used for `power.csv`",
                 "the license feature `PrimeTime-PX` does not exist on the license server; PrimeTime "
                 + (power[0]["pt_version"] if power else "") + " checks out `"
                 + (power[0]["license"] if power else "PrimePower") + "` for `power_enable_analysis` "
                 "(`raw/<campaign>/<run>/power/reports/licenses.rpt`)"])
    w(table(["Tool", "Outcome", "What was tried"], rows))
    w("")
    w("IC Compiler II can use the EDK only through a converted NDM library: the library manager builds one "
      "from the LEF, the .db and the technology file, but reports errors on the direction of the power pins "
      "(LEF `inout` against the Liberty power pins) of the cells (`probes.csv`, `probes_log.txt`), and every "
      "result would then rest on that unverified translation instead of the EDK's own Milkyway views. Innovus "
      "cannot read the EDK without a hand-written technology LEF (the cell LEF has no LAYER section), and its "
      "extraction could not use the TLU+ data (the EDK has no QRC technology file or capacitance table). IC "
      "Compiler with the shipped Milkyway data is the path the EDK is made for, so every configuration uses "
      "it. Post-route timing is signed off in PrimeTime on IC Compiler's TLU+-based SPEF files; StarRC "
      "(installed) was not used. IC Compiler cannot draw its layout window without a display, so the layout "
      "pictures below come from the DEF.")
    w("")

    # ---------------------------------------------------------------- flow
    w("## Flow")
    w("")
    w("`pnr/run_pnr.py` runs, per configuration and clock period, the stages `syn/<config>_<period>ps/` "
      "(Design Compiler, `syn/dc_synth.tcl` with `WRITE_NETLIST=1`, i.e. exactly the synthesis track's script "
      "and settings, at the run's period) and, in `build/pnr/<campaign>/<config>_<period>ps/`, `icc/` "
      "(`pnr/icc_flow.tcl`) and `pt/` (`pnr/pt_signoff.tcl`). `pnr/gls_pnr.py` simulates the routed netlists "
      "and `pnr/power_pnr.py` records their switching activity and runs PrimePower (`pnr/pt_power.tcl`). Tool "
      "versions, every setting and the exact commands are in `flow_record.txt`.")
    w("")
    if cols:
        r0 = cols[0]
        w(table(["Step", "Setting, identical for every run of campaign `ladder`"], [
            ["Netlist and constraints", "DC netlist synthesised at the run's own period (`run_pnr.py "
             "--syn-period-ns match`) and DC's SDC (setup uncertainty 0.05 ns, no hold uncertainty, I/O delays "
             "0.2 x period, clock transition, driving cell on the data inputs, none on clk: an ideal clock "
             "source, output load)"],
            ["Floorplan", f"core utilisation target {r0['util_target']}, aspect ratio {r0['aspect_target']}, "
             "6 um core-to-die margin, rows flipped and abutted; inputs on M3 pins along the left edge, outputs on "
             f"the right edge, in port order; pins {r0.get('pin_width_um')} x {r0.get('pin_depth_um')} um (M3 minimum "
             "width, and the depth that gives M3's minimum area, from the technology file)"],
            ["Power plan", "M1 standard-cell rails (follow pins) in every row, ending on a 1 um VDD/VSS ring around "
             "the core (vertical sides M2, horizontal sides M3); no straps across the core (see Power plan below)"],
            ["Corners", "min/max analysis (`set_min_library`, `set_operating_conditions -analysis_type bc_wc`): "
             "setup and design rules on ss0p95v125c with Cmax, hold on ff1p16vn40c (1.16 V, -40 C) with Cmin, "
             "both extracted by `extract_rc` from the EDK's TLU+ files"],
            ["Implementation margins", f"IC Compiler optimises with the SDC's setup uncertainty plus "
             f"{r0['impl_margin_ns']} ns (`icc_setup_uncertainty_ns` = {r0['icc_setup_uncertainty_ns']} ns), a "
             f"hold uncertainty of {r0['icc_hold_uncertainty_ns']} ns (`icc_hold_uncertainty_ns`), and fixes max "
             f"capacitance and max transition to {r0['icc_max_cap_scale']} and {r0['icc_max_tran_scale']} of the "
             f"library limits (`icc_max_cap_scale`, `icc_max_tran_scale`); PrimeTime signs off with the SDC "
             f"({r0['signoff_setup_uncertainty_ns']} ns setup, no hold uncertainty) and the library limits "
             "(see Implementation margin and Design rules)"],
            ["Placement", "`place_opt` (timing driven, default effort), then TIEH/TIEL tie cells for constant cell "
             "inputs (`connect_tie_cells`); a constant output `in_ready` stays tied to VDD"],
            ["Clock tree", "`clock_opt -only_cts`, propagated clock, `clock_opt -only_psyn` with hold fixing "
             "(`set_fix_hold`, fast corner), clock nets routed by Zroute (`route_zrt_group`); CTS targets are "
             "tool defaults"],
            ["Routing", "`route_opt` (Zroute global, track and detail routing plus post-route optimisation, "
             "default effort, no signal-integrity mode)"],
            ["Fillers", "SHFILL128/64/3/2/1_RVT without metal, then `route_zrt_eco`"],
            ["Checks in IC Compiler", "`verify_zrt_route` (routing DRC against the technology-file rules, opens; "
             "the EDK's IC Compiler antenna rules `saed32nm_ant_1p9m.tcl` are not loaded, so no antenna check), "
             "`verify_pg_nets` (floating power shapes and pins), `verify_lvs` (opens, shorts, shapes below a "
             "layer's minimum area)"],
            ["Post-route STA", "PrimeTime: routed netlist, the run's SDC (`constraints.sdc`), "
             "`set_propagated_clock`; slow corner with the Cmax SPEF: setup, hold, `report_constraint "
             "-all_violators` (design rules with the library limits), worst path per block and per path group "
             "(`timing_groups.rpt`: reg2reg, in2reg, reg2out); fast corner with the Cmin SPEF and the SDC's "
             "library references renamed: hold; no OCV, no crosstalk"],
            ["Outcome", "a run is *met* when PrimeTime setup WNS (worst negative slack) and hold WNS on both "
             "corners are >= 0 (full precision), PrimeTime reports no design-rule violation, the router reports "
             "0 DRC violations and 0 open nets, `verify_pg_nets` finds no floating shape or pin and `verify_lvs` "
             "no open, short or minimum-area error (`pnr/parse_pnr.py`, `run_outcome`)"],
        ]))
        w("")

    # ---------------------------------------------------------------- design rules
    if cols:
        w("## Design rules and hold")
        w("")
        caps = {}
        for c in cols:
            rpt = RESULTS_DIR / "raw" / "ladder" / f"{c['config']}_{round(float(common) * 1000)}ps" / "pt" / \
                "reports" / "timing_min_fast.rpt"
            if rpt.exists():
                found = re.findall(r"^\s+clk \(net\)\s+\d+\s+([\d.]+)", rpt.read_text(), re.M)
                if len(found) == 2:
                    caps[c["config"]] = found
        drv1 = next((p for p in probes if p["probe"] == "margin: drv_scale1"), {})
        hold0 = next((p for p in probes if p["probe"] == "margin: hold_margin0"), {})
        drv_txt = ("With the library limits IC Compiler leaves violations that PrimeTime reports: probe "
                   f"`drv_scale1` below ends with {drv1.get('pt_max_cap_violations')} max-capacitance and "
                   f"{drv1.get('pt_max_tran_violations')} max-transition violations in PrimeTime"
                   if drv1 and (drv1.get("pt_max_cap_violations", "0") != "0"
                                or drv1.get("pt_max_tran_violations", "0") != "0")
                   else "In probe `drv_scale1` below, with the library limits in IC Compiler, PrimeTime finds "
                        f"{drv1.get('pt_max_cap_violations', '?')} max-capacitance and "
                        f"{drv1.get('pt_max_tran_violations', '?')} max-transition violations on that netlist, "
                        "so the scaled limits are a margin this run did not need" if drv1 else "")
        hold_txt = (f"Fixing hold to zero slack in its own view (probe `hold_margin0` below), IC Compiler leaves "
                    f"a fast-corner hold slack of {hold0.get('hold_fast_wns_ns')} ns in PrimeTime"
                    + (", a violation" if hold0.get("hold_fast_wns_ns", "0").startswith("-") else
                       ", no violation on that netlist")
                    if hold0 else "")
        w("PrimeTime computes a net's capacitance for the max-capacitance check with the upper end of each "
          "receiving pin's `rise_capacitance_range`/`fall_capacitance_range` in the Liberty library; IC "
          "Compiler's check uses the nominal pin capacitance, which is lower. " + (drv_txt + ". " if drv_txt else "")
          + f"The flow lets IC Compiler fix max capacitance to {cols[0]['icc_max_cap_scale']} and max transition "
          f"to {cols[0]['icc_max_tran_scale']} of the library limits (scaled in IC Compiler's memory; the .db "
          "files are untouched), and PrimeTime checks the unscaled limits. For hold, PrimeTime times the launch "
          "clock with the lower and the capture clock with the upper ends of those ranges"
          + (" (the clock input net carries " + "; ".join(f"{a} fF on the launch and {b} fF on the capture side "
                                                         f"in {k}" for k, (a, b) in caps.items())
             + ", `raw/ladder/<run>/pt/reports/timing_min_fast.rpt`)" if caps else "")
          + ". " + (hold_txt + ". " if hold_txt else "") + "The flow fixes hold with a "
          f"{cols[0]['icc_hold_uncertainty_ns']} ns hold uncertainty in IC Compiler; PrimeTime signs off with "
          "none.")
        w("")
        margin_rows = [p for p in probes if p["probe"].startswith("margin")]
        if margin_rows:
            w("Each margin removed once, the rest of the flow unchanged (`probes.csv`, `pnr/probe_flow.py`):")
            w("")
            w(table(["Probe", "Netlist", "Period (ns)", "Setup WNS (ns)", "Hold WNS slow / fast (ns)",
                     "PT max cap / tran viol.", "Cell area (um^2)", "Outcome"],
                    [[f"`{p['probe'].split(': ')[1]}`: {p['description']}", f"`{p.get('netlist', '')}`",
                      p.get("period_ns", ""), p.get("setup_wns_ns", ""),
                      f"{p.get('hold_wns_ns', '')} / {p.get('hold_fast_wns_ns', '')}",
                      f"{p.get('pt_max_cap_violations', '')} / {p.get('pt_max_tran_violations', '')}",
                      p.get("cell_area_um2", ""), p["outcome"]] for p in margin_rows]))
            w("")
        w(table(["", *names], [
            ["PrimeTime max capacitance / max transition violations", *[
                f"{c['pt_max_cap_violations']} / {c['pt_max_tran_violations']}" for c in cols]],
            ["IC Compiler design-rule violations (scaled limits)", *[c["icc_drv_violating_nets"] for c in cols]],
            ["Hold WNS slow / fast corner (ns)", *[f"{c['hold_wns_ns']} / {c['hold_fast_wns_ns']}" for c in cols]],
            ["Worst fast-corner hold path", *[f"`{c['hold_fast_start']}` -> `{c['hold_fast_end']}`" for c in cols]],
        ]))
        w("")
        w(f"Campaign `ladder` at {common} ns (`pnr_summary.csv`).")
        w("")

    # ---------------------------------------------------------------- PG
    pg_rows = [p for p in probes if p["probe"].startswith("power plan")]
    if pg_rows:
        w("## Power plan")
        w("")

        def probe(name):
            return next((x for x in pg_rows if x["probe"] == f"power plan: {name}"), {})
        s6, s4, s2, v9s, v9r = (probe(n) for n in ("straps_m6", "straps_m4", "straps_m2", "v9tf_straps_m6",
                                                    "v9tf_ring_m6"))
        w("A ring with vertical strap pairs across the core is the usual minimum. With the EDK's default "
          "technology file IC Compiler drops the stacked power vias between the M1 rails and a strap layer "
          f"above M2 (PGRT-030 warnings: {s6.get('dropped_power_vias_PGRT-030', '?')} with M6 straps, "
          f"{s4.get('dropped_power_vias_PGRT-030', '?')} with M4 straps), so the rails float; straps on M2 "
          f"itself leave {s2.get('route_drc_violations', '?')} routing DRC violations and "
          f"{s2.get('lvs_short_nets', '?')} shorted nets in the busiest signal layer; the EDK's older technology "
          f"file (v9) leaves {v9s.get('route_drc_violations', '?')} routing DRC violations with straps, "
          f"{v9r.get('route_drc_violations', '?')} without. The flow therefore uses rails plus a core ring only, "
          "which connects every rail with a single via layer. Each variant below is the complete flow (with its "
          "implementation margins) on the netlist named in `probes.csv`:")
        w("")
        w(table(["Variant", "Dropped power vias", "Floating power shapes / pins", "Routing DRCs", "LVS opens / shorts",
                 "Outcome"],
                [[f"`{p['probe'].split(': ')[1]}`: {p['description']}", p.get("dropped_power_vias_PGRT-030", ""),
                  f"{p.get('pg_floating_shapes', '')} / {p.get('pg_floating_pins', '')}",
                  p.get("route_drc_violations", ""),
                  f"{p.get('lvs_open_nets', '')} / {p.get('lvs_short_nets', '')}", p["outcome"]]
                 for p in pg_rows]))
        w("")
        widest = max((float(c["core_width_um"]) for c in cols), default=0.0)
        w("No IR-drop or electromigration analysis was run. Each rail is fed from both ends and is as long as "
          f"the core is wide (at most {widest:.0f} um here); the plan is adequate for a structural comparison, "
          "not a sign-off power grid.")
        w("")

    # ---------------------------------------------------------------- ladder
    w("## Clock ladder")
    w("")
    if achieved:
        steps = json.loads((RESULTS_DIR / "raw" / "ladder" / "campaign.json").read_text())["ladder_ps"] \
            if (RESULTS_DIR / "raw" / "ladder" / "campaign.json").exists() else []
        w("Each ladder run synthesises the configuration at the ladder period and places and routes that "
          "netlist. The walk starts at 1.900 ns, the synthesis track's common clock, goes down the declared "
          f"ladder ({', '.join(f'{p / 1000:.1f}' for p in steps)} ns) while runs close and up while they fail. "
          "*Achieved* is the fastest closing ladder period with a failing run on the next step below it (or the "
          "bottom of the ladder); the *common* period is the fastest ladder period at which all five close. "
          "Every run is a row of `pnr_summary.csv`, failed ones included. Campaign `ladder` is the flow as "
          f"described above (implementation margin {main_ach[0]['impl_margin_ns'] if main_ach else ''} ns); "
          "campaign `ladder_nomargin` is the same flow with the setup margin set to 0 (see Implementation "
          "margin), a probe of how sensitive the flow is rather than a second set of clock limits (Findings). `Why not met` gives the deciding slack to the femtosecond; *syn WNS* is Design Compiler's "
          "worst slack of the same netlist.")
        w("")
        for camp in dict.fromkeys(r["campaign"] for r in current if r["campaign"].startswith("ladder")):
            runs = [r for r in current if r["campaign"] == camp]
            w(f"Campaign `{camp}` (`pnr_summary.csv`):")
            w("")
            w(table(["Config", "Period (ns)", "Outcome", "Setup WNS (ns)", "reg2reg / in2reg WNS (ns)",
                     "syn WNS (ns)", "Hold WNS slow / fast (ns)", "PT max cap / tran viol.", "Routing DRCs",
                     "Cell area (um^2)", "Why not met"],
                    [[r["config"], r["period_constraint_ns"], r["outcome"],
                      r.get("setup_wns_ns", ""), f"{r.get('reg2reg_wns_ns', '')} / {r.get('in2reg_wns_ns', '')}",
                      r.get("syn_worst_slack_ns", ""),
                      f"{r.get('hold_wns_ns', '')} / {r.get('hold_fast_wns_ns', '')}",
                      f"{r.get('pt_max_cap_violations', '')} / {r.get('pt_max_tran_violations', '')}",
                      r.get("route_drc_violations", ""), r.get("area_std_cells_um2", ""),
                      "" if r["met"] == "yes" else r["outcome_reason"]] for r in runs]))
            w("")
        w("Achieved clock (`achieved_clock.csv`):")
        w("")
        w(table(["Campaign", "Config", "Margin (ns)", "Post-route achieved (ns)", "MHz", "Setup / hold slow / hold fast "
                 "WNS there (ns)", "Worst group there", "Failing below (ns)", "With tool noise (ns)", "Status",
                 "Post-synthesis achieved / failing below (ns)", "Clock degradation", "Common period (ns)"],
                [[a["campaign"], a["config"], a["impl_margin_ns"], a["achieved_period_ns"], a["achieved_freq_mhz"],
                  f"{a['setup_wns_there_ns']} / {a['hold_wns_there_ns']} / {a['hold_fast_wns_there_ns']}",
                  a.get("crit_group_there", ""), a["first_failing_below_ns"],
                  range_text(a).replace(" ns", ""),
                  a.get("clock_status", ""),
                  f"{a['post_synth_achieved_period_ns']} / {a['post_synth_first_fail_below_ns']}"
                  if a["post_synth_achieved_period_ns"] else "not used (see below)",
                  f"{a['clock_degradation_min_pct']} to {a['clock_degradation_max_pct']} %"
                  if a["clock_degradation_max_pct"] else ("none: flow-limited" if a.get("clock_status", "")
                                                          .startswith("flow-limited") else ""),
                  a["common_period_ns"]] for a in achieved]))
        w("")
        if any(a.get("failing_stages_failing_below") for a in achieved):
            w("What fails one ladder step below the achieved period (`achieved_clock.csv`; stages as the synthesis "
              "track classifies endpoints, worst slack per stage in ns; post-route from PrimeTime's "
              "`report_constraint -all_violators` on the slow corner, *DC same netlist* from Design Compiler's on "
              "the netlist that run placed, *results/synth* the synthesis track's limiter at its own first "
              "failing period):")
            w("")
            w(table(["Campaign", "Config", "Failing below (ns)", "Post-route failing stages", "Post-route class",
                     "DC same netlist", "results/synth first failing (ns)", "results/synth stage (class)"],
                    [[a["campaign"], a["config"], a["first_failing_below_ns"],
                      readable_stages(a["failing_stages_failing_below"]), a["limiting_class_failing_below"],
                      readable_stages(a["syn_failing_stages_failing_below"])
                      or ("met" if a["syn_met_failing_below"] == "yes" else ""),
                      a["post_synth_first_fail_below_ns"],
                      f"{a['post_synth_limiting_stage_at_first_fail']} ({a['post_synth_limiting_class_at_first_fail']})"
                      if a.get("post_synth_limiting_stage_at_first_fail") else "not used"]
                     for a in achieved if a["first_failing_below_ns"]]))
            w("")
        sources = sorted({a["post_synth_source"] for a in achieved if a.get("post_synth_source")})
        w("Post-synthesis achieved periods (column `post_synth_source` says where each comes from): "
          + " ".join(f"{s}." for s in sources) + " A true post-route limit lies between the failing and the "
          "achieved ladder period, a true post-synthesis limit between its failing and achieved period; the "
          "degradation columns (`clock_degradation_min_pct`, `clock_degradation_max_pct`) are the extremes of "
          "that bracket, not a measurement of one number, and are left empty for a flow-limited row "
          "(`clock_status`: a failing step whose netlist another campaign closes at the same period). *With tool "
          "noise* (`achieved_range_ns`) widens the achieved period by one ladder step downwards when the run one "
          "step below fails setup by no more than the measured noise (`tool_noise_setup_ns`), and upwards when "
          "the closing run's setup or hold slack is no larger than the noise (`tool_noise_setup_ns`, "
          "`tool_noise_hold_ns`; see Tool noise).")
        above = []
        for a in achieved:
            if not a["achieved_period_ns"]:
                continue
            above += [r for r in current if r["campaign"] == a["campaign"] and r["config"] == a["config"]
                      and r["met"] == "no" and float(r["period_constraint_ns"]) > float(a["achieved_period_ns"])]
        if above:
            w("")
            w("Not monotonic: " + "; ".join(
                f"{r['config']} in `{r['campaign']}` closes at "
                f"{next(a['achieved_period_ns'] for a in achieved if a['campaign'] == r['campaign'] and a['config'] == r['config'])}"
                f" ns but fails at {r['period_constraint_ns']} ns "
                + (f"by {-1000 * float(r['setup_wns_exact_ns']):.1f} ps" if r.get("setup_wns_exact_ns")
                   else f"({r['outcome']})")
                for r in above) + " (`setup_wns_exact_ns`). Near zero slack a 100 ps longer period, with its own "
              "netlist and placement, can end on either side of zero; the common period is therefore searched "
              "upwards from the slowest achieved period until all configurations close at the same period "
              "(`raw/<campaign>/campaign.json`, `common_attempts`)"
              + "".join(f"; campaign `{camp}` found none up to the end of the ladder"
                        for camp in dict.fromkeys(a["campaign"] for a in achieved if not a["common_period_ns"]))
              + ".")
        unfinished = [r for r in current if r["outcome"].startswith("failed (icc)")]
        if unfinished:
            w("")
            w("IC Compiler did not finish " + "; ".join(
                f"{r['config']} at {r['period_constraint_ns']} ns (campaign `{r['campaign']}`): {r['outcome_reason']}"
                + (f", in step `{r['icc_last_step']}` after {r['icc_dr_iterations']} detail-routing iterations of the "
                   f"signal nets, with {int(r['icc_route_violations_first']):,} routing violations after the first "
                   f"complete iteration and {int(r['icc_route_violations_last']):,} after the last (fewest "
                   f"{int(r['icc_route_violations_min']):,}"
                   if r.get("icc_last_step") and r.get("icc_route_violations_last") != "" else "")
                + ")" * bool(r.get("icc_last_step") and r.get("icc_route_violations_last") != "")
                for r in unfinished)
              + " (`icc_last_step`, `icc_route_violations_last`; `raw/<campaign>/<run>/icc/progress.txt`). Such a run "
                "counts as not met; it is a router that did not converge on that netlist, not a timing result.")
        w("")
        # ------------------------------------------------------------ margin
        closure = [p for p in probes if p["probe"].startswith("timing closure")]
        w("## Implementation margin")
        w("")
        nm = [float(r["icc_setup_wns_with_margin_ns"]) for r in current
              if r["campaign"] == "ladder_nomargin" and r.get("icc_setup_wns_with_margin_ns")]
        pt = [float(r["setup_wns_ns"]) for r in current
              if r["campaign"] == "ladder_nomargin" and r.get("setup_wns_ns")]
        if nm and pt:
            w("IC Compiler optimises towards zero slack in its own view, and at a relaxed period it gives the "
              "slack back as area (`area_std_cells_um2` falls as the period grows). Without a setup margin its "
              f"final post-route view of setup slack is {min(nm):.3f} to {max(nm):.3f} ns "
              "(`icc_setup_wns_with_margin_ns`, campaign `ladder_nomargin`, 10 ps resolution), and PrimeTime finds "
              f"{min(pt):.3f} to {max(pt):.3f} ns on the same layouts (`setup_wns_ns`): the runs end within a few "
              "tens of ps of zero on either side, and which side decides the outcome (see Findings, Without the "
              "margin, and Tool noise). "
              + ("Extra post-route optimisation moves the slack but does not close the run either (`probes.csv`, "
                 "timing-closure probes below). " if closure and all(p["outcome"] != "met" for p in closure) else
                 "The timing-closure probes below show what extra post-route optimisation does. ")
              + "The flow therefore "
              "lets IC Compiler optimise to the SDC's 0.05 ns setup uncertainty plus a declared margin "
              "(`impl_margin_ns`, column `icc_setup_uncertainty_ns`); PrimeTime signs off with the SDC's 0.05 ns. "
              "This is common practice (implementation tools are over-constrained against sign-off), and the "
              "margin is the only difference between campaigns `ladder`, `ladder_nomargin` and `perturb_*`.")
            w("")
        if closure:
            w(table(["Probe", "Period (ns)", "PrimeTime setup WNS (ns)", "Hold WNS slow / fast (ns)",
                     "PT max cap / tran viol.", "Cell area (um^2)", "Routing DRCs", "Outcome"],
                    [[f"`{p['probe'].split(': ')[1]}`: {p['description']}", p.get("period_ns", ""),
                      p.get("setup_wns_ns", ""), f"{p.get('hold_wns_ns', '')} / {p.get('hold_fast_wns_ns', '')}",
                      f"{p.get('pt_max_cap_violations', '')} / {p.get('pt_max_tran_violations', '')}",
                      p.get("cell_area_um2", ""), p.get("route_drc_violations", ""), p["outcome"]] for p in closure]))
            w("")
            w(f"Netlist of the closure probes: `{closure[0].get('netlist', '')}`, placed and routed at the period "
              "in the table (`probes.csv`, columns `netlist`, `period_ns`).")
            w("")

    # ---------------------------------------------------------------- common
    if cols:
        w(f"## The five designs at the common period, {float(common):.3f} ns")
        w("")

        def row(label, key, fmt=lambda v: v):
            return [label] + [fmt(c.get(key, "")) if c.get(key, "") != "" else "" for c in cols]
        w(f"All values from `pnr_summary.csv`, campaign `ladder`, period {common} ns.")
        w("")
        w(table(["", *names], [
            row("Outcome", "outcome"),
            row("Initiation interval (cycles per transform)", "config", lambda v: next(
                (p["ii"] for p in power if p["config"] == v), "")),
            ["Setup WNS / TNS (ns)", *[f"{c['setup_wns_ns']} / {c['setup_tns_ns']}" for c in cols]],
            ["Setup WNS reg2reg / in2reg / reg2out (ns)",
             *[f"{c['reg2reg_wns_ns']} / {c['in2reg_wns_ns']} / {c['reg2out_wns_ns']}" for c in cols]],
            ["Hold WNS slow / fast corner (ns)", *[f"{c['hold_wns_ns']} / {c['hold_fast_wns_ns']}" for c in cols]],
            ["PrimeTime max capacitance / max transition violations",
             *[f"{c['pt_max_cap_violations']} / {c['pt_max_tran_violations']}" for c in cols]],
            ["Die (um x um)", *[f"{c['die_width_um']} x {c['die_height_um']}" for c in cols]],
            row("Die area (um^2)", "die_area_um2", um),
            ["Core (um x um)", *[f"{c['core_width_um']} x {c['core_height_um']}" for c in cols]],
            row("Core area (um^2)", "core_area_um2", um),
            row("Placement utilisation (%)", "placement_util_pct"),
            row("Standard-cell area (um^2)", "area_std_cells_um2", um),
            row("Post-synthesis cell area of the netlist (um^2)", "syn_area_total_cell_um2", um),
            row("Area growth in place and route", "area_growth_vs_syn_pct", lambda v: f"{v} %"),
            ["Area growth without the setup margin (`ladder_nomargin`)",
             *[f"{nm_common[c['config']]['area_growth_vs_syn_pct']} %" if c["config"] in nm_common
               and nm_common[c["config"]].get("area_growth_vs_syn_pct") else "" for c in cols]],
            row("Combinational excl. buf/inv (um^2)", "area_comb_excl_bufinv_um2", um),
            row("Buffers/inverters, not clock (um^2)", "area_bufinv_um2", um),
            row("Sequential (um^2)", "area_seq_um2", um),
            row("Clock-tree buffers (um^2)", "area_clock_tree_um2", um),
            row("Fillers, not in the cell area (um^2)", "area_filler_um2", um),
            row("Datapath u_dp (um^2)", "area_datapath_um2", um),
            row("Trig engine without ROM (um^2)", "area_trig_engine_um2", um),
            row("ROM copy u_rom_a (um^2)", "area_rom_a_um2", um),
            row("ROM copy u_rom_b (um^2)", "area_rom_b_um2", um),
            row("Rotator u_rot (um^2)", "area_rotator_um2", um),
            row("Top-level cells (um^2)", "area_top_um2", um),
            row("Cells (excl. fillers)", "total_cells", um),
            row("Flip-flops", "ff_count", um),
            row("Clock-tree buffers", "clock_tree_cells"),
            row("Filler cells", "filler_cells", um),
            row("Signal wire length (um)", "wirelength_um", um),
            *[row(f"  on {m} (um)", f"wl_{m}_um", um) for m in [f"M{i}" for i in range(1, 10)]],
            row("Vias", "via_count", um),
            row("Clock sinks", "clock_sinks"),
            row("Clock skew, PrimeTime (ns)", "clock_skew_ns"),
            ["Clock insertion delay min / max (ns)",
             *[f"{c['clock_insertion_min_ns']} / {c['clock_insertion_max_ns']}" for c in cols]],
            row("Critical path start", "crit_start", lambda v: f"`{v}`"),
            row("Critical path end", "crit_end", lambda v: f"`{v}`"),
            row("Its path group", "crit_group"),
            row("Block with most of its delay", "crit_block", lambda v: BLOCK_NAMES.get(v, v)),
            row("Data path delay (ns)", "crit_data_path_ns"),
            row("Wire RC propagation delay on it (ns)", "crit_net_rc_delay_ns"),
            row("  share of the data path (%)", "crit_net_rc_delay_share_pct"),
            row("Data path delay without wire R and C (ns)", "crit_data_path_nowire_ns"),
            row("Interconnect cost on the path, load and RC (ns)", "crit_wire_delay_ns"),
            row("  share of the data path (%)", "crit_wire_delay_share_pct"),
            ["Wire / pin capacitance driven along the path (fF)",
             *[f"{c['crit_wire_cap_ff']} / {c['crit_pin_cap_ff']}" for c in cols]],
            row("Slack at the endpoint without wires (ns)", "crit_slack_nowire_ns"),
            row("Worst setup slack ending in the datapath (ns)", "dp_worst_setup_slack_ns"),
            row("Worst setup slack ending in the trig engine (ns)", "trig_worst_setup_slack_ns"),
            row("Worst setup slack ending in the rotator (ns)", "rot_worst_setup_slack_ns"),
            ["Routing DRCs / open nets", *[f"{c['route_drc_violations']} / {c['route_open_nets']}" for c in cols]],
            ["Floating power shapes / pins", *[f"{c['pg_floating_shapes']} / {c['pg_floating_pins']}" for c in cols]],
            ["LVS opens / shorts / minimum-area errors",
             *[f"{c['lvs_open_nets']} / {c['lvs_short_nets']} / {c.get('lvs_area_errors', '')}" for c in cols]],
            ["Clock root net from the ideal clk port: capacitance (fF) / loads / flip-flops among them",
             *[f"{c.get('clock_root_net_cap_ff', '')} / {c.get('clock_root_net_loads', '')} / "
               f"{c.get('clock_root_net_flip_flops', '')}" for c in cols]],
            row("Vectorless power, dynamic + leakage (uW), *estimate*", "est_power_total_uw", um),
            row("  of which clock network (uW), *estimate*", "est_power_clock_network_uw", um),
        ]))
        w("")
        w("Interconnect rows: PrimeTime, slow corner, `pt/reports/interconnect.rpt` of each run under `raw/`. "
          "*Wire RC propagation delay* sums the delay increments at the cell input pins (the RC of the wires "
          "alone); *interconnect cost* is the data-path delay of the same path (same pins) minus its delay with "
          "zero resistance and capacitance on every net, i.e. the wires' RC plus the slower cells that drive the "
          "wire capacitance. Without wires the clock nets lose their load too, so the slack without wires also "
          "contains a changed clock skew. *reg2reg*, *in2reg*, *reg2out*: the worst setup path from a register "
          "to a register, from a data input port (input delay 0.2 x period) to a register, and from a register "
          "to an output port (`pt/reports/timing_groups.rpt`).")
        w("")

        # ------------------------------------------------------------ comparison
        w("## Post-route against post-synthesis")
        w("")
        for c in cols:
            a = next(x for x in main_ach if x["config"] == c["config"])
            syn_clock = (f"{a['post_synth_achieved_period_ns']} ns post-synthesis -> "
                         if a["post_synth_achieved_period_ns"] else "")
            w(f"- **{c['config']}**: standard-cell area {c['syn_area_total_cell_um2']} -> {c['area_std_cells_um2']} um^2 "
              f"({c['area_growth_vs_syn_pct']} %) at {common} ns; achieved clock {syn_clock}"
              f"{a['achieved_period_ns']} ns post-route; worst path at the common period "
              f"`{c['crit_start']}` -> `{c['crit_end']}` ({stage_of(c['crit_end'])}, {c['crit_group']}, slack "
              f"{c['setup_wns_ns']} ns; post-synthesis at {c['syn_period_ns']} ns: `{c['syn_crit_start']}` -> "
              f"`{c['syn_crit_end']}`, {stage_of(c['syn_crit_end'])}, slack {c['syn_worst_slack_ns']} ns); "
              f"interconnect {c['crit_wire_delay_share_pct']} % of its {c['crit_data_path_ns']} ns data path, wire "
              f"RC alone {c['crit_net_rc_delay_share_pct']} %.")
        w("")
        met_syn = [float(r["syn_worst_slack_ns"]) for r in current if r.get("syn_met") == "yes"]
        near_zero = sum(1 for s in met_syn if s < 0.005)
        w("Design Compiler optimises a netlist until its own worst slack reaches zero at the period it is "
          f"given and then stops: of the {len(met_syn)} netlists that met timing in synthesis, {near_zero} did so "
          f"with less than 5 ps of slack (all with {min(met_syn):.3f} to {max(met_syn):.3f} ns, "
          "`syn_worst_slack_ns`), so post-synthesis slack says nothing about which design is faster, and its "
          "worst path at a period it meets is one of many "
          "paths at that slack, not the one that limits the clock (see What gives way first and the table "
          "under Clock ladder); the clock ranking comes from the ladders. The post-route "
          "timing differs from the synthesis view in three measured ways: extracted wires instead of a "
          "wire-load model, a propagated clock with skew (`clock_skew_ns`), and the cells IC Compiler sizes up "
          "or adds (area growth). The comparison does not split the achieved-clock difference among them.")
        w("")
        def block(c, key):
            """Block area; 0 where the design has no such block (the rotators' u_dp is empty)."""
            return um(c.get(key) or 0)
        w(table(["Block (um^2)", *[f"{n} syn" for n in names], *[f"{n} layout" for n in names]], [
            ["Datapath u_dp", *[block(c, 'syn_area_datapath_um2') for c in cols],
             *[block(c, 'area_datapath_um2') for c in cols]],
            ["Trig engine without ROM", *[block(c, 'syn_area_trig_engine_um2') for c in cols],
             *[block(c, 'area_trig_engine_um2') for c in cols]],
            ["ROM copies a + b", *[f"{float(c['syn_area_rom_a_um2']) + float(c['syn_area_rom_b_um2']):,.0f}"
                                   if c["syn_area_rom_a_um2"] else "0" for c in cols],
             *[f"{float(c['area_rom_a_um2']) + float(c['area_rom_b_um2']):,.0f}" if c["area_rom_a_um2"] else "0"
               for c in cols]],
            ["Rotator u_rot", *[block(c, 'syn_area_rotator_um2') for c in cols],
             *[block(c, 'area_rotator_um2') for c in cols]],
            ["Clock-tree buffers", *["" for c in cols], *[um(c['area_clock_tree_um2']) for c in cols]],
        ]))
        w("")
        if synth_ref["same_rtl"]:
            synth_csv = REPO_ROOT / "results" / "synth" / "synth_summary.csv"
            track = {(r["config"], r["period_constraint_ns"]): r for r in read_csv(synth_csv)}
            same = [c["config"] for c in cols if (c["config"], c["syn_period_ns"]) in track
                    and track[(c["config"], c["syn_period_ns"])]["area_total_cell_um2"] == c["syn_area_total_cell_um2"]
                    and track[(c["config"], c["syn_period_ns"])]["worst_slack_ns"] == c["syn_worst_slack_ns"]]
            w("The synthesised netlists are those of the synthesis track where it synthesised the same period: "
              "cell area and worst slack of " + (joined(same) if same else "none of the designs")
              + f" at {cols[0]['syn_period_ns']} ns equal `results/synth/synth_summary.csv` to the last digit "
              "(`pnr/check_pnr.py`, check 3c, which compares every such run).")
        else:
            w("The synthesised netlists are not compared with `results/synth/` here: " + synth_ref["note"] + ".")
        w("")
        w("Post-synthesis block areas are DC's `report_area -hierarchy` of the placed netlist (`syn_area_*`); "
          "layout block areas count every cell by its hierarchical name, with the clock-tree buffers and the "
          "top-level buffers and inverters separate (`area_*`).")
        w("")

    # ---------------------------------------------------------------- power
    if pw:
        prow = [pw[n] for n in names if n in pw]
        p0 = prow[0]
        w("## Power and energy per transform")
        w("")
        w("`power.csv`, `pnr/power_pnr.py`, `pnr/pt_power.tcl`. Stimulus: " + p0["stimulus"] + ", the stimulus "
          "of the gate-level track's power estimates (`syn/gls/power.py`, workload stream). The routed netlist "
          "is simulated with the slow-corner delays of its SDF (" + p0["sdf_corner"] + ") on the project's "
          "harness, from unknown register values and with the in_ready probe off as in `gls.csv`; its events are "
          "checked against the integer oracle, and the same run is repeated with the switching activity of the "
          "routed netlist recorded as SAIF over a window from the acceptance of request ceil(latency / II) (the "
          "pipeline is full) to the acceptance of the last request: a whole number of initiation intervals, "
          "each with one input and one output transfer. PrimePower (PrimeTime " + p0["pt_version"] + ", "
          "averaged mode) then reads the routed netlist, IC Compiler's Cmax parasitics, the slow-corner library "
          + p0["library"] + ", the run's SDC with a propagated clock and the SAIF. Energy per transform = total "
          "power x clock period x II (II = initiation interval, clock cycles between two accepted requests).")
        w("")
        w(table(["", *[p["config"] for p in prow]], [
            ["Clock period (ns) / II (cycles)", *[f"{p['period_constraint_ns']} / {p['ii']}" for p in prow]],
            ["SAIF window: cycles / transforms", *[f"{p['window_cycles']} / {p['window_transforms']}" for p in prow]],
            ["Stream: accepted / mismatches", *[f"{p['stream_accepted']} / {p['stream_mismatches']}" for p in prow]],
            ["Nets annotated from the SAIF", *[f"{p['saif_nets_annotated']} of {p['nets']}" for p in prow]],
            ["Total power (uW)", *[um(p["power_total_uw"]) for p in prow]],
            ["  internal / switching / leakage (uW)", *[f"{um(p['power_internal_uw'])} / {um(p['power_switching_uw'])}"
                                                       f" / {um(p['power_leakage_uw'])}" for p in prow]],
            ["  clock network (uW)", *[um(p["power_clock_network_uw"]) for p in prow]],
            ["  multiplier datapath u_dp (uW)", *[um(p["power_datapath_uw"]) for p in prow]],
            ["  trig engine u_trig (uW)", *[um(p["power_trig_engine_uw"]) for p in prow]],
            ["  rotator u_rot (uW)", *[um(p["power_rotator_uw"]) for p in prow]],
            ["  top level, incl. clock-tree buffers there (uW)", *[um(p["power_top_level_uw"]) for p in prow]],
            ["**Energy per transform (pJ)**", *[f"**{p['energy_per_transform_pj']}**" for p in prow]],
            ["  dynamic / leakage (pJ)", *[f"{p['dynamic_energy_per_transform_pj']} / "
                                          f"{p['leakage_energy_per_transform_pj']}" for p in prow]],
            ["  clock network (pJ)", *[p["clock_network_energy_per_transform_pj"] for p in prow]],
            ["  multiplier datapath (pJ)", *[p["datapath_energy_per_transform_pj"] for p in prow]],
            ["Vectorless estimate of IC Compiler (uW), for comparison", *[um(p["est_vectorless_total_uw"])
                                                                         for p in prow]],
            ["Clock root net from the ideal clk port (fF)", *[p.get("clock_root_net_cap_ff", "") for p in prow]],
            ["Not in the totals: clock root net switching (uW), *estimate*",
             *[p.get("est_excluded_clock_root_uw", "") for p in prow]],
            ["  per transform (pJ), *estimate*",
             *[p.get("est_excluded_clock_root_energy_per_transform_pj", "") for p in prow]],
            ["Not in the totals: data-input nets switching (uW), *estimate*",
             *[p.get("est_excluded_data_input_nets_uw", "") for p in prow]],
        ]))
        w("")
        w("Block rows come from `report_power -hierarchy` (three significant digits); the top level holds the "
          "clock-tree buffers IC Compiler placed there and the tie cells. The leakage is that of the slow corner "
          "at 125 C, where it is largest; a typical corner was not analysed. The window excludes the reset and "
          "the pipeline fill and drain. The *not in the totals* rows are nets driven by the block's input ports, "
          "to which PrimePower charges no switching power (it charges a net to its driving cell, and the clock "
          "port has none: an ideal source); they are estimated from each net's extracted capacitance and SAIF "
          "toggle rate with PrimePower's own factor (`port_nets.rpt` under `raw/<campaign>/<run>/power/`, "
          "`switching_v2_factor`) and are not added to any other number.")
        w("")

    # ---------------------------------------------------------------- repeat
    repeat = [r for r in current if r["campaign"] == "repeat"]
    if repeat:
        w("## Repeatability")
        w("")
        same, differ = [], []
        for r in repeat:
            ref = next((x for x in current if x["campaign"] == "ladder" and x["config"] == r["config"]
                        and x["period_constraint_ns"] == r["period_constraint_ns"]), None)
            if ref is None:
                continue
            cols_cmp = [k for k in r if k not in ("campaign",) and not k.endswith("_wall_s")
                        and (r[k] != "" or ref.get(k, "") != "")]     # as sensitivity.csv counts them
            diff = [k for k in cols_cmp if r[k] != ref.get(k)]
            (differ if diff else same).append((r["config"], r["period_constraint_ns"], diff, len(cols_cmp)))
        w("Campaign `repeat` reruns the common-period runs of campaign `ladder` from scratch (new RTL snapshot, "
          "synthesis, layout, sign-off) with the same scripts, while other tool jobs share the machine. Compared "
          "column by column with campaign `ladder` in `pnr_summary.csv`, wall-clock times excluded: "
          + "; ".join(f"{c} at {p} ns: {'all ' + str(n) + ' columns identical' if not d else 'differs in ' + str(len(d)) + ' of ' + str(n) + ' columns (' + ', '.join(f'`{k}`' for k in d[:8]) + (', ...' if len(d) > 8 else '') + ')'}"
                      for c, p, d, n in same + differ) + ".")
        if differ:
            w("")
            w(table(["Config", "Column", "ladder", "repeat"],
                    [[c, f"`{k}`", next(x for x in current if x["campaign"] == "ladder" and x["config"] == c
                                        and x["period_constraint_ns"] == p)[k],
                      next(x for x in repeat if x["config"] == c)[k]]
                     for c, p, d, n in differ for k in d
                     if k in ("setup_wns_ns", "hold_fast_wns_ns", "area_std_cells_um2", "syn_area_total_cell_um2",
                              "syn_worst_slack_ns", "wirelength_um", "total_cells", "outcome")]))
        w("")

    sens = read_csv("sensitivity.csv")
    pert = [s for s in sens if s["campaign"].startswith(parse_pnr.PERTURB_PREFIX)]
    if pert:
        if not repeat:
            w("## Repeatability")
            w("")
        w("Campaigns " + joined([f"`{c}`" for c in dict.fromkeys(s["campaign"] for s in pert)]) + " rerun the "
          "same common-period runs with IC Compiler's implementation margin 1 ps lower and higher, nothing else "
          "changed; the netlist is the same in every rerun (`same_netlist`, SHA-256). Differences against campaign "
          "`ladder` (`sensitivity.csv`):")
        w("")
        w(table(["Campaign", "Config", "Margin (ns)", "Same netlist", "Setup WNS ladder -> rerun (ns)",
                 "Setup change (ps)", "Fast hold change (ps)", "Cell area change (%)", "Wire length change (%)",
                 "Outcome ladder / rerun"],
                [[s["campaign"], s["config"], s["impl_margin_ns"], s["same_netlist"],
                  f"{float(s['ref_setup_wns_exact_ns']):.4f} -> {float(s['setup_wns_exact_ns']):.4f}",
                  s["setup_wns_delta_ps"], s["hold_fast_wns_delta_ps"], s["area_delta_pct"],
                  s["wirelength_delta_pct"], f"{s['ref_met']} / {s['met']}"] for s in sens]))
        w("")

    # ---------------------------------------------------------------- retired
    if retired:
        w("## Retired campaigns")
        w("")
        camps = list(dict.fromkeys(r["campaign"] for r in retired))
        w("Campaigns " + joined([f"`{c}`" for c in camps]) + " ran an earlier version of the flow scripts; they "
          "are kept as rows of `pnr_summary.csv` (column `flow`) with their raw reports under `raw/` and judged "
          "by the current outcome rule (`pnr/check_pnr.py` finds their scripts in the git history).")
        w("")

    # ---------------------------------------------------------------- figures
    figs = sorted(RESULTS_DIR.glob("layout_*.png"))
    if figs:
        w("## Layouts")
        w("")
        w("`layout_all.png` (1600 px wide, for a slide) and `layout_<config>.png` draw every placed standard "
          "cell of the common-period runs from IC Compiler's DEF, cell outlines from the LEF, coloured by block: "
          "the sine table engine of lut256 (its two ROM copies are labelled in `layout_lut256.png`), the CORDIC "
          "engine of fold14 and pipe14, the multiplier datapath, the rotator of rfold14 and rpipe14, the "
          "clock-tree buffers and the remainder (top-level cells); fillers are left out (the pale grey is the "
          "core area); short ticks on the die edge are the I/O pins. `layout_all.png` and "
          "`layout_all_routing.png` draw all five dies at one scale, each single-design image at 2.6 pixels "
          "per um; every image has a scale bar. Captions give each design's post-route cell and core area "
          "(`pnr_summary.csv`) and the period it closes at (`achieved_clock.csv`, campaign `ladder`); a note under "
          "`layout_all.png` (and a caption line of each single image) says what closing means: post-route "
          "sign-off on ss0p95v125c and ff1p16vn40c, with IC Compiler optimising to a setup margin over it. "
          "`layout_all_routing.png` shows routed signal wire length per 2 um x 2 um bin (all metal layers, from "
          "the DEF); its colour scale ends at the 99.5th percentile of the bins. Drawing data: "
          "`placement/<config>_<period>ps.json.gz` (cell rectangles, block, pins, wire density; the DEF itself "
          "is not committed). `pnr/render_layout.py` redraws them.")
        w("")
        w("![layouts](layout_all.png)")
        w("")

    # ---------------------------------------------------------------- gls
    if gls:
        w("## Post-route functional check")
        w("")
        kinds = list(dict.fromkeys(g["simulation"] for g in gls))
        w("`gls.csv`, `pnr/gls_pnr.py`. Kind of simulation: " + "; ".join(kinds) + ". The project's harness "
          "(`tb/tb_park_core.sv`, `sim/rtlsim.py`, `sim/scoreboard.py`, the integer oracle `model/parkfx`, which "
          "dispatches on the configuration, so the rotators meet their own oracle) runs unchanged; the changes "
          "live in `build/` only: a copy of the testbench whose only change is its clock (the fixed 10 ns clock "
          "replaced by the run's period, starting high so the first rising edge comes a full period after time "
          "0), and a wrapper that delays every input but the clock by the SDC input delay (0.2 x period, an "
          f"inertial delay) and annotates the routed netlist with IC Compiler's SDF, whose triplets hold the "
          "fast-corner (min) and slow-corner (max) delays and timing-check limits. Every run passes "
          f"`{PROBE_OFF}` through the harness's run_args, which switches the testbench's in_ready probe off "
          "(docs/DESIGN.md 5): its pulse on `in_valid`, a fifth of the clock's high phase (0.1 x period), is "
          "shorter than the wrapper's input delay, which would filter it anyway. The rule the probe checks, "
          "that `in_ready` does not follow `in_valid` combinationally, is therefore not checked on the routed "
          "netlists; DESIGN.md 5 says where it is. No register is initialised: every simulation starts "
          "with all flip-flops unknown and leaves X through the testbench's reset only. VCS replaced the SDF's "
          "negative hold limits by 0 (`sdf_negative_hold_clamped`; no `+neg_tchk` in the harness's compile "
          "command), which makes the hold checks stricter. In the protocol scenario the testbench resets the core "
          "with transactions in flight; those are flushed by the reset by design (`flushed_by_reset`), so "
          "accepted = delivered + flushed.")
        w("")
        w(table(["Config", "Period (ns)", "Layout", "SDF corner", "Scenario", "Accepted", "Delivered",
                 "Flushed by reset", "Mismatches", "Lost / stale", "Latency (cycles)", "Timing-check violations",
                 "SDF annotated", "Result"],
                [[g["config"], g["period_constraint_ns"], g.get("run_role", ""), g.get("sdf_corner", ""),
                  g["scenario"],
                  g.get("accepted", ""), g.get("delivered", ""), g.get("flushed_by_reset", ""),
                  g.get("mismatches", ""), f"{g.get('lost', '')} / {g.get('stale', '')}",
                  g.get("latency_cycles", ""), g.get("timing_check_violations", ""), g.get("sdf_annotated", ""),
                  g["ok"]] for g in gls]))
        w("")

    # ---------------------------------------------------------------- run times
    if times:
        w("## Run times")
        w("")
        w("Wall-clock seconds on a shared 48-core machine that other jobs used at the same time, with several "
          "campaigns of this track side by side (each campaign's tool-process limit below; `run_times.csv`, per "
          "IC Compiler step there as well; campaign totals in `flow_record.txt`). A run is synthesis + IC "
          "Compiler + PrimeTime; synthesis is shared by the runs of a campaign at one period.")
        w("")
        trows = []
        for name in names:
            mine = [t for t in times if t["config"] == name and t.get("icc_wall_s")]
            if not mine:
                continue

            def mean(k):
                vals = [float(t[k]) for t in mine if t.get(k)]
                return f"{sum(vals) / len(vals):.0f}" if vals else ""
            trows.append([name, str(len(mine)), mean("syn_wall_s"), mean("icc_wall_s"), mean("pt_wall_s"),
                          f"{sum(float(t['run_wall_s']) for t in mine if t.get('run_wall_s')) / 60:.0f}"])
        w(table(["Config", "Runs", "Mean synthesis (s)", "Mean IC Compiler (s)", "Mean PrimeTime (s)",
                 "Layout and sign-off, all runs (min)"], trows))
        w("")
        walls = []
        for camp in campaigns:
            rec = RESULTS_DIR / "raw" / camp / "campaign.json"
            if rec.exists():
                invs = json.loads(rec.read_text()).get("invocations", [])
                runs = [t_ for t_ in times if t_["campaign"] == camp]
                tool_min = sum(float(t_["run_wall_s"]) for t_ in runs if t_.get("run_wall_s")) / 60
                syn_min = sum({(t_["config"], t_["period_constraint_ns"]): float(t_["syn_wall_s"])
                               for t_ in runs if t_.get("syn_wall_s")}.values()) / 60
                walls.append(f"`{camp}` " + " + ".join(f"{float(inv['wall_s']) / 60:.0f} min ({inv['jobs_limit']} tool "
                                                       f"processes at most, {inv['license_retries']} license retries)"
                                                       for inv in invs)
                             + f", its {len(runs)} runs {syn_min + tool_min:.0f} min of tool time")
        if walls:
            w("Campaign wall-clock times (`raw/<campaign>/campaign.json`, one entry per invocation of the runner; an "
              "invocation stopped before its end leaves none, so the tool time of the runs, from `run_times.csv`, "
              "synthesis included, is given as well): " + "; ".join(walls) + ".")
            w("")
        extra = []
        if gls:
            extra.append(f"post-route simulations {sum(float(g.get('wall_s') or 0) for g in gls) / 60:.0f} min "
                         f"(`gls.csv`, `wall_s`)")
        if power:
            extra.append(f"power streams and PrimePower {sum(float(p['simulation_wall_s']) + float(p['pt_wall_s']) for p in power) / 60:.0f} min "
                         f"(`power.csv`)")
        if probes:
            extra.append(f"probes {sum(float(p.get('wall_s') or 0) for p in probes) / 60:.0f} min of tool time "
                         f"(`probes.csv`, `wall_s`)")
        if extra:
            w("Beyond the campaigns: " + "; ".join(extra) + ".")
            w("")

    # ---------------------------------------------------------------- checks etc.
    w("## Checks")
    w("")
    w("`pnr/check_pnr.py` fails if a number of `pnr_summary.csv` or `power.csv` differs from what the parsers "
      "read from the committed raw reports in `raw/`, if `achieved_clock.csv` does not follow from the summary, "
      "the campaign record and `results/synth/` (by the same RTL rule), if runs of the current flow differ from "
      "this track's committed scripts (`pnr/icc_flow.tcl`, `pnr/pt_signoff.tcl`; SHA-256 in each "
      "`runner.json`) or from each other in tool versions, libraries, technology file, extraction corners, "
      "margins, floorplan targets or power plan, if their `syn/dc_synth.tcl` is no committed version, if a "
      "run's netlist was not synthesised at the period its campaign declares, if a campaign implemented other "
      "RTL than this checkout, if, where `results/synth/` describes the same RTL, a netlist synthesised at a "
      "period the synthesis track also ran differs from that run in cell area or worst slack, or in the "
      "netlist's SHA-256 where the synthesis track recorded one, if a row marked "
      "met has negative slack on either corner, PrimeTime design-rule violations, routing DRCs, opens, floating "
      "power shapes or LVS opens, shorts or minimum-area errors, if `sensitivity.csv` does not follow from the "
      "summary or a rerun placed another netlist, if re-rendering the committed placement data does not reproduce the PNGs "
      "byte for byte, if a post-route simulation or power stream failed or is missing, if a net lacks switching "
      "activity from the SAIF, if an achieved-period layout of campaign `ladder` was not simulated, or if any "
      "committed file names a site path, host, user or license server. "
      "`tests/test_pnr_flow.py` runs it in `make test` and tests the parsers on fixtures.")
    w("")
    w("## Limitations")
    w("")
    for item in [
        "**Two corners, no variation.** Setup and design rules on ss0p95v125c/Cmax, hold on ss0p95v125c/Cmax and "
        "ff1p16vn40c/Cmin. Not analysed: the fast library at 125 C (temperature inversion), typical corners, "
        "on-chip variation, crosstalk.",
        "**No sign-off DRC/LVS.** The routing DRC count is IC Compiler's own (`verify_zrt_route`, technology-file "
        "rules). The EDK ships sign-off rule decks for IC Validator and Hercules only, and neither tool is "
        "installed (Calibre is, but the EDK has no Calibre deck). `verify_lvs` is IC Compiler's connectivity "
        "check, not a layout-versus-schematic run. No antenna rules were loaded. No GDS was written.",
        "**Power plan.** Rails and a core ring only, no straps (see Power plan); no IR-drop or EM analysis.",
        "**Power is a tool estimate for one stimulus.** PrimePower on simulated activity at the slow corner "
        "(125 C leakage); random unit-disk vectors toggle more bits than slowly varying motor currents; the "
        "in_ready probe of the testbench is off in these simulations.",
        "**Ladder resolution.** 100 ps steps; achieved periods are upper bounds within one step, and the "
        "comparison with synthesis is a bracket (Clock ladder).",
        "**Margins.** Closing depends on IC Compiler's declared margins (setup, hold, design rules); the setup "
        "margin is removed over a whole ladder (`ladder_nomargin`) and moved by 1 ps at the common period "
        "(`perturb_*`), the hold margin and the design-rule scale removed once each (probes `hold_margin0`, "
        "`drv_scale1`); other values of them were not tried.",
        "**Tool variation.** A rerun with identical inputs gives identical results, but a change that should not "
        "matter (the margin 1 ps off) moves the slack by up to the tool noise of Findings, measured on ten runs "
        "at one period only; it is a lower bound. Clock differences between designs no larger than that, or "
        "decided by runs within it of zero slack, are not architectural.",
        "**Ideal clock source.** The clk port has no driving cell; the clock-tree size and the clock power "
        "exclude the root driver, and PrimePower charges no switching power to the port-driven root net (an "
        "estimate of it is given separately in `power.csv`).",
        "**Defaults only.** One configuration per architecture (N = 14, UNROLL = 1, 256 intervals) and the "
        "default `HOLD_COEF = 1`; the unrolled and precision variants of docs/DESIGN.md 9.4 were not placed.",
        "**Educational library.** SAED32 is not a production process; areas, delays and power compare the "
        "designs with each other only.",
    ]:
        w(f"- {item}")
    w("")
    w("## Files")
    w("")
    w(table(["File", "Contents"], [
        ["`pnr_summary.csv`", "one row per run (every campaign, failed runs included); `syn_netlist_sha256` "
         "is the placed netlist's SHA-256 without its date line, `failing_stages` / `syn_failing_stages` the "
         "stages whose endpoints fail setup after layout / after synthesis"],
        ["`achieved_clock.csv`", "per configuration and ladder campaign: achieved and common period, comparison "
         "with post-synthesis and where that comes from (`post_synth_source`), what fails one step below the "
         "achieved period after layout, in the same netlist after synthesis, and in results/synth"],
        ["`power.csv`", "post-route power and energy per transform of the common-period runs (PrimePower), and "
         "the estimated switching power of the port-driven nets PrimePower leaves out (`est_excluded_*`)"],
        ["`sensitivity.csv`", "the common-period runs rerun with identical inputs (`repeat`) and with the "
         "implementation margin 1 ps off (`perturb_*`), against campaign `ladder`: the tool noise"],
        ["`run_times.csv`", "wall-clock seconds per stage and per IC Compiler step of every run"],
        ["`probes.csv`, `probes_log.txt`", "tool-choice, power-plan, timing-closure and margin probes"],
        ["`gls.csv`, `gls_log.txt`, `gls_record.json`", "post-route gate-level simulation; the testbench it simulated (SHA-256)"],
        ["`flow_record.txt`", "tool versions, settings, exact commands, campaign wall times"],
        ["`raw/<campaign>/<run>/`", "scrubbed raw reports (DC, IC Compiler, PrimeTime, PrimePower), IC Compiler's "
         "cell table, runner record, power window record; long IC Compiler reports cut to their summary"],
        ["`raw/<campaign>/syn/<run>/`", "the synthesis record of the placed netlist: DC reports and "
         "`netlist_sha256.txt`"],
        ["`raw/<campaign>/campaign.json`, `rtl_hashes.json`", "campaign record (ladder walk) and the SHA-256 of "
         "the RTL it implemented"],
        ["`placement/*.json.gz`", "drawing data of the layout figures"],
        ["`layout_*.png`", "figures"],
    ]))
    w("")
    w("Not committed (in `build/pnr/`): Milkyway libraries, DEF, SPEF, SDF, SAIF and routed netlists.")
    w("")
    w("## Commands")
    w("")
    w("From the repository root, `make pnr` runs everything below in order (several hours); `make pnr-report` "
      "only the last four, from `build/pnr/`. Without `build/pnr/`, `make pnr-report` rewrites only "
      "`achieved_clock.csv` from the committed results and `results/synth/`, redraws, rewrites this README "
      "and checks: what a change of `results/synth/` needs. By hand, after `source env.sh`:")
    w("")
    w("```")
    w("python pnr/run_pnr.py ladder --fresh                     # the five defaults; --configs to choose")
    w("python pnr/run_pnr.py ladder --campaign ladder_nomargin --impl-margin-ns 0 --fresh")
    w("python pnr/run_pnr.py ladder --campaign repeat --at-common-of ladder --fresh")
    w("python pnr/run_pnr.py ladder --campaign perturb_m049 --at-common-of ladder --impl-margin-ns 0.049 --fresh")
    w("python pnr/run_pnr.py ladder --campaign perturb_m051 --at-common-of ladder --impl-margin-ns 0.051 --fresh")
    w("python pnr/probe_flow.py")
    w("python pnr/gls_pnr.py --random 4000")
    w("python pnr/power_pnr.py")
    w("python pnr/parse_pnr.py")
    w("python pnr/render_layout.py")
    w("python pnr/write_readme.py")
    w("python pnr/check_pnr.py")
    w("```")
    w("")
    w("A single run of any configuration, including one the manifest does not list: "
      "`python pnr/run_pnr.py run --config NAME --period-ns P [--arch A --lut-bits M --n-iter N] "
      "[--syn-period-ns S]`.")
    w("")
    (RESULTS_DIR / "README.md").write_text("\n".join(L))
    print("wrote results/pnr/README.md")


def _tradeoff_summary(pairs, ratio, eratio, at_ratio, main_ach) -> str:
    """Plain conclusions that hold for the measured ratios (each clause is checked against them)."""
    def period(table, name):
        row = table.get(name) if isinstance(table, dict) else next((a for a in table if a["config"] == name), None)
        return row["achieved_period_ns"] if row and row.get("achieved_period_ns") else "?"
    folds = [(a, b) for a, b, what in pairs if what.startswith("folding")]
    rots = [(a, b) for a, b, what in pairs if what.startswith("rotating")]
    out = []
    if folds and all(ratio(a, b, "area_std_cells_um2") < 1 < at_ratio(a, b) and eratio(a, b) > 1 for a, b in folds):
        out.append("Folding reduces the cell area but multiplies the time per transform by the II, so it loses "
                   "in area x II and in energy per transform")
    if rots and all(ratio(a, b, "area_std_cells_um2") < 1 and eratio(a, b) < 1 for a, b in rots):
        out.append("the rotator saves area and energy at both schedules; its achieved clock is "
                   + "; ".join(f"{a} {period(main_ach, a)} ns against {b} {period(main_ach, b)} ns" for a, b in rots)
                   + " (see Rotators for how firm that difference is)")
    return ("; ".join(out) + ".") if out else ""


def _layout_cost_text(closes: list[dict], ladder: list[dict]) -> str:
    """Whether Design Compiler met the period at which the layout of the same netlist first failed."""
    costs, coincide = [], []
    for a in closes:
        fail = next((r for r in ladder if r["config"] == a["config"]
                     and r["period_constraint_ns"] == a["first_failing_below_ns"]), None)
        if fail is None or not fail.get("syn_met"):
            continue
        (costs if fail["syn_met"] == "yes" else coincide).append(fail)

    def names(rows):
        return joined([f"{r['config']} at {r['period_constraint_ns']} ns" for r in rows])

    def slacks(rows):
        return ", ".join(r["syn_worst_slack_ns"] for r in rows)
    parts = []
    if costs:
        parts.append(f"Design Compiler met timing for {names(costs)} (synthesis slack {slacks(costs)} ns), so "
                     "there layout costs at least one ladder step")
    if coincide:
        parts.append(f"{'it' if costs else 'Design Compiler'} already failed for {names(coincide)} (synthesis "
                     f"slack {slacks(coincide)} ns), so there synthesis and layout give the same limit at the "
                     "ladder's resolution")
    if not parts:
        return ""
    return ("At the period where layout first fails, " + "; ".join(parts)
            + " (`syn_met`, `syn_worst_slack_ns` of the failing run).")


if __name__ == "__main__":
    main()
