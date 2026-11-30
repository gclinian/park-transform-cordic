"""Cascaded joint controller: position PD -> i_q reference -> d/q current PI.

The position loop produces only a q-axis current reference (the d-axis
reference is zero: a surface PMSM gains no torque from i_d).  The current loops
act on the d/q currents returned by the transform backend under test, so a
quantisation or arithmetic error in the forward transform reaches the plant
exactly as it would in hardware.
"""
from __future__ import annotations

import math

from .params import RobotParams


class PositionPD:
    """``i_q* = kp (theta_ref - theta) + kd (omega_ref - omega)``, clipped to +/- limit."""

    def __init__(self, kp: float, kd: float, current_limit: float):
        self.kp, self.kd, self.limit = kp, kd, current_limit

    def update(self, theta_ref: float, omega_ref: float,
               theta: float, omega: float) -> tuple[float, bool]:
        """Return the limited i_q reference and whether the limit was active."""
        iq_ref = self.kp * (theta_ref - theta) + self.kd * (omega_ref - omega)
        if abs(iq_ref) > self.limit:
            return math.copysign(self.limit, iq_ref), True
        return iq_ref, False


class CurrentPI:
    """d/q current PI controllers sharing one voltage-vector limit.

    Per axis ``v = kp e + I`` with the integrator updated *after* the output,
    ``I <- I + Ts (ki e + (v_lim - v) / T_t)``.  The second term is
    back-calculation anti-windup: while the voltage vector is limited the
    integrator is pulled toward the value that would just produce the limited
    output, with tracking time constant ``T_t``; it is zero otherwise.  The limit
    scales the vector (v_d, v_q) radially onto the circle of radius
    ``voltage_limit``, preserving its direction.
    """

    def __init__(self, kp: float, ki: float, period_s: float,
                 voltage_limit: float, tracking_s: float):
        self.kp, self.ki, self.ts = kp, ki, period_s
        self.limit = voltage_limit
        self.tracking_gain = period_s / tracking_s
        self.int_d = 0.0
        self.int_q = 0.0

    def update(self, id_ref: float, iq_ref: float,
               id_fb: float, iq_fb: float) -> tuple[float, float, bool]:
        """Return the limited ``(v_d, v_q)`` command and whether the limit was active."""
        e_d, e_q = id_ref - id_fb, iq_ref - iq_fb
        v_d = self.kp * e_d + self.int_d
        v_q = self.kp * e_q + self.int_q
        norm = math.hypot(v_d, v_q)
        limited = norm > self.limit
        if limited:
            scale = self.limit / norm
            vd_lim, vq_lim = v_d * scale, v_q * scale
        else:
            vd_lim, vq_lim = v_d, v_q
        self.int_d += self.ts * self.ki * e_d + self.tracking_gain * (vd_lim - v_d)
        self.int_q += self.ts * self.ki * e_q + self.tracking_gain * (vq_lim - v_q)
        return vd_lim, vq_lim, limited


def make_controllers(params: RobotParams) -> tuple[PositionPD, CurrentPI]:
    g = params.gains
    return (PositionPD(g.position_kp, g.position_kd, params.drive.current_limit_a),
            CurrentPI(g.current_kp, g.current_ki, params.timing.period_s,
                      params.drive.voltage_limit_v, g.anti_windup_tracking_s))
