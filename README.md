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
| RTL, integer and float64 models, testbench, scoreboard | done | `rtl/`, `model/`, `tb/`, `sim/` |
| Arithmetic and protocol regression (VCS and Xcelium) | done, 0 mismatches in 654,220 transactions | `tests/`, `results/tests/` |
| Synthesis: 17 configurations, area and timing | done | `syn/`, `results/synth/` |
| Robot arm with RTL in the loop | done | `robot/`, `results/robot/` |
| Architecture and timing diagrams | done | `docs/figures/` |
| Comparison with published architectures | done | `docs/related_work.md`, `docs/references.md` |
| Accuracy sweep, cycle-behaviour experiment, waveforms | in progress | |
| Final report | in progress | |

## Running it

The flow uses Synopsys VCS (simulation), Cadence Xcelium (cross-check),
Synopsys Design Compiler with the SAED 32/28 nm educational library
(synthesis) and Python 3.12. `env.sh` finds the tools; see its header for the
variables to set on another machine.

```
make setup          # Python environment
make test           # regression on VCS;  make test SIM=xrun  for Xcelium
make synth          # both synthesis campaigns (about an hour)
make demo           # robot arm with the RTL in the loop
make figures        # architecture diagrams
make                # list every target
```

Every number in `results/` is written by a script from simulator or synthesis
output; nothing is edited by hand.
