# Fixed Point Park Transforms for Robotic Joint Motor Control

## Assignment for the implementation session

Build and verify a reproducible DSP in VLSI Design term project in the Implementation track. This file is the execution brief. Start from the repository you are given, inspect existing work, then implement the RTL, run experiments, synthesize the designs and produce the robot demo and report. All facts needed to begin are here. The accompanying proposal describes planned work. Generate measured results from the implementation.

**Research question.** For a robot joint controller, what do quarter-wave lookup, folded CORDIC and pipelined CORDIC cost at comparable transform accuracy? Does faster sustained throughput benefit a single feedback loop, a stream of independent vectors, or both?

**Boundary.** Implement the forward Park and inverse Park transforms in synthesizable SystemVerilog. Simulate a surface-mounted permanent-magnet synchronous motor (PMSM), its current/position controllers and a one-link arm in software. Inputs to the core are a two-component vector and an electrical angle. A board, motor, encoder, inverter, PWM generator and vendor IP license are unnecessary. Run all three architectures, including the pipeline, in the final comparison.

## 1. Mathematics and interface

Let c = cos(theta_e), s = sin(theta_e). Use the following sign convention throughout.

| Mode | RTL inputs (x, y) | Output 0 | Output 1 |
|---|---|---|---|
| Forward (mode = 0) | stationary current (i_alpha, i_beta) | i_d = x c + y s | i_q = −x s + y c |
| Inverse (mode = 1) | rotating-frame voltage (v_d, v_q) | v_alpha = x c − y s | v_beta = x s + y c |

Implement one top module, `park_core`, with elaboration-time architecture and precision parameters. Only the selected design is synthesized. A runtime mode bit selects forward or inverse for every accepted transaction, using the same hardware for both directions.

| Port | Direction and meaning |
|---|---|
| clk, rst | Inputs. Posedge clock and active-high synchronous reset. Reset wins over acceptance and discards pending work. |
| in_valid, in_ready | Input valid and output ready. Accept on a rising edge when both are high and reset is low. The producer holds all fields stable until accepted. |
| mode, theta, x, y | Input fields. theta is an unsigned full-turn phase code. x and y are signed two’s-complement vectors. |
| out_valid, u, v | Outputs. The sink always accepts valid results. Each valid cycle carries exactly one result, in order. Testbench samples pins on clock edges using one consistent convention. |

Document the exact edge convention with a timing example. Stream the mode, data, valid and angle-dependent signs together through every stage. Gaps are legal. Drive out_valid low after a reset edge and flush pending results. Offer a new request on every available cycle in throughput tests.

### Numeric contract

- Default external phase width A = 16. An integer code k denotes 2πk/65536 radians with wraparound. Code 0x4000 is +90° electrical. Convert mechanical position to electrical angle using the number of pole pairs.
- Inputs and outputs use signed 16-bit words with 14 fractional bits (integer code divided by 16384). Range is [−2, 2 − 2^-14]. Use normalized currents and voltages. Store coefficients with at least 16 fractional bits and enough integer bits to encode +1 exactly. Use the same final coefficient format in every engine (default signed 18 bits, 16 fractional).
- In the common vector datapath retain full-width signed products and an extra carry bit for the sum/difference. Round once after the sum to the output scale, then saturate. Define rounding as round to nearest with half ties away from zero. Extend before sign changes, including negation of the most-negative input. Record widths, binary points and rounding boundaries in the report.
- Use arithmetic right shifts for internal CORDIC micro-rotations and the same shift/truncation rules in the folded and pipelined models. Give internal x/y and residual phase guard bits. A reasonable starting point is 22 fractional bits for x/y and a signed phase accumulator with a full turn of 2^24 internal units. Emit constants and ROM contents from a deterministic script. Encode the output scaling and the treatment of axes in the integer oracle.
- Divide verification into ordinary vectors of norm at most 1 and directed saturation cases. Absolute errors in the main accuracy table are in per-unit (p.u.) component values. Report clipping separately so it cannot hide coefficient error.

## 2. Architectures to build

All three variants instantiate the **same** signed product/sum/round/saturate datapath, able to accept a new vector every clock. A straightforward implementation registers four products and then the two sums and their output quantization. Draw these boundaries and state any extra cycles. Carry x/y/mode through the trigonometric path; include alignment registers or buffering in the full-core resource count.

| Design | Trigonometric engine | Implementation detail to expose |
|---|---|---|
| LUT | Quarter-wave sine ROM; quadrant reflection and sign logic generate sin and cos. | Start with 256 intervals plus both endpoints (257 entries). Truncate phase to the full-circle grid before quadrant reconstruction. Read the two required addresses in one cycle using two ports or replicated ROM. Report logical bits and actual inferred memory/replication separately. |
| Folded CORDIC | One circular rotation stage reused N times per angle, with registered x, y, residual angle and an iteration counter. | For step i use d = +1 if residual ≥ 0, else −1. In parallel update x' = x − d(y >>> i), y' = y + d(x >>> i), z' = z − d atan(2^-i). Preload x with the inverse of the N-stage gain and y with zero. Reduce to the first quadrant, then restore signs. |
| Pipelined CORDIC | Unroll the same N micro-rotations, register every stage and propagate valid. | Use the same constants, widths, axis handling and numerical recurrence as the folded design. With an always-ready sink the full core shall sustain initiation interval II = 1. Expect bit-for-bit agreement with folded outputs at equal N. |

Start both CORDICs at N = 14. For both engines, use the gain for the actual iteration count. Include boundary cases around all four axes. For the comparison to existing work, map the LUT design to the sine/cosine lookup memory in Microsemi’s FOC diagram [1], and map the two CORDIC schedules to the word-serial and parallel families documented in [2, 3]. Label our numbers as measurements of **our RTL implementations of those architecture families**. Cite any vendor figures used and identify exactly what their figures measure.

## 3. Verification and architecture experiments

Develop two oracles. Use an independent float64 matrix rotation with the exact *decoded input codes* for accuracy, and an integer model for each engine for bit-exact RTL checking. Use a scoreboard keyed by accepted transaction order. Keep a persistent simulator process for long streams and feedback tests. Suggested stack: Verilator or Icarus Verilog with cocotb, Python/NumPy and Yosys. Equivalent course tools are fine. Record actual tool versions, commands, parameter sets and seeds.

| Experiment | Stimulus and controls | Required result |
|---|---|---|
| Arithmetic and protocol | Test both modes at 0°, 90°, 180°, 270° and ±1 angle code around each, including wrap. Use zero, signed axes, extrema, mixed signs, alternating modes, bubbles, bursts and a mid-flight reset. Run at least 10,000 seeded random vectors per mode per default architecture. | Zero integer-oracle mismatches, losses, duplicates and stale post-reset results. Check signs explicitly at +90°: forward maps (1,0) to (0,−1), inverse to (0,+1), within the chosen numerical tolerance. Verify saturation against the integer oracle. |
| Accuracy and precision | Sweep all 65,536 phase codes for a unit axis vector in each mode. Add the same seeded unit-disk vectors for all engines. Sweep LUT intervals {64, 256, 1024} and CORDIC iterations {10, 14, 16}. | For each configuration publish max absolute component error and component RMSE against float64. Report worst-case input. Use ≤0.01 p.u. peak component error as the common design target; mark each row pass/fail and compare the lowest-cost qualifying point from each family. Preserve all sweep rows. |
| Cycle behavior | One isolated input, then a stream of at least 1,024 independent accepted inputs. Use the same vector sequence and a continuously ready sink. | Report latency = output transfer edge − input transfer edge. Measure II between successive accepted inputs after startup, plus first-to-last burst duration. Include a waveform labeled with input and output edges. Check LUT and pipelined full-core II = 1. State measured folded II, including any setup cycles. |
| Resource cost | Synthesize the entire core for all designs with identical tool, target, constraints, top-level boundary and DSP/RAM mapping settings. Run the default and accuracy-qualified comparison points. | Publish FF, LUT/logic-cell, DSP and inferred RAM use for FPGA mapping, or cell area by class for a common ASIC library. If only generic synthesis is available, report cell counts by type plus memory bits with an identical script. Document ROM lowering. Quote timing/Fmax only from a constrained timing flow and identify its stage. |
| Workload interpretation | Compare an isolated joint update (Park → software PI → inverse Park) and a continuous stream of independent transforms. | Sum the two nonoverlapping transform latencies for the single-joint hardware contribution; specify excluded controller/transfer time. Use II to explain throughput for independent requests. Convert cycles to time only with a clearly labeled assumed or achieved clock. |

When no configuration meets the accuracy target, show the failing sweep, diagnose the dominant error, extend the precision sweep and rerun. Keep failures visible as experimental findings. Match accuracy target, vector scale, inclusion of registers and synthesis target before making comparative claims. Show a Pareto plot or table of measured cost versus II and accuracy. If technology libraries are unavailable, generic synthesis still supplies a reproducible structural comparison; identify its units.

## 4. Robot demonstration with RTL in the loop

Build a deterministic, offline closed-loop simulation. One rigid link rotates in a vertical plane about a directly driven revolute joint. Use one actual RTL simulator instance per run. A viewer may replay its recorded trace. A software-only run provides the floating-point control reference.

1. At the control tick, observe the simulated mechanical angle, speed and stationary currents. Quantize normalized i_alpha and i_beta and send a forward transaction at the measured electrical angle. Wait for out_valid. Decode i_d and i_q in amperes.
2. A position PD controller produces an i_q reference with current limiting; set i_d reference to zero. Software d/q current PI controllers use the **returned RTL current measurements** to compute v_d and v_q. Limit the voltage vector and apply anti-windup. Record gains and scaling.
3. Quantize the voltage command, send an inverse transaction, and use its two returned stationary voltages to drive the motor plant. The independent plant may use floating-point transforms and the true electrical angle. Integrate motor current, torque and rigid-body motion. Feed the updated state back at the next sample.
4. Run the float loop and each RTL configuration with identical parameters, initial state and reference. Use a shared sample-and-hold policy. In the default demo apply completed commands on a fixed control schedule, counting RTL cycles separately. Include the modeled delay explicitly if you later claim a latency-induced mechanical effect.

**Reproducible starting fixture.** Use SI units. Sample the controllers at 10 kHz. Start at rest pointing down, command a smooth 0°→45° lift, hold, then return. Suggested 2 s trajectory: hold 0° to 0.2 s, lift over 0.4 s with a half-cosine, hold to 1.2 s, return over 0.4 s, then settle. Start with pole pairs p = 4, R = 0.6 Ω, Ld = Lq = 1.8 mH, magnet flux linkage ψ = 0.05 Wb, total inertia J = 0.008 kg·m², viscous damping b = 0.02 N·m·s/rad, link mass 0.15 kg and center-of-mass distance 0.10 m. Use a 24 V DC bus, 4 A current-reference limit, 4 A and 16 V as per-unit bases. Clip the commanded voltage vector norm to Vdc/√3. Tune gains once on the float model and freeze them for the RTL runs. Document actual values and the integration step.

For an amplitude-invariant Park convention use ωe = pωm, L·di_d/dt = v_d − R i_d + ωe L i_q, L·di_q/dt = v_q − R i_q − ωe(L i_d + ψ), and torque = 1.5 p ψ i_q. With zero angle pointing down, J·dωm/dt = torque − bωm − mgℓ sin(theta_m), and dtheta_m/dt = ωm. Derive the plant’s stationary current measurements from its state independently of the RTL model.

**Demo outputs.** Save a playable MP4 or GIF with a target arm outline, measured simulated joint angle, time and synchronized i_q trace. Use the independent float run as an overlay or second panel. Record CSV per controller tick containing time, reference and measured angle, current reference/feedback, command voltages, both RTL transaction IDs or cycle stamps and architecture. Report joint-angle tracking RMSE, peak deviation from float and missed transform budgets under any declared clock assumption. Before rendering, check that there are two completed RTL transactions per tick, signals stay finite, the motion follows the command, and float/RTL traces can be regenerated. As an integration test, zero the returned stationary voltages in a short run and verify that the arm no longer completes the commanded lift.

## 5. Execution order and acceptance

1. Establish runnable tools, dependency versions and common commands. Build the float model, integer formats and known-angle tests, then implement the LUT core first.
2. Implement folded CORDIC and verify arithmetic; unroll it into the pipelined version. Run reset, mixed-mode, burst, precision and bit-equivalence regressions.
3. Run the same synthesis script and export measurements. Create architecture diagrams showing registers, feedback reuse and data alignment. Explain the differences between observed latency, II and hardware cost.
4. Integrate the validated core into the robot loop, generate the animation and write a concise report linking each headline claim to a CSV or log.

Provide reproducible commands in the README (for example `make test`, `make sweep`, `make synth`, `make demo`, `make report`). Ship RTL, generated-constant scripts, simulation models, tests, synthesis scripts, parameter manifest, measurements, representative waveform, animation and final report. A clean run must regenerate results without hand editing. Record failures, missing optional timing reports and exact synthesis limitations. Keep measured values separate from estimates and targets.

The course requires experimental implementation results, use of class design techniques and comparison to existing architectures. In the final report explicitly connect folding/resource sharing to the iterated datapath, unfolding/pipelining to II, and word length or ROM depth to numerical error. Use the robot trace to interpret these engineering tradeoffs.

## Architecture sources

1. Microsemi, *Microsemi Motor Control Solutions*, June 2014, Fig. 1. The SmartFusion2 FOC diagram identifies the Park blocks and sine/cosine lookup memory. [White paper](https://ww1.microchip.com/downloads/aemdocuments/documents/fpga/ProductDocuments/SupportingCollateral/motor_control_solutions_wp.pdf)
2. Xilinx, *CORDIC v6.0 LogiCORE IP Product Guide*, PG105, August 2021, pp. 8–9. Documents word-serial and parallel schedules. [Product guide](https://www.amd.com/content/dam/xilinx/support/documents/ip_documentation/cordic/v6_0/pg105-cordic.pdf)
3. Ray Andraka, “A Survey of CORDIC Algorithms for FPGA Based Computers,” ACM/SIGDA FPGA ’98, pp. 191–200. [DOI 10.1145/275107.275139](https://doi.org/10.1145/275107.275139)
