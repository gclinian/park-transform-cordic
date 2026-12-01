"""The tie thresholds of the project: how far synthesis alone moves area and
achieved period, measured on runs of identical RTL (docs/DESIGN.md 8).

One definition, in this module, used by every report that calls a difference
a tie.  syn/analyse_synth.py writes results/synth/variation.csv with
``variation_rows``; every other reader (accuracy, cycle, robot, gate level,
place and route, figures) takes the thresholds from that file with ``read``.

area       u_dp (park_datapath) is the same RTL in every core with the
           datapath.  At each clock constraint: the cell area of u_dp over the
           runs that meet timing there, default builds only (no ablation
           variant), one run per configuration, from every campaign of
           results/synth.  The spread of a set is max / min - 1.  The area
           threshold is the largest spread over the constraints.
period     the achieved period of the UNROLL = 1 cores with the datapath whose
           first failing path one ladder step below it ends in the multiplier
           stage of u_dp: the same RTL path limits each of them, so its own
           limit lies in each core's bracket.  The threshold is that set's
           spread.
area_time  area x time: (1 + area) x (1 + period) - 1.

A value is within the variation of another when the larger is at most
(1 + threshold) times the smaller.  The ratio is taken from the set's min and
max as results/synth prints them (2 decimals of um^2, 3 of ns), never from a
rounded percentage, so every member of the defining set is within it.

What the thresholds can and cannot resolve (results/synth/README.md repeats
it): Design Compiler is deterministic (rerun_check.csv: identical reruns), so
the spread is how much identical RTL moves with its surroundings and its
constraint, not run-to-run noise.  The area threshold resolves area
differences above it at any constraint; it is measured on one block of about
9,000 to 14,000 um^2, and whole cores, which are different hardware, may move
more or less.  The period threshold resolves achieved periods more than two
ladder steps apart near 1.8 ns; it is quantised by the ladder (each achieved
period is known only to its 2.6 to 5.0 % bracket), measured on multiplier-
limited paths only, and borrowed for cores that the rotation chain or an
input path limits, whose own variation is not measured.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

AREA, PERIOD, AREA_TIME = "area_um2", "period_ns", "area_time"
FIELDS = ("quantity", "set", "why_equal", "period_constraint_ns", "members", "min", "min_config",
          "max", "max_config", "spread_pct", "threshold_pct", "sets_threshold")
# Campaign order in which a configuration's run at a constraint is taken (reruns
# of one configuration and period are identical, results/synth/rerun_check.csv).
CAMPAIGN_ORDER = ("common", "sweep", "extension", "netlists", "xinit", "hold", "inputs")
AREA_WHY = ("identical RTL (park_datapath) in every core with the datapath; runs that meet "
            "timing at this constraint, default builds, one run per configuration")
PERIOD_SET = ("achieved period of the UNROLL = 1 configurations with the datapath whose first "
              "failing path ends in the multiplier stage")
PERIOD_WHY = "the identical multiplier stage of u_dp limits each of them"


@dataclass(frozen=True)
class Threshold:
    """A tie threshold and the set of runs that defines it."""
    quantity: str
    ratio: Fraction          # max / min of the defining set, exact
    set: str = ""
    members: int = 0
    min: str = ""
    min_config: str = ""
    max: str = ""
    max_config: str = ""

    @property
    def pct(self) -> float:
        return float(100 * (self.ratio - 1))

    def text(self, digits: int = 1) -> str:
        """The threshold in % for prose, rounded."""
        return f"{self.pct:.{digits}f}"

    def within(self, value, best) -> bool:
        """Whether ``value`` exceeds ``best`` by no more than the threshold
        (both positive numbers or numeric strings)."""
        return Fraction(str(value)) <= Fraction(str(best)) * self.ratio

    def tie(self, a, b) -> bool:
        """Whether two positive values are within the threshold of each other."""
        lo, hi = sorted((Fraction(str(a)), Fraction(str(b))))
        return hi <= lo * self.ratio


def _pct(ratio: Fraction) -> str:
    return f"{float(100 * (ratio - 1)):.3f}"


def _set_row(quantity: str, name: str, why: str, constraint: str,
             members: list[tuple[str, str]]) -> dict | None:
    """One row of variation.csv; ``members`` are (config, value as printed)."""
    if len(members) < 2:
        return None
    lo = min(members, key=lambda m: Fraction(m[1]))
    hi = max(members, key=lambda m: Fraction(m[1]))
    return {"quantity": quantity, "set": name, "why_equal": why, "period_constraint_ns": constraint,
            "members": len(members), "min": lo[1], "min_config": lo[0], "max": hi[1],
            "max_config": hi[0], "spread_pct": _pct(Fraction(hi[1]) / Fraction(lo[1])),
            "threshold_pct": "", "sets_threshold": ""}


def area_sets(summary: list[dict]) -> list[dict]:
    """The u_dp area at each clock constraint (rows of synth_summary.csv)."""
    rank = {c: k for k, c in enumerate(CAMPAIGN_ORDER)}
    chosen: dict[str, dict[str, dict]] = {}
    for r in sorted(summary, key=lambda r: rank.get(r["campaign"], len(rank))):
        if (r.get("met") != "yes" or r.get("variant", "") != "" or r["campaign"] not in rank
                or not r.get("area_datapath_um2") or Fraction(r["area_datapath_um2"]) <= 0):
            continue
        chosen.setdefault(r["period_constraint_ns"], {}).setdefault(r["config"], r)
    rows = []
    for period in sorted(chosen, key=Fraction):
        runs = chosen[period]
        row = _set_row(AREA, f"u_dp at a clock constraint of {period} ns", AREA_WHY, period,
                       [(c, r["area_datapath_um2"]) for c, r in runs.items()])
        if row:
            rows.append(row)
    return rows


def period_set(perf: list[dict]) -> list[dict]:
    """The achieved periods of the multiplier-limited UNROLL = 1 datapath cores
    (rows of performance.csv)."""
    mult = [r for r in perf if r["family"] in ("lut", "cordic") and str(r["unroll"]) in ("", "1")
            and "mult" in r["limiting_stage_at_first_fail"].split("=")]
    row = _set_row(PERIOD, PERIOD_SET, PERIOD_WHY, "", [(r["config"], r["achieved_period_ns"]) for r in mult])
    return [row] if row else []


def variation_rows(summary: list[dict], perf: list[dict]) -> list[dict]:
    """Every row of variation.csv, with each quantity's threshold and the row
    that sets it marked."""
    rows = area_sets(summary) + period_set(perf)
    for quantity in (AREA, PERIOD):
        mine = [r for r in rows if r["quantity"] == quantity]
        if not mine:
            continue
        widest = max(mine, key=lambda r: Fraction(r["max"]) / Fraction(r["min"]))
        for r in mine:
            r["threshold_pct"] = widest["spread_pct"]
        widest["sets_threshold"] = "yes"
    return rows


def thresholds_of(rows: list[dict]) -> dict[str, Threshold]:
    """The thresholds from rows of variation.csv: per quantity the row marked
    sets_threshold, plus area_time when both exist."""
    out: dict[str, Threshold] = {}
    for r in rows:
        if r.get("sets_threshold") != "yes" or r.get("quantity") not in (AREA, PERIOD):
            continue
        out[r["quantity"]] = Threshold(
            r["quantity"], Fraction(r["max"]) / Fraction(r["min"]), r.get("set", ""),
            int(r.get("members") or 0), r["min"], r.get("min_config", ""), r["max"], r.get("max_config", ""))
    if AREA in out and PERIOD in out:
        out[AREA_TIME] = Threshold(AREA_TIME, out[AREA].ratio * out[PERIOD].ratio,
                                   f"area ({out[AREA].set}) and period ({out[PERIOD].set})")
    return out


def read(path: Path) -> dict[str, Threshold]:
    """The thresholds of a variation.csv ({} when the file is missing)."""
    if not Path(path).is_file():
        return {}
    with open(path, newline="") as fh:
        return thresholds_of(list(csv.DictReader(fh)))


def area_rows(path: Path) -> list[dict]:
    """The per-constraint u_dp rows of a variation.csv ([] when missing)."""
    if not Path(path).is_file():
        return []
    with open(path, newline="") as fh:
        return [r for r in csv.DictReader(fh) if r.get("quantity") == AREA]
