"""Robot-joint demonstration with the Park core in the loop (SPEC.md section 4).

One rigid link in a vertical plane, driven directly by a surface PMSM, follows
a 0 -> 45 -> 0 degree lift.  The current controller's Park and inverse-Park
transforms are the fixed-point core under test; everything else (plant,
position and current controllers, trajectory) is float64 software.

    params      frozen parameters from params/robot.json
    trajectory  hold / half-cosine lift / hold / half-cosine return / settle
    frames      float Park and inverse-Park rotations
    plant       PMSM dq model + rigid link with gravity, fixed-step RK4
    control     position PD -> i_q reference; d/q current PI with vector
                limit and back-calculation anti-windup
    backends    FloatPark (float reference), ModelPark (integer oracle),
                RtlPark (live RTL simulator), ZeroVoltageFault (fault injection)
    loop        sample-and-hold closed loop, one trace row per controller tick
    trace       trace columns (including the words of every transaction), CSV
                format and loader
    checks      pre-render checks, metrics, cycle budget, RTL-vs-model comparison
    compare     recorded transactions replayed on the integer model; cores
                compared with each other, open and closed loop
    synth_inputs  achieved clock and area from results/synth, by RTL revision
    tuning      gain derivation and loop analysis behind the frozen gains
    render      summary and five-core figures, MP4 / GIF animations
    run_demo    simulation step (then the report step): python -m robot.run_demo --help
    report      report step from recorded traces, no simulator: python -m robot.report
    readme      results/robot/README.md from the report's CSV files

Design decisions shared by every run:

* Sample and hold.  The plant is sampled at tick k (10 kHz); the forward
  transform, the controllers and the inverse transform run during tick k; the
  returned stationary voltages reach the plant at tick k + 1 and are held for
  one period (``timing.command_delay_ticks``, default 1), as with a PWM unit
  that updates synchronously.  RTL clock cycles are recorded per transaction
  but never change the simulated time base.
* Independent plant.  The plant derives the stationary current measurement
  from its own state with float transforms at the true electrical angle and
  rotates the applied stationary voltage into its rotor frame at every RK4
  stage.  The transform under test only ever sees the measurement.
* Quantisation.  Currents / 4 A and voltages / 16 V become Q2.14 codes (round
  half away from zero, then saturate); the angle code is
  ``round(p theta_m / (2 pi) * 65536) mod 65536``.  Clamps are recorded.
* Integration.  Classical RK4 with ``timing.rk4_substeps_per_tick`` steps per
  controller period; run_demo records a step-halving check.
"""
