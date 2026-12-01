"""Robot demonstration: plant, controllers, backends, closed loop, checks, trace format.

Everything here runs on the float model, ModelPark (the bit-exact integer
oracle) or a stand-in harness session built on that oracle, and needs no
simulator.  The one test that drives the live RTL is marked ``rtl`` and is
skipped when the simulator harness cannot be imported.
"""
from __future__ import annotations

import math
import random
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
from scipy.integrate import solve_ivp

from parkfx import Config, decode, park_int, quantize
from robot import checks
from robot.backends import (SEQ_COUNTED_LOCALLY, SEQ_FROM_HARNESS, FloatPark, ModelPark, RtlPark,
                            ZeroVoltageFault, angle_code, make_backend)
from robot.control import make_controllers
from robot.frames import inverse_park, park
from robot.loop import ClosedLoop, run_closed_loop
from robot.params import ClockAssumption, load_params, without_anti_windup
from robot.plant import REST, PmsmArm
from robot.run_demo import remove_stale_outputs
from robot.trace import COLUMNS, EXACT_COLUMNS, ROW_COLUMNS, TXN_COLUMNS, Trace, read_csv
from robot.tuning import current_loop_response, gains_match, limiter_exercise, linearised_poles

PARAMS = load_params()
MOTOR = PARAMS.motor
DEFAULT_CONFIGS = PARAMS.default_configs
CURRENT_BASE, VOLTAGE_BASE = PARAMS.drive.current_base_a, PARAMS.drive.voltage_base_v


def model_backend(config: str) -> ModelPark:
    return make_backend("model", config, CURRENT_BASE, VOLTAGE_BASE)


def copy_trace(trace: Trace) -> Trace:
    return Trace(trace.run, trace.config, trace.backend,
                 {name: values.copy() for name, values in trace.data.items()}, trace.seq_source)


@pytest.fixture(scope="module")
def float_trace():
    return run_closed_loop(PARAMS, FloatPark(), "float")


@pytest.fixture(scope="module")
def model_traces():
    return {c: run_closed_loop(PARAMS, model_backend(c), f"{c}_model") for c in DEFAULT_CONFIGS}


# --------------------------------------------------------------------------
# Plant
# --------------------------------------------------------------------------

def test_torque_constant():
    plant = PmsmArm(MOTOR)
    assert MOTOR.torque_constant == pytest.approx(1.5 * 4 * 0.05)
    assert plant.torque(2.0) == pytest.approx(0.6)
    # 1 A of i_q at rest, hanging down: angular acceleration = Kt / J.
    _, domega, _, _ = plant.derivative((0.0, 0.0, 0.0, 1.0), 0.0, 0.0)
    assert domega == pytest.approx(MOTOR.torque_constant / MOTOR.inertia_kg_m2)


@pytest.mark.parametrize("theta_deg", [0.0, 30.0, 45.0, -20.0])
def test_gravity_equilibrium(theta_deg):
    """Holding current m g l sin(theta) / Kt with v_q = R i_q is a steady state."""
    plant = PmsmArm(MOTOR)
    theta = math.radians(theta_deg)
    i_q = MOTOR.gravity_torque_max * math.sin(theta) / MOTOR.torque_constant
    v_alpha, v_beta = inverse_park(0.0, MOTOR.resistance_ohm * i_q, MOTOR.pole_pairs * theta)
    deriv = plant.derivative((theta, 0.0, 0.0, i_q), v_alpha, v_beta)
    assert deriv == pytest.approx((0.0, 0.0, 0.0, 0.0), abs=1e-12)


def test_gravity_pulls_link_down_without_current():
    plant = PmsmArm(MOTOR)
    _, domega, _, _ = plant.derivative((math.radians(45), 0.0, 0.0, 0.0), 0.0, 0.0)
    expected = -MOTOR.gravity_torque_max * math.sin(math.radians(45)) / MOTOR.inertia_kg_m2
    assert domega == pytest.approx(expected)


def test_electrical_step_response_and_steady_state():
    """A d-axis voltage step at theta = 0 produces no torque, so the rotor stays
    put and i_d follows V/R (1 - exp(-t R / L)) exactly."""
    plant = PmsmArm(MOTOR)
    volts = 1.2
    tau = MOTOR.inductance_h / MOTOR.resistance_ohm
    state, t = REST, 0.0
    for t_check in (0.5 * tau, tau, 3 * tau, 10 * tau):
        state = plant.advance(state, volts, 0.0, t_check - t, substeps=2000)
        t = t_check
        expected = volts / MOTOR.resistance_ohm * (1.0 - math.exp(-t / tau))
        assert state[2] == pytest.approx(expected, rel=1e-9)
        assert state[0] == 0.0 and state[1] == 0.0 and state[3] == 0.0
    assert state[2] == pytest.approx(volts / MOTOR.resistance_ohm, rel=1e-4)


def test_power_balance():
    """Electrical input power = copper loss + rate of magnetic energy + shaft
    power, and shaft power = rate of kinetic + potential energy + friction loss,
    at arbitrary states and voltages."""
    plant = PmsmArm(MOTOR)
    rng = random.Random(1)
    r, l, j = MOTOR.resistance_ohm, MOTOR.inductance_h, MOTOR.inertia_kg_m2
    for _ in range(100):
        state = (rng.uniform(-3, 3), rng.uniform(-20, 20), rng.uniform(-4, 4), rng.uniform(-4, 4))
        v_alpha, v_beta = rng.uniform(-13, 13), rng.uniform(-13, 13)
        theta, omega, i_d, i_q = state
        dtheta, domega, di_d, di_q = plant.derivative(state, v_alpha, v_beta)
        v_d, v_q = park(v_alpha, v_beta, MOTOR.pole_pairs * theta)
        p_in = 1.5 * (v_d * i_d + v_q * i_q)
        p_copper = 1.5 * r * (i_d ** 2 + i_q ** 2)
        p_magnetic = 1.5 * l * (i_d * di_d + i_q * di_q)
        p_shaft = plant.torque(i_q) * omega
        assert p_in == pytest.approx(p_copper + p_magnetic + p_shaft, rel=1e-9, abs=1e-9)
        p_kinetic = j * omega * domega
        p_potential = MOTOR.gravity_torque_max * math.sin(theta) * dtheta
        p_friction = MOTOR.damping_nm_s_per_rad * omega ** 2
        assert p_shaft == pytest.approx(p_kinetic + p_potential + p_friction, rel=1e-9, abs=1e-9)


def test_rotor_frame_equations_at_speed():
    """SPEC.md section 4 equations at a spinning state with both currents
    nonzero, so the cross-coupling and back-EMF terms all contribute.  At
    theta_m = 0 the stationary and rotor frames coincide (v_d = v_alpha)."""
    plant = PmsmArm(MOTOR)
    r, l, psi = MOTOR.resistance_ohm, MOTOR.inductance_h, MOTOR.flux_linkage_wb
    omega_m, i_d, i_q, v_d, v_q = 10.0, 1.5, -0.5, 0.3, -0.2
    omega_e = MOTOR.pole_pairs * omega_m
    _, _, di_d, di_q = plant.derivative((0.0, omega_m, i_d, i_q), v_d, v_q)
    assert di_d == pytest.approx((v_d - r * i_d + omega_e * l * i_q) / l, rel=1e-12)
    assert di_q == pytest.approx((v_q - r * i_q - omega_e * (l * i_d + psi)) / l, rel=1e-12)


def test_plant_matches_a_stationary_frame_model():
    """The dq plant against an independently written alpha-beta model: stator
    flux L i + psi (cos, sin)(theta_e), so L di/dt = v - R i - omega_e psi
    (-sin, cos)(theta_e), torque from i_q of the stationary currents.  Both are
    integrated from spinning states under a constant stationary voltage (the
    dq plant with its own RK4, the alpha-beta model with SciPy's DOP853) and
    must end in the same state."""
    p, r, l, psi = MOTOR.pole_pairs, MOTOR.resistance_ohm, MOTOR.inductance_h, MOTOR.flux_linkage_wb

    def alpha_beta_model(_t, x, v_alpha, v_beta):
        theta, omega, i_alpha, i_beta = x
        theta_e, omega_e = p * theta, p * omega
        i_q = -i_alpha * math.sin(theta_e) + i_beta * math.cos(theta_e)
        torque = MOTOR.torque_constant * i_q
        return [omega,
                (torque - MOTOR.damping_nm_s_per_rad * omega
                 - MOTOR.gravity_torque_max * math.sin(theta)) / MOTOR.inertia_kg_m2,
                (v_alpha - r * i_alpha + omega_e * psi * math.sin(theta_e)) / l,
                (v_beta - r * i_beta - omega_e * psi * math.cos(theta_e)) / l]

    plant = PmsmArm(MOTOR)
    rng = random.Random(5)
    duration = 0.005
    for _ in range(5):
        state = (rng.uniform(-1, 1), rng.choice((-1, 1)) * rng.uniform(5, 20),
                 rng.uniform(-2, 2), rng.uniform(-2, 2))
        voltage = (rng.uniform(-8, 8), rng.uniform(-8, 8))
        dq_end = plant.advance(state, *voltage, duration, substeps=500)
        i_alpha, i_beta = inverse_park(state[2], state[3], p * state[0])
        sol = solve_ivp(alpha_beta_model, (0.0, duration), [state[0], state[1], i_alpha, i_beta],
                        args=voltage, method="DOP853", rtol=1e-12, atol=1e-12)
        theta, omega, i_alpha, i_beta = sol.y[:, -1]
        assert dq_end == pytest.approx((theta, omega, *park(i_alpha, i_beta, p * theta)), abs=1e-8)


def test_park_round_trip_and_signs():
    rng = random.Random(2)
    for _ in range(1000):
        a, b, theta = rng.uniform(-5, 5), rng.uniform(-5, 5), rng.uniform(-50, 50)
        assert inverse_park(*park(a, b, theta), theta) == pytest.approx((a, b), abs=1e-12)
        assert park(*inverse_park(a, b, theta), theta) == pytest.approx((a, b), abs=1e-12)
    # SPEC.md section 3: at +90 degrees forward maps (1, 0) to (0, -1), inverse to (0, +1).
    assert park(1.0, 0.0, math.pi / 2) == pytest.approx((0.0, -1.0), abs=1e-15)
    assert inverse_park(1.0, 0.0, math.pi / 2) == pytest.approx((0.0, 1.0), abs=1e-15)


# --------------------------------------------------------------------------
# Controllers and limits
# --------------------------------------------------------------------------

def test_position_pd_clamps_to_the_current_limit():
    pd, _ = make_controllers(PARAMS)
    limit = PARAMS.drive.current_limit_a
    assert pd.update(1.0, 0.0, 0.0, 0.0) == (limit, True)
    assert pd.update(-1.0, 0.0, 0.0, 0.0) == (-limit, True)
    iq_ref, limited = pd.update(0.01, 0.1, 0.0, 0.0)
    assert not limited
    assert iq_ref == pytest.approx(PARAMS.gains.position_kp * 0.01 + PARAMS.gains.position_kd * 0.1)


def test_current_pi_limits_the_voltage_vector_radially():
    _, pi = make_controllers(PARAMS)
    v_d, v_q, limited = pi.update(3.0, -4.0, 0.0, 0.0)   # kp * 5 A = 22.6 V, beyond the limit
    assert limited
    assert math.hypot(v_d, v_q) == pytest.approx(PARAMS.drive.voltage_limit_v, rel=1e-12)
    assert v_d / v_q == pytest.approx(3.0 / -4.0, rel=1e-12)  # direction of kp * error kept
    _, pi = make_controllers(PARAMS)
    v_d, v_q, limited = pi.update(0.0, 0.5, 0.0, 0.0)
    assert not limited and (v_d, v_q) == (0.0, pytest.approx(PARAMS.gains.current_kp * 0.5))


@pytest.mark.parametrize("anti_windup", [True, False])
def test_current_pi_integrator_under_sustained_saturation(anti_windup):
    """A 4 A q-axis error held for 0.2 s with the output clipped.  With
    back-calculation the integrator settles at its fixed point
    ``limit - kp e + ki e T_t``; without it, it grows by ``Ts ki e`` every tick."""
    params = PARAMS if anti_windup else without_anti_windup(PARAMS)
    _, pi = make_controllers(params)
    g, ts, limit = params.gains, params.timing.period_s, params.drive.voltage_limit_v
    error, ticks = 4.0, 2000
    for _ in range(ticks):
        v_d, v_q, limited = pi.update(0.0, error, 0.0, 0.0)
        assert limited and math.hypot(v_d, v_q) <= limit * (1 + 1e-12)
    if anti_windup:
        expected = limit - g.current_kp * error + g.current_ki * error * g.anti_windup_tracking_s
        assert pi.int_q == pytest.approx(expected, rel=1e-9)
    else:
        assert pi.int_q == pytest.approx(ticks * ts * g.current_ki * error, rel=1e-9)
    assert pi.int_d == 0.0


@pytest.fixture(scope="module")
def limiter():
    return limiter_exercise(PARAMS)


def test_limiter_exercise_drives_both_limits(limiter):
    step = limiter["step"]
    assert step["current_limit_active_ticks"] > 0
    assert step["peak_iq_ref_a"] == PARAMS.drive.current_limit_a
    low_bus = limiter["reduced_bus"]
    with_aw, without_aw = low_bus["with_anti_windup"], low_bus["without_anti_windup"]
    for run in (with_aw, without_aw):
        assert run["voltage_limit_active_ticks"] > 0
        assert run["peak_voltage_command_v"] <= run["voltage_limit_v"] * (1 + 1e-12)
    # Without back-calculation the integrators wind up while the output is
    # clipped, and the link overshoots the lift once the limit releases.
    assert with_aw["peak_tracking_error_deg"] < 0.5 * without_aw["peak_tracking_error_deg"]
    amplitude_deg = math.degrees(PARAMS.trajectory.amplitude_rad)
    assert with_aw["max_angle_deg"] < amplitude_deg < without_aw["max_angle_deg"]


# --------------------------------------------------------------------------
# Backends
# --------------------------------------------------------------------------

def test_angle_code():
    assert angle_code(0.0) == 0
    assert angle_code(math.pi / 2) == 0x4000
    assert angle_code(2 * math.pi) == 0
    assert angle_code(-2 * math.pi / 65536) == 65535
    # theta_e = p * theta_m: a quarter mechanical turn is a full electrical turn for p = 4.
    assert angle_code(MOTOR.pole_pairs * math.pi / 2) == 0


def test_angle_code_rounds_ties_away_from_zero():
    turn = 2 * math.pi
    # Angles whose scaled value is exactly k + 1/2 in float64 (most k qualify).
    ties = [(k, (k + 0.5) / 65536 * turn) for k in range(1, 2000)]
    ties = [(k, theta) for k, theta in ties if theta / turn * 65536 == k + 0.5]
    assert len(ties) > 1000
    for k, theta in ties:
        assert angle_code(theta) == k + 1
        assert angle_code(-theta) == (-(k + 1)) % 65536
        below = (k + 0.49) / 65536 * turn
        assert angle_code(below) == k
        assert angle_code(-below) == (-k) % 65536


@pytest.mark.parametrize("config", DEFAULT_CONFIGS)
def test_model_backend_is_the_integer_oracle(config):
    """Every ModelPark output is exactly the decoded park_int result of the
    quantised inputs, scaled by the base."""
    cfg = Config.from_name(config)
    model = model_backend(config)
    rng = random.Random(4)
    for _ in range(300):
        theta = rng.uniform(-40, 40)
        for mode, base, transform in ((0, CURRENT_BASE, model.forward), (1, VOLTAGE_BASE, model.inverse)):
            a, b = rng.uniform(-1.2 * base, 1.2 * base), rng.uniform(-1.2 * base, 1.2 * base)
            got = transform(a, b, theta)
            u, v, _, _ = park_int(cfg, mode, angle_code(theta), quantize(a / base), quantize(b / base))
            assert (got.out0, got.out1) == (decode(u) * base, decode(v) * base)
            assert got.theta_code == angle_code(theta)


def test_lut_backend_signs_at_plus_90_degrees():
    """LUT axes are exact: at +90 degrees forward maps 1 p.u. alpha to -1 p.u. q
    and inverse maps 1 p.u. d to +1 p.u. beta, with no rounding error."""
    model = model_backend("lut256")
    fwd = model.forward(CURRENT_BASE, 0.0, math.pi / 2)
    assert fwd.theta_code == 0x4000 and (fwd.out0, fwd.out1) == (0.0, -CURRENT_BASE)
    inv = model.inverse(VOLTAGE_BASE, 0.0, math.pi / 2)
    assert (inv.out0, inv.out1) == (0.0, VOLTAGE_BASE)


@pytest.mark.parametrize("config", DEFAULT_CONFIGS)
def test_model_backend_matches_float_and_stamps_cycles(config):
    cfg = Config.from_name(config)
    model = model_backend(config)
    rng = random.Random(3)
    for n in range(50):
        theta = rng.uniform(-10, 10)
        i_a, i_b = rng.uniform(-3, 3), rng.uniform(-3, 3)
        fwd = model.forward(i_a, i_b, theta)
        assert (fwd.out0, fwd.out1) == pytest.approx(park(i_a, i_b, theta), abs=0.01 * 4.0)
        v_d, v_q = rng.uniform(-12, 12), rng.uniform(-12, 12)
        inv = model.inverse(v_d, v_q, theta)
        assert (inv.out0, inv.out1) == pytest.approx(inverse_park(v_d, v_q, theta), abs=0.01 * 16.0)
        assert (fwd.seq, inv.seq) == (2 * n, 2 * n + 1)
        assert fwd.output_cycle - fwd.accept_cycle == cfg.latency
        assert inv.accept_cycle == fwd.output_cycle + 1
        assert not fwd.input_clipped and not inv.input_clipped


def test_quantisation_clip_is_reported():
    model = model_backend("lut256")
    assert model.forward(9.0, 0.0, 0.0).input_clipped       # 9 A > 2 p.u. of the 4 A base
    assert not model.forward(7.9, 0.0, 0.0).input_clipped


def test_fault_wrapper_keeps_transactions():
    faulty = ZeroVoltageFault(model_backend("lut256"))
    faulty.forward(1.0, 0.0, 0.3)
    inv = faulty.inverse(3.0, 4.0, 0.3)
    assert (inv.out0, inv.out1) == (0.0, 0.0)
    assert inv.seq == 1 and inv.output_cycle is not None


class StandInSession:
    """Stand-in for ``rtlsim.RtlSession``: integer-oracle values on the schedule
    of a dependent chain (next request one edge after the previous output),
    starting at edge ``start``, optionally with one extra idle edge before
    transaction ``stall_before``.  ``shape`` selects the result type: the
    DESIGN.md 4-tuple or an object that also carries ``seq``."""

    def __init__(self, cfg: Config, shape: str, start: int = 0, stall_before: int | None = None):
        self.cfg, self.shape, self.stall_before = cfg, shape, stall_before
        self.next_accept, self.count = start, 0

    def transact(self, mode, theta, x, y):
        u, v, _, _ = park_int(self.cfg, mode, theta, x, y)
        if self.count == self.stall_before:
            self.next_accept += 1
        accept = self.next_accept
        output = accept + self.cfg.latency
        self.next_accept = output + 1
        seq, self.count = self.count, self.count + 1
        if self.shape == "tuple":
            return u, v, accept, output
        return SimpleNamespace(u=u, v=v, accept_cycle=accept, output_cycle=output, seq=seq)

    def close(self):
        pass


@pytest.mark.parametrize("shape, seq_source", [("tuple", SEQ_COUNTED_LOCALLY), ("named", SEQ_FROM_HARNESS)])
def test_rtl_backend_accepts_both_harness_result_shapes(shape, seq_source):
    cfg = Config.from_name("fold14")
    duration = 0.01
    model = run_closed_loop(PARAMS, model_backend("fold14"), "fold14_model", duration)
    session = StandInSession(cfg, shape, start=3)
    with RtlPark(cfg, CURRENT_BASE, VOLTAGE_BASE, session=session) as rtl:
        trace = run_closed_loop(PARAMS, rtl, "fold14_rtl", duration)
    assert trace.seq_source == seq_source
    assert checks.check_transactions(trace)["passed"]
    result = checks.compare_traces(trace, model)
    assert result["passed"], result
    assert result["start_offset_cycles"] == 3 and not result["absolute_stamps_identical"]


def test_compare_traces_rejects_a_schedule_change():
    """One extra idle edge before transaction 41 (the inverse of tick 20) keeps
    values and latencies identical but shifts every later stamp."""
    cfg = Config.from_name("lut256")
    duration = 0.005
    model = run_closed_loop(PARAMS, model_backend("lut256"), "lut256_model", duration)
    with RtlPark(cfg, CURRENT_BASE, VOLTAGE_BASE,
                 session=StandInSession(cfg, "named", stall_before=41)) as rtl:
        trace = run_closed_loop(PARAMS, rtl, "lut256_rtl", duration)
    result = checks.compare_traces(trace, model)
    assert not result["passed"]
    assert result["value_columns_identical"] and result["latencies_identical"]
    assert result["first_stamp_mismatch_tick"]["inv_accept_cycle"] == 20


def test_compare_traces_detects_a_value_difference(model_traces):
    trace = model_traces["lut256"]
    assert checks.compare_traces(trace, trace)["passed"]
    altered = copy_trace(trace)
    altered.data["iq_fb_a"][123] += 1e-12
    result = checks.compare_traces(altered, trace)
    assert not result["passed"] and result["first_value_mismatch_tick"] == {"iq_fb_a": 123}


# --------------------------------------------------------------------------
# Gains and closed loop
# --------------------------------------------------------------------------

def test_frozen_gains_follow_the_stated_design_and_loop_is_stable():
    assert gains_match(PARAMS)
    current = current_loop_response(PARAMS)
    assert current["phase_margin_deg"] > 60.0
    assert current["max_closed_loop_pole_abs"] < 1.0
    for theta in (0.0, PARAMS.trajectory.amplitude_rad):
        lin = linearised_poles(PARAMS, theta)
        assert lin["equilibrium_residual"] < 1e-12
        assert lin["max_pole_abs"] < 1.0


def test_float_run_completes_the_lift(float_trace):
    result = checks.check_follows_command(PARAMS, float_trace)
    assert result["passed"], result
    assert result["lift_completed"] and result["return_completed"]
    assert checks.check_finite(float_trace)["passed"]
    assert checks.check_transactions(float_trace)["passed"] is None


def test_command_delay_is_applied():
    """With one tick of delay the plant sees nothing during tick 0 and the
    voltage returned in tick k during tick k + 1."""
    loop = ClosedLoop(PARAMS, FloatPark(), reference=lambda t: (0.1, 0.0))
    row0 = dict(zip(ROW_COLUMNS, loop.tick(0.0)))
    assert loop.plant_state == REST                          # zero voltage applied in tick 0
    assert list(loop.pending) == [(row0["valpha_v"], row0["vbeta_v"])]   # tick 0's command waits
    loop.tick(1e-4)
    assert loop.plant_state != REST


@pytest.mark.parametrize("config", DEFAULT_CONFIGS)
def test_model_runs_stay_close_to_float(config, float_trace, model_traces):
    trace = model_traces[config]
    dev = checks.deviation_from(trace, float_trace)
    assert dev["theta_peak_deg"] <= math.degrees(PARAMS.criteria.model_theta_peak_rad)
    assert dev["iq_peak_a"] <= PARAMS.criteria.model_iq_peak_a
    assert checks.check_follows_command(PARAMS, trace)["passed"]
    assert checks.check_transactions(trace)["passed"]
    assert checks.check_finite(trace)["passed"]
    assert not trace["fwd_input_clip"].any() and not trace["inv_input_clip"].any()
    assert (checks.cycles_per_tick(trace) == 2 * Config.from_name(config).latency).all()


def test_folded_and_pipelined_loops_are_identical(model_traces):
    """Same recurrence and constants: the two CORDIC schedules give the same loop."""
    fold, pipe = model_traces["fold14"], model_traces["pipe14"]
    for column in ("theta_rad", "iq_fb_a", "id_fb_a", "valpha_v", "vbeta_v"):
        assert np.array_equal(fold[column], pipe[column])


def test_zero_voltage_fault_fails_the_lift():
    with ZeroVoltageFault(model_backend(PARAMS.fault_config)) as backend:
        trace = run_closed_loop(PARAMS, backend, "fault", PARAMS.fault_duration_s)
    result = checks.check_follows_command(PARAMS, trace)
    assert result["lift_completed"] is False
    assert result["return_completed"] is None                 # window lies beyond the short run
    assert math.degrees(trace["theta_rad"].max()) < 1.0       # the link never leaves the bottom
    assert checks.check_transactions(trace)["passed"]


def test_runs_regenerate_bit_identically(model_traces):
    again = run_closed_loop(PARAMS, model_backend("lut256"), "lut256_model")
    assert checks.check_regeneration(model_traces["lut256"], again)["passed"]


# --------------------------------------------------------------------------
# Pre-render checks and the cycle budget on failing inputs
# --------------------------------------------------------------------------

def test_transaction_check_detects_bad_ids_and_overlaps(model_traces):
    good = model_traces["lut256"]
    assert checks.check_transactions(good)["passed"]
    # (column, tick, value taken from another column at a given tick, expected violation)
    cases = (("fwd_seq", 10, ("inv_seq", 10), "fwd_seq_not_consecutive"),
             ("inv_seq", 10, ("fwd_seq", 10), "inv_seq_not_consecutive"),
             ("fwd_output_cycle", 3, ("fwd_accept_cycle", 3), "output_not_after_accept"),
             ("inv_accept_cycle", 7, ("fwd_output_cycle", 7), "inverse_overlaps_forward"),
             ("fwd_accept_cycle", 8, ("inv_output_cycle", 7), "next_tick_overlaps_inverse"))
    for column, tick, (source, source_tick), violation in cases:
        bad = copy_trace(good)
        bad.data[column][tick] = good[source][source_tick]
        result = checks.check_transactions(bad)
        assert result["passed"] is False and result["violations"][violation] >= 1, violation


def test_finite_check_detects_a_nan(model_traces):
    bad = copy_trace(model_traces["lut256"])
    bad.data["vq_cmd_v"][500] = np.nan
    result = checks.check_finite(bad)
    assert result["passed"] is False and result["non_finite_columns"] == ["vq_cmd_v"]


def test_regeneration_check_detects_one_ulp(model_traces):
    good = model_traces["lut256"]
    bad = copy_trace(good)
    bad.data["theta_rad"][1000] = np.nextafter(bad["theta_rad"][1000], np.inf)
    result = checks.check_regeneration(good, bad)
    assert result["passed"] is False
    assert not result["arrays_bit_identical"] and not result["csv_identical"]


def test_budget_counts_missed_ticks_at_the_boundary(model_traces):
    """The budget holds a tick's whole span, forward input to inverse output:
    both latencies plus the one-edge hand-off between the dependent
    transactions.  At the clock that only the latencies would fill (36 x 10 kHz
    for fold14) every tick misses it."""
    trace = model_traces["fold14"]
    cycles = 2 * Config.from_name("fold14").latency
    span = cycles + 1
    budget = checks.budget_metrics(PARAMS, trace)
    slowest = budget["slowest_clock_meeting_budget_hz"]
    assert slowest == span * PARAMS.timing.sample_rate_hz / PARAMS.timing.budget_ticks
    assert budget["slowest_clock_basis_cycles"] == span
    latencies_only = cycles * PARAMS.timing.sample_rate_hz / PARAMS.timing.budget_ticks
    clocks = (ClockAssumption("at_limit", "assumed", frequency_hz=slowest),
              ClockAssumption("just_below", "assumed", frequency_hz=slowest - 1.0),
              ClockAssumption("latencies_only", "assumed", frequency_hz=latencies_only),
              ClockAssumption("fast", "assumed", frequency_hz=100e6))
    at_limit, below, short, fast = checks.budget_metrics(replace(PARAMS, clocks=clocks), trace)["clocks"]
    assert at_limit["missed_ticks"] == 0 and at_limit["budget_cycles"] == span
    assert below["missed_ticks"] == len(trace)
    assert short["missed_ticks"] == len(trace)
    assert fast["missed_ticks"] == 0


# Layout of the synthesis track's results/synth/synth_summary.csv (one row per
# Design Compiler run, several clock periods per configuration).
SYNTH_SUMMARY = """config,arch,campaign,period_constraint_ns,freq_constraint_mhz,worst_slack_ns,met
lut256,lut,sweep,0.800,1250.0,-0.120,no
lut256,lut,sweep,1.000,1000.0,0.010,yes
lut256,lut,sweep,2.000,500.0,0.950,yes
lut256,lut,common,2.000,500.0,0.950,yes
pipe14,pipe,sweep,1.000,1000.0,-0.050,no
"""


def test_achieved_clock_uses_only_rows_that_met_timing(tmp_path):
    achieved = next(c for c in PARAMS.clocks if c.kind == "achieved")
    summary = tmp_path / achieved.source
    summary.parent.mkdir(parents=True)
    summary.write_text(SYNTH_SUMMARY)
    lut = checks.resolve_clock(achieved, "lut256", root=tmp_path)
    assert lut["available"] and lut["frequency_hz"] == 1000e6   # not the failing 1250 MHz row
    assert (lut["rows_for_config"], lut["rows_met_timing"]) == (4, 3)
    assert not checks.resolve_clock(achieved, "pipe14", root=tmp_path)["available"]   # never met
    assert not checks.resolve_clock(achieved, "fold14", root=tmp_path)["available"]   # no rows
    summary.write_text(SYNTH_SUMMARY.replace("freq_constraint_mhz", "fmax"))
    assert "no column 'freq_constraint_mhz'" in checks.resolve_clock(achieved, "lut256", root=tmp_path)["reason"]
    missing = checks.resolve_clock(achieved, "lut256", root=tmp_path / "elsewhere")
    assert not missing["available"] and "not found" in missing["reason"]


# --------------------------------------------------------------------------
# Trace CSV and output directory
# --------------------------------------------------------------------------

def test_csv_schema(tmp_path, float_trace, model_traces):
    for trace in (float_trace, model_traces["fold14"]):
        path = tmp_path / f"{trace.run}.csv"
        trace.write_csv(path)
        cols = read_csv(path)
        assert tuple(cols) == COLUMNS
        assert len(cols["time_s"]) == PARAMS.ticks
        assert set(cols["config"]) == {trace.config}
        assert set(cols["backend"]) == {trace.backend}
        omega = np.array(cols["omega_rad_s"], dtype=float)
        assert np.allclose(omega, trace["omega_rad_s"], rtol=1e-6, atol=1e-12)
        for name in TXN_COLUMNS:
            if trace.backend == "float":
                assert set(cols[name]) == {""}
            else:
                assert np.array_equal(np.array(cols[name], dtype=np.int64), trace[name])
    first = read_csv(tmp_path / "fold14_model.csv")
    assert first["fwd_seq"][:3] == ["0", "2", "4"] and first["inv_seq"][:3] == ["1", "3", "5"]


def test_metrics_recompute_exactly_from_csv(tmp_path, float_trace, model_traces):
    """The columns the metrics come from are written losslessly, so every
    tracking and deviation figure, and every phase code sent, can be
    recomputed from the committed CSVs alone."""
    trace = model_traces["lut256"]
    cols = {}
    for t in (float_trace, trace):
        t.write_csv(tmp_path / f"{t.run}.csv")
        cols[t.run] = {name: np.array(values, dtype=float) for name, values in
                       read_csv(tmp_path / f"{t.run}.csv").items() if name in EXACT_COLUMNS}
    for name in EXACT_COLUMNS:
        assert np.array_equal(cols[trace.run][name], trace[name])
    loaded = {run: Trace(run, "", "", c) for run, c in cols.items()}
    assert checks.deviation_from(loaded[trace.run], loaded["float"]) == checks.deviation_from(trace, float_trace)
    assert checks.tracking_metrics(loaded[trace.run]) == checks.tracking_metrics(trace)
    codes = [angle_code(MOTOR.pole_pairs * theta) for theta in cols[trace.run]["theta_rad"]]
    assert codes == trace["theta_code"].tolist()


def test_stale_outputs_are_removed(tmp_path):
    names = ("trace_float.csv", "trace_lut256_model.csv", "trace_lut256_rtl.csv",
             "arm_lut256_model.mp4", "arm_lut256_model.gif", "summary.png", "metrics.json", "notes.txt")
    for name in names:
        (tmp_path / name).write_text("")
    removed = remove_stale_outputs(tmp_path, {"trace_float.csv", "trace_lut256_rtl.csv"})
    assert removed == ["arm_lut256_model.gif", "arm_lut256_model.mp4", "summary.png",
                       "trace_lut256_model.csv"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["metrics.json", "notes.txt",
                                                          "trace_float.csv", "trace_lut256_rtl.csv"]


# --------------------------------------------------------------------------
# Live RTL (needs sim/rtlsim.py and a simulator)
# --------------------------------------------------------------------------

@pytest.mark.rtl
@pytest.mark.parametrize("config", DEFAULT_CONFIGS)
def test_rtl_loop_matches_model_loop(config):
    pytest.importorskip("rtlsim")
    duration = 0.05
    with make_backend("rtl", config, CURRENT_BASE, VOLTAGE_BASE) as rtl:
        rtl_trace = run_closed_loop(PARAMS, rtl, f"{config}_rtl", duration)
    model_trace = run_closed_loop(PARAMS, model_backend(config), f"{config}_model", duration)
    result = checks.compare_traces(rtl_trace, model_trace)
    assert result["passed"], result
    assert checks.check_transactions(rtl_trace)["passed"]
