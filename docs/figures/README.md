# Architecture and timing diagrams

These figures show the designed register structure and cycle behaviour of `park_core`, taken
from `docs/DESIGN.md` sections 3-4 and checked against `rtl/`. They are not measurements;
measured latency and II come from RTL simulation, under `results/cycle/`.

| Figure (`.svg` and 200 dpi `.png`) | What it shows |
|---|---|
| `park_datapath` | Common vector datapath: four 16 x 18 -> 34-bit products in D1, mode-selected 35-bit add/subtract, one round-half-away and saturation to Q2.14 in D2 (latency 2, II 1). |
| `lut_core` | LUT core at `lut256`: phase truncation to the 2^(M+2) grid, quadrant/index split, two ROM copies with addresses `i` and `2^M - i`, L1, sign reconstruction, L2, the x/y/mode/valid alignment registers, then the datapath (latency 4, II 1). |
| `cordic_folded_core` | Folded CORDIC at `fold14`: pre-rotation, one shared micro-rotation fed back into the `rot` (x, y, z) register, the counter that selects shift and arctangent, busy/done and `in_ready = ~busy`, the held q/mode/x/y copy, post-rotation, coefficient register and a per-edge schedule (latency N+4 = 18, II N+1 = 15). |
| `cordic_pipe_core` | Pipelined CORDIC at `pipe14`: P0, the unrolled micro-rotations with constant shifts and arctangents, a register after every step, the q/mode/x/y tag and valid carried through P0 ... PN, post-rotation into P(N+1), and the register cost of that alignment compared with the folded core (latency N+4 = 18, II 1). |
| `timing_comparison` | Designed accept and output edges of `lut256`, `fold14` and `pipe14` on one edge axis (-1 ... 35) when a request is offered on every cycle: latency 4 / 18 / 18, II 1 / 15 / 1. Levels that are unknown until the reset edge are drawn grey. |

## Regenerating

From the repository root:

```
python docs/figures/make_figures.py            # rewrite all SVG and PNG files
python docs/figures/make_figures.py --check    # exit 1 if a committed SVG differs from a fresh render
```

The script needs only Matplotlib and the `parkfx` models in `model/`, which it finds from its
own path. Word widths come from `parkfx.fixed` and latency and II from `parkfx.config`. The stage
names and load edges printed on the core figures (L1, L2, rot, the coefficient register,
P0 ... P(N+1), D1, D2) are generated from one stage plan per core (`stage_plan` in
`make_figures.py`). Every run asserts that each plan has one register load per edge from the
input transfer edge E up to `Config.latency`, and that the folded `rot` register is busy for
exactly `Config.ii` edges. The folded schedule table is built from the same plan.

Every figure also passes `layout_check.py` before it is written, and the script stops with a
list of problems if one does not. The checks are: no text below 6.5 pt when the 7.0 in sheet is
scaled to a 6.5 in page width (all text is at least 7 pt on the sheet), no overlapping texts, no
line through a text, no text straddling a box outline, and no arrowhead touching a wire or
bus-width slash other than its own. Drawing primitives are in `schematic.py`.

Output is deterministic: a fixed SVG hash salt, text as paths and no date or version metadata.
`--check` compares SVGs only, because PNG rasterisation can differ between FreeType builds.

## Drawing conventions

- Grey box with a clock wedge: register. Hatched box: alignment register, which delays an
  operand or the quadrant to keep it aligned with the angle path. Black dot in the corner: the
  register is cleared by the synchronous `rst`. Data registers have no reset.
- White rounded box: combinational logic. A slash with a number: bus width in bits.
- Dashed vertical line: register stage boundary, labelled with its stage name and the edge at
  which it loads, relative to the input transfer edge E.
- The register-bit counts printed on `cordic_pipe_core` are counted from the RTL declarations
  before synthesis. Synthesized flip-flop counts are under `results/synth/`.
