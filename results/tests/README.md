# Regression results

Everything in this directory except this README is written by `make test`
(VCS, the full regression) and `make test SIM=xrun` (Xcelium, the
cross-simulator subset on the default configurations, their rotator
counterparts `rfold14`, `rpipe14` and the four `14u4` rows). No number here
is edited by hand. `docs/DESIGN.md` section 8 describes how the files are
made, section 9.5 what the regression adds for the architecture extensions.

| File | One row per | What it holds |
|---|---|---|
| `summary_<sim>.csv` / `.json` | configuration: the manifest rows in manifest order, then the parameter corners of `tests/test_equivalence.py` with the role `corner` | scoreboard totals over every run of the configuration, latency and II observed against the contract (`*_expected` columns come from `parkfx.Config`), counts of passed, failed and skipped tests, the seeds used, and `ok` (scoreboard clean, no failed test, contract cycles observed). The JSON also holds both tables below, the failing test ids and a description of every column (`fields`). |
| `runs_<sim>.csv` | simulator run of a configuration | accepted requests per mode (`mode0` forward, `mode1` inverse), requests with a component the integer oracle clips, exact output rounding ties per output and sign (the word the output rounding drops bits of lies exactly half an output LSB between two codes: the datapath's sum, or a rotator core's final x_N or y_N), and the failure counts of that run |
| `checks_<sim>.csv` | check (SPEC section 3, gate level, `hold_register`, `coefficient_hold`) and configuration | the values the test measured (`measured`), the test id and its outcome; `spec` states the check |
| `versions_<sim>.json` | session | simulator, C compiler, Python and package versions, exact compile and run commands, parameter sets, seeds, SHA-256 of every RTL and testbench source (a gate-level netlist's SHA-256 is in its `gate_level` check row) |
| `pytest_<sim>.log` | session | the verbose pytest output with this machine's locations replaced (`scripts/portable_log.py`) |

The parameter columns of the summary name only what the architecture uses:
`LUT_BITS` for LUT rows, `N_ITER` and `UNROLL` for the CORDIC and rotator
rows. `HOLD_COEF` is not a column: every run uses the default, 1, except those
of `tests/test_hold.py`, which are compared with them and not counted.

## Where each SPEC.md section 3 requirement is checked

| Requirement | Check (`checks_<sim>.csv`) | Run (`runs_<sim>.csv`) | Test |
|---|---|---|---|
| Both modes at 0, 90, 180, 270 degrees and one code either side, with the wrap; zero, signed axes, extrema, mixed signs | `directed_angles` | `directed` | `tests/test_arith.py` |
| Signs at +90 degrees: forward (1, 0) to (0, -1), inverse to (0, +1) within the tolerance | `signs_at_plus_90` (RTL outputs and tolerance in output codes) | `directed` | `tests/test_arith.py` |
| Saturation against the integer oracle, reported separately | `saturation` (clipped components) | `directed`, and `clipped` of every run | `tests/test_arith.py` |
| Rounding half away from zero, ties of both signs | `rounding_ties` (ties per output, sign and mode; for a rotator core also the ties of its gain product) | `ties_*` of every run, `rotator_ties` | `tests/test_arith.py`, `tests/test_rotator.py` |
| Alternating modes, bubbles, bursts, a mid-flight reset; no loss, duplicate or stale result | `protocol` | `protocol` | `tests/test_protocol.py` |
| At least 10,000 seeded random vectors per mode per default architecture | `random_per_mode` (forward and inverse counts) | `random_full_range`, `random_unit_disk` | `tests/test_random.py` |
| Every phase code; every ROM word and CORDIC coefficient reached | `every_phase` | `phase_sweep` | `tests/test_equivalence.py` |
| Folded and pipelined CORDIC bit-identical at equal N (and, docs/DESIGN.md 9.1 to 9.3, every UNROLL and both rotator schedules) | `schedules_agree` (differing transactions, against the group's folded UNROLL = 1 member) | `phase_sweep` | `tests/test_equivalence.py` |
| Latency and II against the contract (docs/DESIGN.md 3.6 and 9.3) | `cycle_contract` | every run (`latency_observed`, `ii_observed`) | `tests/test_protocol.py` |
| The register after a folded core's rotation loads only with a result at `HOLD_COEF = 1`, and on other edges too at `HOLD_COEF = 0` (docs/DESIGN.md 3.5, 9.2) | `hold_register` (results, value changes of each output of the register per setting, and how many fall on edges without a result) | not counted | `tests/test_hold.py` |
| The coefficient hold of the folded cores (docs/DESIGN.md 3.5) changes no event | `coefficient_hold` (stimuli compared, transactions, differing stimuli) | not counted | `tests/test_hold.py` |
| The synthesized netlist computes the same integers | `gate_level` (netlist SHA-256, whether the `rtl_sources.json` beside the netlist names the current RTL, `unknown` without one, and the register start, `register_start`) | `gls_*` | `tests/test_gls.py` (skipped for a configuration without a netlist in `build/syn/gls/`; where Design Compiler is installed, a default configuration without one fails) |

## How the gate-level netlists start

`make netlists` writes the netlists of two synthesis campaigns, and the
record says for each how its registers started (`register_start` in its
`gate_level` row; the arguments are in `versions_<sim>.json`,
`gate_level_zero_start_args`):

- **from unknown** (`unknown`): `lut256`, `fold14`, `pipe14`, `rfold14`,
  `rpipe14` and `rfold14u4`, the netlists campaign. Every flip-flop starts at X,
  as the silicon does, and only the reset leads out of it.
- **from 0** (`0`): `fold14u4`, the xinit campaign. Every register bit of the
  netlist and of the cell models starts at 0 (`+vcs+initreg+random` and
  `+vcs+initreg+0` on VCS, `-xminitialize 0 -delay_udp_xminitialize` at
  elaboration and run on Xcelium). From X its outputs
  stay X: Design Compiler maps part of its rotation registers' load path onto
  multiplexers whose select comes from those registers' own data, which have
  no reset (docs/DESIGN.md 4.1), and the library's simulation primitive gives
  X for an unknown select even when both data inputs are equal. The
  synthesis track shows the same netlist correct from four defined starts and
  unknown from X (`results/synth/xinit_check.csv`).

docs/DESIGN.md section 8 says the same. The testbench's in_ready probe
(docs/DESIGN.md 5) runs in every one of these runs.

The integer oracle itself is pinned to the SPEC and DESIGN text by
`tests/test_models.py` (section "Known answers", the rotator of
docs/DESIGN.md 9.2 and every UNROLL included), which also holds `Config` to
the cycle table of DESIGN 9.3; the generated RTL constants are checked
against their generator there as well.
