# Regression results

Everything in this directory except this README is written by `make test`
(VCS, the full regression) and `make test SIM=xrun` (Xcelium, the
cross-simulator subset on the default configurations). No number here is
edited by hand. `docs/DESIGN.md` section 8 describes how the files are made.

| File | One row per | What it holds |
|---|---|---|
| `summary_<sim>.csv` / `.json` | configuration | scoreboard totals over every run of the configuration, latency and II observed against the contract (`*_expected` columns come from `parkfx.Config`), counts of passed, failed and skipped tests, the seeds used, and `ok` (scoreboard clean, no failed test, contract cycles observed). The JSON also holds both tables below, the failing test ids and a description of every column (`fields`). |
| `runs_<sim>.csv` | simulator run of a configuration | accepted requests per mode (`mode0` forward, `mode1` inverse), requests with a component the integer oracle clips, exact output rounding ties per output and sign of the sum, and the failure counts of that run |
| `checks_<sim>.csv` | SPEC section 3 check and configuration | the values the test measured (`measured`), the test id and its outcome; `spec` states the check |
| `versions_<sim>.json` | session | simulator, C compiler, Python and package versions, exact compile and run commands, parameter sets, seeds, SHA-256 of every RTL and testbench source (a gate-level netlist's SHA-256 is in its `gate_level` check row) |
| `pytest_<sim>.log` | session | the verbose pytest output with this machine's locations replaced (`scripts/portable_log.py`) |

The parameter columns of the summary name only what the architecture uses:
`LUT_BITS` for LUT rows, `N_ITER` for CORDIC rows.

## Where each SPEC.md section 3 requirement is checked

| Requirement | Check (`checks_<sim>.csv`) | Run (`runs_<sim>.csv`) | Test |
|---|---|---|---|
| Both modes at 0, 90, 180, 270 degrees and one code either side, with the wrap; zero, signed axes, extrema, mixed signs | `directed_angles` | `directed` | `tests/test_arith.py` |
| Signs at +90 degrees: forward (1, 0) to (0, -1), inverse to (0, +1) within the tolerance | `signs_at_plus_90` (RTL outputs and tolerance in output codes) | `directed` | `tests/test_arith.py` |
| Saturation against the integer oracle, reported separately | `saturation` (clipped components) | `directed`, and `clipped` of every run | `tests/test_arith.py` |
| Rounding half away from zero, ties of both signs | `rounding_ties` (ties per output, sign and mode) | `ties_*` of every run | `tests/test_arith.py` |
| Alternating modes, bubbles, bursts, a mid-flight reset; no loss, duplicate or stale result | `protocol` | `protocol` | `tests/test_protocol.py` |
| At least 10,000 seeded random vectors per mode per default architecture | `random_per_mode` (forward and inverse counts) | `random_full_range`, `random_unit_disk` | `tests/test_random.py` |
| Every phase code; every ROM word and CORDIC coefficient reached | `every_phase` | `phase_sweep` | `tests/test_equivalence.py` |
| Folded and pipelined CORDIC bit-identical at equal N | `schedules_agree` (differing transactions) | `phase_sweep` | `tests/test_equivalence.py` |
| Latency and II against the contract | `cycle_contract` | every run (`latency_observed`, `ii_observed`) | `tests/test_protocol.py` |
| The synthesized netlist computes the same integers | `gate_level` (netlist SHA-256, and whether `results/synth/rtl_sources.csv` names the current RTL) | `gls_*` | `tests/test_gls.py` (skipped for a configuration without a netlist in `build/syn/gls/`) |

The integer oracle itself is pinned to the SPEC and DESIGN text by
`tests/test_models.py` (section "Known answers"), and the generated RTL
constants are checked against their generator there as well.
