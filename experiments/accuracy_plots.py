"""Figures of the accuracy experiment, drawn from its result files.

    accuracy_vs_precision.png   measured peak and RMSE against the precision parameter,
                                predicted [LB, UB], target and half-LSB floor
    error_decomposition.png     peak of each error term against the precision parameter
    error_vs_phase.png          per-phase error of one configuration per family
    cost_vs_accuracy.png        cell area at the common clock against measured peak error
    word_length.png            model study: peak error against word length, knee and contract

Colours follow the architecture family as in results/synth and results/robot:
slot ``Config.arch_code`` of the categorical palette (LUT blue, folded CORDIC
orange, pipelined CORDIC aqua, folded rotator amber, pipelined rotator pink).
Lines that coincide (folded and pipelined outputs are bit-identical) are drawn
solid and dashed on top of each other, markers as dot and ring, so both
families stay visible.  Axis limits and panel
titles follow the data, so configurations added later are never cut off.
"""
from __future__ import annotations

from pathlib import Path
from typing import Iterable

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
from experiments.accuracy_metrics import precision  # noqa: E402
from experiments.accuracy_stimulus import AXIS_VECTORS  # noqa: E402

SERIES = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647")
TEXT = "#191919"
TEXT_MUTED = "#666666"
GRID = "#e6e6e6"
SURFACE = "#ffffff"
REFERENCE = "#8c8c8c"
DPI = 150

ENGINE_NAME = {"lut": "Quarter-wave LUT", "cordic": "CORDIC", "rotator": "Rotator"}
ENGINE_AXIS = {"lut": "Quarter-wave ROM intervals 2^LUT_BITS (log scale)",
               "cordic": "CORDIC micro-rotations N_ITER",
               "rotator": "Rotator micro-rotations N_ITER"}
TERM_STYLE = {"phase": "--", "word": ":", "output": "-."}
BIN_CODES = 256                      # phase codes per bin of the full-turn view
ZOOM_CODES = 192                     # phase codes of the zoomed view (3 lut256 intervals)
ERROR_FLOOR = 1e-7                   # p.u.; exact-zero errors are drawn here on log axes
ERROR_TOP = 0.08                     # p.u.; default top of the error axes
VISIBLE_WINDOW = 1.1                 # UB/LB below this ratio is narrower than a line on log axes


def color(arch: str) -> str:
    """The family's categorical slot: its ARCH code."""
    return SERIES[ARCH_CODES[arch] % len(SERIES)]


def panel_key(cfg: Config) -> str:
    """Configurations sharing an engine share a panel; an unknown engine gets its own."""
    return engine_of(cfg) or cfg.arch


def listing(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def panel_title(key: str, cfgs: list[Config]) -> str:
    """The engine, with the families actually drawn when they are not just the engine."""
    archs = list(by_arch(cfgs))
    name = ENGINE_NAME.get(key, key)
    return name if archs == [key] else f"{name}: {listing(archs)}"


def error_limits(values: Iterable[float]) -> tuple[float, float]:
    """Log-axis limits: [ERROR_FLOOR, ERROR_TOP], widened to hold every positive value."""
    finite = [v for v in values if np.isfinite(v) and v > 0]
    return (min([ERROR_FLOOR, *(0.5 * v for v in finite)]),
            max([ERROR_TOP, *(1.5 * v for v in finite)]))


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


def by_arch(cfgs: list[Config]) -> dict[str, list[Config]]:
    out: dict[str, list[Config]] = {}
    for cfg in cfgs:
        out.setdefault(cfg.arch, []).append(cfg)
    return out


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


def series_style(index: int) -> dict:
    """First family in a panel solid with filled dots, later ones dashed with rings."""
    if index == 0:
        return {"linestyle": "-", "marker": "o", "markersize": 6}
    return {"linestyle": (0, (4, 3)), "marker": "o", "markersize": 11,
            "markerfacecolor": "none", "markeredgewidth": 1.5}


def _log_error_axis(ax, label: str, values: Iterable[float]) -> None:
    ax.set_yscale("log")
    ax.set_ylim(*error_limits(values))
    ax.set_ylabel(label, color=TEXT, fontsize=10)


def _legend(ax, **kwargs) -> None:
    """Opaque legend box, so lines passing behind it do not cross its text; none
    when the panel has nothing labelled."""
    if ax.get_legend_handles_labels()[0]:
        ax.legend(frameon=True, facecolor=SURFACE, edgecolor=GRID, framealpha=1, fontsize=8.5,
                  labelcolor=TEXT, **kwargs)


def _note(ax, text: str) -> None:
    ax.text(0.5, 0.5, text, transform=ax.transAxes, ha="center", va="center", fontsize=9.5,
            color=TEXT_MUTED)


def _absent(out: Path, name: str) -> None:
    """A figure with nothing to draw: remove the file an earlier report may have
    left, so the directory never shows a figure of other data."""
    (out / name).unlink(missing_ok=True)
    return None


def _save(fig, out: Path, name: str) -> str:
    fig.savefig(out / name, dpi=DPI, facecolor=SURFACE)
    plt.close(fig)
    return name


# --------------------------------------------------------------------------
# accuracy_vs_precision.png
# --------------------------------------------------------------------------

def _number(row: dict, key: str) -> float:
    value = row.get(key, "")
    return float(value) if value not in ("", "none") else np.nan


def bounds_series(cfgs: list[Config], predictions: dict[str, dict]) -> tuple[list, list, list]:
    """x, LB and UB per precision value (LB nan where none).  Bounds belong to the
    engine, so families sharing a panel share them; each precision appears once."""
    rows: dict[int, dict] = {}
    for c in cfgs:
        if predictions.get(c.name, {}).get("predicted_ub_pu"):
            rows.setdefault(precision(c), predictions[c.name])
    x = sorted(rows)
    return (x, [_number(rows[k], "predicted_lb_axis_pu") for k in x],
            [_number(rows[k], "predicted_ub_pu") for k in x])


def finite_runs(values: np.ndarray) -> list[list[int]]:
    """Index runs of consecutive finite values."""
    runs: list[list[int]] = []
    for i, finite in enumerate(np.isfinite(values)):
        if finite and runs and runs[-1][-1] == i - 1:
            runs[-1].append(i)
        elif finite:
            runs.append([i])
    return runs


def window_visible(lb: list[float], ub: list[float]) -> bool:
    """True when some predicted window is wide enough to show as two lines on log axes."""
    return any(not np.isfinite(lo) or hi / lo > VISIBLE_WINDOW for lo, hi in zip(lb, ub))


MEASURE_STYLE = {"measured peak": {"linewidth": 2},
                 "measured RMSE, unit disk": {"linewidth": 1.2, "alpha": 0.75}}


def _draw_series(ax, cfgs: list[Config], label: str, values: dict[str, float]) -> None:
    """One line per family through ``values`` (config name -> y); first family solid,
    later ones dashed with ring markers so coinciding lines stay visible."""
    for i, (arch, members) in enumerate(by_arch(cfgs).items()):
        members = [c for c in members if c.name in values]
        style = {**series_style(i), **MEASURE_STYLE.get(label, {"linewidth": 2})}
        if label.startswith("measured RMSE") and i == 0:
            style["linestyle"] = (0, (1, 1.5))
        ax.plot([precision(c) for c in members], [values[c.name] for c in members],
                color=color(arch), label=f"{arch}: {label}", zorder=3, **style)


def _draw_bounds_top(ax, x: list, lb: list, ub: list) -> None:
    if window_visible(lb, ub):
        ax.plot(x, ub, color=TEXT_MUTED, linewidth=1, marker="_", markersize=10, zorder=2,
                label="predicted UB (any input of norm <= 1)")
        ax.plot(x, lb, color=TEXT_MUTED, linewidth=1, linestyle=(0, (3, 2)), marker="_",
                markersize=10, zorder=2, label="predicted LB (axis-sweep peak)")
    else:
        ax.plot([], [], " ", label="predicted [LB, UB]: narrower than the line here; "
                                   "see the panel below")


def _draw_window(ax, cfgs: list[Config], by_set: dict, x: list, lb: list, ub: list) -> None:
    """Axis-sweep peak / UB with the predicted window [LB/UB, 1]; no band where no LB."""
    low = np.divide(lb, ub)
    window = {"color": REFERENCE, "alpha": 0.2, "label": "predicted window [LB/UB, 1]"}
    for run in finite_runs(low):
        if len(run) > 1:
            ax.fill_between(np.take(x, run), low[run], 1.0, linewidth=0, **window)
        else:                               # a window with no neighbour: a band has no width
            ax.vlines(np.take(x, run), low[run], 1.0, linewidth=10, **window)
        window.pop("label", None)
    ub_of = dict(zip(x, ub))
    ratio = {c.name: float(by_set[c.name]["axis_sweep"]["peak_abs_err_pu"]) / ub_of[precision(c)]
             for c in cfgs if precision(c) in ub_of}
    _draw_series(ax, [c for c in cfgs if c.name in ratio], "axis-sweep peak / UB", ratio)
    floor = min(np.nanmin(low) if np.isfinite(low).any() else 1.0, min(ratio.values()))
    ax.set_ylim(floor - 0.15 * (1 - floor), 1 + 0.1 * (1 - floor))
    for k, lo in zip(x, low):
        if not np.isfinite(lo):
            ax.annotate("no LB derived:\nno window", (k, 0), xycoords=("data", "axes fraction"),
                        xytext=(-6, 6), textcoords="offset points", ha="right", va="bottom",
                        fontsize=8.5, color=TEXT_MUTED)


def plot_accuracy_vs_precision(out: Path, by_set: dict[str, dict[str, dict]],
                               predictions: dict[str, dict], target: float) -> str:
    groups = panels([Config.from_name(n) for n in by_set])
    fig, axes = plt.subplots(2, len(groups), figsize=(6.4 * len(groups), 8.6), squeeze=False,
                             facecolor=SURFACE, gridspec_kw={"height_ratios": [1.6, 1]})
    for (top, bottom), (key, cfgs) in zip(axes.T, groups):
        for ax in (top, bottom):
            style_axes(ax)
            set_precision_axis(ax, key, sorted({precision(c) for c in cfgs}))
        peak = {c.name: float(by_set[c.name]["combined"]["peak_abs_err_pu"]) for c in cfgs}
        rmse = {c.name: float(by_set[c.name]["unit_disk"]["rmse_pu"]) for c in cfgs}
        _draw_series(top, cfgs, "measured peak", peak)
        _draw_series(top, cfgs, "measured RMSE, unit disk", rmse)
        x, lb, ub = bounds_series(cfgs, predictions)
        if x:
            _draw_bounds_top(top, x, lb, ub)
            _draw_window(bottom, cfgs, by_set, x, lb, ub)
        else:
            _note(bottom, "no derivation of bounds covers this engine")
        reference_lines(top, target)
        _log_error_axis(top, "Absolute component error (p.u.)",
                        [*peak.values(), *rmse.values(), *ub, *lb])
        top.set_title(panel_title(key, cfgs), loc="left", color=TEXT, fontsize=11)
        _legend(top, loc="lower left")
        bottom.set_ylabel("Axis-sweep peak / predicted UB", color=TEXT, fontsize=10)
        bottom.set_title(f"{panel_title(key, cfgs)}: measured peak inside the predicted window",
                         loc="left", color=TEXT, fontsize=10.5)
        _legend(bottom, loc="lower left")
    fig.suptitle("Measured error of the RTL outputs against float64 vs precision, with predicted "
                 "bounds\n(top: peak over every tested vector of norm <= 1 and RMSE of the seeded "
                 "unit-disk vectors; bottom: axis-sweep peak relative to UB)",
                 x=0.01, ha="left", color=TEXT, fontsize=11)
    fig.tight_layout()
    return _save(fig, out, "accuracy_vs_precision.png")


# --------------------------------------------------------------------------
# error_decomposition.png
# --------------------------------------------------------------------------

def _term_series(rows: list[dict], term: str) -> list[float]:
    return [_number(r, f"{term}_term_peak_pu") for r in rows]


def _distinct_archs(members: dict[str, list[dict]]) -> list[tuple[str, list[str]]]:
    """Families with their own values, each with the families whose rows are identical."""
    fields = ["measured_peak_pu", *(f"{t}_term_peak_pu" for t in TERMS)]
    kept: list[tuple[str, list[str]]] = []
    for arch, rows in members.items():
        values = [[r.get(f, "") for f in fields] for r in rows]
        twin = next((k for k in kept
                     if [[r.get(f, "") for f in fields] for r in members[k[0]]] == values), None)
        if twin is None:
            kept.append((arch, []))
        else:
            twin[1].append(arch)
    return kept


SHORT_TERM = {"lut": {"phase": "phase truncation", "word": "ROM word rounding",
                      "output": "output rounding"},
              "cordic": {"phase": "residual angle", "word": "Q2.22 arithmetic + Q2.16 rounding",
                         "output": "output rounding"},
              "rotator": {"phase": "residual angle", "word": "word arithmetic (Q3.22)",
                          "output": "output rounding"}}
TERM_MARKER = {"phase": "s", "word": "^", "output": "D"}


def plot_decomposition(out: Path, decomposition: list[dict], target: float) -> str:
    rows = {r["config"]: r for r in decomposition}
    groups = panels([Config.from_name(n) for n in rows])
    fig, axes = plt.subplots(1, len(groups), figsize=(6.4 * len(groups), 7.0), squeeze=False,
                             facecolor=SURFACE)
    for ax, (key, cfgs) in zip(axes[0], groups):
        style_axes(ax)
        members = {a: [rows[c.name] for c in m] for a, m in by_arch(cfgs).items()}
        labels = SHORT_TERM.get(key, term_labels(cfgs[0]))
        series = _distinct_archs(members)
        drawn: list[float] = []
        for arch, twins in series:
            x = [precision(Config.from_name(r["config"])) for r in members[arch]]
            prefix = f"{arch}: " if len(series) > 1 else ""
            total = [float(r["measured_peak_pu"]) for r in members[arch]]
            ax.plot(x, total, color=color(arch), linewidth=4, alpha=0.45, solid_capstyle="round",
                    zorder=3, label=f"{prefix}measured total")
            drawn += total
            for term in TERMS:
                values = _term_series(members[arch], term)
                if not np.isfinite(values).any():
                    continue
                ax.plot(x, values, color=color(arch), linewidth=1.2, linestyle=TERM_STYLE[term],
                        marker=TERM_MARKER[term], markersize=5, zorder=4,
                        label=f"{prefix}{labels[term]} term")
                drawn += values
        names = "; ".join(" = ".join([a, *t]) + (" (identical)" if t else "") for a, t in series)
        reference_lines(ax, target)
        set_precision_axis(ax, key, sorted({precision(c) for c in cfgs}))
        _log_error_axis(ax, "Peak absolute component error (p.u.)", drawn)
        ax.set_title(panel_title(key, cfgs), loc="left", color=TEXT, fontsize=11)
        _legend(ax, loc="upper center", bbox_to_anchor=(0.5, -0.13), title=names,
                title_fontsize=8.5)
    fig.suptitle("Error decomposition of the measured axis-sweep error: peak of each term vs "
                 "precision\n(per transaction, measured error = phase term + word term + output "
                 "term; each term's peak falls on its own input; error_decomposition.csv)",
                 x=0.01, ha="left", color=TEXT, fontsize=11)
    fig.tight_layout()
    return _save(fig, out, "error_decomposition.png")


# --------------------------------------------------------------------------
# error_vs_phase.png
# --------------------------------------------------------------------------

def representatives(axis: list, defaults: list[str], verdicts: dict[str, str]) -> list:
    """One axis result per family: its manifest default when selected; else its
    configuration at the precision of a default that has the same precision
    parameter (rfold14 for the default fold14); else its least precise
    configuration that meets the target; else its most precise one."""
    families: dict[str, list] = {}
    for item in sorted(axis, key=lambda it: (it[0].arch_code, precision(it[0]))):
        families.setdefault(item[0].arch, []).append(item)
    default_cfgs = [Config.from_name(name) for name in defaults]
    chosen = []
    for items in families.values():
        default = [it for it in items if it[0].name in defaults]
        matching = [it for it in items for d in default_cfgs
                    if d.family != "lut" and it[0].family != "lut" and it[0].n_iter == d.n_iter]
        passing = [it for it in items if verdicts.get(it[0].name) == "pass"]
        chosen.append((default or matching or passing or items[-1:])[0])
    return chosen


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


def plot_error_vs_phase(out: Path, axis: list, defaults: list[str], verdicts: dict[str, str],
                        target: float) -> str:
    """One row per family (bit-identical ones share a row): full turn (peak per bin)
    and the first phase codes (every code)."""
    chosen = representatives(axis, defaults, verdicts)
    which = ("default configurations" if all(it[0].name in defaults for it in chosen) else
             "one configuration per family: the default, or the rotator at the defaults' N")
    groups = identical_groups(chosen)
    peaks = [per_phase_peak(it[0], it[2], it[3], it[4], len(AXIS_VECTORS)) for it, _ in groups]
    # Values below ERROR_FLOOR are drawn at it, so only the top follows the data.
    limits = (ERROR_FLOOR, error_limits(float(np.max(p["total"])) for p in peaks)[1])
    fig, axes = plt.subplots(len(groups), 2, figsize=(13, 2.7 * len(groups) + 1.4),
                             sharey=True, squeeze=False, facecolor=SURFACE,
                             gridspec_kw={"width_ratios": [1.5, 1]})
    degrees_per_code = 360 / PHASE_CODES
    for row, ((cfg, *_), twins), terms in zip(axes, groups, peaks):
        names = " = ".join([cfg.name, *twins])
        name = names + (" (bit-identical outputs)" if twins else "")
        total, phase = terms["total"], terms["phase"]
        binned = total.reshape(-1, BIN_CODES).max(axis=1)
        edges = np.arange(len(binned) + 1) * BIN_CODES * degrees_per_code
        full, zoom = row
        for ax in row:
            style_axes(ax)
            reference_lines(ax, target, inline=False)
            ax.set_yscale("log")
            ax.set_ylim(*limits)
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
    fig.suptitle(f"Measured RTL error against float64 over phase, {which}\n(largest |u| or |v| "
                 "error of the four unit-axis transactions at each phase code; exact zeros drawn "
                 f"at {ERROR_FLOOR:g})", x=0.01, ha="left", color=TEXT, fontsize=11)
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
COST_ERROR_RANGE = (0.06, 3e-5)      # default x range (p.u.), reversed: better to the right


def _segment_samples(xy: np.ndarray, per_segment: int = 24) -> np.ndarray:
    """Points along a display-space polyline."""
    steps = np.linspace(0, 1, per_segment)[:, None]
    return np.concatenate([a + steps * (b - a) for a, b in zip(xy[:-1], xy[1:])]) if len(xy) > 1 \
        else xy


def _is_clear(box, taken: list, samples: list[np.ndarray],
              markers: list[tuple[np.ndarray, float]], inside=None) -> bool:
    """True when a text box overlaps no earlier label, line sample or marker disc,
    and lies within ``inside`` (the axes box) when one is given."""
    cx, cy = (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2
    within = inside is None or (box.x0 >= inside.x0 and box.x1 <= inside.x1
                                and box.y0 >= inside.y0 and box.y1 <= inside.y1)
    return (within and not any(box.overlaps(other) for other in taken)
            and not any(np.any((s[:, 0] >= box.x0) & (s[:, 0] <= box.x1)
                               & (s[:, 1] >= box.y0) & (s[:, 1] <= box.y1)) for s in samples)
            and not any(abs(cx - c[0]) < box.width / 2 + r and abs(cy - c[1]) < box.height / 2 + r
                        for c, r in markers))


def place_labels(fig, ax, labels: list[tuple[str, float, float]], lines: list[np.ndarray],
                 rings: list[tuple[float, float]]) -> None:
    """Annotate each (text, x, y) at the first candidate position whose text box
    stays inside the axes and overlaps no marker, ring, line or earlier label; at
    the first candidate inside the axes when none is clear, else the first."""
    renderer = fig.canvas.get_renderer()
    frame = ax.get_window_extent(renderer)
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
        fallback = None
        for candidate in LABEL_CANDIDATES:
            note, box = annotate(text, x, y, candidate)
            if _is_clear(box, taken, samples, markers, frame):
                break
            if fallback is None and _is_clear(box, [], [], [], frame):
                fallback = candidate
            note.remove()
        else:
            note, box = annotate(text, x, y, fallback or LABEL_CANDIDATES[0])
        taken.append(box)


def cost_error_range(peaks: list[float]) -> tuple[float, float]:
    """Reversed x limits holding every peak: the default range, widened when needed."""
    left, right = COST_ERROR_RANGE
    return max([left, *(1.5 * p for p in peaks)]), min([right, *(0.5 * p for p in peaks)])


def plot_cost_vs_accuracy(out: Path, costs: list[dict], lowest: list[dict],
                          target: float) -> str | None:
    """None, and no file left from an earlier report, when no configuration has an area."""
    rows = [r for r in costs if r.get("area_total_cell_um2")]
    if not rows:
        return _absent(out, "cost_vs_accuracy.png")
    fig, ax = plt.subplots(figsize=(10, 6.4), facecolor=SURFACE)
    style_axes(ax)
    reference_lines(ax, target, horizontal=False)
    lines, labels = [], []
    unrolled = False
    for arch in sorted({r["arch"] for r in rows}, key=ARCH_CODES.get):
        members = sorted((r for r in rows if r["arch"] == arch),
                         key=lambda r: precision(Config.from_name(r["config"])))
        single = [r for r in members if Config.from_name(r["config"]).unroll == 1]
        if single:
            xy = np.array([(float(r["measured_peak_pu"]), float(r["area_total_cell_um2"]))
                           for r in single])
            ax.plot(xy[:, 0], xy[:, 1], color=color(arch), linewidth=1.5, marker="o",
                    markersize=7, markeredgecolor=SURFACE, markeredgewidth=1.5, label=arch,
                    zorder=3)
            lines.append(xy)
            labels += [(r["config"], x, y) for r, (x, y) in zip(single, xy)]
        for r in members:
            if Config.from_name(r["config"]).unroll == 1:
                continue
            x, y = float(r["measured_peak_pu"]), float(r["area_total_cell_um2"])
            ax.scatter([x], [y], s=46, facecolor="none", edgecolor=color(arch), linewidth=1.4,
                       zorder=3, label=None if unrolled else "UNROLL > 1 (accuracy of its "
                       "UNROLL = 1 row)")
            unrolled = True
            labels.append((r["config"], x, y))
    by_name = {r["config"]: r for r in rows}
    best = []
    for resolved, style, text in (
            ("yes", "-", "ring: lowest-area configuration meeting the target, per family"),
            ("no", "--", "dashed ring: lowest by single-run area only (not resolved from the "
                         "runner-up)")):
        ring = [(float(by_name[r["cheapest_qualifying"]]["measured_peak_pu"]),
                 float(by_name[r["cheapest_qualifying"]]["area_total_cell_um2"]))
                for r in lowest if r.get("cheapest_qualifying")
                and (r.get("cheapest_resolved") or "no") == resolved]
        if ring:
            ax.scatter([x for x, _ in ring], [y for _, y in ring], s=260, facecolor="none",
                       edgecolor=TEXT, linewidth=1.4, linestyle=style, zorder=4, label=text)
        best += ring
    ax.set_xscale("log")
    left, right = cost_error_range([float(r["measured_peak_pu"]) for r in rows])
    ax.axvspan(right, target, color="#f4f4f4", zorder=0)
    ax.set_xlim(left, right)
    ax.set_xlabel("Measured peak absolute component error (p.u., log scale; better to the right)",
                  color=TEXT, fontsize=10)
    ax.set_ylabel("Total cell area (um$^2$)", color=TEXT, fontsize=10)
    ax.yaxis.set_major_formatter(matplotlib.ticker.StrMethodFormatter("{x:,.0f}"))
    period, library = rows[0]["common_period_ns"], rows[0].get("library") or "library unknown"
    areas = [float(r["area_total_cell_um2"]) for r in rows]
    pad = 0.08 * (max(areas) - min(areas) or max(areas))
    ax.set_ylim(min(areas) - pad, max(areas) + pad)
    ax.set_title(f"Cost against accuracy: cell area at the common {period} ns clock (Design "
                 f"Compiler, {library}, post-synthesis)\nagainst the measured RTL peak error over "
                 "the tested norm <= 1 vectors; shaded = meets the target", loc="left", color=TEXT,
                 fontsize=10.5)
    _legend(ax, loc="upper center", bbox_to_anchor=(0.5, -0.13), ncol=3)
    fig.tight_layout()
    ylim = ax.get_ylim()
    place_labels(fig, ax, labels, [*lines, np.array([(target, ylim[0]), (target, ylim[1])])], best)
    return _save(fig, out, "cost_vs_accuracy.png")


# --------------------------------------------------------------------------
# word_length.png
# --------------------------------------------------------------------------

def plot_word_length(out: Path, rows: list[dict], target: float) -> str | None:
    """One panel per study (what is swept); one line per configuration, the knee and
    the contract's word length marked.  None without rows."""
    if not rows:
        return _absent(out, "word_length.png")
    studies: dict[str, list[dict]] = {}
    for r in rows:
        studies.setdefault(r["study"], []).append(r)
    fig, axes = plt.subplots(1, len(studies), figsize=(5.8 * len(studies), 6.6), squeeze=False,
                             facecolor=SURFACE)
    for ax, members in zip(axes[0], studies.values()):
        style_axes(ax)
        drawn: list[float] = []
        series: dict[str, list[dict]] = {}
        for r in members:
            series.setdefault(r["config"], []).append(r)
        for name, points in series.items():
            arch = points[0]["arch"]
            bits = [int(r["bits"]) for r in points]
            peak = [float(r["peak_combined_pu"]) for r in points]
            drawn += peak
            ax.plot(bits, peak, color=color(arch), linewidth=1.8, marker="o", markersize=4.5,
                    zorder=3, label=f"{name}: peak (model)")
            knee = int(points[0]["knee_bits"])
            contract = int(points[0]["contract_bits"])
            ax.plot([knee], [peak[bits.index(knee)]], marker="v", markersize=11, color=color(arch),
                    markeredgecolor=TEXT, linestyle="none", zorder=4,
                    label=f"{name}: knee, {knee} bits")
            ax.plot([contract], [peak[bits.index(contract)]], marker="s", markersize=10,
                    markerfacecolor="none", markeredgecolor=TEXT, markeredgewidth=1.6,
                    linestyle="none", zorder=5,
                    label=f"{name}: contract, {contract} bits (+{contract - knee} beyond the knee)")
            ax.axhline(float(points[0]["floor_pu"]), color=color(arch), linewidth=0.9,
                       linestyle=(0, (1, 2)), zorder=2)
        reference_lines(ax, target, inline=False)
        ax.set_yscale("log")
        ax.set_ylim(0.5 * min([E_OUT, *drawn]), 1.8 * max([target, *drawn]))
        ax.set_ylabel("Peak absolute component error (p.u.)", color=TEXT, fontsize=10)
        ax.set_xlabel(members[0]["title"], color=TEXT, fontsize=10)
        ax.xaxis.set_major_locator(matplotlib.ticker.MultipleLocator(2))
        title = members[0]["title"].split(" (")[0]
        ax.set_title(title[0].upper() + title[1:], loc="left", color=TEXT, fontsize=11)
        _legend(ax, loc="upper center", bbox_to_anchor=(0.5, -0.13), ncol=1)
    fig.suptitle("Word length against error: MODEL STUDY, not RTL (parameterised integer model, "
                 "bit-exact with parkfx at the contract's word lengths)\npeak over the axis sweep, "
                 "unit-disk and aimed vectors of norm <= 1; dotted: floor (smallest peak); knee: "
                 "first word length from which every peak is within 2^-15 of the floor",
                 x=0.01, ha="left", color=TEXT, fontsize=10.5)
    fig.tight_layout()
    return _save(fig, out, "word_length.png")


def draw_all(out: Path, summary: list[dict], predictions: list[dict], decomposition: list[dict],
             costs: list[dict], lowest: list[dict], axis: list, defaults: list[str],
             target: float, wordlength: list[dict] | None = None) -> dict[str, str | None]:
    """Draw every figure into ``out``; figure role -> file name (None: nothing to draw)."""
    by_set: dict[str, dict[str, dict]] = {}
    for r in summary:
        by_set.setdefault(r["config"], {})[r["stimulus_set"]] = r
    verdicts = {name: sets["combined"]["meets_target"] for name, sets in by_set.items()}
    return {"precision": plot_accuracy_vs_precision(out, by_set,
                                                    {r["config"]: r for r in predictions}, target),
            "decomposition": plot_decomposition(out, decomposition, target),
            "phase": plot_error_vs_phase(out, axis, defaults, verdicts, target),
            "cost": plot_cost_vs_accuracy(out, costs, lowest, target),
            "wordlength": plot_word_length(out, wordlength or [], target)}
