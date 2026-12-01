"""Closed-loop runner: plant, controllers and one transform backend.

Tick k (period Ts, time t_k = k Ts):

1. sample the plant: joint angle and speed, and the stationary currents
   derived from the plant state at the true electrical angle;
2. forward transform at the measured electrical angle -> (i_d, i_q) feedback;
3. position PD -> i_q reference (limited), i_d reference = 0;
4. d/q current PI on the *returned* feedback -> (v_d, v_q), vector-limited;
5. inverse transform at the same angle -> (v_alpha, v_beta);
6. the returned voltages join a FIFO of ``command_delay_ticks`` entries; the
   plant is integrated over [t_k, t_k + Ts) with the stationary voltage that
   leaves the FIFO (zero before the first command arrives).

With the default delay of one tick, the command computed from the sample at
t_k is applied over [t_{k+1}, t_{k+2}), like a PWM unit that updates its duty
cycles synchronously at the start of each period.  Simulated time advances by
Ts per tick whatever the backend: RTL clock cycles are recorded in the trace
but never influence the mechanics.
"""
from __future__ import annotations

from collections import deque

from .control import make_controllers
from .params import RobotParams
from .plant import REST, PmsmArm
from .trace import Trace
from .trajectory import Trajectory


class ClosedLoop:
    """Plant, reference, controllers and command FIFO of one run.

    The mutable state (``plant_state``, the PI integrators and ``pending``) is
    public so that :mod:`robot.tuning` can linearise exactly this sampled-data
    loop around an operating point.
    """

    def __init__(self, params: RobotParams, backend, reference=None):
        self.backend = backend
        self.plant = PmsmArm(params.motor)
        self.reference = reference or Trajectory(params.trajectory).reference
        self.position_pd, self.current_pi = make_controllers(params)
        self.pending = deque([(0.0, 0.0)] * params.timing.command_delay_ticks)
        self.plant_state = REST
        self._pole_pairs = params.motor.pole_pairs
        self._ts = params.timing.period_s
        self._substeps = params.timing.substeps

    def tick(self, t: float) -> tuple:
        """Run one controller period starting at ``t``; return its trace row
        (ordered as :data:`robot.trace.ROW_COLUMNS`)."""
        state = self.plant_state
        theta_m, omega_m, id_true, iq_true = state
        i_alpha, i_beta = self.plant.stationary_currents(state)
        theta_e = self._pole_pairs * theta_m

        fwd = self.backend.forward(i_alpha, i_beta, theta_e)
        theta_ref, omega_ref = self.reference(t)
        iq_ref, iq_limited = self.position_pd.update(theta_ref, omega_ref, theta_m, omega_m)
        vd, vq, v_limited = self.current_pi.update(0.0, iq_ref, fwd.out0, fwd.out1)
        inv = self.backend.inverse(vd, vq, theta_e)

        self.pending.append((inv.out0, inv.out1))
        v_alpha, v_beta = self.pending.popleft()
        self.plant_state = self.plant.advance(state, v_alpha, v_beta, self._ts, self._substeps)

        return (t, theta_ref, theta_m, omega_m, 0.0, iq_ref, fwd.out0, fwd.out1,
                id_true, iq_true, vd, vq, inv.out0, inv.out1, iq_limited, v_limited,
                fwd.theta_code, fwd.input_clipped, inv.input_clipped,
                fwd.seq, fwd.accept_cycle, fwd.output_cycle,
                inv.seq, inv.accept_cycle, inv.output_cycle,
                fwd.x_code, fwd.y_code, fwd.u_code, fwd.v_code,
                inv.x_code, inv.y_code, inv.u_code, inv.v_code)


def run_closed_loop(params: RobotParams, backend, run: str,
                    duration_s: float | None = None, reference=None) -> Trace:
    """Simulate ``duration_s`` seconds (default: the whole trajectory) from rest.

    ``reference`` replaces the trajectory by another ``t -> (theta_ref,
    omega_ref)`` function (the limiter exercise uses a step)."""
    duration_s = params.trajectory.duration_s if duration_s is None else duration_s
    fs = params.timing.sample_rate_hz
    loop = ClosedLoop(params, backend, reference)
    rows = [loop.tick(k / fs) for k in range(round(duration_s * fs))]
    return Trace.from_rows(run, backend.name, backend.kind, rows,
                           has_transactions=backend.kind != "float",
                           seq_source=backend.seq_source)
