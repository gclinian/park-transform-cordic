# Fixed-point Park transforms for robot-joint motor control

A "DSP in VLSI Design" term project (Implementation track). One synthesizable
SystemVerilog core, `park_core`, computes the forward and inverse Park
transform with three interchangeable trigonometric engines, and the project
measures what each costs at comparable accuracy:

| Design | Engine | Latency (cycles) | Initiation interval |
|---|---|---|---|
| `lut256` | quarter-wave sine ROM, 256 intervals | 4 | 1 |
| `fold14` | folded (word-serial) CORDIC, 14 iterations | 18 | 15 |
| `pipe14` | pipelined (unrolled) CORDIC, 14 iterations | 18 | 1 |

All three share one multiply/add/round/saturate datapath and are verified bit
for bit against an integer model, synthesized to a 32 nm standard-cell library,
and run inside a closed-loop simulation of a motor-driven one-link robot arm
with the RTL simulator in the loop.

![One-link arm with the LUT core in the loop](results/robot/arm_lut256_rtl.gif)

**Status: work in progress.** The assignment brief is [`SPEC.md`](SPEC.md) and
the design contract everything is written against is
[`docs/DESIGN.md`](docs/DESIGN.md).

| Part | State | Where |
|---|---|---|
| RTL, integer and float64 models, testbench, scoreboard | done, independently reviewed | `rtl/`, `model/`, `tb/`, `sim/` |
| Arithmetic and protocol regression (VCS and Xcelium) | done, 0 mismatches in 1,496,874 transactions on VCS | `tests/`, [`results/tests/`](results/tests/README.md) |
| Accuracy and precision sweep, predicted against measured | done | [`results/accuracy/`](results/accuracy/README.md) |
| Cycle behaviour, labelled waveforms, workload interpretation | done | [`results/cycle/`](results/cycle/README.md) |
| Synthesis: 17 configurations, area and timing | done for the previous RTL revision, rerun pending | [`results/synth/`](results/synth/README.md) |
| Place and route, two-corner sign-off timing, layouts | done for the previous RTL revision, rerun pending | [`results/pnr/`](results/pnr/README.md) |
| Robot arm with RTL in the loop | done | [`results/robot/`](results/robot/metrics.md) |
| Architecture and timing diagrams | done | [`docs/figures/`](docs/figures/README.md) |
| Comparison with published architectures | done | [`docs/related_work.md`](docs/related_work.md), [`docs/references.md`](docs/references.md) |
| Gate-level power, architecture extensions, final report | in progress | |

The review of the RTL replaced each add-or-subtract pair by a single adder,
which changes no output and no cycle count but makes every design smaller.
The synthesis and place-and-route numbers in `results/` still describe the RTL
before that change (their recorded source hashes say which) and are being
regenerated.

![Placed and routed cores at one scale](results/pnr/layout_all.png)

## Running it

The flow uses Synopsys VCS (simulation), Cadence Xcelium (cross-check),
Synopsys Design Compiler, IC Compiler and PrimeTime with the SAED 32/28 nm
educational library (synthesis, place and route, timing) and Python 3.12. `env.sh` finds the tools; see its header for the
variables to set on another machine.

```
make setup          # Python environment
make test           # regression on VCS;  make test SIM=xrun  for Xcelium
make sweep          # accuracy and precision sweep
make cycle          # latency, initiation interval, waveforms, workload
make synth          # both synthesis campaigns (about an hour)
make pnr            # place and route, sign-off timing, layout figures
make demo           # robot arm with the RTL in the loop
make figures        # architecture diagrams
make                # list every target
```

Every number in `results/` is written by a script from simulator or synthesis
output; nothing is edited by hand.
