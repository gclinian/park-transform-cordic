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

from experiments import cycle
from experiments import cycle_metrics as cm
from experiments import cycle_record as rec
from experiments import waveform
from experiments import workload
from experiments.cycle_markdown import thousands

README_PATH = cycle.OUT_DIR / "README.md"


def _num(value: str, digits: int = 0) -> str:
    return thousands(float(value), digits)


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _by_config(rows: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    return {r["config"]: r for r in rows}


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
        return [r for r in rows if r["config"] in self.defaults]

    def load_rows(self, kind: str) -> dict[str, dict[str, str]]:
        """Workload rows of one clock kind, by configuration."""
        return _by_config([r for r in self.load if r["clock_kind"] == kind])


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


def single_loop_finding(s: Sources) -> str:
    assumed, achieved = s.load_rows("assumed"), s.load_rows("achieved")
    rows = [assumed[n] for n in s.defaults]
    clock = rows[0]["clock"]
    cycles = _join([f"{r['config']} {r['joint_update_cycles']}" for r in rows])
    ns_assumed = " / ".join(_num(r["joint_update_ns"], 1) for r in rows)
    ach = [achieved[n] for n in s.defaults if achieved[n]["clock_mhz"]]
    ns_achieved = " / ".join(_num(r["joint_update_ns"], 1) for r in ach)
    mhz_achieved = " / ".join(r["clock_mhz"] for r in ach)
    worst = max(rows, key=lambda r: float(r["tick_share_pct"]))
    slowest = min(rows, key=lambda r: float(r["max_control_rate_khz"]))
    text = (f"**Single joint update (forward + inverse latency):** {cycles} cycles, that is "
            f"{ns_assumed} ns at the {clock} clock")
    if ach:
        text += (f" and {ns_achieved} ns at the achieved post-synthesis clocks of "
                 f"{_join([r['config'] for r in ach])} ({mhz_achieved} MHz)")
    return text + (
        f". The largest share of the {_num(worst['tick_budget_cycles'])}-cycle tick budget at "
        f"{clock} is {float(worst['tick_share_pct']):g} % ({worst['config']}); if the "
        f"transforms were the only cost, even {slowest['config']} could close one joint's loop "
        f"at {_num(slowest['max_control_rate_khz'], 1)} kHz. Software controller time and "
        "processor-core transfers are not included. (`workload.csv`: `joint_update_cycles`, "
        "`joint_update_ns`, `tick_share_pct`, `max_control_rate_khz`)")


def robot_finding(s: Sources) -> str:
    rows = [r for r in s.load_rows("assumed").values() if r["robot_cycles_per_tick"]]
    if not rows:
        return ""
    agree = [r for r in rows if r["check_vs_robot"] == cm.PASS]
    listed = _join([f"{r['config']} {r['robot_cycles_per_tick']}" for r in rows])
    return (f"**The robot loop confirms it.** With the RTL in the closed loop, the robot demo "
            f"measured {listed} cycles per control tick; {len(agree)} of {len(rows)} equal the "
            "forward + inverse latency measured here (`workload.csv`: `robot_cycles_per_tick`, "
            "`check_vs_robot`, from `results/robot/metrics.json`).")


def _equal_latency_pairs(rows: list[dict[str, str]]) -> list[tuple[dict, dict]]:
    """Pairs of rows with the same joint-update cycles but different II."""
    return [(a, b) for i, a in enumerate(rows) for b in rows[i + 1:]
            if a["joint_update_cycles"] == b["joint_update_cycles"]
            and a["measured_ii"] != b["measured_ii"]]


def throughput_finding(s: Sources) -> str:
    assumed = s.load_rows("assumed")
    rows = [assumed[n] for n in s.defaults]
    clock = rows[0]["clock"]
    rates = _join([f"{r['config']} {r['stream_throughput_mtps']}" for r in rows])
    text = (f"**Stream of independent transforms:** throughput = f / II, at the {clock} clock "
            f"{rates} million transforms per second (`workload.csv`: "
            "`stream_throughput_mtps`).")
    for a, b in _equal_latency_pairs(rows):
        fast, slow = sorted((a, b), key=lambda r: int(r["measured_ii"]))
        ratio = int(slow["measured_ii"]) / int(fast["measured_ii"])
        text += (f" {fast['config']} and {slow['config']} have the same latency, so the same "
                 f"{fast['joint_update_cycles']}-cycle joint update, but II "
                 f"{fast['measured_ii']} against {slow['measured_ii']}: {ratio:g} times the "
                 f"stream throughput. At the same clock one core could serve "
                 f"{_num(fast['joints_per_tick_streamed'])} joints per tick with {fast['config']} "
                 f"against {_num(slow['joints_per_tick_streamed'])} with {slow['config']} when "
                 f"all forward transforms are streamed and then all inverse transforms, but "
                 f"{_num(fast['joints_per_tick_sequential'])} against "
                 f"{_num(slow['joints_per_tick_sequential'])} when each joint is finished before "
                 "the next starts (`joints_per_tick_streamed`, `joints_per_tick_sequential`; "
                 "transform-only bounds).")
    return text


def answer(s: Sources) -> str:
    assumed = s.load_rows("assumed")
    rows = [assumed[n] for n in s.defaults]
    pairs = _equal_latency_pairs(rows)
    lowest = min(rows, key=lambda r: int(r["joint_update_cycles"]))
    worst = max(rows, key=lambda r: float(r["tick_share_pct"]))
    if not pairs:
        return ""
    names = _join([f"{a['config']} = {b['config']}" for a, b in pairs])
    return ("**Answer to the research question.** Faster sustained throughput (II = 1) "
            "benefits a stream of independent vectors, including many joints served by one "
            "core in batches, and does not benefit a single feedback loop: there the forward "
            "and inverse transforms are serialised by the controller between them, so the "
            f"loop pays two latencies, which pipelining leaves unchanged ({names} above). "
            f"For one loop the lowest latency wins: {lowest['config']} "
            f"({lowest['joint_update_cycles']} cycles). At the robot's control tick the slowest "
            f"default, {worst['config']}, uses {float(worst['tick_share_pct']):g} % of the "
            f"transform budget at the {worst['clock']} clock, so for a single joint the choice "
            "between the architectures rests on their area and accuracy, not on their cycle "
            "behaviour.")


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
                                                          "configuration and clock"),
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

LIMITATIONS = """- Cycle numbers come from zero-delay RTL simulation; this experiment runs no gate-level
  simulation.
- The joint-update time is the hardware contribution only: software controller time,
  processor-core transfers and the turnaround between the two transactions are excluded.
- The joints-per-tick figures are transform-only upper bounds; the streamed bound also assumes
  that the controllers of all joints run between the forward and the inverse batch at no cost.
- The achieved clock is post-synthesis, pre-layout static timing (stage quoted in
  `workload.md`), not a post-layout frequency. Configurations outside the synthesis timing sweep
  have no achieved clock and show n/a.
- The waveforms are drawn from Xcelium because its VCD contains unpacked arrays (the pipeline
  valid bits `vld[k]`); VCS omits them without `+memcbk`, which the shared harness does not
  pass. Both simulators agree on every signal they both dump.
- The request stream reuses the `random_regression` seed of `params/manifest.json`; the
  manifest has no seed of its own for this experiment.
"""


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
        "\n", workload.workload_table(load_defaults),
        "\nAll configurations: [`workload.md`](workload.md).\n\n",
        "![Single loop against stream](workload.png)\n\n",
        "*`workload.png`: left, cycles per isolated joint update; right, transforms per cycle "
        "for independent requests.*\n\n",
        "## Reproduce\n\n", REPRODUCE,
        "\n## Files\n\n", files(),
        "\n## Limitations\n\n", LIMITATIONS,
    ])


def main() -> int:
    rec.write_text(README_PATH, readme(Sources()))
    print(f"wrote {rec.relative(README_PATH)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
