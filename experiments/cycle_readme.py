"""results/cycle/README.md, generated from the experiment's CSV and JSON files.

    python -m experiments.cycle_readme

Run after ``experiments.cycle``, ``experiments.cycle_gaps``,
``experiments.waveform``, ``experiments.workload`` and
``experiments.cycle_unroll``.  Every number in the README is read from
``cycle.csv``, ``cycle_record.json``, ``gaps.csv``, ``gaps_record.json``,
``waveform.csv``, ``waveform/*.csv``, ``workload.csv``,
``workload_record.json`` or ``unroll.csv``, and every finding names the file
and columns it comes from.
"""
from __future__ import annotations

import json
import sys
from typing import Callable, Iterable

from experiments import cycle
from experiments import cycle_gaps as gaps
from experiments import cycle_metrics as cm
from experiments import cycle_record as rec
from experiments import cycle_unroll as unroll
from experiments import waveform
from experiments import workload
from experiments.cycle_markdown import table, thousands
from parkfx import Config

README_PATH = cycle.OUT_DIR / "README.md"


def _num(value: str, digits: int = 0) -> str:
    return thousands(float(value), digits)


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _by_config(rows: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    return {r["config"]: r for r in rows}


def _extreme(rows: list[dict[str, str]], key: str,
             pick: Callable[[Iterable[float]], float] = max) -> tuple[dict[str, str], str]:
    """A row at the largest (or ``pick``) value of ``key`` and the names of every
    configuration at that value ("fold14 and pipe14" when tied)."""
    value = pick(float(r[key]) for r in rows)
    tied = [r for r in rows if float(r[key]) == value]
    return tied[0], _join([r["config"] for r in tied])


class Sources:
    """The experiment's result files, loaded once."""

    def __init__(self) -> None:
        self.record = json.loads(cycle.RECORD_PATH.read_text())
        self.reference = self.record["reference_simulator"]
        rows = rec.read_csv(cycle.CSV_PATH)
        self.cycle = [r for r in rows if r["sim"] == self.reference]
        self.cross = [r for r in rows if r["sim"] != self.reference]
        self.gap_record = json.loads(gaps.RECORD_PATH.read_text())
        gap_rows = rec.read_csv(gaps.CSV_PATH)
        self.gaps = [r for r in gap_rows if r["sim"] == self.gap_record["reference_simulator"]]
        self.gaps_cross = [r for r in gap_rows if r["sim"] != self.gap_record["reference_simulator"]]
        self.waves = rec.read_csv(waveform.SUMMARY_PATH)
        self.load = rec.read_csv(workload.CSV_PATH)
        self.load_record = json.loads(workload.RECORD_PATH.read_text())
        self.unroll = rec.read_csv(unroll.CSV_PATH)
        # The five designs: the manifest defaults and their rotator counterparts.
        self.defaults = [n for n in cycle.designs() if n in _by_config(self.cycle)]

    def default_rows(self, rows: list[dict[str, str]]) -> list[dict[str, str]]:
        """``rows`` of the five designs, in ARCH order."""
        by_config = _by_config(rows)
        return [by_config[n] for n in self.defaults if n in by_config]

    def load_rows(self, kind: str) -> list[dict[str, str]]:
        """Workload rows of the first clock of one kind, one per configuration, in
        table order."""
        labels = [r["clock"] for r in self.load if r["clock_kind"] == kind]
        return [r for r in self.load if labels and r["clock"] == labels[0]]


def _designs_text(s: Sources) -> str:
    return f"the five designs ({_join(s.defaults)})"


# --------------------------------------------------------------------------
# Findings: cycle behaviour
# --------------------------------------------------------------------------

def latency_finding(s: Sources) -> str:
    rows = s.cycle
    constant = sum(r["check_latency_constant"] == cm.PASS for r in rows)
    as_designed = sum(r["check_latency_vs_design"] == cm.PASS for r in rows)
    defaults = _join([f"{r['config']} {r['measured_latency_max']}" for r in s.default_rows(rows)])
    same_modes = sum(r["measured_latency_forward_min"] == r["measured_latency_inverse_min"]
                     == r["measured_latency_forward_max"] == r["measured_latency_inverse_max"]
                     for r in rows)
    return (f"**Latency is constant.** In {constant} of {len(rows)} configurations the latency "
            f"of all {_num(rows[0]['transactions'])} transactions of the run has one value, and "
            f"in {as_designed} of {len(rows)} it equals the design value ({defaults} edges for "
            "the five designs). Forward and inverse transactions take the same number of "
            f"edges in {same_modes} of {len(rows)}. (`cycle.csv`: `check_latency_constant`, "
            "`check_latency_vs_design`, `measured_latency_forward_*`, "
            "`measured_latency_inverse_*`)")


def ii_one_finding(s: Sources) -> str:
    designed = [r for r in s.cycle if r["check_ii_1"] != cm.NOT_APPLICABLE]
    passed = [r["config"] for r in designed if r["check_ii_1"] == cm.PASS]
    failed = [r["config"] for r in designed if r["check_ii_1"] != cm.PASS]
    text = (f"**II = 1 where the design promises it.** {len(passed)} of {len(designed)} "
            f"configurations designed for II = 1 measure an accept interval of exactly 1 edge "
            f"during start-up and after it, over the whole burst: {_join(passed)}.")
    if failed:
        text += f" **Failing:** {_join(failed)}."
    return text + " (`cycle.csv`: `check_ii_1`, `measured_ii_fill_*`, `measured_ii_steady_*`)"


def _counter_values(name: str) -> str:
    """Distinct values of the engine's multi-bit control signals during the
    in_ready-low edges between the first two burst acceptances."""
    _, wave = waveform.load_wave(name)
    first, second = wave.transactions[1], wave.transactions[2]
    stalled = [k for k in range(first.accept + 1, second.accept)
               if wave.values["in_ready"][k] == 0]
    notes = []
    for spec in wave.signals:
        if spec.group == "internal" and spec.width > 1:
            seen = sorted({wave.values[spec.label][k] for k in stalled} - {None})
            if seen:
                notes.append(f"`{spec.label}` steps through {len(seen)} values "
                             f"({seen[0]}..{seen[-1]})")
    return f", during which {_join(notes)} (`waveform/{name}.csv`)" if notes else ""


def folded_finding(s: Sources) -> str:
    slow = [r for r in s.cycle if r["measured_ii_steady_max"] and int(r["measured_ii_steady_max"]) > 1]
    if not slow:
        return ""
    listed = _join([f"{r['config']} {r['measured_ii_steady_max']}" for r in slow])
    text = (f"**Measured II above 1:** {listed} edges, each equal to its design value "
            "(`cycle.csv`: `measured_ii_steady_*`, `check_ii_vs_design`).")
    waves = _by_config(s.waves)
    for r in slow:
        w = waves.get(r["config"])
        if w is None:
            continue
        low = w["measured_ready_low_edges_max"]
        text += (f" In the waveform of {r['config']}, each II of {w['measured_ii_startup']} edges "
                 f"is 1 accept edge (the setup cycle that loads the request) plus {low} edges "
                 f"with `in_ready` low (`waveform.csv`: `measured_ready_low_edges_*`)"
                 f"{_counter_values(r['config'])}.")
    unrolled = [w for w in s.waves if Config.from_name(w["config"]).unroll > 1
                and Config.from_name(w["config"]).folded]
    for w in unrolled:
        cfg = Config.from_name(w["config"])
        text += (f" In {w['config']} the counter counts rotation cycles, not micro-rotations: "
                 f"each of its values stands for the {cfg.unroll} micro-rotations "
                 f"{cfg.unroll}·cnt .. {cfg.unroll}·cnt + {cfg.unroll - 1} applied by the "
                 f"chained copies in that cycle (docs/DESIGN.md 9.1; the derived row of "
                 f"`{w['figure']}`).")
    return text


def rotation_finding(s: Sources) -> str:
    rows = [w for w in s.waves if w["check_rotation_cycles"] != cm.NOT_APPLICABLE]
    if not rows:
        return ""
    ok = [w for w in rows if w["check_rotation_cycles"] == cm.PASS]
    listed = _join([f"{w['config']} {waveform_spread(w)}" for w in rows])
    fixed: dict[int, list[str]] = {}
    for w in rows:
        if w["measured_rotation_cycles_min"] == w["measured_rotation_cycles_max"]:
            rest = int(w["measured_latency_isolated"]) - int(w["measured_rotation_cycles_min"])
            fixed.setdefault(rest, []).append(w["config"])
    rest_text = "; ".join(f"{k} for {_join(v)}" for k, v in sorted(fixed.items(), reverse=True))
    return (f"**Rotation cycles seen in the waveforms.** Counted from the RTL signals (edges "
            "with `busy` high after an acceptance for a folded core; for a pipelined core the "
            "edge at which the last rotation stage's valid bit is high, minus the acceptance, "
            f"minus 1): {listed} per request; {len(ok)} of {len(rows)} equal C = ceil(N / "
            f"UNROLL) for every request drawn. Latency minus rotation cycles: {rest_text}. By "
            "design those are the load or pre-rotation register, the coefficient register and "
            "the two datapath stages of the cores that feed the multipliers (docs/DESIGN.md "
            "3.2, 3.5), against the load or pre-rotation register and the output register of "
            "the rotators (9.2): the rotators' 2-cycle lead at equal N_ITER is the datapath "
            "they do not have (`waveform.csv`: `measured_rotation_cycles_*`, "
            "`measured_latency_isolated`, `check_rotation_cycles`).")


def waveform_spread(w: dict[str, str]) -> str:
    lo, hi = w["measured_rotation_cycles_min"], w["measured_rotation_cycles_max"]
    return lo if lo == hi else f"{lo}..{hi}"


def burst_finding(s: Sources) -> str:
    rows = s.default_rows(s.cycle)
    listed = _join([f"{r['config']} {_num(r['measured_burst_duration'])}" for r in rows])
    ok = sum(r["check_burst_vs_design"] == cm.PASS for r in s.cycle)
    return (f"**Burst of {_num(rows[0]['burst_requests'])}, first input to last output:** "
            f"{listed} edges. In {ok} of {len(s.cycle)} configurations this equals "
            "(requests - 1) x II + latency, so after start-up a result leaves the core every II "
            "edges (`cycle.csv`: `measured_burst_duration`, `measured_output_interval_*`, "
            "`check_burst_vs_design`).")


def _gap_spread(rows: list[dict[str, str]], name: str) -> str:
    lo = min(int(r[f"{name}_min"]) for r in rows)
    hi = max(int(r[f"{name}_max"]) for r in rows)
    return str(lo) if lo == hi else f"{lo}..{hi}"


def gaps_finding(s: Sources) -> str:
    rows = [r for r in s.gaps if not r["error"]]
    if not rows:
        return ""
    stim = s.gap_record["stimulus"]
    latency_ok = sum(r["check_latency_vs_design"] == cm.PASS for r in rows)
    wait_ok = sum(r["check_wait_vs_design"] == cm.PASS for r in rows)
    ii1 = [r for r in rows if r["check_no_wait_at_ii_1"] != cm.NOT_APPLICABLE]
    ii1_ok = sum(r["check_no_wait_at_ii_1"] == cm.PASS for r in ii1)
    folded = [r for r in rows if r["check_no_wait_at_ii_1"] == cm.NOT_APPLICABLE]
    by = _by_config(rows)
    pairs = [(a, b) for a, b in (("fold14", "pipe14"), ("rfold14", "rpipe14"))
             if a in by and b in by]
    pair_text = "; ".join(
        f"{a} accepted a request every {by[a]['measured_mean_interval']} edges on average "
        f"against {by[b]['measured_mean_interval']} for {b} (x "
        f"{float(by[a]['measured_mean_interval']) / float(by[b]['measured_mean_interval']):.2f}"
        f", while its II is {int(by[a]['design_ii']) / int(by[b]['design_ii']):g} times "
        "larger), and "
        f"{by[a]['measured_waiting_requests']} of its {_num(by[a]['requests'])} requests "
        f"waited: {by[a]['measured_mean_wait']} edges per request on average over all "
        f"{_num(by[a]['requests'])}, {by[a]['measured_mean_wait_of_waiting']} edges per request "
        "that waited" for a, b in pairs)
    at_limit = sum(int(r["measured_wait_max"]) == int(r["design_ii"]) - 1 for r in folded)
    text = (f"**Random gaps.** With idle gaps uniform in 0..{gaps.GAP_MAX} edges between "
            f"{_num(rows[0]['requests'])} requests (`gaps.csv`, `gaps_record.json`), the latency "
            f"still equals the design value in {latency_ok} of {len(rows)} configurations "
            "(`check_latency_vs_design`). **`in_ready`:** every request waited exactly as the "
            "handshake predicts, max(0, previous acceptance + II - offer edge), in "
            f"{wait_ok} of {len(rows)} configurations (`check_wait_vs_design`); the "
            f"{len(ii1)} configurations with II = 1 never made a request wait ({ii1_ok} of "
            f"{len(ii1)}, `check_no_wait_at_ii_1`); in the {len(folded)} folded ones a request "
            "offered while the core rotated waited for it, and the largest wait was exactly "
            f"II - 1 edges in {at_limit} of {len(folded)} (`measured_wait_*`).")
    if pair_text:
        text += (" Under this sparse load (a request offered on average every "
                 f"{by[pairs[0][1]]['measured_mean_interval']} edges, as the II = 1 rows "
                 "accept them) the folded cores' II costs far less than in a continuous "
                 f"stream: {pair_text} (`measured_mean_interval`, "
                 "`measured_waiting_requests`, `measured_mean_wait`, "
                 "`measured_mean_wait_of_waiting`).")
    return text


def reset_finding(s: Sources) -> str:
    rows = [r for r in s.gaps if not r["error"]]
    if not rows:
        return ""
    ok = sum(r["check_first_after_reset"] == cm.PASS for r in rows)
    flushed = _gap_spread([{"flushed_min": r["flushed"], "flushed_max": r["flushed"]}
                           for r in rows], "flushed")
    firsts = _join([f"{r['config']} {r['measured_reset_to_output_min']}"
                    for r in s.default_rows(rows)])
    return (f"**First result after a reset.** Each run has {rows[0]['resets']} resets (the "
            f"power-up reset and {int(rows[0]['resets']) - 1} with work in flight), each followed "
            "by a request offered at the first edge after it. In "
            f"{ok} of {len(rows)} configurations every such request was accepted 1 edge after "
            "the reset edge, i.e. `in_ready` is high at the first edge after a reset even in a "
            "folded core that was busy, and its result came with the design latency "
            f"(`check_first_after_reset`). Reset edge to first output: {firsts} edges for "
            "the five designs (`measured_reset_to_output_*`). The resets discarded "
            f"{flushed} requests in flight per run, and no result of one of them appeared "
            "afterwards (`flushed`, `oracle_stale`, `oracle_duplicates`).")


def oracle_finding(s: Sources) -> str:
    rows = s.cycle + s.cross + s.gaps + s.gaps_cross

    def total(column: str) -> int:
        return sum(int(r[column] or 0) for r in rows)

    return (f"**Every result is bit-exact.** {_num(str(total('oracle_transactions')))} "
            f"transactions in {len(rows)} runs of both streams: {total('oracle_mismatches')} "
            f"integer-oracle mismatches, {total('oracle_losses')} losses, "
            f"{total('oracle_duplicates')} duplicates, {total('oracle_stale')} stale results "
            "(`cycle.csv`, `gaps.csv`: `oracle_*`).")


def cross_sim_finding(s: Sources) -> str:
    text = ""
    for rows, name in ((s.cross, "cycle.csv"), (s.gaps_cross, "gaps.csv")):
        if not rows:
            continue
        same = [r["config"] for r in rows if r["check_cross_sim"] == cm.PASS]
        differ = [r["config"] for r in rows if r["check_cross_sim"] != cm.PASS]
        text += (f" The {rows[0]['simulator']} event logs of "
                 f"{_join(same) if same else 'no configuration'} in `{name}` are "
                 f"byte-identical to {s.cycle[0]['simulator']}'s.")
        if differ:
            text += f" **Different:** {_join(differ)}."
    agree = [w for w in s.waves if w["check_xcheck_waveform"] == cm.PASS]
    if s.waves:
        text += (f" In the waveform runs, {len(agree)} of {len(s.waves)} configurations give "
                 "the same value on every design signal both simulators dump, at every edge "
                 "(`waveform.csv`: `check_xcheck_waveform`).")
    return f"**Two simulators agree.**{text} (`check_cross_sim`)" if text else ""


# --------------------------------------------------------------------------
# Findings: unfolding
# --------------------------------------------------------------------------

def unroll_finding(s: Sources) -> str:
    rows = s.unroll
    if not rows:
        return ""
    ok = sum(r["check_vs_design"] == cm.PASS for r in rows)
    kinds = list(dict.fromkeys(r["arch"] for r in rows))

    def ends(arch: str) -> tuple[dict[str, str], dict[str, str]]:
        mine = [r for r in rows if r["arch"] == arch]
        return mine[0], mine[-1]

    parts = []
    for arch in kinds:
        a, b = ends(arch)
        parts.append(f"{a['config']} to {b['config']} latency {a['measured_latency']} to "
                     f"{b['measured_latency']}, II {a['measured_ii']} to {b['measured_ii']}")
    unrolls = sorted({int(r["unroll"]) for r in rows})
    text = (f"**Unfolding shortens the schedule by C, nothing else.** For UNROLL in "
            f"{', '.join(map(str, unrolls))} at N = {rows[0]['n_iter']}, {ok} of {len(rows)} "
            "configurations measure the latency and II of table 9.3 with C = ceil(N / UNROLL): "
            f"{'; '.join(parts)} (`unroll.csv`). Only the C rotation cycles shrink; the fixed "
            "stages stay, so the latency falls from C + 4 (or C + 2) towards 5 (or 3) and not "
            "in proportion to UNROLL. For the folded cores the II falls with it (C + 1); for "
            "the pipelined cores it is 1 at every UNROLL, and unrolling only removes pipeline "
            "registers and latency.")
    if not any(r["latency_ns"] for r in rows):
        text += (" Whether the shorter schedule is faster in time depends on how much the "
                 "longer combinational chain stretches the clock period, which this "
                 "experiment does not measure; no achieved clock of the current RTL was "
                 "available when this file was generated (`unroll.csv`: `clock_source`).")
    return text


def unroll_time_finding(s: Sources) -> str:
    """Latency and result interval in ns against UNROLL, with what limits the
    clock and which differences are within the synthesis period variation."""
    rows = s.unroll
    kinds = list(dict.fromkeys(r["arch"] for r in rows))
    mine = {arch: [r for r in rows if r["arch"] == arch] for arch in kinds}
    if not rows or not all(r["latency_ns"] for r in rows):
        return ""
    unrolls = ", ".join(dict.fromkeys(r["unroll"] for r in rows))
    series = "; ".join(time_change(arch, mine[arch]) for arch in kinds)
    text = (f"**Unfolding in time.** {limiter_text(rows)} At each configuration's achieved "
            "post-synthesis clock of the current RTL (pre-layout static timing, measured by "
            f"the synthesis track), over UNROLL {unrolls}: {series}.")
    if any(r["latency_ns_shortest"] for r in rows):
        text += (f" {tie_text(s)} Shortest latency, and so the shortest single loop (a joint "
                 "update is two latencies): "
                 + _join([f"{arch} {_best_unrolls(mine[arch], 'latency_ns')}" for arch in kinds])
                 + ". Shortest result interval, which sets the throughput of a stream: "
                 + _join([f"{arch} {_best_unrolls(mine[arch], 'ii_ns')}" for arch in kinds])
                 + ".")
    ablation = ablation_text(s, "unroll")
    if ablation:
        text += " " + ablation + ablation_scope(s)
    return text + (" (`unroll.csv`: `latency_ns`, `ii_ns`, `achieved_period_ns`, "
                   "`clock_limiter`, `latency_ns_shortest`, `ii_ns_shortest`)")


def _marked(row: dict[str, str], key: str) -> str:
    mark = row.get(f"{key}_shortest", "")
    return row[key] + (f" ({mark})" if mark else "")


def time_change(arch: str, mine: list[dict[str, str]]) -> str:
    """Periods, latencies and result intervals in ns of one kind over UNROLL,
    the shortest and its ties marked."""
    return (f"{arch} period {', '.join(r['achieved_period_ns'] for r in mine)} ns, latency "
            f"{', '.join(_marked(r, 'latency_ns') for r in mine)} ns, result interval "
            f"{', '.join(_marked(r, 'ii_ns') for r in mine)} ns")


def ablation_scope(s: Sources) -> str:
    """Which UNROLL gives a rotator kind its shortest latency with every input
    path declared false.  Times are compared only within that constraint set,
    and only for a kind whose every UNROLL row the ablation ran; otherwise the
    sentence says which rows it did not run, naming those whose input path
    fails or sits at zero slack one step below (their ablation period is
    unknown)."""
    rows = ablation_rows(s)
    ran = {a["config"]: a for a in rows}
    kinds = list(dict.fromkeys(Config.from_name(a["config"]).arch for a in rows))
    mine = {arch: [r for r in s.unroll if r["arch"] == arch and r["measured_latency"]]
            for arch in kinds}
    partial = [arch for arch in kinds if mine[arch]
               and not all(r["config"] in ran for r in mine[arch])]
    complete = [arch for arch in kinds if mine[arch] and arch not in partial]
    text = ""
    if partial:
        runs = _join([f"{arch} at UNROLL "
                      + _join([r["unroll"] for r in mine[arch] if r["config"] in ran])
                      for arch in partial])
        unknown = [r for arch in partial for r in mine[arch]
                   if r["config"] not in ran and _input_dependent(r)]
        text += (f" Which UNROLL gives {_join(partial)} the shortest latency under that "
                 f"constraint set is not measured: the ablation ran {runs} only")
        if unknown:
            text += (f", and {_join([_slack(r) for r in unknown])}, whose input path also "
                     "fails or sits at zero slack one step below the achieved period, were not "
                     "run with input paths false, so their periods under it are unknown")
        text += ("; times of the two constraint sets are not compared here "
                 "(`input_path_at_first_fail`).")
    pct = _variation(s)
    for arch in complete:
        times = {r["config"]: int(r["measured_latency"]) * float(ran[r["config"]]
                                                                ["inputs_false_period_ns"])
                 for r in mine[arch]}
        best = min(times.values())
        first = [r["unroll"] for r in mine[arch] if times[r["config"]] == best]
        ties = [r["unroll"] for r in mine[arch] if times[r["config"]] != best
                and pct is not None and times[r["config"]] <= best * (1 + pct / 100)]
        text += (f" With every input path false, at each row's ablation period (all "
                 f"{len(mine[arch])} UNROLL rows of {arch} run in the ablation), the shortest "
                 f"{arch} latency is at UNROLL {' and '.join(first)} ({best:.2f} ns)"
                 + (f", tied with UNROLL {_join(ties)}" if ties else "") + ".")
    return text


def ablation_bound(s: Sources) -> str:
    """What the ablation shows about a register-to-register slack one step below
    the achieved period: rows whose reg2reg paths failed there under the default
    constraints and that closed below that period with every input path false."""
    rows = [a for a in ablation_rows(s) if a.get("reg2reg_slack_at_first_fail_ns", "")
            .startswith("-") and a.get("first_fail_below_ns")
            and float(a["inputs_false_period_ns"]) < float(a["first_fail_below_ns"])]
    if not rows:
        return ""
    return (" A register-to-register slack one step below does not bound what such a row "
            "reaches when its input path co-fails: under the default constraints the "
            "register-to-register paths of "
            + _join([f"{a['config']} failed at {a['first_fail_below_ns']} ns (slack "
                     f"{a['reg2reg_slack_at_first_fail_ns']} ns)" for a in rows])
            + ", yet with every input path false they closed at "
            + _join([f"{a['inputs_false_period_ns']} ns" for a in rows])
            + (" respectively" if len(rows) > 1 else "")
            + " (`workload_record.json`: `inputs_false_ablation`).")


def _best_unrolls(mine: list[dict[str, str]], key: str) -> str:
    """"UNROLL 7 (tied with 14)" for one kind and one time column."""
    best = [r["unroll"] for r in mine if r[f"{key}_shortest"] == unroll.SHORTEST]
    ties = [r["unroll"] for r in mine if r[f"{key}_shortest"] == unroll.TIE]
    return (f"UNROLL {' and '.join(best)}"
            + (f" (tied with {_join(ties)})" if ties else ""))


def _on_chain(limiter: str) -> bool:
    """Whether a ``clock_limiter`` names a rotation-chain stage."""
    return bool(limiter) and any(stage.endswith("rotation")
                                 for stage in limiter.split()[-1].split("="))


def _input_dependent(r: dict[str, str]) -> bool:
    return r.get("input_path_at_first_fail", "") in workload.INPUT_DEPENDENT


def _slack(r: dict[str, str]) -> str:
    return f"{r['config']} (in2reg {r['in2reg_slack_at_first_fail_ns']} ns)"


def _path_class(r: dict[str, str]) -> str:
    return r["clock_limiter"].split()[0]


def limiter_text(rows: list[dict[str, str]]) -> str:
    """What limits the achieved clock at UNROLL 1 and above it (``clock_limiter``),
    and, per kind, what the step from UNROLL 1 to 2 changes: the stage for the
    kinds whose UNROLL 1 clock a datapath stage sets; only the worst path class
    for the rotators, whose input path may still hold the clock above UNROLL 1
    (``input_path_at_first_fail``)."""
    above = [r for r in rows if r["unroll"] != "1" and r["clock_limiter"]]
    ones = [r for r in rows if r["unroll"] == "1" and r["clock_limiter"]]
    if not above or not ones:
        return ""
    chain = [r for r in above if _on_chain(r["clock_limiter"])]
    text = ("Above UNROLL 1 the path that fails first one ladder step below the achieved "
            "period ends in the rotation chain (a `rotation` or `rot_rotation` stage) in "
            f"{len(chain)} of {len(above)} rows; at UNROLL 1 it is "
            + _join([f"{r['config']} {r['clock_limiter']}" for r in ones])
            + " (`clock_limiter`).")
    second = {r["arch"]: r for r in rows if r["unroll"] == "2" and r["clock_limiter"]}
    moved = [r for r in ones if not _on_chain(r["clock_limiter"]) and r["arch"] in second]
    if moved:
        text += (f" For {_join([r['arch'] for r in moved])} the step from UNROLL 1 to 2 brings "
                 "the rotation chain into the path that fails first ("
                 + _join([f"{second[r['arch']]['config']} {second[r['arch']]['clock_limiter']}"
                          for r in moved]) + ").")
    kept = [r for r in ones if _on_chain(r["clock_limiter"]) and r["arch"] in second]
    if kept:
        kinds = [r["arch"] for r in kept]
        changes = _join([f"{r['config']} {_path_class(r)} to {second[r['arch']]['config']} "
                         f"{_path_class(second[r['arch']])}" for r in kept])
        text += (f" For {_join(kinds)} the failing stage is the same rotation registers at "
                 "UNROLL 1 and 2; the step changes only which path class fails worst "
                 f"({changes}).")
        mine = [r for r in rows if r["arch"] in kinds and r["unroll"] != "1"
                and r["input_path_at_first_fail"]]
        held = [r for r in mine if _input_dependent(r)]
        if held:
            clear_from = sorted({int(r["unroll"]) for r in mine}
                                - {int(r["unroll"]) for r in held})
            last = max(int(r["unroll"]) for r in held)
            after = [u for u in clear_from if u > last]
            text += (" Their input path still fails or sits at zero slack one step below in "
                     + _join([_slack(r) for r in held]) + " (`in2reg_slack_at_first_fail_ns`), "
                     "so those clocks may depend on the input delay as well"
                     + (f"; from UNROLL {after[0]} on it has positive slack there"
                        if after and len(after) == len(clear_from) else "") + ".")
    return text


def _variation(s: Sources) -> float | None:
    v = s.load_record.get("period_variation")
    return float(v["pct"]) if v else None


def ablation_rows(s: Sources) -> list[dict[str, str]]:
    """The input-path ablation the workload step recorded (current RTL only)."""
    return (s.load_record.get("inputs_false_ablation") or {}).get("rows", [])


def ablation_text(s: Sources, what: str, intro: bool = True) -> str:
    """What the rotators' times would be with every input path declared false:
    ``what`` = "unroll" (latency and result interval) or "workload" (joint update)."""
    rows = ablation_rows(s)
    cycles = {r["config"]: r for r in s.unroll}
    load = _by_config(s.load_rows("achieved"))
    parts = []
    for a in rows:
        base, free = float(a["achieved_period_ns"]), float(a["inputs_false_period_ns"])
        if what == "unroll" and a["config"] in cycles:
            c = cycles[a["config"]]
            parts.append(f"{a['config']} {free:.3f} ns instead of {base:.3f} ns, latency "
                         f"{int(c['measured_latency']) * free:.2f} instead of {c['latency_ns']} ns, "
                         f"result interval {int(c['measured_ii']) * free:.2f} instead of "
                         f"{c['ii_ns']} ns")
        elif what == "workload" and a["config"] in load:
            r = load[a["config"]]
            parts.append(f"{a['config']} {free:.3f} ns instead of {base:.3f} ns, a joint update of "
                         f"{int(r['joint_update_cycles']) * free:.1f} instead of "
                         f"{r['joint_update_ns']} ns")
    if not parts:
        return ""
    limited = _join([f"{a['config']} ({a['clock_limiter']})" for a in rows])
    plural = len(rows) > 1
    first = (f"The achieved clock{'s' if plural else ''} of {limited} "
             f"{'are' if plural else 'is'} set first by {'their' if plural else 'its'} input "
             "path (in2reg: from the x, y and theta pins, after the input delay the synthesis "
             "flow assumes, through the rotator's input scaling into its first rotation "
             "register; `results/synth/README.md`). " if intro else "")
    return (first + "With every input path declared false, a different constraint set that this "
            "experiment quotes but never uses in its tables, the synthesis track measured "
            f"{_join(parts)} (cycles measured here x the ablation period; "
            "`workload_record.json`: `inputs_false_ablation`).")


NEAR_THRESHOLD_POINTS = 1.0   # a tie this close to the threshold (percentage points) is named


def _ties(rows: list[dict[str, str]]) -> list[tuple[float, str]]:
    """Every time marked tie in ``rows``: (percent above the shortest of its kind,
    "fold14u14 result interval")."""
    words = {"latency_ns": "latency", "ii_ns": "result interval"}
    return sorted(((float(r[f"{key}_vs_shortest_pct"]), f"{r['config']} {word}")
                   for r in rows for key, word in words.items()
                   if r.get(f"{key}_shortest") == unroll.TIE), reverse=True)


def tie_text(s: Sources) -> str:
    """The tie rule, the set its threshold comes from, every tie with its
    margin, and the two limits of the rule: the threshold was measured on a
    path class other than the one that limits the tied rows, and each achieved
    period is resolved only to its ladder step."""
    v = s.load_record.get("period_variation")
    if not v:
        return ""
    pct = float(v["pct"])
    text = (f"Times within {pct:.1f} % of the shortest of their kind are marked ties: "
            "synthesis alone moved the achieved period of configurations that should be "
            "equal by that much")
    defining = v.get("defining_rows") or []
    if defining:
        text += ("; the threshold is the spread of the " + _join([
            f"{d['set']} ({d['members']} configurations, {d['min']} ns for {d['min_config']} "
            f"to {d['max']} ns for {d['max_config']})" for d in defining]))
    text += f" (`{v['source']}`, quoted in `workload_record.json`)."
    ties = _ties(s.unroll)
    if not ties:
        return text
    tied_rows = {name.split()[0] for _, name in ties}
    by = _by_config(s.unroll)
    chain = [n for n in tied_rows if _on_chain(by[n]["clock_limiter"])]
    sets = " ".join(d["set"] for d in defining)
    text += (" The ties are " + _join([f"{name} {p:.1f} %" for p, name in ties])
             + " above the shortest (`latency_ns_vs_shortest_pct`, `ii_ns_vs_shortest_pct`).")
    if chain and defining and "rotation" not in sets:
        share = (f"All {len(tied_rows)}" if len(chain) == len(tied_rows)
                 else f"{len(chain)} of the {len(tied_rows)}")
        text += (f" {share} tied rows have their clock limited "
                 "first by the rotation chain (`clock_limiter`), while the threshold was "
                 "measured on another path class, so their tie marks rest on a variation "
                 "borrowed from it")
        near = [f"{name} ({p:.1f} %)" for p, name in ties if p >= pct - NEAR_THRESHOLD_POINTS]
        text += (f"; {_join(near)} lie within {NEAR_THRESHOLD_POINTS:g} point of the threshold "
                 "and are the least certain." if near else ".")
    brackets = [float(r["period_bracket_pct"]) for r in s.unroll
                if r["unroll"] != "1" and r.get("period_bracket_pct")]
    if brackets:
        text += (" Each achieved period is also resolved only to its ladder step: the true "
                 "limit lies between it and the first failing period below, "
                 f"{min(brackets):.1f} to {max(brackets):.1f} % lower for the UNROLL > 1 rows "
                 "(`period_bracket_pct`).")
    return text


# --------------------------------------------------------------------------
# Findings: workload
# --------------------------------------------------------------------------

def _times(rows: list[dict[str, str]], defaults: list[str]) -> str:
    """Joint-update times of ``rows`` (one clock kind): "80.0 / 360.0 ns at the ... clock"."""
    timed = [r for r in rows if r["clock_mhz"]]
    label = timed[0]["clock"]
    text = f"{' / '.join(_num(r['joint_update_ns'], 1) for r in timed)} ns at the {label} clock"
    if "MHz" not in label:
        text += f" ({' / '.join(r['clock_mhz'] for r in timed)} MHz)"
    names = [r["config"] for r in timed]
    return text + ("" if names == defaults else f" of {_join(names)}")


def single_loop_finding(s: Sources) -> str:
    per_kind = [s.default_rows(s.load_rows(k))
                for k in dict.fromkeys(r["clock_kind"] for r in s.load)]
    times = [_times(rows, s.defaults) for rows in per_kind if any(r["clock_mhz"] for r in rows)]
    assumed = s.default_rows(s.load_rows("assumed"))
    clock = assumed[0]["clock"]
    worst, worst_names = _extreme(assumed, "tick_share_pct")
    overall, overall_names = _extreme(s.load_rows("assumed"), "tick_share_pct")
    cycles = _join([f"{r['config']} {r['joint_update_cycles']}" for r in assumed])
    text = (f"**Single joint update (forward + inverse latency):** {cycles} cycles, that is "
            f"{_join(times)}. Among the five designs the largest share of the "
            f"{_num(worst['tick_budget_cycles'])}-cycle tick budget at {clock} is "
            f"{float(worst['tick_share_pct']):g} % ({worst_names})")
    if overall["config"] != worst["config"]:
        text += (f"; over all {len(s.load_rows('assumed'))} configurations it is "
                 f"{float(overall['tick_share_pct']):g} % ({overall_names})")
    handoff = ""
    if worst.get("max_control_rate_handoff_khz"):
        handoff = (f", or {_num(worst['max_control_rate_handoff_khz'], 1)} kHz with the one-edge "
                   f"hand-offs between dependent transforms ({worst['joint_period_handoff_cycles']}-cycle "
                   "loop period; the closed-loop finding below compares that turnaround with the robot loop)")
    return text + (
        f". Counting the transforms only, even the slowest of the five for one loop "
        f"({worst_names}) could close one joint's loop at "
        f"{_num(worst['max_control_rate_khz'], 1)} kHz{handoff}. Software controller time and "
        "processor-core transfers are not included. (`workload.csv`: `joint_update_cycles`, "
        "`joint_update_ns`, `tick_share_pct`, `max_control_rate_khz`"
        + (", `max_control_rate_handoff_khz`" if handoff else "") + ")")


def idle_finding(s: Sources) -> str:
    timed = [r for r in s.load if r["clock_mhz"]]
    least, least_names = _extreme(timed, "tick_idle_pct", min)
    rate = float(s.load_rows("assumed")[0]["tick_budget_cycles"])
    achieved = [r for r in s.load_rows("achieved") if r["clock_mhz"]]
    at_achieved = ""
    if achieved and least["clock_kind"] != "achieved":
        most, most_names = _extreme(achieved, "tick_share_pct")
        at_achieved = (f"; at the achieved post-synthesis clocks at most "
                       f"{float(most['tick_share_pct']):g} % ({most_names})")
    return (f"**At the 10 kHz control tick every design is idle almost all the time.** With "
            f"one forward and one inverse transform per joint per tick, the core has work in "
            f"flight for at most {float(least['tick_share_pct']):g} % of the tick "
            f"({least_names} at the {least['clock']} clock{at_achieved}); "
            f"it is idle for at least {float(least['tick_idle_pct']):g} % of it in every one of "
            f"the {len(timed)} rows with a clock (`tick_idle_pct`). The tick budget is "
            f"{_num(str(rate))} cycles at that clock. Neither the latency nor the II of any "
            "configuration measured here comes close to limiting one joint's current loop.")


def _seq_change(rows: list[dict[str, str]]) -> str:
    return _join([f"{r['config']} from {_num(r['joints_per_tick_sequential'])} to "
                  f"{_num(r['joints_per_tick_sequential_handoff'])}" for r in rows])


def robot_finding(s: Sources) -> str:
    rows = [r for r in s.load_rows("assumed") if r["robot_span_edges"]]
    if not rows:
        return ""
    same = sum(r["check_robot_latencies"] == cm.PASS for r in rows)
    model = sum(r["check_robot_handoff"] == cm.PASS for r in rows)
    timed = [r for r in s.load if r["clock_mhz"]]
    unchanged = sum(r["joints_per_tick_streamed"] == r["joints_per_tick_streamed_handoff"]
                    for r in timed)
    handoffs = sorted({r["robot_handoff_edges"] for r in rows})
    names = _join([r["config"] for r in rows])
    stale = [r for r in rows if r["robot_rtl"] != workload.CURRENT_RTL]
    if not stale:
        lead = (f"**Closed-loop latencies equal the stream latencies.** With the RTL in the "
                f"robot demo's closed loop, run on the current RTL (`robot_rtl`), every forward "
                f"and inverse transaction of {names} took the latency measured here ({same} of "
                f"{len(rows)}; `check_robot_latencies`). ")
    else:
        lead = (f"**Robot closed loop, traces of {robot_revisions(stale)}.** "
                f"`results/robot/metrics.json` does not show that the RTL-in-the-loop traces of "
                f"{_join([r['config'] for r in stale])} were simulated on the RTL measured here "
                "(`robot_rtl`; `workload_record.json`: `robot_traces`), so what follows compares "
                "this RTL's stream measurements with those traces and does not measure the "
                "closed loop of the current RTL. In those traces every forward and inverse "
                f"transaction of {names} took the latency measured here ({same} of {len(rows)}; "
                "`check_robot_latencies`). ")
    return (
        lead +
        "**The excluded turnaround is not zero:** in that loop each request that depends on a "
        f"result transfers {' or '.join(handoffs)} edge after it, so one joint update spans "
        f"{_join([r['config'] + ' ' + r['robot_span_edges'] for r in rows])} edges from forward "
        "input to inverse output, and back-to-back ticks start "
        f"{' / '.join(r['robot_period_edges'] for r in rows)} edges apart (`robot_handoff_edges`, "
        "`robot_span_edges`, `robot_period_edges`, from the traces named in "
        f"`results/robot/metrics.json`). The one-edge hand-off model predicts all of them "
        f"({model} of {len(rows)}, `check_robot_handoff`). The hand-offs cost most where the "
        f"latency is shortest: at the {rows[0]['clock']} clock, joints per tick one after "
        f"another fall {_seq_change(s.default_rows(s.load_rows('assumed')))}, while the "
        f"streamed bound is unchanged in {unchanged} of {len(timed)} rows with a clock "
        "(`joints_per_tick_sequential_handoff`, `joints_per_tick_streamed_handoff`).")


def robot_revisions(rows: list[dict[str, str]]) -> str:
    """"an RTL revision that results/robot does not record" (or several states)."""
    words = {workload.NOT_RECORDED: "an RTL revision that `results/robot` does not record",
             workload.OTHER_RTL: "another RTL revision",
             workload.CURRENT_RTL: "the current RTL"}
    return _join(list(dict.fromkeys(words[r["robot_rtl"]] for r in rows)))


def handoff_limitation(s: Sources) -> str:
    """How far the robot loop backs the one-edge hand-off model."""
    rows = [r for r in s.load_rows("assumed") if r["robot_span_edges"]]
    text = ("The joint-update time is the hardware contribution only: software controller time "
            "and processor-core transfers are excluded. The *with hand-offs* columns add only "
            "the minimum one-edge turnaround of the registered interface")
    if not rows:
        return text + ", an estimate that no robot run checks."
    names = _join([r["config"] for r in rows])
    held = [r for r in rows if r["check_robot_handoff"] == cm.PASS]
    stale = [r for r in rows if r["robot_rtl"] != workload.CURRENT_RTL]
    if not stale:
        return (text + f"; the robot loop, run on the current RTL, measures it for {names} "
                f"({len(held)} of {len(rows)} agree, `check_robot_handoff`).")
    return (text + f". The robot traces of {names} agree with it ({len(held)} of {len(rows)}, "
            f"`check_robot_handoff`), but they are traces of {robot_revisions(stale)} "
            "(`robot_rtl`), so for the current RTL the hand-off remains an estimate; it becomes "
            "a measurement of this RTL when `results/robot/metrics.json` records the RTL "
            "SHA-256 of its runs and they equal the current files.")


def latency_groups(rows: list[dict[str, str]]) -> list[list[dict[str, str]]]:
    """Configurations with the same joint-update cycles but more than one II,
    one group per joint-update value, in increasing order of it."""
    groups: dict[int, list[dict[str, str]]] = {}
    for r in rows:
        groups.setdefault(int(r["joint_update_cycles"]), []).append(r)
    return [g for _, g in sorted(groups.items()) if len({r["measured_ii"] for r in g}) > 1]


def _group_text(group: list[dict[str, str]]) -> str:
    return (f"{' = '.join(r['config'] for r in group)} ({group[0]['joint_update_cycles']} "
            f"cycles; II {_join([r['measured_ii'] for r in group])})")


def schedule_pairs(s: Sources, rows: list[dict[str, str]]) -> list[tuple[dict, dict]]:
    """Pairs of designs of one family and precision with the same joint update
    and different II (folded against pipelined: fold14/pipe14, rfold14/rpipe14);
    without such a pair among the designs, the same-family pairs of the largest
    group of equal joint updates."""
    by = _by_config(rows)
    pairs = []
    for name in s.defaults:
        a = Config.from_name(name)
        for other in s.defaults:
            b = Config.from_name(other)
            if (name in by and other in by and a.family == b.family
                    and a.precision == b.precision and a.ii > b.ii
                    and by[name]["joint_update_cycles"] == by[other]["joint_update_cycles"]):
                pairs.append((by[other], by[name]))
    if pairs:
        return pairs
    # No such pair among the designs: within the group of equal joint updates
    # that holds the most designs, the family of its first design.
    best, best_count = [], 0
    for group in latency_groups(rows):
        family = next((Config.from_name(r["config"]).family for r in group
                       if r["config"] in s.defaults), None)
        same = [r for r in group if Config.from_name(r["config"]).family == family]
        count = sum(r["config"] in s.defaults for r in group)
        if len({r["measured_ii"] for r in same}) > 1 and count > best_count:
            best = [(min(same, key=lambda r: int(r["measured_ii"])),
                     max(same, key=lambda r: int(r["measured_ii"])))]
            best_count = count
    return best


def pair_at_achieved(s: Sources, fast: str, slow: str) -> str:
    """The same comparison at the two designs' achieved clocks, with whether
    their periods differ by more than the synthesis period variation."""
    by = _by_config(s.load_rows("achieved"))
    a, b = by.get(fast), by.get(slow)
    if a is None or b is None or not (a["clock_mhz"] and b["clock_mhz"]):
        return ""
    pa, pb = (1000 / float(r["clock_mhz"]) for r in (a, b))
    if a["clock_mhz"] == b["clock_mhz"]:
        same = f"the same {a['clock_mhz']} MHz"
    else:
        pct = _variation(s)
        lo, hi = sorted((pa, pb))
        tied = pct is not None and hi <= lo * (1 + pct / 100)
        same = (f"{a['clock_mhz']} and {b['clock_mhz']} MHz"
                + (", within the synthesis period variation" if tied else ""))
    return (f" At their achieved clocks ({same}): {_num(a['joints_per_tick_streamed'])} against "
            f"{_num(b['joints_per_tick_streamed'])} streamed, "
            f"{_num(a['joints_per_tick_sequential'])} against "
            f"{_num(b['joints_per_tick_sequential'])} one after another, "
            f"{a['stream_throughput_mtps']} against {b['stream_throughput_mtps']} million "
            "transforms per second.")


def throughput_finding(s: Sources) -> str:
    assumed = s.load_rows("assumed")
    rows = s.default_rows(assumed)
    clock = rows[0]["clock"]
    rates = _join([f"{r['config']} {r['stream_throughput_mtps']}" for r in rows])
    text = (f"**Stream of independent transforms:** throughput = f / II, at the {clock} clock "
            f"{rates} million transforms per second (`workload.csv`: "
            "`stream_throughput_mtps`).")
    for fast, slow in schedule_pairs(s, assumed):
        ratio = int(slow["measured_ii"]) / int(fast["measured_ii"])
        text += (
            f" {fast['config']} and {slow['config']} have the same latency, so the same "
            f"{fast['joint_update_cycles']}-cycle joint update, but II {fast['measured_ii']} "
            f"against {slow['measured_ii']}: {ratio:g} times the stream throughput. At the same "
            f"clock one core could serve at most {_num(fast['joints_per_tick_streamed'])} joints "
            f"per tick with {fast['config']} against {_num(slow['joints_per_tick_streamed'])} "
            f"with {slow['config']} when the forward transforms of all joints are streamed and "
            "each inverse follows as soon as possible, but "
            f"{_num(fast['joints_per_tick_sequential'])} against "
            f"{_num(slow['joints_per_tick_sequential'])} when each joint is finished before the "
            "next starts." + pair_at_achieved(s, fast["config"], slow["config"]))
    return text + (" (`joints_per_tick_streamed`, an upper bound for any schedule, and "
                   "`joints_per_tick_sequential`; transforms only)")


def achieved_span(s: Sources, name: str) -> str:
    """", 14.0 ns at its achieved clock, against 59.2 to 64.8 ns for the others" or ""."""
    rows = [r for r in s.default_rows(s.load_rows("achieved")) if r["clock_mhz"]]
    mine = next((r for r in rows if r["config"] == name), None)
    others = [float(r["joint_update_ns"]) for r in rows if r["config"] != name]
    if mine is None or not others:
        return ""
    held = [r["config"] for r in rows if _input_dependent(r)]
    note = (f"; the achieved clocks of {_join(held)} may depend on the input delay the "
            "synthesis flow assumes, see Limitations" if mine["config"] in held else "")
    return (f"; {mine['joint_update_ns']} ns at its achieved clock, against "
            f"{min(others):.1f} to {max(others):.1f} ns for the other designs at theirs{note}")


def answer(s: Sources) -> str:
    assumed = s.load_rows("assumed")
    rows = s.default_rows(assumed)
    groups = latency_groups(assumed)
    lowest, lowest_names = _extreme(rows, "joint_update_cycles", min)
    worst, worst_names = _extreme(rows, "tick_share_pct")
    overall, overall_names = _extreme(assumed, "tick_share_pct")
    if groups:
        evidence = (f"The measurements show it directly: in {len(groups)} "
                    f"{'group' if len(groups) == 1 else 'groups'} of configurations the joint "
                    f"update is the same while the II differs: "
                    f"{_join([_group_text(g) for g in groups])}.")
    else:
        evidence = ("No two measured configurations have the same joint update and a different "
                    "II, so the data hold no pair that shows it directly; it follows from joint "
                    "update = forward + inverse latency and throughput = f / II.")
    share = (f"{float(worst['tick_share_pct']):g} % of the transform budget at the "
             f"{worst['clock']} clock")
    if overall["config"] != worst["config"]:
        share += (f", and the slowest of all configurations, {overall_names}, "
                  f"{float(overall['tick_share_pct']):g} %")
    return ("**Answer to the research question: which property matters for which "
            "workload.** The initiation interval sets the throughput of a stream of "
            "independent vectors and the number of joints one core can serve per tick when "
            "their transforms are streamed; it does not enter a single feedback loop, where "
            "the forward and inverse transforms are serialised by the controller between them, "
            f"so the loop pays two latencies. {evidence} For one loop the lowest latency wins: "
            f"among the five designs {lowest_names} ({lowest['joint_update_cycles']} cycles"
            f"{achieved_span(s, lowest['config'])}). "
            f"At the robot's control tick the slowest of the five for one loop, {worst_names}, "
            f"use {share} (`tick_share_pct`), so for a single joint the choice between the "
            "architectures rests on their area and accuracy, not on their cycle behaviour.")


# --------------------------------------------------------------------------
# Tables
# --------------------------------------------------------------------------

def focus_rows(s: Sources) -> list[str]:
    """The five designs and every configuration of the unrolling study."""
    names = list(s.defaults)
    names += [r["config"] for r in s.unroll if r["config"] not in names]
    return names


def focus_table(s: Sources) -> str:
    """One row per configuration of ``focus_rows``: cycles, then the time columns at
    the achieved clock where there is one of the current RTL, else at the assumed one."""
    by_kind = {k: _by_config(s.load_rows(k)) for k in ("assumed", "achieved")}
    headers = ["Config", "Latency fwd + inv (cycles)", "II (cycles)", "Clock", "f (MHz)",
               "Clock limited by", "Input path one step below (in2reg slack, ns)",
               "Joint update (ns)", "Joints per tick, one after another",
               "Joints per tick, streamed (upper bound)", "Stream (M transforms/s)",
               "Tick idle (%)"]
    body = []
    for name in focus_rows(s):
        r = by_kind["achieved"].get(name)
        if r is None or not r["clock_mhz"]:
            r = by_kind["assumed"].get(name)
        if r is None:
            continue
        body.append([name, r["joint_update_cycles"], r["measured_ii"], r["clock"],
                     r["clock_mhz"], r["clock_limiter"] or "n/a", unroll.input_cell(r),
                     _num(r["joint_update_ns"], 1),
                     _num(r["joints_per_tick_sequential"]), _num(r["joints_per_tick_streamed"]),
                     r["stream_throughput_mtps"], f"{float(r['tick_idle_pct']):.2f}"])
    return table(headers, body, [False, True, True, False, True, False, False, *[True] * 5])


def workload_caption(s: Sources) -> str:
    """Caption of workload.png, naming the UNROLL rows whose ranking in cycles and
    in time disagree with UNROLL 1 of their kind."""
    load = {r["config"]: r for r in s.load_rows("achieved") if r["clock_mhz"]}
    timed = bool(load)
    clock = ("each configuration's achieved post-synthesis clock" if timed
             else "the assumed clock")
    text = ("*`workload.png`: (a) cycles per isolated joint update and (b) the same in ns at "
            f"{clock}; (c) transforms per cycle for independent requests (1 / II) and (d) the "
            "same in million transforms per second at that clock.")
    base = {r["arch"]: load.get(r["config"]) for r in s.unroll if r["unroll"] == "1"}
    pct = _variation(s)
    slower, same_rate = [], []
    for r in s.unroll:
        a, b = base.get(r["arch"]), load.get(r["config"])
        if r["unroll"] == "1" or a is None or b is None:
            continue
        if (int(b["joint_update_cycles"]) < int(a["joint_update_cycles"])
                and float(b["joint_update_ns"]) > float(a["joint_update_ns"])):
            ta, tb = float(a["joint_update_ns"]), float(b["joint_update_ns"])
            tie = pct is not None and tb <= ta * (1 + pct / 100)
            slower.append(f"{r['config']} ({b['joint_update_cycles']} against "
                          f"{a['joint_update_cycles']} cycles, {b['joint_update_ns']} against "
                          f"{a['joint_update_ns']} ns"
                          + (", within the synthesis period variation" if tie else "") + ")")
        if (b["measured_ii"] == a["measured_ii"]
                and float(b["stream_throughput_mtps"]) < float(a["stream_throughput_mtps"])):
            fa, fb = float(a["stream_throughput_mtps"]), float(b["stream_throughput_mtps"])
            tie = pct is not None and fa <= fb * (1 + pct / 100)
            same_rate.append(f"{r['config']} ({b['stream_throughput_mtps']} against "
                             f"{a['stream_throughput_mtps']} M/s"
                             + (", within the synthesis period variation" if tie else "") + ")")
    if slower:
        text += (" Cycles and time rank the unrolled rows differently: "
                 f"{_join(slower)} need fewer cycles per joint update than UNROLL 1 of their kind "
                 "but more time")
        text += (f", and {_join(same_rate)} have the II of UNROLL 1 of their kind but a lower "
                 "rate" if same_rate else "") + "."
    return text + "*"


def gap_rows(s: Sources) -> list[dict[str, str]]:
    return s.default_rows(s.gaps)


# --------------------------------------------------------------------------
# Document
# --------------------------------------------------------------------------

def method(s: Sources) -> str:
    stim = s.record["stimulus"]
    gstim = s.gap_record["stimulus"]
    cross = s.cross[0]["simulator"] if s.cross else "no second simulator"
    return (
        f"**Continuous input.** Every configuration of `params/manifest.json` ({len(s.cycle)}) "
        f"ran the same command stream on {s.cycle[0]['simulator']}: `{stim['commands']}` "
        f"(`cycle_record.json`). Requests: {stim['generator']}; seed `{stim['seed_key']}` = "
        f"{stim['seed']} from `params/manifest.json`. The testbench is an always-ready sink and "
        "offers the next request on every cycle (`T ... 0`). The three defaults ran the same "
        f"stream on {cross} as a cross-check.\n\n"
        f"**Random gaps and resets.** Every configuration also ran `{gstim['commands']}` "
        f"(`gaps_record.json`): the same requests, with gaps from {gstim['gaps']}. A `T` with "
        "gap g holds `in_valid` low for g edges after the edge that ended the previous command "
        "and then offers the request until it is accepted (docs/DESIGN.md 5), so the *offer "
        "edge* of every request follows from the command stream and the event log. "
        f"{_designs_text(s).capitalize()} ran it on "
        f"{s.gaps_cross[0]['simulator'] if s.gaps_cross else 'no second simulator'} as well.\n\n"
        "**Waveforms.** The start of the continuous stream (reset, one isolated request, three "
        f"requests back to back) with a VCD dump, for {_designs_text(s)} and "
        f"{waveform.UNROLLED_EXAMPLE}, on Xcelium (drawn) and VCS (cross-check).\n\n"
        "**Definitions.** Edges are counted from 0 at the first reset edge, and a value *at "
        "edge k* is what a flip-flop captures there (docs/DESIGN.md 4.1); one edge is one "
        "clock cycle. **Latency** = output transfer edge - input transfer edge. **II** "
        "(initiation interval) = distance between consecutive input transfer edges when a "
        "request is offered on every cycle; the intervals that start before the first burst "
        "output are *start-up*, the rest *after start-up*. **Burst duration** = last output "
        "transfer - first input transfer of the burst. **Wait** = input transfer edge - offer "
        "edge of a request. **Rotation cycles** = the C = ceil(N_ITER / UNROLL) clock cycles in "
        "which a CORDIC or rotator core applies its micro-rotations (docs/DESIGN.md 9.1). "
        "Every output is compared with the integer oracle (`scoreboard.check_events`). "
        "*Measured* columns come from the event logs or waveforms, *design* columns from "
        "`parkfx.Config` (docs/DESIGN.md table 9.3); times are derived from measured cycles and "
        "a labelled clock.\n")


def figures(s: Sources) -> str:
    parts = ["![The five designs on one time axis](waveform_compare.png)\n\n"
             "*`waveform_compare.png`: the same requests on each of the five designs, one axis "
             "in clock cycles. Solid lines are input transfers (accept edges), dashed lines "
             "output transfers (result edges), slate bands the rotation cycles.*\n\n"]
    for w in s.waves:
        parts.append(f"![{w['config']} timing diagram]({w['figure']})\n\n"
                     f"*`{w['figure']}`: {w['config']} with its internal control signals, drawn "
                     f"from `waveform/{w['config']}.csv` ({w['simulator']}).*\n\n")
    return "".join(parts)


def files() -> str:
    rows = [
        ("`cycle.csv`, `cycle.md`", "continuous input: measured and design-intent cycle "
                                    "numbers and checks, one row per run"),
        ("`cycle_record.json`", "simulator versions, exact compile and run commands, stimulus, "
                                "seed, parameter sets, Python packages, RTL SHA-256"),
        ("`events/<config>_<sim>.log`", "raw testbench event stream of every continuous run"),
        ("`gaps.csv`, `gaps.md`", "random gaps and resets: latency, waits, first result after "
                                  "a reset, checks, one row per run"),
        ("`gaps_record.json`", "the same provenance for the gap stream, with its full command "
                               "list"),
        ("`gaps/<config>_<sim>.log`", "raw testbench event stream of every gap run"),
        ("`waveform/<config>.csv`, `.json`", "value of every drawn signal at every edge; signal "
                                             "list, events, commands, cross-check"),
        ("`waveform.csv`, `waveform.md`", "measured numbers of the waveform runs, rotation "
                                          "cycles, cross-check"),
        ("`waveform_<config>.png`, `waveform_compare.png`", "timing diagrams"),
        ("`unroll.csv`, `unroll.md`, `unroll.png`", "latency and II against UNROLL"),
        ("`workload.csv`, `workload.md`, `workload.png`", "workload interpretation, every "
                                                          "configuration and clock, hand-off "
                                                          "model against the robot loop"),
        ("`workload_record.json`", "SHA-256 of every file the workload step read, whether "
                                   "each synthesis campaign read the current RTL, and the RTL "
                                   "revision of each robot trace"),
    ]
    return "| File | Contents |\n| --- | --- |\n" + "".join(f"| {a} | {b} |\n" for a, b in rows)


REPRODUCE = """```
source env.sh
python -m experiments.cycle          # continuous stream: every configuration on VCS, defaults on Xcelium
python -m experiments.cycle_gaps     # gap stream: every configuration on VCS, five designs on Xcelium
python -m experiments.waveform       # VCDs on Xcelium and VCS, extracts, figures
python -m experiments.workload       # no simulator; reads results/synth and results/robot
python -m experiments.cycle_unroll   # no simulator
python -m experiments.cycle_readme   # this file
```

`make cycle` runs all of them. Without a simulator, `make cycle-report` rebuilds everything
from the committed logs and extracts: `experiments.cycle --from-logs`,
`experiments.cycle_gaps --from-logs` and `experiments.waveform --from-extract`, then the
three steps that need no simulator. The simulating scripts take `--configs NAME ...` and
iterate over `params/manifest.json` otherwise. Rerun `make cycle-report` whenever
`results/synth` or `results/robot` changes.
"""


def revision_note(s: Sources) -> str:
    camps = s.load_record["synthesis_campaigns"]
    stale = {k: v for k, v in camps.items() if not v["read_current_rtl"]}
    if not stale:
        return ("The post-synthesis clocks come from synthesis campaigns that read exactly the "
                "current RTL (`workload_record.json`).")
    parts = []
    for name, v in stale.items():
        if v["differing_files"]:
            parts.append(f"campaign `{name}` synthesised another RTL revision "
                         f"({len(v['differing_files'])} files differ)")
        else:
            parts.append(f"campaign `{name}` has no RTL record or no result")
    return ("**Post-synthesis clocks left out.** When this file was generated, "
            f"{_join(parts)} (`workload_record.json`, `results/synth/rtl_sources.csv`), so the "
            "times at the achieved and common clocks of those campaigns are left out rather than "
            "mixing the cycles of this RTL with the clock of another; the assumed clock still "
            "converts every cycle count. They appear when `make cycle-report` runs on a "
            "`results/synth` of the current RTL.")


INPUT_PATHS = {"lut": "theta pins into the sine-ROM read",
               "cordic": "x, y and theta pins into the first registers",
               "rotator": "x, y and theta pins through the rotator's input scaling into its "
                          "first rotation register"}


def input_limit(s: Sources) -> str:
    """Which achieved clocks the input path may hold (``input_path_at_first_fail``
    of workload.csv), which of them it limits first, and the ablation periods
    the workload step recorded."""
    rows = [r for r in s.load_rows("achieved") if r["clock_mhz"]]
    if not rows or not any(r["input_path_at_first_fail"] for r in rows):
        return ("A rotator's clock under the synthesis I/O constraint can be set by its "
                "input path rather than a rotation stage (docs/DESIGN.md 9.2).")
    held = [r for r in rows if _input_dependent(r)]
    if not held:
        return (f"In none of the {len(rows)} configurations does the input path fail or sit at "
                "zero slack one ladder step below the achieved period "
                "(`input_path_at_first_fail`).")
    families: dict[str, list[str]] = {}
    for r in held:
        families.setdefault(Config.from_name(r["config"]).family, []).append(r["config"])
    groups = _join([f"{_join(names)} ({INPUT_PATHS.get(family, 'its input pins')})"
                    for family, names in families.items()])
    first = [r["config"] for r in held if "in2reg" in r["clock_limiter"].split()[0]]
    behind = [r["config"] for r in held if r["config"] not in first]
    text = (f"In {len(held)} of {len(rows)} configurations the input path (in2reg: from the "
            "data pins, after the input delay the synthesis flow assumes, to the first "
            "registers; `results/synth/README.md`) fails or sits at zero slack one ladder step "
            "below the achieved period, so their achieved clocks, and every time derived from "
            "them here, may depend on how the core's inputs are timed in the system: "
            f"{groups} (`input_path_at_first_fail`, `in2reg_slack_at_first_fail_ns`). "
            f"It fails first, alone or tied with a register-to-register path, in "
            f"{len(first)} of them ({_join(first) if first else 'none'}; `clock_limiter`)")
    if behind:
        text += (f"; in {_join(behind)} a register-to-register path fails first and the input "
                 "path fails or sits at zero slack with it")
    text += (f". The other {len(rows) - len(held)} configurations have a positive in2reg "
             "slack one step below.")
    ablation = ablation_text(s, "workload", intro=False)
    return text + (" " + ablation + ablation_bound(s) if ablation else "")


def limitations(s: Sources) -> str:
    items = [
        "Cycle numbers come from zero-delay RTL simulation; this experiment runs no gate-level "
        "simulation.",
        revision_note(s),
        handoff_limitation(s),
        "The transforms-only joints-per-tick figures count no controller time and no "
        "turnaround; the streamed bound (an upper bound for any schedule on one core) also "
        "assumes that the controllers of all joints cost nothing.",
        "The post-synthesis clocks (achieved and common) are pre-layout static timing (stage "
        "quoted in `workload.md`), not post-layout frequencies. " + input_limit(s),
        "The gap stream is one seeded draw of uniform gaps with three mid-run resets per "
        "configuration; other load patterns (bursty arrivals, back-pressure at the output) "
        "were not run, and the sink is always ready because `park_core` has no output "
        "handshake.",
        "The waveforms are drawn from Xcelium because its VCD contains unpacked arrays (the "
        "pipeline valid bits `vld[k]`); VCS omits them without `+memcbk`, which the shared "
        "harness does not pass. Both simulators agree on every signal they both dump. Only "
        f"{len(s.waves)} configurations have a waveform.",
        f"The request streams reuse the `{s.record['stimulus']['seed_key']}` seed of "
        "`params/manifest.json`; the manifest has no seed of its own for this experiment.",
    ]
    return "".join(f"- {item}\n" for item in items)


def readme(s: Sources) -> str:
    findings = [latency_finding(s), ii_one_finding(s), folded_finding(s), rotation_finding(s),
                burst_finding(s), gaps_finding(s), reset_finding(s), oracle_finding(s),
                cross_sim_finding(s)]
    workload_findings = [single_loop_finding(s), idle_finding(s), robot_finding(s),
                         throughput_finding(s), answer(s)]
    load_defaults = [r for r in s.load if r["config"] in s.defaults]
    return "".join([
        "# Cycle behaviour and workload interpretation\n\n",
        "SPEC.md section 3, experiments *Cycle behavior* and *Workload interpretation*, for "
        f"all {len(s.cycle)} configurations of `params/manifest.json` (docs/DESIGN.md 7 and "
        "9.4). This file is generated by `python -m experiments.cycle_readme`; every number "
        "in it is read from the file named next to it.\n\n",
        "## Method\n\n", method(s),
        "\n## Findings: cycle behaviour\n\n", "".join(f"- {f}\n" for f in findings if f),
        "\n## Findings: unfolding\n\n",
        "".join(f"- {f}\n" for f in (unroll_finding(s), unroll_time_finding(s)) if f),
        "\n## Findings: workload\n\n", "".join(f"- {f}\n" for f in workload_findings if f),
        "\n## Cycle behaviour of the five designs\n\n",
        cycle.cycle_table(s.default_rows(s.cycle)),
        "\nAll configurations and the cross-check runs: [`cycle.md`](cycle.md).\n\n",
        "### Under random gaps and resets\n\n", gaps.gap_table(gap_rows(s)),
        "\nAll configurations and the cross-check runs: [`gaps.md`](gaps.md).\n\n",
        "## Unfolding in cycles\n\n",
        "![Latency and II against UNROLL](unroll.png)\n\n",
        "*`unroll.png`: measured latency and II (markers) against UNROLL, with the design "
        "values of table 9.3 (dashed) at every UNROLL from 1 to N.*\n\n",
        unroll.unroll_table(s.unroll), "\n",
        unroll.clock_note(s.unroll, (s.load_record.get("period_variation") or {}).get("pct", ""),
                          "; ".join((s.load_record.get("period_variation") or {})
                                    .get("sets", []))),
        "\n## Waveforms\n\n", figures(s), waveform.summary_table(s.waves),
        "\n## Workload of the five designs and the UNROLL rows\n\n",
        "Cycles measured (`workload.csv`); times at the achieved post-synthesis clock of the "
        "current RTL where there is one, at the assumed clock otherwise (column *Clock*). "
        "*Clock limited by* = path class and pipeline stage that fail first one ladder step "
        "below the achieved period (`results/synth`, `=` joins a tie; in2reg = from an input "
        "pin to a register, reg2reg = between registers). *Input path one step below* = the "
        "worst in2reg slack there: fails or zero slack means the clock may depend on the input "
        "delay the synthesis flow assumes, whichever path fails first (Limitations). "
        "*Tick idle* = share of the 10 kHz tick in which the core has no transform of a single "
        "joint in flight.\n\n",
        focus_table(s),
        "\n## Workload of the five designs at every clock\n\n",
        workload.clock_notes(load_defaults, s.load_record.get("common_period_rule", "")),
        "\n", workload.tables(load_defaults),
        "\nAll configurations: [`workload.md`](workload.md).\n\n",
        "![Single loop against stream](workload.png)\n\n", workload_caption(s), "\n\n",
        "## Reproduce\n\n", REPRODUCE,
        "\n## Files\n\n", files(),
        "\n## Limitations\n\n", limitations(s),
    ])


def main() -> int:
    rec.write_text(README_PATH, readme(Sources()))
    print(f"wrote {rec.relative(README_PATH)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
