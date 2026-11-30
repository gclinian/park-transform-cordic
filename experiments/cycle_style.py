"""Figure style of the cycle, waveform and workload figures.

The palette and the family-to-colour rule are the ones of the synthesis and
robot figures (``syn/plot_synth.py``, ``robot/render.py``): an architecture
family takes the categorical slot of its ARCH code, so LUT, folded CORDIC and
pipelined CORDIC are blue, orange and green everywhere, and a family added
later gets the next slot.
"""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
from matplotlib.figure import Figure  # noqa: E402

from experiments.cycle_record import relative  # noqa: E402
from parkfx.config import ARCH_CODES  # noqa: E402

INK = "#191919"
INK_SECONDARY = "#666666"
GRID = "#e7e7e7"
AXIS = "#c2c2c2"
SURFACE = "#ffffff"
NOT_VALID = "#efefef"
SERIES_SLOTS = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2",
                "#ec4647")
FAMILY_TITLE = {"lut": "quarter-wave LUT", "fold": "folded CORDIC", "pipe": "pipelined CORDIC",
                "rfold": "folded rotator", "rpipe": "pipelined rotator"}
DPI = 150


def family_color(arch: str) -> str:
    return SERIES_SLOTS[ARCH_CODES[arch] % len(SERIES_SLOTS)]


def family_title(arch: str) -> str:
    return FAMILY_TITLE.get(arch, arch)


def style_axes(ax, grid_axis: str = "both") -> None:
    ax.set_facecolor(SURFACE)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(AXIS)
    ax.tick_params(colors=INK_SECONDARY, labelcolor=INK, labelsize=9)
    if grid_axis:
        ax.grid(True, axis=grid_axis, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def save(fig: Figure, path: Path) -> None:
    """PNG without a software tag, so reruns are byte-identical across hosts."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=DPI, facecolor=SURFACE, metadata={"Software": None})
    print(f"wrote {relative(path)}")
