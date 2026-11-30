# Synthesis and timing results

Resource cost of `park_core` (SPEC.md section 3, "Resource cost"): every
configuration of `params/manifest.json` synthesised to the SAED 32 nm RVT
standard-cell library with Synopsys Design Compiler, using one script and one
set of constraints. Every number below is copied from a CSV in this directory;
the file is named with each table. All areas are DC cell areas in um^2.

**What is measured and what is not.** Cell areas, cell counts, flip-flop counts,
slacks and critical paths are measured: DC reports them for the synthesised
netlist. Power columns (`est_*`) are DC's vectorless *estimates* with default
switching activity, not measurements. The only targets are the clock
constraints given to DC (`period_constraint_ns` and `freq_constraint_mhz` in
`synth_summary.csv`, also for runs that fail them); achieved periods are in
`achieved_clock.csv`. All timing belongs to one stage: **post-synthesis,
pre-layout static timing on the NLDM slow corner ss0p95v125c, ideal clock
network, wire-load model ForQA in top mode, best_case_tree interconnect (net
capacitance only, no wire RC delay).** No place-and-route was run.

## Flow

`syn/dc_synth.tcl` synthesises one configuration at one clock period;
`syn/run_synth.py` runs a matrix of them as parallel `dc_shell` processes, each
in its own directory `build/syn/<campaign>/<config>_<period>ps/`;
`syn/parse_reports.py` turns the reports into the CSV files here,
`syn/check_synth.py` runs the checks below and `syn/plot_synth.py` draws the
figures. Tool, library, settings and the exact commands are in `flow_record.txt`.

| Setting | Value, identical for every run |
|---|---|
| Tool | Design Compiler V-2023.12, `compile_ultra -no_autoungroup` |
| Target and link library | `$SAED32_ROOT/lib/stdcell_rvt/db_nldm/saed32rvt_ss0p95v125c.db` only (slow-slow, 0.95 V, 125 C) |
| Synthetic library | `dw_foundation.sldb` (DesignWare Foundation, built from the same standard cells) |
| Memories | none: no SRAM/ROM macro library is linked; the sine ROM becomes standard-cell logic |
| Arithmetic | the four 16 x 18 products map to `DW_mult_tc`, Booth radix-4 `pparch`, in standard cells (`resources.rpt`); zero hard DSP blocks |
| Hierarchy | kept (`-no_autoungroup`): `u_dp`, `u_trig`, `u_rom_a`, `u_rom_b` stay separate instances; boundary optimisation on |
| Not used | register retiming (no `-retime`), clock-gating insertion (no `-gate_clock`), scan (no `-scan`); `cell_types.csv` contains no scan, clock-gating or latch cells |
| Clock | one clock `clk`; setup uncertainty 0.05 ns; clock transition 0.05 ns; ideal network |
| Inputs | input delay 0.20 x period, driving cell `NBUFFX2_RVT` (every input except `clk`) |
| Outputs | output delay 0.20 x period, load 1.982 fF = 4 x `DFFX1_RVT/D` |
| Wire load | `ForQA`, mode `top`, `auto_wire_load_selection false` (below) |
| Interconnect | `best_case_tree`, from the library's operating conditions: nets add wire-load capacitance to their driver's load but no resistance, so no RC delay of their own (`interconnect_tree`, `crit_path_wire_delay_ns` = 0.000 in every run) |
| Compile phases | the same nine in every run (`flow_record.txt`), ending with design-rule fixing (max transition, max capacitance) and leakage optimisation |
| Leakage optimisation | DC default, left on: goal `max_leakage_power` 0 (PWR-850); it resizes cells towards lower leakage without giving up met timing |
| Gate equivalent | `NAND2X0_RVT`, 1.524864 um^2 (the library's smallest two-input NAND) |

Boundary optimisation lets constants cross block boundaries, for example the
always-zero top address bit of `u_rom_a`; without it each ROM instance would
decode addresses that never occur. DC's other default sequential optimisations
are also on: removal of constant and unloaded registers and merging of
identical registers (accounted for in the flip-flop check below).

**Wire-load model.** The library declares `default_wire_load "ForQA"` and an
area-based table `predcaps` (`wire_load_models.csv`). With DC's default
automatic selection lut256 (18,752 um^2) would be timed with model `35000` and
pipe14 (44,689 um^2) with `70000`, so differently sized designs would get
different wire models; the table is not even monotonic (model `16000`
adds about twice the net capacitance of `35000`). Every run therefore uses the
single library default `ForQA` for every net (`top` mode). It is also the only
model whose wire capacitance is of the order of a pin load: 1.20 fF on a
fanout-4 net against 0.02 to 0.05 fF in the area-indexed models
(`wire_load_models.csv`), where one `DFFX1_RVT/D` pin is 0.495 fF
(`output_load_ff` / 4 in `run_info.txt`).

**Constraints, why these values.** The input and output delays model a core
embedded between registers of a larger controller, with 20 % of the cycle
spent outside the core on each side; tying them to the period keeps that share
equal across the sweep. The 50 ps uncertainty is a pre-CTS margin for jitter
and skew and does not scale with the period.

## Campaigns

| Campaign | Runs | Concurrent `dc_shell` | License retries | Wall time | File |
|---|---|---|---|---|---|
| B, timing sweep | 135 | 8 | 0 | 3113.1 s | `campaigns.csv` |
| A, common clock | 34 (two candidate periods x 17) | 12 | 0 | 578.4 s | `campaigns.csv` |

No license checkout failed, so the runner never had to lower its job limit.
A single run took 92 to 304 s of wall time (`run_wall_s`). Campaign A was
run twice from scratch (the second time to add unconnected cell pins to the
netlists); all 34 runs reproduced every area, count, slack and power figure of
the first pass.

**B, sweep.** The nine required configurations, each over the ladder 5.0, 4.0,
3.0, 2.5, 2.2, 2.0, 1.9, 1.8, 1.7, 1.6, 1.5, 1.4, 1.2, 1.0 ns. After that
round the runner added 1.75 ns to every configuration because the gap between
the smallest passing and the largest failing period (1.8 / 1.7 ns) was 5.6 %;
afterwards every bracket was 2.8 to 2.9 %.

**A, common clock = 1.900 ns.** The runner first tried the largest achieved
period of the sweep, 1.800 ns; there `lut128` and `fold12` failed by less than
0.5 ps (`synth_summary.csv`, campaign `common-attempt`). At the next sweep
period, 1.900 ns, all 17 configurations meet timing. 1.900 ns is thus the
shortest period on the sweep grid at which every configuration closes: all
costs are compared at the same clock frequency, the fastest one available to
all of them, so cycle counts convert to time with one factor.

## Results at the common clock (campaign A, 1.900 ns)

Default configurations (`synth_summary.csv`, campaign `common`; all 17 rows are
there, and in `area_common.png`):

| | lut256 | fold14 | pipe14 |
|---|---|---|---|
| Worst setup slack (ns) | 0.001 | 0.000 | 0.000 |
| Total cell area (um^2) | 18751.76 | 20858.61 | 44688.68 |
| Combinational, excl. buffers/inverters | 15300.23 | 16928.79 | 30855.37 |
| Buffers/inverters | 1402.11 | 1583.06 | 3180.10 |
| Sequential | 2049.42 | 2346.77 | 10653.21 |
| Macro | 0.00 | 0.00 | 0.00 |
| NAND2 equivalents | 12297 | 13679 | 29307 |
| Flip-flops | 310 | 354 | 1611 |
| Combinational cells (excl. buf/inv) | 5172 | 5642 | 10648 |
| Buffer/inverter cells | 974 | 1105 | 2298 |
| Total cells | 6456 | 7101 | 14557 |
| Datapath `u_dp` | 14516.71 | 14556.35 | 14499.93 |
| Trig engine `u_trig` without ROMs | 1627.03 | 6300.99 | 30188.75 |
| Sine ROMs `u_rom_a` + `u_rom_b` | 2605.48 | | |
| Top level (buffers) | 2.54 | 1.27 | 0.00 |
| Estimated power, dynamic + leakage (uW), *estimate* | 5663.6 | 4280.5 | 15514.4 |
| Nets violating a design rule | 1 | 12 | 5 |

The common datapath is 14,458 to 14,840 um^2 in all 17 configurations
(`scaling_check.csv`, row `all`). Its RTL is identical everywhere, so this
2.6 % spread is the variation synthesis alone introduces near the timing limit;
smaller differences between configurations are not significant. For lut256 and
fold14 the datapath is more than two thirds of the core, so the engines differ
far less in total area than in engine area.

Design-rule violations are nets left over-limit after DC's design-rule fixing.
`drc_violating_nets` counts each net once, even when it breaks both rules, and
equals "Nets With Violations" of `qor.rpt` in every run (the parser checks
it); `drc_max_transition_nets` and `drc_max_capacitance_nets` count per rule
(fold14: 12 and 1, net `g_fold_u_trig/rot[37]` breaks both). Transitions are
at most 0.023 ns above the limit, loads up to 13.062 fF above it (lut1024, one
datapath net). Delays are computed with the actual loads and transitions, so
the slacks include them; a physical flow would buffer these nets.

Every `constraints.rpt` also lists `max_leakage_power`, with a violation equal
to the whole leakage. That line is the goal of DC's default leakage
optimisation (0 pW), which is active in every compile (settings table); it is a
cost DC minimises after timing and design rules, not a net violation, so the
design-rule columns do not count it.

## Achieved post-synthesis clock (campaign B)

Post-synthesis, pre-layout, NLDM ss0p95v125c, ideal clock, wire-load ForQA,
best_case_tree interconnect (`achieved_clock.csv`, column `stage`).
"Achieved" is the smallest sweep period with non-negative worst slack; no
configuration failed at any period above it.

| Config | Achieved period (ns) | Frequency (MHz) | Area there (um^2) | First failing period below (ns) | Slack there (ns) | Area at 5.0 ns (um^2) |
|---|---|---|---|---|---|---|
| lut64 | 1.800 | 555.6 | 17180.13 | 1.750 | -0.000 | 11710.96 |
| **lut256** | 1.800 | 555.6 | 19199.05 | 1.750 | -0.003 | 13287.66 |
| lut1024 | 1.750 | 571.4 | 27201.54 | 1.700 | -0.027 | 18283.88 |
| fold10 | 1.800 | 555.6 | 21727.28 | 1.750 | -0.007 | 13890.75 |
| **fold14** | 1.800 | 555.6 | 21552.68 | 1.750 | -0.001 | 13896.34 |
| fold16 | 1.800 | 555.6 | 21567.68 | 1.750 | -0.003 | 13880.84 |
| pipe10 | 1.750 | 571.4 | 36734.99 | 1.700 | -0.018 | 23521.54 |
| **pipe14** | 1.800 | 555.6 | 46595.02 | 1.750 | -0.001 | 30222.30 |
| pipe16 | 1.800 | 555.6 | 52315.80 | 1.750 | -0.007 | 33525.66 |

A slack of -0.000 is a violation smaller than 0.5 ps that `report_timing`
prints as 0.000 and marks VIOLATED. Tightening the constraint from 5.0 ns to
the achieved period costs 44 to 56 % more area (`area_growth_pct`;
`area_vs_period.png`, `area_vs_period_all.png`): DC trades area for speed
mainly in the multipliers. Between 5.0 ns and 1.9 ns the datapath grows from
about 9,670 to about 14,500 um^2 (`synth_summary.csv`, `area_datapath_um2`).

**Critical paths.** For every default configuration the worst path at the
achieved period starts at the engine's output register (`out_x` / `out_y`),
runs through a 16 x 18 DesignWare multiplier and ends at a D1 product register
of `u_dp` (lut256: `g_lut_u_trig/out_y_reg_8_` to `u_dp/p_yc_reg_28_`; fold14:
`g_fold_u_trig/out_x_reg_11_` to `u_dp/p_xc_reg_32_`; pipe14:
`g_pipe_u_trig/out_y_reg_13_` to `u_dp/p_ys_reg_30_`). The clock is therefore
set by the shared vector datapath, not by the trigonometric engine, and all
three architectures reach the same 1.80 ns. At the common clock the second
datapath stage is equally close (pipe14: `u_dp/p_yc_reg_0_` to `u_dp/v_reg_6_`,
sum, rounding and saturation). The worst path that ends inside each engine has
0.013 ns (lut256, input `theta` through `u_rom_b` to `b_l1`), 0.002 ns (fold14,
iteration counter through the shift and arctangent selection and the adder to
`rot.y`) and 0.107 ns (pipe14, one micro-rotation stage) of slack at 1.9 ns
(`trig_worst_*` columns). DC only works on the most critical path of a group,
so these engine slacks show headroom at the given constraint, not the engines'
own minimum delay. Only pipe16 has its worst path inside the engine at its
achieved period (`rot_z` of stage 4 to stage 5), at zero slack.

## ROM lowering

No memory macro exists in this flow: the quarter-wave sine table is a
`case`-statement function that DC maps to AND/OR/AOI logic. It shows up as two
purely combinational instances, `u_rom_a` (address `i`) and `u_rom_b` (address
`2^M - i`), each with its own logic: two physical copies, one per read address.
At the common clock (`synth_summary.csv`):

| Config | Entries x 17 bit | Logical ROM bits | Copies | Bits incl. copies | `u_rom_a` area / cells | `u_rom_b` area / cells | ROM area | Core area |
|---|---|---|---|---|---|---|---|---|
| lut64 | 65 | 1105 | 2 | 2210 | 338.77 / 175 | 374.86 / 192 | 713.64 | 16891.43 |
| lut128 | 129 | 2193 | 2 | 4386 | 664.59 / 344 | 660.27 / 339 | 1324.85 | 17442.16 |
| lut256 | 257 | 4369 | 2 | 8738 | 1059.27 / 500 | 1546.21 / 715 | 2605.48 | 18751.76 |
| lut512 | 513 | 8721 | 2 | 17442 | 1916.75 / 921 | 3510.24 / 1565 | 5426.99 | 21513.80 |
| lut1024 | 1025 | 17425 | 2 | 34850 | 3513.79 / 1680 | 6149.27 / 2740 | 9663.06 | 25828.15 |

The copies are not equal in size. `u_rom_a` never sees address bit M set, so
boundary optimisation leaves it only the 2^M reachable entries. `u_rom_b`
receives `2^M - i`, between 1 and 2^M; DC cannot prove that range, so it also
decodes the never-used addresses above 2^M that the RTL defines as 0.

## Checks

**Flip-flop count against a hand count** (`ff_count_check.csv`, all 17 at
1.9 ns). The hand count lists the registers of docs/DESIGN.md sections
3.2 to 3.5, read literally: datapath 171 (four 34-bit products, mode, valid,
two 16-bit outputs, out_valid); LUT engine 140 (L1: two 17-bit ROM words,
quadrant, x, y, mode, valid; L2: 18-bit cos and sin, x, y, mode, valid);
folded engine 179 + ceil(log2 N) (x, y, z, counter, busy, done, held
quadrant/mode/x/y, coefficient stage); pipelined engine 178 + 108 N (P0
registers `pre`, that is z0, x0 and y0, and P1..PN the micro-rotations x, y,
z, each stage with valid and the 35-bit tag; coefficient stage of 70 bits).
From there the chain runs DESIGN.md, RTL declarations, elaboration, mapped
netlist:

| Config | DESIGN.md count | Not declared in the RTL | RTL register bits | Unread, dropped at elaboration | Elaborated | Removed constant | Removed unloaded | Merged | Mapped |
|---|---|---|---|---|---|---|---|---|---|
| lut256 | 311 | 0 | 311 | 0 | 311 | 1 | 0 | 0 | 310 |
| fold14 | 354 | 0 | 354 | 0 | 354 | 0 | 0 | 0 | 354 |
| pipe14 | 1861 | 72 | 1789 | 23 | 1766 | 106 | 6 | 43 | 1611 |

The chain closes for every configuration:
- **LUT:** `a_l1[16]` is constant 0, since `SIN_ROM[i]` reaches 2^16 only at
  i = 2^M, which `u_rom_a` never reads. DC proves it for lut64/128/256, but not
  through the larger ROMs of lut512/1024, which keep 311 flip-flops.
- **Folded:** no register is removed (353 for N = 6, 8 because the counter is
  3 bits wide).
- **Pipelined:** the RTL declares 72 bits fewer than DESIGN.md read
  literally, by two choices its header comment states: P0 does not store the
  start vector (x0, y0) = (X0[N], 0), which is constant (48 bits), and PN does
  not store z, which post-rotation never reads (24 bits). Neither changes the
  function, and synthesis would remove both anyway (see "RTL observations"
  for the contract). The elaborator then drops 23 bits: the residual phase of
  stage P(N-1) feeds only the sign of the last micro-rotation, so its lower 23
  bits have no reader. Compile then removes registers that are constant
  (OPT-1206): P1 holds the constant rotation of (X0, 0) by +45 degrees,
  because z0 >= 0 makes the first direction always +1, and z0 has constant
  low and high bits. It also removes unloaded bits (OPT-1207) and merges
  bits of stages 1 to 4 that carry the same value as another bit (OPT-1215).
  Elaboration and compile together remove 172 to 178 of the declared register
  bits per pipelined configuration. The elaborated count minus the logged
  removals equals the mapped count in all 17 runs.

**Scaling** (`scaling_check.csv`, common clock). The pipelined core grows
linearly with N_ITER: 2517 um^2 per iteration, R^2 = 0.9998 over N = 6..16
(engine alone 2526 um^2 per iteration, R^2 = 0.9999). The folded core stays
within 5.0 % over the same range (20,398 to 21,444 um^2) with no trend
(R^2 = 0.28). Its engine varies by 11.4 %, which is synthesis variation near the
timing limit and not a function of N. At the relaxed 5.0 ns the three folded
cores are 13,880.84 / 13,890.75 / 13,896.34 um^2 for N = 16 / 10 / 14
(`synth_summary.csv`, campaign `sweep`).

**Parser against the raw reports, by hand (lut256, `raw/lut256_1900ps/`).**

| CSV column | CSV value | Raw report line |
|---|---|---|
| area_total_cell_um2 | 18751.76 | `area.rpt`: Total cell area 18751.760813 |
| area_bufinv_um2 | 1402.11 | `area.rpt`: Buf/Inv area 1402.112457 |
| area_comb_excl_bufinv_um2 | 15300.23 | `area.rpt`: Combinational area 16702.343530 - 1402.112457 |
| area_seq_um2 | 2049.42 | `area.rpt`: Noncombinational area 2049.417283 |
| ff_count / bufinv_cells | 310 / 974 | `area_flat.rpt`: sequential cells 310, buf/inv 974 |
| comb_cells_excl_bufinv | 5172 | `area_flat.rpt`: combinational cells 6146 - 974 |
| total_cells | 6456 | 6146 + 310; `instances.rpt` row `.` 6456 |
| area_datapath_um2 | 14516.71 | `area_hier.rpt`: u_dp 14516.7051 |
| area_rom_a_um2 / area_rom_b_um2 | 1059.27 / 1546.21 | `area_hier.rpt`: 1059.2722 / 1546.2121 |
| area_trig_engine_um2 | 1627.03 | `area_hier.rpt`: g_lut_u_trig 4232.5142 - 1059.2722 - 1546.2121 |
| area_remainder_um2 | 2.54 | `area_hier.rpt`: park_core local combinational 2.5414 |
| nand2_eq_gates | 12297 | 18751.760813 / 1.524864 (`run_info.txt`) |
| worst_slack_ns / crit_path_arrival_ns | 0.001 / 1.798 | `timing.rpt`: slack (MET) 0.001, data arrival time 1.798 |
| crit_block / crit_block_delay_ns | u_dp / 1.606 | `timing.rpt`: path enters `u_dp/in_x[13]` at 0.192, arrives at 1.798 |
| crit_path_wire_delay_ns | 0.000 | `timing.rpt`: Incr 0.000 on every cell input pin |
| est_power_dynamic_uw / leakage | 4747.6 / 916.0 | `power.rpt`: 4.7476 mW, 916.0369 uW |
| drc_violating_nets | 1 | `qor.rpt`: Nets With Violations 1; `constraints.rpt`: max_transition, net trig_x[0], -0.006 |

All match. `area_flat.rpt` gives "Number of cells: 6459"; the 3 extra objects
are DC's constant drivers, which have no library cell and no area and are not
in `reference_flat.rpt`. The parser also checks on every run that the flat
and hierarchical totals, the per-cell-type sum, the per-instance areas and the
buffer/inverter split agree.

## Limitations

- **No place-and-route, no clock tree.** The clock is ideal with a fixed
  50 ps uncertainty. Nets get their capacitance from a statistical wire-load
  model and, with the best_case_tree interconnect, no resistance: a wire
  slows its driver through the extra load but has no RC delay of its own.
  Extracted parasitics after layout add both, so timing after layout will
  differ.
- **One corner.** Only the slow corner ss0p95v125c is analysed. No hold or
  multi-corner analysis, no on-chip variation.
- **Wire model.** `ForQA` is a choice: the area-indexed models of this library
  would add almost no net capacitance and give faster timing.
- **Power is an estimate.** It is vectorless (input toggle rate 0.1 per clock,
  static probability 0.5, propagated) with no SAIF from simulation, no clock
  tree and no glitch power. Use it only to rank designs, not as a measurement.
- **Synthesis variation.** Near the timing limit DC results vary by a few
  percent between nearly identical designs (datapath spread 2.6 %). Single-run
  differences of that size are not architectural.
- **Library.** SAED32 is an educational library, not for fabrication; areas are
  comparable with each other, not with a production 28/32 nm process.

## RTL observations

No RTL error was found: elaboration infers no latch in any configuration, no
combinational loop is reported (`check_timing`), and there is no width or
sign warning (`messages.csv`). The remaining messages are expected:
- LINT-28: `theta` bits below the LUT grid are unused (truncation by design).
- LINT-32: `u_rom_a` address bit tied to 0.
- LINT-52: `in_ready` is constant 1 for LUT and pipelined engines.
- LINT-1: unused arithmetic, e.g. the residual update of the last pipelined
  stage.
- VER-61: ATAN case items above the folded counter range are unreachable.

Registers that synthesis removes are listed under the flip-flop check. The
RTL could drop them (P1 x/y of the pipeline, `a_l1[16]`, the low bits of the
last residual) without any change in function; the areas above already exclude
them.

One gap in the contract: docs/DESIGN.md section 3.5 says "stage P0 registers
pre" and does not say that P0 may leave out the constant start vector or that
PN may leave out z. The pipelined RTL makes both choices (stated in its header
comment), 72 register bits fewer than a literal reading; the flip-flop check
above accounts for them. DESIGN.md could state both choices.

## Gate-level netlists

Every run of campaign A writes `park_core.v` (top module named exactly
`park_core`, no parameters), `park_core.sdf` and `park_core.sdc`. The default
configurations at the common clock are copied to
`build/syn/gls/{lut256,fold14,pipe14}/` (not committed). They compile with
VCS against `$SAED32_ROOT/lib/stdcell_rvt/verilog/saed32nm.v` without errors or
warnings. The netlist carries no `` `timescale ``, so compile it with
`-timescale=1ns/1ps` (the cell library has its own).

## Files

| File | Contents |
|---|---|
| `synth_summary.csv` | one row per run, campaigns `common`, `common-attempt` (rejected 1.8 ns candidate), `sweep`; `period_constraint_ns` / `freq_constraint_mhz` are the constraint of the run, met or not |
| `achieved_clock.csv` | achieved post-synthesis period per required configuration, bracket, area growth, critical path |
| `cell_types.csv` | cell count and area per library cell, all 17 configurations at 1.9 ns |
| `ff_count_check.csv`, `scaling_check.csv` | the checks above |
| `messages.csv` | elaboration, compile and check_design messages per configuration at 1.9 ns |
| `wire_load_models.csv` | the library's wire-load models and area-based selection table |
| `rtl_sources.csv` | SHA-256 of every RTL file each campaign synthesised (both campaigns used identical files) |
| `campaigns.csv` | runs, concurrency, license retries, wall time per campaign |
| `flow_record.txt` | tool, library, settings, the exact `dc_shell` and campaign commands |
| `raw/<config>_1900ps/` | scrubbed DC reports and log of lut256, fold14, pipe14 at the common clock |
| `area_common.png`, `area_vs_period.png`, `area_vs_period_all.png` | figures |

Reports and logs are scrubbed of site paths, host and user names before they
are written here (`<repo>`, `<rtl_snapshot>`, `$SAED32_ROOT`, `$SYN_HOME`).
