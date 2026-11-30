"""Robot demonstration: plant, controllers, backends, closed loop, trace format.

Everything here runs on the float model and ModelPark (the bit-exact integer
oracle) and needs no simulator.  The one test that drives the live RTL is
marked ``rtl`` and is skipped when the simulator harness cannot be imported.
"""
from __future__ import annotations

import math
import random

import numpy as np
import pytest

from parkfx import Config
from robot import checks
from robot.backends import FloatPark, ModelPark, ZeroVoltageFault, angle_code, make_backend
from robot.frames import inverse_park, park
from robot.loop import ClosedLoop, run_closed_loop
from robot.params import load_params
from robot.plant import REST, PmsmArm
from robot.trace import COLUMNS, ROW_COLUMNS, TXN_COLUMNS, Trace, read_csv
from robot.tuning import current_loop_response, gains_match, linearised_poles

PARAMS = load_params()
MOTOR = PARAMS.motor
DEFAULT_CONFIGS = PARAMS.default_configs


def model_backend(config: str) -> ModelPark:
    return make_backend("model", config, PARAMS.drive.current_base_a, PARAMS.drive.voltage_base_v)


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
# Backends
# --------------------------------------------------------------------------

def test_angle_code():
    assert angle_code(0.0) == 0
    assert angle_code(math.pi / 2) == 0x4000
    assert angle_code(2 * math.pi) == 0
    assert angle_code(-2 * math.pi / 65536) == 65535
    # theta_e = p * theta_m: a quarter mechanical turn is a full electrical turn for p = 4.
    assert angle_code(MOTOR.pole_pairs * math.pi / 2) == 0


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


def test_compare_traces_detects_a_difference(model_traces):
    trace = model_traces["lut256"]
    assert checks.compare_traces(trace, trace)["passed"]
    altered = Trace(trace.run, trace.config, trace.backend, dict(trace.data))
    altered.data["iq_fb_a"] = trace["iq_fb_a"].copy()
    altered.data["iq_fb_a"][123] += 1e-12
    result = checks.compare_traces(altered, trace)
    assert not result["passed"] and result["first_mismatch_tick"] == {"iq_fb_a": 123}


# --------------------------------------------------------------------------
# Trace CSV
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
        theta = np.array(cols["theta_rad"], dtype=float)
        assert np.allclose(theta, trace["theta_rad"], rtol=1e-6, atol=1e-12)
        for name in TXN_COLUMNS:
            if trace.backend == "float":
                assert set(cols[name]) == {""}
            else:
                assert np.array_equal(np.array(cols[name], dtype=np.int64), trace[name])
    first = read_csv(tmp_path / "fold14_model.csv")
    assert first["fwd_seq"][:3] == ["0", "2", "4"] and first["inv_seq"][:3] == ["1", "3", "5"]


# --------------------------------------------------------------------------
# Live RTL (needs sim/rtlsim.py and a simulator)
# --------------------------------------------------------------------------

@pytest.mark.rtl
@pytest.mark.parametrize("config", DEFAULT_CONFIGS)
def test_rtl_loop_matches_model_loop(config):
    pytest.importorskip("rtlsim")
    duration = 0.05
    with make_backend("rtl", config, PARAMS.drive.current_base_a, PARAMS.drive.voltage_base_v) as rtl:
        rtl_trace = run_closed_loop(PARAMS, rtl, f"{config}_rtl", duration)
    model_trace = run_closed_loop(PARAMS, model_backend(config), f"{config}_model", duration)
    result = checks.compare_traces(rtl_trace, model_trace)
    assert result["passed"], result
    assert checks.check_transactions(rtl_trace)["passed"]
