"""Joint-angle reference: hold, half-cosine lift, hold, half-cosine return, settle.

A half-cosine segment ``A/2 * (1 - cos(pi * tau / T))`` starts and ends with
zero speed, so the reference speed is continuous and the controller is never
asked for a step in torque by the reference itself.
"""
from __future__ import annotations

import math

from .params import TrajectorySpec


class Trajectory:
    def __init__(self, spec: TrajectorySpec):
        if spec.lift_start_s + spec.lift_duration_s > spec.return_start_s:
            raise ValueError("the lift must end before the return starts")
        self.spec = spec

    def reference(self, t: float) -> tuple[float, float]:
        """``(theta_ref, omega_ref)`` in rad and rad/s at time ``t`` seconds."""
        s = self.spec
        amp = s.amplitude_rad
        if t < s.lift_start_s:
            return 0.0, 0.0
        if t < s.lift_start_s + s.lift_duration_s:
            return _half_cosine(amp, t - s.lift_start_s, s.lift_duration_s)
        if t < s.return_start_s:
            return amp, 0.0
        if t < s.return_start_s + s.return_duration_s:
            theta, omega = _half_cosine(amp, t - s.return_start_s, s.return_duration_s)
            return amp - theta, -omega
        return 0.0, 0.0


def _half_cosine(amplitude: float, tau: float, duration: float) -> tuple[float, float]:
    """Rise from 0 to ``amplitude`` over ``duration``: value and derivative at ``tau``."""
    phase = math.pi * tau / duration
    return (0.5 * amplitude * (1.0 - math.cos(phase)),
            0.5 * amplitude * math.pi / duration * math.sin(phase))
