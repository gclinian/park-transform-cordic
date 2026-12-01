#!/usr/bin/env python3
"""Draw the architecture and timing diagrams of park_core and write their index.

    python docs/figures/make_figures.py            # (re)write every SVG, PNG, CSV and README.md
    python docs/figures/make_figures.py --check    # exit 1 if a committed file is stale

Figures (designed structure from docs/DESIGN.md sections 3, 4 and 9 and the RTL):
    architectures_overview  the five architectures at block level, with measured area
                            and clock where results/synth and results/pnr describe this RTL
    architectures_area      their cell area by part, and the area trade-offs at every clock
                            constraint at which all five close timing (results/synth)
    park_datapath           common vector datapath, stages D1 and D2
    lut_core                quarter-wave LUT engine (L1, L2) + datapath
    cordic_folded_core      word-serial CORDIC: one shared micro-rotation, coefficient hold
    cordic_pipe_core        unrolled CORDIC: stages P0 .. P(N+1), II 1
    rot_folded_core         folded rotator (ARCH 3): pre with the gain constant, one shared step
    rot_pipe_core           pipelined rotator (ARCH 4): R0 .. R(N+1), II 1
    cordic_unroll           UNROLL = 2 against 1: chained step copies, a register every U steps
    timing_comparison       designed accept/output edges of the five defaults and fold14u2

Besides the figures the script writes, all generated from the same run:
    figures.csv             the index of the figures (README table)
    register_bits.csv       declared register bits per configuration (fig_stages.register_bits)
    overview_inputs.csv     every file the overview read, its SHA-256 and the RTL it describes
    overview_values.csv     every measured or derived number the overview draws
    area_constraints.csv    the areas and area comparisons at every constraint (architectures_area)
    README.md               generated from the CSV files above

Word widths come from parkfx.fixed and latencies / initiation intervals from
parkfx.config, the same definitions the integer oracles and experiments use.
The stage names and load edges printed on the figures come from
fig_stages.stage_plan(), which is checked against Config.latency and
Config.ii on every run.  Every figure must also pass layout_check before it
is saved.  The drawings are in fig_cores.py, fig_rotators.py, fig_unroll.py,
fig_timing.py, fig_overview.py and fig_area.py, the drawing primitives in schematic.py,
the reading of other tracks' results in fig_measured.py and the README text
in fig_readme.py.

Output is deterministic: a fixed SVG hash salt, text converted to paths and
no date or software metadata, so the SVGs are byte-identical from run to run.
--check compares the SVG, CSV and README files byte for byte and every PNG
pixel by pixel (decoded, so a different zlib does not matter), and also fails
on a committed figure file that the generator no longer writes.  The pixels
depend on the rasteriser: Matplotlib's wheels bundle their own FreeType, so
the version pinned in requirements.txt reproduces them; another build makes
every PNG differ while the SVGs match, and --check says so.
"""
from __future__ import annotations

import argparse
import csv
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "model"))
sys.path.insert(0, str(HERE))

import schematic  # noqa: E402,F401  (selects the Agg backend and the SVG settings first)
import matplotlib  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib import ft2font  # noqa: E402
from matplotlib.image import imread  # noqa: E402

from fig_area import draw_area  # noqa: E402

from fig_cores import draw_datapath, draw_folded_core, draw_lut_core, draw_pipe_core  # noqa: E402
from fig_measured import read_measured, write_records  # noqa: E402
from fig_overview import draw_overview  # noqa: E402
from fig_readme import FIGURE_FIELDS, figure_rows, register_rows, write_readme  # noqa: E402
from fig_rotators import draw_rot_folded_core, draw_rot_pipe_core  # noqa: E402
from fig_stages import REGISTER_FIELDS  # noqa: E402
from fig_timing import draw_timing  # noqa: E402
from fig_unroll import draw_unroll  # noqa: E402
from layout_check import check_layout  # noqa: E402

PNG_DPI = 200
SVG_METADATA = {"Date": None, "Creator": None, "Format": None, "Type": None}
PNG_METADATA = {"Software": None}
CHECKED_SUFFIXES = (".svg", ".png", ".csv", ".md")


@dataclass(frozen=True)
class Figure:
    name: str
    draw: Callable
    measured: bool = False      # the drawing takes fig_measured's numbers


FIGURES = (
    Figure("architectures_overview", draw_overview, measured=True),
    Figure("architectures_area", draw_area, measured=True),
    Figure("park_datapath", draw_datapath),
    Figure("lut_core", draw_lut_core),
    Figure("cordic_folded_core", draw_folded_core),
    Figure("cordic_pipe_core", draw_pipe_core),
    Figure("rot_folded_core", draw_rot_folded_core),
    Figure("rot_pipe_core", draw_rot_pipe_core),
    Figure("cordic_unroll", draw_unroll),
    Figure("timing_comparison", draw_timing),
)


def write_csv(path: Path, fields, rows: list[dict]) -> Path:
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    return path


def checked_at_both_resolutions(fig) -> list[str]:
    """Layout problems at the drawing resolution and at the PNG resolution:
    text extents depend on the rasteriser's hinting at each resolution."""
    screen = fig.get_dpi()
    problems = check_layout(fig)
    fig.set_dpi(PNG_DPI)
    problems += [f"{p} (at {PNG_DPI} dpi)" for p in check_layout(fig)]
    fig.set_dpi(screen)
    return problems


def write_all(outdir: Path, png: bool = True, root: Path = ROOT) -> list[Path]:
    """Draw, check and save every figure, then the CSV records and README.md;
    raise if a figure fails the layout check.  root is the repository whose
    results/ the overview reads (a test passes a fixture tree)."""
    outdir.mkdir(parents=True, exist_ok=True)
    measured = read_measured(root)
    written, sizes = [], {}
    for figure in FIGURES:
        fig = figure.draw(measured) if figure.measured else figure.draw()
        problems = checked_at_both_resolutions(fig)
        if problems:
            plt.close(fig)
            raise SystemExit(f"{figure.name}: {len(problems)} layout problem(s)\n  "
                             + "\n  ".join(problems))
        width, height = fig.get_size_inches()
        sizes[figure.name] = (width, height, min(t.get_fontsize() for t in fig.axes[0].texts))
        svg_path = outdir / f"{figure.name}.svg"
        fig.savefig(svg_path, format="svg", metadata=SVG_METADATA)
        written.append(svg_path)
        if png:
            png_path = outdir / f"{figure.name}.png"
            fig.savefig(png_path, format="png", dpi=PNG_DPI, metadata=PNG_METADATA)
            written.append(png_path)
        plt.close(fig)
    written += write_records(measured, outdir)
    written.append(write_csv(outdir / "figures.csv", FIGURE_FIELDS,
                             figure_rows([f.name for f in FIGURES], sizes)))
    written.append(write_csv(outdir / "register_bits.csv", ("config", "arch") + REGISTER_FIELDS,
                             register_rows()))
    written.append(write_readme(outdir, measured.notes))
    return written


def generated_names() -> set[str]:
    """Every file name write_all produces (PNG included)."""
    names = {f"{f.name}.{ext}" for f in FIGURES for ext in ("svg", "png")}
    return names | {"overview_inputs.csv", "overview_values.csv", "area_constraints.csv",
                    "figures.csv", "register_bits.csv", "README.md"}


def same_content(fresh: Path, committed: Path) -> bool:
    """Equal bytes; for a PNG, equal decoded pixels (the PNG encoder's zlib may
    compress the same pixels differently)."""
    if not committed.exists():
        return False
    if committed.read_bytes() == fresh.read_bytes():
        return True
    if fresh.suffix != ".png":
        return False
    try:
        a, b = imread(fresh), imread(committed)
    except (OSError, ValueError, SyntaxError):
        return False
    return a.shape == b.shape and bool(np.array_equal(a, b))


def check(committed_dir: Path = HERE, root: Path = ROOT) -> int:
    """Regenerate in a scratch directory and compare with the committed files;
    also report figure and CSV files in committed_dir that are no longer
    generated."""
    stale = []
    with tempfile.TemporaryDirectory() as tmp:
        for fresh in write_all(Path(tmp), png=True, root=root):
            if fresh.suffix in CHECKED_SUFFIXES and not same_content(
                    fresh, committed_dir / fresh.name):
                stale.append(fresh.name)
    orphans = sorted(p.name for p in committed_dir.iterdir()
                     if p.suffix in (".svg", ".png", ".csv") and p.name not in generated_names())
    if stale or orphans:
        if stale:
            print("stale or missing: " + ", ".join(stale), file=sys.stderr)
            pngs = {f"{f.name}.png" for f in FIGURES}
            if pngs <= set(stale) and not any(n.endswith(".svg") for n in stale):
                print(f"every PNG differs while every SVG matches: this rasteriser (Matplotlib "
                      f"{matplotlib.__version__}, FreeType {ft2font.__freetype_version__}) is "
                      "probably not the one that wrote the committed PNGs (requirements.txt pins "
                      "Matplotlib)", file=sys.stderr)
        if orphans:
            print("not generated any more: " + ", ".join(orphans), file=sys.stderr)
        return 1
    print(f"all {len(FIGURES)} figures (SVG bytes and PNG pixels), the CSV files and README.md "
          "are up to date; every figure passes the layout check")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true",
                        help="do not write; exit 1 if a committed file differs from a fresh run")
    args = parser.parse_args(argv)
    if args.check:
        return check()
    for path in write_all(HERE):
        print(path.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
