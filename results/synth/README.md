# Synthesis and timing results

Resource cost and clock of `park_core` (SPEC.md section 3, "Resource cost"; docs/DESIGN.md section 9): all 43 configurations of `params/manifest.json` (the 17 rows of the brief and the 26 arch-extension rows) and four ablation variants (the folded cores without their coefficient hold, the rotator cores without constraints on their input paths), synthesised to the SAED 32 nm RVT standard-cell library with Synopsys Design Compiler, one script and one set of constraints. Every number below is generated from a CSV file in this directory, which is named with each table; areas are DC cell areas in um^2.

**What is measured and what is not.** Cell areas, cell and flip-flop counts, slacks, path delays and critical paths are measured: DC reports them for the synthesised netlist. Columns starting with `est_` are DC's vectorless power *estimates*, not measurements. Targets are the clock constraints given to DC (`period_constraint_ns`, also for runs that fail them). Cycle counts (latency, initiation interval II) are those the regression observed in RTL simulation (`results/tests/summary_vcs.csv`), which equal the design contract of docs/DESIGN.md table 9.3; products such as time per transform = II x period are arithmetic on these measured values. **Every timing number belongs to one stage: post-synthesis, pre-layout static timing on the NLDM slow corner ss0p95v125c, ideal clock network, wire-load model ForQA in top mode, best_case_tree interconnect (net capacitance only, no wire RC delay).** No layout is involved here (results/pnr is the place-and-route track).

Questions answered below, each with a table and a figure: 1. area at one common clock; 2. the achieved clock and time per transform of every configuration; 3. what limits each clock; 4. whether unfolding the micro-rotations pays; 5. what the coefficient hold of the folded cores costs; 6. checks; 7. the gate-level netlists of the regression.

## Flow

`syn/dc_synth.tcl` synthesises one configuration at one clock period; `syn/run_synth.py` runs campaigns of them as parallel `dc_shell` processes, each in its own directory `build/syn/<campaign>/<config>_<period>ps/`; `syn/parse_reports.py` turns the reports into `synth_summary.csv` and the other per-run files, `syn/check_synth.py` runs the checks, `syn/analyse_synth.py` writes the tables of the questions, `syn/plot_synth.py` the figures and `syn/write_readme.py` this file. `make synth` runs all of it (hours), `make synth-report` only the report steps. Tool, library, settings and the exact commands are in `flow_record.txt`.

| Setting | Value, identical for every run |
|---|---|
| Tool | Design Compiler V-2023.12, `compile_ultra -no_autoungroup` |
| Target and link library | `$SAED32_ROOT/lib/stdcell_rvt/db_nldm/saed32rvt_ss0p95v125c.db` only (slow-slow, 0.95 V, 125 C), analysed into a fresh run-local alib before compile (`alib_analyze_libs`) |
| Synthetic library | `dw_foundation.sldb` (DesignWare Foundation, built from the same standard cells) |
| Memories | none: no SRAM/ROM macro library is linked; the sine ROM becomes standard-cell logic |
| Hierarchy | kept (`-no_autoungroup`): `u_dp`, `u_trig` (with `u_rom_a`, `u_rom_b`) or `u_rot` stay separate instances; boundary optimisation on |
| Not used | register retiming (no `-retime`), clock-gating insertion, scan |
| Clock | one clock `clk`; setup uncertainty 0.05 ns; clock transition 0.05 ns; ideal network |
| Inputs | input delay 0.20 x period, driving cell `NBUFFX2_RVT` (every input except `clk`) |
| Outputs | output delay 0.20 x period, load 4 x `DFFX1_RVT/D` |
| Wire load | `ForQA (top)`, `auto_wire_load_selection false` |
| Interconnect | `best_case_tree`: a net adds wire-load capacitance to its driver's load but no resistance |
| Leakage optimisation | DC default, left on (goal `max_leakage_power` 0, PWR-850) |
| Gate equivalent | NAND2X0_RVT (1.524864 um2) |
| Ablation variables | `HOLD_COEF = 0` (`-hold0` runs) and `CONSTRAIN_INPUTS = 0` (`-inputs0` runs: every path from a data input declared false); off in every other run |

Every campaign ran a copy of `syn/dc_synth.tcl` taken when it started; `flow_sources.csv` holds its SHA-256 per campaign, equal to the committed file for every campaign. `rtl_sources.csv` holds the SHA-256 of every RTL file each campaign synthesised.

**Wire-load model.** The library's default model is `ForQA`; with DC's automatic area-based selection (`wire_load_models.csv`) lut256 (17,568 um^2 at the common clock) would be timed with model `35000` and pipe14 (36,454 um^2) with `70000`, so differently sized designs would get different wire models. Every run therefore uses `ForQA` for every net; it is also the only model whose wire capacitance is of the order of a pin load (column `net_cap_fanout4_ff`).

**Constraints.** The input and output delays model a core embedded between registers of a larger controller, with 20 % of the cycle spent outside the core on each side; tying them to the period keeps that share equal across a ladder. The input delay matters for the rotator cores, which scale their inputs before the first register (section 3).

**Reports added for the architecture questions** (queries that do not modify the design; the compiled netlist is the one the script compiled before they were added): the worst path of each path class (`timing_{reg2reg,in2reg,reg2out,in2out}.rpt`), every register bit after elaboration (`registers_elab.rpt`) and in the mapped netlist with its cell and whether its output feeds back to its input (`registers.rpt`), and the combinational area of logic cones the hierarchy does not separate (`cones.rpt`: the cells inside `u_dp` in the fan-in of the datapath's product registers, i.e. the four multipliers, and the same fan-in without that restriction; the logic between the x/y pins and the first registers, i.e. the rotators' gain-compensation constant multipliers; and others). Every report that existed before is unchanged; `report_constraint -all_violators` (`constraints.rpt`) lists every endpoint that fails its setup check, which section 3 sorts into pipeline stages.

## Campaigns

| Campaign | Finished runs | Launched | Job limit | Peak | License retries | Failed | Wall time (first start to last end) | Sum of run wall times | Shared pool |
|---|---|---|---|---|---|---|---|---|---|
| sweep | 255 | 255 | 8 | 8 | 0 | 0 | 10,077 s | 79,402 s | sweep common hold inputs extension xinit |
| extension | 228 | 228 | 8 | 8 | 0 | 0 | 18,629 s | 109,118 s | sweep common hold inputs extension xinit |
| inputs | 29 | 29 | 8 | 8 | 0 | 0 | 3,049 s | 6,677 s | sweep common hold inputs extension xinit |
| hold | 21 | 21 | 8 | 8 | 0 | 0 | 1,533 s | 4,598 s | sweep common hold inputs extension xinit |
| common | 27 | 27 | 8 | 8 | 0 | 0 | 1,372 s | 6,202 s | sweep common hold inputs extension xinit |
| xinit | 1 | 1 | 8 | 1 | 0 | 0 | 470 s | 470 s | sweep common hold inputs extension xinit; xinit netlists |
| netlists | 6 | 6 | 8 | 7 | 0 | 0 | 454 s | 1,652 s | netlists; xinit netlists |

(`campaigns.csv`.) Campaigns named on one command line share one pool of `dc_shell` processes, so their wall times overlap; the sum of run wall times is the work each campaign took. `make synth` runs `python syn/run_synth.py sweep common hold inputs extension xinit --jobs $(JOBS)` then `python syn/run_synth.py netlists --jobs $(JOBS)`; `make netlists` runs `python syn/run_synth.py xinit netlists --jobs $(JOBS)` (Makefile). Column *Shared pool* lists the campaigns of each command line that ran a campaign, separated by `;` when more than one did (here: sweep common hold inputs extension xinit; xinit netlists; netlists).

- **sweep**: the 17 configurations of the brief over the ladder 5.0, 4.0, 3.0, 2.5, 2.2, 2.0, 1.9, 1.8, 1.7, 1.6, 1.5, 1.4, 1.2, 1.0 ns; then each configuration's ladder is refined (on a 10 ps grid) until its smallest passing period and the largest failing period below it are within 5 % of each other (`achieved_clock.csv`).
- **extension**: the 26 arch-extension rows; each walks the same ladder downwards from 5.0 ns and stops two failing points below its smallest passing period (a row that fails at 5.0 ns is tried at 1.5 times its largest period until one passes), then refines like the sweep (`achieved_clock_extension.csv`).
- **inputs** and **hold**: the ablation variants rfold14-inputs0, rpipe14-inputs0, fold14-hold0 and rfold14-hold0, walked like the extension; the hold variants also at the common clock, with netlists (`achieved_clock_ablation.csv`).
- **common**: every UNROLL = 1 row (27) at one period, with netlists. Rule: largest achieved period of the UNROLL = 1 rows (sweep and extension campaigns), then the larger ladder periods until every one of them meets one. Attempts: 1900ps:ok. **The common clock is 1.900 ns.**
- **xinit**: fold14u4's netlist at its achieved period, for the gate-level check of section 7, handed to the regression with a start from registers at 0.
- **netlists**: the gate-level netlists of the regression (section 7).

"Achieved period" is the smallest ladder period with non-negative worst slack; the true limit lies between it and the first failing period below (`first_fail_below_ns`, `bracket_pct`).

## 1. Area at the common clock (1.900 ns)

| Config | Area | Comb. excl. buf/inv | Buf/inv | Seq. | FF | Cells | Four multipliers (share) | Sine ROMs | Engine excl. ROM | Datapath u_dp | Rotator u_rot | Rotator input scaling | Slack (ns) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| lut64 | 15809.03 | 12684.84 | 1071.73 | 2052.47 | 310 | 5071 | 10015.82 (63.4 %) | 713.64 | 1591.45 | 13503.94 | 0.00 |  | 0.000 |
| **lut256** | 17568.47 | 14271.46 | 1244.54 | 2052.47 | 310 | 5913 | 9816.57 (55.9 %) | 2599.13 | 1626.52 | 13339.00 | 0.00 |  | 0.000 |
| lut1024 | 24733.04 | 20834.47 | 1841.02 | 2057.55 | 311 | 9169 | 9845.54 (39.8 %) | 9682.38 | 1656.00 | 13394.66 | 0.00 |  | 0.000 |
| fold10 | 19149.50 | 15445.60 | 1352.05 | 2351.85 | 354 | 6295 | 10041.23 (52.4 %) |  | 5552.03 | 13597.47 | 0.00 |  | 0.000 |
| **fold14** | 18972.10 | 15324.12 | 1294.61 | 2353.37 | 354 | 6198 | 9894.08 (52.2 %) |  | 5535.51 | 13436.59 | 0.00 |  | 0.001 |
| fold16 | 19031.07 | 15367.07 | 1316.21 | 2347.78 | 354 | 6240 | 9899.16 (52.0 %) |  | 5592.95 | 13438.12 | 0.00 |  | 0.000 |
| pipe10 | 29279.68 | 19579.00 | 1867.45 | 7833.23 | 1184 | 8837 | 9969.05 (34.0 %) |  | 15813.09 | 13466.58 | 0.00 |  | 0.000 |
| **pipe14** | 36454.16 | 23422.16 | 2323.38 | 10708.61 | 1619 | 10957 | 9834.86 (27.0 %) |  | 23071.19 | 13382.97 | 0.00 |  | 0.000 |
| pipe16 | 40226.67 | 25495.98 | 2573.46 | 12157.23 | 1838 | 12123 | 9834.36 (24.4 %) |  | 26843.96 | 13382.71 | 0.00 |  | 0.001 |
| lut128 | 16308.93 | 13150.17 | 1106.29 | 2052.47 | 310 | 5375 | 9819.62 (60.2 %) | 1324.85 | 1604.67 | 13376.87 | 0.00 |  | 0.000 |
| lut512 | 20470.03 | 17023.33 | 1388.64 | 2058.06 | 311 | 7181 | 9863.58 (48.2 %) | 5428.52 | 1623.47 | 13411.69 | 0.00 |  | 0.000 |
| fold6 | 18961.94 | 15280.15 | 1338.58 | 2343.21 | 353 | 6252 | 9984.30 (52.7 %) |  | 5456.73 | 13505.21 | 0.00 |  | 0.001 |
| fold8 | 19030.30 | 15347.25 | 1340.36 | 2342.70 | 353 | 6279 | 10036.65 (52.7 %) |  | 5439.44 | 13590.86 | 0.00 |  | 0.000 |
| fold12 | 18936.52 | 15286.76 | 1298.93 | 2350.83 | 354 | 6200 | 9844.52 (52.0 %) |  | 5535.26 | 13398.73 | 0.00 |  | 0.000 |
| pipe6 | 21573.01 | 15258.30 | 1344.17 | 4970.55 | 751 | 6488 | 9971.59 (46.2 %) |  | 8092.96 | 13480.05 | 0.00 |  | 0.001 |
| pipe8 | 25572.73 | 17542.29 | 1591.45 | 6438.99 | 973 | 7682 | 9900.43 (38.7 %) |  | 12178.58 | 13394.15 | 0.00 |  | 0.000 |
| pipe12 | 32981.03 | 21531.08 | 2163.02 | 9286.93 | 1404 | 9955 | 9976.93 (30.3 %) |  | 19489.80 | 13491.23 | 0.00 |  | 0.000 |
| rfold8 | 9203.32 | 7439.05 | 1020.13 | 744.13 | 112 | 3502 | 0 |  | 0.00 | 0.00 | 9203.32 | 4791.63 | 0.000 |
| rfold10 | 9058.96 | 7274.11 | 1033.10 | 751.76 | 113 | 3422 | 0 |  | 0.00 | 0.00 | 9058.96 | 4562.65 | 0.000 |
| rfold12 | 8732.64 | 7075.11 | 906.28 | 751.25 | 113 | 3332 | 0 |  | 0.00 | 0.00 | 8732.64 | 4036.06 | 0.000 |
| **rfold14** | 9057.44 | 7264.71 | 1040.97 | 751.76 | 113 | 3455 | 0 |  | 0.00 | 0.00 | 9057.44 | 4513.09 | 0.000 |
| rfold16 | 9051.08 | 7304.86 | 992.94 | 753.28 | 113 | 3416 | 0 |  | 0.00 | 0.00 | 9051.08 | 4533.17 | 0.000 |
| rpipe8 | 17980.18 | 12308.70 | 1555.36 | 4116.12 | 622 | 5962 | 0 |  | 0.00 | 0.00 | 17976.37 | 4676.76 | 0.000 |
| rpipe10 | 21101.07 | 14180.73 | 1825.77 | 5094.57 | 770 | 6998 | 0 |  | 0.00 | 0.00 | 21101.07 | 4375.34 | 0.000 |
| rpipe12 | 24073.79 | 16067.75 | 1952.33 | 6053.71 | 915 | 7937 | 0 |  | 0.00 | 0.00 | 24073.79 | 4016.24 | 0.000 |
| **rpipe14** | 27685.43 | 18339.54 | 2312.20 | 7033.69 | 1063 | 9136 | 0 |  | 0.00 | 0.00 | 27681.62 | 4476.24 | 0.000 |
| rpipe16 | 30867.57 | 20320.59 | 2513.99 | 8032.98 | 1214 | 10160 | 0 |  | 0.00 | 0.00 | 30867.57 | 4357.55 | 0.000 |

(`area_common.csv`; every run met the common clock. Areas in um^2. "Four multipliers" is the combinational area of the cells inside `u_dp` in the fan-in cone of the datapath's four product registers; the same cone without the restriction to `u_dp` also holds 69.13 to 84.88 um^2 of buffers on the coefficient register's outputs inside the engine (column `area_operand_buffers_outside_dp_um2`). "Rotator input scaling" is the combinational area between the x/y pins and the first registers, i.e. the two gain-compensation constant multipliers, their rounding, the quarter turn and the load multiplexers of the rotator. Blocks: sine ROMs = table, engine = `u_trig` without the ROMs, datapath = `u_dp`, rotator = `u_rot`; the remainder at top level is at most 6.35 um^2.)

- **The four 16 x 18 multipliers** take 9,817 to 10,041 um^2 in the 17 configurations with the datapath, 24.4 % to 63.4 % of the core; lut256 55.9 %, fold14 52.2 % and pipe14 27.0 %. The whole datapath `u_dp` is 33.3 % to 85.4 % of these cores.
- **rfold14 against fold14** (folded): 9,057.44 against 18,972.10 um^2, -52.3 %. The rotator removes the datapath (13,436.59 um^2, of it 9,894.08 um^2 multipliers) and the coefficient engine (5,535.51 um^2), and adds the rotator (9,057.44 um^2), of which 4,513.09 um^2 lie between the x/y pins and the first register (gain compensation, quarter turn, load). Flip-flops 354 -> 113.
- **rpipe14 against pipe14** (pipelined): 27,685.43 against 36,454.16 um^2, -24.1 %. The rotator removes the datapath (13,382.97 um^2, of it 9,834.86 um^2 multipliers) and the coefficient engine (23,071.19 um^2), and adds the rotator (27,681.62 um^2), of which 4,476.24 um^2 lie between the x/y pins and the first register (gain compensation, quarter turn, load). Flip-flops 1619 -> 1063.

| Schedule | N | Datapath core | Rotator core | Area change | Removed: datapath (multipliers) | Removed: engine | Added: rotator (input scaling) | FF | Cells |
|---|---|---|---|---|---|---|---|---|---|
| folded | 8 | fold8 19030.30 | rfold8 9203.32 | -9826.98 (-51.6 %) | 13590.86 (10036.65) | 5439.44 | 9203.32 (4791.63) | 353 -> 112 | 6279 -> 3502 |
| folded | 10 | fold10 19149.50 | rfold10 9058.96 | -10090.54 (-52.7 %) | 13597.47 (10041.23) | 5552.03 | 9058.96 (4562.65) | 354 -> 113 | 6295 -> 3422 |
| folded | 12 | fold12 18936.52 | rfold12 8732.64 | -10203.88 (-53.9 %) | 13398.73 (9844.52) | 5535.26 | 8732.64 (4036.06) | 354 -> 113 | 6200 -> 3332 |
| folded | 14 | fold14 18972.10 | rfold14 9057.44 | -9914.66 (-52.3 %) | 13436.59 (9894.08) | 5535.51 | 9057.44 (4513.09) | 354 -> 113 | 6198 -> 3455 |
| folded | 16 | fold16 19031.07 | rfold16 9051.08 | -9979.99 (-52.4 %) | 13438.12 (9899.16) | 5592.95 | 9051.08 (4533.17) | 354 -> 113 | 6240 -> 3416 |
| pipelined | 8 | pipe8 25572.73 | rpipe8 17980.18 | -7592.55 (-29.7 %) | 13394.15 (9900.43) | 12178.58 | 17976.37 (4676.76) | 973 -> 622 | 7682 -> 5962 |
| pipelined | 10 | pipe10 29279.68 | rpipe10 21101.07 | -8178.61 (-27.9 %) | 13466.58 (9969.05) | 15813.09 | 21101.07 (4375.34) | 1184 -> 770 | 8837 -> 6998 |
| pipelined | 12 | pipe12 32981.03 | rpipe12 24073.79 | -8907.24 (-27.0 %) | 13491.23 (9976.93) | 19489.80 | 24073.79 (4016.24) | 1404 -> 915 | 9955 -> 7937 |
| pipelined | 14 | pipe14 36454.16 | rpipe14 27685.43 | -8768.73 (-24.1 %) | 13382.97 (9834.86) | 23071.19 | 27681.62 (4476.24) | 1619 -> 1063 | 10957 -> 9136 |
| pipelined | 16 | pipe16 40226.67 | rpipe16 30867.57 | -9359.10 (-23.3 %) | 13382.71 (9834.36) | 26843.96 | 30867.57 (4357.55) | 1838 -> 1214 | 12123 -> 10160 |

(`rotator_vs_datapath.csv`, common clock.) The rotator's word is one bit wider (x, y of 25 bits against 24, docs/DESIGN.md 9.2), but a pipelined rotator stage carries only x, y, z and valid (75 bits), where a pipelined CORDIC stage also carries the 35-bit tag of the transaction (quadrant, mode, x, y) beside x, y, z and valid (108 bits; register inventory in section 6).

| Family | N | Folded | Pipelined | Pipelined / folded area | FF | II | II x common period (ns) | Area x (II x period) (um^2 ns) |
|---|---|---|---|---|---|---|---|---|
| cordic | 6 | fold6 18961.94 | pipe6 21573.01 | 1.14 | 353 / 751 | 7 / 1 | 13.300 / 1.900 | 252194 / 40989 |
| cordic | 8 | fold8 19030.30 | pipe8 25572.73 | 1.34 | 353 / 973 | 9 / 1 | 17.100 / 1.900 | 325418 / 48588 |
| cordic | 10 | fold10 19149.50 | pipe10 29279.68 | 1.53 | 354 / 1184 | 11 / 1 | 20.900 / 1.900 | 400225 / 55631 |
| cordic | 12 | fold12 18936.52 | pipe12 32981.03 | 1.74 | 354 / 1404 | 13 / 1 | 24.700 / 1.900 | 467732 / 62664 |
| cordic | 14 | fold14 18972.10 | pipe14 36454.16 | 1.92 | 354 / 1619 | 15 / 1 | 28.500 / 1.900 | 540705 / 69263 |
| cordic | 16 | fold16 19031.07 | pipe16 40226.67 | 2.11 | 354 / 1838 | 17 / 1 | 32.300 / 1.900 | 614704 / 76431 |
| rotator | 8 | rfold8 9203.32 | rpipe8 17980.18 | 1.95 | 112 / 622 | 9 / 1 | 17.100 / 1.900 | 157377 / 34162 |
| rotator | 10 | rfold10 9058.96 | rpipe10 21101.07 | 2.33 | 113 / 770 | 11 / 1 | 20.900 / 1.900 | 189332 / 40092 |
| rotator | 12 | rfold12 8732.64 | rpipe12 24073.79 | 2.76 | 113 / 915 | 13 / 1 | 24.700 / 1.900 | 215696 / 45740 |
| rotator | 14 | rfold14 9057.44 | rpipe14 27685.43 | 3.06 | 113 / 1063 | 15 / 1 | 28.500 / 1.900 | 258137 / 52602 |
| rotator | 16 | rfold16 9051.08 | rpipe16 30867.57 | 3.41 | 113 / 1214 | 17 / 1 | 32.300 / 1.900 | 292350 / 58648 |

(`fold_vs_pipe.csv`; folded / pipelined, at the common clock.)

![Area at the common clock](area_common.png)

## 2. Every configuration at its own achieved clock

| Config | U | Latency (cycles) | II (cycles) | Achieved period (ns) | MHz | First fail below (ns) | Area (um^2) | FF | Time per transform II x P (ns) | Latency (ns) | Throughput (M transforms/s) | Area x time (um^2 ns) | Fails first (section 3) | Pareto |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| lut64 |  | 4 | 1 | 1.750 | 571.4 | 1.700 | 16439.30 | 310 | 1.750 | 7.000 | 571.4 | 28769 | multiplier stage | yes |
| **lut256** |  | 4 | 1 | 1.750 | 571.4 | 1.700 | 18318.70 | 310 | 1.750 | 7.000 | 571.4 | 32058 | multiplier stage = LUT ROM read |  |
| lut1024 |  | 4 | 1 | 1.800 | 555.6 | 1.750 | 25510.97 | 311 | 1.800 | 7.200 | 555.6 | 45920 | multiplier stage = LUT ROM read |  |
| fold10 | 1 | 14 | 11 | 1.750 | 571.4 | 1.700 | 19752.33 | 354 | 19.250 | 24.500 | 51.9 | 380232 | multiplier stage = rotation chain |  |
| **fold14** | 1 | 18 | 15 | 1.800 | 555.6 | 1.750 | 19214.56 | 354 | 27.000 | 32.400 | 37.0 | 518793 | multiplier stage = datapath sum stage |  |
| fold16 | 1 | 20 | 17 | 1.750 | 571.4 | 1.700 | 19679.13 | 354 | 29.750 | 35.000 | 33.6 | 585454 | multiplier stage |  |
| pipe10 | 1 | 14 | 1 | 1.750 | 571.4 | 1.700 | 30226.11 | 1184 | 1.750 | 24.500 | 571.4 | 52896 | multiplier stage |  |
| **pipe14** | 1 | 18 | 1 | 1.800 | 555.6 | 1.750 | 37250.90 | 1620 | 1.800 | 32.400 | 555.6 | 67052 | multiplier stage |  |
| pipe16 | 1 | 20 | 1 | 1.750 | 571.4 | 1.700 | 41575.42 | 1837 | 1.750 | 35.000 | 571.4 | 72757 | multiplier stage |  |
| lut128 |  | 4 | 1 | 1.800 | 555.6 | 1.750 | 16594.33 | 310 | 1.800 | 7.200 | 555.6 | 29870 | LUT ROM read = multiplier stage |  |
| lut512 |  | 4 | 1 | 1.750 | 571.4 | 1.700 | 21007.03 | 311 | 1.750 | 7.000 | 571.4 | 36762 | multiplier stage |  |
| fold6 | 1 | 10 | 7 | 1.850 | 540.5 | 1.800 | 19073.51 | 353 | 12.950 | 18.500 | 77.2 | 247002 | multiplier stage |  |
| fold8 | 1 | 12 | 9 | 1.750 | 571.4 | 1.700 | 19554.60 | 353 | 15.750 | 21.000 | 63.5 | 307985 | multiplier stage |  |
| fold12 | 1 | 16 | 13 | 1.750 | 571.4 | 1.700 | 19689.30 | 354 | 22.750 | 28.000 | 44.0 | 447932 | multiplier stage |  |
| pipe6 | 1 | 10 | 1 | 1.750 | 571.4 | 1.700 | 22256.91 | 752 | 1.750 | 17.500 | 571.4 | 38950 | multiplier stage |  |
| pipe8 | 1 | 12 | 1 | 1.750 | 571.4 | 1.700 | 26551.69 | 975 | 1.750 | 21.000 | 571.4 | 46465 | multiplier stage |  |
| pipe12 | 1 | 16 | 1 | 1.750 | 571.4 | 1.700 | 34092.40 | 1402 | 1.750 | 28.000 | 571.4 | 59662 | multiplier stage |  |
| fold14u2 | 2 | 11 | 8 | 2.500 | 400.0 | 2.420 | 20815.66 | 353 | 20.000 | 27.500 | 50.0 | 416313 | rotation chain |  |
| fold14u4 | 4 | 8 | 5 | 4.000 | 250.0 | 3.880 | 22225.91 | 352 | 20.000 | 32.000 | 50.0 | 444518 | rotation chain |  |
| fold14u7 | 7 | 6 | 3 | 5.940 | 168.4 | 5.780 | 28803.16 | 351 | 17.820 | 35.640 | 56.1 | 513272 | rotation chain |  |
| fold14u14 | 14 | 5 | 2 | 9.380 | 106.6 | 9.140 | 37168.81 | 351 | 18.760 | 46.900 | 53.3 | 697287 | rotation chain |  |
| pipe14u2 | 2 | 11 | 1 | 1.800 | 555.6 | 1.750 | 36876.29 | 959 | 1.800 | 19.800 | 555.6 | 66377 | rotation chain = multiplier stage |  |
| pipe14u4 | 4 | 8 | 1 | 3.120 | 320.5 | 3.000 | 30487.62 | 689 | 3.120 | 24.960 | 320.5 | 95121 | rotation chain |  |
| pipe14u7 | 7 | 6 | 1 | 5.000 | 200.0 | 4.750 | 28470.48 | 480 | 5.000 | 30.000 | 200.0 | 142352 | rotation chain |  |
| pipe14u14 | 14 | 5 | 1 | 8.910 | 112.2 | 8.680 | 32423.18 | 375 | 8.910 | 44.550 | 112.2 | 288891 | rotation chain |  |
| rfold14u2 | 2 | 9 | 8 | 2.420 | 413.2 | 2.350 | 11694.69 | 112 | 19.360 | 21.780 | 51.7 | 226409 | rotator chain |  |
| rfold14u4 | 4 | 6 | 5 | 4.000 | 250.0 | 3.880 | 15009.24 | 111 | 20.000 | 24.000 | 50.0 | 300185 | rotator chain |  |
| rfold14u7 | 7 | 4 | 3 | 6.250 | 160.0 | 5.940 | 21339.46 | 110 | 18.750 | 25.000 | 53.3 | 400115 | rotator chain |  |
| rfold14u14 | 14 | 3 | 2 | 9.850 | 101.5 | 9.380 | 29871.07 | 110 | 19.700 | 29.550 | 50.8 | 588460 | rotator chain |  |
| rpipe14u2 | 2 | 9 | 1 | 1.900 | 526.3 | 1.850 | 29168.62 | 581 | 1.900 | 17.100 | 526.3 | 55420 | rotator chain |  |
| rpipe14u4 | 4 | 6 | 1 | 3.250 | 307.7 | 3.120 | 26416.49 | 363 | 3.250 | 19.500 | 307.7 | 85854 | rotator chain |  |
| rpipe14u7 | 7 | 4 | 1 | 5.160 | 193.8 | 5.000 | 24825.29 | 219 | 5.160 | 20.640 | 193.8 | 128098 | rotator chain |  |
| rpipe14u14 | 14 | 3 | 1 | 9.380 | 106.6 | 9.140 | 26626.92 | 147 | 9.380 | 28.140 | 106.6 | 249761 | rotator chain |  |
| rfold8 | 1 | 10 | 9 | 1.900 | 526.3 | 1.850 | 9203.32 | 112 | 17.100 | 19.000 | 58.5 | 157377 | rotator input path = rotator chain | yes |
| rfold10 | 1 | 12 | 11 | 1.850 | 540.5 | 1.800 | 9254.15 | 113 | 20.350 | 22.200 | 49.1 | 188322 | rotator input path |  |
| rfold12 | 1 | 14 | 13 | 1.850 | 540.5 | 1.800 | 8916.64 | 113 | 24.050 | 25.900 | 41.6 | 214445 | rotator input path = rotator chain | yes |
| **rfold14** | 1 | 16 | 15 | 1.850 | 540.5 | 1.800 | 9184.00 | 113 | 27.750 | 29.600 | 36.0 | 254856 | rotator input path |  |
| rfold16 | 1 | 18 | 17 | 1.900 | 526.3 | 1.850 | 9051.08 | 113 | 32.300 | 34.200 | 31.0 | 292350 | rotator input path = rotator chain |  |
| rpipe8 | 1 | 10 | 1 | 1.850 | 540.5 | 1.800 | 18423.41 | 622 | 1.850 | 18.500 | 540.5 | 34083 | rotator input path |  |
| rpipe10 | 1 | 12 | 1 | 1.900 | 526.3 | 1.850 | 21101.07 | 770 | 1.900 | 22.800 | 526.3 | 40092 | rotator input path |  |
| rpipe12 | 1 | 14 | 1 | 1.850 | 540.5 | 1.800 | 24299.47 | 915 | 1.850 | 25.900 | 540.5 | 44954 | rotator input path |  |
| **rpipe14** | 1 | 16 | 1 | 1.850 | 540.5 | 1.800 | 27843.51 | 1063 | 1.850 | 29.600 | 540.5 | 51510 | rotator input path |  |
| rpipe16 | 1 | 18 | 1 | 1.850 | 540.5 | 1.800 | 31196.18 | 1214 | 1.850 | 33.300 | 540.5 | 57713 | rotator input path |  |

(`performance.csv`; stage: post-synthesis, pre-layout static timing on the NLDM slow corner ss0p95v125c, ideal clock network, wire-load model ForQA in top mode, best_case_tree interconnect (net capacitance only, no wire RC delay). Latency and II as observed by the regression; time per transform is the interval between independent transforms at full rate, latency the time from input to output transfer of one transform; area x time = area x II x period.)

**Ties.** Synthesis alone moves identical RTL by up to 5.7 % in achieved period and 3.4 % in area (`variation.csv`; Limitations says on which runs and what that can resolve); differences smaller than that are reported as ties here, not as findings, and area x time differences below 9.3 % ((1 + area) x (1 + period) - 1) likewise. "Within the period variation" compares the time per transform, II x period.

- **Fastest per transform**: 1.750 ns (571.4 M transforms/s), reached by lut64, lut256, pipe10, pipe16, lut512, pipe6, pipe8 and pipe12; within the period variation also lut1024, pipe14, lut128, pipe14u2, rpipe8, rpipe12, rpipe14 and rpipe16, so these 16 configurations are not separated by speed.
- **Smallest** at each configuration's own achieved clock: rfold12 (8,917 um^2); within the area variation also rfold8, rfold14 and rfold16. At the common 1.900 ns clock (`area_common.csv`, every core at one constraint, as results/accuracy compares cost) the smallest is rfold12 (8,733 um^2), smaller than every other configuration by more than the area variation (next: rfold16, +3.6 %).
- **Smallest area x time**: lut64 (28,769 um^2 ns); within the variation also lut128.
- **Pareto front** (no other configuration is both smaller and faster per transform, compared exactly): lut64 (1.750 ns, 16,439 um^2), rfold8 (17.100 ns, 9,203 um^2) and rfold12 (24.050 ns, 8,917 um^2). Within the variation, lut64 is not separated from lut128 (lut128: 2.9 % slower per transform, within the 5.7 % period variation; 0.9 % larger, within the 3.4 % area variation); rfold12 is not separated from rfold8 (rfold8: faster per transform; 3.2 % larger, within the 3.4 % area variation): within the variation each of these could be as fast and as small as the front member, so that member's place on the front is not resolved; no other configuration comes within the variation of rfold8 in both time and area. The front weighs area against time only; the accuracy of each configuration (which of them meet the 0.01 p.u. target) is in results/accuracy.

![Area against time per transform](pareto.png)

![Area against clock constraint](area_vs_period.png)

![Area against clock constraint, every UNROLL = 1 configuration](area_vs_period_all.png)

Tightening the constraint from 5.0 ns to the achieved period costs 37.8 % to 80.1 % more area in the 27 UNROLL = 1 configurations (`area_growth_pct` of the achieved-clock files): DC buys speed with area.

## 3. What limits each clock

**Method.** At its achieved period DC has driven many paths of a design to exactly zero slack, so the worst path reported there is one of them, picked at the report's 1 ps resolution, and does not show what limits the clock. What does is what gives way one ladder step lower: at the first failing period below the achieved one (`first_fail_below_ns`), every endpoint that fails its setup check (`constraints.rpt`) is sorted into the pipeline stage its register belongs to, and the register-to-register and input-to-register worst slacks are read apart. The stage (and path class) with the worst failing slack fails first; stages within 5 ps of it are a tie (half the 10 ps grid of the refined ladder, a difference no ladder step resolves) and are named together, joined by `=`. Stages, by register: multiplier stage = the datapath's product registers `u_dp/p_*` (D1, after the four multipliers); datapath sum stage = `u_dp` u, v, out_valid and the D1 mode/valid copies; LUT ROM read = the LUT engine's first-stage registers `*_l1`, fed from the theta pins through the ROMs; coefficient register = the engine's `out_*`; rotation chain = the CORDIC engines' rotation registers; for the rotators the input path (in2reg: x, y, theta pins, after the 0.2 x period input delay, through gain compensation, rounding and quarter turn into the first rotation register) and the rotator chain (reg2reg into a rotation register) are told apart by their path class.

| Config | Achieved period (ns) | First fail (ns) | Fails first | Failing stages at first fail (worst slack, ns) | reg2reg slack at first fail | in2reg slack at first fail | Worst path reported at the achieved period (one of its zero-slack paths) |
|---|---|---|---|---|---|---|---|
| lut64 | 1.750 | 1.700 | multiplier stage | multiplier stage -0.014, datapath sum stage -0.003 | -0.014 | 0.047 | `g_lut_u_trig/out_x_reg_5_` -> `u_dp/p_xs_reg_31_` |
| lut256 | 1.750 | 1.700 | multiplier stage = LUT ROM read | multiplier stage -0.019, LUT ROM read -0.015, datapath sum stage -0.008 | -0.019 | -0.015 | `g_lut_u_trig/out_x_reg_5_` -> `u_dp/p_xs_reg_30_` |
| lut1024 | 1.800 | 1.750 | multiplier stage = LUT ROM read | multiplier stage -0.001, LUT ROM read -0.000 | -0.001 | -0.000 | `theta[7]` -> `g_lut_u_trig/a_l1_reg_7_` |
| fold10 | 1.750 | 1.700 | multiplier stage = rotation chain | multiplier stage -0.016, rotation chain -0.013, datapath sum stage -0.004 | -0.016 | 0.585 | `g_fold_u_trig/out_x_reg_10_` -> `u_dp/p_xc_reg_24_` |
| fold14 | 1.800 | 1.750 | multiplier stage = datapath sum stage | multiplier stage -0.002, datapath sum stage -0.001 | -0.002 | 0.753 | `g_fold_u_trig/out_x_reg_15_` -> `u_dp/p_xc_reg_27_` |
| fold16 | 1.750 | 1.700 | multiplier stage | multiplier stage -0.032, rotation chain -0.027, datapath sum stage -0.025 | -0.032 | 0.680 | `g_fold_u_trig/out_y_reg_3_` -> `u_dp/p_ys_reg_30_` |
| pipe10 | 1.750 | 1.700 | multiplier stage | multiplier stage -0.022, datapath sum stage -0.009 | -0.022 | 1.119 | `g_pipe_u_trig/out_x_reg_11_` -> `u_dp/p_xc_reg_27_` |
| pipe14 | 1.800 | 1.750 | multiplier stage | multiplier stage -0.006 | -0.006 | 1.170 | `g_pipe_u_trig/out_x_reg_11_` -> `u_dp/p_xs_reg_28_` |
| pipe16 | 1.750 | 1.700 | multiplier stage | multiplier stage -0.019, datapath sum stage -0.007 | -0.019 | 1.124 | `g_pipe_u_trig/out_x_reg_13_` -> `u_dp/p_xc_reg_28_` |
| lut128 | 1.800 | 1.750 | LUT ROM read = multiplier stage | LUT ROM read -0.001, multiplier stage -0.001 | -0.001 | -0.001 | `g_lut_u_trig/out_y_reg_5_` -> `u_dp/p_ys_reg_28_` |
| lut512 | 1.750 | 1.700 | multiplier stage | multiplier stage -0.043, LUT ROM read -0.038, datapath sum stage -0.034 | -0.043 | -0.038 | `g_lut_u_trig/out_x_reg_1_` -> `u_dp/p_xc_reg_28_` |
| fold6 | 1.850 | 1.800 | multiplier stage | multiplier stage -0.002 | -0.002 | 0.741 | `g_fold_u_trig/out_y_reg_11_` -> `u_dp/p_ys_reg_29_` |
| fold8 | 1.750 | 1.700 | multiplier stage | multiplier stage -0.043, datapath sum stage -0.028, rotation chain -0.010 | -0.043 | 0.715 | `u_dp/mode_d1_reg` -> `u_dp/v_reg_9_` |
| fold12 | 1.750 | 1.700 | multiplier stage | multiplier stage -0.030, datapath sum stage -0.021, rotation chain -0.019 | -0.030 | 0.669 | `g_fold_u_trig/out_y_reg_2_` -> `u_dp/p_yc_reg_31_` |
| pipe6 | 1.750 | 1.700 | multiplier stage | multiplier stage -0.018, rotation chain -0.008, datapath sum stage -0.004 | -0.018 | 1.139 | `g_pipe_u_trig/out_y_reg_1_` -> `u_dp/p_yc_reg_29_` |
| pipe8 | 1.750 | 1.700 | multiplier stage | multiplier stage -0.023, datapath sum stage -0.018 | -0.023 | 1.129 | `g_pipe_u_trig/out_y_reg_1_` -> `u_dp/p_ys_reg_32_` |
| pipe12 | 1.750 | 1.700 | multiplier stage | multiplier stage -0.025, datapath sum stage -0.008, rotation chain -0.004 | -0.025 | 1.108 | `g_pipe_u_trig/out_x_reg_5_` -> `u_dp/p_xc_reg_32_` |
| fold14u2 | 2.500 | 2.420 | rotation chain | rotation chain -0.004 | -0.004 | 1.113 | `g_fold_u_trig/cnt_reg_2_` -> `g_fold_u_trig/rot_reg_x__13_` |
| fold14u4 | 4.000 | 3.880 | rotation chain | rotation chain -0.060, multiplier stage -0.022 | -0.060 | 2.153 | `g_fold_u_trig/cnt_reg_0_` -> `g_fold_u_trig/rot_reg_y__15_` |
| fold14u7 | 5.940 | 5.780 | rotation chain | rotation chain -0.211 | -0.211 | 3.813 | `g_fold_u_trig/cnt_reg_0_` -> `g_fold_u_trig/rot_reg_x__21_` |
| fold14u14 | 9.380 | 9.140 | rotation chain | rotation chain -0.681 | -0.681 | 6.667 | `g_fold_u_trig/rot_reg_z__23_` -> `g_fold_u_trig/rot_reg_x__23_` |
| pipe14u2 | 1.800 | 1.750 | rotation chain = multiplier stage | rotation chain -0.011, multiplier stage -0.010, datapath sum stage -0.000 | -0.011 | 1.174 | `g_pipe_u_trig/rot_z_reg_4__23_` -> `g_pipe_u_trig/rot_y_reg_5__17_` |
| pipe14u4 | 3.120 | 3.000 | rotation chain | rotation chain -0.209, multiplier stage -0.180 | -0.209 | 2.138 | `g_pipe_u_trig/rot_z_reg_1__21_` -> `g_pipe_u_trig/rot_x_reg_2__22_` |
| pipe14u7 | 5.000 | 4.750 | rotation chain | rotation chain -0.068, datapath sum stage -0.032 | -0.068 | 3.566 | `g_pipe_u_trig/rot_z_reg_1__21_` -> `g_pipe_u_trig/rot_y_reg_2__18_` |
| pipe14u14 | 8.910 | 8.680 | rotation chain | rotation chain -0.112 | -0.112 | 6.723 | `g_pipe_u_trig/rot_z_reg_0__21_` -> `g_pipe_u_trig/rot_x_reg_1__15_` |
| rfold14u2 | 2.420 | 2.350 | rotator chain | rotator rotation registers -0.090 | -0.090 | -0.080 | `g_rfold_u_rot/cnt_reg_1_` -> `g_rfold_u_rot/rot_reg_x__20_` |
| rfold14u4 | 4.000 | 3.880 | rotator chain | rotator rotation registers -0.062 | -0.062 | 0.303 | `g_rfold_u_rot/cnt_reg_0_` -> `g_rfold_u_rot/rot_reg_x__16_` |
| rfold14u7 | 6.250 | 5.940 | rotator chain | rotator rotation registers -0.161 | -0.161 | 0.274 | `g_rfold_u_rot/cnt_reg_0_` -> `g_rfold_u_rot/rot_reg_x__22_` |
| rfold14u14 | 9.850 | 9.380 | rotator chain | rotator rotation registers -0.359 | -0.359 | 3.084 | `g_rfold_u_rot/rot_reg_z__23_` -> `g_rfold_u_rot/rot_reg_x__21_` |
| rpipe14u2 | 1.900 | 1.850 | rotator chain | rotator rotation registers -0.000 | -0.000 | 0.000 | `x[8]` -> `g_rpipe_u_rot/rot_x_reg_0__12_` |
| rpipe14u4 | 3.250 | 3.120 | rotator chain | rotator rotation registers -0.100 | -0.100 | 0.262 | `g_rpipe_u_rot/rot_z_reg_1__20_` -> `g_rpipe_u_rot/rot_y_reg_2__23_` |
| rpipe14u7 | 5.160 | 5.000 | rotator chain | rotator rotation registers -0.001 | -0.001 | 0.038 | `g_rpipe_u_rot/rot_z_reg_1__21_` -> `g_rpipe_u_rot/rot_y_reg_2__17_` |
| rpipe14u14 | 9.380 | 9.140 | rotator chain | rotator rotation registers -0.144 | -0.144 | 2.948 | `g_rpipe_u_rot/rot_z_reg_0__21_` -> `g_rpipe_u_rot/rot_y_reg_1__24_` |
| rfold8 | 1.900 | 1.850 | rotator input path = rotator chain | rotator rotation registers -0.009 | -0.007 | -0.009 | `x[2]` -> `g_rfold_u_rot/rot_reg_y__22_` |
| rfold10 | 1.850 | 1.800 | rotator input path | rotator rotation registers -0.028 | -0.022 | -0.028 | `x[2]` -> `g_rfold_u_rot/rot_reg_x__13_` |
| rfold12 | 1.850 | 1.800 | rotator input path = rotator chain | rotator rotation registers -0.005 | -0.000 | -0.005 | `g_rfold_u_rot/cnt_reg_0_` -> `g_rfold_u_rot/rot_reg_y__20_` |
| rfold14 | 1.850 | 1.800 | rotator input path | rotator rotation registers -0.028 | -0.013 | -0.028 | `y[7]` -> `g_rfold_u_rot/rot_reg_x__23_` |
| rfold16 | 1.900 | 1.850 | rotator input path = rotator chain | rotator rotation registers -0.004 | -0.000 | -0.004 | `y[8]` -> `g_rfold_u_rot/rot_reg_y__22_` |
| rpipe8 | 1.850 | 1.800 | rotator input path | rotator rotation registers -0.020 | -0.011 | -0.020 | `x[1]` -> `g_rpipe_u_rot/rot_x_reg_0__20_` |
| rpipe10 | 1.900 | 1.850 | rotator input path | rotator rotation registers -0.001 | 0.010 | -0.001 | `y[0]` -> `g_rpipe_u_rot/rot_x_reg_0__22_` |
| rpipe12 | 1.850 | 1.800 | rotator input path | rotator rotation registers -0.002 | 0.002 | -0.002 | `x[7]` -> `g_rpipe_u_rot/rot_y_reg_0__17_` |
| rpipe14 | 1.850 | 1.800 | rotator input path | rotator rotation registers -0.015 | -0.000 | -0.015 | `y[4]` -> `g_rpipe_u_rot/rot_x_reg_0__21_` |
| rpipe16 | 1.850 | 1.800 | rotator input path | rotator rotation registers -0.008 | 0.004 | -0.008 | `g_rpipe_u_rot/rot_z_reg_4__21_` -> `g_rpipe_u_rot/rot_y_reg_5__24_` |

(`critical_paths.csv`, which also holds every UNROLL = 1 row at the common clock and the class slacks and arrivals at the achieved period; stage: post-synthesis, pre-layout static timing on the NLDM slow corner ss0p95v125c, ideal clock network, wire-load model ForQA in top mode, best_case_tree interconnect (net capacitance only, no wire RC delay). Path classes: register to register (reg2reg), input pin to register (in2reg, its arrival includes the 0.2 x period input delay), register to output pin (reg2out); input to output has no path in any run. In every run of every campaign the worst slack equals the smallest of the class slacks (check `path-class split`, section 6), so the split covers every constrained path. A slack printed -0.000 is a violation below 0.5 ps.)

- **Cores with the datapath** (UNROLL = 1): a path into the multiplier stage fails first in 17 of the 17; alone in 12, and tied within 5 ps in lut256 (with the LUT ROM read), lut1024 (with the LUT ROM read), fold10 (with the rotation chain), fold14 (with the datapath sum stage) and lut128 (with the LUT ROM read). So the multiplier stage of the shared datapath sets the clock of these cores; where it ties, the other stage is as long within the resolution.
- **Rotator cores** (UNROLL = 1): the input path fails first in 10 of the 10, tied within 5 ps with the rotator chain in rfold8, rfold12 and rfold16; in rfold10, rfold14, rpipe8 and rpipe14 register-to-register paths fail too, by more than 5 ps less. The rotators' clock is set by the gain compensation in front of their first register, not by their micro-rotations.
- **UNROLL > 1**: the rotation chain (reg2reg into a rotation register) fails first in 16 of the 16; tied within 5 ps with another stage in pipe14u2 (rotation chain = multiplier stage).

- **lut256** (achieved 1.750 ns, first fail 1.700 ns): fails first: multiplier stage = LUT ROM read; failing stages multiplier stage -0.019, LUT ROM read -0.015, datapath sum stage -0.008; reg2reg slack -0.019 ns, in2reg slack -0.015 ns.
- **fold14** (achieved 1.800 ns, first fail 1.750 ns): fails first: multiplier stage = datapath sum stage; failing stages multiplier stage -0.002, datapath sum stage -0.001; reg2reg slack -0.002 ns, in2reg slack 0.753 ns.
- **pipe14** (achieved 1.800 ns, first fail 1.750 ns): fails first: multiplier stage; failing stages multiplier stage -0.006; reg2reg slack -0.006 ns, in2reg slack 1.170 ns.
- **rfold14** (achieved 1.850 ns, first fail 1.800 ns): fails first: rotator input path; failing stages rotator rotation registers -0.028; reg2reg slack -0.013 ns, in2reg slack -0.028 ns.
- **rpipe14** (achieved 1.850 ns, first fail 1.800 ns): fails first: rotator input path; failing stages rotator rotation registers -0.015; reg2reg slack -0.000 ns, in2reg slack -0.015 ns.

**rfold14 without the input paths.** Declaring every path from a data input false (`CONSTRAIN_INPUTS = 0`, ablation), rfold14 closes at 1.550 ns instead of 1.850 ns (16.2 % shorter; brackets 3.2 % and 2.7 %), and then its register-to-register paths fail first: that is how fast its own stages run when the input cycle is not the limit (`inputs_ablation.csv`). The two runs differ in period and in constraint set (the input logic is untimed in the ablation), so their areas are not compared.

**rpipe14 without the input paths.** Declaring every path from a data input false (`CONSTRAIN_INPUTS = 0`, ablation), rpipe14 closes at 1.100 ns instead of 1.850 ns (40.5 % shorter; brackets 4.5 % and 2.7 %), and then its register-to-register paths fail first: that is how fast its own stages run when the input cycle is not the limit (`inputs_ablation.csv`). The two runs differ in period and in constraint set (the input logic is untimed in the ablation), so their areas are not compared.

![What fails first one ladder step below the achieved period](critical_paths.png)

## 4. Does unfolding pay? (UNROLL at N = 14)

| Config | U | C | Latency | II | Achieved period (ns) | Bracket % | Area | FF | II x P (ns) | Latency x P (ns) | Area x time | Fails first | Period per added micro-rotation (ns) | Best per kind |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| fold14 | 1 | 14 | 18 | 15 | 1.800 | 2.8 | 19214.56 | 354 | 27.000 | 32.400 | 518793 | multiplier stage = datapath sum stage |  |  |
| fold14u2 | 2 | 7 | 11 | 8 | 2.500 | 3.2 | 20815.66 | 353 | 20.000 | 27.500 | 416313 | rotation chain | limit changes | smallest A x T |
| fold14u4 | 4 | 4 | 8 | 5 | 4.000 | 3.0 | 22225.91 | 352 | 20.000 | 32.000 | 444518 | rotation chain | 0.750 +/- 0.100 | ties smallest A x T |
| fold14u7 | 7 | 2 | 6 | 3 | 5.940 | 2.7 | 28803.16 | 351 | 17.820 | 35.640 | 513272 | rotation chain | 0.647 +/- 0.093 | fastest |
| fold14u14 | 14 | 1 | 5 | 2 | 9.380 | 2.6 | 37168.81 | 351 | 18.760 | 46.900 | 697287 | rotation chain | 0.491 +/- 0.057 | ties fastest |
| pipe14 | 1 | 14 | 18 | 1 | 1.800 | 2.8 | 37250.90 | 1620 | 1.800 | 32.400 | 67052 | multiplier stage |  | fastest, ties smallest A x T |
| pipe14u2 | 2 | 7 | 11 | 1 | 1.800 | 2.8 | 36876.29 | 959 | 1.800 | 19.800 | 66377 | rotation chain = multiplier stage | limit changes | fastest, smallest A x T |
| pipe14u4 | 4 | 4 | 8 | 1 | 3.120 | 3.8 | 30487.62 | 689 | 3.120 | 24.960 | 95121 | rotation chain | 0.660 +/- 0.085 |  |
| pipe14u7 | 7 | 2 | 6 | 1 | 5.000 | 5.0 | 28470.48 | 480 | 5.000 | 30.000 | 142352 | rotation chain | 0.627 +/- 0.123 |  |
| pipe14u14 | 14 | 1 | 5 | 1 | 8.910 | 2.6 | 32423.18 | 375 | 8.910 | 44.550 | 288891 | rotation chain | 0.559 +/- 0.069 |  |
| rfold14 | 1 | 14 | 16 | 15 | 1.850 | 2.7 | 9184.00 | 113 | 27.750 | 29.600 | 254856 | rotator input path |  |  |
| rfold14u2 | 2 | 7 | 9 | 8 | 2.420 | 2.9 | 11694.69 | 112 | 19.360 | 21.780 | 226409 | rotator chain | limit changes | ties fastest, smallest A x T |
| rfold14u4 | 4 | 4 | 6 | 5 | 4.000 | 3.0 | 15009.24 | 111 | 20.000 | 24.000 | 300185 | rotator chain | 0.790 +/- 0.095 |  |
| rfold14u7 | 7 | 2 | 4 | 3 | 6.250 | 5.0 | 21339.46 | 110 | 18.750 | 25.000 | 400115 | rotator chain | 0.750 +/- 0.143 | fastest |
| rfold14u14 | 14 | 1 | 3 | 2 | 9.850 | 4.8 | 29871.07 | 110 | 19.700 | 29.550 | 588460 | rotator chain | 0.514 +/- 0.111 | ties fastest |
| rpipe14 | 1 | 14 | 16 | 1 | 1.850 | 2.7 | 27843.51 | 1063 | 1.850 | 29.600 | 51510 | rotator input path |  | fastest, smallest A x T |
| rpipe14u2 | 2 | 7 | 9 | 1 | 1.900 | 2.6 | 29168.62 | 581 | 1.900 | 17.100 | 55420 | rotator chain | limit changes | ties fastest, ties smallest A x T |
| rpipe14u4 | 4 | 4 | 6 | 1 | 3.250 | 4.0 | 26416.49 | 363 | 3.250 | 19.500 | 85854 | rotator chain | 0.675 +/- 0.090 |  |
| rpipe14u7 | 7 | 2 | 4 | 1 | 5.160 | 3.1 | 24825.29 | 219 | 5.160 | 20.640 | 128098 | rotator chain | 0.637 +/- 0.097 |  |
| rpipe14u14 | 14 | 1 | 3 | 1 | 9.380 | 2.6 | 26626.92 | 147 | 9.380 | 28.140 | 249761 | rotator chain | 0.603 +/- 0.057 |  |

(`unroll.csv`; each row at its own achieved clock; stage: post-synthesis, pre-layout static timing on the NLDM slow corner ss0p95v125c, ideal clock network, wire-load model ForQA in top mode, best_case_tree interconnect (net capacitance only, no wire RC delay). "Period per added micro-rotation" is the change of the achieved period from the previous row divided by the change in UNROLL, given only where the rotation chain limits both rows (section 3), with the resolution the two brackets allow; "limit changes" marks the step U = 1 -> 2, where the limiting path changes. "Ties" means within the synthesis variation of the best row of its kind (5.7 % in time, 9.3 % in area x time).)

Of the 16 rows with UNROLL > 1, pipe14u2 (1.800 ns) and rpipe14u2 (1.900 ns) close at or below the common clock of 1.900 ns; the others miss it.

- **fold14** (unfolding pays in throughput): time per transform 27.000 ns at U = 1, shortest 17.820 ns at U = 7 (-34.0 % against U = 1, area 19,215 -> 28,803 um^2), but U = 7 and 14 (17.820, 18.760 ns) lie within 5.7 % of each other: a plateau, not a single optimum; latency 32.400 ns at U = 1, shortest 27.500 ns at U = 2 (-15.1 %); smallest area x time at U = 2 (416,313 um^2 ns against 518,793 at U = 1), tied within the variation with U = 4; flip-flops 354 at U = 1, 351 at U = 14.
- **pipe14** (unfolding does not pay in throughput: II is 1 already, so a longer period only slows it): time per transform 1.800 ns at U = 1, the shortest of the kind; U = 2 (1.800 ns) within 5.7 % of it; every larger U is slower; latency 32.400 ns at U = 1, shortest 19.800 ns at U = 2 (-38.9 %); smallest area x time at U = 2 (66,377 um^2 ns against 67,052 at U = 1), tied within the variation with U = 1; flip-flops 1620 at U = 1, 375 at U = 14.
- **rfold14** (unfolding pays in throughput): time per transform 27.750 ns at U = 1, shortest 18.750 ns at U = 7 (-32.4 % against U = 1, area 9,184 -> 21,339 um^2), but U = 2, 7 and 14 (19.360, 18.750, 19.700 ns) lie within 5.7 % of each other: a plateau, not a single optimum; latency 29.600 ns at U = 1, shortest 21.780 ns at U = 2 (-26.4 %); smallest area x time at U = 2 (226,409 um^2 ns against 254,856 at U = 1); flip-flops 113 at U = 1, 110 at U = 14.
- **rpipe14** (unfolding does not pay in throughput: II is 1 already, so a longer period only slows it): time per transform 1.850 ns at U = 1, the shortest of the kind; U = 2 (1.900 ns) within 5.7 % of it; every larger U is slower; latency 29.600 ns at U = 1, shortest 17.100 ns at U = 2 (-42.2 %); smallest area x time at U = 1 (51,510 um^2 ns), tied within the variation with U = 2; flip-flops 1063 at U = 1, 147 at U = 14.

**A second micro-rotation per stage costs the pipelined cores no clock that synthesis resolves**: pipe14u2 closes at 1.800 ns against 1.800 ns at U = 1 and rpipe14u2 closes at 1.900 ns against 1.850 ns at U = 1, because at U = 1 their clock is set elsewhere (the multiplier stage of the datapath, or the input path of the rotator, section 3) and two chained micro-rotations still fit in that period. Halving the stage count then shortens the latency and removes flip-flops at nearly the same clock and area (rows above).

**Delay per micro-rotation.** Only rows whose clock the rotation chain limits measure it (section 3: every UNROLL > 1 row). At U = 1 the multiplier stage (fold14, pipe14) or the input path (rfold14, rpipe14) sets the clock instead, so the step from U = 1 to 2 is a change of limiting path, not the delay of a micro-rotation. Straight-line fits of the achieved period over U (`unroll_fit.csv`; slope in ns per micro-rotation, +/- the resolution the brackets of the end points allow; synthesis variation of up to 5.7 % per period comes on top):

| Kind | Slope: chain-limited rows | Slope: U 2, 4, 7 | Slope: step U 7 -> 14 | Folded minus pipelined: chain-limited rows | Folded minus pipelined: U 2, 4, 7 | Folded minus pipelined: step U 7 -> 14 |
|---|---|---|---|---|---|---|
| fold | 0.563 +/- 0.027 (R^2 0.9913) | 0.685 +/- 0.048 (R^2 0.9983) | 0.491 +/- 0.057 | -0.025 | 0.046 | -0.067 |
| pipe | 0.589 +/- 0.023 (R^2 0.9987) | 0.639 +/- 0.060 (R^2 0.9998) | 0.559 +/- 0.069 |  |  |  |
| rfold | 0.610 +/- 0.045 (R^2 0.9885) | 0.765 +/- 0.076 (R^2 0.9998) | 0.514 +/- 0.111 | -0.010 | 0.114 | -0.089 |
| rpipe | 0.620 +/- 0.024 (R^2 0.9995) | 0.651 +/- 0.042 (R^2 0.9997) | 0.603 +/- 0.057 |  |  |  |

Each micro-rotation added to the chain lengthens the period by 0.563 to 0.620 ns over the chain-limited rows (R^2 0.9885 or more). Over U = 2, 4, 7, where every copy of a folded engine carries a variable shifter whose shift amount comes from the cycle counter through a table (`DW_rightsh` parts: fold14u2 4, fold14u4 8, fold14u7 14, rfold14u2 4, rfold14u4 8, rfold14u7 14), the folded slope exceeds the pipelined one by 0.046 ns (CORDIC) and 0.114 ns (rotator), against a resolution of 0.048 to 0.076 ns. At U = 14 there is one rotation cycle, every shift amount and arctangent is a constant and no variable shifter is left (fold14u14 0, rfold14u14 0); over the step U = 7 -> 14 the folded forms add less per micro-rotation than the pipelined ones (-0.067 and -0.089 ns). Both differences point to the variable shifters costing the folded forms about 0.05 to 0.11 ns per copy, but they are at the resolution of these measurements. The pipelined forms, whose shifts are fixed wiring at every U (0 variable shifters), also add less per micro-rotation as U grows (steps 0.660, 0.627, 0.559 ns for pipe, 0.675, 0.637, 0.603 ns for rpipe): part of the decline belongs to the chain itself, and these measurements do not isolate its cause.

![Unfolding](unroll.png)

## 5. The coefficient hold of the folded cores (HOLD_COEF)

| Config | HOLD_COEF | Clock | Period (ns) | Met | Slack | Area | Area - HOLD_COEF 0 run | Seq. area | Cells | FF | Held-register FF with feedback | Held-register cells | Achieved period of the variant (ns) | Both runs met |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| fold14 | 1 | achieved by HOLD_COEF = 1, achieved by HOLD_COEF = 0 | 1.800 | yes | 0.000 | 19214.56 | 319.72 | 2370.66 | 6340 | 354 | 69 of 69 | DFFSSRX1_RVT:4 DFFSSRX2_RVT:1 DFFX1_RVT:59 DFFX2_RVT:5 | 1.800 | yes |
| fold14 | 0 | achieved by HOLD_COEF = 1, achieved by HOLD_COEF = 0 | 1.800 | yes | 0.000 | 18894.84 | 0.00 | 2367.61 | 6160 | 354 | 0 of 69 | DFFSSRX1_RVT:2 DFFSSRX2_RVT:2 DFFX1_RVT:63 DFFX2_RVT:2 | 1.800 | yes |
| fold14 | 1 | common | 1.900 | yes | 0.001 | 18972.10 | 457.46 | 2353.37 | 6198 | 354 | 69 of 69 | DFFX1_RVT:67 DFFX2_RVT:2 | 1.800 | yes |
| fold14 | 0 | common | 1.900 | yes | 0.000 | 18514.64 | 0.00 | 2347.27 | 6018 | 354 | 0 of 69 | DFFSSRX2_RVT:1 DFFX1_RVT:67 DFFX2_RVT:1 | 1.800 | yes |
| rfold14 | 1 | achieved by HOLD_COEF = 1 | 1.850 | yes | 0.000 | 9184.00 | 58.45 | 750.74 | 3483 | 113 | 32 of 32 | DFFX1_RVT:32 | 1.850 | no |
| rfold14 | 0 | achieved by HOLD_COEF = 1 | 1.850 | no | -0.004 | 9125.55 | 0.00 | 750.23 | 3473 | 113 | 0 of 32 | DFFX1_RVT:32 | 1.900 | no |
| rfold14 | 1 | common, achieved by HOLD_COEF = 0 | 1.900 | yes | 0.000 | 9057.44 | 30.75 | 751.76 | 3455 | 113 | 32 of 32 | DFFX1_RVT:32 | 1.850 | yes |
| rfold14 | 0 | common, achieved by HOLD_COEF = 0 | 1.900 | yes | 0.001 | 9026.69 | 0.00 | 750.23 | 3419 | 113 | 0 of 32 | DFFX1_RVT:32 | 1.900 | yes |

(`hold.csv`; the held register is the coefficient register with its aligned mode/x/y copies (fold14, 69 flip-flops) or the output register u, v (rfold14, 32 flip-flops). "Feedback" means the flip-flop's own output reaches its data input through logic (`registers.rpt`): the hold is built as a multiplexer that recirculates Q in front of an ordinary flip-flop.)

- **fold14**: the hold costs +319.72 um^2 (+1.7 %) and +180 cells at 1.800 ns; +457.46 um^2 (+2.5 %) and +180 cells at 1.900 ns (each within the 3.4 % area variation, so the whole-core difference does not resolve the hold's area; results/gls measures it on the parts the hold changes) (both runs of each pair meet the period); flip-flops unchanged, 354. All 69 held flip-flops feed back to their own input with HOLD_COEF = 1 and 0 with HOLD_COEF = 0. Achieved period 1.800 ns with and without the hold (equal). At each variant's own achieved clock: 19214.56 um^2 at 1.800 ns with the hold; 18894.84 um^2 at 1.800 ns without the hold.
- **rfold14**: the hold costs +30.75 um^2 (+0.3 %) and +36 cells at 1.900 ns (each within the 3.4 % area variation, so the whole-core difference does not resolve the hold's area; results/gls measures it on the parts the hold changes); at 1.850 ns the HOLD_COEF = 0 run fails (slack -0.004 ns), so that pair is not a cost at met timing and is not quoted; flip-flops unchanged, 113. All 32 held flip-flops feed back to their own input with HOLD_COEF = 1 and 0 with HOLD_COEF = 0. Achieved period 1.850 ns with the hold, 1.900 ns without; the HOLD_COEF = 0 run misses 1.850 ns by 0.004 ns, less than the 5 ps tie of section 3. A 2.7 % difference in achieved period between two different netlists is within the 5.7 % synthesis variation (`variation.csv`), so no timing effect of the hold is resolved. At each variant's own achieved clock: 9184.00 um^2 at 1.850 ns with the hold; 9026.69 um^2 at 1.900 ns without the hold.
- The library offers no clock-enable flip-flop (its 54 sequential cell families are listed in `flow_record.txt`; the SDFF families are scan flip-flops, and this flow inserts no scan), so a register that holds is an ordinary flip-flop behind a multiplexer that feeds its output back.
- The power the hold saves is not measured here: results/gls simulates these netlists for that.

![HOLD_COEF](hold.png)

## 6. Checks

| Check | Scope | Pass | Detail |
|---|---|---|---|
| flip-flops | 45 configurations and variants (UNROLL = 1 rows and the HOLD_COEF = 0 variants at the common clock, UNROLL > 1 rows at their achieved period) | yes | every elaborated bit of the 45 rows followed by name to the mapped netlist or to the OPT-1206/1207/1215 message that removed it; 21 rows lose bits without a message, all of them predicted: idle datapath of a rotator core (DESIGN.md 9.2): 19 rows; residual-phase bit 0, fixed by the parity of the arctangent table: 4 rows (pipe10, pipe8, rpipe8, rpipe10) |
| scaling | 27 UNROLL = 1 rows at the common clock | yes | pipe grows linearly with N (R^2 0.9996, 1851.6 um^2 per iteration); fold stays flat ((max - min) / mean 1.1 %); rpipe grows linearly with N (R^2 0.9991, 1618.0 um^2 per iteration); rfold stays flat ((max - min) / mean 5.2 %) |
| library analysis | 567 runs, every campaign | yes | no run printed OPT-1311: every compile used the library analysis of its own run (alib_analyze_libs), none a placeholder |
| structure | 567 runs, every campaign | yes | 0 latch bits in all 567 runs; 4 DesignWare multipliers (DW_mult) in each of the 351 runs of a core with the datapath and 0 in each of the 216 rotator runs; the rotators' gain compensation is 2 multiplications by a constant inside DP_OP blocks in every rotator run, and no core with the datapath has one |
| path-class split | 567 runs, every campaign | yes | in all 567 runs the worst slack equals the smallest of the reg2reg, in2reg, reg2out and in2out worst slacks |
| reruns | 39 pairs of runs of one configuration and period in two campaigns | yes | area, cells, flip-flops, worst slack, critical path, sequential area and power estimate equal in all 39 pairs; 5 pairs both wrote a netlist, and the two netlists of each are identical apart from DC's date line |

(`checks.csv`; `syn/check_synth.py` exits non-zero when one fails, which stops `make synth-report`.)

**Flip-flops from docs/DESIGN.md to the netlist** (`ff_count_check.csv`). The register inventory of docs/DESIGN.md, read literally: datapath 171 bits (four 34-bit products, mode, valid; u, v, out_valid); LUT engine 140; folded CORDIC 72 + counter + 2 + 35 + 70 (x, y, z; max(1, ceil(log2 C)) counter bits; busy, done; held quadrant, mode, x, y; coefficient stage); pipelined CORDIC (C + 1) x 108 + 70 (P0 .. PC each with x, y, z, valid and the 35-bit tag; coefficient stage); folded rotator 74 + counter + 2 + 33 (x, y of 25 bits, z; the same counter; busy, done; u, v, out_valid); pipelined rotator C x 75 + 51 + 33 (R0 .. R(C-1) x, y, z, valid; RC x, y, valid; R(C+1) u, v, out_valid). Every core also instantiates the datapath (idle in the rotators). From there the chain is: minus what the RTL leaves out (pipelined CORDIC: P0's constant start vector and PC's unread z, 72 bits) = declared bits; minus the bits nothing reads (the residual phase in front of a last stage of one micro-rotation: 23 bits) = elaborated bits; then every elaborated bit is followed by name to the netlist or to the message that removed it.

| Config | DESIGN.md | Not declared | Unread | Elaborated | Constant (OPT-1206) | Unloaded (OPT-1207) | Merged (OPT-1215) | Removed without message | Mapped | Elaboration explained | Compile explained |
|---|---|---|---|---|---|---|---|---|---|---|---|
| lut64 | 311 | 0 | 0 | 311 | 1 | 0 | 0 | 0 | 310 | yes | yes |
| lut256 | 311 | 0 | 0 | 311 | 1 | 0 | 0 | 0 | 310 | yes | yes |
| lut1024 | 311 | 0 | 0 | 311 | 0 | 0 | 0 | 0 | 311 | yes | yes |
| fold10 | 354 | 0 | 0 | 354 | 0 | 0 | 0 | 0 | 354 | yes | yes |
| fold14 | 354 | 0 | 0 | 354 | 0 | 0 | 0 | 0 | 354 | yes | yes |
| fold14-hold0 | 354 | 0 | 0 | 354 | 0 | 0 | 0 | 0 | 354 | yes | yes |
| fold16 | 354 | 0 | 0 | 354 | 0 | 0 | 0 | 0 | 354 | yes | yes |
| pipe10 | 1429 | 72 | 23 | 1334 | 103 | 0 | 43 | 4 | 1184 | yes | yes |
| pipe14 | 1861 | 72 | 23 | 1766 | 106 | 6 | 35 | 0 | 1619 | yes | yes |
| pipe16 | 2077 | 72 | 23 | 1982 | 111 | 0 | 33 | 0 | 1838 | yes | yes |
| lut128 | 311 | 0 | 0 | 311 | 1 | 0 | 0 | 0 | 310 | yes | yes |
| lut512 | 311 | 0 | 0 | 311 | 0 | 0 | 0 | 0 | 311 | yes | yes |
| fold6 | 353 | 0 | 0 | 353 | 0 | 0 | 0 | 0 | 353 | yes | yes |
| fold8 | 353 | 0 | 0 | 353 | 0 | 0 | 0 | 0 | 353 | yes | yes |
| fold12 | 354 | 0 | 0 | 354 | 0 | 0 | 0 | 0 | 354 | yes | yes |
| pipe6 | 997 | 72 | 23 | 902 | 107 | 0 | 44 | 0 | 751 | yes | yes |
| pipe8 | 1213 | 72 | 23 | 1118 | 101 | 0 | 42 | 2 | 973 | yes | yes |
| pipe12 | 1645 | 72 | 23 | 1550 | 108 | 4 | 34 | 0 | 1404 | yes | yes |
| fold14u2 | 353 | 0 | 0 | 353 | 0 | 0 | 0 | 0 | 353 | yes | yes |
| fold14u4 | 352 | 0 | 0 | 352 | 0 | 0 | 0 | 0 | 352 | yes | yes |
| fold14u7 | 351 | 0 | 0 | 351 | 0 | 0 | 0 | 0 | 351 | yes | yes |
| fold14u14 | 351 | 0 | 0 | 351 | 0 | 0 | 0 | 0 | 351 | yes | yes |
| pipe14u2 | 1105 | 72 | 0 | 1033 | 45 | 3 | 26 | 0 | 959 | yes | yes |
| pipe14u4 | 781 | 72 | 0 | 709 | 13 | 1 | 6 | 0 | 689 | yes | yes |
| pipe14u7 | 565 | 72 | 0 | 493 | 11 | 0 | 2 | 0 | 480 | yes | yes |
| pipe14u14 | 457 | 72 | 0 | 385 | 10 | 0 | 0 | 0 | 375 | yes | yes |
| rfold14u2 | 283 | 0 | 0 | 283 | 0 | 34 | 0 | 137 | 112 | yes | yes |
| rfold14u4 | 282 | 0 | 0 | 282 | 0 | 34 | 0 | 137 | 111 | yes | yes |
| rfold14u7 | 281 | 0 | 0 | 281 | 0 | 34 | 0 | 137 | 110 | yes | yes |
| rfold14u14 | 281 | 0 | 0 | 281 | 0 | 34 | 0 | 137 | 110 | yes | yes |
| rpipe14u2 | 780 | 0 | 0 | 780 | 15 | 37 | 10 | 137 | 581 | yes | yes |
| rpipe14u4 | 555 | 0 | 0 | 555 | 13 | 35 | 7 | 137 | 363 | yes | yes |
| rpipe14u7 | 405 | 0 | 0 | 405 | 11 | 34 | 4 | 137 | 219 | yes | yes |
| rpipe14u14 | 330 | 0 | 0 | 330 | 10 | 34 | 2 | 137 | 147 | yes | yes |
| rfold8 | 283 | 0 | 0 | 283 | 0 | 34 | 0 | 137 | 112 | yes | yes |
| rfold10 | 284 | 0 | 0 | 284 | 0 | 34 | 0 | 137 | 113 | yes | yes |
| rfold12 | 284 | 0 | 0 | 284 | 0 | 34 | 0 | 137 | 113 | yes | yes |
| rfold14 | 284 | 0 | 0 | 284 | 0 | 34 | 0 | 137 | 113 | yes | yes |
| rfold14-hold0 | 284 | 0 | 0 | 284 | 0 | 34 | 0 | 137 | 113 | yes | yes |
| rfold16 | 284 | 0 | 0 | 284 | 0 | 34 | 0 | 137 | 113 | yes | yes |
| rpipe8 | 855 | 0 | 23 | 832 | 21 | 34 | 16 | 139 | 622 | yes | yes |
| rpipe10 | 1005 | 0 | 23 | 982 | 21 | 34 | 16 | 141 | 770 | yes | yes |
| rpipe12 | 1155 | 0 | 23 | 1132 | 26 | 38 | 16 | 137 | 915 | yes | yes |
| rpipe14 | 1305 | 0 | 23 | 1282 | 26 | 40 | 16 | 137 | 1063 | yes | yes |
| rpipe16 | 1455 | 0 | 23 | 1432 | 31 | 34 | 16 | 137 | 1214 | yes | yes |

**Bits removed without a message.** DC's `Constant Register Removal` and later phases also remove registers without printing OPT-1206/1207/1215. The chain identifies each such bit by name and accepts it only if the design predicts it: residual-phase bit 0, fixed by the parity of the arctangent table: pipe10 (`g_pipe_u_trig/rot_z_reg [5][0] [6][0] [7][0] [8][0]`), pipe8 (`g_pipe_u_trig/rot_z_reg [5][0] [6][0]`), rpipe8 (`g_rpipe_u_rot/rot_z_reg [5][0] [6][0]`) and rpipe10 (`g_rpipe_u_rot/rot_z_reg [5][0] [6][0] [7][0] [8][0]`); idle datapath of a rotator core (DESIGN.md 9.2): all 171 bits of `u_dp` in 19 rotator rows, some by OPT-1207 messages and the rest without one. The residual-phase bit: z0 = {2'b00, theta[13:0], 8'b0} is even and every micro-rotation adds or subtracts ATAN[i], so bit 0 of the residual after k micro-rotations is the parity of ATAN[0] + ... + ATAN[k-1], the same for every input. No pipelined row keeps one of these bits as a flip-flop (19 rows, column `residual_lsb_bits_mapped`): DC reports them as constant (OPT-1206) or, once constant, unloaded (OPT-1207) in most rows, and in the rows named here it removes those of the later stages without a message. These are the bits behind the count-only chain that did not close for pipe8 and pipe10 before this check followed bits by name.

**Scaling** (`scaling_check.csv`, common clock):

| Family | Metric | Points | Values (um^2) | Slope (um^2 per iteration) | R^2 | Spread % | Criterion | Pass |
|---|---|---|---|---|---|---|---|---|
| pipe | area_total_cell_um2 | N_ITER 6 8 10 12 14 16 | 21573 25573 29280 32981 36454 40227 | 1851.6 | 0.9996 | 60.1 | straight-line fit R^2 >= 0.98 | yes |
| pipe | area_trig_engine_um2 | N_ITER 6 8 10 12 14 16 | 8093 12179 15813 19490 23071 26844 | 1858.7 | 0.9996 | 106.7 | straight-line fit R^2 >= 0.98 | yes |
| fold | area_total_cell_um2 | N_ITER 6 8 10 12 14 16 | 18962 19030 19150 18937 18972 19031 | -0.6 | 0.0009 | 1.1 | (max - min) / mean <= 10% | yes |
| fold | area_trig_engine_um2 | N_ITER 6 8 10 12 14 16 | 5457 5439 5552 5535 5536 5593 | 13.6 | 0.7491 | 2.8 | reported only |  |
| rpipe | area_total_cell_um2 | N_ITER 8 10 12 14 16 | 17980 21101 24074 27685 30868 | 1618.0 | 0.9991 | 52.9 | straight-line fit R^2 >= 0.98 | yes |
| rpipe | area_rotator_um2 | N_ITER 8 10 12 14 16 | 17976 21101 24074 27682 30868 | 1618.1 | 0.9991 | 53.0 | straight-line fit R^2 >= 0.98 | yes |
| rfold | area_total_cell_um2 | N_ITER 8 10 12 14 16 | 9203 9059 8733 9057 9051 | -15.3 | 0.0780 | 5.2 | (max - min) / mean <= 10% | yes |
| rfold | area_rotator_um2 | N_ITER 8 10 12 14 16 | 9203 9059 8733 9057 9051 | -15.3 | 0.0780 | 5.2 | reported only |  |
| lut, fold, pipe | area_datapath_um2 | 17 configurations | min 13339 max 13597 mean 13447 |  |  | 1.9 | reported only: same RTL in every configuration |  |

![Area against N_ITER](scaling.png)

**Reruns** (`rerun_check.csv`): 39 pairs of runs of one configuration at one period in two campaigns (common against extension, common against netlists, common against sweep, extension against netlists, extension against xinit, netlists against sweep); 39 of them give the same area, cells, flip-flops, slack, critical path and power estimate, and 5 pairs that both wrote a netlist give the same netlist apart from DC's date line.

**Messages** (`messages.csv`: elaboration, compile and check_design messages of the reference run of each of the 45 configurations and variants: UNROLL = 1 rows and variants at the common clock, UNROLL > 1 rows at their achieved period). No message has severity Error. Warnings, with what each means here:

| Severity | Code | Source | Configurations | Meaning |
|---|---|---|---|---|
| Warning | DDB-74 | dc.log | 45 | the top design inherits DesignWare license information from a sub-design; bookkeeping |
| Warning | LINT-1 | check_design | 28 | check_design: a generic cell of the elaborated design drives no net (logic whose result the RTL does not use); compile removes it |
| Warning | LINT-2 | check_design | 19 | check_design: unloaded nets, e.g. the outputs of the idle `u_dp` of the rotator cores (DESIGN.md 9.2) |
| Warning | LINT-28 | check_design | 5 | check_design: unused input bits, the `theta` bits below the LUT's phase grid (truncation by design) |
| Warning | LINT-32 | check_design | 24 | check_design: pins tied to constants (the ROM address bit that is always 0, the idle `u_dp`'s inputs) |
| Warning | LINT-33 | check_design | 19 | check_design: one net on several pins of a cell (a constant on several inputs) |
| Warning | LINT-52 | check_design | 24 | check_design: constant outputs, e.g. `in_ready` = 1 of the LUT and pipelined engines |
| Warning | TIM-134 | dc.log | 6 | a high-fanout net: the ideal clock net `clk` with more than 1,000 loads; timing uses the ideal clock, so the net delay is not modelled |
| Warning | VER-61 | dc.log | 19 | unreachable `case` items in the generated ATAN/X0 functions (indices above N_ITER) |
| Warning | VO-4 | dc.log | 16 | the written netlist contains `assign` statements (constant or feed-through outputs), which Verilog simulators accept |

`cell_types.csv` lists every library cell used in those runs.

## 7. Gate-level netlists for the regression

`make netlists` (`python syn/run_synth.py xinit netlists --jobs $(JOBS)`) synthesises the netlists `tests/test_gls.py` simulates, in parallel: the netlists campaign the rows of the table below, the xinit campaign fold14u4 (the paragraph after it). Each is copied to `build/syn/gls/<config>/` (`park_core.v`, `.sdf`, `.sdc`, and `rtl_sources.json` with the campaign, period and RTL hashes). Periods: the common clock for UNROLL = 1 rows, the achieved period for the others, taken from the campaigns under `build/syn` when they synthesised the current RTL, else from this directory. Where Design Compiler is installed `make test` fails without the default netlists and its message names `make netlists`, so a fresh clone runs `make netlists test`.

| Config | Period (ns) | Period from | Met | Slack | Area | FF |
|---|---|---|---|---|---|---|
| lut256 | 1.900 | build/syn/common/campaign.json | yes | 0.000 | 17568.47 | 310 |
| fold14 | 1.900 | build/syn/common/campaign.json | yes | 0.001 | 18972.10 | 354 |
| pipe14 | 1.900 | build/syn/common/campaign.json | yes | 0.000 | 36454.16 | 1619 |
| rfold14u4 | 4.000 | build/syn/extension | yes | 0.000 | 15009.24 | 111 |
| rfold14 | 1.900 | build/syn/common/campaign.json | yes | 0.000 | 9057.44 | 113 |
| rpipe14 | 1.900 | build/syn/common/campaign.json | yes | 0.000 | 27685.43 | 1063 |

(`netlists.csv`; the campaign took 454 s of wall time with up to 7 concurrent runs.) The netlists of fold14 and rfold14 with HOLD_COEF = 0 at the common clock are in the hold campaign (`build/syn/hold/<config>-hold0_<period>ps/park_core.v`, rows `fold14-hold0` and `rfold14-hold0` of `synth_summary.csv`, campaign `hold`); `python syn/run_synth.py netlists --configs fold14-hold0 rfold14-hold0` builds them by name, and `run_synth.config_row` resolves such a name for the gate-level track's own runner.

**fold14u4 starts the regression from registers at 0.** Its netlist meets timing at its achieved period, but from the testbench's unknown start its outputs stay unknown: DC maps part of the rotation register's load path onto `MUX21X1_RVT` cells whose select comes from that register's own data, which starts unknown (the data registers have no reset, docs/DESIGN.md 4.1), and the library's simulation primitive `s_mux21x1` has no table row for an unknown select with equal data inputs, so such a multiplexer whose two inputs are both 0 still drives X. The xinit campaign therefore hands it to `build/syn/gls/` marked `register_start` 0, and `tests/test_gls.py` simulates it with every register bit of the netlist and the cell models at 0 (`rtlsim.INITIAL_ZERO`); every other netlist of the regression starts unknown (docs/DESIGN.md 8).

`syn/check_xinit.py` records both behaviours (`xinit_check.csv`): the xinit campaign's netlist runs the stimuli of `tests/test_gls.py` (protocol scenario, directed batch, two seeded random streams), scored against the integer oracle as that test scores them, once from unknown flip-flops as the regression starts them, and once from each defined start: compiled with `+vcs+initreg+random` and run with `+vcs+initreg+0`, `+1` or a seed, which set every register bit before the first edge.

| Config | Period (ns) | Start of the flip-flops | Run option | Outcome | Transactions scored | Mismatches | Latency / II (cycles) | Outputs: unknown / all | Detail |
|---|---|---|---|---|---|---|---|---|---|
| fold14u4 | 4.000 | x |  | testbench error |  |  |  | 3455 / 3479 | protocol: malformed event line 'O 14 x x'; directed: malformed event line 'O 20 x x'; random: malformed event line 'O 10 x x' |
| fold14u4 | 4.000 | 0 | `+vcs+initreg+0` | oracle | 3494 | 0 | 8 / 5 | 0 / 3479 |  |
| fold14u4 | 4.000 | 1 | `+vcs+initreg+1` | oracle | 3494 | 0 | 8 / 5 | 0 / 3479 |  |
| fold14u4 | 4.000 | seed 12345 | `+vcs+initreg+12345` | oracle | 3494 | 0 | 8 / 5 | 0 / 3479 |  |
| fold14u4 | 4.000 | seed 777 | `+vcs+initreg+777` | oracle | 3494 | 0 | 8 / 5 | 0 / 3479 |  |

(VCS Q-2020.03; the netlist is the campaign's: yes; RTL current: yes.) From unknown flip-flops 3,455 of the 3,479 outputs the testbench printed are unknown; the other 24 are all u = v = 0 (the accepted requests include 24 with x = y = 0, whose result is 0 whatever the rotation), and the harness stops at the first unknown one. From every one of the 4 defined starts the same netlist delivers the oracle's results for all 3494 transactions, at the contract latency and II. So the netlist computes the right results whatever defined values its flip-flops start from, and the unknown outputs come from the simulation model, not from the netlist; only a defined start (a harness option, or a reset of the rotation registers in the RTL) removes them. The multiplexer mechanism above was traced by hand in a waveform; this script does not test it.

## ROM lowering

No memory macro exists in this flow: the quarter-wave sine table is a `case`-statement function that DC maps to logic, in two purely combinational instances, `u_rom_a` (address `i`) and `u_rom_b` (address `2^M - i`), one per read address. At the common clock (`synth_summary.csv`):

| Config | Entries x 17 bit | Logical ROM bits | Copies | Bits incl. copies | u_rom_a area / cells | u_rom_b area / cells | ROM area | Core area |
|---|---|---|---|---|---|---|---|---|
| lut64 | 65 | 1105 | 2 | 2210 | 338.77 / 175 | 374.86 / 192 | 713.64 | 15809.03 |
| lut128 | 129 | 2193 | 2 | 4386 | 664.59 / 344 | 660.27 / 339 | 1324.85 | 16308.93 |
| lut256 | 257 | 4369 | 2 | 8738 | 1056.22 / 502 | 1542.91 / 711 | 2599.13 | 17568.47 |
| lut512 | 513 | 8721 | 2 | 17442 | 1924.12 / 926 | 3504.39 / 1560 | 5428.52 | 20470.03 |
| lut1024 | 1025 | 17425 | 2 | 34850 | 3515.57 / 1679 | 6166.80 / 2757 | 9682.38 | 24733.04 |

`u_rom_a` never sees address bit M set, so boundary optimisation leaves it only the 2^M reachable entries; `u_rom_b` receives `2^M - i`, which DC cannot bound, so it also decodes addresses above 2^M.

## Limitations

- **No layout, no clock tree.** Ideal clock with a 50 ps uncertainty; net capacitance from a statistical wire-load model and no wire resistance. results/pnr measures the effect of layout.
- **One corner.** Only ss0p95v125c; no hold, multi-corner or on-chip-variation analysis.
- **Achieved periods are ladder points.** The true limit lies within the bracket (`bracket_pct`, 2.6 % to 5.0 % after refinement); differences smaller than the bracket are not resolved.
- **Synthesis variation.** Design Compiler is deterministic (the same RTL at the same period gives the same netlist, check `reruns`), but identical RTL moves with its surroundings and constraint: in area, u_dp (park_datapath, the same RTL in every core with the datapath) spreads by 0.2 to 3.4 % over the runs that meet timing at each of 11 clock constraints, widest at 5.000 ns (22 runs, pipe14u7 9089.97 to pipe8 9397.48 um^2), 2.0 % at the common clock (18 runs); in achieved period, the 17 UNROLL = 1 cores whose identical multiplier stage fails first span 1.750 to 1.850 ns (5.7 %, two ladder steps) (`variation.csv`; syn/variation.py holds the one definition every report of this project uses). Differences below 3.4 % in area, 5.7 % in period or 9.3 % in area x time are therefore reported as ties, not as architectural effects. What this can resolve: area differences above the threshold at any constraint, and achieved periods more than two ladder steps apart near 1.8 ns. What it cannot: whether whole cores, which are different hardware and up to three times larger than u_dp, vary more or less than this one block; one-step period differences (each period is known only to its bracket); and the variation of paths other than the multiplier stage (the rotation chain and the input paths that limit the UNROLL > 1 rows and the rotators borrow the multiplier stage's). Sets of whole cores that differ in hardware (folded cores over N, whose angle table, counter and, for the rotators, gain constant change with N) are not used.
- **Ties in slack.** Stages or path classes whose failing slacks lie within 5 ps of each other are named together (section 3).
- **Power is an estimate** (`est_*`: vectorless, default toggle rate). Measured power of the netlists is in results/gls.
- **Cones overlap**: a cell feeding two cones is counted in both; the cone areas are not a partition.
- **SAED32 is an educational library**; areas compare with each other, not with a production process.

## Files

| File | Contents |
|---|---|
| `README.md` | this file (syn/write_readme.py) |
| `synth_summary.csv` | one row per run of every campaign; `period_constraint_ns` is the constraint, met or not |
| `achieved_clock.csv` | achieved period of the 17 rows of the brief (sweep), with bracket and critical path |
| `achieved_clock_extension.csv` | the same for the 26 arch-extension rows |
| `achieved_clock_ablation.csv` | the same for the -hold0 and -inputs0 variants |
| `campaigns.csv` | runs, pool, license retries, wall time per campaign; `common_period_ns` |
| `area_common.csv` | section 1 |
| `rotator_vs_datapath.csv` | section 1 |
| `fold_vs_pipe.csv` | section 1 |
| `performance.csv` | section 2 |
| `critical_paths.csv` | section 3 |
| `inputs_ablation.csv` | section 3 |
| `unroll.csv` | section 4 |
| `unroll_fit.csv` | section 4 |
| `hold.csv` | section 5 |
| `variation.csv` | sections 2, 4, 5 and Limitations: synthesis variation, the threshold of a tie |
| `xinit_check.csv` | section 7: fold14u4's netlist from unknown and from defined register values |
| `checks.csv` | section 6 |
| `ff_count_check.csv` | section 6 |
| `scaling_check.csv` | section 6 |
| `rerun_check.csv` | section 6 |
| `netlists.csv` | section 7 |
| `cell_types.csv` | cell count and area per library cell, reference run of every configuration |
| `messages.csv` | DC messages of the reference runs |
| `wire_load_models.csv` | the library's wire-load models and selection table |
| `rtl_sources.csv` | SHA-256 of every RTL file each campaign synthesised |
| `flow_sources.csv` | SHA-256 of the syn/dc_synth.tcl each campaign ran |
| `analysis_sources.csv` | SHA-256 of every file analyse_synth.py read, and whether it describes the current RTL |
| `flow_record.txt` | tool, library, settings, exact commands |
| `raw` | scrubbed DC reports and log of lut256, fold14, pipe14, rfold14, rpipe14, fold14-hold0 and rfold14-hold0 at the common clock |
| `area_common.png` | figure, shown above |
| `area_vs_period.png` | figure, shown above |
| `area_vs_period_all.png` | figure, shown above |
| `critical_paths.png` | figure, shown above |
| `hold.png` | figure, shown above |
| `pareto.png` | figure, shown above |
| `scaling.png` | figure, shown above |
| `unroll.png` | figure, shown above |

Reports and logs are scrubbed of site paths, host and user names before they are written here (`<repo>`, `<rtl_snapshot>`, `$SAED32_ROOT`, `$SYN_HOME`).
