#!/usr/bin/env python3
"""Draw the architecture and timing diagrams of park_core.

    python docs/figures/make_figures.py            # (re)write every SVG and PNG
    python docs/figures/make_figures.py --check    # exit 1 if a committed SVG is stale

Figures (designed behaviour from docs/DESIGN.md sections 3-4 and the RTL):
    park_datapath        common vector datapath, stages D1 and D2
    lut_core             quarter-wave LUT engine (L1, L2) + datapath
    cordic_folded_core   word-serial CORDIC: one shared micro-rotation, N+1-cycle II
    cordic_pipe_core     unrolled CORDIC: stages P0 .. P(N+1), II 1
    rot_folded_core      folded rotator (ARCH 3): pre with the gain constant, one shared step
    rot_pipe_core        pipelined rotator (ARCH 4): R0 .. R(N+1), II 1
    cordic_unroll        UNROLL = 2 against 1: chained step copies, a register every U steps
    timing_comparison    designed accept/output edges of the five defaults and fold14u2

Word widths come from parkfx.fixed and latencies / initiation intervals from
parkfx.config, the same definitions the integer oracles and experiments use.
The stage names and load edges printed on the core figures come from
fig_stages.stage_plan(), which is checked against Config.latency and
Config.ii on every run.  Every figure must also pass layout_check before it
is saved.  The drawings are in fig_cores.py, fig_rotators.py, fig_unroll.py
and fig_timing.py, the drawing primitives in schematic.py.

Output is deterministic: a fixed SVG hash salt, text converted to paths and
no date or software metadata, so the SVGs are byte-identical from run to run.
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "model"))
sys.path.insert(0, str(HERE))

import schematic  # noqa: E402,F401  (selects the Agg backend and the SVG settings first)
import matplotlib.pyplot as plt  # noqa: E402

from fig_cores import draw_datapath, draw_folded_core, draw_lut_core, draw_pipe_core  # noqa: E402
from fig_rotators import draw_rot_folded_core, draw_rot_pipe_core  # noqa: E402
from fig_timing import draw_timing  # noqa: E402
from fig_unroll import draw_unroll  # noqa: E402
from layout_check import check_layout  # noqa: E402

PNG_DPI = 200
SVG_METADATA = {"Date": None, "Creator": None, "Format": None, "Type": None}
PNG_METADATA = {"Software": None}


# ==========================================================================
# Output
# ==========================================================================

FIGURES = {
    "park_datapath": draw_datapath,
    "lut_core": draw_lut_core,
    "cordic_folded_core": draw_folded_core,
    "cordic_pipe_core": draw_pipe_core,
    "rot_folded_core": draw_rot_folded_core,
    "rot_pipe_core": draw_rot_pipe_core,
    "cordic_unroll": draw_unroll,
    "timing_comparison": draw_timing,
}


def write_all(outdir: Path, png: bool = True) -> list[Path]:
    """Draw, check and save every figure; raise if one fails the layout check."""
    outdir.mkdir(parents=True, exist_ok=True)
    written = []
    for name, draw in FIGURES.items():
        fig = draw()
        problems = check_layout(fig)
        if problems:
            plt.close(fig)
            raise SystemExit(f"{name}: {len(problems)} layout problem(s)\n  "
                             + "\n  ".join(problems))
        svg_path = outdir / f"{name}.svg"
        fig.savefig(svg_path, format="svg", metadata=SVG_METADATA)
        written.append(svg_path)
        if png:
            png_path = outdir / f"{name}.png"
            fig.savefig(png_path, format="png", dpi=PNG_DPI, metadata=PNG_METADATA)
            written.append(png_path)
        plt.close(fig)
    return written


def check() -> int:
    """Regenerate the SVGs in a scratch directory and compare with the committed ones."""
    stale = []
    with tempfile.TemporaryDirectory() as tmp:
        for fresh in write_all(Path(tmp), png=False):
            committed = HERE / fresh.name
            if not committed.exists() or committed.read_bytes() != fresh.read_bytes():
                stale.append(committed.name)
    if stale:
        print("stale or missing figures: " + ", ".join(stale), file=sys.stderr)
        return 1
    print(f"all {len(FIGURES)} SVG figures are up to date and pass the layout check")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true",
                        help="do not write; exit 1 if a committed SVG differs from a fresh render")
    args = parser.parse_args(argv)
    if args.check:
        return check()
    for path in write_all(HERE):
        print(path.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
