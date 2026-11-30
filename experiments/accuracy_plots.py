"""Figures of the accuracy experiment, drawn from its result files.

    accuracy_vs_precision.png   measured peak and RMSE against the precision parameter,
                                predicted [LB, UB], target and half-LSB floor
    error_decomposition.png     peak of each error term against the precision parameter
    error_vs_phase.png          per-phase error of the default configurations
    cost_vs_accuracy.png        cell area at the common clock against measured peak error

Colours follow the architecture family as in results/synth and results/robot:
slot ``Config.arch_code`` of the categorical palette (LUT blue, folded CORDIC
orange, pipelined CORDIC aqua).  Lines that coincide (folded and pipelined
outputs are bit-identical) are drawn solid and dashed on top of each other,
markers as dot and ring, so both families stay visible.
"""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker  # noqa: E402
import numpy as np  # noqa: E402

from parkfx import Config  # noqa: E402
from parkfx.config import ARCH_CODES  # noqa: E402
from parkfx.fixed import PHASE_CODES  # noqa: E402

from experiments.accuracy_bounds import E_OUT, engine_of  # noqa: E402
from experiments.accuracy_diagnosis import TERMS, per_phase_peak, term_labels  # noqa: E402
from experiments.accuracy_stimulus import AXIS_VECTORS  # noqa: E402

SERIES = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647")
TEXT = "#191919"
TEXT_MUTED = "#666666"
GRID = "#e6e6e6"
SURFACE = "#ffffff"
REFERENCE = "#8c8c8c"
DPI = 150

ENGINE_TITLE = {"lut": "Quarter-wave LUT", "cordic": "CORDIC, folded and pipelined"}
ENGINE_AXIS = {"lut": "Quarter-wave ROM intervals 2^LUT_BITS (log scale)",
               "cordic": "CORDIC micro-rotations N_ITER"}
TERM_STYLE = {"phase": "--", "word": ":", "output": "-."}
BIN_CODES = 256                      # phase codes per bin of the full-turn view
ZOOM_CODES = 192                     # phase codes of the zoomed view (3 lut256 intervals)
ERROR_FLOOR = 1e-7                   # p.u.; exact-zero errors are drawn here on log axes


def color(arch: str) -> str:
    """The family's categorical slot: its ARCH code."""
    return SERIES[ARCH_CODES[arch] % len(SERIES)]


def panel_key(cfg: Config) -> str:
    """Configurations sharing an engine share a panel; an unknown engine gets its own."""
    return engine_of(cfg) or cfg.arch


def precision(cfg: Config) -> int:
    """The number in the configuration name: ROM intervals for the LUT, N for a CORDIC."""
    digits = cfg.name[len(cfg.arch):]
    return int(digits)


def style_axes(ax) -> None:
    ax.set_facecolor(SURFACE)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID)
    ax.tick_params(colors=TEXT_MUTED, labelcolor=TEXT, length=0, labelsize=9)
    ax.grid(color=GRID, linewidth=1, which="major")
    ax.set_axisbelow(True)


def reference_lines(ax, target: float, horizontal: bool = True, inline: bool = True) -> None:
    """The accuracy target and the half-output-LSB floor, labelled on the line
    (``inline``) or in the legend."""
    if not horizontal:
        ax.axvline(target, color=TEXT, linewidth=1.2, linestyle=(0, (6, 3)), zorder=1)
        ax.annotate(f"target {target:g} p.u.", (target, 1), xycoords=("data", "axes fraction"),
                    xytext=(-4, -12), textcoords="offset points", ha="right", fontsize=8.5,
                    color=TEXT)
        return
    # Target labelled at the right end, the floor at the left end, where the data are sparse.
    for value, text, ink, line_ink, dash, end in (
            (target, f"target {target:g} p.u.", TEXT, TEXT, (0, (6, 3)), 1),
            (E_OUT, "half output LSB, 2^-15 p.u.", TEXT_MUTED, REFERENCE, (0, (1, 2)), 0)):
        ax.axhline(value, color=line_ink, linewidth=1.2, linestyle=dash, zorder=1,
                   label=None if inline else text)
        if not inline:
            continue
        ax.annotate(text, (end, value), xycoords=("axes fraction", "data"),
                    xytext=(-4 if end else 4, 3), textcoords="offset points",
                    ha="right" if end else "left", va="bottom", fontsize=8.5, color=ink)


def panels(configs: list[Config]) -> list[tuple[str, list[Config]]]:
    """(panel key, configurations) in ARCH-code order of their first member."""
    groups: dict[str, list[Config]] = {}
    for cfg in sorted(configs, key=lambda c: (c.arch_code, precision(c))):
        groups.setdefault(panel_key(cfg), []).append(cfg)
    return list(groups.items())


def set_precision_axis(ax, key: str, values: list[int]) -> None:
    if key == "lut":
        ax.set_xscale("log", base=2)
    ax.set_xticks(values)
    ax.xaxis.set_major_formatter(matplotlib.ticker.FormatStrFormatter("%d"))
    ax.xaxis.set_minor_locator(matplotlib.ticker.NullLocator())
    ax.set_xlabel(ENGINE_AXIS.get(key, "precision number of the configuration name"),
                  color=TEXT, fontsize=10)


def by_arch(cfgs: list[Config]) -> dict[str, list[Config]]:
    out: dict[str, list[Config]] = {}
    for cfg in cfgs:
        out.setdefault(cfg.arch, []).append(cfg)
    return out


def series_style(index: int) -> dict:
    """First family in a panel solid with filled dots, later ones dashed with rings."""
    if index == 0:
        return {"linestyle": "-", "marker": "o", "markersize": 6}
    return {"linestyle": (0, (4, 3)), "marker": "o", "markersize": 11,
            "markerfacecolor": "none", "markeredgewidth": 1.5}


def _log_error_axis(ax, label: str) -> None:
    ax.set_yscale("log")
    ax.set_ylabel(label, color=TEXT, fontsize=10)


def _legend(ax, **kwargs) -> None:
    """Opaque legend box, so lines passing behind it do not cross its text."""
    ax.legend(frameon=True, facecolor=SURFACE, edgecolor=GRID, framealpha=1, fontsize=8.5,
              labelcolor=TEXT, **kwargs)


def _save(fig, out: Path, name: str) -> str:
    fig.savefig(out / name, dpi=DPI, facecolor=SURFACE)
    plt.close(fig)
    return name


# --------------------------------------------------------------------------
# accuracy_vs_precision.png
# --------------------------------------------------------------------------

def _bound(row: dict, key: str) -> float:
    value = row.get(key, "")
    return float(value) if value not in ("", "none") else np.nan


def _bounds_series(cfgs: list[Config], predictions: dict[str, dict]) -> tuple[list, list, list]:
    """x, LB and UB per precision value (LB nan where none).  Bounds belong to the
    engine, so families sharing a panel share them; each precision appears once."""
    rows: dict[int, dict] = {}
    for c in cfgs:
        if predictions.get(c.name, {}).get("predicted_ub_pu"):
            rows.setdefault(precision(c), predictions[c.name])
    x = sorted(rows)
    return (x, [_bound(rows[k], "predicted_lb_axis_pu") for k in x],
            [_bound(rows[k], "predicted_ub_pu") for k in x])


MEASURE_STYLE = {"measured peak": {"linewidth": 2}, "measured RMSE": {"linewidth": 1.2, "alpha": 0.75}}


def _draw_series(ax, cfgs: list[Config], label: str, values: dict[str, float]) -> None:
    """One line per family through ``values`` (config name -> y); first family solid,
    later ones dashed with ring markers so coinciding lines stay visible."""
    for i, (arch, members) in enumerate(by_arch(cfgs).items()):
        members = [c for c in members if c.name in values]
        style = {**series_style(i), **MEASURE_STYLE.get(label, {"linewidth": 2})}
        if label == "measured RMSE" and i == 0:
            style["linestyle"] = (0, (1, 1.5))
        ax.plot([precision(c) for c in members], [values[c.name] for c in members],
                color=color(arch), label=f"{arch}: {label}", zorder=3, **style)


def plot_accuracy_vs_precision(out: Path, by_set: dict[str, dict[str, dict]],
                               predictions: dict[str, dict], target: float) -> str:
    groups = panels([Config.from_name(n) for n in by_set])
    fig, axes = plt.subplots(2, len(groups), figsize=(6.4 * len(groups), 8.6), squeeze=False,
                             facecolor=SURFACE, gridspec_kw={"height_ratios": [1.6, 1]})
    for (top, bottom), (key, cfgs) in zip(axes.T, groups):
        for ax in (top, bottom):
            style_axes(ax)
            set_precision_axis(ax, key, sorted({precision(c) for c in cfgs}))
        for label, column in (("measured peak", "peak_abs_err_pu"), ("measured RMSE", "rmse_pu")):
            _draw_series(top, cfgs, label,
                         {c.name: float(by_set[c.name]["combined"][column]) for c in cfgs})
        x, lb, ub = _bounds_series(cfgs, predictions)
        if x:
            top.plot(x, ub, color=TEXT_MUTED, linewidth=1, marker="_", markersize=10, zorder=2,
                     label="predicted UB (any input of norm <= 1)")
            top.plot(x, lb, color=TEXT_MUTED, linewidth=1, linestyle=(0, (3, 2)), marker="_",
                     markersize=10, zorder=2, label="predicted LB (axis-sweep peak)")
            low = np.nan_to_num(np.divide(lb, ub), nan=0.0)
            bottom.fill_between(x, low, 1.0, color=REFERENCE, alpha=0.2, linewidth=0,
                                label="predicted window [LB/UB, 1]")
            ub_of = dict(zip(x, ub))
            ratio = {c.name: float(by_set[c.name]["axis_sweep"]["peak_abs_err_pu"])
                     / ub_of[precision(c)] for c in cfgs if precision(c) in ub_of}
            _draw_series(bottom, [c for c in cfgs if c.name in ratio], "axis-sweep peak / UB", ratio)
            floor = min(min(low), min(ratio.values()))
            bottom.set_ylim(floor - 0.15 * (1 - floor), 1 + 0.1 * (1 - floor))
        reference_lines(top, target)
        _log_error_axis(top, "Absolute component error (p.u.)")
        top.set_ylim(1e-7, 0.08)
        top.set_title(ENGINE_TITLE.get(key, key), loc="left", color=TEXT, fontsize=11)
        _legend(top, loc="lower left")
        bottom.set_ylabel("Axis-sweep peak / predicted UB", color=TEXT, fontsize=10)
        bottom.set_title(f"{ENGINE_TITLE.get(key, key)}: measured peak inside the predicted window",
                         loc="left", color=TEXT, fontsize=10.5)
        _legend(bottom, loc="lower left")
    fig.suptitle("Measured error of the RTL outputs against float64 vs precision, with predicted "
                 "bounds\n(top: peak and RMSE over all 65,536 phases x unit axes plus seeded "
                 "unit-disk vectors, norm <= 1; bottom: axis-sweep peak relative to UB)",
                 x=0.01, ha="left", color=TEXT, fontsize=11)
    fig.tight_layout()
    return _save(fig, out, "accuracy_vs_precision.png")


# --------------------------------------------------------------------------
# error_decomposition.png
# --------------------------------------------------------------------------

def _term_series(rows: list[dict], term: str) -> list[float]:
    return [float(r[f"{term}_term_peak_pu"]) if r[f"{term}_term_peak_pu"] else np.nan for r in rows]


def _distinct_archs(members: dict[str, list[dict]]) -> list[tuple[str, list[str]]]:
    """Families with their own values, each with the families whose rows are identical."""
    fields = ["measured_peak_pu", *(f"{t}_term_peak_pu" for t in TERMS)]
    kept: list[tuple[str, list[str]]] = []
    for arch, rows in members.items():
        values = [[r[f] for f in fields] for r in rows]
        twin = next((k for k in kept if [[r[f] for f in fields] for r in members[k[0]]] == values),
                    None)
        if twin is None:
            kept.append((arch, []))
        else:
            twin[1].append(arch)
    return kept


SHORT_TERM = {"lut": {"phase": "phase truncation", "word": "ROM word rounding",
                      "output": "output rounding"},
              "cordic": {"phase": "residual angle", "word": "internal word length",
                         "output": "output rounding"}}
TERM_MARKER = {"phase": "s", "word": "^", "output": "D"}


def plot_decomposition(out: Path, decomposition: list[dict], target: float) -> str:
    rows = {r["config"]: r for r in decomposition}
    groups = panels([Config.from_name(n) for n in rows])
    fig, axes = plt.subplots(1, len(groups), figsize=(6.4 * len(groups), 5.6), squeeze=False,
                             facecolor=SURFACE)
    for ax, (key, cfgs) in zip(axes[0], groups):
        style_axes(ax)
        members = {a: [rows[c.name] for c in m] for a, m in by_arch(cfgs).items()}
        labels = SHORT_TERM.get(key, term_labels(cfgs[0]))
        series = _distinct_archs(members)
        for arch, twins in series:
            x = [precision(Config.from_name(r["config"])) for r in members[arch]]
            prefix = f"{arch}: " if len(series) > 1 else ""
            ax.plot(x, [float(r["measured_peak_pu"]) for r in members[arch]], color=color(arch),
                    linewidth=4, alpha=0.45, solid_capstyle="round", zorder=3,
                    label=f"{prefix}measured total")
            for term in TERMS:
                ax.plot(x, _term_series(members[arch], term), color=color(arch), linewidth=1.2,
                        linestyle=TERM_STYLE[term], marker=TERM_MARKER[term], markersize=5,
                        zorder=4, label=f"{prefix}{labels[term]} term")
        names = "; ".join(" = ".join([a, *t]) + (" (identical)" if t else "") for a, t in series)
        reference_lines(ax, target)
        set_precision_axis(ax, key, sorted({precision(c) for c in cfgs}))
        _log_error_axis(ax, "Peak absolute component error (p.u.)")
        ax.set_ylim(1e-7, 0.08)
        ax.set_title(ENGINE_TITLE.get(key, key), loc="left", color=TEXT, fontsize=11)
        _legend(ax, loc="lower left", title=names, title_fontsize=8.5)
    fig.suptitle("Error decomposition of the measured axis-sweep error: peak of each term vs "
                 "precision\n(per transaction, measured total = phase term + word term + output "
                 "term; error_decomposition.csv)",
                 x=0.01, ha="left", color=TEXT, fontsize=11)
    fig.tight_layout()
    return _save(fig, out, "error_decomposition.png")


# --------------------------------------------------------------------------
# error_vs_phase.png
# --------------------------------------------------------------------------

def identical_groups(items: list) -> list[tuple[tuple, list[str]]]:
    """Axis results with bit-identical RTL outputs merged: (first item, names of the others)."""
    groups: list[tuple[tuple, list[str]]] = []
    for item in items:
        twin = next((g for g in groups if np.array_equal(g[0][3], item[3])
                     and np.array_equal(g[0][4], item[4])), None)
        if twin is None:
            groups.append((item, []))
        else:
            twin[1].append(item[0].name)
    return groups


def figure_legend(fig, axes, rows: int) -> None:
    """One legend below all panels, each label once."""
    entries: dict[str, object] = {}
    for ax in np.ravel(axes):
        for handle, label in zip(*ax.get_legend_handles_labels()):
            entries.setdefault(label, handle)
    fig.legend(entries.values(), entries.keys(), loc="lower center", ncol=rows + 2, frameon=False,
               fontsize=9, labelcolor=TEXT)


def plot_error_vs_phase(out: Path, axis: list, defaults: list[str], target: float) -> str:
    """One row per default configuration (bit-identical ones share a row): full turn
    (peak per bin) and the first phase codes (every code)."""
    groups = identical_groups([item for item in axis if item[0].name in defaults])
    fig, axes = plt.subplots(len(groups), 2, figsize=(13, 2.7 * len(groups) + 1.4),
                             sharey=True, squeeze=False, facecolor=SURFACE,
                             gridspec_kw={"width_ratios": [1.5, 1]})
    degrees_per_code = 360 / PHASE_CODES
    for row, ((cfg, _, stim, u, v), twins) in zip(axes, groups):
        names = " = ".join([cfg.name, *twins])
        name = names + (" (bit-identical outputs)" if twins else "")
        terms = per_phase_peak(cfg, stim, u, v, len(AXIS_VECTORS))
        total, phase = terms["total"], terms["phase"]
        binned = total.reshape(-1, BIN_CODES).max(axis=1)
        edges = np.arange(len(binned) + 1) * BIN_CODES * degrees_per_code
        full, zoom = row
        for ax in row:
            style_axes(ax)
            reference_lines(ax, target, inline=False)
            ax.set_yscale("log")
            ax.set_ylim(ERROR_FLOOR, 0.08)
        full.stairs(np.maximum(binned, ERROR_FLOOR), edges, baseline=None, color=color(cfg.arch),
                    linewidth=1.5, label=f"{names}: measured")
        full.set_xlim(0, 360)
        full.set_xticks(range(0, 361, 45))
        codes = np.arange(ZOOM_CODES)
        zoom.plot(codes * degrees_per_code, np.maximum(total[:ZOOM_CODES], ERROR_FLOOR),
                  color=color(cfg.arch), linewidth=1.3, label=f"{names}: measured")
        zoom_title = f"{names}: first {ZOOM_CODES} phase codes, every code"
        if phase is not None:
            zoom.plot(codes * degrees_per_code, np.maximum(phase[:ZOOM_CODES], ERROR_FLOOR),
                      color=TEXT, linewidth=0.9, linestyle=(0, (2, 2)),
                      label="phase term (computed; named in the panel title)")
            zoom_title += f"\ndotted: {term_labels(cfg)['phase']} term"
        zoom.set_xlim(0, ZOOM_CODES * degrees_per_code)
        full.set_ylabel("Peak |error| (p.u.)", color=TEXT, fontsize=10)
        full.set_title(f"{name}: full turn, peak per {BIN_CODES * degrees_per_code:.2f} deg bin",
                       loc="left", color=TEXT, fontsize=10.5)
        zoom.set_title(zoom_title, loc="left", color=TEXT, fontsize=10.5)
    for ax in axes[-1]:
        ax.set_xlabel("Electrical angle theta (deg)", color=TEXT, fontsize=10)
    fig.suptitle("Measured RTL error against float64 over phase, default configurations\n(largest "
                 "|u| or |v| error of the four unit-axis transactions at each phase code; "
                 f"exact zeros drawn at {ERROR_FLOOR:g})", x=0.01, ha="left", color=TEXT,
                 fontsize=11)
    figure_legend(fig, axes, len(groups))
    fig.tight_layout(rect=(0, 0.06, 1, 1))
    return _save(fig, out, "error_vs_phase.png")


# --------------------------------------------------------------------------
# cost_vs_accuracy.png
# --------------------------------------------------------------------------

# Candidate label positions (offset in points, alignment), tried in order.
_NEAR = ((9, -13, "left"), (-9, 5, "right"), (9, 5, "left"), (-9, -13, "right"),
         (0, 10, "center"), (0, -18, "center"))
LABEL_CANDIDATES = _NEAR + tuple((round(1.7 * dx), round(1.5 * dy), a) for dx, dy, a in _NEAR)
MARKER_CLEARANCE = 7                 # points around a plotted marker
RING_CLEARANCE = 11                  # points around a highlight ring


def _segment_samples(xy: np.ndarray, per_segment: int = 24) -> np.ndarray:
    """Points along a display-space polyline."""
    steps = np.linspace(0, 1, per_segment)[:, None]
    return np.concatenate([a + steps * (b - a) for a, b in zip(xy[:-1], xy[1:])]) if len(xy) > 1 \
        else xy


def _is_clear(box, taken: list, samples: list[np.ndarray],
              markers: list[tuple[np.ndarray, float]]) -> bool:
    """True when a text box overlaps no earlier label, line sample or marker disc."""
    cx, cy = (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2
    return (not any(box.overlaps(other) for other in taken)
            and not any(np.any((s[:, 0] >= box.x0) & (s[:, 0] <= box.x1)
                               & (s[:, 1] >= box.y0) & (s[:, 1] <= box.y1)) for s in samples)
            and not any(abs(cx - c[0]) < box.width / 2 + r and abs(cy - c[1]) < box.height / 2 + r
                        for c, r in markers))


def place_labels(fig, ax, labels: list[tuple[str, float, float]], lines: list[np.ndarray],
                 rings: list[tuple[float, float]]) -> None:
    """Annotate each (text, x, y) at the first candidate position whose text box
    overlaps no marker, ring, line or earlier label; at the first candidate when
    none is clear."""
    renderer = fig.canvas.get_renderer()
    points_px = fig.dpi / 72
    to_px = ax.transData.transform
    samples = [_segment_samples(to_px(xy)) for xy in lines]
    markers = [(to_px((x, y)), MARKER_CLEARANCE * points_px) for _, x, y in labels]
    markers += [(to_px(xy), RING_CLEARANCE * points_px) for xy in rings]
    taken = []

    def annotate(text: str, x: float, y: float, candidate: tuple[int, int, str]):
        dx, dy, align = candidate
        note = ax.annotate(text, (x, y), xytext=(dx, dy), textcoords="offset points",
                           fontsize=8.5, color=TEXT_MUTED, ha=align)
        return note, note.get_window_extent(renderer).padded(2)

    for text, x, y in labels:
        for candidate in LABEL_CANDIDATES:
            note, box = annotate(text, x, y, candidate)
            if _is_clear(box, taken, samples, markers):
                break
            note.remove()
        else:
            note, box = annotate(text, x, y, LABEL_CANDIDATES[0])
        taken.append(box)


def plot_cost_vs_accuracy(out: Path, costs: list[dict], lowest: list[dict], target: float) -> str:
    rows = [r for r in costs if r.get("area_total_cell_um2")]
    fig, ax = plt.subplots(figsize=(10, 6.4), facecolor=SURFACE)
    style_axes(ax)
    ax.axvspan(1e-6, target, color="#f4f4f4", zorder=0)
    reference_lines(ax, target, horizontal=False)
    lines, labels = [], []
    for arch in sorted({r["arch"] for r in rows}, key=ARCH_CODES.get):
        members = sorted((r for r in rows if r["arch"] == arch),
                         key=lambda r: precision(Config.from_name(r["config"])))
        xy = np.array([(float(r["measured_peak_pu"]), float(r["area_total_cell_um2"]))
                       for r in members])
        ax.plot(xy[:, 0], xy[:, 1], color=color(arch), linewidth=1.5, marker="o", markersize=7,
                markeredgecolor=SURFACE, markeredgewidth=1.5, label=arch, zorder=3)
        lines.append(xy)
        labels += [(r["config"], x, y) for r, (x, y) in zip(members, xy)]
    by_name = {r["config"]: r for r in rows}
    best = [(float(by_name[r["cheapest_qualifying"]]["measured_peak_pu"]),
             float(by_name[r["cheapest_qualifying"]]["area_total_cell_um2"]))
            for r in lowest if r.get("cheapest_qualifying")]
    ax.scatter([x for x, _ in best], [y for _, y in best], s=260, facecolor="none",
               edgecolor=TEXT, linewidth=1.4, zorder=4,
               label="ring: lowest-area configuration meeting the target, per family")
    ax.set_xscale("log")
    ax.set_xlim(0.06, 3e-5)          # reversed: more accurate to the right
    ax.set_xlabel("Measured peak absolute component error (p.u., log scale; better to the right)",
                  color=TEXT, fontsize=10)
    ax.set_ylabel("Total cell area (um$^2$)", color=TEXT, fontsize=10)
    ax.yaxis.set_major_formatter(matplotlib.ticker.StrMethodFormatter("{x:,.0f}"))
    period = rows[0]["common_period_ns"]
    ax.set_title(f"Cost against accuracy: cell area at the common {period} ns clock (DC, SAED32 "
                 "RVT ss0p95v125c, post-synthesis)\nagainst the measured RTL peak error over "
                 "norm <= 1 vectors; shaded = meets the target", loc="left", color=TEXT,
                 fontsize=10.5)
    _legend(ax, loc="upper center", bbox_to_anchor=(0.5, -0.13), ncol=4)
    fig.tight_layout()
    ylim = ax.get_ylim()
    place_labels(fig, ax, labels, [*lines, np.array([(target, ylim[0]), (target, ylim[1])])], best)
    return _save(fig, out, "cost_vs_accuracy.png")


def draw_all(out: Path, summary: list[dict], predictions: list[dict], decomposition: list[dict],
             costs: list[dict], lowest: list[dict], axis: list, defaults: list[str],
             target: float) -> list[str]:
    """Draw every figure into ``out``; returns the file names."""
    by_set: dict[str, dict[str, dict]] = {}
    for r in summary:
        by_set.setdefault(r["config"], {})[r["stimulus_set"]] = r
    return [plot_accuracy_vs_precision(out, by_set, {r["config"]: r for r in predictions}, target),
            plot_decomposition(out, decomposition, target),
            plot_error_vs_phase(out, axis, defaults, target),
            plot_cost_vs_accuracy(out, costs, lowest, target)]
