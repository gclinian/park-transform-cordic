# Related work and comparison with existing architectures

This document places the project's three trigonometric engines (`docs/DESIGN.md`
§3.4–3.6) next to published architectures. It also collects the published error
analysis that the accuracy sweep can be tested against, and lists external
implementation figures together with what each one measures.

- Reference numbers `[n]` refer to `docs/references.md`. That file marks each
  source as *read in full* or *abstract only*. A statement attributed to an
  abstract-only source rests only on its abstract and its publisher-deposited
  bibliographic record.
- Material that was searched for but could not be confirmed is in
  `docs/related_work_unverified.md`. Nothing in that file may be cited.
- Locators are printed page numbers unless stated otherwise. For Andraka [3],
  "author copy p. k" means page k of the author's 10-page copy, which has no
  printed page numbers. Its mapping to proceedings pages 191–200 is not verified.
- "Ours" or "our derivation" marks arithmetic or reasoning by the project, not
  taken from a source.
- Apart from the blocks marked as generated, this document contains no
  measurements. Those blocks are written by `make report` from the files under
  `results/` (every number links to its file) and fill the measured columns of
  the prediction tables; the citations and derivations around them are not
  generated.

Terms used throughout:

- **FOC**: field-oriented control.
- **II**: initiation interval, the number of cycles between successive accepted inputs.
- **Latency**: output transfer edge minus input transfer edge (`DESIGN.md` §4.1).
- **N**: number of CORDIC micro-rotations (`N_ITER`).
- **M**: log2 of the number of quarter-wave LUT intervals (`LUT_BITS`).
- **"LUT design"** is our quarter-wave ROM engine. **"FPGA LUTs"** are the
  look-up-table logic elements that FPGA tools count. They are unrelated.

## 1. How our three cores map to published architecture families

**Every number this project reports is a measurement of the project's own RTL
implementation of an architecture family: accuracy, latency, II, area and
timing. None of them is a measurement of Microsemi, Xilinx/AMD or any other
vendor IP, and none should be presented as one.**

| Our design | Published family | Source and exact locator | Same as the published family | Different in our implementation |
|---|---|---|---|---|
| **LUT** (`trig_lut`, default M = 8) | Sine/cosine lookup memory inside an FOC datapath | [1] p. 3, Figure 1, block "Sine/Cosine Lookup Memory" (input arrow θ, output arrow "Value") | Angle in, sine/cosine values out by table lookup. The values serve the Park and inverse-Park transforms of the same loop. | [1] gives no depth, word width, symmetry, interpolation or memory type, and does not draw how the values reach the Park blocks. Ours is a quarter-wave sine ROM of 2^M + 1 entries × 17 bits, with the phase truncated to a 2^(M+2)-point grid and quadrant reflection. Two ROM copies let sin and cos be read in the same cycle. It has 2 register stages and II = 1, and the ROM is a case-statement function lowered to SAED32 standard cells, with no RAM macro. [1] draws separate Park and Inverse Park blocks. Ours shares one 4-multiplier datapath between both directions through a per-transaction mode bit. |
| **Folded CORDIC** (`trig_cordic_folded`) | PG105 "Word Serial" configuration [2]; Andraka's iterative bit-parallel CORDIC [3] | [2] pp. 8–9, "Word Serial Architectural Configuration"; [3] author copy p. 6, Sec. 4.1, Figure 1 | One shift-add/subtract stage whose results are registered and fed back. x, y and z registers are loaded through multiplexers. The shift amount and the arctangent-table address advance every iteration under a counter or state machine. Rotation mode uses d = +1 when z ≥ 0 ([3] author copy p. 2). | [2]'s "N" is the output width, and its basic rate is a new output "every N cycles". Ours runs N micro-rotations with II = N + 1, including an explicit load cycle; trig latency is N + 2 and core latency N + 4. We generate only (cos, sin) for a separate multiplier datapath; the CORDIC does not rotate (x, y) itself. The start vector is pre-scaled by 1/K_N, so there is no compensation multiplier. Quadrant handling uses θ[15:14] and a swap/negate of the rounded output, not [2]'s coarse rotation into −π/4..+π/4 (p. 41). Micro-rotation shifts are floor shifts, and the final rounding is half away from zero. |
| **Pipelined CORDIC** (`trig_cordic_pipe`) | PG105 "Parallel" configuration with Pipelining Mode = Maximum [2]; Andraka's unrolled CORDIC processor with pipeline registers [3] | [2] p. 8, "Parallel Architectural Configuration", and p. 39, "Pipelining Mode"; [3] author copy p. 7, Sec. 4.2, Figure 4 (author copy p. 8) | N processing elements, each fixed to one iteration. Shifts become wiring and arctangent constants are hardwired. A register follows every stage, and one new input is accepted per cycle. | It uses the same constants, widths and recurrence as our folded engine, so the outputs are bit-identical at equal N (`DESIGN.md` §3.5). [2]'s basic latency is N cycles with N = output width. Ours is N + 2 (trig) and N + 4 (core). [3] notes that pipeline registers cost no hardware in FPGA logic cells (author copy p. 7). In our standard-cell flow every stage register is a separate flip-flop with real area. The functional differences in the folded row also apply here. |

Notes on the mapping:

1. **Functional configuration.** Both CORDIC engines correspond to PG105's
   "Sin and Cos" configuration, not to "Rotate". Sin and Cos takes a phase,
   returns (cos, sin) and is internally pre-scaled ([2] pp. 25–26, Table 3-3). A
   Rotate core would perform the Park rotation itself; [2] Eq. 3-1 (p. 17) has
   the form of our inverse mode. But its output carries the CORDIC gain unless a
   compensation multiplier is added ([2] p. 42), and its X/Y inputs are limited
   to −1..1 ([2] Table 3-1), whereas ours are Q2.14 in [−2, 2). Andraka notes
   that rotation-mode CORDIC performs the modulating multiply itself, while a
   lookup table "requires a pair of multipliers" ([3] author copy p. 3,
   Sec. 3.1). We deliberately give up that advantage. The brief requires all
   three engines to feed the same 4-multiplier datapath, so the comparison
   isolates the trigonometric engine, and each of the brief's two CORDIC cores
   also carries the four multipliers. The two extension cores, `rfold` and
   `rpipe` (`DESIGN.md` §9.2), take the other route. They correspond to
   PG105's "Rotate" configuration [2], to Andraka's rotation-mode use [3] and
   to the CORDIC rotation units of [16]: the CORDIC rotates (x, y) itself, and
   a constant gain correction of the inputs replaces the four multipliers.
   What that changed is measured in `report/REPORT.md` (claim `tech.rotator`).
2. **Not covered.** We do not implement bit-serial CORDIC, the minimum-hardware
   structure in [3] (author copy pp. 6–7, Figures 2–3). The project covers only
   the word-wide iterative end and the unrolled, pipelined end of that design
   space.
3. **Other published LUT organisations.** AMD's HLS FOC [14] uses two
   full-period 1000-entry tables (sin and cos) in dual-port block RAM.
   Milik and Rudnicki [16] store sine over [0, π) in one block RAM of 2048
   18-bit words and obtain cosine by adding an angle offset (p. 14). Ours is a
   quarter-wave table read at two addresses.
4. **Parameter correspondences derived by us from [2]** (these are not
   statements made by [2]):
   - Our 18-bit Q2.16 coefficient is [2]'s 1Q16 format, Fix18_16 (p. 31).
   - [2]'s automatic iteration rule is the output width, minus 2 when coarse
     rotation is on (p. 41). For a 16-bit output that gives 14 iterations, our
     default N.
   - [2]'s automatic internal precision is output width + ceil(log2(iterations))
     (p. 41). For that case it gives 20 bits, against our 24-bit Q2.22 x/y.
   - Our 16-bit full-turn phase is closest to [2]'s Scaled Radians format.
     Scaled Radians has 3 integer bits (p. 40), so a 16-bit phase has a
     resolution of 2π/16384, four times coarser than ours; an 18-bit phase
     input would match our resolution.
   - Our rounding `rha` (`DESIGN.md` §3.1) is [2]'s "Pos Neg Infinity" round
     mode (p. 41, Table 4-1). [2] defaults to Truncate.

## 2. What the sources say

### Brief sources

**[1] Microsemi, *Motor Control Solutions* (read in full, 4 pp.).**
- **Figure 1 (p. 3)** shows sensorless FOC on a SmartFusion2 FPGA. It contains:
  - current measurement, Clarke transform and Park transform;
  - one PI controller placed between two TDM multiplexers. A scheduler labelled
    "00: Speed", "01: Torque, Iq" and "10: Flux, Id" drives the multiplexers, so
    the one PI unit is time-shared over three loops;
  - inverse Park, inverse Clarke, SVPWM and PWM;
  - angle estimation and a speed filter;
  - a free-standing "Sine/Cosine Lookup Memory".
- θ leaves angle estimation and branches to both the Park and the Inverse Park
  blocks. The lookup memory has a θ input and a "Value" output, but neither
  arrow connects to a Park block.
- p. 2 says the transform, PI, SVPWM and angle blocks "are coded in HDL and have
  been tested on Smartfusion®2 SoC FPGA devices".
- The only figures in the paper are:
  - the capacity of the M2S010 device: 12000 logic elements, 21 18Kb RAM blocks
    and 22 DSP blocks (p. 2);
  - an FOC-loop execution time of "around six microseconds" on an M2S010, with
    six loops time-division multiplexed within 50 µs (p. 3).
- There is no resource use, Fmax, clock frequency or per-block latency for the
  Park blocks or the lookup memory. The circled numbers 1–9 in Figure 1 are not
  explained.

**[2] Xilinx PG105, CORDIC v6.0 (read in full, 68 pp.).**
- **Architectures.** There are exactly two architectural configurations,
  Parallel and Word Serial (p. 8).
  - **Parallel** is an array of shift-addsub stages with "a latency of N cycles"
    that "produces a new output every cycle", where N is the output width. Its
    size is proportional to internal precision × iterations (p. 8).
  - **Word Serial** uses one shift-addsub stage with feedback. It has a latency
    of N cycles, produces a new output every N cycles, and its size is
    proportional to internal precision (pp. 8–9).
- **Latency figures.** These are basic values. Actual latency depends on the
  AXI4-Stream options and is shown in the Vivado IDE (pp. 8, 15, 39).
- **Options.**
  - Pipelining Mode is None, Optimal or Maximum; Maximum puts a register after
    every stage (p. 39).
  - The guide's rule of thumb is about one shift-addsub per bit of accuracy
    (p. 8).
  - Coarse rotation into −π/4..+π/4 is on by default (pp. 6, 41).
  - Output rounding is Truncate (the default), Positive Infinity, Pos Neg
    Infinity or Nearest Even (pp. 40–41).
  - The automatic iteration and precision rules are on p. 41.
- **Output quantisation error** has two parts: OQEIQ, from input quantisation,
  and OQEIP, from internal precision. By default the internal precision keeps
  accumulated OQEIP below half of OQEIQ (p. 23).
- **Resources.** There are no utilisation tables; the guide points to a web page
  (p. 9), which is [4].
- **Caution about the printed equations.**
  - Eq. 3-2c and Eq. 3-3c (p. 18) use opposite sign conventions.
  - The micro-rotation index starts at 0, but the scale-factor products in
    Eqs. 3-6/3-7 start at i = 1 (p. 23).
  - The default compensation scaling for Rotate is "selected by default" on
    p. 19 but No_Scale_Compensation in Table 4-2 (p. 43).
- Cite [2] for the architecture definitions and options, and take the
  micro-rotation equations from [3] or [10].

**[3] Andraka, FPGA '98 (read in full, author copy).**
- **Recurrence (author copy p. 2).** Rotation mode uses d_i = −1 if z_i < 0 and
  +1 otherwise. The gain is A_n = Π √(1 + 2^−2i). The product of the K_i "approaches
  0.6073", so A_n ≈ 1.647.
- **Range (p. 3).** Convergence is limited to −π/2..π/2. Larger angles need an
  initial rotation by ±π/2, or by π and 0.
- **Sine and cosine (p. 3, Sec. 3.1)** come from y0 = 0 and x0 = 1/A_n.
- **Accuracy (p. 1):** "The CORDIC algorithms generally produce one additional
  bit of accuracy for each iteration."
- **Architecture choice** is framed as a speed-versus-area trade-off (p. 6,
  Sec. 4).
  - **Iterative bit-parallel structure** (Figure 1, p. 6). Its variable shifters
    "do not map well to FPGA architectures because of the high fan-in required".
  - **Bit-serial example** (Figures 2–3, pp. 6–7): 16 bits, 8 iterations,
    21 CLBs, bit rates up to about 90 MHz.
  - **Unrolled structure** (Sec. 4.2, p. 7, Figure 4 on p. 8). Shifts become
    wiring and constants are hardwired. It is pipelined by inserting registers
    between the adders, which cost no hardware in most FPGAs.
  - **Pipelined example:** 14 bits and 5 iterations, fitting "comfortably in
    half of a 4013E" at 52 MHz (Figure 7 caption, p. 9).
- **Terminology.** The paper uses "iterative", "bit-parallel", "bit serial" and
  "unrolled". It never uses "word serial".

**[4] AMD, CORDIC v6.0 performance and resource utilisation (read in full).**
- This is a live page for Vivado 2026.2, accessed 30 Nov 2026. It is not part of
  the 2021 guide.
- **Method.** Resources come from out-of-context implementation. Fmax comes from
  a binary search over clock constraints. LUT counts include LUTs used as memory.
- **Coverage.**
  - There are 8 device families and 96 rows, all with Pipelining_Mode Optimal.
  - Every Sin_and_Cos row is 32-bit.
  - The only 16-bit trigonometric rows are Rotate Parallel.
- No row matches our word lengths or Maximum pipelining. The figures are in
  Section 4.

### CORDIC theory and error analysis

**[5] Volder 1959 (abstract only).**
- This is the origin of CORDIC.
- The abstract describes a serial arithmetic unit of three shift registers,
  three adder-subtractors and special interconnections. Driven by a prescribed
  sequence of conditional additions or subtractions, the unit computes either
  Y′ = K(Y cos λ + X sin λ), X′ = K(X cos λ − Y sin λ), or a magnitude/angle
  conversion, where K is an invariable constant.
- Cite it only for the origin of the method and that equation pair.

**[6] Walther 1971 (abstract only).**
- One algorithm based on coordinate rotation in linear, circular or hyperbolic
  coordinates computes multiplication, division, the trigonometric and
  hyperbolic functions, logarithm, exponential and square root. "The only
  operations required are shifting, adding, subtracting and the recall of
  prestored constants."
- The abstract says the domain of convergence is limited and that the paper
  calculates it. That limit is why we reduce every angle to the first quadrant.
- We use only circular rotation mode.

**[7] Hu 1992, "The quantization effects of the CORDIC algorithm" (abstract only).**
- The paper separates CORDIC quantisation error into an angle-approximation
  error and a rounding error, and "Tight error bounds for these two types of
  error are derived."
- Hu's own equations were not read.
- Vankka [10] (printed p. 27) attributes two convergence conditions to [7]:
  |A| ≤ Σ a_i and |z_n| ≤ a_{n−1}.
- Vankka also states (printed p. 26) that [7]'s approximation-error bound
  ignores the quantisation of the arctangent constants, and that worst-case
  assumptions give pessimistic results for random inputs.
- Cite these points as "[7], as reported in [10]".

**[8] Hu 1992, "CORDIC-based VLSI architectures for digital signal processing" (abstract only).**
- The paper reviews CORDIC and CORDIC processors, and maps DSP algorithms onto
  CORDIC processor arrays. The three categories are linear transformations,
  digital filters and matrix-based algorithms.
- Use it as a general citation only. Nothing on iterative or pipelined
  schedules was read.

**[9] Meher et al. 2009 (abstract only).**
- A 50-year overview of CORDIC algorithms, architectures and applications.
  Robotics is among the listed applications.
- Its taxonomy of architectures and its treatment of scale factors could not be
  read. Do not attribute them to [9].

**[10] Vankka 2000, Chapter 4 (read in full).**
- **Rotation-mode recurrence:** (4.7)–(4.9), printed p. 25.
- **Range limit and ±π/2 pre-rotation:** (4.10), p. 25.
- **Scale-factor options (pp. 25–26):**
  - multiply the input or output by 1/G_n, which adds a multiplication's latency;
  - add scaling iterations;
  - merge scaling into the iterations.
- **Error analysis:**
  - angle approximation, (4.13)–(4.18), p. 27;
  - arctangent quantisation, (4.21)–(4.24), p. 28;
  - data-path rounding, (4.25)–(4.30), pp. 28–29;
  - Table 4.1 of variances, p. 29.
- **Differences from our design.** The thesis rotates clockwise and leaves the
  gain uncompensated.
- **Caution.** The claim that (4.31) is "very close to 1.1792 n" (p. 30) does not
  reproduce from the printed (4.31): the research check obtained n + 3.180. Do
  not use (4.32), and quote Table 4.1 only as printed.

**[11] Kim 2023 (read in full; a single-author preprint with no peer review shown).**
- **Angle approximation (PDF p. 2):** for a unit-norm vector,
  ‖e_a‖ ≤ 2 sin|δ/2| ≅ |δ|, eqs. (16)–(17).
- **Rounding (PDF p. 3):**
  - ε = 2^(−b−1), eq. (23);
  - ‖e_r‖ ≤ √2 ε, eq. (24);
  - e_r = Σ B(i) e_r(i), eq. (25), where B(i) is a product of the later
    micro-rotation matrices (eq. (9), PDF p. 2).
- Cite only (16)–(17) and (23)–(25). Its eq. (1) defines the incremental angle
  as 2^−i, although eq. (3) uses tan^−1. Its implementation figures are not
  used (see Section 4).

### Course textbook

**[12] Parhi 1999 (publisher table of contents only).**
- The chapter titles include, in this order: "Iteration Bound", "Pipelining and
  Parallel Processing", "Retiming", "Unfolding", "Folding", "Scaling and
  Roundoff Noise" and "Bit-Level Arithmetic Architectures".
- No chapter title mentions CORDIC.
- No page we opened prints chapter numbers, so we cite chapters by title.
  Section contents were not seen.

### Published implementations

**[13] Microchip, FOC Transformations v4.2 (read in full).**
- One math block (add, subtract, multiply) is shared by Clarke, inverse Clarke,
  Park and inverse Park: "To reduce the resource count, only one math block is
  shared by all the transformations" (Sec. 4, Introduction).
- One computation runs at a time, with start/done handshakes.
- Park and inverse Park take θ directly as an input. How sin/cos is generated is
  not documented.
- Resources are in Table 4-1. No latency is given.

**[14] AMD Vitis Libraries, sensor-based FOC (read: benchmark page, L1 guide and HLS sources).**
- The core is a complete FOC current-and-speed loop written in HLS. It runs
  with II = 5 at 100 MHz, i.e. 20 M/s.
- sin/cos come from two full-period 1000-entry tables of 16-bit values in
  dual-port block RAM.
- Park and inverse Park are four-multiply expressions.
- Resources are in Table 3. The target part cannot be determined from the
  sources.

**[15] Intel AN 669, Drive-On-Chip for Cyclone V (read: Secs. 9.9, 9.9.1, 9.9.4, 9.9.5).**
- The DSP Builder FOC IP covers Clarke, Park, two PI controllers, sine/cosine,
  saturation and inverse Park.
- It is built with and without folding. Folding is justified by the gap between
  the 16 kHz sample rate and the 100 MHz clock (Sec. 9.9.4).
- The setup-script default folding factor is 500 at 100 MHz (Table 18).
- Results are in Table 19.

**[16] Milik and Rudnicki 2023 (read in full).**
- **Platform:** a Zynq XC7Z010 clocked at 100 MHz.
- **Blocks compared** (Table 2, p. 15):
  - a combinational CORDIC rotation unit and a pipelined one, each with
    12 iterations for 12-bit angle precision;
  - a sin/cos LUT;
  - Clarke–Park units built from a LUT plus a DSP48.
- **Shared table** (p. 17): the two transform units share one dual-port sine
  table.
- **Inconsistencies** that the paper does not resolve:
  - the LUT path is 6 cycles in the text but 3 cycles in Table 2;
  - the S2R unit is 12 cycles on p. 6 but 14 cycles on p. 16.

**[17] Góra et al. 2024 (read in full).**
- The Clarke+Park module consists of a CORDIC for sin/cos, a sequential
  two's-complement multiplier and a Moore FSM. It is built from basic logic
  only, with no DSP blocks and no PLL (p. 10).
- Table 1 (pp. 11–12) gives resources and Fmax for word lengths from 6 to
  16 bits on a Cyclone IV EP4CE22F17C6N. Fmax falls as bits are added (p. 12).
- The paper does not say whether the CORDIC is iterative or unrolled.

**[18] Góra et al. 2017 (read in full; in Polish with an English abstract).**
- This is the earlier Clarke+Park block, on a Cyclone IV EP4CE115.
- Resources per component are in Tabela 1 (p. 28).
- Computation takes a constant 141 module clock cycles (p. 28).
- The maximum 16-bit error against single-precision float is 3.81 LSB (d) and
  3.31 LSB (q) (Tabela 2, p. 28).
- The trig component takes 55 % of the block's resources (p. 29).

**[19] Mokhtar et al. 2013 (read in full).**
- An inverse Park block in which a rotation-mode CORDIC feeds multipliers. The
  CORDIC covers −90°..90°, and other angles are handled by mirror properties.
- All inputs are Q1.14, θ is 16 bits and the CORDIC outputs are 20 bits
  (pp. 24–25).
- Resources are in Table III (p. 25).
- "the output is produced within 4 clock cycles" (abstract, p. 23). It is
  unclear whether this refers to the 24 MHz input clock or the 144 MHz PLL
  clock.
- Table I lists other authors' latencies second hand.

**[20] Le et al. 2023 (read in full).**
- A hand-written VHDL FOC on a Zybo Zynq 7010, with sin/cos from a look-up
  table (Sec. 2.4, p. 451).
- Table 6 (p. 454) gives whole-design utilisation and a computation time of
  0.22 µs.
- The paper states no system clock and no word lengths, and its BRAM percentage
  is inconsistent with the count.

**[21] Vishnoi and Noll 2012 (read in full).**
- CORDIC macros produced by a datapath generator from custom basic cells.
- The fully iterative 16-bit, 10-iteration macro occupies 1560 µm² in 40 nm,
  excluding the arctangent ROM (abstract; Sec. 3.2, p. 210).
- Area against throughput as a function of the unrolling factor k is shown in
  Figure 5 (p. 210).
- "registers are required in pipelined CORDIC architectures and multiplexers are
  required in the feedback time-shared architectures" (p. 208).

## 3. Published error analysis we can test against

### 3.1 Verified formulas

| Id | Formula | Source and locator |
|---|---|---|
| V1 | Ang = Σ_{i<n} d_i a_i + z_n (4.13); \|A\| ≤ Σ_{i=0}^{n−1} a_i ≡ A_max (4.14); \|z_n\| ≤ a_{n−1} (4.15), provided that a_i − Σ_{j=i+1}^{n−1} a_j ≤ a_{n−1} (4.16), with a_i = tan^−1(2^−i) | [10] printed p. 27. (4.14)–(4.15) are attributed there to [7], and (4.16) to [6]. |
| V2 | Arctangent constants rounded in a b_a-bit angle path: −2π/2^(b_a+1) ≤ e_i ≤ 2π/2^(b_a+1) (4.21) | [10] printed p. 28 |
| V3 | Data-path rounding with b_b fractional bits: \|e_i^I\|, \|e_i^Q\| ≤ 2^−b_b/2 (4.26) | [10] printed p. 29 |
| V4 | 2-D rounding bound ‖e_r‖ ≤ √2 ε (24). Propagation e_r = Σ B(i) e_r(i) (25), where B(i) is the product of the later micro-rotation matrices (9). | [11] PDF pp. 2–3 |
| V5 | Angle error to vector error for a unit-norm vector: ‖e_a‖ ≤ 2 sin\|δ/2\| ≅ \|δ\| (16)–(17) | [11] PDF p. 2 |
| — | Rule of thumb: about one bit of accuracy per iteration | [2] p. 8; [3] author copy p. 1 |

The variance formulas in [10] ((4.17), (4.22), (4.27)–(4.30)) and the MSE model
in [11] (30) assume uniformly distributed errors and random inputs. They
describe mean-square error, not peak error. [10] Table 4.1 uses an
uncompensated gain, random I/Q inputs and other word lengths. None of these can
be compared directly with our peak figures.

### 3.2 CORDIC: the formulas rewritten for this project (our derivation)

**Parameters** (`DESIGN.md` §3):

- N micro-rotations.
- x/y in Q2.22, i.e. 22 fractional bits.
- A residual phase with 2^24 units per turn, so one unit is u = 2π/2^24 rad and
  b_a = 24 in V2.
- Coefficients rounded to Q2.16 by `rha(·, 6)`.
- Park outputs rounded once to Q2.14.
- First-quadrant reduction: z0 = θ[13:0]·2^8 ∈ [0, 2^22) units = [0, π/2).

The 16-bit input phase sits exactly on the 2^24 grid, so the CORDIC has no
phase-quantisation term. The float oracle uses the exact decoded input codes,
so there is no input-quantisation term either.

1. **Convergence range.** A_max = Σ_{i<N} atan(2^−i) is at least 1.712 rad for
   every N ≥ 6, which exceeds π/2, so V1 (4.14) holds for every reduced angle.
   The largest reduced residual, (2^14 − 1)·2^8 units, is also below the
   rounded table sum Σ_{i<N} ATAN[i] for N ≥ 6. The first-quadrant reduction is
   what keeps the angle inside the limited convergence domain noted in [6]
   and [3].
2. **Residual angle with the rounded table.** Define
   m_N = max_i (ATAN[i] − Σ_{j=i+1}^{N−1} ATAN[j]).
   - The induction behind V1 (4.15) gives |z_N| ≤ m_N units.
   - When (4.16) holds for the rounded table, m_N = ATAN[N−1]. This is the case
     for N = 6 … 14.
   - At N = 16 the rounded table violates (4.16) by one unit for i = 10 … 14,
     so m_16 = 82 units rather than ATAN[15] = 81.
3. **True rotation error.** The hardware rotates by Σ d_i atan(2^−i), while z
   tracks Σ d_i ATAN[i]·u. Therefore
   ε = z_N·u + Σ_i d_i (ATAN[i]·u − atan(2^−i)), which gives
   |ε| ≤ ε_max = m_N·u + Σ_{i<N} |ATAN[i]·u − atan(2^−i)|.
   The second sum is evaluated from the actual table, and it is smaller than
   the V2 bound N·π/2^24.
4. **Gain.** x0 = X0[N]·2^−22 with X0[N] = round(2^22/K_N). The exact-arithmetic
   output magnitude is therefore G_N = K_N·X0[N]·2^−22, and
   |G_N − 1| ≤ K_N·2^−23.
5. **Shift truncation.**
   - Step 0 shifts by zero and is exact.
   - At each step i ≥ 1, `>>>` (floor) errs by less than one LSB (2^−22) per
     component. That is twice the rounding bound V3 (4.26), and the error is
     one-sided before the multiplication by d.
   - Each step adds an error vector of norm below √2·2^−22 (V4 (24) with ε
     replaced by 2^−22).
   - Each later step j scales that vector by at most √(1 + 2^−2j) (V4 (25)).
   - Hence E_dp = Σ_{i=1}^{N−1} √2·2^−22·Π_{j=i+1}^{N−1} √(1 + 2^−2j).
6. **Coefficient rounding.** `rha(·, 6)` to Q2.16 contributes at most 2^−17 per
   coefficient, so at most √2·2^−17 = 1.079e−5 for the vector. The quadrant
   swap/negate is exact (19-bit intermediate).
7. **Coefficient-vector error.**
   E_c = 2 sin(ε_max/2) + |G_N − 1| + E_dp + √2·2^−17.
   The first term is V5.
8. **Park output.** Each output component is the dot product of (x, y) with one
   row of the coefficient matrix. Products and sums are exact, and a single
   rounding to Q2.14 adds at most 2^−15 = 3.052e−5. By Cauchy–Schwarz, the
   per-component error is at most ‖(x, y)‖·E_c + 2^−15, which is at most
   E_c + 2^−15 for vectors of norm ≤ 1. No saturation occurs in this regime.
   This is the **predicted upper bound (UB)**.
9. **Predicted lower bound (LB)** for the unit-axis sweep over all 65,536 codes.
   - We enumerated all 16,384 reduced residual codes through the integer z
     recurrence, with float64 arctangents, to find ε*_N = max |ε|.
   - At that code, at least one coefficient component errs by at least
     (2 sin(ε*_N/2) − |G_N − 1| − E_dp − √2·2^−17)/√2.
   - With a unit axis input, one output equals that coefficient (or its
     negative) up to the output rounding. Hence peak ≥ that value − 2^−15.
   - This is a computation on the design constants, not an RTL measurement.
   - ε*_N reaches 98.3–100 % of ε_max, so the angle term in the UB is not
     loose.

**Error terms (rad or p.u.).** The constant terms are coefficient rounding
√2·2^−17 = 1.079e−5 and output rounding 2^−15 = 3.052e−5.

| N | m_N (units) | ε_max (rad), step 3 | ε*_N enumerated (rad), step 9 | Σ\|ATAN error\| (rad) | \|G_N − 1\| | E_dp (step 5) |
|---|---|---|---|---|---|---|
| 6 | 83416 | 3.1240e−2 | 3.1232e−2 | 3.84e−7 | 1.6e−8 | 1.70e−6 |
| 8 | 20860 | 7.8128e−3 | 7.8124e−3 | 5.53e−7 | 1.27e−7 | 2.38e−6 |
| 10 | 5215 | 1.9538e−3 | 1.9534e−3 | 7.43e−7 | 1.3e−8 | 3.05e−6 |
| 12 | 1304 | 4.8933e−4 | 4.8851e−4 | 9.71e−7 | 1.90e−7 | 3.73e−6 |
| 14 | 326 | 1.2312e−4 | 1.2230e−4 | 1.03e−6 | 1.65e−7 | 4.40e−6 |
| 16 | 82 | 3.1930e−5 | 3.1381e−5 | 1.22e−6 | 1.63e−7 | 5.08e−6 |

**Predicted peak absolute component error.** This applies to vectors of norm
≤ 1 against the float64 oracle. The folded and pipelined engines have identical
predictions.

<!-- BEGIN generated: cordic-table (make report; do not edit) -->
| N | Manifest role | Predicted UB (p.u.) | Predicted LB, unit-axis sweep (p.u.) | Prediction vs 0.01 p.u. target | Measured peak (p.u.), from `results/accuracy` | Within [LB, UB]? |
|---|---|---|---|---|---|---|
| 6 | extension | 3.128e−2 | 2.204e−2 | fail (LB > target) | [3.122e−2](../results/accuracy/prediction_check.csv) (axis sweep), [3.126e−2](../results/accuracy/prediction_check.csv) (all tested); fold6 = pipe6 | [yes](../results/accuracy/prediction_check.csv) (axis sweep in [LB, UB]); all tested <= UB: [yes](../results/accuracy/prediction_check.csv) |
| 8 | extension | 7.857e−3 | 5.484e−3 | pass (UB < target) | [7.795e−3](../results/accuracy/prediction_check.csv) (axis sweep), [7.838e−3](../results/accuracy/prediction_check.csv) (all tested); fold8 = pipe8 | [yes](../results/accuracy/prediction_check.csv) (axis sweep in [LB, UB]); all tested <= UB: [yes](../results/accuracy/prediction_check.csv) |
| 10 | sweep | 1.998e−3 | 1.341e−3 | pass | [1.971e−3](../results/accuracy/prediction_check.csv) (axis sweep), [1.984e−3](../results/accuracy/prediction_check.csv) (all tested); fold10 = pipe10 | [yes](../results/accuracy/prediction_check.csv) (axis sweep in [LB, UB]); all tested <= UB: [yes](../results/accuracy/prediction_check.csv) |
| 12 | extension | 5.346e−4 | 3.045e−4 | pass | [5.135e−4](../results/accuracy/prediction_check.csv) (axis sweep), [5.261e−4](../results/accuracy/prediction_check.csv) (all tested); fold12 = pipe12 | [yes](../results/accuracy/prediction_check.csv) (axis sweep in [LB, UB]); all tested <= UB: [yes](../results/accuracy/prediction_check.csv) |
| 14 | default | 1.690e−4 | 4.51e−5 | pass | [1.566e−4](../results/accuracy/prediction_check.csv) (axis sweep), [1.602e−4](../results/accuracy/prediction_check.csv) (all tested); fold14 = pipe14 | [yes](../results/accuracy/prediction_check.csv) (axis sweep in [LB, UB]); all tested <= UB: [yes](../results/accuracy/prediction_check.csv) |
| 16 | sweep | 7.848e−5 | none (rounding dominates) | pass | [6.649e−5](../results/accuracy/prediction_check.csv) (axis sweep), [6.840e−5](../results/accuracy/prediction_check.csv) (all tested); fold16 = pipe16 | [yes](../results/accuracy/prediction_check.csv) (axis sweep in [LB, UB]); all tested <= UB: [yes](../results/accuracy/prediction_check.csv) |
<!-- END generated: cordic-table -->

What the table predicts:

- **Smallest qualifying iteration count.** N = 8 is the smallest count predicted
  to meet the target. N = 7 is not in the manifest; the same derivation gives
  [1.101e−2, 1.567e−2] for it, i.e. a predicted fail.
- **Small N.** For N ≤ 12 the angle term dominates and roughly halves with each
  added iteration. This matches the one-bit-per-iteration rule of [2] and [3].
- **Large N.** At N = 16 the fixed rounding terms (1.079e−5 + 3.052e−5) make up
  more than half of the UB. The N = 14 peak is predicted to lie in
  [4.5e−5, 1.69e−4] and the N = 16 peak below 7.85e−5. Going from 14 to 16
  iterations can therefore improve the peak by at most 1.69e−4, and possibly
  by much less.
- **Folded versus pipelined.** The two engines should give identical measured
  values. Any difference indicates a defect, because their outputs are
  bit-identical by design.
- **Axis codes.** Unlike the LUT, the CORDIC does not reproduce axis codes
  exactly: θ = 0 runs the full recurrence (`DESIGN.md` §3.5).
- **Comparison with earlier notes.** The research notes contain a slightly
  different budget: 1.99e−3, 1.65e−4 and 7.41e−5 for N = 10, 14 and 16. The
  differences come from three choices made here:
  - we use the rounded-table residual m_N;
  - we exclude the exact step 0 from E_dp;
  - we use the vector norm √2·2^−17 for coefficient rounding, which is needed
    for general unit-disk inputs.

<!-- BEGIN generated: cordic-measured (make report; do not edit) -->
**Measured** (generated by `make report` from `results/`; every number links to its file, and each sentence to its claim in `report/claims.py`): Predicted against measured: an upper bound UB on the peak error of any input of norm <= 1 and a lower bound LB on the peak of the unit-axis sweep, derived from the design constants before the RTL ran, enclose the measured axis-sweep peak in 27 of 27 configurations; the peak over all tested vectors reaches [87.2 %](../results/accuracy/prediction_check.csv) to [100.0 %](../results/accuracy/prediction_check.csv) of UB, and the predicted pass or fail agrees with the measured one in 27 of 27. <sup>[acc.bounds](../report/REPORT.md#claim-acc.bounds)</sup>
<!-- END generated: cordic-measured -->

### 3.3 LUT: phase-truncation bound (our own derivation from first principles)

No source was used for this bound.

1. **Truncation.** A phase code k (16 bits, 2π/65536 per code) is truncated to
   g = k[15 : 14−M], which drops s = 14 − M bits. The reconstructed angle is
   (k − r)·2π/65536 with r = k mod 2^s. The phase error is therefore
   ε = r·2π/65536 ∈ [0, (2^s − 1)·2π/65536] = [0, ε_max].
   - The error is one-sided: the reconstructed angle never leads the true one.
   - For uniformly distributed codes the mean lag is (2^s − 1)/2 codes.
2. **ROM rounding.** Each entry is round(sin(πk/2^(M+1))·2^16), with an error of
   at most 2^−17. The two reads give a coefficient-vector error of at most
   √2·2^−17. The quadrant reflection (`DESIGN.md` §3.4) is exact.
3. **Coefficient-vector error.** The phase term contributes
   ‖(cos φ_q, sin φ_q) − (cos φ, sin φ)‖ = 2 sin(ε/2). Hence
   E_c ≤ 2 sin(ε_max/2) + √2·2^−17.
4. **Park output.** Exactly as in step 8 of Section 3.2,
   UB = 2 sin(ε_max/2) + √2·2^−17 + 2^−15 for vectors of norm ≤ 1.
5. **Lower bound for the unit-axis sweep.** Take k = q·16384 + (2^s − 1).
   - The ROM index is i = 0, which reads the exact entries 0 and 65536 (axes
     are exact, `DESIGN.md` §3.4).
   - With a unit axis input, one output is then exactly 0 while the true value
     is ±sin(ε_max).
   - Hence peak ≥ LB = sin(ε_max).
   - The predicted window [LB, UB] is only about 4.1e−5 wide, so the measured
     peak should sit at its lower edge.

<!-- BEGIN generated: lut-table (make report; do not edit) -->
| Intervals 2^M | M | Dropped bits s | ε_max (rad) | Mean phase lag (° electrical) | Predicted UB (p.u.) | Predicted LB (p.u.) | vs 0.01 target | Logical ROM bits, 2 copies × (2^M + 1) × 17 | Measured peak (p.u.), from `results/accuracy` |
|---|---|---|---|---|---|---|---|---|---|
| 64 | 6 | 8 | 2.4448e−2 | 0.700 | 2.4489e−2 | 2.4445e−2 | fail | 2210 | [2.445e−2](../results/accuracy/prediction_check.csv) (axis sweep, at [0.00](../results/accuracy/prediction_check.csv) of [LB, UB]), [2.448e−2](../results/accuracy/prediction_check.csv) (all tested) |
| 128 | 7 | 7 | 1.2176e−2 | 0.349 | 1.2217e−2 | 1.2176e−2 | fail | 4386 | [1.218e−2](../results/accuracy/prediction_check.csv) (axis sweep, at [0.04](../results/accuracy/prediction_check.csv) of [LB, UB]), [1.221e−2](../results/accuracy/prediction_check.csv) (all tested) |
| 256 | 8 | 6 | 6.0400e−3 | 0.173 | 6.0813e−3 | 6.0400e−3 | pass | 8738 | [6.069e−3](../results/accuracy/prediction_check.csv) (axis sweep, at [0.69](../results/accuracy/prediction_check.csv) of [LB, UB]), [6.078e−3](../results/accuracy/prediction_check.csv) (all tested) |
| 512 | 9 | 5 | 2.9721e−3 | 0.085 | 3.0134e−3 | 2.9721e−3 | pass | 17442 | [3.001e−3](../results/accuracy/prediction_check.csv) (axis sweep, at [0.69](../results/accuracy/prediction_check.csv) of [LB, UB]), [3.012e−3](../results/accuracy/prediction_check.csv) (all tested) |
| 1024 | 10 | 4 | 1.4381e−3 | 0.041 | 1.4794e−3 | 1.4381e−3 | pass | 34850 | [1.475e−3](../results/accuracy/prediction_check.csv) (axis sweep, at [0.89](../results/accuracy/prediction_check.csv) of [LB, UB]), [1.476e−3](../results/accuracy/prediction_check.csv) (all tested) |
<!-- END generated: lut-table -->

<!-- BEGIN generated: lut-measured (make report; do not edit) -->
**Measured** (generated by `make report` from `results/`; every number links to its file, and each sentence to its claim in `report/claims.py`): One prediction failed: the derivation for the table expects the axis-sweep peak at the lower edge LB of its window. It sits there for lut64 and lut128 only; lut256 ([0.693](../results/accuracy/prediction_check.csv)), lut512 ([0.693](../results/accuracy/prediction_check.csv)) and lut1024 ([0.889](../results/accuracy/prediction_check.csv)) lie well inside the window (0 at LB, 1 at UB), because away from the axes the output rounding, up to half an output LSB, adds to the same phase lag. <sup>[acc.lut_edge](../report/REPORT.md#claim-acc.lut_edge)</sup>
<!-- END generated: lut-measured -->

What the table predicts:

- **Smallest qualifying depth.** 256 intervals is the smallest power-of-two depth
  predicted to meet the target. Meeting it requires 2^s − 1 to be at most
  about 103 codes, so s ≤ 6.
- **Dominant term.** Phase truncation dominates. Each doubling of the depth
  halves the error and roughly doubles the logical ROM bits. The 17-bit ROM
  word contributes at most 1.08e−5.
- **Rounding instead of truncating.** Rounding the phase to the nearest grid
  point instead of truncating it would roughly halve ε_max and nearly remove
  the mean lag. The
  brief prescribes truncation, so this is noted only as a design option.
- **At equal accuracy target.** The research question pairs the lowest-cost
  qualifying point of each family. These derivations predict that pair to be
  **LUT with 256 intervals** and **CORDIC with N = 8**.
- **At the default configurations.** The default LUT bound (6.08e−3) is about
  36 times the default CORDIC bound (1.69e−4, N = 14).

<!-- BEGIN generated: prediction-pair (make report; do not edit) -->
**Measured** (generated by `make report` from `results/`; every number links to its file, and each sentence to its claim in `report/claims.py`): Measured: the smallest table depth that meets the target is lut256 and the smallest iteration count fold8 and pipe8, as predicted. By area at the common clock lut256 and pipe8 are the cheapest qualifying table and pipelined CORDIC beyond the area variation, but every qualifying folded CORDIC costs the same within it, because the folded core's area does not depend on N; the predicted N = 8 is therefore not cheaper than a more accurate folded core. <sup>[rw.prediction_pair](../report/REPORT.md#claim-rw.prediction_pair)</sup>
<!-- END generated: prediction-pair -->

### 3.4 How the two tables were computed

The following code reproduces every number in Sections 3.2 and 3.3 from the
committed constants. Run it from the repository root with Python 3.8 or later.

```python
import json, math
C = json.load(open("params/constants.json"))
A, X0, U = C["atan"], C["x0"], 2 * math.pi / 2**24   # U: rad per phase unit
E_COEF, E_OUT = math.sqrt(2) * 2**-17, 2**-15          # Q2.16 coefficient, Q2.14 output
def gain(n): return math.prod(math.sqrt(1 + 4.0**-i) for i in range(n))
def angle_err(n, t):                                   # ideal-arithmetic angle error, residual code t
    z, ang = t << 8, 0.0
    for i in range(n):
        d = 1 if z >= 0 else -1
        z, ang = z - d * A[i], ang + d * math.atan(2.0**-i)
    return abs(t * 2 * math.pi / 65536 - ang)
for n in (6, 8, 10, 12, 14, 16):
    m = max(A[i] - sum(A[i + 1:n]) for i in range(n))
    eps = m * U + sum(abs(A[i] * U - math.atan(2.0**-i)) for i in range(n))
    e_dp = sum(math.sqrt(2) * 2**-22 * gain(n) / gain(i + 1) for i in range(1, n))
    other = abs(gain(n) * X0[n] / 2**22 - 1) + e_dp + E_COEF
    ub = 2 * math.sin(eps / 2) + other + E_OUT
    eps_star = max(angle_err(n, t) for t in range(1 << 14))
    lb = (2 * math.sin(eps_star / 2) - other) / math.sqrt(2) - E_OUT
    print(f"N={n:2d} m={m:5d} eps={eps:.4e} E_dp={e_dp:.4e} UB={ub:.4e} LB={max(lb, 0):.4e}")
for M in (6, 7, 8, 9, 10):
    eps = (2**(14 - M) - 1) * 2 * math.pi / 65536
    print(f"M={M:2d} eps={eps:.4e} UB={2 * math.sin(eps / 2) + E_COEF + E_OUT:.4e} LB={math.sin(eps):.4e}")
```

## 4. Published implementations

The figures below are reported as the sources report them. **They are context,
not a ranking.** None of them is directly comparable with our Design Compiler
result, for five reasons:

1. **Technology and units.** FPGA LUT, FF, CLB, LE and ALM counts and hard
   DSP/RAM blocks do not convert into SAED 32 nm standard-cell area. The one
   ASIC point, [21], is generated custom-cell layout in 40 or 28 nm that
   excludes the ROM. It is not synthesised standard-cell area.
2. **Scope.** The sources measure a CORDIC alone, a transform block or a
   complete FOC loop. Our figure covers a full Park core: trigonometric engine,
   4-multiplier datapath and alignment registers.
3. **Word lengths and iteration counts.** These differ from ours in every case.
4. **Timing.** FPGA place-and-route Fmax, a vendor constraint result and our
   synthesis timing come from different flows.
5. **Pipelining depth.** For example, every row of [4] uses Optimal pipelining,
   not Maximum.

We make no claim that our cores are better or worse than any of these designs.

The units in the tables are FPGA vendor units:

- LUT: look-up-table logic element.
- FF/DFF: flip-flop.
- CLB, LE, ALM: vendor logic-cell units.
- DSP48 or Math block: hard multiplier block.
- BRAM, RAMB, M10K, LSRAM: hard memory blocks.

### 4.1 CORDIC and sin/cos generators alone

| Source | Device / technology | Architecture | Resources | Speed | What is included |
|---|---|---|---|---|---|
| [4] row k7_1_sincos_par32_nb | Kintex-7 xc7k70t, fbv676, speed grade 1; Vivado 2026.2, out-of-context implementation | CORDIC v6.0 Sin_and_Cos, Parallel, Optimal pipelining, 32-bit in/out, Nearest_Even | 3595 LUT, 3620 FF, 0 DSP, 0 BRAM | Fmax 380 MHz | Vendor CORDIC IP only |
| [4] row k7_1_sincos_ser32_nb | as above | Sin_and_Cos, Word_Serial, 32-bit | 661 LUT, 532 FF, 0 DSP, 0 BRAM | Fmax 249 MHz | Vendor CORDIC IP only |
| [4] row k7_1_rot_par16_nb | as above | Rotate, Parallel, 16-bit, Truncate | 1090 LUT, 1056 FF, 0 DSP, 0 BRAM | Fmax 516 MHz | Vendor CORDIC IP rotating (X, Y). The page lists no Compensation_Scaling column, so by its own rule that option is at its default; PG105 states the Rotate default inconsistently (Section 2). |
| [16] "CORDIC comb." | Zynq XC7Z010 (Table 2 says only "FPGA"), 100 MHz clock | Rotation unit, 12 iterations, registers only at inputs and outputs | 641 LUT, 78 FF, 0 RAMB, 0 DSP48 | 30 ns (3 cycles), fMAX 67.8 MHz | Vector rotation only: no multipliers, final gain scaling omitted |
| [16] "CORDIC pipe" | as above | Rotation unit, 12 systolic layers | 641 LUT, 542 FF, 0 RAMB, 0 DSP48 | 130 ns (13 cycles including input capture), fMAX 406.0 MHz | as above |
| [16] "SIN_COS_LUT pipe" | as above | Sine table over [0, π) in one RAMB36 (2048 × 18 bit); cosine by angle offset | 19 LUT, 31 FF, 1 RAMB, 1 DSP48 | 30 ns in Table 2 (the text says 6 cycles), fMAX 621.2 MHz | sin/cos generator only |
| [21] | 40 nm CMOS, generated macro from custom cells | Fully iterative (unrolling factor k = 1), 16-bit, 10 iterations | 1560 µm², 5232 transistors; arctangent ROM excluded | 768 MHz typical / 463 MHz worst case (extracted-netlist simulation); 185 µW at 500 MHz, 0.9 V | CORDIC datapath only |
| [21] | 28 nm CMOS, same macro | as above | 56 % less area than in 40 nm | 876 / 555 MHz; 134 µW at 500 MHz, 0.9 V | as above |
| [21] | same study; the sentence does not restate the node (p. 210, read by us) | Fully unrolled (k = 10) | not given as a number ("significantly smaller than would be expected from ideal scaling") | minimum cycle time 1.2 ns typical / 2 ns worst case | as above |
| [3] Figures 2–3 | Xilinx XC4000E (1998) | Bit-serial iterative, 16-bit, 8 iterations | 21 CLBs | bit rate up to about 90 MHz; about 1.5 µs per result | CORDIC processor |
| [3] Figure 7 | Xilinx XC4013E-2 (1998) | Unrolled and pipelined, 14-bit, 5 iterations, polar-to-Cartesian | about half of a 4013E | 52 MHz clock and data rate | CORDIC processor |

### 4.2 Park and Clarke–Park transform blocks

| Source | Device / technology | Architecture | Resources | Speed | What is included |
|---|---|---|---|---|---|
| [13] Table 4-1 | PolarFire SoC MPFS250T | One math block time-shared by four transforms; start/done handshake | 628 LUT, 368 DFF, 1 Math block, 0 LSRAM, 0 uSRAM | 200 MHz (timing run against a 200 MHz constraint) | Clarke, inverse Clarke, Park and inverse Park, with θ as input; no latency given; the sin/cos method is not documented |
| [13] Table 4-1 | PolarFire MPF300T | as above | 689 LUT, 368 DFF, 1 Math block | 200 MHz | as above |
| [13] Table 4-1 | SmartFusion2 M2S150 | as above | 673 LUT, 370 DFF, 1 Math block | 150 MHz | as above |
| [16] R2S | Zynq XC7Z010, 100 MHz | Clarke plus rotation using the LUT sin/cos and a DSP48 | 76 LUT, 164 FF, 1 RAMB, 1 DSP48 | 120 ns (12 cycles), fMAX 294.5 MHz | Stationary-to-rotating transform |
| [16] S2R | as above | Rotation, inverse Clarke and scaling to the PWM range with saturation | 145 LUT, 256 FF, 1 RAMB, 1 DSP48 (Table 3: 144 LUT) | 140 ns (14 cycles), fMAX 266.5 MHz (Table 3: 275.5 MHz) | Rotating-to-stationary transform; R2S and S2R share one dual-port sine table |
| [17] Table 1 | Cyclone IV EP4CE22F17C6N | CORDIC sin/cos, sequential multiplier and FSM; basic logic only | 6-bit: 484 LE, 212 reg; 8-bit: 580, 262; 10-bit: 706, 315; 12-bit: 825, 368; 14-bit: 918, 418; 16-bit: 1073, 474; 0 memory bits and 0 DSP in every row | Fmax 149.1, 146.1, 140.7, 127.1, 123.4 and 116.4 MHz for those widths | Clarke + Park; no latency given |
| [18] Tabela 1 | Cyclone IV EP4CE115 | as [17], an earlier version | whole block 805 LE, 434 reg; CORDIC component 443 LE, 116 reg; sequential multiplier 152 LE, 128 reg; no memory, no hardware multipliers | 141 cycles per transform; the authors put this at 5.6 % of the controller period for a 50 MHz clock and a 20 kHz rate | Clarke + Park, 16-bit; maximum error 3.81 / 3.31 LSB |
| [19] Table III | Altera FPGA, not named (33,216-LE device) | CORDIC sin/cos (−90°..90°) feeding multipliers | 563 LE, 212 registers, 16 9-bit multiplier elements, 0 memory bits, 1 PLL | "within 4 clock cycles", described as "about 160ns for 24MHz frequency"; the PLL clock is 144 MHz, so the clock is ambiguous | Inverse Park only |

### 4.3 Complete FOC loops

| Source | Device / technology | Architecture | Resources | Speed | What is included |
|---|---|---|---|---|---|
| [1] | SmartFusion2 M2S010 | Sensorless FOC; the PI controller is time-shared over three loops, and the whole loop over six axes | none published; device capacity only (12000 LE, 21 18Kb RAM, 22 DSP) | about 6 µs per FOC loop; six loops in a 50 µs window; clock not stated | Whole Figure 1 chain |
| [14] Table 3 | Part not determinable (the build files name xc7z010-clg400-1 and xck26-sfvc784-2LV-c) | HLS; full-period sin and cos tables in block RAM; four-multiply Park | 5179 LUT, 5019 FF, 67 DSP, 2 BRAM, 0 URAM | 100 MHz, II = 5 (20 M/s) | Clarke, Park, three PID controllers, decoupling, field weakening, inverse Park, inverse Clarke and the sin/cos tables; SVPWM, PWM and QEI are excluded |
| [15] Table 19, fixed point, 16-bit | Cyclone V (part not stated) | DSP Builder, no folding | 1979 ALM, 24 DSP, 2 M10K | latency 0.22 µs | Clarke, Park, two PI controllers, sin/cos, saturation and inverse Park; inverse Clarke runs in software |
| [15] Table 19, fixed point, 16-bit | as above | DSP Builder with folding | 2510 ALM, 1 DSP, 2 M10K | latency 1.99 µs | as above |
| [15] Table 19, floating point | as above | 32-bit: no folding / folding; 26-bit: no folding / folding | 32-bit: 9968 ALM, 31 DSP, 19 M10K / 3840, 4, 1; 26-bit: 8995, 31, 15 / 3634, 4, 3 | 32-bit: 0.99 / 1.77 µs; 26-bit: 0.99 / 1.75 µs | as above |
| [20] Table 6 | Zybo Zynq 7010 | Hand-written VHDL; LUT sin/cos | 6232 LUT, 1751 FF, 1 BRAM (printed as 47.6 %), 24 DSP | computation time 0.22 µs; clock not stated | Current sensing, encoder speed, PI controllers, Clarke, Park, inverse Park and SVPWM |

**Excluded on purpose.** We do not use these as comparison points:

- **Kim [11] implementation figures** (790 LUT, 851 FF, 0.176 W, "230.57 MHz"):
  - the paper does not say which implementation stage the LUT/FF counts come
    from;
  - the power figure is a low-confidence estimate that is 60 % static;
  - the "max. achievable speed" is the reciprocal of a setup slack, not a clock
    period.
- **The second-hand latencies in Mokhtar et al. Table I** (see
  `related_work_unverified.md`).

**What these points do support, qualitatively:**

- **Folding trades area for throughput in the expected direction.**
  - At 32-bit Sin_and_Cos on Kintex-7, [4] Word_Serial uses about 5.4 times
    fewer LUTs and 6.8 times fewer FFs than Parallel. These are our ratios of
    3595/661 and 3620/532. It also runs at a lower Fmax (249 versus 380 MHz)
    and accepts a new input only once per multi-cycle computation.
  - [21] reports about twice the area for k = 2 stages.
  - In [15], folding reduces DSP blocks from 24 to 1 and raises latency from
    0.22 to 1.99 µs. ALMs rise from 1979 to 2510, which the source does not
    explain.
- **Pipeline registers cost flip-flops.** [16]'s pipelined CORDIC has the same
  LUT count as the combinational one (641) but 542 FFs instead of 78, and
  about 6 times the fMAX (406.0 versus 67.8 MHz). [3] notes that these registers are free in FPGA logic cells.
  In our standard-cell flow they are not, and our area measurement shows what
  they cost.
- **A LUT costs little logic on an FPGA.** [16] reports a 33.7-fold reduction in
  LUTs (641 to 19) when the sin/cos come from a block-RAM table. Our ROM is
  lowered to standard-cell logic, so our measurement tests whether that
  ordering survives without a RAM macro.
- **Word length drives cost.** In [17], logic elements grow from 484 to 1073 and
  Fmax falls from 149.1 to 116.4 MHz between 6-bit and 16-bit accuracy.

<!-- BEGIN generated: implementations (make report; do not edit) -->
**Measured** (generated by `make report` from `results/`; every number links to its file, and each sentence to its claim in `report/claims.py`): At the common clock fold14 needs x[0.52](../results/synth/synth_summary.csv) of pipe14's area at II [15](../results/cycle/cycle.csv) against [1](../results/cycle/cycle.csv); rfold14 needs x[0.33](../results/synth/synth_summary.csv) of rpipe14's area at II [15](../results/cycle/cycle.csv) against [1](../results/cycle/cycle.csv). <sup>[rw.folding](../report/REPORT.md#claim-rw.folding)</sup> Pipeline registers are not free in this standard-cell flow: at the common clock pipe14 has [1619](../results/synth/synth_summary.csv) flip-flops against [354](../results/synth/synth_summary.csv) in fold14 and [92.1 %](../results/synth/synth_summary.csv) more area; rpipe14 has [1063](../results/synth/synth_summary.csv) flip-flops against [113](../results/synth/synth_summary.csv) in rfold14 and [205.7 %](../results/synth/synth_summary.csv) more area. <sup>[rw.registers](../report/REPORT.md#claim-rw.registers)</sup> Without a memory macro the sine table is standard-cell logic: lut256's two table copies take [2,599 µm²](../results/synth/synth_summary.csv) of its [17,568 µm²](../results/synth/synth_summary.csv) ([14.8 %](../results/synth/synth_summary.csv)). fold14's area is [7.99 %](figures/area_constraints.csv) above lut256's at [1.900 ns](figures/area_constraints.csv), more than the [2.01 %](figures/area_constraints.csv) by which synthesis spreads identical RTL there; the lead stays resolved up to [3.000 ns](figures/area_constraints.csv) ([7.85 %](figures/area_constraints.csv) against [0.22 %](figures/area_constraints.csv)) and is gone at [4.000 ns](figures/area_constraints.csv) ([2.57 %](figures/area_constraints.csv) against [0.79 %](figures/area_constraints.csv)): the table's area lead over the folded CORDIC depends on the clock constraint. <sup>[rw.rom](../report/REPORT.md#claim-rw.rom)</sup>
<!-- END generated: implementations -->

## 5. Course techniques used

We cite the course textbook [12] by chapter title only. Its chapter numbers
were not printed on any page we opened, and we did not see section contents,
so no formula or definition is attributed to it.

| Technique | Where it is applied | What it trades | Textbook chapter (title verified) | Published parallel |
|---|---|---|---|---|
| **Folding and resource sharing** | Folded CORDIC (`DESIGN.md` §3.5): the N micro-rotations of the unrolled graph run on one `cordic_step` instance. With the load cycle the schedule repeats every N + 1 cycles, so the folding factor is N + 1 = II (load at E, iterations at E+1 … E+N, post-rotation and the next load at E+N+1). One datapath (`DESIGN.md` §3.2) serves both forward and inverse Park, with the mode bit selecting add or subtract; [1] Figure 1 draws two blocks. | Saves N − 1 step instances and their stage registers. Adds input multiplexers on x/y/z (load versus feedback), variable shifters (`>>> cnt`), a counter-indexed arctangent table, and the counter and control logic. II grows from 1 to N + 1. | "Folding" | [1] (time-shared PI controller, six axes multiplexed in time); [13] (one math block for four transforms); [15] (DSP Builder folding: 24 DSP → 1, 0.22 → 1.99 µs); [21] ("multiplexers are required in the feedback time-shared architectures", p. 208); [3] (variable shifters map poorly to FPGAs, author copy p. 6) |
| **Unfolding (unrolling) and pipelining** | Pipelined CORDIC (`DESIGN.md` §3.5): the folded loop is unrolled N times, giving fixed-shift stages with hardwired constants, and a register follows every stage. II falls from N + 1 to 1 while core latency stays at N + 4 in both schedules. | N step instances and about N + 2 stage registers in place of the multiplexers, variable shifters and counter. In an ASIC every register has an area cost. | "Unfolding"; "Pipelining and Parallel Processing" | [2] Parallel with Maximum pipelining (pp. 8, 39); [3] Sec. 4.2; [21] unrolling factor k (Figure 5, p. 210); [16] combinational versus pipelined CORDIC |
| **Cut-set (feed-forward) pipelining of the datapath** | `park_datapath`: D1 registers the four 34-bit products, and D2 registers the sums after rounding and saturation (`DESIGN.md` §3.2). The LUT engine has its own stages: L1 registers the ROM read and L2 the signed coefficients (§3.4). `x`, `y`, `mode`, `valid` and `q` travel with the data as alignment registers. | Each feed-forward register boundary adds one cycle of latency without changing any result, and it shortens the critical path to one multiplier or one add-round-saturate. | "Pipelining and Parallel Processing" | [16] (pipelined versus combinational units on one device) |
| **Loop bound of the folded engine** (our analysis) | The folded loop contains one register, so one micro-rotation plus the load multiplexer sets its minimum clock period. Unlike the feed-forward stages, the loop cannot be cut by adding a register unless independent angles are interleaved. | Clock period of the folded engine versus that of the pipelined one | "Iteration Bound" (contents not checked) | none |
| **Retiming** | Not applied, by hand or by the tool: register positions are fixed by `DESIGN.md` §3, and `syn/dc_synth.tcl` compiles without `-retime` (`results/synth/README.md`, Flow). | — | "Retiming" | none |
| **Word-length selection** | Section 3 of this document quantifies each choice:<br>• coefficient Q2.16: at most √2·2^−17 = 1.08e−5;<br>• internal x/y Q2.22, i.e. 6 guard bits beyond the coefficient: E_dp at most 5.1e−6 at N = 16, where [2]'s automatic rule would use 20 bits;<br>• residual phase of 2^24 units per turn: arctangent-table error at most 1.22e−6 rad;<br>• output Q2.14: one rounding of at most 3.05e−5, fixed by the interface;<br>• ROM depth M: the phase-truncation error halves with each doubling of depth;<br>• iteration count N: the angle term is about 2^−(N−1) rad. | Error against ROM bits, register width and iteration count. Each extra iteration adds one pipeline stage, or one cycle to the folded II. | "Scaling and Roundoff Noise" (closest verified title; "Bit-Level Arithmetic Architectures" is the other arithmetic chapter) | [17] (cost and Fmax against word length, 6–16 bits); [10] (4.21), (4.26); [2] iteration and precision rules (p. 41) |

<!-- BEGIN generated: techniques (make report; do not edit) -->
**Measured** (generated by `make report` from `results/`; every number links to its file, and each sentence to its claim in `report/claims.py`): At one micro-rotation per clock the folded loop does not set the folded CORDIC's clock by itself: the datapath's multiplier stage gives way first in every folded CORDIC, tied with the rotation chain only in fold10; with two or more micro-rotations per clock the rotation chain gives way first in 4 of 4 folded configurations. Synthesis moves no register: its compile command has no retiming option (syn/dc_synth.tcl). <sup>[rw.loop_bound](../report/REPORT.md#claim-rw.loop_bound)</sup> Table depth sets the LUT's error: each doubling of the quarter-wave intervals, from 64 to 1024, divides the peak error by [2.00](../results/accuracy/accuracy_summary.csv) to [2.04](../results/accuracy/accuracy_summary.csv) (phase truncation to the table grid dominates), while the two table copies grow from [714 µm²](../results/synth/synth_summary.csv) to [9,682 µm²](../results/synth/synth_summary.csv) and the core from [15,809 µm²](../results/synth/synth_summary.csv) to [24,733 µm²](../results/synth/synth_summary.csv) at the common clock. <sup>[tech.depth](../report/REPORT.md#claim-tech.depth)</sup> Iteration count, the precision of the angle path: each two more micro-rotations divide the peak error by fold N = 6 to 16: factors [3.99](../results/accuracy/accuracy_summary.csv), [3.95](../results/accuracy/accuracy_summary.csv), [3.77](../results/accuracy/accuracy_summary.csv), [3.28](../results/accuracy/accuracy_summary.csv), [2.34](../results/accuracy/accuracy_summary.csv); rfold N = 8 to 16: factors [3.95](../results/accuracy/accuracy_summary.csv), [3.82](../results/accuracy/accuracy_summary.csv), [3.40](../results/accuracy/accuracy_summary.csv), [2.46](../results/accuracy/accuracy_summary.csv) (the pipelined forms are bit-identical). The factor shrinks because the residual angle falls towards the single output rounding, half an output LSB ([3.051e-05 p.u.](../results/accuracy/accuracy_summary.csv)). <sup>[tech.iterations](../report/REPORT.md#claim-tech.iterations)</sup>
<!-- END generated: techniques -->

The brief asks the final report to link three pairs:

- **Folding ↔ the iterated datapath**: first row of the table.
- **Unfolding/pipelining ↔ II**: second row.
- **Word length and ROM depth ↔ numerical error**: last row, with the predicted
  values from Section 3.

## 6. Reading list for the team

Read the sources in this order. The first three are the brief's architecture
sources.

1. **[1] Microsemi**, Figure 1 on p. 3 (4 pages in total). Where the Park blocks
   and the lookup memory sit in an FOC loop, what the paper leaves unspecified,
   and how the system is time-shared (TDM PI, six axes in 50 µs).
2. **[2] PG105**, pp. 8–9, then pp. 39–43. The two architecture definitions and
   their options: pipelining mode, coarse rotation, rounding, and the iteration
   and precision rules. Read pp. 17–23 only with the caveats in Section 2.
3. **[3] Andraka**, Secs. 3–4 (author copy pp. 2–9). The rotation-mode
   recurrence, gain and quadrant pre-rotation, and the iterative and unrolled
   structures with their FPGA costs.
4. **[12] Parhi**, the chapters "Folding", "Unfolding", "Pipelining and Parallel
   Processing", "Retiming", "Iteration Bound" and "Scaling and Roundoff Noise".
   These supply the vocabulary for the analysis. We verified only the table of
   contents.
5. **[10] Vankka**, Chapter 4, printed pp. 25–30. The error decomposition with
   explicit symbols, and the source of our bound tables. Avoid (4.32).
6. **[11] Kim**, eqs. (16)–(17) and (23)–(25). How angle error becomes vector
   error, and how rounding propagates. It is a preprint.
7. **[16] Milik and Rudnicki**, Secs. 4.3–4.4 and Tables 2–3. The closest
   published analogue: LUT, combinational CORDIC and pipelined CORDIC on one
   device and clock.
8. **[21] Vishnoi and Noll**, Sec. 3. The only ASIC data, and the
   area-throughput trend from iterative to unrolled.
9. **[15] Intel AN 669**, Secs. 9.9.4–9.9.5. Folding applied to an FOC datapath,
   with numbers.
10. **[13] Microchip FOC Transformations.** A current vendor Park core built on
    one shared math block.
11. **[4] AMD utilisation page.** Vendor Word_Serial and Parallel figures at
    32 bits on FPGAs.
12. **[14] AMD Vitis FOC.** A LUT-based FOC in HLS with full-period tables.
13. **[17] and [18] Góra et al.** Cost against word length for a serialised
    CORDIC Park module. [18] is in Polish.
14. **[19] Mokhtar et al.** A small CORDIC-plus-multiplier inverse Park block;
    note the clock ambiguity.
15. **[20] Le et al.** A complete LUT-based FOC loop; use it as context only.

**Abstract only.** Obtain the full texts of [5] Volder, [6] Walther, [7] Hu
(quantisation), [8] Hu (SP Magazine) and [9] Meher et al. through the
university library before citing anything beyond their abstracts. An author
manuscript of [9] is listed by indexing services but could not be fetched here.

**Course AI policy.** The term-project slides allow AI tools for preparing the
presentation. They also require the team to read and analyse the papers
themselves, to list the reference papers, and to add a slide stating which
tools were used and for which parts. This document, the reference list and the
summaries in Section 2 were prepared with an AI assistant. Declare that on the
AI-use slide, and check every quotation against the source before presenting.
