"""Measured accuracy joined with synthesised area: the lowest-cost qualifying point per family.

Cost is the total cell area in ``results/synth/synth_summary.csv`` at the
common clock period of ``campaigns.csv``: campaign ``common`` for the
baseline rows and campaign ``extension`` for the section 9.4 rows, both
synthesised with the same script, library and constraints
(``experiments/accuracy_synth.py`` reads them and checks that they describe
the measured RTL).  A configuration qualifies when its measured peak error
over the tested vectors of norm <= 1 meets the target, its synthesis met
timing, and that synthesis is of the measured RTL.  A family is an
architecture code (``Config.arch``).

Ablation runs (``HOLD_COEF`` = 0, unconstrained inputs) are never cost
points.  A configuration that the cost campaigns synthesised only at other
periods (an UNROLL row whose ladder stops above the common period) has no
cost point and is listed as not run at the common clock.

A row with UNROLL > 1 has no accuracy row of its own: its outputs are those
of its UNROLL = 1 row, which ``schedule_equivalence.csv`` shows on the RTL
(every output of every stimulus set identical).  It takes that row's
accuracy, named in ``accuracy_from``, and only when the equivalence holds.

Whether the cheapest qualifying point is really cheaper than the next one is
judged on evidence from the same synthesis results:

* the synthesis track's area tie threshold (``variation.csv``, read by
  ``accuracy_synth``): the largest relative area spread between runs that the
  architecture says should be equal, below which ``results/synth`` calls an
  area difference a tie.  It applies to every family, the rotators included;
* for a family with the multiplier datapath, also the datapath spread in
  um^2: the datapath RTL is the same in every configuration that has one, so
  the spread (max - min) of its area over the UNROLL = 1 rows at the common
  clock is synthesis noise on identical RTL.  A rotator has no datapath, so
  this estimate does not apply to it;
* the family trend: a least-squares line of total area against the precision
  number of the configuration name (ROM intervals, iterations) over every
  UNROLL = 1 member of the family that was synthesised, measured for
  accuracy or not.  When its slope is not significantly different from zero
  (two-sided p >= ``TREND_P``), the family's area does not measurably depend
  on precision, and a single-run difference between two members is not an
  architectural difference.

The cheapest point is "resolved" only when its margin over the runner-up
exceeds the tie threshold (and, with a datapath, the datapath spread) and the
family area tracks precision.  Without the threshold (no ``variation.csv``
of the measured RTL) a datapath family is judged on its spread alone and a
rotator family is not resolved.
"""
from __future__ import annotations

from pathlib import Path

from scipy import stats

from parkfx import Config

from experiments.accuracy_metrics import precision
from experiments.accuracy_synth import MEASURED, SynthInputs, read_synth

AREA = "area_total_cell_um2"
TREND_P = 0.05
MIN_TREND_POINTS = 3


def common_clock(synth_dir: Path) -> tuple[str, dict[str, dict]]:
    """Common period (ns, as written) and the campaign-``common`` row of each
    configuration, whatever RTL it describes (for checks of the synthesis files)."""
    inputs = read_synth(synth_dir, {}, {})
    rows = {**inputs.rows, **inputs.stale}
    return inputs.period, {k: r for k, r in rows.items() if r["campaign"] == "common"}


NO_COMMON_RUN = "no run at the common clock"
NO_SYNTHESIS = "no synthesis row"


def datapath_spread_um2(synth: dict[str, dict]) -> float | None:
    """max - min of the datapath area over the UNROLL = 1 configurations that have
    one (its RTL is identical in all of them); None when fewer than two have one."""
    areas = [float(r["area_datapath_um2"]) for name, r in synth.items()
             if (cfg := Config.from_name(name)).has_datapath and cfg.unroll == 1
             and r.get("area_datapath_um2")]
    return max(areas) - min(areas) if len(areas) > 1 else None


def cost_row(cfg: Config, summary: dict, synth: dict | None, period: str,
             synth_status: str = MEASURED, accuracy_from: str = "") -> dict:
    """``summary``: the ``combined`` row of the main table for ``cfg`` (or of the
    UNROLL = 1 row it takes its accuracy from, named in ``accuracy_from``);
    ``synth_status``: whether ``synth`` describes the measured RTL."""
    row = {"config": cfg.name, "arch": cfg.arch, "role": summary["role"],
           "measured_peak_pu": summary["peak_abs_err_pu"], "meets_target": summary["meets_target"],
           "latency_contract": cfg.latency, "latency_observed": summary["latency_observed"],
           "ii_contract": cfg.ii, "accept_interval_observed": summary["accept_interval_observed"],
           "common_period_ns": period, "unroll": cfg.unroll if cfg.family != "lut" else "",
           "accuracy_from": accuracy_from}
    if synth is None:
        return {**row, "timing_met": synth_status, "qualifies": "no",
                "synth_rtl": synth_status}
    if synth_status != MEASURED:
        return {**row, "timing_met": "not used", "qualifies": "no", "synth_rtl": synth_status,
                "synth_campaign": synth["campaign"]}
    qualifies = summary["meets_target"] == "pass" and synth["met"] == "yes"
    return {**row, "timing_met": synth["met"], AREA: synth[AREA],
            "area_trig_engine_um2": synth["area_trig_engine_um2"],
            "area_rom_um2": synth["area_rom_um2"], "area_datapath_um2": synth["area_datapath_um2"],
            "area_rotator_um2": synth.get("area_rotator_um2", ""),
            "ff_count": synth["ff_count"], "dc_version": synth["dc_version"],
            "library": synth["library"], "qualifies": "yes" if qualifies else "no",
            "worst_slack_ns": synth["worst_slack_ns"], "synth_campaign": synth["campaign"],
            "synth_rtl": synth_status}


def cost_rows(configs: list[tuple[Config, dict, str]], inputs: SynthInputs) -> list[dict]:
    """One row per (configuration, combined summary row, accuracy_from)."""
    out = []
    for cfg, summary, source in configs:
        if cfg.name in inputs.rows:
            out.append(cost_row(cfg, summary, inputs.rows[cfg.name], inputs.period,
                                MEASURED, source))
        elif cfg.name in inputs.stale:
            stale = inputs.stale[cfg.name]
            out.append(cost_row(cfg, summary, stale, inputs.period,
                                inputs.status(stale["campaign"]), source))
        else:
            missing = NO_COMMON_RUN if cfg.name in inputs.other_periods else NO_SYNTHESIS
            out.append(cost_row(cfg, summary, None, inputs.period, missing, source))
    return out


def _pct(a: float, b: float) -> str:
    return f"{100 * (a - b) / b:.1f}"


def family_order(rows: list[dict]) -> list[str]:
    """Architectures in ARCH-code order (``Config.arch_code``)."""
    codes = {r["arch"]: Config.from_name(r["config"]).arch_code for r in rows}
    return sorted(codes, key=codes.get)


def family_trend(synth: dict[str, dict], family: str) -> dict:
    """Least-squares total area against precision number over the family's
    synthesised UNROLL = 1 configurations; blank with fewer than
    ``MIN_TREND_POINTS`` of them."""
    points = sorted((precision(cfg), float(r[AREA])) for name, r in synth.items()
                    if r["arch"] == family and (cfg := Config.from_name(name)).unroll == 1)
    if len(points) < MIN_TREND_POINTS:
        return {}
    fit = stats.linregress(*zip(*points))
    return {"family_points": len(points),
            "family_slope_um2_per_unit": f"{fit.slope:.1f}",
            "family_slope_stderr_um2": f"{fit.stderr:.1f}",
            "family_fit_r2": f"{fit.rvalue ** 2:.4f}",
            "family_slope_p_value": f"{fit.pvalue:.2g}",
            "family_area_tracks_precision": "yes" if fit.pvalue < TREND_P else "no"}


NO_ESTIMATE = "no noise estimate"
NO_DATAPATH = "n/a (no datapath)"


def _yes_no(flag: bool) -> str:
    return "yes" if flag else "no"


def runner_up_fields(best: dict, runner: dict, spread: float | None, trend: dict,
                     tie: dict | None = None) -> dict:
    """The next qualifying configuration by area and whether the margin to it is
    resolved: above the tie threshold of ``tie`` (``accuracy_synth.area_variation``)
    and, for a family with the datapath, above its ``spread``; never without a
    noise estimate that applies."""
    margin = float(runner[AREA]) - float(best[AREA])
    margin_pct = 100 * margin / float(best[AREA])
    datapath = Config.from_name(best["config"]).has_datapath
    above_spread = spread is not None and margin > spread
    above_tie = bool(tie) and margin_pct > tie["threshold_pct"]
    if tie:
        noise_ok = above_tie and (above_spread or not datapath)
    else:
        noise_ok = datapath and above_spread
    resolved = noise_ok and trend.get("family_area_tracks_precision") != "no"
    return {"runner_up": runner["config"], "runner_up_area_um2": runner[AREA],
            "runner_up_peak_pu": runner["measured_peak_pu"],
            "margin_to_runner_up_um2": f"{margin:.2f}",
            "margin_to_runner_up_pct": _pct(float(runner[AREA]), float(best[AREA])),
            "margin_exceeds_datapath_spread": (NO_DATAPATH if not datapath
                                               else _yes_no(above_spread) if spread is not None
                                               else NO_ESTIMATE),
            "margin_exceeds_synth_area_tie": _yes_no(above_tie) if tie else NO_ESTIMATE,
            "cheapest_resolved": "yes" if resolved else "no"}


def tie_fields(tie: dict | None, family: str) -> dict:
    """The tie threshold a family is judged with, and whether the set that sets it is
    this family's own members (then it cannot separate two of them by itself)."""
    if not tie:
        return {}
    own = all(Config.from_name(tie[k]).arch == family for k in ("min_config", "max_config")
              if tie.get(k))
    return {"synth_area_tie_pct": f"{tie['threshold_pct']:.1f}", "synth_area_tie_set": tie["set"],
            "synth_area_tie_from_this_family": _yes_no(own)}


def lowest_cost_rows(rows: list[dict], synth: dict[str, dict],
                     tie: dict | None = None) -> list[dict]:
    """Per family: the cheapest qualifying configuration, its runner-up, the margin,
    the family trend, and the members that do not qualify or were not synthesised
    (of the measured RTL).  ``synth``: the usable synthesis rows by configuration;
    ``tie``: the synthesis area tie threshold (``SynthInputs.area_tie``)."""
    spread_um2 = datapath_spread_um2(synth)
    out = []
    for family in family_order(rows):
        members = [r for r in rows if r["arch"] == family]
        passing = sorted((r for r in members if r["qualifies"] == "yes"), key=lambda r: float(r[AREA]))
        trend = family_trend(synth, family)
        row = {"family": family, "qualifying_by_area": " ".join(r["config"] for r in passing),
               "non_qualifying": " ".join(r["config"] for r in members if r["qualifies"] != "yes"),
               "not_synthesised": " ".join(r["config"] for r in members if not r.get(AREA)
                                           and r.get("timing_met") != NO_COMMON_RUN),
               "not_run_at_common_clock": " ".join(r["config"] for r in members
                                                   if r.get("timing_met") == NO_COMMON_RUN),
               "datapath_spread_um2": "" if spread_um2 is None else f"{spread_um2:.2f}", **trend,
               **tie_fields(tie, family)}
        if passing:
            best = passing[0]
            row.update({"cheapest_qualifying": best["config"], AREA: best[AREA],
                        "measured_peak_pu": best["measured_peak_pu"],
                        "latency_contract": best["latency_contract"],
                        "ii_contract": best["ii_contract"],
                        "common_period_ns": best["common_period_ns"],
                        "synth_campaign": best.get("synth_campaign", "")})
        if len(passing) > 1:
            row.update(runner_up_fields(passing[0], passing[1], spread_um2, trend, tie))
        out.append(row)
    cheapest = [float(r[AREA]) for r in out if r.get(AREA)]
    for r in out:
        if r.get(AREA):
            r["area_vs_cheapest_family_pct"] = _pct(float(r[AREA]), min(cheapest))
    return out
