#!/usr/bin/env python3
"""Figures of the synthesis results, drawn from the CSV files in results/synth/.

  area_common.png          cell area per configuration at the common clock,
                           stacked by cell class and by block
  area_vs_period.png       cell area against the clock-period constraint,
                           default configurations
  area_vs_period_all.png   the same for all nine required configurations,
                           one panel per architecture
"""

from __future__ import annotations

import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
RESULTS_DIR = REPO_ROOT / "results" / "synth"

# Categorical slots in fixed order (validated light-mode palette), text inks.
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600"]
TEXT = "#191919"
TEXT_MUTED = "#666666"
GRID = "#e6e6e6"
SURFACE = "#ffffff"
FAMILY_TITLE = {"lut": "Quarter-wave LUT", "fold": "Folded CORDIC", "pipe": "Pipelined CORDIC"}


def load(name: str) -> list[dict]:
    with open(RESULTS_DIR / name) as fh:
        return list(csv.DictReader(fh))


def style_axes(ax) -> None:
    ax.set_facecolor(SURFACE)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID)
    ax.tick_params(colors=TEXT_MUTED, labelcolor=TEXT, length=0)
    ax.grid(color=GRID, linewidth=1)
    ax.set_axisbelow(True)


def common_rows(summary: list[dict]) -> tuple[list[dict], str]:
    campaigns = {r["campaign"]: r for r in load("campaigns.csv")}
    period = campaigns["common"]["common_period_ns"]
    rows = [r for r in summary if r["campaign"] == "common" and r["period_constraint_ns"] == period]
    return rows, period


def family_order(row: dict) -> tuple[int, int]:
    """LUT, folded, pipelined; within a family by increasing precision."""
    return (["lut", "fold", "pipe"].index(row["arch"]), int(row["lut_bits"] or row["n_iter"]))


def plot_area_common(summary: list[dict]) -> None:
    rows, period = common_rows(summary)
    # First configuration at the top of a horizontal bar chart.
    rows = sorted(rows, key=family_order, reverse=True)
    role_note = {"default": "  (default)", "extension": "  (ext.)", "sweep": ""}
    names = [r["config"] + role_note[r["role"]] for r in rows]
    y = range(len(rows))
    panels = [
        ("By cell class", [("Combinational (excl. buf/inv)", "area_comb_excl_bufinv_um2"),
                           ("Buffers / inverters", "area_bufinv_um2"),
                           ("Sequential (flip-flops)", "area_seq_um2")]),
        ("By block", [("Datapath u_dp", "area_datapath_um2"),
                      ("Trig engine (excl. ROM)", "area_trig_engine_um2"),
                      ("Sine ROMs u_rom_a + u_rom_b", "area_rom_um2"),
                      ("Top level", "area_remainder_um2")]),
    ]
    fig, axes = plt.subplots(1, 2, figsize=(13, 8.2), sharey=True, facecolor=SURFACE)
    for ax, (title, segments) in zip(axes, panels):
        style_axes(ax)
        ax.grid(axis="y", visible=False)
        left = [0.0] * len(rows)
        for color, (label, col) in zip(SERIES, segments):
            width = [float(r[col] or 0) for r in rows]
            # A white edge leaves the 2 px surface gap between stacked segments.
            ax.barh(y, width, left=left, height=0.62, color=color, label=label,
                    edgecolor=SURFACE, linewidth=1.5)
            left = [a + b for a, b in zip(left, width)]
        for yi, total in zip(y, left):
            ax.text(total + 400, yi, f"{total:,.0f}", va="center", fontsize=8, color=TEXT_MUTED)
        ax.set_title(title, loc="left", color=TEXT, fontsize=11)
        ax.set_xlabel("Cell area (um$^2$)", color=TEXT)
        ax.set_xlim(0, max(left) * 1.14)
        ax.xaxis.set_major_formatter(matplotlib.ticker.StrMethodFormatter("{x:,.0f}"))
        ax.legend(loc="upper left", bbox_to_anchor=(0, -0.09), ncol=2, frameon=False,
                  fontsize=8.5, labelcolor=TEXT)
    axes[0].set_yticks(list(y))
    axes[0].set_yticklabels(names, fontsize=9)
    fig.suptitle(f"park_core cell area at the common clock ({float(period):.3f} ns), "
                 "SAED32 RVT ss0p95v125c, DC compile_ultra (measured, post-synthesis)",
                 x=0.01, ha="left", color=TEXT, fontsize=11)
    fig.tight_layout()
    fig.savefig(RESULTS_DIR / "area_common.png", dpi=150)
    plt.close(fig)


def sweep_series(summary: list[dict], config: str) -> tuple[list[float], list[float], list[bool]]:
    rows = sorted((r for r in summary if r["campaign"] == "sweep" and r["config"] == config),
                  key=lambda r: float(r["period_constraint_ns"]))
    return ([float(r["period_constraint_ns"]) for r in rows], [float(r["area_total_cell_um2"]) for r in rows],
            [r["met"] == "yes" for r in rows])


def draw_series(ax, summary, achieved, config, color, label) -> None:
    xs, ys, met = sweep_series(summary, config)
    ax.plot(xs, ys, color=color, linewidth=2, solid_capstyle="round", label=label, zorder=2)
    ax.scatter([x for x, m in zip(xs, met) if m], [v for v, m in zip(ys, met) if m],
               s=36, color=color, edgecolor=SURFACE, linewidth=1.5, zorder=3)
    ax.scatter([x for x, m in zip(xs, met) if not m], [v for v, m in zip(ys, met) if not m],
               s=36, facecolor=SURFACE, edgecolor=color, linewidth=1.5, zorder=3)
    a = achieved.get(config)
    if a and a["achieved_period_ns"]:
        ax.scatter([float(a["achieved_period_ns"])], [float(a["area_at_achieved_um2"])], s=130,
                   facecolor="none", edgecolor=TEXT, linewidth=1.2, zorder=4)


def plot_area_vs_period(summary: list[dict]) -> None:
    achieved = {r["config"]: r for r in load("achieved_clock.csv")}
    defaults = [r["config"] for r in achieved.values() if r["role"] == "default"]
    common_period = float({r["campaign"]: r for r in load("campaigns.csv")}["common"]["common_period_ns"])
    fig, ax = plt.subplots(figsize=(8.5, 5.2), facecolor=SURFACE)
    style_axes(ax)
    ax.axvline(common_period, color=TEXT_MUTED, linewidth=1, zorder=1)
    ax.annotate(f"common clock {common_period:.3f} ns", (common_period, 1.0), xycoords=("data", "axes fraction"),
                xytext=(4, -12), textcoords="offset points", fontsize=8, color=TEXT_MUTED)
    for color, config in zip(SERIES, defaults):
        draw_series(ax, summary, achieved, config, color, config)
    ax.set_xlabel("Clock period constraint (ns)", color=TEXT)
    ax.set_ylabel("Total cell area (um$^2$)", color=TEXT)
    ax.yaxis.set_major_formatter(matplotlib.ticker.StrMethodFormatter("{x:,.0f}"))
    ax.set_title("Area against clock constraint, default configurations\n"
                 "filled = timing met, hollow = violated, ring = smallest passing period "
                 "(achieved post-synthesis clock)", loc="left", color=TEXT, fontsize=10)
    ax.legend(frameon=False, labelcolor=TEXT)
    fig.tight_layout()
    fig.savefig(RESULTS_DIR / "area_vs_period.png", dpi=150)
    plt.close(fig)


def plot_area_vs_period_all(summary: list[dict]) -> None:
    achieved = {r["config"]: r for r in load("achieved_clock.csv")}
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.8), facecolor=SURFACE)
    for ax, family in zip(axes, ("lut", "fold", "pipe")):
        style_axes(ax)
        configs = [r for r in achieved.values() if r["arch"] == family]
        for color, row in zip(SERIES, configs):
            label = row["config"] + (" (default)" if row["role"] == "default" else "")
            draw_series(ax, summary, achieved, row["config"], color, label)
        ax.set_title(FAMILY_TITLE[family], loc="left", color=TEXT, fontsize=11)
        ax.set_xlabel("Clock period constraint (ns)", color=TEXT)
        ax.yaxis.set_major_formatter(matplotlib.ticker.StrMethodFormatter("{x:,.0f}"))
        ax.legend(frameon=False, fontsize=8, labelcolor=TEXT)
    axes[0].set_ylabel("Total cell area (um$^2$)", color=TEXT)
    fig.suptitle("Area against clock constraint, required configurations "
                 "(filled = met, hollow = violated, ring = achieved period); each panel has its own scale",
                 x=0.01, ha="left", color=TEXT, fontsize=10)
    fig.tight_layout()
    fig.savefig(RESULTS_DIR / "area_vs_period_all.png", dpi=150)
    plt.close(fig)


def main() -> None:
    summary = load("synth_summary.csv")
    plot_area_common(summary)
    plot_area_vs_period(summary)
    plot_area_vs_period_all(summary)
    print(f"figures written to {RESULTS_DIR.relative_to(REPO_ROOT)}/")


if __name__ == "__main__":
    main()
