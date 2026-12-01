"""Unfolding in cycles: latency and II against UNROLL (docs/DESIGN.md 9.1).

    python -m experiments.cycle_unroll

``UNROLL`` micro-rotations per clock cut the rotation cycles of a CORDIC or
rotator core from ``N`` to ``C = ceil(N / UNROLL)``; this is the schedule side
of the trade-off whose clock-period side the synthesis track measures.  Every
manifest configuration whose architecture and precision appear with more than
one ``UNROLL`` (the unrolling study of docs/DESIGN.md 9.4: fold, pipe, rfold
and rpipe at N = 14 with UNROLL 1, 2, 4, 7, 14) gets one row with:

* the measured latency, II after start-up and 1,024-request burst duration of
  ``cycle.csv`` (RTL simulation), next to the design values of
  ``parkfx.Config`` and the change against UNROLL = 1 of the same kind;
* where ``experiments.workload`` finds an achieved post-synthesis clock of the
  current RTL (``results/synth``), the same numbers in ns and the stream
  throughput, what limits that clock, and how far each time lies above the
  shortest of its kind, with a tie mark where the difference is within the
  synthesis period variation (``results/synth/variation.csv``, the tie rule of
  the synthesis track); otherwise those columns are empty and ``clock_source``
  says why.

Writes ``results/cycle/unroll.csv``, ``unroll.md`` and ``unroll.png``.  No
simulator is needed.
"""
from __future__ import annotations

import json
import sys
from fractions import Fraction

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.ticker import FixedLocator, MaxNLocator, NullLocator

from experiments import cycle
from experiments import cycle_metrics as cm
from experiments import cycle_record as rec
from experiments import cycle_style as st
from experiments import workload
from experiments.cycle_markdown import table
from parkfx import Config, load_manifest

OUT_DIR = cycle.OUT_DIR
CSV_PATH = OUT_DIR / "unroll.csv"
MD_PATH = OUT_DIR / "unroll.md"
FIGURE_PATH = OUT_DIR / "unroll.png"

FORMULA = {"fold": ("C + 4", "C + 1"), "pipe": ("C + 4", "1"), "rfold": ("C + 2", "C + 1"),
           "rpipe": ("C + 2", "1")}   # docs/DESIGN.md table 9.3


def study() -> list[Config]:
    """Manifest configurations whose (arch, N_ITER) appears with more than one
    UNROLL, in manifest order of their kinds and by UNROLL."""
    configs = [e.config for e in load_manifest() if e.config.arch in FORMULA]
    unrolls: dict[tuple[str, int], set[int]] = {}
    for c in configs:
        unrolls.setdefault((c.arch, c.n_iter), set()).add(c.unroll)
    kinds = [k for k in dict.fromkeys((c.arch, c.n_iter) for c in configs) if len(unrolls[k]) > 1]
    return [Config(arch, n_iter=n, unroll=u) for arch, n in kinds for u in sorted(unrolls[(arch, n)])]


COLUMNS: dict[str, str] = {
    "config": "configuration",
    "arch": "fold, pipe, rfold or rpipe",
    "n_iter": "micro-rotations N",
    "unroll": "micro-rotations per clock (UNROLL)",
    "design_rotation_cycles": "C = ceil(N / UNROLL)",
    "design_latency_formula": "latency of docs/DESIGN.md table 9.3",
    "design_ii_formula": "II of docs/DESIGN.md table 9.3",
    "measured_latency": "latency, edges (cycle.csv, every transaction of the run)",
    "design_latency": "parkfx.Config.latency",
    "measured_ii": "II after start-up, edges (cycle.csv)",
    "design_ii": "parkfx.Config.ii",
    "measured_burst_duration": "first input to last output of the 1,024-request burst, edges "
                               "(cycle.csv)",
    "measured_latency_saved": "measured latency of UNROLL = 1 of the same kind minus this "
                              "row's, edges",
    "measured_ii_speedup": "measured II of UNROLL = 1 of the same kind / this row's II",
    "check_vs_design": "measured latency and II equal the design values",
    "achieved_period_ns": "achieved post-synthesis clock period of this configuration, ns "
                          "(results/synth, only when it describes the current RTL)",
    "clock_source": "where the period comes from, or why it is left out",
    "clock_stage": "timing stage of that period",
    "latency_ns": "measured latency x achieved period, ns",
    "ii_ns": "measured II x achieved period: time between results of a stream, ns",
    "stream_throughput_mtps": "1000 / ii_ns: million transforms per second",
    "clock_limiter": "path class and pipeline stage that fail first one ladder step below the "
                     "achieved period (results/synth; '=' joins a tie)",
    "latency_ns_vs_shortest_pct": "latency_ns above the shortest latency_ns of the same kind, %",
    "latency_ns_shortest": "shortest: the shortest latency_ns of its kind; tie: within the "
                           "synthesis period variation of it (not resolved); empty otherwise",
    "ii_ns_vs_shortest_pct": "ii_ns above the shortest ii_ns of the same kind, %",
    "ii_ns_shortest": "shortest, tie or empty, as latency_ns_shortest for ii_ns",
    "first_fail_below_ns": "the first failing ladder period below the achieved one, ns "
                           "(results/synth)",
    "period_bracket_pct": "(achieved - first failing period) / achieved period, % "
                          "(results/synth bracket_pct): the true limit lies within this step",
    "reg2reg_slack_at_first_fail_ns": "worst register-to-register slack there, ns "
                                      "(results/synth)",
    "in2reg_slack_at_first_fail_ns": "worst input-to-register slack there, ns (results/synth)",
    "input_path_at_first_fail": "fails, zero slack or met: the input path one step below the "
                                "achieved period (experiments.workload.input_path_state); fails "
                                "and zero slack mean the period may depend on the input delay",
}

SHORTEST, TIE = "shortest", "tie"


def _cycle_rows() -> dict[str, dict[str, str]]:
    reference = json.loads(cycle.RECORD_PATH.read_text())["reference_simulator"]
    return {r["config"]: r for r in rec.read_csv(cycle.CSV_PATH) if r["sim"] == reference}


def _constant(row: dict[str, str], name: str) -> int | None:
    lo, hi = row.get(f"{name}_min", ""), row.get(f"{name}_max", "")
    return int(lo) if lo != "" and lo == hi else None


def build_rows(configs: list[Config], measured: dict[str, dict[str, str]],
               clocks: dict[str, workload.Clock],
               variation: workload.PeriodVariation | None = None) -> list[dict[str, str]]:
    rows = []
    base: dict[str, tuple[int | None, int | None]] = {}
    for cfg in configs:
        m = measured.get(cfg.name, {})
        latency = _constant(m, "measured_latency")
        ii = _constant(m, "measured_ii_steady")
        if cfg.unroll == 1:
            base[cfg.arch] = (latency, ii)
        ref_latency, ref_ii = base.get(cfg.arch, (None, None))
        row = dict.fromkeys(COLUMNS, "")
        row.update({
            "config": cfg.name, "arch": cfg.arch, "n_iter": str(cfg.n_iter),
            "unroll": str(cfg.unroll), "design_rotation_cycles": str(cfg.rotation_cycles),
            "design_latency_formula": FORMULA[cfg.arch][0], "design_ii_formula": FORMULA[cfg.arch][1],
            "measured_latency": "" if latency is None else str(latency),
            "design_latency": str(cfg.latency),
            "measured_ii": "" if ii is None else str(ii), "design_ii": str(cfg.ii),
            "measured_burst_duration": m.get("measured_burst_duration", ""),
            "measured_latency_saved": ("" if None in (latency, ref_latency)
                                       else str(ref_latency - latency)),
            "measured_ii_speedup": ("" if None in (ii, ref_ii)
                                    else f"{Fraction(ref_ii, ii).__float__():.2f}"),
            "check_vs_design": cm.PASS if (latency, ii) == (cfg.latency, cfg.ii) else cm.FAIL,
        })
        clock = clocks.get(cfg.name)
        if clock is not None:
            row["clock_source"], row["clock_stage"] = clock.source, clock.stage
        if clock is not None and clock.hz is not None and latency is not None and ii is not None:
            period_ns = Fraction(10**9) / clock.hz
            row.update({"achieved_period_ns": f"{float(period_ns):.3f}",
                        "latency_ns": f"{float(latency * period_ns):.2f}",
                        "ii_ns": f"{float(ii * period_ns):.2f}",
                        "stream_throughput_mtps": f"{float(1000 / (ii * period_ns)):.1f}",
                        **workload.synthesis_cells(clock)})
        rows.append(row)
    if variation is not None:
        mark_shortest(rows, configs, measured, clocks, variation)
    return rows


def mark_shortest(rows: list[dict[str, str]], configs: list[Config],
                  measured: dict[str, dict[str, str]], clocks: dict[str, workload.Clock],
                  variation: workload.PeriodVariation) -> None:
    """Per kind, how far each time lies above the shortest (exact, from cycles and
    the clock), and whether it is the shortest or within ``variation`` of it."""
    exact: dict[str, dict[str, Fraction]] = {}
    for cfg in configs:
        clock, m = clocks.get(cfg.name), measured.get(cfg.name, {})
        latency, ii = _constant(m, "measured_latency"), _constant(m, "measured_ii_steady")
        if clock is not None and clock.hz is not None and None not in (latency, ii):
            exact[cfg.name] = {"latency_ns": latency * 10**9 / clock.hz,
                               "ii_ns": ii * 10**9 / clock.hz}
    for key in ("latency_ns", "ii_ns"):
        for arch in dict.fromkeys(r["arch"] for r in rows):
            mine = [r for r in rows if r["arch"] == arch and r["config"] in exact]
            if not mine:
                continue
            best = min(exact[r["config"]][key] for r in mine)
            for r in mine:
                value = exact[r["config"]][key]
                r[f"{key}_vs_shortest_pct"] = f"{float(100 * (value - best) / best):.1f}"
                r[f"{key}_shortest"] = (SHORTEST if value == best
                                        else TIE if variation.within(value, best) else "")


def achieved_clocks(configs: list[Config]) -> dict[str, workload.Clock]:
    """The achieved clock of every configuration, with the RTL revision check of
    ``experiments.workload``."""
    achieved = workload.load_achieved()
    revisions = workload.load_revisions(workload.current_rtl())
    return {c.name: workload.achieved_clock(c.name, achieved, revisions) for c in configs}


# --------------------------------------------------------------------------
# Markdown and figure
# --------------------------------------------------------------------------

def _cell(value: str) -> str:
    return value if value != "" else "n/a"


def unroll_table(rows: list[dict[str, str]], times: bool = True) -> str:
    headers = ["Config", "UNROLL", "C", "Latency, measured (design)", "II, measured (design)",
               "Latency saved vs UNROLL 1 (cycles)", "II speed-up vs UNROLL 1",
               "Burst of 1,024 (cycles)"]
    right = [False, True, True, True, True, True, True, True]
    if times:
        headers += ["Achieved period (ns)", "Clock limited by",
                    "Input path one step below (in2reg slack, ns)", "Latency (ns)",
                    "Result interval (ns)"]
        right += [True, False, False, True, True]
    body = []
    for r in rows:
        line = [r["config"], r["unroll"], r["design_rotation_cycles"],
                f"{_cell(r['measured_latency'])} ({r['design_latency_formula']} = "
                f"{r['design_latency']})",
                f"{_cell(r['measured_ii'])} ({r['design_ii_formula']} = {r['design_ii']})",
                _cell(r["measured_latency_saved"]), _cell(r["measured_ii_speedup"]),
                f"{int(r['measured_burst_duration']):,}" if r["measured_burst_duration"] else "n/a"]
        if times:
            line += [_cell(r["achieved_period_ns"]), _cell(r["clock_limiter"]), input_cell(r),
                     _timed(r, "latency_ns"), _timed(r, "ii_ns")]
        body.append(line)
    return table(headers, body, right)


def input_cell(row: dict[str, str]) -> str:
    """"fails (-0.080)", "zero slack (0.000)", "met (0.303)" or "n/a"."""
    state = row.get("input_path_at_first_fail", "")
    return f"{state} ({row['in2reg_slack_at_first_fail_ns']})" if state else "n/a"


def _timed(row: dict[str, str], key: str) -> str:
    mark = row.get(f"{key}_shortest", "")
    return _cell(row[key]) + (f" ({mark})" if mark and row[key] else "")


def clock_note(rows: list[dict[str, str]], variation_pct: str = "",
               variation_set: str = "") -> str:
    missing = [r for r in rows if not r["achieved_period_ns"]]
    if not missing:
        named = f": the period spread of the {variation_set}" if variation_set else ""
        ties = ("" if not variation_pct else
                " *(shortest)*: the shortest time of its kind; *(tie)*: within the "
                f"{float(variation_pct):.1f} % synthesis period variation of it "
                f"(`results/synth/variation.csv`{named}), a difference these runs do not "
                "resolve. "
                "*Clock limited by*: the path class and pipeline stage that fail first one "
                "ladder step below the achieved period (`results/synth`; `=` joins a tie). "
                "*Input path one step below*: the worst input-to-register slack there; where it "
                "fails or is zero the period may depend on the input delay the synthesis flow "
                "assumes, whichever path fails first.")
        return ("Times use each configuration's achieved post-synthesis clock "
                f"({rows[0]['clock_stage']}).{ties}\n")
    reasons: dict[str, list[str]] = {}
    for r in missing:
        reasons.setdefault(r["clock_source"] or "no clock", []).append(r["config"])
    return "".join(f"- No time for {', '.join(names)}: {reason}.\n"
                   for reason, names in reasons.items())


def markdown(rows: list[dict[str, str]], variation_pct: str = "",
             variation_set: str = "") -> str:
    return "".join([
        "# Unfolding in cycles: latency and II against UNROLL\n\n",
        "Generated by `python -m experiments.cycle_unroll` from `unroll.csv`. UNROLL "
        "micro-rotations per clock leave C = ceil(N / UNROLL) rotation cycles (docs/DESIGN.md "
        "9.1). Measured cycles come from `cycle.csv` (RTL simulation, every transaction of a "
        "1,025-request run), design values from `parkfx.Config` (table 9.3). The clock-period "
        "side of the trade-off is measured by the synthesis track (`results/synth`); the time "
        "columns convert the measured cycles with the achieved period where it describes the "
        "current RTL.\n\n",
        unroll_table(rows), "\n", clock_note(rows, variation_pct, variation_set),
    ])


MARKERS = {"fold": ("o", 10.0, "none"), "pipe": ("s", 5.5, None),
           "rfold": ("D", 9.0, "none"), "rpipe": ("^", 6.0, None)}


def figure(rows: list[dict[str, str]]) -> Figure:
    """Latency and II against UNROLL: measured markers per kind, and one design
    line per formula of table 9.3 over every UNROLL from 1 to N."""
    fig = Figure(figsize=(12, 4.9), facecolor=st.SURFACE)
    FigureCanvasAgg(fig)
    left, right = fig.subplots(1, 2)
    kinds = list(dict.fromkeys((r["arch"], int(r["n_iter"])) for r in rows))
    ticks = sorted({int(r["unroll"]) for r in rows})
    for ax, key, index, title in ((left, "latency", 0, "Latency (input to output transfer)"),
                                  (right, "ii", 1, "Initiation interval after start-up")):
        st.style_axes(ax)
        formulas: dict[tuple[str, int], list[str]] = {}
        for arch, n in kinds:
            formulas.setdefault((FORMULA[arch][index], n), []).append(arch)
        labels = []
        for (formula, n), archs in formulas.items():
            us = list(range(1, n + 1))
            design = [getattr(Config(archs[0], n_iter=n, unroll=u), key) for u in us]
            ax.plot(us, design, color=st.INK_SECONDARY, lw=0.9, ls=(0, (3, 2)), zorder=2)
            labels.append([design[-1], n, f"{formula}\n({', '.join(archs)})"])
        top = max(int(r[f"measured_{key}"] or 0) for r in rows) or 1
        labels.sort()
        for lower, upper in zip(labels, labels[1:]):    # keep two-line labels apart
            upper[0] = max(upper[0], lower[0] + 0.11 * top)
        for y, n, text in labels:
            ax.text(n * 1.06, y, text, va="center", ha="left", fontsize=8,
                    color=st.INK_SECONDARY)
        for arch, n in kinds:
            color = st.family_color(arch)
            mine = [r for r in rows if (r["arch"], int(r["n_iter"])) == (arch, n)
                    and r[f"measured_{key}"]]
            marker, size, face = MARKERS.get(arch, ("o", 6, None))
            ax.plot([int(r["unroll"]) for r in mine], [int(r[f"measured_{key}"]) for r in mine],
                    ls="none", marker=marker, ms=size, mec=color, mew=1.5,
                    mfc=face or color, zorder=3)
        ax.set_xscale("log")
        ax.set_xlim(0.85, max(n for _, n in kinds) * 1.9)
        ax.xaxis.set_major_locator(FixedLocator(ticks))
        ax.xaxis.set_minor_locator(NullLocator())
        ax.set_xticklabels([str(t) for t in ticks])
        ax.yaxis.set_major_locator(MaxNLocator(integer=True))
        ax.set_xlabel("UNROLL (micro-rotations per clock), N = "
                      + ", ".join(sorted({str(n) for _, n in kinds})), fontsize=9,
                      color=st.INK_SECONDARY)
        ax.set_ylabel("clock cycles", fontsize=9, color=st.INK_SECONDARY)
        ax.set_ylim(bottom=0)
        ax.set_title(title, loc="left", fontsize=11, color=st.INK)
    handles = [Line2D([], [], color=st.family_color(a), marker=MARKERS[a][0], ms=MARKERS[a][1],
                      mfc=MARKERS[a][2] or st.family_color(a), mew=1.5, ls="none",
                      label=f"{a}{n}u<U> ({st.family_title(a)}), measured")
               for a, n in kinds]
    handles.append(Line2D([], [], color=st.INK_SECONDARY, lw=0.9, ls=(0, (3, 2)),
                          label="design, docs/DESIGN.md table 9.3, C = ceil(N / UNROLL)"))
    fig.legend(handles=handles, loc="lower center", ncol=3, fontsize=8.5, frameon=False)
    fig.suptitle("Unfolding the rotation: measured cycles (markers, RTL simulation, cycle.csv) "
                 "against the design (dashed, every UNROLL)", x=0.01, ha="left", fontsize=12,
                 color=st.INK)
    fig.tight_layout(rect=(0, 0.12, 1, 0.97))
    return fig


def main(argv: list[str] | None = None) -> int:
    configs = study()
    variation = workload.load_period_variation()
    rows = build_rows(configs, _cycle_rows(), achieved_clocks(configs), variation)
    rec.write_csv(CSV_PATH, list(COLUMNS), rows)
    rec.write_text(MD_PATH, markdown(rows, "" if variation is None
                                     else f"{float(variation.pct):.3f}",
                                     "" if variation is None else "; ".join(variation.sets)))
    st.save(figure(rows), FIGURE_PATH)
    failed = [r["config"] for r in rows if r["check_vs_design"] != cm.PASS]
    print(f"{len(rows)} rows written to {rec.relative(CSV_PATH)}; failed: "
          f"{', '.join(failed) or 'none'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
