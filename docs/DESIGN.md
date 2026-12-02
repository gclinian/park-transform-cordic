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
and must never write license-server names into committed files. `env.sh`
itself takes the site's tool tree from `CAD_ROOT`, set in the environment or
in `env.local.sh` next to it (git-ignored, one line per checkout); no
committed file names the site, which `tests/test_repository.py` checks
against this machine's host, user, home, checkout and tool roots.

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
  `u`, `v`, `out_valid`. Rounding happens exactly once, after the sum. Each sum
  is one adder: the product that `mode` subtracts is sign-extended, inverted
  and added with a carry-in of 1 (`a - b = a + ~b + 1`), so the hardware has
  no separate subtractor and multiplexer.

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
  Copy A is read only at `i < 2^M` (its address bit `M` is tied to 0), but its
  words still need 17 bits: for `M >= 9` the entries next to the endpoint
  round to `2^16` as well (`SIN_ROM[9][511]`, `SIN_ROM[10][1022..1023]`).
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
intermediate overflows 24 bits and that coefficients fit 18 bits. In the RTL
each of `x'`, `y'`, `z'` is one adder whose second operand is inverted, with a
carry-in of 1, where `d` asks for a subtraction.

`z0 >= 0`, so micro-rotation 0 always has `d = +1` and leaves `x = y = X0[N]`:
it carries no information. Synthesis finds the resulting constant registers
(stage `P1` of the pipelined engine), and the folded engine spends one of its
`N + 1` cycles on it. The contract keeps the step so that both schedules run
the plain recurrence; starting from `(X0, X0, z0 - ATAN[0])` would save that
cycle but change latency and II.

`N_ITER` up to `NMAX = 24` is accepted, but with `ZW = 24` the late arctangents
are a unit or less (`ATAN[21] = ATAN[22] = 1`, `ATAN[23] = 0`): from `N = 21`
on, further micro-rotations no longer change the peak coefficient error, which
is then set by the floor shifts and the Q2.16 rounding.

**Folded** (`trig_cordic_folded`): one `step` instance, registers `x, y, z`,
iteration counter `cnt`, `busy`, `done`, and one held copy of `q, mode, x_in, y_in`.

| edge | action |
|---|---|
| `E` (accept) | load `x<=x0, y<=0, z<=z0, cnt<=0, busy<=1`, latch `q, mode, x_in, y_in` |
| `E+1 .. E+N` | micro-rotation `cnt`; `cnt<=cnt+1`; at the last one `busy<=0, done<=1` |
| `E+N+1` | coefficient register loads `post(x, y, q)` and the held `mode, x_in, y_in`, with `valid = done`; `done<=0`; a new input may be accepted at this same edge |

`in_ready = ~busy`. Trig latency `N+2`, initiation interval `N+1` (one load cycle + `N` iterations).

The coefficient register and its aligned `mode, x, y` copies load only at
`E+N+1`, the edge at which `done` is high, and hold the result until the next
one (`HOLD_COEF = 1`, the default of `park_core`). Loaded on every edge
instead, they hand each intermediate rotation state to the four multipliers
of `park_datapath`: the gate-level analysis of fold14 at 1.9 ns, full rate,
measures 170.90 coefficient-input toggles per transform at `HOLD_COEF = 0`
against 17.94 with the hold, and estimates the datapath energy at 102.14
against 42.58 pJ per transform (Design Compiler's power analysis of the
simulated activity; `results/gls/hold.csv`, `block_energy.csv`; pipe14's
datapath takes 11.75 pJ, at an initiation interval of 1 instead of 15).
`HOLD_COEF = 0` keeps the every-edge loading, with only `valid` gated, so
both settings are measured and estimated with the same source and analysis.
The hold is the default for that energy at full rate, not for the robot
loop: at its duty (two transforms per 100 us tick) the parts the hold
changes draw 21.3 uW more (estimate, the leakage of its multiplexers), and
the hold lowers the average power only above about 370,000 transforms per
second (`results/gls/hold_rate.csv`). The setting changes no output
value and no cycle: `out_valid` marks the same edges, and the registers hold
the same values there. `tests/test_hold.py` checks both halves: in a
waveform, the register changes only on edges at which `out_valid` rises
(and, at `HOLD_COEF = 0`, also in between), and the event logs of both
settings are identical over the regression's batch and stream stimuli
(section 8).

**Pipelined** (`trig_cordic_pipe`): stage `P0` registers `pre` (accept edge),
stages `P1 .. PN` register micro-rotations `0 .. N-1`, stage `P(N+1)` registers
`post`. Every stage carries `valid` and the aligned `q, mode, x_in, y_in`
(`q` is dropped after `post`). `in_ready = 1`. Trig latency `N+2`, II = 1.
Two registers a literal reading would add are left out because they carry no
information: `P0` stores only `z0` (the start vector `(X0[N], 0)` is a
constant applied at micro-rotation 0), and `PN` stores no `z` (`post` does not
read it). That is 72 flip-flops fewer than `x, y, z` in every stage.

Both schedules use the same constants, widths and recurrence, so their outputs
are bit-identical at equal `N_ITER` and their latencies are equal. Section 9.1
generalizes both to `UNROLL` micro-rotations per clock; `UNROLL = 1` is the
schedule described here.

### 3.6 Expected cycle numbers

| ARCH | value | trig stages | core latency | II | `in_ready` |
|---|---|---|---|---|---|
| LUT | 0 | 2 | 4 | 1 | constant 1 |
| folded CORDIC | 1 | N+2 | N+4 | N+1 | `~busy` |
| pipelined CORDIC | 2 | N+2 | N+4 | 1 | constant 1 |

These are design intent. The experiments measure them from RTL simulation logs.
For `UNROLL` and the rotator cores (ARCH 3, 4) see table 9.3, which
generalizes this one (`C = N_ITER` at `UNROLL = 1`).

## 4. Top level

```systemverilog
module park_core #(
    parameter int ARCH     = 0,   // 0 LUT, 1 folded CORDIC, 2 pipelined CORDIC,
                                  // 3 folded rotator, 4 pipelined rotator (section 9.2)
    parameter int LUT_BITS = 8,   // log2 of quarter-wave intervals (ARCH 0)
    parameter int N_ITER   = 14,  // CORDIC micro-rotations (ARCH 1..4)
    parameter int UNROLL   = 1,   // micro-rotations per clock (ARCH 1..4, section 9.1)
    parameter bit HOLD_COEF = 1'b1 // ARCH 1, 3: register after the rotation loads only
                                   // with a result (sections 3.5, 9.2); 0: every edge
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
 ├─ g_rfold.u_rot  : park_rot_folded     (ARCH 3, section 9.2)
 ├─ g_rpipe.u_rot  : park_rot_pipe       (ARCH 4, section 9.2)
 └─ u_dp           : park_datapath       (every ARCH; idle for ARCH 3, 4)
```

Every engine has the same boundary: `clk, rst, in_valid, in_ready, mode, theta,
x, y` in; registered `out_valid, cos[17:0], sin[17:0], mode, x, y` out. The
rotator cores of section 9.2 have no engine: they drive `in_ready`,
`out_valid`, `u`, `v` of `park_core` directly. An unsupported parameter value
(`ARCH` outside 0..4, `LUT_BITS` outside 6..10, `N_ITER` outside 1..24,
`UNROLL` outside 1..`N_ITER`) stops elaboration. `HOLD_COEF` is not a
configuration dimension: it changes no value and no cycle, no configuration
name carries it, and only the folded cores (ARCH 1, 3) use it; ARCH 0, 2, 4
ignore it.

### 4.1 Handshake and edge convention

- Everything is sampled on the rising edge of `clk`. A value "at edge k" is the
  value the pin holds just before edge k (what a flip-flop clocked at k captures).
- **Input transfer** at edge k iff `in_valid && in_ready && !rst` at edge k.
- **Output transfer** at edge k iff `out_valid && !rst` at edge k. The sink always accepts.
- **Reset** at edge k (`rst` high): nothing is accepted, every valid/busy flag is
  cleared, all work in flight is discarded, and a result sampled at a reset edge
  is not delivered. `out_valid` is low from just after the reset edge until a
  transaction accepted after reset completes. Data registers need no reset.
  Every module with a reset marks it for Design Compiler
  (`// synopsys sync_set_reset "rst"`), which keeps the reset next to each
  flip-flop instead of folding it into the logic in front; folded into that
  logic it can leave a gate-level simulation at X under reset (`q & ~q`).
- `in_ready` must not depend combinationally on `in_valid` (the testbench
  probes this in every cycle, section 5).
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
time (`+define+ARCH=.. +define+LUT_BITS=.. +define+N_ITER=.. +define+UNROLL=..
+define+HOLD_COEF=..`, defaults 0, 8, 14, 1, 1; `+define+GLS` instantiates a
parameterless synthesized `park_core`).

The testbench drives DUT inputs with nonblocking assignments on `posedge clk` and
samples DUT outputs in the same `posedge clk` process region, i.e. it sees
exactly what the DUT flops see. `cycle` counts rising edges from 0.

From every falling clock edge after edge 0 the testbench inverts the
`in_valid` the DUT sees for a fifth of the high phase that just ended and
reports an `E` event (once per run) if `in_ready` moves meanwhile, which
enforces the rule of section 4.1 on RTL and gate-level runs alike. The window
follows the clock: 1 ns of the testbench's own 10 ns clock, and under a clock
forced from outside (`syn/gls/gls_clock.sv`) it ends at 60 % of the period, so
no flop is clocked during the probe at any period. It is switched off while a
VCD is dumped, so the waveform shows `in_valid` exactly as driven, and by
`+probe=0`. Where it runs: every RTL run, and every gate-level run at the
testbench's own clock: the regression's (`tests/test_gls.py`, every netlist
it simulates) and `syn/gls/functional.py`'s (the seven netlists of the
gate-level track), without SDF (the cell models' built-in delays). Where
`+probe=0` switches it off: every timing-annotated run. Restoring `in_valid`
at 60 % of the period leaves `in_valid`'s paths 40 % of it, where the
synthesis constraint grants an input 80 %: `syn/gls/timing.py` repeats each
common-clock run with the probe on, and rfold14's then fails with setup
violations that the run without it does not have
(`results/gls/probe_check.csv`); in the switching-activity runs of
`syn/gls/power.py` its pulses would also be counted as activity. The post-route runs of `pnr/gls_pnr.py` and
`pnr/power_pnr.py` also delay every input by the sign-off input delay
(0.2 x period), an inertial delay that filters a pulse shorter than itself.
The rule is therefore checked by simulation on every synthesised netlist
(without SDF), not on the timing-annotated or the routed ones; statically, no
synthesis run has any input-to-output path (`results/synth`, path class
in2out).

Commands:

| Command | Meaning |
|---|---|
| `T mode theta x y gap` | hold `in_valid` low for `gap` edges, then offer the transaction and hold it stable until accepted. Consecutive `T ... 0` commands offer a request on every available cycle. The gap counts from the edge that ended the previous command (for a `T`, its acceptance), so on the folded engine a gap shorter than its II only shortens the wait for `in_ready` and leaves no idle cycle at the core. |
| `V mode theta x y n` | offer the request for `n >= 1` edges whether or not it is accepted (every acceptance is a transaction; `in_valid` stays high, as after `T`): leaves a request pending, for example into a reset |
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
| `E text` | testbench error (timeout, unknown value on a control or data output, `in_ready` following `in_valid`, malformed command) |

The testbench checks `in_ready` and `out_valid` for unknown values at every
edge outside reset, and `u`, `v` at every output transfer. It reports the
first 8 unknown values one `E` line each, and the 9th with one more `E` line
saying that later ones are not reported; a run that cannot leave X (a broken
gate-level netlist) therefore still fails, with a short event log instead of
one line per edge.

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
| `config.py` | `Config(arch, lut_bits=8, n_iter=14, unroll=1)` with `arch` in `lut`, `fold`, `pipe`, `rfold`, `rpipe` (`unroll` in 1..`n_iter`, and 1 for `lut`); names `lut256`, `fold14`, `pipe14u2`, `rfold14`, ... (section 9.3), `Config.from_name`, `.name`, `.arch_code`, `.latency`, `.ii`, `.rotation_cycles` (`C`, 0 for the LUT), `.defines` (the compile macros a configuration sets: `ARCH`, `LUT_BITS`, `N_ITER`, `UNROLL`; `HOLD_COEF` is none of them and reaches the testbench only as an `extra_defines` macro of `rtlsim`, sections 4 and 5), `.parameters` (ARCH, the precision parameter of the family and, where there are micro-rotations, UNROLL). Four properties group configurations: `.family` (`lut`, `cordic` or `rotator`: the integer model; configurations of one family with equal precision are schedules of one recurrence and compute bit-identical results), `.precision` (its `LUT_BITS` or `N_ITER`), `.has_datapath` (a trig engine feeds `park_datapath`: the `lut` and `cordic` families) and `.folded` (one stage reused per transaction, `in_ready = ~busy`: `fold`, `rfold`). `supported_configs()` lists every configuration `park_core` accepts (1,205). Everything architecture-specific lives here. |
| `engines.py` | scalar integer `trig_lut`, `trig_cordic`; vectorised NumPy equivalents |
| `datapath.py` | scalar `park_dp(mode, x, y, c, s) -> (u, v, sat_u, sat_v)`; vectorised equivalent |
| `rotator.py` | the rotator cores of section 9.2: `rot_pre`, `rot_step`, `rot_post` (the stages, checking every word width), `park_rot` chaining them, `*_vec` NumPy twins, and `rot_final_vec` (the words `x_N, y_N` that `post` rounds) |
| `core.py` | `park_int(cfg, mode, theta, x, y)`, `park_int_vec(...)` integer oracles, dispatching on `cfg.family`; `trig_int`, `trig_int_vec` (the coefficients of the `lut` and `cordic` families) |
| `float_oracle.py` | `park_float(mode, theta, x, y)`: float64 rotation of the exactly decoded input codes, no rounding, no saturation. Shares no code with the integer model. |

`sim/` (needs a simulator):

| Module | Contents |
|---|---|
| `rtlsim.py` | `build(cfg, sim="vcs", gls_netlist=None, force=False, extra_defines=None, compile_args=None)` (`extra_defines`: testbench macros no configuration name carries, e.g. `{"HOLD_COEF": 0}`, built in a directory of their own; `compile_args`: extra arguments of the VCS compile or Xcelium elaboration, also in a directory of their own), `run_batch(cfg, commands, sim, vcd, ...) -> events`, `run_stream(cfg, mode, theta, x, y, gap=0, sim) -> Stream(accept_cycle, output_cycle, u, v)` (NumPy fast path), both also taking `extra_defines`, `compile_args` and `run_args` (extra arguments of every run, e.g. the testbench's `+probe=0`), `INITIAL_ZERO` (the `compile_args` and `run_args` per simulator that start every register bit at 0 instead of X, section 8), `class RtlSession` (persistent process over named pipes, also taking `compile_args` and `run_args`: `transact(mode, theta, x, y) -> TransactionResult(u, v, accept_cycle, output_cycle, seq)`, `reset(n)`, `idle(n)`, `close()`, `events`), `simulator_version(sim)`. A stream and a session both end with `cfg.latency + 4` idle edges in which an output is an error (a duplicate or spurious `out_valid` after the last result). Every run directory keeps the simulator's console output in `stdout.log`; a compile, run or session start whose license checkout fails is retried a few times after a pause. |
| `scoreboard.py` | `check_events(cfg, events, first_seq=0)` replays an event log (or a stretch of one that starts after a drain) against the integer oracle in accepted order: mismatches, losses (including a transaction whose output edge passed before a reset edge; one still in flight at the reset is flushed), duplicates, stale post-reset results (an output within `cfg.latency` edges after a reset edge), per-transaction latency, accept intervals; `check_stream(cfg, mode, theta, x, y, stream)` checks a `run_stream` result. Both return a `Report` with `.ok` and `.assert_ok()` |

Build products go to `build/<sim>/<config>/` (git-ignored).

## 7. Configurations (`params/manifest.json`)

| Name | ARCH | precision | role |
|---|---|---|---|
| `lut64`, `lut256`, `lut1024` | 0 | `LUT_BITS` 6, 8, 10 | required sweep; `lut256` is the default |
| `fold10`, `fold14`, `fold16` | 1 | `N_ITER` 10, 14, 16 | required sweep; `fold14` is the default |
| `pipe10`, `pipe14`, `pipe16` | 2 | `N_ITER` 10, 14, 16 | required sweep; `pipe14` is the default |
| `lut128`, `lut512`, `fold6/8/12`, `pipe6/8/12` | | | extension rows that locate the 0.01 p.u. pass/fail boundary |
| section 9.4 | 1..4 | `N_ITER`, `UNROLL` | role `arch-extension`: the architecture extensions |

Accuracy target: peak absolute component error <= 0.01 p.u. against float64 on
vectors of norm <= 1.

`park_core` accepts every `LUT_BITS` in 6..10 and `N_ITER` in 1..24, and
for ARCH 1..4 every `UNROLL` in 1..`N_ITER` (`parkfx.config.supported_configs()`).
The model-only tests run on every architecture and precision, so a
configuration added to the manifest meets no false failure; no value depends
on `UNROLL` (section 9.1), and `tests/test_models.py` holds every one of the
1,205 configurations to the contract cycle table and the re-derived integer
reference. A CORDIC or rotator with `N_ITER` < 5 cannot place an axis within
1/16 p.u., so for it the sign check at +90 degrees has no margin and its signs
rest on the bit-exact comparison with the integer oracle alone.

## 8. Repository layout and results

```
rtl/            park_pkg.sv park_core.sv park_datapath.sv trig_lut.sv sin_rom.sv
                cordic_common.sv trig_cordic_folded.sv trig_cordic_pipe.sv
                rot_common.sv park_rot_folded.sv park_rot_pipe.sv gen/park_const_pkg.sv
rtl/files.f     compile order
scripts/        gen_constants.py, portable_log.py, reproducibility.py (+ reproducibility_notes.csv)
model/parkfx/   numeric models          sim/   simulator harness
tb/             tb_park_core.sv         tests/ pytest regressions (fixtures/: stand-in netlists)
experiments/    accuracy, cycle behaviour, waveform, workload scripts
syn/            Design Compiler scripts, report parsers, variation.py (the tie thresholds);
                syn/gls/ gate-level simulation and power
pnr/            IC Compiler, PrimeTime and PrimePower scripts, report parsers, layout figures
robot/          plant, controllers, RTL-in-the-loop run (run_demo.py), report step (report.py),
                renderer
params/         manifest.json, constants.json, robot.json
docs/           DESIGN.md, related work and references; figures/ architecture and timing diagrams
results/        tests/ accuracy/ cycle/ synth/ gls/ pnr/ robot/   committed measurements (CSV, logs, figures)
                REPRODUCIBILITY.md and reproducibility*.csv/json: the last `make all` against its start
```

Every number in the report comes from a file under `results/`. Measured values,
estimates and targets are kept in separate columns or files and labelled.

**Making the results.** Each track has a measurement step, which runs a tool
and writes `build/`, and a report step, which turns `build/` and the results
of other tracks into its directory under `results/` without running a tool:
`make synth` / `synth-report`, `make gls` (its last three scripts, `compare.py`,
`plot.py`, `report.py`), `make pnr` / `pnr-report`, `make accuracy` /
`accuracy-report`, `make cycle` / `cycle-report`, `make demo` / `demo-report`
(`robot/run_demo.py` writes the traces and `simulation_record.json` with the
SHA-256 of the RTL, testbench and model it simulated; `robot/report.py` the
tables, figures and `metrics.json`, whose `provenance` repeats those hashes,
and checks the achieved period and area it computes from
`results/synth/synth_summary.csv` against `achieved_clock*.csv` and
`area_common.csv`; `params/robot.json` lists the five cores a bare run
simulates, the cores of `make demo`, and `make demo-model` runs the loop on
the integer model into `build/robot-model`, never `results/robot`) and `make
figures`. A report step records the SHA-256 of every file of
another track it read, and a stale-input test fails when one of them changed
since. Every step that simulates records the SHA-256 of the testbench it ran
(with `syn/gls/gls_clock.sv` for the SDF-annotated runs) and, where it is
not recorded elsewhere, of the RTL; `tests/test_provenance.py` fails while
one of them differs from the tree, and when a record that names the
testbench carries no hash. Records quote simulator build directories by
names that do not depend on where the repository is checked out
(`sim/rtlsim.py` `build_dir`). `make all` regenerates everything from an empty `build/` and `make
check` runs every inexpensive check (generated constants, figures, the
layout checks of `pnr/check_pnr.py`, the synthesis and stale-input tests and
the rest of the model-only suite, `pytest -m "not rtl"`; no simulator or
synthesis tool). The steps of `make all`, in dependency order:

| Step | Writes | Reads from earlier steps |
|---|---|---|
| `gen-check` | nothing | the generated constants against their generator |
| `netlists` | `build/syn/gls` (Design Compiler) | `results/synth` as committed: the netlists' periods |
| `test` | `results/tests` (VCS) | `build/syn/gls` |
| `test SIM=xrun` | `results/tests` (Xcelium) | `build/syn/gls` |
| `synth` | `results/synth` | `results/tests/summary_vcs.csv`: the observed cycle counts |
| `demo` | `results/robot` | `results/synth`: achieved clocks, areas, tie thresholds |
| `gls` | `results/gls` | `results/synth`: periods, rows, thresholds; `results/robot`: the traces of the duty workloads |
| `pnr` | `results/pnr` | `results/synth`: rows, achieved clocks, thresholds |
| `accuracy` | `results/accuracy` | `results/synth`: areas and the area threshold |
| `cycle` | `results/cycle` | `results/synth`: clocks and thresholds; `results/robot`: the closed-loop traces |
| `figures` | `docs/figures` | `results/synth`, `results/pnr`, `results/tests` |
| `check` | nothing | everything above |
| `reproducibility` | `results/REPRODUCIBILITY.md` | the commit `make all` started from |

The regression runs first: it reads only committed results, which its
stale-input tests require to be consistent at the starting commit, and
synthesis reads the cycle counts it observes. Every later step reads only
steps before it. `make all` records each step's wall time in
`build/all/steps.csv`; `scripts/reproducibility.py` then compares every file
of `results/` and `docs/figures` with the starting commit, separates
differences in dates, run times and the hashes of such files from all
others, and writes `results/REPRODUCIBILITY.md` with the explanation of every
other difference (`scripts/reproducibility_notes.csv`).

**Tie thresholds.** A difference smaller than what synthesis alone does to
identical RTL is reported as a tie, not as a finding, by every report of the
project. The one definition is `syn/variation.py`; `syn/analyse_synth.py`
writes its sets to `results/synth/variation.csv` and every other report
reads the thresholds from there through that module (never from a rounded
percentage):

- *area*: the cell area of `u_dp` (`park_datapath`, the same RTL in every core
  with the datapath) over the runs that meet timing at one clock constraint,
  default builds, one run per configuration, from every synthesis campaign;
  the threshold is the largest spread, (max - min) / min, over the
  constraints;
- *period*: the achieved periods of the UNROLL = 1 cores with the datapath
  whose first failing path one ladder step below ends in the multiplier stage
  of `u_dp`, the same RTL path in each; the threshold is their spread;
- *area x time*: (1 + area) x (1 + period) - 1.

Design Compiler is deterministic (identical reruns, `results/synth/
rerun_check.csv`), so the spread measures how identical RTL moves with its
surroundings and constraint. The area threshold resolves differences above
it at any constraint, but it is measured on one block of about 9,000 to
14,000 um^2, and whole cores, which are different hardware, may vary more or
less. The period threshold resolves achieved periods more than two ladder
steps apart near 1.8 ns; it is quantised by the ladder and measured on
multiplier-limited paths only, so cores that the rotation chain or an input
path limits borrow it. Sets of whole cores that differ in hardware (the
folded cores over N, whose angle table, counter and, for the rotators, gain
constant change with N) are not used.

`make test` runs every test under `tests/` with VCS (`pytest --sim=vcs
--record=...`); its VCS-vs-Xcelium cross-checks in `tests/test_harness.py`
also start Xcelium, and are skipped when `xrun` is not on `PATH`. `make test
SIM=xrun` runs the cross-simulator subset (tests marked `cross_sim`, on the
default configurations, `rfold14`, `rpipe14` and the four `14u4` rows of
section 9.5) under Xcelium. Each run records into a staging
directory under `build/` and is copied to `results/tests/` only when it
recorded (the simulator was on `PATH`), so a run on a host without the tools
leaves the committed evidence alone. The files, described in
`results/tests/README.md`:

- `summary_<sim>.json` and `.csv`: per configuration (the manifest rows,
  then the parameter corners of section 9.5 with the role `corner`), the
  parameters it uses (`ARCH`, `LUT_BITS` or `N_ITER`, `UNROLL`), transactions,
  mismatches, losses, duplicates, stale results, flushed requests, latency and
  II observed against the contract values, test outcomes, seeds, and `ok`
  (scoreboard clean, no failed test, contract cycles observed); the JSON also
  holds the two tables below and the failing test ids;
- `runs_<sim>.csv`: per simulator run of a configuration, what its accepted
  requests exercised (requests per mode, clipped results, rounding ties per
  output and sign) and its failure counts;
- `checks_<sim>.csv`: per check and configuration (the checks of SPEC.md
  section 3, the gate-level check, `hold_register` and `coefficient_hold`),
  the measured values (for example the RTL outputs at +90 degrees), the test
  and its outcome;
- `versions_<sim>.json`: simulator, compiler, Python and package versions,
  the exact compile and run commands, parameter sets, seeds and source hashes;
- `pytest_<sim>.log`: the verbose pytest output, passed through
  `scripts/portable_log.py`, which replaces the repository, interpreter and
  Python installation locations by `.`, `python`, `<venv>` and `<python>`.

`tests/test_gls.py` runs the gate-level netlists that `make netlists` (also
part of `make synth`) leaves in `build/syn/gls/<config>/park_core.v`, each at
a period it meets, beside `rtl_sources.json` with the SHA-256 of the RTL they
were synthesised from and the register start of the simulation, through the
same protocol, directed and random stimuli; its runs are recorded as
`gls_*`, and its check `gate_level` says whether a netlist is of the current
RTL and how its registers started. The netlists of the netlists campaign
(the default configurations, `rfold14`, `rpipe14` and `rfold14u4`) start with
every flip-flop unknown, as the silicon does: only the reset leads out of X.
The netlist of the xinit campaign, `fold14u4` (`syn/run_synth.py`
`XINIT_NETLISTS`), starts with every register bit of the netlist and of the
cell models at 0 (`rtlsim.INITIAL_ZERO`: `+vcs+initreg+random` at compile and
`+vcs+initreg+0` at run time on VCS, `-xminitialize 0 -delay_udp_xminitialize`
at elaboration and at run time on Xcelium, whose cell-model flip-flops would
otherwise see their notifier input change at the start and go to X): from an
unknown start its outputs stay unknown, because Design Compiler maps part of
its rotation registers' load path onto multiplexers whose select comes from
those registers' own data, which have no reset (4.1), and the library's
simulation primitive (`s_mux21x1`) gives X for an unknown select even with
equal data inputs. `syn/check_xinit.py` records both behaviours
(`results/synth/xinit_check.csv`): unknown outputs from an unknown start,
the integer oracle's results from four defined starts. A configuration
without a netlist is skipped, but where Design Compiler is on `PATH` a
default configuration without one fails the regression, so that the record
cannot lose their gate-level check unnoticed.

`tests/test_hold.py` builds every folded configuration of the regression a
second time with `+define+HOLD_COEF=0` (section 3.5). In a VCD of one short
batch, every output of the register after the rotation of the default build
may change only on an edge at which the engine's `out_valid` rises, and at
`HOLD_COEF = 0` the coefficient (`out_cos`, a rotator's `u`) must also
change in between (check `hold_register`). Every batch and stream stimulus
with which the regression checks that configuration's values (protocol,
directed, random, phase sweep, rotator ties, the harness's protocol
scenario and random stream) must give an event log identical to the default
build's (check `coefficient_hold`); not repeated are the harness's session,
timeout, probe, unknown-value and waveform scenarios, which check the
testbench and the harness, and the waveform of `tests/test_rotator.py`. Its
runs do not count in the summary. The accuracy track runs fold14 and rfold14
at `HOLD_COEF = 0` on its full stimulus as well and compares every output
with the default build (`results/accuracy/schedule_equivalence.csv`).

## 9. Extensions beyond the brief

The brief fixes three designs (sections 3.4, 3.5) that all feed the common
multiplier datapath. Synthesis of those three shows that the datapath's four
16 x 18 multipliers set the clock period: one ladder step below the achieved
clock, the multiplier stage fails first in every UNROLL = 1 core with the
datapath (`results/synth/critical_paths.csv`). They are most of the area of
lut256 and fold14 (55.9 % and 52.2 % at the common clock), but not of pipe14
(27.0 %), whose fourteen rotation stages are larger
(`results/synth/area_common.csv`). The two extensions below explore what the
multipliers' share suggests. They are additions: with `UNROLL = 1` and `ARCH` 0..2 the core is
the core of sections 3 and 4, bit for bit and cycle for cycle. Six files of
that core differ from the core without the extensions: `cordic_common.sv`,
`trig_cordic_pipe.sv`, `park_core.sv` and `files.f` in text,
`park_datapath.sv` by `$signed` casts on its one-adder operands (the same
bits), and `trig_cordic_folded.sv` in text and by the coefficient hold of
section 3.5. Design Compiler names the engines after their parameter
values: `trig_cordic_pipe_N_ITER<N>_UNROLL<U>` and
`park_rot_pipe_N_ITER<N>_UNROLL<U>`, but positionally for the folded
engines, which have a `bit` parameter: `trig_cordic_folded_<N>_<U>_<HOLD_COEF>`
and `park_rot_folded_<N>_<U>_<HOLD_OUT>` (the synthesis parsers find a block
by instance path and name prefix only). Their hardware did not change when
the extensions were written: Formality proved that RTL equivalent to the
RTL before them for every baseline row of the manifest and for `N_ITER` 1, 2
and 24, and re-synthesis of lut256, fold14 and pipe14 at 1.9 ns gave the area, cells,
flip-flops, slack and cell list then recorded in `results/synth/`. The same
was shown again after the extensions joined the single-adder and reset
revision of sections 3 and 4.1, against that revision without them (the
folded engine at `HOLD_COEF = 0`, section 3.5): Formality equivalence for the
same 23 parameter sets, identical event logs on VCS and Xcelium for every
regression stimulus of the 17 baseline rows, and the same area and cell
count from `syn/dc_synth.tcl` at 1.9 ns for lut256, fold14 and pipe14.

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

The output register loads only at `E+C+1`, the edge at which `done` is high,
and holds `u`, `v` until the next result, for the reason of section 3.5:
otherwise it, and the pins `u`, `v`, follow every intermediate rotation state.
`park_core` passes `HOLD_COEF` to it; `HOLD_COEF = 0` loads it on every edge,
and `tests/test_hold.py` checks both settings as in section 3.5.
Here no multiplier follows, so the saving is the switching of the 32 output
flip-flops and of whatever the pins drive. The gate-level analysis of rfold14
(`results/gls/hold.csv`) measures the output toggles falling from 144.45 to
16.08 per transform, but on the parts the hold changes it estimates a saving
of only 0.74 pJ per transform, at a cost of 94.29 um^2 of multiplexers (1.04 %
of the core), whose leakage raises the average power at the robot's duty by
3.32 uW (estimate); the hold pays only above a transform rate that
`results/gls/hold_rate.csv` extrapolates. The whole-core differences between
the two settings (-1.71 pJ, +30.75 um^2, +0.20 uW) do not measure the hold:
the rest of the core, the same RTL with the same activity in both settings,
differs by at least half as much (`results/gls/hold.csv`). The area
difference is also within the area tie of section 8; that tie defines no
threshold for energy or power.

**Pipelined rotator**: stage `R0` registers `pre` (accept edge), stages
`R1 .. RC` register the rotation cycles (the last one drops `z`), stage
`R(C+1)` registers `post`. Every stage carries `valid`; no other alignment
registers exist, because `x` and `y` are the data being rotated.

Both rotators follow the reset rule of section 4.1. Before they did, Design
Compiler built the reset of `rfold14`'s cycle counter as a multiplexer
selected by the counter bit itself, both data inputs 0 under reset: the
silicon resets, but the SAED32 multiplexer model keeps an X select at X, so a
gate-level simulation from X never left X.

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
unchanged. At `UNROLL = 1` (`C = N`) the rows of ARCH 0..2 are table 3.6.
Names, these cycle numbers and the integer oracle of every architecture come
from `parkfx` (section 6), and the testbench takes `UNROLL` like the other
parameters (section 5).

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
(`N_ITER` 1..24, `UNROLL` 1..`N_ITER`) beyond the baseline rows of the
manifest: the 26 rows of 9.4 and 28 corners outside the manifest, for all four
architectures: `N_ITER` 1 and 24, `UNROLL = N_ITER`, and `UNROLL` not dividing
`N_ITER` (10/3, 24/5, 24/23). For the others the claims of 9.1 to 9.3 rest on
the shared code and on these samples. The corners run the stream of
`tests/test_equivalence.py` and the protocol batch of `tests/test_protocol.py`
(a reset at every offset, `rst` with `in_valid`, bubbles); the summary lists
them after the manifest rows with the role `corner`, and its CSV has an
`UNROLL` column. Two tests carry most of the extensions' weight:

- `tests/test_equivalence.py`: configurations of one `family` and `precision`
  deliver identical results, transaction by transaction, on one stream of all
  65,536 phase codes plus 10,000 random requests; each group is compared with
  its folded `UNROLL = 1` member. The groups hold the 9.4 rows and the corners
  as well as the baseline pairs.
- `tests/test_rotator.py`: exact rounding ties of both signs of the gain
  product, whose direction reaches the output (the output ties of the
  rotator are the `rounding_ties` segment of `tests/test_arith.py`, as for
  every core), and the instance path of 9.2 with `u_dp` idle.
