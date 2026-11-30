"""Surface PMSM driving a one-link arm in a vertical plane (SPEC.md section 4).

State ``(theta_m, omega_m, i_d, i_q)``: joint angle (rad, zero pointing down),
joint speed (rad/s) and the rotor-frame currents (A).  With ``p`` pole pairs,
``theta_e = p theta_m`` and ``omega_e = p omega_m``:

    L di_d/dt     = v_d - R i_d + omega_e L i_q
    L di_q/dt     = v_q - R i_q - omega_e (L i_d + psi)
    torque        = 1.5 p psi i_q
    J domega_m/dt = torque - b omega_m - m g l sin(theta_m)
    dtheta_m/dt   = omega_m

The plant is independent of the transform under test.  Its input is the
stationary voltage (v_alpha, v_beta) held by the inverter for one controller
period; every RK4 stage rotates that voltage into the rotor frame at the stage's
own true electrical angle.  Its current measurement is the stationary current
obtained from the state with a float inverse Park at the true angle.
"""
from __future__ import annotations

import math

from .frames import inverse_park, park
from .params import MotorArm

State = tuple[float, float, float, float]

REST: State = (0.0, 0.0, 0.0, 0.0)   # hanging straight down, no motion, no current


class PmsmArm:
    def __init__(self, motor: MotorArm):
        self.motor = motor
        self._p = motor.pole_pairs
        self._r = motor.resistance_ohm
        self._l = motor.inductance_h
        self._psi = motor.flux_linkage_wb
        self._kt = motor.torque_constant
        self._inv_j = 1.0 / motor.inertia_kg_m2
        self._b = motor.damping_nm_s_per_rad
        self._mgl = motor.gravity_torque_max

    def torque(self, i_q: float) -> float:
        """Electromagnetic torque in N m."""
        return self._kt * i_q

    def stationary_currents(self, state: State) -> tuple[float, float]:
        """``(i_alpha, i_beta)`` the current sensors would report, in A."""
        theta_m, _, i_d, i_q = state
        return inverse_park(i_d, i_q, self._p * theta_m)

    def derivative(self, state: State, v_alpha: float, v_beta: float) -> State:
        theta_m, omega_m, i_d, i_q = state
        v_d, v_q = park(v_alpha, v_beta, self._p * theta_m)
        omega_e = self._p * omega_m
        l = self._l
        di_d = (v_d - self._r * i_d + omega_e * l * i_q) / l
        di_q = (v_q - self._r * i_q - omega_e * (l * i_d + self._psi)) / l
        domega = (self._kt * i_q - self._b * omega_m - self._mgl * math.sin(theta_m)) * self._inv_j
        return omega_m, domega, di_d, di_q

    def advance(self, state: State, v_alpha: float, v_beta: float,
                duration: float, substeps: int) -> State:
        """Integrate over ``duration`` seconds with ``substeps`` classical RK4 steps,
        holding the stationary voltage constant (zero-order hold)."""
        h = duration / substeps
        f = self.derivative
        x = state
        for _ in range(substeps):
            k1 = f(x, v_alpha, v_beta)
            k2 = f(_axpy(0.5 * h, k1, x), v_alpha, v_beta)
            k3 = f(_axpy(0.5 * h, k2, x), v_alpha, v_beta)
            k4 = f(_axpy(h, k3, x), v_alpha, v_beta)
            x = tuple(xi + h / 6.0 * (a + 2.0 * b + 2.0 * c + d)
                      for xi, a, b, c, d in zip(x, k1, k2, k3, k4))
        return x


def _axpy(a: float, dx: State, x: State) -> State:
    return tuple(xi + a * di for xi, di in zip(x, dx))
