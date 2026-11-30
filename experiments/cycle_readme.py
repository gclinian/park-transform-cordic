"""results/cycle/README.md, generated from the experiment's CSV and JSON files.

    python -m experiments.cycle_readme

Run after ``experiments.cycle``, ``experiments.waveform`` and
``experiments.workload``.  Every number in the README is read from
``cycle.csv``, ``cycle_record.json``, ``waveform.csv``, ``waveform/*.csv`` or
``workload.csv`` and every finding names the file and columns it comes from.
"""
from __future__ import annotations

import json
import sys
from typing import Callable, Iterable

from experiments import cycle
from experiments import cycle_metrics as cm
from experiments import cycle_record as rec
from experiments import waveform
from experiments import workload
from experiments.cycle_markdown import thousands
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
        self.waves = rec.read_csv(waveform.SUMMARY_PATH)
        self.load = rec.read_csv(workload.CSV_PATH)
        self.defaults = [n for n in cycle.manifest()["defaults"]
                         if n in _by_config(self.cycle)]

    def default_rows(self, rows: list[dict[str, str]]) -> list[dict[str, str]]:
        """``rows`` of the default configurations, in the manifest's order of defaults."""
        by_config = _by_config(rows)
        return [by_config[n] for n in self.defaults if n in by_config]

    def load_rows(self, kind: str) -> list[dict[str, str]]:
        """Workload rows of the first clock of one kind, one per configuration, in
        table order."""
        labels = [r["clock"] for r in self.load if r["clock_kind"] == kind]
        return [r for r in self.load if labels and r["clock"] == labels[0]]


# --------------------------------------------------------------------------
# Findings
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
            f"the defaults). Forward and inverse transactions take the same number of edges in "
            f"{same_modes} of {len(rows)}. (`cycle.csv`: `check_latency_constant`, "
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
    return text


def burst_finding(s: Sources) -> str:
    rows = s.default_rows(s.cycle)
    listed = _join([f"{r['config']} {_num(r['measured_burst_duration'])}" for r in rows])
    ok = sum(r["check_burst_vs_design"] == cm.PASS for r in s.cycle)
    return (f"**Burst of {_num(rows[0]['burst_requests'])}, first input to last output:** "
            f"{listed} edges. In {ok} of {len(s.cycle)} configurations this equals "
            "(requests - 1) x II + latency, so after start-up a result leaves the core every II "
            "edges (`cycle.csv`: `measured_burst_duration`, `measured_output_interval_*`, "
            "`check_burst_vs_design`).")


def oracle_finding(s: Sources) -> str:
    rows = s.cycle + s.cross

    def total(column: str) -> int:
        return sum(int(r[column] or 0) for r in rows)

    return (f"**Every result is bit-exact.** {_num(str(total('oracle_transactions')))} "
            f"transactions in {len(rows)} runs: {total('oracle_mismatches')} integer-oracle "
            f"mismatches, {total('oracle_losses')} losses, {total('oracle_duplicates')} "
            "duplicates (`cycle.csv`: `oracle_*`).")


def cross_sim_finding(s: Sources) -> str:
    same = [r["config"] for r in s.cross if r["check_cross_sim"] == cm.PASS]
    differ = [r["config"] for r in s.cross if r["check_cross_sim"] != cm.PASS]
    text = ""
    if s.cross:
        text = (f"**Two simulators agree.** The {s.cross[0]['simulator']} event logs of "
                f"{_join(same) if same else 'no configuration'} are byte-identical to "
                f"{s.cycle[0]['simulator']}'s (`cycle.csv`: `check_cross_sim`).")
        if differ:
            text += f" **Different:** {_join(differ)}."
    agree = [w for w in s.waves if w["check_xcheck_waveform"] == cm.PASS]
    if s.waves:
        text += (f" In the waveform runs, {len(agree)} of {len(s.waves)} configurations give "
                 "the same value on every design signal both simulators dump, at every edge "
                 "(`waveform.csv`: `check_xcheck_waveform`).")
    return text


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
            f"{_join(times)}. Among the defaults the largest share of the "
            f"{_num(worst['tick_budget_cycles'])}-cycle tick budget at {clock} is "
            f"{float(worst['tick_share_pct']):g} % ({worst_names})")
    if overall["config"] != worst["config"]:
        text += (f"; over all {len(s.load_rows('assumed'))} configurations it is "
                 f"{float(overall['tick_share_pct']):g} % ({overall_names})")
    return text + (
        f". If the transforms were the only cost, even the slowest defaults for one loop "
        f"({worst_names}) could close one joint's loop at "
        f"{_num(worst['max_control_rate_khz'], 1)} kHz. Software controller time and "
        "processor-core transfers are not included. (`workload.csv`: `joint_update_cycles`, "
        "`joint_update_ns`, `tick_share_pct`, `max_control_rate_khz`)")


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
    return (
        f"**Closed-loop latencies equal the stream latencies.** With the RTL in the robot "
        f"demo's closed loop, every forward and inverse transaction of {names} took the "
        f"latency measured here ({same} of {len(rows)}; `check_robot_latencies`). "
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


def throughput_finding(s: Sources) -> str:
    assumed = s.load_rows("assumed")
    rows = s.default_rows(assumed)
    clock = rows[0]["clock"]
    rates = _join([f"{r['config']} {r['stream_throughput_mtps']}" for r in rows])
    text = (f"**Stream of independent transforms:** throughput = f / II, at the {clock} clock "
            f"{rates} million transforms per second (`workload.csv`: "
            "`stream_throughput_mtps`).")
    groups = latency_groups(assumed)
    if not groups:
        return text
    # Compare within the arithmetic family of a group's defaults (fold14 and
    # pipe14), not with a slower core of another family that happens to have
    # the same latency (rfold16); without such a pair, within the whole group.
    def same_family(group: list[dict[str, str]]) -> list[dict[str, str]]:
        family = next((Config.from_name(r["config"]).family for r in group
                       if r["config"] in s.defaults), None)
        same = [r for r in group if Config.from_name(r["config"]).family == family]
        return same if len({r["measured_ii"] for r in same}) > 1 else []
    groups = [same_family(g) for g in groups if same_family(g)] or groups
    group = max(groups, key=lambda g: sum(r["config"] in s.defaults for r in g))
    fast = min(group, key=lambda r: int(r["measured_ii"]))
    slow = max(group, key=lambda r: int(r["measured_ii"]))
    ratio = int(slow["measured_ii"]) / int(fast["measured_ii"])
    return text + (
        f" {fast['config']} and {slow['config']} have the same latency, so the same "
        f"{fast['joint_update_cycles']}-cycle joint update, but II {fast['measured_ii']} against "
        f"{slow['measured_ii']}: {ratio:g} times the stream throughput. At the same clock one "
        f"core could serve at most {_num(fast['joints_per_tick_streamed'])} joints per tick with "
        f"{fast['config']} against {_num(slow['joints_per_tick_streamed'])} with "
        f"{slow['config']} when the forward transforms of all joints are streamed and each "
        f"inverse follows as soon as possible, but {_num(fast['joints_per_tick_sequential'])} "
        f"against {_num(slow['joints_per_tick_sequential'])} when each joint is finished before "
        "the next starts (`joints_per_tick_streamed`, an upper bound for any schedule, and "
        "`joints_per_tick_sequential`; transforms only).")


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
    return ("**Answer to the research question.** Faster sustained throughput (II = 1) "
            "benefits a stream of independent vectors, including many joints served by one "
            "core in batches, and does not benefit a single feedback loop: there the forward "
            "and inverse transforms are serialised by the controller between them, so the "
            f"loop pays two latencies, and the II does not enter. {evidence} For one loop the "
            f"lowest latency wins: among the defaults {lowest_names} "
            f"({lowest['joint_update_cycles']} cycles). At the robot's control tick the slowest "
            f"defaults for one loop, {worst_names}, use {share} (`tick_share_pct`), so for a "
            "single joint the choice between the architectures rests on their area and "
            "accuracy, not on their cycle behaviour.")


# --------------------------------------------------------------------------
# Document
# --------------------------------------------------------------------------

def method(s: Sources) -> str:
    stim = s.record["stimulus"]
    cross = s.cross[0]["simulator"] if s.cross else "no second simulator"
    return (f"Every configuration of `params/manifest.json` ({len(s.cycle)}) ran the same "
            f"command stream on {s.cycle[0]['simulator']}: `{stim['commands']}` "
            f"(`cycle_record.json`). Requests: {stim['generator']}; seed "
            f"`{stim['seed_key']}` = {stim['seed']} from `params/manifest.json`. The testbench "
            "is an always-ready sink and offers the next request on every cycle (`T ... 0`). "
            f"The defaults ran the same stream on {cross} as a cross-check. Edges are counted "
            "from 0 at the first reset edge, and a value *at edge k* is what a flip-flop "
            "captures there (docs/DESIGN.md 4.1). **Latency** = output transfer edge - input "
            "transfer edge. **II** = distance between consecutive input transfer edges of the "
            "burst; the intervals that start before the first burst output are *start-up*, the "
            "rest *after start-up*. **Burst duration** = last output transfer - first input "
            "transfer of the burst. Every output is compared with the integer oracle "
            "(`scoreboard.check_events`). *Measured* columns come from the event logs, "
            "*design* columns from `parkfx.Config`; times are derived from measured cycles and "
            "a labelled clock.\n")


def figures(s: Sources) -> str:
    parts = ["![Same requests on every default core](waveform_compare.png)\n\n"
             "*`waveform_compare.png`: the same requests on each default core, one edge axis. "
             "Solid lines are input transfers, dashed lines output transfers.*\n\n"]
    for w in s.waves:
        parts.append(f"![{w['config']} timing diagram]({w['figure']})\n\n"
                     f"*`{w['figure']}`: {w['config']} with its internal control signals, drawn "
                     f"from `waveform/{w['config']}.csv` ({w['simulator']}).*\n\n")
    return "".join(parts)


def files() -> str:
    rows = [
        ("`cycle.csv`, `cycle.md`", "measured and design-intent cycle numbers and checks, one "
                                    "row per run"),
        ("`cycle_record.json`", "simulator versions, exact compile and run commands, stimulus, "
                                "seed, parameter sets, Python packages, RTL SHA-256"),
        ("`events/<config>_<sim>.log`", "raw testbench event stream of every run"),
        ("`waveform/<config>.csv`, `.json`", "value of every drawn signal at every edge; signal "
                                             "list, events, commands, cross-check"),
        ("`waveform.csv`, `waveform.md`", "measured numbers of the waveform runs, cross-check"),
        ("`waveform_<config>.png`, `waveform_compare.png`", "timing diagrams"),
        ("`workload.csv`, `workload.md`, `workload.png`", "workload interpretation, every "
                                                          "configuration and clock, hand-off "
                                                          "model against the robot loop"),
    ]
    return "| File | Contents |\n| --- | --- |\n" + "".join(f"| {a} | {b} |\n" for a, b in rows)


REPRODUCE = """```
source env.sh
python -m experiments.cycle          # every configuration on VCS, defaults on Xcelium
python -m experiments.waveform       # VCDs of the defaults on Xcelium and VCS, extracts, figures
python -m experiments.workload       # no simulator
python -m experiments.cycle_readme   # this file
```

Without a simulator, `python -m experiments.cycle --from-logs` rebuilds `cycle.csv` from
`events/`, and `python -m experiments.waveform --from-extract` redraws the diagrams from
`waveform/`. Both scripts take `--configs NAME ...` and iterate over `params/manifest.json`
otherwise.
"""

def limitations(s: Sources) -> str:
    no_achieved = [r["config"] for r in s.load_rows("achieved") if not r["clock_mhz"]]
    items = [
        "Cycle numbers come from zero-delay RTL simulation; this experiment runs no gate-level "
        "simulation.",
        "The joint-update time is the hardware contribution only: software controller time and "
        "processor-core transfers are excluded. The *with hand-offs* columns add only the "
        "minimum one-edge turnaround of the registered interface, which the robot loop "
        "confirms.",
        "The transforms-only joints-per-tick figures count no controller time and no "
        "turnaround; the streamed bound (an upper bound for any schedule on one core) also "
        "assumes that the controllers of all joints cost nothing.",
        "The post-synthesis clocks (achieved and common) are pre-layout static timing (stage "
        "quoted in `workload.md`), not post-layout frequencies."
        + (f" {_join(no_achieved)} have no row in `results/synth/achieved_clock.csv`, which "
           "covers the synthesis timing sweep only: no achieved clock (n/a); the assumed and the "
           "common clock convert their cycles." if no_achieved else ""),
        "The waveforms are drawn from Xcelium because its VCD contains unpacked arrays (the "
        "pipeline valid bits `vld[k]`); VCS omits them without `+memcbk`, which the shared "
        "harness does not pass. Both simulators agree on every signal they both dump.",
        f"The request stream reuses the `{s.record['stimulus']['seed_key']}` seed of "
        "`params/manifest.json`; the manifest has no seed of its own for this experiment.",
    ]
    return "".join(f"- {item}\n" for item in items)


def readme(s: Sources) -> str:
    findings = [latency_finding(s), ii_one_finding(s), folded_finding(s), burst_finding(s),
                oracle_finding(s), cross_sim_finding(s)]
    workload_findings = [single_loop_finding(s), robot_finding(s), throughput_finding(s),
                         answer(s)]
    load_defaults = [r for r in s.load if r["config"] in s.defaults]
    return "".join([
        "# Cycle behaviour and workload interpretation\n\n",
        "SPEC.md section 3, experiments *Cycle behavior* and *Workload interpretation*. This "
        "file is generated by `python -m experiments.cycle_readme`; every number in it is read "
        "from the file named next to it.\n\n",
        "## Method\n\n", method(s),
        "\n## Findings: cycle behaviour\n\n", "".join(f"- {f}\n" for f in findings if f),
        "\n## Findings: workload\n\n", "".join(f"- {f}\n" for f in workload_findings if f),
        "\n## Cycle behaviour of the defaults\n\n",
        cycle.cycle_table(s.default_rows(s.cycle)),
        "\nAll configurations and the cross-check runs: [`cycle.md`](cycle.md).\n\n",
        "## Waveforms\n\n", figures(s), waveform.summary_table(s.waves),
        "\n## Workload of the defaults\n\n", workload.clock_notes(load_defaults),
        "\n", workload.tables(load_defaults),
        "\nAll configurations: [`workload.md`](workload.md).\n\n",
        "![Single loop against stream](workload.png)\n\n",
        "*`workload.png`: left, cycles per isolated joint update; right, transforms per cycle "
        "for independent requests.*\n\n",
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
