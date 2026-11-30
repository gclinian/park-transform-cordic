#!/usr/bin/env python3
"""Figure of the activity-based power results (results/gls/power.csv).

    python syn/gls/plot.py

energy_power.png, two panels with one bar per configuration of power.csv:
energy per transform in the continuous stream, and average power in the
robot duty cycle.  Each bar is split into dynamic power (solid) and leakage
(hatched).  Colours are the architecture-family slots of the synthesis and
robot figures (robot/render.py: LUT slot 1, folded slot 2, pipelined slot 3;
a later architecture takes the slot of its ARCH code).
"""
from __future__ import annotations

import json

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402

import glslib  # noqa: E402
from parkfx import Config  # noqa: E402
from robot.render import FAMILY_SLOT, SERIES_SLOTS  # noqa: E402

TEXT = "#191919"
TEXT_MUTED = "#666666"
GRID = "#e6e6e6"
SURFACE = "#ffffff"
LEAKAGE_HATCH = "////"
# Fixed metadata so a rerun writes the same bytes.
PNG_METADATA = {"Software": None}


def family_color(cfg: Config) -> str:
    return SERIES_SLOTS[FAMILY_SLOT.get(cfg.arch, cfg.arch_code) % len(SERIES_SLOTS)]


def style_axes(ax) -> None:
    ax.set_facecolor(SURFACE)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID)
    ax.tick_params(colors=TEXT_MUTED, labelcolor=TEXT, length=0)
    ax.grid(axis="x", color=GRID, linewidth=1)
    ax.set_axisbelow(True)


def stacked_bars(ax, configs: list[Config], dynamic: list[float], leakage: list[float],
                 unit: str, digits: int, labels: list[str]) -> None:
    """Horizontal bars, first configuration on top: dynamic solid, leakage hatched."""
    y = list(range(len(configs)))[::-1]
    colors = [family_color(c) for c in configs]
    ax.barh(y, dynamic, height=0.6, color=colors, edgecolor=SURFACE, linewidth=1.5)
    # Hatch in the family colour on a white segment: same identity, other component.
    ax.barh(y, leakage, left=dynamic, height=0.6, color=SURFACE, edgecolor=colors,
            hatch=LEAKAGE_HATCH, linewidth=1.0)
    totals = [d + s for d, s in zip(dynamic, leakage)]
    span = max(totals)
    for yi, total in zip(y, totals):
        ax.text(total + span * 0.015, yi, f"{total:,.{digits}f} {unit}", va="center",
                fontsize=10, color=TEXT)
    ax.set_yticks(y)
    ax.set_yticklabels(labels, fontsize=10.5)
    ax.set_xlim(0, span * 1.28)


def main() -> None:
    rows = glslib.read_csv(glslib.RESULTS / "power.csv")
    configs = sorted({Config.from_name(r["config"]) for r in rows}, key=glslib.config_order)
    by = {(r["config"], r["workload"]): r for r in rows if r["workload"] in ("stream", "duty")}
    period_ns = int(rows[0]["clock_period_ps"]) / 1000

    stream = [by[c.name, "stream"] for c in configs]
    duty = [by[c.name, "duty"] for c in configs]
    stream_dyn = [float(r["est_dynamic_energy_per_transform_pj"]) for r in stream]
    stream_leak = [float(r["est_energy_per_transform_pj"]) - d for r, d in zip(stream, stream_dyn)]

    fig, axes = plt.subplots(1, 2, figsize=(12.5, 4.6), facecolor=SURFACE)
    for ax in axes:
        style_axes(ax)
    stacked_bars(axes[0], configs, stream_dyn, stream_leak, "pJ", 1, [f"{c.name}\nII = {c.ii}" for c in configs])
    axes[0].set_title("Energy per transform, continuous stream at the core's own\n"
                      "initiation interval (total power x clock period x II)",
                      loc="left", fontsize=10.5, color=TEXT)
    axes[0].set_xlabel("Energy per transform (pJ)", color=TEXT)
    tick_cycles = json.loads((glslib.RESULTS / "power_record.json").read_text())["duty_tick_cycles"]
    stacked_bars(axes[1], configs, [float(r["est_dynamic_uw"]) / 1000 for r in duty],
                 [float(r["est_leakage_uw"]) / 1000 for r in duty], "mW", 2, [c.name for c in configs])
    axes[1].set_title(f"Average power, robot duty cycle: 1 forward + 1 inverse\n"
                      f"transform per {tick_cycles:,} cycles (100 us control tick), idle otherwise",
                      loc="left", fontsize=10.5, color=TEXT)
    axes[1].set_xlabel("Average power (mW)", color=TEXT)
    legend = [Patch(facecolor=TEXT_MUTED, edgecolor=SURFACE, label="dynamic"),
              Patch(facecolor=SURFACE, edgecolor=TEXT_MUTED, hatch=LEAKAGE_HATCH, label="leakage")]
    fig.legend(handles=legend, loc="lower right", ncol=2, frameon=False, fontsize=10,
               labelcolor=TEXT, bbox_to_anchor=(0.99, 0.0))
    fig.suptitle(f"park_core gate-level power at the common clock ({period_ns:.3f} ns): ESTIMATES from "
                 "simulated switching activity (SAIF) with DC report_power,\nSAED32 RVT ss0p95v125c, "
                 "pre-layout wire-load parasitics, ideal clock (no clock tree)",
                 x=0.01, ha="left", fontsize=11, color=TEXT)
    fig.tight_layout(rect=(0, 0.05, 1, 1))
    out = glslib.RESULTS / "energy_power.png"
    fig.savefig(out, dpi=150, metadata=PNG_METADATA)
    plt.close(fig)
    print(f"wrote {glslib.relative(out)}")


if __name__ == "__main__":
    main()
