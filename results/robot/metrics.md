# Robot demonstration metrics

Simulated by `python -m robot.run_demo --backend rtl --configs lut256 fold14 pipe14 rfold14 rpipe14 --animate lut256 rfold14 --fault-configs lut256 fold14 pipe14 rfold14 rpipe14` and reported by `python -m robot.report` from `params/robot.json`. Every number below is copied from `metrics.json` in this directory. "Measured" means measured on the simulated closed loop; cycle counts are labelled with their source. `README.md` explains the terms and the findings.

## Tracking and deviation from the float reference (measured)

| Run | Backend | Tracking RMSE (deg) | Tracking peak (deg) | Angle dev. RMS (deg) | Angle dev. peak (deg) | i_q dev. RMS (A) | i_q dev. peak (A) |
|---|---|---|---|---|---|---|---|
| float | float | 0.1639 | 0.3653 | n/a | n/a | n/a | n/a |
| lut256_rtl | rtl | 0.1639 | 0.3653 | 1.866e-05 | 3.896e-05 | 5.337e-05 | 0.0003062 |
| fold14_rtl | rtl | 0.1639 | 0.3653 | 1.116e-05 | 2.4e-05 | 5e-05 | 0.0003185 |
| pipe14_rtl | rtl | 0.1639 | 0.3653 | 1.116e-05 | 2.4e-05 | 5e-05 | 0.0003185 |
| rfold14_rtl | rtl | 0.1639 | 0.3653 | 1.117e-05 | 2.399e-05 | 5.018e-05 | 0.0002759 |
| rpipe14_rtl | rtl | 0.1639 | 0.3653 | 1.117e-05 | 2.399e-05 | 5.018e-05 | 0.0002759 |

Deviation limits (targets, not measurements): angle peak 0.01 deg, i_q peak 0.04 A.

## Pre-render checks

| Run | Two transactions per tick | Finite | Follows command | Lift window max err. (deg) | Return window max err. (deg) | Regenerates bit-identically | Trace file intact | Transactions replay on the model | Scoreboard |
|---|---|---|---|---|---|---|---|---|---|
| float | n/a | pass | pass | 0.188 | 1.631e-05 | pass | pass | n/a | n/a |
| lut256_rtl | pass | pass | pass | 0.188 | 8.085e-06 | pass | pass | pass | pass |
| fold14_rtl | pass | pass | pass | 0.188 | 1.045e-05 | pass | pass | pass | pass |
| pipe14_rtl | pass | pass | pass | 0.188 | 1.045e-05 | pass | pass | pass | pass |
| rfold14_rtl | pass | pass | pass | 0.188 | 1.121e-05 | pass | pass | pass | pass |
| rpipe14_rtl | pass | pass | pass | 0.188 | 1.121e-05 | pass | pass | pass | pass |

Transaction ids: returned by the RTL harness (testbench accepted-transaction index).

Criteria (targets): peak tracking error <= 2 deg; lift completed = within 1 deg of the lift angle for all t in [0.8, 1.2) s; return completed = within 1 deg of 0 for all t in [1.8, 2.0) s. Trace file intact = the file has the SHA-256 the simulation recorded and the loaded trace writes the same bytes again. Transactions replay on the model = every recorded transaction, evaluated again with the integer model of its configuration, returns the recorded output words. Scoreboard = the simulator's complete event log replayed by the regression's scoreboard (RTL runs only).

## RTL cycles and the one-tick transform budget

Budget per tick: 0.0001 s. Cycles per tick = forward latency + inverse latency; software controller time, the turnaround between the two dependent transactions and transfer time are excluded. Missed ticks and the slowest clock meeting the budget use the tick span instead (forward input transfer to inverse output transfer, which includes the turnaround); at that slowest clock the longest span fills the tick exactly. The achieved post-synthesis clock of a configuration is the highest frequency among its rows of the synthesis summary that met timing, counted only for synthesis campaigns of the simulated RTL; budget cycles and times use the period constraint of that row (the frequency column is rounded to 0.1 MHz).

| Run | Cycles per tick | Cycle source | Clock | Clock kind | Clock (MHz) | Budget (cycles) | Missed ticks | Slowest clock meeting budget (kHz) | Period (ns) | Tick span (cycles) |
|---|---|---|---|---|---|---|---|---|---|---|
| lut256_rtl | 8 | RTL simulation | assumed_100MHz | assumed | 100 | 10000 | 0 | 90 | 10 | 9 |
| lut256_rtl | 8 | RTL simulation | achieved_post_synthesis | achieved | 571.4 | 57142.9 | 0 | 90 | 1.750 | 9 |
| fold14_rtl | 36 | RTL simulation | assumed_100MHz | assumed | 100 | 10000 | 0 | 370 | 10 | 37 |
| fold14_rtl | 36 | RTL simulation | achieved_post_synthesis | achieved | 555.6 | 55555.6 | 0 | 370 | 1.800 | 37 |
| pipe14_rtl | 36 | RTL simulation | assumed_100MHz | assumed | 100 | 10000 | 0 | 370 | 10 | 37 |
| pipe14_rtl | 36 | RTL simulation | achieved_post_synthesis | achieved | 555.6 | 55555.6 | 0 | 370 | 1.800 | 37 |
| rfold14_rtl | 32 | RTL simulation | assumed_100MHz | assumed | 100 | 10000 | 0 | 330 | 10 | 33 |
| rfold14_rtl | 32 | RTL simulation | achieved_post_synthesis | achieved | 540.5 | 54054.1 | 0 | 330 | 1.850 | 33 |
| rpipe14_rtl | 32 | RTL simulation | assumed_100MHz | assumed | 100 | 10000 | 0 | 330 | 10 | 33 |
| rpipe14_rtl | 32 | RTL simulation | achieved_post_synthesis | achieved | 540.5 | 54054.1 | 0 | 330 | 1.850 | 33 |

Quantisation clipping (ticks with a saturated input code): lut256_rtl forward 0, inverse 0; fold14_rtl forward 0, inverse 0; pipe14_rtl forward 0, inverse 0; rfold14_rtl forward 0, inverse 0; rpipe14_rtl forward 0, inverse 0.

Synthesis files read (SHA-256): `results/synth/synth_summary.csv` 61a94c1170a90418; `results/synth/rtl_sources.csv` 87fe8875d8c54c30; `results/synth/campaigns.csv` 6130f9a9db86fe8b; `results/synth/achieved_clock.csv` 4991b527fd83fbfa; `results/synth/achieved_clock_extension.csv` 12d1679f8871978e; `results/synth/critical_paths.csv` 1f21d6e0ae24d86c; `results/synth/inputs_ablation.csv` e1c65e51a49cc629; `results/synth/variation.csv` 6dad5926c66f9526; `results/synth/area_common.csv` 57530384afe927d3.

### Same numbers as the synthesis track's tables

The achieved period found above and the cell area at the common clock, against the achieved period of `results/synth/achieved_clock*.csv` and the area of `results/synth/area_common.csv` for the same configuration.

| Config | Achieved period, robot (ns) | Achieved period, synthesis tables (ns) | Area, robot (µm²) | Area, synthesis tables (µm²) | Agree |
|---|---|---|---|---|---|
| lut256 | 1.750 | 1.750 | 17568.47 | 17568.47 | pass |
| fold14 | 1.800 | 1.800 | 18972.10 | 18972.10 | pass |
| pipe14 | 1.800 | 1.800 | 36454.16 | 36454.16 | pass |
| rfold14 | 1.850 | 1.850 | 9057.44 | 9057.44 | pass |
| rpipe14 | 1.850 | 1.850 | 27685.43 | 27685.43 | pass |

## Differences between cores (measured on the recorded traces)

Closed loop: the two runs compared tick by tick. Open loop: the integer model of the second core evaluated on the inputs the first core's run recorded, against that run's outputs (LSB of the Q2.14 output word); differing shares per transaction of the run and, in the second table, per distinct input (phase code and input pair).

| Core A | Core B | Values identical | Cycle stamps identical | First tick words differ | Angle diff. RMS (deg) | Angle diff. peak (deg) | i_q diff. peak (A) | Open loop fwd differing (%) | fwd max (LSB) | inv differing (%) | inv max (LSB) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| lut256 | fold14 | no | no | 2065 | 8.356e-06 | 2.128e-05 | 0.0004314 | 66.61 | 19 | 58.02 | 6 |
| lut256 | pipe14 | no | no | 2065 | 8.356e-06 | 2.128e-05 | 0.0004314 | 66.61 | 19 | 58.02 | 6 |
| lut256 | rfold14 | no | no | 2063 | 8.129e-06 | 2.16e-05 | 0.0004257 | 66.66 | 19 | 57.99 | 6 |
| lut256 | rpipe14 | no | no | 2063 | 8.129e-06 | 2.16e-05 | 0.0004257 | 66.66 | 19 | 57.99 | 6 |
| fold14 | pipe14 | yes | yes | n/a | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| fold14 | rfold14 | no | no | 2063 | 1.715e-06 | 9.224e-06 | 0.0002921 | 0.895 | 1 | 0.435 | 1 |
| fold14 | rpipe14 | no | no | 2063 | 1.715e-06 | 9.224e-06 | 0.0002921 | 0.895 | 1 | 0.435 | 1 |
| pipe14 | rfold14 | no | no | 2063 | 1.715e-06 | 9.224e-06 | 0.0002921 | 0.895 | 1 | 0.435 | 1 |
| pipe14 | rpipe14 | no | no | 2063 | 1.715e-06 | 9.224e-06 | 0.0002921 | 0.895 | 1 | 0.435 | 1 |
| rfold14 | rpipe14 | yes | yes | n/a | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

| Core A | Core B | fwd transactions with zero input (%) | fwd distinct inputs | fwd distinct inputs differing (%) | inv transactions with zero input (%) | inv distinct inputs | inv distinct inputs differing (%) |
|---|---|---|---|---|---|---|---|
| lut256 | fold14 | 21.08 | 9406 | 84.84 | 22.59 | 9049 | 69.42 |
| lut256 | pipe14 | 21.08 | 9406 | 84.84 | 22.59 | 9049 | 69.42 |
| lut256 | rfold14 | 21.08 | 9406 | 84.94 | 22.59 | 9049 | 69.37 |
| lut256 | rpipe14 | 21.08 | 9406 | 84.94 | 22.59 | 9049 | 69.37 |
| fold14 | pipe14 | 21.14 | 9432 | 0 | 22.57 | 9067 | 0 |
| fold14 | rfold14 | 21.14 | 9432 | 1.569 | 22.57 | 9067 | 0.9595 |
| fold14 | rpipe14 | 21.14 | 9432 | 1.569 | 22.57 | 9067 | 0.9595 |
| pipe14 | rfold14 | 21.14 | 9432 | 1.569 | 22.57 | 9067 | 0.9595 |
| pipe14 | rpipe14 | 21.14 | 9432 | 1.569 | 22.57 | 9067 | 0.9595 |
| rfold14 | rpipe14 | 21.14 | 9428 | 0 | 22.52 | 9043 | 0 |

## Fault injection (returned stationary voltages forced to zero)

| Run | Duration (s) | Max angle (deg) | Lift window max err. (deg) | Lift completed | Two transactions per tick | Transactions replay on the model | Expected outcome met | Phase codes used | Ticks with nonzero forward input | Ticks with nonzero inverse input |
|---|---|---|---|---|---|---|---|---|---|---|
| fault_lut256_rtl | 1.2 | 0 | 45 | no | pass | pass | pass | 1 (0) | 0 of 12000 | 9999 of 12000 |
| fault_fold14_rtl | 1.2 | 0 | 45 | no | pass | pass | pass | 1 (0) | 0 of 12000 | 9999 of 12000 |
| fault_pipe14_rtl | 1.2 | 0 | 45 | no | pass | pass | pass | 1 (0) | 0 of 12000 | 9999 of 12000 |
| fault_rfold14_rtl | 1.2 | 0 | 45 | no | pass | pass | pass | 1 (0) | 0 of 12000 | 9999 of 12000 |
| fault_rpipe14_rtl | 1.2 | 0 | 45 | no | pass | pass | pass | 1 (0) | 0 of 12000 | 9999 of 12000 |

## RK4 step-halving (float loop, measured)

Sub-steps used: 10 per tick (h = 1e-05 s); criterion: angle difference to 2x sub-steps <= 1e-06 deg -> pass.

| Sub-steps N | h (s) | vs N | Angle peak diff. (deg) | Speed peak diff. (rad/s) | i_q peak diff. (A) |
|---|---|---|---|---|---|
| 1 | 0.0001 | 2 | 1.83e-10 | 3.15e-10 | 1.06e-09 |
| 2 | 5e-05 | 4 | 1.16e-11 | 1.94e-11 | 6.54e-11 |
| 5 | 2e-05 | 10 | 2.11e-12 | 1.16e-12 | 3.17e-12 |
| 10 | 1e-05 | 20 | 4.23e-12 | 2.33e-12 | 6.35e-12 |

## Current limit, voltage-vector limit and anti-windup (float model, measured)

Across the 6 demo runs above, the current-reference limit was active on 0 ticks and the voltage-vector limit on 0 ticks; the float run peaks at 0.7631 A against the 4 A limit and at 0.9054 V against the 13.86 V vector limit. The limiter exercise (`tuning.json`, scenarios in `params/robot.json`) drives both limits with the frozen gains:

| Scenario | Current-limit ticks | Peak i_q* (A) | Voltage-limit ticks | Peak voltage-command norm (V) | Vector limit (V) | Peak tracking error (deg) | Max angle (deg) | Final angle (deg) |
|---|---|---|---|---|---|---|---|---|
| 90 deg step, 0.5 s | 2276 | 4 | 3 | 13.86 | 13.86 | 90 | 99.46 | 89.73 |
| 1 V bus, with anti-windup, 1.2 s | 2974 | 4 | 3983 | 0.5774 | 0.5774 | 10.08 | 44.81 | 44.81 |
| 1 V bus, anti-windup disabled, 1.2 s | 8202 | 4 | 9705 | 0.5774 | 0.5774 | 22.28 | 67.28 | 28.64 |

## RTL trace against ModelPark trace (tick for tick)

Verdict: all value columns and both sequence ids bit-identical, and all four cycle-stamp columns identical after subtracting one constant start offset. Compared in the simulation step, on the full-precision traces held in memory.

| Config | Values and ids identical | Start offset (cycles) | Stamps identical after offset | Latencies identical | Verdict |
|---|---|---|---|---|---|
| lut256 | pass | 2 | pass | pass | pass |
| fold14 | pass | 2 | pass | pass | pass |
| pipe14 | pass | 2 | pass | pass | pass |
| rfold14 | pass | 2 | pass | pass | pass |
| rpipe14 | pass | 2 | pass | pass | pass |

## Trace columns

| Column | Unit | Format | Meaning |
|---|---|---|---|
| `time_s` | s | 7 significant digits | controller tick time t_k |
| `theta_ref_rad` | rad | lossless float64 | joint-angle reference at t_k |
| `theta_rad` | rad | lossless float64 | measured (simulated) joint angle at t_k; 0 = pointing down |
| `omega_rad_s` | rad/s | 7 significant digits | measured joint speed at t_k |
| `id_ref_a` | A | 7 significant digits | d-axis current reference (always 0) |
| `iq_ref_a` | A | 7 significant digits | q-axis current reference from the position PD, after limiting |
| `id_fb_a` | A | 7 significant digits | i_d returned by the forward transform of the backend |
| `iq_fb_a` | A | 7 significant digits | i_q returned by the forward transform of the backend |
| `id_true_a` | A | 7 significant digits | plant d-axis current at t_k (true angle, float) |
| `iq_true_a` | A | lossless float64 | plant q-axis current at t_k (true angle, float) |
| `vd_cmd_v` | V | 7 significant digits | d-axis voltage command after vector limiting |
| `vq_cmd_v` | V | 7 significant digits | q-axis voltage command after vector limiting |
| `valpha_v` | V | 7 significant digits | stationary voltage returned by the inverse transform (zero under fault injection) |
| `vbeta_v` | V | 7 significant digits | stationary voltage returned by the inverse transform (zero under fault injection) |
| `iq_ref_limited` |  | 0 or 1 | 1 when the current-reference limit was active |
| `v_limited` |  | 0 or 1 | 1 when the voltage-vector limit (anti-windup) was active |
| `theta_code` | code | integer (empty for the float run) | 16-bit electrical phase code sent with both transactions |
| `fwd_input_clip` |  | integer (empty for the float run) | 1 when quantising i_alpha or i_beta saturated |
| `inv_input_clip` |  | integer (empty for the float run) | 1 when quantising v_d or v_q saturated |
| `fwd_seq` |  | integer (empty for the float run) | accepted-transaction index of the forward transform |
| `fwd_accept_cycle` | cycle | integer (empty for the float run) | input transfer edge of the forward transform |
| `fwd_output_cycle` | cycle | integer (empty for the float run) | output transfer edge of the forward transform |
| `inv_seq` |  | integer (empty for the float run) | accepted-transaction index of the inverse transform |
| `inv_accept_cycle` | cycle | integer (empty for the float run) | input transfer edge of the inverse transform |
| `inv_output_cycle` | cycle | integer (empty for the float run) | output transfer edge of the inverse transform |
| `config` |  | text | core configuration (lut256, fold14, pipe14, ...) or float |
| `backend` |  | text | float, model (integer oracle) or rtl (live RTL simulator) |
| `fwd_x_code` | code | integer (empty for the float run) | forward transform input x: i_alpha / 4 A as signed Q2.14 |
| `fwd_y_code` | code | integer (empty for the float run) | forward transform input y: i_beta / 4 A as signed Q2.14 |
| `fwd_u_code` | code | integer (empty for the float run) | forward transform output u (i_d / 4 A, signed Q2.14) returned by the core |
| `fwd_v_code` | code | integer (empty for the float run) | forward transform output v (i_q / 4 A, signed Q2.14) returned by the core |
| `inv_x_code` | code | integer (empty for the float run) | inverse transform input x: v_d / 16 V as signed Q2.14 |
| `inv_y_code` | code | integer (empty for the float run) | inverse transform input y: v_q / 16 V as signed Q2.14 |
| `inv_u_code` | code | integer (empty for the float run) | inverse transform output u (v_alpha / 16 V) returned by the core, also under fault injection |
| `inv_v_code` | code | integer (empty for the float run) | inverse transform output v (v_beta / 16 V) returned by the core, also under fault injection |

All checks passed: **yes**
