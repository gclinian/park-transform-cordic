"""Cell area of the five architectures (figure architectures_area).

Upper part: the post-synthesis cell area of each core at the common clock
constraint, split into its parts (u_dp into the four multipliers and the
rest).  Lower part: the same five at every clock constraint at which all of
them close timing, the area comparisons of fig_measured.AREA_PAIRS at each,
the closest pair, and the spread of u_dp, the one block whose RTL is the
same in every core that has it, at the same constraint: a difference larger
than that spread is called resolved.  Every number comes from fig_measured
(results/synth for the RTL of this revision); without them the figure says
why it has none.
"""
from __future__ import annotations

import textwrap

import matplotlib.pyplot as plt

import schematic as sc
from fig_measured import (AREA_CHANGES, AREA_PAIRS, AREA_PARTS, MULT_COLUMN, OVERVIEW_CONFIGS,
                          Measured)
from parkfx.config import Config
from schematic import text

LINE_H = 1.15                  # one 7-pt text line in sheet units
NOTE_WIDTH = 118
ROW_H = 1.5                    # table row pitch
TABLE_X = (26.0, 69.2)         # left and right edge of the value columns
LEGEND_X = (0.8, 35.6)
AREA_FILLS = {MULT_COLUMN: ("#383838", ""), "dp_rest": ("#7a7a7a", ""),
              "area_datapath_um2": ("#5a5a5a", ""), "area_trig_engine_um2": ("#bdbdbd", ""),
              "area_rom_um2": ("#e4e4e4", "////"), "area_rotator_um2": ("white", "xxxx"),
              "area_remainder_um2": ("white", "")}
SPLIT_NAMES = {MULT_COLUMN: "4 multipliers (u_dp cells feeding the product registers)",
               "dp_rest": "rest of u_dp (registers, sums)"}
NAMES = [c.name for c in OVERVIEW_CONFIGS]


def with_area(m: Measured | None) -> list[Config]:
    """The five that have a total and every part at the common constraint."""
    if m is None:
        return []
    return [c for c in OVERVIEW_CONFIGS if m.get(c.name, "area_total_cell_um2") is not None
            and all(m.get(c.name, col) is not None for col, _ in AREA_PARTS)]


def bar_parts(m: Measured, name: str) -> list[tuple[str, float]]:
    """(fill key, area) left to right; u_dp is split into the multipliers and
    the rest when the multiplier area was read."""
    out = []
    for col, _ in AREA_PARTS:
        value = float(m.get(name, col).value)
        mult = m.number(name, MULT_COLUMN)
        if col == "area_datapath_um2" and mult is not None:
            out += [(MULT_COLUMN, mult), ("dp_rest", value - mult)]
        else:
            out.append((col, value))
    return out


def legend_keys(m: Measured, configs: list[Config]) -> list[str]:
    """Fill keys of the bar segments drawn, in legend order."""
    order = [MULT_COLUMN, "dp_rest"] + [col for col, _ in AREA_PARTS]
    drawn = {key for c in configs for key, area in bar_parts(m, c.name) if area > 0}
    return [k for k in order if k in drawn]


def _fill(rect, key):
    face, hatch = AREA_FILLS[key]
    rect.set_facecolor(face)
    if hatch:
        rect.set_hatch(hatch)
        rect.set_hatchcolor(sc.ALIGN_HATCH_INK)


def _minus(s: str) -> str:
    return s.replace("-", "−")


def _signed(v: float) -> str:
    return _minus(f"{v:+.1f}")


def _runs(periods: list[str], selected: list[str]) -> str:
    """'1.900 to 4.000 ns' for consecutive entries of periods, ', '-joined."""
    groups, run = [], []
    for p in periods:
        if p in selected:
            run.append(p)
        elif run:
            groups.append(run)
            run = []
    if run:
        groups.append(run)
    return ", ".join(g[0] if len(g) == 1 else f"{g[0]} to {g[-1]}" for g in groups) + " ns"


def comparison_lines(m: Measured) -> list[str]:
    """What the table shows, in sentences: the range of each comparison over
    the constraints, and where the closest pair is resolved."""
    periods = m.periods()
    if not periods:
        return []
    lines = [f"Over the {len(periods)} constraints at which all five close timing, "
             f"{_runs(periods, periods)}:"]
    for kind, words in AREA_CHANGES.items():
        parts = []
        for a, b, k, same in AREA_PAIRS:
            if k != kind:
                continue
            vals = sorted(float(m.at(p, f"{a} / {b}", "area_change_pct").value) for p in periods)
            span = _signed(vals[0]) if vals[0] == vals[-1] else (
                f"{_signed(vals[0])} to {_signed(vals[-1])}")
            parts.append(f"{span} % {same} ({a} against {b})")
        steps = {(Config.from_name(b).ii, Config.from_name(a).ii)
                 for a, b, k, _ in AREA_PAIRS if k == kind}
        ii = " (II {} → {})".format(*steps.pop()) if kind == "pipelined" and len(steps) == 1 else ""
        lines.append(f"{words[0].upper()}{words[1:]}{ii}: {', '.join(parts)}.")
    closest = {p: _closest(m, p) for p in periods}
    pairs = {v.config for v in closest.values() if v is not None}
    verdicts = {p: m.at(p, v.config, "closest_pair_resolved")
                for p, v in closest.items() if v is not None}
    judged = [p for p in periods if verdicts.get(p) is not None]
    if len(pairs) == 1 and judged:
        hi, lo = pairs.pop().split(" / ")
        yes = [p for p in judged if verdicts[p].value == "yes"]
        no = [p for p in judged if verdicts[p].value == "no"]

        def example(p):
            return f"{_closest(m, p).value} % at {p} ns"
        if not no:
            tail = f"at every constraint ({example(judged[0])})"
        elif not yes:
            tail = f"at no constraint ({example(judged[-1])})"
        else:
            tail = (f"at {_runs(periods, yes)} ({example(yes[0])}), but not at "
                    f"{_runs(periods, no)} ({example(no[-1])})")
        lines.append(f"The closest pair at every constraint is {hi} against {lo}: {lo} is smaller "
                     f"by more than the area tie threshold{_threshold_text(m)} {tail}.")
    elif judged:
        each = "; ".join(
            f"{p} ns {closest[p].config.replace(' / ', ' against ')} {closest[p].value} %, "
            + ("resolved" if verdicts[p].value == "yes" else "not resolved") for p in judged)
        lines.append(f"The closest pair at each constraint, against the area tie threshold"
                     f"{_threshold_text(m)}: {each}.")
    return lines


def _threshold_text(m: Measured) -> str:
    """' (3.38 %, the widest u_dp spread ...)' for the area tie threshold."""
    v = m.get("-", "variation_area_pct")
    return (f" ({v.value} %, the widest spread of u_dp, identical RTL, over the met runs at one "
            "constraint; results/synth/variation.csv)" if v is not None else "")


def _closest(m: Measured, p: str):
    return next((v for q, v in m.at_constraint
                 if q == p and v.quantity == "closest_area_difference_pct"), None)


def table_rows(m: Measured) -> list[tuple[str, list[str], bool]]:
    """(label, cells, heading) of the table under the bars, one cell per constraint."""
    periods = m.periods()
    rows = [("cell area (µm²)", [""] * len(periods), True)]
    for n in NAMES:
        rows.append((n, [f"{float(m.at(p, n, 'area_total_cell_um2').value):,.0f}"
                         for p in periods], False))
    rows.append(("area change (%)", [""] * len(periods), True))
    for a, b, kind, same in AREA_PAIRS:
        rows.append((f"{a} / {b}: {kind}, {same.replace('multipliers', 'mult.')}",
                     [_minus(m.at(p, f"{a} / {b}", "area_change_pct").value) for p in periods],
                     False))
    closest = [_closest(m, p) for p in periods]
    pairs = {v.config for v in closest}
    rows.append(("resolution", [""] * len(periods), True))
    label = (f"closest pair, {pairs.pop()} (%)" if len(pairs) == 1 else "closest pair (%)")
    rows.append((label, [v.value for v in closest], False))
    spread = [m.at(p, "u_dp", "identical_rtl_area_spread_pct") for p in periods]
    if any(s is not None for s in spread):
        rows.append(("u_dp spread, identical RTL (%)",
                     [s.value if s is not None else "–" for s in spread], False))
    verdict = [m.at(p, v.config, "closest_pair_resolved") for p, v in zip(periods, closest)]
    if any(v is not None for v in verdict):
        tie = m.get("-", "variation_area_pct")
        rows.append((f"closest pair resolved (> {tie.value} % tie)" if tie is not None
                     else "closest pair resolved", [v.value if v is not None else "–"
                                                    for v in verdict], False))
    return rows


def notes(m: Measured | None) -> list[str]:
    lines = []
    if m is not None and (with_area(m) or m.periods()):
        tool = ", ".join(v.value for v in (m.get("-", q) for q in ("dc_version", "library"))
                         if v is not None)
        stage = m.get("-", "timing_stage")
        lines.append(f"Cell area from Design Compiler{f' ({tool})' if tool else ''}"
                     + (f", {stage.value}" if stage is not None else ", post-synthesis")
                     + ".  Every run drawn met its clock constraint; one script for all "
                     "(results/synth/synth_summary.csv, default builds of the campaigns common, "
                     "sweep and extension).")
        lines.append("u_dp spread: (max − min) / min of the area of park_datapath (u_dp), the "
                     "same RTL in every core with a datapath, over every met run at that "
                     "constraint: what synthesis alone does to identical RTL.  Sets of whole "
                     "cores that differ in hardware (rfold N multiplies by a different constant "
                     "X0[N] for every N) are not used.  A difference larger than this spread is "
                     "called resolved.")
        lines.append("Bars: u_dp split into the four multipliers (its combinational cells in "
                     "the fan-in of the four product registers) and the rest.  Accuracy, power "
                     "and post-route area are not part of this figure.")
    if m is not None:
        lines += [n for n in m.notes if "area" in n.lower() or "No areas" in n]
        lines.append("Every number drawn: overview_values.csv (bars) and area_constraints.csv "
                     "(table), next to this figure; files read: overview_inputs.csv.")
    else:
        lines.append("No measured area: drawn without reading results/synth.")
    return lines


def draw_area(m: Measured | None = None):
    configs = with_area(m)
    periods = m.periods() if m is not None else []
    note_lines = [ln for para in notes(m) for ln in textwrap.wrap(para, NOTE_WIDTH)]
    text_lines = [ln for para in (comparison_lines(m) if periods else [])
                  for ln in textwrap.wrap(para, NOTE_WIDTH)]
    rows = table_rows(m) if periods else []
    legend_rows = -(-len(legend_keys(m, configs)) // 2) if configs else 0
    bars_h = (4.6 + 2.4 * len(configs) + 2.2 * legend_rows) if configs else 0.0
    table_h = (3.4 + ROW_H * (len(rows) + 1)) if rows else 0.0
    text_h = LINE_H * len(text_lines) + (1.0 if text_lines else 0.0)
    head_h = 7.0
    empty_h = 0.0 if configs or rows else 3.0
    height = head_h + bars_h + table_h + text_h + empty_h + LINE_H * len(note_lines) + 2.0
    fig, ax = sc.sheet(height)
    top = height - 0.8
    sc.title(ax, top, "park_core: cell area of the five architectures",
             "Bars: area by part at the common clock constraint.  Table: the same five at every "
             "constraint at which all\nof them close timing, and the area trade-offs at each.  "
             "Measured after synthesis; the comparisons are derived.")
    y = height - head_h

    if not configs and not rows:
        text(ax, 0.8, y - 0.6, "No measured area of this RTL revision (notes below).", ha="left",
             va="top", style="italic", color=sc.NOTE_INK)
        y -= empty_h

    if configs:
        period = m.get(configs[0].name, "period_constraint_ns")
        text(ax, 0.8, y, f"Cell area by part at the common clock constraint {period.value} ns",
             size=sc.FS, ha="left", weight="bold")
        totals = [float(m.get(c.name, "area_total_cell_um2").value) for c in configs]
        scale = 40.0 / max(totals)
        y -= 2.6
        for cfg, total in zip(configs, totals):
            text(ax, 0.8, y, cfg.name, ha="left")
            x = 9.0
            for key, area in bar_parts(m, cfg.name):
                w = area * scale
                if w <= 0:
                    continue
                rect = plt.Rectangle((x, y - 0.8), w, 1.6, edgecolor=sc.INK, linewidth=0.5,
                                     zorder=2)
                _fill(rect, key)
                ax.add_patch(rect)
                x += w
            share = m.get(cfg.name, "multiplier_share_pct")
            label = f"{total:,.0f} µm²" + (f"   multipliers {share.value} %" if share else "")
            text(ax, x + 0.6, y, label, ha="left")
            y -= 2.4
        drawn = legend_keys(m, configs)
        names = dict(AREA_PARTS) | SPLIT_NAMES
        y -= 0.4
        for k, key in enumerate(drawn):
            x = LEGEND_X[k % 2]
            rect = plt.Rectangle((x, y - 0.7), 2.6, 1.4, edgecolor=sc.INK, linewidth=0.5)
            _fill(rect, key)
            ax.add_patch(rect)
            text(ax, x + 3.2, y, names[key], ha="left")
            if k % 2 == 1 or k == len(drawn) - 1:
                y -= 2.2
        y -= 0.6

    if rows:
        y -= 0.6
        text(ax, 0.8, y, "The same five at every constraint at which all of them close timing",
             size=sc.FS, ha="left", weight="bold")
        y -= 2.2
        col_w = (TABLE_X[1] - TABLE_X[0]) / len(periods)

        def col_x(k):
            return TABLE_X[0] + (k + 1) * col_w - 0.5
        text(ax, 0.8, y, "clock constraint (ns)", ha="left", weight="bold")
        for k, p in enumerate(periods):
            text(ax, col_x(k), y, p, ha="right", weight="bold")
        rule_y = y - ROW_H / 2
        ax.plot([0.8, TABLE_X[1]], [rule_y, rule_y], color=sc.NOTE_INK, linewidth=0.5)
        for label, cells, heading in rows:
            y -= ROW_H
            if heading:
                text(ax, 0.8, y, label, ha="left", style="italic", color=sc.NOTE_INK)
                continue
            text(ax, 1.8, y, label, ha="left")
            for k, cell in enumerate(cells):
                text(ax, col_x(k), y, cell, ha="right")
        y -= ROW_H / 2 + 0.6

    if text_lines:
        text(ax, 0.8, y - 0.4, "\n".join(text_lines), ha="left", va="top")
        y -= LINE_H * len(text_lines) + 1.0
    sc.notes(ax, 0.8, y - 0.6, note_lines)
    return fig
