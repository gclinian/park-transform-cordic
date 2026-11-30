#!/usr/bin/env python3
"""Figure of the activity-based power results (results/gls/power.csv).

    python syn/gls/plot.py

energy_power.png, two panels with one bar per configuration of power.csv:
energy per transform in the continuous stream, and average power in the
robot duty cycle.  Each bar is split into data switching (registers and
logic, solid), clocking (the flip-flops' clock pins and the clock net, light
tint) and leakage (hatched).  Colours are the architecture-family slots of
the synthesis and robot figures (robot/render.py: LUT slot 1, folded slot 2,
pipelined slot 3; a later architecture takes the slot of its ARCH code).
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
          "clocking": "clocking: flip-flop clock pins + clock net",
          "leakage": "leakage"}


def family_color(cfg: Config) -> str:
    return SERIES_SLOTS[FAMILY_SLOT.get(cfg.arch, cfg.arch_code) % len(SERIES_SLOTS)]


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
                 labels: list[str]) -> None:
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
    ax.set_xlim(0, span * 1.42)


def main() -> None:
    rows = glslib.read_csv(glslib.RESULTS / "power.csv")
    configs = sorted({Config.from_name(r["config"]) for r in rows}, key=glslib.config_order)
    by = {(r["config"], r["workload"]): r for r in rows if r["workload"] in ("stream", "duty")}
    period_ns = int(rows[0]["clock_period_ps"]) / 1000

    stream = [by[c.name, "stream"] for c in configs]
    duty = [by[c.name, "duty"] for c in configs]
    stream_pj = [{k: v * period_ns * c.ii / 1000 for k, v in segments_uw(r).items()}
                 for c, r in zip(configs, stream)]
    duty_mw = [{k: v / 1000 for k, v in segments_uw(r).items()} for r in duty]

    fig, axes = plt.subplots(1, 2, figsize=(12.5, 4.9), facecolor=SURFACE)
    for ax in axes:
        style_axes(ax)
    stacked_bars(axes[0], configs, stream_pj, [f"{float(r['est_energy_per_transform_pj']):.2f} pJ" for r in stream],
                 [f"{c.name}\nII = {c.ii}" for c in configs])
    axes[0].set_title("Energy per transform, continuous stream at the core's own\n"
                      "initiation interval (total power x clock period x II)",
                      loc="left", fontsize=10.5, color=TEXT)
    axes[0].set_xlabel("Energy per transform (pJ)", color=TEXT)
    tick_cycles = json.loads((glslib.RESULTS / "power_record.json").read_text())["duty_tick_cycles"]
    stacked_bars(axes[1], configs, duty_mw,
                 [f"{float(r['est_total_uw']) / 1000:.2f} mW\n(data switching {1000 * p['data']:.2f} uW)"
                  for r, p in zip(duty, duty_mw)], [c.name for c in configs])
    axes[1].set_title(f"Average power, robot duty cycle: 1 forward + 1 inverse\n"
                      f"transform per {tick_cycles:,} cycles (100 us control tick), idle otherwise",
                      loc="left", fontsize=10.5, color=TEXT)
    axes[1].set_xlabel("Average power (mW)", color=TEXT)
    legend = [Patch(facecolor=TEXT_MUTED, edgecolor=SURFACE, label=LABELS["data"]),
              Patch(facecolor=tint(TEXT_MUTED), edgecolor=SURFACE, label=LABELS["clocking"]),
              Patch(facecolor=SURFACE, edgecolor=TEXT_MUTED, hatch=LEAKAGE_HATCH, label=LABELS["leakage"])]
    fig.legend(handles=legend, loc="lower right", ncol=3, frameon=False, fontsize=10,
               labelcolor=TEXT, bbox_to_anchor=(0.99, 0.0))
    fig.suptitle(f"park_core gate-level power at the common clock ({period_ns:.3f} ns): ESTIMATES from "
                 "simulated switching activity (SAIF) with DC report_power plus the clock net,\n"
                 "SAED32 RVT ss0p95v125c, pre-layout wire-load parasitics, ideal clock (no clock-tree buffers)",
                 x=0.01, ha="left", fontsize=11, color=TEXT)
    fig.tight_layout(rect=(0, 0.06, 1, 1))
    out = glslib.RESULTS / "energy_power.png"
    fig.savefig(out, dpi=150, metadata=PNG_METADATA)
    plt.close(fig)
    print(f"wrote {glslib.relative(out)}")


if __name__ == "__main__":
    main()
