"""The registry of claims.

A claim is one sentence of a deliverable. It declares

* ``id``: a stable name that report, README, slides and narration cite;
* ``reads``: the files and columns its numbers come from (mostly the joined
  table ``results/summary/designs.csv``, whose column dictionary names the
  original file and column of every value);
* ``kind``: measured, estimated, predicted, derived from measured values, or
  design value; ``stage``: where in the flow the numbers were taken;
* ``statement``: the qualitative statement the sentence makes (a ranking, a
  "smaller than", a tie), without numbers;
* a function that computes the numbers, renders the sentence and returns
  whether the statement still holds.

``evaluate`` renders every claim; a claim whose statement no longer holds
stops the build (``ClaimFailure``) instead of printing a sentence that has
become false. Fix the claim (its statement and wording), not the check.
Nothing in this file is a measured number: every number is computed from the
results when the claims are evaluated.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from analysis.sources import Sources
from analysis.thresholds import Thresholds, is_tie, rel_diff_pct

DESIGNS = "results/summary/designs.csv"
MEASURED, ESTIMATED, PREDICTED, DERIVED, DESIGN = (
    "measured", "estimated", "predicted", "derived from measured values", "design value")


class ClaimFailure(RuntimeError):
    """A claim's qualitative statement no longer holds for the current results."""


@dataclass
class Context:
    src: Sources
    designs: list[dict]
    th: Thresholds
    tables: dict[str, list[dict]]
    stages: dict[str, str]
    _files: dict[str, list[dict]] = field(default_factory=dict)

    def row(self, config: str) -> dict:
        for r in self.designs:
            if r["config"] == config:
                return r
        raise KeyError(config)

    def v(self, config: str, col: str) -> float:
        return float(self.row(config)[col])

    def csv(self, rel: str) -> list[dict]:
        if rel not in self._files:
            self._files[rel] = self.src.csv(rel)
        return self._files[rel]

    def manifest(self) -> list[dict]:
        return [r for r in self.designs if not r["variant"]]


@dataclass(frozen=True)
class Claim:
    id: str
    section: str
    kind: str
    stage: str
    reads: tuple[str, ...]
    statement: str
    fn: Callable[[Context], tuple[bool, str, dict]]


@dataclass
class Result:
    claim: Claim
    holds: bool
    text: str
    values: dict
    stage: str


REGISTRY: list[Claim] = []


def claim(id: str, section: str, kind: str, stage: str, reads: list[str], statement: str):
    def deco(fn):
        if any(c.id == id for c in REGISTRY):
            raise ValueError(f"duplicate claim id {id}")
        REGISTRY.append(Claim(id, section, kind, stage, tuple(reads), statement, fn))
        return fn
    return deco


def evaluate(ctx: Context, strict: bool = True) -> list[Result]:
    out = []
    for c in REGISTRY:
        holds, text, values = c.fn(ctx)
        out.append(Result(c, bool(holds), text, values, ctx.stages.get(c.stage, c.stage)))
    bad = [r for r in out if not r.holds]
    if strict and bad:
        raise ClaimFailure("claims whose statement no longer holds:\n" + "\n".join(
            f"  {r.claim.id}: expected '{r.claim.statement}'; now: {r.text}" for r in bad))
    return out


def by_id(results: list[Result]) -> dict[str, Result]:
    return {r.claim.id: r for r in results}


# ---------------------------------------------------------------- formatting

def area(x: float) -> str:
    return f"{x:,.0f} um^2"


def pct(x: float, d: int = 1) -> str:
    return f"{x:.{d}f} %"


def times(x: float, d: int = 2) -> str:
    return f"{x:.{d}f}"


def pu(x: float) -> str:
    return f"{x:.3e} p.u."


def ns(x: float, d: int = 3) -> str:
    return f"{x:.{d}f} ns"


def names(items) -> str:
    items = list(items)
    if not items:
        return "none"
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + " and " + items[-1]


def thr_area(ctx: Context) -> str:
    return pct(ctx.th.area_pct)


def thr_period(ctx: Context) -> str:
    return pct(ctx.th.period_pct)


def table(ctx: Context, name: str) -> list[dict]:
    return ctx.tables[name]


def status_set(rows: list[dict], *statuses: str) -> list[str]:
    return [r["config"] for r in rows if r["status"] in statuses]


DEFAULTS_ORDER = ("lut256", "fold14", "pipe14", "rfold14", "rpipe14")

# ---------------------------------------------- research question, first half

ARCH_LABEL = {"lut": "quarter-wave table", "fold": "folded CORDIC", "pipe": "pipelined CORDIC",
              "rfold": "folded rotator", "rpipe": "pipelined rotator"}


@claim("rq1.target", "rq1", MEASURED, "rtl_accuracy",
       [DESIGNS + ": config, arch, default_design, acc_peak_err_pu, acc_meets_target, acc_target_pu"],
       "only LUT and CORDIC configurations below the default precision miss the target; every default design "
       "and every rotator configuration meets it")
def _target(ctx):
    rows = ctx.manifest()
    target = float(rows[0]["acc_target_pu"])
    fail = [r for r in rows if r["acc_meets_target"] != "pass"]
    holds = (all(r["family"] in ("lut", "cordic") for r in fail)
             and all(r["acc_meets_target"] == "pass" for r in rows if r["default_design"] == "yes"))
    text = (f"Against the common target of {target:g} p.u. peak component error (RTL outputs against the float64 "
            f"oracle, every tested vector of norm <= 1), {len(fail)} of the {len(rows)} configurations fail: "
            + names(f"{r['config']} ({pu(float(r['acc_peak_err_pu']))})" for r in fail)
            + f". The other {len(rows) - len(fail)} meet it, every rotator configuration among them.")
    return holds, text, {"failing": [r["config"] for r in fail]}


EXPECT_CHEAPEST = {"lut": ("lut256", True), "fold": (None, False), "pipe": ("pipe8", True),
                   "rfold": (None, False), "rpipe": ("rpipe8", True)}


def _cheapest_claim(arch: str):
    expect_name, expect_resolved = EXPECT_CHEAPEST[arch]
    statement = (f"{expect_name} is the cheapest qualifying {arch} configuration, beyond the area variation"
                 if expect_resolved else
                 f"every qualifying {arch} configuration costs the same within the area variation")

    @claim(f"rq1.cheapest.{arch}", "rq1", MEASURED, "syn",
           [DESIGNS + ": arch, syn_common_area_um2, syn_common_met, acc_meets_target, acc_peak_err_pu, "
            "cyc_latency_cycles, cyc_ii_cycles", "results/synth/variation.csv (analysis/thresholds.py)"],
           statement)
    def fn(ctx):
        c = next(x for x in table(ctx, "cheapest") if x["arch"] == arch)
        best = ctx.row(c["cheapest"])
        lead = (f"{arch} ({ARCH_LABEL[arch]}): the smallest configuration that meets the target at the common "
                f"clock is {c['cheapest']}, {area(float(c['syn_common_area_um2']))} (peak "
                f"{pu(float(best['acc_peak_err_pu']))}, latency {best['cyc_latency_cycles']} cycles, "
                f"II {best['cyc_ii_cycles']})")
        qual = c["qualifying"].split()
        if c["resolved"] == "yes":
            text = (f"{lead}; the next one, {c['runner_up']}, costs {pct(float(c['margin_pct']))} more, beyond the "
                    f"{thr_area(ctx)} area variation.")
            holds = expect_resolved and c["cheapest"] == expect_name
        else:
            tied = c["tied_with"].split()
            spread = max(rel_diff_pct(ctx.v(k, "syn_common_area_um2"), float(c["syn_common_area_um2"])) for k in tied)
            text = (f"{lead}, but {names(tied)} lie within the {thr_area(ctx)} area variation of it (largest "
                    f"difference {pct(spread)}): "
                    + (f"every qualifying {arch} configuration costs the same within the variation"
                       if len(tied) == len(qual) - 1 else f"these {arch} configurations cost the same within the variation")
                    + ", and the cheapest is not resolved.")
            if ctx.th.area_set.startswith(f"{arch} N ="):
                text += (" The area variation is this architecture's own spread over N, so it cannot separate two of "
                         "its members by construction.")
            holds = (not expect_resolved) and len(tied) == len(qual) - 1
        return holds, text, {"cheapest": c["cheapest"], "resolved": c["resolved"], "tied_with": c["tied_with"]}
    return fn


for _a in ("lut", "fold", "pipe", "rfold", "rpipe"):
    _cheapest_claim(_a)


@claim("rq1.brief_order", "rq1", MEASURED, "syn",
       [DESIGNS + ": arch, syn_common_area_um2, acc_meets_target", "results/synth/variation.csv"],
       "at comparable accuracy the brief's three architectures order lut < fold < pipe in area, each step "
       "beyond the area variation")
def _brief_order(ctx):
    ch = {c["arch"]: c for c in table(ctx, "cheapest")}
    lut = float(ch["lut"]["syn_common_area_um2"])
    fold = [ctx.v(k, "syn_common_area_um2") for k in ch["fold"]["qualifying"].split()]
    pipe = float(ch["pipe"]["syn_common_area_um2"])
    holds = (lut < min(fold) and not is_tie(lut, min(fold), ctx.th.area_pct)
             and max(fold) < pipe and not is_tie(max(fold), pipe, ctx.th.area_pct))
    text = (f"Of the three architectures of the brief, at the common clock and each meeting the target, the "
            f"quarter-wave table is the smallest ({ch['lut']['cheapest']}, {area(lut)}), the folded CORDIC follows "
            f"({area(min(fold))} to {area(max(fold))} for every qualifying N, {pct(rel_diff_pct(lut, min(fold)))} or "
            f"more above {ch['lut']['cheapest']}) and the pipelined CORDIC is the largest ({ch['pipe']['cheapest']}, "
            f"{area(pipe)}, {pct(rel_diff_pct(max(fold), pipe))} above the largest folded one); each step exceeds "
            f"the {thr_area(ctx)} area variation.")
    return holds, text, {"lut": lut, "fold_min": min(fold), "fold_max": max(fold), "pipe": pipe}


@claim("rq1.rotators", "rq1", MEASURED, "syn",
       [DESIGNS + ": arch, syn_common_area_um2, cyc_ii_cycles, acc_meets_target", "results/synth/variation.csv"],
       "the cheapest folded rotator is smaller than every qualifying configuration of the brief's architectures "
       "beyond the variation, and the cheapest pipelined rotator ties with the cheapest table core")
def _rotators(ctx):
    ch = {c["arch"]: c for c in table(ctx, "cheapest")}
    rf = float(ch["rfold"]["syn_common_area_um2"])
    rf_max = max(ctx.v(k, "syn_common_area_um2") for k in ch["rfold"]["qualifying"].split())
    lut = float(ch["lut"]["syn_common_area_um2"])
    rp = float(ch["rpipe"]["syn_common_area_um2"])
    holds = rf_max < lut and not is_tie(rf_max, lut, ctx.th.area_pct) and is_tie(rp, lut, ctx.th.area_pct)
    text = (f"Beyond the brief, the rotators remove the four multipliers: every qualifying folded rotator "
            f"({area(rf)} to {area(rf_max)}) needs {times(rf_max / lut)} or less of {ch['lut']['cheapest']}'s area, "
            f"and the cheapest pipelined rotator, {ch['rpipe']['cheapest']} ({area(rp)}, II "
            f"{ctx.row(ch['rpipe']['cheapest'])['cyc_ii_cycles']}), differs from {ch['lut']['cheapest']} by "
            f"{pct(rel_diff_pct(rp, lut))}, inside the {thr_area(ctx)} area variation: a tie.")
    return holds, text, {"rfold_max": rf_max, "lut": lut, "rpipe": rp}


@claim("rq1.defaults_accuracy", "rq1", MEASURED, "rtl_accuracy",
       [DESIGNS + ": acc_peak_err_pu of lut256, fold14, pipe14, rfold14, rpipe14"],
       "the default designs are not equally accurate: lut256's peak error is more than ten times that of the "
       "CORDIC and rotator defaults, and the rotator's is no larger than the CORDIC's at N = 14")
def _defaults_accuracy(ctx):
    lut, fold, pipe, rfold, rpipe = (ctx.v(c, "acc_peak_err_pu") for c in DEFAULTS_ORDER)
    holds = fold == pipe and rfold == rpipe and lut > 10 * fold and rfold <= fold
    text = (f"The five default designs meet the target with different margins: peak error {pu(lut)} for lut256 "
            f"against {pu(fold)} for fold14 and pipe14 (bit-identical outputs) and {pu(rfold)} for rfold14 and "
            f"rpipe14, so lut256's error is {times(lut / fold, 0)} times the CORDIC's. Comparing them at their "
            f"defaults compares different accuracies; the cheapest qualifying points above compare equal targets.")
    return holds, text, {"lut256": lut, "fold14": fold, "rfold14": rfold}


def _front_claim(cid: str, tname: str, xcol: str, ycol: str, xname: str, yname: str, expect_open: set,
                 expect_by_tie: set, intro: str, xfmt):
    @claim(cid, "rq1", DERIVED, "derived_syn",
           [f"results/summary/{tname}.csv: config, {xcol}, {ycol}, status, dominated_beyond_variation_by",
            "results/synth/variation.csv"],
           f"the configurations no other one dominates beyond the variation are {names(sorted(expect_open))}"
           + (f"; {names(sorted(expect_by_tie))} on the exact front only by a tie" if expect_by_tie else ""))
    def fn(ctx):
        t = table(ctx, tname)
        q = [r for r in t if r["status"] not in ("fails the accuracy target", "no run at the common clock")]
        open_ = status_set(t, "front", "tied with the front")
        by_tie = status_set(t, "front by a tie")
        holds = set(open_) == expect_open and set(by_tie) == expect_by_tie

        def pt(c):
            r = next(x for x in t if x["config"] == c)
            return f"{c} ({xfmt(r[xcol])}, {area(float(r[ycol]))})"
        parts = [f"{intro}, among the {len(q)} configurations that meet the target, no configuration is better "
                 f"beyond the variation in both {xname} and {yname} than {names(pt(c) for c in status_set(t, 'front'))}"]
        tied = status_set(t, "tied with the front")
        for c in tied:
            r = next(x for x in t if x["config"] == c)
            parts.append(f"; {pt(c)} is tied with {names(r['tied_in_both_with'].split())} in both")
        sentence = "".join(parts) + "."
        for c in by_tie:
            r = next(x for x in t if x["config"] == c)
            dom = r["dominated_beyond_variation_by"].split()[0]
            d = next(x for x in t if x["config"] == dom)
            sentence += (f" {c} lies on the exact front only because its area is "
                         f"{pct(rel_diff_pct(float(r[ycol]), float(d[ycol])))} below {dom}'s, inside the "
                         f"{thr_area(ctx)} area variation, while {dom} is better beyond the variation in {xname} "
                         f"({xfmt(d[xcol])} against {xfmt(r[xcol])}).")
        others = len(q) - len(open_) - len(by_tie)
        sentence += f" The other {others} are dominated beyond the variation."
        return holds, sentence, {"not_excluded": open_, "front_by_tie": by_tie}
    return fn


_front_claim("rq1.front_time", "pareto_time", "time_per_transform_ns", "syn_ach_area_um2", "time per transform",
             "area", {"lut256", "rfold8", "rpipe8"}, {"rfold12"},
             "At each configuration's own achieved post-synthesis clock", lambda v: ns(float(v)))
_front_claim("rq1.front_ii", "pareto_ii", "cyc_ii_cycles", "syn_common_area_um2", "II", "area",
             {"lut256", "rfold8", "rpipe8"}, {"rfold10", "rfold12"},
             "At the common clock, with II in cycles (exact)", lambda v: f"II {v}")
_front_claim("rq1.front_latency", "pareto_latency", "latency_ns", "syn_ach_area_um2", "latency", "area",
             {"lut256", "rfold8"}, {"rfold12"},
             "For one isolated transform (latency in ns at each configuration's own achieved clock)",
             lambda v: f"latency {ns(float(v), 1)}")


# --------------------------------------------- research question, second half

@claim("rq2.loop", "rq2", MEASURED, "robot",
       [DESIGNS + ": robot_cycles_per_tick, cyc_ii_cycles",
        "results/robot/core_pairs.csv: closed_loop_values_identical, closed_loop_stamps_identical"],
       "in the closed loop the folded and pipelined member of each pair take the same cycles per tick and give "
       "identical traces, although their II differs")
def _loop(ctx):
    pairs = {(r["config_a"], r["config_b"]): r for r in ctx.csv("results/robot/core_pairs.csv")}
    out, holds = [], True
    for a, b in (("fold14", "pipe14"), ("rfold14", "rpipe14")):
        p = pairs[(a, b)]
        same = (ctx.row(a)["robot_cycles_per_tick"] == ctx.row(b)["robot_cycles_per_tick"]
                and p["closed_loop_values_identical"] == "yes" and p["closed_loop_stamps_identical"] == "yes"
                and ctx.row(a)["cyc_ii_cycles"] != ctx.row(b)["cyc_ii_cycles"])
        holds &= same
        out.append(f"{a} (II {ctx.row(a)['cyc_ii_cycles']}) and {b} (II {ctx.row(b)['cyc_ii_cycles']}) both take "
                   f"{ctx.row(a)['robot_cycles_per_tick']} cycles per tick")
    text = ("In the closed robot loop each control tick is a forward transform, the controller, and an inverse "
            "transform that needs the controller's result, so only latency counts: " + "; ".join(out)
            + ", and each pair's runs are identical in every value and every cycle stamp (results/robot/"
            "core_pairs.csv). The initiation interval never shows in this loop.")
    return holds, text, {}


def _workload(ctx, config, kind):
    return next(r for r in ctx.csv("results/cycle/workload.csv") if r["config"] == config and r["clock_kind"] == kind)


@claim("rq2.stream", "rq2", DERIVED, "derived_syn",
       [DESIGNS + ": cyc_ii_cycles, syn_ach_period_ns, throughput_mtps"],
       "for independent vectors the pipelined core of each pair sustains more than ten times the folded core's "
       "rate, in proportion to the II ratio, at achieved clocks that tie")
def _stream(ctx):
    parts, holds = [], True
    for f, p in (("fold14", "pipe14"), ("rfold14", "rpipe14")):
        tf, tp = ctx.v(f, "throughput_mtps"), ctx.v(p, "throughput_mtps")
        tie = is_tie(ctx.v(f, "syn_ach_period_ns"), ctx.v(p, "syn_ach_period_ns"), ctx.th.period_pct)
        holds &= tie and tp / tf > 10
        parts.append(f"{p} sustains {times(tp)} M transforms/s against {times(tf)} for {f}, {times(tp / tf, 1)} times "
                     f"as many (II {ctx.row(p)['cyc_ii_cycles']} against {ctx.row(f)['cyc_ii_cycles']}, achieved "
                     f"periods {ns(ctx.v(p, 'syn_ach_period_ns'))} and {ns(ctx.v(f, 'syn_ach_period_ns'))})")
    text = ("For a stream of independent vectors the rate is 1 / (II x clock period). At each core's achieved "
            "post-synthesis clock, " + "; ".join(parts) + ".")
    return holds, text, {}


@claim("rq2.tick", "rq2", DERIVED, "rtl_cycles",
       ["results/cycle/workload.csv: config, clock_kind, clock_mhz, tick_budget_cycles, joint_update_cycles, "
        "tick_share_pct, joints_per_tick_sequential, joints_per_tick_streamed"],
       "at the robot's control tick every default design is idle almost all the time; a lower II raises the "
       "number of joints one core can serve only when their transforms are streamed")
def _tick(ctx):
    rows = [_workload(ctx, c, "assumed") for c in DEFAULTS_ORDER]
    share = max(float(r["tick_share_pct"]) for r in rows)
    worst = [r["config"] for r in rows if float(r["tick_share_pct"]) == share]
    f, p = _workload(ctx, "fold14", "achieved"), _workload(ctx, "pipe14", "achieved")
    a = rows[0]
    tick_us = float(a["tick_budget_cycles"]) / float(a["clock_mhz"])
    holds = (share < 1.0 and f["joints_per_tick_sequential"] == p["joints_per_tick_sequential"]
             and float(p["joints_per_tick_streamed"]) > 10 * float(f["joints_per_tick_streamed"]))
    cycles = next(r["joint_update_cycles"] for r in rows if r["config"] == worst[0])
    text = (f"With one forward and one inverse transform per {tick_us:g} us control tick, the slowest default "
            f"designs ({names(worst)}, {cycles} cycles per update) keep the core busy for {pct(share, 2)} of the "
            f"tick at an assumed {float(a['clock_mhz']):g} MHz clock (results/cycle/workload.csv). Serving many "
            f"joints, one core could finish {int(p['joints_per_tick_sequential']):,} joints per tick one after "
            f"another with pipe14 and {int(f['joints_per_tick_sequential']):,} with fold14 at their achieved clocks, "
            f"the same number, but {int(p['joints_per_tick_streamed']):,} against "
            f"{int(f['joints_per_tick_streamed']):,} when the forward transforms of all joints are streamed (an "
            f"upper bound that counts no controller time).")
    return holds, text, {"share_pct": share}


@claim("rq2.answer", "rq2", DERIVED, "derived_syn",
       [DESIGNS + ": cyc_latency_cycles, latency_ns, syn_ach_period_ns, default_design"],
       "faster sustained throughput benefits a stream of independent vectors, not a single feedback loop; "
       "the loop gains from lower latency, which lut256 has among the default designs beyond the period variation")
def _answer(ctx):
    lat = {c: ctx.v(c, "latency_ns") for c in DEFAULTS_ORDER}
    best = min(lat, key=lat.get)
    others = [lat[c] for c in DEFAULTS_ORDER if c != best]
    holds = best == "lut256" and all(not is_tie(lat[best], o, ctx.th.period_pct) for o in others)
    text = (f"So a lower II (faster sustained throughput) benefits a stream of independent vectors and does not "
            f"benefit a single feedback loop, which pays two latencies per update. Lower latency is what the loop "
            f"can use: lut256 needs {ctx.row(best)['cyc_latency_cycles']} cycles per transform, "
            f"{ns(lat[best], 1)} at its achieved clock, against {ns(min(others), 1)} to {ns(max(others), 1)} for "
            f"the other default designs; at the robot's tick rate even the slowest of them leaves the core idle "
            f"almost all the time (rq2.tick).")
    return holds, text, {"latency_ns": lat}


# ------------------------------------------------------------------ techniques

def _ratio_line(ctx, a, b, col):
    return ctx.v(a, col) / ctx.v(b, col)


@claim("tech.folding", "tech", DERIVED, "syn",
       [DESIGNS + ": syn_common_area_um2, syn_common_ff, cyc_ii_cycles, cyc_latency_cycles, "
        "gls_energy_per_transform_pj, pnr_energy_per_transform_pj, gls_duty_power_uw",
        "results/synth/variation.csv"],
       "folding (resource sharing) makes the core smaller beyond the variation at equal latency and raises the "
       "energy per transform, post-synthesis and post-route; at the robot duty the folded core draws less power")
def _folding(ctx):
    parts, holds = [], True
    for f, p in (("fold14", "pipe14"), ("rfold14", "rpipe14")):
        ar = _ratio_line(ctx, f, p, "syn_common_area_um2")
        e1, e2 = _ratio_line(ctx, f, p, "gls_energy_per_transform_pj"), _ratio_line(ctx, f, p, "pnr_energy_per_transform_pj")
        dp = _ratio_line(ctx, f, p, "gls_duty_power_uw")
        holds &= (ar < 1 and not is_tie(ctx.v(f, "syn_common_area_um2"), ctx.v(p, "syn_common_area_um2"), ctx.th.area_pct)
                  and e1 > 1 and e2 > 1 and dp < 1
                  and ctx.row(f)["cyc_latency_cycles"] == ctx.row(p)["cyc_latency_cycles"])
        parts.append(f"{f} against {p}: area x{times(ar)} ({area(ctx.v(f, 'syn_common_area_um2'))} against "
                     f"{area(ctx.v(p, 'syn_common_area_um2'))}), flip-flops {ctx.row(f)['syn_common_ff']} against "
                     f"{ctx.row(p)['syn_common_ff']}, II {ctx.row(f)['cyc_ii_cycles']} against "
                     f"{ctx.row(p)['cyc_ii_cycles']} at the same latency of {ctx.row(f)['cyc_latency_cycles']} cycles; "
                     f"energy per transform x{times(e1)} post-synthesis and x{times(e2)} post-route, robot-duty power "
                     f"x{times(dp)} (estimates)")
    text = ("Folding, the class technique of resource sharing in time, reuses one micro-rotation stage for all N "
            "iterations of the iterated datapath. " + "; ".join(parts) + ". The folded core pays its clock, "
            "registers and leakage for II cycles per transform, so it is the smaller core and the larger energy "
            "per transform; at the robot duty, where the core idles, the smaller core draws less.")
    return holds, text, {}


def _fit(xs, ys):
    slope, icpt = np.polyfit(xs, ys, 1)
    pred = slope * np.asarray(xs) + icpt
    ss = float(np.sum((np.asarray(ys) - pred) ** 2))
    tot = float(np.sum((np.asarray(ys) - np.mean(ys)) ** 2))
    return float(slope), 1 - ss / tot


@claim("tech.scaling", "tech", DERIVED, "syn",
       [DESIGNS + ": arch, precision, unroll, syn_common_area_um2", "results/synth/variation.csv"],
       "the folded cores' area does not change with N beyond the variation; the pipelined cores' area grows "
       "linearly with N")
def _scaling(ctx):
    rows = [r for r in ctx.manifest() if r["unroll"] == "1" and r["syn_common_met"] == "yes"]
    out, holds = [], True
    for arch in ("fold", "rfold"):
        a = [float(r["syn_common_area_um2"]) for r in rows if r["arch"] == arch]
        spread = 100 * (max(a) - min(a)) / min(a)
        holds &= spread <= ctx.th.area_pct + 1e-9
        out.append(f"the {arch} configurations span {pct(spread)} over N = "
                   f"{min(int(r['precision']) for r in rows if r['arch'] == arch)} to "
                   f"{max(int(r['precision']) for r in rows if r['arch'] == arch)}")
    for arch in ("pipe", "rpipe"):
        mine = [r for r in rows if r["arch"] == arch]
        slope, r2 = _fit([int(r["precision"]) for r in mine], [float(r["syn_common_area_um2"]) for r in mine])
        holds &= slope > 0 and r2 >= 0.98
        out.append(f"the {arch} configurations grow by {slope:,.0f} um^2 per micro-rotation (straight-line fit, "
                   f"R^2 {r2:.4f})")
    text = ("At the common clock, " + names(out) + f": a folded core's area does not change with N beyond the "
            f"{thr_area(ctx)} area variation, while each pipeline stage adds its registers and adders.")
    return holds, text, {}


def _unroll_rows(ctx, arch):
    rows = [r for r in ctx.manifest() if r["arch"] == arch and r["precision"] == "14"]
    return sorted(rows, key=lambda r: int(r["unroll"]))


@claim("tech.unfold_folded", "tech", DERIVED, "derived_syn",
       [DESIGNS + ": unroll, time_per_transform_ns, syn_ach_period_ns, syn_ach_area_um2"],
       "unfolding the folded cores shortens the time per transform beyond the variation, with a plateau of tied "
       "UNROLL values, at a larger area")
def _unfold_folded(ctx):
    parts, holds = [], True
    for arch in ("fold", "rfold"):
        rows = _unroll_rows(ctx, arch)
        u1 = rows[0]
        best = min(rows, key=lambda r: float(r["time_per_transform_ns"]))
        tb = float(best["time_per_transform_ns"])
        tied = [r["unroll"] for r in rows if r is not best and is_tie(float(r["time_per_transform_ns"]), tb, ctx.th.period_pct)]
        holds &= best is not u1 and not is_tie(tb, float(u1["time_per_transform_ns"]), ctx.th.period_pct) \
            and float(best["syn_ach_area_um2"]) > float(u1["syn_ach_area_um2"])
        parts.append(f"{u1['config']}: {ns(float(u1['time_per_transform_ns']))} per transform at UNROLL 1, shortest "
                     f"{ns(tb)} at UNROLL {best['unroll']} ({pct(100 * (tb / float(u1['time_per_transform_ns']) - 1))}), "
                     f"tied within the {thr_period(ctx)} period variation with UNROLL {names(tied)}; area "
                     f"{area(float(u1['syn_ach_area_um2']))} -> {area(float(best['syn_ach_area_um2']))}")
    text = ("Unfolding (UNROLL micro-rotations per clock) divides a folded core's II by about UNROLL while the "
            "chained micro-rotations lengthen the clock period. At each row's achieved clock: " + "; ".join(parts)
            + ". The time per transform reaches a plateau rather than a single optimum.")
    return holds, text, {}


@claim("tech.unfold_pipelined", "tech", DERIVED, "derived_syn",
       [DESIGNS + ": unroll, syn_ach_period_ns, latency_ns, syn_ach_ff, time_per_transform_ns"],
       "coarser pipelining (UNROLL 2) keeps the pipelined cores' clock within the variation and shortens their "
       "latency beyond it with fewer flip-flops; larger UNROLL only slows them")
def _unfold_pipelined(ctx):
    parts, holds = [], True
    for arch in ("pipe", "rpipe"):
        rows = _unroll_rows(ctx, arch)
        u1, u2 = rows[0], rows[1]
        rest = rows[2:]
        p1, p2 = float(u1["syn_ach_period_ns"]), float(u2["syn_ach_period_ns"])
        l1, l2 = float(u1["latency_ns"]), float(u2["latency_ns"])
        holds &= (is_tie(p1, p2, ctx.th.period_pct) and l2 < l1 and not is_tie(l1, l2, ctx.th.period_pct)
                  and int(u2["syn_ach_ff"]) < int(u1["syn_ach_ff"])
                  and all(float(r["time_per_transform_ns"]) > p1 and not is_tie(float(r["time_per_transform_ns"]), p1, ctx.th.period_pct) for r in rest))
        parts.append(f"{u2['config']} closes at {ns(p2)} against {ns(p1)} for {u1['config']} (a tie), latency "
                     f"{ns(l1, 1)} -> {ns(l2, 1)}, flip-flops {u1['syn_ach_ff']} -> {u2['syn_ach_ff']}; UNROLL "
                     f"{names(r['unroll'] for r in rest)} close at {names(ns(float(r['syn_ach_period_ns'])) for r in rest)}")
    text = ("For the pipelined cores UNROLL is coarser pipelining: II stays 1, and only the stage count and the "
            "clock change. " + "; ".join(parts) + ". A second micro-rotation per stage fits in the period the "
            "multiplier stage or the input path already sets; more do not.")
    return holds, text, {}


@claim("tech.rotator", "tech", DERIVED, "syn",
       [DESIGNS + ": syn_common_area_um2, cyc_latency_cycles, gls_energy_per_transform_pj, "
        "pnr_energy_per_transform_pj, acc_peak_err_pu, syn_ach_period_ns, syn_ach_limiting_class",
        "results/synth/variation.csv"],
       "removing the multipliers makes both schedules smaller beyond the variation, two cycles shorter, lower in "
       "energy per transform and no less accurate at N = 14; the rotators' clock ties with the multiplier cores' "
       "and is limited by the input path")
def _rotator(ctx):
    parts, holds = [], True
    for r, m in (("rfold14", "fold14"), ("rpipe14", "pipe14")):
        da = 100 * (ctx.v(r, "syn_common_area_um2") / ctx.v(m, "syn_common_area_um2") - 1)
        e1, e2 = _ratio_line(ctx, r, m, "gls_energy_per_transform_pj"), _ratio_line(ctx, r, m, "pnr_energy_per_transform_pj")
        dl = int(ctx.row(m)["cyc_latency_cycles"]) - int(ctx.row(r)["cyc_latency_cycles"])
        holds &= (da < 0 and not is_tie(ctx.v(r, "syn_common_area_um2"), ctx.v(m, "syn_common_area_um2"), ctx.th.area_pct)
                  and e1 < 1 and e2 < 1 and dl > 0 and ctx.v(r, "acc_peak_err_pu") <= ctx.v(m, "acc_peak_err_pu")
                  and is_tie(ctx.v(r, "syn_ach_period_ns"), ctx.v(m, "syn_ach_period_ns"), ctx.th.period_pct)
                  and "in2reg" in ctx.row(r)["syn_ach_limiting_class"])
        parts.append(f"{r} against {m}: area {pct(da)}, latency {dl} cycles shorter, energy per transform x{times(e1)} "
                     f"post-synthesis and x{times(e2)} post-route (estimates), achieved clock {ns(ctx.v(r, 'syn_ach_period_ns'))} "
                     f"against {ns(ctx.v(m, 'syn_ach_period_ns'))} (a tie)")
    abl = [ctx.row(c) for c in ("rfold14-inputs0", "rpipe14-inputs0")]
    text = ("Rotating the input vector itself instead of a unit vector removes the coefficient datapath and its "
            "four multipliers. " + "; ".join(parts) + f". At N = 14 the rotator's peak error is no larger than the "
            f"CORDIC's ({pu(ctx.v('rfold14', 'acc_peak_err_pu'))} against {pu(ctx.v('fold14', 'acc_peak_err_pu'))}). "
            f"The rotators' clock is limited by the input path through the "
            f"gain compensation in front of the first register: with every input path declared false, "
            + names(f"{a['base_config']} closes at {ns(float(a['syn_ach_period_ns']))}" for a in abl)
            + "; that is another constraint set, not a clock these designs meet with their inputs timed.")
    return holds, text, {}


@claim("tech.depth", "tech", MEASURED, "syn",
       [DESIGNS + ": arch, precision, acc_peak_err_pu, syn_common_area_rom_um2, syn_common_area_um2"],
       "each doubling of the table depth roughly halves the LUT's peak error and grows its table and core area")
def _depth(ctx):
    rows = sorted((r for r in ctx.manifest() if r["arch"] == "lut"), key=lambda r: int(r["precision"]))
    errs = [float(r["acc_peak_err_pu"]) for r in rows]
    ratios = [a / b for a, b in zip(errs, errs[1:])]
    roms = [float(r["syn_common_area_rom_um2"]) for r in rows]
    cores = [float(r["syn_common_area_um2"]) for r in rows]
    holds = all(1.8 <= x <= 2.2 for x in ratios) and roms == sorted(roms) and cores == sorted(cores)
    text = (f"Table depth sets the LUT's error: each doubling of the quarter-wave intervals, from "
            f"{rows[0]['rom_intervals']} to {rows[-1]['rom_intervals']}, divides the peak error by "
            f"{times(min(ratios))} to {times(max(ratios))} (phase truncation to the table grid dominates), while the "
            f"two table copies grow from {area(roms[0])} to {area(roms[-1])} and the core from {area(cores[0])} to "
            f"{area(cores[-1])} at the common clock.")
    return holds, text, {"ratios": ratios}


@claim("tech.iterations", "tech", MEASURED, "rtl_accuracy",
       [DESIGNS + ": arch, precision, unroll, acc_peak_err_pu"],
       "each two added micro-rotations lower the CORDIC and rotator peak error, by a factor that shrinks as the "
       "error approaches the output rounding")
def _iterations(ctx):
    out, holds = [], True
    for arch in ("fold", "rfold"):
        rows = sorted((r for r in ctx.manifest() if r["arch"] == arch and r["unroll"] == "1"), key=lambda r: int(r["precision"]))
        errs = [float(r["acc_peak_err_pu"]) for r in rows]
        ratios = [a / b for a, b in zip(errs, errs[1:])]
        holds &= all(x > 1 for x in ratios) and ratios[-1] < ratios[0]
        out.append(f"{arch} N = {rows[0]['precision']} to {rows[-1]['precision']}: factors {', '.join(times(x) for x in ratios)}")
    lsb = float(ctx.row("fold16")["acc_peak_err_pu"]) / float(ctx.row("fold16")["acc_peak_err_lsb"])
    text = ("Iteration count, the precision of the angle path: each two more micro-rotations divide the peak error by "
            + "; ".join(out) + f" (the pipelined forms are bit-identical). The factor shrinks because the residual "
            f"angle falls towards the single output rounding, half an output LSB ({pu(lsb / 2)}).")
    return holds, text, {}


@claim("tech.wordlength", "tech", PREDICTED, "integer model of the RTL (results/accuracy/word_length_sweep.csv), not RTL simulation",
       ["results/accuracy/word_length_sweep.csv: config, parameter, title, bits, knee_bits, contract_bits_beyond_knee, is_contract"],
       "every contract word length lies at or beyond its knee, so no internal word dominates the error")
def _wordlength(ctx):
    rows = [r for r in ctx.csv("results/accuracy/word_length_sweep.csv") if r["is_contract"] == "yes"]
    holds = all(int(r["contract_bits_beyond_knee"]) >= 0 for r in rows)
    text = ("Internal word lengths, from a one-parameter-at-a-time study of the integer model (a prediction, not "
            "an RTL measurement): " + "; ".join(
                f"{r['config']} {r['title']} {r['bits']} bits, {r['contract_bits_beyond_knee']} beyond the knee at "
                f"{r['knee_bits']}" for r in rows)
            + ". The contract widths do not limit the error; the precision parameters above do.")
    return holds, text, {}


# ------------------------------------------------------------ what is not decided

@claim("lim.ties", "lim", DERIVED, "syn",
       ["results/synth/variation.csv (analysis/thresholds.py)", "results/summary/pareto_*.csv: status",
        "results/summary/cheapest.csv: resolved"],
       "some rankings of this summary are ties at the synthesis variation")
def _ties(ctx):
    th = ctx.th
    unresolved = [c["arch"] for c in table(ctx, "cheapest") if c["resolved"] != "yes"]
    by_tie = sorted({r["config"] for t in ("pareto_time", "pareto_ii", "pareto_latency") for r in table(ctx, t)
                     if r["status"] in ("front by a tie", "tied with the front")})
    text = (f"Ties. A difference is a tie when it is no larger than the synthesis variation of results/synth/"
            f"variation.csv: {pct(th.area_pct, 2)} in area ({th.describe('area')}) and {pct(th.period_pct, 2)} in "
            f"achieved period ({th.describe('period')}). At these thresholds the cheapest qualifying {names(unresolved)} "
            f"configuration{'s are' if len(unresolved) > 1 else ' is'} not resolved, and the front status of {names(by_tie)} rests on a tie. The thresholds "
            f"come from few runs; a smaller one would resolve some of these ties, and the build then stops at every "
            f"claim whose statement changes.")
    return bool(unresolved or by_tie), text, {"unresolved": unresolved, "tie_statuses": by_tie}


@claim("lim.ladder", "lim", MEASURED, "pnr",
       [DESIGNS + ": syn_ach_bracket_pct, pnr_achieved_period_ns, pnr_achieved_range_min_ns, pnr_achieved_range_max_ns"],
       "achieved clocks are ladder points; after layout only some pairs of the five designs are ordered beyond "
       "the measured tool noise")
def _ladder(ctx):
    rows = ctx.manifest()
    br = [float(r["syn_ach_bracket_pct"]) for r in rows]
    five = [ctx.row(c) for c in DEFAULTS_ORDER]
    resolved = []
    for i, a in enumerate(five):
        for b in five[i + 1:]:
            if float(a["pnr_achieved_range_max_ns"]) < float(b["pnr_achieved_range_min_ns"]):
                resolved.append(f"{a['config']} faster than {b['config']}")
            elif float(b["pnr_achieved_range_max_ns"]) < float(a["pnr_achieved_range_min_ns"]):
                resolved.append(f"{b['config']} faster than {a['config']}")
    pairs = len(five) * (len(five) - 1) // 2
    text = (f"Clock resolution. A post-synthesis achieved period is the smallest passing point of a ladder; the "
            f"true limit lies within a bracket of {pct(min(br))} to {pct(max(br))} below it. After layout the "
            f"five designs close at {names(f'{r['config']} {ns(float(r['pnr_achieved_period_ns']))}' for r in five)}; "
            f"allowing for the tool noise results/pnr measured, {len(resolved)} of the {pairs} pairs are ordered "
            f"({names(resolved)}), and results/pnr calls even these weak because the noise is a lower bound.")
    return len(resolved) < pairs, text, {"resolved_pairs": resolved}


@claim("lim.input_path", "lim", MEASURED, "syn",
       [DESIGNS + ": syn_ach_in2reg_slack_at_first_fail_ns, config"],
       "a part of the achieved clocks, lut256's among them, may depend on the input delay the synthesis flow assumes")
def _input_path(ctx):
    rows = ctx.manifest()
    dep = [r["config"] for r in rows if float(r["syn_ach_in2reg_slack_at_first_fail_ns"]) <= 0]
    holds = "lut256" in dep and 0 < len(dep) < len(rows)
    text = (f"Input timing. In {len(dep)} of the {len(rows)} configurations the input-to-register path fails or "
            f"has zero slack one ladder step below the achieved period ({names(dep)}), so their achieved clocks, "
            f"and every time derived from them here, may depend on the input delay the synthesis flow assumes "
            f"(a fixed share of the period). lut256's latency lead in a single loop is among them.")
    return holds, text, {"input_dependent": dep}


@claim("lim.estimates", "lim", ESTIMATED, "gls",
       [DESIGNS + ": gls_energy_per_transform_pj, pnr_energy_per_transform_pj, gls_duty_trace"],
       "power and energy are tool estimates; the two analyses order the five designs the same way by energy per "
       "transform")
def _estimates(ctx):
    pre = {c: ctx.v(c, "gls_energy_per_transform_pj") for c in DEFAULTS_ORDER}
    post = {c: ctx.v(c, "pnr_energy_per_transform_pj") for c in DEFAULTS_ORDER}
    order_pre = sorted(pre, key=pre.get)
    order_post = sorted(post, key=post.get)
    r = [post[c] / pre[c] for c in DEFAULTS_ORDER]
    float_trace = [c for c in DEFAULTS_ORDER if ctx.row(c)["gls_duty_trace"].endswith("trace_float.csv")]
    text = (f"Estimates. Every power and energy number is a tool estimate from simulated switching activity: "
            f"Design Compiler on the pre-layout netlist at the synthesis common clock (results/gls) and PrimePower on "
            f"the routed netlist at the place-and-route common period (results/pnr), both at the slow corner. The "
            f"post-route energy per transform is {times(min(r))} to {times(max(r))} times the pre-layout one, and both "
            f"order the five designs {' < '.join(order_post)}. Neither analysis was repeated, so its own variation is "
            f"not known. The robot-duty inputs of {names(float_trace)} came from the float64 loop, not from their own "
            f"RTL loop (results/gls).")
    return order_pre == order_post, text, {"order": order_post}


@claim("lim.scope", "lim", MEASURED, "robot",
       ["results/robot/cores.csv: fwd_input_peak_code, inv_input_peak_code"],
       "the robot loop exercises a small part of the input word")
def _scope(ctx):
    c = ctx.csv("results/robot/cores.csv")
    fwd = max(int(r["fwd_input_peak_code"]) for r in c)
    inv = max(int(r["inv_input_peak_code"]) for r in c)
    full = 2 ** 15
    text = (f"Scope. One library corner (the slow corner named in every stage above), one educational standard-cell "
            f"library, one robot trajectory and one load: the largest forward input code was {fwd:,} and the largest inverse input code {inv:,} of "
            f"{full:,} ({pct(100 * fwd / full)} and {pct(100 * inv / full)} of the signed 16-bit range), so the "
            f"finding that the choice of core does not change the tracking holds for this load only.")
    return fwd < full / 2, text, {}


def stale_inputs_claim(rows: list[dict]) -> str:
    """Sentence on cross-track inputs recorded with other hashes (not a claim: provenance)."""
    stale = [r for r in rows if r["equal"] != "yes"]
    if not stale:
        return "Every hash one track recorded for another track's file equals the file as it is now."
    by = {}
    for r in stale:
        by.setdefault(r["consumer"], set()).add(r["file"])
    return ("Some tracks recorded other tracks' files with hashes that differ from the files as they are now, so "
            "their own reports were built from older inputs (the joined values are not affected: every track "
            "measured the same RTL): " + "; ".join(f"{k}: {names(sorted(v))}" for k, v in sorted(by.items())) + ".")
