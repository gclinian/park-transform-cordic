# Folding, pipelining and table lookup for a robot-joint Park transform

A term project for the course "DSP in VLSI Design" (Implementation track). One synthesizable SystemVerilog core, `park_core`, computes the forward and inverse Park transform of a motor current loop in fixed point, with five interchangeable architectures: a quarter-wave sine table, a folded and a pipelined CORDIC (the three the brief asks for, each feeding one four-multiplier datapath), and two CORDIC rotators that turn the input vector itself, a known technique, and need no general multiplier, only a constant gain correction. The project measures what each costs at comparable accuracy: RTL simulation against two oracles, synthesis and place and route in the SAED 32 nm educational standard-cell library, gate-level power estimates, and a simulated robot arm with the RTL in its control loop. Every number below is generated from the committed measurements and links to its source.

Configuration names: `lut` followed by the number of quarter-wave intervals of its table (`lut256`); `fold` and `pipe` followed by the number N of micro-rotations of the folded and the pipelined CORDIC (`fold14`, `pipe14`); `rfold` and `rpipe` for the folded and the pipelined rotator, a CORDIC that rotates the input vector itself (`rfold14`, `rpipe14`); a `u` suffix gives UNROLL, the micro-rotations per clock (`fold14u2`), and `-hold0` marks HOLD_COEF = 0. The five default designs are `lut256`, `fold14`, `pipe14`, `rfold14` and `rpipe14`. A configuration *qualifies* when its peak error meets the accuracy target; its *achieved clock* is the shortest passing period of a ladder of trial periods.

![The five routed cores at one scale](results/pnr/layout_all.png)

| The arm with the RTL of `lut256` in the loop | Area against time per transform, every configuration |
|---|---|
| ![One-link arm lifting with the RTL in the loop](results/robot/arm_lut256_rtl.gif) | ![Design space](results/summary/design_space.png) |

<!-- BEGIN generated: five-designs (make report; do not edit) -->
| Design | [Peak error (p.u.)](results/accuracy/accuracy_summary.csv)<br>measured, RTL | [Latency / II (cycles)](results/cycle/cycle.csv)<br>measured, RTL | [Area (µm²)](results/synth/synth_summary.csv)<br>measured, post-synthesis at [1.900 ns](results/synth/synth_summary.csv) | [Clock (ns)](results/synth/performance.csv)<br>measured, post-synthesis | [Clock (ns)](results/pnr/achieved_clock.csv)<br>measured, post-route | [Time per transform (ns)](results/summary/designs.csv)<br>derived: II x post-synthesis clock | [Energy per transform (pJ)](results/gls/energy_area_time.csv)<br>estimate, post-synthesis at [1.900 ns](results/gls/energy_area_time.csv) | [Energy per transform (pJ)](results/pnr/power.csv)<br>estimate, post-route at [2.000 ns](results/pnr/achieved_clock.csv) |
|---|--:|--:|--:|--:|--:|--:|--:|--:|
| `lut256` | 6.08e-03 | 4 / 1 | 17,568 | 1.750 | 1.900 | 1.750 | 15.4 | 17.7 |
| `fold14` | 1.60e-04 | 18 / 15 | 18,972 | 1.800 | 1.900 | 27.000 | 118.9 | 138.1 |
| `pipe14` | 1.60e-04 | 18 / 1 | 36,454 | 1.800 | 1.900 | 1.800 | 37.0 | 41.5 |
| `rfold14` | 1.53e-04 | 16 / 15 | 9,057 | 1.850 | 2.000 | 27.750 | 74.0 | 90.5 |
| `rpipe14` | 1.53e-04 | 16 / 1 | 27,685 | 1.850 | 1.900 | 1.850 | 27.8 | 30.6 |

*The five default designs. Peak error: largest component error of the RTL outputs against a float64 rotation over every tested vector of norm <= 1 (the target is 0.01 p.u.). Area: standard-cell area of the SAED 32 nm educational library after synthesis at one common clock constraint. Clocks: the shortest passing point of a ladder of trial periods, after synthesis (slow corner, wire-load model, ideal clock) and after place and route (signed off on two corners). Time per transform: initiation interval (II) times the post-synthesis clock. Energy: tool estimates for a full-rate stream of random vectors. Each column header links to its source file.*
<!-- END generated: five-designs -->

## The answer

*For a robot joint controller, what do quarter-wave lookup, folded CORDIC and pipelined CORDIC cost at comparable transform accuracy? Does faster sustained throughput benefit a single feedback loop, a stream of independent vectors, or both?* ([SPEC.md](SPEC.md))

<!-- BEGIN generated: answer (make report; do not edit) -->
Of the three architectures of the brief, at the common clock and each meeting the target, the quarter-wave table is the smallest (lut256, [17,568 µm²](results/synth/synth_summary.csv)), the folded CORDIC follows ([18,937 µm²](results/synth/synth_summary.csv) to [19,150 µm²](results/synth/synth_summary.csv) for every qualifying N, [7.8 %](results/synth/synth_summary.csv) or more above lut256) and the pipelined CORDIC is the largest (pipe8, [25,573 µm²](results/synth/synth_summary.csv), [33.5 %](results/synth/synth_summary.csv) above the largest folded one); each step exceeds the [3.4 %](results/synth/variation.csv) area variation. <sup>[rq1.brief_order](report/REPORT.md#claim-rq1.brief_order)</sup>

This order holds for the brief's target and the [1.900 ns](results/synth/synth_summary.csv) constraint, not in general. Under a relaxed [5.000 ns](docs/figures/area_constraints.csv) constraint fold14 and lut256 tie ([0.31 %](docs/figures/area_constraints.csv) apart against a [3.38 %](docs/figures/area_constraints.csv) spread of identical RTL; rw.rom). At half the target, [0.005 p.u.](params/manifest.json), lut256 no longer qualifies: the cheapest qualifying table, lut512 ([20,470 µm²](results/synth/synth_summary.csv)), and the cheapest qualifying pipelined CORDIC, pipe10 ([29,280 µm²](results/synth/synth_summary.csv)), are [6.9 %](results/synth/synth_summary.csv) and [52.9 %](results/synth/synth_summary.csv) above the largest qualifying folded CORDIC ([19,150 µm²](results/synth/synth_summary.csv)), so the folded CORDIC becomes the smallest of the three. <sup>[ans.cost_conditions](report/REPORT.md#claim-ans.cost_conditions)</sup>

The folded CORDIC buys its small area with throughput: at each core's own achieved post-synthesis clock fold14 delivers one transform every [27.000 ns](results/summary/designs.csv) (II [15](results/cycle/cycle.csv)), against [1.800 ns](results/summary/designs.csv) for pipe14 and [1.750 ns](results/summary/designs.csv) for lut256 (II [1](results/cycle/cycle.csv)). <sup>[ans.fold_price](report/REPORT.md#claim-ans.fold_price)</sup>

Beyond the brief, the rotators replace the four multipliers by a constant gain correction: every qualifying folded rotator ([8,733 µm²](results/synth/synth_summary.csv) to [9,203 µm²](results/synth/synth_summary.csv)) needs [0.50](results/synth/synth_summary.csv) to [0.52](results/synth/synth_summary.csv) of lut256's area, and the cheapest pipelined rotator, rpipe8 ([17,980 µm²](results/synth/synth_summary.csv), II [1](results/cycle/cycle.csv)), differs from lut256 by [2.3 %](results/synth/synth_summary.csv), inside the [3.4 %](results/synth/variation.csv) area variation: a tie. <sup>[rq1.rotators](report/REPORT.md#claim-rq1.rotators)</sup>

In the closed robot loop, where each control tick runs a forward transform, the controller and an inverse transform that needs the controller's result, fold14 (II [15](results/cycle/cycle.csv)) and pipe14 (II [1](results/cycle/cycle.csv)) leave identical traces, value for value and cycle for cycle; for a stream of independent vectors pipe14 sustains [15.0](results/summary/designs.csv) times fold14's rate at achieved clocks that tie. <sup>[ans.throughput](report/REPORT.md#claim-ans.throughput)</sup>

So a lower II (faster sustained throughput) benefits a stream of independent vectors and does not benefit a single feedback loop, which waits for two dependent transforms per update. Latency is the only cycle property such a loop could use, and at this robot's [10 kHz](params/robot.json) control rate it does not limit the loop either: the slowest default designs (fold14 and pipe14, [36 cycles](results/cycle/workload.csv) per update) would start to limit it only above [2,778 kHz](results/cycle/workload.csv) at an assumed [100 MHz](results/cycle/workload.csv) clock, [278](report/REPORT.md#claim-rq2.answer) times the robot's rate, and every core tracks the lift like the float64 run (robot.tracking). Of the default designs lut256 has the shortest latency, [4 cycles](results/cycle/cycle.csv) per transform or [7.0 ns](results/summary/designs.csv) at its achieved clock against [29.6 ns](results/summary/designs.csv) to [32.4 ns](results/summary/designs.csv); that lead would count only in a loop far faster than this one. <sup>[rq2.answer](report/REPORT.md#claim-rq2.answer)</sup>
<!-- END generated: answer -->

<!-- BEGIN generated: conditions (make report; do not edit) -->
**Conditions.** Area is cell area in the SAED 32 nm educational library after synthesis at one common clock constraint of [1.900 ns](results/synth/synth_summary.csv), which all 27 configurations without unrolling meet (slow corner, wire-load model, ideal clock); a clock is the shortest passing point of a ladder of trial periods; a difference within [3.38 %](results/synth/variation.csv) in area or [5.71 %](results/synth/variation.csv) in period is a tie: these are the largest spreads synthesis showed between configurations expected to cost the same (results/synth/variation.csv), not run-to-run noise, for [39](results/synth/rerun_check.csv) of [39](results/synth/rerun_check.csv) repeated runs were identical (lim.ties); power and energy are tool estimates; the robot loop is one trajectory at a [10 kHz](params/robot.json) control tick, at which every configuration leaves the core idle for at least [99.6 %](results/cycle/workload.csv) of the tick at an assumed [100 MHz](results/cycle/workload.csv) clock (a larger share at its achieved clock). <sup>[ans.conditions](report/REPORT.md#claim-ans.conditions)</sup>
<!-- END generated: conditions -->

The argument, the verification, the limits and the comparison with published architectures are in the report, [`report/REPORT.md`](report/REPORT.md); the design contract is [`docs/DESIGN.md`](docs/DESIGN.md) and the assignment [`SPEC.md`](SPEC.md).

## Run it

**Requirements.** Python 3.12 with the packages pinned in [`requirements.txt`](requirements.txt) (`make setup` creates `.venv` from binary wheels). For the measurement targets: Synopsys VCS, Design Compiler, IC Compiler, PrimeTime and PrimePower, Cadence Xcelium (optional cross-check) and the SAED 32/28 nm EDK. `source env.sh` finds them from `CAD_ROOT`, the site's tool tree: export it, or write `export CAD_ROOT=<site CAD tree>` into `env.local.sh` next to `env.sh` (git-ignored). The header of `env.sh` names the variables to set on a machine with another layout.

| Target | What it does | Needs | Recorded run time |
|---|---|---|---|
| `make setup` | create `.venv` and install `requirements.txt` | Python | not recorded |
| `make all` | every result from an empty `build/`, in dependency order, then `make check` and the comparison of `results/REPRODUCIBILITY.md` | every tool below | below (hours) |
| `make check` | every inexpensive check: constants, figures, layout records, stale inputs, model-only tests | none | in `results/REPRODUCIBILITY.md` |
| `make test` | RTL regression on VCS (`SIM=xrun`: Xcelium subset); records `results/tests` | VCS; the gate-level part needs `make netlists` first | below |
| `make sweep` | accuracy and precision of every configuration on the RTL; `results/accuracy` | VCS | not recorded |
| `make cycle` | latency, II, waveforms, workload; `results/cycle` | VCS, Xcelium | not recorded |
| `make synth` | every Design Compiler campaign and the regression netlists; `results/synth` | Design Compiler | below |
| `make netlists` | only the gate-level netlists `make test` simulates | Design Compiler | below |
| `make gls` | gate-level simulation and power of the five designs and two ablations; `results/gls` | VCS, Design Compiler | not recorded |
| `make pnr` | place and route, sign-off timing, post-route simulation and power, layout figures; `results/pnr` | IC Compiler, PrimeTime, PrimePower, VCS | below |
| `make demo` | robot arm with the RTL of the five designs in the loop, animations; `results/robot` | VCS | below (simulations only) |
| `make figures` | architecture and timing diagrams; `docs/figures` | none | not recorded |
| `make summary` | joins every track into `results/summary`: design table, Pareto analysis, claims | none | not recorded |
| `make report` | `make summary`, then this README's generated blocks, `report/REPORT.md` and the measured blocks of `docs/related_work.md` | none | not recorded |
| `make slides` | `make report`, then the narrated deck `slides/park_transform.pptx`, a preview image of every slide and the narration scripts | none | not recorded |
| `make media` | `make report`, then the shareable images and captioned animation of `docs/media` and the post drafts in `social/` (not committed) | none | not recorded |

Each measurement target has a report-only form that rebuilds its directory from the committed logs without a tool (`make accuracy-report`, `make cycle-report`, `make synth-report`, `make pnr-report`, `make demo-report`), and the deliverables have check forms that rebuild into a scratch directory and fail on any difference (`make figures-check`, `make summary-check`, `make report-check`, `make slides-check`, `make media-check`). `make` lists every target.

<!-- BEGIN generated: run-times (make report; do not edit) -->
Recorded run times on the shared machine used: the VCS regression [471 s](results/tests/pytest_vcs.log), the Xcelium subset [64 s](results/tests/pytest_xrun.log); synthesis [561](results/synth/campaigns.csv) Design Compiler runs, [51.4 h](results/synth/campaigns.csv) of tool time in a pool of [8](results/synth/campaigns.csv) jobs, the longest campaign (extension) spanning [4.0 h](results/synth/campaigns.csv); the regression netlists alone [794 s](results/synth/campaigns.csv); the place-and-route ladder campaign [23 min](results/pnr/raw/ladder/campaign.json) of wall time (the other campaigns are in results/pnr/README.md); the robot loop's 11 runs, fault runs included, [65 s](results/robot/simulation_record.json) of simulation. <sup>[repro.times](report/REPORT.md#claim-repro.times)</sup>
<!-- END generated: run-times -->

<!-- BEGIN generated: clean-run (make report; do not edit) -->
One `make all` from an empty build directory regenerated every result: all [12](results/reproducibility_steps.csv) steps exited 0, in [11 h 51 min](results/reproducibility_steps.csv) of wall time on the shared machine. Of the [3,051](results/reproducibility.csv) files under `results/` and `docs/figures`, [774](results/reproducibility.csv) are byte-identical to the ones the run started from, [2,272](results/reproducibility.csv) differ only in dates, run times or hashes of such files, and [5](results/reproducibility.csv) differ in more. Each of those has a recorded cause, and there are two: the regression runs before the gate-level step and so skips one test, and one place-and-route run is stopped by a time limit, so how far it got depends on the machine's load while its outcome (failed) is the same. No measured table changed otherwise. The comparison was made in one checkout location on one machine (results/REPRODUCIBILITY.md). <sup>[repro.clean_run](report/REPORT.md#claim-repro.clean_run)</sup>
<!-- END generated: clean-run -->

**A clean clone** has no `build/` directory: `make check`, `make summary`, `make report` and every `-check` target run at once; `make test` on a host with Design Compiler expects the netlists of `make netlists`; `make synth-report` and `make pnr-report` need the tool reports in `build/` that only their full targets write. The committed results describe one RTL revision; `make summary` refuses to join results of different revisions.

<!-- BEGIN generated: versions (make report; do not edit) -->
Tool versions as the runs recorded them: [VCS Q-2020.03](results/tests/versions_vcs.json) and Xcelium [22.03-s003](results/tests/versions_xrun.json) for simulation, Design Compiler [V-2023.12](results/synth/flow_record.txt) for synthesis, IC Compiler [V-2023.12](results/pnr/flow_record.txt) for place and route, PrimeTime and PrimePower [T-2022.03](results/pnr/flow_record.txt) for sign-off timing and post-route power, the SAED 32/28 nm educational library, and Python [3.12.13](results/tests/versions_vcs.json) with XlsxWriter [3.3.5](results/tests/versions_vcs.json), fonttools [4.69.1](results/tests/versions_vcs.json), imageio [2.38.2](results/tests/versions_vcs.json), imageio-ffmpeg [0.7.0](results/tests/versions_vcs.json), lxml [6.2.1](results/tests/versions_vcs.json), matplotlib [3.11.2](results/tests/versions_vcs.json), numpy [2.2.6](results/tests/versions_vcs.json), pillow [12.2.0](results/tests/versions_vcs.json), pytest [9.2.0](results/tests/versions_vcs.json), python-pptx [1.0.2](results/tests/versions_vcs.json), scipy [1.16.3](results/tests/versions_vcs.json), typing_extensions [4.16.0](results/tests/versions_vcs.json). <sup>[repro.versions](report/REPORT.md#claim-repro.versions)</sup>
<!-- END generated: versions -->

## Repository

| Path | Contents |
|---|---|
| [`SPEC.md`](SPEC.md) | the assignment brief |
| [`docs/DESIGN.md`](docs/DESIGN.md) | the design contract: formats, pipeline boundaries, handshake, testbench protocol, layout |
| `rtl/` | `park_core` and its engines; `rtl/gen/` the generated constants |
| `model/parkfx/` | integer models of every architecture and the float64 oracle |
| `tb/`, `sim/`, `tests/` | testbench, simulator harness and scoreboard, pytest regression |
| `experiments/` | accuracy, cycle, waveform and workload experiments |
| `syn/`, `syn/gls/` | Design Compiler scripts and parsers; gate-level simulation and power |
| `pnr/` | IC Compiler, PrimeTime and PrimePower scripts, layout rendering |
| `robot/` | motor, arm and controllers, the RTL-in-the-loop run, the animations |
| `analysis/` | the cross-track join, Pareto analysis and figures behind `results/summary`; the shareable images of `docs/media` and the post drafts (`media.py`, `social.py`) |
| `report/` | the registry of claims (`claims.py`, `claims_report.py`), the report template and its builder |
| `slides/` | the deck builder (`build_slides.py`), what the slides and the narration say (`content.py`), their figures and checks |
| [`docs/figures/`](docs/figures/README.md) | architecture and timing diagrams |
| [`docs/related_work.md`](docs/related_work.md), [`docs/references.md`](docs/references.md) | comparison with published architectures, and the checked references |
| `params/` | configuration manifest, generated constants, robot parameters |

## Results

| Directory | What it holds |
|---|---|
| [`report/REPORT.md`](report/REPORT.md) | the final report: question, answer, every finding with its source |
| [`slides/`](slides/script.md) | the narrated deck `park_transform.pptx` (a draft for the team), a preview image of every slide in `slides/preview/`, the narration in English (`script.md`) and Traditional Chinese (`script_zh.md`), and `numbers.csv`, which traces every number of the deck to its claim, file and column |
| [`docs/media/`](docs/media/README.md) | shareable images (the project in one image, the design space, the rotator) and the robot animation with a caption band; `numbers.csv` traces every number drawn to its claim, file and column |
| [`results/summary/`](results/summary/README.md) | one row per configuration joining every track; Pareto fronts; the claims |
| [`results/tests/`](results/tests/README.md) | the regression: every SPEC check, both simulators, the gate-level check |
| [`results/accuracy/`](results/accuracy/README.md) | peak error and RMS error of every configuration, predicted against measured |
| [`results/cycle/`](results/cycle/README.md) | latency, II, waveforms, the workload interpretation |
| [`results/synth/`](results/synth/README.md) | area, achieved clocks, clock limiters, unfolding, the coefficient hold |
| [`results/gls/`](results/gls/README.md) | gate-level simulation, timing-annotated simulation, power and energy estimates |
| [`results/pnr/`](results/pnr/README.md) | place and route: closing clocks, tool noise, layouts, post-route power |
| [`results/robot/`](results/robot/README.md) | the arm with the RTL in the loop: tracking, core comparison, animations |
