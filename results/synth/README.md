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

**Reports added for the architecture questions** (queries that do not modify the design; the compiled netlist is the one the script compiled before they were added): the worst path of each path class (`timing_{reg2reg,in2reg,reg2out,in2out}.rpt`), every register bit after elaboration (`registers_elab.rpt`) and in the mapped netlist with its cell and whether its output feeds back to its input (`registers.rpt`), and the combinational area of logic cones the hierarchy does not separate (`cones.rpt`: the cone of the datapath's product registers, i.e. the four multipliers; the logic between the x/y pins and the first registers, i.e. the rotators' gain-compensation constant multipliers; and others).

## Campaigns

| Campaign | Finished runs | Launched | Job limit | Peak | License retries | Failed | Wall time (first start to last end) | Sum of run wall times | Shared pool |
|---|---|---|---|---|---|---|---|---|---|
| sweep | 255 | 255 | 8 | 8 | 0 | 0 | 5,854 s | 46,158 s | sweep common hold inputs extension netlists |
| extension | 228 | 228 | 8 | 8 | 0 | 0 | 10,177 s | 60,147 s | sweep common hold inputs extension netlists |
| inputs | 29 | 29 | 8 | 8 | 0 | 0 | 1,807 s | 4,066 s | sweep common hold inputs extension netlists |
| hold | 21 | 21 | 8 | 8 | 0 | 0 | 967 s | 2,718 s | sweep common hold inputs extension netlists |
| common | 27 | 27 | 8 | 8 | 0 | 0 | 735 s | 3,338 s | sweep common hold inputs extension netlists |
| netlists | 6 | 6 | 8 | 6 | 0 | 0 | 230 s | 836 s | netlists |

(`campaigns.csv`.) Campaigns named on one command line share one pool of `dc_shell` processes, so their wall times overlap; the sum of run wall times is the work each campaign took. `make synth` names all of them at once.

- **sweep**: the 17 configurations of the brief over the ladder 5.0, 4.0, 3.0, 2.5, 2.2, 2.0, 1.9, 1.8, 1.7, 1.6, 1.5, 1.4, 1.2, 1.0 ns; then each configuration's ladder is refined (on a 10 ps grid) until its smallest passing period and the largest failing period below it are within 5 % of each other (`achieved_clock.csv`).
- **extension**: the 26 arch-extension rows; each walks the same ladder downwards from 5.0 ns and stops two failing points below its smallest passing period (a row that fails at 5.0 ns is tried at 1.5 times its largest period until one passes), then refines like the sweep (`achieved_clock_extension.csv`).
- **inputs** and **hold**: the ablation variants rfold14-inputs0, rpipe14-inputs0, fold14-hold0 and rfold14-hold0, walked like the extension; the hold variants also at the common clock, with netlists (`achieved_clock_ablation.csv`).
- **common**: every UNROLL = 1 row (27) at one period, with netlists. Rule: largest achieved period of the UNROLL = 1 rows (sweep and extension campaigns), then the larger ladder periods until every one of them meets one. Attempts: 1900ps:ok. **The common clock is 1.900 ns.**
- **netlists**: the gate-level netlists of the regression (section 7).

"Achieved period" is the smallest ladder period with non-negative worst slack; the true limit lies between it and the first failing period below (`first_fail_below_ns`, `bracket_pct`).

## 1. Area at the common clock (1.900 ns)

| Config | Area | Comb. excl. buf/inv | Buf/inv | Seq. | FF | Cells | Four multipliers (share) | Sine ROMs | Engine excl. ROM | Datapath u_dp | Rotator u_rot | Rotator input scaling | Slack (ns) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| lut64 | 15809.03 | 12684.84 | 1071.73 | 2052.47 | 310 | 5071 | 10093.33 (63.8 %) | 713.64 | 1591.45 | 13503.94 | 0.00 |  | 0.000 |
| **lut256** | 17568.47 | 14271.46 | 1244.54 | 2052.47 | 310 | 5913 | 9901.45 (56.4 %) | 2599.13 | 1626.52 | 13339.00 | 0.00 |  | 0.000 |
| lut1024 | 24733.04 | 20834.47 | 1841.02 | 2057.55 | 311 | 9169 | 9926.86 (40.1 %) | 9682.38 | 1656.00 | 13394.66 | 0.00 |  | 0.000 |
| fold10 | 19149.50 | 15445.60 | 1352.05 | 2351.85 | 354 | 6295 | 10121.03 (52.9 %) |  | 5552.03 | 13597.47 | 0.00 |  | 0.000 |
| **fold14** | 18972.10 | 15324.12 | 1294.61 | 2353.37 | 354 | 6198 | 9972.86 (52.6 %) |  | 5535.51 | 13436.59 | 0.00 |  | 0.001 |
| fold16 | 19031.07 | 15367.07 | 1316.21 | 2347.78 | 354 | 6240 | 9977.19 (52.4 %) |  | 5592.95 | 13438.12 | 0.00 |  | 0.000 |
| pipe10 | 29279.68 | 19579.00 | 1867.45 | 7833.23 | 1184 | 8837 | 10045.04 (34.3 %) |  | 15813.09 | 13466.58 | 0.00 |  | 0.000 |
| **pipe14** | 36454.16 | 23422.16 | 2323.38 | 10708.61 | 1619 | 10957 | 9914.67 (27.2 %) |  | 23071.19 | 13382.97 | 0.00 |  | 0.000 |
| pipe16 | 40226.67 | 25495.98 | 2573.46 | 12157.23 | 1838 | 12123 | 9914.16 (24.6 %) |  | 26843.96 | 13382.71 | 0.00 |  | 0.001 |
| lut128 | 16308.93 | 13150.17 | 1106.29 | 2052.47 | 310 | 5375 | 9898.15 (60.7 %) | 1324.85 | 1604.67 | 13376.87 | 0.00 |  | 0.000 |
| lut512 | 20470.03 | 17023.33 | 1388.64 | 2058.06 | 311 | 7181 | 9932.71 (48.5 %) | 5428.52 | 1623.47 | 13411.69 | 0.00 |  | 0.000 |
| fold6 | 18961.94 | 15280.15 | 1338.58 | 2343.21 | 353 | 6252 | 10064.36 (53.1 %) |  | 5456.73 | 13505.21 | 0.00 |  | 0.001 |
| fold8 | 19030.30 | 15347.25 | 1340.36 | 2342.70 | 353 | 6279 | 10118.74 (53.2 %) |  | 5439.44 | 13590.86 | 0.00 |  | 0.000 |
| fold12 | 18936.52 | 15286.76 | 1298.93 | 2350.83 | 354 | 6200 | 9928.39 (52.4 %) |  | 5535.26 | 13398.73 | 0.00 |  | 0.000 |
| pipe6 | 21573.01 | 15258.30 | 1344.17 | 4970.55 | 751 | 6488 | 10049.36 (46.6 %) |  | 8092.96 | 13480.05 | 0.00 |  | 0.001 |
| pipe8 | 25572.73 | 17542.29 | 1591.45 | 6438.99 | 973 | 7682 | 9974.90 (39.0 %) |  | 12178.58 | 13394.15 | 0.00 |  | 0.000 |
| pipe12 | 32981.03 | 21531.08 | 2163.02 | 9286.93 | 1404 | 9955 | 10051.40 (30.5 %) |  | 19489.80 | 13491.23 | 0.00 |  | 0.000 |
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

(`area_common.csv`; every run met the common clock. Areas in um^2. "Four multipliers" is the combinational area in the fan-in cone of the datapath's four product registers, inside `u_dp`; "rotator input scaling" is the combinational area between the x/y pins and the first registers, i.e. the two gain-compensation constant multipliers, their rounding, the quarter turn and the load multiplexers of the rotator. Blocks: sine ROMs = table, engine = `u_trig` without the ROMs, datapath = `u_dp`, rotator = `u_rot`; the remainder at top level is at most 6.35 um^2.)

- **The four 16 x 18 multipliers** take 9,898 to 10,121 um^2 in the 17 configurations with the datapath, 24.6 % to 63.8 % of the core; lut256 56.4 %, fold14 52.6 % and pipe14 27.2 %. The whole datapath `u_dp` is 33.3 % to 85.4 % of these cores.
- **rfold14 against fold14** (folded): 9,057.44 against 18,972.10 um^2, -52.3 %. The rotator removes the datapath (13,436.59 um^2, of it 9,972.86 um^2 multipliers) and the coefficient engine (5,535.51 um^2), and adds the rotator (9,057.44 um^2), of which 4,513.09 um^2 lie between the x/y pins and the first register (gain compensation, quarter turn, load). Flip-flops 354 -> 113.
- **rpipe14 against pipe14** (pipelined): 27,685.43 against 36,454.16 um^2, -24.1 %. The rotator removes the datapath (13,382.97 um^2, of it 9,914.67 um^2 multipliers) and the coefficient engine (23,071.19 um^2), and adds the rotator (27,681.62 um^2), of which 4,476.24 um^2 lie between the x/y pins and the first register (gain compensation, quarter turn, load). Flip-flops 1619 -> 1063.

| Schedule | N | Datapath core | Rotator core | Area change | Removed: datapath (multipliers) | Removed: engine | Added: rotator (input scaling) | FF | Cells |
|---|---|---|---|---|---|---|---|---|---|
| folded | 8 | fold8 19030.30 | rfold8 9203.32 | -9826.98 (-51.6 %) | 13590.86 (10118.74) | 5439.44 | 9203.32 (4791.63) | 353 -> 112 | 6279 -> 3502 |
| folded | 10 | fold10 19149.50 | rfold10 9058.96 | -10090.54 (-52.7 %) | 13597.47 (10121.03) | 5552.03 | 9058.96 (4562.65) | 354 -> 113 | 6295 -> 3422 |
| folded | 12 | fold12 18936.52 | rfold12 8732.64 | -10203.88 (-53.9 %) | 13398.73 (9928.39) | 5535.26 | 8732.64 (4036.06) | 354 -> 113 | 6200 -> 3332 |
| folded | 14 | fold14 18972.10 | rfold14 9057.44 | -9914.66 (-52.3 %) | 13436.59 (9972.86) | 5535.51 | 9057.44 (4513.09) | 354 -> 113 | 6198 -> 3455 |
| folded | 16 | fold16 19031.07 | rfold16 9051.08 | -9979.99 (-52.4 %) | 13438.12 (9977.19) | 5592.95 | 9051.08 (4533.17) | 354 -> 113 | 6240 -> 3416 |
| pipelined | 8 | pipe8 25572.73 | rpipe8 17980.18 | -7592.55 (-29.7 %) | 13394.15 (9974.90) | 12178.58 | 17976.37 (4676.76) | 973 -> 622 | 7682 -> 5962 |
| pipelined | 10 | pipe10 29279.68 | rpipe10 21101.07 | -8178.61 (-27.9 %) | 13466.58 (10045.04) | 15813.09 | 21101.07 (4375.34) | 1184 -> 770 | 8837 -> 6998 |
| pipelined | 12 | pipe12 32981.03 | rpipe12 24073.79 | -8907.24 (-27.0 %) | 13491.23 (10051.40) | 19489.80 | 24073.79 (4016.24) | 1404 -> 915 | 9955 -> 7937 |
| pipelined | 14 | pipe14 36454.16 | rpipe14 27685.43 | -8768.73 (-24.1 %) | 13382.97 (9914.67) | 23071.19 | 27681.62 (4476.24) | 1619 -> 1063 | 10957 -> 9136 |
| pipelined | 16 | pipe16 40226.67 | rpipe16 30867.57 | -9359.10 (-23.3 %) | 13382.71 (9914.16) | 26843.96 | 30867.57 (4357.55) | 1838 -> 1214 | 12123 -> 10160 |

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

| Config | U | Latency (cycles) | II (cycles) | Achieved period (ns) | MHz | First fail below (ns) | Area (um^2) | FF | Time per transform II x P (ns) | Latency (ns) | Throughput (M transforms/s) | Area x time (um^2 ns) | Limiting path class | Pareto |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| lut64 |  | 4 | 1 | 1.750 | 571.4 | 1.700 | 16439.30 | 310 | 1.750 | 7.000 | 571.4 | 28769 | reg2reg | yes |
| **lut256** |  | 4 | 1 | 1.750 | 571.4 | 1.700 | 18318.70 | 310 | 1.750 | 7.000 | 571.4 | 32058 | reg2reg |  |
| lut1024 |  | 4 | 1 | 1.800 | 555.6 | 1.750 | 25510.97 | 311 | 1.800 | 7.200 | 555.6 | 45920 | reg2reg=in2reg |  |
| fold10 | 1 | 14 | 11 | 1.750 | 571.4 | 1.700 | 19752.33 | 354 | 19.250 | 24.500 | 51.9 | 380232 | reg2reg |  |
| **fold14** | 1 | 18 | 15 | 1.800 | 555.6 | 1.750 | 19214.56 | 354 | 27.000 | 32.400 | 37.0 | 518793 | reg2reg |  |
| fold16 | 1 | 20 | 17 | 1.750 | 571.4 | 1.700 | 19679.13 | 354 | 29.750 | 35.000 | 33.6 | 585454 | reg2reg |  |
| pipe10 | 1 | 14 | 1 | 1.750 | 571.4 | 1.700 | 30226.11 | 1184 | 1.750 | 24.500 | 571.4 | 52896 | reg2reg |  |
| **pipe14** | 1 | 18 | 1 | 1.800 | 555.6 | 1.750 | 37250.90 | 1620 | 1.800 | 32.400 | 555.6 | 67052 | reg2reg |  |
| pipe16 | 1 | 20 | 1 | 1.750 | 571.4 | 1.700 | 41575.42 | 1837 | 1.750 | 35.000 | 571.4 | 72757 | reg2reg |  |
| lut128 |  | 4 | 1 | 1.800 | 555.6 | 1.750 | 16594.33 | 310 | 1.800 | 7.200 | 555.6 | 29870 | reg2reg |  |
| lut512 |  | 4 | 1 | 1.750 | 571.4 | 1.700 | 21007.03 | 311 | 1.750 | 7.000 | 571.4 | 36762 | reg2reg=in2reg |  |
| fold6 | 1 | 10 | 7 | 1.850 | 540.5 | 1.800 | 19073.51 | 353 | 12.950 | 18.500 | 77.2 | 247002 | reg2reg |  |
| fold8 | 1 | 12 | 9 | 1.750 | 571.4 | 1.700 | 19554.60 | 353 | 15.750 | 21.000 | 63.5 | 307985 | reg2reg |  |
| fold12 | 1 | 16 | 13 | 1.750 | 571.4 | 1.700 | 19689.30 | 354 | 22.750 | 28.000 | 44.0 | 447932 | reg2reg |  |
| pipe6 | 1 | 10 | 1 | 1.750 | 571.4 | 1.700 | 22256.91 | 752 | 1.750 | 17.500 | 571.4 | 38950 | reg2reg |  |
| pipe8 | 1 | 12 | 1 | 1.750 | 571.4 | 1.700 | 26551.69 | 975 | 1.750 | 21.000 | 571.4 | 46465 | reg2reg |  |
| pipe12 | 1 | 16 | 1 | 1.750 | 571.4 | 1.700 | 34092.40 | 1402 | 1.750 | 28.000 | 571.4 | 59662 | reg2reg |  |
| fold14u2 | 2 | 11 | 8 | 2.500 | 400.0 | 2.420 | 20815.66 | 353 | 20.000 | 27.500 | 50.0 | 416313 | reg2reg |  |
| fold14u4 | 4 | 8 | 5 | 4.000 | 250.0 | 3.880 | 22225.91 | 352 | 20.000 | 32.000 | 50.0 | 444518 | reg2reg |  |
| fold14u7 | 7 | 6 | 3 | 5.940 | 168.4 | 5.780 | 28803.16 | 351 | 17.820 | 35.640 | 56.1 | 513272 | reg2reg |  |
| fold14u14 | 14 | 5 | 2 | 9.380 | 106.6 | 9.140 | 37168.81 | 351 | 18.760 | 46.900 | 53.3 | 697287 | reg2reg |  |
| pipe14u2 | 2 | 11 | 1 | 1.800 | 555.6 | 1.750 | 36876.29 | 959 | 1.800 | 19.800 | 555.6 | 66377 | reg2reg |  |
| pipe14u4 | 4 | 8 | 1 | 3.120 | 320.5 | 3.000 | 30487.62 | 689 | 3.120 | 24.960 | 320.5 | 95121 | reg2reg |  |
| pipe14u7 | 7 | 6 | 1 | 5.000 | 200.0 | 4.750 | 28470.48 | 480 | 5.000 | 30.000 | 200.0 | 142352 | reg2reg |  |
| pipe14u14 | 14 | 5 | 1 | 8.910 | 112.2 | 8.680 | 32423.18 | 375 | 8.910 | 44.550 | 112.2 | 288891 | reg2reg |  |
| rfold14u2 | 2 | 9 | 8 | 2.420 | 413.2 | 2.350 | 11694.69 | 112 | 19.360 | 21.780 | 51.7 | 226409 | reg2reg |  |
| rfold14u4 | 4 | 6 | 5 | 4.000 | 250.0 | 3.880 | 15009.24 | 111 | 20.000 | 24.000 | 50.0 | 300185 | reg2reg |  |
| rfold14u7 | 7 | 4 | 3 | 6.250 | 160.0 | 5.940 | 21339.46 | 110 | 18.750 | 25.000 | 53.3 | 400115 | reg2reg |  |
| rfold14u14 | 14 | 3 | 2 | 9.850 | 101.5 | 9.380 | 29871.07 | 110 | 19.700 | 29.550 | 50.8 | 588460 | reg2reg |  |
| rpipe14u2 | 2 | 9 | 1 | 1.900 | 526.3 | 1.850 | 29168.62 | 581 | 1.900 | 17.100 | 526.3 | 55420 | reg2reg=in2reg |  |
| rpipe14u4 | 4 | 6 | 1 | 3.250 | 307.7 | 3.120 | 26416.49 | 363 | 3.250 | 19.500 | 307.7 | 85854 | reg2reg |  |
| rpipe14u7 | 7 | 4 | 1 | 5.160 | 193.8 | 5.000 | 24825.29 | 219 | 5.160 | 20.640 | 193.8 | 128098 | reg2reg |  |
| rpipe14u14 | 14 | 3 | 1 | 9.380 | 106.6 | 9.140 | 26626.92 | 147 | 9.380 | 28.140 | 106.6 | 249761 | reg2reg |  |
| rfold8 | 1 | 10 | 9 | 1.900 | 526.3 | 1.850 | 9203.32 | 112 | 17.100 | 19.000 | 58.5 | 157377 | reg2reg=in2reg | yes |
| rfold10 | 1 | 12 | 11 | 1.850 | 540.5 | 1.800 | 9254.15 | 113 | 20.350 | 22.200 | 49.1 | 188322 | reg2reg=in2reg |  |
| rfold12 | 1 | 14 | 13 | 1.850 | 540.5 | 1.800 | 8916.64 | 113 | 24.050 | 25.900 | 41.6 | 214445 | reg2reg | yes |
| **rfold14** | 1 | 16 | 15 | 1.850 | 540.5 | 1.800 | 9184.00 | 113 | 27.750 | 29.600 | 36.0 | 254856 | reg2reg=in2reg |  |
| rfold16 | 1 | 18 | 17 | 1.900 | 526.3 | 1.850 | 9051.08 | 113 | 32.300 | 34.200 | 31.0 | 292350 | reg2reg=in2reg |  |
| rpipe8 | 1 | 10 | 1 | 1.850 | 540.5 | 1.800 | 18423.41 | 622 | 1.850 | 18.500 | 540.5 | 34083 | in2reg |  |
| rpipe10 | 1 | 12 | 1 | 1.900 | 526.3 | 1.850 | 21101.07 | 770 | 1.900 | 22.800 | 526.3 | 40092 | in2reg |  |
| rpipe12 | 1 | 14 | 1 | 1.850 | 540.5 | 1.800 | 24299.47 | 915 | 1.850 | 25.900 | 540.5 | 44954 | in2reg |  |
| **rpipe14** | 1 | 16 | 1 | 1.850 | 540.5 | 1.800 | 27843.51 | 1063 | 1.850 | 29.600 | 540.5 | 51510 | in2reg |  |
| rpipe16 | 1 | 18 | 1 | 1.850 | 540.5 | 1.800 | 31196.18 | 1214 | 1.850 | 33.300 | 540.5 | 57713 | reg2reg=in2reg |  |

(`performance.csv`; stage: post-synthesis, pre-layout static timing on the NLDM slow corner ss0p95v125c, ideal clock network, wire-load model ForQA in top mode, best_case_tree interconnect (net capacitance only, no wire RC delay). Latency and II as observed by the regression; time per transform is the interval between independent transforms at full rate, latency the time from input to output transfer of one transform; area x time = area x II x period.)

**Pareto front** (no other configuration is both smaller and faster per transform): lut64 (1.750 ns, 16,439 um^2), rfold8 (17.100 ns, 9,203 um^2) and rfold12 (24.050 ns, 8,917 um^2). Fastest per transform: lut64 (1.750 ns, 571.4 M transforms/s); smallest: rfold12 (8,917 um^2); smallest area x time: lut64 (28,769 um^2 ns). The front weighs area against time only; the accuracy of each configuration (which of them meet the 0.01 p.u. target) is in results/accuracy.

![Area against time per transform](pareto.png)

![Area against clock constraint](area_vs_period.png)

![Area against clock constraint, every UNROLL = 1 configuration](area_vs_period_all.png)

Tightening the constraint from 5.0 ns to the achieved period costs 37.8 % to 80.1 % more area in the 27 UNROLL = 1 configurations (`area_growth_pct` of the achieved-clock files): DC buys speed with area, most of it in the multipliers and adders.

## 3. What limits each clock

| Config | Achieved period (ns) | Limiting class | Worst path | Arrival (ns) | reg2reg slack | reg2reg arrival | in2reg slack | in2reg arrival | reg2out slack |
|---|---|---|---|---|---|---|---|---|---|
| lut64 | 1.750 | reg2reg | `g_lut_u_trig/out_x_reg_5_` -> `u_dp/p_xs_reg_31_` | 1.651 | 0.000 | 1.651 | 0.088 | 1.560 | 1.166 |
| lut256 | 1.750 | reg2reg | `g_lut_u_trig/out_x_reg_5_` -> `u_dp/p_xs_reg_30_` | 1.651 | 0.000 | 1.651 | 0.001 | 1.647 | 1.166 |
| lut1024 | 1.800 | reg2reg=in2reg | `theta[7]` -> `g_lut_u_trig/a_l1_reg_7_` | 1.705 | 0.000 | 1.701 | 0.000 | 1.705 | 1.206 |
| fold10 | 1.750 | reg2reg | `g_fold_u_trig/out_x_reg_10_` -> `u_dp/p_xc_reg_24_` | 1.651 | 0.000 | 1.651 | 0.679 | 0.877 | 1.105 |
| fold14 | 1.800 | reg2reg | `g_fold_u_trig/out_x_reg_15_` -> `u_dp/p_xc_reg_27_` | 1.701 | 0.000 | 1.701 | 0.759 | 0.845 | 1.202 |
| fold16 | 1.750 | reg2reg | `g_fold_u_trig/out_y_reg_3_` -> `u_dp/p_ys_reg_30_` | 1.651 | 0.000 | 1.651 | 0.703 | 0.959 | 1.000 |
| pipe10 | 1.750 | reg2reg | `g_pipe_u_trig/out_x_reg_11_` -> `u_dp/p_xc_reg_27_` | 1.651 | 0.000 | 1.651 | 1.159 | 0.415 | 1.166 |
| pipe14 | 1.800 | reg2reg | `g_pipe_u_trig/out_x_reg_11_` -> `u_dp/p_xs_reg_28_` | 1.700 | 0.000 | 1.700 | 1.210 | 0.420 | 1.206 |
| pipe16 | 1.750 | reg2reg | `g_pipe_u_trig/out_x_reg_13_` -> `u_dp/p_xc_reg_28_` | 1.651 | 0.000 | 1.651 | 1.164 | 0.414 | 1.166 |
| lut128 | 1.800 | reg2reg | `g_lut_u_trig/out_y_reg_5_` -> `u_dp/p_ys_reg_28_` | 1.700 | 0.001 | 1.700 | 0.007 | 1.709 | 1.206 |
| lut512 | 1.750 | reg2reg=in2reg | `g_lut_u_trig/out_x_reg_1_` -> `u_dp/p_xc_reg_28_` | 1.651 | 0.000 | 1.651 | 0.000 | 1.649 | 1.166 |
| fold6 | 1.850 | reg2reg | `g_fold_u_trig/out_y_reg_11_` -> `u_dp/p_ys_reg_29_` | 1.751 | 0.000 | 1.751 | 0.835 | 0.854 | 1.110 |
| fold8 | 1.750 | reg2reg | `u_dp/mode_d1_reg` -> `u_dp/v_reg_9_` | 1.650 | 0.000 | 1.650 | 0.722 | 0.832 | 0.993 |
| fold12 | 1.750 | reg2reg | `g_fold_u_trig/out_y_reg_2_` -> `u_dp/p_yc_reg_31_` | 1.651 | 0.000 | 1.651 | 0.607 | 0.954 | 0.992 |
| pipe6 | 1.750 | reg2reg | `g_pipe_u_trig/out_y_reg_1_` -> `u_dp/p_yc_reg_29_` | 1.651 | 0.000 | 1.651 | 1.179 | 0.402 | 1.166 |
| pipe8 | 1.750 | reg2reg | `g_pipe_u_trig/out_y_reg_1_` -> `u_dp/p_ys_reg_32_` | 1.651 | 0.000 | 1.651 | 1.169 | 0.408 | 1.166 |
| pipe12 | 1.750 | reg2reg | `g_pipe_u_trig/out_x_reg_5_` -> `u_dp/p_xc_reg_32_` | 1.651 | 0.000 | 1.651 | 1.148 | 0.423 | 1.166 |
| fold14u2 | 2.500 | reg2reg | `g_fold_u_trig/cnt_reg_2_` -> `g_fold_u_trig/rot_reg_x__13_` | 2.400 | 0.000 | 2.400 | 1.234 | 1.077 | 1.747 |
| fold14u4 | 4.000 | reg2reg | `g_fold_u_trig/cnt_reg_0_` -> `g_fold_u_trig/rot_reg_y__15_` | 3.900 | 0.001 | 3.900 | 2.337 | 1.564 | 2.844 |
| fold14u7 | 5.940 | reg2reg | `g_fold_u_trig/cnt_reg_0_` -> `g_fold_u_trig/rot_reg_x__21_` | 5.859 | 0.000 | 5.859 | 3.802 | 2.058 | 4.383 |
| fold14u14 | 9.380 | reg2reg | `g_fold_u_trig/rot_reg_z__23_` -> `g_fold_u_trig/rot_reg_x__23_` | 9.280 | 0.000 | 9.280 | 6.761 | 2.538 | 7.201 |
| pipe14u2 | 1.800 | reg2reg | `g_pipe_u_trig/rot_z_reg_4__23_` -> `g_pipe_u_trig/rot_y_reg_5__17_` | 1.715 | 0.000 | 1.715 | 1.214 | 0.415 | 1.206 |
| pipe14u4 | 3.120 | reg2reg | `g_pipe_u_trig/rot_z_reg_1__21_` -> `g_pipe_u_trig/rot_x_reg_2__22_` | 3.020 | 0.000 | 3.020 | 2.234 | 0.703 | 2.262 |
| pipe14u7 | 5.000 | reg2reg | `g_pipe_u_trig/rot_z_reg_1__21_` -> `g_pipe_u_trig/rot_y_reg_2__18_` | 4.900 | 0.000 | 4.900 | 3.766 | 1.060 | 3.766 |
| pipe14u14 | 8.910 | reg2reg | `g_pipe_u_trig/rot_z_reg_0__21_` -> `g_pipe_u_trig/rot_x_reg_1__15_` | 8.810 | 0.000 | 8.810 | 6.907 | 1.832 | 6.894 |
| rfold14u2 | 2.420 | reg2reg | `g_rfold_u_rot/cnt_reg_1_` -> `g_rfold_u_rot/rot_reg_x__20_` | 2.321 | 0.000 | 2.321 | 0.006 | 2.315 | 1.702 |
| rfold14u4 | 4.000 | reg2reg | `g_rfold_u_rot/cnt_reg_0_` -> `g_rfold_u_rot/rot_reg_x__16_` | 3.906 | 0.000 | 3.906 | 0.342 | 3.565 | 2.966 |
| rfold14u7 | 6.250 | reg2reg | `g_rfold_u_rot/cnt_reg_0_` -> `g_rfold_u_rot/rot_reg_x__22_` | 6.151 | 0.000 | 6.151 | 0.557 | 5.594 | 4.766 |
| rfold14u14 | 9.850 | reg2reg | `g_rfold_u_rot/rot_reg_z__23_` -> `g_rfold_u_rot/rot_reg_x__21_` | 9.751 | 0.000 | 9.751 | 3.382 | 6.369 | 7.638 |
| rpipe14u2 | 1.900 | reg2reg=in2reg | `x[8]` -> `g_rpipe_u_rot/rot_x_reg_0__12_` | 1.805 | 0.000 | 1.801 | 0.000 | 1.805 | 1.286 |
| rpipe14u4 | 3.250 | reg2reg | `g_rpipe_u_rot/rot_z_reg_1__20_` -> `g_rpipe_u_rot/rot_y_reg_2__23_` | 3.150 | 0.000 | 3.150 | 0.268 | 2.877 | 2.366 |
| rpipe14u7 | 5.160 | reg2reg | `g_rpipe_u_rot/rot_z_reg_1__21_` -> `g_rpipe_u_rot/rot_y_reg_2__17_` | 5.059 | 0.000 | 5.059 | 0.143 | 4.918 | 3.894 |
| rpipe14u14 | 9.380 | reg2reg | `g_rpipe_u_rot/rot_z_reg_0__21_` -> `g_rpipe_u_rot/rot_y_reg_1__24_` | 9.281 | 0.000 | 9.281 | 3.246 | 6.051 | 7.270 |
| rfold8 | 1.900 | reg2reg=in2reg | `x[2]` -> `g_rfold_u_rot/rot_reg_y__22_` | 1.805 | 0.000 | 1.801 | 0.000 | 1.805 | 1.284 |
| rfold10 | 1.850 | reg2reg=in2reg | `x[2]` -> `g_rfold_u_rot/rot_reg_x__13_` | 1.751 | 0.000 | 1.749 | 0.000 | 1.751 | 1.236 |
| rfold12 | 1.850 | reg2reg | `g_rfold_u_rot/cnt_reg_0_` -> `g_rfold_u_rot/rot_reg_y__20_` | 1.749 | 0.000 | 1.749 | 0.001 | 1.754 | 1.215 |
| rfold14 | 1.850 | reg2reg=in2reg | `y[7]` -> `g_rfold_u_rot/rot_reg_x__23_` | 1.751 | 0.000 | 1.768 | 0.000 | 1.751 | 1.240 |
| rfold16 | 1.900 | reg2reg=in2reg | `y[8]` -> `g_rfold_u_rot/rot_reg_y__22_` | 1.799 | 0.000 | 1.804 | 0.000 | 1.799 | 1.278 |
| rpipe8 | 1.850 | in2reg | `x[1]` -> `g_rpipe_u_rot/rot_x_reg_0__20_` | 1.751 | 0.008 | 1.754 | 0.000 | 1.751 | 1.246 |
| rpipe10 | 1.900 | in2reg | `y[0]` -> `g_rpipe_u_rot/rot_x_reg_0__22_` | 1.804 | 0.002 | 1.810 | 0.000 | 1.804 | 1.286 |
| rpipe12 | 1.850 | in2reg | `x[7]` -> `g_rpipe_u_rot/rot_y_reg_0__17_` | 1.755 | 0.008 | 1.754 | 0.000 | 1.755 | 1.246 |
| rpipe14 | 1.850 | in2reg | `y[4]` -> `g_rpipe_u_rot/rot_x_reg_0__21_` | 1.753 | 0.001 | 1.761 | 0.000 | 1.753 | 1.246 |
| rpipe16 | 1.850 | reg2reg=in2reg | `g_rpipe_u_rot/rot_z_reg_4__21_` -> `g_rpipe_u_rot/rot_y_reg_5__24_` | 1.762 | 0.000 | 1.762 | 0.000 | 1.753 | 1.246 |

(`critical_paths.csv`, which also holds every UNROLL = 1 row at the common clock; stage: post-synthesis, pre-layout static timing on the NLDM slow corner ss0p95v125c, ideal clock network, wire-load model ForQA in top mode, best_case_tree interconnect (net capacitance only, no wire RC delay). Path classes: register to register (reg2reg), input pin to register (in2reg, its arrival includes the 0.2 x period input delay), register to output pin (reg2out); input to output has no path in any run. In every run of every campaign the worst slack equals the smallest of the class slacks (check `path-class split`, section 6), so the split covers every constrained path.)

- **lut256** (1.750 ns): worst path reg2reg, from the engine's coefficient register to a product register of the datapath (after the multipliers) (`g_lut_u_trig/out_x_reg_5_` -> `u_dp/p_xs_reg_30_`); reg2reg slack 0.000 ns, in2reg slack 0.001 ns.
- **fold14** (1.800 ns): worst path reg2reg, from the engine's coefficient register to a product register of the datapath (after the multipliers) (`g_fold_u_trig/out_x_reg_15_` -> `u_dp/p_xc_reg_27_`); reg2reg slack 0.000 ns, in2reg slack 0.759 ns.
- **pipe14** (1.800 ns): worst path reg2reg, from the engine's coefficient register to a product register of the datapath (after the multipliers) (`g_pipe_u_trig/out_x_reg_11_` -> `u_dp/p_xs_reg_28_`); reg2reg slack 0.000 ns, in2reg slack 1.210 ns.
- **rfold14** (1.850 ns): worst path reg2reg=in2reg, from input pin `y[7]` to a rotation register of the rotator (`y[7]` -> `g_rfold_u_rot/rot_reg_x__23_`); reg2reg slack 0.000 ns, in2reg slack 0.000 ns.
- **rpipe14** (1.850 ns): worst path in2reg, from input pin `y[4]` to a rotation register of the rotator (`y[4]` -> `g_rpipe_u_rot/rot_x_reg_0__21_`); reg2reg slack 0.001 ns, in2reg slack 0.000 ns.

**Configurations with the datapath** (UNROLL = 1, at their achieved clocks): the worst path ends at a product register (multiplier stage) in 15 (lut64, lut256, fold10, fold14, fold16, pipe10, pipe14, pipe16, lut128, lut512, fold6, fold12, pipe6, pipe8 and pipe12); at a LUT register fed from the theta pins in 1 (lut1024); at a datapath output register (sum stage) in 1 (fold8). The multiplier stage of the shared datapath sets the clock of 15 of these 17; the other worst paths end at zero slack as well, at the same achieved period within one ladder step, so the multiplier stage, the sum stage and the LUT's ROM path are about equally long there.

**Rotator cores** (UNROLL = 1): limiting class rfold8 reg2reg=in2reg at 1.900 ns; rfold10 reg2reg=in2reg at 1.850 ns; rfold12 reg2reg at 1.850 ns; rfold14 reg2reg=in2reg at 1.850 ns; rfold16 reg2reg=in2reg at 1.900 ns; rpipe8 in2reg at 1.850 ns; rpipe10 in2reg at 1.900 ns; rpipe12 in2reg at 1.850 ns; rpipe14 in2reg at 1.850 ns; rpipe16 reg2reg=in2reg at 1.850 ns. `in2reg` is the path from the x, y or theta pins (after the 0.2 x period input delay) through the gain-compensation multiplication, rounding and quarter turn into the first rotation register; `reg2reg=in2reg` means both classes end at zero slack.

**rfold14 without the input paths.** Declaring every path from a data input false (`CONSTRAIN_INPUTS = 0`, ablation), rfold14 closes at 1.550 ns instead of 1.850 ns (16.2 %, limiting class then reg2reg; brackets 3.2 % and 2.7 %): that is how fast its own stages run when the input cycle is not the limit. Area there 7,523 um^2 against 9,184 um^2 (`inputs_ablation.csv`).

**rpipe14 without the input paths.** Declaring every path from a data input false (`CONSTRAIN_INPUTS = 0`, ablation), rpipe14 closes at 1.100 ns instead of 1.850 ns (40.5 %, limiting class then reg2reg; brackets 4.5 % and 2.7 %): that is how fast its own stages run when the input cycle is not the limit. Area there 31,402 um^2 against 27,844 um^2 (`inputs_ablation.csv`).

![Path delay per class at the achieved clock](critical_paths.png)

## 4. Does unfolding pay? (UNROLL at N = 14)

| Config | U | C | Latency | II | Achieved period (ns) | Bracket % | Area | FF | II x P (ns) | Latency x P (ns) | Area x time | Limit | Worst arrival (ns) | Period per added micro-rotation (ns) | Optimum |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| fold14 | 1 | 14 | 18 | 15 | 1.800 | 2.8 | 19214.56 | 354 | 27.000 | 32.400 | 518793 | reg2reg | 1.701 |  |  |
| fold14u2 | 2 | 7 | 11 | 8 | 2.500 | 3.2 | 20815.66 | 353 | 20.000 | 27.500 | 416313 | reg2reg | 2.400 | 0.700 |  smallest A x T |
| fold14u4 | 4 | 4 | 8 | 5 | 4.000 | 3.0 | 22225.91 | 352 | 20.000 | 32.000 | 444518 | reg2reg | 3.900 | 0.750 |  |
| fold14u7 | 7 | 2 | 6 | 3 | 5.940 | 2.7 | 28803.16 | 351 | 17.820 | 35.640 | 513272 | reg2reg | 5.859 | 0.647 | fastest |
| fold14u14 | 14 | 1 | 5 | 2 | 9.380 | 2.6 | 37168.81 | 351 | 18.760 | 46.900 | 697287 | reg2reg | 9.280 | 0.491 |  |
| pipe14 | 1 | 14 | 18 | 1 | 1.800 | 2.8 | 37250.90 | 1620 | 1.800 | 32.400 | 67052 | reg2reg | 1.700 |  | fastest |
| pipe14u2 | 2 | 7 | 11 | 1 | 1.800 | 2.8 | 36876.29 | 959 | 1.800 | 19.800 | 66377 | reg2reg | 1.715 | 0.000 | fastest smallest A x T |
| pipe14u4 | 4 | 4 | 8 | 1 | 3.120 | 3.8 | 30487.62 | 689 | 3.120 | 24.960 | 95121 | reg2reg | 3.020 | 0.660 |  |
| pipe14u7 | 7 | 2 | 6 | 1 | 5.000 | 5.0 | 28470.48 | 480 | 5.000 | 30.000 | 142352 | reg2reg | 4.900 | 0.627 |  |
| pipe14u14 | 14 | 1 | 5 | 1 | 8.910 | 2.6 | 32423.18 | 375 | 8.910 | 44.550 | 288891 | reg2reg | 8.810 | 0.559 |  |
| rfold14 | 1 | 14 | 16 | 15 | 1.850 | 2.7 | 9184.00 | 113 | 27.750 | 29.600 | 254856 | reg2reg=in2reg | 1.751 |  |  |
| rfold14u2 | 2 | 7 | 9 | 8 | 2.420 | 2.9 | 11694.69 | 112 | 19.360 | 21.780 | 226409 | reg2reg | 2.321 | 0.570 |  smallest A x T |
| rfold14u4 | 4 | 4 | 6 | 5 | 4.000 | 3.0 | 15009.24 | 111 | 20.000 | 24.000 | 300185 | reg2reg | 3.906 | 0.790 |  |
| rfold14u7 | 7 | 2 | 4 | 3 | 6.250 | 5.0 | 21339.46 | 110 | 18.750 | 25.000 | 400115 | reg2reg | 6.151 | 0.750 | fastest |
| rfold14u14 | 14 | 1 | 3 | 2 | 9.850 | 4.8 | 29871.07 | 110 | 19.700 | 29.550 | 588460 | reg2reg | 9.751 | 0.514 |  |
| rpipe14 | 1 | 14 | 16 | 1 | 1.850 | 2.7 | 27843.51 | 1063 | 1.850 | 29.600 | 51510 | in2reg | 1.753 |  | fastest smallest A x T |
| rpipe14u2 | 2 | 7 | 9 | 1 | 1.900 | 2.6 | 29168.62 | 581 | 1.900 | 17.100 | 55420 | reg2reg=in2reg | 1.805 | 0.050 |  |
| rpipe14u4 | 4 | 4 | 6 | 1 | 3.250 | 4.0 | 26416.49 | 363 | 3.250 | 19.500 | 85854 | reg2reg | 3.150 | 0.675 |  |
| rpipe14u7 | 7 | 2 | 4 | 1 | 5.160 | 3.1 | 24825.29 | 219 | 5.160 | 20.640 | 128098 | reg2reg | 5.059 | 0.637 |  |
| rpipe14u14 | 14 | 1 | 3 | 1 | 9.380 | 2.6 | 26626.92 | 147 | 9.380 | 28.140 | 249761 | reg2reg | 9.281 | 0.603 |  |

(`unroll.csv`; each row at its own achieved clock; stage: post-synthesis, pre-layout static timing on the NLDM slow corner ss0p95v125c, ideal clock network, wire-load model ForQA in top mode, best_case_tree interconnect (net capacitance only, no wire RC delay). "Period per added micro-rotation" is the change of the achieved period from the previous row divided by the change in UNROLL; its resolution is the bracket of both rows.)

Of the 16 rows with UNROLL > 1, pipe14u2 (1.800 ns) and rpipe14u2 (1.900 ns) close at or below the common clock of 1.900 ns; the others miss it.

- **fold14** (unfolding pays in throughput): time per transform 27.000 ns at U = 1, shortest 17.820 ns at U = 7 (-34.0 %, area 19,215 -> 28,803 um^2); latency 32.400 ns at U = 1, shortest 27.500 ns at U = 2 (-15.1 %); smallest area x time at U = 2 (416,313 um^2 ns against 518,793 at U = 1); flip-flops 354 at U = 1, 351 at U = 14. Period per added micro-rotation between successive rows: 0.700, 0.750, 0.647, 0.491 ns.
- **pipe14** (unfolding does not pay in throughput (II is already 1, a longer period only slows it)): time per transform 1.800 ns at U = 1, shortest 1.800 ns at U = 1 (+0.0 %, area 37,251 -> 37,251 um^2); latency 32.400 ns at U = 1, shortest 19.800 ns at U = 2 (-38.9 %); smallest area x time at U = 2 (66,377 um^2 ns against 67,052 at U = 1); flip-flops 1620 at U = 1, 375 at U = 14. Period per added micro-rotation between successive rows: 0.000, 0.660, 0.627, 0.559 ns.
- **rfold14** (unfolding pays in throughput): time per transform 27.750 ns at U = 1, shortest 18.750 ns at U = 7 (-32.4 %, area 9,184 -> 21,339 um^2); latency 29.600 ns at U = 1, shortest 21.780 ns at U = 2 (-26.4 %); smallest area x time at U = 2 (226,409 um^2 ns against 254,856 at U = 1); flip-flops 113 at U = 1, 110 at U = 14. Period per added micro-rotation between successive rows: 0.570, 0.790, 0.750, 0.514 ns.
- **rpipe14** (unfolding does not pay in throughput (II is already 1, a longer period only slows it)): time per transform 1.850 ns at U = 1, shortest 1.850 ns at U = 1 (+0.0 %, area 27,844 -> 27,844 um^2); latency 29.600 ns at U = 1, shortest 17.100 ns at U = 2 (-42.2 %); smallest area x time at U = 1 (51,510 um^2 ns against 51,510 at U = 1); flip-flops 1063 at U = 1, 147 at U = 14. Period per added micro-rotation between successive rows: 0.050, 0.675, 0.637, 0.603 ns.

**A second micro-rotation per stage costs the pipelined cores (almost) no clock**: pipe14u2 closes at 1.800 ns against 1.800 ns at U = 1 and rpipe14u2 closes at 1.900 ns against 1.850 ns at U = 1, because at U = 1 their clock is set elsewhere (the multiplier stage of the datapath, or the input path of the rotator, section 3) and two chained micro-rotations still fit in that period. Halving the stage count then shortens the latency and removes flip-flops at nearly the same clock and area (rows above).

**Delay per micro-rotation and why it changes.** In fold14u2, fold14u4, fold14u7, fold14u14, pipe14u2, pipe14u4, pipe14u7, pipe14u14, rfold14u2, rfold14u4, rfold14u7, rfold14u14, rpipe14u2, rpipe14u4, rpipe14u7 and rpipe14u14 the worst register-to-register path ends at a rotation register, i.e. runs through the chained copies; there the period grows by the values above per added micro-rotation (each with the resolution of the two brackets). The folded engines hold two variable shifters per copy while C > 1 (DesignWare `DW_rightsh` parts: fold14 2, fold14u2 4, fold14u4 8, fold14u7 14, fold14u14 0, rfold14 2, rfold14u2 4, rfold14u4 8, rfold14u7 14 and rfold14u14 0): every copy's shift amount comes from the cycle counter through a table, and the worst path starts at the counter or the rotation register (fold14u2 `cnt_reg_2_`, fold14u4 `cnt_reg_0_`, fold14u7 `cnt_reg_0_`, fold14u14 `rot_reg_z__23_`, rfold14u2 `cnt_reg_1_`, rfold14u4 `cnt_reg_0_`, rfold14u7 `cnt_reg_0_` and rfold14u14 `rot_reg_z__23_`). At U = 14 there is one rotation cycle, every shift amount is a constant and no variable shifter is left. The pipelined engines never have one (pipe14 0, pipe14u2 0, pipe14u4 0, pipe14u7 0, pipe14u14 0, rpipe14 0, rpipe14u2 0, rpipe14u4 0, rpipe14u7 0 and rpipe14u14 0): their shifts are wiring, and their paths start at a residual-phase register (pipe14u2 `rot_z_reg_4__23_`, pipe14u4 `rot_z_reg_1__21_`, pipe14u7 `rot_z_reg_1__21_`, pipe14u14 `rot_z_reg_0__21_`, rpipe14u2 `rot_z_reg_1__21_`, rpipe14u4 `rot_z_reg_1__20_`, rpipe14u7 `rot_z_reg_1__21_` and rpipe14u14 `rot_z_reg_0__21_`).

![Unfolding](unroll.png)

## 5. The coefficient hold of the folded cores (HOLD_COEF)

| Config | HOLD_COEF | Clock | Period (ns) | Met | Slack | Area | Area - HOLD_COEF 0 run | Seq. area | Cells | FF | Held-register FF with feedback | Held-register cells | Achieved period of the variant (ns) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| fold14 | 1 | achieved by HOLD_COEF = 1, achieved by HOLD_COEF = 0 | 1.800 | yes | 0.000 | 19214.56 | 319.72 | 2370.66 | 6340 | 354 | 69 of 69 | DFFSSRX1_RVT:4 DFFSSRX2_RVT:1 DFFX1_RVT:59 DFFX2_RVT:5 | 1.800 |
| fold14 | 0 | achieved by HOLD_COEF = 1, achieved by HOLD_COEF = 0 | 1.800 | yes | 0.000 | 18894.84 | 0.00 | 2367.61 | 6160 | 354 | 0 of 69 | DFFSSRX1_RVT:2 DFFSSRX2_RVT:2 DFFX1_RVT:63 DFFX2_RVT:2 | 1.800 |
| fold14 | 1 | common | 1.900 | yes | 0.001 | 18972.10 | 457.46 | 2353.37 | 6198 | 354 | 69 of 69 | DFFX1_RVT:67 DFFX2_RVT:2 | 1.800 |
| fold14 | 0 | common | 1.900 | yes | 0.000 | 18514.64 | 0.00 | 2347.27 | 6018 | 354 | 0 of 69 | DFFSSRX2_RVT:1 DFFX1_RVT:67 DFFX2_RVT:1 | 1.800 |
| rfold14 | 1 | achieved by HOLD_COEF = 1 | 1.850 | yes | 0.000 | 9184.00 | 58.45 | 750.74 | 3483 | 113 | 32 of 32 | DFFX1_RVT:32 | 1.850 |
| rfold14 | 0 | achieved by HOLD_COEF = 1 | 1.850 | no | -0.004 | 9125.55 | 0.00 | 750.23 | 3473 | 113 | 0 of 32 | DFFX1_RVT:32 | 1.900 |
| rfold14 | 1 | common, achieved by HOLD_COEF = 0 | 1.900 | yes | 0.000 | 9057.44 | 30.75 | 751.76 | 3455 | 113 | 32 of 32 | DFFX1_RVT:32 | 1.850 |
| rfold14 | 0 | common, achieved by HOLD_COEF = 0 | 1.900 | yes | 0.001 | 9026.69 | 0.00 | 750.23 | 3419 | 113 | 0 of 32 | DFFX1_RVT:32 | 1.900 |

(`hold.csv`; the held register is the coefficient register with its aligned mode/x/y copies (fold14, 69 flip-flops) or the output register u, v (rfold14, 32 flip-flops). "Feedback" means the flip-flop's own output reaches its data input through logic (`registers.rpt`): the hold is built as a multiplexer that recirculates Q in front of an ordinary flip-flop.)

- **fold14**: the hold costs +319.72 um^2 (+1.7 %) and +180 cells at 1.800 ns; +457.46 um^2 (+2.5 %) and +180 cells at 1.900 ns; flip-flops unchanged, 354. All 69 held flip-flops feed back to their own input with HOLD_COEF = 1 and 0 with HOLD_COEF = 0. Achieved period 1.800 ns with the hold, 1.800 ns without (equal).
- **rfold14**: the hold costs +58.45 um^2 (+0.6 %) and +10 cells at 1.850 ns; +30.75 um^2 (+0.3 %) and +36 cells at 1.900 ns; flip-flops unchanged, 113. All 32 held flip-flops feed back to their own input with HOLD_COEF = 1 and 0 with HOLD_COEF = 0. Achieved period 1.850 ns with the hold, 1.900 ns without (one ladder step apart, within the bracket of a single run, so no timing effect is resolved).
- The library offers no clock-enable flip-flop (its 54 sequential cell families are listed in `flow_record.txt`; the SDFF families are scan flip-flops, and this flow inserts no scan), so a register that holds is an ordinary flip-flop behind a multiplexer that feeds its output back.
- The power the hold saves is not measured here: results/gls simulates these netlists for that.

![HOLD_COEF](hold.png)

## 6. Checks

| Check | Scope | Pass | Detail |
|---|---|---|---|
| flip-flops | 45 configurations and variants (common clock; UNROLL > 1 at achieved) | yes | 21 with bits removed without a message, every one predicted |
| scaling | 27 UNROLL = 1 rows at the common clock | yes |  |
| library analysis | 566 runs, every campaign | yes |  |
| structure | 566 runs, every campaign | yes |  |
| path-class split | 566 runs, every campaign | yes |  |
| reruns | 38 pairs of runs of one configuration and period in two campaigns | yes |  |

(`checks.csv`; `syn/check_synth.py` exits non-zero when one fails, which stops `make synth-report`.)

**Flip-flops from docs/DESIGN.md to the netlist** (`ff_count_check.csv`). The register inventory of docs/DESIGN.md, read literally: datapath 171 bits (four 34-bit products, mode, valid; u, v, out_valid); LUT engine 140; folded CORDIC 72 + counter + 2 + 35 + 70 (x, y, z; ceil(log2 C) counter bits; busy, done; held quadrant, mode, x, y; coefficient stage); pipelined CORDIC (C + 1) x 108 + 70 (P0 .. PC each with x, y, z, valid and the 35-bit tag; coefficient stage); folded rotator 74 + counter + 2 + 33 (x, y of 25 bits, z; busy, done; u, v, out_valid); pipelined rotator C x 75 + 51 + 33 (R0 .. R(C-1) x, y, z, valid; RC x, y, valid; R(C+1) u, v, out_valid). Every core also instantiates the datapath (idle in the rotators). From there the chain is: minus what the RTL leaves out (pipelined CORDIC: P0's constant start vector and PC's unread z, 72 bits) = declared bits; minus the bits nothing reads (the residual phase in front of a last stage of one micro-rotation: 23 bits) = elaborated bits; then every elaborated bit is followed by name to the netlist or to the message that removed it.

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

**Reruns** (`rerun_check.csv`): 38 pairs of runs of one configuration at one period in two campaigns (common against extension, common against netlists, common against sweep, extension against netlists, netlists against sweep); 38 of them give the same area, cells, flip-flops, slack, critical path and power estimate, and 5 pairs that both wrote a netlist give the same netlist apart from DC's date line.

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

`make netlists` (`python syn/run_synth.py netlists`) synthesises exactly the netlists `tests/test_gls.py` simulates, in parallel, and copies each to `build/syn/gls/<config>/` (`park_core.v`, `.sdf`, `.sdc`, and `rtl_sources.json` with the campaign, period and RTL hashes). Periods: the common clock for UNROLL = 1 rows, the achieved period for the others, taken from the campaigns under `build/syn` when they synthesised the current RTL, else from this directory. Where Design Compiler is installed `make test` fails without the default netlists and its message names `make netlists`, so a fresh clone runs `make netlists test`.

| Config | Period (ns) | Period from | Met | Slack | Area | FF |
|---|---|---|---|---|---|---|
| lut256 | 1.900 | build/syn/common/campaign.json | yes | 0.000 | 17568.47 | 310 |
| fold14 | 1.900 | build/syn/common/campaign.json | yes | 0.001 | 18972.10 | 354 |
| pipe14 | 1.900 | build/syn/common/campaign.json | yes | 0.000 | 36454.16 | 1619 |
| rfold14u4 | 4.000 | build/syn/extension | yes | 0.000 | 15009.24 | 111 |
| rfold14 | 1.900 | build/syn/common/campaign.json | yes | 0.000 | 9057.44 | 113 |
| rpipe14 | 1.900 | build/syn/common/campaign.json | yes | 0.000 | 27685.43 | 1063 |

(`netlists.csv`; the campaign took 230 s of wall time with up to 6 concurrent runs.) The netlists of fold14 and rfold14 with HOLD_COEF = 0 at the common clock are in the hold campaign (`build/syn/hold/<config>-hold0_<period>ps/park_core.v`, rows `fold14-hold0` and `rfold14-hold0` of `synth_summary.csv`, campaign `hold`); `python syn/run_synth.py netlists --configs fold14-hold0 rfold14-hold0` builds them by name, and `run_synth.config_row` resolves such a name for the gate-level track's own runner.

**fold14u4 is not among the regression's netlists.** It was asked for, and its netlist meets timing at its achieved period, but a gate-level run of it from the testbench's start never leaves X: DC maps part of the rotation register's load path onto `MUX21X1_RVT` cells whose select comes from that register's own stale data (the data registers have no reset, docs/DESIGN.md 4.1), and the library's simulation primitive `s_mux21x1` has no table row for an unknown select with equal data inputs, so a multiplexer whose two inputs are both 0 still drives X. With its flip-flops started from any defined value the same netlist delivers the oracle's results (a check outside these scripts, recorded in the synthesis track's report). `python syn/run_synth.py netlists --configs fold14u4` builds and collects it for a harness that starts gate-level runs from defined register values; collected as things are, `tests/test_gls.py` fails on it.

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
- **Achieved periods are ladder points.** The true limit lies within the bracket (`bracket_pct`, at most 5 % after refinement); differences smaller than the bracket are not resolved.
- **Synthesis variation.** Near the timing limit DC results vary by a few percent between nearly identical designs (the datapath, identical RTL in 17 configurations, spreads as `scaling_check.csv` row `area_datapath_um2` shows); single-run differences of that size are not architectural.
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
| `hold.csv` | section 5 |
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
