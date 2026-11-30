"""How the frozen controller gains were obtained, and the checks behind them.

Procedure (done once, on the float model; the results are frozen in
``params/robot.json`` and loaded unchanged by every run):

Current loops (identical d and q PI).  Per axis the plant is ``1 / (L s + R)``.
Placing the PI zero on the electrical pole (``ki / kp = R / L``) leaves the open
loop ``kp / (L s)``, whose crossover is ``kp / L``.  With the target bandwidth
``wc = 2 pi * 400 Hz``: ``kp = L wc``, ``ki = R wc``.  The one-tick
computational delay plus the zero-order hold (about 1.5 periods) cost
``wc * 1.5 Ts`` = 21.6 degrees of phase there, leaving about 68 degrees.
Back-calculation anti-windup uses the tracking time constant ``kp / ki = L / R``.

Position loop (PD on the rigid body).  With the current loop treated as unity
gain, ``J s^2 + (b + Kt kd) s + Kt kp = 0``; matching it to
``J (s^2 + 2 zeta wn s + wn^2)`` with ``wn = 2 pi * 10 Hz`` (40 times below the
current bandwidth) and ``zeta = 1`` gives ``kp = J wn^2 / Kt`` and
``kd = (2 zeta J wn - b) / Kt``.  The gravity stiffness ``m g l cos(theta)``
(at most ``m g l`` = 0.147 N m/rad) is neglected against ``J wn^2``
(31.6 N m/rad, 0.47 %); it shows up as the small steady droop of a PD loop
holding a load.

Gains are rounded to four significant digits.  The checks recorded by
:func:`tuning_record` are: the frozen gains match the formulas; the position
design's stiffness figures; frequency response of the discrete current loop
(crossover, phase and gain margin) with the exact zero-order-hold plant and the
configured command delay; eigenvalues of the complete sampled-data loop (plant
RK4, PI integrators, command FIFO) linearised numerically at rest and at the
45 degree hold; from the float reference run, tracking error, droop, current
and voltage headroom; and the limiter exercise, which drives the current limit
and the voltage-vector limit with and without anti-windup.

    python -m robot.tuning      print the derivation and checks; exit 1 on a mismatch
"""
from __future__ import annotations

import cmath
import math
import sys

import numpy as np

from .backends import FloatPark
from .frames import inverse_park
from .loop import ClosedLoop, run_closed_loop
from .params import RobotParams, load_params, with_dc_bus, without_anti_windup
from .trace import Trace

GAIN_ROUNDING_REL_TOL = 5e-4      # four significant digits


def derived_gains(params: RobotParams) -> dict[str, float]:
    m, g = params.motor, params.gains
    wn = 2.0 * math.pi * g.position_natural_hz
    wc = 2.0 * math.pi * g.current_bandwidth_hz
    kt, j = m.torque_constant, m.inertia_kg_m2
    return {
        "position_kp_a_per_rad": j * wn ** 2 / kt,
        "position_kd_a_s_per_rad": (2.0 * g.position_damping * j * wn - m.damping_nm_s_per_rad) / kt,
        "current_kp_v_per_a": m.inductance_h * wc,
        "current_ki_v_per_a_s": m.resistance_ohm * wc,
        "anti_windup_tracking_s": m.inductance_h / m.resistance_ohm,
    }


def frozen_gains(params: RobotParams) -> dict[str, float]:
    g = params.gains
    return {
        "position_kp_a_per_rad": g.position_kp,
        "position_kd_a_s_per_rad": g.position_kd,
        "current_kp_v_per_a": g.current_kp,
        "current_ki_v_per_a_s": g.current_ki,
        "anti_windup_tracking_s": g.anti_windup_tracking_s,
    }


def gains_match(params: RobotParams) -> bool:
    derived = derived_gains(params)
    return all(math.isclose(v, derived[k], rel_tol=GAIN_ROUNDING_REL_TOL)
               for k, v in frozen_gains(params).items())


def position_design(params: RobotParams) -> dict[str, float]:
    """Stiffness terms of the position-loop design: the rigid-body term the PD
    gains were matched to, and the gravity term that the design neglects."""
    m = params.motor
    wn = 2.0 * math.pi * params.gains.position_natural_hz
    rigid = m.inertia_kg_m2 * wn ** 2
    return {
        "torque_constant_nm_per_a": m.torque_constant,
        "rigid_body_stiffness_j_wn2_nm_per_rad": rigid,
        "gravity_stiffness_max_mgl_nm_per_rad": m.gravity_torque_max,
        "gravity_to_rigid_body_stiffness_pct": 100.0 * m.gravity_torque_max / rigid,
    }


def current_loop_response(params: RobotParams) -> dict[str, float]:
    """Open-loop frequency response of one current axis, sampled-data exact.

    Plant with zero-order hold ``b / (z - a)``, ``a = exp(-R Ts / L)``,
    ``b = (1 - a) / R``; command delay ``z^-d``; PI as implemented
    (integrator updated after the output): ``kp + ki Ts / (z - 1)``.
    Cross-coupling and back-EMF are disturbances to this loop and are left out.
    """
    m, g = params.motor, params.gains
    ts, d = params.timing.period_s, params.timing.command_delay_ticks
    a = math.exp(-m.resistance_ohm * ts / m.inductance_h)
    b = (1.0 - a) / m.resistance_ohm

    w = np.linspace(1.0, math.pi / ts, 200_000)          # rad/s, up to Nyquist
    z = np.exp(1j * w * ts)
    loop = (g.current_kp + g.current_ki * ts / (z - 1.0)) * b / (z - a) * z ** (-d)
    mag = np.abs(loop)
    phase = np.unwrap(np.angle(loop))
    i_c = int(np.argmax(mag < 1.0))                       # first gain crossover
    i_180 = np.flatnonzero(phase <= -math.pi)
    gain_margin_db = -20.0 * math.log10(mag[i_180[0]]) if i_180.size else math.inf

    # Closed-loop poles: (z - 1)(z - a) z^d + b (kp (z - 1) + ki Ts) = 0
    char = np.polyadd(np.polymul(np.polymul([1.0, -1.0], [1.0, -a]), [1.0] + [0.0] * d),
                      b * np.array([g.current_kp, g.current_ki * ts - g.current_kp]))
    return {
        "crossover_hz": w[i_c] / (2.0 * math.pi),
        "phase_margin_deg": math.degrees(math.pi + phase[i_c]),
        "gain_margin_db": gain_margin_db,
        "max_closed_loop_pole_abs": float(np.max(np.abs(np.roots(char)))),
    }


def hold_equilibrium(params: RobotParams, theta_ref: float) -> np.ndarray:
    """Steady state of the loop holding ``theta_ref``: PD droop against gravity,
    electrical steady state ``v_q = R i_q``, integrators and FIFO consistent."""
    m, g = params.motor, params.gains
    k = m.torque_constant * g.position_kp
    theta = theta_ref
    for _ in range(50):                    # Newton on k (theta_ref - theta) = m g l sin(theta)
        residual = k * (theta_ref - theta) - m.gravity_torque_max * math.sin(theta)
        theta += residual / (k + m.gravity_torque_max * math.cos(theta))
    i_q = g.position_kp * (theta_ref - theta)
    v_q = m.resistance_ohm * i_q
    v_alpha, v_beta = inverse_park(0.0, v_q, m.pole_pairs * theta)
    fifo = [v_alpha, v_beta] * params.timing.command_delay_ticks
    return np.array([theta, 0.0, 0.0, i_q, 0.0, v_q] + fifo)


def _one_tick(params: RobotParams, theta_ref: float, x: np.ndarray) -> np.ndarray:
    """The float closed loop's map over one tick, on the packed state
    ``[theta, omega, i_d, i_q, I_d, I_q, (v_alpha, v_beta) per FIFO slot]``."""
    loop = ClosedLoop(params, FloatPark(), reference=lambda t: (theta_ref, 0.0))
    loop.plant_state = tuple(x[:4])
    loop.current_pi.int_d, loop.current_pi.int_q = x[4], x[5]
    loop.pending.clear()
    loop.pending.extend(zip(x[6::2], x[7::2]))
    loop.tick(0.0)
    fifo = [v for pair in loop.pending for v in pair]
    return np.array(list(loop.plant_state) + [loop.current_pi.int_d, loop.current_pi.int_q] + fifo)


def linearised_poles(params: RobotParams, theta_ref: float) -> dict:
    """Eigenvalues of the central-difference Jacobian of the one-tick map at the
    hold equilibrium, and their continuous-time equivalents ``s = ln(z) / Ts``."""
    x0 = hold_equilibrium(params, theta_ref)
    residual = np.max(np.abs(_one_tick(params, theta_ref, x0) - x0))
    h = 1e-6
    jac = np.empty((x0.size, x0.size))
    for i in range(x0.size):
        dx = np.zeros_like(x0)
        dx[i] = h
        jac[:, i] = (_one_tick(params, theta_ref, x0 + dx) - _one_tick(params, theta_ref, x0 - dx)) / (2 * h)
    eig = np.linalg.eigvals(jac)
    ts = params.timing.period_s
    poles = []
    for z in sorted(eig, key=lambda z: -abs(z)):
        entry = {"z_abs": abs(z)}
        if abs(z) > 1e-9:
            s = cmath.log(z) / ts
            entry.update(s_real=s.real, s_imag=s.imag, wn_rad_s=abs(s),
                         zeta=-s.real / abs(s) if abs(s) > 0 else 1.0)
        poles.append(entry)
    return {"theta_ref_deg": math.degrees(theta_ref),
            "equilibrium_theta_deg": math.degrees(x0[0]),
            "equilibrium_residual": float(residual),
            "max_pole_abs": float(np.max(np.abs(eig))),
            "poles": poles}


def float_run_checks(params: RobotParams, reference: Trace) -> dict:
    """Headroom and tracking figures of the float reference run."""
    t, err = reference["time_s"], reference["theta_rad"] - reference["theta_ref_rad"]
    lo, hi = params.criteria.lift_window_s
    hold = (t >= lo) & (t < hi)
    m = params.motor
    amp = params.trajectory.amplitude_rad
    predicted_droop = hold_equilibrium(params, amp)[0] - amp
    return {
        "peak_tracking_error_deg": math.degrees(np.max(np.abs(err))),
        "hold_mean_error_deg": math.degrees(np.mean(err[hold])),
        "hold_droop_predicted_deg": math.degrees(predicted_droop),
        "max_angle_deg": math.degrees(np.max(reference["theta_rad"])),
        "min_angle_deg": math.degrees(np.min(reference["theta_rad"])),
        "peak_iq_a": float(np.max(np.abs(reference["iq_true_a"]))),
        "current_limit_a": params.drive.current_limit_a,
        "peak_voltage_v": float(np.max(np.hypot(reference["vd_cmd_v"], reference["vq_cmd_v"]))),
        "voltage_limit_v": params.drive.voltage_limit_v,
        "current_limit_active_ticks": int(np.sum(reference["iq_ref_limited"])),
        "voltage_limit_active_ticks": int(np.sum(reference["v_limited"])),
        "torque_constant_nm_per_a": m.torque_constant,
    }


def _limit_figures(trace: Trace, voltage_limit: float) -> dict:
    err = trace["theta_rad"] - trace["theta_ref_rad"]
    return {
        "current_limit_active_ticks": int(np.sum(trace["iq_ref_limited"])),
        "peak_iq_ref_a": float(np.max(np.abs(trace["iq_ref_a"]))),
        "peak_iq_a": float(np.max(np.abs(trace["iq_true_a"]))),
        "voltage_limit_active_ticks": int(np.sum(trace["v_limited"])),
        "peak_voltage_command_v": float(np.max(np.hypot(trace["vd_cmd_v"], trace["vq_cmd_v"]))),
        "voltage_limit_v": voltage_limit,
        "peak_tracking_error_deg": math.degrees(np.max(np.abs(err))),
        "max_angle_deg": math.degrees(np.max(trace["theta_rad"])),
        "final_angle_deg": math.degrees(trace["theta_rad"][-1]),
    }


def limiter_exercise(params: RobotParams) -> dict:
    """Float-model runs that drive the limits the nominal demo never reaches.

    * Step: the reference jumps to ``step_amplitude`` at t = 0; the position PD
      demands far more than the current-reference limit, so the clamp holds
      i_q* at the limit while the link accelerates.
    * Reduced bus: the standard trajectory with a DC bus so low that the
      voltage-vector limit is active during the lift, once with the frozen
      back-calculation anti-windup and once without it.  Without it the PI
      integrators keep integrating while the output is clipped and the link
      overshoots when the limit releases.
    """
    lim = params.limiter_exercise
    with FloatPark() as backend:
        step = run_closed_loop(params, backend, "step", lim.step_duration_s,
                               reference=lambda t: (lim.step_amplitude_rad, 0.0))
    low_bus = with_dc_bus(params, lim.reduced_dc_bus_v)
    reduced = {}
    for name, variant in (("with_anti_windup", low_bus),
                          ("without_anti_windup", without_anti_windup(low_bus))):
        with FloatPark() as backend:
            trace = run_closed_loop(variant, backend, name, lim.reduced_bus_duration_s)
        reduced[name] = _limit_figures(trace, low_bus.drive.voltage_limit_v)
    return {
        "step": {"amplitude_deg": math.degrees(lim.step_amplitude_rad),
                 "duration_s": lim.step_duration_s,
                 "current_reference_limit_a": params.drive.current_limit_a}
                | _limit_figures(step, params.drive.voltage_limit_v),
        "reduced_bus": {"dc_bus_v": lim.reduced_dc_bus_v,
                        "duration_s": lim.reduced_bus_duration_s} | reduced,
    }


def tuning_record(params: RobotParams, reference: Trace | None = None) -> dict:
    record = {
        "design_targets": {
            "position_natural_frequency_hz": params.gains.position_natural_hz,
            "position_damping_ratio": params.gains.position_damping,
            "current_bandwidth_hz": params.gains.current_bandwidth_hz,
        },
        "derived_gains": derived_gains(params),
        "frozen_gains": frozen_gains(params),
        "frozen_match_derived": gains_match(params),
        "position_design": position_design(params),
        "current_loop": current_loop_response(params),
        "linearised_loop": [linearised_poles(params, 0.0),
                            linearised_poles(params, params.trajectory.amplitude_rad)],
    }
    if reference is not None:
        record["float_run"] = float_run_checks(params, reference)
        record["limiter_exercise"] = limiter_exercise(params)
    return record


def main() -> int:
    params = load_params()
    record = tuning_record(params)
    print("gain                      derived       frozen")
    for k, v in record["derived_gains"].items():
        print(f"{k:26s}{v:12.6g} {record['frozen_gains'][k]:12.6g}")
    cl = record["current_loop"]
    print(f"current loop: crossover {cl['crossover_hz']:.1f} Hz, phase margin "
          f"{cl['phase_margin_deg']:.1f} deg, gain margin {cl['gain_margin_db']:.1f} dB, "
          f"max |closed-loop pole| {cl['max_closed_loop_pole_abs']:.4f}")
    for lin in record["linearised_loop"]:
        slow = [p for p in lin["poles"] if "wn_rad_s" in p][:4]
        print(f"linearised at {lin['theta_ref_deg']:.0f} deg: max |z| = {lin['max_pole_abs']:.5f}; "
              "slowest poles (wn rad/s, zeta): "
              + ", ".join(f"({p['wn_rad_s']:.1f}, {p['zeta']:.3f})" for p in slow))
    if not record["frozen_match_derived"]:
        print("frozen gains do not match the design formulas", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
