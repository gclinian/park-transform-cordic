#!/usr/bin/env python3
"""Figures of the activity-based power results (results/gls/).

    python syn/gls/plot.py

energy_power.png, two panels with one bar per configuration of power.csv:
energy per transform in the continuous stream, and average power in the
robot duty cycle.  Each bar is split into data switching (registers and
logic, solid), clocking (the flip-flops' internal power at their clock pins,
which includes capturing a new value, and the clock net; light tint) and
leakage (hatched).

energy_area_time.png, two panels with one point per netlist of
energy_area_time.csv: energy per transform against cell area, and against
time per transform (both at the common clock).  A HOLD_COEF = 0 variant is a
hollow marker joined to its base design by a thin line.

Colours are the architecture-family slots of the synthesis and robot figures
(robot/render.py FAMILY_SLOT: lut, fold, pipe, rfold, rpipe).
"""
from __future__ import annotations

import json

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import to_hex, to_rgb  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402

import glslib  # noqa: E402
from parkfx import Config  # noqa: E402
from robot.render import FAMILY_SLOT, SERIES_SLOTS  # noqa: E402

TEXT = "#191919"
TEXT_MUTED = "#666666"
GRID = "#e6e6e6"
SURFACE = "#ffffff"
LEAKAGE_HATCH = "////"
TINT = 0.45            # clocking segment: family colour mixed with this share of white
# Fixed metadata so a rerun writes the same bytes.
PNG_METADATA = {"Software": None}
SEGMENTS = ("data", "clocking", "leakage")
LABELS = {"data": "data switching: registers and logic",
          "clocking": "clocking: flip-flop clock pins (incl. data capture) + clock net",
          "leakage": "leakage"}


def family_color(cfg: Config) -> str:
    return SERIES_SLOTS[FAMILY_SLOT.get(cfg.arch, cfg.arch_code) % len(SERIES_SLOTS)]


def bar_label(cfg: Config, extra: str = "") -> str:
    """A bar's label: the name, "(ablation)" for a HOLD_COEF = 0 variant."""
    variant = isinstance(cfg, glslib.Design) and cfg.is_variant
    return cfg.name + (" (ablation)" if variant else "") + extra


def tint(color: str) -> str:
    return to_hex([c + (1 - c) * TINT for c in to_rgb(color)])


def segments_uw(row: dict[str, str]) -> dict[str, float]:
    """A power.csv row split into data switching, clocking and leakage (uW);
    the three add up to est_total_uw."""
    return {"data": float(row["est_data_dynamic_uw"]),
            "clocking": float(row["est_clock_network_dynamic_uw"]) + float(row["est_clock_net_switching_uw"]),
            "leakage": float(row["est_leakage_uw"])}


def style_axes(ax) -> None:
    ax.set_facecolor(SURFACE)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID)
    ax.tick_params(colors=TEXT_MUTED, labelcolor=TEXT, length=0)
    ax.grid(axis="x", color=GRID, linewidth=1)
    ax.set_axisbelow(True)


def stacked_bars(ax, configs: list[Config], parts: list[dict[str, float]], totals: list[str],
                 labels: list[str], room: float = 1.42) -> None:
    """Horizontal bars, first configuration on top: data switching solid,
    clocking in a light tint, leakage hatched, all in the family colour."""
    y = list(range(len(configs)))[::-1]
    colors = [family_color(c) for c in configs]
    left = [0.0] * len(configs)
    styles = {"data": dict(color=colors, edgecolor=SURFACE, linewidth=1.5),
              "clocking": dict(color=[tint(c) for c in colors], edgecolor=SURFACE, linewidth=1.5),
              "leakage": dict(color=SURFACE, edgecolor=colors, hatch=LEAKAGE_HATCH, linewidth=1.0)}
    for name in SEGMENTS:
        widths = [p[name] for p in parts]
        ax.barh(y, widths, left=left, height=0.6, **styles[name])
        left = [a + b for a, b in zip(left, widths)]
    span = max(left)
    for yi, end, text in zip(y, left, totals):
        ax.text(end + span * 0.015, yi, text, va="center", fontsize=10, color=TEXT)
    ax.set_yticks(y)
    ax.set_yticklabels(labels, fontsize=10.5)
    ax.set_xlim(0, span * room)


def energy_power() -> None:
    rows = glslib.read_csv(glslib.RESULTS / "power.csv")
    configs = sorted({glslib.design(r["config"]) for r in rows}, key=glslib.config_order)
    by = {(r["config"], r["workload"]): r for r in rows if r["workload"] in ("stream", "duty")}
    period_ns = int(rows[0]["clock_period_ps"]) / 1000

    stream = [by[c.name, "stream"] for c in configs]
    duty = [by[c.name, "duty"] for c in configs]
    stream_pj = [{k: v * period_ns * c.ii / 1000 for k, v in segments_uw(r).items()}
                 for c, r in zip(configs, stream)]
    duty_mw = [{k: v / 1000 for k, v in segments_uw(r).items()} for r in duty]

    fig, axes = plt.subplots(1, 2, figsize=(12.5, 1.5 + 0.55 * len(configs)), facecolor=SURFACE)
    for ax in axes:
        style_axes(ax)
    stacked_bars(axes[0], configs, stream_pj, [f"{float(r['est_energy_per_transform_pj']):.2f} pJ" for r in stream],
                 [bar_label(c, f"\nII = {c.ii}") for c in configs])
    axes[0].set_title("Energy per transform, continuous stream at the core's own\n"
                      "initiation interval (total power x clock period x II)",
                      loc="left", fontsize=10.5, color=TEXT)
    axes[0].set_xlabel("Energy per transform (pJ)", color=TEXT)
    tick_cycles = json.loads((glslib.RESULTS / "power_record.json").read_text())["duty_tick_cycles"]
    stacked_bars(axes[1], configs, duty_mw,
                 [f"{float(r['est_total_uw']) / 1000:.2f} mW\n(data switching {1000 * p['data']:.2f} uW)"
                  for r, p in zip(duty, duty_mw)], [bar_label(c) for c in configs], room=1.8)
    axes[1].set_title(f"Average power, robot duty cycle: 1 forward + 1 inverse\n"
                      f"transform per {tick_cycles:,} cycles (100 us tick), idle otherwise",
                      loc="left", fontsize=10.5, color=TEXT)
    axes[1].set_xlabel("Average power (mW)", color=TEXT)
    legend = [Patch(facecolor=TEXT_MUTED, edgecolor=SURFACE, label=LABELS["data"]),
              Patch(facecolor=tint(TEXT_MUTED), edgecolor=SURFACE, label=LABELS["clocking"]),
              Patch(facecolor=SURFACE, edgecolor=TEXT_MUTED, hatch=LEAKAGE_HATCH, label=LABELS["leakage"])]
    fig.legend(handles=legend, loc="lower right", ncol=3, frameon=False, fontsize=10,
               labelcolor=TEXT, bbox_to_anchor=(0.99, 0.0))
    fig.suptitle(f"park_core gate-level power at the common clock ({period_ns:.3f} ns): ESTIMATES from "
                 "simulated state-dependent switching activity (SAIF),\nDC report_power plus the clock net, "
                 "SAED32 RVT ss0p95v125c, pre-layout wire-load parasitics, ideal clock (no clock-tree buffers)",
                 x=0.01, ha="left", fontsize=11, color=TEXT)
    fig.tight_layout(rect=(0, 0.06, 1, 1))
    out = glslib.RESULTS / "energy_power.png"
    fig.savefig(out, dpi=150, metadata=PNG_METADATA)
    plt.close(fig)
    print(f"wrote {glslib.relative(out)}")


def scatter(ax, rows: list[dict], x_key: str) -> None:
    """Energy per transform against ``x_key``: designs filled, -hold0 variants
    hollow and joined to their base design; names next to the points."""
    at = {r["config"]: (float(r[x_key]), float(r["est_energy_per_transform_pj"])) for r in rows}
    for r in rows:
        cfg = glslib.design(r["config"])
        color = family_color(cfg)
        x, y = at[r["config"]]
        if cfg.is_variant:
            bx, by = at.get(cfg.base.name, (x, y))
            ax.plot([bx, x], [by, y], color=color, linewidth=1.0, zorder=1)
            ax.scatter([x], [y], s=46, facecolor=SURFACE, edgecolor=color, linewidth=1.5, zorder=3)
        else:
            ax.scatter([x], [y], s=46, color=color, zorder=3)
        # Variants are labelled above the point, designs to its right, so a pair close together stays legible.
        ax.annotate(bar_label(cfg), (x, y), xytext=(0, 9) if cfg.is_variant else (8, 0), textcoords="offset points",
                    ha="center" if cfg.is_variant else "left", va="bottom" if cfg.is_variant else "center",
                    fontsize=9, color=TEXT)


def energy_area_time() -> None:
    path = glslib.RESULTS / "energy_area_time.csv"
    if not path.is_file():
        return
    rows = sorted(glslib.read_csv(path), key=lambda r: glslib.config_order(glslib.design(r["config"])))
    period_ns = float(rows[0]["clock_period_ns"])
    fig, axes = plt.subplots(1, 2, figsize=(12.5, 5.0), facecolor=SURFACE)
    for ax in axes:
        style_axes(ax)
        ax.grid(axis="y", color=GRID, linewidth=1)
        ax.set_ylabel("Energy per transform (pJ)", color=TEXT)
        ax.set_ylim(0, max(float(r["est_energy_per_transform_pj"]) for r in rows) * 1.15)
    scatter(axes[0], rows, "area_um2")
    axes[0].set_xlabel("Cell area at the common clock (um^2)", color=TEXT)
    axes[0].set_xlim(0, max(float(r["area_um2"]) for r in rows) * 1.2)
    axes[0].set_title("Energy per transform against area", loc="left", fontsize=10.5, color=TEXT)
    scatter(axes[1], rows, "time_per_transform_ns")
    axes[1].set_xscale("log")
    axes[1].set_xlim(0.5, max(float(r["time_per_transform_ns"]) for r in rows) * 2.5)
    axes[1].set_xlabel(f"Time per transform = {period_ns:.3f} ns x II (ns, log scale)", color=TEXT)
    axes[1].set_title("Energy per transform against time per transform", loc="left", fontsize=10.5, color=TEXT)
    fig.suptitle(f"park_core netlists at the common clock ({period_ns:.3f} ns): energy ESTIMATES from simulated "
                 "switching activity (DC report_power plus the clock net),\nSAED32 RVT ss0p95v125c, pre-layout, "
                 "ideal clock; areas from Design Compiler. Hollow: HOLD_COEF = 0 ablation, joined to its design.",
                 x=0.01, ha="left", fontsize=11, color=TEXT)
    fig.tight_layout(rect=(0, 0, 1, 0.92))
    out = glslib.RESULTS / "energy_area_time.png"
    fig.savefig(out, dpi=150, metadata=PNG_METADATA)
    plt.close(fig)
    print(f"wrote {glslib.relative(out)}")


def main() -> None:
    energy_power()
    energy_area_time()


if __name__ == "__main__":
    main()
