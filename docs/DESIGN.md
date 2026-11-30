# Design contract

This file is the single source of truth for the numeric formats, pipeline
boundaries, handshake, testbench protocol, Python API and repository layout.
RTL, integer models, tests, experiments, synthesis scripts and the robot loop
are all written against it. `SPEC.md` is the assignment brief; where this file
is more specific, this file decides. If something here turns out to be wrong,
fix this file in the same commit as the code.

## 1. Tools

| Purpose | Tool | Notes |
|---|---|---|
| RTL simulation | Synopsys VCS (`vcs -full64 -sverilog`) | primary simulator; replaces the Verilator/Icarus + cocotb stack suggested in the brief |
| Cross-check simulation | Cadence Xcelium (`xrun -64bit -sv`) | optional second simulator for the regression |
| Synthesis and timing | Synopsys Design Compiler (`dc_shell`, `compile_ultra`) | replaces Yosys |
| Cell library | SAED 32/28 nm EDK, `stdcell_rvt`, NLDM `.db` | one common ASIC library for every design |
| Models, harness, plots | Python 3.12, NumPy, SciPy, Matplotlib, imageio-ffmpeg, pytest | `.venv`, pinned in `requirements.txt` |

`source env.sh` puts the tools and `.venv` on `PATH` and sets
`PYTHONPATH=model:sim:.`. Scripts must take tool locations from the environment
(`VCS_HOME`, `SYN_HOME`, `SAED32_ROOT`, ...), never from hard-coded site paths,
and must never write license-server names into committed files.

## 2. Mathematics

`c = cos(theta_e)`, `s = sin(theta_e)`.

| `mode` | inputs `(x, y)` | `u` | `v` |
|---|---|---|---|
| 0 forward | `(i_alpha, i_beta)` | `i_d = x c + y s` | `i_q = -x s + y c` |
| 1 inverse | `(v_d, v_q)` | `v_alpha = x c - y s` | `v_beta = x s + y c` |

## 3. Numeric formats (fixed, in `rtl/park_pkg.sv` and `model/parkfx/fixed.py`)

| Name | Value | Meaning |
|---|---|---|
| `A` | 16 | phase width; code `k` is `2*pi*k/65536` rad, wraps |
| `W`, `F` | 16, 14 | data word: signed Q2.14, value = code / 16384, range [-2, 2 - 2^-14] |
| `CW`, `CF` | 18, 16 | coefficient: signed Q2.16, +1.0 = 65536 exactly |
| `PW` | 34 | full-width signed product `W + CW` bits, scale 2^-30 |
| `SW` | 35 | sum/difference of two products, one extra carry bit, scale 2^-30 |
| `XW`, `XF` | 24, 22 | CORDIC internal x/y: signed Q2.22 |
| `ZW` | 24 | CORDIC residual phase, signed, full turn = 2^24 units |
| `NMAX` | 24 | largest supported CORDIC iteration count |

### 3.1 Rounding and saturation (one definition, used everywhere)

Round to nearest, ties away from zero, dropping `sh >= 1` fractional bits of a
signed integer `v`:

```
rha(v, sh) = floor( (v + 2^(sh-1) - (v < 0 ? 1 : 0)) / 2^sh )
```

In RTL: add the bias in a word one bit wider than `v`, then arithmetic shift
right by `sh`. `sat(v, n)` clamps to `[-2^(n-1), 2^(n-1) - 1]`.

Every sign change is done on a value that has first been sign-extended by one
bit. No input is ever negated directly: the forward-mode `-x s` term is formed by
subtracting the full-width product.

### 3.2 Common vector datapath (`park_datapath`, 2 register stages)

Inputs (registered by the trig engine): `x, y` (Q2.14), `cos, sin` (Q2.16), `mode`, `valid`.

- **Stage D1** registers four full-width products (34 bit):
  `p_xc = x*cos`, `p_ys = y*sin`, `p_xs = x*sin`, `p_yc = y*cos`, plus `mode`, `valid`.
- **Stage D2** forms the 35-bit sums from sign-extended products

  | mode | `su` | `sv` |
  |---|---|---|
  | 0 | `p_xc + p_ys` | `p_yc - p_xs` |
  | 1 | `p_xc - p_ys` | `p_xs + p_yc` |

  then `u = sat(rha(su, 16), 16)`, `v = sat(rha(sv, 16), 16)`, and registers
  `u`, `v`, `out_valid`. Rounding happens exactly once, after the sum.

The integer oracle also returns `sat_u`, `sat_v` flags (clamp happened). They are
verification-only; the RTL has no saturation pin.

### 3.3 Generated constants (`scripts/gen_constants.py`)

All from float64 `math.sin` / `math.atan` / `math.sqrt`, rounded with `rha`
semantics on the exact real value (the script asserts that no value lies within
1e-6 LSB of a rounding tie, so the output is platform independent).

- `SIN_ROM[M][k] = round(sin(pi*k / 2^(M+1)) * 2^16)`, `k = 0 .. 2^M` inclusive
  (`2^M + 1` entries, 17-bit unsigned, `SIN_ROM[M][2^M] = 65536`). `M = LUT_BITS`.
- `ATAN[i] = round(atan(2^-i) / (2*pi) * 2^24)`, `i = 0 .. NMAX-1` (`ATAN[0] = 2^21`).
- `K_N = prod_{i=0}^{N-1} sqrt(1 + 2^-2i)`; `X0[N] = round(2^22 / K_N)`, `N = 1 .. NMAX`.

Outputs: `rtl/gen/park_const_pkg.sv` (package `park_const_pkg` with the
case-statement functions `cordic_atan(i)` for `ATAN[i]`, `cordic_x0(n)` for
`X0[n]`, and one ROM `function automatic logic [16:0] sin_rom_m<M>(input logic
[M:0] k)` per supported `M` in {6, 7, 8, 9, 10}), and
`params/constants.json` (same numbers for the Python side; the Python model
computes its own tables and a test asserts they equal the JSON and therefore
the RTL). The generated files are committed; `make gen` must reproduce them
byte for byte.

### 3.4 LUT engine (`trig_lut`, 2 register stages)

`M = LUT_BITS`. Truncate the phase to the full-circle grid of `2^(M+2)` points
before quadrant reconstruction:

```
g = theta[15 : 14-M]          (M+2 bits, low 14-M bits dropped)
q = g[M+1 : M]                quadrant
i = g[M-1 : 0]                index inside the quadrant
a = SIN_ROM[i]                sin(phi)
b = SIN_ROM[2^M - i]          cos(phi)     both addresses read in the same cycle
```

- **Stage L1** registers `a`, `b` (two ROM copies, one address each), `q`, `x`, `y`, `mode`, `valid`.
- **Stage L2** registers the signed coefficients

  | q | cos | sin |
  |---|---|---|
  | 0 | +b | +a |
  | 1 | -a | +b |
  | 2 | -b | -a |
  | 3 | +a | -b |

  (zero-extend 17-bit ROM data to 18-bit signed, then negate), plus aligned `x`, `y`, `mode`, `valid`.

Axes are exact: `i = 0` reads `SIN_ROM[0] = 0` and `SIN_ROM[2^M] = 65536`.

### 3.5 CORDIC engines (`trig_cordic_folded`, `trig_cordic_pipe`)

Shared combinational pieces (same source for both schedules, in
`rtl/cordic_common.sv` or the package): pre-rotation, one micro-rotation, post-rotation.

```
pre:   q  = theta[15:14]
       z0 = { 2'b00, theta[13:0], 8'b0 }      signed 24 bit, in [0, 2^22)
       x0 = X0[N_ITER],  y0 = 0
step i (i = 0 .. N_ITER-1), all 24-bit two's complement:
       d  = (z >= 0) ? +1 : -1
       x' = x - d*(y >>> i)
       y' = y + d*(x >>> i)
       z' = z - d*ATAN[i]
post:  xr = rha(x_N, 6), yr = rha(y_N, 6)     18-bit signed Q2.16 (round before any sign change)
       q=0: cos=+xr sin=+yr   q=1: cos=-yr sin=+xr
       q=2: cos=-xr sin=-yr   q=3: cos=+yr sin=-xr
```

`>>>` is an arithmetic right shift (floor). There is no special case for the
axes: `theta = 0` runs the same recurrence, so CORDIC axis results are
approximate (bounded by the residual angle) while LUT axis results are exact.
Negation uses a 19-bit intermediate. The integer model asserts that no
intermediate overflows 24 bits and that coefficients fit 18 bits.

**Folded** (`trig_cordic_folded`): one `step` instance, registers `x, y, z`,
iteration counter `cnt`, `busy`, `done`, and one held copy of `q, mode, x_in, y_in`.

| edge | action |
|---|---|
| `E` (accept) | load `x<=x0, y<=0, z<=z0, cnt<=0, busy<=1`, latch `q, mode, x_in, y_in` |
| `E+1 .. E+N` | micro-rotation `cnt`; `cnt<=cnt+1`; at the last one `busy<=0, done<=1` |
| `E+N+1` | coefficient register holds `post(x, y, q)` with `valid = done` (the data registers load on every edge; only `valid` is gated); `done<=0`; a new input may be accepted at this same edge |

`in_ready = ~busy`. Trig latency `N+2`, initiation interval `N+1` (one load cycle + `N` iterations).

**Pipelined** (`trig_cordic_pipe`): stage `P0` registers `pre` (accept edge),
stages `P1 .. PN` register micro-rotations `0 .. N-1`, stage `P(N+1)` registers
`post`. Every stage carries `valid` and the aligned `q, mode, x_in, y_in`
(`q` is dropped after `post`). `in_ready = 1`. Trig latency `N+2`, II = 1.
Two registers a literal reading would add are left out because they carry no
information: `P0` stores only `z0` (the start vector `(X0[N], 0)` is a
constant applied at micro-rotation 0), and `PN` stores no `z` (`post` does not
read it). That is 72 flip-flops fewer than `x, y, z` in every stage.

Both schedules use the same constants, widths and recurrence, so their outputs
are bit-identical at equal `N_ITER` and their latencies are equal.

### 3.6 Expected cycle numbers

| ARCH | value | trig stages | core latency | II | `in_ready` |
|---|---|---|---|---|---|
| LUT | 0 | 2 | 4 | 1 | constant 1 |
| folded CORDIC | 1 | N+2 | N+4 | N+1 | `~busy` |
| pipelined CORDIC | 2 | N+2 | N+4 | 1 | constant 1 |

These are design intent. The experiments measure them from RTL simulation logs.

## 4. Top level

```systemverilog
module park_core #(
    parameter int ARCH     = 0,   // 0 LUT, 1 folded CORDIC, 2 pipelined CORDIC
    parameter int LUT_BITS = 8,   // log2 of quarter-wave intervals (ARCH 0)
    parameter int N_ITER   = 14   // CORDIC micro-rotations (ARCH 1, 2)
) (
    input  logic               clk,
    input  logic               rst,       // active-high, synchronous
    input  logic               in_valid,
    output logic               in_ready,
    input  logic               mode,      // 0 forward, 1 inverse
    input  logic [15:0]        theta,
    input  logic signed [15:0] x,
    input  logic signed [15:0] y,
    output logic               out_valid,
    output logic signed [15:0] u,
    output logic signed [15:0] v
);
```

Only the selected engine is generated (`generate if`). Hierarchy and instance
names (synthesis reports area per instance, so keep them):

```
park_core
 ├─ g_lut.u_trig   : trig_lut            (contains u_rom_a, u_rom_b : sin_rom)
 ├─ g_fold.u_trig  : trig_cordic_folded
 ├─ g_pipe.u_trig  : trig_cordic_pipe
 └─ u_dp           : park_datapath
```

Every engine has the same boundary: `clk, rst, in_valid, in_ready, mode, theta,
x, y` in; registered `out_valid, cos[17:0], sin[17:0], mode, x, y` out.

### 4.1 Handshake and edge convention

- Everything is sampled on the rising edge of `clk`. A value "at edge k" is the
  value the pin holds just before edge k (what a flip-flop clocked at k captures).
- **Input transfer** at edge k iff `in_valid && in_ready && !rst` at edge k.
- **Output transfer** at edge k iff `out_valid && !rst` at edge k. The sink always accepts.
- **Reset** at edge k (`rst` high): nothing is accepted, every valid/busy flag is
  cleared, all work in flight is discarded, and a result sampled at a reset edge
  is not delivered. `out_valid` is low from just after the reset edge until a
  transaction accepted after reset completes. Data registers need no reset.
- `in_ready` must not depend combinationally on `in_valid`.
- Latency = output transfer edge - input transfer edge. II = distance between
  consecutive input transfer edges when a request is offered on every cycle.

Timing example (LUT, latency 4): input transferred at edge 0, engine registers
load at edges 0 and 1, products at edge 2, `u/v/out_valid` at edge 3, so
`out_valid` is sampled high at edge 4.

```
edge        0    1    2    3    4    5
in_valid    1    0    0    0    0    0
in_ready    1    1    1    1    1    1
out_valid   0    0    0    0    1    0
            ^ input transfer        ^ output transfer   latency = 4
```

## 5. Testbench (`tb/tb_park_core.sv`) command protocol

One testbench serves batch files and persistent closed-loop runs. It reads
whitespace-separated commands from `+cmd=<path>` and writes one event per line to
`+rsp=<path>`, flushing after every line. Either path may be a regular file or a
named pipe. `+vcd=<path>` dumps a VCD. The DUT configuration is fixed at compile
time (`+define+ARCH=.. +define+LUT_BITS=.. +define+N_ITER=..`; `+define+GLS`
instantiates a parameterless synthesized `park_core`).

The testbench drives DUT inputs with nonblocking assignments on `posedge clk` and
samples DUT outputs in the same `posedge clk` process region, i.e. it sees
exactly what the DUT flops see. `cycle` counts rising edges from 0.

Commands:

| Command | Meaning |
|---|---|
| `T mode theta x y gap` | hold `in_valid` low for `gap` edges, then offer the transaction and hold it stable until accepted. Consecutive `T ... 0` commands offer a request on every available cycle. The gap counts from the edge that ended the previous command (for a `T`, its acceptance), so on the folded engine a gap shorter than its II only shortens the wait for `in_ready` and leaves no idle cycle at the core. |
| `R n` | assert `rst` for `n >= 1` edges with `in_valid` low |
| `X mode theta x y n` | assert `rst` **and** `in_valid` together for `n` edges (must not be accepted) |
| `I n` | idle `n` edges |
| `D` | drain: idle until no accepted transaction is outstanding (or a timeout), then emit `D` |
| `Q` | finish |

Events:

| Event | Meaning |
|---|---|
| `A cycle seq mode theta x y` | input transfer at edge `cycle`; `seq` counts accepted transactions from 0 |
| `O cycle u v` | output transfer at edge `cycle` (signed decimal codes) |
| `Z cycle` | `rst` sampled high at edge `cycle` |
| `D cycle` | drain complete |
| `E text` | testbench error (timeout, protocol violation) |

Integers are decimal; `x y u v` are signed. `D cycle` is the last edge
simulated, which is the edge of the final output when the drain had work to
wait for. `+timeout=<edges>` (default 1000) bounds both the wait for an
acceptance in `T` and the drain; when it runs out the testbench reports `E` and
continues. A malformed command reports `E` and ends the run, as do `Q` and the
end of the command stream.

A client on named pipes must hold both pipes open before it starts the
simulator: VCS opens `+cmd` first, Xcelium opens `+rsp` first, and either open
blocks until the other side is there.

## 6. Python packages

`model/parkfx/` (pure Python + NumPy, no simulator needed):

| Module | Contents |
|---|---|
| `fixed.py` | format constants, `rha`, `sat`, `quantize(value, frac_bits, width)`, `decode` |
| `constants.py` | `sin_rom(lut_bits)`, `atan_table(nmax)`, `cordic_gain(n)`, `cordic_x0(n)` |
| `config.py` | `Config(arch, lut_bits=8, n_iter=14)`, names `lut256`, `fold14`, `pipe14`, ..., `Config.from_name`, `.name`, `.latency`, `.ii`, `.defines` |
| `engines.py` | scalar integer `trig_lut`, `trig_cordic`; vectorised NumPy equivalents |
| `datapath.py` | scalar `park_dp(mode, x, y, c, s) -> (u, v, sat_u, sat_v)`; vectorised equivalent |
| `core.py` | `park_int(cfg, mode, theta, x, y)`, `park_int_vec(...)` integer oracles |
| `float_oracle.py` | `park_float(mode, theta, x, y)`: float64 rotation of the exactly decoded input codes, no rounding, no saturation. Shares no code with the integer model. |

`sim/` (needs a simulator):

| Module | Contents |
|---|---|
| `rtlsim.py` | `build(cfg, sim="vcs", gls_netlist=None, force=False)`, `run_batch(cfg, commands, sim, vcd, ...) -> events`, `run_stream(cfg, mode, theta, x, y, gap=0, sim) -> Stream(accept_cycle, output_cycle, u, v)` (NumPy fast path), `class RtlSession` (persistent process over named pipes: `transact(mode, theta, x, y) -> TransactionResult(u, v, accept_cycle, output_cycle, seq)`, `reset(n)`, `idle(n)`, `close()`, `events`), `simulator_version(sim)` |
| `scoreboard.py` | `check_events(cfg, events)` replays an event log against the integer oracle in accepted order: mismatches, losses, duplicates, stale post-reset results (an output within `cfg.latency` edges after a reset edge), per-transaction latency, accept intervals; `check_stream(cfg, mode, theta, x, y, stream)` checks a `run_stream` result. Both return a `Report` with `.ok` and `.assert_ok()` |

Build products go to `build/<sim>/<config>/` (git-ignored).

## 7. Configurations (`params/manifest.json`)

| Name | ARCH | precision | role |
|---|---|---|---|
| `lut64`, `lut256`, `lut1024` | 0 | `LUT_BITS` 6, 8, 10 | required sweep; `lut256` is the default |
| `fold10`, `fold14`, `fold16` | 1 | `N_ITER` 10, 14, 16 | required sweep; `fold14` is the default |
| `pipe10`, `pipe14`, `pipe16` | 2 | `N_ITER` 10, 14, 16 | required sweep; `pipe14` is the default |
| `lut128`, `lut512`, `fold6/8/12`, `pipe6/8/12` | | | extension rows that locate the 0.01 p.u. pass/fail boundary |

Accuracy target: peak absolute component error <= 0.01 p.u. against float64 on
vectors of norm <= 1.

## 8. Repository layout and results

```
rtl/            park_pkg.sv park_core.sv park_datapath.sv trig_lut.sv sin_rom.sv
                cordic_common.sv trig_cordic_folded.sv trig_cordic_pipe.sv gen/park_const_pkg.sv
rtl/files.f     compile order
scripts/        gen_constants.py and small utilities
model/parkfx/   numeric models          sim/   simulator harness
tb/             tb_park_core.sv         tests/ pytest regressions
experiments/    accuracy, cycle behaviour, waveform, workload scripts
syn/            Design Compiler scripts and report parsers
robot/          plant, controllers, RTL-in-the-loop run, renderer
params/         manifest.json, constants.json
results/        tests/ accuracy/ cycle/ synth/ robot/   committed measurements (CSV, logs, figures)
report/         REPORT.md and its figures
```

Every number in the report comes from a file under `results/`. Measured values,
estimates and targets are kept in separate columns or files and labelled.

`make test` runs every test under `tests/` with VCS (`pytest --sim=vcs
--record=results/tests`); `make test SIM=xrun` runs the cross-simulator subset
(tests marked `cross_sim`, on the default configurations) under Xcelium. Each
writes to `results/tests/`: `summary_<sim>.json` and `.csv` (per configuration:
transactions, mismatches, losses, duplicates, stale results, flushed requests,
latency and II observed against the contract values, seeds), `versions_<sim>.json`
(simulator, compiler, Python and package versions, the exact compile and run
commands, parameter sets, seeds and source hashes) and `pytest_<sim>.log`.

## 9. Extensions beyond the brief

The brief fixes three designs (sections 3.4, 3.5) that all feed the common
multiplier datapath. Synthesis of those three shows that the datapath's four
16 x 18 multipliers set both the clock period and most of the area
(`results/synth/`). The two extensions below explore what that finding
suggests. They are additions: with `UNROLL = 1` and `ARCH` 0..2 the core is
bit- and cycle-identical to the baseline, and every baseline result stays valid.
Five baseline files change in text (`cordic_common.sv`, `trig_cordic_folded.sv`,
`trig_cordic_pipe.sv`, `park_core.sv`, `files.f`), so their hashes no longer
match `results/synth/rtl_sources.csv`, which records the RTL before this
section, and Design Compiler names the engines `..._UNROLL1`. Their hardware
does not change: Formality proves the RTL equivalent to that earlier RTL for
every baseline row of the manifest and for `N_ITER` 1, 2 and 24, and
re-synthesis of lut256, fold14 and pipe14 at 1.9 ns gives the recorded area,
cells, flip-flops, slack and cell list.

### 9.1 `UNROLL`: micro-rotations per clock (ARCH 1, 2, 3, 4)

New top-level parameter `UNROLL` (`parameter int UNROLL = 1`, declared after
`N_ITER`; range `1 .. N_ITER`, checked at elaboration like the others; ignored
by ARCH 0): the number of consecutive micro-rotations evaluated combinationally
in one clock period. `C = ceil(N_ITER / UNROLL)` is the number of rotation cycles.

- **Folded** (unfolding the iteration by `UNROLL`): the engine holds `UNROLL`
  chained copies of `step`. In rotation cycle `c = 0 .. C-1` copy `j` applies
  micro-rotation `i = c*UNROLL + j`; copies with `i >= N_ITER` pass their input
  through unchanged (only possible in the last cycle). The counter counts
  rotation cycles. Copy `j` only ever sees the shift amounts
  `{j, j+UNROLL, j+2*UNROLL, ...}`; a table on the counter
  (`cordic_unrolled_index`) gives its index, so its `ATAN` multiplexer has
  only those entries, but its two shifters (x and y) are still full barrel
  shifters on the index, and the table sits in front of them.
- **Pipelined** (coarser pipelining): one register stage after every `UNROLL`
  micro-rotations. Stage `Pk`, `k = 1 .. C`, registers the state after
  micro-rotations `(k-1)*UNROLL .. min(k*UNROLL, N_ITER) - 1`.

The recurrence, constants, widths and order of the micro-rotations do not
change, so **outputs are bit-identical for every `UNROLL`**; only the schedule
changes. `UNROLL = N_ITER` gives a single-cycle rotation.

### 9.2 Rotator cores: direct vector rotation without multipliers (ARCH 3, 4)

The Park transform is a plane rotation: inverse mode is `R(+theta)`, forward
mode is `R(-theta)`, with `R(phi) = [[cos phi, -sin phi], [sin phi, cos phi]]`.
A rotation-mode CORDIC can therefore rotate the input vector itself instead of
rotating a unit vector to produce `cos`/`sin` for four multipliers. ARCH 3
(`park_rot_folded`, name `rfold`) and ARCH 4 (`park_rot_pipe`, name `rpipe`)
do that. They contain **no `park_datapath` and no general multiplier**; the
CORDIC gain is removed by multiplying both inputs by the constant `X0[N_ITER]`
(a constant multiplication, which synthesis implements as shifts and adds).

Formats: rotation word `RW = 25`, `RF = 22` (signed Q3.22: the rotated vector
can reach norm `2*sqrt(2)`); residual phase `ZW = 24` as before.

```
pre:   phi = mode ? theta : (-theta mod 2^16)        forward rotates by -theta
       q   = phi[15:14]
       z0  = { 2'b00, phi[13:0], 8'b0 }              signed 24 bit, in [0, 2^22)
       xs  = rha(x * X0[N_ITER], 14)                 Q2.14 * Q2.22 -> Q3.22, |xs| <= 2 X0[N_ITER] < 1.42 * 2^22
       ys  = rha(y * X0[N_ITER], 14)
       q=0: (x0, y0) = ( xs,  ys)      q=1: (x0, y0) = (-ys,  xs)
       q=2: (x0, y0) = (-xs, -ys)      q=3: (x0, y0) = ( ys, -xs)      negation in 25 bits
step i (i = 0 .. N_ITER-1), x and y 25-bit, z 24-bit two's complement:
       d  = (z >= 0) ? +1 : -1
       x' = x - d*(y >>> i)
       y' = y + d*(x >>> i)
       z' = z - d*ATAN[i]
post:  u = sat(rha(x_N, 8), 16),  v = sat(rha(y_N, 8), 16)
```

The step is the recurrence of section 3.5 on a wider word; `ATAN`, `X0` and the
`UNROLL` rule of 9.1 are shared. The code is not: a SystemVerilog function
cannot take the word width as a parameter in a form Design Compiler reads, so
`rot_common::rot_step` is a copy of `cordic_common::cordic_step`, and the
folded control and chain and the pipeline stage loop of the rotators are
copies of those of `trig_cordic_folded` and `trig_cordic_pipe`. Each copy
names its counterpart; a change to one belongs in both. In the RTL each of
`x'`, `y'`, `z'` is one adder whose second operand is inverted, with a
carry-in of 1, where `d` asks for a subtraction (no separate subtractor and
multiplexer).

The products `x * X0` are full width (40 bit)
and rounded once; rounding once more at the output is unavoidable because the
rotation itself runs at 22 fractional bits. `X0 > 0`, so a product is negative
exactly when its input is: the RTL takes the `(v < 0)` term of `rha` from `x`
(`y`) instead of from the finished product. The bits are the same, and the
rounding bias can then join the constant multiplier's adder tree, which
shortens the input-to-`R0` path that limits the rotator's clock. There is no
special case for the axes. The integer model asserts that no intermediate
leaves 25 bits (x, y) or 24 bits (z). Saturation behaves like the baseline: the
rounded result is clamped to the 16-bit word.

The pre stage (constant multiplication, rounding, quarter turn) lies between
the input pins and `R0`, while the engines of ARCH 0..2 register their inputs
almost directly. Under the I/O constraint of the synthesis flow (input delay
0.2 x period) that input-to-`R0` path, rather than a rotation stage, can set a
rotator's clock. Synthesis therefore reports the register-to-register and the
input-to-register timing of ARCH 3, 4 separately, and a rotator's clock is
compared with ARCH 0..2 only with that split. Registering the raw inputs in
`R0` and scaling them on the way to `R1` would leave the clock to the core's
own stages for one more cycle of latency (`C + 3`); it is not built.

Rotator results are **not** bit-identical to ARCH 0..2 (different arithmetic);
they have their own integer oracle and are judged by the same float64 oracle
and the same 0.01 p.u. target. `rfold` and `rpipe` are bit-identical to each
other at equal `N_ITER`, for every `UNROLL`.

**Folded rotator** (`C = ceil(N_ITER / UNROLL)`):

| edge | action |
|---|---|
| `E` (accept) | load `x<=x0, y<=y0, z<=z0`, `cnt<=0`, `busy<=1` |
| `E+1 .. E+C` | rotation cycle `cnt`; at the last one `busy<=0, done<=1` |
| `E+C+1` | output register loads `post(x, y)` with `out_valid = done`; a new input may be accepted at this same edge |

**Pipelined rotator**: stage `R0` registers `pre` (accept edge), stages
`R1 .. RC` register the rotation cycles (the last one drops `z`), stage
`R(C+1)` registers `post`. Every stage carries `valid`; no other alignment
registers exist, because `x` and `y` are the data being rotated.

Both rotators mark `rst` for Design Compiler
(`// synopsys sync_set_reset "rst"`), which keeps the reset next to each
flip-flop. Without it, Design Compiler built the reset of the cycle counter of
`rfold14` as a multiplexer selected by the counter bit itself, both data
inputs 0 under reset: the silicon resets, but the SAED32 multiplexer model
keeps an X select at X, so a gate-level simulation from X never left X.

Hierarchy: `g_rfold.u_rot : park_rot_folded`, `g_rpipe.u_rot : park_rot_pipe`
(shared combinational functions in `rtl/rot_common.sv`). The rotator drives
`in_ready`, `out_valid`, `u`, `v` directly. `park_core` still instantiates
`u_dp` for every `ARCH`: an instance can only be made conditional inside a
generate block, which renames it (`g_<name>.u_dp`), and the instance path
`u_dp` of section 4 is what the synthesis reports attribute area and timing to
and what the waveform check of the regression looks for. For ARCH 3 and 4 its
inputs are constant (`valid = 0`) and its outputs are left open, so it idles in
simulation and synthesis removes every cell of it.

### 9.3 Cycle numbers with the extensions (`C = ceil(N_ITER / UNROLL)`)

| ARCH | name | core latency | II | `in_ready` |
|---|---|---|---|---|
| 0 | `lut<intervals>` | 4 | 1 | constant 1 |
| 1 | `fold<N>[u<UNROLL>]` | C + 4 | C + 1 | `~busy` |
| 2 | `pipe<N>[u<UNROLL>]` | C + 4 | 1 | constant 1 |
| 3 | `rfold<N>[u<UNROLL>]` | C + 2 | C + 1 | `~busy` |
| 4 | `rpipe<N>[u<UNROLL>]` | C + 2 | 1 | constant 1 |

The `u<UNROLL>` suffix is omitted when `UNROLL = 1`, so every baseline name is
unchanged. `Config(arch, lut_bits=8, n_iter=14, unroll=1)` with `arch` in
`lut, fold, pipe, rfold, rpipe`; `Config.defines` adds `UNROLL`; the testbench
takes `+define+UNROLL=..`. `parkfx.core.park_int` dispatches on the
architecture and returns `(u, v, sat_u, sat_v)` for all five.

`Config` rejects `unroll != 1` for `lut` and also gives `rotation_cycles`
(`C`, 0 for the LUT), `family` (`lut`, `cordic` or `rotator`: configurations
of one family with equal `precision`, i.e. `LUT_BITS` or `N_ITER`, compute
bit-identical results), `has_datapath` and `folded`. The rotator oracle is
`model/parkfx/rotator.py`: `rot_pre`, `rot_step`, `rot_post` follow the stages
of 9.2 and check its widths, `park_rot` chains them, and `*_vec` are the NumPy
twins.

### 9.4 Extension configurations (`params/manifest.json`, role `arch-extension`)

| Study | Configurations |
|---|---|
| Unrolling at N = 14 | `fold14u2/u4/u7/u14`, `pipe14u2/u4/u7/u14`, `rfold14u2/u4/u7/u14`, `rpipe14u2/u4/u7/u14` |
| Rotator precision | `rfold8/10/12/14/16`, `rpipe8/10/12/14/16` |

`rfold14` and `rpipe14` are the rotator counterparts of the baseline defaults.

### 9.5 Regression of the extensions

`make test` runs every test of section 8 on the configurations of 9.4 as on
the baseline rows, against `park_int` and the 9.3 table. `rfold14` and
`rpipe14` join the defaults wherever those get more: 10,000 random requests
per mode, the harness tests, and the cross-simulator subset of
`make test SIM=xrun`. That subset also holds `fold14u4`, `pipe14u4`,
`rfold14u4` and `rpipe14u4`, so Xcelium runs chained copies and the
last-cycle pass-through of every architecture `UNROLL` applies to. The
regression simulates 54 of the 1,200 legal configurations of ARCH 1..4
(`N_ITER` 1..24, `UNROLL` 1..`N_ITER`) with `UNROLL > 1` or ARCH 3, 4; for
the others the claims of 9.1 to 9.3 rest on the shared code and on these
samples. What only the extensions need:

- `tests/test_schedules.py`: configurations of one `family` and `precision`
  deliver identical results, transaction by transaction, on one stream of all
  65,536 phase codes plus 10,000 random requests. Besides the 9.4 rows it
  simulates corners outside the manifest for all four architectures:
  `N_ITER` 1 and 24, `UNROLL = N_ITER`, and `UNROLL` not dividing `N_ITER`
  (10/3, 24/5, 24/23). The corners also run the protocol batch of
  `tests/test_protocol.py` (a reset at every offset, `rst` with `in_valid`,
  bubbles). The summary lists them after the manifest rows with the role
  `corner`, and its CSV has an `UNROLL` column.
- `tests/test_rotator.py`: exact rounding ties of both signs at the rotator's
  two rounding points (for the gain product, ties whose direction reaches the
  output), and the instance path of 9.2 with `u_dp` idle.
